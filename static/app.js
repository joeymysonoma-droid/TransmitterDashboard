const CATEGORY_ORDER = ["rf", "pa", "supply", "cooling", "control"];
const CATEGORY_LABELS = {
  rf: "RF",
  pa: "PA / Drive",
  supply: "Supplies",
  cooling: "Cooling",
  control: "Control",
};

const CHART_COLORS = [
  "#3b82f6",
  "#22d3ee",
  "#f59e0b",
  "#22c55e",
  "#a78bfa",
  "#fb7185",
  "#38bdf8",
  "#94a3b8",
  "#eab308",
  "#f97316",
];

const CHART_PROFILES = {
  nautel: [
    ["fwd_pwr_w", "Forward power"],
    ["rfl_pwr_w", "Reflected power"],
    ["vswr", "VSWR"],
    ["heatsink_temp_c", "Heatsink temperature"],
    ["pa_volts_v", "PA volts"],
    ["pa_current_1_a", "PA 1 current"],
    ["plus48_v", "+48V (LVPS)"],
    ["fan1_rpm", "Fan 1 RPM"],
  ],
  flexiva: [
    ["fwd_pwr_w", "Forward power"],
    ["rfl_pwr_w", "Reflected power"],
    ["vswr", "VSWR"],
    ["ipa_power_w", "IPA power"],
    ["heatsink_temp_c", "Front / heatsink temp"],
    ["front_temp_c", "Front temperature"],
    ["board_temp_c", "Board temperature"],
  ],
  aat: [
    ["fwd_pwr_w", "Forward power"],
    ["rfl_pwr_w", "Reflected power"],
    ["vswr", "VSWR"],
    ["heatsink_temp_c", "Heatsink temperature"],
    ["ambient_temp_c", "Ambient temperature"],
    ["pa_volts_v", "DC Voltage 1"],
    ["pa_current_1_a", "AC Current 1"],
    ["cur2_a", "AC Current 2"],
    ["cur3_a", "AC Current 3"],
  ],
  nxlink: [
    ["fwd_pwr_w", "Forward power"],
    ["rfl_pwr_w", "Reflected power"],
    ["vswr", "VSWR"],
    ["heatsink_temp_c", "Exhaust temperature"],
    ["intake_temperature", "Intake temperature"],
    ["pa_volts_v", "PA VDC"],
    ["pa_current_1_a", "Total PA current"],
    ["efficiency_dc_to_rf", "Efficiency"],
    ["fan1_rpm", "Fan speed"],
  ],
  crown: [
    ["fwd_pwr_w", "Forward power"],
    ["rfl_pwr_w", "Reflected power"],
    ["vswr", "VSWR"],
    ["heatsink_temp_c", "Heatsink temperature"],
    ["ambient_temp_c", "Ambient temperature"],
    ["pa_volts_v", "Voltage 1"],
    ["volt2", "Voltage 2"],
    ["pa_current_1_a", "Current 1"],
    ["cur2", "Current 2"],
  ],
  z5: [
    ["fwd_pwr_w", "Forward power"],
    ["rfl_pwr_w", "Reflected power"],
    ["vswr", "VSWR (from fwd/rfl)"],
    ["pa_volts_v", "PA volts"],
    ["pa_current_1_a", "PA current"],
    ["apc_ref", "APC reference"],
  ],
};

let knownAlertKeys = new Set();
let detailModel = "";
const shell = { transmitters: [], stl: [], alerts: null, summary: null, controls: null };
let pendingFocus = false;
let shellBound = false;
const UNASSIGNED = "Unassigned";

function fmtNum(value, digits = 1) {
  if (value == null || Number.isNaN(value)) return "—";
  return Number(value).toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtPower(w) {
  if (w == null) return "—";
  if (Math.abs(w) >= 1000) return `${fmtNum(w / 1000, 2)} kW`;
  return `${fmtNum(w, 1)} W`;
}

function fmtMeter(value, unit) {
  if (value == null) return "—";
  if (unit === "W") return fmtPower(value);
  if (unit === "rpm") return `${fmtNum(value, 0)} rpm`;
  if (unit === "°C") return `${fmtNum(value, 1)} °C`;
  if (unit === "V") return `${fmtNum(value, 2)} V`;
  if (unit === "A") return `${fmtNum(value, 2)} A`;
  if (unit === "%") return `${fmtNum(value, 2)} %`;
  if (!unit) return fmtNum(value, Number.isInteger(value) ? 0 : 2);
  return `${fmtNum(value, 2)} ${unit}`;
}

function fmtTime(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

function statusBadge(status) {
  return `<span class="badge badge-${status}">${status}</span>`;
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function modelFamily(model) {
  const m = String(model || "").toLowerCase();
  if (m.includes("flexiva") || m.includes("fax") || m.includes("gatesair")) return "flexiva";
  if (m.includes("aat") || m.includes("american")) return "aat";
  if (m.includes("crown") || m.includes("ecreso") || m.includes("audemat") || m.includes("fmngip")) {
    return "crown";
  }
  if (m.includes("nxlink") || m.includes("virtuoso")) return "nxlink";
  if (isZ5Model(m)) return "z5";
  return "nautel";
}

function isZ5Model(model) {
  const m = String(model || "").toLowerCase();
  return m === "z5" || m.includes("harris") || m.includes("z5-bridge") || m.includes("z5_bridge");
}

function chartProfileFor(model) {
  return CHART_PROFILES[modelFamily(model)] || CHART_PROFILES.nautel;
}

async function fetchJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const text = await res.text();
    let detail = text || res.statusText;
    try {
      const parsed = JSON.parse(text);
      if (parsed?.detail) detail = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
    } catch (_err) {
      /* keep raw text */
    }
    throw new Error(detail);
  }
  return res.json();
}

function showToast(title, body, isAlert = false) {
  const el = document.getElementById("toast");
  if (!el) return;
  document.getElementById("toast-title").textContent = title;
  document.getElementById("toast-body").textContent = body;
  el.classList.toggle("alert", isAlert);
  el.classList.add("visible");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.remove("visible"), 5000);
}

function updateTestEmailButton(alerts) {
  const btn = document.getElementById("test-email-btn");
  if (!btn) return;
  const ready = !!alerts?.email_ready;
  btn.disabled = !ready;
  btn.title = ready
    ? "Send a test email"
    : alerts?.email_reason || "Email not configured";
}

async function ackAlert(key) {
  const data = await fetchJson("/api/alerts/ack", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key }),
  });
  shell.alerts = data.alerts;
  renderAlerts(data.alerts);
  showToast("Acknowledged", key);
}

async function snoozeAlert(key, minutes = 60) {
  const data = await fetchJson("/api/alerts/snooze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, minutes }),
  });
  shell.alerts = data.alerts;
  renderAlerts(data.alerts);
  showToast("Snoozed", `${key} for ${minutes}m`);
}

async function sendTestEmail() {
  try {
    const data = await fetchJson("/api/alerts/test", { method: "POST" });
    shell.alerts = data.alerts;
    renderAlerts(data.alerts);
    showToast("Test email", "Sent successfully");
  } catch (err) {
    showToast("Test email failed", err.message || String(err), true);
  }
}

function renderAlertEvents(alerts) {
  const list = document.getElementById("alert-events");
  if (!list) return;
  const events = alerts?.recent_events || [];
  if (!events.length) {
    list.innerHTML = `<li class="empty">No recent events</li>`;
    return;
  }
  list.innerHTML = events
    .slice()
    .reverse()
    .map(
      (ev) => `
      <li>
        <span class="event-kind">${escapeHtml(ev.kind || "")}</span>
        <span>${escapeHtml(ev.message || "")}</span>
        <span class="event-time">${escapeHtml(fmtTime(ev.timestamp))}</span>
      </li>`
    )
    .join("");
}

function alertStamp(alert, alerts) {
  const events = alerts?.recent_events || [];
  for (let i = events.length - 1; i >= 0; i -= 1) {
    if (events[i].message === alert.message) return fmtTime(events[i].timestamp);
  }
  return "—";
}

function txForAlert(key) {
  const id = String(key || "").split(":")[0];
  if (id === "stl") return null;
  return shell.transmitters.find((tx) => tx.tx_id === id) || null;
}

function stlForAlert(key) {
  const parts = String(key || "").split(":");
  if (parts[0] !== "stl") return null;
  return shell.stl.find((item) => item.stl_id === parts[1]) || null;
}

function alertVisible(alert, sel) {
  const stl = stlForAlert(alert.key);
  if (stl) {
    if (sel.tx) return false;
    if (sel.stl && stl.stl_id !== sel.stl) return false;
    if (!onStation(stl, sel.station)) return false;
    if (sel.location && placeLabel(stl.location) !== sel.location) return false;
    return true;
  }
  const tx = txForAlert(alert.key);
  if (!tx) return !sel.location && !sel.station && !sel.tx && !sel.stl;
  if (sel.stl) return false;
  if (sel.tx && tx.tx_id !== sel.tx) return false;
  if (!onStation(tx, sel.station)) return false;
  if (sel.location && placeLabel(tx.location) !== sel.location) return false;
  return true;
}

