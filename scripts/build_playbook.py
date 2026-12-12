#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交易计划书生成器 —— 把「研究结论」变成「照着下单的清单」。

为什么单独有这个脚本
--------------------
此前所有交付都是**相对性研究结论**（"低吸优于追涨""宽波段优于窄波段"），
无法直接执行。本脚本产出的是**动作清单**：

  今天买不买 / 买哪几只 / 在什么价位挂单 / 止损止盈在哪 / 每只买多少钱 /
  总仓位上限多少 / 触发什么条件就不买

组成
----
1. **环境闸门**：由 `market_regime`（上证 vs MA20 及其斜率）+ 涨停梯队 +
   休市天数算出「最多并发持仓数」与「总仓位上限」。规则是**政策**（写死在
   ENV_POLICY），不是拟合参数 —— 所以它不会随样本变化。
2. **选股规则**：直接复用线上 `low_absorb` 七条硬门槛 + 题材阶段闸门。
3. **价位**：直接复用 `quant/screen/levels.compute_levels` —— 与回测**同一份代码**。
4. **仓位**：固定分数风险法，单笔冒险 = 账户 × 1%，与回测的等权 1/20 同源。

用法
----
  python -m scripts.build_playbook --date 20260930 --capital 100000
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config.settings as _settings_mod  # noqa: E402
from config.settings import (DAILY_DIR, DATA_DIR, REPORT_DIR,  # noqa: E402
                             data_pending_note, resolve_trade_date)
from datahub.freeze import (REFUSED_STATUSES, canonical,  # noqa: E402
                           frozen_write_json, read_fingerprint,
                           sha1_of_json_file as freeze_sha1_of_json_file,
                           sha1_text, strip_volatile)
from quant.screen.sampling import stable_sample  # noqa: E402
from scripts.build_portfolio_report import CSS  # noqa: E402


def _semantic_sha1(obj) -> str:
    """语义内容哈希（剔除 `generated_at` 等易变字段）—— 判「内容是否真的变了」。"""
    return sha1_text(canonical(strip_volatile(obj)))


BACKTEST_DIR = DATA_DIR / "backtest"
LADDER_DIR = DATA_DIR / "limit_up"

# ★ Markdown 加粗 → HTML（2026-10-01 修）
#   报告模板的说明文字沿用了 `**文字**` 这种 Markdown 写法，但 **HTML 不会渲染它** ——
#   交付件里会原样显示星号（`playbook-20260930.html` 实测 6 处）。
#   在 `render()` 返回前统一转一次：既能一次修掉存量，也能防止以后又写回 `**`。
_BOLD_RE = re.compile(r"\*\*([^*\n]{1,80}?)\*\*")


def md_bold(html: str) -> str:
    """`**文字**` → `<b>文字</b>`（幂等：已是 `<b>` 的不受影响）。"""
    return _BOLD_RE.sub(r"<b>\1</b>", html)

# ============================================================ 环境政策（写死，不拟合）
# 单笔风险预算与仓位上限统一由 `config.strategy` 提供（2026-11-14 单一源）。
from config.strategy import (ENV_POLICY, EQUAL_WEIGHT_PCT, MAX_POS,  # noqa: E402
                             MAX_POSITION_PCT, POSITION_MODE,
                             RISK_PER_TRADE_PCT, position_pct)
from config.production import CONTRACT, CONTRACT_HASH  # noqa: E402

#: ★ 2026-11-02 定稿：档位**是否作用于仓位**（当前 = 关闭）。
#: 实测（20240102-20261027，680 日，同一挂单池/几何，small 取票，仓 20）：
#:   固定 20 仓（不压制）  +98.48%  CAGR 27.89%  回撤 23.50%  Calmar 1.19
#:   全档位压制 20/14/10   +75.57%  CAGR 22.38%  回撤 22.34%  Calmar 1.00
#:   仅保留 defend 压制    +84.11%  CAGR 24.48%  回撤 23.10%  Calmar 1.06
#: ⇒ 压制是**负增量**：少赚 22.9pp、年化 −5.5pp，只换 1.16pp 回撤；风险调整后同样更差。
#:   档位分布：进攻 104 / 中性 318 / 防守 258（680 天）——84.7% 的交易日不在进攻档。
#: 关闭后**仍然照常判档并写进 `checks`**（保留可观测性与事后复盘），只是不再改仓位。
#: 要恢复压制：把本常量改回 True（回测用 `--tier-policy` 可复现上表）。
TIER_POLICY_ENABLED = False
# 环境分档 → (最多并发持仓数, 总仓位上限)：**唯一源在 config/strategy.py**
# ★ 2026-11-14：删掉本文件的副本（原与 config 各一份，键名还不同：balance vs neutral）。
# ★ 2026-11-02 审计：这张表**线上生效、但从未被回测**——
#   `backtest_plan_portfolio.py` 里档位只用于复刻，不产生回测结论（回测只有固定 max_pos）。
#   即"随大盘档位改持仓数（20/14/10）"这条规则没有任何回测背书。
#   保留它（人工风险偏好有产品意义），但凡引用档位必须标注「未回测」。
TIER_POLICY_BACKTESTED = False      # ← 有回测结论前不得改成 True
# 触发防守的条件（任一命中即防守；全部不命中才可能进攻）
HOLIDAY_GAP_DAYS = 5         # 距下一交易日 >= 该天数视为"长假"
# ★ 指数环境数据「过旧」阈值：指数最新交易日距判档日超过该天数 ⇒ 视为取数失败。
#   取值 15 是为了容忍周末 + 长假（判档日当天 09:00 跑时行情尚未收盘，
#   此时 last 天然落后 1~4 天，属正常，不能误判为失败）。
ENV_STALE_MAX_DAYS = 15


# ============================================================ 取数
def _load_json(p: Path, default=None):
    """读 JSON；不存在/损坏返回 `default`（计划书要能在缺上游文件时给出可解释的结论）。"""
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _index_env(date: str, days_back: int = 60) -> dict:
    """上证指数收盘与均线 + market_regime。取不到时返回 {}。

    ★ 2026-10-01 修正（P0-4）：原先取数窗口**写死** `20260701 ~ 20261231`，两个后果：
      (a) 跑**历史日期**（`--date 20260910`）时拿到的仍是「今天为止」的指数
          ⇒ 环境档位与被判日期不符，报告看起来自洽实则错配；
      (b) `--date` 落在窗口之外时取数为空 ⇒ `env == {}` ⇒ `bear=False`
          ⇒ 闸门**静默判成「进攻」档**（20 笔 / 100% 仓位，最激进档）—— 典型 fail-open。
      现在窗口随 `date` 移动（`[date − N, date]`），并在数据缺失 / 过旧时由
      `env_gate` fail-closed 降到防守档（见 `ENV_STALE_MAX_DAYS`）。
    """
    try:
        import scripts.backtest_ab_tx as TX
        from datetime import datetime as _dt, timedelta as _td
        d0 = _dt.strptime(str(date), "%Y%m%d")
        start = (d0 - _td(days=int(days_back * 2.2) + 30)).strftime("%Y%m%d")
        end = str(date)
        pro = TX._pro()
        df = pro.index_daily(ts_code="000001.SH", start_date=start, end_date=end)
        df = df.sort_values("trade_date")
        closes = [float(x) for x in df["close"]]
        dates = [str(x) for x in df["trade_date"]]
        if len(closes) < 25:
            print(f"[playbook] 指数环境数据不足（{len(closes)} 根 K 线，"
                  f"窗口 {start}~{end}）⇒ 闸门将 fail-closed 降到防守档", file=sys.stderr)
            return {}
        last = dates[-1]
        # last 晚于 date 不可能（end_date 已封顶）；此处度量的是「落后判档日多少天」。
        stale_days = (d0 - _dt.strptime(last, "%Y%m%d")).days
        ma = {w: sum(closes[-w:]) / w for w in (5, 10, 20)}
        ma20_prev = sum(closes[-24:-4]) / 20
        rg = TX.market_regime(pro, dates).get(last, "unknown")
        breadth = None
        try:
            _qd = pro.daily(trade_date=last, fields="ts_code,pct_chg")
            if not _qd.empty:
                breadth = float((_qd["pct_chg"] > 0).mean())
        except Exception as _e:  # noqa: BLE001
            print(f"[playbook] 市场宽度取数失败（{type(_e).__name__}）⇒ 宽度过滤 fail-closed", file=sys.stderr)
        return {"date": last, "close": closes[-1], "ma5": ma[5], "ma10": ma[10],
                "ma20": ma[20], "ma20_prev": ma20_prev, "regime": rg,
                "ma20_rising": ma[20] > ma20_prev,
                "above_ma20": closes[-1] > ma[20],
                "pct_chg": float(df["pct_chg"].iloc[-1]),
                "breadth": breadth,
                "stale_days": stale_days, "window": [start, end]}
    except Exception as e:  # noqa: BLE001
        print(f"[playbook] 指数环境取数失败: {e}", file=sys.stderr)
        return {}


def _next_trade_gap(date: str) -> int | None:
    """date 之后到下一交易日之间隔了几天（休市天数）。"""
    try:
        import scripts.backtest_ab_tx as TX
        pro = TX._pro()
        from datetime import datetime as _dt, timedelta as _td
        d0 = _dt.strptime(date, "%Y%m%d")
        end = (d0 + _td(days=40)).strftime("%Y%m%d")
        cal = pro.trade_cal(exchange="SSE", start_date=date, end_date=end)
        opens = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"])
        nxt = [x for x in opens if x > date]
        if not nxt:
            return None
        d1 = _dt.strptime(nxt[0], "%Y%m%d")
        return (d1 - d0).days - 1
    except Exception:  # noqa: BLE001
        return None


def _ladder_stats(date: str) -> dict:
    """当日 + 前一交易日的涨停梯队概览。"""
    today = _load_json(LADDER_DIR / f"ladder_{date}.json", {}) or {}
    files = sorted(LADDER_DIR.glob("ladder_*.json"))
    # ★ 只认 8 位数字交易日结尾的文件。此前只挡 `bak` / `intraday`，
    #   任何新增的伴随文件（如指纹 sidecar `ladder_x.json.fingerprint`）
    #   都会混进「前一交易日」的挑选里 —— 不再依赖命名恰好不撞。
    prevs = [f for f in files if f.stem.split("_")[-1][:8] < date
             and f.stem.split("_")[-1][:8].isdigit()
             and "bak" not in f.name and "intraday" not in f.name]
    prev = _load_json(prevs[-1], {}) if prevs else {}
    return {
        "today": today.get("overview", {}) or {},
        "prev_date": prev.get("base_date", ""),
        "prev": prev.get("overview", {}) or {},
        "ladders": today.get("ladders", []) or [],
    }


# ============================================================ 环境闸门
def env_gate(env: dict, ladder: dict, gap: int | None) -> dict:
    """按 ENV_POLICY 判档。返回档位、上限、以及**每条判据的命中情况**。"""
    ov, pv = ladder["today"], ladder["prev"]
    checks: list[dict] = []

    def add(name: str, hit: bool, detail: str):
        """登记一条判据：`name` 判据名 / `hit` 是否命中 / `detail` 实测值（要能复核）。"""
        checks.append({"name": name, "hit": hit, "detail": detail})

    # ★ P0-4 fail-closed：指数环境缺失或过旧时，**不得**因为 `bool(env)` 为假
    #   就让「空头排列」判为未命中 ⇒ 静默落到最激进的进攻档。
    stale_days = int(env.get("stale_days") or 0) if env else 0
    env_missing = (not env) or stale_days > ENV_STALE_MAX_DAYS
    add("指数环境缺失/过旧", env_missing,
        (f"指数最新 {env.get('date')}，落后判档日 {stale_days} 天"
         f"（阈值 {ENV_STALE_MAX_DAYS}）⇒ fail-closed 降防守")
        if env else "指数取数失败或不足 25 根 K 线 ⇒ fail-closed 降防守")

    bear = bool(env) and (not env.get("above_ma20")) and (not env.get("ma20_rising"))
    add("上证空头排列", bear,
        (f"收 {env.get('close'):.2f} / MA20 {env.get('ma20'):.2f}"
         f"（MA20 {'上行' if env.get('ma20_rising') else '下行'}）") if env else "指数数据缺失")

    long_holiday = gap is not None and gap >= HOLIDAY_GAP_DAYS
    add("长假休市 ≥ 5 天", long_holiday,
        f"距下一交易日休市 {gap} 天" if gap is not None else "交易日历不可用")

    # ★ 2026-10-15：「缺失」不得当成「取 0」（纪律 41④）。
    #   此前 `ov.get("total_limit_up", 0)` —— 当 `ladder_<基准日>.json` **不存在**时，
    #   今日家数被静默当成 0 ⇒ `n_t < n_p` 恒真 ⇒ **必然**命中「环比减少」，
    #   报告里会写出 `63 → 0 家` 这种读起来像「市场今天没有涨停」的**假事实**。
    #   ⚠️ 判档语义**刻意保持不变**（取不到仍按「不宜进攻」处理，方向是 fail-safe ——
    #      改成「不命中」会让缺失时反而升到进攻档 = fail-open）。本处只让 detail 如实交代。
    n_t_raw, n_p_raw = ov.get("total_limit_up"), pv.get("total_limit_up")
    n_t = 0 if n_t_raw is None else int(n_t_raw)
    n_p = 0 if n_p_raw is None else int(n_p_raw)
    shrinking = bool(n_p) and n_t < n_p
    if n_t_raw is None:
        det = (f"{n_p} → 取不到（当日梯队概览缺失）"
               "⇒ 按「不宜进攻」处理（注意：这不是「0 家涨停」）")
    elif n_p_raw is None:
        det = f"取不到 → {n_t} 家（上一期缺失 ⇒ 不作环比判断）"
    else:
        det = f"{n_p} → {n_t} 家"
    add("涨停家数环比减少", shrinking, det)

    mx_raw = ov.get("max_boards")
    mx = 0 if mx_raw is None else int(mx_raw)
    climax = mx >= 6
    add("最高板 ≥ 6（情绪高位）", climax,
        f"最高 {mx} 板" if mx_raw is not None else "取不到（当日梯队概览缺失）")

    if env_missing or bear or long_holiday:
        tier = "defend"
    elif climax or shrinking:
        tier = "neutral"
    else:
        tier = "attack"
    maxpos, cap = ENV_POLICY[tier]
    # ★ 2026-11-02：档位默认**不作用仓位**（见 TIER_POLICY_ENABLED 的实测说明）。
    #   `tier` 仍然原样返回，报告里照常显示"当前防守/中性/进攻"，只是不再据此降仓。
    if not TIER_POLICY_ENABLED:
        # ★ 2026-11-14：档位关闭时并发上限回到**策略真实上限** MAX_POS（当前 3），
        #   不再取 ENV_POLICY["attack"] 的名义 20 笔。旧写法让报告写「最多并发 20 笔、
        #   单笔 5%」，而实际口径是 3 仓等权、每仓 33% —— 读者会以为能同时开 20 仓。
        #   cap_pct 仍取 100%（等权满仓），与 ENV_POLICY["attack"][1] 一致，展示口径不变。
        maxpos, cap = MAX_POS, ENV_POLICY["attack"][1]
    return {"tier": tier, "max_pos": maxpos, "cap_pct": cap, "checks": checks,
            "tier_applied": TIER_POLICY_ENABLED,
            "env_missing": env_missing, "env": env, "ladder": ladder, "gap": gap}


