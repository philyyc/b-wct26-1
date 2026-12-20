// Integer ALU of the RV32I core (task P2.1). Combinational.
//
// Computes the ten RV32I register/immediate operations. Shifts use b_i[4:0]
// as the shift amount and ignore b_i[31:5], as the ISA requires. The ALU also
// forms load/store addresses (rs1 + imm), LUI (0 + imm), AUIPC (pc + imm) and
// the JAL/JALR link value (pc + 4): the decoder selects the operands
// (core_pkg::op_a_sel_e, op_b_sel_e).
//
// Timing (architecture spec §9, rule T1): one 32-bit add, compare or shift,
// followed by the result mux.

`default_nettype none

module alu
  import core_pkg::*;
(
  input  alu_op_e op_i,
  input  word_t   a_i,
  input  word_t   b_i,
  output word_t   result_o
);

  logic [4:0] shamt;

  assign shamt = b_i[4:0];

  always_comb begin
    unique case (op_i)
      ALU_ADD:  result_o = a_i + b_i;
      ALU_SUB:  result_o = a_i - b_i;
      ALU_SLL:  result_o = a_i << shamt;
      ALU_SLT:  result_o = word_t'($signed(a_i) < $signed(b_i));
      ALU_SLTU: result_o = word_t'(a_i < b_i);
      ALU_XOR:  result_o = a_i ^ b_i;
      ALU_SRL:  result_o = a_i >> shamt;
      ALU_SRA:  result_o = word_t'($signed(a_i) >>> shamt);
      ALU_OR:   result_o = a_i | b_i;
      ALU_AND:  result_o = a_i & b_i;
      default:  result_o = '0;
    endcase
  end

endmodule

`default_nettype wire
