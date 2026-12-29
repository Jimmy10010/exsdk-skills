---
name: exsdk-market-data
description: >-
  易行量化（exsdk）环境安装检查、期货/期权/9999主力连续合约查询、实时行情（Quote/Tick）与固定窗口 K 线（watch_kline）技术指标开发。
  当用户询问 exsdk 安装配置、EXSDK_TOKEN、query_symbols、query_symbol_info、query_cont_history、watch_quote、watch_tick、watch_kline、poll() 更新循环、K 线指标/信号提醒脚本，或排查行情无更新、K 线 NaN/补齐行问题时使用。
  Use for exsdk environment setup, contract discovery, realtime quotes/ticks, K-line windows, and indicator signal scripts.
  不用于直接命令行一键查询（请用 exsdk-cli）、批量下载历史 K 线（请用 exsdk-history-data）、CTP 账户下单撤单（请用 exsdk-ctp-trading）或存量策略静态安全审计（请用 exsdk-strategy-audit）。
---

# 易行量化（exsdk）实时行情、K 线与环境开发

本 Skill 覆盖 `exsdk` 的环境检查、合约与主连查询、单线程同步更新循环（`poll`）、实时快照（`Quote`）/成交行情（`Tick`）及固定窗口 K 线（`watch_kline`）指标计算。

> 完整接口签名与返回类型见 [api-market.md](./references/api-market.md)；字段定义与常见排查见 [data-market.md](./references/data-market.md)。

## 1. 环境检查与凭据准备

在安装或排查环境问题时，先运行本 Skill 目录下的零依赖诊断脚本 [scripts/check_env.py](./scripts/check_env.py)：

```bash
python <skill_dir>/scripts/check_env.py
```

关键硬约束：
- **Python 与平台**：仅支持 **CPython 3.12 至 3.15（64 位）**，平台为 Windows x86_64、Linux x86_64 或 macOS Apple Silicon arm64（仅提供预编译 wheel，不支持源码编译或 32 位环境）。
- **安装与升级**：使用独立虚拟环境 `python -m pip install exsdk`（升级 `python -m pip install --upgrade exsdk`），确认脚本运行与安装在同一环境。
- **Token 保管**：建议通过环境变量 `EXSDK_TOKEN` 读取，不要在脚本中硬编码明文 Token。

## 2. 核心更新模型与生命周期

`exsdk` 采用**单实例、单线程、同步事件循环**模型：

1. **线程与协程禁忌**：
   - 所有 `ExApi` 方法必须在创建实例的同一线程中调用。
   - **不可在运行中的 `asyncio` 事件循环里直接调用**（跨线程、关闭后调用或在 asyncio 中调用均可能抛 `RuntimeError`）。
   - 更新循环中避免长时间 CPU 阻塞，以免延迟行情与断线检测。
2. **先创建全部观察句柄，再进入统一 `poll()` 循环**：
   - 多个 `watch_*()` 共享同一个 `api.poll()` 循环。
   - 优先使用 `with ExApi(token=...) as api:` 管理资源。
3. **`poll(timeout)` 的正确循环写法**：
   - `poll(timeout)` 返回 `True` 表示本轮发布了数据或状态变化；返回 `False` **仅代表本次等待超时，不代表断线**；运行故障会直接抛 `ExError`。
   - 持续运行时**不要写 `while api.poll(5):`**（一次超时就会退出循环），必须写成：

```python
while True:
    if not api.poll(5):
        continue
    if quote.updated:
        ...
```

   - 需要任务总时限时，在循环外计算一次 `end_time = time.monotonic() + total_seconds`，每轮传入剩余秒数 `api.poll(remaining)`。
4. **快照与变化属性**：
   - `handle.data()` 返回独立快照，不随后续 `poll()` 变化；对 DataFrame 新增的指标列不会保留到下次 `data()`。
   - `handle.updated` 与 `bars.advanced` 都是**只读布尔属性**（不是方法，不加括号）。

## 3. 合约查询与 `9999` 主力连续

合约代码格式为 `交易所.合约`（如 `SHFE.rb2610`、`DCE.a2611-C-3700`、`SHFE.au9999`、`CZCE.MA9999`），**保留接口返回的原始大小写**。

- `api.query_symbols(ins_class, exchange_id=None, product_id=None, is_main=None)`：
  - `ins_class` 必填：`"FUTURE"`（具体期货）、`"OPTION"`（期权）、`"CONT"`（主连）。
  - 返回 `list[str]` 可能为空，订阅前先判断非空，不要假定顺序具有策略含义。
  - `is_main=True` 返回查询时刻的具体主力合约，后续不会自动换月；`OPTION` 与 `CONT` 的 `is_main` 恒为 `False`。
