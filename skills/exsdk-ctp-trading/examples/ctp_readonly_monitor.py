"""Read-only CTP account, position, order, and trade monitor for exsdk.

Demonstrates:
- Loading EXSDK_TOKEN and CTP credentials from environment variables.
- Waiting for trading_status() == "READY".
- Observing 5s account query completions via `funds.data().updated_at`.
- Properly iterating read-only Mapping objects returned by watch_position/order/trade.
"""

from __future__ import annotations

import os
from datetime import datetime

from exsdk import CtpAccount, ExApi, ExError


def build_account_from_env() -> CtpAccount:
    is_prod_raw = os.environ.get("CTP_IS_PRODUCTION", "false").strip().lower()
    is_production = is_prod_raw in {"1", "true", "yes"}
    return CtpAccount(
        broker_id=os.environ["CTP_BROKER_ID"],
        user_id=os.environ["CTP_USER_ID"],
        password=os.environ["CTP_PASSWORD"],
        front_url=os.environ["CTP_FRONT_URL"],
        app_id=os.environ["CTP_APP_ID"],
        auth_code=os.environ["CTP_AUTH_CODE"],
        is_production_mode=is_production,
    )


def main() -> None:
    token = os.environ.get("EXSDK_TOKEN", "").strip()
    if not token:
        raise ValueError("Please set EXSDK_TOKEN.")

    account = build_account_from_env()
    watch_symbol = os.environ.get("EXSDK_SYMBOL") or None

    try:
        with ExApi(token=token, account=account) as api:
            # Create all watches before entering the update loop.
            funds = api.watch_account()
            positions = api.watch_position(watch_symbol)
            orders = api.watch_order(watch_symbol)
            trades = api.watch_trade(watch_symbol)

            print("Connecting to CTP trading front; press Ctrl+C to stop.")
            last_status = None
            last_funds_updated_at = None

            while True:
                status = api.trading_status()
                if status != last_status:
                    print(f"[STATUS] trading_status -> {status}")
                    last_status = status

                if status == "ERROR":
                    raise RuntimeError("CTP trading_status entered ERROR; recreate ExApi after inspection.")

                if not api.poll(5):
                    continue

                if api.trading_status() != "READY":
                    continue

                # Observe every account query completion via updated_at (funds.updated excludes updated_at).
                acct = funds.data()
                if acct.updated_at is not None and acct.updated_at != last_funds_updated_at:
                    last_funds_updated_at = acct.updated_at
                    ts_str = datetime.fromtimestamp(acct.updated_at / 1000).strftime("%H:%M:%S")
                    print(
                        f"[ACCOUNT {ts_str}] balance={acct.balance} available={acct.available} "
                        f"margin={acct.margin} commission={acct.commission}"
                    )

                if positions.updated:
                    for sym, pos in positions.data().items():
                        print(
                            f"[POS] {sym} long={pos.pos_long}(avail={pos.available_long}) "
                            f"short={pos.pos_short}(avail={pos.available_short})"
                        )

                if orders.updated:
                    for order_id, order in orders.data().items():
                        print(
                            f"[ORDER] {order_id} {order.symbol} {order.direction}/{order.offset} "
                            f"status={order.status} traded={order.volume_traded}/{order.volume_original} "
                            f"msg={order.status_msg} cancel_err={order.cancel_error}"
                        )

                if trades.updated:
                    for trade_id, trade in trades.data().items():
                        print(
                            f"[TRADE] {trade_id} {trade.symbol} {trade.direction}/{trade.offset} "
                            f"price={trade.price} vol={trade.volume}"
                        )

    except KeyError as err:
        print(f"Missing required environment variable: {err}")
    except ExError as err:
        print(f"exsdk error: {err}")
    except (ValueError, TypeError, RuntimeError) as err:
        print(f"Configuration or runtime error: {err}")
    except KeyboardInterrupt:
        print("Stopped by user.")


if __name__ == "__main__":
    main()
