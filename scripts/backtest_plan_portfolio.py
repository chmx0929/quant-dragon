#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧版挂单池组合回测。下文的线上口径指历史模型，P01 回放见 research.rebuild.p01_timing。

与既有三个回测的关系
--------------------
| 脚本 | 进场 | 离场 | 资金约束 |
|---|---|---|---|
| backtest_ab_tx | T+1 开盘市价 | 固定持有 N 日 | ❌ |
| backtest_portfolio | T+1 开盘市价 | 固定持有 N 日 + 可选止损 | ✅ |
| backtest_orderflow | **买区挂限价单** | **止盈/止损触发** | ❌（逐笔） |
| **本脚本** | **买区挂限价单** | **止盈/止损触发** | ✅ |

前三个各缺一块。缺资金约束时，逐笔算术均值会被误当成可实现收益；
缺真实下单规则时，"能不能买到""到点卖不卖得掉"根本没有被建模。
本脚本把两边补齐，因此它给出的资金曲线**才是照着下单能得到的资金曲线**。

规则（逐条可执行）
------------------
- **标的**：题材启动日（该题材当日涨停 ≥ min_limit 家）中通过 `low_absorb` 七条硬门槛的
  未涨停个股；题材内用 `quant.screen.sampling.stable_sample` 取票（与线上一致）。
- **进场**：信号日次日起，在**买区上沿**挂限价买单，有效期 `order_ttl` 日；
  当日最低价 ≤ 挂单价即成交，成交价 = min(开盘价, 挂单价)；一字涨停与流动性不足不顺延成交。
- **离场**：成交次日起逐日判定（T+1 制度）——
  开盘穿越止盈/止损按开盘价，盘中触及按触发价，同日双触**保守假设先止损**；
  `max_hold` 日内都未触发则按收盘清仓。
- **仓位**：等权，单笔 = 净值 / max_pos，整手取整；受 max_pos 与 per_theme 双约束。
- **成本**：买 0.175% / 卖 0.225%（含佣金、印花、滑点）。
- **环境开关**：可选只在指定市场环境下开新仓。

★ 价位公式调用 `quant.screen.levels.compute_levels`，与线上是**同一份代码**。
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import pickle
import numpy as np
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_orderflow as OF  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC  # noqa: E402
import quant.screen.selector as SEL  # noqa: E402
from quant.screen.levels import (EXIT_MODE, MAX_HOLD_DAYS,  # noqa: E402
                                 STOP_ATR_MULT, compute_levels)

# ★★ 2026-10-20：**线上止损倍数必须同源**，不得在这里硬编码。
#   2026-10-18 把 `levels.STOP_ATR_MULT` 由 6.0 改为 12.0（灾障刹车口径，MAX_RISK_PCT 30→75），
#   但本脚本的 GEOMS 仍写 6.0 ⇒ 回测标定的是**线上已不存在的口径**。
#   实测（20 个随机实现，单笔均值 / OOS 40 个实现）：
#     6×ATR  IS 8.168% / OOS −1.904%
#     8×ATR  IS 9.510% / OOS −0.164%（OOS t=2.49）
#     12×ATR IS 9.914% / OOS **+4.654%**（OOS t=9.34，且回撤 28.23%→23.36%）
#   ⇒ 线上 12×ATR 是对的；错的是回测。这里改为引用常量，杜绝再次漂移。
LIVE_STOP = STOP_ATR_MULT  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
RESULT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR = RESULT_DIR / "cache"

import config.fees as F  # noqa: E402

# 仓位估算的近似费率；真实费率见 config/fees.py（含最低 5 元/笔，必须按笔计算）
BUY_FEE = 0.00175
SELL_FEE = 0.00225
INIT_CASH = 1_000_000.0
ORDER_TTL = 3

# ★ 兜底最长持有必须与线上同源（quant/screen/levels.MAX_HOLD_DAYS = 120）。
#   2026-09-30 之前这里硬编码 60，与线上 120 不一致 —— 后果不是"稍微差一点"，
#   而是同一套信号在 60 日口径下全部为负、在 120 日口径下为正（见 README 2.8）。
#   回测与线上若各写一个数，任何结论都无法映射到实际下单。
MAX_HOLD = MAX_HOLD_DAYS
WINDOW = 160
PLAN_CACHE = CACHE_DIR / "plan_orders_s2.pkl"

# ★ plan 结构版本（纪律 10「落盘派生物必须带口径指纹」）。
#   **只要改动 plan 里放什么字段，就必须 +1** —— 否则旧缓存会静默命中，
#   新逻辑读到缺字段的 plan 后**变成空操作而不报错**。
#   本项目的历史事故：`plan_orders.pkl` 是「结构止损年代」写的，改代码后仍命中，
#   结论从「全亏」翻到「全正」。
#   v2（2026-10-01）：plan 增加 `buy_low` —— P2-H 的「价格穿透买区不成交」口径需要它。
PLAN_SCHEMA = 3


def _bh_mdd(vals: list[float]) -> float:
    """买入并持有的最大回撤（%，正数）。

    ★ 2026-10-01（P1-3）：报告里「策略回撤是指数的近两倍」这句话原先靠
      **硬编码 14.73%** 支撑，口径一变就成了假数字。抽成函数后由 `run_sweep`
      与策略回撤一起落盘，报告现算现取。
    """
    if not vals:
        return 0.0
    peak = vals[0]
    mdd = 0.0
    for v in vals:
        if v > peak:
            peak = v
        elif peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100)
    return mdd


# ============================================================ 阶段一：候选 + 挂单价位
def _zone_sig(zone: dict | None) -> str:
    """买区几何的缓存指纹（2026-10-01）。

    `None` ⇒ 空串（表示「用 levels 默认常量」，此时与参数化前的 plan 逐位一致）；
    否则用 8 位 md5。**不能只标 "custom"** —— 不同买区是不同的计划，
    共用一个文件会互相覆盖、或出现「用 A 的买区跑 B 的结论」（审计陷阱 122 / 纪律 10）。
    """
    if not zone:
        return ""
    import hashlib
    import json as _json
    raw = _json.dumps({k: zone[k] for k in sorted(zone)}, sort_keys=True)
    return "z" + hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]


def _plan_cache_path(tp_mult: float | None, stop_mult: float | None,
                     per_theme: int, theme_sig: str | None = None,
                     zone_sig: str = "", sel_sig: str = "",
                     ndays: int | None = None,
                     tp_pct: float | None = None,
                     fund_sig: str = "",
                     margin_sig: str = "") -> Path:
    """挂单计划的缓存路径。带几何、**挂单池大小**、以及**题材来源指纹**。

    ★ 文件名必须同时包含：
      - 几何决定 plan 里的 stop / tp **数值**；
      - 挂单池大小决定 plan 里**有哪些票**；
      - **题材来源**（纯量价 / 含政策消息）决定**有哪些题材** ——
        它同样改变 plan 内容，是最容易被漏掉的一项。
      任一项不同就是两份不同的计划，共用一个文件会导致互相覆盖 + 每次重算，
      更糟的是「用 A 的口径算出来的计划去跑 B 的配置」而不报错（审计陷阱 122）。

    ★ 2026-10-01 实测事故：给寻优脚本加 `--news-dir` 并入消息题材后，
      因缓存名不含题材来源，**命中了纯量价的旧 plan**，结果与不加消息**逐位一致**
      （+114.87%），差点把「消息不生效」当成「消息无效」的结论。同源教训：纪律 10。
    """
    # ★ 2026-11-04：需同时满足「无 selector / 无 margin_sig / 无 fund_sig」才回落到公共缓存。
    #   原条件漏了这三项 ⇒ 改了 selector 或候选池开关仍命中 plan_orders_s2.pkl，
    #   输出逐位相同、被误读成"该开关无效"（本次实测踩到两次）。
    if (tp_mult is None and stop_mult is None and not theme_sig
            and not zone_sig and not margin_sig and not fund_sig
            and (not sel_sig or sel_sig == SEL.SELECTOR_RANDOM)):
        return PLAN_CACHE
    ts = f"_{theme_sig}" if theme_sig else ""
    zs = f"_{zone_sig}" if zone_sig else ""
    # ★ selector 决定「plan 里有哪几只」，与几何/池大小同等重要 ⇒ 必须进文件名与指纹
    # ★ selector 名里可能有冒号（如 "salt:x"）—— Windows 文件名不允许，
    #   会被当成 NTFS 备用数据流（写入后表现为「文件存在但内容为空」）。必须替换。
    ss = ("" if (not sel_sig or sel_sig == SEL.SELECTOR_RANDOM)
          else "_sel" + str(sel_sig).replace(":", "-"))
    # ★ 2026-10-20：文件名必须含**窗口天数**。此前只有指纹校验 —— 不同窗口
    #   （IS 400 日 / OOS 268 日）会写同一个文件、互相覆盖，虽然指纹能拦住
    #   「用错口径的计划」，但代价是每次都重建、且并行时互相打断。
    dn = f"_d{ndays}" if ndays else ""
    tpp = f"_tpp{tp_pct:g}" if tp_pct else ""
    # ★ 2026-10-26：**硬条件优先（方案 A）**同样决定「plan 里有哪几只」⇒ 必须进文件名。
    #   否则「基本面优先」与「纯量能」两种口径会命中同一份缓存，
    #   跑出来的差异为 0，会被误读成「基本面没用」（与题材来源那次是同一类陷阱）。
    fs = f"_{fund_sig}" if fund_sig else ""
    ms = f"_{margin_sig}" if margin_sig else ""
    return CACHE_DIR / (f"plan_g_{tp_mult}_{stop_mult}_pt{per_theme}"
                        f"{dn}{tpp}{ts}{zs}{ss}{fs}{ms}_s{PLAN_SCHEMA}.pkl")


POOL_SCHEMA = 4

# ★ 流动性闸门用的日度量能比（20日均额 / 250日均额），由 scripts/build_amt_ratio.py 生成。
#   缺失时闸门自动失效（`_AMT_RATIO=None`），不影响任何无闸门的口径。
_AMT_RATIO: dict[str, float] | None = None
# ★ 题材行业集中度（HHI），由 scripts/build_theme_hhi.py 生成；缺失时闸门失效。
_THEME_HHI: dict | None = None

# ★★ 2026-10-26 方案 A：「硬条件通过数」PIT 快照 {date: {code: 0..3}}，
#   由 `scripts/build_fund_snap.py` 生成。缺失 ⇒ `fund_priority=True` 时**直接报警**，
#   不能静默退化成纯量能（那会把「没数据」当成「基本面无效」）。
_NPASS_CACHE: dict = {}

# ★★ 2026-10-28：**融资余额 20 日变化**（去杠杆因子）。
#   实测（680 日、640 个信号日、全市场 4485 只）四档完美单调：
#     A 强去杠杆 ≤−15%：5/10/20 日 +1.11/+1.30/+1.01%
#     D 加杠杆 >+5%  ：−0.03/+0.13/−0.15%
#     D−A 稳定 −1.14~−1.17pp，t=−3.06~−5.62（三窗口全显著）
#   ⇒ 假设「加杠杆的票抛压未出清」成立，本开关用于**排除加杠杆档**。
_MARGIN: dict = {}
_MARGIN_LB = 20
# ★ 2026-11-04：剔除「近 3 日有涨停」的候选（默认关；--no-recent-limit3 开启）。
#   证据见 build_plans 内的注释：真实域 20 日 OOS −0.37pp，剔除后 +0.152pp。
_NO_RECENT_LIMIT3 = False
# ★ 2026-11-04：**波动分档**（在现有策略上优化，不新增策略）。
#   依据：推荐名单内 vol20 是唯一双向一致的排序特征（IC vs MFE5：IS +0.176 / OOS +0.149）；
#   高波动档「5 日内触及 +8%」概率 OOS 30.9% vs 低波动 21.2%（相对 +46%）。
#   但同一批票的 5 日末收益在 OOS 反向（低波动 +0.45% vs 高波动 −0.46%）
#   ⇒ 高波动必须配「触及即卖 + 短持有」，不能配 120 天长持。
#   故：vol20 ≥ _VOL_TH（年化）的票，用 _VOL_HOLD 天与 _VOL_TP_PCT 固定止盈；
#       其余维持原几何。默认全关（0/0），开启才生效。
# ★ 2026-11-05：LLM 因子挖掘结论的**反向利用** —— `lhb_recent`（近期上龙虎榜）
#   在 20 日尺度 OOS 价差 -0.93%（越高越差）⇒ 反向用法 = 剔除近期上榜过的候选。
#   取值 = 回看天数（0=关闭）；由 --lhb-exclude N 设置。
_LHB_EXCLUDE = 0
_FLOW: dict = {}


def _load_flow() -> dict:
    """加载资金流/龙虎榜/大宗缓存（scripts/fetch_alt_flow.py 产出）。缺失则空字典。"""
    global _FLOW
    if _FLOW:
        return _FLOW
    fs = sorted((ROOT / "data" / "alt").glob("flow_*.pkl"))
    if fs:
        try:
            _FLOW = pickle.loads(fs[-1].read_bytes())
        except Exception as _e:  # noqa: BLE001
            print(f"[plan] ⚠ 资金流缓存读取失败（{type(_e).__name__}），龙虎榜过滤不生效",
                  file=sys.stderr)
            _FLOW = {}
    return _FLOW
_VOL_HOLD = 0          # 高波动档最长持有（交易日）；0=关闭
_VOL_TP_PCT = 0.0      # 高波动档固定止盈（如 0.08）；0=沿用 ATR 几何
_VOL_TH = 0.45         # 判定阈值（年化波动，取研究里 OOS 三分位边界 0.45）


def _load_margin() -> dict:
    """加载 {date: {code: rzye}}；缺失时抛错（不静默退化）。"""
    global _MARGIN
    if _MARGIN:
        return _MARGIN
    p = ROOT / "data" / "margin" / "margin.pkl"
    if not p.exists():
        raise FileNotFoundError(
            f"缺 {p.name}：`--margin-filter` 需要两融数据。先跑 `scripts/fetch_margin.py`。")
    _MARGIN = pickle.loads(p.read_bytes())
    return _MARGIN


