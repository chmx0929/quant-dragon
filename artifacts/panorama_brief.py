# -*- coding: utf-8 -*-
"""把 artifacts/panorama/analysis.json 压缩成可读摘要（一次性排查用，非交付件）。"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = json.load(open(os.path.join(ROOT, "artifacts", "panorama", "analysis.json"), encoding="utf-8"))
for s in d["stocks"]:
    b, q, v, f, h, fu, p = (s["basic"], s["quote"], s["valuation"], s["finance"],
                            s["holders"], s["funds"], s["pick"])
    L, S, E = f["latest"], f["stmt"], s["events"]
    print("=" * 72)
    print("%s %s | %s | %s | %s" % (b["name"], s["ts_code"], b["industry"],
                                    b["market"], b.get("act_ent_type")))
    print("  quote  close=%s pct=%s ret20=%s ret60=%s ret250=%s ma20=%s ma60=%s hi60=%s lo60=%s pos60=%s amt=%s亿" % (
        q["close"], q.get("pct_chg"), q.get("ret20"), q.get("ret60"), q.get("ret250"),
        q.get("ma20"), q.get("ma60"), q.get("hi60"), q.get("lo60"), q.get("pos60"), q.get("amount_yi")))
    print("  val    pe_ttm=%s pe3y%%=%s pb=%s pb3y%%=%s ps=%s dv=%s mv=%s亿 turn=%s vr=%s" % (
        v.get("pe_ttm"), v.get("pe_pct_3y"), v.get("pb"), v.get("pb_pct_3y"),
        v.get("ps_ttm"), v.get("dv_ttm"), v.get("total_mv_yi"),
        v.get("turnover_rate"), v.get("volume_ratio")))
    print("  fin    %s ann=%s rev=%s亿 ni=%s亿 roe_y=%s or_yoy=%s np_yoy=%s gm=%s debt=%s" % (
        L.get("end_date"), L.get("ann_date"), L.get("revenue_yi"), L.get("n_income_yi"),
        L.get("roe_yearly"), L.get("or_yoy"), L.get("netprofit_yoy"),
        L.get("gross_margin"), L.get("debt_to_assets")))
    print("  stmt   %s ocf=%s亿 ocf/ni=%s rev=%s ni=%s cash=%s ar=%s inv=%s" % (
        S.get("end_date"), S.get("ocf_yi"), S.get("ocf_to_ni"), S.get("revenue_yi"),
        S.get("n_income_yi"), S.get("money_cap_yi"), S.get("accounts_recv_yi"),
        S.get("inventories_yi")))
    print("  funds  mf5=%s mf10=%s mf20=%s big20=%s streak=%s hk=%s hkchg=%s" % (
        fu.get("mf5_yi"), fu.get("mf10_yi"), fu.get("mf20_yi"), fu.get("big20_yi"),
        fu.get("streak"), fu.get("hk_latest"), fu.get("hk_chg")))
    print("  holders numchg=%s top10=%s winner=%s cost50=%s cost85=%s cyq_vs_close=%s" % (
        h.get("holder_num_chg"), h.get("top10_ratio_sum"), h.get("winner_rate"),
        h.get("cost_50"), h.get("cost_85"), h.get("cyq_vs_close")))
    print("  events pledge=%s float=%d ht=%s fc=%s" % (
        E.get("pledge"), len(E.get("share_float") or []), E.get("holdertrade"), E.get("forecast")))
    for a in (E.get("anns") or [])[:3]:
        print("         ann %s %s" % (a.get("ann_date"), a.get("title")[:44]))
    print("  pick   theme=%s stage=%s zone=%s~%s stop=%s take=%s in_zone=%s stopdist=%s" % (
        p["theme"], p["stage"], p["buy_lo"], p["buy_hi"], p["stop"], p["take"],
        p.get("in_zone"), p.get("stop_dist")))
    bad = [x for x in s.get("source_status", []) if not x.get("ok")]
    print("  api    ok=%d fail=%s" % (len(s.get("source_status", [])),
                                      [(x["api"], x.get("err")) for x in bad] or "无"))
