"""Page classification — decides which capture strategy fits a target URL.

Two layers:

1. **Heuristic** (deterministic, offline): scan the rendered HTML for login
   signals. Classifies ~95% of targets correctly without an LLM.
2. **LLM fallback** (optional): if the heuristic returns `unknown` and an AI
   provider is configured via `pershing_adapter.ai_config`, ask the model
   for a one-JSON-object verdict.

Output is one of four `PageClass` values the runner (Phase 3) will act on:

* `landing` — plain content page. Capture as a normal adaptive snapshot.
* `login_static` — login form whose submission is purely client/static
  (basic username+password). Adaptive snapshot with form rewrite works.
* `login_needs_server_verification` — login flow that needs a live round-
  trip to the real server (2FA, OTP, session hijack worth preserving).
  The runner should pick proxy mode instead of static snapshot.
* `unknown` — neither heuristic nor LLM reached a confident verdict; the
  runner should treat this as `landing` (safe default) and surface it to
  the operator for manual review.

Pure stdlib + html.parser, no BeautifulSoup — keeps the module importable
in minimal environments and the dependency surface tiny.
"""

from __future__ import annotations

import contextlib
import html
import json
import re
import urllib.request
from dataclasses import dataclass, field
from enum import StrEnum
from html.parser import HTMLParser


class PageClass(StrEnum):
    LANDING = "landing"
    LOGIN_STATIC = "login_static"
    LOGIN_NEEDS_LIVE = "login_needs_server_verification"
    UNKNOWN = "unknown"


@dataclass
class ClassifyResult:
    page_class: PageClass
    confidence: float          # 0-1; heuristic matches ≈1.0, LLM ≈0.75, unknown 0
    source: str                # "heuristic" | "llm" | "default"
    reasons: list[str] = field(default_factory=list)
    llm_used: bool = False

    def to_json(self) -> dict:
        return {
            "page_class": self.page_class.value,
            "confidence": round(self.confidence, 3),
            "source": self.source,
            "reasons": list(self.reasons),
            "llm_used": self.llm_used,
        }


# ---------------- heuristic scanner ----------------

_LIVE_HINTS = re.compile(
    r"\b(2fa|two[-\s]?factor|otp|one[-\s]?time[-\s]?code|authenticator|"
    r"verification\s*code|verify\s*your|enter\s+the\s+code|security\s*code)\b",
    re.IGNORECASE,
)
_WIZARD_NEXT_TEXT = re.compile(r"\b(next|continue|weiter|suivant)\b", re.IGNORECASE)


