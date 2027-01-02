// Stub coprocessor on the xu port, with programmable latency (task P2.6).
//
// A stand-in for the Xtrig coprocessor (xtrig_top, Phase 4) while the core is
// built and tested against the port (architecture spec §10, build step 2).
// It is not part of the core: the core tests connect it to core_top's
// coprocessor port (tb/core_top_xu_tb.sv), and its own proof
// (formal/xu_stub_formal.sv) shows it keeps the unit rules X1-X10.
//
// Timing, set per request:
//   latency_i  cycles from the request handshake to rsp_valid, sampled at the
//              handshake. 0 is taken as 1 and values above L_MAX as L_MAX,
//              so the latency is always in [1, L_MAX] (rule X6). A latency of
//              1 gives a response in the cycle after the handshake (X3), so a
//              dependent instruction can follow with no bubble.
//   stall_i    holds req_ready low while idle (request back-pressure, as in
//              coprocessor_interface.md §6.3). Not rule X7: a real coprocessor
//              is ready whenever idle; the stub may refuse, to exercise the
//              core's operand hold.
// The response holds until rsp_ready (X4) and comes from registers (X3);
// kill_i and rst_i drop any operation at once (X10, X9).
//
// Result (not a trigonometric function: a cheap function of every request
// field, so a wrong operand, op or rounding mode shows in the result):
//   rsp_data  = rotl(a, op + 1) + b + rm
//   rsp_flags = a[4:0] ^ b[9:5] ^ {op, rm[1:0]}
// tb/rv32_iss.py (xu_stub_result) is the same function, for the ISS.
//
// Parameters:
//   L_MAX  latency bound, at least 1
//   LAT_W  width of latency_i

`default_nettype none

module xu_stub
  import core_pkg::*;
#(
  parameter int unsigned L_MAX = 8,
  parameter int unsigned LAT_W = $clog2(L_MAX + 1)
) (
  input  logic             clk_i,
  input  logic             rst_i,

  // Stub controls
  input  logic [LAT_W-1:0] latency_i,
  input  logic             stall_i,

  // xu port, unit side
  input  logic             req_valid_i,
  output logic             req_ready_o,
  input  logic [2:0]       req_op_i,
  input  rm_t              req_rm_i,
  input  word_t            req_a_i,
  input  word_t            req_b_i,
  output logic             rsp_valid_o,
  input  logic             rsp_ready_i,
  output word_t            rsp_data_o,
  output logic [4:0]       rsp_flags_o,
  input  logic             kill_i
);

  initial begin
    if (L_MAX < 1 || L_MAX >= 2 ** LAT_W) $fatal(1, "xu_stub: L_MAX must be in [1, 2**LAT_W - 1]");
  end

  logic             busy_q;       // an operation is outstanding
  logic             rsp_valid_q;
  logic [LAT_W-1:0] count_q;      // cycles until rsp_valid, while busy and not yet valid
  word_t            data_q;
  logic [4:0]       flags_q;

  logic             req_fire;
  logic             rsp_fire;
  logic [LAT_W-1:0] lat;          // latency_i clamped to [1, L_MAX]
  word_t            rot_a;
  word_t            result;
  logic [4:0]       flags;

  assign req_ready_o = !busy_q && !stall_i;
  assign req_fire    = req_valid_i && req_ready_o;
  assign rsp_fire    = rsp_valid_q && rsp_ready_i;

  always_comb begin
    if (latency_i == '0) begin
      lat = LAT_W'(1);
    end else if (latency_i > LAT_W'(L_MAX)) begin
      lat = LAT_W'(L_MAX);
    end else begin
      lat = latency_i;
    end
  end

  // rotl(a, op + 1), op + 1 in [1, 8]
  always_comb begin
    rot_a = req_a_i;
    for (int unsigned k = 1; k <= 8; k++) begin
      if (32'(req_op_i) + 32'd1 == 32'(k)) rot_a = (req_a_i << k) | (req_a_i >> (32 - k));
    end
  end

  assign result = rot_a + req_b_i + 32'(req_rm_i);
  assign flags  = req_a_i[4:0] ^ req_b_i[9:5] ^ {req_op_i, req_rm_i[1:0]};

  always_ff @(posedge clk_i) begin
    if (rst_i || kill_i) begin
      busy_q      <= 1'b0;
      rsp_valid_q <= 1'b0;
      count_q     <= '0;
    end else if (req_fire) begin
      busy_q      <= 1'b1;
      rsp_valid_q <= (lat == LAT_W'(1));
      count_q     <= lat - LAT_W'(1);
    end else if (rsp_fire) begin
      busy_q      <= 1'b0;
      rsp_valid_q <= 1'b0;
    end else if (busy_q && !rsp_valid_q) begin
      count_q     <= count_q - LAT_W'(1);
      rsp_valid_q <= (count_q == LAT_W'(1));
    end
  end

  // The response registers load only at a request handshake (X12: no
  // activity while idle).
  always_ff @(posedge clk_i) begin
    if (req_fire) begin
      data_q  <= result;
      flags_q <= flags;
    end
  end

  assign rsp_valid_o = rsp_valid_q;
  assign rsp_data_o  = data_q;
  assign rsp_flags_o = flags_q;

endmodule

`default_nettype wire
