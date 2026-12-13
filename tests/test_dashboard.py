"""使用小型合成数据验证离线看板。浏览器与本机大数据回归见 research.dashboard.check_ui。"""

import base64
import gzip
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from research.dashboard import hmq, model, packs
from research.dashboard.__main__ import embedded, payload, render
from research.dashboard.catalog import measures
from research.dashboard.events import theme_trade
from research.dashboard.history import gross_events
from research.dashboard.model import Book, day, drawdown, stats, trade
from research.dashboard.p01 import ledger

DAYS = ["20260105", "20260106", "20260107", "20260108"]
A, B, C, D = DAYS
STOCK = "000001.SZ"
ARGS = dict(cost="零费用", files=[], rules={}, note="")


@pytest.mark.parametrize("bad", ["20260230", "2026011", "20270101", "20261232"])
def test_reject_invalid_or_sealed_dates(bad):
    with pytest.raises(ValueError):
        day(bad)


@pytest.mark.parametrize(
    "args", [(B, A, -1), (A, A, 0), (A, B, None), (A, None, 3), (A, B, float("inf"))]
)
def test_no_same_day_exit_or_missing_return(args):
    with pytest.raises(ValueError):
        trade(STOCK, *args)


def test_trade_denominator_and_initial_peak():
    rows = [
        trade(STOCK, A, B, 2),
        trade("2", A, C, 0),
        trade("3", A, D, -5),
        trade("4", B, "", None, mark=75),
    ]
    m = stats(rows, [0.92, 1.1, 0.88, 1.2])
    assert m["mean"] == -1 and m["median"] == 0 and m["open"] == 1 and m["n"] == 3
    assert m["win"] == pytest.approx(100 / 3)
    assert m["total"] == pytest.approx(20) and m["dd"] == pytest.approx(20)
    assert drawdown([0.8, 0.9]) == pytest.approx(20)
    assert stats(rows, [])["dd"] is None
    with pytest.raises(ValueError, match="时序"):
        trade(STOCK, A, C, 1, signal=B)


def test_calendar_alignment_and_duplicate_ids():
    b = Book(days=DAYS)
    with pytest.raises(ValueError, match="缺交易日"):
        b.profile("p", "p01", "a", dates=[A, C], nav=[1, 1], rows=[], **ARGS)
    with pytest.raises(ValueError, match="不在交易日历"):
        b.profile(
            "p",
            "p01",
            "a",
            mode="event",
            sample=(A, "20260112"),
            rows=[trade(STOCK, "20260110", None, None)],
            **ARGS,
        )
    with pytest.raises(ValueError, match="平仓点"):
        b.profile(
            "p", "p01", "a", dates=DAYS, nav=[1] * 4, realized=[1], rows=[], **ARGS
        )
    b.profile("p", "p01", "a", dates=DAYS, nav=[1] * 4, rows=[], **ARGS)
    with pytest.raises(ValueError, match="注册冲突"):
        b.profile("p", "p01", "a", dates=DAYS, nav=[1] * 4, rows=[], **ARGS)
    with pytest.raises(ValueError, match="原报告"):
        b.profile(
            "q",
            "p01",
            "a",
            dates=DAYS,
            nav=[1] * 4,
            rows=[],
            expected={"total": 2},
            **ARGS,
        )


def test_no_fake_nav_for_events_or_same_minute_fill():
    with pytest.raises(ValueError, match="事件不能"):
        Book().profile(
            "e", "theme", "a", mode="event", nav=[1], rows=[], sample=(A, B), **ARGS
        )
    with pytest.raises(ValueError, match="成交早于"):
        theme_trade({"entry_time": "10:01", "signal_time": "10:01"})


def test_p01_ledgers_compute_from_prices():
    row = {
        "entry_px": 18.17,
        "exit_px": 18.91,
        "c": STOCK,
        "d": B,
        "x": C,
        "exit_rules": ["trail_give"],
        "ret": 4.07,
    }
    pending = {"entry_px": 10, "mark_px": 11, "c": "2", "d": C}
    a, b = ledger({"trades": [row], "open_positions": [pending]}, DAYS, 0.4)
    assert a[4] == pytest.approx(100 * (18.91 / 18.17 * 0.996 - 1))
    assert a[6] == A and a[7] == "高点回撤"
    assert b[4] is None and b[11] == pytest.approx(100 * (1.1 * 0.996**0.5 - 1))


