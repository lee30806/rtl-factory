# i3c_ctrl_top SPEC

Oct 8, 2026 · @Seungjoon Lee · Status: draft (before SPEC check)

SDR-Only Primary Controller Block Top of MIPI I3C Basic v1.2. References are written as `[I3C §section number]`. Scope decisions and the mapping of mandatory elements are in [README.md](README.md).

## 1. Purpose and scope

`i3c_ctrl_top` is a Block Top that lets an SoC host act as the Active Controller of an I3C Basic bus. The host puts commands into valid/ready queues and receives responses, read data and IBI events. Settings, the device address table and the device characteristics table are handled through APB registers. On the bus side it drives a bidirectional pad outside the block with output, output enable, input and pull-up control signals.

In scope:
- private write and read in SDR mode
- Broadcast CCC and Direct CCC
- ENTDAA dynamic address assignment
- In-Band Interrupt reception
- Hot-Join request handling
- Legacy I2C write and read (Fast Mode, Fast Mode Plus)
- detection of and recovery from errors CE0, CE1, CE2
- recovery pattern generation (HDR Exit Pattern, Target Reset Pattern, SCL pulses)

Out of scope:
- all HDR modes, Secondary Controller and Controller Role handoff, Timing Control, Multi-Lane, Controller Clock Stalling, Group Address
- the Target role
- choosing dynamic address values and the bus initialization sequence. Host software decides these.
- bidirectional pad cells and pull-up devices

## 2. Clock, reset and power

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sys | clk | 100 MHz | rst_n | low | asynchronous assert, synchronous deassert | single domain | PD_SOC | none | none |

`scl_i` and `sda_i` are asynchronous inputs not synchronous to any clock.

## 3. Interfaces

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| clk | input | logic | – | sys |
| rst_n | input | logic | – | sys |
| **apb** (completer) | | | apb | sys |
| psel | input | logic | | |
| penable | input | logic | | |
| pwrite | input | logic | | |
| paddr | input | logic [11:0] | | |
| pwdata | input | logic [31:0] | | |
| prdata | output | logic [31:0] | | |
| pready | output | logic | | |
| pslverr | output | logic | | |
| **cmd** (sink) | | | valid_ready | sys |
| cmd_valid | input | logic | | |
| cmd_ready | output | logic | | |
| cmd_kind | input | logic [2:0] | | |
| cmd_tid | input | logic [3:0] | | |
| cmd_addr | input | logic [6:0] | | |
| cmd_rnw | input | logic | | |
| cmd_ccc | input | logic [7:0] | | |
| cmd_db_en | input | logic | | |
| cmd_db | input | logic [7:0] | | |
| cmd_len | input | logic [7:0] | | |
| cmd_hdr7e | input | logic | | |
| cmd_term_sr | input | logic | | |
| cmd_i2c_fmp | input | logic | | |
| cmd_dat_idx | input | logic [3:0] | | |
| cmd_daa_cnt | input | logic [3:0] | | |
| **txd** (sink) | | | valid_ready | sys |
| txd_valid | input | logic | | |
| txd_ready | output | logic | | |
| txd_data | input | logic [7:0] | | |
| **rxd** (source) | | | valid_ready | sys |
| rxd_valid | output | logic | | |
| rxd_ready | input | logic | | |
| rxd_data | output | logic [7:0] | | |
| rxd_last | output | logic | | |
| **resp** (source) | | | valid_ready | sys |
| resp_valid | output | logic | | |
| resp_ready | input | logic | | |
| resp_tid | output | logic [3:0] | | |
| resp_status | output | logic [3:0] | | |
| resp_len | output | logic [7:0] | | |
| **ibi** (source) | | | valid_ready | sys |
| ibi_valid | output | logic | | |
| ibi_ready | input | logic | | |
| ibi_kind | output | logic [1:0] | | |
| ibi_addr | output | logic [6:0] | | |
| ibi_acked | output | logic | | |
| ibi_len | output | logic [2:0] | | |
| ibi_data | output | logic [31:0] | | |
| ibi_trunc | output | logic | | |
| scl_o | output | logic | – | sys |
| scl_oe | output | logic | – | sys |
| scl_i | input | logic | – | asynchronous |
| sda_o | output | logic | – | sys |
| sda_oe | output | logic | – | sys |
| sda_i | input | logic | – | asynchronous |
| sda_pu_en | output | logic | – | sys |
| sda_hk_en | output | logic | – | sys |
| scl_hk_en | output | logic | – | sys |
| irq | output | logic | – | sys |

