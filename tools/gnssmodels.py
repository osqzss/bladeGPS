"""
gnssmodels.py - Reference models used by analyze.py to predict the position
error signature of tropospheric and ionospheric mismatches.

  tropo_saastamoinen(): Saastamoinen model with a standard atmosphere, the
                        same formula as RTKLIB tropmodel() (rel. humidity 0.7).
  klobuchar():          GPS broadcast ionospheric model (IS-GPS-200).
  read_rinex_iono():    ION ALPHA / ION BETA from a RINEX 2 navigation header.
"""

import math

import numpy as np

C_LIGHT = 2.99792458e8
LAMBDA_L1 = C_LIGHT / 1575.42e6
WGS84_A = 6378137.0
WGS84_E2 = 0.0818191908426 ** 2


def llh2ecef(lat, lon, h):
    """lat, lon in radians, h in meters (ellipsoidal)."""
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * math.sin(lat) ** 2)
    return np.array([(n + h) * math.cos(lat) * math.cos(lon),
                     (n + h) * math.cos(lat) * math.sin(lon),
                     (n * (1.0 - WGS84_E2) + h) * math.sin(lat)])


def ecef2llh(xyz):
    x, y, z = xyz
    p = math.hypot(x, y)
    lon = math.atan2(y, x)
    lat = math.atan2(z, p * (1.0 - WGS84_E2))
    for _ in range(10):
        n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * math.sin(lat) ** 2)
        h = p / math.cos(lat) - n
        lat = math.atan2(z, p * (1.0 - WGS84_E2 * n / (n + h)))
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * math.sin(lat) ** 2)
    h = p / math.cos(lat) - n
    return lat, lon, h


def enu_matrix(lat, lon):
    """Rows are the E, N, U unit vectors in ECEF."""
    sl, cl = math.sin(lat), math.cos(lat)
    so, co = math.sin(lon), math.cos(lon)
    return np.array([[-so, co, 0.0],
                      [-sl * co, -sl * so, cl],
                      [cl * co, cl * so, sl]])


def tropo_saastamoinen(lat, h, el, humi=0.7):
    """Slant tropospheric delay [m]; lat, el in radians, h in meters."""
    if el <= 0.0:
        return 0.0
    hgt = max(h, 0.0)
    pres = 1013.25 * (1.0 - 2.2557e-5 * hgt) ** 5.2568
    temp = 15.0 - 6.5e-3 * hgt + 273.16
    e = 6.108 * humi * math.exp((17.15 * temp - 4684.0) / (temp - 38.45))
    z = math.pi / 2.0 - el
    trph = 0.0022768 * pres / (1.0 - 0.00266 * math.cos(2.0 * lat)
                               - 0.00028 * hgt / 1e3) / math.cos(z)
    trpw = 0.002277 * (1255.0 / temp + 0.05) * e / math.cos(z)
    return trph + trpw


def klobuchar(alpha, beta, lat, lon, az, el, tow):
    """Slant ionospheric delay [m]; angles in radians, tow in seconds."""
    E = el / math.pi
    phi_u = lat / math.pi
    lam_u = lon / math.pi
    F = 1.0 + 16.0 * (0.53 - E) ** 3
    psi = 0.0137 / (E + 0.11) - 0.022
    phi_i = min(max(phi_u + psi * math.cos(az), -0.416), 0.416)
    lam_i = lam_u + psi * math.sin(az) / math.cos(phi_i * math.pi)
    phi_m = phi_i + 0.064 * math.cos((lam_i - 1.617) * math.pi)
    amp = max(0.0, sum(alpha[k] * phi_m ** k for k in range(4)))
    per = max(72000.0, sum(beta[k] * phi_m ** k for k in range(4)))
    t = (43200.0 * lam_i + tow) % 86400.0
    x = 2.0 * math.pi * (t - 50400.0) / per
    if abs(x) < 1.57:
        d = F * (5e-9 + amp * (1.0 - x * x / 2.0 + x ** 4 / 24.0))
    else:
        d = F * 5e-9
    return d * C_LIGHT


def read_rinex_iono(path):
    """Return (alpha, beta) from a RINEX 2 nav header, or None."""
    alpha = beta = None
    with open(path) as f:
        for line in f:
            if "ION ALPHA" in line:
                alpha = [float(line[2 + 12 * k:14 + 12 * k].replace("D", "E")) for k in range(4)]
            elif "ION BETA" in line:
                beta = [float(line[2 + 12 * k:14 + 12 * k].replace("D", "E")) for k in range(4)]
            elif "END OF HEADER" in line:
                break
    if alpha and beta:
        return alpha, beta
    return None


def dup_from_range_error(az, el, dr):
    """Least-squares position/clock solution for range errors dr [m] of
    satellites at azimuth az and elevation el (radians). Returns the
    (dE, dN, dU, dClk) error in meters."""
    az = np.asarray(az)
    el = np.asarray(el)
    G = np.column_stack([-np.cos(el) * np.sin(az), -np.cos(el) * np.cos(az),
                         -np.sin(el), np.ones(len(el))])
    return np.linalg.lstsq(G, np.asarray(dr), rcond=None)[0]
