/**
 * Frontend Controller Dashboard PM5350
 * Schneider Electric Power Meter & Quality Analyzer
 * Sumber data: ESP32 + W5500 (Ethernet LAN) lewat backend Flask
 * Tema: Soft Teal & Gold (Ringan di mata, Tanpa Neon, Mobile-First, Sidebar Buka-Tutup, Chart Daya Persegi)
 */

const $ = id => document.getElementById(id);
const fmt = (v, d = 2) => (v == null || isNaN(v) ? '--' : Number(v).toFixed(d));
const pct = (v, d = 2) => (v == null || isNaN(v) ? '--' : Number(v).toFixed(d) + '%');
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const api = async (url, opts) => {
  const res = await fetch(url, opts);
  return await res.json();
};
const setText = (id, txt) => { const el = $(id); if (el) el.textContent = txt; };

let isConnected = false;
let currentPort = null;
let chartTimeWindow = 60;      // jumlah sampel pada grafik
let activeHarmonicsMode = 'V'; // 'V' atau 'I'
let latestHarmonicsV = null;   // diisi dari PM5350 (null = belum ada data)
let latestHarmonicsI = null;
let activeTab = 'tab-overview';

/* Tarif listrik (Rp/kWh) - satu tempat saja */
const TARIF = 1444.70;
setText('tariffLabel', 'Tarif Rp ' + TARIF.toLocaleString('id-ID', { minimumFractionDigits: 2 }) + ' / kWh');

/* Batas peringatan (indikatif, silakan sesuaikan dengan standar/kebijakan pabrik) */
const LIMITS = {
  V_UNB: 2,    // % unbalance tegangan
  I_UNB: 10,   // % unbalance arus
  THD_V: 5,    // % (IEEE 519, bus <= 1 kV)
  THD_I: 8     // % (indikatif)
};

/* ---------------- Palette (Matte, Alami, Ringan di Mata - Zero Neon) ---------------- */
const THEME = {
  teal: '#2d8894',
  tealLight: '#3ea6b2',
  gold: '#fab828',
  coral: '#c85048',
  amber: '#d98a1e',
  blue: '#327fa0',
  neutral: '#698090',
  green: '#38a169',
  gridLight: 'rgba(35, 52, 64, 0.08)',
  textMuted: '#647b8c'
};

/* Beri warna peringatan pada elemen jika nilai melewati batas */
function warn(id, val, limit) {
  const el = $(id);
  if (!el) return;
  el.style.color = (val != null && !isNaN(val) && val > limit) ? THEME.coral : '';
}

Chart.defaults.font.family = '"Plus Jakarta Sans", system-ui, sans-serif';
Chart.defaults.color = THEME.textMuted;
Chart.defaults.borderColor = THEME.gridLight;

/* Fungsi (bukan objek bersama) agar tiap grafik punya salinan opsi sendiri */
const makeLineOpts = () => ({
  responsive: true,
  maintainAspectRatio: false,
  animation: false,
  interaction: { mode: 'index', intersect: false },
  plugins: {
    legend: { position: 'top', labels: { boxWidth: 10, font: { size: 11, weight: '600' }, color: THEME.textMuted } }
  },
  scales: {
    x: { grid: { display: false }, ticks: { maxTicksLimit: 7, font: { size: 10 }, color: THEME.textMuted } },
    y: { grid: { color: THEME.gridLight }, ticks: { font: { size: 10 }, color: THEME.textMuted } }
  }
});

const makeBarOpts = () => {
  const o = makeLineOpts();
  o.scales.x.ticks.maxTicksLimit = 8;
  return o;
};

/* ---------------- Inisialisasi Chart ---------------- */

// 1. Overview Power Chart -> CHART PERSEGI (type: 'bar', borderRadius: 0)
const chartOvPower = new Chart($('chartOvPower'), {
  type: 'bar',
  data: {
    labels: [],
    datasets: [
      { label: 'P Total (kW)', data: [], backgroundColor: THEME.teal, borderRadius: 0, borderSkipped: false },
      { label: 'Q Total (kVAR)', data: [], backgroundColor: THEME.gold, borderRadius: 0, borderSkipped: false }
    ]
  },
  options: makeBarOpts()
});

// 2. Overview Current Donut
const chartOvDonut = new Chart($('chartOvDonut'), {
  type: 'doughnut',
  data: {
    labels: ['L1 (Ia)', 'L2 (Ib)', 'L3 (Ic)'],
    datasets: [{
      data: [1, 1, 1],
      backgroundColor: [THEME.coral, THEME.amber, THEME.blue],
      borderWidth: 2,
      borderColor: '#ffffff'
    }]
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    cutout: '70%',
    plugins: {
      legend: { position: 'right', labels: { boxWidth: 12, font: { size: 11, weight: '700' } } }
    }
  }
});

// 3. Detailed Voltage Chart (Tab 2)
const chartVoltageDetailed = new Chart($('chartVoltageDetailed'), {
  type: 'line',
  data: {
    labels: [],
    datasets: [
      { label: 'Van (V)', data: [], borderColor: THEME.coral, tension: 0.1, pointRadius: 0, borderWidth: 2 },
      { label: 'Vbn (V)', data: [], borderColor: THEME.amber, tension: 0.1, pointRadius: 0, borderWidth: 2 },
      { label: 'Vcn (V)', data: [], borderColor: THEME.blue, tension: 0.1, pointRadius: 0, borderWidth: 2 },
      { label: 'Vab (V)', data: [], borderColor: THEME.teal, borderDash: [3, 3], tension: 0.1, pointRadius: 0, borderWidth: 1.5 },
      { label: 'Vbc (V)', data: [], borderColor: THEME.gold, borderDash: [3, 3], tension: 0.1, pointRadius: 0, borderWidth: 1.5 },
      { label: 'Vca (V)', data: [], borderColor: THEME.green, borderDash: [3, 3], tension: 0.1, pointRadius: 0, borderWidth: 1.5 }
    ]
  },
  options: makeLineOpts()
});

// 4. Detailed Current Chart (Tab 3)
const chartCurrentDetailed = new Chart($('chartCurrentDetailed'), {
  type: 'line',
  data: {
    labels: [],
    datasets: [
      { label: 'Ia (A)', data: [], borderColor: THEME.coral, backgroundColor: THEME.coral + '15', fill: true, tension: 0.2, pointRadius: 0, borderWidth: 2 },
      { label: 'Ib (A)', data: [], borderColor: THEME.amber, backgroundColor: THEME.amber + '15', fill: true, tension: 0.2, pointRadius: 0, borderWidth: 2 },
      { label: 'Ic (A)', data: [], borderColor: THEME.blue, backgroundColor: THEME.blue + '15', fill: true, tension: 0.2, pointRadius: 0, borderWidth: 2 },
      { label: 'In (A)', data: [], borderColor: THEME.neutral, borderDash: [4, 4], tension: 0.2, pointRadius: 0, borderWidth: 1.5 }
    ]
  },
  options: makeLineOpts()
});

// 5. Detailed Power Chart (Tab 4) -> CHART PERSEGI
const chartPowerDetailed = new Chart($('chartPowerDetailed'), {
  type: 'bar',
  data: {
    labels: [],
    datasets: [
      { label: 'P Total (kW)', data: [], backgroundColor: THEME.teal, borderRadius: 0 },
      { label: 'Q Total (kVAR)', data: [], backgroundColor: THEME.gold, borderRadius: 0 },
      { label: 'S Total (kVA)', data: [], backgroundColor: THEME.blue, borderRadius: 0 }
    ]
  },
  options: makeBarOpts()
});

// 6. Harmonics Spectrum Bar Chart (Tab 5) + pesan saat belum ada data
const emptyHarmPlugin = {
  id: 'emptyMsg',
  afterDraw(chart) {
    if (chart.data.datasets[0].data.some(v => v != null)) return;
    const { ctx, chartArea: a } = chart;
    ctx.save();
    ctx.textAlign = 'center';
    ctx.fillStyle = THEME.textMuted;
    ctx.font = '600 13px "Plus Jakarta Sans", sans-serif';
    ctx.fillText('Belum ada data harmonisa dari firmware ESP32', (a.left + a.right) / 2, (a.top + a.bottom) / 2);
    ctx.restore();
  }
};

const HARMONICS_LABELS = ['H1 (50Hz)', 'H3 (150Hz)', 'H5 (250Hz)', 'H7 (350Hz)', 'H9 (450Hz)', 'H11 (550Hz)', 'H13 (650Hz)', 'H15 (750Hz)'];
const chartHarmonics = new Chart($('chartHarmonics'), {
  type: 'bar',
  data: {
    labels: HARMONICS_LABELS,
    datasets: [{
      label: 'Magnitudo (% dari Fundamental H1)',
      data: [null, null, null, null, null, null, null, null],
      backgroundColor: [
        THEME.green, THEME.teal, THEME.teal, THEME.teal,
        THEME.teal, THEME.teal, THEME.teal, THEME.teal
      ],
      borderRadius: 2
    }]
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    scales: {
      x: { grid: { display: false } },
      y: {
        grid: { color: THEME.gridLight },
        title: { display: true, text: '% Magnitudo' },
        suggestedMax: 105
      }
    },
    plugins: {
      legend: { display: false },
      tooltip: {
        callbacks: {
          label: ctx => ctx.parsed.y == null ? ' --' : ` ${ctx.parsed.y.toFixed(2)} %`
        }
      }
    }
  },
  plugins: [emptyHarmPlugin]
});

// 7. Live Trend Charts (Tab 6)
const cLiveVolt = new Chart($('cLiveVolt'), {
  type: 'line',
  data: {
    labels: [],
    datasets: [
      { label: 'Van', data: [], borderColor: THEME.coral, tension: 0.1, pointRadius: 0, borderWidth: 1.8 },
      { label: 'Vbn', data: [], borderColor: THEME.amber, tension: 0.1, pointRadius: 0, borderWidth: 1.8 },
      { label: 'Vcn', data: [], borderColor: THEME.blue, tension: 0.1, pointRadius: 0, borderWidth: 1.8 }
    ]
  },
  options: makeLineOpts()
});

