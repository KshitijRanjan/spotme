"""Real face engine: YuNet detector -> 5-point similarity alignment -> AuraFace embedding.

Both model files are permissively licensed (see api/models/MODELS.md). InsightFace
pretrained weights are deliberately NOT used (non-commercial licence).
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from spotme.engine.base import FaceEmbedding, sort_by_area


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    sha256: str
    licence: str


DETECTOR = ModelFile(
    name="face_detection_yunet_2023mar.onnx",
    url=(
        "https://huggingface.co/opencv/face_detection_yunet/resolve/"
        "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx"
    ),
    sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    licence="MIT",
)
RECOGNISER = ModelFile(
    name="auraface_glintr100.onnx",
    url=(
        "https://huggingface.co/fal/AuraFace-v1/resolve/"
        "af6d057c9b0ec4071d4c49c80e3539258798b609/glintr100.onnx"
    ),
    sha256="a7933ea5330113b01c9b60351d8f4c33003f145d8470ac5f0e52ee2effe25c60",
    licence="Apache-2.0",
)
MODEL_FILES: tuple[ModelFile, ...] = (DETECTOR, RECOGNISER)
DOWNLOAD_TIMEOUT = 60  # seconds per socket operation (connect / each read)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def models_present(model_dir: Path) -> bool:
    return all((Path(model_dir) / m.name).is_file() for m in MODEL_FILES)


def download_models(model_dir: Path) -> None:
    """Download every pinned model file into `model_dir`, verifying sha256.

    Existing files with the right hash are kept; a hash mismatch raises and leaves no file.
    Files end up mode 0644 (the Docker image downloads as root and runs as a non-root user).
    """
    model_dir = Path(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    for spec in MODEL_FILES:
        dest = model_dir / spec.name
        if dest.is_file() and _sha256(dest) == spec.sha256:
            continue
        fd, tmp_name = tempfile.mkstemp(dir=model_dir, suffix=".part")
        tmp = Path(tmp_name)
        try:
            with (
                os.fdopen(fd, "wb") as out,
                urllib.request.urlopen(spec.url, timeout=DOWNLOAD_TIMEOUT) as resp,  # noqa: S310
            ):
                while chunk := resp.read(1 << 20):
                    out.write(chunk)
            digest = _sha256(tmp)
            if digest != spec.sha256:
                raise RuntimeError(f"sha256 mismatch for {spec.name}: {digest}")
            tmp.chmod(0o644)  # mkstemp creates 0600
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)


# ArcFace canonical 5-point template for 112x112 crops
# (image-left eye, image-right eye, nose, image-left mouth corner, image-right mouth corner).
_ARCFACE_TEMPLATE = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float64,
)

_DET_SIZE = 640
_EDGE_MARGIN = 2.0  # px: a box this close to an inner tile edge counts as touching it
_TILE_OVERLAP = 160  # px between neighbouring detection tiles (larger than a small face)
_STRIDES = (8, 16, 32)


def _similarity_transform(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Least-squares similarity transform (Umeyama) mapping src -> dst; returns 2x3 matrix."""
    src_mean, dst_mean = src.mean(axis=0), dst.mean(axis=0)
    src_c, dst_c = src - src_mean, dst - dst_mean
    cov = dst_c.T @ src_c / len(src)
    u, s, vt = np.linalg.svd(cov)
    d = np.ones(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        d[-1] = -1
    rot = u @ np.diag(d) @ vt
    var_src = (src_c**2).sum() / len(src)
    scale = (s * d).sum() / var_src
    t = dst_mean - scale * rot @ src_mean
    return np.hstack([scale * rot, t[:, None]])


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= iou_threshold]
    return keep


def drop_inner_edge(
    boxes: np.ndarray, x0: int, y0: int, tile: int, image_wh: tuple[int, int], margin: float
) -> np.ndarray:
    """Boolean keep-mask for boxes in tile coordinates.

    A box is dropped when it touches a tile edge that is not also the image border, since the
    face may continue into the neighbouring tile and the box is then truncated.
    """
    iw, ih = image_wh
    left = (boxes[:, 0] <= margin) & (x0 > 0)
    top = (boxes[:, 1] <= margin) & (y0 > 0)
    right = (boxes[:, 2] >= tile - margin) & (x0 + tile < iw)
    bottom = (boxes[:, 3] >= tile - margin) & (y0 + tile < ih)
    return ~(left | top | right | bottom)


