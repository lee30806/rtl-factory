<!--
Recommended SPEC authoring template

This file is itself a small example (a valid/ready register slice) that passes the SPEC check gate as is.
Copy it and replace the example content with your own block. The parser ignores comments, but you may delete them.

Format rules (read by regular expressions in pipeline/spec/parse.py, check.py and l1.py)
  * The title line is "# <module name> SPEC". The first word becomes the Block Top module name.
  * Write the 10 sections "## <number>. <title>" in this order with these titles.
  * A requirement line is "- <ID> (required|recommended|allowed) <sentence>"; behavior that is not defined is "- <ID> Undefined: <text>".
  * A scenario is "### SC-<number> normal|corner: <title>" followed by a table whose column names contain "input" and "expected".
  * An open question is "- Q-<number> <sentence>".
  * Inside comments do not write list lines of the form "- ID" or lines starting with "|" (they would be read as requirements or tables).
  * Below a "## Appendix ..." title is the appendix. The checker does not read it as sections, requirements or tables (benchmarks attach the original specification there).
  * In requirement sentences write port names in backticks. A port name that is also an English word (`in`, `full`, `done`) is recognised
    only in backticks or directly before "=" or "[".

Check
  python3 -m pipeline.spec.check "<spec.md>" [--regmap registers.csv] -o <dir>
  python3 -m pipeline.spec.llm_check "<spec.md>" --agents <agents.json> --agent <name> -o <dir>
-->
# vr_slice SPEC

Oct 14, 2026 · @author · Status: draft (before SPEC check)

<!-- If you cite an external standard, define the citation notation here. E.g. references are written as `[I3C §section number]`. -->

## 1. Purpose and scope

<!--
Say in one paragraph what the block does, then list what is in scope and what is out of scope.
The Architect uses this as the basis for decomposing modules. Without out-of-scope items the Architect or Author guesses features and adds them.
-->

`vr_slice` is a Block Top that puts one register stage between valid/ready streams to cut combinational paths. It does not change the order or value of the data.

In scope:
- registering the data path and valid
- passing backpressure without losing throughput

Out of scope:
- data transformation, frame boundary handling
- clock domain crossing

## 2. Clock, reset and power

<!--
Required columns: Domain, Clock port, Reset port, Reset polarity. Optional columns: Clock edge, Frequency, Reset sync, Domain relation, Power domain, isolation, retention.
  * Reset polarity is low or high. A domain without reset has "none" in the reset port cell (reset polarity and reset sync cells are "–").
  * Several comma separated reset ports and polarities: the first is the main reset, the others are additional synchronous resets (soft reset etc.). E.g. "rst_n, soft_rst" / "low, high".
  * A reset sync containing "asynchronous" is an asynchronous reset. "asynchronous assert, synchronous deassert" is a reset already synchronized outside the block,
    "asynchronous (synchronized inside the block)" is a reset the block synchronizes with the standard reset synchronizer cell.
  * All resets of all domains have one style: the reset sync cells are all asynchronous or all synchronous. Additional synchronous resets only on synchronous reset blocks
    (make the soft reset of an asynchronous reset block an input port of the interface and describe its behavior in requirements).
  * With two or more reset domains on different clocks, write the usage condition in the reset part of section 5: "all resets are asserted together for at least
    N cycles of the slowest clock" and "resetting only one domain is undefined". Outputs after a one-sided reset depend on the phase of the two clocks and cannot be
    fixed in cycles (SPEC check MULTI_RESET_USAGE).
  * An asynchronous relation is written with another domain name, as in "asynchronous to fast".
  * A divided clock from the same source is written "sys divided by 2" (this clock = sys / 2, rising edges aligned). A divided clock is not divided again.
    A clock port equal to that of an earlier domain is the same clock (a domain that differs only in reset).
  * Clock edge is "rising" (default) or "falling". A falling edge domain works at the falling edge of its clock. To use it together with a rising edge domain of the same
    clock, give both the same clock port (half cycle paths). Falling edge domains are not used in division relations, and synchronizer cells and reset synchronization go only in rising edge domains.
  * Without power information write "none".
  * A combinational block without clock has only one row whose domain and clock port cells are "none" (reset port "none", domain relation "combinational block").
    That row is not a domain, so domains of L1 is empty. The domain cells of the section 3 ports are "–". The verification harness samples with a virtual clock.
Below the table, state in sentences any input not synchronous to any clock.
-->

| Domain | Clock port | Frequency | Reset port | Reset polarity | Reset sync | Domain relation | Power domain | isolation | retention |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sys | clk | 200 MHz | rst_n | low | asynchronous assert, synchronous deassert | single domain | none | none | none |

## 3. Interfaces