const cLiveCurr = new Chart($('cLiveCurr'), {
  type: 'line',
  data: {
    labels: [],
    datasets: [
      { label: 'Ia', data: [], borderColor: THEME.coral, tension: 0.1, pointRadius: 0, borderWidth: 1.8 },
      { label: 'Ib', data: [], borderColor: THEME.amber, tension: 0.1, pointRadius: 0, borderWidth: 1.8 },
      { label: 'Ic', data: [], borderColor: THEME.blue, tension: 0.1, pointRadius: 0, borderWidth: 1.8 },
      { label: 'In', data: [], borderColor: THEME.neutral, borderDash: [2, 2], tension: 0.1, pointRadius: 0, borderWidth: 1.5 }
    ]
  },
  options: makeLineOpts()
});

// Chart Daya Persegi pada tab grafik
const cLivePower = new Chart($('cLivePower'), {
  type: 'bar',
  data: {
    labels: [],
    datasets: [
      { label: 'P Total (kW)', data: [], backgroundColor: THEME.teal, borderRadius: 0 },
      { label: 'Q Total (kVAR)', data: [], backgroundColor: THEME.gold, borderRadius: 0 }
    ]
  },
  options: makeBarOpts()
});

const freqOpts = makeLineOpts();
freqOpts.scales = {
  x: { grid: { display: false }, ticks: { maxTicksLimit: 7, font: { size: 10 } } },
  y: { type: 'linear', position: 'left', suggestedMin: 49.5, suggestedMax: 50.5, grid: { color: THEME.gridLight } },
  y1: { type: 'linear', position: 'right', suggestedMin: 0.8, suggestedMax: 1.0, grid: { display: false } }
};
const cLiveFreqPf = new Chart($('cLiveFreqPf'), {
  type: 'line',
  data: {
    labels: [],
    datasets: [
      { label: 'Frekuensi (Hz)', data: [], borderColor: THEME.teal, tension: 0.1, pointRadius: 0, borderWidth: 2, yAxisID: 'y' },
      { label: 'PF', data: [], borderColor: THEME.amber, borderDash: [3, 3], tension: 0.1, pointRadius: 0, borderWidth: 1.8, yAxisID: 'y1' }
    ]
  },
  options: freqOpts
});

const ALL_CHARTS = [
  chartOvPower, chartOvDonut, chartVoltageDetailed, chartCurrentDetailed,
  chartPowerDetailed, chartHarmonics, cLiveVolt, cLiveCurr, cLivePower, cLiveFreqPf
];

/* Grafik per tab: hanya grafik pada tab aktif yang di-update (hemat CPU) */
const TAB_CHARTS = {
  'tab-overview': [chartOvPower, chartOvDonut],
  'tab-voltage': [chartVoltageDetailed],
  'tab-current': [chartCurrentDetailed],
  'tab-power': [chartPowerDetailed],
  'tab-harmonics': [chartHarmonics],
  'tab-charts': [cLiveVolt, cLiveCurr, cLivePower, cLiveFreqPf],
  'tab-vfd': [],
  'tab-history': [],
  'tab-esp32': []
};

/* ---------------- Render Function ---------------- */
function setLivePill(statusCls, text) {
  const p = $('statPill');
  p.className = 'live-status-pill ' + statusCls;
  $('statText').textContent = text;
}

function updateProgressBar(barEl, valEl, val, rated) {
  const pc = val == null ? 0 : Math.min(100, Math.max(0, Math.round((val / rated) * 100)));
  valEl.textContent = pc;
  barEl.style.width = pc + '%';

  if (pc > 90) barEl.style.backgroundColor = THEME.coral;
  else if (pc > 75) barEl.style.backgroundColor = THEME.amber;
  else barEl.style.backgroundColor = THEME.teal;
}

/* Grafik diperbarui TERPISAH dan lebih dulu, supaya galat pada pengisian angka tidak menghentikan grafik */
function renderCharts(h, is1Ph) {
  const windowSlice = h.slice(-chartTimeWindow);
  const labels = windowSlice.map(r => r.t);
  const last = windowSlice[windowSlice.length - 1];

  chartOvPower.data.labels = labels;
  chartOvPower.data.datasets[0].data = windowSlice.map(r => r.p_total);
  chartOvPower.data.datasets[1].data = windowSlice.map(r => r.q_total);

  if (last) {
    chartOvDonut.data.datasets[0].data = is1Ph
      ? [last.ia || 0.1, 0, 0]
      : [last.ia || 0.1, last.ib || 0.1, last.ic || 0.1];
  }

  chartVoltageDetailed.data.labels = labels;
  chartVoltageDetailed.data.datasets[0].data = windowSlice.map(r => r.van);
  chartVoltageDetailed.data.datasets[1].data = windowSlice.map(r => r.vbn);
  chartVoltageDetailed.data.datasets[2].data = windowSlice.map(r => r.vcn);
  chartVoltageDetailed.data.datasets[3].data = windowSlice.map(r => r.vab);
  chartVoltageDetailed.data.datasets[4].data = windowSlice.map(r => r.vbc);
  chartVoltageDetailed.data.datasets[5].data = windowSlice.map(r => r.vca);

  chartCurrentDetailed.data.labels = labels;
  chartCurrentDetailed.data.datasets[0].data = windowSlice.map(r => r.ia);
  chartCurrentDetailed.data.datasets[1].data = windowSlice.map(r => r.ib);
  chartCurrentDetailed.data.datasets[2].data = windowSlice.map(r => r.ic);
  chartCurrentDetailed.data.datasets[3].data = windowSlice.map(r => r.in_curr);

  chartPowerDetailed.data.labels = labels;
  chartPowerDetailed.data.datasets[0].data = windowSlice.map(r => r.p_total);
  chartPowerDetailed.data.datasets[1].data = windowSlice.map(r => r.q_total);
  chartPowerDetailed.data.datasets[2].data = windowSlice.map(r => r.s_total);

  cLiveVolt.data.labels = labels;
  cLiveVolt.data.datasets[0].data = windowSlice.map(r => r.van);
  cLiveVolt.data.datasets[1].data = windowSlice.map(r => r.vbn);
  cLiveVolt.data.datasets[2].data = windowSlice.map(r => r.vcn);

  cLiveCurr.data.labels = labels;
  cLiveCurr.data.datasets[0].data = windowSlice.map(r => r.ia);
  cLiveCurr.data.datasets[1].data = windowSlice.map(r => r.ib);
  cLiveCurr.data.datasets[2].data = windowSlice.map(r => r.ic);
  cLiveCurr.data.datasets[3].data = windowSlice.map(r => r.in_curr);

  cLivePower.data.labels = labels;
  cLivePower.data.datasets[0].data = windowSlice.map(r => r.p_total);
  cLivePower.data.datasets[1].data = windowSlice.map(r => r.q_total);

  cLiveFreqPf.data.labels = labels;
  cLiveFreqPf.data.datasets[0].data = windowSlice.map(r => r.freq);
  cLiveFreqPf.data.datasets[1].data = windowSlice.map(r => r.pf_avg);

  // Hanya grafik pada tab aktif yang digambar ulang
  (TAB_CHARTS[activeTab] || []).forEach(c => c.update('none'));
}

/* ---------------- Akumulasi Energi Meter (Accum Wh / VAh / VARh) ----------------
 * Data dari register meter lewat API: d.meter_energy = { vals: {ea_del, ea_rec, ...}, age: detik } atau null.
 * Elemen dicari lewat ID (enWhBody, enVahBody, enVarhBody, enBadge, enCheckMsg, enCheckBadge).
 * Jika ID tidak ada di index.html, dicari otomatis lewat teks judul kartu ("Accum Wh", dst.). */
const EN_GROUPS = [
  { pre: 'ea', title: 'Accum Wh',   bodyId: 'enWhBody',   unit: 'Wh'   },
  { pre: 'es', title: 'Accum VAh',  bodyId: 'enVahBody',  unit: 'VAh'  },
  { pre: 'er', title: 'Accum VARh', bodyId: 'enVarhBody', unit: 'VARh' }
];
const EN_ROWS = [
  ['del', 'Delivered (Del)'],
  ['rec', 'Received (Rec)'],
  ['sum', 'Del + Rec (D+R)'],
  ['dif', 'Del \u2212 Rec (D\u2212R)']
];

const enCache = {};
function enGet(key, finder) {
  if (!enCache[key] || !document.body.contains(enCache[key])) enCache[key] = finder();
  return enCache[key];
}

/* Cari elemen daun (tanpa anak) yang teksnya cocok */
function findLeaf(match) {
  const els = document.querySelectorAll('h1,h2,h3,h4,h5,h6,div,span,b,strong,p,small,td,th');
  for (const el of els) {
    if (el.children.length === 0 && match(el.textContent.trim().toLowerCase())) return el;
  }
  return null;
}

/* Cari <tbody> di kartu dengan judul tertentu */
function findBodyByTitle(title) {
  const h = findLeaf(t => t === title.toLowerCase());
  if (!h) return null;
  let node = h;
  for (let i = 0; i < 6 && node; i++, node = node.parentElement) {
    const tbl = node.querySelector('table');
    if (tbl) return tbl.tBodies[0] || tbl.appendChild(document.createElement('tbody'));
  }
  return null;
}

/* Nilai mentah (Wh/VARh/VAh) -> satuan otomatis k, M, G */
function fmtEn(v, unit) {
  if (v == null || isNaN(v)) return { val: '--', unit: '' };
  const a = Math.abs(v);
  if (a >= 1e9) return { val: (v / 1e9).toFixed(3), unit: 'G' + unit };
  if (a >= 1e6) return { val: (v / 1e6).toFixed(3), unit: 'M' + unit };
  if (a >= 1e3) return { val: (v / 1e3).toFixed(3), unit: 'k' + unit };
  return { val: v.toFixed(0), unit };
}

