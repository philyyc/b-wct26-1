// Type parameter: a register stage whose payload type is chosen by the instantiating module.
module c18_stage #(
  parameter type T = logic [7:0]
) (
  input  logic clk_i,
  input  T     d_i,
  output T     q_o
);
  always_ff @(posedge clk_i) q_o <= d_i;
endmodule

module c18_type_param (
  input  logic        clk_i,
  input  logic [11:0] d_i,
  output logic [11:0] q_o
);
  typedef struct packed { logic [3:0] tag; logic [7:0] data; } item_t;
  item_t q;
  c18_stage #(.T(item_t)) u_stage (.clk_i(clk_i), .d_i(item_t'(d_i)), .q_o(q));
  assign q_o = q;
endmodule
