# harness-engineering-demo

一套**去理论化、开箱即用**的 AI Agent 工程化落地示范仓库（Harness Engineering Demo）。仓库内部以一个真实可用的个人 AI Token 账单与缓存分析 CLI（`token-ledger`）作为演练靶场，完整演示如何用极简、确定性的工程护栏管住大模型的概率性输出。

- **项目总入口（给 Agent 看的功能路由表）**：[AGENTS.md](AGENTS.md)
- **阶段规划与看板**：[PLAN_v0.1.md](docs/plans/PLAN_v0.1.md) · [PLAN_v0.2.md](docs/plans/PLAN_v0.2.md) · [kanban/BOARD.md](kanban/BOARD.md)

## 一、仓库内置的工程化护栏（0-Token 确定性底座）

1. **极简功能路由（`AGENTS.md`）**：根文件控制在 30 行内，只写项目定位、全目录路由表与安全红线；模块规则按需加载。
2. **事前硬拦截（`.agents/hooks.json` + `scripts/pre_tool_guard.py`）**：拦截 `git reset --hard`、强推，以及未授权删改 `tests/` 既有断言或注入 `skip`。
3. **6 道确定性门禁（`scripts/gate_check.sh`）**：串联 `ruff check`、`ruff format`、`mypy --strict`、`arch_lint.py`（0-Token AST 架构守卫）、`guard_tests.py` 与 `pytest`。
4. **死循环熔断器（`scripts/circuit_breaker.py`）**：`gate_check.sh --card <ID>` 失败时自动记录报错指纹，同一报错连错 3 次强制停机流转至 `Blocked`。
5. **人工友好验收单（`tests/conftest.py`）**：`pytest` 末尾自动输出中文「人工验收清单」，并生成零 Java 依赖的 `reports/test-report.html`。

## 二、快速开始（读取本机真实消耗数据）

```bash
git clone git@github.com:imjustfrank/harness-engineering-demo.git
cd harness-engineering-demo
uv sync

# 1. 一键同步本机所有历史 Antigravity 与 Claude Code 对话（幂等去重）
uv run token-ledger sync all

# 2. 安装全局静默 Stop 回调（自动备份原配置，写入 ~/.token-ledger/ledger.db）
uv run token-ledger hook install antigravity
uv run token-ledger hook install claude-code

# 3. 查看真实账单汇总（默认美元 + 人民币换算 + 缓存命中率 + 缓存净省钱额）
uv run token-ledger summary
uv run token-ledger summary --group-by tool
uv run token-ledger summary --group-by strategy
```

## 三、开发与质量门禁

```bash
# 激活根目录 pre-commit 钩子
uv run pre-commit install

# 运行完整 6 道门禁与生成 HTML 验收报告
bash scripts/gate_check.sh
open reports/test-report.html
```