#: 回测定稿口径：每个题材每天留几只候选进挂单池。
#: 对齐 `scripts/backtest_plan_portfolio.py::build_plans(...)` 的 `per_theme=1`
#: （定稿档 `tp6/stop6·120日 | 池1 | 仓10` → 全期 +146.74%）。
#: ★ 这是「每题材挂 1 只」的抽样，**不是**「按分数取前 1 只」——见 build_orders。
#: 每个题材进挂单池的候选数（**回测最优 = 1**）。
#: ★ 2026-10-26 曾改为 2，随后同窗口回测（20240102~20261023，678 日，`small` 取票）
#:   给出**明确负增量** ⇒ 改回 1：
#:     池 1：收益 +102.26% / CAGR +28.85% / 回撤 **23.50%** / 177 笔 / 胜率 71.2% / 单笔 +10.215%
#:     池 2：收益  +87.52% / CAGR +25.39% / 回撤 **30.16%** / 173 笔 / 胜率 67.6% / 单笔  +9.703%
#:   ⇒ 收益 −14.74pp、回撤 +6.66pp、胜率 −3.6pp，**全面更差**。
#:   `small`/`chips` 是确定性 selector，无抽样实现分布 ⇒ 这不是噪声。
#:   要试多只请显式 `--per-theme 2`，代价如上。
DEFAULT_PLAN_PER_THEME = 1
# ★ 2026-11-09：候选池扩到 3 只/题材的回测结果为 +22.6%/30.7%，
#   低于 1 只/题材的 +31.5%（同一几何、同一持仓上限）⇒ 回退为 1。
#   「每日 1 只不稳定」改用截断前按 excess_score 全局排序来解决（已修）。

#: 回测的候选宇宙 = 「低吸」路径（涨跌幅 −1%~+7% 的非涨停股 ∧ 过 7 条硬门槛）。
#: `scripts/backtest_ab_tx.py::la_check` 与 `scripts/low_absorb.py` 是**逐条对齐**的
#: 等价实现 ⇒ 线上「低吸」路径的候选池 ≡ 回测 `build_plans` 的 `ok` 池。
#: 「强势股(含涨停身位)」路径**不在**回测宇宙里（涨停股被 la_check 的涨幅上限剔除），
#: 故默认不进计划书；要恢复旧行为用 `--include-strong`。
LOW_ABSORB_ROUTE_PREFIX = "低吸"


def _route_state(p: dict) -> str:
    """判定候选来自哪条路径：`low` / `strong` / `unknown`。

    ★ `unknown`（缺 `route` 字段）必须 **fail-closed 排除**，不能猜。
      猜成 low 会把未经回测的强势股放进挂单池（静默偏离定稿口径）；
      猜成 strong 又会静默清空计划书。两条都是「猜」。所以：排除 + 在
      第六节写明「缺少 route 字段 ⇒ 不进挂单池」。实测仓内所有
      `reports/theme_pick_*.json` 的 picks **都带 route**（20260929/20260930 各 12/30 条，
      缺 0 条），所以这条分支只在格式损坏时命中。
    """
    r = p.get("route")
    if r is None or str(r) == "":
        return "unknown"
    return "low" if str(r).startswith(LOW_ABSORB_ROUTE_PREFIX) else "strong"


def _is_low_absorb(p: dict) -> bool:
    """该候选是否来自**低吸路径**（`route` 以 `LOW_ABSORB_ROUTE_PREFIX` 开头）。

    ★ 只有低吸路径在回测宇宙内；强势股（含涨停身位）路径**不进挂单池** ——
      这条区分决定了「能不能真下单」，不是展示分类。
    """
    return _route_state(p) == "low"


# ============================================================ 执行清单
def _pctrank(vals: list[float]) -> list[float]:
    """横截面分位（0~1，越小越靠前）。"""
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    r = [0.0] * n
    for pos, i in enumerate(order):
        r[i] = pos / (n - 1) if n > 1 else 0.5
    return r


def _pool_sort(rows: list[dict], pick: dict | None = None, env_info: dict | None = None) -> list[dict]:
    """挂单池排序（列表级）—— c_all3 需要跨票横截面分位，逐行 key 做不到。

    ★★ 2026-11-06：用户目标改为「短打」（竞价挂高价、开盘价必成交、持有 1-3 日）。
      依据 quant.backtest.short_horizon.simulate（真实费率、整手、容量）：
      c_all3 持 3 日全窗 +32.7% / 样本外 +27.7%，旧键 ma20_dist 样本外为负。
      旧研究中的「+388%」因重叠仓位复利与成本口径错误，已作废。
    """
    try:
        from config.strategy import POOL_SORT as _MODE
    except ImportError:
        _MODE = "stop_dist"
    if not rows:
        return rows
    if _MODE == "ridge_excess":
        # 模型评分失败/字段缺失时由 scorer 返回 None，整日回退 c_all3，不硬猜。
        from quant.excess_ridge import sort_rows as _ridge_sort
        ranked = _ridge_sort(rows, pick or {}, env_info or {})
        if ranked is not None:
            return ranked
        _MODE = "c_all3"
    if _MODE == "c_all3":
        def _cm(r):
            return r.get("cand_metrics") or {}
        f1 = [abs(float(_cm(r).get("dist_ma20_pct") or 99.0)) for r in rows]
        f2 = [-float(_cm(r).get("amount_yi") or 0) for r in rows]
        f3 = [-float(_cm(r).get("vol_ratio") or 0) for r in rows]
        rk = [_pctrank(f1), _pctrank(f2), _pctrank(f3)]
        score = [sum(x[i] for x in rk) / 3 for i in range(len(rows))]
        return [rows[i] for i in sorted(range(len(rows)),
                                        key=lambda i: (score[i], str(rows[i].get("ts_code"))))]
    return sorted(rows, key=_pool_sort_key)


def _pool_sort_key(x: dict):
    """挂单池排序键 —— 口径由 `config.strategy.POOL_SORT` 决定。

    ★★ 2026-11-06 变更（原为 `(risk_pct, ts_code)`）：
      实测「止损距离升序」在样本外排名第 1 的票 **-0.92%**，是 12 个候选键里最差的
      （低于随机排序 +0.82%）。改为「距 MA20 升序」：全窗口 +2.54% / 样本外 +1.68%。
      ⚠ 改善仅 1.7σ（项目纪律 <2σ 视为不可分辨），属**方向性修正**，
        不要读成"排第一的就会涨"。
    """
    try:
        from config.strategy import POOL_SORT as _MODE
    except ImportError:
        _MODE = "stop_dist"
    cm = x.get("cand_metrics") or {}
    if _MODE == "ma20_dist":
        return (abs(float(cm.get("dist_ma20_pct") or 99.0)), str(x.get("ts_code")))
    if _MODE == "amt_desc":
        return (-float(cm.get("amount_yi") or 0), str(x.get("ts_code")))
    if _MODE == "pct_desc":
        return (-float(cm.get("pct_chg") or 0), str(x.get("ts_code")))
    return (float(x.get("risk_pct") or 0), str(x.get("ts_code")))     # stop_dist（旧口径）