function renderMeterEnergy(me) {
  const vals = me && me.vals ? me.vals : null;
  const hasData = vals && Object.keys(vals).length > 0;

  const badge = $('enBadge') || enGet('badge', () => findLeaf(t => t === 'menunggu data' || t === 'live' || t.startsWith('data lama')));
  const msgEl = $('enCheckMsg') || enGet('msg', () => findLeaf(t => t.startsWith('menunggu data akumulasi') || t.startsWith('wh:') || t.startsWith('register ')));
  const chkBadge = $('enCheckBadge') || enGet('chk', () => {
    const t = findLeaf(x => x === 'cek konsistensi register');
    if (!t) return null;
    let node = t.parentElement;
    for (let i = 0; i < 4 && node; i++, node = node.parentElement) {
      const hit = Array.from(node.querySelectorAll('span,div,small,b')).find(e => e.children.length === 0 && /^(--|cocok|periksa)$/i.test(e.textContent.trim()));
      if (hit) return hit;
    }
    return null;
  });

  if (!hasData) {
    if (badge) badge.textContent = 'MENUNGGU DATA';
    return;
  }

  if (badge) badge.textContent = (me.age != null && me.age > 10) ? 'DATA LAMA (' + Math.round(me.age) + ' s)' : 'LIVE';

  EN_GROUPS.forEach(g => {
    const tb = $(g.bodyId) || enGet('body_' + g.pre, () => findBodyByTitle(g.title));
    if (!tb) return;
    tb.innerHTML = EN_ROWS.map(([k, label]) => {
      const f = fmtEn(vals[g.pre + '_' + k], g.unit);
      return `<tr><td>${label}</td><td class="mono"><b>${f.val}</b></td><td>${f.unit}</td></tr>`;
    }).join('');
  });

  // Cek konsistensi: D+R = Del+Rec dan D-R = Del-Rec (toleransi sama dengan firmware)
  const msgs = [];
  let allOk = true;
  EN_GROUPS.forEach(g => {
    const d = vals[g.pre + '_del'], r = vals[g.pre + '_rec'];
    const s = vals[g.pre + '_sum'], df = vals[g.pre + '_dif'];
    if ([d, r, s, df].some(x => x == null)) { msgs.push(g.unit + ': data belum lengkap'); allOk = false; return; }
    const tol = Math.abs(s) * 0.0005 + 2;
    const ok = Math.abs((d + r) - s) <= tol && Math.abs((d - r) - df) <= tol;
    if (!ok) allOk = false;
    msgs.push(g.unit + ': ' + (ok ? 'cocok' : 'TIDAK cocok'));
  });
  if (msgEl) msgEl.textContent = msgs.join(' \u00b7 ');
  if (chkBadge) chkBadge.textContent = allOk ? 'COCOK' : 'PERIKSA';
}

