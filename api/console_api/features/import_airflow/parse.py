"""Static analysis of Airflow DAG files. Uses only `ast`: uploaded code is never imported, compiled or executed."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any

SQL_OPERATORS = {"SQLExecuteQueryOperator", "TrinoOperator", "PostgresOperator"}
NOOP_OPERATORS = {"EmptyOperator", "DummyOperator"}
STUB_SQL = "SELECT 1"
MAX_FILE_BYTES = 1_000_000

PRESETS = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
    "@quarterly": "0 0 1 */3 *",
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
}

# Airflow template variables mapped to Trino Console ${param}s, with the default used when no value is supplied.
TEMPLATE_VARS = {
    "ds": "1970-01-01",
    "ds_nodash": "19700101",
    "data_interval_start": "1970-01-01 00:00:00",
    "data_interval_end": "1970-01-02 00:00:00",
    "logical_date": "1970-01-01 00:00:00",
    "ts": "1970-01-01T00:00:00",
    "ts_nodash": "19700101T000000",
    "prev_ds": "1969-12-31",
    "next_ds": "1970-01-02",
}
_VAR_ALT = "|".join(sorted(TEMPLATE_VARS, key=len, reverse=True))
_QUOTED_VAR = re.compile(r"(['\"])\{\{\s*(" + _VAR_ALT + r")\s*\}\}\1")
_BARE_VAR = re.compile(r"\{\{\s*(" + _VAR_ALT + r")\s*\}\}")
_ANY_JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)
_EMBEDDED = re.compile(r"'[^']*\$\{[A-Za-z_]+\}[^']*'")


@dataclass
class Task:
    key: str  # task_id
    operator: str
    statements: list[str]
    params: dict[str, Any] = field(default_factory=dict)
    retries: int | None = None
    stub: bool = False
    warnings: list[str] = field(default_factory=list)
    line: int = 0


@dataclass(eq=False)
class Dag:
    dag_id: str
    file: str
    cron: str | None = None
    schedule_source: str | None = None
    retries: int | None = None
    tasks: dict[str, Task] = field(default_factory=dict)
    edges: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    line: int = 0


# ---------------------------------------------------------------- helpers


def convert_jinja(sql: str) -> tuple[str, dict[str, Any], list[str]]:
    """{{ ds }} -> ${ds}. Quoted '{{ ds }}' loses its quotes because ${} is substituted as a SQL literal."""
    params: dict[str, Any] = {}
    warnings: list[str] = []

    def sub(m: re.Match[str]) -> str:
        name = m.group(2) if m.re is _QUOTED_VAR else m.group(1)
        params[name] = TEMPLATE_VARS[name]
        return "${" + name + "}"

    out = _QUOTED_VAR.sub(sub, sql)
    out = _BARE_VAR.sub(sub, out)
    if _EMBEDDED.search(out):
        warnings.append("a template variable sits inside a larger string literal; review the converted SQL")
    for m in _ANY_JINJA.finditer(out):
        warnings.append(f"unsupported Jinja left unchanged: {m.group(0)[:60]}")
    if "${" in sql:
        warnings.append("SQL already contains '${': it will be treated as a Trino Console parameter")
    return out, params, warnings


def split_statements(sql: str) -> list[str]:
    """Split on top-level semicolons (outside quotes and comments)."""
    out: list[str] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    quote: str | None = None
    while i < n:
        c = sql[i]
        if quote:
            buf.append(c)
            if c == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    buf.append(sql[i + 1])
                    i += 1
                else:
                    quote = None
        elif c in "'\"":
            quote = c
            buf.append(c)
        elif c == "-" and sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            buf.append(sql[i:j])
            i = j - 1
        elif c == "/" and sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            buf.append(sql[i:j])
            i = j - 1
        elif c == ";":
            s = "".join(buf).strip()
            if s:
                out.append(s)
            buf = []
        else:
            buf.append(c)
        i += 1
    s = "".join(buf).strip()
    if s:
        out.append(s)
    return [s for s in out if _has_code(s)]


def _has_code(s: str) -> bool:
    return bool(re.sub(r"--[^\n]*|/\*.*?\*/", "", s, flags=re.S).strip())


def _name_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def schedule_to_cron(value: ast.expr | None, consts: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Return (cron, source_text, warning)."""
    if value is None:
        return None, None, None
    v = _const(value, consts)
    if isinstance(v, str):
        s = v.strip()
        if s in PRESETS:
            return PRESETS[s], s, None
        if s in ("@once", "None", ""):
            return None, s, None if s != "@once" else "@once schedules run once; no schedule created"
        if s.startswith("@"):
            return None, s, f"unsupported schedule preset {s}"
        if len(s.split()) == 5:
            return s, s, None
        return None, s, f"unrecognised schedule {s!r}"
    if isinstance(value, ast.Constant) and value.value is None:
        return None, None, None
    if isinstance(value, ast.Call):
        fn = _name_of(value.func)
        if fn == "timedelta":
            return _timedelta_cron(value)
        if value.args and isinstance(value.args[0], ast.Constant) and isinstance(value.args[0].value, str):
            s = value.args[0].value.strip()
            if len(s.split()) == 5:  # CronTriggerTimetable("0 3 * * *") and friends
                return s, s, None
        return None, None, f"unsupported schedule expression {fn or 'call'}(...)"
    return None, None, "unsupported (dynamic) schedule"