function renderAlerts(alerts) {
  updateTestEmailButton(alerts);
  renderAlertEvents(alerts);

  const active = alerts?.active || [];
  const nextKeys = new Set(active.map((item) => item.key));
  for (const item of active) {
    if (!knownAlertKeys.has(item.key)) showToast("Alert", item.message, true);
  }
  knownAlertKeys = nextKeys;

  const list = document.getElementById("alert-list");
  if (!list) return;
  const isTable = list.tagName === "TBODY";
  const sel = readSelection();
  const visible = isTable ? active.filter((item) => alertVisible(item, sel)) : active;
  const count = document.getElementById("alarm-count");
  if (count) {
    count.textContent = `${visible.length} active`;
  }
  const banner = document.getElementById("alert-banner");
  if (banner) {
    const hasEvents = (alerts?.recent_events || []).length > 0;
    banner.classList.toggle("visible", visible.length > 0 || hasEvents);
  }
  if (!visible.length) {
    list.innerHTML = isTable
      ? `<tr><td colspan="6" class="empty">No active alerts</td></tr>`
      : `<li class="empty">No active alerts</li>`;
    return;
  }
  list.innerHTML = visible
    .map((item) => {
      const tx = txForAlert(item.key);
      const stl = stlForAlert(item.key);
      const unit = tx || stl;
      const actions = `
          <span class="alert-actions">
            <button type="button" data-ack="${escapeHtml(item.key)}">Ack</button>
            <button type="button" data-snooze="${escapeHtml(item.key)}">Snooze 1h</button>
          </span>`;
      if (!isTable) {
        return `
        <li class="alert-row">
          <span class="alert-msg">${escapeHtml(item.message)}</span>
          ${actions}
        </li>`;
      }
      return `
      <tr>
        <td>${escapeHtml(alertStamp(item, alerts))}</td>
        <td>${escapeHtml(unit ? placeLabel(unit.location) : "—")}</td>
        <td>${escapeHtml(unit ? placeLabel(unit.station) : "—")}</td>
        <td>${escapeHtml(unit ? unit.name : item.key)}</td>
        <td>${escapeHtml(item.message)}</td>
        <td>${actions}</td>
      </tr>`;
    })
    .join("");
  list.querySelectorAll("[data-ack]").forEach((btn) => {
    btn.addEventListener("click", () => {
      ackAlert(btn.getAttribute("data-ack")).catch((err) =>
        showToast("Ack failed", err.message || String(err), true)
      );
    });
  });
  list.querySelectorAll("[data-snooze]").forEach((btn) => {
    btn.addEventListener("click", () => {
      snoozeAlert(btn.getAttribute("data-snooze"), 60).catch((err) =>
        showToast("Snooze failed", err.message || String(err), true)
      );
    });
  });
}

function renderSummary(summary) {
  const el = document.getElementById("summary");
  if (!el || !summary) return;
  el.innerHTML = [
    ["Total", summary.total],
    ["Online", summary.online],
    ["Degraded", summary.degraded],
    ["Offline", summary.offline],
    ["TX Alarms", summary.active_alarms],
  ]
    .map(
      ([label, value]) => `
      <div class="summary-card">
        <div class="label">${label}</div>
        <div class="value">${value}</div>
      </div>`
    )
    .join("");
}

function placeLabel(value) {
  const text = String(value || "").trim();
  return text || UNASSIGNED;
}

/* A station field can name more than one station ("KZST & KJZY"). The unit belongs
   to each call sign, so it shows in every station's device list. Same separators as
   station_parts() in nautel_monitor/reports.py. */
function stationList(value) {
  const parts = String(value || "")
    .split(/[&,/+]/)
    .map((part) => part.trim())
    .filter(Boolean);
  return parts.length ? parts : [UNASSIGNED];
}

function onStation(unit, station) {
  if (!station) return true;
  const have = stationList(unit.station).map((part) => part.toLowerCase());
  return stationList(station).some((part) => have.includes(part.toLowerCase()));
}

/* Station to select for a unit: keep the current one if the unit belongs to it. */
function stationFor(unit, current) {
  return current && onStation(unit, current) ? current : stationList(unit.station)[0];
}

function rollup(units) {
  const rank = { online: 1, degraded: 2, offline: 3 };
  let status = "online";
  let alarms = 0;
  for (const tx of units) {
    alarms += Number(tx.active_alarm_count) || 0;
    const next = tx.status || "offline";
    if ((rank[next] || 3) > (rank[status] || 1)) status = next;
  }
  if (!units.length) status = "offline";
  return { status, alarms };
}

function sortPlace(a, b) {
  if (a === UNASSIGNED) return 1;
  if (b === UNASSIGNED) return -1;
  return a.localeCompare(b);
}

function byName(a, b) {
  return String(a.name).localeCompare(String(b.name));
}

function emptyBag() {
  return { txs: [], stls: [] };
}

function bagUnits(bag) {
  return [...bag.txs, ...bag.stls];
}

function buildStations(transmitters, stlDevices, group) {
  const byLocation = group !== "station";
  const primaries = new Map();
  const bucket = (location, station) => {
    const primary = byLocation ? location : station;
    const secondary = station;
    if (!primaries.has(primary)) primaries.set(primary, new Map());
    const children = primaries.get(primary);
    if (!children.has(secondary)) children.set(secondary, emptyBag());
    return children.get(secondary);
  };
  for (const tx of transmitters) {
    for (const station of stationList(tx.station)) bucket(placeLabel(tx.location), station).txs.push(tx);
  }
  for (const stl of stlDevices) {
    for (const station of stationList(stl.station)) bucket(placeLabel(stl.location), station).stls.push(stl);
  }
  return [...primaries.keys()].sort(sortPlace).map((label) => {
    const childMap = primaries.get(label);
    const children = [...childMap.keys()].sort(sortPlace).map((child) => {
      const bag = childMap.get(child);
      bag.txs.sort(byName);
      bag.stls.sort(byName);
      return { label: child, ...bag, ...rollup(bagUnits(bag)) };
    });
    return {
      label,
      children,
      // A shared unit sits under several stations; count it once for the group.
      ...rollup([...new Set(children.flatMap((child) => bagUnits(child)))]),
    };
  });
}

function readSelection() {
  const params = new URLSearchParams(window.location.search);
  const stored = localStorage.getItem("asmg-group");
  const raw = params.get("group") || stored || "location";
  return {
    group: raw === "station" ? "station" : "location",
    location: params.get("location") || "",
    station: params.get("station") || "",
    tx: params.get("tx") || "",
    stl: params.get("stl") || "",
  };
}

function writeSelection(sel, replace) {
  const group = sel.group === "station" ? "station" : "location";
  localStorage.setItem("asmg-group", group);
  const params = new URLSearchParams();
  params.set("group", group);
  if (sel.location) params.set("location", sel.location);
  if (sel.station) params.set("station", sel.station);
  if (sel.tx) params.set("tx", sel.tx);
  if (sel.stl) params.set("stl", sel.stl);
  const url = `${window.location.pathname}?${params.toString()}`;
  if (replace) history.replaceState(null, "", url);
  else history.pushState(null, "", url);
}

function collapsedSet() {
  try {
    const raw = JSON.parse(localStorage.getItem("asmg-nav-collapsed") || "[]");
    return new Set(Array.isArray(raw) ? raw : []);
  } catch {
    return new Set();
  }
}

function toggleCollapsed(key) {
  const next = collapsedSet();
  if (next.has(key)) next.delete(key);
  else next.add(key);
  localStorage.setItem("asmg-nav-collapsed", JSON.stringify([...next]));
}

function filterUnits(transmitters, sel) {
  return transmitters.filter((tx) => {
    if (sel.location && placeLabel(tx.location) !== sel.location) return false;
    if (!onStation(tx, sel.station)) return false;
    return true;
  });
}

function filterStl(devices, sel) {
  return (devices || []).filter((stl) => {
    if (sel.location && placeLabel(stl.location) !== sel.location) return false;
    if (!onStation(stl, sel.station)) return false;
    return true;
  });
}

function linkKind(status) {
  if (status === "online") return "online";
  if (status === "degraded") return "degraded";
  return "offline";
}

function rfKind(label) {
  if (label === "ON") return "on";
  if (label === "OFF") return "off";
  if (label === "INHIBITED") return "warn";
  return "idle";
}

function lamp(kind, label) {
  return `<span class="lamp-item"><span class="lamp lamp-${kind}" aria-hidden="true"></span>${escapeHtml(label)}</span>`;
}

function lampsHtml(tx) {
  const parts = [
    lamp(linkKind(tx.status), "Link"),
    lamp(rfKind(tx.rf_state_label), `RF ${tx.rf_state_label || "—"}`),
  ];
  if (tx.local_remote_label && tx.local_remote_label !== "—") {
    parts.push(lamp(tx.local_remote_label === "REMOTE" ? "on" : "warn", tx.local_remote_label));
  }
  const alarms = Number(tx.active_alarm_count) || 0;
  parts.push(
    lamp(alarms ? "alarm" : "clear", alarms ? `${alarms} alarm${alarms === 1 ? "" : "s"}` : "Alarms clear")
  );
  return `<div class="lamps">${parts.join("")}</div>`;
}

function barModel(value, limit, kind) {
  const hasValue = value != null && !Number.isNaN(Number(value));
  const v = hasValue ? Number(value) : null;
  const hasLimit = limit != null && limit !== "" && !Number.isNaN(Number(limit));
  const lim = hasLimit ? Number(limit) : null;
  const min = kind === "vswr" ? 1 : 0;
  const basis = Math.max(v || 0, lim || 0, kind === "vswr" ? 1.5 : 1);
  let max = basis * (kind === "vswr" ? 1.15 : 1.25);
  if (max <= min) max = min + 1;
  const span = max - min;
  const pct = v == null ? 0 : Math.max(0, Math.min(100, ((v - min) / span) * 100));
  const limitPct = lim == null ? null : Math.max(0, Math.min(100, ((lim - min) / span) * 100));
  let alarm = false;
  if (v != null && lim != null && kind !== "pa") {
    alarm = kind === "forward" ? v < lim : v >= lim;
  }
  return { pct, limitPct, alarm };
}

function meterBar(label, valueText, value, limit, kind) {
  const model = barModel(value, limit, kind);
  const limitHtml =
    model.limitPct == null
      ? ""
      : `<span class="meter-bar-limit" style="left:${model.limitPct}%" title="${escapeHtml(kind === "forward" ? "Minimum" : "Limit")}"></span>`;
  return `
    <div class="meter-bar">
      <span class="meter-bar-label">${escapeHtml(label)}</span>
      <span class="meter-bar-track" aria-hidden="true">
        <span class="meter-bar-fill${model.alarm ? " is-alarm" : ""}" style="width:${model.pct}%"></span>
        ${limitHtml}
      </span>
      <span class="meter-bar-value">${valueText}</span>
    </div>`;
}

function barsHtml(tx) {
  const limits = tx.limits || {};
  const bars = [
    meterBar("Forward", fmtPower(tx.fwd_pwr_w), tx.fwd_pwr_w, limits.forward_min_w, "forward"),
    meterBar("Reflected", fmtPower(tx.rfl_pwr_w), tx.rfl_pwr_w, limits.reflected_w, "high"),
    meterBar("VSWR", fmtNum(tx.vswr, 3), tx.vswr, limits.vswr, "vswr"),
    meterBar(
      "Temp",
      tx.heatsink_temp_c == null ? "—" : `${fmtNum(tx.heatsink_temp_c, 1)} °C`,
      tx.heatsink_temp_c,
      limits.heatsink_c,
      "high"
    ),
  ];
  if (tx.pa_volts_v != null) {
    bars.push(meterBar("PA V", `${fmtNum(tx.pa_volts_v, 1)} V`, tx.pa_volts_v, null, "pa"));
  }
  return `<div class="meter-bars">${bars.join("")}</div>`;
}

