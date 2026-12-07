"""Loom §11 hook plugin — subprocess entry point for the adapter.

Runs as a long-lived subprocess spawned by Loom's `load_plugins()`. Reads its
config from env vars set by the adapter CLI (`AdapterConfig.from_env()`).

All six §11 hooks are subscribed:

* observe (`on_navigation`, `on_form_detected`, `on_state_captured`) — logged for
  the operator; no side effects
* `on_resource_captured` (pipeline) — adds light metadata (mime) to the manifest
* `post_process_snapshot` (pipeline) — the heavy lifting:
  - scope='index' → injects a small banner script with `__PERSHING_SLUG__`
  - scope='state' → rewrites form actions + inline auth URLs via rewrite.py
* `on_link_rewrite` (first-non-null) — left pass-through for v1 (links are
  per-state navigation; the state's own HTML already got rewritten)

Run: `python -m pershing_adapter.plugin` (reads env). See `__main__.py` for the
operator-facing CLI.
"""

from __future__ import annotations

import json
from typing import Any

from loom.ext.base import serve_hooks

from pershing_adapter.config import AdapterConfig
from pershing_adapter.rewrite import rewrite_html


def _log_event(
    cfg: AdapterConfig,
    hook: str,
    event: dict[str, Any],
    extra: dict | None = None,
) -> None:
    cfg.log_path.parent.mkdir(parents=True, exist_ok=True)
    # Drop any inline html bodies to keep the log small
    safe_event = {k: v for k, v in event.items() if k != "html"}
    if "html" in event:
        safe_event["html_len"] = len(event["html"])
    rec = {"hook": hook, "event": safe_event}
    if extra:
        rec["extra"] = extra
    with cfg.log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def build_hooks(cfg: AdapterConfig) -> dict:
    """Factory used both by the subprocess entry and by tests."""

    def on_navigation(event: dict) -> None:
        _log_event(cfg, "on_navigation", event)
        return None

    def on_form_detected(event: dict) -> None:
        _log_event(cfg, "on_form_detected", event)
        return None

    def on_state_captured(event: dict) -> None:
        _log_event(cfg, "on_state_captured", event)
        return None

    def on_resource_captured(event: dict) -> dict | None:
        _log_event(cfg, "on_resource_captured", event)
        mime = event.get("mime", "")
        return {"metadata": {"mime": mime, "slug": cfg.slug}}

    def post_process_snapshot(event: dict) -> dict | None:
        scope = event.get("scope")
        html = event.get("html", "")
        if scope == "index":
            # One tiny banner the operator UI can read via DOM to confirm the
            # snapshot belongs to this target. No behavioral change.
            script = (
                '<script data-pershing="banner">'
                f'window.__PERSHING_SLUG__ = {json.dumps(cfg.slug)};'
                f'window.__PERSHING_CAPTURE_URL__ = {json.dumps(str(cfg.capture_endpoint))};'
                "</script>"
            )
            if "</head>" in html:
                new_html = html.replace("</head>", f"{script}\n</head>", 1)
            else:
                new_html = f"{script}\n{html}"
            changed = new_html != html
            _log_event(
                cfg, "post_process_snapshot", event,
                {"scope": scope, "injected": changed},
            )
            return {"html": new_html} if changed else None
        if scope == "state":
            new_html, counts = rewrite_html(html, str(cfg.capture_endpoint), cfg.target_host)
            _log_event(cfg, "post_process_snapshot", event, {"scope": scope, "rewrites": counts})
            return {"html": new_html} if new_html != html else None
        # unknown scope — log and no-op
        _log_event(cfg, "post_process_snapshot", event, {"scope": scope, "skipped": True})
        return None

    def on_link_rewrite(event: dict) -> dict | None:
        _log_event(cfg, "on_link_rewrite", event)
        return None  # let default resolution win

    return {
        "on_navigation": on_navigation,
        "on_form_detected": on_form_detected,
        "on_state_captured": on_state_captured,
        "on_resource_captured": on_resource_captured,
        "post_process_snapshot": post_process_snapshot,
        "on_link_rewrite": on_link_rewrite,
    }


def main() -> None:
    cfg = AdapterConfig.from_env()
    serve_hooks("pershing-adapter", "0.1", build_hooks(cfg))


if __name__ == "__main__":
    main()
