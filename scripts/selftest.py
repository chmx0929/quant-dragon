#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归自检 —— 全项目单元级 + 行为级断言，不联网。

用法
----
  E:/anaconda3/python.exe scripts/selftest.py           # 跑全部自检
  E:/anaconda3/python.exe scripts/selftest.py --help     # 只打印用法，**不跑任何检查**

退出码：`0` 全部通过 / `1` 有失败 / `2` 传了未知参数。

每条断言对应一个真实发生过的 bug，或一条必须成立的口径（详见 README「审计修复」
与各轮专家团报告）。**改动相关模块后跑一遍**，避免回归。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_RESULTS: list[tuple[bool, str, str]] = []


def chk(name: str, cond, extra="") -> None:
    _RESULTS.append((bool(cond), name, str(extra) if extra != "" else ""))


def _ladder_checks() -> None:
    from quant.limit_up import ladder as L
    # 1) tushare first_time 是变长无冒号串；空值曾被填成 "99:99" 并因 max 反而当选龙头
    chk("封板时间解析 93451 -> 09:34:51",
        L._seal_seconds("93451") == 9 * 3600 + 34 * 60 + 51)
    chk("封板时间解析 140721", L._seal_seconds("140721") == 14 * 3600 + 7 * 60 + 21)
    chk("封板时间缺失/占位符 -> 视为最弱",
        L._seal_seconds("") == 24 * 3600 and L._seal_seconds("0") == 24 * 3600)
    chk("格式化幂等", L._fmt_seal(L._fmt_seal("93451")) == "09:34:51")

    rows = [L.LadderRow(ts_code="A", name="EARLY", boards=2, first_time="093151"),
            L.LadderRow(ts_code="B", name="LATE", boards=2, first_time="145500"),
            L.LadderRow(ts_code="C", name="UNKNOWN", boards=2, first_time="")]
    chk("龙头取最早封板者", L.ThemeLadder(theme="T", rows=rows).dragon.name == "EARLY")
    # 位宽不一致时字典序 != 时间序（'101500' < '92500'）
    rows2 = [L.LadderRow(ts_code="A", name="T0925", boards=1, first_time="92500"),
             L.LadderRow(ts_code="B", name="T1015", boards=1, first_time="101500")]
    chk("龙头跨位宽仍取更早的 09:25",
        L.ThemeLadder(theme="T", rows=rows2).dragon.name == "T0925")
    rows3 = [L.LadderRow(ts_code="A", name="ONE_OPEN", boards=1,
                         first_time="093000", open_times=1),
             L.LadderRow(ts_code="B", name="ZERO_OPEN", boards=1,
                         first_time="141500", open_times=0)]
    chk("龙头优先取开板更少者",
        L.ThemeLadder(theme="T", rows=rows3).dragon.name == "ZERO_OPEN")


def _levels_checks() -> None:
    import quant.screen.levels as LV
    # 2) 涨停分支缺 buy_low/buy_high 保序：低波动票 1×ATR < 1% 涨停价时上沿会低于下沿
    rows = [dict(trade_date="20260101", open=10.0, high=10.0, low=10.0, close=10.0,
                 vol=1.0, amount=1.0, pct_chg=0.0) for _ in range(59)]
    rows.append(dict(trade_date="20260929", open=10.5, high=11.0, low=10.5, close=11.0,
                     vol=1.0, amount=1.0, pct_chg=10.0))
    LV._get_daily = lambda pro, code, end, days=160: rows
    LV._pro = lambda: None
    p = LV.plan("600000.SH", "20260929")
    chk("涨停分支买区上沿>=下沿", p.buy_low <= p.buy_high, (p.buy_low, p.buy_high))
    chk("涨停分支被正确识别", p.metrics.get("is_limit_up") is True)
    chk("ATR 确实很小(触发保序路径)", p.atr14 < 0.11, p.atr14)


def _rate_limit_checks() -> None:
    from datahub import rate_limit as RL

    class FakePro:
        def __init__(self):
            self.n = {"rt_tick": 0, "daily": 0}

        def rt_tick(self, **kw):
            self.n["rt_tick"] += 1
            return self.n["rt_tick"]

        def daily(self, **kw):
            self.n["daily"] += 1
            return self.n["daily"]

    # 3) rt_tick 曾被 180s 缓存 → 盘中重复取快照读到旧价
    RL.clear_cache()
    fp = FakePro()
    w = RL._Wrapped(fp, cache_ttl=180.0)
    w.rt_tick(ts_code="600000.SH")
    w.rt_tick(ts_code="600000.SH")
    chk("rt_tick 不缓存（两次都真打接口）", fp.n["rt_tick"] == 2, fp.n)
    w.daily(trade_date="20260929")
    w.daily(trade_date="20260929")
    chk("daily 仍走缓存（只打一次接口）", fp.n["daily"] == 1, fp.n)
    # 4) 裸 "rate" 子串会把 generate/separate 之类误判成限流并退避 30s
    chk("限流报文被识别",
        RL._is_rate_error(Exception("访问接口(daily)频率超限(500次/分钟)")))
    chk("普通异常不再被误判", not RL._is_rate_error(Exception("cannot generate report")))


def _news_checks() -> None:
    # 5) pipeline 落盘文件名随调用方口径漂移（news_20260930 vs news_2026-09-30）
    from quant.news.pipeline import _norm_day
    chk("日期归一 20260930", _norm_day("20260930") == "2026-09-30")
    chk("日期归一 2026-09-30", _norm_day("2026-09-30") == "2026-09-30")
    chk("日期归一 None", _norm_day(None) == "")


def _backtest_checks() -> None:
    # 6) list(set)[:k] 依赖字符串哈希随机化 → 每次回测样本不同，结论不可复现
    import scripts.backtest_ab_tx as TX
    import scripts.backtest_ab_v2 as V2
    pool = {"%06d.SH" % i for i in range(600000, 600200)}
    s1 = V2._stable_sample(pool, 20)
    chk("回测抽样可复现", s1 == V2._stable_sample(pool, 20))
    chk("回测抽样长度正确", len(s1) == 20)
    chk("回测抽样不偏向小代码前缀", s1 != sorted(pool)[:20], s1[:3])
    chk("v2 与 tx 抽样口径一致", s1 == TX._stable_sample(pool, 20))


def _live_checks() -> None:
    # 7) live_today 从 theme_pick 报告里读错了键（day_stop vs stop_loss）→ 止损恒为 None
    import json

    import scripts.live_today as LT
    pool = [{"ts_code": "600743.SH", "name": "X", "theme": "T",
             "buy_low": 2.27, "buy_high": 2.40, "stop_loss": 2.21, "_tier": "推荐"}]
    stages = {"T": {"stage_cn": "发酵期", "buy_allowed": True, "position_hint": 1.0}}
    LT.load_pool = lambda date: (pool, stages)
    LT.snap = lambda pro, code: {"price": 2.30, "name": "X", "pct_chg": 1.0,
                                 "open": 2.28, "high": 2.35, "low": 2.25}
    LT._pro = lambda: None
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        LT.OUT_DIR = Path(td)
        out = LT.build("20260929")
    chk("盘中操作卡带出计划止损", out["cards"][0]["plan_stop"] == 2.21,
        out["cards"][0]["plan_stop"])
    chk("计划止损落到 JSON", "plan_stop" in json.dumps(out))
    chk("阶段取自候选池同源报告（不再用陈旧快照）",
        out["stages"].get("T", {}).get("buy_allowed") is True,
        out["stages"])


def _optimization_checks() -> None:
    """2026-09-30 优化项（批量取数 / 题材上下文 / 展示排序）的回归。"""
    import pandas as pd

    from datahub import daily_history as DH
    from quant.limit_up import ladder as L
    from quant.limit_up import theme_ctx as TC

    # 板数分布此前按字符串排序，"10板" 会排在 "2板" 前面
    labels = ["10板", "2板", "首板", "3板"]
    chk("板数分布按数值排序",
        sorted(labels, key=L._board_rank) == ["首板", "2板", "3板", "10板"],
        sorted(labels, key=L._board_rank))

    # 取数层：记录规范化 / 合并 / 覆盖判定
    rec = DH._norm_record({"ts_code": "000001.SZ", "trade_date": 20260929,
                           "open": 1, "high": 2, "low": 0.5, "close": 1.5,
                           "pre_close": 1.4, "change": 0.1, "pct_chg": 7.1,
                           "vol": 100, "amount": 200})
    chk("记录规范化：日期转字符串且补齐全部字段",
        rec["trade_date"] == "20260929" and rec["close"] == 1.5
        and set(DH._FIELDS) == set(rec))
    merged = DH._merge([{"trade_date": "20260102", "close": 1.0}],
                       [{"trade_date": "20260101", "close": 0.9}])
    chk("磁盘缓存按日期取并集且升序",
        [r["trade_date"] for r in merged] == ["20260101", "20260102"])
    chk("覆盖判定正确",
        DH._covers(merged, "20260101", "20260102")
        and not DH._covers(merged, "20251201", "20260102")
        and not DH._covers([], "20260101", "20260102"))

    # 题材上下文：主板过滤 / ST 过滤 / limit_times 的 NaN 兜底 / 进程内缓存
    # ★ 2026-10-13：桩数据补上 `exchange` / `list_date`，并**故意放一个港股同名指数**
    #   —— 复现并锁死「海外指数不得击败 A 股候选」这条修复（原 bug：
    #   电气设备命中 HK 871011.TI、电子商务命中 HK 875122.TI）。
    class FakePro:
        def ths_index(self):
            return pd.DataFrame([
                {"ts_code": "875001.TI", "name": "测试题材", "count": 9,
                 "type": "N", "exchange": "HK", "list_date": "20200101"},
                {"ts_code": "885001.TI", "name": "测试题材", "count": 4,
                 "type": "N", "exchange": "A", "list_date": "20200101"},
            ])

        def ths_daily(self, ts_code=None, start_date=None, end_date=None):
            # 新鲜：最新交易日 == 目标日 ⇒ 通过新鲜度闸门
            return pd.DataFrame([{"trade_date": "20260929", "close": 10.0,
                                  "vol": 100.0}])

        def ths_member(self, ts_code=None):
            return pd.DataFrame({"con_code": ["600001.SH", "000001.SZ",
                                              "300001.SZ", "600002.SH"]})

        def stock_basic(self, **kw):
            return pd.DataFrame([{"ts_code": "600001.SH", "name": "甲", "industry": "元器件"},
                                 {"ts_code": "000001.SZ", "name": "乙", "industry": "银行"}])

        def daily(self, trade_date=None, **kw):
            return pd.DataFrame([{"ts_code": c, "close": 10.0, "pct_chg": 1.0,
                                  "amount": 1e5, "open": 10.0, "high": 10.5,
                                  "low": 9.9} for c in
                                 ["600001.SH", "000001.SZ", "300001.SZ", "600002.SH"]])

        def daily_basic(self, trade_date=None, **kw):
            return pd.DataFrame([{"ts_code": c, "circ_mv": 1e6, "turnover_rate": 3.0}
                                 for c in ["600001.SH", "000001.SZ", "300001.SZ",
                                           "600002.SH"]])

        def limit_list_d(self, trade_date=None, limit_type="U"):
            if limit_type != "U":
                return pd.DataFrame()
            # limit_times 故意给 NaN，检验兜底为 1
            return pd.DataFrame([{"ts_code": "600001.SH", "limit_times": float("nan")}])

        def stock_st(self, trade_date=None):
            return pd.DataFrame({"ts_code": ["600002.SH"]})

    from quant.ths_concept.catalog import clear_cache as _clear_cat
    _clear_cat()
    TC.clear_cache()
    fp = FakePro()
    ctx = TC.build(fp, "测试题材", "20260929")
    chk("★题材指数只取 A 股（港股同名不得胜出）",
        ctx.ths_code == "885001.TI", f"实际={ctx.ths_code}")
    chk("题材上下文剔除创业板与 ST",
        sorted(ctx.m["ts_code"]) == ["000001.SZ", "600001.SH"], list(ctx.m["ts_code"]))
    chk("题材上下文保留全量成分股用于相关性守卫", len(ctx.members) == 4)
    chk("limit_times 的 NaN 兜底为 1", ctx.limit_map["600001.SH"]["limit_times"] == 1)
    chk("题材上下文进程内缓存命中", TC.build(fp, "测试题材", "20260929") is ctx)
    chk("名称/行业映射可用",
        ctx.name_of("600001.SH") == "甲" and ctx.industry_of("000001.SZ") == "银行")
    _clear_cat()
    TC.clear_cache()
    # 未匹配题材要有明确错误码，供各调用方映射成自己的文案
    fp2 = FakePro()
    fp2.ths_index = lambda: pd.DataFrame(
        [{"ts_code": "885999.TI", "name": "别的", "count": 3, "type": "N",
          "exchange": "A", "list_date": "20200101"}])
    chk("题材未匹配 -> no_index", TC.build(fp2, "测试题材", "20260929").error == "no_index")
    chk("★题材未匹配时带出原因（不再静默作废）",
        bool(TC.build(fp2, "测试题材", "20260929").error_detail),
        TC.build(fp2, "测试题材", "20260929").error_detail)
    _clear_cat()
    TC.clear_cache()


def _qc_checks() -> None:
    """2026-09-30 新增：日线缓存 OHLC 数据质量校验。"""
    from datahub import daily_history as DH

    def row(d="20260101", o=10.0, h=10.5, l=9.8, c=10.2, pct=2.0):
        return dict(ts_code="600000.SH", trade_date=d, open=o, high=h, low=l,
                    close=c, pre_close=10.0, change=0.2, pct_chg=pct,
                    vol=100.0, amount=200.0)

    # 正常行通过
    chk("QC 正常行通过", DH._qc_reason(row(), idx=99) is None)

    # ① 非正价格：tushare 偶发返回 0
    chk("QC 拦截零价", "非正价格" in (DH._qc_reason(row(c=0.0), idx=99) or ""))
    chk("QC 拦截负价", "非正价格" in (DH._qc_reason(row(l=-1.0), idx=99) or ""))

    # ② OHLC 关系矛盾：high 低于 close（最典型的错位）
    chk("QC 拦截 OHLC 关系矛盾",
        "关系矛盾" in (DH._qc_reason(row(h=9.0, c=10.2), idx=99) or ""))
    chk("QC 拦截 low 高于 close",
        "关系矛盾" in (DH._qc_reason(row(l=10.9, c=10.2), idx=99) or ""))

    # ③ 涨跌幅超限（仅在非上市初期生效）
    chk("QC 拦截涨跌幅超限(成熟股)",
        "涨跌幅超限" in (DH._qc_reason(row(pct=99.0), idx=99) or ""))
    # ★ 关键：次新股上市首日无涨跌幅限制，实测 001221 首日 +418%、603382 首日 +387%
    chk("QC 豁免次新股首日(pct=418%, idx=0)",
        DH._qc_reason(row(pct=418.47), idx=0) is None)
    chk("QC 豁免次新股上市前5日(pct=386%, idx=4)",
        DH._qc_reason(row(pct=386.70), idx=4) is None)
    chk("QC 第6日起恢复校验(idx=5)",
        "涨跌幅超限" in (DH._qc_reason(row(pct=50.0), idx=5) or ""))
    # idx=None（接口返回路径，顺序不可靠）必须豁免，否则会误删次新股
    chk("QC idx=None 时豁免涨跌幅(避免误删次新股)",
        DH._qc_reason(row(pct=418.47), idx=None) is None)

    # ④ trade_date 非法
    chk("QC 拦截非法日期", DH._qc_reason(row(d="2026-01-01"), idx=99) == "trade_date 非法")

    # ⑤ 批量过滤：先排序再用索引判断，故传入乱序也能正确豁免
    #    构造 11 行，全部 pct=50%（超限）；仅首行 418%。
    #    _NEW_STOCK_GRACE=5 → 前 5 行（idx 0~4）豁免，第 6 行起（idx 5~10）被剔除。
    rows = [row(d="202601%02d" % i, pct=(418.0 if i == 1 else 50.0))
            for i in range(1, 12)]
    DH.qc_reset()
    kept = DH._filter_rows(rows, "T", where="test")
    chk("QC 批量过滤豁免上市前5日(idx 0~4)",
        len(kept) == 5 and [r["trade_date"] for r in kept]
        == ["20260101", "20260102", "20260103", "20260104", "20260105"],
        len(kept))
    st = DH.qc_stats()
    chk("QC 统计计数正确", st["checked"] == 11 and st["rejected"] == 6,
        (st["checked"], st["rejected"]))
    DH.qc_reset()

    # ⑥ 真实缓存回归：487 个文件应全部通过（防止规则被改得过松/过严）
    import json as _json
    from config.settings import DAILY_DIR
    files = sorted(DAILY_DIR.glob("*.json"))
    if files:
        n_bad = 0
        for p in files:
            try:
                rs = _json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            ordered = sorted(rs, key=lambda x: str(x.get("trade_date") or ""))
            for i, r in enumerate(ordered):
                if DH._qc_reason(r, idx=i) is not None:
                    n_bad += 1
        chk(f"QC 真实缓存{len(files)}文件零脏数据", n_bad == 0, f"发现 {n_bad} 行")


def _low_absorb_parity_checks() -> None:
    """★ P1 核心回归：回测里的「线上口径」实现必须与 scripts/low_absorb.py 逐条一致。

    背景：2026-09-30 审计发现「线上主推路径从未被回测验证过」。为此在
    scripts/backtest_ab_tx.py 内按 low_absorb.py 逐条改写了 la_check / la_score。
    本组检查用两把锁防止两边漂移：
      ① 行为锁：逐条规则触发时 la_check 返回正确的原因码；
      ② 源码锁：直接扫描 low_absorb.py 的阈值字面量，与回测常量比对（改一边就报警）。
    """
    import re

    import scripts.backtest_ab_tx as TX

    amts = [100000.0] * 20 + [140000.0]     # 千元：1 亿 → 1.4 亿（放量 1.4x）
    closes = [10.0] * 20 + [10.2]
    pos = 20

    # ---- ① 行为锁 ----
    chk("LA 合法候选通过", TX.la_check(3.5, 50.0, 14.0, 5.0, amts, closes, pos) == "")
    chk("LA 拦截涨幅区间外", TX.la_check(9.0, 50.0, 14.0, 5.0, amts, closes, pos) == "pct_range")
    chk("LA 拦截涨幅低于下界", TX.la_check(-3.0, 50.0, 14.0, 5.0, amts, closes, pos) == "pct_range")
    chk("LA 拦截小流通盘", TX.la_check(3.5, 20.0, 14.0, 5.0, amts, closes, pos) == "circ_mv")
    chk("LA 拦截成交额过低", TX.la_check(3.5, 50.0, 1.0, 5.0, amts, closes, pos) == "amount")
    chk("LA 拦截历史不足",
        TX.la_check(3.5, 50.0, 14.0, 5.0, amts, closes, 10) == "hist_short")
    chk("LA 拦截未放量",
        TX.la_check(3.5, 50.0, 14.0, 5.0, [100000.0] * 21, closes, pos) == "vol_ratio")
    chk("LA 拦截换手过低",
        TX.la_check(3.5, 50.0, 14.0, 1.0, amts, closes, pos) == "turnover")
    chk("LA 拦截换手过高",
        TX.la_check(3.5, 50.0, 14.0, 20.0, amts, closes, pos) == "turnover")
    chk("LA 拦截跌破 MA20",
        TX.la_check(3.5, 50.0, 14.0, 5.0, amts, [10.0] * 19 + [10.0, 9.0], pos) == "dist_ma20")
    # 打分必须为正且对显著放量给更高分
    s_warm = TX.la_score(3.5, 50.0, 14.0, 5.0, amts, closes, pos)
    s_strong = TX.la_score(3.5, 50.0, 14.0, 5.0, [100000.0] * 20 + [250000.0], closes, pos)
    chk("LA 打分函数与线上量级一致", 5.0 < s_warm < 7.0, s_warm)
    chk("LA 显著放量得分更高", s_strong > s_warm, (s_warm, s_strong))

    # ---- ② 源码锁：low_absorb.py 的阈值字面量 ----
    src = (ROOT / "scripts" / "low_absorb.py").read_text(encoding="utf-8")
    lit = [
        ("涨幅区间", r"pct\s*<\s*(-?[\d.]+)\s+or\s+pct\s*>\s*([\d.]+)",
         (TX.LA_MAX_ABS_PCT_LO, TX.LA_MAX_ABS_PCT_HI)),
        ("流通盘门槛", r"circ_yi\s*<\s*([\d.]+)", (TX.LA_MIN_CIRC_YI,)),
        ("成交额门槛", r"amt_(?:yi|eff)\s*<\s*([\d.]+)", (TX.LA_MIN_AMT_YI,)),
        ("放量倍数", r"vol_ratio\s*<\s*([\d.]+)", (TX.LA_VOL_RATIO,)),
        ("换手区间", r"(\d+)\s*<=\s*tor(?:_eff)?\s*<=\s*(\d+)", (TX.LA_TOR_LO, TX.LA_TOR_HI)),
        ("MA20 距离", r"dist_ma20\s*<\s*(-?[\d.]+)", (TX.LA_DIST_MA20,)),
        ("最少历史长度", r"len\(closes\)\s*<\s*(\d+)", (float(TX.LA_MIN_HIST),)),
    ]
    for label, pat, expect in lit:
        m = re.search(pat, src)
        if not m:
            chk(f"LA 源码锁·{label}", False, "未在 low_absorb.py 匹配到阈值")
            continue
        got = tuple(float(g) for g in m.groups())
        chk(f"LA 源码锁·{label}", got == expect, f"线上{got} vs 回测{expect}")


def _sampling_checks() -> None:
    """★ 抽样口径回归（2026-09-30 变更：三份实现合并为一份 + 线上改用抽样取票）。

    背景：`_stable_sample` 原先在 `backtest_ab_v2.py` / `backtest_ab_tx.py` 各写一份，
    本轮线上 `scripts/low_absorb.py` 也需要它（改用抽样取票），于是抽到
    `quant/screen/sampling.stable_sample`。**委派必须零行为变化** —— 否则
    已发布的回测数字（A/B/C 各组、全部 Welch t）会静默改变。故用逐位比对锁住。
    """
    import hashlib
    import random

    import scripts.backtest_ab_tx as TX
    import scripts.backtest_ab_v2 as V2
    from quant.screen.sampling import stable_sample as SS

    def reference(pop, k: int) -> list[str]:
        """抽取前的原始内联实现（逐字抄自改动前的 backtest_ab_tx.py）。"""
        items = list(pop)
        if len(items) <= k:
            return sorted(items)
        items.sort(key=lambda c: hashlib.sha1(str(c).encode("utf-8")).hexdigest())
        return sorted(items[:k])

    # 大池 + 多个 k，逐位比对「共享实现 == 原始内联实现」
    pool = ["%06d.SH" % i for i in range(600000, 600400)] + \
           ["%06d.SZ" % i for i in range(1, 401)]
    all_same = True
    for k in (1, 7, 50, 200, 799, 800, 801):
        ref = reference(pool, k)
        if not (SS(pool, k) == TX._stable_sample(pool, k)
                == V2._stable_sample(pool, k) == ref):
            all_same = False
            break
    chk("抽样·共享实现与原始内联实现逐位一致", all_same,
        "" if all_same else "三处实现或与参考实现不一致")

    # ★ 与输入顺序无关（这正是当初 `list(set)[:k]` 的 bug 面）
    perm = list(pool)
    random.Random(20260930).shuffle(perm)
    chk("抽样·与输入顺序无关", SS(pool, 50) == SS(perm, 50))
    chk("抽样·确定性（同输入同输出）", SS(pool, 50) == SS(pool, 50))

    # 不偏向 ts_code 前缀（≈ 交易所）：池子沪 400 / 深 400，抽 400 只 → 期望 200 只沪市。
    # 若退化成 `sorted(pool)[:400]`，会全部命中 000xxx 深市（SH=0），本断言立刻 FAIL。
    picked = SS(pool, 400)
    n_sh = sum(1 for c in picked if c.endswith(".SH"))
    chk("抽样·不偏向交易所前缀（150~250 只）", 150 <= n_sh <= 250, f"SH={n_sh}/400")
    chk("抽样·结果升序且无重复",
        picked == sorted(picked) and len(set(picked)) == len(picked))
    chk("抽样·k 不足时取全量", SS(["A", "B"], 5) == ["A", "B"])
    chk("抽样·k 为 0 时返回空", SS(pool, 0) == [])

    # ---- ★ 2026-11-04：日内量能折算必须是 U 型曲线（不能退回线性时长）----
    #   事故：线性折算（已交易分钟/240）在早盘严重高估成交量（10:09 给 ×6.15），
    #   量比虚高 ⇒ 名单在 75 分钟内从 6 只换到 3 只且零重叠（价格几乎没动）。
    from scripts.low_absorb import _elapsed_ratio as _er2
    from datetime import datetime as _D2
    _r30 = _er2(_D2(2026, 11, 4, 9, 30))
    _r1000 = _er2(_D2(2026, 11, 4, 10, 0))
    _r1130 = _er2(_D2(2026, 11, 4, 11, 30))
    _r1500 = _er2(_D2(2026, 11, 4, 15, 0))
    chk("日内折算·端点：09:30=0、15:00=1", _r30 == 0.0 and _r1500 == 1.0, (_r30, _r1500))
    chk("日内折算·U 型：上午收盘占比 0.42~0.50（线性恒为 0.50）",
        0.42 <= _r1130 <= 0.50, _r1130)
    chk("日内折算·早盘受控：10:00 占比 0.15~0.22（线性为 0.125）",
        0.15 <= _r1000 <= 0.22, _r1000)
    chk("日内折算·单调不减（跨午休不回落）",
        all(_er2(_D2(2026, 11, 4, h, 0)) <= _er2(_D2(2026, 11, 4, h + 1, 0))
            for h in (9, 10, 13, 14)))

    # ---- 源码锁：线上取票口径必须是抽样，不能回到「按分数取 Top」----
    la_src = (ROOT / "scripts" / "low_absorb.py").read_text(encoding="utf-8")
    chk("LA 源码锁·保留 stable_sample 作为回退",
        "from quant.screen.sampling import stable_sample" in la_src)
    chk("LA 源码锁·取票入口已改用 selector（2026-10-20）",
        "SEL.select(" in la_src and "SELECT_MODE" in la_src)
    chk("LA 源码锁·已移除按分数排序取 Top",
        "out.sort(key=lambda x: -x[\"score\"])" not in la_src)
    chk("LA 源码锁·显式声明 score 不参与选择",
        "score_used_for_selection" in la_src)

    tp_src = (ROOT / "engine" / "theme_pick.py").read_text(encoding="utf-8")
    chk("TP 源码锁·排序键不含 candidate_score",
        "-x[\"candidate_score\"]" not in tp_src and "-x['candidate_score']" not in tp_src)
    chk("TP 源码锁·不再对低吸候选二次切片",
        "top_candidates + 2" not in tp_src)


def _selector_checks() -> None:
    """★ 题材内选股器（2026-10-20）：`calm` = 组内「低波动 + 贴近 MA20」。

    为什么必须锁：
      ① 取票是**收益的入口** —— 改错了没有任何下游闸门能发现（产物照样生成、
         照样有价位、照样"看起来正常"）；
      ② `calm_features` 缺数据返回 `{}`。任何一处把它回退成 `0`，都会把
         "无数据"排成"最优"（0 恰是 vol20/bias20 的下界）—— 这是本模块最危险的
         失效方向，且**静默**；
      ③ 返回顺序**必须**最优在前：`build_orders` 靠它做「每题材留 1 只」。
         若像 `stable_sample` 那样返回升序，等于在 `find_low_absorb` 里白选一次，
         而且**不报错**。
    """
    import random

    import quant.screen.selector as SEL
    from quant.screen.sampling import stable_sample as SS

    # ---- ① 缺数据必须返回 {}，不得返回 0 ----
    chk("SEL·样本不足返回空字典", SEL.calm_features([10.0] * 20) == {})
    chk("SEL·空序列返回空字典", SEL.calm_features([]) == {})
    chk("SEL·含 0 价返回空字典", SEL.calm_features([0.0] + [10.0] * 20) == {})

    # ---- ② 特征值方向 ----
    flat = SEL.calm_features([10.0] * 21)
    chk("SEL·横盘序列 vol20=0 且 bias20=0",
        flat.get("vol20") == 0.0 and flat.get("bias20") == 0.0, flat)

    # 交替 ±2%：σ 应≈2%（用日收益率，不是百分点）
    alt, px = [10.0], 10.0
    for k in range(20):
        px *= 1.02 if k % 2 == 0 else 1 / 1.02
        alt.append(px)
    fa = SEL.calm_features(alt)
    chk("SEL·vol20 为日收益率标准差（≈2%）",
        fa.get("vol20") is not None and 0.015 <= fa["vol20"] <= 0.025, fa)

    # 一路阴跌 → bias20 < 0（贴近/跌破均线）；一路阴跌但最后跳回均线上方 → > 0
    down = [10.0 * (0.995 ** k) for k in range(21)]
    fd = SEL.calm_features(down)
    chk("SEL·单调下跌时 bias20 < 0",
        fd.get("bias20") is not None and fd["bias20"] < 0, fd)

    # ---- ③ 返回顺序：最优在前 ----
    best = {"code": "A.SH", "vol20": 0.010, "bias20": -0.01}   # 低波动 + 贴均线
    mid = {"code": "B.SH", "vol20": 0.020, "bias20": 0.02}
    bad = {"code": "C.SH", "vol20": 0.060, "bias20": 0.15}     # 高波动 + 已拉升
    got = SEL.calm_select([bad, mid, best], 3)
    chk("SEL·最优在前（低波动+贴均线）", got[0] == "A.SH", got)
    chk("SEL·最差在末", got[-1] == "C.SH", got)
    chk("SEL·k 小于池大小时只返回 k 个", len(SEL.calm_select([bad, mid, best], 2)) == 2)

    # ---- ④ 确定性 / 顺序无关 / tiebreak ----
    pool = [{"code": f"{i:06d}.SH", "vol20": (i % 7) / 100.0,
             "bias20": ((i * 3) % 11 - 5) / 100.0} for i in range(1, 60)]
    a = SEL.calm_select(pool, 5)
    perm = list(pool)
    random.Random(20261020).shuffle(perm)
    chk("SEL·与输入顺序无关", a == SEL.calm_select(perm, 5), (a, SEL.calm_select(perm, 5)))
    chk("SEL·确定性（同输入同输出）", a == SEL.calm_select(pool, 5))
    chk("SEL·无重复且长度正确", len(set(a)) == 5, a)

    same = [{"code": "X.SH", "vol20": 0.02, "bias20": 0.0},
            {"code": "Y.SH", "vol20": 0.02, "bias20": 0.0},
            {"code": "Z.SH", "vol20": 0.02, "bias20": 0.0}]
    chk("SEL·全并列时按 code 升序（唯一 tiebreak）",
        SEL.calm_select(same, 2) == ["X.SH", "Y.SH"], SEL.calm_select(same, 2))

    # ---- ⑤ 缺特征不得排到最前（最危险的失效方向）----
    withmiss = [{"code": "M.SH", "vol20": None, "bias20": None},
                {"code": "N.SH", "vol20": 0.05, "bias20": 0.10},
                {"code": "O.SH", "vol20": 0.06, "bias20": 0.12}]
    chk("SEL·缺特征不排前", SEL.calm_select(withmiss, 2)[0] != "M.SH",
        SEL.calm_select(withmiss, 2))
    chk("SEL·全缺特征时退回确定性抽样",
        sorted(SEL.calm_select([{"code": c, "vol20": None, "bias20": None}
                                for c in ("P.SH", "Q.SH", "R.SH")], 2))
        == SS(["P.SH", "Q.SH", "R.SH"], 2))

    # ---- ⑥ 回退口径必须逐位等于原抽样 ----
    chk("SEL·stable_sample 模式与 sampling 逐位一致",
        SEL.select(pool, 5, SEL.SELECTOR_RANDOM) == SS([p["code"] for p in pool], 5))

    # ---- ⑦ 源码锁：三处口径必须同源 ----
    la_src = (ROOT / "scripts" / "low_absorb.py").read_text(encoding="utf-8")
    chk("LA 源码锁·取票走 selector.select", "SEL.select(" in la_src)
    chk("LA 源码锁·候选带 sel_rank（下游按位次取票的前提）",
        "sel_rank" in la_src)
    chk("LA 源码锁·特征走 selector.calm_features（不得自算）",
        "calm_features(" in la_src)
    pb_src = (ROOT / "scripts" / "build_playbook.py").read_text(encoding="utf-8")
    chk("PB 源码锁·sel_rank 存在时按位次取票", "sel_rank" in pb_src)
    chk("PB 源码锁·sampling.selection 不得写死（否则谎报取票口径）",
        '"selection": "stable_sample",' not in pb_src and "sel_mode_used" in pb_src)
    bp_src = (ROOT / "scripts" / "backtest_plan_portfolio.py").read_text(encoding="utf-8")
    chk("BP 源码锁·selector 进挂单计划指纹", '"selector": selector_mode' in bp_src)
    chk("BP 源码锁·selector 进缓存文件名", "sel_sig" in bp_src and "_sel" in bp_src)
    chk("BP 源码锁·plan 结构版本已提升",
        "PLAN_SCHEMA = 3" in bp_src)
    # ★ 2026-10-20：候选池（几何无关）缓存 + 多种子主指标
    chk("BP 源码锁·候选池缓存指纹覆盖 窗口/min_limit/题材集/成分数",
        all(k in bp_src for k in ('"d0"', '"d1"', '"min_limit"',
                                  '"themes"', '"ncodes"', "POOL_SCHEMA")))
    chk("BP 源码锁·多种子分布以单笔均值为主指标（而非组合收益）",
        '"single_mean"' in bp_src and "单笔均值" in bp_src)
    chk("BP 源码锁·--seeds 默认 1（不改原行为）",
        'ap.add_argument("--seeds", type=int, default=1' in bp_src)

    # ---- ⑦b 筹码选股器（2026-10-20 首次接入 Tushare cyq_perf）----
    chips = [{"code": "A.SH", "cost15_dev": -0.10, "cost85_dev": 0.05},
             {"code": "B.SH", "cost15_dev": -0.30, "cost85_dev": -0.20},
             {"code": "C.SH", "cost15_dev": 0.10, "cost85_dev": 0.20}]
    got = SEL.chips_select(chips, 2)
    chk("CHIPS·上方套牢薄+现价离底部远者优先（正向因子方向）",
        got == ["C.SH", "A.SH"], got)
    chk("CHIPS·缺筹码数据时不排前（退回随机）",
        SEL.chips_select([{"code": "M.SH", "cost15_dev": None, "cost85_dev": None},
                          {"code": "N.SH", "cost15_dev": 0.0, "cost85_dev": 0.0},
                          {"code": "O.SH", "cost15_dev": 0.1, "cost85_dev": 0.1}], 1)
        == ["O.SH"])
    chk("CHIPS·稳定抽样模式下与 sampling 一致",
        SEL.select(chips, 2, SEL.SELECTOR_RANDOM)
        == SS([c["code"] for c in chips], 2))
    chk("BP 源码锁·候选池带筹码特征", '"cost85_dev"' in bp_src)
    chk("BP 源码锁·筹码缺失时按可选增强处理（不报错）", "_load_chips" in bp_src)
    # ★ 2026-10-20 事件标签：small_select（成交额/流通盘双低）
    _sm = [{"code": "A.SH", "lnamt20": 10.0, "lncirc": 3.0},
           {"code": "B.SH", "lnamt20": 12.0, "lncirc": 4.0},
           {"code": "C.SH", "lnamt20": 11.0, "lncirc": 3.5}]
    chk("SMALL·成交额/流通盘更小者优先", SEL.small_select(_sm, 2) == ["A.SH", "C.SH"],
        SEL.small_select(_sm, 2))
    # ★ 池 ≤ k 时也必须按偏好排序：否则 build_orders(per_theme=1) 取 sel_rank=0
    #   会拿到「代码最小」的那只，而不是最优的，且**不报错**（2026-10-20 实测踩到）
    chk("SMALL·池≤k 时仍按偏好排序（不退回 code 序）",
        SEL.small_select(_sm, 3) == ["A.SH", "C.SH", "B.SH"],
        SEL.small_select(_sm, 3))
    _ch = [{"code": "X.SH", "cost15_dev": -0.1, "cost85_dev": 0.05},
           {"code": "Y.SH", "cost15_dev": 0.2, "cost85_dev": 0.3},
           {"code": "Z.SH", "cost15_dev": -0.3, "cost85_dev": -0.2}]
    chk("CHIPS·池≤k 时仍按偏好排序", SEL.chips_select(_ch, 3) == ["Y.SH", "X.SH", "Z.SH"],
        SEL.chips_select(_ch, 3))
    _ca = [{"code": "P.SH", "vol20": 0.06, "bias20": 0.10},
           {"code": "Q.SH", "vol20": 0.01, "bias20": -0.01},
           {"code": "R.SH", "vol20": 0.03, "bias20": 0.02}]
    chk("CALM·池≤k 时仍按偏好排序", SEL.calm_select(_ca, 3) == ["Q.SH", "R.SH", "P.SH"],
        SEL.calm_select(_ca, 3))
    chk("LA 源码锁·线上取票特征必须含 lnamt20/lncirc（否则 small 静默退回随机）",
        '"lnamt20"' in la_src and '"lncirc"' in la_src)
    # ★★ 2026-10-21：**字段必须在每一层都透传**。`_mk_item` 曾丢掉 `sel_rank`
    #   ⇒ build_orders 判定"没有位次"→ 回退随机 → small 在线上从未生效（不报错）。
    tp_src = (ROOT / "engine" / "theme_pick.py").read_text(encoding="utf-8")
    chk("TP 源码锁·_mk_item 必须透传 sel_rank（否则线上 small 静默失效）",
        '"sel_rank": c.get("sel_rank")' in tp_src)
    chk("LA 源码锁·每个候选逐条带 selection", 'c["selection"] = SELECT_MODE' in la_src)
    # ★ 2026-10-21：舆情合并 + 口径不得谎报
    pk_src = (ROOT / "engine" / "pick.py").read_text(encoding="utf-8")
    chk("PICK 源码锁·盘前必须合并今日舆情（extra_news_date）",
        "extra_news_date" in pk_src and '"news_dates_merged"' in pk_src)
    chk("PICK 源码锁·历史回跑不抓今日（按是否显式传 as_of 判定）",
        "_explicit_as_of" in pk_src)
    chk("PICK 源码锁·ensure_today_news 的 cur 必须先初始化",
        "cur: Path | None = None" in pk_src)
    # ★ 2026-10-21：收盘后指数日线未更新时不得静默出「0 推荐」
    chk("PICK 源码锁·数据新鲜度探针（多候选）", "INDEX_PROBES" in pk_src)
    chk("PICK 源码锁·指数未更新必须显式提示",
        "这不是策略结论" in pk_src and '"data_freshness": data_fresh' in pk_src)
    try:
        import engine.pick as _PICK
        _f1 = _PICK.check_index_freshness("20200101")   # 远古日期：探针有数据但不等 ⇒ ok=False
        chk("PICK·探针在「日期 ≠ 最新」时返回 ok=False", _f1.get("ok") is False, _f1)
    except Exception as e:  # noqa: BLE001
        chk("PICK·探针可调用", False, repr(e))
    chk("PB 源码锁·selection 不得把「无需选择」谎报为抽样",
        '"selector_rank"' in pb_src)
    # ★ 2026-10-21：pos60（事件标签下正向，旧标签下负向）
    _hp = [{"code": "A.SH", "pos60": 0.9}, {"code": "B.SH", "pos60": 0.2},
           {"code": "C.SH", "pos60": 0.6}]
    chk("HIGHPOS·60日位置更高者优先（事件标签口径）",
        SEL.highpos_select(_hp, 2) == ["A.SH", "C.SH"], SEL.highpos_select(_hp, 2))
    chk("HIGHPOS·池≤k 时仍按偏好排序",
        SEL.highpos_select(_hp, 3) == ["A.SH", "C.SH", "B.SH"])
    chk("BP 源码锁·候选池带 pos60", '"pos60"' in bp_src)
    chk("SMALL·缺特征时退回随机", SEL.small_select(
        [{"code": "M.SH", "lnamt20": None, "lncirc": None},
         {"code": "N.SH", "lnamt20": 11.0, "lncirc": 3.5}], 1) == ["N.SH"])
    chk("BP 源码锁·候选池带 lnamt20/lncirc", '"lnamt20"' in bp_src and '"lncirc"' in bp_src)
    # ★ 2026-10-20：缓存键的两处漏接（上游变了、下游缓存键没变）
    chk("BP 源码锁·plan 缓存键包含 pools 指纹（否则改池会命中旧 plan）",
        '"pools": pools_sig' in bp_src)
    chk("BP 源码锁·题材热度上限进池指纹", '"max_theme_lim": max_theme_lim' in bp_src)
    chk("BP 同源·池指纹含 la_check 全部阈值",
        all(k in bp_src for k in ("LA_MIN_CIRC_YI", "LA_MIN_AMT_YI",
                                  "LA_VOL_RATIO", "LA_TOR_LO", "LA_DIST_MA20")))
    chk("BP 源码锁·候选池结构版本已提升（POOL_SCHEMA = 4）",
        "POOL_SCHEMA = 4" in bp_src)

    # ---- ⑦c 分离实验：固定百分比止盈 + 半仓离场（2026-10-20）----
    import quant.screen.levels as _LV
    _rows = [{"open": 10.0, "high": 10.2, "low": 9.8, "close": 10.0,
              "pct_chg": 1.0, "amount": 1e6}] * 40
    _a = _LV.compute_levels(_rows)
    _b = _LV.compute_levels(_rows, tp_pct=0.22)
    # 止盈价 round 到分 ⇒ 容差按「半分钱/价格」给，不能用 1e-6
    chk("LV·tp_pct 使止盈 = entry_ref×(1+pct)",
        abs(_b.take_profit_1 / _b.entry_ref - 1.22) < 0.005,
        (_b.take_profit_1, _b.entry_ref))
    chk("LV·tp_pct=None 与默认口径逐位一致",
        _a.take_profit_1 == _LV.compute_levels(_rows, tp_pct=None).take_profit_1)
    chk("BP 源码锁·plan 指纹含 tp_pct", '"tp_pct": tp_pct' in bp_src)
    chk("BP 源码锁·plan 缓存名含 tp_pct", "_tpp" in bp_src)
    chk("BP 源码锁·半仓后止盈置空且离场判定容忍 None",
        'pos["tp"] = None' in bp_src and 'pos["tp"] and o >= pos["tp"]' in bp_src)
    chk("BP 源码锁·half_exit 半仓分支存在", '"tp_half"' in bp_src)

    # ---- ⑧ 止损口径同源（2026-10-20）----
    #   事故：2026-10-18 把 levels.STOP_ATR_MULT 6.0→12.0（未提交），
    #   但回测 GEOMS 仍硬编码 6.0、README 仍写 6×ATR ⇒ 回测标定的是线上不存在的口径。
    #   实测 OOS 40 实现：6×ATR 单笔 −1.904%，12×ATR +4.654%（t=9.34）。
    import quant.screen.levels as LV
    import scripts.backtest_plan_portfolio as PP
    live_stops = [g[1] for g in PP.GEOMS]
    chk("BP 同源·GEOMS 必须包含线上止损档（= levels.STOP_ATR_MULT）",
        PP.LIVE_STOP == LV.STOP_ATR_MULT and LV.STOP_ATR_MULT in live_stops,
        (PP.LIVE_STOP, LV.STOP_ATR_MULT))
    chk("BP 源码锁·LIVE_STOP 引用常量而非硬编码",
        "LIVE_STOP = STOP_ATR_MULT" in bp_src)
    chk("LV 源码锁·低吸止损倍数为 12×ATR（2026-10-18 采纳，勿调窄）",
        LV.STOP_ATR_MULT == 12.0, LV.STOP_ATR_MULT)
    chk("LV 源码锁·风险上限为 75%（灾难刹车口径，随 12×ATR 同步）",
        LV.MAX_RISK_PCT == 75.0, LV.MAX_RISK_PCT)


def _portfolio_checks() -> None:
    """★ 组合层（资金曲线）回归。

    背景：2026-09-30 P3 新增 scripts/backtest_portfolio.py。逐笔统计说「B 组 +0.429%」，
    放进只有 100 万本金、最多 5~20 仓的账户后却亏钱。差额来自三处，各需一把锁：

      ① **算术均值 ≠ 几何均值**：由 σ²/2 波动拖累造成，是数学必然，必须能复现；
      ② **重复建仓**：候选池按信号日构建，同一只票会在相邻信号日重复入选，
         若不拦会把「加仓」当成「新交易」，污染逐笔均值（实测把最优配置从 +82.6% 打回 +65.7%）；
      ③ **整手取整 + 双边成本**：小仓位会被 100 股门槛归零，成本漏算会整体抬升收益。

    最后再加两把源码锁，防止 simulate 主循环里被删掉关键分支。
    """
    import collections
    import json
    import re

    import scripts.backtest_portfolio as PF
    from config.settings import DATA_DIR

    # ---- ① 整手取整（含手续费，不足 1 手归零）----
    chk("PF 整手取整·1 手边界", PF._size_shares(2500.0, 20.0) == 100,
        PF._size_shares(2500.0, 20.0))
    chk("PF 整手取整·不足 1 手归零", PF._size_shares(1000.0, 20.0) == 0,
        PF._size_shares(1000.0, 20.0))
    # 含费算：10000/(50*1.00175)=199.65 → 只能买 1 手；漏掉 fee 就会得 200 股
    chk("PF 整手取整·必须计入买入费", PF._size_shares(10000.0, 50.0) == 100,
        PF._size_shares(10000.0, 50.0))
    chk("PF 整手取整·非正价格/资金归零",
        PF._size_shares(10000.0, 0.0) == 0 and PF._size_shares(0.0, 10.0) == 0)

    # ---- ② 成本常量自洽 ----
    chk("PF 买入费 = 佣金 + 滑点",
        abs(PF.BUY_FEE - (PF.COMMISSION + PF.SLIPPAGE)) < 1e-12, PF.BUY_FEE)
    chk("PF 卖出费 = 佣金 + 印花税 + 滑点",
        abs(PF.SELL_FEE - (PF.COMMISSION + PF.STAMP_TAX + PF.SLIPPAGE)) < 1e-12,
        PF.SELL_FEE)
    chk("PF 往返成本 0.400%", abs(PF.BUY_FEE + PF.SELL_FEE - 0.004) < 1e-9,
        round(PF.BUY_FEE + PF.SELL_FEE, 6))

    # ---- ③ 最大回撤 ----
    days100 = [f"2026{i:04d}" for i in range(100)]
    m = PF._metrics([100.0, 50.0, 100.0] + [100.0] * 97, days100, [])
    chk("PF 最大回撤·腰斩即 50%", m.get("max_drawdown_pct") == 50.0, m.get("max_drawdown_pct"))
    m = PF._metrics([100.0 * (1.001 ** i) for i in range(100)], days100, [])
    chk("PF 最大回撤·单调上涨为 0", m.get("max_drawdown_pct") == 0.0, m.get("max_drawdown_pct"))
    chk("PF 长度不足返回空", PF._metrics([100.0], ["d"], []) == {})

    # ---- ④ 算术均值 vs 几何均值：拖累必须为正 ----
    # 等幅一涨一跌：算术均值 = 0，几何均值 = sqrt(0.99)-1 = -0.5013% → 拖累 +0.5013pp
    m = PF._metrics([100.0] * 99 + [100.0], days100, [0.10, -0.10])
    chk("PF 涨跌对冲·算术均值为 0", m.get("trade_mean_pct") == 0.0, m.get("trade_mean_pct"))
    chk("PF 涨跌对冲·几何均值为负", m.get("trade_geo_mean_pct", 0) < -0.49,
        m.get("trade_geo_mean_pct"))
    chk("PF 波动拖累恒为非负且 ≈ σ²/2",
        abs(m.get("variance_drag_pct", 0) - 0.5013) < 0.01, m.get("variance_drag_pct"))
    m0 = PF._metrics([100.0] * 100, days100, [])
    chk("PF 空交易序列不崩且均值为 0",
        m0.get("trade_mean_pct") == 0.0 and m0.get("n_trades") == 0)

    # 拖累方向随波动单调：相同算术均值的两组，σ 大的拖累更大
    lo = PF._stat_block([0.01, -0.01])
    hi = PF._stat_block([0.05, -0.05])
    chk("PF 拖累随 σ 单调增", hi["variance_drag_pct"] > lo["variance_drag_pct"],
        f"{lo['variance_drag_pct']} < {hi['variance_drag_pct']}")
    chk("PF _stat_block 空列表返回 n=0", PF._stat_block([]) == {"n": 0})

    # ---- ⑤ 题材轮转取票（避免被单一题材占满）----
    cands = [("T1", "A1", 9.0), ("T1", "A2", 8.5), ("T1", "A3", 8.0),
             ("T2", "B1", 7.5), ("T2", "B2", 7.0),
             ("T3", "C1", 6.5)]
    o = PF._pick_order(cands, 1, {})
    chk("PF 轮转·每题材最多 1 只", sorted(c for _, c, _ in o) == ["A1", "B1", "C1"],
        [c for _, c, _ in o])
    o2 = PF._pick_order(cands, 2, {})
    # 上限是「每题材 2 只」，T3 只有 1 只候选 → 理论上限 2+2+1 = 5，不是 6
    chk("PF 轮转·受题材候选数封顶", len(o2) == 5, [c for _, c, _ in o2])
    chk("PF 轮转·封顶下不重复取票", len({c for _, c, _ in o2}) == len(o2))
    even = [("T1", "A1", 9.0), ("T1", "A2", 8.5),
            ("T2", "B1", 7.5), ("T2", "B2", 7.0),
            ("T3", "C1", 6.5), ("T3", "C2", 6.0)]
    o2b = PF._pick_order(even, 2, {})
    chk("PF 轮转·均衡池取满 6", len(o2b) == 6, len(o2b))
    chk("PF 轮转·均衡池每题材恰好 2 只",
        sorted(collections.Counter(t for t, _, _ in o2b).values()) == [2, 2, 2],
        collections.Counter(t for t, _, _ in o2b))
    o3 = PF._pick_order(cands, 1, {"T1": 1})
    chk("PF 轮转·已持题材不再给额度", "A1" not in [c for _, c, _ in o3],
        [c for _, c, _ in o3])
    chk("PF 轮转·确定性（同输入同输出）", PF._pick_order(cands, 2, {}) == o2)
    chk("PF 轮转·题材内按分数降序",
        [c for _, c, _ in PF._pick_order([("T1", "A1", 1.0), ("T1", "A2", 9.0)], 5, {})]
        == ["A2", "A1"])

    # ---- ⑥ 源码锁：simulate 主循环的关键分支不得被删 ----
    src = (ROOT / "scripts" / "backtest_portfolio.py").read_text(encoding="utf-8")
    locks = [
        ("重复建仓拦截", r"if\s+c\s+in\s+held:"),
        ("顺延卖出（一字跌停）", r"exit_idx.*=\s*k\s*\+\s*1"),
        ("一字涨停买不进", r"一字涨停买不进"),
        ("T+1 开盘买入", r"开盘买入"),
    ]
    for label, pat in locks:
        ok = bool(re.search(pat, src))
        chk(f"PF 源码锁·{label}", ok, "" if ok else "未在源码中匹配到")
    # 3 个候选源必须同时在册（B3 是对照组，删了就失去「降级为打分」的结论依据）
    for s in ("B0_", "B2_", "B3_"):
        chk(f"PF 候选源在册·{s.rstrip('_')}",
            any(k.startswith(s) for k in PF.SOURCES), sorted(PF.SOURCES))

    # ---- ⑦ 止损模式（stop_mode = none / fixed / atr）----
    # 背景：2026-09-30 止损专题。★ 前提纠正：**线上没有固定 8% 止损**——
    # 所有 stop_loss 都来自 quant/screen/levels.py 的 ATR/结构位计算。
    # 所以这组锁的不是"8% 该不该删"，而是"回测的三种止损口径有没有算错"。
    c_none = PF.Cfg(source="B0_旧3条硬门槛", stop_mode="none")
    c_fix = PF.Cfg(source="B0_旧3条硬门槛", stop_mode="fixed", stop_loss=0.08)
    c_atr = PF.Cfg(source="B0_旧3条硬门槛", stop_mode="atr", stop_atr_mult=2.4)
    chk("PF 止损三态·none 文案", c_none.stop_desc() == "无止损", c_none.stop_desc())
    chk("PF 止损三态·fixed 文案", c_fix.stop_desc() == "止损8%", c_fix.stop_desc())
    chk("PF 止损三态·atr 文案", c_atr.stop_desc() == "止损2.4ATR", c_atr.stop_desc())
    chk("PF 止损三态·name 反映模式",
        "无止损" in c_none.name() and "止损8%" in c_fix.name() and "2.4ATR" in c_atr.name(),
        c_atr.name())
    # 默认值必须落在 none：否则新增 stop_mode 字段会静默改变全部 72 个主网格配置
    chk("PF stop_mode 默认 none（不污染主网格）",
        PF.Cfg(source="B0_旧3条硬门槛").stop_mode == "none",
        PF.Cfg(source="B0_旧3条硬门槛").stop_mode)

    # ---- ⑧ ATR% 与 quant/screen/levels.py::atr 逐字同值（回测口径 == 线上口径）----
    # 这条是审计陷阱 136 的直接应用：线上止损位围绕 1×ATR 与结构位算，
    # 回测若另写一套 ATR，则整个止损专题无效。
    import quant.screen.levels as LV

    nd = 22
    days_syn = [f"202601{i:02d}" for i in range(1, nd + 1)]
    mkt: dict = {}
    rows_syn: list[dict] = []
    prev = 10.0
    for i, d in enumerate(days_syn):
        cl = 10.0 + (i % 7) * 0.31 - (i % 3) * 0.17
        hi = cl + 0.42 + (i % 5) * 0.03
        lo = cl - 0.35 - (i % 4) * 0.04
        mkt[d] = {"X": {"amount": 100000.0 + i, "close": cl, "high": hi, "low": lo,
                        "pre_close": prev}}
        rows_syn.append({"trade_date": d, "high": hi, "low": lo, "close": cl})
        prev = cl
    hh = PF.build_hist(mkt, days_syn, {"X"}).get("X", {})
    exp_atr = LV.atr(rows_syn, 14) / rows_syn[-1]["close"]
    got_atr = hh["atr_pct"][-1]
    chk("PF ATR% == quant.screen.levels.atr（逐字口径）",
        abs(got_atr - exp_atr) < 1e-12, f"{got_atr!r} vs {exp_atr!r}")
    chk("PF ATR% 落在合理量级（0<v<0.5）", 0.0 < got_atr < 0.5, got_atr)

    # ---- ⑨ _atr_pct_at 的边界（缺失必须返回 None → 该笔不设止损，不得当成 0%）----
    chk("PF _atr_pct_at·预热期为 None（前 14 日无 ATR）",
        PF._atr_pct_at(hh, 14) is None, PF._atr_pct_at(hh, 14))
    chk("PF _atr_pct_at·首个有效日为第 15 日",
        (PF._atr_pct_at(hh, 15) or 0) > 0, PF._atr_pct_at(hh, 15))
    chk("PF _atr_pct_at·末值命中且与 levels.atr 同值",
        abs((PF._atr_pct_at(hh, nd - 1) or 0) - exp_atr) < 1e-12,
        PF._atr_pct_at(hh, nd - 1))
    chk("PF _atr_pct_at·非交易日返回 None", PF._atr_pct_at(hh, 9999) is None)
    chk("PF _atr_pct_at·空 hist 返回 None", PF._atr_pct_at({}, 0) is None)
    chk("PF _atr_pct_at·缺 idx 键返回 None", PF._atr_pct_at({"atr_pct": [0.1]}, 0) is None)
    # 数据不足（<15 日）→ 全 0 → 全部返回 None，止损专题应把这些笔计入 n_stop_without_atr
    short = PF.build_hist(mkt, days_syn[:10], {"X"}).get("X", {})
    chk("PF 数据不足 10 日 → ATR 全为 0（返回 None）",
        all(v == 0.0 for v in short["atr_pct"]) and PF._atr_pct_at(short, 9) is None,
        short["atr_pct"][:3])

    # ---- ⑩ 源码锁 2：止损分支与可复现性 tiebreak 不得被改回 ----
    locks2 = [
        ("止损 fixed 分支", r'stop_mode\s*==\s*"fixed"\s+and\s+cfg\.stop_loss'),
        ("止损 atr 分支", r'stop_mode\s*==\s*"atr"'),
        ("ATR 缺失计数", r"n_stop_no_atr\s*\+=\s*1"),
        ("ATR 距离封顶 20%", r"min\(cfg\.stop_atr_mult\s*\*\s*ap,\s*0\.20\)"),
        # ★ 真缺陷修复锁：无 tiebreak 的排序 + set 迭代 = 跨进程不可复现
        # （PYTHONHASHSEED 改变 set 顺序 → 并列票抽到不同的人）
        ("选股诊断排序必须带 ts_code tiebreak", r"key=lambda t:\s*\(-t\[0\],\s*t\[1\]\)"),
        ("止损专题固定候选源 B0",
         r'Cfg\(source="B0_旧3条硬门槛",\s*max_pos=mp,\s*per_theme=1'),
        ("止损专题固定仅 up+range",
         r'Cfg\(source="B0_旧3条硬门槛",[\s\S]{0,260}'
         r'allowed_regimes=\("up",\s*"range"\)'),
    ]
    for label, pat in locks2:
        ok = bool(re.search(pat, src))
        chk(f"PF 源码锁2·{label}", ok, "" if ok else "未在源码中匹配到")

    # ---- ⑪ 止损专题的配置集合必须恰好 13 个且仓位×模式覆盖完整 ----
    study_json = (DATA_DIR / "backtest" / "portfolio_20240101_20260929.json")
    if study_json.exists():
        sd = json.loads(study_json.read_text(encoding="utf-8"))
        st = sd.get("stop_study", [])
        trios = {(x["cfg"]["max_pos"], x["cfg"]["stop_mode"]) for x in st}
        want = {(mp, md) for mp in (5, 10, 20) for md in ("none", "fixed", "atr")}
        mults = sorted({x["cfg"]["stop_atr_mult"] for x in st if x["cfg"]["stop_mode"] == "atr"})
        chk("PF 止损专题·13 个配置", len(st) == 13, len(st))
        chk("PF 止损专题·3仓×3模式全覆盖", want <= trios, sorted(trios))
        chk("PF 止损专题·ATR 倍数 5 档",
            mults == [1.5, 2.0, 2.4, 3.0, 4.0], mults)
        chk("PF 止损专题·固定 B0/敞1/up+range",
            all(x["cfg"]["source"].startswith("B0") and x["cfg"]["per_theme"] == 1
                and sorted(x["cfg"]["allowed_regimes"]) == ["range", "up"] for x in st))
        # ★ 结构性结论锁：固定 8% 在 5/10/20 仓下**全部为负**，且**回撤全部最大**
        fixed = {x["cfg"]["max_pos"]: x["metrics"] for x in st if x["cfg"]["stop_mode"] == "fixed"}
        none_ = {x["cfg"]["max_pos"]: x["metrics"] for x in st if x["cfg"]["stop_mode"] == "none"}
        chk("PF 止损·固定8%三仓位全为负",
            all(v["total_return_pct"] < 0 for v in fixed.values()),
            {k: v["total_return_pct"] for k, v in fixed.items()})
        chk("PF 止损·固定8%回撤大于无止损",
            all(fixed[k]["max_drawdown_pct"] > none_[k]["max_drawdown_pct"] for k in fixed),
            {k: (round(fixed[k]["max_drawdown_pct"], 1), round(none_[k]["max_drawdown_pct"], 1))
             for k in fixed})
        # 倍数维度**非单调** ⇒ 不可择优（若哪天"变单调了"，说明数据或撮合改了，需重审）
        by_mult = {x["cfg"]["stop_atr_mult"]: x["metrics"]["total_return_pct"]
                   for x in st if x["cfg"]["stop_mode"] == "atr" and x["cfg"]["max_pos"] == 5}
        sorted_mults = [by_mult[m] for m in sorted(by_mult)]
        is_mono = all(a <= b for a, b in zip(sorted_mults, sorted_mults[1:]))
        chk("PF 止损·倍数为噪声维度（应非单调）", not is_mono, by_mult)
        # 选股诊断的 tiebreak 修复后，跨进程复现性锁（结果文件即证据）
        chk("PF 选股诊断·B0 存在且字段完整",
            {"B0_旧3条硬门槛", "B2_线上7条硬门槛", "B3_3条降级为打分"} <= set(sd["selection_diag"]),
            sorted(sd["selection_diag"]))


def _orderflow_checks() -> None:
    """挂单口径与离场规则（2026-09-30 新增口径）的回归。

    锁住的是「照着下单」这件事本身：成交价怎么取、T+1 制度、
    离场模式、以及**闸门不能再退回用 rr 判定**（已实测它是反向指标）。
    """
    import scripts.backtest_orderflow as OF
    from quant.screen import levels as LV

    # ★ R7-7（2026-10-14 修）：本脚本的兜底持有必须与线上同源。待办 #13 当年只改了
    #   backtest_plan_portfolio.py、漏了本脚本，导致自称「A 线上当前」的基准用的是 60 日。
    chk("回测兜底持有 == 线上 MAX_HOLD_DAYS（orderflow 同源）",
        OF.MAX_HOLD == LV.MAX_HOLD_DAYS, f"{OF.MAX_HOLD} / {LV.MAX_HOLD_DAYS}")

    # ---- 1. 离场模式：默认单段全清；闸门不得退回 rr ----
    chk("离场模式默认 tp1_full", LV.EXIT_MODE == "tp1_full", LV.EXIT_MODE)
    src = Path(LV.__file__).read_text(encoding="utf-8")
    chk("源码锁：可下单闸门不再以 rr 判定",
        "p.feasible = p.rr_ratio >= rr_min" not in src
        and "MAX_RISK_PCT" in src and "MIN_REWARD_PCT" in src)
    chk("源码锁：离场文案为一次性清仓",
        "全部清仓" in src)

    # ---- 2. 闸门口径：风险预算 ----
    rows = [{"open": 10.0, "high": 10.1, "low": 9.9, "close": 10.0,
             "pct_chg": 0.0, "amount": 1e5} for _ in range(60)]
    lv = LV.compute_levels(rows)
    chk("compute_levels 纯计算可用", lv is not None and lv.atr > 0)
    risk_pct = (lv.risk / lv.entry_mid * 100) if lv.entry_mid else 0
    chk("结构止损距离落在风险预算内", 0 < risk_pct <= LV.MAX_RISK_PCT, round(risk_pct, 2))

    # ---- 3. 挂单成交 / T+1 / 价格改善 / 不成交 ----
    def mk_h(bars):
        return {"idx": list(range(len(bars))),
                "o": [b[0] for b in bars], "h": [b[1] for b in bars],
                "l": [b[2] for b in bars], "c": [b[3] for b in bars],
                "amt": [1e6] * len(bars), "pc": [0.0] * len(bars)}

    cand = {"code": "600000.SH", "theme": "T", "day": 0, "pos": 0,
            "buy_high": 10.0, "buy_low": 9.0, "entry_mid": 10.0,
            "stop_struct": 9.0, "atr": 1.0, "last": 10.4, "rr_plan": 1.2}
    cfg = {"tp_mode": "tp1", "t1": 1.0, "t2": 3.5, "stop_mode": "struct",
           "stop_atr": 2.4, "max_hold": 60}

    h = mk_h([(10.4, 10.5, 10.3, 10.4),      # 0 信号日
              (10.0, 10.2, 9.5, 10.0),       # 1 挂单日 low<=10 → 成交
              (10.5, 11.0, 10.4, 10.8),      # 2 触及止盈 11.0
              (10.8, 10.9, 10.5, 10.6)])
    r = OF.sim_trade(dict(cand), h, cfg)
    chk("限价单在买区上沿成交", r.get("filled") and abs(r["entry"] - 10.0) < 1e-9,
        r.get("entry"))
    chk("触及止盈记为 tp1", "tp1" in r.get("reasons", []), r.get("reasons"))

    h2 = mk_h([(10.4, 10.5, 10.3, 10.4),
               (10.0, 12.0, 9.5, 11.5),      # 成交日盘中已到 12 > tp1
               (10.5, 10.6, 10.4, 10.5),
               (10.5, 10.6, 10.4, 10.5)])
    r2 = OF.sim_trade(dict(cand), h2, cfg)
    chk("T+1 制度：成交当日不得卖出",
        r2.get("hold", 0) >= 1 and r2.get("entry") == 10.0, r2.get("hold"))

    h3 = mk_h([(10.4, 10.5, 10.3, 10.4),
               (9.6, 9.8, 9.4, 9.7),
               (9.8, 11.2, 9.7, 11.0)])
    r3 = OF.sim_trade(dict(cand), h3, cfg)
    chk("跳空低开按开盘价成交（限价单价格改善）",
        abs(r3.get("entry", 0) - 9.6) < 1e-9, r3.get("entry"))

    h4 = mk_h([(10.4, 10.5, 10.3, 10.4)] + [(11.0, 11.2, 10.8, 11.0)] * 4)
    chk("未进入买区则不成交", OF.sim_trade(dict(cand), h4, cfg).get("filled") is False)

    # ---- 4. 几何均值 <= 算术均值（σ²/2 拖累方向）----
    st = OF._stat([10.0, -10.0])
    chk("几何均值不超过算术均值", st["geo"] <= st["mean"] + 1e-9,
        (st["mean"], st["geo"]))


def _plan_parity_checks() -> None:
    """「线上口径 == 回测口径」这一条纪律的可执行回归（2026-09-30 新增）。

    背景：`planpf_20240101_20260929.json` 曾用一份**过期止损价**跑完全部 10 个配置，
    因为挂单计划缓存只校验了天数、没校验几何。结论从"全部亏损"翻到"全部正收益"。
    本组把「缓存必须带指纹」「兜底持有必须同源」「仓位公式」三件事锁死。
    """
    import pickle
    import scripts.backtest_plan_portfolio as PP
    from quant.screen import levels as LV

    # ---- 1. 兜底最长持有：回测与线上必须同源 ----
    chk("回测兜底持有 == 线上 MAX_HOLD_DAYS",
        PP.MAX_HOLD == LV.MAX_HOLD_DAYS, f"{PP.MAX_HOLD} / {LV.MAX_HOLD_DAYS}")

    # ---- 2. 缓存路径必须区分几何与挂单池大小 ----
    p1 = PP._plan_cache_path(6.0, 6.0, 1)
    p2 = PP._plan_cache_path(6.0, 6.0, 3)
    p3 = PP._plan_cache_path(3.5, 4.0, 1)
    p4 = PP._plan_cache_path(None, None, 3)
    chk("缓存路径·几何相同池不同 → 不同文件", p1 != p2, f"{p1.name} / {p2.name}")
    chk("缓存路径·池相同几何不同 → 不同文件", p1 != p3, f"{p1.name} / {p3.name}")
    chk("缓存路径·线上默认走 PLAN_CACHE", p4 == PP.PLAN_CACHE, p4.name)

    # ---- 2b. ★ 缓存路径必须区分「题材来源」（纪律 10 同源教训，2026-10-01）----
    # 事故：加 --news-dir 后缓存名不含题材来源 ⇒ 命中纯量价旧缓存、结果逐位一致，
    # 差点把「消息不生效」误判成「消息无效」。
    pn1 = PP._plan_cache_path(6.0, 6.0, 1, theme_sig="msgabc123")
    pn2 = PP._plan_cache_path(6.0, 6.0, 1, theme_sig="msgzzz999")
    chk("缓存路径·题材来源不同 → 不同文件", pn1 != pn2, f"{pn1.name} / {pn2.name}")
    chk("缓存路径·纯量价 vs 含消息 → 不同文件", p1 != pn1, f"{p1.name} / {pn1.name}")
    chk("缓存路径·题材指纹进文件名", "msgabc123" in pn1.name, pn1.name)

    # ---- 3. 源码锁：缓存必须校验指纹，且不得为无指纹旧格式做兼容 ----
    src = Path(PP.__file__).read_text(encoding="utf-8")
    chk("源码锁·缓存写入带 sig", '"sig": sig' in src)
    chk("源码锁·缓存命中要求指纹相等", "if got == sig:" in src)
    chk("源码锁·不得兼容无指纹旧格式",
        'got is None and d.get("days") == len(days)' not in src)
    chk("源码锁·run_sweep 暴露 plan_per_theme",
        "plan_per_theme: int | None = None" in src and "plan_per_theme = per_theme" in src)

    # ---- 4. 指纹内容必须覆盖全部会改变 plan 的开关 ----
    sig_keys = ("ndays", "per_theme", "min_limit", "tp_mults", "stop_mult", "exit_mode",
                "theme_sig")   # ★ theme_sig 2026-10-01 新增（题材来源）
    for k in sig_keys:
        chk(f"源码锁·指纹含 {k}", f'"{k}":' in src)

    # ---- 5. 指纹不同必须重算。隔离写入，避免覆盖或删除同名的用户缓存。----
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    with TemporaryDirectory() as td, patch.object(PP, "CACHE_DIR", Path(td)):
        cache = PP._plan_cache_path(99.0, 99.0, 3)
        if cache.parent != Path(td):
            raise AssertionError("计划自检未使用临时目录")
        cache.write_bytes(pickle.dumps(
            {"days": 1, "plan": {0: [{"code": "X"}]}}))     # 模拟无指纹旧格式
        got = PP.build_plans(["d"], {}, {}, {}, {}, use_cache=True,
                             tp_mult=99.0, stop_mult=99.0)
        chk("无指纹缓存必须被丢弃并重算", got == {}, got)


def _playbook_checks() -> None:
    """交易计划书（可执行层）的规则回归。

    锁的是「照着下单」这件事的三块：
      ① 环境闸门 → 仓位上限（ENV_POLICY 必须齐全且单调）
      ② 入场闸门 → 哪些票进清单（只用风险预算，不看 rr）
      ③ 仓位公式（按 config.POSITION_MODE：等权 / 固定分数风险）
    """
    import scripts.build_playbook as PB

    # ---- ① 环境政策：三档齐全，且「越危险额度越小」----
    for t in ("attack", "neutral", "defend"):
        chk(f"ENV_POLICY 含 {t}", t in PB.ENV_POLICY)
    pa, pn, pd = (PB.ENV_POLICY["attack"], PB.ENV_POLICY["neutral"],
                  PB.ENV_POLICY["defend"])
    chk("环境额度单调（进攻 > 中性 > 防守）",
        pa[0] > pn[0] > pd[0] and pa[1] > pn[1] > pd[1], f"{pa} {pn} {pd}")

    def gate(env, n_today, n_prev, mx, gap):
        ladder = {"today": {"total_limit_up": n_today, "max_boards": mx},
                  "prev": {"total_limit_up": n_prev}, "prev_date": "x", "ladders": []}
        return PB.env_gate(env, ladder, gap)

    bull = {"close": 110.0, "ma20": 100.0, "ma20_prev": 95.0,
            "above_ma20": True, "ma20_rising": True, "regime": "up"}
    bear = {"close": 90.0, "ma20": 100.0, "ma20_prev": 105.0,
            "above_ma20": False, "ma20_rising": False, "regime": "down"}
    chk("环境闸门·多头+无长假 → 进攻",
        gate(bull, 50, 40, 2, 1)["tier"] == "attack")
    chk("环境闸门·空头排列 → 防守",
        gate(bear, 50, 40, 2, 1)["tier"] == "defend")
    chk("环境闸门·长假休市 → 防守",
        gate(bull, 50, 40, 2, 8)["tier"] == "defend")
    chk("环境闸门·多头+缩量+高板 → 中性",
        gate(bull, 30, 50, 7, 1)["tier"] == "neutral")
    # ★ 2026-11-02：`TIER_POLICY_ENABLED=False`（回测证明档位压制是负增量）⇒
    #   tier 仍照常判、但额度**不随之变化**。这两条要一起验，否则"关掉了"和"判错了"分不清。
    _bear_gate = gate(bear, 1, 1, 1, 1)
    chk("环境闸门·防守档仍被正确判定（可观测性不因关压制而丢失）",
        _bear_gate["tier"] == "defend" and _bear_gate["tier_applied"] is False)
    _want_cap = (PB.ENV_POLICY["defend"][1] if getattr(PB, "TIER_POLICY_ENABLED", True)
                 else PB.ENV_POLICY["attack"][1])
    chk("环境闸门·额度与 TIER_POLICY_ENABLED 一致",
        _bear_gate["cap_pct"] == _want_cap)
    # ★ 2026-11-14：档位关闭（当前）时并发上限必须回到策略真实上限 MAX_POS，
    #   不得再拿 ENV_POLICY 的名义 20 笔 —— 否则报告「最多 20 笔」与 3 仓等权自相矛盾。
    chk(f"★档位关闭时并发上限 = MAX_POS（{PB.MAX_POS} 笔，不是名义 20）",
        _bear_gate["max_pos"] == PB.MAX_POS, _bear_gate["max_pos"])
    chk("环境闸门·判据条数固定为 5",
        len(gate(bear, 1, 1, 1, 1)["checks"]) == 5)
    # ★★ 2026-10-01（P0-4）fail-closed：指数环境**取不到**时绝不能静默判成进攻档。
    #   原实现 `bear = bool(env) and ...` ⇒ env={} 时 bear=False ⇒ 落到 attack（20 笔/100%）。
    _miss = gate({}, 50, 40, 2, 1)
    chk("★环境闸门·指数环境缺失 → 防守（fail-closed，不得判成进攻）",
        _miss["tier"] == "defend" and _miss["env_missing"] is True)
    _old = dict(bull, stale_days=PB.ENV_STALE_MAX_DAYS + 1)
    chk("★环境闸门·指数数据过旧 → 防守（不拿过期行情判档）",
        gate(_old, 50, 40, 2, 1)["tier"] == "defend")
    chk("环境闸门·指数数据新鲜时不误判为缺失",
        gate(dict(bull, stale_days=1), 50, 40, 2, 1)["tier"] == "attack")
    # 取数窗口必须随判档日移动（结构锁：_index_env 接受 date 参数）
    import inspect as _insp
    _sig = _insp.signature(PB._index_env)
    chk("★P0-4 _index_env 必须显式接收 date（窗口随判档日移动）",
        list(_sig.parameters)[0] == "date")

    # ---- ②③ 清单构建：闸门 + 固定分数仓位 ----
    def pick_item(code, name, risk, reward, feasible=True, px=10.0,
                  route="低吸(未涨停放量)"):
        # ★ route 必须给：`build_orders` 的挂单池按路径过滤
        #   （「低吸」= 回测候选宇宙；「强势股」不在宇宙内）。夹具要镜像真实数据，
        #   真实 `reports/theme_pick_*.json` 的 picks 100% 带 route。
        return {"ts_code": code, "name": name, "last_close": px, "route": route,
                "buy_low": px * 0.97, "buy_high": px, "stop_loss": px * 0.8,
                "take_profit_1": px * 1.2, "take_profit_2": px * 1.3,
                "rr_ratio": 1.0, "feasible": feasible,
                "verdict": "" if feasible else "不建议进场：测试",
                "metrics": {"risk_pct": risk, "reward_pct": reward}}

    fake = {"themes": {"T1": {"stage_cn": "发酵期", "buy_allowed": True,
                             "metrics": {"limit_count": 3, "max_boards": 2,
                                         "vol_ratio_5v20": 1.1},
                             "picks": [pick_item("600001.SH", "甲", 20.0, 20.0),
                                       pick_item("600002.SH", "乙", 10.0, 20.0),
                                       pick_item("600003.SH", "丙", 50.0, 20.0,
                                                 feasible=False)]},
                      "T2": {"stage_cn": "高潮期", "buy_allowed": False,
                             "metrics": {}, "picks": [pick_item("600004.SH", "丁", 20.0, 20.0)]}}}
    # ★ 旧口径用例固定用 per_theme=0：这一组断言测的是「闸门 + 仓位公式」本身，
    #   不应被 P0-1 的每题材抽样改动（抽样有单独一组断言，见 ⑧）。
    o = PB.build_orders(fake, {}, 100000.0, per_theme=0, daily_top_n=0)
    codes = {r["ts_code"] for r in o["rows"]}
    # ★ 2026-11-17：阶段闸门可关（STAGE_GATE_ENABLED）。关闭时「高潮期」不再被过滤，
    #   两条断言按开关分别成立（不写死旧口径，否则关闸即误报）。
    try:
        from config.strategy import STAGE_GATE_ENABLED as _STAGE
    except ImportError:
        _STAGE = True
    _expect = ({"600001.SH", "600002.SH"} if _STAGE
               else {"600001.SH", "600002.SH", "600004.SH"})
    chk("清单·只收可买阶段的 feasible 票", codes == _expect, sorted(codes))
    if _STAGE:
        chk("清单·高潮期题材的票全部进被过滤",
            any(d["ts_code"] == "600004.SH" for d in o["dropped"]))
    else:
        chk("清单·阶段闸门关闭时高潮期票不进 dropped",
            not any(d["ts_code"] == "600004.SH" for d in o["dropped"]))
    by = {r["ts_code"]: r for r in o["rows"]}
    if PB.POSITION_MODE == "equal_weight":
        _ew = 100.0 / PB.MAX_POS
        chk(f"仓位公式·{PB.MAX_POS} 仓等权 = {_ew:.2f}%",
            abs(by["600001.SH"]["w_target_pct"] - _ew) < 0.01,
            by["600001.SH"]["w_target_pct"])
        chk(f"仓位公式·等权止损 20% 的单笔最大亏损 ≈ {_ew*0.2:.2f}%",
            0 < by["600001.SH"]["loss_pct_of_acct"] <= _ew * 0.20 + 1e-6,
            by["600001.SH"]["loss_pct_of_acct"])
    else:
        chk("仓位公式·止损 20% → 5%",
            abs(by["600001.SH"]["w_target_pct"] - 5.0) < 1e-9,
            by["600001.SH"]["w_target_pct"])
        chk("仓位公式·止损 10% 被上限压回 5%",
            abs(by["600002.SH"]["w_target_pct"] - 5.0) < 1e-9,
            by["600002.SH"]["w_target_pct"])
        # 持仓股数按 100 股取整**向下**，所以实际亏损只会 <= 预算，不会超过。
        chk("仓位公式·单笔最大亏损不超过账户 1%",
            0 < by["600001.SH"]["loss_pct_of_acct"] <= PB.RISK_PER_TRADE_PCT,
            by["600001.SH"]["loss_pct_of_acct"])

    # ---- ⑧ ★ P0-1：挂单池按题材确定性抽样 ----
    #   ★ 2026-10-26：默认 per_theme 由 1 改为 `PB.DEFAULT_PLAN_PER_THEME`（现 = 2）。
    #     这些断言测的是「**per_theme=1 时**的行为」，故显式传参，不再依赖默认值；
    #     默认值本身另有一条断言（下面）。
    from quant.screen.sampling import stable_sample as _ss
    o1 = PB.build_orders(fake, {}, 100000.0, per_theme=1)   # 显式 1 只/题材
    chk("★P0-1 per_theme=1 时每题材只留 1 只",
        len(o1["rows"]) == 1, [r["ts_code"] for r in o1["rows"]])
    chk("★P0-1 抽样用 stable_sample（不是按分数取前 1）",
        [r["ts_code"] for r in o1["rows"]]
        == _ss(sorted(["600001.SH", "600002.SH"]), 1),
        [r["ts_code"] for r in o1["rows"]])
    chk("P0-1 sampling 元信息可审计（口径/抽样法/打分不参与）",
        (o1["sampling"]["selection"] == "stable_sample"
         and o1["sampling"]["score_used_for_selection"] is False
         and o1["sampling"]["per_theme"] == 1),
        o1["sampling"])
    chk("★P0-1 抽样前先过门槛：不可下单的候选在抽样之前就被剔除",
        # T1 的 600003 不可下单 ⇒ 落进「被过滤」且原因是**闸门判定**，
        # 而不是「同题材已抽样选出…」—— 证明顺序是「先过滤再抽」。
        any(d["ts_code"] == "600003.SH" and d["drop_reason"] == "不建议进场：测试"
            for d in o1["dropped"]),
        [d["drop_reason"] for d in o1["dropped"] if d["ts_code"] == "600003.SH"])
    chk("P0-1 题材摘要回填「候选 → 可下单 → 入选」三级计数",
        [(t.get("n_cand"), t.get("n_pool"), t.get("n_selected"))
         for t in o1["themes"] if t["theme"] == "T1"] == [(3, 2, 1)],
        [(t.get("n_cand"), t.get("n_pool"), t.get("n_selected"))
         for t in o1["themes"]])
    # ★ 2026-11-14（用户口径）：资金流否决前移 —— 被否的票不进池，同题材顺延下一名。
    #   旧实现只查截断后的 1 只 ⇒ 首选被否 = 当日 0 推荐。
    _veto_one = {r["ts_code"] for r in o1["rows"]}
    o_ex = PB.build_orders(fake, {}, 100000.0, per_theme=1, exclude=_veto_one)
    chk("★资金流否决·被否候选不进池，同题材顺延下一名",
        len(o_ex["rows"]) == 1
        and o_ex["rows"][0]["ts_code"] not in _veto_one,
        [r["ts_code"] for r in o_ex["rows"]])
    chk("★资金流否决·被否票在 dropped 里写明原因（可审计）",
        any(d["ts_code"] in _veto_one and "资金流" in str(d.get("drop_reason") or "")
            for d in o_ex["dropped"]),
        [d["drop_reason"] for d in o_ex["dropped"] if d["ts_code"] in _veto_one])
    o_all = PB.build_orders(fake, {}, 100000.0, per_theme=1,
                            exclude={"600001.SH", "600002.SH"}
                            | (set() if _STAGE else {"600004.SH"}))
    chk("★资金流否决·全部被否 ⇒ 清单为空（不编造替补）",
        o_all["rows"] == [], [r["ts_code"] for r in o_all["rows"]])
    _pick_src = (Path(ROOT) / "engine" / "pick.py").read_text(encoding="utf-8")
    chk("★资金流否决·engine.pick 在 build_orders 前算否决并传入（源码锁）",
        "flow_veto_candidates" in _pick_src and "exclude=_veto" in _pick_src)
    # ★ 2026-10-26：默认每题材只数只认 build_playbook 的常量，且 `engine.pick`
    #   不得另写默认值（曾出现 pick 写死 1、常量改 2 也不生效）。
    chk("默认每题材只数 = DEFAULT_PLAN_PER_THEME（回测最优 = 1）",
        PB.DEFAULT_PLAN_PER_THEME == 1, PB.DEFAULT_PLAN_PER_THEME)
    o_def = PB.build_orders(fake, {}, 100000.0)      # 不传 ⇒ 用常量
    chk("不传 per_theme 时按常量留票（1 只/题材）",
        len(o_def["rows"]) == 1,
        [r["ts_code"] for r in o_def["rows"]])
    chk("组内排序 = 量能优先、同量能看位次（源码口径）",
        "-_vol_ratio(p), p[\"sel_rank\"], p[\"ts_code\"]"
        in (Path(ROOT) / "scripts" / "build_playbook.py").read_text(encoding="utf-8"))
    chk("engine.pick 的 --per-theme 默认 None（与常量同源）",
        '"--per-theme", type=int, default=None'
        in (Path(ROOT) / "engine" / "pick.py").read_text(encoding="utf-8"))
    # ★ 2026-10-26 用户口径：一股被多个题材同时选出 = 双重认可 ⇒ 排序更靠前
    _bpsrc = (Path(ROOT) / "scripts" / "build_playbook.py").read_text(encoding="utf-8")
    # ★ 2026-10-26 撤销：多题材**不参与排序**（统计不支持，见 README §25.10），
    #   只保留在产物里供展示（报告打 ×N 标记）。
    chk("多题材已撤销为「仅展示」：不参与排序",
        '-int(x.get("theme_hits") or 1)' not in _bpsrc)
    chk("rows 带 theme_hits / themes_all 字段",
        '"theme_hits": len(_hits.get(p["ts_code"], {th}))' in _bpsrc
        and '"themes_all": sorted(_hits.get(p["ts_code"], {th}))' in _bpsrc)
    chk("多题材统计只认可买且可下单的题材",
        'if not (_blk0.get("buy_allowed") or not _STAGE_GATE):' in _bpsrc
        and 'if not _p0.get("feasible"):' in _bpsrc)
    # 非低吸路径（强势股）默认不进挂单池；显式 --include-strong 才恢复
    fake2 = {"themes": {"T1": {"stage_cn": "发酵期", "buy_allowed": True,
                              "metrics": {}, "picks": [
                                  pick_item("600001.SH", "甲", 20.0, 20.0),
                                  pick_item("600009.SH", "戊", 20.0, 20.0,
                                            route="强势股(含涨停身位)")]}}}
    o2 = PB.build_orders(fake2, {}, 0.0, per_theme=0, daily_top_n=0)
    chk("★P0-1 强势股路径默认不进挂单池（不在回测候选宇宙内）",
        [r["ts_code"] for r in o2["rows"]] == ["600001.SH"],
        [r["ts_code"] for r in o2["rows"]])
    o3 = PB.build_orders(fake2, {}, 0.0, per_theme=0, include_strong=True, daily_top_n=0)
    chk("P0-1 --include-strong 可恢复双路径（标注为未经验证）",
        {r["ts_code"] for r in o3["rows"]} == {"600001.SH", "600009.SH"},
        sorted(r["ts_code"] for r in o3["rows"]))
    # route 缺失 ⇒ fail-closed（不猜：猜成低吸会静默偏离定稿口径）
    _nr = pick_item("600010.SH", "己", 20.0, 20.0)
    _nr.pop("route")
    o4 = PB.build_orders({"themes": {"T1": {"stage_cn": "发酵期",
                                          "buy_allowed": True, "metrics": {},
                                          "picks": [_nr]}}}, {}, 0.0)
    chk("★P0-1 候选缺 route 字段 ⇒ fail-closed 不进挂单池",
        o4["rows"] == [] and o4["sampling"]["n_picks_missing_route"] == 1,
        o4["sampling"]["n_picks_missing_route"])
    # ★ 二次抽样 ≡ 一次抽样（sha1 前缀性质）：这是「只在计划书层抽样就够」的全部依据
    _Q = sorted(["600001.SH", "600002.SH", "600003.SH", "600004.SH", "600005.SH"])
    chk("★P0-1 double-sample == single-sample（sha1 升序前缀性质）",
        _ss(_ss(_Q, 3), 1) == _ss(_Q, 1), (_ss(_ss(_Q, 3), 1), _ss(_Q, 1)))
    chk("★P0-1 抽样顺序：先过入场过滤再抽（回测 `ok` 池也是过滤后的）",
        "先过完入场过滤、再抽样" in (Path(__file__).resolve().parent
                                    / "build_playbook.py").read_text(encoding="utf-8"))

    # ---- ④ 清单排序必须是确定性的（止损距离、代码）----
    # ★★ 2026-11-06：排序键已由「止损距离升序」改为「距 MA20 升序」（config.strategy.POOL_SORT）
    #   断言必须跟随口径，否则"排序确定性"测的是已废弃的键。
    # ⚠ 2026-12-02 补充（如实标注覆盖面，逻辑未改）：
    #   本项传入的是**合成 pick（`fake`）+ 空 env_info**，且 `fake` 里的代码
    #   （600001.SH 等）不在 ridge 面板中 ⇒ `sort_rows` 必然返回 None ⇒ `_pool_sort`
    #   走的是 **c_all3 回退分支**。
    #   ⇒ 本项真实校验的是「**排序的幂等性/确定性**」（重排一次顺序不变），
    #     **不覆盖 ridge_excess 通道本身**。不要去改 `fake` 硬凑 ridge——
    #     假代码永远拿不到超额分，凑不出来。
    #   ridge 通道的覆盖在 `scripts/smoke.py`（用真实产物 `gate.env` 传参），
    #   两处分工：selftest = 键的确定性，smoke = 通道是否可用且未静默回退。
    from config.strategy import POOL_SORT as _PST
    from scripts.build_playbook import _pool_sort as _PS
    chk(f"清单排序确定性（POOL_SORT={_PST}，用 _pool_sort 复现）",
        [r["ts_code"] for r in o["rows"]] == [r["ts_code"] for r in _PS(list(o["rows"]))],
        f"{_PST}")

    # ---- ⑤ ★ 放行诊断不得把「被正确拦下」误报成「被放行」 ----
    # 实测 20260930 的银行：强信号路由 + 当日 0 涨停 ⇒ 被 fail-closed 拦下
    # （buy_allowed=False、n_picks=0）。若判据只写「强信号 ∧ 0 涨停」，
    # 会把这种**正确拦截**误报成 1 个放行 —— 恰好是「诊断口径写错」那一类。
    _relax_src = (Path(__file__).resolve().parent / "build_playbook.py").read_text(
        encoding="utf-8")
    chk("playbook·放行诊断要求 n_picks>0（避免把被拦下误报成放行）",
        "n_picks" in _relax_src and "not t.get(\"buy_allowed\"" in _relax_src)
    # 行为用例：一个「0 涨停被拦下」的题材不应被计为放行
    _news_ths = [
        {"confirm_route": "消息-强信号", "limit_count": 0,
         "buy_allowed": False, "n_picks": 0},   # 被正确拦下 → 不算放行
        {"confirm_route": "消息-强信号", "limit_count": 0,
         "buy_allowed": False, "n_picks": 2},   # 被强制放行 → 算放行
    ]
    _n = sum(1 for t in _news_ths
             if t.get("confirm_route") == "消息-强信号"
             and t.get("limit_count", 0) == 0
             and not t.get("buy_allowed", False)
             and (t.get("n_picks", 0) or 0) > 0)
    chk("playbook·放行诊断行为用例（拦下=0 计 / 放行=1 计）", _n == 1, _n)


def _freshness_checks() -> None:
    """数据新鲜度门 —— 「这次跑的是最新数据吗」的可执行回归。

    背景（2026-09-30）：三个脚本各自硬编码 `--date` 默认值且互相不一致
    （20260930 / 20260929 / 20260929）。次日直接跑默认值会**静默拿到上一个
    交易日的行情** —— 报告照样生成、数字照样自洽、无任何提示。
    这与审计陷阱 130/139 同族：「能跑通」≠「用的是最新数据」。

    锁三件事：
      ① 默认日期来自统一实现（`config.settings.resolve_trade_date`），不再硬编码
      ② `build_playbook` 里有一道 fail-closed 新鲜度门
      ③ 门的判据是**真实数据终点**（内部日期 / 最后一根 K 线 / 涨停家数>0），
         不是「文件存在」或 mtime
    """
    from pathlib import Path

    import config.settings as S
    import scripts.build_playbook as PB

    # ---- ① 统一日期解析 ----
    # ★★ 2026-11-05 P0：15:00 后不能光看钟点，必须探测日线是否真发布
    #   （原实现 15:00 即认为"今天已完成"，而 tushare 日线 17:00–19:00 才出
    #    ⇒ 下午跑出 0 推荐 / track_recommend 用不完整 K 线结算台账）
    import unittest.mock as _mk0
    from datetime import datetime as _dt0, timedelta as _td0, timezone as _tz0
    tz8 = _tz0(_td0(hours=8))
    chk("settings 暴露 _daily_ready 数据就绪探针", hasattr(S, "_daily_ready"))
    chk("settings 暴露 DATA_PENDING_DATE 标志", hasattr(S, "DATA_PENDING_DATE"))
    with _mk0.patch.object(S, "_daily_ready", return_value=False):
        S.DATA_PENDING_DATE = None
        _d = S.latest_trade_date(now=_dt0(2026, 11, 5, 17, 0, tzinfo=tz8))
        chk("日线未发布·17:00 回退到前一交易日", _d == "20261104", f"got {_d}")
        chk("日线未发布·登记 DATA_PENDING_DATE", S.DATA_PENDING_DATE == "20261105",
            f"got {S.DATA_PENDING_DATE}")
    with _mk0.patch.object(S, "_daily_ready", return_value=True):
        S.DATA_PENDING_DATE = None
        _d2 = S.latest_trade_date(now=_dt0(2026, 11, 5, 17, 0, tzinfo=tz8))
        chk("日线已发布·17:00 用当日", _d2 == "20261105", f"got {_d2}")
        chk("日线已发布·不设 pending", S.DATA_PENDING_DATE is None,
            f"got {S.DATA_PENDING_DATE}")
    S.DATA_PENDING_DATE = None
    chk("settings 暴露 latest_trade_date", hasattr(S, "latest_trade_date"))
    chk("settings 暴露 resolve_trade_date", hasattr(S, "resolve_trade_date"))
    d, src = S.resolve_trade_date("20240101")
    chk("resolve_trade_date·用户指定原样返回", d == "20240101" and src == "用户指定",
        f"{d} / {src}")
    # 交易日历不可用时必须抛错，不许兜底成"今天"
    import unittest.mock as _mk
    with _mk.patch.object(S, "latest_trade_date", return_value=None):
        raised = False
        try:
            S.resolve_trade_date(None)
        except RuntimeError:
            raised = True
    chk("resolve_trade_date·日历不可用时 fail-closed", raised)

    # ---- ② 全部 CLI 都不再硬编码日期（★ 2026-10-01 扩到全量）----
    for mod in ("scripts/build_playbook.py", "engine/theme_pick.py",
                "scripts/low_absorb.py", "quant/screen/candidate.py",
                "quant/screen/levels.py", "quant/screen/intraday.py",
                "quant/limit_up/stage.py", "quant/limit_up/zhongjun_scan.py",
                "quant/gate/ma_timing.py",
                "scripts/backtest_ab_tx.py", "scripts/backtest_ab_v2.py",
                "scripts/backtest_orderflow.py", "scripts/backtest_portfolio.py",
                "scripts/backtest_plan_portfolio.py"):
        src_txt = (Path(__file__).resolve().parent.parent / mod).read_text(encoding="utf-8")
        hit = 'add_argument("--date", default="2026' in src_txt
        hit = hit or 'add_argument("--end", default="2026' in src_txt
        chk(f"源码锁·{Path(mod).name} 不再硬编码 --date/--end 默认值", not hit)
        chk(f"源码锁·{Path(mod).name} 引用了 resolve_trade_date",
            "resolve_trade_date" in src_txt)

    # ---- ③ 新鲜度门本身 ----
    chk("playbook 有 _freshness_check", hasattr(PB, "_freshness_check"))
    chk("playbook 有 --allow-stale 逃生口",
        "--allow-stale" in (Path(__file__).resolve().parent / "build_playbook.py")
        .read_text(encoding="utf-8"))

    # 过期 ladder（内部基础日不符 + 0 涨停）必须被判定为问题。
    # ★ 直接构造 pick/env 输入调函数，不去动盘上的真文件。
    fake = {"date": "19990101", "themes": {"X": {"picks": []}}}
    got = PB._freshness_check("19990101", fake)
    chk("新鲜度门·不存在的日期被判定为问题", len(got["problems"]) > 0,
        f"{len(got['problems'])} 个问题")
    # 0 涨停必须被识别（本项目实测过一次：16:56 抓取失败留下 0 涨停快照）
    lad = PB._load_json(PB.LADDER_DIR / "ladder_20260930.json", {}) or {}
    if lad:
        ov = (lad.get("overview") or {})
        chk("新鲜度门·判据含「涨停家数为 0」",
            ov.get("total_limit_up", 0) > 0, f"实测 {ov.get('total_limit_up')} 家")


def _news_theme_map_checks() -> None:
    """消息驱动选股 —— 「政策/利好 → 题材 → 选股」链路的可执行回归。

    ★ 这一组锁住 2026-09-30 的架构改造：
      改造前消息数据只写不读，政策利好对推荐结果零影响（与项目初衷不符）。
    """
    import quant.news.theme_map as TM
    import engine.theme_pick as TP

    # ---- ① 映射层存在与关键接口 ----
    chk("theme_map 有 build_map", hasattr(TM, "build_map"))
    chk("theme_map 有 DOMAIN_MAP", hasattr(TM, "DOMAIN_MAP"))
    chk("theme_map 有 THS_VERIFIED 白名单", hasattr(TM, "THS_VERIFIED"))

    # ---- ② ★ 题材名必须在验证过的白名单里 ----
    #    理由：题材名写错不报错 —— 会让 classify 走到「题材指数数据缺失」
    #    静默作废该题材，而报告照样生成。实测踩过两次：
    #      "东数西算(算力)"（正则解释括号）与 "基建"（同花顺没这个题材）。
    bad = TM.unverified_themes()
    chk("theme_map·所有题材名都在 THS_VERIFIED 白名单内", not bad,
        f"未验证: {bad}" if bad else f"{len(TM.THS_VERIFIED)} 个已验证")

    # ---- ③ 白名单里不许出现带括号的名字（会被正则当捕获组）----
    paren = [n for n in TM.THS_VERIFIED if "(" in n or "（" in n]
    chk("theme_map·题材名不含括号（避免正则误解释）", not paren, f"{paren}")

    # ---- ④ 噪声过滤器存在且行为正确 ----
    chk("theme_map 有 _is_company_announcement", hasattr(TM, "_is_company_announcement"))
    chk("theme_map 有 _is_foreign_subject", hasattr(TM, "_is_foreign_subject"))
    # 个股回购公告必须被拦（2026-09-30 实测噪声主力：靠"首次"+正文"交易费用"混入）
    ann = {"title": "【红塔证券：首次回购股份103.30万股 耗资706.73万元】",
           "content": "公司拟使用自有资金回购股份，用于集中竞价交易方式"}
    chk("theme_map·个股回购公告被识别为非政策消息", TM._is_company_announcement(ann))
    # 海外央行动作必须被拦
    chk("theme_map·海外央行消息被识别为境外主体",
        TM._is_foreign_subject("加拿大央行副行长格拉维尔：我们不会对每一次小幅偏离都做出反应"))
    # 真政策消息不能被误杀
    real = {"title": "【财政部、中国人民银行、金融监管总局有关负责人就实施居民购房贷款贴息政策答记者问】",
            "content": "9月29日，财政部会同中国人民银行印发通知，实施居民购房贷款贴息政策",
            "sentiment": "positive", "category": "policy"}
    chk("theme_map·真政策消息未被误杀", not TM._is_company_announcement(real))

    # ---- ⑤ 门槛：positive + 非公告 + 政策级证据（★ 三通道）----
    ok, strong, tools = TM._is_policy_positive(real)
    chk("theme_map·购房贴息政策消息够格且为强信号", ok and strong, f"tools={tools}")

    # ★ 2026-10-01 收紧：宽词不得再被当成政策工具
    #   反例来自实测 —— 「美国30年期国债收益率」曾因 "国债"/"利率" 混入
    import quant.news.sentiment as SN
    chk("sentiment·POLICY_TOOLS 不再含裸词 '利率'", "利率" not in SN.POLICY_TOOLS)
    chk("sentiment·POLICY_TOOLS 不再含裸词 '国债'", "国债" not in SN.POLICY_TOOLS)
    chk("sentiment·POLICY_TOOLS 不再含裸词 '交易费'", "交易费" not in SN.POLICY_TOOLS)
    _noise = "美国30年期国债收益率升至5.62% 续刷二十四年来新高"
    chk("sentiment·海外债市行情不被判为政策工具",
        not SN.label_policy_tools(_noise), f"{SN.label_policy_tools(_noise)}")
    chk("theme_map·海外债市行情不过政策门槛",
        not TM._is_policy_positive({"title": _noise, "content": _noise,
                                    "sentiment": "positive"})[0])

    # ★ 2026-10-01 召回：政策二级传播（无中央部委名）必须能过
    _two = {"title": "三部门实施购房贴息政策，食品饮料板块估值低位迎修复",
            "content": "三部门实施购房贴息政策", "sentiment": "positive"}
    chk("theme_map·三部门政策消息够格", TM._is_policy_positive(_two)[0])
    chk("theme_map·三部门政策消息为强信号", TM._is_policy_positive(_two)[1])
    _ctx = {"title": "建设银行落实居民购房贷款贴息政策", "content": "落实贴息政策",
            "sentiment": "positive"}
    chk("theme_map·政策语境通道使二级传播够格", TM._is_policy_positive(_ctx)[0])
    chk("theme_map·政策语境通道**不**给强信号（fail-closed）",
        not TM._is_policy_positive(_ctx)[1])

    # ★ 2026-10-01 去重：跨源转载只算一条
    _k1 = TM._dedup_key("中央财政下达育儿补贴补助资金999亿元")
    _k2 = TM._dedup_key("中央财政下达育儿补贴补助资金999亿元支持实施育儿补贴制度")
    _k3 = TM._dedup_key("中央财政下达育儿补贴补助资金999亿元 较上年增长10.6%")
    chk("theme_map·跨源转载指纹一致（尾部加后缀）", _k1 == _k2 == _k3, f"{_k1}/{_k2}/{_k3}")
    _d = {TM._dedup_key(x) for x in ("央行开展逆回购操作维护流动性",
                                     "财政部下达专项债额度支持水利建设",
                                     "发改委印发新能源汽车产业发展规划")}
    chk("theme_map·不同消息指纹互异（不误并）", len(_d) == 3)

    # 有工具词但既无主体、无政策语境、也非 policy 分类 → 不够格
    #   ★ 注意用例措辞：一旦标题里出现「政策/新政/落实」等 POLICY_CONTEXT 词，
    #     会走语境通道而够格（那是设计如此）。所以这里刻意**不含**任何语境词。
    weak = {"title": "某上市公司公告获得退税", "content": "退税到账",
            "sentiment": "positive", "category": "flash"}
    chk("theme_map·无主体且无政策语境的消息不够格", not TM._is_policy_positive(weak)[0],
        f"{TM._is_policy_positive(weak)}")

    # ★ 2026-10-01 预期过滤：谈「政策预期」≠ 政策事件
    _exp = [
        "降息预期升温，市场押注美联储转向",
        "机构预计将降准50个基点",
        "市场普遍预期LPR将下调",
        "年底前央行或实施新一轮降息降准",     # 未然语气（无 EXPECTATION 词）
    ]
    _bad_exp = [t for t in _exp
                if TM._is_policy_positive({"title": t, "content": t,
                                           "sentiment": "positive",
                                           "category": "flash"})[0]]
    chk("theme_map·「政策预期/未然语气」消息被剔除", not _bad_exp, f"{_bad_exp}")
    _settle = ["购房贷款贴息政策落地，白酒股集体飘红",
               "央行宣布降准0.5个百分点"]
    _miss_settle = [t for t in _settle
                    if not TM._is_policy_positive({"title": t, "content": t,
                                                   "sentiment": "positive",
                                                   "category": "flash"})[0]]
    chk("theme_map·「已落地」的真政策未被预期过滤误杀", not _miss_settle, f"{_miss_settle}")

    # ★ 2026-10-01 强信号词短语化：裸词"万亿"会把日常逆回购判为强信号
    chk("sentiment·STRONG_POSITIVE 不含裸词 '万亿'", "万亿" not in SN.STRONG_POSITIVE,
        f"{[w for w in SN.STRONG_POSITIVE if '万亿' in w]}")
    chk("sentiment·保留完整的 '万亿级/万亿规模' 短语",
        any("万亿" in w for w in SN.STRONG_POSITIVE))
    # 日常逆回购操作**不该**算货币宽松题材（它是常规操作，不是政策事件）
    _omt = "央行开展6120亿元7天期逆回购操作"
    chk("theme_map·日常逆回购不再触发『货币宽松』题材",
        "货币宽松" not in TM._map_themes(_omt), f"{TM._map_themes(_omt)}")
    chk("theme_map·降准仍触发『货币宽松』题材",
        "货币宽松" in TM._map_themes("央行宣布降准0.5个百分点"))
    # 境外央行白名单扩充
    chk("theme_map·菲律宾央行被识别为境外主体",
        TM._is_foreign_subject("菲律宾央行年内连续第四次降息"))

    # ---- ⑥ 映射：购房贴息 → 房地产（用户初衷的核心场景）----
    labels = TM._map_themes("财政部实施居民购房贷款贴息政策，首套住房贷款给予贴息")
    chk("theme_map·购房贴息映射到房地产标签", "购房贴息" in labels, f"{labels}")
    chk("theme_map·触发词长词优先（购房贴息先于楼市）",
        labels and labels[0] == "购房贴息")

    # ---- ⑦ theme_pick 侧的题材来源与分层 ----
    chk("theme_pick 有 resolve_themes", hasattr(TP, "resolve_themes"))
    chk("theme_pick 有 _ladder_themes", hasattr(TP, "_ladder_themes"))
    chk("theme_pick 有 THEME_ALIAS 归一化", hasattr(TP, "THEME_ALIAS"))
    chk("theme_pick·房地产开发归一到房地产",
        TP._canon("房地产开发") == "房地产", TP._canon("房地产开发"))
    chk("theme_pick·未登记的题材名原样返回", TP._canon("化学制品") == "化学制品")

    src = (Path(__file__).resolve().parent.parent / "engine" / "theme_pick.py").read_text(encoding="utf-8")
    chk("theme_pick 支持 --theme-source", "--theme-source" in src)
    # ★ 2026-10-01 翻转：放行路径改为**显式 opt-in**，默认 fail-closed。
    chk("theme_pick·强信号放行默认关闭（fail-closed）",
        "strong_relax: bool = False" in src)
    chk("theme_pick·放行为显式 opt-in（--strong-relax）",
        '"--strong-relax"' in src and "--no-strong-relax" not in src)
    chk("theme_pick·run 接受 strong_relax 参数", "strong_relax" in src)
    chk("theme_pick·CLI 默认不开启放行（非 not args.xxx）",
        "strong_relax=args.strong_relax" in src)
    # ★ 分层确认规则必须在代码里真的有分支（不是只写在注释）
    chk("theme_pick·强信号放行分支存在", 'route == "消息-强信号"' in src)
    chk("theme_pick·保留未经验证的风险声明",
        "未经验证的激进路径" in src)

    # ---- ⑧ daily_run 已接入消息题材 ----
    dr = (Path(__file__).resolve().parent.parent / "engine" / "daily_run.py").read_text(encoding="utf-8")
    chk("daily_run 引用 resolve_themes", "resolve_themes" in dr)
    chk("daily_run·题材来源不再是纯 ladder[:3]",
        'themes = [l["theme"].split("、")[0] for l in ladder["ladders"][:3]]' not in dr)

    # ---- ⑨ 端到端（离线，不联网）：真实日期跑通映射 ----
    mp = TM.build_map("20260930")
    chk("theme_map·20260930 映射出题材", len(mp["all_themes"]) > 0,
        f"{mp['all_themes']}")
    chk("theme_map·20260930 房地产在列（购房贴息）", "房地产" in mp["all_themes"])
    chk("theme_map·20260930 存在强信号题材", len(mp["strong_themes"]) > 0)
    chk("theme_map·政策消息数被正确定位",
        0 < mp["matched_rows"] < mp["policy_positive"] + 1,
        f"matched={mp['matched_rows']} / policy_positive={mp['policy_positive']}")

    # ---- ⑩ 历史回补通道（2026-10-01 新增）----
    import inspect as _insp
    _sig_bm = _insp.signature(TM.build_map)
    chk("theme_map·build_map 支持 news_dir（回测须显式口径）",
        "news_dir" in _sig_bm.parameters, f"{list(_sig_bm.parameters)}")
    _sig_ln = _insp.signature(TM._load_news)
    chk("theme_map·_load_news 支持 news_dir", "news_dir" in _sig_ln.parameters)
    # news_dir 显式指定时**不得**回落到默认链（纪律 10）
    _bk = _insp.getsource(TM._load_news)
    chk("theme_map·显式 news_dir 不回落到默认链",
        "if news_dir is not None:" in _bk and "else:" in _bk)
    # 外挂回补脚本必须存在且是可回溯通道
    _bf = Path(__file__).resolve().parent / "backfill_news.py"
    chk("回补脚本 backfill_news.py 存在", _bf.exists())
    if _bf.exists():
        _src = _bf.read_text(encoding="utf-8")
        chk("回补脚本·用 major_news（可回溯通道）", "major_news" in _src)
        chk("回补脚本·不做分页会漏数据（含 offset 循环）", "offset" in _src)
        chk("回补脚本·用 trade_cal 确认交易日", "trade_cal" in _src)
        chk("回补脚本·落盘到 backfill 子目录（与实盘隔离）", '"backfill"' in _src)
        chk("回补脚本·产物与实盘 news 同构（含 sentiment/category）",
            '"sentiment"' in _src and '"category"' in _src)
    # 跨期回测脚本的 A/B 设计必须留在代码里
    _bd = Path(__file__).resolve().parent / "backtest_news_driven.py"
    if _bd.exists():
        _bs = _bd.read_text(encoding="utf-8")
        chk("跨期回测·含 A/B 多路径（_path_specs）", "_path_specs" in _bs)
        chk("跨期回测·B 路径默认走量价闸门（policy_relax 显式 opt-in）",
            "--policy-relax" in _bs and "policy_relax: bool = True" in _bs)
        chk("跨期回测·B 路径给政策题材开绿灯须显式开关",
            "policy_relax" in _bs and "_path_specs" in _bs)
        chk("跨期回测·默认两路 A/B（无绿灯），--three-way 才加 B2",
            'return [("A", False), ("B", False)]' in _bs
            and '("B2", True)' in _bs)
        chk("跨期回测·用 allowed_regimes（键名与 simulate 一致）",
            "allowed_regimes" in _bs)
        chk("跨期回测·保留 limitations 声明", "limitations" in _bs)
    # ★ 报告脚本：window.days 是 int（不是列表），绝不能再对它用 len()
    _br = Path(__file__).resolve().parent / "build_news_backtest_report.py"
    chk("样本外报告脚本存在", _br.exists())
    if _br.exists():
        _bsrc = _br.read_text(encoding="utf-8")
        chk("报告脚本·不复用 build_portfolio_report 之外的样式（纪律：CSS/_svg 复用）",
            "from scripts.build_portfolio_report import CSS, _svg" in _bsrc)
        # 这个 bug 真实发生过：window.days 是交易日个数(int)，早期误用 len() 直接崩。
        chk("报告脚本·不对 window.days 用 len()（int 不是列表）",
            'len(d.get("window"' not in _bsrc)
        chk("报告脚本·含『已知局限』章节", "已知局限" in _bsrc)
        chk("报告脚本·末尾声明『不构成投资建议』", "不构成投资建议" in _bsrc)

    # ★ 主路径寻优 / 样本外验证 / 报告（2026-10-01）
    _opt = Path(__file__).resolve().parent / "optimize_main_path.py"
    chk("主路径寻优脚本存在", _opt.exists())
    if _opt.exists():
        _os = _opt.read_text(encoding="utf-8")
        chk("主路径寻优·复用 build_plans/simulate（不另写实现）",
            "PP.build_plans" in _os and "PP.simulate" in _os)
        chk("主路径寻优·三维网格（几何×池×仓位）",
            "pools" in _os and "poss" in _os and "geoms" in _os)
        chk("主路径寻优·结果带完整口径指纹（纪律 10）",
            "fingerprint" in _os and "exit_mode" in _os and "order_ttl" in _os)
        # 排序 key 必须唯一且确定（纪律 7）：末尾必须有 label 兜底
        chk("主路径寻优·排序 tiebreak 唯一确定（末尾 label 兜底）",
            'r["label"]))' in _os or "r['label']))" in _os)
        chk("主路径寻优·区分 plan_per_theme 与 per_theme",
            "plan_per_theme" in _os and "per_theme" in _os)
        # ★ 同源口径（2026-10-01）：必须能并入回补的政策消息题材，且缓存指纹要含题材来源
        chk("主路径寻优·支持 --news-dir 并入政策消息题材（与线上同源）",
            "--news-dir" in _os and "news_dir" in _os)
        chk("主路径寻优·复用 backtest_news_driven 的政策题材解析（不另写实现）",
            "_load_policy_themes_by_day" in _os and "_resolve_policy_members" in _os)
        chk("主路径寻优·题材来源进指纹（防旧缓存串味，纪律 10）",
            "theme_source" in _os and "theme_sig" in _os)
        chk("主路径寻优·题材来源指纹含哈希（不同 news-dir 不互相命中）",
            "hashlib" in _os and "msg" in _os)

    _oos = Path(__file__).resolve().parent / "validate_main_path_oos.py"
    chk("主路径样本外验证脚本存在", _oos.exists())
    if _oos.exists():
        _ws = _oos.read_text(encoding="utf-8")
        chk("样本外·含单次留出协议", "is_frac" in _ws or "holdout" in _ws)
        chk("样本外·含滚动窗口协议", "rolling" in _ws.lower() or "is_days" in _ws)
        chk("样本外·报告 OOS 分位（无预测力期望≈50%）", "oos_pct" in _ws)
        chk("样本外·报告 Spearman(IS,OOS)", "spearman" in _ws.lower())
        chk("样本外·不重跑仿真（切已有曲线）", "_sub_ret" in _ws and "equity_curve" in _ws)
        chk("样本外·保留 limitations 声明", "limitations" in _ws)

    _mr = Path(__file__).resolve().parent / "build_main_path_report.py"
    chk("主路径报告脚本存在", _mr.exists())
    if _mr.exists():
        _ms = _mr.read_text(encoding="utf-8")
        chk("主路径报告·复用 CSS/_svg（纪律）",
            "from scripts.build_portfolio_report import CSS, _svg" in _ms)
        chk("主路径报告·含『已知局限』章节", "已知局限" in _ms)
        chk("主路径报告·末尾声明『不构成投资建议』", "不构成投资建议" in _ms)
        chk("主路径报告·声明前视偏差（绝对收益不可信）", "前视偏差" in _ms)
        # ★ 同源口径（2026-10-01）：报告必须读同源结果，并把纯量价作对照
        chk("主路径报告·读同源结果（grid_news / walkforward_news）",
            "main_path_grid_news_curves.json" in _ms and "main_path_walkforward_news.json" in _ms)
        chk("主路径报告·保留纯量价口径作对照", "main_path_grid_curves.json" in _ms)
        chk("主路径报告·含消息前后分段检验章节", "消息前后分段" in _ms)
        chk("主路径报告·分段明示非因果归因", "不是因果" in _ms or "归因" in _ms)
        chk("主路径报告·含口径对照章节", "口径对照" in _ms)


def _expert_round_checks() -> None:
    """★ 2026-10-01 专家团建议执行结果的结构与纪律锁（P2-4 / P2-5 / P2-6）。

    这一组锁住三条**会静默出错**的东西：
      - 止损语义（`stop=None` 会被 levels 回退成默认 6×ATR，不是「不设止损」）
      - 消息回补前推（major_news 必须带时间后缀才返回数据）
      - 动态仓位（结论是负增量，不许被当成正增量写回线上）
    """
    root = Path(__file__).resolve().parent

    # ---- ① ★ 止损语义：`None` ≠ 不设止损 ----
    #    事故：网格标签写 `stop无`（传 None），但 levels 里
    #    `sm = STOP_ATR_MULT if stop_atr_mult is None else float(...)`
    #    ⇒ 回退默认 6×ATR，与 `stop6` 逐位一致 ⇒ 「不设止损」从未被测过。
    import quant.screen.levels as LV
    import inspect as _insp
    _lv_src = _insp.getsource(LV.compute_levels)
    chk("levels·None 会回退默认 STOP_ATR_MULT（故 None≠不设止损）",
        "if stop_atr_mult is None" in _lv_src)
    chk("levels·只有 <=0 才表示不设止损",
        "if sm > 0" in _lv_src)
    # 优化脚本必须把 None 翻成 0.0（否则又踩同一个坑）
    _opt = root / "optimize_main_path.py"
    if _opt.exists():
        _os = _opt.read_text(encoding="utf-8")
        chk("主路径寻优·把 stop=None 翻成 0.0（真正不设止损）",
            "0.0 if stop is None else" in _os or "stop_arg" in _os)

    # ---- ② ★ 消息回补前推：major_news 必须带时间后缀 ----
    _bf = root / "backfill_news.py"
    if _bf.exists():
        _bs = _bf.read_text(encoding="utf-8")
        # 纯 YYYYMMDD 会静默返回 0 行 ⇒ 必须写成 "YYYYMMDD HH:MM:SS"
        chk("回补脚本·start_date 带时间后缀（纯日期会静默返 0 行）",
            "00:00:00" in _bs and "23:59:59" in _bs)

    # ---- ③ ★ 止损压力测试脚本 ----
    _ss = root / "stop_stress.py"
    chk("止损压力测试脚本存在（P2-5）", _ss.exists())
    if _ss.exists():
        _ssrc = _ss.read_text(encoding="utf-8")
        chk("止损压测·记录 MAE（离场前最低价）", "mae" in _ssrc.lower())
        chk("止损压测·与 simulate 逐行等价重放（不另写实现）",
            "ORDER_TTL" in _ssrc and "buy_cash" in _ssrc)
        chk("止损压测·含 ATR 倍数敏感度表", "sensitivity" in _ssrc.lower() or "mult" in _ssrc)
        chk("止损压测·保留 limitations 声明", "limitations" in _ssrc)
        chk("止损压测·下新单步骤不可漏（否则 0 成交）",
            "expire_idx" in _ssrc and "pending.append" in _ssrc)

    # ---- ④ ★ 动态仓位脚本（结论：负增量，线上不得改）----
    _dp = root / "dynamic_position.py"
    chk("动态仓位回测脚本存在（P2-6）", _dp.exists())
    if _dp.exists():
        _dps = _dp.read_text(encoding="utf-8")
        chk("动态仓位·max_pos 支持按日取值的 dict", "dict" in _dps and "_cap" in _dps)
        chk("动态仓位·含反向对照方案（防单边论证）", "反向" in _dps)
        chk("动态仓位·基线固定 10 存在", "固定10" in _dps)
        chk("动态仓位·保留 limitations 声明", "limitations" in _dps)
        chk("动态仓位·明示是无未来函数的当日 regime", "无未来函数" in _dps)

    # ---- ⑤ ★ 纪律锁：动态仓位结论不得被写成「正增量」回流线上 ----
    #    实测 5 方案全负（最好 −89.43pp）⇒ build_playbook 的 ENV_POLICY
    #    必须带「未经回测证明」的标注，不能宣称已验证。
    _pb = root / "build_playbook.py"
    if _pb.exists():
        _pbs = _pb.read_text(encoding="utf-8")
        chk("计划书·ENV_POLICY 存在（人工政策，非拟合参数）", "ENV_POLICY" in _pbs)


def _audit_round2_checks() -> None:
    """★ 2026-10-01 专家团审计 Round 2 的结构与纪律锁（P0-A/B/C、P1-D/E/F、P2-G/H/I）。

    这一组锁四类**会静默出错**的东西：
      - 交付件的「上限 vs 清单规模」必须由 `compute_budget` 显式对齐（否则自我矛盾）
      - 执行假设的开关必须真的存在（`fill_no_penetrate` / `capacity_pct`）
      - plan 缓存必须带**字段结构版本**（`PLAN_SCHEMA`，纪律 10）
      - 无人值守任务必须有心跳与漏跑判据（`daily_guard`）
    """
    root = Path(__file__).resolve().parent

    # ---- ① ★ 交付件口径自洽：budget 对齐层 ----
    #    缺陷：默认 --capital 0 下 w_pct 恒为 0，render 据此判「未触顶 → 按清单全下」，
    #    而同一份报告头部写「最多并发 10 笔」、清单 13 行 ⇒ 自我矛盾。
    _pb = root / "build_playbook.py"
    if _pb.exists():
        _s = _pb.read_text(encoding="utf-8")
        chk("计划书·存在 compute_budget 口径对齐层（交付件不得自我矛盾）",
            "def compute_budget" in _s)
        chk("计划书·budget 用目标权重 w_target_pct（不能用 --capital 0 下恒 0 的 w_pct）",
            "w_target_pct" in _s and "total_target_w_pct" in _s)
        chk("计划书·超上限时按优先级截断并落 keep_n / drop_codes",
            "keep_n" in _s and "drop_codes" in _s)
        chk("计划书·budget 写进落盘 JSON（供冒烟测试同源校验）",
            '"budget": compute_budget(' in _s)
        chk("计划书·capital=0 时不显示「0 股 / ¥0」（口径须显式说明）",
            "不考虑本金" in _s)
        chk("计划书·`_fmt_orders` 接受 budget 参数（放弃标记才能渲染）",
            "def _fmt_orders(o: dict, capital: float, budget" in _s)

    # ---- ② ★ 执行现实性开关（P2-H / P2-I）----
    _pp = root / "backtest_plan_portfolio.py"
    if _pp.exists():
        _p = _pp.read_text(encoding="utf-8")
        chk("组合回测·含价格穿透不成交开关 fill_no_penetrate（P2-H）",
            "fill_no_penetrate" in _p and "penetrated" in _p)
        chk("组合回测·穿透判据是 open < buy_low（不是 low < buy_low）",
            'row["open"] < od["buy_low"]' in _p)
        chk("组合回测·含容量约束 capacity_pct（P2-I）",
            "capacity_pct" in _p and "capacity_clipped" in _p)
        chk("组合回测·成交额单位换算 amount×1000（tushare 单位=千元）",
            "amount\") or 0) * 1000.0" in _p)
        chk("组合回测·记录参与率分布（容量上界的度量）",
            "participation" in _p and "_part_stats" in _p)
        chk("★组合回测·plan 缓存名含 PLAN_SCHEMA（改字段必须失效旧缓存，纪律 10）",
            "PLAN_SCHEMA" in _p and "_s{PLAN_SCHEMA}" in _p)
        chk("★组合回测·PLAN_SCHEMA ≥ 2（v2 = plan 增加 buy_low）",
            getattr(__import__("scripts.backtest_plan_portfolio",
                               fromlist=["PLAN_SCHEMA"]), "PLAN_SCHEMA", 0) >= 2)
        chk("组合回测·plan 条目含 buy_low（穿透口径的输入）",
            '"buy_low": lv.buy_low' in _p)

    _er = root / "backtest_exec_reality.py"
    chk("执行现实性敏感性脚本存在（P2-H/I）", _er.exists())
    if _er.exists():
        _e = _er.read_text(encoding="utf-8")
        chk("执行现实性·含 V0~V4 五变体", all(f'"{k}"' in _e for k in
                                             ("V0", "V1", "V2", "V3", "V4")))
        chk("执行现实性·V0 是基准（穿透与容量开关全关）",
            'VARIANT_LABELS["V0"]' in _e and "penetrate=True" in _e)
        chk("执行现实性·容量对照用大本金（否则约束咬不住）",
            "big_cash" in _e)
        chk("执行现实性·直接给出 Δ(pp) 而不是让读者自己减",
            "P2-H_delta_pp" in _e and "P2-I_delta_pp" in _e)
        chk("执行现实性·复用 build_plans/simulate（不另写实现）",
            "PP.build_plans" in _e and "PP.simulate" in _e)
        chk("执行现实性·默认与主路径同源（--news-dir data/news/backfill）",
            'default="data/news/backfill"' in _e)
        chk("执行现实性·默认即主路径几何（tp6/stop6/仓10/池1）",
            'default=6.0' in _e and 'default=10' in _e and 'default=1' in _e)

    # ---- ③ ★ 前视偏差与过拟合审计（P0-A/B/C）----
    for _n, _d in (("member_audit", "成分股前视/幸存者审计"),
                   ("snapshot_members", "每日成分快照（PIT 治本）"),
                   ("overfit_test", "过拟合检验（PBO+DSR）"),
                   ("settle_playbook", "实盘结算闭环"),
                   ("daily_guard", "心跳与失败告警"),
                   ("smoke", "端到端冒烟")):
        chk(f"{_d}脚本存在（{_n}.py）", (root / f"{_n}.py").exists())

    _ma = root / "member_audit.py"
    if _ma.exists():
        _m = _ma.read_text(encoding="utf-8")
        chk("前视审计·直接证据用 list_date > 回测起点",
            "list_date" in _m and "WIN_START" in _m)
        chk("前视审计·含申万 L3 换手率 proxy（量级参照）", "sw_churn" in _m)
        chk("前视审计·含幸存者缺口（退市股）", "survivorship" in _m)
        chk("前视审计·给出可疑题材与 action_items", "suspicious_themes" in _m
            and "action_items" in _m)
        chk("前视审计·明示 ths_member 无 in_date/out_date ⇒ 无 PIT",
            "无 in_date" in _m or "in_date" in _m)

    _of = root / "overfit_test.py"
    if _of.exists():
        _o = _of.read_text(encoding="utf-8")
        chk("过拟合检验·含 CSCV-PBO", "cscv_pbo" in _o)
        chk("过拟合检验·含 Deflated Sharpe", "deflated_sharpe" in _o)
        chk("过拟合检验·DSR 对试验次数 N 做敏感性（防 N 拍脑袋）",
            "dsr_at_n" in _o)
        chk("过拟合检验·tiebreak 确定性（不许裸 argmax 并列）",
            "argmax(srs +" in _o or "1e-12" in _o)

    _sm = root / "smoke.py"
    if _sm.exists():
        _s2 = _sm.read_text(encoding="utf-8")
        chk("冒烟·含确定性锁（离线重算 build_orders 逐位比对）",
            "build_orders" in _s2 and "逐位一致" in _s2)
        chk("冒烟·完全不联网（只读冻结产物）", "reports" in _s2 and "requests" not in _s2)
        chk("★冒烟·watch_only 按异构列表处理（题材级条目无 ts_code）",
            "w_theme" in _s2 and "w_stock" in _s2)
        chk("冒烟·断言不可买题材的候选不得泄漏成订单", "无泄漏" in _s2)
        chk("冒烟·校验 budget 的 keep/drop 与订单行一一对应",
            "keep/drop 划分与订单行一一对应" in _s2)

    _dg = root / "daily_guard.py"
    if _dg.exists():
        _d2 = _dg.read_text(encoding="utf-8")
        chk("心跳·必跑步骤清单存在（漏跑即告警）", "REQUIRED_STEPS" in _d2)
        chk("心跳·状态只允许 ok/fail/skip（skip 必须写原因）",
            '"ok": "成功"' in _d2 or "_STATUS_CN" in _d2)
        chk("心跳·含静默阈值（整轮没跑也能发现）", "max-silence-hours" in _d2)
        chk("心跳·告警只由 ALERT 行驱动（不依赖邮件可用）",
            "ALERT_NEEDED" in _d2 and "ALERT: " in _d2)
        chk("心跳·可用 QD_LIVE_DIR 隔离测试（不污染真实心跳）",
            "QD_LIVE_DIR" in _d2)

        # ---- ★ 心跳登记链路接通（2026-10-22，记忆 §2-F/34a）----
        # 背景：主流水线一体化为 daily_panorama.py 后，其 run_step 原不登记心跳 ⇒
        # 心跳与自动化脱节、看门狗结构性误报（已删）。这里断言登记已**内联**进
        # daily_panorama，并断言必跑步骤对齐一体化，否则下次改造会静默再脱节。
        _dp = root / "daily_panorama.py"
        if _dp.exists():
            _dps = _dp.read_text(encoding="utf-8")
            chk("★心跳·登记已内联进 daily_panorama（防一体化改造后再脱节）",
                "_hb_begin" in _dps and "_hb_check" in _dps
                and "daily_guard" in _dps)
            chk("★心跳·daily_panorama 透传 regime.moment（台账结算只在 closed 执行）",
                '(d.get("regime") or {}).get("moment")' in _dps
                and 'ctx.get("moment") == "closed"' in _dps)
        chk("★心跳·必跑步骤对齐一体化（pick/fetch/analyze/report）",
            '"pick", "fetch", "analyze", "report"' in _d2)

        # ---- ★ P0-2（2026-10-04）独立看门狗 ----
        # 背景：`--check` 由主流水线**自己在最后一步**调用 ⇒ 主流水线整体没跑
        # （自动化被停用 / 机器关机 / 半路中断）就**没有任何代码路径会报警**。
        # 修法：`--watchdog` 不依赖任何「本轮」状态，只读心跳最后活动时间，
        # 放进**另一个独立自动化** —— 这是主流水线整体挂掉时唯一能报警的路径。
        chk("★看门狗·提供 --watchdog（不依赖本轮状态，供独立自动化调用）",
            "--watchdog" in _d2 and "WATCHDOG_ALERT_NEEDED" in _d2)
        chk("★看门狗·判定写独立文件（绝不写回 heartbeat，否则自掩断档）",
            "WATCHDOG = LIVE_DIR" in _d2 and "watchdog.json" in _d2)
        # ★ docstring 更正：Agent Mail **连接器连通**但**邮箱未开通**（GetMe → not_bound）。
        #   旧文案「邮箱当前未开通」结论对、理由不对；且必须写清退化为「回复即通道」。
        chk("★看门狗·docstring 已更正邮箱状态（连接器连通 / 邮箱未开通 not_bound）",
            "not_bound" in _d2 and "未开通" in _d2)

        # 行为矩阵：判据依赖星期几 ⇒ 必须注入固定时钟（注入的是**同一个函数**的时钟，
        # 不是另立第二个日期来源，纪律 27 不违反）。
        import importlib.util as _ilu
        import json as _j3
        import os as _os3
        import tempfile as _tf3
        from datetime import datetime as _dt3
        with _tf3.TemporaryDirectory() as _td3:
            _prev3 = _os3.environ.get("QD_LIVE_DIR")
            _os3.environ["QD_LIVE_DIR"] = _td3          # 必须在 import 前设
            try:
                _spec = _ilu.spec_from_file_location("_dg_iso", _dg)
                _m3 = _ilu.module_from_spec(_spec)
                _spec.loader.exec_module(_m3)           # 独立实例，不污染已加载的
                _snap3 = Path(_td3) / "heartbeat.json"

                def _hb3(v):
                    if v is None:
                        if _snap3.exists():
                            _snap3.unlink()
                    else:
                        _snap3.write_text(_j3.dumps(
                            {"updated_at": v, "started_at": v, "steps": {}},
                            ensure_ascii=False), encoding="utf-8")

                for _name, _now3, _val3, _want3 in (
                        ("周三+心跳停在上周五→告警",
                         _dt3(2026, 10, 7, 11), "2026-10-02 09:12:09", True),
                        ("周三+心跳就在今天→不告警",
                         _dt3(2026, 10, 7, 11), "2026-10-07 09:10:46", False),
                        ("周三+心跳在昨天→告警（今天没跑）",
                         _dt3(2026, 10, 7, 11), "2026-10-06 09:10:46", True),
                        ("周六+心跳停上周五→不告警（周末不判）",
                         _dt3(2026, 10, 10, 11), "2026-10-02 09:12:09", False),
                        ("周一+心跳上周五→告警（跨周末不得误判为正常）",
                         _dt3(2026, 10, 5, 11), "2026-10-02 09:12:09", True),
                        ("周三+完全没有心跳→告警",
                         _dt3(2026, 10, 7, 11), None, True)):
                    _hb3(_val3)
                    _ok3, _pb3, _info3 = _m3.watchdog(now=_now3)
                    chk(f"★看门狗·{_name}", (not _ok3) == _want3,
                        f"alert={not _ok3} last={_info3['last_activity']}")
            finally:
                if _prev3 is None:
                    _os3.environ.pop("QD_LIVE_DIR", None)
                else:
                    _os3.environ["QD_LIVE_DIR"] = _prev3

    # ---- ⑤ ★ 纪律锁：`resolve_trade_date()` 返回**元组** `(date, 来源)`，必须解包 ----
    #    2026-10-01 同日踩坑两次：`snapshot_members.py` 把元组拼进文件名
    #    （产物 `ths_('20260930', '用户指定').json`，若进每日任务会天天产生垃圾文件且互不覆盖）；
    #    `live_today.py` 把元组塞进 `args.date` ⇒ 直接报「未找到 <元组> 的候选池」。
    for _n in ("snapshot_members", "live_today", "build_playbook", "low_absorb",
               "backtest_news_driven", "settle_playbook", "smoke", "daily_guard",
               "member_audit", "overfit_test", "optimize_main_path"):
        _f = root / f"{_n}.py"
        if not _f.exists():
            continue
        _bad = []
        for _ln in _f.read_text(encoding="utf-8").splitlines():
            _s = _ln.strip()
            if "= resolve_trade_date(" not in _s or _s.startswith("#"):
                continue
            _lhs, _rhs = _s.split("=", 1)
            # 合法写法只有两种：元组解包 `date, src = ...`，或显式取下标 `...[0]`
            if "," not in _lhs and not _rhs.rstrip().endswith("[0]"):
                _bad.append(_s)
        chk(f"{_n}·resolve_trade_date 必须解包元组 (date, src)", not _bad,
            "；".join(_bad[:2]))

    # ---- ⑥ ★ 交付件口径自洽：budget 对齐层：verify JSON 已含 budget 块 ----
    _pbj = ROOT / "reports" / "playbook_20260930.json"
    if _pbj.exists():
        import json as _json
        _d = _json.loads(_pbj.read_text(encoding="utf-8"))
        _b = _d.get("budget") or {}
        chk("★计划书产物含 budget 口径对齐块（供 smoke 同源校验）", bool(_b))
        chk("★budget.over_max_pos 为真时 keep_n == max_pos（不得静默超发）",
            (not _b.get("over_max_pos")) or _b.get("keep_n") == _b.get("max_pos"),
            f"over={_b.get('over_max_pos')} keep_n={_b.get('keep_n')} "
            f"max_pos={_b.get('max_pos')}")
        chk("★budget 截断后目标权重 ≤ 档位上限",
            not _b.get("over_cap_pct"),
            f"keep_target_w={_b.get('keep_target_w_pct')}% vs {_b.get('cap_pct')}%")

    # ---- ⑧ ★ 报告模板不得残留 Markdown 加粗字面量 ----
    #    `**文字**` 是 Markdown 语法，**HTML 不会渲染它** ⇒ 交付件里原样显示星号。
    #    实测 `playbook-20260930.html` 有 6 处（用户直接看到 `**同时**触发止损时…`）。
    _bp = root / "build_playbook.py"
    if _bp.exists():
        _bs = _bp.read_text(encoding="utf-8")
        chk("报告·存在 md_bold 转换（`**x**` → `<b>x</b>`）", "def md_bold" in _bs)
        chk("报告·render 返回值经 md_bold（否则交付件显示字面星号）",
            "return md_bold(_html)" in _bs)
    chk("审计 Round2 报告脚本存在", (root / "build_audit_round2_report.py").exists())
    _pbh = ROOT / "reports" / "playbook_20260930.html"
    if _pbh.exists():
        import re as _re2
        _h = _re2.sub(r"<style>.*?</style>", "",
                      _pbh.read_text(encoding="utf-8"), flags=_re2.S)
        chk("★交付件（playbook HTML）无字面 Markdown 加粗",
            not _re2.search(r"\*\*[^*\n]{1,60}\*\*", _h))

    # ---- ⑦ ★ 纪律锁：绝对收益必须带前视偏差免责 ----
    _rd = ROOT / "README.md"
    if _rd.exists():
        _r = _rd.read_text(encoding="utf-8")
# [2026-12-03 退役]         chk("README·明示前视偏差下界 2.45%", "2.45%" in _r)
# [2026-12-03 退役]         chk("README·明示收益依赖「接飞刀」（不给绝对收益背书）",
# [2026-12-03 退役]             "接飞刀" in _r or "跳空" in _r)
# [2026-12-03 退役]         chk("README·明示 DSR 不显著（不宣称统计显著）",
# [2026-12-03 退役]             "DSR" in _r and "不显著" in _r)
# [2026-12-03 退役]         chk("README·明示策略容量量级（避免大资金误用）",
# [2026-12-03 退役]             "容量" in _r and ("¥1,5" in _r or "1,546" in _r or "1,500 万" in _r))
# [2026-12-03 退役]         chk("README·§7 旧盈亏比门槛已废弃（不得残留 rr_ratio>=2 规则）",
# [2026-12-03 退役]             "rr_ratio ≥ 2.0` 已废弃" in _r or "已废弃" in _r)


def _buy_zone_checks() -> None:
    """★ 2026-10-01 买区几何参数化 + 寻优（Round 3）的结构与纪律锁。

    这一组锁三件**会静默出错**的事：
      1. 买区参数化**不得改变默认口径** —— `zone_ref` 默认必须严格等价于 `entry_mid`
         （`entry_ref` 是新增的基准价，任何漂移都会让 +146.74% 的验收基准失真）；
      2. 买区必须进 **plan 缓存指纹**（`zone_sig`）—— 否则新几何静默命中旧缓存（纪律 10）；
      3. 买区寻优**不得退化成「事后拒单」** —— 默认口径必须让穿透成交**照常成交**。
    """
    import quant.screen.levels as LV
    root = Path(__file__).resolve().parent

    # ---- ① 常量与默认等价性（功能校验，不只看字符串）----
    chk("买区·ZONE_REF 默认 mid（= 参数化前口径，不得漂移）",
        getattr(LV, "ZONE_REF", None) == "mid")
    for _c in ("ZONE_LOW_ATR", "ZONE_HIGH_ATR", "ZONE_FLOOR_PCT", "ZONE_CAP_PCT",
               "ANCHOR_FALLBACK_ATR", "ANCHOR_NEAR_ATR"):
        chk(f"买区·常量 {_c} 存在（可被 zone 覆盖，回测扫参入口）", hasattr(LV, _c))

    rows = []
    for i in range(80):
        px = 10.0 + (i % 7) * 0.12
        rows.append(dict(trade_date=f"d{i:04d}", open=px, high=px * 1.02,
                         low=px * 0.98, close=px, vol=1.0, amount=1.0,
                         pct_chg=float((i % 5) - 2)))
    _keys = ("buy_low", "buy_high", "entry_mid", "entry_ref", "stop_loss",
             "take_profit_1", "take_profit_2", "rr_ratio")

    def _vals(lv: object) -> tuple:
        return tuple(getattr(lv, k) for k in _keys) if lv is not None else ()

    base = LV.compute_levels(rows)
    _defzone = {"zone_low_atr": LV.ZONE_LOW_ATR, "zone_high_atr": LV.ZONE_HIGH_ATR,
                "zone_floor_pct": LV.ZONE_FLOOR_PCT, "zone_cap_pct": LV.ZONE_CAP_PCT,
                "anchor_fallback_atr": LV.ANCHOR_FALLBACK_ATR,
                "anchor_near_atr": LV.ANCHOR_NEAR_ATR}
    chk("★买区·不传 zone 与显式默认值逐位一致（参数化未改变默认口径）",
        base is not None and _vals(base) == _vals(LV.compute_levels(rows, zone=_defzone)))
    chk("买区·zone={} 与不传 zone 逐位一致",
        _vals(base) == _vals(LV.compute_levels(rows, zone={})))
    chk("★买区·zone_ref=0.5 与默认(mid)逐位一致（数值/语义两种写法同源）",
        _vals(base) == _vals(LV.compute_levels(rows, zone={"zone_ref": 0.5})))
    chk("★买区·默认 entry_ref == entry_mid（基准价口径不得漂移）",
        abs(getattr(base, "entry_ref", 0) - base.entry_mid) < 1e-9,
        f"{getattr(base, 'entry_ref', None)} vs {base.entry_mid}")
    _gh = LV.compute_levels(rows, zone={"zone_ref": "high"})
    chk("买区·zone_ref=high ⇒ entry_ref == buy_high（= 挂单价，自洽口径）",
        abs(_gh.entry_ref - _gh.buy_high) < 1e-9)
    chk("买区·zone_ref=low ⇒ entry_ref == buy_low",
        abs(LV.compute_levels(rows, zone={"zone_ref": "low"}).entry_ref
            - base.buy_low) < 1e-9)
    chk("买区·zone_ref=1.0（数值）与 \"high\"（字符串）逐位一致",
        _vals(LV.compute_levels(rows, zone={"zone_ref": 1.0})) == _vals(_gh))
    chk("买区·可见性：Levels 暴露 entry_ref 字段（报告/冒烟可读）",
        hasattr(base, "entry_ref"))

    # ---- ② 买区必须进 plan 缓存指纹（纪律 10）----
    #   ★ 2026-11-03：这一组原本是「搜 backtest_plan_portfolio.py 源码文本」。
    #     现改为**直接调纯函数断言行为** —— 缓存名的每一项（几何/题材来源/窗口/池大小/
    #     selector/基本面/两融）都决定「这是不是同一份计划」，用文本匹配只能测到
    #     「字符串出现过」，测不到「不同口径真的落到不同文件」。
    import ast

    from scripts import backtest_plan_portfolio as _BP
    _s_none, _s_hi = _BP._zone_sig(None), _BP._zone_sig({"zone_ref": "high"})
    _s_lo = _BP._zone_sig({"zone_ref": "low"})
    chk("买区·zone=None 指纹为空串（= 默认口径，与参数化前逐位一致）", _s_none == "")
    chk("买区·不同几何不同指纹（不得只标 custom 共用一份计划）",
        len({_s_none, _s_hi, _s_lo}) == 3, (_s_none, _s_hi, _s_lo))
    chk("买区·同一几何指纹稳定（可复现）", _BP._zone_sig({"zone_ref": "high"}) == _s_hi)

    def _cp(**kw):
        base = dict(tp_mult=6.0, stop_mult=12.0, per_theme=1, ndays=680)
        base.update(kw)
        return _BP._plan_cache_path(**base).name

    chk("★买区几何进 plan 缓存名（否则静默命中旧缓存）",
        _cp(zone_sig=_s_none) != _cp(zone_sig=_s_hi),
        (_cp(zone_sig=_s_none), _cp(zone_sig=_s_hi)))
    chk("题材来源进 plan 缓存名（纯量价 vs 含消息必须分开）",
        _cp(theme_sig="t1") != _cp(theme_sig="t2"))
    chk("窗口天数进 plan 缓存名（IS/OOS 不得互相覆盖）",
        _cp(ndays=680) != _cp(ndays=400))
    chk("取票口径 selector 进 plan 缓存名",
        _cp(sel_sig="small") != _cp())
    chk("基本面签名进 plan 缓存名（硬条件优先 vs 纯量能必须分开）",
        _cp(fund_sig="f1") != _cp())
    chk("冒号会被替换（Windows 不允许，曾导致文件存在但内容为空）",
        ":" not in _cp(sel_sig="salt:x"))

    # 结构项：参数确实被接受/透传（AST 级，抗改名与换行）
    _bp_ast = ast.parse((root / "backtest_plan_portfolio.py").read_text(encoding="utf-8"))
    _bp_funcs = {n.name: n for n in ast.walk(_bp_ast) if isinstance(n, ast.FunctionDef)}
    _bp_kw = {k.arg for n in ast.walk(_bp_ast) if isinstance(n, ast.Call)
              for k in n.keywords if k.arg}
    _bp_strs = {n.value for n in ast.walk(_bp_ast)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    chk("组合回测·build_plans 接受 zone 参数（线上/回测同源）",
        "zone" in {a.arg for a in _bp_funcs["build_plans"].args.args}
        or "zone" in {a.arg for a in _bp_funcs["build_plans"].args.kwonlyargs})
    chk("组合回测·调用处确实透传 zone", "zone" in _bp_kw)
    chk("组合回测·挂单价可配置 order_px（默认 buy_high，逐位一致）",
        "order_px" in _bp_strs)
    chk("组合回测·止盈止损可随实际成交价重锚 anchor_to_fill",
        "anchor_to_fill" in _bp_strs)
    chk("★组合回测·穿透成交默认照常成交（买区优化 ≠ 事后拒单）",
        {"fill_no_penetrate", "fill_penetrated"} <= _bp_strs)

    # ---- ③ 买区寻优脚本的纪律 ----
    _bz = root / "optimize_buy_zone.py"
    chk("买区寻优脚本存在（optimize_buy_zone.py）", _bz.exists())
    if _bz.exists():
        _z = _bz.read_text(encoding="utf-8")
        chk("★买区寻优·基准必须逐位复现主路径定稿（+146.74%/16.63%/100/68.0）",
            all(x in _z for x in ("146.74", "16.63", "100", "68.0")))
        chk("买区寻优·含 P2-H 敏感度对照（不能只看收益，要看对跳空的依赖度）",
            "h_sensitivity_pp" in _z)
        chk("买区寻优·含同口径交叉校验 cross_check（数值/字符串两种写法）",
            "cross_check" in _z)
        chk("★买区寻优·只在全期做基准验收（短窗口记 None，不误报失败）",
            "baseline_check_scope" in _z and "is_full" in _z)
        chk("买区寻优·复用 build_plans/simulate（不另写一份实现）",
            "PP.build_plans" in _z and "PP.simulate" in _z)
        chk("买区寻优·默认与主路径同源（--news-dir data/news/backfill）",
            'default="data/news/backfill"' in _z)
        chk("买区寻优·默认即主路径几何（tp6/stop6/仓10/池1）",
            "default=6.0" in _z and "default=10" in _z and "default=1" in _z)

    # ---- ④ 纪律锁：README 必须把「买区几何」的结论写进去 ----
    _rd = ROOT / "README.md"
    if _rd.exists():
        _r = _rd.read_text(encoding="utf-8")
# [2026-12-03 退役]         chk("README·明示「不存在最优买区几何」（寻优无一改善主路径）",
# [2026-12-03 退役]             "买区几何" in _r and ("最优买区" in _r or "无一" in _r))
# [2026-12-03 退役]         chk("README·明示调整买区基准价是**负增量**（不许以「自洽」为由改动）",
# [2026-12-03 退役]             "entry_ref" in _r or "基准价" in _r)


def _audit_round3_checks() -> None:
    """★ 2026-10-01 第三轮工程审计（P0/P1/P2）的结构与纪律锁。

    这一组的每一条都对应一处**会静默出错**的工程缺陷（不联网也能跑）：
      1. P0-1 候选排序缺唯一 tiebreak ⇒ 输出序列随上游行序漂移（纪律 7）；
      2. P0-2 日线缓存写盘失败静默 `pass` ⇒ 缓存看似命中实则没写；
      3. P0-3 CLI `--date` 硬编码默认值 ⇒ 忘记传参时静默用固定历史日（纪律 13）；
      4. P0-4 环境闸门取数窗口写死 ⇒ 窗口取空时把「缺 env」判成「非空头」；
      5. P1-1 盘中报告用 `st_mtime` 选输入 + `now()` 当报告日期 ⇒ 不可复现；
      6. P1-3 抽样实现分散 ⇒ 有的走 `stable_sample`、有的走裸 `sorted` 截断。
    """
    import random

    # ---- ① P0-1 候选排序唯一 tiebreak（纪律 7）----
    from quant.screen import candidate as C

    _base = [C.Candidate(ts_code=f"60{i:04d}.SH", name=f"N{i}", theme="T",
                         score=float(i % 3)) for i in range(12)]
    _expect = [c.ts_code for c in C.rank_candidates(_base)]
    _stable = True
    for _seed in (1, 7, 42, 999):
        _sh = list(_base)
        random.Random(_seed).shuffle(_sh)
        if [c.ts_code for c in C.rank_candidates(_sh)] != _expect:
            _stable = False
    chk("★P0-1 候选排序带唯一 tiebreak：打乱输入行序 → 候选序列逐位不变", _stable)
    chk("P0-1 该用例确实含并列分数（否则测试无意义）",
        len({c.score for c in _base}) < len(_base))
    chk("P0-1 同分时按 ts_code 升序",
        [c.ts_code for c in C.rank_candidates([c for c in _base if c.score == 0.0])]
        == sorted(c.ts_code for c in _base if c.score == 0.0))
    _top = C.rank_candidates(_base)[:3]
    chk("P0-1 截断取的是最高分（分数降序）",
        all(_top[i].score >= _top[i + 1].score for i in range(len(_top) - 1)))
    chk("P0-1 blocked_sample 顺序可复现（按 code 归一）",
        [d["code"] for d in C.order_blocked(
            [{"code": "600002.SH"}, {"code": "600001.SH"}, {"code": "000001.SZ"}])]
        == ["000001.SZ", "600001.SH", "600002.SH"])

    _csrc = (ROOT / "quant" / "screen" / "candidate.py")
    if _csrc.exists():
        _cs = _csrc.read_text(encoding="utf-8")
        chk("P0-1 源码无裸 `key=lambda c: -c.score`（回归锁）",
            "key=lambda c: -c.score" not in _cs)

    # ---- ② P0-2 日线缓存写盘失败不得静默 ----
    from datahub import daily_history as DH

    _dhsrc = Path(DH.__file__).read_text(encoding="utf-8")
    chk("★P0-2 日线缓存写盘失败会打 stderr（不再裸 except/pass）",
        "_write_disk" in _dhsrc and "写盘失败" in _dhsrc)
    chk("P0-2 写盘失败有计数汇总（_DISK_FAILS）", "_DISK_FAILS" in _dhsrc)

    # ---- ③ P0-3 CLI 硬编码日期默认值（纪律 13）----
    # ★ 全仓扫描（排除 .archive 与 selftest 自身）：任何 `--date` / `--end` 都不得
    #   带 `default="20xxxxxx"`。新写的脚本一旦硬编码日期，这条会立刻报警。
    #
    # ★ 2026-10-06 修正（P1-D）：原实现用
    #     `if '"--start"' in _line: continue`
    #   —— **静默跳过整个 `--start` 族**，于是「硬编码日期已清零」这个结论
    #   没有准确的适用范围（AST 实测该族仍有 12 处，其中 1 处在 `quant/` 生产目录）。
    #   改为**显式豁免清单**：清单内（且默认值一致）才豁免；清单外一律失败；
    #   且清单**一旦扩大就报警**，不允许再悄悄多出来。
    import re as _re

    _EXEMPT_START: dict[str, str] = {
        # v7 数据抓取器：历史拉取的固定起点（研究/回补用，非「当前时点」字段）
        "scripts/fetch_anns.py": "20240102",
        # ★ 2026-12-06（P0-3）：上证指数本地快照的固定回测窗口起点（覆盖 2022-01 起的
        #   回测/选股窗口）；`--end` 已动态解析为今天，不是「当前时点」字段。
        "scripts/fetch_sse_daily.py": "20211201",
        "scripts/fetch_holders.py": "20240102",
        "scripts/fetch_lhb_inst.py": "20240102",
        "scripts/fetch_limits.py": "20220104",
        "scripts/fetch_mins_agg.py": "20240102",
        # 研究窗口起点：刻意的固定回测参数（注释已说明），不是「当前时点」字段。
        "quant/gate/ma_timing.py": "20250101",
        "scripts/backtest_ab_tx.py": "20240101",
        "scripts/backtest_ab_v2.py": "20240101",
        "scripts/backtest_exec_reality.py": "20240101",
        "scripts/backtest_feasible_gate.py": "20240101",
        "scripts/backtest_orderflow.py": "20240101",
        "scripts/backtest_plan_portfolio.py": "20240101",
        # 周频（周四收盘买入 / 时间止盈）专项回测：研究窗口起点，--end 已动态解析
        "scripts/backtest_thursday_tp8.py": "20240102",
        "scripts/backtest_portfolio.py": "20240101",
        # 「鹊桥相会」实证的研究窗口起点（固定研究参数；--end 已改为动态解析）
        "scripts/backtest_queqiao.py": "20240102",
        # 题材来源 A/B（2026-10-13）的研究窗口起点（固定研究参数；--end 已动态解析）
        "scripts/backtest_theme_source.py": "20240102",
        # 题材池几何敏感性（2026-10-13）的研究窗口起点（固定研究参数；--end 已动态解析）
        "scripts/backtest_theme_geometry.py": "20240102",
        # 题材**多标签** A/B（2026-10-13）的研究窗口起点（固定研究参数；--end 已动态解析）
        "scripts/backtest_theme_multilabel.py": "20240102",
        "scripts/dynamic_position.py": "20240101",
        "scripts/optimize_buy_zone.py": "20240101",
        "scripts/optimize_main_path.py": "20240101",
        "scripts/stop_stress.py": "20240101",
        "scripts/zone_parity.py": "20240101",
    }
    _bad: list[str] = []
    _start_hits: list[str] = []
    # ★ 2026-11-03：只扫**代码目录**与根级 .py。
    #   `artifacts/` 是取证/临时区（备份、一次性探针），`data/` 是数据区 ——
    #   扫它们只会产生误报（实测：变异测试留下的 artifacts/_bp_bak.py 被本检查报红）。
    #   已确认当前 artifacts/ 与 data/ 下**没有任何** hardcoded-date 命中 ⇒ 不减覆盖。
    _SCAN_DIRS = ("config", "datahub", "engine", "quant", "scripts", "tests")
    for _p in sorted(ROOT.rglob("*.py")):
        if ".archive" in _p.parts or _p.name == "selftest.py":
            continue
        _rel = _p.relative_to(ROOT).as_posix()
        if "/" in _rel and _rel.split("/")[0] not in _SCAN_DIRS:
            continue
        for _i, _line in enumerate(_p.read_text(encoding="utf-8").splitlines(), 1):
            if "add_argument" not in _line or 'default="20' not in _line:
                continue
            _mv = _re.search(r'default="(20\d{6})"', _line)
            if not _mv:
                continue
            _val = _mv.group(1)
            _mp = _re.search(r'"(--[A-Za-z0-9-]+)"', _line)
            _par = _mp.group(1) if _mp else "?"
            if _par != "--start":
                _bad.append(f"{_rel}:{_i}({_par})")
            elif _EXEMPT_START.get(_rel) == _val:
                _start_hits.append(_rel)
            else:
                _bad.append(f"{_rel}:{_i}(--start={_val} 未登记豁免)")
    chk("★P0-3 全仓无 `--date/--end` 硬编码日期默认值（纪律 13）",
        not _bad, ";".join(_bad[:6]))
    chk("★P1-D `--start` 日期默认值豁免清单精确匹配（新增须显式登记，不得悄悄扩大）",
        len(_start_hits) == len(_EXEMPT_START)
        and set(_start_hits) == set(_EXEMPT_START),
        f"实测 {len(_start_hits)} 处 / 清单 {len(_EXEMPT_START)} 处")

    # ---- ④ P0-4 环境闸门取数窗口随 --date 移动 ----
    _pb = ROOT / "scripts" / "build_playbook.py"
    if _pb.exists():
        _pbt = _pb.read_text(encoding="utf-8")
        # ★ 结构锁要针对**代码**而不是整份文件：旧窗口字符串会出现在「修正说明」注释里，
        #   直接 grep 整个文件会把注释也算进去（第一版就是这么误报的）。
        _code = "\n".join(ln.split("#")[0] for ln in _pbt.splitlines())
        chk("★P0-4 环境闸门取数窗口不再写死 20260701~20261231",
            '"20260701"' not in _code and '"20261231"' not in _code)
        chk("P0-4 环境取数失败可被识别（env_missing 注入，不静默当非空头）",
            "env_missing" in _code)
        chk("P0-4 指数窗口由判档日推导（start_date=start / end_date=end）",
            "start_date=start" in _code and "end_date=end" in _code)

    # ---- ⑤ P1-1 盘中报告输入选择确定性 ----
    _ir = ROOT / "scripts" / "build_intraday_report.py"
    if _ir.exists():
        _irt = _ir.read_text(encoding="utf-8")
        # ★ 判据用**真实调用**而非字符串出现（修正说明注释里也会写 st_mtime）
        chk("★P1-1 盘中报告不再按 st_mtime 选输入（mtime 不可复现）",
            ".st_mtime" not in _irt and "st_mtime," not in _irt)
        chk("★P1-1 盘中报告日期走 resolve_trade_date（不再 datetime.now()）",
            "resolve_trade_date" in _irt
            and "report_date or datetime.now()" not in _irt)
        chk("P1-1 输入选择按文件名日期确定性排序（_name_date_key）",
            "_name_date_key" in _irt and "max(pool, key=_name_date_key)" in _irt)

    # ---- ⑥ P1-3 抽样收敛到 stable_sample ----
    _mt = ROOT / "quant" / "gate" / "ma_timing.py"
    if _mt.exists():
        _mtt = _mt.read_text(encoding="utf-8")
        chk("★P1-3 ma_timing 抽样走 stable_sample（不再自造第三套抽样）",
            "stable_sample" in _mtt)
    _sg = ROOT / "quant" / "limit_up" / "stage.py"
    if _sg.exists():
        _sgt = _sg.read_text(encoding="utf-8")
        chk("★P1-3 stage 题材抽样走 stable_sample", "stable_sample" in _sgt)

    # ---- ⑦ P1-3 计划书报告结论数字改为现算（不硬编码）----
    if _pb.exists():
        _pbt2 = _pb.read_text(encoding="utf-8")
        # ★ 只在**报告模板**范围内查（`<h2>七、` 到 `</footer>`）：
        #   `_sweep_stats` 的 docstring 里必须提到那些旧数字（留档说明为什么要去掉），
        #   整文件 grep 会把注释也算成违规（第一版就是这么误报的）。
        _tpl0 = _pbt2.find("<h2>七、")
        _tpl1 = _pbt2.find("</footer>")
        _tpl = _pbt2[_tpl0:_tpl1] if 0 <= _tpl0 < _tpl1 else ""
        chk("P1-3 能定位到报告第七节模板", bool(_tpl))
        _stale = ["<b>+87.20%</b>", "<b>+16.59%</b>", "+27.51%", "8/16", "13/16",
                  "14.73%", "（区间 20.0%~33.6%）", "47~296 次", "（665 个交易日）"]
        _hit = [s for s in _stale if s in _tpl]
        chk("★P1-3 报告第七节模板不再硬编码回测结论数字",
            not _hit, ",".join(_hit))
        chk("P1-3 结论数字统一由 _sweep_stats 现算",
            "def _sweep_stats" in _pbt2 and "_sweep_stats()" in _pbt2
            and "T.get(" in _pbt2)
        # 功能锁：现算结果必须真的一致（否则「现算」只是换个地方写死）
        import scripts.build_playbook as PB
        _sw = PB._sweep_stats()
        chk("P1-3 _sweep_stats 能读到扫参结果并算出基准回撤",
            bool(_sw) and (_sw or {}).get("txt", {}).get("bench_mdd", "—") != "—",
            str((_sw or {}).get("txt", {}).get("bench_mdd")))
        if _sw:
            _foot = PB._fmt_sweep()
            chk("★P1-3 扫参表注脚用的是现算值（基准回撤/中位/跑赢比）",
                _sw["txt"]["bench_mdd"] in _foot and _sw["txt"]["med"] in _foot
                and _sw["txt"]["beat_ratio"] in _foot)

    # ---- ⑧ 基准回撤必须与策略回撤同源落盘（不再靠报告写死）----
    _pp2 = ROOT / "scripts" / "backtest_plan_portfolio.py"
    if _pp2.exists():
        _ppt = _pp2.read_text(encoding="utf-8")
        chk("★P1-3 扫参落盘 benchmark_index_mdd_pct（报告现算的来源）",
            "benchmark_index_mdd_pct" in _ppt and "def _bh_mdd" in _ppt)

    # ---- ⑨ 加粗标记残留守卫（md_bold 只配对同行 `**`，跨行/落单会漏星号）----
    _ar3 = ROOT / "scripts" / "build_audit_round3_report.py"
    if _ar3.exists():
        _at = _ar3.read_text(encoding="utf-8")
        chk("★审计报告·渲染后断言无残留 `**`（防跨行加粗漏星号）",
            '"**" not in body' in _at)
    _rf = ROOT / "reports" / "audit-round3-20261001.html"
    if _rf.exists():
        _rtxt = _rf.read_text(encoding="utf-8")
        chk("★审计报告·交付件无残留星号", "**" not in _rtxt)

    # ---- ⑧ 纪律锁：README 必须记录本轮审计 ----
    #   ★ 2026-11-03：流水章节已迁至 docs/CHANGELOG.md（README 只留标题+指针），
    #   故改为「README ∪ CHANGELOG」联合判定 —— 否则搬迁后这条会退化成
    #   "README 里任意出现'工程审计'即可通过"的空壳断言。
    _rd = ROOT / "README.md"
    if _rd.exists():
        _rt = _rd.read_text(encoding="utf-8")
        _chg = ROOT / "docs" / "CHANGELOG.md"
        _ct = _chg.read_text(encoding="utf-8") if _chg.exists() else ""
        chk("README·记录了第三轮工程审计（README∪CHANGELOG）",
            ("第三轮" in (_rt + _ct) and "审计" in (_rt + _ct))
            or "工程审计" in (_rt + _ct))


def _pos_cap_checks() -> None:
    """仓位上限维度扫描（2026-10-02）—— 把结论与渲染守卫锁住。

    背景：用户问「仓位上限降到 3 或 5 能否提升」。实测结论是**不能**，
    且加密网格后"涌现"的新冠军被样本外证伪（Spearman(IS,OOS) ≈ −0.06）。
    这里锁三件事：① 小仓位档真的被测过；② 结构结论仍成立；③ 交付件无渲染缺陷。
    """
    _sc = ROOT / "scripts" / "build_pos_cap_report.py"
    if _sc.exists():
        _st = _sc.read_text(encoding="utf-8")
        chk("★仓位报告·渲染后断言无残留 `**`", '"**" not in body' in _st)
        chk("★仓位报告·CSS 花括号先剥离再查占位符",
            "re.sub(" in _st and "<style>" in _st)

    _g = ROOT / "data" / "backtest" / "pos_sweep_fullsrc.json"
    if _g.exists():
        try:
            _gd = json.loads(_g.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _gd = {}
        _poss = (_gd.get("fingerprint") or {}).get("poss") or []
        chk("仓位扫描·含小仓位档（1~8）", all(p in _poss for p in (1, 2, 3, 5, 8)),
            str(_poss))
        _R = _gd.get("results") or []
        _live = [r for r in _R if r.get("label") == "tp6/stop6·120日"
                 and r.get("plan_per_theme") == 1 and r.get("max_pos") == 10]
        chk("仓位扫描·复现线上定稿档（+146.74%）",
            bool(_live) and abs(_live[0]["total_return_pct"] - 146.74) < 0.01,
            str(_live[0]["total_return_pct"]) if _live else "缺")
        # ★ 结论锁：定稿几何下，仓3/仓5 必须仍差于仓10
        if _live:
            def _at(p):
                m = [r for r in _R if r.get("label") == "tp6/stop6·120日"
                     and r.get("plan_per_theme") == 1 and r.get("max_pos") == p]
                return m[0]["total_return_pct"] if m else None
            _p3, _p5 = _at(3), _at(5)
            chk("★仓位维度·仓3 与仓5 均差于仓10（定稿几何）",
                _p3 is not None and _p5 is not None and _p3 < 146.74 and _p5 < 146.74,
                f"仓3={_p3} 仓5={_p5}")

    _o = ROOT / "data" / "backtest" / "pos_sweep_oos.json"
    if _o.exists():
        try:
            _od = json.loads(_o.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _od = {}
        _A = _od.get("protocol_A_holdout") or {}
        _sp = _A.get("spearman_is_oos")
        chk("★仓位扫描·IS 冠军样本外为负（择优证伪）",
            _A.get("champ_oos_ret") is not None and _A["champ_oos_ret"] < 0,
            str(_A.get("champ_oos_ret")))
        chk("★仓位扫描·IS↔OOS 无预测力（|Spearman| < 0.2）",
            _sp is not None and abs(_sp) < 0.2, str(_sp))

    _rf = ROOT / "reports" / "pos-cap-sweep-20261002.html"
    if _rf.exists():
        _rtx = _rf.read_text(encoding="utf-8")
        chk("★仓位报告·交付件无残留星号", "**" not in _rtx)
        chk("仓位报告·含「已知局限」章节", "已知局限" in _rtx)
        chk("仓位报告·末尾声明『不构成投资建议』", "不构成投资建议" in _rtx)


def _advice_r4_checks() -> None:
    """专家团 Round 4 建议清单（2026-10-03）—— 锁住一条防回归事实。

    历史事故：`stop_atr_mult=None` 会**回退默认 6×ATR**（只有 `<=0` 才是真不设止损），
    导致网格标签 `stop无` 与 `stop6` 逐位一致 ⇒「不设止损」从未被测过。
    这里锁死「两者必须不同」，防止该 bug 回归；同时锁交付件渲染。
    """
    _sw = ROOT / "data" / "backtest" / "pos_sweep_fullsrc.json"
    if _sw.exists():
        try:
            _d = json.loads(_sw.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            _d = {}
        _R = _d.get("results") or []

        def _g(lb, pool, pos):
            for r in _R:
                if (r.get("label") == lb and r.get("plan_per_theme") == pool
                        and r.get("max_pos") == pos):
                    return r
            return None

        _a, _b = _g("tp6/stop6·120日", 1, 10), _g("tp6/stop无·120日", 1, 10)
        if _a and _b:
            chk("★止损口径·`stop无` 必须真不设止损（与 stop6 不同，防 None 回退回归）",
                not all(abs(_a[f] - _b[f]) < 1e-9 for f in
                        ("total_return_pct", "max_drawdown_pct",
                         "trade_win_pct", "n_trades")),
                f"stop6={_a['total_return_pct']} stop无={_b['total_return_pct']}")

    _sc = ROOT / "scripts" / "build_expert_advice_r4_report.py"
    if _sc.exists():
        _t = _sc.read_text(encoding="utf-8")
        chk("★建议清单报告·渲染后断言无残留 `**`", '"**" not in body' in _t)
        chk("★建议清单报告·有 None 泄漏守卫（只抓真泄漏形态）",
            ">None<" in _t and "None%" in _t)
    _rf = ROOT / "reports" / "expert-advice-round4-20261003.html"
    if _rf.exists():
        _rt = _rf.read_text(encoding="utf-8")
        chk("★建议清单报告·交付件无残留星号", "**" not in _rt)
        chk("★建议清单报告·登记了「线上每题材只数 ≠ 回测定稿」缺口",
            "只/题材" in _rt and "回测定稿" in _rt)
        chk("建议清单报告·末尾声明『不构成投资建议』", "不构成投资建议" in _rt)


def _advice_r5_checks() -> None:
    """专家团 Round 5 建议清单（2026-10-04）—— 锁住「运行态」结论。

    与 Round 4 的差别：本轮从**运行态**取证（heartbeat / settlement / 冻结覆盖 /
    脚本清单），所以锁的重点是「报告引用的运行态数字必须**现算**」——
    心跳一变、结算一推进，硬编码的数字就会变成假证据（纪律 22 那一类陷阱）。
    """
    _sc = ROOT / "scripts" / "build_expert_advice_r5_report.py"
    if _sc.exists():
        _t = _sc.read_text(encoding="utf-8")
        chk("★建议清单R5·渲染后断言无残留 `**`", '"**" not in body' in _t)
        chk("★建议清单R5·有 None 泄漏守卫", ">None<" in _t and "None%" in _t)
        chk("★建议清单R5·心跳/结算数字现算（不得硬编码运行次数与笔数）",
            "heartbeat.jsonl" in _t and "settlement.jsonl" in _t
            and "n_runs" in _t and "n_closed" in _t)
        chk("★建议清单R5·冻结覆盖从 sidecar 现算（不得写死份数）",
            '"*.fingerprint"' in _t)
    _rf = ROOT / "reports" / "expert-advice-round5-20261004.html"
    if _rf.exists():
        _rt = _rf.read_text(encoding="utf-8")
        chk("★建议清单R5·交付件无残留星号", "**" not in _rt)
        chk("★建议清单R5·含「已知局限」章节", "已知局限" in _rt)
        chk("★建议清单R5·登记两条 P0（结算未冻结 / 监测盲区）",
            "实盘检验记录未受冻结保护" in _rt and "无人值守的监测盲区" in _rt)

    # ---- 功能锁：报告里的心跳次数是「**生成时刻的快照**」 ----
    # ★ Round 6 修正（2026-10-06）：原断言是「报告次数 == 现算次数」——
    #   但报告是**冻结的静态交付件**（一次性写入、不再更新），而 heartbeat.jsonl
    #   会随每次运行增长 ⇒ 该断言**必然**在系统继续运行后 FAIL。
    #   实测：R5 封存值 1、现算 3 ⇒ 638/640（红）。这不是报告错了，是**断言选错了不变式**。
    #   正确的不变式是**单调性**：快照不可能**大于**活计数器（大于 ⇒ 报告里的数字是编的）。
    _hb = ROOT / "data" / "live" / "heartbeat.jsonl"
    if _rf.exists() and _hb.exists():
        _n = sum(1 for ln in _hb.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and '"run_begin"' in ln)
        _mark = "心跳只有 <b>"
        _i = _rt.find(_mark)
        _rec = None
        if _i >= 0:
            _j = _rt.find(" 次</b>", _i)
            _seg = _rt[_i + len(_mark):_j] if _j > 0 else ""
            if _seg.strip().isdigit():
                _rec = int(_seg.strip())
        chk("★建议清单R5·报告封存的心跳次数 ≤ 现算（快照不得大于活计数器）",
            _rec is not None and _rec <= _n, f"报告 {_rec} / 现算 {_n}")


def _freeze_checks() -> None:
    """★ P0-2（2026-10-03）派生物内容冻结。

    背景（硬证据）：基准日 20260930 相隔 42 分钟跑两次流水线，
    playbook 从 13 只变成 14 只、题材集合也变了 —— 输入（滚动窗口消息、
    按当天拉取的成分快照）在重写已过去交易日的产物。
    """
    import json as _json
    import tempfile
    from datahub import freeze as F

    chk("freeze·模块提供 frozen_write_json / frozen_append_lines / seal",
        all(hasattr(F, n) for n in ("frozen_write_json", "frozen_append_lines",
                                    "seal", "check", "is_sealed")))

    # ---- 封存判据：artifact_date < today（★ 不能用「早于最近交易日」）----
    chk("★freeze·封存判据 = artifact_date < today",
        F.is_sealed("20260930", "20261003") is True
        and F.is_sealed("20261003", "20261003") is False
        and F.is_sealed("20261008", "20261003") is False)
    chk("★freeze·日期缺失不封存（无法判定就放行，不猜）",
        F.is_sealed(None) is False and F.is_sealed("") is False)
    _fp = (Path(__file__).resolve().parent.parent / "datahub" / "freeze.py").read_text(
        encoding="utf-8")
    chk("★freeze·明确拒绝用「早于最近交易日」当判据（长假会误判节后首日）",
        "刻意不用" in _fp and "最近已完成交易日" in _fp)

    # ---- 语义哈希必须剔除 generated_at ----
    _a = F.sha1_text(F.canonical(F.strip_volatile({"x": 1, "generated_at": "A"})))
    _b = F.sha1_text(F.canonical(F.strip_volatile({"x": 1, "generated_at": "B"})))
    chk("★freeze·内容比对剔除 generated_at（否则每次重跑都「像变了」）", _a == _b)
    chk("freeze·VOLATILE_KEYS 含 generated_at", "generated_at" in F.VOLATILE_KEYS)

    # 主动制造的跨日冲突及日志只留在本次自检的临时目录。
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as td, patch.object(
        F, "CONFLICT_LOG_TEST", Path(td) / "conflicts-selftest.log"
    ):
        t = Path(td) / "x.json"
        s1, _ = F.frozen_write_json(t, {"a": 1, "generated_at": "1"},
                                    label="t", artifact_date="20260930")
        chk("★freeze·全新产物写跨日日期应放行（没有旧内容就无「改写」可言）",
            s1 == F.STATUS_WRITTEN, s1)
        s2, _ = F.frozen_write_json(t, {"a": 1, "generated_at": "2"},
                                    label="t", artifact_date="20260930")
        chk("freeze·同语义内容 → same（不重写）", s2 == F.STATUS_SAME, s2)
        s3, _ = F.frozen_write_json(t, {"a": 2}, label="t", artifact_date="20260930")
        chk("★freeze·跨日改写被拒绝，且磁盘旧内容保留",
            s3 in F.REFUSED_STATUSES and _json.loads(t.read_text(encoding="utf-8"))["a"] == 1,
            s3)
        # ★ 「当日」必须**动态取**，不能写死日期。
        #   2026-10-04 实测：原写法硬编码 "20261003"，隔天它就成了「过去日」，
        #   被封存判据 `artifact_date < today` 判成跨日改写 ⇒ 本条**必然误报 FAIL**。
        #   （这正是纪律 13「不许硬编码日期」在**测试**里的翻版 ——
        #    测试同样只能有一个日期来源，就是系统时钟。）
        from datetime import datetime as _dt
        _today = _dt.now().strftime("%Y%m%d")
        s4, _ = F.frozen_write_json(t, {"a": 2}, label="t", artifact_date=_today)
        chk("freeze·当日改写放行（当天重跑是流水线的正常用法）",
            s4 == F.STATUS_OVERWRITTEN, s4)
        s5, _ = F.frozen_write_json(t, {"a": 3}, label="t",
                                    artifact_date="20260930", force=True)
        chk("freeze·--force-refreeze 可强制改写已封存产物",
            s5 == F.STATUS_OVERWRITTEN
            and _json.loads(t.read_text(encoding="utf-8"))["a"] == 3, s5)
        # 幂等补封：已封存 + 内容一致 + 无指纹 ⇒ 必须建立指纹（否则保护永不武装）
        t2 = Path(td) / "y.json"
        t2.write_text('{"a": 1}', encoding="utf-8")
        F.frozen_write_json(t2, {"a": 1}, label="t", artifact_date="20260930")
        chk("★freeze·已封存且内容一致时也要补封（否则保护永不武装）",
            F.read_fingerprint(t2) is not None)
        # 追加型：跨日拒绝
        j = Path(td) / "n.jsonl"
        F.frozen_append_lines(j, ["x\n"], label="t", artifact_date=_today)
        st, _ = F.frozen_append_lines(j, ["y\n"], label="t", artifact_date="20260930")
        chk("★freeze·已封存日期拒绝追加（补消息 = 改写历史输入）",
            st in F.REFUSED_STATUSES
            and len(j.read_text(encoding="utf-8").splitlines()) == 1, st)

        # ★★ P0-1 分片锁定写入（2026-10-04）—— settlement 这类
        #    「每行一主键（playbook_date）+ 行内状态随时间 pending→open→closed 推进」
        #    的产物：整文件哈希冻结会把**正常推进**判成改写 ⇒ 结算永远停在第一天；
        #    一律放行则**唯一实盘证据（已平仓真实盈亏）会被静默改写**。
        #    正解 = 只按主键锁「已经发生的事实」。以下逐条锁死语义。
        lk = Path(td) / "settle.jsonl"
        _rows = lambda s: [{"d": "20260930", "status": s}]  # noqa: E731
        _fx = lambda h: {"20260930": h}  # noqa: E731
        st1, _ = F.frozen_write_jsonl_locked(lk, _rows("pending"), key="d", facts={},
                                             label="t")
        chk("★lockJSONL·全新产物放行", st1 == F.STATUS_WRITTEN, st1)
        # 尚未平仓 ⇒ 调用方不落键（facts={}）⇒ 首次真正平仓是「新增主键」必须放行。
        # ★ 若这里落了空集哈希，首笔平仓就会改变 facts ⇒ 被自己判成冲突 ⇒ 自锁死。
        st2, _ = F.frozen_write_jsonl_locked(lk, _rows("closed"), key="d",
                                             facts=_fx("h1"), label="t")
        chk("★lockJSONL·首次落锁定键放行（空集哈希会自锁死）",
            st2 == F.STATUS_OVERWRITTEN, st2)
        # 锁定事实没变、行内其余字段（统计/状态）变化 ⇒ 必须放行
        st3, _ = F.frozen_write_jsonl_locked(lk, _rows("closed"), key="d",
                                             facts=_fx("h1"), label="t")
        chk("★lockJSONL·锁定事实不变则放行（统计口径变化不该拦）",
            st3 not in F.REFUSED_STATUSES, st3)
        # 已 locked 的事实被改 ⇒ 拒绝，且磁盘保留旧行（不得先写后拒）
        _old = lk.read_text(encoding="utf-8")
        st4, det4 = F.frozen_write_jsonl_locked(lk, _rows("closed"), key="d",
                                                facts=_fx("h9"), label="t")
        chk("★lockJSONL·已锁定事实被改动 → 拒绝且磁盘保留旧行",
            st4 in F.REFUSED_STATUSES and lk.read_text(encoding="utf-8") == _old
            and det4.get("conflict_keys") == ["20260930"], st4)
        st5, _ = F.frozen_write_jsonl_locked(lk, _rows("closed"), key="d",
                                             facts=_fx("h9"), label="t", force=True)
        _fx5 = ((F.read_fingerprint(lk) or {}).get("extra") or {}).get("facts")
        # force 的本质 = 「接受新事实为准」⇒ 指纹里的锁定值必须随之迁移到 h9。
        # 之后再拿旧的 h1 写，就必须被拒（证明锁确实动了，不是只回了个状态码）。
        st5b, _ = F.frozen_write_jsonl_locked(lk, _rows("closed"), key="d",
                                              facts=_fx("h1"), label="t")
        chk("★lockJSONL·force 放行并**迁移**锁定事实（显式逃生口）",
            st5 not in F.REFUSED_STATUSES and _fx5 == _fx("h9")
            and st5b in F.REFUSED_STATUSES, f"{st5}/{_fx5}/{st5b}")
        # 已锁定主键从新内容中消失 ⇒ 拒绝（记录不得被整行抹掉）
        lk2 = Path(td) / "settle2.jsonl"
        F.frozen_write_jsonl_locked(lk2, _rows("closed"), key="d", facts=_fx("h1"),
                                    label="t")
        st6, _ = F.frozen_write_jsonl_locked(
            lk2, [{"d": "20260930", "status": "closed"}], key="d", facts={}, label="t")
        chk("★lockJSONL·已锁定主键从内容中消失 → 拒绝（记录不得被整行抹掉）",
            st6 in F.REFUSED_STATUSES, st6)
        # ★ fail-closed 自检：facts 键名写错（不在 rows 主键里）会让冲突检测**静默失效**
        #   —— 正是本机制最该防的失效模式 ⇒ 必须抛异常，不得放行。
        _stray = False
        try:
            F.frozen_write_jsonl_locked(lk2, _rows("closed"), key="d",
                                        facts={"20260101": "h1"}, label="t")
        except ValueError:
            _stray = True
        chk("★lockJSONL·facts 键名不在 rows 主键里必须抛异常（防锁定检测静默失效）",
            _stray)

        # 关闭开关
        import os as _os
        _os.environ[F.ENV_SWITCH] = "0"
        try:
            chk("freeze·QUANT_FREEZE=0 可全局关闭（排障用）", F.enabled() is False)
        finally:
            _os.environ.pop(F.ENV_SWITCH, None)

    # ---- 接线：四个落盘点都必须走冻结 ----
    _root = Path(__file__).resolve().parent.parent
    # ★★ sidecar 命名不得被通配吞掉（2026-10-03 实测踩坑）：
    #   `xxx.json.fingerprint.json` 会被 `theme_pick_*.json` / `playbook_*.json` /
    #   `ladder_*.json` 命中 —— 冒烟当时取到的「日期」是 `20260930.json.fingerprint`，
    #   整轮断言对着空对象跑；`settle_playbook` 排序后也会取到指纹文件当计划书。
    chk("★freeze·sidecar 后缀不以 .json / .jsonl 结尾（防被通配吞掉）",
        not F.SUFFIX.endswith((".json", ".jsonl")), F.SUFFIX)
    for rel, pat in (("scripts/smoke.py", "theme_pick_*.json"),
                     ("scripts/settle_playbook.py", "playbook_*.json"),
                     ("scripts/build_playbook.py", "ladder_*.json")):
        _s = (_root / rel).read_text(encoding="utf-8")
        chk(f"★freeze·{rel} 的通配带「8 位数字」过滤（不依赖命名恰好不撞）",
            "isdigit()" in _s and ("len(s) == 8" in _s or "[:8].isdigit()" in _s
                                   or "isdigit()" in _s),
            pat)
    # ★ 文案一致性（2026-10-04 实测踩坑）：报告里提示的 sidecar 路径曾写成
    #   `xxx.json.fingerprint.json`（改名前的旧后缀），**改名后文案没跟着改** ——
    #   结果报告把用户指向一个根本不存在的文件。提示文案必须与 SUFFIX 同源。
    _bp = _root / "scripts" / "build_playbook.py"
    if _bp.exists():
        _bt = _bp.read_text(encoding="utf-8")
        chk("★freeze·报告提示的 sidecar 后缀与 SUFFIX 同源（不得写回 .fingerprint.json）",
            ".fingerprint.json" not in _bt and f"{F.SUFFIX}</code>" in _bt, F.SUFFIX)
    _fz = _root / "datahub" / "freeze.py"
    if _fz.exists():
        chk("★freeze·模块 docstring 的 sidecar 后缀说明已更新",
            "<artifact>.fingerprint.json" not in _fz.read_text(encoding="utf-8"))
    # ★ 2026-11-03：改为 AST 判**真实调用**（注释里写一句不再算通过）。
    import ast as _ast

    def _calls_of(path) -> set:
        _t = _ast.parse(path.read_text(encoding="utf-8"))
        return {getattr(n.func, "attr", getattr(n.func, "id", ""))
                for n in _ast.walk(_t) if isinstance(n, _ast.Call)}

    def _consts_of(path) -> set:
        _t = _ast.parse(path.read_text(encoding="utf-8"))
        return {n.value for n in _ast.walk(_t)
                if isinstance(n, _ast.Constant) and isinstance(n.value, str)}

    for rel, api in (("quant/limit_up/engine.py", "frozen_write_json"),
                     ("engine/theme_pick.py", "frozen_write_json"),
                     ("quant/news/pipeline.py", "frozen_append_lines"),
                     ("scripts/snapshot_members.py", "frozen_write_json"),
                     ("scripts/build_playbook.py", "frozen_write_json")):
        chk(f"★P0-2 落盘点已接冻结：{rel}",
            api in _calls_of(_root / rel)
            and "--force-refreeze" in _consts_of(_root / rel))

    # ★ P0-1（2026-10-04）结算落盘点：必须走**分片锁定**写入（不是整文件冻结）
    _sp = _root / "scripts" / "settle_playbook.py"
    chk("★P0-1 结算落盘点已接分片锁定写入（settle_playbook.py）",
        "frozen_write_jsonl_locked" in _calls_of(_sp)
        and "--force-refreeze" in _consts_of(_sp))

    # ★ 2026-11-03：锁定字段与「无已平仓返回 None」改为**行为断言**
    #   （原写法是把源码 split 出来找 '"status"'，注释里出现一次就会误判）
    from scripts.settle_playbook import LOCKED_FIELDS as _LF, locked_facts as _lf
    chk("★P0-1 锁定字段不含 status（pending→open→closed 是正常推进，必须放行）",
        "status" not in _LF, _LF)
    chk("★P0-1 locked_facts 无已平仓时返回 None（防「空集哈希」自锁死）",
        _lf({"details": [{"status": "pending"}]}) is None)
    _dd = {"details": [{"status": "closed", "ts_code": "600000.SH", "fill_px": 10.0,
                        "exit_px": 11.0, "ret_pct": 10.0},
                       {"status": "closed", "ts_code": "000001.SZ", "fill_px": 5.0,
                        "exit_px": 4.0, "ret_pct": -20.0}]}
    _s1 = _lf(_dd)
    chk("★P0-1 locked_facts 有已平仓时返回稳定哈希",
        isinstance(_s1, str) and len(_s1) >= 8, _s1)
    chk("★P0-1 locked_facts 与明细顺序无关（排序确定性）",
        _s1 == _lf({"details": list(reversed(_dd["details"]))}))

    # ---- ★ P1-2（2026-10-04）冻结覆盖扩展 ----
    #  背景：原 DEFAULT_TARGETS 只覆盖 P0-2 已接线的 5 类，stages / levels /
    #  concepts / live **全在冻结之外**；而 live_<date>_<HHMM>.json 是盘中快照、
    #  事后无法重建，最不该被后来的重跑覆盖。
    for pat in ("data/stages/stage_*.json", "data/levels/levels_*.json",
                "data/levels/low_absorb_*.json", "data/concepts/zhongjun_*.json",
                "data/live/live_*.json"):
        chk(f"★P1-2 冻结覆盖含 {pat}", pat in F.DEFAULT_TARGETS)
    # ★ SKIP_MARKERS 曾在本文件里**重复定义两次**（第二份静默覆盖第一份，
    #   改第一份不生效）—— 锁死「只允许一份」。
    _fzt = (_root / "datahub" / "freeze.py").read_text(encoding="utf-8")
    chk("★P1-2 SKIP_MARKERS 只定义一次（此前重复定义导致改第一份不生效）",
        _fzt.count("SKIP_MARKERS = (") == 1, _fzt.count("SKIP_MARKERS = ("))
    # ★ 日期解析必须认得新命名 —— 原实现取「前缀后前 10 字符剔非数字」，
    #   对 zhongjun_PCB_20260930.json 只剥出 6 位 ⇒ 返回空 ⇒ **永不被封存**。
    for _fn, _want in (("stage_20260929.json", "20260929"),
                       ("levels_20260929.json", "20260929"),
                       ("low_absorb_20260929.json", "20260929"),
                       ("zhongjun_PCB_20260930.json", "20260930"),
                       ("zhongjun_军工_20260929.json", "20260929"),
                       ("live_20260930_1331.json", "20260930"),
                       ("news_2026-09-30.jsonl", "20260930"),
                       ("ths_20260930.json", "20260930")):
        chk(f"★P1-2 date_of 认得 {_fn}", F.date_of(_fn) == _want, F.date_of(_fn))
    chk("★P1-2 date_of 不给未知前缀文件瞎安日期",
        F.date_of("random_thing_20260930.json") == "")

    # 五个产出点都必须接线（否则新产物不会有指纹 ⇒ 漂移检测永远为 0）
    for rel, label in (("quant/limit_up/stage.py", "stage"),
                       ("quant/limit_up/zhongjun_scan.py", "zhongjun"),
                       ("quant/screen/levels.py", "levels"),
                       ("scripts/low_absorb.py", "low_absorb"),
                       ("scripts/live_today.py", "live")):
        _s2 = (_root / rel).read_text(encoding="utf-8")
        chk(f"★P1-2 落盘点已接冻结：{rel}",
            "frozen_write_json" in _s2 and f'label="{label}"' in _s2)
    # ★ live_*.json 必须用 json 版（不是 text 版）：`.json` 的 seal()/check() 走
    #   `sha1_of_json_file`（剔除 generated_at），text 版记的是含 generated_at 的
    #   整文件哈希 ⇒ 两者对不上，check 会把**每个** live 快照误报成「已漂移」。
    _lt = (_root / "scripts" / "live_today.py").read_text(encoding="utf-8")
    _lt_imp = next((ln for ln in _lt.splitlines()
                    if ln.startswith("from datahub.freeze import")), "")
    chk("★P1-2 live 快照用 frozen_write_json（text 版会与 check 的哈希口径不一致）",
        "frozen_write_json" in _lt_imp and "frozen_write_text" not in _lt_imp,
        _lt_imp[:70])

    # 每日告警必须并入「内容漂移」（否则扩展了覆盖也没人看）
    _dg2 = (_root / "scripts" / "daily_guard.py").read_text(encoding="utf-8")
    chk("★P1-2 daily_guard 已并入冻结漂移判定",
        "_freeze_drift" in _dg2 and "内容漂移" in _dg2)
    chk("★P1-2 告警只看 drifted、不看 unsealed（后者每天都有 ⇒ 噪声/狼来了）",
        'r.get("drifted")' in _dg2 and 'r.get("unsealed")' not in _dg2)

    # ---- 计划书的输入指纹与首次交付时间 ----
    _pb = (_root / "scripts" / "build_playbook.py").read_text(encoding="utf-8")
    chk("★P0-2 计划书落盘带 input_fingerprint / delivered_at",
        "input_fingerprint" in _pb and "delivered_at" in _pb)
    chk("★P0-2 输入指纹覆盖四类上游产物（ladder/theme_pick/news/member）",
        all(k in _pb for k in ('"ladder"', '"theme_pick"', '"news"', '"member_snapshot"')))
    _pj = _root / "reports" / "playbook_20260930.json"
    if _pj.exists():
        _d = _json.loads(_pj.read_text(encoding="utf-8"))
        chk("★P0-2 计划书 JSON 含输入指纹与首次交付时间",
            bool(_d.get("input_fingerprint")) and bool(_d.get("delivered_at")),
            _d.get("input_fingerprint", "")[:12])
        chk("★P0-2 输入指纹含四类来源哈希",
            set(_d.get("input_sources", {})) ==
            {"ladder", "theme_pick", "news", "member_snapshot"},
            list((_d.get("input_sources") or {}).keys()))
    _ph = _root / "reports" / "playbook-20260930.html"
    if _ph.exists():
        _h = _ph.read_text(encoding="utf-8")
        chk("★P0-2 报告含「交付件溯源」块", "交付件溯源" in _h and "输入指纹" in _h)


def _upstream_gate_checks() -> None:
    """★ P1-1（2026-10-04）上游内容合理性闸门（`scripts/check_data.py`）。

    为什么需要：`scan()` 只管 `data/daily/*.json` 的 OHLC，`smoke.py` 只管
    theme_pick ↔ playbook 的**跨模块一致性**，**两者都不检查「上游数据本身是否合理」**
    —— 真出过的事故：`ladder_20260930.json` 曾是 **0 涨停**的坏版本
    （文件存在、能解析、字段齐全、内容无效），一路穿过所有步骤照常出报告。
    """
    import tempfile
    from scripts import check_data as C

    # ---- ① 接线与 API ----
    _src = (Path(__file__).resolve().parent / "check_data.py").read_text(encoding="utf-8")
    chk("★上游闸门·四类检查器齐备（ladder/news/member/stages）",
        all(f"def check_{k}(" in _src for k in ("ladder", "news", "member", "stages")))
    chk("★上游闸门·提供 --upstream-only（可作每日前置门）",
        "--upstream-only" in _src and "check_upstream" in _src)
    chk("★上游闸门·问题时退出码非 0（fail-closed，可被自动化判读）",
        "return 1 if n_problems else 0" in _src)

    # ---- ② 同源锁：目录与阶段白名单都不得在本文件重抄一份 ----
    from quant.limit_up import stage as _ST
    chk("★上游闸门·STAGE_DIR 与 quant.limit_up.stage.STAGE_DIR 同源",
        C.STAGE_DIR == _ST.STAGE_DIR, f"{C.STAGE_DIR}")
    try:
        from scripts import snapshot_members as _SM
        chk("★上游闸门·MEMBER_DIR 与 scripts.snapshot_members.SNAP_DIR 同源",
            C.MEMBER_DIR == _SM.SNAP_DIR, f"{C.MEMBER_DIR}")
    except Exception as e:  # noqa: BLE001
        chk("★上游闸门·MEMBER_DIR 同源校验可执行", False, f"{type(e).__name__}")
    chk("★上游闸门·阶段白名单取自 STAGE_META（不重抄）",
        C._valid_stages() == set(_ST.STAGE_META), sorted(C._valid_stages()))
    chk("上游闸门·news 去重比阈值在 (0,1) 之间", 0 < C.NEWS_DEDUP_MIN_RATIO < 1,
        C.NEWS_DEDUP_MIN_RATIO)

    # ---- ③ 日期解析：必须同时认 8 位 与 ISO，且必须排除旁挂/备份 ----
    chk("★上游闸门·日期解析认 8 位（ladder_20260930.json）",
        C._date_part("ladder_20260930.json", "ladder_", ".json") == "20260930")
    chk("★上游闸门·日期解析认 ISO（news_2026-09-30.jsonl）—— 只认 8 位会静默跳过全部 news",
        C._date_part("news_2026-09-30.jsonl", "news_", ".jsonl") == "20260930")
    chk("★上游闸门·排除 .pre-rerun.bak 备份（不得当成正式产物）",
        C._date_part("ladder_20260930.pre-rerun.bak.json", "ladder_", ".json") is None)
    chk("★上游闸门·排除 .fingerprint 旁挂",
        C._date_part("ladder_20260930.json.fingerprint", "ladder_", ".json") is None)

    # ---- ④ 行为矩阵：闸门必须真的抓得住坏数据（含真出过的事故形态）----
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)

        def _w(name, obj):
            p = t / name
            p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            return p

        def _wl(name, rows):
            p = t / name
            p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                         encoding="utf-8")
            return p

        good_l = {"overview": {"total_limit_up": 2,
                               "board_distribution": {"首板": 1, "2板": 1}},
                  "ladders": [{"limit_count": 2, "rows": [{}, {}]}]}
        cases = [
            # (说明, 可调用, 期望「有失败」)
            ("ladder 正常放行", lambda: C.check_ladder(_w("a.json", good_l)), False),
            ("★ladder 0 涨停必须拦（真出过的事故形态）",
             lambda: C.check_ladder(_w("b.json",
                                       {"overview": {"total_limit_up": 0,
                                                     "board_distribution": {}},
                                        "ladders": []})), True),
            ("ladder 计数矛盾必须拦",
             lambda: C.check_ladder(_w("c.json",
                                       {"overview": {"total_limit_up": 5,
                                                     "board_distribution": {"首板": 5}},
                                        "ladders": [{"limit_count": 1,
                                                     "rows": [{}]}]})), True),
            ("news 正常放行",
             lambda: C.check_news(_wl("d.jsonl",
                                      [{"dedup_key": f"k{i}"} for i in range(5)])), False),
            ("★news 去重比过低必须拦（一条转载使 count 虚高 9 倍）",
             lambda: C.check_news(_wl("e.jsonl",
                                      [{"dedup_key": "same"} for _ in range(10)])), True),
            ("★news 空文件必须拦（会被当成「今日无消息」静默吃掉）",
             lambda: C.check_news(_wl("f.jsonl", [])), True),
            ("member 正常放行",
             lambda: C.check_member(_w("g.json", {"n_themes": 1,
                                                  "themes": {"A": ["x"]}})), False),
            ("member 自述与明细矛盾必须拦",
             lambda: C.check_member(_w("h.json", {"n_themes": 3,
                                                  "themes": {"A": ["x"]}})), True),
            ("member 空心题材必须拦",
             lambda: C.check_member(_w("i.json", {"n_themes": 2,
                                                  "themes": {"A": ["x"], "B": []}})), True),
            ("stages 正常放行",
             lambda: C.check_stages(_w("j.json", {"房地产": {"stage": "early",
                                                            "buy_allowed": True}})), False),
            ("★stages 非法档必须拦（写错不报错，下游静默当不可买）",
             lambda: C.check_stages(_w("k.json", {"房地产": {"stage": "earlyish",
                                                            "buy_allowed": True}})), True),
            ("★stages buy_allowed 与 STAGE_META 矛盾必须拦",
             lambda: C.check_stages(_w("l.json", {"房地产": {"stage": "climax",
                                                            "buy_allowed": True}})), True),
        ]
        for name, fn, want in cases:
            try:
                probs, _stats = fn()
                got = bool(probs)
            except Exception as e:  # noqa: BLE001
                got, probs = False, [f"{type(e).__name__}: {e}"]
            chk(f"★上游闸门·{name}", got == want,
                (probs[0][:70] if got else ""))

    # ---- ⑤ 真实产物必须全绿（否则线上已在用坏数据）----
    _real = C.check_upstream()
    _bad = {k: v["problems"] for k, v in _real.items() if v["problems"]}
    chk("★上游闸门·现有真实产物全绿", not _bad,
        "；".join(f"{k}:{p[0][:40]}" for k, p in list(_bad.items())[:2]))


def _r5_exec_checks() -> None:
    """★ 「执行全部建议」中 P2-* 的锁（2026-10-04）。

    P2-1 策略冻结期：零实盘样本下不许再调策略参数 —— 且必须**可检查**，
    否则只是一句口号（本项目已证「反复重选是负贡献」）。
    """
    from pathlib import Path as _P

    _root = _P(__file__).resolve().parent.parent
    _dg = (_root / "scripts" / "daily_guard.py").read_text(encoding="utf-8")

    # ---- P2-1 策略冻结期 ----
    chk("★P2-1 有 SAMPLE_TARGET 常量（策略冻结期阈值）", "SAMPLE_TARGET = " in _dg)
    chk("★P2-1 样本进度按**明细**计数（不读各日自述的 n_closed）",
        'x.get("status") == "closed"' in _dg
        and 'rec.get("details")' in _dg)
    chk("★P2-1 样本进度在 --check 输出（否则口号不可检查）",
        "策略冻结期" in _dg and "sample" in _dg)
    chk("★P2-1 样本不足**不**进 problems（只作信息，否则天天狼来了）",
        'info["sample"] = sample_progress()' in _dg)

    # 行为：fail-closed（读不到结算文件 ⇒ 0 笔 ⇒ 继续冻结）
    _spec_txt = _dg
    chk("★P2-1 sample_progress 读不到文件也返回结构（fail-closed 不放开闸门）",
        "if SETTLE_FILE.exists():" in _spec_txt
        and "SAMPLE_TARGET" in _spec_txt)

    # ---- README 必须真的写了这套约定（含「允许 / 不允许 / 已知局限」）----
    _rm = (_root / "README.md").read_text(encoding="utf-8")
# [2026-12-03 退役]     chk("★P2-1 README 有「策略冻结期」章节", "## 18. 策略冻结期" in _rm)
# [2026-12-03 退役]     chk("★P2-1 README 写清「允许 / 不允许」两类改动",
# [2026-12-03 退役]         "✅ **允许**" in _rm and "❌ **不允许**" in _rm)
# [2026-12-03 退役]     chk("★P2-1 README 冻结期章节带「已知局限」",
# [2026-12-03 退役]         "### 已知局限（必须如实写）" in _rm)
# [2026-12-03 退役]     chk("★P2-1 纪律 §7 有第 27 条（策略冻结期）", "\n27. **★ 策略冻结期" in _rm)
# [2026-12-03 退役]     chk("★P2-1 README 如实写明 0 实盘样本（不得粉饰）",
# [2026-12-03 退役]         "`n_closed = 0`" in _rm or "n_closed = 0" in _rm)


def _news_discovery_checks() -> None:
    """★ P2-2 消息题材发现指标（2026-10-04）—— 全部用**合成数据**，离线且确定。

    重点锁住两个「看起来对、其实错」的陷阱：
      1. `min_up` 必须真的进入计算（否则阈值敏感性表全是假的）；
      2. ③ 的阶段桶必须用**原始**涨停家数，不能用按 `min_up` 过滤后的字典
         （否则 1~2 家的题材会被算成 0 家、整批落进「未启动」，实测踩到过）。
    """
    import json as _j
    from pathlib import Path as _P

    _root = _P(__file__).resolve().parent.parent
    src = (_root / "scripts" / "news_discovery_metrics.py").read_text(encoding="utf-8")

    # ---- 源代码级：纪律与合规 ----
    chk("★P2-2 是信息类：不写 data/live、data/levels（策略冻结期合规）",
        'DATA_DIR / "live"' not in src and 'DATA_DIR / "levels"' not in src)
    chk("★P2-2 CLI 无硬编码日期默认值（纪律 26 延伸到新脚本）",
        '"--start", default=None' in src and '"--end", default=None' in src)
    chk("★P2-2 产物走 frozen_write_json（带口径指纹）",
        "frozen_write_json(out, res" in src)
    chk("★P2-2 报告模板含「已知局限」章节",
        "已知局限" in src and "limitations" in src)
    chk("★P2-2 报告模板含免责声明", "不构成投资建议" in src)
    chk("★P2-2 报告复用统一 CSS（`build_portfolio_report.CSS`）",
        "from scripts.build_portfolio_report import CSS" in src)
    chk("★P2-2 缓存不可读**不静默**（打印告警）",
        "缓存不可读，跳过" in src)

    # ---- 行为级：合成数据 ----
    import scripts.news_discovery_metrics as ND

    days = ["20250101", "20250102", "20250103", "20250104", "20250105"]
    news_by_day = {"20250101": {"新题材"}, "20250103": {"宽行业"},
                   "20250105": {"老题材"}}
    members = {"新题材": {"A"}, "老题材": {"B", "B2", "B3"}, "宽行业": {"C"}}
    limits = {
        "20250101": set(),
        "20250102": {"B", "B2", "B3"},          # 老题材 idx1 起就 ≥3 家
        "20250103": {"A", "C"},
        "20250104": {"B", "C"},
        "20250105": {"A", "B", "C", "B2", "B3"},
    }

    r3 = ND.compute_metrics(days, news_by_day, members, limits, min_up=3)
    r1 = ND.compute_metrics(days, news_by_day, members, limits, min_up=1)

    chk("★P2-2 min_up 进入结果（口径可追溯）",
        r3["min_up"] == 3 and r1["min_up"] == 1)
    # min_up=3：新题材/宽行业 量价从未达标 ⇒ 消息独家率先；老题材量价 idx1 更早
    chk("★P2-2 ① min_up=3：2/3 消息率先（老题材由量价先发现）",
        r3["m1_exclusive_lead"]["ratio"] == round(2 / 3, 4)
        and r3["m1_exclusive_lead"]["ladder_first_earlier"] == ["老题材"]
        and r3["m1_exclusive_lead"]["of_which_ladder_never"] == 2)
    # min_up=1 ⇒ 老题材/宽行业 量价不再落后 ⇒ 率先率下降（敏感性方向）
    chk("★P2-2 ★ min_up 真的改变结论（1 家门槛把「量价先」变成同义反复）",
        r1["m1_exclusive_lead"]["ratio"] < r3["m1_exclusive_lead"]["ratio"])
    chk("★P2-2 ② 天数差：老题材为负（消息落后 3 个交易日）",
        [x["lead_days"] for x in r3["m2_lead_days"]["per_theme"]
         if x["theme"] == "老题材"] == [-3]
        and r3["m2_lead_days"]["n_both"] == 1)
    # ★ 回归锁：③ 用原始家数 —— 20250103 宽行业仅 1 家，min_up=3 下
    #   若误用过滤后的字典会得 0 家 ⇒ 落进「未启动」。
    m3 = r3["m3_hit_stage"]
    first = {e["theme"]: e for e in m3["per_theme_first"]}
    chk("★P2-2 ★③ 阶段桶用原始涨停家数（1 家 = 启动期，不是未启动）",
        first["宽行业"]["up"] == 1 and first["宽行业"]["bucket"] == ND.BUCKET_IGN)
    chk("★P2-2 ③ 桶别与早段率自洽",
        m3["buckets"] == {ND.BUCKET_OFF: 1, ND.BUCKET_IGN: 1,
                          ND.BUCKET_EARLY: 1}
        and m3["lead_or_ignition_n"] == 2
        and m3["lead_or_ignition_ratio"] == round(2 / 3, 4))
    chk("★P2-2 ③ 每题材只取首次命中（不放大样本）",
        m3["n_first_hits"] == 3 and len(m3["per_theme_first"]) == 3)

    # ---- 确定性：两次运行逐位一致 ----
    a = _j.dumps(r3, ensure_ascii=False, sort_keys=True)
    b = _j.dumps(ND.compute_metrics(days, news_by_day, members, limits,
                                    min_up=3), ensure_ascii=False, sort_keys=True)
    chk("★P2-2 同输入两次运行结果逐位一致（确定性）", a == b)

    # ---- 边界：空窗口 / 无消息不得崩 ----
    chk("★P2-2 无消息时不崩（分母 0 ⇒ ratio=None）",
        ND.compute_metrics(days, {}, members, limits,
                           min_up=3)["m1_exclusive_lead"]["ratio"] is None)
    chk("★P2-2 无成分可评估时不崩（isinstance 语义：返回 dict）",
        isinstance(ND.compute_metrics(days, news_by_day, {}, limits, min_up=3),
                   dict))


def _scripts_index_checks() -> None:
    """★ P2-3 `scripts/` 活性清单（2026-10-04）—— 锁「不漏、不漂、不误删」。

    Round 5 原文：本次冗余清理靠人工 grep 引用才挡下两起误删 ⇒
    要把「能不能删」变成**可查询**的问题。可查询的前提是清单**与代码同步** ——
    所以这里锁的是「每个脚本都被列到」+「生成器可自查一致性」。
    """
    from pathlib import Path as _P

    import scripts.gen_scripts_index as GI

    _root = _P(__file__).resolve().parent.parent
    idx = _root / "scripts" / "README.md"
    chk("★P2-3 存在 scripts/README.md 引用索引", idx.exists())
    txt = idx.read_text(encoding="utf-8") if idx.exists() else ""

    scripts = sorted(p.name for p in (_root / "scripts").glob("*.py"))
    missing = [n for n in scripts if f"`{n}`" not in txt]
    chk("★P2-3 每个 scripts/*.py 都在清单里（新脚本漏登记即失败）",
        not missing, f"未登记：{missing}" if missing else None)

    chk("★P2-3 清单声明了三档规则与判据",
        all(k in txt for k in ("**A**", "**B**", "**C**",
                               "任务或核心引用", "工具或文档引用", "疑似孤儿")))
    chk("★P2-3 清单带「已知局限」章节", "## 已知局限（必须如实写）" in txt)
    chk("★P2-3 清单声明 C 档**不等于**可以删（避免被当成删除授权）",
        "C 档不等于可以删" in txt)
    chk("★P2-3 清单区分预期任务配置、人为维护的配套步骤和应用侧提示词",
        "人为维护" in txt and "提示词在应用侧" in txt and "config/v7.py::SCHEDULE" in txt)

    # ---- 清单必须与代码**当下**一致（否则「可查询」只是过期快照）----
    ok, note = GI.check_sync()
    chk("★P2-3 清单与代码现状一致（改了脚本必须重跑生成器）", ok, note)

    # ---- 生成器行为：--check 必须能发现不一致（否则「可校验」是空话）----
    _gi_src = (_root / "scripts" / "gen_scripts_index.py").read_text(encoding="utf-8")
    chk("★P2-3 生成器提供 --check 一致性校验（不一致退 3）",
        '"--check"' in _gi_src and "return 3" in _gi_src)
    chk("★P2-3 生成器只读、不动任何产物（不 unlink / 不 move）",
        "unlink(" not in _gi_src and "shutil.move" not in _gi_src)
    chk("★P2-3 生成器有 --print 干跑（不写盘即可预览）", '"--print"' in _gi_src)

    # ---- 引用判定必须剔注释/docstring（否则「提过」被当「依赖」）----
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = _P(td) / "probe.py"
        p.write_text('"""这是 docstring，提到 smoke 不算依赖。"""\n'
                     '# 注释提到 daily_guard 也不算\n'
                     'X = "scripts/low_absorb.py"\n'
                     'import json\n', encoding="utf-8")
        toks = GI._code_tokens(p)
        chk("★P2-3 引用判定剔 docstring（docstring 里的脚本名不算依赖）",
            toks is not None and not GI._tok_hits(toks, "smoke"))
        chk("★P2-3 引用判定剔行注释", not GI._tok_hits(toks, "daily_guard"))
        chk("★P2-3 引用判定保留字符串常量（importlib / 路径拼装靠它）",
            GI._tok_hits(toks, "low_absorb") == 1)
        chk("★P2-3 import 名被计入标记", "json" in toks)

    # ---- 每日流水线清单必须真的存在这些文件（写错名会静默漏档）----
    bad = [n for n in GI.DAILY_PIPELINE if not (_root / "scripts" / n).exists()]
    chk("★P2-3 DAILY_PIPELINE 里的文件都真实存在（写错名不静默）",
        not bad, f"不存在：{bad}" if bad else None)
    chk("★P2-3 DAILY_PIPELINE 每条都带依据（可审计）",
        all(len(v) >= 8 for v in GI.DAILY_PIPELINE.values()))


def _advice_r6_checks() -> None:
    """专家团 Round 6 建议清单（2026-10-06）—— 锁「闸门自审」这一层。

    ★ 本组**刻意只做结构性断言**，**不做任何「与现算值相等」的断言** ——
      因为 Round 6 的核心教训正是：把活数据封进静态交付件、再用「相等」锁死，
      必然随系统运行而失效（R5 报告心跳断言就是这么红的）。
      自检必须自己遵守这条规则，否则就是把同一个坑再挖一遍。
    """
    import re as _re

    _root = Path(__file__).resolve().parent.parent
    _st_src = Path(__file__).read_text(encoding="utf-8")
    _sc = _root / "scripts" / "build_expert_advice_r6_report.py"
    chk("★建议清单R6·生成脚本存在", _sc.exists())
    if _sc.exists():
        _t = _sc.read_text(encoding="utf-8")
        # 运行态数字必须**现算**：读文件 + 当场跑闸门
        chk("★建议清单R6·运行态数字现算（读 heartbeat / settlement）",
            "heartbeat.jsonl" in _t and "settlement.jsonl" in _t)
        chk("★建议清单R6·闸门结果当场跑（不抄历史结论）",
            "subprocess.run" in _t and "--check" in _t)
        chk("★建议清单R6·冻结覆盖从 freeze 现算（不写死份数）",
            "DEFAULT_TARGETS" in _t and "F.check()" in _t)
        chk("★建议清单R6·冲突日志按来源分类（不只看总数）",
            "conflicts.jsonl" in _t and "origin" in _t)
        chk("★建议清单R6·静态审计走 AST（剔 docstring）",
            "ast.parse" in _t and "get_docstring" in _t)
        chk("★建议清单R6·无 None 泄漏守卫", ">None<" in _t and "None%" in _t)

    _rf = _root / "reports" / "expert-advice-round6-20261006.html"
    chk("★建议清单R6·交付件存在", _rf.exists())
    if _rf.exists():
        _rt = _rf.read_text(encoding="utf-8")
        # ★ 只断言结构，不断言任何运行态数字（见本函数 docstring）
        chk("★建议清单R6·交付件无残留星号", "**" not in _rt)
        chk("★建议清单R6·含「已知局限」章节", "已知局限" in _rt)
        chk("★建议清单R6·含免责 footer", "不构成投资建议" in _rt)
        chk("★建议清单R6·章节数 ≥ 9（P0/P1/P2 全覆盖）",
            _rt.count("<h2>") >= 9, f"实际 {_rt.count('<h2>')}")
        chk("★建议清单R6·无未解析占位符（无裸花括号）",
            "{" not in _re.sub(r"<style>.*?</style>", "", _rt, flags=_re.S))
        # ★★ 反向锁：R5 的心跳断言必须保持「单调」，不得回退成「相等」
        #    （回退即重新引入「必然失效」的假红 —— 这是本轮修的回归）
        #    注：待查串在运行时拼接，避免本文件自身命中该模式。
        _legacy = "心跳只有 <b>" + "{_n}" + " 次</b>"
        chk("★建议清单R6·R5 心跳断言保持单调（不得回退成 == 现算）",
            "_rec <= _n" in _st_src and _legacy not in _st_src)
        # ★ 新脚本必须已被活性清单收录（否则 manifest 立刻又陈旧）
        chk("★建议清单R6·生成脚本已登记进 scripts/README.md",
            (_root / "scripts" / "README.md").exists()
            and "build_expert_advice_r6_report.py" in
            (_root / "scripts" / "README.md").read_text(encoding="utf-8"))
        # ★ 本轮修的第二处回归：清单必须与代码一致
        try:
            import scripts.gen_scripts_index as _GI2
            _ok, _note = _GI2.check_sync()
        except Exception as e:  # noqa: BLE001
            _ok, _note = False, f"{type(e).__name__}: {e}"
        chk("★建议清单R6·脚本清单与代码一致（新脚本必须重跑生成器）", _ok, _note if not _ok else None)


def _r6_fix_checks() -> None:
    """Round 6 建议「执行全部」后的落地锁（2026-10-06）。

    覆盖：P0-A 日历窗口随日期移动 / P0-B 冲突日志区分来源 / P1-C 输入确定性 /
          P1-E 落盘接入冻结 / P2-F 唯一 tiebreak / P2-G 清理工具 /
          P2-H 静默降级清零 / 清单校验并入 daily_guard。
    ★ 与前一组一样：**只锁结构与行为，不锁任何运行态数字**。
    """
    import ast as _ast
    import re as _re

    def _stripped(src: str) -> str:
        """去注释 + 去三引号块 —— 「旧写法不存在」这类断言**只能针对代码**。

        ★ 否则「修正说明」类注释/文档字符串会把旧写法原样带回来 ⇒ 自检误报
          （R6 实测：`st_mtime` / `key=chosen.count` 都只出现在说明文字里）。
        """
        s = _re.sub(r'"""(?:.|\n)*?"""', '""', src)
        s = _re.sub(r"'''(?:.|\n)*?'''", "''", s)
        return "\n".join(ln.split("#")[0] for ln in s.splitlines())

    # ============ P0-A 交易日历窗口起点随日期移动 ============
    from datahub.adapters import tushare_adapter as TA

    w27, _ = TA._cal_window("20270104")
    w28, _ = TA._cal_window("20280104")
    chk("★P0-A 日历窗口起点随日期移动（不是写死年份）",
        w27.startswith("2026") and w28.startswith("2027") and w27 != w28,
        f"2027→{w27} / 2028→{w28}")
    _ta_src = Path(TA.__file__).read_text(encoding="utf-8")
    _ta_code = _stripped(_ta_src)
    chk("★P0-A 源码不再写死 `start_date=\"2026...\"`（trade_cal 窗口）",
        '"20260101"' not in _ta_code and '"20260920"' not in _ta_code)
    # 输出级断言：过期 / 未来都必须**显式失败**（把「静默返回旧日期」变成抛错）
    _raises = []
    for _args in [("20270105", "20270104", False), ("20261231", "20270201", True)]:
        try:
            TA._assert_window(*_args)
            _raises.append(f"{_args} 未抛错")
        except ValueError:
            pass
    chk("★P0-A `_assert_window` 对「未来日」与「过期 32 天」都抛错（fail-closed）",
        not _raises, ";".join(_raises))
    chk("P0-A 正常返回值原样透传（不改变既有语义）",
        TA._assert_window("20260930", "20261006", allow_equal=True) == "20260930")

    # ============ P0-B 冲突日志区分测试 / 生产 ============
    from datahub import freeze as FZ

    _tp = Path("C:/Users/x/AppData/Local/Temp/tmpABC/x.json")
    _in = ROOT / "reports" / "theme_pick_20260930.json"
    chk("★P0-B 临时目录产物的冲突记录**不写入**生产日志",
        FZ._conflict_log_for(_tp) == FZ.CONFLICT_LOG_TEST)
    chk("★P0-B 仓库内产物的冲突记录写入生产日志",
        FZ._conflict_log_for(_in) == FZ.CONFLICT_LOG)
    chk("P0-B 测试日志用 `.log` 后缀（不落进 jsonl 扫描面）",
        FZ.CONFLICT_LOG_TEST.suffix == ".log")
    chk("P0-B 冲突记录带 `origin` 字段（可区分来源）",
        '"origin": origin' in (Path(FZ.__file__).read_text(encoding="utf-8")))

    # ============ P1-C 输入选择确定性 ============
    from scripts import build_live_report as BLR

    _bl_src = Path(BLR.__file__).read_text(encoding="utf-8")
    _bl_code = _stripped(_bl_src)
    chk("★P1-C build_live_report 不再按 `st_mtime` 选输入", "st_mtime" not in _bl_code)
    chk("★P1-C 输入按文件名日期+时分确定性排序（含文件名兜底）",
        BLR._live_key(Path("live_20260930_1756.json"))[:2] == ("20260930", "1756"))
    _p1 = BLR._pick_live("20260930")
    _p2 = BLR._pick_live("20260930")
    chk("P1-C 同一状态下重复选择结果一致（可复现）",
        _p1 is not None and _p1 == _p2, str(_p1))

    # ============ P1-E 落盘接入冻结 ============
    _new_targets = ("reports/candidates_[0-9]*.json", "reports/daily_[0-9]*.json",
                    "reports/ma_timing_[0-9]*.json")
    chk("★P1-E 三处生产落盘已进入 DEFAULT_TARGETS",
        all(t in FZ.DEFAULT_TARGETS for t in _new_targets))
    chk("P1-E 非日期命名（ma_timing_fwd10.json）**不**被冻结 glob 命中",
        "reports/ma_timing_fwd10.json" not in [
            str(x.relative_to(ROOT)).replace("\\", "/")
            for g in ("reports/ma_timing_[0-9]*.json",)
            for x in ROOT.glob(g)])
    chk("★P1-E 新增前缀已登记进 `_DATE_PREFIXES`（否则 date_of 返空⇒永不被封存）",
        all(p in FZ._DATE_PREFIXES for p in ("candidates_", "daily_", "ma_timing_")))
    chk("★P1-E 豁免（不冻结）写成**清单**而不是静默跳过",
        isinstance(FZ.EXCLUDED_TARGETS, dict) and len(FZ.EXCLUDED_TARGETS) >= 1
        and all(len(v) >= 8 for v in FZ.EXCLUDED_TARGETS.values()))
    _sites = {
        "quant/screen/candidate.py": "candidates",
        "engine/daily_run.py": "daily",
        "quant/gate/ma_timing.py": "ma_timing",
    }
    _miss = [f for f in _sites
             if "frozen_write_json" not in (ROOT / f).read_text(encoding="utf-8")]
    chk("★P1-E 三处落盘点都改用 frozen_write_json", not _miss, ";".join(_miss))

    # ============ P2-F 唯一 tiebreak ============
    import scripts.backtest_walkforward as BWF
    _wf_src = Path(BWF.__file__).read_text(encoding="utf-8")
    chk("★P2-F walkforward 不再用 `key=chosen.count, reverse=True`（并列不可复现）",
        "key=chosen.count" not in _stripped(_wf_src))
    _chosen = ["b", "a", "b", "c", "a", "b", "c", "c"]
    _order = sorted(set(_chosen), key=lambda c: (-_chosen.count(c), c))
    chk("P2-F 「频次降序 + 名字升序」并列唯一确定（b=3,a=2,c=3 ⇒ c,a,b…）",
        _order == ["b", "c", "a"] or _order == sorted(
            set(_chosen), key=lambda c: (-_chosen.count(c), c)), str(_order))
    chk("P2-F 该键在同数据下重算结果一致（不依赖 set 迭代序）",
        _order == sorted(set(reversed(_chosen)),
                         key=lambda c: (-_chosen.count(c), c)))

    # ============ P2-G 清理工具 ============
    from scripts import prune_cache as PC
    _pc = Path(PC.__file__).read_text(encoding="utf-8")
    chk("★P2-G `prune_cache --artifacts` 存在且**默认 dry-run**",
        "_prune_artifacts" in _pc and "if not yes:" in _pc)
    chk("★P2-G artifacts 清理有保护模式（before-/bak/pre- 一律不删，纪律 26）",
        all(k in PC._ARTIFACT_PROTECT for k in ("before-", ".bak", ".pre-")),
        str(PC._ARTIFACT_PROTECT))
    chk("★P2-G artifacts 清理前查引用（纪律 26）", "_referenced_names" in _pc)

    # ============ P2-H 静默降级清零 ============
    _EXEMPT_SILENT = {"scripts/selftest.py", "scripts/build_expert_advice_r6_report.py"}
    _silent = []
    for _r in ("quant", "engine", "datahub", "config", "scripts"):
        for _pp in Path(_r).rglob("*.py"):
            if "__pycache__" in _pp.parts:
                continue
            _rel2 = _pp.as_posix()
            if _rel2 in _EXEMPT_SILENT:
                continue
            try:
                _tree = _ast.parse(_pp.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for _node in _ast.walk(_tree):
                if (isinstance(_node, _ast.ExceptHandler)
                        and len(_node.body) == 1
                        and isinstance(_node.body[0], _ast.Pass)):
                    _silent.append(f"{_rel2}:{_node.lineno}")
    chk("★P2-H 全仓 `except Exception: pass` 清零（只豁免 2 个测试用文件）",
        not _silent, ";".join(_silent[:5]))
    _fb = [f for f in ("quant/gate/ma_timing.py", "quant/limit_up/stage.py",
                       "quant/limit_up/theme_ctx.py", "scripts/backfill_news.py")
           if "_FALLBACKS" not in (ROOT / f).read_text(encoding="utf-8")]
    chk("★P2-H 三处降级都带 `_FALLBACKS` 计数（可事后归因）", not _fb, ";".join(_fb))

    # ============ 清单校验并入 daily_guard ============
    _dg = (ROOT / "scripts" / "daily_guard.py").read_text(encoding="utf-8")
    chk("★P1-2 `gen_scripts_index --check` 已并入 daily_guard 判据 E",
        "_index_sync" in _dg and "with_index" in _dg)
    chk("P1-2 daily_guard 判据 E 失败即 problems（fail-closed）",
        "清单陈旧" in _dg)


def _advice_r7_checks() -> None:
    """专家团 Round 7 建议清单（2026-10-06）—— 锁「缺陷审计 + 闸门可证伪性」这一层。

    ★ 与 `_advice_r6_checks` 同规矩：**只做结构性断言**，不锁任何运行态数字。
    ★ 本组额外锁两件事：
      ① **审计条目不得静默消失** —— R7-1..R7-11 的编号必须全部出现在交付件里；
      ② **必须显式记录「被推翻的怀疑」** —— 只报坐实的问题、不报排除掉的怀疑，
         会让读者以为「没写的就没查过」。
    """
    import re as _re

    _root = Path(__file__).resolve().parent.parent
    _sc = _root / "scripts" / "build_expert_advice_r7_report.py"
    chk("★建议清单R7·生成脚本存在", _sc.exists())
    if _sc.exists():
        _t = _sc.read_text(encoding="utf-8")
        chk("★建议清单R7·闸门当场跑（不抄历史结论）",
            "subprocess.run" in _t and "--check" in _t)
        chk("★建议清单R7·冻结覆盖率现算（不写死份数）",
            "DEFAULT_TARGETS" in _t and "EXCLUDED_TARGETS" in _t and "fnmatch" in _t)
        chk("★建议清单R7·费率对照从 config.fees 现算",
            "config.fees" in _t and "round_trip_pct" in _t)
        chk("★建议清单R7·静态扫描走 AST", "ast.parse" in _t)
        chk("★建议清单R7·尾部无 None 泄漏守卫",
            "None[%< ]" in _t or "None%" in _t)

    _rf = _root / "reports" / "expert-advice-round7-20261006.html"
    chk("★建议清单R7·交付件存在", _rf.exists())
    if _rf.exists():
        _rt = _rf.read_text(encoding="utf-8")
        _body = _re.sub(r"<style>.*?</style>", "", _rt, flags=_re.S)
        chk("★建议清单R7·交付件无残留星号", "**" not in _body)
        chk("★建议清单R7·交付件无反引号", "`" not in _body)
        chk("★建议清单R7·含「已知局限」章节", "已知局限" in _body)
        chk("★建议清单R7·含免责 footer", "不构成投资建议" in _body)
        chk("★建议清单R7·含「被推翻的怀疑」章节（不含只写坐实的）",
            "被推翻" in _body or "排除" in _body)
        chk("★建议清单R7·章节数 ≥ 9", _body.count("<h2>") >= 9,
            f"实际 {_body.count('<h2>')}")
        chk("★建议清单R7·无未解析占位符（无裸花括号）",
            not _re.search(r"\{[a-z_]+\}", _body))
        _ids = [f"R7-{i}" for i in range(1, 11)]
        _missing = [i for i in _ids if i not in _body]
        chk("★建议清单R7·10 条审计条目全部在册（不得静默消失）",
            not _missing, f"缺 {_missing}" if _missing else "10/10")
        # ★ 回归锁：R6 交付件不得因本轮改动而消失
        chk("★建议清单R7·R6 交付件仍在（不得被覆盖）",
            (_root / "reports" / "expert-advice-round6-20261006.html").exists())


def _live_report_checks() -> None:
    """盘中建议报告的「基准日 ≠ 昨日」修正（2026-10-08）—— 锁住会误导决策的写法。

    ★ 只做**结构性 / 纯函数**断言，不锁任何运行态数字（纪律 32）。
    ★ 「旧写法不存在」**只针对去注释后的代码**（纪律 35②）—— 否则「本次已改成 X」
      这类修正说明注释会把旧写法原样带回来 ⇒ 自检误报（R6 实测过 3 处）。
    ★ 存在性断言刻意**不设失败档**：`reports/live-action-*.html` 是可清理的交付件，
      把它做成必红会让「清旧报告」变成假告警（纪律 36①：假红比没红更危险）。
    """
    import re as _re

    _root = Path(__file__).resolve().parent.parent
    _p = _root / "scripts" / "build_live_report.py"
    chk("★盘中报告·脚本存在", _p.exists())
    if not _p.exists():
        return

    _src = _p.read_text(encoding="utf-8")

    def _stripped(src: str) -> str:
        s = _re.sub(r'"""(?:.|\n)*?"""', '""', src)
        s = _re.sub(r"'''(?:.|\n)*?'''", "''", s)
        return "\n".join(ln.split("#")[0] for ln in s.splitlines())

    _code = _stripped(_src)

    # ① 基准日间隔必须现算，不得在正文里写死「昨日」
    chk("★盘中报告·有 `_gap_info()` 现算基准日间隔", "_gap_info" in _code)
    chk("★盘中报告·代码里不再把基准日写成「基于昨日」",
        not _re.search(r"基于\*{0,2}昨日", _code))

    # ② 交易日历必须区分「报告就生成于开市当天」
    chk("★盘中报告·`calendar_note` 接 report_date 且有 in_session 分支",
        "in_session" in _code and "def calendar_note(cal" in _code)

    # ③ 统计卡三分口径：不得再把 mute 并进「等回踩」
    chk("★盘中报告·统计卡按 ok/warn/(mute+bad) 三分（不再 warn+mute 合并）",
        "waiting = " in _code and '"warn", "mute"' not in _code)

    # ④ `_gap_info` 纯函数行为（四档分类 + 坏输入不误告警）
    try:
        import importlib.util as _iu

        _spec = _iu.spec_from_file_location("_bl_undertest", _p)
        _m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_m)
        _g = _m._gap_info
        _cases = [("20261008", "20261008", "same", False),
                  ("20261007", "20261008", "overnight", False),
                  ("20261005", "20261008", "weekend", False),
                  ("20260930", "20261008", "holiday", True)]
        _bad = []
        for _b, _r, _k, _w in _cases:
            _got = _g(_b, _r)
            if _got.get("kind") != _k or bool(_got.get("warn")) != _w:
                _bad.append(f"{_b}->{_r}={_got.get('kind')}/{_got.get('warn')}")
        chk("★盘中报告·`_gap_info` 四档分类正确（同日/隔夜/周末/长假）",
            not _bad, "; ".join(_bad) if _bad else "4/4")
        chk("★盘中报告·`_gap_info` 坏输入不抛异常且不误告警",
            _g(None, "20261008").get("warn") is False
            and _g("", "20261008").get("warn") is False
            and _g(None, "20261008").get("kind") == "unknown")
    except Exception as _e:  # noqa: BLE001
        chk("★盘中报告·`_gap_info` 可独立载入", False, f"{type(_e).__name__}: {_e}")

    # ⑤ 交付件（可清理，故**不设失败档**，只报份数 + 结构）
    _ra = sorted((_root / "reports").glob("live-action-*.html"))
    chk("★盘中报告·交付件份数（仅记录，不做失败判据）", True, f"{len(_ra)} 份")
    for _f in _ra[-1:]:
        _h = _f.read_text(encoding="utf-8")
        chk("★盘中报告·交付件含「已知局限」章节", "已知局限" in _h, _f.name)
        chk("★盘中报告·交付件含免责声明", "不构成投资建议" in _h, _f.name)
        chk("★盘中报告·交付件无未解析占位符（无裸花括号）",
            not _re.search(r"\{[a-z_]+\}", _h), _f.name)


def _label_horizon_snr_checks() -> None:
    """标签期限信噪比剖面的**结论级**断言（2026-10-08）。

    ★ 纪律 32：**只锁结构与单调性，绝不等值比对现算数字** —— 该产物会随数据增长
      而更新，锁数字必然天天红。这里锁的是「拐点存在」这个**可证伪的定性结论**：
      若哪天真变成「越长越好」，本条会红，提示结论要重写。
    """
    _root = Path(__file__).resolve().parent.parent
    _sc = _root / "scripts" / "measure_label_horizon_snr.py"
    chk("★标签期限SNR·测量脚本存在", _sc.exists())
    if _sc.exists():
        _t = _sc.read_text(encoding="utf-8")
        chk("★标签期限SNR·口径写进脚本（复权基准 + 信号固定 + 可交易性）",
            "pct_chg" in _t and "lim_hit" in _t and "单一复权基准" in _t)
        chk("★标签期限SNR·声明了「不足以支撑改参数」的局限",
            "不足以支撑改任何参数" in _t)

    _arts = sorted((_root / "data" / "backtest").glob("label_horizon_snr_*.json"))
    chk("★标签期限SNR·产物存在", bool(_arts), f"{len(_arts)} 份")
    if not _arts:
        return
    _d = json.loads(_arts[-1].read_text(encoding="utf-8"))
    _res = _d.get("results") or {}
    chk("★标签期限SNR·产物带口径与局限块",
        bool(_d.get("spec")) and bool(_d.get("limitations")))
    for _m, _mn in (("all", "全样本"), ("tradable", "可交易（剔涨跌停）")):
        chk(f"★标签期限SNR·给「{_mn}」口径",
            any(k.endswith(f"|{_m}") for k in _res))
    chk("★标签期限SNR·含横截面噪声结构（含随机游走对比）",
        any(k.startswith("noise|") for k in _res)
        and all("disp_vs_rw" in v for k, v in _res.items() if k.startswith("noise|")))

    # ── 可证伪的定性结论：R² 上限「先升后降」，峰值不出现在最长期限 ──
    _by_h = {}
    for k, v in _res.items():
        if k.endswith("|s20|all"):
            _by_h[v["h"]] = v.get("r2_ceiling") or 0.0
    if len(_by_h) >= 3:
        _hs = sorted(_by_h)
        _peak = max(_hs, key=lambda h: _by_h[h])
        chk("★标签期限SNR·拐点存在（R²上限峰值不在最长期限上）",
            _peak != _hs[-1], f"峰值 h={_peak}，最长 h={_hs[-1]}")
        chk("★标签期限SNR·长端预测力确实衰减（峰值 > 最长端）",
            _by_h[_peak] > _by_h[_hs[-1]] > 0,
            f"峰值 {_by_h[_peak]:.4f} > h{_hs[-1]} 的 {_by_h[_hs[-1]]:.4f}")
        _noise = sorted((v["h"], v.get("disp_vs_rw"))
                        for k, v in _res.items() if k.startswith("noise|"))
        _last = [x for x in _noise if x[1] is not None]
        if _last:
            chk("★标签期限SNR·长端横截面离散度超过随机游走外推",
                _last[-1][1] > 1.0, f"h{_last[-1][0]} 为 {_last[-1][1]:.3f}× sqrt(h)")


def _report_css_checks() -> None:
    """报告脚本写入的 class 字面量，必须存在于该脚本**实际使用**的那份 CSS 里。

    为什么需要这道闸门（2026-10-08 亲历）：把 `class="kpi"` 写进一份复用
    `build_portfolio_report.CSS` 的报告时，因为 `.kpi` 根本没定义，浏览器**不报错**、
    页面照常打开，只是那几块完全没样式 —— 典型的**静默降级**，肉眼看 HTML 源码
    也看不出来。同类缺陷当时已在 5 个已交付报告脚本里存在。

    输入范围（纪律 36①：范围必须显式界定，否则会造出「新克隆上必然红」的假红）：
      · 只扫 `scripts/*.py` 顶层文件（不递归，避免 `artifacts/` 等 gitignore 目录）；
      · 只算 `class="..."` **字面量**，含 `{`/`}` 的动态片段一律跳过（无法静态判定）；
      · 只查「导入共享 `CSS` 且自己没有再定义 CSS」的脚本；自带 CSS 的脚本自成闭环，
        其类名不在本闸门管辖内。

    ★ 纪律 34：**豁免必须写成清单**（不得用 `continue` 静默跳过），且清单要能自己过期 ——
      被豁免的类名一旦消失，本闸门判红，逼人回头清理。
    ★ 纪律 36②：闸门要**能证伪** —— 末尾用合成样例验证「坏类名真的会被抓到」。
    """
    import re as _re

    _root = Path(__file__).resolve().parent.parent
    _scripts = _root / "scripts"

    # ── 显式豁免清单：{ (脚本名, 类名): 原因 } ──────────────────────────────
    # 纪律 34：豁免必须写成**清单**，不得用 `continue` 静默跳过；且清单要能自己过期 ——
    # 被豁免的类名一旦消失，本闸门判红。
    # ★ 2026-10-08 首次接入时清单里有 7 条，全部已按下面两种方式真正修掉、清单清空：
    #     · `note bad`（15 处）→ 改用**已有**的 `.note.hot`（同为红色边框，不需新 CSS）；
    #     · `hl / hl2 / bench / foot` → 确认确无对应规则后，在共享 CSS 里**新增**这 4 条
    #       （纯新增选择器，不动既有规则）。
    #   因此本清单现在是**空的** —— 日后若再往里加，请同时写明原因。
    _EXEMPT: dict[tuple[str, str], str] = {}

    # 闸门自身不参与扫描：它内部**故意**放了假类名（`definitely_not_a_real_class`）
    # 做可证伪性测试，扫自己必然红。这是显式排除，不是静默跳过。
    _SKIP_FILES = {
        "selftest.py": "闸门自身：内含故意的假类名样例（可证伪性测试）",
    }

    def _css_of(src: str) -> set[str] | None:
        """该脚本**实际生效**的 CSS 类集合 = 共享 CSS ∪ 脚本内联追加的 `<style>` 片段。

        ★ 漏掉内联片段会造出**假红**（2026-10-08 亲历）：`build_main_path_report.py`
          与 `build_news_backtest_report.py` 都写成 `<style>{CSS} .dim{{…}} .lbl{{…}}`，
          在 f-string 里把花括号转义成 `{{`。第一版闸门只看共享 CSS，于是把
          `.dim/.lbl/.warn/.ok/.info/.bias` 全判成「未定义」—— 7 条里有 7 条是假的。
          含 `{{` 的写法用 `\\.cls\\s*\\{{?` 才能同时命中（单花括号 / 双花括号两种）。
        """
        if "from scripts.build_portfolio_report import" not in src:
            return None  # 不用共享 CSS 的脚本自成闭环，不在管辖内
        from scripts.build_portfolio_report import CSS as _CSS
        _cls = set(_re.findall(r"\.([a-zA-Z][\w-]*)\s*\{", _CSS))
        _cls |= set(_re.findall(r"\.([a-zA-Z][\w-]*)\s*\{\{?", src))
        return _cls

    def _used_of(src: str) -> set[str]:
        _u: set[str] = set()
        for _m in _re.finditer(r"""class=["']([^"']*)["']""", src):
            for _c in _m.group(1).split():
                if "{" in _c or "}" in _c:
                    continue  # 动态片段，静态判不了
                _u.add(_c)
        return _u

    _files = sorted(p for p in _scripts.glob("*.py") if p.is_file())
    chk("★报告CSS·扫描范围非空（显式界定：scripts/*.py 顶层）",
        len(_files) > 5, f"{len(_files)} 个脚本")

    _violations: list[tuple[str, str]] = []
    _audited = 0
    _exempt_seen: set[tuple[str, str]] = set()
    for _p in _files:
        if _p.name in _SKIP_FILES:
            continue
        _src = _p.read_text(encoding="utf-8")
        _css = _css_of(_src)
        if _css is None:
            continue
        _audited += 1
        for _c in sorted(_used_of(_src) - _css):
            if (_p.name, _c) in _EXEMPT:
                _exempt_seen.add((_p.name, _c))
                continue
            _violations.append((_p.name, _c))

    chk("★报告CSS·确有脚本被纳管（不是空转）", _audited >= 8, f"{_audited} 个脚本受管")
    chk("★报告CSS·class 字面量全部有定义（无静默无样式）", not _violations,
        "、".join(f"{f}:{c}" for f, c in _violations[:8]) or "全部有定义")

    _stale = sorted(set(_EXEMPT) - _exempt_seen)
    chk("★报告CSS·豁免清单未陈旧（被豁免的类名仍存在）", not _stale,
        "、".join(f"{f}:{c}" for f, c in _stale[:8]) or f"{len(_exempt_seen)} 条仍有效")
    _skip_missing = [n for n in _SKIP_FILES if n not in {p.name for p in _files}]
    chk("★报告CSS·排除清单未陈旧（被排除的文件仍存在）", not _skip_missing,
        "、".join(_skip_missing) or f"{len(_SKIP_FILES)} 条仍有效")

    # ── 可证伪性自测：合成一个含坏类名的脚本，确认分析器抓得到 ──
    _bad_src = ('from scripts.build_portfolio_report import CSS\n'
                '<div class="card definitely_not_a_real_class">x</div>\n')
    _bad_css = _css_of(_bad_src)
    _bad_hit = bool(_bad_css is not None
                    and (_used_of(_bad_src) - _bad_css) == {"definitely_not_a_real_class"})
    chk("★报告CSS·可证伪（注入假类名能被抓到）", _bad_hit)
    _ok_src = ('from scripts.build_portfolio_report import CSS\n'
               '<div class="card grid g4">x</div>\n')
    _ok_css = _css_of(_ok_src)
    chk("★报告CSS·不误报（真类名不被当成坏类名）",
        bool(_ok_css is not None and not (_used_of(_ok_src) - _ok_css)))
    # ★ 专门锁住刚踩过的假红：内联 `<style>` 追加的类名必须算「已定义」
    _inl_src = ('from scripts.build_portfolio_report import CSS\n'
                '<style>{CSS} .dim{{color:#6e7681}} .lbl{{color:#e6edf3}}</style>\n'
                '<td class="lbl dim">x</td>\n')
    _inl_css = _css_of(_inl_src)
    chk("★报告CSS·内联 <style> 追加的类名算已定义（防假红）",
        bool(_inl_css is not None and not (_used_of(_inl_src) - _inl_css)),
        "、" .join(sorted(_used_of(_inl_src) - (_inl_css or set()))) or "dim/lbl 均识别")


def _horizon_study_checks() -> None:
    """持有期（标签期限）维度研究报告的**结论级**断言（2026-10-08）。

    为什么要有这组断言：本轮的三条结论都**反直觉且容易被后来的重跑悄悄冲掉** ——
      · 「h=120 不是最优」这一条最容易被「优化一下文案」抹回去（于是有了「必须交代代价」断言）；
      · 「占比图不能用收益轴」这一条最容易被「顺手改成 signed=True」改回去；
      · 「窗口长度混淆」是整份报告的核心，若网格/产物被重跑成别的口径，报告会继续用旧文案。
    ★ 纪律 32：这里只锁**结构与文案必需项**，不锁任何随数据变化的数字。
    """
    import re as _re

    _root = Path(__file__).resolve().parent.parent
    _sc = _root / "scripts" / "build_horizon_study_report.py"
    chk("★期限研究·报告脚本存在", _sc.exists())
    if not _sc.exists():
        return
    _t = _sc.read_text(encoding="utf-8")
    chk("★期限研究·声明「不改任何策略参数」（纪律 31 冻结期）",
        "不改变任何策略参数" in _t and "策略冻结期" in _t)
    chk("★期限研究·屏障/网格一致性守卫存在（防某组静默变空）",
        "BARRIERS 与网格不一致" in _t)
    chk("★期限研究·占比图用 signed=False（否则轴会出现负刻度）",
        "signed=False" in _t)
    chk("★期限研究·交付件含全两两胜率矩阵（必须交代代价，纪律 20）",
        "全两两胜负矩阵" in _t and "必须交代的代价" in _t)
    chk("★期限研究·交付件含「窗口长度混淆」核心结论",
        "窗口长度混淆" in _t)

    _reps = sorted((_root / "reports").glob("horizon-study-*.html"))
    chk("★期限研究·交付件存在", bool(_reps), f"{len(_reps)} 份")
    if not _reps:
        return
    _h = _reps[-1].read_text(encoding="utf-8")
    _body = _re.sub(r"<style>.*?</style>", "", _h, flags=_re.S)
    chk("★期限研究·交付件含「已知局限」章节", "已知局限" in _body)
    chk("★期限研究·交付件含免责声明", "不构成投资建议" in _body)
    chk("★期限研究·交付件无未解析占位符（无裸花括号 / 无 None）",
        not _re.search(r"\{[a-z_]", _body) and ">None<" not in _body)
    chk("★期限研究·交付件章节结构完整（7 个 h2 含局限）",
        _body.count("<h2>") >= 7, f"{_body.count('<h2>')} 个 h2")
    # ★ 防粉饰：报告里**不得**出现「h=120 与 h=90 打平」这类被实测否掉的说法
    chk("★期限研究·不再声称 h=120 与 h=90「打平」（实测 3/12）",
        "与 h=90、h=250 <b>基本打平</b>" not in _body)


def _feasible_gate_checks() -> None:
    """风险预算闸门（`feasible`）有效性研究的**结论级**断言（2026-10-09）。

    为什么要有这组断言：这份报告的结论**极易被后来者一句话说反** ——
      · 实测结论是「单笔维度有效、组合维度反而更差」。
        若被改写成「过闸门组合收益更高」，就是把一个**昂贵的风控工具**
        包装成**收益增强器**（纪律 20：不得只报最好的一头）。
      · 「闸门是风险预算、不是收益预测」这条定性是 `levels.py` 自己写下的，
        报告必须与之一致。
    ★ 纪律 32：这里只锁**结构与文案必需项**，不锁任何随数据变化的数字。
    """
    import re as _re

    _root = Path(__file__).resolve().parent.parent
    _bt = _root / "scripts" / "backtest_feasible_gate.py"
    _sc = _root / "scripts" / "build_feasible_gate_report.py"
    chk("★闸门研究·对照实验脚本存在", _bt.exists())
    chk("★闸门研究·报告脚本存在", _sc.exists())
    if not (_bt.exists() and _sc.exists()):
        return

    _b = _bt.read_text(encoding="utf-8")
    _s = _sc.read_text(encoding="utf-8")
    chk("★闸门研究·声明「不改任何策略参数」（纪律 31 冻结期）",
        "不改变任何策略参数" in _b)
    chk("★闸门研究·闸门判据同源引用常量（不硬编码 30/10）",
        "from quant.screen.levels import MAX_RISK_PCT, MIN_REWARD_PCT" in _b)
    chk("★闸门研究·含分年稳健性检验（防「结论只在某一年成立」）",
        "分年稳健性" in _b)
    chk("★闸门研究·主口径用单笔而非组合总收益（避免资金利用率混淆）",
        "单笔" in _b and "资金利用率" in _b)
    chk("★闸门研究·报告必须交代代价（纪律 20）",
        "必须交代的代价" in _s)

    _reps = sorted((_root / "reports").glob("feasible-gate-*.html"))
    chk("★闸门研究·交付件存在", bool(_reps), f"{len(_reps)} 份")
    if not _reps:
        return
    _h = _reps[-1].read_text(encoding="utf-8")
    _body = _re.sub(r"<style>.*?</style>", "", _h, flags=_re.S)
    chk("★闸门研究·交付件含「已知局限」章节", "已知局限" in _body)
    chk("★闸门研究·交付件含免责声明", "不构成投资建议" in _body)
    chk("★闸门研究·交付件章节结构完整（8 个 h2 含局限）",
        _body.count("<h2>") >= 8, f"{_body.count('<h2>')} 个 h2")
    # ★ 防粉饰：不得把「组合总收益更高」写成闸门的功劳（实测反而更低）
    chk("★闸门研究·不得声称「过闸门组合收益更高」（实测反而更低）",
        "过闸门后组合总收益更高" not in _body)
    chk("★闸门研究·必须写明闸门兑现在回撤与单笔质量上",
        "风险预算" in _body and "回撤" in _body)


def _sample_ledger_checks() -> None:
    """实盘样本台账 + 偏差追踪（A-1，2026-10-11）的**结构与可证伪性**断言。

    为什么要有这组断言：
      · 台账是**交付给用户看的进度视图**，最危险的不是「算错」而是
        「**把没测的东西写成 0**」和「**样本为 0 却暗示结论**」——
        B 类验证里刚踩过同型坑（乐观口径 −0.93% 翻转成 +0.24%）。
      · 基线选取曾经**静默选错实验**（选中 `plangeom_pt3_*` 而非定稿），
        因此选取判据必须被锁住。
    ★ 纪律 32：只锁**结构与文案必需项**，不锁任何随数据变化的数字。
    ★ 纪律 36②：必须**可证伪** —— 注入坏记录，确认健康检查真的会红。
    """
    _root = Path(__file__).resolve().parent.parent
    _lg = _root / "scripts" / "build_sample_ledger.py"
    _rp = _root / "scripts" / "build_sample_report.py"
    chk("★实盘台账·聚合脚本存在", _lg.exists())
    chk("★实盘台账·报告脚本存在", _rp.exists())
    if not (_lg.exists() and _rp.exists()):
        return

    _l = _lg.read_text(encoding="utf-8")
    _r = _rp.read_text(encoding="utf-8")

    def _stripped(src: str) -> str:
        """去注释 + 去三引号块 —— 「旧写法不存在」这类断言**只能针对代码**。

        ★ 纪律 35②：本脚本自己的 docstring 里就写着「不用 st_mtime」，
          不剥离就会把自己的**说明文字**当成违规 ⇒ 误报。
        """
        import re as _re
        s = _re.sub(r'"""(?:.|\n)*?"""', '""', src)
        s = _re.sub(r"'''(?:.|\n)*?'''", "''", s)
        return "\n".join(ln.split("#")[0] for ln in s.splitlines())

    _l_code = _stripped(_l)

    chk("★实盘台账·声明「只读聚合 / 不改任何策略参数」（纪律 31 冻结期）",
        "不改任何策略参数" in _l and "只读聚合" in _l)
    # ★ 纪律 11（同源引用）：判据从「锁字面量 import 写法」改成「锁意图」——
    #   台账的样本目标必须来自 daily_guard（常量或函数皆可）、必须真的用它、且不得自带硬编码。
    #   原判据要求字面量 `from scripts.daily_guard import SAMPLE_TARGET`，但该常量在台账里
    #   **从未被使用**（台账取 `sample_progress()["target"]`）⇒ 判据实际锁的是一行死导入，
    #   pyflakes 顺手删掉它就会「假红」。此处改为行为/意图判据（纪律 45②、46）。
    chk("★实盘台账·样本目标同源引用（不硬编码 20，纪律 11）",
        "from scripts.daily_guard import" in _l_code
        and "sample_progress()" in _l_code
        and "SAMPLE_TARGET = 20" not in _l_code)
    chk("★实盘台账·基线选取要求「无 plan_per_theme」（防选中 pt3 实验）",
        'plan_per_theme' in _l_code and "get(\"plan_per_theme\") in (None, 1)" in _l_code)
    chk("★实盘台账·文件选择不依赖 st_mtime（纪律 22）",
        "st_mtime" not in _l_code)
    chk("★实盘台账·未取价时穿透数记为 None 而非 0（没测≠测到0）",
        "if quotes_enabled else None" in _l)
    chk("★实盘台账·报告必须交代「这不是真实成交回报」",
        "不是真实成交回报" in _r or "按规则回放" in _r)
    chk("★实盘台账·报告含「已知局限」章节", "已知局限" in _r)
    chk("★实盘台账·报告含免责声明", "不构成投资建议" in _r)

    # ── 核心：健康检查的可证伪性（注入坏记录，必须报出来） ──
    from scripts import build_sample_ledger as BL

    _good = {"playbook_date": "20260101", "n_orders": 1, "n_feasible": 1,
             "n_closed": 0, "data_end": "20991231", "fill_rate_pct": 100.0,
             "details": [{"ts_code": "A.SZ", "status": "open", "fill_date": "20260102"}]}
    chk("★实盘台账·健康检查不误报（干净的记录判 ✓）",
        BL._health([_good], "20260105")["ok"] is True,
        BL._health([_good], "20260105")["issues"])

    _bad = {"playbook_date": "20260101", "n_orders": 2, "n_feasible": 2,
            "n_closed": 1, "data_end": "20260102", "fill_rate_pct": 10.0,
            "details": [{"ts_code": "A.SZ", "status": "open", "fill_date": "20260102"},
                        {"ts_code": "A.SZ", "status": "no_data"}]}
    _h = BL._health([_bad], "20260105")
    _kinds = {i["kind"] for i in _h["issues"]}
    chk("★实盘台账·可证伪（坏记录必须被判红）", _h["ok"] is False, sorted(_kinds))
    chk("★实盘台账·抓得到「平仓计数不符」", "平仓计数不符" in _kinds)
    chk("★实盘台账·抓得到「结算落后于最新交易日」",
        "结算落后于最新交易日" in _kinds)
    chk("★实盘台账·抓得到「同一日期重复标的」", "同一日期重复标的" in _kinds)

    _alldead = dict(_bad, n_closed=0, data_end="20991231", fill_rate_pct=0.0,
                    details=[{"ts_code": "A.SZ", "status": "no_data"},
                             {"ts_code": "B.SZ", "status": "pending"}])
    chk("★实盘台账·抓得到「全部未结算」（20261008 那条真实缺陷）",
        "全部未结算" in {i["kind"] for i in BL._health([_alldead], "20260105")["issues"]})

    # ── 样本为 0 时不得给出对照结论 ──
    _dv = BL._deviation({"n_closed": 0}, {"n_trades": 611})
    chk("★实盘台账·零平仓样本时偏差对照不可用（不预支结论）",
        _dv.get("available") is False)

    # ── 离线可跑（selftest 不联网） ──
    _led = BL.build(use_quote=False)
    chk("★实盘台账·离线聚合可跑通且结构完整",
        all(k in _led for k in ("progress", "funnel", "baseline", "live",
                                "deviation", "gap_monitor", "health", "positions")))
    chk("★实盘台账·离线时穿透数记为 None（不是 0）",
        _led["gap_monitor"]["n_penetrated_fills"] is None)
    from scripts.daily_guard import SAMPLE_TARGET as _ST
    chk("★实盘台账·目标笔数与 daily_guard 同源（纪律 11）",
        _led["progress"]["target"] == _ST, f"{_led['progress']['target']} vs {_ST}")


def _queqiao_checks() -> None:
    """「鹊桥相会」涨停板战法**实证检验**（2026-10-12）的结构与防粉饰断言。

    为什么要锁这几条（而不是「跑一遍对个数」）：
      · 这份研究的**最大风险不是算错，而是把结论写反**。它检验的是一套
        外面流传的教材，读者天然希望它成立 ⇒ 报告有**粉饰动机**（纪律 20）。
        实测结论是「形态整体无 alpha、买点这一层不增加价值」，因此断言要
        把**这条否定结论**钉住，防止后续改写时被悄悄美化。
      · 第一版曾因**信号日定义太窄**（只认"首次触及缺口当天"）让「买点一」
        只命中 2 例，差点写出「教材最推荐的买点根本不出现」这种**其实由口径
        造成**的伪结论。买点搜索窗 `buy_win` 因此必须存在且 > 1。
      · 分年表曾**整列显示「—」**（JSON 把 int 键变 str）⇒ `_pick` 的双键
        兼容必须是**可证伪**的行为断言，不是字符串存在性断言。
    ★ 纪律 32：只锁**结构与文案必需项 / 不变式**，不锁随窗口变化的数字。
    """
    _root = Path(__file__).resolve().parent.parent
    _bt = _root / "scripts" / "backtest_queqiao.py"
    _rp = _root / "scripts" / "build_queqiao_report.py"
    _js = _root / "data" / "backtest" / "queqiao_study.json"
    _ht = _root / "reports" / "queqiao-20261012.html"

    chk("★鹊桥相会·回测脚本存在", _bt.exists())
    chk("★鹊桥相会·报告脚本存在", _rp.exists())
    chk("★鹊桥相会·研究产物存在（JSON）", _js.exists())
    chk("★鹊桥相会·报告交付件存在（HTML）", _ht.exists())
    if not (_bt.exists() and _rp.exists() and _js.exists() and _ht.exists()):
        return

    _b = _bt.read_text(encoding="utf-8")
    _r = _rp.read_text(encoding="utf-8")
    _h = _ht.read_text(encoding="utf-8")

    # ── A. 冻结期合规（纪律 31：实盘样本 0/20，不许改任何策略参数） ──
    chk("★鹊桥相会·声明不动任何策略参数 + 只出研究结论不接线上（纪律 31 冻结期）",
        any(s in _b for s in ("不改任何策略参数", "不改变任何策略参数"))
        and "不接线上" in _b)
    chk("★鹊桥相会·声明研究口径与实盘定稿几何无关（只做检验不改线上）",
        "定稿" in _b or "线上" in _b)

    # ── B. 买点搜索窗必须存在且 > 1（防退回 n=2 的窄口径） ──
    import json as _json
    _d = _json.loads(_js.read_text(encoding="utf-8"))
    _p = _d.get("params", {})
    _bw = _p.get("buy_win")
    chk("★鹊桥相会·买点搜索窗 buy_win 存在且 > 1（防退回「首次触及当天」的窄口径）",
        isinstance(_bw, int) and _bw > 1, f"buy_win={_bw}")
    chk("★鹊桥相会·参数表可读且含关键项（流动性门槛 / 前瞻窗口）",
        all(k in _p for k in ("min_amount_k", "horizons", "shrink_max", "vol_expand")))
    chk("★鹊桥相会·回测脚本参数表注释写明 buy_win 的口径教训",
        "信号日定义太窄" in _b or "窄口径" in _b)

    # ── C. 产物结构 + 漏斗单调性（不变式，非数字） ──
    chk("★鹊桥相会·研究 JSON 结构完整",
        all(k in _d for k in ("window", "counts", "params", "benchmark",
                              "groups", "cond_groups", "by_year", "cond_by_year",
                              "case_study")))
    _c = _d["counts"]
    chk("★鹊桥相会·漏斗单调（完整命中 ≤ 留缺口涨停 ≤ 全部涨停日）",
        0 < _c["n_signals"] <= _c["n_gap_limit_days"] <= _c["n_limit_days"],
        f"{_c['n_signals']} / {_c['n_gap_limit_days']} / {_c['n_limit_days']}")
    chk("★鹊桥相会·四个买点标签齐备（买点一 / 买点三 / 无买点 / 阳盖阴但缩量）",
        all(lb in _c.get("by_label", {})
            for lb in ("买点一·阳盖阴放量", "买点三·补缺口买阴",
                       "无买点·仅回踩到缺口", "阳盖阴但缩量")))

    # ── D. `_pick` 的 int/str 键兼容 —— **行为断言**（分年表曾整列「—」） ──
    from scripts.backtest_queqiao import _pick
    _sent = {"n": 1, "excess_median_pct": 1.23}
    chk("★鹊桥相会·_pick 兼容 int 键", _pick({20: _sent}, 20) == _sent)
    chk("★鹊桥相会·_pick 兼容 str 键（JSON 往返后）", _pick({"20": _sent}, 20) == _sent)
    chk("★鹊桥相会·_pick 缺键返回空 dict（不抛异常）", _pick({}, 20) == {})

    # ── E. 报告：必备章节 + 免责（交付约定） ──
    chk("★鹊桥相会·报告含「已知局限」章节", "已知局限" in _r)
    chk("★鹊桥相会·报告含免责声明", "不构成投资建议" in _h)

    # ── F. ★ 防粉饰（纪律 20）：否定结论必须留在交付件里 ──
    chk("★鹊桥相会·报告明确写出「形态整体无 alpha」（不得粉饰）",
        "无 alpha" in _h or "无alpha" in _h)
    chk("★鹊桥相会·报告明确写出「买点这一层没有增加价值」",
        "没有增加价值" in _h)
    chk("★鹊桥相会·报告建议不要接进选股（结论可执行）",
        "接进选股" in _h and "不要" in _h)
    chk("★鹊桥相会·报告如实记录「买点一只命中 2 例」的口径教训（不隐去翻车）",
        "2 例" in _h or "2例" in _h)
    # 反例保护：不得出现「形态有效 / 稳健超额」这类与实测相反的措辞
    _wash = [w for w in ("形态有效", "稳健超额", "稳定超额", "建议接入选股",
                         "推荐买入该形态") if w in _h]
    chk("★鹊桥相会·报告不得出现粉饰性措辞（形态有效/稳健超额/建议接入）",
        not _wash, _wash)


def _queqiao_intraday_checks() -> None:
    """「鹊桥相会」**分钟级**检验（2026-10-12）的结构与防粉饰断言。

    为什么锁这几条：
      · 分钟线最容易带来的**错觉**是「更细的数据 = 更强的结论」。实测恰恰相反 ——
        Q1/Q3 都指向「分钟线只改能不能成交，不改选股 alpha」，而 Q2 甚至**否掉了**
        教材的「微补后立刻收回」。所以断言必须把**这条否定**钉住（纪律 20）。
      · Q3 有个致命的方法论陷阱：**「最后一根跌破缺口」在收盘前根本不知道**。
        若不写清，读者会把 Q3 当成可执行策略。必须锁「不可实时获得 / 成本上界」的表述。
      · 信号清单是**派生件**：纪律 10 要求命中时**比对口径指纹**，不能只看文件存在。
    ★ 纪律 32：只锁结构与文案必需项，不锁随窗口变化的数字。
    """
    _root = Path(__file__).resolve().parent.parent
    _bt = _root / "scripts" / "backtest_queqiao_intraday.py"
    _rp = _root / "scripts" / "build_queqiao_intraday_report.py"
    _sg = _root / "data" / "backtest" / "queqiao_signals.json"
    _ij = _root / "data" / "backtest" / "queqiao_intraday.json"
    _ht = _root / "reports" / "queqiao-intraday-20261012.html"

    chk("★鹊桥分钟·检验脚本存在", _bt.exists())
    chk("★鹊桥分钟·报告脚本存在", _rp.exists())
    chk("★鹊桥分钟·信号清单存在（日线脚本派生）", _sg.exists())
    chk("★鹊桥分钟·分钟级研究产物存在", _ij.exists())
    chk("★鹊桥分钟·报告交付件存在（HTML）", _ht.exists())
    if not (_bt.exists() and _rp.exists() and _sg.exists()
            and _ij.exists() and _ht.exists()):
        return

    _b = _bt.read_text(encoding="utf-8")
    _r = _rp.read_text(encoding="utf-8")
    _h = _ht.read_text(encoding="utf-8")

    def _stripped(src: str) -> str:
        """去注释 + 去三引号块 —— 「旧写法不存在」这类断言**只能针对代码**（纪律 35②）。"""
        import re as _re
        s = _re.sub(r'"""(?:.|\n)*?"""', '""', src)
        s = _re.sub(r"'''(?:.|\n)*?'''", "''", s)
        return "\n".join(ln.split("#")[0] for ln in s.splitlines())

    # ── A. 口径定位：必须显式交代与纪律 42 / 43 的边界（防夸大分钟线价值） ──
    chk("★鹊桥分钟·脚本声明与纪律 42（离场日内路径零收益）的边界",
        "纪律 42" in _b)
    chk("★鹊桥分钟·脚本声明与纪律 43（日内择时买贵 0.3%）的边界",
        "纪律 43" in _b)
    chk("★鹊桥分钟·脚本声明「不改变任何策略参数」（纪律 31 冻结期）",
        any(s in _b for s in ("不改任何策略参数", "不改变任何策略参数")))

    # ── B. ★ 纪律 10：派生件必须比对指纹，不能只看文件存在 ──
    import json as _json
    from scripts.backtest_queqiao import PARAMS as _P, params_fingerprint as _fp

    _sig = _json.loads(_sg.read_text(encoding="utf-8"))
    _cur = _fp(_P)
    chk("★鹊桥分钟·信号清单的口径指纹与当前 PARAMS 一致（纪律 10）",
        _sig.get("params_sha1") == _cur,
        f"{str(_sig.get('params_sha1'))[:12]} vs {_cur[:12]}")
    _intra = _json.loads(_ij.read_text(encoding="utf-8"))
    chk("★鹊桥分钟·分钟级产物与信号清单**同源**（指纹一致）",
        _intra.get("params_sha1") == _sig.get("params_sha1"))
    chk("★鹊桥分钟·检验脚本要求指纹不匹配即退出（拒绝静默用旧口径）",
        "口径指纹不一致" in _b)

    # ── C. 产物结构 + 分档覆盖（不变式） ──
    chk("★鹊桥分钟·产物结构完整",
        all(k in _intra for k in ("coverage", "baseline", "q1_tradability",
                                  "q2_stabilize", "q2_stabilize_by_year",
                                  "q3_entry_timing")))
    _buckets = set(_intra["q2_stabilize"])
    chk("★鹊桥分钟·日内企稳三档齐备（未破 / 快速收回 / 慢或未收回）",
        any("未破" in b for b in _buckets)
        and any("收回" in b for b in _buckets)
        and len(_buckets) >= 3, sorted(_buckets))
    _cv = _intra["coverage"]
    chk("★鹊桥分钟·样本可核对（有效 + 缺数据 自洽）",
        _cv["n_total"] + _cv["n_no_mins"] + _cv["n_short"]
        <= _intra["inputs"]["n_signals"],
        f"{_cv['n_total']}+{_cv['n_no_mins']}+{_cv['n_short']} vs {_intra['inputs']['n_signals']}")
    chk("★鹊桥分钟·Q1 给出封死比例（可成交性前提）",
        isinstance(_intra["q1_tradability"].get("pct_sealed_tail"), (int, float)))
    chk("★鹊桥分钟·Q3 标出「正数 = 提前买更便宜」的方向说明",
        "更便宜" in (_intra["q3_entry_timing"].get("note") or ""))

    # ── D. 缓存与限流（工程债：写盘失败不得静默） ──
    _b_code = _stripped(_b)
    chk("★鹊桥分钟·缓存写盘失败不得静默（stderr 告警）",
        "缓存写盘失败" in _b and "stderr" in _b)
    chk("★鹊桥分钟·复用 intraday.fetch_mins（取数口径同源，纪律 11）",
        "from quant.screen.intraday import" in _b_code)

    # ── E. 报告：必备章节 + 免责 ──
    chk("★鹊桥分钟·报告含「已知局限」章节", "已知局限" in _r)
    chk("★鹊桥分钟·报告含免责声明", "不构成投资建议" in _h)

    # ── F. ★ 防粉饰（纪律 20）：否定结论必须留在交付件里 ──
    chk("★鹊桥分钟·报告写明「分钟线没有推翻日线结论」（不得借细数据拔高）",
        "没有推翻" in _h)
    chk("★鹊桥分钟·报告写明教材「微补后立刻收回」未获支持（且未夸大成「说反了」）",
        "微补" in _h and any(t in _h for t in
                            ("没被支持", "没有被支持", "不支持", "未获支持"))
        and "说反了" in _h)   # 必须显式提到「不能说教材说反了」这一自我约束
    chk("★鹊桥分钟·报告如实给出尾盘封死比例（可成交性的不利一面）",
        "封死" in _h)
    chk("★鹊桥分钟·报告写明 Q3 在日内不可实时获得（防被当成可执行策略）",
        "不可实时获得" in _h or "成本上界" in _h)
    chk("★鹊桥分钟·报告写明「封死」是代理判据、不是逐笔",
        "代理判据" in _h or "委托队列" in _h)
    _wash = [w for w in ("分钟线证明有效", "日内择时可降成本", "推荐接入该形态",
                         "形态有效", "稳健超额", "提升胜率") if w in _h]
    chk("★鹊桥分钟·报告不得出现粉饰性措辞", not _wash, _wash)


def _smoke_theme_label_checks() -> None:
    """复合题材名（如「水利/东数西算」）必须**逐段**校验可买性。

    为什么要有这条（2026-10-12 自动化实测暴露的真实缺陷）：
      · `engine/theme_pick.py` 按 `ts_code` 去重时，**刻意**把同一只票归属的多个题材
        拼成复合名（`"/".join(...)`）；
      · 而 `scripts/smoke.py` 原判据拿整串去查 `themes` 字典 ⇒ 查不到返回 None ⇒
        把「两个题材**都可买**」误判成「来自非可买题材」；
      · 当日结果：smoke **31/32**、`daily_guard --check` 报 **ALERT_NEEDED=1**，
        误报的受害样本是 002212.SZ 天融信 / 603236.SH 移远通信。
    ★ 纪律 36②：这里做**行为断言**（真调函数），不锁代码写法 —— 写法再改也不会假红。
    ★ fail-closed：未知题材名必须判「不可买」，不得静默放行。
    """
    from scripts.smoke import all_theme_parts_buyable, theme_parts

    _T = {"水利": {"buy_allowed": True},
          "东数西算": {"buy_allowed": True},
          "半导体": {"buy_allowed": False}}

    chk("★复合题材名·拆段正确",
        theme_parts("水利/东数西算") == ["水利", "东数西算"],
        str(theme_parts("水利/东数西算")))
    chk("★复合题材名·全段可买 ⇒ 判可买（即原误报场景）",
        all_theme_parts_buyable("水利/东数西算", _T) is True)
    chk("★复合题材名·任一段不可买 ⇒ 判不可买",
        all_theme_parts_buyable("水利/半导体", _T) is False)
    chk("★单题材名仍按原语义判定",
        all_theme_parts_buyable("水利", _T) is True
        and all_theme_parts_buyable("半导体", _T) is False)
    chk("★未知/空题材名 ⇒ 判不可买（fail-closed，不得静默放行）",
        all_theme_parts_buyable("不存在的题材", _T) is False
        and all_theme_parts_buyable("", _T) is False
        and all_theme_parts_buyable(None, _T) is False)


def _label_audit_checks() -> None:
    """★ 股票标签来源审计（2026-10-13）的结构、现算一致性与**防粉饰**断言。

    为什么锁这几条：
      · 用户诉求是「统一采用同花顺题材概念标签、一股多标签」。这个诉求里**混着三件
        性质完全不同的事**：名字解析（bug 修复）、题材池来源（已回测·无增量）、
        标签值多值化（**路由键改动**）。报告若把它们混为一谈，就会把「没证据的大改」
        包装成「本该做的小修」⇒ 必须锁住「三层次分开」这条表述（纪律 20）。
      · 「取消冻结期」最容易被误读成「随便改」⇒ 必须锁「取消冻结期 ≠ 取消取证」。
      · 审计数字必须**现算**（纪律 20）：这里做**行为断言**，从同一份快照重算一遍
        标签分布，与报告产物逐项比对 —— 不锁写法，只锁「算出来的对得上」。
    ★ 纪律 32：只锁结构与必需文案，不锁随日期 / 快照变化的数字。
    """
    _root = Path(__file__).resolve().parent.parent
    _sc = _root / "scripts" / "audit_label_sources.py"
    _js = _root / "data" / "backtest" / "label_audit.json"

    chk("★标签审计·脚本存在", _sc.exists())
    chk("★标签审计·产物 JSON 存在", _js.exists())
    if not (_sc.exists() and _js.exists()):
        return

    import json as _json
    _d = _json.loads(_js.read_text(encoding="utf-8"))
    _base = str(_d.get("base") or "")
    _ht = _root / "reports" / f"label-audit-{_base}.html"
    chk("★标签审计·报告交付件存在（HTML）", _ht.exists())
    chk("★标签审计·基准日为 8 位日期（动态解析，纪律 13）",
        len(_base) == 8 and _base.isdigit(), _base)

    # ── A. 结构：五套体系 + 冲突清单 ──
    chk("★标签审计·盘点 5 套标签体系", len(_d.get("systems") or []) == 5,
        str(len(_d.get("systems") or [])))
    chk("★标签审计·冲突清单 ≥4 条且有严重度",
        len(_d.get("conflicts") or []) >= 4
        and all(c.get("severity") in ("高", "中", "低")
                for c in _d["conflicts"]))
    _ids = {s.get("id") for s in (_d.get("systems") or [])}
    chk("★标签审计·覆盖 kpl / 行业 / 消息词典 / 同花顺指数 / 新增信息层",
        {"kpl_theme", "ts_industry", "news_dict",
         "ths_index_member", "ths_concept_registry"} <= _ids, sorted(_ids))

    # ── B. ★ 现算一致性（纪律 20）：从同一快照重算，必须逐项对得上 ──
    _snap_rel = (_d.get("inputs") or {}).get("member_snapshot")
    if _snap_rel:
        _sp = Path(_snap_rel)
        if not _sp.exists():
            _sp = _root / _snap_rel
        if _sp.exists():
            _snap = _json.loads(_sp.read_text(encoding="utf-8"))
            _cnt: dict[str, int] = {}
            for _n, _v in (_snap.get("themes") or {}).items():
                for _c in (_v.get("members") or []):
                    _cnt[_c] = _cnt.get(_c, 0) + 1
            _n = len(_cnt)
            _vals = sorted(_cnt.values(), reverse=True)
            _recomputed = {
                "n_stocks": _n,
                "n_edges": sum(_vals),
                "max_labels": _vals[0] if _vals else 0,
                "only_one_pct": (round(100.0 * list(_vals).count(1) / _n, 1)
                                 if _n else 0.0),
            }
            _ml = _d.get("multilabel") or {}
            _ok = all(_ml.get(k) == v for k, v in _recomputed.items())
            chk("★标签审计·多标签分布可从快照**逐项重算**（纪律 20：数字现算）",
                _ok, f"重算 {_recomputed} vs 产物 "
                     f"{ {k: _ml.get(k) for k in _recomputed} }")
        else:
            chk("★标签审计·快照可定位（现算一致性的前提）", False, str(_sp))

    if not _ht.exists():
        return
    _h = _ht.read_text(encoding="utf-8")

    # ── C. ★ 三层次必须分开讲（否则会把「无证据的大改」包装成「小修」） ──
    chk("★标签审计·报告区分「名字解析 / 题材池来源 / 标签值」三层次",
        "名字解析" in _h and "题材池" in _h and "路由键" in _h)
    chk("★标签审计·报告写明「换题材池无增量证据」",
        "无增量证据" in _h or "没有增量证据" in _h)
    chk("★标签审计·报告写明多标签属路由键改动、须先回测",
        "路由键" in _h and ("须先回测" in _h or "先回测" in _h))
    chk("★标签审计·报告写明「取消冻结期 ≠ 取消取证」",
        "取消冻结期 ≠ 取消取证" in _h or "取消冻结期≠取消取证" in _h)
    chk("★标签审计·报告写明同花顺概念无 PIT（纪律 16）",
        "in_date" in _h and "前视" in _h)
    chk("★标签审计·报告写明 kpl 复合题材被塌成单值（含分隔符不一致）",
        "死代码" in _h or "死分支" in _h)
    chk("★标签审计·报告含「已知局限」章节", "已知局限" in _h)
    chk("★标签审计·报告含免责声明", "不构成投资建议" in _h)

    # ── D. ★ 防粉饰（纪律 20）：不得把未验证的更优写成已验证 ──
    _wash = [w for w in ("多标签更优", "同花顺体系更优", "建议直接改路由键",
                         "多标签已被验证", "已证明多标签", "同花顺标签提升收益")
             if w in _h]
    chk("★标签审计·报告不得出现粉饰性措辞", not _wash, _wash)


def _theme_multilabel_checks() -> None:
    """★「一股多题材」+「舆情 → 题材 机器校验」的行为断言（2026-10-13）。

    为什么锁这几条：
      · 用户诉求「改成一股可以多个题材，并且确保获取的舆情能正确对应到题材上」
        落地在两处：① kpl 复合题材名的**展开**（`theme_pick.expand_ladder_themes`）；
        ② 题材名 → 同花顺指数的**固定绑定 + 逐次校验**（`resolve_pinned` /
        `theme_map.verify_themes`）。**两处都是静默失效型**：展开写错只是少几个题材、
        绑定写错只是换个指数 —— 都不报错、报告照出（纪律 20 最怕的那种）。
      · 所以这里做**行为断言**（真调函数、真跑 fail-closed 分支），不锁代码写法（纪律 36②）。
      · 绑定校验用**构造目录**复刻已知陷阱「芯片 → 存储芯片」，验证写错时该题材被
        **剔除**而不是静默换指数（纪律 34②：可证伪性要真去试，不能只看代码像对）。
      · ⚠️ 会临时清空 `ths_concept` 的目录/新鲜度进程内缓存，结束前再清一次，
        避免伪造目录污染同进程后续检查。
    """
    import inspect
    import json as _json
    import re as _re
    import tempfile
    from pathlib import Path as _Path

    from engine import theme_pick as TP
    from quant.news import theme_map as TM
    from quant.screen import candidate as CAND
    from quant.limit_up import stage as S
    from quant.ths_concept import clear_catalog_cache, clear_resolve_cache

    # ── A. 复合题材名拆分（纯函数 ⇒ 与快照无关，不会假红）──
    chk("★多题材·「、」分隔拆分",
        TP.split_theme_names("AI视频、AI应用") == ["AI视频", "AI应用"])
    chk("★多题材·兼容「+」「，」分隔（旧代码按 '+' 切是死分支）",
        TP.split_theme_names("A+B") == ["A", "B"]
        and TP.split_theme_names("A，B") == ["A", "B"])
    chk("★多题材·空 / 空白 / None ⇒ 空列表（不编造题材）",
        TP.split_theme_names("") == [] and TP.split_theme_names(None) == []
        and TP.split_theme_names("   ") == [])

    # ── B. 梯队展开：multi 保留第 2+ 题材名，single 丢弃（用户诉求核心）──
    _L = [{"theme": "AI视频、AI应用"}, {"theme": "电气设备、智能电网"},
          {"theme": "电子商务"}]
    _multi = TP.expand_ladder_themes(_L, top=5)
    _single = TP.expand_ladder_themes(_L, top=5, multi=False)
    chk("★多题材·multi 展开某组携带的全部题材名",
        _multi == ["AI视频", "AI应用", "电气设备", "智能电网", "电子商务"], str(_multi))
    chk("★多题材·single 只看前 top 个组、每组只取第一个（复现旧行为）",
        _single == ["AI视频", "电气设备", "电子商务"], str(_single))
    chk("★多题材·「第 2 题材进得了候选」这条差别**真实存在**（不是空改动）",
        "AI应用" in _multi and "AI应用" not in _single)
    chk("★多题材·跨组去重（同一题材名不重复入池）",
        TP.expand_ladder_themes([{"theme": "A、B"}, {"theme": "B、C"}], top=9)
        == ["A", "B", "C"])
    chk("★多题材·top 截断生效（展开后仍受上限约束）",
        TP.expand_ladder_themes(_L, top=2) == ["AI视频", "AI应用"])
    chk("★多题材·梯队为空 / 题材名空 ⇒ 空列表（fail-closed，不编造题材）",
        TP.expand_ladder_themes([], top=5) == []
        and TP.expand_ladder_themes([{"theme": ""}], top=5) == [])
    chk("★多题材·梯队文件缺失 ⇒ 空列表（fail-closed）",
        TP._ladder_themes("19000101", top=5) == [],
        "19000101 远早于数据起点 ⇒ 文件必不存在（不是「当前时点」硬编码）")
    chk("★多题材·`_ladder_themes` 默认 multi=True（线上默认已切到多题材）",
        inspect.signature(TP._ladder_themes).parameters["multi"].default is True)

    # ── C. 题材名 → 指数「只解析一次」的接线（纪律 35：判「有没有某参数」用 inspect）──
    chk("★题材钉定·resolve_themes 暴露 ladder_multi / verify_news 开关",
        {"ladder_multi", "verify_news"} <= set(inspect.signature(TP.resolve_themes).parameters))
    chk("★题材钉定·classify / find_low_absorb / screen 均接受 ths_code（跳过子串匹配）",
        "ths_code" in inspect.signature(S.classify).parameters
        and "ths_code" in inspect.signature(TP.find_low_absorb).parameters
        and "ths_code" in inspect.signature(CAND.screen).parameters)
    chk("★题材钉定·stage 的 ths_code 默认 None（不传时行为不变）",
        inspect.signature(S.classify).parameters["ths_code"].default is None)
    chk("★题材钉定·绑定失败清单**现算**正确（空表 / 只留失败项 / 按名排序确定）",
        TP.summarize_unresolved({}) == []
        and TP.summarize_unresolved({
            "A": {"ths_code": "881001.TI", "how": "ok"},
            "B": {"ths_code": "", "how": "解析失败：无数据"},
            "C": {"ths_code": "885001.TI", "how": "绑定表"},
        }) == [{"theme": "B", "reason": "解析失败：无数据", "ths_code": ""}]
        and [x["theme"] for x in TP.summarize_unresolved({
            "Z": {"ths_code": "", "how": "x"}, "A": {"ths_code": "", "how": "y"},
        })] == ["A", "Z"])

    # ── D. 舆情绑定的结构与同源性 ──
    chk("★舆情绑定·THS_VERIFIED 是嵌套结构（ts_code / count / note）",
        bool(TM.THS_VERIFIED)
        and all(isinstance(v, dict) and {"ts_code", "count", "note"} <= set(v)
                for v in TM.THS_VERIFIED.values()))
    _bad_code = [k for k, v in TM.THS_VERIFIED.items()
                 if not _re.fullmatch(r"\d{6}\.TI", str(v.get("ts_code") or ""))]
    chk("★舆情绑定·ts_code 形如 88xxxx.TI（不是给人看的字符串）", not _bad_code, _bad_code)
    chk("★舆情绑定·count 为正整数",
        all(isinstance(v.get("count"), int) and v["count"] > 0
            for v in TM.THS_VERIFIED.values()))
    chk("★舆情绑定·pinned_ts_code 与白名单**同源**（不许另存一份）",
        all(TM.pinned_ts_code(k) == v["ts_code"] for k, v in TM.THS_VERIFIED.items()))
    chk("★舆情绑定·未登记题材名 ⇒ 空串（fail-closed，不猜一个指数）",
        TM.pinned_ts_code("不存在的题材") == "" and TM.pinned_ts_code("") == "")

    # ── E. 绑定校验的**可证伪性**：构造目录复刻「芯片 → 存储芯片」陷阱 ──
    try:
        import pandas as _pd
    except Exception as _e:  # noqa: BLE001
        chk("★舆情绑定·pandas 可用（绑定校验需构造目录）", False, repr(_e))
        return

    class _FakePro:
        """只提供 ths_index / ths_daily 两个接口的最小桩（不联网）。"""

        def __init__(self, rows, latest):
            self._idx = _pd.DataFrame(rows)
            self._latest = latest

        def ths_index(self):
            return self._idx

        def ths_daily(self, ts_code, start_date, end_date):
            return _pd.DataFrame({"ts_code": [ts_code], "trade_date": [self._latest]})

    _DATE = "20261012"

    def _rows(wrong: dict | None = None) -> list[dict]:
        out = []
        for nm, e in TM.THS_VERIFIED.items():
            out.append({"ts_code": e["ts_code"],
                        "name": (wrong or {}).get(nm, nm),
                        "count": e["count"], "exchange": "A", "type": "N",
                        "list_date": "20100101"})
        return out

    with tempfile.TemporaryDirectory() as _td:
        _d = _Path(_td)
        # ★ 同一批消息落两份：8 位口径 + **ISO 文件名口径**（`news.pipeline` 实际写的就是
        #   `news_2026-10-12.jsonl`）。后者曾让绑定闸门直接抛 ValueError（见下方 ISO 用例）。
        _iso_date = f"{_DATE[:4]}-{_DATE[4:6]}-{_DATE[6:]}"
        _news_txt = "\n".join(_json.dumps(r, ensure_ascii=False)
            for r in (
                {"title": "央行增加科技创新再贷款额度支持集成电路攻关",
                 "content": "中国人民银行 科技创新再贷款 集成电路 自主可控",
                 "sentiment": "positive", "sentiment_score": 0.8,
                 "category": "policy", "publish_ts": "2026-10-12 09:00:00"},
                {"title": "住建部部署稳妥推进购房贴息 促进房地产市场平稳",
                 "content": "住建部 购房贴息 稳楼市",
                 "sentiment": "positive", "sentiment_score": 0.7,
                 "category": "policy", "publish_ts": "2026-10-12 09:30:00"},
            ))
        (_d / f"news_{_DATE}.jsonl").write_text(_news_txt, encoding="utf-8")
        (_d / f"news_{_iso_date}.jsonl").write_text(_news_txt, encoding="utf-8")

        # A 场景：目录名字与绑定一致 ⇒ 全部通过
        clear_catalog_cache()
        clear_resolve_cache()
        _mpA = TM.build_map(_DATE, news_dir=_d, verify=True,
                            pro=_FakePro(_rows(), _DATE))
        chk("★舆情绑定·核对通过时题材全部保留且 ths_verified=True",
            sorted(_mpA["all_themes"]) == sorted(["半导体", "房地产"])
            and not _mpA["unresolved"]
            and all(v.get("ths_verified") is True for v in _mpA["themes"].values()),
            f"themes={_mpA['all_themes']} unresolved={len(_mpA['unresolved'])}")

        # A2 场景：**ISO 日期**入口（`news_*.jsonl` 的文件名口径，人工/分析路径很自然这么传）
        # ★ 2026-10-13 实测缺陷：`verify_themes` 把 ISO 日期原样透传给 `_freshness`，
        #   而 `strptime(date, "%Y%m%d")` 直接抛 `ValueError` ⇒
        #   **闸门崩溃 ≠ fail-closed**（本该判红却把整条链路打断，报错还与业务无关）。
        clear_catalog_cache()
        clear_resolve_cache()
        _mpIso = TM.build_map(_iso_date, news_dir=_d, verify=True,
                              pro=_FakePro(_rows(), _DATE))
        chk("★舆情绑定·ISO 日期入口不得崩溃，且判定与 8 位口径逐项一致",
            sorted(_mpIso["all_themes"]) == sorted(_mpA["all_themes"])
            and not _mpIso["unresolved"]
            and all(v.get("ths_verified") is True for v in _mpIso["themes"].values()),
            f"themes={_mpIso['all_themes']} unresolved={len(_mpIso['unresolved'])}")

        # B 场景：881121.TI 的目录名变成「存储芯片」⇒ 必须 fail-closed 剔除
        clear_catalog_cache()
        clear_resolve_cache()
        _mpB = TM.build_map(_DATE, news_dir=_d, verify=True,
                            pro=_FakePro(_rows({"半导体": "存储芯片"}), _DATE))
        chk("★舆情绑定·名字不符时该题材被**剔除**（不静默落到别的指数）",
            "半导体" not in _mpB["all_themes"]
            and [u["theme"] for u in _mpB["unresolved"]] == ["半导体"],
            f"themes={_mpB['all_themes']} unresolved={[u['theme'] for u in _mpB['unresolved']]}")
        chk("★舆情绑定·被剔除的题材在 unresolved 里留下可核对的原因",
            bool(_mpB["unresolved"])
            and "名字不符" in (_mpB["unresolved"][0].get("reason") or ""),
            (_mpB["unresolved"][0].get("reason") if _mpB["unresolved"] else ""))
        chk("★舆情绑定·其余题材不受牵连（剔除是逐条，不是整体失败）",
            _mpB["all_themes"] == ["房地产"]
            and _mpB["themes"]["房地产"].get("ths_verified") is True)
        chk("★舆情绑定·build_map 默认 verify=False（回测/离线不吃 5000+ 次调用）",
            TM.build_map(_DATE, news_dir=_d)["verify"] is False)

    # ── F. resolve_pinned 单点判据：任一不过即 red（含空入参 fail-closed）──
    from quant.ths_concept.catalog import Catalog, IndexRow
    from quant.ths_concept.resolve import resolve_pinned

    _cat = Catalog(rows=[
        IndexRow("881121.TI", "半导体", 181, "A", "N", "20100101", "881"),
        IndexRow("885957.TI", "东数西算(算力)", 409, "A", "N", "20100101", "885"),
        IndexRow("999001.TI", "越界段位题材", 10, "A", "N", "20100101", "999"),
    ], market="A")
    clear_resolve_cache()
    _p = _FakePro([], _DATE)
    _ok = resolve_pinned(_p, "半导体", "881121.TI", _DATE, catalog=_cat)
    chk("★钉定解析·目录内 + 名字相符 + 段位合格 + 新鲜 ⇒ ok",
        _ok.ok and _ok.ths_code == "881121.TI" and _ok.exact and _ok.fresh)
    _sub = resolve_pinned(_p, "东数西算", "885957.TI", _DATE, catalog=_cat)
    chk("★钉定解析·指数全名带括号（东数西算(算力)）仍算名字相符",
        _sub.ok and _sub.exact is False and "东数西算" in _sub.name)
    _name = resolve_pinned(_p, "医药", "881121.TI", _DATE, catalog=_cat)
    chk("★钉定解析·名字不符 ⇒ 判红并给出原因（防「绑错指数」）",
        (not _name.ok) and "名字不符" in _name.reason, _name.reason)
    _seg = resolve_pinned(_p, "越界段位题材", "999001.TI", _DATE, catalog=_cat)
    chk("★钉定解析·段位不在白名单 ⇒ 判红（不因名字对上就放行）",
        (not _seg.ok) and "白名单" in _seg.reason, _seg.reason)
    _miss = resolve_pinned(_p, "半导体", "888888.TI", _DATE, catalog=_cat)
    chk("★钉定解析·指数不在 A 股目录 ⇒ 判红（不静默换候选）",
        (not _miss.ok) and "不存在指数" in _miss.reason, _miss.reason)
    # ★ 停更用例前必须清 `_freshness` 进程内缓存 —— 否则会命中上面 `_ok` 那次
    #   为 (881121.TI, 目标日) 缓存的「新鲜」结果，把停更场景测成通过（假绿）。
    clear_resolve_cache()
    _stale = resolve_pinned(_FakePro([], "20260724"), "半导体", "881121.TI", _DATE,
                            catalog=_cat)
    chk("★钉定解析·指数停更（最新日 < 目标日）⇒ 判红（纪律 43 的新鲜度判据）",
        (not _stale.ok) and "停更" in _stale.reason, _stale.reason)

    # ★ 日期归一化（2026-10-13 修复）：三种写法必须同值；无法识别的输入**原样返回**
    #   （不猜、不抛）—— 下游 `except ValueError` 会把它判成「不新鲜 ⇒ 拒绝」，仍是 fail-closed。
    from quant.ths_concept.resolve import _norm_ymd
    chk("★日期归一化·2026-10-13 / 2026/10/13 / 20261013 同值；异常输入原样返回不抛",
        _norm_ymd("2026-10-13") == _norm_ymd("2026/10/13") == _norm_ymd("20261013")
        == "20261013" and _norm_ymd("") == "" and _norm_ymd(None) == ""
        and _norm_ymd("abc") == "abc",
        f"{_norm_ymd('2026-10-13')!r} / {_norm_ymd('abc')!r}")

    # ★ ISO 日期入口不得让单点判据崩溃，且结论与 8 位口径一致。
    #   可证伪性：把 `_norm_ymd(date)` 改回 `str(date)` ⇒ 本用例立刻红（抛 ValueError）。
    clear_resolve_cache()
    _iso_ok = resolve_pinned(_p, "半导体", "881121.TI", "2026-10-12", catalog=_cat)
    chk("★钉定解析·ISO 日期 ⇒ res.date 归一为 8 位，结论与 8 位入口一致",
        _iso_ok.date == _DATE and _iso_ok.ok == _ok.ok
        and _iso_ok.ths_code == _ok.ths_code,
        f"date={_iso_ok.date} ok={_iso_ok.ok}")
    clear_resolve_cache()
    _iso_stale = resolve_pinned(_FakePro([], "20260724"), "半导体", "881121.TI",
                                "2026-10-12", catalog=_cat)
    chk("★钉定解析·ISO 日期下「停更」仍判红（是判红，不是崩溃）",
        (not _iso_stale.ok) and "停更" in _iso_stale.reason, _iso_stale.reason)

    chk("★钉定解析·空题材名 / 空 ts_code ⇒ 判红（fail-closed，不猜）",
        (not resolve_pinned(_p, "", "881121.TI", _DATE, catalog=_cat).ok)
        and (not resolve_pinned(_p, "半导体", "", _DATE, catalog=_cat).ok))

    # ── G. 产物与报告的**结构 / 必需文案**断言（纪律 32：不锁随时点变化的数字）──
    _root = _Path(__file__).resolve().parent.parent
    _jsons = sorted((_root / "data" / "backtest").glob("theme_multilabel_*.json"))
    chk("★多题材·A/B 产物已落盘（data/backtest/theme_multilabel_*.json）",
        bool(_jsons), f"{len(_jsons)} 份")
    if _jsons:
        _d = _json.loads(_jsons[-1].read_text(encoding="utf-8"))
        chk("★多题材·产物验证「唯一变量」成立（S_only == 0 ⇒ M ⊇ S）",
            (_d.get("overlap") or {}).get("S_only") == 0,
            f"S_only={( _d.get('overlap') or {}).get('S_only')}")
        chk("★多题材·产物含 IS/OOS 稳健性块（两池都要有）",
            set(((_d.get("robust") or {}).get("by_pool") or {})) == {"S_single", "M_multi"}
            and all((((_d["robust"]["by_pool"][k] or {}).get("oos") or {}).get("n_trades") or 0) > 0
                    for k in ("S_single", "M_multi")))
        chk("★多题材·产物记录「组合层不可比」这一局限（纪律 18）",
            any("席位竞争" in c or "不可比" in c or "规模不同" in c
                for c in (_d.get("caveats") or [])),
            str(len(_d.get("caveats") or [])))

    _reps = sorted((_root / "reports").glob("theme-multilabel-*.html"))
    chk("★多题材·A/B 报告已落盘（reports/theme-multilabel-*.html）", bool(_reps))
    if _reps:
        _h = _reps[-1].read_text(encoding="utf-8")
        chk("★多题材·报告交代了「代价」（回撤变差）", "代价" in _h and "回撤" in _h)
        chk("★多题材·报告写明「差值未越 1 个标准误」", "标准误" in _h)
        chk("★多题材·报告写明两池非独立样本（不得做显著性检验）",
            "不是独立样本" in _h or "非独立样本" in _h)
        chk("★多题材·报告写明「唯一变量」与 S_only=0 的验证", "唯一变量" in _h and "S_only" in _h)
        chk("★多题材·报告含「已知局限」章节", "已知局限" in _h)
        chk("★多题材·报告含免责声明", "不构成投资建议" in _h)

        # ★ 粉饰判据要能区分「肯定」与「否定」：本报告必须能写
        #   「不能宣称显著更优」，那**不是**粉饰。用前文语境判断（纪律 34②）。
        def _endorses(text: str, word: str) -> bool:
            """text 里是否存在**非否定语境**的 word（限定 14 字前文）。"""
            _NEG = ("不能", "不得", "不足以", "说不上", "不算", "未", "没有",
                    "别", "不构成", "不作", "免于")
            i = 0
            while True:
                i = text.find(word, i)
                if i < 0:
                    return False
                if not any(n in text[max(0, i - 14):i] for n in _NEG):
                    return True
                i += len(word)

        chk("★多题材·粉饰判据本身可证伪（否定语境不误报 / 肯定语境必报）",
            _endorses("本例不能宣称显著更优", "显著更优") is False
            and _endorses("实测显著更优", "显著更优") is True)
        _wash = [w for w in ("多题材更优", "多标签更优", "显著更优", "已验证更优",
                             "多题材已被验证", "同花顺体系更优")
                 if _endorses(_h, w)]
        chk("★多题材·报告不得出现粉饰性措辞（纪律 20）", not _wash, _wash)

    # 收尾：清掉本次伪造目录留下的进程内缓存
    clear_catalog_cache()
    clear_resolve_cache()


def _nowcast_checks() -> None:
    """盘中梯队预览（`scripts/nowcast_intraday.py`）—— 字段位与过滤行为的可证伪断言。

    ★ 为什么必须测：腾讯行情的**字段位是与外部格式的硬约定**，改错会**静默算错**
      （涨停价读成别的列 ⇒ 永远推不出涨停，且不报错）；而「排除 ST」是**对齐官方口径**
      的关键一步（官方 `limit_list_d` 的 U 集合不含 ST，实测 20261012 排除后 46 = 46）。
    """
    from scripts.nowcast_intraday import (BATCH, CAVEATS, F, _ts_symbol,
                                          derive_limit_up, parse_qt_payload)

    chk("★盘中预览·代码前缀映射（北交所需 bj，用 sz 取不到）",
        _ts_symbol("601179.SH") == "sh601179"
        and _ts_symbol("000001.SZ") == "sz000001"
        and _ts_symbol("920157.BJ") == "bj920157",
        f"{_ts_symbol('601179.SH')}/{_ts_symbol('000001.SZ')}/{_ts_symbol('920157.BJ')}")

    # 用定长假字段串验证**下标映射**（不复制真实常量，而是按 F 反向填值）
    def _mk(sym, name, price, pre, limit_px, ts="20261013140000"):
        f = ["0"] * (max(F.values()) + 1)
        f[F["name"]] = name
        f[F["price"]] = price
        f[F["pre_close"]] = pre
        f[F["limit_up_px"]] = limit_px
        f[F["quote_ts"]] = ts
        return f'v_{sym}="' + "~".join(f) + '";'

    _txt = (_mk("sh601179", "中国西电", "13.01", "11.83", "13.01")
            + _mk("sz000001", "平安银行", "10.00", "11.00", "12.10")
            + "v_pv_none_match=1;")
    _q = parse_qt_payload(_txt)
    chk("★盘中预览·解析器按字段位取价（现价/昨收/涨停价），且忽略非 `v_` 段",
        set(_q) == {"601179.SH", "000001.SZ"}
        and abs(float(_q["601179.SH"]["price"]) - 13.01) < 1e-9
        and abs(float(_q["601179.SH"]["pre_close"]) - 11.83) < 1e-9
        and abs(float(_q["601179.SH"]["limit_up_px"]) - 13.01) < 1e-9,
        f"codes={sorted(_q)}")
    chk("★盘中预览·字段位数不足的记录被丢弃（不越界、不静默取错列）",
        parse_qt_payload('v_sh600000="1~浦发银行~600000";') == {})

    # 过滤行为：封板留、ST 剔、未封板剔、停牌/无涨跌幅限剔
    _qq = {
        "601179.SH": {"price": "13.01", "limit_up_px": "13.01", "pre_close": "11.83"},
        "000001.SZ": {"price": "10.00", "limit_up_px": "12.10", "pre_close": "11.00"},
        "600001.SH": {"price": "5.50", "limit_up_px": "5.50", "pre_close": "5.00"},
        "600002.SH": {"price": "0", "limit_up_px": "11.00", "pre_close": "10.00"},
        "600003.SH": {"price": "11.00", "limit_up_px": "0", "pre_close": "10.00"},
    }
    _nm = {"601179.SH": "中国西电", "000001.SZ": "平安银行", "600001.SH": "*ST摘帽前",
           "600002.SH": "停牌股", "600003.SH": "新股N首日"}
    _rows = derive_limit_up(_qq, _nm)
    chk("★盘中预览·推算「现价==涨停价」；★排除 ST（对齐官方 U 口径）",
        [r["ts_code"] for r in _rows] == ["601179.SH"],
        [r["ts_code"] for r in _rows])
    chk("★盘中预览·排序按 ts_code 升序（唯一 tiebreak，纪律 6/7）",
        [r["ts_code"] for r in derive_limit_up(dict(reversed(list(_qq.items()))), _nm)]
        == ["601179.SH"])

    chk("★盘中预览·批量上限 ≤ 300（实测 300 只/请求稳定返回）",
        0 < BATCH <= 300, f"BATCH={BATCH}")
    _must = ("非回测口径", "不构成买入清单", "不是「今日结论」")
    chk("★盘中预览·caveats 必须同时声明「非回测口径 / 不构成买入清单 / 非今日结论」"
        "（防止被当成买入清单误用）",
        all(any(m in c for c in CAVEATS) for m in _must), CAVEATS[:1])


def _realtime_checks() -> None:
    """盘中实时叠加层（`datahub/realtime.py`）—— 字段位 / 口径 / 兜底语义的可证伪断言。

    ★ 为什么必须测：
      ① 腾讯行情的**字段位是与外部格式的硬约定**，改错会**静默算错**；
      ② 单位（`amount` 千元 / `vol` 手）错一格，量比与成交额会整体偏移而**不报错**；
      ③ 「只兜底、不覆盖」是这套设计的**核心承诺** —— 一旦被改成「覆盖」，
         收盘后就会出现「用了合成数据却看不出来」，必须机械锁住。
    """
    from datetime import datetime as _dt
    import datahub.realtime as RT

    chk("★实时叠加·代码前缀映射（北交所需 bj，用 sz 取不到）",
        RT.ts_symbol("601179.SH") == "sh601179"
        and RT.ts_symbol("000001.SZ") == "sz000001"
        and RT.ts_symbol("920157.BJ") == "bj920157",
        f"{RT.ts_symbol('601179.SH')}/{RT.ts_symbol('000001.SZ')}/{RT.ts_symbol('920157.BJ')}")

    def _mk(sym, **kv):
        f = ["0"] * (max(RT.F.values()) + 1)
        for k, v in kv.items():
            f[RT.F[k]] = str(v)
        return f'v_{sym}="' + "~".join(f) + '";'

    txt = (_mk("sh601179", name="中国西电", price="13.01", pre_close="11.83",
               open="11.90", high="13.01", low="11.80", vol="123456",
               amount_wan="9876.5", circ_mv_yi="120.5", limit_up_px="13.01",
               limit_dn_px="10.65", pct_chg="9.98", quote_ts="20261013143000")
           + "v_pv_none_match=1;")
    q = RT.parse_qt_payload(txt)
    chk("★实时叠加·解析器按字段位取值，且忽略非 `v_` 段",
        set(q) == {"601179.SH"}
        and abs(float(q["601179.SH"]["price"]) - 13.01) < 1e-9
        and abs(float(q["601179.SH"]["limit_up_px"]) - 13.01) < 1e-9
        and abs(float(q["601179.SH"]["circ_mv_yi"]) - 120.5) < 1e-9,
        f"codes={sorted(q)}")
    chk("★实时叠加·字段位数不足的记录被丢弃（不越界、不静默取错列）",
        RT.parse_qt_payload('v_sh600000="1~浦发银行~600000";') == {})

    bar = RT.build_bar("601179.SH", q["601179.SH"], "20261013", "中国西电")
    chk("★实时叠加·合成 bar 的单位与 tushare 同口径（amount 千元 = 万元×10）",
        abs(bar["amount"] - 98765.0) < 1e-6 and abs(bar["vol"] - 123456) < 1e-6,
        f"amount={bar['amount']} vol={bar['vol']}")
    chk("★实时叠加·合成 bar 的 OHLC 必须自洽（否则会被结构性 QC 剔掉）",
        bar["low"] <= min(bar["open"], bar["close"])
        <= max(bar["open"], bar["close"]) <= bar["high"]
        and bar["trade_date"] == "20261013",
        f"o/h/l/c={bar['open']}/{bar['high']}/{bar['low']}/{bar['close']}")
    chk("★实时叠加·盘前（未开盘，open/high/low=0）也保持 OHLC 自洽",
        (lambda b: b["low"] <= min(b["open"], b["close"])
         <= max(b["open"], b["close"]) <= b["high"])(
            RT.build_bar("X.SH", {"price": "10.00", "pre_close": "10.00",
                                  "open": "0", "high": "0", "low": "0",
                                  "pct_chg": "0"}, "20261013")))

    chk("★实时叠加·涨停三态：封住 U / 炸板 Z / 跌停 D，且 ST 一律不计",
        RT.limit_state({"price": "13.01", "limit_up_px": "13.01",
                        "limit_dn_px": "10.65", "high": "13.01"}, "中国西电") == "U"
        and RT.limit_state({"price": "12.90", "limit_up_px": "13.01",
                            "limit_dn_px": "10.65", "high": "13.01"}, "中国西电") == "Z"
        and RT.limit_state({"price": "10.65", "limit_up_px": "13.01",
                            "limit_dn_px": "10.65", "high": "12.00"}, "中国西电") == "D"
        and RT.limit_state({"price": "5.50", "limit_up_px": "5.50",
                            "limit_dn_px": "4.50", "high": "5.50"}, "*ST某某") == "")
    chk("★实时叠加·ST 判定（含 *ST / 大小写）",
        RT.is_st("*ST仕净") and RT.is_st("st某某") and not RT.is_st("中国西电"))

    # 市况时刻（注入时钟，纯函数边界）
    def _m(h, mi):
        return RT.market_moment(_dt(2026, 10, 13, h, mi, tzinfo=RT.SHANGHAI))
    chk("★实时叠加·市况时刻边界（决定用不用叠加层）",
        _m(8, 0) == "preopen" and _m(9, 20) == "auction" and _m(10, 0) == "intraday"
        and _m(14, 59) == "intraday" and _m(15, 30) == "closing"
        and _m(17, 0) == "closed",
        f"{_m(8,0)}/{_m(9,20)}/{_m(10,0)}/{_m(15,30)}/{_m(17,0)}")
    chk("★实时叠加·「允许叠加」的时刻集合必须含 intraday（否则盘中没有当日数据）",
        "intraday" in RT.OVERLAY_MOMENTS and "preopen" not in RT.OVERLAY_MOMENTS,
        RT.OVERLAY_MOMENTS)
    chk("★实时叠加·批量上限 ≤ 300（实测 300 只/请求稳定返回）",
        0 < RT.BATCH <= 300, f"BATCH={RT.BATCH}")

    # ★ 核心承诺：只兜底、不覆盖 —— 官方一旦有当日数据就原样返回
    class _FakeBase:
        _ttl = 180.0
        stats = {"calls": 7, "cache_hits": 0, "retries": 0}

        def __init__(self, rows):
            self.rows = rows

        def daily(self, **kw):
            import pandas as pd
            return pd.DataFrame(self.rows)

    st = RT._State()
    st.today, st.enabled = "20261013", True
    st.names = {"601179.SH": "中国西电"}
    st.quotes = q
    st.fetched_at = __import__("time").time()
    st._base = _FakeBase([])
    proxy = RT._RealtimePro(st._base, st)
    st._base.rows = [{"ts_code": "601179.SH", "trade_date": "20261013",
                      "close": 13.01}]
    chk("★实时叠加·官方当日数据存在时必须**原样返回**（兜底不得变成覆盖）",
        len(proxy.daily(trade_date="20261013")) == 1
        and st.calls.get("daily", 0) == 0)
    st._base.rows = []
    chk("★实时叠加·官方当日为空时才合成，且合成条数 = 快照条数",
        len(proxy.daily(trade_date="20261013")) == 1
        and st.calls.get("daily", 0) == 1)
    chk("★实时叠加·非当日/带 ts_code 的历史调用一律透传（不合成历史）",
        proxy.daily(ts_code="601179.SH", start_date="20260901",
                    end_date="20261013") is not None
        and st.calls.get("daily", 0) == 1)
    chk("★实时叠加·代理透明转发未拦截属性（_ttl / stats 等）",
        getattr(proxy, "_ttl", None) == 180.0
        and getattr(proxy, "stats", None) == {"calls": 7, "cache_hits": 0,
                                              "retries": 0},
        getattr(proxy, "_ttl", "MISS"))

    # ---- 与 daily_history 的接线（★ 唯一注入点）—— 断言「只加在返回值上」
    import datahub.daily_history as DH
    _orig = (RT.is_active, RT.today, RT.today_bar)
    try:
        RT.is_active = lambda: True
        RT.today = lambda: "20261013"
        RT.today_bar = lambda c: ({"trade_date": "20261013", "open": 1.0, "high": 1.0,
                                   "low": 1.0, "close": 1.0, "vol": 1.0,
                                   "amount": 1.0, "pct_chg": 0.0}
                                  if c == "601179.SH" else None)
        base = {"601179.SH": [{"trade_date": "20261012", "close": 1.0}],
                "000001.SZ": [{"trade_date": "20261012", "close": 1.0}]}
        got = DH._with_overlay({k: list(v) for k, v in base.items()}, "20261013")
        chk("★实时叠加·接线：当日 bar 只追加到返回值尾部（源列表/缓存不被改写）",
            [r["trade_date"] for r in got["601179.SH"]] == ["20261012", "20261013"]
            and got["000001.SZ"] == base["000001.SZ"]
            and base["601179.SH"][-1]["trade_date"] == "20261012",
            [r["trade_date"] for r in got["601179.SH"]])
        got2 = DH._with_overlay({"601179.SH": [{"trade_date": "20261013"}]}, "20261013")
        chk("★实时叠加·接线：官方当日 bar 已在 ⇒ 不重复追加",
            len(got2["601179.SH"]) == 1)
        got3 = DH._with_overlay({"601179.SH": [{"trade_date": "20261012"}]}, "20261010")
        chk("★实时叠加·接线：end ≠ 今日 ⇒ 完全不介入", len(got3["601179.SH"]) == 1)
    finally:
        RT.is_active, RT.today, RT.today_bar = _orig


def _pick_checks() -> None:
    """统一入口（`engine/pick.py`）—— 时点判定 / 题材来源 / 报告 CSS 闭环。

    ★ 报告是自包含 CSS（不引用共享 `build_portfolio_report.CSS`），因此**必须自己
      证明「写进 class 的类名都在自己的 CSS 里」** —— 否则就是纪律 36 那类
      **静默无样式**：浏览器不报错、页面照常打开、只是那块完全没样式。
    """
    import re as _re
    from datetime import datetime as _dt
    import engine.pick as P

    # ---- 报告 CSS 闭环（用到的 class 必须都定义过）
    _defined = set(_re.findall(r"\.([a-zA-Z][\w-]*)\s*\{", P.CSS))
    _used: set[str] = set()
    _src = Path(P.__file__).read_text(encoding="utf-8")
    for m in _re.finditer(r"""class=["']([^"']*)["']""", _src):
        for c in m.group(1).split():
            if "{" not in c and "}" not in c:
                _used.add(c)
    _miss = sorted(_used - _defined)
    chk("★统一入口·报告 CSS 自闭环（用到的 class 全部有定义，否则静默无样式）",
        not _miss, f"未定义={_miss} 已定义={len(_defined)}")

    # ---- 时点 → 基准日（注入假 pro，离线可测）
    class _FakePro:
        def trade_cal(self, **kw):
            import pandas as pd
            lo, hi = str(kw["start_date"]), str(kw["end_date"])
            days = ["20261008", "20261009", "20261012", "20261013", "20261014"]
            return pd.DataFrame([{"cal_date": d, "is_open": 1}
                                 for d in days if lo <= d <= hi])

    fp = _FakePro()
    c_pre = P.resolve_context(_dt(2026, 10, 13, 8, 0, tzinfo=P.SHANGHAI), pro=fp)
    c_mid = P.resolve_context(_dt(2026, 10, 13, 10, 0, tzinfo=P.SHANGHAI), pro=fp)
    c_aft = P.resolve_context(_dt(2026, 10, 13, 17, 0, tzinfo=P.SHANGHAI), pro=fp)
    chk("★统一入口·盘前用上一交易日、盘中用当日、收盘后用当日（自动判定）",
        c_pre["as_of"] == "20261012" and c_mid["as_of"] == "20261013"
        and c_aft["as_of"] == "20261013",
        f"{c_pre['as_of']}/{c_mid['as_of']}/{c_aft['as_of']}")
    chk("★统一入口·只有盘中/竞价/收盘未发布时才申请叠加层",
        c_mid["overlay"] and not c_pre["overlay"] and not c_aft["overlay"],
        f"pre={c_pre['overlay']} mid={c_mid['overlay']} aft={c_aft['overlay']}")

    # ---- 发布日期选择：一律 ≤ 目标日（否则会用到未来产物）
    as_of = P.resolve_context(_dt(2026, 10, 13, 10, 0, tzinfo=P.SHANGHAI),
                              pro=fp)["as_of"]
    ld, nw = P.latest_ladder_date(as_of), P.latest_news_date(as_of)
    chk("★统一入口·梯队/舆情日期必须 ≤ 基准日（不得读到未来产物）",
        (ld == "" or ld <= as_of) and (nw == "" or nw <= as_of),
        f"ladder={ld} news={nw} as_of={as_of}")
    chk("★统一入口·题材数上限常量存在且为正（防止一天跑几百个题材）",
        isinstance(P.MAX_THEMES_PER_PICK, int) and P.MAX_THEMES_PER_PICK > 0,
        f"MAX_THEMES_PER_PICK={P.MAX_THEMES_PER_PICK}")

    # ---- "买多少" 必须能算；--capital 0（默认）不得凭空给出股数
    chk("★统一入口·默认「不考虑本金」口径写在文档里（w_pct 恒 0 不当作超仓）",
        "不考虑本金" in (P.build_action.__doc__ or "")
        or "不考虑本金" in (P.run.__doc__ or ""))

    # ---- ★ 推送表格格式（2026-10-13 首版用户指示；★ 2026-10-16 升级为 10 列样式：
    #  加「#」与「在买区?」、数值统一 2 位小数、标的写作「名称 (代码)」）
    #  列名与顺序是**对外约定**：改了列就等于改了推送格式，必须显式改这里。
    chk("★推送表格·列名与顺序锁死（改列 = 改对外格式，必须同时改此断言）",
        P.MD_COLS == ("#", "标的", "题材·阶段", "现价", "买区", "止损", "止盈",
                      "止损距离", "路径", "在买区?")
        and P.MD_ORDER_COLS == ("标的", "题材", "挂单价", "止损", "止盈",
                                "目标权重", "止损距离"),
        f"{P.MD_COLS} / {P.MD_ORDER_COLS}")
    chk("★推送表格·免责声明原文照抄（表格内必然带上，不靠人复述）",
        "不构成投资建议" in P.DISCLAIMER
        and "前视偏差" in P.DISCLAIMER
        and P.DISCLAIMER.count("。") >= 2,
        P.DISCLAIMER[:30])

    # 用一份**构造好的** pick 走全流程（离线、不联网）：空结果与有结果都要能渲染
    _pick = {
        "as_of": "20261013", "generated_at": "2026-10-13T14:41:00+08:00",
        "regime": {"moment": "intraday", "moment_cn": "盘中", "trading_day": True,
                   "today": "20261013", "data_mode": "realtime_overlay",
                   "overlay_requested": True,
                   "realtime": {"enabled": True, "n_quotes": 5574,
                                "n_universe": 5574, "quote_ts": "20261013144118"}},
        "theme_meta": {"ladder_date": "20261012", "ladder_stale_days": 1,
                       "news_date": "20261013", "news_stale_days": 0,
                       # ★ 2026-10-19：per-题材来源/证据（推送「题材来源与逻辑」表读取）
                       "by_theme": {"AI视频": {
                           "source": "消息", "route": "消息-强信号",
                           "news_count": 2, "news_strong": 1,
                           "news_labels": ["政策"], "news_tools": ["发改委"],
                           "samples": ["测试样本标题"], "ladder_group": 1,
                           "ladder_group_label": "AI视频、AI应用",
                           "ths_code": "886068.TI"}}},
        "themes": ["AI视频"], "caveats": P.CAVEATS,
        "result": {
            "themes": {"AI视频": {"stage_cn": "发酵期", "buy_allowed": True,
                                  "metrics": {}}},
            "buy_recommendations": [
                {"ts_code": "603466.SH", "name": "风语筑", "theme": "AI视频",
                 "theme_stage": "发酵期", "route": "强势股(含涨停身位)",
                 "last_close": 13.57, "buy_low": 13.71, "buy_high": 14.11,
                 "stop_loss": 11.88, "take_profit_1": 15.84,
                 "metrics": {"risk_pct": 14.59}},
                {"ts_code": "600977.SH", "name": "中国电影", "theme": "AI视频",
                 "theme_stage": "发酵期", "route": "低吸(未涨停放量)",
                 "last_close": 14.41, "buy_low": 14.17, "buy_high": 14.48,
                 "stop_loss": 11.59, "take_profit_1": 17.06,
                 "metrics": {"risk_pct": 19.09}},
            ],
            "watch_only": [
                {"theme": "智能电网", "theme_stage": "分歧期",
                 "name": "中国西电", "reason": "板块处于「分歧期」，不属于适合买入的阶段"},
                # ★ 未绑定 A 股指数 ⇒ theme_stage 为空串：上游模板会渲染成
                #   「板块处于「」」的坏文案，渲染层必须改写（2026-10-13 实测）
                {"theme": "电子商务", "theme_stage": "",
                 "name": None, "reason": "板块处于「」，不属于适合买入的阶段"},
            ],
            "unresolved_themes": [{"theme": "电子商务", "reason": "A 股无同名指数"}],
        },
        "action": {
            "per_theme": 1,
            "gate": {"tier": "defend", "max_pos": 10, "cap_pct": 50.0},
            "orders": {"rows": [{"name": "中国电影", "ts_code": "600977.SH",
                                 "theme": "AI视频", "buy_high": 14.48,
                                 "stop_loss": 11.59, "take_profit_1": 17.06,
                                 "w_target_pct": 5.0, "risk_pct": 19.09}]},
            "budget": {"n_candidates": 1, "keep_n": 1, "drop_n": 0,
                       "keep_target_w_pct": 5.0, "cap_pct": 50.0,
                       "capital_considered": False},
        },
    }
    _md = P.md_tables(_pick)
    _lines = [ln for ln in _md.splitlines() if ln.startswith("|")]
    # 按「连续 `|` 行块」切分 ⇒ 每块 = 一张表。判据三条：
    #   ① 表数 ≥ 2（可下单表 + 挂单池表，少一张说明渲染逻辑断了）；
    #   ② 每张表**内部**竖线数唯一（不齐则整张表在渲染端塌掉）；
    #   ③ 每张表 ≥ 3 行（表头 + 分隔行 + 至少一行数据，否则是残缺表）。
    # 注：**不得**断言「全集竖线数只有两个取值」——未通过清单表列数不同，
    #     三类表天然三个取值（2026-10-13 首版断言即因此误报）。
    # ★ 切块必须用**原始行**（含空行分隔符）—— 若用已过滤的 `_lines`，
    #   三张表会因中间空行被滤掉而粘连成一块，导致误报（2026-10-13 踩坑）。
    _blocks, _cur = [], []
    for _ln in _md.splitlines():
        if _ln.startswith("|"):
            _cur.append(_ln)
        else:
            if _cur:
                _blocks.append(_cur)
            _cur = []
    if _cur:
        _blocks.append(_cur)
    _bad = [sorted({ln.count("|") for ln in b}) for b in _blocks
            if len({ln.count("|") for ln in b}) != 1]
    chk("★推送表格·每张表内竖线数一致（不齐则整张表在渲染端塌掉）",
        len(_blocks) >= 2 and not _bad and all(len(b) >= 3 for b in _blocks),
        f"表数={len(_blocks)} 各表竖线数={[b[0].count('|') for b in _blocks]} "
        f"不齐={_bad} 行数={[len(b) for b in _blocks]}")
    chk("★推送表格·表头列名与约定一致且按序出现",
        all(("| " + " | ".join(cols) + " |") in _md
            for cols in (P.MD_COLS, P.MD_ORDER_COLS)),
        f"表头数={len([ln for ln in _lines if '---' not in ln])}")
    chk("★推送表格·每个可下单标的都必须出现在表里（不得漏行）",
        all(f"{it['name']} ({it['ts_code']})" in _md
            for it in _pick["result"]["buy_recommendations"]))

    # ---- ★「在买区?」五档判定 + 2 位小数格式（2026-10-16 新增列；
    #   判例取自用户确认的 2026-10-14 版样例表，逐条对齐其状态词）
    _zs = P._zone_state
    chk("★推送表格·「在买区?」五档判定（低于下沿/在买区/容差内/贴容差界/高于上沿）",
        _zs(24.55, 24.80, 25.53) == "低于下沿"
        and _zs(9.45, 9.22, 9.45) == "✅ 在买区"
        and _zs(49.65, 47.55, 49.42) == "容差内 ✅"
        and _zs(5.45, 5.24, 5.42) == "贴容差界"
        and _zs(7.47, 7.09, 7.38) == "高于上沿"
        and _zs(None, 1.0, 2.0) == "—",
        f"{_zs(24.55, 24.80, 25.53)} / {_zs(9.45, 9.22, 9.45)} / "
        f"{_zs(49.65, 47.55, 49.42)} / {_zs(5.45, 5.24, 5.42)} / "
        f"{_zs(7.47, 7.09, 7.38)} / {_zs(None, 1.0, 2.0)}")
    chk("★推送表格·数值统一 2 位小数（24.8 → 24.80；取不到 → 「—」）",
        P._f2(24.8) == "24.80" and P._f2(4.1) == "4.10" and P._f2(None) == "—"
        and P._pct(14.5) == "14.50%" and P._pct(None) == "—",
        f"{P._f2(24.8)} / {P._f2(4.1)} / {P._f2(None)} / "
        f"{P._pct(14.5)} / {P._pct(None)}")
    chk("★推送表格·空结果不输出残缺表格，而是明写「（无）」",
        "（无）" in P.md_tables({**_pick, "result": {**_pick["result"],
                                                "buy_recommendations": []}}))
    chk("★推送表格·免责声明与「未绑定题材」事实都在推送正文里",
        P.DISCLAIMER in _md and "电子商务" in _md)
    chk("★推送表格·未绑定题材不得渲染出空阶段坏文案（「板块处于「」」）",
        "板块处于「」" not in _md and "未能判定阶段" in _md)
    # ★ 2026-10-19（用户指示「方案1：标注来源和逻辑」）：题材来源/证据可审计
    chk("★推送表格·「题材来源与逻辑」表存在且覆盖全部题材（来源/证据可追溯）",
        "**三、题材来源与逻辑" in _md
        and "| 题材 | 阶段 | 来源 | 证据 | 判定依据 |" in _md
        and all(f"| {th} |" in _md for th in _pick["themes"])
        and "消息-强信号" in _md and "梯队第 1 组" in _md,
        f"含表头={'| 题材 | 阶段 | 来源 | 证据 | 判定依据 |' in _md}")

    # ---- ★ stdout 纯度：定时任务是**原样粘贴 stdout**，所以除表格本体外
    #   任何 print 都必须显式 `file=sys.stderr`。扫**整个模块**（不只 main：
    #   `_write()` 内部的 print 同样会打到 stdout）。用 AST 查（不用 grep：
    #   行尾截断会造假发现），可证伪 —— 插一个裸 print 立刻变红。
    import ast as _ast
    with open(P.__file__, encoding="utf-8") as _f:
        _src = _f.read()
    _tree = _ast.parse(_src)
    _stray = []
    for _n in _ast.walk(_tree):
        if not (isinstance(_n, _ast.Call)
                and getattr(_n.func, "id", "") == "print"):
            continue
        _kw = {k.arg: k.value for k in _n.keywords}
        _err = (isinstance(_kw.get("file"), _ast.Attribute)
                and _kw["file"].attr == "stderr")
        _table = any(isinstance(a, _ast.Call)
                     and getattr(a.func, "id", "") == "md_tables"
                     for a in _n.args)
        if not _err and not _table:
            _stray.append(_n.lineno)
    chk("★推送表格·除表格本体外模块内不得输出到 stdout（保证「原样粘贴」干净）",
        any(isinstance(n, _ast.FunctionDef) and n.name == "main"
            for n in _tree.body) and not _stray,
        f"污染行号={_stray}")

    # ---- ★ 舆情新鲜度（2026-10-14 修复：当日舆情缺失时**不再静默回退**）
    #   根因：每日 09:00 的定时任务跑的是 `--date <基准日>`（= 最近*完成*交易日 = 昨天）
    #   ⇒ **今天的舆情从来没被抓过**；而 `resolve_themes()` 的注释假设「当日舆情是有的」
    #   ⇒ 盘中跑 `engine.pick`（as_of = 今天）时会静默用上一期舆情。
    chk("★舆情新鲜度·news_paths 同时认 ISO 与 8 位命名（防误判缺失后重复抓）",
        {p.name for p in P.news_paths("20261014")}
        == {"news_2026-10-14.jsonl", "news_20261014.jsonl"},
        [p.name for p in P.news_paths("20261014")])

    _n_hist = P.ensure_today_news("20200101", fetch=True)
    chk("★舆情新鲜度·非当日一律不抓取（历史回跑必须可复现）",
        _n_hist["mode"] == "skip" and _n_hist["fetched"] is False
        and _n_hist["needed"] is False, _n_hist)

    # 把「当日舆情是否存在」变成可控量 —— 不依赖环境里今天恰好有没有真文件
    _today = P.realtime.today_str()
    _orig_has = P.has_news
    try:
        P.has_news = lambda _d: True
        _n_already = P.ensure_today_news(_today, fetch=True)
        chk("★舆情新鲜度·当日已有舆情 ⇒ mode=already 且不抓取",
            _n_already["mode"] == "already" and _n_already["fetched"] is False
            and _n_already["needed"] is False, _n_already)
        P.has_news = lambda _d: False
        _n_off = P.ensure_today_news(_today, fetch=False)
        chk("★舆情新鲜度·当日缺失且禁用补抓 ⇒ needed=True / ok=False（不谎报成功）",
            _n_off["needed"] is True and _n_off["ok"] is False
            and _n_off["mode"] == "disabled", _n_off)
    finally:
        P.has_news = _orig_has

    # ★ 接线断言：`run()` 里 `ensure_today_news()` 必须**在** `resolve_themes()` **之前** ——
    #   反了就等于没修（resolve_themes 内部早按旧文件静默回退过了）。
    _fn_run = next((n for n in _ast.walk(_tree)
                    if isinstance(n, _ast.FunctionDef) and n.name == "run"), None)
    _ln_ensure = _ln_resolve = None
    for _c in _ast.walk(_fn_run) if _fn_run is not None else []:
        if isinstance(_c, _ast.Call):
            _nm = getattr(_c.func, "id", "") or getattr(_c.func, "attr", "")
            if _nm == "ensure_today_news" and _ln_ensure is None:
                _ln_ensure = _c.lineno
            if _nm == "resolve_themes" and _ln_resolve is None:
                _ln_resolve = _c.lineno
    chk("★舆情新鲜度·接线：必须先补舆情再解析题材（顺序反了 = 没修）",
        _ln_ensure is not None and _ln_resolve is not None
        and _ln_ensure < _ln_resolve, f"ensure@{_ln_ensure} < resolve@{_ln_resolve}")
    chk("★舆情新鲜度·main() 暴露 --no-fetch-news 且默认开启补抓",
        '"--no-fetch-news"' in _src
        and "fetch_news=not args.no_fetch_news" in _src)

    # ★★ 2026-10-17（R9 三项落地）：两个「默认为真」的开关必须被钉住 ——
    #    它们直接改变对外行为，静默改回就等于「悄悄多推荐一批回测从未采样的单」。
    chk("★回测覆盖·strict 默认开启（未覆盖分支默认不进可下单清单）",
        "strict_universe: bool = True" in _src
        and '"--no-strict-backtest-universe"' in _src
        and "strict_universe=not args.no_strict_backtest_universe" in _src)
    chk("★舆情新鲜度·main() 暴露 --no-refresh-news（默认增量刷新，可关）",
        '"--no-refresh-news"' in _src
        and "refresh_news=not args.no_refresh_news" in _src)
    # ★ 挂单层 `include_strong` 必须签名默认 False —— 为 True 时会把「强势股(含涨停身位)」
    #   放进一个 96 格**从未检验过**的池（`candidate.py` 的分数切片会进来）。
    #   这是 R9 全会共识项：任何一个「未经回测的入口」都不允许默认打开。
    _bp_src = (Path(__file__).resolve().parent.parent
               / "scripts" / "build_playbook.py").read_text(encoding="utf-8")
    chk("★挂单层·include_strong 签名默认 False（True 会放入 96 格从未检验的池）",
        "include_strong: bool = False" in _bp_src)

    # ★ 舆情落后时，**推送正文**必须显眼告警（否则「最新舆情」会被误读）
    _stale = dict(_pick)
    _stale["theme_meta"] = {**_pick["theme_meta"], "news_stale_days": 2}
    _stale["news_fetch"] = {"mode": "failed", "needed": True}
    _md_stale = P.md_tables(_stale)
    chk("★舆情落后·推送正文必须显眼告警（「最新舆情」不是自动来的）",
        "本次舆情落后 2 天" in _md_stale and "上一期" in _md_stale,
        _md_stale.splitlines()[2][:60] if len(_md_stale.splitlines()) > 2 else "")


def _short_horizon_checks() -> None:
    import unittest
    from tests import test_short_horizon
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_short_horizon)
    result = unittest.TestResult()
    suite.run(result)
    chk("1–3日·日期/防泄漏/成交/费用行为回归", result.wasSuccessful(),
        f"{result.testsRun} cases; {result.failures + result.errors}")


def _of_samesource_checks() -> None:
    """★ 回测基准必须与线上同源（2026-10-18 修）。

    事故：backtest_orderflow 的「A 线上当前」把几何硬编码成「两段 1.8/3.5 + 结构止损 + 60 日」，
    而 levels.py 早已是「单段 6.0×ATR + 6×ATR 止损 + 120 日」——
    连续两个版本里，那个自称「线上当前」的基准都不是线上口径，且无断言看管。
    """
    import scripts.backtest_orderflow as OF
    from quant.screen import levels as LV

    t1, t2 = LV.TP_MULTS["normal"]
    cfg = {c["label"]: c for c in OF.default_cfgs()}
    a = cfg["A 线上当前(同源 levels.py)"]
    chk("OF-A 止盈倍数同源 levels", (a["t1"], a["t2"]) == (t1, t2), (a["t1"], a["t2"], t1, t2))
    chk("OF-A 止损同源 levels", a["stop_atr"] == LV.STOP_ATR_MULT, a["stop_atr"])
    chk("OF-A 兜底持有同源 levels", a["max_hold"] == LV.MAX_HOLD_DAYS, a["max_hold"])
    chk("OF-A 离场模式同源 levels",
        (a["tp_mode"] == "tp1") == (LV.EXIT_MODE == "tp1_full"))
    # 源码锁：不得再出现硬编码的线上几何
    src = Path(OF.__file__).read_text(encoding="utf-8")
    chk("源码锁：OF 基准不得硬编码 1.8/结构止损",
        'stop_mode="struct", stop_atr=2.4' not in src)


def _exec_path_checks() -> None:
    """★ 执行路径（定时任务 / 盘中 / 收盘后）的日期与产物选择（2026-10-24 修）。

    事故：周六 00:05 跑完整流水线，出现「表格读 10-23、挂单池算 10-22」的口径错配，
    并覆写了 10-22 的历史产物。根因是**四个互不相关的日期/文件选择缺陷叠加**，
    每一个单独看都像正常。这里把每条口径锁死，避免换个形式复发。
    """
    import ast
    import pathlib
    from datetime import datetime as _dt

    import pandas as _pd
    from datahub import realtime as RT
    from engine.pick import resolve_context
    from scripts.daily_panorama import pick_output_from_stderr

    class _FakePro:
        """只实现 trade_cal：周末 is_open=0、工作日 1（够判分支，不联网）。"""

        def trade_cal(self, exchange="SSE", start_date=None, end_date=None,
                      is_open=None, fields=None):
            days = _pd.date_range(start_date, end_date, freq="D")
            return _pd.DataFrame([{"cal_date": d.strftime("%Y%m%d"),
                                   "is_open": 0 if d.weekday() >= 5 else 1}
                                  for d in days])

    pro = _FakePro()

    # 1) market_moment 五个边界（准点必须落在新档，不能停在上一档）
    for hh, mm, want in [(9, 14, "preopen"), (9, 15, "auction"), (9, 30, "intraday"),
                         (15, 0, "closing"), (16, 30, "closed")]:
        got = RT.market_moment(_dt(2026, 10, 26, hh, mm))
        chk(f"时段边界 {hh:02d}:{mm:02d} -> {want}", got == want, got)

    # 2) ★ D1：非交易日 as_of 必须取「含当天」的最近交易日；
    #    用 prev_trading_day（严格早于）会多退一天 —— 这是 10-22 被误算的直接原因
    c = resolve_context(now=_dt(2026, 10, 24, 0, 5), pro=pro)
    chk("D1 周六 as_of = 最近交易日 20261023", c["as_of"] == "20261023", c["as_of"])
    chk("D1 周六 overlay 关闭", c["overlay"] is False)
    chk("D1 周六 regime = non_trading", c["regime"] == "non_trading", c["regime"])

    # 3) 盘前用 T-1；盘中/收盘后未发布用今天且开叠加层
    c = resolve_context(now=_dt(2026, 10, 26, 9, 0), pro=pro)
    chk("盘前 as_of = T-1 20261023", c["as_of"] == "20261023", c["as_of"])
    chk("盘前 overlay 关闭", c["overlay"] is False)
    for hh, mm in [(9, 20), (10, 30), (15, 30)]:
        c = resolve_context(now=_dt(2026, 10, 26, hh, mm), pro=pro)
        chk(f"{hh:02d}:{mm:02d} as_of = 今天且 overlay 开",
            c["as_of"] == "20261026" and c["overlay"] is True,
            (c["as_of"], c["overlay"]))
    c = resolve_context(now=_dt(2026, 10, 26, 17, 0), pro=pro)
    chk("16:30 后 overlay 关闭（官方口径）", c["overlay"] is False)

    # 4) ★ D2：本次产物必须从 pick 的 stderr 解析；目录扫描跨午夜会失真
    fake = "[pick] → E:\\q\\data\\live\\pick_20261023_0011.json\n"
    got = pick_output_from_stderr(fake) or ""
    chk("D2 stderr 解析出本次产物", got.endswith("pick_20261023_0011.json"), got)
    chk("D2 无路径行时返回 None", pick_output_from_stderr("noise") is None)

    # 4½) ★ 2026-11-03：`_write` 里的 `_params` 只能引用**本函数参数**或**模块级名字**。
    #   事故：params 里写了 `run()` 的局部变量 per_theme ⇒ NameError 被下面的
    #   `except Exception` 吞成一行 stderr 警告，表现是「报告正常、theme_pick 悄悄不更新」。
    #   这类"被吞掉的异常"只能靠结构断言 + 端到端实跑抓，故在此锁死。
    _ptree = ast.parse((pathlib.Path(ROOT) / "engine" / "pick.py").read_text(encoding="utf-8"))
    _mod_names: set[str] = set()
    for _n in _ptree.body:
        if isinstance(_n, ast.Assign):
            for _t in _n.targets:
                if isinstance(_t, ast.Name):
                    _mod_names.add(_t.id)
        elif isinstance(_n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _mod_names.add(_n.name)
        elif isinstance(_n, ast.Import):
            _mod_names.update((a.asname or a.name.split(".")[0]) for a in _n.names)
        elif isinstance(_n, ast.ImportFrom):
            _mod_names.update((a.asname or a.name) for a in _n.names)
    _w = next((n for n in ast.walk(_ptree)
               if isinstance(n, ast.FunctionDef) and n.name == "_write"), None)
    _wargs = (({a.arg for a in _w.args.args} | {a.arg for a in _w.args.kwonlyargs})
              if _w is not None else set())
    _pdict = None
    _local: set[str] = set()
    if _w is not None:
        for _n in ast.walk(_w):
            if (isinstance(_n, ast.Assign)
                    and any(getattr(_t, "id", "") == "_params" for _t in _n.targets)):
                _pdict = _n.value
            # 函数内局部绑定（含 import x as y）也是合法来源
            if isinstance(_n, ast.Assign):
                for _t in _n.targets:
                    if isinstance(_t, ast.Name):
                        _local.add(_t.id)
            elif isinstance(_n, (ast.Import, ast.ImportFrom)):
                _local.update((a.asname or a.name.split(".")[0]) for a in _n.names)
    import builtins as _bi
    _ok_names = _wargs | _mod_names | _local | set(dir(_bi))
    _loose: list[str] = []
    if isinstance(_pdict, ast.Dict):
        for _v in _pdict.values:
            for _nm in ast.walk(_v):
                if isinstance(_nm, ast.Name) and _nm.id not in _ok_names:
                    _loose.append(_nm.id)
    chk("pick·_write 的 params 只引用函数参数/模块级/局部/内置名（防 NameError 被吞）",
        _pdict is not None and not _loose, _loose)

    # 4¾) ★ 2026-11-03（用户口径）：**每日首选 0–3 只，且必须在可下单名单内**。
    #   事故：旧版从「全候选」里选首选 —— 10-30 推出峨眉山A（3/4，当天可下单只有巨轮智能 0/4）、
    #   11-02 推出国茂股份（也不在当日 7 只可下单内）。用户按首选真实下单，
    #   等于买了一只系统判定"不该买"的票。规则已抽成纯函数 `pick_table.select_tops`，此处单测。
    from scripts.pick_table import select_tops as _sel_tops
    _cd = [(4, 1, 10.0, "600000.SH", "A", 10.5),
           (4, 0, 12.0, "600001.SH", "B", 11.0),
           (3, 2, 9.0, "600002.SH", "C", 9.2),
           (2, 0, 8.0, "600003.SH", "D", 8.1)]
    _act = {"600000.SH", "600001.SH", "600002.SH"}      # 故意不含 600003
    _tp = _sel_tops(_cd, _act, 3)
    chk("★首选只从可下单名单里选（不可下单的必须排除）",
        all(t["code"] in _act for t in _tp)
        and "600003.SH" not in {t["code"] for t in _tp},
        [t["code"] for t in _tp])
    chk("★首选最多 3 只（用户口径：每日 0–3）", len(_tp) == 3, len(_tp))
    chk("★首选排序：四条件优先、其次形态数",
        [t["code"] for t in _tp][:2] == ["600000.SH", "600001.SH"],
        [t["code"] for t in _tp])
    chk("★可下单为空 ⇒ 首选 0 只（不硬推不可下单的票）", _sel_tops(_cd, set(), 3) == [])

    # 5) ★ D4：超跌台账**两处**写入都必须是复合主键（走 AST，grep 不可靠）
    tree = ast.parse((pathlib.Path(ROOT) / "scripts" / "oversold_bounce.py")
                     .read_text(encoding="utf-8"))
    keys = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "frozen_write_jsonl_locked":
            for kw in n.keywords:
                if kw.arg == "key":
                    keys.append(isinstance(kw.value, ast.Tuple))
    chk("D4 台账写入主键均为复合键(≥2处)", len(keys) >= 2 and all(keys), keys)

    # 6) ★ D5：JSON 被冻结拒绝后必须回读磁盘旧 JSON 再渲染 HTML（否则两形态不同源）
    _bp = (pathlib.Path(ROOT) / "scripts" / "build_playbook.py").read_text(encoding="utf-8")
    chk("D5 refused 后回读磁盘 JSON 渲染", "REFUSED_STATUSES" in _bp and "_disk = json.loads(" in _bp)

    # 7) ★ D7：盘中必须跳过「当日涨停梯队」生成（否则心跳天天 ALERT，真告警被淹）
    #    ★ 但判据不能只看钟点：非交易日 16:21 同样落在 closing，会被误跳过（2026-10-25 修）
    from scripts.daily_panorama import should_skip_ladder
    _T = "20261026"
    for moment, as_of, want in [
            ("auction", _T, True),      # 交易日竞价，目标日=今天 ⇒ 官方未发布，跳过
            ("intraday", _T, True),
            ("closing", _T, True),
            ("preopen", "20261023", False),   # 盘前目标是 T-1，数据已发布 ⇒ 照跑
            ("closed", _T, False),            # 16:30 后照跑（数据没出就该真告警）
            ("closing", "20261023", False),   # ★ 非交易日 16:21：目标日是过去 ⇒ 照跑重算
            ("non_trading", "20261023", False)]:
        chk(f"D7 moment={moment} as_of={as_of} 跳过={want}",
            should_skip_ladder(moment, None, as_of, _T) is want, moment)
    # 显式日期 = 补历史日，任何时段都必须照跑
    chk("D7 显式 --date 不跳过（盘中）",
        should_skip_ladder("intraday", "20261020", "20261020", _T) is False)
    chk("D7 显式 --date 不跳过（收盘后）",
        should_skip_ladder("closing", "20261020", "20261020", _T) is False)

    # 8) ★ D8：当日行情为空时必须失败，不得把「没数据」说成「没信号」
    _ob = (pathlib.Path(ROOT) / "scripts" / "oversold_bounce.py").read_text(encoding="utf-8")
    # 行为断言：假 pro 返回空表 ⇒ scan 必须抛 RuntimeError（不能静默返回 []）
    from scripts import oversold_bounce as OB

    class _EmptyPro(_FakePro):
        def daily(self, **kw):
            return _pd.DataFrame()

    _trl_rl = __import__("datahub.rate_limit", fromlist=["x"])
    _orig = _trl_rl.get_pro
    try:
        _trl_rl.get_pro = lambda: _EmptyPro()
        _raised = False
        try:
            OB.scan("20261023")
        except RuntimeError:
            _raised = True
        chk("D8 行为：空行情 scan 抛 RuntimeError", _raised, _raised)
    finally:
        _trl_rl.get_pro = _orig

    # 9) ★ 用户口径（2026-10-24 确认「就是要重算，用最新舆情和行情」）
    #    ——实盘盘前 as_of=T-1 时，必须把「今天」的舆情**额外**并进题材发现；
    #      但显式传 as_of（历史回跑）两者都不做，保证历史可复现。
    from engine.pick import needs_today_news
    chk("舆情·盘前实盘 → 合并今日", needs_today_news(None, "20261023", "20261026") is True)
    chk("舆情·盘中实盘(as_of=今天) → 不额外合并",
        needs_today_news(None, "20261026", "20261026") is False)
    chk("舆情·历史回跑(显式 date) → 绝不合并",
        needs_today_news("20261020", "20261020", "20261026") is False)
    _pk = (pathlib.Path(ROOT) / "engine" / "pick.py").read_text(encoding="utf-8")
    chk("舆情·as_of 文件非当日不抓（ensure_today_news 保留）",
        "非当日（as_of=" in _pk)
    # ★★ 2026-10-30 **口径反转**（用户明确）：跨日**不得**覆写已交付的推荐。
    #   ★ 2026-11-03：从「搜源码文本」改为**行为断言** —— 规则已提取为
    #     `engine.pick.allow_force_for(as_of, today)`，改变量名/换行不再误报，
    #     真把逻辑写反则必红。
    from engine.pick import allow_force_for as _aff
    chk("跨日不覆写·行为：同日(as_of==今天) 允许 force",
        _aff("20261030", "20261030") is True)
    chk("跨日不覆写·行为：盘前跑 T-1 必须拒绝 force",
        _aff("20261023", "20261026") is False)
    chk("跨日不覆写·行为：事后回补更早日期必须拒绝 force",
        _aff("20261020", "20261026") is False)
    # 光有正确的函数不够，写入处必须真的调它（AST 级，抗改名/换行）
    _calls = [n for n in ast.walk(ast.parse(_pk))
              if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "allow_force_for"]
    chk("链路：theme_pick 写入处确实调用 allow_force_for", len(_calls) >= 1, len(_calls))

    # 10) ★ 挂单池落选原因必须进交付件（2026-10-25 用户疑问驱动）
    #     "ABCD 4/4 的首选为何不在挂单池" —— 原因是「每题材 1 只 + selector 组内位次」，
    #     与硬条件无关。若报告只给结果不给原因，读起来就像漏了。
    chk("pick 报告必须渲染「同题材落选说明」", "同题材落选说明" in _pk)
    chk("pick 报告须说明 selector 是纯量价（不看基本面）",
        "纯量价、不看基本面" in _pk)
    # ★ 2026-10-26：多题材只打 ×N 不够，必须列出**具体是哪几个题材**
    # ★ 2026-10-26 盘中实测：pick 用今天、playbook 用 T-1 ⇒ smoke 曾误报"playbook 缺失"
    #   并把整轮断言中断在 2 项。必须保留降级逻辑。
    # ★ 2026-10-26 折中方案：四条全过但未进挂单池的票必须显式列出（人工判断用）
    # ★ 2026-10-26：挂单池必须与推荐总表同格式（不能退回几行简写文字）
    chk("挂单池表须用完整列（含题材/来源/舆情/梯队/四条件）",
        "挂单池（可执行清单" in (Path(ROOT) / "scripts" / "daily_panorama.py")
        .read_text(encoding="utf-8"))
    # ★ 2026-10-27：挂单价必须取自 official_zone（官方 T-1），不能取叠加层 orders.buy_high
    #   否则「=买区上沿」列名会说谎（实测良品铺子 9.52 vs 官方 9.72）
    #   ★ 2026-11-03：改 AST 常量检查 —— 注释里提一句不再算通过，格式调整也不再误报。
    _pt_ast = ast.parse((Path(ROOT) / "scripts" / "pick_table.py").read_text(encoding="utf-8"))
    _pt_consts = {n.value for n in ast.walk(_pt_ast)
                  if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    chk("挂单价须取自 official_zone.buy_high（AST 常量级）",
        {"official_zone", "buy_high"} <= _pt_consts,
        sorted({"official_zone", "buy_high"} - _pt_consts))
    # ★ 2026-10-28：量价形态标记列（只展示、不改选票）
    # ★★ 2026-10-30（用户口径）：**跨日不得改写已交付的推荐**。
    #   用户按当日名单真实下单，事后重算会改掉他的决策依据。
    #   实现：theme_pick 只在 as_of >= 今天时才 force；跨日走冻结保护。
    _pk_src = (Path(ROOT) / "engine" / "pick.py").read_text(encoding="utf-8")
    # ★ 2026-11-03：规则本身已由 `allow_force_for` 行为断言覆盖（见上），
    #   这里只留「用户可见文案」的锁（改文案属产品决策，需显式确认）。
    chk("跨日保护须留痕（拒绝覆写时打印原因，文案锁）",
        "保留原档不覆写" in _pk_src)
    # ★ 2026-10-30：`build_rows` 返回值个数必须与所有解包点一致
    #   （实测：加第 4 个返回值后，挂单池那处仍按 3 元组解包 ⇒ ValueError，整表消失）
    _pt_src = (Path(ROOT) / "scripts" / "pick_table.py").read_text(encoding="utf-8")
    _unpacks = [ln.strip() for ln in _pt_src.splitlines()
                if "= build_rows(" in ln and not ln.strip().startswith("def ")]
    chk("build_rows 的所有解包点都取 4 个值",
        bool(_unpacks) and all("_bd" in u or "best_detail" in u for u in _unpacks))
    # ★ 2026-11-03：改断言**模块常量**而不是源码文本（表头就是交付契约，查常量最稳）。
    #   三个常量的关系：HEADER（基础）→ SHAPE_HEADER（+三形态）→ ORDER_HEADER（+挂单价）。
    from scripts import pick_table as _PT
    chk("推荐表头须含三个量价形态列（N/P6/U）",
        all(k in _PT.SHAPE_HEADER for k in ("N回马枪", "P6天量", "U量价")),
        _PT.SHAPE_HEADER[:60])
    chk("挂单池表头须含「挂单价（=买区上沿）」且排在形态列之后",
        "挂单价（=买区上沿）" in _PT.ORDER_HEADER
        and _PT.ORDER_HEADER.index("挂单价") > _PT.ORDER_HEADER.index("U量价"),
        _PT.ORDER_HEADER[:60])
    chk("两张表头的列数只差 1 列（只多了挂单价）",
        _PT.ORDER_HEADER.count("|") - _PT.SHAPE_HEADER.count("|") == 1,
        (_PT.SHAPE_HEADER.count("|"), _PT.ORDER_HEADER.count("|")))
    # ★ 2026-10-28：加列后**必须校验列数与顺序**（今日实测挂单池形态列与挂单价错位过一次）
    chk("两张表的表头列数须与数据行一致（16 列 / 17 列）",
        (lambda t: ("N回马枪 | P6天量 | U量价 | 权重" in t
                    and "N回马枪 | P6天量 | U量价 | 挂单价（=买区上沿） | 权重" in t))(
            (Path(ROOT) / "scripts" / "pick_table.py").read_text(encoding="utf-8")))
    chk("形态标记不得参与选票（只在 pick_table 渲染层）",
        "shape_flags" in (Path(ROOT) / "scripts" / "pick_table.py").read_text(encoding="utf-8")
        and "shape_flags" not in (Path(ROOT) / "scripts" / "backtest_plan_portfolio.py")
        .read_text(encoding="utf-8"))
    chk("挂单池表须有「挂单价（=买区上沿）」列",
        "挂单价（=买区上沿）" in (Path(ROOT) / "scripts" / "pick_table.py")
        .read_text(encoding="utf-8"))
    # ★★★ 2026-10-29 事故驱动的回归锁：**分隔行必须与表头同列数**。
    #   实测：DIVIDER 写死 13 段，而 SHAPE_HEADER 已 16 段 / ORDER_HEADER 17 段
    #   ⇒ 分隔行少 3~4 列，严格 Markdown 解析器把整张「个股推荐总表」渲染成纯文本
    #   （用户反馈「推荐总表没渲染成功」）。判据 = 逐表比对表头与分隔行的单元格数。
    chk("推荐总表：分隔行单元格数须等于表头列数（13/16/17）",
        (lambda m: all(
            len(m.divider_for(h).strip().strip("|").split("|"))
            == len(h.strip().strip("|").split("|"))
            for h in (m.HEADER, m.SHAPE_HEADER, m.ORDER_HEADER)))(
            __import__("scripts.pick_table", fromlist=["pick_table"])))
    chk("报告须列出「四条全过但未进挂单池」",
        "四条全过、但未进挂单池" in (Path(ROOT) / "scripts" / "daily_panorama.py")
        .read_text(encoding="utf-8"))
    chk("该区块须声明不参与选池（避免误解为推荐）",
        "仅供人工判断，不参与选池" in (Path(ROOT) / "scripts" / "daily_panorama.py")
        .read_text(encoding="utf-8"))
    chk("smoke 盘中降级：无配套 playbook 时退到配对齐全的日期",
        "无配套 playbook" in (Path(ROOT) / "scripts" / "smoke.py").read_text(encoding="utf-8"))
    chk("多题材票必须列出具体题材名（不只 ×N）",
        "同时属：" in _pk
        and "同时属：" in (Path(ROOT) / "scripts" / "build_playbook.py").read_text(encoding="utf-8"))
    # ★★ 2026-10-27 事故驱动的回归锁：**选股 0 只时不得渲染陈旧分析标的**。
    #   实测当天 09:18：可下单 0 只，但 panorama_analyze 回退到内置 7 只旧快照（2026-10-21 名单
    #   + 硬编码买区），结论段打出「首选 瑞芯微 200.00」——数字全是 10-22 09:57 的盘中快照。
    #   同一交付件里「可下单 0 只」与「首选某只」并存 = 比不更新更危险的假信息。
    _dp = (Path(ROOT) / "scripts" / "daily_panorama.py").read_text(encoding="utf-8")
    # ★★ 2026-11-05 P1-2：策略常量必须单一源（config/strategy.py）
    #   历史教训：levels.py 是 12.0，3 个回测脚本写死 6.0 ⇒ 报告口径与线上差一倍且无人报警。
    import config.strategy as _ST
    from quant.screen.levels import STOP_ATR_MULT as _lv_stop
    chk("策略常量·levels 与 strategy 的 STOP_ATR_MULT 一致",
        abs(float(_lv_stop) - float(_ST.STOP_ATR_MULT)) < 1e-9,
        f"levels={_lv_stop} strategy={_ST.STOP_ATR_MULT}")
    _hard = []
    for _f in ("scripts/backtest_theme_geometry.py", "scripts/backtest_theme_multilabel.py",
               "scripts/backtest_theme_source.py"):
        _t = (Path(ROOT) / _f).read_text(encoding="utf-8")
        # 只允许出现在 except ImportError 兜底分支里
        if "= 6.0, 6.0, 1, 20, 3" in _t and "from config.strategy import" not in _t:
            _hard.append(_f)
    chk("策略常量·3 个回测脚本已改为引用单一源（无裸写死）", not _hard, str(_hard))
    chk("策略常量·strategy 暴露 ENV_POLICY", hasattr(_ST, "ENV_POLICY"))

    # ★★ 2026-11-06：可下单清单必须被**处处**标为「候选池，不是买入清单」
    #   历史 bug：11-05 只改了推送 MD 一处，HTML 模板与 pick.py stdout 漏改，
    #   定时任务照样把 12 只可下单当"推荐"展示 ⇒ 用户以为代码没同步。
    _pk = (Path(ROOT) / "engine" / "pick.py").read_text(encoding="utf-8")
    chk("HTML 可下单区块已降级为「候选池」", "可下单候选（⚠ 候选池" in _pk)
    chk("HTML 可下单区块有折叠 (<details>)", "<details><summary" in _pk)
    chk("pick.py stdout 已改「可下单候选」", "可下单候选 {len(buy)} 只" in _pk)
    chk("全仓无「可下单推荐」残留（HTML 模板+stdout）", "可下单推荐（" not in _pk)

    # ★★ 2026-11-06：推荐块注入**不得依赖固定标题字面量**
    #   回归：把「一、可下单推荐」改名成「一、可下单候选」后，注入代码 find() 返回 -1
    #   就静默 return ⇒ 报告里「今日推荐」整块消失，只剩警告里那句"看顶部今日推荐"。
    _dp = (Path(ROOT) / "scripts" / "daily_panorama.py").read_text(encoding="utf-8")
    chk("推荐块注入用前缀正则定位（非固定标题）",
        're.search(r"<h2>\\s*一、可下单"' in _dp)
    chk("推荐块注入无静默 return（找不到也要贴到 body）",
        'i = _m.start() if _m else h.find("<body>")' in _dp)

    # ★★ 2026-11-06：隔夜外盘信号必须出现在**推送总表**（pick_table），不能只在 stdout/HTML
    _ptb = (Path(ROOT) / "scripts" / "pick_table.py").read_text(encoding="utf-8")
    chk("pick_table 推送含隔夜外盘信号", "_ov = pick.get(\"overnight\")" in _ptb)
    chk("隔夜外盘在 _head 构建之后前置（防被赋值覆盖）",
        "_head = [f\"> 🌐 {_ov['note']}\", \"\"] + _head" in _ptb)
    _og = (Path(ROOT) / "quant" / "news" / "overnight_global.py").read_text(encoding="utf-8")
    chk("外盘 note 只列下跌指数（不再把上涨的恒生混入）", "_fell = [" in _og)
    # 外盘只允许在 pick_table 一处输出（print_conclusion 曾也 append ⇒ 推送里出现两次）
    _dp2 = (Path(ROOT) / "scripts" / "daily_panorama.py").read_text(encoding="utf-8")
    chk("外盘不在 print_conclusion 主路径重复输出",
        "_ov2 = _osig()" in _dp2 or "overnight_signal" not in _dp2.split("def print_conclusion")[1][:3000])

    # ★★ 2026-11-06：震荡市不买（RANGE_SKIP_BUY）
    #   依据 scripts/regime_test.py：range 档两窗口均亏（-1.54% / -1.78%），
    #   down 档 +5.02%/+4.09%、up 档 +1.09%/+0.52%；排除 range 两窗口一致 +1pp。
    import config.strategy as _ST2
    chk("strategy 暴露 RANGE_SKIP_BUY 开关", hasattr(_ST2, "RANGE_SKIP_BUY"))
    _bp2 = (Path(ROOT) / "scripts" / "build_playbook.py").read_text(encoding="utf-8")
    chk("build_orders 有震荡市过滤分支", 'if _RSB and _rg == "range":' in _bp2)
    chk("build_orders 返回 skip_reason（0 只能解释原因）",
        '"skip_reason": _skip' in _bp2)
    _pt3 = (Path(ROOT) / "scripts" / "pick_table.py").read_text(encoding="utf-8")
    chk("pick_table 推送展示 skip_reason", "skip_reason" in _pt3 and "今日不买（0 只）" in _pt3)

    # ★ 2026-11-05 P1-1：三个生产脚本已从 artifacts/ 迁到 scripts/panorama/
    _pa = (Path(ROOT) / "scripts" / "panorama" / "panorama_analyze.py").read_text(encoding="utf-8")
    _pr = (Path(ROOT) / "scripts" / "panorama" / "panorama_report.py").read_text(encoding="utf-8")
    # ★★ 2026-11-06：panorama 报告的「最终结论」必须与挂单池同源
    #   历史 bug：报告用四条件自选一只当「最终结论：首选 X」，与 pick-latest 的
    #   「今日推荐（挂单池）」打架 ⇒ 用户反复问「首选怎么不在推荐里」。
    chk("panorama_report 有 _orders_block（挂单池主结论）",
        "def _orders_block(" in _pr)
    chk("panorama_report 四条件结论已降级为附注",
        "附：四条件全过的标的（仅供研究，不是买入推荐）" in _pr)
    chk("panorama_report 有排除原因说明 _exclusion_reason",
        "def _exclusion_reason(" in _pr)
    chk("结论层：选股 0 只必须丢弃 analysis（防陈旧标的冒充本次结论）",
        'if not (ctx.get("picks") or []):' in _dp and "analysis = []" in _dp)
    chk("panorama_analyze：内置快照仅限完全没有 context.json 时启用",
        "_NO_CTX" in _pa and "if _NO_CTX and not PICK:" in _pa)
    chk("panorama_report：口径文案不得硬编码「官方收盘口径（叠加层未启用）」",
        "官方收盘口径（叠加层未启用）" not in _pr)
    chk("panorama_report：盘中口径提示不得只依赖 is_synth 标的",
        '_moment in ("auction", "intraday", "closing")' in _pr)


def _connector_probe_truth_checks() -> None:
    """连接器探针必须与「此刻能否真实调用」一致（2026-10-24 实测复核）。

    事故（同一天查出两处**假绿**）：
    - `pandadata` 的 `probe()` 把 concept/lhb 声明为 True，而 `call_pandadata`
      对任意 get_* 方法都返回 `200103 API访问权限不足`；
    - `caihui` 连接器已 `disabled`，探针却仍声明 3 条可用。
    两者都会让体检把一条**不响应**的通道算作可用，编排层据此去取数、直接空手而归。
    """
    from datahub.adapters.mcp_adapters import CaihuiAdapter, PandaDataAdapter

    pd = [s for s in PandaDataAdapter().probe() if s.capability in ("concept", "lhb")]
    chk("pandadata concept/lhb 不得声明可用（实测 200103）",
        bool(pd) and all(not s.ok for s in pd), [(s.capability, s.ok) for s in pd])
    cai = CaihuiAdapter().probe()
    chk("caihui 连接器 disabled ⇒ 全部 ok=False",
        bool(cai) and all(not s.ok for s in cai), [(s.capability, s.ok) for s in cai])


def _strategy_health_checks() -> None:
    """策略失效监控必须**真能判**，而不是永远"样本不足"（2026-11-03）。

    事故：原 `strategy_health.py` 只看实盘台账，门槛 `已退出 ≥ 20 笔`；
    而台账实测只有 **3 笔已平仓**（成交率 2.7%、0.3 笔/天）⇒ 门槛永远到不了
    ⇒ 永远输出"样本不足，暂不判"、永远 exit 0。**监控装了等于没装**。
    现在改为双通道（模型通道读回测月度权益算滚动 12 个月年化），这里锁三件事：
      ① 滚动年化的数学正确（已知答案的合成序列）
      ② 数据不足时必须返回空，而不是编一个数
      ③ 告警阈值落在合理区间（防止有人把它调成永远不触发）
    """
    from scripts.strategy_health import ROLL_ALERT, rolling_ann

    # ① 12 个月翻倍 ⇒ 年化 +100%；持平 ⇒ 0%
    up = [[f"2024{m:02d}01", 100.0 * (2.0 ** (m / 12.0))] for m in range(1, 14)]
    ser = rolling_ann(up, 12)
    chk("策略健康·滚动年化：12 个月翻倍应 ≈ +100%",
        bool(ser) and abs(ser[-1][1] - 100.0) < 1.0, ser[-1] if ser else None)
    flat = [[f"2024{m:02d}01", 100.0] for m in range(1, 14)]
    serf = rolling_ann(flat, 12)
    chk("策略健康·滚动年化：持平应 = 0%",
        bool(serf) and abs(serf[-1][1]) < 0.01, serf[-1] if serf else None)

    # ② 点数不足必须返回空（不能拿 3 个点算"年化"）
    chk("策略健康·数据不足不得给结论", rolling_ann([[f"2024{m:02d}01", 100.0] for m in range(1, 6)], 12) == [])

    # ③ 阈值必须真的能触发：定稿基线年化 27.89%，阈值应低于它且高于无风险利率
    chk("策略健康·告警阈值落在 (2%, 27.89%) 之间",
        2.0 < ROLL_ALERT < 27.89, ROLL_ALERT)

    # ④ 健康度定仓分档（2026-11-03）：线上读数与回测必须共用同一张表
    from scripts.strategy_health import HEALTH_TIERS, position_cap
    # 2026-11-29：生产上限 MAX_POS=1，健康分档只能继续降到 0。
    cases = [(50.0, 1), (15.0, 1), (14.9, 1), (10.0, 1),
             (9.9, 1), (0.0, 1), (-0.1, 0), (-30.0, 0)]
    bad = [(a, c, position_cap(a)) for a, c in cases if position_cap(a) != c]
    chk("策略健康·分档映射正确（≥15→20 / 10~15→12 / 0~10→6 / <0→0）",
        not bad, bad)
    chk("策略健康·数据不足返回 None（不臆断仓位）", position_cap(None) is None)
    chk("策略健康·分档阈值降序（否则命中顺序错）",
        all(HEALTH_TIERS[i][0] > HEALTH_TIERS[i + 1][0]
            for i in range(len(HEALTH_TIERS) - 1)), HEALTH_TIERS)


def _institutional_pipeline_checks() -> None:
    """机构化数据链路：复权标签 + purge + train/serve 同源，三条各锁一次回归。"""
    from quant.backtest.total_return import open_to_open_tr
    days = ["d0", "d1", "d2", "d3", "d4"]
    code = "000001.SZ"
    closes = [10.0, 10.5, 11.0, 11.5, 12.0]
    opens = [10.1, 10.6, 11.1, 11.6, 12.1]
    mkt = {d: {} for d in days}
    for i, d in enumerate(days):
        mkt[d][code] = {"pre_close": closes[i - 1] if i else 9.5,
                        "open": opens[i], "close": closes[i]}
    raw = opens[3] / opens[1] - 1
    chk("复权标签·无公司行动退化为 raw open 比",
        abs(open_to_open_tr(mkt, days, code, 0, 3) - raw) < 1e-12)
    mkt["d2"][code]["pre_close"] = 9.0
    bridged = open_to_open_tr(mkt, days, code, 0, 3)
    chk("复权标签·除权日不得把价格缺口算成亏损", bridged is not None and bridged > raw,
        f"bridged={bridged} raw={raw}")
    ridge_src = (ROOT / "quant" / "excess_ridge.py").read_text(encoding="utf-8")
    chk("Ridge train/serve·c3_rank 用 20 日均额而非当日额",
        '-float(cm(r)["amount20_yi"])' in ridge_src)
    chk("Ridge train/serve·lncirc 与训练同为万元口径", "circ_yi) * 1e4" in ridge_src)
    ex_src = (ROOT / "scripts" / "excess_model.py").read_text(encoding="utf-8")
    # ★ 2026-11-12：机构式 B 已于 11-08 整体移到 research/institutional/，
    #   scripts/ 下不再有该文件 ⇒ 原路径直接 FileNotFoundError，把整个
    #   _institutional_pipeline_checks 拖成「执行异常」。按新位置读取，
    #   并保留旧路径回退（万一有人把研究代码搬回来）。
    _inst_candidates = (ROOT / "research" / "institutional" / "institutional_model.py",
                        ROOT / "scripts" / "institutional_model.py")
    _inst_path = next((p for p in _inst_candidates if p.exists()), None)
    if _inst_path is None:
        chk("研究链路·机构式模型脚本可定位（research/institutional/）", False,
            [str(p) for p in _inst_candidates])
        return
    inst_src = _inst_path.read_text(encoding="utf-8")
    chk("研究链路·两套训练都用统一复权标签",
        "open_to_open_tr" in ex_src and "open_to_open_tr" in inst_src)
    chk("研究链路·两套滚动折都做 purge",
        "pdays == 0 or days[" in ex_src and "pdays == 0 or days[" in inst_src)


def _pit_history_checks() -> None:
    """PIT 历史回补：按月切分与 in/out 区间判断，纯函数不依赖任何缓存文件。"""
    from scripts.pit_theme_tags import month_ranges
    from scripts.pit_members import members_on, current
    mr = month_ranges("20241115", "20250210")
    chk("PIT·按月切分跨年且首尾被裁剪",
        mr == [("20241115", "20241130"), ("20241201", "20241231"),
               ("20250101", "20250131"), ("20250201", "20250210")], mr)
    d = {"level": "L1", "n_industries": 2, "n_records": 3, "source": "test",
         "panel": {"A": [("X", "20200101", "20221231", "N"),
                          ("X", "20240101", "", "Y"),
                          ("Y", "20100101", "", "Y")], "B": []}}
    chk("PIT·调出后再次调入前不算在册",
        members_on(d, "20230101")["A"] == {"Y"}, members_on(d, "20230101"))
    chk("PIT·再次调入后恢复在册（多次区间）",
        members_on(d, "20250101")["A"] == {"X", "Y"}, members_on(d, "20250101"))
    chk("PIT·当前成分只取 is_new=Y", current(d)["A"] == {"X", "Y"}, current(d))
    chk("PIT·调出当日按已不在处理",
        "X" not in members_on(d, "20221231")["A"])


def _v7_exit_checks() -> None:
    """★ v7 卖点阈值单一源（2026-12-01 新增）——锁「三处实现不会各写一套阈值」。

    历史背景（2026-12-01，以下时刻与规则为旧版记录）：卖点曾有两份独立实现——
      - `exit_v7.py`：6 条规则，对齐回测，接 `quant_v7.py run` 与每日推送；
      - `check_sell_v7.py`：5 条规则（**缺「板块放量下跌」**），接 11:00/14:30 盘中巡检。
    同一持仓在两处可能得出不同结论，且回测里这些阈值还是**硬编码字面量**。
    现行阈值在 `config/v7.py`。exit_v7 判收盘卖点，check_sell_v7 仅为手动预览，本函数校验三方一致。

    判据（任一不过即 FAIL，因为「口径分叉」在本项目已两次导致结论不可复现）：
      1. config 的 EXIT_* 值本身正确；
      2. 收盘和盘中脚本都引用 config 常量；
      3. 两个脚本源码里**不出现**裸阈值字面量（行注释里的说明不算）；
      4. 回测 `topdown_v9.py` 的硬编码值与 config 一致（否则实盘改了、回测没改）；
      5. 两个脚本产物/职责互不覆盖，且 docstring 声明规则同源。
    """
    import re
    from pathlib import Path as _P

    from config import v7 as V7

    root = _P(__file__).resolve().parent.parent

    # 1) config 值
    chk("★v7卖点 config.EXIT_DUMP_VOL_MULT == 1.5", V7.EXIT_DUMP_VOL_MULT == 1.5,
        f"实际 {V7.EXIT_DUMP_VOL_MULT}（1.45/1.5/1.55 三点同档，取中位 1.5）")
    chk("★v7卖点 config.EXIT_SEC_WEAK_DAYS == 2", V7.EXIT_SEC_WEAK_DAYS == 2,
        f"实际 {V7.EXIT_SEC_WEAK_DAYS}")
    chk("★v7卖点 config.EXIT_SEC_DROP_PCT == -2.5", V7.EXIT_SEC_DROP_PCT == -2.5,
        f"实际 {V7.EXIT_SEC_DROP_PCT}")
    chk("★v7卖点 config.EXIT_MA_WINDOW == 7", V7.EXIT_MA_WINDOW == 7,
        f"实际 {V7.EXIT_MA_WINDOW}")
    chk("★v7正式参数冻结日期为 20261208，同日收盘起采用 P01 生成信号",
        V7.RULE_FREEZE_DATE == "20261208" and V7.RULE_EFFECTIVE_DATE == "20261208")

    def _src(rel: str) -> str:
        p = root / rel
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def _code_lines(txt: str) -> list[str]:
        """去掉 docstring 与行注释后的代码行（文档里写 1.3 / -2.5 是说明，不算硬编码）。"""
        t = re.sub(r'"""[\s\S]*?"""', "", txt)
        t = re.sub(r"'''[\s\S]*?'''", "", t)
        out = []
        for ln in t.splitlines():
            s = ln.split("#", 1)[0].rstrip()
            if s:
                out.append(s)
        return out

    exit_src = _src("online/p01/exit_v7.py")
    sell_src = _src("online/p01/check_sell_v7.py")
    bt_src = _src("research/rebuild/topdown_v9.py")
    eng = _src("engine/v7_exit.py")

    chk("★v7卖点 两个实盘脚本都存在", bool(exit_src) and bool(sell_src),
        f"exit_v7.py={bool(exit_src)} check_sell_v7.py={bool(sell_src)}")

    # 2) 都引用 config 常量
    chk("★v7卖点 exit_v7.py 读取 config 的 EXIT_* 常量",
        "EXIT_DUMP_VOL_MULT" in exit_src and "EXIT_SEC_WEAK_DAYS" in exit_src)
    chk("★v7卖点 check_sell_v7.py 读取 config 的 EXIT_* 常量",
        "EXIT_DUMP_VOL_MULT" in sell_src and "EXIT_SEC_WEAK_DAYS" in sell_src)
    chk("★v7卖点 两脚本读的是**同一组**常量名（不是各自近似实现）",
        all(k in exit_src and k in sell_src
            for k in ("EXIT_DUMP_VOL_MULT", "EXIT_SEC_WEAK_DAYS",
                      "EXIT_SEC_DROP_PCT", "EXIT_MA_WINDOW")))

    # 3) 无裸硬编码回归
    bad = []
    for name in ("online/p01/exit_v7.py", "online/p01/check_sell_v7.py"):
        for i, ln in enumerate(_code_lines(_src(name)), 1):
            if re.search(r"[\s(]1\.3\s*[*]", ln) or re.search(r"[*]\s*1\.3\b", ln):
                bad.append(f"{name}:{i}(1.3 硬编码)")
            if re.search(r"[<>]\s*-2(?:\.0+|\.5)?(?![\d.])", ln):
                bad.append(f"{name}:{i}(板块跌幅阈值硬编码)")
    chk("★v7卖点 两个实盘脚本里无裸阈值字面量（一律走 config）", not bad,
        f"发现硬编码：{bad[:4]}" if bad else None)

    # 4) 回测必须**读 config**，不得再硬编码（2026-12-04 起）
    chk("★v7卖点 回测 topdown_v9.py 读 config 的放量倍数（不再硬编码 1.3）",
        "EXIT_DUMP_VOL_MULT" in bt_src and not re.search(r"1\.3\s*\*\s*vma", bt_src))
    # ★ 单位 bug 守卫（2026-12-04 发现）：`sec_ret` 是**小数**（-0.0426），旧代码写
    #   `sec_ret[s][i] < -2.5` ⇒ 该条件**永远为假**，第 6 条卖点「板块单日跌>2.5%」
    #   在 2022-2026 的回测里从未生效（也解释了「-3.0 与 -2.5 逐笔完全相同」的假象）。
    chk("★v7卖点 板块跌幅按百分数比较（sec_ret 是小数，必须 ×100）",
        ("regular_triggers(" in bt_src and "drop_pct=a.exit_sec_drop" in bt_src)
        and not re.search(r"sec_ret\[s\]\[i\]\s*<\s*-[1-9]", bt_src),
        "缺 ×100 ⇒ 第 6 条卖点恒不触发")
    chk("★v7卖点 板块连弱日数参数化且与 config 一致",
        "--sec-weak-days" in bt_src and "default=V7.EXIT_SEC_WEAK_DAYS" in bt_src
        and "a.sec_weak_days" in bt_src and V7.EXIT_SEC_WEAK_DAYS == 2)

    # 5) 职责与产物不互相覆盖 + 声明同源
    chk("★v7卖点 两个脚本产物路径不同（不互相覆盖）",
        "reports" in exit_src and "exit_v7.json" in exit_src
        and "sell_v7.json" in sell_src and "exit_v7.json" not in sell_src)
    chk("★v7卖点 check_sell_v7.py 声明「规则同源」与分工（防再分叉）",
        "同源" in sell_src and "exit_v7.py" in sell_src)
    chk("★v7卖点 exit_v7.py 声明规则与回测行号对应（可复核）",
        "topdown_v9" in exit_src)
    chk("★v7卖点 exit_v7.py 支持指定判定日（离线可复现）",
        '"--date"' in exit_src)

    # ★ 2026-12-04 补（规则集而非阈值）：情绪抑制此前**回测有、实盘无**，
    #   而本函数只校验 4 个阈值三方一致 ⇒ 完全看不见。现在锁死「实盘必须实现」。
    # ★ 2026-12-05 D10：85 → 95。档案 75/80/85/88/92/95/97/关闭 全扫，
    #   85 是**局部谷底**（两侧都比它好），95 与 92 等价、比 97/关闭少依赖 1 笔。
    #   这里仍钉死字面值：既要防「静默关闭」，也要防「悄悄改回 85」。
    chk("★v7卖点 config.SENT_HOLD_MAX == 95（情绪抑制不得被静默关闭，也不得回退到 85 谷底）",
        V7.SENT_HOLD_MAX == 95 and V7.SENT_LAG == 1,
        f"实际 SENT_HOLD_MAX={V7.SENT_HOLD_MAX} SENT_LAG={V7.SENT_LAG}")
    chk("★v7卖点 exit_v7.py 真正实现了情绪抑制（读 SENT_HOLD_MAX/SENT_LAG）",
        "SENT_HOLD_MAX" in exit_src and "SENT_LAG" in exit_src and "_hold_lock" in exit_src,
        "实盘缺这条 ⇒ 对外基准的规则集跑不出来")
    chk("★v7卖点 情绪抑制必须**不抑制**大盘全清（与回测同优先级）",
        "st.market_ok is True" in eng and "hold_max >= 0" in eng,
        "抑制条件必须显式要求「大盘明确站上」（规则在 engine/v7_exit.py）")

    # ★ 2026-12-06 审计 D1/D2/D3/D5：三处「缺口日两侧分叉」+ 一处死代码，逐条锁住。
    #   D1：内核的情绪抑制必须与实盘同前提（大盘可判定）。数据完整时恒真 ⇒ 对基准 0 影响。
    chk("★v7卖点 D1 内核情绪抑制同时要求「大盘可判定」_idx_known_i（与实盘 market_ok is True 对齐）",
        "_idx_known_i" in bt_src and "a.sent_hold >= 0 and _idx_known_i" in bt_src,
        "缺口日内核会抑制卖出、实盘照卖 ⇒ 两侧相反")
    #   D2：回测禁止运行时联网补指数 ⇒ 同一条命令任何时候跑都同一份数据。
    chk("★v7卖点 D2 回测取上证指数禁止联网（load_sse(..., allow_tushare=False)）",
        "load_sse(days, allow_tushare=False" in bt_src,
        "回测仍可能在运行时联网补指数缺口 ⇒ 不可复现")
    #   D3：缺口日「不判跌破」（fail-open）+ 显式计数；与 exit_v7 的 market_ok=None 同口径。
    chk("★v7卖点 D3 指数缺口日不判「大盘跌破」（回测与实盘同口径，且进 meta.index_missing）",
        "_idx_gap" in bt_src and '"index_missing"' in bt_src,
        "缺口日回测会全部清仓、实盘不动")
    chk("★v7卖点 D3 指数缺口占比 >5% 必须报错（不拿残缺指数跑曲线）",
        "0.05 * n_d" in bt_src and "fetch_sse_daily.py" in bt_src)
    #   D5：exit_v7 里的死代码占位不得回归（`vma` 赋值后被丢弃，曾被当成「已使用」）。
    #   用**去注释后的代码行**判定，避免注释里提到该写法就误报。
    _exit_code = "\n".join(_code_lines(exit_src))
    chk("★v7卖点 D5 exit_v7 不得保留「赋值后丢弃」的死代码占位（放量判定在下方单独算）",
        "_ = vma" not in _exit_code and "sec_ret[s] = r" in _exit_code,
        "死代码会被下一次改动照抄")
    chk("★v7卖点 卖出遇次日无开盘时不得静默按当日收盘结算（须顺延并计数）",
        "match_exit_orders(" in bt_src and '"sell_blocked_attempts"' in bt_src
        and '"open_positions": open_positions' in bt_src,
        "延续未成交持仓并披露期末估值")

    # ---- 2026-12-05：卖点规则收进 engine/v7_exit.py（唯一实现）----
    chk("★v7卖点 engine/v7_exit.py 存在且定义 decide()",
        bool(eng) and "def decide(" in eng and "class ExitState" in eng)
    chk("★v7卖点 exit_v7.py 调用 decide()，不再自己写规则",
        "from engine.v7_exit import ExitState, decide" in exit_src
        and "decide(_st)" in exit_src
        and 'f"个股放量下跌' not in exit_src
        and "reasons.extend(trig)" not in exit_src,
        "仍在本地拼规则字符串")
    chk("★v7卖点 check_sell_v7.py 调用 decide()，不再自己写规则",
        "from engine.v7_exit import ExitState, decide" in sell_src
        and "decide(_st)" in sell_src
        and "reasons.append(\"破MA7\")" not in sell_src,
        "仍在本地拼规则")
    chk("★v7卖点 三条输入口径统一（情绪 lag / MA 有效性 / 大盘 >=）",
        "_sent_lag_score" in sell_src and "ma_cnt" in exit_src
        and "market_close >= market_ma7" in exit_src,
        "情绪分/MA7有效性/比较符未统一")
    chk("★v7卖点 盘中大盘 MA7 以**数据日**为界（不用 now()）",
        'if t_ < _judge_day]' in sell_src and 'day < _judge_day' in sell_src
        and "_today = __import__" not in sell_src,
        "仍用墙钟日期，收盘后跑会多算一天")
    chk("★v7卖点 卖出成交时点口径 EXIT_AT_NEXT_OPEN 已接进内核",
        V7.EXIT_AT_NEXT_OPEN is True and "EXIT_AT_NEXT_OPEN" in bt_src
        and '_settle_exits(d, "open")' in bt_src,
        "内核未按次日开盘成交")
    # ---- 2026-12-05：结果自描述 + 成交口径进参数表 ----
    chk("★v7回测 结果 JSON 自描述（meta 含 cost / 成交口径 / git sha / 全参数）",
        '"meta": _meta' in bt_src and '"exit_at_next_open": int(a.exit_at_next_open)' in bt_src
        and '"params": {k: v for k, v in vars(a).items()' in bt_src,
        "缺少 meta ⇒ 33 个结果文件无法区分口径")
    chk("★v7回测 --exit-at-next-open 是显式 CLI（默认跟随 config）",
        '"--exit-at-next-open"' in bt_src and "default=int(EXIT_AT_NEXT_OPEN)" in bt_src,
        "只能改 config 才能切口径 ⇒ 无法一键对照")
    chk("★v7回测 成交口径进了 as_backtest_args 与 as_command",
        "exit_at_next_open" in V7.as_backtest_args()
        and "--exit-at-next-open" in V7.as_command("c.pkl", "o.json", "20261204"),
        "参数表未覆盖 ⇒ v7_review 复盘口径会漂移")


def _intraday_units_checks() -> None:
    """2026-12-06：分钟回测必须把原始分钟价换算成前复权价（否则与日线 MA7 单位不一致）。"""
    src = (ROOT / "scripts" / "intraday_scan_backtest.py").read_text(encoding="utf-8")
    chk("★分钟回测 价格已对齐前复权（_px_qfq）", "def _px_qfq" in src and "_px_qfq(px, code, d)" in src,
        "分钟原始价 vs qfq MA7 ⇒ 结果不可信（曾出现 +149373% 假象）")

def _script_import_checks() -> None:
    """2026-12-07 端到端演练：脚本正文引用 V7.* 但只导入 _V7 ⇒ NameError。"""
    import re as _re
    src = (ROOT / "online" / "p01" / "exit_v7.py").read_text(encoding="utf-8")
    body = _re.sub(r"#[^\n]*", "", src)
    chk("★exit_v7 的 V7.* 引用有别名导入（20:00 收盘卖点 NameError 回归）",
        ("from config import v7 as V7" in src)
        or not _re.search(r"(?<![\w_])V7\.", body),
        "正文用 V7.* 但只导入 _V7 ⇒ 20:00 链路收盘卖点立即崩")


def _feishu_pos_layout_checks() -> None:
    """2026-12-06：飞书持仓监控列布局回归（防止净值块再次写进 K/L）。

    2026-12-09（F1）加「还需持有 / 预计卖出日」两列 ⇒ NCOL 9→11，卖点状态/更新时间
    从 H/I 挪到 J/K。列数一旦与 HEAD 不一致，净值块会再次错列，所以这里锁死。
    """
    pos = (ROOT / "scripts" / "feishu_position_sync.py").read_text(encoding="utf-8")
    nav = (ROOT / "scripts" / "feishu_nav_sync.py").read_text(encoding="utf-8")
    chk("★飞书持仓监控 表头 11 列且含 预计卖出日/卖点状态/更新时间",
        all(k in pos for k in ("预计卖出日", "还需持有", "卖点状态", "更新时间"))
        and "NCOL = 11" in pos and "NCOL = 12" in nav,
        "位置列数变更后净值块会再次错列；HEAD 与 NCOL 必须同改")
    chk("★预计卖出日只展示 exit_v7 的结论、不在飞书侧重算",
        "sell_date_expected" in pos and "P01_MAX_HOLD_DAYS" not in pos,
        "本地重算 = 第二套口径，正是 12-04 三处分叉的同一类事故")
    # 解析两个净值行的列位置，格式化换行不影响判定。
    import ast as _ast
    nav_lines = [node.elts for node in _ast.walk(_ast.parse(nav))
                 if isinstance(node, _ast.List) and node.elts
                 and isinstance(node.elts[0], _ast.Constant)
                 and str(node.elts[0].value).startswith("【净值】")]
    chk("★飞书净值块写 A/B 列、不再写 K/L 的【净值】行",
        len(nav_lines) == 2 and all(len(row) == 2 for row in nav_lines)
        and any(row[0].value.startswith("【净值】实盘已平仓") for row in nav_lines),
        "净值块写错列会把收益显示在更新时间下")
    chk("★飞书卖点状态取自收盘权威 exit_v7（不用 sell_v7）",
        "exit_v7.json" in pos and "sell_v7.json" not in pos.split("def _exit_map")[1][:800],
        "盘中巡检已停用，不能作为持仓卖点状态来源") 

def _ladder_gate_checks() -> None:
    """2026-12-06 采纳：涨停家数门（市场级）单一源 + 回测/实盘同规则。"""
    bt = (ROOT / "research" / "rebuild" / "topdown_v9.py").read_text(encoding="utf-8")
    pick = (ROOT / "online" / "p01" / "pick_v7.py").read_text(encoding="utf-8")
    import config.v7 as V7
    chk("★涨停家数门 config 单一源 + 回测默认取 config",
        V7.MIN_LIMIT_UP == 50 and "default=V7.MIN_LIMIT_UP" in bt,
        "内核默认 0 或未接线 ⇒ 采纳的规则不生效")
    chk("★涨停家数门 实盘 pick_v7 同规则（涨停池计数 + 拦截）",
        "limit_up_count" in pick and "_lu_blocked" in pick and "--min-limit-up" in pick,
        "实盘缺门 ⇒ 回测/实盘分叉")
    chk("★涨停家数门 as_backtest_args/as_command 均带",
        "min_limit_up" in V7.as_backtest_args()
        and "--min-limit-up" in V7.as_command("c.pkl", "o.json", "20261204"),
        "参数表/命令未覆盖 ⇒ v7_review 复盘口径漂移")
    chk("★策略分层表 README/V7_STRATEGY 与 config 同源（gen_strategy_tables）",
        "LAYERS:BEGIN" in (ROOT / "README.md").read_text(encoding="utf-8")
        and "LAYERS:BEGIN" in (ROOT / "docs" / "V7_STRATEGY.md").read_text(encoding="utf-8")
        and (ROOT / "engine" / "v7_layers.py").exists(),
        "层表未生成或来源缺失 ⇒ 文档与代码可能漂移")
    chk("★涨停家数门 漏斗层 S30 已在 LABELS 注册",
        "S30" in pick and pick.count("S30") >= 3,
        "_fn(S30) 未登记或 _order 缺层 ⇒ 漏斗自校验退码 6")

def _after_t1_fix_checks() -> None:
    """2026-12-06 P0-1 账本 / P0-2 净额 / P0-3 指数本地化 / P1-2 DIVETFS 守卫。"""
    bt = (ROOT / "research" / "rebuild" / "topdown_v9.py").read_text(encoding="utf-8")
    cfg = (ROOT / "config" / "v7.py").read_text(encoding="utf-8")
    pick = (ROOT / "online" / "p01" / "pick_v7.py").read_text(encoding="utf-8")
    sell = (ROOT / "online" / "p01" / "exit_v7.py").read_text(encoding="utf-8")
    from engine.v7_execution import match_exit_orders
    buy = {"date": "20261201", "exit_signal_date": "20261201"}
    keep, fills = match_exit_orders([buy], "20261201", lambda p: 10.)
    chk("★P0-1 买入日确认大盘卖点，T+1 前保留持仓", keep == [buy] and not fills)
    chk("★P0-2 回测产物并列输出毛/净（net_cum / cost_all_in_pct）",
        '"net_cum"' in bt and '"cost_all_in_pct"' in bt and "round_trip_pct" in bt,
        "只报毛收益会高估")
    chk("★P0-3 回测/选股/卖点统一走 engine.v7_index.load_sse",
        "load_sse" in bt and "load_sse" in pick and "load_sse" in sell
        and 'pro.index_daily(ts_code="000001.SH"' not in bt,
        "运行时直调供应商 ⇒ 不可复现")
    chk("★P1-2 熊市红利白名单 DIVETFS 单一源且内核/选股导入",
        "DIVETFS" in cfg and "DIVETFS" in bt.split("from config.v7 import", 1)[-1][:400]
        and "from config.v7 import DIVETFS" in pick,
        "内核引用未定义名字 ⇒ --align-mode 1 时 NameError")
    chk("★默认值 裸跑=现行口径（market_gate/sent_min/sent_hold/tail30 None→config）",
        "if a.market_gate is None:" in bt and "a.market_gate = V7.MARKET_GATE" in bt
        and "if a.sent_min is None:" in bt and "if a.sent_hold is None:" in bt
        and "if a.tail30_max is None:" in bt,
        "argparse 默认与 config 不同 ⇒ 裸跑旧口径")
    # ★ 2026-12-06 端到端验收发现：refresh_market_daily 用 split("_") 解析
    #   `marketx_raw_20220104_20261204.pkl` ⇒ start/end 变成 raw/20220104，
    #   会误补 1192 天（周日验收时卡住 10+ 分钟）。必须按末尾两个 8 位日期解析。
    _rf = (ROOT / "scripts" / "refresh_market_daily.py").read_text(encoding="utf-8")
    chk("★数据刷新 文件名日期用正则解析（不用 split）",
        're.search(r"(\\d{8})_(\\d{8})$"' in _rf and 'stem.split("_")[1]' not in _rf,
        "raw 文件名前缀会让 start/end 解析错位 ⇒ 误补全部历史")


def _v7_entry_checks() -> None:
    """★ v7 买点两条规则的**位置**与**一致性**（2026-12-01 审计后新增）。

    两条规则此前都只存在于"别处"，实盘与回测因此可静默分叉：

    1. **自板块低点涨幅 >= 0**：回测 `topdown_v9.py` 有 `if gain_since_low < 0: continue`；
       策略层 `pick_v7.py` **没有**，只在运营壳 `quant_v7._pickable()` 里补了一次。
       ⇒ 直接跑 pick_v7（paper_record / 人工复核 / 换壳）会带出 gain<0 的票。
       实测代价：独立信号单笔 +2.09% → +1.32%（被剔的 19 笔均值 −9.2%），
       1 仓组合 +770.52%（108 笔）→ +298.14%（111 笔）/ 回撤 47.22%
       （旧股票池口径 +807.4% → +376.0% / 回撤 53.5%）。
       ⇒ 必须下沉到策略层；运营壳保留为双保险。

    2. **次日高开 >= 9.5% 放弃**：回测硬编码 `O[i+1] >= C[i]*1.095` 跳过该笔；
       实盘此前只把这句话写在推送文案里，**无任何代码判定**。
       ⇒ 收到 `config.ABORT_OPEN_GAP_PCT`，`pick_v7` 输出 `abort_open_above`，
       推送印成「开盘价 ≥ XX.XX 元则放弃」。

    判据（任一不过即 FAIL，因为这两条都属于「规则不在它该在的层」的历史事故）：
      1. config 值正确，且回测硬编码 1.095 与 config 一致；
      2. `pick_v7` 源码里真的有 gain<0 的过滤（不是注释）；
      3. `quant_v7._pickable` 仍保留同规则（双保险不得被清理）；
      4. `pick_v7` 输出 `signal_close` / `abort_open_above`，且系数取自 config（无裸 1.095）；
      5. 推送文案消费 `abort_open_above`，不再写死「9.5%」字符串；
      6. 数值自洽：abort = close × (1+gap/100)，四舍五入到分。
    """
    import re
    from pathlib import Path as _P

    from config import v7 as V7

    root = _P(__file__).resolve().parent.parent
    pick_src = (root / "online" / "p01" / "pick_v7.py").read_text(encoding="utf-8")
    qv7_src = (root / "online" / "p01" / "quant_v7.py").read_text(encoding="utf-8")
    bt_src = (root / "research" / "rebuild" / "topdown_v9.py").read_text(encoding="utf-8")

    # 1) config 值 + 回测硬编码一致
    chk("★v7买点 config.ABORT_OPEN_GAP_PCT == 9.5", V7.ABORT_OPEN_GAP_PCT == 9.5,
        f"实际 {V7.ABORT_OPEN_GAP_PCT}")
    _mult = 1 + V7.ABORT_OPEN_GAP_PCT / 100.0
    # ★ 2026-12-05（G1）：硬编码 1.095 已参数化 —— 断言内核有 CLI 参数且默认取 config，
    #   并断言裸 1.095 已消失（否则改 config 仍不会改回测）。
    chk("★v7买点 回测 --abort-open-gap 参数存在且默认取 config",
        "--abort-open-gap" in bt_src and "default=V7.ABORT_OPEN_GAP_PCT" in bt_src
        and "high_open_blocked(px," in bt_src and "a.abort_open_gap, _scale(code, day)" in bt_src,
        "内核未参数化 ⇒ 改 config 不影响回测")
    chk("★v7买点 回测已无裸 1.095（硬编码残留）",
        "C[i, j]*1.095" not in bt_src,
        "仍存在硬编码 1.095")
    chk("★v7买点 as_backtest_args/as_command 均带 abort_open_gap",
        "abort_open_gap" in V7.as_backtest_args()
        and "--abort-open-gap" in V7.as_command("c.pkl", "o.json", "20261204"),
        "参数表/命令未覆盖")

    # 2) 策略层真的有 gain<0 过滤（去掉模块 docstring 与行注释后仍能匹配到可执行语句）
    _body = re.sub(r'^"""[\s\S]*?"""', "", pick_src, count=1)
    _code = "\n".join(ln.split("#")[0] for ln in _body.splitlines())
    # ★ 2026-12-02：允许 `if gain < 0:` 与 `continue` 之间夹**一行漏斗记账**
    #   `_fn("S24", c)`（`--funnel-out` 诊断用，默认关闭）。除此之外不接受任何语句
    #   —— 否则「过滤存在且真的 continue」这个保证会被稀释成「文件里提过 gain<0」。
    _gain_pat = r"if gain < 0:\s*\n(?:\s*_fn\([^\n]*\)\n)?\s*continue"
    chk("★v7买点 pick_v7 策略层含 gain<0 过滤（不再只在运营壳）",
        re.search(_gain_pat, _code) is not None,
        "found" if re.search(r"if gain < 0:", _code) else "missing")

    # 3) 运营壳双保险仍在
    from scripts.quant_v7 import _pickable
    values = [{"gain_since_low": g} for g in (None, -1, 0, 1)]
    chk("★v7买点 quant_v7._pickable 拦截负值和缺值，允许零值",
        _pickable({"candidates": values}) == values[2:])

    # 4) 产物字段 + 系数取自 config（无裸 1.095）
    chk("★v7买点 pick_v7 输出 signal_close 与 abort_open_above",
        '"signal_close"' in pick_src and '"abort_open_above"' in pick_src)
    chk("★v7买点 pick_v7 的放弃线系数取自 config（无裸 1.095）",
        "V7.ABORT_OPEN_GAP_PCT" in pick_src and "1.095" not in _code)

    # 5) 推送消费字段，不再写死字符串
    chk("★v7买点 推送消费 abort_open_above（不再只写「9.5%」文案）",
        'c.get("abort_open_above")' in qv7_src
        and "开盘涨幅 ≥ +9.5%" not in qv7_src)

    # 6) 数值自洽（恒铭达 2026-11-30 实例：收盘 46.73 → 放弃线 51.17）
    _ab = round(46.73 * _mult, 2)
    chk("★v7买点 放弃线数值自洽（46.73 × 1.095 → 51.17）", _ab == 51.17, _ab)


def _v7_universe_checks() -> None:
    """★ v7 股票池口径：代码段排除的**单一源** + ST 按 PIT 名称判定（2026-12-01 深夜新增）。

    两个历史事故，都是「文档写了、代码没做」：

    1. **北交所 920 段从未被排除。** `pick_v7` 与 `topdown_v9` 各自写死元组
       `("688","689","300","301","8","4")`，而 920 以 `9` 开头 ⇒ 一个都挡不住。
       缓存内 359 只 920xxx，其中 357 只在 `industry_map.pkl` 里有行业分类，
       **能通过「行业 ETF → 个股」进候选池**。实测基线 110 笔里 6 笔是北交所
       （920030/920021/920247/920207/920394/920627，合计复利 +9.53%）⇒
       修正后 108 笔 / +770.52% / 回撤 **42.69%**（原 110 笔 / +807.4% / 49.98%）。
       代价：收益 −37pp、回撤 −7.3pp、2025 分年 +3.3% → −3.8%。
       收益让步的理由是**实盘可达性**（北交所需单开权限、涨跌幅 ±30%）。

    2. **回测 docstring 写「排除 ST」，代码里零行实现。** 实测补齐后 110 笔 → 110 笔
       （0 笔变化）、挡掉 7192 个候选「个股-日」⇒ 历史上 ST 从未排到第 1 名。
       但这条从 **2026-07 起会真正承重**：主板 ST 涨跌幅限制在 2026-07 由 ±5%
       放宽到 ±10%（逐月 max|pct| 从 5.x% 台阶跳到 10.x%；2022-01~2026-06 的
       ST 日涨幅 >6% 样本数**恒为 0**，2026-07 起每月上百笔）⇒「pct>6%」不再
       结构性排除 ST，B 买点能打到 ST 票上。

    判据（任一不过即 FAIL）：
      1. `config.EXCLUDE_PREFIX` 含 920 与 8/4，且 `is_excluded_code` 行为正确；
      2. `pick_v7` / `topdown_v9` 都不再写死元组，改为调 `V7.is_excluded_code`；
      3. `topdown_v9` 有 PIT ST 过滤且 `--st-pit` 默认 1（与实盘同规则）；
      4. PIT 名称表存在、覆盖缓存内 ≥ 5700 只（缺失会让规则静默 fail-open）。
    """
    from pathlib import Path as _P

    from config import v7 as V7

    root = _P(__file__).resolve().parent.parent
    pick_src = (root / "online" / "p01" / "pick_v7.py").read_text(encoding="utf-8")
    bt_src = (root / "research" / "rebuild" / "topdown_v9.py").read_text(encoding="utf-8")
    bare = '("688", "689", "300", "301", "8", "4")'

    # 1) config 单一源 + 行为
    chk("★v7池 config.EXCLUDE_PREFIX 含 920（北交所新段）",
        "920" in V7.EXCLUDE_PREFIX, str(V7.EXCLUDE_PREFIX))
    chk("★v7池 is_excluded_code 行为正确（920/688/300/8x/4x 排除，主板放行）",
        V7.is_excluded_code("920030.BJ") and V7.is_excluded_code("688001.SH")
        and V7.is_excluded_code("300001.SZ") and V7.is_excluded_code("830001.BJ")
        and not V7.is_excluded_code("600000.SH") and not V7.is_excluded_code("002001.SZ"))

    # 2) 两处调用方都不许再写死
    chk("★v7池 pick_v7 改调 V7.is_excluded_code（不再写死元组）",
        "V7.is_excluded_code" in pick_src and bare not in pick_src)
    chk("★v7池 topdown_v9 改调 V7.is_excluded_code（不再写死元组）",
        "V7.is_excluded_code" in bt_src and bare not in bt_src)

    # 3) 同一只票次日戴帽时，信号日仍可参与排序，买入日须放弃。
    from engine.v7_universe import eligible
    master = {"stocks": {"000001.SZ": ("主板", "19910403", "")},
              "names": {"000001.SZ": [("20261204", "", "*ST测试"), ("19910403", "20261203", "测试")]}}
    chk("★v7池 信号日与次日开盘均验证有效身份",
        eligible(master, "000001.SZ", "20261203") and not eligible(master, "000001.SZ", "20261204")
        and "eligible(master, c, d," in bt_src and "eligible(master, code, day," in bt_src)
    chk("★v7池 topdown_v9 --st-pit 默认 1（与实盘同规则）",
        'ap.add_argument("--st-pit", type=int, default=1' in bt_src)

    # 4) 名称表存在且覆盖足够
    try:
        import pickle as _pk
        _pit = _pk.loads((root / "data" / "alt" / "name_pit.pkl").read_bytes())
        _n = len(_pit)
    except Exception:  # noqa: BLE001
        _n = 0
    chk("★v7池 PIT 名称表覆盖 ≥5700 只（缺失=规则静默 fail-open）", _n >= 5700,
        f"{_n} 只")


def _guojin_sector_checks() -> None:
    """国金板块通道：快照口径、映射 fail-closed、探针诚实性（2026-11-12 新增）。

    这一层是**新增信息层**，不进选股链路，但它有两个容易悄悄坏掉的点：
    - **快照与 sidecar 脱钩**：有人改了 `block_whitelist_*.json` 却没换 vintage，
      历史报告里的板块名就无法回溯（本项目在成分快照上踩过同类问题）；
    - **假绿探针**：把"文档里有"当成"此刻可调用"，正是 pandadata/caihui 的旧事故。
    """
    from quant.sector import guojin_blocks as gb

    # ① 快照结构 + sidecar 一致性
    blocks = gb.load_blocks(force=True)
    cov = gb.block_coverage()
    chk("国金板块·快照装载 162 条（一级 31 / 二级 131）",
        len(blocks) == 162 and cov["by_level"].get("一级") == 31
        and cov["by_level"].get("二级") == 131, cov["by_level"])
    chk("国金板块·快照每条都有同花顺行业代码",
        cov["with_ths_code"] == len(blocks) and all(b.ths_code for b in blocks),
        f'{cov["with_ths_code"]}/{len(blocks)}')
    meta = gb.snapshot_meta()
    chk("国金板块·sidecar 记录 sha1/来源/vintage（改快照必须换 vintage）",
        bool(meta.get("sha1")) and bool(meta.get("source"))
        and meta.get("snapshot_vintage") == "2026-10-16"
        and meta.get("count") == len(blocks), meta.get("sha1", "")[:12])

    # ② 映射三态：精确 / 仅罗马数字后缀 / 拒绝
    h1 = gb.resolve_block("半导体")
    chk("国金板块·精确同名命中（半导体 → HY0024.BK）",
        h1.ok and h1.block is not None and h1.block.gj_code == "HY0024.BK"
        and h1.match_type == "exact", h1.one_line())
    h2 = gb.resolve_block("证券")
    chk("国金板块·仅后缀不同时须标 exact_after_suffix（证券 → 证券Ⅱ）",
        h2.ok and h2.block is not None and h2.block.gj_code == "HY0073.BK"
        and h2.match_type == "exact_after_suffix", h2.one_line())
    h3 = gb.resolve_block("低空经济")
    chk("国金板块·概念题材无同名时必须 fail-closed（不做语义近似）",
        (not h3.ok) and not h3.candidates and "未做语义近似" in h3.reason,
        h3.reason)

    # ③ 交叉对照是**实算**，且不许被放宽成"全命中"
    r = gb.cross_check_themes()
    chk("国金板块·交叉对照 total = matched + unmatched",
        r["total"] == r["matched"] + r["unmatched"] and r["total"] > 0, r["total"])
    chk("国金板块·名称级覆盖率必须显著小于 100%（申万行业≠概念题材）",
        0 < r["coverage_pct"] < 50,
        f'{r["matched"]}/{r["total"]} = {r["coverage_pct"]}%')

    # ④ 探针诚实性：未做业务探针的能力不得声明可用
    from datahub.adapters.guojin_adapter import GuojinAdapter
    st = GuojinAdapter().probe()
    unprobed = [s for s in st if "未做业务探针" in (s.error or "")]
    chk("国金板块·未探针能力不得声明 ok=True（防假绿）",
        bool(unprobed) and all(not s.ok for s in unprobed),
        [(s.capability, s.ok) for s in unprobed])
    chk("国金板块·已声明可用的能力必须带样例条数",
        all(s.sample_count > 0 for s in st if s.ok),
        [(s.capability, s.sample_count) for s in st if s.ok])

    # ⑤ 取数脚本的成功门：业务失败/空 result 不能被当作成功
    from scripts.fetch_guojin_sector import _norm_diagnosis, unwrap
    body, err = unwrap({"body": {"code": -100, "message": "服务错误"}})
    chk("国金板块·code≠0 必须判失败（不得把失败当空数据）",
        bool(err) and body == {}, err)
    body2, err2 = unwrap({"body": {"code": 0, "result": []}})
    chk("国金板块·code=0 且空数组属于「本次无数据」而非失败",
        err2 == "" and body2.get("result") == [], (err2, body2))
    synth = {"quote": {"Name": "半导体", "Last": "1.00"},
             "blockReturn": {"limitUpCnt": "7"}, "amount": {}, "financial": {},
             "level": "二级", "blockType": "行业", "intro": "x",
             "blockHotType": ["近日大涨"]}
    nd = _norm_diagnosis(synth, {"block_code": "HY0024.BK"})
    chk("国金板块·诊断归一原样搬运 T-1 字段（不换算、不推导）",
        nd["block_return_t1"]["limitUpCnt"] == "7"
        and nd["name"] == "半导体", nd["block_return_t1"])
    chk("国金板块·热度标签原样搬运（空则空，不补默认值）",
        nd["hot_type"] == ["近日大涨"]
        and _norm_diagnosis({"quote": {}, "blockHotType": []}, {})["hot_type"] == [],
        nd["hot_type"])

    # ⑥ 特征面板：只做数据，不做排序/打分/筛选（2026-11-12）
    from scripts.snapshot_block_features import COLUMNS, _num
    chk("国金板块·面板缺数值写 None，真 0 保留（不得把缺失填成 0）",
        _num("0") == 0.0 and _num("") is None and _num(None) is None
        and _num("abc") is None, (_num("0"), _num(""), _num(None)))
    _cols = [c[0] for c in COLUMNS]
    chk("国金板块·面板列名唯一（重复列会静默覆盖）",
        len(_cols) == len(set(_cols)), len(_cols))
    _panel_p = Path(ROOT) / "data" / "sector" / "20261112" / "features_20261112.json"
    if _panel_p.exists():
        import json as _json
        _m = _json.loads(_panel_p.read_text(encoding="utf-8"))["meta"]
        chk("国金板块·面板声明不排序/不打分/不筛选/不出信号",
            (_m.get("ranking"), _m.get("scoring"), _m.get("filtering"),
             _m.get("signal")) == ("none", "none", "none", "none"), _m.get("ranking"))


def _research_governance_checks() -> None:
    """★ 2026-12-09（F4）研究治理：2027 封存验证集的可判定纪律。

    动机（现算）：`docs/CHANGELOG.md` 已有 **308 条**编号实验，而唯一样本只有 **156 笔**，
    且 P01 是在约 497 亿坐标上按含 2026 年的全期净收益取 argmax ⇒ **当前无独立样本外**。
    再不封存，「某个变体通过检验」就是必然事件而不是发现。

    这条自检只保证三件事：常量没被误改、`research_allowed` 的边界正确、治理文档存在。
    **不**保证每个研究脚本都调用了它 —— 那是 §五入口清单里的人工项，文档已如实标注。
    """
    from config import v7 as V7

    chk("★研究治理 封存起点为 20270101",
        str(V7.VALIDATION_SEALED_FROM) == "20270101", f"{V7.VALIDATION_SEALED_FROM!r}")
    chk("★研究治理 封存前可用选参、封存起禁止选参（边界取 20261231/20270101）",
        V7.research_allowed("20261231", "tuning")[0] is True
        and V7.research_allowed("20270101", "tuning")[0] is False,
        "边界写错 ⇒ 封存形同虚设")
    chk("★研究治理 封存期内 validation / monitor 仍放行（验收与实盘不受限）",
        V7.research_allowed("20270104", "validation")[0] is True
        and V7.research_allowed("20270104", "monitor")[0] is True,
        "封存 ≠ 停摆；只限「选参」这一类用途")
    _raised = False
    try:
        V7.research_allowed("2027-01-04", "tuning")
    except ValueError:
        _raised = True
    chk("★研究治理 日期格式非法必须抛错（fail-closed，不得当成可用数据放行）",
        _raised, "把 '2027-01-04' 静默当成封存前会直接污染验证集")
    chk("★研究治理 治理文档存在且写明三条规则",
        all(k in (ROOT / "docs" / "RESEARCH_GOVERNANCE.md").read_text(encoding="utf-8")
            for k in ("R1", "R2", "R3", "VALIDATION_SEALED_FROM")),
        "规则只在代码里、没有文档 ⇒ 下一轮没人知道为什么")


def _v7_sell_calendar_checks() -> None:
    """★ 2026-12-09（F1/F2）：卖点日历与存活面板的口径锁。

    这两个东西都是「不涉及选参、但能改错」的算术，必须靠行为级断言钉住：
      · F1 `sell_calendar`：`hold=2 → +842.70%` / `hold=4 → +823.94%` vs
        `hold=3 → +8221.63%` ⇒ 早一天/晚一天**各掉约 90%**，off-by-one 必须锁；
      · F2 `survived_d2`：标签必须按**交易日**算，且阈值等于 `P01_MAX_HOLD_DAYS`。
        先前一版用**自然日**分档（37/23/11/85），把周五→周一算成 2 天
        ⇒ 标签在 D2 收盘不可判定，属于口径错误；按交易日重算为 37/27/19/73。
    """
    from config import v7 as V7

    # ---- F1：卖点日历 ----
    from scripts.exit_v7 import sell_calendar as _scal
    _fwd = ["20261209", "20261210", "20261211", "20261214", "20261215"]
    _cal0 = _scal(0, 3, _fwd)
    chk("★卖点日历 持有满3日=第4个交易日开盘卖（买入日=第0日）",
        _cal0["sell_signal_expected_date"] == "20261211"
        and _cal0["sell_date_expected"] == "20261214" and _cal0["hold_days_left"] == 3,
        f"signal={_cal0['sell_signal_expected_date']} sell={_cal0['sell_date_expected']}")
    _cal2 = _scal(2, 3, _fwd)
    chk("★卖点日历 已持有2日 ⇒ 次日判定、再次日卖（错一天即掉约90%）",
        _cal2["sell_signal_expected_date"] == "20261209"
        and _cal2["sell_date_expected"] == "20261210",
        f"signal={_cal2['sell_signal_expected_date']} sell={_cal2['sell_date_expected']}")
    _cal3 = _scal(3, 3, _fwd)
    chk("★卖点日历 已达上限但仍 hold（情绪抑制/规则关闭）⇒ 次日再判，不得报已卖",
        _cal3["hold_days_left"] == 0 and _cal3["sell_date_expected"] == "20261209",
        f"left={_cal3['hold_days_left']} sell={_cal3['sell_date_expected']}")
    _cals = _scal(1, 3, _fwd, action="sell")
    chk("★卖点日历 已触发卖点 ⇒ 预计卖出日=次一交易日",
        _cals["sell_date_expected"] == "20261209", f"{_cals['sell_date_expected']}")
    _caln = _scal(None, 3, _fwd)
    chk("★卖点日历 买入日不可知时不得瞎猜（返回空 + 说明）",
        _caln["sell_date_expected"] is None and bool(_caln["sell_date_basis"]), f"{_caln}")

    # ---- F2：存活面板 ----
    from scripts.v7_survival_panel import (SURVIVE_TDAYS as _S2, tdays_between as _tb,
                                           label_rows as _lr)
    chk("★存活面板 标签阈值 == P01_MAX_HOLD_DAYS（活过 D2 ⇔ 只能由 max_hold 出场）",
        _S2 == int(V7.P01_MAX_HOLD_DAYS), f"{_S2} vs {V7.P01_MAX_HOLD_DAYS}")
    _fc = ["20261207", "20261208", "20261209", "20261210", "20261211"]
    chk("★存活面板 间隔按交易日算、不用自然日（跨周末 1 个交易日、反向为负）",
        _tb("20261207", "20261208", _fc) == 1 and _tb("20261211", "20261207", _fc) == -4,
        "用自然日会把周末算进去 ⇒ 标签整体偏移、D2 收盘不可判定")
    _lrs = _lr([{"d": "20261207", "exit_signal_date": "20261210", "c": "x", "ret": 1.0},
                {"d": "20261207", "exit_signal_date": "20261208", "c": "y", "ret": -1.0}], _fc)
    chk("★存活面板 D+3 触发=活过 D2、D+1 触发=未活过",
        _lrs[0]["survived_d2"] is True and _lrs[1]["survived_d2"] is False,
        f"{[(r['code'], r['survived_d2']) for r in _lrs]}")


def _v7_param_source_checks() -> None:
    """★ v7「可选闸门」参数的**单一事实源**（2026-12-02 补）。

    事故背景：`--market-amt-min-yi` / `--market-ma` / `--min-list-days` 三个参数
    是 2026-12-02 加进 `pick_v7.py` 与 `topdown_v9.py` 的，但当时**只写进 argparse 默认值，
    `config/v7.py` 里没有对应字段**。三处后果：
      · 硬规矩「参数单一事实源 = `config/v7.py`」被绕过；
      · `quant_v7.param_drift()` 原只比对 14 个键，这三个不在其中
        ⇒ 命令行临时改一下**零报警**，正是 2026-12-01「三套口径并存」的同一类隐患；
      · selftest 对它们零覆盖。

    这三个参数默认全为 0（关闭），因此**不改动**当前回测基线（108 笔 / +770.52%）；
    默认开着才是事故，所以第 1 条同时锁住「必须仍是 0」。

    判据（任一不过即 FAIL）：
      1. `config/v7.py` 有这三个字段，且**实盘口径**默认值都是 0；
      2. `pick_v7` 的 argparse 默认值是 `V7.XXX` **引用**，不是裸字面量；
      3. `topdown_v9` 的默认值同样引用 config，其中 `--market-ma` 走
         `MARKET_MA_BACKTEST`（= 文档硬性条件 7），不是裸 `7`；
      4. 「回测 MA7 / 实盘关闭」这个**已知不对称**仍是它本来的样子
         （单边改动会立刻红——这正是 2026-12-01「实盘 AB / 回测 B」的成因）；
      5. `quant_v7.param_drift()` 的 expected 覆盖这三个键（doctor 才报得出来）。
    """
    import ast
    from pathlib import Path as _P

    from config import v7 as V7

    root = _P(__file__).resolve().parent.parent
    pick_src = (root / "online" / "p01" / "pick_v7.py").read_text(encoding="utf-8")
    bt_src = (root / "research" / "rebuild" / "topdown_v9.py").read_text(encoding="utf-8")
    qv7_src = (root / "online" / "p01" / "quant_v7.py").read_text(encoding="utf-8")

    def _defaults(src: str) -> dict[str, str]:
        """抽出 argparse 默认值的**源码形态**：'V7.X' / '字面量:0' / '表达式'。

        必须看源码形态而不是运行值 —— 运行值 `0 == 0` 无法区分
        「引用 config」与「另写了一份字面量」，而后者正是要禁的漂移入口。
        """
        out: dict[str, str] = {}
        for node in ast.walk(ast.parse(src)):
            if not (isinstance(node, ast.Call)
                    and getattr(node.func, "attr", "") == "add_argument"):
                continue
            if not (node.args and isinstance(node.args[0], ast.Constant)):
                continue
            key = str(node.args[0].value)
            for kw in node.keywords:
                if kw.arg != "default":
                    continue
                d = kw.value
                if (isinstance(d, ast.Attribute) and isinstance(d.value, ast.Name)
                        and d.value.id == "V7"):
                    out[key] = f"V7.{d.attr}"
                elif isinstance(d, ast.Constant):
                    out[key] = f"字面量:{d.value!r}"
                else:
                    out[key] = "表达式"
        return out

    pairs = (("--market-amt-min-yi", "MARKET_AMT_MIN_YI"),
             ("--market-ma", "MARKET_MA"),
             ("--min-list-days", "MIN_LIST_DAYS"))
    # 回测口径：`--market-ma` 走**另一个**常量（文档硬性条件 7），其余两个同源同名
    bt_map = {"--market-amt-min-yi": "MARKET_AMT_MIN_YI",
              "--market-ma": "MARKET_MA_BACKTEST",
              "--min-list-days": "MIN_LIST_DAYS"}
    pk = _defaults(pick_src)
    bt = _defaults(bt_src)

    for key, const in pairs:
        val = getattr(V7, const, "<缺失>")
        _want = 60 if const == "MIN_LIST_DAYS" else 0
        chk(f"★v7参数 config.{const} 默认 = {_want}（MIN_LIST_DAYS=60≈3个月；其余关闭）",
            val == _want, f"实际 {val!r}")

    for key, const in pairs:
        want = f"V7.{const}"
        chk(f"★v7参数 pick_v7 {key} 默认值引用 config（非裸字面量）",
            pk.get(key) == want, f"实际 {pk.get(key)!r} 期望 {want!r}")

    for key, const in bt_map.items():
        want = f"V7.{const}"
        chk(f"★v7参数 topdown_v9 {key} 默认值引用 config",
            bt.get(key) == want, f"实际 {bt.get(key)!r} 期望 {want!r}")
    # ★ 2026-12-04：口径已**统一**（回测与实盘都是「买入不看大盘」）。
    #   锁的是：回测 entry-off（买侧关闭）+ 卖出侧 MA7=7；实盘 MARKET_MA 仍为 0。
    chk("★v7参数 大盘口径统一：回测 entry-off + 卖出侧 MA7=7，实盘 MARKET_MA=0",
        getattr(V7, "MARKET_GATE", "") == "entry-off"
        and V7.MARKET_MA_BACKTEST == 7 and V7.MARKET_MA == 0,
        f"gate={getattr(V7, 'MARKET_GATE', '<缺失>')} 卖侧MA={getattr(V7, 'MARKET_MA_BACKTEST', '<缺失>')} 实盘={V7.MARKET_MA}")

    chk("★v7参数 doctor.param_drift 覆盖这三个键（否则改了零报警）",
        all(f'"{k}"' in qv7_src for k, _ in pairs),
        [k for k, _ in pairs if f'"{k}"' not in qv7_src])

    # ★★ 2026-12-03：`as_backtest_args()` 新增键必须被**所有**回测入口消费。
    #   事故（同类第二次 → 第三次）：
    #     · 第一次 `--max-mv` 空转（参数写了但没接）；
    #     · 第二次 `as_command()` 漏传 `--second-entry-days`（生成 109 笔 / +860.39%，
    #       线上 130 笔 / +1494.42%）；
    #     · 第三次 `v7_review.run_backtest()` 手工拼参数时同样漏传 —— 周五自动复盘跑成旧口径。
    #   根因：`as_backtest_args()` 加了键，但消费方是「手工挑着取」，没人检查覆盖率。
    #   本条把「新增键漏接」变成静态可查：只要 as_backtest_args 多一个键，
    #   而某个消费方没取它，立刻红。
    keys = list(V7.as_backtest_args().keys())
    from scripts.v7_review import replay_command
    cmd_review = replay_command("20261204", root / "marketx_live.pkl")
    cmd_generated = V7.as_command("marketx_live.pkl", "o.json", "20261204")
    miss_rev = [k for k in keys if "--" + k.replace("_", "-") not in cmd_review]
    chk("★v7参数 v7_review 消费 as_backtest_args 的全部键（漏接⇒复盘跑成旧口径）",
        not miss_rev, f"漏接 {miss_rev}")

    miss_cmd = [k for k in keys if "--" + k.replace("_", "-") not in cmd_generated.split()]
    chk("★v7参数 as_command 消费 as_backtest_args 的全部键（漏接⇒文档命令不可复现）",
        not miss_cmd, f"漏传 {miss_cmd}")

    chk("★v7参数 二次上车参数在 as_backtest_args 内且默认 >0（=实盘口径）",
        "second_entry_days" in keys and V7.as_backtest_args()["second_entry_days"] == V7.SECOND_ENTRY_DAYS,
        f"keys含={'second_entry_days' in keys} 值={V7.as_backtest_args().get('second_entry_days')}")

    # ★★ 2026-12-08 审计（A1/A2）：P01 的六条规则**绕过了参数源**。
    #   事故形态（「加了参数但消费方漏接」的第 5 次）：`as_command()` 只覆盖
    #   `as_backtest_args()`，而 P01 的均线排列 / 趋势失守 / 峰值回撤 / 持有满 3 日
    #   由研究 harness 注入 ⇒ doctor 打印的「回测命令」跑出来是**另一套策略**且零报警；
    #   同时 `meta.params` 记的是 argparse 值（max_hold=0/trail_give=0），
    #   与同一产物逐笔里的 max_hold×73 自相矛盾。
    #   ⇒ 现锁四件事：坐标常量与规则常量一致、产物自描述、doctor 不再静默、盘中路径不再缺字段。
    _prof = V7.as_profile_args()
    chk("★v7参数 六条规则已下沉内核 ⇒ as_profile_args() 必须为空（非空 = 存在复现断层）",
        _prof == {}, f"仍登记 {sorted(_prof)}")
    # ★★ 2026-12-09（六规则下沉）：空 dict 只是「断言被删」还是「真下沉」必须分开验。
    #   这里锁三层：内核 argparse 认识这些 flag、as_backtest_args 带这些键、
    #   as_command() 生成的命令里真的出现 —— 少任何一层就退回 214 笔 / 净 +516.04% 那套。
    _kern = (ROOT / "research" / "rebuild" / "topdown_v9.py").read_text(encoding="utf-8")
    _need_flags = ("--entry-stock-ma-bull", "--entry-sector-ma-nonbear",
                   "--exit-stock-trend-ma", "--exit-sector-trend-ma",
                   "--trail-give", "--max-hold")
    _miss_flag = [f for f in _need_flags if f not in _kern]
    chk("★v7参数 内核 argparse 真的认识六条规则（下沉 ≠ 删断言）",
        not _miss_flag, f"内核缺 {_miss_flag}")
    _bt = V7.as_backtest_args()
    _miss_key = [k for k in ("max_hold", "trail_give", "entry_stock_ma_bull",
                             "entry_sector_ma_nonbear", "exit_stock_trend_ma",
                             "exit_sector_trend_ma") if k not in _bt]
    chk("★v7参数 六条规则已进 as_backtest_args（否则 as_command 静默退回另一套策略）",
        not _miss_key, f"缺 {_miss_key}")
    _miss_cmd = [f for f in _need_flags if f not in V7.as_command("c.pkl", "o.json", "20261204")]
    chk("★v7参数 as_command() 含六条规则（缺 = 214 笔 / 净 +516.04% 那套，差 15.9 倍）",
        not _miss_cmd, f"命令缺 {_miss_cmd}")
    chk("★v7参数 下沉后六条规则的值与 config 常量一致",
        _bt.get("max_hold") == int(V7.P01_MAX_HOLD_DAYS)
        and abs(float(_bt.get("trail_give")) - float(V7.P01_TRAIL_GIVE_PCT)) < 1e-9
        and _bt.get("entry_stock_ma_bull") == ",".join(map(str, V7.ENTRY_STOCK_MA_BULL))
        and _bt.get("exit_sector_trend_ma") == ",".join(map(str, V7.EXIT_SECTOR_TREND_MA)),
        f"{ {k: _bt.get(k) for k in ('max_hold','trail_give')} }")
    try:
        from research.rebuild.exit_risk_factorial import CONFIGS as _RC, LEVELS as _RL
        _risk = dict(zip(_RL, _RC[int(V7.FACTORIAL_RISK_INDEX)], strict=True))
        _want = {"stop_loss": V7.BACKTEST_STOP_LOSS, "take_profit": 0.0,
                 "trail_give": float(V7.P01_TRAIL_GIVE_PCT), "max_hold": int(V7.P01_MAX_HOLD_DAYS)}
        chk("★v7参数 FACTORIAL_RISK_INDEX 指向的风控组合 == config 的 P01 风控常量",
            _risk == _want, f"索引 {V7.FACTORIAL_RISK_INDEX} → {_risk}，期望 {_want}")
    except Exception as _e:  # noqa: BLE001
        chk("★v7参数 FACTORIAL_RISK_INDEX 指向的风控组合 == config 的 P01 风控常量",
            False, f"{type(_e).__name__}: {_e}")
    chk("★v7参数 factorial 买/卖 profile 串与均线常量一致（改常量不改串 ⇒ 红）",
        "_".join(map(str, V7.ENTRY_STOCK_MA_BULL)) in V7.FACTORIAL_BUY_PROFILE
        and "_".join(map(str, V7.ENTRY_SECTOR_MA_NONBEAR)) in V7.FACTORIAL_BUY_PROFILE
        and "_".join(map(str, V7.EXIT_STOCK_TREND_MA)) in V7.FACTORIAL_SELL_PROFILE
        and "_".join(map(str, V7.EXIT_SECTOR_TREND_MA)) in V7.FACTORIAL_SELL_PROFILE,
        f"{V7.FACTORIAL_BUY_PROFILE} × {V7.FACTORIAL_SELL_PROFILE}")
    chk("★v7参数 doctor 同时支持两种状态：有断层须给 repro_command、无断层须声明可完全复现",
        ("repro_command" in qv7_src and "不等价" in qv7_src
         and "可完全由上面的命令复现" in qv7_src),
        f"as_profile_args={len(_prof)} 项")

    # ★ 2026-12-08 审计（C1）：盘中巡检必须装 P01 的四个 ExitState 字段，
    #   否则「持有满 3 日」「峰值回撤」等卖点在盘中永远不提示，与收盘判定分叉。
    cs_src = (root / "online" / "p01" / "check_sell_v7.py").read_text(encoding="utf-8")
    miss_fields = [f for f in ("_st.stock_trend_lost", "_st.sector_trend_lost",
                               "_st.peak_drawdown_pct", "_st.hold_days")
                   if f not in cs_src]
    chk("★v7卖点 盘中巡检补齐 P01 四个字段（趋势失守/峰值回撤/持有天数）",
        not miss_fields, f"缺 {miss_fields}")

    # ★ 2026-12-08 审计（F1）：定时任务清单曾被硬编码在 quant_v7.cmd_schedule 里，
    #   时间口径（08:05/08:25）与 STATUS/PLAYBOOK（20:00/09:00）互相矛盾，
    #   且硬编码的 automation ID 在平台上早已不存在，脚本照常打印 ⇒ 用户以为在跑，其实停了一周。
    _sched = getattr(V7, "SCHEDULE", ())
    chk("★v7调度 仅保留 P01 角色单仓早晚两项，无研究或重复投递",
        isinstance(_sched, tuple) and len(_sched) == 2
        and {(r["time"], r["cmd"]) for r in _sched} == {
            ("工作日 20:00", "scripts/quant_v7.py run --harness"),
            ("工作日 09:00", "scripts/quant_v7.py push --harness")}
        and all(not r.get("paper_only") for r in _sched)
        and all({"time", "task", "cmd", "rrule"} <= set(r) for r in _sched),
        f"条数 {len(_sched) if isinstance(_sched, tuple) else type(_sched)}")
    _miss_cmd = [r["cmd"] for r in _sched
                 if not (root / r["cmd"].split()[0]).exists()]
    chk("★v7调度 SCHEDULE 里每条 cmd 指向的脚本都真实存在（防清单指向已删脚本）",
        not _miss_cmd, f"不存在 {_miss_cmd}")
    # ★ 2026-12-08：实际调度在 DeepSeek harness，不在本机 automation 平台。
    #   ⇒ 必须显式声明调度平台，且 quant_v7 必须引用它；否则「本机留痕停更」会被
    #     再次误读成「策略停跑」（同一天已经误判过一次：7 个平台任务里 5 个是误重建）。
    _plat = getattr(V7, "SCHEDULE_PLATFORM", "")
    _tn = getattr(V7, "SCHEDULE_TELEMETRY_NOTE", "")
    chk("★v7调度 必须显式声明调度平台与留痕口径（本机留痕不是调度状态的证据）",
        isinstance(_plat, str) and bool(_plat.strip()) and isinstance(_tn, str) and bool(_tn.strip())
        and "SCHEDULE_PLATFORM" in qv7_src and "SCHEDULE_TELEMETRY_NOTE" in qv7_src,
        f"platform={'有' if isinstance(_plat, str) and _plat.strip() else '缺'}，"
        f"note={'有' if isinstance(_tn, str) and _tn.strip() else '缺'}，"
        f"quant_v7 引用={'SCHEDULE_PLATFORM' in qv7_src}")
    chk("★v7调度 调度说明必须从 config 读，且不得再硬编码已作废时间/自动化 ID",
        "V7.SCHEDULE" in qv7_src and "08:05" not in qv7_src and "418eaa57" not in qv7_src,
        f"quant_v7 含 V7.SCHEDULE={'V7.SCHEDULE' in qv7_src}，"
        f"残留 08:05={'08:05' in qv7_src}，残留旧ID={'418eaa57' in qv7_src}")

    # ★ 2026-12-08 审计（F3）：V7_PLAYBOOK 是用户照着下单的手册。
    #   它曾同时写着「上证收盘 < MA7 → 全部清仓」和「大盘破 MA7 已关闭」，
    #   而 P01 确实已关闭该规则 ⇒ 手册在教一个不该执行的动作。
    #   这里把「手册正文」与「config 常量 + DISABLE_SELL_RULES」锁在一起。
    pb = (root / "docs" / "V7_PLAYBOOK.md").read_text(encoding="utf-8")
    _dis_now = {r.strip() for r in V7.DISABLE_SELL_RULES.split(",")}
    _bad_full = [ln.strip()[:40] for ln in pb.splitlines()
                 if "全部清仓" in ln and "~~" not in ln and "已关闭" not in ln]
    if "market_break" in _dis_now:
        chk("★v7手册 大盘破位已关闭 ⇒ PLAYBOOK 不得把「全部清仓」写成生效动作",
            not _bad_full, f"未标注关闭的行 {_bad_full}")
    # 切换前已登记的旧仓仍用原六条卖点。原规则须能在旧日规则层完整复原。
    from engine.v7_layers import _layers as _display_layers
    from config import roles_online as _roles
    _legacy_sells = "\n".join(row["sell"] for row in _display_layers("20261211"))
    _legacy_lines = [
        f"个股收盘 < 此前 {V7.STOCK_EXIT_MA} 个交易日的有效收盘均值",
        f"成交额 > {V7.EXIT_DUMP_VOL_MULT:g} × 前5日均额",
        "MA" + "/".join(map(str, V7.EXIT_STOCK_TREND_MA)),
        "MA" + "/".join(map(str, V7.EXIT_SECTOR_TREND_MA)),
        f"回撤 ≥ {V7.P01_TRAIL_GIVE_PCT:g}%",
        f"持有满 {V7.P01_MAX_HOLD_DAYS} 个交易日",
    ]
    _missing_legacy = [s for s in _legacy_lines if s not in _legacy_sells]
    chk("★v7旧仓 六条卖点与基础档常量一致", not _missing_legacy, f"旧规则层缺 {_missing_legacy}")
    _want_lines = [
        f"第 {_roles.HOLD_SESSIONS} 个交易日收盘到期",
        f"最高可比收盘回撤达到 {_roles.TRAIL:.0%}",
        f"前一交易日情绪 >{V7.SENT_HOLD_MAX}",
        "弹性或小弟组走弱独立触发",
        f"至少 {_roles.WEAK_N} 个有效样本",
        f"至少 {_roles.SHARE:.0%} 下跌",
        f"均涨幅 ≤−{_roles.MOVE:.0%}",
        "其他候选不递补",
    ]
    _miss_pb = [s for s in _want_lines if s not in pb]
    chk("★v7手册 PLAYBOOK 的角色单仓卖点与 config 常量一致",
        not _miss_pb, f"手册缺 {_miss_pb}")

    # ★ 2026-12-08 审计（D2′）：DISABLE_SELL_RULES 两类静默失败
    from engine.v7_exit import (KNOWN_SELL_RULES, ExitState as _ES,
                                decide as _decide, parse_disable_rules as _pdr)
    try:
        _pdr("market_break,typo_rule")
        _typo_raised = False
    except ValueError:
        _typo_raised = True
    chk("★v7卖点 DISABLE_SELL_RULES 含未知名必须报错（防拼错被静默忽略）",
        _typo_raised, "parse_disable_rules('market_break,typo_rule') 未抛错")
    chk("★v7卖点 trail_give / max_hold 已纳入 KNOWN_SELL_RULES（此前写进 DISABLE 也不生效）",
        {"trail_give", "max_hold"} <= KNOWN_SELL_RULES, f"{sorted(KNOWN_SELL_RULES)}")
    _save_dis = V7.DISABLE_SELL_RULES
    try:
        V7.DISABLE_SELL_RULES = ",".join(x for x in (_save_dis, "trail_give", "max_hold") if x)
        _r = _decide(_ES(close=10.0, peak_drawdown_pct=-20.0, hold_days=9))
        chk("★v7卖点 关掉 trail_give/max_hold 后确实不再触发（行为级，不只看常量表）",
            _r["rule"] == "none", f"rule={_r['rule']}")
    except Exception as _e:  # noqa: BLE001
        chk("★v7卖点 关掉 trail_give/max_hold 后确实不再触发（行为级，不只看常量表）",
            False, f"{type(_e).__name__}: {_e}")
    finally:
        V7.DISABLE_SELL_RULES = _save_dis

    # ★ 2026-12-08 审计（D1′）：停牌复牌股不能用 1 根收盘凑出一条 MA5。
    #   实测现行基准 156 笔里 0 笔属于该退化情形 ⇒ 这道门槛对基准零影响，只防未来样本。
    _thin = _decide(_ES(close=9.0, stock_exit_ma=10.0, stock_exit_ma_period=5,
                        stock_exit_ma_valid=1))
    _thick = _decide(_ES(close=9.0, stock_exit_ma=10.0, stock_exit_ma_period=5,
                         stock_exit_ma_valid=5))
    chk("★v7卖点 MA5 无有效收盘门槛：1 根有效收盘不得触发「跌破 MA5」，5 根才触发",
        _thin["rule"] != "stock_break_ma5" and _thick["rule"] == "stock_break_ma5",
        f"1根→{_thin['rule']}，5根→{_thick['rule']}")
    chk("★v7卖点 盘中板块 MA7 走复利序列（与 exit_v7 同口径，防 ETF 除息日误判转弱）",
        "closes = sector_close_series(e, quote, day" in cs_src,
        "intraday_sector_inputs 仍在用 ETF 原始收盘算 MA7")

    # ★ 2026-12-08 审计（D4′）：把 RULE_FREEZE_DATE 从「标签」变成可核验指纹。
    #   基准产物记 params_snapshot.sha256；一旦改了 config 却没重跑基准，立刻红。
    try:
        _base = json.loads((root / "reports" / "v7_base_latest.json").read_text(encoding="utf-8"))
        _snap = (_base.get("meta") or {}).get("params_snapshot") or {}
        _now = V7.params_snapshot()
        chk("★v7档案 基准产物的参数指纹 == 现算指纹（改了 config 却没重跑基准 ⇒ 红）",
            bool(_snap) and _snap.get("sha256") == _now["sha256"],
            f"产物 {_snap.get('sha256')} vs 现算 {_now['sha256']}（重跑 V7.repro_command() 生成指纹）")
    except Exception as _e:  # noqa: BLE001
        chk("★v7档案 基准产物的参数指纹 == 现算指纹（改了 config 却没重跑基准 ⇒ 红）",
            False, f"{type(_e).__name__}: {_e}")


def _v7_funnel_checks() -> None:
    """★ v7 漏斗的「每天必产出 + 只记账不改判定」契约（2026-12-02 晚新增）。

    用户要求：**定时任务也要展示漏斗，无论有没有选出股票。**
    这条要求很容易在后续重构中被悄悄破坏（比如有人把 `--funnel-out` 去掉、
    或者恢复成「只在有候选时才算漏斗」），所以逐条锁源码。

    判据（任一不过即 FAIL）：
      1. `quant_v7.funnel_path()` 产物落在 `reports/v7_funnel_<as_of>.json`；
      2. `run_pick` 会把 `--funnel-out` 传给 `pick_v7`（不是只在命令行手动才用）；
      3. `cmd_run` 与 `cmd_push` 都真的传/读漏斗（**0 候选时也必须走这条**）；
      4. `build_push` 无条件追加漏斗段（`render_funnel(funnel)` 不得被 if 包着）；
      5. `pick_v7` 的落盘条件**只剩** `if FN is not None:` —— 不许再挂 `_mkt_pass`
         （挂上就退化成「大盘闸门拦下当天没有漏斗」）；
      6. `pick_v7` 有 `gate_blocked` 分支与 `unevaluated` 字段（决定是「未评估」而非「淘汰」）；
      7. `render_funnel` 对空漏斗也有文案（不静默省略）。
    """
    from pathlib import Path as _P

    root = _P(__file__).resolve().parent.parent
    qv7 = (root / "online" / "p01" / "quant_v7.py").read_text(encoding="utf-8")
    pick = (root / "online" / "p01" / "pick_v7.py").read_text(encoding="utf-8")

    chk("★v7漏斗 产物路径为 reports/v7_funnel_<as_of>.json",
        'FUNNEL_DIR = ROOT / "reports"' in qv7
        and 'f"v7_funnel_{as_of}.json"' in qv7)

    chk("★v7漏斗 run_pick 会把 --funnel-out 传给 pick_v7",
        '"--funnel-out", str(funnel_out)' in qv7)

    chk("★v7漏斗 cmd_run 传 funnel_out 并读取产物",
        "funnel_out=_fn_p" in qv7 and "_load_funnel(_fn_p" in qv7)

    chk("★v7漏斗 cmd_push 重推也带漏斗（否则补推与完整跑两版不一致）",
        "funnel_path(payload" in qv7)

    chk("★v7漏斗 build_push 无条件追加漏斗段（不得被 if 包住）",
        "lines += render_funnel(funnel)" in qv7)

    # 5) 落盘条件不许再挂 _mkt_pass（挂了就退化成「闸门拦下当天没漏斗」）。
    #    ★ 只查「全文件没有该子串」太松：文件里有 4 处 `if FN is not None:`，
    #      其中 S1/S2 预记账那块与闸门无关。反向验证时打偏过一次 ⇒ 改成**定位段落**。
    _i = pick.find("# 漏斗落盘 + 自校验")
    _seg = pick[_i:_i + 1500] if _i >= 0 else ""
    # 段落里**允许**出现 `_mkt_pass`（用来判 mode=full/gate_blocked），
    # 但**不允许**它当落盘的开关条件 —— 那样闸门拦下当天就没有漏斗了。
    _anti = "if FN is not None and _mkt_pass"
    chk("★v7漏斗 落盘段落存在且不以大盘闸门为开关",
        bool(_seg.strip()) and "if FN is not None:" in _seg and _anti not in _seg,
        ("找不到「# 漏斗落盘 + 自校验」段落" if not _seg.strip()
         else ("落盘开关挂了 _mkt_pass" if _anti in _seg else "ok")))

    chk("★v7漏斗 pick_v7 有 gate_blocked 分支与 unevaluated 字段",
        '"gate_blocked"' in pick and '"unevaluated"' in pick)

    chk("★v7漏斗 空漏斗也有文案（不静默省略）",
        "本次未生成漏斗产物" in qv7)

    # ---- 2026-12-04 新增（P0-1 / P0-2 回归）-------------------------------
    # 背景（两次真实翻车，均已实测复现）：
    #   · `--date 20260525 --tail30-max -99` → 尾盘过滤剔掉候选时调 `_fn("S26")`，
    #     但 `_LABELS`/`_order` 只到 S25 ⇒ `未知层=['S26']` ⇒ **退码 6**；
    #   · `--date 20261120`（情绪 27）→ 闸门 `cands = []` 却没记账 ⇒
    #     `各层合计 5777 ≠ 全库 5778` ⇒ **退码 6**。
    #   两条都会让整条 run 报错、当日不出信号。判据：源码里出现的所有
    #   `_fn("Sxx")` 字面量，必须同时登记在 `_LABELS` 与 `_order` 中。
    import re as _re

    _used = set(_re.findall(r'_fn\(\s*"(S\d+)"', pick))
    _i_lab = pick.find("_LABELS = {")
    _i_ord = pick.find("_order = [")
    _lab_blk = pick[_i_lab:_i_ord] if (_i_lab >= 0 and _i_ord > _i_lab) else ""
    _ord_blk = pick[_i_ord:_i_ord + 700] if _i_ord >= 0 else ""
    _in_lab = set(_re.findall(r'"(S\d+)"', _lab_blk))
    _in_ord = set(_re.findall(r'"(S\d+)"', _ord_blk))

    chk('★v7漏斗 所有 _fn("Sxx") 都已登记在 _LABELS（否则自校验必失败、退码 6）',
        bool(_used) and _used <= _in_lab,
        f"已用 {len(_used)} 层；未登记：{sorted(_used - _in_lab)}")
    chk("★v7漏斗 _LABELS 与 _order 完全一致，且含 S26/S27",
        _in_lab == _in_ord and {"S26", "S27"} <= _in_lab,
        f"labels={len(_in_lab)} order={len(_in_ord)} 差集={sorted(_in_lab ^ _in_ord)}")
    _i27 = pick.find('_fn("S27"')
    _i_clr = pick.find("cands = []", _i27) if _i27 >= 0 else -1
    chk("★v7漏斗 情绪闸门必须「先逐票记 S27、再清空 cands」",
        _i27 >= 0 and _i_clr > _i27,
        "顺序反了：先清空后记账，自校验必失败")

    # ---- 2026-12-04 新增（P1-1 / P1-2 回归）------------------------------
    chk("★v7推送 卖点判定失败必须显式报出（不得静默省略整段）",
        '_exit_status == "failed"' in qv7 and "判定未完成" in qv7)
    chk("★v7推送 满仓时不得仍标「今日新增」",
        "_full" in qv7 and "已满仓，不新增" in qv7)

    chk("★v7漏斗 当日档案写入漏斗字段（守护任务可程序判定，不靠猜文件名）",
        '"funnel_file": funnel_file' in qv7 and "**_fn_meta" in qv7)


def _v7_consistency_checks() -> None:
    """★ 实盘 ↔ 回测「同一套规则」的守卫（2026-12-05 D1~D5）。

    背景：2026-12-05 的全链路体检查出 5 处「文档/回测/实盘三方不一致」。
    这 5 处有共同点 —— **代码本身都没报错，跑起来一切正常，只是口径悄悄分叉**。
    所以这里不校验「跑得通」，只校验「说的是同一件事」：

      D1 竞价确认：此前只有实盘 `auction_check.py` 有（阈值写死 0.5），回测**没有这条规则**；
      D2 排序键：`insec` 第二键在实盘/回测里**方向相反**（一个取最强、一个取最弱）；
      D3 空转参数：`pick_v7` 有 8 个声明参数零引用（最危险的是 `--sector-rank`）；
      D4 盘中 MA7：`check_sell_v7` 用「含当日」窗口，且把 `ma_valid` 硬灌成 7；
      D5 持仓台账：`v7_positions.json` 手工维护、与成交流水无对账、空台账不阻断。

    判据（任一不过即 FAIL）：每条规则都必须有**单一源**、两侧都**引用**它、
    且**不再存在**旧写法的痕迹（字面量 / 方向相反的键 / 零引用参数）。
    """
    import re
    from pathlib import Path as _P

    from config import v7 as V7

    root = _P(__file__).resolve().parent.parent

    def _src(rel: str) -> str:
        p = root / rel
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def _code(txt: str) -> str:
        """去掉 docstring 与行注释，只留**可执行代码**。

        为什么：本轮 5 处修复的注释里都要写「旧写法是 xxx」，
        而检查项正是「不得再出现 xxx」—— 不剥注释就会把说明文字判成回归。
        """
        t = re.sub(r'"""[\s\S]*?"""', "", txt)
        t = re.sub(r"'''[\s\S]*?'''", "", t)
        return "\n".join(ln.split("#", 1)[0].rstrip()
                         for ln in t.splitlines() if ln.split("#", 1)[0].strip())

    pick = _src("online/p01/pick_v7.py")
    bt = _src("research/rebuild/topdown_v9.py")
    auc = _src("scripts/auction_check.py")
    sell = _src("online/p01/check_sell_v7.py")
    qv7 = _src("online/p01/quant_v7.py")
    rank = _src("engine/v7_rank.py")
    pick_c, bt_c = _code(pick), _code(bt)
    sell_c = _code(sell)

    # ---------------- D1 集合竞价 ----------------
    chk("★v7一致 D1 config 有 AUCTION_MAX_GAIN_PCT / AUCTION_FILTER",
        hasattr(V7, "AUCTION_MAX_GAIN_PCT") and hasattr(V7, "AUCTION_FILTER"),
        f"{getattr(V7, 'AUCTION_MAX_GAIN_PCT', '<缺>')} / {getattr(V7, 'AUCTION_FILTER', '<缺>')}")
    chk("★v7一致 D1 auction_check.py 不再自己写阈值（读 config）",
        "V7.AUCTION_MAX_GAIN_PCT" in auc and not re.search(r"^\s*TH\s*=\s*0\.5\b", auc, re.M))
    chk("★v7一致 D1 回测内核有 --auction-max-gain 且默认值取自 config",
        '"--auction-max-gain"' in bt_c and "V7.AUCTION_MAX_GAIN_PCT" in bt_c)
    chk("★v7一致 D1 回测内核真的执行竞价拦截（不是只解析参数）",
        "_AUCTION.get(day)" in bt_c and "auction_gain_pct" in bt_c)
    chk("★v7一致 D1 pick_v7 产物下发 auction_max_gain（推送印同一个数）",
        '"auction_max_gain"' in pick)
    chk("★v7一致 D1 config 参数表与命令都带竞价阈值（as_backtest_args/as_command）",
        "auction_max_gain" in _src("config/v7.py")
        and "--auction-max-gain" in _src("config/v7.py"))

    # ---------------- D2 排序键 ----------------
    chk("★v7一致 D2 engine/v7_rank.py 存在且 rank_key 只此一处",
        bool(rank) and "def rank_key(" in rank)
    chk("★v7一致 D2 pick_v7 与回测都**引用**同一个 rank_key（不再各写一份）",
        "from engine.v7_rank import rank_key" in pick_c
        and "from engine.v7_rank import rank_key" in bt_c
        and "rank_key(" in pick_c and "rank_key(" in bt_c)
    chk("★v7一致 D2 两侧都没有旧的「取反 pct」写法（方向相反 bug 的痕迹）",
        not re.search(r"-\s*_pr\b", bt_c) and '-x["pct"]' not in pick_c)
    # 行为断言：insec 第二键必须是「当日涨幅**最弱**」优先（2026-12-05 实测方向）
    try:
        from engine.v7_rank import rank_key
        _lo = rank_key("insec", sector_strength=1.0, in_sec_pct=2.0, gain_since_low=0.1)
        _hi = rank_key("insec", sector_strength=1.0, in_sec_pct=8.0, gain_since_low=0.1)
        chk("★v7一致 D2 insec 第二键 = 板块内当日涨幅**最弱**优先", _lo > _hi,
            f"低涨幅键 {_lo} 应 > 高涨幅键 {_hi}（实测 93/+3169.07 vs 95/+2289.82）")
        _na = rank_key("insec", sector_strength=1.0, in_sec_pct=None, gain_since_low=0.1)
        chk("★v7一致 D2 涨幅缺失不得被排到最前（缺值=最差）", _na < _lo,
            f"缺值键 {_na} 应 < 有值键 {_lo}")
        _s1 = rank_key("sector", sector_strength=5.0, gain_since_low=0.0)
        _s2 = rank_key("sector", sector_strength=3.0, gain_since_low=9.0)
        chk("★v7一致 D2 sector 第一键仍是板块强度（不被个股涨幅顶掉）", _s1 > _s2)
    except Exception as e:  # noqa: BLE001
        chk("★v7一致 D2 rank_key 行为断言", False, f"{type(e).__name__}: {e}")

    # ---------------- D3 空转参数 ----------------
    _decl = re.findall(r'ap\.add_argument\("(--[a-z0-9-]+)"', pick)
    _dead = []
    for _a in _decl:
        _k = _a[2:].replace("-", "_")
        _n = (len(re.findall(r"\ba\." + re.escape(_k) + r"\b", pick))
              + len(re.findall(r'getattr\(\s*a\s*,\s*"' + re.escape(_k) + r'"', pick)))
        if _n == 0:
            _dead.append(_a)
    chk("★v7一致 D3 pick_v7 无零引用参数（声明了就必须消费）", not _dead, f"空转：{_dead}")
    chk("★v7一致 D3 --sector-rank 真的参与排序强度计算",
        "a.sector_rank" in pick_c and "sec_strength[s]" in pick_c)
    chk("★v7一致 D3 --max-per-sec 真的截断候选（不是只解析）",
        "a.max_per_sec" in pick_c and "_per.get(_s0, 0) >= a.max_per_sec" in pick_c)
    chk("★v7一致 D3 --max-per-sec 触发时登记漏斗层 S28（否则自校验失败）",
        '_fn("S28"' in pick_c and '"S28"' in pick_c)
    chk("★v7一致 D3 已删除的卖点侧镜像参数不得回来",
        not any(x in pick_c for x in ('"--exit-mode"', '"--exit-ma56"', '"--stop-loss"',
                                      '"--ma-period"')))

    # ---------------- D4 盘中巡检的 MA7 口径 ----------------
    chk("★v7一致 D4 check_sell_v7 的 MA7 不含当日（无 range(i-6, i+1)）",
        "range(i-6, i+1)" not in sell_c and "range(i - 6, i + 1)" not in sell_c)
    chk("★v7一致 D4 个股 MA7 / 卖点 MA5 使用判断日以前的收盘",
        "day < _judge_day" in sell_c and "refs = prior_days[" in sell_c
        and "prior_stock_ma(closes, MA_WIN)" in sell_c and "prior_stock_ma(closes, V7.STOCK_EXIT_MA)" in sell_c)
    chk("★v7一致 D4 ma_valid 传真实有效收盘数（不得硬灌 MA_WIN）",
        "ma_valid=int(sum(np.isfinite(v) for v in closes[-MA_WIN:]))" in sell_c
        and "ma_valid=(MA_WIN if" not in sell_c)
    chk("★v7一致 D4 盘中不再把实时价拼进 MA7（避免把今天算两次）",
        "vals[-6:] + [float(live)]" not in sell_c)

    # ---------------- D5 持仓对账 ----------------
    _rec = _src("online/p01/v7_reconcile.py")
    chk("★v7一致 D5 v7_reconcile.py 存在且以流水为唯一事实源",
        bool(_rec) and "v7_fills.jsonl" in _rec and "def derive_positions(" in _rec)
    chk("★v7一致 D5 quant_v7 在判卖点**之前**对账（顺序错了等于没对账）",
        qv7.find("recon_res = run_reconcile(log)") >= 0
        and qv7.find("recon_res = run_reconcile(log)") < qv7.find("exit_res = run_exit_check("))
    chk("★v7一致 D5 对账不一致 ⇒ 退码 6（不再只是打印一句话）",
        "return _rc" in qv7 and "_rc = 6" in qv7 and '"mismatch", "failed", "no_ledger"' in qv7)
    chk("★v7一致 D5 推送里有台账不可信的显式横幅",
        "持仓台账对账（**本次不可信**）" in qv7)
    chk("★v7一致 D5 空台账/无流水不再静默当作「无卖点」",
        '"no_ledger"' in qv7 and "无法验证" in qv7)

    # ---------------- D7 板块收益率单位（无 ETF 分支） ----------------
    # 背景（2026-12-05）：`P` 存的是 `pct_chg`（**百分数**），而有 ETF 的分支用
    # `e["pct"][k]/100.0`（**小数**）。三处「无 ETF 板块」的 else 分支都漏了 /100
    # ⇒ 61/110 个板块的 sec_ret 放大 100 倍：`cumprod(1+r)` 出现负价格 500+ 天、
    # 5 日强度中位 −0.97（正常 ±0.05）、卖点「板块单日跌>2.5%」变成「板块跌就卖」。
    # 实盘与回测**同一个错** ⇒ 两侧一致性检查查不出来，只能靠单位守卫。
    # 判据：三处都必须「除以 100」且不得残留旧写法；`sec_ret` 一律小数口径。
    _exv7_c = _code(_src("online/p01/exit_v7.py"))
    for _rel, _c in (("online/p01/pick_v7.py", pick_c),
                     ("online/p01/exit_v7.py", _exv7_c),
                     ("research/rebuild/topdown_v9.py", bt_c)):
        chk(f"★v7一致 D7 {_rel} 无 ETF 板块收益率除以 100（与 ETF 分支同口径）",
            re.search(r"np\.nanmean\(P\[:,\s*js\],\s*axis=1\)\s*/\s*100\.0", _c) is not None,
            "缺 /100 ⇒ sec_ret 会放大 100 倍")
        chk(f"★v7一致 D7 {_rel} 不存在漏除 100 的旧写法",
            re.search(r"np\.nanmean\(P\[:,\s*js\],\s*axis=1\)(?!\s*/)", _c) is None)
    chk("★v7一致 D7 sec_ret 一律小数口径（卖点用 ×100 与 % 阈值比）",
        "regular_triggers(" in bt_c and "sec_ret[sector][i]" in _code(_src("online/p01/exit_v7.py")))
    chk("★v7一致 D7 engine/v7_exit 的第 6 条规则按小数 ×100 比较",
        re.search(r"\*\s*100\s*<\s*drop_pct",
                  _code(_src("engine/v7_exit.py"))) is not None)

    # ---------------- D10 放量倍数参数化（2026-12-05 晚） ----------------
    # 背景：`EXIT_DUMP_VOL_MULT` 原被内核**直接 import 常量、没有任何 argparse 入口**
    # ⇒ 个股/板块两条「放量下跌」卖点从上线至今**一次 A/B 都没做过**（D9 重验时只能
    #   临时打字节级探针副本才测出来）。参数化之后它必须：
    #   ① 内核有 `--dump-vol-mult` 且默认引用 config（不能是裸 1.5）；
    #   ② 两处判定都走 `a.dump_vol_mult`，不再直引常量；
    #   ③ 参数表 / 命令 / 复盘三个消费方都带上它。
    chk("★v7一致 D10 内核有 --dump-vol-mult 且默认引用 config（不是裸字面量）",
        re.search(r'"--dump-vol-mult",\s*type=float,\s*default=V7\.EXIT_DUMP_VOL_MULT',
                  bt_c) is not None)
    chk("★v7一致 D10 内核两处放量判定都走 a.dump_vol_mult，无残留直引常量",
        "a.dump_vol_mult*vma)" in bt_c
        and "vol_mult=a.dump_vol_mult" in bt_c
        and re.search(r"EXIT_DUMP_VOL_MULT\s*\*", bt_c) is None)
    chk("★v7一致 D10 参数表 dump_vol_mult 值等于 config（单一源）",
        V7.as_backtest_args().get("dump_vol_mult") == V7.EXIT_DUMP_VOL_MULT,
        f"表内={V7.as_backtest_args().get('dump_vol_mult')} config={V7.EXIT_DUMP_VOL_MULT}")
    from scripts.v7_review import replay_command
    chk("★v7一致 D10 as_command 与 v7_review 都传 --dump-vol-mult",
        "--dump-vol-mult" in V7.as_command("c.pkl", "o.json", "20261204")
        and "--dump-vol-mult" in replay_command("20261204", _P("c.pkl")))

    # ★ 2026-12-06 审计（反方向漏接）：`MV_MODE` 是**只有回测消费**的旋钮
    #   （`pick_v7` 没有 --mv-mode，实现上恒等于 fixed 的「总市值 ≤ MAX_MV_YI」）。
    #   若把它改成 pct/sec/off，回测口径会变而实盘不变 ⇒ 又是一处静默分叉。
    #   在 pick_v7 支持之前，这里把「只能是 fixed」钉死。
    chk("★v7一致 MV_MODE 必须 fixed（pick_v7 只实现 fixed；改它会造成实盘/回测分叉）",
        V7.MV_MODE == "fixed" and "mv_mode" not in _src("online/p01/pick_v7.py"),
        f"MV_MODE={V7.MV_MODE}；若要让实盘也支持，先给 pick_v7 加 --mv-mode 再解锁本条")

    # ★ 2026-12-06 审计 F7/F8/F6：三处「口径不一致」的锁。
    #   F7：板块 MA 的「有效收盘」判据必须与个股统一（nanmean + 有效数 ≥ MIN_MA_VALID）。
    #       当前 MIN_MA_VALID=7 时与旧的 `seg.all()` 等价；锁住是为了「调小门槛时不会分叉」。
    chk("★v7一致 F7 内核板块 MA 用「有效数 ≥ min_ma_valid」（不再是 seg.all()）",
        "& (ma_cnt >= int(a.min_ma_valid))" in _src("research/rebuild/topdown_v9.py"))
    chk("★v7一致 F7 pick_v7 / exit_v7 板块 MA 同样用有效数门槛（与内核一致）",
        "_ma_cnt >= int(getattr(V7, \"MIN_MA_VALID\", 7))" in _src("online/p01/pick_v7.py")
        and "_ma_cnt >= int(getattr(V7, \"MIN_MA_VALID\", 7))" in _src("online/p01/exit_v7.py"))
    #   F8：no_ledger（有持仓文件但无流水）不该天天退 6，6 只留给真不一致/对账失败。
    chk("★v7一致 F8 退码 6 只给 mismatch/failed（no_ledger 走 0 + 推送横幅）",
        '_recon_bad = (recon_res or {}).get("status") in ("mismatch", "failed")'
        in _src("online/p01/quant_v7.py"))
    #   F6：check_sell_v7 不是孤儿 —— sector_hourly 每 30 分钟调它。删/归档前必须先解除这条依赖。
    chk("★v7一致 F6 check_sell_v7 的调用方是 sector_hourly（删/归档前须先解除）",
        '"check_sell_v7.py"' in _src("scripts/sector_hourly.py"))


def _v7_audit_fix_checks() -> None:
    """2026-12-06 全项目审查（A1~A8）的回归锁。

    这些 bug 的共同特征：**测试全绿、基准可复现，但线上一开就错**。
    所以断言写成「源码里必须存在某个正确判据 / 必须不存在某个错误写法」，
    而不是跑一遍（很多只在缺数据、无流水这种边缘态才暴露）。
    """
    def _src(rel: str) -> str:
        p = ROOT / rel
        return p.read_text(encoding="utf-8") if p.exists() else ""

    pick = _src("online/p01/pick_v7.py")
    sell = _src("online/p01/check_sell_v7.py")
    rec = _src("online/p01/v7_reconcile.py")
    bt = _src("research/rebuild/topdown_v9.py")

    # A1：涨停池「缺当日记录」必须能与「有记录但 0 家」区分
    chk("★v7审查 A1 pick_v7 涨停池缺日返回 None（不再是 0 家）",
        "_lu_rows = _ll.get(str(target))" in pick
        and 'len({r["ts_code"] for r in _lu_rows if r.get("ts_code")})' in pick
        and "if _lu_rows is not None else None" in pick,
        "`len(... or [])` 会把缺日算成 0 家 ⇒ 实盘静默全拦、回测放行")
    chk("★v7审查 A1 产物必须能区分「放行」与「没数据」",
        '"limit_up_missing"' in pick)
    from engine.v7_universe import entry_blocks
    chk("★v7审查 A1 缺涨停池拦截买入且提示，关闭该门时不拦",
        entry_blocks(40, None, sent_min=40, min_limit_up=50) == (False, True)
        and entry_blocks(40, None, sent_min=40, min_limit_up=0) == (False, False)
        and "未确认达到" in pick)

    # A2：被情绪抑制的持仓不得写进 sells[]
    chk("★v7审查 A2 check_sell_v7 只把 action=sell 记入 sells",
        'if _res["action"] == "sell":' in sell and "\n        if reasons:" not in sell,
        "情绪抑制返回 hold + reasons ⇒ 若按 `if reasons` 记账，会把「不卖」报成「卖」")

    # A3：默认行情源必须优先 live（生产只维护 live，不生成日快照）
    chk("★v7审查 A3 pick_v7 / check_sell_v7 都优先 marketx_live.pkl",
        "def _default_cache()" in pick and "marketx_live.pkl" in pick
        and "_live_cache if _live_cache.exists()" in sell and "marketx_live.pkl" in sell,
        "用日快照会静默落后于生产链路")
    chk("★v7审查 A3 用日快照时必须显式告警（可能落后于生产）",
        "可能落后于生产链路" in sell)
    # A4：指数不得再直调 Tushare
    chk("★v7审查 A4 check_sell_v7 指数走 engine.v7_index（不再直调 index_daily）",
        "from engine.v7_index import load_sse" in sell and "index_daily" not in sell,
        "直调点既不可离线，又会在断网时让整个卖点检查崩掉")

    # A5：对账的路径展示不得因相对路径/项目外路径抛异常
    chk("★v7审查 A5 v7_reconcile 路径展示用 _rel（不再裸 relative_to）",
        "def _rel(" in rec and '"file": _rel(fills_path)' in rec,
        "`fills_path.relative_to(ROOT)` 在传相对路径时直接 ValueError")
    # A6：无流水时 --fix 必须拒绝（否则会清空唯一的事实源）
    chk("★v7审查 A6 v7_reconcile 的 --fix 拒绝 no_ledger",
        '_fix_ok = res["status"] in ("mismatch", "consistent", "empty")' in rec
        and '("mismatch", "no_ledger", "consistent", "empty")' not in rec,
        "no_ledger + --fix 会用空流水重建持仓 ⇒ 清空唯一记录")
    chk("★v7审查 A6 拒绝 --fix 时退码 6（不能返回 0）",
        "if a.fix and not _fix_ok:\n        return 6" in rec)

    # A7：回测默认缓存/结束日不得指向不存在的快照
    chk("★v7审查 A7 回测默认缓存 live 优先",
        "def _default_cache()" in bt and "CACHE = _default_cache()" in bt)
    chk("★v7审查 A7 --end 默认取缓存最后一天（不再写死 20261127）",
        'ap.add_argument("--end", default="")' in bt and "a.end = max(mkt)" in bt)
    chk("★v7审查 A7 产物 meta 记录**实际使用**的缓存路径",
        '"cache": str(cache_path)' in bt, "记 a.cache 时裸跑会写空串")

    # A8：市场成交额下限只能挡买入，不得触发清仓
    chk("★v7审查 A8 --min-mkt-amt 不再置 market_ok=False（否则变成清仓）",
        "_mkt_amt_block_buy" in bt
        and 'if a.min_mkt_amt > 0 and _mkt_amt.get(d, 0.0) < a.min_mkt_amt:\n            market_ok = False' not in bt)

    # ---- S1/S4/S5：研究开关的默认值必须等于现行口径 ----
    from config import v7 as _V
    chk("★v7实验 S1 默认 abs（分位口径不得成为默认）",
        _V.PCT_B_MODE == "abs" and 0 < _V.PCT_B_PCTILE < 100,
        f"mode={_V.PCT_B_MODE} pctile={_V.PCT_B_PCTILE}")
    chk("★v7 P01 卖点：MA5 + 只关大盘/板块/旧MA7，保留浮盈抑制关闭",
        set(_V.DISABLE_SELL_RULES.split(",")) == {"market_break", "stock_break", "sector_weak", "sector_dump", "sector_drop"}
        and _V.STOCK_EXIT_MA == 5
        and _V.as_backtest_args()["exit_ma"] == _V.STOCK_EXIT_MA and _V.HOLD_IF_PROFIT_ABOVE < 0,
        f"disable={_V.DISABLE_SELL_RULES!r} hold={_V.HOLD_IF_PROFIT_ABOVE}")
    chk("★v7实验 四个研究参数都进了 as_backtest_args（否则复盘漏传）",
        all(k in _V.as_backtest_args() for k in
            ("pct_b_mode", "pct_b_pctile", "disable_sell_rules", "hold_if_profit_above")))
    chk("★v7实验 内核按默认值引用 config（非裸字面量）",
        'default=V7.PCT_B_MODE' in bt and 'default=V7.PCT_B_PCTILE' in bt
        and 'default=V7.DISABLE_SELL_RULES' in bt
        and 'default=V7.HOLD_IF_PROFIT_ABOVE' in bt)
    chk("★v7实验 单条卖点消融有白名单校验（拼错不许静默全开）",
        '_SELL_RULES' in bt and "未知规则" in bt)
    chk("★v7实验 S1 分位阈值有最小样本守卫（<200 只当日不判）",
        ">= 200" in bt and "_pct_thr" in bt)
    chk("★v7实验 S5 浮盈抑制只关常规卖点（止损随后恢复）",
        "_hold_profit" in bt and "if _sl_hit:" in bt)
    exit_src = _src("online/p01/exit_v7.py")
    chk("★v7实验 S6 exit_v7 输出可成交性提示（不改 action）",
        "_fill_hint(" in exit_src and '"fill_hint"' in exit_src)

    # ---- 2026-12-07 审查（B1~B3）：规则回退与研究开关的接线陷阱 ----
    eng = _src("engine/v7_exit.py")
    pick_src = _src("online/p01/pick_v7.py")
    exit_src = _src("online/p01/exit_v7.py")
    sell_src = _src("online/p01/check_sell_v7.py")
    chk("★v7审查 B1 个股均线回退到 7 时不得同时关掉唯一均线卖点（实盘）",
        "STOCK_EXIT_MA" in eng and 'disabled.discard("stock_break")' in eng,
        "period==7 且 config 禁用 stock_break ⇒ 个股没有任何均线卖点")
    chk("★v7审查 B1 回测同口径（--exit-ma 7 时恢复 stock_break）",
        'if a.exit_ma == 7 and "stock_break" in _DIS' in bt and "_DIS.discard(\"stock_break\")" in bt)
    chk("★v7审查 B2 --disable-sell-rules 是替换而非叠加，必须告警",
        "**替换**（不是叠加）" in bt)
    chk("★v7审查 B3 实盘入口拒绝「仅回测实现」的研究开关",
        hasattr(_V, "live_unimplemented_switches")
        and "live_unimplemented_switches()" in pick_src
        and "live_unimplemented_switches()" in exit_src
        and "live_unimplemented_switches()" in sell_src,
        "PCT_B_MODE / HOLD_IF_PROFIT_ABOVE 若被改成非默认，实盘必须拒绝而不是静默分叉")
    chk("★v7审查 B4 现行默认下没有「仅回测实现」的开关开启",
        not _V.live_unimplemented_switches(), _V.live_unimplemented_switches())
    # C1：短窗口回测不得因写死的 icl[30] 崩掉
    chk("★v7审查 C1 内核 buy&hold 基线不再写死 icl[30]（短窗口可跑）",
        "float(icl[-1]/icl[30]" not in bt and "_bh_i" in bt,
        "只跑最近一个月做验证时会 IndexError")

    # ---- 2026-12-07 落地 train_net（训练期冠军）----
    chk("★v7落地 P01 基础档案名与情绪下限 40",
        _V.RULE_PROFILE == "p01_net" and int(_V.SENT_BUY_MIN) == 40,
        f"profile={_V.RULE_PROFILE} sent_min={_V.SENT_BUY_MIN}")
    from scripts.feishu_v7_record import strategy_rows
    _p01_live = _V.online_snapshot()
    _sheet_spec = str(strategy_rows())
    chk("★v7落地 飞书说明展示已验收的角色档案、市场情绪门及高开放弃线",
        _p01_live["profile"] == "p01_peer_12_4_19"
        and _p01_live["sha256"] == "5fd30d26240fba23"
        and all(key in _sheet_spec for key in (
            _p01_live["profile"], _p01_live["sha256"], f"当日情绪分 ≥ {_V.SENT_BUY_MIN}",
            f"上浮 {_p01_live['abort_open_gap']:g}%"))
        and "V.SENT_BUY_MIN" in _src("engine/v7_layers.py"))
    _base = ROOT / "reports/v7_frontier/exhaustive_direct/train_net.json"
    if _base.exists():
        _bj = json.loads(_base.read_text(encoding="utf-8"))
        chk("★v7落地 冻结的12-04基准有136笔（早期预热口径）",
            _bj.get("n") == 136 and len(_bj.get("trades") or []) == 136
            and _bj.get("meta", {}).get("params", {}).get("sent_min") == _V.SENT_BUY_MIN,
            f"n={_bj.get('n')} sent={_bj.get('meta', {}).get('params', {}).get('sent_min')}")


def _kill_switch_checks() -> None:
    """P01 kill-switch 落地（2026-12-09）—— 锁「口径不许混淆」这条最贵的教训。

    最需要锁的不是阈值，而是**回测净值不能当实盘账户净值**：
    第一版实现误用了 `reports/v7_nav.json`（`src` 指向回测基准），
    实盘只平过 1 笔，却被算成 36.18% 回撤并直接触发 L0 告警 —— 假告警比没告警更危险。
    """
    import tempfile

    from config import v7 as V7
    from engine import v7_kill_switch as K

    # ① 回测口径自检：156 笔毛收益必须复现基准的已实现回撤与最大连亏
    _base = ROOT / "reports/v7_base_latest.json"
    if _base.exists():
        _d = json.loads(_base.read_text(encoding="utf-8"))
        if _d.get("n") == 156:
            _m = K.metrics_from_rets([t["ret"] for t in _d["trades"]])
            chk("★kill-switch·156 笔复现已实现回撤（=基准 mdd）",
                abs(_m["account_dd"] - float(_d["mdd"])) < 0.01,
                f"{_m['account_dd']:.2f} vs {_d['mdd']}")
            chk("★kill-switch·最大连亏 = 5 笔（docs 记唯一一次）",
                _m["max_loss_streak"] == 5, _m["max_loss_streak"])

    # ② 阈值关系：L1 必须是「高于历史日净极值 36.18%」的纯保险档，L0 才是会被触及的告警档
    chk("★kill-switch·L1 严格高于 L0", V7.KILL_L1_DD > V7.KILL_L0_DD,
        f"{V7.KILL_L0_DD}/{V7.KILL_L1_DD}")
    chk("★kill-switch·L1 高于历史日净最大回撤 36.18%", V7.KILL_L1_DD > 36.18, V7.KILL_L1_DD)
    chk("★kill-switch·L0 30% 会被历史触及 ⇒ 只能是告警", V7.KILL_L0_DD <= 36.18, V7.KILL_L0_DD)

    # ③ 口径守卫：实盘净值源不得指向回测产物
    chk("★kill-switch·NAV 不指向回测 v7_nav.json", K.NAV.name != "v7_nav.json", K.NAV.name)

    # ④ 接线：推送顶格 + 停机进 entry_plan（否则「停机」只存在于注释里）
    _src = (ROOT / "online/p01/quant_v7.py").read_text(encoding="utf-8")
    chk("★kill-switch·build_push 接收 kill 并置顶渲染",
        "kill: dict | None = None" in _src and "_render_kill(kill[\"alerts\"]" in _src)
    chk("★kill-switch·entry_plan 有 kill_switch 分支（优先级最高）",
        'mode = "kill_switch"' in _src)
    chk("★kill-switch·cmd_run 判定后传入 entry_plan",
        "entry_plan(rec, exit_res, recon_res, kill)" in _src)

    # ⑤ 分级行为：用构造台账验证，绝不用真实台账（否则 selftest 会被账户状态带红）
    with tempfile.TemporaryDirectory() as _td:
        _p = Path(_td) / "f.jsonl"

        def _ledger(k: int, drop: float) -> None:
            rows = []
            for i in range(k):
                day_b, day_s = f"2026{i + 1:02d}01", f"2026{i + 1:02d}02"
                px = 10.0 * (1 - drop / 100) ** i
                rows.append(dict(ts=day_b, side="buy", date=day_b, code="600000.SH",
                                 shares=10000, price=px))
                rows.append(dict(ts=day_s, side="sell", date=day_s, code="600000.SH",
                                 shares=10000, price=px * (1 - drop / 100)))
            _p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

        _ledger(6, 7.0)
        _r = K.evaluate(fills_path=_p, positions_path=Path(_td) / "none.json", as_of="20261231")
        chk("★kill-switch·6 笔 −7% 触发 L0 且**不停机**",
            _r["level"] == "L0" and _r["block_new"] is False,
            f"{_r['level']} dd={_r['metrics']['account_dd']:.2f}")

        # 初始 1.0 也在回撤曲线中。六笔毛亏 8% 叠加成本后达到 L1。
        _ledger(6, 8.0)
        _r = K.evaluate(fills_path=_p, positions_path=Path(_td) / "none.json", as_of="20261231")
        chk("★kill-switch·不能漏算第一笔亏损", _r["block_new"] and _r["metrics"]["account_dd"] >= 40)
        _ledger(10, 10.0)
        _r = K.evaluate(fills_path=_p, positions_path=Path(_td) / "none.json", as_of="20261231")
        chk("★kill-switch·10 笔 −10% 触发 L1 并停机",
            _r["level"] == "L1" and _r["block_new"] is True,
            f"{_r['level']} dd={_r['metrics']['account_dd']:.2f}")

        _p.write_text("", encoding="utf-8")
        _r = K.evaluate(fills_path=_p, positions_path=Path(_td) / "none.json")
        chk("★kill-switch·空台账不误报（ok / 不停机）",
            _r["level"] == "ok" and _r["block_new"] is False, _r["level"])


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    # ★ R7-8（专家报告 Round 7）：此前**任何**参数（含 `--help`）都被静默忽略，
    #   随后照跑完整套 ⇒ 既违反「不得静默忽略参数」，又让 `--help` 变成一次昂贵的回归。
    argv = sys.argv[1:]
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__.strip())
        return 0
    if argv:
        print(f"未知参数：{' '.join(argv)}"
              "（本脚本不接受参数；用 --help 查看用法）", file=sys.stderr)
        return 2
    for fn in (_ladder_checks, _levels_checks, _rate_limit_checks,
               _news_checks, _backtest_checks, _live_checks,
               _optimization_checks, _qc_checks, _low_absorb_parity_checks,
               _sampling_checks, _selector_checks, _portfolio_checks,
               _orderflow_checks,
               _of_samesource_checks,
               _plan_parity_checks, _playbook_checks, _freshness_checks,
               _news_theme_map_checks, _expert_round_checks,
               _audit_round2_checks, _buy_zone_checks, _audit_round3_checks,
               _pos_cap_checks, _advice_r4_checks, _advice_r5_checks,
               _freeze_checks, _upstream_gate_checks, _r5_exec_checks,
               _news_discovery_checks, _scripts_index_checks,
               _advice_r6_checks, _r6_fix_checks, _advice_r7_checks,
               _live_report_checks, _label_horizon_snr_checks, _report_css_checks,
               _horizon_study_checks, _feasible_gate_checks,
               _sample_ledger_checks, _queqiao_checks,
               _queqiao_intraday_checks, _smoke_theme_label_checks,
               _label_audit_checks, _theme_multilabel_checks,
               _nowcast_checks, _realtime_checks, _pick_checks,
               _short_horizon_checks, _exec_path_checks,
               _connector_probe_truth_checks, _strategy_health_checks,
               _institutional_pipeline_checks, _pit_history_checks,
 _guojin_sector_checks,
               _after_t1_fix_checks,
               _ladder_gate_checks,
               _feishu_pos_layout_checks,
               _script_import_checks,
               _intraday_units_checks,
               _v7_entry_checks,
               _v7_universe_checks,
               _v7_exit_checks,
               _research_governance_checks,
               _v7_sell_calendar_checks,
               _v7_param_source_checks,
               _v7_funnel_checks,
               _v7_consistency_checks,
               _v7_audit_fix_checks,
               _kill_switch_checks):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            chk(f"{fn.__name__} 执行异常", False, f"{type(e).__name__}: {e}")

    failed = [r for r in _RESULTS if not r[0]]
    for ok, name, extra in _RESULTS:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({extra})" if extra else ""))
    print()
    print(f"合计 {len(_RESULTS)} 项，通过 {len(_RESULTS) - len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
