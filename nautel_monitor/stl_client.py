"""Read-only SNMPv2c polls for Intraplex HD Link and IP Link."""

from __future__ import annotations

import logging

from .models import (
    AlarmState,
    MeterReading,
    StlDeviceConfig,
    StlReading,
    is_briclink_model,
    is_comrex_model,
    is_hdlink_model,
    is_iplink_model,
    is_iplink200n_model,
    is_inovonics531_model,
    is_gpsclock_model,
    is_instream_model,
    utc_now,
)
from .snmp_client import SnmpError, snmp_get, snmp_getnext
from .stl_oids import (
    HD_LOCK_UP,
    HD_SCALARS,
    IP_CONNECTED_COLUMN,
    IP_ENABLED_COLUMN,
    IP_METER_COLUMNS,
    IP_NAME_COLUMN,
    IP_STREAM_TABLE,
    IP_UPTIME_COLUMN,
    I531_ALARMS,
    I531_DEMOD_LEFT,
    I531_DEMOD_MODE,
    I531_DEMOD_RIGHT,
    I531_FREQUENCY,
    I531_MOD,
    I531_MOD_MODE,
    I531_MOD_PEAK,
    I531_MULTIPATH,
    I531_PILOT,
    I531_RDS_CALL,
    I531_RDS_PS,
    I531_SIGNAL,
    I531_STEREO,
    N200_CONNECTION_COLUMN,
    N200_DIRECTION_COLUMN,
    N200_NAME_COLUMN,
    N200_RATE_COLUMN,
    N200_RTP_STATE_COLUMN,
    N200_RTP_STATES,
    N200_RTP_UP,
    N200_STREAM_CONFIG,
    N200_STREAM_STATUS,
    N200_UPTIME_COLUMN,
    SYS_DESCR,
    SYS_NAME,
    StlScalar,
)

logger = logging.getLogger(__name__)


def poll_stl(
    device: StlDeviceConfig,
    *,
    timeout: float = 5.0,
    retries: int = 1,
) -> StlReading:
    if is_hdlink_model(device.model):
        return poll_hdlink(device, timeout=timeout, retries=retries)
    if is_iplink_model(device.model):
        return poll_iplink(device, timeout=timeout, retries=retries)
    if is_iplink200n_model(device.model):
        return poll_iplink200n(device, timeout=timeout, retries=retries)
    if is_inovonics531_model(device.model):
        return poll_inovonics531(device, timeout=timeout, retries=retries)
    if is_gpsclock_model(device.model):
        from .ntp_client import poll_gpsclock

        return poll_gpsclock(device, timeout=timeout, retries=retries)
    if is_comrex_model(device.model) or is_briclink_model(device.model):
        from .codec_client import poll_comrex

        return poll_comrex(device, timeout=timeout, retries=retries)
    if is_instream_model(device.model):
        from .codec_client import poll_instream

        return poll_instream(device, timeout=timeout, retries=retries)
    return _offline(device, f"Unsupported STL model: {device.model}")


def poll_hdlink(
    device: StlDeviceConfig,
    *,
    timeout: float = 5.0,
    retries: int = 1,
) -> StlReading:
    if not device.configured:
        return _offline(device, "Host IP not configured", reachable=False)

    identity = _identity(device, timeout=timeout, retries=retries)
    if identity is None:
        return _offline(device, "SNMP unreachable")

    raw = _get_many(
        device,
        [item.oid for item in HD_SCALARS],
        timeout=timeout,
        retries=retries,
    )
    meters: list[MeterReading] = []
    alarms: list[AlarmState] = []
    oid_ok = 0
    oid_total = 0
    lock_value: int | None = None
    alarm_count: int | None = None
    role = ""

    for item in HD_SCALARS:
        if item.key in {"rx_lock", "alarm_count", "role"}:
            if not item.optional:
                oid_total += 1
            parsed = _interpret(item, raw.get(item.oid))
            if parsed.present:
                oid_ok += 1
            if item.key == "rx_lock" and isinstance(parsed.number, int):
                lock_value = parsed.number
            elif item.key == "alarm_count" and isinstance(parsed.number, int):
                alarm_count = parsed.number
            elif item.key == "role" and parsed.text:
                role = parsed.text
            continue

        if not item.optional:
            oid_total += 1
        parsed = _interpret(item, raw.get(item.oid))
        if not parsed.present:
            if item.optional:
                continue
            meters.append(_meter(item, None))
            continue
        oid_ok += 1
        if item.key == "freq_hz" and isinstance(parsed.number, (int, float)):
            mhz = float(parsed.number) / 1_000_000.0
            meters.append(
                MeterReading(
                    key="freq_mhz",
                    label="Frequency",
                    value=round(mhz, 3),
                    unit="MHz",
                    category=item.category,
                )
            )
            continue
        meters.append(_meter(item, parsed.number))

    if lock_value in HD_LOCK_UP:
        link_state = "up"
        link_label = "Locked" if lock_value == 1 else "On path"
    elif lock_value == 0:
        link_state = "down"
        link_label = "Down"
    elif lock_value is None:
        link_state = "unknown"
        link_label = "Unknown"
    else:
        link_state = "down"
        link_label = f"Lock {lock_value}"
    if role:
        link_label = f"{link_label} · {role}"

    if link_state == "down":
        alarms.append(AlarmState(key="link_down", label="Link down", active=True))
    if alarm_count is not None and alarm_count > 0:
        alarms.append(
            AlarmState(
                key="alarm_count",
                label=f"{alarm_count} STL alarm{'s' if alarm_count != 1 else ''}",
                active=True,
            )
        )

    status = _status(oid_ok, oid_total, link_state, alarms)
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=True,
        status=status,
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state=link_state,
        link_label=link_label,
        meters=meters,
        alarms=alarms,
        oid_ok=oid_ok,
        oid_total=oid_total,
        related_tx_id=device.related_tx_id,
        error=None if status != "degraded" else _partial_error(oid_ok, oid_total),
    )


