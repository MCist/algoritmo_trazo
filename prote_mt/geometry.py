# geometry.py
import math
from typing import Tuple
from .constants import EPS, DEG_PER_M, M_RADIO

def round_xy(x: float, y: float, tol: float = EPS) -> Tuple[int, int]:
    return int(round(x / tol)), int(round(y / tol))

def dist(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])

def deg_thresh(metros: float = M_RADIO) -> float:
    """Devuelve el umbral en grados equivalente a 'metros' metros."""
    return metros * DEG_PER_M
