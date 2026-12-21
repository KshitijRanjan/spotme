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

## R2 bucket CORS

The web app downloads originals straight from the R2 public bucket in the browser
(for "Download all"), which is a cross-origin request. The bucket needs this CORS rule
(replace the origins with the real web origin(s); keep `http://localhost:3000` only for dev):

```json
[
  {
    "AllowedOrigins": ["https://<your-web-origin>", "http://localhost:3000"],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["Content-Length"],
    "MaxAgeSeconds": 3600
  }
]
```

Apply it either way:

- Cloudflare dashboard: R2 -> the bucket -> Settings -> CORS policy -> Add/Edit -> paste the rule.
- S3 API / wrangler: save the rule as `cors.json` and run
  `aws s3api put-bucket-cors --bucket <bucket> --endpoint-url https://<account-id>.r2.cloudflarestorage.com --cors-configuration '{"CORSRules": <contents of cors.json>}'`
  (or `npx wrangler r2 bucket cors set <bucket> --file cors.json`).

Notes: the web code fetches originals with `mode: "cors"` and `credentials: "omit"`; the
rule therefore needs no `AllowCredentials`. Without this rule "Download all" fails for every
photo and the app shows its "couldn't download" error.
