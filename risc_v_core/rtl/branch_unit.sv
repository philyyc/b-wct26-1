// Branch and jump resolution for the RV32I core (task P2.1). Combinational.
//
// In EX (architecture spec §5.1) it decides whether a control transfer is
// taken and computes its target:
//   branch  taken when cmp_op_i holds for (rs1_i, rs2_i); target = pc_i + imm_i
//   JAL     always taken;                                 target = pc_i + imm_i
//   JALR    always taken;                                 target = (rs1_i + imm_i) & ~1
// At most one of branch_i, jal_i, jalr_i is set (the decoder guarantees it).
//
// misaligned_o flags an instruction-address-misaligned exception: a taken
// transfer whose target is not 4-byte aligned (there is no C extension, plan
// A5). The pipeline raises the trap instead of redirecting; taken_o and
// target_o are still driven, and the pipeline gives the trap priority.
// pc_i is assumed 4-byte aligned. A branch that is not taken never traps.
//
// Timing: the 32-bit compare and the 32-bit target add run in parallel.

`default_nettype none

module branch_unit
  import core_pkg::*;
(
  input  word_t   pc_i,
  input  word_t   rs1_i,
  input  word_t   rs2_i,
  input  word_t   imm_i,
  input  logic    branch_i,
  input  logic    jal_i,
  input  logic    jalr_i,
  input  cmp_op_e cmp_op_i,

  output logic    taken_o,
  output word_t   target_o,
  output logic    misaligned_o
);

  // ---- Compare ------------------------------------------------------------------
  // cmp_op = funct3: [2] less-than vs equal, [1] unsigned, [0] invert.

  logic  equal;
  logic  less;
  logic  cond;
  logic  [2:0] cmp_bits;

  assign cmp_bits = cmp_op_i;
  assign equal    = (rs1_i == rs2_i);
  assign less     = cmp_bits[1] ? (rs1_i < rs2_i) : ($signed(rs1_i) < $signed(rs2_i));
  assign cond     = (cmp_bits[2] ? less : equal) ^ cmp_bits[0];

  // ---- Target -------------------------------------------------------------------

  word_t sum;

  assign sum      = (jalr_i ? rs1_i : pc_i) + imm_i;
  assign target_o = {sum[XLEN-1:1], sum[0] & !jalr_i};

  assign taken_o      = jal_i || jalr_i || (branch_i && cond);
  assign misaligned_o = taken_o && (target_o[1:0] != 2'b00);

endmodule

`default_nettype wire
