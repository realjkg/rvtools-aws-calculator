# RVTools to AWS Pricing Calculator

This steering file tells the agent how to read RVTools `.xlsx` exports and
translate them into AWS Pricing Calculator estimates using the
`aws-pricing-calculator-mcp-server` tools. It is based on files directly
inspected in this workspace: a generic test export and two Newsday site
exports (Prod and DR).

---

## Workflow

Before reading any file, confirm all four of these with the user:

1. Which RVTools file(s) to use.
2. Target AWS region (e.g. `us-east-1`).
3. Pricing model: On-Demand, 1-year Savings Plan, or 3-year Savings Plan.
4. Windows licensing: does the customer have Windows Server licenses with
   Software Assurance eligible for License Mobility? (Yes: price Windows VMs
   as Linux + note them separately. No: use included AWS Windows pricing.)

Then execute:

1. Read `vInfo`, `vCPU`, `vMemory`, and `vPartition` sheets.
2. Build a per-VM record by joining on the `VM` column.
3. Filter to powered-on, non-template VMs (see Filter Rules).
4. Size each VM using utilization-first logic (see Sizing Logic).
5. Compute storage from `vPartition` consumed data (see Storage).
6. Map OS strings to `selectedOS` values (see OS Mapping).
7. Call `create_estimate`.
8. Build the services array -- rolled-up by default (see Grouping and
   Rollup), per-VM only if the user asks.
9. Call `add_service` in batches of up to 200 entries.
10. Call `export_estimate` and return the shareable URL.
11. Call `get_estimate_cost` only if the user explicitly asks for the
    computed monthly total (requires Playwright; see Cost Retrieval).

---

## Reading RVTools Files

RVTools exports are `.xlsx` files. Read them with Python's `zipfile` +
`xml.etree.ElementTree` -- no third-party library needed. Shared strings
live in `xl/sharedStrings.xml`; sheet paths come from
`xl/_rels/workbook.xml.rels`. Cells with `t="s"` are shared-string
references; all others are literal values.

**Always resolve columns by header name, not by position.** RVTools versions
add and reorder columns without notice.

Key sheets and their purpose:

| Sheet | Purpose |
|---|---|
| `vInfo` | One row per VM -- power state, configured CPU/memory, OS, disk total |
| `vCPU` | One row per VM -- CPU demand in MHz (`Overall`), configured `CPUs`, `Max` MHz |
| `vMemory` | One row per VM -- `Active` memory MiB, `Consumed` memory MiB, `Size MiB` |
| `vPartition` | One row per partition -- `Consumed MiB`, `Capacity MiB`, `Free %` per mount |
| `vDisk` | One row per virtual disk -- `Capacity MiB` per disk (use when vPartition is absent) |
| `vHost` | Physical host inventory -- not used for EC2 sizing |

When the user provides separate Prod and DR files (as with the Newsday case),
process them independently and assign each to a distinct calculator group so
costs remain separated.

**Important:** The `vHost` `Speed` and `CPU Model` columns are stored as
shared-string booleans in some vCenter versions and will read as `"True"` or
`"False"` rather than a numeric MHz value. Do not use `vHost` Speed for CPU
math. Use `vCPU Max` divided by `vCPU CPUs` to derive per-core MHz instead.

---

## Filter Rules

Apply all of the following before sizing. Process in order.

1. `Powerstate == "poweredOn"` -- skip powered-off and suspended VMs.
2. `Template` not in `("True", "1", "true")` -- skip VM templates.
3. `CPUs` is a positive integer between 1 and 256 inclusive, **and** `Memory`
   is a positive integer >= 512 MiB -- rows outside these bounds are
   host-rollup artefacts or corrupt entries; flag them.
4. `Connection state == "connected"` (when the column is present) -- skip
   orphaned or disconnected inventory entries.

Skipped rows must be reported as a summary at the end, not silently dropped:

> "14 VMs skipped: 9 powered-off, 3 templates, 2 anomalous sizing (CPUs=4096)"

---

## Utilization-First Sizing Logic