<!--
Required columns: Port or bundle, Direction, Type, Domain. Optional column: Protocol tag.
  * A bundle start row is "**name** (role)" with an empty direction cell. Role examples: sink, source, completer.
  * Rows of signals in a bundle have an empty domain cell. A value in the domain cell ends the bundle.
  * The only standard protocol tag now is valid_ready. Other tags warn and produce no harness or protocol checker.
  * An asynchronous input has "asynchronous" in the domain cell.
  * A bidirectional pad has "inout" in the direction cell (standalone ports on the Block Top boundary only). The pad input is a signal of that domain.
  * Clock and reset ports are derived from section 2 but may also appear in this table.
Field encodings (command kinds, status codes etc.) go in "###" subsections below the table, one table of values each.
-->

| Port or bundle | Direction | Type | Protocol tag | Domain |
| --- | --- | --- | --- | --- |
| clk | input | logic | – | sys |
| rst_n | input | logic | – | sys |
| **s** (sink) | | | valid_ready | sys |
| s_valid | input | logic | | |
| s_ready | output | logic | | |
| s_data | input | logic [WIDTH-1:0] | | |
| **m** (source) | | | valid_ready | sys |
| m_valid | output | logic | | |
| m_ready | input | logic | | |
| m_data | output | logic [WIDTH-1:0] | | |

## 4. Parameters

<!--
Required columns: Name, Type, Default. Optional column: Allowed range.
Do not write a register map as a table here; give it as a separate CSV (--regmap) and only point to the file.
-->

| Name | Type | Default | Allowed range |
| --- | --- | --- | --- |
| WIDTH | int | 32 | 1\~1024 |

## 5. Functional requirements

<!--
Sentence rules
  * One behavior per sentence. Two or more sentences give a REQ_MULTI warning.
  * A decode with many conditions (address map, register bits, command/status bits, FSM transitions) may be written as one requirement line ("follows the table below")
    with a "| condition | output |" table right under it. The rows are part of that requirement, and port names in table cells count as port references.
  * Write condition, behavior, timing in that order and state numbers and units (cycles, bytes, entries).
  * For status and count outputs (depth, counters) write the unit (entries, bytes, bits) and value range. If they can leave the range briefly right after reset, write that too.
  * Write outputs during reset of a synchronous reset block as "from the clock after rst=1 is seen, while rst=1". The registered output of the very cycle reset is applied
    still has its old value (SPEC check RESET_SAME_CYCLE). For an asynchronous reset block (as below) "while rst_n=0" is right.
  * Do not write initial values (values at simulation start) for outputs of a domain without reset. initial statements cannot be used, so they cannot be guaranteed.
    Write outputs before their first value as "Undefined:" (SPEC check INIT_NO_RESET).
  * A cycle count depending on clock phase, such as latency between two clock domains, is written as a range followed by "implementation dependent (not verified)".
    The Verifier does not check it as an exact value. Write range bounds as integers, without "about".
  * Write only in terms of externally observable ports and transactions. Internal structure goes in section 9.
  * Every output port name must appear at least once in the sentences of sections 5-7 (error otherwise). Inputs too are recommended.
  * Cite other requirements by ID. Citing a missing ID is an error.
  * Divide by function with "###" subsections and matching ID prefixes (FR-<function>-<number>).
  * If an external standard is the basis, leave the clause number at the end of the sentence. The Arbiter uses it to find the basis.
-->

Obligation levels are written (required), (recommended) and (allowed).

### Reset

- FR-RST-01 (required) While rst_n=0, `m_valid` is 0.
- FR-RST-02 (required) While rst_n=0, `s_ready` is 0.

### Data transfer

- FR-DATA-01 (required) The `s_data` received in a cycle with `s_valid`=1 and `s_ready`=1 is output on `m_data` in the order received.
- FR-DATA-02 (required) `m_valid` is 1 when the slice holds at least one entry not yet output.
- FR-DATA-03 (required) A cycle with `m_valid`=1 and `m_ready`=1 counts as outputting the oldest entry.
- FR-DATA-04 (required) `s_ready` is 1 when the slice has free space.
- FR-DATA-05 (required) The slice holds at most 2 entries not yet output.

## 6. Timing and performance

