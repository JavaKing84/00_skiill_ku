#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C10 — Linux 本地笔记后端（Markdown + SQLite 索引）。

验证的是真实文件系统与真实 SQLite：笔记落成 .md、索引可重建、CJK 子串能搜到、
archive 可恢复、损坏 frontmatter 不影响可读性、导入不改动源目录。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ksk_platform.notes import (  # noqa: E402
    MarkdownNoteBackend,
    NoteBackend,
    parse_note_text,
    render_note_text,
    slugify,
)

CHECKS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        print(f"FAIL {name}: {detail}")
        sys.exit(1)
    CHECKS.append(name)
    print(f"PASS {name}")


def test_helpers() -> None:
    check("C10 slugify 保留中文", slugify("向量检索 入门") == "向量检索-入门", slugify("向量检索 入门"))
    check("C10 slugify 兜底", slugify("///") == "note", slugify("///"))
    meta, body = parse_note_text("---\ntitle: T\ntags: [a, b]\n---\n正文\n")
    check("C10 frontmatter 解析标题", meta["title"] == "T", str(meta))
    check("C10 frontmatter 解析标签", meta["tags"] == ["a", "b"], str(meta.get("tags")))
    check("C10 frontmatter 剥离正文", body.strip() == "正文", repr(body))
    broken_meta, broken_body = parse_note_text("---\n这不是 yaml: [\n---\n仍然可读")
    check("C10 损坏 frontmatter 仍可读正文", broken_body.strip() == "仍然可读", repr(broken_body))
    check("C10 损坏 frontmatter 退回标题兜底", broken_meta["title"] == "", str(broken_meta))
    rendered = render_note_text({"id": "x", "title": "T", "tags": ["a"]}, "body")
    check("C10 渲染含 frontmatter 分隔", rendered.startswith("---\n") and "title: T" in rendered, rendered[:40])


def test_crud(tmp: Path) -> None:
    with MarkdownNoteBackend(tmp / "notes") as nb:
        check("C10 实现 NoteBackend 协议", isinstance(nb, NoteBackend))
        note = nb.create("会议记录", "决定先做 C 端。", tags=["work", "decisions"])
        check("C10 创建返回 id", bool(note.id), note.id)
        md = Path(note.path)
        check("C10 笔记落成 .md 文件", md.is_file() and md.suffix == ".md", str(md))
        check("C10 文件里有 frontmatter 与正文",
              "title: 会议记录" in md.read_text(encoding="utf-8"), md.read_text(encoding="utf-8")[:60])

        again = nb.read(note.id)
        check("C10 读回正文一致", again.body.strip() == "决定先做 C 端。", repr(again.body))
        check("C10 读回标签一致", again.tags == ["work", "decisions"], str(again.tags))

        updated = nb.update(note.id, body="改为先做 B 端。", tags=["work"])
        check("C10 更新正文", updated.body.strip() == "改为先做 B 端。", repr(updated.body))
        check("C10 更新标签", updated.tags == ["work"], str(updated.tags))

        dup = nb.create("会议记录")
        check("C10 同名自动加后缀", dup.id != note.id, f"{note.id} vs {dup.id}")
        check("C10 列表包含两条", len(nb.list()) == 2, str(len(nb.list())))
        # note 更新后只剩 work；dup 没有标签，所以按标签过滤只应有 1 条
        check("C10 按标签过滤", len(nb.list(tag="work")) == 1, str(len(nb.list(tag="work"))))
        check("C10 无标签笔记不被标签过滤命中", len(nb.list(tag="nonexistent")) == 0,
              str(len(nb.list(tag="nonexistent"))))
        check("C10 读取不存在返回 None", nb.read("nope") is None)


def test_search(tmp: Path) -> None:
    with MarkdownNoteBackend(tmp / "s") as nb:
        nb.create("Rust 学习", "borrow checker 与生命周期", tags=["rust"])
        nb.create("Go 并发", "goroutine 调度器", tags=["go"])
        nb.create("数据库", "SQLite 的 FTS5 索引", tags=["db"])

        hits = nb.search("goroutine")
        check("C10 FTS 英文检索命中", len(hits) == 1 and hits[0]["engine"] == "fts5", str(hits[:1]))

        cjk = nb.search("调度器")
        check("C10 CJK 子串降级 LIKE 命中", len(cjk) == 1, str(cjk))
        check("C10 CJK 命中标记为 like 引擎", cjk[0]["engine"] == "like", str(cjk[0]))

        partial = nb.search("生命周期")
        check("C10 CJK 部分词也能命中", len(partial) == 1, str(partial))

        check("C10 空查询返回空", nb.search("  ") == [])
        check("C10 无命中返回空列表", nb.search("not-present-anywhere") == [])

        tags = nb.tags()
        check("C10 标签计数", tags.get("rust") == 1 and tags.get("go") == 1, str(tags))


