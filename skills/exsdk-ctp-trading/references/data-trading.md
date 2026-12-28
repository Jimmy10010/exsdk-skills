# exsdk CTP 交易数据类型与字段字典

> 交易快照与 `Mapping` 均为**只读**，不可直接赋值修改；断线后观察句柄保留最后一次已提交快照。交易字段未知时通常为 `None`。

## `Account`（资金快照）

金额单位为人民币元。SDK 不提供手续费率/保证金率查询，实际手续费见 `commission`。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `account_id` | `str \| None` | 资金账号 |
| `trading_day` | `str \| None` | 交易日（`YYYYMMDD`） |
| `balance` | `float \| None` | 账户权益 |
| `available` | `float \| None` | 可用资金 |
| `margin` | `float \| None` | 已占用保证金 |
| `frozen_margin` | `float \| None` | 冻结保证金 |
| `commission` | `float \| None` | 当日累计实际手续费 |
| `frozen_commission` | `float \| None` | 冻结手续费 |
| `close_profit` | `float \| None` | 当日平仓盈亏 |
| `position_profit` | `float \| None` | 持仓盈亏 |
| `deposit` / `withdraw` | `float \| None` | 当日入金 / 当日出金 |
| `updated_at` | `int \| None` | 最近一次完整资金查询完成的本地时间（Unix 毫秒）；不参与 `funds.updated` 判定 |

---

## `Position`（持仓快照）

数量单位为手；初始化前未知为 `None`，同步完成后无持仓为 `0`。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `symbol` | `str` | 合约代码（如 `SHFE.rb2610`） |
| `pos_long` / `pos_short` | `int \| None` | 多头 / 空头总持仓 |
| `pos_long_today` / `pos_short_today` | `int \| None` | 剩余多头今仓 / 空头今仓 |
| `available_long` | `int \| None` | 本地参考可平多头手数（多头持仓减已知有效卖平冻结量，最终以柜台为准） |
| `available_short` | `int \| None` | 本地参考可平空头手数（空头持仓减已知有效买平冻结量，最终以柜台为准） |

---

## `Order`（订单快照）

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `order_id` | `str` | `FrontID:SessionID:OrderRef` 格式的本地订单标识（用于 `cancel_order`） |
| `order_sys_id` | `str \| None` | 交易所订单号 `OrderSysID`，尚未收到时为 `None` |
| `symbol` | `str` | 合约代码 |
| `direction` | `str \| None` | `BUY` / `SELL` |
| `offset` | `str \| None` | 实际委托开平标志：`OPEN`、`CLOSE`、`CLOSE_TODAY`、`CLOSE_YESTERDAY` |
| `limit_price` | `float \| None` | 委托限价 |
| `volume_original` | `int \| None` | 原始委托数量（手） |
| `volume_traded` | `int \| None` | 已成交数量（手） |
| `volume_left` | `int \| None` | 未成交数量；撤单结束后仍可大于 0 |
| `status` | `Literal['PENDING', 'ALIVE', 'FILLED', 'CANCELLED', 'REJECTED'] \| None` | `PENDING` 待回报、`ALIVE` 未终态、`FILLED` 全成、`CANCELLED` 未全成且不再排队、`REJECTED` 失败/被拒 |
| `status_msg` | `str \| None` | 订单状态说明及柜台拒单原因 |
| `cancel_pending` | `bool` | 撤单已提交或结果不明、等待柜台回报时为 `True` |
| `cancel_error` | `str \| None` | 撤单失败原因；无失败为 `None` |
| `insert_time` | `int \| None` | 委托时间（Unix 毫秒） |

---

## `Trade`（成交快照）

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `trade_id` | `str` | CTP 原始成交号 `TradeID` |
| `order_sys_id` | `str` | 交易所订单号 `OrderSysID`（对应 `Order.order_sys_id`） |
| `symbol` | `str` | 合约代码 |
| `direction` | `str \| None` | `BUY` / `SELL` |
| `offset` | `str \| None` | `OPEN`、`CLOSE`、`CLOSE_TODAY`、`CLOSE_YESTERDAY` |
| `price` | `float \| None` | 实际成交价 |
| `volume` | `int \| None` | 实际成交手数 |
| `trade_time` | `int \| None` | 成交时间（Unix 毫秒） |

---

## `TradingResult`（即时提交结果）

一次下单或撤单调用的即时返回项，立即可读且不随后续回报改变：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `status` | `Literal['SUBMITTED', 'REJECTED', 'UNKNOWN']` | 即时提交状态 |
| `order_id` | `str \| None` | 关联本地订单号；下单本地拒绝时为 `None` |
| `message` | `str` | 即时结果说明，默认 `""` |
