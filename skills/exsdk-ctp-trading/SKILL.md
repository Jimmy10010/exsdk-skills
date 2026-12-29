---
name: exsdk-ctp-trading
description: >-
  易行量化（exsdk）CTP 穿透式账户直连、资金/持仓/订单/成交观察、普通投机限价委托与撤单、状态跟踪及断线/重启恢复开发。
  当用户询问 CtpAccount、CTP 前置配置、is_production_mode、trading_status、watch_account、watch_position、watch_order、watch_trade、insert_order、cancel_order、上期所平今平昨、TradingResult（SUBMITTED/REJECTED/UNKNOWN）、断线恢复或实盘交易脚本编写时使用。
  Use for exsdk CTP account connection, position/order/trade watches, limit order insertion/cancellation, order lifecycle tracking, and reconnect recovery.
  不用于直接命令行一键查账户或下单（请用 exsdk-cli）、纯行情/K线指标（请用 exsdk-market-data）、历史 K 线下载（请用 exsdk-history-data）或独立静态安全审计（请用 exsdk-strategy-audit）。
---

# 易行量化（exsdk）CTP 账户与交易开发

本 Skill 覆盖 `CtpAccount` 本地直连配置、账户与持仓/订单/成交监控、普通投机限价下单与撤单、状态跟踪以及断线和重启后的对账恢复。根据用户需求直接编写对应代码，同时遵循 `exsdk` 的真实接口语义并在必要处给出简洁风险提醒。

> 完整接口签名见 [api-trading.md](./references/api-trading.md)；字段与只读 `Mapping` 规范见 [data-trading.md](./references/data-trading.md)；错误排查与断线恢复机制见 [errors-and-recovery.md](./references/errors-and-recovery.md)。

## 1. 创建 `CtpAccount` 与等待同步

`CtpAccount` 本地直连期货公司 CTP 柜台，凭据和委托不经过官网或行情服务器：

```python
account = CtpAccount(
    broker_id=os.environ["CTP_BROKER_ID"],
    user_id=os.environ["CTP_USER_ID"],
    password=os.environ["CTP_PASSWORD"],
    front_url=os.environ["CTP_FRONT_URL"],  # 必须以 tcp:// 开头的交易前置，不能填行情前置
    app_id=os.environ["CTP_APP_ID"],
    auth_code=os.environ["CTP_AUTH_CODE"],
    is_production_mode=True,  # 连接仿真/测评前置时设为 False
)
```

关键约定：
- 六项字符串参数均须非空；`front_url` 必须以 `tcp://` 开头。
- 登录后 SDK 自动确认当日结算单，并按 **订单 → 成交 → 持仓 → 资金** 顺序完成同步，随后 `api.trading_status()` 进入 `"READY"`。
- **状态机**：`DISCONNECTED` → `CONNECTED` → `SYNCING` → `READY`（不可自动恢复时为 `ERROR`，需处理错误并新建 `ExApi`）。
- 应在进入 `poll()` 循环前创建所有 `watch_*()` 句柄，并在 `api.trading_status() == "READY"` 后再读取交易快照或提交委托。

## 2. 观察资金、持仓、订单与成交

1. **资金刷新 `watch_account()`**：
   - 进入 `READY` 后，默认在上次资金查询完成 5 秒后安排下一次查询；下单、订单变化或成交可提前触发。
   - `funds.updated` **排除 `updated_at`**，金额未变时仍为 `False`；若需感知每次查询完成时间，请比对 `funds.data().updated_at`（本地 Unix 毫秒）。
   - 使用资金字段前注意判 `None`。
2. **只读 `Mapping` 访问**：
   - `watch_position(symbol=None)` → 按 `symbol` 索引的只读 `Mapping[str, Position]`。
   - `watch_order(symbol=None)` → 按本地 `order_id` 索引的只读 `Mapping[str, Order]`。
   - `watch_trade(symbol=None)` → 按 CTP `TradeID` 索引的只读 `Mapping[str, Trade]`。
   - **即使传入单个 `symbol`，`data()` 返回的仍是 `Mapping`，不是单个对象**；且映射和快照对象均为只读，不可赋值修改。
   - 可提前观察尚无持仓的合约；持仓归零后映射中仍保留该合约对象。

只读账户监控示例见 [ctp_readonly_monitor.py](./examples/ctp_readonly_monitor.py)。

## 3. 限价委托、平仓拆单与价位校验

