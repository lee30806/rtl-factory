// Temporary standard synchronizer cell. Replace when the in-house standard cell name and ports are received (P0 material).
// 2-stage flip-flop, active-low reset (to 0). Asynchronous reset if ASYNC_RST=1, synchronous if 0 (follows the design reset style).
// WIDTH > 1 is used only for gray code values.
module sync_2ff #(
  parameter int WIDTH = 1,
  parameter bit ASYNC_RST = 1'b1
) (
  input  logic             clk,
  input  logic             rst_n,
  input  logic [WIDTH-1:0] d,
  output logic [WIDTH-1:0] q
);
  logic [WIDTH-1:0] s1;
  if (ASYNC_RST) begin : g_async
    always_ff @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin
        s1 <= '0;
        q  <= '0;
      end else begin
        s1 <= d;
        q  <= s1;
      end
    end
  end else begin : g_sync
    always_ff @(posedge clk) begin
      if (!rst_n) begin
        s1 <= '0;
        q  <= '0;
      end else begin
        s1 <= d;
        q  <= s1;
      end
    end
  end
endmodule
