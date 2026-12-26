// Instruction fetch: the fetch PC and next-PC selection (tasks P2.2, P2.5).
//
// The instruction memory is a synchronous read (BRAM, architecture spec §5.1):
// the word at imem_addr_o is returned on imem_rdata_i in the cycle after a
// cycle with imem_req_o high, when the instruction is in ID. The memory must
// hold imem_rdata_i while imem_req_o is low (a BRAM read enable does this), so
// a stalled ID keeps its instruction without a hold register.
//
// Static not-taken prediction: the PC advances by 4 unless EX redirects
// (taken branch or jump), a trap is taken at the commit point, or an MRET
// commits there (fetch restarts at mepc, P2.5). A redirect
// updates the PC at the clock edge, so the target is fetched one cycle later
// and nothing combinational runs from EX or MEM to the memory address.
//
// pc_q is the address being fetched in this cycle. It is control state and is
// reset to RESET_PC. All addresses are 4-byte aligned (no C extension, plan
// A5): the branch target, the trap vector and the MRET target must be
// aligned, which the branch unit (misaligned targets trap instead of
// redirecting), mtvec and mepc (bits [1:0] read 0) guarantee.
//
// Parameters:
//   RESET_PC  address of the first instruction fetched after reset (aligned).

`default_nettype none

module if_stage
  import core_pkg::*;
#(
  parameter word_t RESET_PC = 32'h0000_0000
) (
  input  logic    clk_i,
  input  logic    rst_i,

  // Control (hazard_unit)
  input  pc_sel_e pc_sel_i,
  input  logic    stall_i,            // hold the PC and issue no fetch
  input  word_t   branch_target_i,    // from EX, used with PC_BRANCH
  input  word_t   trap_vector_i,      // from the trap unit, used with PC_TRAP
  input  word_t   mret_target_i,      // mepc, used with PC_MRET (P2.5)

  // Instruction memory request
  output logic    imem_req_o,
  output word_t   imem_addr_o
);

  if (RESET_PC[1:0] != 2'b00) begin : g_bad_reset_pc
    $fatal(1, "RESET_PC must be 4-byte aligned");
  end

  word_t pc_q;
  word_t pc_d;

  always_comb begin
    unique case (pc_sel_i)
      PC_BRANCH: pc_d = branch_target_i;
      PC_TRAP:   pc_d = trap_vector_i;
      PC_MRET:   pc_d = mret_target_i;
      default:   pc_d = stall_i ? pc_q : pc_q + 32'd4;
    endcase
  end

  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      pc_q <= RESET_PC;
    end else begin
      pc_q <= pc_d;
    end
  end

  assign imem_req_o  = !rst_i && !stall_i;
  assign imem_addr_o = pc_q;

endmodule

`default_nettype wire
