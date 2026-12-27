# axis_adapter requirements (32-bit → 8-bit setting, for porting tests)

- ADP-01: Output the valid bytes (tkeep) of one input beat on the 8-bit output, lowest byte first.
- ADP-02: Attach the input beat's tlast only to the output of that beat's last valid byte.
- ADP-03: Attach the input beat's tid, tdest, tuser to every output byte from that beat.
- ADP-04: The output tkeep is always 1 (output keep disabled).
- ADP-05: The output follows the AXI-Stream valid/ready rules.
