// Formal harness for hello_stage (task P0.5).
//
// Instantiates the design and checks it through its ports only, so the RTL holds
// no verification code. Properties use immediate assertions and $past inside
// `ifdef FORMAL, the subset that SymbiYosys accepts through yosys-slang
// (doc/coding_style.md, "Formal properties").
//
// Proved by k-induction (formal/hello_stage.sby, task "prove"):
//   P1  out_valid is low in the cycle after reset.
//   P2  a stalled output (valid && !ready) keeps valid high and its payload
//       stable in the next cycle.
//   P3  the parity bit of a valid output is correct.
//   P4  no word is lost, duplicated or invented: the number of words inside
//       the stage equals out_valid.
//   P5  the word presented at the output is the last word accepted.
// Reached by the "cover" task:
//   C1  a word enters and another leaves in the same cycle (full throughput).
//   C2  a stalled output is released.

`default_nettype none

module hello_stage_formal
  import hello_pkg::*;
(
  input logic  clk_i,
  input logic  rst_i,
  input logic  in_valid_i,
  input data_t in_data_i,
  input logic  out_ready_i
);

  logic     in_ready;
  logic     out_valid;
  payload_t out_payload;

  hello_stage u_dut (
    .clk_i        (clk_i),
    .rst_i        (rst_i),
    .in_valid_i   (in_valid_i),
    .in_ready_o   (in_ready),
    .in_data_i    (in_data_i),
    .out_valid_o  (out_valid),
    .out_ready_i  (out_ready_i),
    .out_payload_o(out_payload)
  );

`ifdef FORMAL

  logic in_fire;
  logic out_fire;
  assign in_fire  = in_valid_i && in_ready;
  assign out_fire = out_valid && out_ready_i;

  // f_past_valid is low only in the first cycle, so $past() is meaningful when it is high.
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;

  // ---- Assumptions: environment ------------------------------------------------

  // Start in reset.
  always_comb if (!f_past_valid) assume (rst_i);

  // The upstream source obeys the handshake: a stalled input holds valid and data.
  always @(posedge clk_i) begin
    if (f_past_valid && !$past(rst_i) && $past(in_valid_i && !in_ready)) begin
      assume (in_valid_i);
      assume (in_data_i == $past(in_data_i));
    end
  end

  // ---- Reference model: words inside the stage and the last word accepted ------

  logic [1:0] f_count;
  data_t      f_last_in;

  always @(posedge clk_i) begin
    if (rst_i) begin
      f_count <= 2'd0;
    end else begin
      case ({in_fire, out_fire})
        2'b10:   f_count <= f_count + 2'd1;
        2'b01:   f_count <= f_count - 2'd1;
        default: f_count <= f_count;
      endcase
    end
  end

  always @(posedge clk_i) begin
    if (in_fire) f_last_in <= in_data_i;
  end

  // ---- Assertions --------------------------------------------------------------

  // P1
  always @(posedge clk_i) begin
    if (f_past_valid && $past(rst_i)) assert (!out_valid);
  end

  // P2
  always @(posedge clk_i) begin
    if (f_past_valid && !$past(rst_i) && $past(out_valid && !out_ready_i)) begin
      assert (out_valid);
      assert (out_payload == $past(out_payload));
    end
  end

  // P3, P4, P5
  always_comb begin
    if (f_past_valid) begin
      assert (f_count == {1'b0, out_valid});
      if (out_valid) begin
        assert (out_payload.parity == even_parity(out_payload.data));
        assert (out_payload.data == f_last_in);
      end
    end
  end

  // ---- Cover -------------------------------------------------------------------

  // C1
  always_comb cover (f_past_valid && !rst_i && in_fire && out_fire);

  // C2
  always @(posedge clk_i) begin
    cover (f_past_valid && !$past(rst_i) && $past(out_valid && !out_ready_i) && out_fire);
  end

`endif

endmodule

`default_nettype wire