Size to actual consumption, not configured values. This is the most important
accuracy improvement over using `vInfo` alone.

### Step 1 -- Determine effective vCPUs needed

Use `vCPU` sheet columns `Overall` (MHz demand), `Max` (total MHz capacity),
and `CPUs` (configured count).

```
per_core_mhz   = Max / CPUs
effective_vcpu = (Overall / per_core_mhz) * 1.20   # 20% headroom
```

- Round `effective_vcpu` up to the nearest whole number, minimum 1.
- If `Overall` is 0 or missing for a powered-on VM, fall back to configured
  `CPUs` from `vInfo` and note the VM name in the sizing report.
- 283 of 296 powered-on Prod VMs have non-zero `Overall` values confirmed.

**Observed example:** FortiSIEM-VA-6.2.0.0219 -- 12 configured vCPUs,
4169 MHz demand out of 25140 MHz max = 2.4 effective vCPUs (+20% headroom),
sized to 4 vCPUs (next standard size up). Configured sizing would price it
as a 12-vCPU instance.

### Step 2 -- Determine effective memory needed

Use `vMemory` sheet columns `Active` (MiB), `Consumed` (MiB), `Size MiB`.

```
effective_mem_mib = Active * 1.25     # 25% headroom on active
```

- If `Active` is 0, use `Consumed * 1.20` as fallback.
- If both are 0, use configured `Size MiB` from `vInfo` and note the VM.
- All 296 powered-on Prod VMs have non-zero `Active` and `Consumed` confirmed.

**Observed example:** haproxy-prod -- 4096 MiB configured, 204 MiB active,
255 MiB effective, rounds to 1 GB minimum = `t3.micro`. Without utilization
data it would price as a `t3.medium` (4 GB).

### Step 3 -- Map (effective_vcpu, effective_mem_gib) to instance type

Convert `effective_mem_mib` to GiB: `effective_mem_gib = ceil(effective_mem_mib / 1024)`, minimum 1.

Apply the memory ratio heuristic first:
- If `effective_mem_gib / effective_vcpu > 6` -- use r-family (memory optimized).
- Otherwise -- use m-family or t-family (general purpose / burstable).

Then use this table (round up to the next row that satisfies **both**
effective_vcpu and effective_mem_gib):

| Max vCPUs | Max mem GiB | Instance type | Family |
|---|---|---|---|
| 1 | 1 | `t3.micro` | Burstable |
| 1 | 2 | `t3.small` | Burstable |
| 2 | 4 | `t3.medium` | Burstable |
| 2 | 8 | `t3.large` | Burstable |
| 2 | 16 | `m7i.large` | General purpose |
| 4 | 8 | `t3.xlarge` | Burstable |
| 4 | 16 | `m7i.xlarge` | General purpose |
| 4 | 32 | `r7i.xlarge` | Memory optimized |
| 8 | 32 | `m7i.2xlarge` | General purpose |
| 8 | 64 | `r7i.2xlarge` | Memory optimized |
| 16 | 64 | `m7i.4xlarge` | General purpose |
| 16 | 128 | `r7i.4xlarge` | Memory optimized |
| 32 | 128 | `m7i.8xlarge` | General purpose |
| 32 | 256 | `r7i.8xlarge` | Memory optimized |
| 48 | 192 | `m7i.12xlarge` | General purpose |
| 64 | 256 | `m7i.16xlarge` | General purpose |
| 96 | 384 | `m7i.24xlarge` | General purpose |

Use Graviton variants (`m7g`, `r7g`, `t4g`) only when the user explicitly
requests it.

---

## Storage

Use `vPartition` consumed data as the primary source. This reflects actual
disk usage rather than provisioned thin-disk allocation, which is typically
50-90% lower for mature VMware environments.

### Primary: vPartition consumed

```python
# Join vPartition to vInfo on VM name
# Sum Consumed MiB across all partitions per VM
consumed_mib = sum(row['Consumed MiB'] for row in vm_partitions)
storage_gb   = ceil((consumed_mib * 1.20) / 1024)   # 20% headroom
storage_gb   = max(storage_gb, 1)                    # minimum 1 GB
```

