"""个股推荐总表（唯一展示口径）——把「舆情推导 + 梯队信息 + 四条硬条件」压进同一张 Markdown 表。

输出的表就是用户认可的展示形式（2026-10-26 定稿），定时任务与手动选股都必须用它，不得再分表。

列（固定顺序，不得增删改名）：
  标的 / 题材（同时属） / 来源·确认路径 / 舆情推导（条/强·标签） /
  梯队信息（涨停/最高板/状态/龙头/评分） / 阶段 / 现价 / 买区 /
  现价在系统买区内 / ROE(年化)>0 且 归母净利>0 / 最新齐全期经营现金流净额>0 / PE 三年分位<50 / 权重

数据源（只读，不联网、不重算任何价位）：
  1. `data/live/pick_<as_of>_<HHMM>.json` —— engine.pick 产物（题材/来源/挂单池/阶段）
     ⚠ 自动挑选时按 `generated_at` 取最新，**不按文件名字典序**（跨午夜会失真）
  2. `data/panorama/analysis.json` —— Tushare 个股研究产物（行情/估值/财务）
  3. `data/limit_up/ladder_<date>.json` —— 涨停梯队快照（组内涨停数/最高板/状态/龙头/评分）

用法：
  python scripts/pick_table.py                     # 自动取最新 pick 产物 + 当前 analysis.json
  python scripts/pick_table.py --pick <json>       # 指定 pick 产物
  python scripts/pick_table.py --out reports/x.md  # 落盘（默认只打 stdout）

注意：
  - 梯队四组是**题材级**字段，同题材的多只票格子必然相同，这是设计而非重复。
  - 「涨停梯队」来源的题材没有舆情推导，格子里写「—（梯队题材无舆情）」而不是 0 条。
  - 净利取 `fina_indicator` 最新期，缺失时退到三表最新齐全期并以 `*` 标注（跨期）；
    经营现金流一律取**三表最新齐全期**并标出 `@期`。
  - PE 不可得（TTM 亏损）判**不通过**，写「❌ PE 不可得（TTM亏损）」，不判通过也不跳过。
"""
from __future__ import annotations

import argparse
import os
import pickle
import glob
import io
import json
import re
import sys

# ★ 2026-11-14：原表缺 stage.py 实际产出的 acceleration/divergence/recession，
#   而多了一个从未产出的 "ebb" ⇒ 阶段列会直接印英文 key。现与 STAGE_META 对齐。
STAGE_CN = {
    "ignition": "启动期",
    "early": "发酵期",
    "acceleration": "加速期",
    "climax": "高潮期",
    "divergence": "分歧期",
    "recession": "退潮期",
    "unknown": "未知",
}

HEADER = (
    "| 标的 | 题材（同时属） | 来源·确认路径 | 舆情推导（条/强·标签） | "
    "梯队信息（涨停/最高板/状态/龙头/评分） | 阶段 | 现价 | 买区 | "
    "**现价在系统买区内** | **ROE(年化)>0 且 归母净利>0** | **最新齐全期经营现金流净额>0** | "
    "**PE 三年分位<50** | 权重 |"
)

# ★ 2026-10-26 用户要求：**挂单池表也带完整信息列**（题材/来源/舆情/梯队/阶段/买区/四条件），
#   只额外插入「挂单价」。挂单价 = 买区上沿（执行口径 `成交价 = min(open, buy_high)`），
#   故列名直接写明「=买区上沿」，避免读者以为是另一个价位。
ORDER_HEADER = HEADER.replace("| 权重 |",
                             "| N回马枪 | P6天量 | U量价 | 挂单价（=买区上沿） | 权重 |")

# ★★ 2026-10-28：量价形态标记（**只展示、不改选票**）。
#   全市场 342 万票-日实测（artifacts/stat_shape_independent.py，脚本已于 2026-11-02
#   清理移除、数字保留）：
#     N  涨停回马枪  20日 **+16.35pp**(t+5.4)  样本 216（极稀缺，约 0.3 个/日）
#     P6 天量无天价  20日  +1.71pp(t+27.3)     样本 90,972
#     U  放量→缩量→再放量 60日 +1.73pp(t+6.9)  短期不显著
#   无效未列：P1 价跌量缩（短期 −0.3pp）、P7 缩量涨停（60日 −8.4pp）、P8 放量涨停（−2.8pp）。
#   ★★ 2026-11-04 独立复现（`artifacts/shape_reverify.py`，口径=T+1开盘买→T+5/T+20收盘卖）：
#     · 全市场 N 回马枪 20日 Δ **+15.49pp**（n=215）—— 与上表 +16.35pp 一致，文档数字可复现。
#     · **但在本策略实际选股域内（成交额≥2亿 / 流通盘≥30亿 / 当日涨幅 −1~7%）只剩 n=52，
#       20日 Δ 变成 −2.19pp** ⇒ 该形态的强效应集中在「当日涨幅 >7% 或 小盘低成交」的票，
#       正是我们不买的域。**对本策略无帮助，不是形态无效，而是买不到它有效的样本。**
#     · P6 天量：低吸域 20日 Δ **+0.99pp**（n=19,905，SE≈0.06pp ⇒ 显著但经济意义弱，仅略高于往返成本）。
#     · U 量价：低吸域 20日 Δ **+0.47pp**（n=5,509，弱显著）；5日 Δ −0.02pp（不显著）。
#   ⇒ 结论：三者都**不足以当筛选条件**（会大幅缩样本），P6 最多算轻微加分项。
#     形态列继续只作展示，不参与选票。
_DETAIL: list[dict] = []          # ★ 2026-10-30：每只候选的完整明细（供 dump_daily 落档）
_TOPS: list[dict] = []            # ★ 2026-11-03：当日首选 0–3 只（只在可下单名单内选）

SHAPE_HEADER = HEADER.replace("| 权重 |", "| N回马枪 | P6天量 | U量价 | 权重 |")
_SHAPE_LIMIT = 9.5


def _amt_of(b):
    try:
        return float(b.get("amount") or 0)
    except (TypeError, ValueError):
        return 0.0


def _pct_of(b):
    try:
        return float(b.get("pct_chg") or 0)
    except (TypeError, ValueError):
        return 0.0