function rfControlsHtml(tx) {
  const status = shell.controls;
  if (!status?.enabled) return "";
  const family = modelFamilyForControls(tx.model);
  const actions = status.supported_actions_by_model?.[family] || [];
  if (!actions.length) return "";
  const experimental = (status.experimental || []).includes(family);
  const ready = !!status.password_configured;
  return `
    <div class="strip-commands">
      <button type="button" class="primary" data-rf="rf_on" data-tx="${escapeHtml(tx.tx_id)}" ${actions.includes("rf_on") && ready ? "" : "disabled"}>RF On</button>
      <button type="button" class="danger" data-rf="rf_off" data-tx="${escapeHtml(tx.tx_id)}" ${actions.includes("rf_off") && ready ? "" : "disabled"}>RF Off</button>
      <span class="sub">${escapeHtml(experimental ? "Experimental write path. Confirm carefully." : ready ? "Password required." : "Set a controls password in Settings.")}</span>
    </div>`;
}

function stripHtml(tx, sel, options = {}) {
  const compact = !!options.compact;
  const wall = !!options.wall;
  const focused = sel.tx === tx.tx_id ? " is-focused" : "";
  const cls = `channel-strip status-${escapeHtml(tx.status || "offline")}${focused}${compact ? " is-compact" : ""}${wall ? " is-wall" : ""}`;
  const meta = [String(tx.model || "").toUpperCase(), tx.host || "no host"]
    .filter(Boolean)
    .join(" · ");
  return `
    <article class="${cls}" data-tx-id="${escapeHtml(tx.tx_id)}">
      <div class="strip-top">
        <div>
          <h3><a href="/tx/${encodeURIComponent(tx.tx_id)}">${escapeHtml(tx.name)}</a></h3>
          <p class="tx-meta">${escapeHtml(meta)}</p>
        </div>
        ${statusBadge(tx.status)}
      </div>
      ${lampsHtml(tx)}
      ${barsHtml(tx)}
      ${tx.error ? `<p class="error-text">${escapeHtml(tx.error)}</p>` : ""}
      ${compact || wall ? "" : rfControlsHtml(tx)}
    </article>`;
}

function stlLampsHtml(stl) {
  const link =
    stl.link_state === "up" ? "on" : stl.link_state === "down" ? "off" : stl.link_state === "degraded" ? "warn" : "idle";
  const alarms = Number(stl.active_alarm_count) || 0;
  return `<div class="lamps">${[
    lamp(linkKind(stl.status), "Link"),
    lamp(link, stl.link_label || stl.link_state || "Link"),
    lamp(alarms ? "alarm" : "clear", alarms ? `${alarms} alarm${alarms === 1 ? "" : "s"}` : "Alarms clear"),
  ].join("")}</div>`;
}

function stlBarsHtml(stl) {
  const meters = (stl.meters || []).filter(
    (meter) => meter.value != null && meter.category !== "link" && meter.category !== "alarm"
  );
  const bars = meters.slice(0, 4).map((meter) =>
    meterBar(meter.label, fmtMeter(meter.value, meter.unit), Number(meter.value), null, "pa")
  );
  if (!bars.length) {
    bars.push(meterBar("Link", stl.link_label || stl.link_state || "—", null, null, "pa"));
  }
  return `<div class="meter-bars">${bars.join("")}</div>`;
}

function stlStripHtml(stl, sel, options = {}) {
  const compact = !!options.compact;
  const wall = !!options.wall;
  const focused = sel.stl === stl.stl_id ? " is-focused" : "";
  const cls = `channel-strip status-${escapeHtml(stl.status || "offline")}${focused}${compact ? " is-compact" : ""}${wall ? " is-wall" : ""}`;
  const meta = [stl.model_label || String(stl.model || "").toUpperCase(), stl.host || "no host"]
    .filter(Boolean)
    .join(" · ");
  return `
    <article class="${cls}" data-stl-id="${escapeHtml(stl.stl_id)}">
      <div class="strip-top">
        <div>
          <h3><a href="/stl/${encodeURIComponent(stl.stl_id)}">${escapeHtml(stl.name)}</a></h3>
          <p class="tx-meta">${escapeHtml(meta)}</p>
        </div>
        ${statusBadge(stl.status)}
      </div>
      ${stlLampsHtml(stl)}
      ${stlBarsHtml(stl)}
      ${stl.error ? `<p class="error-text">${escapeHtml(stl.error)}</p>` : ""}
    </article>`;
}

function isMonitor(device) {
  return device?.device_class === "monitor";
}

function kindStacks(txs, devices, sel, options = {}) {
  const stls = devices.filter((item) => !isMonitor(item));
  const monitors = devices.filter(isMonitor);
  const txHtml = txs.map((tx) => stripHtml(tx, sel, options)).join("");
  const stlHtml = stls.map((stl) => stlStripHtml(stl, sel, options)).join("");
  const monHtml = monitors.map((item) => stlStripHtml(item, sel, options)).join("");
  const txBlock = !txs.length && options.hideEmpty
    ? ""
    : `<h3>TXs</h3><div class="strip-stack">${txHtml || `<p class="empty">No transmitters</p>`}</div>`;
  const stlBlock = !stls.length && options.hideEmpty
    ? ""
    : `<h3>STLs</h3><div class="strip-stack">${stlHtml || `<p class="empty">No STL links</p>`}</div>`;
  const monBlock = monitors.length
    ? `<h3>Monitoring</h3><div class="strip-stack">${monHtml}</div>`
    : "";
  return txBlock + stlBlock + monBlock;
}

function renderCompactGroups(transmitters, stlDevices, sel) {
  const tree = buildStations(filterUnits(transmitters, sel), filterStl(stlDevices, sel), sel.group);
  if (!tree.length) return `<p class="empty">No transmitters or STL links in this selection.</p>`;
  return tree
    .map((node) => {
      const body =
        sel.group === "station"
          ? node.children.map((child) => kindStacks(child.txs, child.stls, sel, { compact: true, hideEmpty: true })).join("")
          : node.children
              .map(
                (child) => `
            <h3>${escapeHtml(child.label)}</h3>
            ${kindStacks(child.txs, child.stls, sel, { compact: true, hideEmpty: true })}`
              )
              .join("");
      return `
      <section class="site-group">
        <h2><span class="lamp lamp-${linkKind(node.status)}" aria-hidden="true"></span> ${escapeHtml(node.label)}
          <span class="sub">${node.alarms} alarm${node.alarms === 1 ? "" : "s"}</span></h2>
        ${body}
      </section>`;
    })
    .join("");
}

function renderStationStrips(transmitters, stlDevices, sel) {
  const txs = filterUnits(transmitters, sel);
  const stls = filterStl(stlDevices, sel);
  if (!txs.length && !stls.length) return `<p class="empty">No transmitters or STL links in this selection.</p>`;
  const title = [sel.station, sel.location].filter(Boolean).join(" · ") || "Selection";
  const roll = rollup([...txs, ...stls]);
  const count = txs.length + stls.length;
  return `
    <section class="site-group">
      <h2>${escapeHtml(title)}
        <span class="sub">${count} unit${count === 1 ? "" : "s"} · ${roll.alarms} alarm${roll.alarms === 1 ? "" : "s"}</span>
      </h2>
      ${kindStacks(txs, stls, sel)}
    </section>`;
}

function renderWallGroups(transmitters, stlDevices, sel) {
  const tree = buildStations(filterUnits(transmitters, sel), filterStl(stlDevices, sel), sel.group);
  if (!tree.length) return `<p class="empty">No transmitters or STL links in this selection.</p>`;
  return tree
    .map((node) => {
      const body =
        sel.group === "station"
          ? node.children.map((child) => kindStacks(child.txs, child.stls, sel, { wall: true, hideEmpty: true })).join("")
          : node.children
              .map(
                (child) => `
            <h3>${escapeHtml(child.label)}</h3>
            ${kindStacks(child.txs, child.stls, sel, { wall: true, hideEmpty: true })}`
              )
              .join("");
      return `
      <section class="site-group wall-group">
        <h2><span class="lamp lamp-${linkKind(node.status)}" aria-hidden="true"></span> ${escapeHtml(node.label)}</h2>
        ${body}
      </section>`;
    })
    .join("");
}

function navUnitButton(item, sel, kind, station) {
  const id = kind === "stl" ? item.stl_id : item.tx_id;
  const active = (kind === "stl" ? sel.stl === id : sel.tx === id) && (!sel.station || sel.station === station);
  const attr = kind === "stl" ? "data-stl" : "data-tx";
  return `
    <button type="button" class="nav-unit${active ? " is-active" : ""}" data-nav="${kind}" data-location="${escapeHtml(placeLabel(item.location))}" data-station="${escapeHtml(station || stationList(item.station)[0])}" ${attr}="${escapeHtml(id)}">
      <span class="lamp lamp-${linkKind(item.status)}" aria-hidden="true"></span>
      <span class="nav-label">${escapeHtml(item.name)}</span>
    </button>`;
}

function stlDropdowns(devices, sel, prefix, collapsed, station) {
  const stls = devices.filter((item) => !isMonitor(item));
  const monitors = devices.filter(isMonitor);
  return (
    kindDropdown("STLs", stls, sel, "stl", `${prefix}:stl`, collapsed, station) +
    (monitors.length ? kindDropdown("Monitoring", monitors, sel, "stl", `${prefix}:mon`, collapsed, station) : "")
  );
}

function kindDropdown(title, units, sel, kind, collapseKey, collapsed, station) {
  const closed = collapsed.has(collapseKey);
  const buttons = units.map((item) => navUnitButton(item, sel, kind, station)).join("");
  return `
    <div class="nav-kind${closed ? " is-collapsed" : ""}">
      <button type="button" class="nav-kind-btn" data-collapse="${escapeHtml(collapseKey)}" aria-expanded="${closed ? "false" : "true"}">
        <span class="nav-chevron-mark">${closed ? "▸" : "▾"}</span>
        <span class="nav-label">${escapeHtml(title)}</span>
        <span class="nav-count">${units.length}</span>
      </button>
      <div class="nav-units">${buttons || `<p class="empty">None</p>`}</div>
    </div>`;
}

