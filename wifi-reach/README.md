# WiFi Reach

Live WiFi signal meter and walk-around coverage map. One Python file, no installs.

## Run it

```
python3 wifi_reach.py
```

The page opens at http://localhost:8765. Walk around with the laptop and watch the number.

Try it without WiFi: `python3 wifi_reach.py --demo`

## Map your space

1. Click **Floor plan** and upload a photo or sketch (optional).
2. Stand somewhere. Wait a second.
3. Tap where you are on the map.
4. Repeat. The heatmap fills in. Red = dead zone.
5. **Save image** or **CSV** when done.

Turn on **Sound** to walk without looking. Faster, higher beeps = stronger signal.

## Phone mode

Phones can't read WiFi strength from a browser. So the script prints a second address.
Open it on your phone (same WiFi). It measures latency, packet loss and speed back to the laptop.
Leave the laptop near the router, walk with the phone.

## Signal guide

| dBm | Meaning |
|---|---|
| -50 or better | Excellent |
| -60 | Good. Video calls fine |
| -67 | Fair. Lowest for reliable calls |
| -75 | Weak. Drops and slow loads |
| -80 or worse | Dead zone |

## Platform notes

- **Windows**: works out of the box. Windows 11 may ask for Location permission for WiFi info.
- **macOS**: works out of the box but updates every 1-3s. For fast updates: `pip install pyobjc-framework-CoreWLAN`.
- **Linux**: reads `/proc/net/wireless`, `iw` or `nmcli`.
