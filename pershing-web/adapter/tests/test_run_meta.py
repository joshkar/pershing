"""`meta.json` writer tests — no Loom involved."""

from __future__ import annotations

import json
from pathlib import Path

from pershing_adapter.run_meta import write_meta


def test_meta_is_written_atomically(tmp_path: Path):
    out = tmp_path / "targets" / "acme"
    snap = out / "snap"
    snap.mkdir(parents=True)
    manifest = snap / "manifest.json"
    manifest.write_text("{}")
    meta_path = write_meta(
        out_dir=out,
        slug="acme",
        source_url="https://app.example.com/login",
        title="ACME Login",
        snapshot_dir=snap,
        manifest_path=manifest,
        derived=True,
        zero_external=True,
    )
    assert meta_path == out / "meta.json"
    assert not (out / "meta.json.tmp").exists()

    data = json.loads(meta_path.read_text())
    assert data["slug"] == "acme"
    assert data["mode"] == "adaptive"
    assert data["engine"] == "loom"
    assert data["loom_snapshot"]["derived"] is True
    assert data["loom_snapshot"]["zero_external"] is True
    # paths are stored relative to out_dir
    assert data["loom_snapshot"]["snapshot_dir"] == "snap"
    assert data["loom_snapshot"]["manifest_path"] == "snap/manifest.json"


def test_meta_falls_back_to_absolute_path_when_outside_base(tmp_path: Path):
    out = tmp_path / "targets" / "acme"
    out.mkdir(parents=True)
    external = tmp_path / "elsewhere"
    external.mkdir()
    manifest = external / "manifest.json"
    manifest.write_text("{}")
    meta_path = write_meta(
        out_dir=out,
        slug="acme",
        source_url="https://a.example",
        title=None,
        snapshot_dir=external,
        manifest_path=manifest,
        derived=False,
        zero_external=True,
    )
    data = json.loads(meta_path.read_text())
    # Relative resolution fails → absolute path kept
    assert data["loom_snapshot"]["snapshot_dir"] == str(external.resolve())
    assert data["loom_snapshot"]["manifest_path"] == str(manifest.resolve())
