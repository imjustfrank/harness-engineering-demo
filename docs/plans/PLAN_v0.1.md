# token-ledger 项目规划（v0.1 初版 + 三阶段路线图）

> 本文件遵循“先对齐再动手”的第一性原理，在写业务代码前固化三阶段目标、初版边界与验收标准。

## 一、项目定位与边界

- **目标**：构建个人可用的 AI Token 账单与缓存分析 CLI 工具，统一统计日常使用 `claude-code`、`codex`、`gemini-cli`、`antigravity`（Google Antigravity）的消耗费用、缓存命中率与不同路由策略的成本差异。
- **工程化定位**：作为本知识库“第一性原理 AI 工程落地体系”的真实演练载体；先将本项目打磨顺手，后期再总结提炼通用脚手架模板，并可作为对照实验包交给其他人亲手体验“有工程护栏 vs 裸奔黑盒”的差距。
- **初版明确不做**：不做 Web UI / 云端同步 / 登录鉴权；初版不连外部厂商网络 API，采用本地 CLI 录入与 JSONL 批量导入；暂不提前抽象独立的 `starter-kit/`。

## 二、三阶段演进目标

| 阶段 | 核心业务目标 | 对应验证的工程化支柱 |
| :--- | :--- | :--- |
| **初版（v0.1 · 当前）** | 标准 `uv` + `pre-commit` 工程底座；三层代码结构（`cli/` → `core/` → `storage/`）；支持 `add` / `import` / `summary`；`config.toml` 配置驱动；默认美元计价并支持换算人民币；基础缓存命中率指标。 | 支柱一（Plan 对齐）+ 支柱二（看板与模块化 `AGENTS.md`）+ 支柱四（`ruff` / `mypy` / `pytest` + 防篡改测试门禁） |
| **进阶版（v0.2 · 后续）** | Anthropic / OpenAI 多厂商缓存口径归一化；`report --by-strategy` 横向对比不同路由策略的缓存命中率、净省钱额与单任务均价；多币种扩展；月度预算告警与超限拦截。 | 支柱二（`Blocked` 熔断止损实战）+ 支柱三（单 Agent 接力与两档模型省钱对比）+ 支柱四（新需求撞坏旧单测的防篡改拦截） |
| **最终版（v0.3 · 对外体验包）** | 主流 CLI 真实日志导入器；错题沉淀为 0-Token AST 架构守卫；`ablation_runner.py` 换代消融自测；配套“裸奔 vs 工程化体系”对照演练包，并反向提炼通用 `starter-kit/`。 | 支柱五（错题代码化 + 消融做减法）与端到端可复现体验闭环 |

## 三、初版（v0.1）前置验收标准（Acceptance Criteria）

1. **标准 Python 工程一键验收**：通过 `uv sync` 安装依赖，运行 `bash scripts/gate_check.sh` 完成 `ruff check`、`ruff format --check`、`mypy`、`guard_tests.py` 与 `pytest`，全部通过（退出码 0）。
2. **精确计价与币种换算**：内部统一采用整数纳美元（`1 USD = 1,000,000,000 nano-USD`）计算，杜绝浮点漂移；默认展示美元，按 `config.toml` 支持同步换算人民币（CNY）或 `--currency usd|cny|both` 切换。
3. **配置化基础缓存命中率**：统一按非重叠字段 `cache_read / (input + cache_read + cache_write)` 计算；总输入为 `0` 时安全返回 `0.0%`；可通过 `config.toml` 的 `enable_cache_hit_rate` 开关控制是否展示。
4. **非法数据与防篡改拦截**：任一 Token 字段为负数时拒绝入库并抛出 `ValueError`；`guard_tests.py` 可拦截对既有测试断言的删改或 `skip` 注入；`circuit_breaker.py` 在同一报错连续 3 次时触发熔断。
