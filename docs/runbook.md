# SpotMe runbook

## Face model licences

Every model file must permit commercial use; InsightFace pretrained weights are not allowed.
Verified 2026-12-21 — full table (URLs, sha256, licences, excluded files) in
`api/models/MODELS.md`.

| File | Licence |
|---|---|
| YuNet `face_detection_yunet_2023mar.onnx` (detector) | MIT |
| AuraFace v1 `glintr100.onnx` (recogniser) | Apache-2.0 |

Download/verify: `cd api && .venv/bin/python -m spotme.engine.onnx_engine`.
