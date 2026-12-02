"""Weekly / monthly fleet reports built from daily rollups and the alarm log."""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .history import HistoryStore, local_midnight_utc
from .models import AppConfig

PRESETS = (
    "today",
    "yesterday",
    "last7",
    "last30",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "custom",
)

PRESET_LABELS = {
    "today": "Today",
    "yesterday": "Yesterday",
    "last7": "Last 7 days",
    "last30": "Last 30 days",
    "this_week": "This week",
    "last_week": "Last week",
    "this_month": "This month",
    "last_month": "Last month",
    "custom": "Custom range",
}

CONDITION_LABELS = {
    "unreachable": "Unreachable",
    "rf_off": "RF off",
    "vswr": "High VSWR",
    "reflected": "High reflected power",
    "heatsink": "High heatsink temp",
    "forward_low": "Low forward power",
    "link_down": "Link down / degraded",
    "error_rate": "High error rate",
}

MAX_DAYS = 400

# Matches the fleet console's label for units with no location / station.
UNASSIGNED = "Unassigned"


def _norm_place(value: str | None) -> str:
    text = (value or "").strip()
    return "" if text.lower() == UNASSIGNED.lower() else text.lower()


def station_parts(value: str | None) -> list[str]:
    """Call signs in a station field. A shared unit ("KZST & KJZY") counts for each."""
    text = (value or "").strip()
    for sep in ("&", ",", "/", "+"):
        text = text.replace(sep, "|")
    parts = [part.strip() for part in text.split("|") if part.strip()]
    return parts or [""]


@dataclass(frozen=True)
class Scope:
    """Optional location / station filter. Empty means the whole fleet."""

    location: str = ""
    station: str = ""

    @classmethod
    def of(cls, location: str | None = None, station: str | None = None) -> "Scope":
        return cls((location or "").strip(), (station or "").strip())

    @property
    def active(self) -> bool:
        return bool(self.location or self.station)

    def matches(self, unit: dict[str, Any]) -> bool:
        if self.location and _norm_place(unit.get("location")) != _norm_place(self.location):
            return False
        if self.station:
            wanted = _norm_place(self.station)
            parts = {_norm_place(p) for p in station_parts(unit.get("station"))}
            if wanted not in parts and wanted != _norm_place(unit.get("station")):
                return False
        return True

    def label(self) -> str:
        parts = [p for p in (self.location, self.station) if p]
        return " · ".join(parts) if parts else "All locations"

    def slug(self) -> str:
        text = "-".join(p for p in (self.location, self.station) if p).lower()
        cleaned = "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in text)
        return "-".join(part for part in cleaned.split("-") if part)


@dataclass(frozen=True)
class Period:
    preset: str
    first_day: date  # inclusive, local
    last_day: date  # inclusive, local

    @property
    def days(self) -> int:
        return (self.last_day - self.first_day).days + 1

    @property
    def start(self) -> datetime:
        return local_midnight_utc(self.first_day)

    @property
    def end(self) -> datetime:
        return local_midnight_utc(self.last_day + timedelta(days=1))

    def previous(self) -> "Period":
        """The period of the same kind just before this one."""
        if self.preset in {"this_month", "last_month"} and self.first_day.day == 1:
            prev_last = self.first_day - timedelta(days=1)
            prev_first = prev_last.replace(day=1)
            if self.preset == "this_month":
                # Month to date: compare with the same number of days last month.
                span_end = prev_first + timedelta(days=self.days - 1)
                prev_last = min(prev_last, span_end)
            return Period("previous", prev_first, prev_last)
        if self.preset == "this_week":
            # Week to date: compare with the same weekdays last week.
            week = timedelta(days=7)
            return Period("previous", self.first_day - week, self.last_day - week)
        prev_last = self.first_day - timedelta(days=1)
        return Period("previous", prev_last - timedelta(days=self.days - 1), prev_last)

    def label(self) -> str:
        if self.first_day == self.last_day:
            return self.first_day.strftime("%a %b %d, %Y").replace(" 0", " ")
        return (
            f"{self.first_day.strftime('%b %d, %Y')} – "
            f"{self.last_day.strftime('%b %d, %Y')}"
        ).replace(" 0", " ")