def poll_iplink(
    device: StlDeviceConfig,
    *,
    timeout: float = 5.0,
    retries: int = 1,
) -> StlReading:
    if not device.configured:
        return _offline(device, "Host IP not configured", reachable=False)

    identity = _identity(device, timeout=timeout, retries=retries)
    if identity is None:
        return _offline(device, "SNMP unreachable")

    try:
        names = _walk_column(
            device,
            IP_NAME_COLUMN,
            timeout=timeout,
            retries=retries,
            limit=8,
        )
    except SnmpError as error:
        logger.warning("IP Link stream walk failed for %s: %s", device.id, error)
        return _reachable_down(device, f"Stream table unavailable: {error}")

    streams: list[dict[str, object]] = []
    for index, name in names:
        label = str(name).strip() if name is not None else ""
        if not label:
            continue
        columns = [IP_ENABLED_COLUMN, IP_CONNECTED_COLUMN, IP_UPTIME_COLUMN]
        columns.extend(col for col, *_rest in IP_METER_COLUMNS)
        oids = [f"{IP_STREAM_TABLE}.{col}.{index}" for col in columns]
        raw = _get_many(device, oids, timeout=timeout, retries=retries)
        row: dict[str, object] = {"index": index, "name": label}
        for col in columns:
            row[col] = raw.get(f"{IP_STREAM_TABLE}.{col}.{index}")
        streams.append(row)

    if not streams:
        return _reachable_down(device, "No streams in SNMP table")

    up = 0
    alarms: list[AlarmState] = []
    bitrate_total = 0.0
    bitrate_seen = False
    loss_max: float | None = None
    level_values: list[float] = []
    oid_ok = 1  # identity GET succeeded
    oid_total = 1

    for row in streams:
        connected = _as_int(row.get(IP_CONNECTED_COLUMN))
        enabled = _as_int(row.get(IP_ENABLED_COLUMN))
        is_up = connected == 1
        if is_up:
            up += 1
        elif enabled in (None, 1):
            alarms.append(
                AlarmState(
                    key=f"stream_{row['index']}",
                    label=f"{row['name']} down",
                    active=True,
                )
            )
        bitrate = _parse_number(row.get(104))
        if isinstance(bitrate, (int, float)) and is_up:
            bitrate_total += float(bitrate)
            bitrate_seen = True
        loss = _parse_number(row.get(135))
        if isinstance(loss, (int, float)):
            loss_max = loss if loss_max is None else max(loss_max, float(loss))
        level = _parse_number(row.get(138))
        if isinstance(level, (int, float)):
            level_values.append(float(level))

    total = len(streams)
    if up == total:
        link_state = "up"
    elif up == 0:
        link_state = "down"
    else:
        link_state = "degraded"
    link_label = f"{up}/{total} streams up"

    meters = [
        MeterReading(
            key="streams_up",
            label="Streams up",
            value=up,
            unit="",
            category="stream",
        )
    ]
    oid_total += 1
    oid_ok += 1
    if bitrate_seen:
        meters.append(
            MeterReading(
                key="bitrate_kbps",
                label="Bitrate",
                value=round(bitrate_total, 1),
                unit="kbps",
                category="stream",
            )
        )
        oid_ok += 1
    oid_total += 1
    if loss_max is not None:
        meters.append(
            MeterReading(
                key="packet_loss_pct",
                label="Loss",
                value=round(loss_max, 3),
                unit="%",
                category="error",
            )
        )
        oid_ok += 1
    oid_total += 1
    if level_values:
        meters.append(
            MeterReading(
                key="stream_level",
                label="Level",
                value=round(sum(level_values) / len(level_values), 2),
                unit="",
                category="stream",
            )
        )
        oid_ok += 1
    oid_total += 1

    if link_state == "down":
        alarms.append(AlarmState(key="link_down", label="Link down", active=True))

    status = _status(oid_ok, max(oid_total, 1), link_state, alarms)
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=True,
        status=status,
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state=link_state,
        link_label=link_label,
        meters=meters,
        alarms=alarms,
        oid_ok=oid_ok,
        oid_total=oid_total,
        related_tx_id=device.related_tx_id,
    )


