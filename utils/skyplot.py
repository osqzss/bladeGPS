#!/usr/bin/env python3
"""skyplot.py - Plot GPS satellite tracks on a skyplot from a RINEX 2
navigation (broadcast ephemeris) file.

The options follow bladeGPS:
  -e RINEX_NAV       GPS broadcast ephemeris file (RINEX 2.x), e.g. brdc3360.26n
  -l LAT,LON,HGT     User location in deg, deg, m (ellipsoidal).
                     Default: the bladeGPS default, 40.7850916,-73.968285,100
  -t YYYY/MM/DD,hh:mm:ss
                     Start time (GPS time). Default: the first ephemeris
                     epoch in the file, as bladeGPS does without -t.
  -d DURATION        Time span in seconds (default 3600)
  -m ELVMASK         Elevation mask in degrees (default 0)

Example:
  tools/venv/bin/python utils/skyplot.py -e brdc3360.26n -d 7200 -o sky.png

For each epoch, every satellite uses the healthy ephemeris whose toe is
closest, within 2 hours. The output is a PNG skyplot (north up, azimuth
clockwise, zenith at the center) and a table of the visible passes, which
is printed to stdout.
"""

import argparse
import math
import sys
from datetime import datetime, timedelta

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

# WGS-84 and GPS constants (IS-GPS-200)
GM = 3.986005e14
OMEGA_E = 7.2921151467e-5
WGS84_A = 6378137.0
WGS84_E2 = 6.69437999014e-3
GPS_EPOCH = datetime(1980, 1, 6)
SECONDS_IN_WEEK = 604800.0
MAX_AGE = 7200.0  # use an ephemeris within 2 h of its toe

DEFAULT_LLH = (40.7850916, -73.968285, 100.0)


# ---------------------------------------------------------------- time ----

def datetime2gps(t):
    """GPS datetime (no leap seconds) -> (week, seconds of week)."""
    dt = (t - GPS_EPOCH).total_seconds()
    week = int(dt // SECONDS_IN_WEEK)
    return week, dt - week * SECONDS_IN_WEEK


def gps2datetime(week, sow):
    return GPS_EPOCH + timedelta(seconds=week * SECONDS_IN_WEEK + sow)


def parse_time(s):
    try:
        return datetime.strptime(s, "%Y/%m/%d,%H:%M:%S")
    except ValueError:
        raise argparse.ArgumentTypeError("time must be YYYY/MM/DD,hh:mm:ss")


def parse_llh(s):
    try:
        v = [float(x) for x in s.split(",")]
    except ValueError:
        v = []
    if len(v) != 3:
        raise argparse.ArgumentTypeError("location must be LAT,LON,HGT")
    return tuple(v)


# --------------------------------------------------------------- RINEX ----

def _f(s):
    s = s.strip().replace("D", "E").replace("d", "e")
    return float(s) if s else 0.0


def read_rinex_nav(path):
    """Read a RINEX 2.x GPS navigation file.

    Returns a list of dicts, one per ephemeris record, with keys named after
    IS-GPS-200, plus 'toc' as (week, sow) and 'dt_toc' as a datetime.
    """
    with open(path) as fp:
        lines = fp.read().splitlines()

    i = 0
    while i < len(lines) and "END OF HEADER" not in lines[i]:
        if "RINEX VERSION / TYPE" in lines[i]:
            ver = _f(lines[i][0:9])
            typ = lines[i][20:21]
            if typ != "N":
                sys.exit(f"{path}: not a GPS navigation file (type '{typ}')")
            if not 2.0 <= ver < 3.0:
                sys.exit(f"{path}: RINEX version {ver} is not supported (2.x only)")
        i += 1
    if i >= len(lines):
        sys.exit(f"{path}: no END OF HEADER")
    i += 1

    ephs = []
    while i + 7 < len(lines):
        rec = lines[i:i + 8]
        i += 8
        if not rec[0].strip():
            continue
        l0 = rec[0].ljust(79)
        prn = int(l0[0:2])
        yy, mo, dd, hh, mi = (int(l0[k:k + 3]) for k in (2, 5, 8, 11, 14))
        ss = _f(l0[17:22])
        year = yy + (2000 if yy < 80 else 1900)
        t_toc = datetime(year, mo, dd, hh, mi) + timedelta(seconds=ss)

        v = [_f(l0[22:41]), _f(l0[41:60]), _f(l0[60:79])]
        for ln in rec[1:]:
            ln = ln.ljust(79)
            v += [_f(ln[k:k + 19]) for k in (3, 22, 41, 60)]

        e = dict(prn=prn, dt_toc=t_toc, toc=datetime2gps(t_toc),
                 af0=v[0], af1=v[1], af2=v[2],
                 iode=v[3], crs=v[4], deltan=v[5], m0=v[6],
                 cuc=v[7], ecc=v[8], cus=v[9], sqrta=v[10],
                 toe=v[11], cic=v[12], omg0=v[13], cis=v[14],
                 inc0=v[15], crc=v[16], aop=v[17], omgdot=v[18],
                 idot=v[19], week=int(v[21]),
                 health=int(v[24]))
        ephs.append(e)
    if not ephs:
        sys.exit(f"{path}: no ephemeris records")
    return ephs


# ---------------------------------------------------------------- orbit ----

def sat_ecef(e, week, sow):
    """Satellite ECEF position (m) at GPS time (week, sow), IS-GPS-200."""
    tk = (week - e["week"]) * SECONDS_IN_WEEK + (sow - e["toe"])
    a = e["sqrta"] ** 2
    n = math.sqrt(GM / a ** 3) + e["deltan"]
    mk = e["m0"] + n * tk
    ek = mk
    for _ in range(20):
        d = (ek - e["ecc"] * math.sin(ek) - mk) / (1.0 - e["ecc"] * math.cos(ek))
        ek -= d
        if abs(d) < 1e-14:
            break
    nu = math.atan2(math.sqrt(1.0 - e["ecc"] ** 2) * math.sin(ek),
                    math.cos(ek) - e["ecc"])
    phi = nu + e["aop"]
    s2, c2 = math.sin(2 * phi), math.cos(2 * phi)
    u = phi + e["cus"] * s2 + e["cuc"] * c2
    r = a * (1.0 - e["ecc"] * math.cos(ek)) + e["crs"] * s2 + e["crc"] * c2
    inc = e["inc0"] + e["idot"] * tk + e["cis"] * s2 + e["cic"] * c2
    om = e["omg0"] + (e["omgdot"] - OMEGA_E) * tk - OMEGA_E * e["toe"]
    xp, yp = r * math.cos(u), r * math.sin(u)
    return np.array([xp * math.cos(om) - yp * math.cos(inc) * math.sin(om),
                     xp * math.sin(om) + yp * math.cos(inc) * math.cos(om),
                     yp * math.sin(inc)])


def llh2ecef(lat, lon, h):
    lat, lon = math.radians(lat), math.radians(lon)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * math.sin(lat) ** 2)
    return np.array([(n + h) * math.cos(lat) * math.cos(lon),
                     (n + h) * math.cos(lat) * math.sin(lon),
                     (n * (1.0 - WGS84_E2) + h) * math.sin(lat)])


