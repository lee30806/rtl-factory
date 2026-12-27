# I3C Basic Controller example

Oct 8, 2026 · @Seungjoon Lee

An example defining a MIPI I3C Basic v1.2 SDR-Only Primary Controller as one Block Top. It starts from the public PDF SPEC instead of an in-house Word form, and is used to test SPEC conversion (P3), the SPEC check gate and the End-to-End run after it.

| File | Content |
| --- | --- |
| [spec.md](spec.md) | Draft Block Top SPEC (`i3c_ctrl_top`) written with the 10-section template |
| [registers.csv](registers.csv) | APB register map. Stands in for the Excel register map of the in-house flow |

## Sources

- MIPI Alliance Specification for I3C Basic, Version 1.2 Public Release Edition with Errata 01 (2026-03-13). Obtain from: [MIPI I3C Basic download](https://www.mipi.org/mipi-i3c-basic-download)
- The original PDF is kept in `experiments/specs/` and not uploaded to the repository. The documents in this folder restate the requirements rather than copying the original, with the basis marked `[I3C §section number]`.

## Scope decisions

| Item | Decision | Basis |
| --- | --- | --- |
| Device role | SDR-Only Primary Controller | [I3C §3.2.1.1] the Primary Controller role supporting SDR only |
| Feature scope | SDR required elements, In-Band Interrupt reception, Hot-Join handling, Legacy I2C (FM, FM+) transfers | user decision (2026-10-08) |
| Host interface | Commands, write data, read data, responses and IBI over valid/ready queues; settings via APB registers | user decision (2026-10-08) |
| Clock | Single 100 MHz domain. SCL and SDA inputs 2-stage synchronized | user decision (2026-10-08). IR v1 cannot express multi-bit CDC |
| Pads | Bidirectional pads are outside Block Top. Ports split into output, output enable, input and Pull-Up control | IR v1 cannot express inout |

### Excluded optional features

HDR-DDR (F001), HDR-BT (F003), Secondary Controller (F004) and Controller Role handoff, Timing Control (F005), Multi-Lane (F006), Controller Clock Stalling (F009), Alternative Electrical (F010), Group Address, automatic SETAASA handling, Target role.

## Coverage of required elements

Correspondence between the responsibilities of an SDR-Only Primary Controller [I3C §4.3.1.1, Table 4] and the requirements of this SPEC.

| Responsibility | This SPEC | Note |
| --- | --- | --- |
| SDA arbitration management (address arbitration, IBI, Hot-Join, dynamic address) | FR-ARB-01\~04, FR-IBI-01\~07, FR-HJ-01\~04, FR-DAA-01\~08 | |
| Dynamic address assignment | FR-DAA-01\~08 | ENTDAA is a dedicated command; SETDASA and SETNEWDA are handled by Direct CCC commands |
| Dynamic address assignment after Hot-Join | FR-HJ-01\~04, FR-DAA-01 | The host decides the assignment time |
| Own dynamic address assignment | FR-REG-04 | `OWN_DA` register |
| Keeping Target addresses and characteristics | FR-REG-02, FR-REG-03 | Device Address Table (DAT), Device Characteristics Table (DCT) |
| HDR Exit Pattern generation | FR-ERR-03, FR-REC-01 | Error CE2 recovery and host requests |
| HDR pattern recognition (HDR Tolerant) | not applicable | A Target-side requirement. The Controller does not enter HDR mode |
| Required CCCs (ENEC, DISEC, RSTDAA, SETMWL, SETMRL, GETMWL, GETMRL, GETSTATUS, RSTACT, etc.) | FR-CCC-01\~05 | CCC codes are handled by general CCC commands the host issues. CE0 is detected by response length checks |
| Errors CE0, CE2 (required), CE1 (recommended) | FR-ERR-01\~05 | CE3 does not occur because Controller handoff is not done |

## Status

- [x] Scope decisions
- [x] SPEC draft (10 sections)
- [x] Register map draft
- [x] Some tool checks: every port is referenced by requirements, every output port has a behavior requirement, register references are in the map, no duplicate IDs (checked with temporary scripts; made into proper tools in P3)
- [ ] Remaining tool checks and LLM checks (ambiguous sentences, contradictions, missing corner cases)
- [ ] Human review and SPEC freeze
