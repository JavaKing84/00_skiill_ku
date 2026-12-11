"""Runtime paths and external tool discovery.

No Windows-only constants: every path is derived from the repository root or
from environment variables.  FFmpeg is resolved from (in order):
KSK_FFMPEG / KSK_FFPROBE, PATH, .ksk/bin, imageio-ffmpeg.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parent


def load_dotenv(path: Path | None = None) -> list[str]:
    """把仓库根 `.env` 读进进程环境，返回本次真正写入的变量名。

    约定（见 `.env.example`）：`.env` 只放变量名与真实值，已被 `.gitignore`
    排除。已在环境中存在的变量不会被覆盖，因此 `export FOO=...` 始终优先于
    文件内容——脚本、CI 与 MCP 客户端可以照常从外部注入凭据。

    这是原先缺失的一环：README 让人复制 `.env.example` 为 `.env`，但运行时
    从未加载它，导致配好的 key 实际不生效，视觉/模型路由全部回落本地规则。
    """
    target = path or (ROOT / ".env")
    if not target.is_file():
        return []
    loaded: list[str] = []
    for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not key or not value or key in os.environ:
            continue
        os.environ[key] = value
        loaded.append(key)
    return loaded


DOTENV_LOADED = load_dotenv()
RUNTIME_DIR = Path(os.environ.get("KSK_RUNTIME_DIR", ROOT / ".ksk"))
WORKSPACE_DIR = RUNTIME_DIR / "workspaces"
CACHE_DIR = RUNTIME_DIR / "cache"
BIN_DIR = RUNTIME_DIR / "bin"
DB_PATH = Path(os.environ.get("KSK_DB", RUNTIME_DIR / "ksk.db"))
REGISTRY_PATH = Path(os.environ.get("KSK_REGISTRY", ROOT / "CAPABILITY_REGISTRY.yaml"))
MODEL_CONFIG_PATH = Path(os.environ.get("KSK_MODEL_CONFIG", PACKAGE_DIR / "config" / "models.yaml"))
PLUGIN_CATALOG_PATH = Path(os.environ.get("KSK_PLUGIN_CATALOG", PACKAGE_DIR / "config" / "plugins.yaml"))
VIDEO_SCRIPTS = ROOT / "02_video" / "scripts"


def ensure_runtime_dirs() -> None:
    for p in (RUNTIME_DIR, WORKSPACE_DIR, CACHE_DIR, BIN_DIR):
        p.mkdir(parents=True, exist_ok=True)


def _local_binary(name: str) -> str | None:
    p = BIN_DIR / name
    if p.exists() and os.access(p, os.X_OK):
        return str(p)
    return None


def _known_trae_binary(name: str) -> str | None:
    # Trae CN ships a stripped ffmpeg for screen capture.  It is a last-resort
    # fallback because it may lack encoders/filters (e.g. mjpeg, volume).
    for candidate in (
        Path("/usr/share/trae-cn/resources/app/bin") / name,
        Path("/Applications/Trae.app/Contents/Resources/app/bin") / name,
    ):
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def resolve_ffmpeg() -> str:
    env = os.environ.get("KSK_FFMPEG")
    if env and Path(env).exists():
        return env
    local = _local_binary("ffmpeg")
    if local:
        return local
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    known = _known_trae_binary("ffmpeg")
    if known:
        return known
    raise RuntimeError(
        "ffmpeg not found. Install ffmpeg, set KSK_FFMPEG, or pip install imageio-ffmpeg"
    )


def resolve_ffprobe() -> str:
    env = os.environ.get("KSK_FFPROBE")
    if env and Path(env).exists():
        return env
    local = _local_binary("ffprobe")
    if local:
        return local
    found = shutil.which("ffprobe")
    if found:
        return found
    # Some static ffmpeg builds keep ffprobe next to ffmpeg.
    try:
        ff = Path(resolve_ffmpeg())
        sibling = ff.with_name("ffprobe")
        if sibling.exists():
            return str(sibling)
    except Exception:
        pass
    known = _known_trae_binary("ffprobe")
    if known:
        return known
    raise RuntimeError(
        "ffprobe not found. Install ffmpeg/ffprobe, set KSK_FFPROBE, "
        "or run scripts/install_tools.sh"
    )


def python_exe() -> str:
    return os.environ.get("KSK_PYTHON", sys.executable)


def _ensure_tool_link(name: str, target: str) -> None:
    """Expose a resolved binary as ``<runtime>/bin/ffmpeg`` for legacy scripts."""
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    link = BIN_DIR / name
    if link.exists() or link.is_symlink():
        return
    try:
        os.symlink(target, link)
    except Exception:
        if os.name == "nt":
            # Windows without symlink privilege: a .cmd shim works with PATH.
            (BIN_DIR / f"{name}.cmd").write_text(f'@"{target}" %*\r\n', encoding="utf-8")


def tool_env() -> dict[str, str]:
    """Environment for child processes so existing scripts see ffmpeg/ffprobe."""
    env = dict(os.environ)
    path_parts = [str(BIN_DIR)]
    ff = fp = None
    try:
        ff = resolve_ffmpeg()
        env.setdefault("KSK_FFMPEG", ff)
        _ensure_tool_link("ffmpeg", ff)
        path_parts.append(str(Path(ff).parent))
    except RuntimeError:
        pass
    try:
        fp = resolve_ffprobe()
        env.setdefault("KSK_FFPROBE", fp)
        _ensure_tool_link("ffprobe", fp)
        path_parts.append(str(Path(fp).parent))
    except RuntimeError:
        pass
    env["PATH"] = os.pathsep.join(dict.fromkeys(path_parts)) + os.pathsep + env.get("PATH", "")
    return env


def doctor() -> dict:
    """Real environment checks; never prints secrets."""
    import importlib.util
    import platform

    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, optional: bool = False) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail,
                       "optional": bool(optional)})

    add("python", sys.version_info >= (3, 10), platform.python_version())
    add("platform", sys.platform.startswith("linux") or sys.platform == "win32", sys.platform)
    for tool, resolver in (("ffmpeg", resolve_ffmpeg), ("ffprobe", resolve_ffprobe)):
        try:
            add(tool, True, resolver())
        except Exception as exc:
            add(tool, False, str(exc))
    for module in ("yaml", "numpy", "PIL", "cv2", "scenedetect", "imageio_ffmpeg"):
        add(f"python:{module}", importlib.util.find_spec(module) is not None,
            "installed" if importlib.util.find_spec(module) else "missing")
    add("runtime_dir", os.access(RUNTIME_DIR.parent if not RUNTIME_DIR.exists() else RUNTIME_DIR, os.W_OK),
        str(RUNTIME_DIR))
    add("video_scripts", VIDEO_SCRIPTS.exists(), str(VIDEO_SCRIPTS))
    add("registry", REGISTRY_PATH.exists(), str(REGISTRY_PATH))
    add("model_config", MODEL_CONFIG_PATH.exists(), str(MODEL_CONFIG_PATH))

    # Four-agent topology and config
    for rel in ("01_crawler", "02_video", "03_design", "04_techradar"):
        add(f"agent:{rel}", (ROOT / rel).is_dir(), str(ROOT / rel))
    for rel in ("config/agents.yaml", "config/crawler_sites.yaml", "skills.json"):
        add(f"config:{rel}", (ROOT / rel).exists(), str(ROOT / rel))

    # Browser (real Chrome, used by Design and SPA crawler)
    try:
        from .browser import chrome_version, find_chrome
        chrome = find_chrome()
        add("chrome", bool(chrome), chrome_version(chrome) if chrome else "missing")
    except Exception as exc:  # noqa: BLE001
        add("chrome", False, f"{type(exc).__name__}: {exc}")

    # TechRadar database: missing is a real state to initialize, not a crash
    import sqlite3
    tech_db = Path(os.environ.get(
        "KSK_TECHRADAR_DB", ROOT / "04_techradar" / "data" / "techradar.db"))
    if not tech_db.exists():
        add("techradar_db", False, f"missing: {tech_db} (run: ksk techradar init)", optional=True)
    else:
        try:
            conn = sqlite3.connect(f"file:{tech_db}?mode=ro", uri=True)
            try:
                integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
                entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            finally:
                conn.close()
            add("techradar_db", integrity == "ok",
                f"{tech_db} integrity={integrity} entries={entries}", optional=True)
        except Exception as exc:  # noqa: BLE001
            add("techradar_db", False, f"unreadable: {exc}", optional=True)

    # Registry vs runtime truth
    try:
        from .registry import CapabilityRegistry
        validation = CapabilityRegistry().validate()
        add("registry_runtime", validation["ok"],
            f"capabilities={validation['capabilities']} runtime={validation['runtime_capabilities']} "
            f"errors={validation['errors'][:2]}")
    except Exception as exc:  # noqa: BLE001
        add("registry_runtime", False, f"{type(exc).__name__}: {exc}")

    # Credentials: report configuration state only, never values
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "REDDIT_CLIENT_ID",
                 "REDDIT_CLIENT_SECRET", "FOLO_SESSION_TOKEN"):
        add(f"credential:{name}", True,
            "configured" if os.environ.get(name) else "not configured", optional=True)

    ok = all(c["ok"] for c in checks
             if not c.get("optional")
             and c["name"] not in {"python:cv2", "python:scenedetect"})
    return {"ok": ok, "checks": checks, "root": str(ROOT), "runtime_dir": str(RUNTIME_DIR)}
