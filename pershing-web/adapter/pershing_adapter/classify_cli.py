"""Classifier CLI — `python -m pershing_adapter.classify_cli` for PHP shellouts.

Reads HTML either from --html-file or stdin, classifies, prints one JSON
object on stdout. Non-zero exit only on hard errors (bad args / crash); a
verdict of `unknown` is still exit 0.

    python -m pershing_adapter.classify_cli --url https://x.y/login --html-file /tmp/root.html
    curl -s https://x.y/login | python -m pershing_adapter.classify_cli --url https://x.y/login
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pershing_adapter.classify import classify_page


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pershing-classify")
    p.add_argument("--url", required=True)
    p.add_argument("--html-file", default=None,
                   help="Path to the rendered HTML. '-' or omit → stdin.")
    p.add_argument("--no-llm", action="store_true",
                   help="Skip the LLM fallback even if AI provider is configured.")
    args = p.parse_args(argv)

    if args.html_file and args.html_file != "-":
        try:
            html_text = Path(args.html_file).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            print(json.dumps({"error": f"cannot read html file: {e}"}), file=sys.stderr)
            return 2
    else:
        html_text = sys.stdin.read()

    result = classify_page(html_text, args.url, allow_llm=not args.no_llm)
    print(json.dumps(result.to_json(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
