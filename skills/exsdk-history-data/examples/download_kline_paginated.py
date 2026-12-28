"""Paginated historical K-line downloader for exsdk.

Supports futures, options, and 9999 continuous contracts across arbitrary
trading-day ranges with automatic cursor pagination, deduplication, optional
rollover history export, and UTF-8-SIG CSV output.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import pandas as pd
from exsdk import ExApi, ExError


def download_kline_range(
    api: ExApi,
    symbol: str,
    period: str,
    start: str,
    end: str,
    limit: int = 10000,
) -> pd.DataFrame:
    """Download historical K-lines across [start, end] using trading_day pagination."""
    cursor = start
    pages: list[pd.DataFrame] = []

    while True:
        page = api.tools.download_kline_data(
            symbol=symbol,
            period=period,
            start=cursor,
            end=end,
            limit=limit,
        )
        if not page.empty:
            pages.append(page)
        if len(page) < limit:
            break

        # Re-read the last trading_day because a full page may truncate it.
        next_day = str(page.iloc[-1]["trading_day"])
        if next_day <= cursor:
            raise RuntimeError(
                f"Pagination cursor stalled on trading_day={next_day} (limit={limit}); "
                "complete download cannot be guaranteed."
            )
        cursor = next_day

    if not pages:
        return pd.DataFrame(
            columns=[
                "timestamp",
                "trading_day",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "turnover",
                "open_interest",
            ]
        )

    frame = pd.concat(pages, ignore_index=True)
    frame = frame.drop_duplicates("timestamp", keep="last").sort_values(
        "timestamp", ignore_index=True
    )
    return frame


def main() -> int:
    parser = argparse.ArgumentParser(description="Paginated exsdk historical K-line downloader.")
    parser.add_argument("--symbol", required=True, help="Contract symbol, e.g. SHFE.au9999 or SHFE.rb2610")
    parser.add_argument(
        "--period",
        default="1m",
        choices=["1m", "5m", "10m", "15m", "30m", "1h", "4h", "1d", "1w", "mn"],
        help="K-line period (default: 1m)",
    )
    parser.add_argument("--start", required=True, help="Start trading day (YYYYMMDD)")
    parser.add_argument("--end", required=True, help="End trading day (YYYYMMDD)")
    parser.add_argument("--limit", type=int, default=10000, help="Per-page limit 1-10000 (default: 10000)")
    parser.add_argument("--output", default="history.csv", help="Output CSV path")
    parser.add_argument(
        "--export-rollover",
        default="",
        help="Optional JSON path to export query_cont_history() for 9999 continuous contracts",
    )
    args = parser.parse_args()

    token = os.environ.get("EXSDK_TOKEN", "").strip()
    if not token:
        raise ValueError("Please set the EXSDK_TOKEN environment variable first.")

    try:
        with ExApi(token=token) as api:
            frame = download_kline_range(
                api=api,
                symbol=args.symbol,
                period=args.period,
                start=args.start,
                end=args.end,
                limit=args.limit,
            )

            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            frame.to_csv(out_path, index=False, encoding="utf-8-sig")
            print(f"Saved {len(frame)} rows to {out_path}")

            if args.export_rollover:
                if not args.symbol.endswith("9999"):
                    print("[WARN] --export-rollover is only applicable to 9999 continuous contracts; skipped.")
                else:
                    rollover = api.query_cont_history(
                        args.symbol, start=args.start, end=args.end, limit=500
                    )
                    rollover_path = Path(args.export_rollover)
                    rollover_path.parent.mkdir(parents=True, exist_ok=True)
                    rollover_path.write_text(
                        json.dumps(rollover, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    print(f"Saved {len(rollover)} rollover records to {rollover_path}")

        return 0
    except ExError as err:
        print(f"exsdk error: {err}")
        return 1
    except (ValueError, TypeError, RuntimeError) as err:
        print(f"Error: {err}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
