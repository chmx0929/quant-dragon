#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建「全市场 股票→同花顺概念」映射（2026-11-16）。

为什么
----
现有题材池只有 ~12 个（舆情 + 涨停梯队），而市场有 700+ 同花顺概念。
本脚本把 `ths_index`（全部概念）逐个 `ths_member` 拉成分，反转成 {股票: [概念...]}，
作为「市场题材层」的基础数据；后续用于：① 给每只票标注它属于哪些市场题材；
② 按热度（涨停家数/概念涨幅）从全市场挑题材，而不是只靠舆情命中的 12 个。

注意：`ths_member` 只有**当前**成分、无 in/out_date（项目已知前视问题），
所以本映射只能用于**当天**的题材标注/研究，不能直接用于历史回测。

输出
----
- data/theme_map/ths_members_<date>.pkl   {概念代码: {"name":..., "members":[...]}}
- data/theme_map/stock_themes_<date>.json {股票代码: [概念名...]}
- 控制台打印覆盖率；断点续传（已拉到的概念不重复请求）。
"""
from __future__ import annotations

import json
import pickle
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "data" / "theme_map"


def main(limit: int | None = None, sleep: float = 0.12):
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    today = datetime.now().strftime("%Y%m%d")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = OUT_DIR / ("ths_members_" + today + ".pkl")
    cache = {}
    if cache_path.exists():
        cache = pickle.loads(cache_path.read_bytes())
        print("断点续传：已有", len(cache), "个概念")
    idx = pro.ths_index()
    if idx is None or not len(idx):
        print("ths_index 返回空", file=sys.stderr)
        return 2
    rows = []
    for _, r in idx.iterrows():
        code = str(r.get("ts_code") or "")
        name = str(r.get("name") or "")
        typ = str(r.get("type") or "")
        if code:
            rows.append((code, name, typ))
    # 只要 A 股概念/行业（type N=概念 I=行业），去掉指数样本类
    # 只保留概念(N)与行业(I)；样本指数(S，如上证50/中证500)不是题材
    rows = [x for x in rows if x[2] in ("N", "I")]
    print("概念/行业总数:", len(rows))
    if limit:
        rows = rows[:limit]
    todo = [x for x in rows if x[0] not in cache]
    print("需拉取:", len(todo), "（已完成", len(rows) - len(todo), "）")
    fails = 0
    for i, (code, name, typ) in enumerate(todo, 1):
        try:
            df = pro.ths_member(ts_code=code)
            members = sorted({str(c) for c in (df["con_code"].tolist() if df is not None and len(df) else [])})
            cache[code] = {"name": name, "type": typ, "members": members}
        except Exception as e:  # noqa: BLE001
            fails += 1
            print("[ths_member]", code, name, type(e).__name__, str(e)[:60], file=sys.stderr)
        if i % 50 == 0:
            cache_path.write_bytes(pickle.dumps(cache))
            print("  进度", i, "/", len(todo), "失败", fails, flush=True)
        time.sleep(sleep)
    cache_path.write_bytes(pickle.dumps(cache))
    # 反转成 股票 -> 概念名
    stock: dict[str, list[str]] = {}
    for code, v in cache.items():
        for c in v.get("members") or []:
            stock.setdefault(c, []).append(v.get("name") or code)
    out = {c: sorted(set(v)) for c, v in stock.items()}
    p2 = OUT_DIR / ("stock_themes_" + today + ".json")
    p2.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    n_con = len(cache)
    n_stock = len(out)
    avg = (sum(len(v) for v in out.values()) / n_stock) if n_stock else 0
    print("概念数", n_con, "覆盖股票数", n_stock, "平均概念数", round(avg, 1))
    print("输出:", cache_path, p2)
    return 0


if __name__ == "__main__":
    lim = int(sys.argv[1]) if len(sys.argv) > 1 else None
    raise SystemExit(main(limit=lim))