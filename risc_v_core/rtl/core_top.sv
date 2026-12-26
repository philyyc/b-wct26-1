// Top level of the RV32IM + Zicsr + Xtrig core (tasks P2.3-P2.6; architecture spec §5).
//
// Composes the 5-stage pipeline with the units around it:
//   core_pipeline  the pipeline (fetch, decode, forwarding, hazards, EX hold,
//                  commit point, RVFI)
//   xu_router      routes the pipeline's xu port to the unit of the
//                  instruction in EX: the multiplier, the divider, or the
//                  coprocessor port (Xtrig, P2.6), exported here
//                  (doc/coprocessor_interface.md §2.1)
//   mul_unit       MUL, MULH, MULHSU, MULHU: latency 3
//   div_unit       DIV, DIVU, REM, REMU: latency 35
//   csr_unit       the CSR file (P2.4): machine-mode CSRs, counters, fcsr;
//                  and the trap unit (P2.5): trap entry, MRET, interrupts
//
// Phase 3 adds the FPU.
//
// Coprocessor port (P2.6): the xtrig_* signals are the xu port for Xtrig
// instructions, named from the core's side (xtrig_req_valid_o drives the
// coprocessor's req_valid_i, and so on). The core decodes custom-0, checks
// ISA rules I1-I5 against XTRIG_OP_MASK and resolves DYN from frm, so the
// coprocessor only sees legal operations (op = funct7[2:0], rm resolved).
// The Xtrig instruction holds EX until the response handshake, its result
// is written to rd and forwards to dependent instructions like any EX
// result (the interlock), and its exception flags accrue into fflags when it
// commits. kill is shared with the other units (a kill while idle has no
// effect, rule X11).
//
// Interrupts (P2.5): timer_irq_i and ext_irq_i are level-sensitive and
// synchronous to clk_i (machine timer and external interrupt lines, mip.MTIP
// and mip.MEIP). A source holds its line high until software clears the
// cause at the source.
//
// Timing (core_pipeline.sv): one instruction per cycle without hazards. An M
// instruction holds EX for its unit's latency, so it costs 3 (multiply) or 35
// (divide) bubbles, and its result forwards to the next instruction like an
// ALU result.
//
// Parameters:
//   RESET_PC       first fetch address after reset (4-byte aligned)
//   MTVEC_RESET    mtvec after reset: the trap vector until software sets it
//   XTRIG_OP_MASK  bit n set: Xtrig operation funct7 = 000_0nnn is implemented
//                  (xtrig_pkg::op_mask; 0 for a core without the coprocessor,
//                  which then decodes every Xtrig word as illegal). misa.X
//                  is set when it is not 0

