#!/usr/bin/env python3
"""
ubx_config.py - Inspect, back up and change the configuration of a u-blox M8
receiver (tested with NEO-M8T) for the bladeGPS position bias investigation.

The M8 does not support CFG-VALGET, so ubxsave/ubxload cannot be used. This
tool uses the classic CFG poll messages instead.

Commands:
  poll     [-o FILE]  Poll the configuration and print a text report
                      (read-only). Ends with a summary of the settings that
                      matter for the investigation.
  backup   -o FILE    Save the polled configuration (including the CFG-MSG
                      rates of every known message) as raw UBX frames.
                      Read-only.
  restore  FILE       Send the frames of a backup file back to the receiver
                      (RAM configuration only).
  enable              Output the logging messages (NAV-PVT, NAV-SAT,
                      NAV-CLOCK, NAV-POSECEF, NAV-TIMEGPS, NAV-DOP, RXM-RAWX,
                      RXM-SFRBX, MON-HW) at 1 Hz on USB. The rates of the
                      other ports are kept. RAM configuration only.
  coldstart           Clear the navigation data in battery-backed RAM
                      (ephemeris, almanac, Klobuchar, position, clock, UTC)
                      and restart the GNSS part. The configuration is kept.

Nothing is ever saved to BBR or flash (no CFG-CFG), so a power cycle without
battery restores the saved configuration.

Usage:
  source tools/venv/bin/activate
  python tools/ubx_config.py poll -o logs/receiver_config.txt
"""

import argparse
import struct
import sys
import time

from pyubx2 import UBX_MSGIDS

import ubxio

# Configuration polls: (label, class, id, payload)
CONFIG_POLLS = [
    ("MON-VER", 0x0A, 0x04, b""),
    ("CFG-PRT port 0 (I2C)", 0x06, 0x00, b"\x00"),
    ("CFG-PRT port 1 (UART1)", 0x06, 0x00, b"\x01"),
    ("CFG-PRT port 3 (USB)", 0x06, 0x00, b"\x03"),
    ("CFG-PRT port 4 (SPI)", 0x06, 0x00, b"\x04"),
    ("CFG-RATE", 0x06, 0x08, b""),
    ("CFG-NAV5", 0x06, 0x24, b""),
    ("CFG-NAVX5", 0x06, 0x23, b""),
    ("CFG-TMODE2", 0x06, 0x3D, b""),
    ("CFG-TP5 TIMEPULSE", 0x06, 0x31, b"\x00"),
    ("CFG-TP5 TIMEPULSE2", 0x06, 0x31, b"\x01"),
    ("CFG-GNSS", 0x06, 0x3E, b""),
    ("CFG-SBAS", 0x06, 0x16, b""),
    ("CFG-ITFM", 0x06, 0x39, b""),
    ("CFG-NMEA", 0x06, 0x17, b""),
    ("CFG-ANT", 0x06, 0x13, b""),
    ("CFG-RXM", 0x06, 0x11, b""),
    ("CFG-PM2", 0x06, 0x3B, b""),
    ("CFG-INF UBX", 0x06, 0x02, b"\x00"),
    ("CFG-INF NMEA", 0x06, 0x02, b"\x01"),
    ("CFG-USB", 0x06, 0x1B, b""),
]

# Message classes whose output rates are saved by "backup".
MSG_CLASSES = (0x01, 0x02, 0x0A, 0x0D, 0x10, 0x21, 0x27, 0x28, 0xF0, 0xF1)

FIX_MODE = {1: "2D only", 2: "3D only", 3: "auto 2D/3D"}
DYN_MODEL = {0: "portable", 2: "stationary", 3: "pedestrian", 4: "automotive",
             5: "sea", 6: "airborne <1g", 7: "airborne <2g", 8: "airborne <4g",
             9: "wrist", 10: "bike"}
TMODE = {0: "disabled", 1: "survey-in", 2: "fixed position"}
GNSS_NAME = {0: "GPS", 1: "SBAS", 2: "Galileo", 3: "BeiDou", 4: "IMES",
             5: "QZSS", 6: "GLONASS"}


def raw_frame(cls, mid, payload=b""):
    body = bytes((cls, mid)) + struct.pack("<H", len(payload)) + payload
    return b"\xb5\x62" + body + ubxio.ubx_checksum(body)


def poll_config(rx):
    """Poll CONFIG_POLLS; returns a list of (label, raw frame or None)."""
    out = []
    for label, cls, mid, pl in CONFIG_POLLS:
        out.append((label, rx.poll(raw_frame(cls, mid, pl), timeout=1.5)))
    return out


