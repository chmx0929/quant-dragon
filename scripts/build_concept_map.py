# -*- coding: utf-8 -*-
"""构建「股票 ↔ 同花顺概念指数」双向映射，供题材强度/缺口检测使用。

为什么需要（2026-11-05 用户提问）
  系统题材池靠「当日涨停股的题材标签」聚合，且要求同标签 ≥3 只涨停。
  同花顺标签很细（半导体设备/存储芯片/PCB设备/洁净室/HBM…），
  一个大奖道的涨停被拆到多个子标签后**每个都不达标** ⇒ 整个赛道被漏掉。
  实测：2026-11-05 芯片概念 943 只、均涨 +2.52%、涨停 25 只，但系统 12 个题材池里没有半导体。

  ⇒ 需要一个**不依赖涨停聚合**的维度：直接按概念指数的成分股实时涨跌算强度。

数据
  `pro.ths_member()` 全量只返回 6000 行（313 个指数）——被截断，不能直接用；
  必须逐指数调用。899 个概念指数 × 1 次 ≈ 6~8 分钟，故落缓存并支持增量。

产物
  data/concepts/member_map.pkl
    {"concepts": {code: name}, "members": {concept_code: [stock codes]},
     "stocks": {stock_code: [concept_code, ...]}, "built_at": "..."}

用法
  python scripts/build_concept_map.py            # 增量构建/更新
  python scripts/build_concept_map.py --refresh  # 强制全量重建
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "data" / "concepts" / "member_map.pkl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--sleep", type=float, default=0.1)
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个（调试用）")
    a = ap.parse_args()
    OUT.parent.mkdir(parents=True, exist_ok=True)

    old = {}
    if OUT.exists() and not a.refresh:
        try:
            old = pickle.loads(OUT.read_bytes())
        except Exception:  # noqa: BLE001
            old = {}

    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    idx = pro.ths_index()
    con = idx[idx["type"] == "N"][["ts_code", "name"]]
    if a.limit:
        con = con.head(a.limit)
    concepts = {str(r["ts_code"]): str(r["name"]) for _, r in con.iterrows()}
    members: dict[str, list] = dict(old.get("members") or {})
    todo = [c for c in concepts if c not in members]
    print(f"概念指数 {len(concepts)} 个，已有 {len(members)}，待拉 {len(todo)}", flush=True)
    if not todo:
        print("无需更新")
        return 0

    t0 = time.time()
    for i, code in enumerate(todo, 1):
        try:
            m = pro.ths_member(ts_code=code)
            members[code] = [str(x) for x in m["con_code"].tolist()]
        except Exception as e:  # noqa: BLE001
            print(f"  {code} 失败 {type(e).__name__}", flush=True)
            members[code] = []
        time.sleep(a.sleep)
        if i % 100 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)} 已用 {el:.0f}s 剩余约 {el/i*(len(todo)-i):.0f}s", flush=True)
            _dump(concepts, members)

    _dump(concepts, members)
    n_codes = sum(len(v) for v in members.values())
    print(f"完成 → {OUT}（{len(members)} 个概念 · {n_codes} 条成分关系）")
    return 0


def _dump(concepts: dict, members: dict) -> None:
    stocks: dict[str, list] = {}
    for c, lst in members.items():
        for s in lst:
            stocks.setdefault(s, []).append(c)
    payload = {"concepts": concepts, "members": members, "stocks": stocks,
               "built_at": datetime.now().isoformat(timespec="seconds")}
    OUT.write_bytes(pickle.dumps(payload))


if __name__ == "__main__":
    sys.exit(main())
