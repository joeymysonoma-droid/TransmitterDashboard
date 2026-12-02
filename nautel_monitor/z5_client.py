"""Harris Z5 (KZST, Mt. Taylor) read through the z5-bridge Raspberry Pi.

The Z5 has no network interface. A Pi wired to its TB1 remote terminal strip
runs z5-bridge (install_z5_bridge.sh), which serves JSON over HTTP:

  GET  /status    engineering units, alarms, on-air state
  POST /command   phase 2 only: on_high | off | lower | raise

`host` is the Pi. `http_port` is the bridge port (8080); the dashboard's
default of 80 is treated as 8080 because the bridge never listens on 80.
`http_password` holds the bridge API token, needed only for commands.

A silent Pi, or a Pi with no fresh samples (HTTP 503 "no telemetry"), is
reported offline with no RF state. It is never reported as off-air.
"""

from __future__ import annotations

import json
import logging
import math
import urllib.error
import urllib.request
from typing import Any

from .models import AlarmState, MeterReading, TransmitterConfig, TransmitterReading, utc_now

logger = logging.getLogger(__name__)

BRIDGE_PORT = 8080

# Alarm labels the bridge reports in tx_alarms, shown even when clear so the
# detail page lists every monitored point.
KNOWN_ALARMS: tuple[tuple[str, str], ...] = (
    ("SUMMARY_FAULT", "Summary Fault"),
    ("VSWR_FAULT", "VSWR Fault"),
    ("PA_FAULT", "PA Fault"),
    ("PWR_LOW", "Power Low"),
)

# Dashboard action -> bridge command.
COMMANDS = {
    "rf_on": "on_high",
    "rf_off": "off",
    "power_raise": "raise",
    "power_lower": "lower",
}


class Z5BridgeError(RuntimeError):
    pass


def base_url(tx: TransmitterConfig) -> str:
    port = tx.http_port if tx.http_port and tx.http_port != 80 else BRIDGE_PORT
    return f"http://{tx.host}:{port}"