`api.insert_order(symbol, direction, offset, volume, limit_price) -> list[TradingResult]`：

- **支持范围**：仅支持普通投机限价委托（暂不包含市价单、套保指令、条件单）。
- **合约要求**：必须是具体期货或期权合约代码（**`9999` 主连不能直接下单**，可先通过 `query_symbol_info()` 或 `query_symbols("FUTURE", is_main=True)` 获取真实合约）。
- **价格与手数**：
  - `limit_price` 须大于 0 且为 `price_tick` 的整数倍（不要仅按 `price_decs` 四舍五入，建议用 `Decimal` 对齐 `price_tick`）。
  - `volume` 为正整数手数，各子单须符合 `[min_limit_order_volume, max_limit_order_volume]`。
- **平仓拆单规则**：
  - 传入 `offset="CLOSE"` 时，**上期所（`SHFE`）和能源中心（`INE`）** 会按昨仓优先、今仓补足自动拆分为 `CLOSE_YESTERDAY` / `CLOSE_TODAY` 子单；其他交易所发送普通 `CLOSE`。
  - 拆单**非原子操作**：前一子单失败或结果不明时，后续子单不再发送并以 `REJECTED` 说明；需要逐个遍历返回的 `list[TradingResult]`。

### 即时结果 `TradingResult.status`

| 状态 | 含义 | 处理方式 |
| --- | --- | --- |
| `SUBMITTED` | 已交给交易接口 | 收集 `result.order_id`，通过 `poll()` + `watch_order()` 跟踪终态；**不等于柜台接受或成交** |
| `REJECTED` | 本地拒绝或明确未发送 | 检查 `result.message`；下单本地拒绝时 `order_id` 为 `None`，不会创建订单 |
| `UNKNOWN` | 提交结果不明 | 保留 `result.order_id` 等待自然回报或人工/客户端核对，**不要自动重发**以免重复委托 |

## 4. 订单跟踪与撤单

- **有限总时限跟踪**：在循环外计算一次 `end_time = time.monotonic() + total_seconds`，每轮计算 `remaining = end_time - time.monotonic()` 传给 `api.poll(remaining)`。
- **订单终态**：`FILLED`（全成）、`CANCELLED`（未全成且不再排队，`volume_left` 仍可能 > 0）、`REJECTED`（提交失败/被拒）；非终态为 `PENDING` / `ALIVE`。
- **撤单 `api.cancel_order(order_id)`**：
  - 必须传入本地 `order_id`（`FrontID:SessionID:OrderRef`），**不是** `order_sys_id`。
  - 返回 `[]` 表示订单不存在、已结束、正在撤单或未配账户；**空列表不能证明已撤成功**。
  - 订单尚未确认时可能返回 `REJECTED`（可待确认后重发）；最终结果须通过 `poll()` 检查 `order.status`、`order.volume_traded`、`order.cancel_pending`、`order.cancel_error`。
- 下单与撤单的完整范式见 [ctp_limit_order_lifecycle.py](./examples/ctp_limit_order_lifecycle.py)。

## 5. 断线恢复、多客户端与错误读取

- **断线与重连**：断线期间旧快照保留但已过时；非 `READY` 时暂停新交易决策并继续 `poll()` 推进恢复，回到 `READY` 后重新核对订单、成交和持仓。
- **多客户端与重启对账**：订单/成交视图包含当前交易日同账户其他客户端记录，且 SDK 不持久化跨日账本；若策略需支持重启恢复，建议自行持久化本策略的 `order_id` 及业务关联。
- **错误读取位置**：
  - 认证/连接/查询故障 → 捕获 `ExError`（`str(err)`）；参数/线程错误 → `ValueError`/`TypeError`/`RuntimeError`
  - 下单/撤单即时拒绝 → `TradingResult.message`
  - 柜台异步拒单 → `Order.status_msg`
  - 撤单异步失败 → `Order.cancel_error`

## 6. 实用提醒（非阻断）

在输出涉及实盘交易的代码时，顺带给用户一两句简短提醒即可，无需拦截用户需求：
- 凭据建议使用环境变量或本地未入库配置读取，避免将账号密码明文提交到代码仓库。
- `poll()` 超时和 `api.close()` / `with` 退出**均不会自动撤销柜台已有委托**；如需退出撤单，应在仍可交易时显式调用 `cancel_order()` 并跟踪。
- 首次上线新策略建议先使用仿真/测评前置（`is_production_mode=False`）或极小手数核对成交与回报。