def build_orders(pick: dict, env_info: dict, capital: float,
                 per_theme: int = DEFAULT_PLAN_PER_THEME,
                 include_strong: bool = False,
                 daily_top_n: int | None = None,
                 exclude: set[str] | None = None) -> dict:
    """从 theme_pick 结果抽出可下单清单：**按题材确定性抽样** + 去重 + 算股数金额。

    ★★ P0-1（2026-10-03）：每题材只留 `per_theme` 只 —— 对齐回测定稿口径
    ---------------------------------------------------------------------
    回测造计划（`scripts/backtest_plan_portfolio.py::build_plans`）写的是：

        for c in stable_sample(sorted(ok), per_theme):   # 定稿 per_theme = 1

    即「**每个题材**确定性抽 1 只」。线上此前**完全没有按题材筛选**，只做全局
    `max_pos` 截断 ⇒ 实测 20260930 出 14 只 / 6 个题材 = **2.33 只/题材**
    （机器人概念 4、水利 4、家用电器 2、东数西算 2、AI视频 1、房地产 1）。
    「每题材几只」在实测里是**有明确影响**的：同源 96 组按挂单池分组，
    池 1 最好 +146.74% / 中位 +34.92%；池 3 最好 +108.24% / 中位 +29.35%；
    池 5 中位 +28.03%；基准 +29.70% ⇒ **池越大，中位越向基准塌**。

    ★ 为什么不用「按分数排序取前 1」：纪律 6 —— 按打分取 Top-N 在 3 个候选源 ×
      3 个 N 上**全部为负**。抽样只用 `quant.screen.sampling.stable_sample`
      （全项目唯一实现，sha1 稳定排序，可复现且不偏向交易所前缀）。

    ★ 为什么**在计划书这一层**抽样就够了（不必改 theme_pick / low_absorb）：
      `stable_sample(Q, k)` 的语义是「按 sha1 升序取前 k 个」，因此

          stable_sample(stable_sample(Q, 3), 1)  ==  stable_sample(Q, 1)

      —— 取的是**同一只**（Q 中 sha1 最小的那个）。而 `picks` 里「低吸」路径
      正是 `low_absorb` 内部 `stable_sample(qualified, top_n=3)` 的结果，
      与回测的 `ok` 同池 ⇒ **本层抽 1 只 ≡ 回测 `stable_sample(ok, 1)`**。

    ★ 已知残余口径差异（如实登记，本轮不消除）：
      回测 `build_plans` 对抽样结果**只看** `compute_levels` 能否算出来
      （`lv is None / is_limit_up / buy_high<=0 / atr<=0`），**不看**风险收益闸门；
      线上这里仍保留 `feasible`（止损距离 ≤30% ∧ 止盈距离 ≥10%）—— 那是纪律 2
      的可下单闸门。抽样之后**不回填**：抽到不可行的，该题材当日就是 0 只
      （这一点与回测一致）。
    """
    rows: list[dict] = []
    dropped: list[dict] = []
    themes_summary: list[dict] = []
    seen: set[str] = set()
    sel_by_theme: dict[str, list[str]] = {}
    # ★ 2026-10-20：取票方式的**实际**记录（不得写死 "stable_sample"）。
    #   走 sel_rank 分支时上游已按 selector 选过，这里再抽样会失效；
    #   两种情形都要如实写进产物，否则报告会谎报口径。
    sel_mode_used = "stable_sample"
    pool_by_theme: dict[str, int] = {}
    cand_by_theme: dict[str, int] = {}
    n_unknown_route = 0
    # ★★ 2026-10-26 用户口径：「一股被两个题材同时选出 = 双重认可 ⇒ 排序应更靠前」。
    #   先统计每只票在**几个题材的可下单池**里 —— 只算 `buy_allowed` 且 `feasible`
    #   的题材，避免把「一个不可买题材提了一嘴」也算成认可。
    #   ★ 用它当**排序第一优先级**（先占并发名额），其后才按止损距离。
    #   实测 20261023：海南瑞泽(002596) 同时被「水利」「旅游概念」选中，
    #   原排序按止损距离 65.3% 排最后 → 被并发上限截断丢弃；改后它排第一。
    # ★ 2026-11-17：阶段闸门关闭时，阶段只展示、不阻止出订单（见 config/strategy.py）。
    from config.strategy import STAGE_GATE_ENABLED as _STAGE_GATE
    _hits: dict[str, set[str]] = {}
    for _th0, _blk0 in (pick.get("themes") or {}).items():
        if not (_blk0.get("buy_allowed") or not _STAGE_GATE):
            continue
        for _p0 in _blk0.get("picks") or []:
            if not _p0.get("feasible"):
                continue
            if not include_strong and _route_state(_p0) != "low":
                continue
            _hits.setdefault(_p0["ts_code"], set()).add(_th0)
    for th, blk in pick.get("themes", {}).items():
        all_picks = blk.get("picks", []) or []
        themes_summary.append({
            "theme": th, "stage_cn": blk.get("stage_cn", ""),
            "buy_allowed": bool(blk.get("buy_allowed")),
            "limit_count": (blk.get("metrics") or {}).get("limit_count", 0),
            "max_boards": (blk.get("metrics") or {}).get("max_boards", 0),
            "vol_ratio": (blk.get("metrics") or {}).get("vol_ratio_5v20", 0),
            "n_picks": len(all_picks),
            # ★ 消息驱动来源（2026-09-30）：让报告能说明「为什么处理这个题材」
            "theme_source": blk.get("theme_source", ""),
            "confirm_route": blk.get("confirm_route", ""),
            "news_count": blk.get("news_count", 0),
            "news_strong": blk.get("news_strong", 0),
            "news_labels": list((blk.get("news_by_label") or {}).keys()),
            "news_samples": blk.get("news_samples", []),
        })
        if not (blk.get("buy_allowed") or not _STAGE_GATE):
            for p in all_picks:
                dropped.append({**p, "drop_reason": f"题材处于「{blk['stage_cn']}」，不是可买阶段"})
            continue

        # ---------- ★ P0-1：先过入场过滤，再按题材确定性抽样 ----------
        #   ★ 顺序很重要（2026-10-03 修正）：回测的候选池 `ok` 是
        #     「**已经过完入场过滤**的候选」（未涨停 ∧ 过 7 条低吸门槛），
        #     抽样发生在过滤**之后**。线上与之对应的入场过滤有两道：
        #       ① 路径过滤：「低吸」路径 ≡ 回测 la_check 的宇宙
        #       ② 可下单闸门：feasible（止损 ≤30% ∧ 止盈 ≥10%）
        #     两道都过完，再抽 1 只 —— 这才是「每题材挂 1 只」。
        #     ⚠ 若改成「先抽 1 只再判 feasible」，会出现
        #       「抽到的那只恰好不可下单 ⇒ 该题材空仓」的**伪约束**：
        #       实测 20260930 会因此从 5 只缩到 3 只（挂单池实际只有 0.5 只/题材），
        #       而回测里这样的候选本来就进不了 `ok` 池。**不回填**的原则不受影响：
        #       抽完不再换下一只。
        if include_strong:
            cand_raw = list(all_picks)
        else:
            cand_raw = []
            for p in all_picks:
                _st = _route_state(p)
                if _st == "low":
                    cand_raw.append(p)
                elif _st == "strong":
                    dropped.append({**p, "drop_reason":
                                    "非「低吸」路径（强势股/含涨停身位不在回测候选宇宙内："
                                    "回测 la_check 已按涨幅上限把涨停股剔除），不进挂单池"
                                    "（要恢复旧行为：--include-strong）"})
                else:
                    n_unknown_route += 1
                    dropped.append({**p, "drop_reason":
                                    "缺少 route 字段，无法判定是否在回测候选宇宙内 "
                                    "⇒ fail-closed 不进挂单池"})
        cand_by_theme[th] = len(cand_raw)
        # 入选门槛：① 资金流一票否决（外部先算好传入）② 可下单（风险预算闸门）
        # ★ 2026-11-14：否决必须发生在「每题材抽样」**之前** —— 否则抽中的那只被否，
        #   该题材直接空仓；只有前置剔除才能让同题材/下一名顺延（用户口径「换下一只」）。
        pool: list[dict] = []
        for p in cand_raw:
            if exclude and p.get("ts_code") in exclude:
                dropped.append({**p, "drop_reason":
                                "资金流一票否决（5 日主力净流出超流通市值阈值），顺延下一名"})
                continue
            if not p.get("feasible"):
                dropped.append({**p, "drop_reason": p.get("verdict", "未过可下单闸门")})
                continue
            pool.append(p)
        pool_by_theme[th] = len(pool)
        # ★ 2026-10-21：**先判口径、再决定要不要截取**。
        #   此前「池 ≤ per_theme」时整个分支不进入 ⇒ `sel_mode_used` 停在默认值
        #   `"stable_sample"`，产物把「无需选择」标成了「抽样」—— 属**谎报口径**
        #   （实测 20261020：每题材只有 1 只候选，sel_rank=0 明明有值，selection 却写 stable_sample）。
        def _vol_ratio(p: dict) -> float:
            """该候选的**量能**：当日成交额 / 前 5 日均额（低吸闸门要求 ≥1.2x）。

            取值优先级：`vol_ratio` → `cand_metrics.vol_ratio` → `metrics.vol_ratio`
            （末者是旧产物的兜底；`metrics` 通常被价位指标占用，一般取不到）。
            全部缺失返回 `-1.0`（不是 0）——0 会让「没数据」与「量能极低」混为一谈。
            """
            for src in (p.get("vol_ratio"),
                        (p.get("cand_metrics") or {}).get("vol_ratio"),
                        (p.get("metrics") or {}).get("vol_ratio")):
                try:
                    f = float(src)
                except (TypeError, ValueError):
                    continue
                if f == f:
                    return f
            return -1.0

        if pool and all(isinstance(p.get("sel_rank"), int) for p in pool):
            # ★★ 2026-10-26 用户口径：组内排序 = **量能优先、组内位置次之**
            #   量能 = `metrics.vol_ratio`（当日额 / 前 5 日均额，越大越"有资金"）
            #   位置 = `sel_rank`（selector 组内位次，0 最优；低波动 + 贴近均线）
            #   ⇒ 同题材里先挑「明显放量」的，量能相同再看谁更贴均线。
            #   ★ 缺 vol_ratio 时**降级为纯位次**，不臆造量能（旧产物无该字段）。
            _has_vol = any(_vol_ratio(p) >= 0 for p in pool)
            if _has_vol:
                sel_mode_used = "vol_pos"
                pool.sort(key=lambda p: (-_vol_ratio(p), p["sel_rank"], p["ts_code"]))
            else:
                sel_mode_used = "selector_rank"
                pool.sort(key=lambda p: (p["sel_rank"], p["ts_code"]))
        if per_theme and per_theme > 0 and len(pool) > per_theme:
            # ★ 2026-10-20：上游 `find_low_absorb` 已按 selector 给出**组内位次**
            #   （`sel_rank`，0 = 最优）时，直接按位次取前 per_theme 只。
            #   ⚠ 这里**不能再调 stable_sample** —— 那会把「前 3 名」再打乱成 1 只，
            #     等于在上游白选一次。旧产物无 `sel_rank` ⇒ 自动回退旧口径。
            if all(isinstance(p.get("sel_rank"), int) for p in pool):
                keep_set = {p["ts_code"] for p in pool[:per_theme]}
                keep_desc = "、".join(p["ts_code"] for p in pool[:per_theme])
                note = "按 selector 组内位次"
            else:
                keep = sorted(stable_sample(sorted({p["ts_code"] for p in pool}),
                                            per_theme))
                keep_set = set(keep)
                keep_desc = "、".join(keep)
                note = "确定性抽样"
            for p in pool:
                if p["ts_code"] not in keep_set:
                    dropped.append({**p, "drop_reason":
                                    f"同题材已{note}选出 {keep_desc}，本只未入选"
                                    f"（挂单池 {per_theme} 只/题材，对齐回测定稿）"})
            pool = [p for p in pool if p["ts_code"] in keep_set]
        sel_by_theme[th] = [p["ts_code"] for p in pool]

        for p in pool:
            if p["ts_code"] in seen:
                continue
            seen.add(p["ts_code"])
            m = p.get("metrics", {})
            risk_pct = float(m.get("risk_pct") or 0)
            # 等权：每仓 100%/MAX_POS；固定分数风险法：账户 × RISK_PER_TRADE_PCT，
            # 并由 config.strategy.position_pct() 自己触顶 MAX_POSITION_PCT。
            # ★ 2026-11-14：删掉 w_cap（算了不用；固定分数模式的触顶在 position_pct 内）。
            if POSITION_MODE == "equal_weight":
                w_pct = EQUAL_WEIGHT_PCT
            else:
                w_pct = position_pct(risk_pct)
            mid = (p["buy_low"] + p["buy_high"]) / 2
            px = p["buy_high"] if p["buy_high"] > 0 else mid
            if capital and capital > 0:
                amount = capital * w_pct / 100
                shares = math.floor(amount / (px * 1.00175) / 100) * 100 if px > 0 else 0
                real_amt = shares * px
                real_w = real_amt / capital * 100
                loss_at_stop = shares * (px - p["stop_loss"]) if shares else 0.0
                loss_pct = loss_at_stop / capital * 100
            else:
                # ★ 不考虑本金（--capital 0）：只给价位与风险/收益，不算股数与金额
                shares, real_amt, real_w, loss_at_stop, loss_pct = 0, 0.0, 0.0, 0.0, 0.0
            need_cap = (px * 100 * 1.00175 / (w_pct / 100)) if w_pct > 0 else 0.0
            rows.append({**p, "theme": th, "stage_cn": blk["stage_cn"],
                         "risk_pct": risk_pct,
                         "reward_pct": float(m.get("reward_pct") or 0),
                         # ★ 多题材命中：几个题材同时认可这只票（≥2 = 双重认可）
                         "theme_hits": len(_hits.get(p["ts_code"], {th})),
                         "themes_all": sorted(_hits.get(p["ts_code"], {th})),
                         # ★ 2026-10-26：把「题材来源/舆情强度」带到挂单池行里，
                         #   否则报告只能显示题材名，读者看不出它是「涨停梯队」来的
                         #   还是「消息驱动」来的、有几条政策消息支撑。
                         "theme_source": blk.get("theme_source") or "",
                         "confirm_route": blk.get("confirm_route") or "",
                         "news_count": int(blk.get("news_count") or 0),
                         "news_strong": int(blk.get("news_strong") or 0),
                         "news_labels": list(blk.get("news_labels") or []),
                         "w_pct": round(real_w, 2),
                         "w_target_pct": round(w_pct, 2),
                         "shares": shares, "amount": round(real_amt, 0),
                         "need_capital": round(need_cap, 0),
                         "loss_at_stop": round(loss_at_stop, 0),
                         "loss_pct_of_acct": round(loss_pct, 2),
                         # 等权口径下即使 --capital 0 也能算“预估最大账户亏损”
                         "position_mode": POSITION_MODE,
                         "est_loss_pct_of_acct": round(w_pct / 100 * risk_pct, 2),
                         "risk_warning": (
                             f"等权 {w_pct:.2f}% × 止损 {risk_pct:.1f}% ≈ 账户 "
                             f"{w_pct/100*risk_pct:.1f}%（远超 1% 风险预算）"
                             if POSITION_MODE == "equal_weight" and w_pct/100*risk_pct > 2
                             else "")})
    # ★ 把「候选 → 可下单 → 抽样入选」三级回填到题材摘要，报告里一眼看出筛掉了什么
    for t in themes_summary:
        t["n_cand"] = cand_by_theme.get(t["theme"], 0)
        t["n_pool"] = pool_by_theme.get(t["theme"], 0)
        t["n_selected"] = len(sel_by_theme.get(t["theme"], []))
        t["selected_codes"] = sel_by_theme.get(t["theme"], [])
    # 排序：**按 config.strategy.POOL_SORT 决定**，2026-11-06 起 = 距 MA20 升序
    #   （旧口径为「止损距离升序」，实测样本外第 1 名 −0.92%、12 个键里最差，故弃用）。
    # ★ 这是**资金效率**的排序，不是收益预测 —— 不要读成"排名越前越会涨"。
    # ★★ 2026-10-26 撤销「多题材优先」：统计证据（旧版 README §25.10，646 信号日 / 4 万样本）
    #   显示「恰好 2 个题材」的 5 日均值 −0.05%，比单题材 +0.11% 还低，
    #   t=−1.45 不显著；只有 ≥3 个在 5 日显著（t=+3.48）但 10/20 日衰减。
    #   ⇒ 不足以作为排序第一优先级，回到纯止损距离。
    #   `theme_hits` 仍保留在产物里**仅供展示**（报告打 ×N 标记），不参与排序。
    rows = _pool_sort(rows, pick=pick, env_info=env_info)
    # ★★ 2026-10-26 修：「一股多题材」下，同一只票可能**经题材 A 入选、又在题材 B 落选**
    #   ⇒ `dropped` 与 `rows` 出现交集，违反 smoke 的「被丢弃的票不得同时出现在订单里」。
    #   per_theme 由 1 改 2 后入选面变宽，这个交集才首次暴露出来（此前 1 只/题材很少撞上）。
    #   语义上它**没有**被丢弃（已经在池里），故从 dropped 中剔除；理由无需保留，
    #   因为入选那条记录已经说明它进池了。
    _kept = {r["ts_code"] for r in rows}
    dropped = [d for d in dropped if d.get("ts_code") not in _kept]

    # ★★ 2026-11-06（用户口径）：震荡市不买。
    #   实测（scripts/regime_test.py，开盘价买入）：range 档两窗口都亏（-1.54% / -1.78%），
    #   而 down 档 +5.02%/+4.09%、up 档 +1.09%/+0.52%。
    #   这里只**清空下单清单**，不改 env_gate 档位与仓位 —— 报告要能说明「为什么 0 只」，
    #   否则会被误读成"今天没机会"。
    _rg = str((env_info or {}).get("regime") or "")
    _skip = ""
    try:
        from config.strategy import RANGE_SKIP_BUY as _RSB
    except ImportError:
        _RSB = False
    if _RSB and _rg == "range":
        _skip = ("震荡市不买：上证未形成趋势（收盘与 MA20 关系及 MA20 方向均不满足"
                 "上行/下行）⇒ 历史两窗口 range 档均亏损（全窗 -1.54% / 样本外 -1.78%）。"
                 "本清单已清空，等趋势明确后再买。")
        rows = []

    # ★ 2026-11-07 用户口径：每天只推荐 1 只。排序完成后才截断，
    #   不能再把全部 candidates 当执行清单。
    if daily_top_n is None:
        try:
            from config.strategy import DAILY_TOP_N as _TOP_N, POOL_SORT as _RANKING
        except ImportError:
            _TOP_N, _RANKING = 1, "unknown"
    else:
        _TOP_N = daily_top_n
        from config.strategy import POOL_SORT as _RANKING
    if _TOP_N > 0:
        # ★ 2026-11-09：截断前必须按全市场 excess_score 降序排。
        #   此前直接 rows[:1] ⇒ 取的是「第一个有票的题材的第一只」，
        #   题材顺序或候选池一变，最终那 1 只就跟着变（实测两次重跑
        #   从双良节能 0.53 换成旭升集团 -0.168，后者分更低却被选中）。
        _scored = [r for r in rows if isinstance(r.get("excess_score"), (int, float))]
        _rest = [r for r in rows if not isinstance(r.get("excess_score"), (int, float))]
        _scored.sort(key=lambda r: -float(r["excess_score"]))
        rows = (_scored + _rest)[:_TOP_N]
        # ★ 2026-11-27：模型自己都判「跑输大盘」的日子不硬推（walk-forward 实测 +0.218% → +0.298%/笔，
        #   2026 −0.03% → +0.03%，453 天里只跳过 31 天）。只在真有模型分时生效，
        #   回退 c_all3 的日子（无 excess_score）不受影响。
        try:
            from config.strategy import SKIP_IF_NONPOS_EXCESS as _SKIP_NONPOS
        except ImportError:
            _SKIP_NONPOS = False
        if (_SKIP_NONPOS and rows and _scored
                and isinstance(rows[0].get("excess_score"), (int, float))
                and float(rows[0]["excess_score"]) <= 0):
            dropped.extend(rows)
            _skip = f"预测超额 {float(rows[0]['excess_score']):+.2f}% ≤ 0（模型不看好，今日不推）"
            rows = []

    return {"rows": rows, "dropped": dropped, "themes": themes_summary,
            "regime": _rg, "skip_reason": _skip,
            "ranking": _RANKING,
            "ranking_actual": ("ridge_excess" if rows and "excess_score" in rows[0]
                               else ("c_all3" if _RANKING == "ridge_excess" else _RANKING)),
            "daily_top_n": _TOP_N,
            # ★ P0-1 口径元信息（可审计：报告正文与落盘 JSON 共用同一份说法）
            "sampling": {
                "per_theme": per_theme,
                "include_strong": include_strong,
                "pool_route": "全部路径" if include_strong else "低吸(未涨停放量)",
                "selection": sel_mode_used,
                "score_used_for_selection": False,
                "n_rows": len(rows),
                "n_themes_with_pool": sum(1 for v in pool_by_theme.values() if v),
                "n_picks_missing_route": n_unknown_route,
                "backtest_ref": "backtest_plan_portfolio.build_plans(per_theme=%d)" % per_theme,
            }}


