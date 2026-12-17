"""限价、时钟和投资组合的手算反例。全部价格为构造数据。"""
from types import SimpleNamespace

import numpy as np
import pytest

from research.a21337.validation import execution as ex
from research.a21337.validation import ladder


def panel(n=6):
    a=SimpleNamespace(n=n,days=np.array(["2023010"+str(i+1) for i in range(n)]))
    for key,p in dict(open=1000,low=980,high=1010,ref=1000,ceil=1100,floor=900).items():
        setattr(a,key,np.full((n,3),p,np.int32))
    for k in ("allowed","sale","valid","auction"):
        setattr(a,k,np.ones((n,3),bool))
    for k,p in (("factor",2.),("opening",20.),("mark",20.)):
        setattr(a,k,np.full((n,3),p,float))
    return a


def run(a,k=1,mode=0,hold=1,cap=0):
    p=np.full((1,a.n,3),-1,np.int16)
    p[0,0]=[0,1,2]
    return ex.simulate(a,p,np.ones((1,a.n),bool),[0,0,k,cap,hold,0,0,0,mode],log=True)


def test_lower_limit_reopening_in_yuan_and_locked_delay():
    a=panel()
    a.open[2,0]=a.floor[2,0]
    a.sale[2,0]=False
    a.opening[2,0]=18.
    assert ex.sale_value(ex.quotes(a),2,0,ex.DAY)==18.
    s,nav,ledger=run(a)
    assert s[ex.S["nav"]]==pytest.approx(9/9.99)
    assert ledger[0,10]==2
    a.high[2,0]=900
    s,nav,ledger=run(a)
    assert ledger[0,10]==3 and s[ex.S["nav"]]==pytest.approx(10/9.99)


def test_uncertain_auction_not_a_hundredfold_gain():
    a=panel()
    a.days=np.array(["202501"+str(i+16) for i in range(a.n)])
    a.auction[2,0]=False
    assert ex.sale_value(ex.quotes(a),2,0,ex.CHECK)==18.
    assert ex.sale_value(ex.quotes(a),2,0,ex.EXACT_OPEN)<0


def test_partial_orders_cannot_be_reinvested_ex_post():
    a=panel()
    a.allowed[1,1]=False
    a.low[1,2]=999
    s,nav,trades=run(a,3)
    assert list(trades[:,7])==[999,0,0]
    assert nav[1,1]==pytest.approx(2/3)
    assert s[ex.S["nav"]]==pytest.approx(2/3+10/9.99/3)
    assert s[ex.S["w"]]==s[ex.S["n"]]==1
    assert run(a,3,ex.TOUCH)[0][ex.S["n"]]==2
    assert run(a,3,ex.OPEN)[0][ex.S["n"]]==0


def test_day_limit_open_limit_and_ex_right_hold():
    a=panel()
    a.open[1,0]=1100
    assert ex.purchase(ex.quotes(a),1,0,0,ex.DAY)==999
    assert ex.purchase(ex.quotes(a),1,0,0,ex.OPEN)==0
    a.factor[2:,0]=4.
    a.open[2:,0]=500
    a.opening[2:,0]=20.
    s,nav,trades=run(a)
    assert trades[0,8]==1 and trades[0,10]==2
    assert s[ex.S["nav"]]==pytest.approx(10/9.99)
    y,maturity=ex.forward(ex.quotes(a),a.valid,0,1)
    assert y[0,0]==pytest.approx(100*(10/9.99-1))
    assert maturity[0,0]==2
    assert np.isnan(y[-2:]).all()


def test_lower_open_leaves_cash_not_extra_shares():
    a=panel()
    a.open[1,0]=950
    a.low[1,0]=945
    st,nav,ledger=run(a)
    assert ledger[0,4]==999 and ledger[0,7]==950
    assert nav[1,1]==pytest.approx(49/999)
    assert st[ex.S["nav"]]==pytest.approx((49+1000)/999)
    assert ledger[0,11]==pytest.approx(1000/950-1)


def test_ladder_reserves_slots_before_sale_and_never_rebuys_an_open_lot():
    a=panel()
    p=np.array([[[0],[0],[1],[2],[-1],[-1]]],np.int16)
    g=np.ones((1,a.n),bool)
    rows=[0,0,1,0,1,0,0,0,2,10000]
    st,nav,orders=ladder.run(a,p,g,rows,log=True)
    assert list(orders[:,0])==[0,2,3]
    assert list(orders[:,1])==[1,3,4]
    assert list(orders[:,10])==[2,4,5]
    assert orders[0,12]==pytest.approx(.5)
    assert orders[2,12]==pytest.approx(nav[3,1])
    assert np.all(nav[:,1]>=-1.e-13)
    assert st[0]==3


def test_flat_and_staggered_engine_agree_when_overlapping_is_disabled():
    a=panel()
    a.open[1,1]=960
    a.low[1,1]=951
    a.mark[1,2]=19.
    p=np.array([[[0,1,2],[0,1,2],[1,0,2],[2,0,1],[-1,-1,-1],[-1,-1,-1]]],np.int16)
    g=np.ones((1,a.n),bool)
    for mode in (ex.DAY,ex.TOUCH,ex.LIMIT,ex.TICK,ex.DELAY):
        left=ex.simulate(a,p,g,[0,0,3,0,2,4,0,0,mode],log=True)
        right=ladder.run(a,p,g,[0,0,3,0,2,4,0,0,0,10000],mode=mode,log=True)
        for x,y in zip(left,right,strict=True):
            np.testing.assert_allclose(x,y,atol=1.e-12)


def test_profit_target_is_set_on_the_previous_close_and_expires():
    a=panel()
    p=np.full((1,a.n,1),-1,np.int16)
    p[0,0,0]=0
    g=np.ones((1,a.n),bool)
    rows=[0,0,1,0,1,0,0,0,0,10000]
    ask=[1,100,1,0]
    a.open[2,0]=965
    a.opening[2,0]=19.30
    a.high[2,0]=1010
    def trade(mode):
        return ladder.run(a,p,g,rows,mode=mode,log=True,exits=ask)[2][0]
    assert trade(ex.DAY)[10]==3
    hit=trade(ex.TOUCH)
    assert hit[10]==2 and hit[11]==pytest.approx(1010/999-1)
    a.high[2,0]+=1
    assert trade(ex.DAY)[11]==pytest.approx(1010/999-1)
    a.mark[2,0]=20.12
    assert trade(ex.DAY)[11]==pytest.approx(1010/999-1)


def test_offer_uses_previous_adjusted_close_for_split_and_caps_to_band():
    # Cost 20 adjusted, previous adjusted close 20, new ex-right reference 5 yuan.
    config=np.array([2,200,2,50])
    assert ladder.offer(500,450,550,20.,20.,0,config)==510
    assert ladder.offer(500,450,550,20.,20.,1,config)==508
    assert ladder.offer(500,450,550,20.,20.,2,config)==450
    assert ladder.offer(500,450,550,25.,20.,0,config)==549
