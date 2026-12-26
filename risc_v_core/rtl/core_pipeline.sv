// Five-stage in-order RV32IM + Zicsr + Xtrig pipeline (tasks P2.2-P2.6; architecture spec §5.1).
//
//   IF   if_stage     fetch PC, next-PC select; synchronous instruction memory
//   ID   id_stage     decode, register-file read, exceptions found in ID,
//                     forwarding select (forward_unit, registered into ID/EX)
//   EX   ex_stage     forwarding muxes, ALU, branch unit, misaligned target
//        xu_issue     issue on the xu port, EX hold, operand hold, kill
//   MEM  mem_stage    data-memory request, misaligned access, commit point
//   WB   wb_stage     load data, register-file write
//   hazard_unit       load-use stall, EX hold, CSR serialisation, branch
//                     flush, trap, interrupt and MRET flush, next-PC select
//   core_rvfi         RVFI retirement port (only with RISCV_FORMAL)
//
// This module is the pipeline on its own: it can be simulated and proved
// without the CSR file, the trap unit or the multi-cycle units, which attach
// through the ports below (core_top) and through hazard_unit. It holds the
// pipeline registers; the stage modules are combinational.
//
// Timing:
//   - One instruction per cycle when there is no hazard.
//   - Forwarding of ALU results from MEM and WB to both EX operands; results
//     three or more instructions older, and all load data, come from the
//     register file (write-first).
//   - Load-use: two bubbles for a reader right after the load, one with an
//     instruction in between (AD10: load data reaches readers through the
//     register file in ID, not through EX forwarding). Taken branch or jump:
//     two bubbles (resolved in EX, static not-taken prediction). Trap and
//     MRET: three bubbles (taken in MEM). Interrupt: the handler's first
//     instruction retires 5 cycles after the interrupt is taken.
//   - xu instruction (M, Xtrig; later the FPU): EX holds from its issue cycle
//     to the response handshake, W + L cycles in all, where W is the number
//     of cycles req_ready_i is low after the request is raised and L the
//     unit's latency; that is W + L bubbles. Its result forwards like an ALU
//     result.
//   - CSR instruction: one bubble when an instruction is right ahead of it in
//     EX (it waits for EX to empty); a CSR write adds two bubbles before the
//     next instruction (which waits in ID until the write has committed).
//
// Memory ports (BRAM, no wait states, plan A2):
//   imem  read: rdata is the word at the address of the last cycle with
//         imem_req_o high, valid from the next cycle, and held while
//         imem_req_o is low.
//   dmem  read or write: on a read, rdata is valid in the next cycle. On a
//         write, the bytes with dmem_be_o set are written at the clock edge.
//         The address is word-aligned and the byte lanes select the bytes.
//
// Trap port (to csr_unit, P2.5): trap_o is high in the cycle a trap is taken,
// and the pipeline fetches next from trap_vector_i (sampled in that cycle;
// must be 4-byte aligned). Two kinds:
//   exception  (trap_intr_o low) an instruction with an exception is at the
//              commit point (MEM), with its cause, PC and mtval. The younger
//              instructions are squashed; the trapping instruction retires
//              without writing rd or memory.
//   interrupt  (trap_intr_o high) irq_i, an enabled interrupt pending, is
//              taken on the oldest instruction not yet committed: the one in
//              MEM, else the one in EX (hazard_unit). trap_pc_o is its PC
//              (mepc); it is squashed with everything younger and never
//              retires. trap_cause_o and trap_tval_o do not apply (csr_unit
//              chooses the interrupt cause; mtval is 0).
// MRET: mret_o is high when an MRET commits (csr_unit restores mstatus); the
// younger instructions are squashed and fetch restarts at mret_target_i
// (mepc, 4-byte aligned).
//
// xu port (doc/coprocessor_interface.md; core side in xu_issue): one request
// bus shared by every unit, with xu_unit_o naming the unit of the instruction
// in EX. core_top routes the request and the response (xu_router): to the
// multiplier, the divider, or the exported coprocessor port (Xtrig, P2.6).
// The response flags of the committing instruction go to fflags (commit
// port), so Xtrig exception flags accrue there.
//
// CSR port (P2.4; csr_unit in core_top): the CSR instruction in EX reads
// csr_addr_o and receives csr_rdata_i in the same cycle; it is the oldest
// instruction not yet committed (hazard_unit), so the value is current. At the
// commit point, commit_o marks an instruction committing without a trap (for
// minstret), with its CSR write (csr_we_o, csr_waddr_o, csr_wdata_o: the new
// value) and its exception flags (fflags_o). frm_i is fcsr.frm, for the
// decoder.
//
// Parameters:
//   RESET_PC       first fetch address after reset (4-byte aligned)
//   XTRIG_OP_MASK  implemented Xtrig operations (decoder, ISA rule I2; 0 for
//                  a core without the coprocessor)

