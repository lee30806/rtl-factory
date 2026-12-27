# axis_async_fifo SPEC

Oct 11, 2026 · Block Top SPEC of a porting test block (original: verilog-axis `axis_async_fifo`, MIT). DATA_WIDTH=8, frame FIFO off, pause enabled

## 1. Purpose and scope

`axis_async_fifo` is an asynchronous FIFO that receives AXI-Stream in the s_clk domain and passes it to the m_clk domain in the same order. It takes the resets of the two domains separately and cleans up the frame in progress when one side is reset. It takes pause requests that stop the output on both sides.

Out of scope: frame FIFO mode (frame-wise storing, dropping overflowing frames), output FIFO and tkeep transfer.

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| s | s_clk | 100 MHz | s_rst | high | synchronous | asynchronous to m | none | none | none |
| m | m_clk | 90.9 MHz | m_rst | high | synchronous | asynchronous to s | none | none | none |

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| s_clk | input | logic | – | s |
| s_rst | input | logic | – | s |
| m_clk | input | logic | – | m |
| m_rst | input | logic | – | m |
| **s_axis** (sink) | | | valid_ready | s |
| s_axis_tdata | input | logic [DATA_WIDTH-1:0] | | |
| s_axis_tkeep | input | logic [KEEP_WIDTH-1:0] | | |
| s_axis_tvalid | input | logic | | |
| s_axis_tready | output | logic | | |
| s_axis_tlast | input | logic | | |
| s_axis_tid | input | logic [ID_WIDTH-1:0] | | |
| s_axis_tdest | input | logic [DEST_WIDTH-1:0] | | |
| s_axis_tuser | input | logic [USER_WIDTH-1:0] | | |
| **m_axis** (source) | | | valid_ready | m |
| m_axis_tdata | output | logic [DATA_WIDTH-1:0] | | |
| m_axis_tkeep | output | logic [KEEP_WIDTH-1:0] | | |
| m_axis_tvalid | output | logic | | |
| m_axis_tready | input | logic | | |
| m_axis_tlast | output | logic | | |
| m_axis_tid | output | logic [ID_WIDTH-1:0] | | |
| m_axis_tdest | output | logic [DEST_WIDTH-1:0] | | |
| m_axis_tuser | output | logic [USER_WIDTH-1:0] | | |
| s_pause_req | input | logic | – | s |
| s_pause_ack | output | logic | – | s |
| m_pause_req | input | logic | – | m |
| m_pause_ack | output | logic | – | m |
| s_status_depth | output | logic [10:0] | – | s |
| s_status_depth_commit | output | logic [10:0] | – | s |
| s_status_overflow | output | logic | – | s |
| s_status_bad_frame | output | logic | – | s |
| s_status_good_frame | output | logic | – | s |
| m_status_depth | output | logic [10:0] | – | m |
| m_status_depth_commit | output | logic [10:0] | – | m |
| m_status_overflow | output | logic | – | m |
| m_status_bad_frame | output | logic | – | m |
| m_status_good_frame | output | logic | – | m |

## 4. Parameters

Parameters have the same names as in the original. The testbench reads the values of DEPTH, FRAME_FIFO, DROP_BAD_FRAME, DROP_WHEN_FULL, MARK_WHEN_FULL and DROP_OVERSIZE_FRAME.

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |
| DEPTH | int | 1024 | 1024 |
| DATA_WIDTH | int | 8 | 8 |
| KEEP_ENABLE | int | 0 | 0 |
| KEEP_WIDTH | int | 1 | 1 |
| LAST_ENABLE | int | 1 | 1 |
| ID_ENABLE | int | 1 | 1 |
| ID_WIDTH | int | 8 | 8 |
| DEST_ENABLE | int | 1 | 1 |
| DEST_WIDTH | int | 8 | 8 |
| USER_ENABLE | int | 1 | 1 |
| USER_WIDTH | int | 1 | 1 |
| RAM_PIPELINE | int | 1 | 1 |
| OUTPUT_FIFO_ENABLE | int | 0 | 0 |
| FRAME_FIFO | int | 0 | 0 |
| USER_BAD_FRAME_VALUE | int | 1 | 1 |
| USER_BAD_FRAME_MASK | int | 1 | 1 |
| DROP_OVERSIZE_FRAME | int | 0 | 0 |
| DROP_BAD_FRAME | int | 0 | 0 |
| DROP_WHEN_FULL | int | 0 | 0 |
| MARK_WHEN_FULL | int | 0 | 0 |
| PAUSE_ENABLE | int | 1 | 1 |
| FRAME_PAUSE | int | 1 | 1 |