def resolve_period(
    preset: str = "last7",
    start: str | None = None,
    end: str | None = None,
    today: date | None = None,
) -> Period:
    today = today or datetime.now().astimezone().date()
    preset = preset if preset in PRESETS else "last7"
    if preset == "custom":
        try:
            first = date.fromisoformat(str(start))
            last = date.fromisoformat(str(end or start))
        except ValueError as error:
            raise ValueError("Custom range needs start and end as YYYY-MM-DD") from error
        if last < first:
            first, last = last, first
        if (last - first).days + 1 > MAX_DAYS:
            raise ValueError(f"Range is limited to {MAX_DAYS} days")
        return Period("custom", first, last)
    if preset == "today":
        return Period(preset, today, today)
    if preset == "yesterday":
        day = today - timedelta(days=1)
        return Period(preset, day, day)
    if preset == "last30":
        return Period(preset, today - timedelta(days=29), today)
    if preset == "this_week":
        return Period(preset, today - timedelta(days=today.weekday()), today)
    if preset == "last_week":
        monday = today - timedelta(days=today.weekday() + 7)
        return Period(preset, monday, monday + timedelta(days=6))
    if preset == "this_month":
        return Period(preset, today.replace(day=1), today)
    if preset == "last_month":
        last = today.replace(day=1) - timedelta(days=1)
        return Period(preset, last.replace(day=1), last)
    return Period("last7", today - timedelta(days=6), today)


def _sample_interval(config: AppConfig) -> int:
    """Seconds between stored readings: the first poll at or past min_interval."""
    poll = max(1, int(config.poll_interval_seconds))
    minimum = max(1, int(config.history_min_interval_seconds))
    return poll * max(1, math.ceil(minimum / poll))


def _pct(part: float, whole: float) -> float | None:
    if not whole:
        return None
    return round(100.0 * part / whole, 2)


