# token-ledger 项目总入口（AGENTS.md）

> **项目目的**：个人 AI Token 账单与缓存命中率记账 CLI（`uv` + Python 3.12 + SQLite + Typer），统一统计 `antigravity` / `claude-code` / `codex` / `gemini-cli` 的真实消耗与缓存省钱效果。默认全局账本：`~/.token-ledger/ledger.db`。

## 1. 目录结构与功能路由表（按需直达，严禁盲扫全库）

| 路径 | 负责功能 | 修改前按需读取 / 说明 |
| :--- | :--- | :--- |
| `config.toml` & `src/token_ledger/config.py` | 币种、汇率、指标开关、模型单价配置加载 | 新增指标或调整单价时改这里 |
| `src/token_ledger/core/` | 领域模型、整数纳美元计费、人民币换算、缓存命中率与净省钱额 | 先读 `src/token_ledger/core/AGENTS.md` |
| `src/token_ledger/storage/` | SQLite 建表、参数化读写、`step_index` 幂等去重 | 先读 `src/token_ledger/storage/AGENTS.md` |
| `src/token_ledger/collectors/` | 真实工具日志采集器与回调（`antigravity.py` / `claude_code.py`） | 接入新工具或改回调逻辑时改这里 |
| `src/token_ledger/cli/main.py` | CLI 入口（`add`/`import`/`sync`/`watch`/`hook`/`summary`） | 仅做参数解析与表格展示，严禁写 SQL |
| `tests/` | 单测与中文验收清单（`conftest.py` 生成 `reports/test-report.html`） | 每条新测试必须写一行中文 docstring |
| `scripts/` | 确定性门禁与护栏（`gate_check.sh` / `arch_lint.py` / `guard_tests.py` / `pre_tool_guard.py` / `circuit_breaker.py`） | 架构红线已下沉为 0-Token 静态检查 |
| `.agents/hooks.json` | 原生 `PreToolUse` 事前硬拦截钩子配置 | 自动拦截高危命令与未授权篡改测试 |
| `docs/plans/` & `kanban/BOARD.md` | 版本设计规划（`PLAN_v0.1.md` / `PLAN_v0.2.md`）与任务状态墙 | 动手前先看当前规划与卡片状态 |

## 2. 安全与协作红线（[SAFETY-LOCK] 消融测试不可删除）
- **严禁私自删改既有测试断言或加 skip/xfail**：只能新增测试，修改旧测试须人工授权（由 `scripts/guard_tests.py` 强制拦截）。
- **死循环熔断**：同一报错连续 **3 次** 未解决，立即停机将报错写入 `kanban/BOARD.md` 的 `Blocked` 列交给人处理。
- **数据安全**：只读外部工具日志，严禁删库、强推分支或硬重置。

## 3. 验收与常用命令
- 任务验收门禁（含自动熔断联动）：`bash scripts/gate_check.sh --card <CARD-ID>`
- 单独跑测试与生成 HTML 验收报告：`uv run pytest`（报告输出至 `reports/test-report.html`）
