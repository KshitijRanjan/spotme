"""Face engine package.

Only the app factory / CLI should import `spotme.engine.onnx_engine`; everything else
depends on the `FaceEngine` protocol exported here.
"""

from spotme.engine.base import EMBEDDING_DIM, FaceEmbedding, FaceEngine
from spotme.engine.fake import FakeEngine, seeded_vector

__all__ = ["EMBEDDING_DIM", "FaceEmbedding", "FaceEngine", "FakeEngine", "seeded_vector"]
