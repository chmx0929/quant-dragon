"""跟随已归档收盘的本地数据维护。无独立调度、交易决策、飞书投递或信号写入。"""

from __future__ import annotations

from datetime import datetime
import os
import subprocess
import sys

from filelock import FileLock, Timeout

from .roles_archive import snapshot
from .roles_data import ROOT
from .roles_refresh import SH
from .exit_v7 import _atomic_json

OUTPUT = ROOT / "reports" / "roles_maintenance"


def jobs(day):
    return (
        ("check_pit_archive.py", "--date", day),
        ("export_panel_v7.py",),
        ("export_quantbox_rank.py",),
        ("refresh_minutes_daily.py", "--date", day),
        ("refresh_aux_daily.py",),
    )


def paths(day):
    return OUTPUT / f"{day}.json", OUTPUT / f"{day}.log"


def start(day):
    """正式任务在同步后启动一次本地维护，避免全市场分钟分片拖延飞书正文。"""
    if day != datetime.now(SH).strftime("%Y%m%d"):
        raise ValueError("禁止跨日启动维护")
    done, log = paths(day)
    if done.exists():
        return
    OUTPUT.mkdir(exist_ok=True, parents=True)
    with log.open("ab") as stream:
        subprocess.Popen(
            [sys.executable, "-X", "utf8", "-m", "online.p01.roles_maintenance", day],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )


def run(day):
    if day != datetime.now(SH).strftime("%Y%m%d") or not snapshot(day):
        raise ValueError("没有当日正式归档，禁止维护")
    result, _ = paths(day)
    OUTPUT.mkdir(exist_ok=True, parents=True)
    try:
        with FileLock(str(result) + ".lock", timeout=0):
            if result.exists():
                return
            steps = []
            for script, *args in jobs(day):
                if day != datetime.now(SH).strftime("%Y%m%d"):
                    steps.append(dict(script=script, state="跨日停更"))
                    break
                try:
                    process = subprocess.run(
                        [
                            sys.executable,
                            "-X",
                            "utf8",
                            str(ROOT / "scripts" / script),
                            *args,
                        ],
                        cwd=ROOT,
                        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        encoding="utf8",
                        errors="replace",
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    ok = (
                        process.returncode == 0
                        and "WARN" not in process.stdout + process.stderr
                    )
                    steps.append(
                        dict(
                            script=script,
                            state="ok" if ok else "WARN",
                            code=process.returncode,
                        )
                    )
                except OSError as exc:
                    steps.append(
                        dict(script=script, state="WARN", reason=type(exc).__name__)
                    )
                print(steps[-1], flush=True)
            _atomic_json(
                result,
                dict(
                    day=day,
                    steps=steps,
                    completed=datetime.now(SH).isoformat(timespec="seconds"),
                ),
            )
    except Timeout:
        return


if __name__ == "__main__":
    run(sys.argv[1])
