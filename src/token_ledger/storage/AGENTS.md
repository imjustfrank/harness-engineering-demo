# storage 模块局部规则

- **参数化查询**：所有写入与过滤查询必须使用 `?` 占位符，严禁 f-string 拼接 SQL。
- **入库前置校验**：入库前校验所有 Token 字段非负，非法数据直接抛出 `ValueError`。
- *(已下沉为 0-Token 静态守卫 `scripts/arch_lint.py`：`ARCH-01` 禁止 `cli/` 与 `core/` 跨层直接 `import sqlite3`)*
