/* Polymarket Arena — Dashboard JS */

let equityChart = null;

// ── Category icons & colors ────────────────────────────
const CAT_META = {
  football:      { icon: '⚽', label: 'FOOTBALL',      color: '#22c55e' },
  basketball:    { icon: '🏀', label: 'BASKETBALL',    color: '#f97316' },
  f1:            { icon: '🏎️', label: 'FORMULA 1',     color: '#ef4444' },
  tennis:        { icon: '🎾', label: 'TENNIS',        color: '#eab308' },
  mma:           { icon: '🥊', label: 'MMA / UFC',     color: '#ef4444' },
  esports:       { icon: '🎮', label: 'ESPORTS',       color: '#a855f7' },
  baseball:      { icon: '⚾', label: 'BASEBALL',      color: '#3b82f6' },
  geopolitics:   { icon: '🌍', label: 'GEOPOLITICS',   color: '#ef4444' },
  crypto:        { icon: '₿',  label: 'CRYPTO',        color: '#f97316' },
  finance:       { icon: '📈', label: 'FINANCE',       color: '#06b6d4' },
  politics:      { icon: '🏛️', label: 'POLITICS',      color: '#3b82f6' },
  tech:          { icon: '💻', label: 'TECH',          color: '#06b6d4' },
  weather:       { icon: '⛅', label: 'WEATHER',       color: '#06b6d4' },
  entertainment: { icon: '🎬', label: 'ENTERTAINMENT', color: '#a855f7' },
  other:         { icon: '🔮', label: 'OTHER',         color: '#64748b' },
};

function getCatMeta(cat) {
  return CAT_META[cat] || CAT_META.other;
}

// ── Tab switching ──────────────────────────────────────
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
    if (btn.dataset.tab === 'scanner') loadMarkets();
    if (btn.dataset.tab === 'signals') loadSignals();
    if (btn.dataset.tab === 'missions') loadMissions();
  });
});

// ── Data Loading ───────────────────────────────────────
function loadAllData() {
  loadStats();
  loadEquity();
  loadCategoryCards();
  loadStratPerf();
  loadClosedPositions();
}

async function loadStats() {
  const d = await fetchJSON('/api/stats');
  // Header stats — show equity (cash + deployed), not just cash
  document.getElementById('hdr-balance').textContent = '$' + fmtNum(d.equity);
  document.getElementById('hdr-balance').className = 'value';
  const roiDisplay = d.total > 0 ? d.roi_settled : d.roi;
  document.getElementById('hdr-roi').textContent = roiDisplay.toFixed(1) + '%';
  document.getElementById('hdr-roi').className = 'value ' + (roiDisplay >= 0 ? 'positive' : 'negative');
  document.getElementById('hdr-wr').textContent = d.total > 0 ? d.win_rate.toFixed(1) + '%' : '--';
  document.getElementById('hdr-wr').className = 'value ' + (d.win_rate >= 50 ? 'positive' : '');

  // KPI row
  const pnlStr = d.settled_pnl >= 0 ? '+$' + fmtNum(d.settled_pnl) : '-$' + fmtNum(Math.abs(d.settled_pnl));
  document.getElementById('kpi-row').innerHTML = [
    kpi('Equity', '$' + fmtNum(d.equity), d.total > 0 ? pnlStr : null, d.settled_pnl >= 0),
    kpi('Deployed', '$' + fmtNum(d.deployed), d.open_positions + ' bets', null),
    kpi('Cash', '$' + fmtNum(d.balance), null, null),
    kpi('Settled P&L', d.total > 0 ? pnlStr : '--', d.total > 0 ? d.roi_settled.toFixed(1) + '% ROI' : null, d.settled_pnl >= 0),
    kpi('Win Rate', d.total > 0 ? d.win_rate.toFixed(1) + '%' : '--', d.total > 0 ? d.wins + 'W / ' + d.losses + 'L' : null, d.win_rate >= 50),
    kpi('Signals', d.signals_logged, d.markets_cached + ' markets', null),
  ].join('');
}

