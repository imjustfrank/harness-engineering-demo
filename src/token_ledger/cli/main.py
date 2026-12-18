"""Typer CLI entrypoint for token-ledger."""

from __future__ import annotations

import json
import shlex
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from token_ledger.collectors.antigravity import (
    DEFAULT_ANTIGRAVITY_DIR,
    DEFAULT_GLOBAL_HOOKS_PATH,
    discover_transcripts,
    handle_stop_hook_payload,
    install_stop_hook,
    load_workspace_map,
    parse_transcript,
    sync_antigravity,
    uninstall_stop_hook,
)
from token_ledger.collectors.claude_code import (
    DEFAULT_CLAUDE_DIR,
    DEFAULT_CLAUDE_SETTINGS_PATH,
    discover_claude_transcripts,
    handle_claude_stop_hook_payload,
    install_claude_stop_hook,
    parse_claude_transcript,
    sync_claude_code,
    uninstall_claude_stop_hook,
)
from token_ledger.config import LedgerConfig, load_config
from token_ledger.core.models import UsageRecord
from token_ledger.core.pricing import (
    calculate_cache_hit_rate,
    calculate_cost_nano_usd,
    convert_usd_to_cny_nano,
    format_money,
    summarize_records,
)
from token_ledger.storage.db import DEFAULT_GLOBAL_DB_PATH, LedgerDB

app = typer.Typer(help="个人 AI Token 账单与缓存命中率记账 CLI")
hook_app = typer.Typer(help="生命周期回调（Hook）采集与安装管理")
app.add_typer(hook_app, name="hook")

console = Console(width=160)
DEFAULT_DB_PATH = DEFAULT_GLOBAL_DB_PATH


def _resolve_currency_mode(currency_opt: str | None, config: LedgerConfig) -> str:
    if currency_opt is not None:
        mode = currency_opt.upper()
        if mode not in {"USD", "CNY", "BOTH"}:
            raise typer.BadParameter("currency 仅支持 usd / cny / both")
        return mode
    if config.default_currency == "USD" and config.show_cny:
        return "BOTH"
    return config.default_currency


