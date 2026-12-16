"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const D = JSON.parse($("data").textContent),
    C = ["online", "joint_fin", "joint"],
    A = D.axes;
  const N = m => D.names[m],
    esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      "\"": "&quot;",
      "'": "&#39;"
    } [c]));
  const num = (v, n = 0) => v == null ? "—" : Number(v).toLocaleString("zh-CN", {
    minimumFractionDigits: n,
    maximumFractionDigits: n
  });
  const pct = (v, n = 2) => v == null ? "—" : num(v * 100, n) + "%";
  const signed = v => v == null ? "—" : (v > 1e-9 ? "+" : "") + pct(v);
  const ret = v => v == null ? "—" : `<span class="${v>1e-9?"pos":v< -1e-9?"neg":""}">${signed(v)}</span>`;
  const r = v => v == null ? "—" : ret(v - 1);
  const day = v => !v ? "—" : String(v).replace(/^(\d{4})(\d\d)(\d\d)$/, "$1-$2-$3");
  const tag = k => `<span class="${k}"><i class="dot"></i>${esc(N(k))}</span>`;
  const fmt = (n, ds = 2) => num(n, ds);

  function options(id, pairs, value) {
    const e = $(id),
      old = value ?? e.value;
    e.replaceChildren(...pairs.map(([key, v]) => new Option(v, key)));
    if ([...e.options].some(o => o.value === old)) e.value = old;
  }
  const named = modes => modes.map(k => [k, N(k)]);
  const choices = Object.entries(D.choices).filter(([key]) => D.tracks[key]);
  const tips = {
    fixed: "只改行业和概念筛选。候选池、买点、卖点和费用均沿用线上原参数。",
    full: "各自挑选整个样本中期末资产最高的规则，包含事后选择。",
    train: "只根据 2022–2024 年选择期末资产最高的规则，要求至少平仓 40 笔。重点看 2025 年以后的变化。",
    balanced: "前段至少 40 笔、2025 年至少 10 笔。比较前段年化与 2025 年增长率，优先提高两者中更低的一项。观察 2026 年。",
    risk: "全期平仓至少 80 笔、最大回撤不超过线上原参数，再取收益最高者。该标准使用了全期数据。",
    dominant: "全期至少 80 笔。收益高于线上固定参数，且回撤不大于线上、净胜率不低于线上。缺少达标坐标的分类不显示。"
  };
  const table = (heads, body) => `<div class="wrap"><table><thead><tr>${heads.map(v=>`<th scope="col">${v}</th>`).join("")}</tr></thead><tbody>${body.length?body.map(row=>`<tr${row.active?' class="selected"':""}>${row.map(v=>`<td>${v??"—"}</td>`).join("")}</tr>`).join(""):`<tr><td colspan="${heads.length}">没有匹配的记录</td></tr>`}</tbody></table></div>`;
  const pages = {};

  function paged(id, heading, records, draw, chunk = 9) {
    const n = records.length,
      max = Math.max(0, Math.ceil(n / chunk) - 1),
      page = pages[id] = Math.min(pages[id] || 0, max);
    const lo = page * chunk,
      hi = Math.min(n, lo + chunk);
    $(id).innerHTML = table(heading, records.slice(lo, hi).map((rec, i) => draw(rec, lo + i))) +
      `<div class="pager"><span>${n?lo+1:0}–${hi} / ${num(n)} 项</span><button class="line" data-turn="-1" ${page?"":"disabled"}>上一页</button><button class="line" data-turn="1" ${page===max?"disabled":""}>下一页</button></div>`;
    $(id).querySelectorAll("[data-turn]").forEach(el => el.onclick = () => {
      pages[id] += Number(el.dataset.turn);
      ({
        trades: renderTrades,
        taxonomy: renderTax,
        removed: renderRemoved,
        recentDays: showRecent
      })[id]()
    });
  }
  const pointTip = (k, amount, dd) => `<span>${tag(k)} <b>${fmt(amount,3)}</b> <small>回撤 ${pct(dd,1)}</small></span>`;
  let line, activeTab = "overview",
    selected = 0;

  function tab(page) {
    activeTab = page;
    document.querySelectorAll("main > section").forEach(e => e.hidden = e.id !== page);
    document.querySelectorAll("[data-page]").forEach(e => e.setAttribute("aria-pressed", String(e.dataset.page === page)));
    if (page === "overview") overview(false);
    if (page === "proof") {
      proofChange(false);
      renderRemoved()
    }
    if (page === "selection") selection();
    if (page === "criteria") criteria();
    if (page === "additional") suite();
    if (page === "eligibility") {
      funnel();
      variants();
      renderTax()
    }
    if (page === "execution") execution();
  }

  function cursor(index) {
    if (!line) return;
    const {
      lo,
      hi,
      series,
      X,
      Y,
      Z,
      top,
      bottom
    } = line;
    index = Math.min(hi, Math.max(lo, Math.round(index)));
    $("cursor").value = index;
    $("readDay").value = day(D.days[index]);
    const h = index - lo,
      x = X(h);
    $("now").innerHTML = series.map(a => pointTip(a.m, a.nav[h], a.dd[h])).join("");
    $("guide").innerHTML = `<path d="M${x},${top}V${bottom}" stroke="var(--sub)" stroke-dasharray="4 4"/>` +
      series.map(a => `<circle cx="${x}" cy="${Y(a.nav[h])}" r="4" fill="var(--${a.m})"/><circle cx="${x}" cy="${Z(a.dd[h])}" r="3" fill="var(--${a.m})"/>`).join("");
  }

  function draw(lo, hi, tracks, reset) {
    const width = $("plot").clientWidth,
      height = $("plot").clientHeight;
    if (width < 100) return;
    const lg = $("log").checked,
      left = 52,
      right = width - 12,
      top = 18,
      bottom = height - 26,
      mid = Math.round(bottom * .65),
      lower = mid + 39;
    const series = Object.entries(tracks).map(([m, a]) => {
      const nav = a.nav.slice(lo, hi + 1).map(v => v / (lo ? a.nav[lo - 1] : 1));
      let peak = 1;
      const dd = nav.map(v => {
        peak = Math.max(peak, v);
        return 1 - v / peak
      });
      return {
        m,
        nav,
        dd
      }
    });
    const all = series.flatMap(a => a.nav),
      high = Math.max(1, ...all) * 1.04,
      low = lg ? Math.min(1, ...all) * .945 : 0;
    const floor = Math.max(.1, Math.ceil(10 * Math.max(...series.flatMap(a => a.dd))) / 10);
    const T = v => lg ? Math.log(v) : v,
      X = i => left + (right - left) * i / (hi - lo),
      Y = v => mid - (T(v) - T(low)) * (mid - top) / (T(high) - T(low)),
      Z = v => lower + (bottom - lower) * v / floor;
    let svg = "";

    function stripe(y, v, heavy = false) {
      svg += `<path d="M${left},${y}H${right}" stroke="var(--${heavy?"sub":"line"})" ${heavy?'stroke-dasharray="4 3"':""}/><text x="${left-8}" y="${y+4}" text-anchor="end">${v}</text>`;
    }
    const raw = Array.from({
      length: 5
    }, (_, i) => lg ? Math.exp(T(low) + (T(high) - T(low)) * i / 4) : high * i / 4);
    raw.filter(v => Math.abs(Y(v) - Y(1)) >= 18).forEach(v => stripe(Y(v), fmt(v, v >= 10 ? 1 : 2)));
    stripe(Y(1), "1.00", true);
    stripe(lower, "0%");
    stripe(bottom, "−" + pct(floor, 0));
    svg += `<text x="${left}" y="${lower-10}">回撤</text>`;
    const nt = Math.max(2, Math.min(7, Math.floor((right - left) / 76)));
    for (let i = 0; i < nt; i++) {
      const t = Math.round((hi - lo) * i / (nt - 1)),
        x = X(t),
        d = day(D.days[t + lo]).slice(0, 7);
      svg += `<text x="${x}" y="${height-4}" text-anchor="${i===0?"start":i===nt-1?"end":"middle"}">${d}</text>`;
    }
    for (const p of series) {
      const path = (a, y) => a.map((v, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + y(v).toFixed(2)).join("");
      svg += `<g fill="none" stroke="var(--${p.m})" stroke-width="2" stroke-linejoin="round"><path d="${path(p.nav,Y)}"/><path stroke-width="1.45" d="${path(p.dd,Z)}"/></g>`;
    }
    $("plot").innerHTML = `<svg width="${width}" height="${height}" aria-hidden="true">${svg}<g id="guide"></g></svg>`;
    line = {
      lo,
      hi,
      X,
      Y,
      Z,
      series,
      top,
      bottom,
      left,
      right
    };
    const prev = +$("cursor").value;
    $("cursor").min = lo;
    $("cursor").max = hi;
    cursor(reset ? hi : prev);
  }

  function overview(reset = true) {
    const q = $("pick").value,
      key = $("period").value,
      tracks = D.tracks[q];
    const ok = d => key === "full" || (key === "later" ? d > 20241231 : key === "train" ? d <= 20241231 : String(d).startsWith(key));
    const lo = D.days.findIndex(ok),
      hi = D.days.findLastIndex(ok);
    $("selectionHint").textContent = tips[q];
    draw(lo, hi, tracks, reset);
    const list = Object.entries(tracks);
    $("keyTable").innerHTML = table(["分类", "累计净收益", "最大回撤", "平仓", "净胜率", "持仓天数占比", "放弃开盘", "逐笔"], list.map(([m, w]) => {
      const z = w.metrics[key];
      return [tag(m), r(z.equity), pct(z.dd), z.n, pct(z.win), pct(z.exposure, 1), z.missed, `<button data-see="${m}">查看</button>`]
    }));
    $("keyTable").querySelectorAll("[data-see]").forEach(e => e.onclick = () => openTrades(e.dataset.see, lo));
    $("annual").innerHTML = table(["分类", "2022", "2023", "2024", "2025", "2026 截止日¹", "去掉全期最佳三笔"], list.map(([m, w]) => [tag(m), ...[2022, 2023, 2024, 2025, 2026].map(t => r(w.metrics[t].equity)), ret(w.metrics.full.drop3)]));
    const stops = list.filter(([m, w]) => w.stop.stop_day);
    $("overviewContext").innerHTML = `<p class="sub">¹ 截至 2026-12-04。去最佳三笔将全期最大的三笔正回报置零，交易时序保持不变。${stops.length?stops.map(([m,w])=>N(m)+" 于 "+day(w.stop.stop_day)+" 触发 L1，停开后全期收益 "+signed(w.stop.limited_equity-1)+"。").join(""):"这些账户均未触发 40% 停开线。"}</p>`;
  }

  function openTrades(m, idx) {
    $("proofChoice").value = $("pick").value;
    options("proofMode", named(Object.keys(D.tracks[$("pick").value])), m);
    $("query").value = "";
    const orders = D.tracks[$("pick").value][m].orders;
    selected = orders.reduce((best, o, i) => Math.abs(D.days.indexOf(+o.信号日) - idx) < Math.abs(D.days.indexOf(+orders[best].信号日) - idx) ? i : best, 0);
    pages.trades = Math.floor(selected / 8);
    tab("proof");
    $("tabs").scrollIntoView();
  }

  function proofChange(reset) {
    const m = Object.keys(D.tracks[$("proofChoice").value]);
    options("proofMode", named(m));
    if (reset) {
      selected = 0;
      pages.trades = 0
    }
    renderTrades();
  }

  function renderTrades() {
    const m = $("proofMode").value,
      q = $("proofChoice").value,
      all = D.tracks[q][m].orders,
      query = $("query").value.trim().toLowerCase();
    const view = all.filter(o => [o.股票代码, o.信号日简称, o.信号日, o.概念, o.锁定行业, o.主营分项或原文, o.业务依据].join(" ").toLowerCase().includes(query));
    const n = view.filter(o => o.净收益率 != null).length;
    $("proofCount").textContent = `${N(m)}共有 ${all.length} 条订单记录。当前显示 ${view.length} 条，已平仓 ${n} 笔。选择股票查看信号日资料。`;
    const start = Math.min(pages.trades || 0, Math.max(0, Math.ceil(view.length / 8) - 1)) * 8;
    if (selected < start || selected >= start + 8 || !view[selected]) selected = start;
    paged("trades", ["信号日", "股票", "锁定分类", "单笔净收益"], view, (o, i) => {
      const row = [day(o.信号日), `<button data-row="${i}">${esc(o.信号日简称)}</button><small class="label">${esc(o.股票代码)}</small>`, esc(o.概念 || o.锁定行业), o.净收益率 == null ? esc(o.订单状态) : ret(o.净收益率)];
      row.active = i === selected;
      return row;
    }, 8);
    $("trades").querySelectorAll("[data-row]").forEach(b => b.onclick = () => {
      selected = +b.dataset.row;
      renderTrades()
    });
    const o = view[selected];
    if (!o) {
      $("detail").textContent = "没有匹配的交易";
      return
    }
    const spec = [
      ["信号日", day(o.信号日)],
      ["锁定分类", (o.概念 || o.锁定行业) + " " + (o.概念指数 || "")],
      ["价格波段", o.锁定波段 < 0 ? "无锁定波段" : "#" + o.锁定波段 + (o.确认日 ? " · " + day(o.确认日) + " 确认" : "")]
    ];
    if (o.概念) spec.push(["有效同伴", `${o.有效同伴数} 家，含 ${o.同伴简称}（${o.同伴样例}）`], ["业务依据", o.业务依据], ["分项或原文", o.主营分项或原文]);
    if (o.报告期) spec.push(["报告期", day(o.报告期)], ["最晚公告", day(o.最晚公告)], ["分项收入", num(o.相关分项收入元 / 1e8, 3) + " 亿元"], ["合并营收", num(o.合并收入元 / 1e8, 3) + " 亿元"], ["收入占比", pct(o.收入占比)], ["同概念名次", `${o.收入名次} / ${o.可比公司数} · ${o.龙头名次上限?"龙头取前 "+o.龙头名次上限+" 家":"可比数不足 5 家"}`]);
    if (o.总市值名次) spec.push(["总市值名次", `${o.总市值名次} · 阈值 ${o.市值名次上限}`]);
    spec.push(["买入", o.买入日 ? day(o.买入日) + " · " + fmt(o.买价) + " 元" : "—"], ["卖出信号", day(o.卖出信号)], ["卖出", o.卖出日 ? day(o.卖出日) + " · " + fmt(o.卖价) + " 元" : "—"], ["单笔净收益", signed(o.净收益率)]);
    $("detail").innerHTML = `<h3>${esc(o.信号日简称)}　${esc(o.股票代码)}</h3><small>${esc(o.订单状态)} · ${D.choices[q]}</small><dl>${spec.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` + (o.概念 ? `<details><summary>全部有效同群同概念同伴</summary><p>${esc(o.全部有效同群同概念同伴)}</p></details>` : "");
  }

  function renderRemoved() {
    const target = $("reason").value;
    const data = D.bridge.filter(o => !target || o.stage === target);
    paged("removed", ["信号日", "股票", "原分类", "财报版结果或首个未通过条件", "原单净收益"], data, o => [day(o.signal), esc(o.name), esc(o.theme), esc(o.stage === "已平仓" ? "同日同股平仓" : o.stage), ret(o.net)], 8)
  }

  function walkTable() {
    const hold = $("carry").value === "hold";
    const a = (hold ? D.carry : D.walk).filter(w => w.scenario === $("walkRisk").value && (w.source === w.mode || w.source === "fixed"));
    const other = D.carry.filter(w => w.scenario === "cross_joint_fin" && (w.source === w.mode || w.source === "fixed"));
    $("annualCross").innerHTML = other.length && $("walkRisk").value === "standard" ?
      '<h3>个股条件也逐年重选</h3><p class="sub">每年重选时，两边分别覆盖完整 6,561 套个股条件下的所有买卖组合。仅在历史原样下计算。</p>' +
      table(["分类","参数来源","每年空仓起","空仓起回撤","连续持仓","连续回撤","连续平仓","按 L1 停开后"], other.map(o => [tag(o.mode),o.source === "fixed" ? "原参数" : "逐年重选",r(o.reset),pct(o.reset_dd),r(o.equity),pct(o.dd),o.n,r(o.limited_equity)])) : "";
    $("pairedAll").innerHTML = D.pairedAll.length ?
      '<h3>个股条件也逐一配对</h3><p class="sub">两边的个股、买方、卖方编号完全相同。三项同时胜出要求收益更高、回撤不增、净胜率不低。</p>' +
      table(["分类","全部坐标","净收益更高","两边均 ≥ 80 笔","其中三项同时胜出","同时胜出比例","两边前段均 ≥ 40 笔","其中后段收益更高"],D.pairedAll.map(o => [tag(o.mode),num(o.count),pct(o.higher/o.count),num(o.both_80),num(o.stronger_both_80),pct(o.stronger_both_80/o.both_80),num(o.training_both),pct(o.later_higher/o.training_both)])) : "";
    a.sort((l, r) => C.indexOf(l.mode) - C.indexOf(r.mode) || String(l.source).localeCompare(r.source));
    $("walk").innerHTML = table(["分类", "参数来源", "2023", "2024", "2025", "2026 截止日", "四段累计", "最大回撤", "平仓"], a.map(w => [tag(w.mode), w.source === "fixed" ? "原参数" : "逐年重选", ...[2023, 2024, 2025, 2026].map(y => ret(w[y])), r(w.equity), pct(w.dd), w.n]));
  }

  function robustness() {
    const rows = D.robustness.filter(w => w.choice !== "full" && w.comparison === "retrained");
    $("robust").innerHTML = table(["分类", "选参方式", "比较区间", "组合", "胜出", "胜出率", "相对资产中位数"], rows.map(o => [tag(o.mode), D.choices[o.choice], o.choice === "train" ? "2025 至期末" : "2026 截止日", num(o.families), num(o.ahead), pct(o.fraction), fmt(o.ratio_median, 3) + " 倍"]));
    const z = D.multiple.filter(v => v.block === 20 && v.comparison === "retrained");
    $("robust").innerHTML += `<details><summary>同时比较许多策略会怎样</summary><p>对每个组合的相对日对数收益去均值。所有组共享日期，用 20 个交易日的循环区块抽样 4,095 次，每次跨组取最高值。比较真实最高相对资产倍数和重采样的极值分布。该检查仅覆盖已选代表，不能消除成分回填和策略库后选偏差。</p>` +
      table(["分类", "选参", "实际最高", "重采样最高值的 95% 分位", "达到实际最高的比例¹"], z.map(o => [tag(o.mode), D.choices[o.choice], fmt(o.best_ratio, 3), fmt(o.center_q95, 3), pct(o.exceed)])) +
      `<p>¹ 频数和样本量各加 1 后取比值。实际值按各分类的前期最优参数计算，相对基准为线上分类同组的前期最优参数。</p></details>`;
    walkTable();
  }

  function riskTable() {
    $("newrisk").innerHTML = table(["分类", "可用公告", "平仓", "净收益", "回撤", "L1 触发日", "停开后净收益"], D.risk.map(o => [tag(o.mode), o.scenario === "announced" ? "含当日" : "截至前日", o.n, r(o.equity), pct(o.dd), day(o.stop_day), r(o.limited_equity)]));
  }

  function selection() {
    robustness();
    const k = $("strategy").value,
      cross = D.stage === "cross",
      presets = D.tracks[k];
    $("searchTitle").textContent = cross ? "个股条件与买卖参数全交叉" : "固定个股筛选的买卖参数交叉";
    $("design").textContent = (cross ? "基础联动库每种分类都遍历 6,561 套个股条件，每套" : "基础联动库沿用线上八项个股条件，每种分类") + "交叉 112,616 个买方坐标和 3,250 个卖方坐标。" + tips[k];
    $("results").innerHTML = table(["分类", "全期净收益", "最大回撤", "平仓", "净胜率", "2022–24", "2025", "2026 截止日"], C.map(m => {
      const a = presets[m]?.metrics,
        b = a?.full;
      return b ? [tag(m), r(b.equity), pct(b.dd), b.n, pct(b.win), r(a.train.equity), r(a["2025"].equity), r(a["2026"].equity)] : [tag(m), "无达标组", "—", "—", "—", "—", "—", "—"]
    }));
    options("origin", named(Object.keys(presets)));
    const source = $("origin").value,
      p = presets[source].params;
    const ma = ["5 / 20 / 60", "3 / 10 / 30", "7 / 28 / 56"][p.ma],
      crossDay = [7, 5, 10][p.cross];
    const how = p.legacy ? "原始 " + A.gate[p.gate] : "附加 " + A.attached[p.gate];
    const price = p.legacy ? "信号和开盘涨幅按原始买点内置规则" : `信号涨幅 (${p.low}%, ${p.high}%]，次日或确认后开盘涨幅低于 ${p.gap}%`;
    const exit = [20, 21, 22].includes(p.sell) ? "固定持有期覆盖回撤、到期和保护选项" : `回撤 ${p.trail}%，含买入日满 ${p.hold} 日，情绪保护${p.protect?"开启":"关闭"}${p.tp?"，止盈 "+p.tp+"% 和止损 "+p.sl+"%":""}`;
    $("params").innerHTML = `<div class="matrix"><div><h3>买方 · ${N(source)}</h3><p>池 ${p.pool}　${A.pool[p.pool]}　/　${A.ranks[p.rank]}</p><p>买点 ${p.gate}　${esc(how)}</p><p>${price}</p><p>均线 ${ma}，上穿 ${crossDay} 日线，成交额为前 5 日均额的倍数 &gt; ${p.vol}，成交额 ≥ ${p.amt} 亿元</p><p>市值 ≤ ${p.cap} 亿元，尾盘 30 分钟涨幅 ≤ ${p.tail}%，情绪 ≥ ${p.sent}，涨停数 ≥ ${p.limit}</p></div><div><h3>卖方与坐标</h3><p>卖点 ${p.sell}　${A.sell[p.sell]}</p><p>${exit}</p><p class="sub">按个股、买方、卖方的编号复算</p><p>${p.stock_id}　/　${p.buy_id}　/　${p.sell_id}</p></div></div>`;
    const transfer = D.transfer.filter(o => o.source === source && o.choice === k && C.includes(o.mode));
    $("transfer").innerHTML = table(["同参数更换分类", "全期净收益", "最大回撤", "净胜率", "平仓", "2025 至期末", "2026 截止日"], transfer.map(o => [tag(o.mode), r(o.equity), pct(o.dd), pct(o.win), o.n, ret(o.later), ret(o.r26)]));
    const near = D.local.find(o => o.source === source && o.choice === k);
    $("sensitivity").textContent = near ? `对${N(source)}逐个改变一项数值参数到相邻档，共 ${near.n} 种，含个股条件。全期净收益中位数 ${signed(near.median-1)}，最差 ${signed(near.worst-1)}。其中 ${near.changed} 种改变了期末资产。` : "";
    $("paired").innerHTML = table(["与线上同坐标相比", "收益更高", "回撤更低", "胜率更高", "两边均 ≥80 笔", "其中三项更优¹", "后段收益更高²"], D.paired.map(o => [
      tag(o.mode), pct(o.higher / o.count), pct(o.lower_dd / o.count), pct(o.higher_win / o.count), num(o.both_80), pct(o.stronger_both_80 / o.both_80), pct(o.later_higher / o.training_both)
    ])) + `<p class="sub">¹ 收益更高，同时回撤与胜率不变差。² 只比较两边 2022–2024 年各至少 40 笔的参数，承接原持仓，后段从 2025 年开始。</p>`;
    $("totals").innerHTML = `<h2 class="gap">全期与线上原参数比较</h2>` + table(["分类", "名义参数坐标", "压缩后计算数", "超过原收益", "三项达标"], D.totals.map(o => [tag(o.mode), num(o.nominal), num(o.evaluated), num(o.better), num(o.dominant)]));
    $("countNote").textContent = "压缩后计算数按个股条件分组，对相同买入路径和卖出路径合并计算，极值和命中数再映射到原参数。不同坐标会触发相同订单，不能当成独立样本。三项达标要求平仓至少 80 笔。";
  }

  function funnel() {
    const m = $("funnelMode").value,
      rows = D.stages.filter(r => r.mode === m);
    $("funnel").innerHTML = table(["逐层通过", "本层减少", "保留记录", "交易日", "股票数"], rows.map(o => [
      `<span class="${m}">${esc(o.stage)}<span class="bar"><i style="width:${100*o.retained/rows[0].retained}%"></i></span></span>`, num(o.removed), num(o.retained), num(o.days), num(o.codes)
    ]));
  }

  function variants() {
    riskTable();
    const isfin = $("evidence").value === "fin",
      book = $("book").value;
    const v = D.variants.filter(o => o.book === book && (o.mode === "online" || o.mode.startsWith("joint_fin") === isfin));
    $("variants").innerHTML = table(["筛选条件", "平仓", "净收益", "最大回撤", "净胜率", "首次触发 L1", "按 L1 停开后"], v.map(o => [
      esc(N(o.mode)), o.n, r(o.equity), pct(o.dd), pct(o.win), day(o.stop_day), r(o.limited_equity)
    ]));
  }

  function renderTax() {
    const term = $("conceptQuery").value.trim().toLowerCase(),
      type = $("statusFilter").value;
    const rows = D.taxonomy.filter(o => (!type || o.action === type) && [o.name, o.code, o.why].join(" ").toLowerCase().includes(term));
    paged("taxonomy", ["原表名称", "指数代码", "处理", "成分数", "可匹配分项公司", "依据"], rows, o => [esc(o.name), esc(o.code), esc(o.action), num(o.members), num(o.covered), esc(o.why || "符合原池业务定义")], 10)
  }

  function execution() {
    const cost = D.cost + (+$("cost").value) * .003;
    const rows = D.execution.filter(o => Math.abs(o.cost - cost) < 1e-10),
      times = [...new Set(rows.map(o => o.time))];
    $("delay").innerHTML = table(["模拟成交时刻", ...C.map(m => tag(m) + " 净收益"), ...C.map(m => tag(m) + " 回撤")], times.map(t => {
      const z = C.map(m => rows.find(o => o.time === t && o.mode === m));
      return [t === "open" ? "开盘" : t.slice(0, 2) + ":" + t.slice(2), ...z.map(o => r(o.equity)), ...z.map(o => pct(o.dd))]
    }));
    const phase = $("liquidity").value,
      lim = D.capacity.filter(o => o.phase === phase);
    $("capacityHelp").textContent = (phase === "exact" ? "从 2025 年 1 月 16 日空仓启动，456 个交易日采用可查竞价股数。" : "从 2022 年 1 月 4 日空仓启动，前 736 日用 09:30 成交量的 25% 代替竞价股数。") + "按限价预留资金，100 股整手，采用项目分笔费用。未卖出的部分顺延。参与率为压力假设，无法验证真实排队成交。";
    $("cap").innerHTML = table(["分类", "参与率上限", "净收益", "最大回撤", "平仓", "买入部分成交", "卖出延迟天数"], lim.map(o => [tag(o.mode), o.part == null ? "不限量" : pct(o.part, 0), r(o.equity), pct(o.dd), o.n, o.partial, o.delayed]));
    const n = +$("block").value,
      b = D.boot.filter(o => o.baseline === "online" && o.block === n);
    $("boot").innerHTML = table(["分类", "区间", "历史倍数", "区间下限", "区间上限", "高于线上占比"], b.map(o => [tag(o.alternative), ({
      full: "全期",
      later: "2025 至期末",
      "2026": "2026 截止日"
    })[o.period], fmt(o.ratio, 3), fmt(o.low, 3), fmt(o.high, 3), pct(o.ahead)]));
  }

  /*EXTRAS*/
  function init() {
    initExtras();
    const main = D.stage === "cross";
    $("status").textContent = main ? "全维交叉 · 基础联动库" : "固定个股条件 · 买卖网格";
    for (const id of ["pick", "proofChoice"]) options(id, choices);
    options("strategy", choices.filter(([v]) => v !== "fixed"), "train");
    options("proofMode", named(C), "joint_fin");
    options("origin", named(C), "joint_fin");
    options("funnelMode", named(C), "joint_fin");
    const reasons = [...new Set(D.bridge.map(o => o.stage))];
    options("reason", [
      ["", "全部步骤"], ...reasons.map(v => [v, (v === "已平仓" ? "同日同股平仓" : v) + " · " + D.bridge.filter(o => o.stage === v).length + " 笔"])
    ]);
    document.querySelectorAll("[data-page]").forEach(b => b.onclick = () => tab(b.dataset.page));
    $("pick").onchange = () => overview();
    $("period").onchange = () => overview();
    $("log").onchange = () => overview(false);
    $("cursor").oninput = () => cursor(+$("cursor").value);
    $("plot").onpointermove = e => {
      if (!line) return;
      const x = e.clientX - $("plot").getBoundingClientRect().left;
      cursor(line.lo + (x - line.left) / (line.right - line.left) * (line.hi - line.lo));
    };
    $("plot").onpointerdown = $("plot").onpointermove;
    $("locate").onclick = () => {
      const q = Object.keys(D.tracks[$("pick").value]);
      openTrades(q.includes("joint_fin") ? "joint_fin" : q[0], +$("cursor").value)
    };
    for (const id of ["proofChoice", "proofMode"]) $(id).onchange = () => proofChange(true);
    $("query").oninput = () => proofChange(true);
    $("reason").onchange = () => {
      pages.removed = 0;
      renderRemoved()
    };
    for (const id of ["origin", "strategy"]) $(id).onchange = selection;
    for (const id of ["book", "evidence"]) $(id).onchange = variants;
    $("funnelMode").onchange = funnel;
    $("walkRisk").onchange = $("carry").onchange = walkTable;
    for (const id of ["conceptQuery", "statusFilter"]) $(id).oninput = () => {
      pages.taxonomy = 0;
      renderTax()
    };
    for (const id of ["cost", "liquidity", "block"]) $(id).onchange = execution;
    const links = {
      ...D.extraLinks,
      "concept_audit.csv": "概念清洗明细",
      "evidence_joint_fin.csv": "财报逐笔证据",
      "evidence_joint.csv": "文本逐笔证据",
      "joint_fin_account_bridge.csv": "线上逐笔去向",
      "fixed_paths.csv": "每日净值",
      "stop_fixed.csv": "三套角色库停机对照",
      "paired_by_strategy.csv": "同坐标配对",
      "role_totals.csv": "联动敏感性",
      "capacity.csv": "成交容量",
      "execution.csv": "成交延迟",
      ["evaluation/" + D.stage + "/parameters.csv"]: "最优参数坐标",
      ["evaluation/" + D.stage + "/transfer.csv"]: "参数分类互换",
      ["evaluation/" + D.stage + "/neighbors.csv"]: "单轴扰动"
    };
    Object.assign(links, {
      "risk_view/fixed.csv": "现行风险层回放",
      "walk/standard/summary.csv": "年度滚动",
      "walk/prior/summary.csv": "风险层滚动",
      ["stability/" + D.stage + "/family_comparison.csv"]: "策略族配对",
      ["stability/" + D.stage + "/block_max.csv"]: "多重比较"
    });
    if (main) Object.assign(links, {
      "cross_totals.csv": "交叉网格校验",
      "cross_best.csv": "交叉极值",
      "all_grid_totals.csv": "主网格分块",
      "extension_totals.csv": "额外对照",
      "by_strategy/joint_fin/rules.csv": "财报版策略对"
    });
    $("links").innerHTML = Object.entries(links).map(([href, text]) => `<a href="${href}" download>${text}</a>`).join("");
    tab("overview");
    let waiting;
    window.addEventListener("resize", () => {
      clearTimeout(waiting);
      waiting = setTimeout(() => {
        if (activeTab === "overview") overview(false)
      }, 100)
    });
  }
  init();
})();
