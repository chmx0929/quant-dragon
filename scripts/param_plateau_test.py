# -*- coding: utf-8 -*-
"""参数平台检验（预注册判据），防止「扫参选单点峰」当成优化。

判据（事先写死，跑完不调整）：
  C1 方向：该参数在 baseline 的两侧各至少 1 步，指标应「同向」——即最优值两侧都劣于它；
  C2 平台：最优值左右各 1 步与最优值的累计收益差 ≤ 15%（相对），视为平台；
  C3 尾部：最优值的「剔最赚 3 笔」收益不低于 baseline；
  C4 一致：最优值不劣于 baseline（累计、回撤、胜率三项至少两项不劣）。
结论：
  PASS  —— C1~C4 全过，可采纳；
  WATCH —— 仅 C1+C4 过（单点峰），记录但不采纳；
  REJECT —— C4 不过。

用法：
  python scripts/param_plateau_test.py --param tail30_max --values 0.3,0.4,0.5,0.6,0.7
  python scripts/param_plateau_test.py --param vol_b --values 1.1,1.2,1.3
  python scripts/param_plateau_test.py --param min_sec_ret5 --values 2,3,4
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"


def run_one(value: float, tag: str) -> dict:
    from config import v7 as V
    cmd = V.as_command(cache=CACHE, out=f"research/rebuild/plateau_{tag}.json", end=END)
    # 用 CLI 覆盖目标参数（as_command 已含全部参数，替换其值）
    key = f"--{tag.replace('_', '-')}"
    parts = cmd.split()
    if key in parts:
        i = parts.index(key)
        parts[i + 1] = f"{value:g}"
    else:
        parts = parts[:-4] + [key, f"{value:g}"] + parts[-4:]
    r = subprocess.run(" ".join(parts), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / f"research/rebuild/plateau_{tag}.json"
    if r.returncode != 0 or not p.exists():
        raise SystemExit(f"[错误] 跑 {tag}={value} 失败：{(r.stderr or '')[-400:]}")
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr:
            m *= 1 + x / 100.0
        return (m - 1) * 100
    return {"value": value, "n": d["n"], "cum": d["cum"], "mdd": d["mdd"], "win": d["win"],
            "tail3": round(cum(rets[3:]), 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--param", required=True, help="参数名（CLI 用连字符）")
    ap.add_argument("--values", required=True, help="逗号分隔的取值，含 baseline")
    ap.add_argument("--baseline", type=float, default=None, help="baseline 值（默认取中位数）")
    a = ap.parse_args()
    vals = [float(x) for x in a.values.split(",")]
    base_val = a.baseline if a.baseline is not None else sorted(vals)[len(vals) // 2]
    tag = a.param.replace("-", "_")
    rows = []
    for v in vals:
        rows.append(run_one(v, tag))
        print(f"  {a.param}={v:g} → n={rows[-1]['n']} cum={rows[-1]['cum']:.1f}% "
              f"mdd={rows[-1]['mdd']:.2f}% win={rows[-1]['win']:.1f}% tail3={rows[-1]['tail3']:.1f}%", flush=True)
    base = next(r for r in rows if r["value"] == base_val)
    best = max(rows, key=lambda r: r["cum"])
    idx = rows.index(best)
    left = rows[idx - 1] if idx > 0 else None
    right = rows[idx + 1] if idx < len(rows) - 1 else None
    c1 = (left is not None and right is not None and best["value"] != a.values.split(",")[0]
          and best["value"] != a.values.split(",")[-1]
          and left["cum"] < best["cum"] and right["cum"] < best["cum"])
    rel = lambda x: (best["cum"] - x["cum"]) / max(abs(best["cum"]), 1e-9)
    c2 = bool(left and right and rel(left) <= 0.15 and rel(right) <= 0.15)
    c3 = best["tail3"] >= base["tail3"]
    better = sum([best["cum"] >= base["cum"], best["mdd"] <= base["mdd"], best["win"] >= base["win"]])
    c4 = better >= 2
    verdict = "PASS" if (c1 and c2 and c3 and c4) else ("WATCH" if (c1 and c4) else "REJECT")
    print("\n== 判据 ==")
    print(f"  baseline {a.param}={base_val:g}: cum={base['cum']:.1f}% mdd={base['mdd']:.2f}% win={base['win']:.1f}% tail3={base['tail3']:.1f}%")
    print(f"  最优     {a.param}={best['value']:g}: cum={best['cum']:.1f}% mdd={best['mdd']:.2f}% win={best['win']:.1f}% tail3={best['tail3']:.1f}%")
    print(f"  C1 两侧同向劣于最优: {c1}")
    print(f"  C2 邻域平台(≤15%):   {c2}")
    print(f"  C3 尾部不劣:         {c3}")
    print(f"  C4 三项中两项不劣:   {c4}（{better}/3）")
    print(f"  ⇒ {verdict}")
    out = ROOT / f"reports/param_plateau_{tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"param": a.param, "baseline": base_val, "rows": rows,
                               "best": best["value"], "criteria": {"C1": c1, "C2": c2, "C3": c3, "C4": c4},
                               "verdict": verdict}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  产物：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
