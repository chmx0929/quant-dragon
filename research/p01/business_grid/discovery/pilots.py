"""把已确定的规则、按日选择、成交与风险证据放在同一份逐日对照中。"""

from hashlib import sha256
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from ..settings import require
from . import (
    bank,
    blend_grid as bg,
    gate_pairs as gp,
    gross,
    manual,
    link_check,
    utility,
    routes,
    reference,
)
from .common import init, table, digest, dump


def configurations(b):
    root = gross.DIR / "switch/menu"
    designs = {}

    def add(key, title, form, first, decision, route):
        require(
            len(route) == b.size[1] and key not in designs, "候选配置重复或长度错位"
        )
        designs[key] = (title, form, first, decision, route)

    for i, label in [
        (14, "均线收复"),
        (30, "下影承接"),
        (259, "超跌修复"),
        (567, "主营动量"),
    ]:
        add(
            f"rule{i}",
            label,
            "静态复核",
            2022,
            "固定使用模板" + str(i),
            np.full(b.size[1], i, np.int16),
        )
    for name in ["all", "tech", "proof"]:
        p = pd.read_csv(root / ("pairs_" + name) / "top.csv")
        choices = [(2026, "combined"), (2024, "combined")]
        if name == "all":
            choices.append((2026, "safer"))
        for year, obj in choices:
            y = p[(p.through == year) & (p.objective == obj)].iloc[0]
            label = "事后组合" if year == 2026 else "2024年锁定"
            title = (
                {"all": "全模板", "tech": "技术模板", "proof": "财报模板"}[name]
                + ("低回撤" if obj == "safer" else "")
                + "双策略"
            )
            add(
                f"pair_{name}_{year}_{obj}",
                title,
                label,
                2022 if year == 2026 else 2025,
                f"{y.state}成立时使用 {int(y.on)}，其余使用 {int(y.off)}",
                gp.routing(b, y),
            )
    for name, subset in [
        (
            "calendar",
            [
                (0, "技术榜首"),
                (1, "技术前二"),
                (1908, "财报榜首"),
                (641, "全模板前三"),
                (3035, "冻结模型与技术选五"),
            ],
        ),
        ("dynamic", [(6156, "下行风险动态"), (920, "两年胜率优先")]),
    ]:
        obj = routes.read(root / name)
        for cfg, title in subset:
            info = obj.config.iloc[cfg]
            desc = "，".join(map(str, info.values))
            if name == "calendar":
                desc = desc.replace("combined", "综合")
            label = "逐年更新" if name == "calendar" and cfg != 3035 else "事后组合"
            add(
                name + "_" + str(cfg),
                title,
                label,
                2023 if name == "calendar" else 2022,
                desc,
                obj.assignments[cfg],
            )
        subset = obj.result[
            obj.result.objective.eq("combined") & obj.result.method.eq("rolling")
        ]
        for row in subset.itertuples():
            title = "重排组合" if name == "calendar" else "动态选择"
            start = int(row.through) + 1
            if name == "calendar" and start < 2024:
                continue
            add(
                f"{name}_walk_{row.through}",
                title + str(start),
                "逐年更新",
                start,
                "每年年末以累计至当时的三项综合值重选，沿用原仓卖点",
                np.load(root / name / "routes.npy")[row.id],
            )
    return designs


def attributes(b):
    q = b.book.copy()
    refs = {}
    for kind in q.kind.unique():
        refs[kind] = pd.read_csv(bg.entries("priority", "all", kind) / "rules.csv")
    rows = []
    for i, v in enumerate(q.itertuples()):
        recipe = refs[v.kind].iloc[int(v.entry)].to_dict()
        s = b.tags.sells[int(v.sell)]._asdict()
        rows.append(
            dict(
                expert=i,
                source=v.kind,
                mode=v.mode,
                entry_id=int(v.entry),
                market_id=int(v.market),
                condition=b.tags.labels[int(v.market)],
                chase=bank.recipes.GAPS[int(v.cap)] / 100,
                sale_id=int(v.sell),
                **recipe,
                **s,
            )
        )
    return pd.DataFrame(rows)


def check_proofs(a, trades, folder):
    q = trades[(trades.algo != "online") & trades.entry.ne("")].copy()
    indices = q[link_check.KEY].drop_duplicates()
    frame = link_check.collect(indices)
    require(len(indices) == len(frame), "归属凭证不全")
    with threadpool_limits(1):
        ledger = link_check.records(a, frame)
    proof = q.merge(
        ledger,
        on=[*link_check.KEY, "signal", "code", "verified", "clear"],
        validate="many_to_one",
    )
    require(
        len(q) == len(proof) and proof.last_input.lt(proof.signal).all(),
        "买单或归属证据不一致",
    )
    require(
        proof.loc[proof.policy_mode.eq("agree"), "linked_firms"].gt(0).all()
        and proof.loc[proof.policy_mode.eq("clear"), "clear"].all()
        and proof.loc[proof.policy_mode.eq("backed"), "verified"].all(),
        "分类条件失效",
    )
    table(folder / "proof.parquet", proof)
    table(folder / "ledger.csv", ledger)
    return ledger


