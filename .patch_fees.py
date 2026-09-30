import pathlib
p = pathlib.Path(r'E:/quant-dragon/scripts/backtest_plan_portfolio.py')
s = p.read_text(encoding='utf-8')
reps = [
("BUY_FEE = 0.00175\nSELL_FEE = 0.00225",
 "import config.fees as F  # noqa: E402\n\n"
 "# 仓位估算的近似费率；真实费率见 config/fees.py（含最低 5 元/笔，必须按笔计算）\n"
 "BUY_FEE = 0.00175\nSELL_FEE = 0.00225"),
('cash += pos["shares"] * px * (1 - SELL_FEE)\n'
 '            trades.append({"code": pos["code"], "theme": pos["theme"],\n'
 '                           "ret": pos["shares"] * px * (1 - SELL_FEE)\n'
 '                                  / pos["cost"] - 1,',
 'gross = pos["shares"] * px\n'
 '            cash += F.sell_cash(gross, pos["code"])\n'
 '            trades.append({"code": pos["code"], "theme": pos["theme"],\n'
 '                           "ret": F.sell_cash(gross, pos["code"]) / pos["cost"] - 1,'),
('cost = shares * fill * (1 + BUY_FEE)\n'
 '            if cost > cash:\n'
 '                shares = math.floor(cash / (fill * (1 + BUY_FEE)) / 100) * 100\n'
 '                cost = shares * fill * (1 + BUY_FEE)',
 'cost = F.buy_cash(shares * fill, od["code"])\n'
 '            if cost > cash:\n'
 '                shares = math.floor(cash / (fill * (1 + BUY_FEE)) / 100) * 100\n'
 '                cost = F.buy_cash(shares * fill, od["code"]) if shares > 0 else 0.0'),
('            shares = math.floor(alloc / (fill * (1 + BUY_FEE)) / 100) * 100\n'
 '            if shares <= 0:\n'
 '                rej["no_cash"] += 1\n'
 '                continue',
 '            shares = math.floor(alloc / (fill * (1 + BUY_FEE)) / 100) * 100\n'
 '            if shares <= 0:\n'
 '                rej["no_cash"] += 1\n'
 '                continue\n'
 '            rej["notional_sum"] = rej.get("notional_sum", 0.0) + shares * fill\n'
 '            rej["notional_n"] = rej.get("notional_n", 0) + 1'),
]
n = 0
for a, b in reps:
    if a in s:
        s = s.replace(a, b, 1); n += 1
    else:
        print('MISS:', a.split(chr(10))[0][:60])
p.write_text(s, encoding='utf-8')
print('applied %d/%d' % (n, len(reps)))
