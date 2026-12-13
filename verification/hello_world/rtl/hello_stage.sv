// One-entry valid/ready pipeline stage that appends an even-parity bit.
//
// Hello-world design for the tool flow (task P0.5). It uses a package, a packed
// struct port and the valid/ready handshake rules in doc/coding_style.md:
//   - a transfer happens on a clock edge where valid and ready are both high;
//   - once valid is high it stays high, with stable data, until the transfer;
//   - valid never depends combinationally on ready.
//
// The stage accepts a new word when it is empty or when its word leaves in the
// same cycle, so it sustains one transfer per cycle.

`default_nettype none

module hello_stage
  import hello_pkg::*;
(
  input  logic     clk_i,
  input  logic     rst_i,          // synchronous, active high

  // Upstream
  input  logic     in_valid_i,
  output logic     in_ready_o,
  input  data_t    in_data_i,

  // Downstream
  output logic     out_valid_o,
  input  logic     out_ready_i,
  output payload_t out_payload_o
);

  logic     valid_q;
  payload_t payload_q;

  assign in_ready_o = !valid_q || out_ready_i;

  // Control: reset.
  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      valid_q <= 1'b0;
    end else if (in_ready_o) begin
      valid_q <= in_valid_i;
    end
  end

  // Datapath: no reset, loaded only on a transfer.
  always_ff @(posedge clk_i) begin
    if (in_valid_i && in_ready_o) begin
      payload_q <= '{data: in_data_i, parity: even_parity(in_data_i)};
    end
  end

  assign out_valid_o   = valid_q;
  assign out_payload_o = payload_q;

endmodule

`default_nettype wire
