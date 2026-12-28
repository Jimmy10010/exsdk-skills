# exsdk 行情数据类型与常见排查

## `Quote`（行情快照）

初始状态（未收到行情前）：`trading_day=""`、`timestamp=0`、数值字段为 `NaN`、`bids=[]`、`asks=[]`、`underlying_symbol=""`。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `symbol` | `str` | 合约代码，如 `SHFE.rb2610`、`DCE.a2611-C-3700` |
| `trading_day` | `str` | 交易日，格式 `YYYYMMDD`（夜盘可能与自然日不同） |
| `timestamp` | `int` | 行情时间，Unix 毫秒（转 `datetime` 先 `/ 1000`） |
| `open` / `highest` / `lowest` / `last_price` | `float` | 开盘价 / 最高价 / 最低价 / 最新价 |
| `pre_settlement` / `pre_close` | `float` | 昨结算价 / 昨收盘价 |
| `upper_limit` / `lower_limit` | `float` | 涨停价 / 跌停价 |
| `volume` | `float` | 当前交易日**累计**成交量（手），非单次增量 |
| `turnover` | `float` | 当前交易日**累计**成交额（元） |
| `open_interest` | `float` | 当前持仓量（手） |
| `bids` | `list` | 买盘档位列表，每项为 `(price, volume)`；读 `bids[0]` 前须判非空 |
| `asks` | `list` | 卖盘档位列表，每项为 `(price, volume)`；读 `asks[0]` 前须判非空 |
| `underlying_symbol` | `str` | 主连当前真实标的；普通合约或未收到时为 `""` |

---

## `Tick`（成交行情快照）

每条推送对应一次 CTP 成交行情更新，可能汇总多笔成交；同合约多条待提交时仅保留最新一条。
初始状态：`symbol` 为订阅合约、`trading_day=""`、`underlying_symbol=""`、`timestamp=0`、`volume=0`，其余数值字段为 `NaN`，`trade_type` 与 `aggressor_side` 为 `"UNKNOWN"`。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `symbol` | `str` | 合约代码 |
| `trading_day` | `str` | `YYYYMMDD` 交易日 |
| `timestamp` | `int` | Unix 毫秒时间戳 |
| `last_price` | `float` | 成交价 |
| `volume` | `int` | 本条记录成交量（手） |
| `turnover` | `float` | 成交额（元，缺失时为 `NaN`） |
| `open_interest` | `float` | 当前持仓量（手，缺失时为 `NaN`） |
| `open_interest_change` | `float` | 增仓（手，可为负数，缺失时为 `NaN`） |
| `trade_type` | `str` | 开平类型：`DOUBLE_OPEN`（双开）、`DOUBLE_CLOSE`（双平）、`LONG_OPEN`（多开）、`SHORT_OPEN`（空开）、`LONG_CLOSE`（多平）、`SHORT_CLOSE`（空平）、`LONG_SWITCH`（多换）、`SHORT_SWITCH`（空换）、`UNKNOWN` |
| `aggressor_side` | `str` | 主动买卖：`BUY`、`SELL`、`UNKNOWN` |
| `underlying_symbol` | `str` | 主连真实标的；普通合约或未收到时为 `""` |

---

## K 线 `pandas.DataFrame`

`watch_kline()` 固定返回 `data_length` 行，不足时前部补 `timestamp=0`、`trading_day=""`、数值 `NaN`。`frame.attrs` 包含 `symbol` 与 `period`。

| 列名 | 类型 | 含义 |
| --- | --- | --- |
| `timestamp` | `int64` | Unix 毫秒；分钟/小时线标记窗口结束时间；日/周/月线分别标记北京时间交易日/周一/月初零点 |
| `trading_day` | `object` (`str`) | `YYYYMMDD` 交易日；周月线为周期内最新交易日 |
| `open` / `high` / `low` / `close` | `float64` | 开 / 高 / 低 / 收盘价 |
| `volume` | `float64` | 该周期成交量（手）；日线为当日累计值 |
| `turnover` | `float64` | 该周期成交额（元）；历史补录数据可能为 `0`（代表缺失） |
| `open_interest` | `float64` | 该周期最新持仓量（手），非周期累加值 |

---

## 合约详情字典（`query_symbol_info(symbol)["data"]`）

程序应使用 `.get()` 处理缺失或空值：

| 字段 | 含义 |
| --- | --- |
| `name` | 合约名称 |
| `price_tick`、`price_decs` | 最小变动价位、价格小数位数（合法限价必须按 `price_tick` 整数倍核对） |
| `volume_multiple` | 合约乘数 |
| `min_limit_order_volume`、`max_limit_order_volume` | 单笔限价委托最小 / 最大手数 |
| `delivery_year`、`delivery_month` | 交割年、月 |
| `trading_time` | 交易时段字典，含 `day`、`night` 列表 |
| `underlying_symbol` | 期权标的，或 `9999` 主连当前真实期货合约 |
| `option_class`、`strike_price` | 期权类别、行权价 |
| `exercise_year`、`exercise_month` | 期权行权年、月 |

---

## 常见行情与环境问题排查

| 现象 / 报错 | 原因与处理 |
| --- | --- |
| `pip install exsdk` 找不到匹配版本 | 检查是否为 **CPython 3.12–3.15（64 位）** 及受支持架构（Win/Linux x86_64、macOS arm64）；确认安装与运行在同一虚拟环境 |
| 订阅后一直没有新行情 | 确认已持续调用 `poll()`、未把 `while api.poll(5):` 写死退出、合约处于交易时段且有成交；超时 `False` 不等于断线 |
| 价格为 `NaN` 或 `bids`/`asks` 为空 | 刚订阅尚未到达数据或合约冷门无盘口，读取前必须检查 `timestamp > 0`、`math.isfinite()` 与盘口非空 |
| K 线始终 200 行但指标算不出（全 `NaN`） | 未过滤前部补齐行：先执行 `valid = frame.loc[frame["timestamp"] > 0]` 再判断有效行数 |
| Token 无效 / 订阅到期 / 超出 IP 限制 | 捕获 `ExError` 查看 `str(error)`；核对个人中心 Token 与权益，停止多余设备进程或重置 Token 后重建 `ExApi` |
| `RuntimeError` | 检查是否跨线程、在运行中 `asyncio` 事件循环内调用、关闭后继续调用，或未订阅行情也未配 CTP 账户就调用 `poll()` |
