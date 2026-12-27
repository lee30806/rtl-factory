# axis_adapter SPEC

Oct 11, 2026 · Block Top SPEC of a porting test block (original: verilog-axis `axis_adapter`, MIT). 32-bit input → 8-bit output setting

## 1. Purpose and scope

`axis_adapter` is a width converter turning a 32-bit AXI-Stream into an 8-bit AXI-Stream. It sends the valid bytes of an input beat one by one, lowest byte first.

Out of scope: widening from 8 to 32 bits, same-width pass-through and settings with input tkeep disabled.

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sys | clk | 100 MHz | rst | high | synchronous | single domain | none | none | none |

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| clk | input | logic | – | sys |
| rst | input | logic | – | sys |
| **s_axis** (sink) | | | valid_ready | sys |
| s_axis_tdata | input | logic [S_DATA_WIDTH-1:0] | | |
| s_axis_tkeep | input | logic [S_KEEP_WIDTH-1:0] | | |
| s_axis_tvalid | input | logic | | |
| s_axis_tready | output | logic | | |
| s_axis_tlast | input | logic | | |
| s_axis_tid | input | logic [ID_WIDTH-1:0] | | |
| s_axis_tdest | input | logic [DEST_WIDTH-1:0] | | |
| s_axis_tuser | input | logic [USER_WIDTH-1:0] | | |
| **m_axis** (source) | | | valid_ready | sys |
| m_axis_tdata | output | logic [M_DATA_WIDTH-1:0] | | |
| m_axis_tkeep | output | logic [M_KEEP_WIDTH-1:0] | | |
| m_axis_tvalid | output | logic | | |
| m_axis_tready | input | logic | | |
| m_axis_tlast | output | logic | | |
| m_axis_tid | output | logic [ID_WIDTH-1:0] | | |
| m_axis_tdest | output | logic [DEST_WIDTH-1:0] | | |
| m_axis_tuser | output | logic [USER_WIDTH-1:0] | | |

## 4. Parameters

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |
| S_DATA_WIDTH | int | 32 | 32 (this setting) |
| S_KEEP_ENABLE | int | 1 | 1 |
| S_KEEP_WIDTH | int | 4 | 4 |
| M_DATA_WIDTH | int | 8 | 8 |
| M_KEEP_ENABLE | int | 0 | 0 |
| M_KEEP_WIDTH | int | 1 | 1 |
| ID_ENABLE | int | 1 | 1 |
| ID_WIDTH | int | 8 | 1\~32 |
| DEST_ENABLE | int | 1 | 1 |
| DEST_WIDTH | int | 8 | 1\~32 |
| USER_ENABLE | int | 1 | 1 |
| USER_WIDTH | int | 1 | 1\~32 |

## 5. Functional requirements

- ADP-01 (required) Of the byte lanes of an input beat (`s_axis_tdata`) received in a cycle with `s_axis_tvalid`=1 and `s_axis_tready`=1, output the lanes whose `s_axis_tkeep` is 1 on `m_axis_tdata` one by one, from lane 0 upward. `tkeep` is assumed to be 1 contiguously from lane 0.
- ADP-02 (required) `s_axis_tlast`=1 of an input beat is carried as `m_axis_tlast`=1 only on the last output byte from that beat, and the other output bytes have `m_axis_tlast`=0.
- ADP-03 (required) The `s_axis_tid`, `s_axis_tdest`, `s_axis_tuser` values of an input beat are output as `m_axis_tid`, `m_axis_tdest`, `m_axis_tuser` of every output byte from that beat.
- ADP-04 (required) `m_axis_tkeep` is always 1.
- ADP-05 (required) The output follows the AXI-Stream valid/ready rules. When `m_axis_tvalid`=1, hold `m_axis_tvalid` and the data until `m_axis_tready`=1 is seen.
- ADP-06 (required) While an input beat is not completely output, keep `s_axis_tready`=0 and do not accept the next input. No input data is lost.

## 6. Timing and performance

- ADP-T01 (required) When the output is not blocked, output one byte every clock.

## 7. Exceptions and corner cases

- ADP-E01 (required) From the clock after `rst`=1 is seen, while `rst`=1, `m_axis_tvalid`=0 and the stored input is discarded.
- ADP-E02 Undefined: the output of an input beat whose tkeep is 0 or not contiguous from lane 0

## 8. Example scenarios

### SC-01 normal: 6-byte frame

| input beat (tdata, tkeep, tlast) | expected output bytes (tdata, tlast) |
| --- | --- |
| (0x44332211, 1111, 0), (0x00006655, 0011, 1) | (11,0) (22,0) (33,0) (44,0) (55,0) (66,1) |

### SC-02 corner: tuser on a 1-byte last beat

| input | expected output |
| --- | --- |
| (0x000000AA, 0001, tlast=1, tuser=1) | (AA, tlast=1, tuser=1) |

## 9. Implementation constraints

### Required structure
- Implement with a single clock domain.

### Prohibited
- a buffer storing two or more input beats

## 10. Open questions

- Q-01 Whether to support inputs with non-contiguous tkeep
