#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Full QuantBox refresh: latest data/news + local system picks + all schemes.

This is intentionally slow: it runs daily_panorama (engine.pick, news, ladder,
report), then rebuilds the scheme snapshots and first-limit probabilities.
The HTTP route starts it detached and the UI polls refresh-status.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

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

STEPS = [
    ("local_system", "daily_panorama.py", 1800),
    ("schemes", "export_quantbox_all.py", 900),
    ("first_limit", "export_quantbox_first_limit.py", 900),
    ("health", "export_quantbox_health.py", 120),
]


def write(status: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATUS)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main() -> int:
    skip_panorama = "--skip-panorama" in sys.argv
    skip_first = "--skip-first" in sys.argv
    DATA.mkdir(parents=True, exist_ok=True)
    if LOCK.exists():
        try:
            old = json.loads(LOCK.read_text(encoding="utf-8"))
            if alive(int(old.get("pid", 0))) and time.time() - float(old.get("started", 0)) < 7200:
                print("refresh already running", old.get("pid"))
                return 3
        except Exception:  # noqa: BLE001
            LOCK.unlink(missing_ok=True)
        LOCK.unlink(missing_ok=True)
    LOCK.write_text(json.dumps({"pid": os.getpid(), "started": time.time()}), encoding="utf-8")
    status = {"state": "running", "started_at": datetime.now().isoformat(timespec="seconds"),
              "step": "starting", "steps": [], "ok": False}
    write(status)
    overall = True
    try:
        for name, script, timeout in STEPS:
            if (skip_panorama and name == "local_system") or (skip_first and name == "first_limit"):
                status["steps"].append({"name": name, "ok": True, "skipped": True})
                write(status)
                continue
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
                if not ok:
                    overall = False
                status["steps"].append({"name": name, "ok": ok, "seconds": round(time.time() - t0, 1),
                                        "returncode": r.returncode, "tail": tail[-3000:]})
            except subprocess.TimeoutExpired:
                overall = False
                status["steps"].append({"name": name, "ok": False, "seconds": round(time.time() - t0, 1),
                                        "error": f"timeout {timeout}s"})
            write(status)
        # local_system failure should be explicit but still let snapshots report staleness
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
        return 1
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