def enu_matrix(lat, lon):
    lat, lon = math.radians(lat), math.radians(lon)
    sl, cl = math.sin(lat), math.cos(lat)
    so, co = math.sin(lon), math.cos(lon)
    return np.array([[-so, co, 0.0],
                     [-sl * co, -sl * so, cl],
                     [cl * co, cl * so, sl]])


def azel(sat, rx, rot):
    """Azimuth and elevation in degrees of sat seen from rx."""
    los = sat - rx
    # Earth rotation during the signal travel time (Sagnac)
    tau = np.linalg.norm(los) / 299792458.0
    th = OMEGA_E * tau
    sat = np.array([sat[0] * math.cos(th) + sat[1] * math.sin(th),
                    -sat[0] * math.sin(th) + sat[1] * math.cos(th), sat[2]])
    e, n, u = rot @ (sat - rx)
    az = math.degrees(math.atan2(e, n)) % 360.0
    el = math.degrees(math.atan2(u, math.hypot(e, n)))
    return az, el


def select_eph(ephs_by_prn, prn, week, sow):
    """Healthy ephemeris with the closest toe, within MAX_AGE, or None."""
    best, best_dt = None, MAX_AGE
    for e in ephs_by_prn[prn]:
        if e["health"] != 0:
            continue
        dt = abs((week - e["week"]) * SECONDS_IN_WEEK + sow - e["toe"])
        if dt <= best_dt:
            best, best_dt = e, dt
    return best


# ----------------------------------------------------------------- main ----

