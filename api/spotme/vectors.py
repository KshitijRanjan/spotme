"""Vectors cross the DB boundary as pgvector text literals cast with ``%s::vector``.

This avoids depending on a per-connection type adapter, which cannot be registered on
connections opened before the first ``migrate()`` creates the ``vector`` type.
"""

import numpy as np

from spotme.engine.base import EMBEDDING_DIM


def to_literal(vector: np.ndarray) -> str:
    v = np.asarray(vector, dtype=np.float32).reshape(-1)
    if v.shape != (EMBEDDING_DIM,):
        raise ValueError(f"vector must have length {EMBEDDING_DIM}, got {v.shape}")
    if not np.all(np.isfinite(v)):
        raise ValueError("vector must be finite")
    return "[" + ",".join(repr(float(x)) for x in v) + "]"
