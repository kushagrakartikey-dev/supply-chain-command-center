"""Geodesy helpers: Haversine distances and road-distance estimates."""

from __future__ import annotations

import numpy as np

EARTH_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = np.sin(dlat / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2) ** 2
    return 2 * EARTH_KM * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def distance_matrix_km(lat: np.ndarray, lon: np.ndarray, road_factor: float = 1.0) -> np.ndarray:
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    return haversine_km(lat[:, None], lon[:, None], lat[None, :], lon[None, :]) * road_factor


def cross_distance_km(lat_a, lon_a, lat_b, lon_b, road_factor: float = 1.0) -> np.ndarray:
    lat_a, lon_a, lat_b, lon_b = (np.asarray(v, dtype=float) for v in (lat_a, lon_a, lat_b, lon_b))
    return haversine_km(lat_a[:, None], lon_a[:, None], lat_b[None, :], lon_b[None, :]) * road_factor
