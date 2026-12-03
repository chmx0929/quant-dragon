# -*- coding: utf-8 -*-
"""持续研究循环：按优先级采样配置 → 回测 → 记录 → 与线上基准比较。

不是定时任务，也不是一次性脚本：循环直到 `--hours` 用完、或出现超过线上基准的配置。
每完成一组立即写 `artifacts/research_loop/leaderboard.jsonl`，进程被杀也能 `--resume` 续跑。

线上基准（干净口径，docs/SYSTEM_COMPARISON.md）：
  A 龙头·c_all3  +69.12% / 回撤 15.00%
  A 龙头·Ridge   +37.57% / 回撤 19.22%

达标条件（严格）：累计 > 69.12% 且回撤 < 15.00% ⇒ 写 STOP，退出。

用法：
  python scripts/research_loop.py --hours 6
  python scripts/research_loop.py --hours 6 --resume
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = "E:/anaconda3/python.exe"
OUT = ROOT / "artifacts" / "research_loop"
OUT.mkdir(parents=True, exist_ok=True)
BOARD = OUT / "leaderboard.jsonl"
STOP = OUT / "STOP"

ONLINE_TOTAL, ONLINE_MDD = 69.12, 15.00


def candidates():
    """按「单变量 → 组合」排序，先跑信息量大的。"""
    base = dict(vol_gate=0.0, window_years=0, top_n=1, risk_penalty=0.0)
    out = [dict(base, tag="baseline")]
    for vg in (1.2, 1.5, 1.8):
        out.append(dict(base, vol_gate=vg, tag=f"vg{vg}"))
    for wy in (2,):
        out.append(dict(base, window_years=wy, tag=f"wy{wy}"))
    for tn in (2, 3):
        out.append(dict(base, top_n=tn, tag=f"top{tn}"))
    for rp in (0.15, 0.3):
        out.append(dict(base, risk_penalty=rp, tag=f"rp{rp}"))
    # 组合：在最有希望的单变量上加一个
    for vg, tn in itertools.product((1.5, 1.8), (2, 3)):
        out.append(dict(base, vol_gate=vg, top_n=tn, tag=f"vg{vg}_top{tn}"))
    for vg, wy in itertools.product((1.5, 1.8), (2,)):
        out.append(dict(base, vol_gate=vg, window_years=wy, tag=f"vg{vg}_wy{wy}"))
    for tn, wy in itertools.product((2, 3), (2,)):
        out.append(dict(base, top_n=tn, window_years=wy, tag=f"top{tn}_wy{wy}"))
    return out


def done_tags():
    tags = set()
    if BOARD.exists():
        for line in BOARD.read_text(encoding="utf-8").splitlines():
            try:
                tags.add(json.loads(line)["tag"])
            except Exception as e:  # noqa: BLE001
                print(f"[loop] 跳过损坏记录：{e}", file=sys.stderr)
    return tags


def run_one(cfg) -> dict:
    # ★ 2026-11-14：机构式 B 已于 2026-11-08 整体移到 research/institutional/，
    #   旧路径 scripts/institutional_model.py 已不存在（subprocess 会以「找不到文件」失败）。
    cmd = [PY, "research/institutional/institutional_model.py",
           "--start", "20220104", "--end", "20261106",
           "--feature-set", "inst", "--screen", "relaxed",
           "--embargo-days", "0", "--fusion", "equal", "--label", "3",
           "--top-n", str(cfg["top_n"]),
           "--ind-cap", "2" if cfg["top_n"] > 1 else "0",
           "--vol-gate", str(cfg["vol_gate"]),
           "--window-years", str(cfg["window_years"]),
           "--risk-penalty", str(cfg["risk_penalty"])]
    t0 = time.time()
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=3600)
    txt = (p.stdout or "") + "\n" + (p.stderr or "")
    m = re.search(r"ens\+noRange\s+(\d+)\s+([\d.]+)%\s+([+-][\d.]+)%\s+([+-][\d.]+)%\s+([+-][\d.]+)%", txt)
    if not m:
        return dict(cfg, ok=False, err=txt[-300:], secs=round(time.time() - t0))
    n, win, mean, total, mdd = m.groups()
    total, mdd = float(total), abs(float(mdd))
    return dict(cfg, ok=True, n=int(n), win=float(win), mean=float(mean),
                total=total, mdd=mdd, calmar=round(total / mdd, 2) if mdd else None,
                secs=round(time.time() - t0))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=6.0)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if not a.resume:
        for f in (BOARD, STOP):
            if f.exists():
                f.unlink()
    deadline = time.time() + a.hours * 3600
    seen = done_tags() if a.resume else set()
    todo = [c for c in candidates() if c["tag"] not in seen]
    print(f"[loop] 待跑 {len(todo)} 组，上限 {a.hours}h，结果 {BOARD.relative_to(ROOT)}", flush=True)
    for i, cfg in enumerate(todo, 1):
        if time.time() > deadline:
            print("[loop] 到时退出", flush=True)
            break
        print(f"[loop] {i}/{len(todo)} {cfg['tag']} ...", flush=True)
        try:
            rec = run_one(cfg)
        except subprocess.TimeoutExpired:
            rec = dict(cfg, ok=False, err="timeout", secs=3600)
        rec["ts"] = datetime.now().isoformat(timespec="seconds")
        with BOARD.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if rec.get("ok"):
            print(f"  → {rec['total']:+.1f}% / mdd {rec['mdd']:.1f}% / "
                  f"calmar {rec['calmar']} / {rec['secs']}s", flush=True)
            if rec["total"] > ONLINE_TOTAL and rec["mdd"] < ONLINE_MDD:
                STOP.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
                print("[loop] ★ 超过线上基准，写 STOP，退出", flush=True)
                break
        else:
            print(f"  → 失败：{rec.get('err','')[-120:]}", flush=True)
    # 输出当前排行榜
    rows = []
    if BOARD.exists():
        for line in BOARD.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except Exception as e:  # noqa: BLE001
                print(f"[loop] 跳过损坏记录：{e}", file=sys.stderr)
    rows = [r for r in rows if r.get("ok")]
    rows.sort(key=lambda r: r["total"], reverse=True)
    print("\n[loop] 当前前 5：")
    for r in rows[:5]:
        print(f"  {r['tag']:18s} {r['total']:+7.1f}% / mdd {r['mdd']:5.1f}% / {r['calmar']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
