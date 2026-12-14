#!/usr/bin/env python3
"""
spw_loe_writer.py
─────────────────
Writes Level of Effort staffing rows into a Presidio/Kyndryl-style
Statement of Work Pricing (SPW) workbook.

Produces two output files:
  1. US-Only     — all resources delivered from the US
  2. US+India    — US delivery leads + India execution team (blended rate)

The script writes only the input cells the template expects:
  A = Discipline, B = Resource Level, C = Delivery Theatre,
  I–T = monthly hours (Month 1–12).

All rate lookups (List Rate, Extended Rate, Cost Rate) and financial
calculations (Total Hours, Extended Price, Margin) are driven by the
existing formula rows already in the template — this script never
overwrites formulas.

Usage
-----
python3 spw_loe_writer.py \\
  --source  path/to/SPW-template.xlsx \\
  --vm-count 529 \\
  --output-us      "$(date +%Y-%m-%d)-SPW-US-Only.xlsx" \\
  --output-blended "$(date +%Y-%m-%d)-SPW-US-India-Blended.xlsx"

Requirements
------------
Python 3.9+, openpyxl >= 3.0
  pip install openpyxl
"""

import argparse
import math
import shutil
import sys
from typing import NamedTuple

try:
    import openpyxl
except ImportError:
    sys.exit("openpyxl is required: pip install openpyxl")


# ─── LoE row type ─────────────────────────────────────────────────────────────

class LoERow(NamedTuple):
    discipline: str       # matches Practice column in List Rates sheet
    role: str             # matches Role column in List Rates sheet
    region: str           # "US" or "India" or "Romania"
    monthly_hours: list   # 12 values, one per month


# ─── Phase model ──────────────────────────────────────────────────────────────
# Phase 1  Month 1–2  : Discovery, Assessment, Planning, Factory Setup
# Phase 2  Month 3–8  : Migration Execution (~vm_count/6 VMs/month)
# Phase 3  Month 9–11 : Hypercare & Handover
# Phase 4  Month 12   : Project close, final reporting


