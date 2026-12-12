"""Command-line interface for the 00_skiill_ku platform."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import ROOT, RUNTIME_DIR, ensure_runtime_dirs
from .orchestrator import Orchestrator, _trae_config_candidate, install_dsh_patch


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _inputs(a) -> dict:
    data = {}
    for key in ("materials", "duration", "aspect", "width", "height", "fps",
                "video_type", "audience", "style", "script", "platform", "budget_usd",
                "url", "file", "text", "limit", "query", "source", "tags",
                "subreddit", "base_url", "db"):
        val = getattr(a, key, None)
        if val not in (None, ""):
            data[key] = val
    if getattr(a, "bgm", None):
        data["bgm"] = json.loads(a.bgm)
    return data


def _summary(result: dict) -> dict:
    if "tasks" not in result:
        return result
    return {
        "workflow_id": result.get("workflow_id"),
        "status": result.get("status"),
        "tasks": [{"task_id": t["task_id"], "status": t["status"],
                   "capability": t["capability_id"], "error": t.get("error")}
                  for t in result.get("tasks", [])],
        "model_stats": result.get("model_stats"),
    }


def main(argv: list[str] | None = None) -> int:
    ensure_runtime_dirs()
    ap = argparse.ArgumentParser(prog="ksk", description="00_skiill_ku plugin platform")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="environment + registry + plugin health")
    p_caps = sub.add_parser("capabilities", help="list capabilities")
    p_caps.add_argument("--domain", default="")
    sub.add_parser("agents", help="four-agent topology and runtime health")
    sub.add_parser("skills", help="skill assets from skills.json with existence checks")
    sub.add_parser("tools", help="executable capabilities from the live registry")

    for name in ("plan", "run"):
        p = sub.add_parser(name, help=f"{name} a goal")
        p.add_argument("goal")
        p.add_argument("--materials", nargs="+", default=[])
        p.add_argument("--duration", type=float)
        p.add_argument("--aspect", default="")
        p.add_argument("--width", type=int)
        p.add_argument("--height", type=int)
        p.add_argument("--fps", type=int)
        p.add_argument("--video-type", dest="video_type", default="")
        p.add_argument("--audience", default="")
        p.add_argument("--style", default="")
        p.add_argument("--script", default="")
        p.add_argument("--platform", default="")
        p.add_argument("--bgm", default="", help='JSON: {"path": "...", "gain_db": -14}')
        p.add_argument("--budget-usd", dest="budget_usd", type=float, default=None)
        p.add_argument("--no-wait", action="store_true", help="persist only; run with resume")
        p.add_argument("--workers", type=int, default=3)
        p.add_argument("--url", default="")
        p.add_argument("--file", default="")
        p.add_argument("--text", default="")
        p.add_argument("--limit", type=int)
        p.add_argument("--query", default="")
        p.add_argument("--source", default="")
        p.add_argument("--tags", default="")
        p.add_argument("--subreddit", default="")
        p.add_argument("--base-url", dest="base_url", default="")
        p.add_argument("--db", default="")

    p_st = sub.add_parser("status", help="workflow/task status")
    p_st.add_argument("--workflow", default="")
    p_st.add_argument("--task", default="")
    p_res = sub.add_parser("resume", help="resume a workflow")
    p_res.add_argument("workflow")
    p_res.add_argument("--retry-failed", action="store_true")
    p_res.add_argument("--workers", type=int, default=3)
    p_pause = sub.add_parser("pause")
    p_pause.add_argument("workflow")
    p_cancel = sub.add_parser("cancel")
    p_cancel.add_argument("workflow")
    p_appr = sub.add_parser("approve")
    p_appr.add_argument("task")
    p_appr.add_argument("--note", default="")
    p_lic = sub.add_parser("license", help="asset rights ledger + publish gate")
    p_lic.add_argument("workflow")
    p_serve = sub.add_parser("serve", help="read-only agent dashboard")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8787)

    p_models = sub.add_parser("models", help="model routes, probe and token/cost stats")
    p_models.add_argument("--probe", action="store_true", help="probe /models endpoints")

    p_st = sub.add_parser("stealth", help="anti-bot stack: engines + captcha solvers")
    st_sub = p_st.add_subparsers(dest="st_cmd", required=True)
    p_sts = st_sub.add_parser("status", help="engines/solvers availability, no network")
    p_sts.add_argument("--engine", default="auto")
    p_stf = st_sub.add_parser("fetch", help="collect one page through the stealth chain")
    p_stf.add_argument("url")
    p_stf.add_argument("--engine", default="auto")
    p_stf.add_argument("--solver", default="auto")
    p_stf.add_argument("--headed", action="store_true")
    p_stf.add_argument("--profile", default="")
    p_stf.add_argument("--out", default="")
    p_stf.add_argument("--json", default="")

    p_tr = sub.add_parser("techradar", help="TechRadar database and collectors")
    tr_sub = p_tr.add_subparsers(dest="tr_cmd", required=True)
    for cmd in ("init", "check", "stats"):
        p_t = tr_sub.add_parser(cmd)
        p_t.add_argument("--db", default="")
    p_collect = tr_sub.add_parser("collect", help="run a real source collector")
    p_collect.add_argument("--source", required=True,
                           choices=["github", "github_issues", "stackoverflow", "reddit", "folo"])
    p_collect.add_argument("--query", default="")
    p_collect.add_argument("--tags", default="")
    p_collect.add_argument("--subreddit", default="Python")
    p_collect.add_argument("--limit", type=int, default=10)
    p_collect.add_argument("--db", default="")
    p_collect.add_argument("--base-url", dest="base_url", default="")
    p_collect.add_argument("--token-url", dest="token_url", default="")

    p_pl = sub.add_parser("plugins", help="plugin manager")
    pl_sub = p_pl.add_subparsers(dest="plug_cmd", required=True)
    pl_sub.add_parser("list")
    p_search = pl_sub.add_parser("search")
    p_search.add_argument("query")
    pl_sub.add_parser("health")
    pl_sub.add_parser("conflicts")
    pl_sub.add_parser("lock")
    pl_sub.add_parser("sdk")
    p_ref = pl_sub.add_parser("refresh")
    p_ref.add_argument("--ids", nargs="+", default=[])
    p_info = pl_sub.add_parser("check")
    p_info.add_argument("plugin_id")
    p_inst = pl_sub.add_parser("install")
    p_inst.add_argument("plugin_id")
    p_inst.add_argument("--approve", action="store_true")
    p_inst.add_argument("--allow-permissions", action="store_true")
    p_inst.add_argument("--no-dry-run", action="store_true")
    p_un = pl_sub.add_parser("uninstall")
    p_un.add_argument("plugin_id")
    p_un.add_argument("--approve", action="store_true")
    p_up = pl_sub.add_parser("update")
    p_up.add_argument("plugin_id")
    p_up.add_argument("--approve", action="store_true")
    p_up.add_argument("--allow-permissions", action="store_true")
    p_up.add_argument("--no-dry-run", action="store_true")

    p_v = sub.add_parser("video", help="video director commands")
    v_sub = p_v.add_subparsers(dest="video_cmd", required=True)
    p_vp = v_sub.add_parser("produce")
    p_vp.add_argument("goal")
    p_vp.add_argument("--materials", nargs="+", required=True)
    p_vp.add_argument("--duration", type=float)
    p_vp.add_argument("--aspect", default="9:16")
    p_vp.add_argument("--width", type=int)
    p_vp.add_argument("--height", type=int)
    p_vp.add_argument("--fps", type=int)
    p_vp.add_argument("--video-type", dest="video_type", default="")
    p_vp.add_argument("--audience", default="")
    p_vp.add_argument("--style", default="")
    p_vp.add_argument("--script", default="")
    p_vp.add_argument("--platform", default="")
    p_vp.add_argument("--bgm", default="")
    p_vp.add_argument("--budget-usd", dest="budget_usd", type=float)
    p_vp.add_argument("--no-wait", action="store_true")
    p_vp.add_argument("--workers", type=int, default=3)
    p_va = v_sub.add_parser("analyze")
    p_va.add_argument("--materials", nargs="+", required=True)

    p_trae = sub.add_parser("install-trae", help="write/merge Trae MCP config")
    p_trae.add_argument("--apply", action="store_true")

    p_dsh = sub.add_parser("install-dsh", help="write/append dsh cordis patch for the MCP bridge")
    p_dsh.add_argument("--apply", action="store_true")
    p_dsh.add_argument("--profile", default="web", help="dsh profile name (default: web)")

    p_mcp = sub.add_parser("mcp", help="run MCP stdio server")
    _ = p_mcp

    a = ap.parse_args(argv)
    orch = Orchestrator()

    if a.cmd == "doctor":
        _print(orch.doctor())
        return 0
    if a.cmd == "capabilities":
        caps = orch.capabilities()
        if a.domain:
            caps = [c for c in caps if c.get("domain") == a.domain]
        _print({"count": len(caps), "capabilities": caps})
        return 0
    if a.cmd == "agents":
        from .agents import discover
        report = discover(orch.registry)
        _print(report)
        return 0 if report["ok"] else 1
    if a.cmd == "skills":
        data = json.loads((ROOT / "skills.json").read_text(encoding="utf-8"))
        rows, missing = [], []
        for item in data.get("skills", []):
            entry = ROOT / str(item.get("entry") or "")
            ok = entry.is_file()
            rows.append({"name": item.get("name"), "path": item.get("path"),
                         "entry": item.get("entry"), "exists": ok})
            if not ok:
                missing.append(item.get("name"))
        _print({"count": len(rows), "missing": missing, "skills": rows})
        return 0 if not missing else 1
    if a.cmd == "tools":
        tools = [{"id": c.id, "domain": c.domain, "status": c.status,
                  "entrypoint": c.entrypoint} for c in orch.registry.all() if c.executable]
        _print({"count": len(tools), "tools": tools})
        return 0
    if a.cmd == "stealth":
        from .stealth.runner import stealth_fetch, stealth_status_cap
        if a.st_cmd == "status":
            _print(stealth_status_cap({"engine": a.engine}))
            return 0
        report = stealth_fetch(a.url, engine=a.engine, solver=a.solver,
                               headless=not a.headed, profile=a.profile or None,
                               out_dir=a.out or None)
        if a.json:
            Path(a.json).parent.mkdir(parents=True, exist_ok=True)
            Path(a.json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
        _print({k: report[k] for k in ("url", "status", "engine", "rounds", "solver_used",
                                       "cost_usd", "chars", "elapsed_ms", "blocked_reason",
                                       "ledger_path") if k in report})
        return 0 if report["status"] == "OK" else 3
    if a.cmd == "techradar":
        from . import techradar as tr
        from . import techradar_collectors as tc
        if a.tr_cmd in ("init", "check", "stats"):
            report = tr.db_status(a.db or None, create=a.tr_cmd == "init")
            if a.tr_cmd == "stats":
                report = {k: report.get(k) for k in
                          ("db", "exists", "entries", "bytes", "integrity",
                           "schema_version", "tables", "ok")}
            _print(report)
            return 0 if report.get("ok") else 1
        kwargs = {}
        if a.base_url:
            kwargs["base_url"] = a.base_url
        if a.token_url and a.source == "reddit":
            kwargs["token_url"] = a.token_url
        try:
            if a.source == "github":
                result = tc.collect_github(a.query or "agent", a.limit,
                                           tr.resolve_db(a.db or None), **kwargs)
            elif a.source == "github_issues":
                result = tc.collect_github_issues(a.query or "error", a.limit,
                                                  tr.resolve_db(a.db or None), **kwargs)
            elif a.source == "stackoverflow":
                tags = [t.strip() for t in (a.tags or "python").split(",") if t.strip()]
                result = tc.collect_stackoverflow(tags, a.limit,
                                                  tr.resolve_db(a.db or None), **kwargs)
            elif a.source == "reddit":
                result = tc.collect_reddit(a.subreddit, a.limit,
                                           tr.resolve_db(a.db or None), **kwargs)
            else:
                result = tc.collect_folo(a.limit, tr.resolve_db(a.db or None), **kwargs)
        except tc.CollectorError as exc:
            _print({"ok": False, "code": exc.code, "error": str(exc)})
            return 3 if exc.code == "CREDENTIAL_MISSING" else 2
        _print(result.as_dict())
        return 0
    if a.cmd == "plan":
        _print(orch.plan(a.goal, _inputs(a)))
        return 0
    if a.cmd == "run":
        result = orch.run(a.goal, _inputs(a), wait=not a.no_wait, max_workers=a.workers)
        _print(_summary(result) if a.no_wait is False else result)
        return 0 if result.get("status") in ("SUCCEEDED", "PENDING") else 1
    if a.cmd == "status":
        if a.task:
            _print(orch.status_task(a.task))
        elif a.workflow:
            _print(orch.status(a.workflow))
        else:
            _print({"workflows": orch.list_workflows()})
        return 0
    if a.cmd == "resume":
        result = orch.resume(a.workflow, retry_failed=a.retry_failed, max_workers=a.workers)
        _print(result)
        return 0 if result.get("status") == "SUCCEEDED" else 1
    if a.cmd == "pause":
        _print(orch.pause(a.workflow))
        return 0
    if a.cmd == "cancel":
        _print(orch.cancel(a.workflow))
        return 0
    if a.cmd == "approve":
        _print(orch.approve(a.task, note=a.note))
        return 0
    if a.cmd == "license":
        _print(orch.license_report(a.workflow))
        return 0
    if a.cmd == "serve":
        from .webui import serve
        serve(orch.store, host=a.host, port=a.port)
        return 0
    if a.cmd == "models":
        payload = orch.model_status()
        if a.probe:
            payload["probe"] = orch.router.probe()
        _print(payload)
        return 0
    if a.cmd == "plugins":
        pm = orch.plugins
        if a.plug_cmd == "sdk":
            from .plugins import sdk_health
            _print(sdk_health())
            return 0
        if a.plug_cmd == "list":
            _print({"plugins": pm.list(), "conflicts": pm.conflicts()})
        elif a.plug_cmd == "search":
            _print({"query": a.query, "results": pm.search(a.query)})
        elif a.plug_cmd == "health":
            _print(pm.health())
        elif a.plug_cmd == "conflicts":
            _print({"conflicts": pm.conflicts()})
        elif a.plug_cmd == "refresh":
            _print(pm.refresh_metadata(a.ids or None))
        elif a.plug_cmd == "check":
            _print(pm.info(a.plugin_id))
        elif a.plug_cmd == "install":
            _print(pm.install(a.plugin_id, dry_run=not a.no_dry_run,
                              approve=a.approve, allow_permissions=a.allow_permissions))
        elif a.plug_cmd == "uninstall":
            _print(pm.uninstall(a.plugin_id, approve=a.approve))
        elif a.plug_cmd == "update":
            _print(pm.update(a.plugin_id, dry_run=not a.no_dry_run,
                             approve=a.approve, allow_permissions=a.allow_permissions))
        elif a.plug_cmd == "lock":
            _print(pm.lock())
        return 0
    if a.cmd == "video":
        if a.video_cmd == "analyze":
            from .video.materials import analyze_materials, public_shot_catalog
            out = RUNTIME_DIR / "workspaces" / "_analysis"
            res = analyze_materials(a.materials, out / "frames")
            _print({"summary": {"files": len(res["materials"]),
                                "shots": sum(m["shot_count"] for m in res["materials"]),
                                "total_duration": res["total_duration"]},
                    "errors": res["errors"], "catalog": public_shot_catalog(res["materials"])})
            return 0 if res["ok"] else 1
        payload = {k: getattr(a, k) for k in
                   ("duration", "aspect", "width", "height", "fps", "video_type",
                    "audience", "style", "script", "platform", "budget_usd")
                   if getattr(a, k, None) not in (None, "")}
        if a.bgm:
            payload["bgm"] = json.loads(a.bgm)
        result = orch.video_produce(a.materials, a.goal,
                                    wait=not a.no_wait, max_workers=a.workers, **payload)
        if a.no_wait:
            _print(result)
        else:
            _print(_summary(result))
            _print_delivery(result)
        return 0 if result.get("status") == "SUCCEEDED" else 1
    if a.cmd == "install-trae":
        candidate = _trae_config_candidate()
        if not a.apply:
            _print({"candidate": str(candidate),
                    "note": "not applied; re-run with --apply to merge into ~/.trae-cn/mcp.json"})
            return 0
        target = Path.home() / ".trae-cn" / "mcp.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        backup = None
        current = {}
        if target.exists():
            backup = target.with_suffix(f".bak.{int(__import__('time').time())}")
            backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
            try:
                current = json.loads(target.read_text(encoding="utf-8"))
            except Exception:
                current = {}
        cand = json.loads(candidate.read_text(encoding="utf-8"))
        current.setdefault("mcpServers", {}).update(cand.get("mcpServers", {}))
        target.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        _print({"applied": str(target), "backup": str(backup) if backup else None,
                "restart_trae": True})
        return 0
    if a.cmd == "install-dsh":
        _print(install_dsh_patch(profile=a.profile, apply=a.apply))
        return 0
    if a.cmd == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main()
    return 2


def _print_delivery(result: dict) -> None:
    tasks = {t["task_id"]: t for t in result.get("tasks", [])}
    pkg = tasks.get("video_package")
    if not pkg:
        return
    try:
        manifest = json.loads(json.dumps(pkg))
        _print({"delivery_task": manifest["status"],
                "note": "full artifact paths are in the task record; run ksk status --workflow <id>"})
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
