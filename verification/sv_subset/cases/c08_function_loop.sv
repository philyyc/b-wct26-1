// Automatic function with a for loop (leading-zero count), called from always_comb.
module c08_function_loop (
  input  logic [23:0] a_i,
  output logic [4:0]  lz_o
);
  function automatic logic [4:0] clz24(logic [23:0] v);
    logic [4:0] n;
    logic       found;
    n     = 5'd24;
    found = 1'b0;
    for (int i = 23; i >= 0; i--) begin
      if (!found && v[i]) begin
        n     = 5'(23 - i);
        found = 1'b1;
      end
    end
    return n;
  endfunction

  always_comb lz_o = clz24(a_i);
endmodule
