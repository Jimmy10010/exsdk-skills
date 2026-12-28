#!/usr/bin/env python3
"""Diagnostic script for the exsdk runtime environment (stdlib only).

Checks Python version (CPython 3.12-3.15, 64-bit), OS/CPU wheel compatibility,
exsdk & pandas import status, and whether EXSDK_TOKEN is configured (never
prints the secret value).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import os
import platform
import struct
import sys
from typing import Any


SUPPORTED_MINOR_MIN = 12
SUPPORTED_MINOR_MAX = 15


def check_platform_support() -> tuple[bool, str]:
    system = platform.system()
    machine = platform.machine().lower()
    is_64bit = struct.calcsize("P") * 8 == 64

    if not is_64bit:
        return False, f"32-bit interpreter detected ({system}/{machine}); exsdk requires 64-bit."

    if system in {"Windows", "Linux"}:
        if machine in {"amd64", "x86_64"}:
            return True, f"{system} {machine} (64-bit) supported"
        return False, f"{system} {machine} is not in officially listed wheel targets (x86_64)."

    if system == "Darwin":
        if machine in {"arm64", "aarch64"}:
            return True, f"macOS {machine} (Apple Silicon) supported"
        return False, f"macOS {machine} is not in officially listed wheel targets (Apple Silicon arm64)."

    return False, f"Unsupported OS/architecture: {system}/{machine}"


def check_python_support() -> tuple[bool, str]:
    impl = platform.python_implementation()
    major, minor, micro = sys.version_info[:3]
    ver_str = f"{impl} {major}.{minor}.{micro}"
    if impl != "CPython":
        return False, f"{ver_str}: exsdk requires CPython 3.12-3.15."
    if major != 3 or not (SUPPORTED_MINOR_MIN <= minor <= SUPPORTED_MINOR_MAX):
        return False, f"{ver_str}: exsdk requires CPython 3.12-3.15."
    return True, f"{ver_str} supported"


def check_package(pkg_name: str, import_attr: str | None = None) -> tuple[bool, str, str | None]:
    try:
        mod = importlib.import_module(pkg_name)
        if import_attr and not hasattr(mod, import_attr):
            return False, f"{pkg_name} imported but missing {import_attr}", None
        try:
            version = importlib.metadata.version(pkg_name)
        except importlib.metadata.PackageNotFoundError:
            version = getattr(mod, "__version__", "unknown")
        return True, f"{pkg_name} {version} import OK", version
    except Exception as exc:  # noqa: BLE001 - diagnostic script reports import failure
        return False, f"Failed to import {pkg_name}: {exc}", None


def collect_report() -> dict[str, Any]:
    py_ok, py_msg = check_python_support()
    plat_ok, plat_msg = check_platform_support()
    exsdk_ok, exsdk_msg, exsdk_ver = check_package("exsdk", "ExApi")
    pandas_ok, pandas_msg, pandas_ver = check_package("pandas")

    token_val = os.environ.get("EXSDK_TOKEN", "")
    token_set = bool(token_val.strip())
    token_msg = (
        f"EXSDK_TOKEN is set (length={len(token_val.strip())})"
        if token_set
        else "EXSDK_TOKEN environment variable is not set"
    )

    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)

    checks = [
        {"name": "python_version", "ok": py_ok, "detail": py_msg, "required": True},
        {"name": "platform_arch", "ok": plat_ok, "detail": plat_msg, "required": True},
        {"name": "exsdk_package", "ok": exsdk_ok, "detail": exsdk_msg, "required": True},
        {"name": "pandas_package", "ok": pandas_ok, "detail": pandas_msg, "required": False},
        {"name": "exsdk_token_env", "ok": token_set, "detail": token_msg, "required": False},
    ]

    overall_ok = all(item["ok"] for item in checks if item["required"])

    return {
        "overall_ok": overall_ok,
        "python_executable": sys.executable,
        "in_virtualenv": in_venv,
        "exsdk_version": exsdk_ver,
        "pandas_version": pandas_ver,
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose Python environment for exsdk.")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON.")
    args = parser.parse_args()

    report = collect_report()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Python executable : {report['python_executable']}")
        print(f"In virtualenv     : {report['in_virtualenv']}")
        print("-" * 60)
        for item in report["checks"]:
            tag = "OK  " if item["ok"] else ("FAIL" if item["required"] else "WARN")
            print(f"[{tag}] {item['name']}: {item['detail']}")
        print("-" * 60)
        if report["overall_ok"]:
            print("Result: Environment is ready for exsdk.")
        else:
            print("Result: Required checks failed. See details above.")

    return 0 if report["overall_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
