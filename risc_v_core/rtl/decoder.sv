// Instruction decoder of the RV32IM + Zicsr core (task P2.1). Combinational.
//
// Decodes one 32-bit instruction into core_pkg::decoded_t: register fields and
// their use, the immediate, ALU and result controls, control transfer, memory,
// CSR, system and xu-port (multi-cycle unit) controls, and a legality flag.
//
// Instructions decoded:
//   RV32I     all, with FENCE as a no-op (single hart, no caches). FENCE.I is
//             illegal: Zifencei is not in the ISA (plan D3), as in Spike with
//             --isa=rv32im_zicsr_zfinx.
//   M         MUL* to the multiplier, DIV*/REM* to the divider, on the xu port.
//   Zicsr     all six forms. Whether the CSR exists, and whether a write to a
//             read-only CSR traps, is checked by the CSR unit (P2.4).
//   System    ECALL, EBREAK, MRET, WFI, matched as whole words; any other
//             SYSTEM encoding with funct3 = 000 is illegal.
//   Xtrig     custom-0 (doc/xtrig_isa_spec.md §2-§3): rules I1-I5 are checked
//             here, and DYN is resolved from frm_i, so the coprocessor only
//             sees legal requests with a resolved rounding mode (interface
//             rule C4). frm_i must be the architectural fcsr.frm; it is stable
//             at decode because CSR instructions serialise (architecture
//             spec §5.4).
//   Zfinx     not yet: FP opcodes decode as illegal until Phase 3 (P3.6).
//
// An illegal instruction has every effect-causing field cleared and only
// `illegal` set (see core_pkg::decoded_t).
//
// Parameters:
//   XTRIG_OP_MASK  bit n set: Xtrig funct7 = 0000_nnn is implemented (rule I2).
//                  Bit 3 (reserved encoding) must be 0. The SoC derives it from
//                  TRIG_IMPL; 0 makes every Xtrig instruction trap.