def _loe_us_only(vm_count: int) -> list[LoERow]:
    """Full US delivery team scaled to vm_count."""
    # For 529 VMs we use 4 Cloud Migration Engineers in execution.
    # For <200 VMs use 2, for 200-400 use 3, for 400+ use 4.
    eng_count = max(2, math.ceil(vm_count / 130))

    rows = [
        LoERow("Program_Management",         "Program Manager",           "US",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 120, 80,  40]),
        LoERow("Client_Engagement_Services", "Senior Project Manager",    "US",
               [160, 160, 160, 160, 160, 160, 160, 160, 160, 160, 80,  40]),
        LoERow("Modern_Platforms_Advisory",  "Architect",                 "US",
               [160, 160, 120, 120, 80,  80,  80,  80,  40,  40,  0,   0 ]),
        LoERow("Cloud_Infrastructure",       "Architect",                 "US",
               [160, 160, 160, 160, 160, 160, 120, 120, 80,  80,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Senior Engineer",           "US",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Senior Engineer",           "US",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Technical Engagement Manager", "US",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("DevOps_Platforms",           "Architect",                 "US",
               [80,  80,  120, 120, 120, 120, 80,  80,  40,  40,  0,   0 ]),
        LoERow("DevOps_Platforms",           "Senior Engineer",           "US",
               [40,  80,  160, 160, 160, 160, 160, 160, 80,  80,  40,  0 ]),
        LoERow("Virtualization",             "Senior Engineer",           "US",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Virtualization",             "Senior Engineer",           "US",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
    ]
    # Add Cloud Migration Engineers scaled to vm_count
    for _ in range(eng_count):
        rows.append(LoERow(
            "Cloud_Infrastructure", "Cloud Migration Engineer", "US",
            [40,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0],
        ))
    return rows


def _loe_us_india(vm_count: int) -> list[LoERow]:
    """US leads + India execution team, blended delivery."""
    eng_count = max(3, math.ceil(vm_count / 100))  # India engineers = more per vm

    rows = [
        # US leads
        LoERow("Program_Management",         "Program Manager",           "US",
               [80,  80,  120, 120, 120, 120, 80,  80,  80,  80,  40,  40]),
        LoERow("Client_Engagement_Services", "Senior Project Manager",    "US",
               [160, 160, 160, 160, 160, 160, 160, 160, 160, 160, 80,  40]),
        LoERow("Modern_Platforms_Advisory",  "Architect",                 "US",
               [160, 160, 80,  80,  40,  40,  40,  40,  40,  40,  0,   0 ]),
        LoERow("Cloud_Infrastructure",       "Architect",                 "US",
               [160, 160, 120, 120, 80,  80,  80,  80,  40,  40,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Technical Engagement Manager", "US",
               [80,  80,  120, 120, 120, 120, 80,  80,  80,  40,  40,  0 ]),
        LoERow("DevOps_Platforms",           "Architect",                 "US",
               [80,  80,  80,  80,  80,  80,  40,  40,  40,  40,  0,   0 ]),
        # India execution
        LoERow("Cloud_Infrastructure",       "Architect",                 "India",
               [80,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Senior Engineer",           "India",
               [40,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Senior Engineer",           "India",
               [40,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Cloud_Infrastructure",       "Technical Engagement Manager", "India",
               [40,  80,  160, 160, 160, 160, 160, 160, 80,  80,  40,  0 ]),
        LoERow("DevOps_Platforms",           "Senior Engineer",           "India",
               [40,  80,  160, 160, 160, 160, 160, 160, 80,  80,  40,  0 ]),
        LoERow("Virtualization",             "Senior Engineer",           "India",
               [40,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
        LoERow("Virtualization",             "Senior Engineer",           "India",
               [40,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0 ]),
    ]
    for _ in range(eng_count):
        rows.append(LoERow(
            "Cloud_Infrastructure", "Cloud Migration Engineer", "India",
            [40,  80,  160, 160, 160, 160, 160, 160, 120, 80,  40,  0],
        ))
    return rows


# ─── Writer ───────────────────────────────────────────────────────────────────

MONTH_COLS = list("IJKLMNOPQRST")   # I=Month1 … T=Month12
FIRST_DATA_ROW = 8                  # Rows 3-7 are pre-populated in the template


def write_spw(src: str, dst: str, loe_rows: list[LoERow], scenario_label: str) -> None:
    shutil.copy2(src, dst)
    wb = openpyxl.load_workbook(dst, keep_vba=True)
    ws = wb["Consolidated SPW"]

    for i, row in enumerate(loe_rows):
        r = FIRST_DATA_ROW + i
        ws[f"A{r}"] = row.discipline
        ws[f"B{r}"] = row.role
        ws[f"C{r}"] = row.region
        for col, hrs in zip(MONTH_COLS, row.monthly_hours):
            ws[f"{col}{r}"] = hrs if hrs > 0 else None

    # Stamp scenario name if Settings-Results sheet exists
    if "Settings-Results" in wb.sheetnames:
        wb["Settings-Results"]["B3"] = scenario_label

    wb.save(dst)
    total_hrs = sum(sum(row.monthly_hours) for row in loe_rows)
    print(f"  Saved: {dst}")
    print(f"  Rows: {len(loe_rows)} | Total hours: {total_hrs:,}")


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Write LoE staffing rows into an SPW workbook.")
    parser.add_argument("--source", required=True, help="Path to the SPW template xlsx (not modified)")
    parser.add_argument("--vm-count", type=int, default=529, help="Number of VMs to migrate")
    parser.add_argument("--output-us",      default="SPW-US-Only.xlsx",    help="Output path for US-only estimate")
    parser.add_argument("--output-blended", default="SPW-US-India-Blended.xlsx", help="Output path for blended estimate")
    args = parser.parse_args()

    print(f"Source: {args.source}")
    print(f"VM count: {args.vm_count}")

    us_rows    = _loe_us_only(args.vm_count)
    blend_rows = _loe_us_india(args.vm_count)

    print(f"\nUS-Only ({len(us_rows)} resources):")
    write_spw(args.source, args.output_us, us_rows,
              f"{args.vm_count} VM Migration - US Only")

    print(f"\nUS+India Blended ({len(blend_rows)} resources):")
    write_spw(args.source, args.output_blended, blend_rows,
              f"{args.vm_count} VM Migration - US+India Blended")

    print("\nDone.")


if __name__ == "__main__":
    main()
