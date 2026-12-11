"""Finalize immutable Godot pixel snapshots outside the Godot process thread."""

from __future__ import annotations

import base64
import binascii
import os
import struct
import tempfile
import zlib
from pathlib import Path
from typing import Any, NamedTuple

from .write_confinement import (
    path_has_symlink,
    resolved_path_is_within,
    write_confinement_error,
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_FORMATS = {
    "rgb8": (3, 2),
    "rgba8": (4, 6),
}


# When a new host path stages different pixels, extend the table above rather
# than bypassing this encoder: the staging contract is validated in one place.
class _Prepared(NamedTuple):
    """One validated snapshot, encoded and ready to publish.

    ``pixels`` is populated only when the caller asks for it, so batch
    finalization never holds every staged frame in memory at once.
    """

    output_path: Path
    png: bytes
    pixels: bytes = b""


def finalize_screenshot(
    result: dict[str, Any], *, include_base64: bool = False, with_metrics: bool = False
) -> dict[str, Any]:
    """Encode a host-produced raw pixel snapshot and remove its staging file.

    ``with_metrics`` publishes the render-contract fields (``bytes`` and
    ``unique_colors``) that callers use to prove a frame carries real shading
    instead of a silent blank render.
    """
    snapshot = result.pop("__raw_snapshot__", None)
    if snapshot is None:
        return result
    if not isinstance(snapshot, dict):
        raise ValueError("Godot screenshot snapshot metadata is invalid")

    try:
        # Metrics read the pixels the validation pass already read. Re-reading
        # the staging file would double the I/O of every frame and let the file
        # change underneath the snapshot that was validated.
        prepared = _prepare_screenshot(result, snapshot, with_pixels=with_metrics)
        if with_metrics:
            result["unique_colors"] = count_unique_colors(
                prepared.pixels,
                channels=_FORMATS[_required_string(snapshot, "format").lower()][0],
            )
        _atomic_write(prepared.output_path, prepared.png)
        png = prepared.png
    finally:
        _cleanup_snapshot(snapshot)

    if with_metrics:
        result["bytes"] = len(png)
    if include_base64:
        result["png_base64"] = base64.b64encode(png).decode("ascii")
    return result


def count_unique_colors(pixels: bytes, *, channels: int) -> int:
    """Count distinct pixel values in a raw interleaved buffer, off the host thread.

    A real shaded frame renders tens of thousands of distinct colors; a blank or
    trap frame collapses to a handful, so this is the cheap liveness judgement.
    """
    if channels == 4 and len(pixels) % 4 == 0:
        # Packing four channels into one machine word keeps the scan in C.
        return len(set(memoryview(pixels).cast("I")))
    step = max(1, channels)
    return len({pixels[offset : offset + step] for offset in range(0, len(pixels), step)})


def finalize_screenshot_batch(result: dict[str, Any]) -> dict[str, Any]:
    """Finalize a batch of immutable snapshots captured by the Godot host.

    Each PNG is encoded and published by the adapter thread.  A malformed
    snapshot fails the whole batch closed while all staging files are removed.
    """
    snapshots = result.pop("__raw_snapshots__", None)
    if snapshots is None:
        return result
    if not isinstance(snapshots, list):
        raise ValueError("Godot screenshot snapshot metadata is invalid")
    prepared: list[tuple[Path, bytes]] = []
    temporary_paths: list[Path] = []
    published: list[Path] = []
    originals: dict[Path, bytes | None] = {}
    try:
        for snapshot in snapshots:
            single = dict(result)
            if isinstance(snapshot, dict):
                single.update(
                    {key: snapshot[key] for key in ("width", "height") if key in snapshot}
                )
            if not isinstance(snapshot, dict):
                raise ValueError("Godot screenshot snapshot metadata is invalid")
            prepared.append(_prepare_screenshot(single, snapshot))

        for item in prepared:
            temporary_paths.append(_write_temporary(item.output_path, item.png))

        for item in prepared:
            originals.setdefault(
                item.output_path,
                item.output_path.read_bytes() if item.output_path.exists() else None,
            )

        for temporary_path, item in zip(temporary_paths, prepared):
            output_path = item.output_path
            os.replace(temporary_path, output_path)
            published.append(output_path)
        temporary_paths.clear()
    finally:
        for temporary_path in temporary_paths:
            temporary_path.unlink(missing_ok=True)
        if published and len(published) != len(prepared):
            for output_path in reversed(published):
                original = originals.get(output_path)
                if original is None:
                    output_path.unlink(missing_ok=True)
                else:
                    output_path.write_bytes(original)
        for snapshot in snapshots:
            _cleanup_snapshot(snapshot)
    return result


def _prepare_screenshot(
    result: dict[str, Any], snapshot: dict[str, Any], *, with_pixels: bool = False
) -> _Prepared:
    """Validate one staged snapshot and encode it, keeping the pixels on request."""
    raw_path = Path(_required_string(snapshot, "path"))
    output_path = Path(_required_string(snapshot, "output_path"))
    if (
        output_path.suffix.lower() != ".png"
        or raw_path.parent.resolve() != output_path.parent.resolve()
        or not raw_path.name.startswith(f"{output_path.name}.dcc-mcp-")
        or raw_path.suffix.lower() != ".raw"
    ):
        raise ValueError("Godot screenshot snapshot paths are invalid")
    # Confinement is checked against the host's own output declaration before
    # any bytes are encoded or published. A staged snapshot must not become a
    # route around the write denylist just because its raw pixels look valid.
    denial = write_confinement_error(snapshot["output_path"])
    if denial is not None:
        raise ValueError(denial)
    # A lexically valid path can still redirect the published PNG outside the
    # project when a parent directory is a symlink. The staging file is created
    # by the host inside the project next to the declared output, so its parent
    # chain is the trusted project boundary. Refuse links in either path and
    # require the resolved output to stay within that boundary.
    if path_has_symlink(raw_path) or path_has_symlink(output_path):
        raise ValueError("Godot screenshot path must not traverse a symbolic link")
    if not resolved_path_is_within(output_path, raw_path.parent):
        raise ValueError("Godot screenshot output must resolve inside the project")
    width = _required_positive_int(result, "width")
    height = _required_positive_int(result, "height")
    format_name = _required_string(snapshot, "format").lower()
    if format_name not in _FORMATS:
        raise ValueError(f"Unsupported Godot screenshot format: {format_name}")

    channels, color_type = _FORMATS[format_name]
    expected_size = width * height * channels
    declared_size = _required_positive_int(snapshot, "byte_length")
    if declared_size != expected_size:
        raise ValueError("Godot screenshot snapshot byte length does not match its dimensions")
    pixels = raw_path.read_bytes()
    if len(pixels) != expected_size:
        raise ValueError("Godot screenshot snapshot is incomplete")
    png = _encode_png(pixels, width=width, height=height, channels=channels, color_type=color_type)
    return _Prepared(output_path, png, pixels if with_pixels else b"")


def _cleanup_snapshot(snapshot: Any) -> None:
    if isinstance(snapshot, dict):
        raw_path = snapshot.get("path")
        if isinstance(raw_path, str) and raw_path:
            Path(raw_path).unlink(missing_ok=True)


def _encode_png(
    pixels: bytes,
    *,
    width: int,
    height: int,
    channels: int,
    color_type: int,
) -> bytes:
    stride = width * channels
    scanlines = b"".join(
        b"\x00" + pixels[offset : offset + stride] for offset in range(0, len(pixels), stride)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return b"".join(
        (
            _PNG_SIGNATURE,
            _png_chunk(b"IHDR", header),
            _png_chunk(b"IDAT", zlib.compress(scanlines)),
            _png_chunk(b"IEND", b""),
        )
    )


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    checksum = binascii.crc32(kind)
    checksum = binascii.crc32(data, checksum) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def _atomic_write(path: Path, data: bytes) -> None:
    temporary_path = _write_temporary(path, data)
    try:
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _write_temporary(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(data)
        return temporary_path
    except BaseException:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def _required_string(value: dict[str, Any], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item:
        raise ValueError(f"Godot screenshot snapshot {key} is invalid")
    return item


def _required_positive_int(value: dict[str, Any], key: str) -> int:
    item = value.get(key)
    if not isinstance(item, int) or isinstance(item, bool) or item <= 0:
        raise ValueError(f"Godot screenshot snapshot {key} is invalid")
    return item


__all__ = ["finalize_screenshot", "finalize_screenshot_batch"]
