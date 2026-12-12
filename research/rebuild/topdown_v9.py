#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
P01 自上而下 v9 研究回测引擎：大盘 → 行业/板块 → 概念 → 个股。

P01 档案和阈值见 config/v7.py。按信号日及开盘日分别核验沪深主板非 ST/退资格。
标准入口 config.v7.as_command 及只传区间、行情和输出的命令采用逐日行业、已观测成分及代理、live 预热。
高级研究参数保留历史默认，研究对照请从标准命令修改并核对 meta。
买入要求市场涨停家数与情绪过门、行业强势且排除均线严格空头、牛市行业及概念多头、
个股放量突破 B 与 MA5/20/60 多头。尾盘 30 根分钟线必须齐全。
卖出看个股破 MA5、放量跌、个股或板块失守多头、峰值回撤和持有期限。
P01 关闭大盘破 MA7 清仓；上证收盘 ≥ MA7 且前日情绪超过阈值时，常规卖点暂缓。

成交模型：开盘按停牌状态及价格边界撮合。涨停不买，跌停不卖，停牌不成交，未成交卖单跨日保留。
标准回放收盘有仓时不预支卖款。旧模式允许同一开盘先卖再买。trades 记录已模拟平仓的交易，期末持仓在 open_positions 单列估值。
未模拟成交队列和容量，未应用实盘账户停机。时点与开盘换仓复核见 p01_timing.py。
"""

from __future__ import annotations
import argparse, json, pickle, sys
import datetime as _dt
import subprocess
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
CACHE_DIR = ROOT / "data/backtest/cache"
# ★ 2026-12-06 审计（A7）：默认缓存原先写死 `marketx_20220104_20261127.pkl`，
#   而该文件**已不存在**（refresh_marketx 只维护 `marketx_live.pkl`，不再生成日快照）
#   ⇒ 任何不带 `--cache` 的裸跑都会 FileNotFoundError，与 docstring「可直接复跑」矛盾。
#   现改为「live 优先、否则取最新日快照」，与 `pick_v7` / `exit_v7` 的解析顺序一致。
def _default_cache() -> Path:
    live = CACHE_DIR / "marketx_live.pkl"
    if live.exists():
        return live
    _c = sorted(CACHE_DIR.glob("marketx_20220104_*.pkl"))
    return _c[-1] if _c else live


CACHE = _default_cache()
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "research/rebuild/topdown_v9.json"
from config.v7 import (COST, DIVETFS,
                       EXIT_AT_NEXT_OPEN, MIN_MA_VALID)   # 原始 ret 使用 COST，净收益另在汇总时按 config/fees.py 扣费。
# ★ 2026-12-05（D10）：`EXIT_DUMP_VOL_MULT` 从「直接 import 常量」改为 **CLI 参数**
#   （`--dump-vol-mult`，默认取 `V7.EXIT_DUMP_VOL_MULT`）。原因：此前这个常量被本文件
#   **6 处直接引用、没有任何 argparse 入口** ⇒ 这条风控规则从上线至今一次 A/B 都没做过，
#   想测只能打字节级探针副本。参数化之后 `as_backtest_args`/`as_command`/`v7_review`
#   三处都能消费，selftest 也能断言「参数确实被内核读取」。
# ★ 2026-12-05（D2）：排序键唯一实现（与 pick_v7 共用，杜绝「一侧取最强、一侧取最弱」）
from engine.v7_exit import ExitState, prior_stock_ma, quote_price, regular_triggers
from engine.v7_rank import rank_key
from engine.v7_execution import PriceScale, high_open_blocked, has_entry_capacity, match_exit_orders, sell_price, trade_price
from engine.v7_universe import eligible, entry_blocks, load_master, stock_name
from engine.v7_limits import DailyPriceBounds


def upper_quartile_close(high, low, close) -> bool:
    """仅供研究。按同日同口径的高低收盘价判断收盘是否位于振幅上四分之一。"""
    from decimal import Decimal

    if not all(v is not None and np.isfinite(v) for v in (high, low, close)):
        return False
    # 用十进制比较临界点。只在所有原入选条件均通过后计算。
    h, l, c = (Decimal(str(v)) for v in (high, low, close))
    return 0 < l < h and l <= c <= h and 4 * (c - l) >= 3 * (h - l)


def _git_sha() -> str:
    """当前代码版本（短 sha）。取不到返回空串，不阻断回测。"""
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _rr_buckets(trades: list) -> dict:
    """按技术赔率分桶统计（同一批成交样本，用于检验「赔率越高收益越好」是否成立）。

    ⚠ 这里的 mean 是**逐笔算术均值**，不同桶的交易笔数不同、时间分布不同，
      不可直接把各桶 mean 相加或相乘当成组合收益；它只用于比较「桶间强弱」。
    """
    edges = [(0.0, 0.5), (0.5, 1.0), (1.0, 1.5), (1.5, 2.0), (2.0, 3.0), (3.0, 1e9)]
    out = {}
    for lo, hi in edges:
        sel = [t for t in trades if t.get("rr") is not None and lo <= float(t["rr"]) < hi]
        key = f"[{lo},{hi if hi < 1e8 else 'inf'})"
        if not sel:
            out[key] = {"n": 0}
            continue
        r = np.array([t["ret"] for t in sel])
        out[key] = {"n": len(sel), "win": round(float((r > 0).mean()) * 100, 1),
                    "mean": round(float(r.mean()) * 100, 3),
                    "median": round(float(np.median(r)) * 100, 3)}
    return out


def market_window(calendar, start, end, mode):
    """Return feature dates, first evaluation index, and first eligible close."""
    from bisect import bisect_left
    from config import v7 as V7
    dates = sorted(d for d in calendar if d <= end)
    first = bisect_left(dates, start)
    if first == len(dates):
        raise ValueError(f"{start} 至 {end} 无交易日行情")
    if mode == "legacy":
        return dates[first:], 0, 30
    offset = max(0, first - (V7.START_TDAYS - 1))
    first -= offset
    return dates[offset:], first, max(first, V7.LOOKBACK_TDAYS + 1)


def verified_prehistory(directory, market_path, industry_path):
    """Verify that the warmup prices use the reference files' adjustment anchors."""
    from hashlib import file_digest
    folder = Path(directory)
    manifest = json.loads((folder / "manifest.json").read_bytes())
    paths = {market_path: manifest["base_sha256"]["market"],
             industry_path: manifest["base_sha256"]["industry_etf"]}
    for file in ("market.pkl", "index.pkl", "industry_etf.pkl", "concept.pkl"):
        paths[folder / file] = manifest["files"][file]
    for path, expected in paths.items():
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"预热数据指纹与清单不符 {path}")
    return manifest


# ============================================================================
# ★★ 2026-12-09（P1「六规则下沉」）：把 P01 的六条规则变成**内核原生参数**
# ----------------------------------------------------------------------------
# 背景：这六条规则此前**不在** `topdown_v9` 的 argparse 里，而是由研究 harness 注入
#   （`v7_alignment_entry.EntryFilter` + `exit_factorial.OfficialExit` +
#    `exit_risk_factorial.risk_flags`）。后果是 `config.as_command()` **不等价**：
#   照它跑是 **214 笔 / 净 +516.04%**，而基准是 **156 笔 / +8221.63%** ——
#   差 244 笔、15.9 倍，且全程不报错。这种「命令能跑、结果不是这个策略」是最难发现的
#   一类事故，所以把规则搬进内核，让裸命令也能复现。
#
# 口径**必须逐条对齐**（否则只是把断层换个地方）：
#   · 买点 MA 多头 / 板块非空头：窗口**不含信号日**（`closes[:i]`），
#     且窗口内必须每天都有有限正价，否则判为「不可知」⇒ 受限档位一律**拒绝**；
#   · 卖点趋势失守：窗口**含当日**收盘，`lost_bull = 昨日严格多头 且 今日不再多头`；
#   · 持仓风控（回撤/最长持有）仍走 `holding_rules` 钩子，与注入路径同一顺序。
# ⚠ 这两处「entry 不含当日 / exit 含当日」是**刻意的差异**，不是笔误。
# ============================================================================


def _rolling_mean(x, n: int) -> np.ndarray:
    """滚动均值，`min_periods=n`：窗口不足或含 NaN/inf ⇒ NaN（与 pandas 同义）。"""
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        win = np.lib.stride_tricks.sliding_window_view(x, n)
        with np.errstate(invalid="ignore"):
            out[n - 1:] = win.mean(axis=1)
    return out


def _parse_windows(raw) -> tuple[int, ...]:
    """把 "5,10,20" / "5/10/20" 解析成 (5,10,20)；空串 ⇒ ()。必须严格递增。"""
    txt = str(raw or "").replace("/", ",").strip()
    if not txt:
        return ()
    try:
        vals = tuple(int(x) for x in txt.split(",") if x.strip())
    except ValueError as e:
        raise SystemExit(f"[参数错误] 均线窗口需为逗号分隔整数，收到 {raw!r}") from e
    if len(vals) != 3 or not (0 < vals[0] < vals[1] < vals[2]):
        raise SystemExit(f"[参数错误] 均线窗口需为 3 个严格递增正整数，收到 {raw!r}")
    return vals


def _ma_state(prior, window) -> str | None:
    """**不含当日**的均线排列状态：bull / bear / mixed；数据不足或不完整 ⇒ None。

    与 `v7_alignment_entry.alignment()` 同义（那边是买点口径的唯一原始实现）。
    """
    s, m, l = (int(x) for x in window)
    x = np.asarray(prior, dtype=float)
    if len(x) < l:
        return None
    seg = x[-l:]
    if not np.all(np.isfinite(seg) & (seg > 0)):
        return None
    short, medium, long = seg[-s:].mean(), seg[-m:].mean(), seg.mean()
    if short > medium > long:
        return "bull"
    if short < medium < long:
        return "bear"
    return "mixed"


def _state_allowed(state, mode: str) -> bool:
    """状态是否满足要求。`None`（不可知）对**所有受限档位**都判否 —— 宁可漏买不误买。"""
    if mode == "any":
        return True
    if state is None:
        return False
    if mode == "nonbear":
        return state in ("bull", "mixed")
    return state == mode


def _lost_bull(values, window) -> np.ndarray:
    """**含当日**的趋势失守：昨日严格多头、今日不再严格多头。

    与 `v7_ma_exit.indicators()["lost_bull"]` 同义。
    """
    a, b, c = (_rolling_mean(values, int(n)) for n in window)
    finite = np.isfinite(a) & np.isfinite(b) & np.isfinite(c)
    bull = finite & (a > b) & (b > c)
    return finite & np.r_[False, bull[:-1]] & ~bull


class _AlignEntry:
    """买点：个股 MA 严格多头（不含当日）+ 板块 MA 均有效且排除严格空头（不含当日）。"""

    def __init__(self, stock_window: tuple[int, ...], sector_window: tuple[int, ...]):
        self.stock_window = tuple(stock_window)
        self.sector_window = tuple(sector_window)
        self._sector_state: dict = {}

    def __call__(self, i, code, sector, closes, sector_closes, *, above28, market_bull,
                 sector_bull, bull_count, turnover, prior_turnover) -> bool:
        if self.stock_window and not _state_allowed(
                _ma_state(np.asarray(closes)[:i], self.stock_window), "bull"):
            return False
        if self.sector_window:
            key = (i, sector)
            if key not in self._sector_state:
                self._sector_state[key] = _ma_state(
                    np.asarray(sector_closes)[:i], self.sector_window)
            if not _state_allowed(self._sector_state[key], "nonbear"):
                return False
        return True


class _TrendExit:
    """卖点：个股/板块失守严格多头排列（含当日），叠加内核已启用的常规卖点。"""

    def __init__(self, stock_window: tuple[int, ...], sector_window: tuple[int, ...],
                 market_enabled: bool):
        self.stock_window = tuple(stock_window)
        self.sector_window = tuple(sector_window)
        self.market_enabled = bool(market_enabled)
        self._flags: dict = {}
        self.profile = dict(active=["trend_lost_bull"], source="kernel-argparse")
        self.slug = "kernel__" + "__".join(
            f"{scope}_lost_bull_" + "-".join(map(str, win))
            for scope, win in (("stock", self.stock_window), ("sector", self.sector_window)) if win)

    def decide(self, i, code, sector, stock_close, sector_close, ordinary, market, hold):
        hits = list(ordinary)
        for scope, ident, values, window in (
                ("stock", code, stock_close, self.stock_window),
                ("sector", sector, sector_close, self.sector_window)):
            if not window or values is None:
                continue
            key = (scope, ident)
            if key not in self._flags:
                self._flags[key] = _lost_bull(values, window)
            if self._flags[key][i]:
                hits.append(f"{scope}_lost_bull_" + "_".join(map(str, window)))
        if market and self.market_enabled:
            return ["market_break", *hits]
        return [] if hold else hits

    @staticmethod
    def reason(hits):
        if "market_break" in hits:
            return "大盘破MA7"
        return "板块卖点" if any(r.startswith("sector_") for r in hits) else "个股卖点"


class _HoldingRules:
    """持仓风控：峰值回撤 / 最长持有。语义与 `exit_risk_factorial.risk_flags` 的
    `trail_give` / `max_hold` 逐条相同（含「情绪抑制时整体失效」）。"""

    def __init__(self, trail_give: float, max_hold: int):
        self.trail_give = float(trail_give or 0.0)
        self.max_hold = int(max_hold or 0)

    def __call__(self, closes, entry, hold) -> list[str]:
        out: list[str] = []
        if hold:
            return out
        close = np.asarray(closes, dtype=float)
        if not len(close):
            return out
        if self.trail_give > 0 and np.isfinite(close[-1]):
            peak = np.fmax.accumulate(close)[-1]
            if np.isfinite(peak) and close[-1] <= peak * (1 - self.trail_give / 100.0) + 1e-12:
                out.append("trail_give")
        if self.max_hold > 0 and (len(close) - 1) >= self.max_hold:
            out.append("max_hold")
        return out


def standard_cli_defaults(argv, cache):
    """裸跑或只给区间、输入输出时启用完整 P01。旧实验显式传策略或模式参数。"""
    from config import v7
    options = {arg.split("=", 1)[0] for arg in argv if arg.startswith("--")}
    if options <= {"--start", "--end", "--cache", "--out"}:
        return v7.as_backtest_args() | v7.replay_defaults(cache)
    return {}


