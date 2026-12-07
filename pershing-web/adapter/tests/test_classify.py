"""Pure-heuristic classifier tests (no network, no LLM)."""

from __future__ import annotations

from pershing_adapter.classify import PageClass, classify_page

LANDING = """<!doctype html><html><head><title>Hello</title></head>
<body><h1>Welcome</h1><p>Sign up for our newsletter.</p>
<form action='/subscribe'><input type='email' name='email'></form>
</body></html>"""

LOGIN_STATIC = """<!doctype html><html><body>
<form action='/api/login' method='post'>
  <input type='text' name='user' placeholder='username'>
  <input type='password' name='pw'>
  <button type='submit'>Sign in</button>
</form></body></html>"""

LOGIN_2FA_AUTOCOMPLETE = """<!doctype html><html><body>
<form action='/api/login' method='post'>
  <input type='text' name='user'>
  <input type='password' name='pw'>
  <input type='text' name='code' autocomplete='one-time-code' placeholder='6-digit code'>
  <button type='submit'>Verify</button>
</form></body></html>"""

LOGIN_2FA_TEXT = """<!doctype html><html><body>
<form action='/api/login' method='post'>
  <input type='text' name='user'>
  <input type='password' name='pw'>
  <p>You'll also need your authenticator code.</p>
  <button type='submit'>Sign in</button>
</form></body></html>"""

WIZARD_IDENTIFIER_FIRST = """<!doctype html><html><body>
<h1>Sign in</h1>
<form action='/lookup'>
  <input type='email' name='identifier' placeholder='Email'>
  <button type='submit'>Next</button>
</form>
<p>Not your computer? Use Guest mode to sign in privately.</p>
</body></html>"""

WIZARD_IDENTIFIER_WITH_2FA_HINT = """<!doctype html><html><body>
<h1>Sign in</h1>
<form action='/lookup'>
  <input type='email' name='identifier'>
  <button type='submit'>Next</button>
</form>
<p>After entering your email we'll ask for your 2FA code.</p>
</body></html>"""


def test_landing_page():
    r = classify_page(LANDING, "https://ex.test/", allow_llm=False)
    assert r.page_class is PageClass.LANDING
    assert r.source == "heuristic"
    assert not r.llm_used


def test_login_static():
    r = classify_page(LOGIN_STATIC, "https://ex.test/login", allow_llm=False)
    assert r.page_class is PageClass.LOGIN_STATIC
    assert "no 2FA/OTP markers" in " ".join(r.reasons)


def test_login_needs_live_via_autocomplete():
    r = classify_page(LOGIN_2FA_AUTOCOMPLETE, "https://ex.test/login", allow_llm=False)
    assert r.page_class is PageClass.LOGIN_NEEDS_LIVE
    assert any("one-time-code" in reason for reason in r.reasons)


def test_login_needs_live_via_text():
    r = classify_page(LOGIN_2FA_TEXT, "https://ex.test/login", allow_llm=False)
    assert r.page_class is PageClass.LOGIN_NEEDS_LIVE


def test_wizard_identifier_first_is_unknown_without_hints():
    # Pure identifier-first wizard with NO live-auth hints in page text → unknown.
    # The runner will treat unknown as landing (safe default) or escalate to the LLM.
    r = classify_page(WIZARD_IDENTIFIER_FIRST, "https://ex.test/", allow_llm=False)
    assert r.page_class is PageClass.UNKNOWN


def test_wizard_identifier_first_with_2fa_hint_is_live():
    # Same wizard shape, but body copy mentions 2FA → live mode.
    r = classify_page(WIZARD_IDENTIFIER_WITH_2FA_HINT, "https://ex.test/", allow_llm=False)
    assert r.page_class is PageClass.LOGIN_NEEDS_LIVE


def test_malformed_html_is_handled():
    broken = "<html><body><form><input type='password'"
    r = classify_page(broken, "https://ex.test/", allow_llm=False)
    # Should not raise; may land on login_static, unknown, or landing.
    assert r.page_class in {PageClass.LOGIN_STATIC, PageClass.UNKNOWN, PageClass.LANDING}


def test_to_json_shape():
    r = classify_page(LANDING, "https://ex.test/", allow_llm=False)
    j = r.to_json()
    assert set(j.keys()) == {"page_class", "confidence", "source", "reasons", "llm_used"}
    assert isinstance(j["confidence"], float)
    assert isinstance(j["reasons"], list)
