// RV32M multiplier on the xu port (task P2.3; architecture spec §5.3).
//
// MUL, MULH, MULHSU and MULHU (req_op_i[1:0] = mul_op_e, funct3[1:0]).
// Fixed latency of 3 cycles, one operation in flight:
//
//   cycle 0  request handshake: the operands, extended to 33 bits by the
//            operation's signedness, are split and captured into the operand
//            registers of four mul_pipe instances (17 × 17 signed each, one
//            DSP slice on ECP5 and on AMD 7-series)
//   cycle 1  the four partial products are computed and registered
//   cycle 2  carry-save step and one 48-bit add form the 64-bit product; the
//            high or low word is registered as the response
//   cycle 3  rsp_valid_o is high (latency L = 3)
//
// Splitting the 33 × 33 product keeps every multiply inside one DSP slice and
// leaves one wide adder per stage (timing rules T1, T2). With a = 2^16 aH + aL
// and b = 2^16 bH + bL (aL, bL the unsigned low 16 bits, aH, bH the signed
// high 17 bits):
//   a b = 2^32 aH bH + 2^16 (aH bL + aL bH) + aL bL
// aL bL < 2^32 and 2^32 aH bH share no bits, so they form one 64-bit word X
// by concatenation; the two middle terms Y and Z are added to it.
//
// xu port rules (doc/coprocessor_interface.md §4):
//   - req_ready_o is high exactly when no operation is outstanding (X1, X7).
//   - The request is captured on the handshake; afterwards the request inputs
//     are not used (X2). The response comes from registers (X3) and holds
//     until its handshake (X4). One response per request (X5); L = 3 (X6).
//   - kill_i returns the unit to idle with no response, in any state (X10).
//   - Integer unit: rsp_flags_o is always 0.
//   - Only the valid bits are reset (X9). The datapath registers load only
//     while an operation is in progress, so an idle unit does not toggle
//     (X13).

