#!/usr/bin/env python3
"""Zero-dependency AST static safety auditor for exsdk Python strategies.

Checks EX001-EX015 derived from https://skyzhi.com/llms-full.txt.
Supports single Python files or recursive directory scanning, with human-readable
or `--json` output. Exits with code 1 if any CRITICAL finding or syntax error occurs.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Finding:
    rule_id: str
    severity: str  # CRITICAL | HIGH | MEDIUM
    file: str
    line: int
    message: str
    suggestion: str


MAPPING_WATCH_METHODS = {"watch_position", "watch_order", "watch_trade"}
SINGLE_ITEM_ATTRS = {
    "pos_long",
    "pos_short",
    "pos_long_today",
    "pos_short_today",
    "available_long",
    "available_short",
    "order_id",
    "order_sys_id",
    "volume_original",
    "volume_traded",
    "volume_left",
    "status",
    "status_msg",
    "cancel_pending",
    "cancel_error",
    "trade_id",
    "trade_time",
}


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _is_nonempty_str_literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip():
        return node.value.strip()
    return None


def _node_contains_unknown_str(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and child.value == "UNKNOWN":
            return True
    return False


def _node_contains_call(node: ast.AST, method_name: str) -> ast.Call | None:
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and _call_name(child) == method_name:
            return child
    return None


def _node_references_name_or_attr(node: ast.AST, target_attr: str) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and child.attr == target_attr:
            return True
        if isinstance(child, ast.Name) and child.id == target_attr:
            return True
    return False


def _file_uses_exsdk(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name == "exsdk" or alias.name.startswith("exsdk.") for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module and (node.module == "exsdk" or node.module.startswith("exsdk.")):
                return True
        elif isinstance(node, ast.Call) and _call_name(node) in {"ExApi", "CtpAccount"}:
            return True
    return False


class ExsdkAuditor(ast.NodeVisitor):
    def __init__(self, filepath: str, tree: ast.AST) -> None:
        self.filepath = filepath
        self.tree = tree
        self.findings: list[Finding] = []

        # Tracked variable origins
        self.cont_vars: set[str] = set()
        self.mapping_watch_vars: set[str] = set()

        # File-wide feature presence flags
        self.exapi_call_lines: list[int] = []
        self.exapi_in_with: bool = False
        self.has_close_call: bool = False
        self.has_exerror_except: bool = False

        self.insert_order_lines: list[int] = []
        self.has_trading_status_call: bool = False
        self.has_watch_order_call: bool = False

        self.watch_kline_lines: list[int] = []
        self.has_timestamp_gt_zero: bool = False

        self.download_kline_in_while_lines: list[int] = []
        self.has_drop_duplicates: bool = False

        # Scoped context stacks
        self.async_depth: int = 0
        self.while_depth: int = 0
        self.guarded_attrs: list[set[str]] = []
        self.in_try_index_error: int = 0

    def add(self, rule_id: str, severity: str, line: int, message: str, suggestion: str) -> None:
        self.findings.append(
            Finding(
                rule_id=rule_id,
                severity=severity,
                file=self.filepath,
                line=line,
                message=message,
                suggestion=suggestion,
            )
        )

    def _is_attr_guarded(self, attr: str) -> bool:
        if self.in_try_index_error > 0:
            return True
        return any(attr in frame for frame in self.guarded_attrs)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.async_depth += 1
        self.generic_visit(node)
        self.async_depth -= 1

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            if isinstance(item.context_expr, ast.Call) and _call_name(item.context_expr) == "ExApi":
                self.exapi_in_with = True
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        handles_index_err = False
        for handler in node.handlers:
            if handler.type is not None:
                for sub in ast.walk(handler.type):
                    if isinstance(sub, ast.Name) and sub.id == "ExError":
                        self.has_exerror_except = True
                    if isinstance(sub, ast.Name) and sub.id == "IndexError":
                        handles_index_err = True

        if handles_index_err:
            self.in_try_index_error += 1
            for stmt in node.body:
                self.visit(stmt)
            self.in_try_index_error -= 1
            for handler in node.handlers:
                self.visit(handler)
            for stmt in node.orelse:
                self.visit(stmt)
            for stmt in node.finalbody:
                self.visit(stmt)
        else:
            self.generic_visit(node)

    def _track_assigned_name(self, target: ast.AST, value: ast.AST | None) -> None:
        if value is None:
            return
        is_cont_val = False
        lit = _is_nonempty_str_literal(value)
        if lit and lit.endswith("9999"):
            is_cont_val = True
        elif isinstance(value, ast.Call) and _call_name(value) == "query_symbols":
            first_arg = value.args[0] if value.args else None
            if first_arg is None:
                for kw in value.keywords:
                    if kw.arg == "ins_class":
                        first_arg = kw.value
            if first_arg is not None and _is_nonempty_str_literal(first_arg) == "CONT":
                is_cont_val = True

        is_mapping_watch = (
            isinstance(value, ast.Call) and _call_name(value) in MAPPING_WATCH_METHODS
        )

        if isinstance(target, ast.Name):
            if is_cont_val:
                self.cont_vars.add(target.id)
            elif target.id in self.cont_vars:
                self.cont_vars.discard(target.id)
            if is_mapping_watch:
                self.mapping_watch_vars.add(target.id)

    def visit_Assign(self, node: ast.Assign) -> None:
        # EX009a: Disallow writing to watch_position/order/trade.data()[...]
        for target in node.targets:
            if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Call):
                call = target.value
                if (
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr == "data"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id in self.mapping_watch_vars
                ):
                    self.add(
                        "EX009",
                        "HIGH",
                        target.lineno,
                        f"Attempting to mutate read-only Mapping returned by `{call.func.value.id}.data()`.",
                        "Treat watch_position/order/trade snapshots as read-only; copy to your own dict if needed.",
                    )
            self._track_assigned_name(target, node.value)

        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._track_assigned_name(node.target, node.value)
        self.generic_visit(node)

    def visit_Expr(self, node: ast.Expr) -> None:
        # EX011b: Bare insert_order(...) ignoring returned list[TradingResult]
        if isinstance(node.value, ast.Call) and _call_name(node.value) == "insert_order":
            self.add(
                "EX011",
                "HIGH",
                node.lineno,
                "`insert_order()` return value (`list[TradingResult]`) is discarded.",
                "Capture the returned list[TradingResult] and inspect SUBMITTED / REJECTED / UNKNOWN statuses.",
            )
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        # EX006: `while api.poll(<non-None timeout>):` exits prematurely on timeout
        if isinstance(node.test, ast.Call) and _call_name(node.test) == "poll":
            timeout_arg = None
            if node.test.args:
                timeout_arg = node.test.args[0]
            else:
                for kw in node.test.keywords:
                    if kw.arg == "timeout":
                        timeout_arg = kw.value
            if timeout_arg is not None and not (
                isinstance(timeout_arg, ast.Constant) and timeout_arg.value is None
            ):
                self.add(
                    "EX006",
                    "HIGH",
                    node.lineno,
                    "`while api.poll(<timeout>):` exits the loop on normal timeout (`False` != disconnect).",
                    "Use `while True: if not api.poll(timeout): continue` for continuous loops.",
                )

        self.while_depth += 1
        self.generic_visit(node)
        self.while_depth -= 1

    def visit_If(self, node: ast.If) -> None:
        # EX005: Auto-resending insert_order inside an UNKNOWN check branch
        if _node_contains_unknown_str(node.test):
            for stmt in node.body:
                retry_call = _node_contains_call(stmt, "insert_order")
                if retry_call is not None:
                    self.add(
                        "EX005",
                        "CRITICAL",
                        retry_call.lineno,
                        "`insert_order()` called inside a branch handling `UNKNOWN` status.",
                        "Never auto-resend on UNKNOWN; keep order_id and reconcile via watch_order() or broker client.",
                    )

        # Track bids/asks non-empty guards for EX014
        guarded: set[str] = set()
        if _node_references_name_or_attr(node.test, "bids"):
            guarded.add("bids")
        if _node_references_name_or_attr(node.test, "asks"):
            guarded.add("asks")

        self.visit(node.test)
        self.guarded_attrs.append(guarded)
        for stmt in node.body:
            self.visit(stmt)
        self.guarded_attrs.pop()
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        guarded: set[str] = set()
        if _node_references_name_or_attr(node.test, "bids"):
            guarded.add("bids")
        if _node_references_name_or_attr(node.test, "asks"):
            guarded.add("asks")

        self.visit(node.test)
        self.guarded_attrs.append(guarded)
        self.visit(node.body)
        self.guarded_attrs.pop()
        self.visit(node.orelse)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        if isinstance(node.op, ast.And):
            guarded: set[str] = set()
            self.guarded_attrs.append(guarded)
            for value in node.values:
                self.visit(value)
                if _node_references_name_or_attr(value, "bids"):
                    guarded.add("bids")
                if _node_references_name_or_attr(value, "asks"):
                    guarded.add("asks")
            self.guarded_attrs.pop()
        else:
            self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        # Detect `timestamp > 0` / `timestamp != 0` / `0 < timestamp` for EX008
        has_ts = False
        for part in [node.left, *node.comparators]:
            for sub in ast.walk(part):
                if (isinstance(sub, ast.Constant) and sub.value == "timestamp") or (
                    isinstance(sub, ast.Attribute) and sub.attr == "timestamp"
                ) or (isinstance(sub, ast.Name) and sub.id == "timestamp"):
                    has_ts = True
                    break
        if has_ts:
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Gt, ast.NotEq)) and isinstance(comp, ast.Constant) and comp.value == 0:
                    self.has_timestamp_gt_zero = True
            if (
                isinstance(node.left, ast.Constant)
                and node.left.value == 0
                and any(isinstance(op, (ast.Lt, ast.NotEq)) for op in node.ops)
            ):
                self.has_timestamp_gt_zero = True
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # EX009b: Direct single-object attribute access on Mapping watch `.data()`
        if (
            node.attr in SINGLE_ITEM_ATTRS
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr == "data"
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id in self.mapping_watch_vars
        ):
            self.add(
                "EX009",
                "HIGH",
                node.lineno,
                f"Accessing `.{node.attr}` directly on `{node.value.func.value.id}.data()`, which returns a read-only Mapping.",
                "Use `.data().get(key)` or iterate `.data().items()` even when watching a single symbol.",
            )
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        # EX014: Accessing .bids[0] / .asks[0] without non-empty check
        if (
            isinstance(node.value, ast.Attribute)
            and node.value.attr in {"bids", "asks"}
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
        ):
            attr = node.value.attr
            if not self._is_attr_guarded(attr):
                self.add(
                    "EX014",
                    "MEDIUM",
                    node.lineno,
                    f"Indexing `.{attr}[{node.slice.value}]` without a visible non-empty check.",
                    f"Check `if snapshot.{attr}:` before reading `.{attr}[0]`.",
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)

        # EX007: ExApi / poll directly inside async def
        if self.async_depth > 0 and name in {"ExApi", "poll"}:
            self.add(
                "EX007",
                "HIGH",
                node.lineno,
                f"Calling `{name}()` directly inside an `async def` coroutine.",
                "ExApi cannot run inside an active asyncio event loop; run the entire ExApi lifecycle in a dedicated sync thread.",
            )

        if name == "ExApi":
            self.exapi_call_lines.append(node.lineno)
            # EX001: Hardcoded token literal
            token_arg = node.args[0] if node.args else None
            if token_arg is None:
                for kw in node.keywords:
                    if kw.arg == "token":
                        token_arg = kw.value
            if token_arg is not None and _is_nonempty_str_literal(token_arg):
                self.add(
                    "EX001",
                    "CRITICAL",
                    node.lineno,
                    "Hardcoded string literal passed to `ExApi(token=...)`.",
                    "Load EXSDK_TOKEN from environment variables or a gitignored local config.",
                )

        elif name == "CtpAccount":
            # EX001: Hardcoded sensitive CTP credentials & EX010: front_url must start with tcp://
            pos_map = ["broker_id", "user_id", "password", "front_url", "app_id", "auth_code"]
            kw_values: dict[str, ast.AST] = {}
            for idx, arg in enumerate(node.args):
                if idx < len(pos_map):
                    kw_values[pos_map[idx]] = arg
            for kw in node.keywords:
                if kw.arg:
                    kw_values[kw.arg] = kw.value

            for secret_field in ("password", "auth_code"):
                val_node = kw_values.get(secret_field)
                if val_node is not None and _is_nonempty_str_literal(val_node):
                    self.add(
                        "EX001",
                        "CRITICAL",
                        val_node.lineno,
                        f"Hardcoded string literal passed to `CtpAccount({secret_field}=...)`.",
                        f"Load CTP {secret_field} from environment variables or a gitignored local config.",
                    )

            front_node = kw_values.get("front_url")
            if front_node is not None:
                front_lit = _is_nonempty_str_literal(front_node)
                if front_lit is not None and not front_lit.startswith("tcp://"):
                    self.add(
                        "EX010",
                        "HIGH",
                        front_node.lineno,
                        f"`CtpAccount(front_url=...)` literal `{front_lit}` does not start with `tcp://`.",
                        "Provide a CTP trading front URL starting with `tcp://host:port` (not a market-data front).",
                    )

        elif name == "insert_order":
            self.insert_order_lines.append(node.lineno)
            # EX002: Ordering on 9999 continuous contract
            sym_node = node.args[0] if node.args else None
            if sym_node is None:
                for kw in node.keywords:
                    if kw.arg == "symbol":
                        sym_node = kw.value
            if sym_node is not None:
                sym_lit = _is_nonempty_str_literal(sym_node)
                if sym_lit and sym_lit.endswith("9999"):
                    self.add(
                        "EX002",
                        "CRITICAL",
                        node.lineno,
                        f"Calling `insert_order()` on continuous contract `{sym_lit}`.",
                        "9999 continuous symbols are market-data only; resolve a concrete FUTURE/OPTION contract first.",
                    )
                elif isinstance(sym_node, ast.Name) and sym_node.id in self.cont_vars:
                    self.add(
                        "EX002",
                        "CRITICAL",
                        node.lineno,
                        f"Calling `insert_order()` with variable `{sym_node.id}` traced to a 9999/CONT continuous symbol.",
                        "Resolve the concrete underlying contract via query_symbol_info()['data']['underlying_symbol'] before ordering.",
                    )
                elif (
                    isinstance(sym_node, ast.Subscript)
                    and isinstance(sym_node.value, ast.Name)
                    and sym_node.value.id in self.cont_vars
                ):
                    self.add(
                        "EX002",
                        "CRITICAL",
                        node.lineno,
                        f"Calling `insert_order()` with element of `{sym_node.value.id}` returned by `query_symbols('CONT')`.",
                        "Use concrete contracts from `query_symbols('FUTURE', ...)` or `underlying_symbol`.",
                    )

        elif name == "cancel_order":
            # EX003: Passing order_sys_id instead of local order_id
            oid_node = node.args[0] if node.args else None
            if oid_node is None:
                for kw in node.keywords:
                    if kw.arg == "order_id":
                        oid_node = kw.value
            if oid_node is not None:
                if isinstance(oid_node, ast.Attribute) and oid_node.attr == "order_sys_id":
                    self.add(
                        "EX003",
                        "CRITICAL",
                        node.lineno,
                        "Passing `.order_sys_id` to `cancel_order()`.",
                        "Pass local `order.order_id` (FrontID:SessionID:OrderRef), not exchange `order_sys_id`.",
                    )
                elif isinstance(oid_node, ast.Name) and "sys_id" in oid_node.id.lower():
                    self.add(
                        "EX003",
                        "CRITICAL",
                        node.lineno,
                        f"Passing suspected exchange sys ID variable `{oid_node.id}` to `cancel_order()`.",
                        "Pass local `order_id` (FrontID:SessionID:OrderRef) returned by TradingResult / Order.order_id.",
                    )

        elif name == "trading_status":
            self.has_trading_status_call = True
        elif name == "watch_order":
            self.has_watch_order_call = True
        elif name == "watch_kline":
            self.watch_kline_lines.append(node.lineno)
        elif name == "close":
            self.has_close_call = True
        elif name == "drop_duplicates":
            self.has_drop_duplicates = True
        elif name == "download_kline_data" and self.while_depth > 0:
            self.download_kline_in_while_lines.append(node.lineno)
        elif name == "fillna":
            # EX008b: fillna(0) on price/kline data
            fill_val = node.args[0] if node.args else None
            if fill_val is None:
                for kw in node.keywords:
                    if kw.arg == "value":
                        fill_val = kw.value
            if isinstance(fill_val, ast.Constant) and fill_val.value in {0, 0.0}:
                self.add(
                    "EX008",
                    "HIGH",
                    node.lineno,
                    "Calling `.fillna(0)` in an exsdk script risks turning missing/padded prices into 0.",
                    "Filter padded K-line rows with `frame.loc[frame['timestamp'] > 0]` and validate finite prices instead of fillna(0).",
                )

        self.generic_visit(node)

    def finalize(self) -> list[Finding]:
        # EX004: insert_order without trading_status()
        if self.insert_order_lines and not self.has_trading_status_call:
            self.add(
                "EX004",
                "CRITICAL",
                self.insert_order_lines[0],
                "`insert_order()` is called without checking `api.trading_status()` anywhere in this file.",
                "Verify `api.trading_status() == 'READY'` before placing orders and pause trading during reconnects.",
            )

        # EX011a: insert_order without watch_order()
        if self.insert_order_lines and not self.has_watch_order_call:
            self.add(
                "EX011",
                "HIGH",
                self.insert_order_lines[0],
                "`insert_order()` is called without creating `api.watch_order()` to track order outcomes.",
                "Create `orders = api.watch_order()` before the poll loop to track FILLED/CANCELLED/REJECTED and status_msg.",
            )

        # EX008a: watch_kline without timestamp > 0 filter
        if self.watch_kline_lines and not self.has_timestamp_gt_zero:
            self.add(
                "EX008",
                "HIGH",
                self.watch_kline_lines[0],
                "`watch_kline()` used without a visible `timestamp > 0` filter for padded leading rows.",
                "Filter `valid = frame.loc[frame['timestamp'] > 0]` before computing indicators (watch_kline always returns data_length rows).",
            )

        # EX012: ExApi without ExError handling
        if self.exapi_call_lines and not self.has_exerror_except:
            self.add(
                "EX012",
                "MEDIUM",
                self.exapi_call_lines[0],
                "`ExApi` is used without an explicit `except ExError:` handler.",
                "Wrap ExApi lifecycle and poll loop in `try ... except ExError as err:` to capture auth/runtime faults.",
            )

        # EX013: Paginated download_kline_data loop without drop_duplicates
        if self.download_kline_in_while_lines and not self.has_drop_duplicates:
            self.add(
                "EX013",
                "MEDIUM",
                self.download_kline_in_while_lines[0],
                "`download_kline_data()` called inside a `while` loop without `drop_duplicates()`.",
                "Deduplicate stitched pages with `frame.drop_duplicates('timestamp', keep='last').sort_values('timestamp', ignore_index=True)`.",
            )

        # EX015: ExApi neither in `with` nor closed
        if self.exapi_call_lines and not self.exapi_in_with and not self.has_close_call:
            self.add(
                "EX015",
                "MEDIUM",
                self.exapi_call_lines[0],
                "`ExApi` instantiated without a `with` context manager or `.close()` call.",
                "Prefer `with ExApi(...) as api:` (or `try/finally: api.close()`) to release connections cleanly.",
            )

        severity_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
        self.findings.sort(key=lambda f: (severity_rank.get(f.severity, 9), f.line, f.rule_id))
        return self.findings


def audit_file(path: Path) -> list[Finding]:
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        source = path.read_text(encoding="utf-8-sig", errors="replace")

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [
            Finding(
                rule_id="SYNTAX",
                severity="CRITICAL",
                file=str(path),
                line=exc.lineno or 1,
                message=f"Python syntax error: {exc.msg}",
                suggestion="Fix syntax error before auditing or running the script.",
            )
        ]

    if not _file_uses_exsdk(tree):
        return []

    auditor = ExsdkAuditor(str(path), tree)
    auditor.visit(tree)
    return auditor.finalize()


def collect_python_files(targets: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in targets:
        p = Path(raw)
        if p.is_file() and p.suffix == ".py":
            files.append(p)
        elif p.is_dir():
            for child in sorted(p.rglob("*.py")):
                if "__pycache__" not in child.parts and ".venv" not in child.parts:
                    files.append(child)
        else:
            print(f"[WARN] Skipping non-Python or missing path: {raw}", file=sys.stderr)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="Static AST safety auditor for exsdk Python strategies.")
    parser.add_argument("targets", nargs="+", help="Python file(s) or directory(ies) to audit.")
    parser.add_argument("--json", action="store_true", help="Output findings as JSON.")
    args = parser.parse_args()

    files = collect_python_files(args.targets)
    if not files:
        print("No Python files found to audit.", file=sys.stderr)
        return 1

    all_findings: list[Finding] = []
    for fpath in files:
        all_findings.extend(audit_file(fpath))

    summary = {
        "files_scanned": len(files),
        "critical": sum(1 for f in all_findings if f.severity == "CRITICAL"),
        "high": sum(1 for f in all_findings if f.severity == "HIGH"),
        "medium": sum(1 for f in all_findings if f.severity == "MEDIUM"),
        "total": len(all_findings),
    }

    if args.json:
        payload = {
            "summary": summary,
            "findings": [asdict(f) for f in all_findings],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"Scanned {summary['files_scanned']} file(s): "
            f"{summary['critical']} CRITICAL, {summary['high']} HIGH, {summary['medium']} MEDIUM"
        )
        if all_findings:
            print("-" * 72)
            for item in all_findings:
                print(f"[{item.severity:<8}] {item.rule_id} {item.file}:{item.line}")
                print(f"  Issue : {item.message}")
                print(f"  Fix   : {item.suggestion}")
        else:
            print("All automated exsdk safety checks passed (still review dynamic semantics manually).")

    return 1 if summary["critical"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
