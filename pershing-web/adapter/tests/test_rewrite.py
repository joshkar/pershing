"""Pure rewrite tests — no Loom, no network, no I/O."""

from __future__ import annotations

from pershing_adapter.rewrite import (
    rewrite_form_actions,
    rewrite_html,
    rewrite_inline_auth_urls,
)

CAP = "https://pershing.example/capture"
HOST = "app.example.com"


def test_form_with_action_same_origin_is_rewritten():
    html = '<form action="/api/auth/login" method="post"><input name="u"></form>'
    out, n = rewrite_form_actions(html, CAP, HOST)
    assert n == 1
    assert f'action="{CAP}"' in out
    assert 'data-pershing-original-action="/api/auth/login"' in out
    assert 'data-pershing="1"' in out


def test_form_with_action_cross_origin_is_left_alone():
    html = '<form action="https://other.site/x" method="post"></form>'
    out, n = rewrite_form_actions(html, CAP, HOST)
    assert n == 0
    assert out == html


def test_form_with_action_absolute_same_host_is_rewritten():
    html = f'<form action="https://{HOST}/signin"></form>'
    out, n = rewrite_form_actions(html, CAP, HOST)
    assert n == 1
    assert f'action="{CAP}"' in out


def test_form_without_action_gets_one():
    html = '<form id="f" data-testid="login-form"><input name="u"></form>'
    out, n = rewrite_form_actions(html, CAP, HOST)
    assert n == 1
    assert f'action="{CAP}"' in out
    assert 'data-pershing-original-action=""' in out


def test_form_with_single_quotes_is_rewritten():
    html = "<form action='/api/auth/login'></form>"
    out, n = rewrite_form_actions(html, CAP, HOST)
    assert n == 1
    assert f"action='{CAP}'" in out


def test_inline_auth_url_relative_is_rewritten():
    html = "fetch('/api/auth/login', { method: 'POST' })"
    out, n = rewrite_inline_auth_urls(html, CAP, HOST)
    assert n == 1
    assert f"'{CAP}'" in out


def test_inline_non_auth_url_is_untouched():
    html = "fetch('/api/widgets/4')"
    out, n = rewrite_inline_auth_urls(html, CAP, HOST)
    assert n == 0
    assert out == html


def test_inline_auth_absolute_other_host_untouched():
    html = "fetch('https://other.site/login')"
    _out, n = rewrite_inline_auth_urls(html, CAP, HOST)
    assert n == 0


def test_inline_auth_absolute_same_host_rewritten():
    html = f"fetch('https://{HOST}/oauth/token')"
    _out, n = rewrite_inline_auth_urls(html, CAP, HOST)
    assert n == 1


def test_rewrite_html_reports_counts():
    html = (
        '<form action="/signin"></form>'
        "<script>fetch('/api/auth/login')</script>"
    )
    out, counts = rewrite_html(html, CAP, HOST)
    assert counts == {"forms": 1, "inline_auth_urls": 1}
    assert out.count(CAP) == 2


def test_rewrite_html_idempotent_on_no_match():
    html = "<p>hello</p>"
    out, counts = rewrite_html(html, CAP, HOST)
    assert out == html
    assert counts == {"forms": 0, "inline_auth_urls": 0}
