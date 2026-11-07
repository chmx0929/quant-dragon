# -*- coding: utf-8 -*-
"""可回补的 PIT 行业成分（申万 index_member 的 in_date / out_date）。

为什么需要这个模块
------------------
`ths_member`（同花顺概念成分）实测只有 ts_code/con_code/con_name 三个字段，
传 trade_date 参数被忽略 ⇒ **概念成分的历史无法回补**，只能靠每日快照向前积累。
但「分组」这个维度并不只有同花顺概念一条路：申万 `index_member` 带完整的
in_date / out_date，可一次性重建任意历史时点的行业成分，无需等待。

本模块把这条可回补路径落地为缓存，并提供：
  - members_on(day)：T 日真实可得的行业成分（严格 PIT）
  - current()：当前成分（is_new='Y'），等价「用今天快照看历史」的含前视口径
  - lookahead_stats(days)：量化「当前成分里有多少在历史某日其实不可得」

用法：
  python scripts/pit_members.py --level L1 --refresh      # 回补并缓存
  python scripts/pit_members.py --level L1 --stats        # 输出前视规模
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
EMPTY_DATES = {"", "none", "nan", "nat", "null", "0"}


def _clean(v) -> str:
    s = str(v or "").strip()
    return "" if s.lower() in EMPTY_DATES else s.replace("-", "")[:8]


def _path(level: str) -> Path:
    return CACHE / f"sw_pit_members_{level}.pkl"


def fetch(pro, level: str = "L1") -> dict:
    """一次性回补全历史行业成分；返回 {行业名: [(code, in_date, out_date, is_new)]}。"""
    cls = pro.index_classify(level=level, src="SW2021")
    panel: dict[str, list] = {}
    for _, r in cls.iterrows():
        code = str(r["index_code"])
        name = str(r["industry_name"])
        try:
            m = pro.index_member(index_code=code)
        except Exception as e:  # noqa: BLE001
            print(f"[pit] {name}({code}) 取数失败：{type(e).__name__}: {str(e)[:60]}",
                  file=sys.stderr)
            continue
        if m is None or not len(m):
            panel[name] = []
            continue
        rows = []
        for _, x in m.iterrows():
            rows.append((str(x.get("con_code") or ""), _clean(x.get("in_date")),
                         _clean(x.get("out_date")), str(x.get("is_new") or "")))
        panel[name] = rows
        print(f"[pit] {name}({code}) {len(rows)} 条", flush=True)
    return {"level": level, "panel": panel,
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "source": "index_classify(SW2021) + index_member(in_date/out_date)",
            "n_industries": len(panel),
            "n_records": sum(len(v) for v in panel.values())}


def load(level: str = "L1", pro=None, refresh: bool = False) -> dict:
    p = _path(level)
    if p.exists() and not refresh:
        return pickle.loads(p.read_bytes())
    if pro is None:
        import scripts.backtest_plan_portfolio as B
        pro = B.TX._pro()
    d = fetch(pro, level)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pickle.dumps(d))
    p.with_suffix(".pkl.vintage").write_text(d["fetched_at"], encoding="utf-8")
    print(f"[pit] → {p.relative_to(ROOT)}（{d['n_industries']} 行业 / "
          f"{d['n_records']} 条）", flush=True)
    return d


def members_on(d: dict, day: str) -> dict[str, set[str]]:
    """T 日真实可得成分：in_date <= T 且 (无 out_date 或 T < out_date)。

    同一股票可能多次调入调出，因此逐条判断区间，任一区间覆盖即算在册。
    调出日按「已不在」处理（保守口径）。
    """
    out: dict[str, set[str]] = {}
    for name, rows in d["panel"].items():
        s = set()
        for code, ind, outd, _ in rows:
            if code and ind and ind <= day and (not outd or day < outd):
                s.add(code)
        out[name] = s
    return out


def current(d: dict) -> dict[str, set[str]]:
    """当前成分（is_new='Y'）：等价「拿今天快照去回看历史」的含前视口径。"""
    return {name: {c for c, _i, _o, new in rows if c and new == "Y"}
            for name, rows in d["panel"].items()}


def lookahead_stats(d: dict, days: list[str]) -> dict:
    """量化成分前视：当前成分中，有多少在历史 T 日其实还没调入/已调出。"""
    cur = current(d)
    cur_all = set().union(*cur.values()) if cur else set()
    snap = []
    for day in days:
        pit = members_on(d, day)
        pit_all = set().union(*pit.values()) if pit else set()
        snap.append({"date": day, "n_current": len(cur_all), "n_pit": len(pit_all),
                     "n_lookahead": len(cur_all - pit_all),
                     "pct_lookahead": round(100 * len(cur_all - pit_all) / max(len(cur_all), 1), 2),
                     "n_missing_from_current": len(pit_all - cur_all)})
    return {"level": d["level"], "n_industries": d["n_industries"],
            "n_records": d["n_records"], "source": d["source"],
            "current_universe": len(cur_all), "snapshots": snap}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", choices=("L1", "L2", "L3"), default="L1")
    ap.add_argument("--refresh", action="store_true", help="强制回补（否则用缓存）")
    ap.add_argument("--stats", action="store_true", help="输出成分前视规模统计")
    a = ap.parse_args()
    d = load(a.level, refresh=a.refresh)
    if not a.stats:
        print(json.dumps({k: v for k, v in d.items() if k != "panel"},
                         ensure_ascii=False, indent=2))
        return 0
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date="20240102", end_date="20261106")
    days = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"])
    probes = [days[0]] + [days[i] for i in (60, 120, 240, 360, 480, 600, len(days) - 1)
                          if i < len(days)]
    st = lookahead_stats(d, sorted(set(probes)))
    print(json.dumps(st, ensure_ascii=False, indent=2))
    out = ROOT / "artifacts" / f"sw_pit_lookahead_{a.level}.json"
    out.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