`default_nettype none

module core_pipeline
  import core_pkg::*;
#(
  parameter word_t      RESET_PC      = 32'h0000_0000,
  parameter logic [7:0] XTRIG_OP_MASK = XTRIG_OP_MASK_ALL
) (
  input  logic        clk_i,
  input  logic        rst_i,

  // Instruction memory
  output logic        imem_req_o,
  output word_t       imem_addr_o,
  input  word_t       imem_rdata_i,

  // Data memory
  output logic        dmem_req_o,
  output logic        dmem_we_o,
  output logic [3:0]  dmem_be_o,
  output word_t       dmem_addr_o,
  output word_t       dmem_wdata_o,
  input  word_t       dmem_rdata_i,

  // Commit-point trap
  output logic        trap_o,
  output logic        trap_intr_o,
  output exc_cause_e  trap_cause_o,
  output word_t       trap_pc_o,
  output word_t       trap_tval_o,
  input  word_t       trap_vector_i,
  output logic        mret_o,
  input  word_t       mret_target_i,
  input  logic        irq_i,

  // CSR port (csr_unit)
  output csr_addr_t   csr_addr_o,
  input  word_t       csr_rdata_i,
  output logic        commit_o,
  output logic        csr_we_o,
  output csr_addr_t   csr_waddr_o,
  output word_t       csr_wdata_o,
  output logic [4:0]  fflags_o,
  input  rm_t         frm_i,

  // xu port (core side)
  output xu_unit_e    xu_unit_o,
  output logic        xu_req_valid_o,
  input  logic        xu_req_ready_i,
  output xu_op_t      xu_req_op_o,
  output rm_t         xu_req_rm_o,
  output word_t       xu_req_a_o,
  output word_t       xu_req_b_o,
  input  logic        xu_rsp_valid_i,
  output logic        xu_rsp_ready_o,
  input  word_t       xu_rsp_data_i,
  input  logic [4:0]  xu_rsp_flags_i,
  output logic        xu_kill_o

`ifdef RISCV_FORMAL
  ,
  // RVFI (core_rvfi)
  output logic        rvfi_valid_o,
  output logic [63:0] rvfi_order_o,
  output word_t       rvfi_insn_o,
  output logic        rvfi_trap_o,
  output logic        rvfi_halt_o,
  output logic        rvfi_intr_o,
  output logic [1:0]  rvfi_mode_o,
  output logic [1:0]  rvfi_ixl_o,
  output reg_addr_t   rvfi_rs1_addr_o,
  output reg_addr_t   rvfi_rs2_addr_o,
  output word_t       rvfi_rs1_rdata_o,
  output word_t       rvfi_rs2_rdata_o,
  output reg_addr_t   rvfi_rd_addr_o,
  output word_t       rvfi_rd_wdata_o,
  output word_t       rvfi_pc_rdata_o,
  output word_t       rvfi_pc_wdata_o,
  output word_t       rvfi_mem_addr_o,
  output logic [3:0]  rvfi_mem_rmask_o,
  output logic [3:0]  rvfi_mem_wmask_o,
  output word_t       rvfi_mem_rdata_o,
  output word_t       rvfi_mem_wdata_o
