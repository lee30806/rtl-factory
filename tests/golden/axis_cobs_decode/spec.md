# axis_cobs_decode requirements (from the original README and behavior, for porting tests)

- COBS-01: An input frame is a COBS-encoded byte string with tlast on the last byte. The output is the decoded original byte string.
- COBS-02: Put tlast on the last byte of the output frame.
- COBS-03: Outputs of a correct frame do not carry tuser (error flag).
- COBS-04: The output follows the AXI-Stream valid/ready rules (hold valid and data until ready is seen).
