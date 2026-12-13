// Constant lookup table as a localparam array (e.g. a CORDIC arctan ROM).
module c06_const_rom (
  input  logic       clk_i,
  input  logic [1:0] addr_i,
  output logic [15:0] data_o
);
  localparam logic [15:0] ROM [4] = '{16'h3243, 16'h1DAC, 16'h0FAD, 16'h07F5};
  always_ff @(posedge clk_i) data_o <= ROM[addr_i];
endmodule
