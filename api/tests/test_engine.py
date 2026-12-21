from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from spotme.engine import FaceEmbedding, FaceEngine, FakeEngine, seeded_vector
from spotme.engine.onnx_engine import MODEL_FILES, OnnxEngine, models_present

MODEL_DIR = Path(__file__).resolve().parents[1] / "models"
FIXTURES = Path(__file__).parent / "fixtures" / "faces"

needs_model = pytest.mark.skipif(
    not models_present(MODEL_DIR), reason="model weights absent (run download_models)"
)


def _image(color=(128, 128, 128)) -> Image.Image:
    return Image.new("RGB", (64, 64), color)


def _fixture(name: str) -> Image.Image:
    return Image.open(FIXTURES / name).convert("RGB")


@pytest.fixture(scope="module")
def onnx_engine() -> OnnxEngine:
    engine = OnnxEngine(MODEL_DIR)
    engine.load()
    return engine


# --- fake engine --------------------------------------------------------------


def test_fake_engine_sorted_by_area():
    small = FaceEmbedding(seeded_vector(1), area=10.0)
    big = FaceEmbedding(seeded_vector(2), area=500.0)
    engine = FakeEngine(lambda _img: [small, big])
    faces = engine.embed_faces(_image())
    assert [f.area for f in faces] == [500.0, 10.0]


def test_fake_engine_mapping_by_image_size_and_default_empty():
    img_a = Image.new("RGB", (10, 10))
    face = FaceEmbedding(seeded_vector(3), area=1.0)
    engine = FakeEngine({(10, 10): [face]})
    assert engine.embed_faces(img_a) == [face]
    assert engine.embed_faces(Image.new("RGB", (11, 11))) == []


def test_fake_engine_ready_settable_and_protocol():
    engine = FakeEngine({})
    assert engine.ready is True
    engine.ready = False
    assert engine.ready is False
    assert isinstance(engine, FaceEngine)


def test_seeded_vector_deterministic_and_distinct():
    assert np.array_equal(seeded_vector(7), seeded_vector(7))
    assert not np.array_equal(seeded_vector(7), seeded_vector(8))


def test_face_embedding_rejects_bad_vector():
    with pytest.raises(ValueError):
        FaceEmbedding(np.ones(10, dtype=np.float32), area=1.0)


@pytest.mark.parametrize(
    "engine_name", ["fake", pytest.param("onnx", marks=[pytest.mark.model, needs_model])]
)
def test_embeddings_are_unit_length(engine_name, request):
    if engine_name == "fake":
        engine = FakeEngine(lambda _img: [FaceEmbedding(seeded_vector(5), area=3.0)])
        img = _image()
    else:
        engine = request.getfixturevalue("onnx_engine")
        img = _fixture("biden_2021.jpg")
    faces = engine.embed_faces(img)
    assert faces, "expected at least one face"
    for f in faces:
        assert f.vector.dtype == np.float32
        assert f.vector.shape == (512,)
        assert abs(float(np.linalg.norm(f.vector)) - 1.0) < 1e-4


# --- onnx engine --------------------------------------------------------------


def test_onnx_engine_not_ready_before_load(tmp_path):
    engine = OnnxEngine(tmp_path)
    assert engine.ready is False
    assert isinstance(engine, FaceEngine)
    with pytest.raises(RuntimeError):
        engine.embed_faces(_image())


def test_model_files_pinned_with_sha256():
    assert MODEL_FILES, "no pinned model files"
    for spec in MODEL_FILES:
        assert spec.url.startswith("https://")
        assert len(spec.sha256) == 64


@pytest.mark.model
@needs_model
def test_onnx_no_face_returns_empty(onnx_engine):
    assert onnx_engine.embed_faces(Image.new("RGB", (320, 240), (40, 90, 160))) == []


@pytest.mark.model
@needs_model
def test_onnx_deterministic(onnx_engine):
    img = _fixture("obama_2012.jpg")
    a = onnx_engine.embed_faces(img)[0].vector
    b = onnx_engine.embed_faces(img)[0].vector
    assert np.allclose(a, b, atol=1e-6)


@pytest.mark.model
@needs_model
def test_onnx_same_person_closer_than_different(onnx_engine):
    same_a = onnx_engine.embed_faces(_fixture("biden_2013.jpg"))[0].vector
    same_b = onnx_engine.embed_faces(_fixture("biden_2021.jpg"))[0].vector
    other = onnx_engine.embed_faces(_fixture("obama_2012.jpg"))[0].vector
    same_sim = float(same_a @ same_b)
    diff_sim = min(float(same_a @ other), float(same_b @ other))
    assert same_sim > diff_sim + 0.2, (same_sim, diff_sim)


@pytest.mark.model
@needs_model
def test_onnx_multiple_faces_largest_first(onnx_engine):
    big = _fixture("biden_2021.jpg")
    small = _fixture("obama_2012.jpg").resize((240, 300))
    canvas = Image.new("RGB", (720, 600))
    canvas.paste(big, (0, 0))
    canvas.paste(small, (480, 0))
    faces = onnx_engine.embed_faces(canvas)
    assert len(faces) == 2
    assert faces[0].area > faces[1].area
    alone_big = onnx_engine.embed_faces(big)[0].vector
    assert float(faces[0].vector @ alone_big) > 0.8


