import io
import csv
from types import SimpleNamespace

import pytest

from research.rebuild.auction_execution import affordable_lot_shares, pre_match_bid, replay
from scripts.v7_fill import broker_times


def test_partial_sale_blocks_replacement_and_fill_retries_on_next_call():
    days=["20250116","20250117","20250120","20250121"]
    data=SimpleNamespace(days=days)
    data.orders={"x":{days[0]:"A",days[1]:"B",days[2]:"B"}}
    data.lots={"x":{(day,code):dict(entry_px=10.,exit_signal_date=day if code=="A" else None)
                    for day,code in data.orders["x"].items()}}
    data.raw={d:{c:{"pre_close":10.} for c in ("A","B")} for d in days}
    data.adjusted={d:{c:{"open":10.,"close":10.} for c in ("A","B")} for d in days}
    data.bounds=SimpleNamespace(quote=lambda c,d,q,time:q)
    data.sell_open=lambda d,c:10.
    def quote(d,c):
        volume=4000 if d==days[1] else (20_000 if c=="A" else 1_000_000)
        return 10.,volume,"matched_0925",""
    data.quote=quote
    def run(policy):
        output=io.StringIO()
        account=replay(data,"x",policy,.05,.25,50_000.,True,csv.writer(output))
        return account,list(csv.reader(io.StringIO(output.getvalue())))
    strict,log=run("prefunded")
    assert strict["closed"]==1 and strict["open_end"]==0
    assert strict["counts"]["buy_rotation_deferred"]==1
    assert [(r[2],r[6],float(r[9])) for r in log if r[4]=="sell"]==[
        (days[1],"partial",200.),(days[2],"complete",800.)]
    middle,log_middle=run("cash_only")
    upper,log_upper=run("netting")
    assert middle["open_end"]==upper["open_end"]==1
    assert 0<float(log_middle[-1][9])<float(log_upper[-1][9])
    assert not any(r[2]==days[1] and r[3]=="B" for r in log_upper)


def test_cash_and_broker_timestamp_validation():
    assert affordable_lot_shares(1000.,10.,"000001.SZ")==0
    assert affordable_lot_shares(1010.,10.,"000001.SZ")==100
    args=SimpleNamespace(side="sell",date="20261204",submitted_at="2026-12-04T09:19:01",
                         filled_at="2026-12-04T01:25:00+00:00",funds_available_at="2026-12-04T09:25:02")
    times=broker_times(args)
    assert times["filled_at"]=="2026-12-04T09:25:00+08:00"
    args.funds_available_at="2026-12-04T09:24:59"
    with pytest.raises(ValueError):
        broker_times(args)


def test_pre_match_bid_reads_only_the_prior_reference_and_official_metadata():
    day,code="20261204","600001.SH"
    class PublishedLimits:
        def quote(self, c, d, metadata, time):
            assert (c,d,time)==(code,day,"09:25")
            assert set(metadata)=={"pre_close"}
            return {**metadata,"up_limit":11.,"down_limit":9.}
    raw={"pre_close":10.,"open":10.95,"close":10.20,"vol":200_000}
    book=SimpleNamespace(raw={day:{code:raw}},bounds=PublishedLimits())
    order=pre_match_bid(book,day,code,100_000.)
    assert order[0]==10.94
    raw.update(open=8.,close=9.,vol=0)
    assert order==pre_match_bid(book,day,code,100_000.)
