#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v7 选股核心（自上而下：大盘 → 行业/概念 → 个股）。通常由 `quant_v7.py run` 调用。

规则：市场涨停家数门 → 行业 ETF + 概念多头排列 → 个股放量突破
排序：**唯一实现 `engine/v7_rank.py::rank_key()`**（与回测内核共用同一把尺子）。
      默认 `RANK=insec`：板块强度（口径由 `--sector-rank` 定：ret5/ret1/trend）第一键，
      同板块内按当日涨幅最弱优先，再按自板块低点涨幅。
      ⚠ 2026-12-05 前这里与回测方向相反（实盘取最强、回测取最弱），已按「实盘向回测对齐」修正。

大盘：开仓要求信号日全市场涨停家数达到 config.MIN_LIMIT_UP。正式配置仅在卖出侧使用上证 MA7，
      跌破后由 `scripts/exit_v7.py` 判定清仓。
板块：行业 ETF 优先（无 ETF 退等权近似）；需站上自身 MA7、近 20 日上涨量 > 下跌量，
      信号日之前五个交易日的行业累计涨幅达到 MIN_SEC_RET5。
个股：默认限定交易所主板 A 股，按信号日上市资格、历史名称排除 ST/退；
      上市不足 MIN_LIST_DAYS=60 个交易日（约3个月）、ST、科创/创业/北交在**股票池层合并为 S0 一行**剔除；
      当日成交额至少 MIN_AMT 元，总市值不超过 MAX_MV_YI 亿元。
      近 20 日上涨日量能 > 下跌日量能；自板块近 250 交易日低点涨幅 **>= 0**（与回测同规则，
      2026-12-01 审计后由运营壳下沉到本层，删掉它 1 仓口径 +807.4% → +376.0%；
      当前基准下该条件为硬性前提（见 docs/V7_STRATEGY.md）。
买点：**只做 B（放量突破）**——今日收盘上穿 MA7、涨幅 > PCT_B%、成交额 > VOL_B×前 5 日均成交额、
      收盘 > MA28。A（缩量贴线）已实证稀释收益，不再提供。
执行：每个候选输出未复权 `signal_close` 与 `abort_open_above`（信号日收盘 × (1+ABORT_OPEN_GAP_PCT/100)，向上取整到分）。
      次日发生除权除息时，竞价复核按交易所当日参考价重算放弃线。
      次日**开盘价 ≥ abort_open_above 即放弃**——对应回测中「次日开盘 ≥ 信号日收盘×(1+9.5%)」跳过该笔，
      此前这条规则只写在推送文案里、无代码判定。
      ★ 2026-12-05（D1）：09:25 竞价确认（`config.AUCTION_MAX_GAIN_PCT`）现已三处同源：
      产物字段 `auction_max_gain` 供推送/看板展示，`scripts/auction_check.py` 执行判定，
      回测内核 `--auction-max-gain` 做同一件事（此前回测完全没有这条规则）。
次要开关（真实生效，勿当装饰）：`--sector-rank` 排序强度口径｜`--top-sector` 只做最强 N 个行业
      （实测全负）｜`--max-per-sec` 同板块候选上限（多仓/换池才改变结果）｜
      `--market-buf` / `--market-ma28` 大盘闸门的缓冲与多头排列加严。
卖点：**不在本脚本内**。6 条卖点见 `scripts/exit_v7.py`（阈值读 config/v7.py 的 EXIT_*）。
漏斗：`--funnel-out <path>`（诊断开关，**默认关闭**）在真实判定的每个 `continue` 处记一笔，
      产出逐层「进入 / 通过 / 剔除 / 通过率」。**只记账、不改判定**（带/不带输出 JSON 逐字节相同）。
      末尾自校验「各层剔除之和 + 存活数 == 全库」，不符退出码 6 拒绝出图；
      大盘闸门拦下时记 `mode=gate_blocked`（逐票未执行、给出 `unevaluated`），不伪造完整链路。
输出：data/live/v7/pick_<as_of>_<HHMM>.json（由 quant_v7 落盘）；本脚本直接跑则出到 reports/pick_v7.json。
      漏斗由 `quant_v7 run` 固定写到 `reports/v7_funnel_<as_of>.json`（**每天必产出，0 候选也有**）。
