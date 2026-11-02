#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可交易性约束回测：把「理论收益」压成「实盘可执行收益」。

分组（P1 扩展后）
------------------
- **A**   追涨停：启动日买入已涨停股
- **B**   低吸放量（3 条）：未涨停 + 涨幅 2~7% + 换手 ≥3%   ← 旧口径
- **B2**  ★ 线上 `scripts/low_absorb.py` 完整 7 条规则（在本文件内等价实现）
- **B2T** ★ 同 B2，但按线上打分函数排序取 top-N（= 线上真实取数方式）
- **C**   板块等权基准

> **为什么必须补 B2/B2T**：线上主推路径用的是 `low_absorb.py`，它比旧 B 组多四条约束
> （成交额≥5日均额1.2倍 / 换手2~15% / 流通≥30亿 / 距MA20≥−3%）。此前从未验证过。
> B2 用**与 B 相同的确定性抽样**（apples-to-apples，只隔离「规则条数」的影响）；
> B2T 用线上打分排序（忠实还原线上取数），二者差异即「打分选股」的增量。

为什么必须做
------------
v2 全样本显示 B（低吸放量）显著优于 A（追涨停）—— 但那是**理想口径**：
只要 T+1 开盘有价就假设能买到、T+1+5 收盘有价就假设能卖掉。

实盘里至少四个摩擦会让它打折，甚至反转：
  1. **一字涨停买不进**：T+1 开盘即涨停封死（open==high==low），挂单排不上。
     这对 A 组（追涨停）伤害最大 —— 强的那部分标的恰恰买不到 ⇒ 幸存者偏差的反面。
  2. **一字跌停卖不出**：T+1+5 收盘跌停封死，卖不掉，实际要拖到下一日 ⇒ 收益更差。
  3. **流动性不足**：成交额太小（< 5000 万），冲击成本高、滑点大。
  4. **ST / 停牌**：本回测已限定主板非 ST 前缀，停牌日无行情自然被剔除。

口径设计（三档）
----------------
- **理想口径 (ideal)**：v2 原样，不做任何过滤（= 上界，不可实现）
- **可执行口径 (exec)**：剔除「T+1 买入日一字涨停」+「T+1+5 卖出日一字跌停」+ 流动性不足
- **保守口径 (conservative)**：在 exec 基础上，对剩余样本扣固定滑点（单边 0.15%，合计 0.3%）

