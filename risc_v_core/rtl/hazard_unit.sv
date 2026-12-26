// Stall, flush and redirect control of the 5-stage pipeline (tasks P2.2-P2.5).
// Combinational.
//
// Six events, in priority order (architecture spec §5.1, §5.4, §5.5):
//
//   0. Interrupt (P2.5): irq_i (an enabled interrupt is pending, from
//      csr_unit's registers) is taken on the oldest instruction not yet
//      committed: the one in MEM, or, when MEM is empty, the one in EX (which
//      may be waiting for its xu unit: the operation is killed, so interrupt
//      latency does not depend on unit latency, AD4). That instruction, the
//      victim, does not execute: it is squashed with everything younger
//      (intr_mem_o drops it from MEM; it does not retire), its PC becomes
//      mepc, and fetch restarts at the trap vector. With MEM and EX both
//      empty the interrupt waits for the next instruction to reach EX.
//   1. Trap at the commit point (mem_trap_i): the instruction in MEM has an
//      exception. It goes on to WB (to retire as trapped, with no effect), the
//      younger instructions in IF, ID and EX are squashed, and fetch restarts
//      at the trap vector. MRET committing in MEM (mem_mret_i, P2.5) is
//      handled the same way, except that it retires normally and fetch
//      restarts at mepc: its effects on mstatus happen at commit, so the
//      younger instructions are refetched under the new state.
//   2. Redirect from EX (ex_redirect_i): a taken branch or jump without an
//      exception. It goes on to MEM, the two younger instructions in IF and ID
//      are squashed, and fetch restarts at the target (2-cycle penalty).
//   3. Load-use stall: the instruction in ID reads a register whose newest
//      value comes from a load still in EX or MEM. IF and ID hold and a
//      bubble enters EX, until the load reaches WB; the instruction then reads
//      the load data in ID through the register file's write-first bypass.
//      A dependent instruction right after the load waits 2 cycles, one with
//      an instruction in between waits 1 (architecture decision AD10: load
//      data is never forwarded to EX, which keeps the BRAM output, load
//      alignment and the ALU out of one cycle, timing rule T1).
//      A load in MEM does not stall a reader if the instruction in EX also
//      writes that register: that newer value is forwarded from MEM.
//
//   4. EX hold (P2.3): the instruction in EX waits for its multi-cycle unit
//      on the xu port (xu_issue). EX, ID and IF hold and a bubble enters MEM,
//      until the cycle of the response handshake. The load-use logic needs no
//      change: an instruction held in ID re-evaluates its stall every cycle,
//      and the loads ahead of it drain to WB meanwhile.
//
//   5. CSR serialisation (P2.4). Every CSR state change happens at the commit
//      point (MEM), so:
//      - a CSR instruction in ID waits while EX holds an instruction: it then
//        enters EX only after every older instruction has committed (the one
//        in MEM commits as it enters), and reads the current value there;
//      - any instruction in ID waits while a CSR write is in EX or MEM: it is
//        decoded again after the write has committed, so it sees the new
//        frm (DYN rounding, decoder) and, from P2.5, mstatus and mtvec.
//      A CSR instruction right behind another instruction costs one bubble; a
//      CSR write costs two bubbles for the instruction after it.
//
// A load in EX cannot redirect, so events 2 and 3 never coincide; an xu
// instruction never redirects, so 2 and 4 never coincide either. When 0 or 1
// coincides with 2-5, the flush wins: the held instructions are squashed
// anyway (an xu operation in EX is then killed by xu_issue). An exception or
// MRET in MEM never coincides with an interrupt: mem_stage gives the
// interrupt priority (the victim's own exception is raised again when it
// re-executes).
//
// Outputs (the pipeline registers live in core_pipeline):
//   pc_sel_o       next fetch address: PC_TRAP, PC_MRET, PC_BRANCH or PC_SEQ
//   intr_o         an interrupt is taken this cycle (trap port)
//   intr_mem_o     ... on the instruction in MEM (which is then not committed
//                  and does not go to WB)
//   stall_front_o  IF and ID hold, and no fetch is issued (load-use or EX
//                  hold; ignored by the stage registers when a flush is active)
//   hold_ex_o      the instruction in EX stays there, and MEM gets a bubble
//   flush_front_o  the instructions in IF and ID are squashed
//   flush_ex_o     the instruction in EX is squashed
//

