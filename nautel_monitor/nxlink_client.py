"""Read-only poll of a Nautel transmitter behind an NxLink remote unit.

Older Nautel transmitters (e.g. Virtuoso V3.5) are reached through an NxLink
box. Its SNMP tree (enterprise 28124) has no labels, but the NxLink web UI
serves labelled status pages without a login. Each poll loads two of them:

  device_status.htm?page=0   System Summary (RF on/off, local/remote, faults)
  device_status.htm?page=2   Meters (power, PA, IPA, temperatures, rails)

GET requests only. Nothing is written to the unit, and no login is used.
"""

from __future__ import annotations

import html
import logging
import re
import urllib.request

from .models import AlarmState, MeterReading, TransmitterConfig, TransmitterReading, utc_now

logger = logging.getLogger(__name__)

PAGE_SUMMARY = 0
PAGE_METERS = 2

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.I | re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_NUMBER = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*([A-Za-z%]*)")

# Section heading on the Meters page -> dashboard meter category.
_SECTION_CATEGORY = {
    "power meters": "rf",
    "ipa meters": "pa",
    "temperature meters": "cooling",
    "supply rail meters": "supply",
    "reject load meters": "rf",
}

# Meters-page label -> TransmitterReading field. Exhaust air stands in for
# heatsink temperature so the existing heatsink alert limit applies.
_CORE_FIELDS = {
    "Forward Power": "fwd_pwr_w",
    "Reflected Power": "rfl_pwr_w",
    "VSWR": "vswr",
    "PA VDC": "pa_volts_v",
    "Total PA Current": "pa_current_1_a",
    "Exhaust Temperature": "heatsink_temp_c",
    "+5V": "plus5_v",
    "+15V": "plus15_v",
    "-15V": "minus15_v",
    "Combiner Top Fan Speed": "fan1_rpm",
    "Combiner Bottom Fan Speed": "fan2_rpm",
}

_UNIT_SCALE = {"kw": ("W", 1000.0), "w": ("W", 1.0), "mw": ("W", 0.001), "c": ("°C", 1.0)}


def poll_nxlink(tx: TransmitterConfig, timeout: float = 5.0) -> TransmitterReading:
    try:
        summary_rows = _rows(_fetch(tx, PAGE_SUMMARY, timeout))
        meter_rows = _rows(_fetch(tx, PAGE_METERS, timeout))
    except OSError as error:
        logger.warning("NxLink HTTP failed for %s (%s): %s", tx.id, tx.host, error)
        return _offline(tx, f"NxLink unreachable: {error}")

    summary = _pairs(summary_rows)
    faults = _faults(summary_rows)

    meters: list[MeterReading] = []
    core: dict[str, float] = {}
    section = ""
    for cells in meter_rows:
        label = cells[0] if cells else ""
        value = cells[1] if len(cells) > 1 else ""
        if label and not value:
            section = label.lower()
            continue
        parsed = _parse_value(value)
        if not label or parsed is None:
            continue
        number, unit = parsed
        key = _slug(label)
        meters.append(
            MeterReading(
                key=key,
                label=label,
                value=number,
                unit=unit,
                category=_SECTION_CATEGORY.get(section, "rf"),
            )
        )
        field = _CORE_FIELDS.get(label)
        if field:
            core[field] = number

    rf_text = summary.get("RF Power", "").lower()
    rf_state = 1 if rf_text == "on" else 0 if rf_text == "off" else None
    control = summary.get("System Control", "").lower()
    local_remote = 1 if control == "remote" else 0 if control == "local" else None
    if rf_state is not None:
        meters.append(MeterReading(key="rf_state", label="RF State", value=rf_state, unit="", category="control"))
    if local_remote is not None:
        meters.append(
            MeterReading(key="local_remote", label="Local/Remote", value=local_remote, unit="", category="control")
        )

    alarms = [AlarmState(key=f"fault_{_slug(name)}", label=name, active=True) for name in faults]
    expected = 4  # forward, reflected, VSWR, RF state
    answered = sum(1 for key in ("fwd_pwr_w", "rfl_pwr_w", "vswr") if key in core) + (rf_state is not None)
    status = "online" if answered == expected else "degraded" if answered else "offline"

    def as_int(key: str) -> int | None:
        return int(core[key]) if key in core else None

    return TransmitterReading(
        tx_id=tx.id,
        timestamp=utc_now(),
        status=status,
        host=tx.host,
        name=tx.name,
        model=tx.model,
        location=tx.location,
        station=tx.station,
        fwd_pwr_w=core.get("fwd_pwr_w"),
        rfl_pwr_w=core.get("rfl_pwr_w"),
        vswr=core.get("vswr"),
        heatsink_temp_c=core.get("heatsink_temp_c"),
        pa_volts_v=core.get("pa_volts_v"),
        pa_current_1_a=core.get("pa_current_1_a"),
        plus15_v=core.get("plus15_v"),
        minus15_v=core.get("minus15_v"),
        plus5_v=core.get("plus5_v"),
        fan1_rpm=as_int("fan1_rpm"),
        fan2_rpm=as_int("fan2_rpm"),
        rf_state=rf_state,
        local_remote=local_remote,
        meters=meters,
        alarms=alarms,
        oid_ok=answered,
        oid_total=expected,
        error=None if status == "online" else f"{answered}/{expected} key values read",
    )


def _fetch(tx: TransmitterConfig, page: int, timeout: float) -> str:
    port = f":{tx.http_port}" if tx.http_port and tx.http_port != 80 else ""
    url = f"http://{tx.host}{port}/device_status.htm?dev=0&page={page}&user=&session="
    request = urllib.request.Request(url, headers={"User-Agent": "ASMG-TX-Dashboard"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - LAN device
        return response.read().decode("latin-1", "replace")


def _rows(page: str) -> list[list[str]]:
    rows = []
    for row in _ROW.findall(page):
        cells = [html.unescape(_TAG.sub("", cell)).replace("\xa0", " ").strip() for cell in _CELL.findall(row)]
        if cells:
            rows.append(cells)
    return rows


def _pairs(rows: list[list[str]]) -> dict[str, str]:
    return {cells[0]: cells[1] for cells in rows if len(cells) > 1 and cells[0] and cells[1]}


def _faults(rows: list[list[str]]) -> list[str]:
    """Rows after the 'Active Faults' heading on the summary page."""
    found: list[str] = []
    in_faults = False
    for cells in rows:
        first = cells[0] if cells else ""
        if first == "Active Faults":
            in_faults = True
            continue
        if in_faults and first:
            found.append(first)
    return found


def _parse_value(text: str) -> tuple[float, str] | None:
    match = _NUMBER.match(text)
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2)
    scaled = _UNIT_SCALE.get(unit.lower())
    if scaled:
        unit, factor = scaled
        number *= factor
    return round(number, 3), unit


def _slug(label: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    return slug or "value"


def _offline(tx: TransmitterConfig, error: str) -> TransmitterReading:
    return TransmitterReading(
        tx_id=tx.id,
        timestamp=utc_now(),
        status="offline",
        host=tx.host,
        name=tx.name,
        model=tx.model,
        location=tx.location,
        station=tx.station,
        error=error,
    )
