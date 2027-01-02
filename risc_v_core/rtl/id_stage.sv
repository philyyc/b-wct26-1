// Instruction decode stage (tasks P2.2-P2.6). Combinational.
//
// Decodes the instruction returned by the instruction memory, marks the
// exceptions found in ID, chooses the forwarding source of each operand
// (forward_unit), and builds the ID/EX payload together with the register
// values read from the register file (instantiated in core_pipeline,
// addressed by rs1_o/rs2_o).
//
// Exceptions raised here (taken later, at the commit point):
//   illegal instruction  decoder `illegal`; an access to a CSR that does not
//                        exist, or a write to a read-only CSR (P2.4); or an
//                        instruction class whose unit is not in the pipeline
//                        yet (below); mtval = the word
//   ECALL                environment call from M-mode; mtval = 0
//   EBREAK               breakpoint; mtval = the PC
// An instruction with an exception has every effect cleared (core_pkg).
//
// Zfinx (P3.6) is the one instruction class still to come: the decoder marks
// its words illegal, and an FPU unit in the payload is treated as illegal
// here too, so the pipeline has a defined behaviour for every word. MRET
// (P2.5) is marked in the payload and takes effect at the commit point.
// Xtrig (P2.6) goes to the coprocessor on the xu port; the decoder checks ISA
// rules I1-I5 against XTRIG_OP_MASK and resolves DYN from frm_i, so an Xtrig
// instruction that reaches EX is legal with a resolved rounding mode
// (interface rule C4).
// M instructions (P2.3) go to the multiplier or divider on the xu port. CSR
// instructions (P2.4) read and write the CSR file (csr_unit) from EX and MEM;
// their legality is checked here from the address (core_pkg::csr_access_legal),
// so every illegal-instruction trap is raised in ID.
// WFI is a no-op, which the privileged spec allows (an interrupt is still
// taken on the next instruction). FENCE is a no-op (AD9).
//
// frm_i: fcsr.frm, from which the decoder resolves DYN for Xtrig. It is
// current for the instruction in ID, because an instruction after a CSR write
// waits in ID until the write has committed (hazard_unit).