function renderNavigator(transmitters, sel) {
  const nav = document.getElementById("navigator");
  if (!nav) return;
  const scroll = nav.scrollTop;
  const group = sel.group === "station" ? "station" : "location";
  const tree = buildStations(transmitters, shell.stl, group);
  const collapsed = collapsedSet();
  const allActive = !sel.location && !sel.station && !sel.tx && !sel.stl;
  const items = tree
    .map((node) => {
      const key = `${group}:${node.label}`;
      const closed = collapsed.has(key);
      const primaryActive =
        group === "station"
          ? sel.station === node.label && !sel.location && !sel.tx && !sel.stl
          : sel.location === node.label && !sel.station && !sel.tx && !sel.stl;
      const children =
        group === "station"
          ? node.children
              .map((child) => {
                const prefix = `${key}:${child.label}`;
                return (
                  kindDropdown("TXs", child.txs, sel, "tx", `${prefix}:tx`, collapsed, child.label) +
                  stlDropdowns(child.stls, sel, prefix, collapsed, child.label)
                );
              })
              .join("")
          : node.children
              .map((child) => {
                const childActive =
                  sel.location === node.label && sel.station === child.label && !sel.tx && !sel.stl;
                const prefix = `${key}:${child.label}`;
                return `
            <button type="button" class="nav-secondary${childActive ? " is-active" : ""}" data-nav="secondary" data-location="${escapeHtml(node.label)}" data-station="${escapeHtml(child.label)}">
              <span class="lamp lamp-${linkKind(child.status)}" aria-hidden="true"></span>
              <span class="nav-label">${escapeHtml(child.label)}</span>
              <span class="nav-count">${child.alarms}</span>
            </button>
            ${kindDropdown("TXs", child.txs, sel, "tx", `${prefix}:tx`, collapsed, child.label)}
            ${stlDropdowns(child.stls, sel, prefix, collapsed, child.label)}`;
              })
              .join("");
      const locAttr = group === "station" ? "" : node.label;
      const stAttr = group === "station" ? node.label : "";
      return `
        <div class="nav-branch${closed ? " is-collapsed" : ""}">
          <div class="nav-primary-row">
            <button type="button" class="nav-chevron" data-collapse="${escapeHtml(key)}" aria-expanded="${closed ? "false" : "true"}" aria-label="Collapse ${escapeHtml(node.label)}">${closed ? "▸" : "▾"}</button>
            <button type="button" class="nav-primary${primaryActive ? " is-active" : ""}" data-nav="primary" data-location="${escapeHtml(locAttr)}" data-station="${escapeHtml(stAttr)}">
              <span class="lamp lamp-${linkKind(node.status)}" aria-hidden="true"></span>
              <span class="nav-label">${escapeHtml(node.label)}</span>
              <span class="nav-count">${node.alarms}</span>
            </button>
          </div>
          <div class="nav-children">${children}</div>
        </div>`;
    })
    .join("");
  nav.innerHTML = `
    <button type="button" class="nav-all${allActive ? " is-active" : ""}" data-nav="all">All</button>
    ${items || `<p class="empty">No transmitters configured.</p>`}`;
  nav.scrollTop = scroll;
}

function cssEscape(value) {
  if (window.CSS && CSS.escape) return CSS.escape(String(value));
  return String(value).replace(/"/g, '\\"');
}

function renderShell() {
  const sel = readSelection();
  document.getElementById("group-location")?.classList.toggle("active", sel.group !== "station");
  document.getElementById("group-station")?.classList.toggle("active", sel.group === "station");
  const logs = document.getElementById("logs-link");
  if (logs) {
    const tx = shell.transmitters.find((item) => item.tx_id === sel.tx);
    const stl = shell.stl.find((item) => item.stl_id === sel.stl);
    if (tx) {
      logs.href = `/tx/${encodeURIComponent(tx.tx_id)}`;
      logs.removeAttribute("aria-disabled");
      logs.classList.remove("disabled");
    } else if (stl) {
      logs.href = `/stl/${encodeURIComponent(stl.stl_id)}`;
      logs.removeAttribute("aria-disabled");
      logs.classList.remove("disabled");
    } else {
      logs.href = "#";
      logs.setAttribute("aria-disabled", "true");
      logs.classList.add("disabled");
    }
  }
  const wall = document.getElementById("wall-link");
  if (wall) wall.href = `/wall${window.location.search}`;
  const exit = document.getElementById("exit-wall");
  if (exit) exit.href = `/${window.location.search}`;
  renderSummary(shell.summary);
  renderNavigator(shell.transmitters, sel);
  const panel = document.getElementById("site-panel");
  if (panel) {
    const scroll = panel.scrollTop;
    const wallPage = document.body.dataset.page === "wall";
    if (!shell.transmitters.length && !shell.stl.length) {
      panel.innerHTML = `<p class="empty">No transmitters configured.</p>`;
    } else if (wallPage) {
      panel.innerHTML = renderWallGroups(shell.transmitters, shell.stl, sel);
    } else if (sel.station || sel.tx || sel.stl) {
      panel.innerHTML = renderStationStrips(shell.transmitters, shell.stl, sel);
    } else {
      panel.innerHTML = renderCompactGroups(shell.transmitters, shell.stl, sel);
    }
    panel.scrollTop = scroll;
    if (pendingFocus && (sel.tx || sel.stl)) {
      const focusSel = sel.stl
        ? `[data-stl-id="${cssEscape(sel.stl)}"]`
        : `[data-tx-id="${cssEscape(sel.tx)}"]`;
      panel.querySelector(focusSel)?.scrollIntoView({ block: "nearest" });
      pendingFocus = false;
    }
  }
  renderAlerts(shell.alerts);
}

function applyFleet(data, stlData) {
  shell.transmitters = data.transmitters || [];
  if (stlData) shell.stl = stlData.devices || [];
  shell.alerts = data.alerts || stlData?.alerts || null;
  shell.summary = data.summary || null;
  renderShell();
  const updated = document.getElementById("updated");
  if (updated) updated.textContent = `Updated ${fmtTime(new Date().toISOString())}`;
}

async function loadFleet() {
  const [fleet, stl] = await Promise.all([
    fetchJson("/api/transmitters"),
    fetchJson("/api/stl").catch(() => ({ devices: [] })),
  ]);
  applyFleet(fleet, stl);
}

async function pollFleet() {
  const [fleet, stl] = await Promise.all([
    fetchJson("/api/poll", { method: "POST" }),
    fetchJson("/api/stl/poll", { method: "POST" }).catch(() => ({ devices: shell.stl })),
  ]);
  applyFleet(fleet, stl);
}

function setGroup(group) {
  const sel = readSelection();
  sel.group = group === "station" ? "station" : "location";
  writeSelection(sel);
  renderShell();
}

function onNavClick(event) {
  const collapse = event.target.closest("[data-collapse]");
  if (collapse) {
    toggleCollapsed(collapse.getAttribute("data-collapse"));
    renderNavigator(shell.transmitters, readSelection());
    return;
  }
  const btn = event.target.closest("[data-nav]");
  if (!btn) return;
  const sel = readSelection();
  const kind = btn.getAttribute("data-nav");
  if (kind === "all") {
    sel.location = "";
    sel.station = "";
    sel.tx = "";
    sel.stl = "";
  } else if (kind === "primary" || kind === "secondary") {
    sel.location = btn.getAttribute("data-location") || "";
    sel.station = btn.getAttribute("data-station") || "";
    sel.tx = "";
    sel.stl = "";
  } else if (kind === "tx" || kind === "stl") {
    const station = btn.getAttribute("data-station") || "";
    const location = btn.getAttribute("data-location") || "";
    if (sel.group === "station") {
      sel.station = station;
      sel.location = "";
    } else {
      sel.station = station;
      sel.location = location;
    }
    sel.tx = kind === "tx" ? btn.getAttribute("data-tx") || "" : "";
    sel.stl = kind === "stl" ? btn.getAttribute("data-stl") || "" : "";
    pendingFocus = true;
  }
  writeSelection(sel);
  renderShell();
}

async function runRf(tx, action) {
  const label = action === "rf_on" ? "RF ON" : "RF OFF";
  if (!window.confirm(`Confirm ${label} on ${tx.name}?`)) return;
  const password = window.prompt("Controls password:");
  if (password == null) return;
  try {
    const result = await fetchJson(`/api/transmitters/${encodeURIComponent(tx.tx_id)}/control`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, password }),
    });
    showToast(label, result.message || "Command sent");
    if (result.reading) {
      const idx = shell.transmitters.findIndex((item) => item.tx_id === tx.tx_id);
      if (idx >= 0) shell.transmitters[idx] = result.reading;
      renderShell();
    }
  } catch (err) {
    showToast(`${label} failed`, err.message || String(err), true);
  }
}

function onPanelClick(event) {
  const rf = event.target.closest("[data-rf]");
  if (rf) {
    const tx = shell.transmitters.find((item) => item.tx_id === rf.getAttribute("data-tx"));
    if (tx) runRf(tx, rf.getAttribute("data-rf")).catch(console.error);
    return;
  }
  if (event.target.closest("a, button")) return;
  const strip = event.target.closest(".channel-strip");
  if (!strip) return;
  const sel = readSelection();
  const stl = shell.stl.find((item) => item.stl_id === strip.getAttribute("data-stl-id"));
  const tx = shell.transmitters.find((item) => item.tx_id === strip.getAttribute("data-tx-id"));
  const unit = stl || tx;
  if (!unit) return;
  const station = stationFor(unit, sel.station);
  if (sel.group === "station") {
    sel.station = station;
    sel.location = "";
  } else {
    sel.location = placeLabel(unit.location);
    sel.station = station;
  }
  sel.tx = tx ? tx.tx_id : "";
  sel.stl = stl ? stl.stl_id : "";
  writeSelection(sel);
  renderShell();
}

function bindShellEvents() {
  if (shellBound) return;
  shellBound = true;
  document.getElementById("group-location")?.addEventListener("click", () => setGroup("location"));
  document.getElementById("group-station")?.addEventListener("click", () => setGroup("station"));
  document.getElementById("navigator")?.addEventListener("click", onNavClick);
  document.getElementById("site-panel")?.addEventListener("click", onPanelClick);
  document.getElementById("logs-link")?.addEventListener("click", (event) => {
    if (event.currentTarget.getAttribute("aria-disabled") === "true") event.preventDefault();
  });
  window.addEventListener("popstate", () => renderShell());
}


