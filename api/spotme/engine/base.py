"""Face engine interface shared by the real (ONNX) and fake engines."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np
from PIL import Image

EMBEDDING_DIM = 512


@dataclass(frozen=True, eq=False)
class FaceEmbedding:
    """One detected face: L2-normalised float32 vector (len 512) and box area in pixels."""

    vector: np.ndarray
    area: float

    def __post_init__(self) -> None:
        v = np.asarray(self.vector, dtype=np.float32).reshape(-1)
        if v.shape != (EMBEDDING_DIM,):
            raise ValueError(f"embedding must have length {EMBEDDING_DIM}, got {v.shape}")
        norm = float(np.linalg.norm(v))
        if not np.isfinite(norm) or norm == 0.0:
            raise ValueError("embedding must be finite and non-zero")
        object.__setattr__(self, "vector", v / norm)
        object.__setattr__(self, "area", float(self.area))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FaceEmbedding):
            return NotImplemented
        return self.area == other.area and np.array_equal(self.vector, other.vector)

    __hash__ = None  # type: ignore[assignment]


@runtime_checkable
class FaceEngine(Protocol):
    """Detects faces in an RGB image and embeds each one.

    `embed_faces` returns faces sorted by `area` descending, or `[]` when no face is found.
    `ready` is False until the engine can serve requests.
    """

    ready: bool

    def embed_faces(self, image: Image.Image) -> list[FaceEmbedding]: ...


def sort_by_area(faces: list[FaceEmbedding]) -> list[FaceEmbedding]:
    return sorted(faces, key=lambda f: f.area, reverse=True)
