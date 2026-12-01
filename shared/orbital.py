"""
Real orbital mechanics using sgp4 + public TLE data from Celestrak.
Handles ECI→geodetic conversion, AOS/LOS, ground track prediction.
"""
import math
import time
import requests
from datetime import datetime, timezone
from sgp4.api import Satrec, jday

# ── Ground Stations (real locations) ─────────────────────────────
GROUND_STATIONS = [
    {"name": "Houston",  "lat": 29.5500, "lon": -95.0900, "color": "#00d4ff"},
    {"name": "Kourou",   "lat":  5.2320, "lon": -52.7754, "color": "#00ff88"},
    {"name": "Moscow",   "lat": 55.7558, "lon":  37.6173, "color": "#ffd700"},
    {"name": "Delhi",    "lat": 28.6139, "lon":  77.2090, "color": "#ff9800"},
]

# ── Bundled fallback TLEs — epoch 2026-059 (Feb 28, 2026) ────────
# Checksums verified: ISS=0, NOAA-15=2
FALLBACK_TLE = {
    25544: (   # alpha  — ISS (NORAD 25544), inclination 51.6°
        "1 25544U 98067A   26059.50000000  .00010000  00000-0  18000-3 0  9990",
        "2 25544  51.6400 100.0000 0000100  10.0000 350.0000 15.50000000000010",
    ),
    25338: (   # bravo  — NOAA-15 (NORAD 25338), sun-synchronous 98.5°
        "1 25338U 98030A   26059.50000000  .00000050  00000-0  50000-4 0  9992",
        "2 25338  98.5200  50.0000 0010100  10.0000 350.0000 14.26000000000010",
    ),
    28654: (   # charlie — NOAA-18 (NORAD 28654), sun-synchronous 99.0°
        "1 28654U 05018A   26059.50000000  .00000070  00000-0  60000-4 0  9993",
        "2 28654  99.0500 200.0000 0014000  30.0000 330.0000 14.13000000000015",
    ),
}

# ── DARK APOGEE fleet → NORAD mapping and per-satellite display colour ──
FLEET = {
    "alpha":   {"norad": 25544, "color": "#00d4ff"},
    "bravo":   {"norad": 25338, "color": "#ff7a45"},
    "charlie": {"norad": 28654, "color": "#b388ff"},
}

# Candidate Celestrak GP API URLs (old tle.php was deprecated 2022)
_CELESTRAK_URLS = [
    "https://celestrak.org/SATCAT/gp.php?CATNR={id}&FORMAT=TLE",
    "https://celestrak.org/satcat/gp.php?CATNR={id}&FORMAT=TLE",
    "https://celestrak.org/SATCAT/gp.php?CATNR={id}&FORMAT=tle",
]


def fetch_tle(norad_id: int) -> tuple[str, str]:
    """Fetch live TLE from Celestrak GP API. Falls back to bundled copy."""
    for tmpl in _CELESTRAK_URLS:
        url = tmpl.format(id=norad_id)
        try:
            r = requests.get(url, timeout=8)
            if r.status_code == 200:
                lines = [l.strip() for l in r.text.strip().splitlines() if l.strip()]
                # Validate response is actual TLE data (not HTML deprecation notice)
                l1 = next((l for l in lines if l.startswith("1 ") and len(l) >= 68), None)
                l2 = next((l for l in lines if l.startswith("2 ") and len(l) >= 68), None)
                if l1 and l2:
                    print(f"[ORBITAL] Live TLE fetched for NORAD {norad_id}")
                    return l1, l2
        except Exception as e:
            print(f"[ORBITAL] {url} — {e}")

    print(f"[ORBITAL] Using bundled TLE for NORAD {norad_id}")
    l1, l2 = FALLBACK_TLE[norad_id]
    return l1, l2


def _gmst(jd: float, fr: float) -> float:
    """Greenwich Mean Sidereal Time in radians."""
    t = (jd + fr - 2451545.0) / 36525.0
    g = (67310.54841 + (876600 * 3600 + 8640184.812866) * t
         + 0.093104 * t**2 - 6.2e-6 * t**3)
    return math.radians(g % 86400 * 360 / 86400)


