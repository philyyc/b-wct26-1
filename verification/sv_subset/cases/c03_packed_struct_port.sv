// Packed struct from a package used as a port type and updated field by field.
package c03_pkg;
  typedef struct packed {
    logic        sign;
    logic [7:0]  exp;
    logic [22:0] man;
  } fp32_t;
endpackage

module c03_packed_struct_port
  import c03_pkg::*;
(
  input  logic  clk_i,
  input  fp32_t a_i,
  output fp32_t neg_o
);
  always_ff @(posedge clk_i) begin
    neg_o      <= a_i;
    neg_o.sign <= ~a_i.sign;
  end
endmodule
