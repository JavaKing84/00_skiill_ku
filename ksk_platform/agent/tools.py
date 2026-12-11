"""Bounded tools for the coding agent.

Every tool has a name, description, JSON-ish input schema, required permission,
timeout and structured result.  The agent never builds shell strings: tests run
through a fixed ``python -m unittest|pytest`` command and all paths are jailed
to the project root.
"""
from __future__ import annotations

import difflib
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

SECRET_NAMES = {".env", "id_rsa", "id_ed25519", "credentials", "secrets.yaml"}


class ToolError(RuntimeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict
    permission: str
    func: Callable[..., dict]
    requires_approval: bool = False
    timeout_sec: float = 60.0


@dataclass
class ToolResult:
    ok: bool
    tool: str
    output: dict = field(default_factory=dict)
    error: str = ""
    error_type: str = ""
    elapsed_ms: int = 0

    def to_dict(self) -> dict:
        return {"ok": self.ok, "tool": self.tool, "output": self.output,
                "error": self.error, "error_type": self.error_type,
                "elapsed_ms": self.elapsed_ms}


def _validate(args: dict, schema: dict) -> None:
    props = schema.get("properties") or {}
    for key in schema.get("required") or []:
        if key not in args:
            raise ToolError("invalid_args", f"missing required argument: {key}")
    for key, value in args.items():
        if key not in props:
            raise ToolError("invalid_args", f"unknown argument: {key}")
        expected = (props[key] or {}).get("type")
        if expected and not _type_ok(value, expected):
            raise ToolError("invalid_args", f"{key} must be {expected}, got {type(value).__name__}")


def _type_ok(value: Any, expected: str) -> bool:
    return {
        "string": isinstance(value, str),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
        "array": isinstance(value, list),
        "object": isinstance(value, dict),
    }.get(expected, True)


class Toolbox:
    def __init__(self, root: str | Path, permissions: set[str] | None = None,
                 progress_fn: Callable[[], dict] | None = None):
        self.root = Path(root).expanduser().resolve()
        if not self.root.exists():
            raise ToolError("invalid_args", f"project root does not exist: {self.root}")
        self.permissions = permissions if permissions is not None else {
            "read", "write", "exec", "git"}
        self.progress_fn = progress_fn
        self._last_test_output = ""
        self._tools = self._build()

    # ------------------------------------------------------------- path jail
    def _path(self, relative: str, *, for_write: bool = False) -> Path:
        if not isinstance(relative, str) or not relative.strip():
            raise ToolError("invalid_args", "path is required")
        candidate = (self.root / relative).expanduser()
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root):
            raise ToolError("permission_denied",
                            f"path escapes project root: {relative}")
        if ".git" in resolved.relative_to(self.root).parts:
            raise ToolError("permission_denied", "direct access to .git is not allowed")
        if resolved.name in SECRET_NAMES:
            raise ToolError("permission_denied", f"secret file is protected: {relative}")
        if for_write and resolved == self.root:
            raise ToolError("invalid_args", "cannot write the project root itself")
        return resolved

    # ------------------------------------------------------------- tools
    def _build(self) -> dict[str, ToolSpec]:
        return {
            "search": ToolSpec(
                "search", "按文件名/内容搜索项目文件（只读）",
                {"type": "object", "properties": {
                    "query": {"type": "string"}, "contains": {"type": "string"},
                    "path": {"type": "string"}, "limit": {"type": "integer"}},
                 "required": ["query"]},
                "read", self._search, timeout_sec=20),
            "read": ToolSpec(
                "read", "读取文本文件（带行号，只读）",
                {"type": "object", "properties": {
                    "path": {"type": "string"}, "start": {"type": "integer"},
                    "limit": {"type": "integer"}}, "required": ["path"]},
                "read", self._read, timeout_sec=10),
            "structure": ToolSpec(
                "structure", "查看项目目录结构",
                {"type": "object", "properties": {"depth": {"type": "integer"}}},
                "read", self._structure, timeout_sec=10),
            "edit": ToolSpec(
                "edit", "精确替换文件内容（写入，幂等：已替换则跳过）",
                {"type": "object", "properties": {
                    "path": {"type": "string"}, "old": {"type": "string"},
                    "new": {"type": "string"}, "replace_all": {"type": "boolean"}},
                 "required": ["path", "old", "new"]},
                "write", self._edit, timeout_sec=10),
            "write_file": ToolSpec(
                "write_file", "创建/覆盖文件（写入）",
                {"type": "object", "properties": {
                    "path": {"type": "string"}, "content": {"type": "string"}},
                 "required": ["path", "content"]},
                "write", self._write_file, timeout_sec=10),
            "delete_path": ToolSpec(
                "delete_path", "删除文件（危险操作，必须人工批准）",
                {"type": "object", "properties": {
                    "path": {"type": "string"}, "reason": {"type": "string"}},
                 "required": ["path", "reason"]},
                "write", self._delete, requires_approval=True, timeout_sec=10),
            "git_status": ToolSpec(
                "git_status", "查看 git 工作区状态",
                {"type": "object", "properties": {}}, "git", self._git_status),
            "git_diff": ToolSpec(
                "git_diff", "查看 git diff",
                {"type": "object", "properties": {}}, "git", self._git_diff),
            "run_tests": ToolSpec(
                "run_tests", "运行测试（固定 python -m unittest/pytest）",
                {"type": "object", "properties": {
                    "framework": {"type": "string"}, "target": {"type": "string"},
                    "timeout": {"type": "integer"}}, "required": []},
                "exec", self._run_tests, timeout_sec=360),
            "analyze_failure": ToolSpec(
                "analyze_failure", "分析最近一次测试输出中的失败位置",
                {"type": "object", "properties": {"text": {"type": "string"}}},
                "read", self._analyze_failure, timeout_sec=5),
            "task_progress": ToolSpec(
                "task_progress", "查询任务进度与预算",
                {"type": "object", "properties": {}}, "read", self._progress),
        }

    def specs(self) -> list[dict]:
        return [{"name": t.name, "description": t.description, "schema": t.schema,
                 "permission": t.permission, "requires_approval": t.requires_approval,
                 "timeout_sec": t.timeout_sec} for t in self._tools.values()]

    def call(self, name: str, args: dict | None = None, *, approved: bool = False) -> ToolResult:
        started = time.time()
        args = args or {}
        spec = self._tools.get(name)
        if not spec:
            return ToolResult(False, name, error=f"unknown tool: {name}",
                              error_type="invalid_args")
        try:
            if spec.permission not in self.permissions:
                raise ToolError("permission_denied",
                                f"tool '{name}' requires permission '{spec.permission}'")
            if spec.requires_approval and not approved:
                raise ToolError("approval_required",
                                f"tool '{name}' needs human approval")
            _validate(args, spec.schema)
            output = spec.func(**args)
            return ToolResult(True, name, output=output,
                              elapsed_ms=int((time.time() - started) * 1000))
        except ToolError as exc:
            return ToolResult(False, name, error=str(exc), error_type=exc.kind,
                              elapsed_ms=int((time.time() - started) * 1000))
        except subprocess.TimeoutExpired as exc:
            return ToolResult(False, name, error=f"timeout after {exc.timeout}s",
                              error_type="timeout",
                              elapsed_ms=int((time.time() - started) * 1000))
        except Exception as exc:  # noqa: BLE001 - surfaced as structured error
            return ToolResult(False, name, error=f"{type(exc).__name__}: {exc}",
                              error_type="execution",
                              elapsed_ms=int((time.time() - started) * 1000))

    # ------------------------------------------------------------- impls
    def _search(self, query: str, contains: str = "", path: str = ".",
                limit: int = 50) -> dict:
        base = self._path(path)
        hits = []
        for file in sorted(base.rglob("*")) if base.is_dir() else [base]:
            if not file.is_file() or ".git" in file.parts:
                continue
            rel = str(file.relative_to(self.root))
            if not fnmatch.fnmatch(rel, f"*{query}*") and query not in file.name:
                if not contains:
                    continue
            if contains:
                try:
                    text = file.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                if contains not in text:
                    continue
            hits.append(rel)
            if len(hits) >= int(limit):
                break
        return {"query": query, "count": len(hits), "files": hits}

    def _read(self, path: str, start: int = 1, limit: int = 200) -> dict:
        file = self._path(path)
        if not file.is_file():
            raise ToolError("not_found", f"file not found: {path}")
        lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(start))
        chunk = lines[start - 1: start - 1 + int(limit)]
        return {"path": str(file.relative_to(self.root)), "total_lines": len(lines),
                "start": start, "lines": [f"{start + i:5d}| {line}"
                                          for i, line in enumerate(chunk)]}

    def _structure(self, depth: int = 2) -> dict:
        depth = max(1, min(int(depth), 4))
        entries = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            rel_dir = Path(dirpath).relative_to(self.root)
            if ".git" in rel_dir.parts or "__pycache__" in rel_dir.parts:
                dirnames[:] = []
                continue
            if len(rel_dir.parts) >= depth:
                dirnames[:] = []
            for name in sorted(dirnames)[:20]:
                entries.append(f"{rel_dir / name}/")
            for name in sorted(filenames)[:50]:
                entries.append(str(rel_dir / name))
            if len(entries) > 400:
                break
        return {"root": self.root.name, "entries": entries[:400]}

    def _edit(self, path: str, old: str, new: str, replace_all: bool = False) -> dict:
        file = self._path(path, for_write=True)
        if not file.is_file():
            raise ToolError("not_found", f"file not found: {path}")
        original = file.read_text(encoding="utf-8")
        if old not in original:
            if new and new in original:
                return {"path": path, "already_applied": True, "changed": False}
            raise ToolError("invalid_args", f"old text not found in {path}")
        updated = original.replace(old, new, -1 if replace_all else 1)
        if updated == original:
            return {"path": path, "already_applied": True, "changed": False}
        file.write_text(updated, encoding="utf-8")
        diff = list(difflib.unified_diff(original.splitlines(), updated.splitlines(),
                                         fromfile=f"a/{path}", tofile=f"b/{path}",
                                         lineterm="", n=2))
        return {"path": path, "changed": True, "diff": "\n".join(diff[:120])}

    def _write_file(self, path: str, content: str) -> dict:
        file = self._path(path, for_write=True)
        file.parent.mkdir(parents=True, exist_ok=True)
        existed = file.exists()
        file.write_text(content, encoding="utf-8")
        return {"path": path, "created": not existed, "bytes": len(content.encode())}

    def _delete(self, path: str, reason: str) -> dict:
        file = self._path(path, for_write=True)
        if not file.exists():
            return {"path": path, "already_absent": True, "reason": reason}
        if file.is_dir():
            raise ToolError("invalid_args", "delete_path only deletes files")
        file.unlink()
        return {"path": path, "deleted": True, "reason": reason}

    def _git(self, *args: str) -> str:
        proc = subprocess.run(["git", *args], cwd=self.root, capture_output=True,
                              text=True, timeout=30)
        if proc.returncode != 0:
            raise ToolError("execution", proc.stderr.strip()[:500] or "git failed")
        return proc.stdout

    def _git_status(self) -> dict:
        return {"status": self._git("status", "--porcelain").splitlines()[:200]}

    def _git_diff(self) -> dict:
        diff = self._git("diff", "--", ".")
        return {"diff": diff[:8000], "truncated": len(diff) > 8000}

    def _run_tests(self, framework: str = "unittest", target: str = "tests",
                   timeout: int = 300) -> dict:
        if framework not in ("unittest", "pytest"):
            raise ToolError("invalid_args", "framework must be unittest or pytest")
        if framework == "pytest":
            cmd = [sys.executable, "-m", "pytest", target, "-q"]
        else:
            cmd = [sys.executable, "-m", "unittest", "discover", "-s", target, "-v"]
        started = time.time()
        # A same-size edit within the same mtime second can leave stale .pyc
        # files that Python considers valid; drop them before every test run.
        for cache in self.root.rglob("__pycache__"):
            shutil.rmtree(cache, ignore_errors=True)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True,
                              timeout=min(int(timeout), 340), env=env)
        output = (proc.stdout or "") + (proc.stderr or "")
        self._last_test_output = output
        return {"framework": framework, "target": target, "exit_code": proc.returncode,
                "passed": proc.returncode == 0, "duration_ms": int((time.time() - started) * 1000),
                "output_tail": output[-4000:]}

    def _analyze_failure(self, text: str = "") -> dict:
        output = text or self._last_test_output
        if not output:
            return {"available": False, "reason": "no test output yet"}
        import re
        failures: list[str] = []
        for match in re.finditer(r"(?:FAIL|ERROR):\s+(\S+)(?:\s+\(([^)]+)\))?", output):
            failures.append(match.group(2) or match.group(1))
        failures = sorted(set(failures))
        locations = sorted(set(re.findall(r'File "([^"]+)", line (\d+)', output)))[-10:]
        errors = [line.strip() for line in output.splitlines()
                  if line.strip().startswith(("AssertionError", "TypeError",
                                              "ValueError", "NameError", "KeyError"))]
        return {"available": True, "failed_tests": failures,
                "locations": [{"file": f, "line": int(n)} for f, n in locations],
                "errors": errors[-5:]}

    def _progress(self) -> dict:
        return self.progress_fn() if self.progress_fn else {"available": False}
