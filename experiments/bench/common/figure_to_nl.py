"""
==============================================================================
figure_to_nl.py
==============================================================================
Multimodal Figure-to-Natural-Language Converter for RTL Generation Benchmarks.

Converts visual diagrams (FSM state transition diagrams, datapath diagrams,
GF(2) affine matrices, LFSR shift-register schematics, synchronizer/debounce
circuits, timing waveforms, and block diagrams) in RealBench (77 figures) and
NVIDIA CVDP (39 figures) into structured natural-language specifications.

This allows text-based RTL generation engines (ACE-RTL, VeriGraphi, MAGE, and
RTL-Factory) to receive complete visual specification details directly in their
natural-language prompts (`raw_prompt`, `extra_prompt`, `input`, `prompt_text`)
with zero reference RTL leakage.
"""

from __future__ import annotations

import html
from pathlib import Path
import re
from typing import Iterable


_MD_FIG_LINK_RE = re.compile(r"(!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\))")


# ----------------------------------------------------------------------------
# 1. Curated Visual Figure Specifications (RealBench & CVDP)
# ----------------------------------------------------------------------------

# Keyed by lowercase `(module_name, figure_filename)` or `figure_filename`
_CURATED_FIGURE_SPECS: dict[str, str] = {
    # =========================================================================
    # RealBench — AES Domain (`aes/*`)
    # =========================================================================
    "sboxmatrix.jpg": (
        "- **Diagram Type**: AES S-Box Affine Transformation Matrix over $GF(2)$ (`sboxmatrix.jpg`).\n"
        "- **Mathematical Equation ($b = M \\cdot a \\oplus c$ in $GF(2)$)**:\n"
        "  Given multiplicative inverse byte $a = [a_7, a_6, a_5, a_4, a_3, a_2, a_1, a_0]$ in $GF(2^8)$ and constant byte $c = 8\\text{'h}63 = [0, 1, 1, 0, 0, 0, 1, 1]_2$:\n"
        "  * $b_0 = a_0 \\oplus a_4 \\oplus a_5 \\oplus a_6 \\oplus a_7 \\oplus 1$\n"
        "  * $b_1 = a_0 \\oplus a_1 \\oplus a_5 \\oplus a_6 \\oplus a_7 \\oplus 1$\n"
        "  * $b_2 = a_0 \\oplus a_1 \\oplus a_2 \\oplus a_6 \\oplus a_7 \\oplus 0$\n"
        "  * $b_3 = a_0 \\oplus a_1 \\oplus a_2 \\oplus a_3 \\oplus a_7 \\oplus 0$\n"
        "  * $b_4 = a_0 \\oplus a_1 \\oplus a_2 \\oplus a_3 \\oplus a_4 \\oplus 0$\n"
        "  * $b_5 = a_1 \\oplus a_2 \\oplus a_3 \\oplus a_4 \\oplus a_5 \\oplus 1$\n"
        "  * $b_6 = a_2 \\oplus a_3 \\oplus a_4 \\oplus a_5 \\oplus a_6 \\oplus 1$\n"
        "  * $b_7 = a_3 \\oplus a_4 \\oplus a_5 \\oplus a_6 \\oplus a_7 \\oplus 0$"
    ),
    "aes_sboxmod.jpg": (
        "- **Diagram Type**: `aes_sbox` Top-Level Block Diagram (`aes_sboxmod.jpg`).\n"
        "- **Interface**: Combinational 8-bit input `a[7:0]` $\\to$ 8-bit substituted output `d[7:0]`."
    ),
    "aes_inv_sboxmod.jpg": (
        "- **Diagram Type**: `aes_inv_sbox` Top-Level Block Diagram (`aes_inv_sboxmod.jpg`).\n"
        "- **Interface**: Combinational 8-bit encrypted byte input `a[7:0]` $\\to$ 8-bit inverse S-box output `d[7:0]`."
    ),
    "aes_rconmod.jpg": (
        "- **Diagram Type**: `aes_rcon` Module Block Diagram (`aes_rconmod.jpg`).\n"
        "- **Interface**: Inputs `clk` (clock) and `kld` (key load control); Output `out[31:0]` (32-bit round constant word)."
    ),
    "aes_rconstate.jpg": (
        "- **Diagram Type**: `aes_rcon` Round Constant Generator FSM State Transition Diagram (`aes_rconstate.jpg`).\n"
        "- **States & Transitions**:\n"
        "  * **`IDLE`**: Initial/load state while `kld == 1` (`out = 32'h0100_0000`, internal 4-bit counter `rcnt = 4'h0`). Transitions to `COUNTER` when `kld == 0`.\n"
        "  * **`COUNTER`**: Active cyclic round-constant advancement while `kld == 0` (increments `rcnt_next = rcnt + 1` every clock cycle and outputs the next round constant in `{0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36} << 24`). Transitions immediately back to `IDLE` when `kld == 1`."
    ),
    "aes_key_expand_128mod.jpg": (
        "- **Diagram Type**: `aes_key_expand_128` Module Block Diagram (`aes_key_expand_128mod.jpg`).\n"
        "- **Interface**: Inputs `clk`, `kld`, `key[127:0]`; Outputs `wo_0[31:0]`, `wo_1[31:0]`, `wo_2[31:0]`, `wo_3[31:0]` (four 32-bit round key words)."
    ),
    "aes_key_expand_128state.png": (
        "- **Diagram Type**: `aes_key_expand_128` Key Expansion FSM Diagram (`aes_key_expand_128state.png`).\n"
        "- **States & Transitions**:\n"
        "  * **`IDLE`** $\\to$ (`kld == 1`) $\\to$ **`KEY_LOADING`**: Loads initial 128-bit cipher `key[127:0]` into internal 32-bit key registers `(w[0], w[1], w[2], w[3])`.\n"
        "  * **`KEY_LOADING`** $\\to$ (`kld == 0`) $\\to$ **`KEY_EXPANSION`**: On each clock cycle while `kld == 0`, computes the next round key words using `SubWord(RotWord(w[3])) ^ rcon`: `w[0] <= w[0] ^ subword_rotword ^ rcon`, `w[1] <= w[0] ^ w[1] ^ subword_rotword ^ rcon`, `w[2] <= w[0] ^ w[1] ^ w[2] ^ subword_rotword ^ rcon`, `w[3] <= w[0] ^ w[1] ^ w[2] ^ w[3] ^ subword_rotword ^ rcon`.\n"
        "  * **`KEY_EXPANSION`** $\\to$ (`kld == 1`) $\\to$ **`KEY_LOADING`**."
    ),
    "aes_cipher_top mod.png": (
        "- **Diagram Type**: `aes_cipher_top` Top-Level Interface Block Diagram (`aes_cipher_top mod.png`).\n"
        "- **Interface**: Inputs `clk`, `rst`, `ld`, `key[127:0]`, `text_in[127:0]`; Outputs `done`, `text_out[127:0]`."
    ),
    "aes_cipher_topstate.png": (
        "- **Diagram Type**: `aes_cipher_top` 10-Round Encryption Control FSM Diagram (`aes_cipher_topstate.png`).\n"
        "- **States & Transitions (driven by 4-bit down-counter `dcnt` and load pulse `ld`)**:\n"
        "  * **`IDLE`**: Waits for `ld == 1`. When `ld == 1`, loads `text_in` and `key` (`ld_r <= 1`), presets `dcnt <= 4'hB` (11), and transitions to `INIT_ROUND`.\n"
        "  * **`INIT_ROUND` (`ld_r == 1`, `dcnt == 4'hB`)**: Performs Round 0 (`AddRoundKey`: XORs `text_in` with initial round key `w0..w3`) and transitions to `ROUND_OP` (`dcnt` decrements `10` down to `2`).\n"
        "  * **`ROUND_OP` (`dcnt > 1`)**: Self-loops for Rounds 1 to 9 executing `SubBytes -> ShiftRows -> MixColumns -> AddRoundKey` while decrementing `dcnt`. When `dcnt == 1`, transitions to `FINAL_ROUND`.\n"
        "  * **`FINAL_ROUND` (`dcnt == 1`)**: Executes Round 10 (`SubBytes -> ShiftRows -> AddRoundKey`, bypassing `MixColumns`) and transitions to `DONE`.\n"
        "  * **`DONE`**: Asserts `done <= 1'b1` for one clock cycle and updates `text_out[127:0]`, then returns to `IDLE`."
    ),
    "aes_cipher_topdataflow.png": (
        "- **Diagram Type**: `aes_cipher_top` Round Datapath Pipeline Diagram (`aes_cipher_topdataflow.png`).\n"
        "- **Datapath Sequence**:\n"
        "  1. `Round Input State Matrix (4x4 bytes: sa00..sa33)`\n"
        "  2. `SubBytes`: 16 parallel `aes_sbox` instances substitute each state byte `sa[r][c]` $\\to$ `sb[r][c]`.\n"
        "  3. `ShiftRows`: Cyclic left shift of rows (Row 0: no shift; Row 1: left shift 1 byte; Row 2: left shift 2 bytes; Row 3: left shift 3 bytes).\n"
        "  4. `MixColumns`: Column-wise $GF(2^8)$ matrix multiplication (`xtime` by `{02}` and `{03}`) for Rounds 1..9.\n"
        "  5. `AddRoundKey`: Bitwise XOR with expanded round key words `(w0, w1, w2, w3)` from `aes_key_expand_128` $\\to$ `Round Output State Matrix`."
    ),
    "aes_inv_cipher_topmod.png": (
        "- **Diagram Type**: `aes_inv_cipher_top` Top-Level Interface Block Diagram (`aes_inv_cipher_topmod.png`).\n"
        "- **Interface**: Inputs `clk`, `rst`, `kld`, `ld`, `key[127:0]`, `text_in[127:0]`; Outputs `kb_ld` (key buffer loaded/ready), `done`, `text_out[127:0]`."
    ),
    "aes_inv_cipher_topstate.png": (
        "- **Diagram Type**: `aes_inv_cipher_top` Decryption & Key Pre-Expansion FSM Diagram (`aes_inv_cipher_topstate.png`).\n"
        "- **States & Transitions**:\n"
        "  * `rst` $\\to$ **`IDLE`** $\\to$ (`kld == 1`) $\\to$ **`KEY_LOAD`** $\\to$ **`KEY_EXPANSION`**: Pre-computes and stores all 11 round keys into the internal key buffer (`kmem[0..10]`) while decrementing `kcnt` from `4'hA` down to `4'h0`.\n"
        "  * (`kcnt == 0`) $\\to$ **`KEY_STORED`**: Asserts `kb_ld` indicating round keys are ready in buffer. Waits for `ld == 1`.\n"
        "  * (`ld == 1`) $\\to$ **`INITIAL_ROUND`**: XORs `text_in` with last round key (`kmem[10]`).\n"
        "  * (`dcnt++`) $\\to$ **`STANDARD_ROUND`**: Executes 9 inverse rounds (`InvShiftRows -> InvSubBytes -> AddRoundKey -> InvMixColumns`) reading round keys in reverse order.\n"
        "  * (`dcnt == 10`) $\\to$ **`FINAL_ROUND`**: Executes final inverse round (`InvShiftRows -> InvSubBytes -> AddRoundKey` without `InvMixColumns`).\n"
        "  * (`dcnt == 11`) $\\to$ **`DONE`**: Asserts `done <= 1'b1` and drives `text_out[127:0]`, then returns to `IDLE`/`KEY_STORED`."
    ),

    # =========================================================================
    # RealBench — SD Card Controller Domain (`sdc/*`)
    # =========================================================================
    "bd_diagram.png": (
        "- **Diagram Type**: `sd_bd` Buffer Descriptor Architecture Diagram (`bd_diagram.png`).\n"
        "- **Structure**: Dual-port Buffer Descriptor memory (`RAM_MEM_WIDTH x BD_SIZE`) with producer write port (`clk`, `rst`, `we_m`, `dat_in_m`), consumer read port (`re_s`, `a_cmp`, `ack_o_s`, `dat_out_s`), and available descriptor counter `free_bd`."
    ),
    "bd-state-transition.png": (
        "- **Diagram Type**: `sd_bd` Buffer Descriptor Read/Write State Transition Diagram (`bd-state-transition.png`).\n"
        "- **State Transitions**:\n"
        "  * **`IDLE`** $\\to$ (`we_m && free_bd > 0`) $\\to$ **`WRITE`**: Writes producer descriptor words into BD memory at `wr_pnt` and increments write pointer. Returns to `IDLE` when descriptor write completes.\n"
        "  * **`IDLE`** $\\to$ (`re_s`) $\\to$ **`READ`**: Reads consumer descriptor words onto `dat_out_s`, asserts `ack_o_s`, and advances read pointer `rd_pnt`. Returns to `IDLE` when read completes."
    ),
    "crc7.png": (
        "- **Diagram Type**: `sd_crc_7` 7-Bit Serial CRC Shift-Register Schematic (`crc7.png` / `crc7.svg`).\n"
        "- **LFSR Structure (Polynomial $G(x) = x^7 + x^3 + 1$)**:\n"
        "  * 7 flip-flop stages `CRC[0]` through `CRC[6]` clocked by `CLK` with asynchronous active-high clear `RST` (`CRC <= 7'b0`) and synchronous enable `Enable`.\n"
        "  * Feedback term: `inv = BITVAL ^ CRC[6]` (XOR of serial input `BITVAL` and MSB `CRC[6]`).\n"
        "  * Shift update when `Enable == 1`: `CRC[6] <= CRC[5]`, `CRC[5] <= CRC[4]`, `CRC[4] <= CRC[3]`, `CRC[3] <= CRC[2] ^ inv`, `CRC[2] <= CRC[1]`, `CRC[1] <= CRC[0]`, `CRC[0] <= inv`."
    ),
    "sd_cmd_master/figures/fig1/fig1.png": (
        "- **Diagram Type**: `sd_cmd_master` Command Controller 3-State FSM Diagram (`fig1.png` / `fig1.svg`).\n"
        "- **States & Exact Guard Conditions**:\n"
        "  * **`IDLE`**: Stays in `IDLE` while `New_CMD == 0`. Transitions to `SETUP` when `New_CMD == 1`.\n"
        "  * **`SETUP`**: Formats the 40-bit command frame (`cmd_out`), sets up timeout/expect-response flags, and asserts `req_out`. Stays in `SETUP` while `ack_in_int == 0`. Transitions to `EXECUTE` when `ack_in_int == 1`.\n"
        "  * **`EXECUTE`**: Monitors serial host completion (`ack_in_int`), timeout counter (`watchdog`), and response CRC/index status. Stays in `EXECUTE` while `complete == 0`. Transitions back to `IDLE` when `complete == 1`."
    ),
    "sd_cmd_master/figures/fig5/fig5.png": (
        "- **Diagram Type**: `sd_cmd_master` 2-Stage Input Synchronizer Circuit (`fig5.png` / `fig5.svg`).\n"
        "- **Circuit Equations**:\n"
        "  * Two cascaded D flip-flops per signal clocked on `posedge CLK_PAD_IO` with asynchronous active-high reset `posedge RST_PAD_I`:\n"
        "    - `req_in` path: `req_q <= req_in; req_in_int <= req_q;` (cleared to `0` on `RST_PAD_I`).\n"
        "    - `ack_in` path: `ack_q <= ack_in; ack_in_int <= ack_q;` (cleared to `0` on `RST_PAD_I`)."
    ),
    "sd_cmd_master/figures/fig6/fig6.png": (
        "- **Diagram Type**: `sd_cmd_master` Card Detection Debounce Circuit (`fig6.png` / `fig6.svg`).\n"
        "- **Circuit Equations**:\n"
        "  * 4-bit saturating counter `debounce[3:0]` clocked on `posedge CLK_PAD_IO` with asynchronous clear on `posedge RST_PAD_I` or `posedge card_detect` (`if (RST_PAD_I | card_detect) debounce <= 4'b0;`).\n"
        "  * When `card_detect == 0` and `debounce != 4'b1111`, increments `debounce <= debounce + 1'b1`.\n"
        "  * Output comparator: `assign card_present = (debounce == 4'b1111);`."
    ),
    "sd_data_master.drawio.png": (
        "- **Diagram Type**: `sd_data_master` Data Transfer & Retry Control FSM Diagram (`sd_data_master.drawio.png` / `.svg`).\n"
        "- **States & Transitions**:\n"
        "  * **`IDLE`**: Transitions to `GET_TX_BD` when `free_tx_bd != BD_EMPTY` (`cnt`), or to `GET_RX_BD` when `free_rx_bd != BD_EMPTY`.\n"
        "  * **`GET_TX_BD`**: Reads TX buffer descriptor (`re_s_tx`). If `a_cmp_tx == 1` returns to `IDLE`; when `bd_cnt > READ_CYCLE-1 && tx_full == 1`, transitions to `SEND_CMD`.\n"
        "  * **`GET_RX_BD`**: Reads RX buffer descriptor (`re_s_rx`). If `a_cmp_rx == 1` returns to `IDLE`; when `bd_cnt >= READ_CYCLE-1`, transitions to `SEND_CMD`.\n"
        "  * **`SEND_CMD`**: Issues read/write block command (`New_CMD`) to command master; when `send_done == 1`, transitions to `RECIVE_CMD`.\n"
        "  * **`RECIVE_CMD`**: Waits for command response. On `rec_done == 1` transitions to `DATA_TRANSFER`; on `rec_failed == 1` transitions to `STOP`.\n"
        "  * **`DATA_TRANSFER`**: Controls serial data host (`start_tx_fifo` / `start_rx_fifo`, `d_read` / `d_write`). On `trans_done == 1` returns to `IDLE`; on `trans_failed == 1` transitions to `STOP`.\n"
        "  * **`STOP`** $\\to$ (`!cmd_busy`) $\\to$ **`STOP_SEND`** (issues CMD12 STOP_TRANSMISSION) $\\to$ (`send_done == 1`) $\\to$ **`STOP_RECIVE_CMD`**:\n"
        "    - If `resend_try_cnt >= RESEND_MAX_TRY`, aborts back to `IDLE`.\n"
        "    - If `(rec_done == 1 && trans_failed == 0) || (rec_done == 1 && trans_failed == 1)`, retries via `SEND_CMD`.\n"
        "    - If `rec_failed == 1`, loops back to `STOP`."
    ),
    "sd_data_serial_host.drawio.png": (
        "- **Diagram Type**: `sd_data_serial_host` SD 4-Bit Data Bus Serial Transceiver FSM Diagram (`sd_data_serial_host.drawio.png` / `.svg`).\n"
        "- **States & Exact Transition Conditions**:\n"
        "  * **`IDLE`**:\n"
        "    - When `start_dat == 2'b01` (write request), transitions to `WRITE_DAT`.\n"
        "    - When `start_dat == 2'b10` (read request), transitions to `READ_WAIT`.\n"
        "    - Otherwise stays in `IDLE`.\n"
        "  * **`WRITE_DAT`**: Shifts out data nibbles on `DAT_dat_o[3:0]` with `DAT_oe_o = 1` and feeds 4 parallel `sd_crc_16` units while `transf_cnt < BIT_BLOCK`. When `transf_cnt >= BIT_BLOCK`, transitions to `WRITE_CRC`.\n"
        "  * **`WRITE_CRC`**: Shifts out 16-bit CRC per data line (`crc_out[3:0][15:0]`) followed by end bit. Stays while `crc_status == 1`; when `crc_status == 0`, transitions to `WRITE_BUSY`.\n"
        "  * **`WRITE_BUSY`**: Samples CRC status token on `DAT[0]` and waits for card busy release. When `(busy_int == 1) & ack_transfer_int`, returns to `IDLE`.\n"
        "  * **`READ_WAIT`**: Waits for start bit (`DAT_dat_i == 4'b0000`, `q_start_bit == 0`). When `q_start_bit == 0`, transitions to `READ_DAT`.\n"
        "  * **`READ_DAT`**: Shifts in 4-bit nibbles into `data_out[3:0]`, asserts `we`, and checks 16-bit CRC on each lane. When `ack_transfer_int | (start_dat == 2'b11)`, returns to `IDLE`."
    ),
    "rx-fifo-block.png": (
        "- **Diagram Type**: `sd_rx_fifo` Asynchronous 4-bit-to-32-bit Packing Dual-Clock FIFO Block Diagram (`rx-fifo-block.png`).\n"
        "- **Interface**: Write domain (`wclk`, `wr`, `d[3:0]`, `full`); Read domain (`rclk`, `rd`, `q[31:0]`, `empty`, `mem_empt[1:0]`); Shared reset `rst`."
    ),
    "rxfifo-state.png": (
        "- **Diagram Type**: `sd_rx_fifo` Dual-Clock Read/Write Operation State Diagram (`rxfifo-state.png`).\n"
        "- **Operation**:\n"
        "  * Packs 8 consecutive 4-bit nibbles (`d[3:0]` on `posedge wclk` when `wr && !full`) using an 8-bit ring enable `we[7:0]` into a 32-bit word at write address `wa`, then advances Gray-coded write pointer.\n"
        "  * Reads 32-bit words `q[31:0]` on `rclk` when `rd && !empty` and advances Gray-coded read pointer."
    ),
    "tx-fifo-block.png": (
        "- **Diagram Type**: `sd_tx_fifo` Asynchronous Dual-Clock 32-bit-to-32-bit FIFO Block Diagram (`tx-fifo-block.png`).\n"
        "- **Interface**: Write domain (`wclk`, `wr`, `d[31:0]`, `full`, `fe`); Read domain (`rclk`, `rd`, `q[31:0]`, `empty`); Shared reset `rst`."
    ),
    "tx-fifo-state.png": (
        "- **Diagram Type**: `sd_tx_fifo` Dual-Clock FIFO State Diagram (`tx-fifo-state.png`).\n"
        "- **Operation**: Asynchronous dual-port RAM (`32-bit x FIFO_TX_MEM_DEPTH`) with Gray-code pointer synchronization between `wclk` (Wishbone master side) and `rclk` (SD card clock side)."
    ),
    "rx-filler-block.jpg": (
        "- **Diagram Type**: `sd_fifo_rx_filler` RX FIFO to Wishbone Master DMA Filler Block Diagram (`rx-filler-block.jpg`).\n"
        "- **Structure**: Instantiates `sd_rx_fifo` (`Rx_Fifo`). Receives 4-bit SD bus nibbles (`sd_clk`, `dat_i`, `wr`) and bursts 32-bit words to Wishbone master (`m_wb_adr_o`, `m_wb_we_o`, `m_wb_dat_o`, `m_wb_cyc_o`, `m_wb_stb_o`, `m_wb_cti_o`, `m_wb_bte_o`, `m_wb_ack_i`)."
    ),
    "rx-filler-state.jpg": (
        "- **Diagram Type**: `sd_fifo_rx_filler` Wishbone Write DMA FSM Diagram (`rx-filler-state.jpg`).\n"
        "- **States & Transitions**:\n"
        "  * **`IDLE`**: Stays while `!en || empty || !wb_free`. When `en & !empty & wb_free`, asserts FIFO read (`rd = 1`) and transitions to `READ`.\n"
        "  * **`READ`**: If `!en`, resets RX FIFO (`reset_rx_fifo = 1`) and returns to `IDLE`. When `rd & m_wb_we_o & m_wb_cyc_o & m_wb_stb_o`, latches `m_wb_dat_o = dat_o` and transitions to `WRITE`.\n"
        "  * **`WRITE`**: Holds Wishbone write cycle active (`m_wb_cyc_o = 1, m_wb_stb_o = 1, m_wb_we_o = 1`). If `!en`, asserts `reset_rx_fifo = 1` and returns to `IDLE`. When `m_wb_ack_i & !wb_free`, increments address `offset <= offset + MEM_OFFSET` and returns to `IDLE`."
    ),
    "tx-filler-block.jpg": (
        "- **Diagram Type**: `sd_fifo_tx_filler` Wishbone Master Read DMA to TX FIFO Filler Block Diagram (`tx-filler-block.jpg`).\n"
        "- **Structure**: Instantiates `sd_tx_fifo` (`Tx_Fifo`). Prefetches 32-bit words from system memory over Wishbone master (`m_wb_adr_o`, `m_wb_we_o`, `m_wb_cyc_o`, `m_wb_stb_o`, `m_wb_dat_i`, `m_wb_ack_i`) into `sd_tx_fifo` and supplies `dat_o[31:0]` to `sd_data_serial_host` on `sd_clk`/`rd`."
    ),
    "tx-filler-state.jpg": (
        "- **Diagram Type**: `sd_fifo_tx_filler` Wishbone Read DMA FSM Diagram (`tx-filler-state.jpg`).\n"
        "- **States & Transitions**:\n"
        "  * **`IDLE`**: Stays while `!en | fe | !ackd`. When `en & !fe & ackd & !m_wb_ack_i`, initiates Wishbone read request and transitions to `REQUEST`.\n"
        "  * **`REQUEST`**: Asserts Wishbone read strobe (`m_wb_cyc_o = 1, m_wb_stb_o = 1, m_wb_we_o = 0`). If `!en` returns to `IDLE`; when `m_wb_ack_i == 1`, transitions to `WRITE_FIFO`.\n"
        "  * **`WRITE_FIFO`**: Writes received `m_wb_dat_i` into `sd_tx_fifo` (`wr_tx = 1`) and increments address offset by `MEM_OFFSET`. If `!en` returns to `IDLE`; when `!m_wb_ack_i`, transitions to `DELAY`.\n"
        "  * **`DELAY`**: Waits one stabilization cycle (`delay`), then returns to `IDLE`."
    ),
    "sdc_controller/figures/fig1.png": (
        "- **Diagram Type**: `sdc_controller` Top-Level SD Host Controller Subsystem Interconnect Diagram (`fig1.png`).\n"
        "- **Three-Partition Architecture**:\n"
        "  1. **Host Interface**: `sd_controller_wb` (Wishbone Slave CSRs), `sd_clock_divider` (generates `sd_clk`).\n"
        "  2. **Card Interface (Flow Control & DMA)**: `sd_cmd_master`, `sd_data_master`, `sd_bd` (TX/RX Buffer Descriptors), `sd_fifo_rx_filler` (with `sd_rx_fifo`), `sd_fifo_tx_filler` (with `sd_tx_fifo`).\n"
        "  3. **Physical Interface**: `sd_cmd_serial_host` (with `sd_crc_7`) driving bidirectional `sd_cmd` pad, and `sd_data_serial_host` (with 4x `sd_crc_16`) driving bidirectional 4-bit `sd_dat` pads."
    ),

    # =========================================================================
    # RealBench — Hummingbirdv2 E203 RISC-V Core Domain (`e203_hbirdv2/*`)
    # =========================================================================
    "e203_ifu_ift2icb_fsmdiagram.png": (
        "- **Diagram Type**: `e203_ifu_ift2icb` Instruction Fetch to ICB Bus 4-State FSM Diagram (`e203_ifu_ift2icb_fsmdiagram.png`).\n"
        "- **State Encoding & Transitions**:\n"
        "  Let `c1 = req_need_2uop_r & (~ifu_icb_cmd_ready)` and `c2 = req_need_2uop_r & ifu_icb_cmd_ready`:\n"
        "  1. **`ICB_STATE_IDLE` (`2'd0`)**:\n"
        "     - When `ifu_req_hsked`: transitions to `ICB_STATE_1ST`.\n"
        "     - Otherwise (`!ifu_req_hsked`): stays in `ICB_STATE_IDLE`.\n"
        "  2. **`ICB_STATE_1ST` (`2'd1`)**:\n"
        "     - When `ifu_icb_rsp_hsked & c1`: transitions to `ICB_STATE_WAIT2ND` (1st response received, 2nd ICB command not yet accepted).\n"
        "     - When `ifu_icb_rsp_hsked & c2`: transitions to `ICB_STATE_2ND` (1st response received and 2nd ICB command accepted in same cycle).\n"
        "     - When `i_ifu_rsp_hsked & ifu_req_hsked & (~req_need_2uop_r)`: stays in `ICB_STATE_1ST` (back-to-back single-uop fetch).\n"
        "     - When `i_ifu_rsp_hsked & (~ifu_req_hsked) & (~req_need_2uop_r)`: returns to `ICB_STATE_IDLE`.\n"
        "  3. **`ICB_STATE_WAIT2ND` (`2'd2`)**:\n"
        "     - Waits for `ifu_icb_cmd_ready`. When `ifu_icb_cmd_hsked`: transitions to `ICB_STATE_2ND`.\n"
        "  4. **`ICB_STATE_2ND` (`2'd3`)**:\n"
        "     - Waits for 2nd response `i_ifu_rsp_hsked` (`ifu_icb_rsp_hsked`).\n"
        "     - When `i_ifu_rsp_hsked & ifu_req_hsked`: transitions directly to `ICB_STATE_1ST`.\n"
        "     - When `i_ifu_rsp_hsked & (~ifu_req_hsked)`: returns to `ICB_STATE_IDLE`."
    ),
    "e203_exu_alu_dpath_module_diagram2.png": (
        "- **Diagram Type**: `e203_exu_alu_dpath` Shared ALU Datapath Multiplexer & Functional Units Diagram (`e203_exu_alu_dpath_module_diagram2.png`).\n"
        "- **Datapath Clients Sharing the Single Physical Adder/Shifter/Comparator/Logic Core**:\n"
        "  1. **Regular ALU (`alu_req_alu`)**: `alu_req_alu_add`, `sub`, `xor`, `sll`, `srl`, `sra`, `or`, `and`, `slt`, `sltu`, `lui` with `op1[31:0]`, `op2[31:0]` $\\to$ `alu_req_alu_res[31:0]`.\n"
        "  2. **Branch/Jump Unit (`bjp_req_alu`)**: `cmp_eq`, `cmp_ne`, `cmp_lt`, `cmp_gt`, `cmp_ltu`, `cmp_gtu`, `add` with `op1[31:0]`, `op2[31:0]` $\\to$ `bjp_req_alu_cmp_res` (1-bit branch decision) and `bjp_req_alu_add_res[31:0]` (branch target PC).\n"
        "  3. **LSU Address Generation & AMO Unit (`agu_req_alu`)**: `swap`, `add`, `and`, `or`, `xor`, `max`, `min`, `maxu`, `minu` $\\to$ `agu_req_alu_res[31:0]`, plus two 32-bit shared buffers (`agu_sbf_0_r[31:0]`, `agu_sbf_1_r[31:0]`).\n"
        "  4. **Mul/Div Unit (`muldiv_req_alu`)**: 35-bit (`E203_ALU_ADDER_WIDTH`) `add`/`sub` operands `muldiv_req_alu_op1/op2` $\\to$ `muldiv_req_alu_res`, sharing the two internal shift-buffer registers as 33/34-bit registers (`muldiv_sbf_0_r`, `muldiv_sbf_1_r`)."
    ),
    "e203_exu_alu_muldiv_module_diagram2.png": (
        "- **Diagram Type**: `e203_exu_alu_muldiv` Multi-Cycle Radix-4 Booth Multiplier & Iterative Divider Interface Diagram (`e203_exu_alu_muldiv_module_diagram2.png`).\n"
        "- **Structure**:\n"
        "  * Execution handshake interface: `muldiv_i_valid`, `muldiv_i_ready`, `muldiv_i_rs1[31:0]`, `muldiv_i_rs2[31:0]`, `muldiv_i_imm[31:0]`, `muldiv_i_info`, `muldiv_i_itag`, `muldiv_i_longpipe`, `flush_pulse`, `mdv_nob2b` $\\to$ writeback handshake `muldiv_o_valid`, `muldiv_o_ready`, `muldiv_o_wbck_wdat[31:0]`, `muldiv_o_wbck_err`.\n"
        "  * Shared ALU Datapath interface: drives `muldiv_req_alu_op1/op2` (`E203_MULDIV_ADDER_WIDTH`), `muldiv_req_alu_add`, `muldiv_req_alu_sub` and 34-bit shared buffer registers `muldiv_sbf_0_ena/nxt/r[33:0]` and `muldiv_sbf_1_ena/nxt/r[33:0]` inside `e203_exu_alu_dpath`."
    ),

    # =========================================================================
    # CVDP Agentic Heavy Figures (`rvx`, `cv32e40p`, `NoobsCpu-8bit`, `usb_cdc`)
    # =========================================================================
    "rvx_architecture.svg": (
        "- **Diagram Type**: `rvx` SoC Top-Level Interconnect Block Diagram (`rvx_architecture.svg`).\n"
        "- **Architecture**: Central `rvx_core` (RISC-V processor) connected via `rvx_bus` (System Bus) to `rvx_ram` (Memory), `rvx_gpio` (GPIO controller), `rvx_uart` (UART controller), `rvx_spi` (SPI master), and `rvx_mtimer` (Machine Timer), plus interrupt lines (`irq_*`) back to `rvx_core`."
    ),
    "read_timing.svg": (
        "- **Diagram Type**: `rvx` Bus Synchronous Read Transaction Timing Diagram (`read_timing.svg`).\n"
        "- **Timing Protocol**: Processor drives `rw_address` (`A0..A5`) and asserts `read_request = 1`. Selected peripheral/RAM returns `read_data = mem[A]` and asserts `read_response = 1` on the following rising `clock` edge."
    ),
    "write_timing.svg": (
        "- **Diagram Type**: `rvx` Bus Synchronous Write Transaction Timing Diagram (`write_timing.svg`).\n"
        "- **Timing Protocol**: Processor drives `rw_address` (`A0..A5`), `write_data` (`D0..D5`), 4-bit byte-enable `write_strobe` (`4'b0001`, `4'b0011`, `4'b1111`), and asserts `write_request = 1`. Device completes the write and asserts `write_response = 1` on the next rising `clock` edge."
    ),
    "irq.svg": (
        "- **Diagram Type**: `rvx` Interrupt Request/Response Handshake Timing Diagram (`irq.svg`).\n"
        "- **Timing Protocol**: Peripheral asserts `irq_*` high; once serviced, core pulses `irq_*_response` high for one `clock` cycle to acknowledge and clear the interrupt."
    ),
    "obi_data_basic.svg": (
        "- **Diagram Type**: `cv32e40p_load_store_unit` Open Bus Interface (OBI) Data Transaction Timing (`obi_data_basic.svg` / `Basic_Memory_Transaction.png`).\n"
        "- **Timing Protocol**: Address phase completes on rising `clk` when `data_req_o && data_gnt_i` with valid `data_addr_o`, `data_we_o`, `data_be_o`, `data_wdata_o`. Response phase completes on a subsequent rising `clk` when `data_rvalid_i == 1` (returning `data_rdata_i`)."
    ),
    "obi_data_back_to_back.svg": (
        "- **Diagram Type**: `cv32e40p_load_store_unit` Back-to-Back OBI Memory Transactions (`obi_data_back_to_back.svg` / `Back_to_Back_Memory_Transaction.png`).\n"
        "- **Timing Protocol**: Supports pipelined OBI transactions where a second address phase (`A1, WD1, WE1, BE1`) is issued on the cycle immediately following the first address grant while waiting for `data_rvalid_i` (`RD0`)."
    ),
    "usb_cdc.png": (
        "- **Diagram Type**: `usb_cdc` Top-Level Block Diagram (`usb_cdc.png`).\n"
        "- **Submodule Hierarchy**: Connects `phy_rx` and `phy_tx` (USB 2.0 Full-Speed differential NRZI transceivers) to `sie` (Serial Interface Engine), which routes EP0 setup/control traffic to `ctrl_endp` and bulk data streams to `in_fifo` and `out_fifo`."
    ),
    "fifo_timings.png": (
        "- **Diagram Type**: `usb_cdc` Application FIFO Interface Timing Diagram (`fifo_timings.png` / `fifo_protocol.png`).\n"
        "- **Handshake Timing**: `out_data[7:0]` is consumed when `out_valid && out_ready` on rising `clk_i`; `in_data[7:0]` is accepted when `in_valid && in_ready` on rising `clk_i`."
    ),
    "noobscpu.png": (
        "- **Diagram Type**: `noobs_cpu` 8-Bit CPU Pipeline Top-Level Block Diagram (`NoobsCPU.png` / `NoobsCpu_toplev_block_diagram.pdf`).\n"
        "- **Submodule Integration**: Integrates `ifetch` (PC & instruction fetch), `idecode` (instruction decoder), `regfile` (register file), `alu` (arithmetic logic unit), `control_unit`, and memory/IO bus interface."
    ),
}