Confirmed: all 911 powered-on partition rows in Prod have non-zero
`Consumed MiB`.

### Fallback: vDisk capacity

If `vPartition` is absent or has no rows for a VM, sum `Capacity MiB` from
`vDisk` per VM and apply the same headroom formula.

### Last resort: vInfo total

If neither `vPartition` nor `vDisk` has data for a VM, use
`Total disk capacity MiB` from `vInfo` with no additional headroom (it is
already the provisioned ceiling). Flag the VM name in the sizing report.

### Calculator fields

```json
"storageType":   "Storage General Purpose gp3 GB Mo",
"storageAmount": {"value": "<storage_gb>", "unit": "gb|NA"}
```

---

## OS String to `selectedOS` Mapping

Use `OS according to the VMware Tools` (preferred). Fall back to
`OS according to the configuration file` only when the Tools column is empty.
Match case-insensitively using substring rules.

| OS string contains | `selectedOS` | Notes |
|---|---|---|
| `Windows Server` | `windows` | All Server versions |
| `Windows 10` | `windows` | Desktop -- flag for licensing review |
| `Windows 11` | `windows` | Desktop -- flag for licensing review |
| `Red Hat Enterprise Linux` | `rhel` | All RHEL versions |
| `CentOS` | `linux` | Not a separate calculator option; flag EOL |
| `Oracle Linux` | `linux` | |
| `SUSE Linux Enterprise` | `suse` | All SLES versions |
| `Debian` | `linux` | |
| `Ubuntu` | `linux` | |
| `Amazon Linux` | `linux` | |
| `VMware Photon OS` | `linux` | |
| `FreeBSD` | `linux` | No BSD option; flag for review |
| `Other.*Linux` | `linux` | Covers "Other 2.6.x", "3.x", "5.x", etc. |
| *(empty or unrecognized)* | `linux` | Flag VM name in report |

Full OS strings confirmed in these workspace files and their mappings:

```
"Microsoft Windows Server 2016 (64-bit)"          -> windows
"Microsoft Windows Server 2016 or later (64-bit)" -> windows
"Microsoft Windows Server 2022 (64-bit)"          -> windows
"Microsoft Windows 10 (64-bit)"                   -> windows (flag: desktop OS)
"Microsoft Windows 11 (64-bit)"                   -> windows (flag: desktop OS)
"Red Hat Enterprise Linux 7 (64-bit)"             -> rhel
"Red Hat Enterprise Linux 8 (64-bit)"             -> rhel
"Red Hat Enterprise Linux 9 (64-bit)"             -> rhel
"SUSE Linux Enterprise 11 (64-bit)"               -> suse
"SUSE Linux Enterprise 15 (64-bit)"               -> suse
"CentOS 8 (64-bit)"                               -> linux (flag: CentOS EOL)
"Other 2.6.x Linux (64-bit)"                      -> linux
"Other 3.x Linux (64-bit)"                        -> linux
"Other 3.x or later Linux (64-bit)"               -> linux
"Other 5.x Linux (64-bit)"                        -> linux
"Other Linux (64-bit)"                            -> linux
"VMware Photon OS (64-bit)"                       -> linux
"FreeBSD (64-bit)"                                -> linux (flag: no BSD option)
""                                                -> linux (flag: unknown OS)
```

### Windows licensing decision

Ask this before building the estimate when any Windows VMs are present:

> "Does the customer have Windows Server licenses with Software Assurance
> eligible for AWS License Mobility?"

- **No (default):** use `selectedOS: "windows"`. AWS-included licensing is
  priced into the instance cost.
- **Yes (BYOL):** use `selectedOS: "linux"` for those VMs and add a separate
  note or calculator line for the licensing cost. This avoids double-counting.

---

## Grouping and Rollup

### Group structure

Use `Datacenter/Cluster` as the calculator `group`. This creates nested
folders that mirror the vSphere hierarchy.

