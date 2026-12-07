# Capture modes

Pershing has two modes on the create-target form: **Agentic** (default) and
**Dynamic**. Legacy **Clone** targets created before this change keep
rendering through the router's legacy branch — the new form just doesn't offer
it any more.

Pick Agentic if you've configured an AI provider and want the engine to decide.
Pick Dynamic if you want to choose yourself.

---

## Agentic (default)

Flow:

1. The adapter fetches the target root URL once (one plain GET, no headless
   browser yet).
2. A **classifier** scans the HTML for login forms, 2FA / OTP markers
   (`autocomplete="one-time-code"`, body text mentioning "authenticator" /
   "verification code" / "2FA" / ...) and identifier-first wizards.
3. The classifier returns one of:
   - `landing` → **adaptive snapshot** (Loom + WACZ, no live traffic after
     capture).
   - `login_static` → **adaptive snapshot** with form rewriting. Victim form
     POST lands in `api/capture.php?slug=…&kind=cred` and shows up in
     **Credentials**.
   - `login_needs_server_verification` → **live proxy** (`lib/proxy.php`):
     relay, credential sniff, session hijack, 2FA forwarded live.
   - `unknown` → treated as `landing` (safe default). The panel shows
     the classification reasons so you can override by rebuilding in Dynamic.
4. If the heuristic returns `unknown` and the AI provider is configured, a
   one-shot `/chat/completions` call asks the model for a JSON verdict
   (`{page_class, needs_live, why}`). This is the **only** time data leaves
   your host.

Needs:
- AI provider configured in **Settings → AI Provider** (⚡ icon in the header).
  OpenRouter, OpenAI, or any OpenAI-compatible endpoint. Keys are encrypted
  locally with libsodium (`sodium_crypto_secretbox`); only the masked tail
  ("sk-•••••••1234") is ever read back.

---

## Dynamic

Two sub-modes picked with the checkbox:

- **Dynamic snapshot** (default when Dynamic is selected): same adaptive
  Loom pipeline Agentic uses for `landing` / `login_static`, no classifier.
  Use when you know the page is a plain login or marketing page.
- **Dynamic + MITM proxy**: no snapshot — hands the target straight to
  `lib/proxy.php` for live relay. Use when the page needs 2FA / OTP / session
  hijack and you don't want to wait for the classifier (or don't have an AI
  provider).

---

## Legacy Clone

The old static cloner (`lib/cloner.php`, `@deprecated`) is hidden from the
create form but still serves targets that were captured before the Agentic /
Dynamic split. Nothing stops you from calling `api/targets.php action=create`
with `mode=clone` yourself, but new work should go through the two modes
above.

---

## When Agentic is wrong

The classifier is heuristic-first and honest about `unknown`. If Agentic picks
the wrong mode (say, a login SPA that the heuristic read as landing), the
target row shows the picked mode and the classifier's reasons — delete and
recreate with **Dynamic + proxy**. A smarter re-classify loop may come later;
for now the operator is the fallback.