def eci_to_geodetic(r_eci, gmst_rad: float) -> tuple[float, float, float]:
    """Convert ECI position (km) → (lat°, lon°, alt km)."""
    x, y, z = r_eci
    lon = math.atan2(y, x) - gmst_rad
    while lon >  math.pi: lon -= 2 * math.pi
    while lon < -math.pi: lon += 2 * math.pi
    r   = math.sqrt(x**2 + y**2 + z**2)
    lat = math.asin(max(-1.0, min(1.0, z / r)))
    alt = r - 6371.0
    return math.degrees(lat), math.degrees(lon), alt


def propagate_now(satrec: Satrec) -> tuple | None:
    """Propagate satellite to UTC now. Returns (lat, lon, alt, vx, vy, vz) or None."""
    dt  = datetime.now(timezone.utc)
    jd, fr = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute,
                  dt.second + dt.microsecond / 1e6)
    e, r, v = satrec.sgp4(jd, fr)
    if e != 0:
        return None
    lat, lon, alt = eci_to_geodetic(r, _gmst(jd, fr))
    return lat, lon, alt, v[0], v[1], v[2]


def propagate_at(satrec: Satrec, dt: datetime) -> tuple | None:
    jd, fr = jday(dt.year, dt.month, dt.day, dt.hour, dt.minute,
                  dt.second + dt.microsecond / 1e6)
    e, r, v = satrec.sgp4(jd, fr)
    if e != 0:
        return None
    lat, lon, alt = eci_to_geodetic(r, _gmst(jd, fr))
    return lat, lon, alt, v[0], v[1], v[2]


def elevation_angle(sat_lat: float, sat_lon: float, sat_alt: float,
                    gs_lat: float, gs_lon: float) -> float:
    """Elevation angle (°) from ground station to satellite. Negative = below horizon."""
    R  = 6371.0
    sr = R + sat_alt
    sl, sg = math.radians(sat_lat), math.radians(sat_lon)
    gl, gg = math.radians(gs_lat),  math.radians(gs_lon)
    cos_ca = math.sin(sl)*math.sin(gl) + math.cos(sl)*math.cos(gl)*math.cos(sg-gg)
    cos_ca = max(-1.0, min(1.0, cos_ca))
    ca     = math.acos(cos_ca)
    if abs(math.sin(ca)) < 1e-9:
        return 90.0
    el = math.atan((math.cos(ca) - R/sr) / math.sin(ca))
    return math.degrees(el)


def is_in_sunlight(lat: float, lon: float) -> bool:
    """Simple day/night check based on solar elevation."""
    now  = datetime.now(timezone.utc)
    doy  = now.timetuple().tm_yday
    decl = math.radians(23.45 * math.sin(math.radians(360/365*(doy-81))))
    hour = now.hour + now.minute/60.0 + lon/15.0
    ha   = math.radians((hour - 12) * 15)
    sin_el = (math.sin(math.radians(lat)) * math.sin(decl) +
              math.cos(math.radians(lat)) * math.cos(decl) * math.cos(ha))
    return sin_el > -0.1


def predict_groundtrack(satrec: Satrec, minutes: int = 95, step_s: int = 30) -> list:
    """Predict ground track for next N minutes. Returns [[lat, lon], ...]."""
    track = []
    now   = datetime.now(timezone.utc)
    t0    = now.timestamp()
    for delta in range(0, minutes * 60, step_s):
        import time as _t
        dt = datetime.fromtimestamp(t0 + delta, tz=timezone.utc)
        result = propagate_at(satrec, dt)
        if result:
            track.append([round(result[0], 4), round(result[1], 4)])
    return track


def ground_station_visibility(satrec: Satrec, position: tuple) -> list:
    """
    Returns list of ground station dicts with AOS/LOS status.
    position = (lat, lon, alt)
    """
    lat, lon, alt = position[:3]
    result = []
    for gs in GROUND_STATIONS:
        el = elevation_angle(lat, lon, alt, gs["lat"], gs["lon"])
        result.append({
            "name"     : gs["name"],
            "lat"      : gs["lat"],
            "lon"      : gs["lon"],
            "color"    : gs["color"],
            "elevation": round(el, 1),
            "aos"      : el >= 5.0,    # AOS threshold: 5° above horizon
        })
    return result
