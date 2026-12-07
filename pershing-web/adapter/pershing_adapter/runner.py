"""End-to-end runner: `clone(url, slug, out_dir)` → Pershing target directory.

Builds a minimal Loom `ReplayPlan` (one root state, no interactions beyond load),
loads this adapter as a hook plugin, runs capture + build + verify, then writes
Pershing's `meta.json`. Returns a `RunResult` with paths and the derived /
zero-external flags so the panel can surface them.

For v1 we only produce a single-state snapshot from the root URL. Multi-state
flows (e.g. identifier-first wizards) are a Phase 2+ addition: they'll extend
the plan passed into `capture_plan`, not this runner's shape.
"""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import structlog

from pershing_adapter.config import AdapterConfig
from pershing_adapter.run_meta import write_meta

log = structlog.get_logger()


@dataclass(frozen=True)
class RunResult:
    slug: str
    source_url: str
    out_dir: Path
    snapshot_dir: Path
    manifest_path: Path
    meta_path: Path
    derived: bool
    zero_external: bool
    ok: bool
    resources_captured: int


def clone(
    *,
    url: str,
    slug: str,
    out_dir: Path,
    capture_endpoint: str,
    title: str | None = None,
    extra_allowed_hosts: set[str] | None = None,
    python_bin: str | None = None,
    plugin_timeout: float = 60.0,
) -> RunResult:
    """Capture `url` into `out_dir` using Loom + this adapter.

    `extra_allowed_hosts` lets the operator allow CDNs or font hosts the target
    page depends on, beyond the target host itself. Default-deny for everything
    else is Loom's job.
    """
    from urllib.parse import urlparse

    # Lazy import so the module is importable without Loom (e.g. for test
    # collection); the real call requires Loom installed.
    from loom.capture import EgressPolicy, capture_plan
    from loom.ext import load_plugins
    from loom.schemas.common import AssertionKind
    from loom.schemas.replay_plan import Assertion, ReplayPlan, State
    from loom.snapshot import build_snapshot
    from loom.snapshot.server import SnapshotServer
    from loom.verify import verify_plan

    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        raise ValueError(f"target url has no host: {url!r}")

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cap_dir = out_dir / "cap"
    snap_dir = out_dir / "snap"
    log_path = out_dir / "adapter.log.jsonl"

    cfg = AdapterConfig(
        target_url=url,
        slug=slug,
        capture_endpoint=capture_endpoint,
        out_dir=out_dir,
        log_path=log_path,
    )

    python_bin = python_bin or sys.executable
    # Plugin entry: `python -m pershing_adapter.plugin`, config via env.
    # Loom's PluginRunner doesn't expose a per-plugin env, so we set the config
    # on `os.environ` for the duration of the capture — subprocess inherits
    # on spawn — and restore on the way out. The env vars we set are all under
    # PERSHING_ADAPTER_ so we won't collide with anything else.
    log.info("adapter.start", slug=slug, url=url, out_dir=str(out_dir))

    with _temporarily_set_env(cfg.to_env()):
        hooks = load_plugins(
            [
                {
                    "id": "pershing-adapter",
                    "argv": [python_bin, "-m", "pershing_adapter.plugin"],
                    "timeout": plugin_timeout,
                }
            ],
        )
    try:
        plan = ReplayPlan(
            root_url=url,
            states=[
                State(
                    id="root",
                    reach=[],
                    assertions=[
                        # Something must render — this is the minimum
                        # "the page loaded" check. Operators can broaden it
                        # per-target later.
                        Assertion(kind=AssertionKind.URL_MATCHES, url_pattern=".*"),
                    ],
                )
            ],
        )

        allow = {host} | (extra_allowed_hosts or set())
        cap = capture_plan(
            plan, cap_dir,
            name=slug,
            egress=EgressPolicy(allow),
            hooks=hooks,
        )
        log.info("adapter.capture.done", resources=len(cap.resources), blocked=len(cap.blocked))

        snap = build_snapshot(
            cap.wacz_path, snap_dir,
            root_url=url,
            hooks=hooks,
            resource_metadata=getattr(cap, "resource_metadata", None),
            derived=True,
        )
        log.info(
            "adapter.snapshot.done",
            manifest_derived=snap.manifest.derived,
            assets=len(snap.manifest.assets),
        )

        with SnapshotServer(snap.root) as server:
            report = verify_plan(server, plan, derived=snap.manifest.derived)
        log.info(
            "adapter.verify.done",
            ok=report.ok,
            zero_external=report.zero_external,
            derived=getattr(report, "derived", None),
        )
    finally:
        hooks.close()

    manifest_path = snap.root / "manifest.json"
    meta_path = write_meta(
        out_dir=out_dir,
        slug=slug,
        source_url=url,
        title=title,
        snapshot_dir=snap.root,
        manifest_path=manifest_path,
        derived=bool(snap.manifest.derived),
        zero_external=bool(report.zero_external),
    )

    return RunResult(
        slug=slug,
        source_url=url,
        out_dir=out_dir,
        snapshot_dir=snap.root,
        manifest_path=manifest_path,
        meta_path=meta_path,
        derived=bool(snap.manifest.derived),
        zero_external=bool(report.zero_external),
        ok=bool(report.ok),
        resources_captured=len(cap.resources),
    )


@contextmanager
def _temporarily_set_env(extra: dict[str, str]):
    """Set env vars for the body, restore prior values on exit.

    Used so a hook-plugin subprocess spawned inside the body inherits our
    configuration without permanently mutating the parent's environment.
    """
    saved: dict[str, str | None] = {k: os.environ.get(k) for k in extra}
    os.environ.update(extra)
    try:
        yield
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
