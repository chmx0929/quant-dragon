#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隔夜外盘信号（美股/港股隔夜涨跌 → A股今日开盘的环境提示）。

★ 定位（2026-10-23，经 `artifacts/research_overnight_global.py` 验证后接入；该脚本已于
  2026-11-02 清理移除，结论见 旧版 README §23）：
  只作**盘前环境提示层**，不改变买区、不改变选股 —— 买区是 T-1 官方 K 线算的固定
  技术位；低开对「低吸」反而让现价更接近买区下沿（更便宜的买入价）。

验证结论（954 个交易日，2023~2026）：
  纳指隔夜跌 >2% → A股次日开盘均值 -0.65%、低开概率 91%（皮尔逊 r=0.196，弱正相关）。
  极端情况信号强、但 r 低 ⇒ 只能「提示大概率低开」，不能精确预测低开幅度。

数据：`index_global`（IXIC 纳指 / SPX 标普 / DJI 道指 / HSI 恒生 / XIN9 富时A50）。
时区：美股 T-1 收盘（北京时间 T 日凌晨）→ A股 T 开盘（北京时间 T 早 9:30）。
"""
from __future__ import annotations

from datetime import datetime, timedelta


def _latest_global_row(pro, max_back: int = 5) -> dict:
    """找最近一个「有美股数据」的交易日，返回该行（含 IXIC/SPX/DJI/HSI）。"""
    today = datetime.now()
    for i in range(max_back):
        d = (today - timedelta(days=i)).strftime("%Y%m%d")
        try:
            g = pro.index_global(trade_date=d)
        except Exception:  # noqa: BLE001
            continue
        if g is None or not len(g):
            continue
        by_code = {str(r["ts_code"]): r for _, r in g.iterrows()}
        if "IXIC" in by_code:
            return {"date": d, **by_code}
    return {}


def overnight_signal(pro=None) -> dict:
    """返回昨夜外盘信号。无数据 / 拉取失败时返回 `{"ok": False}`（降级，不打断）。"""
    try:
        from datahub.rate_limit import get_pro
        pro = pro or get_pro()
        row = _latest_global_row(pro)
    except Exception:  # noqa: BLE001
        return {"ok": False}

    def pct(code):
        """取某个海外指数的隔夜涨跌幅（%）；该指数缺失/字段坏 ⇒ None（不是 0）。"""
        r = row.get(code)
        if r is None:
            return None
        try:
            return round(float(r["pct_chg"]), 2)
        except (TypeError, ValueError, KeyError):
            return None

    ix = pct("IXIC")
    sp = pct("SPX")
    dj = pct("DJI")
    hs = pct("HSI")
    a50 = pct("XIN9")
    date = row.get("date") or ""
    if ix is None and sp is None and hs is None:
        return {"ok": False}

    # ★ 阈值（对齐验证分桶）：纳指跌 >2% = 强信号（历史低开 91%）；>1.5% 或标普/恒生
    #   大跌 = 一般偏弱提示。涨 >2% 也可提示「大概率高开」。其余不提示（避免噪声）。
    big_drop = (ix is not None and ix < -2.0) or (hs is not None and hs < -3.0)
    mild_drop = ((ix is not None and ix < -1.5) or (sp is not None and sp < -1.5)
                 or (hs is not None and hs < -2.0))
    big_rise = (ix is not None and ix > 2.0)

    # ★★ 2026-11-06 修表述 bug：原模板把「纳指、标普、恒生」三个名字写死，无论涨跌都照列。
    #   实测 11-06：纳指 −5.52%、标普 −4.36%，但**恒生 +3.67%** 也跟着出现在"大跌"句里，
    #   读起来像港股也暴跌。改为**只列真正下跌的指数**，上涨的单独标注背离。
    def _pct(v):
        return ("%.2f%%" % v) if v is not None else "—"

    _fell = [(n, v) for n, v in (("纳指", ix), ("标普", sp), ("道指", dj), ("A50", a50))
             if v is not None and v < 0]
    _rose = [(n, v) for n, v in (("纳指", ix), ("标普", sp), ("道指", dj), ("A50", a50))
             if v is not None and v > 0]
    _fell_txt = "、".join(f"{n} {_pct(v)}" for n, v in _fell) or "—"
    _rose_txt = "、".join(f"{n} {_pct(v)}" for n, v in _rose)

    note = ""
    if big_drop:
        _hs_txt = ""
        if hs is not None:
            _hs_txt = (f"（港股 11-05 **当日** {_pct(hs)}，与美股隔夜跌势背离；"
                       f"恒生不是隔夜口径，勿混为一谈）")
        note = ("昨夜外盘大跌：%s（%s）%s。历史统计：纳指隔夜跌超 2%% 的 "
                "46 个交易日，A股次日低开概率 91%%、平均低开 -0.65%% ⇒ 今日大概率低开，"
                "低吸单可能更好成交，但情绪偏弱、注意系统性风险。"
                % (_fell_txt, date, _hs_txt))
    elif mild_drop:
        note = ("昨夜外盘偏弱：%s（%s）。今日可能低开，低吸单或更易成交。"
                % (_fell_txt, date))
    elif big_rise:
        note = ("昨夜外盘大涨：纳指 %.2f%%（%s）。历史统计：纳指隔夜涨超 2%% 的 47 个交易日，"
                "A股次日高开概率 72%% ⇒ 今日可能高开，低吸单或更难成交。" % (ix, date))

    # 黄金 / 原油（上期所 AU、上能源 SC）：取最近两根日线算涨跌幅
    gold = oil = None
    commodity_error = ""
    try:
        _end = date or ""
        for _code, _k in (("AU.SHF", "gold"), ("SC.INE", "oil")):
            _df = pro.fut_daily(ts_code=_code, start_date=_end, end_date=_end)
            if _df is None or len(_df) < 2:
                _df = pro.fut_daily(ts_code=_code, end_date=_end)
            if _df is None or len(_df) < 2:
                continue
            _df = _df.sort_values("trade_date")
            _r = _df.iloc[-1]
            _p = _df.iloc[-2]
            if _r["close"] and _p["close"]:
                _v = round((float(_r["close"]) / float(_p["close"]) - 1) * 100, 2)
                if _k == "gold":
                    gold = _v
                else:
                    oil = _v
    except Exception as e:  # noqa: BLE001
        # ★ 2026-11-12：原为 `pass`（静默吞掉），违反了项目「全仓 except: pass 清零」的
        #   P2-H 纪律。黄金/原油只是**可选**上下文，取不到不应中断整个外盘判断，
        #   但必须**留下痕迹** —— 否则"没取到"和"取到了 0"在结果里完全同形。
        commodity_error = f"{type(e).__name__}: {str(e)[:120]}"

    return {
        "ok": True, "date": date,
        "ixic": ix, "spx": sp, "dji": dj, "hsi": hs, "a50": a50,
        "gold": gold, "oil": oil,
        "alert": bool(note), "note": note,
        # 空串＝黄金/原油取数正常；非空＝该段失败（不影响指数判断，但可被审计发现）
        "commodity_error": commodity_error,
    }