def _extract_svg_or_drawio_labels(fig_path: Path) -> list[str]:
    """Extract human-readable text labels from an `.svg` or `.drawio` XML file if available."""
    candidates: list[Path] = []
    if fig_path.suffix.lower() in (".svg", ".drawio"):
        candidates.append(fig_path)
    else:
        for ext in (".svg", ".drawio", ".drawio.svg"):
            sib = fig_path.with_suffix(ext)
            if sib.exists():
                candidates.append(sib)
            sib2 = fig_path.parent / (fig_path.stem.split(".")[0] + ext)
            if sib2.exists() and sib2 not in candidates:
                candidates.append(sib2)

    labels: list[str] = []
    for cpath in candidates:
        try:
            raw = cpath.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for m in re.findall(r"<text[^>]*>[\s\S]*?</text>|value=\"([^\"]+)\"", raw):
            txt = m if isinstance(m, str) else ""
            if not txt:
                continue
            txt = html.unescape(re.sub(r"<[^>]+>", " ", txt)).strip()
            if txt and "Not supported by viewer" not in txt and "Text is not SVG" not in txt:
                if txt not in labels:
                    labels.append(txt)
        for m in re.findall(r"<text[^>]*>([\s\S]*?)</text>", raw):
            txt = html.unescape(re.sub(r"<[^>]+>", " ", m)).strip()
            if txt and "Not supported by viewer" not in txt and "Text is not SVG" not in txt:
                if txt not in labels:
                    labels.append(txt)
    return labels


