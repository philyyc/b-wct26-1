// Operand forwarding select (task P2.2). Combinational, evaluated in ID.
//
// For each source register of the instruction in ID, it picks where EX will
// find the newest value in program order (architecture spec §5.1) in the
// cycle after the instruction moves to EX:
//   FWD_MEM  the instruction now in EX writes the register: it will be in MEM,
//            and its EX result is forwarded;
//   FWD_WB   else the instruction now in MEM writes it and is not a load: it
//            will be in WB, and its ALU result is forwarded;
//   FWD_ID   else the value read from the register file in ID is current
//            (results three or more instructions older are already written,
//            or are written this cycle and returned by the write-first bypass).
//
// The select is registered in ID/EX with the instruction, so the wide
// forwarding muxes in EX are driven from flip-flops (timing rule T6) rather
// than from comparators behind the EX/MEM register. Computing it in ID is
// exact because the pipeline moves as a whole: an instruction enters EX only
// when the instructions ahead of it each move one stage, or are squashed (in
// which case it is squashed too). A load-use stall delays the entry into EX,
// and the select is computed again in the cycle it enters.
//
// Contract:
//   - ex_we_i is the stage's valid bit and its rd_we; mem_we_i also excludes
//     loads. rd_we is never set for rd = x0 (decoder), so x0 is never
//     forwarded.
//   - Load data is never forwarded (AD10). hazard_unit holds a reader of a
//     load's destination in ID until the load is in WB, where the register
//     file's write-first bypass returns the data, so FWD_ID is then correct.
//     core_pipeline_formal (P2) proves the forwarded values correct.
//   - The select does not look at whether a source is used: an unused operand
//     is ignored downstream.

`default_nettype none

module forward_unit
  import core_pkg::*;
(
  // Sources of the instruction in ID
  input  reg_addr_t id_rs1_i,
  input  reg_addr_t id_rs2_i,

  // Destination of the instruction in EX (we: valid and writes rd)
  input  logic      ex_we_i,
  input  reg_addr_t ex_rd_i,

  // Destination of the instruction in MEM (we: valid, writes rd, not a load)
  input  logic      mem_we_i,
  input  reg_addr_t mem_rd_i,

  output fwd_sel_e  fwd_rs1_o,
  output fwd_sel_e  fwd_rs2_o
);

  function automatic fwd_sel_e select(reg_addr_t rs);
    if (ex_we_i && ex_rd_i == rs) return FWD_MEM;
    if (mem_we_i && mem_rd_i == rs) return FWD_WB;
    return FWD_ID;
  endfunction

  assign fwd_rs1_o = select(id_rs1_i);
  assign fwd_rs2_o = select(id_rs2_i);

endmodule

`default_nettype wire
