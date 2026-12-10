"""Shared, honest preconditions for legacy suites.

Some legacy suites were written on the author's Windows machine and depend on
local data that is intentionally not shipped with the repository:

* ``06_techradar/data/techradar.db`` (real intelligence database, ignored by git)
* ``~/.trae-cn/user_rules/*`` (installed client routing rules)

Missing user data is not a code failure.  These helpers return exit code 3
("BLOCKED") so the unified runner can report it distinctly from FAIL and PASS.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TECHRADAR_DB = ROOT / "06_techradar" / "data" / "techradar.db"
BLOCKED_EXIT = 3


def apply_tool_env() -> None:
    """Expose repo-resolved ffmpeg/ffprobe to legacy scripts using bare names."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from ksk_platform.config import tool_env
        env = tool_env()
    except Exception:
        return
    if env.get("PATH"):
        os.environ["PATH"] = env["PATH"]
    for key in ("KSK_FFMPEG", "KSK_FFPROBE"):
        if env.get(key):
            os.environ[key] = env[key]


def blocked(reason: str) -> int:
    print(f"BLOCKED: {reason}")
    print("BLOCKED: 未执行断言，不记为 PASS / FAIL；恢复本地数据后可重跑。")
    return BLOCKED_EXIT


def techradar_db_ready() -> tuple[bool, str]:
    """A real DB must exist, contain the ``entries`` table and at least one row."""
    if not TECHRADAR_DB.exists():
        return False, "文件不存在"
    try:
        conn = sqlite3.connect(f"file:{TECHRADAR_DB}?mode=ro", uri=True)
        try:
            n = int(conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
        finally:
            conn.close()
    except Exception as exc:
        return False, f"不是有效的 techradar 库：{exc}"
    if n == 0:
        return False, "entries 表为空（没有可验证的真实情报数据）"
    return True, f"entries={n}"


def require_techradar_db() -> int | None:
    ok, detail = techradar_db_ready()
    if ok:
        return None
    return blocked(
        f"06_techradar/data/techradar.db 不可用（{detail}）；"
        "真实情报库由用户本地维护，*.db 不入库"
    )


def require_installed_client() -> int | None:
    """Legacy shell/rule tests only apply after a client install step."""
    home = Path.home()
    shells = [
        home / ".trae-cn" / "skills" / "material-sourcing-crawler" / "SKILL.md",
        home / ".trae-cn" / "skills" / "aitoearn" / "SKILL.md",
        home / ".trae-cn" / "skills" / "tech-radar" / "SKILL.md",
    ]
    rules = list((home / ".trae-cn" / "user_rules").glob("*.md"))
    if any(p.exists() for p in shells) or rules:
        return None
    return blocked(
        "未安装客户端 Skill 壳 / 全局规则（~/.trae-cn/skills、~/.trae-cn/user_rules）；"
        "这是安装态校验，不是仓库代码失败"
    )