def describe_figure(
    fig_path: str | Path,
    module_name: str = "",
) -> str:
    """Return a structured natural-language specification for a benchmark figure."""
    p = Path(fig_path)
    fname = p.name
    fname_low = fname.lower()
    rel_posix = p.as_posix().lower()

    # 1. Check path-qualified curated entries first (e.g., sd_cmd_master/figures/fig1/fig1.png)
    for key, desc in _CURATED_FIGURE_SPECS.items():
        if "/" in key and rel_posix.endswith(key.lower()):
            return desc

    # 2. Check filename-keyed curated entries
    if fname_low in _CURATED_FIGURE_SPECS:
        return _CURATED_FIGURE_SPECS[fname_low]
    # Also handle `.svg` counterparts of `.png` curated entries
    png_equiv = re.sub(r"\.svg$", ".png", fname_low)
    if png_equiv in _CURATED_FIGURE_SPECS:
        return _CURATED_FIGURE_SPECS[png_equiv]

    # 3. Check if an SVG/drawio sibling has extractable labels
    svg_labels = _extract_svg_or_drawio_labels(p)
    if svg_labels:
        joined = ", ".join(f"`{lbl}`" for lbl in svg_labels[:40])
        return (
            f"- **Diagram Type**: Hardware Diagram (`{fname}` for `{module_name or p.stem}`).\n"
            f"- **Diagram Nodes, States & Signal Labels**: {joined}."
        )

    # 4. E203 Hummingbirdv2 block/module interface diagram (`e203_*_blockdiagram.png` / `e203_*_module_diagram.png`)
    if fname_low.startswith("e203_") and ("blockdiagram" in fname_low or "module_diagram" in fname_low):
        mod_id = module_name or re.sub(r"_(?:blockdiagram|module_diagram\d*)$", "", p.stem, flags=re.I)
        return (
            f"- **Diagram Type**: `{mod_id}` Top-Level Pinout & Module Interface Block Diagram (`{fname}`).\n"
            f"- **Specification Note**: Depicts the external input/output port directions and bus bit-widths of `{mod_id}`, matching the module port declaration and IO table in the specification."
        )

    # 5. Decorative logos / favicons
    if any(k in fname_low for k in ("logo", "favicon", "openhw-circle", "openhw-landscape")):
        return f"- **Diagram Type**: Project Logo / Decorative Asset (`{fname}`) — no additional hardware logic constraints."

    # 6. Generic fallback for any other figure
    mod_tag = f" for `{module_name}`" if module_name else ""
    return (
        f"- **Diagram Type**: Hardware Architecture / Timing Diagram (`{fname}`{mod_tag}).\n"
        f"- **Specification Note**: Follow the signal names, state transitions, and interface protocols described in the surrounding specification section."
    )


