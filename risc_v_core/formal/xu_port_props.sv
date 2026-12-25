// Protocol properties of the execution-unit (xu) port (task P2.3;
// doc/coprocessor_interface.md §4 and §8.1).
//
// One harness for both sides of the port. It watches the port signals only
// (all inputs) and, depending on ROLE, asserts one side's rules and assumes
// the other's:
//
//   ROLE_UNIT  around a unit (mul_unit, div_unit; later fpu_top, xtrig_top):
//              the core rules C* are assumed, the unit rules X* asserted.
//   ROLE_CORE  around the core, whose xu inputs are free harness inputs: the
//              unit rules X* are assumed, which makes those inputs a
//              nondeterministic stub unit of latency 1..L_MAX, and the core
//              rules C* are asserted.
//
// Rules on the port (numbering of coprocessor_interface.md §4):
//   C1  req_valid and the request fields hold until the handshake, unless kill.
//   C3  no req_valid while an operation is outstanding.
//   C4  req_rm is RNE..RMM, and req_op is one of OP_MASK, while req_valid.
//   C6  no req_valid during reset, from its second cycle (reset is
//       synchronous: the first reset cycle clears the registers).
//   C7  in a kill cycle req_valid and rsp_ready are low.
//   C9  (ROLE_CORE only) the operand bus changes only in a cycle with
//       req_valid or kill high: it carries forwarded values only in an issue
//       cycle, and the operand-hold register otherwise.
//   X1  no req_ready while an operation is outstanding.
//   X3  rsp_valid only while an operation is outstanding, so not in the cycle
//       of the request handshake (the response comes from registers).
//   X4  rsp_valid and the response hold until the handshake, unless kill.
//   X5  exactly one response per request: X3, X4, X10 and the clearing of
//       `outstanding` at the response handshake leave no room for a second.
//   X6  rsp_valid is high L_MAX cycles after the request handshake at the
//       latest (unless killed).
//   X7  (CHECK_X7) req_ready is high whenever no operation is outstanding.
//       In ROLE_CORE without CHECK_X7, READY_MAX bounds instead the cycles
//       req_valid waits for req_ready (a stub that may back-pressure, as
//       diagram §6.3).
//   X8  (INT_UNIT) rsp_flags is 0 while rsp_valid.
//   X9  no rsp_valid in a cycle after a reset cycle: from the second cycle of
//       a reset, and in the first cycle after it.
//   X10 no rsp_valid in the cycle after a kill; nothing is outstanding then.
// C2 and C5 (no combinational dependence of valid on ready) and X12/X13
// (activity isolation) are structural: the units and xu_issue are written so,
// and review checks them; they are not properties of sampled values.
//
// Outputs for the enclosing harness: f_outstanding and f_age (cycles since
// the request handshake), for covers and further properties.
//
// Parameters:
//   ROLE       ROLE_UNIT or ROLE_CORE
//   OP_W       width of req_op
//   OP_MASK    bit n set: req_op = n is an operation of the unit
//   L_MAX      latency bound (X6)
//   CHECK_X7   assert (ROLE_UNIT) that the unit is ready whenever idle
//   READY_MAX  ROLE_CORE: cycles the stub may hold req_ready low against req_valid
//   INT_UNIT   integer unit: rsp_flags is always 0 (X8)

