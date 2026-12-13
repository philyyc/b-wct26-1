// Formal-only code: `ifdef FORMAL, register with an initial value, immediate assert/assume/cover, $past.
module c16_formal_props (
  input  logic       clk_i,
  input  logic       rst_i,
  output logic [3:0] q_o
);
  always_ff @(posedge clk_i) begin
    if (rst_i)               q_o <= '0;
    else if (q_o != 4'd9)    q_o <= q_o + 4'd1;
  end

`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;   // plain always: see coding_style.md
  always_comb if (!f_past_valid) assume (rst_i);
  always_comb if (f_past_valid) assert (q_o <= 4'd9);
  always_ff @(posedge clk_i) begin
    if (f_past_valid && !$past(rst_i) && $past(q_o) != 4'd9) assert (q_o == $past(q_o) + 4'd1);
  end
  always_comb cover (q_o == 4'd9);
`endif
endmodule