`default_nettype none

module hazard_unit
  import core_pkg::*;
(
  // Instruction in ID
  input  logic      id_valid_i,
  input  reg_addr_t id_rs1_i,
  input  reg_addr_t id_rs2_i,
  input  logic      id_rs1_used_i,
  input  logic      id_rs2_used_i,
  input  logic      id_csr_i,        // a CSR instruction

  // Instruction in EX
  input  logic      ex_valid_i,
  input  logic      ex_mem_read_i,
  input  logic      ex_rd_we_i,
  input  reg_addr_t ex_rd_i,
  input  logic      ex_redirect_i,   // taken branch or jump, no exception
  input  logic      ex_xu_wait_i,    // waiting for its xu unit (xu_issue)
  input  logic      ex_csr_we_i,     // a CSR write

  // Instruction in MEM
  input  logic      mem_valid_i,
  input  logic      mem_mem_read_i,
  input  logic      mem_rd_we_i,
  input  reg_addr_t mem_rd_i,
  input  logic      mem_trap_i,      // valid and has an exception
  input  logic      mem_csr_we_i,    // valid CSR write (it commits this cycle)
  input  logic      mem_mret_i,      // MRET committing (P2.5)
  // Interrupt pending and enabled (csr_unit, P2.5)
  input  logic      irq_i,

  output pc_sel_e   pc_sel_o,
  output logic      intr_o,
  output logic      intr_mem_o,
  output logic      stall_front_o,
  output logic      hold_ex_o,
  output logic      flush_front_o,
  output logic      flush_ex_o
);

  logic ex_writes;
  logic load_in_ex;
  logic load_in_mem;
  logic load_use;
  logic csr_wait;
  logic flush_all;     // trap, interrupt or MRET at the commit point

  // rd_we is clear for rd = x0, so a load to x0 never stalls.
  assign ex_writes   = ex_valid_i && ex_rd_we_i;
  assign load_in_ex  = ex_writes && ex_mem_read_i;
  assign load_in_mem = mem_valid_i && mem_rd_we_i && mem_mem_read_i;

  // The newest value of rs is load data not yet in WB.
  function automatic logic waits_for_load(reg_addr_t rs);
    if (ex_writes && ex_rd_i == rs) return load_in_ex;
    return load_in_mem && mem_rd_i == rs;
  endfunction

  assign load_use = id_valid_i &&
                    ((id_rs1_used_i && waits_for_load(id_rs1_i)) ||
                     (id_rs2_used_i && waits_for_load(id_rs2_i)));

  assign csr_wait = id_valid_i &&
                    ((id_csr_i && ex_valid_i) ||
                     (ex_valid_i && ex_csr_we_i) ||
                     (mem_valid_i && mem_csr_we_i));

  assign intr_o     = irq_i && (mem_valid_i || ex_valid_i);
  assign intr_mem_o = irq_i && mem_valid_i;
  assign flush_all  = mem_trap_i || intr_o || mem_mret_i;

  always_comb begin
    if (mem_trap_i || intr_o) begin
      pc_sel_o = PC_TRAP;
    end else if (mem_mret_i) begin
      pc_sel_o = PC_MRET;
    end else if (ex_redirect_i) begin
      pc_sel_o = PC_BRANCH;
    end else begin
      pc_sel_o = PC_SEQ;
    end
  end

  assign stall_front_o = load_use || ex_xu_wait_i || csr_wait;
  assign hold_ex_o     = ex_xu_wait_i && !flush_all;
  assign flush_front_o = flush_all || ex_redirect_i;
  assign flush_ex_o    = flush_all;

endmodule

`default_nettype wire