function renderDetailMeters(tx) {
  const root = document.getElementById("meters");
  if (!root) return;

  const meters = (tx.meters || []).filter(
    (m) => !["rf_state", "local_remote", "tx_on", "remote_enable"].includes(m.key)
  );
  if (!meters.length) {
    root.innerHTML = `
      <dl class="meter-row">
        <div class="meter-big"><dt>Forward Power</dt><dd>${fmtPower(tx.fwd_pwr_w)}</dd></div>
        <div class="meter-big"><dt>Reflected Power</dt><dd>${fmtPower(tx.rfl_pwr_w)}</dd></div>
        <div class="meter-big"><dt>VSWR</dt><dd>${fmtNum(tx.vswr, 3)}</dd></div>
        <div class="meter-big"><dt>Heatsink</dt><dd>${tx.heatsink_temp_c == null ? "—" : fmtNum(tx.heatsink_temp_c, 1) + " °C"}</dd></div>
        <div class="meter-big"><dt>RF State</dt><dd>${escapeHtml(tx.rf_state_label)}</dd></div>
        <div class="meter-big"><dt>Control</dt><dd>${escapeHtml(tx.local_remote_label)}</dd></div>
      </dl>`;
    return;
  }

  const byCat = {};
  for (const meter of meters) {
    (byCat[meter.category] ||= []).push(meter);
  }

  const controlBits = `
    <div class="meter-group">
      <h3>Control</h3>
      <dl class="meter-row">
        <div class="meter-big"><dt>RF State</dt><dd>${escapeHtml(tx.rf_state_label)}</dd></div>
        <div class="meter-big"><dt>Local/Remote</dt><dd>${escapeHtml(tx.local_remote_label)}</dd></div>
      </dl>
    </div>`;

  root.innerHTML =
    CATEGORY_ORDER.filter((cat) => byCat[cat]?.length)
      .map((cat) => {
        const items = byCat[cat]
          .map(
            (m) => `
            <div class="meter-big">
              <dt>${escapeHtml(m.label)}</dt>
              <dd>${fmtMeter(m.value, m.unit)}</dd>
            </div>`
          )
          .join("");
        return `
          <div class="meter-group">
            <h3>${CATEGORY_LABELS[cat] || cat}</h3>
            <dl class="meter-row">${items}</dl>
          </div>`;
      })
      .join("") + controlBits;
}

function renderBreadcrumb(tx, elementId = "tx-breadcrumb") {
  const el = document.getElementById(elementId);
  if (!el || !tx) return;
  const group = localStorage.getItem("asmg-group") === "station" ? "station" : "location";
  const loc = placeLabel(tx.location);
  const params = new URLSearchParams();
  params.set("group", group);
  params.set("location", loc);
  const locHref = `/?${params.toString()}`;
  // One link per station the unit serves ("KZST & KJZY" -> KZST, KJZY).
  const stationLinks = stationList(tx.station)
    .map((st) => {
      params.set("station", st);
      return `<a href="/?${params.toString()}">${escapeHtml(st)}</a>`;
    })
    .join(" &amp; ");
  el.innerHTML = `<a href="${locHref}">${escapeHtml(loc)}</a> / ${stationLinks} / <span>${escapeHtml(tx.name)}</span>`;
}

function renderDetail(tx) {
  detailModel = tx.model || "";
  renderBreadcrumb(tx);
  document.getElementById("tx-name").textContent = tx.name;
  document.getElementById("tx-status").innerHTML = statusBadge(tx.status);
  document.getElementById("tx-meta").textContent = [
    tx.model.toUpperCase(),
    tx.host || "no host",
    tx.location,
    tx.station,
    tx.local_remote_label,
  ]
    .filter(Boolean)
    .join(" · ");

  renderDetailMeters(tx);

  const alarmList = document.getElementById("alarms");
  if (!tx.alarms?.length) {
    alarmList.innerHTML = `<li class="empty">No alarm OIDs returned</li>`;
  } else {
    alarmList.innerHTML = tx.alarms
      .map(
        (a) =>
          `<li class="${a.active ? "active" : ""}"><span>${escapeHtml(a.label)}</span><span>${a.active ? "ACTIVE" : "clear"}</span></li>`
      )
      .join("");
  }

  const err = document.getElementById("tx-error");
  if (tx.error) {
    err.textContent = tx.error;
    err.hidden = false;
  } else {
    err.hidden = true;
  }

  const aui = document.getElementById("aui-link");
  if (tx.aui_url) {
    aui.href = tx.aui_url;
    aui.textContent = tx.aui_label || "Open AUI";
    aui.hidden = false;
  } else {
    aui.hidden = true;
  }
}

