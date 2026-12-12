"""能力入口：把本地后端暴露成调度层可执行的 ``python:`` 能力。

约定（见 ``ksk_platform/executor.py``）
-------------------------------------
``entrypoint: python:ksk_platform.capabilities:<func>``，函数签名 ``(input_data, ctx)``
或 ``(input_data)``，返回 dict。``ctx`` 是 ``ExecutionContext``（可空）。

这里不放业务逻辑，只做 **参数校验 + 委托**：真正的实现在
``skillkit.feeds`` / ``notes`` / ``office`` / ``lark``，便于单独测试与复用。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


class CapabilityInputError(ValueError):
    """输入不满足能力契约。"""


def _require(data: dict, key: str) -> Any:
    value = data.get(key)
    if value in (None, ""):
        raise CapabilityInputError(f"缺少必填参数 {key}")
    return value


def _workspace(ctx: Any, name: str) -> Path:
    if ctx is not None and hasattr(ctx, "output_dir"):
        return Path(ctx.output_dir(name))
    return ROOT / ".ksk" / "workspaces" / name


# ------------------------------------------------------------------ C07 / C08
def collect_feeds(input_data: dict | None = None, ctx: Any = None) -> dict:
    """公开订阅采集（RSS/Atom/RDF）。无凭据、可离线断言、失败隔离。"""
    import os
    from _shared.skillkit.feeds import collect, fetch_feed, load_feed_config
    from _shared.skillkit.inteldb import IntelDB
    from _shared.skillkit.http import HttpClient
    from _shared.skillkit.policy import CrawlPolicy

    proxy = (os.environ.get("SKILLKIT_PROXY") or os.environ.get("HTTPS_PROXY")
             or os.environ.get("https_proxy") or "").strip() or None
    client = HttpClient(CrawlPolicy(timeout_seconds=25, max_retries=2,
                                    backoff_base_seconds=1.5, min_interval_seconds=0.5),
                        proxy=proxy)

    data = dict(input_data or {})
    action = str(data.get("action") or "collect").lower()
    db_path = str(data.get("db") or (ROOT / "04_techradar" / "data" / "techradar.db"))

    if action == "probe":
        url = str(_require(data, "url"))
        parsed = fetch_feed(url, client=client)
        return {"action": "probe", "url": url, "kind": parsed.get("kind"),
                "title": parsed.get("title"), "items": len(parsed.get("items") or []),
                "not_modified": parsed.get("not_modified", False)}

    feeds = None
    if data.get("feeds"):
        rows = data["feeds"]
        if not isinstance(rows, list):
            raise CapabilityInputError("feeds 必须是数组")
        feeds = [{"id": str(r.get("id") or r.get("url")), "name": str(r.get("name") or r.get("url")),
                  "url": str(_require(r, "url")), "kind": str(r.get("kind") or ""),
                  "category": str(r.get("category") or ""), "enabled": str(r.get("enabled", "true"))}
                 for r in rows if isinstance(r, dict)]
    elif data.get("config"):
        feeds = load_feed_config(str(data["config"]))

    limit = int(data.get("limit") or 30)
    with IntelDB(db_path) as db:
        with db.tx() as conn:
            results = collect(db, conn, feeds, client=client, limit_per_feed=limit)
        stats = db.stats()
    failed = [r for r in results if r.get("error")]
    return {"action": "collect", "feeds": len(results),
            "inserted": sum(r.get("inserted", 0) for r in results),
            "deduped": sum(r.get("deduped", 0) for r in results),
            "failed": len(failed), "results": results, "db_stats": stats,
            "channel": "public-rss",
            "boundary": "公开订阅通道；与 Folo/Reddit 私有订阅无关，不声称读取用户账号数据"}


# ------------------------------------------------------------------ C10
def manage_notes(input_data: dict | None = None, ctx: Any = None) -> dict:
    """本地 Markdown 笔记：create/read/update/archive/search/list/backup/import。"""
    from ksk_platform.notes import MarkdownNoteBackend

    data = dict(input_data or {})
    action = str(data.get("action") or "list").lower()
    root = Path(str(data.get("root") or (ROOT / ".ksk" / "notes")))
    with MarkdownNoteBackend(root) as nb:
        if action == "create":
            note = nb.create(str(_require(data, "title")), str(data.get("body") or ""),
                             list(data.get("tags") or []))
            return {"action": "create", "note": note.to_dict()}
        if action == "read":
            note = nb.read(str(_require(data, "id")))
            if note is None:
                raise CapabilityInputError(f"笔记不存在：{data.get('id')}")
            return {"action": "read", "note": note.to_dict()}
        if action == "update":
            note = nb.update(str(_require(data, "id")), title=data.get("title"),
                             body=data.get("body"), tags=data.get("tags"))
            if note is None:
                raise CapabilityInputError(f"笔记不存在：{data.get('id')}")
            return {"action": "update", "note": note.to_dict()}
        if action == "archive":
            return {"action": "archive", "archived": nb.archive(str(_require(data, "id")))}
        if action == "search":
            return {"action": "search", "query": str(_require(data, "query")),
                    "hits": nb.search(str(data["query"]), int(data.get("limit") or 20))}
        if action == "backup":
            target = Path(str(data.get("target") or (_workspace(ctx, "notes") / "notes-backup.zip")))
            return {"action": "backup", "file": str(nb.backup(target))}
        if action == "import":
            return {"action": "import", **nb.import_dir(str(_require(data, "source")),
                                                       dry_run=bool(data.get("dry_run")))}
        if action == "reindex":
            return {"action": "reindex", **nb.reindex()}
        if action == "list":
            return {"action": "list", "notes": nb.list(data.get("tag"), int(data.get("limit") or 100)),
                    "stats": nb.stats(), "tags": nb.tags()}
        raise CapabilityInputError(f"未知 action：{action}")


# ------------------------------------------------------------------ C11
def lark_task(input_data: dict | None = None, ctx: Any = None) -> dict:
    """飞书：状态检查 / 发消息 / 建文档。无凭据时明确报错，不伪造。"""
    from ksk_platform.lark import LarkAdapter, LarkError

    data = dict(input_data or {})
    action = str(data.get("action") or "status").lower()
    adapter = LarkAdapter(transport=data.get("transport"))
    if action == "status":
        return {"action": "status", **adapter.auth_status()}
    try:
        if action == "send_text":
            return {"action": "send_text", **adapter.send_text(
                str(_require(data, "receive_id")), str(_require(data, "text")),
                receive_id_type=str(data.get("receive_id_type") or "chat_id"))}
        if action == "create_document":
            return {"action": "create_document", **adapter.create_document(
                str(_require(data, "title")), folder_token=data.get("folder_token"))}
    except LarkError as exc:
        return {"action": action, "ok": False, "error": type(exc).__name__,
                "detail": str(exc), "status": exc.status, "code": exc.code}
    raise CapabilityInputError(f"未知 action：{action}")


# ------------------------------------------------------------------ C12
def office_task(input_data: dict | None = None, ctx: Any = None) -> dict:
    """本地文档处理：read / create / update / check / batch / available。"""
    from ksk_platform import office

    data = dict(input_data or {})
    action = str(data.get("action") or "available").lower()
    if action == "available":
        return {"action": "available", "backends": office.available()}
    if action == "check":
        return {"action": "check", **office.integrity_check(str(_require(data, "path")))}
    if action == "read":
        return {"action": "read", "document": office.read_any(str(_require(data, "path")))}
    if action == "batch":
        paths = data.get("paths")
        if not isinstance(paths, list) or not paths:
            raise CapabilityInputError("paths 必须是非空数组")
        return {"action": "batch", **office.batch(paths, operation=str(data.get("operation") or "read"),
                                                  out_dir=data.get("out_dir"))}
    path = str(_require(data, "path"))
    overwrite = bool(data.get("overwrite"))
    kind = office.detect_kind(path)
    if kind == "docx":
        return {"action": "create", **office.write_docx(path, data.get("content") or [],
                                                        title=data.get("title"), overwrite=overwrite)}
    if kind == "xlsx":
        payload = data.get("data")
        if payload is None:
            raise CapabilityInputError("xlsx 需要 data（二维数组或 {sheet: 二维数组}）")
        if data.get("updates"):
            return {"action": "update", **office.update_xlsx(path, data["updates"])}
        return {"action": "create", **office.write_xlsx(path, payload, overwrite=overwrite)}
    if kind == "pptx":
        slides = data.get("slides")
        if not isinstance(slides, list):
            raise CapabilityInputError("pptx 需要 slides 数组")
        return {"action": "create", **office.write_pptx(path, slides, title=data.get("title"),
                                                        overwrite=overwrite)}
    raise CapabilityInputError(f"{kind} 只支持读取与体检，不支持生成")


# ------------------------------------------------------------------ C01
def browser_task(input_data: dict | None = None, ctx: Any = None) -> dict:
    """Playwright 浏览器：可用性自检 + 渲染抓取 + 截图。"""
    data = dict(input_data or {})
    action = str(data.get("action") or "status").lower()

    def _available() -> bool:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                return Path(p.chromium.executable_path).is_file()
        except Exception:  # noqa: BLE001
            return False

    if action == "status":
        ok = _available()
        return {"action": "status", "available": ok,
                "unblock": None if ok else {
                    "kind": "dependency",
                    "needs": ["playwright", "chromium"],
                    "steps": [".venv/bin/pip install playwright",
                              ".venv/bin/playwright install chromium"]}}
    if not _available():
        return {"action": action, "ok": False, "error": "BrowserUnavailable",
                "detail": "Playwright Chromium 未安装；先跑 action=status 看 unblock"}

    url = str(_require(data, "url"))
    screenshot = data.get("screenshot")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=bool(data.get("headless", True)))
        try:
            page = browser.new_page(viewport={"width": int(data.get("width") or 1280),
                                              "height": int(data.get("height") or 800)})
            page.goto(url, wait_until=str(data.get("wait_until") or "load"),
                      timeout=int(data.get("timeout_ms") or 30_000))
            result: dict[str, Any] = {"action": "render", "url": page.url, "title": page.title(),
                                      "text": (page.inner_text("body") or "")[:int(data.get("max_chars") or 4000)]}
            selector = data.get("selector")
            if selector:
                result["selector_count"] = page.locator(str(selector)).count()
            if screenshot:
                target = Path(str(screenshot))
                if not target.is_absolute():
                    target = _workspace(ctx, "browser") / target.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(page.screenshot())
                result["screenshot"] = str(target)
            return result
        finally:
            browser.close()
