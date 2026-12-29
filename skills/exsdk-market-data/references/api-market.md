# exsdk 行情与合约接口参考

> 基于易行量化官方文档 `https://skyzhi.com/llms-full.txt`。所有方法须在创建 `ExApi` 的同一线程内同步调用，不可在运行中的 `asyncio` 事件循环中直接调用。

## ExApi 生命周期与更新循环

### `ExApi(token: str, account: CtpAccount | None = None)`
- 创建同步实例；不传 `account` 时仅启用行情与查询功能。
- 优先使用上下文管理器 `with ExApi(token) as api:`，也可在 `try/finally` 中调用 `api.close()`。
- 运行期间会周期性重新验证 Token 与权益；认证或运行故障抛 `ExError`。

### `ExApi.poll(timeout: float | None = None) -> bool`
- 等待并发布下一批行情或交易状态更新。
- `timeout`：相对等待秒数（非负有限数值或 `None`）；`0` 为非阻塞检查已缓冲更新；`None` 持续等待。
- 返回值：
  - `True`：本轮发布了数据或交易状态更新。
  - `False`：达到 `timeout` 仍无更新（**不代表断线**）。
- 异常：
  - 无效 `timeout`（负数、`bool`、`NaN`、无穷大、非数值）→ `ValueError`
  - 既无行情订阅又未配置交易账户 → `RuntimeError`
  - 跨线程 / 关闭后 / 运行中 asyncio 事件循环调用 → `RuntimeError`
  - 运行或鉴权故障 → `ExError`

### `ExApi.close() -> None`
- 关闭连接并释放资源，可重复调用。关闭不会撤销柜台已提交委托。

---

## 合约与主连查询（一次性快照，无需 `poll()`）

### `ExApi.query_symbols(ins_class, exchange_id=None, product_id=None, is_main=None) -> list[str]`
```python
api.query_symbols(
    ins_class: Literal['FUTURE', 'OPTION', 'CONT'],
    exchange_id: str | None = None,
    product_id: str | None = None,
    is_main: bool | None = None,
) -> list[str]
```
- `ins_class` 必填：`"FUTURE"` 具体期货、`"OPTION"` 期权、`"CONT"` 主连；需要多类时分别查询。
- `exchange_id`、`product_id` 传入时须为非空字符串，`None` 表示不筛选。
- `is_main`：`True` 仅主力，`False` 仅非主力，`None` 不限；期权与主连的 `is_main` 均为 `False`。
- 返回列表可能为空，订阅前先判空；保留服务端返回的合约大小写。

### `ExApi.query_symbol_info(symbol: str) -> dict`
- 查询单个合约详情，返回一次性字典：
  - 顶层键：`symbol` (`str`)、`exchange_id` (`str`)、`product_id` (`str`)、`ins_class` (`str`)、`is_main` (`bool`)、`data` (`dict`)。
- 需要最新信息时重新调用。

### `ExApi.query_cont_history(symbol: str, start: str | None = None, end: str | None = None, limit: int = 100) -> list[dict]`
- 查询以 `9999` 结尾主连的历史标的与换月记录。
- `start`、`end`：可选 `YYYYMMDD` 日期字符串，按记录日期闭区间筛选。
- `limit`：`1–500` 的整数，默认 `100`。传 `start` 时取最早匹配记录，否则取最近记录，最终均按交易日升序返回。
- 每项结构：`{"trading_day": "YYYYMMDD", "underlying_symbol": "EXCHANGE.contract"}`；无数据返回 `[]`。

---

## 行情与 K 线观察句柄

### `ExApi.watch_quote(symbol: str) -> Watch[Quote]`
- 订阅期货、期权或 `9999` 主连实时行情快照；相同 `symbol` 复用同一句柄。
- 服务端已有缓存时会在首次 `poll()` 立即收到最新快照；同轮多条更新仅保留最新一条。

### `ExApi.watch_tick(symbol: str) -> Watch[Tick]`
- 订阅期货、期权或 `9999` 主连成交行情；相同 `symbol` 复用同一句柄。
- 同合约有多条待提交 Tick 时，缓冲仅保留最后收到的一条。

### `ExApi.watch_kline(symbol: str, period: Literal['1m', '5m', '10m', '15m', '30m', '1h', '4h', '1d', '1w', 'mn'], data_length: int = 200) -> KlineWatch`
- 订阅固定长度 K 线窗口（支持期货、期权及 `9999` 主连）。
- `data_length`：`1–10000` 的整数，默认 `200`。
- 返回前同步加载历史窗口，可能等待网络；相同 `(symbol, period, data_length)` 复用同一句柄，不同长度返回不同句柄。
- 返回 `KlineWatch`（继承自 `Watch[pd.DataFrame]`）。

---

## `Watch` 与 `KlineWatch` 句柄成员

### `Watch.data() -> T`
- 读取当前独立快照（`Quote`、`Tick`、`pd.DataFrame` 等），不随后续 `poll()` 改变。
- K 线 DataFrame 附带 `frame.attrs["symbol"]` 与 `frame.attrs["period"]`；在快照上新增的列不会进入下次 `data()`。

### `Watch.updated -> bool`（只读属性，非方法）
- 标识最近一次 `poll()` 中业务数据是否**实际变化**（重复相同字段回报不会置 `True`；句柄刚创建时的初始数据不算变化）。
- K 线比较末行：当前 K 线数值变动或新增 K 线均为 `True`；仅历史行修正而末行不变时无法通过它感知。

### `KlineWatch.advanced -> bool`（只读属性，非方法）
- 仅 `watch_kline()` 返回的 `KlineWatch` 具备。
- 仅在最近一次 `poll()` 新增了更高时间戳的 K 线（含空窗口收到首根 K 线）时为 `True`。
- 同一根最新 K 线内部变动：`updated=True, advanced=False`；产生新 K 线：`updated=True, advanced=True`。
