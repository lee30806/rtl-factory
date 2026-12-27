# External check report formats

To feed reports of external tools (Superlint, Xprop, DFT, DCLint, synthesis, LEC, etc.) into the pipeline, add one format file `<name>.json` to this directory.
No code change is needed. The parser (`pipeline/feedback/reports.py`) reads the report line by line and turns it into `Finding` (tool, rule, file, line, message, severity),
and the Classifier maps them to IR nodes with the Emitter source map. Inside an LLM-written fragment it goes to Repair; in the skeleton it is a generator bug.

## Format

```json
{
 "tool": "superlint",
 "description": "format description and example lines",
 "patterns": [
  {"regex": "^(?P<severity>Error|Warning)\\s+\\[(?P<rule>\\w+)\\]\\s+(?P<file>\\S+):(?P<line>\\d+)\\s+(?P<message>.*)$",
   "defaults": {"rule": "SUPERLINT"}}
 ],
 "continuation": "^\\s{4,}\\S",
 "ignore": ["^Summary"],
 "severity_map": {"Error": "error", "Warning": "warning", "Info": "info"},
 "default_rule": "REPORT"
}
```

| Key | Required | Meaning |
| --- | --- | --- |
| `tool` | yes | Tool name. Becomes the tool of a Finding |
| `patterns` | yes | List of regexes. Tried in order for each line; the first match is used. Only the named groups `severity`, `rule`, `file`, `line`, `message` may be used |
| `patterns[].defaults` | no | Values used when a group is missing or empty |
| `continuation` | no | A line matching no pattern but matching this regex is appended to the message of the previous result (multi-line messages) |
| `ignore` | no | Lines matching these regexes are skipped (summary lines etc.) |
| `severity_map` | no | Tool's severity notation → `error`, `warning`, `info`. Case is ignored |
| `default_rule` | no | Rule name when `rule` is absent |

- `file` must have the same stem as the emitted RTL file name (`<module>.sv`) to map through the source map. The leading path does not matter.
- Results without `line` (findings on a whole file or whole design) cannot be mapped to a node and are sent to a person.
- To check a format, look at the output of `python3 -m pipeline.feedback.reports <name> <report file>`.

## Existing formats

| Name | Tool | Note |
| --- | --- | --- |
| `verilator` | Verilator lint | Same output as pipeline E1 |
| `iverilog` | Icarus Verilog | Compile and elaboration errors |

Formats for in-house tools (Superlint, Xprop, DFT, DCLint, synthesis, LEC) will be added when real report samples are received.
