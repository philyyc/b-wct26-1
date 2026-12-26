// CSR file of the core (task P2.4; architecture spec §5.4). Machine mode only.
//
// Read port (combinational): the CSR instruction in EX reads rd_addr_i. CSR
// instructions serialise (hazard_unit): one enters EX only when no older
// instruction is left in EX, so every older instruction has committed and the
// value read is architecturally current.
//
// Commit port: every change of CSR state happens at the commit point (MEM),
// in the cycle an instruction commits there without a trap:
//   - a CSR write (we_i, waddr_i, wdata_i; wdata_i is the full new value,
//     formed in MEM from the value read in EX and the operand, and masked
//     here to the writable fields);
//   - minstret counts the instruction (retire_i). An instruction that writes
//     minstret or minstreth does not count itself: the write takes precedence
//     over the increment, as the privileged spec requires;
//   - fflags accrues the instruction's exception flags (fflags_i, from its xu
//     response; P2.6 and Phase 3 are the sources).
// Nothing changes before an instruction commits, so an instruction squashed
// in EX or MEM (by a trap, and from P2.5 by an interrupt) has no effect.
//
// CSRs and fields (reads of other bits return 0; writes to them are ignored):
//   fflags  001   [4:0]  NV DZ OF UF NX
//   frm     002   [2:0]  any value can be written; an invalid one makes
//                        DYN-rounded instructions illegal (decoder, I5)
//   fcsr    003   [7:0]  {frm, fflags}
//   mstatus 300   MIE [3], MPIE [7]; MPP [12:11] reads 11 (only M-mode exists);
//                 FS reads 0 (Zfinx)
//   misa    301   read-only value: MXL = 1 (32-bit), I, M; writes ignored
//   mie     304   MTIE [7], MEIE [11]
//   mtvec   305   BASE [31:2]; MODE [1:0] reads 0 (direct mode only)
//   mstatush 310  reads 0
//   mcountinhibit 320  reads 0 (the counters always count)
//   mscratch 340  [31:0]
//   mepc    341   [31:2]; bits [1:0] read 0 (IALIGN = 32)
//   mcause  342   [31:0] (WLRL: holds what is written)
//   mtval   343   [31:0]
//   mip     344   MTIP [7], MEIP [11]: read-only, from the interrupt inputs
//                 (P2.5; 0 until then)
//   mcycle(h)   B00/B80, minstret(h) B02/B82: 64-bit counters. mcycle counts
//                 every clock cycle after reset, minstret every instruction
//                 that commits
//   cycle(h), instret(h) C00/C80, C02/C82: read-only shadows of the above
//   mhpmcounter3-31(h), mhpmevent3-31, hpmcounter3-31(h): read 0
//   mvendorid, marchid, mimpid, mhartid, mconfigptr F11-F15: read 0
// The address map and the legality rules are in core_pkg (csr_exists,
// csr_access_legal); ID raises illegal-instruction for any other access, so
// this unit never sees one.
//
// Not implemented: the time CSRs (no mtime in the core; Zicntr's time and
// timeh trap), vectored mtvec, and U-mode CSRs (no U-mode).