`default_nettype none

module id_stage
  import core_pkg::*;
#(
  parameter logic [7:0] XTRIG_OP_MASK = XTRIG_OP_MASK_ALL   // implemented Xtrig ops (rule I2)
) (
  input  word_t     pc_i,
  input  word_t     inst_i,
  input  rm_t       frm_i,            // fcsr.frm

  // Register-file read ports (combinational, write-first)
  output reg_addr_t rs1_o,
  output reg_addr_t rs2_o,
  input  word_t     rs1_val_i,
  input  word_t     rs2_val_i,

  // Destinations of the instructions in EX and MEM, for forwarding
  input  logic      ex_we_i,          // valid and writes rd
  input  reg_addr_t ex_rd_i,
  input  logic      mem_we_i,
  input  reg_addr_t mem_rd_i,

  // To hazard_unit
  output logic      rs1_used_o,
  output logic      rs2_used_o,
  output logic      csr_o,            // a CSR instruction (serialises)

  // ID/EX payload
  output id_ex_t    id_ex_o
);

  decoded_t dec;

  decoder #(
    .XTRIG_OP_MASK (XTRIG_OP_MASK)
  ) u_decoder (
    .inst_i (inst_i),
    .frm_i  (frm_i),
    .dec_o  (dec)
  );

  // ---- Exceptions -----------------------------------------------------------------

  logic not_yet_supported;
  logic csr_illegal;
  exc_t exc;

  // M (XU_MUL, XU_DIV) is supported from P2.3, CSR instructions from P2.4 and
  // Xtrig (XU_XTRIG) from P2.6; XU_FPU is never decoded before Phase 3.
  assign not_yet_supported = (dec.xu_unit == XU_FPU);
  assign csr_illegal       = dec.csr && !csr_access_legal(dec.csr_addr, dec.csr_write);

  always_comb begin
    exc = '{valid: 1'b0, cause: EXC_ILLEGAL_INSN, tval: '0};
    if (dec.illegal || not_yet_supported || csr_illegal) begin
      exc = '{valid: 1'b1, cause: EXC_ILLEGAL_INSN, tval: inst_i};
    end else if (dec.ecall) begin
      exc = '{valid: 1'b1, cause: EXC_ECALL_M, tval: '0};
    end else if (dec.ebreak) begin
      exc = '{valid: 1'b1, cause: EXC_BREAKPOINT, tval: pc_i};
    end
  end

  // ---- Forwarding -------------------------------------------------------------------

  fwd_sel_e fwd_rs1;
  fwd_sel_e fwd_rs2;

  forward_unit u_forward_unit (
    .id_rs1_i  (dec.rs1),
    .id_rs2_i  (dec.rs2),
    .ex_we_i   (ex_we_i),
    .ex_rd_i   (ex_rd_i),
    .mem_we_i  (mem_we_i),
    .mem_rd_i  (mem_rd_i),
    .fwd_rs1_o (fwd_rs1),
    .fwd_rs2_o (fwd_rs2)
  );

  // ---- ID/EX payload ----------------------------------------------------------------

  always_comb begin
    id_ex_o              = id_ex_t'('0);
    id_ex_o.pc           = pc_i;
    id_ex_o.fwd_rs1      = fwd_rs1;
    id_ex_o.fwd_rs2      = fwd_rs2;
    id_ex_o.rs1_val      = rs1_val_i;
    id_ex_o.rs2_val      = rs2_val_i;
    id_ex_o.rd           = dec.rd;
    id_ex_o.rd_we        = dec.rd_we && !exc.valid;
    id_ex_o.imm          = dec.imm;
    id_ex_o.op_a_sel     = dec.op_a_sel;
    id_ex_o.op_b_sel     = dec.op_b_sel;
    id_ex_o.alu_op       = dec.alu_op;
    id_ex_o.branch       = dec.branch && !exc.valid;
    id_ex_o.jal          = dec.jal && !exc.valid;
    id_ex_o.jalr         = dec.jalr && !exc.valid;
    id_ex_o.cmp_op       = dec.cmp_op;
    id_ex_o.mem_read     = dec.mem_read && !exc.valid;
    id_ex_o.mem_write    = dec.mem_write && !exc.valid;
    id_ex_o.mem_size     = dec.mem_size;
    id_ex_o.mem_unsigned = dec.mem_unsigned;
    id_ex_o.xu_unit      = exc.valid ? XU_NONE : dec.xu_unit;
    id_ex_o.xu_op        = dec.xu_op;
    id_ex_o.xu_rm        = dec.xu_rm;
    id_ex_o.csr          = dec.csr && !exc.valid;
    id_ex_o.csr_write    = dec.csr_write && !exc.valid;
    id_ex_o.mret         = dec.mret && !exc.valid;
    id_ex_o.csr_op       = dec.csr_op;
    id_ex_o.csr_use_imm  = dec.csr_use_imm;
    id_ex_o.csr_addr     = dec.csr_addr;
    id_ex_o.exc          = exc;
  end

  assign rs1_o      = dec.rs1;
  assign rs2_o      = dec.rs2;
  assign rs1_used_o = dec.rs1_used;
  assign rs2_used_o = dec.rs2_used;
  assign csr_o      = dec.csr;

  // result_sel is implied by xu_unit, csr and mem_read. csr_read has no use:
  // no CSR has a side effect when read, so every CSR instruction reads.
  // FENCE and WFI are no-ops. Collected here so lint reports any other unused
  // signal.
  logic unused_dec;
  assign unused_dec = ^{dec.result_sel, dec.csr_read, dec.fence, dec.wfi};

endmodule

`default_nettype wire
