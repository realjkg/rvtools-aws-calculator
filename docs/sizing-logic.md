# Utilization-First Sizing Logic

## Why not use configured specs?

Configured VM specs (CPUs, Memory) reflect the maximum allocated to a VM,
not what it actually uses. In mature VMware environments utilization is
typically 10–25% of configured capacity. Sizing to configured values
inflates the estimate by 4–10x for many workloads.

**Observed example (Newsday Prod):**
- FortiSIEM-VA-6.2.0.0219: 12 configured vCPUs → 2.4 effective vCPUs at
  actual demand + 20% headroom → sized to `m7i.xlarge` (4 vCPU) instead
  of a 12-vCPU instance.
- haproxy-prod: 4 GB configured → 204 MiB active → `t3.micro` instead of
  `t3.medium`.

## CPU sizing formula

```python
per_core_mhz   = vCPU_Max_MHz / vCPU_CPUs
effective_vcpu = ceil((vCPU_Overall_MHz / per_core_mhz) * 1.20)
effective_vcpu = max(effective_vcpu, 1)
```

Fallback: use configured `CPUs` from vInfo when `Overall` is 0 or absent.

## Memory sizing formula

```python
# Primary: active memory with 25% headroom
effective_mem_mib = vMemory_Active_MiB * 1.25

# Fallback 1: consumed memory
effective_mem_mib = vMemory_Consumed_MiB * 1.20

# Fallback 2: configured size (no headroom — already a ceiling)
effective_mem_mib = vInfo_Memory_MiB
```

Convert to GiB: `effective_mem_gib = max(1, ceil(effective_mem_mib / 1024))`

## Storage sizing formula

```python
# Primary: actual consumed across all partitions
storage_gb = max(1, ceil(sum(vPartition_Consumed_MiB) * 1.20 / 1024))

# Fallback 1: virtual disk capacity
storage_gb = max(1, ceil(sum(vDisk_Capacity_MiB) / 1024))

# Fallback 2: vInfo total (provisioned thin-disk allocation)
storage_gb = max(1, ceil(vInfo_Total_disk_capacity_MiB / 1024))
```

## Instance type lookup table

Memory ratio heuristic: if `effective_mem_gib / effective_vcpu > 6`,
prefer r-family (memory optimized) over m-family.

| Max vCPUs | Max mem GiB | Instance type | Family |
|---|---|---|---|
| 1  | 1   | `t3.micro`     | Burstable |
| 1  | 2   | `t3.small`     | Burstable |
| 2  | 4   | `t3.medium`    | Burstable |
| 2  | 8   | `t3.large`     | Burstable |
| 2  | 16  | `m7i.large`    | General purpose |
| 4  | 8   | `t3.xlarge`    | Burstable |
| 4  | 16  | `m7i.xlarge`   | General purpose |
| 4  | 32  | `r7i.xlarge`   | Memory optimized |
| 8  | 32  | `m7i.2xlarge`  | General purpose |
| 8  | 64  | `r7i.2xlarge`  | Memory optimized |
| 16 | 64  | `m7i.4xlarge`  | General purpose |
| 16 | 128 | `r7i.4xlarge`  | Memory optimized |
| 32 | 128 | `m7i.8xlarge`  | General purpose |
| 32 | 256 | `r7i.8xlarge`  | Memory optimized |
| 48 | 192 | `m7i.12xlarge` | General purpose |
| 64 | 256 | `m7i.16xlarge` | General purpose |
| 96 | 384 | `m7i.24xlarge` | General purpose |

Rounding rule: select the first row that satisfies **both** effective_vcpu
and effective_mem_gib constraints. For memory-heavy workloads (ratio > 6),
skip m-family rows and select the first r-family row that fits.

## Graviton

Use `m7g`, `r7g`, `t4g` variants only when the user explicitly requests
Graviton. The default is Intel (`m7i`, `r7i`, `t3`) for maximum workload
compatibility during initial migration.

## Anomaly filters (applied before sizing)

Rows that pass the filter are skipped and counted in the sizing report:

| Condition | Action |
|---|---|
| `Powerstate != "poweredOn"` | Skip |
| `Template == "True"` | Skip |
| `CPUs > 256` | Skip (host-rollup artefact) |
| `Memory < 128 MiB` | Skip (host-rollup or incomplete row) |
| `VM` and `VM ID` both empty | Skip |
