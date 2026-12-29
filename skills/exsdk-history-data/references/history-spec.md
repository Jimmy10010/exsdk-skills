# exsdk 历史数据下载与换月接口参考

> 基于易行量化官方文档 `https://skyzhi.com/llms-full.txt`。

## `api.tools.download_kline_data`

```python
api.tools.download_kline_data(
    symbol: str,
    period: Literal['1m', '5m', '10m', '15m', '30m', '1h', '4h', '1d', '1w', 'mn'],
    start: str,
    end: str,
    limit: int = 10000,
) -> pandas.DataFrame
```

| 参数 | 要求与说明 |
| --- | --- |
| `symbol` | 期货具体合约、期权合约或 `9999` 主连代码（保留服务端大小写） |
| `period` | 支持周期与 `watch_kline()` 一致：`1m`/`5m`/`10m`/`15m`/`30m`/`1h`/`4h`/`1d`/`1w`/`mn` |
| `start`、`end` | `YYYYMMDD` 格式的有效交易日，闭区间包含首尾，须满足 `start <= end`；夜盘按所属交易日归属 |
| `limit` | 单次最多返回根数，`1–10000` 的整数，默认 `10000` |

### 返回 DataFrame 结构

- 升序排列，`frame.attrs` 包含 `symbol` 与 `period`。
- 无数据时返回带列名的空 DataFrame（**不会**像 `watch_kline()` 那样补齐 `timestamp=0` 的占位行）。
- 周线、月线返回与指定交易日范围相交周期的整根 K 线。

| 列名 | 类型 | 说明 |
| --- | --- | --- |
| `timestamp` | `int64` | Unix 毫秒；分钟/小时线为窗口结束时间，日/周/月线分别为北京时间交易日/周一/月初零点 |
| `trading_day` | `object` (`str`) | `YYYYMMDD` 交易日；周月线为周期内最新交易日 |
| `open` / `high` / `low` / `close` | `float64` | 开 / 高 / 低 / 收盘价 |
| `volume` | `float64` | 周期成交量（手）；日线为当日累计值 |
| `turnover` | `float64` | 周期成交额（元）；历史补录数据可能为 `0`（代表缺失） |
| `open_interest` | `float64` | 周期最新持仓量（手），非周期累加值 |

---

## `api.query_cont_history`（主连换月记录）

```python
api.query_cont_history(
    symbol: str,
    start: str | None = None,
    end: str | None = None,
    limit: int = 100,
) -> list[dict]
```

- `symbol`：以 `9999` 结尾的主连合约代码（如 `SHFE.au9999`、`CZCE.MA9999`）。
- `start`、`end`：可选 `YYYYMMDD` 闭区间筛选；含起始基准标的和后续换月记录。
- `limit`：`1–500` 的整数，默认 `100`；传 `start` 时取最早匹配记录，不传 `start` 时取最近记录，最终均按交易日升序返回。
- 返回项示例：
  ```python
  [
      {"trading_day": "20260101", "underlying_symbol": "SHFE.au2609"},
      {"trading_day": "20260612", "underlying_symbol": "SHFE.au2612"},
  ]
  ```
- 无数据时返回空列表 `[]`；一次性快照，无需 `poll()`。

---

## 分页与数据质量边界

1. **满页截断处理**：若单页 `len(page) == limit`，最后一个 `trading_day` 可能只返回了部分 K 线，因此下一页游标必须设为该 `trading_day` 重新拉取，再用 `drop_duplicates("timestamp", keep="last")` 去重。
2. **游标停滞保护**：若 `next_day <= cursor`，说明单个交易日的数据量已达到 `limit` 上限，无法继续翻页，应中止并报错而不是死循环。
3. **主连价格不复权**：`9999` 主连保留换月跳空价差，周月线跨换月聚合主连日线。
4. **成交额缺失**：历史补录数据的 `turnover` 字段可能为 `0`，使用前须核实覆盖情况。
5. **异常捕获**：调用过程需捕获 `ExError`（鉴权/权益/服务故障）、`ValueError` / `TypeError`（非法日期范围或参数）。
