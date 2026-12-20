"""入围分批规则的跨期核验，以及确切标记为事后检查的全表压力筛查。"""

import json
import numpy as np
from .config import filehash, HERE, OUT, STARTS, DIRECT, write, CUT, MODES
from .partial import samples, choices, frame, CONDITIONS
from .partial_fit import REFERENCE, rank, assess, STAGES
from .partial_ledger import ledger
from .balance import MAIN
from .evaluate import intervals
from .guarded import History, BASE
from .exposure import stats
from .resilience import scenarios

SEAL = "feb629c802ca94ad61d440cca0a556bcf5159610ba9b9de8100c05c5d4d91f76"


def winners(verify=False):
    path = OUT / "partial_choice.json"
    assert filehash(path) == SEAL
    obj = json.loads(path.read_bytes())
    assert all(filehash(HERE / name) == sha for name, sha in obj["program"].items())
    if verify:
        rules, y, _, good, index = rank()
        assert int(good.sum()) == obj["eligible"] and obj["chosen"] == index
        for name, i in index.items():
            np.testing.assert_array_equal(rules[i], obj["winners"][name])
            np.testing.assert_allclose(y[i], obj["summary"][name], atol=1e-10)
    return {
        **REFERENCE,
        **{
            k: tuple(v)
            for k, v in obj["winners"].items()
            if v[-1] and not k.startswith("overall")
        },
    }


def compare(data, s, rule, mode, minutes):
    proxy = mode in ("repair", "minute")
    proof = mode in ("matched", "miss", "direct", "open") or proxy
    rec = {}
    trades = []
    if not proxy:
        z = frame(data, s, rule, mode)
    if proof:
        g, trades, state = ledger(data, s, rule, mode, minutes)
        if proxy:
            z = g
        else:
            np.testing.assert_allclose(g, z[g.columns], atol=2e-10, rtol=1e-10)
            rec["error"] = np.max(np.abs(g.to_numpy() - z[g.columns].to_numpy()))
        if minutes:
            rec.update(
                minute_dd=state["mark_dd"],
                worst_dd=state["worst_dd"],
                worst_date=state["worst_day"],
            )
    assert z.trim.sum() <= z.early_signal.sum() and z.sold.sum() <= z.bought.sum()
    rec.update(early=int(z.early_signal.sum()), trim=int(z.trim.sum()))
    return z, trades, rec


def review(data, early):
    starts = (20110101,) if early else STARTS[:-1]
    rules = choices()
    o = assess(data, rules, starts)
    ratio = o[..., 0] / o[0, :, :, 0] - 1
    scores = o[..., 4] - o[0, :, :, 4]
    strict = (ratio > 1e-10) & (scores > 1e-10)
    rows = []
    for i, r in enumerate(rules):
        rows.append(
            dict(
                early=early,
                no=i,
                condition=CONDITIONS[r[0]],
                age=r[1],
                branch=r[2],
                weight=r[3],
                tests=strict[i].size,
                up=strict[i].sum(),
                loss=(ratio[i] < -1e-10).sum(),
                minimum=ratio[i].min(),
                low=scores[i].min(),
                mean=scores[i].mean(),
                main=ratio[i, 0 if early else 1, 0],
                last=ratio[i, -1, 0],
            )
        )
    return rows


def run():
    selected = winners(True)
    rows, annual, deals, posthoc, blend = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        policies = scenarios(a)
        data = samples(early)
        starts = (20110101,) if early else STARTS[:-1]
        if not early:
            dev = json.loads((OUT / "partial_choice.json").read_bytes())
            for name, r in dev["winners"].items():
                for j, s in enumerate(STAGES):
                    for i, mode in enumerate(("matched", "open", "miss")):
                        z = frame(data, s, r, mode, CUT)
                        v = stats(z)
                        np.testing.assert_allclose(
                            [v["gain"] + 1, v["dd"], v["n"], v["w"], v["score"]],
                            dev["summary"][name][j][i][:5],
                            atol=2e-10,
                        )
        for s in starts:
            for tag, rule in selected.items():
                for mode in (*MODES[:-1], "repair", "minute"):
                    detail = mode == "matched" and s in (MAIN, DIRECT)
                    z, t, d = compare(data, s, rule, mode, detail)
                    if not rule[3] and mode in MODES:
                        existing = a.frame(s, BASE, mode)
                        cols = list(existing.columns[:15])
                        np.testing.assert_allclose(
                            z[cols], existing[cols], rtol=1e-10, atol=1e-10
                        )
                    rec = dict(start=s, tag=tag, mode=mode)
                    rows.append(dict(**rec, **stats(z), **d))
                    if detail:
                        annual.extend(dict(**rec, **row) for row in intervals(z))
                        deals.extend(dict(**rec, **r) for r in t)
                if tag in (
                    "v4",
                    "stock_part",
                    "peer_all",
                    "peer_part",
                    "market_part",
                    "half_peer",
                ):
                    for sizing in ("active", "balance", "D20", "D20half"):
                        b = policies[sizing][0]
                        combo = (a.x, b.p, data[2], data[3])
                        for mode in ("matched", "miss", "direct"):
                            z = frame(combo, s, rule, mode)
                            blend.append(
                                dict(
                                    start=s,
                                    tag=tag,
                                    allocation=sizing,
                                    mode=mode,
                                    **stats(z),
                                )
                            )
        posthoc += review(data, early)
    v = write("partial", rows)
    write("partial_year", annual)
    write("partial_trades", deals)
    write("partial_blend", blend)
    w = write("partial_post", posthoc)
    print(
        v[(v.start == MAIN) & (v["mode"] == "matched")][
            ["tag", "early", "trim", "w", "n", "gain", "dd", "worst_dd"]
        ]
        .round(4)
        .to_string(index=False)
    )
    print(w.groupby("early")[["tests", "up", "minimum"]].max())


if __name__ == "__main__":
    run()