// ── Category Cards (the main visual feature) ───────────
async function loadCategoryCards() {
  const groups = await fetchJSON('/api/trades/grouped');
  const el = document.getElementById('category-grid');
  if (!groups.length) {
    el.innerHTML = '<div class="empty-state" style="grid-column:1/-1"><div class="icon">🔮</div>No bets yet — run the scanner to start</div>';
    return;
  }

  // OPEN only — closed positions live in the table below
  const openGroups = groups
    .map(g => ({...g, openTrades: g.trades.filter(t => t.status === 'open')}))
    .filter(g => g.openTrades.length > 0);

  if (!openGroups.length) {
    el.innerHTML = '<div class="empty-state" style="grid-column:1/-1"><div class="icon">🎯</div>No open positions</div>';
    return;
  }

  // Sort each category's bets by nearest end_date first, then most open trades first
  openGroups.forEach(g => g.openTrades.sort((a, b) => {
    const ea = a.market_end_date || '9999', eb = b.market_end_date || '9999';
    return ea.localeCompare(eb);
  }));
  openGroups.sort((a, b) => b.openTrades.length - a.openTrades.length);

  el.innerHTML = openGroups.map(g => {
    const m = getCatMeta(g.category);
    const openN = g.openTrades.length;
    const invested = g.openTrades.reduce((s, t) => s + (t.cost || 0), 0);

    const betsHtml = g.openTrades.slice(0, 5).map(t => {
      const dirCls = t.direction === 'BUY_YES' ? 'buy-yes' : 'buy-no';
      const dirLabel = t.direction === 'BUY_YES' ? 'YES' : 'NO';
      const qEsc = (t.question || '').replace(/"/g, '&quot;');
      return `<li class="cat-bet">` +
        `<span class="dir-badge ${dirCls}">${dirLabel}</span>` +
        `<span class="q" title="${qEsc}">${t.question}</span>` +
        `<span class="edge-pill">${pct(t.edge_at_entry)}</span>` +
        `<span class="ends-cell">${endsInCell(t.market_end_date, t.market_resolved, t.market_uma)}</span>` +
        `</li>`;
    }).join('');

    const moreHtml = openN > 5 ? `<li class="cat-bet" style="justify-content:center;color:var(--text-dim)">+${openN - 5} more open</li>` : '';

    return `<div class="cat-card">` +
      `<div class="cat-card-head">` +
        `<div class="cat-icon ${g.category}">${m.icon}</div>` +
        `<div><div class="cat-title">${m.label}</div>` +
        `<div class="cat-subtitle">${openN} open · $${invested.toFixed(0)} at risk</div></div>` +
        `<div class="cat-stats">` +
          `<div class="cat-stat"><div class="label">Open</div><div class="value" style="color:var(--blue)">${openN}</div></div>` +
          `<div class="cat-stat"><div class="label">W</div><div class="value" style="color:var(--green)">${g.won}</div></div>` +
          `<div class="cat-stat"><div class="label">L</div><div class="value" style="color:var(--red)">${g.lost}</div></div>` +
        `</div>` +
      `</div>` +
      `<ul class="cat-bets">${betsHtml}${moreHtml}</ul>` +
    `</div>`;
  }).join('');
}

async function loadEquity() {
  const data = await fetchJSON('/api/equity?limit=500');
  document.getElementById('equity-count').textContent = data.length + ' points';
  if (!data.length) {
    document.getElementById('equity-chart').parentElement.innerHTML =
      '<div class="empty-state"><div class="icon">📈</div>No equity data yet</div>';
    return;
  }
  renderEquityChart(data);
}

async function loadStratPerf() {
  const data = await fetchJSON('/api/strategy_perf');
  const el = document.getElementById('strat-perf');
  if (!data.length) { el.innerHTML = '<div class="empty-state">No settled trades yet</div>'; return; }
  el.innerHTML = '<table class="data-table"><thead><tr>' +
    '<th>Strategy</th><th>Trades</th><th>Wins</th><th>WR%</th><th>P&L</th><th>Avg Edge</th>' +
    '</tr></thead><tbody>' +
    data.map(s =>
      `<tr><td><span class="strat-badge ${s.strategy}">${s.strategy}</span></td>` +
      `<td>${s.trades}</td><td>${s.wins}</td>` +
      `<td>${s.win_rate}%</td>` +
      `<td class="pnl ${s.total_pnl >= 0 ? 'positive' : 'negative'}">${s.total_pnl >= 0 ? '+' : ''}$${s.total_pnl.toFixed(2)}</td>` +
      `<td>${(s.avg_edge * 100).toFixed(1)}%</td></tr>`
    ).join('') + '</tbody></table>';
}

async function loadClosedPositions() {
  const [won, lost] = await Promise.all([
    fetchJSON('/api/trades?status=won'),
    fetchJSON('/api/trades?status=lost'),
  ]);
  const data = [...won, ...lost].sort((a, b) =>
    (b.exit_ts || '').localeCompare(a.exit_ts || '')
  );
  const el = document.getElementById('open-positions');
  document.getElementById('open-count').textContent = data.length;
  if (!data.length) { el.innerHTML = '<div class="empty-state"><div class="icon">🏁</div>No closed positions yet</div>'; return; }
  el.innerHTML = '<table class="data-table"><thead><tr>' +
    '<th>Market</th><th>Dir</th><th>Strategy</th><th>Entry</th><th>Edge</th><th>Cost</th><th>Result</th><th>P&L</th><th>Closed</th>' +
    '</tr></thead><tbody>' +
    data.map(t => {
      const wonCls = t.status === 'won' ? 'positive' : 'negative';
      const resIcon = t.status === 'won' ? '✅' : '❌';
      const pnlSign = (t.pnl || 0) >= 0 ? '+' : '';
      return `<tr><td title="${t.question}">${truncate(t.question, 45)}</td>` +
        `<td><span class="dir-badge ${t.direction === 'BUY_YES' ? 'buy-yes' : 'buy-no'}">${t.direction}</span></td>` +
        `<td><span class="strat-badge ${t.strategy}">${t.strategy}</span></td>` +
        `<td>${pct(t.entry_price)}</td>` +
        `<td>${pct(t.edge_at_entry)}</td>` +
        `<td>$${(t.cost || 0).toFixed(2)}</td>` +
        `<td>${resIcon} ${t.resolution || '--'}</td>` +
        `<td class="pnl ${wonCls}">${pnlSign}$${(t.pnl || 0).toFixed(2)}</td>` +
        `<td>${timeAgo(t.exit_ts)}</td></tr>`;
    }).join('') + '</tbody></table>';
}

async function loadMarkets() {
  const data = await fetchJSON('/api/markets?limit=100');
  const el = document.getElementById('market-table');
  document.getElementById('market-count').textContent = data.length;
  el.innerHTML = '<table class="data-table"><thead><tr>' +
    '<th></th><th>Market</th><th>Cat</th><th>YES</th><th>NO</th><th>Vol 24h</th><th>Liquidity</th><th>Spread</th><th>End</th>' +
    '</tr></thead><tbody>' +
    data.map(m => {
      const cm = getCatMeta(m.category);
      const yp = m.last_yes_price || 0;
      const np = m.last_no_price || 0;
      return `<tr><td style="font-size:18px">${cm.icon}</td>` +
        `<td title="${m.question}">${truncate(m.question, 55)}</td>` +
        `<td><span style="color:${cm.color};font-size:10px;font-weight:600">${cm.label}</span></td>` +
        `<td>${pct(yp)}</td><td>${pct(np)}</td>` +
        `<td>$${fmtNum(m.volume_24h)}</td>` +
        `<td>$${fmtNum(m.liquidity)}</td>` +
        `<td>${m.spread != null ? m.spread.toFixed(3) : '--'}</td>` +
        `<td>${m.end_date || ''}</td></tr>`;
    }).join('') + '</tbody></table>';
}

async function loadSignals() {
  const bd = await fetchJSON('/api/signals/breakdown');
  const fbEl = document.getElementById('filter-breakdown');
  const total = Object.values(bd.by_action).reduce((a, b) => a + b, 0);
  fbEl.innerHTML = Object.entries(bd.by_action).map(([action, cnt]) => {
    const pctVal = total ? (cnt / total * 100).toFixed(1) : 0;
    const dotCls = action === 'BET_PLACED' ? 'bet' : action === 'FILTERED' ? 'filtered' : 'none';
    return `<div class="stat-box"><div class="label"><span class="action-dot ${dotCls}"></span>${action}</div>` +
      `<div class="value">${cnt} <span style="font-size:10px;color:var(--text-dim)">(${pctVal}%)</span></div></div>`;
  }).join('');

  const stratSel = document.getElementById('sig-filter-strategy');
  const strats = [...new Set(bd.by_strategy.map(s => s.strategy))];
  if (stratSel.options.length <= 1) {
    strats.forEach(s => { const o = document.createElement('option'); o.value = s; o.textContent = s; stratSel.appendChild(o); });
  }
  await loadSignalTable();
}

async function loadSignalTable() {
  const strat = document.getElementById('sig-filter-strategy').value;
  const action = document.getElementById('sig-filter-action').value;
  let url = '/api/signals?limit=200';
  if (strat) url += '&strategy=' + strat;
  if (action) url += '&action=' + action;
  const data = await fetchJSON(url);
  const el = document.getElementById('signal-table');
  document.getElementById('sig-count').textContent = data.length + ' signals';
  el.innerHTML = '<table class="data-table"><thead><tr>' +
    '<th>Time</th><th>Market</th><th>Strategy</th><th>Signal</th><th>Edge</th><th>Action</th><th>Reject</th><th>YES</th><th>Vol 24h</th>' +
    '</tr></thead><tbody>' +
    data.map(s => {
      const dotCls = s.action === 'BET_PLACED' ? 'bet' : s.action === 'FILTERED' ? 'filtered' : 'none';
      return `<tr><td>${shortTime(s.ts)}</td>` +
        `<td title="${s.question}">${truncate(s.question, 35)}</td>` +
        `<td><span class="strat-badge ${s.strategy}">${s.strategy}</span></td>` +
        `<td>${s.raw_signal !== 'NONE' ? `<span class="dir-badge ${s.raw_signal === 'BUY_YES' ? 'buy-yes' : 'buy-no'}">${s.raw_signal}</span>` : '<span style="color:var(--text-dim)">--</span>'}</td>` +
        `<td>${s.edge != null ? pct(s.edge) : '--'}</td>` +
        `<td><span class="action-dot ${dotCls}"></span>${s.action || ''}</td>` +
        `<td style="font-size:10px;color:var(--text-dim)">${s.reject_reason ? s.reject_reason.split(' (')[0] : ''}</td>` +
        `<td>${s.yes_price != null ? pct(s.yes_price) : '--'}</td>` +
        `<td>${s.volume_24h != null ? '$' + fmtNum(s.volume_24h) : '--'}</td></tr>`;
    }).join('') + '</tbody></table>';
}

document.getElementById('sig-filter-strategy').addEventListener('change', loadSignalTable);
document.getElementById('sig-filter-action').addEventListener('change', loadSignalTable);

// ── MISSIONS tab ───────────────────────────────────────
const DIFF_META = {
  easy:   { color: '#22c55e', label: 'EASY' },
  medium: { color: '#eab308', label: 'MED' },
  hard:   { color: '#ef4444', label: 'HARD' },
};

async function loadMissions() {
  const data = await fetchJSON('/api/missions');
  if (!data || !data.meta) return;
  const m = data.meta;

  // Header strip: XP / Level / Streak / Mission count
  document.getElementById('mission-meta').innerHTML = [
    kpi('Level', m.level + ' · ' + (m.level_name || '--'), m.total_xp + ' XP', m.total_xp > 0),
    kpi('Streak', (m.current_streak || 0) + ' day' + (m.current_streak === 1 ? '' : 's'),
        'longest ' + (m.longest_streak || 0), m.current_streak > 0),
    kpi('Missions', m.mission_count || 0, m.last_mission_date || 'ยังไม่ได้เริ่ม', null),
    kpi('Total XP', m.total_xp || 0, 'next: ' + nextLevelXP(m.total_xp), null),
  ].join('');

  // List of missions
  const missions = data.missions || [];
  document.getElementById('mission-count').textContent = missions.length;
  const listEl = document.getElementById('mission-list');
  if (!missions.length) {
    listEl.innerHTML = '<div class="empty-state"><div class="icon">📋</div>' +
      'ยังไม่มี mission<br><br>ดับเบิ้ลคลิก <code>run_mission.bat</code> เพื่อปลุก Research Agent</div>';
    return;
  }

  listEl.innerHTML = missions.map(mi => {
    const dm = DIFF_META[mi.difficulty] || DIFF_META.medium;
    const statusIcon = mi.status === 'completed' ? '✅' : mi.status === 'failed' ? '❌' : '⏳';
    const tags = (mi.tags || []).slice(0, 3).map(t => `<span class="mission-tag">${t}</span>`).join('');
    return `<div class="mission-item" data-mid="${mi.mission_id}">` +
      `<div class="mission-row1">` +
        `<span class="mission-status">${statusIcon}</span>` +
        `<span class="mission-title">${mi.title || mi.mission_id}</span>` +
        `<span class="mission-xp" style="color:${dm.color}">+${mi.xp_reward} XP</span>` +
      `</div>` +
      `<div class="mission-row2">` +
        `<span class="mission-date">${mi.date || ''}</span>` +
        `<span class="diff-badge" style="background:${dm.color}22;color:${dm.color}">${dm.label}</span>` +
        tags +
      `</div>` +
      (mi.insight ? `<div class="mission-insight">${mi.insight}</div>` : '') +
    `</div>`;
  }).join('');

  // Click → load detail
  document.querySelectorAll('.mission-item').forEach(el => {
    el.addEventListener('click', () => {
      document.querySelectorAll('.mission-item').forEach(e => e.classList.remove('active'));
      el.classList.add('active');
      loadMissionDetail(el.dataset.mid);
    });
  });

  // Auto-select first mission
  const firstItem = document.querySelector('.mission-item');
  if (firstItem) {
    firstItem.classList.add('active');
    loadMissionDetail(firstItem.dataset.mid);
  }
}

async function loadMissionDetail(missionId) {
  const el = document.getElementById('mission-detail');
  const titleEl = document.getElementById('mission-detail-title');
  el.innerHTML = '<div class="empty-state">กำลังโหลด...</div>';
  const data = await fetchJSON('/api/missions/' + encodeURIComponent(missionId));
  if (!data || !data.markdown) {
    titleEl.textContent = missionId;
    el.innerHTML = '<div class="empty-state"><div class="icon">📄</div>' +
      'ยังไม่มีไฟล์รายงาน .md สำหรับ mission นี้</div>';
    return;
  }
  titleEl.textContent = missionId;
  // Render markdown safely
  const html = (typeof marked !== 'undefined')
    ? marked.parse(data.markdown, { breaks: true, gfm: true })
    : ('<pre>' + data.markdown.replace(/</g, '&lt;') + '</pre>');
  el.innerHTML = html;
}

function nextLevelXP(totalXp) {
  const thresholds = [0, 150, 400, 800, 1500];
  for (const t of thresholds) {
    if (totalXp < t) return (t - totalXp) + ' XP';
  }
  return 'maxed';
}

// ── Equity Chart ───────────────────────────────────────
function renderEquityChart(data) {
  const ctx = document.getElementById('equity-chart');
  if (!ctx) return;
  const labels = data.map(d => {
    const dt = new Date(d.ts);
    return (dt.getMonth() + 1) + '/' + dt.getDate() + ' ' + dt.getHours() + ':' + String(dt.getMinutes()).padStart(2, '0');
  });
  const values = data.map(d => d.equity || d.balance);
  if (equityChart) equityChart.destroy();
  equityChart = new Chart(ctx, {
    type: 'line',
    data: { labels, datasets: [{
      data: values,
      borderColor: '#06b6d4',
      backgroundColor: 'rgba(6,182,212,0.08)',
      borderWidth: 2, fill: true, tension: 0.3,
      pointRadius: 0, pointHoverRadius: 4,
    }]},
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#1a2332', titleColor: '#e2e8f0', bodyColor: '#e2e8f0',
          borderColor: '#1e2d3d', borderWidth: 1,
          callbacks: { label: ctx => '$' + ctx.parsed.y.toFixed(2) }
        }
      },
      scales: {
        x: { ticks: { color: '#64748b', font: { size: 9 }, maxTicksLimit: 10 }, grid: { display: false } },
        y: { ticks: { color: '#64748b', font: { size: 9 }, callback: v => '$' + v }, grid: { color: 'rgba(255,255,255,0.04)' } }
      }
    }
  });
}

