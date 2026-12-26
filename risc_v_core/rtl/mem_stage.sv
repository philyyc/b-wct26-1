// Memory stage and commit point (tasks P2.2, P2.4, P2.5). Combinational.
//
// Load/store access: the address is the EX result. Byte enables and the store
// data are placed on the byte lanes of the 32-bit data bus, and the request
// goes to a synchronous data memory whose read data returns in WB (one-cycle
// latency, no wait states: BRAM, plan A2). The bus address is word-aligned;
// the byte lanes select the bytes.
//
// Misaligned accesses trap (no hardware support, architecture spec §5.1):
// a halfword at an odd address or a word at an address that is not a multiple
// of 4 raises load- or store-address-misaligned with mtval = the address.
//
// Commit point: an instruction in MEM with an exception (from ID, EX or here)
// raises trap_o, makes no memory access and does not write rd. hazard_unit
// squashes the younger instructions and fetch restarts at the trap vector.
// trap_cause_o, trap_pc_o and trap_tval_o go to the trap unit (mcause, mepc,
// mtval; P2.5). An instruction without an exception commits here: stores
// write memory at the end of this cycle, and the commit port tells csr_unit
// (P2.4) to count it in minstret, accrue its exception flags, and perform its
// CSR write: the new value is the operand (store_data) written, set into or
// cleared from the old value (result, read in EX). All CSR state changes
// therefore happen here, never earlier. An MRET that commits raises mret_o
// (P2.5): csr_unit restores mstatus and fetch restarts at mepc.
//
// Interrupt (P2.5): when hazard_unit takes an interrupt on the instruction in
// MEM (intr_i), that instruction neither commits nor traps: it makes no
// memory access, no CSR change and no trap report of its own, and it is
// dropped before WB. It re-executes after the handler returns.

`default_nettype none

module mem_stage
  import core_pkg::*;
(
  input  logic       valid_i,
  input  ex_mem_t    ex_mem_i,
  input  logic       intr_i,        // an interrupt is taken on this instruction

  // Data memory request
  output logic       dmem_req_o,
  output logic       dmem_we_o,
  output logic [3:0] dmem_be_o,
  output word_t      dmem_addr_o,
  output word_t      dmem_wdata_o,

  // Commit (to csr_unit): the instruction commits without a trap
  output logic       commit_o,
  output logic       csr_we_o,
  output csr_addr_t  csr_waddr_o,
  output word_t      csr_wdata_o,
  output logic [4:0] fflags_o,
  output logic       mret_o,

  // Commit-point trap
  output logic       trap_o,
  output exc_cause_e trap_cause_o,
  output word_t      trap_pc_o,
  output word_t      trap_tval_o,

  output mem_wb_t    mem_wb_o
);

  // ---- Alignment and byte lanes -----------------------------------------------------

  logic [1:0] offset;
  logic       mem_access;
  logic       misaligned;
  logic [3:0] size_mask;

  assign offset     = ex_mem_i.result[1:0];
  assign mem_access = ex_mem_i.mem_read || ex_mem_i.mem_write;

  always_comb begin
    unique case (ex_mem_i.mem_size)
      MEM_B: begin
        misaligned = 1'b0;
        size_mask  = 4'b0001;
      end
      MEM_H: begin
        misaligned = offset[0];
        size_mask  = 4'b0011;
      end
      default: begin
        misaligned = (offset != 2'b00);
        size_mask  = 4'b1111;
      end
    endcase
  end

  // ---- Exception and commit -----------------------------------------------------------

  exc_t exc;

  always_comb begin
    exc = ex_mem_i.exc;
    if (!ex_mem_i.exc.valid && mem_access && misaligned) begin
      exc.valid = 1'b1;
      exc.cause = ex_mem_i.mem_write ? EXC_STORE_MISALIGNED : EXC_LOAD_MISALIGNED;
      exc.tval  = ex_mem_i.result;
    end
  end

  assign trap_o       = valid_i && exc.valid && !intr_i;
  assign trap_cause_o = exc.cause;
  assign trap_pc_o    = ex_mem_i.pc;
  assign trap_tval_o  = exc.tval;

  assign commit_o     = valid_i && !exc.valid && !intr_i;
  assign csr_we_o     = commit_o && ex_mem_i.csr_we;
  assign csr_waddr_o  = ex_mem_i.csr_addr;
  always_comb begin
    unique case (ex_mem_i.csr_op)
      CSR_RS:  csr_wdata_o = ex_mem_i.result | ex_mem_i.store_data;
      CSR_RC:  csr_wdata_o = ex_mem_i.result & ~ex_mem_i.store_data;
      default: csr_wdata_o = ex_mem_i.store_data;      // CSR_RW
    endcase
  end
  assign fflags_o     = commit_o ? ex_mem_i.fflags : 5'b00000;
  assign mret_o       = commit_o && ex_mem_i.mret;

  // ---- Data memory request ------------------------------------------------------------

  assign dmem_req_o   = commit_o && mem_access;
  assign dmem_we_o    = ex_mem_i.mem_write;
  assign dmem_be_o    = size_mask << offset;
  assign dmem_addr_o  = {ex_mem_i.result[XLEN-1:2], 2'b00};
  assign dmem_wdata_o = ex_mem_i.store_data << {offset, 3'b000};

  // ---- MEM/WB payload -----------------------------------------------------------------

  always_comb begin
    mem_wb_o              = mem_wb_t'('0);
    mem_wb_o.result       = ex_mem_i.result;
    mem_wb_o.rd           = ex_mem_i.rd;
    mem_wb_o.rd_we        = ex_mem_i.rd_we && !exc.valid;
    mem_wb_o.load         = ex_mem_i.mem_read;
    mem_wb_o.mem_size     = ex_mem_i.mem_size;
    mem_wb_o.mem_unsigned = ex_mem_i.mem_unsigned;
    mem_wb_o.byte_offset  = offset;
  end

endmodule

`default_nettype wire
