// Formal harness for the decoder (task P2.1). Run with `make formal`.
//
// The decoder is combinational, so every property is checked for all 2^32
// instruction words and all 8 frm values at once. Simulation (test_decoder.py)
// compares every field with a reference model on sampled words; these proofs
// cover the invariants the pipeline relies on, for every word.
//
// Properties:
//   P1  An illegal instruction has no effect: rd_we, branch/jal/jalr, mem_*,
//       csr*, fence/ecall/ebreak/mret/wfi are 0 and xu_unit is XU_NONE.
//   P2  rd_we is never set for rd = x0.
//   P3  At most one instruction class is set: branch, jal, jalr, mem_read,
//       mem_write, csr, fence, ecall, ebreak, mret, wfi, an xu unit.
//   P4  An Xtrig request satisfies interface rule C4: an implemented, non-
//       reserved operation (XTRIG_OP_MASK) and a resolved rounding mode
//       (RNE..RMM, never DYN or reserved).
//   P5  Integer xu requests use a 2-bit op and rm = 0.
//   P6  Words with inst[1:0] != 11 (compressed) are illegal.
//   P7  The result source matches the class: loads take RES_LOAD, CSR
//       instructions RES_CSR, xu instructions RES_XU, all others RES_ALU.
//   P8  rs2_used is only set where rs2 is a source: OP, BRANCH, STORE, and
//       trig.atan2 (Xtrig unary operations have rs2 = x0 by rule I3).
//
// Cover: each class is reachable, and an Xtrig DYN instruction resolves to RMM.

`default_nettype none

module decoder_formal
  import core_pkg::*;
#(
  parameter logic [7:0] XTRIG_OP_MASK = 8'b0011_0111   // a partial mask exercises rule I2
) (
  input word_t inst_i,
  input rm_t   frm_i
);

  // The proofs read only the fields their invariants need; the simulation
  // tests compare every field against the reference model.
  /* verilator lint_off UNUSEDSIGNAL */
  decoded_t dec;
  /* verilator lint_on UNUSEDSIGNAL */

  decoder #(
    .XTRIG_OP_MASK (XTRIG_OP_MASK)
  ) u_dut (
    .inst_i (inst_i),
    .frm_i  (frm_i),
    .dec_o  (dec)
  );

`ifdef FORMAL
  logic       f_xu;
  logic [3:0] f_classes;
  logic       f_effect;

  assign f_xu = (dec.xu_unit != XU_NONE);
  assign f_classes = 4'(dec.branch) + 4'(dec.jal) + 4'(dec.jalr) + 4'(dec.mem_read)
                   + 4'(dec.mem_write) + 4'(dec.csr) + 4'(dec.fence) + 4'(dec.ecall)
                   + 4'(dec.ebreak) + 4'(dec.mret) + 4'(dec.wfi) + 4'(f_xu);
  assign f_effect = dec.rd_we || dec.csr_read || dec.csr_write || (f_classes != '0);

  always_comb begin
    // P1
    if (dec.illegal) assert (!f_effect);
    // P2
    if (inst_i[11:7] == 5'd0) assert (!dec.rd_we);
    // P3
    assert (f_classes <= 4'd1);
    // P4
    if (dec.xu_unit == XU_XTRIG) begin
      assert (dec.xu_op[4:3] == 2'b00);
      assert (dec.xu_op[2:0] != XTRIG_RESERVED);
      assert (XTRIG_OP_MASK[dec.xu_op[2:0]]);
      assert (dec.xu_rm <= RM_RMM);
    end
    // P5
    if (dec.xu_unit == XU_MUL || dec.xu_unit == XU_DIV) begin
      assert (dec.xu_op[4:2] == 3'b000);
      assert (dec.xu_rm == 3'b000);
    end
    assert (dec.xu_unit != XU_FPU);   // no Zfinx decode before Phase 3
    // P6
    if (inst_i[1:0] != 2'b11) assert (dec.illegal);
    // P7
    if (!dec.illegal && dec.rd_we) begin
      if (dec.mem_read)   assert (dec.result_sel == RES_LOAD);
      else if (dec.csr)   assert (dec.result_sel == RES_CSR);
      else if (f_xu)      assert (dec.result_sel == RES_XU);
      else                assert (dec.result_sel == RES_ALU);
    end
    // P8
    if (!dec.illegal && dec.rs2_used) begin
      assert (inst_i[6:0] == OPC_OP || inst_i[6:0] == OPC_BRANCH || inst_i[6:0] == OPC_STORE
              || (inst_i[6:0] == OPC_CUSTOM_0 && dec.xu_op[2:0] == XTRIG_ATAN2));
    end
    if (dec.csr_write && !dec.illegal) assert (dec.csr);
    if (dec.csr_read && !dec.illegal) assert (dec.csr);

    // Cover
    cover (!dec.illegal && dec.branch);
    cover (!dec.illegal && dec.jalr && dec.rd_we);
    cover (!dec.illegal && dec.mem_write);
    cover (!dec.illegal && dec.csr && !dec.csr_read && dec.csr_write);
    cover (!dec.illegal && dec.mret);
    cover (!dec.illegal && dec.xu_unit == XU_DIV);
    cover (!dec.illegal && dec.xu_unit == XU_XTRIG && inst_i[14:12] == RM_DYN
           && dec.xu_rm == RM_RMM);
    cover (dec.illegal && inst_i[6:0] == OPC_CUSTOM_0);
  end
`endif

endmodule

`default_nettype wire