def poll_iplink200n(
    device: StlDeviceConfig,
    *,
    timeout: float = 5.0,
    retries: int = 1,
) -> StlReading:
    """IP Link 200n: per-stream RTP state and rate from the GatesAir tree."""
    if not device.configured:
        return _offline(device, "Host IP not configured", reachable=False)

    identity = _identity(device, timeout=timeout, retries=retries)
    if identity is None:
        return _offline(device, "SNMP unreachable")

    try:
        names = _walk_column(
            device,
            N200_NAME_COLUMN,
            timeout=timeout,
            retries=retries,
            limit=16,
        )
    except SnmpError as error:
        logger.warning("IP Link 200n stream walk failed for %s: %s", device.id, error)
        return _reachable_down(device, f"Stream table unavailable: {error}")

    streams: list[dict[str, object]] = []
    for index, name in names:
        label = str(name).strip() if name is not None else ""
        if not label:
            continue
        oids = {
            "direction": f"{N200_STREAM_CONFIG}.{N200_DIRECTION_COLUMN}.{index}",
            "connection": f"{N200_STREAM_STATUS}.{N200_CONNECTION_COLUMN}.{index}",
            "rtp": f"{N200_STREAM_STATUS}.{N200_RTP_STATE_COLUMN}.{index}",
            "rate": f"{N200_STREAM_STATUS}.{N200_RATE_COLUMN}.{index}",
            "uptime": f"{N200_STREAM_STATUS}.{N200_UPTIME_COLUMN}.{index}",
        }
        raw = _get_many(device, list(oids.values()), timeout=timeout, retries=retries)
        row: dict[str, object] = {"index": index, "name": label}
        for key, oid in oids.items():
            row[key] = raw.get(oid)
        if _as_int(row["direction"]) == 0:
            continue  # unused row
        streams.append(row)

    if not streams:
        return _reachable_down(device, "No streams configured")

    up = 0
    answered = 0
    alarms: list[AlarmState] = []
    stream_meters: list[MeterReading] = []
    rate_total = 0.0
    rate_seen = False
    for row in streams:
        rtp = _as_int(row["rtp"])
        if rtp is not None:
            answered += 1
        is_up = rtp == N200_RTP_UP
        if is_up:
            up += 1
        else:
            state = N200_RTP_STATES.get(rtp, f"state {rtp}") if rtp is not None else "no status"
            alarms.append(
                AlarmState(
                    key=f"stream_{row['index']}",
                    label=f"{row['name']}: {state}",
                    active=True,
                )
            )
        rate = _leading_number(row["rate"])
        if rate is not None:
            stream_meters.append(
                MeterReading(
                    key=f"stream_{row['index']}_kbps",
                    label=str(row["name"]),
                    value=rate,
                    unit="kbps",
                    category="stream",
                )
            )
            if is_up:
                rate_total += rate
                rate_seen = True

    total = len(streams)
    if up == total:
        link_state = "up"
    elif up == 0:
        link_state = "down"
    else:
        link_state = "degraded"
    meters = [
        MeterReading(key="streams_up", label="Streams up", value=up, unit="", category="stream")
    ]
    if rate_seen:
        meters.append(
            MeterReading(
                key="bitrate_kbps",
                label="Bitrate",
                value=round(rate_total, 1),
                unit="kbps",
                category="stream",
            )
        )
    meters.extend(stream_meters)
    if link_state == "down":
        alarms.append(AlarmState(key="link_down", label="Link down", active=True))

    oid_total = 1 + total
    oid_ok = 1 + answered
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=True,
        status=_status(oid_ok, oid_total, link_state, alarms),
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state=link_state,
        link_label=f"{up}/{total} streams up",
        meters=meters,
        alarms=alarms,
        oid_ok=oid_ok,
        oid_total=oid_total,
        error=_partial_error(oid_ok, oid_total),
        related_tx_id=device.related_tx_id,
    )


