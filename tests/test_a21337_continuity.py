"""跨源边界时点、当日公告、没有历史信息的股票以及非整分限价。"""
import numpy as np
import pandas as pd

from research.a21337.validation.continuity import build_masks
from research.a21337.validation import learn,execution as ex
from engine.a21337_factors import make_factors,INDEX
from online.a21337.portfolio import limit_price
from types import SimpleNamespace


def test_renewed_trading_calendar_and_known_release():
    days=np.array(["20211230","20211231","20220104","20220105"])
    codes=np.array(["000001.SZ","600000.SH"])
    announcements=pd.DataFrame([
        [codes[0],"20211201","20220203"],[codes[0],"20220103","20220203"],
        [codes[1],"20211231","20220104"]],columns=["ts_code","ann_date","float_date"])
    close,am=build_masks(days,codes,announcements,"20220106")
    assert not close[0].any()
    assert close[1].tolist()==[True,False]
    assert am[2].all()
    assert close[2].tolist()==[True,False]
    # Extending the next open date is mandatory even at the tail of the tape.
    partial,_=build_masks(days[:2],codes,announcements,"20220104")
    assert np.array_equal(close[:2],partial)


def test_limits_are_precomputed_in_fen_at_extreme_prices():
    for p in (200,369,1000,219999,300000):
        lower=round(p*.9)
        upper=round(p*1.1)
        for cap in (-700,-250,-150,-75,0,100,500):
            v=limit_price(p,lower,upper,cap)
            assert v==ex.bid(np.int32(p),np.int32(lower),np.int32(upper),cap)
            assert v*10000<p*(10000+cap)<=(v+1)*10000


def test_cross_section_ignores_rolling_zero_noise_and_future_listing():
    bars=np.ones((61,4,11))
    bars[:,:,:5]=9.99
    bars[:,:,5]=1
    bars[:,:,6]=0
    bars[:,:,7:]=[1.,40.,10.99,8.99]
    base=np.ones((4,36))
    base[:,12]=[-1.e-13,1.e-13,0,100.]
    base[:,14]=[1.e-12,-1.e-13,0,80.]
    ok=np.array([True,True,True,False])
    x=make_factors(bars,ok,base)
    for w in ("ma5","ma20"):
        assert np.all(x[:3,INDEX[w]]==0.)
        assert np.all(x[:3,INDEX["rank_"+w]]==.5)
    bars[:,-1]*=123
    bars[:,-1,5]=np.nan
    z=make_factors(bars,ok,base)
    np.testing.assert_array_equal(z[ok],x[ok])


def test_training_never_uses_labels_beyond_the_cut():
    n,m=150,3
    a=SimpleNamespace(days=np.array(["2018%04d"%i for i in range(n)]))
    for name,v in (("open",980),("low",961),("high",1025),("ref",1000),("ceil",1100),("floor",900)):
        setattr(a,name,np.full((n,m),v,np.int32))
    for name in ("valid","allowed","sale","auction"):
        setattr(a,name,np.ones((n,m),bool))
    a.mark=np.full((n,m),10.)
    a.opening=np.full_like(a.mark,10.)
    a.factor=np.ones_like(a.mark)
    cut=130
    # A suspended security would first become saleable on the first day outside the training window.
    a.sale[cut-6:cut,0]=False
    before=learn.train_target(a,a.valid,cut,"net1")
    assert before[3]<cut
    assert not ((before[0]>=cut-8)&(before[1]==0)).any()
    a.opening[cut:]=900.
    a.open[cut:]=90000
    a.valid[cut:]=False
    after=learn.train_target(a,a.valid,cut,"net1")
    for x,y in zip(before,after,strict=True):
        np.testing.assert_array_equal(x,y)