_MK_CACHE: dict = {}


def _load_marketx() -> dict:
    """加载日线快照（含 as_of 在内的最近数百日），用于算形态。失败则返回 {}。"""
    if _MK_CACHE:
        return _MK_CACHE
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cache = os.path.join(root, "data", "backtest", "cache")
        fs = sorted(f for f in os.listdir(cache)
                    if f.startswith("marketx_") and f.endswith(".pkl"))
        if not fs:
            return {}
        with open(os.path.join(cache, fs[-1]), "rb") as fh:
            _MK_CACHE.update(pickle.load(fh))
    except Exception:  # noqa: BLE001
        return {}
    return _MK_CACHE


def _bars_until(code: str, as_of: str, n: int = 25) -> list:
    """取该票到 as_of（含）为止的最近 n 根 bar。"""
    mk = _load_marketx()
    if not mk:
        return []
    ds = sorted(d for d in mk if d <= as_of)
    bars = []
    for d in ds[-n:]:
        b = mk[d].get(code)
        if b:
            bars.append(b)
    return bars


def shape_flags(bars: list) -> dict:
    """对「到 as_of 为止」的 bar 序列判定三个有效形态。"""
    out = {"n": False, "p6": False, "u": False}
    if len(bars) < 25:
        return out
    a = [_amt_of(b) for b in bars]
    pc = [_pct_of(b) for b in bars]
    cl = [float(b.get("close") or 0) for b in bars]
    # P6 天量无天价：量创 20 日新高但收盘未创 20 日新高
    if a[-1] > 0 and a[-1] >= max(a[-21:-1]) and cl[-1] < max(cl[-20:]):
        out["p6"] = True
    # U 放量→缩量→再放量（4 日，全程未涨停）
    a1, a2, a3, a4 = a[-4], a[-3], a[-2], a[-1]
    if min(a1, a2, a3, a4) > 0 and all(p < _SHAPE_LIMIT for p in pc[-4:]):
        if a2 / a1 >= 1.5 and a3 / a2 <= 0.7 and a4 / a3 >= 1.5:
            out["u"] = True
    # N 涨停回马枪：首板涨停 → 缩量回调 3~8 日（量<涨停日50%）→ 当日放量阳线
    for d in range(3, 9):
        if len(bars) <= d + 1:
            break
        if pc[-1 - d] < _SHAPE_LIMIT:
            continue
        lim = a[-1 - d]
        if lim <= 0:
            continue
        after = slice(len(bars) - d, len(bars))
        if any(p >= _SHAPE_LIMIT for p in pc[after][:-1]):
            continue
        if any(x > lim * 0.5 for x in a[after][:-1]):
            continue
        if a[-1] > a[-2] * 1.5 and pc[-1] > 0:
            out["n"] = True
            break
    return out
# ★★★ 2026-10-29 修 bug：分隔行曾写死 13 段，而 SHAPE_HEADER 有 16 段、ORDER_HEADER 有 17 段
#   ⇒ 分隔行比表头少 3/4 列，**任何严格 Markdown 解析器都会把整张表渲染成一段纯文本**
#   （用户反馈「推荐总表没渲染成功」就是这个）。
#   修法：不再手写分隔行，一律**按表头真实列名**逐列生成；出现未知列名直接抛错（fail-closed），
#   今后若再加列，必须同时在对齐表里登记，否则当场报错而不是静默渲染失败。
_ALIGN_BY_NAME = {
    "标的": "---",
    "题材（同时属）": "---",
    "来源·确认路径": ":--",
    "舆情推导（条/强·标签）": ":--",
    "梯队信息（涨停/最高板/状态/龙头/评分）": ":--",
    "阶段": ":-:",
    "现价": "--:",
    "买区": ":--",
    "**现价在系统买区内**": ":-:",
    "**ROE(年化)>0 且 归母净利>0**": ":-:",
    "**最新齐全期经营现金流净额>0**": ":-:",
    "**PE 三年分位<50**": ":-:",
    "N回马枪": ":-:",
    "P6天量": ":-:",
    "U量价": ":-:",
    "挂单价（=买区上沿）": "--:",
    "权重": "--:",
}


def divider_for(header: str) -> str:
    """按表头**真实列数**生成 Markdown 分隔行。

    末列恒为数值列（权重）右对齐，其余按 `_ALIGN_BY_NAME` 登记；未登记的列名直接报错。
    """
    names = [c.strip() for c in header.strip().strip("|").split("|")]
    unknown = [n for n in names if n not in _ALIGN_BY_NAME]
    if unknown:
        raise ValueError("表头存在未登记对齐规则的列：%s（请在 _ALIGN_BY_NAME 补登）" % unknown)
    cells = [_ALIGN_BY_NAME[n] for n in names[:-1]] + ["--:"]
    return "|" + "|".join(cells) + "|"


# 兼容旧名（13 列表头的分隔行，与历史输出逐字节一致）
DIVIDER = divider_for(HEADER)


def _load(path: str) -> dict:
    with io.open(path, encoding="utf-8") as f:
        return json.load(f)


def _pick_latest(out_dir: str = "data/live") -> str:
    """按 `generated_at` 取最新 pick 产物（**不按文件名排序**，跨午夜会失真）。"""
    best, best_ts = "", ""
    for p in glob.glob(os.path.join(out_dir, "pick_*.json")):
        try:
            ts = str(_load(p).get("generated_at") or "")
        except Exception:  # noqa: BLE001 —— 坏文件跳过，不打断选表
            continue
        if ts > best_ts:
            best, best_ts = p, ts
    if not best:
        raise SystemExit("未找到任何 data/live/pick_*.json，请先跑 engine.pick")
    return best


def _stage_cn(stage: str | None) -> str:
    if not stage:
        return "未知"
    return STAGE_CN.get(str(stage), str(stage))


def _split_theme(theme: str) -> list[str]:
    """`海南瑞泽` 的题材是合并串「水利/旅游概念」⇒ 拆开逐段查元信息。"""
    return [t.strip() for t in re.split(r"[/、,，]", str(theme or "")) if t.strip()]


