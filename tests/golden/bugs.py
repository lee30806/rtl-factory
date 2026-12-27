"""Bug injection into golden blocks (P2 mismatch report test, P4 Repair evaluation). name → (block, function fixing the IR, cause node)."""


def _blk(raw, bid):
    return next(b for b in raw["blocks"] if b["id"] == bid)


def _tr(raw, bid, tid):
    return next(t for t in _blk(raw, bid)["transitions"] if t["id"] == tid)


BUGS = {
    # FSM transition condition: segment length counted off by one
    "cobs_transition": ("axis_cobs_decode",
                        lambda r: _tr(r, "k_fsm", "t_seg_next").update(cond=_tr(r, "k_fsm", "t_seg_next")["cond"].replace("8'd1", "8'd2")),
                        "blocks/k_fsm/transitions/t_seg_next"),
    # datapath: output byte taken from the wrong lane
    "adapter_shift": ("axis_adapter",
                      lambda r: _blk(r, "k_data").update(body=_blk(r, "k_data")["body"].replace(
                          "s_axis_tdata_reg <= s_axis_tdata_reg >> SEG_DATA_WIDTH;", "s_axis_tdata_reg <= s_axis_tdata_reg >> (SEG_DATA_WIDTH * 2);")),
                      "blocks/k_data"),
    # multiple clocks: wrong output field position
    "fifo_slice": ("axis_async_fifo",
                   lambda r: _blk(r, "k_m_comb").update(body=_blk(r, "k_m_comb")["body"].replace(
                       "m_axis_tid = m_axis_pipe_reg1[ID_OFFSET +: ID_WIDTH];", "m_axis_tid = m_axis_pipe_reg1[ID_OFFSET+1 +: ID_WIDTH];")),
                   "blocks/k_m_comb"),
}
