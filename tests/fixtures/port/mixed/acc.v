// P11 test Verilog-2001 original: non-ANSI ports, SV reserved word (logic) used as a name, `ifdef, header include
module acc (clk, rst, logic, en, sum);
  input clk;
  input rst;
  input [`DW-1:0] logic;
  input en;
  output [`DW-1:0] sum;
  `include "params.vh"
  reg [`DW-1:0] sum;
  always @(posedge clk) begin
    if (rst)
      sum <= INIT;
    else if (en)
`ifdef USE_SUB
      sum <= sum - logic;
`else
      sum <= sum + logic + `STEP;
`endif
  end
endmodule