def _news_cell(parts: list[str], by_theme: dict, ladder: dict) -> tuple[str, str]:
    """舆情列 + 来源列。返回 (来源文本, 舆情文本)。

    ⚠ `by_theme` 里**同时包含梯队题材**（news_count=0、source='涨停梯队'），
    不能只看「有没有这个 key」——否则梯队票会被误标成「消息·弱信号 / 0条」。
    """
    hit = [(p, by_theme[p]) for p in parts
           if p in by_theme and str(by_theme[p].get("source") or "").startswith("消息")]
    if not hit:
        return "**涨停梯队**", "—（梯队题材无舆情）"
    cnt = sum(int(v.get("news_count") or 0) for _, v in hit)
    strong = sum(int(v.get("news_strong") or 0) for _, v in hit)
    labels: list[str] = []
    for _, v in hit:
        for lb in v.get("news_labels") or []:
            if lb not in labels:
                labels.append(lb)
    labels_s = "+".join(labels) if labels else "—"
    if strong > 0:
        src = "消息·**强信号**" + ("×%d" % len(hit) if len(hit) > 1 else "")
    else:
        src = "消息·弱信号"
    if any(p in ladder for p, _ in hit):
        src += "·同梯队"
    cell = "%d条 / %s · %s" % (cnt, ("**%d强**" % strong) if strong else "0强", labels_s)
    if len(hit) > 1:
        cell = "**%d条 / %d强** · %s" % (cnt, strong, labels_s)
    return src, cell


def _ladder_cell(parts: list[str], ladder: dict) -> str:
    for p in parts:
        g = ladder.get(p)
        if not g:
            continue
        score = float(g.get("score") or 0)
        score_s = "**%.1f**" % score if score >= 6.0 else "%.1f" % score
        return "%d / %d板 / %s / %s %s / %s" % (
            int(g.get("limit_count") or 0),
            int(g.get("max_boards") or 0),
            g.get("state") or "—",
            g.get("dragon") or "—",
            g.get("dragon_code") or "",
            score_s,
        )
    return "—（梯队无同名组）"


def _zone_cell(close: float, low: float, high: float) -> str:
    if low <= close <= high:
        return "✅ 在区内"
    if close > high:
        return "❌ 高出上沿 %.2f%%" % ((close / high - 1) * 100)
    return "❌ 低于下沿 %.2f%%" % ((close / low - 1) * 100)


def _practical_stop(buy_high, pct: float = 0.08) -> str:
    """「实用止损」：按买区上沿 −pct 计算，供人工执行。

    ★ 2026-11-05（用户反馈）：系统止损用 12×ATR（灾难刹车），实测推荐票的止损距离
      −43%~−65%（如首开股份 买 2.56 / 止损 0.90 = −64.8%），对人工交易等于**没有止损**。
      回测口径（12×ATR）不改，但展示层额外给一个可执行的止损位，并标明两者区别。
    """
    try:
        return "%.2f" % (float(buy_high) * (1 - pct))
    except (TypeError, ValueError):
        return "—"


def select_tops(cands: list, act_codes: set, n: int = 3) -> list[dict]:
    """从候选里选「每日首选」：**只保留可下单的**，排序后最多取 n 只。

    ★ 2026-11-03（用户口径：每日 0–3 只、开盘价买入）。
      抽成纯函数是为了可单测 —— 旧实现内联在 build_rows 里，只能靠"跑一遍真实产物"
      间接验证，而产物随时间变化（盘中 0 只、analysis 被覆盖），断言容易假绿。

    cands 元素约定：(hit, nshape, price, code, name, buy_high)
    """
    act = {str(c) for c in (act_codes or ())}
    pool = [c for c in cands if str(c[3]) in act]

    def _gap(c) -> float:
        try:
            return abs(float(c[2]) - float(c[5])) / float(c[5]) if c[5] else 9.0
        except (TypeError, ValueError, ZeroDivisionError):
            return 9.0

    out: list[dict] = []
    for h, ns, px, code, nm, bp in sorted(
            pool, key=lambda x: (-x[0], -x[1], _gap(x), x[3]))[:max(0, int(n))]:
        out.append({"hit": h, "nshape": ns, "price": px, "code": code,
                    "name": nm, "buy_price": bp})
    return out


