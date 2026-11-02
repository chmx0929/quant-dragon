#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""组合层回测：把「逐笔统计」升级成「资金曲线」。

为什么必须做
------------
`backtest_ab_tx.py` 给出的是**逐笔独立**统计（每笔等权、互不占用资金）。
它能回答「哪一类票平均更赚」，**不能回答**：

  · 同时有 30 个信号、只有 5 个仓位时，该买哪 5 个？
  · 一个板块同一天出 6 个票，全买会不会被单一题材绑死？
  · 初始 100 万，五年下来**资金曲线**长什么样、**最大回撤**多少？
  · 该投多少仓位？什么环境下该降仓？

P1 验证（见 reports/p1-low-absorb-*.html）已证实：扣掉 0.3% 滑点后单笔期望 ≈ 0
（strict 口径 +0.357% → cons 口径 +0.057%）。**这意味着收益不可能来自"选股精度"，
只能来自仓位管理与择时 —— 而这一层此前完全缺失。**

本脚本实现的约束
----------------
1. **板块敞口上限**（`per_theme`）：同一题材同时最多持有 N 只，避免被单一题材绑死。
2. **最大并发持仓**（`max_pos`）：直接决定单笔仓位大小，是仓位管理的核心旋钮。
3. **资金约束**：现金不足 / 无空仓位时**跳过信号**（真实的"买不进"，而不是假装能买）。
4. **整手取整**：A 股 100 股/手，不足 1 手不发单。
5. **交易成本**：买入 佣金 0.025% + 滑点 0.15%；卖出 佣金 0.025% + 印花税 0.05% + 滑点 0.15%
   （单边合计约 0.175% / 0.225%，往返 ≈ 0.40%）。
6. **止损**（可选）：盘中触及止损价即以 `min(open, stop)` 成交（跳空低开按开盘价，不美化）。
7. **环境开关**（可选）：只在指定市场环境下开新仓，用于验证「环境决定仓位」的假设。
8. **A 股 T+1**：买入次日才可卖；一字跌停卖不掉时顺延到下一个可卖日。

★ 刻意保留的两个口径警告
------------------------
- **多参数择优 = 过拟合**。本脚本跑一个参数网格，并对每个配置给出**分年**指标。
  选择配置时不要只看全窗口最大值，要看**是否在每一年都稳定**（报告里会标出）。
- **成分股前视偏差**未修正（`ths_member` 给的是当前成分），所有绝对收益都偏乐观。
  因此**只应比较配置之间的相对差异**，不应把绝对收益当作未来预期。
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, MAIN_BOARD_PREFIX, resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC  # noqa: E402
from scripts import backtest_ab_tx as TX  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
CACHE_DIR = RESULT_DIR / "cache"
RESULT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

#: ★ 成分快照的新鲜度告警阈值（天）。超过即 stderr 告警 —— **只留痕，不改变结果**。
#  2026-10-13 实测：池 A 的成分缓存写于 2026-09-30，与当日现场取的池 B/C 成分**不同时点**，
#  仅此一项就让池 A 的单笔均值虚高 3.54 pp、笔数虚增 14 笔，足以**翻转**「A vs C」的结论。
#  `ths_member` 无 in/out_date（纪律 16）⇒ 跨轮比较必须先对齐成分时点。
THEME_CACHE_STALE_DAYS = 20


def _vintage_path(f: Path) -> Path:
    """成分快照时点的 sidecar 路径。⚠️ 后缀**不得以 `.json`/`.jsonl` 结尾**（纪律 23）。"""
    return f.with_suffix(f.suffix + ".vintage")


def _stamp_theme_cache_vintage(f: Path) -> None:
    """落盘时记录成分快照时点（ISO）。"""
    try:
        _vintage_path(f).write_text(datetime.now().isoformat(timespec="seconds"),
                                    encoding="utf-8")
    except OSError as e:                       # 不致命：只影响可归因性
        print(f"[pf] 写入成分快照时点失败（不致命）：{type(e).__name__}: {e}", file=sys.stderr)


def _warn_theme_cache_vintage(f: Path) -> None:
    """命中缓存时**每次都报出成分快照时点**，过旧再追加告警。

    ★ 设计要点（2026-10-13 教训）：不能只在「超阈值」时提示 —— 实测快照仅 13 天
      （< 20 天阈值）就足以让池 A 的单笔均值虚高 3.54 pp、并翻转 A vs C 的结论。
      但也不能一味失效重建（会让历史结论不可复现，纪律 23）。
      所以：**时点无条件可见**，越界才升级为 ⚠。把「混口径」从**静默**变成**可见**（纪律 33③）。
    """
    vp = _vintage_path(f)
    if not vp.exists():
        print(f"[pf] ⚠ 成分快照时点未知（缺 {vp.name}）：跨轮比较未必同口径", file=sys.stderr)
        return
    try:
        raw = vp.read_text(encoding="utf-8").strip()
        age = (datetime.now() - datetime.fromisoformat(raw)).days
    except (OSError, ValueError) as e:         # noqa: BLE001
        print(f"[pf] ⚠ 成分快照时点不可解析（{type(e).__name__}）：跨轮比较未必同口径",
              file=sys.stderr)
        return
    print(f"[pf] 成分快照时点 {raw}（{age} 天前）"
          f"{'  ⚠ 已超阈值 ' + str(THEME_CACHE_STALE_DAYS) + ' 天' if age > THEME_CACHE_STALE_DAYS else ''}",
          file=sys.stderr)
    if age > THEME_CACHE_STALE_DAYS:
        print("[pf] ⚠ ths_member 无 in/out_date（纪律 16）⇒ 该缓存与现场取数的对象**不同口径**，"
              "跨轮比较前必须先对齐成分时点", file=sys.stderr)