`default_nettype none

module core_top
  import core_pkg::*;
#(
  parameter word_t      RESET_PC      = 32'h0000_0000,
  parameter word_t      MTVEC_RESET   = 32'h0000_0000,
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

  // Interrupt lines
  input  logic        timer_irq_i,
  input  logic        ext_irq_i,

  // Coprocessor port (Xtrig), core side
  output logic        xtrig_req_valid_o,
  input  logic        xtrig_req_ready_i,
  output logic [2:0]  xtrig_req_op_o,
  output rm_t         xtrig_req_rm_o,
  output word_t       xtrig_req_a_o,
  output word_t       xtrig_req_b_o,
  input  logic        xtrig_rsp_valid_i,
  output logic        xtrig_rsp_ready_o,
  input  word_t       xtrig_rsp_data_i,
  input  logic [4:0]  xtrig_rsp_flags_i,
  output logic        xtrig_kill_o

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

  // ---- xu port ------------------------------------------------------------------------

  xu_unit_e   xu_unit;
  logic       xu_req_valid;
  logic       xu_req_ready;
  xu_op_t     xu_req_op;
  rm_t        xu_req_rm;
  word_t      xu_req_a;
  word_t      xu_req_b;
  logic       xu_rsp_valid;
  logic       xu_rsp_ready;
  word_t      xu_rsp_data;
  logic [4:0] xu_rsp_flags;
  logic       xu_kill;

  logic       mul_req_valid;
  logic       mul_req_ready;
  logic       mul_rsp_valid;
  logic       mul_rsp_ready;
  word_t      mul_rsp_data;
  logic [4:0] mul_rsp_flags;

  logic       div_req_valid;
  logic       div_req_ready;
  logic       div_rsp_valid;
  logic       div_rsp_ready;
  word_t      div_rsp_data;
  logic [4:0] div_rsp_flags;

  // ---- CSR port ----------------------------------------------------------------------

  csr_addr_t  csr_addr;
  word_t      csr_rdata;
  logic       commit;
  logic       csr_we;
  csr_addr_t  csr_waddr;
  word_t      csr_wdata;
  logic [4:0] commit_fflags;
  rm_t        frm;

  // ---- Trap port --------------------------------------------------------------------

  logic       trap;
  logic       trap_intr;
  exc_cause_e trap_cause;
  word_t      trap_pc;
  word_t      trap_tval;
  word_t      trap_vector;
  logic       mret;
  word_t      mret_target;
  logic       irq;

  // ---- Pipeline -----------------------------------------------------------------------

  core_pipeline #(
    .RESET_PC      (RESET_PC),
    .XTRIG_OP_MASK (XTRIG_OP_MASK)
  ) u_core_pipeline (
    .clk_i            (clk_i),
    .rst_i            (rst_i),
    .imem_req_o       (imem_req_o),
    .imem_addr_o      (imem_addr_o),
    .imem_rdata_i     (imem_rdata_i),
    .dmem_req_o       (dmem_req_o),
    .dmem_we_o        (dmem_we_o),
    .dmem_be_o        (dmem_be_o),
    .dmem_addr_o      (dmem_addr_o),
    .dmem_wdata_o     (dmem_wdata_o),
    .dmem_rdata_i     (dmem_rdata_i),
    .trap_o           (trap),
    .trap_intr_o      (trap_intr),
    .trap_cause_o     (trap_cause),
    .trap_pc_o        (trap_pc),
    .trap_tval_o      (trap_tval),
    .trap_vector_i    (trap_vector),
    .mret_o           (mret),
    .mret_target_i    (mret_target),
    .irq_i            (irq),
    .csr_addr_o       (csr_addr),
    .csr_rdata_i      (csr_rdata),
    .commit_o         (commit),
    .csr_we_o         (csr_we),
    .csr_waddr_o      (csr_waddr),
    .csr_wdata_o      (csr_wdata),
    .fflags_o         (commit_fflags),
    .frm_i            (frm),
    .xu_unit_o        (xu_unit),
    .xu_req_valid_o   (xu_req_valid),
    .xu_req_ready_i   (xu_req_ready),
    .xu_req_op_o      (xu_req_op),
    .xu_req_rm_o      (xu_req_rm),
    .xu_req_a_o       (xu_req_a),
    .xu_req_b_o       (xu_req_b),
    .xu_rsp_valid_i   (xu_rsp_valid),
    .xu_rsp_ready_o   (xu_rsp_ready),
    .xu_rsp_data_i    (xu_rsp_data),
    .xu_rsp_flags_i   (xu_rsp_flags),
    .xu_kill_o        (xu_kill)
`ifdef RISCV_FORMAL
    ,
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
`endif
  );

  // ---- CSR file and trap unit --------------------------------------------------------

  csr_unit #(
    .MTVEC_RESET (MTVEC_RESET),
    .MISA_X      (XTRIG_OP_MASK != 8'h00)
  ) u_csr_unit (
    .clk_i         (clk_i),
    .rst_i         (rst_i),
    .rd_addr_i     (csr_addr),
    .rd_data_o     (csr_rdata),
    .we_i          (csr_we),
    .waddr_i       (csr_waddr),
    .wdata_i       (csr_wdata),
    .retire_i      (commit),
    .fflags_i      (commit_fflags),
    .trap_i        (trap),
    .trap_intr_i   (trap_intr),
    .trap_cause_i  (trap_cause),
    .trap_pc_i     (trap_pc),
    .trap_tval_i   (trap_tval),
    .mret_i        (mret),
    .trap_vector_o (trap_vector),
    .mret_target_o (mret_target),
    .timer_irq_i   (timer_irq_i),
    .ext_irq_i     (ext_irq_i),
    .irq_o         (irq),
    .frm_o         (frm)
  );

  // ---- Units --------------------------------------------------------------------------

  xu_router u_xu_router (
    .unit_i          (xu_unit),
    .req_valid_i     (xu_req_valid),
    .req_ready_o     (xu_req_ready),
    .rsp_valid_o     (xu_rsp_valid),
    .rsp_ready_i     (xu_rsp_ready),
    .rsp_data_o      (xu_rsp_data),
    .rsp_flags_o     (xu_rsp_flags),
    .mul_req_valid_o (mul_req_valid),
    .mul_req_ready_i (mul_req_ready),
    .mul_rsp_valid_i (mul_rsp_valid),
    .mul_rsp_ready_o (mul_rsp_ready),
    .mul_rsp_data_i  (mul_rsp_data),
    .mul_rsp_flags_i (mul_rsp_flags),
    .div_req_valid_o (div_req_valid),
    .div_req_ready_i (div_req_ready),
    .div_rsp_valid_i (div_rsp_valid),
    .div_rsp_ready_o (div_rsp_ready),
    .div_rsp_data_i  (div_rsp_data),
    .div_rsp_flags_i (div_rsp_flags),
    .xtrig_req_valid_o (xtrig_req_valid_o),
    .xtrig_req_ready_i (xtrig_req_ready_i),
    .xtrig_rsp_valid_i (xtrig_rsp_valid_i),
    .xtrig_rsp_ready_o (xtrig_rsp_ready_o),
    .xtrig_rsp_data_i  (xtrig_rsp_data_i),
    .xtrig_rsp_flags_i (xtrig_rsp_flags_i)
  );

  // The request bus is shared by every unit (only the selected one sees
  // req_valid); Xtrig takes the low 3 bits of the op (funct7[2:0]).
  assign xtrig_req_op_o = xu_req_op[2:0];
  assign xtrig_req_rm_o = xu_req_rm;
  assign xtrig_req_a_o  = xu_req_a;
  assign xtrig_req_b_o  = xu_req_b;
  assign xtrig_kill_o   = xu_kill;

  mul_unit u_mul_unit (
    .clk_i       (clk_i),
    .rst_i       (rst_i),
    .req_valid_i (mul_req_valid),
    .req_ready_o (mul_req_ready),
    .req_op_i    (xu_req_op),
    .req_a_i     (xu_req_a),
    .req_b_i     (xu_req_b),
    .rsp_valid_o (mul_rsp_valid),
    .rsp_ready_i (mul_rsp_ready),
    .rsp_data_o  (mul_rsp_data),
    .rsp_flags_o (mul_rsp_flags),
    .kill_i      (xu_kill)
  );

  div_unit u_div_unit (
    .clk_i       (clk_i),
    .rst_i       (rst_i),
    .req_valid_i (div_req_valid),
    .req_ready_o (div_req_ready),
    .req_op_i    (xu_req_op),
    .req_a_i     (xu_req_a),
    .req_b_i     (xu_req_b),
    .rsp_valid_o (div_rsp_valid),
    .rsp_ready_i (div_rsp_ready),
    .rsp_data_o  (div_rsp_data),
    .rsp_flags_o (div_rsp_flags),
    .kill_i      (xu_kill)
  );

  // xu_op[4:3] is for the FPU (Phase 3); Xtrig and the integer units use [2:0].
  logic unused_xu;
  assign unused_xu = ^xu_req_op[XU_OP_W-1:3];

endmodule

`default_nettype wire
