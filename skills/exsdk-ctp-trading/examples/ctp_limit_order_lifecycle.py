"""Speculative limit order submission, bounded tracking, and cancellation example for exsdk.

Demonstrates:
- Validating concrete contract (rejecting 9999 continuous) and aligning limit_price
  to `price_tick` using Decimal (not naive rounding by price_decs).
- Checking `min_limit_order_volume` / `max_limit_order_volume`.
- Handling `list[TradingResult]` (`SUBMITTED` / `REJECTED` / `UNKNOWN`) without
  blindly resending `UNKNOWN`.
- Tracking order final state with a single fixed `time.monotonic()` deadline.
- Cancelling via local `order_id` (not `order_sys_id`) and checking `cancel_error`.
"""

from __future__ import annotations

import math
import os
import time
from decimal import Decimal, ROUND_HALF_UP

from exsdk import CtpAccount, ExApi, ExError


TERMINAL_STATUSES = {"FILLED", "CANCELLED", "REJECTED"}


def align_to_price_tick(price: float, price_tick: float) -> float:
    """Align a price to the nearest valid multiple of `price_tick` using Decimal."""
    if not (math.isfinite(price) and price > 0):
        raise ValueError(f"Invalid price: {price}")
    if not (math.isfinite(price_tick) and price_tick > 0):
        raise ValueError(f"Invalid price_tick: {price_tick}")

    d_price = Decimal(str(price))
    d_tick = Decimal(str(price_tick))
    steps = (d_price / d_tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    aligned = float(steps * d_tick)
    if aligned <= 0:
        raise ValueError(f"Aligned price must be positive, got {aligned}")
    return aligned


def wait_for_orders(api: ExApi, orders_watch, tracked_ids: set[str], timeout_sec: float) -> set[str]:
    """Wait up to `timeout_sec` total for tracked local order_ids to reach terminal states."""
    end_time = time.monotonic() + timeout_sec
    remaining_ids = set(tracked_ids)

    while remaining_ids:
        remaining = end_time - time.monotonic()
        if remaining <= 0 or not api.poll(remaining):
            break
        if api.trading_status() != "READY":
            continue

        snapshot = orders_watch.data()
        for oid in list(remaining_ids):
            order = snapshot.get(oid)
            if order is None:
                continue
            print(
                f"[TRACK] {oid} status={order.status} traded={order.volume_traded} "
                f"left={order.volume_left} msg={order.status_msg} "
                f"cancel_pending={order.cancel_pending} cancel_error={order.cancel_error}"
            )
            if order.status in TERMINAL_STATUSES:
                remaining_ids.remove(oid)

    return remaining_ids


def build_account_from_env() -> CtpAccount:
    is_prod_raw = os.environ.get("CTP_IS_PRODUCTION", "false").strip().lower()
    return CtpAccount(
        broker_id=os.environ["CTP_BROKER_ID"],
        user_id=os.environ["CTP_USER_ID"],
        password=os.environ["CTP_PASSWORD"],
        front_url=os.environ["CTP_FRONT_URL"],
        app_id=os.environ["CTP_APP_ID"],
        auth_code=os.environ["CTP_AUTH_CODE"],
        is_production_mode=is_prod_raw in {"1", "true", "yes"},
    )


def main() -> None:
    token = os.environ.get("EXSDK_TOKEN", "").strip()
    symbol = os.environ.get("EXSDK_ORDER_SYMBOL", "").strip()
    direction = os.environ.get("EXSDK_ORDER_DIRECTION", "BUY").strip().upper()
    offset = os.environ.get("EXSDK_ORDER_OFFSET", "OPEN").strip().upper()
    volume = int(os.environ.get("EXSDK_ORDER_VOLUME", "1"))
    raw_price = float(os.environ.get("EXSDK_ORDER_PRICE", "0"))
    cancel_if_unfilled = os.environ.get("EXSDK_CANCEL_AFTER_TIMEOUT", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    if not token:
        raise ValueError("Please set EXSDK_TOKEN.")
    if not symbol or symbol.endswith("9999"):
        raise ValueError("EXSDK_ORDER_SYMBOL must be a concrete contract (9999 continuous cannot be ordered).")
    if direction not in {"BUY", "SELL"}:
        raise ValueError(f"EXSDK_ORDER_DIRECTION must be BUY or SELL, got {direction!r}")
    if offset not in {"OPEN", "CLOSE"}:
        raise ValueError(f"EXSDK_ORDER_OFFSET must be OPEN or CLOSE, got {offset!r}")
    if volume <= 0:
        raise ValueError(f"EXSDK_ORDER_VOLUME must be a positive integer, got {volume}")
    if not (math.isfinite(raw_price) and raw_price > 0):
        raise ValueError("Please set EXSDK_ORDER_PRICE to a positive finite limit price.")

    account = build_account_from_env()

    try:
        with ExApi(token=token, account=account) as api:
            info = api.query_symbol_info(symbol)
            details = info.get("data", {})
            price_tick = details.get("price_tick")
            min_vol = details.get("min_limit_order_volume") or 1
            max_vol = details.get("max_limit_order_volume")

            if price_tick is None:
                raise ValueError(f"Missing price_tick in symbol info for {symbol}")
            if volume < min_vol or (max_vol is not None and volume > max_vol):
                raise ValueError(f"Volume {volume} outside allowed range [{min_vol}, {max_vol}]")

            limit_price = align_to_price_tick(raw_price, float(price_tick))

            orders = api.watch_order(symbol)
            while api.trading_status() != "READY":
                if api.trading_status() == "ERROR":
                    raise RuntimeError("CTP entered ERROR state before READY.")
                api.poll(5)

            print(
                f"Submitting limit order: {symbol} {direction} {offset} "
                f"vol={volume} price={limit_price}"
            )
            results = api.insert_order(
                symbol=symbol,
                direction=direction,
                offset=offset,
                volume=volume,
                limit_price=limit_price,
            )

            tracked_ids: set[str] = set()
            for res in results:
                print(f"[INSERT] status={res.status} order_id={res.order_id} msg={res.message}")
                # Track both SUBMITTED and UNKNOWN; NEVER auto-resend UNKNOWN.
                if res.status in {"SUBMITTED", "UNKNOWN"} and res.order_id:
                    tracked_ids.add(res.order_id)

            if not tracked_ids:
                print("No active order_id returned (all locally rejected).")
                return

            unresolved = wait_for_orders(api, orders, tracked_ids, timeout_sec=30.0)
            if not unresolved:
                print("All tracked orders reached terminal states.")
                return

            print(f"Orders still open/unresolved after timeout: {sorted(unresolved)}")

            if cancel_if_unfilled and api.trading_status() == "READY":
                for local_oid in sorted(unresolved):
                    cancel_results = api.cancel_order(local_oid)
                    if not cancel_results:
                        print(f"[CANCEL] order_id={local_oid} returned [] (missing/finished/already cancelling)")
                    for cr in cancel_results:
                        print(f"[CANCEL] order_id={cr.order_id} status={cr.status} msg={cr.message}")
                still_open = wait_for_orders(api, orders, unresolved, timeout_sec=15.0)
                if still_open:
                    print(
                        "Orders still not confirmed terminal after cancel wait "
                        f"(check broker client before retrying): {sorted(still_open)}"
                    )
            else:
                print("Note: closing ExApi does not cancel resting orders on the broker.")

    except KeyError as err:
        print(f"Missing required environment variable: {err}")
    except ExError as err:
        print(f"exsdk error: {err}")
    except (ValueError, TypeError, RuntimeError) as err:
        print(f"Error: {err}")
    except KeyboardInterrupt:
        print("Stopped by user. Remember: exiting does not cancel resting broker orders.")


if __name__ == "__main__":
    main()
