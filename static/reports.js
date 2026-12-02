/* Reports page: period picker, fleet KPIs, daily trend charts, unit tables.
   Uses fetchJson, escapeHtml, fmtNum, fmtPower from app.js. */

const REPORT_THEMES = {
  screen: { surface: "#1a2332", grid: "#2d3a4f", text: "#8b9cb3", bar: "#3b82f6", empty: "#2d3a4f" },
  print: { surface: "#ffffff", grid: "#d9dee7", text: "#4b5563", bar: "#2563eb", empty: "#d9dee7" },
};

const report = { data: null, theme: "screen", charts: [] };

function reportParams() {
  const params = new URLSearchParams(window.location.search);
  const preset = params.get("preset") || "last_week";
  const out = { preset, location: params.get("location") || "", station: params.get("station") || "" };
  if (preset === "custom") {
    out.start = params.get("start") || "";
    out.end = params.get("end") || "";
  }
  return out;
}

/* Current picker state, so changing the period keeps the location / station and vice versa. */
function currentParams(overrides = {}) {
  const base = reportParams();
  return { ...base, ...overrides };
}

function reportQuery(p) {
  const q = new URLSearchParams({ preset: p.preset });
  if (p.preset === "custom") {
    q.set("start", p.start);
    q.set("end", p.end);
  }
  if (p.location) q.set("location", p.location);
  if (p.station) q.set("station", p.station);
  return q.toString();
}

function fmtPct(value, digits = 2) {
  if (value == null) return "—";
  return `${fmtNum(value, value >= 99.995 || value === 0 ? 0 : digits)}%`;
}

function fmtDuration(minutes) {
  if (minutes == null) return "—";
  const total = Math.round(minutes);
  if (total <= 0) return "0m";
  const d = Math.floor(total / 1440);
  const h = Math.floor((total % 1440) / 60);
  const m = total % 60;
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

function pctLevel(value) {
  if (value == null) return "none";
  if (value >= 99.9) return "good";
  if (value >= 99) return "warn";
  return "bad";
}

/* Deltas only mean something when the previous period has a fair amount of data. */
function comparable(curSamples, prevSamples) {
  return prevSamples != null && prevSamples >= Math.max(10, 0.25 * (curSamples || 0));
}

/* Change vs previous period. betterUp: true if an increase is good. */
function deltaHtml(cur, prev, { betterUp = true, unit = "", digits = 1, pct = false } = {}) {
  if (cur == null || prev == null) return "";
  if (cur === 0 && prev === 0) return "";
  let diff = cur - prev;
  let text;
  if (pct) {
    if (!prev) return "";
    diff = ((cur - prev) / Math.abs(prev)) * 100;
    text = `${fmtNum(Math.abs(diff), 1)}%`;
  } else {
    text = `${fmtNum(Math.abs(diff), digits)}${unit}`;
  }
  if (Math.abs(diff) < 10 ** -digits / 2) {
    return "";
  }
  const up = diff > 0;
  const good = up === betterUp;
  return `<span class="delta ${good ? "delta-good" : "delta-bad"}" title="vs previous period">${up ? "▲" : "▼"} ${text}</span>`;
}

function kpiCard(label, value, delta, hint) {
  return `
    <div class="summary-card">
      <div class="label">${escapeHtml(label)}</div>
      <div class="value">${value}</div>
      <div class="kpi-foot">${delta || ""}${hint ? ` <span class="sub">${escapeHtml(hint)}</span>` : ""}</div>
    </div>`;
}

function renderKpis(data) {
  const f = data.fleet;
  const prevAll = data.previous_fleet || {};
  const p = comparable(f.tx_samples, prevAll.tx_samples) ? prevAll : {};
  const ps = comparable(f.stl_samples, prevAll.stl_samples) ? prevAll : {};
  const pa = data.alarms_comparable ? prevAll : {};
  const el = document.getElementById("kpis");
  el.innerHTML = [
    kpiCard(data.scope?.active ? "On air" : "Fleet on air", fmtPct(f.on_air_pct), deltaHtml(f.on_air_pct, p.on_air_pct, { unit: " pts", digits: 2 })),
    kpiCard("TX reachable", fmtPct(f.uptime_pct), deltaHtml(f.uptime_pct, p.uptime_pct, { unit: " pts", digits: 2 })),
    kpiCard("Off-air time", fmtDuration(f.off_air_minutes), deltaHtml(f.off_air_minutes / 60, (p.off_air_minutes ?? null) == null ? null : p.off_air_minutes / 60, { betterUp: false, unit: " h" }), f.backup_transmitters ? `main TX · ${f.backup_transmitters} backup excluded` : "all TX"),
    kpiCard("Alarms", fmtNum(f.alarms, 0), deltaHtml(f.alarms, pa.alarms, { betterUp: false, digits: 0 }), `${fmtDuration(f.alarm_minutes)} in alarm`),
    kpiCard("STL link up", fmtPct(f.stl_link_up_pct), deltaHtml(f.stl_link_up_pct, ps.stl_link_up_pct, { unit: " pts", digits: 2 })),
    kpiCard("TX under 99% on air", fmtNum(f.units_below_99, 0), deltaHtml(f.units_below_99, p.units_below_99, { betterUp: false, digits: 0 }), `of ${f.transmitters}`),
  ].join("");
}

function sparkline(values) {
  const nums = values.filter((v) => v != null);
  if (nums.length < 2) return `<span class="sub">—</span>`;
  const w = 96;
  const h = 24;
  const min = Math.min(...nums);
  const max = Math.max(...nums);
  const span = max - min || 1;
  const step = values.length > 1 ? w / (values.length - 1) : w;
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v == null) {
      pen = false;
      return;
    }
    const x = (i * step).toFixed(1);
    const y = (h - 3 - ((v - min) / span) * (h - 6)).toFixed(1);
    d += `${pen ? "L" : "M"}${x} ${y} `;
    pen = true;
  });
  const title = `Daily average: ${fmtPower(min)} – ${fmtPower(max)}`;
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${escapeHtml(title)}"><title>${escapeHtml(title)}</title><path d="${d.trim()}" /></svg>`;
}

