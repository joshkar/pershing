"""Env round-trip for the adapter config."""

from __future__ import annotations

from pathlib import Path

import pytest

from pershing_adapter.config import AdapterConfig


def _sample(tmp_path: Path) -> AdapterConfig:
    return AdapterConfig(
        target_url="https://app.example.com/login",
        slug="acme",
        capture_endpoint="https://pershing.example/__capture__",
        out_dir=tmp_path / "out",
        log_path=tmp_path / "out" / "log.jsonl",
    )


def test_env_roundtrip(tmp_path):
    cfg = _sample(tmp_path)
    env = cfg.to_env()
    cfg2 = AdapterConfig.from_env(env)
    assert str(cfg2.target_url) == str(cfg.target_url)
    assert cfg2.slug == cfg.slug
    assert str(cfg2.capture_endpoint) == str(cfg.capture_endpoint)
    assert cfg2.out_dir == cfg.out_dir
    assert cfg2.log_path == cfg.log_path


def test_target_host_derived(tmp_path):
    cfg = _sample(tmp_path)
    assert cfg.target_host == "app.example.com"


def test_from_env_missing_raises(tmp_path):
    with pytest.raises(RuntimeError, match="adapter env missing"):
        AdapterConfig.from_env({})


def test_slug_validation():
    with pytest.raises(Exception):
        AdapterConfig(
            target_url="https://a.example",
            slug="UPPER-CASE",  # must be [a-z0-9_-]
            capture_endpoint="https://p.example/c",
            out_dir=Path("/tmp/x"),
            log_path=Path("/tmp/x/log"),
        )
