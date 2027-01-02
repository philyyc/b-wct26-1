// Routes the pipeline's xu port to the multi-cycle units (tasks P2.3, P2.6).
// Combinational.
//
// The pipeline drives one request bus (op, rm, operands) to every unit, and
// unit_i names the unit of the instruction in EX (XU_NONE otherwise, from
// registers). This module gives the request valid and the response ready to
// that unit only, and returns that unit's request ready and response. The
// other units see neither valid nor ready, so they stay idle (rule X13), and
// the request bus itself does not toggle with ALU instructions (C9).
//
// kill is not routed: it is a pulse that every unit may see, and a kill while
// idle has no effect (X11).
//
// Units: XU_MUL (mul_unit), XU_DIV (div_unit) and XU_XTRIG (the coprocessor
// port that core_top exports, P2.6). XU_FPU (Phase 3) is added here.

`default_nettype none

module xu_router
  import core_pkg::*;
(
  // Pipeline side
  input  xu_unit_e   unit_i,
  input  logic       req_valid_i,
  output logic       req_ready_o,
  output logic       rsp_valid_o,
  input  logic       rsp_ready_i,
  output word_t      rsp_data_o,
  output logic [4:0] rsp_flags_o,

  // Multiplier
  output logic       mul_req_valid_o,
  input  logic       mul_req_ready_i,
  input  logic       mul_rsp_valid_i,
  output logic       mul_rsp_ready_o,
  input  word_t      mul_rsp_data_i,
  input  logic [4:0] mul_rsp_flags_i,

  // Divider
  output logic       div_req_valid_o,
  input  logic       div_req_ready_i,
  input  logic       div_rsp_valid_i,
  output logic       div_rsp_ready_o,
  input  word_t      div_rsp_data_i,
  input  logic [4:0] div_rsp_flags_i,

  // Coprocessor (Xtrig)
  output logic       xtrig_req_valid_o,
  input  logic       xtrig_req_ready_i,
  input  logic       xtrig_rsp_valid_i,
  output logic       xtrig_rsp_ready_o,
  input  word_t      xtrig_rsp_data_i,
  input  logic [4:0] xtrig_rsp_flags_i
);

  logic to_mul;
  logic to_div;
  logic to_xtrig;

  assign to_mul   = (unit_i == XU_MUL);
  assign to_div   = (unit_i == XU_DIV);
  assign to_xtrig = (unit_i == XU_XTRIG);

  assign mul_req_valid_o   = req_valid_i && to_mul;
  assign div_req_valid_o   = req_valid_i && to_div;
  assign xtrig_req_valid_o = req_valid_i && to_xtrig;
  assign mul_rsp_ready_o   = rsp_ready_i && to_mul;
  assign div_rsp_ready_o   = rsp_ready_i && to_div;
  assign xtrig_rsp_ready_o = rsp_ready_i && to_xtrig;

  always_comb begin
    unique case (unit_i)
      XU_MUL: begin
        req_ready_o = mul_req_ready_i;
        rsp_valid_o = mul_rsp_valid_i;
        rsp_data_o  = mul_rsp_data_i;
        rsp_flags_o = mul_rsp_flags_i;
      end
      XU_DIV: begin
        req_ready_o = div_req_ready_i;
        rsp_valid_o = div_rsp_valid_i;
        rsp_data_o  = div_rsp_data_i;
        rsp_flags_o = div_rsp_flags_i;
      end
      XU_XTRIG: begin
        req_ready_o = xtrig_req_ready_i;
        rsp_valid_o = xtrig_rsp_valid_i;
        rsp_data_o  = xtrig_rsp_data_i;
        rsp_flags_o = xtrig_rsp_flags_i;
      end
      default: begin
        req_ready_o = 1'b0;
        rsp_valid_o = 1'b0;
        rsp_data_o  = '0;
        rsp_flags_o = '0;
      end
    endcase
  end

endmodule

`default_nettype wire
