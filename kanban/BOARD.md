# token-ledger 任务看板

> 熔断红线：同一报错连续失败 **3 次** 或单卡超过 **8 轮**，立即停机将卡片移入 `Blocked` 并记录报错指纹交给人处理。

## Todo
- *(v0.1 与 v0.2 Antigravity / Claude Code 真实采集均已完成；后续待补齐 P1 计费前缀匹配与子 Agent 去重、Codex / Gemini CLI 采集器及 v0.3 消融对比)*

## In Progress
- *(空；认领新卡时按下方最小契约填写，供跨会话干净接力)*
<!--
- **`CARD-XX` 卡片标题**
  - 目标与边界：<一句话目标；明确不做什么>
  - 涉及文件：<最小文件列表>
  - 验收标准：<可脚本验证的 AC>
-->

## Blocked
- *(暂无卡点)*

## Done
- **`CARD-01` 工程底座与护栏初始化**（v0.1）：`uv`、`pyproject.toml`、`.pre-commit-config.yaml`、`config.toml`、`AGENTS.md`、`PLAN_v0.1.md`、`scripts/` 三件套。
- **`CARD-02` 配置加载与 SQLite 存储层**（v0.1）：`config.py` + `storage/db.py` + `tests/test_storage.py`。
- **`CARD-03` 核心计费、人民币换算与基础缓存命中率**（v0.1）：`core/models.py` + `core/pricing.py` + `tests/test_pricing.py`。
- **`CARD-04` CLI 入口与全量门禁验收**（v0.1）：`cli/main.py`（`add` / `import` / `summary`）+ `tests/test_cli.py`。
- **`CARD-05` 幂等去重与全局默认库**（v0.2）：`step_index` + `UNIQUE(tool, session_id, step_index)` + 默认库迁移至 `~/.token-ledger/ledger.db`。
- **`CARD-06` Google Antigravity 真实日志解析器**（v0.2）：`collectors/antigravity.py`（解析 `PLANNER_RESPONSE`、自动识别 `same-model-sticky` / `model-switched`、只读关联工作区项目名）。
- **`CARD-07` `sync`、`hook` 回调与 `watch` 接入**（v0.2）：支持 `sync antigravity`、`hook antigravity`、`hook install/uninstall` 与可选 `watch`。
- **`CARD-08` 真实历史同步与全局回调验收**（v0.2）：本机 30 个会话 847 条真实记录入库、全局 `~/.gemini/config/hooks.json` 安装完成、`gate_check.sh` 13/13 单测全绿。
- **`CARD-09` 第一性原理闭环补齐**：落地 0-Token AST 架构守卫 `scripts/arch_lint.py`（并精简子模块 `AGENTS.md`）、`gate_check.sh --card` 自动联动 `circuit_breaker.py` 熔断止损、新增可配置「缓存净省钱额」指标（16/16 单测全绿）。
- **`CARD-10` 接入 Claude Code 真实采集与全局回调**：新增 `collectors/claude_code.py`（按 `message.id` 去重防流式重复计数）、接入 `sync claude-code / all`、`hook install claude-code` 与 `watch claude-code`，同步本机 3 个历史会话 24 条真实记录并安装 `~/.claude/settings.json` 全局 `Stop` 回调（20/20 单测全绿）。
- **`CARD-11` P0 护栏止血修复与闭环加固**：修复 `.agents/hooks.json` 相对路径静默失效 Bug；补强 `pre_tool_guard.py`（修复 `rm -rf` 正则、拦截 `--no-verify`/`ALLOW_TEST_MODIFY=1`/批量 `Edits`/覆写测试、保护护栏自身返回 `ask` 并兼容 Claude Code `Bash`/`Edit`/`Write`）；重构 `circuit_breaker.py` 与 `gate_check.sh` 错误指纹提取并在熔断时自动写入 `BOARD.md` 的 `Blocked` 列；补齐护栏端到端与边界单测。
- **`CARD-12` P1 账单准确性与工程闭环补齐**：`config.py` 支持模型单价最长前缀匹配并在 `summary` 输出未知模型回退告警；`claude_code.py` 对 `subagents/*.jsonl` 命名空间隔离防碰撞；`storage/db.py` 升级为条件 `UPSERT` 保留流式终态；`arch_lint.py` 升级 `ARCH-02` 浮点字面量拦截与 `ARCH-03` 中文 docstring 检查；`mypy --strict` 扩面覆盖 `scripts/`；新增 `.github/workflows/gate.yml` CI 门禁与看板卡片契约模板。
