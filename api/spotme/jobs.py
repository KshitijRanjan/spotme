"""Starting import jobs from the API.

`CloudRunJobRunner` executes the Cloud Run Job (same image, `spotme import-drive <slug>
--job-id <id>`) through the Cloud Run Admin API v2, authenticated with the service account
token from the metadata server. `FakeJobRunner` is a test double only: production wiring
never falls back to it (no runner configured = admin sync answers 503).

Errors never carry response bodies, tokens or URLs: callers may surface them.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from typing import Protocol, runtime_checkable

import httpx

RUN_API = "https://run.googleapis.com/v2"
METADATA_TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)
JOB_NAME_RE = re.compile(r"^projects/[a-z0-9-]+/locations/[a-z0-9-]+/jobs/[a-z0-9-]+$")
METADATA_TIMEOUT = httpx.Timeout(3.0)
RUN_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
TOKEN_EARLY_REFRESH = 60.0  # seconds before expiry a cached token is replaced


class JobStartError(Exception):
    """The import job could not be started. Message is fixed and secret-free."""


@runtime_checkable
class JobRunner(Protocol):
    def run_import(self, slug: str, job_id: str) -> None: ...


class FakeJobRunner:
    """Test double: records (slug, job_id); raises `fail_with` (after recording) if set."""

    def __init__(self, fail_with: BaseException | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail_with = fail_with

    def run_import(self, slug: str, job_id: str) -> None:
        self.calls.append((slug, job_id))
        if self.fail_with is not None:
            raise self.fail_with


class MetadataTokenProvider:
    """Access token of the instance's service account, cached until 60 s before expiry."""

    def __init__(self, transport: httpx.BaseTransport | None = None, clock=time.monotonic):
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires = 0.0

    def __repr__(self) -> str:
        return "MetadataTokenProvider()"

    def __call__(self) -> str:
        with self._lock:
            now = self._clock()
            if self._token is not None and now < self._expires - TOKEN_EARLY_REFRESH:
                return self._token
            token, expires_in = self._fetch()
            self._token, self._expires = token, now + expires_in
            return token

    def _fetch(self) -> tuple[str, float]:
        try:
            with httpx.Client(
                transport=self._transport, timeout=METADATA_TIMEOUT, follow_redirects=False
            ) as client:
                resp = client.get(METADATA_TOKEN_URL, headers={"Metadata-Flavor": "Google"})
            if resp.status_code != 200:
                raise JobStartError(
                    f"metadata token request failed (HTTP {resp.status_code})"
                ) from None
            data = resp.json()
            token = data.get("access_token") if isinstance(data, dict) else None
            expires_in = data.get("expires_in") if isinstance(data, dict) else None
            if (
                not isinstance(token, str)
                or not token
                or isinstance(expires_in, bool)
                or not isinstance(expires_in, int | float)
            ):
                raise JobStartError("metadata token response malformed") from None
            return token, float(expires_in)
        except JobStartError:
            raise
        except Exception as e:
            raise JobStartError(f"metadata token request failed ({type(e).__name__})") from None


class CloudRunJobRunner:
    """Runs `spotme import-drive` as an execution of a Cloud Run Job."""

    def __init__(
        self,
        job_name: str,
        token_provider: Callable[[], str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not isinstance(job_name, str) or not JOB_NAME_RE.fullmatch(job_name):
            raise ValueError(
                "CLOUD_RUN_IMPORT_JOB must look like projects/<p>/locations/<l>/jobs/<job>"
            )
        self.job_name = job_name
        self._transport = transport
        self._token_provider = token_provider or MetadataTokenProvider(transport)

    def __repr__(self) -> str:
        return f"CloudRunJobRunner({self.job_name!r})"

    @staticmethod
    def _args(slug: str, job_id: str) -> list[str]:
        if slug.startswith("-"):
            # argparse would read a leading-dash slug as an option: end options first.
            return ["import-drive", "--job-id", job_id, "--", slug]
        return ["import-drive", slug, "--job-id", job_id]

    def run_import(self, slug: str, job_id: str) -> None:
        try:
            token = self._token_provider()
        except JobStartError:
            raise
        except Exception as e:
            raise JobStartError(f"could not get an access token ({type(e).__name__})") from None
        body = {"overrides": {"containerOverrides": [{"args": self._args(slug, job_id)}]}}
        try:
            with httpx.Client(
                transport=self._transport, timeout=RUN_TIMEOUT, follow_redirects=False
            ) as client:
                resp = client.post(
                    f"{RUN_API}/{self.job_name}:run",
                    json=body,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except Exception as e:
            raise JobStartError(f"job run request failed ({type(e).__name__})") from None
        if not 200 <= resp.status_code < 300:
            raise JobStartError(f"job run request failed (HTTP {resp.status_code})") from None