`default_nettype none

module xu_port_props #(
  parameter bit          ROLE      = 1'b0,   // xu_port_props::ROLE_UNIT (0) or ROLE_CORE (1)
  parameter int unsigned OP_W      = 5,
  parameter logic [(2**OP_W)-1:0] OP_MASK = '1,
  parameter int unsigned L_MAX     = 3,
  parameter bit          CHECK_X7  = 1'b1,
  parameter int unsigned READY_MAX = 0,
  parameter bit          INT_UNIT  = 1'b1
) (
  input logic            clk_i,
  input logic            rst_i,
  input logic            req_valid,
  input logic            req_ready,
  input logic [OP_W-1:0] req_op,
  input logic [2:0]      req_rm,
  input logic [31:0]     req_a,
  input logic [31:0]     req_b,
  input logic            rsp_valid,
  input logic            rsp_ready,
  input logic [31:0]     rsp_data,
  input logic [4:0]      rsp_flags,
  input logic            kill,

  output logic           f_outstanding,
  output logic [7:0]     f_age
);

`ifdef FORMAL
  localparam bit ROLE_UNIT = 1'b0;   // else ROLE_CORE (1)

  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;

  // ---- Port state ------------------------------------------------------------------

  logic       req_fire;
  logic       rsp_fire;
  logic [7:0] f_wait;          // cycles req_valid has waited for req_ready

  assign req_fire = req_valid && req_ready;
  assign rsp_fire = rsp_valid && rsp_ready;

  always @(posedge clk_i) begin
    if (rst_i || kill) begin
      f_outstanding <= 1'b0;
      f_age         <= '0;
    end else if (req_fire) begin
      f_outstanding <= 1'b1;
      f_age         <= 8'd1;
    end else if (rsp_fire) begin
      f_outstanding <= 1'b0;
      f_age         <= '0;
    end else if (f_outstanding && f_age != 8'hFF) begin
      f_age         <= f_age + 8'd1;
    end
  end

  always @(posedge clk_i) begin
    if (rst_i || kill || !req_valid || req_ready) begin
      f_wait <= '0;
    end else if (f_wait != 8'hFF) begin
      f_wait <= f_wait + 8'd1;
    end
  end

  // The previous cycle's values: yosys-slang accepts $past only in clocked
  // blocks, and the rules below are combinational terms.
  logic            p_rst;
  logic            p_req_valid;
  logic            p_req_ready;
  logic [OP_W-1:0] p_req_op;
  logic [2:0]      p_req_rm;
  logic [31:0]     p_req_a;
  logic [31:0]     p_req_b;
  logic            p_rsp_valid;
  logic            p_rsp_ready;
  logic [31:0]     p_rsp_data;
  logic [4:0]      p_rsp_flags;
  logic            p_kill;

  always @(posedge clk_i) begin
    p_rst       <= rst_i;
    p_req_valid <= req_valid;
    p_req_ready <= req_ready;
    p_req_op    <= req_op;
    p_req_rm    <= req_rm;
    p_req_a     <= req_a;
    p_req_b     <= req_b;
    p_rsp_valid <= rsp_valid;
    p_rsp_ready <= rsp_ready;
    p_rsp_data  <= rsp_data;
    p_rsp_flags <= rsp_flags;
    p_kill      <= kill;
  end

  // ---- Core rules (C*) -------------------------------------------------------------

  logic c_hold;   // C1 applies this cycle
  logic c1;
  logic c3;
  logic c4;
  logic c6;
  logic c7;
  logic c9;

  assign c_hold = f_past_valid && !p_rst && p_req_valid && !p_req_ready && !p_kill && !kill;
  assign c1 = !c_hold || (req_valid && req_op == p_req_op && req_rm == p_req_rm
                          && req_a == p_req_a && req_b == p_req_b);
  assign c3 = !(f_outstanding && req_valid);
  assign c4 = !req_valid || (req_rm <= 3'd4 && OP_MASK[req_op]);
  assign c6 = !(rst_i && p_rst && req_valid);
  assign c7 = !(kill && (req_valid || rsp_ready));
  assign c9 = !f_past_valid || p_rst || req_valid || kill
              || (req_a == p_req_a && req_b == p_req_b);

  // ---- Unit rules (X*) -------------------------------------------------------------

  logic x_hold;   // X4 applies this cycle
  logic x1;
  logic x3;
  logic x4;
  logic x6;
  logic x7;
  logic x8;
  logic x9;
  logic x10;

  assign x_hold = f_past_valid && !p_rst && p_rsp_valid && !p_rsp_ready && !p_kill && !kill;
  assign x1  = !(f_outstanding && req_ready);
  assign x3  = !rsp_valid || f_outstanding;
  assign x4  = !x_hold || (rsp_valid && rsp_data == p_rsp_data && rsp_flags == p_rsp_flags);
  assign x6  = !(f_outstanding && f_age >= 8'(L_MAX)) || rsp_valid;
  assign x7  = rst_i || f_outstanding || req_ready;
  assign x8  = !INT_UNIT || !rsp_valid || rsp_flags == '0;
  assign x9  = !(f_past_valid && p_rst) || !rsp_valid;
  assign x10 = !(f_past_valid && p_kill) || !rsp_valid;

  // ---- Assert one side, assume the other -------------------------------------------

  generate
    if (ROLE == ROLE_UNIT) begin : g_unit
      // C9 is a core obligation about energy, not something a unit relies on.
      logic unused_c9;
      assign unused_c9 = c9;
      always @(posedge clk_i) begin
        if (f_past_valid) begin
          assume (c1);
          assume (c3);
          assume (c4);
          assume (c6);
          assume (c7);
          assert (x1);
          assert (x3);
          assert (x4);
          assert (x6);
          if (CHECK_X7) assert (x7);
          assert (x8);
          assert (x9);
          assert (x10);
        end
      end
    end else begin : g_core
      always @(posedge clk_i) begin
        if (f_past_valid) begin
          assert (c1);
          assert (c3);
          assert (c4);
          assert (c6);
          assert (c7);
          assert (c9);
          assume (x1);
          assume (x3);
          assume (x4);
          assume (x6);
          assume (x8);
          assume (x9);
          assume (x10);
          if (CHECK_X7) assume (x7);
          // After READY_MAX cycles of waiting, the stub is ready (stated on
          // this cycle's inputs, so even the last step of a BMC trace obeys it).
          assume (!(req_valid && !req_ready && f_wait >= 8'(READY_MAX)));
        end
      end
      // The stub's outputs in the very first cycle (reset).
      always_comb begin
        if (!f_past_valid) assume (!rsp_valid && !req_ready);
      end
    end
  endgenerate
`else
  assign f_outstanding = 1'b0;
  assign f_age         = '0;
  logic unused;
  assign unused = ^{clk_i, rst_i, req_valid, req_ready, req_op, req_rm, req_a, req_b,
                    rsp_valid, rsp_ready, rsp_data, rsp_flags, kill};
`endif

endmodule

`default_nettype wire
