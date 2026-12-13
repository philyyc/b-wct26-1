// Types and helpers for the hello-world flow check (task P0.5).

package hello_pkg;

  localparam int unsigned DATA_W = 8;

  typedef logic [DATA_W-1:0] data_t;

  // A data word with its even-parity bit. Packed: data in [8:1], parity in [0].
  typedef struct packed {
    data_t data;
    logic  parity;
  } payload_t;

  // Even parity: the bit that makes the total number of ones in {data, parity} even.
  function automatic logic even_parity(data_t d);
    return ^d;
  endfunction

endpackage