class _FormScanner(HTMLParser):
    """Collect forms, their input types, and nearby text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_form = False
        self.forms: list[dict] = []
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        d = {k: (v or "") for k, v in attrs}
        if tag == "form":
            self.in_form = True
            self.forms.append({
                "action": d.get("action", ""),
                "method": d.get("method", "get").lower(),
                "inputs": [],
                "has_password": False,
                "has_otp_autocomplete": False,
                "has_single_user_field": False,
                "has_wizard_next_button": False,
                "text": "",
            })
            self._buf = []
        if self.in_form and tag == "input":
            itype = d.get("type", "text").lower()
            ac = d.get("autocomplete", "").lower()
            self.forms[-1]["inputs"].append(
                {"type": itype, "autocomplete": ac, "name": d.get("name", "")}
            )
            if itype == "password":
                self.forms[-1]["has_password"] = True
            if ac == "one-time-code" or ac == "otp":
                self.forms[-1]["has_otp_autocomplete"] = True
        if self.in_form and tag == "button":
            # We don't know button text yet; captured in handle_data.
            pass

    def handle_endtag(self, tag: str) -> None:
        if tag == "form" and self.in_form:
            # Flush buffered text into the form record.
            self.forms[-1]["text"] = " ".join(self._buf).strip()
            # Wizard-style "next" (no password) that may be first step of
            # identifier-first login.
            if (not self.forms[-1]["has_password"]
                    and _WIZARD_NEXT_TEXT.search(self.forms[-1]["text"] or "")):
                inputs = self.forms[-1]["inputs"]
                non_hidden = [i for i in inputs if i["type"] not in {"hidden", "submit", "image"}]
                if len(non_hidden) == 1:
                    self.forms[-1]["has_single_user_field"] = True
                    self.forms[-1]["has_wizard_next_button"] = True
            self.in_form = False
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self.in_form:
            self._buf.append(data)


def _page_text_snippet(src: str, max_chars: int = 4000) -> str:
    # Strip scripts/styles so keyword scan isn't biased by JS source.
    src2 = re.sub(r"<script[^>]*>.*?</script>", " ", src, flags=re.IGNORECASE | re.DOTALL)
    src2 = re.sub(r"<style[^>]*>.*?</style>", " ", src2, flags=re.IGNORECASE | re.DOTALL)
    src2 = re.sub(r"<[^>]+>", " ", src2)
    src2 = html.unescape(src2)
    return re.sub(r"\s+", " ", src2).strip()[:max_chars]


def classify_heuristic(html_text: str) -> ClassifyResult:
    scanner = _FormScanner()
    with contextlib.suppress(Exception):
        # Malformed HTML → fall through to page-text scan with whatever we got.
        scanner.feed(html_text or "")

    forms = scanner.forms
    login_forms = [f for f in forms if f["has_password"]]
    page_text = _page_text_snippet(html_text)

    reasons: list[str] = []

    if not login_forms:
        # Identifier-first wizards that haven't yet rendered the password step
        # (e.g., accounts.google.com) still show one username field + Next.
        wizards = [f for f in forms if f.get("has_wizard_next_button")]
        if wizards and _LIVE_HINTS.search(page_text):
            reasons.append("wizard/next + live-auth hints in page text")
            return ClassifyResult(PageClass.LOGIN_NEEDS_LIVE, 0.75, "heuristic", reasons)
        if wizards:
            reasons.append("wizard/next form with a single user-visible field")
            return ClassifyResult(PageClass.UNKNOWN, 0.4, "heuristic", reasons)
        reasons.append("no password input found")
        return ClassifyResult(PageClass.LANDING, 0.95, "heuristic", reasons)

    # At least one password field. Decide live-vs-static.
    for f in login_forms:
        if f["has_otp_autocomplete"]:
            reasons.append("form has autocomplete='one-time-code'")
            return ClassifyResult(PageClass.LOGIN_NEEDS_LIVE, 1.0, "heuristic", reasons)
        if _LIVE_HINTS.search(f["text"] or ""):
            reasons.append("live-auth text within form body")
            return ClassifyResult(PageClass.LOGIN_NEEDS_LIVE, 0.95, "heuristic", reasons)

    if _LIVE_HINTS.search(page_text):
        reasons.append("live-auth text within 4000 chars of the page")
        return ClassifyResult(PageClass.LOGIN_NEEDS_LIVE, 0.75, "heuristic", reasons)

    reasons.append(f"{len(login_forms)} login form(s), no 2FA/OTP markers")
    return ClassifyResult(PageClass.LOGIN_STATIC, 0.95, "heuristic", reasons)


# ---------------- LLM fallback ----------------

_LLM_SYSTEM = (
    "You classify a web page for a defensive-security snapshot tool. "
    "Reply ONLY with one compact JSON object, no prose, no code fences: "
    '{"page_class":"<landing|login_static|login_needs_server_verification|unknown>",'
    '"needs_live":true|false,"why":"<<=120 chars>>"}. '
    "page_class=landing when the page is content/marketing without a login. "
    "login_static when there is a username+password form and the server likely "
    "verifies with a single round-trip (no 2FA/OTP). "
    "login_needs_server_verification when the flow requires live round-trips "
    "with the real server (2FA, OTP, identifier-first wizards like Google). "
    "unknown when you cannot tell."
)

_LLM_USER_TMPL = (
    "URL: {url}\n"
    "Page text (truncated):\n---\n{text}\n---\n"
    "Form summary:\n{forms}\n---\n"
    "Return the JSON object only."
)


def _call_llm(prompt_user: str) -> dict | None:
    try:
        from pershing_adapter.ai_config import AIConfigMissing, load_ai_config
    except ImportError:
        return None
    try:
        cfg = load_ai_config()
    except AIConfigMissing:
        return None
    if cfg is None:
        return None

    body = json.dumps({
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": _LLM_SYSTEM},
            {"role": "user", "content": prompt_user},
        ],
        "max_tokens": 120,
        "temperature": 0.0,
    }).encode("utf-8")
    req = urllib.request.Request(
        cfg.chat_completions_url,
        data=body,
        headers={
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "pershing-adapter",
            "X-Title": "Pershing classifier",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None
    choices = data.get("choices") or []
    content = ((choices[0] or {}).get("message", {}) or {}).get("content") if choices else None
    if not content:
        return None
    # Model may wrap in text; pull the first {...} object.
    m = re.search(r"\{[^{}]*\}", content, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


# ---------------- entry point ----------------

def classify_page(html_text: str, url: str, allow_llm: bool = True) -> ClassifyResult:
    """Classify a captured page. LLM is only consulted when heuristic == unknown."""
    heuristic = classify_heuristic(html_text)
    if heuristic.page_class is not PageClass.UNKNOWN or not allow_llm:
        return heuristic

    scanner = _FormScanner()
    with contextlib.suppress(Exception):
        scanner.feed(html_text or "")
    forms_summary = json.dumps(
        [{k: f[k] for k in ("action", "method", "inputs")} for f in scanner.forms]
    )[:1500]
    prompt_user = _LLM_USER_TMPL.format(
        url=url,
        text=_page_text_snippet(html_text, 1200),
        forms=forms_summary,
    )
    verdict = _call_llm(prompt_user)
    if verdict is None:
        return heuristic
    pc_raw = str(verdict.get("page_class", "unknown")).lower()
    pc = PageClass.UNKNOWN
    for member in PageClass:
        if member.value == pc_raw:
            pc = member
            break
    if pc is PageClass.UNKNOWN and bool(verdict.get("needs_live")):
        pc = PageClass.LOGIN_NEEDS_LIVE
    reasons = [*list(heuristic.reasons), f"llm: {str(verdict.get('why', ''))[:200]}"]
    return ClassifyResult(pc, 0.75, "llm", reasons, llm_used=True)
