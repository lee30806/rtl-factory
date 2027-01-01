# SPEC Reading Guide

Every agent that reads `spec.md` (Architect, Author, Verifier, Repair, Arbiter) reads this document before opening the SPEC.
The SPEC is written in the 10 sections of the "SPEC authoring template", and each section has a different purpose and binding force. Reading without knowing a section's purpose
leads to mistakes such as "correcting" a non-standard structure, arbitrarily changing an estimated value, or skipping section 10 as optional. Below, for each section:
(1) what it contains, (2) why the section exists, (3) how to use it when implementing and verifying, and its binding force.

The SPEC is written in English. Markers quoted below (e.g. `(required)`, `Undefined:`) appear in the SPEC exactly as shown.

Binding-force terms
- **Contract**: implement and verify as written. Violating it makes the design fail.
- **Constraint**: a limit on how it is implemented. Violating it is a failure even if the result is the same.
- **Rationale**: why a value is what it is. It grants no authority to change the value itself.
- **Reference**: material to consult when interpretations diverge. If it conflicts with a contract, the contract wins.

## 1. Purpose and scope — Reference

What the block does and what is out of scope. In benchmark SPECs, the `### Behavior flow` subsection carries the original text's description of the processing order, unsummarized.
This section is the context telling you which picture the requirements in sections 5–7 are part of. If a requirement sentence can be read two ways, settle its meaning with this section.
Do not implement out-of-scope items. Do not add something stated as out of scope because it would be "nice to have".

## 2. Clock, reset, power / 3. Interface / 4. Parameters — Contract (machine-generated, immutable)

Tables generated deterministically from the module header. Port names, widths, directions, clock domains, reset polarity and synchronicity, and parameter defaults are fixed here.
The Block Top's L1 comes from these tables, and the harness and external testbench instantiate using this interface.
- If the reset-sync column in section 2 is `synchronous`, register outputs change on the edge after reset is seen. If `asynchronous`, they change immediately when reset is asserted. Section 7 sentences are written according to this column.
- If section 2 has a single row with domain `none` and relation `combinational block`, it is a combinational block with no clock or reset. Do not use registers.
- If a section 4 parameter value conflicts with a concrete number in section 1 or the original text, the parameter is the contract (the TB instantiates with the header).

## 5. Functional requirements — Contract

One line `- ID (required) sentence` is one requirement. `(recommended)` and `(allowed)` are not failures if violated, but follow them unless they conflict with another `(required)`.
- **A `| condition | output |` table right below a requirement line is part of that requirement.** Each row is the output value for one condition; implement every row of the table.
  Address maps, register bit maps, command/status bits, opcode branches and FSM transitions come in this form. Missing even one row fails under that condition.
- Internal signal names written in requirements (registers or select signals named by the original text) need not be exposed like ports, but keep the values and timing those signals define,
  **and use the names exactly as in the original.** The original IP's testbench sometimes reads internal signals directly via hierarchical paths.
- **Default, unmapped and "otherwise" rows may be estimates** (section 10 LESSON gives the rationale). They are still fixed as `(required)`, so implement them as-is.
  Do not change them even if a more natural value comes to mind. Only the SPEC correction stage after an external TB failure has authority to change them.
- A `- ID Undefined: ...` line means "not specified". The Verifier does not check expected values for that input, and the Author picks the simpler option.
  In benchmark SPECs, undefined outputs are forbidden, so they appear only for the first value of a reset-less domain and when only one side is reset.

## 6. Timing and performance — Contract (stage counts and latencies are grading expectations)

Latency, throughput, and backpressure behavior. Count latency as a testbench does: latency N means the result is first read at the Nth rising edge after the edge that takes the input, so the output register loads N-1 edges after that edge (N registers from input to output, counting the one that takes the input). A SPEC sentence that names the loading edge itself takes precedence.
- **If a latency cycle count or register stage count is written, that number is the grading expectation.** The benchmark TB and equivalence grading compare cycle by cycle,
  so changing to standard practice (one fewer pipeline stage, a flag pulled earlier by precomputation, an extra register on a flag) fails even correct functionality.
  Latencies that feel "non-standard" are mostly recorded in section 10 under `[SPEC review alarm]` as "differs from standard but explicitly specified by the original".
- Only latencies marked "implementation dependent (not verified)" are free. All other numbers are fixed.
- A result-flag sentence ("result in cycles where o_en=1 ... in order") means latency is free but order and pairing are fixed.

## 7. Exceptions and corner cases — Contract

Output values during and right after reset, boundary inputs (maximum, 0, overflow, divide by zero), misaligned/undefined inputs, full/empty.
- Reset values are graded. Equivalence grading compares from right after reset. Do not use initial values different from the reset values section 7 defines.
- The point at which a flag rises and the number accepted until then
  are values computed from the structure in sections 6 and 9. Do not change them to idealized numbers.

