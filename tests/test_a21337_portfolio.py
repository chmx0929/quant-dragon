"""实盘模型账簿和收盘预留额度的可手算反例。无交易、网络或封存写入。"""
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from online.a21337 import portfolio as pf
from online.a21337.provider import InputError


def tick(op=1000,low=980,high=1040,close=1020,**fields):
    v=dict(open=op,low=low,high=high,close=close,pre_close=1000,down_limit=900,up_limit=1100,
           st=False,traded=True,halted=False,factor=2.,auction=True)
    return {**v,**fields}


def initial():
    orders=[dict(code=c,name=c,cap_bp=0,exit=[1,0,0,0],branch="试验",budget=.25) for c in ["x","y"]]
    last=dict(date="20200102",next_day="20200103",account=pf.empty(),has_buy=True,has_sell=False,orders=orders)
    approvals=[dict(code=c,approved=True,limit_fen=999,reference_fen=1000,floor_fen=900,ceiling_fen=1100)
               for c in ["x","y"]]
    return last,dict(date="20200103",signal_day="20200102",decisions=approvals)


def plan(day,nxt,book,orders=None):
    return dict(date=day,next_day=nxt,account=book,has_buy=bool(orders),orders=orders or [],
                has_sell=any(p["exit_reason"] for p in book["positions"]))


def approved_exit(signal,day,reference=1000,floor=900,ceiling=1100):
    item=dict(code="x",entry_day="20200103",reference_fen=reference,floor_fen=floor,
              ceiling_fen=ceiling,limit_fen=floor,submit=True)
    return dict(signal_day=signal,date=day,decisions=[],exits=[item])


def test_funding_after_price_improvement_and_t_plus_one():
    last,receipt=initial()
    original=deepcopy(last)
    ticks=dict(x=tick(960,940),y=tick(low=999))
    b,events=pf.settle("20200103",last,receipt,ticks)
    assert last==original
    assert b["cash"]==pytest.approx(1-.25*960/999)
    assert b["nav"]==pytest.approx(1+.25*(1020-960)/999)
    assert events[1]["verify"] and len(b["positions"])==1
    p=b["positions"][0]
    assert p["entry_day"]==p["trigger"]=="20200103"
    assert b["closed"]==0
    with pytest.raises(InputError,match="当日买入"):
        pf.sale("20200103",p,tick())
    assert pf.budget(b,2,2)==pytest.approx(b["nav"]/4)
    assert pf.budget(b,1,0)==0
    settled,events=pf.settle("20200106",plan("20200103","20200106",b),approved_exit("20200103","20200106"),dict(x=tick(1050,1020,1100,1090)))
    assert settled["cash"]==pytest.approx(1+.25*(1050-960)/999)
    assert not settled["positions"] and settled["won"]==settled["closed"]==1


def test_locked_sell_persists_through_halt_and_reopens():
    last,receipt=initial()
    b,_=pf.settle("20200103",last,receipt,dict(x=tick(),y=tick(low=999)))
    a,v=pf.settle("20200106",plan("20200103","20200106",b),approved_exit("20200103","20200106"),dict(x=tick(900,900,900,900)))
    assert a["positions"][0]["days"]==2 and v[0]["kind"]=="延卖"
    halted=dict(traded=False,halted=True,st=False)
    c,v=pf.settle("20200107",plan("20200106","20200107",a),None,dict(x=halted))
    p=c["positions"][0]
    assert p["trigger"]=="20200103" and p["stale"] and c["nav"]==a["nav"]
    d,v=pf.settle("20200108",plan("20200107","20200108",c),approved_exit("20200107","20200108"),dict(x=tick(900,900,980,930)))
    assert v[0]["reopened"] and v[0]["price"]==9.
    assert d["closed"]==1 and d["won"]==0 and d["max_drawdown"]>=a["drawdown"]


