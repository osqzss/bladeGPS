# get_brdc.sh

Download the latest daily GPS broadcast ephemeris (RINEX 2 navigation file,
`brdcDDD0.YYn`) from the ESA GSSC FTP server, for use with bladeGPS.
Optionally, also download the matching YUMA almanac from the USCG Navigation
Center.

## Requirements

- bash, GNU date, curl, gzip
- Network access to `ftp://gssc.esa.int`
- With `-y`: network access to `https://navcen.uscg.gov`, and grep

## Usage

```bash
chmod +x get_brdc.sh
./get_brdc.sh [-d DIR] [-n MAXDAYS] [-k] [-y]
```

| Option       | Description                                   | Default |
|--------------|-----------------------------------------------|---------|
| `-d DIR`     | Output directory                              | `.`     |
| `-n MAXDAYS` | Number of days to search back from today      | `3`     |
| `-k`         | Keep the `.gz` file after decompression       | off     |
| `-y`         | Also download the matching YUMA almanac       | off     |
| `-h`         | Show help                                     |         |

### Examples

```bash
# Download into the current directory
./get_brdc.sh

# Download into ./rinex, searching up to 5 days back
./get_brdc.sh -d rinex -n 5

# Also download the YUMA almanac for the same day
./get_brdc.sh -d rinex -y
```

## How it works

1. Starts from today's date (UTC) and builds the file name
   `brdcDDD0.YYn.gz` (DDD = day of year, YY = two-digit year).
2. Tries to download
   `ftp://gssc.esa.int/gnss/data/daily/YYYY/brdc/brdcDDD0.YYn.gz`.
3. If the file is not available, goes back one day and tries again,
   up to `MAXDAYS` days.
4. Checks the gzip integrity, decompresses the file, and creates a symbolic
   link `brdc_latest.n` pointing to it.
5. If the file already exists in the output directory, it is not downloaded
   again.
6. With `-y`, downloads the YUMA almanac for the same day from
   `https://navcen.uscg.gov/sites/default/files/gps/almanac/YYYY/Yuma/DDD.alm`
   and saves it as `yumaDDD0YY.alm`, named after the brdc file
   (e.g. `brdc3360.26n` -> `yuma336026.alm`). A symbolic link
   `yuma_latest.alm` points to it. If the almanac for that day is not in the
   archive, up to 7 earlier days are tried and a warning shows which day was
   used. The almanac is not downloaded again if it already exists.

Progress messages go to stderr. Only the path of the resulting brdc file goes
to stdout (also with `-y`), so the output can be used directly in other
commands.

## Exit status

- `0`: file found (downloaded or already present)
- `1`: no file found within `MAXDAYS` days, or a required tool is missing

A missing YUMA almanac (`-y`) is reported as a warning on stderr and does not
change the exit status.

## Notes

- The daily file for a given day is normally published only after that day
  is over, so the newest file found is usually yesterday's. Its ephemerides
  may not fully cover the current time for real-time simulation.
- bladeGPS reads RINEX 2 navigation files only. IGS is moving to RINEX 3
  (`BRDC00IGS_R_YYYYDDD0000_01D_MN.rnx.gz`). If the RINEX 2 `brdc` files stop
  being published, a conversion step or RINEX 3 support in bladeGPS will be
  needed.
