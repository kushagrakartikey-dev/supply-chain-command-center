"""Closed-form statistics shared by the Python engine and its JavaScript port (docs/assets/scenario.js).

The scenario engine must give identical numbers in the browser and in Python, so it uses these
self-contained approximations instead of SciPy. The parity test (tests/test_scenario_parity.py)
runs both implementations on the same inputs.
"""

from __future__ import annotations

import numpy as np

SQRT2 = np.sqrt(2.0)
INV_SQRT_2PI = 1.0 / np.sqrt(2.0 * np.pi)


def erf(x: np.ndarray | float) -> np.ndarray:
    """Abramowitz & Stegun 7.1.26 (|error| < 1.5e-7); mirrored line-for-line in scenario.js."""
    x = np.asarray(x, dtype=float)
    sign = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-a * a)
    return sign * y


def norm_cdf(z: np.ndarray | float) -> np.ndarray:
    return 0.5 * (1.0 + erf(np.asarray(z, dtype=float) / SQRT2))


def norm_pdf(z: np.ndarray | float) -> np.ndarray:
    z = np.asarray(z, dtype=float)
    return INV_SQRT_2PI * np.exp(-0.5 * z * z)


def norm_ppf(p: np.ndarray | float) -> np.ndarray:
    """Acklam's inverse normal (relative error < 1.2e-9), vectorised; mirrored in scenario.js."""
    p = np.clip(np.asarray(p, dtype=float), 1e-12, 1 - 1e-12)
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00]
    plow, phigh = 0.02425, 1 - 0.02425
    out = np.empty_like(p)
    lo = p < plow
    hi = p > phigh
    mid = ~(lo | hi)
    q = np.sqrt(-2 * np.log(p[lo]))
    out[lo] = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p[mid] - 0.5
    r = q * q
    out[mid] = (
        (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    )
    q = np.sqrt(-2 * np.log(1 - p[hi]))
    out[hi] = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    return out


def normal_loss(z: np.ndarray | float) -> np.ndarray:
    """Standard normal loss G(z) = phi(z) - z (1 - Phi(z)): expected units short per unit sigma."""
    z = np.asarray(z, dtype=float)
    return norm_pdf(z) - z * (1.0 - norm_cdf(z))


def safety_stock(z: np.ndarray, mu_d: np.ndarray, sd_d: np.ndarray, lt: np.ndarray, sd_lt: np.ndarray) -> np.ndarray:
    """SS = Z * sqrt(LT * sigma_d^2 + mu_d^2 * sigma_LT^2) (demand per period, lead time in periods)."""
    return z * np.sqrt(lt * sd_d**2 + mu_d**2 * sd_lt**2)


def fill_rate(z: np.ndarray, sigma_ltd: np.ndarray, order_qty: np.ndarray) -> np.ndarray:
    """Expected (s, Q) fill rate: 1 - sigma_LTD * G(z) / Q, clipped to [0, 1]."""
    q = np.maximum(np.asarray(order_qty, dtype=float), 1e-9)
    return np.clip(1.0 - np.asarray(sigma_ltd) * normal_loss(z) / q, 0.0, 1.0)


def clamp_score(value: float, poor: float, target: float) -> float:
    """Map a KPI linearly onto 0-100 between a 'poor' anchor (0) and a 'target' anchor (100)."""
    if target == poor:
        return 100.0
    s = (value - poor) / (target - poor) * 100.0
    return float(min(100.0, max(0.0, s)))
