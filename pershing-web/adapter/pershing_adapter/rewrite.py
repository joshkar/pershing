"""HTML-rewrite primitives used by the Loom hook plugin.

Kept pure (string → string, no I/O, no state) so the plugin is thin and the
rewrites are unit-testable without a full Loom run.

Two rules, applied to any archived `text/html` body when `post_process_snapshot`
is called with `scope='state'`:

1. **Form action** — every `<form action="…">` whose action is empty, relative,
   or same-host-as-target is replaced with the Pershing capture endpoint. A
   hidden `__pershing_original__` input records the original action (so the
   Pershing capture endpoint can decide whether to echo back to the live
   origin or just record).

2. **Inline fetch/XHR** — any JS string literal referencing the target site's
   auth-shaped paths (`/login`, `/signin`, `/api/.../login`, …) is rewritten
   to the capture endpoint. Deliberately narrow: we only touch auth-shaped
   paths, never arbitrary fetches, so static-asset lookups keep working.

The implementations use regex because an HTML parser inside a long-lived
subprocess hook is overkill — the Pershing capture layer re-parses anyway.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

_FORM_WITH_ACTION_RE = re.compile(
    r"(<form\b[^>]*?\baction\s*=\s*)(\"[^\"]*\"|'[^']*')([^>]*>)",
    re.IGNORECASE,
)
_FORM_WITHOUT_ACTION_RE = re.compile(r"(<form\b)(?![^>]*\baction\s*=)([^>]*>)", re.IGNORECASE)

# Narrow allow-list of auth-shaped URL fragments we'll rewrite inside inline JS.
# False positives here would break the snapshot, so stay conservative.
_AUTH_URL_RE = re.compile(
    r"""(['"])(?P<url>
        (?:                       # protocol-relative start
            https?://[^/"']+      # absolute URLs (host-restricted at match time)
          | /[^"']*                # or site-rooted paths
        )
        (?:/api)?                 # optional /api segment
        /(?:
            login | sign[_-]?in | signin | authenticate |
            auth(?:/[a-z0-9_-]+)? | sessions? | oauth/[a-z0-9_-]+
        )
        (?:\?[^"']*)?             # trailing query
    )\1""",
    re.IGNORECASE | re.VERBOSE,
)

_PERSHING_MARKER_ATTR = 'data-pershing="1"'


def _is_same_origin(url: str, target_host: str) -> bool:
    if not url:
        return True  # empty action = same-doc
    if url.startswith("/") and not url.startswith("//"):
        return True
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    return host == target_host


def rewrite_form_actions(
    html: str,
    capture_endpoint: str,
    target_host: str,
) -> tuple[str, int]:
    """Replace in-scope form actions with the capture endpoint.

    Returns (new_html, count_rewritten). Forms whose action points off-origin
    are left alone so cross-origin OAuth links stay intact (the operator can
    rewrite those via `on_link_rewrite` if needed).
    """
    rewritten = 0

    def _with_action(m: re.Match[str]) -> str:
        nonlocal rewritten
        quote = m.group(2)[0]
        raw = m.group(2)[1:-1]
        if not _is_same_origin(raw, target_host):
            return m.group(0)
        rewritten += 1
        return (
            f'{m.group(1)}{quote}{capture_endpoint}{quote} '
            f'data-pershing-original-action={quote}{raw}{quote} {_PERSHING_MARKER_ATTR}'
            f'{m.group(3)}'
        )

    def _without_action(m: re.Match[str]) -> str:
        nonlocal rewritten
        rewritten += 1
        return (
            f'{m.group(1)} action="{capture_endpoint}" '
            f'data-pershing-original-action="" {_PERSHING_MARKER_ATTR}'
            f'{m.group(2)}'
        )

    html = _FORM_WITH_ACTION_RE.sub(_with_action, html)
    html = _FORM_WITHOUT_ACTION_RE.sub(_without_action, html)
    return html, rewritten


def rewrite_inline_auth_urls(
    html: str,
    capture_endpoint: str,
    target_host: str,
) -> tuple[str, int]:
    """Rewrite auth-shaped URLs in inline JS to the capture endpoint.

    Only touches strings that look like auth endpoints under the target host or
    that are site-root-relative (`/login`, `/api/auth/login`, etc.). Non-auth
    URLs are untouched so the archive's XHRs keep resolving to pywb.
    """
    rewritten = 0

    def _replace(m: re.Match[str]) -> str:
        nonlocal rewritten
        url = m.group("url")
        # Site-rooted paths are implicitly same-origin; absolute URLs must match host.
        if url.startswith("/") and not url.startswith("//"):
            pass
        else:
            try:
                host = urlparse(url).hostname or ""
            except ValueError:
                return m.group(0)
            if host != target_host:
                return m.group(0)
        rewritten += 1
        quote = m.group(1)
        return f"{quote}{capture_endpoint}{quote}"

    html = _AUTH_URL_RE.sub(_replace, html)
    return html, rewritten


def rewrite_html(
    html: str,
    capture_endpoint: str,
    target_host: str,
) -> tuple[str, dict[str, int]]:
    """Apply all state-scope rewrites. Returns (new_html, counts_by_rule)."""
    html, form_count = rewrite_form_actions(html, capture_endpoint, target_host)
    html, url_count = rewrite_inline_auth_urls(html, capture_endpoint, target_host)
    return html, {"forms": form_count, "inline_auth_urls": url_count}
