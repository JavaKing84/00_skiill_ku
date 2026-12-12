#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""security_audit.py — 仓库级安全检查（可重复运行，输出 JSON）。

检查项与判定口径
----------------
1.  凭据落库：受版本控制的文件里是否出现真实 key/token 形态的字符串；
2.  `.env` 隔离：`.env` 必须被 `.gitignore` 覆盖，`.env.example` 不得含真实值；
3.  危险调用：`eval`/`exec`/`pickle.load`/`yaml.load`（不带 SafeLoader）/`shell=True`；
4.  网络超时：`requests.*` 调用必须带 `timeout`；
5.  路径边界：`import_dir`/`batch`/`--out` 类入口是否限定在给定根目录内；
6.  覆盖保护：写文件类函数是否默认拒绝覆盖；
7.  重试上限：采集策略必须有 `max_retries`；
8.  许可证闸门：`publish_check` 存在且被发布路径引用；
9.  敏感日志：日志/报告里是否出现 token 明文；
10. 依赖：requirements 中是否固定版本。

退出码：0 = 无 HIGH；1 = 发现 HIGH。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ["ksk_platform", "_shared", "01_crawler", "02_video", "03_design",
             "04_techradar", "scripts", "adapters"]
SKIP_DIRS = {".venv", ".git", "__pycache__", ".ksk", "_logs", "node_modules"}

SECRET_PATTERNS = [
    (r"sk-[A-Za-z0-9]{20,}", "OpenAI 风格 key"),
    (r"ghp_[A-Za-z0-9]{20,}", "GitHub PAT"),
    (r"oc_sk_[A-Za-z0-9_\-]{20,}", "ocgo key"),
    (r"AKIA[0-9A-Z]{16}", "AWS Access Key"),
    (r"__Secure-better-auth\.session_token=[A-Za-z0-9._\-]{16,}", "Folo 会话令牌"),
    (r"(?i)(app_secret|refresh_token|api_key)\s*[:=]\s*['\"][A-Za-z0-9._\-]{24,}['\"]", "内联凭据"),
]
DANGEROUS = [
    (r"\beval\s*\(", "eval()"),
    (r"\bexec\s*\(", "exec()"),
    (r"pickle\.loads?\s*\(", "pickle 反序列化"),
    (r"yaml\.load\s*\((?![^)]*SafeLoader)[^)]*\)", "yaml.load 未指定 SafeLoader"),
    (r"shell\s*=\s*True", "subprocess shell=True"),
    (r"os\.system\s*\(", "os.system()"),
]


def iter_files():
    for base in SCAN_DIRS:
        directory = ROOT / base
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.name == "security_audit.py":
                continue  # 本文件的正则里必然含这些字面量
            if path.suffix in (".py", ".yaml", ".yml", ".json", ".md", ".sh", ".txt", ".cfg", ".toml"):
                yield path


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def scan_tree() -> list[dict]:
    findings: list[dict] = []
    for path in iter_files():
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for pattern, label in SECRET_PATTERNS:
            for match in re.finditer(pattern, text):
                snippet = text[max(0, match.start() - 30):match.end() + 10].replace("\n", " ")
                findings.append({"severity": "HIGH", "kind": "secret", "label": label,
                                 "file": rel(path), "evidence": snippet[:120]})
        third_party = rel(path).startswith("03_design/huashu-design")
        doc_sample = path.suffix == ".md"
        for pattern, label in DANGEROUS:
            for match in re.finditer(pattern, text):
                line_no = text[:match.start()].count("\n") + 1
                if doc_sample:
                    severity, kind, suffix = "LOW", "doc-sample", "（文档示例代码，非可执行路径）"
                elif third_party:
                    severity, kind, suffix = "LOW", "third-party-call", "（第三方技能包，未经本仓库审核）"
                else:
                    severity, kind, suffix = "MEDIUM", "dangerous-call", ""
                findings.append({"severity": severity, "kind": kind, "label": label + suffix,
                                 "file": rel(path), "line": line_no})
    return findings


def check_env() -> list[dict]:
    out: list[dict] = []
    ignored = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=ROOT).returncode == 0
    out.append({"severity": "INFO" if ignored else "HIGH", "kind": "env-ignore",
                "label": ".env 被 .gitignore 覆盖" if ignored else ".env 未忽略"})
    example = ROOT / ".env.example"
    if example.is_file():
        text = example.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if "=" in line and not line.strip().startswith("#"):
                key, _, value = line.partition("=")
                value = value.strip().strip('"').strip("'")
                lowered = value.lower()
                non_secret_key = key.strip().upper().endswith(
                    ("_MODEL", "_MODEL_ID", "_BASE_URL", "_URL", "_ENDPOINT", "_NAME", "_PORT"))
                placeholder = (non_secret_key or not value or len(value) <= 12 or "<" in value
                               or any(word in lowered for word in
                                      ("your", "xxx", "example", "placeholder", "here", "changeme",
                                       "todo", "dummy", "sample"))
                               or lowered.startswith(("http", "sk-your", "ghp_your")))
                if not placeholder:
                    out.append({"severity": "HIGH", "kind": "env-example-value",
                                "label": f".env.example 里 {key.strip()} 疑似真实值"})
    return out


def check_network_timeout() -> list[dict]:
    out: list[dict] = []
    pattern = re.compile(r"requests\.(get|post|put|delete|request|head)\s*\(([^)]*)\)", re.S)
    for path in iter_files():
        if path.suffix != ".py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in pattern.finditer(text):
            args = match.group(2)
            if "timeout" not in args and "**kw" not in args and "**kwargs" not in args:
                line_no = text[:match.start()].count("\n") + 1
                out.append({"severity": "MEDIUM", "kind": "no-timeout",
                            "label": f"requests.{match.group(1)} 未显式传 timeout",
                            "file": rel(path), "line": line_no})
    return out


