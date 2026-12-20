"""历史逆风及跨区间复核。早段缺盘中证明，不套用缺资料一律拒绝的分钟压力。"""

from __future__ import annotations

from research.rotation_v4_20261220 import ledger

from . import catalog, inputs, performance
from . import common as c


def run(data, early, extra=None):
    inputs.check()
    out = c.collection()
    variants = catalog.read()
    for name, pack in (("early", early), ("normal", data)):
        raw = c.raw(pack)
        strict = c.none(raw) if name == "early" else c.strict(pack)
        models = {**c.base(pack), **variants} if extra is None else extra(pack)
        if name == "early":
            periods = [("early", 20110101, 20170101)]
        else:
            periods = [
                ("past", 20170101, 20230101),
                ("all", 20170101, None),
                ("old_v4", 20200101, None),
                ("before", inputs.FIRST, inputs.DIRECT),
                ("first25", inputs.FIRST, 20260101),
                ("year25", inputs.DIRECT, 20260101),
                ("year26", 20260101, None),
                ("2023full", 20230101, None),
                ("2024", 20240101, None),
                ("2025", 20250101, None),
            ]
        for label, b, end in periods:
            for source, src in (("old", raw), ("strict", strict)):
                for tag, p in models.items():
                    if tag.startswith("T_") and b < inputs.FIRST:
                        continue
                    stat, y, _, _ = c.simulate(src, tag, p, b, end=end)
                    g = c.derive(y)
                    out["summary"].append(
                        performance.note(stat, g, tag=tag, sample=label, source=source)
                    )
                    out["annual"].extend(
                        ledger.annual(tag, g, sample=label, source=source)
                    )
    return c.join(out)
