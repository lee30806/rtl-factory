"""Python behavior fragment → SV fragment (module `"lang": "py"`).

Behavior fragments stay inside IR slots (the `body` of `comb`/`seq`, the `cond` of `fsm` transitions). The IR is not extracted from a single
Python file, so the source map is a single step from an SV line → (IR node, Python line inside the fragment).

A fragment is a cycle-level description that borrows Python syntax. CPython does not run it: this translator turns it into SV and
`pysim` executes it with the same meaning. Both use the width rules of this file (`Widths`).

Allowed:
- Statements: `x = e`, `x[i] = e`, `x[hi:lo] = e`, `mem[a] = e` (memory, seq only), `x op= e` (+ - & | ^ << >>), `if/elif/else`, `for i in range(a[, b])`,
  `pass`, docstrings. Translated to blocking (`=`) in `comb` and non-blocking (`<=`) in `seq`.
- Expressions: signals, constants (parameters, enum members), integers, True/False, + - * & | ^ ~ << >>, a single comparison (== != < <= > >=),
  and/or/not, `a if c else b`, `x[i]`, `x[hi:lo]` (both ends inclusive as in SV, constant range).
- Memory (`name` of a `memory` block): read and write one word with `mem[address]` (in `seq`, `mem[a] = e` → `mem[a] <= e;`).
  Part of a word is selected after putting the word into a signal. Writes beyond the depth are ignored and reads give 0 (X in SV).
- Helper functions: `cat(a, b, ...)` → `{a, b}`, `rep(n, x)` → `{n{x}}`, `u(w, v)` → constant of width w,
  `any_bits(x)` → `|x`, `all_bits(x)` → `&x`, `parity(x)` → `^x`.
- Module `functions`: a function is called in expressions as `f(a, b)` and has the width of its return type. A task is called in `comb` as the statement `t(a, out)`,
  with assignment targets (a signal or bit select, same width as the argument) in output argument positions. Arguments are positional; inputs are evaluated
  at the argument width. The body uses the same statements, but the only names are arguments, local variables (`vars`), constants and functions defined earlier,
  and everything is blocking (`=`). A function body returns its value with `return e`.

Semantics (unsigned values only):
- Widths follow IEEE 1800 rules. + - * & | ^ ~ and conditional expressions are computed at the context width (the widest of target and operands);
  comparisons at the wider of the two operands; the shift amount, concatenation elements, bit selects, reductions and operands of logical operators at their own width.
- However, integer literals have no width and follow the context width (unlike SV's 32-bit rule). A literal that does not fit the context width is an error.
  An integer inside a concatenation has no determinable width, so write it as `u(width, value)`.
- The translator writes every extension and truncation as a cast (`16'(a)`), so the emitted SV has no implicit width conversion.

One statement translates to exactly one SV statement (a block includes begin/end). No optimization or reordering between statements (synthesis does that).
`reads` and `writes` are computed from the AST.
"""
from __future__ import annotations

import ast
import io
import keyword
import re
import textwrap
import tokenize
from dataclasses import dataclass, field

# Reserved words used by the Python fragment syntax. Other Python reserved words (`del`, `is`, `from`, `class`, `lambda`, etc.) are common names in SV (parameter `del`),
# so to allow them as signal or parameter names unchanged, they are replaced only for parsing and restored to the original name in the AST.
_PY_GRAMMAR_KW = {"and", "or", "not", "if", "elif", "else", "for", "in", "return", "pass", "True", "False"}
_KW_PREFIX, _KW_SUFFIX = "__pykw_", "__"


