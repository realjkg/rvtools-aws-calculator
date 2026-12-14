#!/usr/bin/env python3
"""
rvtools_to_calculator.py
────────────────────────
Reads one or more RVTools .xlsx exports, applies utilization-first EC2
sizing, and submits a rolled-up AWS Pricing Calculator estimate via the
aws-pricing-calculator-mcp-server.

Usage
-----
python3 rvtools_to_calculator.py \\
  --file  path/to/RVTools_export.xlsx \\
  --region us-east-1 \\
  --pricing on-demand \\
  --estimate-name "My Migration Estimate" \\
  [--windows-byol]  # price Windows as Linux (BYOL / License Mobility)

Multiple files (e.g. Prod + DR):
  python3 rvtools_to_calculator.py \\
    --file prod.xlsx --file dr.xlsx \\
    --region us-east-1 --pricing on-demand

Output
------
Prints the shareable calculator.aws URL.

Requirements
------------
- Python 3.9+  (stdlib only: zipfile, xml.etree.ElementTree, math, json)
- aws-pricing-calculator-mcp-server running and accessible
  OR set MCP_SERVER_URL env var to override the default localhost endpoint.

The script calls the MCP server's HTTP API directly when run standalone.
When invoked from within a Kiro session the MCP tools are called natively.
"""

import argparse
import json
import math
import os
import sys
import urllib.request
import urllib.error
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from typing import Optional

# ─── Sizing table ─────────────────────────────────────────────────────────────
# (max_vcpu, max_mem_gib, instance_type)
# Sorted: first row that satisfies BOTH constraints wins.
SIZING_TABLE = [
    (1,  1,   "t3.micro"),
    (1,  2,   "t3.small"),
    (2,  4,   "t3.medium"),
    (2,  8,   "t3.large"),
    (2,  16,  "m7i.large"),
    (4,  8,   "t3.xlarge"),
    (4,  16,  "m7i.xlarge"),
    (4,  32,  "r7i.xlarge"),
    (8,  32,  "m7i.2xlarge"),
    (8,  64,  "r7i.2xlarge"),
    (16, 64,  "m7i.4xlarge"),
    (16, 128, "r7i.4xlarge"),
    (32, 128, "m7i.8xlarge"),
    (32, 256, "r7i.8xlarge"),
    (48, 192, "m7i.12xlarge"),
    (64, 256, "m7i.16xlarge"),
    (96, 384, "m7i.24xlarge"),
]

# ─── OS mapping ───────────────────────────────────────────────────────────────
OS_MAP = [
    ("windows server",           "windows"),
    ("windows 10",               "windows"),
    ("windows 11",               "windows"),
    ("red hat enterprise linux", "rhel"),
    ("suse linux enterprise",    "suse"),
    ("centos",                   "linux"),
    ("oracle linux",             "linux"),
    ("debian",                   "linux"),
    ("ubuntu",                   "linux"),
    ("amazon linux",             "linux"),
    ("photon",                   "linux"),
    ("freebsd",                  "linux"),
    ("linux",                    "linux"),
]


def map_os(os_string: str, windows_byol: bool = False) -> str:
    s = os_string.lower()
    for fragment, calculator_value in OS_MAP:
        if fragment in s:
            if calculator_value == "windows" and windows_byol:
                return "linux"
            return calculator_value
    return "linux"


def pick_instance(eff_vcpu: int, eff_mem_gib: int) -> str:
    prefer_r = (eff_mem_gib / max(eff_vcpu, 1)) > 6
    for max_cpu, max_mem, itype in SIZING_TABLE:
        if eff_vcpu <= max_cpu and eff_mem_gib <= max_mem:
            if prefer_r and itype.startswith("m"):
                continue
            return itype
    return "m7i.24xlarge"


# ─── RVTools reader ───────────────────────────────────────────────────────────

