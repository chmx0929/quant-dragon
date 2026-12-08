#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把定时任务运行结果写入飞书「运行日志」页签（最新在上，仅保留最近 7 天）。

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

TAB = "运行日志"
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
    sid = fm.ensure_tab(token, tok, TAB, index=4)
    rows = fm.read(sid, token, tok, ncol=4)
    logs = [r for r in rows if r and any(str(x).strip() for x in r)]
    if logs and str(logs[0][0]).strip() == "时间":
        logs = logs[1:]
    now = datetime.now().strftime("%m-%d %H:%M")
    logs = [r for r in logs if not (len(r) > 1 and str(r[0]).strip() == now and str(r[1]).strip() == a.task)]
    logs = [[now, a.task, a.status, a.note]] + logs
    # 只保留最近 7 个自然日（含今天）
    from datetime import timedelta
    today = datetime.now().date()
    kept = []
    for r in logs:
        stamp = str(r[0]).strip()[:5]
        try:
            d = datetime.strptime(f"{today.year}-" + stamp, "%Y-%m-%d").date()
            if d > today + timedelta(days=1):
                d = d.replace(year=today.year - 1)
        except ValueError:
            continue
        if d >= today - timedelta(days=6):
            kept.append(r)
    ok = fm.write(sid, token, tok, [["时间", "任务", "结果", "备注"]] + kept[:300], ncol=4, nrow=400)
    print(f"{TAB}: {'ok' if ok else '失败'}（{a.task} {a.status}，保留 {len(kept)} 条）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
