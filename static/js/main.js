/* StockFlow — behavior for charts, responsive sidebar, and accessible controls */
document.addEventListener('DOMContentLoaded', () => {
  const iconRefresh = () => { if (window.lucide?.createIcons) window.lucide.createIcons(); };
  iconRefresh();
  // Lucide script is loaded deferred, but continue working without the CDN.
  window.addEventListener('load', iconRefresh);
  const html = document.documentElement;
  const themeSwitch = document.querySelector('#themeSwitch');
  try { if (localStorage.getItem('stockflow-theme') === 'dark') html.classList.add('dark'); } catch (_) {}
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  themeSwitch?.addEventListener('click', () => {
    if (!reduceMotion) { themeSwitch.classList.remove('spinning'); void themeSwitch.offsetWidth; themeSwitch.classList.add('spinning'); }
    html.classList.toggle('dark');
    try { localStorage.setItem('stockflow-theme', html.classList.contains('dark') ? 'dark' : 'light'); } catch (_) {}
  });
  const sidebar = document.querySelector('#sidebar');
  const overlay = document.querySelector('#sidebarOverlay');
  const menuToggle = document.querySelector('#menuToggle');
  function closeSidebar() { sidebar?.classList.remove('open'); overlay?.classList.remove('show'); menuToggle?.setAttribute('aria-expanded', 'false'); }
  menuToggle?.addEventListener('click', () => { const open = sidebar?.classList.toggle('open'); overlay?.classList.toggle('show', !!open); menuToggle.setAttribute('aria-expanded', String(!!open)); });
  overlay?.addEventListener('click', closeSidebar);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') closeSidebar();
    if (e.key === '/' && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '')) {
      const input = document.querySelector('.top-search input');
      if (input) { e.preventDefault(); input.focus(); }
    }
  });
  document.querySelectorAll('[data-dismiss-alert]').forEach(btn => btn.addEventListener('click', () => {
    const alert = btn.closest('.alert'); if (!alert) return;
    if (reduceMotion) { alert.remove(); return; }
    alert.classList.add('alert-leaving'); setTimeout(() => alert.remove(), 190);
  }));
  // Angka KPI/doughnut menghitung naik sekali; teks akhir persis dari server,
  // tabular-nums menjaga lebar kolom tetap. Tanpa JS angka tampil utuh.
  if (!reduceMotion) {
    document.querySelectorAll('.kpi-value, .doughnut-center strong, .rack-stock strong').forEach(el => {
      const node = [...el.childNodes].find(n => n.nodeType === 3 && /\d/.test(n.textContent));
      if (!node) return;
      const finalText = node.textContent, target = parseInt(finalText.replace(/[^\d]/g, ''), 10);
      if (!target || target < 2) return;
      const grouped = finalText.includes('.');
      const fmt = n => grouped ? n.toLocaleString('id-ID') : String(n);
      const t0 = performance.now(), dur = 650;
      const tick = now => {
        const k = Math.min(1, (now - t0) / dur), eased = 1 - Math.pow(1 - k, 3);
        node.textContent = finalText.replace(/[\d.]+/, fmt(Math.round(target * eased)));
        if (k < 1) requestAnimationFrame(tick); else node.textContent = finalText;
      };
      requestAnimationFrame(tick);
    });
  }
  document.querySelectorAll('[data-confirm]').forEach(form => form.addEventListener('submit', e => {
    if (!confirm(form.dataset.confirm || 'Lanjutkan?')) e.preventDefault();
  }));
  document.querySelector('[data-toggle-password]')?.addEventListener('click', () => {
    const field = document.querySelector('#password'); if (field) field.type = field.type === 'password' ? 'text' : 'password';
  });

  const chartNode = document.querySelector('#chartData');
  if (!chartNode) return;
  let chartData;
  try { chartData = JSON.parse(chartNode.textContent); } catch (_) { return; }
  const colors = ['#17203a', '#475569', '#94a3b8', '#d97706', '#cbd5e1', '#64748b', '#e2e8f0'];
  const legend = document.querySelector('#categoryLegend');
  const total = (chartData.category_counts || []).reduce((sum, n) => sum + n, 0);
  if (legend) {
    const entries = (chartData.categories || []).map((name, i) => ({name, color: colors[i % colors.length], value: chartData.category_counts[i]}));
    legend.replaceChildren(...entries.slice(0, 7).map(entry => {
      const row = document.createElement('div'); row.className = 'category-legend-row';
      const swatch = document.createElement('span'); swatch.className = 'legend-swatch'; swatch.style.backgroundColor = entry.color;
      const label = document.createElement('span'); label.className = 'legend-name'; label.textContent = entry.name;
      const qty = document.createElement('strong'); qty.textContent = total ? `${Math.round(entry.value / total * 100)}%` : '0%';
      row.append(swatch, label, qty); return row;
    }));
  }
  function renderCharts() {
    if (!window.Chart) { const stockCanvas = document.getElementById('stockChart'); if (stockCanvas) stockCanvas.hidden = true; const fallback = document.querySelector('#stockChartFallback'); if (fallback) fallback.hidden = false; return; }
    window.Chart.defaults.font.family = "'Plus Jakarta Sans', system-ui, sans-serif";
    window.Chart.defaults.font.weight = 500;
    const stock = document.getElementById('stockChart');
    if (stock) {
      const ctx = stock.getContext('2d');
      new Chart(stock, { type: 'line', data: { labels: chartData.labels, datasets: [
        {label:'Stok Masuk',data:chartData.incoming,borderColor:'#17203a',backgroundColor:'rgba(23,32,58,.06)',borderWidth:2.5,tension:.25,pointRadius:2,pointHoverRadius:5,fill:true},
        {label:'Stok Keluar',data:chartData.outgoing,borderColor:'#d97706',backgroundColor:'rgba(217,119,6,.06)',borderWidth:2.5,tension:.25,pointRadius:2,pointHoverRadius:5,fill:true}
      ]}, options: {responsive:true,maintainAspectRatio:false,animation:{duration:750,easing:'easeOutQuart'},interaction:{intersect:false,mode:'index'},plugins:{legend:{display:false},tooltip:{backgroundColor:'#17203a',padding:12,titleFont:{size:10},bodyFont:{size:11}}},scales:{x:{grid:{display:false},border:{display:false},ticks:{color:'#6b7280',font:{size:9},maxTicksLimit:7}},y:{beginAtZero:true,border:{display:false},grid:{color:'#ececea'},ticks:{color:'#6b7280',font:{size:9},precision:0}}}} });
    }
    const cat = document.getElementById('categoryChart');
    if (cat) new Chart(cat, {type:'doughnut',data:{labels:chartData.categories.length?chartData.categories:['Belum ada data'],datasets:[{data:chartData.category_counts.length?chartData.category_counts:[1],backgroundColor:chartData.categories.length?colors:['#e2e8f0'],borderWidth:0,hoverOffset:3,spacing:1}]},options:{responsive:true,maintainAspectRatio:false,animation:{animateRotate:true,animateScale:true,duration:750,easing:'easeOutQuart'},cutout:'75%',plugins:{legend:{display:false},tooltip:{enabled:chartData.categories.length>0}}}});
  }
  if (window.Chart) renderCharts(); else window.addEventListener('load', renderCharts);
});
