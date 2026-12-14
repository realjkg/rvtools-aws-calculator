# Known Calculator MCP Traps

Discovered empirically during the Newsday and Ralliant/Fortive migrations.
All confirmed against `aws-pricing-calculator-mcp-server` as of 2026-12.

## ec2Enhancement traps

### Wrong field name for instance count

| ❌ Rejected | ✅ Correct |
|---|---|
| `numberOfInstances` | `workload` |

`numberOfInstances` is silently rejected at `add_service` with no match
suggestion. The estimate saves at $0 for that row.

### dataTransferForEC2 must always be present

All three entry types must be included even when values are zero. Omitting
any one causes the entry to save successfully but price at $0.

```json
"dataTransferForEC2": [
  {"entryType": "INBOUND",      "value": "0", "unit": "gb_month", "fromRegion": "External"},
  {"entryType": "OUTBOUND",     "value": "0", "unit": "gb_month", "toRegion":   "External"},
  {"entryType": "INTRA_REGION", "value": "0", "unit": "gb_month"}
]
```

### pricingStrategy is strictly validated

Nothing silently falls back to On-Demand. Invalid values are rejected with
the list of valid values. Accepted shorthands:

| Shorthand | Meaning |
|---|---|
| `"on-demand"` | On-Demand |
| `"instanceSavings1yrNoUpfront"` | 1-yr EC2 Instance Savings Plan, no upfront |
| `"instanceSavings1yrAllUpfront"` | 1-yr EC2 Instance Savings Plan, all upfront |
| `"instanceSavings3yrNoUpfront"` | 3-yr EC2 Instance Savings Plan, no upfront |
| `"instanceSavings3yrAllUpfront"` | 3-yr EC2 Instance Savings Plan, all upfront |

### Reserved Instances require dedicated or host tenancy

Under `shared` tenancy, `reserved` and `convertible` are automatically
remapped to `instanceSavings` and `computeSavings`. To price actual RIs,
set `tenancy: "dedicated"`.

### add_service always appends

`add_service` never replaces. If a previous call already added rows and you
retry on the same `estimate_id`, you get duplicates that inflate the total.
If a batch fails partway through, call `create_estimate` and start fresh.

### Service key: ec2Enhancement only

Do not use `eC2Next` or `quickEstimate` — those save as read-only and
cannot be rehydrated by the calculator UI.

## vHost Speed column

In some vCenter versions `vHost.Speed` stores as a shared-string boolean
(`"True"` / `"False"`) rather than a numeric MHz value. Do not use it for
CPU math. Derive per-core MHz from `vCPU.Max / vCPU.CPUs` instead.

## xlsx path resolution

RVTools exports from recent vCenter versions use **absolute paths** in the
workbook relationship file (`/xl/worksheets/sheet1.xml` with a leading `/`).
The correct path resolution is:

```python
sheet_path = target[1:] if target.startswith("/") else "xl/" + target
```

Using `"xl/" + target` unconditionally produces
`xl//xl/worksheets/sheet1.xml` and raises `KeyError`.

## Playwright for get_estimate_cost

`get_estimate_cost` requires Playwright and Chromium installed into the MCP
server's own `node_modules`, not globally. The server runs via `npx` and
its package directory is under `~/.npm/_npx/<hash>/node_modules/`.

```bash
cd ~/.npm/_npx/<hash>/node_modules/sample-aws-pricing-calculator-mcp
npm install playwright@1.63.0
# Then restart the MCP server process
```

## RDS for PostgreSQL: columnFormIPM shape

The correct shape is a wrapped array — dotted-path keys are silently
dropped and produce a $0 estimate:

```json
"columnFormIPM": {
  "value": [{
    "Number of Nodes": {"value": "1"},
    "Instance Type":   {"value": "db.t4g.medium"},
    "Deployment Option": {"value": "Multi-AZ"},
    "TermType":        {"value": "OnDemand"},
    "undefined":       {"value": {"unit": "100", "selectedId": "%Utilized/Month"}}
  }]
}
```
