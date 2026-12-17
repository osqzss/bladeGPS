#!/usr/bin/env bash
#
# get_brdc.sh - Download the latest daily GPS broadcast ephemeris
#               (RINEX 2 navigation file, brdcDDD0.YYn) from the ESA GSSC
#               FTP server, for use with bladeGPS.
#
# Usage:
#   ./get_brdc.sh [-d DIR] [-n MAXDAYS] [-k] [-y]
#
#   -d DIR      Output directory (default: current directory)
#   -n MAXDAYS  How many days back to search (default: 3)
#   -k          Keep the .gz file after decompression
#   -y          Also download the matching YUMA almanac from the USCG
#               Navigation Center (saved as yumaDDD0YY.alm)
#
# The script starts from today's date (UTC) and goes back one day at a time
# until a file is found. Today's daily file is usually not available until
# the day is over, so the newest file found is normally yesterday's.
#
# On success it prints the path of the decompressed file and creates a
# symbolic link "brdc_latest.n" pointing to it. With -y, the almanac for the
# same day is saved as yumaDDD0YY.alm (e.g. brdc3360.26n -> yuma336026.alm)
# and a symbolic link "yuma_latest.alm" is created. If the almanac for that
# day is not in the archive, earlier days are tried (up to ALM_MAXDAYS).
# A missing almanac is reported as a warning and does not change the exit
# status.
#
# HELP_END

set -euo pipefail

BASE_URL="ftp://gssc.esa.int/gnss/data/daily"
ALM_BASE_URL="https://navcen.uscg.gov/sites/default/files/gps/almanac"
OUTDIR="."
MAXDAYS=3
KEEP_GZ=0
GET_YUMA=0
ALM_MAXDAYS=7

usage() {
    sed -n '3,/^# HELP_END/p' "$0" | sed -e '/^# HELP_END/d' -e 's/^# \{0,1\}//'
}

while getopts "d:n:kyh" opt; do
    case "$opt" in
        d) OUTDIR="$OPTARG" ;;
        n) MAXDAYS="$OPTARG" ;;
        k) KEEP_GZ=1 ;;
        y) GET_YUMA=1 ;;
        h) usage; exit 0 ;;
        *) usage >&2; exit 1 ;;
    esac
done

if ! [[ "$MAXDAYS" =~ ^[0-9]+$ ]]; then
    echo "Error: MAXDAYS must be a non-negative integer" >&2
    exit 1
fi

command -v curl >/dev/null 2>&1 || { echo "Error: curl not found" >&2; exit 1; }
command -v gzip >/dev/null 2>&1 || { echo "Error: gzip not found" >&2; exit 1; }

mkdir -p "$OUTDIR"
cd "$OUTDIR"

# Download the YUMA almanac that corresponds to the given date (YYYY-MM-DD).
# The file is saved as yumaDDD0YY.alm, named after the brdc file's day.
# Returns 0 on success, 1 if no almanac could be obtained.
get_yuma() {
    local bdate="$1"
    local doy yy out j adate ayyyy adoy url tmp

    doy=$(date -u -d "$bdate" +%j)
    yy=$(date -u -d "$bdate" +%y)
    out="yuma${doy}0${yy}.alm"

    if [[ -s "$out" ]]; then
        echo "Already present: ${OUTDIR}/${out}" >&2
        ln -sf "$out" yuma_latest.alm
        return 0
    fi

    for ((j = 0; j <= ALM_MAXDAYS; j++)); do
        adate=$(date -u -d "$bdate $j days ago" +%F)
        ayyyy=$(date -u -d "$adate" +%Y)
        adoy=$(date -u -d "$adate" +%j)
        url="${ALM_BASE_URL}/${ayyyy}/Yuma/${adoy}.alm"
        tmp="${out}.part"

        echo "Trying ${url} ..." >&2
        rm -f "$tmp"
        if curl -s -S -f -L --connect-timeout 20 --max-time 120 \
                --retry 2 --retry-delay 5 -o "$tmp" "$url" 2>/dev/null; then
            # A valid YUMA file has "ID:" lines; reject HTML error pages.
            if grep -q '^ID:' "$tmp" && ! grep -qi '<html' "$tmp"; then
                mv "$tmp" "$out"
                ln -sf "$out" yuma_latest.alm
                if [[ $j -ne 0 ]]; then
                    echo "  Warning: almanac for DOY ${doy} not found;" \
                         "using DOY ${adoy} (${ayyyy}) instead." >&2
                fi
                echo "Saved: ${OUTDIR}/${out} (almanac DOY ${adoy}, ${ayyyy})" >&2
                return 0
            fi
            echo "  Not a valid YUMA almanac, skipping." >&2
        else
            echo "  Not available." >&2
        fi
        rm -f "$tmp"
    done

    echo "Warning: no YUMA almanac found within ${ALM_MAXDAYS} days" \
         "before DOY ${doy}." >&2
    return 1
}

for ((i = 0; i <= MAXDAYS; i++)); do
    BDATE=$(date -u -d "$i days ago" +%F)
    YYYY=$(date -u -d "$BDATE" +%Y)
    YY=$(date -u -d "$BDATE" +%y)
    DOY=$(date -u -d "$BDATE" +%j)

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

    if [[ $GET_YUMA -eq 1 ]]; then
        get_yuma "$BDATE" || true
    fi

    echo "${OUTDIR}/${NAME}"
    exit 0
done

echo "Error: no brdc file found in the last ${MAXDAYS} days." >&2
exit 1
