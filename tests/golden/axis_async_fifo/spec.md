# axis_async_fifo requirements (FRAME_FIFO=0, pause enabled, for porting tests)

- AFIFO-01: Beats received in the s_clk domain are output in the m_clk domain in the same order. tdata, tlast, tid, tdest, tuser are passed unchanged.
- AFIFO-02: The output tkeep is always 1 (KEEP_ENABLE=0).
- AFIFO-03: m_status_overflow is 0 as long as the FIFO does not overflow.
- AFIFO-04: The output follows the AXI-Stream valid/ready rules.
- AFIFO-05: While m_pause_ack is 1 the output valid is 0 (FRAME_PAUSE=1: stop only between frames).
