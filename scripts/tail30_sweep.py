# -*- coding: utf-8 -*-
"""尾盘 30 分钟过滤阈值全区间扫描（0.3 ~ 3.0，含「关闭」对照）。

口径：现行基准全部参数（次日开盘买卖、情绪闸门、vol=1.5、end=20261204），仅改 TAIL30_MAX。
输出：reports/tail30_sweep_20261205.json + .md，含累计/回撤/胜率/单笔中位/剔最赚3/10 笔。

用法：python scripts/tail30_sweep.py --values 0.3,0.5,0.8,1.0,1.2,1.5,2.0,2.5,3.0,99
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"


def _cum(rets):
    m = 1.0
    for r in rets:
        m *= 1 + r / 100.0
    return (m - 1) * 100


def run_one(v: float) -> dict:
    from config import v7 as V
    tag = "off" if v >= 99 else str(v).replace(".", "p")
    out = f"research/rebuild/tail30_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end=END)
    parts = cmd.split()
    i = parts.index("--tail30-max")
    parts[i + 1] = f"{v:g}"
    r = subprocess.run(" ".join(parts), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if r.returncode != 0 or not p.exists():
        return {"value": v, "error": (r.stderr or "")[-300:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    med = sorted(t["ret"] for t in d["trades"])[len(rets) // 2]
    return {"value": v, "n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
            "win": round(d["win"], 1), "median": round(med, 2),
            "tail3": round(_cum(rets[3:]), 1), "tail10": round(_cum(rets[10:]), 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--values", default="0.3,0.5,0.8,1.0,1.2,1.5,2.0,2.5,3.0,99")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    vals = [float(x) for x in a.values.split(",")]
    rows = []
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        for res in ex.map(run_one, vals):
            rows.append(res)
            if "error" in res:
                print(f"  {res['value']}: 失败 {res['error'][-120:]}", flush=True)
            else:
                print(f"  tail30={res['value']:g}: n={res['n']} cum={res['cum']:.1f}% "
                      f"mdd={res['mdd']:.2f}% win={res['win']:.1f}% tail3={res['tail3']:.1f}%", flush=True)
    rows = [r for r in rows if "error" not in r]
    rows.sort(key=lambda r: r["value"])
    best = max(rows, key=lambda r: r["cum"]) if rows else None
    base = next((r for r in rows if abs(r["value"] - 0.5) < 1e-9), None)
    out = ROOT / "reports" / "tail30_sweep_20261205.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated_at": "2026-12-05", "baseline_value": 0.5,
                               "rows": rows, "best": best, "baseline": base},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# 尾盘30分钟过滤阈值扫描（TAIL30_MAX 0.3~3.0）", "",
          "> 口径：现行基准全部参数不变（次日开盘买卖 / 情绪闸门 35-85 / vol 1.5 / end=20261204），仅改尾盘过滤阈值。",
          "> 99 = 关闭过滤（对照）。由 scripts/tail30_sweep.py 生成。", "",
          "| TAIL30_MAX | 笔数 | 累计 | 已实现回撤 | 胜率 | 单笔中位 | 剔最赚3笔 | 剔最赚10笔 |",
          "|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        md.append(f"| {r['value']:g} | {r['n']} | {r['cum']:+.1f}% | {r['mdd']:.2f}% | {r['win']:.1f}% | "
                  f"{r['median']:+.2f}% | {r['tail3']:+.1f}% | {r['tail10']:+.1f}% |")
    md += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    (ROOT / "reports" / "tail30_sweep_20261205.md").write_text("\n".join(md), encoding="utf-8")
    print(f"[done] {len(rows)} 档 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
