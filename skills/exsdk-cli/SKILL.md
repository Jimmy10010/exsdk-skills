---
name: exsdk-cli
description: >-
  易行量化（exsdk）统一命令行工具（CLI），直接通过单行命令完成环境诊断、策略安全审计、期货/期权/主连合约查询、实时 Quote/Tick/K线拉取、历史 K 线分页下载、CTP 资金/持仓/委托/成交查询及限价下单撤单。
  当用户想直接查询合约、看最新行情或 K 线、下载历史数据、查 CTP 账户持仓委托、直接执行下单撤单，或通过命令行（含 --json）操作易行量化而无需编写 Python 脚本时使用。
  Use for running direct exsdk CLI commands (env, audit, symbols, info, cont-history, quote, tick, kline, history, account, positions, orders, trades, insert-order, cancel-order) with optional --json output.
  如果用户需要编写长期运行的自定义 Python 策略脚本，请使用 exsdk-market-data、exsdk-history-data 或 exsdk-ctp-trading。
---

# 易行量化（exsdk）统一 CLI 使用指南

本 Skill 提供单文件、零额外第三方依赖的统一命令行工具 [scripts/exsdk_cli.py](./scripts/exsdk_cli.py)，让 AI Agent 或开发者直接用命令查询行情、下载历史数据、操作 CTP 账户及审计代码，所有子命令均支持 `--json` 严格 JSON 输出。

> 完整子命令参数表与环境变量说明见 [references/commands.md](./references/commands.md)。

## 1. 调用方式

所有命令均运行本 Skill 目录下的 `scripts/exsdk_cli.py`：

```bash
python <skill_dir>/scripts/exsdk_cli.py <subcommand> [options] [--json]
```

凭据通过环境变量传入（无需在命令行中暴露密码）：
- 行情与历史数据：`EXSDK_TOKEN`
- CTP 账户与交易：`CTP_BROKER_ID`、`CTP_USER_ID`、`CTP_PASSWORD`、`CTP_FRONT_URL`（`tcp://...`）、`CTP_APP_ID`、`CTP_AUTH_CODE`，可选 `CTP_IS_PRODUCTION`（默认 `true`，命令行可用 `--sim` 切测评/仿真、`--prod` 切生产）。

## 2. 子命令速查

| 分类 | 子命令 | 用途 |
| --- | --- | --- |
| 本地工具 | `env` | 诊断 Python 版本、架构、`exsdk`/`pandas` 与环境变量（无需联网） |
| 本地工具 | `audit <targets...>` | 对 `.py` 文件或目录执行 `EX001`–`EX015` 静态安全审计（无需联网） |
| 合约查询 | `symbols` | 查询 `FUTURE` / `OPTION` / `CONT` 合约列表 |
| 合约查询 | `info <symbol>` | 查询合约详情（`price_tick`、`volume_multiple`、手数限制、`underlying_symbol`） |
| 合约查询 | `cont-history <symbol>` | 查询 `9999` 主连换月记录（上限 500） |
| 实时行情 | `quote <symbol>` | 获取最新一条有效行情快照（自动等待 `timestamp > 0` 与有限价） |
| 实时行情 | `tick <symbol>` | 等待下一条成交行情快照 |
| 实时行情 | `kline <symbol>` | 读取固定窗口 K 线（自动过滤 `timestamp > 0` 补齐行） |
| 历史下载 | `history <symbol>` | 按交易日自动分页拼接去重下载历史 K 线，支持导出 CSV 与主连换月 JSON |
| CTP 查询 | `account` | 查询资金快照（权益、可用资金、保证金、手续费、盈亏） |
| CTP 查询 | `positions` | 查询持仓（支持 `--symbol`、`--nonzero`） |
| CTP 查询 | `orders` | 查询当日委托（支持 `--symbol`、`--alive`） |
| CTP 查询 | `trades` | 查询当日成交（支持 `--symbol`） |
| CTP 交易 | `insert-order <symbol>` | 提交普通投机限价委托并限时跟踪回报（自动校验非 `9999`、价位与手数） |
| CTP 交易 | `cancel-order <order_id>` | 按本地 `order_id`（非 `order_sys_id`）撤单并限时跟踪结果 |

## 3. 常用命令示例

```bash
# 1. 环境检查 & 策略审计
python <skill_dir>/scripts/exsdk_cli.py env --json
python <skill_dir>/scripts/exsdk_cli.py audit path/to/strategy.py --json

# 2. 查上期所主力合约、合约详情、黄金主连换月记录
python <skill_dir>/scripts/exsdk_cli.py symbols -c FUTURE -e SHFE --main
python <skill_dir>/scripts/exsdk_cli.py info SHFE.au9999 --json
python <skill_dir>/scripts/exsdk_cli.py cont-history SHFE.au9999 --start 20260101

# 3. 看实时行情与最近 20 根 15m 有效 K 线
python <skill_dir>/scripts/exsdk_cli.py quote SHFE.au9999 --json
python <skill_dir>/scripts/exsdk_cli.py kline SHFE.au9999 -p 15m --tail 20

# 4. 分页下载历史 1m K 线并同时导出换月记录
python <skill_dir>/scripts/exsdk_cli.py history SHFE.au9999 -p 1m --start 20260901 --end 20260930 -o au_1m.csv --export-rollover au_roll.json

# 5. 查询 CTP 资金/持仓（加 --sim 连接仿真/测评前置）
python <skill_dir>/scripts/exsdk_cli.py account --sim --json
python <skill_dir>/scripts/exsdk_cli.py positions --sim --nonzero

# 6. 提交限价单 & 按本地 order_id 撤单
python <skill_dir>/scripts/exsdk_cli.py insert-order SHFE.rb2610 -d BUY -o OPEN -v 1 -p 3500 --align-tick --wait 15 --sim
python <skill_dir>/scripts/exsdk_cli.py cancel-order "1:12345:1" --wait 15 --sim
```

## 4. 使用提示

- Agent 需要二次解析字段时，始终附加 `--json`（内部已将 `NaN`/`Inf` 规范化为 `null`）。
- `insert-order` 与 `cancel-order` 属于真实柜台操作；若返回 `UNKNOWN` 或 `--wait` 超时未终态，请先用 `orders` / `trades` / `positions` 核对，不要盲目重复下单。
- 命令退出后关闭 `ExApi` 不会撤销柜台未成交挂单。
