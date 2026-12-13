// SystemVerilog interface with modports (candidate for exclusion).
interface c12_if;
  logic       valid;
  logic       ready;
  logic [7:0] data;
  modport src (output valid, output data, input ready);
  modport dst (input valid, input data, output ready);
endinterface

module c12_sink (c12_if.dst in, output logic [7:0] q_o);
  assign in.ready = 1'b1;
  assign q_o      = in.valid ? in.data : 8'h00;
endmodule

module c12_interface (
  input  logic       valid_i,
  input  logic [7:0] data_i,
  output logic       ready_o,
  output logic [7:0] q_o
);
  c12_if bus ();
  assign bus.valid = valid_i;
  assign bus.data  = data_i;
  c12_sink u_sink (.in(bus), .q_o(q_o));
  assign ready_o = bus.ready;
endmodule