def poll_inovonics531(
    device: StlDeviceConfig,
    *,
    timeout: float = 5.0,
    retries: int = 1,
) -> StlReading:
    """Inovonics 531N off-air monitor: alarms, modulation, pilot, signal, RDS."""
    if not device.configured:
        return _offline(device, "Host IP not configured", reachable=False)

    alarm_oids = {key: oid for key, (oid, _label) in I531_ALARMS.items()}
    values = {
        "frequency": I531_FREQUENCY,
        "stereo": I531_STEREO,
        "mod_mode": I531_MOD_MODE,
        "mod": I531_MOD,
        "mod_peak": I531_MOD_PEAK,
        "demod_mode": I531_DEMOD_MODE,
        "demod_left": I531_DEMOD_LEFT,
        "demod_right": I531_DEMOD_RIGHT,
        "pilot": I531_PILOT,
        "multipath": I531_MULTIPATH,
        "signal": I531_SIGNAL,
        "call": I531_RDS_CALL,
        "ps": I531_RDS_PS,
        **alarm_oids,
    }
    # The 531N answers sysDescr/sysName alone but errors on some batched
    # system GETs, so reachability is judged by its own tree.
    try:
        raw = snmp_get(
            device.host,
            device.snmp_community,
            list(values.values()),
            port=device.snmp_port,
            timeout=timeout,
            retries=retries,
        )
    except SnmpError:
        raw = _get_many(device, list(values.values()), timeout=timeout, retries=0)
    if not raw:
        logger.warning("SNMP failed for STL %s (%s): no 531N values", device.id, device.host)
        return _offline(device, "SNMP unreachable")
    v = {key: raw.get(oid) for key, oid in values.items()}

    alarms = [
        AlarmState(key=key, label=label, active=_as_int(v[key]) == 1)
        for key, (_oid, label) in I531_ALARMS.items()
        if v[key] is not None
    ]
    active = {alarm.key for alarm in alarms if alarm.active}

    meters: list[MeterReading] = []

    def add(key: str, label: str, value: object, unit: str, category: str, scale: float = 1.0) -> None:
        number = _parse_number(value)
        if isinstance(number, (int, float)):
            value_out = round(number / scale, 1) if scale != 1.0 else number
            meters.append(MeterReading(key=key, label=label, value=value_out, unit=unit, category=category))

    mod_mode = _as_int(v["mod_mode"])
    add("signal", "Signal", v["signal"], "/8", "signal")
    if mod_mode == 3:
        add("modulation", "Pilot mod", v["mod"], "%", "signal")
    else:
        add("modulation", "Modulation", v["mod"], "%", "signal")
        add("modulation_peak", "Peak mod", v["mod_peak"], "%", "signal")
    add("pilot", "Pilot", v["pilot"], "%", "signal", scale=10.0)
    add("multipath", "Multipath", v["multipath"], "/8", "signal")
    demod_mode = _as_int(v["demod_mode"])
    left, right = {0: ("Left", "Right"), 1: ("L+R", "L-R"), 2: ("AM noise", "AM noise R")}.get(
        demod_mode if demod_mode is not None else -1, ("Demod L", "Demod R")
    )
    add("demod_left", left, v["demod_left"], "dB", "signal")
    add("demod_right", right, v["demod_right"], "dB", "signal")

    freq = _parse_number(v["frequency"])
    call = str(v["call"] or "").replace("\x00", "").strip()
    parts = []
    if isinstance(freq, (int, float)) and freq:
        parts.append(f"{freq / 10:.1f} MHz")
    if call:
        parts.append(call)
    stereo = _as_int(v["stereo"])
    if stereo is not None:
        parts.append("Stereo" if stereo == 1 else "Mono")

    if "audio_loss" in active:
        link_state = "down"
    elif "low_signal" in active:
        link_state = "degraded"
    else:
        link_state = "up"
    oid_total = len(values)
    oid_ok = sum(1 for value in v.values() if value is not None)
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=True,
        status=_status(oid_ok, oid_total, link_state, alarms),
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state=link_state,
        link_label=" · ".join(parts) or "Off-air monitor",
        meters=meters,
        alarms=alarms,
        oid_ok=oid_ok,
        oid_total=oid_total,
        error=_partial_error(oid_ok, oid_total),
        related_tx_id=device.related_tx_id,
    )


