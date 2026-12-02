"""Read-only NTP status poll for GPS time servers (e.g. EndRun Technologies).

One NTPv4 client request per poll on UDP 123. A GPS-disciplined server that
is locked answers stratum 1 with reference id "GPS"; losing GPS shows as a
higher stratum, a different reference, or leap indicator 3 (unsynchronized).
Nothing is written to the unit.
"""

from __future__ import annotations

import logging
import socket
import struct
import time

from .models import AlarmState, MeterReading, StlDeviceConfig, StlReading, utc_now

logger = logging.getLogger(__name__)

NTP_PORT = 123
NTP_EPOCH_OFFSET = 2208988800  # seconds from 1900-01-01 to 1970-01-01
GPS_REFIDS = frozenset({"GPS", "GNSS", "GPS0", "GNS"})


def poll_gpsclock(
    device: StlDeviceConfig,
    *,
    timeout: float = 5.0,
    retries: int = 1,
) -> StlReading:
    if not device.configured:
        return _reading(device, reachable=False, status="offline", link_state="unknown",
                        label="Not configured", error="Host IP not configured")
    last_error: Exception | None = None
    for _ in range(max(1, retries + 1)):
        try:
            packet, sent, received = _query(device.host, timeout)
            break
        except OSError as error:
            last_error = error
    else:
        logger.warning("NTP failed for %s (%s): %s", device.id, device.host, last_error)
        return _reading(device, reachable=False, status="offline", link_state="unknown",
                        label="Unreachable", error="NTP unreachable")

    leap = packet[0] >> 6
    stratum = packet[1]
    ref = packet[12:16]
    refid = ref.decode("ascii", "replace").strip("\x00 ") if stratum <= 1 else ".".join(map(str, ref))
    root_dispersion_ms = struct.unpack("!I", packet[8:12])[0] / 65536 * 1000
    server_tx = _ntp_time(packet[40:48])
    offset_ms = (server_tx - (sent + received) / 2) * 1000 if server_tx else None

    locked = stratum == 1 and leap != 3 and refid.upper() in GPS_REFIDS
    alarms = [
        AlarmState(key="gps_unlocked", label="Not locked to GPS", active=not locked),
        AlarmState(key="unsynchronized", label="Clock unsynchronized", active=leap == 3),
    ]
    meters = [
        MeterReading(key="stratum", label="Stratum", value=stratum, unit="", category="signal"),
        MeterReading(key="root_dispersion_ms", label="Dispersion", value=round(root_dispersion_ms, 3),
                     unit="ms", category="signal"),
    ]
    if offset_ms is not None:
        # Relative to this PC's clock, so it includes this PC's own error.
        meters.append(MeterReading(key="offset_ms", label="Offset vs PC", value=round(offset_ms, 1),
                                   unit="ms", category="signal"))
    label = f"Stratum {stratum} · {refid or 'no ref'}"
    return _reading(
        device,
        reachable=True,
        status="online" if locked else "degraded",
        link_state="up" if locked else "degraded",
        label=label,
        meters=meters,
        alarms=alarms,
    )


def _query(host: str, timeout: float) -> tuple[bytes, float, float]:
    request = b"\x23" + 47 * b"\0"  # LI 0, version 4, mode 3 (client)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sent = time.time()
        sock.sendto(request, (host, NTP_PORT))
        data, _addr = sock.recvfrom(512)
        received = time.time()
    if len(data) < 48:
        raise OSError("short NTP reply")
    return data, sent, received


def _ntp_time(raw: bytes) -> float | None:
    seconds, fraction = struct.unpack("!II", raw)
    if not seconds:
        return None
    return seconds - NTP_EPOCH_OFFSET + fraction / 2**32


def _reading(
    device: StlDeviceConfig,
    *,
    reachable: bool,
    status: str,
    link_state: str,
    label: str,
    meters: list[MeterReading] | None = None,
    alarms: list[AlarmState] | None = None,
    error: str | None = None,
) -> StlReading:
    return StlReading(
        stl_id=device.id,
        timestamp=utc_now(),
        reachable=reachable,
        status=status,
        host=device.host,
        name=device.name,
        model=device.model,
        location=device.location,
        link_state=link_state,
        link_label=label,
        meters=meters or [],
        alarms=alarms or [],
        oid_ok=1 if reachable else 0,
        oid_total=1,
        error=error,
        related_tx_id=device.related_tx_id,
    )
