// Test wrapper for the core tests (task P2.6): core_top with the stub
// coprocessor (rtl/xu_stub.sv) on its coprocessor port. Not synthesised.
//
// The ports are core_top's, less the coprocessor port, plus the stub's
// controls, which the test drives each cycle: stub_latency_i (the latency of
// a request accepted in that cycle) and stub_stall_i (request back-pressure).
// The tests reach the core's internals through u_core_top.

`default_nettype none

module core_top_xu_tb
  import core_pkg::*;
#(
  parameter word_t      RESET_PC      = 32'h0000_0000,
  parameter word_t      MTVEC_RESET   = 32'h0000_0000,
  parameter logic [7:0] XTRIG_OP_MASK = XTRIG_OP_MASK_ALL,
  parameter int unsigned STUB_L_MAX   = 8
) (
  input  logic        clk_i,
  input  logic        rst_i,
  output logic        imem_req_o,
  output word_t       imem_addr_o,
  input  word_t       imem_rdata_i,
  output logic        dmem_req_o,
  output logic        dmem_we_o,
  output logic [3:0]  dmem_be_o,
  output word_t       dmem_addr_o,
  output word_t       dmem_wdata_o,
  input  word_t       dmem_rdata_i,
  input  logic        timer_irq_i,
  input  logic        ext_irq_i,
  input  logic [3:0]  stub_latency_i,
  input  logic        stub_stall_i,
  output logic        rvfi_valid_o,
  output logic [63:0] rvfi_order_o,
  output word_t       rvfi_insn_o,
  output logic        rvfi_trap_o,
  output logic        rvfi_halt_o,
  output logic        rvfi_intr_o,
  output logic [1:0]  rvfi_mode_o,
  output logic [1:0]  rvfi_ixl_o,
  output reg_addr_t   rvfi_rs1_addr_o,
  output reg_addr_t   rvfi_rs2_addr_o,
  output word_t       rvfi_rs1_rdata_o,
  output word_t       rvfi_rs2_rdata_o,
  output reg_addr_t   rvfi_rd_addr_o,
  output word_t       rvfi_rd_wdata_o,
  output word_t       rvfi_pc_rdata_o,
  output word_t       rvfi_pc_wdata_o,
  output word_t       rvfi_mem_addr_o,
  output logic [3:0]  rvfi_mem_rmask_o,
  output logic [3:0]  rvfi_mem_wmask_o,
  output word_t       rvfi_mem_rdata_o,
  output word_t       rvfi_mem_wdata_o
);

  logic       req_valid;
  logic       req_ready;
  logic [2:0] req_op;
  rm_t        req_rm;
  word_t      req_a;
  word_t      req_b;
  logic       rsp_valid;
  logic       rsp_ready;
  word_t      rsp_data;
  logic [4:0] rsp_flags;
  logic       kill;

  core_top #(
    .RESET_PC      (RESET_PC),
    .MTVEC_RESET   (MTVEC_RESET),
    .XTRIG_OP_MASK (XTRIG_OP_MASK)
  ) u_core_top (
    .clk_i             (clk_i),
    .rst_i             (rst_i),
    .imem_req_o        (imem_req_o),
    .imem_addr_o       (imem_addr_o),
    .imem_rdata_i      (imem_rdata_i),
    .dmem_req_o        (dmem_req_o),
    .dmem_we_o         (dmem_we_o),
    .dmem_be_o         (dmem_be_o),
    .dmem_addr_o       (dmem_addr_o),
    .dmem_wdata_o      (dmem_wdata_o),
    .dmem_rdata_i      (dmem_rdata_i),
    .timer_irq_i       (timer_irq_i),
    .ext_irq_i         (ext_irq_i),
    .xtrig_req_valid_o (req_valid),
    .xtrig_req_ready_i (req_ready),
    .xtrig_req_op_o    (req_op),
    .xtrig_req_rm_o    (req_rm),
    .xtrig_req_a_o     (req_a),
    .xtrig_req_b_o     (req_b),
    .xtrig_rsp_valid_i (rsp_valid),
    .xtrig_rsp_ready_o (rsp_ready),
    .xtrig_rsp_data_i  (rsp_data),
    .xtrig_rsp_flags_i (rsp_flags),
    .xtrig_kill_o      (kill),
    .rvfi_valid_o     (rvfi_valid_o),
    .rvfi_order_o     (rvfi_order_o),
    .rvfi_insn_o      (rvfi_insn_o),
    .rvfi_trap_o      (rvfi_trap_o),
    .rvfi_halt_o      (rvfi_halt_o),
    .rvfi_intr_o      (rvfi_intr_o),
    .rvfi_mode_o      (rvfi_mode_o),
    .rvfi_ixl_o       (rvfi_ixl_o),
    .rvfi_rs1_addr_o  (rvfi_rs1_addr_o),
    .rvfi_rs2_addr_o  (rvfi_rs2_addr_o),
    .rvfi_rs1_rdata_o (rvfi_rs1_rdata_o),
    .rvfi_rs2_rdata_o (rvfi_rs2_rdata_o),
    .rvfi_rd_addr_o   (rvfi_rd_addr_o),
    .rvfi_rd_wdata_o  (rvfi_rd_wdata_o),
    .rvfi_pc_rdata_o  (rvfi_pc_rdata_o),
    .rvfi_pc_wdata_o  (rvfi_pc_wdata_o),
    .rvfi_mem_addr_o  (rvfi_mem_addr_o),
    .rvfi_mem_rmask_o (rvfi_mem_rmask_o),
    .rvfi_mem_wmask_o (rvfi_mem_wmask_o),
    .rvfi_mem_rdata_o (rvfi_mem_rdata_o),
    .rvfi_mem_wdata_o (rvfi_mem_wdata_o)
  );

  xu_stub #(
    .L_MAX (STUB_L_MAX),
    .LAT_W (4)
  ) u_xu_stub (
    .clk_i       (clk_i),
    .rst_i       (rst_i),
    .latency_i   (stub_latency_i),
    .stall_i     (stub_stall_i),
    .req_valid_i (req_valid),
    .req_ready_o (req_ready),
    .req_op_i    (req_op),
    .req_rm_i    (req_rm),
    .req_a_i     (req_a),
    .req_b_i     (req_b),
    .rsp_valid_o (rsp_valid),
    .rsp_ready_i (rsp_ready),
    .rsp_data_o  (rsp_data),
    .rsp_flags_o (rsp_flags),
    .kill_i      (kill)
  );

endmodule

`default_nettype wire