def _leading_number(value: object) -> float | None:
    """'1615 kbps' -> 1615.0. Plain numbers pass through."""
    number = _parse_number(value)
    if isinstance(number, (int, float)):
        return float(number)
    if isinstance(value, str):
        head = value.strip().split(" ", 1)[0]
        try:
            return float(head)
        except ValueError:
            return None
    return None


def _identity(
    device: StlDeviceConfig,
    *,
    timeout: float,
    retries: int,
) -> dict[str, int | str | None] | None:
    try:
        return snmp_get(
            device.host,
            device.snmp_community,
            [SYS_DESCR, SYS_NAME],
            port=device.snmp_port,
            timeout=timeout,
            retries=retries,
        )
    except SnmpError as error:
        logger.warning("SNMP failed for STL %s (%s): %s", device.id, device.host, error)
        return None


def _get_many(
    device: StlDeviceConfig,
    oids: list[str],
    *,
    timeout: float,
    retries: int,
) -> dict[str, int | str | None]:
    if not oids:
        return {}
    try:
        return snmp_get(
            device.host,
            device.snmp_community,
            oids,
            port=device.snmp_port,
            timeout=timeout,
            retries=retries,
        )
    except SnmpError:
        merged: dict[str, int | str | None] = {}
        for oid in oids:
            try:
                merged.update(
                    snmp_get(
                        device.host,
                        device.snmp_community,
                        [oid],
                        port=device.snmp_port,
                        timeout=timeout,
                        retries=0,
                    )
                )
            except SnmpError:
                continue
        return merged


def _walk_column(
    device: StlDeviceConfig,
    column: str,
    *,
    timeout: float,
    retries: int,
    limit: int,
) -> list[tuple[str, int | str | None]]:
    current = column
    found: list[tuple[str, int | str | None]] = []
    prefix = column + "."
    for _ in range(limit):
        try:
            nxt, value = snmp_getnext(
                device.host,
                device.snmp_community,
                current,
                port=device.snmp_port,
                timeout=timeout,
                retries=retries,
            )
        except SnmpError as error:
            if found and "end of mib" in str(error):
                break
            if not found:
                raise
            break
        if not nxt.startswith(prefix):
            break
        index = nxt[len(prefix) :]
        if "." in index:
            break
        found.append((index, value))
        current = nxt
    return found


class _Parsed:
    def __init__(self, present: bool, number: int | float | None, text: str) -> None:
        self.present = present
        self.number = number
        self.text = text


def _interpret(item: StlScalar, raw: int | str | None) -> _Parsed:
    if raw is None:
        return _Parsed(False, None, "")
    if isinstance(raw, str) and not raw.strip():
        return _Parsed(False, None, "")
    number = _parse_number(raw)
    text = raw.strip() if isinstance(raw, str) else ""
    if number is None and not text:
        return _Parsed(False, None, "")
    return _Parsed(True, number, text)


def _meter(item: StlScalar, value: int | float | None) -> MeterReading:
    return MeterReading(
        key=item.key,
        label=item.label,
        value=value,
        unit=item.unit,
        category=item.category,
    )


def _parse_number(value: object) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() in {"not available", "unknown"}:
            return None
        try:
            if any(ch in text for ch in ".eE"):
                return float(text)
            return int(text)
        except ValueError:
            return None
    return None


def _as_int(value: object) -> int | None:
    number = _parse_number(value)
    if isinstance(number, bool) or number is None:
        return None
    return int(number)


def _status(
    oid_ok: int,
    oid_total: int,
    link_state: str,
    alarms: list[AlarmState],
) -> str:
    if oid_total and oid_ok == 0:
        return "offline"
    if link_state in {"down", "degraded", "unknown"}:
        return "degraded"
    if any(alarm.active for alarm in alarms):
        return "degraded"
    if oid_ok < oid_total:
        return "degraded"
    return "online"


def _partial_error(oid_ok: int, oid_total: int) -> str | None:
    if oid_total and oid_ok < oid_total:
        return f"{oid_ok}/{oid_total} OIDs answered"
    return None


def _offline(device: StlDeviceConfig, error: str, *, reachable: bool = False) -> StlReading:
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=reachable,
        status="offline",
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state="unknown",
        link_label="Unreachable" if device.configured else "Not configured",
        error=error,
        related_tx_id=device.related_tx_id,
    )


def _reachable_down(device: StlDeviceConfig, error: str) -> StlReading:
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=True,
        status="degraded",
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state="unknown",
        link_label="Unknown",
        error=error,
        related_tx_id=device.related_tx_id,
        alarms=[AlarmState(key="link_down", label="Link state unknown", active=True)],
    )