function render(d) {
  const st = d.status || {};
  const L = d.latest;
  const ses = d.session_stats || {};
  const rated = d.rated || 100;
  const h = d.history || [];
  const is1Ph = (st.system_mode === '1PH');

  // 1) Grafik lebih dulu (terisolasi dari galat lain)
  try {
    renderCharts(h, is1Ph);
  } catch (e) {
    console.error('Gagal memperbarui grafik:', e);
  }

  // 1b) Akumulasi energi meter (terisolasi dari galat lain)
  try {
    renderMeterEnergy(d.meter_energy);
  } catch (e) {
    console.error('Gagal memperbarui energi meter:', e);
  }

  isConnected = !!st.running;   // tombol Hubungkan/Putuskan mengikuti status worker
  currentPort = st.host;

  // Update Status Pill
  if (!st.running) {
    setLivePill('', 'Belum Terhubung');
    $('alertBanner').classList.add('hidden');
  } else if (!st.connected) {
    setLivePill('error', 'ESP32 Tidak Terjangkau');
    $('alertBanner').classList.remove('hidden');
    $('alertMsg').textContent = st.error || 'ESP32 tidak terjangkau';
  } else if (st.device_ok === false) {
    setLivePill('stale', 'Power Meter Tidak Merespons');
    $('alertBanner').classList.remove('hidden');
    $('alertMsg').textContent = st.error || 'Power meter tidak merespons';
  } else if (st.age == null || st.age > 4) {
    setLivePill('stale', 'Menunggu Data (' + st.port + ')');
  } else {
    setLivePill('connected', 'Live · ' + st.port);
    $('alertBanner').classList.add('hidden');
  }

  // Update Connect Button
  const btnConn = $('btnConnect');
  if (isConnected) {
    btnConn.className = 'btn-action-primary connected';
    $('btnConnectIcon').textContent = '⏹️';
    $('btnConnectText').textContent = 'Putuskan';
  } else {
    btnConn.className = 'btn-action-primary';
    $('btnConnectIcon').textContent = '🔌';
    $('btnConnectText').textContent = 'Hubungkan';
  }

  // Top Ribbon Summary
  $('kwhTop').textContent = Number(st.kwh || 0).toFixed(3);
  $('peakTop').textContent = fmt(ses.peak_p, 2);
  $('freqTop').textContent = L ? fmt(L.freq, 2) : '--';
  $('sidebarPortInfo').textContent = (st.host || '192.168.10.2') + (isConnected ? ' · Aktif' : ' · Siap');

  // Update Header Mode Badge & Toolbar Mode Select
  if ($('headerModeBadge')) {
    $('headerModeBadge').textContent = is1Ph ? 'Sumber: 1-Phase (L1+N)' : 'Sumber: 3-Phase (3F+N)';
    $('headerModeBadge').className = is1Ph ? 'badge-tag gold' : 'badge-tag teal';
  }
  if ($('modeSelect') && document.activeElement !== $('modeSelect')) {
    $('modeSelect').value = st.mode_setting || 'AUTO';
  }

  // Notice Banners & Headings
  if ($('noticeVolt1Ph')) $('noticeVolt1Ph').style.display = is1Ph ? 'block' : 'none';
  if ($('noticeCurr1Ph')) $('noticeCurr1Ph').style.display = is1Ph ? 'block' : 'none';
  if ($('phaseSectionTitle')) {
    $('phaseSectionTitle').textContent = is1Ph ? 'Monitoring Beban 1-Phase (L1 Aktif)' : 'Monitoring Beban 3-Phase (L1, L2, L3)';
  }
  if ($('phaseSectionSubtitle')) {
    $('phaseSectionSubtitle').textContent = is1Ph ? 'Sumber listrik 1-Phase (PLN 220V/230V) • L2 & L3 Nonaktif (0.0 V / 0.0 A)' : 'Arus nominal proteksi: ' + rated + ' A (Panel Pemutus Daya)';
  }

  if (L) {
    // ================= TAB 1: OVERVIEW =================
    $('ov_ptot').textContent = fmt(L.p_total, 2);
    $('ov_pmin').textContent = is1Ph ? fmt(L.p_total, 2) + ' kW' : fmt(L.p_min, 2) + ' kW';
    $('ov_pmax').textContent = is1Ph ? fmt(L.p_total, 2) + ' kW' : fmt(L.p_max, 2) + ' kW';
    $('ov_pavg').textContent = is1Ph ? fmt(L.p_total, 2) + ' kW' : fmt(L.p_avg, 2) + ' kW';

    $('ov_qtot').textContent = fmt(L.q_total, 2);
    $('ov_qmin').textContent = is1Ph ? fmt(L.q_total, 2) + ' kVAR' : fmt(L.q_min, 2) + ' kVAR';
    $('ov_qmax').textContent = is1Ph ? fmt(L.q_total, 2) + ' kVAR' : fmt(L.q_max, 2) + ' kVAR';
    $('ov_qavg').textContent = is1Ph ? fmt(L.q_total, 2) + ' kVAR' : fmt(L.q_avg, 2) + ' kVAR';

    $('ov_stot').textContent = fmt(L.s_total, 2);
    // Kapasitas indikatif: S / (V_nominal x I_nominal). 1-fasa 0.23 kV; 3-fasa sqrt(3) x 0.4 kV
    const scap = L.s_total && rated ? Math.round((L.s_total / ((is1Ph ? 0.23 : (Math.sqrt(3) * 0.4)) * rated)) * 100) : 0;
    $('ov_scap').textContent = scap + '%';

    // Faktor daya: tanpa nilai karangan jika meter belum memberi data
    $('ov_pf').textContent = fmt(L.pf_avg, 2);
    if (L.pf_avg == null) {
      $('pfStatusBadge').textContent = '--';
      $('pfPenaltyNotice').className = 'badge-tag grey';
      $('pfPenaltyNotice').textContent = 'Tanpa Data';
    } else if (Number(L.pf_avg) >= 0.85) {
      $('pfStatusBadge').textContent = 'Ideal';
      $('pfPenaltyNotice').className = 'badge-tag green';
      $('pfPenaltyNotice').textContent = 'Bebas Denda';
    } else {
      $('pfStatusBadge').textContent = 'Rendah';
      $('pfPenaltyNotice').className = 'badge-tag gold';
      $('pfPenaltyNotice').textContent = 'Potensi Denda';
    }

    $('ov_vln').textContent = fmt(L.v_ln_avg, 2);
    $('ov_vln_min').textContent = fmt(L.v_ln_min, 2) + ' V';
    $('ov_vln_max').textContent = fmt(L.v_ln_max, 2) + ' V';

    $('ov_vll').textContent = is1Ph ? '0.00 V (N/A)' : fmt(L.v_ll_avg, 2);
    $('ov_vunb').textContent = is1Ph ? '0.00% (N/A)' : fmt(L.v_unbalance, 2) + '%';
    warn('ov_vunb', is1Ph ? null : L.v_unbalance, LIMITS.V_UNB);

    $('ov_iavg').textContent = fmt(L.i_avg, 2);
    $('ov_imin').textContent = is1Ph ? fmt(L.ia, 2) + ' A' : fmt(L.i_min, 2) + ' A';
    $('ov_imax').textContent = is1Ph ? fmt(L.ia, 2) + ' A' : fmt(L.i_max, 2) + ' A';
    $('ov_in').textContent = fmt(L.in_curr, 2) + ' A';
    $('ov_iunb').textContent = is1Ph ? '0.00% (N/A)' : fmt(L.i_unbalance, 2) + '%';
    warn('ov_iunb', is1Ph ? null : L.i_unbalance, LIMITS.I_UNB);

    $('ov_thdv').textContent = fmt(L.thd_v_avg, 2);
    $('ov_thdi').textContent = pct(L.thd_i_avg, 2);
    warn('ov_thdv', L.thd_v_avg, LIMITS.THD_V);
    warn('ov_thdi', L.thd_i_avg, LIMITS.THD_I);
    $('ov_freq').textContent = fmt(L.freq, 2) + ' Hz';

    // Phase L1 (Selalu Aktif)
    $('l1_ia').textContent = fmt(L.ia, 2);
    $('l1_van').textContent = fmt(L.van, 2);
    $('l1_vab').textContent = is1Ph ? '0.00 V (N/A)' : fmt(L.vab, 2) + ' V';
    $('l1_p').textContent = fmt(L.p1, 2) + ' kW';
    $('l1_q').textContent = fmt(L.q1, 2) + ' kVAR';
    $('l1_pf').textContent = fmt(L.pf1, 2);
    $('l1_status').textContent = is1Ph ? 'FASA AKTIF' : 'NORMAL';
    updateProgressBar($('l1_bar'), $('l1_pc'), L.ia, rated);

    if (is1Ph) {
      if ($('cardL2')) $('cardL2').classList.add('inactive');
      $('l2_ib').textContent = '0.0';
      $('l2_vbn').textContent = '0.0';
      $('l2_vbc').textContent = '0.0 V';
      $('l2_p').textContent = '0.00 kW';
      $('l2_q').textContent = '0.00 kVAR';
      $('l2_pf').textContent = '0.00';
      $('l2_status').textContent = 'NONAKTIF (1-PHASE)';
      updateProgressBar($('l2_bar'), $('l2_pc'), 0, rated);

      if ($('cardL3')) $('cardL3').classList.add('inactive');
      $('l3_ic').textContent = '0.0';
      $('l3_vcn').textContent = '0.0';
      $('l3_vca').textContent = '0.0 V';
      $('l3_p').textContent = '0.00 kW';
      $('l3_q').textContent = '0.00 kVAR';
      $('l3_pf').textContent = '0.00';
      $('l3_status').textContent = 'NONAKTIF (1-PHASE)';
      updateProgressBar($('l3_bar'), $('l3_pc'), 0, rated);
    } else {
      if ($('cardL2')) $('cardL2').classList.remove('inactive');
      if ($('cardL3')) $('cardL3').classList.remove('inactive');

      $('l2_ib').textContent = fmt(L.ib, 2);
      $('l2_vbn').textContent = fmt(L.vbn, 2);
      $('l2_vbc').textContent = fmt(L.vbc, 2) + ' V';
      $('l2_p').textContent = fmt(L.p2, 2) + ' kW';
      $('l2_q').textContent = fmt(L.q2, 2) + ' kVAR';
      $('l2_pf').textContent = fmt(L.pf2, 2);
      $('l2_status').textContent = 'NORMAL';
      updateProgressBar($('l2_bar'), $('l2_pc'), L.ib, rated);

      $('l3_ic').textContent = fmt(L.ic, 2);
      $('l3_vcn').textContent = fmt(L.vcn, 2);
      $('l3_vca').textContent = fmt(L.vca, 2) + ' V';
      $('l3_p').textContent = fmt(L.p3, 2) + ' kW';
      $('l3_q').textContent = fmt(L.q3, 2) + ' kVAR';
      $('l3_pf').textContent = fmt(L.pf3, 2);
      $('l3_status').textContent = 'NORMAL';
      updateProgressBar($('l3_bar'), $('l3_pc'), L.ic, rated);
    }

    // ================= TAB 2: VOLTAGE =================
    $('v_van').textContent = fmt(L.van, 2);
    $('v_vbn').textContent = is1Ph ? '0.00' : fmt(L.vbn, 2);
    $('v_vcn').textContent = is1Ph ? '0.00' : fmt(L.vcn, 2);

    const dev = v => (v ? (((v - 230) / 230) * 100) : 0);
    const devA = dev(L.van), devB = dev(L.vbn), devC = dev(L.vcn);
    const devTxt = x => `Deviasi: ${x > 0 ? '+' : ''}${x.toFixed(2)}%`;
    $('dev_van').textContent = devTxt(devA);
    $('dev_vbn').textContent = is1Ph ? 'Tidak Tersambung (0.00 V)' : devTxt(devB);
    $('dev_vcn').textContent = is1Ph ? 'Tidak Tersambung (0.00 V)' : devTxt(devC);

    $('v_ln_cur_min').textContent = fmt(L.v_ln_min, 2) + ' V';
    $('v_ln_cur_max').textContent = fmt(L.v_ln_max, 2) + ' V';
    $('v_ln_cur_avg').textContent = fmt(L.v_ln_avg, 2) + ' V';
    $('v_ln_unb').textContent = is1Ph ? 'N/A (1-Fasa)' : fmt(L.v_ln_unbalance, 2) + ' %';
    warn('v_ln_unb', is1Ph ? null : L.v_ln_unbalance, LIMITS.V_UNB);

    if (ses.v_ln) {
      $('v_ln_ses_min').textContent = fmt(ses.v_ln.min, 2) + ' V';
      $('v_ln_ses_max').textContent = fmt(ses.v_ln.max, 2) + ' V';
      $('v_ln_ses_avg').textContent = fmt(ses.v_ln.avg, 2) + ' V';
    }

    $('v_vab').textContent = is1Ph ? '0.00' : fmt(L.vab, 2);
    $('v_vbc').textContent = is1Ph ? '0.00' : fmt(L.vbc, 2);
    $('v_vca').textContent = is1Ph ? '0.00' : fmt(L.vca, 2);

    $('v_ll_cur_min').textContent = is1Ph ? '0.00 V (N/A)' : fmt(L.v_ll_min, 2) + ' V';
    $('v_ll_cur_max').textContent = is1Ph ? '0.00 V (N/A)' : fmt(L.v_ll_max, 2) + ' V';
    $('v_ll_cur_avg').textContent = is1Ph ? '0.00 V (N/A)' : fmt(L.v_ll_avg, 2) + ' V';
    $('v_ll_unb').textContent = is1Ph ? '0.00 % (1-Fasa)' : fmt(L.v_unbalance, 2) + ' %';
    warn('v_ll_unb', is1Ph ? null : L.v_unbalance, LIMITS.V_UNB);

    if (ses.v_ll) {
      $('v_ll_ses_min').textContent = is1Ph ? '0.00 V' : fmt(ses.v_ll.min, 2) + ' V';
      $('v_ll_ses_max').textContent = is1Ph ? '0.00 V' : fmt(ses.v_ll.max, 2) + ' V';
    }

    // ================= TAB 3: CURRENT =================
    $('c_ia').textContent = fmt(L.ia, 2);
    $('c_ib').textContent = is1Ph ? '0.00' : fmt(L.ib, 2);
    $('c_ic').textContent = is1Ph ? '0.00' : fmt(L.ic, 2);
    $('c_in').textContent = fmt(L.in_curr, 2);

    const pcIa = Math.min(100, Math.round(((L.ia || 0) / rated) * 100));
    const pcIb = is1Ph ? 0 : Math.min(100, Math.round(((L.ib || 0) / rated) * 100));
    const pcIc = is1Ph ? 0 : Math.min(100, Math.round(((L.ic || 0) / rated) * 100));
    const pcIn = Math.min(100, Math.round(((L.in_curr || 0) / rated) * 100));

    $('c_pc_ia').textContent = pcIa + '%';
    $('c_pc_ib').textContent = pcIb + '%';
    $('c_pc_ic').textContent = pcIc + '%';
    $('c_pc_in').textContent = pcIn + '%';

    $('c_bar_ia').style.width = pcIa + '%';
    $('c_bar_ib').style.width = pcIb + '%';
    $('c_bar_ic').style.width = pcIc + '%';
    $('c_bar_in').style.width = pcIn + '%';

    $('c_cur_avg').textContent = fmt(L.i_avg, 2) + ' A';
    $('c_cur_min').textContent = is1Ph ? fmt(L.ia, 2) + ' A' : fmt(L.i_min, 2) + ' A';
    $('c_cur_max').textContent = is1Ph ? fmt(L.ia, 2) + ' A' : fmt(L.i_max, 2) + ' A';
    $('c_unb').textContent = is1Ph ? '0.00 % (1-Fasa)' : fmt(L.i_unbalance, 2) + ' %';
    warn('c_unb', is1Ph ? null : L.i_unbalance, LIMITS.I_UNB);
    $('c_unb_a').textContent = is1Ph ? 'N/A' : fmt(L.i_unb_a, 2) + ' %';
    $('c_unb_b').textContent = is1Ph ? 'N/A' : fmt(L.i_unb_b, 2) + ' %';
    $('c_unb_c').textContent = is1Ph ? 'N/A' : fmt(L.i_unb_c, 2) + ' %';
    warn('c_unb_a', is1Ph ? null : L.i_unb_a, LIMITS.I_UNB);
    warn('c_unb_b', is1Ph ? null : L.i_unb_b, LIMITS.I_UNB);
    warn('c_unb_c', is1Ph ? null : L.i_unb_c, LIMITS.I_UNB);

    if (ses.i) {
      $('c_ses_min').textContent = fmt(ses.i.min, 2) + ' A';
      $('c_ses_max').textContent = fmt(ses.i.max, 2) + ' A';
      $('c_peak').textContent = fmt(ses.peak_i, 2) + ' A';
    }

    // ================= TAB 4: POWER =================
    $('p_tot').textContent = fmt(L.p_total, 2);
    $('p_p1').textContent = fmt(L.p1, 2) + ' kW';
    $('p_p2').textContent = fmt(L.p2, 2) + ' kW';
    $('p_p3').textContent = fmt(L.p3, 2) + ' kW';
    $('p_min').textContent = fmt(L.p_min, 2) + ' kW';
    $('p_max').textContent = fmt(L.p_max, 2) + ' kW';
    $('p_avg').textContent = fmt(L.p_avg, 2) + ' kW';
    $('p_ses_peak').textContent = fmt(ses.peak_p, 2) + ' kW';

    $('q_tot').textContent = fmt(L.q_total, 2);
    $('q_q1').textContent = fmt(L.q1, 2) + ' kVAR';
    $('q_q2').textContent = fmt(L.q2, 2) + ' kVAR';
    $('q_q3').textContent = fmt(L.q3, 2) + ' kVAR';
    $('q_min').textContent = fmt(L.q_min, 2) + ' kVAR';
    $('q_max').textContent = fmt(L.q_max, 2) + ' kVAR';
    $('q_avg').textContent = fmt(L.q_avg, 2) + ' kVAR';
    if (ses.q) $('q_ses_avg').textContent = fmt(ses.q.avg, 2) + ' kVAR';

    $('s_tot').textContent = fmt(L.s_total, 2) + ' kVA';
    $('s_s1').textContent = fmt(L.s1, 2) + ' kVA';
    $('s_s2').textContent = fmt(L.s2, 2) + ' kVA';
    $('s_s3').textContent = fmt(L.s3, 2) + ' kVA';

    $('pf_avg').textContent = fmt(L.pf_avg, 2);
    $('pf_l1').textContent = fmt(L.pf1, 2);
    $('pf_l2').textContent = fmt(L.pf2, 2);
    $('pf_l3').textContent = fmt(L.pf3, 2);

    const kwhVal = Number(st.kwh || 0);
    const kvarhVal = Number(st.kvarh || 0);
    $('energy_kwh').textContent = kwhVal.toFixed(3);
    $('energy_kvarh').textContent = kvarhVal.toFixed(3);
    const cost = Math.round(kwhVal * TARIF);
    $('energy_cost').textContent = 'Rp ' + cost.toLocaleString('id-ID');

    // ================= TAB 5: HARMONICS (nama sama dengan layar meter: THD V, THD U, THD I) =================
    $('thd_v_avg').textContent = fmt(L.thd_v_avg, 2);
    $('thd_va').textContent = pct(L.thd_va, 2);
    $('thd_vb').textContent = pct(L.thd_vb, 2);
    $('thd_vc').textContent = pct(L.thd_vc, 2);

    if (L.thd_v_avg == null) {
      $('thdvBadge').className = 'badge-tag grey';
      $('thdvBadge').textContent = 'Menunggu data THD';
    } else if (L.thd_v_avg <= LIMITS.THD_V) {
      $('thdvBadge').className = 'badge-tag green';
      $('thdvBadge').textContent = 'Aman (IEEE 519: < 5%)';
    } else {
      $('thdvBadge').className = 'badge-tag gold';
      $('thdvBadge').textContent = 'Peringatan THD Tinggi';
    }

    $('thd_u_avg').textContent = is1Ph ? '--' : fmt(L.thd_u_avg, 2);
    $('thd_uab').textContent = is1Ph ? '--' : pct(L.thd_uab, 2);
    $('thd_ubc').textContent = is1Ph ? '--' : pct(L.thd_ubc, 2);
    $('thd_uca').textContent = is1Ph ? '--' : pct(L.thd_uca, 2);
    $('thduBadge').className = 'badge-tag grey';
    $('thduBadge').textContent = is1Ph ? 'N/A (1-Fasa)' : (L.thd_u_avg == null ? 'Menunggu data THD' : 'Antar Fasa');

    $('thd_i_avg').textContent = fmt(L.thd_i_avg, 2);
    $('thd_ia').textContent = pct(L.thd_ia, 2);
    $('thd_ib').textContent = pct(L.thd_ib, 2);
    $('thd_ic').textContent = pct(L.thd_ic, 2);

    if (L.thd_i_avg == null) {
      $('thdiBadge').className = 'badge-tag grey';
      $('thdiBadge').textContent = 'Menunggu data THD';
    } else if (L.thd_i_avg <= LIMITS.THD_I) {
      $('thdiBadge').className = 'badge-tag green';
      $('thdiBadge').textContent = 'Normal (< ' + LIMITS.THD_I + '%)';
    } else {
      $('thdiBadge').className = 'badge-tag gold';
      $('thdiBadge').textContent = 'THD Arus Tinggi';
    }

    latestHarmonicsV = L.harmonics_v || null;
    latestHarmonicsI = L.harmonics_i || null;

    if (activeTab === 'tab-harmonics') updateHarmonicsDisplay();
  }

  // Update History Table (Tab 7) - hanya saat tab terlihat
  $('sampleCountTag').textContent = `Total sampel: ${h.length}`;
  if (activeTab === 'tab-history') {
    const lastRows = h.slice(-12).reverse();
    if (!lastRows.length) {
      $('tableHistoryBody').innerHTML = '<tr><td colspan="16" class="text-center">Belum ada data. Riwayat kosong.</td></tr>';
    } else {
      $('tableHistoryBody').innerHTML = lastRows.map(r => {
        const ok = r.ia != null && r.van != null && r.p_total != null;
        return `<tr>
          <td class="mono"><b>${esc(r.t)}</b></td>
          <td class="mono">${fmt(r.ia)}</td>
          <td class="mono">${fmt(r.ib)}</td>
          <td class="mono">${fmt(r.ic)}</td>
          <td class="mono text-muted">${fmt(r.in_curr)}</td>
          <td class="mono">${fmt(r.van)}</td>
          <td class="mono">${fmt(r.vbn)}</td>
          <td class="mono">${fmt(r.vcn)}</td>
          <td class="mono text-teal">${fmt(r.vab)}</td>
          <td class="mono text-dark"><b>${fmt(r.p_total, 2)}</b></td>
          <td class="mono text-gold">${fmt(r.q_total, 2)}</td>
          <td class="mono">${fmt(r.pf_avg, 2)}</td>
          <td class="mono">${pct(r.thd_v_avg, 2)}</td>
          <td class="mono">${pct(r.v_unbalance, 2)}</td>
          <td class="mono">${pct(r.i_unbalance, 2)}</td>
          <td><span class="badge-tag ${ok ? 'green' : 'gold'}">${ok ? 'LENGKAP' : 'PARSIAL'}</span></td>
        </tr>`;
      }).join('');
    }
  }

  // Update Event Logs (di-escape agar aman)
  const evs = d.events || [];
  if (!evs.length) {
    $('eventLogList').innerHTML = '<li>Belum ada catatan kejadian.</li>';
  } else {
    $('eventLogList').innerHTML = evs.map(e => `
      <li class="${esc(e.kind)}">
        <time>${esc(e.t)}</time>
        <span>${esc(e.msg)}</span>
      </li>
    `).join('');
  }

  // Update Inverter & VFD System
  try {
    renderVfd(d.vfd, L);
  } catch (errVfd) {
    console.error('Galat render VFD:', errVfd);
  }
}