def run(b, plans, out, metadata=None, control=None):
    a = b.a
    if control is None:
        online = manual.Account(a)
        default = reference.set_control(online, "all")
        caps = bank.recipes.GAPS
    else:
        online, default, caps = control
    data = []
    hist = []
    log = []
    summary = []
    decisions = []
    menu = pd.DataFrame(
        [
            dict(algo=k, name=v[0], type=v[1], first=v[2], decision=v[3])
            for k, v in plans.items()
        ]
    )
    table(out / "plans.csv", menu)
    table(out / "templates.csv", attributes(b) if metadata is None else metadata)
    np.save(
        out / "assignments.npy",
        np.stack([x[4] for x in plans.values()]).astype(np.int16),
    )
    years, cuts = gp.periods(b)
    for name in ["online", *plans]:
        year = 2022 if name == "online" else plans[name][2]
        for begin in range(year, 2027):
            start = 0 if begin == 2022 else b.stamp(f"{begin}0101") - 1
            stop = b.size[1]
            if name == "online":
                with patch.object(bank.recipes, "GAPS", caps):
                    h, o = gross.exact(
                        online, default, keep_misses=True, begin=a.begin + start
                    )
                o["expert"] = -1
                o["policy_kind"] = "online"
                o["policy_mode"] = "online"
            else:
                route = plans[name][4]
                h, o = b.recheck(route, start, stop, miss=True)
                if begin == year:
                    valid = route >= 0
                    seq = np.arange(b.size[1])
                    choice = np.where(valid, b.picks[route, seq], -1)
                    decisions.append(
                        pd.DataFrame(
                            dict(
                                algo=name,
                                day=b.dates[start:],
                                active=route[start:],
                                proposal=choice[start:],
                                ordered=h.bids.to_numpy(),
                                held=h.positions.to_numpy(),
                            )
                        )
                    )
            q = o[o.entry.ne("")].copy()
            require(
                not a.risk.all[q.t, q.j].any() and a.p.available[q.t, q.j].all(),
                "风险条件未执行",
            )
            require(
                (q.entry > q.signal).all()
                and not (h.sells.astype(bool) & h.buys.astype(bool)).any(),
                "同日买卖",
            )
            require(
                np.array_equal(np.array(a.p.days)[q.t + 1], q.entry), "非次交易日开仓"
            )
            require((q.exit.eq("") | q.exit.gt(q.entry)).all(), "T+1 违例")
            require(
                (q.exit_signal.eq("") | q.exit_signal.ge(q.entry)).all(),
                "入场前发出卖出决定",
            )
            require(
                (q.exit.eq("") | q.exit.gt(q.exit_signal)).all(), "卖出未在信号后执行"
            )
            q["stricter"] = a.risk.conservative[q.t, q.j]
            q["alternative"] = a.risk.repaired[q.t, q.j]
            q["overnight"] = a.risk.conservative[q.t + 1, q.j]
            if hasattr(a.risk, "morning"):
                require(not a.risk.morning[q.t + 1, q.j].any(), "次晨新增风险股成交")
            require(
                (q.net.isna().sum() <= 1) and np.all(h.positions <= 1), "存在重叠持仓"
            )
            key = dict(algo=name, begin=begin)
            data.append(
                dict(
                    **key,
                    **gross.measure(h, o),
                    orders=len(o),
                    unfilled=int(o.entry.eq("").sum()),
                    pending=int(q.net.isna().sum()),
                    verified=int(q.verified.sum()),
                    earlier=int(q.stricter.sum()),
                    alternate=int(q.alternative.sum()),
                    next_day=int(q.overnight.sum()),
                )
            )
            hist.append(h.assign(**key))
            log.append(o.assign(**key))
            for y in range(begin, 2027):
                summary.append(
                    dict(
                        **key,
                        year=y,
                        **gross.measure(h, o, str(y) + "0101", str(y) + "1231"),
                    )
                )
    report = utility.annotate(pd.DataFrame(data))
    frame = pd.concat(log, ignore_index=True)
    series = pd.concat(hist, ignore_index=True)
    table(out / "comparison.csv", report)
    table(out / "years.csv", pd.DataFrame(summary))
    table(out / "orders.parquet", frame)
    table(out / "daily.parquet", series)
    table(out / "signals.parquet", pd.concat(decisions, ignore_index=True))
    ledger = check_proofs(a, frame, out)
    audit = dict(
        models=len(plans) + 1,
        checks=len(data),
        orders=len(frame),
        days=len(series),
        proofs=len(ledger),
        source=digest(out / "orders.parquet"),
        fingerprint=digest(out / "assignments.npy"),
        files={f.name: sha256(f.read_bytes()).hexdigest() for f in out.glob("*.csv")},
    )
    dump(out / "audit.json", audit)
    print(audit, flush=True)
    print(
        report[report.begin == 2025][
            ["algo", "n", "win", "equity", "dd", "combined", "earlier", "next_day"]
        ]
        .round(4)
        .to_string(index=False)
    )


def main():
    init()
    with bg.active("lagged"):
        b = bank.restore("menu")
        run(b, configurations(b), gross.DIR / "pilots")