def _is_u_shape(h: dict, p: int, k_up: float = 1.5, k_dn: float = 0.7) -> bool:
    """用户提出的量价结构：D2 放量 → D3 缩量 → D4 再放量，全程未涨停。

    实测（643 信号日 / 39,272 票-日，`artifacts/stat_volume_shape.py`；脚本已于
    2026-11-02 清理移除、数字保留）：
      命中 851 次（2.2%），10 日 +1.00% vs 基准 +0.24%（+0.76pp），20 日 +0.54%（t=+0.73 不显著）。
    ⇒ 只作**同题材内的优先排序**（不硬过滤，否则交易数会暴跌）。
    """
    if p < 3:
        return False
    a1, a2, a3, a4 = (h["amt"][p - 3], h["amt"][p - 2],
                      h["amt"][p - 1], h["amt"][p])
    if min(a1, a2, a3, a4) <= 0:
        return False
    if any(h["pc"][j] >= 9.5 for j in range(p - 3, p + 1)):
        return False
    return (a2 / a1 >= k_up) and (a3 / a2 <= k_dn) and (a4 / a3 >= k_up)


def _is_n_shape(h: dict, p: int) -> bool:
    """N 涨停回马枪：首板涨停 → 缩量回调 3~8 日（量<涨停日50%）→ 当日放量阳线。

    全市场实测（342 万票-日、216 次）：20 日 **+18.17%** vs 基准 +1.82%，
    胜率 57.4%、中位 +2.77%、最差单笔 −44.90%。
    ⇒ 效应峰值在 **20 日**（60 日衰减到 +10.25%），故可用于**缩短该类票的持有期**。
    """
    if p < 11:
        return False
    amt, pc = h["amt"], h["pc"]
    for d in range(3, 9):
        q = p - d
        if q < 0:
            break
        if pc[q] < 9.5:
            continue
        lim = amt[q]
        if lim <= 0:
            continue
        if any(pc[j] >= 9.5 for j in range(q + 1, p)):
            continue
        if any(amt[j] > lim * 0.5 for j in range(q + 1, p)):
            continue
        if amt[p] > amt[p - 1] * 1.5 and pc[p] > 0:
            return True
        return False
    return False


def _margin_mult(code: str, date: str, days: list, di: int,
                 boost_a: float, boost_d: float) -> float:
    """按融资余额 20 日变化返回**仓位系数**（不是选票过滤）。

    A 强去杠杆 ≤−15% ⇒ ×boost_a；D 加杠杆 >+5% ⇒ ×boost_d；其余 1.0；
    非两融标的/数据缺失 ⇒ 1.0（中性，不误伤）。
    依据：分组四档单调（D−A ≈ −1.16pp，t 显著），但「排除式」用法实测更差
    （−4.34pp 收益、+2.87pp 回撤）⇒ 改用**仓位调节**而非选票过滤。
    """
    # ★ 必须先确保数据已加载 —— 否则 `_MARGIN` 为空、系数恒为 1.0，
    #   结果与基线**逐位相同**却误以为"测过了"（2026-10-28 实测踩坑一次）。
    _load_margin()
    if not _MARGIN or di < _MARGIN_LB or di >= len(days):
        return 1.0
    cur = _MARGIN.get(days[di]) or {}
    prev = _MARGIN.get(days[di - _MARGIN_LB]) or {}
    a, b = cur.get(code), prev.get(code)
    if not a or not b or b <= 0:
        return 1.0
    chg = a / b - 1.0
    if chg <= -0.15:
        return boost_a
    if chg > 0.05:
        return boost_d
    return 1.0


def _load_npass() -> dict:
    """加载硬条件 PIT 快照；缺失时抛错（fail-closed，不静默降级）。"""
    global _NPASS_CACHE
    if _NPASS_CACHE:
        return _NPASS_CACHE
    p = ROOT / "data" / "fund" / "npass.pkl"
    if not p.exists():
        raise FileNotFoundError(
            f"缺 {p.name}：`fund_priority=True` 需要 PIT 硬条件快照。"
            f"先跑 `scripts/build_fund_snap.py`。"
            f"（**不允许静默退化为纯量能** —— 那会把「没数据」误判成「基本面无效」）")
    _NPASS_CACHE = pickle.loads(p.read_bytes())
    return _NPASS_CACHE


def _load_chips() -> dict:
    """加载精简版筹码数据（`alt_chips_*.pkl`，只有 cost15_dev/cost85_dev 两列）。

    缺失时返回 `{}`（调用方按"无此特征"处理，selector 会退回随机），**不报错** ——
    筹码是**可选增强**，不该让没有这份数据的环境跑不起来。
    """
    fs = sorted(CACHE_DIR.glob("alt_chips_*.pkl"))
    if not fs:
        return {}
    try:
        with fs[-1].open("rb") as fh:
            return pickle.load(fh).get("rows") or {}
    except Exception as e:  # noqa: BLE001
        print(f"[plan] 筹码数据读取失败（按缺失处理）{fs[-1].name}: "
              f"{type(e).__name__}", file=sys.stderr)
        return {}


def _pools_path(days: list[str], min_limit: int, th_members: dict,
                hist: dict, max_theme_lim: int | None = None,
                min_amt_ratio: float | None = None,
                min_theme_hhi: float | None = None,
                top_themes: int = 0,
                max_theme_streak: int | None = None) -> Path:
    """候选池缓存路径。

    ★ 候选池是**几何无关**的（la_check 只用到信号日及以前的量价），
      与 tp/stop/max_hold 无关 ⇒ 扫参时同一个池要被复用于 N 个几何 × N 个 seed。
      不做这层缓存，每次都要重跑 82 万次 la_check（实测单次 ≈40s），
      30 个实现的扫参就要多花 20 分钟。**这只是省算力，不改变任何结果。**
    指纹覆盖：窗口 / min_limit / 题材集合 / 成分股数 —— 任一变即重建。
    """
    import hashlib
    raw = json.dumps({
        "d0": days[0], "d1": days[-1], "n": len(days),
        "min_limit": min_limit, "themes": sorted(th_members),
        "ncodes": len(hist), "schema": POOL_SCHEMA,
        # ★★ 2026-10-20：**la_check 的 7 条阈值必须进指纹**。
        #   否则做「去掉某条门槛」的 ablation 时会命中旧池、测的还是同一份数据
        #   —— 这是「产物命名被开关覆盖」（陷阱 122）的同一类错误。
        "la": [TX.LA_MAX_ABS_PCT_LO, TX.LA_MAX_ABS_PCT_HI, TX.LA_MIN_CIRC_YI,
               TX.LA_MIN_AMT_YI, TX.LA_VOL_RATIO, TX.LA_TOR_LO, TX.LA_TOR_HI,
               TX.LA_DIST_MA20, TX.LA_MIN_HIST],
        "max_theme_lim": max_theme_lim,
        "min_amt_ratio": min_amt_ratio,
        "min_theme_hhi": min_theme_hhi,
        "top_themes": top_themes,
        "max_theme_streak": max_theme_streak,
        # ★ 2026-11-04：剔除「近3日有涨停」同样改变**候选池**本身 ⇒ 必须进池指纹，
        #   否则命中旧池会得到逐位相同的结果（本次两处缓存都踩到：pool + plan）。
        "no_recent_limit3": bool(_NO_RECENT_LIMIT3),
        "lhb_exclude": int(_LHB_EXCLUDE),
    }, ensure_ascii=False, sort_keys=True)
    sig = hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]
    return CACHE_DIR / f"pools_{len(days)}_{min_limit}_{sig}.pkl"