# ---------------- 交易成本（单边，比例） ----------------
COMMISSION = 0.00025        # 券商佣金（双边）
STAMP_TAX = 0.00050         # 印花税（仅卖出）
SLIPPAGE = 0.00150          # 滑点 + 冲击成本（单边）
BUY_FEE = COMMISSION + SLIPPAGE              # 0.175%
SELL_FEE = COMMISSION + STAMP_TAX + SLIPPAGE  # 0.225%

INIT_CASH = 1_000_000.0     # 初始资金 100 万
TRADING_DAYS = 244          # 年化换算用


# ============================================================ 候选源
def cand_b0(row: dict, hist: dict, pos: int) -> tuple[bool, float]:
    """旧回测口径（3 条硬门槛）：未涨停 + 涨幅 2~7% + 换手 ≥3%。"""
    ok = 2 <= row["pct_chg"] <= 7 and row["turnover_rate"] >= 3
    return ok, row["pct_chg"]


def cand_b2(row: dict, hist: dict, pos: int) -> tuple[bool, float]:
    """线上口径（7 条全部硬门槛）= scripts/low_absorb.py 原样。"""
    why = TX.la_check(row["pct_chg"], (row["circ_mv"] or 0) / 1e4,
                      (row["amount"] or 0) / 1e5, row["turnover_rate"],
                      hist["amt"], hist["close"], pos)
    if why:
        return False, 0.0
    return True, TX.la_score(row["pct_chg"], (row["circ_mv"] or 0) / 1e4,
                             (row["amount"] or 0) / 1e5, row["turnover_rate"],
                             hist["amt"], hist["close"], pos)


def cand_b3(row: dict, hist: dict, pos: int) -> tuple[bool, float]:
    """★ 本轮回测的假设：把 P1 证实零增量的 3 条约束从「硬门槛」降为「打分项」。

    保留硬门槛的只有**与流动性/规模有关**的三条（涨幅区间、流通盘、成交额）——
    它们决定"这笔交易能不能做"；而 vol_ratio / 换手区间 / 距 MA20 三条
    是**关于未来的预测性判断**，P1 显示其预测力为零（B vs B2 t=+1.13）。
    """
    pct = row["pct_chg"]
    circ_yi = (row["circ_mv"] or 0) / 1e4
    amt_yi = (row["amount"] or 0) / 1e5
    if pct < TX.LA_MAX_ABS_PCT_LO or pct > TX.LA_MAX_ABS_PCT_HI:
        return False, 0.0
    if circ_yi < TX.LA_MIN_CIRC_YI:
        return False, 0.0
    if amt_yi < TX.LA_MIN_AMT_YI:
        return False, 0.0
    if pos + 1 < TX.LA_MIN_HIST:
        return False, 0.0
    amt5 = sum(hist["amt"][pos - 5:pos]) / 5.0
    if amt5 <= 0:
        return False, 0.0
    ma20 = sum(hist["close"][pos - 19:pos + 1]) / 20.0
    if ma20 <= 0:
        return False, 0.0
    s = TX.la_score(pct, circ_yi, amt_yi, row["turnover_rate"],
                    hist["amt"], hist["close"], pos)
    # 三条降级约束：不再拦截，改为扣分/加分
    vr = hist["amt"][pos] / amt5
    if vr < TX.LA_VOL_RATIO:
        s -= 1.0                                   # 未放量 → 扣分但不淘汰
    if not (TX.LA_TOR_LO <= row["turnover_rate"] <= TX.LA_TOR_HI):
        s -= 0.8                                   # 换手不健康 → 扣分
    dist = (hist["close"][pos] / ma20 - 1) * 100
    if dist < TX.LA_DIST_MA20:
        s -= 1.2                                   # 趋势已破 → 扣分
    return True, s


SOURCES = {
    "B0_旧3条硬门槛": cand_b0,
    "B2_线上7条硬门槛": cand_b2,
    "B3_3条降级为打分": cand_b3,
}
SOURCE_CN = {
    "B0_旧3条硬门槛": "旧回测口径：未涨停 + 涨幅 2~7% + 换手≥3%，全部为硬门槛",
    "B2_线上7条硬门槛": "线上 low_absorb.py 原样：7 条全部为硬门槛",
    "B3_3条降级为打分": "保留流动性/规模三条为硬门槛，把 vol_ratio / 换手区间 / 距MA20 降为打分项",
}


# ============================================================ 数据加载
def load_industries(pro) -> dict[str, set]:
    """★ 去前视版 universe：用**行业**替代题材成分股。

    为什么需要（2026-10-22）：`ths_member` 只有当前快照（字段仅 ts_code/con_code/con_name，
    无 in_date/out_date）⇒ 回测 2024 年用的是 2026 年的题材成分股 = **前视偏差**。
    行业归属（`stock_basic.industry`）相对稳定、且是"当前分类"而非"未来事件"，前视大幅降低。
    行业名 → 该行业主板非 ST 股票集合，结构与 `load_themes_cached` 一致，可直接替换。
    """
    import collections
    db = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,industry")
    buckets = collections.defaultdict(set)
    for r in db.to_dict("records"):
        c, ind = r.get("ts_code"), r.get("industry")
        if not c or not ind:
            continue
        if c.split(".")[0][:3] not in MAIN_BOARD_PREFIX:
            continue
        buckets[ind].add(c)
    out = {k: v for k, v in buckets.items() if len(v) >= 10}
    print(f"[pf] 行业版 universe：{len(out)} 个行业 / {sum(len(v) for v in out.values())} 只股票",
          file=sys.stderr)
    return out