`endif
);

  // ---- Control ----------------------------------------------------------------------

  pc_sel_e pc_sel;
  logic    stall_front;
  logic    hold_ex;
  logic    flush_front;
  logic    flush_ex;
  logic    ex_xu_wait;
  logic    intr;           // an interrupt is taken this cycle
  logic    intr_mem;       // ... on the instruction in MEM

  // ---- IF -------------------------------------------------------------------------------

  word_t ex_target;

  if_stage #(
    .RESET_PC (RESET_PC)
  ) u_if_stage (
    .clk_i           (clk_i),
    .rst_i           (rst_i),
    .pc_sel_i        (pc_sel),
    .stall_i         (stall_front),
    .branch_target_i (ex_target),
    .trap_vector_i   (trap_vector_i),
    .mret_target_i   (mret_target_i),
    .imem_req_o      (imem_req_o),
    .imem_addr_o     (imem_addr_o)
  );

  // IF/ID: the fetch issued this cycle; its word arrives on imem_rdata_i.
  logic  if_id_valid_q;
  word_t if_id_pc_q;

  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      if_id_valid_q <= 1'b0;
    end else if (flush_front) begin
      if_id_valid_q <= 1'b0;
    end else if (!stall_front) begin
      if_id_valid_q <= imem_req_o;
    end
  end

  always_ff @(posedge clk_i) begin
    if (imem_req_o) if_id_pc_q <= imem_addr_o;
  end

  // ---- ID -------------------------------------------------------------------------------

  reg_addr_t id_rs1;
  reg_addr_t id_rs2;
  word_t     id_rs1_val;
  word_t     id_rs2_val;
  logic      id_rs1_used;
  logic      id_rs2_used;
  logic      id_csr;
  id_ex_t    id_ex_d;
  logic      ex_we;
  logic      mem_fwd_we;
  logic      id_ex_valid_q;
  id_ex_t    id_ex_q;
  logic      ex_mem_valid_q;
  ex_mem_t   ex_mem_q;

  logic      mem_wb_valid_q;
  mem_wb_t   mem_wb_q;

  // Forwarding sources (forward_unit): load data is never forwarded (AD10).
  assign ex_we      = id_ex_valid_q && id_ex_q.rd_we;
  assign mem_fwd_we = ex_mem_valid_q && ex_mem_q.rd_we && !ex_mem_q.mem_read;

  id_stage #(
    .XTRIG_OP_MASK (XTRIG_OP_MASK)
  ) u_id_stage (
    .pc_i       (if_id_pc_q),
    .inst_i     (imem_rdata_i),
    .frm_i      (frm_i),
    .rs1_o      (id_rs1),
    .rs2_o      (id_rs2),
    .rs1_val_i  (id_rs1_val),
    .rs2_val_i  (id_rs2_val),
    .ex_we_i    (ex_we),
    .ex_rd_i    (id_ex_q.rd),
    .mem_we_i   (mem_fwd_we),
    .mem_rd_i   (ex_mem_q.rd),
    .rs1_used_o (id_rs1_used),
    .rs2_used_o (id_rs2_used),
    .csr_o      (id_csr),
    .id_ex_o    (id_ex_d)
  );

  // Register file. Written in WB; the write-first bypass makes a write visible
  // to a read in ID in the same cycle. rs3 is for the Zfinx FMA (Phase 3).
  logic      wb_we;
  reg_addr_t wb_waddr;
  word_t     wb_wdata;

  regfile_3r1w u_regfile (
    .clk_i      (clk_i),
    .rs1_addr_i (id_rs1),
    .rs1_data_o (id_rs1_val),
    .rs2_addr_i (id_rs2),
    .rs2_data_o (id_rs2_val),
    .rs3_addr_i ('0),
    /* verilator lint_off PINCONNECTEMPTY */  // rs3 unused until Zfinx FMA (P3.6)
    .rs3_data_o (),
    /* verilator lint_on PINCONNECTEMPTY */
    .rd_we_i    (wb_we),
    .rd_addr_i  (wb_waddr),
    .rd_data_i  (wb_wdata)
  );

  // ID/EX. The payload loads whenever ID moves on, even when the instruction
  // is squashed (its valid bit is then cleared): the flush, which comes from
  // the branch compare in EX, stays off the payload's wide load enable.
  logic   id_ex_load;
  logic   id_ex_payload_load;

  assign id_ex_load         = if_id_valid_q && !stall_front && !flush_front;
  assign id_ex_payload_load = if_id_valid_q && !stall_front;

  // While EX is held, its instruction stays; otherwise the next one (or a
  // bubble) enters. hold_ex is never set together with a flush of EX.
  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      id_ex_valid_q <= 1'b0;
    end else if (!hold_ex) begin
      id_ex_valid_q <= id_ex_load;
    end
  end

  always_ff @(posedge clk_i) begin
    if (id_ex_payload_load) id_ex_q <= id_ex_d;
  end

  // ---- EX -------------------------------------------------------------------------------

  word_t    ex_rs1;
  word_t    ex_rs2;
  logic     ex_redirect;
  ex_mem_t  ex_mem_d;

  ex_stage u_ex_stage (
    .valid_i    (id_ex_valid_q),
    .id_ex_i    (id_ex_q),
    .mem_fwd_i  (ex_mem_q.result),
    .wb_fwd_i   (mem_wb_q.result),
    .xu_rsp_data_i  (xu_rsp_data_i),
    .xu_rsp_flags_i (xu_rsp_flags_i),
    .csr_rdata_i    (csr_rdata_i),
    .rs1_o      (ex_rs1),
    .rs2_o      (ex_rs2),
    .redirect_o (ex_redirect),
    .target_o   (ex_target),
    .ex_mem_o   (ex_mem_d)
  );

  xu_issue u_xu_issue (
    .clk_i       (clk_i),
    .rst_i       (rst_i),
    .ex_load_i   (id_ex_load),
    .ex_valid_i  (id_ex_valid_q),
    .ex_unit_i   (id_ex_q.xu_unit),
    .ex_op_i     (id_ex_q.xu_op),
    .ex_rm_i     (id_ex_q.xu_rm),
    .ex_rs1_i    (ex_rs1),
    .ex_rs2_i    (ex_rs2),
    .flush_ex_i  (flush_ex),
    .wait_o      (ex_xu_wait),
    .unit_o      (xu_unit_o),
    .req_valid_o (xu_req_valid_o),
    .req_ready_i (xu_req_ready_i),
    .req_op_o    (xu_req_op_o),
    .req_rm_o    (xu_req_rm_o),
    .req_a_o     (xu_req_a_o),
    .req_b_o     (xu_req_b_o),
    .rsp_valid_i (xu_rsp_valid_i),
    .rsp_ready_o (xu_rsp_ready_o),
    .kill_o      (xu_kill_o)
  );

  assign csr_addr_o = id_ex_q.csr_addr;

  // EX/MEM: an instruction leaves EX unless it is squashed or held.
  logic ex_mem_load;

  assign ex_mem_load = id_ex_valid_q && !flush_ex && !hold_ex;

  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      ex_mem_valid_q <= 1'b0;
    end else begin
      ex_mem_valid_q <= ex_mem_load;
    end
  end

  always_ff @(posedge clk_i) begin
    if (ex_mem_load) ex_mem_q <= ex_mem_d;
  end

  // ---- MEM ------------------------------------------------------------------------------

  mem_wb_t mem_wb_d;
  logic    mem_trap;
  logic    mem_mret;
  word_t   mem_trap_pc;

  mem_stage u_mem_stage (
    .valid_i      (ex_mem_valid_q),
    .ex_mem_i     (ex_mem_q),
    .intr_i       (intr_mem),
    .dmem_req_o   (dmem_req_o),
    .dmem_we_o    (dmem_we_o),
    .dmem_be_o    (dmem_be_o),
    .dmem_addr_o  (dmem_addr_o),
    .dmem_wdata_o (dmem_wdata_o),
    .trap_o       (mem_trap),
    .trap_cause_o (trap_cause_o),
    .trap_pc_o    (mem_trap_pc),
    .trap_tval_o  (trap_tval_o),
    .commit_o     (commit_o),
    .csr_we_o     (csr_we_o),
    .csr_waddr_o  (csr_waddr_o),
    .csr_wdata_o  (csr_wdata_o),
    .fflags_o     (fflags_o),
    .mret_o       (mem_mret),
    .mem_wb_o     (mem_wb_d)
  );

  // Trap port. An interrupt's PC is the one of its victim: the instruction
  // in MEM, else the one in EX (MEM is then empty).
  assign trap_o      = mem_trap || intr;
  assign trap_intr_o = intr;
  assign trap_pc_o   = ex_mem_valid_q ? mem_trap_pc : id_ex_q.pc;
  assign mret_o      = mem_mret;

  // MEM/WB: an interrupt's victim in MEM is dropped.
  logic    mem_wb_load;

  assign mem_wb_load = ex_mem_valid_q && !intr_mem;

  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      mem_wb_valid_q <= 1'b0;
    end else begin
      mem_wb_valid_q <= mem_wb_load;
    end
  end

  always_ff @(posedge clk_i) begin
    if (mem_wb_load) mem_wb_q <= mem_wb_d;
  end

  // ---- WB -------------------------------------------------------------------------------

  wb_stage u_wb_stage (
    .valid_i      (mem_wb_valid_q),
    .mem_wb_i     (mem_wb_q),
    .dmem_rdata_i (dmem_rdata_i),
    .we_o         (wb_we),
    .waddr_o      (wb_waddr),
    .wdata_o      (wb_wdata)
  );

  // ---- Hazards --------------------------------------------------------------------------

  hazard_unit u_hazard_unit (
    .id_valid_i     (if_id_valid_q),
    .id_rs1_i       (id_rs1),
    .id_rs2_i       (id_rs2),
    .id_rs1_used_i  (id_rs1_used),
    .id_rs2_used_i  (id_rs2_used),
    .id_csr_i       (id_csr),
    .ex_valid_i     (id_ex_valid_q),
    .ex_mem_read_i  (id_ex_q.mem_read),
    .ex_rd_we_i     (id_ex_q.rd_we),
    .ex_rd_i        (id_ex_q.rd),
    .ex_redirect_i  (ex_redirect),
    .ex_xu_wait_i   (ex_xu_wait),
    .ex_csr_we_i    (id_ex_q.csr_write),
    .mem_valid_i    (ex_mem_valid_q),
    .mem_mem_read_i (ex_mem_q.mem_read),
    .mem_rd_we_i    (ex_mem_q.rd_we),
    .mem_rd_i       (ex_mem_q.rd),
    .mem_trap_i     (mem_trap),
    .mem_csr_we_i   (ex_mem_q.csr_we),
    .mem_mret_i     (mem_mret),
    .irq_i          (irq_i),
    .pc_sel_o       (pc_sel),
    .intr_o         (intr),
    .intr_mem_o     (intr_mem),
    .stall_front_o  (stall_front),
    .hold_ex_o      (hold_ex),
    .flush_front_o  (flush_front),
    .flush_ex_o     (flush_ex)
  );

  // ---- RVFI -----------------------------------------------------------------------------

`ifdef RISCV_FORMAL
  // An instruction that traps in ID reads no register; others report the
  // sources the decoder marks as used.
  reg_addr_t rvfi_id_rs1;
  reg_addr_t rvfi_id_rs2;

  assign rvfi_id_rs1 = (id_rs1_used && !id_ex_d.exc.valid) ? id_rs1 : '0;
  assign rvfi_id_rs2 = (id_rs2_used && !id_ex_d.exc.valid) ? id_rs2 : '0;

  // Source values in program order. An xu instruction leaves EX after its
  // issue cycle, when the forwarding sources have drained: its operands are
  // then on the request bus (from the operand-hold register).
  logic  ex_is_xu;
  word_t rvfi_ex_rs1;
  word_t rvfi_ex_rs2;

  assign ex_is_xu    = id_ex_q.xu_unit != XU_NONE;
  assign rvfi_ex_rs1 = ex_is_xu ? xu_req_a_o : ex_rs1;
  assign rvfi_ex_rs2 = ex_is_xu ? xu_req_b_o : ex_rs2;

  core_rvfi u_core_rvfi (
    .clk_i            (clk_i),
    .rst_i            (rst_i),
    .id_ex_load_i     (id_ex_load),
    .id_inst_i        (imem_rdata_i),
    .id_rs1_addr_i    (rvfi_id_rs1),
    .id_rs2_addr_i    (rvfi_id_rs2),
    .ex_mem_load_i    (ex_mem_load),
    .ex_rs1_rdata_i   (rvfi_ex_rs1),
    .ex_rs2_rdata_i   (rvfi_ex_rs2),
    .ex_redirect_i    (ex_redirect),
    .ex_target_i      (ex_target),
    .mem_wb_load_i    (mem_wb_load),
    .mem_pc_i         (ex_mem_q.pc),
    .mem_trap_i       (mem_trap),
    .trap_vector_i    (trap_vector_i),
    .mem_mret_i       (mem_mret),
    .mret_target_i    (mret_target_i),
    .intr_i           (intr),
    .dmem_req_i       (dmem_req_o),
    .dmem_we_i        (dmem_we_o),
    .dmem_be_i        (dmem_be_o),
    .dmem_addr_i      (dmem_addr_o),
    .dmem_wdata_i     (dmem_wdata_o),
    .wb_valid_i       (mem_wb_valid_q),
    .wb_rd_addr_i     (wb_we ? wb_waddr : '0),
    .wb_rd_wdata_i    (wb_wdata),
    .dmem_rdata_i     (dmem_rdata_i),
    .rvfi_valid_o     (rvfi_valid_o),
    .rvfi_order_o     (rvfi_order_o),
    .rvfi_insn_o      (rvfi_insn_o),
    .rvfi_trap_o      (rvfi_trap_o),
    .rvfi_halt_o      (rvfi_halt_o),
    .rvfi_intr_o      (rvfi_intr_o),
    .rvfi_mode_o      (rvfi_mode_o),
    .rvfi_ixl_o       (rvfi_ixl_o),
    .rvfi_rs1_addr_o  (rvfi_rs1_addr_o),
    .rvfi_rs2_addr_o  (rvfi_rs2_addr_o),
    .rvfi_rs1_rdata_o (rvfi_rs1_rdata_o),
    .rvfi_rs2_rdata_o (rvfi_rs2_rdata_o),
    .rvfi_rd_addr_o   (rvfi_rd_addr_o),
    .rvfi_rd_wdata_o  (rvfi_rd_wdata_o),
    .rvfi_pc_rdata_o  (rvfi_pc_rdata_o),
    .rvfi_pc_wdata_o  (rvfi_pc_wdata_o),
    .rvfi_mem_addr_o  (rvfi_mem_addr_o),
    .rvfi_mem_rmask_o (rvfi_mem_rmask_o),
    .rvfi_mem_wmask_o (rvfi_mem_wmask_o),
    .rvfi_mem_rdata_o (rvfi_mem_rdata_o),
    .rvfi_mem_wdata_o (rvfi_mem_wdata_o)
  );
`endif

endmodule

`default_nettype wire
