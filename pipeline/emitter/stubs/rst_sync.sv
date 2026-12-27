// Temporary standard reset synchronizer cell. Replace when the in-house standard cell name and ports are received (P0 material).
// Asynchronous assert (rst_n_sync = 0 as soon as rst_n is 0), synchronous deassert (1 at the second rising edge of clk after rst_n becomes 1).
module rst_sync (
  input  logic clk,
  input  logic rst_n,
  output logic rst_n_sync
);
  logic s1;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      s1         <= 1'b0;
      rst_n_sync <= 1'b0;
    end else begin
      s1         <= 1'b1;
      rst_n_sync <= s1;
    end
  end
endmodule
