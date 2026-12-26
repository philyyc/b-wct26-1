// Formal harness for mul_unit (task P2.3). Run with `make formal`.
//
// The unit's inputs are free, constrained only by the core rules of the xu
// port (xu_port_props in ROLE_UNIT: C1, C3, C4, C6, C7 assumed), and its
// outputs are checked against the unit rules (X1, X3, X4, X6, X7, X8, X9,
// X10 asserted, with L_MAX = 3). What the product is, is left to simulation
// (test_mul_unit.py): multipliers are outside what SAT handles well
// (architecture spec §10.2).
//
// Properties beyond xu_port_props:
//   P1  The latency is exactly 3: rsp_valid is low for the first two cycles
//       after the request handshake (X6 gives "by the third").
//
// Cover: a response accepted after back-pressure, a back-to-back request in
// the cycle after a response, and a kill while an operation is in flight.

`default_nettype none

module mul_unit_formal
  import core_pkg::*;
(
  input logic   clk_i,
  input logic   rst_i,
  input logic   req_valid_i,
  input xu_op_t req_op_i,
  input word_t  req_a_i,
  input word_t  req_b_i,
  input logic   rsp_ready_i,
  input logic   kill_i
);

  localparam int unsigned LATENCY = 3;

  logic       req_ready;
  logic       rsp_valid;
  word_t      rsp_data;
  logic [4:0] rsp_flags;

  mul_unit u_dut (
    .clk_i       (clk_i),
    .rst_i       (rst_i),
    .req_valid_i (req_valid_i),
    .req_ready_o (req_ready),
    .req_op_i    (req_op_i),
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
    .OP_W     (XU_OP_W),
    .OP_MASK  (32'h0000_000F),              // mul_op_e
    .L_MAX    (LATENCY),
    .CHECK_X7 (1'b1),
    .INT_UNIT (1'b1)
  ) u_props (
    .clk_i         (clk_i),
    .rst_i         (rst_i),
    .req_valid     (req_valid_i),
    .req_ready     (req_ready),
    .req_op        (req_op_i),
    .req_rm        (3'b000),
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

  // P1
  always @(posedge clk_i) begin
    if (f_past_valid && f_outstanding && f_age < 8'(LATENCY)) assert (!rsp_valid);
  end

  // Cover
  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      cover (rsp_valid && rsp_ready_i && $past(rsp_valid && !rsp_ready_i));
      cover (req_valid_i && req_ready && $past(rsp_valid && rsp_ready_i));
      cover (kill_i && f_outstanding && f_age == 8'd2);
    end
  end
`endif

endmodule

`default_nettype wire
