# Weather & sensors

## Weather (automatic)
Weather comes from [Open-Meteo](https://open-meteo.com) (free, no key). It needs the farm's **ZIP code** or its
latitude/longitude in **Farm settings**. The ZIP is turned into coordinates on the first fetch. For 53036 that is
about 43.14, −88.60.

* The worker refreshes every farm every 6 hours. It keeps the last two weeks and a **10-day forecast**: high and low
  (°F), rain (in), soil temperature at about 2.5″, wind and reference evapotranspiration (ET₀). The **Last two weeks** panel shows a temperature
  graph (highs and lows) and a daily rain graph above its day-by-day table; hover or tap a point for the value.
* **GDD** are growing degree days, base 50 °F, with highs capped at 86 °F. They are counted from January 1. A farm's
  first fetch loads the whole season; **Load season** does it again by hand.
* **Frost:** a forecast low of **33 °F or lower** between mid-March and mid-November puts a *❄ Frost risk: cover tender
  crops* reminder on the Crops board for the day before. It goes away by itself if the forecast warms up.
* By hand: `manage.py weather [farm-slug] [--backfill 2026-01-01]`.

## Manual readings
**Weather → 📏 Manual readings** is for anything measured by hand: rain gauge (`rain_in`), soil thermometer
(`soil_temp_f`), moisture meter (`soil_moisture`), water EC or pH. Helpers can log them, and there is a *Rain gauge*
button on the Today screen. Use the same metric names as your sensors so the readings line up.

## Sensors (Raspberry Pi and others)
1. **Weather → ＋ Sensor device** (managers). Name it and pick its block or bed.
2. Copy the **token** shown after saving. It is shown **once**, and only a hash of it is kept. If it is lost, use
   **🔑 New token**; the old token stops working.
3. The device posts JSON to `https://<your domain>/api/sensors/readings` with the header
   `Authorization: Token ra_…`:

```json
{"readings": [
  {"metric": "soil_moisture", "value": 31.5, "unit": "%", "taken_at": "2026-06-01T07:30:00-05:00"},
  {"metric": "soil_temp_f", "value": 58.1, "unit": "°F"}
]}
```

A single reading object or a plain list also works. `taken_at` is optional (the default is now). A time without an offset
is read in the farm's time zone. Metric names are 1–40 characters (`a-z 0-9 _ . -`). Up to 1000 readings per request.
If any reading is invalid, nothing is saved and the reply says which reading is wrong.

### Raspberry Pi script
`tools/pi_sensor_post.py` (Python standard library only):

```sh
sudo sh -c 'printf "REGENAGRO_URL=https://garden.firedotsoftware.com/api/sensors/readings\nREGENAGRO_TOKEN=ra_…\n" > /etc/regenagro.env'
python3 pi_sensor_post.py --demo          # test the token with made-up values
python3 pi_sensor_post.py --dry-run       # read the real sensors, send nothing
crontab -e   →   */15 * * * * /usr/bin/python3 /home/pi/pi_sensor_post.py >> /home/pi/sensor.log 2>&1
```

It reads **DS18B20** soil temperature probes (1-Wire; add `dtoverlay=w1-gpio` to `/boot/firmware/config.txt`) and a
**capacitive soil-moisture sensor through an ADS1115** (`pip install adafruit-circuitpython-ads1x15`). Calibrate
`MOISTURE_DRY`/`MOISTURE_WET` with the sensor in air and in water. When the internet is down, readings are kept in
`~/.regenagro_spool.jsonl` and sent on the next run.
