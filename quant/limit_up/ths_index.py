# -*- coding: utf-8 -*-
"""同花顺题材指数定位与成分股查询（从 zhongjun_scan 拆出，供多处复用）。

★ 2026-10-13 修复（P0）：原 `find_ths_index` **不区分交易所**，
  导致**港股 / 美股指数被用来判断 A 股板块阶段**。实测受害：

  | 题材 | 原命中 | 交易所 | 问题 |
  |---|---|---|---|
  | 电气设备 | `871011.TI`（31 只） | **HK** | 且已停更于 2026-07-24 ⇒ 静默作废 |
  | 电子商务 | `875122.TI`（27 只） | **HK** | **A 股根本没有任何同名指数** ⇒ 用港股判 A 股 |

  根因：`exact`（精确同名）排第一，而海外指数恰好有精确同名（A 股只有 "电气设备(A股)" 这种带后缀的）
  ⇒ 海外候选击败 A 股候选。修法见 `quant/ths_concept/`（只取 A 股 + 官方 type + 实测段位优先序
  + **新鲜度硬闸门**）。旧实现完整保留为 `find_ths_index_legacy` 以便复现与 A/B 对比（纪律 11/19）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))


def find_ths_index(pro, keyword: str, date: str | None = None, *,
                   market: str = "A", require_fresh: bool | None = None,
                   max_age_days: int | None = None) -> list[tuple[str, str, int]]:
    """定位同花顺题材指数。返回 [(ts_code, name, count), ...]（**首个即采用**）。

    参数
    ----
    date : 若给出，则启用**新鲜度闸门**（指数最新交易日须 ≥ 该日 − `max_age_days`），
           停更指数会被剔除；不给出时只做市场/类型/段位过滤（向后兼容旧调用）。
    market : 默认 "A"（只取 A 股指数）。传 "" 可关闭过滤（仅排障用）。
    require_fresh : 默认「给了 date 就校验」。

    排序（全部确定性，纪律 7）
    -------------------------
    1. 精确同名优先
    2. 段位优先序（885/886 概念 → 884 → 881 → 883 → 703 → 700 申万映射）
    3. 非「(A股)」替代品优先
    4. 成分数 > 250 视为过宽，降权
    5. 名字长度最接近关键词
    6. ts_code 字典序（唯一 tiebreak）
    """
    if max_age_days is None:
        from quant.ths_concept.resolve import DEFAULT_MAX_AGE_DAYS
        max_age_days = DEFAULT_MAX_AGE_DAYS
    if require_fresh is None:
        require_fresh = date is not None

    if date is None:
        # 无日期：只做目录过滤（不触 API 取日线）
        from quant.ths_concept.catalog import load_catalog
        from quant.ths_concept.resolve import _rank_key
        cat = load_catalog(pro, market=market)
        hits = cat.find(keyword)
        if not hits:
            return []
        hits.sort(key=lambda r: _rank_key(r, str(keyword).strip()))
        return [(r.ts_code, r.name, r.count) for r in hits[:6]]

    from quant.ths_concept.resolve import resolve_theme
    res = resolve_theme(pro, keyword, date, market=market,
                        require_fresh=require_fresh, max_age_days=max_age_days)
    if not res.ok:
        return []
    out = [(res.ths_code, res.name, res.count)]
    for c in res.candidates:
        t = (c["ts_code"], c["name"], c["count"])
        if t not in out:
            out.append(t)
    return out


def find_ths_index_legacy(pro, keyword: str) -> list[tuple[str, str, int]]:
    """**旧实现，原样保留**（2026-10-13 之前的线上口径）。

    ⚠️ 缺陷：不过滤 `exchange` ⇒ 港股/美股指数可胜出；段位优先序为自创。
    保留目的：① 复现历史结论；② A/B 对比；③ 任何「结论翻转」都能归因到这次修改。
    **请勿在新代码里调用。**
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
        """段位优先级：0 = A 股主流指数段（885/886/881/884），2 = 明显非 A 股段，1 = 其它。

        ★ 这是**排序权重**不是过滤条件；真正的跨市场风险由 `catalog` 的 A 股目录校验挡。
        """
        p = code[:3]
        if p in ("885", "886", "881", "884"):
            return 0
        if p in ("700", "861", "862", "863"):
            return 2
        return 1

    def _rank(r):
        """候选排序键：名称完全同名 → 段位新 → 不过宽（成分 ≤250）→ 名称最短 → 成分最多。

        ★ 顺序即优先级，改任一位置都会改变「同名多指数时选中哪一个」，
          进而改变整个题材的成分池 —— 必须配 `tests` 或 selftest 断言。
        ★ 末尾用 `-cnt` 作确定性 tiebreak（同名同段时成分多的更可能是主指数）。
        """
        name = str(r["name"])
        code = str(r["ts_code"])
        cnt = float(r["count"])
        exact = 0 if name == keyword else 1
        seg = _seg_rank(code)
        short = abs(len(name) - len(keyword))
        too_wide = 1 if cnt > 250 else 0
        return (exact, seg, too_wide, short, -cnt)

    rows = [r for _, r in hit.iterrows()]
    rows.sort(key=_rank)
    return [(str(r["ts_code"]), str(r["name"]), int(r["count"])) for r in rows[:6]]


def members_of(pro, ths_code: str) -> list[str]:
    """指数成分股代码列表；接口失败只打 stderr 并返回 `[]`（不抛异常）。

    ★ 返回 `[]` 与「该指数真的没有成分」在返回值上无法区分 —— 需要区分时看 stderr
      或改用 `quant.ths_concept` 的带原因版本。
    """
    try:
        df = pro.ths_member(ts_code=ths_code)
        return [str(c) for c in df["con_code"]] if len(df) else []
    except Exception as e:  # noqa: BLE001
        print(f"[zhongjun] ths_member({ths_code}) 失败: {e}", file=sys.stderr)
        return []
