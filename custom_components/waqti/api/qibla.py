"""Pure-Python WGS-84 geodesic Qibla bearing and distance calculations."""

from __future__ import annotations

import math

KAABA_LAT = 21.422487
KAABA_LON = 39.826206

# WGS-84 ellipsoid constants
_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_B = _WGS84_A * (1.0 - _WGS84_F)


def _spherical_bearing_and_distance_km(
    lat1_rad: float,
    lon1_rad: float,
    lat2_rad: float,
    lon2_rad: float,
) -> tuple[float, float]:
    """Compute great-circle initial bearing (degrees) and Haversine distance (km)."""
    dlon = lon2_rad - lon1_rad
    dlat = lat2_rad - lat1_rad

    y = math.sin(dlon) * math.cos(lat2_rad)
    x = math.cos(lat1_rad) * math.sin(lat2_rad) - (
        math.sin(lat1_rad) * math.cos(lat2_rad) * math.cos(dlon)
    )
    bearing = math.degrees(math.atan2(y, x)) % 360.0

    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    distance_km = 6371.0088 * c
    return bearing, distance_km


def _vincenty_inverse(
    latitude: float,
    longitude: float,
    target_lat: float = KAABA_LAT,
    target_lon: float = KAABA_LON,
) -> tuple[float, float]:
    """Compute WGS-84 forward azimuth (deg) and ellipsoidal distance (km) via Vincenty."""
    phi1 = math.radians(latitude)
    phi2 = math.radians(target_lat)
    lam1 = math.radians(longitude)
    lam2 = math.radians(target_lon)

    if abs(phi1 - phi2) < 1e-11 and abs(lam1 - lam2) < 1e-11:
        return 0.0, 0.0

    u1 = math.atan((1.0 - _WGS84_F) * math.tan(phi1))
    u2 = math.atan((1.0 - _WGS84_F) * math.tan(phi2))
    sin_u1, cos_u1 = math.sin(u1), math.cos(u1)
    sin_u2, cos_u2 = math.sin(u2), math.cos(u2)

    dlon = lam2 - lam1
    lam = dlon

    sin_sigma = 0.0
    cos_sigma = 0.0
    sigma = 0.0
    cos_sq_alpha = 0.0
    cos_2sigma_m = 0.0

    converged = False
    for _ in range(200):
        sin_lam = math.sin(lam)
        cos_lam = math.cos(lam)
        sin_sigma = math.sqrt(
            (cos_u2 * sin_lam) ** 2 + (cos_u1 * sin_u2 - sin_u1 * cos_u2 * cos_lam) ** 2
        )
        if sin_sigma == 0.0:
            return 0.0, 0.0

        cos_sigma = sin_u1 * sin_u2 + cos_u1 * cos_u2 * cos_lam
        sigma = math.atan2(sin_sigma, cos_sigma)
        sin_alpha = (cos_u1 * cos_u2 * sin_lam) / sin_sigma
        cos_sq_alpha = 1.0 - sin_alpha**2
        cos_2sigma_m = (
            cos_sigma - 2.0 * sin_u1 * sin_u2 / cos_sq_alpha if cos_sq_alpha != 0.0 else 0.0
        )
        c_val = (_WGS84_F / 16.0) * cos_sq_alpha * (4.0 + _WGS84_F * (4.0 - 3.0 * cos_sq_alpha))
        lam_prev = lam
        lam = dlon + (1.0 - c_val) * _WGS84_F * sin_alpha * (
            sigma
            + c_val
            * sin_sigma
            * (cos_2sigma_m + c_val * cos_sigma * (-1.0 + 2.0 * cos_2sigma_m**2))
        )
        if abs(lam - lam_prev) <= 1e-12:
            converged = True
            break

    if not converged:
        return _spherical_bearing_and_distance_km(phi1, lam1, phi2, lam2)

    u_sq = cos_sq_alpha * (_WGS84_A**2 - _WGS84_B**2) / (_WGS84_B**2)
    big_a = 1.0 + (u_sq / 16384.0) * (4096.0 + u_sq * (-768.0 + u_sq * (320.0 - 175.0 * u_sq)))
    big_b = (u_sq / 1024.0) * (256.0 + u_sq * (-128.0 + u_sq * (74.0 - 47.0 * u_sq)))
    delta_sigma = (
        big_b
        * sin_sigma
        * (
            cos_2sigma_m
            + (big_b / 4.0)
            * (
                cos_sigma * (-1.0 + 2.0 * cos_2sigma_m**2)
                - (big_b / 6.0)
                * cos_2sigma_m
                * (-3.0 + 4.0 * sin_sigma**2)
                * (-3.0 + 4.0 * cos_2sigma_m**2)
            )
        )
    )
    distance_m = _WGS84_B * big_a * (sigma - delta_sigma)
    alpha1 = math.atan2(
        cos_u2 * math.sin(lam),
        cos_u1 * sin_u2 - sin_u1 * cos_u2 * math.cos(lam),
    )
    bearing = math.degrees(alpha1) % 360.0
    return bearing, distance_m / 1000.0


def calculate_qibla_bearing(latitude: float, longitude: float) -> float:
    """Return WGS-84 initial geodesic bearing (degrees clockwise from North) to the Kaaba."""
    bearing, _ = _vincenty_inverse(latitude, longitude)
    rounded = round(bearing, 2)
    return 0.0 if rounded >= 360.0 else rounded


def calculate_qibla_distance_km(latitude: float, longitude: float) -> float:
    """Return WGS-84 ellipsoidal distance in kilometers from (latitude, longitude) to the Kaaba."""
    _, distance_km = _vincenty_inverse(latitude, longitude)
    return round(distance_km, 2)