def poll_z5(tx: TransmitterConfig, timeout: float = 3.0) -> TransmitterReading:
    url = f"{base_url(tx)}/status"
    request = urllib.request.Request(url, headers={"User-Agent": "ASMG-TX-Dashboard"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - LAN device
            data = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as error:
        detail = _error_detail(error)
        if error.code == 503:
            return _offline(tx, f"Z5 bridge has no telemetry ({detail})")
        return _offline(tx, f"Z5 bridge HTTP {error.code}: {detail}")
    except (OSError, ValueError) as error:
        logger.warning("Z5 bridge failed for %s (%s): %s", tx.id, tx.host, error)
        return _offline(tx, f"Z5 bridge unreachable: {error}")
    if not isinstance(data, dict):
        return _offline(tx, "Z5 bridge returned an unexpected reply")
    return reading_from_status(tx, data)


def reading_from_status(tx: TransmitterConfig, data: dict[str, Any]) -> TransmitterReading:
    fwd_kw = _num(data.get("tx_power"))
    fwd_w = None if fwd_kw is None else round(fwd_kw * 1000.0, 1)
    rfl_w = _num(data.get("reflected_w"))
    pa_v = _num(data.get("pa_volts"))
    pa_a = _num(data.get("pa_amps"))
    apc = _num(data.get("apc_ref"))
    vswr = _vswr(fwd_w, rfl_w)

    on_air = data.get("on_air")
    rf_state = None if on_air is None else (1 if on_air else 0)
    remote = data.get("remote_enabled")
    local_remote = None if remote is None else (1 if remote else 0)

    meters = [
        MeterReading("fwd_pwr_w", "Forward Power", fwd_w, "W", "rf"),
        MeterReading("rfl_pwr_w", "Reflected Power", rfl_w, "W", "rf"),
        MeterReading("vswr", "VSWR (from fwd/rfl)", vswr, "", "rf"),
        MeterReading("pa_volts_v", "PA Volts", pa_v, "V", "pa"),
        MeterReading("pa_current_1_a", "PA Current", pa_a, "A", "pa"),
        MeterReading("apc_ref", "APC Reference", apc, "", "rf"),
    ]
    # The detail page adds its own RF State / Local-Remote panel from these.
    if rf_state is not None:
        meters.append(MeterReading("rf_state", "RF State", rf_state, "", "control"))
    if local_remote is not None:
        meters.append(MeterReading("local_remote", "Local/Remote", local_remote, "", "control"))

    active = [str(a) for a in (data.get("tx_alarms") or []) if str(a).strip()]
    alarms = [
        AlarmState(key=f"z5_{key.lower()}", label=label, active=key in active)
        for key, label in KNOWN_ALARMS
    ]
    known = {key for key, _ in KNOWN_ALARMS}
    alarms += [
        AlarmState(key=f"z5_{name.lower()}", label=name.replace("_", " ").title(), active=True)
        for name in active
        if name not in known
    ]
    if data.get("muted") is not None:
        alarms.append(AlarmState(key="z5_mute", label="Muted", active=bool(data.get("muted"))))

    core = (fwd_w, rfl_w, pa_v, pa_a, rf_state)
    answered = sum(1 for value in core if value is not None)
    status = "online" if answered == len(core) else "degraded" if answered else "offline"

    return TransmitterReading(
        tx_id=tx.id,
        timestamp=utc_now(),
        status=status,
        host=tx.host,
        name=tx.name,
        model=tx.model,
        location=tx.location,
        station=tx.station,
        fwd_pwr_w=fwd_w,
        rfl_pwr_w=rfl_w,
        vswr=vswr,
        pa_volts_v=pa_v,
        pa_current_1_a=pa_a,
        rf_state=rf_state,
        local_remote=local_remote,
        meters=meters,
        alarms=alarms,
        oid_ok=answered,
        oid_total=len(core),
        error=None if status == "online" else f"{answered}/{len(core)} key values read",
    )


def send_z5_command(tx: TransmitterConfig, action: str, *, timeout: float = 8.0) -> str:
    """POST one command to the bridge. The bridge enforces REMOTE, rate limit and its own gate."""
    cmd = COMMANDS.get(action)
    if cmd is None:
        raise Z5BridgeError(f"Action {action} is not supported on the Z5 bridge")
    token = (tx.http_password or "").strip()
    if not token:
        raise Z5BridgeError(
            "Z5 commands need the bridge API token in the transmitter's HTTP password "
            "(run 'z5ctl token' on the Pi)"
        )
    # The dashboard has already taken the confirm click(s) and the controls
    # password; OFF gets its second confirm in the UI before it reaches here.
    body = json.dumps({"cmd": cmd, "confirm": True, "confirm_off": cmd == "off"}).encode()
    request = urllib.request.Request(
        f"{base_url(tx)}/command",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-API-Token": token,
            "User-Agent": "ASMG-TX-Dashboard",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - LAN device
            reply = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as error:
        raise Z5BridgeError(f"Z5 bridge refused {cmd}: {_error_detail(error)}") from error
    except (OSError, ValueError) as error:
        raise Z5BridgeError(f"Z5 bridge unreachable: {error}") from error
    pulse = reply.get("pulse_s") if isinstance(reply, dict) else None
    suffix = f" ({pulse} s pulse)" if pulse is not None else ""
    return f"Z5 {cmd.upper().replace('_', ' ')} sent to {tx.name}{suffix}"


def _error_detail(error: urllib.error.HTTPError) -> str:
    try:
        text = error.read().decode("utf-8", "replace")
    except OSError:
        return error.reason or str(error.code)
    try:
        detail = json.loads(text).get("detail")
    except (ValueError, AttributeError):
        return text.strip()[:200] or str(error.reason)
    if isinstance(detail, dict):
        parts = [str(detail.get("error") or "")]
        if detail.get("sampler_error"):
            parts.append(str(detail["sampler_error"]))
        return ": ".join(p for p in parts if p) or json.dumps(detail)
    return str(detail)


def _vswr(fwd_w: float | None, rfl_w: float | None) -> float | None:
    if fwd_w is None or rfl_w is None or fwd_w <= 0 or rfl_w < 0:
        return None
    rho = math.sqrt(rfl_w / fwd_w)
    if rho >= 1:
        return None
    return round((1 + rho) / (1 - rho), 2)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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
