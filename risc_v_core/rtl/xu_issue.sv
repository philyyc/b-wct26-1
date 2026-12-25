// Core side of the execution-unit (xu) port: issue, EX hold and operand hold
// (task P2.3; doc/coprocessor_interface.md §3, architecture spec §5.3).
//
// An instruction for a multi-cycle unit (xu_unit != XU_NONE) behaves in EX as
// follows (one operation in flight, AD1):
//
//   issue cycle  its first cycle in EX. The forwarded operand values go onto
//                the request bus and into the operand-hold register, and
//                req_valid_o rises (unless the instruction is being killed).
//   waiting      EX holds (hold_o), and IF and ID hold behind it (hazard_unit);
//                bubbles go to MEM. The request bus is driven from the
//                operand-hold register, because the forwarding sources drain
//                while EX waits. req_valid_o stays high until the request
//                handshake; rsp_ready_o is high from the cycle after it.
//   response     on the response handshake hold_o falls: the instruction moves
//                to MEM with rsp_data_i as its result (ex_stage), and the next
//                instruction enters EX in the following cycle. A dependent
//                instruction takes the result from EX/MEM forwarding, with no
//                extra stall.
//
// Kill: when flush_ex_i squashes the instruction in EX, kill_o is high for that
// cycle, and req_valid_o and rsp_ready_o are low (rule C7). Today only a trap
// at the commit point flushes EX, and that happens only in the issue cycle
// (MEM holds bubbles while EX waits), so the unit never has an operation in
// flight when it is killed; interrupts (P2.5, AD4) will kill one in flight.
//
// Core rules met (coprocessor_interface.md §4): C1 (request held until its
// handshake), C2 and C5 (req_valid_o and rsp_ready_o come from the
// instruction's state, never from req_ready_i or rsp_valid_i), C3 (one
// request per instruction), C6, C7, and C9: the operand bus carries forwarded
// values only in an issue cycle and otherwise the operand-hold register, which
// loads only in an issue cycle, so the bus does not toggle with ALU
// instructions.
//
// The port is generic: unit_o names the unit of the instruction in EX, and
// core_top routes the request to it and its response back (xu_router).

`default_nettype none

module xu_issue
  import core_pkg::*;
(
  input  logic     clk_i,
  input  logic     rst_i,

  // Instruction in EX
  input  logic     ex_load_i,       // an instruction enters EX at this clock edge
  input  logic     ex_valid_i,
  input  xu_unit_e ex_unit_i,
  input  xu_op_t   ex_op_i,
  input  rm_t      ex_rm_i,
  input  word_t    ex_rs1_i,        // operands after forwarding
  input  word_t    ex_rs2_i,
  input  logic     flush_ex_i,      // the instruction in EX is squashed this cycle

  // To hazard_unit: EX waits for its unit
  output logic     wait_o,

  // xu port (core side)
  output xu_unit_e unit_o,
  output logic     req_valid_o,
  input  logic     req_ready_i,
  output xu_op_t   req_op_o,
  output rm_t      req_rm_o,
  output word_t    req_a_o,
  output word_t    req_b_o,
  input  logic     rsp_valid_i,
  output logic     rsp_ready_o,
  output logic     kill_o
);

  logic  is_xu;
  logic  first_q;       // the instruction in EX is in its first cycle there
  logic  issued_q;      // its request handshake has happened
  logic  issue;
  logic  req_fire;
  logic  rsp_fire;
  word_t hold_a_q;
  word_t hold_b_q;

  assign is_xu = ex_valid_i && (ex_unit_i != XU_NONE);
  assign issue = is_xu && first_q;

  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      first_q <= 1'b0;
    end else begin
      first_q <= ex_load_i;
    end
  end

  // ---- Request ----------------------------------------------------------------------

  assign req_valid_o = is_xu && !issued_q && !flush_ex_i;
  assign req_fire    = req_valid_o && req_ready_i;

  // Operand bus (C9): forwarded values in the issue cycle, else the hold register.
  always_ff @(posedge clk_i) begin
    if (issue) begin
      hold_a_q <= ex_rs1_i;
      hold_b_q <= ex_rs2_i;
    end
  end

  assign req_a_o  = issue ? ex_rs1_i : hold_a_q;
  assign req_b_o  = issue ? ex_rs2_i : hold_b_q;
  assign req_op_o = ex_op_i;
  assign req_rm_o = ex_rm_i;
  assign unit_o   = ex_valid_i ? ex_unit_i : XU_NONE;

  // ---- Response ---------------------------------------------------------------------

  assign rsp_ready_o = issued_q && !flush_ex_i;
  assign rsp_fire    = rsp_ready_o && rsp_valid_i;
  assign kill_o      = is_xu && flush_ex_i;

  always_ff @(posedge clk_i) begin
    if (rst_i || flush_ex_i || rsp_fire) begin
      issued_q <= 1'b0;
    end else if (req_fire) begin
      issued_q <= 1'b1;
    end
  end

  // EX holds until the response handshake.
  assign wait_o = is_xu && !rsp_fire;

endmodule

`default_nettype wire