# ============================================================ 输入指纹（P0-2）
def _input_fingerprint(date: str, knobs: dict) -> dict:
    """对「这份计划书是怎么算出来的」做一次内容哈希。

    ★ 为什么要有它（2026-10-03）
      实测同一个基准日 20260930，相隔 42 分钟两次运行产出了**不同的计划书**
      （13 只 → 14 只，题材集合也变了）。报告自身看不出异常，因为时间戳、
      字段、格式全都正常 —— 变的只有**输入**（滚动窗口的消息、按「跑的那天」
      拉取的成分快照）。所以必须把输入的内容哈希写进交付件，让「这一份是对着
      哪一版输入算的」可被核对。

    覆盖范围：
      - 三类上游派生物的内容哈希（**剔除 `generated_at`** —— 否则每次重跑都算变）
      - 影响结论的代码侧开关（挂单池口径、环境政策、线上几何、风险预算…）
    """
    from datahub.freeze import sha1_of_file, sha1_of_json_file  # noqa: PLC0415

    d_dash = f"{date[:4]}-{date[4:6]}-{date[6:8]}"
    srcs: dict[str, str] = {
        "ladder": str(LADDER_DIR / f"ladder_{date}.json"),
        "theme_pick": str(REPORT_DIR / f"theme_pick_{date}.json"),
        "news": str(DATA_DIR / "news" / f"news_{d_dash}.jsonl"),
        "member_snapshot": str(DATA_DIR / "member_snapshots" / f"ths_{date}.json"),
    }
    detail: dict[str, str] = {}
    for k, v in srcs.items():
        p = Path(v)
        h = None
        if p.exists():
            h = sha1_of_json_file(p) if p.suffix == ".json" else sha1_of_file(p)
        detail[k] = (h or "MISSING")[:12]
    payload = {"sources": {k: detail[k] for k in sorted(detail)},
               "knobs": {k: knobs[k] for k in sorted(knobs)}}
    from datahub.freeze import canonical, sha1_text  # noqa: PLC0415
    return {"sha1": sha1_text(canonical(payload)), "sources": detail,
            "knobs": payload["knobs"]}


def _fmt_provenance(d: dict) -> str:
    """交付件溯源块：第一次交付时间 / 本次生成时间 / 重写次数 / 输入指纹。"""
    srcs = d.get("input_sources") or {}
    knobs = d.get("input_knobs") or {}
    n_re = int(d.get("restatements") or 0)
    chips = "".join(
        f'<span><b>{k}</b> {v}</span>' for k, v in sorted(srcs.items()))
    kn = "、".join(f"{k}={v}" for k, v in sorted(knobs.items()))
    if n_re > 0:
        re_note = (f'<b style="color:#d29922">本日计划书已被重写 {n_re} 次</b>'
                   f'（每次重写都记在 <code>data/freeze/conflicts.jsonl</code> 与 '
                   f'<code>reports/playbook_{d.get("date")}.json.fingerprint</code>）。'
                   f'<b>若你已按早先那一版下过单，以早先那一版为准。</b>')
    else:
        re_note = '本日计划书自首次交付起<b>未被重写</b>。'
    return (f'<div class="note"><span class="t">交付件溯源</span>'
            f'首次交付 <b>{d.get("delivered_at", "—")}</b>　'
            f'本次生成 <b>{d.get("generated_at", "—")}</b>　'
            f'输入指纹 <code>{str(d.get("input_fingerprint", "—"))[:16]}…</code><br>'
            f'输入内容哈希（前 12 位）：{chips}<br>'
            f'口径开关：<span class="mono">{kn}</span><br>{re_note}<br>'
            f'<span class="mono" style="color:#6e7681">'
            f'哈希已剔除 <code>generated_at</code> —— 否则每次重跑都会「看起来变了」。'
            f'输入指纹不同 ⇒ 这是另一份计划，不是同一份的重算。</span></div>')



# ============================================================ 预算对齐（2026-10-01）
def compute_budget(gate: dict, orders: dict, capital: float) -> dict:
    """★ 把「档位上限」与「清单实际规模」摊开对齐 —— `scripts/smoke.py` 抓到的交付缺陷。

    为什么必须有这一层
    ------------------
    `ENV_POLICY` 的 `(max_pos, cap_pct)` 是一对**同义约束**：
    单笔权重 = `100 / MAX_POS`（等权模式、当前 3 仓 ⇒ 33.33%），
    历史上 `max_pos × 5% ≡ cap_pct`（20×5=100 / 14×5=70 / 10×5=50）随之失效 ——
    档位压制现已关闭（TIER_POLICY_ENABLED=False），`cap_pct` 只作展示口径。
    但 `build_orders` **不过滤候选数**，报告头部却宣称「最多并发 max_pos 笔」；
    更要命的是默认的 `--capital 0` 模式下 `w_pct` 恒为 0，
    报告于是输出「清单合计 0% → 未触顶 → 按清单全下」——
    在「清单 13 只、档位上限 10 笔」时这是**自相矛盾**（2026-09-30 实际发生过）。

    本函数只做口径对齐，**不改 `orders.rows`**（故不影响回测与实盘结算），
    给出机器可校验的结论，供报告文案与 `scripts/smoke.py` 共用。
    截断顺序**复用 `rows` 既有的优先级排序键**（`risk_pct` 升序、同值按 `ts_code`）——
    即「同样 1% 账户风险能放下更大仓位」的资金效率序，不是收益预测。
    """
    rows = orders.get("rows") or []
    n = len(rows)
    max_pos = int(gate.get("max_pos") or 0)
    cap_pct = float(gate.get("cap_pct") or 0)
    # ★ 2026-11-14：单笔权重上限必须跟 POSITION_MODE 走。旧实现按 20 仓算成 5%，
    #   与同一份报告第五节的「3 仓等权、每仓 33.33%」直接矛盾（实测 20261112/13 交付件均为 5%）。
    per_cap = round(EQUAL_WEIGHT_PCT if POSITION_MODE == "equal_weight"
                    else MAX_POSITION_PCT, 2)
    over = bool(max_pos > 0 and n > max_pos)
    keep_n = min(n, max_pos) if max_pos > 0 else n
    keep, drop = rows[:keep_n], rows[keep_n:]

    def _sum_w(rs: list[dict]) -> float:
        """目标权重合计（%）。★ 用 `w_target_pct` 而不是 `w_pct`。"""
        # 必须用 w_target_pct（目标权重，与本金无关）——
        #   w_pct 在 --capital 0 时恒为 0，拿它求和必然得出「未触顶」的错误结论。
        return round(sum(float(r.get("w_target_pct") or 0) for r in rs), 2)

    return {
        "per_pos_cap_pct": per_cap,
        "n_candidates": n,
        "max_pos": max_pos,
        "cap_pct": cap_pct,
        "over_max_pos": over,
        "keep_n": keep_n,
        "drop_n": n - keep_n,
        "keep_codes": [r.get("ts_code") for r in keep],
        "drop_codes": [r.get("ts_code") for r in drop],
        "total_target_w_pct": _sum_w(rows),
        "keep_target_w_pct": _sum_w(keep),
        # ★ 超上限的判据用「截断后」的目标权重 —— 截断本身就是化解手段，
        #   用未截断的合计去判会永远为真、失去意义。
        "over_cap_pct": bool(cap_pct > 0 and _sum_w(keep) > cap_pct),
        "capital_considered": bool(capital and capital > 0),
    }


# ============================================================ 数据新鲜度门
def _refresh_daily_if_stale(codes: list[str], date: str) -> int:
    """日线缓存终点 < date 的票，从 tushare **现取并补写** data/daily/<code>.json。

    ★ 2026-11-05 修 bug：`data/daily/` 与 `data/panorama/`（原 artifacts/panorama/）是**两套缓存**——
      panorama_fetch 写后者，playbook 读前者。选股链路只在"该票被筛中"时才更新前者，
      于是同一批票隔日复用时缓存停在 T-2，playbook 的新鲜度闸门直接 fail-closed
      （实测 12 只里 9 只停在 20261103，而 tushare 已有 20261104）。
      本函数只补**缺的那几天**，不改历史行；文件未冻结（无 .fingerprint），可安全重写。
    返回补写的票数。
    """
    n_fixed = 0
    try:
        from config.settings import tushare_token
        import tushare as _ts
        pro = _ts.pro_api(tushare_token())
    except Exception as _e:  # noqa: BLE001
        print(f"[playbook] ⚠ 补数据时无法初始化 tushare（{type(_e).__name__}）", file=sys.stderr)
        return 0
    for c in codes:
        f = DAILY_DIR / f"{c.replace('.', '_')}.json"
        rows = _load_json(f, []) if f.exists() else []
        rows = rows if isinstance(rows, list) else (rows.get("rows") or [])
        last = str(rows[-1].get("trade_date", "")) if rows else ""
        if last and last >= date:
            continue
        try:
            start = last or "20240101"
            df = pro.daily(ts_code=c, start_date=start, end_date=date)
        except Exception:  # noqa: BLE001
            continue
        if df is None or not len(df):
            continue
        new = df.sort_values("trade_date").to_dict("records")
        # 去掉与末行重复的那一天，再追加
        new = [r for r in new if str(r.get("trade_date")) > last]
        if not new:
            continue
        # 统一字段为字符串日期 + float 数值（与既有缓存同构）
        for r in new:
            r["trade_date"] = str(r["trade_date"])
        try:
            DAILY_DIR.mkdir(parents=True, exist_ok=True)
            with open(f, "w", encoding="utf-8") as fh:
                json.dump(rows + new, fh, ensure_ascii=False, default=str)
            n_fixed += 1
        except OSError as _e:
            print(f"[playbook] ⚠ 补写 {c} 失败（{type(_e).__name__}）", file=sys.stderr)
    if n_fixed:
        print(f"[playbook] ↻ 已补 {n_fixed} 只票的日线至 {date}", file=sys.stderr)
    return n_fixed


def _freshness_check(date: str, pick: dict) -> dict:
    """核对三类派生物的数据终点是否 ≥ 目标交易日。

    只读，不修正。返回 {"problems": [...], "detail": {...}}。
    ★ 判据是「**真实数据终点**」，不是「文件存在」也不是 mtime ——
      本项目实测过一次 `ladder_20260930.json` 是 0 涨停（抓取失败）的版本，
      文件存在、能解析、字段齐全，但内容无效。
    """
    problems: list[str] = []
    detail: dict = {}

    # 1) 涨停梯队：内部基础日 + 涨停家数是否为 0
    # ★★ 2026-11-05（P0-1 的连带修复）：当日梯队在「日线已发布但 limit_list_d 尚未发布」
    #   的窗口（约 17:00–19:30）必然缺失。此时**回退最近一期并明确标注滞后**，
    #   而不是 fail-closed —— 否则每晚这段窗口都出不了计划书。
    #   与报告层 `_ladder_src()` 的口径一致。仅当**完全没有任何梯队**时才报错。
    _lad_fp = LADDER_DIR / f"ladder_{date}.json"
    _lad_lag = 0
    if not _lad_fp.exists():
        _cand = sorted(LADDER_DIR.glob("ladder_*.json"))
        _cand = [x for x in _cand if not x.name.endswith(".fingerprint")]
        if _cand:
            _lad_fp = _cand[-1]
            try:
                from datetime import datetime as _dtp
                _d0 = _lad_fp.stem.replace("ladder_", "")
                _lad_lag = (_dtp.strptime(date, "%Y%m%d") - _dtp.strptime(_d0, "%Y%m%d")).days
            except ValueError:
                _lad_lag = 0
    lad = _load_json(_lad_fp, {}) or {}
    ov = lad.get("overview", {}) or {}
    base = str(lad.get("base_date") or "")
    n_lu = ov.get("total_limit_up", 0)
    detail["ladder"] = {"base_date": base, "total_limit_up": n_lu,
                        "max_boards": ov.get("max_boards", 0),
                        "file": _lad_fp.name, "lag_days": max(_lad_lag, 0)}
    if not lad:
        problems.append(f"ladder_{date}.json 不存在且无任何历史梯队 → 环境闸门的涨停判据不可用")
    elif _lad_lag > 0:
        print(f"[playbook] ⚠ 当日梯队未发布（limit_list_d 滞后）⇒ 回退 {_lad_fp.name}"
              f"（落后 {_lad_lag} 天）", file=sys.stderr)
    else:
        if base and base != date:
            problems.append(f"ladder 内部基础日 {base} ≠ 目标 {date}")
        if n_lu == 0:
            problems.append("ladder 涨停家数为 0 → 极可能是抓取失败（本项目实测过）")

    # 2) 选股结果：内部声明的日期
    dcl = str(pick.get("date") or pick.get("base_date") or "")
    detail["pick_date"] = dcl
    if dcl and dcl != date:
        problems.append(f"theme_pick 内部日期 {dcl} ≠ 目标 {date}")

    # 3) 个股日线缓存的**最后一根 K 线**
    codes = sorted({str(p["ts_code"])
                    for b in (pick.get("themes", {}) or {}).values()
                    for p in (b.get("picks", []) or []) if p.get("ts_code")})
    stale, missing = [], []
    for c in codes:
        f = DAILY_DIR / f"{c.replace('.', '_')}.json"
        if not f.exists():
            missing.append(c)
            continue
        rows = _load_json(f, [])
        rows = rows if isinstance(rows, list) else (rows.get("rows") or [])
        if not rows:
            missing.append(c)
            continue
        if str(rows[-1].get("trade_date", "")) < date:
            stale.append({"code": c, "last": str(rows[-1].get("trade_date", ""))})
    detail["daily"] = {"n": len(codes), "stale": stale, "missing": missing}
    if stale:
        problems.append(f"{len(stale)} 只票的日线缓存终点 < {date}（价位算的是旧 K 线）："
                        + ", ".join(f"{s['code']}→{s['last']}" for s in stale[:5]))
    if missing:
        problems.append(f"{len(missing)} 只票没有日线缓存：{missing[:5]}")

    return {"problems": problems, "detail": detail}