def build_rows(pick: dict, analysis: dict, ladder: dict,
               *, only_orders: bool = False,
               with_price: bool = False) -> tuple[list[str], dict]:
    by_theme = ((pick.get("theme_meta") or {}).get("by_theme") or {})
    orders = {r["ts_code"]: r for r in ((pick.get("action") or {}).get("orders") or {}).get("rows") or []}
    themes = (pick.get("result") or {}).get("themes") or {}
    stocks = {s["ts_code"]: s for s in analysis.get("stocks") or []}

    rows: list[str] = []
    _pairs: list[tuple[str, str]] = []          # (ts_code, 行) —— 供按挂单池顺序重排
    stat = {"a": 0, "b": 0, "c": 0, "d": 0, "all": 0, "n": 0}
    _cands: list[tuple] = []      # (四条件数, 形态数, 现价, 代码, 名称, 买区上沿)
    _DETAIL.clear()
    for b in (pick.get("result") or {}).get("buy_recommendations") or []:
        code = b["ts_code"]
        # ★ 挂单池表：只保留真正进了挂单池的票（且顺序按调用方给的 orders 排序）
        if only_orders and code not in orders:
            continue
        s = stocks.get(code)
        if not s:
            print("[pick_table] ⚠ 研究报告缺少 %s，跳过" % code, file=sys.stderr)
            continue
        stat["n"] += 1
        theme = str(b.get("theme") or "")
        parts = _split_theme(theme)

        q, z, v = s["quote"], s["official_zone"], s["valuation"]
        fin = s.get("finance") or {}
        latest = fin.get("latest") or {}
        stmt = fin.get("stmt") or {}
        close, low, high = float(q["close"]), float(z["buy_low"]), float(z["buy_high"])

        # ---------- 判据 ----------
        ok_a = low <= close <= high
        roe = latest.get("roe_yearly")
        ni = latest.get("n_income_yi")
        ni_star = ""
        if ni is None:
            ni = stmt.get("n_income_yi")
            ni_star = "*"
        ok_b = (roe or 0) > 0 and (ni or 0) > 0
        ocf = stmt.get("ocf_yi")
        ok_c = (ocf or 0) > 0
        pe, pct = v.get("pe_ttm"), v.get("pe_pct_3y")
        ok_d = pct is not None and pct < 50
        hit = sum(1 for x in (ok_a, ok_b, ok_c, ok_d) if x)
        stat["a"] += int(ok_a)
        stat["b"] += int(ok_b)
        stat["c"] += int(ok_c)
        stat["d"] += int(ok_d)
        stat["all"] += int(hit == 4)

        # ---------- 单元格 ----------
        name = s["basic"]["name"]
        name_s = "**%s**<br>%s" % (name, code) if hit == 4 else "%s<br>%s" % (name, code)

        # 主题材以挂单池的 theme 为准（`buy_recommendations.theme` 在跨题材时是合并串
        # 「水利/旅游概念」，直接拿第一段当主题材会把「同时属」标反）
        ro = orders.get(code)
        main_theme = str((ro or {}).get("theme") or parts[0])
        others = [p for p in parts if p not in _split_theme(main_theme)]
        theme_s = main_theme
        if others:
            theme_s = "%s<br>（同时属 **%s**）" % (main_theme, "、".join(others))

        src_s, news_s = _news_cell(parts, by_theme, ladder)
        lad_s = _ladder_cell(parts, ladder)

        stage = _stage_cn((ro or {}).get("theme_stage") or (themes.get(main_theme) or {}).get("stage"))

        if ok_b:
            b_s = "✅ ROE %.2f%%｜净利 %.2f亿%s" % (roe, ni, ni_star)
        else:
            net = "**%.2f亿**%s" % (ni, ni_star) if (ni or 0) < 0 else "%.2f亿%s" % (ni or 0, ni_star)
            b_s = "❌ ROE %.2f%%｜净利 %s" % (roe or 0, net)

        c_s = "%s %+.2f亿 @%s" % ("✅" if ok_c else "❌", ocf or 0, str(stmt.get("end_date") or "—")[4:])
        if pe is None:
            d_s = "❌ PE 不可得（TTM亏损）"
        elif pct is None:
            # ★ 2026-11-14 修 P0：pe 有值但三年分位缺失（扭亏股 / daily_basic_5y 缺历史）时
            #   原实现 float(None) 抛 TypeError ⇒ 整张推送表构建失败、当天只发运行告警。
            d_s = "❌ %.2f倍｜三年分位不可得" % float(pe)
        else:
            d_s = "%s %.2f倍｜%.1f%%" % ("✅" if ok_d else "❌", float(pe), float(pct))

        w = (ro or {}).get("w_target_pct")
        w_s = "%.2f%%" % float(w) if w is not None else "—"

        # ★ 形态标记（只展示，不参与选票）
        try:
            _fl = shape_flags(_bars_until(code, str(pick.get("as_of") or "")))
        except Exception:  # noqa: BLE001
            _fl = {"n": False, "p6": False, "u": False}
        _mk_cells = ["✅" if _fl["n"] else "—",
                     "✅" if _fl["p6"] else "—",
                     "✅" if _fl["u"] else "—"]
        # ★★ 2026-10-29（用户定稿口径）：记录「四条件通过数 + 形态命中数」用于选今日首选
        try:
            _nshape = sum(1 for v in _fl.values() if v)
        except Exception:  # noqa: BLE001
            _nshape = 0
        try:
            _px = float(close)
        except (TypeError, ValueError):
            _px = 0.0
        _bp2 = (s.get("official_zone") or {}).get("buy_high")
        _cands.append((hit, _nshape, _px, code, str(name), _bp2))
        try:
            _DETAIL.append({
                "ts_code": code, "name": str(name), "theme": str(theme),
                "price": _px,
                "buy_low": (s.get("official_zone") or {}).get("buy_low"),
                "buy_high": _bp2,
                "in_zone": bool(ok_a),
                "checks": {"zone": bool(ok_a), "quality": bool(ok_b),
                           "cash": bool(ok_c), "pe": bool(ok_d)},
                "hit": int(hit),
                "shapes": {k: bool(v) for k, v in _fl.items()},
                "nshape": int(_nshape),
                "stop_loss": (s.get("official_zone") or {}).get("stop_loss"),
                "take_profit": (s.get("official_zone") or {}).get("take_profit_1"),
                "checks_available": True,
            })
        except Exception as _e:  # noqa: BLE001
            print("[pick_table] ⚠ 候选明细收集失败 %s（%s）" % (code, type(_e).__name__),
                  file=sys.stderr)
        _cells = [name_s, theme_s, src_s, news_s, lad_s, stage,
                  "%.2f" % close, "%.2f~%.2f" % (low, high),
                  _zone_cell(close, low, high), b_s, c_s, d_s]
        _cells.extend(_mk_cells)          # ★ 形态列在挂单价之前（对齐 ORDER_HEADER）
        if with_price:
            # ★★ 2026-10-27 修：挂单价必须与「买区」**同源**，否则列名「=买区上沿」会说谎。
            #   实测三例：塞力 15.38 vs 官方 16.22、延华 5.23 vs 5.39、良品 9.52 vs 9.72。
            #   根因：`orders.buy_high` 来自**盘中叠加层**（实时 bar 算、随价格漂移），
            #   而表格「买区」来自 `official_zone`（官方 T-1、盘中冻结）。
            #   回测口径是「T 日官方算买区 → T+1 挂 buy_high」⇒ 线上也应挂**官方 T-1 上沿**，
            #   叠加层值只用于模拟成交，不该当作挂单价展示。
            _oz = s.get("official_zone") or {}
            _bp = _oz.get("buy_high")
            if _bp is None:
                _bp = (orders.get(code) or {}).get("buy_high")
            _cells.append("%.2f" % float(_bp) if _bp is not None else "—")
        _cells.append(w_s)
        _pairs.append((code, "| " + " | ".join(_cells) + " |"))
    if only_orders:
        # ★ 挂单池表按**挂单池自身顺序**（risk_pct 升序）排，而不是 buy_recommendations 顺序
        _seq = {str(r["ts_code"]): i for i, r in enumerate(
            (((pick.get("action") or {}).get("orders") or {}).get("rows") or []))}
        _pairs.sort(key=lambda t: _seq.get(t[0], 10 ** 9))
    rows = [x[1] for x in _pairs]
    # ★ 今日首选：**只从「可下单名单」里选**（2026-11-03 用户口径：每日 0–3 只）
    #   ⚠️ 旧实现从**全部候选**里选，曾把「不在可下单名单」的票顶成首选
    #      （实证：10-30 首选峨眉山A 3/4、当天可下单只有巨轮智能 0/4；
    #        11-02 首选国茂股份，同样不在当日 7 只可下单之内）。
    #   用户按「首选」真实下单 ⇒ 首选必须同时是「可下单」。一只都没有就是 0 只。
    _act_codes = {str(r.get("ts_code")) for r in
                  (((pick.get("result") or {}).get("buy_recommendations")) or [])}
    tops = select_tops(_cands, _act_codes, 3)
    _TOPS[:] = tops
    best = tops[0] if tops else None
    best_detail = None
    if best:
        for _d in _DETAIL:
            if _d["ts_code"] == best["code"]:
                best_detail = _d; break
    return rows, stat, best, best_detail


