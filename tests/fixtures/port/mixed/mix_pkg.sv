// P11 test package: constants and state enum
package mix_pkg;
  localparam int K = 3;
  typedef enum logic [1:0] {S_IDLE, S_RUN, S_DONE} st_t;
endpackage
