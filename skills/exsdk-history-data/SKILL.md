---
name: exsdk-history-data
description: >-
  易行量化（exsdk）历史 K 线批量下载、长区间分页拼接去重、9999主力连续换月记录导出与外部回测数据准备。
  当用户询问 download_kline_data、批量下载期货/期权/主连历史 K 线、分页截断拼接、query_cont_history 换月记录、导出 CSV/Parquet 供回测使用，或断线缺口补拉历史 K 线时使用。
  Use for exsdk historical K-line batch download, pagination stitching, continuous rollover history export, and backtest dataset preparation.
  不用于直接命令行一键下载（请用 exsdk-cli）、实时行情/K线订阅（请用 exsdk-market-data）、CTP 下单撤单（请用 exsdk-ctp-trading）或策略静态安全审计（请用 exsdk-strategy-audit）。
---

# 易行量化（exsdk）历史 K 线下载与回测数据准备

本 Skill 覆盖 `api.tools.download_kline_data()` 历史 K 线批量下载、分页拼接去重、主连换月记录导出及衔接外部回测框架的数据口径说明。

> 完整接口契约与数据口径见 [history-spec.md](./references/history-spec.md)；完整命令行分页下载脚本见 [download_kline_paginated.py](./examples/download_kline_paginated.py)。

## 1. 产品边界与前提

- **不内置回测引擎或模拟撮合**：`exsdk` 负责输出标准 `pandas.DataFrame`（可导出 CSV / Parquet），衔接用户自有的回测框架。
- **支持范围**：期货具体合约、期权合约及 `9999` 主力连续均支持全部周期（`1m`、`5m`、`10m`、`15m`、`30m`、`1h`、`4h`、`1d`、`1w`、`mn`）。
- **无需 CTP 账户**：仅需 `EXSDK_TOKEN`（推荐环境变量读取），且历史下载与换月查询均为一次性调用，无需进入 `poll()` 循环。

## 2. 单次下载与返回口径

```python
frame = api.tools.download_kline_data(
    symbol="SHFE.au9999",
    period="1m",
    start="20260901",
    end="20260909",
    limit=10000,
)
```

关键约定：
- `start`、`end` 为 **`YYYYMMDD` 交易日**，包含首尾两天，须满足 `start <= end`（夜盘归属其所属交易日）。
- `limit` 为 `1–10000` 的整数（默认 `10000`），从 `start` 向后取数。
- 与 `watch_kline()` 不同：**历史下载不补齐空行**，无数据时返回带列名的空表；有数据时按 `timestamp` 升序排列，且 `frame.attrs` 包含 `symbol` 与 `period`。
- 周线（`1w`）、月线（`mn`）返回与 `[start, end]` 相交周期的整根 K 线。

## 3. 长区间分页拼接标准范式

单次最多返回 `10000` 行，跨月/跨年的分钟线必须分页拼接。标准做法如下：

1. 每次取 `page = api.tools.download_kline_data(symbol, period, cursor, end, limit=limit)`。
2. 当 `len(page) < limit` 时说明已到达区间末尾，结束循环。
3. 否则取 `next_day = page.iloc[-1]["trading_day"]` 作为下轮 `cursor`（**必须重读最后一天**，因为满页可能将该交易日截断）。
4. **防死循环守卫**：若 `next_day <= cursor`，说明单个交易日行数已触达 `limit`，无法继续推进，立即抛出异常提示缩小范围或调整周期。
5. 合并去重：
   ```python
   frame = pd.concat(pages, ignore_index=True)
   frame = frame.drop_duplicates("timestamp", keep="last").sort_values(
       "timestamp", ignore_index=True
   )
   ```

## 4. 回测与主连数据注意事项

1. **`9999` 主连不复权**：主连 K 线保留换月价差。若回测需要识别换月点或自行做复权拼接，配合调用 `api.query_cont_history(symbol, start=start, end=end, limit=500)` 导出换月记录（`trading_day` + `underlying_symbol`）。注意 `query_cont_history` 单次上限为 `500` 条。
2. **`turnover == 0` 不一定代表无成交**：历史补录数据的成交额可能缺失并以 `0` 表示，构建量价/成交额因子前应先核对数据覆盖情况。
3. **当前未结束 K 线会变化**：如果 `end` 包含当前尚未收盘的交易时段，末根 K 线之后仍可能更新。
4. **CSV 保存建议**：导出给 Excel / 外部工具时建议使用 `frame.to_csv("history.csv", index=False, encoding="utf-8-sig")`。
5. **实时断线补缺**：如果实时策略（`exsdk-market-data`）断线过久导致遗漏 K 线超过 `watch_kline` 的 `data_length` 窗口，可用 `download_kline_data()` 补拉缺口区间核对。
