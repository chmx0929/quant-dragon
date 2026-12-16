"""反事实风险层。核对现行规则生效前的历史，不改变 96 笔正式验收口径。"""

import argparse
import json
import pickle
from contextlib import contextmanager
from hashlib import sha256
from types import FunctionType
from unittest.mock import patch

import pandas as pd

from online.p01 import roles_risk
from . import audit, champions, design, events, extensions, replay, summarize
from .attribution import CORE
from .settings import OUT, START, END, check, csv, require, save

ROOT = OUT / "risk_view"
SCENARIOS = ("announced", "prior")


def snapshot():
    """截断到回测末日，复制输入给独立函数命名空间。后续线上更新不参与复算。"""
    ROOT.mkdir(exist_ok=True)
    path = ROOT / "events.pkl"
    manifest = ROOT / "source.json"
    if not path.is_file():
        state = roles_risk._read_state()
        require(
            min(state["share_float_as_of"], state["csrc_as_of"]) >= END,
            "风险输入未覆盖",
        )
        unlock = [
            r
            for r in roles_risk._load(roles_risk.SHARE_FLOAT, [])
            if r.get("ann_date", "") <= END
        ]
        news = [r for r in roles_risk._load(roles_risk.CSRC_NEWS, []) if r[0] <= END]
        require(
            unlock
            and news
            and min(r["ann_date"] for r in unlock) < START
            and min(r[0] for r in news) < START,
            "事件不足",
        )
        require(all(a[0] <= b[0] for a, b in zip(news, news[1:])), "公告不按时间排序")
        path.write_bytes(pickle.dumps((unlock, news), protocol=5))
        save(
            "risk_view/source.json",
            dict(
                unlock=len(unlock),
                news=len(news),
                through=END,
                effective=roles_risk.RISK_EFFECTIVE_DATE,
                rule=sha256(roles_risk.flags.__code__.co_code).hexdigest(),
                sha256=sha256(path.read_bytes()).hexdigest(),
            ),
        )
    data = path.read_bytes()
    meta = json.loads(manifest.read_bytes())
    require(
        meta["sha256"] == sha256(data).hexdigest()
        and meta["through"] == END
        and meta["effective"] == roles_risk.RISK_EFFECTIVE_DATE
        and meta["rule"] == sha256(roles_risk.flags.__code__.co_code).hexdigest(),
        "风险快照变化",
    )
    return pickle.loads(data)


def view(unlock, news, active=True):
    context = roles_risk.flags.__globals__.copy()
    context["_load"] = {roles_risk.SHARE_FLOAT: unlock, roles_risk.CSRC_NEWS: news}.get
    context["_read_state"] = lambda: dict(share_float_as_of=END, csrc_as_of=END)
    if active:
        context["RISK_EFFECTIVE_DATE"] = START
    return FunctionType(roles_risk.flags.__code__, context, "historical_flags")


def cuts(a):
    unlock, news = snapshot()
    check_old = view(unlock, news, active=False)
    same = view(unlock, news)
    # 若当日公告在 20:00 后才可取，只准使用更早日期的公告，30 日窗口仍从信号日算起。
    rows = []
    for day, block in a.df.groupby("day", sort=True):
        source = block.code.tolist()
        prior = view(
            [r for r in unlock if r.get("ann_date", "") < day],
            [r for r in news if r[0] < day],
        )
        old = check_old(day, source)
        require(
            old["available"] and not old["active"] and not old["cuts"],
            "生效前有风险拦截",
        )
        for scenario, func in zip(SCENARIOS, (same, prior), strict=True):
            result = func(day, source)
            require(result["available"] and result["active"], "风险层不可用")
            for r in block.itertuples():
                reason = result["cuts"].get(r.code)
                if reason:
                    rows.append(
                        dict(
                            scenario=scenario,
                            rid=r.Index,
                            day=day,
                            code=r.code,
                            reason="、".join(reason),
                        )
                    )
    data = pd.DataFrame(rows, columns=["scenario", "rid", "day", "code", "reason"])
    csv("risk_view/cuts.csv", data)
    return data


@contextmanager
def restricted(ids):
    source = events.universe

    def filtered(a, mode):
        q = source(a, mode)
        return q[~q.index.isin(ids)]

    with patch.object(events, "universe", filtered):
        yield


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task", choices=("fixed", "search", "grid", "cross"))
    opt = ap.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    if opt.task == "fixed":
        risk = cuts(a)
    else:
        snapshot()
        risk = pd.read_csv(ROOT / "cuts.csv")
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    b, s = design.grid("strategy")
    rows = []
    for scenario in SCENARIOS:
        ids = risk.loc[risk.scenario == scenario, "rid"].to_numpy()
        root = ROOT / scenario
        with restricted(ids), patch.object(extensions, "ROOT", root):
            for mode in CORE:
                if opt.task == "search":
                    extensions.compact(a, mode, b, s, baseline)
                    continue
                x = events.tape(a, mode, stock=True)
                if opt.task == "fixed":
                    pairs = [("fixed", design.BUY0, design.SELL0)]
                else:
                    win = champions.read_best(opt.task, mode)
                    pairs = list(
                        zip(win.choice, *summarize.parameters(win, b, s), strict=True)
                    )
                for label, buy, sell in pairs:
                    folder = root / opt.task / mode / label
                    z, h, o, stop = replay.bundle(folder, x, buy, sell)
                    stats = audit.summary(h, o)
                    rows.append(
                        dict(
                            scenario=scenario,
                            mode=mode,
                            choice=label,
                            excluded=len(ids),
                            **stats,
                            **stop,
                            train=z[2],
                            later=z[0] / z[2] - 1,
                            r26=z[0] / z[3] - 1,
                        )
                    )
    if opt.task == "search":
        rows = []
        for scenario in SCENARIOS:
            for mode in CORE:
                q = pd.read_csv(
                    ROOT / scenario / f"strategy_base_{mode}" / "winners.csv"
                )
                rows.extend(q.assign(scenario=scenario).to_dict("records"))
    result = pd.DataFrame(rows)
    csv(f"risk_view/{opt.task}.csv", result)
    print(
        result[["scenario", "mode", "choice", "equity", "dd", "n", "win"]]
        .round(5)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