function pctCell(value, prev, title = "", neutral = false) {
  return `<td class="num"><span class="pct pct-${neutral ? "plain" : pctLevel(value)}" title="${escapeHtml(title)}">${fmtPct(value)}</span>${
    prev !== undefined ? ` ${deltaHtml(value, prev, { unit: " pts", digits: 2 })}` : ""
  }</td>`;
}

function placeCell(unit) {
  const parts = [unit.location, unit.station].filter(Boolean);
  return `<td>${parts.length ? escapeHtml(parts.join(" · ")) : '<span class="sub">—</span>'}</td>`;
}

function renderTxTable(data) {
  const body = document.querySelector("#tx-table tbody");
  const series = data.daily.units;
  const rows = data.units.filter((u) => u.kind === "tx");
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="11" class="empty">No transmitters configured.</td></tr>`;
    return;
  }
  body.innerHTML = rows
    .map((u) => {
      const prev = comparable(u.samples, u.previous?.samples) ? u.previous : {};
      const daily = (series[`tx:${u.id}`] || []).map((d) => d.fwd_avg_w ?? null);
      const noData = !u.samples;
      const backup = u.role === "backup";
      const coverage = u.coverage_pct != null ? `Coverage ${fmtNum(u.coverage_pct, 1)}% of period` : "";
      return `
      <tr class="${noData ? "row-nodata" : ""}">
        <td><a href="/tx/${encodeURIComponent(u.id)}">${escapeHtml(u.name)}</a>${
          u.configured ? "" : ' <span class="sub">(removed)</span>'
        }${backup ? ' <span class="role-tag" title="Backup TX: normally off, not counted in off-air totals">Backup</span>' : ""}<div class="sub">${escapeHtml(u.model || "")}${noData ? " · no data" : ""}</div></td>
        ${placeCell(u)}
        ${pctCell(u.uptime_pct, undefined, coverage, true)}
        ${backup ? pctCell(u.on_air_pct, undefined, "Backup TX: time on air (normally off)", true) : pctCell(u.on_air_pct, prev.on_air_pct)}
        <td class="num">${backup ? `<span class="sub" title="Backup TX: not counted in off-air totals">${fmtDuration(u.off_air_minutes)} · not counted</span>` : fmtDuration(u.off_air_minutes)}</td>
        <td class="num">${fmtPower(u.fwd_avg_w)} ${deltaHtml(u.fwd_avg_w, prev.fwd_avg_w, { pct: true })}</td>
        <td class="num">${u.fwd_min_w == null ? "—" : `${fmtPower(u.fwd_min_w)} – ${fmtPower(u.fwd_max_w)}`}</td>
        <td>${sparkline(daily)}</td>
        <td class="num">${u.vswr_max == null ? "—" : fmtNum(u.vswr_max, 2)}</td>
        <td class="num">${u.temp_max_c == null ? "—" : `${fmtNum(u.temp_max_c, 1)} °C`}</td>
        <td class="num">${fmtNum(u.alarms, 0)} ${data.alarms_comparable ? deltaHtml(u.alarms, prev.alarms, { betterUp: false, digits: 0 }) : ""}</td>
      </tr>`;
    })
    .join("");
}

function renderStlTable(data) {
  const rows = data.units.filter((u) => u.kind === "stl");
  const section = document.getElementById("stl-section");
  section.hidden = !rows.length;
  const body = document.querySelector("#stl-table tbody");
  body.innerHTML = rows
    .map((u) => {
      const prev = comparable(u.samples, u.previous?.samples) ? u.previous : {};
      return `
      <tr class="${u.samples ? "" : "row-nodata"}">
        <td><a href="/stl/${encodeURIComponent(u.id)}">${escapeHtml(u.name)}</a>${u.samples ? "" : '<div class="sub">no data</div>'}</td>
        ${placeCell(u)}
        <td>${escapeHtml(u.model || "")}</td>
        ${pctCell(u.uptime_pct, undefined, "", true)}
        ${pctCell(u.link_up_pct, prev.link_up_pct)}
        <td class="num">${fmtDuration(u.link_down_minutes)}</td>
        <td class="num">${fmtNum(u.alarms, 0)} ${data.alarms_comparable ? deltaHtml(u.alarms, prev.alarms, { betterUp: false, digits: 0 }) : ""}</td>
        <td class="num">${fmtDuration(u.alarm_minutes)}</td>
      </tr>`;
    })
    .join("");
}

function renderTopAlarms(data) {
  const body = document.querySelector("#top-alarms tbody");
  if (!data.top_alarms.length) {
    body.innerHTML = `<tr><td colspan="3" class="empty">No alarms logged in this period.</td></tr>`;
    return;
  }
  body.innerHTML = data.top_alarms
    .map(
      (a) => `
      <tr>
        <td>${escapeHtml(a.unit)}${a.kind === "stl" ? ' <span class="sub">STL</span>' : ""}</td>
        <td>${escapeHtml(a.condition)}</td>
        <td class="num">${fmtNum(a.count, 0)}</td>
      </tr>`
    )
    .join("");
}

function dayLabel(iso, long = false) {
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(y, m - 1, d);
  return date.toLocaleDateString(undefined, long ? { weekday: "short", month: "short", day: "numeric" } : { month: "numeric", day: "numeric" });
}

/* Single-series daily bar chart with hover tooltip. */
function drawDailyBars(canvas, days, values, { max = null, integer = false, fmt = (v) => String(v), emptyText = "No data" } = {}) {
  const theme = REPORT_THEMES[report.theme];
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 600;
  const height = canvas.clientHeight || 200;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = theme.surface;
  ctx.fillRect(0, 0, width, height);

  const pad = { top: 14, right: 10, bottom: 24, left: 44 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const nums = values.filter((v) => v != null);
  ctx.font = "11px Segoe UI, sans-serif";
  if (!nums.length) {
    ctx.fillStyle = theme.text;
    ctx.fillText(emptyText, pad.left, height / 2);
    canvas._bars = [];
    return;
  }
  let top = max ?? Math.max(1, ...nums);
  if (max == null && integer) {
    top = Math.max(4, Math.ceil(top / 4) * 4);
  } else if (max == null) {
    const magnitude = 10 ** Math.floor(Math.log10(top));
    top = Math.ceil(top / magnitude) * magnitude;
  }
  const yOf = (v) => pad.top + plotH - (v / top) * plotH;

  ctx.strokeStyle = theme.grid;
  ctx.lineWidth = 1;
  ctx.fillStyle = theme.text;
  for (let i = 0; i <= 4; i++) {
    const v = (top * i) / 4;
    const y = Math.round(yOf(v)) + 0.5;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    const label = fmt(v, true);
    ctx.fillText(label, pad.left - 6 - ctx.measureText(label).width, y + 4);
  }

  const slot = plotW / days.length;
  const barW = Math.max(2, Math.min(28, slot - 2));
  const labelEvery = Math.ceil(days.length / Math.max(1, Math.floor(plotW / 44)));
  const bars = [];
  days.forEach((day, i) => {
    const x = pad.left + i * slot + (slot - barW) / 2;
    const v = values[i];
    if (v == null) {
      ctx.fillStyle = theme.empty;
      ctx.fillRect(x, pad.top + plotH - 2, barW, 2);
    } else {
      const y = yOf(v);
      const h = Math.max(v > 0 ? 2 : 0, pad.top + plotH - y);
      ctx.fillStyle = theme.bar;
      ctx.beginPath();
      const r = Math.min(4, barW / 2, h);
      if (ctx.roundRect) ctx.roundRect(x, pad.top + plotH - h, barW, h, [r, r, 0, 0]);
      else ctx.rect(x, pad.top + plotH - h, barW, h);
      ctx.fill();
    }
    bars.push({ x0: pad.left + i * slot, x1: pad.left + (i + 1) * slot, day, v });
    if (i % labelEvery === 0) {
      const label = dayLabel(day);
      ctx.fillStyle = theme.text;
      ctx.fillText(label, x + barW / 2 - ctx.measureText(label).width / 2, height - 7);
    }
  });
  canvas._bars = bars;
  canvas._fmt = fmt;
}

function bindChartHover(canvas) {
  if (canvas._hoverBound) return;
  canvas._hoverBound = true;
  const tip = document.getElementById("chart-tip");
  canvas.addEventListener("mousemove", (event) => {
    const rect = canvas.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const bar = (canvas._bars || []).find((b) => x >= b.x0 && x < b.x1);
    if (!bar) {
      tip.hidden = true;
      return;
    }
    tip.innerHTML = `<strong>${escapeHtml(dayLabel(bar.day, true))}</strong><br>${bar.v == null ? "No data" : escapeHtml(canvas._fmt(bar.v))}`;
    tip.hidden = false;
    tip.style.left = `${event.pageX + 12}px`;
    tip.style.top = `${event.pageY - 36}px`;
  });
  canvas.addEventListener("mouseleave", () => {
    tip.hidden = true;
  });
}

function drawReportCharts() {
  const data = report.data;
  if (!data) return;
  const days = data.daily.days;
  const onair = document.getElementById("chart-onair");
  const alarms = document.getElementById("chart-alarms");
  drawDailyBars(onair, days, data.daily.fleet.map((d) => d.on_air_pct), {
    max: 100,
    fmt: (v, axis) => (axis ? `${fmtNum(v, 0)}%` : `${fmtNum(v, 2)}% on air`),
    emptyText: "No reachable transmitter data in this period",
  });
  drawDailyBars(alarms, days, data.daily.fleet.map((d) => d.alarms), {
    integer: true,
    fmt: (v, axis) => (axis ? fmtNum(v, 0) : `${fmtNum(v, 0)} alarm${v === 1 ? "" : "s"}`),
  });
  bindChartHover(onair);
  bindChartHover(alarms);
}

function updateDownloads(params) {
  const q = reportQuery(params);
  document.getElementById("dl-summary").href = `/api/reports/summary.csv?${q}`;
  document.getElementById("dl-daily").href = `/api/reports/daily.csv?${q}`;
  document.getElementById("dl-alarms").href = `/api/reports/alarms.csv?${q}`;
}

function syncControls(params) {
  document.querySelectorAll("#preset-tabs button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.preset === params.preset);
  });
  const custom = document.getElementById("custom-range");
  custom.hidden = params.preset !== "custom";
}

function fillSelect(select, values, selected, allLabel) {
  const opts = [`<option value="">${escapeHtml(allLabel)}</option>`];
  const list = [...values];
  if (selected && !list.some((v) => v.toLowerCase() === selected.toLowerCase())) list.push(selected);
  for (const value of list) {
    const isSel = selected && value.toLowerCase() === selected.toLowerCase();
    opts.push(`<option value="${escapeHtml(value)}"${isSel ? " selected" : ""}>${escapeHtml(value)}</option>`);
  }
  select.innerHTML = opts.join("");
}

function renderScopePickers(data) {
  const opts = data.scope_options || { locations: [], stations: [], stations_by_location: {} };
  const { location, station } = data.scope;
  fillSelect(document.getElementById("scope-location"), opts.locations, location, "All locations");
  const stations = location ? opts.stations_by_location[location] || [] : opts.stations;
  fillSelect(document.getElementById("scope-station"), stations, station, "All stations");
}

function renderReport(data) {
  report.data = data;
  const period = data.period;
  const scope = data.scope || { active: false, label: "All locations" };
  const periodTitle = period.preset === "custom" ? period.label : `${period.preset_label}: ${period.label}`;
  const title = scope.active ? `${scope.label} — ${periodTitle}` : periodTitle;
  document.getElementById("period-label").textContent = title;
  document.getElementById("print-title").textContent = scope.active
    ? `ASMG Report — ${scope.label}`
    : "ASMG Transmitter Report";
  document.getElementById("print-period").textContent = `${period.label} · ${period.days} day${period.days === 1 ? "" : "s"}`;
  renderScopePickers(data);
  const canCompare = comparable(data.fleet.tx_samples, data.previous_fleet?.tx_samples);
  document.getElementById("period-sub").textContent =
    `${period.days} day${period.days === 1 ? "" : "s"} · ` +
    (canCompare
      ? `▲▼ compare with ${data.previous_period.label}`
      : `not enough data in ${data.previous_period.label} to compare`);
  document.getElementById("prev-label").textContent = data.previous_period.label;
  document.getElementById("generated-at").textContent = `Generated ${new Date(data.generated_at).toLocaleString()}.`;
  document.getElementById("report-empty").hidden = data.has_data;
  document.title = `Report ${scope.active ? `${scope.label} ` : ""}${period.label} — ASMG TX Dashboard`;
  if (period.preset === "custom") {
    document.getElementById("custom-start").value = period.first_day;
    document.getElementById("custom-end").value = period.last_day;
  }
  renderKpis(data);
  renderTxTable(data);
  renderStlTable(data);
  renderTopAlarms(data);
  drawReportCharts();
}

async function loadReport(params, push = false) {
  if (params.preset === "custom" && !(params.start && params.end)) {
    syncControls(params);
    return;
  }
  syncControls(params);
  updateDownloads(params);
  if (push) window.history.pushState(null, "", `/reports?${reportQuery(params)}`);
  const errorEl = document.getElementById("report-error");
  errorEl.hidden = true;
  try {
    renderReport(await fetchJson(`/api/reports?${reportQuery(params)}`));
  } catch (error) {
    errorEl.textContent = `Could not load report: ${error.message}`;
    errorEl.hidden = false;
  }
}

function setPrintTheme(printing) {
  report.theme = printing ? "print" : "screen";
  drawReportCharts();
}

function initReportsPage() {
  document.getElementById("preset-tabs").addEventListener("click", (event) => {
    const btn = event.target.closest("button[data-preset]");
    if (!btn) return;
    const preset = btn.dataset.preset;
    if (preset === "custom") {
      const startEl = document.getElementById("custom-start");
      const endEl = document.getElementById("custom-end");
      if (!startEl.value && report.data) startEl.value = report.data.period.first_day;
      if (!endEl.value && report.data) endEl.value = report.data.period.last_day;
      syncControls({ preset });
      startEl.focus();
      return;
    }
    loadReport(currentParams({ preset, start: "", end: "" }), true);
  });
  document.getElementById("scope-location").addEventListener("change", (event) => {
    const location = event.target.value;
    let station = document.getElementById("scope-station").value;
    // Keep the station only if it exists at the new location.
    const byLoc = report.data?.scope_options?.stations_by_location || {};
    if (location && station && !(byLoc[location] || []).includes(station)) station = "";
    loadReport(currentParams({ location, station }), true);
  });
  document.getElementById("scope-station").addEventListener("change", (event) => {
    loadReport(currentParams({ station: event.target.value }), true);
  });
  document.getElementById("custom-range").addEventListener("submit", (event) => {
    event.preventDefault();
    loadReport(
      currentParams({
        preset: "custom",
        start: document.getElementById("custom-start").value,
        end: document.getElementById("custom-end").value,
      }),
      true
    );
  });
  document.getElementById("print-btn").addEventListener("click", () => window.print());
  window.addEventListener("beforeprint", () => setPrintTheme(true));
  window.addEventListener("afterprint", () => setPrintTheme(false));
  window.addEventListener("popstate", () => loadReport(reportParams()));
  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(drawReportCharts, 150);
  });
  loadReport(reportParams());
}

document.addEventListener("DOMContentLoaded", () => {
  if (document.body.dataset.page === "reports") initReportsPage();
});
