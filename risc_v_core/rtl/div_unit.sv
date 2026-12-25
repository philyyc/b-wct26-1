// RV32M divider on the xu port (task P2.3; architecture spec §5.3).
//
// DIV, DIVU, REM and REMU (req_op_i[1:0] = div_op_e, funct3[1:0]), by
// radix-2 restoring division on the operand magnitudes, one quotient bit per
// cycle. Fixed latency of WIDTH + 3 cycles (35 for RV32), one operation in
// flight:
//
//   cycle 0          request handshake: operands and operation captured
//   PREP   (1)       magnitudes |a| and |b|; signs of quotient and remainder
//   ITER   (WIDTH)   shift the next dividend bit into the partial remainder;
//                    subtract the divisor if it fits (one WIDTH+1-bit
//                    subtraction per cycle)
//   FINISH (1)       negate the quotient or remainder if needed and register
//                    the response
//   DONE             rsp_valid_o high until the response handshake
//
// The special cases of the M extension come out of the same steps:
//   - Division by zero: every trial subtraction succeeds, so the quotient is
//     all ones (DIVU: 2^WIDTH - 1; DIV: -1, because its sign is not flipped
//     when b = 0) and the remainder is the dividend (REM keeps a's sign).
//   - Signed overflow (-2^(WIDTH-1) / -1): |a| = 2^(WIDTH-1) is representable
//     as an unsigned magnitude, the quotient is 2^(WIDTH-1) and is not
//     negated (both operands negative), which is -2^(WIDTH-1) as required;
//     the remainder is 0.
//
// xu port rules (doc/coprocessor_interface.md §4):
//   - req_ready_o is high exactly in IDLE (X1, X7).
//   - The request is captured on the handshake (X2). The response comes from
//     registers (X3) and holds until its handshake (X4). One response per
//     request (X5); L = WIDTH + 3 (X6).
//   - kill_i returns the unit to IDLE with no response, in any state (X10).
//   - Integer unit: rsp_flags_o is always 0.
//   - Only the state is reset (X9). The datapath registers load only in the
//     state that uses them, so an idle unit does not toggle (X13).
//
// Parameters:
//   WIDTH  operand width: 32 in the core; smaller widths let the formal
//          harness check every input (formal/div_unit_formal.sv).

`default_nettype none

module div_unit
  import core_pkg::*;
#(
  parameter int unsigned WIDTH = XLEN
) (
  input  logic             clk_i,
  input  logic             rst_i,

  input  logic             req_valid_i,
  output logic             req_ready_o,
  input  xu_op_t           req_op_i,
  input  logic [WIDTH-1:0] req_a_i,
  input  logic [WIDTH-1:0] req_b_i,

  output logic             rsp_valid_o,
  input  logic             rsp_ready_i,
  output logic [WIDTH-1:0] rsp_data_o,
  output logic [4:0]       rsp_flags_o,

  input  logic             kill_i
);

  localparam int unsigned CNT_W = $clog2(WIDTH);
  localparam logic [CNT_W-1:0] LAST = CNT_W'(WIDTH - 1);

  typedef enum logic [2:0] {
    S_IDLE   = 3'd0,
    S_PREP   = 3'd1,
    S_ITER   = 3'd2,
    S_FINISH = 3'd3,
    S_DONE   = 3'd4
  } state_e;

  typedef logic [WIDTH-1:0] data_t;

  // ---- Control ------------------------------------------------------------------

  state_e           state_q;
  logic [CNT_W-1:0] count_q;
  logic             req_fire;
  logic             rsp_fire;

  assign req_ready_o = (state_q == S_IDLE);
  assign req_fire    = req_valid_i && req_ready_o;
  assign rsp_fire    = (state_q == S_DONE) && rsp_ready_i;

  always_ff @(posedge clk_i) begin
    if (rst_i || kill_i) begin
      state_q <= S_IDLE;
    end else begin
      unique case (state_q)
        S_IDLE:   if (req_fire) state_q <= S_PREP;
        S_PREP:   state_q <= S_ITER;
        S_ITER:   if (count_q == LAST) state_q <= S_FINISH;
        S_FINISH: state_q <= S_DONE;
        S_DONE:   if (rsp_fire) state_q <= S_IDLE;
        default:  state_q <= S_IDLE;
      endcase
    end
  end

  always_ff @(posedge clk_i) begin
    if (state_q == S_PREP) begin
      count_q <= '0;
    end else if (state_q == S_ITER) begin
      count_q <= count_q + CNT_W'(1);
    end
  end

  // ---- Capture (cycle 0) ----------------------------------------------------------

  data_t a_q;
  data_t b_q;
  logic  is_signed_q;    // DIV, REM
  logic  is_rem_q;       // REM, REMU

  always_ff @(posedge clk_i) begin
    if (req_fire) begin
      a_q         <= req_a_i;
      b_q         <= req_b_i;
      is_signed_q <= !req_op_i[0];
      is_rem_q    <= req_op_i[1];
    end
  end

  // ---- PREP: magnitudes and result signs ------------------------------------------

  logic a_neg;
  logic b_neg;

  assign a_neg = is_signed_q && a_q[WIDTH-1];
  assign b_neg = is_signed_q && b_q[WIDTH-1];

  // ---- ITER: one restoring step ---------------------------------------------------

  data_t        divisor_q;
  data_t        quot_q;    // dividend bits not yet used, then quotient bits
  data_t        rem_q;     // partial remainder, always below the divisor (or b = 0)
  logic         quot_neg_q;
  logic         rem_neg_q;
  logic [WIDTH:0] shifted;
  logic [WIDTH:0] trial;
  logic         fits;

  assign shifted = {rem_q, quot_q[WIDTH-1]};
  assign trial   = shifted - {1'b0, divisor_q};
  assign fits    = !trial[WIDTH];

  always_ff @(posedge clk_i) begin
    if (state_q == S_PREP) begin
      divisor_q  <= b_neg ? -b_q : b_q;
      quot_q     <= a_neg ? -a_q : a_q;
      rem_q      <= '0;
      quot_neg_q <= (a_neg != b_neg) && (b_q != '0);
      rem_neg_q  <= a_neg;
    end else if (state_q == S_ITER) begin
      rem_q  <= fits ? trial[WIDTH-1:0] : shifted[WIDTH-1:0];
      quot_q <= {quot_q[WIDTH-2:0], fits};
    end
  end

  // ---- FINISH: sign correction and response (registers, X3) -----------------------

  data_t rsp_data_q;
  data_t magnitude;
  logic  negate;

  assign magnitude = is_rem_q ? rem_q : quot_q;
  assign negate    = is_rem_q ? rem_neg_q : quot_neg_q;

  always_ff @(posedge clk_i) begin
    if (state_q == S_FINISH) rsp_data_q <= negate ? -magnitude : magnitude;
  end

  assign rsp_valid_o = (state_q == S_DONE);
  assign rsp_data_o  = rsp_data_q;
  assign rsp_flags_o = '0;

  // The op's upper bits are zero for M instructions.
  logic unused;
  assign unused = ^req_op_i[XU_OP_W-1:2];

endmodule

`default_nettype wire
