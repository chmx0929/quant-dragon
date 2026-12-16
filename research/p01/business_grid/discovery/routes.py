"""同一规则的事后、年末锁定、逐年更新和前置指定四种用法。"""

from types import SimpleNamespace
import json
import numpy as np
import pandas as pd

from . import bank, gate_pairs as gp, utility, gross
from .common import table, dump, digest
from ..settings import require


def summary(b, routes, batch=256):
    years, cuts = gp.periods(b)
    values = []
    for h in range(0, len(routes), batch):
        bundle = bank.evaluate(b, routes[h : h + batch])
        part = []
        for i, cut in enumerate(cuts):
            x = bank.summarize(bundle, 0, cut)
            part.append(x.add_prefix(str(years[i]) + "_"))
        part.append(bank.summarize(bundle))
        values.append(pd.concat(part, axis=1))
    return pd.concat(values, ignore_index=True)


def ranked(b, routes, configs, root, declared=None, show=False):
    require(
        len(configs) == len(routes) and routes.shape[1] == b.size[1], "路由长度有误"
    )
    years, cuts = gp.periods(b)
    scores = summary(b, routes)
    output = pd.concat([configs.reset_index(drop=True), scores], axis=1)
    table(root / "rankings.parquet", output)
    table(root / "options.csv", configs)
    np.save(root / "choices.npy", routes.astype(np.int16))
    rows = []
    daily = []
    orders = []
    details = []
    assignments = []

    def record(label, metric, trained, route, begin, stop, style, model_id):
        h, o = b.recheck(route, begin, stop, miss=True)
        s = gross.measure(h, o)
        meta = dict(
            id=len(rows),
            key=label,
            objective=metric,
            through=trained,
            method=style,
            config=int(model_id),
            start=h.day.iat[0],
            end=h.day.iat[-1],
        )
        if style in ("fitted", "training"):
            ref = scores.iloc[model_id]
            for k in bank.DAILY:
                require(
                    np.isclose(
                        ref[str(trained) + "_" + k], s[k], atol=1e-9, rtol=1e-11
                    ),
                    "路径绩效不一致",
                )
        cuts_local = {}
        for year in years:
            lo = str(year) + "0101"
            hi = str(year) + "1231"
            if lo <= meta["end"] and hi >= meta["start"]:
                part = gross.measure(h, o, lo, hi)
                cuts_local.update({str(year) + "_" + k: v for k, v in part.items()})
        rows.append({**meta, **s, **cuts_local})
        daily.append(h.assign(id=meta["id"]))
        if len(o):
            orders.append(o.assign(id=meta["id"]))
        assignments.append(route.copy())

    for tag, k in (declared or {}).items():
        for split in (0, 2):
            begin = 0 if split == 0 else cuts[split] - 1
            record(tag, "combined", 0, routes[k], begin, cuts[-1], "preset", k)
    for objective in utility.CHOICES:
        live = np.full(b.size[1], -1, np.int16)
        for index, (year, c) in enumerate(zip(years, cuts, strict=True)):
            col = str(year) + "_" + objective
            leader = int(scores[col].idxmax())
            score = scores.at[leader, col]
            if score <= -1.0e7:
                continue
            details.append(
                dict(
                    year=year,
                    objective=objective,
                    config=leader,
                    value=score,
                    **configs.iloc[leader].to_dict(),
                )
            )
            full = index == len(years) - 1
            record(
                objective,
                objective,
                year,
                routes[leader],
                0,
                c,
                "fitted" if full else "training",
                leader,
            )
            if not full:
                record(
                    objective,
                    objective,
                    year,
                    routes[leader],
                    c - 1,
                    cuts[-1],
                    "forward",
                    leader,
                )
                live[c - 1 :] = routes[leader, c - 1 :]
        for i in (0, 1, 2):
            record(
                "annual_" + objective,
                objective,
                years[i],
                live,
                cuts[i] - 1,
                cuts[-1],
                "rolling",
                -1,
            )
    results = utility.annotate(pd.DataFrame(rows))
    table(root / "reports.csv", results)
    table(root / "decisions.csv", pd.DataFrame(details))
    table(root / "daily.parquet", pd.concat(daily, ignore_index=True))
    table(root / "orders.parquet", pd.concat(orders, ignore_index=True))
    np.save(root / "routes.npy", np.stack(assignments).astype(np.int16))
    status = dict(
        choices=len(configs),
        verified=len(rows),
        first=str(b.dates[0]),
        stop=str(b.dates[-1]),
        ranks=digest(root / "rankings.parquet"),
        routes=digest(root / "routes.npy"),
        all_routes=digest(root / "choices.npy"),
        options=digest(root / "options.csv"),
        reports=digest(root / "reports.csv"),
    )
    dump(root / "validated.json", status)
    print(status, flush=True)
    brief = results[(results.objective == "combined") & results.method.ne("training")]
    cols = ["key", "through", "method", "config", "n", "win", "equity", "dd"]
    print(brief[cols].round(4).to_string(index=False), flush=True)
    return results


def read(folder):
    info = json.loads((folder / "validated.json").read_bytes())
    require(
        digest(folder / "rankings.parquet") == info["ranks"]
        and digest(folder / "routes.npy") == info["routes"]
        and digest(folder / "choices.npy") == info["all_routes"]
        and digest(folder / "options.csv") == info["options"]
        and digest(folder / "reports.csv") == info["reports"],
        "脚本选择发生变化",
    )
    return SimpleNamespace(
        info=info,
        config=pd.read_csv(folder / "options.csv"),
        result=pd.read_csv(folder / "reports.csv", float_precision="round_trip"),
        assignments=np.load(folder / "choices.npy"),
        trials=pd.read_parquet(folder / "rankings.parquet"),
    )