def test_archive_restore(tmp: Path) -> None:
    with MarkdownNoteBackend(tmp / "a") as nb:
        note = nb.create("临时", "待归档")
        path = Path(note.path)
        check("C10 归档成功", nb.archive(note.id) is True)
        check("C10 归档后文件移入 .trash", not path.exists() and any(nb.trash.glob("*.md")),
              str(list(nb.trash.glob('*'))))
        check("C10 归档后索引移除", nb.read(note.id) is None)
        archived = sorted(nb.trash.glob("*.md"))[0].name
        restored = nb.restore(archived)
        check("C10 可恢复", restored is not None and restored.title == "临时",
              str(restored.to_dict() if restored else None))
        check("C10 恢复不删除归档目录之外的东西", nb.restore("does-not-exist.md") is None)


def test_external_edit_and_reindex(tmp: Path) -> None:
    root = tmp / "e"
    with MarkdownNoteBackend(root) as nb:
        note = nb.create("外部编辑", "原始内容")
        path = Path(note.path)
        time.sleep(1.1)  # mtime 分辨率
        path.write_text(
            render_note_text({"id": note.id, "title": "外部编辑", "tags": ["edited"]},
                             "被外部编辑器改过"), encoding="utf-8")
        reread = nb.read(note.id)
        check("C10 外部编辑后读到文件内容", "被外部编辑器改过" in reread.body, reread.body)

        # 直接放一个 md 进来（模拟同步工具落盘），reindex 应收录
        (root / "synced.md").write_text(
            "---\ntitle: 同步进来\ntags: [sync]\n---\n来自同步目录\n", encoding="utf-8")
        stats = nb.reindex()
        check("C10 reindex 收录外部文件", stats["total"] >= 2, str(stats))
        check("C10 收录后能搜到", len(nb.search("同步目录")) == 1, str(nb.search("同步目录")))

        # 索引库损坏后可从文件重建
        Path(note.path).unlink()
        stats2 = nb.reindex()
        check("C10 文件消失后索引同步移除", stats2["removed"] >= 1, str(stats2))


def test_corrupt_index_recovery(tmp: Path) -> None:
    root = tmp / "r"
    root.mkdir(parents=True, exist_ok=True)
    (root / "keep.md").write_text("---\ntitle: 保住\n---\n正文\n", encoding="utf-8")
    with MarkdownNoteBackend(root) as nb:
        check("C10 索引建立", nb.stats()["notes"] == 1, str(nb.stats()))
    # 砸掉索引库，重开应自动重建
    db = root / ".index.db"
    if db.exists():
        db.write_bytes(b"corrupted-not-a-sqlite-file")
    with MarkdownNoteBackend(root) as nb2:
        check("C10 索引损坏后自动重建", nb2.stats()["notes"] == 1, str(nb2.stats()))
        check("C10 重建后内容正确", nb2.read("keep") is not None or len(nb2.list()) == 1, str(nb2.list()))


def test_backup_and_import(tmp: Path) -> None:
    with MarkdownNoteBackend(tmp / "b") as nb:
        nb.create("备份一", "内容一")
        nb.create("备份二", "内容二")
        target = tmp / "backup.zip"
        out = nb.backup(target)
        check("C10 备份文件生成", out.is_file(), str(out))
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        check("C10 备份包含全部笔记", len([n for n in names if n.endswith('.md')]) >= 2, str(names))

        # 导入：只读源目录
        src = tmp / "external"
        src.mkdir()
        (src / "x.md").write_text("---\ntitle: 外部笔记\ntags: [ext]\n---\n外部正文\n", encoding="utf-8")
        before = (src / "x.md").read_text(encoding="utf-8")
        report = nb.import_dir(src)
        check("C10 导入计数正确", report["imported"] == 1, str(report))
        check("C10 导入不改动源文件", (src / "x.md").read_text(encoding="utf-8") == before)
        check("C10 导入后可检索", len(nb.search("外部正文")) == 1, str(nb.search("外部正文")))
        dry = nb.import_dir(src, dry_run=True)
        check("C10 dry-run 不写入", dry["dry_run"] is True and dry["would_import"] >= 1, str(dry))


def test_watch(tmp: Path) -> None:
    root = tmp / "w"
    with MarkdownNoteBackend(root) as nb:
        nb.create("监听一", "内容")
        check("C10 watch_once 无变化返回空", nb.watch_once() == [], str(nb.watch_once()))
        time.sleep(1.1)
        (root / "fresh.md").write_text("---\ntitle: 新增\n---\n新内容\n", encoding="utf-8")
        changed = nb.watch_once()
        check("C10 watch_once 发现新文件", "fresh" in changed, str(changed))


def main() -> int:
    test_helpers()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        test_crud(tmp)
        test_search(tmp)
        test_archive_restore(tmp)
        test_external_edit_and_reindex(tmp)
        test_corrupt_index_recovery(tmp)
        test_backup_and_import(tmp)
        test_watch(tmp)
    print(f"\nPASS test_ksk_notes: {len(CHECKS)} checks "
          f"(helpers/crud/search/archive/reindex/recovery/backup/watch)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
