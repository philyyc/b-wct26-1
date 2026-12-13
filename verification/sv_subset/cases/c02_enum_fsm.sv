// typedef enum with an explicit base type, used as FSM state; unique case.
module c02_enum_fsm (
  input  logic clk_i,
  input  logic rst_i,
  input  logic go_i,
  output logic busy_o
);
  typedef enum logic [1:0] {IDLE = 2'd0, RUN = 2'd1, DONE = 2'd2} state_e;
  state_e state_q, state_d;

  always_comb begin
    state_d = state_q;
    unique case (state_q)
      IDLE:    if (go_i) state_d = RUN;
      RUN:     state_d = DONE;
      DONE:    state_d = IDLE;
      default: state_d = IDLE;
    endcase
  end

  always_ff @(posedge clk_i) begin
    if (rst_i) state_q <= IDLE;
    else       state_q <= state_d;
  end

  assign busy_o = (state_q != IDLE);
endmodule