def _avg(total: float | None, count: int | None) -> float | None:
    if not count or total is None:
        return None
    return total / count


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def _max(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def _min(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        parsed = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def condition_label(condition: str, message: str) -> str:
    if condition.startswith("alarm:"):
        # Device-reported alarm: message is "Name: Alarm label".
        _name, _sep, label = (message or "").partition(": ")
        return label.strip() or condition[6:]
    return CONDITION_LABELS.get(condition, condition or "Alarm")


class _Acc:
    """Running totals for one unit over a set of days."""

    __slots__ = (
        "samples", "up", "ok", "fwd_sum", "fwd_n", "fwd_min", "fwd_max",
        "rfl_sum", "rfl_n", "rfl_max", "vswr_sum", "vswr_n", "vswr_max",
        "temp_sum", "temp_n", "temp_max",
    )

    def __init__(self) -> None:
        self.samples = self.up = self.ok = 0
        self.fwd_sum = self.rfl_sum = self.vswr_sum = self.temp_sum = 0.0
        self.fwd_n = self.rfl_n = self.vswr_n = self.temp_n = 0
        self.fwd_min = self.fwd_max = self.rfl_max = None
        self.vswr_max = self.temp_max = None

    def add(self, row: dict[str, Any]) -> None:
        self.samples += int(row.get("samples") or 0)
        self.up += int(row.get("up_samples") or 0)
        self.ok += int(row.get("ok_samples") or 0)
        for name in ("fwd", "rfl", "vswr", "temp"):
            setattr(self, f"{name}_sum", getattr(self, f"{name}_sum") + float(row.get(f"{name}_sum") or 0))
            setattr(self, f"{name}_n", getattr(self, f"{name}_n") + int(row.get(f"{name}_n") or 0))
        self.fwd_min = _min(self.fwd_min, row.get("fwd_min"))
        self.fwd_max = _max(self.fwd_max, row.get("fwd_max"))
        self.rfl_max = _max(self.rfl_max, row.get("rfl_max"))
        self.vswr_max = _max(self.vswr_max, row.get("vswr_max"))
        self.temp_max = _max(self.temp_max, row.get("temp_max"))

    def metrics(self, kind: str, interval: int, expected_seconds: float) -> dict[str, Any]:
        out: dict[str, Any] = {
            "samples": self.samples,
            "coverage_pct": (
                min(100.0, round(100.0 * self.samples * interval / expected_seconds, 1))
                if expected_seconds > 0
                else None
            ),
            # Reachable: the unit answered polls. On-air / link-up are measured
            # over reachable time only, so a monitoring or network outage is not
            # reported as the transmitter going off air.
            "uptime_pct": _pct(self.up, self.samples),
            "unreachable_minutes": round((self.samples - self.up) * interval / 60.0, 1),
        }
        if kind == "tx":
            out.update(
                {
                    "on_air_pct": _pct(self.ok, self.up),
                    "off_air_minutes": round((self.up - self.ok) * interval / 60.0, 1),
                    "fwd_avg_w": _round(_avg(self.fwd_sum, self.fwd_n), 1),
                    "fwd_min_w": _round(self.fwd_min, 1),
                    "fwd_max_w": _round(self.fwd_max, 1),
                    "rfl_avg_w": _round(_avg(self.rfl_sum, self.rfl_n), 2),
                    "rfl_max_w": _round(self.rfl_max, 2),
                    "vswr_avg": _round(_avg(self.vswr_sum, self.vswr_n), 3),
                    "vswr_max": _round(self.vswr_max, 3),
                    "temp_avg_c": _round(_avg(self.temp_sum, self.temp_n), 1),
                    "temp_max_c": _round(self.temp_max, 1),
                }
            )
        else:
            out.update(
                {
                    "link_up_pct": _pct(self.ok, self.up),
                    "link_down_minutes": round((self.up - self.ok) * interval / 60.0, 1),
                }
            )
        return out


def _alarm_stats(
    episodes: list[dict[str, Any]], start: datetime, end: datetime
) -> dict[tuple[str, str], dict[str, Any]]:
    """(kind, unit_id) -> count of alarms started in range and minutes in alarm."""
    now = datetime.now(timezone.utc)
    stats: dict[tuple[str, str], dict[str, Any]] = {}
    for ep in episodes:
        began = _parse(ep["started_at"])
        if began is None:
            continue
        cleared = _parse(ep.get("cleared_at")) or now
        overlap = (min(cleared, end) - max(began, start)).total_seconds()
        if overlap < 0:
            continue
        item = stats.setdefault(
            (ep["unit_kind"], ep["unit_id"]), {"alarms": 0, "alarm_minutes": 0.0}
        )
        if start <= began < end:
            item["alarms"] += 1
        item["alarm_minutes"] += overlap / 60.0
    return stats


def _expected_seconds(period: Period) -> float:
    """Seconds in the period, stopping at now for a period that includes today."""
    end = min(period.end, datetime.now(timezone.utc))
    return max(0.0, (end - period.start).total_seconds())


def _unit_directory(config: AppConfig) -> dict[tuple[str, str], dict[str, str]]:
    units: dict[tuple[str, str], dict[str, str]] = {}
    for tx in config.transmitters:
        units[("tx", tx.id)] = {
            "name": tx.name, "model": tx.model,
            "location": tx.location, "station": tx.station,
            "role": tx.role,
        }
    for stl in config.stl_devices:
        units[("stl", stl.id)] = {
            "name": stl.name, "model": stl.model,
            "location": stl.location, "station": stl.station,
        }
    return units


def _summarize(
    history: HistoryStore,
    config: AppConfig,
    period: Period,
    scope: Scope | None = None,
) -> tuple[dict[tuple[str, str], dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Per-unit metrics, the raw daily rows, and alarm episodes for a period."""
    rows = history.daily_rows(period.first_day, period.last_day)
    episodes = history.alarm_episodes(period.start, period.end)
    interval = _sample_interval(config)
    expected = _expected_seconds(period)
    directory = _unit_directory(config)

    accs: dict[tuple[str, str], _Acc] = {}
    seen_meta: dict[tuple[str, str], dict[str, str]] = {}
    for row in rows:
        key = (row["unit_kind"], row["unit_id"])
        accs.setdefault(key, _Acc()).add(row)
        seen_meta[key] = {
            "name": row.get("name") or row["unit_id"],
            "model": row.get("model") or "",
            "location": row.get("location") or "",
            "station": row.get("station") or "",
        }
    alarms = _alarm_stats(episodes, period.start, period.end)

    units: dict[tuple[str, str], dict[str, Any]] = {}
    for key in set(directory) | set(accs):
        kind, unit_id = key
        meta = directory.get(key) or seen_meta.get(key) or {}
        metrics = (accs.get(key) or _Acc()).metrics(kind, interval, expected)
        alarm = alarms.get(key, {"alarms": 0, "alarm_minutes": 0.0})
        units[key] = {
            "kind": kind,
            "id": unit_id,
            "name": meta.get("name") or unit_id,
            "model": meta.get("model") or "",
            "location": meta.get("location") or "",
            "station": meta.get("station") or "",
            "configured": key in directory,
            "role": meta.get("role") or ("main" if kind == "tx" else ""),
            **metrics,
            "alarms": alarm["alarms"],
            "alarm_minutes": round(alarm["alarm_minutes"], 1),
        }
    if scope is not None and scope.active:
        units = {key: unit for key, unit in units.items() if scope.matches(unit)}
        rows = [r for r in rows if (r["unit_kind"], r["unit_id"]) in units]
        episodes = [e for e in episodes if (e["unit_kind"], e["unit_id"]) in units]
    return units, rows, episodes


def _scope_options(units: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any]:
    """Locations, stations, and which stations sit at each location."""
    by_location: dict[str, set[str]] = {}
    stations: set[str] = set()
    for unit in units.values():
        location = (unit.get("location") or "").strip() or UNASSIGNED
        for part in station_parts(unit.get("station")):
            station = part or UNASSIGNED
            by_location.setdefault(location, set()).add(station)
            stations.add(station)

    def order(values: set[str]) -> list[str]:
        return sorted(values, key=lambda v: (v == UNASSIGNED, v.lower()))

    return {
        "locations": order(set(by_location)),
        "stations": order(stations),
        "stations_by_location": {loc: order(st) for loc, st in by_location.items()},
    }


def _fleet(units: list[dict[str, Any]], interval: int) -> dict[str, Any]:
    all_tx = [u for u in units if u["kind"] == "tx"]
    # Backup transmitters are expected to be off; keep them out of on-air totals.
    tx = [u for u in all_tx if u.get("role") != "backup"]
    stl = [u for u in units if u["kind"] == "stl"]
    def reachable(unit: dict[str, Any]) -> float:
        return unit["samples"] * (unit["uptime_pct"] or 0) / 100.0

    tx_samples = sum(u["samples"] for u in tx)
    tx_up = sum(reachable(u) for u in tx)
    tx_on = sum(reachable(u) * (u["on_air_pct"] or 0) / 100.0 for u in tx)
    stl_up = sum(reachable(u) for u in stl)
    stl_ok = sum(reachable(u) * (u["link_up_pct"] or 0) / 100.0 for u in stl)
    backup_off_air = sum(u.get("off_air_minutes") or 0 for u in all_tx if u.get("role") == "backup")
    return {
        "transmitters": len(tx),
        "backup_transmitters": len(all_tx) - len(tx),
        "samples": tx_samples + sum(u["samples"] for u in stl),
        "tx_samples": tx_samples,
        "stl_samples": sum(u["samples"] for u in stl),
        "stl_devices": len(stl),
        "on_air_pct": _pct(tx_on, tx_up),
        "uptime_pct": _pct(tx_up, tx_samples),
        "stl_link_up_pct": _pct(stl_ok, stl_up),
        "off_air_minutes": round(sum(u.get("off_air_minutes") or 0 for u in tx), 1),
        "backup_off_air_minutes": round(backup_off_air, 1),
        "alarms": sum(u["alarms"] for u in units),
        "tx_alarms": sum(u["alarms"] for u in tx),
        "stl_alarms": sum(u["alarms"] for u in stl),
        "alarm_minutes": round(sum(u["alarm_minutes"] for u in units), 1),
        "units_below_99": sum(
            1 for u in tx if u["on_air_pct"] is not None and u["on_air_pct"] < 99.0
        ),
        "sample_interval_seconds": interval,
    }


def _daily_series(
    period: Period,
    rows: list[dict[str, Any]],
    episodes: list[dict[str, Any]],
    backups: set[str] | None = None,
) -> dict[str, Any]:
    """Fleet and per-unit day-by-day series for trend charts."""
    days = [period.first_day + timedelta(days=i) for i in range(period.days)]
    day_keys = [d.isoformat() for d in days]

    alarms_by_day: dict[str, int] = {k: 0 for k in day_keys}
    unit_alarms: dict[tuple[str, str, str], int] = {}
    for ep in episodes:
        began = _parse(ep["started_at"])
        if began is None:
            continue
        day = began.astimezone().date().isoformat()
        if day in alarms_by_day:
            alarms_by_day[day] += 1
            ukey = (ep["unit_kind"], ep["unit_id"], day)
            unit_alarms[ukey] = unit_alarms.get(ukey, 0) + 1

    fleet_tx: dict[str, list[int]] = {k: [0, 0] for k in day_keys}
    fleet_stl: dict[str, list[int]] = {k: [0, 0] for k in day_keys}
    per_unit: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = row["day"]
        if day not in fleet_tx:
            continue
        samples = int(row.get("samples") or 0)
        up = int(row.get("up_samples") or 0)
        ok = int(row.get("ok_samples") or 0)
        is_backup = row["unit_kind"] == "tx" and row["unit_id"] in (backups or set())
        bucket = fleet_tx if row["unit_kind"] == "tx" else fleet_stl
        if not is_backup:
            bucket[day][0] += ok
            bucket[day][1] += up
        uid = f"{row['unit_kind']}:{row['unit_id']}"
        entry = per_unit.setdefault(uid, {})
        entry[day] = {
            "ok_pct": _pct(ok, up),
            "uptime_pct": _pct(up, samples),
            "fwd_avg_w": _round(_avg(row.get("fwd_sum"), row.get("fwd_n")), 1),
            "fwd_min_w": _round(row.get("fwd_min"), 1),
            "fwd_max_w": _round(row.get("fwd_max"), 1),
            "vswr_max": _round(row.get("vswr_max"), 3),
            "temp_max_c": _round(row.get("temp_max"), 1),
            "samples": samples,
        }

    units_out: dict[str, list[dict[str, Any]]] = {}
    for uid, by_day in per_unit.items():
        kind, _, unit_id = uid.partition(":")
        units_out[uid] = [
            {
                "day": k,
                **(by_day.get(k) or {"samples": 0}),
                "alarms": unit_alarms.get((kind, unit_id, k), 0),
            }
            for k in day_keys
        ]
    return {
        "days": day_keys,
        "fleet": [
            {
                "day": k,
                "on_air_pct": _pct(*fleet_tx[k]),
                "stl_link_up_pct": _pct(*fleet_stl[k]),
                "alarms": alarms_by_day[k],
            }
            for k in day_keys
        ],
        "units": units_out,
    }


def _top_conditions(
    episodes: list[dict[str, Any]], period: Period, units: dict[tuple[str, str], dict[str, Any]]
) -> list[dict[str, Any]]:
    counts: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ep in episodes:
        began = _parse(ep["started_at"])
        if began is None or not (period.start <= began < period.end):
            continue
        label = condition_label(ep.get("condition") or "", ep.get("message") or "")
        key = (ep["unit_kind"], ep["unit_id"], label)
        unit = units.get((ep["unit_kind"], ep["unit_id"]), {})
        item = counts.setdefault(
            key,
            {
                "kind": ep["unit_kind"],
                "unit_id": ep["unit_id"],
                "unit": unit.get("name") or ep["unit_id"],
                "condition": label,
                "count": 0,
            },
        )
        item["count"] += 1
    return sorted(counts.values(), key=lambda i: (-i["count"], i["unit"]))[:15]


def build_report(
    history: HistoryStore,
    config: AppConfig,
    period: Period,
    scope: Scope | None = None,
) -> dict[str, Any]:
    scope = scope or Scope()
    interval = _sample_interval(config)
    all_units, _rows, _eps = _summarize(history, config, period)
    units, rows, episodes = _summarize(history, config, period, scope)
    prev_period = period.previous()
    prev_units, _prev_rows, _prev_eps = _summarize(history, config, prev_period, scope)

    unit_list = sorted(
        units.values(),
        key=lambda u: (u["kind"] != "tx", u["location"].lower(), u["station"].lower(), u["name"].lower()),
    )
    for unit in unit_list:
        prev = prev_units.get((unit["kind"], unit["id"])) or {}
        unit["previous"] = {
            key: prev.get(key)
            for key in (
                "samples", "uptime_pct", "on_air_pct", "link_up_pct",
                "fwd_avg_w", "temp_max_c", "vswr_max", "alarms", "alarm_minutes",
            )
            if key in prev
        }

    fleet = _fleet(unit_list, interval)
    prev_fleet = _fleet(list(prev_units.values()), interval)
    has_data = any(u["samples"] for u in unit_list)
    # Alarm changes are only meaningful once the alarm log covers the previous period.
    log_start = _parse(history.alarm_log_start())
    alarms_comparable = log_start is not None and log_start <= prev_period.start
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "period": {
            "preset": period.preset,
            "preset_label": PRESET_LABELS.get(period.preset, period.preset),
            "label": period.label(),
            "first_day": period.first_day.isoformat(),
            "last_day": period.last_day.isoformat(),
            "days": period.days,
        },
        "previous_period": {
            "label": prev_period.label(),
            "first_day": prev_period.first_day.isoformat(),
            "last_day": prev_period.last_day.isoformat(),
        },
        "scope": {
            "location": scope.location,
            "station": scope.station,
            "label": scope.label(),
            "active": scope.active,
        },
        "scope_options": _scope_options(all_units),
        "has_data": has_data,
        "fleet": fleet,
        "previous_fleet": prev_fleet,
        "units": unit_list,
        "daily": _daily_series(
            period,
            rows,
            episodes,
            {u["id"] for u in unit_list if u["kind"] == "tx" and u.get("role") == "backup"},
        ),
        "top_alarms": _top_conditions(episodes, period, units),
        "alarm_log_count": len(episodes),
        "alarms_comparable": alarms_comparable,
    }


# ----- CSV exports ---------------------------------------------------------


def _local(ts: str | None) -> str:
    parsed = _parse(ts)
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S") if parsed else ""


def _csv(fieldnames: list[str], rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in fieldnames})
    # BOM so Excel opens UTF-8 (en dash, accents) correctly.
    return "﻿" + out.getvalue()


SUMMARY_FIELDS = [
    "scope", "period_start", "period_end", "type", "id", "name", "model", "role",
    "location", "station",
    "reachable_pct", "unreachable_minutes", "on_air_pct", "off_air_minutes",
    "link_up_pct", "link_down_minutes",
    "coverage_pct", "fwd_avg_w", "fwd_min_w", "fwd_max_w", "rfl_avg_w", "rfl_max_w",
    "vswr_avg", "vswr_max", "temp_avg_c", "temp_max_c", "alarms", "alarm_minutes",
    "prev_on_air_pct", "prev_link_up_pct", "prev_fwd_avg_w", "prev_alarms",
]


def summary_csv(report: dict[str, Any]) -> str:
    period = report["period"]
    rows = []
    for unit in report["units"]:
        prev = unit.get("previous") or {}
        rows.append(
            {
                **unit,
                "scope": report["scope"]["label"],
                "period_start": period["first_day"],
                "period_end": period["last_day"],
                "type": "Transmitter" if unit["kind"] == "tx" else "STL",
                "reachable_pct": unit.get("uptime_pct"),
                "prev_on_air_pct": prev.get("on_air_pct"),
                "prev_link_up_pct": prev.get("link_up_pct"),
                "prev_fwd_avg_w": prev.get("fwd_avg_w"),
                "prev_alarms": prev.get("alarms"),
            }
        )
    return _csv(SUMMARY_FIELDS, rows)


DAILY_FIELDS = [
    "day", "type", "id", "name", "location", "station", "samples",
    "reachable_pct", "on_air_or_link_up_pct", "fwd_avg_w", "fwd_min_w", "fwd_max_w",
    "vswr_max", "temp_max_c", "alarms",
]


def daily_csv(report: dict[str, Any]) -> str:
    names = {f"{u['kind']}:{u['id']}": u for u in report["units"]}
    rows = []
    for uid, series in sorted(report["daily"]["units"].items()):
        unit = names.get(uid) or {}
        kind, _, unit_id = uid.partition(":")
        for point in series:
            if not point.get("samples"):
                continue
            rows.append(
                {
                    **point,
                    "type": "Transmitter" if kind == "tx" else "STL",
                    "id": unit_id,
                    "name": unit.get("name") or unit_id,
                    "location": unit.get("location"),
                    "station": unit.get("station"),
                    "reachable_pct": point.get("uptime_pct"),
                    "on_air_or_link_up_pct": point.get("ok_pct"),
                }
            )
    return _csv(DAILY_FIELDS, rows)


ALARM_FIELDS = [
    "started", "cleared", "duration_minutes", "type", "unit_id", "unit",
    "location", "station", "condition", "message",
]


def alarms_csv(
    history: HistoryStore,
    config: AppConfig,
    period: Period,
    scope: Scope | None = None,
) -> str:
    directory = _unit_directory(config)
    now = datetime.now(timezone.utc)
    rows = []
    for ep in history.alarm_episodes(period.start, period.end):
        began = _parse(ep["started_at"])
        cleared = _parse(ep.get("cleared_at"))
        meta = directory.get((ep["unit_kind"], ep["unit_id"])) or {}
        if scope is not None and scope.active and not scope.matches(meta):
            continue
        duration = ((cleared or now) - began).total_seconds() / 60.0 if began else None
        rows.append(
            {
                "started": _local(ep["started_at"]),
                "cleared": _local(ep.get("cleared_at")) or "(still active)",
                "duration_minutes": None if duration is None else round(duration, 1),
                "type": "Transmitter" if ep["unit_kind"] == "tx" else "STL",
                "unit_id": ep["unit_id"],
                "unit": meta.get("name") or ep["unit_id"],
                "location": meta.get("location"),
                "station": meta.get("station"),
                "condition": condition_label(ep.get("condition") or "", ep.get("message") or ""),
                "message": ep.get("message"),
            }
        )
    return _csv(ALARM_FIELDS, rows)


def report_filename(period: Period, kind: str, scope: Scope | None = None) -> str:
    if period.first_day == period.last_day:
        span = period.first_day.isoformat()
    else:
        span = f"{period.first_day.isoformat()}_to_{period.last_day.isoformat()}"
    where = f"-{scope.slug()}" if scope is not None and scope.slug() else ""
    return f"asmg-{kind}{where}-{span}.csv"