// ── Helpers ─────────────────────────────────────────────
async function fetchJSON(url) {
  try { const res = await fetch(url); return await res.json(); }
  catch (e) { console.error('Fetch error:', url, e); return []; }
}
function fmtNum(n) {
  if (n == null) return '--'; n = Number(n);
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return n.toFixed(n % 1 === 0 ? 0 : 2);
}
function pct(v) { if (v == null) return '--'; return (Number(v) * 100).toFixed(1) + '%'; }
function truncate(s, n) { if (!s) return ''; return s.length > n ? s.slice(0, n) + '...' : s; }
function shortTime(iso) { if (!iso) return '--'; return iso.slice(5, 16).replace('T', ' '); }
function timeAgo(iso) {
  if (!iso) return '--';
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return Math.floor(diff) + 's';
  if (diff < 3600) return Math.floor(diff / 60) + 'm';
  if (diff < 86400) return Math.floor(diff / 3600) + 'h';
  return Math.floor(diff / 86400) + 'd';
}
// Days until a YYYY-MM-DD market end_date, rendered with color hint.
// For trades whose end_date has passed but Polymarket hasn't settled, use
// the UMA Optimistic Oracle status as the label (pending / disputed / stuck)
// — these positions aren't closed, they're awaiting on-chain resolution.
function endsInCell(endDate, resolved, uma) {
  if (!endDate) return '<span style="color:var(--text-dim)">—</span>';
  const today = new Date(); today.setHours(0,0,0,0);
  const end = new Date(endDate + 'T00:00:00');
  if (isNaN(end.getTime())) return '<span style="color:var(--text-dim)">—</span>';
  const days = Math.round((end - today) / 86400000);
  if (days < 0) {
    let label, color;
    const u = (uma || '').toLowerCase();
    if (u === 'disputed')      { label = 'disputed'; color = 'var(--red)'; }
    else if (u === 'proposed') { label = 'pending';  color = 'var(--orange,#f97316)'; }
    else if (resolved)         { label = 'settling'; color = 'var(--orange,#f97316)'; }
    else                       { label = 'awaiting'; color = 'var(--red)'; }
    return `<span style="color:${color};font-weight:600" title="end_date ${endDate} · uma=${uma||'none'} · ${Math.abs(days)}d past">${label}</span>`;
  }
  if (days === 0) return `<span style="color:var(--orange,#f97316);font-weight:600" title="ends today ${endDate}">today</span>`;
  const col = days <= 3 ? 'var(--orange,#f97316)' : days <= 7 ? 'var(--yellow,#eab308)' : 'var(--text)';
  return `<span style="color:${col}" title="ends ${endDate}">${days}d</span>`;
}
function kpi(label, value, delta, positive) {
  const valCls = positive === true ? 'positive' : positive === false ? 'negative' : '';
  const deltaCls = delta ? (delta.startsWith('+') ? 'positive' : 'negative') : '';
  return `<div class="kpi-box"><div class="label">${label}</div>` +
    `<div class="value ${valCls}">${value}</div>` +
    (delta ? `<div class="delta ${deltaCls}">${delta}</div>` : '') + `</div>`;
}

// ── Init ───────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  loadAllData();
  setInterval(loadAllData, 60000);
});
