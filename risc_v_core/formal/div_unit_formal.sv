// Formal harness for div_unit (task P2.3). Run with `make formal`.
//
// The unit's inputs are free, constrained only by the core rules of the xu
// port (xu_port_props in ROLE_UNIT: C1, C3, C4, C6, C7 assumed), and its
// outputs are checked against the unit rules (X1, X3, X4, X6, X7, X8, X9,
// X10 asserted, with L_MAX = WIDTH + 3).
//
// Properties beyond xu_port_props:
//   P1  The latency is exactly WIDTH + 3: rsp_valid is low before then.
//   P2  (CHECK_DATA) Every response is the M-extension result for the
//       request it answers: quotient or remainder, signed or unsigned, with
//       division by zero (all ones; the dividend) and signed overflow
//       (-2^(W-1); 0) as the ISA defines them. The reference uses the
//       language's / and % on the captured request.
// With WIDTH = 8, P2 covers all 2^16 operand pairs of every operation; the
// datapath does the same steps at every width, so this checks the algorithm
// and its special cases. The 32-bit unit the core uses is checked for P1 and
// the port rules here, and for its results in simulation (test_div_unit.py).
//
// Cover: a response accepted after back-pressure, a back-to-back request,
// a kill during the iterations, division by zero and signed overflow answered.
//
// Parameters:
//   WIDTH       operand width of the unit under test
//   CHECK_DATA  check P2 (practical for small widths)

`default_nettype none

module div_unit_formal
  import core_pkg::*;
#(
  parameter int unsigned WIDTH      = 8,
  parameter bit          CHECK_DATA = 1'b1
) (
  input logic             clk_i,
  input logic             rst_i,
  input logic             req_valid_i,
  input xu_op_t           req_op_i,
  input logic [WIDTH-1:0] req_a_i,
  input logic [WIDTH-1:0] req_b_i,
  input logic             rsp_ready_i,
  input logic             kill_i
);

  localparam int unsigned LATENCY = WIDTH + 3;

  typedef logic [WIDTH-1:0] data_t;

  logic       req_ready;
  logic       rsp_valid;
  data_t      rsp_data;
  logic [4:0] rsp_flags;

  div_unit #(
    .WIDTH (WIDTH)
  ) u_dut (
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
    .OP_MASK  (32'h0000_000F),              // div_op_e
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
    .req_a         (32'(req_a_i)),
    .req_b         (32'(req_b_i)),
    .rsp_valid     (rsp_valid),
    .rsp_ready     (rsp_ready_i),
    .rsp_data      (32'(rsp_data)),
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

  // ---- Reference (P2) ---------------------------------------------------------------

  logic [1:0] f_op;
  data_t      f_a;
  data_t      f_b;

  always @(posedge clk_i) begin
    if (req_valid_i && req_ready) begin
      f_op <= req_op_i[1:0];
      f_a  <= req_a_i;
      f_b  <= req_b_i;
    end
  end

  localparam data_t MIN_INT = {1'b1, {(WIDTH-1){1'b0}}};

  data_t f_quot;
  data_t f_rem;
  data_t f_expected;
  logic  f_by_zero;
  logic  f_overflow;

  assign f_by_zero  = (f_b == '0);
  assign f_overflow = !f_op[0] && f_a == MIN_INT && f_b == '1;

  always_comb begin
    if (f_by_zero) begin
      f_quot = '1;
      f_rem  = f_a;
    end else if (f_overflow) begin
      f_quot = MIN_INT;
      f_rem  = '0;
    end else if (!f_op[0]) begin                       // DIV, REM: signed
      f_quot = data_t'($signed(f_a) / $signed(f_b));
      f_rem  = data_t'($signed(f_a) % $signed(f_b));
    end else begin                                     // DIVU, REMU
      f_quot = f_a / f_b;
      f_rem  = f_a % f_b;
    end
    f_expected = f_op[1] ? f_rem : f_quot;
  end

  // ---- Properties --------------------------------------------------------------------

  always @(posedge clk_i) begin
    if (f_past_valid) begin
      // P1
      if (f_outstanding && f_age < 8'(LATENCY)) assert (!rsp_valid);
      // P2
      if (CHECK_DATA && rsp_valid) assert (rsp_data == f_expected);
    end
  end

  // ---- Cover -------------------------------------------------------------------------

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      cover (rsp_valid && rsp_ready_i && f_age > 8'(LATENCY));
      cover (req_valid_i && req_ready && f_past_valid && u_props.p_rsp_valid
             && u_props.p_rsp_ready);
      cover (kill_i && f_outstanding && f_age == 8'(WIDTH / 2));
      cover (rsp_valid && rsp_ready_i && f_by_zero && f_op == 2'b00);
      cover (rsp_valid && rsp_ready_i && f_overflow && f_op == 2'b00);
    end
  end
`endif

endmodule

`default_nettype wire
