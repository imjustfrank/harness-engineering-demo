# token-ledger 进阶版规划（v0.2：Google Antigravity 真实采集与静默回调）

> 本文件遵循“先对齐再动手”的第一性原理，在写代码前固化 v0.2 的真实数据源、回调机制、幂等去重设计与验收标准。

## 一、核心目标与边界

- **真实数据优先**：告别假示例数据，直接只读解析本机 Google Antigravity 生成的真实 `transcript.jsonl` 与 `conversation_summaries.db`。
- **静默回调为主 + 历史同步补齐**：
  - 主通道：通过 Antigravity 原生全局 `~/.gemini/config/hooks.json` 的 **`Stop` 回调**，在每轮对话结束时静默增量落盘（<50ms，失败自动 fail-open，绝不阻塞对话）；
  - 补齐通道：提供 `token-ledger sync antigravity` 一键全量同步历史对话，以及可选的 `watch` 轻量 mtime 轮询兜底。
- **全局默认账本**：默认数据库路径升级为 `~/.token-ledger/ledger.db`（仍支持 `--db` 参数覆盖），跨项目统一记账。
- **自动识别路由状态**：按同一会话连续步骤的 `model` 变化自动标记 `session-start` / `same-model-sticky` / `model-switched`，直接量化“切模型瞬间缓存命中率暴跌”的真实成本。

## 二、验收标准（Acceptance Criteria）

1. **严格幂等去重**：`usage_logs` 增加 `step_index` 与 `UNIQUE(tool, session_id, step_index)`；反复执行 `sync` 或多次触发 `Stop` 回调，同一会话的同一步骤绝不重复入库。
2. **真实日志准确解析**：正确提取 `PLANNER_RESPONSE`（`status == "DONE"`）的 `model`、`input_tokens`、`cache_read_tokens`、`output_tokens`，并自动关联工作区项目名与路由切换标签。
3. **回调安全可靠**：`token-ledger hook antigravity` 从 `stdin` 读取 `transcriptPath` / `conversationId` / `workspacePaths`，增量写库后向 `stdout` 输出 `{}` 并返回退出码 `0`；`hook install / uninstall` 安全读写 `~/.gemini/config/hooks.json`（保留既有配置）。
4. **全量门禁通过**：在本机真实历史数据上成功跑通 `sync` 与 `summary --group-by strategy`，且 `bash scripts/gate_check.sh`（`ruff` + `mypy --strict` + `guard_tests.py` + `pytest`）100% 通过。