def test_refuse_order_changes_and_cash_overdraft():
    last,receipt=initial()
    ticks=dict(x=tick(),y=tick())
    for change in ("price","sequence","budget","repeat","day"):
        changed_plan, changed_receipt = deepcopy(last), deepcopy(receipt)
        if change=="price":
            changed_receipt["decisions"][0]["reference_fen"]=1010
        elif change=="sequence":
            changed_receipt["decisions"].reverse()
        elif change=="budget":
            changed_plan["orders"][0]["budget"]=1.
        elif change=="repeat":
            changed_plan["orders"][0]["code"]="y"
        elif change=="day":
            changed_receipt["date"]="20200106"
        with pytest.raises(InputError):
            pf.settle("20200103", changed_plan, changed_receipt, ticks)
    book,v=pf.settle("20200103",last,None,{})
    assert book==pf.empty() and len(v)==2 and all(o["kind"]=="取消" for o in v)


def test_reference_tick_and_split_adjustment():
    assert pf.limit_price(1000,900,1100,-75)==992
    assert pf.limit_price(1000,900,1100,-100)==989
    assert pf.limit_price(1000,900,1100,0)==999
    with pytest.raises(InputError):
        pf.fen(10.001)
    with pytest.raises(InputError):
        pf.quote(SimpleNamespace(open=np.nan,close=np.nan,halted=False,st=False))
    last,r=initial()
    b,_=pf.settle("20200103",last,r,dict(x=tick(),y=tick(low=999)))
    c,v=pf.settle("20200106",plan("20200103","20200106",b),approved_exit("20200103","20200106",510,459,561),
        dict(x=tick(500,490,515,510,pre_close=510,down_limit=459,up_limit=561,factor=4.)))
    assert v[0]["gain"]==pytest.approx(1000/999-1)
    assert c["nav"]==pytest.approx(1+.25/999)


def test_block_same_code_while_pending_sale_and_preserve_share_of_canceled_order():
    last,r=initial()
    r["decisions"][1].update(approved=False,reasons=["新公告"])
    b,v=pf.settle("20200103",last,r,dict(x=tick(),y=tick()))
    assert b["cash"]==pytest.approx(.75)
    assert v[1]["why"]=="新公告"
    with pytest.raises(InputError,match="重复买入"):
        pf.settle("20200106",plan("20200103","20200106",b,last["orders"]),None,{})


def test_missing_or_mismatched_sale_never_produces_retroactive_fill():
    last,r=initial()
    b,_=pf.settle("20200103",last,r,dict(x=tick(),y=tick(low=999)))
    q=plan("20200103","20200106",b)
    after,v=pf.settle("20200106",q,None,dict(x=tick()))
    assert v[0]["kind"]=="延卖" and "凭据" in v[0]["why"] and after["closed"]==0
    assert after["positions"][0]["failed_exits"]==1
    r=approved_exit(q["date"],q["next_day"])
    r["exits"][0]["limit_fen"]+=1
    with pytest.raises(InputError,match="晨核卖价"):
        pf.settle(q["next_day"],q,r,dict(x=tick()))
    r["exits"]=[]
    with pytest.raises(InputError,match="待卖"):
        pf.settle(q["next_day"],q,r,dict(x=tick()))


def test_no_opening_print_forfeits_improvement_without_leaving_the_daily_range():
    last,r=initial()
    ticks=dict(x=tick(960,940,980,970,auction=False),y=tick(low=999))
    b,v=pf.settle("20200103",last,r,ticks)
    assert v[0]["price"]==9.8 and v[0]["verify"]
    assert b["cash"]==pytest.approx(1-.25*980/999)
    q=plan("20200103","20200106",b)
    approved=approved_exit(q["date"],q["next_day"])
    c,actions=pf.settle(q["next_day"],q,approved,dict(x=tick(1050,1020,1060,1030,auction=False)))
    assert actions[0]["price"]==10.2 and actions[0]["verify"]
    assert c["cash"]==pytest.approx(1+.25*40/999)