## 5. Functional requirements

- AFIFO-01 (required) Output on m_axis, in the order received, the beats received in cycles with `s_axis_tvalid`=1 and `s_axis_tready`=1, passing `s_axis_tdata`, `s_axis_tlast`, `s_axis_tid`, `s_axis_tdest`, `s_axis_tuser` unchanged to `m_axis_tdata`, `m_axis_tlast`, `m_axis_tid`, `m_axis_tdest`, `m_axis_tuser` (up to 1024 beats stored).
- AFIFO-02 (required) `m_axis_tkeep` is always 1 and `s_axis_tkeep` is not used.
- AFIFO-03 (required) When the FIFO is full or the m side is in reset, `s_axis_tready`=0. Otherwise `s_axis_tready`=1.
- AFIFO-04 (required) The output follows the AXI-Stream valid/ready rules. When `m_axis_tvalid`=1, hold `m_axis_tvalid` and the data until `m_axis_tready`=1 is seen.
- AFIFO-05 (required) When the s side is reset (`s_rst`), discard the FIFO contents. If the m side was then sending a frame (the tlast of that frame not yet output), send one more beat with `m_axis_tlast`=1 and `m_axis_tuser`=1 to end the frame.
- AFIFO-06 (required) When the m side is reset (`m_rst`), discard the FIFO contents and set `m_axis_tvalid`=0. If the s side was then receiving a frame, accept (`s_axis_tready`=1) and discard the remaining beats of that frame until tlast is received, and set `s_status_overflow` to 1 for one cycle after the cycle that received tlast.
- AFIFO-07 (required) When `m_pause_req`=1 or the synchronized `s_pause_req`=1, after sending the tlast of the frame being output, stop the output with `m_axis_tvalid`=0 and set `m_pause_ack`=1. When all requests are 0, set `m_pause_ack`=0 and resume the output. `s_pause_ack` is `m_pause_ack` synchronized to s_clk.
- AFIFO-08 (required) `s_status_depth` is the number of beats in the FIFO as seen from the s side, `m_status_depth` as seen from the m side. Both may lag by the delay of synchronizing the other domain's pointer. `s_status_depth_commit` equals `s_status_depth`, and `m_status_depth_commit` equals `m_status_depth`.
- AFIFO-09 (required) `m_status_overflow` is the one-cycle pulse of `s_status_overflow` moved to m_clk. `s_status_bad_frame`, `s_status_good_frame`, `m_status_bad_frame`, `m_status_good_frame` are always 0.

## 6. Timing and performance

- AFIFO-T01 (required) When the output is not blocked, output one beat per m_clk clock.
- AFIFO-T02 (recommended) A beat entering an empty FIFO appears on m_axis within 8 m_clk clocks.

## 7. Exceptions and corner cases

- AFIFO-E01 (required) When both sides are reset together, the FIFO becomes empty and `m_axis_tvalid`=0, and after both resets are released `s_axis_tready`=0 until it is confirmed that the other side is out of reset.
- AFIFO-E02 (required) No received data is lost even if only one domain comes out of reset first. While the other side is still in reset, input is not accepted.
- AFIFO-E03 Undefined: status output values of the side in reset

## 8. Example scenarios

### SC-01 normal: one frame

| input (s_axis) | expected output (m_axis) |
| --- | --- |
| 3-beat frame (01, 02, 03, tlast on the last), tid=5 | the same 3 beats in order, tlast on the last, tid=5 |

### SC-02 corner: s side reset in the middle of a frame

| input | expected output |
| --- | --- |
| s_rst while sending a 256-beat frame | after the beats already out, the frame ends with a beat with tlast=1, tuser=1 |

## 9. Implementation constraints

### Required structure
- Store data in an inferred memory (`memory`, impl=inferred). The s side writes and the m side reads.
- Convert pointers crossing domains to gray code and synchronize with `cdc_sync` style gray.
- Synchronize 1-bit signals crossing domains (reset state, pause request and response, overflow toggle) with `cdc_sync` style 2ff.

### Prohibited
- direct domain crossing of multi-bit binary values

## 10. Open questions

- Q-01 Whether to support frame FIFO mode