@app.command("add")
def add_record(
    tool: Annotated[
        str,
        typer.Option(help="工具来源，如 antigravity / claude-code / codex / gemini-cli"),
    ] = "antigravity",
    project: Annotated[str, typer.Option(help="项目名称")] = "default",
    model: Annotated[str, typer.Option(help="模型名称")] = "default",
    session: Annotated[str, typer.Option("--session", help="会话 ID")] = "default-session",
    strategy: Annotated[
        str,
        typer.Option("--strategy", help="路由策略标签，如 single-sticky / card-tiered"),
    ] = "single-sticky",
    input_tokens: Annotated[int, typer.Option("--input", help="普通输入 Token 数")] = 0,
    cache_read: Annotated[int, typer.Option("--cache-read", help="缓存命中读取 Token 数")] = 0,
    cache_write: Annotated[int, typer.Option("--cache-write", help="缓存写入 Token 数")] = 0,
    output_tokens: Annotated[int, typer.Option("--output", help="输出 Token 数")] = 0,
    timestamp: Annotated[str | None, typer.Option(help="ISO-8601 时间戳（默认当前 UTC）")] = None,
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
    config: Annotated[Path | None, typer.Option(help="config.toml 路径")] = None,
) -> None:
    """手动记录一条 AI Token 消耗。"""
    cfg = load_config(config)
    ts = timestamp or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        record = UsageRecord(
            timestamp=ts,
            tool=tool,
            project=project,
            session_id=session,
            model=model,
            routing_strategy=strategy,
            input_tokens=input_tokens,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            output_tokens=output_tokens,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    row_id = LedgerDB(db).insert_record(record)
    cost_usd = calculate_cost_nano_usd(record, cfg)
    cost_cny = convert_usd_to_cny_nano(cost_usd, cfg.usd_to_cny_milli)
    hit_rate = calculate_cache_hit_rate(
        record.input_tokens, record.cache_read_tokens, record.cache_write_tokens
    )
    msg = (
        f"已写入记录 #{row_id} | {tool} / {model} ({strategy}) | "
        f"费用: {format_money(cost_usd, '$')} ({format_money(cost_cny, '¥')})"
    )
    if cfg.enable_cache_hit_rate:
        msg += f" | 缓存命中率: {hit_rate:.1%}"
    console.print(msg)


@app.command("import")
def import_jsonl(
    jsonl_file: Annotated[Path, typer.Argument(exists=True, readable=True, help="JSONL 日志路径")],
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
) -> None:
    """从本地 JSONL 文件批量导入消耗记录。"""
    records: list[UsageRecord] = []
    lines = jsonl_file.read_text(encoding="utf-8").splitlines()
    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        item = json.loads(stripped)
        try:
            records.append(
                UsageRecord(
                    timestamp=str(
                        item.get("timestamp") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                    ),
                    tool=str(item.get("tool", "antigravity")),
                    project=str(item.get("project", "default")),
                    session_id=str(item.get("session_id", "import-session")),
                    model=str(item.get("model", "default")),
                    routing_strategy=str(item.get("routing_strategy", "single-sticky")),
                    input_tokens=int(item.get("input_tokens", 0)),
                    cache_read_tokens=int(item.get("cache_read_tokens", 0)),
                    cache_write_tokens=int(item.get("cache_write_tokens", 0)),
                    output_tokens=int(item.get("output_tokens", 0)),
                    step_index=int(item.get("step_index", -1)),
                )
            )
        except (ValueError, TypeError) as exc:
            raise typer.BadParameter(f"第 {line_no} 行数据非法: {exc}") from exc

    count = LedgerDB(db).insert_many(records)
    console.print(f"成功导入 {count} 条记录 -> {db}")


@app.command("sync")
def sync_source(
    source: Annotated[
        str,
        typer.Argument(help="采集来源：antigravity / claude-code / all"),
    ] = "all",
    source_dir: Annotated[
        Path | None,
        typer.Option("--source-dir", help="自定义本地数据目录（单源同步时生效）"),
    ] = None,
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
) -> None:
    """一次性增量同步本地真实历史日志（幂等去重）。"""
    src = source.lower()
    if src not in {"antigravity", "claude-code", "all"}:
        raise typer.BadParameter("source 仅支持 antigravity / claude-code / all")

    ledger_db = LedgerDB(db)
    if src in {"antigravity", "all"}:
        ag_dir = source_dir if (src == "antigravity" and source_dir) else DEFAULT_ANTIGRAVITY_DIR
        scanned, inserted = sync_antigravity(ledger_db, antigravity_dir=ag_dir)
        console.print(
            f"同步完成 [antigravity]: 扫描 {scanned} 个会话日志，新增入库 {inserted} 条记录 -> {db}"
        )
    if src in {"claude-code", "all"}:
        cc_dir = source_dir if (src == "claude-code" and source_dir) else DEFAULT_CLAUDE_DIR
        scanned, inserted = sync_claude_code(ledger_db, claude_dir=cc_dir)
        console.print(
            f"同步完成 [claude-code]: 扫描 {scanned} 个会话日志，新增入库 {inserted} 条记录 -> {db}"
        )


@app.command("watch")
def watch_source(
    source: Annotated[
        str,
        typer.Argument(help="监听来源：antigravity / claude-code"),
    ] = "antigravity",
    interval: Annotated[float, typer.Option(help="轮询间隔（秒）")] = 30.0,
    max_cycles: Annotated[int, typer.Option(help="最大轮询次数（0 表示持续运行）")] = 0,
    source_dir: Annotated[
        Path | None,
        typer.Option("--source-dir", help="本地数据目录"),
    ] = None,
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
) -> None:
    """静默按文件修改时间增量监听本地日志（备选轮询模式）。"""
    src = source.lower()
    if src not in {"antigravity", "claude-code"}:
        raise typer.BadParameter("watch 仅支持 antigravity / claude-code")

    ledger_db = LedgerDB(db)
    seen_mtime: dict[Path, float] = {}
    cycle = 0
    try:
        while max_cycles == 0 or cycle < max_cycles:
            cycle += 1
            new_rows = 0
            if src == "antigravity":
                ag_dir = source_dir or DEFAULT_ANTIGRAVITY_DIR
                workspace_map = load_workspace_map(ag_dir)
                for conv_id, path in discover_transcripts(ag_dir):
                    mtime = path.stat().st_mtime
                    if seen_mtime.get(path) == mtime:
                        continue
                    seen_mtime[path] = mtime
                    project = workspace_map.get(conv_id, "default")
                    records = parse_transcript(path, session_id=conv_id, project=project)
                    new_rows += ledger_db.insert_many(records)
            else:
                cc_dir = source_dir or DEFAULT_CLAUDE_DIR
                for path in discover_claude_transcripts(cc_dir):
                    mtime = path.stat().st_mtime
                    if seen_mtime.get(path) == mtime:
                        continue
                    seen_mtime[path] = mtime
                    records = parse_claude_transcript(path)
                    new_rows += ledger_db.insert_many(records)
            if new_rows > 0:
                console.print(f"[watch:{src}] 增量同步 {new_rows} 条记录 -> {db}")
            if max_cycles > 0 and cycle >= max_cycles:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        console.print("[watch] 已停止静默监听。")


@hook_app.command("antigravity")
def hook_antigravity(
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
) -> None:
    """Antigravity Stop 回调入口：从 stdin 读取事件 JSON，静默增量入库并输出 {}。"""
    try:
        raw = sys.stdin.read().strip()
        if raw:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                handle_stop_hook_payload(payload, LedgerDB(db))
    except Exception:
        # Fail-open: never block or break the user's Antigravity conversation
        pass
    sys.stdout.write("{}\n")
    sys.stdout.flush()


@hook_app.command("claude-code")
def hook_claude_code(
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
) -> None:
    """Claude Code Stop 回调入口：从 stdin 读取事件 JSON，静默增量入库。"""
    try:
        raw = sys.stdin.read().strip()
        if raw:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                handle_claude_stop_hook_payload(payload, LedgerDB(db))
    except Exception:
        # Fail-open: never block Claude Code
        pass


def _build_hook_command(source: str, db: Path) -> str:
    exe = Path(sys.executable).parent / "token-ledger"
    if exe.exists():
        return f"{shlex.quote(str(exe))} hook {source} --db {shlex.quote(str(db))}"
    return (
        f"{shlex.quote(sys.executable)} -m token_ledger.cli.main "
        f"hook {source} --db {shlex.quote(str(db))}"
    )


@hook_app.command("install")
def hook_install(
    source: Annotated[
        str,
        typer.Argument(help="安装来源：antigravity / claude-code"),
    ] = "antigravity",
    hooks_file: Annotated[
        Path | None,
        typer.Option("--hooks-file", help="自定义配置路径（默认各工具全局配置）"),
    ] = None,
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
) -> None:
    """将静默 Stop 回调安全安装到全局配置（自动备份原文件）。"""
    src = source.lower()
    if src not in {"antigravity", "claude-code"}:
        raise typer.BadParameter("install 仅支持 antigravity / claude-code")

    cmd = _build_hook_command(src, db)
    if src == "antigravity":
        target = install_stop_hook(hooks_file or DEFAULT_GLOBAL_HOOKS_PATH, cmd)
    else:
        target = install_claude_stop_hook(hooks_file or DEFAULT_CLAUDE_SETTINGS_PATH, command=cmd)
    console.print(f"已安装 {src} 全局 Stop 回调 -> {target}")
    console.print(f"回调命令: {cmd}")


@hook_app.command("uninstall")
def hook_uninstall(
    source: Annotated[
        str,
        typer.Argument(help="卸载来源：antigravity / claude-code"),
    ] = "antigravity",
    hooks_file: Annotated[
        Path | None,
        typer.Option("--hooks-file", help="自定义配置路径"),
    ] = None,
) -> None:
    """从全局配置安全卸载 token-ledger 回调。"""
    src = source.lower()
    if src not in {"antigravity", "claude-code"}:
        raise typer.BadParameter("uninstall 仅支持 antigravity / claude-code")

    if src == "antigravity":
        target = hooks_file or DEFAULT_GLOBAL_HOOKS_PATH
        removed = uninstall_stop_hook(target)
    else:
        target = hooks_file or DEFAULT_CLAUDE_SETTINGS_PATH
        removed = uninstall_claude_stop_hook(target)

    if removed:
        console.print(f"已从 {target} 卸载 {src} token-ledger Stop 回调。")
    else:
        console.print(f"未在 {target} 中找到 {src} token-ledger 回调配置。")


@app.command("summary")
def show_summary(
    group_by: Annotated[
        str,
        typer.Option("--group-by", help="分组维度：model / tool / project / strategy"),
    ] = "model",
    tool: Annotated[str | None, typer.Option(help="按工具过滤")] = None,
    project: Annotated[str | None, typer.Option(help="按项目过滤")] = None,
    strategy: Annotated[str | None, typer.Option(help="按路由策略过滤")] = None,
    currency: Annotated[str | None, typer.Option(help="显示币种：usd / cny / both")] = None,
    db: Annotated[Path, typer.Option(help="SQLite 数据库文件路径")] = DEFAULT_DB_PATH,
    config: Annotated[Path | None, typer.Option(help="config.toml 路径")] = None,
) -> None:
    """按维度汇总 Token 消耗、费用（USD/CNY）与基础缓存命中率。"""
    cfg = load_config(config)
    currency_mode = _resolve_currency_mode(currency, cfg)
    records = LedgerDB(db).list_records(tool=tool, project=project, strategy=strategy)
    if not records:
        console.print(
            "暂无匹配记录。可一键同步本机 Antigravity 与 Claude Code 真实历史消耗：\n"
            "  uv run token-ledger sync all\n"
            "并安装全局静默回调：\n"
            "  uv run token-ledger hook install antigravity\n"
            "  uv run token-ledger hook install claude-code"
        )
        return

    try:
        rows = summarize_records(records, cfg, group_by=group_by)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    table = Table(title=f"Token 账单汇总 (按 {group_by})")
    table.add_column(group_by, style="bold cyan", no_wrap=True)
    table.add_column("次数", justify="right", no_wrap=True)
    table.add_column("Input", justify="right", no_wrap=True)
    table.add_column("CacheRead", justify="right", no_wrap=True)
    table.add_column("CacheWrite", justify="right", no_wrap=True)
    table.add_column("Output", justify="right", no_wrap=True)
    if cfg.enable_cache_hit_rate:
        table.add_column("缓存命中率", justify="right", style="green", no_wrap=True)
    if currency_mode in {"USD", "BOTH"}:
        table.add_column("费用(USD)", justify="right", style="yellow", no_wrap=True)
    if currency_mode in {"CNY", "BOTH"}:
        table.add_column("费用(CNY)", justify="right", style="magenta", no_wrap=True)
    if cfg.enable_cache_savings:
        if currency_mode in {"USD", "BOTH"}:
            table.add_column("缓存净省(USD)", justify="right", style="green", no_wrap=True)
        if currency_mode in {"CNY", "BOTH"}:
            table.add_column("缓存净省(CNY)", justify="right", style="green", no_wrap=True)

    total_usd = 0
    total_cny = 0
    total_save_usd = 0
    total_save_cny = 0
    total_in = 0
    total_cr = 0
    total_cw = 0
    total_out = 0
    total_req = 0

    for row in rows:
        total_usd += row.cost_nano_usd
        total_cny += row.cost_nano_cny
        total_save_usd += row.cache_savings_nano_usd
        total_save_cny += row.cache_savings_nano_cny
        total_in += row.input_tokens
        total_cr += row.cache_read_tokens
        total_cw += row.cache_write_tokens
        total_out += row.output_tokens
        total_req += row.request_count

        cells: list[str] = [
            row.group_key,
            str(row.request_count),
            f"{row.input_tokens:,}",
            f"{row.cache_read_tokens:,}",
            f"{row.cache_write_tokens:,}",
            f"{row.output_tokens:,}",
        ]
        if cfg.enable_cache_hit_rate:
            rate_str = f"{row.cache_hit_rate:.1%}" if row.cache_hit_rate is not None else "-"
            cells.append(rate_str)
        if currency_mode in {"USD", "BOTH"}:
            cells.append(format_money(row.cost_nano_usd, "$"))
        if currency_mode in {"CNY", "BOTH"}:
            cells.append(format_money(row.cost_nano_cny, "¥"))
        if cfg.enable_cache_savings:
            if currency_mode in {"USD", "BOTH"}:
                cells.append(format_money(row.cache_savings_nano_usd, "$"))
            if currency_mode in {"CNY", "BOTH"}:
                cells.append(format_money(row.cache_savings_nano_cny, "¥"))
        table.add_row(*cells)

    total_cells: list[str] = [
        "TOTAL",
        str(total_req),
        f"{total_in:,}",
        f"{total_cr:,}",
        f"{total_cw:,}",
        f"{total_out:,}",
    ]
    if cfg.enable_cache_hit_rate:
        overall_rate = calculate_cache_hit_rate(total_in, total_cr, total_cw)
        total_cells.append(f"{overall_rate:.1%}")
    if currency_mode in {"USD", "BOTH"}:
        total_cells.append(format_money(total_usd, "$"))
    if currency_mode in {"CNY", "BOTH"}:
        total_cells.append(format_money(total_cny, "¥"))
    if cfg.enable_cache_savings:
        if currency_mode in {"USD", "BOTH"}:
            total_cells.append(format_money(total_save_usd, "$"))
        if currency_mode in {"CNY", "BOTH"}:
            total_cells.append(format_money(total_save_cny, "¥"))
    table.add_section()
    table.add_row(*total_cells, style="bold")

    console.print(table)

    unmatched_models = sorted({r.model for r in records if not cfg.resolve_price(r.model)[1]})
    if unmatched_models:
        console.print(
            f"[yellow]⚠ 以下模型未在 config.toml 匹配到单价，已按 default 估算："
            f"{', '.join(unmatched_models)}[/yellow]"
        )
