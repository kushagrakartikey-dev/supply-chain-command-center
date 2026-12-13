"""Small, dependency-free I/O helpers (JSON with numpy support, CSV/parquet tables)."""

from __future__ import annotations

import json
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


def _default(obj: Any) -> Any:
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (pd.Timestamp, datetime, date)):
        return obj.isoformat()[:10] if isinstance(obj, date) and not isinstance(obj, datetime) else pd.Timestamp(obj).isoformat()
    if isinstance(obj, Path):
        return obj.as_posix()
    raise TypeError(f"not JSON serialisable: {type(obj)!r}")


def clean_floats(obj: Any, ndigits: int | None = None) -> Any:
    """Replace NaN/inf with None (strict JSON) and optionally round floats, recursively."""
    if isinstance(obj, float) or isinstance(obj, np.floating):
        v = float(obj)
        if math.isnan(v) or math.isinf(v):
            return None
        return round(v, ndigits) if ndigits is not None else v
    if isinstance(obj, dict):
        return {k: clean_floats(v, ndigits) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean_floats(v, ndigits) for v in obj]
    if isinstance(obj, np.ndarray):
        return clean_floats(obj.tolist(), ndigits)
    return obj


def save_json(obj: Any, path: Path, indent: int | None = 2, ndigits: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        clean_floats(obj, ndigits), default=_default, indent=indent, ensure_ascii=False, separators=None if indent else (",", ":"), allow_nan=False
    )
    path.write_text(text, encoding="utf-8")
    return path


def load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_table(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".parquet":
        df.to_parquet(path, index=False)
    else:
        df.to_csv(path, index=False)
    return path


def load_table(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)


def records(df: pd.DataFrame, ndigits: int = 4) -> list[dict[str, Any]]:
    """DataFrame -> JSON-safe list of dicts (dates as ISO strings, floats rounded)."""
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime("%Y-%m-%d")
    return clean_floats(out.to_dict(orient="records"), ndigits)