function drawChart(canvas, points, key, color) {
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const values = points
    .map((p) => ({ t: new Date(p.timestamp).getTime(), v: p[key] }))
    .filter((p) => p.v != null && !Number.isNaN(p.v));

  ctx.fillStyle = "#1a2332";
  ctx.fillRect(0, 0, width, height);

  if (values.length < 2) {
    ctx.fillStyle = "#8b9cb3";
    ctx.font = "13px Segoe UI, sans-serif";
    ctx.fillText("Not enough history yet", 16, height / 2);
    return;
  }

  const pad = { top: 16, right: 12, bottom: 28, left: 48 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const tMin = values[0].t;
  const tMax = values[values.length - 1].t;
  let vMin = Math.min(...values.map((p) => p.v));
  let vMax = Math.max(...values.map((p) => p.v));
  if (vMin === vMax) {
    vMin -= 1;
    vMax += 1;
  }
  const span = vMax - vMin;
  vMin -= span * 0.08;
  vMax += span * 0.08;

  const xOf = (t) => pad.left + ((t - tMin) / (tMax - tMin || 1)) * plotW;
  const yOf = (v) => pad.top + (1 - (v - vMin) / (vMax - vMin || 1)) * plotH;

  ctx.strokeStyle = "#2d3a4f";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (plotH * i) / 4;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
    const val = vMax - ((vMax - vMin) * i) / 4;
    ctx.fillStyle = "#8b9cb3";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.fillText(fmtNum(val, val >= 100 ? 0 : 2), 6, y + 4);
  }

  ctx.beginPath();
  values.forEach((p, i) => {
    const x = xOf(p.t);
    const y = yOf(p.v);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.stroke();

  ctx.fillStyle = "#8b9cb3";
  ctx.font = "11px Segoe UI, sans-serif";
  ctx.fillText(new Date(tMin).toLocaleString(), pad.left, height - 8);
  const endLabel = new Date(tMax).toLocaleString();
  ctx.fillText(endLabel, width - pad.right - ctx.measureText(endLabel).width, height - 8);
}

function seriesHasData(points, key) {
  return points.some((p) => p[key] != null && !Number.isNaN(Number(p[key])));
}

function updateCsvLink(txId, range) {
  const link = document.getElementById("csv-link");
  if (!link) return;
  const safeRange = range === "30d" ? "30d" : range;
  link.href = `/api/transmitters/${encodeURIComponent(txId)}/history.csv?range=${safeRange}`;
  link.download = `${txId}-history-${safeRange}.csv`;
}

async function loadHistory(txId, range) {
  updateCsvLink(txId, range);
  const data = await fetchJson(
    `/api/transmitters/${encodeURIComponent(txId)}/history?range=${range}`
  );
  const grid = document.getElementById("chart-grid");
  if (!grid) return;

  const profile = chartProfileFor(detailModel);
  const seen = new Set();
  const charts = [];
  for (const [key, label] of profile) {
    if (seen.has(key)) continue;
    seen.add(key);
    if (!seriesHasData(data.points || [], key)) continue;
    charts.push([key, label]);
  }

  if (!charts.length) {
    grid.innerHTML = `<p class="empty">No chartable history for this range yet.</p>`;
    return;
  }

  grid.innerHTML = charts
    .map(
      ([key, label], idx) => `
      <div class="chart-wrap">
        <p class="sub" style="margin-bottom:0.35rem">${escapeHtml(label)}</p>
        <canvas id="chart-${escapeHtml(key)}" height="180" data-key="${escapeHtml(key)}" data-color="${CHART_COLORS[idx % CHART_COLORS.length]}"></canvas>
      </div>`
    )
    .join("");

  for (const [key] of charts) {
    const canvas = document.getElementById(`chart-${key}`);
    if (!canvas) continue;
    drawChart(canvas, data.points, key, canvas.dataset.color || "#3b82f6");
  }
}

function txIdFromPath() {
  const parts = window.location.pathname.split("/").filter(Boolean);
  return parts[0] === "tx" ? decodeURIComponent(parts[1] || "") : "";
}

function field(label, name, value, type = "text", attrs = "") {
  return `
    <label class="form-field">
      <span>${escapeHtml(label)}</span>
      <input name="${escapeHtml(name)}" type="${escapeHtml(type)}" value="${escapeHtml(value ?? "")}" ${attrs}>
    </label>`;
}

function checkbox(label, name, checked) {
  return `
    <label class="form-field checkbox">
      <input name="${escapeHtml(name)}" type="checkbox" ${checked ? "checked" : ""}>
      <span>${escapeHtml(label)}</span>
    </label>`;
}

function renderGlobalForm(cfg) {
  const root = document.getElementById("global-form");
  if (!root) return;
  root.innerHTML = [
    field("Poll interval (s)", "poll_interval_seconds", cfg.poll_interval_seconds, "number", "min=5"),
    field("History retention (days)", "history_retention_days", cfg.history_retention_days, "number", "min=1"),
    field("History min interval (s)", "history_min_interval_seconds", cfg.history_min_interval_seconds, "number", "min=5"),
    field("HTTP host", "http_host", cfg.http_host),
    field("HTTP port", "http_port", cfg.http_port, "number", "min=1 max=65535"),
    field("SNMP timeout (s)", "snmp_timeout_seconds", cfg.snmp_timeout_seconds, "number", "min=1 step=0.5"),
    field("SNMP retries", "snmp_retries", cfg.snmp_retries, "number", "min=0"),
  ].join("");
}

function renderAlertsForm(alerts) {
  const root = document.getElementById("alerts-form");
  if (!root) return;
  const a = alerts || {};
  root.innerHTML = [
    checkbox("Email enabled", "email_enabled", !!a.email_enabled),
    field("SMTP host", "smtp_host", a.smtp_host || ""),
    field("SMTP port", "smtp_port", a.smtp_port ?? 587, "number"),
    field("SMTP username", "smtp_username", a.smtp_username || ""),
    field("SMTP password", "smtp_password", a.smtp_password || "", "password"),
    checkbox("SMTP TLS", "smtp_tls", a.smtp_tls !== false),
    field("Email from", "email_from", a.email_from || ""),
    field("Email to (comma-separated)", "email_to", (a.email_to || []).join(", ")),
    field("Cooldown (minutes)", "cooldown_minutes", a.cooldown_minutes ?? 30, "number", "min=1"),
    field("Unreachable polls", "unreachable_polls", a.unreachable_polls ?? 3, "number", "min=1"),
    field("Email after alarm holds (seconds)", "alert_delay_seconds", a.alert_delay_seconds ?? 60, "number", "min=0"),
    field("Recovered after clear for (seconds)", "clear_delay_seconds", a.clear_delay_seconds ?? 120, "number", "min=0"),
    checkbox("Alert on unreachable", "on_unreachable", a.on_unreachable !== false),
    checkbox("Alert on RF off", "on_rf_off", a.on_rf_off !== false),
    checkbox("Alert on TX alarms", "on_tx_alarms", a.on_tx_alarms !== false),
    field("VSWR threshold", "vswr", a.vswr ?? "", "number", "step=0.01"),
    field("Reflected W threshold", "reflected_w", a.reflected_w ?? "", "number", "step=0.1"),
    field("Heatsink °C threshold", "heatsink_c", a.heatsink_c ?? "", "number", "step=0.1"),
    field("Forward min W", "forward_min_w", a.forward_min_w ?? "", "number", "step=0.1"),
    checkbox("Skip unconfigured hosts", "skip_unconfigured", a.skip_unconfigured !== false),
  ].join("");
}

function renderControlsForm(controls) {
  const root = document.getElementById("controls-form");
  if (!root) return;
  const c = controls || {};
  root.innerHTML = [
    checkbox("Enable RF controls", "controls_enabled", !!c.enabled),
    field("Controls password", "controls_password", c.password || "", "password"),
  ].join("");
}

function emptyTx() {
  return {
    id: "",
    name: "",
    model: "vs300",
    host: "",
    snmp_community: "public",
    snmp_port: 161,
    http_port: 80,
    http_username: "",
    http_password: "",
    location: "",
    station: "",
    alerts: {},
  };
}

function renderTxEditor(transmitters) {
  const root = document.getElementById("tx-editor");
  if (!root) return;
  root.innerHTML = transmitters
    .map((tx, idx) => {
      const overrides = tx.alerts || {};
      return `
      <article class="tx-edit-card" data-idx="${idx}">
        <div class="tx-edit-top">
          <h3>Transmitter ${idx + 1}</h3>
          <button type="button" class="danger" data-remove="${idx}">Remove</button>
        </div>
        <div class="form-grid">
          ${field("ID", `tx.${idx}.id`, tx.id || "")}
          ${field("Name", `tx.${idx}.name`, tx.name || "")}
          <label class="form-field">
            <span>Model</span>
            <select name="tx.${idx}.model">
              ${["vs300", "vx", "aat", "flexiva", "crown", "nxlink", "z5"]
                .map(
                  (m) =>
                    `<option value="${m}" ${String(tx.model || "").toLowerCase() === m ? "selected" : ""}>${m}</option>`
                )
                .join("")}
            </select>
          </label>
          ${field("Host", `tx.${idx}.host`, tx.host || "")}
          ${field("Location", `tx.${idx}.location`, tx.location || "")}
          ${field("Station", `tx.${idx}.station`, tx.station || "")}
          <label class="form-field">
            <span>Role</span>
            <select name="tx.${idx}.role" title="Backup: expected to be off. Not counted as off-air in reports, and RF off does not alert.">
              <option value="main" ${tx.role === "backup" ? "" : "selected"}>Main</option>
              <option value="backup" ${tx.role === "backup" ? "selected" : ""}>Backup (normally off)</option>
            </select>
          </label>
          ${field("SNMP community", `tx.${idx}.snmp_community`, tx.snmp_community || "public")}
          ${field("SNMP port", `tx.${idx}.snmp_port`, tx.snmp_port ?? 161, "number")}
          ${field("HTTP port", `tx.${idx}.http_port`, tx.http_port ?? 80, "number")}
          ${field("HTTP username", `tx.${idx}.http_username`, tx.http_username || "")}
          ${field("HTTP password", `tx.${idx}.http_password`, tx.http_password || "", "password")}
          ${field("Alert forward min W", `tx.${idx}.alerts.forward_min_w`, overrides.forward_min_w ?? "", "number", "step=0.1")}
          ${field("Alert reflected W", `tx.${idx}.alerts.reflected_w`, overrides.reflected_w ?? "", "number", "step=0.1")}
          ${field("Alert VSWR", `tx.${idx}.alerts.vswr`, overrides.vswr ?? "", "number", "step=0.01")}
          ${field("Alert heatsink °C", `tx.${idx}.alerts.heatsink_c`, overrides.heatsink_c ?? "", "number", "step=0.1")}
        </div>
      </article>`;
    })
    .join("");

  root.querySelectorAll("[data-remove]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.getAttribute("data-remove"));
      const cfg = collectConfigFromForm();
      cfg.transmitters.splice(idx, 1);
      if (!cfg.transmitters.length) cfg.transmitters.push(emptyTx());
      renderTxEditor(cfg.transmitters);
    });
  });
}

function readInput(name, root = document) {
  const el = root.querySelector(`[name="${name}"]`);
  if (!el) return undefined;
  if (el.type === "checkbox") return el.checked;
  return el.value;
}

