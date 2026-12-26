// RVFI retirement tracker of the pipeline (tasks P2.2, P2.5; architecture spec §5.6).
//
// core_pipeline instantiates it only when RISCV_FORMAL is defined, so a normal
// build carries none of this state. It shadows the ID/EX, EX/MEM and MEM/WB
// payloads with the extra fields RVFI reports, loaded with the same enables
// as the pipeline registers (*_load_i: a valid instruction enters the stage),
// and presents one retirement per cycle at WB (NRET = 1, riscv-formal RVFI).
//
// Reported per retired instruction:
//   insn, pc_rdata         the instruction word and its address
//   pc_wdata               address of the next instruction in program order:
//                          the trap vector if it trapped, mepc for MRET, the
//                          target of a taken branch or jump, else pc + 4
//   trap                   it raised an exception: no rd write, no memory access
//   intr                   first instruction of a trap handler, after an
//                          exception or an interrupt. An instruction taken by
//                          an interrupt (the victim) never retires: the
//                          handler's first instruction follows the previous
//                          retirement, whose pc_wdata is the victim's PC
//   rs1/rs2_addr, _rdata   sources it read, with the values after forwarding;
//                          0 for an unused source and for an instruction that
//                          trapped in ID (it read nothing)
//   rd_addr, rd_wdata      register written; 0 when none
//   mem_addr, _rmask, _wmask, _wdata, _rdata
//                          the data-memory access as it appeared on the bus:
//                          word-aligned address and byte-lane masks, as
//                          riscv-formal expects with RISCV_FORMAL_ALIGNED_MEM
//   order                  retirement count from reset
//   mode = 3 (M), ixl = 1 (32-bit), halt = 0

