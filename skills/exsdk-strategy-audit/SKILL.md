---
name: exsdk-strategy-audit
description: >-
  易行量化（exsdk）策略脚本静态安全审计与实盘前隐患核查。
  当用户要求审查、审计、体检、排查 exsdk 策略代码中的 bug 或实盘风险（如硬编码凭据、9999主连下单、UNKNOWN重发、while api.poll(5)、asyncio误用、K线补齐行未过滤、只读Mapping误用、cancel_order错传order_sys_id等）时使用。
  Use for auditing, reviewing, and pre-live safety checking exsdk Python strategy scripts with static AST analysis and manual checklists.
  不用于直接命令行执行行情或交易操作（请用 exsdk-cli）、从零编写新行情脚本（请用 exsdk-market-data）、历史下载（请用 exsdk-history-data）或新建交易脚本（请用 exsdk-ctp-trading）。
---

# 易行量化（exsdk）策略代码安全审计

本 Skill 通过**零依赖 AST 静态扫描脚本 + 人工语义核查清单**，系统识别 `exsdk` 策略代码中的接口误用与实盘隐患，输出按严重等级分类的整改报告。

> 15 条审计规则详情（含错误/正确对照）见 [audit-checklist.md](./references/audit-checklist.md)；自动化扫描脚本见 [audit_strategy.py](./scripts/audit_strategy.py)。

## 1. 审计执行步骤

### 第一步：运行静态扫描脚本

对目标文件或策略目录执行本 Skill 目录下的 AST 静态检查脚本 [scripts/audit_strategy.py](./scripts/audit_strategy.py)（仅依赖 Python 标准库）：

```bash
python <skill_dir>/scripts/audit_strategy.py <path/to/strategy.py>
```

需要结构化输出供程序处理时加 `--json`：

```bash
python <skill_dir>/scripts/audit_strategy.py --json <path/to/strategy_or_dir>
```

退出码说明：
- `0`：未发现 `CRITICAL` 级别问题（仍需查看 `HIGH` / `MEDIUM` 项）。
- `1`：存在至少一个 `CRITICAL` 问题或目标文件存在语法错误。

### 第二步：人工语义核查（补足静态扫描盲区）

静态分析无法完全覆盖动态逻辑，对以下高价值语义项做快速人工复核（详见 [audit-checklist.md](./references/audit-checklist.md)）：

1. **合约与价位校验**：动态拼接的下单合约是否可能落到 `9999` 主连？`limit_price` 是否按 `price_tick` 整数倍对齐（而非仅 `round(price, price_decs)`）？手数是否落在 `[min_limit_order_volume, max_limit_order_volume]` 内？
2. **平仓拆单与部分成交**：上期所（`SHFE`）/能源中心（`INE`）`offset="CLOSE"` 可能拆为 `CLOSE_YESTERDAY` / `CLOSE_TODAY` 多子单且非原子，策略是否正确跟踪每个 `TradingResult` 及部分成交后撤单（`CANCELLED` 且 `volume_traded > 0`）？
3. **K 线收盘去重与断线恢复**：若策略按完成 K 线发信号，是否用 `bars.advanced` + `last_processed` 时间戳游标处理 `valid.iloc[:-1]`，而非直接拿未收盘末行 `iloc[-1]`？断线恢复回到 `READY` 后是否先核对持仓/订单/成交再继续交易？
4. **多客户端与程序重启**：同账户其他客户端的订单/成交也会出现在 `watch_order()` / `watch_trade()` 中，策略是否持久化并按自己的 `order_id` 对账？
5. **退出与超时语义**：是否误以为 `poll(timeout)` 超时或 `api.close()` 会自动撤销挂单？

## 2. 风险分级标准

| 等级 | 含义 | 典型示例 |
| --- | --- | --- |
| `CRITICAL` | 凭据泄露、必然失败或直接导致重复下单/误单的高危问题 | 硬编码 Token/CTP 密码（`EX001`）、主连 `9999` 下单（`EX002`）、`cancel_order` 误传 `order_sys_id`（`EX003`）、未检查 `trading_status` 下单（`EX004`）、`UNKNOWN` 自动重发（`EX005`） |
| `HIGH` | 运行期易崩溃、循环异常退出或指标/数据结构计算错误 | `while api.poll(5):`（`EX006`）、`async def` 内调用 `ExApi`（`EX007`）、K 线未过滤 `timestamp > 0` 或 `fillna(0)`（`EX008`）、把只读 `Mapping` 当单对象或写入（`EX009`）、`front_url` 非 `tcp://`（`EX010`）、下单未跟踪回报（`EX011`） |
| `MEDIUM` | 健壮性不足或边界条件欠缺 | 未捕获 `ExError`（`EX012`）、分页下载未去重（`EX013`）、读取 `bids[0]`/`asks[0]` 未判空（`EX014`）、未用 `with` 或 `close()`（`EX015`） |

## 3. 输出报告格式

向用户汇报审计结论时，按以下结构精简呈现：
1. **总体结论**：统计 `CRITICAL` / `HIGH` / `MEDIUM` 数量，明确当前是否适合直接运行。
2. **逐项问题清单**：按严重度排序，每项写明 `规则编号`、`文件路径:行号`、`具体风险` 与 `最小修改代码`。
3. **人工核查补充**：列出静态脚本未覆盖但值得用户确认的 1–3 项动态逻辑提醒（如有）。
