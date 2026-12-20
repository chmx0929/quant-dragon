"""本研究只读原 v4 历史包及已存的两道首名。研究阶段保留单独的输入和说明摘要。"""

from hashlib import sha256
from pathlib import Path

from research.rotation_v4_20261220 import inputs as prior

ROOT = Path(__file__).resolve().parent
FIRST = prior.FIRST
DIRECT = prior.DIRECT
END = prior.END
OLD = ("v4", "K15W", "KK4", "J", "L35", "L45_U")
PINS = {}

PINS["PLAN.md"] = "95c903822d5c05bc1c8c5a7246047b3492589640a0d7c261ade6d6bf1518da62"


PINS["GRID.md"] = "0d5a945b101087ee0f12d3a52b11287eaf840828acafc8d10c66cc1ae54327e2"


PINS["COMBINE.md"] = "5b0c81085bb2f6f0bbf6ad4085da3405587008ea78818f216914c734cb619588"


PINS["LOCAL.md"] = "a2d78e4c813ecf5867ddec62654068e8857df910fae84e7cb1389a715c4a12cf"


PINS["FREEZE.md"] = "d1d32013e801c02b2e16cca373415e52e28ec831a07913dca0569f8cb68a729c"


PINS["INFERENCE.md"] = (
    "2919413c3248c81edfa0c2c472042b18b747b4cb92d0d55af56c0831539e396c"
)


PINS["SECONDARY.md"] = (
    "5e0591538dc617603fa7f0bfef0a122c0ca8355b0a3ed6bdbc1624ae25d5c69c"
)


PINS["TIMING.md"] = "1f5e6cf101be32ec5d2f5383f41cda0cf4b802c720b28ce894d87eb8a1abd901"


PINS["PAIR.md"] = "de483c19a82e43e544ce02fdc2216e8c25526a96efaa6866de28baed72bb7015"


def check():
    if not __debug__:
        raise RuntimeError("请启用断言")
    prior.check()
    for k, h in PINS.items():
        assert (
            sha256((ROOT / k).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == h
        ), k
