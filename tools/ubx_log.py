#!/usr/bin/env python3
"""
ubx_log.py - Record the raw UBX stream of the receiver for one test run,
optionally running bladeGPS at the same time.

Files written (TS = UTC start time YYYYmmdd_HHMMSS):
  logs/TS_LABEL.ubx          raw byte stream from the receiver (UBX + NMEA)
  logs/TS_LABEL.cfg.txt      run description: command line, git commit,
                             bladeRF info, polled receiver configuration,
                             and a summary written at the end of the run
  logs/TS_LABEL.bladegps.txt bladeGPS stdout/stderr (with --bladegps only)

In the --bladegps arguments, "{now}" is replaced by the current UTC time in
the bladeGPS -t format (YYYY/MM/DD,hh:mm:ss).

Examples:
  python tools/ubx_log.py --label sky_check --duration 60
  python tools/ubx_log.py --label baseline --duration 3600 \\
      --bladegps "-e brdc3400.26n -l 35.274,137.014,100 -t {now} -d 3700"

The run stops after --duration seconds, when bladeGPS exits, or on Ctrl-C.
bladeGPS is stopped by sending 'q' to its stdin.
"""

import argparse
import os
import shlex
import subprocess
import sys
import time
from collections import Counter

import ubxio
import ubx_config

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FIX_TYPE = {0: "no fix", 1: "DR", 2: "2D", 3: "3D", 4: "GNSS+DR", 5: "time"}


def run_text(cmd, timeout=30):
    try:
        r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                           timeout=timeout)
        return (r.stdout + r.stderr).rstrip()
    except Exception as e:  # Missing tool, timeout...
        return "(%s failed: %s)" % (" ".join(cmd), e)


def git_info():
    commit = run_text(["git", "rev-parse", "HEAD"])
    status = run_text(["git", "status", "--porcelain", "--untracked-files=no"])
    return commit + (" (modified: %s)" % status.replace("\n", "; ") if status else " (clean)")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=ubxio.DEFAULT_PORT)
    ap.add_argument("--baud", type=int, default=ubxio.DEFAULT_BAUD)
    ap.add_argument("--label", required=True)
    ap.add_argument("--duration", type=float, default=0.0,
                    help="Seconds to record (0 = until bladeGPS exits or Ctrl-C)")
    ap.add_argument("--logdir", default=os.path.join(REPO, "logs"))
    ap.add_argument("--bladegps", help="Arguments for ./bladegps (quoted)")
    ap.add_argument("--note", default="", help="Free text stored in the cfg file")
    ap.add_argument("--no-poll", action="store_true",
                    help="Do not poll the receiver configuration")
    args = ap.parse_args()

    if args.duration <= 0 and not args.bladegps:
        print("Give --duration or --bladegps (or both).")
        return 1

    os.makedirs(args.logdir, exist_ok=True)
    t0 = time.time()
    ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime(t0))
    base = os.path.join(args.logdir, "%s_%s" % (ts, args.label))

    bg_args = None
    if args.bladegps:
        now = time.strftime("%Y/%m/%d,%H:%M:%S", time.gmtime())
        bg_args = shlex.split(args.bladegps.replace("{now}", now))

    # Run description
    cfg = []
    cfg.append("Label: %s" % args.label)
    cfg.append("Start: %s UTC" % time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t0)))
    cfg.append("Note: %s" % args.note)
    cfg.append("Logger command: %s" % " ".join(shlex.quote(a) for a in sys.argv))
    cfg.append("bladeGPS command: %s" % (
        "./bladegps " + " ".join(shlex.quote(a) for a in bg_args) if bg_args else "(not run by logger)"))
    cfg.append("Git: %s" % git_info())
    if bg_args:
        cfg.append("")
        cfg.append("bladeRF")
        cfg.append("-------")
        cfg.append(run_text(["bladeRF-cli", "-e", "version", "-e", "info"]))
    if not args.no_poll:
        rx = ubxio.Receiver(args.port, args.baud)
        try:
            results = ubx_config.poll_config(rx)
        finally:
            rx.close()
        cfg.append("")
        cfg.append("Receiver configuration")
        cfg.append("----------------------")
        cfg += ubx_config.report(results)
    with open(base + ".cfg.txt", "w") as f:
        f.write("\n".join(cfg) + "\n")

    ser = ubxio.open_port(args.port, args.baud)
    ser.reset_input_buffer()
    out = open(base + ".ubx", "wb")
    proc = None
    bg_out = None
    if bg_args:
        bg_out = open(base + ".bladegps.txt", "wb")
        proc = subprocess.Popen(["./bladegps"] + bg_args, cwd=REPO,
                                stdin=subprocess.PIPE, stdout=bg_out,
                                stderr=subprocess.STDOUT)
    print("Logging to %s.ubx" % base)

    sp = ubxio.FrameSplitter()
    counts = Counter()
    nbytes = 0
    last_pvt = None
    t_status = time.time()
    t_flush = time.time()
    reason = "duration reached"
    try:
        while True:
            data = ser.read(8192)
            if data:
                out.write(data)
                nbytes += len(data)
                for fr in sp.feed(data):
                    name = ubxio.MSG_NAMES.get((fr[2], fr[3]), "%02X-%02X" % (fr[2], fr[3]))
                    counts[name] += 1
                    if name == "NAV-PVT":
                        last_pvt = ubxio.parse(fr)
            now = time.time()
            if now - t_flush > 1.0:
                out.flush()
                t_flush = now
            if now - t_status > 10.0:
                t_status = now
                if last_pvt is not None:
                    p = last_pvt
                    print("%6.0f s  %s  nSV %2d  lat %.7f lon %.7f h %.2f m hMSL %.2f m  hAcc %.1f vAcc %.1f"
                          % (now - t0, FIX_TYPE.get(p.fixType, "?"), p.numSV, p.lat, p.lon,
                             p.height / 1000.0, p.hMSL / 1000.0, p.hAcc / 1000.0, p.vAcc / 1000.0))
                else:
                    print("%6.0f s  no NAV-PVT yet, %d bytes" % (now - t0, nbytes))
            if args.duration > 0 and now - t0 >= args.duration:
                break
            if proc is not None and proc.poll() is not None:
                reason = "bladeGPS exited (code %d)" % proc.returncode
                break
    except KeyboardInterrupt:
        reason = "Ctrl-C"
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.write(b"q")
                proc.stdin.flush()
                proc.wait(timeout=15)
            except Exception:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        out.close()
        ser.close()
        if bg_out:
            bg_out.close()

    t1 = time.time()
    summary = ["", "End of run", "----------",
               "End: %s UTC (%.0f s), reason: %s" % (
                   time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t1)), t1 - t0, reason),
               "Bytes: %d" % nbytes]
    if proc is not None:
        summary.append("bladeGPS exit code: %s" % proc.returncode)
    summary.append("UBX messages: " + ", ".join("%s %d" % kv for kv in sorted(counts.items())))
    missing = [m for m in ubxio.LOG_MESSAGES if counts[m] == 0]
    if missing:
        summary.append("MISSING: " + ", ".join(missing))
    with open(base + ".cfg.txt", "a") as f:
        f.write("\n".join(summary) + "\n")
    print("\n".join(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
