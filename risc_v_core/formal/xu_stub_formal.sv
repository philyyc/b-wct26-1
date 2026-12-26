// Formal harness for xu_stub, the stub coprocessor (task P2.6). Run with
// `make formal`.
//
// The stub's port inputs are free, constrained only by the core rules of the
// xu port (xu_port_props in ROLE_UNIT: C1, C3, C4, C6, C7 assumed, with the
// Xtrig operations as OP_MASK), and its outputs are checked against the unit
// rules (X1, X3, X4, X6, X8 off, X9, X10 asserted; X7 is not, as the stub may
// hold req_ready low while idle). Its controls, latency_i and stall_i, are
// free in every cycle. L_MAX = 4 keeps the proof short; the logic does not
// depend on its value beyond the counter width.
//
// Properties beyond xu_port_props:
//   P1  The latency is the programmed one: with L = latency_i at the request
//       handshake, clamped to [1, L_MAX], rsp_valid is low for the first
//       L - 1 cycles after the handshake and high in cycle L (unless a kill
//       came between).
//   P2  The response is the stub's function of the request (data and flags),
//       as tb/rv32_iss.py's xu_stub_result models it.
//   P3  req_ready is high exactly when idle and stall_i is low.
// Induction invariants (on the stub's registers): it is busy exactly while an
// operation is outstanding, and its counter is the cycles left to rsp_valid.
//
// Cover: back-pressure on the request (stall_i), latency 1 and L_MAX, a
// response held by rsp_ready, and a kill while an operation is in flight.

`default_nettype none

module xu_stub_formal
  import core_pkg::*;
(
  input logic       clk_i,
  input logic       rst_i,
  input logic [2:0] latency_i,
  input logic       stall_i,
  input logic       req_valid_i,
  input logic [2:0] req_op_i,
  input rm_t        req_rm_i,
  input word_t      req_a_i,
  input word_t      req_b_i,
  input logic       rsp_ready_i,
  input logic       kill_i
);

  localparam int unsigned L_MAX = 4;

  logic       req_ready;
  logic       rsp_valid;
  word_t      rsp_data;
  logic [4:0] rsp_flags;

  xu_stub #(
    .L_MAX (L_MAX),
    .LAT_W (3)
  ) u_dut (
    .clk_i       (clk_i),
    .rst_i       (rst_i),
    .latency_i   (latency_i),
    .stall_i     (stall_i),
    .req_valid_i (req_valid_i),
    .req_ready_o (req_ready),
    .req_op_i    (req_op_i),
    .req_rm_i    (req_rm_i),
    .req_a_i     (req_a_i),
    .req_b_i     (req_b_i),
    .rsp_valid_o (rsp_valid),
    .rsp_ready_i (rsp_ready_i),
    .rsp_data_o  (rsp_data),
    .rsp_flags_o (rsp_flags),
    .kill_i      (kill_i)
  );

  logic       f_outstanding;
  logic [7:0] f_age;

  xu_port_props #(
    .ROLE     (1'b0),                       // ROLE_UNIT
    .OP_W     (3),
    .OP_MASK  (XTRIG_OP_MASK_ALL),
    .L_MAX    (L_MAX),
    .CHECK_X7 (1'b0),
    .INT_UNIT (1'b0)
  ) u_props (
    .clk_i         (clk_i),
    .rst_i         (rst_i),
    .req_valid     (req_valid_i),
    .req_ready     (req_ready),
    .req_op        (req_op_i),
    .req_rm        (req_rm_i),
    .req_a         (req_a_i),
    .req_b         (req_b_i),
    .rsp_valid     (rsp_valid),
    .rsp_ready     (rsp_ready_i),
    .rsp_data      (rsp_data),
    .rsp_flags     (rsp_flags),
    .kill          (kill_i),
    .f_outstanding (f_outstanding),
    .f_age         (f_age)
  );

`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;

  always @(posedge clk_i) begin
    if (!f_past_valid) assume (rst_i);
  end

  // The request at the handshake: its latency (clamped) and expected response.
  logic       req_fire;
  logic [7:0] f_lat;
  word_t      f_data;
  logic [4:0] f_flags;
  logic [7:0] lat_now;
  word_t      rot_a;

  assign req_fire = req_valid_i && req_ready;
  assign lat_now  = (latency_i == 3'd0) ? 8'd1
                  : (latency_i > 3'(L_MAX)) ? 8'(L_MAX) : 8'(latency_i);

  // rotl(a, op + 1), written independently of the RTL's loop
  always_comb begin
    unique case (req_op_i)
      3'd0: rot_a = {req_a_i[30:0], req_a_i[31]};
      3'd1: rot_a = {req_a_i[29:0], req_a_i[31:30]};
      3'd2: rot_a = {req_a_i[28:0], req_a_i[31:29]};
      3'd3: rot_a = {req_a_i[27:0], req_a_i[31:28]};
      3'd4: rot_a = {req_a_i[26:0], req_a_i[31:27]};
      3'd5: rot_a = {req_a_i[25:0], req_a_i[31:26]};
      3'd6: rot_a = {req_a_i[24:0], req_a_i[31:25]};
      default: rot_a = {req_a_i[23:0], req_a_i[31:24]};
    endcase
  end

  always @(posedge clk_i) begin
    if (req_fire) begin
      f_lat   <= lat_now;
      f_data  <= rot_a + req_b_i + {29'd0, req_rm_i};
      f_flags <= req_a_i[4:0] ^ req_b_i[9:5] ^ {req_op_i, req_rm_i[1:0]};
    end
  end

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      // P1
      if (f_outstanding && f_age < f_lat) assert (!rsp_valid);
      if (f_outstanding && f_age >= f_lat) assert (rsp_valid);
      // P2
      if (rsp_valid) assert (rsp_data == f_data && rsp_flags == f_flags);
    end
    if (f_past_valid && !rst_i && !$past(rst_i)) begin
      // Induction invariants: the stub's state follows the port's.
      assert (u_dut.busy_q == f_outstanding);
      if (f_outstanding) assert (f_lat >= 8'd1 && f_lat <= 8'(L_MAX));
      if (f_outstanding && !rsp_valid) assert (8'(u_dut.count_q) == f_lat - f_age);
    end
    if (f_past_valid) begin
      // P3
      assert (req_ready == (!f_outstanding && !stall_i));
    end
  end

  // Cover
  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      cover (req_valid_i && !req_ready && !f_outstanding);
      cover (rsp_valid && f_outstanding && f_age == 8'd1);
      cover (rsp_valid && rsp_ready_i && f_age == 8'(L_MAX) && f_lat == 8'(L_MAX));
      cover (rsp_valid && rsp_ready_i && $past(rsp_valid && !rsp_ready_i));
      cover (kill_i && f_outstanding && f_age == 8'd2);
      cover (req_fire && $past(rsp_valid && rsp_ready_i));
    end
  end
`endif

endmodule

`default_nettype wire
