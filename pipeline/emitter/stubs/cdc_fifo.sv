// Temporary standard asynchronous FIFO cell. Replace when the in-house standard cell name and ports are received (P0 material).
// valid/ready on both ends. Pointers are binary counters counting to twice DEPTH and their gray code registers,
// and the other side's gray pointer is synchronized in 2 stages (wq1, wq2 / rq1, rq2) to decide full and empty.
// Receive-side data reads the entry at the read pointer combinationally. Reset is active-low on both sides (asynchronous if ASYNC_RST=1,
// synchronous if 0; follows the design reset style),
// resetting only one side misaligns the pointers, so both resets are applied together. DEPTH is a power of two, at least 2.
module cdc_fifo #(
  parameter int WIDTH = 1,
  parameter int DEPTH = 2,
  parameter bit ASYNC_RST = 1'b1
) (
  input  logic             src_clk,
  input  logic             src_rst_n,
  input  logic             src_valid,
  output logic             src_ready,
  input  logic [WIDTH-1:0] src_data,
  input  logic             dst_clk,
  input  logic             dst_rst_n,
  output logic             dst_valid,
  input  logic             dst_ready,
  output logic [WIDTH-1:0] dst_data
);
  localparam int A = $clog2(DEPTH);
  localparam logic [A:0] FULL = (A + 1)'(DEPTH);
  localparam logic [A:0] ONE = (A + 1)'(1);

  logic [WIDTH-1:0] mem [DEPTH];
  logic [A:0] wbin, wgray, rbin, rgray, wq1, wq2, rq1, rq2;
  logic [A:0] wnext, rnext, rq2_bin;

  function automatic logic [A:0] gray2bin(input logic [A:0] g);
    for (int i = 0; i <= A; i++) gray2bin[i] = ^(g >> i);
  endfunction

  assign wnext = wbin + ONE;
  assign rnext = rbin + ONE;
  assign rq2_bin = gray2bin(rq2);
  assign src_ready = (wbin - rq2_bin) != FULL;
  assign dst_valid = rgray != wq2;
  assign dst_data = mem[rbin[A-1:0]];

  if (ASYNC_RST) begin : g_src_async
    always_ff @(posedge src_clk or negedge src_rst_n) begin
      if (!src_rst_n) begin
        wbin  <= '0;
        wgray <= '0;
        rq1   <= '0;
        rq2   <= '0;
      end else begin
        rq1 <= rgray;
        rq2 <= rq1;
        if (src_valid && src_ready) begin
          wbin  <= wnext;
          wgray <= wnext ^ (wnext >> 1);
        end
      end
    end
  end else begin : g_src_sync
    always_ff @(posedge src_clk) begin
      if (!src_rst_n) begin
        wbin  <= '0;
        wgray <= '0;
        rq1   <= '0;
        rq2   <= '0;
      end else begin
        rq1 <= rgray;
        rq2 <= rq1;
        if (src_valid && src_ready) begin
          wbin  <= wnext;
          wgray <= wnext ^ (wnext >> 1);
        end
      end
    end
  end

  always_ff @(posedge src_clk) begin
    if (src_valid && src_ready) mem[wbin[A-1:0]] <= src_data;
  end

  if (ASYNC_RST) begin : g_dst_async
    always_ff @(posedge dst_clk or negedge dst_rst_n) begin
      if (!dst_rst_n) begin
        rbin  <= '0;
        rgray <= '0;
        wq1   <= '0;
        wq2   <= '0;
      end else begin
        wq1 <= wgray;
        wq2 <= wq1;
        if (dst_valid && dst_ready) begin
          rbin  <= rnext;
          rgray <= rnext ^ (rnext >> 1);
        end
      end
    end
  end else begin : g_dst_sync
    always_ff @(posedge dst_clk) begin
      if (!dst_rst_n) begin
        rbin  <= '0;
        rgray <= '0;
        wq1   <= '0;
        wq2   <= '0;
      end else begin
        wq1 <= wgray;
        wq2 <= wq1;
        if (dst_valid && dst_ready) begin
          rbin  <= rnext;
          rgray <= rnext ^ (rnext >> 1);
        end
      end
    end
  end
endmodule
