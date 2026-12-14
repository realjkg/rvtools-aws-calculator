# RVTools → AWS Pricing Calculator Field Mapping

Confirmed against RVTools 4.x exports from vCenter 8.0.3.

## Primary sheet: vInfo

Always resolve columns by **header name**, not position. RVTools adds and
reorders columns across versions.

| vInfo column | Calculator field | Transformation |
|---|---|---|
| `VM` | `description` | Strip `<`, `>`, `&`; use VM ID to disambiguate duplicates |
| `Powerstate` | Filter | Keep `poweredOn` only |
| `Template` | Filter | Exclude `True` / `1` |
| `CPUs` | Instance type lookup | Used as fallback when vCPU demand data absent |
| `Memory` | Instance type lookup | MiB; used as fallback when vMemory data absent |
| `Total disk capacity MiB` | `storageAmount` | Last-resort fallback; prefer vPartition |
| `OS according to the VMware Tools` | `selectedOS` | See os-mapping.md |
| `OS according to the configuration file` | `selectedOS` | Fallback if Tools column empty |
| `Datacenter` | `group` (top level) | |
| `Cluster` | `group` (second level) | Combined: `Datacenter/Cluster` |
| `VM ID` | Join key for vCPU/vMemory/vPartition | Preferred over VM name (more stable) |

## Utilization sheet: vCPU

| vCPU column | Used for | Notes |
|---|---|---|
| `VM ID` / `VM` | Join key | Match to vInfo VM ID |
| `Overall` | CPU demand in MHz | Key sizing input |
| `Max` | Max MHz capacity | `Max / CPUs` = per-core MHz |
| `CPUs` | Configured count | Used in per-core MHz calc |

**Do not use** `vHost.Speed` for per-core MHz — it stores as a boolean
string (`"True"`) in some vCenter versions. Derive it from `vCPU.Max / vCPU.CPUs`.

## Utilization sheet: vMemory

| vMemory column | Used for | Notes |
|---|---|---|
| `VM ID` / `VM` | Join key | |
| `Active` | Actual active memory MiB | Primary sizing input |
| `Consumed` | Consumed memory MiB | Fallback when Active = 0 |
| `Size MiB` | Configured size | Last-resort fallback |

## Storage sheet: vPartition

| vPartition column | Used for | Notes |
|---|---|---|
| `VM ID` / `VM` | Join key | |
| `Consumed MiB` | Actual disk used | Sum all partitions per VM |
| `Capacity MiB` | Partition size | Not used unless Consumed = 0 |

## Fallback chain

```
CPU:     vCPU.Overall → vInfo.CPUs
Memory:  vMemory.Active → vMemory.Consumed → vInfo.Memory
Storage: vPartition.Consumed → vDisk.Capacity → vInfo.Total disk capacity MiB
```

## Calculator ec2Enhancement field names

| Field | Correct name | Common mistake |
|---|---|---|
| Instance count | `workload` | `numberOfInstances` — REJECTED |
| Storage type | `storageType` | Must match option ID exactly |
| Data transfer | `dataTransferForEC2` | Must include all 3 entry types even at 0 |
| Pricing model | `pricingStrategy` | Strictly validated; no silent fallback |
