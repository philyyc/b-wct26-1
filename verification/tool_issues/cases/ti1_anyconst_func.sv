// TI1 reproducer: the $anyconst system function, the other way to declare a
// symbolic constant. Same check as ti1_anyconst_attr.sv. yosys-slang rejects
// the function ("unknown system name"). See ../README.md.
module ti1_anyconst_func (
  input logic clk_i
);
  logic [3:0] f_k;
  assign f_k = $anyconst;

`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;
  always @(posedge clk_i) begin
    if (f_past_valid) assert (f_k == $past(f_k));
  end
`endif
endmodule
