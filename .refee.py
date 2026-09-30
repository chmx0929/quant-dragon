import sys, pickle
sys.path.insert(0, r'E:/quant-dragon')
import scripts.backtest_ab_tx as TX, scripts.backtest_orderflow as OF
import scripts.backtest_portfolio as PF, scripts.backtest_plan_portfolio as PP
import config.fees as F
pro = TX._pro()
cal = pro.trade_cal(exchange='SSE', start_date='20240101', end_date='20260929')
days = sorted(str(d) for d in cal[cal['is_open'] == 1]['cal_date'])
mkt = TX.load_market(pro, days); lims = TX.load_limits(pro, days)
days = [d for d in days if d in mkt]
th = PF.load_themes_cached(pro, 40); regime = TX.market_regime(pro, days)
hist = OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
base = {'source':'B2','per_theme':1,'allowed_regimes':('up','down','range','unknown'),
        'init_cash':1_000_000.0,'max_pos':20}
CASES = [(6.0,6.0,120),(3.5,4.0,120),(6.0,6.0,60),(6.0,4.0,120),(8.0,8.0,120),(4.5,5.0,120)]
print('费率: 佣金万0.854(最低5元/笔) + 印花税0.05%(卖) + 沪过户0.001% + 滑点0.15%/边')
print('往返成本 %.3f%% (单笔>=5.85万)' % F.round_trip_pct(100000))
print()
print('%-20s %10s %8s %7s %6s %8s %8s %7s %6s' % ('几何','期末','收益%','回撤%','笔数','单笔均%','几何%','胜率%','均持'))
for t1,st,mh in CASES:
    f = PP.CACHE_DIR / ('plan_g_%s_%s.pkl' % (t1, st))
    if not f.exists():
        print('cache miss', t1, st); continue
    with f.open('rb') as fh: plan = pickle.load(fh)
    r = PP.simulate(dict(base, max_hold=mh, label='x'), days, mkt, hist, plan, regime)
    nn = r['rejects'].get('notional_n',1) or 1
    notional = r['rejects'].get('notional_sum',0)/nn
    print('%-20s %10.0f %+8.2f %7.2f %6d %+8.3f %+8.3f %7.1f %6.1f' % (
        'tp%.1f/stop%.1f/%dd' % (t1,st,mh), r['final_equity'], r['total_return_pct'],
        r['max_drawdown_pct'], r['n_trades'], r['trade_mean_pct'], r['trade_geo_pct'],
        r['trade_win_pct'], r['hold_mean_days']))
print()
print('平均单笔金额 %.0f 元 / 盈亏平衡线 %.0f 元' % (notional, F.BREAK_EVEN_NOTIONAL))