def render(pick_path: str, analysis_path: str, ladder_path: str | None,
           *, mode: str = "all") -> str:
    pick = _load(pick_path)
    analysis = _load(analysis_path)
    as_of = str(pick.get("as_of") or "")
    # ★ 2026-11-14：T-1 回退成因（engine.pick 透传；空串 = 正常）。
    _pending = str(pick.get("data_pending_date") or "")
    _pending_md = (f"> ⚠ **数据未就绪**：今日（{_pending}）日线尚未发布，"
                   f"本次口径为 T-1。\n" if _pending else "")
    if ladder_path is None:
        cand = "data/limit_up/ladder_%s.json" % as_of
        ladder_path = cand if os.path.exists(cand) else None
    ladder = {}
    if ladder_path and os.path.exists(ladder_path):
        ladder = {g["theme"]: g for g in _load(ladder_path).get("ladders") or []}
    else:
        print("[pick_table] ⚠ 无梯队快照（%s），梯队列将全部显示「—」" % ladder_path, file=sys.stderr)

    an_as_of = str(analysis.get("as_of") or "")
    if as_of and an_as_of and as_of != an_as_of:
        print("[pick_table] ⚠ 口径不一致：pick as_of=%s，analysis as_of=%s —— 表中行情/财务来自后者"
              % (as_of, an_as_of), file=sys.stderr)

    if mode == "orders":
        # ★ 挂单池视图：同样 13 列信息 + 挂单价，但**不输出「四条件通过数」**
        #   （那是全量可下单池的统计，放在子集表下会误导）。
        # ★★★ 2026-10-30 修 bug：`build_rows` 于 10-29 起返回 **3 元组**（rows, stat, best），
        #   这里仍按 2 元组解包 ⇒ `ValueError: too many values to unpack (expected 2)`，
        #   挂单池表整体消失（stdout 只剩「⚠ 推荐总表渲染失败」一行，10-30 09:10 实测）。
        #   修法：按真实返回值解包；挂单池视图不展示 best，故只取前两项。
        rows, _st, _best, _bd = build_rows(pick, analysis, ladder,
                                           only_orders=True, with_price=True)
        _prefix = ([_pending_md, ""] if _pending_md else [])
        return "\n".join(_prefix + [ORDER_HEADER, divider_for(ORDER_HEADER)] + rows
                         + ["", "> 挂单池按「距 MA20 升序」排列（2026-11-06 起；旧为止损距离升序，"
                            "是资金效率排序，不是收益预测）；挂单价 = 买区上沿。"])
    rows, stat, best, best_detail = build_rows(pick, analysis, ladder)
    # ⊘ **已废止（2026-11-05 取消首选展示）** —— 保留此段仅为记录 11-03 的口径演变。
    # ★★ 2026-11-03（用户口径变更）：**每日首选 0–3 只**，全部**按次日开盘价买入**。
    #   与旧版的差别：① 数量从 1 只放宽到最多 3 只（实测样本外：1 只 −6.61%、
    #   2 只 +7.52%、3 只 +9.19%、不限 +15.91% ⇒ 只买 1 只才是收益杀手）；
    #   ② 只在「可下单名单」内选（旧版会把不可下单的票顶成首选）。
    # ★★ 2026-11-05（用户口径变更，替代 11-03 的「每日首选 0–3 只」）：**取消首选展示**。
    #   依据（scripts/backtest_tops.py）：首选 3 只样本外 +3.62%（Calmar 0.17），
    #   而「每题材 1 只」（挂单池）样本外 +15.91%（Calmar 0.52）、全窗口 +81.89% vs 首选 +89.78%
    #   ⇒ 首选是**样本内拟合**，且常同题材重复下注（2026-11-05：黄金占 2/3）。
    #   改为直接展示**挂单池（每题材 1 只）**——这才是回测口径。
    #   `_TOPS` 仍照常计算并落档（供事后审计），只是不再展示。
    _ord = (((pick.get("action") or {}).get("orders") or {}).get("rows") or [])
    _head: list[str] = ([_pending_md, ""] if _pending_md else [])
    # ★★ 2026-11-06（用户口径变更）：改为**短打**展示，删除买入区间。
    #   用户执行方式：竞价挂高价确保开盘价成交（不看买区），持有 1-3 日卖出。
    #   2026-11-07 起优先 Ridge 预测 T+3 相对上证超额，失败时回退 c_all3。
    #   ★ 2026-11-07 复核：旧「+100.1% / MDD 22.7%」为未 purge + raw open 标签口径，已作废。
    #   干净口径（复权标签 + purge + train/serve 同源）：+124.2% / MDD 21.5%。
    #   注意：该题材池仍使用当前成分快照，含前视，不代表实盘可得收益。
    #   ⇒ 推荐表只保留：排序位次 / 题材 / 开盘价买入 / 持有天数 / 保护性止损。
    try:
        from config.strategy import (EXEC_EXIT_MODE as _EXIT, EXEC_STOP_PCT as _STOP,
                                     SHORT_HOLD_DAYS as _HD, STOP_ATR_MULT as _ATR_STOP)
    except ImportError:
        _HD, _EXIT, _STOP, _ATR_STOP = 3, "open", 0.0, 12.0
    if _ord:
        _rank = str((((pick.get("action") or {}).get("orders") or {}).get("ranking_actual")) or "c_all3")
        if _rank == "ridge_excess":
            _basis = ("排序 = Ridge 预测 T+3 相对上证超额；排除震荡市。"
                      "干净口径滚动样本外：2025H1 +16.8%、2025H2 +77.9%、2026 +5.2%，"
                      "合计 +124.2% / 最大回撤 21.5%（题材池含成分快照前视，非实盘收益）。")
        else:
            _basis = ("排序 = 贴均线 + 成交额大 + 放量（c_all3，模型降级）。"
                      "持 3 日全窗 +32.7%、样本外 +27.7%；排除震荡市后 +61.5% / +50.2%。")
        # ★ 2026-11-16（用户口径）：盘中推荐用**当下快照价**可成交，不再只写「次日开盘」。
        _is_intraday = any((_o.get("intraday_entry") or {}).get("price") for _o in _ord)
        _buy_label = "盘中即时价" if _is_intraday else "开盘价"
        _head = [f"## ★ 今日推荐（{len(_ord)} 只 · {_buy_label}买入 · 持有 {_HD} 日）", "",
                 f"> {_basis} ⚠ 历史回测不代表未来，单笔可能亏损。", ""]
        if _is_intraday:
            _head += ["> ⚠ **盘中口径**：以下买入价为生成时刻的实时快照价，可即时成交；"
                      "回测验证过的执行口径是「次日开盘」，盘中即时买入**未单独回测**。", ""]
        for _i, _o in enumerate(_ord, 1):
            _score = _o.get("excess_score")
            _score_txt = f"｜预测超额 {_score:+.2f}%（模型估计）" if isinstance(_score, (int, float)) else ""
            _ie = _o.get("intraday_entry") or {}
            _buy_line = (f"- **买入**：盘中即时价 **{_ie.get('price')}**（快照 {_ie.get('quote_ts') or '—'}；"
                         f"可立即成交，未回测口径）\n"
                         f"- 若按回测口径：次日开盘价买入" if _ie.get("price")
                         else "- **买入**：次日开盘价（竞价挂高价确保成交）")
            _head += [
                f"**{_i}. {_o.get('name')}（{_o.get('ts_code')}）** ｜ 题材 **{_o.get('theme')}**{_score_txt}",
                _buy_line + f"｜**持有 {_HD} 个交易日**后卖出",
                (f"｜**保护性止损 {_o.get('stop_price') or _practical_stop(_o.get('last_close'))}**"
                 f"（−{_STOP:.0f}%，跌破即走）" if _STOP > 0
                 else f"｜**不设保护止损**（计划另含 {_ATR_STOP:.0f}ATR 灾难止损）"),
                "",
            ]
        # ★ 2026-11-11：退潮期题材提示（用户要求「看着操作」，不自动卖出）
        _fade = [(t, d.get("count") or 0)
                 for t, d in ((pick.get("result") or {}).get("themes") or {}).items()
                 if str(d.get("stage_cn") or "") == "退潮期"]
        if _fade:
            _head += ["- **退潮**：" + "｜".join(f"{t}（{c} 条）" for t, c in _fade[:3]),
                      "  → 持仓若在此题材，考虑减仓", ""]
        _op = (f"- 操作：**盘中即时价买入**（快照价，可立即成交）→ 持 {_HD} 日"
               f"{'开盘' if _EXIT == 'open' else '收盘'}卖" if _is_intraday
               else f"- 操作：T+1 开盘买（下一交易日）→ 持 {_HD} 日"
                    f"{'开盘' if _EXIT == 'open' else '收盘'}卖")
        _head += [_op
                  + ("；盘中跌破止损位提前走" if _STOP > 0
                     else f"（不设保护止损；计划另含 {_ATR_STOP:.0f}ATR 灾难止损）"),
                  "- 说明：当日名单以**盘前首次推送**为准；盘后重跑可能因数据刷新而不同，仅作复核。",
                  "", "---", ""]
    else:
        # ★ 2026-11-06：0 只要能说清原因（震荡市过滤 / 真没票），
        #   否则会被误读成"今天没机会"。
        _sk = str((((pick.get("action") or {}).get("orders") or {}).get("skip_reason")) or "")
        _why = _sk or "题材阶段或风险预算不满足（非环境过滤）"
        _head = ["## ★ 今日推荐", "",
                 "**今日不买（0 只）。**", "",
                 f"> {_why}", "", "---", ""]
    # ★★ 2026-11-06（用户反馈「隔夜美股大跌怎么没在推送里」）：
    #   外盘信号原先只写进 stdout 结论和 HTML，**推送总表（本函数）完全没有** ——
    #   而用户收到的正是这一份 ⇒ 等于没推。
    #   ⚠ 必须放在 if/else 之后：上面两个分支是 `_head = [...]`（赋值，不是追加），
    #     写在前面会被整段覆盖掉（本 bug 当天犯了两次）。
    _ov = pick.get("overnight") or {}
    if _ov.get("alert") and _ov.get("note"):
        _head = [f"> 🌐 {_ov['note']}", ""] + _head

    # ★ 2026-11-04（方案 B）：盘前重算版存在时，报告顶部必须说明「以哪一版为准」，
    #   否则读者会拿首版（昨晚）与本次推送（今早）对不上而怀疑系统。
    _pp_note: list[str] = []
    _pp = pick.get("theme_pick_preopen") or {}
    if _pp.get("authoritative"):
        import os as _os2
        _pp_name = _os2.path.basename(str(_pp.get("path") or ""))
        _fv_name = _os2.path.basename(str(_pp.get("first_version") or ""))
        _pp_note = [
            f"> ⚠ **本次为盘前重算版**（含今日早间舆情）：口径产物另存 `{_pp_name}`，"
            f"**执行以本版为准**；同信号日首版 `{_fv_name}` 按「跨日不覆写」保留，"
            f"两份不一致属正常（消息更新后重算）。",
            "",
        ]
    _tblwarn = ("> ⚠ **以下为候选全集，未按题材去重**（同题材最多 3 只）⇒ 仅供了解，**不建议全买**；执行请按上方「今日推荐」。", "")
    lines = _pp_note + _head + list(_tblwarn) + [SHAPE_HEADER, divider_for(SHAPE_HEADER)] + rows
    lines.append("")
    lines.append("**入选依据**：量价筛选（未涨停 / 放量 / 涨幅区间 / 流通盘 / 成交额 / 距 MA20）"
                 "＋**风险预算**（止损 ≤75%、止盈 ≥10%）。")
    lines.append("")
    lines.append("**四条件（参考列，不参与入选）**：现价在买区内 **%d 只**｜ROE>0 且净利>0 **%d 只**"
                 "｜经营现金流>0 **%d 只**｜PE 三年分位<50 **%d 只**｜四条同时成立 **%d 只**（共 %d 只）。"
                 % (stat["a"], stat["b"], stat["c"], stat["d"], stat["all"], stat["n"]))
    return "\n".join(lines)


