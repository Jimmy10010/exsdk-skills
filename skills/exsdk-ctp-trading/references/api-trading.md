# exsdk CTP 交易接口参考

> 基于易行量化官方文档 `https://skyzhi.com/llms-full.txt`。所有调用须在创建 `ExApi` 的同一线程内同步执行，不可在运行中的 `asyncio` 事件循环内直接调用。

## `CtpAccount`

```python
CtpAccount(
    broker_id: str,
    user_id: str,
    password: str,
    front_url: str,
    app_id: str,
    auth_code: str,
    is_production_mode: bool = True,
)
```
- 六项字符串参数均须非空；`front_url` 必须是以 `tcp://` 开头的**交易前置地址**（不能填行情前置）。
- `is_production_mode=True` 对应生产柜台，`False` 对应期货公司测评/仿真前置。
- 交易凭据仅在本地使用，不上传至官网或行情服务器。

---

## `ExApi.trading_status() -> Literal['DISCONNECTED', 'CONNECTED', 'SYNCING', 'READY', 'ERROR']`
需要配置交易账户。读取最近发布的交易状态（状态变化可触发 `poll()` 返回 `True`）：

| 状态 | 含义 |
| --- | --- |
| `DISCONNECTED` | 未连上前置或已断线；持续调用 `poll()` 推进连接与重连 |
| `CONNECTED` | 已连上前置，正在穿透式认证、登录或确认结算单 |
| `SYNCING` | 结算单已确认，按订单 → 成交 → 持仓 → 资金顺序同步数据 |
| `READY` | 同步完成，可读取有效快照并提交委托 |
| `ERROR` | 无法自动恢复，需处理错误并新建 `ExApi` |

---

## 交易数据观察句柄（均须配置 `account`）

### `ExApi.watch_account() -> Watch[Account]`
- 观察人民币资金账户；未知字段为 `None`。
- 进入 `READY` 后默认每 5 秒安排下一次资金查询；报单、订单变化或成交可提前触发。
- `funds.updated` 仅在金额等业务字段变化时为 `True`（排除 `updated_at`）；检测每次查询完成需比对 `funds.data().updated_at`。

### `ExApi.watch_position(symbol: str | None = None) -> Watch[Mapping[str, Position]]`
- 观察全部或单个合约投机持仓；传入 `symbol` 时使用 `交易所.合约` 格式。
- `data()` 始终返回按合约代码索引的只读 `Mapping`（即使传单个合约）；持仓归零后仍保留该合约对象。

### `ExApi.watch_order(symbol: str | None = None) -> Watch[Mapping[str, Order]]`
- 观察当前交易日投机订单（含同账户其他客户端产生的记录）；`data()` 按本地 `order_id` 索引。

### `ExApi.watch_trade(symbol: str | None = None) -> Watch[Mapping[str, Trade]]`
- 观察当前交易日投机成交（含同账户其他客户端记录）；`data()` 按 CTP 原始 `TradeID` 索引。

---

## 委托与撤单接口

### `ExApi.insert_order(...) -> list[TradingResult]`
```python
api.insert_order(
    symbol: str,
    direction: Literal['BUY', 'SELL'],
    offset: Literal['OPEN', 'CLOSE'],
    volume: int,
    limit_price: float,
) -> list[TradingResult]
```
- 仅支持普通投机限价委托；`symbol` 须为具体可交易的期货或期权合约（主连 `9999` 不可下单）。
- `volume` 为正整数手数，各子单须满足合约委托手数上下限；`limit_price` 须有限、大于 0 且为 `price_tick` 整数倍。
- 上期所（`SHFE`）/能源中心（`INE`）传 `offset="CLOSE"` 时，SDK 按昨仓优先、今仓补足拆分（实际订单 `offset` 为 `CLOSE_YESTERDAY` / `CLOSE_TODAY`）；拆单非原子，前序子单失败或 `UNKNOWN` 时后续子单不再发送。
- 未配置账户、非 `READY`、参数无效等通常返回 `REJECTED`（`order_id=None`，不创建订单）；账户验证失败或调用方式错误仍可能抛 `ExError` / 异常。

### `ExApi.cancel_order(order_id: str) -> list[TradingResult]`
- 传入本地订单号 `order_id`（`FrontID:SessionID:OrderRef`），**不是** `order_sys_id`。
- 订单不存在、已结束、已有撤单在处理中，或未配置账户时返回 `[]`（空列表不证明撤单成功）。
- 非 `READY` 或订单尚未确认时返回 `REJECTED`（保留原 `order_id`），原委托不会因此撤销。
- 最终撤单结果通过 `poll()` 查看 `Order.status`、`Order.volume_traded`、`Order.cancel_pending`、`Order.cancel_error`。
