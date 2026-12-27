# add8 SPEC

Oct 23, 2026 · Test block: combinational Block Top without clock

## 1. Purpose and scope

`add8` is a combinational adder of two 8-bit numbers and a carry input. It has no clock or reset.

Out of scope: pipeline registers and signed overflow detection.

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| none | none | – | none | – | – | combinational block | none | none | none |

A combinational block without clock. Outputs change at the same time as the inputs.

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| a | input | logic [7:0] | – | – |
| b | input | logic [7:0] | – | – |
| cin | input | logic | – | – |
| sum | output | logic [7:0] | – | – |
| cout | output | logic | – | – |

## 4. Parameters

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |

## 5. Functional requirements

- ADD-01 (required) {`cout`, `sum`} is `a` + `b` + `cin` (the top bit of the 9-bit result is `cout`).

## 6. Timing and performance

- ADD-T01 (required) Outputs are combinational functions of the inputs without registers.

## 7. Exceptions and corner cases

- ADD-E01 (required) With `a`=0xFF, `b`=0xFF, `cin`=1, `sum`=0xFF and `cout`=1.

## 8. Example scenarios

### SC-01 normal: adding small numbers

| input (a, b, cin) | expected output (sum, cout) |
| --- | --- |
| (0x01, 0x02, 0) | (0x03, 0) |

### SC-02 corner: addition with carry out

| input (a, b, cin) | expected output (sum, cout) |
| --- | --- |
| (0x80, 0x80, 1) | (0x01, 1) |
| (0xFF, 0xFF, 1) | (0xFF, 1) |

## 9. Implementation constraints

### Required structure
- Implement with combinational logic only.

### Prohibited
- latches and registers

## 10. Open questions

- none
