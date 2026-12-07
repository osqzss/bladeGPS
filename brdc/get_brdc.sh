#!/usr/bin/env bash
#
# get_brdc.sh - Download the latest daily GPS broadcast ephemeris
#               (RINEX 2 navigation file, brdcDDD0.YYn) from the ESA GSSC
#               FTP server, for use with bladeGPS.
#
# Usage:
#   ./get_brdc.sh [-d DIR] [-n MAXDAYS] [-k]
#
#   -d DIR      Output directory (default: current directory)
#   -n MAXDAYS  How many days back to search (default: 3)
#   -k          Keep the .gz file after decompression
#
# The script starts from today's date (UTC) and goes back one day at a time
# until a file is found. Today's daily file is usually not available until
# the day is over, so the newest file found is normally yesterday's.
#
# On success it prints the path of the decompressed file and creates a
# symbolic link "brdc_latest.n" pointing to it.

set -euo pipefail

BASE_URL="ftp://gssc.esa.int/gnss/data/daily"
OUTDIR="."
MAXDAYS=3
KEEP_GZ=0

while getopts "d:n:kh" opt; do
    case "$opt" in
        d) OUTDIR="$OPTARG" ;;
        n) MAXDAYS="$OPTARG" ;;
        k) KEEP_GZ=1 ;;
        h|*)
            sed -n '2,20p' "$0"
            exit 0
            ;;
    esac
done

command -v curl >/dev/null 2>&1 || { echo "Error: curl not found" >&2; exit 1; }
command -v gzip >/dev/null 2>&1 || { echo "Error: gzip not found" >&2; exit 1; }

mkdir -p "$OUTDIR"
cd "$OUTDIR"

for ((i = 0; i <= MAXDAYS; i++)); do
    YYYY=$(date -u -d "$i days ago" +%Y)
    YY=$(date -u -d "$i days ago" +%y)
    DOY=$(date -u -d "$i days ago" +%j)

    NAME="brdc${DOY}0.${YY}n"
    GZ="${NAME}.gz"
    URL="${BASE_URL}/${YYYY}/brdc/${GZ}"

    if [[ -s "$NAME" ]]; then
        echo "Already present: ${OUTDIR}/${NAME}" >&2
    else
        echo "Trying ${URL} ..." >&2
        TMP="${GZ}.part"
        rm -f "$TMP"
        if curl -s -S -f --connect-timeout 20 --max-time 300 \
                --retry 2 --retry-delay 5 -o "$TMP" "$URL" 2>/dev/null; then
            if ! gzip -t "$TMP" 2>/dev/null; then
                echo "  Downloaded file is corrupt, skipping." >&2
                rm -f "$TMP"
                continue
            fi
            mv "$TMP" "$GZ"
            if [[ $KEEP_GZ -eq 1 ]]; then
                gzip -dc "$GZ" > "$NAME"
            else
                gzip -d -f "$GZ"
            fi
        else
            rm -f "$TMP"
            echo "  Not available." >&2
            continue
        fi
    fi

    ln -sf "$NAME" brdc_latest.n
    echo "Saved: ${OUTDIR}/${NAME} (DOY ${DOY}, ${YYYY})" >&2
    echo "${OUTDIR}/${NAME}"
    exit 0
done

echo "Error: no brdc file found in the last ${MAXDAYS} days." >&2
exit 1
