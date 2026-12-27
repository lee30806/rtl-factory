# pkt_parser SPEC (excerpt for tests)

- FR-01: When the input byte is SYNC_BYTE(0xA5), wait for the header.
- FR-02: The header byte is the payload length N (1 or more).
- FR-03: The cycle after all N payload bytes are received, drive `pkt_valid` to 1 for one cycle.
- FR-04: `s_ready` is always 1.
- FR-05: `pkt_valid` is a one-cycle pulse.