def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-e", dest="nav", required=True, help="RINEX 2 navigation file")
    p.add_argument("-l", dest="llh", type=parse_llh, default=DEFAULT_LLH,
                   help="LAT,LON,HGT (deg, deg, m)")
    p.add_argument("-t", dest="start", type=parse_time,
                   help="start time YYYY/MM/DD,hh:mm:ss (GPS time)")
    p.add_argument("-d", dest="duration", type=float, default=3600.0,
                   help="time span in seconds (default 3600)")
    p.add_argument("-m", dest="elvmask", type=float, default=0.0,
                   help="elevation mask in degrees (default 0)")
    p.add_argument("-s", "--step", type=float, default=30.0,
                   help="time step in seconds (default 30)")
    p.add_argument("-o", "--out", default="skyplot.png", help="output PNG file")
    p.add_argument("--prn", help="only these PRNs, e.g. 1,3,17")
    a = p.parse_args()

    if a.duration < 0 or a.step <= 0:
        p.error("duration must be >= 0 and step > 0")

    ephs = read_rinex_nav(a.nav)
    by_prn = {}
    for e in ephs:
        by_prn.setdefault(e["prn"], []).append(e)
    prns = sorted(by_prn)
    if a.prn:
        want = {int(x) for x in a.prn.split(",")}
        prns = [k for k in prns if k in want]

    t0 = a.start or min(e["dt_toc"] for e in ephs)
    tmin = min(e["dt_toc"] for e in ephs) - timedelta(seconds=MAX_AGE)
    tmax = max(e["dt_toc"] for e in ephs) + timedelta(seconds=MAX_AGE)
    t1 = t0 + timedelta(seconds=a.duration)
    if t0 < tmin or t1 > tmax:
        print(f"Warning: the ephemeris file covers {tmin:%Y/%m/%d,%H:%M:%S} to "
              f"{tmax:%Y/%m/%d,%H:%M:%S}; epochs outside are skipped.",
              file=sys.stderr)

    lat, lon, h = a.llh
    rx = llh2ecef(lat, lon, h)
    rot = enu_matrix(lat, lon)

    times = np.arange(0.0, a.duration + 1e-9, a.step)
    w0, s0 = datetime2gps(t0)
    tracks = {}  # prn -> list of (t_offset, az, el)
    for dt in times:
        wk, sow = w0, s0 + dt
        wk += int(sow // SECONDS_IN_WEEK)
        sow %= SECONDS_IN_WEEK
        for prn in prns:
            e = select_eph(by_prn, prn, wk, sow)
            if e is None:
                continue
            az, el = azel(sat_ecef(e, wk, sow), rx, rot)
            tracks.setdefault(prn, []).append((dt, az, el))

    # Visible passes (contiguous runs above the mask)
    print(f"Location: {lat:.7f} {lon:.7f} {h:.1f} m")
    print(f"Start:    {t0:%Y/%m/%d,%H:%M:%S} GPS ({w0}:{s0:.0f}), "
          f"span {a.duration:.0f} s, step {a.step:g} s, mask {a.elvmask:g} deg")
    print(f"{'PRN':>3}  {'rise':>8}  {'set':>8}  {'max el':>6}  "
          f"{'az start':>8}  {'az end':>6}")
    visible = []
    for prn, tr in sorted(tracks.items()):
        arr = np.array(tr)
        up = arr[:, 2] >= a.elvmask
        if not up.any():
            continue
        visible.append(prn)
        idx = np.flatnonzero(up)
        runs = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1)
        for r in runs:
            seg = arr[r]
            ts = lambda s: (t0 + timedelta(seconds=s)).strftime("%H:%M:%S")
            print(f"{prn:3d}  {ts(seg[0, 0]):>8}  {ts(seg[-1, 0]):>8}  "
                  f"{seg[:, 2].max():6.1f}  {seg[0, 1]:8.1f}  {seg[-1, 1]:6.1f}")
    print(f"{len(visible)} satellites above {a.elvmask:g} deg")

    # Skyplot
    fig = plt.figure(figsize=(7.5, 8))
    ax = fig.add_subplot(projection="polar")
    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)
    ax.set_rlim(0, 90)
    ax.set_rticks([15, 30, 45, 60, 75, 90])
    ax.set_yticklabels(["75°", "60°", "45°", "30°", "15°", "0°"], fontsize=8)
    ax.set_xticks(np.radians(np.arange(0, 360, 45)))
    ax.set_xticklabels(["N", "NE", "E", "SE", "S", "SW", "W", "NW"])
    ax.set_rlabel_position(22.5)
    if a.elvmask > 0:
        th = np.linspace(0, 2 * np.pi, 361)
        ax.fill_between(th, 90 - a.elvmask, 90, color="0.85", zorder=0,
                        label=f"below {a.elvmask:g}° mask")

    cmap = plt.get_cmap("tab20")
    for k, prn in enumerate(visible):
        arr = np.array(tracks[prn])
        az = np.radians(arr[:, 1])
        r = 90.0 - arr[:, 2]
        r = np.where(arr[:, 2] >= a.elvmask, r, np.nan)  # break at the mask
        col = cmap(k % 20)
        ax.plot(az, r, "-", color=col, lw=1.8)
        ok = np.flatnonzero(~np.isnan(r))
        ax.plot(az[ok[0]], r[ok[0]], "o", color=col, ms=4)       # first point
        ax.plot(az[ok[-1]], r[ok[-1]], "o", color=col, ms=14,    # last point
                mfc="white", mew=1.5)
        ax.annotate(f"{prn:02d}", (az[ok[-1]], r[ok[-1]]), fontsize=10,
                    ha="center", va="center", color="k")

    ax.set_title(f"GPS skyplot  {lat:.4f}, {lon:.4f}, {h:.0f} m\n"
                 f"{t0:%Y/%m/%d %H:%M:%S} + {a.duration / 60:g} min (GPS time)\n"
                 f"small dot = start, labeled circle = end", fontsize=10)
    if a.elvmask > 0:
        ax.legend(loc="lower left", bbox_to_anchor=(-0.1, -0.1), fontsize=8)
    fig.tight_layout()
    fig.savefig(a.out, dpi=150)
    print(f"Wrote {a.out}")


if __name__ == "__main__":
    main()
