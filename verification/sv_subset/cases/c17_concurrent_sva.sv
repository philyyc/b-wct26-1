// Concurrent SVA (assert property with an implication). Outside the subset:
// open-source Yosys front ends reject it; it needs the commercial Verific parser.
module c17_concurrent_sva (
  input  logic       clk_i,
  input  logic       rst_i,
  output logic [3:0] q_o
);
  always_ff @(posedge clk_i) begin
    if (rst_i)            q_o <= '0;
    else if (q_o != 4'd9) q_o <= q_o + 4'd1;
  end

`ifdef FORMAL
  a_hold: assert property (@(posedge clk_i) disable iff (rst_i) (q_o == 4'd9) |=> (q_o == 4'd9));
`endif
endmodule
