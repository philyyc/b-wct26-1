// Formal harness for core_pipeline (tasks P2.2-P2.6). Run with `make formal`.
//
// The pipeline is checked on its own, through its RVFI port (built with
// RISCV_FORMAL), by bounded model checking from reset. The instruction stream,
// the load data and the trap vector are unconstrained: every instruction word,
// legal or not, can appear at every fetch. The register file and every
// pipeline payload start in an arbitrary state; only the valid bits are reset.
// What each instruction computes is not checked here (riscv-formal, P2.9);
// these properties check the pipeline's plumbing for any program.
//
// The xu port's inputs are free and constrained only by the unit rules
// (xu_port_props in ROLE_CORE, X1-X10 assumed): a nondeterministic unit that
// returns any data, after 1 to L_MAX cycles, and may hold req_ready low for up
// to READY_MAX cycles. The core rules C1-C9 are asserted.
//
// Environment assumptions:
//   A1  Reset in the first cycle.
//   A2  Instruction memory: imem_rdata_i holds while imem_req_o was low; and
//       the word fetched from the symbolic address f_addr is always f_word.
//   A3  f_reg, f_addr and f_word are constants (free inputs held constant;
//       not anyconst, tool issue TI1). f_reg != x0.
//   A4  trap_vector_i and mret_target_i are 4-byte aligned (mtvec, mepc).
//   A5  The xu port's unit rules X1, X3, X4, X6, X9, X10, with latency
//       1..L_MAX and at most READY_MAX cycles of request back-pressure. The
//       response flags are free (a unit with exception flags, e.g. Xtrig).
//   A6  CSR port: csr_rdata_i and frm_i are free (any CSR file). Modelling
//       the CSR file instead (a symbolic CSR holding its last committed
//       write, fed back into csr_rdata_i) made the BMC about 10 times slower
//       at depth 12 and impractical at 16; P10 checks the ordering it would
//       show through timing instead.
//   A7  irq_i (an enabled interrupt pending) is free, except that it is low
//       from the cycle after an interrupt is taken until the next
//       retirement: trap entry clears mstatus.MIE, so the handler's first
//       instruction cannot itself be interrupted (csr_unit).
//
// Properties:
//   P1  pc_fwd: each retirement's pc_rdata equals the previous retirement's
//       pc_wdata. No instruction is lost or duplicated by a stall, branch
//       flush or trap flush. After an interrupt, see P11.
//   P2  reg: every value read from f_reg (rvfi_rs1/rs2_rdata) equals the last
//       value retired to f_reg, or, before any write, the first value read.
//       Because f_reg is arbitrary, this covers forwarding from MEM and WB,
//       the register-file bypass and the load-use stall for every register.
//   P3  fetch: an instruction retired from f_addr is f_word. Because f_addr
//       is arbitrary, the fetch path (stall hold, flush) delivers the right
//       word for every address.
//   P4  order counts retirements from 0; rd_wdata is 0 when rd_addr is 0;
//       a trapped instruction writes no register and makes no memory access.
//   P5  trap_o without trap_intr_o (an exception) in a cycle <=> the next
//       retirement is trapped, and it reports
//       the PC that trap_pc_o gave. pc_wdata of a trap is the trap vector.
//       trap_cause_o is one of the six causes the pipeline raises, and
//       trap_tval_o is the word (illegal), the PC (EBREAK), 0 (ECALL) or a
//       misaligned target/address. The retirement after a trap, and only
//       that one or the first after an interrupt, has rvfi_intr.
//   P6  A data-memory request is made only by an instruction that retires in
//       the next cycle without trapping, and RVFI reports that same access
//       (read data included).
//       So no squashed instruction ever reaches memory.
//   P7  Liveness: the first instruction retires within 6 + XU_MAX cycles of
//       reset, and then one retires at least every 4 + XU_MAX cycles (trap:
//       4, taken transfer: 3, reader right after a load: 3; an xu instruction
//       adds up to XU_MAX = READY_MAX + L_MAX cycles of waiting in EX). After
//       an interrupt, see P11.
//   P8  Every fetch address is 4-byte aligned, including fetches on a path
//       that is later squashed (a misaligned jump target traps, it is never
//       fetched).
//   P9  xu plumbing (the integer form of xu_plumb, architecture spec §10.3):
//       every request goes to the multiplier, the divider or the coprocessor
//       (Xtrig, P2.6); each retired M or Xtrig instruction made exactly one
//       request, to its unit (M: multiplier for funct3 < 4, else divider),
//       with its operation (M: funct3[1:0]; Xtrig: funct7[2:0]), its
//       rounding mode (M: 0; Xtrig: funct3 when static, else frm resolved,
//       which C4 bounds), its rvfi_rs1/rs2_rdata as operands, and its
//       response as rvfi_rd_wdata (when rd is not x0); a retired instruction
//       that is neither made none. An interrupt squashes every instruction
//       not yet committed, so their requests are dropped (an operation in
//       flight is killed). Which Xtrig words are legal is the decoder's
//       (decoder_formal); a custom-0 word that retires without a trap is one.
//   P10 CSR plumbing (P2.4): commit_o is high exactly in the cycle before a
//       retirement without a trap. csr_we_o is high exactly before the
//       retirement of a CSR instruction that writes (CSRRW[I], or CSRRS[I]/
//       CSRRC[I] with a non-zero rs1/uimm field), with csr_waddr_o its CSR
//       and csr_wdata_o the operand written, set into or cleared from the old
//       value (rvfi_rd_wdata). fflags_o is the flags of the committing
//       instruction's xu response, 0 for any other.
//       Ordering (serialisation, every CSR change at commit): a CSR
//       instruction reads in the cycle two before it retires (its EX cycle):
//       csr_addr_o is its CSR then, its rd value is the csr_rdata_i of that
//       cycle, and no instruction commits in that cycle, so every older
//       instruction has committed before the read. The retirement after a
//       CSR write is at least 3 cycles later: the next instruction leaves ID
//       only after the write has committed, so it decodes with the new frm.
//       With a CSR file that updates at commit (csr_unit), a read therefore
//       sees exactly the writes of older instructions.
//   P11 Interrupts and MRET (P2.5): an interrupt is taken only with irq_i;
//       no instruction commits while irq_i is high; with irq_i high, one is
//       taken within 3 cycles once an instruction has retired (MEM and EX
//       are never both empty for longer). Its trap_pc_o is the PC of the next
//       instruction in program order (the previous retirement's pc_wdata),
//       and the next retirement is 5 cycles after it (plus up to XU_MAX if
//       that instruction waits for an xu unit), at trap_vector_i, with
//       rvfi_intr. mret_o is high exactly in the cycle
//       before an MRET retires, and its pc_wdata is mret_target_i.
//   C1-C9  the core rules of the xu port (xu_port_props, ROLE_CORE).
//
// Cover: a load-use stall right after the load (2 bubbles) and one
// instruction later (1 bubble), a taken transfer, a trap, a store, a value
// read from f_reg forwarded at distance 1 and 2, an M instruction retired
// after request back-pressure, an M result read by the next instruction, an
// Xtrig instruction with a dynamic rounding mode and its result read by the
// next instruction, an
// xu instruction killed in its issue cycle, a CSR read right after a CSR
// write, an interrupt killing an operation in flight, an older instruction
// retiring as an interrupt is taken, a handler entered by an interrupt, and
// an MRET, all within the depth.

