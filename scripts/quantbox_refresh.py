#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Refresh the current QuantBox panel using the exporter for its snapshot engine."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from filelock import FileLock, Timeout

# ★ 2026-11-27：同样给自己加输出兜底——插件用管道拉起本脚本，cp936 下任何非 GBK
#   字符（⇒/→/全角符号）都会 UnicodeEncodeError 把整轮刷新打死。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except (AttributeError, OSError, ValueError):
        _STREAM_GUARD = False

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "plugin"
STATUS = DATA / "quantbox_refresh_status.json"
LOCK = DATA / "quantbox_refresh.lock"
PY = sys.executable
# ★ 2026-11-27：子进程统一 UTF-8。Windows 下管道默认 cp936，而下游脚本会打印
#   "⇒/→" 等非 GBK 字符 ⇒ UnicodeEncodeError 让整轮刷新失败（实测 local_system rc=1）。
_CHILD_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

# The retired multi-scheme exporter also launched old trading jobs. Never run it here.
V7_STEPS = [("v7_panel", "export_panel_v7.py", 900)]


def write(status: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(6):
        try:
            os.replace(tmp, STATUS)
            return
        except PermissionError as exc:
            # A Windows reader can briefly hold the last complete status open.
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 5:
                raise
            time.sleep(0.025 * (attempt + 1))


def panel_engine() -> str:
    path = DATA / "quantbox_schemes.json"
    if not path.exists():
        # The panel is an independent local view. It never selects the production profile.
        return "v7-local"
    snapshot = json.loads(path.read_text(encoding="utf-8-sig"))
    engine = snapshot.get("engine")
    if engine == "v7-local":
        return engine
    if engine in (None, "legacy") and isinstance(snapshot.get("schemes"), dict):
        raise ValueError("旧版 legacy 看板已归档，保留原快照，不启动历史任务")
    raise ValueError(f"无法识别现有 QuantBox 方案快照，engine={engine!r}")


def refresh(args) -> int:
    status = {"state": "running", "started_at": datetime.now().isoformat(timespec="seconds"),
              "step": "starting", "steps": [], "ok": False}
    try:
        engine = panel_engine()
        status["engine"] = engine
        write(status)
        if args.ack_start:
            print(json.dumps({"started": True, "engine": engine}), flush=True)
        for name, script, timeout in V7_STEPS:
            status["step"] = name
            write(status)
            t0 = time.time()
            try:
                r = subprocess.run([PY, str(ROOT / "scripts" / script)], cwd=ROOT,
                                   env=_CHILD_ENV,
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=timeout)
                ok = r.returncode == 0
                tail = ((r.stdout or "")[-3000:] + (r.stderr or "")[-3000:]).strip()
                status["steps"].append({"name": name, "ok": ok, "seconds": round(time.time() - t0, 1),
                                        "returncode": r.returncode, "tail": tail[-3000:]})
            except subprocess.TimeoutExpired:
                status["steps"].append({"name": name, "ok": False, "seconds": round(time.time() - t0, 1),
                                        "error": f"timeout {timeout}s"})
            write(status)
        ok = all(x.get("ok") for x in status["steps"])
        status["state"] = "done" if ok else "failed"
        status["ok"] = ok
        status["step"] = "done"
        status["finished_at"] = datetime.now().isoformat(timespec="seconds")
        write(status)
        return 0 if ok else 1
    except Exception as e:  # noqa: BLE001
        status["state"] = "failed"
        status["ok"] = False
        status["error"] = f"{type(e).__name__}: {e}"
        status["finished_at"] = datetime.now().isoformat(timespec="seconds")
        write(status)
        if args.ack_start and "engine" not in status:
            print(json.dumps({"error": status["error"]}), flush=True)
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    # Older panel clients may still pass these flags. No such steps run.
    parser.add_argument("--skip-panorama", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--skip-first", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--ack-start", action="store_true", help="Write one JSON startup receipt to stdout.")
    args = parser.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(LOCK), timeout=0):
            return refresh(args)
    except Timeout:
        print(json.dumps({"already_running": True}) if args.ack_start else "refresh already running", flush=True)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