### Command fields

| `cmd_kind` | Name | Fields used |
| --- | --- | --- |
| 0 | PRIV: I3C private transfer | addr, rnw, len, hdr7e, term_sr |
| 1 | CCC_B: Broadcast CCC | ccc, db_en, db, len |
| 2 | CCC_D: Direct CCC (one Target) | ccc, db_en, db, addr, rnw, len |
| 3 | ENTDAA | dat_idx, daa_cnt |
| 4 | I2C: Legacy I2C transfer | addr, rnw, len, hdr7e, i2c_fmp |
| 5 | RECOVER: recovery pattern | ccc[1:0] (pattern kind), len (number of SCL pulses) |
| 6, 7 | reserved | – |

| `resp_status` | Name | Meaning |
| --- | --- | --- |
| 0 | OK | completed normally |
| 1 | ADDR_NACK | Target address NACKed |
| 2 | BCAST_NACK | Broadcast Address 7'h7E NACKed even after retries (CE2) |
| 3 | CCC_FORMAT | response format error of a Direct GET CCC persists after retries (CE0) |
| 4 | MONITOR | sent value and observed SDA value still differ after retries (CE1) |
| 5 | INVALID | a command field is out of range |
| 6 | I2C_DATA_NACK | a Legacy I2C write data byte was NACKed |
| 7\~15 | reserved | – |

| `ibi_kind` | Meaning |
| --- | --- |
| 0 | In-Band Interrupt |
| 1 | Hot-Join request |
| 2 | Controller Role request (always NACK) |
| 3 | reserved |

## 4. Parameters

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |
| TX_FIFO_DEPTH | int | 64 | 16\~255 |
| RX_FIFO_DEPTH | int | 64 | 16\~255 |
| CMD_FIFO_DEPTH | int | 8 | 2\~16 |
| RESP_FIFO_DEPTH | int | 8 | 2\~16 |
| IBI_FIFO_DEPTH | int | 8 | 2\~16 |
| DAT_DEPTH | int | 8 | 1\~16 |

The register map follows [registers.csv](registers.csv).

## 5. Functional requirements

Obligation levels are written (required), (recommended) and (allowed).

### Bus signal driving