def build_pools(days: list[str], mkt: dict, lims: dict, th_members: dict,
                hist: dict, min_limit: int = 3,
                use_cache: bool = True,
                max_theme_lim: int | None = None,
                min_amt_ratio: float | None = None,
                amt_ratio: dict[str, float] | None = None,
                min_theme_hhi: float | None = None,
                theme_hhi: dict | None = None,
                top_themes: int = 0,
                max_theme_streak: int | None = None) -> dict[int, dict[str, list[dict]]]:
    """产出 {信号日下标: {题材: [{"code","vol20","bias20"}, ...]}}。

    这是 `build_plans` 里**与离场几何无关**的那一半：题材启动日判定 +
    `low_absorb` 7 条硬门槛 + selector 需要的两个特征。抽出来是为了让
    「N 个几何 × M 个随机实现」只算一次（selector 的选票仍在 build_plans 里做，
    因为它依赖 per_theme 与 mode）。
    """
    cp = _pools_path(days, min_limit, th_members, hist,
                     max_theme_lim=max_theme_lim, min_amt_ratio=min_amt_ratio,
                     min_theme_hhi=min_theme_hhi, top_themes=top_themes,
                     max_theme_streak=max_theme_streak)
    if use_cache and cp.exists():
        try:
            with cp.open("rb") as fh:
                d = pickle.load(fh)
            if isinstance(d, dict) and d.get("pools") is not None:
                print(f"[plan] 命中候选池缓存 {cp.name}"
                      f"（{len(d['pools'])} 个信号日）", file=sys.stderr)
                return d["pools"]
        except Exception as e:  # noqa: BLE001
            print(f"[plan] 候选池缓存损坏（按未命中处理）{cp.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)

    chips = _load_chips()
    if _LHB_EXCLUDE:
        _load_flow()      # ★ 龙虎榜过滤需要资金流缓存；缺失时 _FLOW 为空、过滤自动不生效
    if chips:
        print(f"[plan] 筹码数据 {len(chips)} 天（用于 chips 取票）", file=sys.stderr)
    pools: dict[int, dict[str, list[dict]]] = {}
    n_gated = 0
    # ★★ 2026-10-28：题材**连续启动天数**表（theme -> (最后启动日下标, 连续天数)）
    #   实测（同池同票、按连续启动天数分档）：
    #     首次 +0.53%(20日) / 连续2日 +0.36% / **连续3日+ −0.58%**，首次−连续3+ = +1.11pp (t=+7.2)
    #   ⇒ `max_theme_streak` 用于**排除已炒多日的题材**（题材层，不覆盖 small 选票）
    _streak_tbl: dict[str, tuple[int, int]] = {}
    for i, d in enumerate(days):
        # ★★ 2026-10-21（用户提出「交易量急剧萎缩、流动性很差」）：
        #   **流动性闸门** —— 信号日全市场量能比（20日均额/250日均额）低于阈值 ⇒ 该日不开仓。
        #   依据：当前量能比 0.749 处于 2019 年以来 **2.4% 分位**；这种缩量历史上集中在 2022~2024。
        #   低吸靠「回踩后反弹」，缩量环境下反弹弱、挂单成交率也低 ⇒ 双重不利。
        #   `min_amt_ratio=None`（默认）= 不设闸门，与原口径逐位一致。
        if min_amt_ratio and amt_ratio:
            _ar = amt_ratio.get(str(d))
            if _ar is not None and _ar < min_amt_ratio:
                n_gated += 1
                continue
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        per_day: dict[str, list[dict]] = {}
        # ★★ 2026-10-22：每日只保留「热度最高」的 top_themes 个活跃标签。
        #   动机：893 个标签全上时，挂单计划从 2 万条暴涨到 11 万条 ⇒ 候选池爆炸、
        #   等于没有筛选（实测 893 标签 +30.94% < 行业+地域 +40.74%）。
        #   这里按 "当日涨停家数" 排序取 top K，K=0 表示不限制（原口径）。
        _items = list(th_members.items())
        if top_themes and top_themes > 0:
            _scored = []
            for _n, _m in _items:
                _c = len(lim & _m)
                if _c >= min_limit and (not max_theme_lim or _c <= max_theme_lim):
                    _scored.append((_c, _n, _m))
            _scored.sort(key=lambda x: (-x[0], x[1]))
            _items = [(_n, _m) for _c, _n, _m in _scored[:top_themes]]
        for th_name, mem in _items:
            n_lim = len(lim & mem)
            if n_lim < min_limit:
                continue
            # ★ 题材连续启动天数（隔日中断则重置为 1）
            _pv = _streak_tbl.get(th_name)
            _sk = (_pv[1] + 1) if (_pv and _pv[0] == i - 1) else 1
            _streak_tbl[th_name] = (i, _sk)
            if max_theme_streak and _sk > max_theme_streak:
                continue
            # ★★ 2026-10-22（用户要求试「同花顺行业维度标签」）：
            #   **题材结构性排除** —— 成分股行业集中度 HHI < 阈值 ⇒ 该题材是"大杂烩"，不开仓。
            #   依据：6,664 组实测 HHI<0.10 均值 −0.01%/胜率 42.2%，中档 0.10~0.25 是
            #   +1.24%/45.9%（差 1.25pp / 3.7pp）。典型噪音题材：参股银行 0.022、证金持股 0.026。
            #   ⚠️ 只做**排除**、不做优选 —— 高集中(≥0.25)反而只有 +0.72%，不单调。
            if min_theme_hhi and theme_hhi:
                _h = (theme_hhi.get(th_name) or {}).get("hhi")
                if _h is not None and _h < min_theme_hhi:
                    continue
            # ★★ 2026-10-20：题材层「过热」闸门。跨题材分析（6,222 个题材日）显示
            #   当日涨停家数 3-5 家 60 日均值 +1.06%、胜率 45.5%；
            #   12-20 家 −2.66%、胜率 38.2%，**单调下降**。
            #   线上 `resolve_themes` 对题材没有这个偏好（只按涨停梯队排序）。
            if max_theme_lim and n_lim > max_theme_lim:
                continue
            cands: list[dict] = []
            for c in mem:
                if c in lim:
                    continue
                row = q.get(c)
                h = hist.get(c)
                if not row or not h:
                    continue
                p = bisect.bisect_left(h["idx"], i)
                if p >= len(h["idx"]) or h["idx"][p] != i:
                    continue
                if TX.la_check(row["pct_chg"], (row.get("circ_mv") or 0) / 1e4,
                               (row.get("amount") or 0) / 1e5, row["turnover_rate"],
                               h["amt"], h["c"], p):
                    continue
                # ★ 2026-11-04（真实域扫描结论）：剔除「近 3 日有涨停」的候选。
                #   域级实测（主板∩非ST∩题材成分，286,065 样本）：该群体 20 日相对同域
                #   −0.37pp（OOS t=−3.8），剔除后域均值 20 日 OOS +0.152pp。
                #   5 日口径只有 +0.028pp ⇒ 只在长持有期有意义，故做成开关而非默认。
                if _NO_RECENT_LIMIT3 and p >= 3:
                    _pc3 = h.get("pc")
                    if _pc3 is not None and any(float(x) >= 9.5 for x in _pc3[p - 3:p]):
                        continue
                # ★ 两种 hist 结构的键不同：`PF.build_hist` 用 "close"，
                #   `OF.build_hist_ohlc`（本脚本走的这个）用 "c"。取到哪个用哪个。
                _cl = h.get("c") or h.get("close") or []
                ft = SEL.calm_features(_cl[:p + 1])
                # ★ 2026-10-20：接入 Tushare `cyq_perf` 的两个筹码维度
                #   （上方 85% 成本位 / 下方 15% 成本位相对现价的偏离）。
                cch = (chips.get(d) or {}).get(c) if chips else None
                # ★ 反向利用 LLM 因子：剔除近 N 日上过龙虎榜的候选
                if _LHB_EXCLUDE:
                    _hit = False
                    for _b in range(_LHB_EXCLUDE):
                        _j = i - _b
                        if _j < 0:
                            break
                        _v = ((_FLOW.get(days[_j]) or {}).get(c) or {})
                        if "lhb" in _v:
                            _hit = True
                            break
                    if _hit:
                        continue
                # ★ 2026-10-20（事件标签研究）：`lnamt20` / `lncirc` 在**挂单口径**下
                #   给出全项目最大的单因子价差（低桶 +3.28% vs 高桶 −1.00%，Δ −4.28pp）。
                #   同一个因子在 `fwd_ret` 口径下只有 −0.30pp —— 标签换了才看得见。
                amt20 = (sum(h["amt"][max(0, p - 19):p + 1])
                         / len(h["amt"][max(0, p - 19):p + 1]))
                # ★ 2026-10-21：`pos60` 在**事件标签**下是**正向**的（高桶 +1.86% vs 低桶 +0.91%），
                #   而它在 `fwd_ret` 口径下是**负向**的 —— 又一个「标签决定符号」的例子。
                #   含义：接近 60 日高点的票，回踩买区后反弹更强（强势票回踩 > 弱势票）。
                _lo60 = min(h["l"][max(0, p - 59):p + 1])
                _hi60 = max(h["h"][max(0, p - 59):p + 1])
                pos60 = ((h["c"][p] - _lo60) / (_hi60 - _lo60)
                         if _hi60 > _lo60 else None)
                _cm = float(row.get("circ_mv") or 0)
                cands.append({"code": c,
                              "vol20": ft.get("vol20"),
                              "bias20": ft.get("bias20"),
                              "cost15_dev": (cch[0] if cch else None),
                              "cost85_dev": (cch[1] if cch else None),
                              "lnamt20": (math.log(amt20 + 1.0)
                                          if amt20 > 0 else None),
                              "lncirc": (math.log(_cm / 1e4) if _cm > 0 else None),
                              "pos60": pos60})
            if cands:
                per_day[th_name] = cands
        if per_day:
            pools[i] = per_day
    BC.dump_pickle(cp, {"pools": pools, "days": len(days)}, tag="plan")
    if min_amt_ratio:
        print(f"[plan] 流动性闸门 {min_amt_ratio}：{n_gated}/{len(days)} 个信号日不开仓",
              file=sys.stderr)
    if min_theme_hhi and theme_hhi:
        _kept = [n for n in th_members if ((theme_hhi.get(n) or {}).get("hhi")
                                           or 0) >= min_theme_hhi]
        print(f"[plan] HHI 闸门 {min_theme_hhi}：保留 {len(_kept)}/{len(th_members)} "
              f"个题材（剔除 {sorted(n for n in th_members if n not in set(_kept))[:6]}"
              f"{'...' if len(_kept) < len(th_members) - 6 else ''}）", file=sys.stderr)
    print(f"[plan] 候选池 {sum(len(v) for v in pools.values())} 个（日×题材），"
          f"覆盖 {len(pools)} 个信号日 → {cp.name}", file=sys.stderr)
    return pools


def build_plans(days: list[str], mkt: dict, lims: dict, th_members: dict,
                hist: dict, per_theme: int = 3, min_limit: int = 3,
                top_themes: int = 0,
                use_cache: bool = True, tp_mult: float | None = None,
                stop_mult: float | None = None, theme_sig: str | None = None,
                zone: dict | None = None,
                selector_mode: str = SEL.SELECTOR_RANDOM,
                tp_pct: float | None = None,
                max_theme_lim: int | None = None,
                min_amt_ratio: float | None = None,
                amt_ratio: dict[str, float] | None = None,
                min_theme_hhi: float | None = None,
                theme_hhi: dict | None = None,
                fund_priority: bool = False,
                max_theme_streak: int | None = None,
                margin_filter: float | None = None,
                shape_boost: bool = False,
                shape_and: bool = False) -> dict[int, list[dict]]:
    """产出 {信号日下标: [挂单计划, ...]}。与仓位/环境配置无关，只算一次并缓存。

    ★ 离场几何（tp_mult / stop_mult）、挂单池大小（per_theme）、以及
      **题材来源（theme_sig）** 都会改变 plan 内容，
      因此**必须按它们分文件缓存 + 记指纹** —— 共用一份缓存会把不同口径的结果混在一起，
      是审计陷阱 122「产物命名被开关覆盖」的同一类错误。

    ★ 2026-10-01 追加：**买区几何（zone）同样改变 plan 内容**（它直接决定 buy_low/buy_high），
      所以也必须进缓存名。`zone=None` ⇒ 用 `levels` 的模块常量（= 参数化之前的硬编码值），
      此时指纹为空串、与既有的 `_s2` 缓存**同名命中**，不浪费一次重算。
    """
    zone_sig = _zone_sig(zone)
    fund_sig = "fundA" if fund_priority else ""
    margin_sig = f"mgeq{margin_filter:g}" if margin_filter else ""
    if shape_boost:
        margin_sig += "_ushape"
    if shape_and:
        margin_sig += "_uand"
    if _NO_RECENT_LIMIT3:
        # ★ 2026-11-04：该开关改变「plan 里有哪几只」⇒ 必须进缓存名，
        #   否则命中旧 plan 会输出逐位相同的结果（本次实测踩到：204 笔完全一致）。
        margin_sig += "_nrl3"
    cache_path = _plan_cache_path(tp_mult, stop_mult, per_theme, theme_sig,
                                  zone_sig, selector_mode, len(days),
                                  tp_pct=tp_pct, fund_sig=fund_sig,
                                  margin_sig=margin_sig)

    # 低吸路径的止盈倍数：只覆盖 strong / normal 两档（涨停股分支不参与标定，
    # 且本脚本的 plan 会直接跳过涨停股）。t2 在 tp1_full 模式下不参与模拟，仅作展示，
    # 故统一取 1.5×t1。
    tpm = None
    if tp_mult is not None:
        tpm = {"strong": (tp_mult, tp_mult * 1.5), "normal": (tp_mult, tp_mult * 1.5)}

    # ★ 缓存指纹（2026-09-30 补）。
    #   旧实现只校验 `ndays == len(days)` —— 天数没变就算命中。后果实测：
    #   `plan_orders.pkl` 是在「结构止损」年代写的，止损被算到买区**上方**
    #   （stop 8.39 / entry_mid 7.69），而代码已改成 `entry_mid − 6×ATR`（4.21）。
    #   缓存的校验通过了，于是 `planpf_*.json` 用一份**过期止损价**跑完了全部 10 个配置，
    #   结论是"全部亏损 −22%~−55%" —— 与体量相同的新 plan（+59.6%）完全相反。
    #   这与审计陷阱 122「产物命名被开关覆盖」同源：**只看条数，不看内容**。
    #   现在指纹覆盖：天数 / 候选池大小 / 题材门槛 / 止盈倍数 / 止损倍数 / 离场模式 /
    #   **题材来源（theme_sig）**。
    # ★★ 2026-10-20：**plan 的缓存键必须包含 candidate pool 的缓存键**。
    #   否则「改了 pool（如 ablation 去掉某条门槛）→ plan 命中旧缓存 → 测的还是同一份数据」。
    #   这不是假设：本轮 ablation 第一次跑时 7 个配置输出**逐位相同**，
    #   而候选池从 62,750 变到 125,100 —— 正是这个漏接造成的。
    #   （与陷阱 122「产物命名被开关覆盖」同源；这类错误的共性是
    #    **上游变了但下游缓存键没变**。）
    pools_sig = _pools_path(days, min_limit, th_members, hist,
                            max_theme_lim=max_theme_lim,
                            min_amt_ratio=min_amt_ratio,
                            min_theme_hhi=min_theme_hhi,
                            max_theme_streak=max_theme_streak).stem.rsplit("_", 1)[-1]
    sig = {"ndays": len(days), "per_theme": per_theme, "min_limit": min_limit,
           "tp_mults": tpm, "stop_mult": stop_mult, "exit_mode": EXIT_MODE,
           "theme_sig": theme_sig, "zone": zone_sig,
           "selector": selector_mode, "tp_pct": tp_pct,
           "pools": pools_sig}
    # ★ 只在开启时加字段：否则 `False` 也会改变指纹，让**已有的基线缓存全部失效**
    #   （纯属浪费一次重造，且会让新旧结果无法直接对照）。
    if fund_priority:
        sig["fund_priority"] = True
    if margin_filter:
        sig["margin_filter"] = margin_filter
    if shape_boost:
        sig["shape_boost"] = True
    if shape_and:
        sig["shape_and"] = True
    if _NO_RECENT_LIMIT3:
        sig["no_recent_limit3"] = True

    if use_cache and cache_path.exists():
        try:
            with cache_path.open("rb") as fh:
                d = pickle.load(fh)
        except Exception:  # noqa: BLE001
            d = None
        # ★ 只认带指纹的落盘格式。**不**为无指纹旧格式做兼容 ——
        #   兼容正是这次事故的成因：旧文件没有指纹 → 一律当作命中。
        #   宁可多算一次，不可用一份不知道口径的计划。
        if isinstance(d, dict) and d.get("plan"):
            plan, got = d["plan"], d.get("sig")
            if got == sig:
                print(f"[plan] 命中挂单计划缓存 {cache_path.name}"
                      f"（{sum(len(v) for v in plan.values())} 条）", file=sys.stderr)
                return plan
            print(f"[plan] 缓存 {cache_path.name} 指纹不匹配，重建"
                  f"（缓存 {got} ≠ 本次 {sig}）", file=sys.stderr)
        elif d is not None:
            print(f"[plan] 缓存 {cache_path.name} 无指纹（旧格式），重建", file=sys.stderr)

    # ★ 2026-10-20：候选池（几何无关）抽到 `build_pools` 并缓存。
    #   同一批数据下「N 个几何 × M 个随机实现」只算一次 la_check。
    pools = build_pools(days, mkt, lims, th_members, hist, min_limit,
                        top_themes=top_themes,
                        use_cache=use_cache, max_theme_lim=max_theme_lim,
                        min_amt_ratio=min_amt_ratio, amt_ratio=amt_ratio,
                        min_theme_hhi=min_theme_hhi, theme_hhi=theme_hhi,
                        max_theme_streak=max_theme_streak)
    plan: dict[int, list[dict]] = defaultdict(list)
    # ★★ 2026-10-26（方案 A）：**硬条件通过数优先**选票 —— 同题材内先让「基本面三条全过」
    #   的票占坑，同层内再用原 selector 排序。与线上 `build_orders` 的组内排序同源。
    #   注意 A 条件（现价在买区内）不在此处判断 —— 回测的成交机制已内含：
    #   挂单没成交就没有这笔交易，等价于已要求价格到过买区。
    _snap = _load_npass() if fund_priority else {}
    _mg = _load_margin() if margin_filter else {}

    def _pick(cands: list, k: int, day_i: int) -> list:
        # ★★ 2026-10-28：**排除「融资余额仍在加杠杆」的票**（20 日变化 > 阈值）。
        #   依据：四档实测中 D 档（>+5%）三窗口均最差（−0.03/+0.13/−0.15%），
        #   机制=杠杆抛压未出清。非两融标的 / 数据缺失 ⇒ **不排除**（保守，避免误杀）。
        if margin_filter:
            _i = int(day_i)
            if _i >= _MARGIN_LB and _i < len(days):
                _cur = _mg.get(days[_i]) or {}
                _prev = _mg.get(days[_i - _MARGIN_LB]) or {}
                if _cur and _prev:
                    def _keep(c):
                        _a, _b = _cur.get(c.get("code")), _prev.get(c.get("code"))
                        if not _a or not _b or _b <= 0:
                            return True
                        return (_a / _b - 1.0) <= margin_filter
                    cands = [c for c in cands if _keep(c)]
                    if not cands:
                        return []
        # ★ 2026-10-28（方案 A）：**U 结构命中者优先占坑**，同层内仍用原 selector。
        #   不硬过滤 —— 命中率仅 2.2%，硬过滤会让交易数从 177 掉到个位数。
        if shape_and and cands:
            _only = []
            for _c in cands:
                _h = hist.get(_c.get("code"))
                _pp = (bisect.bisect_left(_h["idx"], int(day_i)) if _h else -1)
                if (_h and 0 <= _pp < len(_h["idx"]) and _h["idx"][_pp] == int(day_i)
                        and _is_u_shape(_h, _pp)):
                    _only.append(_c)
            if not _only:
                return []
            return SEL.select(_only, k, mode=selector_mode)
        if shape_boost and cands:
            _hit, _rest = [], []
            for _c in cands:
                _h = hist.get(_c.get("code"))
                _pp = (bisect.bisect_left(_h["idx"], int(day_i))
                       if _h else -1)
                if (_h and 0 <= _pp < len(_h["idx"])
                        and _h["idx"][_pp] == int(day_i)
                        and _is_u_shape(_h, _pp)):
                    _hit.append(_c)
                else:
                    _rest.append(_c)
            if _hit:
                _out = SEL.select(_hit, k, mode=selector_mode)
                if len(_out) < k:
                    _out += SEL.select(_rest, k - len(_out), mode=selector_mode)
                return _out[:k]
        if not fund_priority:
            return SEL.select(cands, k, mode=selector_mode)
        _d = days[day_i] if 0 <= day_i < len(days) else ""
        sm = _snap.get(_d) or {}
        layers: dict[int, list] = defaultdict(list)
        for c in cands:
            layers[int(sm.get(c.get("code"), -1))].append(c)
        out: list = []
        for n in sorted(layers, reverse=True):
            if len(out) >= k:
                break
            out.extend(SEL.select(layers[n], k - len(out), mode=selector_mode))
        return out[:k]

    for i, per_day in pools.items():
        for th_name, cands in per_day.items():
            # ★ 2026-10-20：取票由「确定性随机」改为可选 selector（默认仍随机）。
            #   `calm` = 组内低波动 + 贴近 MA20，见 quant/screen/selector.py。
            for c in _pick(cands, per_theme, i):
                h = hist[c]
                p = bisect.bisect_left(h["idx"], i)
                lv = compute_levels(OF._rows_window(h, p), tp_mults=tpm,
                                    stop_atr_mult=stop_mult, zone=zone,
                                    tp_pct=tp_pct)
                if lv is None or lv.is_limit_up or lv.buy_high <= 0 or lv.atr <= 0:
                    continue
                plan[i].append({
                    "code": c, "theme": th_name, "buy_high": lv.buy_high,
                    # ★ v2：buy_low 供 P2-H「价格穿透买区」口径使用
                    "buy_low": lv.buy_low,
                    "stop": lv.stop_loss, "tp": lv.take_profit_1,
                    "atr": lv.atr, "entry_mid": lv.entry_mid,
                })
    plan = dict(plan)
    # ★ 2026-10-01（P1-2）：写盘失败不再静默（原为 `except Exception: pass`）。
    BC.dump_pickle(cache_path, {"sig": sig, "days": len(days), "plan": plan}, tag="plan")
    print(f"[plan] 挂单计划 {sum(len(v) for v in plan.values())} 条，"
          f"覆盖 {len(plan)} 个信号日（几何 {cache_path.stem}）", file=sys.stderr)
    return plan


# ============================================================ 阶段二：组合模拟
def _load_index_close(days: list[str]) -> dict[str, float]:
    """上证收盘价序列（带磁盘缓存）。

    ★ 2026-11-02：`--tier-policy` 需要复刻线上 `env_gate` 的"空头排列"判据，
      而本地 marketx 只有个股、不含指数。这里取一次 `index_daily` 并落缓存
      （680 天 = 1 次请求），避免每天回测都打接口。
    """
    cp = BC.CACHE_DIR / f"index_000001SH_{days[0]}_{days[-1]}.pkl"
    if cp.exists():
        try:
            with cp.open("rb") as fh:
                return pickle.load(fh)
        except Exception as e:  # noqa: BLE001
            print(f"[idx] 指数缓存损坏，改为重新取数（{type(e).__name__}）", file=sys.stderr)
    pro = TX._pro()
    df = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1])
    out: dict[str, float] = {}
    if df is not None and len(df):
        for _, r in df.iterrows():
            out[str(r["trade_date"])] = float(r["close"])
    if out:
        cp.parent.mkdir(parents=True, exist_ok=True)
        with cp.open("wb") as fh:
            pickle.dump(out, fh)
    return out