def test_h01_no_interpolation_suspension_and_ex_right():
    raw = {
        A: {STOCK: {"close": 10, "pre_close": 9}},
        B: {},
        C: {STOCK: {"close": 6, "pre_close": 5}},
        D: {STOCK: {"close": 8, "pre_close": 6}},
    }
    fee = hmq.fee_fraction(STOCK, "full")
    t = {
        "entry_date": A,
        "entry": 10,
        "code": STOCK,
        "basis": 5,
        "exit_date": D,
        "exit_px": 5.5,
        "ret": 100 * (1.1 * (1 - fee) - 1),
    }
    daily, settled = hmq.mark([t], DAYS, raw)
    assert daily == pytest.approx([1, 1, 1.2, 1.1 * (1 - fee)])
    assert settled == pytest.approx([1, 1, 1, 1.1 * (1 - fee)])
    # 改动未来卖出价格不影响前面任何一天的估值。
    t2 = dict(t, exit_px=8, ret=100 * (1.6 * (1 - fee) - 1))
    assert hmq.mark([t2], DAYS, raw)[0][:3] == daily[:3]
    gross = hmq.stress_trades([t], "gross")
    assert hmq.mark(gross, DAYS, raw, "gross")[0][-1] == pytest.approx(1.1)
    doubled = hmq.stress_trades([t], "double_slippage")
    assert hmq.mark(doubled, DAYS, raw, "double_slippage")[0][-1] < daily[-1]
    with pytest.raises(ValueError, match="除权成本"):
        hmq.mark([dict(t, basis=10)], DAYS, raw)
    with pytest.raises(ValueError, match="未释放仓位"):
        hmq.mark([t, dict(t, entry_date=B)], DAYS, raw)
    with pytest.raises(ValueError, match="未覆盖"):
        hmq.mark([t], DAYS[:-1], raw)


def test_legacy_end_marks_are_never_fills(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "ROOT", tmp_path)
    path = tmp_path / "reports" / "trial.json"
    path.parent.mkdir()
    path.write_text("{}", encoding="utf8")
    f = [
        {"d": A, "x": B, "c": STOCK, "ret": -1.5, "why": "触发"},
        {"d": D, "x": D, "c": STOCK, "ret": 2, "why": "期末"},
    ]
    p = gross_events(
        Book(days=DAYS),
        path,
        "审计",
        {"trades": f, "n": 2, "win": 50.0},
        A,
        D,
        "缺费用",
    )
    assert p["metrics"]["total"] is None and p["metrics"]["win"] == 0
    assert p["metrics"]["n"] == 1 and p["metrics"]["open"] == 1
    assert p["rows"][-1][11] == 2


@pytest.mark.parametrize(
    "x,style",
    [
        ([0.0, 20.0, np.nan], "u2"),
        ([0.0, -3.12345, np.nan], "i4"),
        ([np.nan, np.nan], "i4"),
        ([65535.0, 0.0, -1.0], "i4"),
    ],
)
def test_pack_numbers(x, style):
    meta, col = packs.encode_col("n", np.array(x))
    raw = gzip.decompress(base64.b64decode(col))
    assert hashlib.sha256(raw).hexdigest() == meta["check"]
    assert meta["dtype"] == style
    data = np.frombuffer(raw, dtype="<" + style)
    values = np.where(data == meta["missing"], np.nan, data / meta["scale"])
    np.testing.assert_allclose(values, x, atol=0.000051, rtol=0, equal_nan=True)


def test_pack_large_integer_keeps_original_index():
    values = np.array([0.0, 403_200, 2_058_000, np.nan])
    m, buf = packs.encode_col("原始行号", values)
    assert m["scale"] == 1 and m["dtype"] == "i4"
    raw = np.frombuffer(gzip.decompress(base64.b64decode(buf)), dtype="<i4")
    np.testing.assert_array_equal(raw, [0, 403_200, 2_058_000, m["missing"]])


