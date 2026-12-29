# exsdk 策略安全审计规则清单（EX001–EX015）

> 所有规则均来源于易行量化官方文档 `https://skyzhi.com/llms-full.txt` 的真实接口约束与常见坑点。

## CRITICAL（高危问题）

### `EX001`：硬编码 Token 或 CTP 敏感凭据
- **风险**：泄露个人中心 Token 或期货资金账号/交易密码/AuthCode。
- **错误**：`ExApi(token="sk_live_xxx")`、`CtpAccount(..., password="123456")`
- **正确**：通过 `os.environ["EXSDK_TOKEN"]`、`os.environ["CTP_PASSWORD"]` 或未入库的本地配置文件读取。

### `EX002`：对 `9999` 主力连续合约调用 `insert_order`
- **风险**：主连仅用于行情与历史数据，直接下单会被拒绝或产生错误逻辑。
- **错误**：`api.insert_order("SHFE.au9999", "BUY", "OPEN", 1, 580.0)`
- **正确**：通过 `api.query_symbol_info("SHFE.au9999")["data"]["underlying_symbol"]` 或 `api.query_symbols("FUTURE", is_main=True)` 解析具体期货合约后再下单。

### `EX003`：`cancel_order` 误传交易所订单号 `order_sys_id`
- **风险**：`cancel_order()` 只接受本地 `order_id`（`FrontID:SessionID:OrderRef`），传入 `order_sys_id` 会找不到订单并返回空列表 `[]`。
- **错误**：`api.cancel_order(order.order_sys_id)`
- **正确**：`api.cancel_order(order.order_id)`

### `EX004`：调用 `insert_order` 前未检查 `trading_status()`
- **风险**：账户处于 `DISCONNECTED`、`CONNECTED`、`SYNCING` 或 `ERROR` 时快照过时且无法正常报单。
- **正确**：确保 `api.trading_status() == "READY"` 后再做交易决策与报单；重连恢复 `READY` 后先重新核对持仓与订单。

### `EX005`：在 `UNKNOWN` 分支中自动重发 `insert_order`
- **风险**：`TradingResult.status == "UNKNOWN"` 仅表示提交结果不明，订单可能已到达柜台，自动重发会造成重复委托。
- **正确**：保留 `result.order_id`，通过 `watch_order()` + `poll()` 等待自然回报或通过期货公司客户端人工核实。

---

## HIGH（高风险缺陷）

### `EX006`：`while api.poll(<timeout>):` 导致超时即退出循环
- **风险**：`poll(5)` 返回 `False` 仅代表 5 秒内无新更新（如休市或盘口静止），并非断线；放在 `while` 条件中会直接终止策略。
- **错误**：`while api.poll(5): ...`
- **正确**：
  ```python
  while True:
      if not api.poll(5):
          continue
      ...
  ```

### `EX007`：在 `async def` 协程中直接调用 `ExApi` 或 `poll()`
- **风险**：`exsdk` 为单线程同步模型，在运行中的 `asyncio` 事件循环内直接调用可能抛 `RuntimeError`。
- **正确**：在独立同步线程内创建、使用并关闭整个 `ExApi` 实例（不要跨线程共享实例）。

### `EX008`：K 线窗口未过滤 `timestamp > 0` 或对价格调用 `fillna(0)`
- **风险**：`watch_kline()` 固定返回 `data_length` 行，历史不足时前部以 `timestamp=0` 和 `NaN` 补齐；不过滤会导致指标异常，而 `fillna(0)` 会严重扭曲均线与价格信号。
- **正确**：先执行 `valid = frame.loc[frame["timestamp"] > 0]`，并对关键价格用 `math.isfinite()` 校验。

### `EX009`：将只读 `Mapping` 当作单对象访问或尝试修改
- **风险**：`watch_position(symbol)`、`watch_order(symbol)`、`watch_trade(symbol)` 即使传了单合约参数，`data()` 仍返回只读 `Mapping`，直接访问 `.pos_long` 会报 `AttributeError`，下标赋值会报 `TypeError`。
- **正确**：`pos = positions.data().get(symbol)`，然后先判断 `if pos is not None:`。

### `EX010`：`CtpAccount.front_url` 未以 `tcp://` 开头
- **风险**：SDK 要求交易前置格式必须为 `tcp://地址:端口`，填错格式或填行情前置会导致连接失败。
- **正确**：使用期货公司提供的 `tcp://交易前置地址:端口`。

### `EX011`：下单后未订阅 `watch_order()` 或直接丢弃 `insert_order()` 返回值
- **风险**：无法区分本地 `REJECTED`、已提交 `SUBMITTED` 与不明 `UNKNOWN`，也无法跟踪后续拒单原因（`Order.status_msg`）和成交量（`Order.volume_traded`）。
- **正确**：下单前创建 `orders = api.watch_order()`，并遍历 `results = api.insert_order(...)` 逐项记录结果与 `order_id`。

---

## MEDIUM（健壮性与边界项）

### `EX012`：未捕获 `ExError`
- **风险**：Token 失效、权益到期、超 IP 限制、网络不可恢复故障均以 `ExError` 抛出；未捕获会导致未记录上下文即崩溃退出。
- **正确**：在顶层包裹 `try ... except ExError as err:` 并记录 `str(err)`。

### `EX013`：循环调用 `download_kline_data()` 未做去重
- **风险**：按 `trading_day` 重读末日续拉会产生重复 K 线行。
- **正确**：拼接后执行 `frame.drop_duplicates("timestamp", keep="last").sort_values("timestamp", ignore_index=True)`，并保留 `next_day <= cursor` 防死循环检查。

### `EX014`：访问 `bids[0]` / `asks[0]` 未先检查盘口非空
- **风险**：初始快照或冷门合约盘口为空列表 `[]`，直接下标访问会抛 `IndexError`。
- **正确**：`if snapshot.bids:` / `if snapshot.asks:` 后再读取 `[0]`。

### `EX015`：未通过 `with ExApi(...)` 或 `api.close()` 清理资源
- **风险**：异常退出时连接与后台资源未及时释放。
- **正确**：优先使用 `with ExApi(...) as api:`，或在 `try/finally` 中调用 `api.close()`（同时记住关闭不会自动撤单）。