`default_nettype none

module mul_unit
  import core_pkg::*;
(
  input  logic       clk_i,
  input  logic       rst_i,

  input  logic       req_valid_i,
  output logic       req_ready_o,
  input  xu_op_t     req_op_i,
  input  word_t      req_a_i,
  input  word_t      req_b_i,

  output logic       rsp_valid_o,
  input  logic       rsp_ready_i,
  output word_t      rsp_data_o,
  output logic [4:0] rsp_flags_o,

  input  logic       kill_i
);

  localparam int unsigned HALF_W = 16;   // width of the unsigned low halves
  localparam int unsigned PART_W = 17;   // mul_pipe operand width
  localparam int unsigned PP_W   = 2 * PART_W;

  // ---- Control ------------------------------------------------------------------

  logic busy_q;        // from the request handshake to the response handshake
  logic rsp_valid_q;
  logic req_fire;
  logic rsp_fire;

  assign req_ready_o = !busy_q;
  assign req_fire    = req_valid_i && req_ready_o;
  assign rsp_fire    = rsp_valid_q && rsp_ready_i;

  always_ff @(posedge clk_i) begin
    if (rst_i || kill_i) begin
      busy_q <= 1'b0;
    end else if (req_fire) begin
      busy_q <= 1'b1;
    end else if (rsp_fire) begin
      busy_q <= 1'b0;
    end
  end

  // ---- Operand split (request inputs: into the capture registers only, X12) -----

  mul_op_e op;
  logic    a_signed;
  logic    b_signed;
  logic [32:0] a_ext;
  logic [32:0] b_ext;

  assign op       = mul_op_e'(req_op_i[1:0]);
  assign a_signed = (op == MUL_MULH) || (op == MUL_MULHSU);
  assign b_signed = (op == MUL_MULH);
  assign a_ext    = {a_signed && req_a_i[31], req_a_i};
  assign b_ext    = {b_signed && req_b_i[31], req_b_i};

  logic [PART_W-1:0] a_lo;
  logic [PART_W-1:0] a_hi;
  logic [PART_W-1:0] b_lo;
  logic [PART_W-1:0] b_hi;

  assign a_lo = {1'b0, a_ext[HALF_W-1:0]};
  assign a_hi = a_ext[32:HALF_W];
  assign b_lo = {1'b0, b_ext[HALF_W-1:0]};
  assign b_hi = b_ext[32:HALF_W];

  // High word wanted (MULH*), captured with the operands.
  logic high_q;

  always_ff @(posedge clk_i) begin
    if (req_fire) high_q <= (op != MUL_MUL);
  end

  // ---- Partial products (cycles 0-1) ------------------------------------------------

  logic            pp_valid;
  logic [PP_W-1:0] pp_ll;
  logic [PP_W-1:0] pp_lh;
  logic [PP_W-1:0] pp_hl;
  logic [PP_W-1:0] pp_hh;
  logic [2:0]      unused_pp_valid;

  mul_pipe #(.A_W(PART_W), .B_W(PART_W), .SIGNED(1'b1), .STAGES(2)) u_mul_ll (
    .clk_i (clk_i), .rst_i (rst_i), .flush_i (kill_i), .valid_i (req_fire),
    .a_i (a_lo), .b_i (b_lo), .valid_o (pp_valid), .p_o (pp_ll)
  );

  mul_pipe #(.A_W(PART_W), .B_W(PART_W), .SIGNED(1'b1), .STAGES(2)) u_mul_lh (
    .clk_i (clk_i), .rst_i (rst_i), .flush_i (kill_i), .valid_i (req_fire),
    .a_i (a_lo), .b_i (b_hi), .valid_o (unused_pp_valid[0]), .p_o (pp_lh)
  );

  mul_pipe #(.A_W(PART_W), .B_W(PART_W), .SIGNED(1'b1), .STAGES(2)) u_mul_hl (
    .clk_i (clk_i), .rst_i (rst_i), .flush_i (kill_i), .valid_i (req_fire),
    .a_i (a_hi), .b_i (b_lo), .valid_o (unused_pp_valid[1]), .p_o (pp_hl)
  );

  mul_pipe #(.A_W(PART_W), .B_W(PART_W), .SIGNED(1'b1), .STAGES(2)) u_mul_hh (
    .clk_i (clk_i), .rst_i (rst_i), .flush_i (kill_i), .valid_i (req_fire),
    .a_i (a_hi), .b_i (b_hi), .valid_o (unused_pp_valid[2]), .p_o (pp_hh)
  );

  // ---- Sum (cycle 2) ------------------------------------------------------------------

  // X = 2^32 aH bH + aL bL (mod 2^64): pp_ll is non-negative and below 2^32.
  // Y, Z = the middle products, sign-extended and shifted by 16.
  logic [63:0]      sum_x;
  logic [63:HALF_W] sum_y;   // bits [15:0] of Y and Z are zero
  logic [63:HALF_W] sum_z;
  logic [63:HALF_W] csa_s;
  logic [63:HALF_W] csa_c;
  logic [63:0]      product;

  assign sum_x = {pp_hh[31:0], pp_ll[31:0]};
  assign sum_y = {{(64-PP_W-HALF_W){pp_lh[PP_W-1]}}, pp_lh};
  assign sum_z = {{(64-PP_W-HALF_W){pp_hl[PP_W-1]}}, pp_hl};

  // Carry-save step (one LUT level), then one adder. Y and Z are zero in the
  // low 16 bits, so those bits of the product are X's, nothing carries out
  // of them, and the adder is 48 bits wide.
  assign csa_s   = sum_x[63:HALF_W] ^ sum_y ^ sum_z;
  assign csa_c   = {(sum_x[62:HALF_W] & sum_y[62:HALF_W]) |
                    (sum_x[62:HALF_W] & sum_z[62:HALF_W]) |
                    (sum_y[62:HALF_W] & sum_z[62:HALF_W]), 1'b0};
  assign product = {csa_s + csa_c, sum_x[HALF_W-1:0]};

  // ---- Response (registers, X3) ------------------------------------------------------

  word_t rsp_data_q;

  always_ff @(posedge clk_i) begin
    if (rst_i || kill_i) begin
      rsp_valid_q <= 1'b0;
    end else if (pp_valid) begin
      rsp_valid_q <= 1'b1;
    end else if (rsp_fire) begin
      rsp_valid_q <= 1'b0;
    end
  end

  always_ff @(posedge clk_i) begin
    if (pp_valid) rsp_data_q <= high_q ? product[63:32] : product[31:0];
  end

  assign rsp_valid_o = rsp_valid_q;
  assign rsp_data_o  = rsp_data_q;
  assign rsp_flags_o = '0;

  // The partial products' top bits fall outside the 64-bit product; the four
  // pipes run in step, so one valid bit serves them all; the op's upper bits
  // are zero for M instructions.
  logic unused;
  assign unused = ^{pp_ll[PP_W-1:32], pp_hh[PP_W-1:32], unused_pp_valid, req_op_i[XU_OP_W-1:2]};

endmodule

`default_nettype wire
