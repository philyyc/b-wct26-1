# fpga_implementation

FPGA build flow, board support and on-hardware debug. Target board/vendor is still to be decided (see `doc/execution_plan.md`, Gate G5).

- `boards/`      – per-board top-level wrappers (clock, reset, pins)
- `constraints/` – pin and timing constraints
- `scripts/`     – synthesis / place-and-route / bitstream scripts
- `debug/`       – logic-analyzer (e.g. Vivado ILA) setups and probe lists