def _fmt_gate(g: dict) -> str:
    """环境闸门区块：逐条判据（命中/未命中 + 实测值）+ 档位结论（最多并发/仓位上限）。

    ★ 判定规则必须写在页面上：任一「防守」命中即防守 → 否则看「高潮/缩量」定中性
      → 全部未命中才进攻。不写规则，读者无法判断这个档位是怎么来的。
    """
    rows = []
    for c in g["checks"]:
        pill = ('<span class="pill p-bad">命中</span>' if c["hit"]
                else '<span class="pill p-mute">未命中</span>')
        rows.append(f'<tr><td>{c["name"]}</td><td>{pill}</td><td class="mono">{c["detail"]}</td></tr>')
    tier_cn = {"attack": "进攻", "neutral": "中性", "defend": "防守"}[g["tier"]]
    tp = {"attack": "p-ok", "neutral": "p-warn", "defend": "p-bad"}[g["tier"]]
    return (f'<table><thead><tr><th>判据</th><th>结果</th><th>实测值</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
            f'<div class="note"><span class="t">判定</span>'
            f'档位 <span class="pill {tp}">{tier_cn}</span> '
            f'→ 最多并发 <b>{g["max_pos"]}</b> 笔，总仓位上限 <b>{g["cap_pct"]:.0f}%</b>。'
            f'（判据：任一「防守」条件命中即防守；否则看「高潮/缩量」是否命中定中性；'
            f'全部未命中才进攻）</div>')


def _fmt_orders(o: dict, capital: float, budget: dict | None = None) -> str:
    """下单清单表（11 列）：标的/题材/现价/买区/止损/止盈/距离/下单量/止损亏损。

    ★ 本金口径分三支，绝不能混：
      `--capital 0`（默认，不考虑本金）→ 只给目标权重 + 1 手所需本金；
      `shares<=0`（1 手即超仓）→ 明确写「1 手即超仓」并给出所需本金；
      否则 → 股数 + 金额 + 权重。
      把「不考虑本金」显示成「0 股 ¥0」会被读成「放不下」。
    """
    b = budget or {}
    cap_considered = bool(capital and capital > 0)
    drop_codes = set(b.get("drop_codes") or [])
    rows = []
    for i, r in enumerate(o["rows"], 1):
        if not cap_considered:
            # ★ 默认 --capital 0：不按本金算股数，shares/w_pct 恒为 0。
            #   这里若照旧显示「0 股 ¥0（0.0%）」会读成「放不下」，
            #   实际是「用户选择不考虑本金」。改用目标权重 + 1 手所需本金。
            note = (f'<span class="pill p-info">目标 {r["w_target_pct"]:.1f}%</span> '
                    f'1 手需 ≥ ¥{r["need_capital"]:,.0f}')
        elif r["shares"] <= 0:
            note = (f'<span class="pill p-mute">1 手即超仓</span> '
                    f'需本金 ≥ ¥{r["need_capital"]:,.0f}')
        else:
            note = (f'<span class="pill p-info">{r["shares"]} 股</span> '
                    f'¥{r["amount"]:,.0f}（{r["w_pct"]:.1f}%）')
        if r["ts_code"] in drop_codes:
            note += ' <span class="pill p-bad">超并发上限·放弃</span>'
        zone = (f'{r["buy_low"]} ~ {r["buy_high"]}'
                + ('　<span class="pill p-warn">整段在现价上方</span>'
                   if r["buy_low"] > r["last_close"] else ''))
        if cap_considered:
            loss_cell = (f'¥{r["loss_at_stop"]:,.0f}<br>'
                         f'<span style="font-size:11px">账户 {r["loss_pct_of_acct"]:.2f}%</span>')
        else:
            # 本金=0 ⇒ 金额口径无意义，如实留空而不是写 ¥0
            loss_cell = ('<span style="color:#6e7681">—</span><br>'
                         '<span style="font-size:11px">不考虑本金</span>')
        rows.append(
            f'<tr><td class="num">{i}</td>'
            f'<td><b>{r["name"]}</b><div class="mono" style="color:#6e7681">{r["ts_code"]}</div></td>'
            f'<td>{r["theme"]}'
            + (f'　<span class="pill p-ok">×{r["theme_hits"]} 题材</span>'
               if int(r.get("theme_hits") or 1) >= 2 else '')
            + f'<div style="color:#6e7681;font-size:11px">{r["stage_cn"]}</div>'
            + ('<div style="color:#3fb950;font-size:11px">同时属：'
               + '、'.join(x for x in (r.get("themes_all") or [])
                           if str(x) != str(r["theme"])) + '</div>'
               if int(r.get("theme_hits") or 1) >= 2 else '')
            + '</td>'
            f'<td class="num">{r["last_close"]}</td>'
            f'<td class="num">{zone}</td>'
            f'<td class="num hl-green">{r["stop_loss"]}</td>'
            f'<td class="num hl-red">{r["take_profit_1"]}</td>'
            f'<td class="num">{r["risk_pct"]:.1f}%</td>'
            f'<td class="num">{r["reward_pct"]:.1f}%</td>'
            f'<td>{note}</td>'
            f'<td class="num" style="color:#8b949e">{loss_cell}</td></tr>')
    return ('<table><thead><tr><th>#</th><th>标的</th><th>题材/阶段</th><th>现价</th>'
            '<th>买区（在 buy_high 挂限价）</th><th>止损</th><th>止盈</th>'
            '<th>止损距离</th><th>止盈距离</th><th>下单</th><th>触发止损的亏损</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table>')


def _fmt_themes(o: dict) -> str:
    """题材表：阶段/可买/来源（涨停梯队 vs 消息）与确认路径。

    ★ 「消息」来源的题材要多显示 `news_count / news_strong / news_labels` ——
      它说明的是「政策力度够但当日无涨停确认」，与梯队来源性质不同。
    """
    rows = []
    for t in o.get("themes", []):
        pill = ('<span class="pill p-ok">可买</span>' if t["buy_allowed"]
                else '<span class="pill p-bad">不买</span>')
        # ★ 来源与确认路径（消息驱动 vs 涨停梯队）
        src = t.get("theme_source") or "—"
        route = t.get("confirm_route") or ""
        if "消息" in str(src):
            nc, ns = t.get("news_count", 0), t.get("news_strong", 0)
            labs = "、".join(t.get("news_labels") or [])
            src_cell = (f'<span class="pill p-ok">{src}</span>'
                        f'<div class="mono" style="color:#6e7681;font-size:11px">'
                        f'{route} · {nc}条/强{ns}{" · " + labs if labs else ""}</div>')
        else:
            src_cell = f'<span style="color:#8b949e">{src}</span>'
        rows.append(
            f'<tr><td><b>{t["theme"]}</b></td><td>{pill}</td>'
            f'<td>{src_cell}</td>'
            f'<td>{t["stage_cn"]}</td>'
            f'<td class="num">{t["limit_count"]}</td>'
            f'<td class="num">{t["max_boards"]}</td>'
            f'<td class="num">{t["vol_ratio"]}</td>'
            f'<td class="num">{t.get("n_cand", t["n_picks"])} → {t.get("n_pool", t["n_picks"])}'
            f' → {t.get("n_selected", t["n_picks"])}</td></tr>')
    return ('<table><thead><tr><th>题材</th><th>闸门</th><th>题材来源 / 确认路径</th>'
            '<th>阶段</th><th>涨停家数</th><th>最高板</th><th>5日/20日量比</th>'
            '<th>候选 → 可下单 → 入选</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table>'
            '<div class="note" style="margin-top:8px">'
            '「候选」列 = <b>低吸路径</b>的候选数。注意它本身已经是 '
            '<code>engine/theme_pick --top 3</code> 在低吸层抽样后的结果（3 只），'
            '不是全部合格数 —— 但因为 <code>stable_sample</code> 是「按 sha1 升序取前 k」，'
            '<code>stable_sample(stable_sample(Q,3),1) == stable_sample(Q,1)</code>，'
            '所以<b>本层再抽 1 只与直接从全部合格候选里抽 1 只是同一只股票</b>。'
            '（合格总数可在 <code>data/levels/low_absorb_&lt;date&gt;.json</code> 的 '
            '<code>total_qualified</code> 里查。）</div>')


def _fmt_sampling_note(o: dict) -> str:
    """★ P0-1（2026-10-03）：把「每题材挂几只」的口径与依据写在清单正上方。

    这一节存在的理由：`build_orders` 会按题材抽样，**读者必须知道被抽掉了哪些**，
    否则看到「候选池 6 → 入选 1」会以为是过滤规则变了。被抽掉的票在第六节
    「被过滤清单」里逐条列出（原因写「同题材已确定性抽样选出 …」）。
    """
    s = o.get("sampling") or {}
    if not s:
        return ""
    pt = s.get("per_theme")
    route = s.get("pool_route", "—")
    if pt and pt > 0:
        head = f'本日<b>每个题材只挂 {pt} 只</b>'
        why = (f'与回测定稿口径对齐 —— 回测造计划用的是 '
               f'<code>{s.get("backtest_ref", "")}</code>，'
               f'即每个题材确定性抽样 {pt} 只。此前线上**没有按题材筛选**，'
               f'只做全局并发上限截断，实测 20260930 出 14 只 / 6 个题材 = 2.33 只/题材。')
    else:
        head = '本日<b>未按题材抽样</b>（<code>--per-theme 0</code>）'
        why = ('这是**未对齐回测**的旧口径：每题材候选数不受限，只做全局并发上限截断。'
               '回测定稿用的是每题材 1 只。')
    how = (f'抽样用 <code>quant/screen/sampling.stable_sample</code>'
           f'（sha1 稳定排序，可复现、不偏向交易所前缀、<b>不使用任何打分</b>）—— '
           f'因为「按分数取 Top-N」在 3 个候选源 × 3 个 N 上实测<b>全部为负</b>。'
           f'候选池取<b>{route}</b>路径：「强势股/含涨停身位」不在回测候选宇宙里'
           f'（回测 <code>la_check</code> 已按涨幅上限把涨停股剔除），故不进挂单池。')
    tail = ('顺序是<b>先过完入场过滤、再抽样</b>：候选必须先过可下单闸门'
            '（止损距离 ≤ 30% ∧ 止盈距离 ≥ 10%），再从「可下单」的那些里抽；'
            '抽完<b>不回填</b>，该题材当天就这些。'
            '回测的候选池同样是「已过完入场过滤」的集合'
            '（非涨停 ∧ 过 7 条低吸门槛），抽样也在过滤之后 —— <b>两边顺序一致</b>。'
            '上表的「候选 → 可下单 → 入选」三列就是这条过滤链的逐题材账。')
    return (f'<div class="note hot"><span class="t">挂单池口径：{head}</span>'
            f'{why}<br>{how}<br>{tail}</div>')


def _fmt_news_src_summary(o: dict) -> str:
    """题材来源摘要（第 0 条）。"""
    ths = o.get("themes", [])
    n_news = sum(1 for t in ths if "消息" in str(t.get("theme_source") or ""))
    n_ld = sum(1 for t in ths if str(t.get("theme_source") or "") == "涨停梯队")
    n_both = sum(1 for t in ths if str(t.get("theme_source") or "") == "消息+涨停梯队")
    # ★ 2026-10-01：放行路径已改为默认关闭（fail-closed）。这里要判「**实际被放行**」，
    #   而不是「是强信号且当日 0 涨停」—— 后者会把「0 涨停因此被正确拦下」的题材
    #   也算进来（实测 20260930 的银行就被误计 1 个）。真正的放行特征是：
    #   强信号路由 ∧ 当日无涨停 ∧ **buy_allowed=False 却仍产出了候选**（即被强制放行）。
    n_strong_relax = sum(
        1 for t in ths
        if t.get("confirm_route") == "消息-强信号"
        and t.get("limit_count", 0) == 0
        and not t.get("buy_allowed", False)
        and (t.get("n_picks", 0) or 0) > 0)
    _relax_note = (
        f'<div class="mono" style="color:#d29922;font-size:11px">'
        f'⚠ 强信号放行（未等涨停）{n_strong_relax} 个 —— **未经验证的激进路径**'
        f'（样本外回测显示无正增量）</div>'
        if n_strong_relax else
        '<div class="mono" style="color:#6e7681;font-size:11px">'
        '入池一律走量价闸门（fail-closed）：消息只提供题材，仍需涨停确认</div>')
    return (f'消息驱动 <b>{n_news}</b> 个题材'
            f'（其中双来源 {n_both} 个）｜涨停梯队 {n_ld} 个'
            f'{_relax_note}')


def _fmt_news_evidence(o: dict) -> str:
    """消息驱动的政策依据（逐题材列出命中的政策标签与代表消息）。"""
    items = []
    for t in o.get("themes", []):
        if "消息" not in str(t.get("theme_source") or ""):
            continue
        labs = t.get("news_labels") or []
        if not labs:
            continue
        samp = (t.get("news_samples") or [])
        s0 = samp[0] if samp else ""
        relax = (t.get("confirm_route") == "消息-强信号" and t.get("limit_count", 0) == 0)
        badge = ('<span class="pill p-bad">强信号放行·未等涨停</span>' if relax
                 else '<span class="pill p-ok">有涨停确认</span>')
        items.append(
            f'<tr><td><b>{t["theme"]}</b></td>'
            f'<td class="num">{t.get("news_count",0)}</td>'
            f'<td class="num">{t.get("news_strong",0)}</td>'
            f'<td>{"、".join(labs)}</td>'
            f'<td>{badge}</td>'
            f'<td style="color:#8b949e;font-size:12px">{s0}</td></tr>')
    if not items:
        return ""
    return (
        '<h3>政策依据 —— 消息驱动的题材凭什么入选</h3>'
        '<div class="lead">这些题材不是从涨停梯队里来的，而是从政策/利好消息映射来的。'
        '「强信号放行」指政策力度足够、但当日尚无涨停确认 —— <b>该分支尚未经回测验证</b>。</div>'
        '<table><thead><tr><th>题材</th><th>政策消息数</th><th>强信号数</th>'
        '<th>命中政策工具/标签</th><th>确认状态</th><th>代表消息</th></tr></thead>'
        f'<tbody>{"".join(items)}</tbody></table>')