- FR-BUS-00 (required) While `rst_n`=0, drive all bus outputs and pull-up controls to 0, empty all queues and keep registers at reset values.
- FR-BUS-01 (required) When CTRL.enable is 0, keep `scl_oe`, `sda_oe`, `sda_pu_en`, `sda_hk_en`, `scl_hk_en` all at 0 and start no new command.
- FR-BUS-02 (required) When CTRL.enable changes from 0 to 1, drive SCL High with `scl_oe`=1 and `scl_o`=1, and issue the first START after SDA and SCL have stayed High for the BUS_IDLE.idle period. [I3C §4.3.3.2.3]
- FR-BUS-03 (required) In Open Drain intervals, drive Low with `sda_oe`=1 and `sda_o`=0, and release SDA with `sda_oe`=0 for High. [I3C §4.3.2.2.1]
- FR-BUS-04 (required) In Open Drain intervals, turn on the Open Drain pull-up with `sda_pu_en`=1, and turn it off with `sda_pu_en`=0 in Push-Pull intervals and while the bus is idle. [I3C §4.3.3.1]
- FR-BUS-05 (required) `sda_hk_en` and `scl_hk_en` are 1 when both CTRL.enable and CTRL.hk_en are 1. [I3C §4.3.3.1]
- FR-BUS-06 (required) In Push-Pull intervals, drive the bit value on `sda_o` with `sda_oe`=1, and release with `sda_oe`=0 during bits the Target drives.
- FR-BUS-07 (required) START is made by changing SDA from High to Low while SCL is High, and STOP by changing SDA from Low to High while SCL is High. A Repeated START (Sr) is a START issued again without a STOP.
- FR-BUS-08 (required) The address header after START is sent in Open Drain and follows the arbitration rule (FR-ARB-01). In the address header after Sr, address and RnW are Push-Pull and the ACK/NACK bit is Open Drain. [I3C §4.3.2.2, §4.3.2.2.4]
- FR-BUS-09 (required) An I3C write data byte sends 8 bits MSB first, then as the 9th bit the odd parity of value `XOR(data[7:0]) ^ 1`. [I3C §4.3.2.3.3]
- FR-BUS-10 (required) In an I3C read, after receiving 8 bits of each byte, look at the 9th T bit. If T=0, end the read and issue STOP or Sr. If T=1 and bytes remain to be received, receive the next byte. [I3C §4.3.2.3.4]
- FR-BUS-11 (required) In an I3C read, if T=1 after `cmd_len` bytes were received, pull SDA Low after SCL rises to abort the read, and issue STOP. [I3C §4.3.2.3.4]

### Address arbitration

- FR-ARB-01 (required) In an arbitrable address header, for a 0 bit pull SDA Low after SCL falls, and for a 1 bit release SDA and look at SDA at the SCL rise. If SDA is Low after sending 1, arbitration is lost. [I3C §4.3.2.2.1]
- FR-ARB-02 (required) When arbitration is lost, receive the remaining address bits and the RnW bit of that header and handle the winning request by the FR-IBI and FR-HJ rules.
- FR-ARB-03 (required) When `sda_i` falls Low in the Bus Available state (SDA and SCL High for at least the BUS_AVAL period), pull SCL Low and also SDA Low, then receive the address header the Target sends. [I3C §4.3.2.2]
- FR-ARB-04 (required) After losing arbitration and handling the request, restart the intended command from the beginning with a START.

### Private transfer (cmd_kind=0)

- FR-PRIV-01 (required) If `cmd_hdr7e`=1, send the Broadcast Address first as START, 7'h7E/W, ACK check, Sr, then the Target address header. If `cmd_hdr7e`=0, send the Target address header right after START. [I3C §4.3.2.2.3]
- FR-PRIV-02 (required) When the Target address header is ACKed, with `cmd_rnw`=0 write `cmd_len` bytes from the TX FIFO in the FR-BUS-09 format, and with `cmd_rnw`=1 read at most `cmd_len` bytes by the FR-BUS-10 and FR-BUS-11 rules.
- FR-PRIV-03 (required) When the transfer ends, issue STOP if `cmd_term_sr`=0, and if `cmd_term_sr`=1 start the address header of the next command with Sr without STOP.
- FR-PRIV-04 (required) If no next command arrives within the CMD_GAP period after a command with `cmd_term_sr`=1, issue STOP.

### CCC (cmd_kind=1, 2)