def test_pack_discrete_and_nonfinite():
    m, encoded = packs.encode_col("源", pd.Categorical(["申万", "细分", "申万"]))
    arr = np.frombuffer(gzip.decompress(base64.b64decode(encoded)), dtype=np.uint8)
    assert [m["values"][i] for i in arr] == ["申万", "细分", "申万"]
    with pytest.raises(ValueError):
        packs.encode_col("源", pd.Categorical(["申万", None]))
    with pytest.raises(ValueError):
        packs.encode_col("坏值", [float("inf")])


def test_render_json_escape_and_compression():
    title = '测试</script><script>alert("a & b")</script>'
    b = Book(days=DAYS, sse={d: 10 for d in DAYS})
    b.profile(
        "f",
        "hmq",
        title,
        mode="event",
        rows=[trade(STOCK, A, B, 3)],
        sample=(A, D),
        **ARGS,
    )
    h, d = payload(b, [])
    body = render(h, d)
    assert title not in body and "@@app.js@@" not in body
    assert json.loads(embedded(title)) == title
    assert json.loads(gzip.decompress(base64.b64decode(d["f"])))["rows"][0][4] == 3
    assert h["profiles"][0]["metrics"]["total"] is None
    # 内嵌 data URI 中的 SVG 命名空间不是外部资源。
    markup = body.replace("http://www.w3.org/2000/svg", "")
    assert "https://" not in markup and "http://" not in markup
    b.table("test", "hmq", "table", ["a"], [[1]], "", ids=["missing"])
    with pytest.raises(ValueError, match="链接异常"):
        payload(b, [])


def test_summary_index_only_reads_metrics():
    rows = list(
        measures(
            {
                "a": {"n": 3, "net": 1, "note": "private"},
                "trades": [{"n": 4, "win": 25}],
            }
        )
    )
    assert rows == [("a", "", {"n": 3, "net": 1})]


def test_quantbox_replay_does_not_publish(tmp_path, monkeypatch):
    from scripts import backtest_schemes as schemes

    out = tmp_path / "unchanged"
    monkeypatch.setattr(schemes, "OUT", out)
    monkeypatch.setattr(schemes, "PitFund", lambda: object())
    summary, details = schemes.replay(
        {A: {}, B: {}}, {}, {}, "synthetic", require_fund=True
    )
    assert summary["period"] == [A, B] and details == {} and not out.exists()
    assert all(not s["ok"] for s in summary["schemes"].values())


def test_no_input_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "ROOT", tmp_path)
    with pytest.raises(ValueError):
        model.as_path("../unexpected.json")
    with pytest.raises(ValueError):
        model.local_cache("reports/not_an_input.pkl")


def test_core_price_reconciliation_and_suspension():
    from research.dashboard.core_prices import Quotes

    q = Quotes.__new__(Quotes)
    q.days = {d: i for i, d in enumerate(DAYS)}
    q.codes = {STOCK: 0}
    q.open = np.array([[8.0], [10.0], [5.5], [6.0]])
    q.close = np.array([[8.0], [10.0], [5.6], [np.nan]])
    q.factor = np.array([[1.0], [1.0], [2.0], [2.0]])
    t = dict(
        code=STOCK,
        entry=B,
        signal=A,
        open=10,
        factor=1,
        asof=C,
        exit_signal=B,
        exit=C,
        ret=10,
    )
    assert q.verify_fill(t) == (5.5, 2)
    assert q.verify_fill(dict(t, exit="", asof=D, ret=12)) == (None, 2)
    with pytest.raises(ValueError, match="逐笔复权"):
        q.verify_fill(dict(t, ret=-45))
    with pytest.raises(ValueError, match="下一交易日"):
        q.verify_fill(dict(t, signal=B))


def test_core_daily_inventory_matches_open_fills():
    from research.dashboard.core_prices import inventory, ACCOUNT_FIELDS

    rows = [dict.fromkeys(ACCOUNT_FIELDS, 0) for _ in DAYS]
    for d, r in zip(DAYS, rows):
        r["date"] = d
    rows[0].update(buys=1, positions=1)
    rows[1].update(positions=1)
    rows[2].update(buys=1, sells=1, positions=1)
    rows[3].update(positions=1)
    fills = [dict(entry=A, exit=C), dict(entry=C, exit="")]
    assert len(inventory(rows, fills)) == 4
    rows[0].update(positions=0)
    with pytest.raises(ValueError, match="逐日持仓"):
        inventory(rows, fills)
