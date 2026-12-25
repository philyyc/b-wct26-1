// Pipelined multiplier for DSP inference (architecture spec §8, timing rule T2).
//
// The only module in the project allowed to use `*` on signals. It keeps
// every multiply in one place, with registers placed where synthesis can fold
// them into the DSP slice: the operands are registered (the DSP input
// registers), the product is registered (the DSP output register), and any
// further stages are plain registers after it, which Vivado can retime into
// the DSP's internal pipeline (M and P registers).
//
// Interface (no back-pressure: a pipeline that always moves):
//   - valid_i loads the operands into the first stage. The product of those
//     operands appears on p_o with valid_o high exactly STAGES cycles later.
//     A new pair may enter every cycle.
//   - flush_i clears every valid bit, so no product of an operand pair that
//     entered before it ever appears. A pair entering in the same cycle as
//     flush_i is dropped too.
//   - Reset clears the valid bits. The datapath registers are not reset and
//     load only when a valid operand pair moves into them, so an idle
//     multiplier does not toggle (coprocessor interface rule X13).
//
// Parameters:
//   A_W, B_W  operand widths. Keep each within one DSP slice (25 × 18 on
//             AMD 7-series, 18 × 18 on ECP5) unless a slower cascade is
//             acceptable; wider products are built from several instances.
//   SIGNED    1: both operands and the product are two's complement;
//             0: unsigned.
//   STAGES    latency in cycles, at least 2 (operand and product registers).

`default_nettype none

module mul_pipe #(
  parameter int unsigned A_W    = 17,
  parameter int unsigned B_W    = 17,
  parameter bit          SIGNED = 1'b1,
  parameter int unsigned STAGES = 2
) (
  input  logic               clk_i,
  input  logic               rst_i,
  input  logic               flush_i,

  input  logic               valid_i,
  input  logic [A_W-1:0]     a_i,
  input  logic [B_W-1:0]     b_i,

  output logic               valid_o,
  output logic [A_W+B_W-1:0] p_o
);

  localparam int unsigned P_W = A_W + B_W;

  // ---- Valid bits (control: reset) -----------------------------------------------

  // valid_q[0]: operands registered; valid_q[k]: product after k stages.
  logic [STAGES-1:0] valid_q;

  always_ff @(posedge clk_i) begin
    if (rst_i || flush_i) begin
      valid_q <= '0;
    end else begin
      valid_q <= {valid_q[STAGES-2:0], valid_i};
    end
  end

  assign valid_o = valid_q[STAGES-1];

  // ---- Datapath (no reset, loaded only with valid data) -------------------------------

  logic [A_W-1:0] a_q;
  logic [B_W-1:0] b_q;
  logic [P_W-1:0] product;   // full-width: the operands are extended to P_W bits
  logic [P_W-1:0] p_q [1:STAGES-1];

  always_ff @(posedge clk_i) begin
    if (valid_i) begin
      a_q <= a_i;
      b_q <= b_i;
    end
  end

  // The product is context-sized: both operands are extended to P_W bits (by
  // sign for SIGNED) before multiplying, so no bit of the product is lost.
  generate
    if (SIGNED) begin : g_signed
      logic signed [P_W-1:0] product_s;
      assign product_s = $signed(a_q) * $signed(b_q);
      assign product   = product_s;
    end else begin : g_unsigned
      assign product = a_q * b_q;
    end
  endgenerate

  always_ff @(posedge clk_i) begin
    if (valid_q[0]) p_q[1] <= product;
  end

  generate
    for (genvar k = 2; k < STAGES; k++) begin : g_stage
      always_ff @(posedge clk_i) begin
        if (valid_q[k-1]) p_q[k] <= p_q[k-1];
      end
    end
  endgenerate

  assign p_o = p_q[STAGES-1];

  // ---- Elaboration checks ------------------------------------------------------------

  if (STAGES < 2) begin : g_check_stages
    $error("mul_pipe: STAGES must be at least 2");
  end

endmodule

`default_nettype wire
