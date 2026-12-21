# Face model files

Weights are not committed. Download and verify them with:

```bash
cd api && .venv/bin/python -m spotme.engine.onnx_engine        # into api/models/
```

URLs and sha256 values are pinned in `spotme/engine/onnx_engine.py` (`MODEL_FILES`);
`download_models()` rejects any file whose sha256 differs. URLs point at fixed commits.

| File (local name) | Role | Source URL (pinned commit) | sha256 | Licence |
|---|---|---|---|---|
| `face_detection_yunet_2023mar.onnx` | Face detector + 5 landmarks (YuNet, 640x640 input) | https://huggingface.co/opencv/face_detection_yunet/resolve/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | MIT (OpenCV Zoo / libfacedetection, Shiqi Yu) — permits commercial use |
| `auraface_glintr100.onnx` (upstream name `glintr100.onnx`) | Face recogniser, 512-d embedding (AuraFace v1, ResNet100 ArcFace) | https://huggingface.co/fal/AuraFace-v1/resolve/af6d057c9b0ec4071d4c49c80e3539258798b609/glintr100.onnx | `a7933ea5330113b01c9b60351d8f4c33003f145d8470ac5f0e52ee2effe25c60` | Apache-2.0 (fal.ai; model card states trained on commercially usable data) — permits commercial use |

Alignment is plain code (5-point similarity transform to the ArcFace 112x112 template), no
model file.

## Files deliberately NOT used

The `fal/AuraFace-v1` repo also contains `scrfd_10g_bnkps.onnx`, `1k3d68.onnx`,
`2d106det.onnx` and `genderage.onnx`. Their sha256 values are byte-identical to the
InsightFace `antelopev2` pack (checked against a mirror, e.g. `DIAMONIK7777/antelopev2`):

| File | sha256 |
|---|---|
| scrfd_10g_bnkps.onnx | `5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91` |
| 1k3d68.onnx | `df5c06b8a0c12e422b2ed8947b8869faa4105387f199c477af038aa01f9a45cc` |
| 2d106det.onnx | `f001b856447c413801ef5c42091ed0cd516fcd21f2d6b79635b1e733a7109dbf` |
| genderage.onnx | `4fde69b1c810857b88c64a335084f1c3fe8f01246c9a191b48c7bb756d6652fb` |

InsightFace pretrained weights are licensed for non-commercial research only, so the repo's
Apache-2.0 tag cannot be relied on for them. Only `glintr100.onnx` differs from antelopev2
(antelopev2's is `4ab1d643...`), i.e. it is AuraFace's own retrained weights.

## Notes

- YuNet was trained on WIDER FACE; the released weights are MIT. AuraFace's training data
  is described by fal as commercially licensed. Neither claim was independently audited.
- Checked 2026-12-21.