def load_ths_full(pro=None, pattern: str = "ths_full_*.pkl") -> dict[str, set]:
    """★ 同花顺全量标签（1579 个：概念/行业/地域/主题），由 `harvest_ths_labels.py` 生成。

    与 `load_themes_cached` 的区别：后者只取 40 个题材；本函数用**全部有区分度的标签**。
    用户洞察：一只股票天然属于多个标签（1 行业 + 1 地域 + N 概念），舆情粒度不确定，
    故 universe 应为多粒度标签并集。⚠ 含前视（`ths_member` 只有当前快照）。
    """
    import glob
    fs = sorted(glob.glob(str(CACHE_DIR / pattern)))
    if not fs:
        raise FileNotFoundError("缺少 ths_full_*.pkl，先跑 scripts/harvest_ths_labels.py")
    if len(fs) > 1:
        fs.sort(key=lambda p: int(p.rsplit("_", 1)[-1].split(".")[0]))
    with open(fs[-1], "rb") as f:
        d = pickle.load(f)
    print(f"[pf] 同花顺全量标签：{len(d)} 个 / {sum(len(v) for v in d.values())} 条成分记录"
          f"（{fs[-1].split(chr(92))[-1]}）", file=sys.stderr)
    return d


def load_multidim(pro) -> dict[str, set]:
    """★ 多粒度 universe：行业 + 地域（都取自 stock_basic，静态、前视小）。

    用户洞察（2026-10-22）：舆情命中的粒度不确定 —— 合肥出政策利好的是"合肥的企业"（地域），
    不是某个行业。只用 industry 会漏掉地域型、概念型的催化。
    可得性：`industry`/`area` 是静态字段可回测；`concept` 只有近 3 天快照、
    `ths_member` 只有当前 ⇒ **概念与题材无法做 PIT，只能靠行业+地域近似**。
    命名加前缀避免跨维度重名（如"安徽"既是地域也可能撞行业名）。
    """
    import collections
    db = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,industry,area")
    buckets = collections.defaultdict(set)
    for r in db.to_dict("records"):
        c = r.get("ts_code")
        if not c or c.split(".")[0][:3] not in MAIN_BOARD_PREFIX:
            continue
        if r.get("industry"):
            buckets[f"IND:{r['industry']}"].add(c)
        if r.get("area"):
            buckets[f"AREA:{r['area']}"].add(c)
    out = {k: v for k, v in buckets.items() if len(v) >= 10}
    print(f"[pf] 多粒度 universe：{len(out)} 个分组（行业 {sum(1 for k in out if k.startswith('IND:'))} / "
          f"地域 {sum(1 for k in out if k.startswith('AREA:'))}）/ "
          f"{sum(len(v) for v in out.values())} 条股票记录", file=sys.stderr)
    return out