- FR-CCC-01 (required) A Broadcast CCC is sent as START, 7'h7E/W, ACK check, the `cmd_ccc` byte, (if `cmd_db_en`=1) the `cmd_db` byte (Defining Byte), `cmd_len` bytes from the TX FIFO, STOP. Each byte has the FR-BUS-09 format. [I3C §4.3.7.1]
- FR-CCC-02 (required) A Direct CCC is sent as START, 7'h7E/W, ACK check, the `cmd_ccc` byte, (if `cmd_db_en`=1) the `cmd_db` byte (Defining Byte), Sr, the `cmd_addr` and `cmd_rnw` address header, ACK check, write or read of `cmd_len` data bytes, STOP. [I3C §4.3.7.2.2]
- FR-CCC-03 (required) If `cmd_kind`=1 with `cmd_ccc[7]`=1, or `cmd_kind`=2 with `cmd_ccc[7]`=0, respond INVALID without bus activity. [I3C §4.3.7, Table 16]
- FR-CCC-04 (required) If `cmd_ccc` is 0x07 (ENTDAA) or 0x20\~0x27 (ENTHDR0\~7), commands with `cmd_kind` 1 or 2 get an INVALID response.
- FR-CCC-05 (required) In a Direct GET CCC (`cmd_kind`=2, `cmd_rnw`=1), if the Target sends fewer than `cmd_len` bytes and ends with T=0, treat it as a format error (CE0) (FR-ERR-01). [I3C §4.3.8.2.1]

### Dynamic address assignment (cmd_kind=3)

- FR-DAA-01 (required) Issue START, 7'h7E/W, ACK check, CCC 0x07. [I3C §4.3.4.2]
- FR-DAA-02 (required) Then issue Sr, 7'h7E/R. On NACK, issue STOP and end the command.
- FR-DAA-03 (required) On ACK, receive 64 bits in Open Drain (48-bit Provisioned ID, BCR, DCR in this order, MSB first). [I3C §4.3.4.2]
- FR-DAA-04 (required) After the 64 bits, send in Push-Pull the 7-bit dynamic address of DAT[`cmd_dat_idx` + n] and the odd parity bit (`~XOR(addr[6:0])`). n is the number of successful assignments of this command so far. [I3C §4.3.4.2]
- FR-DAA-05 (required) When the address is ACKed, record the received Provisioned ID, BCR, DCR in DCT[`cmd_dat_idx` + n], set the assigned bit of the DAT to 1 and increase n by 1.
- FR-DAA-06 (required) When the address is NACKed, do not increase n and return to FR-DAA-02.
- FR-DAA-07 (required) When n reaches `cmd_daa_cnt`, issue STOP without sending the next 7'h7E/R.
- FR-DAA-08 (required) `resp_len` of the response is n, the number of successful assignments of this command.

### Legacy I2C (cmd_kind=4)

- FR-I2C-01 (required) All bits of an I2C transfer are sent in Open Drain, and SCL timing uses the I2C_FM registers if `cmd_i2c_fmp`=0 and the I2C_FMP registers if 1. [I3C §4.3.11, Table 48]
- FR-I2C-02 (required) If `cmd_hdr7e`=1, send the 7'h7E/W header and Sr first. [I3C Figure 175]
- FR-I2C-03 (required) For each I2C write byte, look at the Target's ACK in the 9th bit. On NACK, issue STOP and respond I2C_DATA_NACK.
- FR-I2C-04 (required) In an I2C read, send ACK for every byte except the last and NACK for the last (`cmd_len`th) byte, then issue STOP.

### In-Band Interrupt and Hot-Join