def _load_json(path: str) -> dict:
    import io as _io
    import json as _json
    try:
        with _io.open(path, encoding="utf-8") as f:
            return _json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def dump_daily(pick_path: str, analysis_path: str | None = None,
               ladder_path: str | None = None,
               out_dir: str = "data/live") -> str | None:
    """★ 2026-10-30：把当日「首选 + 全部候选」落档为 data/live/daily_<**运行日**>.json。

    ★ 2026-11-03 更正文档（行为不变）：文件名用的是**运行日**，不是信号日。
      原因见下方注释：盘前跑（T 日 08:30）的 signal_date 是 T-1，按信号日命名会覆盖
      T-1 的收盘定稿档。信号日已存进 payload 的 `signal_date` 字段，不会歧义。

    设计要点（踩过的坑）：
    1. **候选名单必须取自 pick 产物**，不能用 analysis.json 的 stocks 过滤 ——
       历史回溯时那批票早已不在其中，会被整批跳过（实测 9 只→0 只）。
    2. **`in_zone` 由 pick 自带的 `last_close` 与 `buy_low/buy_high` 计算**，不依赖 analysis。
    3. **四条件复用 `build_rows` 已算好的结果**（`_DETAIL`），避免自己再实现一套判据；
       匹配不到（历史票）则填 `null`，**绝不猜**。
    """
    import datetime as _dt
    import io as _io
    import json as _json
    import os as _os

    pick = _load_json(pick_path)
    res = (pick.get("result") or {})
    recs = res.get("buy_recommendations") or []
    sig = str(res.get("as_of") or pick.get("as_of") or "")
    if not sig:
        return None

    # 让 build_rows 跑一遍，拿到"当前 analysis 能匹配到"的准确四条件
    _DETAIL.clear()
    if analysis_path:
        try:
            render(pick_path, analysis_path, ladder_path)
        except Exception as _e:  # noqa: BLE001
            print("[pick_table] ⚠ 建档时渲染失败（%s）⇒ 四条件可能缺失" % type(_e).__name__,
                  file=sys.stderr)
    accurate = {d["ts_code"]: d for d in _DETAIL}

    cands = []
    for r in recs:
        code = r.get("ts_code")
        if not code:
            continue
        d = accurate.get(code)
        inz = None
        try:
            lo, hi, px = float(r["buy_low"]), float(r["buy_high"]), float(r["last_close"])
            inz = bool(lo <= px <= hi)
        except (KeyError, TypeError, ValueError):
            inz = None      # 买区/现价缺字段 ⇒ 明确置 None（不猜）
        if d:
            cands.append({**d, "in_zone": inz if inz is not None else d.get("in_zone")})
        else:
            cands.append({
                "ts_code": code, "name": r.get("name"), "theme": r.get("theme"),
                "price": r.get("last_close"),
                "buy_low": r.get("buy_low"), "buy_high": r.get("buy_high"),
                "in_zone": inz,
                "checks": {"zone": inz, "quality": None, "cash": None, "pe": None},
                "hit": None, "shapes": {"n": None, "p6": None, "u": None},
                "nshape": None,
                "stop_loss": r.get("stop_loss"), "take_profit": r.get("take_profit_1"),
                "checks_available": False,
            })

    scored = [c for c in cands if c.get("hit") is not None]
    best = None
    # ★ 只有**全部候选**的四条件都算得出来，best 才可信；
    #   历史回溯时只剩 1~2 只能匹配 ⇒ 强行给 best 会严重失真（实测把 2/4 的票顶成首选）
    #   覆盖率 ≥80% 才给 best（并把覆盖率写进产物，便于判断可信度）
    _cov = (len(scored) / len(cands)) if cands else 0.0
    if scored and _cov >= 0.8:
        def _gap(c):
            try:
                return abs(float(c["price"]) - float(c["buy_high"])) / float(c["buy_high"])
            except (TypeError, ValueError, ZeroDivisionError):
                return 9.0
        best = sorted(scored, key=lambda c: (-c["hit"], -(c.get("nshape") or 0), _gap(c), c["ts_code"]))[0]

    _root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    _out = _os.path.join(_root, out_dir)
    _os.makedirs(_out, exist_ok=True)
    payload = {
        "run_date": _dt.datetime.now().strftime("%Y%m%d"),
        "signal_date": sig,
        "generated_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pick_file": _os.path.basename(pick_path),
        "n_cands": len(cands),
        "n_in_zone": sum(1 for c in cands if c.get("in_zone") is True),
        "n_checks_available": sum(1 for c in cands if c.get("checks_available")),
        "checks_coverage": round((sum(1 for c in cands if c.get("checks_available")) / len(cands)), 3) if cands else 0.0,
        "best_reliable": bool(best is not None),
        "best": best,
        # ★ 2026-11-03（用户口径）：每日首选 0–3 只，与 best 同源（都只取可下单名单）。
        # ⊘ 2026-11-05 起**不再展示**：首选样本外最差（+3.62% / Calmar 0.17），
        #   展示层已改为「挂单池（每题材 1 只）」。此字段仅作**事后审计存档**保留。
        #   落档是为了事后能回答"当时推了哪几只"——旧版只有单只 best，
        #   且 best 可能来自全候选（见 build_rows 注释）。
        "tops": list(_TOPS),
        "candidates": cands,
    }
    # ★ 文件名用「运行日」而非 signal_date：盘前跑（T 日 09:00）的 signal_date 是 T-1，
    #   若按 signal_date 命名会覆盖 T-1 的收盘定稿档。
    _run_day = _dt.datetime.now().strftime("%Y%m%d")
    fp = _os.path.join(_out, "daily_%s.json" % _run_day)

    # ★★ 2026-10-30（用户口径）：**首选以「早上定时任务」那次为准**。
    #   一天可能跑很多次（盘前/盘中/收盘），但盘中会因官方数据未发布而得 0 候选、
    #   或舆情变化导致名单漂移 —— 若每次都改 best，用户"按当时推荐下单"的依据就没了。
    #   ⇒ 规则：
    #     1. 档案已存在且有 best ⇒ **保留首次 best**（后续只更新候选明细）
    #     2. 本次候选数 < 已存 ⇒ **整档不覆盖**（防空档冲掉有效档）
    if _os.path.exists(fp):
        try:
            with _io.open(fp, encoding="utf-8") as _f:
                _od = _json.load(_f)
            if (payload["n_cands"] or 0) < (_od.get("n_cands") or 0):
                print("[pick_table] ↺ 本次候选 %d < 已存 %d ⇒ 保留原档不覆盖"
                      % (payload["n_cands"], _od.get("n_cands") or 0), file=sys.stderr)
                return fp
            if _od.get("best") is not None:
                _lb = _od["best"]
                _codes = {str(c.get("ts_code")) for c in cands}
                if str((_lb or {}).get("ts_code")) in _codes:
                    payload["best"] = _lb
                    payload["best_locked"] = True
                    payload["best_locked_from"] = _od.get("generated_at")
                    print("[pick_table] 🔒 首选已锁定为 %s（%s），本次不改"
                          % ((_lb or {}).get("name"), _od.get("generated_at")),
                          file=sys.stderr)
                else:
                    # ★★ 2026-11-05 修 bug（用户实测：1030~1105 连续 5 天「首选」不在「可下单」清单里）：
                    #   原逻辑无条件保留首次 best，但**可下单清单每轮都会变**（盘中舆情/阶段漂移），
                    #   于是锁定的 best 与当日清单脱钩 —— 推荐了一只当天已不可买的票。
                    #   ⇒ 锁定只在「该票仍在当前可下单清单内」时生效；否则按当前清单重选并留痕。
                    payload["best"] = best
                    payload["best_relocked"] = True
                    payload["best_prev"] = {
                        "ts_code": (_lb or {}).get("ts_code"),
                        "name": (_lb or {}).get("name"),
                        "locked_from": _od.get("generated_at"),
                    }
                    print("[pick_table] ⚠ 锁定的首选 %s 已不在当前可下单清单 ⇒ 按当前清单重选为 %s"
                          % ((_lb or {}).get("name"), (best or {}).get("name")),
                          file=sys.stderr)
        except Exception as _e:  # noqa: BLE001
            print("[pick_table] ⚠ 旧档不可读（%s）⇒ 直接覆盖" % type(_e).__name__, file=sys.stderr)

    # ★ 归档 analysis（**首次为准**，后续不覆盖）：否则"四条件"永远只有当天可见。
    #   ⚠ 必须校验 `stocks` 非空：盘中跑常产出**空壳** analysis（0 只），
    #   若无脑归档会把盘前那份完整的冲掉（实测 10-30 09:29 归档出 83 字节空档）。
    if analysis_path and _os.path.exists(analysis_path):
        _arch = _os.path.join(_out, "analysis_%s.json" % _run_day)
        _n_stocks = 0
        try:
            with _io.open(analysis_path, encoding="utf-8") as _af:
                _n_stocks = len((_json.load(_af).get("stocks") or []))
        except Exception as _e:  # noqa: BLE001
            print("[pick_table] ⚠ analysis 不可读（%s）⇒ 跳过归档" % type(_e).__name__,
                  file=sys.stderr)
        if _n_stocks <= 0:
            print("[pick_table] ↺ analysis 为空壳（0 只）⇒ 不归档（保护已有快照）",
                  file=sys.stderr)
        elif not _os.path.exists(_arch):
            try:
                import shutil as _sh
                _sh.copy2(analysis_path, _arch)
                print("[pick_table] ▣ 已归档分析快照 %s（%d 只）"
                      % (_os.path.basename(_arch), _n_stocks), file=sys.stderr)
            except Exception as _e:  # noqa: BLE001
                print("[pick_table] ⚠ 归档 analysis 失败（%s）" % type(_e).__name__,
                      file=sys.stderr)
    with _io.open(fp, "w", encoding="utf-8") as f:
        _json.dump(payload, f, ensure_ascii=False, indent=2)
    return fp


def _sorted_best() -> dict | None:
    if not _DETAIL:
        return None
    rows = sorted(_DETAIL, key=lambda d: (-d["hit"], -d["nshape"], d["ts_code"]))
    return {"code": rows[0]["ts_code"]}


def main() -> int:
    ap = argparse.ArgumentParser(description="个股推荐总表（唯一展示口径）")
    ap.add_argument("--pick", default="", help="pick 产物 JSON；缺省按 generated_at 取最新")
    ap.add_argument("--analysis", default="data/panorama/analysis.json")
    ap.add_argument("--ladder", default=None, help="梯队快照；缺省按 as_of 自动找")
    ap.add_argument("--out", default="", help="落盘路径（默认只打 stdout）")
    a = ap.parse_args()

    pick_path = a.pick or _pick_latest()
    print("[pick_table] pick=%s" % pick_path, file=sys.stderr)
    md = render(pick_path, a.analysis, a.ladder)
    if a.out:
        with io.open(a.out, "w", encoding="utf-8") as f:
            f.write(md + "\n")
        print("[pick_table] → %s" % a.out, file=sys.stderr)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
