#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把所有定时任务的运行结果写入飞书「每日信号与运行日志」页签的日志段（最新在上，保留信号段）。

用法：
  python scripts/feishu_runlog_sync.py --task "09:00 选股" --status ok --note "基准日20261202 候选0"
"""
from __future__ import annotations
import argparse, json, sys, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "每日信号与运行日志"
HEAD = ["时间", "任务", "结果", "备注"]


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    ap.add_argument("--status", default="ok")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    from scripts import feishu_merged as fm
    token, tok = fm.cfg_token()
    sid = fm.ensure_tab(token, tok, TAB, index=1)
    rows = fm.read(sid, token, tok)
    logs, sig = fm.split(rows)
    now = datetime.now().strftime("%m-%d %H:%M")
    logs = [r for r in logs if not (len(r) > 1 and str(r[0]).strip() == now and str(r[1]).strip() == a.task)]
    logs = [[now, a.task, a.status, a.note]] + logs[:298]
    ok = fm.write(sid, token, tok, fm.compose(logs, sig))
    print(f"{TAB}: {'ok' if ok else '失败'}（{a.task} {a.status}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
