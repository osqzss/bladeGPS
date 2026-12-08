#!/usr/bin/env python3
"""
analyze.py - Offline analysis of a ubx_log.py run for the bladeGPS position
bias investigation.

Usage:
  python tools/analyze.py logs/TS_LABEL.ubx [--ref-llh LAT,LON,H | --ref-ecef X,Y,Z]
                          [--nav RINEX_NAV] [--skip SEC] [--out DIR]

The reference position is taken, in this order, from --ref-ecef, --ref-llh,
the "-l" option in the bladeGPS command line stored in TS_LABEL.cfg.txt, or
the first "xyz =" line of TS_LABEL.bladegps.txt. Heights are ellipsoidal.

Outputs (in DIR, default logs/TS_LABEL_analysis/):
  summary.txt      key numbers (also printed)
  pvt.csv          NAV-PVT, NAV-POSECEF ENU error, NAV-CLOCK, NAV-DOP per epoch
  sat.csv          NAV-SAT per satellite and epoch
  rawx.csv         RXM-RAWX per satellite and epoch
  cmc.csv          code-minus-carrier and Doppler consistency per lock segment
  sfrbx.txt        decoded GPS subframe events (page 18 iono/UTC, WN, IODE)
  *.png            plots
"""

import argparse
import csv
import math
import os
import re
import sys
from collections import defaultdict

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import ubxio
import gnssmodels as gm

D2R = math.pi / 180.0


def grp(msg, name, i):
    return getattr(msg, "%s_%02d" % (name, i))


