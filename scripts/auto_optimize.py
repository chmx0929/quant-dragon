# -*- coding: utf-8 -*-
"""自迭代策略优化器 —— 自动跑批量配置、多窗口评估、台账记录、排行榜。

为什么需要它
  手工每次试 1–2 个配置，既慢又容易在样本内"挑到好看的结果"。本脚本把流程固化：
    采样配置 → 跑 IS/OOS 两窗口 → 写台账 → 排名 → 只保留「两窗口同向且 OOS 有增量」的配置。

反过拟合的硬约束（这是本脚本存在的意义，不是可选项）
  ① **两窗口**：IS(20240102–20250630) / OOS(20250701–20261027)，同一配置各跑一次。
  ② **晋级条件**：IS 与 OOS 的 CAGR 同号、OOS CAGR > 基线 OOS(CAGR)、OOS Calmar ≥ 基线。
  ③ **多重检验提示**：台账记录 trial 总数 K；排名第一的 IS 值会随 K 膨胀，
     故结论只认 OOS，且 K 越大越保守（输出里附 Bonferroni 风格的说明）。
  ④ **台账不去重覆盖**：同一配置重复跑会追加记录并标注 repeat，便于发现不稳定。

用法
  python scripts/auto_optimize.py --batch 10 --seed 1        # 跑 10 个随机配置
  python scripts/auto_optimize.py --list-space               # 看搜索空间
  python scripts/auto_optimize.py --report                   # 看历史排行榜

台账：data/optimize/trials.jsonl（追加写，字段见 _record）
"""
from __future__ import annotations

import argparse
import itertools
import json
import random
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "data" / "optimize" / "trials.jsonl"
PY = sys.executable
SCRIPT = str(ROOT / "scripts" / "backtest_plan_portfolio.py")

IS = ("20240102", "20250630")
OOS = ("20250701", "20261027")
BASE = {"oos_cagr": 11.88, "oos_dd": 22.92, "is_cagr": 15.74}

# 搜索空间（离散、可枚举；每批随机采样，避免只沿一条线走）
SPACE = {
    "selector": ["small", "calm", "small_pos", "conc_trim:0.10"],
    "per_theme": [1, 2],
    "plan_per_theme": [1, 2],
    "entry": ["open", "zone"],
    "max_new_per_day": [0, 3],
    "geom": ["6.0:12.0:120", "6.0:6.0:60", "4.0:8.0:60", "8.0:12.0:120"],
    "flags": [[], ["--shape-boost"], ["--no-recent-limit3"]],
}

LINE = re.compile(
    r"收益\s+([+-][\d.]+)%.*?CAGR\s*([+-][\d.]+)%.*?回撤\s*([\d.]+)%.*?"
    r"交易\s+(\d+)\s+胜率\s*([\d.]+)%.*?单笔均([+-][\d.]+)%")


