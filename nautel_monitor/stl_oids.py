"""Curated SNMPv2c OIDs for Intraplex HD Link and IP Link.

Enterprise 1.3.6.1.4.1.290 is the Intraplex tree (sysObjectID
1.3.6.1.4.1.290.7.1.1.0 on both families). GatesAir Flexiva transmitters
use 1.3.6.1.4.1.43768 — that tree is not valid for HD Link or IP Link.

Names below were checked with read-only GETs against HD Link firmware
V2.4.1 and IP Link 200 firmware V3.2.3. Vendor MIB text, when downloaded
from intraplex.org, belongs in mibs/. Scalar layouts can move between
firmware builds; confirm with scripts/probe_stl_snmp.py before trusting
a new release.

HD Link radio scalars live under
1.3.6.1.4.1.290.7.1.1.1.6.3.1.1.2.*
Observed on a receiver with a locked path: bandwidth 500 (matches the
loaded 500 kHz profile), constellation 256, SNR near 28, receive level
a negative dBm reading, and .2.7.0 = 1. The same .2.7.0 object read 2
on a transmitting HD Link. 0 is treated as path down.

IP Link stream rows are indexed under
1.3.6.1.4.1.290.7.1.1.1.8.6.1.3.1.{column}.{index}
Column 104 tracks stream rate in kbps, 123 is 1 while the stream is up,
135 is a loss percent, and 152 is an uptime string.
"""

from __future__ import annotations

from dataclasses import dataclass

# Not 1.3.6.1.4.1.43768 (Flexiva FM).
INTRAPLEX_ENTERPRISE = "1.3.6.1.4.1.290"
HD_ROOT = "1.3.6.1.4.1.290.7.1.1.1.6"
IP_ROOT = "1.3.6.1.4.1.290.7.1.1.1.8"

HD_RADIO = f"{HD_ROOT}.3.1.1.2"
HD_ALARM_COUNT = f"{HD_ROOT}.3.1.1.1.3.0"
HD_ROLE = f"{HD_ROOT}.3.1.2.1.12.1"
HD_FREQ_HZ = f"{HD_ROOT}.3.1.2.1.2.1"

IP_STREAM_TABLE = f"{IP_ROOT}.6.1.3.1"
IP_NAME_COLUMN = f"{IP_STREAM_TABLE}.2"

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"

# .2.7.0 on HD Link. 1 = receiver locked, 2 = transmitter on path, 0 = down.
HD_LOCK_UP = frozenset({1, 2})


@dataclass(frozen=True)
class StlScalar:
    key: str
    label: str
    oid: str
    unit: str
    category: str
    on_card: bool = False
    optional: bool = False


HD_SCALARS: tuple[StlScalar, ...] = (
    StlScalar("snr_db", "SNR", f"{HD_RADIO}.6.0", "dB", "signal", on_card=True),
    StlScalar("rx_level_dbm", "Rx level", f"{HD_RADIO}.4.0", "dBm", "signal", on_card=True),
    StlScalar("wb_level_dbm", "WB level", f"{HD_RADIO}.8.0", "dBm", "signal", on_card=True),
    StlScalar("bandwidth_khz", "Bandwidth", f"{HD_RADIO}.1.0", "kHz", "signal", on_card=True),
    StlScalar("modulation", "QAM", f"{HD_RADIO}.2.0", "", "signal"),
    StlScalar(
        "error_rate",
        "Error rate",
        f"{HD_RADIO}.5.0",
        "",
        "error",
        optional=True,
    ),
    StlScalar("rx_lock", "Lock", f"{HD_RADIO}.7.0", "", "link"),
    StlScalar("alarm_count", "Alarm count", HD_ALARM_COUNT, "", "alarm"),
    StlScalar("role", "Radio", HD_ROLE, "", "link", optional=True),
    StlScalar("freq_hz", "Frequency", HD_FREQ_HZ, "Hz", "signal", optional=True),
)

# column number -> meter metadata. name/connected/uptime are handled apart.
IP_METER_COLUMNS: tuple[tuple[int, str, str, str, str, bool], ...] = (
    # col, key, label, unit, category, on_card
    (104, "bitrate_kbps", "Bitrate", "kbps", "stream", True),
    (135, "packet_loss_pct", "Loss", "%", "error", True),
    (138, "stream_level", "Level", "", "stream", True),
)
IP_ENABLED_COLUMN = 3

