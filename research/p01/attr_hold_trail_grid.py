"""max_hold × trail_give 二维加密扫描。

背景：现行 P01 生效值 (max_hold=3, trail_give=5) 只在 {0,3,6}×{0,5,10} 的 9 格里
被选过，而 hold=3 在既有记录里是「孤峰」而非平台。若加密后仍是尖峰，说明
+8221% 里有一半是网格伪影；若是平台，则这两个参数可以放心冻结。

用法：
  python -m research.p01.attr_hold_trail_grid --cells 3:5          # 单格（探针/复现）
  python -m research.p01.attr_hold_trail_grid --cells all
  python -m research.p01.attr_hold_trail_grid --shard 0/4          # 4 分片并行
  python -m research.p01.attr_hold_trail_grid --summarize          # 汇总已产出的格
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SUMMARY = ROOT / "reports/v7_factorial/union_summary.json"
OUT = ROOT / "reports/v7_hold_trail"
BASE = ROOT / "reports/v7_base_latest.json"

# 加密范围：hold 在孤峰两侧各取 2 格；trail 覆盖关闭(0)、孤峰邻域与「≥8 等于不存在」的边界。
HOLDS = (2, 3, 4, 5, 6)
TRAILS = (0, 3, 4, 5, 6, 7)


def selected():
    """现行基准的买/卖因子组合（与 v7_base_latest.json 同源）。"""
    from research.rebuild import v7_frontier as study
    return study.read(SUMMARY)["selected"]["unrestricted_net"]


def cells():
    return [(h, t) for h, t in itertools.product(HOLDS, TRAILS)]


def path_of(h, t):
    return OUT / f"h{h}_t{t}.json"


def run_one(h, t):
    """跑一格。已存在则跳过，保证断点续跑不重复计算。"""
    out = path_of(h, t)
    if out.exists():
        return ("skip", h, t)
    from research.rebuild import verify_factorial_direct as direct
    w = selected()
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        direct.run(w["buy"], w["sell"], out, warmup_mode="legacy",
                   risk_index=w["risk_index"],
                   risk_override={"max_hold": h, "trail_give": t})
    except Exception:
        return ("fail", h, t, traceback.format_exc(limit=3))
    return ("ok", h, t)


def read_metrics(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return dict(n=d["n"], gross=d["cum"], net=d["net_cum"], mdd=d["mdd"],
                win=d["win"], mean=d.get("mean"), trades=d["trades"],
                risk=(d.get("meta") or {}).get("factorial_pair", {}).get("risk"))


def _ret(r):
    return r["ret"]


def summarize():
    """输出网格表，并与基准逐格对比笔数/净值/回撤。"""
    base = read_metrics(BASE)
    base_keys = {(t["d"], t["c"]) for t in base["trades"]}
    rows, missing = [], []
    for h, t in cells():
        p = path_of(h, t)
        if not p.exists():
            missing.append(f"{h}:{t}")
            continue
        m = read_metrics(p)
        keys = {(x["d"], x["c"]) for x in m["trades"]}
        rows.append(dict(hold=h, trail=t, n=m["n"], gross=m["gross"], net=m["net"],
                         mdd=m["mdd"], win=m["win"], mean=m["mean"],
                         diff_lots=len(keys ^ base_keys),
                         same_as_base=(keys == base_keys and abs(m["net"] - base["net"]) < 1e-6)))
    if not rows:
        print("没有可用产物。")
        return

    print(f"基准：n={base['n']} 毛 {base['gross']:+.2f}% 净 {base['net']:+.2f}% "
          f"已实现回撤 {base['mdd']:.2f}% 胜率 {base['win']:.2f}%")
    print()
    head = f"{'hold':>4} {'trail':>5} {'笔数':>5} {'毛累计':>12} {'净累计':>12} {'回撤':>7} {'胜率':>7} {'差异笔':>6}"
    print(head)
    print("-" * len(head))
    for r in sorted(rows, key=lambda r: (r["hold"], r["trail"])):
        print(f"{r['hold']:>4} {r['trail']:>5} {r['n']:>5} {r['gross']:>11.2f}% "
              f"{r['net']:>11.2f}% {r['mdd']:>6.2f}% {r['win']:>6.2f}% {r['diff_lots']:>6}")
    if missing:
        print(f"\n未跑：{len(missing)} 格 -> {', '.join(missing)}")

    # 峰值判定：把 hold 维与 trail 维分别取边际最优/邻域衰减，判断是平台还是尖峰。
    print("\n=== 邻域稳定性（以净累计为准） ===")
    by_hold = {}
    for r in rows:
        by_hold.setdefault(r["hold"], []).append(r["net"])
    for h in sorted(by_hold):
        v = by_hold[h]
        print(f"  hold={h}: 中位 {sorted(v)[len(v)//2]:+10.2f}%  最优 {max(v):+10.2f}%  "
              f"最差 {min(v):+10.2f}%  (n={len(v)})")
    by_trail = {}
    for r in rows:
        by_trail.setdefault(r["trail"], []).append(r["net"])
    for t in sorted(by_trail):
        v = by_trail[t]
        print(f"  trail={t}: 中位 {sorted(v)[len(v)//2]:+10.2f}%  最优 {max(v):+10.2f}%  "
              f"最差 {min(v):+10.2f}%  (n={len(v)})")

    OUT.mkdir(parents=True, exist_ok=True)
    payload = dict(base={k: base[k] for k in ("n", "gross", "net", "mdd", "win")},
                   cells=rows, missing=missing)
    (OUT / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(f"\n已写 {OUT / 'summary.json'}")


def parse_cells(spec):
    if spec == "all":
        return cells()
    out = []
    for chunk in spec.split(","):
        h, t = chunk.strip().split(":")
        out.append((int(h), int(t)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cells", default=None, help="'all' 或 'h:t,h:t'")
    ap.add_argument("--shard", default=None, help="'i/n' 取第 i 片（从 0 起）")
    ap.add_argument("--summarize", action="store_true")
    args = ap.parse_args()

    if args.summarize:
        summarize()
        return 0
    if args.cells:
        targets = parse_cells(args.cells)
    elif args.shard:
        i, n = map(int, args.shard.split("/"))
        targets = [c for k, c in enumerate(cells()) if k % n == i]
    else:
        ap.error("需要 --cells / --shard / --summarize 之一")

    failures = 0
    for h, t in targets:
        res = run_one(h, t)
        if res[0] == "fail":
            failures += 1
            print(f"[FAIL] {h}:{t}", flush=True)
            print(res[3], flush=True)
        else:
            print(f"[{res[0].upper()}] {h}:{t}", flush=True)
    print(f"完成 {len(targets)} 格，失败 {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