/* =====================================================================
   KONTROL INVERTER, VFD & KOMUNIKASI DIRECT ETHERNET RJ-45
   ===================================================================== */
let chartVf = null;
let currentVfdDir = 'FWD';

function initChartVf() {
  const canvas = $('chartVfCurve');
  if (!canvas || chartVf) return;
  const ctx = canvas.getContext('2d');

  // Hitung kurva referensi V/F (0 - 60 Hz)
  const refPts = [];
  for (let f = 0; f <= 60; f += 2) {
    let v = Math.min(388, 12 + (388 - 12) * Math.min(1.0, f / 50));
    refPts.push({ x: f, y: Math.round(v * 10) / 10 });
  }

  chartVf = new Chart(ctx, {
    type: 'line',
    data: {
      datasets: [
        {
          label: 'Karakteristik V/F Acuan (388V / 50Hz)',
          data: refPts,
          borderColor: THEME.teal,
          borderWidth: 2,
          borderDash: [5, 4],
          pointRadius: 0,
          fill: false,
          tension: 0.1
        },
        {
          label: 'Operating Point Aktual',
          data: [{ x: 0, y: 0 }],
          borderColor: THEME.gold,
          backgroundColor: THEME.gold,
          pointRadius: 7,
          pointHoverRadius: 9,
          showLine: false
        }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      scales: {
        x: {
          type: 'linear',
          min: 0,
          max: 65,
          title: { display: true, text: 'Frekuensi Output (Hz)', font: { size: 11, weight: 'bold' } },
          grid: { color: 'rgba(0,0,0,0.06)' }
        },
        y: {
          min: 0,
          max: 420,
          title: { display: true, text: 'Tegangan Stator (V RMS)', font: { size: 11, weight: 'bold' } },
          grid: { color: 'rgba(0,0,0,0.06)' }
        }
      },
      plugins: {
        legend: { position: 'top', labels: { boxWidth: 12, font: { size: 11 } } },
        tooltip: {
          callbacks: {
            label: (ctx) => `f: ${ctx.parsed.x} Hz, V: ${ctx.parsed.y} V`
          }
        }
      }
    }
  });

  if (TAB_CHARTS['tab-vfd']) {
    TAB_CHARTS['tab-vfd'].push(chartVf);
  }
}

function renderVfd(vfd, L) {
  if (!vfd) return;

  // 1. Panel Koneksi Ethernet Direct RJ-45
  const eth = vfd.ethernet || {};
  if ($('vfdEthModeBadge')) {
    const isPhys = eth.mode === 'PHYSICAL';
    $('vfdEthModeBadge').textContent = isPhys ? 'Mode Fisik (Direct RJ-45)' : 'Mode Simulasi Fisika';
    $('vfdEthModeBadge').className = isPhys ? 'badge-tag teal' : 'badge-tag green';
  }

  if ($('vfdEthStatusPill')) {
    const stPill = $('vfdEthStatusPill');
    const txt = $('vfdEthStatusText');
    const btnEth = $('btnVfdEthConnect');
    const lk = eth.link_status || 'STANDBY';

    if (lk === 'CONNECTED') {
      stPill.className = 'vfd-eth-pill connected';
      txt.textContent = `TERHUBUNG (${eth.target_ip || '192.168.10.2'}:${eth.target_port || 502})`;
      if (btnEth) btnEth.innerHTML = '<span>⏹️ Putus Koneksi Ethernet</span>';
    } else if (lk === 'CONNECTING') {
      stPill.className = 'vfd-eth-pill connecting';
      txt.textContent = 'MENGHUBUNGKAN...';
      if (btnEth) btnEth.innerHTML = '<span>⏳ Menghubungkan...</span>';
    } else if (lk === 'ERROR') {
      stPill.className = 'vfd-eth-pill error';
      txt.textContent = `GALAT: ${eth.last_error || 'Gagal'}`;
      if (btnEth) btnEth.innerHTML = '<span>🔌 Coba Hubungkan Lagi</span>';
    } else {
      stPill.className = 'vfd-eth-pill standby';
      txt.textContent = 'STANDBY (Belum Terkoneksi)';
      if (btnEth) btnEth.innerHTML = '<span>🔌 Hubungkan Ethernet VFD</span>';
    }
  }

  if ($('vfdNicName')) $('vfdNicName').textContent = eth.nic_name || 'Ethernet (RJ-45)';
  if ($('vfdNicIp')) $('vfdNicIp').textContent = eth.nic_ip || '192.168.10.10';
  if ($('vfdCableStatus')) {
    const up = !!eth.cable_plugged;
    $('vfdCableStatus').textContent = up ? 'Kabel Tercolok (Link Up)' : 'Kabel Terputus (Unplugged)';
    $('vfdCableStatus').className = up ? 'badge-tag green' : 'badge-tag grey';
  }
  if ($('vfdEthPingDisp')) {
    $('vfdEthPingDisp').textContent = eth.ping_ms != null ? fmt(eth.ping_ms, 1) + ' ms' : '-- ms';
  }
  if ($('vfdEthTxCount')) $('vfdEthTxCount').textContent = eth.tx_packets || 0;
  if ($('vfdEthRxCount')) $('vfdEthRxCount').textContent = eth.rx_packets || 0;

  // Traffic log
  if ($('vfdTrafficLog') && eth.traffic_log && eth.traffic_log.length) {
    const term = $('vfdTrafficLog');
    const logs = eth.traffic_log;
    term.innerHTML = logs.map(l => {
      let cls = 'info';
      if (l.includes('[TX]')) cls = 'tx';
      else if (l.includes('[RX]')) cls = 'rx';
      else if (l.includes('[ERR]')) cls = 'err';
      else if (l.includes('Berhasil') || l.includes('siap')) cls = 'ok';
      return `<div class="log-line ${cls}">${esc(l)}</div>`;
    }).join('');
    term.scrollTop = term.scrollHeight;
  }

  // 2. Status Banner VFD
  const st = vfd.status || 'STOPPED';
  currentVfdDir = vfd.direction || 'FWD';
  if ($('vfdStatusDot')) {
    $('vfdStatusDot').className = 'vfd-dot ' + (
      st === 'RUNNING' || st === 'ACCEL' ? 'running' :
      (st === 'FAULT' ? 'fault' : (st === 'JOG' ? 'jog' : 'stopped'))
    );
  }
  if ($('vfdStatusText')) $('vfdStatusText').textContent = vfd.fault_code ? `FAULT (${vfd.fault_code})` : st;
  if ($('vfdDirText')) $('vfdDirText').textContent = currentVfdDir === 'REV' ? 'REVERSE (REV)' : 'FORWARD (FWD)';
  if ($('vfdModeText')) $('vfdModeText').textContent = vfd.vf_mode || 'Linear V/F';
  if ($('vfdSourceText')) $('vfdSourceText').textContent = vfd.control_source || 'Direct Ethernet Modbus TCP';
  if ($('btnVfdDirLabel')) $('btnVfdDirLabel').textContent = 'Arah: ' + currentVfdDir;

  // 3. 8 KPI Telemetri VFD
  if ($('vfd_out_freq')) $('vfd_out_freq').textContent = fmt(vfd.output_freq, 2);
  if ($('vfd_target_disp')) $('vfd_target_disp').textContent = fmt(vfd.target_freq, 2) + ' Hz';
  if ($('vfd_rpm')) $('vfd_rpm').textContent = fmt(vfd.motor_rpm, 1);
  if ($('vfd_sync_rpm')) {
    const syncRpm = (120.0 * (vfd.output_freq || 0)) / (vfd.motor_poles || 4);
    $('vfd_sync_rpm').textContent = fmt(syncRpm, 1) + ' RPM';
  }
  if ($('vfd_out_volt')) $('vfd_out_volt').textContent = fmt(vfd.output_volt, 2);
  if ($('vfd_out_curr')) $('vfd_out_curr').textContent = fmt(vfd.output_curr, 2);
  if ($('vfd_curr_load')) {
    const ld = ((vfd.output_curr || 0) / 30.0) * 100.0;
    $('vfd_curr_load').textContent = fmt(ld, 1) + '%';
  }
  if ($('vfd_torque_nm')) $('vfd_torque_nm').textContent = fmt(vfd.motor_torque_nm, 2);
  if ($('vfd_torque_pct')) $('vfd_torque_pct').textContent = fmt(vfd.motor_torque_pct, 1) + '%';
  if ($('vfd_out_pwr')) $('vfd_out_pwr').textContent = fmt(vfd.output_power, 2);
  if ($('vfd_in_pwr')) $('vfd_in_pwr').textContent = fmt(vfd.input_power, 2) + ' kW';
  if ($('vfd_dc_bus')) $('vfd_dc_bus').textContent = fmt(vfd.dc_bus_volt, 1);
  if ($('vfd_eff')) $('vfd_eff').textContent = fmt(vfd.inverter_eff, 2);
  if ($('vfd_temp')) $('vfd_temp').textContent = fmt(vfd.heatsink_temp, 1) + ' °C';

  if ($('vfdTempBadge')) {
    const t = vfd.heatsink_temp || 38.0;
    if (t < 55) {
      $('vfdTempBadge').className = 'badge-tag green';
      $('vfdTempBadge').textContent = 'Normal';
    } else if (t < 75) {
      $('vfdTempBadge').className = 'badge-tag gold';
      $('vfdTempBadge').textContent = 'Hangat';
    } else {
      $('vfdTempBadge').className = 'badge-tag coral';
      $('vfdTempBadge').textContent = 'Overheat';
    }
  }

  // 4. Slider & Input Setpoint
  if ($('vfdSliderVal') && document.activeElement !== $('vfdFreqSlider')) {
    $('vfdSliderVal').textContent = fmt(vfd.target_freq, 2);
    $('vfdFreqSlider').value = vfd.target_freq;
  }
  if ($('vfdFreqInput') && document.activeElement !== $('vfdFreqInput')) {
    $('vfdFreqInput').value = fmt(vfd.target_freq, 2);
  }

  // 5. Kurva V/F Dinamis
  if (chartVf) {
    chartVf.data.datasets[1].data = [{ x: vfd.output_freq || 0, y: vfd.output_volt || 0 }];
    if (activeTab === 'tab-vfd') {
      chartVf.update('none');
    }
  }
  if ($('vf_ratio_disp')) {
    const f = vfd.output_freq || 0;
    const v = vfd.output_volt || 0;
    $('vf_ratio_disp').textContent = f > 0 ? (v / f).toFixed(2) + ' V/Hz' : '7.76 V/Hz';
  }
  if ($('vf_region_disp')) {
    const f = vfd.output_freq || 0;
    $('vf_region_disp').textContent = f <= 50 ? 'Torsi Konstan (≤ 50Hz)' : 'Field Weakening (> 50Hz)';
  }

  // 6. Analisis Teknik & Neraca Daya
  if ($('an_pin')) $('an_pin').textContent = fmt(vfd.input_power, 2) + ' kW';
  if ($('an_pout')) $('an_pout').textContent = fmt(vfd.output_power, 2) + ' kW';
  if ($('an_ploss')) {
    const ploss = Math.max(0, (vfd.input_power || 0) - (vfd.output_power || 0));
    $('an_ploss').textContent = fmt(ploss, 2) + ' kW';
  }
  if ($('an_eff')) $('an_eff').textContent = fmt(vfd.inverter_eff, 2) + ' %';

  // Analisis Hukum Afinitas
  if ($('an_save_kw')) $('an_save_kw').textContent = fmt(vfd.energy_saved_kw, 2);
  if ($('an_save_pct')) $('an_save_pct').textContent = 'Hemat ' + fmt(vfd.energy_saved_pct, 1) + '%';
  if ($('an_save_kwh')) $('an_save_kwh').textContent = fmt((vfd.energy_saved_kw || 0) * 24.0, 1);
  if ($('an_save_rp')) {
    const rp = vfd.savings_rp_month || 0;
    $('an_save_rp').textContent = 'Rp ' + Math.round(rp).toLocaleString('id-ID');
  }

  // Korelasi Harmonisa Grid
  if (L) {
    if ($('vfd_grid_thdv')) $('vfd_grid_thdv').textContent = fmt(L.thd_v_avg, 2);
    if ($('vfd_grid_thdi')) $('vfd_grid_thdi').textContent = fmt(L.thd_i_avg, 2);
    if ($('vfd_grid_pf')) $('vfd_grid_pf').textContent = fmt(L.pf_avg, 2);
  }

  // 7. Auto refresh datalog jika tab VFD aktif
  if (activeTab === 'tab-vfd') {
    refreshVfdDatalog(false);
  }
}

let vfdDatalogBusy = false;
async function refreshVfdDatalog(manual = false) {
  if (vfdDatalogBusy) return;
  vfdDatalogBusy = true;
  try {
    const res = await api('/api/vfd/datalog?n=25');
    if (res && res.datalog && $('vfdDatalogTbody')) {
      const rows = res.datalog.slice().reverse();
      if (!rows.length) {
        $('vfdDatalogTbody').innerHTML = '<tr><td colspan="14" class="text-center">Belum ada data rekaman operasi VFD.</td></tr>';
      } else {
        $('vfdDatalogTbody').innerHTML = rows.map(r => `
          <tr>
            <td class="mono"><b>${esc(r.t)}</b></td>
            <td><span class="badge-tag ${r.status === 'RUNNING' ? 'green' : (r.status === 'FAULT' ? 'coral' : 'grey')}">${esc(r.status)}</span></td>
            <td class="mono">${esc(r.dir)}</td>
            <td class="mono">${fmt(r.target_freq, 2)}</td>
            <td class="mono text-teal"><b>${fmt(r.output_freq, 2)}</b></td>
            <td class="mono">${fmt(r.rpm, 1)}</td>
            <td class="mono">${fmt(r.v_out, 1)}</td>
            <td class="mono">${fmt(r.i_out, 2)}</td>
            <td class="mono">${fmt(r.torque_nm, 2)}</td>
            <td class="mono text-dark"><b>${fmt(r.p_out, 2)}</b></td>
            <td class="mono">${fmt(r.p_in, 2)}</td>
            <td class="mono text-teal">${fmt(r.eff, 1)}</td>
            <td class="mono">${fmt(r.dc_bus, 1)}</td>
            <td class="mono">${fmt(r.temp, 1)}</td>
          </tr>
        `).join('');
      }
    }
  } catch (err) {
    if (manual) console.error('Gagal memuat datalog VFD:', err);
  } finally {
    vfdDatalogBusy = false;
  }
}

async function sendVfdControl(action, payload = {}) {
  try {
    const res = await api('/api/vfd/control', {
      method: 'POST',
      body: JSON.stringify({ action, ...payload })
    });
    tick();
    return res;
  } catch (err) {
    alert('Gagal mengirim perintah VFD: ' + (err.message || err));
  }
}

// Inisialisasi event listener VFD
function setupVfdEvents() {
  // Shortcut toolbar ke VFD
  if ($('btnQuickVfd')) {
    $('btnQuickVfd').onclick = () => {
      const vfdTabBtn = document.querySelector('.nav-item[data-tab="tab-vfd"]');
      if (vfdTabBtn) vfdTabBtn.click();
      setTimeout(() => {
        const c = document.querySelector('.vfd-eth-card');
        if (c) c.scrollIntoView({ behavior: 'smooth' });
      }, 100);
    };
  }

  // Tombol aksi Ethernet
  if ($('btnVfdEthConnect')) {
    $('btnVfdEthConnect').onclick = async () => {
      const isConn = $('vfdEthStatusPill') && $('vfdEthStatusPill').classList.contains('connected');
      if (isConn) {
        await api('/api/vfd/ethernet/disconnect', { method: 'POST', body: '{}' });
      } else {
        const ip = $('vfdEthIp') ? $('vfdEthIp').value.trim() : '192.168.10.2';
        const port = $('vfdEthPort') ? parseInt($('vfdEthPort').value) : 502;
        const slave_id = $('vfdEthSlave') ? parseInt($('vfdEthSlave').value) : 1;
        const mode = $('vfdDriverMode') ? $('vfdDriverMode').value : 'SIMULATION';
        await api('/api/vfd/ethernet/connect', {
          method: 'POST',
          body: JSON.stringify({ ip, port, slave_id, mode })
        });
      }
      tick();
    };
  }

  if ($('btnVfdEthPing')) {
    $('btnVfdEthPing').onclick = async () => {
      const ip = $('vfdEthIp') ? $('vfdEthIp').value.trim() : '192.168.10.2';
      const port = $('vfdEthPort') ? parseInt($('vfdEthPort').value) : 502;
      $('btnVfdEthPing').disabled = true;
      $('btnVfdEthPing').textContent = 'Menguji...';
      try {
        const r = await api('/api/vfd/ethernet/ping', {
          method: 'POST',
          body: JSON.stringify({ ip, port })
        });
        if (r.ok) {
          alert(`✅ Sukses! TCP Handshake ke ${ip}:${port} berhasil.\nLatensi: ${r.ping_ms} ms\nStatus: ${r.message}`);
        } else {
          alert(`⚠️ Gagal terhubung ke ${ip}:${port}!\nKeterangan: ${r.message || r.error}\n\nTips: Periksa apakah kabel LAN terpasang & IP VFD sudah disetel satu subnet (192.168.10.x).`);
        }
      } catch (e) {
        alert('Galat pengujian ping: ' + e.message);
      } finally {
        $('btnVfdEthPing').disabled = false;
        $('btnVfdEthPing').innerHTML = '<span>📶 Test Ping / Latensi</span>';
        tick();
      }
    };
  }

  if ($('btnVfdEthScan')) {
    $('btnVfdEthScan').onclick = async () => {
      $('btnVfdEthScan').disabled = true;
      $('btnVfdEthScan').textContent = 'Memindai...';
      try {
        const r = await api('/api/vfd/ethernet/scan', { method: 'POST', body: '{}' });
        if (r.found && r.found.length) {
          const list = r.found.map(f => `${f.ip}:${f.port} (${f.label})`).join('\n');
          alert(`Ditemukan ${r.found.length} perangkat aktif di subnet LAN:\n\n${list}\n\nIP pertama otomatis diisikan.`);
          if ($('vfdEthIp')) $('vfdEthIp').value = r.found[0].ip;
          if ($('vfdEthPort')) $('vfdEthPort').value = r.found[0].port;
        } else {
          alert('Tidak ditemukan perangkat aktif pada port 502/80 di subnet 192.168.10.x.\nPastikan kabel LAN tercolok dan VFD dalam keadaan ON.');
        }
      } catch (e) {
        alert('Gagal memindai subnet: ' + e.message);
      } finally {
        $('btnVfdEthScan').disabled = false;
        $('btnVfdEthScan').innerHTML = '<span>🔎 Scan Subnet (192.168.10.x)</span>';
        tick();
      }
    };
  }

  if ($('btnVfdEthToggleTraffic')) {
    $('btnVfdEthToggleTraffic').onclick = () => {
      const box = $('vfdTrafficBox');
      if (box) box.style.display = box.style.display === 'none' ? 'block' : 'none';
    };
  }

  if ($('btnVfdEthHelpToggle')) {
    $('btnVfdEthHelpToggle').onclick = () => {
      const box = $('vfdEthHelpBox');
      if (box) box.style.display = box.style.display === 'none' ? 'block' : 'none';
    };
  }

  if ($('btnClearVfdTraffic')) {
    $('btnClearVfdTraffic').onclick = async () => {
      await api('/api/vfd/ethernet/traffic/clear', { method: 'POST', body: '{}' });
      tick();
    };
  }

  document.querySelectorAll('.btn-preset-ip').forEach(btn => {
    btn.onclick = () => {
      if ($('vfdEthIp')) $('vfdEthIp').value = btn.dataset.ip;
      if ($('vfdEthPort')) $('vfdEthPort').value = btn.dataset.port;
    };
  });

  // Cockpit Action Buttons
  if ($('btnVfdStart')) $('btnVfdStart').onclick = () => sendVfdControl('start');
  if ($('btnVfdStop')) $('btnVfdStop').onclick = () => sendVfdControl('stop');
  if ($('btnVfdEstop')) $('btnVfdEstop').onclick = () => sendVfdControl('estop');
  if ($('btnVfdJog')) $('btnVfdJog').onclick = () => sendVfdControl('jog');
  if ($('btnVfdResetFault')) $('btnVfdResetFault').onclick = () => sendVfdControl('reset_fault');
  if ($('btnVfdDir')) {
    $('btnVfdDir').onclick = () => {
      const newDir = currentVfdDir === 'FWD' ? 'REV' : 'FWD';
      sendVfdControl('dir', { direction: newDir });
    };
  }

  // Slider & Presets Setpoint
  if ($('vfdFreqSlider')) {
    $('vfdFreqSlider').oninput = function() {
      if ($('vfdSliderVal')) $('vfdSliderVal').textContent = parseFloat(this.value).toFixed(2);
    };
    $('vfdFreqSlider').onchange = function() {
      sendVfdControl('set_freq', { freq: parseFloat(this.value) });
    };
  }

  document.querySelectorAll('.btn-preset-freq').forEach(b => {
    b.onclick = () => {
      const f = parseFloat(b.dataset.freq);
      if ($('vfdFreqSlider')) $('vfdFreqSlider').value = f;
      if ($('vfdSliderVal')) $('vfdSliderVal').textContent = f.toFixed(2);
      sendVfdControl('set_freq', { freq: f });
    };
  });

  if ($('btnApplyFreq')) {
    $('btnApplyFreq').onclick = () => {
      const f = parseFloat($('vfdFreqInput').value);
      if (!isNaN(f)) sendVfdControl('set_freq', { freq: f });
    };
  }

  // Parameter Save
  if ($('btnSaveVfdParams')) {
    $('btnSaveVfdParams').onclick = () => {
      const acc = parseFloat($('vfdAccTime').value);
      const dec = parseFloat($('vfdDecTime').value);
      const vf = $('vfdVfMode').value;
      const poles = parseInt($('vfdMotorPoles').value);
      sendVfdControl('set_params', { acc_time: acc, dec_time: dec, vf_mode: vf, motor_poles: poles });
      alert('Parameter VFD berhasil disimpan & diterapkan!');
    };
  }

  // Datalog Actions
  if ($('btnVfdRefreshDatalog')) $('btnVfdRefreshDatalog').onclick = () => refreshVfdDatalog(true);
  if ($('btnVfdClearDatalog')) {
    $('btnVfdClearDatalog').onclick = async () => {
      if (confirm('Apakah Anda yakin ingin menghapus seluruh riwayat datalog VFD?')) {
        await api('/api/vfd/datalog/clear', { method: 'POST', body: '{}' });
        refreshVfdDatalog(true);
      }
    };
  }
  if ($('btnVfdExportDatalog')) {
    $('btnVfdExportDatalog').onclick = () => {
      window.open('/api/vfd/datalog/export', '_blank');
    };
  }
}

/* ---------------- Harmonics Table & Chart Logic ---------------- */
function updateHarmonicsDisplay() {
  const isV = activeHarmonicsMode === 'V';
  const data = (isV ? latestHarmonicsV : latestHarmonicsI) || new Array(8).fill(null);
  chartHarmonics.data.datasets[0].data = data;
  chartHarmonics.data.datasets[0].backgroundColor = isV
    ? [THEME.green, THEME.teal, THEME.teal, THEME.teal, THEME.teal, THEME.teal, THEME.teal, THEME.teal]
    : [THEME.green, THEME.gold, THEME.gold, THEME.gold, THEME.gold, THEME.gold, THEME.gold, THEME.gold];
  chartHarmonics.update('none');

  const orders = [
    { name: 'H1', freq: 50, desc: 'Fundamental' },
    { name: 'H3', freq: 150, desc: 'Harmonisa ke-3 (Triplen)' },
    { name: 'H5', freq: 250, desc: 'Harmonisa ke-5 (Urutan Negatif)' },
    { name: 'H7', freq: 350, desc: 'Harmonisa ke-7 (Urutan Positif)' },
    { name: 'H9', freq: 450, desc: 'Harmonisa ke-9 (Triplen)' },
    { name: 'H11', freq: 550, desc: 'Harmonisa ke-11' },
    { name: 'H13', freq: 650, desc: 'Harmonisa ke-13' },
    { name: 'H15', freq: 750, desc: 'Harmonisa ke-15' }
  ];

  $('harmonicsTbody').innerHTML = orders.map((o, idx) => {
    const vMag = latestHarmonicsV && latestHarmonicsV[idx] != null ? latestHarmonicsV[idx].toFixed(2) : '--';
    const iMag = latestHarmonicsI && latestHarmonicsI[idx] != null ? latestHarmonicsI[idx].toFixed(2) : '--';
    const noData = vMag === '--';
    const isNormal = idx === 0 || noData || Number(vMag) <= 3.0;
    return `<tr>
      <td><b>${o.name}</b></td>
      <td class="mono">${o.freq} Hz</td>
      <td>${o.desc}</td>
      <td class="mono"><b>${vMag} %</b></td>
      <td class="mono"><b>${iMag} %</b></td>
      <td><span class="badge-tag ${noData ? 'grey' : (isNormal ? 'green' : 'gold')}">${noData ? 'Belum ada data' : (isNormal ? 'Normal' : 'Tinggi')}</span></td>
    </tr>`;
  }).join('');
}

$('btnHarmonicsV').onclick = () => {
  activeHarmonicsMode = 'V';
  $('btnHarmonicsV').classList.add('active');
  $('btnHarmonicsI').classList.remove('active');
  updateHarmonicsDisplay();
};

$('btnHarmonicsI').onclick = () => {
  activeHarmonicsMode = 'I';
  $('btnHarmonicsI').classList.add('active');
  $('btnHarmonicsV').classList.remove('active');
  updateHarmonicsDisplay();
};

/* ---------------- Polling Data (tanpa tumpang tindih) ---------------- */
let tickBusy = false;
async function tick() {
  if (tickBusy) return;
  tickBusy = true;
  try {
    const data = await api('/api/data?n=' + chartTimeWindow);
    render(data);
  } catch (e) {
    console.error('Galat tick/render:', e);
    setLivePill('error', 'Server Offline / Galat Render (lihat Console F12)');
  } finally {
    tickBusy = false;
  }
}

/* ---------------- Koneksi Ethernet ---------------- */
async function connectTo(host) {
  const r = await api('/api/connect', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ host })
  });
  if (r.error) {
    $('alertBanner').classList.remove('hidden');
    $('alertMsg').textContent = r.error;
  }
  tick();
}

