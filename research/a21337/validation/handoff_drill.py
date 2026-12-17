"""Exercise the release through a complete synthetic day in temporary storage.

Only the original handoff and its 96 local sessions are read. The synthetic
exchange repeats yesterday's quotes. No current-day market request, live
record, message or spreadsheet call is allowed. This is not a performance test.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from config import a21337 as cfg
from online.a21337 import provider as src, archive, service, report, snapshot
from .data import OUT, put

OLD = "20261216"
TEST = "20261217"
AFTER = "20261218"


class Fixture:
    def __init__(self, inputs):
        self.calls = Counter()
        self.previous = inputs.prices[OLD]
        self.limits = inputs.limits

    def __getattr__(self, name):
        def request(*, fields, **kw):
            self.calls[name] += 1
            if name == "anns_d":
                return pd.DataFrame(
                    [["000001.SZ", kw["ann_date"], "演练公告", "080000"]],
                    columns=fields.split(","),
                )
            if name == "share_float":
                return pd.DataFrame(
                    [["600000.SH", OLD, kw["start_date"], 1.0]],
                    columns=fields.split(","),
                )
            assert kw["trade_date"] == TEST
            source = self.previous
            if name == "daily":
                rows = source.loc[source.open.notna()]
            elif name == "stock_st":
                rows = source.loc[source.st]
            elif name == "suspend_d":
                rows = source.loc[source.halted].assign(
                    suspend_timing=None, suspend_type="S"
                )
            elif name == "limit_list_d":
                rows = self.limits
            elif name == "adj_factor":
                rows = source.loc[source.adj_factor.notna()]
            elif name == "stk_limit":
                rows = source.loc[source.up_limit.notna()]
            elif name == "stk_auction":
                rows = source.loc[source.open.notna()].assign(
                    price=source.open, vol=100.0, amount=source.open * 100.0
                )
            else:
                raise AssertionError(name)
            return rows.assign(trade_date=TEST).reset_index()[fields.split(",")]

        return request


def scenario(cache, live):
    original, inputs = snapshot.reopen(src.CACHE, OLD)
    live.mkdir()
    (cache / "quotes").mkdir(parents=True)
    copyfile(src.LIVE / ("plan_" + OLD + ".json"), live / ("plan_" + OLD + ".json"))
    manifest = cache / "snapshot" / OLD / "manifest.json"
    manifest.parent.mkdir(parents=True)
    copyfile(src.CACHE / "snapshot" / OLD / "manifest.json", manifest)
    for d in original["sessions"][-95:]:
        for typ in (".json", ".parquet"):
            copyfile(src.CACHE / "quotes" / (d + typ), cache / "quotes" / (d + typ))
    api = Fixture(inputs)
    cal = dict(
        day=TEST, previous=OLD, next=AFTER, sessions=original["sessions"] + [TEST]
    )
    am = datetime(2026, 12, 17, 9, 0, 1, tzinfo=src.SH)
    pm = am.replace(hour=20)
    sheets = {}

    def dry_tables(record):
        for name, header, row in report.tables(record):
            assert len(header) == len(row)
            assert sheets.setdefault(name, (header, row)) == (header, row)

    def execute(kind, clock, preview=False):
        with (
            patch.object(src, "calendar", return_value=cal),
            patch.object(src, "master", return_value=inputs.master),
        ):
            return service.execute(
                kind,
                TEST,
                now=lambda: clock,
                cache=cache,
                live=live,
                pro=api,
                preview=preview,
                publish=dry_tables,
            )

    preview = execute("morning", am, True)
    assert (
        preview["mode"] == "preview"
        and not archive.address(live, "morning", TEST).exists()
        and not sheets
    )
    first = execute("morning", am)
    assert first["decisions"] == first["exits"] == [] and not any(api.calls.values())
    assert execute("morning", am) == first
    second = execute("plan", pm)
    assert (
        second["morning_sha256"] == first["sha256"]
        and second["auction_source"] == "stk_auction"
    )
    calls = api.calls.copy()
    assert second == execute("plan", pm) and calls == api.calls and len(sheets) == 4
    assert service.replay(TEST, live, cache)["input_sha256"] == second["input_sha256"]
    assert not second["has_buy"] and not second["has_sell"]
    chain = archive.inspect_chain(live)
    assert chain["verified_plans"] == chain["verified_mornings"] == 1
    audit = service.audit(live=live, cache=cache)
    assert (
        audit["replayed"] == 1
        and audit["last_record"] == TEST
        and audit["model_nav"] == 1.0
    )
    changed = cache / "snapshot" / TEST / "groups.json"
    content = changed.read_bytes()
    changed.write_bytes(b'{"unexpected":true}')
    try:
        service.audit(live=live, cache=cache)
    except src.InputError as err:
        assert "同群" in str(err)
    else:
        raise AssertionError("Modified group proof not detected")
    changed.write_bytes(content)
    broken = cache / "snapshot" / TEST / "risk.json"
    broken.write_bytes(b"{}")
    try:
        service.replay(TEST, live, cache)
    except src.InputError as err:
        assert "摘要" in str(err)
    else:
        raise AssertionError("Tampering undetected")
    return dict(
        fixture_only=True,
        profile=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        handoff=cfg.HANDOFF_SHA,
        idempotent=True,
        no_live_writes=True,
        tamper_rejected=True,
        chain=chain,
        audit=audit,
        table_width={name: len(row) for name, (_, row) in sheets.items()},
        calls=dict(calls),
        prior_days=95,
        synthetic_days=1,
    )


def run():
    assert (cfg.PREVIOUS_DAY, cfg.EFFECTIVE) == (OLD, TEST)
    with (
        TemporaryDirectory(prefix="a21337_drill_") as tmp,
        patch.object(
            src, "client", side_effect=AssertionError("external client forbidden")
        ),
        patch.object(
            report,
            "publish",
            side_effect=AssertionError("external publication forbidden"),
        ),
    ):
        proof = scenario(Path(tmp) / "cache", Path(tmp) / "live")
    assert not Path(tmp).exists()
    put(OUT / "handoff_drill.json", proof)
    print(proof, flush=True)


if __name__ == "__main__":
    run()
