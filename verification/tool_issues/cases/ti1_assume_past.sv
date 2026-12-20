// TI1 workaround, the project pattern (doc/coding_style.md, "Formal
// properties"): the symbolic constant is a free input, assumed never to
// change. Same check as the reproducers; it must PASS with every front end.
module ti1_assume_past (
  input logic       clk_i,
  input logic [3:0] f_k
);
`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;
  always @(posedge clk_i) begin
    if (f_past_valid) assume (f_k == $past(f_k));
  end
  always @(posedge clk_i) begin
    if (f_past_valid) assert (f_k == $past(f_k));
  end
`endif
endmodule