When processing multiple RVTools files for separate sites, prefix with the
site label: `"Newsday-Prod/CCD"`, `"Newsday-DR/CCD"`.

### Default: rolled-up view

By default, aggregate VMs that share the same `(instanceType, selectedOS,
group)` into a single calculator entry with `workload: N`. This produces a
readable estimate with manageable line counts.

```python
key = (instance_type, selected_os, group)
rollup[key]['workload'] += 1
rollup[key]['storage_gb'] = max(rollup[key]['storage_gb'], vm_storage_gb)
# Use the largest storage value within the group as representative
```

Set `description` to reflect the rollup, e.g.:
`"m7i.xlarge / windows / Production-CCD (8 VMs)"`.

### Per-VM detail (opt-in)

If the user asks for a per-VM estimate, create one entry per VM with
`workload: 1` and `description` set to the VM name. For large inventories
(>300 VMs), warn that the calculator URL will be long and may render slowly.

---

## Calculator Service Fields (ec2Enhancement)

The correct service key is `ec2Enhancement`. Do **not** use `eC2Next` or
`quickEstimate` -- those save as read-only and cannot be rehydrated by the
calculator UI.

### Required fields with confirmed correct names

| Field | Type | Value / notes |
|---|---|---|
| `region` | string | e.g. `"us-east-1"` |
| `description` | string | VM name or rollup label; strip `<`, `>`, `&` |
| `tenancy` | dropdown | `"shared"` for all standard VMs |
| `selectedOS` | dropdown | From OS mapping above |
| `instanceType` | ec2InstanceSearch | e.g. `"m7i.xlarge"` |
| `workload` | number | **Instance count.** Use `workload`, NOT `numberOfInstances` -- that name is rejected at `add_service` |
| `pricingStrategy` | ec2AdvPricingStrategyV2 | `"on-demand"`, `"instanceSavings3yrAllUpfront"`, etc. |
| `storageType` | dropdown | `"Storage General Purpose gp3 GB Mo"` |
| `storageAmount` | fileSize | `{"value": "<n>", "unit": "gb|NA"}` |
| `dataTransferForEC2` | array | Required even at zero -- see shape below |

### dataTransferForEC2 -- required shape

All three entry types must be present even when their values are zero.
Omitting any one causes the estimate to save but price incorrectly.

```json
[
  {"entryType": "INBOUND",      "value": "0", "unit": "gb_month", "fromRegion": "External"},
  {"entryType": "OUTBOUND",     "value": "0", "unit": "gb_month", "toRegion": "External"},
  {"entryType": "INTRA_REGION", "value": "0", "unit": "gb_month"}
]
```

### Pricing strategy shorthands

| User request | `pricingStrategy` value |
|---|---|
| On-Demand | `"on-demand"` |
| 1-year Savings Plan, no upfront | `{"model":"instanceSavings","term":"1 Year","upfrontPayment":"None"}` |
| 3-year Savings Plan, no upfront | `{"model":"instanceSavings","term":"3 Year","upfrontPayment":"None"}` |
| 1-year Savings Plan, all upfront | `{"model":"instanceSavings","term":"1 Year","upfrontPayment":"All"}` |
| 3-year Savings Plan, all upfront | `{"model":"instanceSavings","term":"3 Year","upfrontPayment":"All"}` |

`pricingStrategy` is validated strictly at `add_service`. Invalid values are
rejected -- nothing silently falls back to On-Demand.

### Known traps (confirmed empirically)

- `numberOfInstances` is **not a valid field** and is rejected at `add_service`.
  Use `workload` for instance count.
- `dataTransferForEC2` must be present even at zero values.
- For shared tenancy, `reserved` and `convertible` are remapped to
  `instanceSavings` and `computeSavings` automatically.
- `utilization` is not a top-level form field. Pass it as the top-level key
  `utilization: "N"` (string, 1-100) and the tool routes it into the pricing
  strategy component.
- `add_service` always appends. Never retry onto the same `estimate_id` after
  a partial failure -- call `create_estimate` and start fresh instead.
- Batch size limit: split into calls of 200 entries or fewer for inventories
  larger than 200 VMs.

