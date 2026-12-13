"""从单股原价与因子逐日重算退出证据，导出可查询的同行明细和两端成交价。"""

from __future__ import annotations

import pandas as pd
import numpy as np

from research.concept_roles.rotation.common import END, COST, panel, POOLS
from research.concept_roles.rotation.stats import Result
from research.theme_intraday.role_rules import names
from . import frontier, allocation, group, portfolio, reconstruct, substitution, study
from .capture import DEST

FOLDER = DEST / "evidence"
CAUSES = {2: "最高收盘回撤5%", 3: "第4日及以后到期", 4: "同伴走弱"}


def members(p, r, own, wave, day):
    """按当日可观察数据独立枚举。角色可重叠，交易股必须从所有计数中移除。"""
    if wave < 0:
        return []
    start = r.times[wave]
    if start > day:
        raise ValueError("使用了未来确认的同行")
    obs = []
    for c, role in zip(r.cols[wave], r.mask[wave], strict=True):
        if c < 0 or c == own or not p.available[day, c] or not p.bounded[day, c]:
            continue
        if not p.suitable[start : day + 1, c].all():
            continue
        price = p.close[day, c] * p.factor[day, c]
        prev = p.mark[day - 1, c]
        if not np.isfinite(prev) or prev <= 0:
            continue
        rate = price / prev - 1
        obs.append(
            (
                str(p.codes[c]),
                int(role),
                rate,
                p.close[day, c] >= p.ceiling[day, c] - 1e-8,
            )
        )
    return obs


def segment(obs, mask):
    choices = [(c, r, v, u) for c, r, v, u in obs if r & mask]
    n = len(choices)
    count = sum(int(v < -1e-10) for _, _, v, _ in choices)
    mean = sum(v for _, _, v, _ in choices) / n if n else float("nan")
    return dict(
        n=n,
        down=count,
        decline=100 * count / n if n else np.nan,
        average=100 * mean,
        weak=bool(n >= 2 and 5 * count >= 3 * n and mean <= -0.01 + 1e-10),
        sealed=sum(u for _, _, _, u in choices),
        members=" ".join(f"{c}({100 * v:+.3f}%)" for c, _, v, _ in choices),
    )


def events(p, r, day, j, wave):
    obs = members(p, r, j, wave, day)
    lead = segment(obs, 1)
    flex = segment(obs, 4)
    followers = segment(obs, 8)
    if len({v[0] for v in obs}) != len(obs):
        raise ValueError("同轮同行重复")
    return {
        "leader_n": lead["n"],
        "sealed": lead["sealed"],
        "leader": lead["members"],
        "group_n": len(obs),
        "group_avg": np.mean([v[2] for v in obs]) * 100 if obs else None,
        "group_names": " ".join(v[0] for v in obs),
        **{
            tag + "_" + k: v
            for tag, part in [("flex", flex), ("followers", followers)]
            for k, v in part.items()
            if k != "sealed"
        },
    }


def examine(p, x, a, q, label, *, bounds=(5.5, 9.5, 3.0)):
    low, upper, gap = bounds
    reg = x.reg
    details = []
    audit = []
    filled = q.orders[q.orders.entry != ""]
    for trade in filled.itertuples():
        i = int(trade.candidate)
        t, j = x.ids[i]
        code = str(p.codes[j])
        if (
            code != trade.code
            or p.days[t] != trade.signal
            or p.pos[trade.entry] != t + 1
        ):
            raise ValueError("候选和委托错位")
        wave, mask, age = x.obs.rel[i]
        date = str(p.days[reg.times[wave]]) if wave >= 0 else ""
        if wave >= 0 and not 1 <= age <= 120:
            raise ValueError("引用窗口外事件")
        start = t + 1
        if (
            not p.buy[start, j]
            or not (low < x.pct[i] <= upper)
            or p.open[start, j] >= (1 + gap / 100) * p.pre_close[start, j] - 1e-9
        ):
            raise ValueError("不符合实验买点")
        tag = dict(
            case=label,
            signal=str(p.days[t]),
            code=code,
            entry=trade.entry,
            sector=x.rows[i]["sector"],
            pct=x.pct[i],
            wave=wave,
            confirm=date,
            group=reg.w.iloc[wave]["group"] if wave >= 0 else "",
            age=age,
            roles="、".join(names(mask))
            if mask > 0
            else "普通成员"
            if wave >= 0
            else "无关联",
            gap=100 * (p.open[start, j] / p.pre_close[start, j] - 1),
        )
        initial = events(p, reg, t, j, wave)
        if label.startswith("strong") and (
            initial["group_n"] < 4 or initial["group_avg"] < 1 - 1e-8
        ):
            raise ValueError("同群买点被绕过")
        peak = 0.0
        reason = 0
        for d in range(start, len(p.days)):
            close = p.close[d, j] * p.factor[d, j]
            if np.isfinite(close):
                peak = max(peak, close)
            desc = events(p, reg, d, j, wave)
            draw = 100 * (1 - close / peak) if peak > 0 else np.nan
            hold = bool(a.suppress[d, j])
            if not hold and peak > 0 and close <= 0.95 * peak + 1e-10:
                reason = 2
            elif not hold and d - start >= 3:
                reason = 3
            elif desc["flex_weak"] or desc["followers_weak"]:
                reason = 4
            desc.update(
                day=str(p.days[d]),
                day_order=d - start + 1,
                raw=p.close[d, j],
                factor=p.factor[d, j],
                peak=peak,
                draw=draw,
                protect=hold,
                reason=CAUSES.get(reason, "持有"),
            )
            audit.append({**tag, **desc})
            if reason:
                break
        if reason:
            if not trade.exit_signal or trade.exit_signal != p.days[d]:
                raise ValueError("独立卖出信号不同")
            recorded = trade.action if hasattr(trade, "action") else trade.reason
            if int(recorded) != reason:
                raise ValueError("独立卖点原因与账户不同")
            stop = next((u for u in range(d + 1, len(p.days)) if p.sell[u, j]), None)
            if (str(p.days[stop]) if stop is not None else "") != trade.exit:
                raise ValueError("跳过了首个可卖开盘")
        elif trade.exit_signal or trade.exit:
            raise ValueError("无卖点却卖出")
        if trade.exit:
            net = (
                p.open[stop, j]
                * p.factor[stop, j]
                / (p.open[start, j] * p.factor[start, j])
            ) * (1 - COST) - 1
            if abs(net - trade.net) > 1e-9:
                raise ValueError("两端复算净收益不符")
        details.append(
            {
                **tag,
                **desc,
                "signal_group_n": initial["group_n"],
                "signal_group_avg": initial["group_avg"],
                "buy_raw": trade.entry_raw,
                "buy_factor": trade.entry_factor,
                "exit_signal": trade.exit_signal,
                "exit": trade.exit,
                "sell_raw": trade.exit_raw,
                "sell_factor": trade.exit_factor,
                "net_pct": 100 * trade.net,
            }
        )
    return details, audit


