"""Demo capability plugin: text statistics.

Contract (see _reports/delivery/PLUGIN_SDK.md):
    fn(input_data: dict, ctx) -> dict

The plugin never imports scheduler internals; it only uses ``ctx.output_dir`` and
``ctx.log``.
"""
from __future__ import annotations

import json
import re


def word_count(input_data: dict, ctx) -> dict:
    text = str(input_data.get("text") or "")
    if not text.strip():
        raise ValueError("text is empty")
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    latin_words = len(re.findall(r"[A-Za-z0-9_]+", text))
    lines = text.count("\n") + 1
    tokens = cjk + latin_words + int(max(0, len(text) - cjk) * 0.1)
    result = {
        "schema": "text-stats-v1",
        "chars": len(text),
        "cjk_chars": cjk,
        "latin_words": latin_words,
        "lines": lines,
        "tokens_estimate": tokens,
    }
    out = ctx.output_dir("plugin_text_stats")
    (out / "stats.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    if hasattr(ctx, "log"):
        ctx.log("plugin.word_count", {"chars": len(text)})
    return result