`default_nettype none

module decoder
  import core_pkg::*;
#(
  parameter logic [7:0] XTRIG_OP_MASK = XTRIG_OP_MASK_ALL
) (
  input  word_t    inst_i,
  input  rm_t      frm_i,          // fcsr.frm, to resolve DYN
  output decoded_t dec_o
);

  if (XTRIG_OP_MASK[3]) begin : g_bad_mask
    $fatal(1, "XTRIG_OP_MASK bit 3 selects the reserved Xtrig encoding and must be 0");
  end

  // ---- Instruction fields -----------------------------------------------------

  logic [6:0] opcode;
  logic [2:0] funct3;
  logic [6:0] funct7;
  reg_addr_t  rd;
  reg_addr_t  rs1;
  reg_addr_t  rs2;

  assign opcode = inst_i[6:0];
  assign funct3 = inst_i[14:12];
  assign funct7 = inst_i[31:25];
  assign rd     = inst_i[11:7];
  assign rs1    = inst_i[19:15];
  assign rs2    = inst_i[24:20];

  // ---- Immediates ---------------------------------------------------------------

  word_t imm_i_type;
  word_t imm_s_type;
  word_t imm_b_type;
  word_t imm_u_type;
  word_t imm_j_type;
  word_t imm_z_type;

  assign imm_i_type = {{20{inst_i[31]}}, inst_i[31:20]};
  assign imm_s_type = {{20{inst_i[31]}}, inst_i[31:25], inst_i[11:7]};
  assign imm_b_type = {{19{inst_i[31]}}, inst_i[31], inst_i[7], inst_i[30:25], inst_i[11:8], 1'b0};
  assign imm_u_type = {inst_i[31:12], 12'b0};
  assign imm_j_type = {{11{inst_i[31]}}, inst_i[31], inst_i[19:12], inst_i[20], inst_i[30:21], 1'b0};
  assign imm_z_type = {27'b0, inst_i[19:15]};

  // ---- Xtrig legality (ISA spec §3) ---------------------------------------------

  logic [2:0] xtrig_op;
  logic       xtrig_legal;
  rm_t        xtrig_rm;

  assign xtrig_op = funct7[2:0];
  assign xtrig_rm = (funct3 == RM_DYN) ? frm_i : funct3;

  always_comb begin
    xtrig_legal = 1'b1;
    if (funct7[6:3] != 4'b0000 || xtrig_op == XTRIG_RESERVED) begin
      xtrig_legal = 1'b0;                                           // I1
    end
    if (!XTRIG_OP_MASK[xtrig_op]) xtrig_legal = 1'b0;               // I2
    if (xtrig_op != XTRIG_ATAN2 && rs2 != '0) xtrig_legal = 1'b0;   // I3
    if (!rm_field_valid(funct3)) xtrig_legal = 1'b0;                // I4
    if (!rm_resolved_valid(xtrig_rm)) xtrig_legal = 1'b0;           // I5 (and I4 via DYN)
  end

  // ---- Main decode ----------------------------------------------------------------

  decoded_t dec;
  logic     illegal;

  always_comb begin
    // Defaults: a register-register ALU add that writes nothing.
    illegal          = 1'b0;
    dec              = decoded_t'('0);
    dec.rd           = rd;
    dec.rs1          = rs1;
    dec.rs2          = rs2;
    dec.op_a_sel     = OPA_RS1;
    dec.op_b_sel     = OPB_RS2;
    dec.alu_op       = ALU_ADD;
    dec.result_sel   = RES_ALU;
    dec.cmp_op       = BR_EQ;
    dec.mem_size     = MEM_B;
    dec.csr_op       = CSR_NONE;
    dec.xu_unit      = XU_NONE;

    unique case (opcode)
      OPC_LUI: begin
        dec.rd_we    = 1'b1;
        dec.imm      = imm_u_type;
        dec.op_a_sel = OPA_ZERO;
        dec.op_b_sel = OPB_IMM;
      end

      OPC_AUIPC: begin
        dec.rd_we    = 1'b1;
        dec.imm      = imm_u_type;
        dec.op_a_sel = OPA_PC;
        dec.op_b_sel = OPB_IMM;
      end

      OPC_JAL: begin
        dec.rd_we    = 1'b1;
        dec.jal      = 1'b1;
        dec.imm      = imm_j_type;
        dec.op_a_sel = OPA_PC;
        dec.op_b_sel = OPB_FOUR;
      end

      OPC_JALR: begin
        illegal      = (funct3 != 3'b000);
        dec.rd_we    = 1'b1;
        dec.rs1_used = 1'b1;
        dec.jalr     = 1'b1;
        dec.imm      = imm_i_type;
        dec.op_a_sel = OPA_PC;
        dec.op_b_sel = OPB_FOUR;
      end

      OPC_BRANCH: begin
        illegal      = (funct3[2:1] == 2'b01);
        dec.rs1_used = 1'b1;
        dec.rs2_used = 1'b1;
        dec.branch   = 1'b1;
        dec.cmp_op   = cmp_op_e'(funct3);
        dec.imm      = imm_b_type;
      end

      OPC_LOAD: begin
        // LB LH LW LBU LHU
        illegal          = (funct3[1:0] == 2'b11) || (funct3 == 3'b110);
        dec.rd_we        = 1'b1;
        dec.rs1_used     = 1'b1;
        dec.mem_read     = 1'b1;
        dec.mem_size     = mem_size_e'(funct3[1:0]);
        dec.mem_unsigned = funct3[2];
        dec.imm          = imm_i_type;
        dec.op_b_sel     = OPB_IMM;
        dec.result_sel   = RES_LOAD;
      end

      OPC_STORE: begin
        // SB SH SW
        illegal       = funct3[2] || (funct3[1:0] == 2'b11);
        dec.rs1_used  = 1'b1;
        dec.rs2_used  = 1'b1;
        dec.mem_write = 1'b1;
        dec.mem_size  = mem_size_e'(funct3[1:0]);
        dec.imm       = imm_s_type;
        dec.op_b_sel  = OPB_IMM;
      end

      OPC_OP_IMM: begin
        dec.rd_we    = 1'b1;
        dec.rs1_used = 1'b1;
        dec.imm      = imm_i_type;
        dec.op_b_sel = OPB_IMM;
        dec.alu_op   = alu_op_e'({1'b0, funct3});
        if (funct3 == 3'b001) begin
          illegal = (funct7 != F7_BASE);                            // SLLI
        end else if (funct3 == 3'b101) begin
          illegal    = (funct7 != F7_BASE) && (funct7 != F7_ALT);   // SRLI, SRAI
          dec.alu_op = alu_op_e'({funct7[5], funct3});
        end
      end

      OPC_OP: begin
        dec.rd_we    = 1'b1;
        dec.rs1_used = 1'b1;
        dec.rs2_used = 1'b1;
        if (funct7 == F7_BASE) begin
          dec.alu_op = alu_op_e'({1'b0, funct3});
        end else if (funct7 == F7_ALT) begin
          illegal    = (funct3 != 3'b000) && (funct3 != 3'b101);    // SUB, SRA
          dec.alu_op = alu_op_e'({1'b1, funct3});
        end else if (funct7 == F7_MULDIV) begin
          dec.xu_unit    = funct3[2] ? XU_DIV : XU_MUL;
          dec.xu_op      = xu_op_t'(funct3[1:0]);
          dec.result_sel = RES_XU;
        end else begin
          illegal = 1'b1;
        end
      end

      OPC_MISC_MEM: begin
        // FENCE (any fm/pred/succ; reserved fields are ignored, as the ISA allows).
        illegal   = (funct3 != 3'b000);
        dec.fence = 1'b1;
      end

      OPC_SYSTEM: begin
        if (funct3 == 3'b000) begin
          dec.ecall  = (inst_i == INSN_ECALL);
          dec.ebreak = (inst_i == INSN_EBREAK);
          dec.mret   = (inst_i == INSN_MRET);
          dec.wfi    = (inst_i == INSN_WFI);
          illegal    = !(dec.ecall || dec.ebreak || dec.mret || dec.wfi);
        end else if (funct3 == 3'b100) begin
          illegal = 1'b1;
        end else begin
          dec.csr         = 1'b1;
          dec.rd_we       = 1'b1;
          dec.rs1_used    = !funct3[2];
          dec.csr_op      = csr_op_e'(funct3[1:0]);
          dec.csr_use_imm = funct3[2];
          dec.csr_addr    = inst_i[31:20];
          dec.imm         = funct3[2] ? imm_z_type : '0;
          dec.result_sel  = RES_CSR;
          if (funct3[1:0] == 2'b01) begin
            dec.csr_read  = (rd != '0);     // CSRRW[I] with rd = x0 does not read
            dec.csr_write = 1'b1;
          end else begin
            dec.csr_read  = 1'b1;
            dec.csr_write = (rs1 != '0);    // CSRRS[I]/CSRRC[I] with rs1/uimm = 0 do not write
          end
        end
      end

      OPC_CUSTOM_0: begin
        illegal        = !xtrig_legal;
        dec.rd_we      = 1'b1;
        dec.rs1_used   = 1'b1;
        dec.rs2_used   = (xtrig_op == XTRIG_ATAN2);
        dec.result_sel = RES_XU;
        dec.xu_unit    = XU_XTRIG;
        dec.xu_op      = xu_op_t'(xtrig_op);
        dec.xu_rm      = xtrig_rm;
      end

      default: illegal = 1'b1;   // includes inst[1:0] != 11 (compressed) and FP opcodes
    endcase

    if (rd == '0) dec.rd_we = 1'b0;
  end

  // ---- Output: an illegal instruction carries only its trap marker -------------

  always_comb begin
    dec_o         = dec;
    dec_o.illegal = illegal;
    if (illegal) begin
      dec_o.rd_we     = 1'b0;
      dec_o.branch    = 1'b0;
      dec_o.jal       = 1'b0;
      dec_o.jalr      = 1'b0;
      dec_o.mem_read  = 1'b0;
      dec_o.mem_write = 1'b0;
      dec_o.csr       = 1'b0;
      dec_o.csr_read  = 1'b0;
      dec_o.csr_write = 1'b0;
      dec_o.fence     = 1'b0;
      dec_o.ecall     = 1'b0;
      dec_o.ebreak    = 1'b0;
      dec_o.mret      = 1'b0;
      dec_o.wfi       = 1'b0;
      dec_o.xu_unit   = XU_NONE;
    end
  end

endmodule

`default_nettype wire
