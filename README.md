# exsdk-skills

面向 **易行量化（`exsdk`）** 的通用 Agent Skills 套件，严格基于官方完整文档（<https://skyzhi.com/docs/full.md>）构建，遵循开放 Agent Skills 目录规范，可直接用于 Claude Code、Codex、Cursor、Antigravity 等支持 `skills/` 的 AI 编程工具。

## 套件总览

仓库按量化开发工作流拆分为 4 个独立自包含的 Skill，按需渐进加载，避免上下文冗余：

| Skill | 适用场景 | 附带脚本 / 示例 |
| --- | --- | --- |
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

## 配套命令行脚本（零外部依赖）

仅依赖 Python 标准库，可直接运行：

```bash
# 1. 诊断当前 Python 环境是否满足 exsdk 要求（CPython 3.12-3.15 / 64位 / 架构 / EXSDK_TOKEN）
python skills/exsdk-market-data/scripts/check_env.py

# 2. 对已有 exsdk 策略脚本做静态安全审计（支持单文件或目录，支持 --json）
python skills/exsdk-strategy-audit/scripts/audit_strategy.py path/to/your_strategy.py
```

## 文档基准

- 官方参考文档：<https://skyzhi.com/docs/full.md>
- 凭据安全约定：所有示例脚本均通过环境变量（`EXSDK_TOKEN`、`CTP_BROKER_ID`、`CTP_USER_ID`、`CTP_PASSWORD`、`CTP_FRONT_URL`、`CTP_APP_ID`、`CTP_AUTH_CODE`）读取凭据，不硬编码敏感信息。
