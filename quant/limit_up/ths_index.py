# -*- coding: utf-8 -*-
"""同花顺题材指数定位与成分股查询（从 zhongjun_scan 拆出，供多处复用）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))


def find_ths_index(pro, keyword: str) -> list[tuple[str, str, int]]:
    """模糊匹配同花顺题材指数。返回 [(ts_code, name, count), ...]。

    选择策略（按优先级）
    -------------------
    1. 精确同名优先
    2. **指数代码段优先级**：885/886/881 段 = 同花顺概念指数（最贴近题材炒作口径）
       700 段 = 申万/中信行业指数（口径偏宽）
    3. 名字长度最接近关键词（避免匹配到"N(A股)""II""Ⅲ"这类细分变体）
    4. 成员数适中优先（**避免 200+ 的巨宽指数**，否则会混入无关个股）
    """
    try:
        df = pro.ths_index()
    except Exception as e:  # noqa: BLE001
        print(f"[zhongjun] ths_index 失败: {e}", file=sys.stderr)
        return []
    df = df.copy()
    df["count"] = df["count"].fillna(0).astype(float)
    hit = df[df["name"].astype(str).str.contains(keyword, na=False)]
    hit = hit[hit["type"].isin(["N", "I", "TH", "S"])]
    if not len(hit):
        return []

    def _seg_rank(code: str) -> int:
        """概念指数段优先：88x/86x 段 = 同花顺概念，最贴近题材口径。"""
        p = code[:3]
        if p in ("885", "886", "881", "884"):
            return 0
        if p in ("700", "861", "862", "863"):
            return 2
        return 1

    def _rank(r):
        name = str(r["name"])
        code = str(r["ts_code"])
        cnt = float(r["count"])
        exact = 0 if name == keyword else 1
        seg = _seg_rank(code)
        short = abs(len(name) - len(keyword))
        # 成员数 > 250 视为过宽，降权（否则会混入无关个股）
        too_wide = 1 if cnt > 250 else 0
        return (exact, seg, too_wide, short, -cnt)

    rows = [r for _, r in hit.iterrows()]
    rows.sort(key=_rank)
    return [(str(r["ts_code"]), str(r["name"]), int(r["count"])) for r in rows[:6]]


def members_of(pro, ths_code: str) -> list[str]:
    try:
        df = pro.ths_member(ts_code=ths_code)
        return [str(c) for c in df["con_code"]] if len(df) else []
    except Exception as e:  # noqa: BLE001
        print(f"[zhongjun] ths_member({ths_code}) 失败: {e}", file=sys.stderr)
        return []
