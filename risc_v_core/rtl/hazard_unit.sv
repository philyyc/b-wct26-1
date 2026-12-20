// Stall, flush and redirect control of the 5-stage pipeline (task P2.2). Combinational.
//
// Three events, in priority order (architecture spec §5.1, §5.5):
//
//   1. Trap at the commit point (mem_trap_i): the instruction in MEM has an
//      exception. It goes on to WB (to retire as trapped, with no effect), the
//      younger instructions in IF, ID and EX are squashed, and fetch restarts
//      at the trap vector.
//   2. Redirect from EX (ex_redirect_i): a taken branch or jump without an
//      exception. It goes on to MEM, the two younger instructions in IF and ID
//      are squashed, and fetch restarts at the target (2-cycle penalty).
//   3. Load-use stall: the instruction in ID reads the destination of a load
//      in EX. IF and ID hold for one cycle and a bubble enters EX. The next
//      cycle the load is in MEM and its data reaches EX through the WB
//      forwarding path one cycle later, so one bubble is enough.
//
// A load in EX cannot redirect, so events 2 and 3 never coincide. When 1 and
// 3 coincide, the flush wins: the stalled instructions are squashed anyway.
//
// Outputs (the pipeline registers live in core_pipeline):
//   pc_sel_o       next fetch address: PC_TRAP, PC_BRANCH or PC_SEQ
//   stall_front_o  IF and ID hold, and no fetch is issued (raw load-use;
//                  ignored by the stage registers when a flush is active)
//   flush_front_o  the instructions in IF and ID are squashed
//   flush_ex_o     the instruction in EX is squashed
//
// Later tasks add stall and flush sources here: EX held by a multi-cycle unit
// (P2.3, P2.6), CSR serialisation (P2.4), interrupts and MRET (P2.5).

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

  // Instruction in EX
  input  logic      ex_valid_i,
  input  logic      ex_mem_read_i,
  input  logic      ex_rd_we_i,
  input  reg_addr_t ex_rd_i,
  input  logic      ex_redirect_i,   // taken branch or jump, no exception

  // Instruction in MEM
  input  logic      mem_trap_i,      // valid and has an exception

  output pc_sel_e   pc_sel_o,
  output logic      stall_front_o,
  output logic      flush_front_o,
  output logic      flush_ex_o
);

  logic load_in_ex;
  logic load_use;

  // rd_we is clear for rd = x0, so a load to x0 never stalls.
  assign load_in_ex = ex_valid_i && ex_mem_read_i && ex_rd_we_i;
  assign load_use   = load_in_ex && id_valid_i &&
                      ((id_rs1_used_i && id_rs1_i == ex_rd_i) ||
                       (id_rs2_used_i && id_rs2_i == ex_rd_i));

  always_comb begin
    if (mem_trap_i) begin
      pc_sel_o = PC_TRAP;
    end else if (ex_redirect_i) begin
      pc_sel_o = PC_BRANCH;
    end else begin
      pc_sel_o = PC_SEQ;
    end
  end

  assign stall_front_o = load_use;
  assign flush_front_o = mem_trap_i || ex_redirect_i;
  assign flush_ex_o    = mem_trap_i;

endmodule

`default_nettype wire
