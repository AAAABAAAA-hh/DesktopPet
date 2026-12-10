"""Shared QImage <-> RGBA byte/NumPy conversion helpers."""

from __future__ import annotations

from typing import Any

from PyQt6.QtGui import QImage


def qimage_rgba_view(image: QImage) -> tuple[QImage, bytes, int, int, int]:
    """Convert ``image`` to RGBA8888 and return ``(rgba_img, data, width, height, stride)``."""

    rgba = (
        image
        if image.format() == QImage.Format.Format_RGBA8888
        else image.convertToFormat(QImage.Format.Format_RGBA8888)
    )
    width = rgba.width()
    height = rgba.height()
    stride = rgba.bytesPerLine()
    bits = rgba.constBits()
    data = bytes(bits.asstring(rgba.sizeInBytes())) if bits is not None else b""
    return rgba, data, width, height, stride


def qimage_to_rgba_numpy(image: QImage) -> Any:
    """Return a contiguous ``(H, W, 4)`` uint8 NumPy array copy of ``image``."""

    import numpy as np

    _, raw, width, height, stride = qimage_rgba_view(image)
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((height, stride))
    return np.ascontiguousarray(arr[:, : width * 4].reshape((height, width, 4)).copy())


def rgba_numpy_to_qimage(arr: Any) -> QImage:
    """Convert a ``(H, W, 4)`` uint8 NumPy array into a standalone RGBA8888 QImage."""

    import numpy as np

    height, width = int(arr.shape[0]), int(arr.shape[1])
    buf = np.ascontiguousarray(arr, dtype=np.uint8)
    return QImage(buf.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
