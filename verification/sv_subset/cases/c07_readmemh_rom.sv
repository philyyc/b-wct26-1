// ROM initialised from a hex file with $readmemh (e.g. polynomial coefficients).
module c07_readmemh_rom (
  input  logic       clk_i,
  input  logic [1:0] addr_i,
  output logic [15:0] data_o
);
  logic [15:0] rom [4];
  initial $readmemh("c07_rom.hex", rom);
  always_ff @(posedge clk_i) data_o <= rom[addr_i];
endmodule
