# -*- coding: utf-8 -*-
"""灾难性止损测试：--stop-loss 10 / 12 / 15（收盘价触发，次日开盘卖）。

口径：现行基准全部参数（主板池、end=20261204、尾盘 0.95、情绪闸门 35/85、次日开盘买卖），仅加止损。
用法：python scripts/stop_loss_test.py
"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"


def run(value: float) -> dict:
    from config import v7 as V
    tag = "none" if value <= 0 else str(value).replace(".", "p")
    out = f"research/rebuild/stop_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end=END).split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ["--stop-loss", f"{value:g}"] + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if r.returncode != 0 or not p.exists():
        return {"value": value, "error": (r.stderr or "")[-300:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr:
            m *= 1 + x / 100.0
        return (m - 1) * 100
    stops = [t for t in d["trades"] if "止损" in str(t.get("why", ""))]
    return {"value": value, "n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
            "win": round(d["win"], 1), "tail3": round(cum(rets[3:]), 1),
            "n_stop": len(stops), "stop_mean": round(sum(t["ret"] for t in stops) / len(stops), 2) if stops else None,
            "by_year": {k: round((v.get("ret_pct") or 0), 1) for k, v in (d.get("by_year") or {}).items()}}


def main() -> int:
    vals = [0.0, 10.0, 12.0, 15.0]
    rows = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(run, vals):
            rows.append(r)
            if "error" in r:
                print(f"  {r['value']}: 失败 {r['error'][-150:]}", flush=True)
            else:
                print(f"  stop={r['value']:g}: n={r['n']} cum={r['cum']:.1f}% mdd={r['mdd']:.2f}% "
                      f"win={r['win']:.1f}% tail3={r['tail3']:.1f}% 止损笔数={r['n_stop']} "
                      f"止损均值={r['stop_mean']}", flush=True)
    rows = [r for r in rows if "error" not in r]
    out = ROOT / "reports" / "stop_loss_20261205.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated_at": "2026-12-05", "rows": rows}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    md = ["# 灾难性止损测试（10% / 12% / 15%）", "",
          "> 口径：现行基准全部参数（主板池、尾盘 0.95、情绪闸门 35/85、次日开盘买卖，end=20261204），仅增加固定止损（收盘价触发 → 次日开盘卖）。",
          "> 由 scripts/stop_loss_test.py 生成。", "",
          "| 止损 | 笔数 | 累计 | 已实现回撤 | 胜率 | 剔最赚3笔 | 触发止损笔数 | 止损笔均值 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        md.append(f"| {'无' if r['value']<=0 else str(r['value'])+'%'} | {r['n']} | {r['cum']:+.1f}% | {r['mdd']:.2f}% | "
                  f"{r['win']:.1f}% | {r['tail3']:+.1f}% | {r['n_stop']} | "
                  f"{('—' if r['stop_mean'] is None else format(r['stop_mean'], '+.2f')+'%')} |")
    md += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    (ROOT / "reports" / "stop_loss_20261205.md").write_text("\n".join(md), encoding="utf-8")
    print("[done]", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
