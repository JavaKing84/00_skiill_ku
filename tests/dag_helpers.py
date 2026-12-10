"""Callable helpers used by DAG tests."""
from __future__ import annotations

import time

ATTEMPTS: dict[str, int] = {}


def add(input_data: dict, ctx) -> dict:
    return {"sum": float(input_data["a"]) + float(input_data["b"])}


def slow(input_data: dict, ctx) -> dict:
    time.sleep(float(input_data.get("seconds", 0.2)))
    return {"slept": input_data.get("seconds", 0.2)}


def fail_once(input_data: dict, ctx) -> dict:
    key = input_data.get("key", "default")
    ATTEMPTS[key] = ATTEMPTS.get(key, 0) + 1
    if ATTEMPTS[key] < 2:
        raise RuntimeError("transient failure")
    return {"attempts": ATTEMPTS[key], "ok": True}


def always_fail(input_data: dict, ctx) -> dict:
    raise RuntimeError("permanent failure")


def echo(input_data: dict, ctx) -> dict:
    return {"echo": input_data}