# IP Link 200n (firmware 1.0.x) uses the GatesAir enterprise
# 1.3.6.1.4.1.43768 (iplink200n = .3.2.9.1), unlike the IP Link 200 above.
# Source: INTRAPLEX-IPLINK200N-MIB-STREAMS.MIB (2024-10-03) in mibs/.
# Rows are indexed by stream id. Only these read-only columns are polled.
N200_ROOT = "1.3.6.1.4.1.43768.3.2.9.1"
N200_STREAM_CONFIG = f"{N200_ROOT}.2.1.1.1"
N200_STREAM_STATUS = f"{N200_ROOT}.2.1.3.1"
N200_NAME_COLUMN = f"{N200_STREAM_CONFIG}.3"  # stream name
N200_DIRECTION_COLUMN = 4  # config table: 0 unused, 1 receive, 2 transmit
N200_CONNECTION_COLUMN = 2  # status table: 0 out of service, 1 in service
N200_UPTIME_COLUMN = 3  # status table: "2 d 9 h 59 m 43 s"
N200_RTP_STATE_COLUMN = 5  # status table: iplink200nStreamStatusRtpState
N200_RATE_COLUMN = 6  # status table: "1615 kbps"
N200_RTP_UP = 1

# Inovonics 531N FM modulation monitor. Source: INOVONICS-MODEL531-MIB.mib
# (2014-05-05) in mibs/. Scalars end in .0. Read-only GETs only: several
# objects (frequency, preset, modes) are read-write on the unit.
I531_ROOT = "1.3.6.1.4.1.42111.531"
I531_ALARMS = {  # 0 off, 1 on
    "audio_loss": (f"{I531_ROOT}.2.1.0", "Audio loss"),
    "low_signal": (f"{I531_ROOT}.2.2.0", "Low signal"),
    "multipath": (f"{I531_ROOT}.2.3.0", "Multipath"),
    "peak": (f"{I531_ROOT}.2.4.0", "Peak modulation"),
}
I531_FREQUENCY = f"{I531_ROOT}.3.1.0"  # 100 kHz steps: 1027 = 102.7 MHz
I531_STEREO = f"{I531_ROOT}.3.4.0"  # 0 mono, 1 stereo
I531_PEAK_SET = f"{I531_ROOT}.3.7.0"  # peak alarm threshold, %
I531_MOD_MODE = f"{I531_ROOT}.4.1.0"  # 0 total/peak, 1 +dev, 2 -dev, 3 pilot
I531_MOD = f"{I531_ROOT}.4.2.0"  # %
I531_MOD_PEAK = f"{I531_ROOT}.4.3.0"  # %, valid for mode 0-2
I531_DEMOD_MODE = f"{I531_ROOT}.4.4.0"  # 0 L/R, 1 L+R/L-R, 2 AM noise
I531_DEMOD_LEFT = f"{I531_ROOT}.4.5.0"
I531_DEMOD_RIGHT = f"{I531_ROOT}.4.6.0"
I531_SUBCARRIER = f"{I531_ROOT}.4.8.0"  # tenths of a percent
I531_PILOT = f"{I531_ROOT}.4.9.0"  # tenths of a percent
I531_MULTIPATH = f"{I531_ROOT}.4.10.0"  # 0-8
I531_SIGNAL = f"{I531_ROOT}.4.11.0"  # 0-8
I531_RDS_CALL = f"{I531_ROOT}.5.2.0"
I531_RDS_PS = f"{I531_ROOT}.5.3.0"
N200_RTP_STATES = {
    0: "not in use",
    1: "up",
    2: "down, no route",
    3: "down, WAN",
    4: "down, packet loss",
    5: "down, remote indication",
    6: "down, no channel activity",
    7: "down, AES unlocked",
    8: "down, percent loss",
    9: "send error",
    10: "down, receive queue full",
    11: "invalid configuration",
    12: "packet loss threshold",
    13: "SRT listening",
}
IP_CONNECTED_COLUMN = 123
IP_UPTIME_COLUMN = 152
