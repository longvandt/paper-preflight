"""Read scalars from TensorBoard event files (``events.out.tfevents.*``) without TensorFlow or TensorBoard.

An event file is a TFRecord stream: for each record, an 8-byte length, a 4-byte CRC, the payload, and another
4-byte CRC. Each payload is an ``Event`` protocol buffer. Scalars are stored either as ``simple_value`` (TF1,
tensorboardX, PyTorch) or as a one-element tensor (TF2 ``tf.summary.scalar``). Only the fields needed for scalars
are decoded; everything else is skipped.
"""

from __future__ import annotations

import struct
from pathlib import Path

# Event: 1 wall_time (double), 2 step (int64), 5 summary (Summary)
# Summary: 1 value (repeated Value)
# Value: 1 tag (string), 2 simple_value (float), 8 tensor (TensorProto)
# TensorProto: 1 dtype, 4 tensor_content, 5 float_val, 6 double_val, 7 int_val, 10 int64_val
_DT_FLOAT, _DT_DOUBLE, _DT_INT32, _DT_INT64 = 1, 2, 3, 9


class EventFileError(ValueError):
    pass


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(buf):
            raise EventFileError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 70:
            raise EventFileError("bad varint")


def _fields(buf: bytes):
    """Yield (field number, wire type, value) for one protobuf message. Length-delimited values are bytes."""
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            val, i = _varint(buf, i)
        elif wire == 1:
            val, i = buf[i : i + 8], i + 8
        elif wire == 2:
            n, i = _varint(buf, i)
            val, i = buf[i : i + n], i + n
        elif wire == 5:
            val, i = buf[i : i + 4], i + 4
        else:
            raise EventFileError(f"unsupported wire type {wire}")
        if i > len(buf):
            raise EventFileError("truncated message")
        yield field, wire, val


def _f32(raw: bytes) -> float:
    """A float32 as the shortest decimal that reads back to the same float32: 0.934, not 0.9340000152587891."""
    (v,) = struct.unpack("<f", raw)
    for p in range(1, 10):
        short = float(f"{v:.{p}g}")
        if struct.pack("<f", short) == raw:
            return short
    return v


def _signed64(v: int) -> int:
    return v - (1 << 64) if v >= 1 << 63 else v


def _tensor_scalar(buf: bytes) -> float | None:
    dtype = None
    content = b""
    vals: list[float] = []
    for field, wire, val in _fields(buf):
        if field == 1 and wire == 0:
            dtype = val
        elif field == 4 and wire == 2:
            content = val
        elif field == 5:  # float_val, packed or not
            vals += [_f32(val[j : j + 4]) for j in range(0, len(val), 4)] if wire == 2 else [_f32(val)]
        elif field == 6:
            vals += [x[0] for x in struct.iter_unpack("<d", val)] if wire == 2 else [struct.unpack("<d", val)[0]]
        elif field in (7, 10):
            if wire == 2:
                j = 0
                while j < len(val):
                    v, j = _varint(val, j)
                    vals.append(_signed64(v))
            else:
                vals.append(_signed64(val))
    if vals:
        return float(vals[0])
    fmt = {_DT_FLOAT: "<f", _DT_DOUBLE: "<d", _DT_INT32: "<i", _DT_INT64: "<q"}.get(dtype)
    if fmt and content and len(content) == struct.calcsize(fmt):
        return _f32(content) if dtype == _DT_FLOAT else float(struct.unpack(fmt, content)[0])
    return None


def read_scalars(path: str | Path) -> dict[str, list[tuple[int, float]]]:
    """Return {tag: [(step, value), ...]} in file order."""
    data = Path(path).read_bytes()
    out: dict[str, list[tuple[int, float]]] = {}
    i = 0
    while i + 12 <= len(data):
        (n,) = struct.unpack("<Q", data[i : i + 8])
        start = i + 12
        end = start + n
        if end + 4 > len(data):
            break  # a file still being written can end in a partial record
        payload = data[start:end]
        i = end + 4
        step = 0
        summaries = []
        for field, wire, val in _fields(payload):
            if field == 2 and wire == 0:
                step = _signed64(val)
            elif field == 5 and wire == 2:
                summaries.append(val)
        for summary in summaries:
            for field, wire, val in _fields(summary):
                if field != 1 or wire != 2:
                    continue
                tag = None
                value = None
                for f2, w2, v2 in _fields(val):
                    if f2 == 1 and w2 == 2:
                        tag = v2.decode("utf-8", "replace")
                    elif f2 == 2 and w2 == 5:
                        value = _f32(v2)
                    elif f2 == 8 and w2 == 2:
                        value = _tensor_scalar(v2)
                if tag is not None and value is not None:
                    out.setdefault(tag, []).append((step, value))
    return out


def is_event_file(path: Path) -> bool:
    return "tfevents" in path.name