function optFloat(value) {
  if (value == null || String(value).trim() === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function collectConfigFromForm() {
  const transmitters = [];
  document.querySelectorAll(".tx-edit-card[data-idx]").forEach((card) => {
    const idx = card.getAttribute("data-idx");
    const alerts = {};
    const fwd = optFloat(readInput(`tx.${idx}.alerts.forward_min_w`, card));
    const rfl = optFloat(readInput(`tx.${idx}.alerts.reflected_w`, card));
    const vswr = optFloat(readInput(`tx.${idx}.alerts.vswr`, card));
    const heat = optFloat(readInput(`tx.${idx}.alerts.heatsink_c`, card));
    if (fwd != null) alerts.forward_min_w = fwd;
    if (rfl != null) alerts.reflected_w = rfl;
    if (vswr != null) alerts.vswr = vswr;
    if (heat != null) alerts.heatsink_c = heat;
    transmitters.push({
      id: String(readInput(`tx.${idx}.id`, card) || "").trim(),
      name: String(readInput(`tx.${idx}.name`, card) || "").trim(),
      model: String(readInput(`tx.${idx}.model`, card) || "vs300").trim(),
      host: String(readInput(`tx.${idx}.host`, card) || "").trim(),
      location: String(readInput(`tx.${idx}.location`, card) || "").trim(),
      station: String(readInput(`tx.${idx}.station`, card) || "").trim(),
      role: String(readInput(`tx.${idx}.role`, card) || "main"),
      snmp_community: String(readInput(`tx.${idx}.snmp_community`, card) || "public"),
      snmp_port: Number(readInput(`tx.${idx}.snmp_port`, card) || 161),
      http_port: Number(readInput(`tx.${idx}.http_port`, card) || 80),
      http_username: String(readInput(`tx.${idx}.http_username`, card) || ""),
      http_password: String(readInput(`tx.${idx}.http_password`, card) || ""),
      alerts,
    });
  });

  const emailToRaw = String(readInput("email_to") || "");
  return {
    poll_interval_seconds: Number(readInput("poll_interval_seconds") || 30),
    history_retention_days: Number(readInput("history_retention_days") || 90),
    history_min_interval_seconds: Number(readInput("history_min_interval_seconds") || 60),
    http_host: String(readInput("http_host") || "0.0.0.0"),
    http_port: Number(readInput("http_port") || 8090),
    snmp_timeout_seconds: Number(readInput("snmp_timeout_seconds") || 5),
    snmp_retries: Number(readInput("snmp_retries") || 2),
    alerts: {
      email_enabled: !!readInput("email_enabled"),
      smtp_host: String(readInput("smtp_host") || ""),
      smtp_port: Number(readInput("smtp_port") || 587),
      smtp_username: String(readInput("smtp_username") || ""),
      smtp_password: String(readInput("smtp_password") || ""),
      smtp_tls: !!readInput("smtp_tls"),
      email_from: String(readInput("email_from") || ""),
      email_to: emailToRaw
        .split(/[,;]/)
        .map((s) => s.trim())
        .filter(Boolean),
      cooldown_minutes: Number(readInput("cooldown_minutes") || 30),
      unreachable_polls: Number(readInput("unreachable_polls") || 3),
      alert_delay_seconds: Number(readInput("alert_delay_seconds") ?? 60),
      clear_delay_seconds: Number(readInput("clear_delay_seconds") ?? 120),
      on_unreachable: !!readInput("on_unreachable"),
      on_rf_off: !!readInput("on_rf_off"),
      on_tx_alarms: !!readInput("on_tx_alarms"),
      vswr: optFloat(readInput("vswr")),
      reflected_w: optFloat(readInput("reflected_w")),
      heatsink_c: optFloat(readInput("heatsink_c")),
      forward_min_w: optFloat(readInput("forward_min_w")),
      skip_unconfigured: !!readInput("skip_unconfigured"),
    },
    controls: {
      enabled: !!readInput("controls_enabled"),
      password: String(readInput("controls_password") || ""),
    },
    transmitters,
    stl_devices: collectStlFromForm(),
  };
}

function setSettingsStatus(message, isError = false) {
  const el = document.getElementById("settings-status");
  if (!el) return;
  el.hidden = !message;
  el.textContent = message || "";
  el.classList.toggle("error", isError);
}

async function loadSettings() {
  const cfg = await fetchJson("/api/config");
  renderGlobalForm(cfg);
  renderAlertsForm(cfg.alerts || {});
  renderControlsForm(cfg.controls || {});
  renderTxEditor(cfg.transmitters?.length ? cfg.transmitters : [emptyTx()]);
  renderStlEditor(cfg.stl_devices || []);
  const alerts = await fetchJson("/api/alerts");
  updateTestEmailButton(alerts);
}

async function saveSettings() {
  const payload = collectConfigFromForm();
  try {
    const result = await fetchJson("/api/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    setSettingsStatus("Saved. Poller reloaded with new config.");
    showToast("Config saved", "Transmitter list reloaded");
    renderGlobalForm(result.config);
    renderAlertsForm(result.config.alerts || {});
    renderControlsForm(result.config.controls || {});
    renderTxEditor(result.config.transmitters || []);
    renderStlEditor(result.config.stl_devices || []);
  } catch (err) {
    setSettingsStatus(err.message || String(err), true);
    showToast("Save failed", err.message || String(err), true);
  }
}

function tickWallClock() {
  const el = document.getElementById("wall-clock");
  if (!el) return;
  el.textContent = new Date().toLocaleString();
}

async function initFleetPage() {
  document.getElementById("refresh-btn")?.addEventListener("click", () => {
    pollFleet().catch(console.error);
  });
  document.getElementById("test-email-btn")?.addEventListener("click", () => {
    sendTestEmail().catch(console.error);
  });
  bindShellEvents();
  if (!new URLSearchParams(window.location.search).get("group")) {
    writeSelection(readSelection(), true);
  }
  try {
    shell.controls = await fetchJson("/api/controls/status");
  } catch {
    shell.controls = { enabled: false };
  }
  await loadFleet();
  setInterval(() => loadFleet().catch(console.error), 15000);
}

async function initWallPage() {
  tickWallClock();
  setInterval(tickWallClock, 1000);
  bindShellEvents();
  if (!new URLSearchParams(window.location.search).get("group")) {
    writeSelection(readSelection(), true);
  }
  await loadFleet();
  setInterval(() => loadFleet().catch(console.error), 10000);
}

function modelFamilyForControls(model) {
  const m = String(model || "").toLowerCase();
  if (m.includes("flexiva") || m.includes("fax") || m.includes("gatesair")) return "flexiva";
  if (m.includes("aat") || m.includes("american")) return "aat";
  if (m.includes("crown") || m.includes("ecreso") || m.includes("audemat") || m.includes("fmngip")) {
    return "crown";
  }
  if (m.startsWith("vx")) return "vx";
  if (m.includes("nxlink") || m.includes("virtuoso")) return "nxlink";
  if (isZ5Model(m)) return "z5";
  return "vs300";
}

async function setupRfControls(tx) {
  const panel = document.getElementById("rf-controls");
  const onBtn = document.getElementById("rf-on-btn");
  const offBtn = document.getElementById("rf-off-btn");
  const note = document.getElementById("rf-controls-note");
  const statusEl = document.getElementById("rf-controls-status");
  if (!panel || !onBtn || !offBtn) return;

  let status;
  try {
    status = await fetchJson("/api/controls/status");
  } catch (err) {
    panel.hidden = true;
    return;
  }

  const family = modelFamilyForControls(tx.model);
  const actions = status.supported_actions_by_model?.[family] || [];
  const enabled = !!status.enabled;
  const experimental = (status.experimental || []).includes(family);

  if (!enabled || !actions.length) {
    panel.hidden = true;
    return;
  }

  panel.hidden = false;
  if (note) {
    note.textContent = experimental
      ? "Experimental vendor write path. Confirm carefully — do not use until ready to validate live."
      : "Controls are gated. Confirm carefully — this affects on-air RF.";
  }
  if (statusEl) {
    statusEl.textContent = status.password_configured
      ? "Password required for each command."
      : "Set a controls password in Settings before using RF buttons.";
  }

  const raiseBtn = document.getElementById("rf-raise-btn");
  const lowerBtn = document.getElementById("rf-lower-btn");
  if (raiseBtn) raiseBtn.hidden = !actions.includes("power_raise");
  if (lowerBtn) lowerBtn.hidden = !actions.includes("power_lower");

  const busy = (flag) => {
    onBtn.disabled = flag || !actions.includes("rf_on") || !status.password_configured;
    offBtn.disabled = flag || !actions.includes("rf_off") || !status.password_configured;
    if (raiseBtn) raiseBtn.disabled = flag || !actions.includes("power_raise") || !status.password_configured;
    if (lowerBtn) lowerBtn.disabled = flag || !actions.includes("power_lower") || !status.password_configured;
  };
  busy(false);

  const LABELS = {
    rf_on: family === "z5" ? "ON (high power)" : "RF ON",
    rf_off: "RF OFF",
    power_raise: "POWER RAISE",
    power_lower: "POWER LOWER",
  };
  const run = async (action) => {
    const label = LABELS[action] || action;
    if (!window.confirm(`Confirm ${label} on ${tx.name}?`)) return;
    // Z5 bridge spec: OFF needs a second confirm.
    if (action === "rf_off" && family === "z5" &&
        !window.confirm(`Second confirm: turn ${tx.name} OFF? This takes the station off the air.`)) return;
    const password = window.prompt("Controls password:");
    if (password == null) return;
    busy(true);
    if (statusEl) statusEl.textContent = `Sending ${label}…`;
    try {
      const result = await fetchJson(
        `/api/transmitters/${encodeURIComponent(tx.tx_id)}/control`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action, password }),
        }
      );
      showToast(label, result.message || "Command sent");
      if (result.reading) renderDetail(result.reading);
      if (statusEl) statusEl.textContent = result.message || "Done";
    } catch (err) {
      showToast(`${label} failed`, err.message || String(err), true);
      if (statusEl) statusEl.textContent = err.message || String(err);
    } finally {
      busy(false);
    }
  };

  onBtn.onclick = () => run("rf_on").catch(console.error);
  offBtn.onclick = () => run("rf_off").catch(console.error);
  if (raiseBtn) raiseBtn.onclick = () => run("power_raise").catch(console.error);
  if (lowerBtn) lowerBtn.onclick = () => run("power_lower").catch(console.error);
}

async function initDetailPage() {
  const txId = txIdFromPath();
  if (!txId) return;

  let range = "24h";
  const tabs = document.querySelectorAll(".range-tabs button");
  tabs.forEach((btn) => {
    btn.addEventListener("click", () => {
      range = btn.dataset.range;
      tabs.forEach((b) => b.classList.toggle("active", b === btn));
      loadHistory(txId, range).catch(console.error);
    });
  });

  document.getElementById("refresh-btn")?.addEventListener("click", async () => {
    const tx = await fetchJson(`/api/transmitters/${encodeURIComponent(txId)}/poll`, {
      method: "POST",
    });
    renderDetail(tx);
    await setupRfControls(tx);
    await loadHistory(txId, range);
  });

  const tx = await fetchJson(`/api/transmitters/${encodeURIComponent(txId)}`);
  renderDetail(tx);
  await setupRfControls(tx);
  await loadHistory(txId, range);
  setInterval(async () => {
    const latest = await fetchJson(`/api/transmitters/${encodeURIComponent(txId)}`);
    renderDetail(latest);
    await loadHistory(txId, range);
  }, 15000);
}

async function initSettingsPage() {
  document.getElementById("save-config-btn")?.addEventListener("click", () => {
    saveSettings().catch(console.error);
  });
  document.getElementById("add-tx-btn")?.addEventListener("click", () => {
    const cfg = collectConfigFromForm();
    cfg.transmitters.push(emptyTx());
    renderTxEditor(cfg.transmitters);
  });
  document.getElementById("add-stl-btn")?.addEventListener("click", () => {
    const devices = collectStlFromForm();
    devices.push(emptyStl());
    renderStlEditor(devices);
  });
  document.getElementById("test-email-btn")?.addEventListener("click", () => {
    sendTestEmail().catch(console.error);
  });
  await loadSettings();
}

function emptyStl() {
  return {
    id: "",
    name: "",
    model: "hdlink",
    host: "",
    snmp_community: "public",
    snmp_port: 161,
    location: "",
    station: "",
    related_tx_id: "",
    http_password: "",
    alerts: {},
  };
}

function renderStlEditor(devices) {
  const root = document.getElementById("stl-editor");
  if (!root) return;
  const list = devices || [];
  if (!list.length) {
    root.innerHTML = `<p class="empty">No STL links configured.</p>`;
    return;
  }
  root.innerHTML = list
    .map((device, idx) => {
      const overrides = device.alerts || {};
      const model = String(device.model || "hdlink").toLowerCase();
      return `
      <article class="tx-edit-card" data-stl-idx="${idx}">
        <div class="tx-edit-top">
          <h3>STL ${idx + 1}</h3>
          <button type="button" class="danger" data-remove-stl="${idx}">Remove</button>
        </div>
        <div class="form-grid">
          ${field("ID", `stl.${idx}.id`, device.id || "")}
          ${field("Name", `stl.${idx}.name`, device.name || "")}
          <label class="form-field">
            <span>Model</span>
            <select name="stl.${idx}.model">
              <option value="hdlink" ${model === "hdlink" ? "selected" : ""}>HD Link</option>
              <option value="iplink" ${model === "iplink" ? "selected" : ""}>IP Link</option>
              <option value="iplink200n" ${model === "iplink200n" ? "selected" : ""}>IP Link 200n</option>
              <option value="comrex" ${model === "comrex" ? "selected" : ""}>Comrex</option>
              <option value="briclink" ${model === "briclink" ? "selected" : ""}>BRIC-Link</option>
              <option value="instream" ${model === "instream" ? "selected" : ""}>Instream</option>
              <option value="inovonics531" ${model === "inovonics531" ? "selected" : ""}>Inovonics 531N</option>
              <option value="gpsclock" ${model === "gpsclock" ? "selected" : ""}>GPS clock (NTP)</option>
            </select>
          </label>
          ${field("Host", `stl.${idx}.host`, device.host || "")}
          ${field("Location", `stl.${idx}.location`, device.location || "")}
          ${field("Station", `stl.${idx}.station`, device.station || "")}
          ${field("SNMP community", `stl.${idx}.snmp_community`, device.snmp_community || "", "password")}
          ${field("SNMP port", `stl.${idx}.snmp_port`, device.snmp_port ?? 161, "number")}
          ${field("Web password", `stl.${idx}.http_password`, device.http_password || "", "password")}
          ${field("Related transmitter id", `stl.${idx}.related_tx_id`, device.related_tx_id || "")}
          ${field("Error-rate threshold", `stl.${idx}.alerts.error_rate`, overrides.error_rate ?? "", "number", "step=0.01")}
        </div>
      </article>`;
    })
    .join("");

  root.querySelectorAll("[data-remove-stl]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.getAttribute("data-remove-stl"));
      const devicesNow = collectStlFromForm();
      devicesNow.splice(idx, 1);
      renderStlEditor(devicesNow);
    });
  });
}

