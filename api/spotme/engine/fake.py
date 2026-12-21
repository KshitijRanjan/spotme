"""Deterministic, controllable face engine for tests."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping

import numpy as np
from PIL import Image

from spotme.engine.base import EMBEDDING_DIM, FaceEmbedding, sort_by_area

FaceSource = Mapping[Hashable, list[FaceEmbedding]] | Callable[[Image.Image], list[FaceEmbedding]]


def seeded_vector(seed: int) -> np.ndarray:
    """Deterministic unit float32 vector of length 512 derived from an integer seed."""
    rng = np.random.default_rng(seed)
    v = rng.standard_normal(EMBEDDING_DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def image_key(image: Image.Image) -> tuple[int, int]:
    """Default mapping key for an image: its (width, height)."""
    return image.size


class FakeEngine:
    """FaceEngine whose output is fully controlled by the test.

    `faces` is either a callable `image -> list[FaceEmbedding]`, or a mapping looked up by
    `key(image)` (default: the image's `(width, height)`); unknown keys give `[]`.
    Output is always sorted by area, largest first. `ready` is a plain settable attribute.
    """

    def __init__(
        self,
        faces: FaceSource,
        *,
        key: Callable[[Image.Image], Hashable] = image_key,
        ready: bool = True,
    ) -> None:
        self._faces = faces
        self._key = key
        self.ready = ready
        self.calls = 0

    def embed_faces(self, image: Image.Image) -> list[FaceEmbedding]:
        self.calls += 1
        if callable(self._faces):
            found = self._faces(image)
        else:
            found = self._faces.get(self._key(image), [])
        return sort_by_area(list(found))