def load_themes_cached(pro, max_themes: int = 40,
                       segs: tuple[str, ...] | None = None,
                       min_m: int = 20, max_m: int = 200,
                       tag: str = "") -> dict[str, set]:
    """板块 → 主板非ST成分股集合（磁盘缓存，避免每次回测重打 40 次接口）。

    `segs` / `min_m` / `max_m` / `tag`：2026-10-22 新增，用于 A/B 验证题材粒度。
    `tag` 非空时缓存文件名加后缀（`portfolio_themes_40_<tag>.pkl`），避免覆盖主口径缓存。
    """
    _suf = f"_{tag}" if tag else ""
    f = CACHE_DIR / f"portfolio_themes_{max_themes}{_suf}.pkl"
    if f.exists():
        try:
            with f.open("rb") as fh:
                d = pickle.load(fh)
            if d:
                print(f"[pf] 命中板块缓存（{len(d)} 个板块）", file=sys.stderr)
                _warn_theme_cache_vintage(f)
                return d
        except Exception as e:  # noqa: BLE001
            # ★ P1-2：缓存损坏不再静默（否则会莫名其妙重打 40 次接口）。
            print(f"[pf] 板块缓存损坏（按未命中处理）{f.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
    themes = TX.pick_themes(pro, min_members=min_m, max_members=max_m,
                            max_themes=max_themes, segs=segs)
    mcache: dict[str, set] = {}
    out: dict[str, set] = {}
    for code, name, _n in themes:
        s = {c for c in TX.members_of(pro, code, mcache)
             if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}
        if len(s) >= 10:
            out[name] = s
    # ★ 2026-10-01（P1-2）：写盘失败不再静默（原为 `except Exception: pass`）。
    BC.dump_pickle(f, out, tag="pf")
    _stamp_theme_cache_vintage(f)
    return out


def load_index(pro, start: str, end: str) -> dict[str, float]:
    """上证指数收盘 —— 作为买入持有基准。"""
    try:
        df = pro.index_daily(ts_code="000001.SH", start_date=start, end_date=end)
    except Exception:  # noqa: BLE001
        return {}
    if not len(df):
        return {}
    return {str(r["trade_date"]): float(r["close"]) for _, r in df.iterrows()}


# ============================================================ 构建信号
def build_hist(mkt: dict, days: list[str], codes: set[str]) -> dict[str, dict]:
    """每只票的按日序列（成交额千元 / 收盘价 / ATR14%），用于 5 日均额、MA20 与线上止损。

    ★ 只构建**题材成分股**的历史（约 2~3 千只），而不是全市场（约 5 千只 × 660 天
      ≈ 330 万条）—— 后者光指针就要几百 MB，且本回测根本用不到。

    ★ `atr_pct` 的算法**逐字对齐** `quant/screen/levels.py::atr`（Wilder 平滑，n=14）——
      这是「回测口径 == 线上口径」的要求（审计陷阱 136）。线上止损位就是围绕
      `1×ATR` 与结构位算出来的，ATR 算错则整个止损实验无效。
    """
    hist: dict[str, dict] = {}
    for c in codes:
        idxs: list[int] = []
        amts: list[float] = []
        closes: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        pcls: list[float] = []
        for di, d in enumerate(days):
            r = mkt.get(d, {}).get(c)
            if not r:
                continue
            idxs.append(di)
            amts.append(r["amount"] or 0.0)
            closes.append(r["close"] or 0.0)
            highs.append(r.get("high") or 0.0)
            lows.append(r.get("low") or 0.0)
            pcls.append(r.get("pre_close") or 0.0)
        if not idxs:
            continue

        # ---- ATR14%（Wilder 平滑，与 levels.atr 逐字一致）----
        n = 14
        atr_pct = [0.0] * len(idxs)
        if len(idxs) >= n + 1:
            trs = []
            for i in range(1, len(idxs)):
                h, low, pc = highs[i], lows[i], closes[i - 1]
                trs.append(max(h - low, abs(h - pc), abs(low - pc)))
            if len(trs) >= n:
                a = sum(trs[:n]) / n
                vals: list[float] = []
                for t in trs[n:]:
                    a = (a * (n - 1) + t) / n
                    vals.append(a)
                # vals[j] 对应 trs[n+j] → 序列下标 n+j+1
                for j, v in enumerate(vals):
                    k = n + j + 1
                    if k < len(idxs) and closes[k] > 0:
                        atr_pct[k] = v / closes[k]
        hist[c] = {"idx": idxs, "amt": amts, "close": closes, "atr_pct": atr_pct}
    return hist


def build_signals(days: list[str], mkt: dict, lims: dict, th_members: dict,
                  hist: dict, min_limit: int = 3) -> dict[str, dict[int, list]]:
    """按信号日构建候选池：source → {day_index: [(theme, code, score), ...]}。

    ★ 一次构建、多个配置复用（信号本身与仓位管理无关）。
    """
    import bisect
    out: dict[str, dict[int, list]] = {k: defaultdict(list) for k in SOURCES}
    for i, d in enumerate(days):
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        for th_name, mem in th_members.items():
            if len(lim & mem) < min_limit:
                continue
            for c in mem:
                if c in lim:                      # 条件：当日未涨停
                    continue
                row = q.get(c)
                if not row:
                    continue
                h = hist.get(c)
                if not h:
                    continue
                pos = bisect.bisect_left(h["idx"], i)
                if pos >= len(h["idx"]) or h["idx"][pos] != i:
                    continue
                for sname, fn in SOURCES.items():
                    ok, sc = fn(row, h, pos)
                    if ok:
                        out[sname][i].append((th_name, c, round(sc, 4)))
    return out


# ============================================================ 组合模拟
@dataclass
class Cfg:
    source: str
    max_pos: int = 10
    per_theme: int = 3
    stop_loss: float | None = None      # 例如 0.08 表示 -8%（仅 stop_mode == "fixed" 时生效）
    allowed_regimes: tuple[str, ...] = ("up", "down", "range", "unknown")
    hold_days: int = 5
    init_cash: float = INIT_CASH
    # ---- 止损模式（2026-09-30 新增，见 STOP_MODES）----
    stop_mode: str = "none"             # none / fixed / atr
    stop_atr_mult: float = 2.4          # stop_mode=="atr" 时的 ATR 倍数
    label: str = ""

    def stop_desc(self) -> str:
        if self.stop_mode == "fixed" and self.stop_loss:
            return f"止损{self.stop_loss * 100:.0f}%"
        if self.stop_mode == "atr":
            return f"止损{self.stop_atr_mult}ATR"
        return "无止损"

    def name(self) -> str:
        rf = "全环境" if len(self.allowed_regimes) >= 4 else "+".join(self.allowed_regimes)
        return f"{self.source} | 仓{self.max_pos} 敞{self.per_theme} {self.stop_desc()} 环境:{rf}"


def _atr_pct_at(h: dict, day_idx: int) -> float | None:
    """取该票在 `day_idx` 当日的 ATR%（用 bisect 对齐，避免 O(n) 扫描）。"""
    import bisect
    idxs = h.get("idx") or []
    p = bisect.bisect_left(idxs, day_idx)
    if p >= len(idxs) or idxs[p] != day_idx:
        return None
    v = (h.get("atr_pct") or [])[p] if p < len(h.get("atr_pct") or []) else 0.0
    return v or None


@dataclass
class SimResult:
    cfg: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    by_year: dict = field(default_factory=dict)
    n_trades: int = 0
    n_rejected_no_slot: int = 0
    n_rejected_no_cash: int = 0
    n_blocked_by_theme: int = 0
    n_rejected_duplicate: int = 0
    n_stop_without_atr: int = 0
    equity_curve: list = field(default_factory=list)
    dates: list = field(default_factory=list)


def _pick_order(cands: list[tuple[str, str, float]], per_theme: int,
                held_theme: dict[str, int]) -> list[tuple[str, str, float]]:
    """轮转取票：按题材轮转（每轮每个题材最多取 1 只），题材内按分数降序。

    目的：**避免同一天被单一题材占满**。题材之间的关系数高（概念重叠），
    顺序取分数最高的会让 5 个仓位全是同一个概念的成分，等价于单票押注。
    """
    by_theme: dict[str, list] = defaultdict(list)
    for th, c, s in cands:
        by_theme[th].append((c, s))
    for th in by_theme:
        by_theme[th].sort(key=lambda t: (-t[1], t[0]))
    # 题材优先级：该题材最高分降序（确定性）
    order = sorted(by_theme, key=lambda th: (-by_theme[th][0][1], th))
    out, ptr = [], {th: 0 for th in order}
    remaining = sum(len(v) for v in by_theme.values())
    made = defaultdict(int)
    while remaining > 0:
        progressed = False
        for th in order:
            if made[th] >= per_theme:
                continue
            p = ptr[th]
            if p >= len(by_theme[th]):
                continue
            c, s = by_theme[th][p]
            ptr[th] += 1
            remaining -= 1
            progressed = True
            if held_theme.get(th, 0) + made[th] < per_theme:
                made[th] += 1
                out.append((th, c, s))
        if not progressed:
            break
    return out


def _size_shares(alloc: float, price: float, fee: float = BUY_FEE) -> int:
    """按可用资金与价格算**整手**股数（A 股 100 股/手），不足 1 手返回 0。

    ★ 单独抽成函数是为了可测：整手取整会把小仓位悄悄归零
      （比如 5 万资金、20 元股价、20 个仓位 → 单仓 2500 元 → 只能买 100 股），
      而"买了一手"和"没买"在组合层的差别是**离散的**，不能靠肉眼看。
    """
    if price <= 0 or alloc <= 0:
        return 0
    return math.floor(alloc / (price * (1 + fee)) / 100) * 100


def simulate(cfg: Cfg, days: list[str], mkt: dict, signals: dict[int, list],
             regime: dict[str, str], hist: dict | None = None) -> SimResult:
    cash = cfg.init_cash
    open_pos: list[dict] = []           # {code, theme, entry_idx, shares, entry_px, stop_px, exit_idx}
    held: set[str] = set()              # ★ 已在手的代码：不再重复建仓
    equity_curve: list[float] = []
    n_tr, rej_slot, rej_cash, rej_theme, rej_dup = 0, 0, 0, 0, 0
    n_stop_no_atr = 0
    trades_ret: list[float] = []
    peak_eq = cfg.init_cash

    for k, d in enumerate(days):
        q = mkt.get(d, {})

        # ---------- 1. 卖出（止损 / 到期 / 一字跌停顺延）----------
        still: list[dict] = []
        for p in open_pos:
            row = q.get(p["code"])
            if not row:
                still.append(p)            # 停牌：继续持有
                continue
            sell_px = None
            # T+1：最早在买入次日卖
            if k <= p["entry_idx"]:
                still.append(p)
                continue
            # 止损优先
            if p["stop_px"] and (row["low"] or 0) <= p["stop_px"]:
                sell_px = min(row["open"] or p["stop_px"], p["stop_px"])
            elif k >= p["exit_idx"]:
                if TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                    p["exit_idx"] = k + 1   # 一字跌停卖不掉 → 顺延
                    still.append(p)
                    continue
                sell_px = row["close"]
            if sell_px is None:
                still.append(p)
                continue
            proceeds = p["shares"] * sell_px * (1 - SELL_FEE)
            cash += proceeds
            trades_ret.append(proceeds / (p["shares"] * p["entry_px"] * (1 + BUY_FEE)) - 1)
            held.discard(p["code"])
            n_tr += 1
        open_pos = still

        # ---------- 2. 估值（盘后）----------
        pos_val = sum(p["shares"] * (q.get(p["code"], {}).get("close") or p["entry_px"])
                      for p in open_pos)
        equity = cash + pos_val
        peak_eq = max(peak_eq, equity)
        equity_curve.append(equity)

        # ---------- 3. 买入（执行前一日信号，T+1 开盘）----------
        nxt = k + 1
        if nxt >= len(days):
            continue
        sig = signals.get(k) or []
        if not sig:
            continue
        sig_regime = regime.get(d, "unknown")
        if sig_regime not in cfg.allowed_regimes:
            continue
        held_theme: dict[str, int] = defaultdict(int)
        for p in open_pos:
            held_theme[p["theme"]] += 1
        order = _pick_order(sig, 10 ** 6, held_theme)   # 先排出全序，再按仓位裁剪
        nd = days[nxt]
        nq = mkt.get(nd, {})
        for th, c, _s in order:
            if len(open_pos) >= cfg.max_pos:
                rej_slot += 1
                continue
            if c in held:                      # ★ 同一只票不重复建仓
                rej_dup += 1
                continue
            if held_theme[th] >= cfg.per_theme:
                rej_theme += 1
                continue
            row = nq.get(c)
            if not row:
                continue
            op = row["open"] or 0
            if op <= 0:
                continue
            if TX._is_one_word(row) and (row.get("pct_chg") or 0) > 0:
                continue                       # 一字涨停买不进
            if (row["amount"] or 0) < TX.MIN_AMOUNT:
                continue                       # 流动性不足
            alloc = min(cash, equity * (1.0 / cfg.max_pos))
            if alloc <= 0:
                rej_cash += 1
                continue
            shares = _size_shares(alloc, op)
            if shares <= 0:
                rej_cash += 1
                continue
            cost = shares * op * (1 + BUY_FEE)
            if cost > cash:
                shares = _size_shares(cash, op)
                if shares <= 0:
                    rej_cash += 1
                    continue
                cost = shares * op * (1 + BUY_FEE)
            cash -= cost
            held.add(c)
            held_theme[th] += 1
            # ---- 止损价（按模式算；线上 ATR 止损需要信号日的 ATR%）----
            stop_px = None
            if cfg.stop_mode == "fixed" and cfg.stop_loss:
                stop_px = round(op * (1 - cfg.stop_loss), 2)
            elif cfg.stop_mode == "atr":
                ap = _atr_pct_at(hist.get(c, {}), k) if hist else None
                if ap:
                    dist = min(cfg.stop_atr_mult * ap, 0.20)   # 上限 20%，防异常 ATR
                    stop_px = round(op * (1 - dist), 2)
                else:
                    n_stop_no_atr += 1                          # ATR 不可得 → 本笔不设止损
            open_pos.append({
                "code": c, "theme": th, "entry_idx": nxt, "shares": shares,
                "entry_px": op,
                "stop_px": stop_px,
                "exit_idx": nxt + cfg.hold_days,
            })

    res = SimResult(cfg=asdict(cfg))
    res.n_trades = n_tr
    res.n_rejected_no_slot = rej_slot
    res.n_rejected_no_cash = rej_cash
    res.n_blocked_by_theme = rej_theme
    res.n_rejected_duplicate = rej_dup
    res.n_stop_without_atr = n_stop_no_atr
    res.equity_curve = [round(x, 2) for x in equity_curve]
    res.dates = list(days)
    res.metrics = _metrics(equity_curve, days, trades_ret)
    res.by_year = _by_year(equity_curve, days)
    return res


def _fwd_ret(mkt: dict, days: list[str], c: str, i: int, hold: int) -> float | None:
    """信号日 i 选股 → i+1 开盘买入 → i+hold 收盘卖出（净成本、含一字板约束）。"""
    bi = i + 1
    if bi >= len(days):
        return None
    mb = mkt.get(days[bi], {}).get(c)
    if not mb:
        return None
    b = mb["open"] or 0
    if b <= 0:
        return None
    if TX._is_one_word(mb) and (mb.get("pct_chg") or 0) > 0:
        return None                      # 一字涨停买不进
    got = TX._find_sell_day(mkt, days, c, i + 1 + hold)
    if got is None:
        return None
    _, sc, _ = got
    return sc * (1 - SELL_FEE) / (b * (1 + BUY_FEE)) - 1


def diagnose_selection(days: list[str], mkt: dict, signals: dict[int, list],
                       top_ns: tuple[int, ...] = (5, 10, 20), hold: int = 5) -> dict:
    """★ 把「选股」与「复利」两个效应分开测量。

    对每个候选源，在**同一批启动日**上分别统计：
      · 全部候选的远期收益（算术均值 / 几何均值 / 波动）—— 对应逐笔统计口径
      · 每日按分数取 Top-N 的远期收益 —— 对应"打分选股"口径
    两者的差 = **打分函数的选股增量**；
    算术均值与几何均值的差 = **波动拖累**（组合真正拿到的是几何均值）。
    """
    out: dict[str, dict] = {}
    for sname, byday in signals.items():
        all_r: list[float] = []
        top_r: dict[int, list[float]] = {n: [] for n in top_ns}
        for i, cands in sorted(byday.items()):
            if not cands:
                continue
            scored: list[tuple[float, str, float]] = []
            for _th, c, sc in cands:
                r = _fwd_ret(mkt, days, c, i, hold)
                if r is None:
                    continue
                all_r.append(r)
                scored.append((sc, c, r))
            if not scored:
                continue
            # ★ 必须带 ts_code 作 tiebreak。`cands` 由 build_signals 遍历 **set** 得到，
            #   迭代顺序随 PYTHONHASHSEED 变化；而打分是粗粒度的、并列极多，
            #   仅按 -score 排序会让 Top-N 抽到不同的人 ⇒ **selection_diag 不可复现**。
            #   （2026-09-30 由「重跑零漂移校验」抓到：B2/B3 的 top5/10/20 数字
            #     在两次运行间发生了 0.01~0.03pp 的漂移，B0 因为并列少才没暴露。）
            scored.sort(key=lambda t: (-t[0], t[1]))
            for n in top_ns:
                top_r[n].extend(r for _s, _c, r in scored[:n])
        out[sname] = {"all": _stat_block(all_r)}
        for n in top_ns:
            out[sname][f"top{n}"] = _stat_block(top_r[n])
    return out


def _stat_block(rs: list[float]) -> dict:
    if not rs:
        return {"n": 0}
    a = sum(rs) / len(rs)
    g = math.exp(sum(math.log1p(r) for r in rs) / len(rs)) - 1
    sd = (sum((r - a) ** 2 for r in rs) / len(rs)) ** 0.5
    return {"n": len(rs), "mean_pct": round(100 * a, 3), "geo_mean_pct": round(100 * g, 3),
            "variance_drag_pct": round(100 * (a - g), 3), "stdev_pct": round(100 * sd, 2),
            "win_rate_pct": round(100 * sum(1 for r in rs if r > 0) / len(rs), 1)}


def _metrics(eq: list[float], days: list[str], trades: list[float]) -> dict:
    if len(eq) < 2:
        return {}
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq)) if eq[i - 1] > 0]
    total = eq[-1] / eq[0] - 1
    n_year = len(eq) / TRADING_DAYS
    cagr = (eq[-1] / eq[0]) ** (1 / n_year) - 1 if n_year > 0 and eq[0] > 0 else 0.0
    vol = (sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / len(rets)) ** 0.5 * math.sqrt(TRADING_DAYS) if rets else 0.0
    peak, mdd = eq[0], 0.0
    for e in eq:
        peak = max(peak, e)
        mdd = max(mdd, 1 - e / peak if peak > 0 else 0)
    mean_a = sum(trades) / len(trades) if trades else 0.0
    mean_g = (math.exp(sum(math.log1p(t) for t in trades) / len(trades)) - 1) if trades else 0.0
    sd = ((sum((t - mean_a) ** 2 for t in trades) / len(trades)) ** 0.5) if trades else 0.0
    return {
        "total_return_pct": round(100 * total, 2),
        "cagr_pct": round(100 * cagr, 2),
        "annual_vol_pct": round(100 * vol, 2),
        "sharpe": round(cagr / vol, 2) if vol else 0.0,
        "max_drawdown_pct": round(100 * mdd, 2),
        "calmar": round(cagr / mdd, 2) if mdd else 0.0,
        "final_equity": round(eq[-1], 0),
        "n_trades": len(trades),
        "trade_win_rate_pct": round(100 * sum(1 for t in trades if t > 0) / len(trades), 1) if trades else 0.0,
        # ★ 算术均值 vs 几何均值：组合最终拿到的是后者，差额即「波动拖累」
        "trade_mean_pct": round(100 * mean_a, 3),
        "trade_geo_mean_pct": round(100 * mean_g, 3),
        "variance_drag_pct": round(100 * (mean_a - mean_g), 3),
        "trade_stdev_pct": round(100 * sd, 2),
        "trades_per_year": round(len(trades) / n_year, 1) if n_year else 0.0,
    }


