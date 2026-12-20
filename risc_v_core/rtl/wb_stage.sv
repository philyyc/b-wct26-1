// Write-back stage (task P2.2). Combinational.
//
// Drives the register-file write port. The value written to rd is the EX
// result, or for a load the data memory's read data (returned this cycle),
// shifted down from its byte lanes and sign- or zero-extended to 32 bits.
// Load data reaches younger instructions only through the register file's
// write-first bypass in ID, never through EX forwarding (AD10), so the load
// alignment below is not on the path into the ALU.
//
// Accesses are aligned (misaligned ones trap in MEM), so a halfword sits at
// offset 0 or 2 and a word at offset 0.

`default_nettype none

module wb_stage
  import core_pkg::*;
(
  input  logic      valid_i,
  input  mem_wb_t   mem_wb_i,
  input  word_t     dmem_rdata_i,

  // Register-file write
  output logic      we_o,
  output reg_addr_t waddr_o,
  output word_t     wdata_o
);

  word_t shifted;
  word_t load_data;

  assign shifted = dmem_rdata_i >> {mem_wb_i.byte_offset, 3'b000};

  always_comb begin
    unique case (mem_wb_i.mem_size)
      MEM_B:   load_data = {{24{shifted[7] && !mem_wb_i.mem_unsigned}}, shifted[7:0]};
      MEM_H:   load_data = {{16{shifted[15] && !mem_wb_i.mem_unsigned}}, shifted[15:0]};
      default: load_data = shifted;   // word: offset 0
    endcase
  end

  assign we_o    = valid_i && mem_wb_i.rd_we;
  assign waddr_o = mem_wb_i.rd;
  assign wdata_o = mem_wb_i.load ? load_data : mem_wb_i.result;

endmodule

`default_nettype wire
