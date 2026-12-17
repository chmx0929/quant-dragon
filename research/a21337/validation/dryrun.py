"""Exercise the full reporting pipeline only on the formation years."""

import argparse
import pandas as pd

from . import controls, lock, evidence as ev, offers, reconcile, shortlist
from .data import tape, read, OUT, put


def verify(count):
    a = offers.proxy(tape())
    u = pd.read_csv(shortlist.ROOT / "shortlist.csv")
    rec = read(shortlist.ROOT / "policies.json")
    picks = u.drop_duplicates(["family", "mask", "signal"]).head(count)
    p, g, c, s = shortlist.assemble(a, [rec[i] for i in picks.id])
    for idx, row in enumerate(picks.itertuples()):
        policy = rec[row.id]
        dest = OUT / "development" / str(row.id)
        dest.mkdir(parents=True, exist_ok=True)
        v = p[c[idx, 0] : c[idx, 0] + 1]
        gate = g[c[idx, 1]]
        df, orders = ev.simulate(a, v, gate, policy, ev.FIRST, ev.ex.DAY)
        assert abs(df.nav.iloc[-1] ** 0.25 - __import__("math").exp(row.ann)) < 1.0e-5
        q = ev.ledger(a, orders, policy, ev.ex.DAY)
        m = ev.trading(q, df)
        assert int(row.n) == m["closed"] and int(row.w) == m["win_case"]
        check = reconcile.replay(
            a, v, gate[None], ev.route(policy), offer=policy["ask"]
        )
        conservative, rest = ev.simulate(a, v, gate, policy, ev.FIRST)
        real = ev.trading(ev.ledger(a, rest, policy), conservative)
        parity = reconcile.replay(
            a, v, gate[None], ev.route(policy), offer=policy["ask"], mode=ev.MODE
        )
        output = dict(
            ledger=m,
            conservative=real,
            checked=parity,
            path=ev.summarize_path(df),
            replay=check,
            recipe=policy,
        )
        if idx == 0:
            _, _, gn, gg = lock.generate(a, policy)
            output["variations"] = controls.variations(
                a, policy, v, gate, ev.FIRST, dest
            )
            output["null"] = controls.null_rankers(
                a, policy, v, gate, gn, gg, ev.FIRST, 50
            )
            print("sources", len(lock.sources()), lock.models(policy), flush=True)
        put(dest / "report.json", output)
        print(row.id, row.family, row.signal, row.ask, check, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=5)
    verify(parser.parse_args().count)