#: 线上 `ENV_POLICY` —— **从 config/strategy.py 派生**，不在这里抄第二份。
#: ★ 2026-11-14：原为两份硬编码 dict（注释写「改一处必须改两处」，实际已漂移：
#:   config 用 "balance"、这里用 "neutral"）。现直接派生，改档位只需改一处。
from config.strategy import ENV_POLICY as _ENV_POLICY  # noqa: E402
TIER_MAXPOS = {k: int(v[0]) for k, v in _ENV_POLICY.items()}
TIER_CAP = {k: float(v[1]) for k, v in _ENV_POLICY.items()}


def build_tier_series(days: list[str], lims: dict,
                      only_defend: bool = False) -> list[tuple[str, int, float]]:
    """逐日判档 -> [(tier, max_pos, cap_pct), ...]（与 `days` 等长）。

    复刻 `scripts/build_playbook.env_gate` 的三条判据（顺序与优先级一致）：
      ① defend：指数缺失/空头排列（收<MA20 且 MA20 下行）/ 长假 ≥ 5 天
      ② neutral：最高板 ≥ 6，或涨停家数环比减少
      ③ attack：其余
    ★ 差异（回测能做、线上不同）：`stale_days` 恒 0（历史回放不存在"数据过旧"）。
    ★ 最高板由 `lims`（每日涨停代码集）递推连板高度，属**近似**：
      一字板/停牌断板的口径与官方 ladder 略有出入，已在此注明。
    """
    idx = _load_index_close(days)
    closes = [idx.get(d) for d in days]

    # 连板高度：同一代码连续出现在涨停集合里就 +1（缺失日即断板）
    streak: dict[str, int] = {}
    maxboards: dict[str, int] = {}
    for d in days:
        codes = lims.get(d) or set()
        streak = {c: streak.get(c, 0) + 1 for c in codes}
        maxboards[d] = max(streak.values()) if streak else 0

    out: list[tuple[str, int, float]] = []
    for k, d in enumerate(days):
        c = closes[k]
        ma20 = None
        prev_ma20 = None
        if c is not None and k >= 19:
            w = [x for x in closes[k - 19:k + 1] if x is not None]
            if len(w) == 20:
                ma20 = sum(w) / 20.0
        if ma20 is not None and k >= 20 and closes[k - 20] is not None:
            w2 = [x for x in closes[k - 20:k] if x is not None]
            if len(w2) == 20:
                prev_ma20 = sum(w2) / 20.0
        env_missing = c is None or ma20 is None
        bear = (not env_missing) and (c < ma20) and (prev_ma20 is not None and ma20 < prev_ma20)

        # 长假：与下一交易日的日历间隔 ≥ 5 天
        gap = None
        if k + 1 < len(days):
            try:
                gap = (datetime.strptime(days[k + 1], "%Y%m%d")
                       - datetime.strptime(d, "%Y%m%d")).days
            except ValueError:
                gap = None
        long_holiday = gap is not None and gap >= 5

        n_t = len(lims.get(d) or set())
        n_p = len(lims.get(days[k - 1]) or set()) if k > 0 else 0
        shrinking = bool(n_p) and n_t < n_p
        climax = maxboards.get(d, 0) >= 6

        if env_missing or bear or long_holiday:
            tier = "defend"
        elif climax or shrinking:
            tier = "neutral"
        else:
            tier = "attack"
        # ★ `only_defend`：只保留真防守档（空头排列/长假/指数缺失），
        #   把 neutral 的压制取消（14 仓/70% 总仓 → 20 仓/100%）。
        #   动机：neutral 占 318/680 天（46.8%），是最频繁的一档；
        #   2026-11-02 实测全档压制少赚 22.9pp 只换 1.16pp 回撤 ⇒ 先拿掉最频繁的这一档再测。
        if only_defend and tier == "neutral":
            tier = "attack"
        out.append((tier, TIER_MAXPOS[tier], TIER_CAP[tier]))
    return out


# ============================================================ 基本面门闸（2026-11-03）
# 依据：事后归因（data/backtest/fund_audit.json）显示
#   · 加 PE 三年分位后，通过组单笔均 +11.76% → +13.85%，被 PE 单独筛掉的仅 +8.90%
#   · 财务数据缺失那批最差（胜率 50%、单笔 +3.48%）
# ⇒ 用「PE 分位 < 阈值」+「财务数据必须齐全且 ROE/净利/现金流达标」做成交门闸。
# 面板由 scripts/build_fund_panel.py 预构建，回测全程离线。
_FUND: dict = {"pe": None, "fin": None, "days_idx": None, "memo": {}}


def _load_fund_panels() -> None:
    if _FUND["pe"] is not None:
        return
    pe_p, fin_p = BC.CACHE_DIR / "pe_panel.pkl", BC.CACHE_DIR / "fin_panel.pkl"
    if not pe_p.exists() or not fin_p.exists():
        raise SystemExit("[fund] 缺面板，请先跑 scripts/build_fund_panel.py")
    with pe_p.open("rb") as fh:
        _FUND["pe"] = pickle.load(fh)
    with fin_p.open("rb") as fh:
        _FUND["fin"] = pickle.load(fh)
    _FUND["days_idx"] = {d: i for i, d in enumerate(_FUND["pe"]["dates"])}
    _FUND["codes_idx"] = {c: j for j, c in enumerate(_FUND["pe"]["codes"])}


def _fin_latest(code: str, day: str) -> list | None:
    """PIT：ann_date <= day 的最新一条财务记录 [ann, roe, np, ocf]。"""
    recs = (_FUND["fin"] or {}).get(code) or []
    best = None
    for r in recs:
        if str(r[0]) <= str(day):
            best = r
        else:
            break
    return best


def _pe_pct(code: str, day: str, window: int = 750) -> float | None:
    """`day` 当日的 PE 在过去 window 日中的分位（只统计 pe>0）。

    ★ 面板的日期轴（1164 日，2022-01 起）与回测窗口（680 日，2024-01 起）**不是同一套**
      索引，必须按日期查表，不能用回测的日序号 k 直接当面板行号
      （2026-11-03 首版就是错在这里：取到了 2022 年的 PE，导致 pe_missing 虚高 1352 单）。
    """
    memo = _FUND["memo"]
    key = (code, str(day))
    if key in memo:
        return memo[key]
    pe = _FUND["pe"]
    val = None
    k = (_FUND["days_idx"] or {}).get(str(day))
    j = (_FUND["codes_idx"] or {}).get(code)
    if k is not None and j is not None and pe is not None:
        col = pe["mat"][max(0, k - window + 1):k + 1, j]
        col = col[~np.isnan(col)]
        col = col[col > 0]
        cur = pe["mat"][k, j]
        if not np.isnan(cur) and cur > 0 and len(col) >= window // 2:
            val = float((col < cur).sum()) / float(len(col)) * 100.0
    memo[key] = val
    return val


def _fund_pass(code: str, day: str, pe_gate: float) -> tuple[bool, str]:
    """四条件（可测的 3 条）是否通过。返回 (通过?, 失败原因)。"""
    rec = _fin_latest(code, day)
    if rec is None:
        return False, "fin_missing"
    _, roe, np_, ocf = rec
    if roe is None or np_ is None or ocf is None:
        return False, "fin_incomplete"
    if not (roe > 0 and np_ > 0):
        return False, "profit"
    if not (ocf > 0):
        return False, "ocf"
    pct = _pe_pct(code, day)
    if pct is None:
        return False, "pe_missing"
    if pct >= pe_gate:
        return False, "pe_high"
    return True, ""


#: 健康度定仓分档（2026-11-03）：按**策略自身**过去 252 日的收益决定仓位上限。
#   ★ 与已证伪的 ENV_POLICY（按**大盘**档位降仓）不是一回事：
#     那个看市场状态，这个看"我最近做得怎么样"（净值反馈）。
#   分档依据：OOS 年化 4.86%、IS 40.96% —— 收益本身剧烈漂移，按近期表现下注是合理反应。
#   ★ 阈值可通过 `--health-tiers "15:20,10:12,0:6,-99:0"` 覆盖（敏感性扫描用）。
#   ★★ 单一事实源在 `scripts/strategy_health.py`（线上读数与回测共用一张表），此处只做别名 ——
#     避免"回测按 15%、线上按 10%"这类静默漂移。
from scripts.strategy_health import HEALTH_TIERS  # noqa: E402


def _parse_tiers(spec: str) -> tuple:
    """「阈值:仓位」逗号分隔 → 降序元组。`-99` 表示兜底档（当作负无穷）。"""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        thr_s, cap_s = part.split(":")
        thr = float("-inf") if thr_s.strip() in ("-99", "-inf") else float(thr_s)
        out.append((thr, int(cap_s)))
    out.sort(key=lambda x: -x[0] if x[0] != float("-inf") else float("inf"))
    return tuple(out)


def _health_cap(eq: list[float], k: int, win: int = 252,
                tiers: tuple | None = None) -> int:
    """第 k 天允许的最大持仓数（只用到 k-1 及之前的净值，无前视）。"""
    tl = tiers or HEALTH_TIERS
    if k <= win or len(eq) < k:
        return tl[0][1]
    e0, e1 = eq[k - win], eq[k - 1]
    if not e0 or e0 <= 0:
        return tl[0][1]
    ann = (e1 / e0 - 1.0) * 100.0
    for thr, cap in tl:
        if ann >= thr:
            return cap
    return tl[-1][1]


