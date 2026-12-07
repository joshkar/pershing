"""Write Pershing's `targets/<slug>/meta.json` from a completed Loom run.

The Pershing panel has always stored one JSON per target describing what it is
(slug, title, created_at, source URL, engine mode, …). Adaptive targets add two
fields so the router and the panel UI know how to serve them:

* `mode: "adaptive"` — distinguishes from legacy `classic` targets served by
  `lib/cloner.php`; the router uses this to pick the serving path.
* `loom_snapshot` — `{snapshot_dir, manifest_path, derived, zero_external}` so
  the operator UI can show the integrity banner ("byte-faithful" vs "derived
  by adapter") and the router can locate the archive to reverse-proxy.

Writes are atomic (temp + rename) so the panel never sees half-written JSON.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def write_meta(
    out_dir: Path,
    slug: str,
    source_url: str,
    title: str | None,
    snapshot_dir: Path,
    manifest_path: Path,
    derived: bool,
    zero_external: bool,
    pywb_collection: str = "snapshot",
) -> Path:
    """Write (or update) `out_dir/meta.json` atomically.

    `snapshot_dir` and `manifest_path` are stored as paths **relative to
    `out_dir`** so the file stays portable if the operator moves the target
    directory.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "slug": slug,
        "title": title or slug,
        "source_url": source_url,
        "mode": "adaptive",
        "engine": "loom",
        "created_at": int(time.time()),
        "loom_snapshot": {
            "snapshot_dir": _rel(snapshot_dir, out_dir),
            "manifest_path": _rel(manifest_path, out_dir),
            "derived": bool(derived),
            "zero_external": bool(zero_external),
            "pywb_collection": pywb_collection,
        },
    }
    meta_path = out_dir / "meta.json"
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, meta_path)
    return meta_path


def _rel(path: Path, base: Path) -> str:
    """Return `path` relative to `base` where possible; falls back to abs."""
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        return str(path.resolve())
