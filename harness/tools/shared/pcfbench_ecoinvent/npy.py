"""Minimal NumPy .npy reader/writer for 2-D float32 arrays (stdlib only)."""

from __future__ import annotations

import ast
import struct
from array import array
from pathlib import Path

_MAGIC = b"\x93NUMPY"
_EXPECTED_DESCR = "<f4"


def _parse_header(raw: bytes) -> dict[str, object]:
    text = raw.decode("latin1").strip()
    if not text.endswith("}"):
        brace = text.rfind("}")
        if brace < 0:
            raise ValueError(f"Invalid .npy header dict: {text!r}")
        text = text[: brace + 1]
    meta = ast.literal_eval(text)
    if not isinstance(meta, dict):
        raise ValueError("Invalid .npy header: not a dict")
    return meta


def read_float32_2d(path: Path) -> list[list[float]]:
    """Load (N, D) float32 array; D must match the file (typically 768)."""
    data = path.read_bytes()
    if not data.startswith(_MAGIC):
        raise ValueError(f"Not a .npy file: {path}")
    major, minor = data[6], data[7]
    if major == 1 and minor == 0:
        header_len = struct.unpack("<H", data[8:10])[0]
        header_start = 10
    elif major == 2 and minor == 0:
        header_len = struct.unpack("<I", data[8:12])[0]
        header_start = 12
    else:
        raise ValueError(f"Unsupported .npy version {major}.{minor} in {path}")

    header = _parse_header(data[header_start : header_start + header_len])
    if header.get("fortran_order"):
        raise ValueError("Fortran-order .npy not supported")
    descr = str(header.get("descr", ""))
    if descr != _EXPECTED_DESCR:
        raise ValueError(f"Expected descr {_EXPECTED_DESCR!r}, got {descr!r}")
    shape = header.get("shape")
    if not isinstance(shape, tuple) or len(shape) != 2:
        raise ValueError(f"Expected 2-D shape, got {shape!r}")

    n_rows, n_cols = int(shape[0]), int(shape[1])
    offset = header_start + header_len
    expected_bytes = n_rows * n_cols * 4
    if len(data) - offset < expected_bytes:
        raise ValueError(
            f".npy payload too short: need {expected_bytes} bytes, got {len(data) - offset}"
        )
    flat = array("f")
    flat.frombytes(data[offset : offset + expected_bytes])
    if len(flat) != n_rows * n_cols:
        raise ValueError("float32 payload size mismatch")

    rows: list[list[float]] = []
    for r in range(n_rows):
        start = r * n_cols
        rows.append(list(flat[start : start + n_cols]))
    return rows


def write_float32_2d(path: Path, rows: list[list[float]]) -> None:
    """Write C-contiguous float32 .npy v1.0 compatible with NumPy."""
    if not rows:
        raise ValueError("Cannot write empty embedding matrix")
    n_cols = len(rows[0])
    for row in rows:
        if len(row) != n_cols:
            raise ValueError("All rows must have the same length")
    n_rows = len(rows)
    header_dict = (
        f"{{'descr': '{_EXPECTED_DESCR}', 'fortran_order': False, "
        f"'shape': ({n_rows}, {n_cols}), }}"
    )
    pad = (64 - ((10 + len(header_dict)) % 64)) % 64
    header = (header_dict + " " * pad).encode("latin1")
    if len(header) > 65535:
        raise ValueError("Header too large for .npy v1.0")

    flat = array("f")
    for row in rows:
        flat.extend(float(x) for x in row)

    with path.open("wb") as f:
        f.write(_MAGIC)
        f.write(bytes([1, 0]))
        f.write(struct.pack("<H", len(header)))
        f.write(header)
        f.write(flat.tobytes())
