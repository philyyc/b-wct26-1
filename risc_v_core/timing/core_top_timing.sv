// Timing wrapper for core_top (`make timing`, architecture spec §9).
//
// core_top is the pipeline with the multiplier and divider (P2.3) and the
// CSR file and trap unit (P2.4, P2.5), so their paths are measured together
// with the pipeline's.
//
// Registers every input and output of the core, so each path that the
// proxy check measures starts and ends at a flip-flop, as in the SoC:
//   - imem_rdata_i and dmem_rdata_i model the BRAM output registers (the
//     pipeline decodes the instruction and aligns load data straight from
//     them, so these paths are real);
//   - the request outputs model the BRAM input registers;
//   - the interrupt lines model the timer and interrupt-controller outputs.
// The extra registers change no logic inside the core. Not for simulation.

`default_nettype none

module core_top_timing
  import core_pkg::*;
(
  input  logic       clk_i,
  input  logic       rst_i,
  output logic       imem_req_o,
  output word_t      imem_addr_o,
  input  word_t      imem_rdata_i,
  output logic       dmem_req_o,
  output logic       dmem_we_o,
  output logic [3:0] dmem_be_o,
  output word_t      dmem_addr_o,
  output word_t      dmem_wdata_o,
  input  word_t      dmem_rdata_i,
  input  logic       timer_irq_i,
  input  logic       ext_irq_i
);

  logic       rst_q;
  word_t      imem_rdata_q;
  word_t      dmem_rdata_q;
  logic       timer_irq_q;
  logic       ext_irq_q;

  logic       imem_req;
  word_t      imem_addr;
  logic       dmem_req;
  logic       dmem_we;
  logic [3:0] dmem_be;
  word_t      dmem_addr;
  word_t      dmem_wdata;

  always_ff @(posedge clk_i) begin
    rst_q        <= rst_i;
    imem_rdata_q <= imem_rdata_i;
    dmem_rdata_q <= dmem_rdata_i;
    timer_irq_q  <= timer_irq_i;
    ext_irq_q    <= ext_irq_i;
  end

  core_top u_core_top (
    .clk_i        (clk_i),
    .rst_i        (rst_q),
    .imem_req_o   (imem_req),
    .imem_addr_o  (imem_addr),
    .imem_rdata_i (imem_rdata_q),
    .dmem_req_o   (dmem_req),
    .dmem_we_o    (dmem_we),
    .dmem_be_o    (dmem_be),
    .dmem_addr_o  (dmem_addr),
    .dmem_wdata_o (dmem_wdata),
    .dmem_rdata_i (dmem_rdata_q),
    .timer_irq_i  (timer_irq_q),
    .ext_irq_i    (ext_irq_q)
  );

  always_ff @(posedge clk_i) begin
    imem_req_o   <= imem_req;
    imem_addr_o  <= imem_addr;
    dmem_req_o   <= dmem_req;
    dmem_we_o    <= dmem_we;
    dmem_be_o    <= dmem_be;
    dmem_addr_o  <= dmem_addr;
    dmem_wdata_o <= dmem_wdata;
  end

endmodule

`default_nettype wire