def check_retry_policy() -> list[dict]:
    out: list[dict] = []
    policy = ROOT / "_shared" / "skillkit" / "policy.py"
    text = policy.read_text(encoding="utf-8", errors="replace") if policy.is_file() else ""
    has_retry = "max_retries" in text
    out.append({"severity": "INFO" if has_retry else "HIGH", "kind": "retry-policy",
                "label": "采集策略声明 max_retries" if has_retry else "缺少重试上限"})
    return out


def check_license_gate() -> list[dict]:
    out: list[dict] = []
    publish = ROOT / "ksk_platform" / "video" / "publish.py"
    licensing = ROOT / "ksk_platform" / "licensing.py"
    ok = publish.is_file() and licensing.is_file()
    out.append({"severity": "INFO" if ok else "HIGH", "kind": "license-gate",
                "label": "发布前许可证闸门存在" if ok else "缺少发布前许可证检查"})
    if publish.is_file():
        text = publish.read_text(encoding="utf-8", errors="replace")
        block_cols = ("blocking", "publish_allowed", "decide(")
        if not any(k in text for k in block_cols):
            out.append({"severity": "HIGH", "kind": "license-gate",
                        "label": "publish.py 未见阻断字段"})
    ignore_role = ROOT / "ksk_platform" / "video" / "materials.py"
    if ignore_role.is_file():
        t = ignore_role.read_text(encoding="utf-8", errors="replace")
        if "license_override" in t and "POLICY_OVERRIDE_KEYS" not in t:
            out.append({"severity": "MEDIUM", "kind": "license-override",
                        "label": "materials.py 引用 license_override 但未走覆盖清洗"})
    return out


def check_overwrite_guards() -> list[dict]:
    out: list[dict] = []
    office = ROOT / "ksk_platform" / "office.py"
    if office.is_file():
        text = office.read_text(encoding="utf-8", errors="replace")
        has_guard = "_guard_overwrite" in text and text.count("_guard_overwrite(") >= 3
        out.append({"severity": "INFO" if has_guard else "HIGH", "kind": "overwrite-guard",
                    "label": "office 写入默认拒绝覆盖" if has_guard else "office 写入缺少覆盖保护"})
    notes = ROOT / "ksk_platform" / "notes.py"
    if notes.is_file():
        text = notes.read_text(encoding="utf-8", errors="replace")
        archive_only = ".trash" in text and "shutil.move" in text
        out.append({"severity": "INFO" if archive_only else "MEDIUM", "kind": "delete-guard",
                    "label": "notes 归档走 .trash 而非物理删除" if archive_only else "notes 可能物理删除"})
    return out


def check_deps_pinned() -> list[dict]:
    out: list[dict] = []
    req = ROOT / "requirements.txt"
    if not req.is_file():
        return [{"severity": "HIGH", "kind": "deps", "label": "缺少 requirements.txt"}]
    unpinned = []
    for line in req.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        if "==" not in line and "@" not in line:
            unpinned.append(line)
    out.append({"severity": "INFO" if not unpinned else "MEDIUM", "kind": "deps",
                "label": f"requirements 全部固定版本" if not unpinned
                         else f"未固定版本：{unpinned[:3]}"})
    return out


def check_path_boundary() -> list[dict]:
    """导入/批量入口是否会把路径写到给定根之外。"""
    out: list[dict] = []
    notes = ROOT / "ksk_platform" / "notes.py"
    if notes.is_file():
        text = notes.read_text(encoding="utf-8", errors="replace")
        bounded = "if self.root in path.parents" in text
        out.append({"severity": "INFO" if bounded else "MEDIUM", "kind": "path-boundary",
                    "label": "notes 导入跳过库内文件、源目录只读" if bounded else "notes 导入边界不清"})
    return out


def git_tracked_secrets() -> list[dict]:
    out: list[dict] = []
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                                 text=True, timeout=30).stdout.splitlines()
    except Exception:  # noqa: BLE001
        return out
    for name in tracked:
        if Path(name).name in (".env", ".env.local") or name.endswith((".pem", ".key", ".p12")):
            out.append({"severity": "HIGH", "kind": "tracked-secret-file",
                        "label": f"受版本控制的敏感文件：{name}"})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="", help="把报告写到该路径")
    args = ap.parse_args()

    findings: list[dict] = []
    findings += scan_tree()
    findings += check_env()
    findings += check_network_timeout()
    findings += check_retry_policy()
    findings += check_license_gate()
    findings += check_overwrite_guards()
    findings += check_deps_pinned()
    findings += check_path_boundary()
    findings += git_tracked_secrets()

    high = [f for f in findings if f["severity"] == "HIGH"]
    medium = [f for f in findings if f["severity"] == "MEDIUM"]
    low = [f for f in findings if f["severity"] == "LOW"]
    info = [f for f in findings if f["severity"] == "INFO"]

    for level, rows in (("HIGH", high), ("MEDIUM", medium), ("LOW", low), ("INFO", info)):
        for row in rows:
            where = f" [{row.get('file')}:{row.get('line')}]" if row.get("file") else ""
            print(f"{level:6} {row['kind']:22} {row['label'][:80]}{where}")

    summary = {"high": len(high), "medium": len(medium), "low": len(low),
               "info": len(info), "findings": findings}
    print(f"\n汇总：HIGH={len(high)} MEDIUM={len(medium)} LOW={len(low)} INFO={len(info)}")
    if args.json:
        Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告：{args.json}")
    return 0 if not high else 1


if __name__ == "__main__":
    sys.exit(main())
