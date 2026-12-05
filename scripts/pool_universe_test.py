# -*- coding: utf-8 -*-
"""验证：选股池放宽到「主板+创业板+科创板（只排除 ST 与北交所）」是否仍适用。

四组对照（其余参数全部=现行基准，end=20261204，tail30=0.95）：
  A 现行池（主板）= 基准
  B 现行池 + 关闭尾盘过滤（隔离该规则）
  C 扩池（含 300/301/688/689，排除北交所）+ 尾盘过滤（缓存/本地补齐）
  D 扩池 + 关闭尾盘过滤

用法：python scripts/pool_universe_test.py
"""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"


def run(tag: str, extra: list[str]) -> dict:
    from config import v7 as V
    out = f"research/rebuild/pool_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end=END).split()
    # 去掉 --out 后追加实验参数
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if r.returncode != 0 or not p.exists():
        raise SystemExit(f"[错误] {tag} 失败：{(r.stderr or '')[-400:]}")
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr:
            m *= 1 + x / 100.0
        return (m - 1) * 100
    return {"tag": tag, "n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
            "win": round(d["win"], 1), "tail3": round(cum(rets[3:]), 1),
            "by_year": {k: round((v.get("ret_pct") or 0), 1) for k, v in (d.get("by_year") or {}).items()},
            "universe": (d.get("universe") or {}).get("exclude_prefix")}


def main() -> int:
    groups = [
        ("A_current", []),
        ("B_current_notail", ["--tail30-max", "-1"]),
        ("C_all_notail", ["--tail30-max", "-1", "--exclude-kcb", "0", "--exclude-cyb", "0"]),
        ("C_all_tail", ["--exclude-kcb", "0", "--exclude-cyb", "0", "--tail30-local", "1"]),
    ]
    rows = []
    for tag, extra in groups:
        r = run(tag, extra)
        rows.append(r)
        print(f"  {tag}: n={r['n']} cum={r['cum']:.1f}% mdd={r['mdd']:.2f}% win={r['win']:.1f}% "
              f"tail3={r['tail3']:.1f}% | 排除前缀 {r['universe']}", flush=True)
    base = rows[0]
    out = ROOT / "reports" / "pool_universe_20261205.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"generated_at": "2026-12-05", "baseline": base, "rows": rows},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# 选股池放宽测试：加入创业板/科创板（只排除 ST 与北交所）", "",
          "> 口径：现行基准全部参数（end=20261204、尾盘 0.95、情绪闸门、次日开盘买卖），仅改股票池与尾盘过滤开关。",
          "> 由 scripts/pool_universe_test.py 生成。", "",
          "| 组 | 股票池 | 尾盘过滤 | 笔数 | 累计 | 已实现回撤 | 胜率 | 剔最赚3笔 |",
          "|---|---|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        pool = "主板" if r["tag"].startswith(("A_", "B_")) else "主板+创业+科创（排除北交所）"
        tail = "关闭" if "notail" in r["tag"] else "0.95"
        md.append(f"| {r['tag']} | {pool} | {tail} | {r['n']} | {r['cum']:+.1f}% | {r['mdd']:.2f}% | {r['win']:.1f}% | {r['tail3']:+.1f}% |")
    md += ["", "## 分年（复利）", "", "| 组 | 2022 | 2023 | 2024 | 2025 | 2026 |", "|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        y = r["by_year"]
        md.append(f"| {r['tag']} | {y.get('2022','')} | {y.get('2023','')} | {y.get('2024','')} | {y.get('2025','')} | {y.get('2026','')} |")
    md += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    (ROOT / "reports" / "pool_universe_20261205.md").write_text("\n".join(md), encoding="utf-8")
    print("[done]", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
