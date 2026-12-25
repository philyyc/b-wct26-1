// Integer ALU of the RV32I core (tasks P2.1, P2.3). Combinational.
//
// Computes the ten RV32I register/immediate operations. Shifts use b_i[4:0]
// as the shift amount and ignore b_i[31:5], as the ISA requires. The ALU also
// forms load/store addresses (rs1 + imm), LUI (0 + imm), AUIPC (pc + imm) and
// the JAL/JALR link value (pc + 4): the decoder selects the operands
// (core_pkg::op_a_sel_e, op_b_sel_e). With ext_sel_i high the result is
// ext_i instead, whatever op_i is: ex_stage passes the response of an
// execution unit (xu port) through here.
//
// Timing (architecture spec §9, rule T1): one 32-bit adder, shared by ADD,
// SUB, SLT and SLTU, is the only carry chain. Its sum reaches result_o
// through a single 2:1 mux, and the comparison bit only reaches bit 0; the
// other results (logic, shifts, ext_i) are merged into one early mux in
// parallel with the adder. The P2.3 timing check showed that a mux placed
// after the ALU result costs about 10 MHz on the EX path.

`default_nettype none

module alu
  import core_pkg::*;
(
  input  alu_op_e op_i,
  input  word_t   a_i,
  input  word_t   b_i,
  input  logic    ext_sel_i,
  input  word_t   ext_i,
  output word_t   result_o
);

  logic [4:0]  shamt;
  logic        is_sub;    // SUB, SLT, SLTU: a + ~b + 1
  logic        is_cmp;
  logic        use_sum;
  logic [32:0] sum;
  logic        lt;
  word_t       early;

  assign shamt   = b_i[4:0];
  assign is_cmp  = (op_i == ALU_SLT) || (op_i == ALU_SLTU);
  assign is_sub  = (op_i == ALU_SUB) || is_cmp;
  assign use_sum = !ext_sel_i && ((op_i == ALU_ADD) || (op_i == ALU_SUB));

  assign sum = {1'b0, a_i} + {1'b0, is_sub ? ~b_i : b_i} + 33'(is_sub);

  // a < b from the subtraction: unsigned when it borrows (no carry out);
  // signed from the sign bits when they differ, else from the difference.
  assign lt = (op_i == ALU_SLTU)      ? !sum[32]
            : (a_i[31] != b_i[31])    ? a_i[31]
            :                           sum[31];

  always_comb begin
    if (ext_sel_i) begin
      early = ext_i;
    end else begin
      unique case (op_i)
        ALU_SLL:  early = a_i << shamt;
        ALU_XOR:  early = a_i ^ b_i;
        ALU_SRL:  early = a_i >> shamt;
        ALU_SRA:  early = word_t'($signed(a_i) >>> shamt);
        ALU_OR:   early = a_i | b_i;
        ALU_AND:  early = a_i & b_i;
        default:  early = '0;    // ADD, SUB (from sum), SLT, SLTU (bit 0 from lt)
      endcase
    end
  end

  always_comb begin
    result_o = use_sum ? sum[31:0] : early;
    if (!ext_sel_i && is_cmp) result_o[0] = lt;
  end

endmodule

`default_nettype wire
