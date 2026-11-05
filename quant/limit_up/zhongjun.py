# -*- coding: utf-8 -*-
"""中军识别 —— 龙头战法「压舱石」层。

★ 关键设计修正（2026-09-30 实测发现）
------------------------------------
上一版把中军识别限制在**涨停名单内**，导致中军几乎全部识别失败。
原因：中军的定义就是"**不一定要涨停**，但市值大、成交额大、机构能参与"。
典型的房地产中军 —— 万科A（9/29 成交 31.8 亿、尾盘封板）—— 在
limit_list_d 里确实出现了，但真正的中军如"保利发展""招商蛇口"
在多数交易日**根本不涨停**，因此必须从**板块全成分股**里扫描。

正确做法
--------
1. 对每个活跃题材，取其成分股全集（不只是涨停股）
2. 在成分股中按 [流通市值, 成交额] 双门槛筛出候选中军
3. 用"是否放量上涨 + 是否跑赢板块"确认其**参与度**

机构参与度的近似代理（无 Level-2 数据时的最优解）
------------------------------------------------
- 成交额占比：个股成交额 / 板块总成交额（容量越大越吃资金）
- 换手率：放量但换手不过高 → 更可能是机构而非游资对倒
- 涨幅温和但成交巨大 → 典型"大资金建仓"特征
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config.settings import ZHONGJUN_AMOUNT_MIN, ZHONGJUN_FLOAT_MV_MIN


@dataclass
class ZhongJunCandidate:
    """中军候选（题材内**大市值 + 大成交**的机构型标的）。

    中军的用途是判断「题材有没有大资金承接」，不是买入标的本身 ——
    `score` 是排序标签，`reason` 才是给人看的依据。
    """

    ts_code: str
    name: str
    float_mv_yi: float          # 流通市值（亿）
    amount_yi: float            # 成交额（亿）
    pct_chg: float              # 涨跌幅 %
    turnover_rate: float = 0.0  # 换手率 %
    is_limit_up: bool = False   # 是否涨停
    score: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        """浅拷贝成 dict（金额字段已是**亿元**，不要再换算）。"""
        return self.__dict__.copy()


def score_zhongjun(float_mv_yi: float, amount_yi: float, pct_chg: float,
                   turnover_rate: float = 0.0, is_limit_up: bool = False) -> tuple[float, str]:
    """中军评分：市值容量 + 成交额容量 + 机构型量价特征。

    评分维度
    --------
    - 容量分(0~4)：流通市值越大，越能承接大资金
    - 成交分(0~4)：成交额越大，说明资金真实参与
    - 机构特征分(0~3)：
        · 上涨但未涨停(+1.5) —— 大资金不急于封板，更从容
        · 成交额大但换手温和(+1.0) —— 机构而非游资
        · 温和上涨(0~5%)而非暴涨(+0.5) —— 趋势型资金
    """
    s, reasons = 0.0, []

    # 容量分
    if float_mv_yi >= 1000:
        s += 4.0; reasons.append("超大市值")
    elif float_mv_yi >= 500:
        s += 3.0; reasons.append("大盘市值")
    elif float_mv_yi >= ZHONGJUN_FLOAT_MV_MIN:
        s += 2.0; reasons.append("中大盘市值")
    else:
        return 0.0, "流通市值不足"

    # 成交分
    if amount_yi >= 50:
        s += 4.0; reasons.append("成交超50亿")
    elif amount_yi >= 20:
        s += 3.0; reasons.append("成交超20亿")
    elif amount_yi >= ZHONGJUN_AMOUNT_MIN:
        s += 2.0; reasons.append("成交超10亿")
    else:
        return 0.0, "成交额不足"

    # 机构特征
    if 0 < pct_chg < 9.8 and not is_limit_up:
        s += 1.5; reasons.append("上涨未涨停(从容建仓)")
    if 0 < pct_chg <= 5:
        s += 0.5; reasons.append("温和上涨")
    if turnover_rate and turnover_rate < 8 and amount_yi >= 20:
        s += 1.0; reasons.append("放量但换手温和(机构特征)")
    if pct_chg < -3:
        s -= 2.0; reasons.append("⚠ 放量下跌(承接失败)")

    return round(s, 2), "、".join(reasons)


def find_zhongjun(theme_members: list[dict], limit_codes: set[str],
                  top_n: int = 3) -> list[ZhongJunCandidate]:
    """从题材成分股全集中筛中军。

    参数
    ----
    theme_members : [{ts_code, name, float_mv, amount, pct_chg, turnover_rate}, ...]
    limit_codes   : 当日涨停代码集合（用于标记）
    """
    out: list[ZhongJunCandidate] = []
    for m in theme_members:
        code = str(m.get("ts_code") or "")
        fv = float(m.get("float_mv") or 0) / 1e8
        amt = float(m.get("amount") or 0) / 1e8
        pct = float(m.get("pct_chg") or 0)
        tor = float(m.get("turnover_rate") or 0)
        if fv < ZHONGJUN_FLOAT_MV_MIN or amt < ZHONGJUN_AMOUNT_MIN:
            continue
        sc, why = score_zhongjun(fv, amt, pct, tor, code in limit_codes)
        if sc <= 0:
            continue
        out.append(ZhongJunCandidate(
            ts_code=code, name=str(m.get("name") or ""),
            float_mv_yi=round(fv, 2), amount_yi=round(amt, 2),
            pct_chg=round(pct, 2), turnover_rate=round(tor, 2),
            is_limit_up=code in limit_codes, score=sc, reason=why,
        ))
    out.sort(key=lambda c: -c.score)
    return out[:top_n]


def zhongjun_verdict(cands: list[ZhongJunCandidate]) -> dict[str, Any]:
    """中军整体研判 —— 决定板块"有没有底气"。"""
    if not cands:
        return {"state": "无中军", "desc": "板块内无大市值大成交标的，纯游资炒作，高度和持续性受限",
                "top": None}
    top = cands[0]
    if top.pct_chg > 3:
        state, desc = "中军走强", f"{top.name}({top.float_mv_yi:.0f}亿)涨{top.pct_chg:.2f}%、成交{top.amount_yi:.1f}亿，机构参与确认题材级别"
    elif top.pct_chg > 0:
        state, desc = "中军温和", f"{top.name}小幅上涨{top.pct_chg:.2f}%，承接尚可但主动性不强"
    elif top.pct_chg > -3:
        state, desc = "中军走平", f"{top.name}横盘{top.pct_chg:.2f}%，板块高度受限"
    else:
        state, desc = "中军走弱", f"{top.name}跌{top.pct_chg:.2f}%，板块重心下移，高度受限"
    return {"state": state, "desc": desc, "top": top.to_dict()}