`default_nettype none

module csr_unit
  import core_pkg::*;
(
  input  logic       clk_i,
  input  logic       rst_i,

  // Read (CSR instruction in EX)
  input  csr_addr_t  rd_addr_i,
  output word_t      rd_data_o,

  // Commit (instruction in MEM, committing without a trap)
  input  logic       we_i,
  input  csr_addr_t  waddr_i,
  input  word_t      wdata_i,
  input  logic       retire_i,
  input  logic [4:0] fflags_i,

  // To the pipeline
  output rm_t        frm_o
);

  localparam word_t MISA_VALUE = (32'(1) << 30)    // MXL = 1: XLEN = 32
                               | (32'(1) << 8)     // I
                               | (32'(1) << 12);   // M

  // ---- State --------------------------------------------------------------------

  logic [4:0]  fflags_q;
  rm_t         frm_q;
  logic        mie_q;          // mstatus.MIE
  logic        mpie_q;         // mstatus.MPIE
  logic        mtie_q;         // mie.MTIE
  logic        meie_q;         // mie.MEIE
  logic [29:0] mtvec_q;        // mtvec.BASE
  word_t       mscratch_q;
  logic [29:0] mepc_q;
  word_t       mcause_q;
  word_t       mtval_q;
  logic [63:0] mcycle_q;
  logic [63:0] minstret_q;

  word_t       mstatus;
  word_t       mie;
  word_t       mip;

  assign mstatus = (32'(mpie_q) << MSTATUS_MPIE) | (32'(mie_q) << MSTATUS_MIE)
                 | (32'(2'b11) << 11);
  assign mie     = (32'(meie_q) << IRQ_MEI) | (32'(mtie_q) << IRQ_MTI);
  assign mip     = '0;

  // ---- Read ---------------------------------------------------------------------

  always_comb begin
    unique case (rd_addr_i)
      CSR_FFLAGS:                  rd_data_o = 32'(fflags_q);
      CSR_FRM:                     rd_data_o = 32'(frm_q);
      CSR_FCSR:                    rd_data_o = 32'({frm_q, fflags_q});
      CSR_MSTATUS:                 rd_data_o = mstatus;
      CSR_MISA:                    rd_data_o = MISA_VALUE;
      CSR_MIE:                     rd_data_o = mie;
      CSR_MTVEC:                   rd_data_o = {mtvec_q, 2'b00};
      CSR_MSCRATCH:                rd_data_o = mscratch_q;
      CSR_MEPC:                    rd_data_o = {mepc_q, 2'b00};
      CSR_MCAUSE:                  rd_data_o = mcause_q;
      CSR_MTVAL:                   rd_data_o = mtval_q;
      CSR_MIP:                     rd_data_o = mip;
      CSR_MCYCLE,   CSR_CYCLE:     rd_data_o = mcycle_q[31:0];
      CSR_MCYCLEH,  CSR_CYCLEH:    rd_data_o = mcycle_q[63:32];
      CSR_MINSTRET, CSR_INSTRET:   rd_data_o = minstret_q[31:0];
      CSR_MINSTRETH, CSR_INSTRETH: rd_data_o = minstret_q[63:32];
      default:                     rd_data_o = '0;   // the read-zero CSRs
    endcase
  end

  // ---- Write --------------------------------------------------------------------

  // Control state: reset. mstatus.MIE = 0 after reset (privileged spec §3.4);
  // MPIE is reset too so that mstatus reads a defined value. The other CSRs
  // are not reset: software writes them before use, as the spec allows.
  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      mie_q    <= 1'b0;
      mpie_q   <= 1'b0;
      mtie_q   <= 1'b0;
      meie_q   <= 1'b0;
      fflags_q <= '0;
      frm_q    <= RM_RNE;
    end else begin
      fflags_q <= fflags_q | fflags_i;
      if (we_i) begin
        unique case (waddr_i)
          CSR_FFLAGS:  fflags_q <= wdata_i[4:0];
          CSR_FRM:     frm_q    <= wdata_i[2:0];
          CSR_FCSR: begin
            fflags_q <= wdata_i[4:0];
            frm_q    <= wdata_i[7:5];
          end
          CSR_MSTATUS: begin
            mie_q  <= wdata_i[MSTATUS_MIE];
            mpie_q <= wdata_i[MSTATUS_MPIE];
          end
          CSR_MIE: begin
            mtie_q <= wdata_i[IRQ_MTI];
            meie_q <= wdata_i[IRQ_MEI];
          end
          default: ;
        endcase
      end
    end
  end

  always_ff @(posedge clk_i) begin
    if (we_i) begin
      unique case (waddr_i)
        CSR_MTVEC:    mtvec_q    <= wdata_i[31:2];
        CSR_MSCRATCH: mscratch_q <= wdata_i;
        CSR_MEPC:     mepc_q     <= wdata_i[31:2];
        CSR_MCAUSE:   mcause_q   <= wdata_i;
        CSR_MTVAL:    mtval_q    <= wdata_i;
        default: ;
      endcase
    end
  end

  // ---- Counters -------------------------------------------------------------------

  // A write to either half replaces that half of the current value; the
  // counter does not also count in that cycle.
  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      mcycle_q   <= '0;
      minstret_q <= '0;
    end else begin
      if (we_i && waddr_i == CSR_MCYCLE) begin
        mcycle_q[31:0] <= wdata_i;
      end else if (we_i && waddr_i == CSR_MCYCLEH) begin
        mcycle_q[63:32] <= wdata_i;
      end else begin
        mcycle_q <= mcycle_q + 64'd1;
      end
      if (we_i && waddr_i == CSR_MINSTRET) begin
        minstret_q[31:0] <= wdata_i;
      end else if (we_i && waddr_i == CSR_MINSTRETH) begin
        minstret_q[63:32] <= wdata_i;
      end else if (retire_i) begin
        minstret_q <= minstret_q + 64'd1;
      end
    end
  end

  assign frm_o = frm_q;

endmodule

`default_nettype wire