$('btnConnect').onclick = async () => {
  if (isConnected) {
    await api('/api/disconnect', { method: 'POST' });
    tick();
  } else {
    await connectTo($('hostInput').value.trim() || 'COM5');
  }
};

if ($('btnQuickCom')) {
  $('btnQuickCom').onclick = () => {
    $('hostInput').value = 'COM5';
    connectTo('COM5');
  };
}

if ($('btnQuickIp')) {
  $('btnQuickIp').onclick = () => {
    $('hostInput').value = '192.168.10.2';
    connectTo('192.168.10.2');
  };
}

if ($('btnSimulate')) {
  $('btnSimulate').onclick = () => connectTo('DEMO');
}

/* ---------------- SIDEBAR BUKA-TUTUP (DRAWER) ---------------- */
const sidebar = $('appSidebar');
const overlay = $('sidebarOverlay');
const toggleBtn = $('sidebarToggleBtn');
const closeBtn = $('sidebarCloseBtn');

function toggleSidebar() {
  if (window.innerWidth >= 1025) {
    document.body.classList.toggle('sidebar-closed');
    setTimeout(() => ALL_CHARTS.forEach(c => c.resize()), 300);
  } else {
    sidebar.classList.toggle('open');
    overlay.classList.toggle('active');
  }
}