- `api.query_symbol_info(symbol)`：
  - 顶层含 `symbol`、`exchange_id`、`product_id`、`ins_class`、`is_main`、`data`。
  - 常用 `data` 字段：`price_tick`、`price_decs`、`volume_multiple`、`min_limit_order_volume`、`max_limit_order_volume`、`trading_time`、`underlying_symbol`。
- `9999` 主连特性：
  - 支持全周期实时行情、K 线与历史下载；**不复权，保留换月价差**；实盘下单必须通过 `info["data"]["underlying_symbol"]` 或 `quote.data().underlying_symbol` 解析具体合约（主连不可直接下单）。
  - 用 `api.query_cont_history(symbol, start=None, end=None, limit=100)`（上限 500）一次性查询换月记录，无需 `poll()`。

## 4. 实时行情（Quote 与 Tick）

- **行情快照 `watch_quote(symbol)`**：
  - 初始值：`timestamp=0`、`trading_day=""`、数值为 `NaN`、`bids`/`asks` 为空列表。
  - 使用价格前检查 `q.timestamp > 0 and math.isfinite(q.last_price)`；读取买一/卖一前必须先检查 `if q.bids:` / `if q.asks:`。
  - `q.volume` 和 `q.turnover` 是**当日累计值**，不是单笔增量。
  - 断线时保留最后一次快照，使用前检查 `q.timestamp`（Unix 毫秒，转 `datetime` 前先除以 `1000`）。
- **成交行情 `watch_tick(symbol)`**：
  - 同一合约有多条待提交 Tick 时，**缓冲只保留最后收到的一条**；不能把 `ticks.updated` 次数当成完整逐笔 Tick 统计。
  - 首次收到前 `tick.trading_day == ""`、`tick.timestamp == 0`、`tick.volume == 0`。

## 5. K 线窗口与指标计算（`watch_kline`）

支持期货、期权与 `9999` 主连，周期支持：`1m`、`5m`、`10m`、`15m`、`30m`、`1h`、`4h`、`1d`、`1w`、`mn`；`data_length` 范围 `1–10000`（默认 `200`）。

关键规则：
1. **必滤补齐行**：`bars.data()` 始终返回 `data_length` 行，历史不足时前部以 `timestamp=0`、`trading_day=""` 和数值 `NaN` 补齐。**绝对不要用 `frame.empty` 或 `len(frame)` 判断有效 K 线数，也不要 `fillna(0)`**，必须先过滤：
   ```python
   valid = frame.loc[frame["timestamp"] > 0]
   ```
2. **区分当前 K 线更新与新 K 线产生**：
   - `bars.updated`：末行数值变动或新增 K 线均为 `True`。
   - `bars.advanced`：仅当新增更高时间戳的 K 线（含空窗口收到首根）才为 `True`。
3. **末行未闭合与已完成 K 线去重**：
   - 末行 `valid.iloc[-1]` 可能仍在形成中；若策略按“收盘 K 线”触发，应在 `bars.advanced` 为 `True` 后处理 `valid.iloc[:-1]`，并用 `last_processed` 时间戳游标逐行去重（这样断线恢复一次推进多根 K 线时也能补齐处理）。
   - 若断线过久遗漏根数超过 `data_length`，需配合 `exsdk-history-data` 的 `download_kline_data()` 补拉核对。

完整可运行参考实现见 [kline_ma_signal.py](./examples/kline_ma_signal.py)。

## 6. 异常处理与自检清单

将 `ExApi` 创建、查询、订阅与 `poll()` 循环统一包裹在异常捕获中：
- `ExError`：Token 失效、订阅到期、超 IP 限制、网络/服务端故障（读取 `str(err)`）。
- `ValueError` / `TypeError`：参数取值或类型错误（如非法 `timeout`、空字符串）。
- `RuntimeError`：跨线程、关闭后调用、在运行中 `asyncio` 事件循环调用，或无订阅无账户时调用 `poll()`。

交付代码前核对：
- [ ] Token 通过环境变量读取，无硬编码凭据。
- [ ] 使用 `with ExApi(...) as api:`，且在进入循环前创建所有 `watch_*` 句柄。
- [ ] 有限等待使用 `while True: if not api.poll(timeout): continue`。
- [ ] K 线先过滤 `timestamp > 0`，价格用 `math.isfinite()` 校验，盘口先判非空。
- [ ] 按收盘 K 线触发时使用 `bars.advanced` + `last_processed` 时间戳游标。
- [ ] 若用户需要批量历史下载、CTP 下单或代码安全审计，及时指引或衔接对应兄弟 Skill。
