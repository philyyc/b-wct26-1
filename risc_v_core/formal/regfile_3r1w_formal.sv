// Formal harness for regfile_3r1w (task P2.1). Run with `make formal`.
//
// The register array starts in an arbitrary state. One register, f_addr, is
// chosen symbolically: it is a free input, assumed constant over the trace
// (A1). A shadow copy records the last value written to it. All other inputs
// are unconstrained.
//
// Properties:
//   P1  x0 reads 0 on every port, in every cycle.
//   P2  Once f_addr has been written, every port that reads f_addr returns
//       the shadow value, or the value being written in the same cycle
//       (write-first bypass).
//   P3  Port 3 reads f_addr in every cycle (assumption), so P2 on port 3 ties
//       the shadow to the stored word and makes P2 inductive without looking
//       inside the design.
// Because f_addr is arbitrary, P2 covers every register.
//
// Cover: f_addr != 0 is written, then read with and without a same-cycle write.

`default_nettype none

module regfile_3r1w_formal
  import core_pkg::*;
(
  input logic      clk_i,
  input reg_addr_t f_addr,       // the register under observation (A1)
  input reg_addr_t rs1_addr_i,
  input reg_addr_t rs2_addr_i,
  input logic      rd_we_i,
  input reg_addr_t rd_addr_i,
  input word_t     rd_data_i
);

  word_t rs1_data;
  word_t rs2_data;
  word_t rs3_data;

  regfile_3r1w u_dut (
    .clk_i      (clk_i),
    .rs1_addr_i (rs1_addr_i),
    .rs1_data_o (rs1_data),
    .rs2_addr_i (rs2_addr_i),
    .rs2_data_o (rs2_data),
    .rs3_addr_i (f_addr),      // P3
    .rs3_data_o (rs3_data),
    .rd_we_i    (rd_we_i),
    .rd_addr_i  (rd_addr_i),
    .rd_data_i  (rd_data_i)
  );

`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;

  // A1: f_addr is the same register in every cycle.
  always @(posedge clk_i) begin
    if (f_past_valid) assume (f_addr == $past(f_addr));
  end

  logic f_written;
  word_t f_shadow;
  logic f_writing;

  initial f_written = 1'b0;

  assign f_writing = rd_we_i && rd_addr_i == f_addr && f_addr != '0;

  always @(posedge clk_i) begin
    if (f_writing) begin
      f_written <= 1'b1;
      f_shadow  <= rd_data_i;
    end
  end

  function automatic word_t f_expected();
    return f_writing ? rd_data_i : f_shadow;
  endfunction

  always_comb begin
    // P1
    if (rs1_addr_i == '0) assert (rs1_data == '0);
    if (rs2_addr_i == '0) assert (rs2_data == '0);
    if (f_addr == '0)     assert (rs3_data == '0);

    // P2
    if (f_written || f_writing) begin
      assert (rs3_data == f_expected());
      if (rs1_addr_i == f_addr) assert (rs1_data == f_expected());
      if (rs2_addr_i == f_addr) assert (rs2_data == f_expected());
    end

    // Cover
    cover (f_written && f_addr != '0 && !f_writing && rs1_addr_i == f_addr);
    cover (f_written && f_addr != '0 && f_writing && rs2_addr_i == f_addr
           && rd_data_i != f_shadow);
  end
`endif

endmodule

`default_nettype wire