def _timedelta_cron(call: ast.Call) -> tuple[str | None, str | None, str | None]:
    vals: dict[str, int] = {}
    for k in call.keywords:
        if k.arg and isinstance(k.value, ast.Constant) and isinstance(k.value.value, int):
            vals[k.arg] = k.value.value
    src = ast.unparse(call)
    only = [k for k, v in vals.items() if v]
    if len(only) == 1:
        unit, n = only[0], vals[only[0]]
        if unit == "minutes" and 1 <= n < 60 and 60 % n == 0:
            return f"*/{n} * * * *", src, None
        if unit == "hours" and 1 <= n < 24 and 24 % n == 0:
            return ("0 * * * *" if n == 1 else f"0 */{n} * * *"), src, None
        if unit == "days" and n == 1:
            return "0 0 * * *", src, None
        if unit == "weeks" and n == 1:
            return "0 0 * * 0", src, None
    return None, src, f"timedelta schedule {src} has no exact cron equivalent"


def _const(node: ast.AST | None, consts: dict[str, Any]) -> Any:
    """Literal value of a string/int/None constant, a module constant Name, or implicit-concatenated BinOp(+)."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _const(node.left, consts), _const(node.right, consts)
        if isinstance(a, str) and isinstance(b, str):
            return a + b
    return None


def _is_dag_call(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and _name_of(node.func) == "DAG"


def _is_dag_decorator(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        return _name_of(node.func) == "dag"
    return isinstance(node, ast.Name) and node.id == "dag"


def _op_class(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        n = _name_of(node.func)
        if n and (n.endswith("Operator") or n in SQL_OPERATORS):
            return n
    return None


# ---------------------------------------------------------------- analysis


class _Analyzer:
    def __init__(self, filename: str, tree: ast.Module, sql_files: dict[str, str]) -> None:
        self.file = filename
        self.tree = tree
        self.sql_files = sql_files
        self.consts: dict[str, Any] = {}
        self.dags: list[Dag] = []
        self.dag_vars: dict[str, Dag] = {}
        self.task_vars: dict[str, tuple[Dag, str]] = {}
        self.stack: list[Dag] = []
        self.loop_depth = 0
        self.file_warnings: list[str] = []
        self._task_n = 0

    # ---- pass 1: constants, DAGs, tasks
    def run(self) -> tuple[list[Dag], list[str]]:
        for st in self.tree.body:
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                v = _const(st.value, self.consts)
                if isinstance(v, (str, int)) and not isinstance(v, bool):
                    self.consts[st.targets[0].id] = v
        for st in self.tree.body:
            self.visit(st)
        if not self.dags and not self.file_warnings:
            self.file_warnings.append("no DAG(...) definition found")
        # pass 2: dependencies
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Expr):
                self.deps_stmt(node.value)
        return self.dags, self.file_warnings

    def cur(self) -> Dag | None:
        if self.stack:
            return self.stack[-1]
        return self.dags[0] if len(self.dags) == 1 else None

    def new_dag(self, call: ast.Call, fallback: str | None) -> Dag:
        id_node = call.args[0] if call.args else _kw(call, "dag_id")
        dag_id = _const(id_node, self.consts)
        warn: list[str] = []
        if not isinstance(dag_id, str) or not dag_id:
            dag_id = fallback or f"dag_{len(self.dags) + 1}"
            warn.append(f"dag_id is not a literal; using {dag_id!r}")
        dag = Dag(dag_id=dag_id, file=self.file, line=call.lineno, warnings=warn)
        sched = _kw(call, "schedule")
        if sched is None:
            sched = _kw(call, "schedule_interval")
        dag.cron, dag.schedule_source, w = schedule_to_cron(sched, self.consts)
        if w:
            dag.warnings.append(w)
        da = _kw(call, "default_args")
        if isinstance(da, ast.Dict):
            for k, v in zip(da.keys, da.values, strict=False):
                if isinstance(k, ast.Constant) and k.value == "retries" and isinstance(v, ast.Constant):
                    if isinstance(v.value, int) and not isinstance(v.value, bool):
                        dag.retries = v.value
        self.dags.append(dag)
        return dag

    def visit(self, node: ast.AST) -> None:
        if isinstance(node, (ast.With, ast.AsyncWith)):
            pushed = 0
            for item in node.items:
                if _is_dag_call(item.context_expr):
                    var = item.optional_vars.id if isinstance(item.optional_vars, ast.Name) else None
                    dag = self.new_dag(item.context_expr, var)  # type: ignore[arg-type]
                    if var:
                        self.dag_vars[var] = dag
                    self.stack.append(dag)
                    pushed += 1
            for st in node.body:
                self.visit(st)
            for _ in range(pushed):
                self.stack.pop()
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decos = [d for d in node.decorator_list if _is_dag_decorator(d)]
            if decos:
                d = decos[0]
                call = d if isinstance(d, ast.Call) else ast.Call(func=d, args=[], keywords=[])
                ast.copy_location(call, d)
                if _kw(call, "dag_id") is None and not call.args:
                    call.keywords.append(ast.keyword(arg="dag_id", value=ast.Constant(value=node.name)))
                dag = self.new_dag(call, node.name)
                dag.warnings.append("@dag decorated function: only operator calls are analysed (@task skipped)")
                self.stack.append(dag)
                for st in node.body:
                    self.visit(st)
                self.stack.pop()
                return
            if any(_name_of(d.func if isinstance(d, ast.Call) else d) == "task" for d in node.decorator_list):
                dag = self.cur()
                msg = f"@task function {node.name!r} is not supported (TaskFlow); no job created"
                (dag.warnings if dag else self.file_warnings).append(msg)
            for st in node.body:
                self.visit(st)
            return
        if isinstance(node, ast.Assign):
            call = node.value
            if _is_dag_call(call):
                var = node.targets[0].id if isinstance(node.targets[0], ast.Name) else None
                dag = self.new_dag(call, var)  # type: ignore[arg-type]
                if var:
                    self.dag_vars[var] = dag
                return
            if _op_class(call):
                var = node.targets[0].id if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) else None
                self.add_task(call, var)  # type: ignore[arg-type]
                return
        if isinstance(node, ast.Expr) and _op_class(node.value):
            self.add_task(node.value, None)  # type: ignore[arg-type]
            return
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            self.loop_depth += 1
            for ch in ast.iter_child_nodes(node):
                self.visit(ch)
            self.loop_depth -= 1
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            self.loop_depth += 1
            for sub in ast.walk(node):
                if _op_class(sub):
                    self.add_task(sub, None)  # type: ignore[arg-type]
            self.loop_depth -= 1
            return
        for ch in ast.iter_child_nodes(node):
            self.visit(ch)

    def add_task(self, call: ast.Call, var: str | None) -> None:
        cls = _op_class(call) or "Operator"
        dag_node = _kw(call, "dag")
        dag = self.dag_vars.get(dag_node.id) if isinstance(dag_node, ast.Name) else None
        dag = dag or self.cur()
        if dag is None:
            self.file_warnings.append(f"{cls} at line {call.lineno} does not belong to a known DAG; skipped")
            return
        warns: list[str] = []
        tid = _const(_kw(call, "task_id"), self.consts)
        if not isinstance(tid, str) or not tid:
            self._task_n += 1
            tid = var or f"task_{self._task_n}"
            warns.append(f"task_id is not a literal; using {tid!r}")
        if tid in dag.tasks:
            dag.warnings.append(f"duplicate task_id {tid!r} (line {call.lineno}); later definition ignored")
            return
        if self.loop_depth:
            warns.append("defined inside a loop or comprehension; only one job is created for it")
        task = Task(key=tid, operator=cls, statements=[], warnings=warns, line=call.lineno)
        r = _kw(call, "retries")
        if isinstance(r, ast.Constant) and isinstance(r.value, int) and not isinstance(r.value, bool):
            task.retries = r.value
        elif dag.retries is not None:
            task.retries = dag.retries
        if cls in SQL_OPERATORS or _kw(call, "sql") is not None:
            self.fill_sql(task, _kw(call, "sql"))
        elif cls in NOOP_OPERATORS:
            task.statements, task.stub = [STUB_SQL], True
        else:
            task.statements, task.stub = [STUB_SQL], True
            task.warnings.append(f"{cls} cannot be converted; stubbed with {STUB_SQL!r}")
        if var:
            self.task_vars[var] = (dag, tid)
        dag.tasks[tid] = task

    def fill_sql(self, task: Task, node: ast.expr | None) -> None:
        def stub(why: str) -> None:
            task.statements, task.stub = [STUB_SQL], True
            task.warnings.append(f"{why}; stubbed with {STUB_SQL!r}")

        if node is None:
            return stub("no sql= argument")
        raw: list[str] = []
        items = node.elts if isinstance(node, (ast.List, ast.Tuple)) else [node]
        for it in items:
            v = _const(it, self.consts)
            if not isinstance(v, str):
                return stub(f"sql is dynamic ({type(it).__name__}); it cannot be resolved statically")
            raw.append(v)
        texts: list[str] = []
        for v in raw:
            path = v.strip()
            if re.fullmatch(r"[\w./\\-]+\.sql", path):
                body = self.lookup_sql_file(path)
                if body is None:
                    return stub(f"SQL file {path!r} was not uploaded")
                texts.append(body)
            else:
                texts.append(v)
        out: list[str] = []
        for t in texts:
            conv, params, warns = convert_jinja(t)
            task.params.update(params)
            task.warnings.extend(warns)
            out.extend(split_statements(conv))
        if not out:
            return stub("sql is empty")
        task.statements = out

    def lookup_sql_file(self, path: str) -> str | None:
        p = path.replace("\\", "/").lstrip("./")
        if p in self.sql_files:
            return self.sql_files[p]
        base = p.rsplit("/", 1)[-1]
        for k, v in self.sql_files.items():
            if k == base or k.endswith("/" + p) or p.endswith("/" + k) or k.rsplit("/", 1)[-1] == base:
                return v
        return None

    # ---- pass 2: dependencies
    def ref(self, node: ast.AST) -> tuple[set[tuple[Dag, str]], set[tuple[Dag, str]]] | None:
        """(heads, tails) of a dependency expression."""
        if isinstance(node, ast.Name):
            t = self.task_vars.get(node.id)
            if t is None:
                self.unresolved(node.id, node)
                return None
            return {t}, {t}
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            heads: set[tuple[Dag, str]] = set()
            tails: set[tuple[Dag, str]] = set()
            for e in node.elts:
                r = self.ref(e)
                if r:
                    heads |= r[0]
                    tails |= r[1]
            return (heads, tails) if heads else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.RShift, ast.LShift)):
            return self.binop(node)
        if isinstance(node, ast.Call):
            op = _op_class(node)
            if op:  # inline operator inside an expression, e.g. a >> SomeOperator(...)
                self.add_task(node, None)
                dag = self.cur()
                tid = _const(_kw(node, "task_id"), self.consts)
                if dag and isinstance(tid, str) and tid in dag.tasks:
                    return {(dag, tid)}, {(dag, tid)}
            fn = _name_of(node.func)
            if fn == "chain":
                return self.chain(node)
            self.unresolved(ast.unparse(node)[:40], node)
            return None
        self.unresolved(ast.unparse(node)[:40], node)
        return None

    def unresolved(self, what: str, node: ast.AST) -> None:
        dag = self.cur()
        msg = f"dependency reference {what!r} (line {getattr(node, 'lineno', '?')}) is not a known task; ignored"
        (dag.warnings if dag else self.file_warnings).append(msg)

    def link(self, tails: set[tuple[Dag, str]], heads: set[tuple[Dag, str]]) -> None:
        for d1, a in sorted(tails, key=lambda x: x[1]):
            for d2, b in sorted(heads, key=lambda x: x[1]):
                if d1 is not d2:
                    d1.warnings.append(f"edge {a} -> {b} crosses DAGs; ignored")
                    continue
                if a == b:
                    d1.warnings.append(f"self dependency on {a}; ignored")
                elif (a, b) not in d1.edges:
                    d1.edges.append((a, b))

    def binop(self, node: ast.BinOp) -> tuple[set[tuple[Dag, str]], set[tuple[Dag, str]]] | None:
        left, right = self.ref(node.left), self.ref(node.right)
        if isinstance(node.op, ast.LShift):
            left, right = right, left  # a << b  ==  b >> a
            if left is None or right is None:
                return left if right is None else right
            self.link(left[1], right[0])
            return left[0], right[1]
        if left is None or right is None:
            return left if right is None else right
        self.link(left[1], right[0])
        return left[0], right[1]

    def chain(self, call: ast.Call) -> tuple[set[tuple[Dag, str]], set[tuple[Dag, str]]] | None:
        args: list[ast.expr] = []
        for a in call.args:
            if isinstance(a, ast.Starred):
                dag = self.cur()
                (dag.warnings if dag else self.file_warnings).append(
                    f"chain(*...) at line {call.lineno} is dynamic; ignored")
                return None
            args.append(a)
        refs = [(a, self.ref(a)) for a in args]
        refs = [(a, r) for a, r in refs if r is not None]
        for (a, ra), (b, rb) in zip(refs, refs[1:], strict=False):
            if (
                isinstance(a, (ast.List, ast.Tuple)) and isinstance(b, (ast.List, ast.Tuple))
                and len(a.elts) == len(b.elts)
            ):  # Airflow pairs equal-length lists element-wise
                for x, y in zip(a.elts, b.elts, strict=True):
                    rx, ry = self.ref(x), self.ref(y)
                    if rx and ry:
                        self.link(rx[1], ry[0])
            else:
                self.link(ra[1], rb[0])
        if not refs:
            return None
        return refs[0][1][0], refs[-1][1][1]

    def deps_stmt(self, node: ast.AST) -> None:
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.RShift, ast.LShift)):
            self.binop(node)
        elif isinstance(node, ast.Call):
            fn = _name_of(node.func)
            if fn == "chain" and not isinstance(node.func, ast.Attribute):
                self.chain(node)
            elif fn == "cross_downstream" and len(node.args) == 2:
                a, b = self.ref(node.args[0]), self.ref(node.args[1])
                if a and b:
                    self.link(a[1], b[0])
            elif fn in ("set_downstream", "set_upstream") and isinstance(node.func, ast.Attribute) and node.args:
                me, other = self.ref(node.func.value), self.ref(node.args[0])
                if me and other:
                    if fn == "set_downstream":
                        self.link(me[1], other[0])
                    else:
                        self.link(other[1], me[0])


def parse_file(filename: str, source: str, sql_files: dict[str, str] | None = None) -> tuple[list[Dag], list[str]]:
    """Analyse one .py file. Returns (dags, file-level warnings). Never executes the source."""
    try:
        tree = ast.parse(source, filename=filename)
    except (SyntaxError, ValueError) as e:
        return [], [f"cannot parse {filename}: {e}"]
    return _Analyzer(filename, tree, sql_files or {}).run()


_DAG_HINT = re.compile(r"\bDAG\b|@dag\b|\bdag\s*\(")


def analyze(files: dict[str, bytes]) -> dict[str, Any]:
    """files: name -> bytes of .py and .sql. Returns the preview structure."""
    sql_files: dict[str, str] = {}
    py: dict[str, str] = {}
    warnings: list[str] = []
    for name, data in files.items():
        norm = name.replace("\\", "/")
        low = norm.lower()
        if len(data) > MAX_FILE_BYTES:
            warnings.append(f"{norm}: file larger than {MAX_FILE_BYTES} bytes; skipped")
            continue
        text = data.decode("utf-8", errors="replace")
        if low.endswith(".sql"):
            sql_files[norm] = text
        elif low.endswith(".py"):
            py[norm] = text
        else:
            warnings.append(f"{norm}: unsupported file type; skipped")
    dags: list[Dag] = []
    for name in sorted(py):
        found, fw = parse_file(name, py[name], sql_files)
        dags.extend(found)
        warnings.extend(f"{name}: {w}" for w in fw)
    out_dags = [render_dag(d) for d in dags]
    return {
        "dags": out_dags,
        "warnings": warnings,
        "files": sorted(list(py) + list(sql_files)),
        "summary": {
            "dags": len(out_dags),
            "jobs": sum(len(d["jobs"]) for d in out_dags),
            "edges": sum(len(d["edges"]) for d in out_dags),
            "stubs": sum(1 for d in out_dags for j in d["jobs"] if j["stub"]),
            "warnings": len(warnings)
            + sum(len(d["warnings"]) + sum(len(j["warnings"]) for j in d["jobs"]) for d in out_dags),
        },
    }


def _uniq(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def render_dag(d: Dag) -> dict[str, Any]:
    jobs = []
    for t in d.tasks.values():
        decl = {k: {"type": "literal", "default": v} for k, v in t.params.items()}
        job: dict[str, Any] = {
            "task_id": t.key,
            "name": job_name(d.dag_id, t.key),
            "operator": t.operator,
            "statements": [{"kind": "sql", "sql": s} for s in t.statements],
            "params": decl,
            "stub": t.stub,
            "warnings": _uniq(t.warnings),
        }
        if t.retries is not None:
            job["retries"] = t.retries
        jobs.append(job)
    return {
        "dag_id": d.dag_id,
        "name": re.sub(r"[^A-Za-z0-9_.\-]", "_", d.dag_id)[:128] or "dag",
        "file": d.file,
        "cron": d.cron,
        "schedule_source": d.schedule_source,
        "jobs": jobs,
        "edges": [{"from": a, "to": b} for a, b in d.edges],
        "warnings": _uniq(d.warnings),
    }


def job_name(dag_id: str, task_id: str) -> str:
    raw = f"{dag_id}__{task_id}"
    name = re.sub(r"[^A-Za-z0-9_.\-]", "_", raw)
    return name[:128]
