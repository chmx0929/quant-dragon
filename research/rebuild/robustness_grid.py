#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多参数联合扰动：随机采样参数组合，跑回测，统计收益/回撤分布。"""
from __future__ import annotations
import json, itertools, random, subprocess, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
PY = sys.executable
SCRIPT = ROOT / "research" / "rebuild" / "topdown_v9.py"
OUTDIR = ROOT / "research" / "rebuild" / "rob"
OUT = ROOT / "research" / "rebuild" / "robustness.json"

BASE = ["--types", "B", "--pct-max", "99", "--stop-loss", "0",
        "--align-mode", "1", "--concept-mode", "1",
        "--max-pos", "1", "--max-mv", "80000000000"]


def run(cfg: dict, idx: int) -> dict:
    out = OUTDIR / f"r{idx:02d}.json"
    cmd = [PY, str(SCRIPT), "--pct-b", str(cfg["pct_b"]), "--vol-b", str(cfg["vol_b"]),
           "--entry-ma28", str(cfg["entry_ma28"]), "--concept-pool", cfg["pool"],
           "--rank", cfg["rank"], "--sector-rank", cfg["sector_rank"],
           "--out", str(out)] + BASE
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900,
                       env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    if r.returncode != 0 or not out.exists():
        return {**cfg, "error": (r.stderr or "")[-200:]}
    d = json.loads(out.read_text(encoding="utf-8").replace("NaN", "null"))
    return {**cfg, "n": d["n"], "cum": d["cum"], "mdd": d["mdd"], "win": d["win"]}


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261201)
    configs = [dict(pct_b=6.0, vol_b=1.2, entry_ma28=1, pool="ge50", rank="sector", sector_rank="ret5")]
    for _ in range(23):
        configs.append(dict(
            pct_b=round(rng.uniform(4.5, 7.5), 1),
            vol_b=round(rng.uniform(1.0, 1.6), 1),
            entry_ma28=rng.choice([0, 1]),
            pool=rng.choice(["ge50", "all"]),
            rank=rng.choice(["sector", "gain"]),
            sector_rank=rng.choice(["ret5", "trend"]),
        ))
    rows = []
    for i, cfg in enumerate(configs):
        r = run(cfg, i)
        rows.append(r)
        print(f"[{i+1}/{len(configs)}] {cfg} -> n={r.get('n')} cum={r.get('cum')} mdd={r.get('mdd')}", flush=True)
        OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    good = [r for r in rows if r.get("cum") is not None]
    import statistics as st
    cums = [r["cum"] for r in good]; mdds = [r["mdd"] for r in good]
    summary = {
        "runs": len(good),
        "cum_median": round(st.median(cums), 1),
        "cum_min": round(min(cums), 1),
        "cum_max": round(max(cums), 1),
        "cum_p25": round(float(__import__("numpy").percentile(cums, 25)), 1),
        "cum_p75": round(float(__import__("numpy").percentile(cums, 75)), 1),
        "pos_ratio": round(sum(1 for c in cums if c > 0) / len(cums) * 100, 1),
        "mdd_median": round(st.median(mdds), 1),
        "baseline": good[0],
    }
    OUT.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