def merge_detections(
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]], nms_threshold: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Concatenate (boxes, landmarks, scores) from several passes and apply one NMS."""
    parts = [p for p in parts if len(p[0])]
    if not parts:
        return np.zeros((0, 4)), np.zeros((0, 5, 2)), np.zeros(0)
    boxes = np.concatenate([p[0] for p in parts])
    kps = np.concatenate([p[1] for p in parts])
    scores = np.concatenate([p[2] for p in parts])
    keep = _nms(boxes, scores, nms_threshold)
    return boxes[keep], kps[keep], scores[keep]


class OnnxEngine:
    """FaceEngine backed by ONNX Runtime. Call `load()` before `embed_faces()`."""

    def __init__(
        self,
        model_dir: Path,
        *,
        score_threshold: float = 0.7,
        nms_threshold: float = 0.3,
        min_face_px: float = 20.0,
        det_max_side: int = _DET_SIZE,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.score_threshold = score_threshold
        self.nms_threshold = nms_threshold
        self.min_face_px = min_face_px
        # <= 640: whole image downscaled into one tile (selfies). > 640: tiled detection at
        # up to this longest side (bulk indexing of group photos).
        self.det_max_side = det_max_side
        self.ready = False
        self._det = None
        self._rec = None
        self._rec_input = ""
        self._lock = threading.Lock()

    def load(self) -> None:
        import onnxruntime as ort

        for spec in MODEL_FILES:
            if not (self.model_dir / spec.name).is_file():
                raise FileNotFoundError(f"missing model file {self.model_dir / spec.name}")
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        providers = ["CPUExecutionProvider"]
        self._det = ort.InferenceSession(
            str(self.model_dir / DETECTOR.name), sess_options=opts, providers=providers
        )
        self._rec = ort.InferenceSession(
            str(self.model_dir / RECOGNISER.name), sess_options=opts, providers=providers
        )
        self._rec_input = self._rec.get_inputs()[0].name
        self.ready = True

    # -- detection ------------------------------------------------------------

    def _detect_tile(self, tile: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Run the (fixed 640x640) detector on an HxWx3 RGB float tile with H, W <= 640.

        Returns (boxes[N,4] x1y1x2y2, landmarks[N,5,2], scores[N]) in tile pixels, pre-NMS.
        """
        canvas = np.zeros((_DET_SIZE, _DET_SIZE, 3), dtype=np.float32)
        canvas[: tile.shape[0], : tile.shape[1]] = tile
        blob = canvas[:, :, ::-1].transpose(2, 0, 1)[None].copy()  # RGB -> BGR, NCHW, 0..255
        outs = dict(
            zip(
                [o.name for o in self._det.get_outputs()],
                self._det.run(None, {"input": blob}),
                strict=True,
            )
        )

        all_boxes, all_kps, all_scores = [], [], []
        for stride in _STRIDES:
            cols = _DET_SIZE // stride
            cls = np.clip(outs[f"cls_{stride}"][0, :, 0], 0, 1)
            obj = np.clip(outs[f"obj_{stride}"][0, :, 0], 0, 1)
            score = np.sqrt(cls * obj)
            idx = np.nonzero(score >= self.score_threshold)[0]
            if idx.size == 0:
                continue
            r, c = (idx // cols).astype(np.float32), (idx % cols).astype(np.float32)
            bb = outs[f"bbox_{stride}"][0, idx]
            cx, cy = (c + bb[:, 0]) * stride, (r + bb[:, 1]) * stride
            bw, bh = np.exp(bb[:, 2]) * stride, np.exp(bb[:, 3]) * stride
            boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], axis=1)
            kp = outs[f"kps_{stride}"][0, idx].reshape(-1, 5, 2)
            kps = np.stack(
                [(kp[:, :, 0] + c[:, None]) * stride, (kp[:, :, 1] + r[:, None]) * stride], axis=2
            )
            all_boxes.append(boxes)
            all_kps.append(kps)
            all_scores.append(score[idx])
        if not all_boxes:
            return np.zeros((0, 4)), np.zeros((0, 5, 2)), np.zeros(0)
        return np.concatenate(all_boxes), np.concatenate(all_kps), np.concatenate(all_scores)

    def _detect(self, image: Image.Image) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Returns (boxes[N,4] x1y1x2y2, landmarks[N,5,2], scores[N]) in original pixels.

        The detector input is fixed at 640x640. Pass 1 always resizes the whole image into one
        tile (good for large faces). With `det_max_side > 640` a second pass scans an image
        resized to at most that longest side with overlapping 640px tiles (finds small faces in
        big group photos); tile detections touching an inner tile edge are dropped because they
        may be truncated. All detections are merged with one NMS.
        """
        w, h = image.size
        scale = _DET_SIZE / max(w, h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        arr = np.asarray(image.resize((nw, nh), Image.BILINEAR), dtype=np.float32)
        b, k, s = self._detect_tile(arr)
        parts = [(b / scale, k / scale, s)]

        if self.det_max_side > _DET_SIZE:
            tscale = min(1.0, self.det_max_side / max(w, h))
            tw, th = max(1, round(w * tscale)), max(1, round(h * tscale))
            if max(tw, th) > _DET_SIZE:  # otherwise pass 1 already covers the image
                arr = np.asarray(image.resize((tw, th), Image.BILINEAR), dtype=np.float32)
                step = _DET_SIZE - _TILE_OVERLAP
                xs = (
                    [0]
                    if tw <= _DET_SIZE
                    else sorted({*range(0, tw - _DET_SIZE, step), tw - _DET_SIZE})
                )
                ys = (
                    [0]
                    if th <= _DET_SIZE
                    else sorted({*range(0, th - _DET_SIZE, step), th - _DET_SIZE})
                )
                for y0 in ys:
                    for x0 in xs:
                        tile = arr[y0 : y0 + _DET_SIZE, x0 : x0 + _DET_SIZE]
                        boxes, kps, scores = self._detect_tile(tile)
                        if len(boxes) == 0:
                            continue
                        keep = drop_inner_edge(boxes, x0, y0, _DET_SIZE, (tw, th), _EDGE_MARGIN)
                        boxes, kps, scores = boxes[keep], kps[keep], scores[keep]
                        off = np.array([x0, y0, x0, y0], dtype=np.float64)
                        parts.append(((boxes + off) / tscale, (kps + off[:2]) / tscale, scores))

        boxes, kps, scores = merge_detections(parts, self.nms_threshold)
        boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, w)
        boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, h)
        return boxes, kps, scores

    # -- alignment + embedding -------------------------------------------------

    @staticmethod
    def _align(image: Image.Image, landmarks: np.ndarray) -> np.ndarray:
        m = _similarity_transform(landmarks.astype(np.float64), _ARCFACE_TEMPLATE)
        inv = np.linalg.inv(np.vstack([m, [0, 0, 1]]))[:2]  # PIL wants output -> input
        crop = image.transform((112, 112), Image.AFFINE, tuple(inv.reshape(-1)), Image.BILINEAR)
        return np.asarray(crop, dtype=np.float32)

    def _embed(self, crops: list[np.ndarray]) -> np.ndarray:
        batch = (np.stack(crops) - 127.5) / 127.5  # RGB, NHWC
        batch = batch.transpose(0, 3, 1, 2).astype(np.float32)
        feats = np.concatenate(
            [self._rec.run(None, {self._rec_input: batch[i : i + 1]})[0] for i in range(len(batch))]
        )
        return feats.astype(np.float32)

    def embed_faces(self, image: Image.Image) -> list[FaceEmbedding]:
        if not self.ready:
            raise RuntimeError("OnnxEngine.load() has not completed")
        image = image.convert("RGB")
        with self._lock:
            boxes, kps, _ = self._detect(image)
            sizes = np.minimum(boxes[:, 2] - boxes[:, 0], boxes[:, 3] - boxes[:, 1])
            keep = sizes >= self.min_face_px
            boxes, kps = boxes[keep], kps[keep]
            if len(boxes) == 0:
                return []
            feats = self._embed([self._align(image, k) for k in kps])
        areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
        return sort_by_area([FaceEmbedding(f, float(a)) for f, a in zip(feats, areas, strict=True)])


if __name__ == "__main__":  # python -m spotme.engine.onnx_engine [model_dir]
    import sys

    target = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "models"
    )
    download_models(target)
    print(f"models ready in {target}")
