# exsdk-skills

面向 **易行量化（`exsdk`）** 的通用 Agent Skills 套件，严格基于官方完整文档（<https://skyzhi.com/docs/full.md>）构建，遵循开放 Agent Skills 目录规范，可直接用于 Claude Code、Codex、Cursor、Antigravity 等支持 `skills/` 的 AI 编程工具。

## 套件总览

仓库按量化开发工作流拆分为 5 个独立自包含的 Skill，按需渐进加载，避免上下文冗余：

| Skill | 适用场景 | 附带脚本 / 示例 |
| --- | --- | --- |
| [`exsdk-cli`](./skills/exsdk-cli/SKILL.md) | 统一命令行工具：单行命令直接查合约/主连、看实时 Quote/Tick/K 线、分页下历史数据、查 CTP 资金/持仓/委托/成交、下单撤单、环境诊断与策略审计（全命令支持 `--json`） | `scripts/exsdk_cli.py`（15 子命令单文件 CLI） |
| [`exsdk-market-data`](./skills/exsdk-market-data/SKILL.md) | 环境安装排查、合约与 `9999` 主连查询、实时快照（`Quote`）/成交行情（`Tick`）、固定窗口 K 线（`watch_kline`）与技术指标信号脚本 | `scripts/check_env.py`（环境诊断）<br>`examples/kline_ma_signal.py`（完成 K 线均线提醒） |
| [`exsdk-history-data`](./skills/exsdk-history-data/SKILL.md) | 历史 K 线批量下载（`download_kline_data`）、长区间分页拼接去重、`query_cont_history` 换月记录与回测数据导出 | `examples/download_kline_paginated.py`（分页下载与换月导出） |
| [`exsdk-ctp-trading`](./skills/exsdk-ctp-trading/SKILL.md) | `CtpAccount` 本地直连、资金/持仓/订单/成交只读观察、普通投机限价委托与撤单、状态跟踪及断线/重启对账 | `examples/ctp_readonly_monitor.py`（只读账户监控）<br>`examples/ctp_limit_order_lifecycle.py`（限价下单跟踪与撤单） |
| [`exsdk-strategy-audit`](./skills/exsdk-strategy-audit/SKILL.md) | 策略脚本静态安全审计（15 条 `exsdk` 核心接口与风控规则）与实盘前体检 | `scripts/audit_strategy.py`（零依赖 AST 静态扫描器） |

## 安装与使用

### 方式一：通过 CLI 安装（推荐）

```bash
npx skills add Jimmy10010/exsdk-skills
```

### 方式二：手动复制到项目的 Skills 目录

每个 Skill 均完全自包含，可复制全部或按需复制单个子目录到你使用的 AI 工具目录：

- **Claude Code**：复制到 `.claude/skills/`（或全局 `~/.claude/skills/`）
- **Codex / Antigravity**：复制到 `.agents/skills/`
- **Cursor**：复制到 `.cursor/skills/`

## 配套命令行工具（零额外依赖）

`exsdk-cli` 提供单文件统一命令行入口，所有子命令支持 `--json` 严格 JSON 输出：

```bash
# 查看全部子命令帮助
python skills/exsdk-cli/scripts/exsdk_cli.py --help

# 本地诊断与策略安全审计（无需联网）
python skills/exsdk-cli/scripts/exsdk_cli.py env --json
python skills/exsdk-cli/scripts/exsdk_cli.py audit path/to/your_strategy.py

# 合约查询、实时快照、K 线与历史分页下载（需 EXSDK_TOKEN）
python skills/exsdk-cli/scripts/exsdk_cli.py symbols -c FUTURE -e SHFE --main
python skills/exsdk-cli/scripts/exsdk_cli.py quote SHFE.au9999 --json
python skills/exsdk-cli/scripts/exsdk_cli.py kline SHFE.au9999 -p 15m --tail 20
python skills/exsdk-cli/scripts/exsdk_cli.py history SHFE.au9999 -p 1m --start 20260901 --end 20260930 -o au_1m.csv

# CTP 账户查询与限价委托/撤单（需 EXSDK_TOKEN + CTP_* 环境变量）
python skills/exsdk-cli/scripts/exsdk_cli.py account --sim --json
python skills/exsdk-cli/scripts/exsdk_cli.py positions --sim --nonzero
python skills/exsdk-cli/scripts/exsdk_cli.py insert-order SHFE.rb2610 -d BUY -o OPEN -v 1 -p 3500 --align-tick --sim
python skills/exsdk-cli/scripts/exsdk_cli.py cancel-order "1:12345:1" --sim
```

## 文档基准

- 官方参考文档：<https://skyzhi.com/docs/full.md>
- 凭据安全约定：所有示例脚本均通过环境变量（`EXSDK_TOKEN`、`CTP_BROKER_ID`、`CTP_USER_ID`、`CTP_PASSWORD`、`CTP_FRONT_URL`、`CTP_APP_ID`、`CTP_AUTH_CODE`）读取凭据，不硬编码敏感信息。