def summarize(results):
    """Return text lines with the settings that matter for the investigation."""
    lines = []
    d = {label: fr for label, fr in results}

    fr = d.get("MON-VER")
    if fr:
        pl = fr[6:-2]
        sw = pl[0:30].split(b"\0")[0].decode("ascii", "replace")
        hw = pl[30:40].split(b"\0")[0].decode("ascii", "replace")
        ext = [pl[i:i + 30].split(b"\0")[0].decode("ascii", "replace")
               for i in range(40, len(pl), 30)]
        lines.append("Firmware: %s, hardware %s" % (sw, hw))
        for e in ext:
            lines.append("  %s" % e)

    fr = d.get("CFG-RATE")
    if fr:
        meas, nav, tref = struct.unpack("<HHH", fr[6:12])
        lines.append("Measurement rate: %d ms, navRate %d, timeRef %d (%s)"
                     % (meas, nav, tref, {0: "UTC", 1: "GPS"}.get(tref, "other")))

    fr = d.get("CFG-NAV5")
    if fr:
        pl = fr[6:-2]
        mask, dyn, fixmode = struct.unpack("<HBB", pl[0:4])
        fixedalt = struct.unpack("<i", pl[4:8])[0] * 0.01
        minelev = struct.unpack("<b", pl[12:13])[0]
        pdop, tdop, pacc, tacc = struct.unpack("<HHHH", pl[14:22])
        staticth, dgnsto, cnothrs, cnothr = struct.unpack("<BBBB", pl[22:26])
        lines.append("NAV5: dynModel %d (%s), fixMode %d (%s), fixedAlt %.2f m"
                     % (dyn, DYN_MODEL.get(dyn, "?"), fixmode,
                        FIX_MODE.get(fixmode, "?"), fixedalt))
        lines.append("NAV5: minElev %d deg, staticHoldThresh %d cm/s, "
                     "cnoThresh %d dBHz for %d SVs, pAcc %d m, pDop %.1f"
                     % (minelev, staticth, cnothr, cnothrs, pacc, pdop * 0.1))

    fr = d.get("CFG-NAVX5")
    if fr:
        pl = fr[6:-2]
        version = struct.unpack("<H", pl[0:2])[0]
        minsvs, maxsvs, mincno = pl[10], pl[11], pl[12]
        inifix3d = pl[14]
        ackaid = pl[17]
        ppp = pl[26]
        aop = pl[27]
        lines.append("NAVX5 (v%d): minSVs %d, maxSVs %d, minCNO %d dBHz, iniFix3D %d, "
                     "ackAiding %d, usePPP %d, useAOP %d"
                     % (version, minsvs, maxsvs, mincno, inifix3d, ackaid, ppp, aop))

    fr = d.get("CFG-TMODE2")
    if fr:
        pl = fr[6:-2]
        mode = pl[0]
        flags = struct.unpack("<H", pl[2:4])[0]
        a, b, c = struct.unpack("<iii", pl[4:16])
        fixacc, svindur, svinacc = struct.unpack("<III", pl[16:28])
        if flags & 1:
            pos = "lat %.7f lon %.7f alt %.2f m" % (a * 1e-7, b * 1e-7, c * 0.01)
        else:
            pos = "ECEF %.2f %.2f %.2f m" % (a * 0.01, b * 0.01, c * 0.01)
        lines.append("TMODE2: mode %d (%s), %s, fixedPosAcc %.1f m, "
                     "svinMinDur %d s, svinAccLimit %.1f m"
                     % (mode, TMODE.get(mode, "?"), pos, fixacc * 1e-3, svindur,
                        svinacc * 1e-3))

    fr = d.get("CFG-GNSS")
    if fr:
        pl = fr[6:-2]
        nblk = pl[3]
        en = []
        for i in range(nblk):
            blk = pl[4 + 8 * i:12 + 8 * i]
            if blk[4] & 1:
                en.append("%s(%d-%d ch)" % (GNSS_NAME.get(blk[0], str(blk[0])),
                                            blk[1], blk[2]))
        lines.append("GNSS enabled: %s" % ", ".join(en))

    fr = d.get("CFG-SBAS")
    if fr:
        pl = fr[6:-2]
        lines.append("SBAS: mode 0x%02x (enabled %d, test %d), usage 0x%02x "
                     "(range %d, diffCorr %d, integrity %d)"
                     % (pl[0], pl[0] & 1, (pl[0] >> 1) & 1, pl[1], pl[1] & 1,
                        (pl[1] >> 1) & 1, (pl[1] >> 2) & 1))

    fr = d.get("CFG-ITFM")
    if fr:
        conf = struct.unpack("<I", fr[6:10])[0]
        lines.append("ITFM: jamming detection %s" % ("on" if conf >> 31 else "off"))

    # Warnings
    warn = []
    if d.get("CFG-TMODE2") and d["CFG-TMODE2"][6] != 0:
        warn.append("TMODE2 is not disabled: the reported position is a "
                    "survey-in mean or a fixed position.")
    if d.get("CFG-NAV5"):
        fixmode = d["CFG-NAV5"][9]
        if fixmode == 1:
            warn.append("NAV5 fixMode is 2D only: height is held at fixedAlt.")
    if d.get("CFG-SBAS") and d["CFG-SBAS"][6] & 1:
        warn.append("SBAS is enabled (no effect unless real SBAS signals are "
                    "received).")
    lines.append("")
    if warn:
        lines.append("WARNINGS:")
        lines += ["  " + w for w in warn]
    else:
        lines.append("No configuration warnings.")
    return lines