★ 关键判据：如果 B−A 的优势在 exec 口径下仍显著，结论才真的可用。
"""
from __future__ import annotations

import bisect
import json
import pickle
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, MAIN_BOARD_PREFIX, resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC  # noqa: E402
from quant.screen.sampling import stable_sample  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
CACHE_DIR = RESULT_DIR / "cache"
RESULT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

MIN_AMOUNT = 50_000.0      # 成交额门槛：tushare daily.amount 单位为「千元」，50000 千元 = 5000 万元
SLIPPAGE_PCT = 0.30        # 双边滑点+冲击成本估算（%）
ONE_WORD_TOL = 0.005       # 一字板判定容差（0.5%）：|open-high|/open 与 |open-low|/open 均小于它

# ---- 线上 scripts/low_absorb.py 的阈值（★ 必须与线上文件保持逐字一致）----
LA_MAX_ABS_PCT_LO = -1.0   # 线上：涨幅下界 -1%（未涨停且留空间）
LA_MAX_ABS_PCT_HI = 7.0    # 线上：涨幅上界 +7%
LA_MIN_CIRC_YI = 30.0      # 线上：流通市值 ≥ 30 亿（daily_basic.circ_mv 单位万元 → /1e4）
LA_MIN_AMT_YI = 2.0        # 线上：成交额 ≥ 2 亿（daily.amount 单位千元 → /1e5）
LA_VOL_RATIO = 1.2         # 线上：成交额 ≥ 5 日均额的 1.2 倍
LA_TOR_LO, LA_TOR_HI = 2.0, 15.0   # 线上：换手率 2% ~ 15%
LA_DIST_MA20 = -3.0        # 线上：距 MA20 ≥ -3%
LA_MIN_HIST = 21           # 线上：至少需要 21 根日线才能算 MA20 + 5 日均额

# 分组顺序与显示名（A/B 为旧口径，B2/B2T 为线上 low_absorb 口径，C 为基准）
GROUP_LABELS: tuple[tuple[str, str], ...] = (
    ("A", "A_追涨停"),
    ("B", "B_低吸放量_3条"),
    ("B2", "B2_线上low_absorb_7条"),
    ("B2T", "B2T_线上打分Top"),
    ("C", "C_板块等权基准"),
)


def _pro():
    from datahub.rate_limit import get_pro
    return get_pro()


def _tstat(xs: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    m = statistics.mean(xs)
    sd = statistics.stdev(xs)
    return m / (sd / (n ** 0.5)) if sd else 0.0


def _ttest2(a: list[float], b: list[float]) -> float:
    if len(a) < 3 or len(b) < 3:
        return 0.0
    ma, mb = statistics.mean(a), statistics.mean(b)
    va, vb = statistics.variance(a) / len(a), statistics.variance(b) / len(b)
    denom = (va + vb) ** 0.5
    return (ma - mb) / denom if denom else 0.0


def _stat(name: str, xs: list[float]) -> dict:
    if not xs:
        return {"group": name, "n": 0}
    s = sorted(xs)
    return {
        "group": name, "n": len(xs),
        "mean": round(statistics.mean(xs), 3),
        "median": round(statistics.median(xs), 3),
        "stdev": round(statistics.stdev(xs), 3) if len(xs) > 1 else 0.0,
        "win_rate": round(100 * sum(1 for x in xs if x > 0) / len(xs), 1),
        "p25": round(s[int(len(s) * 0.25)], 2),
        "p75": round(s[int(len(s) * 0.75)], 2),
        "p90": round(s[int(len(s) * 0.90)], 2),
        "t_stat": round(_tstat(xs), 2),
    }


def _stable_sample(pop, k: int) -> list[str]:
    """确定性抽样 —— 实现已抽到 `quant/screen/sampling.stable_sample`。

    ★ 抽出去的原因：这段逻辑原先在本文件与 `backtest_ab_v2.py` 各写一份，
      2026-09-30 线上 `low_absorb.py` 也需要第三份（改用抽样取票）。
      三份实现必然漂移，而漂移的后果是**线上口径 ≠ 回测口径**。
      保留本别名是为了不改动下方调用点，且自检会断言两者输出逐位一致。
    """
    return stable_sample(pop, k)


def load_market(pro, days: list[str]) -> dict:
    """按交易日批量拉全市场，含 amount / high / low（可交易性判定所需）。

    与 v2 的 market_*.pkl 分开缓存，避免破坏已有缓存。
    """
    cache_f = CACHE_DIR / f"marketx_{days[0]}_{days[-1]}.pkl"
    if cache_f.exists():
        try:
            with cache_f.open("rb") as f:
                d = pickle.load(f)
            if len(d) >= len(days) * 0.9:
                print(f"[tx] 命中行情缓存（{len(d)} 天）", file=sys.stderr)
                return d
        except Exception as e:  # noqa: BLE001
            # ★ P1-2：损坏的 395MB 缓存原先静默按未命中处理 ⇒ 白重拉一遍还查不出原因。
            print(f"[tx] 行情缓存损坏（按未命中处理）{cache_f.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)

    out: dict[str, dict] = {}
    for i, d in enumerate(days):
        try:
            dl = pro.daily(trade_date=d)
            bs = pro.daily_basic(trade_date=d, fields="ts_code,turnover_rate,circ_mv")
        except Exception as e:  # noqa: BLE001
            print(f"[tx] {d} 失败: {str(e)[:60]}", file=sys.stderr)
            continue
        if not len(dl):
            continue
        tor, cmv = {}, {}
        if len(bs):
            tor = {str(r["ts_code"]): float(r.get("turnover_rate") or 0)
                   for _, r in bs.iterrows()}
            cmv = {str(r["ts_code"]): float(r.get("circ_mv") or 0)
                   for _, r in bs.iterrows()}
        m = {}
        for _, r in dl.iterrows():
            c = str(r["ts_code"])
            m[c] = {
                "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "pre_close": float(r.get("pre_close") or 0),
                "pct_chg": float(r.get("pct_chg") or 0),
                "amount": float(r.get("amount") or 0),
                "turnover_rate": tor.get(c, 0.0),
                "circ_mv": cmv.get(c, 0.0),
            }
        out[d] = m
        if (i + 1) % 100 == 0:
            print(f"[tx] 行情已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    # ★ 2026-10-01（P1-2）：原先 `except Exception: pass` —— 395MB 行情缓存写失败
    #   完全无声，表现为「下次跑又要重拉」而无从排查。统一走 BC.dump_pickle。
    BC.dump_pickle(cache_f, out, tag="tx")
    return out


def load_limits(pro, days: list[str]) -> dict:
    """涨停(U) + 跌停(D) 名单。一字板需靠行情 high/low 自判。"""
    cache_f = CACHE_DIR / f"limits_{days[0]}_{days[-1]}.pkl"
    if cache_f.exists():
        try:
            with cache_f.open("rb") as f:
                d = pickle.load(f)
            if len(d) >= len(days) * 0.9:
                print(f"[tx] 命中涨停缓存（{len(d)} 天）", file=sys.stderr)
                return d
        except Exception as e:  # noqa: BLE001
            # ★ P1-2：缓存损坏不再静默。
            print(f"[tx] 涨停缓存损坏（按未命中处理）{cache_f.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
    out: dict[str, set] = {}
    for i, d in enumerate(days):
        try:
            df = pro.limit_list_d(trade_date=d, limit_type="U")
            out[d] = set(str(c) for c in df["ts_code"]) if len(df) else set()
        except Exception:  # noqa: BLE001
            out[d] = set()
        if (i + 1) % 100 == 0:
            print(f"[tx] 涨停已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    # ★ 2026-10-01（P1-2）：写盘失败不再静默。
    BC.dump_pickle(cache_f, out, tag="tx")
    return out


def pick_themes(pro, min_members: int = 20, max_members: int = 200,
                max_themes: int = 40,
                segs: tuple[str, ...] | None = None
                ) -> list[tuple[str, str, int]]:
    """选题材池。

    `segs`：限定**段位**（ts_code 前 3 位）。默认 `("885","886","881","884")` = 大颗粒概念/行业，
            这是 2026-09 定稿口径（成分中位 ~175 只）。
    ★ 2026-10-22：新增该参数，用于 A/B 验证「题材粒度」假设——
      传 `("865","875")` 可得到**细分概念**（成分中位 9~13 只），才是龙头战队的梯队载体。
      ⚠️ 改这个不改变任何判定逻辑，只改变"从哪些题材里找票"。
    """
    try:
        df = pro.ths_index()
    except Exception:  # noqa: BLE001
        return []
    if not len(df):
        return []
    if "type" in df.columns:
        df = df[df["type"].astype(str) == "N"]
    _segs = tuple(segs) if segs else ("885", "886", "881", "884")
    concept = df[df["ts_code"].astype(str).str[:3].isin(_segs)]
    out = []
    for _, r in concept.iterrows():
        # ★ 2026-10-22：`count` 在 865/875 段位存在 NaN ⇒ `int(nan)` 抛 ValueError。
        #   原代码 `int(r.get("count") or 0)` 挡不住 NaN（NaN 是 truthy），A 池因 count 齐全未暴露。
        _c = r.get("count")
        n = int(_c) if (_c is not None and _c == _c) else 0
        if min_members <= n <= max_members:
            out.append((str(r["ts_code"]), str(r["name"]), n))
    out.sort(key=lambda x: -x[2])
    return out[:max_themes]


def members_of(pro, ths_code: str, cache: dict) -> set[str]:
    if ths_code in cache:
        return cache[ths_code]
    try:
        df = pro.ths_member(ts_code=ths_code)
        s = set(str(c) for c in df["con_code"]) if len(df) else set()
    except Exception:  # noqa: BLE001
        s = set()
    cache[ths_code] = s
    return s


def market_regime(pro, days: list[str], ma_win: int = 20) -> dict[str, str]:
    try:
        df = pro.index_daily(ts_code="000001.SH",
                             start_date=days[0], end_date=days[-1])
    except Exception:  # noqa: BLE001
        return {}
    if not len(df):
        return {}
    df = df.sort_values("trade_date").reset_index(drop=True)
    closes = [float(x) for x in df["close"]]
    dates = [str(x) for x in df["trade_date"]]
    out: dict[str, str] = {}
    for i in range(len(dates)):
        if i < ma_win + 5:
            out[dates[i]] = "unknown"
            continue
        ma = sum(closes[i - ma_win + 1:i + 1]) / ma_win
        ma_prev = sum(closes[i - ma_win - 4:i - 4]) / ma_win
        c = closes[i]
        if c > ma and ma > ma_prev:
            out[dates[i]] = "up"
        elif c < ma and ma < ma_prev:
            out[dates[i]] = "down"
        else:
            out[dates[i]] = "range"
    return out


def _is_one_word(row: dict) -> bool:
    """一字板：open≈high≈low（全天几乎一个价）。"""
    o = row.get("open") or 0
    if o <= 0:
        return False
    h, l = row.get("high") or 0, row.get("low") or 0
    return (abs(h - o) / o <= ONE_WORD_TOL) and (abs(o - l) / o <= ONE_WORD_TOL)


def _find_sell_day(mkt: dict, days: list[str], c: str, start_idx: int,
                   max_extend: int = 10) -> tuple[int, float, int] | None:
    """从 start_idx 起找第一个「可卖出」的交易日（非一字跌停）。

    返回 (day_index, close, extended_days)；找不到返回 None。
    ★ 这是严格卖出端的核心：一字跌停当天卖不掉，必须顺延到下一个可卖日，
      而不是简单剔除（剔除 = 假装没这笔交易 = 偏乐观）。
    """
    for k in range(max_extend + 1):
        di = start_idx + k
        if di >= len(days):
            return None
        row = mkt.get(days[di], {}).get(c)
        if not row:
            continue
        # 一字跌停 → 卖不出，继续顺延
        if _is_one_word(row) and (row.get("pct_chg") or 0) < 0:
            continue
        return di, row["close"], k
    return None


def la_check(pct: float, circ_yi: float, amt_yi: float, tor: float,
             hist_amts: list[float], hist_closes: list[float], pos: int) -> str:
    """★ 线上 `scripts/low_absorb.py` 7 条规则的等价实现（逐条对齐，顺序一致）。

    args:
        pct         信号日涨跌幅（%）
        circ_yi     流通市值（亿元）
        amt_yi      信号日成交额（亿元）
        tor         信号日换手率（%）
        hist_amts   该股按日期升序的成交额序列（千元，tushare 原单位）
        hist_closes 该股按日期升序的收盘价序列
        pos         信号日在上述序列中的下标（= 该股当日行情所在位置）

    returns:
        '' 表示全部通过；否则返回被哪一条规则拦下（用于漏斗统计）。
    """
    # 条件2：涨幅在 -1% ~ +7%（留空间，不追高也不接刀）
    if pct < LA_MAX_ABS_PCT_LO or pct > LA_MAX_ABS_PCT_HI:
        return "pct_range"
    # 条件6：流通市值 ≥ 30 亿
    if circ_yi < LA_MIN_CIRC_YI:
        return "circ_mv"
    # 线上额外的成交额下限 2 亿
    if amt_yi < LA_MIN_AMT_YI:
        return "amount"
    # 线上：len(closes) < 21 直接跳过
    if pos + 1 < LA_MIN_HIST:
        return "hist_short"
    amt5 = sum(hist_amts[pos - 5:pos]) / 5.0
    if amt5 <= 0:
        return "hist_short"
    # 条件3：放量 —— 成交额 ≥ 5 日均额的 1.2 倍
    if hist_amts[pos] / amt5 < LA_VOL_RATIO:
        return "vol_ratio"
    # 条件4：换手健康 2% ~ 15%
    if not (LA_TOR_LO <= tor <= LA_TOR_HI):
        return "turnover"
    ma20 = sum(hist_closes[pos - 19:pos + 1]) / 20.0
    if ma20 <= 0:
        return "hist_short"
    # 条件5：站上 MA20 或距 MA20 ≥ -3%
    if (hist_closes[pos] / ma20 - 1) * 100 < LA_DIST_MA20:
        return "dist_ma20"
    return ""


def la_score(pct: float, circ_yi: float, amt_yi: float, tor: float,
             hist_amts: list[float], hist_closes: list[float], pos: int) -> float:
    """★ 线上 `scripts/low_absorb.py` 的打分函数（逐条等价）。用于 B2T 的排序。"""
    amt5 = sum(hist_amts[pos - 5:pos]) / 5.0 if pos >= 5 else 0.0
    vr = hist_amts[pos] / amt5 if amt5 else 0.0
    ma20 = sum(hist_closes[pos - 19:pos + 1]) / 20.0 if pos >= 19 else 0.0
    dist = (hist_closes[pos] / ma20 - 1) * 100 if ma20 else 0.0
    s = 0.0
    if vr >= 2.0:
        s += 3.0
    elif vr >= 1.5:
        s += 2.2
    else:
        s += 1.2
    if -1 <= pct <= 3:
        s += 2.0
    elif 3 < pct <= 5:
        s += 1.2
    else:
        s += 0.5
    if amt_yi >= 20:
        s += 1.5
    elif amt_yi >= 10:
        s += 1.0
    elif amt_yi >= 5:
        s += 0.5
    if 3 <= tor <= 10:
        s += 1.2
    elif tor <= 15:
        s += 0.6
    if dist >= 0:
        s += 1.0
    else:
        s += 0.3
    if circ_yi >= 200:
        s += 0.8
    elif circ_yi >= 100:
        s += 0.5
    return s


def run(start: str = "20240101", end: str | None = None,
        hold_days: int = 5, min_limit: int = 3, max_themes: int = 40,
        per_theme_cap: int = 8, min_amount: float = MIN_AMOUNT,
        slippage: float = SLIPPAGE_PCT) -> dict:
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = _pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[tx] 交易日 {len(days)} 天 {days[0]}~{days[-1]}", file=sys.stderr)

    mkt = load_market(pro, days)
    lims = load_limits(pro, days)
    days = [d for d in days if d in mkt]
    print(f"[tx] 有效行情日 {len(days)} 天", file=sys.stderr)

    # ★ B2/B2T 需要「5 日均额」与「MA20」→ 按需构建每只票的按日序列（惰性 + 缓存）
    _hist_cache: dict[str, dict] = {}

    def code_hist(c: str) -> dict:
        h = _hist_cache.get(c)
        if h is not None:
            return h
        idxs: list[int] = []
        amts: list[float] = []
        closes: list[float] = []
        for di, d in enumerate(days):
            r = mkt.get(d, {}).get(c)
            if not r:
                continue
            idxs.append(di)
            amts.append(r["amount"] or 0.0)
            closes.append(r["close"] or 0.0)
        h = {"idx": idxs, "amt": amts, "close": closes}
        _hist_cache[c] = h
        return h

    def la_eval(c: str, i: int, row: dict) -> tuple[str, float]:
        """返回 (拦截原因, 线上打分)。'' 表示通过。"""
        h = code_hist(c)
        pos = bisect.bisect_left(h["idx"], i)
        if pos >= len(h["idx"]) or h["idx"][pos] != i:
            return "no_row", 0.0
        pct = row["pct_chg"]
        circ_yi = (row["circ_mv"] or 0) / 1e4
        amt_yi = (row["amount"] or 0) / 1e5
        tor = row["turnover_rate"]
        why = la_check(pct, circ_yi, amt_yi, tor, h["amt"], h["close"], pos)
        if why:
            return why, 0.0
        return "", la_score(pct, circ_yi, amt_yi, tor, h["amt"], h["close"], pos)

    themes = pick_themes(pro, max_themes=max_themes)
    mcache: dict[str, set] = {}
    th_members = {}
    for code, name, _n in themes:
        s = {c for c in members_of(pro, code, mcache)
             if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}
        if len(s) >= 10:
            th_members[name] = s
    print(f"[tx] 有效板块 {len(th_members)} 个", file=sys.stderr)

    regime = market_regime(pro, days)

    # 四档口径分别累积
    # ideal : 不过滤
    # exec  : 剔除一字涨停买不进 + 流动性不足；卖不掉的一字跌停**剔除**（旧，偏乐观）
    # strict: 同 exec，但卖不掉的一字跌停**顺延到下一个可卖日**（严格，本轮回补）
    # cons  : strict 基础上再扣滑点
    buckets = {k: defaultdict(list) for k in ("ideal", "exec", "strict", "cons")}
    rejects: dict[str, int] = defaultdict(int)
    # B2 规则漏斗：记录每条线上规则拦下多少候选（对齐 low_absorb 的 blocked 列表）
    funnel2: dict[str, int] = defaultdict(int)
    by_regime_strict: dict[str, dict] = defaultdict(lambda: defaultdict(list))

    def trade(c: str, i: int, n: int) -> dict | None:
        """评估一笔交易，同时给出 exec（剔除）与 strict（顺延）两种口径的收益。

        返回 {ret, ret_strict, buy_ok, sell_one_word, extended, illiquid}
        - ret          : 理想收益（忽略一切摩擦）
        - ret_strict   : 卖不掉时顺延到下一个可卖日的收益（严格）
        - buy_ok       : 买入日是否可买入（非一字涨停）
        - illiquid     : 买入日是否流动性不足
        """
        bi, si = i + 1, i + 1 + n
        if bi >= len(days):
            return None
        bd = days[bi]
        mb = mkt.get(bd, {}).get(c)
        if not mb:
            return None
        b = mb["open"]
        if not b:
            return None

        buy_ok = not (_is_one_word(mb) and (mb.get("pct_chg") or 0) > 0)
        illiquid = (mb.get("amount") or 0) < min_amount

        # 理想：直接看 T+1+n 收盘
        ms = mkt.get(days[si], {}).get(c) if si < len(days) else None
        ret = (ms["close"] / b - 1) * 100 if ms else None

        # 严格：从 T+1+n 起找第一个可卖日
        sell_one_word = bool(ms and _is_one_word(ms) and (ms.get("pct_chg") or 0) < 0)
        extended, ret_strict = 0, ret
        if si < len(days):
            got = _find_sell_day(mkt, days, c, si)
            if got is None:
                ret_strict = ret          # 无法顺延（超期/退市）→ 退回理想值并计入风险
            else:
                _, sc, extended = got
                ret_strict = (sc / b - 1) * 100
        return {"ret": ret, "ret_strict": ret_strict, "buy_ok": buy_ok,
                "sell_one_word": sell_one_word, "extended": extended,
                "illiquid": illiquid}

    def acc(group: str, t: dict, reg: str) -> None:
        """把一个 trade 结果按四档口径累积。"""
        if t is None or t["ret"] is None:
            return
        rejects[f"{group}_total"] += 1
        buckets["ideal"][group].append(t["ret"])
        if not t["buy_ok"]:
            rejects[f"{group}_one_word"] += 1
            return
        if t["illiquid"]:
            rejects["illiquid"] += 1
            return
        # exec：卖不掉就剔除（旧口径，偏乐观）
        if not t["sell_one_word"]:
            buckets["exec"][group].append(t["ret"])
        else:
            rejects["sell_one_word_exec"] += 1
        # strict：卖不掉就顺延
        buckets["strict"][group].append(t["ret_strict"])
        buckets["cons"][group].append(t["ret_strict"] - slippage)
        by_regime_strict[reg][group].append(t["ret_strict"])
        if t["sell_one_word"]:
            rejects["sell_extended"] += 1
            rejects["extend_days_sum"] += t["extended"]

    n_signal_days = 0
    last_i = len(days) - hold_days - 2
    for i in range(last_i):
        d = days[i]
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        reg = regime.get(d, "unknown")
        day_sig = 0
        for th_name, mem in th_members.items():
            th_lim = lim & mem
            if len(th_lim) < min_limit:
                continue
            day_sig += 1
            # A：启动日已涨停（★ 抽样必须确定性，否则结论不可复现）
            for c in _stable_sample(th_lim, per_theme_cap):
                acc("A", trade(c, i, hold_days), reg)
            # B：启动日未涨停 + 涨幅 2~7% + 换手 >=3%
            cand = []
            for c in mem:
                if c in lim:
                    continue
                row = q.get(c)
                if not row:
                    continue
                if 2 <= row["pct_chg"] <= 7 and row["turnover_rate"] >= 3:
                    cand.append(c)
            for c in _stable_sample(cand, per_theme_cap):
                acc("B", trade(c, i, hold_days), reg)

            # B2 / B2T：★ 线上 scripts/low_absorb.py 的完整 7 条规则（P1 验证目标）
            #   B2  用与 B 相同的确定性抽样 → 只隔离「规则条数」的增量（apples-to-apples）
            #   B2T 按线上打分排序取 top → 忠实还原线上取数方式
            cand2: list[str] = []
            scored2: list[tuple[float, str]] = []
            for c in mem:
                if c in lim:              # 条件2：当日未涨停
                    continue
                row = q.get(c)
                if not row:
                    continue
                why, sc = la_eval(c, i, row)
                if why:
                    funnel2[why] += 1
                    continue
                cand2.append(c)
                scored2.append((sc, c))
            for c in _stable_sample(cand2, per_theme_cap):
                acc("B2", trade(c, i, hold_days), reg)
            scored2.sort(key=lambda t: (-t[0], t[1]))
            for _sc, c in scored2[:per_theme_cap]:
                acc("B2T", trade(c, i, hold_days), reg)

            # C：板块等权
            if day_sig <= 3:
                rs_ideal, rs_strict = [], []
                for c in _stable_sample(mem, 20):
                    t = trade(c, i, hold_days)
                    if t is None or t["ret"] is None:
                        continue
                    rs_ideal.append(t["ret"])
                    if t["buy_ok"] and not t["illiquid"]:
                        rs_strict.append(t["ret_strict"])
                if rs_ideal:
                    buckets["ideal"]["C"].append(statistics.mean(rs_ideal))
                if rs_strict:
                    buckets["strict"]["C"].append(statistics.mean(rs_strict))
                    buckets["exec"]["C"].append(statistics.mean(rs_strict))
                    buckets["cons"]["C"].append(statistics.mean(rs_strict) - slippage)
        if day_sig:
            n_signal_days += 1
        if (i + 1) % 100 == 0:
            print(f"[tx] 进度 {i+1}/{last_i}  启动日={n_signal_days} "
                  f"strictA={len(buckets['strict']['A'])} strictB={len(buckets['strict']['B'])}",
                  file=sys.stderr)

    def pack(bk: dict) -> dict:
        return {
            "groups": [_stat(lbl, bk[g]) for g, lbl in GROUP_LABELS],
            "welch_t_A_vs_B": round(_ttest2(bk["A"], bk["B"]), 2),
            "welch_t_A_vs_B2": round(_ttest2(bk["A"], bk["B2"]), 2),
            "welch_t_A_vs_B2T": round(_ttest2(bk["A"], bk["B2T"]), 2),
            "welch_t_B_vs_B2": round(_ttest2(bk["B"], bk["B2"]), 2),
            "welch_t_B_vs_B2T": round(_ttest2(bk["B"], bk["B2T"]), 2),
        }

    def wr(bk: dict, key: str) -> float:
        xs = bk[key]
        return round(100 * sum(1 for x in xs if x > 0) / len(xs), 1) if xs else 0.0

    out = {
        "window": {"start": start, "end": end, "hold_days": hold_days,
                   "min_limit_per_theme": min_limit,
                   "themes_effective": len(th_members),
                   "signal_days": n_signal_days,
                   # tushare daily.amount 单位为千元：50000 千元 = 5000 万元
                   "min_amount_wan": round(min_amount / 10, 1),   # 千元 → 万元
                   "slippage_pct": slippage},
        "ideal": pack(buckets["ideal"]),
        "exec": pack(buckets["exec"]),
        "strict": pack(buckets["strict"]),
        "cons": pack(buckets["cons"]),
        "rejects": {
            "A_total": rejects["A_total"], "B_total": rejects["B_total"],
            "B2_total": rejects["B2_total"], "B2T_total": rejects["B2T_total"],
            "A_one_word": rejects["A_one_word"], "B_one_word": rejects["B_one_word"],
            "B2_one_word": rejects["B2_one_word"], "B2T_one_word": rejects["B2T_one_word"],
            "sell_one_word_exec": rejects["sell_one_word_exec"],
            "sell_extended": rejects["sell_extended"],
            "extend_avg_days": round(rejects["extend_days_sum"] / rejects["sell_extended"], 2)
            if rejects["sell_extended"] else 0.0,
            "illiquid": rejects["illiquid"],
            "A_drop_rate": round(100 * rejects["A_one_word"] / rejects["A_total"], 2)
            if rejects["A_total"] else 0.0,
            "B_drop_rate": round(100 * rejects["B_one_word"] / rejects["B_total"], 2)
            if rejects["B_total"] else 0.0,
            "B2_drop_rate": round(100 * rejects["B2_one_word"] / rejects["B2_total"], 2)
            if rejects["B2_total"] else 0.0,
            "B2T_drop_rate": round(100 * rejects["B2T_one_word"] / rejects["B2T_total"], 2)
            if rejects["B2T_total"] else 0.0,
        },
        # B2 规则漏斗：每一条线上规则在「启动日 × 板块成分股」上拦下多少候选
        # （说明各条约束的边际作用；total_scanned 为进入漏斗的候选总数）
        "low_absorb_funnel": {
            "blocked_by_rule": dict(sorted(funnel2.items(), key=lambda kv: -kv[1])),
            "blocked_total": sum(funnel2.values()),
            "passed": rejects["B2_total"],
            "pass_rate_pct": round(
                100 * rejects["B2_total"] / max(1, rejects["B2_total"] + sum(funnel2.values())), 3),
        },
        "by_regime_strict": {
            k: {"A": _stat("A", v["A"]), "B": _stat("B", v["B"]),
                "B2": _stat("B2", v["B2"]), "B2T": _stat("B2T", v["B2T"]),
                "welch_t": round(_ttest2(v["A"], v["B"]), 2),
                "welch_t_A_vs_B2": round(_ttest2(v["A"], v["B2"]), 2),
                "welch_t_A_vs_B2T": round(_ttest2(v["A"], v["B2T"]), 2)}
            for k, v in sorted(by_regime_strict.items())
        },
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--themes", type=int, default=40)
    ap.add_argument("--cap", type=int, default=8)
    ap.add_argument("--min-amount", type=float, default=MIN_AMOUNT)
    ap.add_argument("--slippage", type=float, default=SLIPPAGE_PCT)
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    args.end, _src = resolve_trade_date(args.end)

    r = run(args.start, args.end, args.hold, args.min_limit, args.themes,
            args.cap, args.min_amount, args.slippage)
    p = RESULT_DIR / f"ab_tx_{args.start}_{args.end}.json"
    p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[backtest] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