- FR-IBI-01 (required) ACK when the received arbitration header has RnW=1, its address equals the dynamic address of a DAT entry with assigned=1, that entry has ibi_en=1, and the IBI FIFO has free space. [I3C §4.3.6.2]
- FR-IBI-02 (required) If any condition of FR-IBI-01 is false, NACK and issue STOP.
- FR-IBI-03 (required) If the DAT entry of an ACKed IBI has ibi_payload=1, read at most 4 bytes (including the Mandatory Data Byte) by the FR-BUS-10 rule. [I3C §4.3.6.2.1]
- FR-IBI-04 (required) If the T bit of the 4th byte is 1, abort the read as in FR-BUS-11 and report `ibi_trunc`=1.
- FR-IBI-05 (required) After handling an IBI and issuing STOP, put one event in the ibi queue. `ibi_kind`=0, `ibi_addr`=requesting address, `ibi_acked`=ACK or not, `ibi_len`=number of bytes read, and `ibi_data` holds the first byte in [7:0].
- FR-IBI-06 (required) If NACKed because the IBI FIFO is full, put no event and set INT_STATUS.ibi_ovf to 1.
- FR-IBI-07 (required) If the arbitration header has RnW=0 and an address other than 7'h02, treat it as a Controller Role request: after NACK and STOP, put an event with `ibi_kind`=2, `ibi_acked`=0. [I3C §4.3.2.2]
- FR-HJ-01 (required) If the arbitration header is 7'h02/W and CTRL.hj_ack=1, ACK and issue STOP. [I3C §4.3.5]
- FR-HJ-02 (required) If the arbitration header is 7'h02/W and CTRL.hj_ack=0, NACK and issue STOP.
- FR-HJ-03 (required) After handling a Hot-Join request, put an event with `ibi_kind`=1, `ibi_addr`=7'h02, `ibi_acked`=ACK or not, `ibi_len`=0.
- FR-HJ-04 (required) Do not start ENTDAA after a Hot-Join by itself. The host starts it with an ENTDAA command.

### Error handling

- FR-ERR-01 (required) On a format error (CE0), issue STOP and retry the same command up to RETRY.count times. If all fail, respond CCC_FORMAT. [I3C §4.3.8.2.1]
- FR-ERR-02 (required) If a bit the Controller drove in Push-Pull reads back differently at the SDA sampling point (CE1), stop the transfer, issue STOP and retry up to RETRY.count times. If all fail, respond MONITOR. The dynamic address arbitration interval is not checked. [I3C §4.3.8.2.2]
- FR-ERR-03 (required) If the 7'h7E header is NACKed (CE2), issue the HDR Exit Pattern and STOP, then retry up to RETRY.count times. If all fail, respond BCAST_NACK. [I3C §4.3.8.2.3, §4.3.10.2]
- FR-ERR-04 (required) If the Target address header (after Sr or after START) is NACKed, issue STOP and respond ADDR_NACK without retry.
- FR-ERR-05 (required) If SDA has been Low for at least STUCK.cycles when about to issue START, set INT_STATUS.sda_stuck to 1 and do not issue START. The command in progress keeps waiting. [I3C §4.3.8.2.6]
- FR-ERR-06 (required) If the synchronized `scl_i` is Low for at least STUCK.cycles while SCL is driven High, set INT_STATUS.scl_stuck to 1.

### Recovery patterns (cmd_kind=5)

- FR-REC-01 (required) If `cmd_ccc[1:0]`=0, issue the HDR Exit Pattern (4 SDA falls while SCL is Low) and STOP. [I3C §4.3.10.2]
- FR-REC-02 (required) If `cmd_ccc[1:0]`=1, issue the Target Reset Pattern (14 SDA transitions while SCL is Low, Sr, STOP). [I3C §4.3.9.3]
- FR-REC-03 (required) If `cmd_ccc[1:0]`=2, issue `cmd_len` (1\~9) SCL pulses with SDA released and issue STOP. [I3C §4.3.8.2.6]
- FR-REC-04 (required) If a Target pulls SDA Low before SCL is pulled Low to start a pattern, cancel the pattern, handle it by FR-ARB-03 and then restart the pattern. [I3C §4.3.9.3]
- FR-REC-05 (required) `cmd_ccc[1:0]`=3 gets an INVALID response.

### Host queues