`default_nettype none

module core_rvfi
  import core_pkg::*;
(
  input  logic        clk_i,
  input  logic        rst_i,

  // ID: the instruction entering EX
  input  logic        id_ex_load_i,
  input  word_t       id_inst_i,
  input  reg_addr_t   id_rs1_addr_i,      // 0 when not read
  input  reg_addr_t   id_rs2_addr_i,

  // EX: the instruction entering MEM
  input  logic        ex_mem_load_i,
  input  word_t       ex_rs1_rdata_i,     // after forwarding
  input  word_t       ex_rs2_rdata_i,
  input  logic        ex_redirect_i,
  input  word_t       ex_target_i,

  // MEM: the instruction entering WB
  input  logic        mem_wb_load_i,
  input  word_t       mem_pc_i,
  input  logic        mem_trap_i,
  input  word_t       trap_vector_i,
  input  logic        mem_mret_i,
  input  word_t       mret_target_i,
  input  logic        intr_i,             // an interrupt is taken this cycle
  input  logic        dmem_req_i,
  input  logic        dmem_we_i,
  input  logic [3:0]  dmem_be_i,
  input  word_t       dmem_addr_i,
  input  word_t       dmem_wdata_i,

  // WB: the instruction retiring
  input  logic        wb_valid_i,
  input  reg_addr_t   wb_rd_addr_i,       // 0 when rd is not written
  input  word_t       wb_rd_wdata_i,
  input  word_t       dmem_rdata_i,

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

  // ---- Shadow of ID/EX --------------------------------------------------------------

  word_t     ex_insn_q;
  reg_addr_t ex_rs1_addr_q;
  reg_addr_t ex_rs2_addr_q;

  always_ff @(posedge clk_i) begin
    if (id_ex_load_i) begin
      ex_insn_q     <= id_inst_i;
      ex_rs1_addr_q <= id_rs1_addr_i;
      ex_rs2_addr_q <= id_rs2_addr_i;
    end
  end

  // ---- Shadow of EX/MEM -------------------------------------------------------------

  word_t     mem_insn_q;
  reg_addr_t mem_rs1_addr_q;
  reg_addr_t mem_rs2_addr_q;
  word_t     mem_rs1_rdata_q;
  word_t     mem_rs2_rdata_q;
  logic      mem_redirect_q;
  word_t     mem_target_q;

  always_ff @(posedge clk_i) begin
    if (ex_mem_load_i) begin
      mem_insn_q      <= ex_insn_q;
      mem_rs1_addr_q  <= ex_rs1_addr_q;
      mem_rs2_addr_q  <= ex_rs2_addr_q;
      mem_rs1_rdata_q <= (ex_rs1_addr_q != '0) ? ex_rs1_rdata_i : '0;
      mem_rs2_rdata_q <= (ex_rs2_addr_q != '0) ? ex_rs2_rdata_i : '0;
      mem_redirect_q  <= ex_redirect_i;
      mem_target_q    <= ex_target_i;
    end
  end

  // ---- Shadow of MEM/WB -------------------------------------------------------------

  word_t      wb_insn_q;
  reg_addr_t  wb_rs1_addr_q;
  reg_addr_t  wb_rs2_addr_q;
  word_t      wb_rs1_rdata_q;
  word_t      wb_rs2_rdata_q;
  word_t      wb_pc_rdata_q;
  word_t      wb_pc_wdata_q;
  logic       wb_trap_q;
  word_t      wb_mem_addr_q;
  logic [3:0] wb_mem_rmask_q;
  logic [3:0] wb_mem_wmask_q;
  word_t      wb_mem_wdata_q;

  word_t      pc_wdata;
  logic       mem_rd;
  logic       mem_wr;

  always_comb begin
    if (mem_trap_i) begin
      pc_wdata = trap_vector_i;
    end else if (mem_mret_i) begin
      pc_wdata = mret_target_i;
    end else if (mem_redirect_q) begin
      pc_wdata = mem_target_q;
    end else begin
      pc_wdata = mem_pc_i + 32'd4;
    end
  end

  assign mem_rd = dmem_req_i && !dmem_we_i;
  assign mem_wr = dmem_req_i && dmem_we_i;

  always_ff @(posedge clk_i) begin
    if (mem_wb_load_i) begin
      wb_insn_q      <= mem_insn_q;
      wb_rs1_addr_q  <= mem_rs1_addr_q;
      wb_rs2_addr_q  <= mem_rs2_addr_q;
      wb_rs1_rdata_q <= mem_rs1_rdata_q;
      wb_rs2_rdata_q <= mem_rs2_rdata_q;
      wb_pc_rdata_q  <= mem_pc_i;
      wb_pc_wdata_q  <= pc_wdata;
      wb_trap_q      <= mem_trap_i;
      wb_mem_addr_q  <= dmem_req_i ? dmem_addr_i : '0;
      wb_mem_rmask_q <= mem_rd ? dmem_be_i : 4'b0000;
      wb_mem_wmask_q <= mem_wr ? dmem_be_i : 4'b0000;
      wb_mem_wdata_q <= mem_wr ? dmem_wdata_i : '0;
    end
  end

  // ---- Retirement ---------------------------------------------------------------------

  logic [63:0] order_q;
  logic        in_handler_q;   // the next retirement starts a trap handler

  // A trap retiring now, or an interrupt taken now (its victim never
  // retires), makes the next retirement the handler's first instruction.
  // An instruction retiring in the cycle an interrupt is taken is older than
  // the victim, so it is not marked.
  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      order_q      <= '0;
      in_handler_q <= 1'b0;
    end else begin
      if (wb_valid_i) order_q <= order_q + 64'd1;
      in_handler_q <= intr_i || (wb_valid_i ? wb_trap_q : in_handler_q);
    end
  end

  assign rvfi_valid_o     = wb_valid_i;
  assign rvfi_order_o     = order_q;
  assign rvfi_insn_o      = wb_insn_q;
  assign rvfi_trap_o      = wb_trap_q;
  assign rvfi_halt_o      = 1'b0;
  assign rvfi_intr_o      = in_handler_q;
  assign rvfi_mode_o      = 2'd3;
  assign rvfi_ixl_o       = 2'd1;
  assign rvfi_rs1_addr_o  = wb_rs1_addr_q;
  assign rvfi_rs2_addr_o  = wb_rs2_addr_q;
  assign rvfi_rs1_rdata_o = wb_rs1_rdata_q;
  assign rvfi_rs2_rdata_o = wb_rs2_rdata_q;
  assign rvfi_rd_addr_o   = wb_rd_addr_i;
  assign rvfi_rd_wdata_o  = (wb_rd_addr_i != '0) ? wb_rd_wdata_i : '0;
  assign rvfi_pc_rdata_o  = wb_pc_rdata_q;
  assign rvfi_pc_wdata_o  = wb_pc_wdata_q;
  assign rvfi_mem_addr_o  = wb_mem_addr_q;
  assign rvfi_mem_rmask_o = wb_mem_rmask_q;
  assign rvfi_mem_wmask_o = wb_mem_wmask_q;
  assign rvfi_mem_rdata_o = (wb_mem_rmask_q != 4'b0000) ? dmem_rdata_i : '0;
  assign rvfi_mem_wdata_o = wb_mem_wdata_q;

endmodule

`default_nettype wire
