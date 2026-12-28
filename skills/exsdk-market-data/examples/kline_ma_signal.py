"""Read-only completed-bar MA5/MA20 crossover alert example for exsdk.

Demonstrates:
- Reading EXSDK_TOKEN from environment variables (never hardcoded).
- Filtering padded watch_kline rows with `timestamp > 0`.
- Processing each completed bar exactly once via `bars.advanced` + cursor.
- Safe finite-timeout poll loop (`while True: if not api.poll(5): continue`).
- Complete exception handling around ExApi lifecycle.
"""

from __future__ import annotations

import math
import os
from datetime import datetime

from exsdk import ExApi, ExError


SYMBOL = os.environ.get("EXSDK_SYMBOL", "SHFE.au9999")
PERIOD = os.environ.get("EXSDK_PERIOD", "15m")
FAST_WINDOW = 5
SLOW_WINDOW = 20
DATA_LENGTH = 200


def evaluate_signal(valid_completed) -> str | None:
    """Compute MA5/MA20 crossover on completed bars only."""
    if len(valid_completed) < SLOW_WINDOW + 1:
        return None

    closes = valid_completed["close"]
    fast_ma = closes.rolling(FAST_WINDOW).mean()
    slow_ma = closes.rolling(SLOW_WINDOW).mean()

    prev_fast, curr_fast = fast_ma.iloc[-2], fast_ma.iloc[-1]
    prev_slow, curr_slow = slow_ma.iloc[-2], slow_ma.iloc[-1]
    if not all(math.isfinite(v) for v in (prev_fast, curr_fast, prev_slow, curr_slow)):
        return None

    if prev_fast <= prev_slow and curr_fast > curr_slow:
        return f"GOLDEN_CROSS (MA{FAST_WINDOW}={curr_fast:.2f} > MA{SLOW_WINDOW}={curr_slow:.2f})"
    if prev_fast >= prev_slow and curr_fast < curr_slow:
        return f"DEATH_CROSS (MA{FAST_WINDOW}={curr_fast:.2f} < MA{SLOW_WINDOW}={curr_slow:.2f})"
    return None


def main() -> None:
    token = os.environ.get("EXSDK_TOKEN", "").strip()
    if not token:
        raise ValueError("Please set the EXSDK_TOKEN environment variable first.")

    try:
        with ExApi(token=token) as api:
            bars = api.watch_kline(SYMBOL, PERIOD, data_length=DATA_LENGTH)
            initial = bars.data()
            initial_valid = initial.loc[initial["timestamp"] > 0]
            # Skip already completed historical bars on startup.
            last_processed = int(initial_valid.iloc[-2]["timestamp"]) if len(initial_valid) >= 2 else 0

            print(f"Monitoring {SYMBOL} ({PERIOD}) completed bars; press Ctrl+C to stop.")

            while True:
                if not api.poll(5):
                    continue
                if not bars.advanced:
                    continue

                frame = bars.data()
                valid = frame.loc[frame["timestamp"] > 0]
                completed = valid.iloc[:-1]

                # Handle one or more newly completed bars (including after reconnects).
                for idx in range(len(completed)):
                    bar_ts = int(completed.iloc[idx]["timestamp"])
                    if bar_ts <= last_processed:
                        continue
                    close_price = float(completed.iloc[idx]["close"])
                    if not math.isfinite(close_price):
                        print(f"[WARN] Skipping bar {bar_ts}: close is not finite")
                        last_processed = bar_ts
                        continue

                    bar_time = datetime.fromtimestamp(bar_ts / 1000).strftime("%Y-%m-%d %H:%M:%S")
                    signal = evaluate_signal(completed.iloc[: idx + 1])
                    if signal:
                        print(f"[SIGNAL] {SYMBOL} {PERIOD} @ {bar_time} close={close_price:.2f} -> {signal}")
                    else:
                        print(f"[BAR]    {SYMBOL} {PERIOD} @ {bar_time} close={close_price:.2f}")

                    last_processed = bar_ts

    except ExError as err:
        print(f"exsdk runtime error: {err}")
    except (ValueError, TypeError) as err:
        print(f"Invalid argument or configuration: {err}")
    except RuntimeError as err:
        print(f"Invalid API lifecycle or thread usage: {err}")
    except KeyboardInterrupt:
        print("Stopped by user.")


if __name__ == "__main__":
    main()