<!--
Write latency cycle counts, holding behavior under backpressure and throughput as ID sentences.
The reference model is transaction level and does not know timing, so cycle level expectations must be written here for the Verifier to build property checkers.
For standalone outputs that are not bundles state the latency. If a standalone valid flag announces results, write it like "the result in cycles with o_en=1 delivers, in order,
the results of inputs received earlier with i_en=1", and no latency needs to be fixed. Do not invent a latency in cycles that the original requirement does not have:
an invented value fails correct designs with a different latency. The Verifier then compares by order, regardless of latency.
However, if the original requirement says the latency is fixed, do not leave it "implementation dependent". Use the stated number; if none is stated but the structure fixes the depth,
as with stage numbered registers (`<name>_1` ~ `<name>_N`) or an "N stage pipeline", use the largest stage number as the latency cycle count. The section 2 table lists every clock edge the requirements use (both edges of one clock are two domains). Count latency as a testbench does: latency N means the result is first read at the Nth rising edge after the edge that takes the input, so the output register loads N-1 edges after that edge (N registers from input to output, counting the one that takes the input).
Follow the original when it states another reference point. Per-stage timing the original states, and the latency of provided modules, override a number guessed from names. A value read from the structure is an estimate, so record it with its basis in section 10 as `- Q-xx [LESSON] ...`. With neither, write order only, as above.
Match flag latencies fixed by the structure to the numbers of the exceptions section. If the original names the registers that produce flags or counts, compute when and how many actually
come out of that structure. Ideal numbers written apart from the structure make the two sentences disagree and the Verifier and Repair never converge. If structure and numbers conflict,
follow the structure, fix the numbers and record it in section 10 as `[SPEC review alarm]`.
Connect timing diagrams with a normative tag to requirement IDs here.
-->

- TR-01 (required) An entry received on s appears with `m_valid`=1 in the cycle after the one it was received in.
- TR-02 (required) While `m_valid`=1 and `m_ready`=0, `m_valid` and `m_data` keep their values.
- TR-03 (required) While `m_ready` stays 1, one entry is received and one is output every cycle.
- TR-04 (required) `s_ready` does not depend combinationally on `m_ready` of the same cycle.

## 7. Exceptions and corner cases

<!--
Write boundary conditions, errors and simultaneous events as ID sentences.
Behavior you will not define must be written as "Undefined:". Left empty, the LLM check asks a missing_corner question and the Verifier makes up expected values.
-->

- EX-01 (required) In a cycle holding 2 entries, `s_ready` is 0 even if `m_ready` of that cycle is 1.
- EX-02 (required) From the first cycle after reset is released, `s_ready`=1.
- EX-03 Undefined: the value of `m_data` when `s_data` changed while `s_valid`=1 and `s_ready`=0

## 8. Example scenarios

<!--
At least one normal and one corner scenario are required. The Verifier uses them as directed tests.
  * The table header needs a column containing "input" and one containing "expected".
  * Use real values instead of "suitable data", and write expected outputs down to the field level.
  * Choose as corner scenario the item of section 7 most open to different readings.
  * Include timing diagrams with an example tag as scenarios here.
If there is a notation convention (cycle numbers, abbreviations), write it in one line before the subsections.
-->

Notation: cycle numbers count the first rising edge after reset release (the first falling edge for falling edge domains) as 0.

### SC-01 normal: back to back transfer

| input | expected output |
| --- | --- |
| Keep m_ready=1. s_valid=1 in cycles 0, 1, 2 with s_data=0x11, 0x22, 0x33 | m_valid=1 in cycles 1, 2, 3 with m_data=0x11, 0x22, 0x33. s_ready stays 1 |

### SC-02 corner: output stall

| input | expected output |
| --- | --- |
| s_valid=1, s_data=0xAA in cycle 0. m_ready=0 in cycles 1\~3, m_ready=1 in cycle 4 | m_valid=1 with m_data=0xAA held in cycles 1\~4. Output in cycle 4 |

## 9. Implementation constraints

<!--
Instructions about internal structure are written only here. The Architect and Author read them.
Split into "Required structure" and "Prohibited". Instructions to use project standard cells (cdc_sync, memory etc.) also go here.
A design requiring non-synthesizable time based behavior (outputs changing by delay alone without inputs, `#` delays, behavior depending on initial) starts with
`- Implementation kind: simulation model`. It is built as a behavioral model without IR and synthesis and verified with a self-judging testbench.
A block without input ports must have that line or `- Implementation kind: synthesis` (SPEC check NO_INPUT_KIND).
-->

### Required structure
- Implement with a single clock domain (sys).
- `m_valid`, `m_data` and `s_ready` are flip-flop outputs.

### Prohibited
- intentional latches
- clock gating, generated clocks
- task, PLI/DPI and system tasks (`$display` etc.). This is an in-house rule for synthesis RTL that the Validator always enforces, so it need not be written

## 10. Open questions

<!--
Write down, without hiding, what the author could not yet answer. Unanswered questions become review items of final approval.
If you currently assume a value, write it too.
-->

- Q-01 Whether configurations with WIDTH above 512 are actually needed. For now up to 1024 is allowed.
