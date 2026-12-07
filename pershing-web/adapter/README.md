# Pershing Adapter

A small Python package that lets the **Pershing** operator panel use the **Loom** adaptive web scraping engine as its capture backend instead of the legacy static cloner (`lib/cloner.php`). Pershing's authorized-use policy applies unchanged to anything captured through the adapter.

## What it does

For each target the operator creates in adaptive mode, the adapter:

1. Builds a minimal Loom `ReplayPlan` from the target URL.
2. Spawns a Loom pipeline (`capture_plan` → `build_snapshot` → `verify_plan`) with this package registered as a Loom §11 hook plugin.
3. During the build, the plugin rewrites every in-scope `<form action="…">` and auth-shaped inline `fetch(…)` URL in the archived HTML to the Pershing capture endpoint, while leaving cross-origin links alone.
4. Writes a Pershing-compatible `meta.json` into `targets/<slug>/` so the existing panel UI and router can serve the result.

The rewrite only runs inside `post_process_snapshot(scope='state')`, so the Loom snapshot is marked `derived=true` in its manifest — the verifier still passes but reports the archive is no longer byte-faithful to capture, which is exactly what you want to know.

## Layout

```
pershing_adapter/
  __init__.py
  __about__.py
  config.py        # AdapterConfig + env round-trip
  rewrite.py       # pure HTML rewrite primitives (unit-tested)
  plugin.py        # Loom §11 hook subprocess (reads AdapterConfig from env)
  runner.py        # end-to-end clone() → RunResult
  run_meta.py      # atomic write of targets/<slug>/meta.json
  __main__.py      # operator CLI: `python -m pershing_adapter clone ...`
tests/
  test_rewrite.py  test_config.py  test_run_meta.py
```

## Install (operator)

Loom is consumed as a sibling checkout for development; package publishing is out of scope for v1.

```bash
cd pershing-web/adapter
uv venv .venv
source .venv/bin/activate
uv pip install -e .
uv pip install -e ../../../loom       # same-machine Loom checkout
uv run playwright install chromium    # Loom needs a real Chromium
```

Dev extras:

```bash
uv pip install -e '.[dev]'
pytest
```

## CLI

```bash
python -m pershing_adapter clone \
  --url   https://app.example.com/login \
  --slug  acme-portal \
  --out   /var/www/pershing/targets/acme-portal \
  --capture-endpoint https://pershing.example/acme-portal/__capture__ \
  --allow-host cdn.example.com \
  --allow-host fonts.gstatic.com
```

Prints one JSON record on stdout with `ok`, `derived`, `zero_external`, and the paths the panel needs. Exit codes: `0` = verified, `1` = pipeline ran but verify failed, `2` = adapter error.

## Config contract

The adapter CLI sets five env vars that `plugin.py` reads via `AdapterConfig.from_env()`. See `config.py`:

| var | meaning |
|---|---|
| `PERSHING_ADAPTER_TARGET_URL` | the captured page's URL (host used for same-origin matching) |
| `PERSHING_ADAPTER_SLUG` | the Pershing target slug |
| `PERSHING_ADAPTER_CAPTURE_ENDPOINT` | URL that rewritten forms submit to |
| `PERSHING_ADAPTER_OUT_DIR` | `targets/<slug>/` |
| `PERSHING_ADAPTER_LOG_PATH` | per-hook event log (JSONL) |

## Rewrite rules

Only two rules fire, and only inside archived `text/html` bodies (not inside the Loom index viewer, which gets a tiny read-only banner instead):

1. **`<form action="…">`** — same-host or site-relative actions → `capture_endpoint`. Cross-origin actions are untouched. Forms with no `action` get one added.
2. **Inline `fetch('…')` / XHR URLs** — same-host or site-rooted paths that match an auth-shaped slug (`/login`, `/signin`, `/auth/*`, `/oauth/*`, `/api/.../login`) → `capture_endpoint`. Everything else is left alone so the archive's XHRs keep resolving to pywb.

The original value of every rewritten form is preserved as `data-pershing-original-action` so the capture endpoint can decide whether to forward, echo, or just record.

## Integrity

Every rewritten asset gets `derived: true` and `original_sha256` in Loom's `manifest.json`; the overall `SnapshotManifest.derived` is set; `VerificationReport.derived=True` is returned alongside `ok=True`. The zero-external gate still holds — a derived snapshot that reaches the network still fails verification.

## Non-goals (v1)

- Multi-state wizards: v1 captures a single root state. The `runner.clone()` signature will grow a `ReplayPlan` parameter for multi-state.
- Auto-solving CAPTCHAs: operator handoff only (via Loom's `needs_input` state — not yet wired in the panel).
- A sandboxed plugin runtime: v1 trusts this one adapter (operator-installed). Loom's subprocess boundary is for crash isolation, not sandboxing.
