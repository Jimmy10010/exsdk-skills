# exsdk-cli 子命令完整参数参考

调用格式：`python <skill_dir>/scripts/exsdk_cli.py <subcommand> [options]`

所有子命令均支持 `--json`（放在子命令前后均可），输出严格 RFC-8259 JSON（`NaN` / `Inf` 自动转为 `null`）。发生错误时退出码为 `1`，`--json` 模式下输出 `{"error": "...", "message": "..."}`。

## 环境变量

| 变量 | 用途 | 必填范围 |
| --- | --- | --- |
| `EXSDK_TOKEN` | 易行量化个人中心 SDK Token（可用 `--token` 覆盖） | 除 `env` / `audit` 外全部命令 |
| `CTP_BROKER_ID` | 期货公司代码 | CTP 命令 |
| `CTP_USER_ID` | 资金账号 | CTP 命令 |
| `CTP_PASSWORD` | 交易密码 | CTP 命令 |
| `CTP_FRONT_URL` | `tcp://` 开头的 CTP 交易前置 | CTP 命令 |
| `CTP_APP_ID` | 穿透式客户端标识 | CTP 命令 |
| `CTP_AUTH_CODE` | 穿透式客户端授权码 | CTP 命令 |
| `CTP_IS_PRODUCTION` | `true`/`false`，默认 `true`（可用 `--sim` / `--prod` 覆盖） | CTP 命令（可选） |

---

## 本地诊断与审计

### `env`
检查 CPython 3.12–3.15、64 位架构、平台 wheel 支持、`exsdk`/`pandas` 导入及 `EXSDK_TOKEN`/`CTP_*` 就绪状态（绝不输出密钥明文）。

### `audit <targets...>`
- `targets`：一个或多个 `.py` 文件或目录。
- 扫描 `EX001`–`EX015` 规则；存在 `CRITICAL` 或语法错误时返回退出码 `1`。

---

## 合约与实时行情

### `symbols`
- `-c, --class {FUTURE,OPTION,CONT}`（必填）
- `-e, --exchange`：交易所代码（如 `SHFE`、`DCE`、`CZCE`、`CFFEX`、`INE`、`GFEX`）
- `-p, --product`：品种代码（如 `au`、`rb`、`IF`）
- `--main` / `--non-main`：筛选主力标记（互斥）
- `--limit N`：限制展示条数（默认 `0` 显示全部）

### `info <symbol>`
返回 `query_symbol_info(symbol)` 顶层字段及 `data` 详情字典。

### `cont-history <symbol>`
- `--start YYYYMMDD`、`--end YYYYMMDD`（可选）
- `--limit`：`1–500`，默认 `100`

### `quote <symbol>`
- `--timeout`：总等待秒数，默认 `10`。等待 `timestamp > 0` 且 `last_price` 有限的有效快照；超时无有效快照退出码为 `1`。

### `tick <symbol>`
- `--timeout`：总等待秒数，默认 `10`。等待下一条成交 Tick 快照；超时未收到退出码为 `1`。

### `kline <symbol>`
- `-p, --period`：`1m|5m|10m|15m|30m|1h|4h|1d|1w|mn`（默认 `15m`）
- `-n, --length`：窗口长度 `1–10000`（默认 `200`）
- `--tail`：仅输出最近 N 根有效 K 线（`0` 为全部，默认 `20`）；自动过滤 `timestamp > 0` 补齐行。

---

## 历史数据下载

### `history <symbol>`
- `-p, --period`：周期（默认 `1m`）
- `--start YYYYMMDD`、`--end YYYYMMDD`（必填）
- `--limit`：单页条数 `1–10000`（默认 `10000`）
- `-o, --output`：导出 CSV 路径（`utf-8-sig`）；不传时打印/输出最近 `--tail` 行预览
- `--export-rollover`：仅适用于 `9999` 主连，同步导出 `query_cont_history()` 至指定 JSON 路径
- `--tail`：未传 `--output` 时的预览行数（默认 `20`，`0` 为全部）

---

## CTP 账户与交易

所有 CTP 命令均支持 `--timeout 30`（等待 `READY` 超时秒数）、`--sim`（`is_production_mode=False`）、`--prod`（`is_production_mode=True`）。

### `account`
等待 `READY` 后输出 `Account` 资金快照。

### `positions`
- `--symbol`：可选合约筛选
- `--nonzero`：仅显示多空持仓不全为 0 的合约

### `orders`
- `--symbol`：可选合约筛选
- `--alive`：仅显示 `PENDING` / `ALIVE` 状态委托

### `trades`
- `--symbol`：可选合约筛选

### `insert-order <symbol>`
- `-d, --direction {BUY,SELL}`（必填）
- `-o, --offset {OPEN,CLOSE}`（必填）
- `-v, --volume`：正整数手数（必填）
- `-p, --price`：正有限限价（必填）
- `--align-tick`：使用 `Decimal` 自动对齐到最近 `price_tick` 整数倍（不传时若价位非 `price_tick` 整数倍将直接报错）
- `--wait`：提交后限时跟踪秒数，默认 `15`（`0` 表示仅返回即时 `TradingResult` 不等待）
- 校验规则：拒绝 `9999` 主连下单；根据 `query_symbol_info()` 校验 `price_tick` 与 `min/max_limit_order_volume`；不会对 `UNKNOWN` 自动重发。

### `cancel-order <order_id>`
- `order_id`：本地订单号（`FrontID:SessionID:OrderRef`），不可传交易所 `order_sys_id`。
- `--wait`：撤单后限时跟踪秒数，默认 `15`（`0` 表示仅返回即时结果）。
