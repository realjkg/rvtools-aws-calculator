# VMware Tools OS String → AWS Calculator `selectedOS` Mapping

The `OS according to the VMware Tools` column produces free-text strings.
Match case-insensitively using substring rules in this order.

| OS string contains | `selectedOS` | Notes |
|---|---|---|
| `Windows Server` | `windows` | All Server versions |
| `Windows 10` | `windows` | Desktop — flag for licensing review |
| `Windows 11` | `windows` | Desktop — flag for licensing review |
| `Red Hat Enterprise Linux` | `rhel` | All RHEL versions |
| `SUSE Linux Enterprise` | `suse` | All SLES versions |
| `CentOS` | `linux` | Not a separate option; flag EOL status |
| `Oracle Linux` | `linux` | |
| `Debian` | `linux` | |
| `Ubuntu` | `linux` | |
| `Amazon Linux` | `linux` | |
| `VMware Photon OS` | `linux` | Includes Photon CRX (160 MiB VMs) |
| `FreeBSD` | `linux` | No BSD option; flag for review |
| `Other.*Linux` | `linux` | Covers "Other 2.6.x", "3.x", "5.x", etc. |
| *(empty or unrecognized)* | `linux` | Flag VM name in report |

## Strings confirmed in production exports

```
"Microsoft Windows Server 2016 (64-bit)"          → windows
"Microsoft Windows Server 2016 or later (64-bit)" → windows
"Microsoft Windows Server 2019 (64-bit)"          → windows
"Microsoft Windows Server 2022 (64-bit)"          → windows
"Microsoft Windows 10 (64-bit)"                   → windows (flag: desktop)
"Microsoft Windows 11 (64-bit)"                   → windows (flag: desktop)
"Red Hat Enterprise Linux 7 (64-bit)"             → rhel
"Red Hat Enterprise Linux 8 (64-bit)"             → rhel
"Red Hat Enterprise Linux 9 (64-bit)"             → rhel
"SUSE Linux Enterprise 11 (64-bit)"               → suse
"SUSE Linux Enterprise 15 (64-bit)"               → suse
"CentOS 8 (64-bit)"                               → linux (flag: EOL)
"Other 2.6.x Linux (64-bit)"                      → linux
"Other 3.x Linux (64-bit)"                        → linux
"Other 3.x or later Linux (64-bit)"               → linux
"Other 5.x Linux (64-bit)"                        → linux
"Other Linux (64-bit)"                            → linux
"VMware Photon OS (64-bit)"                       → linux
"VMware Photon CRX (64-bit)"                      → linux
"FreeBSD (64-bit)"                                → linux (flag: no BSD option)
""                                                → linux (flag: unknown OS)
```

## Windows licensing decision

Before building an estimate with any Windows VMs, ask:

> "Does the customer have Windows Server licenses with Software Assurance
> eligible for AWS License Mobility?"

- **No (default):** use `selectedOS: "windows"`. AWS-included licensing is
  priced into the instance cost.
- **Yes (BYOL):** use `selectedOS: "linux"` for those VMs and add a separate
  licensing cost line. Pass `--windows-byol` to the script.
