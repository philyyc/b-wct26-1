// Integer register file: 32 x 32 bits, three read ports, one write port (task P2.1).
//
// Architecture spec §5.2:
//   - x0 always reads 0, and writes to it are ignored.
//   - Reads are combinational (asynchronous), so the array maps to LUTRAM on
//     AMD 7-series parts (one copy per read port).
//   - Write-first bypass: a read of the register being written in the same
//     cycle returns the new value, so WB needs no extra forwarding path to ID.
//   - The third read port supplies rs3 for the Zfinx fused multiply-add
//     instructions (Phase 3); until then the core ties it off.
//
// The array is datapath state and is not reset (doc/coding_style.md):
// software initialises the registers it reads.

`default_nettype none

module regfile_3r1w
  import core_pkg::*;
(
  input  logic      clk_i,

  // Read ports
  input  reg_addr_t rs1_addr_i,
  output word_t     rs1_data_o,
  input  reg_addr_t rs2_addr_i,
  output word_t     rs2_data_o,
  input  reg_addr_t rs3_addr_i,
  output word_t     rs3_data_o,

  // Write port
  input  logic      rd_we_i,
  input  reg_addr_t rd_addr_i,
  input  word_t     rd_data_i
);

  word_t regs_q [NUM_REGS];
  logic  write;

  assign write = rd_we_i && (rd_addr_i != '0);

  always_ff @(posedge clk_i) begin
    if (write) regs_q[rd_addr_i] <= rd_data_i;
  end

  function automatic word_t read_port(reg_addr_t addr, word_t stored);
    if (addr == '0) return '0;
    if (write && addr == rd_addr_i) return rd_data_i;
    return stored;
  endfunction

  assign rs1_data_o = read_port(rs1_addr_i, regs_q[rs1_addr_i]);
  assign rs2_data_o = read_port(rs2_addr_i, regs_q[rs2_addr_i]);
  assign rs3_data_o = read_port(rs3_addr_i, regs_q[rs3_addr_i]);

endmodule

`default_nettype wire