def test_download_models_verifies_sha256(tmp_path, monkeypatch):
    import hashlib

    from spotme.engine import onnx_engine as oe

    src = tmp_path / "src.bin"
    src.write_bytes(b"weights")
    good = hashlib.sha256(b"weights").hexdigest()
    out = tmp_path / "models"

    monkeypatch.setattr(oe, "MODEL_FILES", (oe.ModelFile("m.onnx", src.as_uri(), good, "MIT"),))
    oe.download_models(out)
    assert (out / "m.onnx").read_bytes() == b"weights"

    monkeypatch.setattr(
        oe, "MODEL_FILES", (oe.ModelFile("bad.onnx", src.as_uri(), "0" * 64, "MIT"),)
    )
    with pytest.raises(RuntimeError, match="sha256 mismatch"):
        oe.download_models(out)
    assert not (out / "bad.onnx").exists()
    assert not list(out.glob("*.part"))


def test_download_models_uses_timeout_and_world_readable_mode(tmp_path, monkeypatch):
    import hashlib
    import stat

    from spotme.engine import onnx_engine as oe

    src = tmp_path / "src.bin"
    src.write_bytes(b"weights")
    good = hashlib.sha256(b"weights").hexdigest()
    monkeypatch.setattr(oe, "MODEL_FILES", (oe.ModelFile("m.onnx", src.as_uri(), good, "MIT"),))
    seen = {}
    real = oe.urllib.request.urlopen

    def spy(url, *a, **kw):
        seen.update(kw)
        return real(url, *a, **kw)

    monkeypatch.setattr(oe.urllib.request, "urlopen", spy)
    oe.download_models(tmp_path / "models")
    assert seen.get("timeout") == oe.DOWNLOAD_TIMEOUT == 60
    # baked into the image as root, read by a non-root user: must not stay mkstemp's 0600
    assert stat.S_IMODE((tmp_path / "models" / "m.onnx").stat().st_mode) == 0o644


@pytest.mark.model
@needs_model
def test_onnx_larger_det_max_side_finds_small_face_in_big_group_photo():
    face = _fixture("obama_2012.jpg").resize((140, 175))
    canvas = Image.new("RGB", (2560, 1920), (90, 110, 100))
    canvas.paste(face, (1900, 1300))
    default = OnnxEngine(MODEL_DIR)
    default.load()
    wide = OnnxEngine(MODEL_DIR, det_max_side=1280)
    wide.load()
    assert default.det_max_side == 640
    assert default.embed_faces(canvas) == []  # face shrinks to ~35px at 640
    found = wide.embed_faces(canvas)
    assert len(found) == 1
    solo = default.embed_faces(_fixture("obama_2012.jpg"))[0].vector
    assert float(found[0].vector @ solo) > 0.5


@pytest.mark.model
@needs_model
def test_onnx_tiled_detection_matches_default_on_small_images(onnx_engine):
    img = _fixture("biden_2021.jpg")
    wide = OnnxEngine(MODEL_DIR, det_max_side=1280)
    wide.load()
    a = onnx_engine.embed_faces(img)[0].vector
    b = wide.embed_faces(img)[0].vector
    assert float(a @ b) > 0.8


@pytest.mark.model
@needs_model
def test_onnx_large_face_straddling_tile_seam_is_one_face():
    solo_img = _fixture("obama_2012.jpg")
    face = solo_img.resize((1100, 1375))  # the face itself is ~550px, wider than the tile overlap
    canvas = Image.new("RGB", (2560, 1920), (90, 110, 100))
    canvas.paste(face, (500, 100))  # spans the seam between detection tiles
    wide = OnnxEngine(MODEL_DIR, det_max_side=1280)
    wide.load()
    default = OnnxEngine(MODEL_DIR)
    default.load()
    found = wide.embed_faces(canvas)
    assert len(found) == 1
    solo = default.embed_faces(solo_img)[0].vector
    assert float(found[0].vector @ solo) > 0.9


def test_drop_inner_edge_detections_keeps_image_border_boxes():
    from spotme.engine.onnx_engine import drop_inner_edge

    # boxes in tile coords; tile at x0=480 of a 1280-wide image: both side edges are inner
    boxes = np.array(
        [
            [0.0, 100, 80, 200],  # touches inner left edge -> dropped
            [40.0, 100, 120, 200],  # interior -> kept
            [580.0, 100, 640, 200],  # touches inner right edge -> dropped
        ]
    )
    keep = drop_inner_edge(boxes, x0=480, y0=0, tile=640, image_wh=(1280, 640), margin=2)
    assert keep.tolist() == [False, True, False]
    # tile touching the image border: a box at the border is kept
    border = np.array([[0.0, 10, 50, 60]])
    assert drop_inner_edge(
        border, x0=0, y0=0, tile=640, image_wh=(1280, 640), margin=2
    ).tolist() == [True]


def test_merge_detections_nms_across_passes():
    from spotme.engine.onnx_engine import merge_detections

    b1 = np.array([[0.0, 0, 100, 100]])
    k1 = np.zeros((1, 5, 2))
    b2 = np.array([[5.0, 5, 105, 105], [500.0, 500, 560, 560]])
    k2 = np.ones((2, 5, 2))
    boxes, kps, scores = merge_detections(
        [(b1, k1, np.array([0.9])), (b2, k2, np.array([0.8, 0.95]))], nms_threshold=0.3
    )
    assert scores.tolist() == [0.95, 0.9]
    assert boxes.shape == (2, 4) and kps.shape == (2, 5, 2)
    empty = merge_detections([], nms_threshold=0.3)
    assert len(empty[0]) == 0
