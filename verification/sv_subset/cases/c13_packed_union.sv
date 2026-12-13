// Packed union (candidate for exclusion).
module c13_packed_union (
  input  logic [31:0] w_i,
  output logic [15:0] hi_o
);
  typedef union packed {
    logic [31:0]      word;
    logic [1:0][15:0] half;
  } u_t;
  u_t u;
  assign u    = w_i;
  assign hi_o = u.half[1];
endmodule
