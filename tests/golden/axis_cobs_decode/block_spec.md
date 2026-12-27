# axis_cobs_decode SPEC

Oct 11, 2026 · Block Top SPEC of a porting test block (original: verilog-axis `axis_cobs_decode`, MIT)

## 1. Purpose and scope

`axis_cobs_decode` is a Block Top that receives AXI-Stream byte frames encoded with COBS (Consistent Overhead Byte Stuffing), decodes them into the original byte string and outputs it. It finds format errors within a frame and reports them with tuser of the output frame.

Out of scope: COBS encoding, data widths other than 8 bits and frame buffering.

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
| s_axis_tdata | input | logic [7:0] | | |
| s_axis_tvalid | input | logic | | |
| s_axis_tready | output | logic | | |
| s_axis_tlast | input | logic | | |
| s_axis_tuser | input | logic | | |
| **m_axis** (source) | | | valid_ready | sys |
| m_axis_tdata | output | logic [7:0] | | |
| m_axis_tvalid | output | logic | | |
| m_axis_tready | input | logic | | |
| m_axis_tlast | output | logic | | |
| m_axis_tuser | output | logic | | |

## 4. Parameters

There are no parameters.

## 5. Functional requirements

COBS encoding: a frame is a sequence of segments, each a code byte C followed by C-1 data bytes. When C is not 255 and the segment is not the last of the frame, one 0x00 is inserted after the segment on decoding. Encoded bytes contain no 0x00.

- COBS-01 (required) Decode the `s_axis_tdata` byte string received in cycles with `s_axis_tvalid`=1 and `s_axis_tready`=1 segment by segment, and output the data bytes and the 0x00 between segments in order on `m_axis_tdata`. Code bytes themselves are not output.
- COBS-02 (required) Set `m_axis_tlast`=1 on the last byte of a decoded frame.
- COBS-03 (required) All output bytes of a frame without errors have `m_axis_tuser`=0.
- COBS-04 (required) A 0x00 byte arriving before a frame starts (when the decoder is between frames) is discarded.
- COBS-05 (required) An input frame ends with `s_axis_tlast`=1 on the last byte, or with a 0x00 byte at a position where a segment ends. If it ends with 0x00, the last byte of the output frame carries on `m_axis_tuser` the `s_axis_tuser` value of that 0x00 byte.
- COBS-06 (required) A 0x00 byte in the middle of segment data is a format error: end the output frame so far with a byte with `m_axis_tlast`=1 and `m_axis_tuser`=1, then wait for the next frame.
- COBS-07 (required) If `s_axis_tlast`=1 comes where a segment does not end, or `s_axis_tuser`=1 on the last byte, it is an error: end the output frame with a byte with `m_axis_tlast`=1 and `m_axis_tuser`=1.
- COBS-08 (required) The output follows the AXI-Stream valid/ready rules. When `m_axis_tvalid`=1, hold `m_axis_tvalid` and the data until `m_axis_tready`=1 is seen.
- COBS-09 (required) When `m_axis_tready`=0, set `s_axis_tready` to 0 to stop the input, and lose no data.

## 6. Timing and performance

- COBS-T01 (required) When the output is not blocked, accept one input byte per clock.
- COBS-T02 (recommended) The latency from an input byte to the corresponding output byte is at most 3 clocks.

## 7. Exceptions and corner cases

- COBS-E01 (required) From the clock after `rst`=1 is seen, while `rst`=1, `m_axis_tvalid`=0 and `s_axis_tready`=0, and after reset wait for a new frame.
- COBS-E02 Undefined: the output of an empty frame made of one code byte (0x01) and tlast only

## 8. Example scenarios

### SC-01 normal: 3 bytes containing 0x00

| input (s_axis, tlast on the last byte) | expected output (m_axis) |
| --- | --- |
| 02 11 02 22 | 11 00 22(tlast=1), all tuser 0 |

### SC-02 corner: 0x00 in the middle of a segment

| input | expected output |
| --- | --- |
| 04 11 00 | 11(tlast=1, tuser=1), then wait for the next frame |

## 9. Implementation constraints

### Required structure
- Implement with a single clock domain.
- Write the decoder states (between frames, segment data, next code byte) as an fsm block.

### Prohibited
- a buffer storing a whole frame

## 10. Open questions

- Q-01 Whether to output an empty frame as an empty frame (tlast only)
