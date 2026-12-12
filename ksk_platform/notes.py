"""跨平台笔记后端：Markdown 为准，SQLite 做索引与检索。

为什么不用现成桌面应用
----------------------
C10 原本挂在一个**只有 Windows exe** 的笔记 MCP 上，Linux 部署直接没有入口。
换成本地后端后：笔记就是普通 ``.md`` 文件（任何编辑器/同步工具都能读），
SQLite 只承担索引与全文检索，删掉索引可以随时重建——不存在"数据被锁在库里"。

设计
----
* ``NoteBackend`` 是协议，``MarkdownNoteBackend`` 是默认实现；将来接 Obsidian /
  Joplin / 外部 MCP 时新增一个实现即可，不改调用方。
* 文件是唯一真相：``.md`` 里的 YAML frontmatter 存元数据，SQLite 可随时
  ``reindex()`` 重建。
* 检索：FTS5 优先；查询含 CJK 时 FTS5 的 ``unicode61`` 分词器会把整段中文当
  一个 token，导致子串 0 命中——此时自动降级 LIKE（与 ``_shared/skillkit/search``
  相同的策略，行为一致）。
* 破坏性操作：``archive`` 只移动到 ``.trash/``，不物理删除；``restore`` 可救回。
* 索引损坏：``reindex()`` 从文件重建；frontmatter 损坏时退回"仅正文 + 文件名"。
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.S)
CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_\-.一-鿿]+")


# ------------------------------------------------------------------ 数据模型
@dataclass
class Note:
    id: str
    title: str
    body: str = ""
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    path: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "body": self.body, "tags": list(self.tags),
                "created_at": self.created_at, "updated_at": self.updated_at,
                "path": self.path, "meta": dict(self.meta)}


@runtime_checkable
class NoteBackend(Protocol):
    def create(self, title: str, body: str = "", tags: list[str] | None = None) -> Note: ...
    def read(self, note_id: str) -> Note | None: ...
    def update(self, note_id: str, *, title: str | None = None, body: str | None = None,
               tags: list[str] | None = None) -> Note | None: ...
    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]: ...
    def list(self, tag: str | None = None, limit: int = 100) -> list[dict[str, Any]]: ...
    def archive(self, note_id: str) -> bool: ...


# ------------------------------------------------------------------ 工具函数
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def slugify(title: str, fallback: str = "note") -> str:
    base = SAFE_ID_RE.sub("-", (title or "").strip()).strip("-")[:60]
    base = re.sub(r"-{2,}", "-", base)
    return base or fallback


def parse_note_text(text: str, default_title: str = "") -> tuple[dict[str, Any], str]:
    """``---`` frontmatter → (meta, body)。损坏时按"只有正文"处理，不抛错。"""
    meta: dict[str, Any] = {}
    body = text
    m = FRONTMATTER_RE.match(text)
    if m:
        raw = m.group(1)
        body = text[m.end():]
        try:
            import yaml
            loaded = yaml.safe_load(raw)
            if isinstance(loaded, dict):
                meta = loaded
        except Exception:  # noqa: BLE001 - frontmatter 坏了不应让笔记不可读
            for line in raw.splitlines():
                if ":" not in line:
                    continue
                k, _, v = line.partition(":")
                meta[k.strip()] = v.strip().strip('"').strip("'")
    # YAML 会把 `created_at: 2026-12-12T10:00:00` 解析成 datetime；
    # 统一转成字符串，否则 json.dumps / 渲染时会炸。
    for key in ("created_at", "updated_at"):
        if meta.get(key) is not None and not isinstance(meta[key], str):
            meta[key] = str(meta[key])
    if not meta.get("title"):
        meta["title"] = default_title
    tags = meta.get("tags")
    if isinstance(tags, str):
        meta["tags"] = [t.strip() for t in re.split(r"[,\s]+", tags) if t.strip()]
    elif not isinstance(tags, list):
        meta["tags"] = []
    return meta, body


def render_note_text(meta: dict[str, Any], body: str) -> str:
    lines = ["---", f"id: {meta.get('id', '')}", f"title: {meta.get('title', '')}",
             "tags: [" + ", ".join(str(t) for t in (meta.get("tags") or [])) + "]",
             f"created_at: {meta.get('created_at', '')}", f"updated_at: {meta.get('updated_at', '')}",
             f"source: {meta.get('source', 'local')}",
             "---", ""]
    return "\n".join(lines) + body.rstrip() + "\n"


# ------------------------------------------------------------------ 后端实现
class MarkdownNoteBackend:
    """本地 Markdown 笔记后端。

    Parameters
    ----------
    root      : 笔记目录（每个笔记一个 .md）
    db_path   : SQLite 索引；``":memory:"`` 可用于测试
    auto_index: 构造时扫描目录建立索引
    """

    SCHEMA_VERSION = 1

    def __init__(self, root: str | Path, db_path: str | Path | None = None, *, auto_index: bool = True):
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self.trash = self.root / ".trash"
        self.db_path = str(db_path) if db_path else str(self.root / ".index.db")
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.recovered_from: str | None = None
        try:
            self._init_schema()
        except sqlite3.DatabaseError as exc:
            # 索引库损坏不是数据丢失：笔记本体是 .md 文件。挪走坏库后重建即可。
            if self.db_path == ":memory:":
                raise
            self._conn.close()
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            broken = Path(self.db_path + f".corrupt-{stamp}")
            try:
                shutil.move(self.db_path, broken)
            except OSError:
                Path(self.db_path).unlink(missing_ok=True)
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self.recovered_from = str(broken)
            self._init_schema()
        if auto_index:
            self.reindex()

    # ---------------------------------------------------------------- schema
    def _init_schema(self) -> None:
        c = self._conn
        c.executescript("""
        CREATE TABLE IF NOT EXISTS notes(
          id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
          tags TEXT NOT NULL DEFAULT '[]', path TEXT NOT NULL,
          created_at TEXT, updated_at TEXT, mtime REAL NOT NULL DEFAULT 0,
          meta TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS schema_meta(k TEXT PRIMARY KEY, v TEXT);
        """)
        try:
            c.executescript("""
            CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
              title, body, tags, content='notes', content_rowid='rowid', tokenize='unicode61');
            """)
            self.has_fts = True
        except sqlite3.OperationalError:
            self.has_fts = False
        c.execute("INSERT OR REPLACE INTO schema_meta(k, v) VALUES('version', ?)",
                  (str(self.SCHEMA_VERSION),))
        c.commit()

    # ---------------------------------------------------------------- 内部
    def _row_to_note(self, row: sqlite3.Row) -> Note:
        return Note(id=row["id"], title=row["title"], body=row["body"],
                    tags=json.loads(row["tags"] or "[]"), created_at=row["created_at"] or "",
                    updated_at=row["updated_at"] or "", path=row["path"],
                    meta=json.loads(row["meta"] or "{}"))

    def _file_for(self, note_id: str) -> Path:
        return self.root / f"{note_id}.md"

    def _write_file(self, note: Note) -> None:
        path = self._file_for(note.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".md.tmp")
        tmp.write_text(render_note_text({
            "id": note.id, "title": note.title, "tags": note.tags,
            "created_at": note.created_at, "updated_at": note.updated_at,
            "source": note.meta.get("source", "local"),
        }, note.body), encoding="utf-8")
        tmp.replace(path)  # 原子替换，避免半截文件

    def _upsert_row(self, note: Note) -> None:
        mtime = self._file_for(note.id).stat().st_mtime if self._file_for(note.id).exists() else time.time()
        self._conn.execute(
            "INSERT INTO notes(id,title,body,tags,path,created_at,updated_at,mtime,meta) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "title=excluded.title, body=excluded.body, tags=excluded.tags, path=excluded.path, "
            "updated_at=excluded.updated_at, mtime=excluded.mtime, meta=excluded.meta",
            (note.id, note.title, note.body, json.dumps(note.tags, ensure_ascii=False),
             note.path, note.created_at, note.updated_at, mtime,
             json.dumps(note.meta, ensure_ascii=False, default=str)))
        if self.has_fts:
            self._conn.execute("INSERT INTO notes_fts(notes_fts) VALUES('rebuild')")
        self._conn.commit()

    def _unique_id(self, title: str) -> str:
        base = slugify(title)
        candidate, n = base, 2
        while self._file_for(candidate).exists() or self._conn.execute(
                "SELECT 1 FROM notes WHERE id=?", (candidate,)).fetchone():
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    # ---------------------------------------------------------------- CRUD
    def create(self, title: str, body: str = "", tags: list[str] | None = None,
               *, note_id: str | None = None, meta: dict[str, Any] | None = None) -> Note:
        title = (title or "").strip() or "Untitled"
        nid = note_id or self._unique_id(title)
        if self._file_for(nid).exists():
            raise FileExistsError(f"笔记已存在：{nid}")
        now = _now()
        note = Note(id=nid, title=title, body=body or "", tags=[t for t in (tags or []) if t],
                    created_at=now, updated_at=now, path=str(self._file_for(nid)),
                    meta=dict(meta or {}))
        self._write_file(note)
        self._upsert_row(note)
        return note

    def read(self, note_id: str) -> Note | None:
        row = self._conn.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
        if row is None:
            return None
        # 文件比索引新 → 说明有人用外部编辑器改过，读文件为准
        path = Path(row["path"])
        if path.is_file() and path.stat().st_mtime > float(row["mtime"] or 0) + 1e-6:
            meta, body = parse_note_text(path.read_text(encoding="utf-8"), row["title"])
            note = Note(id=note_id, title=str(meta.get("title") or row["title"]), body=body,
                        tags=list(meta.get("tags") or []), created_at=row["created_at"] or "",
                        updated_at=row["updated_at"] or "", path=str(path), meta=dict(meta))
            self._upsert_row(note)
            return note
        return self._row_to_note(row)

    def update(self, note_id: str, *, title: str | None = None, body: str | None = None,
               tags: list[str] | None = None, meta: dict[str, Any] | None = None) -> Note | None:
        note = self.read(note_id)
        if note is None:
            return None
        if title is not None:
            note.title = title.strip() or note.title
        if body is not None:
            note.body = body
        if tags is not None:
            note.tags = [t for t in tags if t]
        if meta:
            note.meta.update(meta)
        note.updated_at = _now()
        self._write_file(note)
        self._upsert_row(note)
        return note

    def archive(self, note_id: str) -> bool:
        """移入 ``.trash/``（可恢复），不物理删除。"""
        note = self.read(note_id)
        if note is None:
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        src = Path(note.path)
        if src.is_file():
            dest = self.trash / f"{note.id}.{int(time.time())}.md"
            shutil.move(str(src), dest)
        self._conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
        if self.has_fts:
            self._conn.execute("INSERT INTO notes_fts(notes_fts) VALUES('rebuild')")
        self._conn.commit()
        return True

    def restore(self, archived_name: str) -> Note | None:
        src = self.trash / archived_name
        if not src.is_file():
            return None
        note_id = archived_name.split(".")[0]
        dest = self._file_for(note_id)
        n = 2
        while dest.exists():
            dest = self._file_for(f"{note_id}-{n}")
            n += 1
        shutil.move(str(src), dest)
        self.reindex()
        return self.read(dest.stem)

    def list(self, tag: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id,title,tags,updated_at,path FROM notes ORDER BY updated_at DESC LIMIT ?",
            (int(limit),)).fetchall()
        out = []
        for row in rows:
            tags = json.loads(row["tags"] or "[]")
            if tag and tag not in tags:
                continue
            out.append({"id": row["id"], "title": row["title"], "tags": tags,
                        "updated_at": row["updated_at"], "path": row["path"]})
        return out

    def tags(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self._conn.execute("SELECT tags FROM notes"):
            for t in json.loads(row["tags"] or "[]"):
                counts[t] = counts.get(t, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    # ---------------------------------------------------------------- 检索
    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """FTS5 优先；CJK 或 FTS 无命中时降级 LIKE（含正文）。"""
        q = (query or "").strip()
        if not q:
            return []
        hits: list[dict[str, Any]] = []
        if self.has_fts and not CJK_RE.search(q):
            try:
                rows = self._conn.execute(
                    "SELECT n.id, n.title, n.tags, snippet(notes_fts, 1, '[', ']', '…', 12) AS snip "
                    "FROM notes_fts JOIN notes n ON n.rowid = notes_fts.rowid "
                    "WHERE notes_fts MATCH ? ORDER BY rank LIMIT ?",
                    (q, int(limit))).fetchall()
                hits = [{"id": r["id"], "title": r["title"],
                         "tags": json.loads(r["tags"] or "[]"), "snippet": r["snip"],
                         "engine": "fts5"} for r in rows]
            except sqlite3.OperationalError:
                hits = []
        if not hits:
            like = f"%{q}%"
            rows = self._conn.execute(
                "SELECT id,title,tags,substr(body,1,160) AS snip FROM notes "
                "WHERE title LIKE ? OR body LIKE ? OR tags LIKE ? "
                "ORDER BY updated_at DESC LIMIT ?",
                (like, like, like, int(limit))).fetchall()
            hits = [{"id": r["id"], "title": r["title"], "tags": json.loads(r["tags"] or "[]"),
                     "snippet": r["snip"], "engine": "like"} for r in rows]
        return hits

    # ---------------------------------------------------------------- 索引
    def reindex(self) -> dict[str, int]:
        """扫描目录重建索引；外部编辑过的文件也会被收进来。"""
        seen = 0
        for path in sorted(self.root.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = parse_note_text(text, path.stem)
            note_id = str(meta.get("id") or path.stem)
            note = Note(id=note_id, title=str(meta.get("title") or path.stem), body=body,
                        tags=list(meta.get("tags") or []),
                        created_at=str(meta.get("created_at") or ""),
                        updated_at=str(meta.get("updated_at") or ""),
                        path=str(path), meta=dict(meta))
            self._upsert_row(note)
            seen += 1
        rows = self._conn.execute("SELECT id,path FROM notes").fetchall()
        removed = 0
        for row in rows:
            if not Path(row["path"]).is_file():
                self._conn.execute("DELETE FROM notes WHERE id=?", (row["id"],))
                removed += 1
        if self.has_fts:
            self._conn.execute("INSERT INTO notes_fts(notes_fts) VALUES('rebuild')")
        self._conn.commit()
        return {"indexed": seen, "removed": removed,
                "total": self._conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]}

    def watch_once(self) -> list[str]:
        """一次增量扫描（供轮询使用，不引入 watchdog 依赖）。返回变更的 id。"""
        before = {r["id"]: r["mtime"] for r in self._conn.execute("SELECT id,mtime FROM notes")}
        changed: list[str] = []
        for path in sorted(self.root.glob("*.md")):
            mtime = path.stat().st_mtime
            note_id = path.stem
            if note_id not in before or abs(float(before[note_id] or 0) - mtime) > 1e-6:
                changed.append(note_id)
        if changed:
            self.reindex()
        return changed

    # ---------------------------------------------------------------- 备份
    def backup(self, target: str | Path) -> Path:
        """把笔记目录打成 zip（含 frontmatter 元数据），不依赖数据库。"""
        dest = Path(target).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(self.root.glob("*.md")):
                zf.write(path, arcname=path.name)
            for archived in sorted(self.trash.glob("*.md")) if self.trash.is_dir() else []:
                zf.write(archived, arcname=f".trash/{archived.name}")
        return dest

    def import_dir(self, source: str | Path, *, copy: bool = True,
                   dry_run: bool = False) -> dict[str, Any]:
        """从外部目录导入 ``.md``。默认**只读源目录**、复制进本库，不改动源。"""
        src = Path(source).expanduser()
        if not src.is_dir():
            raise NotADirectoryError(str(src))
        planned: list[str] = []
        for path in sorted(src.rglob("*.md")):
            if self.root in path.parents:
                continue
            planned.append(str(path))
        if dry_run:
            return {"source": str(src), "would_import": len(planned), "dry_run": True}
        imported = 0
        for raw in planned:
            path = Path(raw)
            meta, body = parse_note_text(path.read_text(encoding="utf-8", errors="replace"), path.stem)
            title = str(meta.get("title") or path.stem)
            if self._file_for(slugify(title)).exists():
                continue
            self.create(title=title, body=body, tags=list(meta.get("tags") or []),
                        meta={"source": str(path)})
            imported += 1
        return {"source": str(src), "imported": imported, "scanned": len(planned)}

    # ---------------------------------------------------------------- 生命周期
    def stats(self) -> dict[str, Any]:
        total = self._conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        archived = len(list(self.trash.glob("*.md"))) if self.trash.is_dir() else 0
        return {"notes": total, "archived": archived, "root": str(self.root),
                "db": self.db_path, "fts": getattr(self, "has_fts", False),
                "tags": len(self.tags())}

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self) -> "MarkdownNoteBackend":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
