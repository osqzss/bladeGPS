# utils

Stand-alone helper scripts for bladeGPS. They do not need the receiver or the
bladeRF.

| Script | Purpose |
|---|---|
| `skyplot.py` | Plot GPS satellite tracks (skyplot) from a broadcast ephemeris file, for a user location and time span. |

## Requirements

Python 3 with numpy and matplotlib. The venv in `tools/venv` already has them:

    tools/venv/bin/python utils/skyplot.py ...

## skyplot.py

Computes the satellite azimuth and elevation from a RINEX 2 GPS navigation
file (for example `brdc3360.26n`, from the brdc downloader). It writes a PNG
skyplot and prints a table of the visible passes.

The options follow bladeGPS, so a scenario can be checked with the same
arguments before a run.

| Option | Meaning | Default |
|---|---|---|
| `-e FILE` | RINEX 2 GPS navigation file (required) | |
| `-l LAT,LON,HGT` | User location: deg, deg, m (ellipsoidal) | `40.7850916,-73.968285,100` (bladeGPS default) |
| `-t YYYY/MM/DD,hh:mm:ss` | Start time, GPS time | first ephemeris epoch in the file (as bladeGPS without `-t`) |
| `-d SEC` | Time span in seconds (`0` = one epoch) | `3600` |
| `-m DEG` | Elevation mask in degrees | `0` |
| `-s SEC` | Time step in seconds | `30` |
| `-o FILE` | Output PNG | `skyplot.png` |
| `--prn LIST` | Only these PRNs, e.g. `1,3,17` | all |

### Examples

The test scenario (default location, start of the file), 2 h, 10 deg mask:

    tools/venv/bin/python utils/skyplot.py -e brdc3360.26n -d 7200 -m 10 -o sky.png

Another location and start time:

    tools/venv/bin/python utils/skyplot.py -e brdc3360.26n \
        -l 35.274,137.014,100 -t 2026/12/02,06:00:00 -d 3600 -o nagoya.png

Printed table (one row per pass above the mask):

    PRN      rise       set  max el  az start  az end
      1  00:00:00  00:43:00    26.7      47.9    50.8
      3  00:00:00  02:00:00    38.8      88.8    37.7
    ...
    14 satellites above 10 deg

A rise time equal to the start, or a set time equal to the end, means that the
satellite was already up at the start, or still up at the end.

### The plot

- North is up and azimuth runs clockwise. The zenith is at the center and the
  horizon is at the edge.
- A small dot marks the start of each track. A labeled open circle marks the
  end.
- With `-m`, the area below the mask is shaded, and a track breaks where the
  satellite is below the mask.

### Method

- The satellite positions follow IS-GPS-200 (Kepler orbit plus harmonic
  corrections), with the Earth rotation correction during the signal travel
  time.
- At each epoch, each satellite uses the healthy ephemeris whose toe is
  closest, within 2 h. A satellite without one is skipped at that epoch.
- If the span runs past the coverage of the file (the first toc - 2 h to the
  last toc + 2 h), a warning goes to stderr and those epochs are skipped.
- Times are GPS time, with no leap-second conversion, as with `-t` in bladeGPS.
- The azimuth and elevation match the table that bladeGPS prints at startup
  to within 0.05 deg (checked with `brdc3360.26n` at the default location).

### Limitations

- GPS only, and RINEX 2.x only. RINEX 3 mixed files are not read.
- Satellites with a nonzero health flag are not plotted.
