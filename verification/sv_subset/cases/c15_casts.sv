// Size casts, type casts to a typedef and the streaming operator (bit reverse).
module c15_casts (
  input  logic [7:0]  a_i,
  output logic [15:0] wide_o,
  output logic [7:0]  rev_o
);
  typedef logic [15:0] half_t;
  assign wide_o = half_t'(a_i) + 16'(a_i);
  assign rev_o  = {<<{a_i}};
endmodule