def _run(cfg: dict, win: tuple[str, str], timeout: int = 900) -> dict | None:
    cmd = [PY, SCRIPT, "--start", win[0], "--end", win[1],
           "--selector", cfg["selector"], "--geom", cfg["geom"],
           "--per-theme", str(cfg["per_theme"]),
           "--plan-per-theme", str(cfg["plan_per_theme"]),
           "--entry", cfg["entry"]]
    if cfg["max_new_per_day"]:
        cmd += ["--max-new-per-day", str(cfg["max_new_per_day"])]
    cmd += cfg["flags"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                             errors="ignore", timeout=timeout, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return None
    # ★ 实测：`[geom]` 结果行写的是 **stderr**（stdout 为空），两路都要搜
    m = LINE.search((out.stdout or "") + "\n" + (out.stderr or ""))
    if not m:
        return None
    return {"ret": float(m.group(1)), "cagr": float(m.group(2)),
            "dd": float(m.group(3)), "trades": int(m.group(4)),
            "win": float(m.group(5)), "avg": float(m.group(6))}


def _record(cfg: dict, is_m: dict, oos_m: dict, tag: str) -> dict:
    calmar = oos_m["cagr"] / oos_m["dd"] if oos_m["dd"] else 0.0
    ok = (is_m["cagr"] * oos_m["cagr"] > 0
          and oos_m["cagr"] > BASE["oos_cagr"]
          and calmar >= (BASE["oos_cagr"] / BASE["oos_dd"]))
    rec = {"ts": datetime.now().isoformat(timespec="seconds"), "tag": tag,
           "cfg": cfg, "is": is_m, "oos": oos_m,
           "oos_calmar": round(calmar, 3), "upgrade": bool(ok)}
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def _sample(n: int, seed: int) -> list[dict]:
    rnd = random.Random(seed)
    keys = list(SPACE)
    seen, out = set(), []
    guard = 0
    while len(out) < n and guard < n * 60:
        guard += 1
        cfg = {k: rnd.choice(SPACE[k]) for k in keys}
        sig = json.dumps(cfg, sort_keys=True, ensure_ascii=False)
        if sig in seen:
            continue
        seen.add(sig)
        out.append(cfg)
    return out


def _report() -> int:
    if not LEDGER.exists():
        print("台账为空，先跑 --batch")
        return 0
    recs = [json.loads(l) for l in LEDGER.read_text(encoding="utf-8").splitlines() if l.strip()]
    K = len(recs)
    print(f"台账 {K} 条试验  （多重检验：K={K} ⇒ 排名第一的 IS 值至少膨胀 "
          f"约 {1.0 + 0.5 * (K ** 0.5):.1f} 倍，只看 OOS）\n")
    up = [r for r in recs if r["upgrade"]]
    print(f"通过晋级（IS/OOS 同向 且 OOS CAGR>{BASE['oos_cagr']}% 且 OOS Calmar≥基线）：{len(up)} 条")
    for r in sorted(recs, key=lambda x: -x["oos_calmar"])[:10]:
        c = r["cfg"]
        print(f"  {'★' if r['upgrade'] else ' '} OOS {r['oos']['cagr']:+6.2f}% "
              f"DD {r['oos']['dd']:5.2f}% Calmar {r['oos_calmar']:5.2f} | "
              f"IS {r['is']['cagr']:+6.2f}% | "
              f"{c['selector']} pt{c['per_theme']}/{c['plan_per_theme']} "
              f"{c['entry']} n/c{c['max_new_per_day']} {c['geom']} {','.join(c['flags']) or '-'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=0, help="本批随机配置数")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--tag", default="manual")
    ap.add_argument("--list-space", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.list_space:
        for k, v in SPACE.items():
            print(f"{k:16s} {v}")
        return 0
    if a.report:
        return _report()
    if not a.batch:
        ap.print_help()
        return 0

    cfgs = _sample(a.batch, a.seed)
    print(f"本批 {len(cfgs)} 个配置（seed={a.seed}），每个跑 IS+OOS 两窗口\n")
    for i, cfg in enumerate(cfgs, 1):
        print(f"[{i}/{len(cfgs)}] {cfg['selector']} pt{cfg['per_theme']} "
              f"{cfg['entry']} {cfg['geom']} {cfg['flags'] or ''}", flush=True)
        is_m = _run(cfg, IS)
        if not is_m:
            print("   IS 失败，跳过")
            continue
        oos_m = _run(cfg, OOS)
        if not oos_m:
            print("   OOS 失败，跳过")
            continue
        rec = _record(cfg, is_m, oos_m, a.tag)
        flag = "★晋级" if rec["upgrade"] else ""
        print(f"   IS {is_m['cagr']:+6.2f}% / OOS {oos_m['cagr']:+6.2f}% "
              f"(DD {oos_m['dd']:.2f}%, Calmar {rec['oos_calmar']:.2f}) {flag}", flush=True)
    print()
    return _report()


if __name__ == "__main__":
    sys.exit(main())