function collectStlFromForm() {
  const devices = [];
  document.querySelectorAll("[data-stl-idx]").forEach((card) => {
    const idx = card.getAttribute("data-stl-idx");
    const alerts = {};
    const rate = optFloat(readInput(`stl.${idx}.alerts.error_rate`, card));
    if (rate != null) alerts.error_rate = rate;
    const id = String(readInput(`stl.${idx}.id`, card) || "").trim();
    if (!id) return;
    devices.push({
      id,
      name: String(readInput(`stl.${idx}.name`, card) || "").trim(),
      model: String(readInput(`stl.${idx}.model`, card) || "hdlink").trim(),
      host: String(readInput(`stl.${idx}.host`, card) || "").trim(),
      location: String(readInput(`stl.${idx}.location`, card) || "").trim(),
      station: String(readInput(`stl.${idx}.station`, card) || "").trim(),
      snmp_community: String(readInput(`stl.${idx}.snmp_community`, card) || "public"),
      snmp_port: Number(readInput(`stl.${idx}.snmp_port`, card) || 161),
      http_password: String(readInput(`stl.${idx}.http_password`, card) || ""),
      related_tx_id: String(readInput(`stl.${idx}.related_tx_id`, card) || "").trim(),
      alerts,
    });
  });
  return devices;
}

function stlIdFromPath() {
  const parts = window.location.pathname.split("/").filter(Boolean);
  return parts[0] === "stl" && parts[1] ? decodeURIComponent(parts[1]) : "";
}

function stlCardMeters(device) {
  return (device.meters || [])
    .filter((meter) => meter.value != null && meter.category !== "link" && meter.category !== "alarm")
    .slice(0, 4);
}

function renderStlCard(device) {
  const alarmClass = device.active_alarm_count ? "alarm-count" : "alarm-count zero";
  const meters = stlCardMeters(device)
    .map(
      (meter) => `
      <div class="meter">
        <dt>${escapeHtml(meter.label)}</dt>
        <dd>${fmtMeter(meter.value, meter.unit)}</dd>
      </div>`
    )
    .join("");
  const err = device.error
    ? `<div class="error-text">${escapeHtml(device.error)}</div>`
    : "";
  return `
    <article class="tx-card">
      <div class="tx-card-top">
        <div>
          <h2><a class="tx-name-btn" href="/stl/${encodeURIComponent(device.stl_id)}">${escapeHtml(device.name)}</a></h2>
          <div class="tx-meta">${escapeHtml(device.model_label || device.model)}
            ${device.location ? " · " + escapeHtml(device.location) : ""}
            ${device.host ? " · " + escapeHtml(device.host) : ""}
          </div>
        </div>
        ${statusBadge(device.status)}
      </div>
      <dl class="meters">
        <div class="meter"><dt>Link</dt><dd>${escapeHtml(device.link_label || device.link_state || "—")}</dd></div>
        ${meters}
      </dl>
      ${err}
      <div class="tx-footer">
        <span class="${alarmClass}">${device.active_alarm_count} alarm${device.active_alarm_count === 1 ? "" : "s"}</span>
        <span>${fmtTime(device.timestamp)}</span>
      </div>
    </article>`;
}

function renderStlSummary(summary) {
  const el = document.getElementById("summary");
  if (!el || !summary) return;
  el.innerHTML = [
    ["STL", summary.total],
    ["Online", summary.online],
    ["Degraded", summary.degraded],
    ["Offline", summary.offline],
    ["Alarms", summary.active_alarms],
  ]
    .map(
      ([label, value]) => `
      <div class="summary-card">
        <div class="label">${label}</div>
        <div class="value">${value}</div>
      </div>`
    )
    .join("");
}

function renderStlList(data) {
  renderStlSummary(data.summary);
  renderAlerts(data.alerts);
  const grid = document.getElementById("stl-fleet");
  if (!grid) return;
  if (!data.devices?.length) {
    grid.innerHTML = `<p class="empty">No STL links configured. Add one in Settings.</p>`;
    return;
  }
  grid.innerHTML = data.devices.map((device) => renderStlCard(device)).join("");
}

async function loadStlList() {
  const data = await fetchJson("/api/stl");
  renderStlList(data);
  const updated = document.getElementById("updated");
  if (updated) updated.textContent = `Updated ${fmtTime(new Date().toISOString())}`;
}

function renderStlDetail(device) {
  renderBreadcrumb(device, "stl-breadcrumb");
  const title = document.getElementById("stl-title");
  if (title) title.textContent = device.name;
  const sub = document.getElementById("stl-subtitle");
  if (sub) {
    sub.textContent = [
      device.model_label || device.model,
      device.host,
      device.location,
      device.station,
      device.link_label || device.link_state,
    ]
      .filter(Boolean)
      .join(" · ");
  }
  const err = document.getElementById("stl-error");
  if (err) {
    err.hidden = !device.error;
    err.textContent = device.error || "";
  }
  const meters = document.getElementById("stl-meters");
  if (meters) {
    const items = (device.meters || [])
      .map(
        (meter) => `
        <div class="meter-big">
          <dt>${escapeHtml(meter.label)}</dt>
          <dd>${fmtMeter(meter.value, meter.unit)}</dd>
        </div>`
      )
      .join("");
    meters.innerHTML = `<dl class="meter-row">${items || "<p class='empty'>No meters.</p>"}</dl>`;
  }
  const alarms = document.getElementById("stl-alarms");
  if (alarms) {
    const active = (device.alarms || []).filter((alarm) => alarm.active);
    alarms.innerHTML = active.length
      ? active.map((alarm) => `<li>${escapeHtml(alarm.label)}</li>`).join("")
      : `<li class="empty">No active STL alarms.</li>`;
  }
}

function drawStlCharts(points, device) {
  const grid = document.getElementById("chart-grid");
  if (!grid) return;
  const numeric = (device.meters || []).filter(
    (meter) => typeof meter.value === "number" && meter.category !== "link" && meter.category !== "alarm"
  );
  const charts = numeric.filter((meter) => seriesHasData(points, meter.key));
  if (!charts.length) {
    grid.innerHTML = `<p class="empty">No numeric STL history for this range yet.</p>`;
    return;
  }
  grid.innerHTML = charts
    .map(
      (meter, idx) => `
      <div class="chart-wrap">
        <p class="sub" style="margin-bottom:0.35rem">${escapeHtml(meter.label)}</p>
        <canvas id="chart-${escapeHtml(meter.key)}" height="180" data-key="${escapeHtml(meter.key)}" data-color="${CHART_COLORS[idx % CHART_COLORS.length]}"></canvas>
      </div>`
    )
    .join("");
  for (const meter of charts) {
    const canvas = document.getElementById(`chart-${meter.key}`);
    if (!canvas) continue;
    drawChart(canvas, points, meter.key, canvas.dataset.color || "#3b82f6");
  }
}

async function loadStlHistory(stlId, range, device) {
  const data = await fetchJson(
    `/api/stl/${encodeURIComponent(stlId)}/history?range=${range}`
  );
  drawStlCharts(data.points || [], device);
}

async function initStlPage() {
  const stlId = stlIdFromPath();
  const list = document.getElementById("stl-fleet");
  const summary = document.getElementById("summary");
  const detail = document.getElementById("stl-detail");

  if (!stlId) {
    if (detail) detail.hidden = true;
    document.getElementById("refresh-btn")?.addEventListener("click", () => {
      fetchJson("/api/stl/poll", { method: "POST" })
        .then((data) => {
          renderStlList(data);
          const updated = document.getElementById("updated");
          if (updated) updated.textContent = `Updated ${fmtTime(new Date().toISOString())}`;
        })
        .catch((err) => showToast("Poll failed", err.message || String(err), true));
    });
    await loadStlList();
    setInterval(() => loadStlList().catch(console.error), 15000);
    return;
  }

  if (list) list.hidden = true;
  if (summary) summary.hidden = true;
  if (detail) detail.hidden = false;
  let range = "24h";
  let latest = null;
  document.querySelectorAll("#stl-range-tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      range = btn.dataset.range;
      document.querySelectorAll("#stl-range-tabs button").forEach((item) => {
        item.classList.toggle("active", item === btn);
      });
      if (latest) loadStlHistory(stlId, range, latest).catch(console.error);
    });
  });
  const refresh = async () => {
    latest = await fetchJson(`/api/stl/${encodeURIComponent(stlId)}/poll`, { method: "POST" });
    renderStlDetail(latest);
    const alerts = await fetchJson("/api/alerts");
    renderAlerts(alerts);
    await loadStlHistory(stlId, range, latest);
    const updated = document.getElementById("updated");
    if (updated) updated.textContent = `Updated ${fmtTime(new Date().toISOString())}`;
  };
  document.getElementById("refresh-btn")?.addEventListener("click", () => {
    refresh().catch((err) => showToast("Poll failed", err.message || String(err), true));
  });
  latest = await fetchJson(`/api/stl/${encodeURIComponent(stlId)}`);
  renderStlDetail(latest);
  const alerts = await fetchJson("/api/alerts");
  renderAlerts(alerts);
  await loadStlHistory(stlId, range, latest);
  setInterval(() => {
    fetchJson(`/api/stl/${encodeURIComponent(stlId)}`)
      .then((device) => {
        latest = device;
        renderStlDetail(device);
        return fetchJson("/api/alerts");
      })
      .then((alerts) => renderAlerts(alerts))
      .catch(console.error);
  }, 15000);
}

document.addEventListener("DOMContentLoaded", () => {
  const page = document.body.dataset.page;
  if (page === "fleet") initFleetPage().catch(console.error);
  if (page === "wall") initWallPage().catch(console.error);
  if (page === "detail") initDetailPage().catch(console.error);
  if (page === "settings") initSettingsPage().catch(console.error);
  if (page === "stl") initStlPage().catch(console.error);
});
