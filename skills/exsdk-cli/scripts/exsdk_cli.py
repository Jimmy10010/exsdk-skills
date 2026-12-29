#!/usr/bin/env python3
"""Unified CLI for 易行量化 (exsdk) — self-contained single-file tool.

Standard-library only at import time (`env` and `audit` work without `exsdk`).
Market, history, and CTP commands import `exsdk` (and `pandas` where needed) on demand.
All subcommands support `--json` with strict RFC-8259 JSON output (NaN/Inf -> null).
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import importlib.metadata
import json
import math
import os
import platform
import struct
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any


SUPPORTED_MINOR_MIN = 12
SUPPORTED_MINOR_MAX = 15
KLINE_PERIODS = ("1m", "5m", "10m", "15m", "30m", "1h", "4h", "1d", "1w", "mn")
TERMINAL_ORDER_STATUSES = {"FILLED", "CANCELLED", "REJECTED"}
CTP_ENV_KEYS = (
    "CTP_BROKER_ID",
    "CTP_USER_ID",
    "CTP_PASSWORD",
    "CTP_FRONT_URL",
    "CTP_APP_ID",
    "CTP_AUTH_CODE",
)


# ---------------------------------------------------------------------------
# Helpers: JSON sanitization, formatting, token & CTP account loading
# ---------------------------------------------------------------------------


def sanitize_json(obj: Any) -> Any:
    """Convert NaN/Inf floats and non-JSON primitives into strict RFC-8259 JSON values."""
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [sanitize_json(v) for v in obj]
    # Support numpy scalars or similar numeric types without importing numpy
    if hasattr(obj, "item") and callable(obj.item):
        try:
            return sanitize_json(obj.item())
        except Exception:  # noqa: BLE001
            pass
    return str(obj)


_JSON_OUT = None


def emit_json(payload: Any) -> None:
    target = _JSON_OUT if _JSON_OUT is not None else sys.stdout
    print(json.dumps(sanitize_json(payload), ensure_ascii=False, indent=2, allow_nan=False), file=target)


def fmt_ts_ms(ts_ms: int | None) -> str:
    if not ts_ms or ts_ms <= 0:
        return "-"
    return datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def fmt_num(val: Any, digits: int = 4) -> str:
    if val is None:
        return "-"
    if isinstance(val, float):
        if not math.isfinite(val):
            return "-"
        return f"{val:.{digits}f}".rstrip("0").rstrip(".")
    return str(val)


def require_exsdk():
    try:
        import exsdk  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"Failed to import `exsdk` ({exc}). Run `env` subcommand to diagnose your Python environment."
        ) from exc
    return exsdk


def resolve_token(args: argparse.Namespace) -> str:
    token = (getattr(args, "token", None) or os.environ.get("EXSDK_TOKEN", "")).strip()
    if not token:
        raise ValueError("Missing EXSDK_TOKEN. Set environment variable EXSDK_TOKEN or pass --token.")
    return token


def resolve_ctp_account(args: argparse.Namespace, exsdk_mod: Any) -> Any:
    missing = [k for k in CTP_ENV_KEYS if not os.environ.get(k, "").strip()]
    if missing:
        raise ValueError(f"Missing required CTP environment variable(s): {', '.join(missing)}")

    if getattr(args, "sim", False):
        is_prod = False
    elif getattr(args, "prod", False):
        is_prod = True
    else:
        raw = os.environ.get("CTP_IS_PRODUCTION", "true").strip().lower()
        is_prod = raw not in {"0", "false", "no", "off"}

    return exsdk_mod.CtpAccount(
        broker_id=os.environ["CTP_BROKER_ID"].strip(),
        user_id=os.environ["CTP_USER_ID"].strip(),
        password=os.environ["CTP_PASSWORD"].strip(),
        front_url=os.environ["CTP_FRONT_URL"].strip(),
        app_id=os.environ["CTP_APP_ID"].strip(),
        auth_code=os.environ["CTP_AUTH_CODE"].strip(),
        is_production_mode=is_prod,
    )


def wait_ctp_ready(api: Any, timeout_sec: float) -> str:
    """Poll until trading_status() reaches READY, raising on ERROR or timeout."""
    end_time = time.monotonic() + timeout_sec
    while True:
        status = api.trading_status()
        if status == "READY":
            return status
        if status == "ERROR":
            raise RuntimeError("CTP trading_status entered ERROR; inspect credentials/front and retry.")
        remaining = end_time - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Timed out after {timeout_sec}s waiting for CTP READY (last status: {status}).")
        api.poll(min(remaining, 1.0))


def serialize_quote(q: Any) -> dict[str, Any]:
    return {
        "symbol": q.symbol,
        "trading_day": q.trading_day,
        "timestamp": q.timestamp,
        "time": fmt_ts_ms(q.timestamp),
        "last_price": q.last_price,
        "open": q.open,
        "highest": q.highest,
        "lowest": q.lowest,
        "pre_settlement": q.pre_settlement,
        "pre_close": q.pre_close,
        "upper_limit": q.upper_limit,
        "lower_limit": q.lower_limit,
        "volume": q.volume,
        "turnover": q.turnover,
        "open_interest": q.open_interest,
        "bids": list(q.bids) if q.bids else [],
        "asks": list(q.asks) if q.asks else [],
        "underlying_symbol": q.underlying_symbol,
    }


def serialize_tick(t: Any) -> dict[str, Any]:
    return {
        "symbol": t.symbol,
        "trading_day": t.trading_day,
        "timestamp": t.timestamp,
        "time": fmt_ts_ms(t.timestamp),
        "last_price": t.last_price,
        "volume": t.volume,
        "turnover": t.turnover,
        "open_interest": t.open_interest,
        "open_interest_change": t.open_interest_change,
        "trade_type": t.trade_type,
        "aggressor_side": t.aggressor_side,
        "underlying_symbol": t.underlying_symbol,
    }


def serialize_account(a: Any) -> dict[str, Any]:
    return {
        "account_id": a.account_id,
        "trading_day": a.trading_day,
        "balance": a.balance,
        "available": a.available,
        "margin": a.margin,
        "frozen_margin": a.frozen_margin,
        "commission": a.commission,
        "frozen_commission": a.frozen_commission,
        "close_profit": a.close_profit,
        "position_profit": a.position_profit,
        "deposit": a.deposit,
        "withdraw": a.withdraw,
        "updated_at": a.updated_at,
        "updated_at_time": fmt_ts_ms(a.updated_at),
    }


def serialize_position(p: Any) -> dict[str, Any]:
    return {
        "symbol": p.symbol,
        "pos_long": p.pos_long,
        "pos_short": p.pos_short,
        "pos_long_today": p.pos_long_today,
        "pos_short_today": p.pos_short_today,
        "available_long": p.available_long,
        "available_short": p.available_short,
    }


def serialize_order(o: Any) -> dict[str, Any]:
    return {
        "order_id": o.order_id,
        "order_sys_id": o.order_sys_id,
        "symbol": o.symbol,
        "direction": o.direction,
        "offset": o.offset,
        "limit_price": o.limit_price,
        "volume_original": o.volume_original,
        "volume_traded": o.volume_traded,
        "volume_left": o.volume_left,
        "status": o.status,
        "status_msg": o.status_msg,
        "cancel_pending": o.cancel_pending,
        "cancel_error": o.cancel_error,
        "insert_time": o.insert_time,
        "insert_time_str": fmt_ts_ms(o.insert_time),
    }


def serialize_trade(t: Any) -> dict[str, Any]:
    return {
        "trade_id": t.trade_id,
        "order_sys_id": t.order_sys_id,
        "symbol": t.symbol,
        "direction": t.direction,
        "offset": t.offset,
        "price": t.price,
        "volume": t.volume,
        "trade_time": t.trade_time,
        "trade_time_str": fmt_ts_ms(t.trade_time),
    }


def serialize_trading_result(r: Any) -> dict[str, Any]:
    return {
        "status": r.status,
        "order_id": r.order_id,
        "message": r.message,
    }


def align_or_validate_price(price: float, price_tick: float, align: bool) -> float:
    if not (math.isfinite(price) and price > 0):
        raise ValueError(f"Invalid limit price: {price}")
    if not (math.isfinite(price_tick) and price_tick > 0):
        raise ValueError(f"Invalid price_tick: {price_tick}")
    try:
        d_price = Decimal(str(price))
        d_tick = Decimal(str(price_tick))
    except InvalidOperation as exc:
        raise ValueError(f"Cannot convert price/price_tick to Decimal: {exc}") from exc

    ratio = d_price / d_tick
    nearest_steps = ratio.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    aligned = nearest_steps * d_tick
    if d_price != aligned:
        if not align:
            raise ValueError(
                f"Price {price} is not a multiple of price_tick {price_tick} "
                f"(nearest valid: {float(aligned)}; pass --align-tick to auto-align)."
            )
        if aligned <= 0:
            raise ValueError(f"Aligned price must be positive, got {aligned}")
        return float(aligned)
    return float(d_price)


# ---------------------------------------------------------------------------
# Subcommand 1: env
# ---------------------------------------------------------------------------


def cmd_env(args: argparse.Namespace) -> int:
    impl = platform.python_implementation()
    major, minor, micro = sys.version_info[:3]
    py_ok = impl == "CPython" and major == 3 and (SUPPORTED_MINOR_MIN <= minor <= SUPPORTED_MINOR_MAX)
    py_msg = (
        f"{impl} {major}.{minor}.{micro} supported"
        if py_ok
        else f"{impl} {major}.{minor}.{micro}: exsdk requires CPython 3.12-3.15"
    )

    system = platform.system()
    machine = platform.machine().lower()
    is_64bit = struct.calcsize("P") * 8 == 64
    if not is_64bit:
        plat_ok, plat_msg = False, f"32-bit interpreter ({system}/{machine}); exsdk requires 64-bit"
    elif system in {"Windows", "Linux"} and machine in {"amd64", "x86_64"}:
        plat_ok, plat_msg = True, f"{system} {machine} (64-bit) supported"
    elif system == "Darwin" and machine in {"arm64", "aarch64"}:
        plat_ok, plat_msg = True, f"macOS {machine} (Apple Silicon) supported"
    else:
        plat_ok, plat_msg = False, f"Unsupported OS/architecture: {system}/{machine}"

    def _pkg(name: str, attr: str | None = None) -> tuple[bool, str, str | None]:
        try:
            mod = importlib.import_module(name)
            if attr and not hasattr(mod, attr):
                return False, f"{name} imported but missing {attr}", None
            try:
                ver = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                ver = getattr(mod, "__version__", "unknown")
            return True, f"{name} {ver} import OK", ver
        except Exception as exc:  # noqa: BLE001
            return False, f"Failed to import {name}: {exc}", None

    exsdk_ok, exsdk_msg, exsdk_ver = _pkg("exsdk", "ExApi")
    pandas_ok, pandas_msg, pandas_ver = _pkg("pandas")

    token_val = os.environ.get("EXSDK_TOKEN", "").strip()
    token_set = bool(token_val)
    token_msg = f"EXSDK_TOKEN set (length={len(token_val)})" if token_set else "EXSDK_TOKEN not set"

    ctp_present = [k for k in CTP_ENV_KEYS if os.environ.get(k, "").strip()]
    ctp_missing = [k for k in CTP_ENV_KEYS if k not in ctp_present]
    ctp_ready = len(ctp_missing) == 0
    ctp_msg = (
        "All 6 CTP_* env vars set"
        if ctp_ready
        else f"Missing CTP env vars: {', '.join(ctp_missing)}"
    )

    checks = [
        {"name": "python_version", "ok": py_ok, "detail": py_msg, "required": True},
        {"name": "platform_arch", "ok": plat_ok, "detail": plat_msg, "required": True},
        {"name": "exsdk_package", "ok": exsdk_ok, "detail": exsdk_msg, "required": True},
        {"name": "pandas_package", "ok": pandas_ok, "detail": pandas_msg, "required": False},
        {"name": "exsdk_token_env", "ok": token_set, "detail": token_msg, "required": False},
        {"name": "ctp_env", "ok": ctp_ready, "detail": ctp_msg, "required": False},
    ]
    overall_ok = all(c["ok"] for c in checks if c["required"])
    report = {
        "overall_ok": overall_ok,
        "python_executable": sys.executable,
        "in_virtualenv": sys.prefix != getattr(sys, "base_prefix", sys.prefix),
        "exsdk_version": exsdk_ver,
        "pandas_version": pandas_ver,
        "checks": checks,
    }

    if args.json:
        emit_json(report)
    else:
        print(f"Python executable : {report['python_executable']}")
        print(f"In virtualenv     : {report['in_virtualenv']}")
        print("-" * 64)
        for item in checks:
            tag = "OK  " if item["ok"] else ("FAIL" if item["required"] else "INFO")
            print(f"[{tag}] {item['name']}: {item['detail']}")
        print("-" * 64)
        print("Result: Environment ready for exsdk." if overall_ok else "Result: Required checks failed.")
    return 0 if overall_ok else 1


# ---------------------------------------------------------------------------
# Subcommand 2: audit (AST EX001-EX015)
# ---------------------------------------------------------------------------


@dataclass
class AuditFinding:
    rule_id: str
    severity: str
    file: str
    line: int
    message: str
    suggestion: str


_MAPPING_WATCH_METHODS = {"watch_position", "watch_order", "watch_trade"}
_SINGLE_ITEM_ATTRS = {
    "pos_long", "pos_short", "pos_long_today", "pos_short_today",
    "available_long", "available_short", "order_id", "order_sys_id",
    "volume_original", "volume_traded", "volume_left", "status",
    "status_msg", "cancel_pending", "cancel_error", "trade_id", "trade_time",
}


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _nonempty_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip():
        return node.value.strip()
    return None


def _contains_unknown(node: ast.AST) -> bool:
    return any(isinstance(c, ast.Constant) and c.value == "UNKNOWN" for c in ast.walk(node))


def _find_call(node: ast.AST, method_name: str) -> ast.Call | None:
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and _call_name(child) == method_name:
            return child
    return None


def _refs_attr(node: ast.AST, target: str) -> bool:
    for child in ast.walk(node):
        if (isinstance(child, ast.Attribute) and child.attr == target) or (
            isinstance(child, ast.Name) and child.id == target
        ):
            return True
    return False


def _uses_exsdk(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            a.name == "exsdk" or a.name.startswith("exsdk.") for a in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom) and node.module and (
            node.module == "exsdk" or node.module.startswith("exsdk.")
        ):
            return True
        if isinstance(node, ast.Call) and _call_name(node) in {"ExApi", "CtpAccount"}:
            return True
    return False


class _ExsdkAuditor(ast.NodeVisitor):
    def __init__(self, filepath: str) -> None:
        self.filepath = filepath
        self.findings: list[AuditFinding] = []
        self.cont_vars: set[str] = set()
        self.mapping_watch_vars: set[str] = set()
        self.exapi_lines: list[int] = []
        self.exapi_in_with = False
        self.has_close = False
        self.has_exerror = False
        self.insert_lines: list[int] = []
        self.has_trading_status = False
        self.has_watch_order = False
        self.watch_kline_lines: list[int] = []
        self.has_ts_gt_zero = False
        self.download_in_while_lines: list[int] = []
        self.has_drop_duplicates = False
        self.async_depth = 0
        self.while_depth = 0
        self.guarded_attrs: list[set[str]] = []
        self.try_index_depth = 0

    def add(self, rule_id: str, severity: str, line: int, msg: str, fix: str) -> None:
        self.findings.append(AuditFinding(rule_id, severity, self.filepath, line, msg, fix))

    def _guarded(self, attr: str) -> bool:
        return self.try_index_depth > 0 or any(attr in g for g in self.guarded_attrs)

    def _track_name(self, target: ast.AST, value: ast.AST | None) -> None:
        if value is None or not isinstance(target, ast.Name):
            return
        is_cont = False
        lit = _nonempty_str(value)
        if lit and lit.endswith("9999"):
            is_cont = True
        elif isinstance(value, ast.Call) and _call_name(value) == "query_symbols":
            first = value.args[0] if value.args else next(
                (kw.value for kw in value.keywords if kw.arg == "ins_class"), None
            )
            if first is not None and _nonempty_str(first) == "CONT":
                is_cont = True
        if is_cont:
            self.cont_vars.add(target.id)
        else:
            self.cont_vars.discard(target.id)
        if isinstance(value, ast.Call) and _call_name(value) in _MAPPING_WATCH_METHODS:
            self.mapping_watch_vars.add(target.id)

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
        handles_idx = False
        for h in node.handlers:
            if h.type is not None:
                for sub in ast.walk(h.type):
                    if isinstance(sub, ast.Name) and sub.id == "ExError":
                        self.has_exerror = True
                    if isinstance(sub, ast.Name) and sub.id == "IndexError":
                        handles_idx = True
        if handles_idx:
            self.try_index_depth += 1
            for s in node.body:
                self.visit(s)
            self.try_index_depth -= 1
            for s in (*node.handlers, *node.orelse, *node.finalbody):
                self.visit(s)
        else:
            self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Call):
                c = target.value
                if (
                    isinstance(c.func, ast.Attribute)
                    and c.func.attr == "data"
                    and isinstance(c.func.value, ast.Name)
                    and c.func.value.id in self.mapping_watch_vars
                ):
                    self.add(
                        "EX009", "HIGH", target.lineno,
                        f"Mutating read-only Mapping from `{c.func.value.id}.data()`.",
                        "Treat watch_position/order/trade Mapping snapshots as read-only.",
                    )
            self._track_name(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._track_name(node.target, node.value)
        self.generic_visit(node)

    def visit_Expr(self, node: ast.Expr) -> None:
        if isinstance(node.value, ast.Call) and _call_name(node.value) == "insert_order":
            self.add(
                "EX011", "HIGH", node.lineno,
                "`insert_order()` return value (`list[TradingResult]`) is discarded.",
                "Inspect returned TradingResult items (SUBMITTED / REJECTED / UNKNOWN).",
            )
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        if isinstance(node.test, ast.Call) and _call_name(node.test) == "poll":
            t_arg = node.test.args[0] if node.test.args else next(
                (kw.value for kw in node.test.keywords if kw.arg == "timeout"), None
            )
            if t_arg is not None and not (isinstance(t_arg, ast.Constant) and t_arg.value is None):
                self.add(
                    "EX006", "HIGH", node.lineno,
                    "`while api.poll(<timeout>):` exits prematurely on timeout.",
                    "Use `while True: if not api.poll(timeout): continue`.",
                )
        self.while_depth += 1
        self.generic_visit(node)
        self.while_depth -= 1

    def visit_If(self, node: ast.If) -> None:
        if _contains_unknown(node.test):
            for stmt in node.body:
                retry = _find_call(stmt, "insert_order")
                if retry is not None:
                    self.add(
                        "EX005", "CRITICAL", retry.lineno,
                        "`insert_order()` called inside an `UNKNOWN` handling branch.",
                        "Never auto-resend on UNKNOWN; reconcile via watch_order() or broker client.",
                    )
        guarded = {a for a in ("bids", "asks") if _refs_attr(node.test, a)}
        self.visit(node.test)
        self.guarded_attrs.append(guarded)
        for s in node.body:
            self.visit(s)
        self.guarded_attrs.pop()
        for s in node.orelse:
            self.visit(s)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        guarded = {a for a in ("bids", "asks") if _refs_attr(node.test, a)}
        self.visit(node.test)
        self.guarded_attrs.append(guarded)
        self.visit(node.body)
        self.guarded_attrs.pop()
        self.visit(node.orelse)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        if isinstance(node.op, ast.And):
            guarded: set[str] = set()
            self.guarded_attrs.append(guarded)
            for v in node.values:
                self.visit(v)
                for a in ("bids", "asks"):
                    if _refs_attr(v, a):
                        guarded.add(a)
            self.guarded_attrs.pop()
        else:
            self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        has_ts = any(
            (isinstance(s, ast.Constant) and s.value == "timestamp")
            or (isinstance(s, ast.Attribute) and s.attr == "timestamp")
            or (isinstance(s, ast.Name) and s.id == "timestamp")
            for p in (node.left, *node.comparators)
            for s in ast.walk(p)
        )
        if has_ts:
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Gt, ast.NotEq)) and isinstance(comp, ast.Constant) and comp.value == 0:
                    self.has_ts_gt_zero = True
            if isinstance(node.left, ast.Constant) and node.left.value == 0 and any(
                isinstance(op, (ast.Lt, ast.NotEq)) for op in node.ops
            ):
                self.has_ts_gt_zero = True
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            node.attr in _SINGLE_ITEM_ATTRS
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr == "data"
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id in self.mapping_watch_vars
        ):
            self.add(
                "EX009", "HIGH", node.lineno,
                f"Accessing `.{node.attr}` directly on `{node.value.func.value.id}.data()` (a read-only Mapping).",
                "Use `.data().get(key)` or `.data().items()`.",
            )
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if (
            isinstance(node.value, ast.Attribute)
            and node.value.attr in {"bids", "asks"}
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
            and not self._guarded(node.value.attr)
        ):
            a = node.value.attr
            self.add(
                "EX014", "MEDIUM", node.lineno,
                f"Indexing `.{a}[{node.slice.value}]` without a non-empty guard.",
                f"Check `if snapshot.{a}:` before reading `.{a}[0]`.",
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)
        if self.async_depth > 0 and name in {"ExApi", "poll"}:
            self.add(
                "EX007", "HIGH", node.lineno,
                f"Calling `{name}()` inside `async def`.",
                "Run the entire ExApi lifecycle synchronously in a dedicated thread.",
            )
        if name == "ExApi":
            self.exapi_lines.append(node.lineno)
            tok = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "token"), None)
            if tok is not None and _nonempty_str(tok):
                self.add(
                    "EX001", "CRITICAL", node.lineno,
                    "Hardcoded string literal in `ExApi(token=...)`.",
                    "Load EXSDK_TOKEN from environment variables.",
                )
        elif name == "CtpAccount":
            pos = ["broker_id", "user_id", "password", "front_url", "app_id", "auth_code"]
            vals: dict[str, ast.AST] = {pos[i]: a for i, a in enumerate(node.args) if i < len(pos)}
            vals.update({kw.arg: kw.value for kw in node.keywords if kw.arg})
            for sec in ("password", "auth_code"):
                v = vals.get(sec)
                if v is not None and _nonempty_str(v):
                    self.add(
                        "EX001", "CRITICAL", v.lineno,
                        f"Hardcoded literal in `CtpAccount({sec}=...)`.",
                        f"Load CTP {sec} from environment variables.",
                    )
            front = vals.get("front_url")
            if front is not None:
                flit = _nonempty_str(front)
                if flit is not None and not flit.startswith("tcp://"):
                    self.add(
                        "EX010", "HIGH", front.lineno,
                        f"`front_url` literal `{flit}` does not start with `tcp://`.",
                        "Use a `tcp://host:port` trading front URL.",
                    )
        elif name == "insert_order":
            self.insert_lines.append(node.lineno)
            sym = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "symbol"), None)
            if sym is not None:
                slit = _nonempty_str(sym)
                if slit and slit.endswith("9999"):
                    self.add("EX002", "CRITICAL", node.lineno, f"`insert_order()` on continuous `{slit}`.", "Resolve a concrete FUTURE/OPTION contract first.")
                elif isinstance(sym, ast.Name) and sym.id in self.cont_vars:
                    self.add("EX002", "CRITICAL", node.lineno, f"`insert_order()` with continuous variable `{sym.id}`.", "Resolve underlying_symbol before ordering.")
                elif isinstance(sym, ast.Subscript) and isinstance(sym.value, ast.Name) and sym.value.id in self.cont_vars:
                    self.add("EX002", "CRITICAL", node.lineno, f"`insert_order()` with element from CONT list `{sym.value.id}`.", "Use concrete FUTURE contracts.")
        elif name == "cancel_order":
            oid = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "order_id"), None)
            if oid is not None:
                if (isinstance(oid, ast.Attribute) and oid.attr == "order_sys_id") or (
                    isinstance(oid, ast.Name) and "sys_id" in oid.id.lower()
                ):
                    self.add("EX003", "CRITICAL", node.lineno, "Passing `order_sys_id` to `cancel_order()`.", "Pass local `order.order_id` instead.")
        elif name == "trading_status":
            self.has_trading_status = True
        elif name == "watch_order":
            self.has_watch_order = True
        elif name == "watch_kline":
            self.watch_kline_lines.append(node.lineno)
        elif name == "close":
            self.has_close = True
        elif name == "drop_duplicates":
            self.has_drop_duplicates = True
        elif name == "download_kline_data" and self.while_depth > 0:
            self.download_in_while_lines.append(node.lineno)
        elif name == "fillna":
            fv = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "value"), None)
            if isinstance(fv, ast.Constant) and fv.value in {0, 0.0}:
                self.add("EX008", "HIGH", node.lineno, "`.fillna(0)` risks turning padded/missing prices into 0.", "Filter `frame['timestamp'] > 0` instead.")
        self.generic_visit(node)

    def finalize(self) -> list[AuditFinding]:
        if self.insert_lines and not self.has_trading_status:
            self.add("EX004", "CRITICAL", self.insert_lines[0], "`insert_order()` called without checking `trading_status()`.", "Verify `api.trading_status() == 'READY'` before ordering.")
        if self.insert_lines and not self.has_watch_order:
            self.add("EX011", "HIGH", self.insert_lines[0], "`insert_order()` called without `watch_order()`.", "Create `watch_order()` before the poll loop.")
        if self.watch_kline_lines and not self.has_ts_gt_zero:
            self.add("EX008", "HIGH", self.watch_kline_lines[0], "`watch_kline()` used without `timestamp > 0` filter.", "Filter `frame.loc[frame['timestamp'] > 0]`.")
        if self.exapi_lines and not self.has_exerror:
            self.add("EX012", "MEDIUM", self.exapi_lines[0], "`ExApi` used without `except ExError:`.", "Wrap ExApi usage in `try ... except ExError:`.")
        if self.download_in_while_lines and not self.has_drop_duplicates:
            self.add("EX013", "MEDIUM", self.download_in_while_lines[0], "Looping `download_kline_data()` without `drop_duplicates()`.", "Deduplicate by `timestamp` after concatenation.")
        if self.exapi_lines and not self.exapi_in_with and not self.has_close:
            self.add("EX015", "MEDIUM", self.exapi_lines[0], "`ExApi` used without `with` or `.close()`.", "Use `with ExApi(...) as api:`.")
        rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
        self.findings.sort(key=lambda f: (rank.get(f.severity, 9), f.line, f.rule_id))
        return self.findings


def cmd_audit(args: argparse.Namespace) -> int:
    files: list[Path] = []
    for raw in args.targets:
        p = Path(raw)
        if p.is_file() and p.suffix == ".py":
            files.append(p)
        elif p.is_dir():
            files.extend(
                c for c in sorted(p.rglob("*.py"))
                if "__pycache__" not in c.parts and ".venv" not in c.parts
            )
        else:
            print(f"[WARN] Skipping non-Python or missing path: {raw}", file=sys.stderr)
    if not files:
        print("No Python files found to audit.", file=sys.stderr)
        return 1

    all_findings: list[AuditFinding] = []
    for fpath in files:
        try:
            src = fpath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            src = fpath.read_text(encoding="utf-8-sig", errors="replace")
        try:
            tree = ast.parse(src, filename=str(fpath))
        except SyntaxError as exc:
            all_findings.append(
                AuditFinding("SYNTAX", "CRITICAL", str(fpath), exc.lineno or 1, f"Syntax error: {exc.msg}", "Fix syntax error.")
            )
            continue
        if not _uses_exsdk(tree):
            continue
        auditor = _ExsdkAuditor(str(fpath))
        auditor.visit(tree)
        all_findings.extend(auditor.finalize())

    summary = {
        "files_scanned": len(files),
        "critical": sum(1 for f in all_findings if f.severity == "CRITICAL"),
        "high": sum(1 for f in all_findings if f.severity == "HIGH"),
        "medium": sum(1 for f in all_findings if f.severity == "MEDIUM"),
        "total": len(all_findings),
    }
    if args.json:
        emit_json({"summary": summary, "findings": [asdict(f) for f in all_findings]})
    else:
        print(
            f"Scanned {summary['files_scanned']} file(s): "
            f"{summary['critical']} CRITICAL, {summary['high']} HIGH, {summary['medium']} MEDIUM"
        )
        for item in all_findings:
            print(f"[{item.severity:<8}] {item.rule_id} {item.file}:{item.line} - {item.message}")
            print(f"           Fix: {item.suggestion}")
        if not all_findings:
            print("All automated exsdk safety checks passed.")
    return 1 if summary["critical"] > 0 else 0


# ---------------------------------------------------------------------------
# Subcommands 3-8: Contract Discovery & Market Data
# ---------------------------------------------------------------------------


def cmd_symbols(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    is_main = True if args.main else (False if args.non_main else None)
    with exsdk.ExApi(token=token) as api:
        symbols = api.query_symbols(
            ins_class=args.ins_class,
            exchange_id=args.exchange,
            product_id=args.product,
            is_main=is_main,
        )
    shown = symbols[: args.limit] if args.limit > 0 else symbols
    if args.json:
        emit_json({"count": len(symbols), "symbols": shown})
    else:
        print(f"Total matched: {len(symbols)}" + (f" (showing first {len(shown)})" if len(shown) < len(symbols) else ""))
        for sym in shown:
            print(sym)
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    with exsdk.ExApi(token=token) as api:
        info = api.query_symbol_info(args.symbol)
    if args.json:
        emit_json(info)
    else:
        print(f"Symbol      : {info.get('symbol')} ({info.get('ins_class')}, is_main={info.get('is_main')})")
        print(f"Exchange    : {info.get('exchange_id')} | Product: {info.get('product_id')}")
        data = info.get("data") or {}
        for k in sorted(data.keys()):
            print(f"  {k}: {data[k]}")
    return 0


def cmd_cont_history(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    with exsdk.ExApi(token=token) as api:
        rows = api.query_cont_history(
            symbol=args.symbol,
            start=args.start,
            end=args.end,
            limit=args.limit,
        )
    if args.json:
        emit_json({"symbol": args.symbol, "count": len(rows), "records": rows})
    else:
        print(f"{args.symbol} rollover records: {len(rows)}")
        for row in rows:
            print(f"  {row.get('trading_day')} -> {row.get('underlying_symbol')}")
    return 0


def cmd_quote(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    with exsdk.ExApi(token=token) as api:
        watch = api.watch_quote(args.symbol)
        end_time = time.monotonic() + args.timeout
        snap = watch.data()
        while not (snap.timestamp > 0 and math.isfinite(snap.last_price)):
            remaining = end_time - time.monotonic()
            if remaining <= 0 or not api.poll(remaining):
                break
            snap = watch.data()

    payload = serialize_quote(snap)
    payload["valid"] = bool(snap.timestamp > 0 and math.isfinite(snap.last_price))
    if args.json:
        emit_json(payload)
    else:
        if not payload["valid"]:
            print(f"[WARN] No valid quote received for {args.symbol} within {args.timeout}s.")
        print(f"{payload['symbol']} @ {payload['time']} (trading_day={payload['trading_day'] or '-'})")
        print(
            f"  last={fmt_num(payload['last_price'])} open={fmt_num(payload['open'])} "
            f"high={fmt_num(payload['highest'])} low={fmt_num(payload['lowest'])}"
        )
        print(
            f"  limits=[{fmt_num(payload['lower_limit'])}, {fmt_num(payload['upper_limit'])}] "
            f"vol={fmt_num(payload['volume'], 0)} oi={fmt_num(payload['open_interest'], 0)}"
        )
        bid1 = payload["bids"][0] if payload["bids"] else "-"
        ask1 = payload["asks"][0] if payload["asks"] else "-"
        print(f"  bid1={bid1} ask1={ask1}" + (f" underlying={payload['underlying_symbol']}" if payload["underlying_symbol"] else ""))
    return 0 if payload["valid"] else 1


def cmd_tick(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    with exsdk.ExApi(token=token) as api:
        watch = api.watch_tick(args.symbol)
        end_time = time.monotonic() + args.timeout
        received = False
        while True:
            remaining = end_time - time.monotonic()
            if remaining <= 0 or not api.poll(remaining):
                break
            if watch.updated:
                received = True
                break
        snap = watch.data()

    payload = serialize_tick(snap)
    payload["valid"] = bool(received or (snap.timestamp > 0 and snap.trading_day != ""))
    if args.json:
        emit_json(payload)
    else:
        if not payload["valid"]:
            print(f"[WARN] No tick received for {args.symbol} within {args.timeout}s.")
        print(
            f"{payload['symbol']} @ {payload['time']} price={fmt_num(payload['last_price'])} "
            f"vol={payload['volume']} oi_chg={fmt_num(payload['open_interest_change'], 0)} "
            f"type={payload['trade_type']} side={payload['aggressor_side']}"
        )
    return 0 if payload["valid"] else 1


def cmd_kline(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    with exsdk.ExApi(token=token) as api:
        bars = api.watch_kline(args.symbol, args.period, data_length=args.length)
        frame = bars.data()

    valid = frame.loc[frame["timestamp"] > 0]
    shown = valid.tail(args.tail) if args.tail > 0 else valid
    records = shown.to_dict(orient="records")
    for rec in records:
        rec["time"] = fmt_ts_ms(int(rec["timestamp"]))

    if args.json:
        emit_json({
            "symbol": args.symbol,
            "period": args.period,
            "window_length": args.length,
            "valid_count": len(valid),
            "bars": records,
        })
    else:
        print(f"{args.symbol} {args.period}: {len(valid)}/{args.length} valid bars (showing {len(records)})")
        for rec in records:
            print(
                f"  {rec['time']} ({rec['trading_day']}) "
                f"O={fmt_num(rec['open'])} H={fmt_num(rec['high'])} "
                f"L={fmt_num(rec['low'])} C={fmt_num(rec['close'])} "
                f"V={fmt_num(rec['volume'], 0)} OI={fmt_num(rec['open_interest'], 0)}"
            )
    return 0


# ---------------------------------------------------------------------------
# Subcommand 9: history (paginated download)
# ---------------------------------------------------------------------------


def cmd_history(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    import pandas as pd  # type: ignore[import-not-found]

    token = resolve_token(args)
    cursor = args.start
    pages = []
    rollover: list[dict[str, Any]] | None = None

    with exsdk.ExApi(token=token) as api:
        while True:
            page = api.tools.download_kline_data(
                symbol=args.symbol,
                period=args.period,
                start=cursor,
                end=args.end,
                limit=args.limit,
            )
            if not page.empty:
                pages.append(page)
            if len(page) < args.limit:
                break
            next_day = str(page.iloc[-1]["trading_day"])
            if next_day <= cursor:
                raise RuntimeError(
                    f"Pagination cursor stalled on trading_day={next_day} (limit={args.limit})."
                )
            cursor = next_day

        if args.export_rollover:
            if not args.symbol.endswith("9999"):
                raise ValueError("--export-rollover is only supported for 9999 continuous symbols.")
            rollover = api.query_cont_history(args.symbol, start=args.start, end=args.end, limit=500)

    if pages:
        frame = pd.concat(pages, ignore_index=True)
        frame = frame.drop_duplicates("timestamp", keep="last").sort_values(
            "timestamp", ignore_index=True
        )
    else:
        frame = pd.DataFrame(
            columns=["timestamp", "trading_day", "open", "high", "low", "close", "volume", "turnover", "open_interest"]
        )

    out_path_str = None
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(out_path, index=False, encoding="utf-8-sig")
        out_path_str = str(out_path)

    rollover_path_str = None
    if args.export_rollover and rollover is not None:
        rpath = Path(args.export_rollover)
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(json.dumps(sanitize_json(rollover), ensure_ascii=False, indent=2), encoding="utf-8")
        rollover_path_str = str(rpath)

    if args.json:
        payload: dict[str, Any] = {
            "symbol": args.symbol,
            "period": args.period,
            "start": args.start,
            "end": args.end,
            "rows": len(frame),
            "pages_fetched": len(pages),
            "output_csv": out_path_str,
            "rollover_json": rollover_path_str,
        }
        if not args.output:
            shown = frame.tail(args.tail) if args.tail > 0 else frame
            payload["bars"] = shown.to_dict(orient="records")
        emit_json(payload)
    else:
        print(
            f"Downloaded {len(frame)} rows for {args.symbol} {args.period} "
            f"[{args.start}..{args.end}] ({len(pages)} page(s))"
        )
        if out_path_str:
            print(f"Saved CSV      : {out_path_str}")
        if rollover_path_str:
            print(f"Saved rollover : {rollover_path_str} ({len(rollover or [])} record(s))")
        if not args.output and not frame.empty:
            preview = frame.tail(args.tail) if args.tail > 0 else frame
            for rec in preview.to_dict(orient="records"):
                print(
                    f"  {fmt_ts_ms(int(rec['timestamp']))} ({rec['trading_day']}) "
                    f"O={fmt_num(rec['open'])} H={fmt_num(rec['high'])} "
                    f"L={fmt_num(rec['low'])} C={fmt_num(rec['close'])} V={fmt_num(rec['volume'], 0)}"
                )
    return 0


# ---------------------------------------------------------------------------
# Subcommands 10-15: CTP Account, Positions, Orders, Trades, Insert/Cancel
# ---------------------------------------------------------------------------


def cmd_account(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    acct_cfg = resolve_ctp_account(args, exsdk)
    with exsdk.ExApi(token=token, account=acct_cfg) as api:
        funds = api.watch_account()
        wait_ctp_ready(api, args.timeout)
        snap = funds.data()

    payload = serialize_account(snap)
    if args.json:
        emit_json(payload)
    else:
        print(f"Account {payload['account_id'] or '-'} (trading_day={payload['trading_day'] or '-'})")
        print(
            f"  balance={fmt_num(payload['balance'], 2)} available={fmt_num(payload['available'], 2)} "
            f"margin={fmt_num(payload['margin'], 2)} frozen_margin={fmt_num(payload['frozen_margin'], 2)}"
        )
        print(
            f"  commission={fmt_num(payload['commission'], 2)} close_profit={fmt_num(payload['close_profit'], 2)} "
            f"position_profit={fmt_num(payload['position_profit'], 2)} updated_at={payload['updated_at_time']}"
        )
    return 0


def cmd_positions(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    acct_cfg = resolve_ctp_account(args, exsdk)
    with exsdk.ExApi(token=token, account=acct_cfg) as api:
        watch = api.watch_position(args.symbol)
        wait_ctp_ready(api, args.timeout)
        mapping = watch.data()

    items = [serialize_position(p) for p in mapping.values()]
    if args.nonzero:
        items = [p for p in items if (p["pos_long"] or 0) > 0 or (p["pos_short"] or 0) > 0]
    items.sort(key=lambda x: x["symbol"])

    if args.json:
        emit_json({"count": len(items), "positions": items})
    else:
        print(f"Positions: {len(items)}")
        for p in items:
            print(
                f"  {p['symbol']} long={p['pos_long']}(today={p['pos_long_today']}, avail={p['available_long']}) "
                f"short={p['pos_short']}(today={p['pos_short_today']}, avail={p['available_short']})"
            )
    return 0


def cmd_orders(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    acct_cfg = resolve_ctp_account(args, exsdk)
    with exsdk.ExApi(token=token, account=acct_cfg) as api:
        watch = api.watch_order(args.symbol)
        wait_ctp_ready(api, args.timeout)
        mapping = watch.data()

    items = [serialize_order(o) for o in mapping.values()]
    if args.alive:
        items = [o for o in items if o["status"] in {"PENDING", "ALIVE"}]
    items.sort(key=lambda x: (x["insert_time"] or 0, x["order_id"]))

    if args.json:
        emit_json({"count": len(items), "orders": items})
    else:
        print(f"Orders: {len(items)}")
        for o in items:
            print(
                f"  {o['order_id']} {o['symbol']} {o['direction']}/{o['offset']} "
                f"price={fmt_num(o['limit_price'])} traded={o['volume_traded']}/{o['volume_original']} "
                f"status={o['status']} msg={o['status_msg'] or '-'}"
                + (f" cancel_err={o['cancel_error']}" if o["cancel_error"] else "")
            )
    return 0


def cmd_trades(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    acct_cfg = resolve_ctp_account(args, exsdk)
    with exsdk.ExApi(token=token, account=acct_cfg) as api:
        watch = api.watch_trade(args.symbol)
        wait_ctp_ready(api, args.timeout)
        mapping = watch.data()

    items = [serialize_trade(t) for t in mapping.values()]
    items.sort(key=lambda x: (x["trade_time"] or 0, x["trade_id"]))

    if args.json:
        emit_json({"count": len(items), "trades": items})
    else:
        print(f"Trades: {len(items)}")
        for t in items:
            print(
                f"  {t['trade_id']} {t['symbol']} {t['direction']}/{t['offset']} "
                f"price={fmt_num(t['price'])} vol={t['volume']} @ {t['trade_time_str']}"
            )
    return 0


def _track_orders(api: Any, orders_watch: Any, tracked_ids: set[str], wait_sec: float) -> dict[str, dict[str, Any]]:
    end_time = time.monotonic() + wait_sec
    remaining_ids = set(tracked_ids)
    while remaining_ids and wait_sec > 0:
        remaining = end_time - time.monotonic()
        if remaining <= 0 or not api.poll(remaining):
            break
        if api.trading_status() != "READY":
            continue
        snap = orders_watch.data()
        for oid in list(remaining_ids):
            order = snap.get(oid)
            if order is not None and order.status in TERMINAL_ORDER_STATUSES:
                remaining_ids.remove(oid)

    snap = orders_watch.data()
    return {oid: serialize_order(snap[oid]) for oid in sorted(tracked_ids) if oid in snap}


def cmd_insert_order(args: argparse.Namespace) -> int:
    if args.symbol.endswith("9999"):
        raise ValueError("9999 continuous contracts cannot be ordered; specify a concrete FUTURE/OPTION contract.")
    direction = args.direction.upper()
    offset = args.offset.upper()
    if args.volume <= 0:
        raise ValueError(f"--volume must be a positive integer, got {args.volume}")
    if not (math.isfinite(args.price) and args.price > 0):
        raise ValueError(f"--price must be a positive finite number, got {args.price}")

    exsdk = require_exsdk()
    token = resolve_token(args)
    acct_cfg = resolve_ctp_account(args, exsdk)

    with exsdk.ExApi(token=token, account=acct_cfg) as api:
        info = api.query_symbol_info(args.symbol)
        details = info.get("data") or {}
        price_tick = details.get("price_tick")
        min_vol = details.get("min_limit_order_volume")
        max_vol = details.get("max_limit_order_volume")

        limit_price = (
            align_or_validate_price(args.price, float(price_tick), align=args.align_tick)
            if price_tick is not None
            else args.price
        )
        if min_vol is not None and args.volume < int(min_vol):
            raise ValueError(f"Volume {args.volume} below min_limit_order_volume ({min_vol}).")
        if max_vol is not None and args.volume > int(max_vol):
            raise ValueError(f"Volume {args.volume} exceeds max_limit_order_volume ({max_vol}).")

        orders_watch = api.watch_order(args.symbol)
        wait_ctp_ready(api, args.timeout)

        results = api.insert_order(
            symbol=args.symbol,
            direction=direction,
            offset=offset,
            volume=args.volume,
            limit_price=limit_price,
        )
        res_payload = [serialize_trading_result(r) for r in results]
        tracked_ids = {
            r.order_id for r in results if r.status in {"SUBMITTED", "UNKNOWN"} and r.order_id
        }
        order_snapshots = (
            _track_orders(api, orders_watch, tracked_ids, args.wait) if tracked_ids and args.wait > 0 else {}
        )

    unresolved = [
        oid for oid in sorted(tracked_ids)
        if oid not in order_snapshots or order_snapshots[oid]["status"] not in TERMINAL_ORDER_STATUSES
    ]
    payload = {
        "symbol": args.symbol,
        "direction": direction,
        "offset": offset,
        "volume": args.volume,
        "limit_price": limit_price,
        "results": res_payload,
        "orders": order_snapshots,
        "unresolved_order_ids": unresolved,
    }
    if args.json:
        emit_json(payload)
    else:
        print(f"Submitted {args.symbol} {direction} {offset} vol={args.volume} price={fmt_num(limit_price)}")
        for r in res_payload:
            print(f"  [RESULT] status={r['status']} order_id={r['order_id']} msg={r['message'] or '-'}")
        for oid, o in order_snapshots.items():
            print(
                f"  [ORDER]  {oid} status={o['status']} traded={o['volume_traded']}/{o['volume_original']} "
                f"left={o['volume_left']} msg={o['status_msg'] or '-'}"
            )
        if unresolved:
            print(
                f"Note: {len(unresolved)} order(s) still non-terminal ({', '.join(unresolved)}). "
                "Exiting does not cancel resting orders; do not auto-resend UNKNOWN."
            )
    return 0


def cmd_cancel_order(args: argparse.Namespace) -> int:
    exsdk = require_exsdk()
    token = resolve_token(args)
    acct_cfg = resolve_ctp_account(args, exsdk)

    with exsdk.ExApi(token=token, account=acct_cfg) as api:
        orders_watch = api.watch_order()
        wait_ctp_ready(api, args.timeout)

        results = api.cancel_order(args.order_id)
        res_payload = [serialize_trading_result(r) for r in results]
        tracked = {args.order_id}
        order_snapshots = _track_orders(api, orders_watch, tracked, args.wait) if args.wait > 0 else {}
        if not order_snapshots:
            cur = orders_watch.data().get(args.order_id)
            if cur is not None:
                order_snapshots = {args.order_id: serialize_order(cur)}

    payload = {
        "order_id": args.order_id,
        "results": res_payload,
        "order": order_snapshots.get(args.order_id),
    }
    if args.json:
        emit_json(payload)
    else:
        if not res_payload:
            print(f"[CANCEL] {args.order_id} returned [] (missing, already finished, or already cancelling).")
        for r in res_payload:
            print(f"[CANCEL] status={r['status']} order_id={r['order_id']} msg={r['message'] or '-'}")
        o = payload["order"]
        if o:
            print(
                f"[ORDER]  {o['order_id']} status={o['status']} traded={o['volume_traded']}/{o['volume_original']} "
                f"left={o['volume_left']} cancel_pending={o['cancel_pending']} cancel_error={o['cancel_error'] or '-'}"
            )
    return 0


# ---------------------------------------------------------------------------
# Argument Parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output strict JSON.")

    token_parent = argparse.ArgumentParser(add_help=False)
    token_parent.add_argument("--token", default=None, help="Override EXSDK_TOKEN environment variable.")

    ctp_parent = argparse.ArgumentParser(add_help=False)
    ctp_parent.add_argument("--timeout", type=float, default=30.0, help="Seconds to wait for CTP READY (default: 30).")
    mode_grp = ctp_parent.add_mutually_exclusive_group()
    mode_grp.add_argument("--sim", action="store_true", help="Set CtpAccount(is_production_mode=False) for sim/test front.")
    mode_grp.add_argument("--prod", action="store_true", help="Set CtpAccount(is_production_mode=True) for production front.")

    parser = argparse.ArgumentParser(
        prog="exsdk-cli",
        description="Unified CLI for 易行量化 (exsdk): env, audit, market data, history download, and CTP trading.",
    )
    parser.add_argument("--json", action="store_true", default=False, help="Output strict JSON.")
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. env
    p_env = sub.add_parser("env", parents=[common], help="Diagnose Python, exsdk, EXSDK_TOKEN, and CTP_* env.")
    p_env.set_defaults(func=cmd_env)

    # 2. audit
    p_audit = sub.add_parser("audit", parents=[common], help="Run AST safety audit (EX001-EX015) on exsdk scripts.")
    p_audit.add_argument("targets", nargs="+", help="Python file(s) or directory(ies) to audit.")
    p_audit.set_defaults(func=cmd_audit)

    # 3. symbols
    p_sym = sub.add_parser("symbols", parents=[common, token_parent], help="Query FUTURE / OPTION / CONT symbols.")
    p_sym.add_argument("-c", "--class", dest="ins_class", required=True, choices=["FUTURE", "OPTION", "CONT"], help="Instrument class.")
    p_sym.add_argument("-e", "--exchange", default=None, help="Exchange ID, e.g. SHFE, DCE, CZCE, CFFEX, INE, GFEX.")
    p_sym.add_argument("-p", "--product", default=None, help="Product ID, e.g. au, rb, IF.")
    main_grp = p_sym.add_mutually_exclusive_group()
    main_grp.add_argument("--main", action="store_true", help="Only main futures contracts (is_main=True).")
    main_grp.add_argument("--non-main", action="store_true", help="Only non-main contracts (is_main=False).")
    p_sym.add_argument("--limit", type=int, default=0, help="Cap printed symbols (0 = all).")
    p_sym.set_defaults(func=cmd_symbols)

    # 4. info
    p_info = sub.add_parser("info", parents=[common, token_parent], help="Query contract details (price_tick, multiplier, limits).")
    p_info.add_argument("symbol", help="Contract symbol, e.g. SHFE.au9999 or SHFE.rb2610.")
    p_info.set_defaults(func=cmd_info)

    # 5. cont-history
    p_cont = sub.add_parser("cont-history", parents=[common, token_parent], help="Query 9999 continuous rollover history.")
    p_cont.add_argument("symbol", help="Continuous symbol ending with 9999, e.g. SHFE.au9999.")
    p_cont.add_argument("--start", default=None, help="Start date YYYYMMDD (optional).")
    p_cont.add_argument("--end", default=None, help="End date YYYYMMDD (optional).")
    p_cont.add_argument("--limit", type=int, default=100, help="Max records 1-500 (default: 100).")
    p_cont.set_defaults(func=cmd_cont_history)

    # 6. quote
    p_quote = sub.add_parser("quote", parents=[common, token_parent], help="Fetch latest valid realtime Quote snapshot.")
    p_quote.add_argument("symbol", help="Contract symbol.")
    p_quote.add_argument("--timeout", type=float, default=10.0, help="Total wait seconds (default: 10).")
    p_quote.set_defaults(func=cmd_quote)

    # 7. tick
    p_tick = sub.add_parser("tick", parents=[common, token_parent], help="Wait for the next Tick snapshot.")
    p_tick.add_argument("symbol", help="Contract symbol.")
    p_tick.add_argument("--timeout", type=float, default=10.0, help="Total wait seconds (default: 10).")
    p_tick.set_defaults(func=cmd_tick)

    # 8. kline
    p_kline = sub.add_parser("kline", parents=[common, token_parent], help="Fetch valid K-line bars via watch_kline (auto-filtered).")
    p_kline.add_argument("symbol", help="Contract symbol.")
    p_kline.add_argument("-p", "--period", default="15m", choices=KLINE_PERIODS, help="Bar period (default: 15m).")
    p_kline.add_argument("-n", "--length", type=int, default=200, help="Window length 1-10000 (default: 200).")
    p_kline.add_argument("--tail", type=int, default=20, help="Show last N valid bars (0 = all, default: 20).")
    p_kline.set_defaults(func=cmd_kline)

    # 9. history
    p_hist = sub.add_parser("history", parents=[common, token_parent], help="Paginated historical K-line download with dedup.")
    p_hist.add_argument("symbol", help="Contract symbol (FUTURE / OPTION / 9999 CONT).")
    p_hist.add_argument("-p", "--period", default="1m", choices=KLINE_PERIODS, help="Bar period (default: 1m).")
    p_hist.add_argument("--start", required=True, help="Start trading day YYYYMMDD.")
    p_hist.add_argument("--end", required=True, help="End trading day YYYYMMDD.")
    p_hist.add_argument("--limit", type=int, default=10000, help="Per-page limit 1-10000 (default: 10000).")
    p_hist.add_argument("-o", "--output", default="", help="Optional CSV output path (utf-8-sig).")
    p_hist.add_argument("--export-rollover", default="", help="Optional JSON path for 9999 rollover history.")
    p_hist.add_argument("--tail", type=int, default=20, help="Preview last N rows when --output is omitted (0 = all).")
    p_hist.set_defaults(func=cmd_history)

    # 10. account
    p_acct = sub.add_parser("account", parents=[common, token_parent, ctp_parent], help="Query CTP account funds snapshot.")
    p_acct.set_defaults(func=cmd_account)

    # 11. positions
    p_pos = sub.add_parser("positions", parents=[common, token_parent, ctp_parent], help="Query CTP positions.")
    p_pos.add_argument("--symbol", default=None, help="Filter by specific contract symbol.")
    p_pos.add_argument("--nonzero", action="store_true", help="Only show non-zero positions.")
    p_pos.set_defaults(func=cmd_positions)

    # 12. orders
    p_ord = sub.add_parser("orders", parents=[common, token_parent, ctp_parent], help="Query same-day CTP orders.")
    p_ord.add_argument("--symbol", default=None, help="Filter by specific contract symbol.")
    p_ord.add_argument("--alive", action="store_true", help="Only show PENDING / ALIVE orders.")
    p_ord.set_defaults(func=cmd_orders)

    # 13. trades
    p_trd = sub.add_parser("trades", parents=[common, token_parent, ctp_parent], help="Query same-day CTP trades.")
    p_trd.add_argument("--symbol", default=None, help="Filter by specific contract symbol.")
    p_trd.set_defaults(func=cmd_trades)

    # 14. insert-order
    p_ins = sub.add_parser("insert-order", parents=[common, token_parent, ctp_parent], help="Submit a CTP speculative limit order.")
    p_ins.add_argument("symbol", help="Concrete FUTURE/OPTION symbol (9999 continuous rejected).")
    p_ins.add_argument("-d", "--direction", required=True, choices=["BUY", "SELL", "buy", "sell"], help="BUY or SELL.")
    p_ins.add_argument("-o", "--offset", required=True, choices=["OPEN", "CLOSE", "open", "close"], help="OPEN or CLOSE.")
    p_ins.add_argument("-v", "--volume", required=True, type=int, help="Positive integer volume in lots.")
    p_ins.add_argument("-p", "--price", required=True, type=float, help="Positive limit price.")
    p_ins.add_argument("--align-tick", action="store_true", help="Auto-align price to nearest price_tick via Decimal.")
    p_ins.add_argument("--wait", type=float, default=15.0, help="Seconds to track submitted orders (0 = immediate return, default: 15).")
    p_ins.set_defaults(func=cmd_insert_order)

    # 15. cancel-order
    p_cxl = sub.add_parser("cancel-order", parents=[common, token_parent, ctp_parent], help="Cancel an order by local order_id.")
    p_cxl.add_argument("order_id", help="Local order_id (FrontID:SessionID:OrderRef), NOT order_sys_id.")
    p_cxl.add_argument("--wait", type=float, default=15.0, help="Seconds to track cancel result (0 = immediate return, default: 15).")
    p_cxl.set_defaults(func=cmd_cancel_order)

    return parser


def main(argv: list[str] | None = None) -> int:
    global _JSON_OUT
    parser = build_parser()
    args = parser.parse_args(argv)
    use_json = bool(getattr(args, "json", False))
    prev_out = _JSON_OUT
    if use_json:
        _JSON_OUT = sys.stdout
    ctx = contextlib.redirect_stdout(sys.stderr) if use_json else contextlib.nullcontext()
    try:
        with ctx:
            return int(args.func(args))
    except KeyboardInterrupt:
        print("Interrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        if use_json:
            emit_json({"error": type(exc).__name__, "message": str(exc)})
        else:
            print(f"[{type(exc).__name__}] {exc}", file=sys.stderr)
        return 1
    finally:
        _JSON_OUT = prev_out


if __name__ == "__main__":
    raise SystemExit(main())