- FR-HOST-01 (required) Execute commands one at a time in the order received, and give exactly one response per command with the same `cmd_tid` as `resp_tid`.
- FR-HOST-02 (required) A write command (`cmd_rnw`=0 of PRIV and I2C, CCC_B, `cmd_rnw`=0 of CCC_D) starts bus activity after all `cmd_len` bytes are in the TX FIFO.
- FR-HOST-03 (required) A read command starts bus activity when the free space of the RX FIFO is at least `cmd_len`.
- FR-HOST-04 (required) When a write command ends with an error, discard the TX FIFO bytes remaining for that command.
- FR-HOST-05 (required) Output read bytes in order on `rxd_data`, with `rxd_last`=1 on the last byte of a command. If no byte was read, output nothing on rxd.
- FR-HOST-06 (required) `resp_len` is the number of data bytes sent to the Target for a write command and the number of data bytes received for a read command.
- FR-HOST-07 (required) If `cmd_len` is larger than TX_FIFO_DEPTH (write) or RX_FIFO_DEPTH (read), `cmd_len` of a read command is 0, or `cmd_kind` is 6 or 7, respond INVALID without bus activity.
- FR-HOST-08 (required) `cmd_ready` is 1 when the command FIFO has free space, and `txd_ready` is 1 when the TX FIFO has free space.
- FR-HOST-10 (required) In a cycle with `cmd_valid`=1 and `cmd_ready`=1, put all command fields into the command FIFO. In a cycle with `txd_valid`=1 and `txd_ready`=1, put `txd_data` into the TX FIFO.
- FR-HOST-11 (required) `rxd_valid`, `resp_valid`, `ibi_valid` are 1 when the respective queue is not empty, and a cycle with `rxd_ready`, `resp_ready`, `ibi_ready` at 1 outputs the oldest entry.
- FR-HOST-09 (required) A command without bus activity (INVALID) is also answered in order, after the responses of earlier commands.

### Registers

- FR-REG-01 (required) An APB access completes without wait in the cycle with `psel`=1 and `penable`=1 (`pready`=1). With `pwrite`=1 write `pwdata` to the register at `paddr`, with `pwrite`=0 output its value on `prdata`. An access to an undefined `paddr` gives `pslverr`=1, the write is ignored and `prdata` is 0.
- FR-REG-02 (required) DAT entries (DAT_DEPTH of them) have dynamic address, static address, ibi_en, ibi_payload and assigned fields and are read and written by the host.
- FR-REG-03 (required) DCT entries (DAT_DEPTH of them) have Provisioned ID, BCR, DCR and are read-only to the host.
- FR-REG-04 (required) The OWN_DA register holds the Controller's own dynamic address. [I3C §4.3.1.1, Table 4]
- FR-REG-05 (required) `irq` is `|(INT_STATUS & INT_EN)`. The W1C bits of INT_STATUS (ibi_ovf, sda_stuck, scl_stuck) are cleared by writing 1.
- FR-REG-06 (required) INT_STATUS.resp_avail is 1 when the resp queue is not empty, and INT_STATUS.ibi_avail is 1 when the ibi queue is not empty.

## 6. Timing and performance

Timing register values are numbers of `clk` cycles. Defaults are for 100 MHz.

- TR-01 (required) SCL in Push-Pull intervals stays Low for PP_TIMING.low cycles and High for PP_TIMING.high cycles. The default 4/4 is 12.5 MHz. Values set below 3 are treated as 3. [I3C Table 50]
- TR-02 (required) SCL in Open Drain intervals stays Low for OD_TIMING.low cycles (default 20, 200 ns) and High for OD_TIMING.high cycles (default 4, 40 ns). [I3C Table 49]
- TR-03 (required) The SCL High of the first Broadcast Address header after CTRL.enable is at least OD_TIMING.high_init cycles (default 20, 200 ns). [I3C Table 49, tHIGH_INIT]
- TR-04 (required) SCL in Legacy I2C intervals follows the I2C_FM registers (default Low 130, High 120, 400 kHz) or the I2C_FMP registers (default Low 50, High 50, 1 MHz). [I3C Table 48]
- TR-05 (required) In FR-ARB-03, pull SCL Low within 4\~20 cycles after the synchronized fall of `sda_i` is observed. [I3C Table 49, tCAS]
- TR-06 (required) Keep at least 4 cycles after START before the first SCL fall, and from the last SCL rise before STOP to the SDA rise. [I3C Table 49, tCAS, tCBP]
- TR-07 (required) The Bus Available period is BUS_COND.aval cycles (default 100, 1 µs) and the Bus Idle period is BUS_IDLE.idle cycles (default 20000, 200 µs). [I3C §4.3.3.2]
- TR-08 (required) A bit driven by the Target is judged by the synchronized SDA value SAMPLE.dly cycles (default 3) after the Controller raises SCL.
- TR-09 (required) Keep at least BUS_COND.free cycles (default 50, 0.5 µs) from a STOP to the next START. [I3C §4.3.3.2.1]
- TR-10 (required) A command whose bus is Bus Free and whose FR-HOST-02 and FR-HOST-03 conditions hold starts its START within 20 cycles.
- TR-11 (required) A changed timing register applies from the next START.
- TR-12 (required) The rxd, resp and ibi queues keep valid and data while ready is 0. The Controller does not stall SCL when these queues are blocked. Instead it checks space in advance with the FR-HOST-03 and FR-IBI-01 conditions.

