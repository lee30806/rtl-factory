// Test original for falling-edge domains: a rising-edge stage (hold) and falling-edge stages (conversion, accumulation) of the same clock
module ne_top (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       s_valid,
    output wire       s_ready,
    input  wire [7:0] s_data,
    output reg        m_valid,
    input  wire       m_ready,
    output wire [7:0] m_data,
    input  wire [3:0] n_in,
    output reg  [7:0] n_cnt,
    output reg  [7:0] p_q
);
    reg [7:0] hold;
    reg [7:0] conv;
    assign s_ready = !m_valid || m_ready;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            m_valid <= 1'b0;
            hold    <= 8'd0;
        end else if (s_ready) begin
            m_valid <= s_valid;
            hold    <= s_data;
        end
    end
    // converted at the falling edge half a period later. m_data at the next rising edge is hold ^ 8'h5A
    always @(negedge clk or negedge rst_n) begin
        if (!rst_n) conv <= 8'd0;
        else        conv <= hold ^ 8'h5A;
    end
    assign m_data = conv;
    // the falling-edge stage is received at the next rising edge (half-period path). If the falling-edge stage moves to the rising edge it is one cycle late
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) p_q <= 8'd0;
        else        p_q <= conv;
    end
    always @(negedge clk or negedge rst_n) begin
        if (!rst_n) n_cnt <= 8'd0;
        else        n_cnt <= n_cnt + {4'd0, n_in};
    end
endmodule