def _fmt_dropped(o: dict) -> str:
    """被过滤候选表（标的/题材/**过滤原因**）。空则明说「本次没有」而不是留白。"""
    rows = []
    for r in o["dropped"]:
        rows.append(
            f'<tr><td><b>{r.get("name","")}</b><div class="mono" style="color:#6e7681">'
            f'{r.get("ts_code","")}</div></td>'
            f'<td>{r.get("theme","")}</td>'
            f'<td class="mono" style="color:#8b949e">{r.get("drop_reason","")}</td></tr>')
    if not rows:
        return '<div class="note good">本次没有被过滤的候选。</div>'
    return ('<table><thead><tr><th>标的</th><th>题材</th><th>过滤原因</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def render(d: dict) -> str:
    """渲染计划书 HTML（自包含、零外链），第七节的结论数字**全部现算**。

    ★ 现算的来源是 `_sweep_stats()`；取不到就显示「—」，**绝不回退到硬编码数字** ——
      旧版曾把过期结论写死在模板里，看起来像当期数据。
    """
    g, o, capital = d["gate"], d["orders"], d["capital"]
    b = d.get("budget") or compute_budget(g, o, capital)
    # ★ 2026-10-01（P1-3）：第七节的结论数字**全部现算**（见 _sweep_stats）。
    #   取不到扫参结果时 T 为空字典 ⇒ 模板显示「—」，绝不回退到旧硬编码数字。
    _sw = _sweep_stats()
    T: dict = (_sw or {}).get("txt") or {}
    tier_cn = {"attack": "进攻", "neutral": "中性", "defend": "防守"}[g["tier"]]
    rows = o["rows"]
    cap_considered = bool(b.get("capital_considered"))
    # ★ --capital 0 是**默认**口径：此时 shares / w_pct 恒为 0，
    #   把 0 当「1 手即超仓」或「未触顶」都错。改走目标权重口径。
    n_ok = len([r for r in rows if r["shares"] > 0]) if cap_considered else len(rows)
    tot_w = (sum(r["w_pct"] for r in rows) if cap_considered
             else float(b.get("keep_target_w_pct") or 0))
    tot_loss = sum(r["loss_at_stop"] for r in rows)
    # ★ 2026-11-14 修 P0：--capital 0（默认）时 loss_pct_of_acct 恒 0 ⇒ 交付件写「合计亏损 ¥0 / 0.00%」。
    #   改用与本金无关的 est_loss_pct_of_acct（目标权重 × 止损距离），金额只在给了本金时展示。
    tot_loss_pct = sum(float(r.get("est_loss_pct_of_acct") or 0) for r in rows)
    over_pos = bool(b.get("over_max_pos"))
    max_risk = max((float(r.get("risk_pct") or 0) for r in rows), default=0.0)
    gap = g["gap"]
    nxt = "节后首个交易日"
    date = d["date"]
    # ★ 2026-11-14：数据未就绪（T-1 回退）在报告顶部显式标注，不靠读者猜。
    _pending = str(d.get("data_pending_date") or "")
    _pending_banner = (
        f'<div class="note hot"><span class="t">数据未就绪 · 口径为 T-1</span>'
        f'今日（{_pending}）日线尚未发布，本计划书按 **T-1（{date}）** 口径生成；'
        f'「0 只可下单」可能只是数据没到，不是策略结论。</div>'
        if _pending else "")

    if over_pos:
        budget_note = (f'<br>★ 并发上限 <b>{b["max_pos"]}</b> 笔，清单 <b>{b["n_candidates"]}</b> 只'
                       f'→ 超 <b>{b["drop_n"]}</b> 只。按距 MA20 升序'
                       f'（＝同样 1% 账户风险能放下更大仓位）取前 <b>{b["keep_n"]}</b> 只，'
                       f'其余在表中标「超并发上限·放弃」。')
    else:
        budget_note = ''
    if cap_considered:
        stand_v, stand_d = (f'{n_ok} 只',
                            f'清单共 {len(rows)} 只过闸门，其中 {len(rows) - n_ok} 只'
                            f'因最小 1 手超过单笔仓位放不下（需要更大本金）。')
        w_v, w_d = (f'{tot_w:.0f}%',
                    f'档位上限 {g["cap_pct"]:.0f}%，清单合计 {tot_w:.0f}%'
                    f'{"，未触顶 → 按清单全下" if tot_w <= g["cap_pct"] else "，已超上限 → 需按优先级截断"}。'
                    f'{budget_note}')
        loss_v, loss_d = (f'−{tot_loss_pct:.1f}%',
                          f'清单 {len(rows)} 只**同时**触发止损时合计亏 ¥{tot_loss:,.0f}。'
                          f'这是相关性=1 的极端情形，不是期望值。')
    else:
        stand_v, stand_d = (f'{n_ok} 只',
                            f'清单共 {len(rows)} 只过闸门。<b>当前为「不考虑本金」口径'
                            f'（--capital 0，默认）</b>：只给价位与风险/收益距离，'
                            f'不输出股数与金额，故不显示「放不下 / 放得下」。')
        w_v, w_d = (f'{tot_w:.0f}%',
                    f'档位上限 {g["cap_pct"]:.0f}%；单笔权重上限 '
                    f'{b["per_pos_cap_pct"]:.0f}%，按<b>目标权重</b>合计 {tot_w:.0f}%'
                    f'（与本金无关）。{budget_note}')
        loss_v, loss_d = (f'单笔 ≤{max_risk:.1f}%',
                          f'不考虑本金 ⇒ 无金额口径。上表每行的「止损距离」即'
                          f'买入到止损占买入价的比例（最大 {max_risk:.1f}%）；'
                          f'止损距离越小，同样风险预算能放的仓位越大。')

    grid = [
        ("环境档位", f'{tier_cn}',
         f'最多并发 <b>{g["max_pos"]}</b> 笔、总仓位上限 <b>{g["cap_pct"]:.0f}%</b>。'
         f'触发的防守条件：' +
         "、".join(c["name"] for c in g["checks"]
                   if c["hit"] and c["name"] in ("上证空头排列", "长假休市 ≥ 5 天")) +
         "。"),
        ("可下单标的", stand_v, stand_d),
        ("清单目标仓位", w_v, w_d),
        ("最坏情况亏损", loss_v, loss_d),
    ]
    cards = "".join(
        f'<div class="card"><div class="k">{k}</div><div class="v">{v}</div>'
        f'<div class="d">{t}</div></div>' for k, v, t in grid)

    # ★ 2026-11-14：金额口径只在给了本金时展示；否则只给百分比（见 tot_loss_pct 注释）。
    _loss_amt = (f"合计亏损 <b>¥{tot_loss:,.0f}</b>，约占账户 <b>{tot_loss_pct:.2f}%</b>"
                 if cap_considered else
                 f"合计亏损约占账户 <b>{tot_loss_pct:.2f}%</b>（--capital 0 ⇒ 不给金额口径）")
    if POSITION_MODE == "equal_weight":
        sizing_html = f"""<h2>五、资金管理 —— {MAX_POS} 仓等权，每仓 {EQUAL_WEIGHT_PCT:.2f}% <span class="en">sizing</span></h2>
    <div class="note"><span class="t">公式（与你确认的线上口径 / 短持有回测同源）</span>
    <code>单笔仓位 = 100% ÷ 最大并发 {MAX_POS} = {EQUAL_WEIGHT_PCT:.2f}%</code><br>
    单笔最大亏损 = 仓位 × 止损距离；止损距离 50% → 账户约 {EQUAL_WEIGHT_PCT*0.5:.1f}%。
    <b>这不是“每笔只亏 1%”的风险定仓，而是 3 仓等权。</b>
    </div>
    <div class="note hot"><span class="t">必须知道的尾部风险</span>
    清单 {len(rows)} 只如果<b>同时</b>触发止损（大盘系统性下跌时会发生 —— 它们高度相关），
{_loss_amt}。
    等权口径下单笔最大亏损随止损距离放大，必须靠总仓位/环境档位控制，不能按 1% 风险预算理解。
    </div>

    """
    else:
        sizing_html = f"""<h2>五、资金管理 —— 每笔只冒险 1% <span class="en">sizing</span></h2>
    <div class="note"><span class="t">公式（固定分数风险法）</span>
    <code>单笔股数 = floor( 账户 × {RISK_PER_TRADE_PCT:.0f}% ÷ (挂单价 − 止损价) ÷ 100 ) × 100</code><br>
    等价写法：<code>单笔仓位 = {RISK_PER_TRADE_PCT:.0f}% ÷ 止损距离</code>，上限 5%。
    <b>单笔最大亏损锁定在账户的 {RISK_PER_TRADE_PCT:.0f}% 左右。</b>
    </div>
    <div class="note hot"><span class="t">必须知道的尾部风险</span>
    清单 {len(rows)} 只如果<b>同时</b>触发止损，{_loss_amt}。
    </div>

    """

    _html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>交易计划书 · {date} 收盘生成，{nxt}执行</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">QUANT-DRAGON · 可执行交易计划书</div>
  <h1>买什么、什么价、亏多少、买多少</h1>
  <div class="sub">基准数据 <b>{date} 收盘</b>，{nxt}（{nxt == "节后首个交易日" and "休市 " + str(gap) + " 天" or ""}）开始挂单。
  所有价位由 <code>quant/screen/levels.py::compute_levels</code> 算出 —— 与回测**同一份代码**。</div>
  <div class="meta">
    <span><b>账户本金</b> ¥{capital:,.0f}</span>
    <span><b>环境档位</b> {tier_cn}</span>
    <span><b>最多并发</b> {g["max_pos"]} 笔</span>
    <span><b>总仓位上限</b> {g["cap_pct"]:.0f}%</span>
    <span><b>生成</b> {d.get("generated_at", "")}</span>
  </div>
</header>

{_pending_banner}
<div class="note" style="background:#3d1d1d;border:1px solid #8b2c2c;border-left:5px solid #f85149">
<b>⚠️ 本计划书的「环境档位 / 仓位上限」来自回测，而回测的绝对收益数字不可当作实盘预期。</b>
回测用 <code>ths_member</code> 的<b>当前</b>成分股套历史 ⇒ 系统性乐观偏差，
只有「配置之间的相对排序」可用。<b>可信的是规程本身</b>：挂单价怎么定、止损放哪、
每笔下多少、什么情况不下单 —— 这些是可以照着执行的；<b>收益预期不可以</b>。
</div>

{_fmt_provenance(d)}

<h2>零、动作摘要 <span class="en">do this</span></h2>
<div class="grid g4">{cards}</div>
<div class="note hot"><span class="t">节前最后一天（{date}）的动作</span>
<b>不新增仓位。</b>理由不是统计结论，是机制：本策略的止损是**盘中触发**的，而
{date} 之后休市 {gap} 天，这期间该保护完全失效 —— 持仓等于裸露 8 天的跳空风险。
所以动作是：<b>已有持仓保留（不主动卖，因为卖出规则没触发）；新单全部等到下一个交易日再挂。</b>
</div>

<h2>一、环境闸门 —— 为什么是「{tier_cn}」而不是满仓 <span class="en">position gate</span></h2>
<div class="lead">规则写死在 <code>scripts/build_playbook.py::ENV_POLICY</code>，是**政策**不是拟合参数：
判据全部来自当日可复算的数据，换任何一天都能重跑出同一个答案。</div>
{_fmt_gate(g)}

<h2>二、选股规则 —— 可复现的条件，不是「感觉」<span class="en">screen</span></h2>
<div class="lead">以下每一条都对应代码里的一次判断，没有任何人工挑选。</div>
<table><thead><tr><th>#</th><th>条件</th><th>阈值 / 实现</th><th>本次结果</th></tr></thead><tbody>
<tr><td class="num">0</td><td><b>题材来源</b><br><span class="mono">（2026-09-30 新增）</span></td>
  <td class="mono">quant/news/theme_map.py（政策/利好 → 题材）<br>
      ∪ quant/limit_up/engine.py（涨停梯队）<br>
      消息题材优先排序</td>
  <td>{_fmt_news_src_summary(o)}</td></tr>
<tr><td class="num">1</td><td>股票池</td>
  <td class="mono">主板（600/601/603/605/000/001/002/003）且非 ST</td>
  <td>排除科创/创业/北交所</td></tr>
<tr><td class="num">2</td><td>题材阶段闸门</td>
  <td class="mono">quant/limit_up/stage.py::classify → 仅「启动期/发酵期」可买</td>
  <td>见下表（本日 {sum(1 for t in o.get("themes", []) if t["buy_allowed"])} 个题材可买）</td></tr>
<tr><td class="num">3</td><td>七条硬门槛</td>
  <td class="mono">scripts/low_absorb.py::find_low_absorb<br>
      涨幅 / 换手 / 成交额 / 流通市值 / 五日均额 / 均线位置 / 非一字板</td>
  <td>逐条过滤，见「被过滤清单」</td></tr>
<tr><td class="num">4</td><td>可下单闸门（风险预算）</td>
  <td class="mono">止损距离 ≤ 30% 且 止盈距离 ≥ 10%</td>
  <td><b>不过 rr 闸门</b> —— rr 实测无正向区分度，已降级为展示字段</td></tr>
<tr><td class="num">5</td><td>买区</td>
  <td class="mono">锚定近端最强支撑 ±0.4/0.5×ATR，夹在现价下方</td>
  <td>见执行清单</td></tr>
<tr><td class="num">6</td><td>止损</td>
  <td class="mono">买区中值 − 6×ATR(14, Wilder)</td>
  <td>灾难止损；结构位降级为**参考位**</td></tr>
<tr><td class="num">7</td><td>止盈</td>
  <td class="mono">买区中值 + 6×ATR，触及**一次性清仓**</td>
  <td>两段式已在实测中劣于单段，故不分两段</td></tr>
</tbody></table>
<h3>本次题材闸门结果（{date}）</h3>
{_fmt_themes(o)}
{_fmt_news_evidence(o)}

<h2>三、执行清单 —— 照着挂单 <span class="en">order list</span></h2>
<div class="note"><span class="t">下单方式（与回测逐字一致）</span>
在 <b>buy_high</b> 挂限价买单，有效期 <b>3 个交易日</b>。<br>
成交价 = <code>min(当日开盘价, buy_high)</code> —— 开盘就在买区内则按开盘价成交，
否则等回踩到 buy_high 才成交。<b>挂不到就不成交</b>（回测实测成交率 66.9%，这是挂单口径的真实代价）。<br>
一字涨停挂不进、当日成交额低于 5000 万元不顺延、停牌顺延。
</div>
{_fmt_sampling_note(o)}
{_fmt_orders(o, capital, b)}

<h2>四、卖出规则 —— 三个条件，先触发先执行 <span class="en">exit</span></h2>
<table><thead><tr><th>优先级</th><th>条件</th><th>动作</th><th>说明</th></tr></thead><tbody>
<tr><td class="num">1</td><td>开盘跌破止损价</td><td>开盘价全部清仓</td>
  <td>跳空缺口直接认损，不等盘中</td></tr>
<tr><td class="num">2</td><td>开盘高于止盈价</td><td>开盘价全部清仓</td>
  <td>跳空高开即落袋</td></tr>
<tr><td class="num">3</td><td>盘中触及止损价</td><td>按止损价全部清仓</td>
  <td>同日同时触及止盈与止损时，<b>按先止损处理</b>（保守假设）</td></tr>
<tr><td class="num">4</td><td>盘中触及止盈价</td><td>按止盈价全部清仓</td>
  <td>一次性清仓，不分两段</td></tr>
<tr><td class="num">5</td><td>持有满 120 个交易日</td><td>收盘价清仓</td>
  <td>兜底；一字跌停卖不掉则顺延</td></tr>
</tbody></table>
<div class="note warnc"><span class="t">另外一条不看价钱的规则</span>
题材从「发酵期」转入<b>高潮期/退潮期</b>时，不论盈亏减仓 —— 这条是题材生命周期的判断，
由 <code>quant/limit_up/stage.py</code> 每日给出，与个股价位无关。
</div>

{sizing_html}

<h2>六、被过滤掉的 —— 为什么这几只不买 <span class="en">rejected</span></h2>
<div class="lead">过滤本身就是风控。这一节列出被系统挡在门外、但你可能自己会想买的标的。</div>
{_fmt_dropped(o)}

<h2>七、这套方案的实证边界 —— 它不是一台赚钱机器 <span class="en">honest bounds</span></h2>
<div class="lead">下面是这套参数在 {T.get('win_start', '—')} ~ {T.get('win_end', '—')}（{T.get('win_days', '—')} 个交易日）组合层回测里的实测分布。
把全部离场几何 × 2 种挂单池大小全部列出，因为<b>只看最优那个会把预期抬到不现实的高度</b>。</div>
{_fmt_sweep()}
<div class="note hot"><span class="t">必须读的四条限定（这一节比上面所有内容都重要）</span>
① <b>不要按上表冠军做心理预期。</b>冠军出现在「挂单池 1 只/题材」那一列（{T.get('live1', '—')}）；
线上实际是 3 只/题材（<code>engine/theme_pick.py --top 3</code>），对应 <b>{T.get('live2', '—')}</b>。
<b>全部 {T.get('n', '—')} 个观测的中位是 {T.get('med', '—')}，
与上证 {T.get('bench', '—')} 基本持平，跑赢指数的只有 {T.get('beat_ratio', '—')} —— 等于抛硬币。</b><br>
② <b>名次会翻转。</b>{T.get('live_label', '')} 在挂单池 1 只时是 {T.get('live1', '—')}，
换成 3 只后掉到 {T.get('live2', '—')}。全部观测的收益跨度是 {T.get('x_lo', '—')} ~ {T.get('x_hi', '—')}。
<b>这是小样本噪声的特征，不存在稳定的参数高原。</b><br>
③ <b>代价是回撤。</b>策略最大回撤中位 <b>{T.get('mdd_med', '—')}</b>
（区间 {T.get('mdd_lo', '—')}~{T.get('mdd_hi', '—')}），
而上证同期最大回撤只有 <b>{T.get('bench_mdd', '—')}</b>。
<b>用更高的波动换到与指数相同的收益。</b><br>
④ 策略侧仍有未消除的前视偏差（见 <code>reports/walkforward-20260930.html</code>），
<b>绝对收益不可信</b>。可信的是<b>规程本身</b>：挂单价怎么定、止损放哪、每笔下多少、
离场谁先触发 —— 这些是确定的、可重复的、不依赖预测的。
</div>
<div class="note good"><span class="t">那这套方案到底值什么</span>
它的价值<b>不在收益，在亏损的上界</b>：止损距离（ATR 口径，随波动自适应）+ 固定分数仓位
（每笔只冒账户 {RISK_PER_TRADE_PCT:.0f}%）把单笔最坏结果锁死了。上表里
{T.get('n_pos', '—')}/{T.get('n', '—')} 个配置是正收益、单笔胜率区间 {T.get('win_lo', '—')}~{T.get('win_hi', '—')} ——
<b>交易层面确实是正的，只是复利到账户层面被波动和成本吃掉</b>（年换手 {T.get('tpy_lo', '—')}~{T.get('tpy_hi', '—')} 次）。<br>
所以定位是：<b>「如果你决定要买这批题材股，这是怎么买才不会亏掉本金的执行规程」</b>，
而不是「这套系统能帮你跑赢大盘」。两者不是一回事。
</div>

<footer>
  <span>quant-dragon · 交易计划书 · 数据日 {date} · 生成 {d.get("generated_at","")}</span>
  <span>本页所有价位是<b>风险预算</b>，不是价格预测。不构成投资建议。</span>
</footer>
</div></body></html>
"""
    # ★ 统一把模板里的 `**加粗**` 转成 <b>（见 md_bold 说明）
    return md_bold(_html)


#: 线上定稿的离场几何标签（必须与扫参 JSON 里的 label 逐字一致）
LIVE_GEOM_LABEL = "tp6/stop6·120日"


def _bench_mdd(sweep_json: dict) -> float | None:
    """基准（上证买入持有）在本窗口的最大回撤（%）。**离线**取值，绝不联网。

    取数顺序：
      ① 扫参 JSON 自己的 `benchmark_index_mdd_pct`
         （2026-10-01 起由 `backtest_plan_portfolio._bh_mdd` 落盘）；
      ② 旧扫参产物没有该字段时的兜底 —— 读同窗口的
         `portfolio_<start>_<end>.json` 的 `benchmark.max_drawdown_pct`
         （实测该文件里是 14.73，与窗口 665 天一致）。
         仅当 `days` 完全一致才采用，避免把不同窗口的基准回撤搬到一起。
      ③ 都拿不到 ⇒ 返回 None，报告显示「—」（fail-visible，不回退到旧数字）。
    """
    v = sweep_json.get("benchmark_index_mdd_pct")
    if v is not None:
        return float(v)
    w = sweep_json.get("window") or {}
    start, end, days = w.get("start"), w.get("end"), w.get("days")
    if not (start and end):
        return None
    # ★ 注意 `start` 的两种写法：回测 CLI 用 `--start 20240101`（自然日），
    #   而 sweep JSON 的 `window.start` 是**首个交易日** `20240102`。
    #   所以按 `portfolio_*_<end>.json` 通配，再用 `days` 严格对齐窗口，
    #   而不是拼一个精确文件名（初版就是这么漏掉的）。
    for p in sorted(BACKTEST_DIR.glob(f"portfolio_*_{end}.json")):
        pf = _load_json(p) or {}
        bm = pf.get("benchmark") or {}
        if days is not None and bm.get("days") not in (None, days):
            continue
        v = bm.get("max_drawdown_pct")
        if v is not None:
            return float(v)
    return None


def _sweep_stats() -> dict | None:
    """从扫参 JSON **现算**报告里要引用的全部结论数字。

    ★ 2026-10-01（P1-3）：这些数字原先**逐字硬编码**在报告模板里
      （`+87.20%` / `+16.59%` / 中位 `+27.51%` / `跑赢 8/16` / 回撤 `27.59%` /
      基准回撤 `14.73%` …）。硬编码的后果极其隐蔽：
      **报告一边展示新扫参表、一边引用旧口径的数字**，读者无从察觉 ——
      这正是审计清单里「结论数字被硬编码进推送/文档而不回扫」那一条。
      现在统一从 `plangeom_*.json` 现算；缺文件/缺字段时返回 None，
      模板显示「—」而不是继续显示旧数字（**fail-visible**）。

    返回的 `txt` 子字典里全是**已格式化好的字符串**，模板直接插值即可，
    避免在巨型 f-string 里做算术。
    """
    a = _load_json(BACKTEST_DIR / "plangeom_20240101_20260929.json")
    b = _load_json(BACKTEST_DIR / "plangeom_pt3_20240101_20260929.json")
    if not a or not a.get("results"):
        return None
    a_res = a["results"]
    b_res = (b or {}).get("results", [])
    b_map = {r["label"]: r for r in b_res}

    xs = [r["total_return_pct"] for r in a_res] + [r["total_return_pct"] for r in b_res]
    xs.sort()
    n = len(xs)
    med = (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2) if n else 0.0
    bench = float(a.get("benchmark_index_pct") or 0.0)
    n_beat = sum(1 for x in xs if x > bench)
    n_pos = sum(1 for x in xs if x > 0)

    mdds = [r["max_drawdown_pct"] for r in a_res] + [r["max_drawdown_pct"] for r in b_res]
    mdds_s = sorted(mdds)
    mdd_med = mdds_s[len(mdds_s) // 2] if mdds_s else 0.0

    live1 = next((r["total_return_pct"] for r in a_res
                  if r["label"] == LIVE_GEOM_LABEL), None)
    live2 = (b_map.get(LIVE_GEOM_LABEL) or {}).get("total_return_pct")
    # 单笔胜率区间（策略正负的「交易层面确实是正的」这句的支撑）
    wins = [r["trade_win_pct"] for r in a_res] + [r["trade_win_pct"] for r in b_res]
    # 年换手（「成本吃掉了交易层面的正收益」这句的支撑）
    tpys = [r.get("trades_per_year", 0.0) for r in a_res] + \
           [r.get("trades_per_year", 0.0) for r in b_res]
    bench_mdd = _bench_mdd(a)
    mdd_lo, mdd_hi = ((mdds_s[0], mdds_s[-1]) if mdds_s else (0.0, 0.0))

    def _p(v, sign=True):
        """百分比格式化：None → `—`；`sign=True` 带正负号（用于超额/收益差）。"""
        return "—" if v is None else (f"{v:+.2f}%" if sign else f"{v:.2f}%")

    txt = {
        "live_label": LIVE_GEOM_LABEL,
        "live1": _p(live1), "live2": _p(live2),
        "med": _p(med), "bench": _p(bench),
        "n": str(n), "n_beat": str(n_beat), "n_pos": str(n_pos),
        "beat_ratio": f"{n_beat}/{n}",
        "mdd_med": _p(mdd_med, sign=False),
        "mdd_lo": _p(mdd_lo, sign=False), "mdd_hi": _p(mdd_hi, sign=False),
        "bench_mdd": _p(bench_mdd, sign=False),
        "x_lo": _p(xs[0] if xs else None), "x_hi": _p(xs[-1] if xs else None),
        "win_lo": f"{min(wins):.0f}%" if wins else "—",
        "win_hi": f"{max(wins):.0f}%" if wins else "—",
        "tpy_lo": f"{min(tpys):.0f}" if tpys else "—",
        "tpy_hi": f"{max(tpys):.0f}" if tpys else "—",
        "eq_bench": _p(a.get("benchmark_equal_weight_pct")),
        "n_bench_codes": str(a.get("n_bench_codes", "—")),
        "win_start": (a.get("window") or {}).get("start", "—"),
        "win_end": (a.get("window") or {}).get("end", "—"),
        "win_days": str((a.get("window") or {}).get("days", "—")),
    }
    return {"a": a, "b": b, "b_map": b_map, "bench": bench, "n": n, "med": med,
            "n_beat": n_beat, "mdd_med": mdd_med, "txt": txt}


def _fmt_sweep() -> str:
    """离场几何扫参表 —— 同时列「挂单池 1 只/题材」与「3 只/题材」两列。

    ★ 两列并排是刻意的：只列一列会给人一种"参数已经调好了"的错觉。
      线上实际口径是 3 只/题材（engine/theme_pick.py --top 3），
      所以右列才是与线上对应的那一列。
    ★ 2026-10-01（P1-3）：本函数不再自己算统计量，统一用 `_sweep_stats()`
      的现算结果 —— 避免报告正文与表格各算一套、两处数字对不上。
    """
    sw = _sweep_stats()
    if sw is None:
        return '<div class="note">未找到扫参结果文件，跳过。</div>'
    a, b_map, bench = sw["a"], sw["b_map"], sw["bench"]
    t = sw["txt"]
    live = LIVE_GEOM_LABEL
    rows = []
    for r in sorted(a["results"], key=lambda x: -x["total_return_pct"]):
        lbl = r["label"]
        o = b_map.get(lbl)
        mark = (' <span class="pill p-warn">线上定稿</span>' if lbl == live else "")
        v1 = r["total_return_pct"]
        c1 = "hl-red" if v1 >= 0 else "hl-green"
        if o:
            v2 = o["total_return_pct"]
            c2 = "hl-red" if v2 >= 0 else "hl-green"
            cell2 = f'<td class="num {c2}">{v2:+.2f}%</td>'
            # 名次翻转判据也用现算基准，不再写死 29.31
            flip = (' <span class="pill p-bad">排序翻转</span>'
                    if (v1 - bench) * (v2 - bench) < 0 and abs(v1 - v2) > 20 else "")
            cell2 = cell2.replace("</td>", flip + "</td>")
        else:
            cell2 = '<td class="num" style="color:#6e7681">—</td>'
        rows.append(
            f'<tr><td>{lbl}{mark}</td>'
            f'<td class="num {c1}">{v1:+.2f}%</td>{cell2}'
            f'<td class="num">{r["max_drawdown_pct"]:.2f}%</td>'
            f'<td class="num">{r["n_trades"]}</td>'
            f'<td class="num">{r["trade_mean_pct"]:+.3f}%</td>'
            f'<td class="num">{r["trade_median_pct"]:+.3f}%</td>'
            f'<td class="num">{r["trade_win_pct"]:.1f}%</td>'
            f'<td class="num">{r["hold_mean_days"]:.1f}</td></tr>')
    head = ('<table><thead><tr><th>离场几何（止盈×ATR / 止损×ATR / 最长持有）</th>'
            '<th>挂单池 1 只/题材</th><th>挂单池 3 只/题材（= 线上）</th>'
            '<th>最大回撤</th><th>交易数</th><th>单笔均值</th><th>单笔中位</th>'
            '<th>胜率</th><th>均持(日)</th></tr></thead><tbody>'
            + "".join(rows) + '</tbody></table>')
    note1 = (f'<div class="note"><span class="t">两列并排说明什么</span>'
             f'线上定稿的 <b>{live}</b>：挂单池 1 只时 <b>{t["live1"]}</b>（按收益排序的名次见上表），'
             f'挂单池 3 只时 <b>{t["live2"]}</b>。'
             f'<b>两列名次不一致</b> —— 这说明单列冠军是挂单池大小的产物，不是策略优势。'
             f'全部 {t["n"]} 个观测：中位 <b>{t["med"]}</b>、'
             f'跑赢上证（{t["bench"]}）的仅 <b>{t["beat_ratio"]}</b>、'
             f'正收益 <b>{t["n_pos"]}/{t["n"]}</b>。</div>')
    note2 = (f'<div class="note"><span class="t">基准与代价</span>'
             f'同期上证买入持有 <b>{t["bench"]}（最大回撤 {t["bench_mdd"]}）</b>；'
             f'{t["n_bench_codes"]} 只题材成分股等权买入持有 '
             f'<b>{t["eq_bench"]}</b>。'
             f'本策略最大回撤中位 <b>{t["mdd_med"]}</b>'
             f'（区间 {t["mdd_lo"]}~{t["mdd_hi"]}）。'
             f'窗口 {t["win_start"]} ~ {t["win_end"]}'
             f'（{t["win_days"]} 个交易日），往返成本 0.4%。</div>')
    return head + note1 + note2


def _latest_pick_action(date: str):
    """返回 (path, action, full_pick)；找不到返回 (None, None, None)。

    ★ 2026-11-16：计划书不得二次选股。`engine.pick` 的 action.orders 已经过
      资金流否决 / strict universe / DAILY_TOP_N；这里直接复用，避免同一交易日
      出现“推送 TCL、计划书 富佳”的双路径。
    """
    d = ROOT / "data" / "live"
    files = sorted(d.glob(f"pick_{date}_*.json"), key=lambda p: p.stat().st_mtime)
    for p in reversed(files):
        full = _load_json(p)
        if not full or full.get("action_failed"):
            continue
        a = full.get("action") or {}
        if isinstance(a.get("orders"), dict):
            return p, a, full
    return None, None, None


def main() -> int:
    """CLI：交易计划书（环境闸门 → 总仓位上限 → 逐只股数），交付 `reports/playbook-<date>`。

    ★ 与 `engine.pick` 是**同口径的执行渲染**，不是第二套推荐；
      `--capital 0`（默认）= 不考虑本金。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    # ★ 默认值不再是硬编码日期。不传 --date 时自动取「最近已完成交易日」，
    #   并在 stderr 打印来源 —— 见 config.settings.resolve_trade_date 的说明。
    ap.add_argument("--date", default=None,
                    help="目标交易日 YYYYMMDD；不传则自动取最近已完成交易日")
    ap.add_argument("--capital", type=float, default=0.0,
                    help="账户本金；0（默认）=不考虑本金，只给价位与风险/收益")
    ap.add_argument("--allow-stale", action="store_true",
                    help="跳过数据新鲜度检查（默认关；仅在已知数据过期但仍要出报告时用）")
    # ★ P0-1：挂单池口径。默认 1 = 回测定稿口径（每题材只挂 1 只）。
    ap.add_argument("--per-theme", type=int, default=DEFAULT_PLAN_PER_THEME,
                    help=f"每个题材进挂单池的候选数（默认 {DEFAULT_PLAN_PER_THEME}，"
                         f"对齐回测定稿；0 = 不按题材限制，即旧行为）")
    ap.add_argument("--include-strong", action="store_true",
                    help="把「强势股(含涨停身位)」路径也纳入挂单池"
                         "（★ 该路径不在回测候选宇宙内，未经验证）")
    ap.add_argument("--force-refreeze", action="store_true",
                    help="强制改写已封存（跨日）交易日的计划书（默认拒绝）")
    args = ap.parse_args()
    date, src = resolve_trade_date(args.date)
    # ★ 2026-11-14：把 `DATA_PENDING_DATE` 带进产物与报告（此前只写不读）。
    #   自动取日期时若「今天已收盘但日线未发布」，这里会回退到 T-1 —— 必须让读者看见。
    _pending = str(_settings_mod.DATA_PENDING_DATE or "")
    print(f"[playbook] 目标交易日 {date}（{src}）", file=sys.stderr)
    if _pending:
        print(f"[playbook] ⚠ {data_pending_note()}", file=sys.stderr)

    pick = _load_json(REPORT_DIR / f"theme_pick_{date}.json")
    if not pick:
        print(f"[playbook] 缺少 reports/theme_pick_{date}.json，先跑 engine.theme_pick",
              file=sys.stderr)
        return 2

    # ★ 数据新鲜度门（fail-closed）：派生物（选股结果 / 涨停梯队 / 日线缓存）
    #   都不会自动刷新。若其中之一的数据终点 < 目标交易日，报告会**照常生成**
    #   但数字是旧的 —— 这正是审计陷阱 130/139 家族。
    #   所以这里强制体检；不通过就不出报告（--allow-stale 才可强行覆盖）。
    # ★ 2026-11-05：先补日线（缓存落后时现取），再做新鲜度体检 —— 否则同一批票
    #   隔日复用必然 fail-closed（实测 12 只里 9 只停在 T-2）。
    _codes_all = sorted({str(p2["ts_code"])
                         for b in (pick.get("themes", {}) or {}).values()
                         for p2 in (b.get("picks", []) or []) if p2.get("ts_code")})
    _refresh_daily_if_stale(_codes_all, date)
    fresh = _freshness_check(date, pick)
    if fresh["problems"] and not args.allow_stale:
        print(f"[playbook] ✗ 数据新鲜度检查未通过（{len(fresh['problems'])} 个问题）：",
              file=sys.stderr)
        for i, x in enumerate(fresh["problems"], 1):
            print(f"    {i}. {x}", file=sys.stderr)
        print("[playbook] 修法：按顺序重跑上游 —— "
              "quant.limit_up.engine → engine.theme_pick → scripts.build_playbook。"
              "（确要用旧数据出报告请显式加 --allow-stale）", file=sys.stderr)
        return 3
    if fresh["problems"]:
        print(f"[playbook] ⚠ --allow-stale：明知有 {len(fresh['problems'])} 个新鲜度问题仍继续",
              file=sys.stderr)

    env = _index_env(date)
    ladder = _ladder_stats(date)
    gap = _next_trade_gap(date)
    gate = env_gate(env, ladder, gap)
    _ap, _act, _afull = _latest_pick_action(date)
    if _ap is not None:
        # 复用官方执行清单：资金流否决 / strict / top-n 已在 engine.pick 内完成。
        orders = _act.get("orders") or {}
        _src = f"action:{_ap.name}"
        print(f"[playbook] 复用 engine.pick action.orders（{_ap.name}）"
              f"→ {len(orders.get('rows') or [])} 条", file=sys.stderr)
        _want_cap = float(_act.get("capital") or 0)
        if args.capital and abs(args.capital - _want_cap) > 1e-9:
            _codes = {str(r.get("ts_code")) for r in orders.get("rows") or []}
            _veto = {str(x.get("ts_code")) for x in
                     (orders.get("flow_veto") or {}).get("vetoed") or []}
            _reb = build_orders(pick, gate, args.capital,
                                per_theme=args.per_theme,
                                include_strong=args.include_strong,
                                exclude=_veto)
            _reb["rows"] = [r for r in _reb.get("rows") or []
                            if str(r.get("ts_code")) in _codes]
            if not _reb["rows"]:
                print("[playbook] ✗ capital 重算后无法复现 action 的标的；"
                      "拒绝混用（请用相同 capital 重跑 engine.pick）", file=sys.stderr)
                return 4
            orders = _reb
            _src = f"action:{_ap.name}+capital_rebuild"
            print(f"[playbook] action capital={_want_cap:g} ≠ CLI {args.capital:g}；"
                  f"已按 action 标的重算股数", file=sys.stderr)
    else:
        orders = build_orders(pick, gate, args.capital,
                              per_theme=args.per_theme,
                              include_strong=args.include_strong)
        _src = "build_orders（无 action 可复用）"
        print("[playbook] ⚠ 无当日 action.orders，回退二次构建（历史/研究口径）",
              file=sys.stderr)
    _smp = orders["sampling"]
    print(f"[playbook] 挂单池口径：每题材 {_smp['per_theme'] or '不限'} 只"
          f"（{_smp['pool_route']}；抽样 {_smp['selection']}，"
          f"打分参与选择={_smp['score_used_for_selection']}）", file=sys.stderr)
    print("[playbook] 候选 → 可下单 → 入选：" + "、".join(
        f"{t['theme']} {t.get('n_cand', 0)}→{t.get('n_pool', 0)}→{t.get('n_selected', 0)}"
        for t in orders["themes"]), file=sys.stderr)
    if _smp.get("n_picks_missing_route"):
        print(f"[playbook] ⚠ {_smp['n_picks_missing_route']} 条候选缺少 route 字段，"
              f"已 fail-closed 排除（不进挂单池）", file=sys.stderr)

    # ★ P0-2：口径开关进指纹（只放**标量**，字典会破坏报告的占位符守卫）
    knobs = {
        "per_theme": args.per_theme,
        "include_strong": bool(args.include_strong),
        "risk_per_trade_pct": RISK_PER_TRADE_PCT,
        "env_policy": "/".join(f"{k}:{v[0]}x{v[1]:.0f}" for k, v in
                               sorted(ENV_POLICY.items())),
        "holiday_gap_days": HOLIDAY_GAP_DAYS,
        "env_stale_max_days": ENV_STALE_MAX_DAYS,
        "live_geom": LIVE_GEOM_LABEL,
        "exit_rule": "tp1_full",
        "strategy_id": CONTRACT["strategy_id"],
        "contract_hash": CONTRACT_HASH,
        "position_mode": CONTRACT["position_mode"],
        "orders_source": _src,
    }
    fp = _input_fingerprint(date, knobs)
    p = REPORT_DIR / f"playbook_{date}.json"
    _prev = read_fingerprint(p) or {}
    delivered_at = (_prev.get("first_written_at")
                    or datetime.now().isoformat(timespec="seconds"))
    out = {"date": date, "capital": args.capital, "gate": gate, "orders": orders,
           "orders_source": _src,
           # ★ 2026-11-14：生产契约（机器可读，报告/健康/复盘共用）
           "strategy_id": CONTRACT["strategy_id"],
           "contract_hash": CONTRACT_HASH,
           "production_contract": CONTRACT,
           # ★ 2026-11-14：数据未就绪标志（来自 config.settings.DATA_PENDING_DATE）
           "data_pending_date": _pending,
           # ★ 预算对齐层（2026-10-01）：单独成块，不改 orders.rows，
           #   故不影响回测口径与实盘结算（settle_playbook 只读 orders.rows 的价位字段）。
           "budget": compute_budget(gate, orders, args.capital),
           # ★ 交付件溯源（P0-2，2026-10-03）
           "input_fingerprint": fp["sha1"],
           "input_sources": fp["sources"],
           "input_knobs": fp["knobs"],
           "delivered_at": delivered_at,
           "restatements": int(_prev.get("restatements") or 0),
           "generated_at": datetime.now().isoformat(timespec="seconds")}
    # 重写次数：内容（剔除 generated_at）与磁盘上一版不同 ⇒ +1
    _old_sem = freeze_sha1_of_json_file(p) if p.exists() else None
    if _old_sem is not None and _old_sem != _semantic_sha1(out):
        out["restatements"] += 1
    # ★ 计划书本身也走冻结：跨日重写直接拒绝（这是最该保护的一份交付件）
    # ★ 2026-11-02 审计 B2：口径入 sidecar（此前 0 处记录 params）。
    st, det = frozen_write_json(p, out, label="playbook", artifact_date=date,
                                force=args.force_refreeze, indent=2,
                                extra={"params": {
                                    "risk_per_trade_pct": RISK_PER_TRADE_PCT,
                                    "plan_per_theme": DEFAULT_PLAN_PER_THEME,
                                    "tier_policy_backtested": TIER_POLICY_BACKTESTED,
                                }})
    if st in REFUSED_STATUSES:
        print(f"[playbook] ✗ 未更新 playbook_{date}.json（{st}）—— 已保留旧计划书。"
              f"若确认要改写（例如修了 bug 要重出计划），显式加 --force-refreeze。",
              file=sys.stderr)
        # ★ 改写被拒 ⇒ **磁盘上的 JSON 才是权威版本**，HTML 必须按它渲染。
        #   否则会出现「JSON 停在 20:53、HTML 变成凌晨新数据」的不同源状态
        #   （2026-10-24 00:11 实测：跨日重跑时 json 被 refused，HTML 却被覆盖）。
        #   同一份交付件的两个形态给出不同数字，比"没更新"更危险。
        try:
            _disk = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(_disk, dict) and _disk.get("orders") and _disk.get("gate"):
                out = _disk
        except (OSError, ValueError) as e:  # noqa: BLE001
            # ★ 返回 0：拒绝改写是**保护机制正常生效**，不是执行失败；
            #   此时宁可不渲染 HTML，也不能让 HTML 与 JSON 不同源。
            print(f"[playbook] ⚠ 无法读回磁盘旧计划书（{type(e).__name__}）—— "
                  f"跳过 HTML 渲染，保留上一版（避免与 JSON 不同源）", file=sys.stderr)
            return 0

    html = render(out)
    # 硬断言：占位符没解析干净、或章节数不对，说明模板被改坏了。
    import re
    body = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    if "{" in body or "}" in body:
        bad = [ln for ln in body.splitlines() if "{" in ln or "}" in ln][:3]
        raise AssertionError(f"存在未解析占位符：{bad}")
    if "**" in body:
        raise AssertionError("存在未闭合的 markdown 加粗标记（`**`）")
    if html.count("<h2>") != 8:
        raise AssertionError(f"章节数应为 8，实际 {html.count('<h2>')}")
    hp = REPORT_DIR / f"playbook-{date}.html"
    hp.write_text(html, encoding="utf-8")

    print(f"[playbook] 档位={gate['tier']} 最多{gate['max_pos']}笔 总仓位≤{gate['cap_pct']}%")
    print(f"[playbook] 可下单 {len(orders['rows'])} 只 / 被过滤 {len(orders['dropped'])} 条")
    print(f"[playbook] 输入指纹 {fp['sha1'][:16]}… 首次交付 {delivered_at} "
          f"重写 {out['restatements']} 次（写入状态 {st}）")
    for r in orders["rows"]:
        print(f"  {r['name']:<8}{r['ts_code']:<11}{r['theme']:<10}"
              f"买{r['buy_low']}~{r['buy_high']} 损{r['stop_loss']} 盈{r['take_profit_1']}"
              f" 买 {r['buy_low']}~{r['buy_high']} 止损 {r['stop_loss']} 止盈 {r['take_profit_1']} "
          f"(风险{r['risk_pct']:.1f}% 收益{r['reward_pct']:.1f}%)")
    print(f"[playbook] → {p}")
    print(f"[playbook] → {hp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
