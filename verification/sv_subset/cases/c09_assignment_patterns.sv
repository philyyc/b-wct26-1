// Assignment patterns and '0 / '1 fills on packed structs and arrays.
module c09_assignment_patterns (
  input  logic       clk_i,
  input  logic       rst_i,
  input  logic [7:0] d_i,
  output logic [7:0] q_o
);
  typedef struct packed {
    logic       valid;
    logic [7:0] data;
  } entry_t;
  entry_t entry_q;

  always_ff @(posedge clk_i) begin
    if (rst_i) entry_q <= '{default: '0};
    else       entry_q <= '{valid: 1'b1, data: d_i};
  end
  assign q_o = entry_q.valid ? entry_q.data : '1;
endmodule
