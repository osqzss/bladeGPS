# Receiver logging and analysis tools

Python tools used to measure the position error of a u-blox M8 receiver
tracking the bladeGPS signal. They need pyubx2, pyserial, numpy and
matplotlib (installed in `tools/venv`).

    source tools/venv/bin/activate

| Script | Purpose |
|--------|---------|
| `ubx_config.py` | Poll (read-only), back up, restore and change the receiver configuration. `enable` turns on the logging messages at 1 Hz on USB, `coldstart` clears the navigation data in BBR. Changes are RAM only. |
| `ubx_log.py` | Record the raw stream to `logs/<UTC>_<label>.ubx` with a `.cfg.txt` run description (command lines, git commit, bladeRF info, receiver configuration). Can start bladeGPS itself (`--bladegps "ARGS"`, `{now}` = current UTC). |
| `analyze.py` | Offline analysis: ENU error vs. the commanded position, drift, prRes vs. elevation, predicted tropo/iono height signatures, code-minus-carrier per satellite, decoded subframes (page 18 iono/UTC, WN, IODE). Writes CSV files, plots and `summary.txt`. |
| `ubxio.py`, `gnssmodels.py` | Shared helpers (UBX framing and polling; Saastamoinen, Klobuchar, coordinate conversions). |

The M8 (protocol 18) does not support CFG-VALGET, so `ubxsave`/`ubxload` from
pygnssutils cannot be used with it; use `ubx_config.py backup` / `restore`.

Typical run:

    python tools/ubx_config.py backup -o logs/receiver_backup.ubx
    python tools/ubx_config.py enable
    python tools/ubx_config.py coldstart
    python tools/ubx_log.py --label baseline --duration 3600 \
        --bladegps "-e brdcDDD0.YYn -l 35.274,137.014,100 -t {now} -d 3700"
    python tools/analyze.py logs/<UTC>_baseline.ubx --nav brdcDDD0.YYn --skip 900
