// Temporary standard pulse synchronizer cell. Replace when the in-house standard cell name and ports are received (P0 material).
// Sender: flip tog at every src_clk edge where d is 1. Receiver: synchronize tog in 2 stages (s1, s2),
// and q = 1 (one dst_clk cycle) if it differs from the value delayed one more stage (s3). Pulses must be at least 3 cycles of the slower clock apart.
// Reset is active-low on both sides (to 0). Asynchronous if ASYNC_RST=1, synchronous if 0 (follows the design reset style).
module sync_pulse #(
  parameter bit ASYNC_RST = 1'b1
) (
  input  logic src_clk,
  input  logic src_rst_n,
  input  logic dst_clk,
  input  logic dst_rst_n,
  input  logic d,
  output logic q
);
  logic tog, s1, s2, s3;
  if (ASYNC_RST) begin : g_async
    always_ff @(posedge src_clk or negedge src_rst_n) begin
      if (!src_rst_n) tog <= 1'b0;
      else            tog <= tog ^ d;
    end
    always_ff @(posedge dst_clk or negedge dst_rst_n) begin
      if (!dst_rst_n) {s1, s2, s3} <= '0;
      else            {s1, s2, s3} <= {tog, s1, s2};
    end
  end else begin : g_sync
    always_ff @(posedge src_clk) begin
      if (!src_rst_n) tog <= 1'b0;
      else            tog <= tog ^ d;
    end
    always_ff @(posedge dst_clk) begin
      if (!dst_rst_n) {s1, s2, s3} <= '0;
      else            {s1, s2, s3} <= {tog, s1, s2};
    end
  end
  assign q = s2 ^ s3;
endmodule
