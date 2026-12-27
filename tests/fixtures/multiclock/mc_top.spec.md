# mc_top SPEC

Oct 16, 2026 · Block Top for the P10 multiple clock and reset test (two asynchronous domains, one divided domain, soft reset input, in-block reset synchronization)

## 1. Purpose and scope

`mc_top` adds 1 to a byte received in the a domain and passes it to the b domain. It turns a one-cycle pulse received in the a2 domain (a divided by 2) into a one-cycle pulse in the b domain, and counts in the a2 domain the number of bytes received in the a domain.

Out of scope: power management.

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| a | a_clk | 100 MHz | a_rst_n | low | asynchronous (synchronized inside the block) | asynchronous to b | none | none | none |
| a2 | a2_clk | 50 MHz | a_rst_n | low | asynchronous (synchronized inside the block) | a divided by 2 | none | none | none |
| b | b_clk | 75 MHz | b_rst_n | low | asynchronous assert, synchronous deassert | asynchronous to a | none | none | none |

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| a_clk | input | logic | – | a |
| a_rst_n | input | logic | – | a |
| a_soft_rst | input | logic | – | a |
| a2_clk | input | logic | – | a2 |
| b_clk | input | logic | – | b |
| b_rst_n | input | logic | – | b |
| **in** (sink) | | | valid_ready | a |
| in_valid | input | logic | | |
| in_ready | output | logic | | |
| in_data | input | logic [7:0] | | |
| **out** (source) | | | valid_ready | b |
| out_valid | output | logic | | |
| out_ready | input | logic | | |
| out_data | output | logic [7:0] | | |
| pulse_in | input | logic | – | a2 |
| pulse_out | output | logic | – | b |
| cnt_out | output | logic [3:0] | – | a2 |

## 4. Parameters

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |

## 5. Functional requirements

- MC-01 (required) The `in_data` received in a cycle with `in_valid`=1 and `in_ready`=1, plus 1, is output on `out_data` in the order received.
- MC-02 (required) `out` follows the valid/ready rules. When `out_valid`=1, hold `out_valid` and `out_data` until `out_ready`=1 is seen.
- MC-03 (required) While `a_rst_n`=0 or `a_soft_rst`=1, `in_ready`=0.
- MC-04 (required) When `pulse_in`=1 for one a2_clk cycle, drive `pulse_out` to 1 for one b_clk cycle.
- MC-05 (required) `cnt_out` is the low 4 bits of the number of bytes received in the a domain as counted in the a2 domain.

## 6. Timing and performance

- MC-T01 (recommended) When the output is not blocked, accept one byte every two a_clk clocks.

## 7. Exceptions and corner cases

- MC-E01 (required) When `a_soft_rst`=1, return the state of the a domain to reset values at the next rising edge of a_clk.
- MC-E02 Undefined: `pulse_out` when the gap between `pulse_in` pulses is shorter than three a2_clk cycles

## 8. Example scenarios

### SC-01 normal: two bytes

| input (in) | expected output (out) |
| --- | --- |
| 0x10, 0x20 | 0x11, 0x21 |

### SC-02 corner: soft reset

| input | expected output |
| --- | --- |
| a_soft_rst=1 while bytes are being sent | in_ready=0 during soft reset |

## 9. Implementation constraints

### Required structure
- Pass bytes going from a to b through a `cdc_fifo`.
- Pass pulses going from a2 to b through `cdc_sync` style pulse.

## 10. Open questions

- Q-01 Whether to make the FIFO depth larger than 4
