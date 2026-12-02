# ASMG TX Dashboard

Local web dashboard for **Nautel VS300 / VX**, **AAT FM**, **GatesAir Flexiva**, and **Crown/Ecreso (Audemat)** transmitters, plus **Intraplex HD Link / IP Link**, **Comrex ACCESS**, **BRIC-Link**, and **Inovonics Instream** STL paths. Polls meters and alarms (SNMPv2c for Nautel/AAT/STL, HTTP `/json` for Flexiva, WebSocket `/wscom` for Crown), stores history in SQLite, and shows a fleet overview plus per-TX detail charts. STL links are a second device class: they have their own page, table, and alert keys.

## Features

- **Fleet console** (`/`): navigator grouped **by location** or **by station** (toggle, remembered), channel strips with status lamps and meter bars (alert limits drawn as ticks), and an alarm table filtered to the current selection. Selection lives in the URL (`?group=&location=&station=&tx=&stl=`), so views can be bookmarked
- STL links appear under their station in the navigator and console; they keep their own history table and alert keys
- **Shared stations:** a unit whose station field names more than one call sign (`KZST & KJZY`, also `,` `/` `+`) is listed under each of those stations in the navigator, console, wall view, and reports, and its breadcrumb links to each one
- **STL page** (`/stl`): HD Link, IP Link, Comrex, BRIC-Link, and Inovonics Instream cards (link state, a few meters, alarm count)
- **Wall / TOC view** (`/wall`): the same location/station grouping with large high-contrast strips for TV displays
- **Settings** (`/settings`): edit transmitters, alerts, and RF control gating in the browser
- **Reports** (`/reports`): weekly / monthly fleet reports with trends, period-over-period changes, CSV downloads, and Print / Save PDF (see [Reports](#reports))
- Per-TX detail: grouped meters, active alarms, **model-aware** history charts (1h / 24h / 7d / 30d)
- Alerts: dashboard banner + toast, **Ack / Snooze**, recent event history, optional SMTP email
- **RF controls** (default **off**): gated RF On/Off on detail pages (password + confirm)
- Automatic polling (default 30s) with SQLite history (90-day retention)
- Links to Nautel AUI / Flexiva GUI where available
- Nautel OID maps from official MIBs (`mibs/`)

## Quick start

```powershell
cd D:\nautel-tx-dashboard
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Edit `config/transmitters.yaml` — set each transmitter’s `host` (and `snmp_community` for Nautel, or `http_username` / `http_password` for Flexiva). Or use **Settings** in the UI after first launch.

```powershell
python main.py
```

Open **http://localhost:8090** (default in config) or the port shown in the console.

```powershell
python main.py --port 8090
```

## Pages

| Path | Description |
|------|-------------|
| `/` | Fleet console (transmitters and STL links, grouped by location or station) |
| `/wall` | TOC / wall display |
| `/stl` | STL links (HD Link, IP Link, Comrex, BRIC-Link, Inovonics Instream) |
| `/stl/{id}` | One STL link, numeric meter charts |
| `/settings` | Web config editor (transmitters and STL) |
| `/reports` | Weekly / monthly reports, trends, CSV and PDF downloads |
| `/tx/{id}` | Transmitter detail + charts + RF controls (when enabled) |

## Reports

Open **Reports** from the fleet console (or `/reports`). Pick **This week**, **Last week**, **This month**, **Last month**, **Last 7 / 30 days**, or a custom date range. Use the **Location** and **Station** pickers to run the report for one site or one station (or both: one station at one site). The URL keeps the choices (`/reports?preset=last_month&station=KSRO`), so a report can be bookmarked, and the CSV downloads and PDF follow the same filter.

A station report includes units shared with other stations: a link whose station is `KZST & KJZY` (also `,` `/` `+`) appears in both the KZST and the KJZY report. Don't add station reports together; use the all-locations report for fleet totals.

Each report shows:

- Fleet totals: on-air %, transmitter reachability, total off-air time, alarm count and time in alarm, STL link-up %, and how many transmitters were under 99% on air. Changes (▲▼) compare with the previous period of the same kind (last week vs the week before, this month vs the same days last month)
- Daily charts: fleet on-air % and alarms per day
- Per-transmitter table: reachable %, on-air %, off-air time, average / min / max forward power, a daily power sparkline, max VSWR, max heatsink, alarms
- Per-STL table: reachable %, link-up %, link-down time, alarms
- Most frequent alarms by unit and condition

Downloads (CSV, UTF-8 with BOM so Excel opens them cleanly):

| File | Contents |
|------|----------|
| Summary | One row per unit for the period, with previous-period figures |
| Daily detail | One row per unit per day |
| Alarm log | Every alarm episode: start, clear, duration, unit, condition |

**Print / Save PDF** prints a white, landscape version of the page. Choose *Save as PDF* as the printer to attach it to a weekly or monthly report.

How the numbers are worked out:

- *Reachable* is the share of stored readings where the unit answered. *On air* (RF on) and *Link up* are measured over reachable time only, so a network or VPN outage between this PC and a site is not reported as the transmitter going off air
- *Backup transmitters*: set **Role → Backup (normally off)** on a TX in Settings (`role: backup` in `transmitters.yaml`). Its off time is shown on its own row but left out of off-air time, fleet on-air %, and the under-99% count. A backup TX also does not raise an RF-off alarm unless that TX's `alerts.on_rf_off` is set to `true`
- *Coverage* (hover a Reachable value) is how much of the period the dashboard was running and recording
- Days are in the dashboard PC's local time
- Completed days are summarized into a `daily_rollups` table that is kept after raw readings pass `history_retention_days`, so month-over-month and year-over-year trends survive the 90-day purge
- Alarm counts come from a new `alarm_events` table (kept 2 years). It starts recording when this version is installed; alarm changes (▲▼) stay hidden until the log covers the previous period

API: `GET /api/reports?preset=last_week` (JSON), plus `/api/reports/summary.csv`, `/api/reports/daily.csv`, `/api/reports/alarms.csv`. Use `preset=custom&start=YYYY-MM-DD&end=YYYY-MM-DD` for a custom range. Add `location=` and/or `station=` to filter (`Unassigned` matches units with that field blank).

## Nautel SNMP checklist

1. Enable SNMP (SNMPv2c is enough)
2. Set a read community and match it in `transmitters.yaml`
3. Allow UDP **161** from the machine running this app
4. Confirm Host Watch Dog is ON if AUI/SNMP drops after idle periods
5. Prefer VPN or a secured site LAN — do not expose SNMP to the internet
6. For RF control: transmitter must be in **REMOTE**, and the write community (or read community if it allows SET) must be configured

## STL SNMP checklist (HD Link / IP Link)

Read-only. Do not SNMP SET these links from the dashboard. There are no STL control endpoints.

1. On the unit, open **Network → SNMP** (HD Link) or **Configuration → Networking → SNMP** (IP Link) and confirm the address bar is the host you intend to poll.
2. Enable SNMPv2c. Leave “Use SNMPv3 Only” off if that option exists. If v1, v2, and v3 are all unchecked, check **SNMPv2** only.
3. Set a real **read-only** community. Do not use a read-write community for this dashboard.
4. Allow UDP **161** from the dashboard PC.
5. Confirm with a read-only probe (no SET):

```powershell
python scripts/probe_stl_snmp.py --host 192.0.2.20 --community public --model hdlink
python scripts/walk_stl_snmp.py --host 192.0.2.20 --community public --limit 200
```

`sysObjectID` for these Intraplex units is under enterprise **1.3.6.1.4.1.290**. That is not the Flexiva FM tree `1.3.6.1.4.1.43768`. Vendor MIB files from [intraplex.org](http://intraplex.org/) go in `mibs/`. Curated OIDs live in `nautel_monitor/stl_oids.py`.

Each family needs a working GET of signal or stream meters plus a link or alarm value before those OIDs are polled. HD Link uses radio SNR, receive level, and receiver lock. IP Link uses per-stream bitrate, loss, and connected state. Walk output belongs in `scraped/stl/` (gitignored). Do not commit communities or site addresses; `config/transmitters.yaml` stays gitignored.

## GatesAir Flexiva

Flexiva FAX units expose live datapoints at `http://{host}/json` (same feed as the web GUI). The dashboard polls that endpoint directly for forward/reflected power, VSWR, RF on, temperature, and fault bits. Credentials (`http_username` / `http_password`, e.g. `gates` / `gates`) are stored for GUI login compatibility; read polling does not consume a Flexiva login slot.

RF writes use GUI login + `/wssajax` and are **experimental** — do not test live until ready.

### Harris Z5 (z5-bridge)

The Z5 has no network port. A Raspberry Pi on its TB1 remote terminal strip runs z5-bridge (`install_z5_bridge.sh`), and the dashboard polls the Pi's `GET http://{host}:8080/status` with a 3-second timeout. Set `host` to the Pi's IP. `http_port` is the bridge port; the default `80` is treated as `8080`.

- Forward power arrives in kW and is shown in W. VSWR is computed from forward and reflected power; the Z5 doesn't report it.
- RF state is the bridge's `on_air` (ON HIGH or ON LOW, not muted, forward power above the floor). LOCAL/REMOTE comes from `remote_enabled`.
- Alarms: Summary Fault, VSWR Fault, PA Fault, Power Low, plus Muted.
- If the Pi doesn't answer, or answers 503 "no telemetry", the card is **offline** with no RF state, so it raises the unreachable alert and never the RF-off alert.

Commands (bridge Phase 2) are ON (high power), OFF, Raise and Lower. Put the bridge API token (`z5ctl token` on the Pi) in `http_password`, add the dashboard server's IP to the bridge's `commands.allowed_clients`, and set `commands.enabled: true` on the Pi. The dashboard's own controls gate and password still apply, the Z5 must be in REMOTE, and OFF asks for a second confirm. The bridge logs every command and refuses them while it's in Phase 1.

## Config

| Field | Description |
|-------|-------------|
| `id` | Stable ID used in URLs and history |
| `name` | Display name |
| `model` | `vs300`, `vx`, `aat`, `flexiva`, `crown`, `nxlink` (older Nautel such as a Virtuoso V3.5 behind an NxLink: read from the NxLink's labelled status pages over HTTP, no login, monitor only), or `z5` (Harris Z5 read through the z5-bridge Raspberry Pi on its TB1 remote strip; see below) |

STL devices use a separate `stl_devices:` list. `model` is `hdlink`, `iplink`, `iplink200n`, `comrex`, `briclink`, `instream`, `inovonics531`, or `gpsclock`. Use `iplink200n` for the IP Link 200n: it reports GatesAir enterprise 1.3.6.1.4.1.43768 and is read from the stream status table in `mibs/INTRAPLEX-IPLINK200N-MIB-STREAMS.MIB` (RTP state and rate per stream), not the IP Link 200 tables. Use `inovonics531` for an Inovonics 531N FM modulation monitor: read-only SNMP GETs under enterprise 1.3.6.1.4.1.42111.531 (`mibs/INOVONICS-MODEL531-MIB.mib`) for its four alarms, modulation, pilot, signal and multipath bars, and RDS call sign. Use `gpsclock` for a GPS time server (e.g. EndRun): one read-only NTP query on UDP 123 per poll; locked means stratum 1 with reference `GPS`, anything else raises a "Not locked to GPS" alarm. No SNMP community or password is needed. Fields: `id`, `name`, `host`, `snmp_community` (masked in the API like a password), `snmp_port`, `location`, `station`, optional `http_password` (Comrex and BRIC-Link web login, also masked), optional `related_tx_id`, optional `alerts.error_rate`. Commented examples in `config/transmitters.example.yaml` use placeholder hosts only.

Comrex ACCESS and BRIC-Link are read with their web socket. The poll sends login, unit status, and the peer list. It does not connect or disconnect a call. An Inovonics Instream (635 SiteStreamer) is read with HTTP `status.json`: tuned frequency, left/right level, and audio, RF, and RDS alarms. That request does not retune the receiver.
| `host` | Transmitter IP |
| `snmp_community` | Nautel / AAT read community |
| `snmp_write_community` | Optional Nautel write community (falls back to read) |
| `snmp_port` | Default `161` |
| `http_port` | Flexiva / Crown HTTP port (default `80`); z5-bridge port (`80` means `8080`) |
| `http_username` / `http_password` | Flexiva / Crown / AAT GUI credentials; for `z5`, `http_password` is the bridge API token |
| `location` | Optional site label (e.g. `Mt. Taylor`); groups the fleet console |
| `station` | Optional station / call sign (e.g. `KZST`); groups the fleet console. Blank shows as *Unassigned* |
| `controls_enabled` | Optional per-TX override (`true`/`false`) |
| `controls_password` | Optional per-TX controls password override |

Global options: `poll_interval_seconds`, `history_retention_days`, `history_min_interval_seconds`, `http_host`, `http_port`, `alerts`, `controls`.

### RF controls block

```yaml
controls:
  enabled: false   # must be true before any RF On/Off is allowed
  password: ""     # required when enabled
```

## API

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/health` | Service health |
| GET | `/api/transmitters` | All TX states + summary. Each reading carries `station` and `limits` (effective `forward_min_w`, `reflected_w`, `vswr`, `heatsink_c`) |
| GET | `/api/transmitters/{id}` | One TX |
| GET | `/api/transmitters/{id}/history?range=1h\|24h\|7d\|30d` | History points (includes meter extras) |
| GET | `/api/transmitters/{id}/history.csv?range=...` | CSV export for one TX |
| GET | `/api/history.csv?range=...` | CSV export for fleet |
| POST | `/api/poll` | Poll all now |
| POST | `/api/transmitters/{id}/poll` | Poll one now |
| POST | `/api/transmitters/{id}/control` | RF control (`{"action":"rf_on\|rf_off","password":"..."}`) |
| GET | `/api/controls/status` | Control gating + supported actions |
| GET | `/api/history/stats` | SQLite stats |
| GET | `/api/alerts` | Active alert state |
| POST | `/api/alerts/test` | Send a test email (requires SMTP config) |
| POST | `/api/alerts/ack` | Acknowledge alert (`{"key":"..."}`) |
| POST | `/api/alerts/snooze` | Snooze alert (`{"key":"...","minutes":60}`) |
| GET | `/api/config` | Current config (passwords and STL communities masked) |
| PUT | `/api/config` | Save config + live reload (transmitters and STL) |
| GET | `/api/stl` | All STL states |
| GET | `/api/stl/{id}` | One STL link |
| GET | `/api/stl/{id}/history?range=1h\|24h\|7d\|30d` | STL history (numeric meters) |
| POST | `/api/stl/poll` | Poll all STL links |
| POST | `/api/stl/{id}/poll` | Poll one STL link |

## Alerts

Edit the `alerts:` block in `config/transmitters.yaml` or use **Settings**:

- Dashboard banner/toasts work with no SMTP setup
- **Ack** hides an active alert until it clears (then can fire again)
- **Snooze 1h** suppresses an alert until the timer expires
- Set `email_enabled: true` plus SMTP fields to receive email
- Unconfigured hosts (blank `host`) are skipped when `skip_unconfigured: true`
- Defaults: alert after 3 failed polls, RF not ON, active TX alarm bits, VSWR ≥ 1.5, heatsink ≥ 70 °C
- Per-TX overrides: add an `alerts:` map under a transmitter. Explicit `null` disables that threshold for that TX only.

Email timing: an alarm emails only after it has held for `alerts.alert_delay_seconds` (default 60), and it counts as recovered only after staying clear for `alerts.clear_delay_seconds` (default 120). Until then a flapping alarm stays one episode, so Ack and Snooze hold and no new ALERT/RECOVERED mail goes out. `cooldown_minutes` spaces "still in alarm" reminders and also blocks a re-alert of the same condition inside the cooldown. RECOVERED mail is only sent for alarms that sent an ALERT. The dashboard itself shows alarms immediately.

STL alerts use a separate ruleset. Keys start with `stl:` so they do not collide with transmitter keys. Ack and Snooze are the same endpoints. Rules: unreachable after `unreachable_polls`, link down or a partial path, an active STL alarm, and an error-rate threshold only when that device’s override sets `alerts.error_rate` and the OID is actually present. STL alerts do not use forward power, VSWR, or RF-off.

## RF controls

- Default **disabled** (`controls.enabled: false`)
- Enable in **Settings**, set a controls password, then open a TX detail page
- Each command requires browser confirm + password
- **AAT:** web `rfControl` (same path as AAT_Monitor)
- **Nautel VS/VX:** SNMP SET on `RfOnOff` OID; refuses if not REMOTE
- **Flexiva / Crown:** experimental write clients — authorize before live testing

## MIB reference (Nautel)

Vendor MIB text is under `mibs/`:

- `NAUTEL-VS_SW_5.2-MIB.txt` — VS300 controller meters/alarms
- `NAUTEL-VX-7.1.0-MIB.txt` — VX controller meters/alarms (shared tree for VX2 / VX2.5)

Curated OIDs live in `nautel_monitor/oids.py`. Meter integers use Nautel’s Tenths/Hundredths/Thousandths scaling; `-2147483648` is treated as N/A.

## Notes

- Monitoring remains safe by default; RF writes stay off until explicitly enabled
- Uses a stdlib SNMPv2c client for Nautel and stdlib HTTP for Flexiva / AAT control
- Version **1.7.0**