## 8. Example scenarios — Reference (the starting point for expected values for the Verifier)

Tables of input sequences and expected output sequences. They show the requirements of sections 5–7 with concrete values.
- Author: use them to confirm your interpretation of the requirements. If a scenario seems to conflict with a requirement, the requirement wins and the Arbiter decides.
- Verifier: use them as the first expected values of your tests. The scenarios are not exhaustive. Every requirement needs a test.

## 9. Implementation constraints — Constraint

`### Required structure` and `### Prohibited`, macros/includes/constants, submodule cell instantiation, implementation kind (synthesis / simulation model).
- **Keep the required structure even if the result would be the same.** Equivalence grading expects exactly the cycle behavior produced by the reference's register organization,
  and submodule cell reuse is graded with the same cells as the reference. Keep all registers and stages in the `#### Registers and stages stated in the original` subsection,
  with identical stage numbers and update conditions. Use the original names as-is (the original TB sometimes reads them via hierarchical paths).
- **Instance names and storage names:** if the original text gives a submodule instance name ("instantiated as <name>") or a memory/register array name, use that name exactly, at the hierarchy position the original states (e.g. directly under the top). The list is in the section 9 `#### Instances stated in the original` subsection.
- Put all macro definitions and include directives at the very top of the RTL. Grading compiles with the provided includes.
- Which of two configurations selected by a configuration macro was chosen is recorded here. Do not implement the other one.
- Prohibitions (latches, tasks, system tasks, clock gating) are blocked by the Validator, but if written here, follow them as-is.

## 10. Open questions — Rationale (not optional)

There are three kinds of lines, with different meanings.
- `- Q-xx [LESSON] ...`: **values fixed as `(required)` in sections 5–9 that the original did not state and the SpecWriter estimated**, with the rationale.
  Even if marked "estimate", the value is already a contract. The Author implements it as-is and the Verifier checks it as-is.
  If an alternative interpretation is listed and there are two or more candidates, the first candidate may implement the fixed value and another the alternative, letting the external TB choose.
  Repair first checks whether an external TB failure came from a LESSON estimate. If the estimate was wrong, do not fix it with a patch;
  hand it to the SPEC correction stage with `request_interface_change` (secretly changing a SPEC-defined value in the IR makes the SPEC and the design diverge).
- `- Q-xx [SPEC review alarm] ...`: **a structure that differs from standard practice but is kept because the original explicitly specifies it**, and its impact.
  It means the Author must not "correct" it. It is an item for a human to review, not for an agent to fix.
- Unmarked `- Q-xx ...`: a question to a human because the meaning cannot be determined from the original. Without an answer, follow the values in sections 5–9.

## Appendix A. Original specification — Reference (only in benchmark SPECs)

The full benchmark original text (`prompt.txt`). Grading compares against a reference built from this original.
- Priority: the contracts in sections 5–9 come first. If the original and the SPEC diverge, follow the SPEC; if the Arbiter or Repair finds the divergence, hand it to the SPEC correction stage.
- For details the SPEC is silent on (register bits, one row of a decode, internal signal expressions, processing order), follow the original. "Not in the SPEC, so it's free" does not apply.
- If the original's English identifiers and bit-range notation look different from the sentences in sections 5–9 but refer to the same thing, use the original's notation as-is.
- Code snippets, tables and additional notes in the original are part of the original. However, if an insertion in a converted version inside the original, such as "additional engineering notes", conflicts with the module declaration,
  the module declaration and the tables in sections 2–4 take precedence (that judgment is recorded in section 1 or 10).

## Usage by role

- **Architect**: decide partitioning units from section 1, and distribute the section 6 latencies and section 9 required structure into submodule contracts (`contracts`). Partitioning must not change section 6 latencies.
- **Author**: sections 5–7 and 9 are contracts, section 1 and the appendix are context, section 10 is rationale. Read section 10 to learn where the "estimated values" and "non-standard structures" are before implementing sections 5–9.
  Change neither. Pick the simpler option only for details the SPEC does not define, and if the appendix defines such a detail, follow the appendix.
- **Verifier**: write tests for every requirement in sections 5–7. LESSON estimates are also checked (do not skip them for being estimates). Inputs on `Undefined:` lines
  get no expected values. Section 8 gives the first expected values.
- **Repair**: find which sentence in sections 5–9 the failure point corresponds to; if that sentence is a section 10 LESSON estimate, do not fix the IR but hand it to SPEC correction.
  If the external TB expects behavior the SPEC does not define, put that behavior in the IR. Do not change SPEC-defined behavior to match the TB.
- **Arbiter**: when a requirement and a test diverge, decide based on the sentences in sections 5–9. If that sentence is a LESSON estimate, note "estimate" in the verdict
  so the SPEC correction stage can review overturning it first.