def main(*, candidate_study=None, entry_filter=None, exit_study=None, exit_panel_writer=None,
         holding_rules=None) -> int:
    from config import v7 as V7  # 参数单一事实源：默认值与线上完全一致

    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=V7.HISTORY_START)
    ap.add_argument("--warmup-mode", choices=("live", "legacy"), default="legacy",
                    help="legacy=历史30日预热（现行基准可复现）；live=要求与日常选股相同的252日预热，需配 --prehistory-dir 才能评价区间首年")
    ap.add_argument("--prehistory-dir", default="", help="已冻结的前置行情和复权锚清单，仅用于回看指标")
    # ★ 2026-12-06 审计（A7）：`--end` 原默认写死 20261127（早于数据末端），
    #   裸跑会得到「用旧截止日跑出来的曲线」而不自知。现默认 = 缓存最后一天，
    #   并在 stderr 显式打印实际区间；要复现历史请显式传 --end。
    ap.add_argument("--end", default="")
    ap.add_argument("--max-pos", type=int, default=V7.MAX_POS)
    ap.add_argument("--mv-mode", default="fixed", choices=("fixed", "pct", "sec", "off"),
                    help="市值约束口径：fixed=绝对上限(亿元) / pct=当日分位 / sec=行业中位数倍数 / off=不约束")
    ap.add_argument("--mv-pct", type=float, default=90, help="pct 模式：保留市值低于该分位的股票（90=剔除最大10%%）")
    ap.add_argument("--mv-sec-mult", type=float, default=8, help="sec 模式：市值 > 倍数×行业中位数 则剔除")
    ap.add_argument("--max-mv", type=float, default=V7.MAX_MV_YI,
                    help="总市值上限（**亿元**）；面板 total_mv 已换算为亿元")
    ap.add_argument("--min-amt", type=float, default=V7.MIN_AMT)
    # ★ 2026-12-06：成交额门槛口径（fixed=绝对 5000 万；adaptive=按市场活跃度缩放；
    #   ratio=按个股自身 250 日均额倍数）。默认 fixed ⇒ 既有基准逐位不变。
    # 2026-12-06 涨停梯队门（市场级）：数据 data/limit/limit_list{,_z}.pkl
    # 2026-12-06 PIT 敏感性：THS 成员无 in/out 日期，无法构造真 PIT；用随机置换成员界定静态分类偏差量级
    ap.add_argument("--concept-shuffle", type=int, default=0, help=">0 时按种子随机置换概念成员")
    ap.add_argument("--sector-shuffle", type=int, default=0, help=">0 时按种子随机置换行业归属")
    ap.add_argument("--min-limit-up", type=int, default=V7.MIN_LIMIT_UP, help="涨停家数下限（默认取 config，0=不设）")
    ap.add_argument("--min-board-height", type=int, default=0, help="最高连板高度下限（0=不设）")
    ap.add_argument("--promo-min", type=float, default=0.0,
                    help="研究用：首板晋级率下限（0=关闭；昨日首板今日继续涨停占比）")
    ap.add_argument("--min-amt-mode", default="fixed", choices=("fixed", "adaptive", "ratio"),
                    help="成交额门槛口径：fixed 绝对值 / adaptive 按上证成交额相对 250 日中位数缩放 / ratio 按个股自身 250 日均额")
    ap.add_argument("--min-amt-ratio", type=float, default=1.0,
                    help="ratio 口径：信号日成交额 ≥ 该倍数 × 个股近 250 日均额（默认 1.0）")
    ap.add_argument("--exit-mode", default="all", choices=("all", "loose"))
    # 2026-12-06 审计 P2-3：loose 分支原先硬编码 -2.0，现参数化（默认 -2.0，行为不变）
    ap.add_argument("--loose-stock-drop", type=float, default=-2.0,
                    help="exit-mode=loose 时个股跌幅阈值（%%），默认 -2.0")
    ap.add_argument("--market-buf", type=float, default=0.0)
    ap.add_argument("--types", default=V7.TYPES)
    # ★ 2026-12-05（G1）：次日高开放弃线参数化。此前内核硬编码 `O[i+1] >= C[i]*1.095`，
    #   `config.ABORT_OPEN_GAP_PCT` 只影响实盘 pick_v7 / 文案 ⇒ 改 config 不会改回测，
    #   是「改了参数但回测不动」的暗坑。现默认取 config，可 A/B。
    ap.add_argument("--abort-open-gap", type=float, default=V7.ABORT_OPEN_GAP_PCT,
                    help="次日开盘涨幅 ≥ 此值（%%）则放弃该笔（默认 9.5，取 config）")
    ap.add_argument("--pct-b", type=float, default=V7.PCT_B)
    ap.add_argument("--pct-max", type=float, default=V7.PCT_MAX, help="放量突破的涨幅上限")
    ap.add_argument("--vol-b", type=float, default=V7.VOL_B)
    ap.add_argument("--stop-loss", type=float, default=V7.BACKTEST_STOP_LOSS,
                    help="单笔止损（%%），0=不设")
    ap.add_argument("--intraday-stop", type=float, default=0.0,
                    help="研究用盘中止损百分比，T+1 后触发，下一可成交分钟开盘卖；默认关闭")
    ap.add_argument("--market-ma28", type=int, default=0)
    ap.add_argument("--min-mkt-amt", type=float, default=0.0, help="全市场成交额下限（亿元），0=不限")
    # ★ 2026-12-06（P2-3）：默认值一律 `None` ⇒ 由 `config/v7.py` 填充。
    #   此前这里有 3 个默认值与 config 不同（`--market-gate on` / `--sent-min -1` /
    #   `--sent-hold -1`）⇒ **裸跑本脚本 = 旧口径**（少 20+ 笔），而 `as_command()` 生成的
    #   命令才是现行口径。这类「默认值暗坑」正是本项目 D3/D6/D10 反复踩的同一类问题。
    ap.add_argument("--market-gate", default=None, choices=("on", "entry-off", "all-off"),
                    help="大盘闸门：on=买卖都看；entry-off=只放开买入（现行）；all-off=都不看；默认取 config.MARKET_GATE")
    ap.add_argument("--market-ma", type=int, default=V7.MARKET_MA_BACKTEST,
                    help="大盘闸门均线周期：上证收盘 ≥ MA_N 才开仓、跌破清仓；0=不看大盘（默认 7）")
    ap.add_argument("--entry-ma28", type=int, default=V7.ENTRY_MA28)
    ap.add_argument("--exit-ma56", type=int, default=0)
    ap.add_argument("--max-per-sec", type=int, default=V7.MAX_PER_SEC)
    ap.add_argument("--align-mode", type=int, default=V7.ALIGN_MODE)
    ap.add_argument("--run-mode", default="bull", choices=("bull", "bear"))
    ap.add_argument("--concept-mode", type=int, default=V7.CONCEPT_MODE)
    ap.add_argument("--sector-above-off", type=int, default=0,
                    help="研究用：1=关闭板块站上MA7的买入拦截（默认0）")
    ap.add_argument("--sector-updown-off", type=int, default=0,
                    help="研究用：1=关闭板块20日上涨/下跌量能拦截（默认0）")
    ap.add_argument("--hot-sectors-file", default="",
                    help="研究用：热门行业文件（pickle，{day:{sectors:[...]}}）")
    ap.add_argument("--hot-concepts-file", default="",
                    help="研究用：热门概念文件（pickle，{day:{concepts:[...]}}）")
    ap.add_argument("--hot-stocks-file", default="",
                    help="研究用：热门股票池文件（pickle，{day:[codes]}）")
    ap.add_argument("--seal-max-time", default="",
                    help="研究用：涨停候选首封时间上限 HHMMSS（空/-1=关闭；只对当日涨停候选生效）")
    ap.add_argument("--seal-max-open", type=int, default=-1,
                    help="研究用：涨停候选最多开板次数（-1=关闭；只对当日涨停候选生效）")
    ap.add_argument("--st-pit", type=int, default=1,
                    help="1=按信号日 PIT 名称排除 ST/退（默认，与实盘同规则）；0=关闭（仅做对照用）")
    ap.add_argument("--exclude-kcb", type=int, default=1, help="=1 排除科创板 688/689")
    ap.add_argument("--exclude-cyb", type=int, default=1, help="=1 排除创业板 300/301")
    ap.add_argument("--exclude-bj", type=int, default=1, help="=1 排除北交所 8x/4x/920")
    ap.add_argument("--min-list-days", type=int, default=V7.MIN_LIST_DAYS,
                    help="上市不足 N 个交易日的次新股不做（按面板首个有效收盘估算；0=不限）")
    ap.add_argument("--market-amt-min-yi", type=float, default=V7.MARKET_AMT_MIN_YI,
                    help="上证成交额下限（亿元），0=不限；不足的日子不开新仓（持仓卖出不受影响）")
    ap.add_argument("--bear-mode", default="div", choices=("div", "bull", "both"))
    ap.add_argument("--market-off-bull", type=int, default=0)
    ap.add_argument("--mv-min", type=float, default=0.0, help="最小总市值（亿）")
    ap.add_argument("--concept-src", default="narrow", choices=("narrow", "pool_n", "pool_th", "pool_s", "pool_i"),
                    help="概念数据源：narrow=现行68个 / pool_n=394概念 / pool_th=250主题 / pool_s=106特色 / pool_i=665行业")
    ap.add_argument("--concept-pool", default="ge50", choices=("all", "ge30", "ge50", "turn50", "bull30", "top60"))
    # ★ 2026-12-06 审计新增：概念层三种用法（此前只有「门槛」一种）。
    #   · min_bull_concepts：要求所属概念中**多头排列**的个数 ≥ N（门槛加严，N=1 等价现行）
    #   · sector_source：板块单元口径
    #       etf     = 现状（有 ETF 用 ETF，无 ETF 等权合成）
    #       equal   = **全部等权合成**（消除 ETF 代理的 PIT 违规与混合口径）
    #       concept = **纯概念层**（把 68 个概念当板块；一只票可属多个概念 ⇒ 候选会重复评估）
    #   ⚠ concept 模式下概念没有成交额（concept_daily.amount 为空）⇒「概念放量下跌」卖点失效，
    #     只剩「概念连弱」「概念单日跌 > 阈值」两条；产物里 meta.params.sector_source 可区分。
    ap.add_argument("--min-bull-concepts", type=int, default=0,
                    help="要求所属概念中多头排列个数 ≥ N（0=不设，等价现行 _bull_n>=1）")
    from research.rebuild.v7_sector_panel import SectorPanel, SOURCES
    ap.add_argument("--industry-etf-cache", help="独立行业ETF行情缓存，用于固定行业映射的复权对照")
    ap.add_argument("--fine-proxies", choices=("observed","static"), default="observed",
                    help="fine-pit/fine-static: 按最早可证明的代理映射，或用期末映射作敏感性对照")
    ap.add_argument("--concept-members", choices=("legacy","observed"), default="legacy",
                    help="observed 仅使用已采集的 V7 概念成分；首次观测前保留未知")
    ap.add_argument("--sector-source", default="etf", choices=("etf", "equal", "concept", "fine-pit", "fine-static", *SOURCES),
                    help="现行 etf；研究对照 equal / concept / sw1-pit / sw1-static / sw2-pit / sw2-etf-pit / theme-etf")
    ap.add_argument("--rank", default=V7.RANK,
                    choices=("gain", "conc", "sector", "resonance", "volume", "share",
                             "etfscore", "rel", "turn", "insec", "random"))
    # ★ 2026-12-06（P1-4 安慰剂）：`--rank random` 在**当日全部合格候选**里随机取一只。
    #   过滤条件（板块/概念/买点/流动性/尾盘/换手/情绪）全部保留，只把"选谁"随机化
    #   ⇒ 它检验的是**排序键（先选板块 + 板内取最弱）到底有没有 alpha**，
    #   而不是"整套策略有没有 alpha"。种子固定 ⇒ 同一 seed 逐笔可复现。
    ap.add_argument("--seed", type=int, default=0, help="--rank random 的随机种子（可复现）")
    ap.add_argument("--top-sector", type=int, default=V7.TOP_SECTOR, help="只做最强的 N 个行业（0=不限）")
    ap.add_argument("--sector-rank", default=V7.SECTOR_RANK, choices=("trend", "ret1", "ret5"))
    ap.add_argument("--min-sec-ret5", type=float, default=V7.MIN_SEC_RET5, help="行业近5日涨幅下限（%%）")
    ap.add_argument("--strong-code", default="883409.TI", help="强势指数代码（默认近期强势）")
    ap.add_argument("--strong-gate", default="off", choices=("off", "ma7", "ret5"),
                    help="近期强势指数(883409.TI)闸门：ma7=站上MA7 / ret5=5日涨幅>0 / off=关闭")
    ap.add_argument("--min-c5max", type=float, default=-99, help="要求所属概念中最强概念的 5 日涨幅 ≥ 该值（%%）")
    ap.add_argument("--min-resonance", type=int, default=0, help="要求所属概念中至少 N 个 5 日上涨（0=不设）")
    ap.add_argument("--min-share-chg", type=float, default=-99.0, help="行业ETF份额5日变化率下限（%%），-99=不设")
    ap.add_argument("--etf-score", type=int, default=0, help="1=启用 ETF 综合评分（趋势+资金流+量能−乖离惩罚）")
    ap.add_argument("--exit-resistance", type=int, default=0, help="触压卖出：收盘≥前N日最高收盘时卖出（0=不用）")
    ap.add_argument("--exit-resistance-buf", type=float, default=1.0, help="触压缓冲（%%），1.0=距高点1%%内")
    ap.add_argument("--entry-mode", default="breakout",
                    choices=("breakout", "support", "pullback", "ma7_pullback"),
                    help="pullback=突破20日高点后回踩确认；ma7_pullback=突破MA7后回踩不破再放量")
    ap.add_argument("--pullback-confirm-days", type=int, default=3)
    ap.add_argument("--pullback-confirm-band", type=float, default=2.0)
    # ★ 2026-12-06 审计新增：人工经验第三档买点「回调后重新站上 MA7」。
    #   与 `--second-entry-days`（附加在 breakout 上的第二信号）不同，本模式**替代** breakout，
    #   用于单独评估「回踩买点」这一档的期望，而不是「突破 + 回踩」的叠加效应。
    ap.add_argument("--pullback-lookback", type=int, default=10,
                    help="ma7_pullback：突破日必须落在过去 N 个交易日内（默认 10）")
    ap.add_argument("--pullback-min-gap", type=int, default=2,
                    help="ma7_pullback：突破日与信号日的最小间隔（默认 2，留出回踩空间）")
    ap.add_argument("--pullback-touch-band", type=float, default=1.0,
                    help="ma7_pullback：当日最低价必须触及 MA7*(1+该%%) 以内（默认 1.0）")
    ap.add_argument("--pullback-break-band", type=float, default=0.0,
                    help="ma7_pullback：回踩期间允许收盘跌破 MA7 的幅度（%%），0=严格不破")
    ap.add_argument("--exit-false-break", type=int, default=0, help="假突破止损：N日内跌回突破位卖出")
    ap.add_argument("--support-near", type=float, default=3.0, help="贴支撑：距 MA28 的百分比上限")
    ap.add_argument("--require-leader-limit", type=int, default=0, help="1=仅当同板块当日有涨停(龙头封板)才买")
    ap.add_argument("--second-entry-days", type=int, default=0, help="二次上车：突破后 N 日内回踩MA7不破且再放量")
    ap.add_argument("--upper-quartile-close", type=int, choices=(0, 1), default=argparse.SUPPRESS,
                    help="独立研究开关，1=只接受信号日收在当日振幅上四分之一的候选，默认关闭")
    ap.add_argument("--tail30-local", type=int, default=1, choices=(0, 1),
                    help="1=缓存未命中时用本地分钟 parquet 现算 tail30（默认开）。2026-12-05 发现：旧默认 0 + 缓存缺口 ⇒ 缺缓存候选被无过滤放行，而实盘会在线抓取并拦截 ⇒ 回测虚高（3169.07 → 2562.22）")
    ap.add_argument("--tail30-max", type=float, default=None,
                    help="信号日尾盘30分钟涨幅上限（%%），-1 关闭；默认取 config.TAIL30_MAX")
    ap.add_argument("--dump-cands", default="")
    ap.add_argument("--observe-last-close", action="store_true", default=argparse.SUPPRESS,
                    help="向 --dump-cands 记录末日收盘候选及首选，供前向观察")
    ap.add_argument("--exit-ma", type=int, default=V7.STOCK_EXIT_MA,
                    help="个股替代均线周期；7 仅用旧 MA7，其他正整数可与旧 MA7 独立开关")
    ap.add_argument("--max-hold", type=int, default=0, help="最长持有交易日（0=不限）")
    ap.add_argument("--take-profit", type=float, default=0.0, help="浮盈达到该百分比即卖（0=关闭）")
    ap.add_argument("--trail-give", type=float, default=0.0, help="从持仓期最高收盘回撤该百分比即卖（0=关闭）")
    # ★★ 2026-12-09（六规则下沉）：以下四个是 P01 此前**只能靠 harness 注入**的规则。
    #   默认空串 = 关闭 ⇒ 对既有回测零影响；显式给出即等价于原来的研究档案。
    #   ⚠ 买点窗口**不含信号日**、卖点窗口**含当日**，这是刻意差异，改之前先读注释块。
    ap.add_argument("--entry-stock-ma-bull", default="",
                    help="买点：个股均线严格多头，如 '5,20,60'（窗口不含信号日；空=不设）")
    ap.add_argument("--entry-sector-ma-nonbear", default="",
                    help="买点：板块均线须有效且排除严格空头，如 '10,30,60'（窗口不含信号日；空=不设）")
    ap.add_argument("--exit-stock-trend-ma", default="",
                    help="卖点：个股失守该均线组严格多头，如 '5,10,20'（窗口含当日；空=不设）")
    ap.add_argument("--exit-sector-trend-ma", default="",
                    help="卖点：板块失守该均线组严格多头，如 '5,20,60'（窗口含当日；空=不设）")
    ap.add_argument("--sent-min", type=float, default=None,
                    help="买入：情绪分下限；默认取 config.SENT_BUY_MIN，-1=关闭")
    ap.add_argument("--sent-max", type=float, default=101, help="买入：情绪分上限（101=关闭）")
    ap.add_argument("--no-sec-weak", type=int, default=0, help="1=去掉「板块连弱2日」子规则（保留放量跌/大跌）")
    ap.add_argument("--no-sector-exit", type=int, default=0, help="1=去掉板块卖点（只看个股与大盘）")
    ap.add_argument("--sent-lag", type=int, default=1, help="卖出用滞后几天的情绪分（0=当日收盘分，1=前一日；避免前视）")
    ap.add_argument("--sent-hold", type=float, default=None,
                    help="情绪高于此值时**不卖**（抑制卖点）；默认取 config.SENT_HOLD_MAX，-1=关闭")
    # ★ 2026-12-05：成交口径成为显式参数（默认跟随 config，避免「裸跑=旧口径」的暗坑）。
    ap.add_argument("--exit-at-next-open", type=int, default=int(EXIT_AT_NEXT_OPEN), choices=(0, 1),
                    help="卖出成交价：1=次日开盘（实盘口径，默认），0=触发日收盘（不可执行，仅作对照）")
    # ★ 2026-12-05（D10）：放量定义参数化。此前直接 import config 常量、无 CLI 入口，
    #   ⇒ 个股/板块两条「放量下跌」卖点从未被 A/B（D9 重验时只能打探针副本）。
    # ★ 2026-12-05（G2）：板块「连弱 N 日」此前固定 >=2、无参数入口；现参数化便于验证。
    # ★ 2026-12-05（G3）：板块单日跌幅阈值参数化（原直接 import config，无 CLI 入口）。
    ap.add_argument("--exit-sec-drop", type=float, default=V7.EXIT_SEC_DROP_PCT,
                    help="板块单日跌幅卖出阈值（%%），默认取 config.EXIT_SEC_DROP_PCT=-2.5")
    ap.add_argument("--sec-weak-days", type=int, default=V7.EXIT_SEC_WEAK_DAYS,
                    help="板块连续不在 MA7 之上 N 日 ⇒ 卖出（默认 2）")
    # ★ 2026-12-05（G2）：ma_valid 门槛此前直接用 config.MIN_MA_VALID，无参数入口。
    ap.add_argument("--min-ma-valid", type=int, default=MIN_MA_VALID,
                    help="破 MA7 判定要求的最少有效收盘数（默认 7）")
    ap.add_argument("--dump-vol-mult", type=float, default=V7.EXIT_DUMP_VOL_MULT,
                    help="「放量」定义：成交额 > N × 前5日均额（个股与板块共用）；1.5=当前")
    ap.add_argument("--sent-exit", type=float, default=-1, help="卖出：情绪分低于此值则全部清仓（-1=关闭）")
    ap.add_argument("--role", default="none", choices=("none", "leader", "core", "elastic"))
    # 2026-12-06 用户问：突破均线用 MA3~MA10 哪条最好？参数化便于全扫。
    ap.add_argument("--breakout-ma", type=int, default=7,
                    help="买入突破均线窗口（默认 7=现行；仅 breakout-mode=ma7 时生效）")
    ap.add_argument("--breakout-mode", default="ma7", choices=("ma7", "high20", "high60"),
                    help="突破定义：ma7=上穿7日线（当前）；high20/high60=突破前N日最高收盘")
    ap.add_argument("--pullback-days", type=int, default=0, help="回调缩量：回看 N 日（0=不用）")
    ap.add_argument("--pullback-vol-ratio", type=float, default=0.7, help="回调日均量/上涨日均量 上限")
    ap.add_argument("--turn-min", type=float, default=-1.0, help="信号日换手率下限（%%）")
    ap.add_argument("--turn-max", type=float, default=1e9, help="信号日换手率上限（%%）")
    ap.add_argument("--turn-ratio-min", type=float, default=0.0, help="换手率/20日均换手 下限")
    # ★ 2026-12-05 采纳：换手率/20日均换手 **上限**（默认取 config.TURN_RATIO_MAX=3.0）。
    #   与 `pick_v7` 同规则；证据与邻域见 config 该常量注释。`< 1e8` 视为关闭。
    ap.add_argument("--turn-ratio-max", type=float, default=V7.TURN_RATIO_MAX,
                    help="换手率/20日均换手 上限（倍）；3.0=超过 3 倍不买")
    # ★ 2026-12-06 审查后（S1）：涨幅门槛口径。abs=绝对阈值（现行）；pctile=当日全市场
    #   涨幅分位（只在有行情且成交额 ≥ min_amt 的票里算，PIT）。默认 abs ⇒ 基准不变。
    ap.add_argument("--pct-b-mode", default=V7.PCT_B_MODE, choices=("abs", "pctile"),
                    help="涨幅门槛口径：abs=绝对 %% 阈值（现行）/ pctile=横截面分位")
    ap.add_argument("--pct-b-pctile", type=float, default=V7.PCT_B_PCTILE,
                    help="pctile 模式的分位（%%），默认 95")
    # ★ 2026-12-06 审查后（S4）：单条卖点消融，用于算边际贡献。
    ap.add_argument("--disable-sell-rules", default=V7.DISABLE_SELL_RULES,
                    help="逗号分隔，关闭指定卖点规则：market_break/stock_break/stock_dump/"
                         "sector_weak/sector_dump/sector_drop；stock_break 仅指旧 MA7。"
                         "替代均线可用 stock_break_maN 单独关闭；空字符串启用所有规则")
    # ★ 2026-12-06 审查后（S5）：浮盈 > X%% 时暂缓常规卖点（<0=关闭）。
    ap.add_argument("--hold-if-profit-above", type=float, default=V7.HOLD_IF_PROFIT_ABOVE,
                    help="浮盈超过该百分比时暂缓个股/板块卖点（大盘与止损不受影响）；<0=关闭")
    # ★ 技术赔率闸门（2026-12-02）：验证「(R1−现价)/(现价−S1) >= 1.5 才做」
    #   --min-rr 0 = 不启用（默认，基线逐位不变）
    #   --rr-veto candidate = 候选层过滤（不满足则换下一只，当日仍可能有交易）
    #   --rr-veto order     = 下单层否决（当日最优候选不满足则当日空仓）
    ap.add_argument("--min-rr", type=float, default=0.0,
                    help="技术赔率下限（上行空间/下行空间），0=不启用")
    ap.add_argument("--rr-veto", default="candidate", choices=("candidate", "order"),
                    help="赔率闸门生效位置：candidate=换下一只；order=当日空仓")
    # ★ 2026-12-05 删除 `--rr-keep`：84 个参数里唯一零引用（rr 本就无条件写入 trades，
    #   该开关的「仅记录」功能被默认行为覆盖）⇒ 留着会让人误以为是个有效开关。
    # ★ 2026-12-06 审计（A7）：两处 help 与实际默认值不符（写死的 20261127 快照早已不存在；
    #   产物默认是 topdown_v9.json 而不是 v8）⇒ 按「文档必须能被复核」修正。
    ap.add_argument("--cache", default="",
                    help="行情缓存路径；默认 marketx_live.pkl（不存在则取最新 marketx_20220104_*.pkl）")
    ap.add_argument("--out", default="", help="结果 JSON 路径；默认 research/rebuild/topdown_v9.json")
    # ★ 2026-12-05（D1）：集合竞价确认。此前这条规则**只存在于实盘 auction_check.py**
    #   （里面写死 0.5），回测完全不知道 ⇒ 研究口径与实盘口径静默分叉。
    #   现在默认值取自 config（单一源），-1 = 关闭（仅供 A/B 对照）。
    ap.add_argument("--auction-max-gain", type=float,
                    default=(V7.AUCTION_MAX_GAIN_PCT if getattr(V7, "AUCTION_FILTER", 1) else -1.0),
                    help="买入日竞价内涨幅上限（%%）：超过则当日不买；-1=关闭")
    ap.add_argument("--auction-data", default=str(ROOT / "data" / "auction" / "auction_o.pkl"),
                    help="集合竞价 K 线缓存（{date: {code: {o,c,...}}}）")
    ap.add_argument("--signal-cutoff", choices=("20:00:00", "date"), default="date",
                    help="上海时间概念与 ETF 映射观测截止点。date 仅供旧版按自然日复现")
    ap.add_argument("--avoid-open-rotation", type=int, choices=(0, 1), default=0,
                    help="收盘尚有持仓就占用额度，禁止预支次日开盘卖出资金")
    a = ap.parse_args()
    if __name__ == "__main__":
        for key, value in standard_cli_defaults(sys.argv[1:], a.cache or CACHE).items():
            setattr(a, key, value)
    cutoff = a.signal_cutoff if a.signal_cutoff != "date" else None
    if cutoff:
        if (a.concept_members, a.sector_source, a.fine_proxies, a.warmup_mode) != ("observed", "fine-pit", "observed", "live"):
            ap.error("按时点回放需要 observed 概念、fine-pit 行业、observed ETF、live 预热")
        if not a.exit_at_next_open or __import__("os").environ.get("ENTRY_MODE", "open") != "open":
            ap.error("按时点回放只允许次日开盘撮合")
    else:
        print("[历史研究] 未按 20:00 截断成分，静态或仅按日的结果不能视为前向实绩。", file=sys.stderr)
    observe_last_close = getattr(a, "observe_last_close", False)
    if observe_last_close and (not a.dump_cands or candidate_study is not None):
        ap.error("--observe-last-close 需要标准单仓回放和 --dump-cands")
    # ★ 2026-12-06（P2-3）：未显式给出的参数一律回落到 config（单一事实源）。
    # 规则参数取配置，成分和成交假设另由入口显式选择。
    if a.market_gate is None:
        a.market_gate = V7.MARKET_GATE
    if a.sent_lag < 0:
        ap.error("--sent-lag 不能引用未来情绪")
    if a.sent_min is None:
        a.sent_min = float(V7.SENT_BUY_MIN)
    if a.sent_hold is None:
        a.sent_hold = float(V7.SENT_HOLD_MAX)
    if a.tail30_max is None:
        a.tail30_max = float(getattr(V7, "TAIL30_MAX", 0.75))
    # ★ 2026-12-06（S4）：单条卖点消融 —— 白名单校验，拼错直接报错（不许静默变成"全开"）。
    _SELL_RULES = ("market_break", "stock_break", "stock_dump",
                   "sector_weak", "sector_dump", "sector_drop",
                   "stock_lost_bull", "sector_lost_bull", "trail_give", "max_hold")
    alt_ma_rule = f"stock_break_ma{a.exit_ma}" if a.exit_ma > 0 and a.exit_ma != 7 else None
    if alt_ma_rule:
        _SELL_RULES += (alt_ma_rule,)
    _DIS = {x.strip() for x in str(a.disable_sell_rules or "").split(",") if x.strip()}
    _bad_rules = sorted(_DIS - set(_SELL_RULES))
    if _bad_rules:
        raise SystemExit(f"[参数错误] --disable-sell-rules 含未知规则 {_bad_rules}；"
                         f"只支持 {list(_SELL_RULES)}")
    # ★★ 2026-12-07 审查（B1）：`--exit-ma 7` + `DISABLE_SELL_RULES="stock_break"` 会**同时**
    #   关掉唯一的个股均线卖点 —— MA7 规则被 config 禁用，替代均线规则又因 `==7` 不生成
    #   ⇒ 个股只剩「放量跌」一条，静默少掉一条核心卖点（且回测/实盘都会如此）。
    #   这是「参数回退」最可能踩的坑：想把 MA5 改回 MA7，结果把整条规则关掉。
    if a.exit_ma == 7 and "stock_break" in _DIS:
        print("[卖点] ⚠ --exit-ma=7 但 config 禁用了 stock_break ⇒ 已恢复 MA7 卖点"
              "（否则个股将没有任何均线卖点）", file=sys.stderr)
        _DIS.discard("stock_break")
    # ★ 2026-12-07 审查（B2）：`--disable-sell-rules` 是**替换**而非叠加。
    #   现行 config 已把 stock_break 放进默认值 ⇒ 做消融时必须把 config 项一并写上，
    #   否则会顺手把旧 MA7 卖点重新打开，基准与对照不在同一规则集上。
    if str(a.disable_sell_rules or "").strip() != str(V7.DISABLE_SELL_RULES or "").strip():
        print(f"[卖点] ⚠ --disable-sell-rules={a.disable_sell_rules!r} **替换**（不是叠加）"
              f"config 的 {V7.DISABLE_SELL_RULES!r}；消融时须把 config 项一并写上",
              file=sys.stderr)
    # ★★ 2026-12-09（六规则下沉）：把注入式规则变成原生参数。
    #   ⚠ 关键陷阱：一旦 `exit_study` 非空，下面卖点循环会 `continue` 跳过内核自带的
    #     `--trail-give` / `--max-hold` 分支 ⇒ 二者会**静默失效**。所以这里必须同时
    #     构造 `holding_rules`，否则「下沉趋势卖点」会顺手删掉收益主出口。
    if entry_filter is None:
        _esb, _esn = _parse_windows(a.entry_stock_ma_bull), _parse_windows(a.entry_sector_ma_nonbear)
        if _esb or _esn:
            entry_filter = _AlignEntry(_esb, _esn)
    if exit_study is None:
        _est, _ese = _parse_windows(a.exit_stock_trend_ma), _parse_windows(a.exit_sector_trend_ma)
        if "stock_lost_bull" in _DIS:
            _est = ()
        if "sector_lost_bull" in _DIS:
            _ese = ()
        if "trail_give" in _DIS:
            a.trail_give = 0
        if "max_hold" in _DIS:
            a.max_hold = 0
        if _est or _ese:
            exit_study = _TrendExit(_est, _ese, market_enabled="market_break" not in _DIS)
            if holding_rules is None and (a.trail_give > 0 or a.max_hold > 0):
                holding_rules = _HoldingRules(a.trail_give, a.max_hold)
    ST_PIT = int(a.st_pit)
    cache_path = Path(a.cache) if a.cache else CACHE
    industry_etf_path = Path(a.industry_etf_cache) if a.industry_etf_cache else ROOT / "data/etf/industry_etf.pkl"
    out_path = Path(a.out) if a.out else OUT
    mkt = {str(k): v for k, v in pickle.loads(cache_path.read_bytes()).items()}
    prehistory = None
    if a.prehistory_dir:
        if a.warmup_mode != "live" or a.concept_src != "narrow":
            raise ValueError("前置数据包只支持 live 预热及 narrow 概念目录")
        prefix_dir = Path(a.prehistory_dir)
        prehistory = verified_prehistory(prefix_dir, cache_path, industry_etf_path)
        with (prefix_dir / "market.pkl").open("rb") as fp:
            prefix = pickle.load(fp)
        if (not prefix or max(prefix) >= min(mkt) or a.start <= max(prefix)
                or len(prefix) != prehistory["market_sessions"]):
            raise ValueError("前置行情与交易区间重叠或日数不符")
        mkt.update(prefix)
        del prefix
    ind = {} if a.sector_source == "fine-pit" else pickle.loads(IND.read_bytes())

    # 2026-12-06 PIT 敏感性：行业归属随机置换（保板块规模，破对应关系）
    if a.sector_shuffle > 0:
        import random as _rnd
        _rng = _rnd.Random(a.sector_shuffle)
        _codes_all = sorted(ind.keys())
        _sec_vals = [ind[c] for c in _codes_all]
        _rng.shuffle(_sec_vals)
        ind = {c: sec for c, sec in zip(_codes_all, _sec_vals)}
        print("[pit] 行业归属已随机置换（seed=%d）" % a.sector_shuffle, file=sys.stderr)
    if not a.end:
        a.end = max(mkt)
        print(f"[backtest] --end 未指定 ⇒ 使用缓存最后一天 {a.end}"
              f"（要复现历史请显式传 --end）", file=sys.stderr)
    use_quartile = bool(getattr(a, "upper_quartile_close", 0))
    if use_quartile and not V7.research_allowed(a.end, "tuning")[0]:
        raise ValueError("收盘位置试验不能使用封存期行情")
    days, evaluation_i, first_signal_i = market_window(mkt, a.start, a.end, a.warmup_mode)
    master = load_master(days[-1])
    price_bounds = DailyPriceBounds(min(a.start, V7.HISTORY_START), days[-1])
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    # ★ 单位护栏：--max-mv/--mv-min 的单位是「亿元」；误传「元」会静默变成不限制，直接报错。
    if a.max_mv > 100000 or a.mv_min > 100000:
        raise SystemExit(f"[参数错误] --max-mv/--mv-min 单位是『亿元』，收到 max={a.max_mv} min={a.mv_min}；800 亿请写 --max-mv 800")

    n_d, n_c = len(days), len(codes)
    # ---- 集合竞价（D1）：只有开启时才加载，避免每次回测白读 580MB ----
    _AUCTION: dict = {}
    if a.auction_max_gain is not None and a.auction_max_gain >= 0:
        _ap = Path(a.auction_data)
        if _ap.exists():
            _AUCTION = pickle.loads(_ap.read_bytes())
            print(f"[auction] 已加载竞价缓存 {_ap.name}（{len(_AUCTION)} 个交易日）"
                  f"，阈值 {a.auction_max_gain:g}%", file=sys.stderr)
        else:
            print(f"[auction] ⚠ 竞价缓存缺失（{_ap}）⇒ 本规则**未生效**，"
                  f"结果等同 --auction-max-gain -1（必须在产物里标注）", file=sys.stderr)
    _auc_blocked: list[dict] = []      # 被竞价规则拦掉的候选（可审计）
    _auc_missing = 0                   # 竞价数据缺失 ⇒ 放行的次数
    O = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); P = np.full((n_d, n_c), np.nan)
    H = np.full((n_d, n_c), np.nan); L = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan)
            C[i, j] = quote_price(q)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            P[i, j] = q.get("pct_chg")
            H[i, j] = float(q.get("high") or np.nan); L[i, j] = float(q.get("low") or np.nan)
    ma7 = np.full((n_d, n_c), np.nan)
    ma7_cnt = np.zeros((n_d, n_c), dtype=int)
    for i in range(7, n_d):
        ma7[i] = np.nanmean(C[i-7:i], axis=0)
        ma7_cnt[i] = np.isfinite(C[i-7:i]).sum(axis=0)
    # 突破用均线（--breakout-ma；默认 7 与 ma7 同一口径 ⇒ 基准不变）
    _bw = max(int(getattr(a, "breakout_ma", 7)), 2)
    ma_b = np.full((n_d, n_c), np.nan)
    for i in range(_bw, n_d):
        ma_b[i] = np.nanmean(C[i-_bw:i], axis=0)
    ma28 = np.full((n_d, n_c), np.nan)
    for i in range(28, n_d):
        ma28[i] = np.nanmean(C[i-28:i], axis=0)
    ma56 = np.full((n_d, n_c), np.nan)
    for i in range(56, n_d):
        ma56[i] = np.nanmean(C[i-56:i], axis=0)
    # ★ 市场范围（2026-12-02）：板块开关 / 次新股。
    #   板块前缀仍走 config 的单一源；上市天数用「面板内首个有效收盘」估算：
    #   面板首日就有数据的一律视为老票（不做限制），只有中途才首次出现（=之后上市）
    #   的票才参与 --min-list-days 判断，因此不需要额外拉 list_date。
    _excl = V7.excluded_prefixes(bool(a.exclude_kcb), bool(a.exclude_cyb), bool(a.exclude_bj))
    _valid = np.isfinite(C)
    _has_data = _valid.any(axis=0)
    _first_ok = np.argmax(_valid, axis=0)

    # ★ 技术赔率因子（2026-12-02 新增，默认关闭）。
    #   动机：验证「(R1−现价)/(现价−S1) >= 1.5 才做」这条经验规则。
    #   口径**全部 PIT**（只用 i 及之前的 K 线）：
    #     · 上方空间 up = 近 20 日最高价 − 现价；若已创新高则用 1×ATR20 外推
    #     · 下方空间 dn = 现价 − 近端支撑，支撑取 max(MA7, MA28, 近20日最低价) 中低于现价者
    #     · rr_tech = up / dn
    #   ⚠ 与「滞后期权」无关：hi20 用的是 i-20..i-1，不含当日，因此创新高的票会走 ATR 分支。
    _pc = np.vstack([np.full((1, n_c), np.nan), C[:-1]])
    _trmat = np.nanmax(np.stack([H - L, np.abs(H - _pc), np.abs(L - _pc)]), axis=0)
    atr20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        atr20[i] = np.nanmean(_trmat[i-19:i+1], axis=0)

    def _rr_tech(i, j):
        _c = C[i, j]
        if not np.isfinite(_c) or _c <= 0 or i < 21:
            return np.nan
        _hi = np.nanmax(H[i-20:i, j]); _lo = np.nanmin(L[i-20:i, j])
        _a = atr20[i, j]
        if np.isfinite(_hi) and _hi > _c:
            _up = _hi - _c
        elif np.isfinite(_a) and _a > 0:
            _up = _a
        else:
            return np.nan
        _cands = [v for v in (ma7[i, j], ma28[i, j], _lo)
                  if np.isfinite(v) and v < _c]
        if not _cands:
            return np.nan
        _dn = _c - max(_cands)
        if _dn <= 0:
            return np.nan
        return float(_up / _dn)
    # 总市值面板（按交易日，单位：亿元）
    MV = {}
    try:
        for p in sorted((ROOT / "data" / "alt").glob("basic_*.pkl")):
            d = pickle.loads(p.read_bytes())
            for dd, rec in d.items():
                day = {}
                for c, v in rec.items():
                    try:
                        mv = float(v.get("total_mv") or 0) / 1e4   # 万元 → 亿元
                    except (TypeError, ValueError):
                        continue
                    if mv > 0:
                        day[c] = mv
                # 同日多文件并存时取记录数多者，与文件名排序无关（见 pick_v7 同处注释）
                k = str(dd)
                if len(day) > len(MV.get(k) or {}):
                    MV[k] = day
    except Exception as _e:  # noqa: BLE001
        print(f"[市值] 面板不可用（{type(_e).__name__}）", file=sys.stderr)
    # ★ 2026-12-06：涨停梯队面板（市场级）。Tushare limit_list_d 的 limit_times 不是连板数，
    #   故「最高连板高度」= 连续出现在涨停池的天数（按交易日计，断档即重置）。
    ladder_day: dict[str, dict] = {}
    seal_day: dict[str, dict] = {}
    try:
        _lim = pickle.loads((ROOT / "data" / "limit" / "limit_list.pkl").read_bytes())
        _dl = sorted(_lim)
        _prev_idx = {}
        _height: dict[str, int] = {}
        _prev_firsts: set[str] = set()
        _pos = {d: k for k, d in enumerate(_dl)}
        for _d in _dl:
            _codes = {str(r.get("ts_code") or "") for r in (_lim.get(_d) or [])}
            _codes.discard("")
            for _c in _codes:
                _pi = _prev_idx.get(_c)
                if _pi is not None and _pos[_d] - _pi == 1:
                    _height[_c] = _height.get(_c, 1) + 1
                else:
                    _height[_c] = 1
                _prev_idx[_c] = _pos[_d]
            _hs = [_height[_c] for _c in _codes]
            # 首板晋级率：昨日首板（height==1）今日仍在涨停池 / 昨日首板数
            _firsts = {_c for _c in _codes if _height.get(_c, 0) == 1}
            _promo = (len(_prev_firsts & _codes) / len(_prev_firsts)
                      if _prev_firsts else float("nan"))
            ladder_day[_d] = {"limit_up": len(_codes),
                              "max_height": int(max(_hs)) if _hs else 0,
                              "promo": _promo}
            _prev_firsts = _firsts
            # 研究用：涨停封板时间/开板次数（只对当日涨停候选生效）
            for _r in (_lim.get(_d) or []):
                if str(_r.get("limit") or "") != "U":
                    continue
                _rc = str(_r.get("ts_code") or "")
                if not _rc:
                    continue
                _ft = str(_r.get("first_time") or "").zfill(6)
                try:
                    _ot = int(_r.get("open_times") or 0)
                except (TypeError, ValueError):
                    _ot = 0
                seal_day.setdefault(_d, {})[_rc] = (_ft, _ot)
    except Exception as _e:  # noqa: BLE001
        print(f"[ladder] 读取失败（{type(_e).__name__}）⇒ 启用了涨停家数门时禁止开新仓", file=sys.stderr)
        ladder_day = {}
        seal_day = {}

    # 研究用：热门板块/概念（连板梯队/断板反包）
    _hot_sectors = {}
    _hot_concepts = {}
    _hot_stocks = {}
    if a.hot_sectors_file:
        _blob = pickle.loads(Path(a.hot_sectors_file).read_bytes())
        _hot_sectors = {d: set(v.get("sectors") or []) for d, v in (_blob.get("hot") or {}).items()}
    if a.hot_concepts_file:
        _blob = pickle.loads(Path(a.hot_concepts_file).read_bytes())
        _hot_concepts = {d: set(v.get("concepts") or []) for d, v in (_blob.get("hot") or {}).items()}
    if a.hot_stocks_file:
        _blob = pickle.loads(Path(a.hot_stocks_file).read_bytes())
        _hot_stocks = {d: set(codes or []) for d, codes in (_blob.get("stocks") or {}).items()}
    # 概念层：同花顺概念指数（60 个）+ 成员表
    if a.concept_src == "narrow":
        ths_mem = {} if a.concept_members == "observed" else pickle.loads(
            (ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
        concept_file = prefix_dir / "concept.pkl" if prehistory else ROOT / "data/ths/concept_daily.pkl"
        ths_day = pickle.loads(concept_file.read_bytes())
    else:
        _poolp = ROOT / "data" / "backtest" / "cache" / f"ths_pool_{a.concept_src.replace('pool_', '')}.pkl"
        _blob = pickle.loads(_poolp.read_bytes())
        ths_mem = _blob["concepts"]
        ths_day = _blob["daily"]
    concept_bull = {}
    concept_ret5 = {}
    _day_i = {}
    for nm, v in ths_day.items():
        cl = np.full(n_d, np.nan)
        for k, dd in enumerate(v["dates"]):
            _day_i.setdefault(dd, None)
        # 对齐到 days
        m2 = {d: i for i, d in enumerate(v["dates"])}
        for i, d in enumerate(days):
            j = m2.get(d)
            if j is not None:
                cl[i] = v["close"][j]
        ma7c = np.full(n_d, np.nan); ma28c = np.full(n_d, np.nan); ma56c = np.full(n_d, np.nan)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            if np.isfinite(seg).all(): ma7c[i] = seg.mean()
        for i in range(28, n_d):
            seg = cl[i-28:i]
            if np.isfinite(seg).all(): ma28c[i] = seg.mean()
        for i in range(56, n_d):
            seg = cl[i-56:i]
            if np.isfinite(seg).all(): ma56c[i] = seg.mean()
        concept_bull[nm] = np.isfinite(ma7c) & np.isfinite(ma28c) & np.isfinite(ma56c) & (ma7c > ma28c) & (ma28c > ma56c)
        # 概念 5 日涨幅（用于「共振」：所属多个概念同时上涨）
        _c5 = np.full(n_d, np.nan)
        for i in range(5, n_d):
            if np.isfinite(cl[i]) and np.isfinite(cl[i-5]) and cl[i-5] > 0:
                _c5[i] = cl[i] / cl[i-5] - 1.0
        concept_ret5[nm] = _c5
    # ★ 概念池筛选（作用于 concept_bull 与 code_concepts）
    _pool = a.concept_pool
    _keep = set(concept_bull)
    if a.concept_members == "observed":
        if (_pool != "ge50" or a.concept_src != "narrow" or a.concept_shuffle or a.sector_source == "concept"):
            raise ValueError("Observed membership evidence is for the V7 narrow ge50 pool")
        # The member count is tested on each observed snapshot in the daily loop.
        _keep = set(concept_bull)
    elif _pool == "ge30":
        _keep = {nm for nm in concept_bull if len(ths_mem.get(nm, ())) >= 30}
    elif _pool == "ge50":
        _keep = {nm for nm in concept_bull if len(ths_mem.get(nm, ())) >= 50}
    elif _pool == "turn50":
        _amt = []
        for nm in concept_bull:
            am = (ths_day.get(nm) or {}).get("amount") or []
            _amt.append((float(np.mean(am[-20:])) if len(am) >= 20 else 0.0, nm))
        _amt.sort(reverse=True)
        _keep = {nm for _, nm in _amt[:50]}
    elif _pool == "bull30":
        _ratio = []
        for nm in concept_bull:
            arr = np.array((ths_day.get(nm) or {}).get("close") or [], dtype=float)
            if len(arr) < 60:
                continue
            bull = 0; tot = 0
            for k in range(56, len(arr)):
                m7 = arr[k-7:k].mean(); m28 = arr[k-28:k].mean(); m56 = arr[k-56:k].mean()
                tot += 1
                if m7 > m28 > m56:
                    bull += 1
            _ratio.append((bull/max(tot, 1), nm))
        _ratio.sort(reverse=True)
        _keep = {nm for _, nm in _ratio[:30]}
    elif _pool == "top60":
        _keep = {nm for _, nm in sorted(((len(ths_mem.get(nm, ())), nm) for nm in concept_bull), reverse=True)[:60]}
    concept_bull = {nm: v for nm, v in concept_bull.items() if nm in _keep}
    # 2026-12-06 PIT 敏感性: concept membership random permutation (keep count distribution)
    if a.concept_shuffle > 0:
        import random as _rnd
        _rng = _rnd.Random(a.concept_shuffle)
        _c2m = {nm: list(cs) for nm, cs in ths_mem.items() if nm in concept_bull}
        _all_codes = sorted({c for cs in _c2m.values() for c in cs})
        _rng.shuffle(_all_codes)
        _newmem = {}
        _k = 0
        for nm, cs in _c2m.items():
            _newmem[nm] = set(_all_codes[_k:_k + len(cs)])
            _k = (_k + len(cs)) % max(len(_all_codes) - 1, 1)
        ths_mem = _newmem
        print("[pit] concept members shuffled (seed=%d)" % a.concept_shuffle, file=sys.stderr)
    code_concepts = {}
    for nm, cs in ths_mem.items():
        if nm not in concept_bull:
            continue
        for c in cs:
            code_concepts.setdefault(c, []).append(nm)
    # 板块：优先用细分行业 ETF（成交额最大的那只），无 ETF 的行业退回等权
    from datahub.fund_prices import load_industry_etfs
    etf, industry_etf_meta = load_industry_etfs(prefix_dir / "industry_etf.pkl" if prehistory else industry_etf_path)
    sectors = defaultdict(list)
    sector_panel = None
    fine_panel = None
    if a.sector_source in ("fine-pit","fine-static"):
        from research.rebuild.v7_fine_panel import FinePanel
        if a.mv_mode == "sec":
            raise ValueError("Fine-industry comparison requires fixed stock-level size constraints")
        sector_panel = FinePanel(a.sector_source, days, codes, etf, C, P, A,
                                 [not V7.is_excluded_code(c,_excl) for c in codes],proxy_mode=a.fine_proxies, cutoff=cutoff)
        fine_panel = sector_panel
        sectors,etf = sector_panel.sectors,sector_panel.quotes
    elif a.sector_source in SOURCES:
        if a.mv_mode == "sec":
            raise ValueError("研究板块对照需使用固定市值条件，以免混入现行行业的相对市值")
        sector_panel = SectorPanel(a.sector_source, days, codes, ind, etf, C,
                                   [not V7.is_excluded_code(c, _excl) for c in codes])
        sectors, etf = sector_panel.sectors, sector_panel.quotes
    elif a.sector_source == "concept":
        # ★ 2026-12-06 审计新增：**纯概念层** —— 用 68 个概念（成员 ≥ concept_pool 门槛）
        #   直接当板块单元。个股可属多个概念 ⇒ 同一只票会被多个概念各评估一次
        #   （取 best 时只保留一个，不影响结果，只影响耗时）。
        #   ⚠ 概念自身没有成交额字段（concept_daily.amount 为空），但下面的 else 分支
        #     用「成员个股成交额之和」合成 `sec_amt` ⇒ 概念放量下跌/量能比仍可计算，
        #     只是口径变成「概念内全部成员的成交额」，与 ETF 板块口径不完全可比。
        for _nm, _cs in ths_mem.items():
            if _nm not in concept_bull:
                continue
            for _c in _cs:
                if _c in ci:
                    sectors[_nm].append(_c)
        print(f"[sector] 纯概念层：{len(sectors)} 个概念单元", file=sys.stderr)
    else:
        for c in codes:
            s = ind.get(c)
            if s:
                sectors[s].append(c)
    day_i = {d: i for i, d in enumerate(days)}
    # ★ 2026-12-04：THS「近期强势」指数 883409.TI（仅 2023-06-20 起有数据）
    _strong = {}
    try:
        _pool_all = ROOT / "data" / "ths" / "idx_daily.pkl"
        if a.strong_code != "883409.TI" and _pool_all.exists():
            _all = pickle.loads(_pool_all.read_bytes())
            _strong = _all.get(a.strong_code) or {}
        _sp = ROOT / "data" / "ths" / "strong_index.pkl"
        if not _strong and _sp.exists():
            _strong = pickle.loads(_sp.read_bytes())
    except Exception:  # noqa: BLE001
        _strong = {}
    _strong_days = sorted(_strong)
    _strong_close = [float(_strong[k]["close"]) for k in _strong_days]
    _strong_ma7 = {}
    for _ii, _dd in enumerate(_strong_days):
        if _ii >= 7:
            _strong_ma7[_dd] = float(np.mean(_strong_close[_ii-7:_ii]))
    _strong_ok = {}
    for _ii, _dd in enumerate(_strong_days):
        if a.strong_gate == "ma7":
            _strong_ok[_dd] = (_dd in _strong_ma7 and _strong_close[_ii] > _strong_ma7[_dd])
        elif a.strong_gate == "ret5":
            _strong_ok[_dd] = (_ii >= 5 and _strong_close[_ii] > _strong_close[_ii-5])
    if a.strong_gate != "off" and not _strong_ok:
        raise SystemExit("[错误] 近期强势指数数据缺失，请先拉 data/ths/strong_index.pkl")
    sec_ret = {}; sec_above = {}; sec_updown = {}
    sec_amt = {}; sec_bull = {}; sec_bear = {}; sec_trend = {}
    sec_vol_ratio = {}; sec_share_chg5 = {}
    sec_close = {}; sec_ma7 = {}
    etf_share = {}
    _shp = ROOT / "data" / "etf" / "industry_etf_share.pkl"
    if _shp.exists():
        try:
            etf_share = pickle.loads(_shp.read_bytes())
        except Exception as _e:  # noqa: BLE001
            print(f"[份额] 读取失败（{type(_e).__name__}），资金流指标不可用", file=sys.stderr)
    for s, cs in sectors.items():
        # 逐日行业在买点按当日成员数过滤。卖点不能依赖全期曾加入该行业的股票数。
        if len(cs) < 5 and fine_panel is None:
            continue
        e = etf.get(s) if a.sector_source == "etf" or sector_panel is not None else None
        if e:
            cl = np.full(n_d, np.nan); r = np.full(n_d, np.nan); am = np.full(n_d, np.nan)
            for k, d in enumerate(e["dates"]):
                i = day_i.get(d)
                if i is None:
                    continue
                cl[i] = e["close"][k]; r[i] = e["pct"][k]/100.0; am[i] = e["amount"][k]
        else:
            js = [ci[c] for c in cs]
            # ★★ 2026-12-05（D7）修单位分叉：`P` 存的是 `pct_chg`（**百分数**，−4.26 表示 −4.26%），
            #   而上面 ETF 分支 `r[i] = e["pct"][k]/100.0` 是**小数**。此前本行漏了 /100
            #   ⇒ 61 个无 ETF 板块（110 个板块里的 55%）的 sec_ret 量级是正确值的 100 倍：
            #     · `cl = cumprod(1+r)` 因 1+r 常为负 ⇒ 综合类/铜/矿物制品等板块有 **500+ 天负价格**
            #       ⇒ 板块 MA7 / sec_above / sec_bull / sec_trend 全部失真；
            #     · 5 日强度 `prod(1+seg)-1` 中位 **−0.95**（正常应 ±0.05）⇒ 排序键与
            #       `MIN_SEC_RET5` 门槛对这些板块完全失效（等于随机放行/拦截）；
            #     · 卖点「板块单日跌 > 2.5%」写成 `sec_ret*100 < -2.5` ⇒ 对这些板块
            #       −1.8% 被算成 −180 ⇒ **只要板块跌就触发**，把「板块崩了才砍」变成「板块跌就砍」。
            #   `pick_v7.py` / `exit_v7.py` 是同一分支、同一个错 ⇒ 实盘与回测**同错**，
            #   因此两侧一致性检查从未发现它。取证：`artifacts/_chk_secunit.py`。
            r = np.nanmean(P[:, js], axis=1) / 100.0
            cl = np.cumprod(1 + np.nan_to_num(r))
            am = np.nansum(A[:, js], axis=1)
        sec_ret[s] = r
        sec_amt[s] = am
        # ★ 2026-12-06 审计（F7）：**板块 MA 的「有效收盘」口径与个股统一**。
        #   原先板块用 `seg.all()`（7 日必须全有值），个股用 `nanmean + ma_cnt >= MIN_MA_VALID`；
        #   当前 MIN_MA_VALID=7 时两者等价（窗口就是 7），但一旦把 MIN_MA_VALID 调小，
        #   板块侧仍要求 7 日全有 ⇒ 同一套「有效收盘」在两个对象上判据不同。
        #   统一为 `nanmean + ma_cnt >= a.min_ma_valid`：现值下**逐笔等价**（窗口=门槛=7）。
        ma = np.full(n_d, np.nan)
        ma_cnt = np.zeros(n_d, dtype=int)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            ma[i] = np.nanmean(seg)
            ma_cnt[i] = int(np.isfinite(seg).sum())
        ma28e = np.full(n_d, np.nan); ma56e = np.full(n_d, np.nan)
        for i in range(28, n_d):
            seg = cl[i-28:i]
            if np.isfinite(seg).all():
                ma28e[i] = seg.mean()
        for i in range(56, n_d):
            seg = cl[i-56:i]
            if np.isfinite(seg).all():
                ma56e[i] = seg.mean()
        sec_bull[s] = np.isfinite(ma) & np.isfinite(ma28e) & np.isfinite(ma56e) & (ma > ma28e) & (ma28e > ma56e)
        sec_bear[s] = np.isfinite(ma) & np.isfinite(ma28e) & np.isfinite(ma56e) & (ma < ma28e) & (ma28e < ma56e)
        sec_trend[s] = (ma/ma56e - 1)
        sec_above[s] = (np.isfinite(cl) & np.isfinite(ma) & (cl > ma)
                        & (ma_cnt >= int(a.min_ma_valid)))
        sec_close[s] = cl; sec_ma7[s] = ma
        up = np.where(r > 0, am, 0); dn = np.where(r < 0, am, 0)
        ratio = np.full(n_d, np.nan)
        for i in range(20, n_d):
            du = np.nansum(up[i-20:i]); dd = np.nansum(dn[i-20:i])
            ratio[i] = du/dd if dd > 0 else np.nan
        sec_updown[s] = ratio
        # 量能放大：当日成交额 / 前 20 日均额
        _vr = np.full(n_d, np.nan)
        for i in range(20, n_d):
            seg = am[i-20:i]
            if np.isfinite(seg).all() and seg.mean() > 0:
                _vr[i] = am[i] / seg.mean()
        sec_vol_ratio[s] = _vr
        # 资金流：ETF 份额 5 日变化率（净申购强度）
        _sh = etf_share.get(s)
        if fine_panel is not None:
            _sh = etf_share.get(fine_panel.industry[s], {})
            if not e.get("code") or _sh.get("code") != e["code"]:
                _sh = None
        if _sh:
            sv = np.full(n_d, np.nan)
            _m3 = {dd: k for k, dd in enumerate(_sh["dates"])}
            for i, dd in enumerate(days):
                k = _m3.get(dd)
                if k is not None:
                    sv[i] = _sh["share"][k]
            _chg = np.full(n_d, np.nan)
            for i in range(5, n_d):
                if np.isfinite(sv[i]) and np.isfinite(sv[i-5]) and sv[i-5] > 0:
                    _chg[i] = sv[i] / sv[i-5] - 1.0
            sec_share_chg5[s] = _chg
    # 个股量能结构
    up = np.zeros((n_d, n_c)); dn = np.zeros((n_d, n_c))
    up = np.where(P > 0, A, 0); dn = np.where(P < 0, A, 0)
    up20 = np.full((n_d, n_c), np.nan); dn20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        up20[i] = up[i-20:i].sum(axis=0); dn20[i] = dn[i-20:i].sum(axis=0)
    vma5 = np.full((n_d, n_c), np.nan)
    for i in range(5, n_d):
        vma5[i] = np.nanmean(A[i-5:i], axis=0)
    # ★ 2026-12-06（S1）：横截面涨幅分位阈值（PIT：只用当日、当日可得）。
    #   口径：在「当日有行情 且 成交额 ≥ min_amt」的票里取 `--pct-b-pctile` 分位。
    #   为什么不用全市场：微盘/停牌复牌票的涨幅分布会把分位拉偏，而买点本身有 1.25 亿地板。
    #   样本 < 200 只的日子视为不可判定 ⇒ 该日不买（fail-closed，不拿周末/半日市的畸形分位）。
    _pct_thr = np.full(n_d, np.nan)
    if a.pct_b_mode == "pctile":
        for i in range(n_d):
            _ok = np.isfinite(P[i]) & np.isfinite(A[i]) & (A[i] >= a.min_amt)
            if int(_ok.sum()) >= 200:
                _pct_thr[i] = float(np.nanpercentile(P[i][_ok], a.pct_b_pctile))
        _v = _pct_thr[np.isfinite(_pct_thr)]
        if len(_v):
            print(f"[pctile] 涨幅门槛 {a.pct_b_pctile:g}% 分位："
                  f"中位 {np.median(_v):.2f}% / p10 {np.percentile(_v, 10):.2f}% / "
                  f"p90 {np.percentile(_v, 90):.2f}%（有效 {len(_v)}/{n_d} 天）", file=sys.stderr)
    # 上证
    # ★ 2026-12-06（P0-3）：原先此处 `import scripts.backtest_plan_portfolio as B; pro=B.TX._pro()`
    #   并在**每次回测时实调 Tushare `index_daily`** ⇒ 供应商修订历史指数后同一条命令
    #   会跑出不同数字，且断网/CI 直接失败；而本地 data/index/sse_daily.pkl 已有 1215 天
    #   （含 amount、单位千元，与 Tushare 一致）。现统一走 `engine.v7_index.load_sse()`：
    #   本地优先、缺口只补不覆盖、来源写进产物 meta。
    from engine.v7_index import load_sse
    # ★ 2026-12-06 审计（D2）：**回测路径禁止联网补指数缺口**。
    #   原先 `load_sse(days)` 走默认 `allow_tushare=True` ⇒ 本地缺尾段时静默向 Tushare 补，
    #   同一条命令在不同日期跑，指数尾段可能来自不同版本的供应商数据，与「可复现」的承诺有张力。
    #   现在：只用本地快照；缺日由下面的「缺口不判跌破」分支显式统计并进 meta。
    #   要回测本地未覆盖的区间，先跑 `python scripts/fetch_sse_daily.py` 把本地补齐。
    index_opts = {"path": prefix_dir / "index.pkl"} if prehistory else {}
    _icl, _iamt, _idx_info = load_sse(days, allow_tushare=False, **index_opts)
    icl = np.array(_icl, dtype=float)
    iamt_yi = np.array(_iamt, dtype=float)      # 已是亿元（内部完成 /1e5）
    ima7 = np.full(n_d, np.nan)
    for i in range(7, n_d):
        ima7[i] = np.nanmean(icl[i-7:i])
    ima28 = np.full(n_d, np.nan)
    for i in range(28, n_d):
        ima28[i] = np.nanmean(icl[i-28:i])
    ima56 = np.full(n_d, np.nan)
    for i in range(56, n_d):
        ima56[i] = np.nanmean(icl[i-56:i])
    # ★ 2026-12-06 审计（D3）：指数缺日的处理口径统一。
    #   内核原先 `nan → market_ok=False → 全部清仓`，而实盘 `exit_v7` 在指数不可用时给
    #   `market_ok=None` ⇒ 不清仓 —— 同一个数据缺口，**回测清仓、实盘不动**，方向相反。
    #   按 LESSONS #23（「回测缺数据放行、实盘也要放行」）统一为**放行 + 显式标注**：
    #   缺日不判「跌破 MA7」，但计入 `meta.index_missing` 并告警；缺口 >5% 直接报错，
    #   避免拿一条残缺指数跑出假曲线（要补就先跑 scripts/fetch_sse_daily.py）。
    _idx_gap = [days[k] for k in range(n_d) if not np.isfinite(icl[k])]
    if _idx_gap:
        print(f"[指数] ⚠ {len(_idx_gap)} 个交易日无上证收盘（{_idx_gap[0]}~{_idx_gap[-1]}）"
              f"⇒ 这些日**不判大盘跌破**（与实盘同口径，见 meta.index_missing）", file=sys.stderr)
        if len(_idx_gap) > 0.05 * n_d:
            raise SystemExit(
                f"[错误] 上证指数缺 {len(_idx_gap)}/{n_d} 天（>5%）：先跑 "
                f"scripts/fetch_sse_daily.py 补齐 data/index/sse_daily.pkl 再回测")
    # ★ 大盘闸门均线（周期可填）：默认 7 = 原来的 MA7 口径。
    #   0 表示「不看大盘」，由 --market-gate 决定是否真正生效。
    _mma = int(a.market_ma)
    ima_gate = np.full(n_d, np.nan)
    if _mma > 0:
        for i in range(_mma, n_d):
            ima_gate[i] = np.nanmean(icl[i-_mma:i])
    # 换手率矩阵 + 20 日均换手
    TR = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        row = mkt.get(d) or {}
        for j, c in enumerate(codes):
            v = row.get(c) or {}
            t = v.get("turnover_rate")
            if t is not None:
                try:
                    TR[i, j] = float(t)
                except (TypeError, ValueError):
                    pass
    TR20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        seg = TR[i-20:i]
        cnt = np.isfinite(seg).sum(axis=0)
        _m = np.nanmean(np.where(np.isfinite(seg), seg, np.nan), axis=0)
        TR20[i] = np.where(cnt >= 10, _m, np.nan)

    mkt_bull = np.isfinite(ima7) & np.isfinite(ima28) & np.isfinite(ima56) & (ima7 > ima28) & (ima28 > ima56)
    mkt_bear = np.isfinite(ima7) & np.isfinite(ima28) & np.isfinite(ima56) & (ima7 < ima28) & (ima28 < ima56)

    # 板块近一年低点日期（滚动）
    sec_low_i = {}
    for s in sec_ret:
        am = sec_amt[s]
        r = np.nan_to_num(sec_ret[s])
        idxv = np.cumprod(1 + r)
        low_i = np.zeros(n_d, dtype=int)
        for i in range(n_d):
            lo = max(0, i-250)
            low_i[i] = lo + int(np.argmin(idxv[lo:i+1]))
        sec_low_i[s] = low_i

    # 板块连续走弱计数
    sec_weak = {k: np.zeros(n_d, dtype=int) for k in sec_above}
    for k in sec_above:
        for i in range(1, n_d):
            sec_weak[k][i] = (sec_weak[k][i-1] + 1) if (not sec_above[k][i]) else 0
    # 板块放量下跌
    sec_dump = {}
    for k in sec_ret:
        amt = sec_amt[k]
        vma = np.full(n_d, np.nan)
        for i in range(5, n_d):
            seg = amt[i-5:i]
            if np.isfinite(seg).all():
                vma[i] = seg.mean()
        sec_dump[k] = (sec_ret[k] < 0) & np.isfinite(vma) & (amt > a.dump_vol_mult*vma)
    sec_strength5 = {}
    for sname in sec_ret:
        r = sec_ret[sname]
        v = np.full(n_d, np.nan)
        for i in range(5, n_d):
            seg = r[i-5:i]
            if np.isfinite(seg).all():
                v[i] = float(np.prod(1 + seg) - 1)
        sec_strength5[sname] = v
    # 行业强度（每日）：trend=MA7/MA56-1；ret1=当日涨幅；ret5=近5日涨幅
    sec_strength = {}
    for sname in sec_ret:
        r = sec_ret[sname]
        if a.sector_rank == "ret1":
            sec_strength[sname] = r
        elif a.sector_rank == "ret5":
            v = np.full(n_d, np.nan)
            for i in range(5, n_d):
                seg = r[i-5:i]
                if np.isfinite(seg).all():
                    v[i] = float(np.prod(1 + seg) - 1)
            sec_strength[sname] = v
        else:
            sec_strength[sname] = sec_trend.get(sname, np.full(n_d, np.nan))
    # ★ ETF 综合评分（自上而下第一层）：趋势 + 资金流 + 量能 − 乖离惩罚
    #   score = z(ret5) + z(share_chg5) + z(vol_ratio) − z(bias7)；bias7=收盘/MA7−1
    etf_score = {}
    if a.etf_score:
        _secs = [s for s in sec_above]
        def _stack(d):
            return np.array([d.get(s, np.full(n_d, np.nan)) for s in _secs], dtype=float)
        _R = _stack(sec_strength); _S = _stack(sec_share_chg5); _V = _stack(sec_vol_ratio)
        _B = np.array([sec_close[s] / sec_ma7[s] - 1.0 for s in _secs], dtype=float)
        def _z(mat):
            if fine_panel is not None:
                mat = np.where([fine_panel.active[s] for s in _secs], mat, np.nan)
            mu = np.nanmean(mat, axis=0, keepdims=True)
            sd = np.nanstd(mat, axis=0, keepdims=True)
            return (mat - mu) / (sd + 1e-9)
        _score = _z(_R) + _z(_S) + _z(_V) - _z(_B)
        for k, s in enumerate(_secs):
            etf_score[s] = _score[k]

    # 每日全市场成交额（亿元）
    _mkt_amt = {}
    for _d in days:
        _mkt_amt[_d] = sum(float(v.get("amount") or 0) for v in (mkt.get(_d) or {}).values()) / 1e5
    # ★ 2026-12-06（用户口径）：**成交额门槛随时间自适应**。
    #   问题：`MIN_AMT=5000万` 是绝对数，而市场活跃度随年份系统变化（2022 低迷 / 2026 活跃，
    #   还有货币因素）⇒ 同一个绝对值在 2022 是「很活跃」、在 2026 只是「中等」，等于隐含
    #   给不同年份设了不同门槛。
    #   做法（两种口径，均可 A/B）：
    #     adaptive = min_amt × clip(上证当日成交额 / 其近250日中位数, 0.5, 3.0)
    #                —— 保留「绝对量级」的经济含义，同时把年份缩放掉；
    #     ratio    = min_amt_ratio × 个股自身近 250 日均额
    #                —— 完全相对化（不看绝对金额），缺数据 fail-closed。
    #   默认仍是 fixed（不改既有基准）。
    _amt_scale = np.ones(n_d)
    if a.min_amt_mode == "adaptive":
        _ia = np.array([float(x) if np.isfinite(x) else np.nan for x in iamt_yi], dtype=float)
        for i in range(20, n_d):
            _seg = _ia[max(0, i - 250):i]
            _med = np.nanmedian(_seg) if np.isfinite(_seg).any() else np.nan
            if np.isfinite(_med) and _med > 0 and np.isfinite(_ia[i]):
                _amt_scale[i] = float(np.clip(_ia[i] / _med, 0.5, 3.0))
    _amt250_cache: dict[tuple[int, int], float] = {}

    def _amt250(i: int, j: int) -> float:
        """个股近 250 交易日日均成交额（元）；不足 60 天视为不可判定。"""
        k = (i, j)
        if k in _amt250_cache:
            return _amt250_cache[k]
        _seg = A[max(0, i - 250):i, j]
        _ok = np.isfinite(_seg)
        v = float(_seg[_ok].mean()) if _ok.sum() >= 60 else float("nan")
        _amt250_cache[k] = v
        return v
    from engine.v7_universe import daily_scores
    _SENT = daily_scores(ROOT / "data/sentiment/series.pkl")
    _CAND_DUMP = []
    _TAIL = {}
    # 旧缓存按行号取值，无法区分缺失的尾盘或重复 bar。只信任校验时间戳后的缓存。
    from scripts.rebuild_tail30_cache import CACHE_PATH, tail30
    if CACHE_PATH.exists():
        with CACHE_PATH.open("rb") as fh:
            _TAIL = pickle.load(fh)
    tail_missing = 0
    quartile_checked = quartile_rejected = 0
    idx_day = {dd: _k for _k, dd in enumerate(days)}
    pos = []
    trades = []
    eq = 1.0
    mv_missing: set[str] = set()   # 市值面板整日缺失的交易日（这些日不开仓）
    # ★ 2026-12-04：市值约束可选口径（fixed/pct/sec/off）
    _mv_pct_lim: dict[str, float] = {}
    _mv_sec_med: dict[tuple[str, str], float] = {}
    if a.mv_mode == "pct":
        for _d, _row in MV.items():
            _vals = [float(v) for v in _row.values() if v and float(v) > 0]
            if _vals:
                _mv_pct_lim[_d] = float(np.percentile(_vals, a.mv_pct))
    elif a.mv_mode == "sec":
        _by_sec: dict[tuple[str, str], list[float]] = {}
        for _d, _row in MV.items():
            for _c, _v in _row.items():
                _s = ind.get(_c)
                _m = float(_v) if _v else 0.0
                if _s and _m > 0:
                    _by_sec.setdefault((_d, _s), []).append(_m)
        _mv_sec_med = {k: float(np.median(v)) for k, v in _by_sec.items() if v}
    # ★ 2026-12-04 修（P0-4）：分年同时记两种口径。
    #   此前只记 `pnl`（逐笔算术累加）却对外称「年内累计」，导致 5 个分年数串联只有
    #   +1169%，与总收益 +1831% 差 662pp —— 一张成绩单里并存两套口径。
    #   现在：`mult` 累乘（= 真实年内复利，与 cum 同口径）、`pnl` 保留算术和仅作对照。
    yearly = defaultdict(lambda: {"n": 0, "pnl": 0.0, "mult": 1.0})
    pending_buy = None
    blocked_exit_attempts = 0
    blocked_conditional_buys = 0
    price_scale = PriceScale(cache_path, ROOT / "data" / "adj" / "adj_factor.pkl")
    cache_end = max(mkt)

    def _scale(code, day):
        # 冻结行情的锚可能早于当前因子文件的最后一天。
        return price_scale(code, day) / price_scale(code, cache_end)

    if exit_panel_writer is not None:
        exit_panel_writer(days, sec_close, sec_weak, sec_ret, sec_dump, icl, ima_gate, _SENT, industry_etf_meta)
        return 0

    def _settle_exits(day, field):
        nonlocal pos, eq, blocked_exit_attempts

        def fill_price(p):
            code = p["code"]
            quote = price_bounds.quote(code, day, (mkt.get(day) or {}).get(code),
                                       "09:30" if field == "open" else "15:00")
            return sell_price(quote, code=code, date=day,
                              name=stock_name(master, code, day), scale=_scale(code, day), field=field)

        pos, fills = match_exit_orders(pos, day, fill_price, at_close=field == "close")
        blocked_exit_attempts += sum(bool(p.get("exit_signal_date")) and p["date"] < day for p in pos)
        for p, px in fills:
            _record_exit(p, px, day, "09:30" if field == "open" else "15:00")

    def _record_exit(p, px, day, exit_time):
        nonlocal eq
        ret = px / p["entry"] - 1 - COST
        weight = (0.5 if p["type"] == "A" else 1.0) / a.max_pos
        account_ret = ret * weight
        eq *= 1 + account_ret
        year = yearly[day[:4]]
        year["n"] += 1
        year["pnl"] += account_ret
        year["mult"] *= 1 + account_ret
        trades.append({"code": p["code"], "entry": p["date"], "exit": day, "ret": ret,
                       "entry_px": p["entry"], "exit_px": px, "sector": p["sector"],
                       "why": p["why"], "exit_rules": p["exit_rules"],
                       "exit_signal_date": p["exit_signal_date"], "type": p["type"],
                       "exit_time": exit_time, "weight": weight,
                       "conc_n": p["conc_n"], "rr": p["rr"]})

    def _fill_buy(order, i):
        nonlocal _auc_missing, blocked_conditional_buys
        # At the next open, the preceding signal close is the most recent dated assignment.
        cap_positions = ([dict(p, sector=fine_panel.sector_at(i-1, ci[p["code"]])) for p in pos]
                         if fine_panel is not None else pos)
        if candidate_study is None and not has_entry_capacity(cap_positions, order["sector"], a.max_pos, a.max_per_sec):
            blocked_conditional_buys += 1
            return
        code, day = order["code"], days[i]
        if not eligible(master, code, day, _excl, ST_PIT):
            return
        j = ci[code]
        px = O[i, j]
        if __import__("os").environ.get("ENTRY_MODE", "open") == "close":
            px = C[i-1, j]  # 研究用旧价对照
        else:
            quote = price_bounds.quote(code, day, (mkt.get(day) or {}).get(code))
            px = trade_price(quote, side="buy", code=code, date=day,
                             name=stock_name(master, code, day), scale=_scale(code, day))
            if px is None or high_open_blocked(px, quote.get("pre_close"), a.abort_open_gap, _scale(code, day)):
                return
        if not np.isfinite(px) or px <= 0:
            return
        if _AUCTION and a.auction_max_gain is not None and a.auction_max_gain >= 0:
            auc = (_AUCTION.get(day) or {}).get(code)
            if auc and float(auc.get("o") or 0) > 0:
                gain = (float(auc["c"]) / float(auc["o"]) - 1) * 100
                if gain > a.auction_max_gain:
                    _auc_blocked.append({"signal_day": days[i-1], "buy_day": day,
                                         "code": code, "auction_gain_pct": round(gain, 3)})
                    return
            else:
                _auc_missing += 1
        pos.append({**order, "entry": float(px), "date": day})

    from engine import v7_members
    member_dates = (v7_members.available() if a.concept_src == "narrow" and a.concept_pool == "ge50"
                    and not a.concept_shuffle and a.sector_source != "concept" else [])
    strict_members = None
    if a.concept_members == "observed":
        strict_members = v7_members.observed_updates(ths_day, cutoff=cutoff, through=days[-1])
        member_dates = sorted(strict_members)
        code_concepts = defaultdict(list)
    member_day = None
    for i in range(first_signal_i, n_d):
        d = days[i]
        observed = v7_members.as_of(d, member_dates)
        if observed != member_day:
            member_day = observed
            code_concepts = defaultdict(list)
            snapshot = strict_members[observed] if strict_members is not None else v7_members.read(observed)
            for nm, members in snapshot.items():
                if nm in concept_bull and len(members) >= V7.CONCEPT_POOL_MIN_MEMBERS:
                    for c in members:
                        code_concepts[c].append(nm)

        if a.exit_at_next_open:
            _settle_exits(d, "open")
        if candidate_study is not None:
            for order in candidate_study.opening_orders(d):
                if candidate_study.reuses_entries and order["rr"] is None:
                    rr = _rr_tech(i - 1, ci[order["code"]])
                    order["rr"] = round(float(rr), 3) if np.isfinite(rr) else None
                _fill_buy(order, i)
        if pending_buy is not None:
            _fill_buy(pending_buy, i)
            pending_buy = None
        if a.intraday_stop > 0:
            from research.rebuild.v7_minute_stop import stop_fill
            for position in pos.copy():
                code = position["code"]
                hit, minute, price = stop_fill(
                    position, d, price_bounds.quote(code, d, (mkt.get(d) or {}).get(code), None), _scale(code, d),
                    stock_name(master, code, d), a.intraday_stop, ROOT / "data/minute/by_stock")
                if hit:
                    position.setdefault("exit_signal_date", d)
                    position.update(exit_rules=["minute_stop"], why="盘中止损")
                if price is not None:
                    _record_exit(position, price, d, minute)
                    pos.remove(position)
        # ★ 2026-12-06（D3）：先区分「指数可判定」与「指数缺口」，缺口不静默当成跌破。
        _idx_known_i = bool(np.isfinite(icl[i]) and (_mma <= 0 or np.isfinite(ima_gate[i])))
        if _mma <= 0:
            market_ok = True
        elif _idx_known_i:
            market_ok = bool(icl[i] >= ima_gate[i])
        else:
            market_ok = True          # 缺口：不判跌破（fail-open，与 exit_v7 的 None 同口径）
        # ★★ 2026-12-06 审计（A8）：`--min-mkt-amt`（全市场成交额下限）是**买入侧**约束。
        #   原实现写成 `market_ok = False`，而下面 5 行的「大盘破 MA7 ⇒ 全部清仓」分支
        #   判的正是 `not market_ok` ⇒ 一旦启用该参数，成交额不足的日子会把**持仓全部卖出**，
        #   与 help 文本 / `MARKET_AMT_MIN_YI` 的语义（「只挡开仓、卖出不受影响」）相反。
        #   默认 0 关闭 ⇒ 对现行基准 0 影响；但这是一个「一开就改错方向」的陷阱，必须修。
        _mkt_amt_block_buy = (a.min_mkt_amt > 0
                              and _mkt_amt.get(d, 0.0) < a.min_mkt_amt)
        # 买入闸门：gate=on 时指数缺口按「不满足」处理（不拿残缺数据开新仓）
        market_ok_entry = True if a.market_gate != "on" else (market_ok and _idx_known_i)
        if a.market_ma28 and _idx_known_i:
            market_ok = market_ok and np.isfinite(ima28[i]) and icl[i] > ima28[i]*(1 + a.market_buf)
        market_break = (a.market_gate != "all-off" and _idx_known_i and not market_ok
                        and "market_break" not in _DIS)
        _sent = _SENT.get(d)
        # 市场门只拦截新买单，不妨碍已有仓位执行退出。
        _ladder = ladder_day.get(d)
        _sent_block_buy, _ladder_block = entry_blocks(
            _sent, (_ladder or {}).get("limit_up"), sent_min=a.sent_min,
            sent_max=a.sent_max, min_limit_up=a.min_limit_up)
        if a.min_board_height > 0 and (_ladder is None or _ladder["max_height"] < a.min_board_height):
            _ladder_block = True
        _entry_gate_ok = market_ok if a.market_gate == "on" else True
        _promo = _ladder.get("promo") if _ladder is not None else None
        _promo_block = (a.promo_min > 0
                        and (_promo is None or not np.isfinite(_promo)
                             or _promo < a.promo_min))
        _block_buy = (_sent_block_buy or _ladder_block or _promo_block or _mkt_amt_block_buy
                      or (not _entry_gate_ok and not a.market_off_bull))
        # 卖：个股/板块
        for p in pos:
            if p.get("exit_signal_date"):
                continue
            j = ci[p["code"]]
            s = fine_panel.sector_at(i, j) if fine_panel is not None else p["sector"]
            # ★ 2026-12-06（S4）：把「个股破 MA7」与「个股放量下跌」拆成独立标志，
            #   用于单条卖点消融（`--disable-sell-rules stock_break` / `stock_dump`）。
            #   原实现是一个 `or` 表达式 ⇒ 想测单条贡献只能整段注释，属于探针式改代码。
            code = p["code"]
            close = quote_price(mkt[d].get(code))
            stock_ma = None
            stock_ma_valid = 0
            if alt_ma_rule and np.isfinite(close):
                _seg = [quote_price(mkt[dd].get(code)) for dd in days[max(0, i-a.exit_ma):i]]
                stock_ma = prior_stock_ma(_seg, a.exit_ma)
                stock_ma_valid = int(sum(1 for v in _seg if np.isfinite(v) and v > 0))
            state = ExitState(code=code, sector=s, close=close, pct=P[i, j] if np.isfinite(close) else None,
                              stock_exit_ma=stock_ma, stock_exit_ma_period=a.exit_ma,
                              stock_exit_ma_valid=stock_ma_valid,
                              ma7=ma7[i, j], ma_valid=ma7_cnt[i, j], amt=A[i, j], vma5=vma5[i, j],
                              sec_ret=sec_ret[s][i] if s in sec_ret else None,
                              sec_weak=sec_weak[s][i] if s in sec_weak else 0,
                              sec_dump=bool(sec_dump[s][i]) if s in sec_dump else False)
            hits = [rule for rule, _ in regular_triggers(
                state, vol_mult=a.dump_vol_mult, weak_days=a.sec_weak_days,
                drop_pct=a.exit_sec_drop, ma_valid_need=a.min_ma_valid) if rule not in _DIS]
            _sl_hit = (a.stop_loss > 0 and np.isfinite(C[i, j])
                       and C[i, j] <= p["entry"] * (1 - a.stop_loss / 100))
            if exit_study is not None:
                lag_score = _SENT.get(days[i - a.sent_lag]) if i >= a.sent_lag else None
                hold = (_idx_known_i and market_ok and a.sent_hold >= 0 and lag_score is not None
                        and lag_score > a.sent_hold and not _sl_hit)
                decision = exit_study.decide(i, code, s, C[:, j], sec_close.get(s), hits, market_break, hold)
                if holding_rules is not None:
                    decision += holding_rules(C[idx_day[p["date"]]:i+1, j], p["entry"], hold)
                if _sl_hit and "stop_loss" not in decision:
                    decision.insert(int("market_break" in decision), "stop_loss")
                if decision:
                    why = "止损" if decision[0] == "stop_loss" else exit_study.reason(decision)
                    p.update(exit_signal_date=d, exit_rules=decision, why=why)
                continue
            _bad_break = "stock_break" in hits
            _bad_dump = "stock_dump" in hits
            alt_ma_hit = alt_ma_rule in hits
            bad_stock = _bad_break or alt_ma_hit or _bad_dump
            if market_break:
                p.update(exit_signal_date=d, exit_rules=["market_break"] + (["stop_loss"] if _sl_hit else [])
                         + hits, why=f"大盘破MA{a.market_ma}")
                continue
            if _sl_hit:
                bad_stock = True
            if a.exit_ma56 and np.isfinite(ma56[i, j]) and np.isfinite(C[i, j]) and C[i, j] < ma56[i, j]:
                bad_stock = True
            if a.exit_false_break > 0 and np.isfinite(C[i, j]) and p.get("brk"):
                _held = sum(1 for _x in days if str(p["date"]) < _x <= d)
                if _held <= a.exit_false_break and C[i, j] < float(p["brk"]):
                    bad_stock = True
            if a.exit_resistance > 0 and np.isfinite(C[i, j]):
                _n = a.exit_resistance
                _hi = np.nanmax(C[i-_n:i, j]) if i > _n else np.nan
                if np.isfinite(_hi) and C[i, j] >= _hi * (1 - a.exit_resistance_buf/100.0):
                    bad_stock = True
            # ★ 2026-12-03 卖点实验：均线周期 / 时间止损 / 止盈 / 移动止盈
            if a.max_hold > 0:
                _hd = sum(1 for _x in days if p["date"] < _x <= d)
                if _hd >= a.max_hold:
                    bad_stock = True
            if a.take_profit > 0 and np.isfinite(C[i, j]) and (C[i, j]/p["entry"] - 1)*100 >= a.take_profit:
                bad_stock = True
            if a.trail_give > 0 and np.isfinite(C[i, j]):
                _ei = idx_day.get(p["date"], i)
                _hk = [float(C[_t, j]) for _t in range(_ei, i+1) if np.isfinite(C[_t, j])]
                if _hk and C[i, j] <= max(_hk) * (1 - a.trail_give/100.0) + 1e-12:
                    bad_stock = True
            # ★ 2026-12-06（S4）：板块三条卖点同样拆开，便于单条消融。
            _bad_weak = False
            _bad_sdump = False
            _bad_drop = False
            if a.exit_mode == "loose":
                bad_sec = (s in sec_ret and np.isfinite(sec_ret[s][i]) and sec_ret[s][i]*100 < a.loose_stock_drop)
            else:
                _bad_weak = "sector_weak" in hits
                _bad_sdump = "sector_dump" in hits
                _bad_drop = "sector_drop" in hits
                bad_sec = _bad_weak or _bad_sdump or _bad_drop
            if a.sent_exit >= 0 and _SENT.get(d) is not None and _SENT[d] < a.sent_exit:
                bad_stock = True
            _sd = days[i - a.sent_lag] if i - a.sent_lag >= 0 else d
            # ★ 2026-12-06（S5）：浮盈条件化抑制。语义同「强势日不下车」，但用**持仓自身**
            #   的浮盈做条件，而不是全市场情绪分（后者只有 2 笔支撑）。
            _profit_pct = ((C[i, j] / p["entry"] - 1) * 100
                           if (np.isfinite(C[i, j]) and float(p.get("entry") or 0) > 0) else np.nan)
            _hold_profit = (a.hold_if_profit_above >= 0 and np.isfinite(_profit_pct)
                            and _profit_pct > a.hold_if_profit_above)
            # ★ 2026-12-06（D1）：情绪抑制必须同时满足「大盘可判定」。
            #   实盘 `engine/v7_exit.decide()` 的条件是 `st.market_ok is True`
            #   ⇒ 指数不可用（None）时**不抑制、照卖**（宁可卖，不赌）。
            #   内核此前不看这个条件 ⇒ 缺口日回测会抑制、实盘不抑制，两侧相反。
            #   现在把「大盘可判定」显式写进内核（数据完整时恒为 True，对基准 0 影响）。
            if ((a.sent_hold >= 0 and _idx_known_i and market_ok
                 and _SENT.get(_sd) is not None and _SENT[_sd] > a.sent_hold)
                    or _hold_profit):
                bad_stock = False
                bad_sec = False
            # ★ 灾难止损不被情绪抑制：情绪抑制的语义是「强势日不因常规卖点下车」，
            #   不适用于灾难保护。与 engine/v7_exit.decide() 的 short-circuit 一致。
            if _sl_hit:
                bad_stock = True
            if a.no_sec_weak and (s in sec_weak):
                # 组件已按 `--disable-sell-rules` 置位 ⇒ 这里直接复用，避免绕过消融开关。
                bad_sec = _bad_sdump or _bad_drop
            if a.no_sector_exit:
                bad_sec = False
            if bad_stock or bad_sec:
                flags = [("stop_loss", _sl_hit), ("stock_break", bad_stock and _bad_break),
                         (alt_ma_rule, bad_stock and alt_ma_hit),
                         ("stock_dump", bad_stock and _bad_dump),
                         ("sector_weak", bad_sec and _bad_weak and not a.no_sec_weak),
                         ("sector_dump", bad_sec and _bad_sdump), ("sector_drop", bad_sec and _bad_drop)]
                p.update(exit_signal_date=d, exit_rules=[rule for rule, hit in flags if hit] or ["research_exit"],
                         why="止损" if _sl_hit else ("板块卖点" if bad_sec else "个股卖点"))
        if not a.exit_at_next_open:
            _settle_exits(d, "close")  # 研究用收盘成交对照，同日买入的仍受 T+1 限制。
        if candidate_study is not None and candidate_study.reuses_entries:
            continue
        # 收盘只拟候选；明早先撮合卖出，仅在真实仓位允许时执行该候选。
        projected = [p for p in pos if a.avoid_open_rotation or not (a.exit_at_next_open and p.get("exit_signal_date"))]
        if candidate_study is not None:
            # Independent hypothetical lots price each candidate. The study later replays the single account.
            projected = []
        # ★ 2026-12-04：买入闸门在此生效（卖出已在上方跑完）。
        #   同时：最后一个交易日没有「次日开盘」可成交 ⇒ 也只判卖出、不开新仓。
        if _block_buy or (i + 1 >= n_d and not observe_last_close):
            continue
        if len(projected) >= a.max_pos:
            continue
        # ★ 大盘量能约束（2026-12-02）：只挡**开仓**，卖出逻辑已在上面跑完。
        if a.market_amt_min_yi > 0 and not (
                np.isfinite(iamt_yi[i]) and iamt_yi[i] >= a.market_amt_min_yi):
            continue
        _sec_count = defaultdict(int)
        for _p in projected:
            sector_now = fine_panel.sector_at(i, ci[_p["code"]]) if fine_panel is not None else _p["sector"]
            _sec_count[sector_now] += 1
        # 买：找候选
        _top_secs = None
        if a.top_sector > 0:
            _ranked = []
            _src = etf_score if (a.etf_score and a.rank == "etfscore") else sec_strength
            for _s2 in sec_ret:
                if fine_panel is not None and not fine_panel.active[_s2][i]:
                    continue
                _v2 = _src.get(_s2, np.full(n_d, np.nan))
                if np.isfinite(_v2[i]):
                    _ranked.append((_v2[i], _s2))
            _ranked.sort(reverse=True)
            _top_secs = {_s2 for _, _s2 in _ranked[:a.top_sector]}
        best = None
        for s, cs in sectors.items():
            industry_name = fine_panel.industry[s] if fine_panel is not None else s
            if _top_secs is not None and s not in _top_secs:
                continue
            if _sec_count[s] >= a.max_per_sec:
                continue
            if len(cs) < 5 or s not in sec_above:
                continue
            if not a.sector_above_off and not sec_above[s][i]:
                continue
            if not market_ok_entry:
                # 大盘破 MA7 时只允许做「多头排列」的板块
                if not (s in sec_bull and bool(sec_bull[s][i])):
                    continue
            if not a.sector_updown_off and s in sec_updown and np.isfinite(sec_updown[s][i]) and sec_updown[s][i] < 1.0:
                continue
            if a.align_mode:
                if a.run_mode == "bull" and mkt_bull[i]:
                    if not (s in sec_bull and bool(sec_bull[s][i])):
                        continue
                elif a.run_mode == "bear" and mkt_bear[i]:
                    _is_bull = s in sec_bull and bool(sec_bull[s][i])
                    if a.bear_mode == "div":
                        if industry_name not in DIVETFS:
                            continue
                    elif a.bear_mode == "bull":
                        if not _is_bull:
                            continue
                    else:
                        if not (_is_bull or industry_name in DIVETFS):
                            continue
            lo = sec_low_i[s][i]
            if sector_panel is not None:
                cs = sector_panel.members(s, i).tolist()
                if a.sector_source in ("fine-pit","fine-static") and len(cs) < 5:
                    continue
            for c in cs:
                j = ci[c]
                if not np.isfinite(C[i, j]) or not np.isfinite(ma7[i, j]):
                    continue
                # ★ 2026-12-04：MA7 必须由 7 个真实收盘价算出（与 pick_v7 同口径）。
                #   此前 nanmean 只要 1 天有值就非 NaN ⇒ 复牌/次新股可用「1 个收盘价」当 MA7。
                #   历史 89 笔对照中受影响 0 笔，故收紧后基准不变（config.MIN_MA_VALID）。
                if int(np.isfinite(C[max(0, i - V7.MIN_MA_VALID):i, j]).sum()) < V7.MIN_MA_VALID:
                    continue
                if V7.is_excluded_code(c, _excl):
                    continue
                # 次新股：首日就在面板里的老票放行，只挡「中途才出现」的票。
                if (a.min_list_days > 0 and _has_data[j] and _first_ok[j] > 0
                        and (i - int(_first_ok[j])) < a.min_list_days):
                    continue
                # ★ ST/退 按**信号日 PIT 名称**排除（2026-12-01 深夜补）。
                #   此前 docstring 写着「排除 ST」但代码**一行都没有** —— 回测可买 ST/退。
                #   实测补齐后 110 笔 → 110 笔（0 笔变化）、挡掉 7192 个候选「个股-日」
                #   ⇒ 历史上 ST 从未排到第 1 名，这条是**零成本的保险**。
                #   ⚠ 但它从 2026-07 起会**真正承重**：主板 ST 涨跌幅限制在 2026-07
                #   由 ±5% 放宽到 ±10%（逐月 max|pct| 从 5.x% 台阶跳到 10.x%，
                #   2022-01~2026-06 的 ST 日涨幅 >6% 样本数恒为 0，2026-07 起每月上百笔），
                #   所以「pct>6%」不再结构性排除 ST，B 买点能打到 ST 票上。
                if not eligible(master, c, d, _excl, ST_PIT):
                    continue
                # 成交额门槛（三口径，见 `_amt_scale` 处注释）：
                #   fixed     = 绝对值（现行）
                #   adaptive  = 绝对值 × 市场活跃度缩放（年份中性）
                #   ratio     = 个股自身 250 日均额倍数（完全相对化）
                if a.min_amt_mode == "adaptive":
                    if not (A[i, j] >= a.min_amt * _amt_scale[i]):
                        continue
                elif a.min_amt_mode == "ratio":
                    _av = _amt250(i, j)
                    if not (np.isfinite(_av) and _av > 0 and A[i, j] >= a.min_amt_ratio * _av):
                        continue
                else:
                    if not np.isfinite(A[i, j]) or A[i, j] < a.min_amt:
                        continue
                # 市值面板缺失、覆盖不足或个股值无效时拒绝新仓。
                if a.mv_mode != "off" and (a.mv_min > 0 or a.max_mv > 0 or a.mv_mode in ("pct", "sec")):
                    _day_mv = MV.get(d) or {}
                    if len(_day_mv) >= 1000:
                        _mvv = _day_mv.get(c)
                        _mv = float(_mvv) if _mvv else None
                        if _mv is None or not np.isfinite(_mv) or _mv <= 0:
                            continue
                        if a.mv_min > 0 and _mv < a.mv_min:
                            continue
                        if a.mv_mode == "fixed":
                            if a.max_mv > 0 and _mv > a.max_mv:
                                continue
                        elif a.mv_mode == "pct":
                            _lim = _mv_pct_lim.get(d)
                            if _lim and _mv > _lim:
                                continue
                        elif a.mv_mode == "sec":
                            _sm = _mv_sec_med.get((d, ind.get(c) or ""))
                            if _sm and _mv > a.mv_sec_mult * _sm:
                                continue
                    else:
                        mv_missing.add(d)
                        continue
                # 三类买点
                btype = None
                if a.entry_mode == "support":
                    _m28 = ma28[i, j]
                    if (np.isfinite(_m28) and _m28 > 0 and np.isfinite(ma7[i, j])
                            and ma7[i, j] > _m28 and C[i, j] >= _m28
                            and (C[i, j] / _m28 - 1) * 100 <= a.support_near):
                        btype = "B"
                elif a.entry_mode == "pullback":
                    for _k in range(1, a.pullback_confirm_days + 1):
                        _b = i - _k
                        if _b < 21:
                            continue
                        _hi = np.nanmax(C[_b-20:_b, j])
                        _near = abs(C[i, j]/C[_b, j] - 1)*100 <= a.pullback_confirm_band
                        if np.isfinite(_hi) and C[_b, j] > _hi and _near:
                            btype = "B"
                            break
                elif a.entry_mode == "ma7_pullback":
                    # ★ 2026-12-06 审计新增（研究口径，实盘未接）：人工经验第三档买点。
                    #   条件全部 PIT（只用 i 及之前的 K 线）：
                    #     ① 过去 `--pullback-lookback` 日内存在突破日 b：
                    #        C[b] > MA7[b] 且 C[b-1] <= MA7[b-1]（上穿）且 P[b] > pct_b；
                    #     ② b+1 ~ i-1 日收盘不得跌破 MA7*(1-break_band%)（回踩不破）；
                    #     ③ 当日最低价触及 MA7*(1+touch_band%) 以内（确实回踩到均线）；
                    #     ④ 当日收盘 > MA7 且 0 < 涨幅 <= pct_b（重新站上，不追高）；
                    #     ⑤ 当日放量 A > vol_b × vma5（重新获得量能确认）。
                    #   ⚠ 与 `--second-entry-days` 的区别：后者是 breakout 的**附加**信号，
                    #     本模式**替代** breakout ⇒ 两者不可混为「回踩买点」的同一证据。
                    if (np.isfinite(ma7[i, j]) and np.isfinite(vma5[i, j])
                            and C[i, j] > ma7[i, j]
                            and 0 < P[i, j] <= a.pct_b
                            and A[i, j] > a.vol_b * vma5[i, j]
                            and L[i, j] <= ma7[i, j] * (1 + a.pullback_touch_band / 100.0)):
                        for _k in range(max(1, int(a.pullback_min_gap)), int(a.pullback_lookback) + 1):
                            _b = i - _k
                            if _b < 8:
                                continue
                            if not (np.isfinite(ma7[_b, j]) and np.isfinite(ma7[_b-1, j])):
                                continue
                            if not (C[_b, j] > ma7[_b, j] and C[_b-1, j] <= ma7[_b-1, j]
                                    and P[_b, j] > a.pct_b):
                                continue
                            _ok = True
                            for _t in range(_b + 1, i):
                                if (np.isfinite(ma7[_t, j]) and np.isfinite(C[_t, j])
                                        and C[_t, j] < ma7[_t, j] * (1 - a.pullback_break_band / 100.0)):
                                    _ok = False
                                    break
                            if _ok:
                                btype = "B"
                                break
                elif np.isfinite(C[i, j]) and np.isfinite(ma7[i, j]) and np.isfinite(vma5[i, j]):
                    # ★ 2026-12-06（S1）：涨幅门槛按模式取；pctile 且当日不可判定时为 NaN
                    #   ⇒ 下面所有比较自然为 False（不买），无需额外分支。
                    _pb = (a.pct_b if a.pct_b_mode == "abs" else _pct_thr[i])
                    if a.breakout_mode == "ma7":
                        above = C[i, j] > ma_b[i, j]
                        cross = above and i > 0 and np.isfinite(ma_b[i-1, j]) and C[i-1, j] <= ma_b[i-1, j]
                    else:
                        _n = 20 if a.breakout_mode == "high20" else 60
                        _hi = np.nanmax(C[i-_n:i, j]) if i > _n else np.nan
                        cross = np.isfinite(_hi) and C[i, j] > _hi and C[i-1, j] <= _hi
                    if cross and _pb < P[i, j] <= a.pct_max and A[i, j] > a.vol_b*vma5[i, j]:
                        btype = "B"
                    elif (a.second_entry_days > 0 and np.isfinite(ma28[i, j])
                          and C[i, j] > ma7[i, j] and C[i, j] > ma28[i, j]
                          and L[i, j] <= ma7[i, j]*1.01
                          and A[i, j] > a.vol_b*vma5[i, j]
                          and 0 < P[i, j] <= _pb):
                        for _k in range(1, a.second_entry_days + 1):
                            _bk = i - _k
                            if _bk < 1 or not (np.isfinite(ma7[_bk, j]) and np.isfinite(ma7[_bk-1, j])):
                                continue
                            if (C[_bk, j] > ma7[_bk, j] and C[_bk-1, j] <= ma7[_bk-1, j]
                                    and P[_bk, j] > _pb):
                                btype = "B"
                                break
                    elif cross and A[i, j] > 1.0*vma5[i, j]:
                        btype = "C"
                    elif (C[i, j] <= ma7[i, j] and C[i, j] > ma7[i, j]*0.97
                          and A[i, j] < 0.8*vma5[i, j]):
                        btype = "A"
                if btype is None or btype not in a.types:
                    continue
                if a.entry_ma28 and not (np.isfinite(ma28[i, j]) and C[i, j] > ma28[i, j]):
                    continue
                _cls = code_concepts.get(c, [])
                if _hot_stocks and c not in _hot_stocks.get(d, set()):
                    continue
                _seal = seal_day.get(d, {}).get(c)
                if _seal is not None and a.seal_max_time not in ("", "-1"):
                    if str(_seal[0]) > str(a.seal_max_time).zfill(6):
                        continue
                if _seal is not None and int(a.seal_max_open) >= 0:
                    if int(_seal[1]) > int(a.seal_max_open):
                        continue
                if _hot_sectors and s not in _hot_sectors.get(d, set()):
                    continue
                if _hot_concepts and not (set(_cls) & _hot_concepts.get(d, set())):
                    continue
                _bull_n = sum(1 for nm in _cls if concept_bull[nm][i])
                # 共振：所属概念中 5 日上涨的个数 + 最强概念 5 日涨幅
                _strong_cs = [nm for nm in _cls
                           if nm in concept_ret5 and np.isfinite(concept_ret5[nm][i])
                           and concept_ret5[nm][i] > 0]
                _n_strong = len(_strong_cs)
                _c5max = max((float(concept_ret5[nm][i]) for nm in _cls
                              if nm in concept_ret5 and np.isfinite(concept_ret5[nm][i])),
                             default=np.nan)
                if a.strong_gate != "off" and _strong_ok.get(str(d)) is False:
                    continue
                if a.min_c5max > -99:
                    _c5pct = _c5max * 100.0 if np.isfinite(_c5max) else np.nan
                    if not (np.isfinite(_c5pct) and _c5pct >= a.min_c5max):
                        continue
                if a.min_resonance > 0 and _n_strong < a.min_resonance:
                    continue
                if a.concept_mode and mkt_bull[i] and _bull_n == 0:
                    continue
                # ★ 2026-12-06 审计新增：概念门槛加严（N=1 等价现行，N≥2 才是加严）
                if a.min_bull_concepts > 0 and _bull_n < a.min_bull_concepts:
                    continue
                if np.isfinite(up20[i, j]) and np.isfinite(dn20[i, j]) and up20[i, j] < dn20[i, j]:
                    continue
                gain_since_low = C[i, j]/C[lo, j] - 1 if np.isfinite(C[lo, j]) and C[lo, j] > 0 else -9
                # 个股相对所属行业 ETF 的 5 日超额（「从强 ETF 里选最强个股」）
                _sr5 = sec_strength.get(s, np.full(n_d, np.nan))[i]
                _st5 = C[i, j]/C[i-5, j] - 1 if i >= 5 and np.isfinite(C[i-5, j]) and C[i-5, j] > 0 else np.nan
                rel5 = (_st5 - _sr5) if (np.isfinite(_st5) and np.isfinite(_sr5)) else np.nan
                if gain_since_low < 0:
                    continue
                # ★ 技术赔率（PIT）：上方空间 / 下方空间
                _rr = _rr_tech(i, j)
                if a.min_rr > 0 and a.rr_veto == "candidate":
                    if (not np.isfinite(_rr)) or _rr < a.min_rr:
                        continue
                _tr = TR[i, j]
                if a.turn_min >= 0 and (not np.isfinite(_tr) or _tr < a.turn_min):
                    continue
                if np.isfinite(_tr) and _tr > a.turn_max:
                    continue
                if a.turn_ratio_min > 0 or a.turn_ratio_max < 1e8:
                    _tr20 = TR20[i, j]
                    if not np.isfinite(_tr) or not np.isfinite(_tr20) or _tr20 <= 0:
                        continue
                    if a.turn_ratio_min > 0 and _tr / _tr20 < a.turn_ratio_min:
                        continue
                    if _tr / _tr20 > a.turn_ratio_max:
                        continue
                if a.pullback_days > 0:
                    _pd = a.pullback_days
                    _dn_v, _up_v = [], []
                    for _k in range(i - 20, i):
                        if _k < 1:
                            continue
                        _vv = A[_k, j]
                        if not np.isfinite(_vv):
                            continue
                        if C[_k, j] > C[_k-1, j]:
                            if _k >= i - _pd:
                                _up_v.append(_vv)
                        else:
                            if _k >= i - _pd:
                                _dn_v.append(_vv)
                    # 上涨日均量用更长窗口（20日）提高稳定性
                    _up_v = []
                    for _k in range(i - 20, i):
                        if _k < 1:
                            continue
                        _vv = A[_k, j]
                        if np.isfinite(_vv) and C[_k, j] > C[_k-1, j]:
                            _up_v.append(_vv)
                    if _dn_v and _up_v:
                        if float(np.mean(_dn_v)) > a.pullback_vol_ratio * float(np.mean(_up_v)):
                            continue
                    elif _dn_v and not _up_v:
                        continue
                _r5 = sec_strength5.get(s, np.full(n_d, np.nan))[i]
                if a.min_sec_ret5 > -90 and (not np.isfinite(_r5) or _r5*100 < a.min_sec_ret5):
                    continue
                if a.min_share_chg > -90:
                    _sf = sec_share_chg5.get(s, np.full(n_d, np.nan))[i]
                    if not np.isfinite(_sf) or _sf * 100 < a.min_share_chg:
                        continue
                if a.require_leader_limit and cs:
                    _lim = False
                    for _x in cs:
                        _jx = ci.get(_x)
                        if _jx is None or _x == c:
                            continue
                        _px = P[i, _jx] if _jx is not None else np.nan
                        if np.isfinite(_px) and _px >= 9.5:
                            _lim = True
                            break
                    if not _lim:
                        continue
                _tv = None
                if a.tail30_max >= 0:
                    _tv = _TAIL.get(f"{d}_{c}")
                    if (_tv is None or not np.isfinite(_tv)) and a.tail30_local:
                        _tv = tail30(d, c)
                    if _tv is None or not np.isfinite(_tv):
                        tail_missing += 1
                        continue
                    if _tv > a.tail30_max:
                        continue
                if a.rank == "random":
                    # 以 (seed, i, j) 为种子取一个均匀随机数 ⇒ 与遍历顺序无关、可复现。
                    # 注意：确定性排序键（insec 等）与随机键不可混用，这里直接短路。
                    _key = (float(np.random.default_rng((a.seed, i, j)).random()),)
                elif a.rank == "insec":
                    # ★ 2026-12-05（D2）：排序键改走 `engine.v7_rank.rank_key()`（唯一实现）。
                    #   旧写法是 `_key = (_sv2, -_pr, gain)` 后 `max()`
                    #   ⇒ 取「-pct 最大」= 板块内当日涨幅**最弱**的那只，
                    #   而实盘 `pick_v7` 用 `-pct` 升序 = 取**最强**。两处注释都写「取最强」，
                    #   回测这边实现反了 ⇒ 文档那条 +2.2pp/−3.91pp 证据描述的是「选最弱」。
                    _pr = float(P[i, j]) if np.isfinite(P[i, j]) else None
                    _sv2 = sec_strength.get(s, np.full(n_d, np.nan))[i]
                    _key = rank_key("insec", sector_strength=_sv2, in_sec_pct=_pr,
                                    gain_since_low=gain_since_low)
                elif a.role != "none":
                    _mvj = (MV.get(d) or {}).get(c)
                    _sv = sec_strength.get(s, np.full(n_d, np.nan))[i]
                    _sv = float(_sv) if np.isfinite(_sv) else -9.0
                    if a.role == "leader":
                        _rk = -float(A[i, j] or 0)
                    elif a.role == "elastic":
                        _rk = float(_mvj) if _mvj else 1e9
                    else:
                        _mvlist = sorted(float(x) for x in ((MV.get(d) or {}).get(y) for y in cs) if x)
                        _med = _mvlist[len(_mvlist)//2] if _mvlist else 0.0
                        _rk = abs(float(_mvj) - _med) if _mvj else 1e9
                    _key = (_sv, _rk, gain_since_low)
                elif a.rank == "conc":
                    _key = rank_key("conc", bull_concepts=_bull_n, gain_since_low=gain_since_low)
                elif a.rank == "resonance":
                    _key = (_n_strong, _bull_n, gain_since_low)
                elif a.rank == "volume":
                    _v = sec_vol_ratio.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_v) if np.isfinite(_v) else -9.0, gain_since_low)
                elif a.rank == "share":
                    _f = sec_share_chg5.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_f) if np.isfinite(_f) else -9.0, gain_since_low)
                elif a.rank == "etfscore":
                    _es = etf_score.get(s, np.full(n_d, np.nan))[i]
                    _key = (float(_es) if np.isfinite(_es) else -9.0, gain_since_low)
                elif a.rank == "rel":
                    _key = (float(rel5) if np.isfinite(rel5) else -9.0, gain_since_low)
                elif a.rank == "turn":
                    _t20 = TR20[i, j]
                    _trr = (_tr / _t20) if (np.isfinite(_tr) and np.isfinite(_t20) and _t20 > 0) else -9.0
                    _key = (float(_trr), gain_since_low)
                elif a.rank == "sector":
                    _sv = sec_strength.get(s, np.full(n_d, np.nan))[i]
                    _key = rank_key("sector", sector_strength=_sv, gain_since_low=gain_since_low)
                else:
                    _key = rank_key("gain", gain_since_low=gain_since_low)
                if entry_filter is not None and not entry_filter(
                        i, c, s, C[:, j], sec_close[s], above28=bool(C[i, j] > ma28[i, j]),
                        market_bull=bool(mkt_bull[i]), sector_bull=bool(sec_bull[s][i]),
                        bull_count=_bull_n, turnover=_tr, prior_turnover=TR20[i, j]):
                    continue
                if use_quartile:
                    # 在选择最高排序候选之前过滤，允许同日次选，保留原持仓和退出路径。
                    quartile_checked += 1
                    if not upper_quartile_close(H[i, j], L[i, j], C[i, j]):
                        quartile_rejected += 1
                        continue
                if a.dump_cands:
                    _CAND_DUMP.append((d, c))
                if candidate_study is not None:
                    candidate_study.record(
                        d, days[i+1], c, s, _key, pct=P[i, j], amount=A[i, j], mean_amount=vma5[i, j],
                        tail=_tv, sector_ret5=_r5*100, sentiment=_sent,
                        limit_up=_ladder["limit_up"] if _ladder is not None else None,
                        breakout=ma_b[i, j], bull_count=_bull_n, rr=_rr,
                    )
                if best is None or _key > best[0]:
                    best = (_key, c, s, btype, _bull_n, _rr)
        if best and candidate_study is None:
            if a.dump_cands:
                _CAND_DUMP.append((d, best[1]))
            if i + 1 >= n_d:
                continue  # The closing signal is observable. There is no next open in this replay.
            _keyv, c, s, btype, _bn, _rrbest = best
            if a.min_rr > 0 and a.rr_veto == "order":
                if (not np.isfinite(_rrbest)) or _rrbest < a.min_rr:
                    continue      # 当日空仓：最优候选不满足赔率要求
            if __import__("os").environ.get("DUMP_DAY") == d:
                print(f"[dump] {d} best={c} sector={s} key={_keyv}", file=sys.stderr)
            j = ci[c]
            pending_buy = {"code": c, "sector": s, "type": btype,
                           "brk": float(ma_b[i, j]) if np.isfinite(ma_b[i, j]) else None,
                           "conc_n": _bn, "rr": round(float(_rrbest), 3) if np.isfinite(_rrbest) else None}
    open_positions = []
    for p in pos:
        j = ci[p["code"]]
        valid = np.flatnonzero(np.isfinite(C[idx_day[p["date"]]:, j]))
        k = idx_day[p["date"]] + valid[-1] if len(valid) else None
        open_positions.append({"c": p["code"], "d": p["date"], "entry_px": p["entry"],
                               "mark_date": days[k] if k is not None else p["date"],
                               "mark_px": float(C[k, j]) if k is not None else p["entry"],
                               "sector": p["sector"], "t": p["type"],
                               "exit_signal_date": p.get("exit_signal_date"),
                               "exit_rules": p.get("exit_rules", [])})
    if candidate_study is not None:
        candidate_study.finish(trades, open_positions, price_bounds.missing, industry_etf_meta)
        return 0
    rets = np.array([t["ret"] for t in trades])
    # 回撤
    curve = [1.0]
    for t in trades:
        curve.append(curve[-1] * (1 + t["ret"] * t["weight"]))
    curve = np.array(curve); peak = np.maximum.accumulate(curve)
    mdd = float(((peak-curve)/peak).max())
    # ★★ 2026-12-07 审查（C1）：原实现写死 `icl[30]`，任何**短窗口**回测（--start 靠近末端，
    #   或只跑最近一个月做验证）都会 IndexError 直接崩。buy&hold 只是展示用的对照，
    #   不应因此让整次回测失败：窗口不足 31 天时改用首日。
    _bh_i = (30 if len(icl) > 30 else 0) if a.warmup_mode == "legacy" else evaluation_i
    _bh0 = icl[_bh_i] if len(icl) and np.isfinite(icl[_bh_i]) and icl[_bh_i] > 0 else np.nan
    bh = float(icl[-1] / _bh0 - 1) if (len(icl) and np.isfinite(icl[-1]) and np.isfinite(_bh0)) else float("nan")
    # ★ 2026-12-05：结果自描述。此前 33 个 v7_*.json 里**没有成本、没有成交口径、没有 git sha**，
    #   一晚换四次口径后只能靠文件名猜「哪个文件是什么」。这里把决定结论的全部前提写进产物。
    try:
        # ★ 审计（A7）：实际用的缓存是 `cache_path`，不是 `a.cache`（裸跑时为空串）⇒
        #   产物里记空路径等于「不可复现」，正是这段 meta 要解决的问题。
        _cm = _dt.datetime.fromtimestamp(Path(cache_path).stat().st_mtime).isoformat(timespec="seconds")
    except Exception:  # noqa: BLE001
        _cm = ""
    _meta = {
        "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "git_sha": _git_sha(),
        "kernel": "research/rebuild/topdown_v9.py",
        "observation_cutoff": cutoff,
        "rotation": "wait_for_cash" if a.avoid_open_rotation else "conditional_same_open",
        "cache": str(cache_path), "cache_mtime": _cm,
        "start": a.start, "end": a.end,
        **({"prehistory": prehistory} if prehistory else {}),
        "warmup": {"mode": a.warmup_mode, "feature_start": days[0],
                   "evaluation_start": days[evaluation_i],
                   "prior_sessions": evaluation_i,
                   "first_eligible_signal": days[first_signal_i] if first_signal_i < n_d else None,
                   "cash_only_warmup_sessions": min(first_signal_i, n_d) - evaluation_i},
        "cost": COST, "exit_at_next_open": int(a.exit_at_next_open),
        "price_bounds": {"source": "当日原始官方上下限，Tushare stk_limit 或日线内嵌字段",
                         "matched_quotes": price_bounds.official, "missing": sorted(price_bounds.missing),
                         "suspended": sorted(price_bounds.halted)},
        # ★ 2026-12-05（D1）：竞价规则是否真的生效，必须在产物里能看出来
        #   （否则「缓存缺失 ⇒ 规则空转」会再次变成静默降级）。
        "auction": {"max_gain_pct": a.auction_max_gain,
                    "cache_loaded": bool(_AUCTION),
                    "blocked": len(_auc_blocked),
                    "missing_passthrough": _auc_missing,
                    "note": ("规则已生效" if _AUCTION and a.auction_max_gain is not None
                             and a.auction_max_gain >= 0
                             else "规则关闭（--auction-max-gain -1）或缓存缺失 ⇒ 未生效")},
        "industry_etf_cache": str(industry_etf_path),
        "industry_etf": industry_etf_meta,
        "params": {k: v for k, v in vars(a).items() if k not in ("cache", "out", "industry_etf_cache")},
        **({"sector_coverage": sector_panel.coverage} if sector_panel is not None else {}),
        **({"concept_coverage": {"source": "dated observations", "catalog_count": len(ths_day),
            "earliest_evidence": next((d for d in member_dates if d <= a.end), None),
            "known_at_end": len(strict_members.get(v7_members.as_of(a.end, member_dates), {})),
            "eligible_ge50_at_end": sum(len(cs) >= V7.CONCEPT_POOL_MIN_MEMBERS for cs in
                                      strict_members.get(v7_members.as_of(a.end, member_dates), {}).values())}}
           if strict_members is not None else {}),
        # ★ 2026-12-06（P0-3）：指数数据来源必须可审计（本地 pkl 的 mtime + 是否有缺口回补）。
        "index_source": _idx_info,
        # ★ 2026-12-06 审计（D3）：缺口日与「卖出退回收盘」都必须可审计，
        #   否则又回到「数字怎么来的没人知道」的老路。
        "tail30_missing_candidates": tail_missing,
        **({"close_filter": {"checked": quartile_checked, "rejected": quartile_rejected}}
           if use_quartile else {}),
        "index_missing": {"n": len(_idx_gap), "first": (_idx_gap[:10] if _idx_gap else []),
                          "note": "缺口日不判大盘跌破（与 exit_v7 的 market_ok=None 同口径）"},
        "exit_close_fallback": {"n": 0, "note": "未成交的卖单保留持仓，不回退到信号收盘价"},
        "execution": {"sell_blocked_attempts": int(blocked_exit_attempts),
                      "conditional_buy_blocked": blocked_conditional_buys,
                      "open_at_end": len(open_positions)},
        # ★ 2026-12-06（S1/S4/S5）：实验口径必须自描述，否则「哪个文件是什么」又要靠猜。
        "experiment": {
            "pct_b_mode": a.pct_b_mode,
            "pct_b_pctile": (a.pct_b_pctile if a.pct_b_mode == "pctile" else None),
            "pct_thr": ({"n": int(np.isfinite(_pct_thr).sum()),
                         "median": round(float(np.nanmedian(_pct_thr)), 3),
                         "p10": round(float(np.nanpercentile(_pct_thr, 10)), 3),
                         "p90": round(float(np.nanpercentile(_pct_thr, 90)), 3)}
                        if a.pct_b_mode == "pctile" and np.isfinite(_pct_thr).any() else None),
            "disable_sell_rules": sorted(_DIS),
            "hold_if_profit_above": a.hold_if_profit_above,
        },
    }
    # ★ 2026-12-06（P0-2）：**成本口径**。旧引擎只输出毛收益（`COST=0`，用户 2026-12-03 定），
    #   但对外标题一直引用毛收益 ⇒ 高估。这里用 `config/fees.py::round_trip_pct(100万)`
    #   实算「全成本往返」= 双边佣金 + 沪市过户费 + 印花税 + **双边滑点 0.15%/边**，
    #   与 gross 并列输出；**对外只允许引用 net**。
    #   ⚠ 口径限制：按「逐笔顺序复利」折算，`max_pos=1` 时精确；多仓时是近似（同日多笔
    #     共用一份资金，真实成本占比会随换手上升）。
    try:
        from config.fees import round_trip_pct
        _cost_all_in = round_trip_pct(1_000_000, "600000.SH") / 100.0
    except Exception:  # noqa: BLE001
        _cost_all_in = 0.00369                     # 兜底：2026-09 费率实算值
    _eq_net = 1.0
    # 2026-12-06 净额复利精确化：严格 (1+r)*(1-c)（原 1+r-c 差 ≈ r*c，112 笔复利后可测）
    for _t in trades:
        _eq_net *= 1 + _t["weight"] * ((1 + float(_t["ret"])) * (1 - _cost_all_in) - 1)
    try:
        _yrs = max((_dt.datetime.strptime(days[-1], "%Y%m%d")
                    - _dt.datetime.strptime(days[evaluation_i], "%Y%m%d")).days / 365.25, 1e-9)
    except Exception:  # noqa: BLE001
        _yrs = float("nan")
    _gross_eq = eq
    if exit_study is not None:
        _meta["research_exit_profile"] = dict(slug=exit_study.slug, **exit_study.profile)
    res = {"meta": _meta,
           "universe": {"exclude_prefix": list(_excl),
                        "st_pit": ST_PIT,
                        "min_list_days": int(a.min_list_days),
                        "market_amt_min_yi": float(a.market_amt_min_yi),
                        "market_ma": int(a.market_ma),
                        "master_through": master["through"],
                        "note": "L/D/P 证券主表及有效名称；信号日筛选，成交日开盘前复核"},
           "n": len(trades), "win": round(float((rets > 0).mean())*100, 1) if len(rets) else None,
           "mean": round(float(rets.mean())*100, 3) if len(rets) else None,
           "cum": round((eq-1)*100, 2), "mdd": round(mdd*100, 2),
           # ★ 2026-12-06（P0-2）：毛/净并列。`cum` 保留毛收益（历史可比），
           #   `net_cum`/`net_cagr` 是**对外唯一可用**的口径（含双边滑点）。
           "cost_all_in_pct": round(_cost_all_in*100, 4),
           "cost_all_in_pct_exact": _cost_all_in*100,
           "net_cum": round((_eq_net-1)*100, 2),
           "net_cagr": (round((_eq_net ** (1/_yrs) - 1)*100, 2)
                        if (_yrs and _eq_net > 0) else None),
           "gross_cagr": (round((_gross_eq ** (1/_yrs) - 1)*100, 2)
                          if (_yrs and _gross_eq > 0) else None),
           "buy_hold": (round(bh*100, 2) if np.isfinite(bh) else None),
           "mv_filter": {"max_mv_yi": a.max_mv, "min_mv_yi": a.mv_min,
                          "days_without_panel": len(mv_missing),
                          "note": "市值截面缺失时不开仓" if mv_missing else "市值校验无缺失"},
           # ★ 2026-12-04：`ret_pct` = 年内复利（与 cum 同口径，可串联回总收益）；
           #   `sum_pct` = 逐笔算术累加（旧 `pnl_pct`，仅作对照，**不可串联**）。
           "by_year": {y: {"n": v["n"],
                           "ret_pct": round((v["mult"]-1)*100, 3),
                           "sum_pct": round(v["pnl"]*100, 3)}
                       for y, v in sorted(yearly.items())},
           "auction_blocked": _auc_blocked,
           "exits": {k: sum(1 for t in trades if t["why"] == k) for k in set(t["why"] for t in trades)},
           "open_positions": open_positions,
           "trades": [{"d": t["entry"], "x": t["exit"], "c": t["code"], "ret": round(t["ret"]*100,3),
                       "t": t.get("type"), "why": t.get("why"), "sector": t.get("sector"),
                       "exit_px": t["exit_px"], "exit_signal_date": t["exit_signal_date"], "exit_time": t["exit_time"],
                       "exit_rules": t["exit_rules"], "rr": t.get("rr"),
                       "entry_px": float(t["entry_px"]), "weight": t["weight"]} for t in trades],
           "by_rr": _rr_buckets(trades),
           "rr_gate": {"min_rr": a.min_rr, "veto": a.rr_veto if a.min_rr > 0 else "off"},
           "last_date": days[-1],
           "by_conc": {str(k): {"n": len([t for t in trades if int(t.get("conc_n") or 0) == k]),
                                "win": round(float(np.mean([t["ret"] > 0 for t in trades
                                                            if int(t.get("conc_n") or 0) == k]))*100, 1) if [t for t in trades if int(t.get("conc_n") or 0) == k] else None,
                                "mean": round(float(np.mean([t["ret"] for t in trades
                                                             if int(t.get("conc_n") or 0) == k]))*100, 3) if [t for t in trades if int(t.get("conc_n") or 0) == k] else None}
                        for k in range(0, 7)},
           "conc_dist": {str(k): [t["ret"] for t in trades if int(t.get("conc_n") or 0) == k] and len([t for t in trades if int(t.get("conc_n") or 0) == k]) or 0
                         for k in range(0, 7)},
           "by_type": {tp: {"n": sum(1 for t in trades if t.get("type") == tp),
                            "win": round(float(np.mean([t["ret"] > 0 for t in trades if t.get("type") == tp]))*100, 1) if any(t.get("type") == tp for t in trades) else None,
                            "mean": round(float(np.mean([t["ret"] for t in trades if t.get("type") == tp]))*100, 3) if any(t.get("type") == tp for t in trades) else None}
                       for tp in ("A", "B", "C")}}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print(f"\n[backtest] → {out_path}", file=sys.stderr)
    if a.dump_cands:
        Path(a.dump_cands).write_text(json.dumps(_CAND_DUMP, ensure_ascii=False), encoding="utf-8")
        print(f"[dump] 候选对 {len(_CAND_DUMP)} 个 → {a.dump_cands}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
