"""CLI entry point — the Pershing panel invokes `python -m pershing_adapter clone ...`.

Example:

    python -m pershing_adapter clone \\
        --url https://example.com/login \\
        --slug acme-portal \\
        --out /var/www/pershing/targets/acme-portal \\
        --capture-endpoint https://pershing.example.com/acme-portal/__capture__

Exit codes:

* 0 — snapshot built, verified `ok=True`
* 1 — pipeline ran but verify failed (external leak, assertion mismatch, …)
* 2 — bad arguments / adapter error (nothing usable produced)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import structlog


def _configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
    )


def _result_payload(result) -> dict:
    return {
        "slug": result.slug,
        "source_url": result.source_url,
        "out_dir": str(result.out_dir),
        "snapshot_dir": str(result.snapshot_dir),
        "meta_path": str(result.meta_path),
        "derived": result.derived,
        "zero_external": result.zero_external,
        "ok": result.ok,
        "resources_captured": result.resources_captured,
        "mode_chosen": getattr(result, "mode_chosen", "adaptive"),
        "classification": getattr(result, "classification", None),
    }


def _cmd_clone(args: argparse.Namespace) -> int:
    from pershing_adapter.runner import clone

    extra = set(args.allow_host or [])
    try:
        result = clone(
            url=args.url,
            slug=args.slug,
            out_dir=Path(args.out),
            capture_endpoint=args.capture_endpoint,
            title=args.title,
            extra_allowed_hosts=extra,
            python_bin=args.python_bin,
            plugin_timeout=args.plugin_timeout,
        )
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    print(json.dumps(_result_payload(result), ensure_ascii=False))
    return 0 if result.ok else 1


def _cmd_agentic(args: argparse.Namespace) -> int:
    from pershing_adapter.runner import clone_agentic

    extra = set(args.allow_host or [])
    try:
        result = clone_agentic(
            url=args.url,
            slug=args.slug,
            out_dir=Path(args.out),
            capture_endpoint=args.capture_endpoint,
            title=args.title,
            extra_allowed_hosts=extra,
            allow_llm=not args.no_llm,
            python_bin=args.python_bin,
            plugin_timeout=args.plugin_timeout,
        )
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    print(json.dumps(_result_payload(result), ensure_ascii=False))
    return 0 if result.ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pershing-adapter",
        description="Capture a target page with Loom and emit a Pershing target directory.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    clone = sub.add_parser("clone", help="Capture one target.")
    clone.add_argument("--url", required=True, help="Target URL to capture.")
    clone.add_argument("--slug", required=True, help="Pershing target slug.")
    clone.add_argument("--out", required=True, help="Output directory (targets/<slug>/).")
    clone.add_argument(
        "--capture-endpoint", required=True,
        help="URL that rewritten forms will submit to.",
    )
    clone.add_argument("--title", default=None, help="Optional human title for the target.")
    clone.add_argument(
        "--allow-host", action="append", default=None,
        help="Extra hostname to allow during capture (e.g. a CDN). Repeatable.",
    )
    clone.add_argument(
        "--python-bin", default=None,
        help="Python interpreter used to spawn the hook plugin subprocess "
             "(defaults to the current interpreter).",
    )
    clone.add_argument(
        "--plugin-timeout", type=float, default=60.0,
        help="Per-event plugin timeout in seconds (default 60).",
    )
    clone.set_defaults(func=_cmd_clone)

    agentic = sub.add_parser(
        "agentic",
        help="Classify the target, then dispatch to adaptive capture or proxy mode.",
    )
    agentic.add_argument("--url", required=True)
    agentic.add_argument("--slug", required=True)
    agentic.add_argument("--out", required=True)
    agentic.add_argument("--capture-endpoint", required=True)
    agentic.add_argument("--title", default=None)
    agentic.add_argument("--allow-host", action="append", default=None)
    agentic.add_argument("--no-llm", action="store_true",
                         help="Skip the LLM fallback even if AI provider is configured.")
    agentic.add_argument("--python-bin", default=None)
    agentic.add_argument("--plugin-timeout", type=float, default=60.0)
    agentic.set_defaults(func=_cmd_agentic)

    return p


def main(argv: list[str] | None = None) -> int:
    _configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
