// Execute stage (tasks P2.2-P2.4). Combinational.
//
// Selects the operands through the forwarding muxes, runs the ALU and the
// branch unit, and builds the EX/MEM payload (architecture spec §5.1). The
// mux selects were chosen in ID (forward_unit) and arrive registered with the
// instruction, so no comparator sits in front of the ALU (timing rule T6):
//   - result = ALU output: the rd value, a load/store address, or the link
//     value pc + 4 of JAL/JALR; for an instruction on the xu port, the
//     unit's response (xu_issue holds EX until it arrives, and ex_mem_o is
//     taken only in the response cycle), so it forwards like an ALU result.
//     The response enters through the ALU's ext input, which merges it
//     ahead of the adder's output mux rather than after it (alu.sv, timing).
//     For a CSR instruction (P2.4) the result is the CSR's old value, read
//     from csr_unit, through the same input;
//   - store_data = rs2 after forwarding (lane placement is done in MEM); for a
//     CSR instruction, its operand (rs1 after forwarding, or uimm). MEM forms
//     the new value from it and the old value (the result) at the commit
//     point, which keeps that logic off the forwarding path into EX/MEM.
//
// Control transfer: a taken branch or jump without an exception asserts
// redirect_o with target_o, and hazard_unit flushes IF and ID. A taken
// transfer to a target that is not 4-byte aligned raises
// instruction-address-misaligned (mtval = target) instead, and does not
// redirect or write rd. An instruction that already carries an exception
// from ID passes it on unchanged (its branch/jump flags are already clear).
//
// rs1_o and rs2_o are the operand values after forwarding. They feed the xu
// operand bus (xu_issue) and, through it, the RVFI tracker.

`default_nettype none

module ex_stage
  import core_pkg::*;
(
  input  logic      valid_i,
  input  id_ex_t    id_ex_i,

  // Forwarded values
  input  word_t     mem_fwd_i,          // EX result of the instruction in MEM
  input  word_t     wb_fwd_i,           // ALU result of the instruction in WB (never load data)

  // Response of the xu unit (valid in the cycle the instruction leaves EX)
  input  word_t     xu_rsp_data_i,
  input  logic [4:0] xu_rsp_flags_i,

  // Value of the CSR named by id_ex_i.csr_addr (csr_unit)
  input  word_t     csr_rdata_i,

  output word_t     rs1_o,
  output word_t     rs2_o,

  // Control transfer
  output logic      redirect_o,
  output word_t     target_o,

  output ex_mem_t   ex_mem_o
);

  // ---- Forwarding muxes ---------------------------------------------------------------

  function automatic word_t forward(fwd_sel_e sel, word_t id_val);
    unique case (sel)
      FWD_MEM: return mem_fwd_i;
      FWD_WB:  return wb_fwd_i;
      default: return id_val;
    endcase
  endfunction

  assign rs1_o = forward(id_ex_i.fwd_rs1, id_ex_i.rs1_val);
  assign rs2_o = forward(id_ex_i.fwd_rs2, id_ex_i.rs2_val);

  // ---- ALU ------------------------------------------------------------------------

  word_t op_a;
  word_t op_b;
  word_t alu_result;
  logic  is_xu;
  logic  ext_sel;
  word_t ext;

  assign is_xu   = id_ex_i.xu_unit != XU_NONE;
  assign ext_sel = is_xu || id_ex_i.csr;
  assign ext     = id_ex_i.csr ? csr_rdata_i : xu_rsp_data_i;

  always_comb begin
    unique case (id_ex_i.op_a_sel)
      OPA_PC:   op_a = id_ex_i.pc;
      OPA_ZERO: op_a = '0;
      default:  op_a = rs1_o;
    endcase
    unique case (id_ex_i.op_b_sel)
      OPB_IMM:  op_b = id_ex_i.imm;
      OPB_FOUR: op_b = 32'd4;
      default:  op_b = rs2_o;
    endcase
  end

  alu u_alu (
    .op_i      (id_ex_i.alu_op),
    .a_i       (op_a),
    .b_i       (op_b),
    .ext_sel_i (ext_sel),
    .ext_i     (ext),
    .result_o  (alu_result)
  );

  // ---- Branch unit ----------------------------------------------------------------

  logic taken;
  logic misaligned;

  branch_unit u_branch_unit (
    .pc_i         (id_ex_i.pc),
    .rs1_i        (rs1_o),
    .rs2_i        (rs2_o),
    .imm_i        (id_ex_i.imm),
    .branch_i     (id_ex_i.branch),
    .jal_i        (id_ex_i.jal),
    .jalr_i       (id_ex_i.jalr),
    .cmp_op_i     (id_ex_i.cmp_op),
    .taken_o      (taken),
    .target_o     (target_o),
    .misaligned_o (misaligned)
  );

  assign redirect_o = valid_i && taken && !misaligned;

  // ---- CSR operand -----------------------------------------------------------------

  word_t csr_src;

  assign csr_src = id_ex_i.csr_use_imm ? id_ex_i.imm : rs1_o;

  // ---- EX/MEM payload ---------------------------------------------------------------

  exc_t exc;

  always_comb begin
    exc = id_ex_i.exc;
    if (misaligned) exc = '{valid: 1'b1, cause: EXC_INSN_MISALIGNED, tval: target_o};
  end

  always_comb begin
    ex_mem_o              = ex_mem_t'('0);
    ex_mem_o.pc           = id_ex_i.pc;
    ex_mem_o.result       = alu_result;
    ex_mem_o.store_data   = id_ex_i.csr ? csr_src : rs2_o;
    ex_mem_o.rd           = id_ex_i.rd;
    ex_mem_o.rd_we        = id_ex_i.rd_we && !misaligned;
    ex_mem_o.mem_read     = id_ex_i.mem_read;
    ex_mem_o.mem_write    = id_ex_i.mem_write;
    ex_mem_o.mem_size     = id_ex_i.mem_size;
    ex_mem_o.mem_unsigned = id_ex_i.mem_unsigned;
    ex_mem_o.csr_we       = id_ex_i.csr_write;
    ex_mem_o.mret         = id_ex_i.mret;
    ex_mem_o.csr_op       = id_ex_i.csr_op;
    ex_mem_o.csr_addr     = id_ex_i.csr_addr;
    ex_mem_o.fflags       = is_xu ? xu_rsp_flags_i : 5'b00000;
    ex_mem_o.exc          = exc;
  end

  // The xu operation and rounding mode go to the unit from ID/EX (xu_issue).
  logic unused_xu;
  assign unused_xu = ^{id_ex_i.xu_op, id_ex_i.xu_rm};

endmodule

`default_nettype wire