def inject_figure_descriptions(
    spec_text: str,
    fig_paths: Iterable[str | Path] | None = None,
    module_name: str = "",
    raw_root: Path | None = None,
) -> tuple[str, str]:
    """Embed natural-language figure descriptions inline after markdown image links
    and return `(enriched_spec_text, consolidated_figure_section)`.

    Idempotent: if `[Figure Natural-Language Specification:` is already present in
    `spec_text`, returns `spec_text` without duplicating inline blocks.
    """
    fig_list = [Path(fp) for fp in (fig_paths or [])]
    fig_by_name: dict[str, Path] = {fp.name.lower(): fp for fp in fig_list}

    seen_keys: list[str] = []
    consolidated_items: list[str] = []

    def _record_desc(fig_ref: str | Path) -> str:
        p = Path(fig_ref)
        resolved = fig_by_name.get(p.name.lower(), p)
        if raw_root is not None and not resolved.is_absolute():
            cand = raw_root / resolved
            if cand.exists():
                resolved = cand
        desc = describe_figure(resolved, module_name=module_name)
        dedup_key = resolved.name.lower().removesuffix(".svg").removesuffix(".png").removesuffix(".jpg")
        if dedup_key not in seen_keys:
            seen_keys.append(dedup_key)
            consolidated_items.append(f"**Figure `{resolved.name}`**:\n{desc}")
        return desc

    already_injected = "[Figure Natural-Language Specification:" in spec_text

    def _replace_md_link(match: re.Match[str]) -> str:
        full_md = match.group(1)
        link_target = match.group(2)
        if link_target.startswith(("http://", "https://")):
            return full_md
        clean_link = link_target.split("?")[0].replace("%20", " ").lstrip("./")
        matched_path: str | Path = clean_link
        for fp in fig_list:
            if fp.as_posix().endswith(clean_link) or fp.name.lower() == Path(clean_link).name.lower():
                matched_path = fp
                break
        desc = _record_desc(matched_path)
        if already_injected:
            return full_md
        fname = Path(clean_link).name
        return (
            f"{full_md}\n\n"
            f"> **[Figure Natural-Language Specification: `{fname}`]**\n"
            + "\n".join(f"> {ln}" for ln in desc.splitlines())
        )

    enriched_text = _MD_FIG_LINK_RE.sub(_replace_md_link, spec_text)

    # Also process any attached figures that were NOT explicitly linked in markdown (e.g., sd_cmd_master fig5.png, fig6.png)
    unlinked_blocks: list[str] = []
    for fp in fig_list:
        dedup_key = fp.name.lower().removesuffix(".svg").removesuffix(".png").removesuffix(".jpg")
        if dedup_key not in seen_keys:
            desc = _record_desc(fp)
            if not already_injected:
                unlinked_blocks.append(
                    f"> **[Figure Natural-Language Specification: `{fp.name}`]**\n"
                    + "\n".join(f"> {ln}" for ln in desc.splitlines())
                )

    if unlinked_blocks and not already_injected:
        enriched_text = enriched_text.rstrip() + "\n\n### Supplemental Figure Specifications\n\n" + "\n\n".join(unlinked_blocks) + "\n"

    consolidated_section = ""
    if consolidated_items:
        consolidated_section = (
            "#### 6. Visual Figure & Diagram Specifications (figures and diagrams converted to natural language)\n"
            + "\n\n".join(consolidated_items)
        )

    return enriched_text, consolidated_section
