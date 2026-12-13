// Typed parameters, $clog2, $bits, localparam derived from parameters.
module c04_param_types #(
  parameter int unsigned DEPTH = 16,
  parameter int unsigned WIDTH = 12
) (
  input  logic [$clog2(DEPTH)-1:0] idx_i,
  input  logic [WIDTH-1:0]         d_i,
  output logic [$bits(d_i)+3:0]    q_o
);
  localparam int unsigned EXTRA = 4;
  assign q_o = {{EXTRA{1'b0}}, d_i} + {{($bits(q_o)-$clog2(DEPTH)){1'b0}}, idx_i};
endmodule
