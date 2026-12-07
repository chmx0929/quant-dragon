"""Combine the two fully enumerated grids without counting shared configurations as independent."""
import csv
import math

from research.rebuild import factorial_scan as scan
from research.rebuild import v7_frontier as study

GROUPS = ("extended_core", "extended_families")
BUY_GATES = dict(no_stock_ma28="收盘高于MA28",no_concept="牛市概念多头",no_sector_align="牛市行业多头",
                 no_sector_ret5="行业五日强度",no_tail="尾盘涨幅上限",no_limit="涨停家数下限",
                 no_sent="情绪下限",no_turnover_cap="相对换手上限")
EXIT_NAMES = dict(market_break="大盘破MA7",stock_break_ma5="个股破MA5",stock_dump="个股放量跌",
                  sector_weak="行业连弱2日",sector_weak_3="行业连弱3日",sector_dump="行业放量跌",
                  sector_drop="行业跌逾2.5%")


def describe_state(tag):
    if tag == "any":
        return "不限"
    mode,period = tag.split("_",1)
    return {"bull":"严格多头","nonbear":"排除严格空头","bear":"严格空头"}[mode]+" "+period.replace("_","/")


def describe_exit(atom):
    if atom in EXIT_NAMES:
        return EXIT_NAMES[atom]
    side,rest = atom.split("_",1)
    mode,period = rest.rsplit("_",3)[0],rest.rsplit("_",3)[1:]
    return ({"stock":"个股","sector":"行业"}[side]+
            {"bear":"严格空头","lost_bull":"多头首次失序"}[mode]+" "+"/".join(period))


def parameter_table(points):
    designs = {g:study.read(scan.OUT/g/"design.json") for g in GROUPS}
    with (scan.OUT/"pareto_parameters.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["平仓数","净盈利笔数","净胜率%","五年净收益%","入场方式","删除的买入门槛",
                    "突破涨幅下限%","成交额倍数下限","最低成交额亿元","个股入场排列","行业入场排列",
                    "启用的常规及均线卖点","收盘止损%（0关）","收盘止盈%（0关）","最高收盘回撤%（0关）",
                    "最长持仓交易日（0关）","买点ID","卖点ID","风控ID"])
        for r in points:
            if r["grid"] == "extended_core":
                profile = scan.entry.decode_profile(r["buy"])
                p = profile["params"]
                entry = ["MA7放量突破","、".join(BUY_GATES[k] for k in profile["disabled"]) or "无",
                         p["pct_b"],p["vol_b"],p["min_amt"]/1e8,describe_state(profile["stock"]),
                         describe_state(profile["industry"])]
            else:
                families,stock,industry = r["buy"].split("__")
                entry = [families,"无","","","",describe_state(stock),describe_state(industry)]
            sell = "、".join(describe_exit(k) for k in scan.exits.profiles()[r["sell"]]) or "全关"
            design = designs[r["grid"]]
            risk = dict(zip(design["levels"],design["risks"][int(r["risk_index"])],strict=True))
            w.writerow([r["n"],r["wins"],round(float(r["win"]),4),round(float(r["net_pct"]),4),
                        *entry,sell,*[risk[k] for k in ("stop_loss","take_profit","trail_give","max_hold")],
                        r["buy"],r["sell"],r["risk_index"]])


def main():
    summaries = {g:study.read(scan.OUT/g/"summary.json") for g in GROUPS}
    baseline = summaries[GROUPS[0]]["baseline"]
    if baseline != summaries[GROUPS[1]]["baseline"]:
        raise ValueError("The two grids must use identical control accounts")
    days = study.read(scan.OUT/"core/design.json")["days"]
    periods = ("train","2025")
    lengths = (sum(d <= "20241231" for d in days),sum(d.startswith("2025") for d in days))
    def rank(role,row):
        if role == "time_selected":
            gain = min(244/n * math.log((100+row[p]["net"])/(100+baseline[p]["net"]))
                       for p,n in zip(periods,lengths,strict=True))
            return gain,min(row[p]["win"]-baseline[p]["win"] for p in periods)
        x = row["full"]
        if role in ("unrestricted_win","full_win"):
            return x["win"],x["net"]
        return x["net"],x["win"] if x["win"] is not None else -1
    leaders = {}
    for role in summaries[GROUPS[0]]["selected"]:
        options = [(g,summaries[g]["selected"][role]) for g in GROUPS if role in summaries[g]["selected"]]
        g,row = max(options,key=lambda pair:rank(role,pair[1]))
        leaders[role] = dict(grid=g,**row)
    points = []
    for g in GROUPS:
        with (scan.OUT/g/"pareto.csv").open(encoding="utf-8-sig",newline="") as f:
            points.extend(dict(grid=g,**row) for row in csv.DictReader(f))
    points.sort(key=lambda r:(float(r["net_pct"]),int(r["wins"])/int(r["n"])),reverse=True)
    frontier, best = [], -1.
    for point in points:
        win = int(point["wins"])/int(point["n"])
        if win > best + 1e-12:
            frontier.append(point)
            best = win
    with (scan.OUT/"pareto_union.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(frontier[0]))
        writer.writeheader()
        writer.writerows(frontier)
    parameter_table(frontier)
    full = baseline["full"]
    double = [r for r in frontier if float(r["net_pct"]) > full["net"]
              and int(r["wins"])*full["n"] > full["wins"]*int(r["n"])]
    study.save(scan.OUT/"union_summary.json",dict(baseline=baseline,selected=leaders,
               grid_counts={g:s["counts"] for g,s in summaries.items()},pareto_points=len(frontier),
               double_highest_win=double[-1] if double else None))


if __name__ == "__main__":
    main()