口径：回看窗口 START_TDAYS=262 个交易日，不足 252 天 fail-closed 退出码 4（不出假信号）。
"""
from __future__ import annotations
import argparse
import hashlib
import warnings
warnings.filterwarnings('ignore', message='Mean of empty slice')  # 忽略 nanmean 空切片告警
import warnings as _w2, json, pickle, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
import tech as _tech  # lab 侧技术信号（8 个 PIT 信号），默认关闭

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE_DIR = ROOT / "data" / "backtest" / "cache"
# ★ 2026-12-06 审计（A3）：默认缓存改为 **live 优先**。
#   原先写 `sorted(glob("marketx_20220104_*.pkl"))[-1]`，而 `quant_v7.refresh_marketx`
#   只维护 `marketx_live.pkl`、**不再生成日快照** ⇒ 直接跑本脚本会读到旧日期，
#   只能靠「新鲜度守卫」退码 3 挡住（README 的 quick start 因此实际不可用）。
def _default_cache() -> Path:
    live = CACHE_DIR / "marketx_live.pkl"
    if live.exists():
        return live
    _c = sorted(CACHE_DIR.glob("marketx_20220104_*.pkl"))
    return _c[-1] if _c else live


CACHE = _default_cache()
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "reports" / "pick_v7.json"
# ★ 2026-12-06：与回测内核共用单一源（config.DIVETFS）
from config.v7 import DIVETFS  # noqa: E402


def _stock_quote_panels(market, days, code_index):
    from engine.v7_exit import quote_price
    shape = (len(days), len(code_index))
    opens, closes, lows, amounts, changes = [np.full(shape, np.nan) for _ in range(5)]
    for i, day in enumerate(days):
        for code, q in (market.get(day) or {}).items():
            j = code_index[code]
            opens[i, j] = float(q.get("open") or np.nan)
            closes[i, j] = quote_price(q)
            lows[i, j] = float(q.get("low") or np.nan)
            amounts[i, j] = float(q.get("amount") or np.nan) * 1000.0
            changes[i, j] = q.get("pct_chg")
    return opens, closes, lows, amounts, changes


def concept_members_for_signal(day, mode, catalog, *, directory=None, static_file=None):
    from engine import v7_members
    directory = v7_members.ARCHIVE if directory is None else directory
    if mode == "dated":
        updates = v7_members.observed_updates(catalog, directory)
        effective = v7_members.as_of(day, sorted(updates))
        members = updates.get(effective, {})
        source = "vendor_members_observed" if members else "no_observed_members"
    elif mode == "legacy-static":
        effective = v7_members.as_of(day, v7_members.available(directory))
        if effective:
            members = v7_members.read(effective, directory)
            source = "legacy_v7_archive"
        else:
            path = static_file or ROOT / "data/backtest/cache/ths_narrow_739.pkl"
            members = pickle.loads(path.read_bytes())
            source = "legacy_static"
    else:
        raise ValueError(f"Unknown membership mode {mode}")
    encoded = json.dumps({name: sorted(members[name]) for name in members},
                         sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return members, dict(source=source, effective=effective, requested_day=day, concepts=len(members),
                         membership_sha256=hashlib.sha256(encoded).hexdigest())


def main() -> int:
    from config import v7 as V7  # 参数单一事实源（禁止在本文件另写一份默认值）
    from datahub.v7_pit import industry_for_signal, proxies_for_signal
    # ★ 2026-12-05（D2）：排序键唯一实现（与回测 topdown_v9 共用，防两侧方向相反）
    from engine.v7_rank import rank_key
    from engine.v7_execution import PriceScale, high_open_cutoff
    from engine.v7_universe import eligible, load_master, stock_name

    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--entry-ma", type=int, default=7, help="突破用的均线周期（默认 7；5 为更敏感口径）")
    ap.add_argument("--tail30-online", type=int, default=1, help="缓存缺失时是否现场抓分钟数据")
    ap.add_argument("--tail30-max", type=float, default=V7.TAIL30_MAX,
                help="信号日尾盘30分钟涨幅上限（%%），-1 关闭")
    ap.add_argument("--second-entry-days", type=int,
                default=int(getattr(V7, "SECOND_ENTRY_DAYS", 0)),
                help="二次上车窗口（0=关闭）：突破后 N 日内回踩 MA7 不破且再放量")
    ap.add_argument("--end", default=None)
    ap.add_argument("--max-pos", type=int, default=V7.MAX_POS)
    ap.add_argument("--max-mv", type=float, default=V7.MAX_MV_YI,
                    help="总市值上限（亿元）；面板 total_mv 已是亿元，与回测同单位")
    ap.add_argument("--mv-min", type=float, default=0.0, help="总市值下限（亿元），0=不设")
    ap.add_argument("--min-amt", type=float, default=V7.MIN_AMT)
    # ★ 2026-12-05（D3）：`--exit-mode` / `--exit-ma56` / `--stop-loss` 已删除。
    #   三者都是「卖点/执行端」的参数，被从回测里镜像过来却在本文件零引用
    #   （`--stop-loss` 的 help 甚至写着「选股层不使用」）⇒ 传了也不会生效，
    #   属最容易误导人的一类空转参数。卖点参数只在 exit_v7 / check_sell_v7 / 回测里存在。
    ap.add_argument("--market-buf", type=float, default=0.0,
                    help="大盘闸门缓冲（%%）：上证收盘 ≥ MA_N×(1+buf%%) 才算站上；0=不设")
    ap.add_argument("--types", default=V7.TYPES,
                    help="★ 只接受 B（放量突破）。C/A 两个形态分支已于 2026-12-02 删除，"
                         "传其它值直接 fail-closed（不再静默当作 B 处理）")
    ap.add_argument("--pct-b", type=float, default=V7.PCT_B)
    ap.add_argument("--pct-max", type=float, default=V7.PCT_MAX, help="放量突破的涨幅上限（%%）")
    ap.add_argument("--vol-b", type=float, default=V7.VOL_B)
    # ★ 2026-12-05 采纳：换手率 / 20日均换手 上限（<1e8 视为关闭）。
    #   证据与邻域（2.0 崩 / 2.5~5.0 单调 / 3.0 取中段非峰值）见 config.TURN_RATIO_MAX 注释。
    ap.add_argument("--turn-ratio-max", type=float, default=V7.TURN_RATIO_MAX,
                    help="换手率/20日均换手 上限（倍）；3.0=超过 3 倍不买")
    ap.add_argument("--market-ma28", type=int, default=0,
                    help="大盘闸门加严：=1 要求上证 MA7 > MA28 才出信号（默认 0=关闭）")
    ap.add_argument("--entry-ma28", type=int, default=V7.ENTRY_MA28,
                    help="要求收盘 > MA28；=1 与回测口径一致")
    ap.add_argument("--max-per-sec", type=int, default=V7.MAX_PER_SEC,
                    help="同一板块最多保留 N 只候选（0=不限）；多仓/换池场景才会改变结果")
    ap.add_argument("--align-mode", type=int, default=V7.ALIGN_MODE,
                    help="=1：牛市要求行业 ETF 多头排列、熊市只做红利类")
    ap.add_argument("--run-mode", default="bull", choices=("bull", "bear"))
    ap.add_argument("--concept-mode", type=int, default=V7.CONCEPT_MODE)
    ap.add_argument("--rank", default=V7.RANK, choices=("sector", "gain", "conc", "insec"),
                    help="排序键：sector=行业强度优先（默认）｜gain=板块内涨幅｜conc=概念多头数")
    ap.add_argument("--sector-rank", default=V7.SECTOR_RANK, choices=("ret5", "ret1", "trend"))
    ap.add_argument("--top-sector", type=int, default=V7.TOP_SECTOR,
                    help="只做最强 N 个行业（0=不限）。实测 N<=5 全负，勿启用")
    # 2026-12-06 审计 P1-2：涨停家数门进 argparse（此前直接读 V7.MIN_LIMIT_UP，无法 A/B、doctor 无法比对）
    ap.add_argument("--min-limit-up", type=int, default=V7.MIN_LIMIT_UP,
                    help="信号日全市场涨停家数下限（默认取 config.MIN_LIMIT_UP；0=不设）")
    ap.add_argument("--min-sec-ret5", type=float, default=V7.MIN_SEC_RET5,
                    help="信号日前五个交易日的行业累计涨幅下限（%%），默认取 config.MIN_SEC_RET5")
    ap.add_argument("--exclude-st", type=int, default=1,
                    help="=1 排除 ST/退（按信号日有效证券名称）")
    ap.add_argument("--exclude-kcb", type=int, default=1, help="=1 排除科创板 688/689")
    ap.add_argument("--exclude-cyb", type=int, default=1, help="=1 排除创业板 300/301/302")
    ap.add_argument("--exclude-bj", type=int, default=1, help="=1 排除北交所 8x/4x/920")
    ap.add_argument("--market-amt-min-yi", type=float, default=V7.MARKET_AMT_MIN_YI,
                    help="上证成交额下限（亿元），0=不限；不足则当日不出信号（大盘量能约束）")
    ap.add_argument("--market-ma", type=int, default=V7.MARKET_MA,
                    help="大盘闸门均线周期：上证收盘 ≥ MA_N 才出信号；0=不看大盘。"
                         "默认 0 是为了不改动生产链路（quant_v7/飞书）；策略面板会显式传 7")
    ap.add_argument("--min-list-days", type=int, default=V7.MIN_LIST_DAYS,
                    help="上市不足 N 个交易日的次新股不做（按窗口内首个有效收盘估算；0=不限）")
    ap.add_argument("--date", default="")
    ap.add_argument("--tech", default="", help="额外技术信号（逗号分隔）：" + ",".join(_tech.SIGNAL_LABELS))
    ap.add_argument("--turn-min", type=float, default=-1.0, help="信号日换手率下限（%%），-1=不限")
    ap.add_argument("--turn-max", type=float, default=1e9, help="信号日换手率上限（%%）")
    ap.add_argument("--min-rr", type=float, default=0.0, help="技术赔率下限（0=不限），口径同回测")
    ap.add_argument("--funnel-out", default="",
                    help="★ 诊断用（默认关闭）：把逐层剔除明细写成 JSON。"
                         "只增加统计，不改变任何选股结果；末尾自校验「各层之和+存活数==全库」")
    ap.add_argument("--cache", default="",
                    help="行情缓存路径；默认 marketx_live.pkl（不存在则取最新 marketx_20220104_*.pkl）。"
                         "运营入口 quant_v7.py 会传增量刷新后的固定路径，避免每日新增 700MB 快照")
    # ★ 2026-12-06（P0-4）：给 parity 测试与离线复核用（默认仍写 reports/pick_v7.json）。
    ap.add_argument("--out", default="", help="产物路径（默认 reports/pick_v7.json）")
    ap.add_argument("--include-shadow", action="store_true", help="在本地调用结果中附上两组独立纸面信号")
    ap.add_argument("--industry-source", choices=("dated", "legacy-static"), default="dated",
                    help="按信号日取细行业归属、已观测行业 ETF 代理与概念成员；legacy-static 重现旧研究")
    a = ap.parse_args()
    # ★ 2026-12-02：A/C 形态分支已删除（线上自 2026-12-01 起 TYPES 恒为 "B"，两条分支是死代码）。
    #   保留 `--types` 参数是为了不破坏 3 个外部调用方（paper_record / quant_v7 / screen_v7）
    #   与 `quant_v7.py doctor` 的 argparse 默认值比对；但**只接受 B**。
    #   ⚠ 不校验的话，`--types C` 会静默按 B 跑 —— 那就是又一个「空转参数」。
    if str(a.types).upper() != "B":
        print(f"[参数] ✗ --types={a.types} 不再支持：C/A 形态已删除，只接受 B（放量突破）",
              file=sys.stderr)
        return 7
    # ★ 2026-12-07 审查（B3）：只在内核实现的研究开关必须在这里拒绝，
    #   否则改 config 只会让回测/复盘变、实盘不变（AB/B 分叉）。
    _unimpl = V7.live_unimplemented_switches()
    if _unimpl:
        print(f"[参数] ✗ 以下研究开关只在回测内核实现、实盘未实现：{_unimpl} ⇒ 拒绝出信号",
              file=sys.stderr)
        return 7
    cache_path = Path(a.cache) if a.cache else CACHE
    mkt = {str(k): v for k, v in pickle.loads(cache_path.read_bytes()).items()}
    if not mkt:
        ap.error("行情缓存为空")
    if a.date and a.end and a.date > a.end:
        ap.error("--date 晚于 --end")
    a.end = a.date or a.end or max(mkt)
    # ★ 回看窗口按**交易日**取，与回测同语义（2026-12-01 对齐）
    # 旧实现 = 120 自然日（约 80 交易日），导致排序键 gain_since_low 的
    # `lo = max(0, i-250)` 恒为 0 ⇒ 算成「窗口内低点」而非「近一年板块低点」。
    _all_days = sorted(d for d in mkt if d <= a.end)
    if not _all_days or (a.date and a.date not in mkt):
        ap.error(f"{a.end} 无可用交易日行情")
    a.end = _all_days[-1]  # --end 可指定周末，市值、成员和行情统一取最近已完成的交易日。
    if a.start is None:
        _need = V7.START_TDAYS
        a.start = _all_days[-min(_need, len(_all_days))]
        win_src = f"默认 {V7.START_TDAYS} 交易日（回测对齐口径）"
    else:
        win_src = "用户指定 --start"
    # ★ 数据新鲜度守卫：最后一个数据日必须 >= 最近一个已收盘交易日
    try:
        from scripts.backtest_ab_tx import _pro
        _p = _pro()
        from datetime import datetime as _dt, timedelta as _td
        _today = _dt.now().strftime("%Y%m%d")
        _cal = _p.trade_cal(exchange="SSE", start_date=_today[:6] + "01", end_date=_today)
        _opens = sorted(str(r["cal_date"]) for _, r in _cal.iterrows() if int(r["is_open"]) == 1)
        _prev = [d for d in _opens if d < _today]
        _expected = _prev[-1] if _prev else None
        if _expected and max(mkt) < _expected and not a.date:
            print(f"[数据] ⚠ 最新数据日 {max(mkt)} 落后于最近交易日 {_expected}，"
                  f"请先运行数据刷新（scripts/fetch_data_daily.py 或 quantbox_refresh.py）", file=sys.stderr)
            return 3
    except Exception as _e:  # noqa: BLE001
        print(f"[数据] 新鲜度检查不可用（{type(_e).__name__}），跳过", file=sys.stderr)
    ind, industry_membership = industry_for_signal(a.end, a.industry_source, static_file=IND)
    days = [d for d in _all_days if a.start <= d]
    # ★ 样本池用**全区间**出现过的代码（与回测 universe 一致）；
    # 旧实现只取窗口内代码，板块成员表与回测不同 ⇒ 等权板块序列/行业强度随之漂移。
    codes = sorted({c for d in _all_days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    # ★ fail-closed：窗口不足以真正回溯 LOOKBACK_TDAYS 时拒绝出信号，
    # 绝不静默退化成「窗口内低点」（那正是 12-01 事故的成因）。
    if n_d < V7.LOOKBACK_TDAYS + 2:
        print(f"[窗口] ✗ 有效交易日仅 {n_d} 天，不足 {V7.LOOKBACK_TDAYS + 2} 天，"
              f"无法复现回测的「近 {V7.LOOKBACK_TDAYS} 交易日板块低点」，拒绝出信号",
              file=sys.stderr)
        return 4
    # ★ 总市值面板（亿元）：与回测**同源同单位** data/alt/basic_*.pkl
    # 旧实现 `--max-mv` 声明了却零引用（空转），且 config 的 800e8 与面板的
    # 亿元单位不一致，两边市值上限其实都没生效。
    MV: dict[str, dict[str, float]] = {}
    try:
        for _p in sorted((ROOT / "data" / "alt").glob("basic_*.pkl")):
            _d = pickle.loads(_p.read_bytes())
            for _dd, _rec in _d.items():
                _day: dict[str, float] = {}
                for _c, _v in _rec.items():
                    try:
                        _mv = float(_v.get("total_mv") or 0) / 1e4   # 万元 → 亿元
                    except (TypeError, ValueError):
                        continue
                    if _mv > 0:
                        _day[_c] = _mv
                # 同一日期可能出现在多个分区间文件里（basic_2022-.. 与 basic_2024-..）。
                # 旧写法直接赋值 ⇒ 结果取决于文件名排序（后读覆盖先读），一旦数据源
                # 修订历史值就会静默用旧数。改为「记录数多者胜」，与排序无关。
                _k = str(_dd)
                if len(_day) > len(MV.get(_k) or {}):
                    MV[_k] = _day
    except Exception as _e:  # noqa: BLE001
        print(f"[市值] 面板不可用（{type(_e).__name__}）", file=sys.stderr)
    # 必须用当日截面；缺失时仅补该日，且严格验证服务端实际返回的交易日期。
    _mv_day = a.end
    mv_panel = MV.get(_mv_day, {})
    if (a.max_mv > 0 or a.mv_min > 0) and len(mv_panel) < 1000:
        try:
            from datahub.rate_limit import get_pro
            from datahub.pickle_io import write_pickle
            from scripts.fetch_alt_basic import COLS
            frame = get_pro().daily_basic(trade_date=_mv_day, fields="ts_code,trade_date," + ",".join(COLS))
            if frame is not None and len(frame) >= 1000 and set(frame["trade_date"].astype(str)) == {_mv_day}:
                records = frame.set_index("ts_code")[list(COLS)].to_dict("index")
                mv_panel = {code: float(v["total_mv"])/1e4 for code, v in records.items()
                            if v["total_mv"] is not None and np.isfinite(v["total_mv"]) and v["total_mv"] > 0}
                if len(mv_panel) >= 1000:
                    write_pickle(ROOT / "data/alt" / f"basic_daily_{_mv_day}.pkl", {_mv_day: records})
        except Exception as exc:
            print(f"[市值] {_mv_day} 补取失败（{type(exc).__name__}）", file=sys.stderr)
    # ★ 面板缺失时若静默继续，所有个股都会因「查不到市值」被跳过 ⇒ 输出「0 候选」，
    # 外观与「今日确实无机会」完全相同。这是最危险的静默降级，必须显式拒绝。
    if (a.max_mv > 0 or a.mv_min > 0) and len(mv_panel) < 1000:
        print(f"[市值] ✗ 市值面板不可用或过小（{_mv_day or '无'}，{len(mv_panel)} 条），"
              f"启用市值过滤时拒绝出信号（避免伪装成「0 候选」）", file=sys.stderr)
        return 5
    O, C, LO, A, P = _stock_quote_panels(mkt, days, ci)
    # lab 侧：H/L 面板（技术信号与赔率要用；生产 pick_v7 不需要）
    H = np.full((n_d, n_c), np.nan)
    L = np.full((n_d, n_c), np.nan)
    for _i, _d in enumerate(days):
        for _c, _q in (mkt.get(_d) or {}).items():
            _j = ci.get(_c)
            if _j is None:
                continue
            _h = _q.get("high")
            _l = _q.get("low")
            if _h is not None:
                H[_i, _j] = _h
            if _l is not None:
                L[_i, _j] = _l
    _tech_keys = [k.strip() for k in str(a.tech or "").split(",") if k.strip() in _tech.SIGNAL_LABELS]
    _tech_masks = _tech.compute(_tech_keys, C, H, L, A) if _tech_keys else {}

    def _rr_tech(i, j):
        """技术赔率 = 上方空间 / 下方空间（与回测 _rr_tech 同口径）。"""
        _cc = C[i, j]
        if not np.isfinite(_cc) or _cc <= 0 or i < 21:
            return np.nan
        _hi = np.nanmax(H[i-20:i, j]); _lo = np.nanmin(L[i-20:i, j])
        if np.isfinite(_hi) and _hi > _cc:
            _up = _hi - _cc
        else:
            _up = np.nanmean(H[i-20:i, j] - L[i-20:i, j])
        _cands = [v for v in (ma7[i, j], ma28[i, j], _lo) if np.isfinite(v) and v < _cc]
        if not _cands or not np.isfinite(_up):
            return np.nan
        _dn = _cc - max(_cands)
        return float(_up / _dn) if _dn > 0 else np.nan
    # ★ 2026-12-05 采纳「换手率 / 20 日均换手上限」（与回测 `topdown_v9` 同口径）：
    #   TR = 信号日换手率（%）；TR20 = **之前** 20 个交易日的均换手（不含当日，与内核 `TR[i-20:i]` 一致）。
    #   此前本文件**完全没有换手率面板**（`--turn-*` 三个参数只在回测里存在、默认全关）
    #   ⇒ 「换手率维度」是唯一备而未测的口子，本次一并接上线。
    TR = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci.get(c)
            if j is None:
                continue
            t = q.get("turnover_rate")
            if t is not None:
                # ⚠ 这里不能写 `except ...: pass`（selftest P2-H 明令禁止静默降级）：
                #   非法值一律当「缺失」，由下面的 `isfinite` 判断统一处理。
                try:
                    _tv = float(t)
                except (TypeError, ValueError):
                    _tv = np.nan
                if np.isfinite(_tv):
                    TR[i, j] = _tv
    TR20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        seg = TR[i-20:i]
        _ok = np.isfinite(seg)
        _cnt = _ok.sum(axis=0)
        _sum = np.where(_ok, seg, 0.0).sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            _avg = np.where(_cnt > 0, _sum / np.maximum(_cnt, 1), np.nan)
        TR20[i] = np.where(_cnt >= 10, _avg, np.nan)   # 有效样本 ≥10 天（与内核一致）
    def _maN(n):
        _m = np.full((n_d, n_c), np.nan)
        for _i in range(n, n_d):
            _m[_i] = np.nanmean(C[_i - n:_i], axis=0)
        return _m

    ma7 = np.full((n_d, n_c), np.nan)
    for i in range(7, n_d):
        ma7[i] = np.nanmean(C[i-7:i], axis=0)
    ma28 = np.full((n_d, n_c), np.nan)
    for i in range(28, n_d):
        ma28[i] = np.nanmean(C[i-28:i], axis=0)
    ma56 = np.full((n_d, n_c), np.nan)
    for i in range(56, n_d):
        ma56[i] = np.nanmean(C[i-56:i], axis=0)
    # ★ 市场范围（2026-12-02）：板块开关 / ST / 次新股。
    #   板块前缀由 config 的单一源拼（不再另写元组）；上市天数用「窗口内首个有效
    #   收盘」估算 —— 窗口首日就有数据的一律视为老票（不做限制），只有窗口中途
    #   才出现的第一根 K 线才当上市日，所以不依赖外部 list_date 面板、离线可用。
    _excl = V7.excluded_prefixes(bool(a.exclude_kcb), bool(a.exclude_cyb), bool(a.exclude_bj))
    _valid = np.isfinite(C)
    _has_data = _valid.any(axis=0)
    _first_ok = np.argmax(_valid, axis=0)
    master = load_master(a.end)
    names = {code: stock_name(master, code, a.end) for code in codes}
    # 概念层：同花顺概念指数（60 个）+ 成员表
    ths_day = pickle.loads((ROOT / "data" / "ths" / "concept_daily.pkl").read_bytes())
    ths_mem, concept_membership = concept_members_for_signal(a.end, a.industry_source, ths_day)
    member_day = concept_membership["effective"]
    # 概念池：只保留成员数 >= 50 的大概念（回测验证最优：ge50 +138.5%）
    # 概念池：只保留成员数达到 config 阈值的概念（回测 `--concept-pool ge50` 同口径）。
    # ★ 2026-12-06（P0-4）：原先这里写死 50，而 config 有 `CONCEPT_POOL_MIN_MEMBERS`
    #   ⇒ 改 config 只影响拉数、不影响过滤，是「参数空转」的又一个实例。
    _big = {nm for nm, cs in ths_mem.items()
            if len(cs) >= int(getattr(V7, "CONCEPT_POOL_MIN_MEMBERS", 50))}
    ths_day = {nm: v for nm, v in ths_day.items() if nm in _big}
    concept_membership["eligible_concepts"] = len(ths_day)
    concept_bull = {}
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
    code_concepts = {}
    for nm, cs in ths_mem.items():
        if nm not in concept_bull:
            continue
        for c in cs:
            code_concepts.setdefault(c, []).append(nm)
    # 板块：优先用细分行业 ETF（成交额最大的那只），无 ETF 的行业退回等权
    from datahub.fund_prices import load_industry_etfs
    etf, industry_etf_meta = load_industry_etfs(ROOT / "data/etf/industry_etf.pkl")
    if a.industry_source == "dated":
        etf, proxy_membership = proxies_for_signal(a.end, etf)
    else:
        proxy_membership = dict(source="legacy_static", effective=None, requested_day=a.end)
    mapping = sorted((sector, row["code"]) for sector, row in etf.items())
    encoded = json.dumps(mapping, ensure_ascii=False, separators=(",", ":")).encode()
    industry_etf_meta["mapping_as_of"] = dict(proxy_membership, industries=len(mapping),
                                              mapping_sha256=hashlib.sha256(encoded).hexdigest())
    sectors = defaultdict(list)
    for c in codes:
        s = ind.get(c)
        if s:
            sectors[s].append(c)
    day_i = {d: i for i, d in enumerate(days)}
    # 行业 5 日强度（**只用于 S6 的「板块近5日涨幅」门槛**，语义固定为 5 日，不受 --sector-rank 影响）
    sec_strength5 = {}
    # 行业强度（**排序用**）：口径由 `--sector-rank` 决定 —— ret5(默认)/ret1/trend。
    # ★ 2026-12-05（D3）：`--sector-rank` 此前是**空转参数**——声明了、`quant_v7 doctor`
    #   还在比对它的默认值，但本文件零引用 ⇒ 改 config 只影响回测，实盘恒按 ret5 排序。
    #   现按参数分档构造，与 `topdown_v9.py` 的 `sec_strength` 完全同口径。
    sec_strength = {}
    sec_ret = {}; sec_above = {}; sec_updown = {}
    sec_amt = {}; sec_bull = {}; sec_bear = {}; sec_trend = {}
    sec_nonbear = {}
    for s, cs in sectors.items():
        if len(cs) < 5:
            continue
        e = etf.get(s)
        if e:
            cl = np.full(n_d, np.nan); r = np.full(n_d, np.nan); am = np.full(n_d, np.nan)
            for k, d in enumerate(e["dates"]):
                i = day_i.get(d)
                if i is None:
                    continue
                cl[i] = e["close"][k]; r[i] = e["pct"][k]/100.0; am[i] = e["amount"][k]
        else:
            js = [ci[c] for c in cs]
            # ★★ 2026-12-05（D7）：与 `topdown_v9.py` 同步修单位分叉 ——
            #   `P` 是 `pct_chg`（百分数），上一分支 ETF 用 `pct/100`（小数），此前这里漏 /100
            #   ⇒ 61 个无 ETF 板块的 sec_ret 放 100 倍，板块层判定与排序全部失真。
            #   两侧同错 ⇒ 一致性检查查不出来；单一源修正见 `docs/STATUS.md` §D7。
            r = np.nanmean(P[:, js], axis=1) / 100.0
            cl = np.cumprod(1 + np.nan_to_num(r))
            am = np.nansum(A[:, js], axis=1)
        sec_ret[s] = r
        _v5 = np.full(n_d, np.nan)
        for _i in range(5, n_d):
            _seg = r[_i-5:_i]
            if np.isfinite(_seg).all():
                _v5[_i] = float(np.prod(1 + _seg) - 1)
        sec_strength5[s] = _v5
        # 排序强度：ret1=当日涨幅；trend=MA7/MA56−1；ret5=近5日累计（默认）
        if a.sector_rank == "ret1":
            sec_strength[s] = r
        elif a.sector_rank == "ret5":
            sec_strength[s] = _v5
        else:
            sec_strength[s] = np.full(n_d, np.nan)   # trend 在下面算出 ma/ma56 后填
        sec_amt[s] = am
        # ★ 2026-12-06 审计（F7）：板块 MA 的「有效收盘」口径与个股统一（nanmean + 有效数 ≥ MIN_MA_VALID）。
        #   原先用 `seg.all()`（7 日必须全有值）；MIN_MA_VALID=7 时两者等价，调小门槛后才会分叉。
        ma = np.full(n_d, np.nan)
        _ma_cnt = np.zeros(n_d, dtype=int)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            ma[i] = np.nanmean(seg)
            _ma_cnt[i] = int(np.isfinite(seg).sum())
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
        # P01：板块 MA10/30/60 非严格空头（买点用，窗口不含信号日）
        _m10 = np.full(n_d, np.nan); _m30 = np.full(n_d, np.nan); _m60 = np.full(n_d, np.nan)
        for _i in range(10, n_d):
            _seg = cl[_i-10:_i]
            if np.isfinite(_seg).all():
                _m10[_i] = float(_seg.mean())
        for _i in range(30, n_d):
            _seg = cl[_i-30:_i]
            if np.isfinite(_seg).all():
                _m30[_i] = float(_seg.mean())
        for _i in range(60, n_d):
            _seg = cl[_i-60:_i]
            if np.isfinite(_seg).all():
                _m60[_i] = float(_seg.mean())
        _fin = np.isfinite(_m10) & np.isfinite(_m30) & np.isfinite(_m60)
        sec_nonbear[s] = _fin & ~((_m10 < _m30) & (_m30 < _m60))
        sec_trend[s] = (ma/ma56e - 1)
        if a.sector_rank == "trend":
            sec_strength[s] = sec_trend[s]
        sec_above[s] = (np.isfinite(cl) & np.isfinite(ma) & (cl > ma)
                        & (_ma_cnt >= int(getattr(V7, "MIN_MA_VALID", 7))))
        up = np.where(r > 0, am, 0); dn = np.where(r < 0, am, 0)
        ratio = np.full(n_d, np.nan)
        for i in range(20, n_d):
            du = np.nansum(up[i-20:i]); dd = np.nansum(dn[i-20:i])
            ratio[i] = du/dd if dd > 0 else np.nan
        sec_updown[s] = ratio
    # 个股量能结构
    up = np.zeros((n_d, n_c)); dn = np.zeros((n_d, n_c))
    up = np.where(P > 0, A, 0); dn = np.where(P < 0, A, 0)
    up20 = np.full((n_d, n_c), np.nan); dn20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        up20[i] = up[i-20:i].sum(axis=0); dn20[i] = dn[i-20:i].sum(axis=0)
    vma5 = np.full((n_d, n_c), np.nan)
    for i in range(5, n_d):
        vma5[i] = np.nanmean(A[i-5:i], axis=0)
    # 上证
    # ★ 2026-12-06（P0-3）：与回测同源 —— 本地 data/index/sse_daily.pkl 优先，缺口才补
    #   Tushare，来源写进产物（原先三处各自实调 index_daily ⇒ 不可离线、不可复现）。
    from engine.v7_index import load_sse
    _icl, _iamt, _idx_info = load_sse(days)
    icl = np.array(_icl, dtype=float)
    iamt_yi = np.array(_iamt, dtype=float)      # 亿元（内部已 /1e5）
    ima7 = np.full(n_d, np.nan)
    for i in range(7, n_d):
        ima7[i] = np.nanmean(icl[i-7:i])
    ima28 = np.full(n_d, np.nan)
    for i in range(28, n_d):
        ima28[i] = np.nanmean(icl[i-28:i])
    ima56 = np.full(n_d, np.nan)
    for i in range(56, n_d):
        ima56[i] = np.nanmean(icl[i-56:i])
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
    # ★ 2026-12-04：删除未使用的 sec_dump（选股不使用板块卖点，且其硬编码 1.3
    #   与 config.EXIT_DUMP_VOL_MULT=1.5 不一致，留着会误导）。卖点口径只在 exit_v7/check_sell_v7。
    # ---- 单日选股：取最后一个交易日 ----
    target = a.date or days[-1]
    if target not in day_i:
        print(f"日期 {target} 不在数据范围"); return 2
    i = day_i[target]
    market_state = "牛市" if mkt_bull[i] else ("熊市" if mkt_bear[i] else "震荡")
    # ★ 大盘闸门（2026-12-02 改为**可填均线周期**）：上证收盘 ≥ MA_N 才出信号，0=不看大盘。
    #   与成交额闸门一样是**市场级**闸门：不过就当日空仓，面板单列一行（不逐票记账）。
    _mkt_amt = float(iamt_yi[i]) if np.isfinite(iamt_yi[i]) else None
    _mkt_ma = int(a.market_ma)
    _ma_val = float(np.nanmean(icl[i-_mkt_ma:i])) if (_mkt_ma > 0 and i >= _mkt_ma) else None
    # ★ 2026-12-05（D3）：`--market-buf` / `--market-ma28` 此前零引用（空转）。
    #   buf = 要求「上证收盘 ≥ MA×(1+buf%)」才算站上（留安全垫）；
    #   ma28 = 追加「MA7 > MA28」的多头排列条件（对应回测里同一开关）。
    _buf = float(getattr(a, "market_buf", 0.0) or 0.0) / 100.0
    _ma_thr = (_ma_val * (1 + _buf)) if _ma_val is not None else None
    _ma28_ok, _ma28_val = True, None
    if int(getattr(a, "market_ma28", 0) or 0) and _mkt_ma > 0 and i >= max(_mkt_ma, 28):
        _ma28_val = float(np.nanmean(icl[i-28:i]))
        _ma28_ok = bool(np.isfinite(_ma28_val) and np.isfinite(_ma_val) and _ma_val > _ma28_val)
    _gate_amt = {
        "key": "amt",
        "label": f"上证成交额 ≥ {a.market_amt_min_yi:g} 亿" if a.market_amt_min_yi > 0 else "成交额闸门（关闭）",
        "value": (round(_mkt_amt, 1) if _mkt_amt is not None else None),
        "detail": (f"实际 {round(_mkt_amt, 1)} 亿" if _mkt_amt is not None else "无数据"),
        "threshold": a.market_amt_min_yi,
        "pass": True,
    }
    if a.market_amt_min_yi > 0 and (_mkt_amt is None or _mkt_amt < a.market_amt_min_yi):
        _gate_amt["pass"] = False
    _gate_ma = {
        "key": "ma",
        "label": (f"上证收盘 ≥ MA{_mkt_ma}" + (f"×{1 + _buf:.3f}" if _buf else "")
                  + (f" 且 MA{_mkt_ma} > MA28" if int(getattr(a, "market_ma28", 0) or 0) else ""))
                 if _mkt_ma > 0 else "大盘闸门（关闭）",
        "value": (round(float(icl[i]), 2) if np.isfinite(icl[i]) else None),
        "ma": (round(_ma_thr, 2) if _ma_thr is not None else None),
        "detail": (f"上证 {round(float(icl[i]), 2)} / MA{_mkt_ma} {round(_ma_val, 2)}"
                   + (f"（含缓冲 → 门槛 {round(_ma_thr, 2)}）" if _buf and _ma_thr else "")
                   + (f"；MA{_mkt_ma} {round(_ma_val, 2)} vs MA28 {round(_ma28_val, 2)}"
                      if _ma28_val is not None else "")
                   if (_ma_val is not None and np.isfinite(icl[i])) else "无数据"),
        "threshold": _mkt_ma,
        "pass": True,
    }
    if _mkt_ma > 0 and (_ma_thr is None or not np.isfinite(icl[i])
                        or float(icl[i]) < _ma_thr):
        _gate_ma["pass"] = False
    if not _ma28_ok:
        _gate_ma["pass"] = False
    _mkt_gates = ([_gate_amt] if a.market_amt_min_yi > 0 else []) + ([_gate_ma] if _mkt_ma > 0 else [])
    _mkt_pass = all(g["pass"] for g in _mkt_gates)
    _mkt_gate = next((g for g in _mkt_gates if not g["pass"]), _mkt_gates[0] if _mkt_gates else _gate_ma)
    # 板块状态
    sec_rows = []
    for s in sorted(sec_above):
        e = etf.get(s)
        sec_rows.append({
            "sector": s,
            "etf": (e or {}).get("name", "等权近似"),
            "above_ma7": bool(sec_above[s][i]) if s in sec_above else None,
            "bull": bool(sec_bull[s][i]) if s in sec_bull else None,
            "trend": round(float(sec_trend[s][i]), 4) if s in sec_trend and np.isfinite(sec_trend[s][i]) else None,
        })
    # 只做最强：按当日行业强度排名（top_sector 默认 0=不启用；N<=5 实测全负）
    # ★ 2026-12-05（D3）：强度口径跟随 `--sector-rank`（此前恒用 5 日强度 ⇒ 参数空转）
    _ranked_secs: set[str] | None = None
    if a.top_sector > 0:
        _sv_now = {s: (float(sec_strength[s][i]) if s in sec_strength
                       and np.isfinite(sec_strength[s][i]) else -9.0) for s in sec_above}
        _ranked_secs = {s for s, _ in sorted(_sv_now.items(), key=lambda kv: -kv[1])[:a.top_sector]}

    cands = []
    price_scale = PriceScale(cache_path, ROOT / "data" / "adj" / "adj_factor.pkl")
    cache_end = max(mkt)
    # ------------------------------------------------------------------
    # 漏斗诊断（★ 默认关闭；仅 `--funnel-out` 时启用，不影响任何选股结果）
    # ------------------------------------------------------------------
    # 为什么写在策略文件里而不是另写一个脚本：漏斗必须**逐层等于真实代码的判定**。
    # 另写一份等于复制 20 个谓词，任何一次参数改动都会静默漂移 —— 那种「看起来
    # 很专业的漏斗图」比没有更危险。这里的记录点与每个 `continue` 一一对应，
    # 且末尾用「各层之和 + 存活数 == 全库代码数」自校验，对不上就报错。
    FN: dict[str, list[str]] = {} if a.funnel_out else None

    def _fn(stage: str, c: str) -> None:
        if FN is not None:
            FN.setdefault(stage, []).append(c)

    def _fs(stage: str, _cs) -> None:
        """板块级剔除：整批记到该层。只记当日有行情的票，避免与 S1 重复计数。"""
        if FN is not None:
            FN.setdefault(stage, []).extend(
                c for c in _cs if np.isfinite(C[i, ci[c]]))

    # ★ 2026-12-09：上市<60交易日 / ST / 科创 / 创业 / 北交 合并为**股票池一行 S0**，
    #   在板块层之前统一过滤；后续不再逐票重复 S10-S14。
    _pool_bad: set[str] = set()
    for c in codes:
        j = ci.get(c)
        if j is None or not np.isfinite(C[i, j]):
            _fn("S1", c)
            _pool_bad.add(c)
            continue
        _s = ind.get(c)
        # sec_above 只收录「成员数 >= 5」的行业 ⇒ 未收录 = 无行业分类或成员太少
        if (not _s) or (_s not in sec_above):
            _fn("S2", c)
            _pool_bad.add(c)
            continue
        if V7.is_excluded_code(c, _excl) or (not eligible(master, c, target, _excl, bool(a.exclude_st))):
            _fn("S0", c)
            _pool_bad.add(c)
            continue
        if (a.min_list_days > 0 and _has_data[j] and _first_ok[j] > 0
                and (i - int(_first_ok[j])) < a.min_list_days):
            _fn("S0", c)
            _pool_bad.add(c)
            continue
    # 板块成员只保留通过股票池的票；否则 S3/S4/S31 的整批剔除会把已剔除票重复计数。
    sectors = {s: [c for c in cs if c not in _pool_bad] for s, cs in sectors.items()}
    sectors = {s: cs for s, cs in sectors.items() if cs}

    for s, cs in sectors.items():
        # 大盘闸门（MA / 成交额）不过 ⇒ 当日直接空仓（不逐票判断）。
        if not _mkt_pass:
            break
        # ★ 拆开只为分层：「行业成员<5」的板块压根没进 sec_above，
        #   其成员已在 S2 记过 ⇒ 这里必须直接跳过，否则同一批票会被记两次。
        if s not in sec_above:
            continue
        if not sec_above[s][i]:
            _fs("S3", cs)
            continue
        if s in sec_updown and np.isfinite(sec_updown[s][i]) and sec_updown[s][i] < 1.0:
            _fs("S4", cs)
            continue
        if _ranked_secs is not None and s not in _ranked_secs:
            _fs("S5", cs)
            continue
        if a.min_sec_ret5 > -90:
            _r5 = sec_strength5.get(s, np.full(n_d, np.nan))[i]
            if not np.isfinite(_r5) or _r5 * 100 < a.min_sec_ret5:
                _fs("S6", cs)
                continue
        # align_mode=1：牛市要求行业 ETF 多头排列；熊市只做红利类（与回测 run_mode 对齐）
        if a.align_mode:
            if a.run_mode == "bull" and mkt_bull[i]:
                if s not in sec_bull or not bool(sec_bull[s][i]):
                    _fs("S7", cs)
                    continue
            elif a.run_mode == "bear" and mkt_bear[i]:
                if s not in DIVETFS:
                    _fs("S8", cs)
                    continue
        if getattr(V7, "ENTRY_SECTOR_MA_NONBEAR", ()):
            if s not in sec_nonbear or not bool(sec_nonbear[s][i]):
                _fs("S31", cs)
                continue
        lo = sec_low_i[s][i]
        for c in cs:
            j = ci.get(c)
            # ★ 拆成两段只为漏斗分层：原写法是一条 `continue`，语义完全相同。
            #   「当日无行情」已在 S1 记过，这里不再重复计。
            if j is None or not np.isfinite(C[i, j]):
                continue
            _ma_win = max(int(getattr(V7, "MIN_MA_VALID", 7)),
                          int(getattr(a, "entry_ma", 7) or 7))
            if (not np.isfinite(ma7[i, j])
                    or int(np.isfinite(C[max(0, i - _ma_win):i, j]).sum()) < _ma_win):
                # ★ 2026-12-04：不再只看「ma7 非 NaN」。nanmean 只要窗口内 1 天有值就非 NaN
                #   ⇒ 复牌股/次新股会用「1 个收盘价」当 MA7 通过本层（见 config.MIN_MA_VALID）
                _fn("S9", c)
                continue
            if A[i, j] < a.min_amt:
                _fn("S15", c)
                continue
            # ★ 市值上限（亿元）：与回测 800 亿口径一致。面板缺该股 ⇒ 跳过（fail-closed）
            if a.max_mv > 0 or a.mv_min > 0:
                _mv = mv_panel.get(c)
                if _mv is None:
                    _fn("S16", c)
                    continue
                if a.mv_min > 0 and _mv < a.mv_min:
                    _fn("S17", c)
                    continue
                if a.max_mv > 0 and _mv > a.max_mv:
                    _fn("S17", c)
                    continue
            # ★★ 2026-12-02：**删除 C（弱上穿）/ A（缩量贴线）两个形态分支**。
            #   依据：A 已实证稀释收益（+0.92%/笔），线上 `TYPES` 自 2026-12-01 起恒为 "B"，
            #   两条 elif 自那时起就是**死代码**（算出来也必然被下面 types 过滤掉）。
            #   现在把 B 的三个条件逐条展开、每条单独记漏斗层（用户要求可分层看）：
            #     ① 收盘上穿 MA7  ② 涨幅 > PCT_B   ③ 成交额 > VOL_B × 前5日均成交额
            #   ⚠ 三条都是 AND，原来合成一层时看不出「卡在哪一条」。
            # MA 周期可调（--entry-ma，默认 7）：MA5 用于更敏感的突破口径对比
            _mav = ma7 if a.entry_ma == 7 else _maN(a.entry_ma)
            above = C[i, j] > _mav[i, j]
            cross = above and np.isfinite(_mav[i-1, j]) and C[i-1, j] <= _mav[i-1, j]
            # ★ 2026-12-03（用户定 A 方案）：新增第二类买点「突破后回踩再上车」
            #   过去 SECOND_ENTRY_DAYS(10) 日内出现过「上穿MA7 + 涨幅>PCT_B」，
            #   今日：收盘>MA7 且>MA28、最低价触及 MA7*1.01、成交额>VOL_B×前5日均成交额、涨幅 0~PCT_B。
            #   与回测 research/rebuild/topdown_v9.py 的 --second-entry-days 同规则。
            _second = False
            if not cross and a.second_entry_days > 0 and np.isfinite(ma28[i, j]):
                if (C[i, j] > _mav[i, j] and C[i, j] > ma28[i, j]
                        and np.isfinite(LO[i, j]) and LO[i, j] <= _mav[i, j]*1.01
                        and np.isfinite(vma5[i, j]) and A[i, j] > a.vol_b*vma5[i, j]
                        and 0 < P[i, j] <= a.pct_b):
                    for _k in range(1, a.second_entry_days + 1):
                        _bk = i - _k
                        if _bk < 1 or not (np.isfinite(_mav[_bk, j]) and np.isfinite(_mav[_bk-1, j])):
                            continue
                        if (C[_bk, j] > _mav[_bk, j] and C[_bk-1, j] <= _mav[_bk-1, j]
                                and P[_bk, j] > a.pct_b):
                            _second = True
                            break
            if not cross and not _second:
                _fn("S18", c)
                continue
            if not _second and P[i, j] <= a.pct_b:
                _fn("S19", c)
                continue
            vma = vma5[i, j]
            if not _second and not (np.isfinite(vma) and A[i, j] > a.vol_b*vma):
                _fn("S20", c)
                continue
            if a.pct_max < 90 and P[i, j] > a.pct_max:
                _fn("S21", c)
                continue
            # ★ 2026-12-05（S29）：换手率相对自身 20 日均换手放大超上限 ⇒ 不买。
            #   与回测同一规则（`topdown_v9` 的 `_tr / _tr20 > a.turn_ratio_max`）；
            #   缺数据时**fail-closed**（与内核一致，缓存实测 100% 覆盖 ⇒ 不影响正常日）。
            if getattr(a, "turn_ratio_max", 1e9) < 1e8:
                _tr_now, _tr20 = TR[i, j], TR20[i, j]
                if not (np.isfinite(_tr_now) and np.isfinite(_tr20) and _tr20 > 0):
                    _fn("S29", c)
                    continue
                if _tr_now / _tr20 > a.turn_ratio_max:
                    _fn("S29", c)
                    continue
            if a.entry_ma28 and not (np.isfinite(ma28[i, j]) and C[i, j] > ma28[i, j]):
                _fn("S22", c)
                continue
            _bull_ma = tuple(getattr(V7, "ENTRY_STOCK_MA_BULL", ()) or ())
            if _bull_ma:
                _w = max(_bull_ma)
                if i < _w:
                    _fn("S32", c)
                    continue
                _seg = C[i-_w:i, j]
                # ★ 2026-12-08 审计（E1）：补 `> 0`，与 research 的
                #   `np.all(np.isfinite(prior) & (prior > 0))`（v7_alignment_entry.alignment）
                #   逐字对齐。此前只查 isfinite ⇒ 前复权序列若出现 0/负值（脏数据、极端除权），
                #   研究侧拒单、实盘放行，属静默分叉（实测基准 0 笔，但口径必须一致）。
                if not np.all(np.isfinite(_seg) & (_seg > 0)):
                    _fn("S32", c)
                    continue
                _means = [float(_seg[-p:].mean()) for p in _bull_ma]
                if not all(_means[k] > _means[k+1] for k in range(len(_means)-1)):
                    _fn("S32", c)
                    continue
            if a.concept_mode and mkt_bull[i]:
                cls = code_concepts.get(c, [])
                if not any(concept_bull[nm][i] for nm in cls):
                    _fn("S23", c)
                    continue
            if np.isfinite(up20[i, j]) and np.isfinite(dn20[i, j]) and up20[i, j] < dn20[i, j]:
                _fn("S24", c)
                continue
            gain = C[i, j]/C[lo, j] - 1 if np.isfinite(C[lo, j]) and C[lo, j] > 0 else -9
            # ★ 与回测 `topdown_v9.py` 同规则：自板块低点涨幅必须 >= 0（2026-12-01 审计后下沉到策略层）
            #   此前这条过滤**只写在运营壳** `quant_v7.py::_pickable()` 里，策略层没有 ⇒
            #   直接跑 pick_v7（paper_record / 人工复核 / 换壳 / 第三方消费者）会带出 gain<0 的票。
            #   方向必须看准（这条注释一度被人读反）：
            #     **保留**本过滤（= 现行线上 / 回测口径） = **108 笔 / +770.52% / 回撤 42.69%**
            #     **删掉**本过滤（= 反向对照实验）        = **111 笔 / +298.14% / 回撤 47.22%**
            #     （旧股票池口径：保留 110 笔 / +807.4% / 50.0% ｜ 删掉 113 笔 / +376.0% / 53.5%）
            #   ⇒ 是「删掉才腰斩」，不是「加上才下降」：多出的票改变了 2022 的持仓路径，
            #     收益 −472pp（旧池 −431pp）、回撤还更高。所以它是收益来源的一部分，禁止为了「多出信号」删掉。
            #   独立信号口径（`--max-pos 50` 去路径依赖）：保留 +2.085%/笔（253 笔）｜
            #     删掉 +1.319%/笔（279 笔）⇒ 被它剔掉的 19 笔均值 **−9.16%**（典型亏损票）。
            if gain < 0:
                _fn("S25", c)
                continue
            if _tech_keys and not all(_tech_masks[k][i, j] for k in _tech_keys):
                continue
            if a.turn_min >= 0 and (not np.isfinite(TR[i, j]) or TR[i, j] < a.turn_min):
                continue
            if np.isfinite(TR[i, j]) and TR[i, j] > a.turn_max:
                continue
            _cand_rr = np.nan
            if a.min_rr > 0:
                _cand_rr = _rr_tech(i, j)
                if (not np.isfinite(_cand_rr)) or _cand_rr < a.min_rr:
                    continue
            _e = etf.get(s) or {}
            _etf_nm = _e.get("name", "")
            _etf_cd = _e.get("code", "")
            _all_c = [nm for nm, _cs in ths_mem.items() if c in _cs]
            _bull_c = [nm for nm in _all_c if nm in concept_bull and bool(concept_bull[nm][i])]
            _conc = _bull_c[:3] if _bull_c else _all_c[:3]
            _sv = sec_strength5.get(s, np.full(n_d, np.nan))
            _svr = sec_strength.get(s, np.full(n_d, np.nan))
            signal_close = price_scale.raw_close(c, target, C[i, j], cache_end)
            cands.append({"code": c, "name": names.get(c, c), "sector": s,
                          "_rank": rank_key(a.rank, sector_strength=_svr[i], in_sec_pct=P[i, j],
                                            gain_since_low=gain, bull_concepts=len(_bull_c)),
                          # `sector_5d` 语义固定 = 板块近 5 日涨幅（展示/推送沿用，勿改成排序口径）
                          "sector_5d": round(float(_sv[i])*100, 2) if np.isfinite(_sv[i]) else None,
                          # `sector_strength` = **排序实际用的强度**（随 --sector-rank 变化）
                          "sector_strength": (round(float(_svr[i])*100, 3)
                                              if np.isfinite(_svr[i]) else None),
                          "sector_rank_mode": a.sector_rank,
                          "sector_etf": _etf_nm, "sector_etf_code": _etf_cd,
                          "concepts": _conc[:3],
                          "n_bull_concepts": len(_bull_c),
                          "concept_aligned": bool(_bull_c),
                          # 2026-12-02：A/C 形态已删除，候选只可能是「放量突破」一种
                          # 2026-12-03：区分两类买点，推送/表格都看得到
                          "type": "放量突破(二次)" if _second else "放量突破",
                          "pct": round(float(P[i, j]), 2), "gain_since_low": round(float(gain), 4),
                          # 次日高开放弃线：与回测「次日开盘 ≥ 信号日收盘×(1+9.5%)」同一条规则，
                          # 推送据此印出「开盘价 ≥ XX.XX 元则放弃」（见 config.ABORT_OPEN_GAP_PCT）
                          "signal_close": signal_close,
                          "abort_open_above": float(high_open_cutoff(signal_close, V7.ABORT_OPEN_GAP_PCT)),
                          "amt_yi": round(float(A[i, j])/1e8, 2),
                          # ★ 2026-12-05：换手率与「相对 20 日均换手倍数」（供复核该票是否贴上限）
                          "turnover_rate": (round(float(TR[i, j]), 2)
                                            if np.isfinite(TR[i, j]) else None),
                          "turn_ratio_20d": (round(float(TR[i, j]/TR20[i, j]), 2)
                                             if (np.isfinite(TR[i, j]) and np.isfinite(TR20[i, j])
                                                 and TR20[i, j] > 0) else None)})
    # ★ 2026-12-03 情绪闸门：情绪 < SENT_BUY_MIN 不开新仓（PIT，用序列里 d 当天分值）
    _SENT_SERIES = {}
    try:
        _sp = ROOT / "data" / "sentiment" / "series.pkl"
        if _sp.exists():
            _SENT_SERIES = pickle.loads(_sp.read_bytes())
    except Exception:
        _SENT_SERIES = {}
    # ★ 2026-12-04 修：原来写 str(d)，d 是循环残留变量（可能不是信号日）→ 必须用 target
    _sent = _SENT_SERIES.get(str(target))
    if _sent is None:
        # ★ 2026-12-04：当日分还没生成（盘中快照/当日 20:00 前）→ 用盘中实时分兜底，
        #   否则盘中快照选股会绕过情绪闸门（sentiment_intraday.json 由 30 分钟扫描写）
        try:
            _ij = json.loads((ROOT / "reports" / "sentiment_intraday.json").read_text(encoding="utf-8"))
            if str(_ij.get("date")) == str(target):
                _sent = int(_ij.get("score"))
        except Exception as _e:  # noqa: BLE001
            print(f"[warn] 盘中情绪兜底读取失败：{_e}", file=sys.stderr)
    _sent_blocked = False
    # ★ 2026-12-09：情绪闸门延后到涨停家数门/尾盘过滤之后执行（见下方）。
    #   原来在这里直接清空 cands，导致低情绪日漏斗看不到 S26 等后续约束；
    #   选股结果不变（仍是不开新仓），但漏斗能展示「若情绪通过，还差哪一关」。

    # 2026-12-06 涨停家数门（市场级，与回测内核同规则）：信号日全市场涨停家数 < MIN_LIMIT_UP
    #   => 不开新仓。数据 data/limit/limit_list.pkl（Tushare 涨停池，按日）。
    _lu_blocked = False
    _lu_count = None
    try:
        _ll = pickle.loads((ROOT / "data" / "limit" / "limit_list.pkl").read_bytes())
        # ★★ 2026-12-06 审计（A1）修：`len(_ll.get(d) or [])` 在**当日无记录**时返回 0，
        #   而不是 None ⇒ 下面 `_lu_missing` 恒为 False，「缺日放行」这条声明**从未生效**。
        #   后果：涨停池还没更新（Tushare 延迟、抓取失败、当日停牌）时，实盘会把它当
        #   「0 家涨停」→ **静默拦掉全部买入**；而回测 `ladder_day.get(d)` 为 None 时是放行
        #   ⇒ 同一天实盘空仓、回测有仓，正是本项目最忌讳的「两侧反向的静默降级」。
        #   现在显式区分「无记录（None）」与「有记录但为 0 家」，与内核 fail-open 对齐。
        _lu_rows = _ll.get(str(target))
        _lu_count = (len({r["ts_code"] for r in _lu_rows if r.get("ts_code")})
                     if _lu_rows is not None else None)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 涨停池读取失败：{_e}", file=sys.stderr)
    _lu_min = int(getattr(a, "min_limit_up", 0) or 0)
    # P1-1（2026-12-06 审计）：缺当日记录（Tushare 延迟/停牌日）⇒ **放行**并与回测一致；
    #   只有「有记录且家数不足」才拦。
    _lu_missing = _lu_count is None
    if _lu_missing and _lu_min > 0:
        print(f"[涨停家数门] ⚠ {target} 无涨停池记录 ⇒ 本门**放行**（与回测 fail-open 一致；"
              f"若当日确有记录请先补 data/limit/limit_list.pkl）", file=sys.stderr)
    if _lu_min > 0 and (not _lu_missing) and _lu_count < _lu_min:
        if cands:
            for _c in cands:
                _fn("S30", _c["code"])
        cands = []
        _lu_blocked = True
        print(f"[涨停家数门] 涨停 {_lu_count} < {_lu_min} => 今日不开新仓", file=sys.stderr)

    # ★ 2026-12-03：尾盘30分钟过滤（信号日 14:30→15:00 涨幅 > TAIL30_MAX 则不买）
    #   依据：90 笔分钟检验 corr=-0.213；剔除 >0.5% 后 74 笔/+934.5%（基准 +718.9%），
    #   剔最赚 1/2/3 笔后优势仍 +149/+111/+86pp ⇒ 非尾部驱动。
    if cands and getattr(a, "tail30_max", None) not in (None, -1):
        _tc_path = ROOT / "data" / "minute" / "tail30_cache.pkl"
        _tc = pickle.loads(_tc_path.read_bytes()) if _tc_path.exists() else {}
        _kept = []
        for _c in cands:
            _k = f"{target}_{_c['code']}"
            _v = _tc.get(_k)
            if _v is None or not np.isfinite(_v):
                # 缓存未命中时，与回测同样优先使用信号日的本地分钟线。
                from scripts.rebuild_tail30_cache import tail30
                try:
                    _v = tail30(target, _c["code"])
                except (OSError, ValueError, KeyError):
                    _v = None
            if _v is None and getattr(a, "tail30_online", 1):
                # 2026-12-03：缓存缺失时现场抓（信号日 14:30→15:00），抓到即写缓存
                try:
                    from scripts.fetch_tail30 import fetch_one as _f30
                    _v = _f30(target, _c["code"])
                except Exception:
                    _v = None
                if _v is not None and np.isfinite(_v):
                    from scripts.rebuild_tail30_cache import update_cache
                    try:
                        update_cache(_tc_path, {_k: _v})
                    except OSError as exc:
                        print(f"[尾盘] 缓存写入失败，采用本次已取得的行情：{exc}", file=sys.stderr)
            if _v is None or not np.isfinite(_v):
                # ★ 2026-12-09 修复：尾盘30分钟是 P01 的买点输入，不能「缺数据就放行」。
                #   原实现 fail-open 会让候选在分钟/VIP 不可用时**静默通过**过滤器，
                #   与回测「有 tail30 值才过滤」的语义不一致；现改为 fail-closed：剔除并记录。
                print(f"[尾盘] {target} {_c['code']} 无分钟数据 ⇒ 剔除（fail-closed）", file=sys.stderr)
                if FN is not None:
                    _fn("S26", _c["code"])
                continue
            if _v > a.tail30_max:
                if FN is not None:
                    _fn("S26", _c["code"])
                continue
            _c["tail30"] = round(float(_v), 2)
            _kept.append(_c)
        cands = _kept

    # ★ 2026-12-09：情绪闸门后置（原在涨停家数门之前）。低情绪日仍清空候选，
    #   但先让 S30/S26 等市场/尾盘约束跑完，漏斗不再把后续约束藏掉。
    if _sent is not None and _sent < int(getattr(V7, "SENT_BUY_MIN", 0)):
        if cands:
            for _c in cands:
                _fn("S27", _c["code"])
        cands = []
        _sent_blocked = True
        print(f"[情绪闸门] 温度分 {_sent} < {V7.SENT_BUY_MIN} ⇒ 今日不开新仓", file=sys.stderr)

    # 排序：只做最强。板块强度第一键（口径随 --sector-rank），同强度按 rank 决定的次键。
    # ★ 2026-12-05（D2）：排序键改走 `engine.v7_rank.rank_key()` —— 与回测内核同一实现。
    #   此前本文件按升序排 `-pct`（=板块内取当日涨幅**最强**），而回测取 `max(-pct)`
    #   （=取**最弱**），两处注释却都写「取最强」⇒ 证据与实盘行为不一致。
    #   现在两侧都调同一个函数，函数返回「越大越好」的键，这里只需 reverse=True。
    if a.include_shadow:
        from engine.v7_shadow_signals import shadow_signals
        shadow = shadow_signals(target, days[i-1], cands,
                                {c["code"]: C[:i, ci[c["code"]]] for c in cands})
    cands.sort(key=lambda x: x["_rank"], reverse=True)
    for row in cands:
        del row["_rank"]
    # ★ 2026-12-05（D3）：`--max-per-sec` 此前零引用。含义是「同一板块最多保留 N 只候选」，
    #   在 MAX_POS=1 的单票口径下不改变今天买谁，但换池/多仓场景（策略页 --max-pos>1）
    #   必须真的生效，否则又是一个「声明了但不起作用」的参数。
    if a.max_per_sec and a.max_per_sec > 0:
        _per: dict[str, int] = {}
        _kept = []
        for _c in cands:
            _s0 = _c.get("sector") or ""
            if _per.get(_s0, 0) >= a.max_per_sec:
                if FN is not None:
                    _fn("S28", _c["code"])
                continue
            _per[_s0] = _per.get(_s0, 0) + 1
            _kept.append(_c)
        cands = _kept
    # ------------------------------------------------------------------
    # 漏斗落盘 + 自校验（仅 --funnel-out）
    # ------------------------------------------------------------------
    # 大盘量能闸门不过 ⇒ 不写逐票漏斗（否则自校验对不上）；面板用 res.market_gate 画一层。
    if FN is not None:
        # ★ 文案写**正向条件**（"满足什么才能进入下一层"），不写剔除原因：
        #   面板按「通过多少只」读；负向措辞（"涨量≤跌量"）要读者自己反转语义。
        _mv_label = (f"市值在 {a.mv_min:.0f}~{a.max_mv:.0f} 亿" if a.mv_min > 0
                     else f"市值 ≤ {a.max_mv:.0f} 亿")
        _LABELS = {
            "S1":  "有当日行情（未停牌/未退市/在窗口内）",
            "S2":  "有行业分类（行业成员 ≥ 5）",
            "S0":  (f"股票池：上市 ≥ {a.min_list_days} 交易日、非ST、非科创/创业/北交"
                    if a.min_list_days > 0 else "股票池：非ST、非科创/创业/北交"),
            "S3":  "板块站上自身 MA7",
            "S4":  "板块近20日上涨日量能 > 下跌日",
            "S5":  f"板块在最强 {a.top_sector} 名内",
            "S6":  (f"板块近5日涨幅 ≥ {a.min_sec_ret5}%"
                    if a.min_sec_ret5 > -90 else "板块5日强度门槛（关闭）"),
            "S7":  "板块多头排列（牛市校验）",
            "S31": ("板块 MA10/30/60 非严格空头"
                    if getattr(V7, "ENTRY_SECTOR_MA_NONBEAR", ()) else "板块 MA 排列（关闭）"),
            "S8":  "熊市只做红利板块",
            "S9":  "有 MA7（前 7 日内有有效收盘）",
            "S15": f"成交额 ≥ {a.min_amt/1e8:.2f} 亿",
            "S16": "市值面板有该股",
            "S17": _mv_label,
            # —— B 买点的三条 AND 条件，逐条分层，方便看卡在哪一条 ——
            "S18": "今日上穿 MA7（昨收 ≤ MA7、今收 > MA7）",
            "S19": f"涨幅 > {a.pct_b}%",
            "S20": f"成交额 > {a.vol_b}× 前5日均成交额",
            # ★ 2026-12-05 新增层（编号 S29 但逻辑上紧跟 S20；显示顺序由下方 `_order` 决定）
            "S29": (f"换手率 ≤ {a.turn_ratio_max:g}× 20日均换手"
                    if getattr(a, "turn_ratio_max", 1e9) < 1e8 else "换手率上限（关闭）"),
            "S30": f"涨停家数 ≥ {int(getattr(a, 'min_limit_up', 0) or 0)}（市场赚钱效应；数据 data/limit/limit_list.pkl）",
            "S21": f"涨幅 ≤ {a.pct_max}%（不追高）",
            "S22": "收盘 > MA28",
            "S32": ("个股 MA" + "/".join(map(str, getattr(V7, "ENTRY_STOCK_MA_BULL", ()))) + " 严格多头"
                    if getattr(V7, "ENTRY_STOCK_MA_BULL", ()) else "个股 MA 排列（关闭）"),
            "S23": "概念有多头排列（牛市校验）",
            "S24": "近20日上涨日量能 > 下跌日",
            "S25": "自板块低点涨幅 ≥ 0",
            # ★ 2026-12-04 补登记（P0-1/P0-2）。此前 S26/S27 在代码里 `_fn(...)` 了，
            #   但两张表都没登记 ⇒ 自校验 `set(FN) <= set(_LABELS)` 必然失败 → 退码 6。
            #   S26：尾盘过滤剔掉候选时触发（实测 20260525，约 18% 候选日会走到）。
            #   S27：情绪闸门清空候选时触发（实测 20261120，低情绪日占 26.9%）。
            #   ⚠ 新增任何 `_fn("Sxx", ...)` 都必须同步这两张表，selftest 已加断言锁死。
            "S26": (f"信号日尾盘30分钟涨幅 ≤ {a.tail30_max}%"
                    if getattr(a, "tail30_max", None) not in (None, -1)
                    else "信号日尾盘30分钟涨幅 ≤ 不限"),
            "S27": f"大盘情绪门：温度分 ≥ {int(getattr(V7, 'SENT_BUY_MIN', 0))}（弱势日不开新仓）",
            # ★ 2026-12-05（D3）：`--max-per-sec` 落地后新增的剔除层（同板块候选上限）
            "S28": (f"同板块候选 ≤ {int(a.max_per_sec)} 只（MAX_PER_SEC）"
                    if a.max_per_sec and a.max_per_sec > 0 else "同板块候选数不限"),
        }
        _order = ["S1", "S2", "S0", "S3", "S4", "S5", "S6", "S7", "S31", "S8", "S9",
                  "S15", "S16", "S17", "S18", "S19", "S20", "S29", "S30", "S21",
                  "S22", "S32", "S23", "S24", "S25", "S26", "S27", "S28"]
        # ★ 自校验 A：标签表必须与层级顺序表**一一对应**。
        #   2026-12-02 实测踩过：改编号时旧的 `"S24": "自板块低点…"` 残留下来，
        #   dict 字面量重复键会被 Python **静默吞掉后者覆盖前者**，于是「量能」层
        #   被错标成「自板块低点」—— 图照样出得来，只是名字是错的。
        #   `len()` 比对能同时抓住「重复键」与「漏标签」两种情况。
        if len(_LABELS) != len(_order) or sorted(_LABELS) != sorted(_order) \
                or not set(FN) <= set(_LABELS):
            print(f"[漏斗] ✗ 标签表与层级表不一致（labels={len(_LABELS)} order={len(_order)}，"
                  f"未知层={sorted(set(FN) - set(_LABELS))}）", file=sys.stderr)
            return 6
        _n_acct = sum(len(v) for v in FN.values()) + len(cands)
        # ★ 2026-12-02 晚：漏斗改为**无条件输出**（定时任务每天都要看到）。
        #   大盘闸门不过时，板块循环第一轮就 `break`，逐票筛选**整段未执行**，
        #   因此只能统计到闸门之前的层。此时：
        #     · 不伪造完整链路（mode="gate_blocked" 明示）；
        #     · 把「未评估」余额显式算出来（unevaluated），避免读者把当前剩余当成最终结果；
        #     · 「合计 == 全库」这条自校验**只在 full 模式**下成立，gate_blocked 下跳过。
        _mode = "full" if _mkt_pass else "gate_blocked"
        if _mode == "full" and _n_acct != n_c:
            # 漏斗必须覆盖全库且不重复计数。对不上说明有 continue 漏记或重复记，
            # 此时**宁可不出漏斗**，也不要给一张各层加起来不等于总数的图。
            print(f"[漏斗] ✗ 自校验失败：各层合计 {_n_acct} ≠ 全库 {n_c}"
                  f"（漏记或重复计，拒绝输出漏斗）", file=sys.stderr)
            return 6
        _fn_rows = []
        _cum = n_c
        for _k in _order:
            _cs = FN.get(_k) or []
            if not _cs:
                continue
            _enter = _cum                # 进入本层的只数
            _cum -= len(_cs)             # 通过本层、可进入下一层的只数
            _fn_rows.append({
                "stage": _k, "label": _LABELS[_k],
                # ★ 口径改成「正向」（2026-12-02 用户要求）：下游一律按
                #   `enter`（进入本层）/ `passed`（通过）/ `cut`（剔除）读，
                #   不要再用「符合剔除条件的有多少」这种反向语义。
                #   `remain` 是 `passed` 的历史别名，保留只为兼容旧代码。
                "enter": _enter,
                "passed": _cum,
                "pass_rate": (round(_cum / _enter * 100, 1) if _enter else 0.0),
                "cut": len(_cs),
                "remain": _cum,
                "codes": [{"code": c, "name": names.get(c, c), "sector": ind.get(c)}
                          for c in sorted(_cs)],
            })
        _fn_doc = {
            "date": target, "market": market_state, "universe": n_c,
            "params": {"TYPES": a.types, "PCT_B": a.pct_b, "VOL_B": a.vol_b, "MIN_LIMIT_UP": _lu_min,
                       "PCT_MAX": a.pct_max, "MIN_AMT_yi": a.min_amt/1e8,
                       "MAX_MV_YI": a.max_mv, "MV_MIN": a.mv_min,
                       "MIN_SEC_RET5": a.min_sec_ret5, "TOP_SECTOR": a.top_sector,
                       "ENTRY_MA28": a.entry_ma28, "CONCEPT_MODE": a.concept_mode,
                       "ALIGN_MODE": a.align_mode, "RANK": a.rank,
                       "ENTRY_STOCK_MA_BULL": list(getattr(V7, "ENTRY_STOCK_MA_BULL", ()) or ()),
                       "ENTRY_SECTOR_MA_NONBEAR": list(getattr(V7, "ENTRY_SECTOR_MA_NONBEAR", ()) or ()),
                       "MAX_POS": a.max_pos, "exclude": list(_excl)},
            "stages": _fn_rows,
            "survivors": [{"code": c["code"], "name": c.get("name"), "sector": c.get("sector"),
                           "pct": c.get("pct"), "sector_5d": c.get("sector_5d"),
                           "gain_since_low": c.get("gain_since_low"),
                           "amt_yi": c.get("amt_yi"),
                           # ★ 2026-12-05：换手率维度（复核该票离 S29 上限有多远）
                           "turnover_rate": c.get("turnover_rate"),
                           "turn_ratio_20d": c.get("turn_ratio_20d")} for c in cands],
            # ★ 往下三个字段是 2026-12-02 晚新增，供推送/看板判断这张漏斗是否「完整」
            "mode": _mode,
            "gates": _mkt_gates,
            "unevaluated": (n_c - _n_acct),
            "check": {"accounted": _n_acct, "universe": n_c,
                      "ok": True, "mode": _mode,
                      "note": ("完整链路：各层剔除之和 + 存活数 == 全库" if _mode == "full"
                               else "大盘闸门未通过，逐票筛选未执行；仅统计到闸门之前的层，"
                                    "其余个股未评估（unevaluated）")},
        }
        Path(a.funnel_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.funnel_out).write_text(json.dumps(_fn_doc, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
        if _mode == "full":
            print(f"[漏斗] ✓ 全库 {n_c} → 逐层通过 → 存活 {len(cands)}；已写 {a.funnel_out}",
                  file=sys.stderr)
        else:
            print(f"[漏斗] ⚠ 大盘闸门未通过 → 逐票筛选未执行；已统计 {_n_acct}/{n_c} 只、"
                  f"未评估 {n_c - _n_acct} 只；已写 {a.funnel_out}", file=sys.stderr)

    res = {"date": target, "market": market_state, "industry_etf": industry_etf_meta,
           "industry_membership": industry_membership, "concept_membership": concept_membership,
           "rule_profile": V7.RULE_PROFILE, "rule_freeze_date": V7.RULE_FREEZE_DATE,
           "rule_effective_date": V7.RULE_EFFECTIVE_DATE, "stock_exit_ma_period": V7.STOCK_EXIT_MA,
           "abort_open_rounding": "ceil_cent",
           "vol_b": a.vol_b, "min_amt": a.min_amt, "min_sec_ret5": a.min_sec_ret5,
           "tail30_max": a.tail30_max, "exit_sec_drop": V7.EXIT_SEC_DROP_PCT,
           "sent_score": _sent, "sent_blocked": bool(_sent_blocked),
           # 2026-12-06 涨停家数门（市场级，与回测同规则）
           "limit_up_count": _lu_count, "limit_up_min": _lu_min,
           "limit_up_blocked": bool(_lu_blocked),
           # ★ 2026-12-06 审计（A1）：缺记录 ⇒ 本门放行，必须能在产物里看出来，
           #   否则「今天涨停家数够」与「今天没数据所以放行」外观完全相同。
           "limit_up_missing": bool(_lu_missing),
           # ★ 2026-12-05（D1）：竞价确认阈值随产物下发，让推送/看板显示的是**同一条规则**
           #   （此前 0.5 只写在 auction_check.py 里，选股产物完全没有这个字段）。
           "auction_max_gain": (float(V7.AUCTION_MAX_GAIN_PCT)
                                if int(getattr(V7, "AUCTION_FILTER", 1)) else None),
           "market_gate": _mkt_gate,
           "market_gates": _mkt_gates,
           "market_pass": bool(_mkt_pass),
           "sectors_bull": sum(1 for r in sec_rows if r["bull"]),
           "candidates": cands[:10], "concept_member_observed": member_day, "all_candidates": cands, "n_candidates": len(cands),
           "window": {"start": days[0], "end": days[-1], "n_tdays": n_d,
                      "lookback_tdays": V7.LOOKBACK_TDAYS,
                      "low_offset_used": int(n_d - 1 - V7.LOOKBACK_TDAYS),
                      "source": win_src,
                      "universe": n_c,
                      "mv_day": _mv_day, "max_mv_yi": a.max_mv},
           "filters": {"exclude_st": int(a.exclude_st),
                       "security_master_through": master["through"],
                       "eligibility_as_of": target,
                       "exclude_kcb": int(a.exclude_kcb),
                       "exclude_cyb": int(a.exclude_cyb),
                       "exclude_bj": int(a.exclude_bj),
                       "min_list_days": int(a.min_list_days),
                       "exclude_prefix": list(_excl)},
           # ★ 2026-12-06（P0-3）：指数数据来源（与回测同一份来源，便于两侧比对）
           "index_source": _idx_info}
    _out = Path(a.out) if getattr(a, "out", "") else OUT
    _out.parent.mkdir(parents=True, exist_ok=True)
    _out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.include_shadow:
        # Only the private subprocess result contains these plans. Production JSON and notifications keep their format.
        shadow.update(rule_profile=V7.RULE_PROFILE, min_sec_ret5=a.min_sec_ret5,
                      params=V7.as_backtest_args(), industry_etf=industry_etf_meta, industry_membership=industry_membership,
                      concept_membership=concept_membership,
                      concept_member_observed=member_day, limit_up_count=_lu_count, sentiment=_sent,
                      market_pass=bool(_mkt_pass), limit_up_blocked=bool(_lu_blocked), sentiment_blocked=bool(_sent_blocked))
        res["_shadow_signals"] = shadow
    # 面向飞书的摘要
    print(f"【v7 收盘信号 · 基准日 {target}】市场：{market_state}，多头板块 {res['sectors_bull']} 个")
    if not _mkt_pass:
        _bad = [g for g in _mkt_gates if not g["pass"]]
        print("【大盘闸门】" + "；".join(
            f"{g['label']} 未达标（实际 {g.get('value')}）" for g in _bad) + " → 当日空仓",
            file=sys.stderr)
    if not cands:
        print("今日无符合条件标的 → 空仓/不新增")
    else:
        _by = {}
        for c in cands:
            _by.setdefault(c.get("type"), []).append(c)
        for _t, _lst in _by.items():
            print(f"【{_t}】可选 {len(_lst)} 只：")
            for k, c in enumerate(_lst[:max(1, a.max_pos)], 1):
                _cn = "、".join(c.get("concepts") or []) or "—"
                _etf = c.get("sector_etf") or "（无对应ETF）"
                _ecode = c.get("sector_etf_code") or ""
                print(f"{k}. {c.get('name', c['code'])}（{c['code']}）｜信号日涨幅 {c['pct']}%｜成交额 {c['amt_yi']} 亿")
                print(f"   行业：{c['sector']} → {_etf}（{_ecode}）")
                print(f"   概念：{_cn}")
        _pos = max(1, a.max_pos)
        _w = f"{1/_pos:.0%}"
        _sl_txt = (f"执行端止损 −{V7.EXEC_STOP_LOSS:.0f}%" if V7.EXEC_STOP_LOSS > 0 else "不设固定止损")
        print(f"执行：次日（下一个交易日）开盘价买入，最多 {_pos} 只、单只 {_w} 仓；"
              f"个股收盘跌破前 {V7.STOCK_EXIT_MA} 日均线触发卖点；{_sl_txt}")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
