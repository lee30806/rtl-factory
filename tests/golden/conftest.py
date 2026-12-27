# pytest does not collect the original testbenches (upstream/tb) directly. tests/golden/run_golden.py attaches them to the emitted RTL and runs them.
collect_ignore_glob = ["*/upstream/*"]