def _mangle_keywords(src: str, expr: bool = False) -> str:
    """Replace name tokens that are Python reserved words unused by the fragment syntax with `__pykw_<name>__` (strings untouched, lines and columns kept)."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return src
    lines = src.splitlines(keepends=True)
    skip = {tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT}
    sig = [t for t in toks if t.type not in skip]
    starts = {tokenize.NEWLINE, tokenize.ENCODING}
    for i in range(len(sig) - 1, -1, -1):
        t = sig[i]
        if t.type != tokenize.NAME or not keyword.iskeyword(t.string) or t.string in _PY_GRAMMAR_KW or t.string == "None":
            continue
        at_start = not expr and (i == 0 or sig[i - 1].type in starts)   # an expression (eval) has no statements
        nxt = sig[i + 1].string if i + 1 < len(sig) else ""
        # a reserved word at the start of a statement (unsupported statements such as `while a:`) is left so it is reported as before. An assignment target name (`from = x`, `from[3] = x`) is a name.
        if at_start and not (nxt in ("=", "[", ".") or (len(nxt) >= 2 and nxt.endswith("=") and nxt not in ("==", "!=", "<=", ">="))):
            continue
        (r, c0), (_, c1) = t.start, t.end
        lines[r - 1] = lines[r - 1][:c0] + _KW_PREFIX + t.string + _KW_SUFFIX + lines[r - 1][c1:]
    return "".join(lines)


def _unmangle_keywords(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id.startswith(_KW_PREFIX) and n.id.endswith(_KW_SUFFIX):
            n.id = n.id[len(_KW_PREFIX):-len(_KW_SUFFIX)]
    return tree


def _py_parse(src: str, mode: str = "exec"):
    return _unmangle_keywords(ast.parse(_mangle_keywords(src, expr=mode == "eval"), mode=mode))


HELPERS = {"cat", "rep", "u", "any_bits", "all_bits", "parity"}
_BIN = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^",
        ast.LShift: "<<", ast.RShift: ">>"}
_CMP = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
_REDUCE = {"any_bits": "|", "all_bits": "&", "parity": "^"}
LOOP_W = 32   # loop variable (SV int)
_LIT = re.compile(r"^(\d+)?'([sS])?([bBoOdDhH])([0-9a-fA-F_xXzZ?]+)$")


class FragError(Exception):
    def __init__(self, message: str, line: int | None = None):
        super().__init__(f"Python fragment line {line}: {message}" if line else message)
        self.line = line


def mask(w: int) -> int:
    return (1 << w) - 1


# -- IR constants and types --
def parse_literal(s: str, width: int, consts: dict[str, int]) -> int:
    """SV constants such as reset values and parameter defaults: `8'hA5`, `1'b0`, `'0`, `'1`, decimal, constant names."""
    s = str(s).strip()
    if s in ("'0", "'b0"):
        return 0
    if s == "'1":
        return mask(width)
    if s in consts:
        return consts[s] & mask(width)
    if re.fullmatch(r"\d+", s):
        return int(s) & mask(width)
    m = _LIT.match(s)
    if not m:
        raise FragError(f"cannot read the constant: {s}")
    base = {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(3).lower()]
    digits = re.sub(r"[xXzZ?]", "0", m.group(4).replace("_", ""))
    return int(digits, base) & mask(width)


def clog2(v: int) -> int:
    """SV `$clog2`: exponent of the smallest power of two not below v ($clog2(0) = $clog2(1) = 0)."""
    return (v - 1).bit_length() if v > 1 else 0


def _clog2_arg(node: ast.expr) -> ast.expr | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == _CLOG2 \
            and len(node.args) == 1 and not node.keywords:
        return node.args[0]
    return None


def const_int(node: ast.expr, consts: dict[str, int] | None = None) -> int:
    """Constants in ranges, repeat counts, widths, etc.: integers, constant names with known values, + - *, `$clog2`."""
    if (arg := _clog2_arg(node)) is not None:
        return clog2(const_int(arg, consts))
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name) and consts and node.id in consts:
        return consts[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Pow):
        a, b = const_int(node.left, consts), const_int(node.right, consts)
        if isinstance(node.op, ast.Pow):   # memory depth 2**ADDR_WIDTH
            return a ** b
        return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b
    raise FragError("a constant integer is required", getattr(node, "lineno", None))


_CLOG2 = "__clog2__"   # `$clog2(...)` in a constant expression is read as a call of this name


def _const_expr(src: str) -> ast.expr:
    """Constant expressions such as type ranges and depths. Also reads `$clog2(N)` (common in frozen L1 port types: on 2026-10-22 in axis_async_fifo R6
    Python candidates failed every time because of `logic [$clog2(DEPTH):0]`). Other SV expressions that cannot be read as Python raise FragError."""
    try:
        return _py_parse(src.strip().replace("$clog2(", _CLOG2 + "("), mode="eval").body
    except SyntaxError:
        raise FragError(f"constant expression the Python fragment module cannot read: {src.strip()} (only + - * of integers and parameters, and $clog2. "
                        "Put other values in a local parameter and use its name)") from None


_TYPE = re.compile(r"(?:logic|bit|reg)(?:\s+unsigned)?(?:\s*\[(.+):(.+)\])?")


def type_width(t: str, consts: dict[str, int], enums: dict[str, int]) -> int:
    """Width of a type (as a value)."""
    t = t.strip()
    if t in enums:
        return enums[t]
    if t in ("int", "integer"):
        return 32
    m = _TYPE.fullmatch(t)
    if not m:
        raise FragError(f"type unknown to Python fragments: {t} (only logic [hi:lo], int, enum)")
    if m.group(1) is None:
        return 1
    hi, lo = (const_int(_const_expr(x), consts) for x in (m.group(1), m.group(2)))
    return abs(hi - lo) + 1


class Lin:
    """Linear form of parameters: sum of coefficient·name + constant. Widths are carried as parameter expressions so emitted casts are right for any parameter value."""
    __slots__ = ("terms", "const")

    def __init__(self, terms: dict[str, int] | None = None, const: int = 0):
        self.terms = {k: v for k, v in (terms or {}).items() if v}
        self.const = const

    @classmethod
    def of(cls, n: ast.expr, params: set[str], consts: dict[str, int]) -> "Lin":
        """params are names kept symbolic, consts are other constants with known values. `$clog2` of a parameter is kept as one term (`$clog2(expr)`)."""
        if (arg := _clog2_arg(n)) is not None:
            inner = cls.of(arg, params, consts)
            if not inner.terms:
                return cls(const=clog2(inner.const))
            name = f"$clog2({inner.sv()})"
            _CLOG2_TERMS[name] = inner
            return cls({name: 1})
        if isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool):
            return cls(const=n.value)
        if isinstance(n, ast.Name):
            if n.id in params:
                return cls({n.id: 1})
            if n.id in consts:
                return cls(const=consts[n.id])
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = cls.of(n.operand, params, consts)
            return v.scale(-1) if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
            a, b = cls.of(n.left, params, consts), cls.of(n.right, params, consts)
            return a + b if isinstance(n.op, ast.Add) else a - b
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mult):
            a, b = cls.of(n.left, params, consts), cls.of(n.right, params, consts)
            if a.terms and b.terms:
                raise FragError("a width expression must be linear in the parameters", getattr(n, "lineno", None))
            return b.scale(a.const) if not a.terms else a.scale(b.const)
        raise FragError("widths and ranges are only + - * expressions of integers and parameters", getattr(n, "lineno", None))

    def __add__(self, o: "Lin") -> "Lin":
        t = dict(self.terms)
        for k, v in o.terms.items():
            t[k] = t.get(k, 0) + v
        return Lin(t, self.const + o.const)

    def __sub__(self, o: "Lin") -> "Lin":
        return self + o.scale(-1)

    def scale(self, k: int) -> "Lin":
        return Lin({n: v * k for n, v in self.terms.items()}, self.const * k)

    def value(self, consts: dict[str, int]) -> int:
        def term(n):
            return consts[n] if n in consts else clog2(_CLOG2_TERMS[n].value(consts))
        return self.const + sum(v * term(n) for n, v in self.terms.items())

    def key(self) -> tuple:
        return tuple(sorted(self.terms.items())), self.const

    def sv(self) -> str:
        out = ""
        for n, v in sorted(self.terms.items()):
            term = n if abs(v) == 1 else f"{abs(v)}*{n}"
            out += (("-" if v < 0 else "+") if out else ("-" if v < 0 else "")) + term
        if self.const or not out:
            out += (f"+{self.const}" if self.const > 0 else str(self.const)) if out else str(self.const)
        return out


_CLOG2_TERMS: dict[str, "Lin"] = {}   # `$clog2(expr)` term name → inner expression (used when evaluating)

SymW = tuple   # width: maximum of several Lin (normalized tuple). None is an integer literal (follows context)


def w_const(n: int) -> SymW:
    return (Lin(const=n),)


def w_max(*ws: SymW | None) -> SymW | None:
    lins = [x for w in ws if w for x in w]
    if not lins:
        return None
    keep: dict[tuple, Lin] = {}
    for a in lins:
        if any((b - a).terms == {} and (b - a).const > 0 for b in lins):   # drop it if another is larger by a constant
            continue
        keep[a.key()] = a
    return tuple(keep[k] for k in sorted(keep))


def w_eq(a: SymW | None, b: SymW | None) -> bool:
    return (a and b and [x.key() for x in a] == [x.key() for x in b]) or (a is None and b is None)


def w_val(w: SymW | None, consts: dict[str, int]) -> int:
    return max(x.value(consts) for x in w) if w else 0


def w_sv(w: SymW) -> str:
    """SV constant expression of a width. A maximum is written as a conditional expression."""
    out = w[0].sv()
    for x in w[1:]:
        out = f"(({out}) > ({x.sv()}) ? ({out}) : ({x.sv()}))"
    return out


def w_cast(w: SymW) -> str:
    """Width to put before a cast: a number if constant, otherwise a parenthesized expression."""
    return str(w[0].const) if len(w) == 1 and not w[0].terms else f"({w_sv(w)})"


def operand_sym(w: SymW | None) -> SymW:
    """Width of a literal-only expression in a place computed at its own width."""
    return w or w_const(32)


def operand_w(w: int) -> int:
    return w or 32


ONE = w_const(1)


@dataclass
class Widths:
    """Name → width (parameter expression) and constant values of one module. The translator and the executor use the same rule (`self_sym`)."""
    sym: dict[str, SymW] = field(default_factory=dict)      # widths of signals read and written
    width: dict[str, int] = field(default_factory=dict)     # their values (at the current parameters)
    consts: dict[str, int] = field(default_factory=dict)    # values of parameters and enum members
    const_sym: dict[str, SymW] = field(default_factory=dict)
    enums: dict[str, int] = field(default_factory=dict)     # enum type → width
    params: set[str] = field(default_factory=set)
    mems: dict[str, SymW] = field(default_factory=dict)     # memory name → word width
    depth: dict[str, int] = field(default_factory=dict)     # memory name → depth
    fns: dict[str, dict] = field(default_factory=dict)      # function/task name → {"kind", "ret", "args": [(name, direction, width)], "vars"}
    ret: SymW | None = None                                  # return width while translating a function body
    rng: dict[str, tuple[int, int]] = field(default_factory=dict)   # name → values of the declared range [L:R] (1 bit is (0, 0))

    def type_range(self, t: str) -> tuple[int, int]:
        """Values of the declared range [L:R]. `logic [32:1]` is (32, 1); 1 bit, int and enum are (width-1, 0)."""
        t = t.strip()
        m = _TYPE.fullmatch(t)
        if m and m.group(1) is not None:
            return tuple(const_int(_const_expr(x), self.consts) for x in (m.group(1), m.group(2)))
        return (w_val(self.type_sym(t), self.consts) - 1, 0)

    def bit_pos(self, name: str, i: int) -> int:
        """Bit number i within the declared range → position in the value (LSB is 0). i-R for descending [L:R], R-i for ascending ([0:15])."""
        lo_, hi_ = self.rng.get(name, (None, None))
        if lo_ is None:
            return i
        return i - hi_ if lo_ >= hi_ else hi_ - i

    def type_sym(self, t: str) -> SymW:
        t = t.strip()
        if t in self.enums:
            return w_const(self.enums[t])
        if t in ("int", "integer"):
            return w_const(32)
        m = _TYPE.fullmatch(t)
        if not m:
            raise FragError(f"type unknown to Python fragments: {t} (only logic [hi:lo], int, enum)")
        if m.group(1) is None:
            return w_const(1)
        hi, lo = (Lin.of(_const_expr(x), self.params, self.consts) for x in (m.group(1), m.group(2)))
        d = hi - lo
        return ((d if d.value(self.consts) >= 0 else d.scale(-1)) + Lin(const=1),)

    @classmethod
    def of(cls, raw: dict, params: dict[str, str] | None = None) -> "Widths":
        w = cls()
        for t in raw.get("types", []):
            if t.get("kind") != "enum":
                raise FragError(f'Python fragment modules cannot use struct types yet ({t.get("name")})')
            w.enums[t["name"]] = type_width(t["base"], {}, {}) if t.get("base") else 32
            for i, mem in enumerate(t["members"]):
                w.consts[mem], w.const_sym[mem] = i, w_const(w.enums[t["name"]])
        for p in raw.get("params", []):
            pw = type_width(p["type"], w.consts, w.enums)
            w.consts[p["name"]] = parse_literal((params or {}).get(p["name"], p["default"]), pw, w.consts)
            w.const_sym[p["name"]] = w_const(pw)
            w.params.add(p["name"])
        for p in raw.get("ports", []):
            for s in p.get("signals", [p]):
                w.sym[s["name"]], w.rng[s["name"]] = w.type_sym(s["type"]), w.type_range(s["type"])
        for d in raw.get("domains", []):   # reset ports (comb fragments may read them)
            r = d.get("reset")
            for x in ([r, *r.get("extra", [])] if r else []):
                w.sym[x["port"]] = ONE
        for s in raw.get("signals", []):
            w.sym[s["name"]], w.rng[s["name"]] = w.type_sym(s["type"]), w.type_range(s["type"])
        for b in raw.get("blocks", []):
            if b.get("kind") == "fsm":
                w.sym[f'{b["state_name"]}_q'] = w_const(w.enums.get(b["state_type"], 32))
            elif b.get("kind") == "memory":
                w.mems[b["name"]] = w.type_sym(b["word_type"])
                w.depth[b["name"]] = const_int(_const_expr(str(b["depth"])), w.consts)
        for f in raw.get("functions", []):
            if f["name"] in HELPERS:
                raise FragError(f'function name {f["name"]} clashes with a helper function')
            w.fns[f["name"]] = {"kind": f["kind"], "ret": w.type_sym(f["ret"]) if f.get("ret") else None,
                                "args": [(a["name"], a["dir"], w.type_sym(a["type"])) for a in f["args"]],
                                "vars": [(v["name"], w.type_sym(v["type"])) for v in f.get("vars", [])],
                                "rng": {x["name"]: w.type_range(x["type"]) for x in [*f["args"], *f.get("vars", [])]}}
        w.width = {n: w_val(s, w.consts) for n, s in w.sym.items()}
        return w

    def fn_scope(self, name: str) -> "Widths":
        """Namespace of a function/task body: only arguments and local variables (no module signals or memories). Constants and earlier functions as usual."""
        f = self.fns[name]
        names = list(self.fns)
        w = Widths(sym={n: s for n, _, s in f["args"]} | dict(f["vars"]), consts=self.consts, const_sym=self.const_sym,
                   enums=self.enums, params=self.params, fns={k: self.fns[k] for k in names[:names.index(name)]}, ret=f["ret"],
                   rng=dict(f.get("rng", {})))
        w.width = {n: w_val(s, w.consts) for n, s in w.sym.items()}
        return w

    def name_sym(self, name: str, loops) -> SymW:
        if name in loops:
            return w_const(LOOP_W)
        if name in self.const_sym:
            return self.const_sym[name]
        if name in self.sym:
            return self.sym[name]
        raise FragError(f"unknown name {name}")

    def self_sym(self, n: ast.expr, loops=()) -> SymW | None:
        """Own width (parameter expression). An integer literal is None (follows context)."""
        if isinstance(n, ast.Name):
            return self.name_sym(n.id, loops)
        if isinstance(n, ast.Constant):
            return w_const(1) if isinstance(n.value, bool) else None
        if isinstance(n, ast.BinOp):
            if isinstance(n.op, (ast.LShift, ast.RShift)):
                return self.self_sym(n.left, loops)
            return w_max(self.self_sym(n.left, loops), self.self_sym(n.right, loops))
        if isinstance(n, ast.UnaryOp):
            return w_const(1) if isinstance(n.op, ast.Not) else self.self_sym(n.operand, loops)
        if isinstance(n, (ast.BoolOp, ast.Compare)):
            return w_const(1)
        if isinstance(n, ast.IfExp):
            return w_max(self.self_sym(n.body, loops), self.self_sym(n.orelse, loops))
        if isinstance(n, ast.Subscript):
            if isinstance(n.value, ast.Name) and n.value.id in self.mems:
                return self.mems[n.value.id]
            if isinstance(n.slice, ast.Slice):
                hi, lo = (Lin.of(x, self.params, self.consts) for x in (n.slice.lower, n.slice.upper))
                d = hi - lo
                return ((d if d.value(self.consts) >= 0 else d.scale(-1)) + Lin(const=1),)
            return w_const(1)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            f, a = n.func.id, n.args
            if f in self.fns:
                if self.fns[f]["kind"] != "function":
                    raise FragError(f"task {f} cannot be called in an expression (call it as a statement in comb)", n.lineno)
                return self.fns[f]["ret"]
            if f in ("cat", "rep"):
                parts = a if f == "cat" else a[1:2]
                ws = [self.self_sym(x, loops) for x in parts]
                if any(w is None for w in ws):
                    raise FragError(f"write integers inside {f} as u(width, value)", n.lineno)
                if any(len(w) != 1 for w in ws):
                    raise FragError(f"the element width of {f} depends on the maximum of a parameter. Slice the element to fix the width", n.lineno)
                total = Lin()
                for w in ws:
                    total = total + w[0]
                return (total if f == "cat" else total.scale(const_int(a[0], self.consts)),)
            if f == "u":
                return w_const(const_int(a[0], self.consts))
            return w_const(1)
        raise FragError(f"unsupported expression {type(n).__name__}", getattr(n, "lineno", None))

    def self_w(self, n: ast.expr, loops=()) -> int:
        """Value of the own width (at the current parameters). 0 for an integer literal."""
        return w_val(self.self_sym(n, loops), self.consts)

    def const(self, n: ast.expr, loops: dict[str, int] | None = None) -> int:
        return const_int(n, {**self.consts, **(loops or {})})


@dataclass
class Lowered:
    sv: str
    lines: list[tuple[int, int, int]] = field(default_factory=list)  # (SV start line, end line, Python line), counted from 1 within the fragment
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)


def parse_body(src: str) -> list[ast.stmt]:
    try:
        return _py_parse(textwrap.dedent(src).strip("\n")).body
    except SyntaxError as e:
        raise FragError(f"syntax error: {e.msg}", e.lineno) from None


def parse_expr(src: str) -> ast.expr:
    try:
        return _py_parse(src.strip(), mode="eval").body
    except SyntaxError as e:
        raise FragError(f"syntax error: {e.msg}", e.lineno) from None


def _lit(v: int, w: SymW, consts: dict[str, int], ln) -> str:
    """Constant of width w. If the width is a parameter expression it is written as a cast (whether the value fits is checked at the current parameter value)."""
    n = w_val(w, consts)
    if v < 0 or v > mask(n):
        raise FragError(f"integer {v} does not fit width {n}", ln)
    if len(w) == 1 and not w[0].terms:
        return f"{n}'h{v:X}" if v > 9 else f"{n}'d{v}"
    return f"{w_cast(w)}'({v})"


class _Tr:
    def __init__(self, kind: str, wd: Widths):
        self.kind, self.wd = kind, wd
        self.loops: list[str] = []
        self.reads: dict[str, None] = {}
        self.writes: dict[str, None] = {}
        self.out: list[str] = []
        self.map: list[tuple[int, int, int]] = []

    def sw(self, n: ast.expr) -> SymW | None:
        return self.wd.self_sym(n, self.loops)

    @staticmethod
    def ext(sv: str, w: SymW, ctx: SymW) -> str:
        return sv if w_eq(w, ctx) else f"{w_cast(ctx)}'({sv})"

    # -- expressions: SV expressions computed at width ctx (own width exactly ctx) --
    def expr(self, n: ast.expr, ctx: SymW) -> str:
        ln = getattr(n, "lineno", None)
        if isinstance(n, ast.Name):
            if n.id in HELPERS:
                raise FragError(f"helper function {n.id} can only be called", ln)
            if n.id in self.wd.mems:
                raise FragError(f"memory {n.id} is used one word at a time as {n.id}[address]", ln)
            if n.id not in self.wd.consts and n.id not in self.loops:
                if n.id not in self.wd.width:
                    raise FragError(f"unknown name {n.id}", ln)
                self.reads[n.id] = None
            return self.ext(n.id, self.sw(n), ctx)
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool):
                return self.ext("1'b1" if n.value else "1'b0", ONE, ctx)
            if isinstance(n.value, int):
                return _lit(n.value, ctx, self.wd.consts, ln)
            raise FragError(f"unsupported constant {n.value!r}", ln)
        if isinstance(n, ast.BinOp):
            op = _BIN.get(type(n.op))
            if op is None:
                raise FragError(f"unsupported operator {type(n.op).__name__}", ln)
            if op in ("<<", ">>"):
                return f"({self.expr(n.left, ctx)} {op} {self.expr(n.right, operand_sym(self.sw(n.right)))})"
            return f"({self.expr(n.left, ctx)} {op} {self.expr(n.right, ctx)})"
        if isinstance(n, ast.UnaryOp):
            if isinstance(n.op, ast.Not):
                return self.ext(f"(!{self.expr(n.operand, operand_sym(self.sw(n.operand)))})", ONE, ctx)
            if isinstance(n.op, ast.Invert):
                return f"(~{self.expr(n.operand, ctx)})"
            if isinstance(n.op, ast.USub):
                return f"(-{self.expr(n.operand, ctx)})"
            return self.expr(n.operand, ctx)
        if isinstance(n, ast.BoolOp):
            op = " && " if isinstance(n.op, ast.And) else " || "
            return self.ext("(" + op.join(self.expr(v, operand_sym(self.sw(v))) for v in n.values) + ")", ONE, ctx)
        if isinstance(n, ast.Compare):
            if len(n.ops) != 1 or type(n.ops[0]) not in _CMP:
                raise FragError("one comparison at a time, only == != < <= > >=", ln)
            w = operand_sym(w_max(self.sw(n.left), self.sw(n.comparators[0])))
            return self.ext(f"({self.expr(n.left, w)} {_CMP[type(n.ops[0])]} {self.expr(n.comparators[0], w)})", ONE, ctx)
        if isinstance(n, ast.IfExp):
            return f"({self.expr(n.test, operand_sym(self.sw(n.test)))} ? {self.expr(n.body, ctx)} : {self.expr(n.orelse, ctx)})"
        if isinstance(n, ast.Subscript):
            return self.ext(self.subscript(n), self.sw(n), ctx)
        if isinstance(n, ast.Call):
            return self.ext(self.call(n), self.sw(n), ctx)
        raise FragError(f"unsupported expression {type(n).__name__}", ln)

    def bound(self, n: ast.expr) -> str:
        """Range select ends and loop ranges: constants (integers, parameters, loop variables)."""
        names = {x.id for x in ast.walk(n) if isinstance(x, ast.Name)}
        if names - set(self.wd.consts) - set(self.loops):
            raise FragError("a range end must be a constant (integer, parameter, loop variable)", getattr(n, "lineno", None))
        if isinstance(n, ast.Constant):
            return str(const_int(n))
        if isinstance(n, ast.Name):
            return n.id
        if isinstance(n, ast.BinOp) and type(n.op) in (ast.Add, ast.Sub, ast.Mult):
            return f"({self.bound(n.left)} {_BIN[type(n.op)]} {self.bound(n.right)})"
        raise FragError("a range end must be a constant expression (only + - *)", getattr(n, "lineno", None))

    def _check_range(self, base: str, hi: ast.expr, lo: ast.expr, ln: int) -> None:
        """Error if a constant bit select goes outside the declared range [L:R]. Emitted as is, the design model (0) and RTL would differ and be
        misclassified as a generator bug (RTLLM adder_pipe_64bit: [63:48] on a 32-bit signal)."""
        if base not in self.wd.rng:
            return
        try:
            h, l = self.wd.const(hi, {}), self.wd.const(lo, {})
        except Exception:
            return   # not checked if not constant, such as a loop variable
        L, R = self.wd.rng[base]
        lo_b, hi_b = min(L, R), max(L, R)
        if not (lo_b <= h <= hi_b and lo_b <= l <= hi_b):
            sel = f"[{h}]" if h == l else f"[{h}:{l}]"
            raise FragError(f"{base}{sel}: bit select outside the declared range [{L}:{R}]", ln)

    def subscript(self, n: ast.Subscript, target: bool = False) -> str:
        ln = n.lineno
        if isinstance(n.value, ast.Subscript) and isinstance(n.value.value, ast.Name) and n.value.value.id in self.wd.mems:
            raise FragError("part of a memory word cannot be selected. Read the word into a signal, then select", ln)
        if not isinstance(n.value, ast.Name) or (n.value.id not in self.wd.width and n.value.id not in self.wd.mems):
            raise FragError("bit select only on a signal name", ln)
        base = n.value.id
        if base in self.wd.mems:
            if isinstance(n.slice, ast.Slice):
                raise FragError("a memory is accessed one word at a time as mem[address]", ln)
            if target and self.kind != "seq":
                raise FragError("memory writes only in seq blocks", ln)
        if target:
            self.writes[base] = None
        else:
            self.reads[base] = None
        if isinstance(n.slice, ast.Slice):
            s = n.slice
            if s.lower is None or s.upper is None or s.step is not None:
                raise FragError("a range select is x[hi:lo] (both ends included, constants)", ln)
            if self.loops and ({x.id for x in ast.walk(s) if isinstance(x, ast.Name)} & set(self.loops)):
                raise FragError("a loop variable cannot be used as a range end (use one bit at a time, x[i])", ln)
            self._check_range(base, s.lower, s.upper, ln)
            return f"{base}[{self.bound(s.lower)}:{self.bound(s.upper)}]"
        idx = n.slice
        if isinstance(idx, ast.Constant) and isinstance(idx.value, int):
            self._check_range(base, idx, idx, ln)
        if isinstance(idx, ast.Constant) and isinstance(idx.value, int):
            return f"{base}[{idx.value}]"
        return f"{base}[{self.expr(idx, operand_sym(self.sw(idx)))}]"

    def args_sv(self, f: str, n: ast.Call) -> str:
        """Arguments of a function/task call: inputs are evaluated at the argument width, outputs are assignment targets of the same width."""
        spec = self.wd.fns[f]["args"]
        if len(n.args) != len(spec) or n.keywords:
            raise FragError(f"{f} takes {len(spec)} positional arguments", n.lineno)
        out = []
        for (an, ad, aw), x in zip(spec, n.args):
            if ad == "output":
                lhs, lw = self.target(x)
                if not w_eq(lw, aw):
                    raise FragError(f"a target of a different width is passed to output argument {an} of {f}", n.lineno)
                out.append(lhs)
                continue
            ctx = w_max(aw, self.sw(x))
            sv = self.expr(x, ctx)
            out.append(sv if w_eq(ctx, aw) else f"{w_cast(aw)}'({sv})")
        return ", ".join(out)

    def call(self, n: ast.Call) -> str:
        ln = n.lineno
        f = n.func.id if isinstance(n.func, ast.Name) else None
        if f in self.wd.fns and self.wd.fns[f]["kind"] == "function":
            return f"{f}({self.args_sv(f, n)})"
        if f not in HELPERS or n.keywords:
            raise FragError(f"only {sorted(HELPERS)} and the module's functions can be called", ln)
        a = n.args
        if f == "cat":
            if len(a) < 2:
                raise FragError("cat needs two or more", ln)
            self.sw(n)
            return "{" + ", ".join(self.expr(x, self.sw(x)) for x in a) + "}"
        if f == "rep":
            if len(a) != 2:
                raise FragError("rep(count, value)", ln)
            self.sw(n)
            return f"{{{self.wd.const(a[0])}{{{self.expr(a[1], self.sw(a[1]))}}}}}"
        if f == "u":
            if len(a) != 2:
                raise FragError("u(width, value)", ln)
            w, v = self.wd.const(a[0]), self.wd.const(a[1])
            if w < 1:
                raise FragError(f"u({w}, {v}): the width must be at least 1", ln)
            return _lit(v, w_const(w), self.wd.consts, ln)
        if len(a) != 1:
            raise FragError(f"{f}(value)", ln)
        return f"({_REDUCE[f]}{self.expr(a[0], operand_sym(self.sw(a[0])))})"

    # -- statements --
    def target(self, t: ast.expr) -> tuple[str, SymW]:
        if isinstance(t, ast.Name):
            if t.id in self.wd.mems:
                raise FragError(f"memory {t.id} is used one word at a time as {t.id}[address]", t.lineno)
            if t.id in self.wd.consts or t.id in self.loops or t.id in HELPERS or t.id not in self.wd.width:
                raise FragError(f"cannot write to {t.id}", t.lineno)
            self.writes[t.id] = None
            return t.id, self.wd.sym[t.id]
        if isinstance(t, ast.Subscript):
            return self.subscript(t, target=True), self.sw(t)
        raise FragError("an assignment target is a signal name or a bit select of it", getattr(t, "lineno", None))

    def assign(self, t: ast.expr, val: ast.expr, pad: str) -> None:
        op = "<=" if self.kind == "seq" else "="   # comb, function and task bodies are blocking
        lhs, lw = self.target(t)
        ctx = w_max(lw, self.sw(val))
        rhs = self.expr(val, ctx)
        if not w_eq(ctx, lw):
            rhs = f"{w_cast(lw)}'({rhs})"   # truncate explicitly if the context width is wider than the target
        self.out.append(f"{pad}{lhs} {op} {rhs};")

    def stmts(self, body: list[ast.stmt], depth: int) -> None:
        for s in body:
            start = len(self.out) + 1
            self.stmt(s, depth)
            self.map.append((start, len(self.out), s.lineno))

    def stmt(self, s: ast.stmt, depth: int) -> None:
        pad = "  " * depth
        if isinstance(s, ast.Assign):
            if len(s.targets) != 1:
                raise FragError("one assignment at a time", s.lineno)
            self.assign(s.targets[0], s.value, pad)
        elif isinstance(s, ast.AugAssign):
            if type(s.op) not in _BIN or isinstance(s.op, ast.Mult):
                raise FragError("x op= e only for + - & | ^ << >>", s.lineno)
            cur = ast.Subscript(s.target.value, s.target.slice, ast.Load()) if isinstance(s.target, ast.Subscript) \
                else ast.Name(getattr(s.target, "id", ""), ast.Load())
            ast.copy_location(cur, s.target)
            self.assign(s.target, ast.copy_location(ast.BinOp(cur, s.op, s.value), s), pad)
        elif isinstance(s, ast.If):
            self.out.append(f"{pad}if ({self.expr(s.test, operand_sym(self.sw(s.test)))}) begin")
            self.stmts(s.body, depth + 1)
            orelse = s.orelse
            while len(orelse) == 1 and isinstance(orelse[0], ast.If):   # elif
                e = orelse[0]
                start = len(self.out) + 1
                self.out.append(f"{pad}end else if ({self.expr(e.test, operand_sym(self.sw(e.test)))}) begin")
                self.map.append((start, start, e.lineno))
                self.stmts(e.body, depth + 1)
                orelse = e.orelse
            if orelse:
                self.out.append(f"{pad}end else begin")
                self.stmts(orelse, depth + 1)
            self.out.append(f"{pad}end")
        elif isinstance(s, ast.For):
            if not (isinstance(s.target, ast.Name) and isinstance(s.iter, ast.Call) and isinstance(s.iter.func, ast.Name)
                    and s.iter.func.id == "range" and 1 <= len(s.iter.args) <= 2 and not s.orelse):
                raise FragError("loops only as for i in range(end) or range(start, end)", s.lineno)
            v = s.target.id
            if v in self.wd.consts or v in self.wd.width or v in self.loops:
                raise FragError(f"loop variable name {v} clashes with another name", s.lineno)
            args = s.iter.args
            lo, hi = (self.bound(args[0]), self.bound(args[1])) if len(args) == 2 else ("0", self.bound(args[0]))
            self.loops.append(v)
            self.out.append(f"{pad}for (int {v} = {lo}; {v} < {hi}; {v}++) begin")
            self.stmts(s.body, depth + 1)
            self.out.append(f"{pad}end")
            self.loops.pop()
        elif isinstance(s, ast.Return):
            if self.kind != "function" or s.value is None:
                raise FragError("return e only in function bodies", s.lineno)
            ctx = w_max(self.wd.ret, self.sw(s.value))
            sv = self.expr(s.value, ctx)
            if not w_eq(ctx, self.wd.ret):
                sv = f"{w_cast(self.wd.ret)}'({sv})"   # truncate explicitly if the context width is wider than the return width
            self.out.append(f"{pad}return {sv};")
        elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and isinstance(s.value.func, ast.Name) \
                and s.value.func.id in self.wd.fns:
            f = s.value.func.id
            if self.wd.fns[f]["kind"] != "task" or self.kind not in ("comb", "task"):
                raise FragError(f"only tasks of comb blocks and task bodies can be called as statements: {f}", s.lineno)
            self.out.append(f"{pad}{f}({self.args_sv(f, s.value)});")
        elif isinstance(s, ast.Pass):
            self.out.append(f"{pad};")
        elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str):
            text = s.value.value.strip().splitlines()
            self.out.append(f"{pad}// {text[0] if text else ''}")   # docstring
        else:
            raise FragError(f"unsupported statement {type(s).__name__}", s.lineno)


def lower_body(src: str, kind: str, wd: Widths) -> Lowered:
    """Python body of a `comb`/`seq` block → SV body with line mapping, reads, writes."""
    tr = _Tr(kind, wd)
    tr.stmts(parse_body(src), 0)
    if not tr.out:
        raise FragError("empty fragment")
    return Lowered("\n".join(tr.out), tr.map, list(tr.reads), list(tr.writes))


def lower_expr(src: str, wd: Widths) -> tuple[str, list[str]]:
    """An expression such as an `fsm` transition condition → (SV expression, reads). Computed at its own width."""
    tr = _Tr("comb", wd)
    n = parse_expr(src)
    sv = tr.expr(n, operand_sym(tr.sw(n)))
    return sv, list(tr.reads)


def lower_module(raw: dict) -> tuple[dict, list[tuple[str, str]], dict[str, list[tuple[int, int, int]]]]:
    """IR of a `lang: py` module → SV fragment IR. (lowered IR, [(node, error)], {fragment node: line mapping})

    reads/writes are filled with computed values. A failed fragment keeps its source and only the error is recorded (the Validator reports it as V4).
    """
    import copy

    out = copy.deepcopy(raw)
    errs: list[tuple[str, str]] = []
    maps: dict[str, list[tuple[int, int, int]]] = {}
    try:
        wd = Widths.of(raw)
    except (FragError, KeyError, TypeError, AttributeError) as e:
        return out, [("types", f"cannot determine widths of the Python fragment: {e}")], maps
    for f in out.get("functions", []):
        node = f'functions/{f.get("name")}'
        try:
            tr = _Tr(f["kind"], wd.fn_scope(f["name"]))
            tr.stmts(parse_body(f["body"]), 0)
            f["body"] = "\n".join(tr.out)
            maps[f"{node}/body"] = tr.map
        except FragError as e:
            errs.append((node, str(e)))
    for b in out.get("blocks", []):
        if not isinstance(b, dict):
            continue
        node = f'blocks/{b.get("id")}'
        try:
            if b.get("kind") in ("comb", "seq") and isinstance(b.get("body"), str):
                lw = lower_body(b["body"], b["kind"], wd)
                b["body"], b["reads"], b["writes"] = lw.sv, lw.reads, lw.writes
                maps[f"{node}/body"] = lw.lines
            elif b.get("kind") == "fsm":
                reads: dict[str, None] = {}
                for tr in b.get("transitions", []):
                    try:
                        tr["cond"], r = lower_expr(tr["cond"], wd)
                    except FragError as e:
                        errs.append((f'{node}/transitions/{tr.get("id")}', str(e)))
                        continue
                    reads.update(dict.fromkeys(r))
                b["reads"] = list(reads)
        except FragError as e:
            errs.append((node, str(e)))
    return out, errs, maps
