"""样本、费率和输出边界。"""

import json
from math import sqrt

from config import roles_online, v7
from config.fees import round_trip_pct
from research.p01.verify_online import END, ROOT, START, THROUGH

OUT = ROOT / "artifacts/p01_business_replacement_20261215"
COST = round(round_trip_pct(1_000_000), 8) / 100
SIDE = sqrt(1 - COST)
TRAIN = "20241231"
SCREEN = "20251231"
SNAPSHOT = "20261215"
MA = ((5, 20, 60), (3, 10, 30), (7, 28, 56))
CROSS = (7, 5, 10)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check():
    for d in (START, END, THROUGH, SNAPSHOT):
        ok, msg = v7.research_allowed(d, "tuning")
        require(ok, msg)
    require(
        roles_online.params_snapshot()["sha256"] == "5fd30d26240fba23", "部署指纹变化"
    )
    require(
        END < roles_online.RISK_EFFECTIVE_DATE and abs(COST - 0.0036908) < 1e-12,
        "费用或时间范围变化",
    )
    OUT.mkdir(exist_ok=True, parents=True)


def save(name, data):
    (OUT / name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
    )


def csv(name, frame):
    frame.to_csv(OUT / name, index=False, encoding="utf-8-sig")