def _by_year(eq: list[float], days: list[str]) -> dict:
    out: dict[str, dict] = {}
    idx = defaultdict(list)
    for i, d in enumerate(days):
        idx[d[:4]].append(i)
    for y, ii in sorted(idx.items()):
        if len(ii) < 2:
            continue
        seg = [eq[i] for i in ii]
        peak, mdd = seg[0], 0.0
        for e in seg:
            peak = max(peak, e)
            mdd = max(mdd, 1 - e / peak if peak > 0 else 0)
        out[y] = {
            "return_pct": round(100 * (seg[-1] / seg[0] - 1), 2),
            "max_drawdown_pct": round(100 * mdd, 2),
            "days": len(ii),
        }
    return out


# ============================================================ 主流程
def run(start: str = "20240101", end: str | None = None, hold_days: int = 5,
        min_limit: int = 3, max_themes: int = 40, diag_only: bool = False) -> dict:
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    print(f"[pf] 有效行情日 {len(days)} 天 {days[0]}~{days[-1]}", file=sys.stderr)

    th_members = load_themes_cached(pro, max_themes)
    print(f"[pf] 有效板块 {len(th_members)} 个", file=sys.stderr)
    regime = TX.market_regime(pro, days)
    universe = set()
    for mem in th_members.values():
        universe |= mem
    print(f"[pf] 成分股去重后 {len(universe)} 只，构建历史序列…", file=sys.stderr)
    hist = build_hist(mkt, days, universe)
    print("[pf] 构建候选池（3 个候选源 × 启动日）…", file=sys.stderr)
    signals = build_signals(days, mkt, lims, th_members, hist, min_limit)
    src_stat = {}
    for s in SOURCES:
        per_day = [len(v) for v in signals[s].values() if v]
        src_stat[s] = {
            "signal_days": len(per_day),
            "total_candidates": sum(per_day),
            "cands_per_signal_day_mean": round(sum(per_day) / len(per_day), 2) if per_day else 0.0,
            "cands_per_signal_day_max": max(per_day) if per_day else 0,
        }
        print(f"[pf]   {s}: 有信号的启动日 {len(per_day)}，候选合计 {sum(per_day)}", file=sys.stderr)

    print("[pf] 诊断：选股增量 vs 波动拖累 …", file=sys.stderr)
    sel_diag = diagnose_selection(days, mkt, signals, (5, 10, 20), hold_days)
    for s, blk in sel_diag.items():
        a, t10 = blk["all"], blk.get("top10", {"n": 0})
        print(f"[pf]   {s}: 全候选均值 {a.get('mean_pct')}% / 几何 {a.get('geo_mean_pct')}% "
              f"→ Top10 均值 {t10.get('mean_pct')}% / 几何 {t10.get('geo_mean_pct')}%",
              file=sys.stderr)

    # ★ --diag-only：只跑到选股诊断就返回。用途 = 跨进程复现性校验
    #   （不同 PYTHONHASHSEED 下 selection_diag 必须逐位一致，见 diagnose_selection 注释）。
    if diag_only:
        return {"window": {"start": days[0], "end": days[-1], "hold_days": hold_days},
                "source_stat": src_stat, "selection_diag": sel_diag,
                "dates": days,
                "generated_at": datetime.now().isoformat(timespec="seconds")}

    # 基准：上证买入持有
    idx = load_index(pro, days[0], days[-1])
    bench = {}
    bench_curve: list[float] = []
    if idx:
        ser = [idx[d] for d in days if d in idx]
        if len(ser) > 2:
            peak, mdd = ser[0], 0.0
            for e in ser:
                peak = max(peak, e)
                mdd = max(mdd, 1 - e / peak)
            bench = {"index": "000001.SH", "days": len(ser),
                     "total_return_pct": round(100 * (ser[-1] / ser[0] - 1), 2),
                     "max_drawdown_pct": round(100 * mdd, 2)}
            bench_curve = [round(100 * s / ser[0], 2) for s in ser]

    grid: list[SimResult] = []
    for sname in SOURCES:
        for mp in (5, 10, 20):
            for pt in (1, 3):
                for sl in (None, 0.08):
                    for rf in (("up", "down", "range", "unknown"), ("up", "range")):
                        cfg = Cfg(source=sname, max_pos=mp, per_theme=pt,
                                  stop_loss=sl,
                                  stop_mode="fixed" if sl else "none",
                                  allowed_regimes=rf, hold_days=hold_days)
                        grid.append(simulate(cfg, days, mkt, signals[sname], regime, hist))
        print(f"[pf] {sname} 网格完成（{len(grid)} 个配置）", file=sys.stderr)

    ranked = sorted(grid, key=lambda r: (-r.metrics.get("calmar", 0), r.metrics.get("max_drawdown_pct", 99)))

    # ============================================================ 止损专题（控制变量）
    # 依据：线上**没有固定 8% 止损**（grep 确认：所有 stop_loss 都来自 levels.py 的
    # ATR/结构止损）。所以 P1-8 的正确问法不是「移除 8%」，而是
    # **「线上的 ATR 结构止损到底该不该用」** —— 而它从未被回测过（陷阱 136 同类缺口）。
    #
    # 做法：把已被证实的 4 个结构结论**固定住**（源=B0 / 敞=1 / 环境=仅up+range），
    # 只变止损方式与仓位数 —— 控制变量，避免把止损效应与其它旋钮混在一起。
    #
    # atr 模式的止损距离 = mult × ATR14%，ATR 与 levels.py 逐字同算法。
    # 线上实际止损 = max(买区下沿−1ATR, 最近前低×0.995, MA20×0.99)，
    # 而买区下沿 ≈ close −(1.0+0.4)×ATR ⇒ 约等于 close − 2.4×ATR。
    # 故 **mult=2.4 是线上止损的最宽近似**（其余候选位只会把止损上移=更紧）。
    study: list[SimResult] = []
    s_combos = ([(mp, "none", None) for mp in (5, 10, 20)]
                + [(mp, "fixed", None) for mp in (5, 10, 20)]
                + [(mp, "atr", 2.4) for mp in (5, 10, 20)]
                + [(5, "atr", m) for m in (1.5, 2.0, 3.0, 4.0)])
    for mp, mode, mult in s_combos:
        cfg = Cfg(source="B0_旧3条硬门槛", max_pos=mp, per_theme=1,
                  stop_loss=0.08 if mode == "fixed" else None,
                  stop_mode=mode, stop_atr_mult=mult or 2.4,
                  allowed_regimes=("up", "range"), hold_days=hold_days)
        study.append(simulate(cfg, days, mkt, signals[cfg.source], regime, hist))
    print(f"[pf] 止损专题完成（{len(study)} 个配置）", file=sys.stderr)
    for r in sorted(study, key=lambda r: -r.metrics.get("total_return_pct", 0)):
        print(f"[pf]   {r.cfg['max_pos']:>2}仓 {r.cfg['stop_mode']:5s}"
              f"{('/' + str(r.cfg['stop_atr_mult']) + 'ATR') if r.cfg['stop_mode'] == 'atr' else '      '}"
              f" 收益 {r.metrics.get('total_return_pct'):>8.2f}%"
              f" 回撤 {r.metrics.get('max_drawdown_pct'):>6.2f}%"
              f" Calmar {r.metrics.get('calmar'):>5.2f}"
              f" 交易 {r.metrics.get('n_trades'):>4}"
              f" 逐笔几何 {r.metrics.get('trade_geo_mean_pct'):>7.3f}%"
              + (f" (ATR缺失 {r.n_stop_without_atr})" if r.n_stop_without_atr else ""),
              file=sys.stderr)

    return {
        "window": {"start": days[0], "end": days[-1], "hold_days": hold_days,
                   "min_limit_per_theme": min_limit, "themes": len(th_members),
                   "trading_days": len(days),
                   "cost": {"buy_fee_pct": round(100 * BUY_FEE, 3),
                            "sell_fee_pct": round(100 * SELL_FEE, 3),
                            "round_trip_pct": round(100 * (BUY_FEE + SELL_FEE), 3)}},
        "benchmark": bench,
        "benchmark_curve": bench_curve,
        "source_desc": SOURCE_CN,
        "source_stat": src_stat,
        "selection_diag": sel_diag,
        "stop_study": [{"cfg": r.cfg, "metrics": r.metrics, "by_year": r.by_year,
                        "n_stop_without_atr": r.n_stop_without_atr}
                       for r in study],
        "grid": [{"name": r.cfg["source"] + f"|{r.cfg['max_pos']}|{r.cfg['per_theme']}|"
                          f"{r.cfg['stop_loss']}|{len(r.cfg['allowed_regimes'])}",
                  "cfg": r.cfg, "metrics": r.metrics, "by_year": r.by_year,
                    "rejects": {"no_slot": r.n_rejected_no_slot,
                              "no_cash": r.n_rejected_no_cash,
                              "theme_cap": r.n_blocked_by_theme,
                              "duplicate": r.n_rejected_duplicate},
                  "equity_curve": [round(100 * (x / r.equity_curve[0]), 2) for x in r.equity_curve]}
                 for r in ranked],
        "dates": days,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--themes", type=int, default=40)
    ap.add_argument("--diag-only", action="store_true",
                    help="只跑选股诊断（用于跨进程复现性校验）")
    args = ap.parse_args()
    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    args.end, _src = resolve_trade_date(args.end)
    r = run(args.start, args.end, args.hold, max_themes=args.themes,
            diag_only=args.diag_only)
    if args.diag_only:
        p = RESULT_DIR / f"portfolio_diag_{args.start}_{args.end}.json"
        p.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[pf] (diag-only) → {p}", file=sys.stderr)
        return 0
    p = RESULT_DIR / f"portfolio_{args.start}_{args.end}.json"
    p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    top = r["grid"][:5]
    print("\n=== 全窗口 Calmar 前 5 ===", file=sys.stderr)
    for g in top:
        print(f"  {g['name']:40s} 收益{g['metrics']['total_return_pct']:>8.1f}% "
              f"回撤{g['metrics']['max_drawdown_pct']:>6.1f}% Calmar{g['metrics']['calmar']:>5.2f} "
              f"交易{g['metrics']['n_trades']}", file=sys.stderr)
    print(f"\n[pf] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
