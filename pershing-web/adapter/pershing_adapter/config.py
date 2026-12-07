"""Config contract between the Pershing panel, the adapter CLI, and the Loom plugin.

The panel invokes the adapter CLI with explicit arguments; the CLI serializes
everything the Loom hook subprocess needs into env vars so the subprocess has
one clean source of configuration. Nothing here reaches the LLM or any third
party — it's all local plumbing.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field, HttpUrl, field_validator


class AdapterConfig(BaseModel):
    """Everything the adapter needs for one run.

    `target_url` is the page the operator wants to capture (one URL per target;
    the Loom plan is derived from it).

    `slug` is the Pershing target slug — it becomes the serving path prefix and
    the identifier threaded through `meta.json` and the capture endpoint.

    `capture_endpoint` is the URL the rewritten forms will submit to; typically
    `http(s)://<pershing-host>/<slug>/__capture__`. It must be served by
    Pershing's own `api/capture.php`.

    `target_host` is the hostname of `target_url`; cached so hooks can decide
    quickly whether a URL belongs to the site being captured.

    `out_dir` is the target directory under `targets/<slug>/` where the WACZ,
    the snapshot, and the Pershing-side meta.json live.

    `log_path` receives one JSON record per hook event for debugging.
    """

    target_url: HttpUrl
    slug: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    capture_endpoint: HttpUrl
    out_dir: Path
    log_path: Path

    model_config = {"extra": "forbid"}

    @property
    def target_host(self) -> str:
        return self.target_url.host or ""

    @field_validator("out_dir", "log_path", mode="before")
    @classmethod
    def _as_path(cls, v: object) -> Path:
        return Path(v) if not isinstance(v, Path) else v

    # ---------- env ser/deser ----------

    ENV_PREFIX: ClassVar[str] = "PERSHING_ADAPTER_"

    def to_env(self) -> dict[str, str]:
        """Serialize for the Loom hook subprocess."""
        return {
            f"{self.ENV_PREFIX}TARGET_URL": str(self.target_url),
            f"{self.ENV_PREFIX}SLUG": self.slug,
            f"{self.ENV_PREFIX}CAPTURE_ENDPOINT": str(self.capture_endpoint),
            f"{self.ENV_PREFIX}OUT_DIR": str(self.out_dir),
            f"{self.ENV_PREFIX}LOG_PATH": str(self.log_path),
        }

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> AdapterConfig:
        env = env if env is not None else dict(os.environ)
        missing = [
            k for k in (
                "TARGET_URL", "SLUG", "CAPTURE_ENDPOINT", "OUT_DIR", "LOG_PATH",
            ) if f"{cls.ENV_PREFIX}{k}" not in env
        ]
        if missing:
            raise RuntimeError(f"adapter env missing: {missing}")
        return cls(
            target_url=env[f"{cls.ENV_PREFIX}TARGET_URL"],
            slug=env[f"{cls.ENV_PREFIX}SLUG"],
            capture_endpoint=env[f"{cls.ENV_PREFIX}CAPTURE_ENDPOINT"],
            out_dir=env[f"{cls.ENV_PREFIX}OUT_DIR"],
            log_path=env[f"{cls.ENV_PREFIX}LOG_PATH"],
        )
