// The inside operator and case inside.
module c10_inside_case (
  input  logic [6:0] opcode_i,
  output logic       is_custom_o,
  output logic [1:0] cls_o
);
  assign is_custom_o = opcode_i inside {7'b0001011, 7'b0101011};
  always_comb begin
    case (opcode_i) inside
      7'b00?0011: cls_o = 2'd1;
      7'b0110011: cls_o = 2'd2;
      default:    cls_o = 2'd0;
    endcase
  end
endmodule
