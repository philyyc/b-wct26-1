// Package with localparam, typedef and function; imported in the module header.
package c01_pkg;
  localparam int unsigned W = 8;
  typedef logic [W-1:0] word_t;
  function automatic logic parity(word_t d);
    return ^d;
  endfunction
endpackage

module c01_package_import
  import c01_pkg::*;
(
  input  word_t a_i,
  output logic  p_o
);
  assign p_o = parity(a_i);
endmodule
