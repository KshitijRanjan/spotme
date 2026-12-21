import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_url: str
    allowed_origins: list[str]
    rate_limit: str
    match_threshold: float  # provisional; calibrated in scripts/calibrate.py
    r2_endpoint_url: str
    r2_access_key_id: str
    r2_secret_access_key: str
    r2_bucket: str
    public_base_url: str
    drive_api_key: str = field(default="", repr=False)  # Google Drive API key (env DRIVE_API_KEY)
    # Shared secret for /admin/* (env ADMIN_SECRET); generate with `openssl rand -hex 32`.
    # Empty or shorter than 32 characters = admin API disabled (every /admin path 404s).
    admin_secret: str = field(default="", repr=False)
    # Cloud Run Job resource name for imports (env CLOUD_RUN_IMPORT_JOB), e.g.
    # projects/<p>/locations/<l>/jobs/spotme-import. Empty = admin sync disabled (503).
    cloud_run_import_job: str = ""
    trust_proxy: bool = False  # honour X-Forwarded-For (env TRUST_PROXY=1)
    trust_proxy_hops: int = 1  # XFF entry this many positions from the right is the client


def get_settings() -> Settings:
    """Read settings from the environment on every call (no caching)."""
    env = os.environ
    origins = [o.strip() for o in env.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    return Settings(
        database_url=env.get("DATABASE_URL", ""),
        allowed_origins=origins,
        rate_limit=env.get("RATE_LIMIT", "10/minute"),
        match_threshold=float(env.get("MATCH_THRESHOLD", "0.4")),
        r2_endpoint_url=env.get("R2_ENDPOINT_URL", ""),
        r2_access_key_id=env.get("R2_ACCESS_KEY_ID", ""),
        r2_secret_access_key=env.get("R2_SECRET_ACCESS_KEY", ""),
        r2_bucket=env.get("R2_BUCKET", ""),
        public_base_url=env.get("PUBLIC_BASE_URL", ""),
        drive_api_key=env.get("DRIVE_API_KEY", ""),
        # Stripped: secrets read from Secret Manager often carry a trailing newline.
        admin_secret=env.get("ADMIN_SECRET", "").strip(),
        cloud_run_import_job=env.get("CLOUD_RUN_IMPORT_JOB", "").strip(),
        trust_proxy=env.get("TRUST_PROXY", "") == "1",
        trust_proxy_hops=max(1, int(env.get("TRUST_PROXY_HOPS", "1"))),
    )