function closeSidebar() {
  sidebar.classList.remove('open');
  overlay.classList.remove('active');
}

toggleBtn.onclick = toggleSidebar;
closeBtn.onclick = closeSidebar;
overlay.onclick = closeSidebar;

// Pindah tab; tutup sidebar pada layar mobile
document.querySelectorAll('.nav-item').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));

    btn.classList.add('active');
    const targetId = btn.getAttribute('data-tab');
    if ($(targetId)) {
      $(targetId).classList.add('active');
      activeTab = targetId;
      // Canvas di tab tersembunyi berukuran 0; ukur ulang setelah tab tampil lalu gambar
      requestAnimationFrame(() => {
        (TAB_CHARTS[targetId] || []).forEach(c => { c.resize(); c.update('none'); });
      });
      if (targetId === 'tab-harmonics') updateHarmonicsDisplay();
      if (targetId === 'tab-vfd') {
        initChartVf();
        refreshVfdDatalog(false);
      }
      tick();   // segarkan tabel/riwayat tab yang baru dibuka
    }

    if (window.innerWidth < 1025) {
      closeSidebar();
    }
  });
});

/* ---------------- Chart Length Selector (Tab 6) ---------------- */
document.querySelectorAll('.chart-len-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.chart-len-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    chartTimeWindow = parseInt(btn.getAttribute('data-len'), 10) || 60;
    tick();
  });
});

