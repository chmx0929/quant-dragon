import pathlib
p = pathlib.Path(r'E:/quant-dragon/scripts/build_playbook.py')
s = p.read_text(encoding='utf-8')
reps = [
("""            amount = capital * w_pct / 100
            shares = math.floor(amount / (px * 1.00175) / 100) * 100 if px > 0 else 0
            real_amt = shares * px
            real_w = real_amt / capital * 100 if capital else 0
            loss_at_stop = shares * (px - p["stop_loss"]) if shares else 0.0
            need_cap = (px * 100 * 1.00175 / (w_pct / 100)) if w_pct > 0 else 0.0""",
 """            if capital and capital > 0:
                amount = capital * w_pct / 100
                shares = math.floor(amount / (px * 1.00175) / 100) * 100 if px > 0 else 0
                real_amt = shares * px
                real_w = real_amt / capital * 100
                loss_at_stop = shares * (px - p["stop_loss"]) if shares else 0.0
                loss_pct = loss_at_stop / capital * 100
            else:
                # ★ 不考虑本金（--capital 0）：只给价位与风险/收益，不算股数与金额
                shares, real_amt, real_w, loss_at_stop, loss_pct = 0, 0.0, 0.0, 0.0, 0.0
            need_cap = (px * 100 * 1.00175 / (w_pct / 100)) if w_pct > 0 else 0.0"""),
('"loss_pct_of_acct": round(loss_at_stop / capital * 100, 2) if capital else 0})',
 '"loss_pct_of_acct": round(loss_pct, 2)})'),
('    if r["shares"] <= 0:', '    if capital and capital > 0 and r["shares"] <= 0:'),
('ap.add_argument("--capital", type=float, default=100000.0)',
 'ap.add_argument("--capital", type=float, default=0.0,\n'
 '                    help="账户本金；0（默认）=不考虑本金，只给价位与风险/收益")'),
("f\" 风险{r['risk_pct']:.1f}% {r['shares']}股/¥{r['amount']:.0f}\")",
 "f\" 买 {r['buy_low']}~{r['buy_high']} 止损 {r['stop_loss']} 止盈 {r['take_profit_1']} \"\n"
 "          f\"(风险{r['risk_pct']:.1f}% 收益{r['reward_pct']:.1f}%)\")"),
]
n = 0
for a, b in reps:
    if a in s:
        s = s.replace(a, b, 1); n += 1
    else:
        print('MISS:', a.split(chr(10))[0][:70])
p.write_text(s, encoding='utf-8')
print('applied %d/%d' % (n, len(reps)))
