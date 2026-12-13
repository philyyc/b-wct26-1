// Signed arithmetic with $signed, widening multiply and arithmetic shift.
module c11_signed_mult (
  input  logic signed [17:0] a_i,
  input  logic signed [17:0] b_i,
  output logic signed [35:0] p_o,
  output logic signed [17:0] s_o
);
  assign p_o = 36'(a_i) * 36'(b_i);
  assign s_o = a_i >>> 3;
endmodule