/* ---------------- Hapus Riwayat & Event Log ---------------- */
$('btnClearHistory').onclick = async () => {
  if (!confirm('Hapus semua riwayat data, statistik sesi, dan akumulasi energi?\nTindakan ini tidak dapat dibatalkan.')) return;
  try {
    await api('/api/history/clear', { method: 'POST' });
    location.reload();   // segarkan seluruh tampilan agar semua nilai kembali kosong
  } catch (e) {
    $('alertBanner').classList.remove('hidden');
    $('alertMsg').textContent = 'Gagal menghapus riwayat: server tidak merespons';
  }
};

$('btnClearEvents').onclick = async () => {
  if (!confirm('Hapus semua catatan kejadian sistem?')) return;
  try {
    await api('/api/events/clear', { method: 'POST' });
    tick();
  } catch (e) {
    $('alertBanner').classList.remove('hidden');
    $('alertMsg').textContent = 'Gagal menghapus log: server tidak merespons';
  }
};

/* ---------------- Clock Real-Time ---------------- */
function updateClock() {
  const now = new Date();
  $('clockDate').textContent = now.toLocaleDateString('id-ID', {
    weekday: 'short', day: 'numeric', month: 'short'
  });
  $('clockTime').textContent = now.toLocaleTimeString('id-ID', { hour12: false });
}

/* ---------------- Mode Selection (1-Phase / 3-Phase / Auto) ---------------- */
if ($('modeSelect')) {
  $('modeSelect').onchange = async () => {
    await api('/api/mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: $('modeSelect').value })
    });
    tick();
  };
}

/* ---------------- Ekspor Laporan Excel / PDF ----------------
 * Mengunduh lewat fetch agar galat dari server (mis. belum ada data) tampil di banner, bukan diam saja.
 * Tombol dicari lewat ID (btnExportXlsx, btnExportExcel, btnExcel, btnXlsx, btnExportPdf, btnPdf);
 * jika tidak ada, dicari lewat teks tombol yang memuat "Excel" / "PDF". */
async function downloadReport(url, fallbackName, btn) {
  if (btn.dataset.busy === '1') return;
  btn.dataset.busy = '1';
  btn.style.opacity = '0.6';
  btn.style.pointerEvents = 'none';
  try {
    const res = await fetch(url);
    const ct = res.headers.get('Content-Type') || '';
    if (!res.ok || ct.includes('application/json')) {
      let msg = 'Gagal membuat laporan (HTTP ' + res.status + ')';
      try { const j = await res.json(); if (j && j.error) msg = j.error; } catch (_) { /* abaikan */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    let name = fallbackName;
    const cd = res.headers.get('Content-Disposition') || '';
    const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
    if (m) { try { name = decodeURIComponent(m[1]); } catch (_) { name = m[1]; } }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
  } catch (e) {
    console.error('Ekspor gagal:', e);
    if ($('alertBanner') && $('alertMsg')) {
      $('alertBanner').classList.remove('hidden');
      $('alertMsg').textContent = e.message || 'Ekspor gagal';
    } else {
      alert(e.message || 'Ekspor gagal');
    }
  } finally {
    btn.dataset.busy = '0';
    btn.style.opacity = '';
    btn.style.pointerEvents = '';
  }
}

function bindExport(ids, textRe, url, name) {
  let els = ids.map($).filter(Boolean);
  if (!els.length) {
    els = Array.from(document.querySelectorAll('button, a')).filter(el =>
      !el.classList.contains('nav-item') && el.textContent.trim().length < 40 && textRe.test(el.textContent));
  }
  els.forEach(el => {
    if (el.dataset.exportBound) return;
    el.dataset.exportBound = '1';
    el.addEventListener('click', ev => {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      downloadReport(url, name, el);
    }, true);
  });
}
bindExport(['btnExportXlsx', 'btnExportExcel', 'btnExcel', 'btnXlsx'], /excel|xlsx/i, '/api/export/xlsx', 'PM5350_Metering.xlsx');
bindExport(['btnExportPdf', 'btnPdf'], /pdf/i, '/api/export/pdf', 'PM5350_Laporan.pdf');

/* ---------------- Startup Initialization ---------------- */
setInterval(updateClock, 1000);
updateClock();
initChartVf();
setupVfdEvents();
tick();
setInterval(tick, 1000);