TITLES = {
    "case": "账户",
    "signal": "买入信号日",
    "code": "证券",
    "entry": "入场日",
    "sector": "行业",
    "pct": "信号涨幅%",
    "wave": "关联编号",
    "confirm": "行情确认日",
    "group": "群组锚点或主题",
    "age": "信号时距确认交易日",
    "roles": "该轮身份",
    "gap": "开盘涨幅%",
    "leader_n": "可见龙头数",
    "sealed": "收盘封板龙头数",
    "leader": "龙头及当日涨幅",
    "group_n": "观察同群数",
    "group_avg": "同群平均涨幅%",
    "group_names": "同行代码",
    "day": "收盘观察日",
    "day_order": "持仓第几日",
    "raw": "原始收盘价",
    "factor": "当日因子",
    "peak": "最高可比收盘",
    "draw": "自峰回撤%",
    "protect": "情绪保护",
    "reason": "首个原因",
    "signal_group_n": "信号日观察同群数",
    "signal_group_avg": "信号日同群均涨%",
    "buy_raw": "买入原价",
    "buy_factor": "买日因子",
    "exit_signal": "卖出信号日",
    "exit": "平仓日",
    "sell_raw": "卖出原价",
    "sell_factor": "卖日因子",
    "net_pct": "净收益%",
    **{
        tag + "_" + k: prefix + v
        for tag, prefix in (("flex", "弹性"), ("followers", "小弟"))
        for k, v in dict(
            n="数量",
            down="下跌数",
            decline="下跌占比%",
            average="均涨幅%",
            weak="走弱",
            members="代码及当日涨幅",
        ).items()
    },
}


def main():
    study.check_lock()
    FOLDER.mkdir(parents=True, exist_ok=True)
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    trades = []
    logs = []
    for src in POOLS:
        r = group.registry(p, src)
        standard = portfolio.setup(p, a, r, "standard")
        other, _ = reconstruct.inputs(p, a, r, False)
        for slots in (1, 3):
            for tag, holder, assets, root in (
                (
                    "linked",
                    standard,
                    a,
                    frontier.FOLDER / frontier.tag(src, 5.5)
                    if slots == 1
                    else allocation.FOLDER / f"linked-{src}-3-100-flat-0-0",
                ),
                (
                    "strong",
                    other,
                    other.asset,
                    substitution.FOLDER / f"linked-{src}-{slots}-100-open",
                ),
            ):
                q = Result.load(root)
                key = f"{tag}-{src}-{slots}"
                tx, days = examine(p, holder, assets, q, key)
                trades.extend(tx)
                logs.extend(days)
                print(key, len(tx), len(days), flush=True)
    for title, records in [("逐笔依据", trades), ("每日卖点", logs)]:
        d = pd.DataFrame(records)
        if set(d) - TITLES.keys():
            raise ValueError("缺少中文标题")
        d.to_parquet(
            FOLDER / ("trades.parquet" if title == "逐笔依据" else "days.parquet"),
            index=False,
        )
        d.rename(columns=TITLES).to_csv(
            FOLDER / f"{title}.csv", index=False, encoding="utf-8-sig"
        )


if __name__ == "__main__":
    main()