def _load_workbook(path: str) -> dict:
    """Return {sheet_name: list_of_row_dicts} keyed by header row."""
    with zipfile.ZipFile(path) as z:
        # Shared strings
        ss: dict[int, str] = {}
        if "xl/sharedStrings.xml" in z.namelist():
            tree = ET.parse(z.open("xl/sharedStrings.xml"))
            ns = {"ns": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for i, si in enumerate(tree.findall(".//ns:si", ns)):
                t = "".join(t.text or "" for t in si.findall(".//ns:t", ns))
                ss[i] = t

        # Sheet name → file path
        wb_rels = ET.parse(z.open("xl/_rels/workbook.xml.rels"))
        wb = ET.parse(z.open("xl/workbook.xml"))
        wbns = {"ns": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        sheet_map: dict[str, str] = {}
        for s in wb.findall(".//ns:sheet", wbns):
            rid = s.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            sheet_map[s.get("name")] = rid
        rel_map: dict[str, str] = {}
        for r in wb_rels.findall(
            ".//{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
        ):
            rel_map[r.get("Id")] = r.get("Target")

        def _read_sheet(name: str) -> list[dict]:
            rid = sheet_map.get(name)
            if not rid:
                return []
            target = rel_map.get(rid, "")
            sheet_path = target[1:] if target.startswith("/") else "xl/" + target
            ws = ET.parse(z.open(sheet_path))
            wsns = {"ns": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            raw_rows: list[list[str]] = []
            for row in ws.findall(".//ns:row", wsns):
                cells: list[str] = []
                for c in row.findall("ns:c", wsns):
                    t = c.get("t", "")
                    v = c.find("ns:v", wsns)
                    val = ""
                    if v is not None and v.text is not None:
                        val = ss.get(int(v.text), "") if t == "s" else v.text
                    cells.append(val)
                raw_rows.append(cells)
            if not raw_rows:
                return []
            headers = raw_rows[0]
            result = []
            for r in raw_rows[1:]:
                # Pad short rows
                padded = r + [""] * (len(headers) - len(r))
                result.append(dict(zip(headers, padded)))
            return result

        return {name: _read_sheet(name) for name in sheet_map}


def read_rvtools(path: str, site_label: str = "") -> tuple[list[dict], dict]:
    """
    Parse a single RVTools xlsx.
    Returns (vm_records, skip_summary).
    Each vm_record has keys: vm, group, os_str, sel_os, cfg_cpu, cfg_mem_gib,
    eff_vcpu, eff_mem_gib, instance_type, storage_gb, flags, file.
    """
    wb = _load_workbook(path)
    rows_vi   = wb.get("vInfo", [])
    rows_cpu  = wb.get("vCPU", [])
    rows_mem  = wb.get("vMemory", [])
    rows_part = wb.get("vPartition", [])

    # Determine join key: prefer VM ID, fall back to VM name
    # vInfo may not have a "VM" column (some exports use VM ID as the identifier)
    sample_vi = rows_vi[0] if rows_vi else {}
    has_vm_col = "VM" in sample_vi

    # CPU demand map: key → (overall_mhz, max_mhz, cpus)
    cpu_map: dict[str, tuple[float, float, float]] = {}
    for r in rows_cpu:
        key = r.get("VM ID") or r.get("VM", "")
        if not key or r.get("Powerstate") != "poweredOn":
            continue
        try:
            cpu_map[key] = (
                float(r.get("Overall", 0) or 0),
                float(r.get("Max", 0) or 0),
                float(r.get("CPUs", 0) or 0),
            )
        except (ValueError, TypeError):
            pass

    # Memory map: key → (active_mib, consumed_mib, size_mib)
    mem_map: dict[str, tuple[float, float, float]] = {}
    for r in rows_mem:
        key = r.get("VM ID") or r.get("VM", "")
        if not key or r.get("Powerstate") != "poweredOn":
            continue
        try:
            mem_map[key] = (
                float(r.get("Active", 0) or 0),
                float(r.get("Consumed", 0) or 0),
                float(r.get("Size MiB", 0) or 0),
            )
        except (ValueError, TypeError):
            pass

    # Partition consumed map: key → total_consumed_mib
    part_map: dict[str, float] = defaultdict(float)
    for r in rows_part:
        key = r.get("VM ID") or r.get("VM", "")
        if not key or r.get("Powerstate") != "poweredOn":
            continue
        try:
            part_map[key] += float(r.get("Consumed MiB", 0) or 0)
        except (ValueError, TypeError):
            pass

    file_label = os.path.basename(path).replace(".xlsx", "").replace("_updated", "")
    vm_records: list[dict] = []
    skip_summary: dict[str, int] = defaultdict(int)

    for r in rows_vi:
        ps  = r.get("Powerstate", "")
        tpl = r.get("Template", "")
        vm_name = r.get("VM", "")
        vm_id   = r.get("VM ID", "")
        dc      = r.get("Datacenter", site_label or file_label)
        cl      = r.get("Cluster", file_label)

        if tpl.lower() in ("true", "1"):
            skip_summary["template"] += 1
            continue
        if ps != "poweredOn":
            skip_summary["powered_off"] += 1
            continue

        try:
            cfg_cpu = int(float(r.get("CPUs", 0)))
            cfg_mem = int(float(r.get("Memory", 0)))
        except (ValueError, TypeError):
            skip_summary["parse_error"] += 1
            continue

        if cfg_cpu < 1 or cfg_cpu > 256 or cfg_mem < 128:
            skip_summary["anomalous"] += 1
            continue

        join_key = vm_id or vm_name
        display  = (vm_name or vm_id or f"{file_label}-{len(vm_records)}")
        display  = display.replace("<", "").replace(">", "").replace("&", "-")
        group    = f"{site_label or file_label}/{cl}" if cl else site_label or file_label
        os_str   = (r.get("OS according to the VMware Tools") or
                    r.get("OS according to the configuration file") or "")

        # CPU sizing
        cpu_fallback = False
        eff_vcpu = cfg_cpu
        if join_key in cpu_map:
            overall, maxmhz, cpus = cpu_map[join_key]
            if overall > 0 and maxmhz > 0 and cpus > 0:
                per_core = maxmhz / cpus
                eff_vcpu = max(1, math.ceil((overall / per_core) * 1.20))
            else:
                cpu_fallback = True
        else:
            cpu_fallback = True

        # Memory sizing
        mem_fallback = False
        eff_mem_mib = float(cfg_mem)
        if join_key in mem_map:
            active, consumed, size = mem_map[join_key]
            if active > 0:
                eff_mem_mib = active * 1.25
            elif consumed > 0:
                eff_mem_mib = consumed * 1.20
            else:
                mem_fallback = True
        else:
            mem_fallback = True

        eff_mem_gib = max(1, math.ceil(eff_mem_mib / 1024))

        # Storage sizing
        storage_src = "vPartition"
        if join_key in part_map and part_map[join_key] > 0:
            storage_gb = max(1, math.ceil((part_map[join_key] * 1.20) / 1024))
        else:
            storage_src = "vInfo_fallback"
            try:
                storage_gb = max(1, math.ceil(float(r.get("Total disk capacity MiB", 50)) / 1024))
            except (ValueError, TypeError):
                storage_gb = 50

        instance_type = pick_instance(eff_vcpu, eff_mem_gib)
        sel_os = map_os(os_str)

        flags = []
        if cpu_fallback:
            flags.append("cpu_fallback")
        if mem_fallback:
            flags.append("mem_fallback")
        if storage_src != "vPartition":
            flags.append("storage_fallback")
        if "windows 10" in os_str.lower() or "windows 11" in os_str.lower():
            flags.append("desktop_windows")
        if "centos" in os_str.lower():
            flags.append("centos_eol")
        if not os_str:
            flags.append("unknown_os")

        vm_records.append({
            "file": file_label,
            "vm": display,
            "group": group,
            "os_str": os_str,
            "sel_os": sel_os,
            "cfg_cpu": cfg_cpu,
            "cfg_mem_gib": cfg_mem // 1024,
            "eff_vcpu": eff_vcpu,
            "eff_mem_gib": eff_mem_gib,
            "instance_type": instance_type,
            "storage_gb": storage_gb,
            "flags": flags,
        })

    return vm_records, dict(skip_summary)


def rollup(vm_records: list[dict]) -> list[dict]:
    """Aggregate by (instance_type, sel_os, group) → one calculator entry each."""
    buckets: dict[tuple, dict] = {}
    for v in vm_records:
        key = (v["instance_type"], v["sel_os"], v["group"])
        if key not in buckets:
            buckets[key] = {"workload": 0, "storage_gb": 0, "vms": []}
        buckets[key]["workload"] += 1
        buckets[key]["storage_gb"] = max(buckets[key]["storage_gb"], v["storage_gb"])
        buckets[key]["vms"].append(v["vm"])

    services = []
    for (itype, sel_os, group), data in sorted(buckets.items()):
        n = data["workload"]
        desc = f"{itype} / {sel_os} / {group} ({n} VM{'s' if n > 1 else ''})"
        services.append({
            "service": "ec2Enhancement",
            "group": group,
            "config": {
                "region": None,          # filled in by caller
                "description": desc,
                "tenancy": "shared",
                "selectedOS": sel_os,
                "instanceType": itype,
                "workload": n,
                "pricingStrategy": None, # filled in by caller
                "storageType": "Storage General Purpose gp3 GB Mo",
                "storageAmount": {"value": str(data["storage_gb"]), "unit": "gb|NA"},
                "dataTransferForEC2": [
                    {"entryType": "INBOUND",      "value": "0", "unit": "gb_month", "fromRegion": "External"},
                    {"entryType": "OUTBOUND",      "value": "0", "unit": "gb_month", "toRegion":   "External"},
                    {"entryType": "INTRA_REGION",  "value": "0", "unit": "gb_month"},
                ],
            },
        })
    return services


# ─── MCP HTTP client (standalone mode) ────────────────────────────────────────

MCP_BASE = os.environ.get("MCP_SERVER_URL", "http://localhost:3000")


def _mcp_call(tool: str, args: dict) -> dict:
    url = f"{MCP_BASE}/tools/{tool}"
    body = json.dumps(args).encode()
    req = urllib.request.Request(url, data=body,
                                  headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"MCP {tool} failed {e.code}: {e.read().decode()}") from e


def create_estimate(name: str) -> str:
    result = _mcp_call("create_estimate", {"name": name})
    return result["estimate_id"]


def add_services(estimate_id: str, services: list[dict]) -> None:
    batch_size = 200
    for i in range(0, len(services), batch_size):
        batch = services[i : i + batch_size]
        result = _mcp_call("add_service", {
            "estimate_id": estimate_id,
            "services": json.dumps(batch),
        })
        errors = [r for r in result if not r.get("success")]
        if errors:
            print(f"  WARNING: {len(errors)} entries failed in batch {i // batch_size + 1}",
                  file=sys.stderr)


def export_estimate(estimate_id: str) -> str:
    result = _mcp_call("export_estimate", {"estimate_id": estimate_id})
    return result["sharable_url"]


# ─── CLI entrypoint ───────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="RVTools → AWS Pricing Calculator")
    parser.add_argument("--file", action="append", required=True,
                        help="RVTools xlsx file (repeat for multiple sites)")
    parser.add_argument("--region", default="us-east-1",
                        help="AWS region (default: us-east-1)")
    parser.add_argument("--pricing", default="on-demand",
                        help="Pricing model: on-demand, instanceSavings1yrNoUpfront, "
                             "instanceSavings3yrAllUpfront, etc.")
    parser.add_argument("--estimate-name", default="RVTools Migration Estimate",
                        help="Name for the calculator estimate")
    parser.add_argument("--windows-byol", action="store_true",
                        help="Price Windows VMs as Linux (BYOL / License Mobility)")
    parser.add_argument("--per-vm", action="store_true",
                        help="One calculator row per VM (default: rolled-up by type/OS/group)")
    args = parser.parse_args()

    all_vms: list[dict] = []
    total_skipped: dict[str, int] = defaultdict(int)

    for f in args.file:
        print(f"Reading {f}…")
        vms, skips = read_rvtools(f)
        if args.windows_byol:
            for v in vms:
                if v["sel_os"] == "windows":
                    v["sel_os"] = "linux"
                    v["flags"].append("byol_windows")
        all_vms.extend(vms)
        for k, n in skips.items():
            total_skipped[k] += n

    print(f"\nTotal VMs priced: {len(all_vms)}")
    for reason, count in sorted(total_skipped.items()):
        print(f"  Skipped ({reason}): {count}")

    if not all_vms:
        print("No priceable VMs found. Check filters and input files.")
        sys.exit(1)

    # Flag summary
    from collections import Counter
    all_flags = [f for v in all_vms for f in v["flags"]]
    for flag, count in Counter(all_flags).most_common():
        print(f"  Flag [{flag}]: {count} VMs")

    services = rollup(all_vms) if not args.per_vm else [
        {
            "service": "ec2Enhancement",
            "group": v["group"],
            "config": {
                "region": args.region,
                "description": v["vm"],
                "tenancy": "shared",
                "selectedOS": v["sel_os"],
                "instanceType": v["instance_type"],
                "workload": 1,
                "pricingStrategy": args.pricing,
                "storageType": "Storage General Purpose gp3 GB Mo",
                "storageAmount": {"value": str(v["storage_gb"]), "unit": "gb|NA"},
                "dataTransferForEC2": [
                    {"entryType": "INBOUND",     "value": "0", "unit": "gb_month", "fromRegion": "External"},
                    {"entryType": "OUTBOUND",    "value": "0", "unit": "gb_month", "toRegion":   "External"},
                    {"entryType": "INTRA_REGION","value": "0", "unit": "gb_month"},
                ],
            },
        }
        for v in all_vms
    ]

    # Apply region and pricing to all entries
    for s in services:
        s["config"]["region"] = args.region
        s["config"]["pricingStrategy"] = args.pricing

    print(f"\nCreating estimate '{args.estimate_name}'…")
    estimate_id = create_estimate(args.estimate_name)
    print(f"Estimate ID: {estimate_id}")

    print(f"Submitting {len(services)} line items…")
    add_services(estimate_id, services)

    print("Exporting…")
    url = export_estimate(estimate_id)
    print(f"\n✓ Estimate ready: {url}")


if __name__ == "__main__":
    main()
