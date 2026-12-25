// Instruction decode stage (tasks P2.2, P2.3). Combinational.
//
// Decodes the instruction returned by the instruction memory, marks the
// exceptions found in ID, chooses the forwarding source of each operand
// (forward_unit), and builds the ID/EX payload together with the register
// values read from the register file (instantiated in core_pipeline,
// addressed by rs1_o/rs2_o).
//
// Exceptions raised here (taken later, at the commit point):
//   illegal instruction  decoder `illegal`, or an instruction class whose unit
//                        is not in the pipeline yet (below); mtval = the word
//   ECALL                environment call from M-mode; mtval = 0
//   EBREAK               breakpoint; mtval = the PC
// An instruction with an exception has every effect cleared (core_pkg).
//
// Instruction classes added by later tasks decode as illegal for now, so the
// pipeline has a defined behaviour for every word (removed task by task):
//   CSR instructions  P2.4      MRET  P2.5      Xtrig (custom-0)  P2.6
// M instructions (P2.3) go to the multiplier or divider on the xu port.
// WFI is a no-op, which the privileged spec allows; P2.5 keeps it so unless
// interrupts need otherwise. FENCE is a no-op (AD9).
//
// frm: the decoder resolves DYN for Xtrig from fcsr.frm. fcsr arrives with
// the CSR unit (P2.4) and Xtrig with P2.6; until then frm is tied to RNE.

`default_nettype none

module id_stage
  import core_pkg::*;
(
  input  word_t     pc_i,
  input  word_t     inst_i,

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

  // ID/EX payload
  output id_ex_t    id_ex_o
);

  decoded_t dec;

  decoder u_decoder (
    .inst_i (inst_i),
    .frm_i  (RM_RNE),
    .dec_o  (dec)
  );

  // ---- Exceptions -----------------------------------------------------------------

  logic not_yet_supported;
  exc_t exc;

  // M (XU_MUL, XU_DIV) is supported from P2.3; XU_FPU is never decoded before
  // Phase 3, and Xtrig follows with the coprocessor port (P2.6).
  assign not_yet_supported = dec.csr || dec.mret ||
                             (dec.xu_unit == XU_FPU) || (dec.xu_unit == XU_XTRIG);

  always_comb begin
    exc = '{valid: 1'b0, cause: EXC_ILLEGAL_INSN, tval: '0};
    if (dec.illegal || not_yet_supported) begin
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
    id_ex_o.exc          = exc;
  end

  assign rs1_o      = dec.rs1;
  assign rs2_o      = dec.rs2;
  assign rs1_used_o = dec.rs1_used;
  assign rs2_used_o = dec.rs2_used;

  // Decoder outputs used from later tasks (CSR P2.4) and the no-op flags;
  // result_sel is implied by xu_unit and mem_read. Collected here so lint
  // reports any other unused signal.
  logic unused_dec;
  assign unused_dec = ^{dec.result_sel, dec.csr_read, dec.csr_write, dec.csr_op,
                        dec.csr_use_imm, dec.csr_addr, dec.fence, dec.wfi};

endmodule

`default_nettype wire
