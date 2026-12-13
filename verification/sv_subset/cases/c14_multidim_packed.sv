// Multi-dimensional packed arrays and unpacked register arrays.
module c14_multidim_packed (
  input  logic             clk_i,
  input  logic             we_i,
  input  logic [1:0]       waddr_i,
  input  logic [3:0][7:0]  wdata_i,
  input  logic [1:0]       raddr_i,
  output logic [3:0][7:0]  rdata_o
);
  logic [3:0][7:0] mem_q [4];
  always_ff @(posedge clk_i) if (we_i) mem_q[waddr_i] <= wdata_i;
  assign rdata_o = mem_q[raddr_i];
endmodule
