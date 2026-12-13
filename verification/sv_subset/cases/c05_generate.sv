// Labelled generate-for and generate-if; parameterised submodule instances.
module c05_leaf #(parameter int unsigned W = 4) (
  input  logic [W-1:0] a_i,
  output logic [W-1:0] y_o
);
  assign y_o = ~a_i;
endmodule

module c05_generate #(
  parameter int unsigned N = 4,
  parameter bit          INVERT = 1'b1
) (
  input  logic [N*4-1:0] a_i,
  output logic [N*4-1:0] y_o
);
  for (genvar i = 0; i < N; i++) begin : g_lane
    if (INVERT) begin : g_inv
      c05_leaf #(.W(4)) u_leaf (.a_i(a_i[i*4 +: 4]), .y_o(y_o[i*4 +: 4]));
    end else begin : g_pass
      assign y_o[i*4 +: 4] = a_i[i*4 +: 4];
    end
  end
endmodule
