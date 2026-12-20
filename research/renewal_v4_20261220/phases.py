"""每一阶段只读既有输入和已封存的前序结果。"""

from importlib import import_module

PHASES = (
    "reference",
    "training",
    "duration",
    "broad",
    "components",
    "integrity",
    "combine",
    "ballot",
    "local",
    "upstream",
    "catalog",
    "ablate",
    "performance",
    "eras",
    "execution",
    "pressure",
    "attribution",
    "omission",
    "resample",
    "multiplicity",
    "rolling",
    "quarter",
    "sensitivity",
    "failure",
    "bridge",
    "secondary",
    "supplement",
    "timing",
    "misspair",
    "confirm",
    "incidents",
    "pastpair",
    "whenpair",
    "effects",
    "calendar",
    "probe",
    "budget",
    "independent",
    "breakdown",
    "bounds",
    "repriced",
)


def compute(key, data, env):
    mod = import_module("." + key, __package__)
    if key == "upstream":
        return mod.run(data, env)
    if key in ("eras", "pastpair"):
        from .inputs import prior

        return mod.run(data, prior.rebuild(True)[0])
    if key in (
        "reference",
        "integrity",
        "performance",
        "execution",
        "pressure",
        "failure",
        "secondary",
        "supplement",
        "confirm",
        "incidents",
        "independent",
        "bounds",
        "repriced",
    ):
        return mod.run(data, {k: v for k, v in env.a.raw.items() if v is not None})
    return mod.run(data)
