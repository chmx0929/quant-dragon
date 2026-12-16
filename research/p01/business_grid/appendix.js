  const axes = {
    share: ["mainShare", "主营分项", {
      s10: "占比 ≥ 10%", s20: "占比 ≥ 20%", s30: "占比 ≥ 30%", s50: "占比 ≥ 50%",
      largest10: "最大单项且占比 ≥ 10%", s05: "占比 ≥ 5%"
    }, "最大单项在对应的产品表或行业表内判定。已去掉“产品”“行业”总数，其他业务等真实分项仍参与比较。"],
    lead: ["leadRank", "收入领先", {
      top10: "前 10% · 至多 3 家", top1: "仅第 1 名", deep: "前 5% · 至多 2 家", none: "不设例外"
    }, "按当时已披露的同概念对应业务收入排名。前 10% 至少需要 5 家，第 1 名至少 10 家，前 5% 至少 20 家。人数向上取整。被选中不等于有全行业份额的证据。"],
    peer: ["peerCount", "同伴", {
      p1: "至少 1 名", p2: "至少 2 名", p4: "至少 4 名", both: "至少 1 名也通过业务门"
    }, "先排除候选股自身。只计同波段、同一业务概念、可用的同伴。双方核验时，同伴也要按当前选定的主营或排名标准通过。强弱和退出仍按原波段计算。"],
    price: ["trendType", "量价条件", {
      replace: "基础量价", strict: "每日多头并查量", bull: "只查多头和低点", fast: "短窗口", slow: "长窗口"
    }, "多头看前 7、28、56 日均线。短窗口改为 5、20、40 日，强度看 3 日。长窗口改为 10、40、80 日，强度看 10 日。所有组合都要求同一概念价格有足够成员，个股自概念低点以来涨幅非负。"]
  };
  const sourceName = key => key === "joint_fused" ? "财报＋原文补证" : N(key);
  const suiteTips = {
    historical: "251,720 个买方与 12,323 个旧日线卖方交叉。六条常规卖点独立开关，另测止损、止盈、期限、支撑和阻力。无期限的持仓可跨年。",
    technical: "从日线宽表重建 18 类、7,186 套买入形态，再与 6,160 个附加入场坐标和 3,250 个卖方交叉。包括缩量、上穿、回踩、前高突破和旧七维参数。",
    internal: "展开触发策略实际读取的内置参数。251,720 个买方与 362,255 个卖方交叉，包含支持阈值、开盘限制、回踩、均线、趋势、保护和延长持有。"
  };

  function showRecent() {
    const a = D.recent;
    const sum = key => a.reduce((x, y) => x + y[key], 0);
    $("recentNote").textContent = day(a[0].day) + " 至 " + day(a.at(-1).day) + "，" + a.length +
      " 个交易日。线上候选 " + sum("online") + " 条，财报版 " + sum("passed") +
      " 条。此表按当时已有凭证的成员名单重做排名。超出主样本的日期只查信号，不并入收益。";
    paged("recentDays", ["交易日", "成分快照", "双门", "原候选", "个股", "概念", "同群", "有分项", "业务合格", "量价", "最终"],
      [...a].reverse(), o => [day(o.day), day(o.members), o.gate ? "通过" : "未过", o.online, o.stock, o.theme, o.linked, o.disclosed, o.qualified, o.price, o.passed], 7);
  }

  function criteria() {
    const which = $("criteriaChoice").value, fixed = which === "fixed";
    const field = $("changingAxis").value;
    const pick = Object.fromEntries(Object.entries(axes).map(([key, [id]]) => [key, $(id).value]));
    const source = fixed ? D.proofAxes : D.proofChoice.filter(o => o.choice === which);
    const pos = source.filter(o => o.equity > 1).length;
    const same = source.filter(o => Object.keys(axes).every(k => k === field || o[k] === pick[k]));
    const active = same.find(o => o[field] === pick[field]);
    const title = Object.entries(axes).map(([k, [, , names]]) => names[pick[k]]).join("　·　");
    $("criteriaNote").textContent = "共 480 套定义，" + source.length + " 套有符合该条件的结果，其中 " + pos +
      " 套全期盈利。相同的交易路径可对应多套定义。" + tips[which] +
      (fixed ? "" : " 这里固定线上个股门槛，每个口径分别搜索 366,002,000 个买卖组合。");
    $("chosenCriteria").textContent = title + (active && !fixed ? "　·　买方 " + active.buy_id + " / 卖方 " + active.sell_id : "");
    const head = ["口径", "全期净收益", "最大回撤", "平仓", "净胜率", "2025 年起", "2026 年起", "停开后净收益"];
    const cells = (name, o) => o ? [name, r(o.equity), pct(o.dd), num(o.n), pct(o.win), ret(o.later), ret(o.r26), r(o.limited_equity)] :
      [name, "无达标组", "—", "—", "—", "—", "—", "—"];
    const base = D.tracks.fixed.online;
    const basis = D.variants.find(o => o.book === "base" && o.mode === "online");
    const ref = {...basis, later: base.metrics.later.equity - 1, r26: base.metrics["2026"].equity - 1};
    $("basis").innerHTML = table(head, [cells("线上原参数", ref), cells("所选口径", active)]);
    $("changeOne").innerHTML = table([axes[field][1], ...head.slice(1), fixed ? "仅靠排名平仓" : "买方 / 卖方"],
      Object.entries(axes[field][2]).map(([key, label]) => {
        const o = same.find(q => q[field] === key);
        const row = [...cells(esc(label), o), o ? fixed ? o.leaders : o.buy_id + " / " + o.sell_id : "—"];
        row.active = key === pick[field];
        return row;
      }));
    $("criteriaExplain").textContent = axes[field][3];
    $("supplement").innerHTML = table(["搜索范围", "选择方式", "全期净收益", "回撤", "平仓", "财报主营", "收入领先", "原文补证", "2025 年起", "2026 年起", "停开后"],
      D.fused.map(o => [o.choice === "fixed" ? "原参数" : o.expanded ? "含个股条件" : "固定个股条件",
        D.choices[o.choice], r(o.equity), pct(o.dd), o.n, o.财报主营, o.分项收入领先, o.主营原文补证, ret(o.equity/o.train-1), ret(o.equity/o.screen-1), r(o.limited_equity)]));
    showRecent();
  }

  function describeRule(key, p) {
    const trigger = p.legacy === 1 ? A.gate[p.gate] : A.attached[p.gate] || A.gate[p.gate];
    const base = "池 " + p.pool + " " + A.pool[p.pool] + "，买点 " + p.gate + " " + trigger + "，排序 " + A.ranks[p.rank];
    const buy = key === "technical" ? D.formNames[p.form] + "，形态编号 " + p.form_id + "，附加入场编号 " + p.entry_id :
      p.legacy === 1 ? "按原生买点执行价格限制" : "涨幅大于 " + p.low + "% 且不超过 " + p.high + "%，开盘限制 " + p.gap + "%";
    const exit = key === "historical" ? p.family + "，常规开关 " + p.rules + "，止盈 " + p.tp + "%，止损 " + p.sl + "%，回撤 " + p.trail +
      "%，买入后另过 " + p.elapsed + " 个交易日到期。此处 0 表示未启用该项。" :
      "卖点 " + p.sell + " " + A.sell[p.sell] + "，回撤档 " + p.trail + "%，持有档 " + p.hold + " 日，保护编号 " + p.protect;
    return '<div class="matrix"><div><h3>买方 ' + p.buy_id + '</h3><p>' + esc(base) + '</p><p>' + esc(buy) +
      '</p></div><div><h3>卖方 ' + p.sell_id + '</h3><p>' + esc(exit) + '</p><p class="sub">完整坐标及实际启用条件见专项参数文件。</p></div></div>';
  }

  function suite() {
    const name = $("suiteType").value, a = D.suite[name];
    const seen = new Set(a.data.map(o => o.choice));
    options("suiteChoice", Object.entries(D.choices).filter(([key]) => seen.has(key)), $("suiteChoice").value || "train");
    const which = $("suiteChoice").value, d = a.data.filter(o => o.choice === which);
    const own = d.filter(o => o.source === o.target);
    options("suiteSource", own.map(o => [o.source, sourceName(o.source)]), $("suiteSource").value || "joint_fin");
    const source = $("suiteSource").value;
    $("suiteCaption").textContent = suiteTips[name] + " " + tips[which];
    $("suiteResults").innerHTML = table(["分类", "全期净收益", "回撤", "平仓", "净胜率", "2025 年起", "2026 年起", "最长持仓交易日", "停止新增", "停开后"],
      own.map(o => [esc(sourceName(o.source)), r(o.equity), pct(o.dd), o.n, pct(o.win), r(o.later_equity),
        r(o["2026_equity"]), o.max_days, day(o.stop_day), r(o.limited_equity)]));
    const param = a.parameters.find(o => o.mode === source && o.choice === which);
    $("suiteSpec").innerHTML = describeRule(name, param);
    $("suiteTransfer").innerHTML = table(["应用到", "全期净收益", "去最佳三笔", "成本加 30 基点", "回撤", "在场比例", "2025 空仓起", "2026 空仓起", "停开后 2025 年起"],
      d.filter(o => o.source === source).map(o => [esc(sourceName(o.target)), r(o.equity), ret(o.drop3), ret(o.cost_plus_30bp),
        pct(o.dd), pct(o.exposure), ret(o.restart_later), ret(o.restart_2026), ret(o.limited_later)]));
  }

  function initExtras() {
    options("criteriaChoice", Object.entries(D.choices).filter(([k]) => k === "fixed" || D.proofChoice.some(o => o.choice === k)));
    options("changingAxis", Object.entries(axes).map(([k, [, name]]) => [k,name]));
    for (const [id, , names] of Object.values(axes)) {
      options(id, Object.entries(names));
      $(id).onchange = criteria;
    }
    $("criteriaChoice").onchange = $("changingAxis").onchange = criteria;
    $("criteriaReset").onclick = () => {
      for (const [id] of Object.values(axes)) $(id).selectedIndex = 0;
      $("criteriaChoice").value = "fixed";
      $("changingAxis").value = "share";
      criteria();
    };
    options("suiteType", Object.entries(D.suite).map(([k,q]) => [k,q.title]));
    for (const id of ["suiteType","suiteSource","suiteChoice"]) $(id).onchange = suite;
  }
