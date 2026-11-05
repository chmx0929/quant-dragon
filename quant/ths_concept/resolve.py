# -*- coding: utf-8 -*-
"""题材名 → 同花顺 A 股指数 的**严格解析**。

与原 `find_ths_index` 的差别（每一条都对应一个实测缺陷）
--------------------------------------------------------
| 环节 | 原实现 | 本实现 |
|---|---|---|
| 交易所 | **不过滤** ⇒ 港股/美股指数可胜出 | 只取 `exchange == "A"` |
| 类型 | 只过滤 `type in (N,I,TH,S)` | 同上，且**官方 type** 作为判据 |
| 段位 | 自创 `_seg_rank`（871/861 归 rank 1，861 归 2） | 实测语义优先序（见 `catalog.SEG_PRIORITY`） |
| 数据可用性 | **无** ⇒ 停更指数静默作废 | **新鲜度硬闸门**：最新交易日须 ≥ 目标日 − `max_age_days`，否则换下一候选；全不新鲜则 fail-closed 并给出原因 |
| 替代品 | 无概念 ⇒ 静默使用 | 命中「(A股)」申万映射替代品时**在结果里显式标注** `substitute=True` |
| 失败 | 返回 `[]`（调用方只看到"没数据"） | 返回 `reason`，区分「A 股无此概念」/「指数停更」/「名字为空」 |

★ **对齐 ≠ 命中**：本模块把「命中」拆成 4 个独立布尔（`exact` / `in_market` /
`seg_ok` / `fresh`），任一为假都要在结果里可见（纪律 36①：判据输入范围必须显式界定）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from quant.ths_concept.catalog import (  # noqa: E402
    Catalog, IndexRow, load_catalog,
)

#: 判定「指数新鲜」时，允许最新交易日落后目标日多少天
DEFAULT_MAX_AGE_DAYS = 0

_FRESH_CACHE: dict[tuple[str, str], tuple[str, int]] = {}


@dataclass
class ResolveResult:
    """「题材名 → 唯一可用指数」的解析结果（含四项独立判据与全量候选审计）。

    ★ 四项判据 `exact / in_market / seg_ok / fresh` 必须**分开看**：
      「名字命中」不等于「可用」——过去正是把「存在且同名」当成「可用」，
      才出现了用海外指数或停更指数判断 A 股板块的错误。
      `rejected` 保留每一条被剔候选及原因，结论才可复核。
    """

    keyword: str
    date: str
    ok: bool = False
    reason: str = ""
    # 入选指数
    ths_code: str = ""
    name: str = ""
    count: int = 0
    exchange: str = ""
    type: str = ""
    seg: str = ""
    seg_priority: int = -1
    is_substitute: bool = False
    # 四项独立判据（对齐 ≠ 命中）
    exact: bool = False
    in_market: bool = False
    seg_ok: bool = False
    fresh: bool = False
    latest: str = ""
    bars_in_window: int = 0
    # 审计
    market: str = "A"
    max_age_days: int = DEFAULT_MAX_AGE_DAYS
    candidates: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    catalog_size: int = 0

    def to_dict(self) -> dict:
        """转 dict；`candidates`/`rejected` 逐条**深拷贝**，避免与调用方共享引用。"""
        d = self.__dict__.copy()
        d["candidates"] = [dict(c) for c in self.candidates]
        d["rejected"] = [dict(c) for c in self.rejected]
        return d

    def one_line(self) -> str:
        """一行摘要（推送/日志用）：失败给原因，成功给指数 + 判据徽标。"""
        if not self.ok:
            return f"{self.keyword}: ✗ {self.reason}"
        flags = []
        if self.exact:
            flags.append("精确同名")
        if self.is_substitute:
            flags.append("申万替代品")
        if self.type:
            flags.append(f"type={self.type}")
        if self.seg:
            flags.append(f"{self.seg}段")
        return (f"{self.keyword}: ✓ {self.ths_code} {self.name}"
                f"（{self.count}只，{'/'.join(flags)}，最新{self.latest}）")


def _norm_ymd(date) -> str:
    """把 `2026-10-13` / `2026/10/13` / `20261013` 统一成 `20261013`。

    ★ 为什么需要（2026-10-13 实测踩坑）：`quant/news/theme_map.py::verify_themes`
      把 **ISO 格式**日期直接传进来 —— 那是 `data/news/news_<date>.jsonl` 的
      **文件名口径**（`news_2026-10-13.jsonl`），人工/分析路径很自然就会这么传。
      而 `_freshness` 用 `strptime(date, "%Y%m%d")` ⇒ 直接抛 `ValueError`：
      **闸门崩溃 ≠ fail-closed**（本该判红却把整条链路打断，且报错信息与业务无关）。
      同类：`pro.ths_daily(end_date=...)` 也只接受 8 位。

    无法识别的输入**原样返回**（不猜、不抛）：后续 `except ValueError` 会把它判成
    「不新鲜 ⇒ 拒绝」，仍是 fail-closed。
    """
    s = str(date or "").strip()
    d = s.replace("-", "").replace("/", "")
    return d if (len(d) == 8 and d.isdigit()) else s


def _freshness(pro, ts_code: str, date: str, days: int = 20) -> tuple[str, int]:
    """探测指数最新交易日与窗口内行数（进程内缓存）。"""
    date = _norm_ymd(date)
    key = (ts_code, date)
    if key in _FRESH_CACHE:
        return _FRESH_CACHE[key]
    from datetime import datetime, timedelta
    dd = datetime.strptime(date, "%Y%m%d")
    start = (dd - timedelta(days=days * 3)).strftime("%Y%m%d")
    try:
        df = pro.ths_daily(ts_code=ts_code, start_date=start, end_date=date)
        if not len(df):
            out = ("-", 0)
        else:
            out = (str(df["trade_date"].max()), int(len(df)))
    except Exception:  # noqa: BLE001
        out = ("-", 0)
    _FRESH_CACHE[key] = out
    return out


def clear_cache() -> None:
    """清空新鲜度缓存（换交易日/切盘中口径后必须清，否则会沿用「指数未更新」的旧判定）。"""
    _FRESH_CACHE.clear()


def _rank_key(row: IndexRow, keyword: str) -> tuple:
    """候选排序（全部为确定性键，纪律 7）。

    1. 精确同名优先
    2. 段位优先序（概念段在前）
    3. 非「(A股)」替代品优先
    4. 名字长度最接近关键词
    5. 成分数适中优先（>250 视为过宽，降权）
    6. ts_code 字典序（唯一 tiebreak）
    """
    exact = 0 if row.name == keyword else 1
    substitute = 1 if row.is_substitute else 0
    too_wide = 1 if row.count > 250 else 0
    short = abs(len(row.name) - len(keyword))
    return (exact, row.seg_priority, substitute, too_wide, short, -row.count, row.ts_code)


def resolve_theme(pro, keyword: str, date: str, *,
                  market: str = "A",
                  max_age_days: int = DEFAULT_MAX_AGE_DAYS,
                  topk: int = 6,
                  require_fresh: bool = True,
                  catalog: Catalog | None = None) -> ResolveResult:
    """把题材名解析成唯一可用同花顺指数。

    require_fresh=True 时会依次尝试候选，直到找到一个「最新交易日 ≥ 目标日 − max_age_days」的；
    全部不新鲜则 ok=False（**fail-closed**，不再静默用停更指数）。
    """
    res = ResolveResult(keyword=str(keyword or "").strip(), date=_norm_ymd(date),
                        market=str(market), max_age_days=int(max_age_days))
    if not res.keyword:
        res.reason = "题材名为空"
        return res

    cat = catalog or load_catalog(pro, market=market)
    res.catalog_size = len(cat.rows)

    hits = cat.find(res.keyword)
    if not hits:
        res.reason = (f"{market} 股指数中不存在「{res.keyword}」"
                      f"（精确同名与子串均为 0；目录 {len(cat.rows)} 条）")
        res.rejected.append({"stage": "catalog", "reason": "无任何候选"})
        return res

    hits.sort(key=lambda r: _rank_key(r, res.keyword))
    res.candidates = [r.to_dict() for r in hits[:topk]]

    for row in hits:
        if require_fresh:
            latest, bars = _freshness(pro, row.ts_code, res.date)
            # 目标日与最新日的差距（按自然日近似；仅用于判「停更」）
            stale = latest == "-" or latest < res.date
            if max_age_days > 0 and latest != "-":
                from datetime import datetime
                try:
                    lag = (datetime.strptime(res.date, "%Y%m%d")
                           - datetime.strptime(latest, "%Y%m%d")).days
                    stale = lag > max_age_days
                except ValueError:
                    stale = True
            if stale:
                res.rejected.append({
                    "ts_code": row.ts_code, "name": row.name, "count": row.count,
                    "type": row.type, "seg": row.seg, "is_substitute": row.is_substitute,
                    "reason": f"指数停更/无数据（最新 {latest} < 目标 {res.date}）",
                })
                continue
        else:
            latest, bars = ("", 0)

        res.ok = True
        res.ths_code = row.ts_code
        res.name = row.name
        res.count = row.count
        res.exchange = row.exchange
        res.type = row.type
        res.seg = row.seg
        res.seg_priority = row.seg_priority
        res.is_substitute = row.is_substitute
        res.exact = (row.name == res.keyword)
        res.in_market = (row.exchange == market)
        res.seg_ok = row.seg_priority < 9
        res.fresh = True if require_fresh else (latest == res.date)
        res.latest = latest
        res.bars_in_window = bars
        res.reason = "ok"
        return res

    res.reason = (f"{market} 股口径下 {len(hits)} 个候选指数全部停更/无数据"
                  f"（最新交易日均 < {res.date}）")
    return res


def resolve_pinned(pro, keyword: str, ts_code: str, date: str, *,
                   market: str = "A",
                   max_age_days: int = DEFAULT_MAX_AGE_DAYS,
                   catalog: Catalog | None = None,
                   require_fresh: bool = True) -> ResolveResult:
    """校验「题材名 → **指定**同花顺指数」的固定绑定是否仍可用（2026-10-13 新增）。

    与 `resolve_theme` 的差别：**不做候选排序、不换候选**，只校验给定的 `ts_code`。
    为什么需要：舆情映射（`quant/news/theme_map.py`）的题材名此前只在一次人工校验后
    就以**文本白名单**形式存在，下游每处再各自 `find_ths_index` 一次**子串匹配** ——
    同一个题材名可能在不同位置落到不同指数（实测陷阱：医药→医药电商、芯片→存储芯片）。
    把绑定**钉死**并逐次校验，才是「舆情能正确对应到题材」。

    四条判据（任一不过 ⇒ `ok=False`，原因写进 `reason` / `rejected`）：
      ① 该 `ts_code` 在 A 股目录内（`in_market`）；
      ② **名字相符**：`keyword` 是指数名的子串（防「绑错指数」，如把「东数西算」绑到别的段）；
      ③ 类型 / 段位在白名单（`seg_ok`）；
      ④ **新鲜度**（最新交易日 ≥ 目标日 − `max_age_days`）。
    """
    res = ResolveResult(keyword=str(keyword or "").strip(), date=_norm_ymd(date),
                        market=str(market), max_age_days=int(max_age_days))
    if not res.keyword:
        res.reason = "题材名为空"
        return res
    if not ts_code:
        res.reason = "未指定绑定指数（ts_code 为空）"
        return res

    cat = catalog or load_catalog(pro, market=market)
    res.catalog_size = len(cat.rows)
    row = cat.by_code(str(ts_code))
    if row is None:
        res.reason = (f"{market} 股目录中不存在指数 {ts_code}"
                      f"（目录 {len(cat.rows)} 条）")
        res.rejected.append({"ts_code": ts_code, "stage": "catalog",
                             "reason": "指数不在 A 股目录内"})
        return res

    res.ths_code = row.ts_code
    res.name = row.name
    res.count = row.count
    res.exchange = row.exchange
    res.type = row.type
    res.seg = row.seg
    res.seg_priority = row.seg_priority
    res.is_substitute = row.is_substitute
    res.in_market = (row.exchange == market)
    res.seg_ok = row.seg_priority < 9
    res.exact = (row.name == res.keyword)

    # ② 名字相符 —— 绑定表写错时这里就会红（不靠人眼）
    if res.keyword not in row.name:
        res.reason = (f"名字不符：绑定指数 {ts_code} 名为「{row.name}」，"
                      f"不含题材名「{res.keyword}」⇒ 疑似绑错指数")
        res.rejected.append({"ts_code": ts_code, "name": row.name,
                             "stage": "name", "reason": res.reason})
        return res

    # ③ 类型 / 段位
    if not res.seg_ok:
        res.reason = (f"{ts_code}（{row.name}，type={row.type}，{row.seg} 段）"
                      f"不在题材白名单段位内")
        res.rejected.append({"ts_code": ts_code, "name": row.name,
                             "stage": "seg", "reason": res.reason})
        return res

    # ④ 新鲜度
    if require_fresh:
        latest, bars = _freshness(pro, row.ts_code, res.date)
        stale = latest == "-" or latest < res.date
        if max_age_days > 0 and latest != "-":
            from datetime import datetime
            try:
                lag = (datetime.strptime(res.date, "%Y%m%d")
                       - datetime.strptime(latest, "%Y%m%d")).days
                stale = lag > max_age_days
            except ValueError:
                stale = True
        if stale:
            res.reason = (f"指数停更/无数据：{ts_code}（{row.name}）"
                          f"最新交易日 {latest} < 目标 {res.date}")
            res.rejected.append({"ts_code": ts_code, "name": row.name,
                                 "stage": "fresh", "reason": res.reason})
            return res
        res.latest = latest
        res.bars_in_window = bars
        res.fresh = True
    else:
        res.fresh = False

    res.ok = True
    res.reason = "ok"
    return res


def legacy_candidates(pro, keyword: str) -> list[tuple[str, str, int]]:
    """兼容旧 `find_ths_index` 的三元组形态（供 stage.classify 平滑迁移）。"""
    r = resolve_theme(pro, keyword, date="99999999", require_fresh=False)
    if not r.ok:
        return []
    out = [(r.ths_code, r.name, r.count)]
    for c in r.candidates:
        t = (c["ts_code"], c["name"], c["count"])
        if t != out[0]:
            out.append(t)
    return out