def simulate(cfg: dict, days: list[str], mkt: dict, hist: dict,
             plan: dict[int, list[dict]], regime: dict[str, str]) -> dict:
    # ★ 2026-10-11（跳空研究）：`record_detail=True` 时在 trades/positions 里附带成交细节
    #   （买入端 open/low、买区上下沿、跳空穿透、离场价），供「接飞刀」分解使用。
    #   **默认 False ⇒ 字段集与行为完全不变**，不影响任何既有结果与指纹。
    rd = bool(cfg.get("record_detail"))
    cash = cfg["init_cash"]
    positions: list[dict] = []
    pending: list[dict] = []
    held: set[str] = set()
    equity_curve: list[float] = []
    trades: list[dict] = []
    rej = defaultdict(int)
    # ★ P2-I：每笔成交的**参与率** = 名义金额 / 当日成交额（元）。
    #   用来回答「这套策略能吃多大资金」，而不是靠拍脑袋。
    parts: list[float] = []
    n_fills = 0
    n_adds = 0
    n_health_trim = 0          # 健康度定仓生效的天数（仅 --health-scale 时累加）

    for k, d in enumerate(days):
        q = mkt.get(d, {})
        # ★ 2026-11-02 `--tier-policy`：按线上环境档位动态约束持仓数与总仓位。
        #   关闭时 `_tiers` 为 None ⇒ 沿用 cfg["max_pos"] 与 100% 上限（既有结果逐位不变）。
        _tiers = cfg.get("_tiers")
        if _tiers:
            _tier, _mp, _cap = _tiers[k]
        else:
            _tier, _mp, _cap = None, cfg["max_pos"], 100.0
        # ★ 2026-11-03 健康度定仓（--health-scale）：再叠一层"按自己近期表现"的上限
        if cfg.get("health_scale"):
            _hc = _health_cap(equity_curve, k,
                              int(cfg.get("health_win") or 252),
                              cfg.get("health_tiers") or None)
            if _hc < _mp:
                _mp = _hc
                n_health_trim += 1

        # ---------- 0) 形态加仓（N 回马枪出现在**持仓期间**）----------
        #   ★ 2026-10-28：这是「形态引入主系统」唯一没试过的位置：不改选票、不改初始仓位，
        #   只在已持仓的票上、当它走出 N 回马枪时**加一笔等额仓**（每票只加一次）。
        if cfg.get("n_add") and positions and k > 0:
            for _pos in positions:
                if _pos.get("n_added") or _pos["entry_idx"] >= k:
                    continue
                _row = q.get(_pos["code"])
                if not _row:
                    continue
                _h2 = hist.get(_pos["code"])
                _p2 = (bisect.bisect_left(_h2["idx"], k) if _h2 else -1)
                if not (_h2 and 0 <= _p2 < len(_h2["idx"]) and _h2["idx"][_p2] == k):
                    continue
                if not _is_n_shape(_h2, _p2):
                    continue
                _px = float(_row.get("close") or 0)
                if _px <= 0:
                    continue
                _add_sh = _pos["shares"]
                _add_cost = _add_sh * _px * (1 + BUY_FEE)
                if cash < _add_cost:
                    continue
                cash -= _add_cost
                _pos["shares"] += _add_sh
                _pos["cost"] += _add_cost
                _pos["n_added"] = True
                n_adds += 1

        # ---------- 1) 离场 ----------
        still: list[dict] = []
        for pos in positions:
            row = q.get(pos["code"])
            if not row:
                still.append(pos)                  # 停牌：继续持有
                continue
            if k <= pos["entry_idx"]:              # T+1：成交当日不得卖
                still.append(pos)
                continue
            # 跌停不可卖适用于所有离场原因，包括跳空止损/止盈。
            if TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                rej["exit_locked"] += 1
                still.append(pos)
                continue
            o, hh, ll, cl = row["open"], row["high"], row["low"], row["close"]
            # ★ 2026-10-27 P3：先更新持仓期最高价（当日高点计入后再判回撤）
            if pos.get("highest") is not None:
                pos["highest"] = max(pos["highest"], hh)
            px = None
            reason = ""
            # ★ 2026-10-20：`pos["tp"]` 可能为 None —— 半仓止盈后剩余仓位
            #   取消止盈、只保留止损与兜底。此前这里直接比较会 TypeError。
            if pos["stop"] and o <= pos["stop"]:
                px, reason = o, "stop_gap"
            elif pos["tp"] and o >= pos["tp"]:
                px, reason = o, "tp_gap"
            elif pos["stop"] and ll <= pos["stop"]:
                px, reason = pos["stop"], "stop"
            elif pos["tp"] and hh >= pos["tp"]:
                px, reason = pos["tp"], "tp"
            elif (cfg.get("trail_atr") and pos.get("atr", 0) > 0
                  and (pos.get("highest") or pos["entry_px"]) > pos["entry_px"] * 1.03):
                # ★ 移动止损：涨幅超 3% 后，止损线上移到「最高价 − trail_atr×ATR」，
                #   回撤即离场（锁住利润、不再吃回头）。仅当上移后高于原止损才生效。
                _tr = round((pos.get("highest") or pos["entry_px"])
                            - cfg["trail_atr"] * pos["atr"], 2)
                if _tr > pos["stop"] and ll <= _tr:
                    px, reason = _tr, "trail"
            elif (cfg.get("cut_loser_days")
                  and (k - pos["entry_idx"]) >= int(cfg["cut_loser_days"])
                  and cl < pos["entry_px"]):
                # ★★ 2026-10-28：**只砍「熬了很久还亏」的票**，不是统一缩短持有期。
                #   实测依据：25 笔亏损≥15% 的交易里 23 笔是 timeout_close（持满 120 天割肉），
                #   止损 12×ATR 实际距离 −48.6% ⇒ 177 笔里只触发 2 次（形同虚设）。
                #   与已证伪的「统一缩短 max_hold」（30日 −56pp / 60日 −22pp）不同：
                #   这里只对**浮亏**的票提前退出，盈利中的票仍走原 120 天逻辑。
                px, reason = cl, "cut_loser"
            elif k >= pos["exit_idx"]:
                if TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                    pos["exit_idx"] = k + 1        # 一字跌停卖不掉 → 顺延
                    still.append(pos)
                    continue
                px, reason = cl, "timeout_close"
            if px is None or px <= 0:
                still.append(pos)
                continue
            # ★★ 2026-10-20 分离实验：`half_exit` ⇒ 触及第一止盈只卖**一半**，
            #   剩余仓位继续持有（`tp=None` 取消止盈，**止损仍有效**），
            #   直到 max_hold 兜底或触发止损。动机：`tp1_full` 会把右尾整段截断 ——
            #   这正是「低波动/低 ATR 因子在挂单口径失效」的怀疑机制。
            if (cfg.get("half_exit") and not pos.get("half_done")
                    and reason in ("tp", "tp_gap")):
                n_half = (pos["shares"] // 200) * 100        # 整百股，且≤一半
                if n_half >= 100 and pos["shares"] - n_half >= 100:
                    gross_h = n_half * px
                    cost_h = pos["cost"] * (n_half / pos["shares"])
                    cash += F.sell_cash(gross_h, pos["code"])
                    _h = {"code": pos["code"], "theme": pos["theme"],
                          "ret": F.sell_cash(gross_h, pos["code"]) / cost_h - 1,
                          "reason": "tp_half", "hold": k - pos["entry_idx"]}
                    if rd:
                        _h.update({"entry_px": pos["entry_px"], "exit_px": px,
                                   "stop": pos["stop"], "tp": pos["tp"],
                                   "half": True, "exit_idx": k})
                    trades.append(_h)
                    pos["shares"] -= n_half
                    pos["cost"] -= cost_h
                    pos["half_done"] = True
                    pos["tp"] = None                     # 剩余仓位不再止盈
                    still.append(pos)                    # **仍持有**
                    continue
            gross = pos["shares"] * px
            cash += F.sell_cash(gross, pos["code"])
            _tr = {"code": pos["code"], "theme": pos["theme"],
                   "ret": F.sell_cash(gross, pos["code"]) / pos["cost"] - 1,
                   "reason": reason, "hold": k - pos["entry_idx"],
                   "entry_date": days[pos["entry_idx"]], "exit_date": d}
            if rd:
                _tr.update({
                    "entry_px": pos["entry_px"], "exit_px": px,
                    "stop": pos["stop"], "tp": pos["tp"],
                    "buy_low": pos.get("buy_low"), "buy_high": pos.get("buy_high"),
                    "entry_open": pos.get("entry_open"), "entry_low": pos.get("entry_low"),
                    "penetrated": pos.get("entry_penetrated"),
                    "exit_idx": k,
                })
            trades.append(_tr)
            held.discard(pos["code"])
        positions = still

        # ---------- 2) 挂单成交 ----------
        still_p: list[dict] = []
        # ★ 2026-11-03 `--max-new-per-day N`：**每天最多新开 N 个仓**。
        #   用途：模拟"每天只买首选 1 只"的集中口径，与现状（每只题材各 1 只、可同日多笔）
        #   做对照。注意回测里所有挂单都是可成交的（不存在线上"不可下单"的概念），
        #   所以这里测的是**集中度**，不是"推送首选 vs 档案首选"的差别 —— 后者在回测里
        #   无法区分（两套首选的差异来自四条件/可下单过滤，回测没有这一层）。
        _cap_new = int(cfg.get("max_new_per_day") or 0)
        _new_today = 0
        for od in pending:
            if _cap_new and _new_today >= _cap_new:
                still_p.append(od)                 # 今日额度用完，挂单顺延
                continue
            if k > od["expire_idx"]:
                rej["order_expired"] += 1
                continue
            row = q.get(od["code"])
            if not row:
                still_p.append(od)                 # 停牌顺延
                continue
            if od["code"] in held:
                rej["already_held"] += 1
                continue
            if len(positions) >= _mp:
                still_p.append(od)
                continue
            if (row.get("amount") or 0) < TX.MIN_AMOUNT:
                still_p.append(od)
                continue
            if TX._is_one_word(row) and (row.get("pct_chg") or 0) > 0:
                still_p.append(od)                 # 一字涨停挂不进
                continue
            # ★ 2026-11-03 基本面门闸（--fund-gate）：在**成交这一刻**判四条件。
            #   顺序放在价格/流动性之后：先确认"能买到"，再问"该不该买"，
            #   这样 rejects 里的 fund_* 计数才是干净的（不含本来就买不到的）。
            if cfg.get("fund_gate"):
                _ok, _why = _fund_pass(od["code"], str(d), float(cfg.get("pe_gate", 50.0)))
                if not _ok:
                    rej[f"fund_{_why}"] += 1
                    continue
            # ★ 挂单价（限价单价格）。默认 = 买区上沿 `buy_high`（= 线上口径，逐位一致）。
            #   `order_px="entry_mid"` / `"buy_low"` 用来测「把限价挂低一点」的取舍：
            #   成交价更低（单笔利润更高）但成交率下降。见 optimize_buy_zone.py 的 W 族。
            # ★★ 2026-11-02（用户口径）：`entry_at_open` ⇒ **不看买区**，
            #   次日开盘价无条件成交（一字涨停仍然买不进）。
            #   背景：用户实际执行是"盘前拿名单、开盘价直接买"，从不挂回踩限价单；
            #   若仍按"low 必须触及 buy_high"判成交，回测会系统性低估成交笔数。
            if cfg.get("entry_at_open"):
                if not (row["open"] > 0):
                    still_p.append(od)
                    continue
                opx = row["open"]
            else:
                opx = od["buy_high"]
                if cfg.get("order_px") == "entry_mid":
                    opx = od.get("entry_mid") or od["buy_high"]
                elif cfg.get("order_px") == "buy_low":
                    opx = od.get("buy_low") or od["buy_high"]
                if row["low"] > opx:
                    still_p.append(od)                 # 未触及挂单价
                    continue
            # ★ P2-H（2026-10-01）：**价格穿透买区**。
            #   两个用途，必须分开记：
            #     `fill_penetrated` = 实际发生的穿透成交笔数（**总是统计**，不改变成交）
            #       —— 它是「买区几何是否覆盖得住跳空」的直接度量；
            #     `penetrated`      = 仅在 `fill_no_penetrate=True` 时被**拒单**的笔数。
            #   语义：当开盘价已跌破整个买区（open < buy_low），「回踩到买区不破」这一
            #   低吸前提已失效；但买单是**前一交易日预挂**的可成交限价单，
            #   跳空低开时它必然以开盘价成交 ⇒ 默认口径**在机制上是成立的**。
            #   ⇒ 正确的应对不是事后拒单，而是**优化买区几何**（见 optimize_buy_zone.py）。
            if (row["open"] > 0 and od.get("buy_low")
                    and row["open"] < od["buy_low"]):
                rej["fill_penetrated"] += 1
                if cfg.get("fill_no_penetrate"):
                    rej["penetrated"] += 1
                    continue
            fill = min(row["open"], opx) if row["open"] > 0 else opx
            theme_n = sum(1 for p in positions if p["theme"] == od["theme"])
            if theme_n >= cfg["per_theme"]:
                rej["theme_full"] += 1
                continue
            cur_equity = cash + sum(
                p["shares"] * (q.get(p["code"], {}).get("close") or p["entry_px"])
                for p in positions)
            alloc = min(cash, cur_equity / _mp) if cur_equity > 0 else 0.0
            # ★ 档位的**总仓位上限**：attack 100% / neutral 70% / defend 50%。
            #   线上同时用 max_pos 与 cap 两个约束（§build_playbook "同义约束"），
            #   回测必须一起复刻，否则只测到"少几个仓位"，测不到"不许满仓"。
            if _cap < 100.0 and cur_equity > 0:
                _cur_val = sum(p["shares"] * (q.get(p["code"], {}).get("close") or p["entry_px"])
                               for p in positions)
                alloc = min(alloc, max(0.0, cur_equity * _cap / 100.0 - _cur_val))
            # ★★ 2026-10-28：两融档位 → **仓位系数**（A 加仓 / D 减仓），不改选票
            if cfg.get("margin_boost"):
                _m = _margin_mult(od["code"], days[k], days, k,
                                  float(cfg["boost_a"]), float(cfg["boost_d"]))
                if _m != 1.0:
                    alloc = min(cash, alloc * _m)
            shares = math.floor(alloc / (fill * (1 + BUY_FEE)) / 100) * 100
            # ★ P2-I（2026-10-01）：**容量约束** —— 单笔名义金额不得超过
            #   当日成交额 × capacity_pct。tushare daily.amount 单位是**千元**，
            #   故成交额（元）= amount × 1000。
            #   默认 None = 不钳制（只为量化容量上界，不改变主口径数字）。
            day_amt_yuan = float(row.get("amount") or 0) * 1000.0
            if cfg.get("capacity_pct") and day_amt_yuan > 0:
                cap_notional = day_amt_yuan * float(cfg["capacity_pct"])
                cap_shares = math.floor(cap_notional / (fill * (1 + BUY_FEE)) / 100) * 100
                if cap_shares < shares:
                    rej["capacity_clipped"] += 1
                    shares = cap_shares
            if shares <= 0:
                rej["no_cash"] += 1
                continue
            rej["notional_sum"] = rej.get("notional_sum", 0.0) + shares * fill
            rej["notional_n"] = rej.get("notional_n", 0) + 1
            cost = F.buy_cash(shares * fill, od["code"])
            if cost > cash:
                shares = math.floor(cash / (fill * (1 + BUY_FEE)) / 100) * 100
                cost = F.buy_cash(shares * fill, od["code"]) if shares > 0 else 0.0
            if shares <= 0:
                rej["no_cash"] += 1
                continue
            cash -= cost
            held.add(od["code"])
            n_fills += 1
            _new_today += 1
            if day_amt_yuan > 0:
                parts.append(shares * fill / day_amt_yuan)
            # ★ `anchor_to_fill`：止盈/止损**随实际成交价重锚**（= 成交后再挂止盈止损，
            #   真实交易里就是这么做的）。默认 False ⇒ 用计划里的绝对价位（逐位一致）。
            #   跳空低开时计划价位基于 `entry_ref`，而实际成交价低得多 ⇒
            #   单笔真实风险/收益距离被放大；重锚相当于把「6×ATR」重新对齐到成交价。
            st_px, tp_px = od["stop"], od["tp"]
            if cfg.get("anchor_to_fill") and od.get("stop", 0.0) > 0 and od.get("atr", 0.0) > 0:
                sm_ = (od.get("entry_mid", 0.0) - od["stop"]) / od["atr"]
                tm_ = (od["tp"] - od.get("entry_mid", 0.0)) / od["atr"]
                st_px = round(fill - sm_ * od["atr"], 2) if sm_ > 0 else od["stop"]
                tp_px = round(fill + tm_ * od["atr"], 2) if tm_ > 0 else od["tp"]
            # ★★ 2026-11-02（用户口径）：固定百分比止盈 / 不设止损。
            #   `tp_fill_pct` 以**实际成交价**为基准（不是计划里的 entry_ref），
            #   与「开盘价买入后挂 +4%」的真实操作一致。
            #   `no_stop` 把止损置 0（falsy）⇒ 出场只剩固定止盈与 max_hold 兜底，
            #   用来量化"不设止损"到底会付出多少回撤代价。
            if cfg.get("tp_fill_pct"):
                tp_px = round(fill * (1.0 + float(cfg["tp_fill_pct"])), 2)
            if cfg.get("no_stop"):
                st_px = 0.0
            # ★ 2026-11-04（研究加速）：**运行时 ATR 几何** —— 用开仓价 + k×ATR 现场算止盈/止损，
            #   而不是用 plan 里烘焙好的 tp/stop。这样**同一份 plan 可服务多个几何**，
            #   几何扫参不必每次重建 plan（原来一个几何 40s，现在一次加载后可跑数十个）。
            #   ⚠️ 与 plan 几何**不完全等价**：plan 的 tp 还受技术位/涨幅分档约束，
            #   故换算结果只能用于**相对比较**，绝对值以 plan 几何为准。
            if cfg.get("rt_tp_atr") and od.get("atr"):
                tp_px = round(fill + float(cfg["rt_tp_atr"]) * float(od["atr"]), 2)
            if cfg.get("rt_stop_atr") and od.get("atr"):
                st_px = round(max(fill - float(cfg["rt_stop_atr"]) * float(od["atr"]), 0.01), 2)
            elif cfg.get("rt_no_stop"):
                st_px = 0.0
            # ★ 2026-10-28：N 回马枪命中 ⇒ 用**更短**的持有期（该形态最优为 20 日）
            _hold = cfg["max_hold"]
            if cfg.get("shape_hold"):
                _hh = hist.get(od["code"])
                _p = bisect.bisect_left(_hh["idx"], k) if _hh else -1
                if (_hh and 0 <= _p < len(_hh["idx"]) and _hh["idx"][_p] == k
                        and _is_n_shape(_hh, _p)):
                    _hold = int(cfg["shape_hold"])
            # ★ 2026-11-04（波动分档）：vol20 ≥ 阈值的票 ⇒ 短持有 + 固定止盈。
            #   与「统一缩短 max_hold」不同（那个已证伪：30日 −56pp / 60日 −22pp），
            #   这里只对**高波动子集**缩短，低波动仍走 120 日长持。
            if cfg.get("vol_hold"):
                _hv = hist.get(od["code"])
                _hp = bisect.bisect_left(_hv["idx"], k) if _hv else -1
                if _hv and 0 <= _hp < len(_hv["idx"]) and _hv["idx"][_hp] == k:
                    _cl = _hv["c"][max(0, _hp - 20):_hp + 1]
                    _lr = [math.log(_cl[i] / _cl[i - 1])
                           for i in range(1, len(_cl)) if _cl[i - 1] > 0]
                    if len(_lr) >= 20:
                        _mu = sum(_lr) / len(_lr)
                        _sd = (sum((x - _mu) ** 2 for x in _lr) / len(_lr)) ** 0.5
                        if _sd * math.sqrt(252.0) >= float(cfg.get("vol_th") or 0.45):
                            _hold = int(cfg["vol_hold"])
                            if cfg.get("vol_tp_pct"):
                                tp_px = round(fill * (1.0 + float(cfg["vol_tp_pct"])), 2)
            _pos = {"code": od["code"], "theme": od["theme"],
                    "shares": shares, "cost": cost, "entry_px": fill,
                    "entry_idx": k, "stop": st_px, "tp": tp_px,
                    "exit_idx": k + _hold,
                    # ★ 2026-10-27 P3 移动止损：记录 ATR 与持仓期最高价
                    "atr": od.get("atr", 0.0), "highest": fill}
            if rd:
                _pos.update({
                    "buy_low": od.get("buy_low"), "buy_high": od.get("buy_high"),
                    "entry_open": row["open"], "entry_low": row["low"],
                    "entry_penetrated": bool(od.get("buy_low") and row["open"] > 0
                                             and row["open"] < od["buy_low"]),
                })
            positions.append(_pos)
        pending = still_p

        # ---------- 3) 估值 ----------
        equity = cash + sum(p["shares"] * (q.get(p["code"], {}).get("close")
                                           or p["entry_px"]) for p in positions)
        equity_curve.append(equity)

        # ---------- 4) 下新单（执行前一日信号）----------
        if regime.get(d, "unknown") not in cfg["allowed_regimes"]:
            continue
        nxt = k + 1
        if nxt >= len(days):
            continue
        for od in plan.get(k, []):
            if od["code"] in held or any(x["code"] == od["code"] for x in pending):
                continue
            pending.append({**od, "expire_idx": nxt + ORDER_TTL - 1})

    final = equity_curve[-1] if equity_curve else cfg["init_cash"]
    rets = [t["ret"] * 100 for t in trades]
    by_reason = defaultdict(int)
    for t in trades:
        by_reason[t["reason"]] += 1
    geo = 1.0
    for x in rets:
        geo *= (1 + x / 100)
    geo = (geo ** (1 / len(rets)) - 1) * 100 if rets and geo > 0 else 0.0
    peak, mdd = cfg["init_cash"], 0.0
    for e in equity_curve:
        peak = max(peak, e)
        mdd = max(mdd, (peak - e) / peak * 100 if peak else 0)
    yrs = len(days) / 244.0
    res = {
        "final_equity": round(final, 2),
        "total_return_pct": round((final / cfg["init_cash"] - 1) * 100, 2),
        "cagr_pct": round(((final / cfg["init_cash"]) ** (1 / yrs) - 1) * 100, 2) if yrs > 0 and final > 0 else -100.0,
        "max_drawdown_pct": round(mdd, 2),
        "n_trades": len(trades),
        "trades_per_year": round(len(trades) / yrs, 1) if yrs else 0,
        "trade_mean_pct": round(statistics.mean(rets), 3) if rets else 0.0,
        "trade_geo_pct": round(geo, 3),
        "trade_median_pct": round(statistics.median(rets), 3) if rets else 0.0,
        "trade_win_pct": round(100 * sum(1 for x in rets if x > 0) / len(rets), 1) if rets else 0.0,
        "hold_mean_days": round(statistics.mean([t["hold"] for t in trades]), 1) if trades else 0.0,
        "by_reason": dict(by_reason),
        "rejects": dict(rej),
        "participation": _part_stats(parts),
        "n_fills": n_fills,
        # ★ 穿透成交占比（不改变成交，只度量买区几何对跳空的覆盖能力）
        "penetration": {
            "n_penetrated_fills": rej.get("fill_penetrated", 0),
            "n_fills": n_fills,
            "pct": (round(100.0 * rej.get("fill_penetrated", 0) / n_fills, 2)
                    if n_fills else 0.0),
        },
        "equity_curve": [round(x, 2) for x in equity_curve],
        "health_trim_days": n_health_trim,
        "dates": list(days),
    }
    # ★ 2026-11-03 策略健康监控：**月度权益采样**（约 23 个点）。
    #   目的：让 `strategy_health.py` 能算「滚动 12 个月年化」而不必保留全曲线
    #   （slim 产物会删 equity_curve），也不必靠 mtime 猜"最新回测"。
    _eq_month: list[list] = []
    for _k, _d in enumerate(days):
        _nxt = days[_k + 1] if _k + 1 < len(days) else None
        if _nxt is None or str(_d)[:6] != str(_nxt)[:6]:
            if _k < len(equity_curve):
                _eq_month.append([str(_d), round(equity_curve[_k], 2)])
    res["equity_monthly"] = _eq_month
    if rd:                       # 仅在显式要求时附带逐笔明细（默认不返回，行为不变）
        res["trades"] = trades
    return res


def _part_stats(parts: list[float]) -> dict:
    """参与率分布（P2-I）。参与率 = 单笔名义金额 / 当日成交额。

    ★ 这是**策略容量的直接度量**：若中位参与率是 p，则想再放大 k 倍资金、
      仍把参与率压在 1% 以内，容量上界 ≈ 当前本金 × (0.01 / p)。
      比「拍一个金额上限」诚实得多。
    """
    if not parts:
        return {"n": 0}
    s = sorted(parts)

    def q(f):
        i = min(len(s) - 1, max(0, int(round(f * (len(s) - 1)))))
        return s[i]

    return {"n": len(s),
            "p50_pct": round(q(0.50) * 100, 4),
            "p90_pct": round(q(0.90) * 100, 4),
            "p99_pct": round(q(0.99) * 100, 4),
            "max_pct": round(s[-1] * 100, 4),
            "mean_pct": round(statistics.mean(s) * 100, 4)}


def default_cfgs() -> list[dict]:
    base = {"source": "B2", "per_theme": 3, "allowed_regimes": ("up", "down", "range", "unknown"),
            "max_hold": MAX_HOLD, "init_cash": INIT_CASH}
    out = []
    for n in (5, 10, 20, 50):
        out.append(dict(base, max_pos=n, label=f"仓{n}·全环境"))
    for n in (5, 10, 20, 50):
        out.append(dict(base, max_pos=n, allowed_regimes=("up", "range"),
                        label=f"仓{n}·仅up+range"))
    out.append(dict(base, max_pos=20, per_theme=1, label="仓20·每题材1只"))
    out.append(dict(base, max_pos=20, per_theme=2, allowed_regimes=("up", "range"),
                    label="仓20·每题材2只·up+range"))
    return out


# ============================================================ 离场几何扫参
# ★ 为什么需要这个入口：2026-09-30 的离场几何标定（README 2.8）最初是用一个临时脚本跑的，
#   结果写进了文档但**代码没留下** ⇒ 数字不可复现。审计陷阱 130/132 的同类问题。
#   这里把扫参固化成正式入口，并复用 `plan_g_<tp>_<stop>_pt<n>.pkl` 分几何缓存。
#
# ★★ 读结果时必须同时看 `plan_per_theme`：同一几何在「挂单池 1 只/题材」与
#   「3 只/题材」下结论会**互相翻转**（tp6/stop6·120日：+87.20% ↔ +16.59%）。
#   所以 `--sweep` 默认池 = `--per-theme`，而 `--plan-per-theme` 可以单独指定、
#   产物文件名会自动带上池大小，避免两组结果互相覆盖。
#
# 格式：(止盈 ATR 倍数, 止损 ATR 倍数 | None=不设止损, 最长持有交易日)
GEOMS: list[tuple] = [
    (1.8, 4.0, 120),        # 旧线上止盈 1.8（对照）
    (1.8, 0, 120),          # 旧止盈 + **真·不设止损**（0 才是不设；None 会回退 LIVE_STOP）
    (2.5, 2.5, 120),
    (3.5, 4.0, 120),
    (4.5, 5.0, 120),
    (6.0, 4.0, 120),
    (6.0, 6.0, 120),        # 旧口径 6×ATR —— **仅作对照**，2026-10-18 起线上已不是这个
    (6.0, LIVE_STOP, 120),  # ★ 线上定稿（与 levels.STOP_ATR_MULT 同源）
    (6.0, LIVE_STOP, 60),
    (6.0, LIVE_STOP, 30),
    (6.0, LIVE_STOP, 250),
    (8.0, 8.0, 120),
]


def _geom_label(tp: float, stop: float | None, mh: int) -> str:
    return f"tp{tp:g}/stop{'无' if not stop else f'{stop:g}'}·{mh}日"


def sweep_cfgs(tp: float, stop: float | None, max_hold: int,
               max_pos: int = 20, per_theme: int = 1,
               regimes: tuple = ("up", "down", "range", "unknown"),
               trail_atr: float | None = None,
               margin_boost: bool = False,
               boost_a: float = 1.5, boost_d: float = 0.5,
               shape_hold: int | None = None,
               n_add: bool = False,
               record_detail: bool = False,
               cut_loser_days: int | None = None) -> list[dict]:
    """同一个离场几何下，要跑的资金约束配置（默认单个）。"""
    lbl = _geom_label(tp, stop, max_hold)
    if len(regimes) == 2:
        lbl += "·up+range"
    if trail_atr:
        lbl += f"·trail{trail_atr:g}ATR"
    if margin_boost:
        lbl += f"·两融仓{boost_a:g}/{boost_d:g}"
    if shape_hold:
        lbl += f"·N回马枪持{shape_hold}d"
    if n_add:
        lbl += "·N加仓"
    if _VOL_HOLD:
        lbl += f"·高波动持{_VOL_HOLD}d/tp{_VOL_TP_PCT:g}"
    return [{"source": "B2", "max_pos": max_pos, "per_theme": per_theme,
             "allowed_regimes": tuple(regimes), "max_hold": max_hold,
             "init_cash": INIT_CASH, "trail_atr": trail_atr,
             "margin_boost": margin_boost, "boost_a": boost_a, "boost_d": boost_d,
             "shape_hold": shape_hold, "n_add": n_add,
             "vol_hold": (_VOL_HOLD or None), "vol_tp_pct": (_VOL_TP_PCT or None),
             "vol_th": _VOL_TH,
             "record_detail": record_detail,
             "cut_loser_days": cut_loser_days, "label": lbl}]


def run_sweep(start="20240101", end=None, min_limit=3, max_themes=40,
              geoms=None, per_theme=1, max_pos=20,
              regimes=("up", "down", "range", "unknown"),
              plan_per_theme: int | None = None,
              selector_mode: str = SEL.SELECTOR_RANDOM,
              seeds: int = 1,
              tp_pct: float | None = None,
              min_amt_ratio: float | None = None,
              min_theme_hhi: float | None = None,
              fund_priority: bool = False,
              zone: dict | None = None,
              trail_atr: float | None = None,
              margin_filter: float | None = None,
              margin_boost: bool = False,
              boost_a: float = 1.5, boost_d: float = 0.5,
              shape_boost: bool = False,
              shape_and: bool = False,
              shape_hold: int | None = None,
              n_add: bool = False,
              max_theme_streak: int | None = None,
              record_detail: bool = False,
              cut_loser_days: int | None = None,
              entry_mode: str = "zone",
              tp_fill_pct: float | None = None,
              no_stop: bool = False,
              tier_policy: bool = False,
              tier_only_defend: bool = False,
              fund_gate: bool = False,
              pe_gate: float = 50.0,
              health_scale: bool = False,
              health_win: int = 252,
              health_tiers: str | None = None,
              max_new_per_day: int = 0,
              universe: str = "theme") -> dict:
    """对每个离场几何各跑一次组合模拟。数据只加载一次，plan 按几何缓存。

    ★ 注意 `per_theme` 与 `plan_per_theme` 是**两个不同的参数**，同名会误用：
      - `plan_per_theme`：**造计划时**每个题材每天留几只候选（决定挂单池大小）
      - `per_theme`     ：**组合里**同一题材最多同时持有几只
      实测（tp6/stop6·60日，仓位20，均只允许同题材持 1 只）：
        挂单池 1 只/题材 → +31.54%；挂单池 3 只/题材 → +59.63%。
      同一份信号、同一套离场规则，只因候选池大小不同就差 28pp ——
      所以扫参结果必须连同这个口径一起报告，否则无法比对。
      默认 `plan_per_theme = per_theme`（与 sweep 的历史口径一致）。
    """
    if plan_per_theme is None:
        plan_per_theme = per_theme
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    if universe == "industry":
        # ★ 去前视版：用行业替代题材成分股（ths_member 无历史快照）
        th_members = PF.load_industries(pro)
    else:
        th_members = (PF.load_ths_full(pro, "ths_narrow_*.pkl") if universe == "ths_narrow"
                  else PF.load_ths_full(pro) if universe == "ths_full"
                  else PF.load_multidim(pro) if universe == "multidim"
                  else PF.load_industries(pro) if universe == "industry"
                  else PF.load_themes_cached(pro, max_themes,
                        segs=("885", "886"), min_m=20, max_m=70, tag="fine")
                       if universe == "ths_fine"
                  else PF.load_themes_cached(pro, max_themes))
    idx_close = PF.load_index(pro, start, end)
    regime = TX.market_regime(pro, days)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    print(f"[geom] 载入 {len(days)} 日 / {len(th_members)} 板块 / "
          f"{len(set().union(*th_members.values()))} 只成分股 "
          f"（挂单池 {plan_per_theme} 只/题材 · 取票 {selector_mode}）", file=sys.stderr)

    # ★ 2026-11-03 基本面门闸：面板只加载一次（约 25MB 矩阵 + 财务字典）
    if fund_gate:
        _load_fund_panels()
        print(f"[fund] 门闸开启：PE 分位 < {pe_gate:g} 且 ROE/净利/现金流达标 才成交",
              file=sys.stderr)

    # ★ 2026-11-02 `--tier-policy`：逐日档位只算一次，simulate 按天取用
    _tiers = (build_tier_series(days, lims, only_defend=tier_only_defend)
              if (tier_policy or tier_only_defend) else None)
    if _tiers:
        from collections import Counter
        _c = Counter(t for t, _, _ in _tiers)
        print(f"[tier] 档位分布：进攻 {_c['attack']} / 中性 {_c['neutral']} / 防守 {_c['defend']}"
              f"（共 {len(_tiers)} 天）→ 对应持仓 20/14/10、总仓 100/70/50%",
              file=sys.stderr)

    # ★ 2026-10-20：`--seeds N` ⇒ 用 N 个带盐随机实现取代单一实现。
    #   动机：取票是**确定性**抽样，单次结果 = 一个实现的运气。
    #   实测同一配置 20 个实现为 +4.9%~+54.4%（中位 +30.4%），
    #   而固定实现给 +87.0% ⇒ 单点数字不足以比较任何两个配置。
    if seeds > 1 and selector_mode != SEL.SELECTOR_RANDOM:
        # ★ 确定性 selector（calm / chips / prune / volatile）**没有随机实现**，
        #   重复跑 N 次结果完全相同。此前 `--seeds N` 会**静默把 selector 换成
        #   盐化随机**（modes 整体替换）⇒ 用户以为测了 chips，其实测的是随机。
        #   这里改为：忽略 seeds，只跑一次，并在 stderr 明确告知。
        print(f"[geom] ⚠ --seeds {seeds} 对确定性 selector「{selector_mode}」无意义"
              f" ⇒ 只跑 1 次（要对比随机分布，另跑 --selector "
              f"{SEL.SELECTOR_RANDOM} --seeds {seeds}）", file=sys.stderr)
        seeds = 1
    modes = ([selector_mode] if seeds <= 1
             else [f"salt:sd{s:02d}" for s in range(seeds)])
    results = []
    for tp, stop, mh in (geoms or GEOMS):
      for si, sel in enumerate(modes):
        plan = build_plans(days, mkt, lims, th_members, hist, plan_per_theme,
                           min_limit, tp_mult=tp, stop_mult=stop,
                           selector_mode=sel, tp_pct=tp_pct,
                           min_amt_ratio=min_amt_ratio, amt_ratio=_AMT_RATIO,
                           min_theme_hhi=min_theme_hhi, theme_hhi=_THEME_HHI,
                           fund_priority=fund_priority, zone=zone,
                           max_theme_streak=max_theme_streak,
                           margin_filter=margin_filter,
                           shape_boost=shape_boost, shape_and=shape_and)
        for cfg in sweep_cfgs(tp, stop, mh, max_pos, per_theme, regimes,
                              trail_atr=trail_atr, margin_boost=margin_boost,
                              boost_a=boost_a, boost_d=boost_d, shape_hold=shape_hold,
                              n_add=n_add, record_detail=record_detail,
                              cut_loser_days=cut_loser_days):
            # ★ 2026-11-02 用户口径注入（默认全部关闭 ⇒ 既有结果逐位不变）
            if entry_mode == "open":
                cfg["entry_at_open"] = True
            if tp_fill_pct:
                cfg["tp_fill_pct"] = float(tp_fill_pct)
            if no_stop:
                cfg["no_stop"] = True
            if _tiers:
                cfg["_tiers"] = _tiers
            if fund_gate:
                cfg["fund_gate"] = True
                cfg["pe_gate"] = float(pe_gate)
            if health_scale:
                cfg["health_scale"] = True
                cfg["health_win"] = int(health_win)
                if health_tiers:
                    cfg["health_tiers"] = _parse_tiers(health_tiers)
            if max_new_per_day:
                cfg["max_new_per_day"] = int(max_new_per_day)
            r = simulate(cfg, days, mkt, hist, plan, regime)
            r["label"] = cfg["label"]
            r["seed"] = si
            r["selector"] = sel
            r["cfg"] = {k: (list(v) if isinstance(v, tuple) else v)
                        for k, v in cfg.items() if k != "label"}
            r["geom"] = {"tp_mult": tp, "stop_mult": stop, "max_hold": mh}
            r["plan_orders"] = sum(len(v) for v in plan.values())
            results.append(r)
            # ★ 2026-10-21：补 **胜率** 与 **CAGR** —— 用户问「胜率和收益率」时
            #   这两个是必答项，此前只在 JSON 里、不打印。
            print("[geom] %-24s 收益%+8.2f%% CAGR%+6.2f%% 回撤%6.2f%% "
                  "交易%5d 胜率%5.1f%% 单笔均%+6.3f%% 几何%+6.3f%% "
                  "中位%+7.3f%% 均持%5.1f日"
                  % (cfg["label"], r["total_return_pct"], r.get("cagr_pct") or 0,
                     r["max_drawdown_pct"], r["n_trades"],
                     r.get("trade_win_pct") or 0, r["trade_mean_pct"],
                     r.get("trade_geo_pct") or 0, r["trade_median_pct"],
                     r["hold_mean_days"]), file=sys.stderr)

    bench = 0.0
    bench_mdd = 0.0
    if idx_close:
        ds = [d for d in days if d in idx_close]
        if ds:
            bench = (idx_close[ds[-1]] / idx_close[ds[0]] - 1) * 100
            # ★ 2026-10-01（P1-3）：基准的最大回撤也落盘 —— 报告里原先**硬编码** 14.73%，
            #   口径一变就变成假数字。基准回撤是「策略回撤是不是指数的近两倍」的判据，
            #   必须与策略回撤同源现算。
            bench_mdd = _bh_mdd([idx_close[d] for d in ds])
    # 等权买入持有全部题材成分股（公平基准）
    eq_ret = 0.0
    first, last = days[0], days[-1]
    codes = sorted(set().union(*th_members.values()))
    rets = []
    for c in codes:
        a = (mkt.get(first) or {}).get(c)
        b = (mkt.get(last) or {}).get(c)
        if a and b and a["close"] > 0:
            rets.append(b["close"] / a["close"] - 1)
    if rets:
        eq_ret = statistics.mean(rets) * 100
    return {"window": {"start": days[0], "end": days[-1], "days": len(days),
                       "min_limit": min_limit, "themes": len(th_members),
                       "order_ttl": ORDER_TTL, "exit_mode": EXIT_MODE,
                       "sweep_target": {"max_pos": max_pos, "per_theme": per_theme,
                                        "plan_per_theme": plan_per_theme,
                                        "regimes": list(regimes)}},
            "benchmark_index_pct": round(bench, 2),
            "benchmark_index_mdd_pct": round(bench_mdd, 2),
            "benchmark_equal_weight_pct": round(eq_ret, 2),
            "n_bench_codes": len(rets),
            "results": results,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def run(start="20240101", end=None, min_limit=3, max_themes=40,
        per_theme=3, cfgs=None, universe: str = "theme",
        top_themes: int = 0) -> dict:
    # ★ end 默认 None ⇒ 取最近已完成交易日（纪律 13）；不再静默沿用固定历史日。
    end, _src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = (PF.load_ths_full(pro, "ths_narrow_*.pkl") if universe == "ths_narrow"
                  else PF.load_ths_full(pro) if universe == "ths_full"
                  else PF.load_multidim(pro) if universe == "multidim"
                  else PF.load_industries(pro) if universe == "industry"
                  else PF.load_themes_cached(pro, max_themes,
                        segs=("885", "886"), min_m=20, max_m=70, tag="fine")
                       if universe == "ths_fine"
                  else PF.load_themes_cached(pro, max_themes))
    idx_close = PF.load_index(pro, start, end)
    regime = TX.market_regime(pro, days)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    plan = build_plans(days, mkt, lims, th_members, hist, per_theme, min_limit,
                       top_themes=top_themes)

    cfgs = cfgs or default_cfgs()
    results = []
    for cfg in cfgs:
        r = simulate(cfg, days, mkt, hist, plan, regime)
        r["label"] = cfg["label"]
        r["cfg"] = {k: (list(v) if isinstance(v, tuple) else v)
                    for k, v in cfg.items() if k != "label"}
        results.append(r)
        print("[pf2] %-22s 期末%9.0f 收益%+8.2f%% 回撤%6.2f%% 交易%5d 单笔均%+6.3f%% 几何%+6.3f%% 胜率%5.1f%%"
              % (cfg["label"], r["final_equity"], r["total_return_pct"],
                 r["max_drawdown_pct"], r["n_trades"], r["trade_mean_pct"],
                 r["trade_geo_pct"], r["trade_win_pct"]), file=sys.stderr)

    bench = 0.0
    if idx_close:
        ds = [d for d in days if d in idx_close]
        if ds:
            bench = (idx_close[ds[-1]] / idx_close[ds[0]] - 1) * 100
    return {"window": {"start": days[0], "end": days[-1], "days": len(days),
                       "min_limit": min_limit, "themes": len(th_members),
                       "order_ttl": ORDER_TTL, "exit_mode": EXIT_MODE,
                       "plan_orders": sum(len(v) for v in plan.values())},
            "benchmark_buy_hold_pct": round(bench, 2),
            "results": results,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--out", default=None)
    ap.add_argument("--sweep", action="store_true",
                    help="离场几何扫参模式（复现 README 2.8 的标定表）")
    ap.add_argument("--geom", action="append", default=None,
                    help="自定义几何，格式 tp:stop:maxhold（stop 用 none 表示不设止损）；"
                         "可重复。给了 --geom 则隐含 --sweep")
    ap.add_argument("--max-pos", type=int, default=20, help="扫参模式的并发持仓上限")
    ap.add_argument("--per-theme", type=int, default=1, help="扫参模式的每题材**持仓**上限")
    ap.add_argument("--plan-per-theme", type=int, default=None,
                    help="扫参模式的**挂单池**大小（造计划时每题材每天留几只候选）；"
                         "默认等于 --per-theme。它只决定可选标的有多少，与持仓上限无关，"
                         "但实测对结果影响很大（1 只/题材 vs 3 只/题材差 28pp）")
    ap.add_argument("--regimes", default="all",
                    help="扫参模式的环境开关：all 或 up,range")
    ap.add_argument("--selector", default=SEL.SELECTOR_RANDOM,
                    help="题材内取票方式：stable_sample（确定性随机，原口径）、"
                         "calm（低波动+贴近MA20）、volatile/prune（诊断）、"
                         "salt:<n>（带盐随机，用于测量抽样离散度）")
    ap.add_argument("--tag", default="", help="产物文件名的后缀（用于区分口径）")
    ap.add_argument("--min-theme-hhi", type=float, default=None,
                    help="题材结构性排除闸门：成分股行业集中度 HHI 低于此值则该题材不开仓。"
                         "实测 HHI<0.10 均值 −0.01%%/胜率 42.2%%（中档 0.10~0.25 为 +1.24%%/45.9%%）")
    ap.add_argument("--min-limit", type=int, default=3,
                    help="题材启动门槛：当日该题材涨停家数下限（默认 3，2026-09 定稿。"
                         "★ 2026-10-22 由用户要求做扫描检验，此前从未被单独验证过）")
    ap.add_argument("--min-amt-ratio", type=float, default=None,
                    help="流动性闸门：信号日全市场量能比(20日均额/250日均额)低于此值则不开仓。"
                         "不传=不设闸门（与原口径逐位一致）")
    ap.add_argument("--tp-pct", type=float, default=None,
                    help="固定百分比止盈（如 0.30 = +30%%），替代 N×ATR。"
                         "用于把「ATR 归一化」与「止盈幅度」两个效应分离")
    # ★ 2026-11-02 用户口径三件套（默认全部关闭 ⇒ 既有结果逐位不变）
    ap.add_argument("--entry", choices=("zone", "open"), default="zone",
                    help="入场口径：zone=回踩买区上沿挂单（线上口径，默认）；"
                         "open=次日**开盘价**无条件成交（用户实际执行方式，不看买区）")
    ap.add_argument("--tp-fill-pct", type=float, default=None,
                    help="按**实际成交价**的固定百分比止盈（如 0.04 = +4%%），"
                         "优先级高于 ATR 倍数与 --tp-pct")
    ap.add_argument("--no-stop", action="store_true",
                    help="不设止损：只靠固定止盈 + max_hold 兜底（用于量化'不止损'的代价）")
    ap.add_argument("--health-scale", action="store_true",
                    help="★ 健康度定仓：按策略**自身**过去 252 日收益决定持仓上限"
                         "（≥15%%→20 / 10~15%%→12 / 0~10%%→6 / <0→暂停开新仓）。"
                         "与 --tier-policy（按大盘档位）不同，这是净值反馈。默认关闭。")
    ap.add_argument("--mark-baseline", action="store_true",
                    help="★ 把本次产物登记为**策略健康监控的基准**（data/backtest/LAST_RUN.json）。"
                         "只有全窗口、定稿几何的跑动才该加这个开关 —— "
                         "IS/OOS 子窗口或扫参变体加它会让监控读到局部窗口，口径失真。")
    ap.add_argument("--max-new-per-day", type=int, default=0,
                    help="每个交易日最多新开 N 个仓（默认 0 = 不限）。"
                         "N=1 即「每天只买首选 1 只」的集中口径，用于与分散口径对照。")
    ap.add_argument("--health-win", type=int, default=252,
                    help="健康度定仓的回看交易日数（默认 252 ≈ 1 年）")
    ap.add_argument("--health-tiers", default=None,
                    help='覆盖分档，格式 "阈值:仓位,阈值:仓位"，如 "20:20,10:12,0:6,-99:0"'
                         "（-99 表示兜底档）。用于敏感性扫描。")
    ap.add_argument("--fund-gate", action="store_true",
                    help="★ 基本面门闸：成交前判四条件（PE 三年分位 + ROE/净利/现金流）。"
                         "需先跑 scripts/build_fund_panel.py 构建面板。默认关闭。")
    ap.add_argument("--pe-gate", type=float, default=50.0,
                    help="PE 三年分位阈值（默认 50，即分位 <50%% 才买）")
    ap.add_argument("--tier-only-defend", action="store_true",
                    help="★ 档位只保留 defend（空头排列/长假/指数缺失），取消 neutral 的"
                         "14 仓/70%% 压制。隐含启用 --tier-policy。")
    ap.add_argument("--tier-policy", action="store_true",
                    help="★ 启用线上环境档位（attack/neutral/defend → 持仓 20/14/10、总仓 100/70/50%%）。"
                         "判档规则复刻 scripts/build_playbook.env_gate（指数空头排列 / 长假 / "
                         "最高板≥6 / 涨停家数环比减少），指数取一次 index_daily 落缓存。"
                         "默认关闭 ⇒ 固定 cfg.max_pos、满仓上限，既有结果逐位不变。")
    ap.add_argument("--top-themes", type=int, default=0,
                    help="每日只取热度最高的 N 个活跃标签（0=不限制）")
    ap.add_argument("--cut-loser-days", type=int, default=None,
                    help="持有 N 天后若仍浮亏 ⇒ 提前平仓（只砍亏损票，盈利票仍走 max_hold）。")
    ap.add_argument("--record-detail", action="store_true",
                    help="记录每笔交易明细（含 entry_date/exit_date），供分年/IS-OOS 切片分析。")
    ap.add_argument("--max-theme-streak", type=int, default=None,
                    help="排除「连续启动天数 > N」的题材（题材层过滤，不覆盖 small 选票）。"
                         "实测首次 +0.53%% / 连续3日+ −0.58%%（20日），t=+7.2。建议 2。")
    ap.add_argument("--n-add", action="store_true",
                    help="持仓期间出现 N 回马枪 ⇒ 加一笔等额仓（每票只加一次）。不改选票。")
    ap.add_argument("--shape-hold", type=int, default=None,
                    help="N回马枪命中的票改用该持有期（如 20）。其余票仍用 max_hold。不改选票。")
    ap.add_argument("--vol-hold", type=int, default=0,
                    help="高波动档最长持有（日）；配合 --vol-tp-pct 使用，0=关闭")
    ap.add_argument("--vol-tp-pct", type=float, default=0.0,
                    help="高波动档固定止盈（如 0.08）；0=沿用 ATR 几何")
    ap.add_argument("--vol-th", type=float, default=0.45,
                    help="高波动判定阈值（年化波动，默认 0.45=研究里 OOS 三分位边界）")
    ap.add_argument("--lhb-exclude", type=int, default=0,
                    help="剔除近 N 日上过龙虎榜的候选（0=关闭）。LLM 因子 lhb_recent 的反向用法")
    ap.add_argument("--no-recent-limit3", action="store_true",
                    help="剔除「近3日有涨停」的候选（真实域实测 20日 OOS -0.37pp，剔除后 +0.152pp）")
    ap.add_argument("--shape-and", action="store_true",
                    help="交集：要求命中「放量→缩量→再放量」才选（硬 AND，交易数会大减）。")
    ap.add_argument("--shape-boost", action="store_true",
                    help="方案A：同题材内「放量→缩量→再放量」形态命中者优先占坑（不硬过滤）。")
    ap.add_argument("--margin-boost", action="store_true",
                    help="两融档位→仓位系数：强去杠杆(A) 加仓、加杠杆(D) 减仓（不改选票）。")
    ap.add_argument("--boost-a", type=float, default=1.5, help="A 档仓位系数（默认 1.5）")
    ap.add_argument("--boost-d", type=float, default=0.5, help="D 档仓位系数（默认 0.5）")
    ap.add_argument("--margin-filter", type=float, default=None,
                    help="排除「融资余额 20 日变化 > 该值」的票（如 0.05 = 排除加杠杆 >5%%）。"
                         "依据：D 档（加杠杆）三个窗口均最差。需 data/margin/margin.pkl。")
    ap.add_argument("--trail-atr", type=float, default=None,
                    help="P3 移动止损：涨幅>3%% 后止损线上移为「最高价 − 该倍数×ATR」，"
                         "回撤即离场（锁定利润）。None=关闭（与基线逐位一致）。")
    ap.add_argument("--zone-ref", type=float, default=None,
                    help="挂单价在买区内的相对位置：0=下沿 / 0.5=中点（默认）/ 1=上沿。"
                         "买区几何寻优已在 2026-10-01 做过 18 组（见 optimize_buy_zone.py），"
                         "当时中点最优；本参数用于在**当前几何**下复验。")
    ap.add_argument("--fund-priority", action="store_true",
                    help="方案A：同题材内「硬条件通过数」优先占坑（同层再用 selector）。"
                         "需 data/fund/npass.pkl（先跑 scripts/build_fund_snap.py）")
    ap.add_argument("--universe",
                    choices=["theme", "industry", "multidim", "ths_full",
                             "ths_narrow", "ths_fine"], default="theme",
                    help="★ theme=题材成分股（含前视）；industry=行业（去前视代理）")
    ap.add_argument("--seeds", type=int, default=1,
                    help="★ 重复抽样次数（默认 1 = 原行为）。>1 时对同一配置跑 N 个"
                         "带盐随机实现，输出分布而非单点 —— 用于判断"
                         "「两个配置的差异是否超出抽样噪声」。"
                         "2026-10-20 实测：定稿几何下 20 个实现为 +4.9%%~+54.4%%、"
                         "中位 +30.4%%，而固定实现 stable_sample 给 +87.0%%（4σ 离群）")
    a = ap.parse_args()
    global _NO_RECENT_LIMIT3
    _NO_RECENT_LIMIT3 = bool(a.no_recent_limit3)
    global _LHB_EXCLUDE
    _LHB_EXCLUDE = int(a.lhb_exclude or 0)
    global _VOL_HOLD, _VOL_TP_PCT, _VOL_TH
    _VOL_HOLD = int(a.vol_hold or 0)
    _VOL_TP_PCT = float(a.vol_tp_pct or 0.0)
    _VOL_TH = float(a.vol_th or 0.45)
    # ★ 流动性闸门：按需加载日度量能比；缺失则闸门失效（不阻断）
    global _AMT_RATIO
    if a.min_amt_ratio:
        _rp = CACHE_DIR / "amt_ratio_by_day.pkl"
        if _rp.exists():
            with _rp.open("rb") as _fh:
                _AMT_RATIO = pickle.load(_fh)
            print(f"[geom] 流动性闸门 min_amt_ratio={a.min_amt_ratio}，"
                  f"载入量能比 {len(_AMT_RATIO)} 天", file=sys.stderr)
        else:
            print(f"[geom] ⚠ 缺少 {_rp.name} ⇒ 流动性闸门未生效", file=sys.stderr)

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    a.end, _src = resolve_trade_date(a.end)

    geoms = []
    for g in (a.geom or []):
        parts = g.split(":")
        if len(parts) != 3:
            print(f"[geom] 无法解析 --geom {g}（应为 tp:stop:maxhold）", file=sys.stderr)
            return 2
        geoms.append((float(parts[0]),
                      None if parts[1].lower() in ("none", "0", "无") else float(parts[1]),
                      int(parts[2])))

    if a.sweep or geoms:
        regimes = (("up", "range") if a.regimes.strip() != "all"
                   else ("up", "down", "range", "unknown"))
        if a.min_theme_hhi:
            global _THEME_HHI
            _hp = CACHE_DIR / "theme_hhi.pkl"
            if _hp.exists():
                with _hp.open("rb") as _hf:
                    _THEME_HHI = pickle.load(_hf)
                print(f"[geom] HHI 闸门 {a.min_theme_hhi}，"
                      f"载入 {len(_THEME_HHI)} 个题材", file=sys.stderr)
            else:
                print(f"[geom] ⚠ 缺少 {_hp.name} ⇒ HHI 闸门未生效", file=sys.stderr)
        r = run_sweep(a.start, a.end, min_theme_hhi=a.min_theme_hhi, min_limit=a.min_limit,
                  universe=a.universe, geoms=geoms or None,
                      per_theme=a.per_theme, max_pos=a.max_pos, regimes=regimes,
                      plan_per_theme=a.plan_per_theme,
                      selector_mode=a.selector, seeds=a.seeds,
                      tp_pct=a.tp_pct, min_amt_ratio=a.min_amt_ratio,
                      fund_priority=a.fund_priority,
                      zone=({"zone_ref": a.zone_ref} if a.zone_ref is not None else None),
                      trail_atr=a.trail_atr, margin_filter=a.margin_filter,
                      margin_boost=a.margin_boost, boost_a=a.boost_a, boost_d=a.boost_d,
                      shape_boost=a.shape_boost, shape_and=a.shape_and,
                      shape_hold=a.shape_hold, n_add=a.n_add,
                      max_theme_streak=a.max_theme_streak,
                      record_detail=a.record_detail,
                      cut_loser_days=a.cut_loser_days,
                      entry_mode=a.entry, tp_fill_pct=a.tp_fill_pct,
                      no_stop=a.no_stop, tier_policy=a.tier_policy,
                      tier_only_defend=a.tier_only_defend,
                      fund_gate=a.fund_gate, pe_gate=a.pe_gate,
                      health_scale=a.health_scale, health_win=a.health_win,
                      health_tiers=a.health_tiers,
                      max_new_per_day=a.max_new_per_day)
        p = Path(a.out) if a.out else RESULT_DIR / (
            f"plangeom_{a.start}_{a.end}" +
            (f"_pt{a.plan_per_theme}" if a.plan_per_theme else "") +
            (f"_tpp{a.tp_pct:g}" if a.tp_pct else "") +
            (f"_{a.selector}" if a.selector != SEL.SELECTOR_RANDOM else "") +
            (a.tag or "") + ".json")
        slim = dict(r)
        slim["results"] = [{k: v for k, v in x.items() if k != "equity_curve"}
                           for x in r["results"]]
        # ★ 多种子：按 label 汇总分布（单点数字无法比较两个配置）
        if a.seeds > 1:
            by_lbl: dict[str, list[dict]] = {}
            for x in r["results"]:
                by_lbl.setdefault(x["label"], []).append(x)
            dist = {}
            print("\n" + "=" * 84)
            print(f"多种子分布（{a.seeds} 个实现 · 取票 = 盐化随机）")
            print("=" * 84)
            # ★ 2026-10-20（旧版 README §22.7 第 2 步）：**主指标 = 单笔均值**。
            #   组合收益由右尾主导，单次实现的标准差达 13.8pp；
            #   单笔均值的抽样 σ 只有约 1.0pp，信噪比高一个数量级。
            print(f"{'配置':<24}{'单笔均值':>10}{'单笔σ':>8}{'单笔中位':>10}"
                  f"{'收益中位':>10}{'收益均值':>10}{'收益σ':>8}"
                  f"{'收益min':>9}{'收益max':>9}")
            for lbl, xs in by_lbl.items():
                v = sorted(float(x["total_return_pct"]) for x in xs)
                def q(seq, f):
                    seq = sorted(seq)
                    k = (len(seq) - 1) * f
                    lo, hi = int(k), min(int(k) + 1, len(seq) - 1)
                    return seq[lo] + (seq[hi] - seq[lo]) * (k - lo)
                singles = [float(x.get("trade_mean_pct") or 0) for x in xs]
                d = {"n": len(v), "ret_min": round(v[0], 2),
                     "ret_p25": round(q(v, .25), 2), "ret_median": round(q(v, .5), 2),
                     "ret_p75": round(q(v, .75), 2), "ret_max": round(v[-1], 2),
                     "ret_mean": round(statistics.mean(v), 2),
                     "ret_sd": round(statistics.pstdev(v), 2),
                     # ★ 主指标
                     "single_mean": round(statistics.mean(singles), 3),
                     "single_sd": (round(statistics.pstdev(singles), 3)
                                   if len(singles) > 1 else 0.0),
                     "single_median": round(q(singles, .5), 3)}
                dist[lbl] = d
                print(f"{lbl:<24}{d['single_mean']:>10.3f}{d['single_sd']:>8.3f}"
                      f"{d['single_median']:>10.3f}{d['ret_median']:>10.2f}"
                      f"{d['ret_mean']:>10.2f}{d['ret_sd']:>8.2f}"
                      f"{d['ret_min']:>9.2f}{d['ret_max']:>9.2f}")
            slim["seed_distribution"] = dist
        p.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")
        # ★ 2026-11-03：只由**显式标记的基准跑**登记 LAST_RUN。
        #   教训（当天实测）：一开始每次都登记，结果跑完 IS 子窗口后 LAST_RUN 指向它，
        #   策略健康监控读到的"滚动年化"变成该子窗口的 +79.73%（截至 20250630）——
        #   一个**局部窗口冒充全窗口**，会让定仓建议直接失真。
        #   ⇒ 只有 `--mark-baseline` 的跑动才更新指针；其余（IS/OOS/扫参）一律不动。
        if a.mark_baseline:
            try:
                (RESULT_DIR / "LAST_RUN.json").write_text(
                    json.dumps({"path": str(p),
                                "window": [a.start, a.end],
                                "at": datetime.now().isoformat(timespec="seconds")},
                               ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"[geom] ✓ 已登记为基准跑（{a.start}~{a.end}）", file=sys.stderr)
            except OSError as e:
                print(f"[geom] ⚠ LAST_RUN 登记失败（{type(e).__name__}）："
                      f"策略健康监控将读不到这次回测", file=sys.stderr)
        else:
            print("[geom] （未加 --mark-baseline，不改动策略健康监控的基准指针）",
                  file=sys.stderr)
        print(f"\n[geom] → {p}", file=sys.stderr)
        return 0

    r = run(a.start, a.end, universe=a.universe, top_themes=a.top_themes)
    p = Path(a.out) if a.out else RESULT_DIR / f"planpf_{a.start}_{a.end}.json"
    slim = dict(r)
    slim["results"] = [{k: v for k, v in x.items() if k != "equity_curve"} for x in r["results"]]
    p.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in slim.items() if k != "results"}, ensure_ascii=False, indent=2))
    print(f"\n[planpf] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
