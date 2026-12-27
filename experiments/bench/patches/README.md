# Benchmark dataset fix files

## ChipVerilog: `chipverilog_or1200_sb_fifo.v`

`Des/or1200/or1200_sb/or1200_sb.v` of the ChipVerilog dataset (HKUSTGZ-MICS-LYU/ChipVerilog, master b76b967) instantiates
`or1200_sb_fifo`, but the source of that module is nowhere in the dataset. The official grading tool (`tools/formal_equivalence.py`)
builds the reference with a 1-stage FIFO stub in its place (`generated_stub_modules`), so the more correctly a design implements the
4-stage Store Buffer FIFO the prompt describes, the further it is from equivalent.

This file is the original of openrisc/or1200 (`rtl/verilog/or1200_sb_fifo.v`, LGPL 2.1) with only the reset macros (`OR1200_RST_EVENT`,
`OR1200_RST_VALUE`) changed to `posedge` / active-high to match the older `or1200_defines.v` of the dataset. To apply:

    cp experiments/bench/patches/chipverilog_or1200_sb_fifo.v build/datasets/ChipVerilog/Des/or1200/or1200_sb/or1200_sb_fifo.v

Once applied, the official tool finds the module in the same directory and grades without a stub. The other undefined submodules (or1200_spram_*, or1200_dpram_*,
or1200_tpram_32x32, or1200_amultp2_32x32) are memory macros and a multiplier; the official tool's behavioral stubs were left because they are considered functionally equal to the originals.