## 7. Exceptions and corner cases

- EX-01 (required) If `cmd_len` of a write command is 0, send only the address header, check ACK and issue STOP. `resp_len` is 0.
- EX-02 (required) If an IBI or Hot-Join request arrives just before the START of a command, handle the request first and restart the command by FR-ARB-04. However often this happens for one command, there is one response.
- EX-03 (required) If `cmd_dat_idx` + n reaches DAT_DEPTH during ENTDAA, issue STOP and respond with n so far.
- EX-04 (required) If the dynamic address of the DAT entry targeted by ENTDAA is 7'h7E or a value not allowed by Table 10 [I3C §4.3.2.2.5], respond INVALID without bus activity.
- EX-05 (required) A Target ending a read before `cmd_len` in a Direct CCC or private transfer is not an error. However, a Direct GET CCC follows FR-CCC-05.
- EX-06 (required) If CTRL.enable is changed to 0 during a transfer, finish the current byte, issue STOP and release the bus. The command in progress also gets one response, whose `resp_status` value is undefined.
- EX-07 Undefined: the result when the host modifies the DAT during ENTDAA
- EX-08 Undefined: which entry is used for IBI acceptance when the same dynamic address is in several assigned DAT entries
- EX-09 Undefined: bus behavior when timing registers hold values violating the I3C specification

## 8. Example scenarios

Notation: S=START, Sr=Repeated START, P=STOP, `/W`, `/R`=RnW, A=ACK, N=NACK, `T=x`=value of the 9th bit.

### SC-01 normal: private write of 2 bytes

| input | expected bus sequence | expected output |
| --- | --- | --- |
| DAT[0]: dyn=7'h30, assigned=1. Command: kind=0, tid=1, addr=7'h30, rnw=0, len=2, hdr7e=1, term_sr=0. txd: 0xA5, 0x01 | S 7E/W A, Sr 30/W A, A5 T=1, 01 T=0, P | resp: tid=1, status=OK, len=2 |

### SC-02 normal: private read ended early by the Target

| input | expected bus sequence | expected output |
| --- | --- | --- |
| Command: kind=0, tid=2, addr=7'h30, rnw=1, len=4, hdr7e=1. The Target sends 0x11, 0x22 and ends | S 7E/W A, Sr 30/R A, 11 T=1, 22 T=0, P | rxd: 0x11(last=0), 0x22(last=1). resp: tid=2, status=OK, len=2 |

### SC-03 normal: assigning 2 Targets by ENTDAA

| input | expected bus sequence | expected output |
| --- | --- | --- |
| DAT[0].dyn=7'h30, DAT[1].dyn=7'h31. Command: kind=3, tid=3, dat_idx=0, daa_cnt=4. Target X: PID 0x046A_0000_0001, BCR 0x06, DCR 0x00. Target Y: PID 0x046A_0000_0002, BCR 0x06, DCR 0x00 | S 7E/W A, 07 T=0, Sr 7E/R A, [64 bits of X], 30 PAR=1 A, Sr 7E/R A, [64 bits of Y], 31 PAR=0 A, Sr 7E/R N, P | DCT[0]=X, DCT[1]=Y, DAT[0..1].assigned=1. resp: tid=3, status=OK, len=2 |

