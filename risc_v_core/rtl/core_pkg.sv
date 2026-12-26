// Types, encodings and constants of the RV32IM + Zicsr core (tasks P2.1-P2.4).
//
// Shared by the decoder, register file, ALU, branch unit and the pipeline
// (pipeline-register payloads at the end). Where an RISC-V instruction field
// already encodes a choice, the enum below reuses that encoding, so a waveform
// shows the same bits as the
// instruction and the decoder needs no translation tables:
//   alu_op_e   = {funct7[5], funct3} of OP / OP-IMM
//   cmp_op_e   = funct3 of BRANCH
//   mem_size_e = funct3[1:0] of LOAD / STORE
//   csr_op_e   = funct3[1:0] of SYSTEM (CSR forms)
//   mul_op_e, div_op_e = funct3[1:0] of the M-extension instructions
//   xu_op for Xtrig = funct7[2:0] (doc/coprocessor_interface.md §2.3)

package core_pkg;

  // ---- Sizes ------------------------------------------------------------------

  localparam int unsigned XLEN       = 32;
  localparam int unsigned NUM_REGS   = 32;
  localparam int unsigned REG_ADDR_W = $clog2(NUM_REGS);
  localparam int unsigned CSR_ADDR_W = 12;
  // Width of the operation code on the xu port: 3 for Xtrig, 5 for the FPU.
  localparam int unsigned XU_OP_W    = 5;

  typedef logic [XLEN-1:0]       word_t;
  typedef logic [REG_ADDR_W-1:0] reg_addr_t;
  typedef logic [CSR_ADDR_W-1:0] csr_addr_t;
  typedef logic [XU_OP_W-1:0]    xu_op_t;
  typedef logic [2:0]            rm_t;

  // ---- Major opcodes (inst[6:0]) ----------------------------------------------

  localparam logic [6:0] OPC_LOAD     = 7'b000_0011;
  localparam logic [6:0] OPC_CUSTOM_0 = 7'b000_1011;  // Xtrig
  localparam logic [6:0] OPC_MISC_MEM = 7'b000_1111;
  localparam logic [6:0] OPC_OP_IMM   = 7'b001_0011;
  localparam logic [6:0] OPC_AUIPC    = 7'b001_0111;
  localparam logic [6:0] OPC_STORE    = 7'b010_0011;
  localparam logic [6:0] OPC_OP       = 7'b011_0011;
  localparam logic [6:0] OPC_LUI      = 7'b011_0111;
  localparam logic [6:0] OPC_BRANCH   = 7'b110_0011;
  localparam logic [6:0] OPC_JALR     = 7'b110_0111;
  localparam logic [6:0] OPC_JAL      = 7'b110_1111;
  localparam logic [6:0] OPC_SYSTEM   = 7'b111_0011;

  // funct7 values of OP
  localparam logic [6:0] F7_BASE   = 7'b000_0000;
  localparam logic [6:0] F7_ALT    = 7'b010_0000;  // SUB, SRA, SRAI
  localparam logic [6:0] F7_MULDIV = 7'b000_0001;

  // SYSTEM instructions that are matched as whole words
  localparam word_t INSN_ECALL  = 32'h0000_0073;
  localparam word_t INSN_EBREAK = 32'h0010_0073;
  localparam word_t INSN_MRET   = 32'h3020_0073;
  localparam word_t INSN_WFI    = 32'h1050_0073;

  // ---- Execute-stage controls -------------------------------------------------

  // ALU operation, encoded {funct7[5], funct3}.
  typedef enum logic [3:0] {
    ALU_ADD  = 4'b0_000,
    ALU_SLL  = 4'b0_001,
    ALU_SLT  = 4'b0_010,
    ALU_SLTU = 4'b0_011,
    ALU_XOR  = 4'b0_100,
    ALU_SRL  = 4'b0_101,
    ALU_OR   = 4'b0_110,
    ALU_AND  = 4'b0_111,
    ALU_SUB  = 4'b1_000,
    ALU_SRA  = 4'b1_101
  } alu_op_e;

  // ALU operand sources. Loads and stores use the ALU for the address
  // (rs1 + imm); JAL and JALR use it for the link value (pc + 4).
  typedef enum logic [1:0] {
    OPA_RS1  = 2'd0,
    OPA_PC   = 2'd1,
    OPA_ZERO = 2'd2
  } op_a_sel_e;

  typedef enum logic [1:0] {
    OPB_RS2  = 2'd0,
    OPB_IMM  = 2'd1,
    OPB_FOUR = 2'd2
  } op_b_sel_e;

  // Source of the value written to rd.
  typedef enum logic [1:0] {
    RES_ALU  = 2'd0,
    RES_LOAD = 2'd1,
    RES_CSR  = 2'd2,
    RES_XU   = 2'd3
  } result_sel_e;

  // Branch comparison, encoded as funct3 of BRANCH.
  // funct3[2] selects less-than (1) or equal (0), funct3[1] unsigned,
  // funct3[0] inverts the outcome.
  typedef enum logic [2:0] {
    BR_EQ  = 3'b000,
    BR_NE  = 3'b001,
    BR_LT  = 3'b100,
    BR_GE  = 3'b101,
    BR_LTU = 3'b110,
    BR_GEU = 3'b111
  } cmp_op_e;

  typedef enum logic [1:0] {
    MEM_B = 2'b00,
    MEM_H = 2'b01,
    MEM_W = 2'b10
  } mem_size_e;

  // CSR operation, encoded as funct3[1:0]. CSR_NONE marks a non-CSR instruction.
  typedef enum logic [1:0] {
    CSR_NONE = 2'b00,
    CSR_RW   = 2'b01,
    CSR_RS   = 2'b10,
    CSR_RC   = 2'b11
  } csr_op_e;

  // ---- Execution units on the xu port (doc/coprocessor_interface.md) --------

  typedef enum logic [2:0] {
    XU_NONE  = 3'd0,
    XU_MUL   = 3'd1,
    XU_DIV   = 3'd2,
    XU_FPU   = 3'd3,   // Zfinx, decoded from Phase 3 (P3.6)
    XU_XTRIG = 3'd4
  } xu_unit_e;

  typedef enum logic [1:0] {
    MUL_MUL    = 2'b00,
    MUL_MULH   = 2'b01,
    MUL_MULHSU = 2'b10,
    MUL_MULHU  = 2'b11
  } mul_op_e;

  typedef enum logic [1:0] {
    DIV_DIV  = 2'b00,
    DIV_DIVU = 2'b01,
    DIV_REM  = 2'b10,
    DIV_REMU = 2'b11
  } div_op_e;

  // ---- Rounding modes (F-extension encoding) -----------------------------------

  localparam rm_t RM_RNE = 3'b000;
  localparam rm_t RM_RTZ = 3'b001;
  localparam rm_t RM_RDN = 3'b010;
  localparam rm_t RM_RUP = 3'b011;
  localparam rm_t RM_RMM = 3'b100;
  localparam rm_t RM_DYN = 3'b111;

  // A static rounding mode an instruction may name: RNE..RMM or DYN.
  function automatic logic rm_field_valid(rm_t rm);
    return (rm <= RM_RMM) || (rm == RM_DYN);
  endfunction

  // A rounding mode that can be used to round: RNE..RMM (frm must hold one).
  function automatic logic rm_resolved_valid(rm_t rm);
    return rm <= RM_RMM;
  endfunction

  // ---- Xtrig (doc/xtrig_isa_spec.md §2) ----------------------------------------

  // funct7 = 0000_nnn selects operation nnn; 011 is reserved.
  localparam logic [2:0] XTRIG_SIN      = 3'b000;
  localparam logic [2:0] XTRIG_COS      = 3'b001;
  localparam logic [2:0] XTRIG_TAN      = 3'b010;
  localparam logic [2:0] XTRIG_RESERVED = 3'b011;
  localparam logic [2:0] XTRIG_ATAN     = 3'b100;
  localparam logic [2:0] XTRIG_ATAN2    = 3'b101;
  localparam logic [2:0] XTRIG_ASIN     = 3'b110;
  localparam logic [2:0] XTRIG_ACOS     = 3'b111;

  // Every operation of the ISA spec (bit n = funct7 0000_nnn). Bit 3 is reserved.
  localparam logic [7:0] XTRIG_OP_MASK_ALL = 8'b1111_0111;

  // ---- Decoded instruction ----------------------------------------------------

  // Output of the decoder. When `illegal` is set, every field that causes an
  // effect (rd_we, mem_*, branch/jal/jalr, csr*, the system flags and xu_unit)
  // is cleared, so an illegal instruction only carries its trap marker.
  //
  // cocotb sees this struct as one vector with `illegal` in the most
  // significant bit; risc_v_core/tb/rv32_ref.py mirrors the field order.
  typedef struct packed {
    logic        illegal;      // trap: illegal instruction (mcause 2)

    // Register fields, as encoded (rs1/rs2/rd even when unused)
    reg_addr_t   rd;
    reg_addr_t   rs1;
    reg_addr_t   rs2;
    logic        rd_we;        // writes rd; never set for rd = x0
    logic        rs1_used;     // reads rs1 (for hazard detection)
    logic        rs2_used;     // reads rs2

    // Immediate, sign- or zero-extended per format; 0 when the format has none.
    // For CSRxxI it is the zero-extended uimm (rs1 field).
    word_t       imm;

    // ALU
    op_a_sel_e   op_a_sel;
    op_b_sel_e   op_b_sel;
    alu_op_e     alu_op;
    result_sel_e result_sel;

    // Control transfer
    logic        branch;       // conditional branch, compare with cmp_op
    logic        jal;
    logic        jalr;
    cmp_op_e     cmp_op;

    // Memory
    logic        mem_read;
    logic        mem_write;
    mem_size_e   mem_size;
    logic        mem_unsigned; // LBU, LHU

    // Zicsr. Legality of the address and of a write to a read-only CSR is
    // checked by the CSR unit (P2.4), from csr_addr and csr_write.
    logic        csr;          // any CSR instruction
    logic        csr_read;     // reads the CSR (CSRRW/I with rd = x0 does not)
    logic        csr_write;    // writes the CSR (CSRRS/C[I] with rs1/uimm = 0 do not)
    csr_op_e     csr_op;
    logic        csr_use_imm;  // write operand is imm (uimm), not rs1
    csr_addr_t   csr_addr;

    // System
    logic        fence;        // FENCE (no-op on this single-hart, cacheless core)
    logic        ecall;
    logic        ebreak;
    logic        mret;
    logic        wfi;

    // Multi-cycle execution unit (xu port)
    xu_unit_e    xu_unit;
    xu_op_t      xu_op;        // mul_op_e / div_op_e / Xtrig funct7[2:0], zero-extended
    rm_t         xu_rm;        // resolved rounding mode (never DYN); 0 for integer units
  } decoded_t;

  // ---- CSRs (task P2.4; privileged spec, Zicsr, Zfinx) --------------------------
  //
  // Machine mode only. The implemented CSRs and their fields are described in
  // csr_unit.sv; this list is the address map, used by ID for legality (an
  // access to any other address, or a write to a read-only one, raises
  // illegal-instruction) and by csr_unit for reads and writes.

  localparam csr_addr_t CSR_FFLAGS     = 12'h001;
  localparam csr_addr_t CSR_FRM        = 12'h002;
  localparam csr_addr_t CSR_FCSR       = 12'h003;
  localparam csr_addr_t CSR_MSTATUS    = 12'h300;
  localparam csr_addr_t CSR_MISA       = 12'h301;
  localparam csr_addr_t CSR_MIE        = 12'h304;
  localparam csr_addr_t CSR_MTVEC      = 12'h305;
  localparam csr_addr_t CSR_MSTATUSH   = 12'h310;
  localparam csr_addr_t CSR_MCOUNTINHIBIT = 12'h320;
  localparam csr_addr_t CSR_MSCRATCH   = 12'h340;
  localparam csr_addr_t CSR_MEPC       = 12'h341;
  localparam csr_addr_t CSR_MCAUSE     = 12'h342;
  localparam csr_addr_t CSR_MTVAL      = 12'h343;
  localparam csr_addr_t CSR_MIP        = 12'h344;
  localparam csr_addr_t CSR_MCYCLE     = 12'hB00;
  localparam csr_addr_t CSR_MINSTRET   = 12'hB02;
  localparam csr_addr_t CSR_MCYCLEH    = 12'hB80;
  localparam csr_addr_t CSR_MINSTRETH  = 12'hB82;
  localparam csr_addr_t CSR_CYCLE      = 12'hC00;
  localparam csr_addr_t CSR_INSTRET    = 12'hC02;
  localparam csr_addr_t CSR_CYCLEH     = 12'hC80;
  localparam csr_addr_t CSR_INSTRETH   = 12'hC82;
  localparam csr_addr_t CSR_MVENDORID  = 12'hF11;
  localparam csr_addr_t CSR_MARCHID    = 12'hF12;
  localparam csr_addr_t CSR_MIMPID     = 12'hF13;
  localparam csr_addr_t CSR_MHARTID    = 12'hF14;
  localparam csr_addr_t CSR_MCONFIGPTR = 12'hF15;

  // The hardware performance counters 3-31, their event selectors and their
  // user-mode shadows: required by the privileged spec, implemented as
  // read-only zero (writes to the machine-mode ones are ignored).
  function automatic logic csr_is_hpm(csr_addr_t a);
    logic [4:0] n;
    n = a[4:0];
    if (n < 5'd3) return 1'b0;
    return (a[11:5] == 7'h58)      // mhpmcounter3-31     B03-B1F
        || (a[11:5] == 7'h5C)      // mhpmcounter3h-31h   B83-B9F
        || (a[11:5] == 7'h19)      // mhpmevent3-31       323-33F
        || (a[11:5] == 7'h60)      // hpmcounter3-31      C03-C1F
        || (a[11:5] == 7'h64);     // hpmcounter3h-31h    C83-C9F
  endfunction

  function automatic logic csr_exists(csr_addr_t a);
    unique case (a)
      CSR_FFLAGS, CSR_FRM, CSR_FCSR,
      CSR_MSTATUS, CSR_MISA, CSR_MIE, CSR_MTVEC, CSR_MSTATUSH, CSR_MCOUNTINHIBIT,
      CSR_MSCRATCH, CSR_MEPC, CSR_MCAUSE, CSR_MTVAL, CSR_MIP,
      CSR_MCYCLE, CSR_MINSTRET, CSR_MCYCLEH, CSR_MINSTRETH,
      CSR_CYCLE, CSR_INSTRET, CSR_CYCLEH, CSR_INSTRETH,
      CSR_MVENDORID, CSR_MARCHID, CSR_MIMPID, CSR_MHARTID, CSR_MCONFIGPTR: return 1'b1;
      default: return csr_is_hpm(a);
    endcase
  endfunction

  // A CSR instruction is legal when its CSR exists and, if it writes, the CSR
  // is writable: address bits [11:10] = 11 mark a read-only CSR (privileged
  // spec §2.1). CSRRS/CSRRC with rs1 = x0 and the immediate forms with
  // uimm = 0 do not write, so they may read a read-only CSR.
  function automatic logic csr_access_legal(csr_addr_t a, logic write);
    return csr_exists(a) && !(write && a[11:10] == 2'b11);
  endfunction

  // mstatus fields (machine mode only: MPP is always M)
  localparam int unsigned MSTATUS_MIE  = 3;
  localparam int unsigned MSTATUS_MPIE = 7;

  // mie / mip bits: machine timer and external interrupts
  localparam int unsigned IRQ_MTI = 7;
  localparam int unsigned IRQ_MEI = 11;

  // ---- Exceptions (privileged spec, mcause exception codes) ---------------------

  // The pipeline records an exception with its instruction and takes it when
  // the instruction reaches the commit point, MEM (architecture spec §5.5).
  // Access faults (codes 1, 5, 7) are added with the SoC memory map (P2.5/P5.1).
  typedef enum logic [3:0] {
    EXC_INSN_MISALIGNED  = 4'd0,
    EXC_ILLEGAL_INSN     = 4'd2,
    EXC_BREAKPOINT       = 4'd3,
    EXC_LOAD_MISALIGNED  = 4'd4,
    EXC_STORE_MISALIGNED = 4'd6,
    EXC_ECALL_M          = 4'd11
  } exc_cause_e;

  typedef struct packed {
    logic       valid;
    exc_cause_e cause;
    word_t      tval;          // value for mtval: instruction, PC or address
  } exc_t;

  // ---- Pipeline control (task P2.2) ---------------------------------------------

  // Source of an EX operand: the value read in ID, or a newer result forwarded
  // from the instruction in MEM or in WB. Chosen in ID (forward_unit) and
  // registered in ID/EX.
  typedef enum logic [1:0] {
    FWD_ID  = 2'd0,
    FWD_MEM = 2'd1,
    FWD_WB  = 2'd2
  } fwd_sel_e;

  // Next fetch address: sequential, a taken branch or jump in EX, a trap
  // (exception or interrupt) taken at the commit point, or the return address
  // of an MRET committing in MEM (P2.5).
  typedef enum logic [1:0] {
    PC_SEQ    = 2'd0,
    PC_BRANCH = 2'd1,
    PC_TRAP   = 2'd2,
    PC_MRET   = 2'd3
  } pc_sel_e;

  // ---- Pipeline-register payloads -------------------------------------------------
  //
  // Each pipeline register is a valid bit (control state, reset) and one of
  // these payloads (datapath, not reset, loaded only when a valid instruction
  // enters the stage). Every field below is qualified by its valid bit.
  // An instruction with exc.valid set has rd_we, mem_read, mem_write, branch,
  // jal and jalr cleared, and xu_unit = XU_NONE, so it causes no effect
  // besides its trap.

  // ID -> EX
  typedef struct packed {
    word_t      pc;
    fwd_sel_e   fwd_rs1;       // where EX takes each source from (forward_unit)
    fwd_sel_e   fwd_rs2;
    word_t      rs1_val;       // register-file value read in ID, before forwarding
    word_t      rs2_val;
    reg_addr_t  rd;
    logic       rd_we;
    word_t      imm;
    op_a_sel_e  op_a_sel;
    op_b_sel_e  op_b_sel;
    alu_op_e    alu_op;
    logic       branch;
    logic       jal;
    logic       jalr;
    cmp_op_e    cmp_op;
    logic       mem_read;
    logic       mem_write;
    mem_size_e  mem_size;
    logic       mem_unsigned;
    xu_unit_e   xu_unit;       // multi-cycle unit on the xu port (P2.3); XU_NONE otherwise
    xu_op_t     xu_op;
    rm_t        xu_rm;
    logic       csr;           // CSR instruction (P2.4): rd takes the CSR's old value
    logic       csr_write;     // it writes the CSR
    csr_op_e    csr_op;
    logic       csr_use_imm;   // write operand is imm (uimm), not rs1
    csr_addr_t  csr_addr;
    logic       mret;          // MRET (P2.5): returns to mepc when it commits
    exc_t       exc;
  } id_ex_t;

  // EX -> MEM
  typedef struct packed {
    word_t      pc;
    word_t      result;        // ALU result: the address for a load or store
    word_t      store_data;    // store: rs2 after forwarding; CSR: its operand (rs1 or uimm)
    reg_addr_t  rd;
    logic       rd_we;
    logic       mem_read;
    logic       mem_write;
    mem_size_e  mem_size;
    logic       mem_unsigned;
    logic       csr_we;        // CSR write, done at the commit point (P2.4)
    csr_op_e    csr_op;        // ... of operand store_data into the old value, result
    csr_addr_t  csr_addr;
    logic [4:0] fflags;        // exception flags from the xu response, accrued at commit
    logic       mret;
    exc_t       exc;
  } ex_mem_t;

  // MEM -> WB
  typedef struct packed {
    word_t      result;        // ALU result (not used for a load)
    reg_addr_t  rd;
    logic       rd_we;
    logic       load;          // rd takes the load data returned in WB
    mem_size_e  mem_size;
    logic       mem_unsigned;
    logic [1:0] byte_offset;   // address bits [1:0] of the load
  } mem_wb_t;

endpackage