def signed(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


# ---------------------------------------------------------------------------
# GPS LNAV subframe decoding (RXM-SFRBX)
# ---------------------------------------------------------------------------

def sfrbx_words(msg):
    """Return the ten 24-bit data words of a GPS subframe, or None."""
    words = [grp(msg, "dwrd", i) & 0x3FFFFFFF for i in range(1, msg.numWords + 1)]
    if len(words) != 10:
        return None
    if (words[0] >> 22) & 0xFF == 0x74:  # Inverted polarity
        words = [w ^ 0x3FFFFFFF for w in words]
    if (words[0] >> 22) & 0xFF != 0x8B:
        return None
    return [(w >> 6) & 0xFFFFFF for w in words]


def decode_subframe(d):
    """d: ten 24-bit data words. Returns a dict with the fields of interest."""
    out = {"tow": ((d[1] >> 7) & 0x1FFFF) * 6, "sfid": (d[1] >> 2) & 0x7}
    sf = out["sfid"]
    if sf == 1:
        out["wn"] = (d[2] >> 14) & 0x3FF
        out["ura"] = (d[2] >> 8) & 0xF
        out["health"] = (d[2] >> 2) & 0x3F
        out["iodc"] = (((d[2]) & 0x3) << 8) | ((d[7] >> 16) & 0xFF)
        out["tgd"] = signed(d[6] & 0xFF, 8) * 2.0 ** -31
        out["toc"] = (d[7] & 0xFFFF) * 16
        out["af2"] = signed((d[8] >> 16) & 0xFF, 8) * 2.0 ** -55
        out["af1"] = signed(d[8] & 0xFFFF, 16) * 2.0 ** -43
        out["af0"] = signed((d[9] >> 2) & 0x3FFFFF, 22) * 2.0 ** -31
    elif sf == 2:
        out["iode"] = (d[2] >> 16) & 0xFF
        out["toe"] = ((d[9] >> 8) & 0xFFFF) * 16
    elif sf == 3:
        out["iode"] = (d[9] >> 16) & 0xFF
    elif sf in (4, 5):
        out["dataid"] = (d[2] >> 22) & 0x3
        out["svid"] = (d[2] >> 16) & 0x3F
        if sf == 4 and out["svid"] == 56:
            out["alpha"] = [signed((d[2] >> 8) & 0xFF, 8) * 2.0 ** -30,
                            signed(d[2] & 0xFF, 8) * 2.0 ** -27,
                            signed((d[3] >> 16) & 0xFF, 8) * 2.0 ** -24,
                            signed((d[3] >> 8) & 0xFF, 8) * 2.0 ** -24]
            out["beta"] = [signed(d[3] & 0xFF, 8) * 2.0 ** 11,
                           signed((d[4] >> 16) & 0xFF, 8) * 2.0 ** 14,
                           signed((d[4] >> 8) & 0xFF, 8) * 2.0 ** 16,
                           signed(d[4] & 0xFF, 8) * 2.0 ** 16]
            out["A1"] = signed(d[5], 24) * 2.0 ** -50
            out["A0"] = signed((d[6] << 8) | ((d[7] >> 16) & 0xFF), 32) * 2.0 ** -30
            out["tot"] = ((d[7] >> 8) & 0xFF) * 4096
            out["wnt"] = d[7] & 0xFF
            out["dtls"] = signed((d[8] >> 16) & 0xFF, 8)
            out["wnlsf"] = (d[8] >> 8) & 0xFF
            out["dn"] = d[8] & 0xFF
            out["dtlsf"] = signed((d[9] >> 16) & 0xFF, 8)
    return out


# ---------------------------------------------------------------------------
# Reference position
# ---------------------------------------------------------------------------

def find_reference(args, base):
    if args.ref_ecef:
        xyz = np.array([float(v) for v in args.ref_ecef.split(",")])
        return xyz, "--ref-ecef"
    if args.ref_llh:
        lat, lon, h = [float(v) for v in args.ref_llh.split(",")]
        return gm.llh2ecef(lat * D2R, lon * D2R, h), "--ref-llh"
    cfg = base + ".cfg.txt"
    if os.path.exists(cfg):
        for line in open(cfg):
            if line.startswith("bladeGPS command:"):
                m = re.search(r"-l\s+'?([-\d.]+),([-\d.]+),([-\d.]+)", line)
                if m:
                    lat, lon, h = [float(v) for v in m.groups()]
                    return gm.llh2ecef(lat * D2R, lon * D2R, h), "bladeGPS -l in cfg.txt"
    bg = base + ".bladegps.txt"
    if os.path.exists(bg):
        for line in open(bg, errors="replace"):
            m = re.match(r"xyz =\s*([-\d.]+),\s*([-\d.]+),\s*([-\d.]+)", line)
            if m:
                return np.array([float(v) for v in m.groups()]), "bladegps.txt xyz (0.1 m)"
    return None, "none"


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------

def load(path):
    pvt, pos, clk, dop = {}, {}, {}, {}
    sats = []      # (iTOW, svId, elev, azim, cno, prRes, svUsed, quality, smoothed, health, eph)
    raw = []       # (rcvTow, week, svId, pr, cp, do, cno, locktime, prValid, cpValid, halfCyc, clkReset)
    sfr = []       # (last iTOW seen, svId, decoded dict)
    monhw = []     # (iTOW, agcCnt, noisePerMS, jamInd)
    last_itow = 0
    for fr in ubxio.iter_frames_file(path):
        name = ubxio.MSG_NAMES.get((fr[2], fr[3]))
        if name is None:
            continue
        m = ubxio.parse(fr)
        if m is None:
            continue
        if name == "NAV-PVT":
            last_itow = m.iTOW
            pvt[m.iTOW] = m
        elif name == "NAV-POSECEF":
            pos[m.iTOW] = np.array([m.ecefX, m.ecefY, m.ecefZ]) * 0.01
        elif name == "NAV-CLOCK":
            clk[m.iTOW] = (m.clkB, m.clkD)
        elif name == "NAV-DOP":
            dop[m.iTOW] = m
        elif name == "NAV-SAT":
            for i in range(1, m.numSvs + 1):
                if grp(m, "gnssId", i) != 0:
                    continue
                sats.append((m.iTOW, grp(m, "svId", i), grp(m, "elev", i), grp(m, "azim", i),
                             grp(m, "cno", i), grp(m, "prRes", i), grp(m, "svUsed", i),
                             grp(m, "qualityInd", i), grp(m, "smoothed", i),
                             grp(m, "health", i), grp(m, "ephAvail", i)))
        elif name == "RXM-RAWX":
            for i in range(1, m.numMeas + 1):
                if grp(m, "gnssId", i) != 0:
                    continue
                raw.append((m.rcvTow, m.week, grp(m, "svId", i), grp(m, "prMes", i),
                            grp(m, "cpMes", i), grp(m, "doMes", i), grp(m, "cno", i),
                            grp(m, "locktime", i), grp(m, "prValid", i), grp(m, "cpValid", i),
                            grp(m, "halfCyc", i), m.clkReset))
        elif name == "RXM-SFRBX":
            if m.gnssId == 0:
                d = sfrbx_words(m)
                if d is not None:
                    sfr.append((last_itow, m.svId, decode_subframe(d)))
        elif name == "MON-HW":
            monhw.append((last_itow, m.agcCnt, m.noisePerMS, m.jamInd))
    return pvt, pos, clk, dop, sats, raw, sfr, monhw


def cmc_segments(raw):
    """Code-minus-carrier and Doppler consistency per continuous lock segment."""
    by_sv = defaultdict(list)
    for r in raw:
        by_sv[r[2]].append(r)
    rows = []
    series = {}
    for sv, rr in sorted(by_sv.items()):
        rr.sort(key=lambda r: r[0])
        segs, cur = [], []
        for r in rr:
            ok = r[8] and r[9] and r[10] and math.isfinite(r[4]) and r[4] != 0.0
            if cur:
                p = cur[-1]
                if (not ok or r[0] - p[0] > 1.5 or r[7] < p[7] or r[11]):
                    segs.append(cur)
                    cur = []
            if ok:
                cur.append(r)
        if cur:
            segs.append(cur)
        for seg in segs:
            if len(seg) < 60:
                continue
            t = np.array([r[0] for r in seg])
            pr = np.array([r[3] for r in seg])
            cp = np.array([r[4] for r in seg]) * gm.LAMBDA_L1
            do = np.array([r[5] for r in seg])
            # u-blox carrier phase sign: pick the one that follows the code
            c1, c2 = pr - cp, pr + cp
            cmc = c1 if np.std(c1 - c1.mean()) < np.std(c2 - c2.mean()) else c2
            # Split at receiver clock jumps (ms jumps affect code and carrier
            # differently on some firmware): remove steps > 10 m
            dc = np.diff(cmc)
            jumps = np.where(np.abs(dc) > 10.0)[0]
            for j in jumps:
                cmc[j + 1:] -= dc[j]
            tt = t - t[0]
            slope, icpt = np.polyfit(tt, cmc, 1)
            resid = cmc - (slope * tt + icpt)
            # Doppler vs pseudorange rate (both contain the receiver clock drift)
            dt = np.diff(t)
            prr = np.diff(pr) / dt
            dor = -0.5 * (do[1:] + do[:-1]) * gm.LAMBDA_L1
            good = np.abs(prr - dor) < 50.0
            dd = (prr - dor)[good]
            dd2 = (prr + dor)[good]
            if len(dd2) and np.std(dd2) < np.std(dd):
                dd = dd2
            rows.append(dict(sv=sv, t_start=t[0], duration=t[-1] - t[0], n=len(seg),
                             cmc_slope_mm_s=slope * 1000.0, cmc_rms_m=float(np.std(resid)),
                             cmc_jumps=len(jumps),
                             dop_minus_prr_mean_m_s=float(np.mean(dd)) if len(dd) else float("nan"),
                             dop_minus_prr_std_m_s=float(np.std(dd)) if len(dd) else float("nan")))
            series.setdefault(sv, []).append((t, cmc - cmc[0]))
    return rows, series


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ubx")
    ap.add_argument("--ref-llh", help="lat,lon,h (deg, deg, m ellipsoidal)")
    ap.add_argument("--ref-ecef", help="X,Y,Z (m)")
    ap.add_argument("--nav", help="RINEX nav file for the Klobuchar prediction "
                                  "(default: parameters decoded from SFRBX)")
    ap.add_argument("--skip", type=float, default=0.0,
                    help="Ignore the first SEC seconds after the first 3D fix in the statistics")
    ap.add_argument("--out")
    args = ap.parse_args()

    base = args.ubx[:-4] if args.ubx.endswith(".ubx") else args.ubx
    outdir = args.out or base + "_analysis"
    os.makedirs(outdir, exist_ok=True)
    S = []  # Summary lines

    def say(s=""):
        S.append(s)
        print(s)

    pvt, pos, clk, dop, sats, raw, sfr, monhw = load(args.ubx)
    say("Log: %s" % args.ubx)
    say("Epochs: NAV-PVT %d, NAV-POSECEF %d, NAV-SAT %d sat-epochs, RXM-RAWX %d meas, "
        "RXM-SFRBX %d subframes" % (len(pvt), len(pos), len(sats), len(raw), len(sfr)))

    ref, ref_src = find_reference(args, base)
    if ref is None:
        say("No reference position: give --ref-llh or --ref-ecef.")
        return 1
    rlat, rlon, rh = gm.ecef2llh(ref)
    R = gm.enu_matrix(rlat, rlon)
    say("Reference (%s): ECEF %.3f %.3f %.3f, lat %.8f lon %.8f h %.3f m"
        % (ref_src, ref[0], ref[1], ref[2], rlat / D2R, rlon / D2R, rh))

    # ---- Iono parameters: SFRBX page 18 first, then RINEX
    iono = None
    iono_src = "none"
    page18 = [(it, sv, d) for it, sv, d in sfr if "alpha" in d]
    if page18:
        it, sv, d = page18[0]
        iono = (d["alpha"], d["beta"])
        iono_src = "SFRBX page 18 (first decoded at iTOW %.0f from PRN %d)" % (it / 1000.0, sv)
    if args.nav:
        hdr = gm.read_rinex_iono(args.nav)
        if hdr and iono is None:
            iono, iono_src = hdr, "RINEX header %s" % args.nav
        if hdr and page18:
            d = page18[0][2]
            say("Page 18 vs RINEX: alpha %s vs %s" % (
                ["%.3e" % v for v in d["alpha"]], ["%.3e" % v for v in hdr[0]]))
            say("                  beta  %s vs %s" % (
                ["%.3e" % v for v in d["beta"]], ["%.3e" % v for v in hdr[1]]))
    say("Klobuchar parameters for prediction: %s" % iono_src)

    # ---- Per-epoch table
    sat_by_t = defaultdict(list)
    for s in sats:
        sat_by_t[s[0]].append(s)
    epochs = sorted(pvt)
    first3d = next((t for t in epochs if pvt[t].fixType == 3 and pvt[t].gnssFixOk), None)
    if first3d is None:
        say("No 3D fix in the log.")
    rows = []
    for t in epochs:
        p = pvt[t]
        row = dict(iTOW=t / 1000.0, fixType=p.fixType, fixOk=p.gnssFixOk, numSV=p.numSV,
                   lat=p.lat, lon=p.lon, height=p.height / 1000.0, hMSL=p.hMSL / 1000.0,
                   hAcc=p.hAcc / 1000.0, vAcc=p.vAcc / 1000.0,
                   velN=p.velN / 1000.0, velE=p.velE / 1000.0, velD=p.velD / 1000.0)
        row["t_fix"] = (t - first3d) / 1000.0 if first3d is not None else float("nan")
        if t in pos:
            enu = R @ (pos[t] - ref)
            row.update(dE=enu[0], dN=enu[1], dU=enu[2])
        if t in clk:
            row.update(clkB_ns=clk[t][0], clkD_ns_s=clk[t][1])
        if t in dop:
            row.update(pDOP=dop[t].pDOP, vDOP=dop[t].vDOP, hDOP=dop[t].hDOP)
        used = [s for s in sat_by_t.get(t, []) if s[6] and s[2] > -90]
        row["nUsed"] = len(used)
        if len(used) >= 4:
            az = np.array([s[3] for s in used]) * D2R
            el = np.array([s[2] for s in used]) * D2R
            trop = np.array([-gm.tropo_saastamoinen(rlat, rh, e) for e in el])
            row["pred_dU_tropo"] = gm.dup_from_range_error(az, el, trop)[2]
            if iono is not None:
                tow = (t / 1000.0) % 604800.0
                ion = np.array([gm.klobuchar(iono[0], iono[1], rlat, rlon, a, e, tow)
                                for a, e in zip(az, el)])
                row["pred_dU_iono"] = gm.dup_from_range_error(az, el, ion)[2]
            row["minElevUsed"] = float(np.min(el) / D2R)
        rows.append(row)

    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(os.path.join(outdir, "pvt.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(outdir, "sat.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["iTOW", "svId", "elev", "azim", "cno", "prRes", "svUsed", "qualityInd",
                    "smoothed", "health", "ephAvail"])
        for s in sats:
            w.writerow([s[0] / 1000.0] + list(s[1:]))
    with open(os.path.join(outdir, "rawx.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rcvTow", "week", "svId", "prMes", "cpMes", "doMes", "cno", "locktime",
                    "prValid", "cpValid", "halfCyc", "clkReset"])
        w.writerows(raw)

    # ---- Position statistics
    sel = [r for r in rows if r["fixType"] == 3 and r["fixOk"] and "dU" in r
           and r["t_fix"] >= args.skip]
    say()
    if sel:
        def stat(k):
            v = np.array([r[k] for r in sel if k in r and math.isfinite(r[k])])
            return (v.mean(), v.std(), v.min(), v.max()) if len(v) else (np.nan,) * 4
        dur = sel[-1]["t_fix"] - sel[0]["t_fix"]
        say("3D fix epochs used: %d over %.0f s (skip %.0f s after first fix)"
            % (len(sel), dur, args.skip))
        for k, label in (("dE", "East"), ("dN", "North"), ("dU", "Up (ECEF->ENU)")):
            say("  %-16s mean %8.2f  std %6.2f  min %8.2f  max %8.2f m" % ((label,) + stat(k)))
        hgt = np.array([r["height"] for r in sel])
        hmsl = np.array([r["hMSL"] for r in sel])
        say("  NAV-PVT height - ref h  mean %8.2f m (hMSL - ref h %8.2f m, receiver geoid N = %.2f m)"
            % ((hgt - rh).mean(), (hmsl - rh).mean(), (hgt - hmsl).mean()))
        # Linear drift
        tt = np.array([r["t_fix"] for r in sel])
        if dur > 60:
            if dur < 1800:
                say("  (drift over less than 30 min mostly shows filter convergence)")
            for k in ("dE", "dN", "dU"):
                v = np.array([r[k] for r in sel])
                say("  drift %-2s %8.2f m/h" % (k, np.polyfit(tt, v, 1)[0] * 3600.0))
        say("  velocity N/E/D mean %.3f %.3f %.3f m/s, speed rms %.3f m/s" % (
            stat("velN")[0], stat("velE")[0], stat("velD")[0],
            math.sqrt(np.mean([r["velN"] ** 2 + r["velE"] ** 2 + r["velD"] ** 2 for r in sel]))))
        say("  vDOP mean %.2f, used SVs mean %.1f, min elevation used %.1f deg"
            % (stat("vDOP")[0], stat("nUsed")[0], stat("minElevUsed")[2]))
        say("  Predicted dU, unmodeled tropo (receiver over-corrects): mean %.2f m"
            % stat("pred_dU_tropo")[0])
        if iono is not None:
            say("  Predicted dU, Klobuchar not removed by receiver:        mean %.2f m"
                % stat("pred_dU_iono")[0])
            pairs = [(r["dU"], r["pred_dU_tropo"], r["pred_dU_iono"]) for r in sel
                     if "pred_dU_tropo" in r and "pred_dU_iono" in r]
            if len(pairs) > 30 and dur >= 1800:
                a = np.array(pairs)
                A = np.column_stack([a[:, 1], a[:, 2], np.ones(len(a))])
                coef, *_ = np.linalg.lstsq(A, a[:, 0], rcond=None)
                res = a[:, 0] - A @ coef
                say("  Fit dU = %.2f*tropo + %.2f*iono + %.2f  (resid rms %.2f m)"
                    % (coef[0], coef[1], coef[2], res.std()))
        clkd = stat("clkD_ns_s")
        say("  Clock drift mean %.2f ns/s (%.3f ppm)" % (clkd[0], clkd[0] * 1e-3))
        cb = np.array([r["clkB_ns"] for r in sel if "clkB_ns" in r])
        jumps = int(np.sum(np.abs(np.diff(cb) - np.median(np.diff(cb))) > 1e5)) if len(cb) > 2 else 0
        say("  Clock bias jumps > 100 us: %d" % jumps)

    # ---- prRes vs elevation
    used = [s for s in sats if s[6] and (first3d is None or s[0] >= first3d + args.skip * 1000)]
    if used:
        say()
        say("NAV-SAT prRes of used satellites vs elevation (mean, count):")
        el = np.array([s[2] for s in used])
        pr = np.array([s[5] for s in used])
        sm = np.array([s[8] for s in used])
        for lo in range(0, 90, 10):
            m = (el >= lo) & (el < lo + 10)
            if m.any():
                say("  %2d-%2d deg: %6.2f m  (n %5d)" % (lo, lo + 10, pr[m].mean(), m.sum()))
        say("  Carrier-smoothed flag set on %.0f%% of used measurements" % (100.0 * sm.mean()))

    # ---- Code minus carrier
    cmc_rows, cmc_series = cmc_segments(raw)
    if cmc_rows:
        with open(os.path.join(outdir, "cmc.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(cmc_rows[0].keys()))
            w.writeheader()
            w.writerows(cmc_rows)
        say()
        say("Code-minus-carrier per lock segment (>= 60 s):")
        say("  PRN  start   dur[s]  slope[mm/s]  rms[m]  jumps  dopp-prr mean/std [m/s]")
        for c in cmc_rows:
            say("  %3d %7.0f %7.0f %11.2f %8.3f %5d %10.4f %8.4f"
                % (c["sv"], c["t_start"], c["duration"], c["cmc_slope_mm_s"], c["cmc_rms_m"],
                   c["cmc_jumps"], c["dop_minus_prr_mean_m_s"], c["dop_minus_prr_std_m_s"]))
        sl = np.array([c["cmc_slope_mm_s"] for c in cmc_rows])
        dp = np.array([c["dop_minus_prr_mean_m_s"] for c in cmc_rows])
        say("  Common part (same for all SVs: receiver-vs-bladeRF code/carrier clock")
        say("  mismatch, e.g. LO offset): slope median %.2f mm/s = %.3f Hz, Doppler-PRR median %.4f m/s"
            % (np.median(sl), np.median(sl) * 1e-3 / gm.LAMBDA_L1, np.median(dp)))
        say("  Per-SV part (slope - median): rms %.2f mm/s, max |.| %.2f mm/s"
            % (np.std(sl - np.median(sl)), np.abs(sl - np.median(sl)).max()))

    # ---- Subframes
    with open(os.path.join(outdir, "sfrbx.txt"), "w") as f:
        last_iode = {}
        for it, sv, d in sfr:
            if "alpha" in d:
                f.write("%10.0f PRN %2d page18 alpha %s beta %s A0 %.3e A1 %.3e tot %d WNt %d "
                        "dtLS %d WNlsf %d DN %d dtLSF %d\n"
                        % (it / 1000.0, sv, ["%.3e" % v for v in d["alpha"]],
                           ["%.3e" % v for v in d["beta"]], d["A0"], d["A1"], d["tot"],
                           d["wnt"], d["dtls"], d["wnlsf"], d["dn"], d["dtlsf"]))
            if d["sfid"] == 1:
                f.write("%10.0f PRN %2d SF1 TOW %d WN %d IODC %d toc %d health %d URA %d "
                        "af0 %.6e af1 %.3e tgd %.3e\n"
                        % (it / 1000.0, sv, d["tow"], d["wn"], d["iodc"], d["toc"], d["health"],
                           d["ura"], d["af0"], d["af1"], d["tgd"]))
            if d["sfid"] == 2:
                if last_iode.get(sv) != d["iode"]:
                    f.write("%10.0f PRN %2d SF2 IODE %d -> %d toe %d\n"
                            % (it / 1000.0, sv, last_iode.get(sv, -1), d["iode"], d["toe"]))
                    last_iode[sv] = d["iode"]
    if sfr:
        say()
        say("Subframes decoded: %d, page 18 seen %d times, first at iTOW %s"
            % (len(sfr), len(page18), "%.0f" % (page18[0][0] / 1000.0) if page18 else "never"))
        if first3d is not None and page18:
            say("  Page 18 first decoded %.0f s after first 3D fix"
                % ((page18[0][0] - first3d) / 1000.0))
        wns = sorted({d["wn"] for _, _, d in sfr if "wn" in d})
        say("  Transmitted WN (mod 1024): %s" % wns)

    if monhw:
        a = np.array(monhw, dtype=float)
        say()
        say("MON-HW: AGC %.0f..%.0f, noise %.0f..%.0f, jamInd %.0f..%.0f"
            % (a[:, 1].min(), a[:, 1].max(), a[:, 2].min(), a[:, 2].max(),
               a[:, 3].min(), a[:, 3].max()))

    # ---- Plots
    fix = [r for r in rows if r["fixType"] >= 2 and "dU" in r]
    if fix:
        t = np.array([r["t_fix"] for r in fix]) / 60.0
        fig, ax = plt.subplots(3, 1, figsize=(10, 9), sharex=True)
        for k in ("dE", "dN", "dU"):
            ax[0].plot(t, [r[k] for r in fix], label=k)
        ax[0].set_ylabel("Position error [m]")
        ax[0].legend()
        ax[0].grid(True)
        ax[1].plot(t, [r["dU"] for r in fix], label="dU observed")
        ax[1].plot(t, [r.get("pred_dU_tropo", np.nan) for r in fix], label="pred. tropo mismatch")
        if iono is not None:
            ax[1].plot(t, [r.get("pred_dU_iono", np.nan) for r in fix], label="pred. iono not removed")
        if page18 and first3d is not None:
            ax[1].axvline((page18[0][0] - first3d) / 60000.0, color="k", ls="--",
                          label="page 18 decoded")
        ax[1].set_ylabel("Up [m]")
        ax[1].legend()
        ax[1].grid(True)
        ax[2].plot(t, [r["velN"] for r in fix], label="velN")
        ax[2].plot(t, [r["velE"] for r in fix], label="velE")
        ax[2].plot(t, [-r["velD"] for r in fix], label="velU")
        ax[2].set_ylabel("Velocity [m/s]")
        ax[2].set_xlabel("Minutes after first 3D fix")
        ax[2].legend()
        ax[2].grid(True)
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, "position.png"), dpi=110)
        plt.close(fig)
    if used:
        fig, ax = plt.subplots(figsize=(8, 5))
        ax.scatter([s[2] for s in used], [s[5] for s in used], s=2, alpha=0.3)
        ax.set_xlabel("Elevation [deg]")
        ax.set_ylabel("prRes [m]")
        ax.grid(True)
        fig.savefig(os.path.join(outdir, "prres_elev.png"), dpi=110)
        plt.close(fig)
    if cmc_series:
        fig, ax = plt.subplots(figsize=(10, 5))
        for sv, segs in sorted(cmc_series.items()):
            for i, (t, c) in enumerate(segs):
                ax.plot((t - t[0] + (t[0] - raw[0][0])) / 60.0, c,
                        label="PRN %d" % sv if i == 0 else None)
        ax.set_xlabel("Minutes from log start")
        ax.set_ylabel("Code minus carrier (start removed) [m]")
        ax.legend(fontsize=7, ncol=4)
        ax.grid(True)
        fig.savefig(os.path.join(outdir, "cmc.png"), dpi=110)
        plt.close(fig)

    with open(os.path.join(outdir, "summary.txt"), "w") as f:
        f.write("\n".join(S) + "\n")
    print("\nOutputs in %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