### SC-04 corner: an IBI wins arbitration while a command starts

| input | expected bus sequence | expected output |
| --- | --- | --- |
| DAT[2]: dyn=7'h20, assigned=1, ibi_en=1, ibi_payload=1. At the START beginning the SC-01 command, Target 7'h20 requests an IBI and sends MDB 0x0A | S, [20 wins arbitration between 7E and 20] 20/R A, 0A T=0, P. Then the bus sequence of SC-01 | ibi: kind=0, addr=7'h20, acked=1, len=1, data=0x0000000A, trunc=0. Then resp: tid=1, status=OK, len=2 |

### SC-05 corner: Target address NACK

| input | expected bus sequence | expected output |
| --- | --- | --- |
| Command: kind=0, tid=5, addr=7'h35, rnw=0, len=1, hdr7e=1. txd: 0x55. No Target at 7'h35 | S 7E/W A, Sr 35/W N, P | resp: tid=5, status=ADDR_NACK, len=0. The 0x55 in the TX FIFO is discarded |

### SC-06 corner: Broadcast Address NACK (CE2)

| input | expected bus sequence | expected output |
| --- | --- | --- |
| RETRY.count=1. Command: kind=1, tid=6, ccc=0x06(RSTDAA), len=0. No I3C Target on the bus | S 7E/W N, HDR Exit Pattern, P, (wait BUS_COND.free) S 7E/W N, HDR Exit Pattern, P | resp: tid=6, status=BCAST_NACK, len=0 |

### SC-07 corner: Hot-Join in the Bus Available state

| input | expected bus sequence | expected output |
| --- | --- | --- |
| CTRL.hj_ack=1. While the bus is idle, a new Target pulls SDA Low and sends 7'h02/W | (Target S) 02/W A, P | ibi: kind=1, addr=7'h02, acked=1, len=0 |

## 9. Implementation constraints

### Required structure
- Implement with a single clock domain (sys).
- Use `scl_i` and `sda_i` through the project standard 2-stage synchronizer cell (`cdc_sync`, style 2ff).
- Drive the bus outputs (`scl_o`, `scl_oe`, `sda_o`, `sda_oe`, `sda_pu_en`, `sda_hk_en`, `scl_hk_en`) from flip-flops so they are glitch free.
- During and right after reset, the enables of all bus outputs and the pull-up control are 0.
- Build internal FIFOs from inferred memory (`memory`, impl=inferred).

### Prohibited
- inout ports, tri-state, intentional latches
- clock gating, generated clocks, flip-flops clocked by SCL
- clock domain crossing of multi-bit signals

## 10. Open questions

- Q-01 Polarity and number of the pull-up and high-keeper control signals of the pad library. For now three are assumed: `sda_pu_en`, `sda_hk_en`, `scl_hk_en`.
- Q-02 Whether Targets with IBI payloads longer than 4 bytes must be supported
- Q-03 SDA sampling margin at 12.5 MHz including the 2-stage synchronization delay and the pad delay (TR-08). Pad and wire delay figures are needed.
- Q-04 Whether a form sending one Direct CCC to several Targets (chaining Targets with Sr) is needed. v1 sends to one Target at a time.
- Q-05 Whether to send DISEC automatically after a NACKed IBI or Hot-Join. In v1 the host sends it.
- Q-06 Whether the Controller should reflect the read response delay reported by GETMXDS. In v1 the host copes by lowering SCL timing.
- Q-07 Whether to block by register check the constraints of Legacy I2C devices on a Mixed Bus (50 ns Spike Filter and Open Drain High period of at most 41 ns). In v1 this is the host's responsibility.