def report(results):
    lines = []
    for label, fr in results:
        if fr is None:
            lines.append("%-22s: no response (not supported or NAK)" % label)
            continue
        msg = ubxio.parse(fr)
        lines.append("%-22s: %s" % (label, msg if msg is not None else fr.hex()))
        lines.append("%-22s  raw %s" % ("", fr.hex()))
    lines.append("")
    lines.append("Summary")
    lines.append("-------")
    lines += summarize(results)
    return lines


def cmd_poll(args):
    rx = ubxio.Receiver(args.port, args.baud)
    try:
        lines = ["Polled %s from %s" % (time.strftime("%Y-%m-%d %H:%M:%S UTC",
                                                       time.gmtime()), args.port)]
        lines += report(poll_config(rx))
    finally:
        rx.close()
    text = "\n".join(lines) + "\n"
    if args.output:
        with open(args.output, "w") as f:
            f.write(text)
        print("Saved %s" % args.output)
    print(text)


def cmd_backup(args):
    rx = ubxio.Receiver(args.port, args.baud)
    frames = []
    try:
        for label, fr in poll_config(rx):
            if fr is not None and fr[2] == 0x06:  # CFG only, not MON-VER
                frames.append(fr)
        n_msg = 0
        for key in sorted(UBX_MSGIDS):
            if len(key) == 2 and key[0] in MSG_CLASSES:
                fr = rx.poll(raw_frame(0x06, 0x01, bytes(key)), timeout=0.5, retries=0)
                if fr is not None:
                    frames.append(fr)
                    n_msg += 1
    finally:
        rx.close()
    with open(args.output, "wb") as f:
        for fr in frames:
            f.write(fr)
    print("Saved %d CFG frames (%d CFG-MSG rates) to %s"
          % (len(frames), n_msg, args.output))


def cmd_restore(args):
    frames = [fr for fr in ubxio.iter_frames_file(args.file) if fr[2] == 0x06]
    rx = ubxio.Receiver(args.port, args.baud)
    nak = 0
    try:
        for fr in frames:
            ok = rx.send_cfg(fr)
            if not ok:
                nak += 1
                print("Not acknowledged: %s" % (ubxio.parse(fr) or fr.hex()))
    finally:
        rx.close()
    print("Sent %d CFG frames, %d not acknowledged" % (len(frames), nak))
    return 1 if nak else 0


def cmd_enable(args):
    rx = ubxio.Receiver(args.port, args.baud)
    fail = 0
    try:
        for name in ubxio.LOG_MESSAGES:
            cls, mid = ubxio.MSG_IDS[name]
            cur = rx.poll(raw_frame(0x06, 0x01, bytes((cls, mid))))
            if cur is None or len(cur) != 6 + 8 + 2:
                print("%-12s: cannot read current rates" % name)
                fail += 1
                continue
            rates = bytearray(cur[8:14])  # DDC, UART1, UART2, USB, SPI, reserved
            rates[3] = args.rate
            ok = rx.send_cfg(raw_frame(0x06, 0x01, bytes((cls, mid)) + bytes(rates)))
            print("%-12s: USB rate %d %s" % (name, args.rate, "ACK" if ok else "FAILED"))
            if not ok:
                fail += 1
        cur = rx.poll(raw_frame(0x06, 0x08))
        if cur is not None:
            meas, nav, tref = struct.unpack("<HHH", cur[6:12])
            if meas != 1000 or nav != 1:
                ok = rx.send_cfg(raw_frame(0x06, 0x08, struct.pack("<HHH", 1000, 1, tref)))
                print("CFG-RATE    : %d ms/%d -> 1000 ms/1 %s"
                      % (meas, nav, "ACK" if ok else "FAILED"))
            else:
                print("CFG-RATE    : already 1000 ms, navRate 1")
    finally:
        rx.close()
    return 1 if fail else 0


def cmd_coldstart(args):
    rx = ubxio.Receiver(args.port, args.baud)
    try:
        # navBbrMask 0xFFFF = cold start, resetMode 2 = controlled GNSS reset
        rx.ser.write(raw_frame(0x06, 0x04, struct.pack("<HBB", 0xFFFF, 0x02, 0)))
        rx.ser.flush()
        time.sleep(0.5)
    finally:
        rx.close()
    print("Cold start sent (navigation data cleared, configuration kept).")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=ubxio.DEFAULT_PORT)
    ap.add_argument("--baud", type=int, default=ubxio.DEFAULT_BAUD)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("poll")
    p.add_argument("-o", "--output")
    p = sub.add_parser("backup")
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("restore")
    p.add_argument("file")
    p = sub.add_parser("enable")
    p.add_argument("--rate", type=int, default=1, help="Output rate per epoch (0 = off)")
    sub.add_parser("coldstart")
    args = ap.parse_args()
    return {"poll": cmd_poll, "backup": cmd_backup, "restore": cmd_restore,
            "enable": cmd_enable, "coldstart": cmd_coldstart}[args.cmd](args) or 0


if __name__ == "__main__":
    sys.exit(main())
