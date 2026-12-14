# RVTools → AWS Pricing Calculator

A reusable Kiro agent toolkit that reads VMware **RVTools** `.xlsx` exports
and produces an **AWS Pricing Calculator** estimate, sized to actual
utilization rather than configured VM specs.

Built and validated against real Newsday (296 VMs) and Ralliant/Fortive
(510 VMs across Invetech, Qualitrol, Sensing, Tektronix) environments.

---

## What this repo contains

| Path | Purpose |
|---|---|
| `.kiro/steering/rvtools-to-aws-calculator.md` | Steering file — loads into every Kiro session automatically |
| `scripts/rvtools_to_calculator.py` | Standalone Python script — reads RVTools, calls the calculator MCP tools |
| `scripts/spw_loe_writer.py` | Writes LoE staffing rows into a Presidio/Kyndryl-style SPW pricing template |
| `sample_data/RVTools_vInfo_Generic_Test_Data.xlsx` | Generic 388-VM RVTools export for testing (no customer data) |
| `docs/field-mapping.md` | Column-by-column RVTools → EC2 field mapping with confirmed values |
| `docs/sizing-logic.md` | Utilization-first sizing algorithm with worked examples |
| `docs/os-mapping.md` | VMware Tools OS string → `selectedOS` mapping table |
| `docs/known-traps.md` | Calculator MCP field traps discovered empirically |

---

## Quick start

### Prerequisites

- [Kiro](https://kiro.dev) with the `aws-pricing-calculator-mcp-server` MCP
  connected
- Python 3.9+
- An RVTools `.xlsx` export from your environment

### 1. Install the steering file

Copy `.kiro/steering/rvtools-to-aws-calculator.md` into your Kiro steering
directory:

```bash
cp .kiro/steering/rvtools-to-aws-calculator.md ~/.kiro/steering/
```

From that point, every Kiro session loads the full field mapping, sizing
logic, OS mapping, calculator traps, and workflow automatically — no
re-discovery required.

### 2. Run via Kiro (recommended)

Open Kiro and say:

```
Build a Pricing Calculator estimate from <path/to/RVTools_export.xlsx>,
us-east-1, On-Demand.
```

Kiro will read the file, apply utilization-first sizing, and return a
shareable calculator URL.

### 3. Run the standalone script

```bash
python3 scripts/rvtools_to_calculator.py \
  --file path/to/RVTools_export.xlsx \
  --region us-east-1 \
  --pricing on-demand \
  --estimate-name "My Migration Estimate"
```

The script outputs a shareable `calculator.aws` URL.

---

## How sizing works

The script sizes each VM to **actual consumption**, not configured specs:

```
effective_vcpu  = (vCPU_Overall_MHz / (vCPU_Max_MHz / vCPU_CPUs)) × 1.20
effective_mem   = vMemory_Active_MiB × 1.25
storage_GB      = sum(vPartition_Consumed_MiB per VM) × 1.20 / 1024
```

Fallback chain when utilization data is absent:
- CPU: configured `CPUs` from vInfo
- Memory: `Consumed` → `Size MiB` from vInfo
- Storage: `vDisk Capacity MiB` → `Total disk capacity MiB` from vInfo

See `docs/sizing-logic.md` for the full instance type lookup table and
worked examples.

---

## Generating both a US-only and US+India blended SPW

```bash
python3 scripts/spw_loe_writer.py \
  --source  path/to/SPW-template.xlsx \
  --vm-count 529 \
  --output-us      "$(date +%Y-%m-%d)-SPW-US-Only.xlsx" \
  --output-blended "$(date +%Y-%m-%d)-SPW-US-India-Blended.xlsx"
```

The script writes staffing rows (Discipline / Resource Level / Delivery
Theatre / monthly hours) into the `Consolidated SPW` sheet. All rate
lookups, cost, and margin formulas in the template drive themselves.

---

## Transferability

Everything in this repo is intentionally generic:

- The steering file contains no customer names, IP addresses, or proprietary
  data.
- The sample RVTools file uses synthetic VM names and IPs
  (`*.example.invalid`).
- Rates in `List Rates` are read from whatever SPW template you supply —
  nothing is hardcoded.
- The sizing table covers the full EC2 general-purpose and memory-optimized
  range from `t3.micro` to `m7i.24xlarge` / `r7i.8xlarge`.

Any architect or practitioner can clone this repo, drop in their own RVTools
export, and get a priced calculator estimate in one Kiro prompt.

---

## Tested environments

| Customer | VMs | vCPU utilization data | vPartition data |
|---|---|---|---|
| Newsday (Prod) | 296 | 283/296 populated | 100% populated |
| Newsday (DR) | 33 | Partial | 100% populated |
| Ralliant/Fortive (Invetech, Qualitrol, Sensing, Tektronix) | 510 | Partial (VM ID key) | 100% populated |

---

## FinOps note — Reserved Instance savings

The all-On-Demand estimate is a ceiling. For steady-state workloads migrated
to AWS, Convertible Reserved Instances reduce cost significantly:

| Commitment | Saving vs On-Demand |
|---|---|
| 1-year no upfront | ~31% |
| 1-year all upfront | ~40% |
| 3-year no upfront | ~54% |
| 3-year all upfront | ~60% |

To generate RI-priced estimates, change `--pricing` to
`instanceSavings1yrNoUpfront` or `instanceSavings3yrAllUpfront` when
running the script, or tell Kiro which pricing model to use.

---

## Contributing

Pull requests welcome. If you encounter a RVTools version with different
column layouts or a calculator field name that has changed, open an issue
with the sheet headers and the field rejection error.
