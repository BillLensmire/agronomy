#!/usr/bin/env python3
"""Post sensor readings from a Raspberry Pi (or any computer) to RegenAgro.

Standard library only. Run it from cron every 15 minutes:

    */15 * * * *  /usr/bin/python3 /home/pi/pi_sensor_post.py >> /home/pi/sensor.log 2>&1

Settings come from the environment or /etc/regenagro.env (KEY=value lines):

    REGENAGRO_URL=https://garden.firedotsoftware.com/api/sensors/readings
    REGENAGRO_TOKEN=ra_…            (from Weather → the device's page; shown once)

Sensors read out of the box:
  * DS18B20 waterproof temperature probe (1-Wire, GPIO4) pushed into the soil → soil_temp_f
    Enable with `dtoverlay=w1-gpio` in /boot/firmware/config.txt. Several probes: each gets its serial number
    as a suffix unless you name them in PROBE_NAMES below.
  * Capacitive soil moisture sensor through an ADS1115 ADC (I²C) → soil_moisture (%), if the
    `adafruit-circuitpython-ads1x15` package is installed. Calibrate DRY/WET below with the sensor in air and in water.
  * Anything else: add a function to SENSORS that returns [(metric, value, unit), …].

If the network is down, readings are kept in a spool file and sent with the next successful run.
    python3 pi_sensor_post.py --demo     # send made-up values, to test the token and the URL
    python3 pi_sensor_post.py --dry-run  # read sensors and print, send nothing
"""
import argparse
import glob
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

SPOOL = os.path.expanduser("~/.regenagro_spool.jsonl")
MAX_SPOOL = 20000
PROBE_NAMES = {}  # e.g. {"28-3c01d607d4a1": "soil_temp_f_bed_a01"}
MOISTURE_DRY, MOISTURE_WET = 26000, 12000  # raw ADS1115 values: sensor in dry air / in a glass of water


def load_env(path="/etc/regenagro.env"):
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def ds18b20():
    out = []
    for dev in sorted(glob.glob("/sys/bus/w1/devices/28-*")):
        serial = os.path.basename(dev)
        try:
            lines = open(os.path.join(dev, "w1_slave")).read().splitlines()
        except OSError:
            continue
        if len(lines) < 2 or not lines[0].endswith("YES") or "t=" not in lines[1]:
            continue  # CRC failed: skip this reading
        c = int(lines[1].split("t=")[1]) / 1000
        if c in (85.0, -127.0):  # power-on / disconnected values
            continue
        name = PROBE_NAMES.get(serial) or ("soil_temp_f" if len(glob.glob("/sys/bus/w1/devices/28-*")) == 1
                                           else f"soil_temp_f.{serial[-4:]}")
        out.append((name, round(c * 9 / 5 + 32, 1), "°F"))
    return out


def ads1115_moisture():
    try:
        import adafruit_ads1x15.ads1115 as ADS
        import board
        import busio
        from adafruit_ads1x15.analog_in import AnalogIn
    except ImportError:
        return []
    ads = ADS.ADS1115(busio.I2C(board.SCL, board.SDA))
    raw = sum(AnalogIn(ads, ADS.P0).value for _ in range(5)) / 5
    pct = (MOISTURE_DRY - raw) / (MOISTURE_DRY - MOISTURE_WET) * 100
    return [("soil_moisture", round(max(0, min(100, pct)), 1), "%")]


def demo():
    return [("soil_temp_f", round(random.uniform(48, 72), 1), "°F"),
            ("soil_moisture", round(random.uniform(18, 45), 1), "%")]


SENSORS = [ds18b20, ads1115_moisture]


def read_all(use_demo=False):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for fn in ([demo] if use_demo else SENSORS):
        try:
            rows += [{"metric": m, "value": v, "unit": u, "taken_at": now} for m, v, u in fn()]
        except Exception as exc:  # noqa: BLE001 — one bad sensor must not stop the others
            print(f"{now} {fn.__name__} failed: {exc}", file=sys.stderr)
    return rows


def spool_load():
    if not os.path.exists(SPOOL):
        return []
    with open(SPOOL) as f:
        return [json.loads(line) for line in f if line.strip()][-MAX_SPOOL:]


def spool_save(rows):
    tmp = SPOOL + ".tmp"
    with open(tmp, "w") as f:
        for r in rows[-MAX_SPOOL:]:
            f.write(json.dumps(r) + "\n")
    os.replace(tmp, SPOOL)


def send(url, token, rows):
    req = urllib.request.Request(url, data=json.dumps({"readings": rows}).encode(), method="POST",
                                 headers={"Authorization": f"Token {token}", "Content-Type": "application/json",
                                          "User-Agent": "regenagro-pi/1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true", help="send made-up values")
    ap.add_argument("--dry-run", action="store_true", help="print readings, send nothing")
    args = ap.parse_args()
    load_env()
    rows = read_all(args.demo)
    if args.dry_run:
        print(json.dumps(rows, indent=2))
        return 0
    url, token = os.environ.get("REGENAGRO_URL"), os.environ.get("REGENAGRO_TOKEN")
    if not url or not token:
        print("Set REGENAGRO_URL and REGENAGRO_TOKEN (environment or /etc/regenagro.env)", file=sys.stderr)
        return 2
    pending = spool_load() + rows
    if not pending:
        print("No readings.")
        return 0
    sent = 0
    try:
        for i in range(0, len(pending), 500):
            send(url, token, pending[i:i + 500])
            sent = i + len(pending[i:i + 500])
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        print(f"Server refused ({exc.code}): {body}", file=sys.stderr)
        if exc.code in (400, 401):
            # 401 (bad token): keep everything until the token is fixed. 400 (bad data): resending can't help, drop it.
            spool_save(pending[sent:] if exc.code == 401 else [])
            return 1
        spool_save(pending[sent:])
        return 1
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"Offline ({exc}); {len(pending) - sent} reading(s) kept for next time.", file=sys.stderr)
        spool_save(pending[sent:])
        return 1
    spool_save([])
    print(f"{time.strftime('%Y-%m-%d %H:%M')} sent {sent} reading(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
