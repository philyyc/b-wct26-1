// TI1 reproducer: a signal with the (* anyconst *) attribute must keep one
// value for the whole trace. The assertion checks exactly that, so it holds
// when the front end honours the attribute (expected: PASS) and fails when
// the signal is left free to change (yosys-slang: FAIL). See ../README.md.
module ti1_anyconst_attr (
  input logic clk_i
);
  (* anyconst *) logic [3:0] f_k;

`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;
  always @(posedge clk_i) begin
    if (f_past_valid) assert (f_k == $past(f_k));
  end
`endif
endmodule
