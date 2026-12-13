// 全项目看板的实盘追踪页。只读 DB.live，不联网、不下单。
function livePage(){
  var L = DB.live || {days:[],fills:[],positions:[],role:{}};
  var R = L.role || {};
  var days = L.days || [];
  var fills = L.fills || [];
  var positions = L.positions || [];
  var rows = days.map(function(d){
    return '<tr><td>' + esc(d.date) + '</td><td>' + esc(d.profile || '—') + '</td><td>' + esc(d.market || '—') + '</td>' +
      '<td class="num">' + esc(d.n_candidates == null ? '—' : d.n_candidates) + '</td>' +
      '<td class="num">' + esc(d.n_recommend == null ? '—' : d.n_recommend) + '</td>' +
      '<td>' + esc(d.plan_mode || '—') + ' ' + esc(d.buy_code || '') + '</td><td>' + esc(d.sha256 || '—') + '</td></tr>';
  }).join('');
  var fillRows = fills.map(function(f){
    return '<tr><td>' + esc(f.ts) + '</td><td>' + esc(f.side) + '</td><td>' + esc(f.date) + '</td>' +
      '<td>' + esc(f.code) + '</td><td>' + esc(f.name) + '</td><td class="num">' + esc(f.price) + '</td>' +
      '<td class="num">' + esc(f.shares) + '</td><td>' + esc(f.note || f.reason || '') + '</td></tr>';
  }).join('') || '<tr><td colspan="8" class="muted">暂无登记成交</td></tr>';
  var pos = positions.length ? positions.map(function(x){
    return '<tr><td>' + esc(x.code) + '</td><td>' + esc(x.name || '') + '</td><td class="num">' + esc(x.shares || '') + '</td><td class="num">' + esc(x.entry || '') + '</td></tr>';
  }).join('') : '<tr><td colspan="4" class="muted">登记空仓（仅据持仓视图，不代表券商余额）</td></tr>';
  $("#workspace").innerHTML =
    '<div class="top landing"><div><div class="eyebrow">P01 实盘追踪 · 只读本机数据</div><h1>实盘追踪</h1>' +
    '<p class="muted">旧 p01_net 样本与新角色单仓分开；缺少流水不等于空仓。页面不联网、不下单、不发消息。</p></div>' +
    '<div class="row">' + link('docs/STATUS.md','当前状态') + link('docs/P01_ROLES_HARNESS.md','任务正文') + '</div></div>' +
    '<div class="home-grid">' +
    '<section class="card home-card"><div class="top"><h2>' + esc(R.profile || 'p01_peer_12_4_19') + '</h2><span class="pill">当前档案</span></div>' +
    '<div class="metrics"><div><b>' + esc(R.waves || 0) + '</b><small>行情段</small></div><div><b>' + esc(R.history || 0) + '</b><small>历史段</small></div>' +
    '<div><b>' + esc(R.roles || 0) + '</b><small>角色记录</small></div></div><p class="muted">指纹 ' + esc(R.sha || '') + ' · 自 ' + date(R.effective || '20261214') + ' 收盘起</p></section>' +
    '<section class="card home-card"><div class="top"><h2>登记成交</h2><span class="pill">' + fills.length + ' 笔</span></div>' +
    '<div class="metrics"><div><b>' + fmt(fills.filter(function(f){return f.side === 'buy'}).length) + '</b><small>买入</small></div>' +
    '<div><b>' + fmt(fills.filter(function(f){return f.side === 'sell'}).length) + '</b><small>卖出</small></div><div><b>' + positions.length + '</b><small>持仓</small></div></div>' +
    '<p class="muted">以流水和券商回报复核；本页不把纸面当成交。</p></section></div>' +
    '<section class="card panel"><div class="top"><h2>历史信号快照</h2><span class="pill">' + days.length + ' 日</span></div>' +
    '<div class="scroll"><table><thead><tr><th>日期</th><th>档案</th><th>市场</th><th>候选</th><th>推荐</th><th>计划</th><th>指纹</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
    '<p class="muted">12月14日 09:00 首晨只报切换；第一份新计划来自12月14日收盘。</p></section>' +
    '<section class="card panel"><div class="top"><h2>已登记成交</h2></div><div class="scroll"><table>' +
    '<thead><tr><th>时间</th><th>方向</th><th>日期</th><th>代码</th><th>名称</th><th>价格</th><th>股数</th><th>备注</th></tr></thead><tbody>' + fillRows + '</tbody></table></div></section>' +
    '<section class="card panel"><div class="top"><h2>当前持仓</h2></div><div class="scroll"><table>' +
    '<thead><tr><th>代码</th><th>名称</th><th>股数</th><th>买入价</th></tr></thead><tbody>' + pos + '</tbody></table></div></section>' +
    '<div class="note">完整角色数据和历史在 P01 工作簿「角色库」「角色历史」；本页是只读追踪，不是交易指令。</div>';
}
