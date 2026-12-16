"""将复核前展示的原坐标不加改动地在新分类上复算，定位每一笔变化。"""

import pandas as pd
from . import gross, manual, panel, gross_verify, gross_sweep as gs, metrics
from .common import init, ROOT, table

EXAMPLES = {
    "priority": manual.Rule(33378, 36, 3, 245),
    "backed": manual.Rule(38825, 32, 1, 219),
}


def main():
    init()
    ac = manual.Account(panel.assets())
    data = []
    orders = []
    changes = []
    for mode in ("priority", "backed", "clear", "agree"):
        ac.attach(mode, "all", "lagged", gs.entries(mode, "all", "lagged"))
        for label, rule in EXAMPLES.items():
            h, o = gross.exact(ac, rule)
            key = dict(mode=mode, original=label)
            data.append({**key, **gross_verify.archived(ac, rule), **gross.split(h, o)})
            orders.append(o.assign(**key))
            before = ROOT / "gross/sweeps/all/lagged" / label / "orders.parquet"
            if label == mode and before.exists():
                old = pd.read_parquet(before)
                cols = ["signal", "code", "concept", "entry", "exit", "net"]
                x = old[old.objective.eq("both") & old.net.notna()][cols]
                y = o[o.net.notna()][cols]
                comp = x.merge(y, how="outer", on=cols[:-1], indicator=True)
                changes.append(comp[comp._merge.ne("both")].assign(**key))
    dst = gross.DIR / "changes"
    result = pd.DataFrame(data)
    table(dst / "comparison.csv", result)
    table(dst / "orders.parquet", metrics.joined(orders))
    if changes:
        table(dst / "changes.csv", pd.concat(changes, ignore_index=True))
    print(
        result[
            [
                "mode",
                "original",
                "n",
                "w",
                "win",
                "equity",
                "dd",
                "late_win",
                "late_equity",
                "late_dd",
            ]
        ]
        .round(5)
        .to_string(index=False)
    )