### Full entry shape

```json
{
  "service": "ec2Enhancement",
  "group": "Datacenter/Cluster",
  "config": {
    "region": "us-east-1",
    "description": "m7i.xlarge / windows / Production-CCD (8 VMs)",
    "tenancy": "shared",
    "selectedOS": "windows",
    "instanceType": "m7i.xlarge",
    "workload": 8,
    "pricingStrategy": "on-demand",
    "storageType": "Storage General Purpose gp3 GB Mo",
    "storageAmount": {"value": "150", "unit": "gb|NA"},
    "dataTransferForEC2": [
      {"entryType": "INBOUND",      "value": "0", "unit": "gb_month", "fromRegion": "External"},
      {"entryType": "OUTBOUND",     "value": "0", "unit": "gb_month", "toRegion": "External"},
      {"entryType": "INTRA_REGION", "value": "0", "unit": "gb_month"}
    ]
  }
}
```

---

## Sizing Report

Always produce a sizing report alongside the estimate. Include:

1. Total VMs in file, VMs priced, VMs skipped (with reason counts).
2. For each VM sized using utilization data: configured vs. effective
   instance type, noting any significant downsizes.
3. VMs that fell back to configured sizing (no CPU demand data).
4. VMs with unknown or flagged OS strings.
5. VMs with desktop Windows OS (10/11) -- likely need a different licensing
   discussion.
6. VMs running CentOS or FreeBSD -- flag for OS modernization conversation.
7. Any VM whose storage came from vInfo fallback rather than vPartition.

---

## Cost Retrieval

`get_estimate_cost` requires Playwright and Chromium. The MCP server treats
these as optional and checks at runtime. If `cost_available: false` with
`reason: "playwright-missing"`, install into the MCP server's own package
directory (not globally) -- the server runs via `npx` and its directory is:

```
~/.npm/_npx/<hash>/node_modules/sample-aws-pricing-calculator-mcp/
```

Install:
```bash
cd ~/.npm/_npx/<hash>/node_modules/sample-aws-pricing-calculator-mcp
npm install playwright@1.63.0
```

The MCP server must restart after installation. After restart, call
`get_estimate_cost` with the estimate ID or the full shareable URL.

---

## Anomaly Handling

| Condition | Action |
|---|---|
| `CPUs > 256` or `Memory < 512 MiB` on a powered-on non-template VM | Skip; flag as likely host-rollup row |
| `OS according to the VMware Tools` empty | Use `linux`; flag VM name |
| Desktop Windows OS (Windows 10 / 11) | Map to `windows`; flag for licensing review |
| CentOS or FreeBSD guest | Map to `linux`; flag for OS modernization discussion |
| `Consumed MiB` = 0 in vPartition | Fall back to vDisk then vInfo; flag VM name |
| `Overall` = 0 in vCPU for a powered-on VM | Fall back to configured CPUs; flag VM name |
| `Active` and `Consumed` = 0 in vMemory | Fall back to configured `Size MiB`; flag VM name |
| VM name contains `<`, `>`, or `&` | Strip or replace before passing to `description` |
| Duplicate VM names within the same file | Append the `VM ID` value to disambiguate |

---

## Files Observed in This Workspace

| File | Location | Powered-on non-template VMs |
|---|---|---|
| `RVTools_vInfo_Generic_Test_Data.xlsx` | `~/Downloads/` | 357 |
| `RVTools_export_all_2026-10-07_Prod.xlsx` | `~/Documents/Presidio AWS/VOTC - Newsday/RVTools/` | 296 |
| `RVTools_export_all_2026-10-07_DR.xlsx` | `~/Documents/Presidio AWS/VOTC - Newsday/RVTools/` | 33 |

Utilization data availability confirmed in the Prod file:
- `vCPU Overall` (CPU demand MHz): 283 / 296 VMs populated
- `vMemory Active`: 296 / 296 VMs populated
- `vMemory Consumed`: 296 / 296 VMs populated
- `vPartition Consumed MiB`: 911 partition rows, all non-zero