`default_nettype none

module core_pipeline_formal
  import core_pkg::*;
(
  input logic       clk_i,
  input logic       rst_i,
  input word_t      imem_rdata_i,
  input word_t      dmem_rdata_i,
  input word_t      trap_vector_i,
  input word_t      mret_target_i,
  input logic       irq_i,
  input reg_addr_t  f_reg,
  input word_t      f_addr,
  input word_t      f_word,
  input logic       xu_req_ready_i,
  input logic       xu_rsp_valid_i,
  input word_t      xu_rsp_data_i,
  input logic [4:0] xu_rsp_flags_i,
  input word_t      csr_rdata_i,
  input rm_t        frm_i
);

  localparam int unsigned L_MAX     = 3;
  localparam int unsigned READY_MAX = 1;
  localparam int unsigned XU_MAX    = L_MAX + READY_MAX;

  logic        imem_req;
  word_t       imem_addr;
  logic        dmem_req;
  logic        dmem_we;
  logic [3:0]  dmem_be;
  word_t       dmem_addr;
  word_t       dmem_wdata;
  logic        trap;
  logic        trap_intr;
  logic        mret;
  exc_cause_e  trap_cause;
  word_t       trap_pc;
  word_t       trap_tval;

  logic        rvfi_valid;
  logic [63:0] rvfi_order;
  word_t       rvfi_insn;
  logic        rvfi_trap;
  logic        rvfi_halt;
  logic        rvfi_intr;
  logic [1:0]  rvfi_mode;
  logic [1:0]  rvfi_ixl;
  reg_addr_t   rvfi_rs1_addr;
  reg_addr_t   rvfi_rs2_addr;
  word_t       rvfi_rs1_rdata;
  word_t       rvfi_rs2_rdata;
  reg_addr_t   rvfi_rd_addr;
  word_t       rvfi_rd_wdata;
  word_t       rvfi_pc_rdata;
  word_t       rvfi_pc_wdata;
  word_t       rvfi_mem_addr;
  logic [3:0]  rvfi_mem_rmask;
  logic [3:0]  rvfi_mem_wmask;
  word_t       rvfi_mem_rdata;
  word_t       rvfi_mem_wdata;

  xu_unit_e    xu_unit;
  logic        xu_req_valid;
  xu_op_t      xu_req_op;
  rm_t         xu_req_rm;
  word_t       xu_req_a;
  word_t       xu_req_b;
  logic        xu_rsp_ready;
  logic        xu_kill;

  csr_addr_t   csr_addr;
  logic        commit;
  logic        csr_we;
  csr_addr_t   csr_waddr;
  word_t       csr_wdata;
  logic [4:0]  fflags;

  core_pipeline u_dut (
    .clk_i            (clk_i),
    .rst_i            (rst_i),
    .imem_req_o       (imem_req),
    .imem_addr_o      (imem_addr),
    .imem_rdata_i     (imem_rdata_i),
    .dmem_req_o       (dmem_req),
    .dmem_we_o        (dmem_we),
    .dmem_be_o        (dmem_be),
    .dmem_addr_o      (dmem_addr),
    .dmem_wdata_o     (dmem_wdata),
    .dmem_rdata_i     (dmem_rdata_i),
    .trap_o           (trap),
    .trap_intr_o      (trap_intr),
    .mret_o           (mret),
    .mret_target_i    (mret_target_i),
    .irq_i            (irq_i),
    .trap_cause_o     (trap_cause),
    .trap_pc_o        (trap_pc),
    .trap_tval_o      (trap_tval),
    .trap_vector_i    (trap_vector_i),
    .csr_addr_o       (csr_addr),
    .csr_rdata_i      (csr_rdata_i),
    .commit_o         (commit),
    .csr_we_o         (csr_we),
    .csr_waddr_o      (csr_waddr),
    .csr_wdata_o      (csr_wdata),
    .fflags_o         (fflags),
    .frm_i            (frm_i),
    .xu_unit_o        (xu_unit),
    .xu_req_valid_o   (xu_req_valid),
    .xu_req_ready_i   (xu_req_ready_i),
    .xu_req_op_o      (xu_req_op),
    .xu_req_rm_o      (xu_req_rm),
    .xu_req_a_o       (xu_req_a),
    .xu_req_b_o       (xu_req_b),
    .xu_rsp_valid_i   (xu_rsp_valid_i),
    .xu_rsp_ready_o   (xu_rsp_ready),
    .xu_rsp_data_i    (xu_rsp_data_i),
    .xu_rsp_flags_i   (xu_rsp_flags_i),
    .xu_kill_o        (xu_kill),
    .rvfi_valid_o     (rvfi_valid),
    .rvfi_order_o     (rvfi_order),
    .rvfi_insn_o      (rvfi_insn),
    .rvfi_trap_o      (rvfi_trap),
    .rvfi_halt_o      (rvfi_halt),
    .rvfi_intr_o      (rvfi_intr),
    .rvfi_mode_o      (rvfi_mode),
    .rvfi_ixl_o       (rvfi_ixl),
    .rvfi_rs1_addr_o  (rvfi_rs1_addr),
    .rvfi_rs2_addr_o  (rvfi_rs2_addr),
    .rvfi_rs1_rdata_o (rvfi_rs1_rdata),
    .rvfi_rs2_rdata_o (rvfi_rs2_rdata),
    .rvfi_rd_addr_o   (rvfi_rd_addr),
    .rvfi_rd_wdata_o  (rvfi_rd_wdata),
    .rvfi_pc_rdata_o  (rvfi_pc_rdata),
    .rvfi_pc_wdata_o  (rvfi_pc_wdata),
    .rvfi_mem_addr_o  (rvfi_mem_addr),
    .rvfi_mem_rmask_o (rvfi_mem_rmask),
    .rvfi_mem_wmask_o (rvfi_mem_wmask),
    .rvfi_mem_rdata_o (rvfi_mem_rdata),
    .rvfi_mem_wdata_o (rvfi_mem_wdata)
  );

  // A5 (assumed) and the core rules C1-C9 (asserted)
  logic       f_xu_outstanding;
  logic [7:0] f_xu_age;

  xu_port_props #(
    .ROLE      (1'b1),                      // ROLE_CORE
    .OP_W      (XU_OP_W),
    .OP_MASK   (32'h0000_00FF),             // mul_op_e, div_op_e, Xtrig funct7[2:0] (P9: per unit)
    .L_MAX     (L_MAX),
    .CHECK_X7  (1'b0),
    .READY_MAX (READY_MAX),
    .INT_UNIT  (1'b0)
  ) u_xu_props (
    .clk_i         (clk_i),
    .rst_i         (rst_i),
    .req_valid     (xu_req_valid),
    .req_ready     (xu_req_ready_i),
    .req_op        (xu_req_op),
    .req_rm        (xu_req_rm),
    .req_a         (xu_req_a),
    .req_b         (xu_req_b),
    .rsp_valid     (xu_rsp_valid_i),
    .rsp_ready     (xu_rsp_ready),
    .rsp_data      (xu_rsp_data_i),
    .rsp_flags     (xu_rsp_flags_i),
    .kill          (xu_kill),
    .f_outstanding (f_xu_outstanding),
    .f_age         (f_xu_age)
  );

`ifdef FORMAL
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;

  // ---- Assumptions --------------------------------------------------------------------

  always @(posedge clk_i) begin
    if (!f_past_valid) assume (rst_i);                                  // A1
    if (f_past_valid) begin
      if (!$past(imem_req)) assume (imem_rdata_i == $past(imem_rdata_i));  // A2
      if ($past(imem_req) && $past(imem_addr) == f_addr) assume (imem_rdata_i == f_word);
      assume (f_reg == $past(f_reg));                                    // A3
      assume (f_addr == $past(f_addr));
      assume (f_word == $past(f_word));
    end
  end

  always_comb begin
    assume (f_reg != '0);                                                // A3
    assume (trap_vector_i[1:0] == 2'b00);                                // A4
    assume (mret_target_i[1:0] == 2'b00);
  end

  // ---- Retirement history ---------------------------------------------------------------

  logic        f_retired;      // at least one instruction has retired
  word_t       f_next_pc;      // pc_wdata of the last retirement
  logic [63:0] f_count;        // retirements so far
  logic        f_known;        // f_val holds the architectural value of f_reg
  word_t       f_val;
  logic [3:0]  f_gap;          // cycles since the last retirement (or reset)
  logic        f_trap_q;       // trap_o in the previous cycle
  word_t       f_trap_pc_q;
  exc_cause_e  f_cause_q;
  word_t       f_tval_q;
  logic        f_last_trap;    // the last retirement trapped
  logic        f_exc;          // an exception is taken (trap_o, not an interrupt)
  logic        f_intr_pending; // an interrupt was taken since the last retirement
  word_t       f_intr_vec;     // ... and its trap vector
  logic [3:0]  f_since_intr;   // cycles since it was taken
  logic        f_dmem_q;       // a data-memory request in the previous cycle
  logic        f_dmem_we_q;
  logic [3:0]  f_dmem_be_q;
  word_t       f_dmem_addr_q;
  word_t       f_dmem_wdata_q;

  logic        f_rd1;
  logic        f_rd2;
  word_t       f_read_val;

  assign f_exc      = trap && !trap_intr;
  assign f_rd1      = rvfi_valid && rvfi_rs1_addr == f_reg;
  assign f_rd2      = rvfi_valid && rvfi_rs2_addr == f_reg;
  assign f_read_val = f_rd1 ? rvfi_rs1_rdata : rvfi_rs2_rdata;

  always @(posedge clk_i) begin
    if (rst_i) begin
      f_retired <= 1'b0;
      f_count   <= '0;
      f_known   <= 1'b0;
      f_gap     <= '0;
      f_trap_q  <= 1'b0;
      f_dmem_q  <= 1'b0;
      f_last_trap <= 1'b0;
      f_intr_pending <= 1'b0;
    end else begin
      f_trap_q       <= f_exc;
      if (trap_intr) begin
        f_intr_pending <= 1'b1;
        f_intr_vec     <= trap_vector_i;
        f_since_intr   <= 4'd1;
      end else if (rvfi_valid) begin
        f_intr_pending <= 1'b0;
      end else if (f_since_intr != 4'hF) begin
        f_since_intr   <= f_since_intr + 4'd1;
      end
      f_trap_pc_q    <= trap_pc;
      f_cause_q      <= trap_cause;
      f_tval_q       <= trap_tval;
      f_dmem_q       <= dmem_req;
      f_dmem_we_q    <= dmem_we;
      f_dmem_be_q    <= dmem_be;
      f_dmem_addr_q  <= dmem_addr;
      f_dmem_wdata_q <= dmem_wdata;
      if (rvfi_valid) begin
        f_retired <= 1'b1;
        f_next_pc <= rvfi_pc_wdata;
        f_count   <= f_count + 64'd1;
        f_gap     <= 4'd1;
        f_last_trap <= rvfi_trap;
        if (!f_known && (f_rd1 || f_rd2)) begin
          f_known <= 1'b1;
          f_val   <= f_read_val;
        end
        if (rvfi_rd_addr == f_reg) begin
          f_known <= 1'b1;
          f_val   <= rvfi_rd_wdata;
        end
      end else if (f_gap != 4'hF) begin
        f_gap <= f_gap + 4'd1;
      end
    end
  end

  // ---- Properties -------------------------------------------------------------------------

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      if (rvfi_valid) begin
        // P1 (P11 after an interrupt)
        if (f_intr_pending) begin
          assert (rvfi_pc_rdata == f_intr_vec);
          assert (f_since_intr >= 4'd5);
        end else if (f_retired) begin
          assert (rvfi_pc_rdata == f_next_pc);
        end
        // P2
        if (f_known && f_rd1) assert (rvfi_rs1_rdata == f_val);
        if (f_known && f_rd2) assert (rvfi_rs2_rdata == f_val);
        if (f_rd1 && f_rd2)   assert (rvfi_rs1_rdata == rvfi_rs2_rdata);
        // P3
        if (rvfi_pc_rdata == f_addr) assert (rvfi_insn == f_word);
        // P4
        assert (rvfi_order == f_count);
        if (rvfi_rd_addr == '0) assert (rvfi_rd_wdata == '0);
        if (rvfi_trap) begin
          assert (rvfi_rd_addr == '0);
          assert (rvfi_mem_rmask == 4'b0000 && rvfi_mem_wmask == 4'b0000);
        end
        // P6: the access RVFI reports is the one on the bus in the previous cycle
        assert ((rvfi_mem_rmask | rvfi_mem_wmask) == (f_dmem_q ? f_dmem_be_q : 4'b0000));
        if (f_dmem_q) begin
          assert (rvfi_mem_addr == f_dmem_addr_q);
          assert ((rvfi_mem_wmask != 4'b0000) == f_dmem_we_q);
          if (f_dmem_we_q) assert (rvfi_mem_wdata == f_dmem_wdata_q);
          if (!f_dmem_we_q) assert (rvfi_mem_rdata == dmem_rdata_i);
        end
        // P5, P11
        assert (rvfi_intr == (f_last_trap || f_intr_pending));
      end
      // P5
      assert ((rvfi_valid && rvfi_trap) == f_trap_q);
      if (f_trap_q) begin
        assert (rvfi_pc_rdata == f_trap_pc_q);
        unique case (f_cause_q)
          EXC_ILLEGAL_INSN: assert (f_tval_q == rvfi_insn);
          EXC_BREAKPOINT:   assert (f_tval_q == rvfi_pc_rdata);
          EXC_ECALL_M:      assert (f_tval_q == '0);
          EXC_INSN_MISALIGNED: assert (f_tval_q[1:0] != 2'b00);
          EXC_LOAD_MISALIGNED, EXC_STORE_MISALIGNED: assert (f_tval_q[0] || f_tval_q[1]);
          default:          assert (1'b0);
        endcase
      end
      // P6: a request is always followed by its (non-trapping) retirement
      if (f_dmem_q) assert (rvfi_valid && !rvfi_trap);
      // P7 (P11 after an interrupt)
      if (f_intr_pending) begin
        assert (f_since_intr <= 4'(5 + XU_MAX));
      end else if (f_retired) begin
        assert (f_gap <= 4'(4 + XU_MAX));
      end else begin
        assert (f_gap <= 4'(6 + XU_MAX));
      end
      // P8
      if (imem_req) assert (imem_addr[1:0] == 2'b00);
      // RVFI constants
      assert (rvfi_halt == 1'b0 && rvfi_mode == 2'd3 && rvfi_ixl == 2'd1);
    end
  end

  // P5: the trap port and the vector
  word_t f_vector_q;
  always @(posedge clk_i) f_vector_q <= trap_vector_i;

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i && f_trap_q) begin
      assert (rvfi_pc_wdata == f_vector_q);
    end
  end

  // ---- P9: xu plumbing ---------------------------------------------------------------------
  //
  // A record per request, in order: its operands, and its response once
  // accepted. An xu instruction retires two cycles after its response, and
  // the next one can make its request in the cycle after that response, so at
  // most two records are live.

  logic       f_is_m;          // the retiring instruction is an M instruction
  logic       f_is_xtrig;      // ... an Xtrig instruction (custom-0)
  logic       f_is_xu;         // ... either
  logic       f_m_retire;      // an xu instruction retires (no trap)
  xu_unit_e   f_exp_unit;      // its unit, operation and rounding mode
  xu_op_t     f_exp_op;
  logic       f_rm_static;     // ... rounding mode in funct3 (not DYN)
  logic       f_req_fire;
  logic       f_rsp_fire;
  logic [1:0] f_n;             // live records
  logic       f_has_rsp [2];
  word_t      f_rec_a   [2];
  word_t      f_rec_b   [2];
  word_t      f_rec_d   [2];
  logic [4:0] f_rec_f   [2];
  xu_unit_e   f_rec_u   [2];
  xu_op_t     f_rec_o   [2];
  rm_t        f_rec_r   [2];

  assign f_is_m      = rvfi_insn[6:0] == OPC_OP && rvfi_insn[31:25] == F7_MULDIV;
  assign f_is_xtrig  = rvfi_insn[6:0] == OPC_CUSTOM_0;
  assign f_is_xu     = f_is_m || f_is_xtrig;
  assign f_m_retire  = rvfi_valid && f_is_xu && !rvfi_trap;
  assign f_exp_unit  = f_is_xtrig ? XU_XTRIG : (rvfi_insn[14] ? XU_DIV : XU_MUL);
  assign f_exp_op    = f_is_xtrig ? xu_op_t'(rvfi_insn[27:25]) : xu_op_t'(rvfi_insn[13:12]);
  assign f_rm_static = rvfi_insn[14:12] != RM_DYN;
  assign f_req_fire = xu_req_valid && xu_req_ready_i;
  assign f_rsp_fire = xu_rsp_valid_i && xu_rsp_ready;

  // Records after this cycle's retirement (pop) and before its request (push).
  logic [1:0] f_n_pop;
  logic       f_newest;        // index of the newest record after the pop
  logic       f_has_pop [2];
  word_t      f_a_pop   [2];
  word_t      f_b_pop   [2];
  word_t      f_d_pop   [2];
  logic [4:0] f_f_pop   [2];
  xu_unit_e   f_u_pop   [2];
  xu_op_t     f_o_pop   [2];
  rm_t        f_r_pop   [2];

  always_comb begin
    f_n_pop      = f_n;
    f_has_pop[0] = f_has_rsp[0];
    f_has_pop[1] = f_has_rsp[1];
    f_a_pop[0]   = f_rec_a[0];
    f_a_pop[1]   = f_rec_a[1];
    f_b_pop[0]   = f_rec_b[0];
    f_b_pop[1]   = f_rec_b[1];
    f_d_pop[0]   = f_rec_d[0];
    f_d_pop[1]   = f_rec_d[1];
    f_f_pop[0]   = f_rec_f[0];
    f_f_pop[1]   = f_rec_f[1];
    f_u_pop[0]   = f_rec_u[0];
    f_u_pop[1]   = f_rec_u[1];
    f_o_pop[0]   = f_rec_o[0];
    f_o_pop[1]   = f_rec_o[1];
    f_r_pop[0]   = f_rec_r[0];
    f_r_pop[1]   = f_rec_r[1];
    if (f_m_retire && f_n != 2'd0) begin
      f_n_pop      = f_n - 2'd1;
      f_has_pop[0] = f_has_rsp[1];
      f_a_pop[0]   = f_rec_a[1];
      f_b_pop[0]   = f_rec_b[1];
      f_d_pop[0]   = f_rec_d[1];
      f_f_pop[0]   = f_rec_f[1];
      f_u_pop[0]   = f_rec_u[1];
      f_o_pop[0]   = f_rec_o[1];
      f_r_pop[0]   = f_rec_r[1];
      f_has_pop[1] = 1'b0;
    end
  end

  assign f_newest = (f_n_pop == 2'd2);

  always @(posedge clk_i) begin
    if (rst_i) begin
      f_n          <= 2'd0;
      f_has_rsp[0] <= 1'b0;
      f_has_rsp[1] <= 1'b0;
    end else begin
      f_n          <= f_n_pop;
      f_has_rsp[0] <= f_has_pop[0];
      f_has_rsp[1] <= f_has_pop[1];
      f_rec_a[0]   <= f_a_pop[0];
      f_rec_a[1]   <= f_a_pop[1];
      f_rec_b[0]   <= f_b_pop[0];
      f_rec_b[1]   <= f_b_pop[1];
      f_rec_d[0]   <= f_d_pop[0];
      f_rec_d[1]   <= f_d_pop[1];
      f_rec_f[0]   <= f_f_pop[0];
      f_rec_f[1]   <= f_f_pop[1];
      f_rec_u[0]   <= f_u_pop[0];
      f_rec_u[1]   <= f_u_pop[1];
      f_rec_o[0]   <= f_o_pop[0];
      f_rec_o[1]   <= f_o_pop[1];
      f_rec_r[0]   <= f_r_pop[0];
      f_rec_r[1]   <= f_r_pop[1];
      // The response belongs to the newest record (one operation in flight).
      if (f_rsp_fire && f_n_pop != 2'd0) begin
        f_has_rsp[f_newest] <= 1'b1;
        f_rec_d[f_newest]   <= xu_rsp_data_i;
        f_rec_f[f_newest]   <= xu_rsp_flags_i;
      end
      if (f_req_fire && f_n_pop != 2'd2) begin
        f_n                 <= f_n_pop + 2'd1;
        f_has_rsp[f_n_pop[0]] <= 1'b0;
        f_rec_a[f_n_pop[0]] <= xu_req_a;
        f_rec_b[f_n_pop[0]] <= xu_req_b;
        f_rec_u[f_n_pop[0]] <= xu_unit;
        f_rec_o[f_n_pop[0]] <= xu_req_op;
        f_rec_r[f_n_pop[0]] <= xu_req_rm;
      end
      // An interrupt squashes every instruction not yet committed: what is
      // left after this cycle's retirement will never retire.
      if (trap_intr) f_n <= 2'd0;
    end
  end

  // An interrupt never coincides with a request or a response: the victim's
  // flush kills the operation, and C7 holds req_valid and rsp_ready low.
  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i && trap_intr) begin
      assert (!f_req_fire && !f_rsp_fire);
    end
  end

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      if (xu_req_valid) assert (xu_unit == XU_MUL || xu_unit == XU_DIV || xu_unit == XU_XTRIG);
      if (f_req_fire) assert (f_n_pop != 2'd2);
      if (f_rsp_fire) assert (f_n_pop != 2'd0 && !f_has_pop[f_newest]);
      if (f_m_retire) begin
        assert (f_n != 2'd0 && f_has_rsp[0]);
        assert (rvfi_rs1_rdata == f_rec_a[0] && rvfi_rs2_rdata == f_rec_b[0]);
        if (rvfi_rd_addr != '0) assert (rvfi_rd_wdata == f_rec_d[0]);
        assert (f_rec_u[0] == f_exp_unit && f_rec_o[0] == f_exp_op);
        if (f_is_m) assert (f_rec_r[0] == RM_RNE);
        if (f_is_xtrig && f_rm_static) assert (f_rec_r[0] == rvfi_insn[14:12]);
      end
      // A record with its response is the next xu retirement: nothing else
      // retires before it except instructions already past EX.
      if (rvfi_valid && !f_m_retire) assert (!(f_n == 2'd2 && f_has_rsp[1]));
    end
  end

  // ---- P10: CSR plumbing -------------------------------------------------------------------

  logic       f_commit_q;      // commit port in the previous cycle
  logic       f_csr_we_q;
  csr_addr_t  f_csr_waddr_q;
  word_t      f_csr_wdata_q;
  logic [4:0] f_fflags_q;
  csr_addr_t  f_csr_addr_q [2];   // csr_addr_o one and two cycles ago
  word_t      f_csr_rdata_q [2];  // csr_rdata_i ...
  logic       f_commit_qq;        // commit_o two cycles ago
  logic       f_prev_csr_we;      // the last retirement was a CSR write

  logic       f_is_csr;        // the retiring instruction is a CSR instruction
  logic       f_csr_writes;    // ... that writes its CSR
  logic [2:0] f_funct3;
  word_t      f_uimm;
  word_t      f_old;           // its CSR's old value (rvfi_rd_wdata, when rd != x0)

  assign f_funct3     = rvfi_insn[14:12];
  assign f_is_csr     = rvfi_insn[6:0] == OPC_SYSTEM && f_funct3[1:0] != 2'b00;
  assign f_csr_writes = f_funct3[1:0] == 2'b01 || rvfi_insn[19:15] != 5'd0;
  assign f_uimm       = {27'd0, rvfi_insn[19:15]};
  assign f_old        = rvfi_rd_wdata;

  always @(posedge clk_i) begin
    f_commit_q    <= commit;
    f_csr_we_q    <= csr_we;
    f_csr_waddr_q <= csr_waddr;
    f_csr_wdata_q <= csr_wdata;
    f_fflags_q    <= fflags;
    f_commit_qq      <= f_commit_q;
    f_csr_addr_q[0]  <= csr_addr;
    f_csr_addr_q[1]  <= f_csr_addr_q[0];
    f_csr_rdata_q[0] <= csr_rdata_i;
    f_csr_rdata_q[1] <= f_csr_rdata_q[0];
    if (rst_i) begin
      f_prev_csr_we <= 1'b0;
    end else if (rvfi_valid) begin
      f_prev_csr_we <= f_csr_we_q;
    end
  end

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i && !$past(rst_i)) begin
      assert (f_commit_q == (rvfi_valid && !rvfi_trap));
      assert (f_csr_we_q == (rvfi_valid && !rvfi_trap && f_is_csr && f_csr_writes));
      if (f_csr_we_q) begin
        assert (f_csr_waddr_q == rvfi_insn[31:20]);
        unique case (f_funct3)
          3'b001: assert (f_csr_wdata_q == rvfi_rs1_rdata);
          3'b101: assert (f_csr_wdata_q == f_uimm);
          3'b010: if (rvfi_rd_addr != '0) assert (f_csr_wdata_q == (f_old | rvfi_rs1_rdata));
          3'b110: if (rvfi_rd_addr != '0) assert (f_csr_wdata_q == (f_old | f_uimm));
          3'b011: if (rvfi_rd_addr != '0) assert (f_csr_wdata_q == (f_old & ~rvfi_rs1_rdata));
          3'b111: if (rvfi_rd_addr != '0) assert (f_csr_wdata_q == (f_old & ~f_uimm));
          default: assert (1'b0);
        endcase
      end
      if (rvfi_valid && !rvfi_trap && f_is_csr && $past(f_past_valid, 2)
          && !$past(rst_i, 2)) begin
        assert (f_csr_addr_q[1] == rvfi_insn[31:20]);
        assert (!f_commit_qq);
        if (rvfi_rd_addr != '0) assert (rvfi_rd_wdata == f_csr_rdata_q[1]);
      end
      if (rvfi_valid && f_prev_csr_we) assert (f_gap >= 4'd3);
      if (f_commit_q && !f_m_retire) assert (f_fflags_q == 5'b00000);
      if (f_m_retire) assert (f_fflags_q == f_rec_f[0]);
    end
  end

  // ---- P11: interrupts and MRET -----------------------------------------------------------

  logic       f_mret_q;
  word_t      f_mret_target_q;
  logic [1:0] f_irq_run;       // consecutive cycles with irq_i and no interrupt taken

  always_comb begin
    if (f_intr_pending) assume (!irq_i);                                 // A7
  end

  always @(posedge clk_i) begin
    f_mret_q        <= mret;
    f_mret_target_q <= mret_target_i;
    if (rst_i || !irq_i || trap_intr) begin
      f_irq_run <= 2'd0;
    end else if (f_irq_run != 2'd3) begin
      f_irq_run <= f_irq_run + 2'd1;
    end
  end

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i && !$past(rst_i)) begin
      if (trap_intr) begin
        assert (irq_i && trap);
        assert (trap_pc == (rvfi_valid ? rvfi_pc_wdata : f_next_pc) || !(rvfi_valid || f_retired));
      end
      if (irq_i) assert (!commit);
      if (f_retired && !f_intr_pending) assert (f_irq_run <= 2'd2);
      if (f_intr_pending && f_since_intr < 4'd5) assert (!rvfi_valid);
      assert (f_mret_q == (rvfi_valid && !rvfi_trap && rvfi_insn == INSN_MRET));
      if (f_mret_q) assert (rvfi_pc_wdata == f_mret_target_q);
    end
  end

  // ---- Cover ----------------------------------------------------------------------------

  logic f_prev_m;
  logic f_prev_xtrig;
  logic f_prev_load, f_prev2_load;
  reg_addr_t f_prev_rd, f_prev2_rd;
  logic [1:0] f_since_write;  // retirements since f_reg was written (saturating)

  always @(posedge clk_i) begin
    if (rst_i) begin
      f_prev_load   <= 1'b0;
      f_prev2_load  <= 1'b0;
      f_since_write <= 2'd3;
    end else if (rvfi_valid) begin
      f_prev_load   <= rvfi_mem_rmask != 4'b0000;
      f_prev_m      <= f_is_m && !rvfi_trap;
      f_prev_xtrig  <= f_is_xtrig && !rvfi_trap;
      f_prev_rd     <= rvfi_rd_addr;
      f_prev2_load  <= f_prev_load;
      f_prev2_rd    <= f_prev_rd;
      if (rvfi_rd_addr == f_reg) begin
        f_since_write <= 2'd0;
      end else if (f_since_write != 2'd3) begin
        f_since_write <= f_since_write + 2'd1;
      end
    end
  end

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i) begin
      cover (xu_kill);                                                   // killed at issue
      cover (f_m_retire && f_is_xtrig && !f_rm_static);                  // Xtrig, DYN resolved
      cover (f_rd1 && f_since_write == 2'd0 && f_prev_xtrig);            // Xtrig result, distance 1
      cover (trap_intr && f_xu_outstanding);                             // interrupt kills an op in flight
      cover (trap_intr && rvfi_valid);                                   // older instruction retires as it is taken
      cover (f_xu_outstanding && f_xu_age == 8'(L_MAX) && xu_rsp_valid_i);  // latency L_MAX
    end
  end

  always @(posedge clk_i) begin
    if (f_past_valid && !rst_i && rvfi_valid) begin
      cover (f_prev_load && f_rd1 && f_prev_rd == f_reg && f_gap == 4'd3);  // load-use, 2 bubbles
      cover (f_prev2_load && f_rd1 && f_prev2_rd == f_reg && f_since_write == 2'd1
             && f_gap == 4'd2);                                           // load-use, 1 bubble
      cover (f_retired && f_gap == 4'd3);                                // after a taken transfer
      cover (rvfi_trap);
      cover (rvfi_intr && f_intr_pending);                               // handler after an interrupt
      cover (f_mret_q);                                                  // MRET retires
      cover (rvfi_mem_wmask != 4'b0000);
      cover (f_rd1 && f_since_write == 2'd0 && rvfi_rd_addr != f_reg);   // distance 1
      cover (f_rd2 && f_since_write == 2'd1);                            // distance 2
      cover (f_is_m && rvfi_rd_addr == f_reg && f_gap >= 4'd4);          // M after back-pressure
      cover (f_rd1 && f_since_write == 2'd0 && f_prev_m);                // M result, distance 1
      cover (f_is_csr && !rvfi_trap && f_prev_csr_we && f_gap == 4'd3
             && rvfi_rd_addr != '0);                                     // read right after a write
    end
  end
`endif

endmodule

`default_nettype wire
