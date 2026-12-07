"""Read the Pershing-side AI provider config from Python.

Mirrors `pershing-web/lib/ai_settings.php`. Both sides share:

* the JSON blob at `pershing-web/data/ai-settings.json`
* the 32-byte master key at `pershing-web/data/.ai-master-key` (base64)
  OR the `PERSHING_AI_MASTER_KEY` env var (base64 or raw 32 bytes)

Decrypts the API key with libsodium's secretbox (same primitive as the PHP
side) so classifier / future LLM callers can pick up the operator's config
without a round-trip through the panel.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path

PERSHING_WEB = Path(__file__).resolve().parents[2]
SETTINGS_PATH = PERSHING_WEB / "data" / "ai-settings.json"
MASTER_KEY_PATH = PERSHING_WEB / "data" / ".ai-master-key"
MASTER_KEY_ENV = "PERSHING_AI_MASTER_KEY"


@dataclass(frozen=True)
class AIConfig:
    provider: str
    base_url: str
    model: str
    api_key: str

    @property
    def chat_completions_url(self) -> str:
        return self.base_url.rstrip("/") + "/chat/completions"


class AIConfigMissing(RuntimeError):
    """Raised when settings or the master key aren't on disk yet."""


def load_ai_config() -> AIConfig | None:
    """Return the configured AI provider, or None if nothing is set up."""
    if not SETTINGS_PATH.is_file():
        return None
    raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    enc = raw.get("key_enc")
    nonce_b64 = raw.get("key_nonce")
    if not enc or not nonce_b64:
        return None

    try:
        from nacl.exceptions import CryptoError
        from nacl.secret import SecretBox
    except ImportError as e:
        raise AIConfigMissing("PyNaCl not installed in the adapter venv") from e

    master = _master_key()
    try:
        plain = SecretBox(master).decrypt(base64.b64decode(enc), base64.b64decode(nonce_b64))
    except CryptoError as e:
        raise AIConfigMissing(f"AI key decrypt failed: {e}") from e

    return AIConfig(
        provider=str(raw.get("provider", "")),
        base_url=str(raw.get("base_url", "")),
        model=str(raw.get("model", "")),
        api_key=plain.decode("utf-8"),
    )


def _master_key() -> bytes:
    env = os.environ.get(MASTER_KEY_ENV, "").strip()
    if env:
        try:
            raw = base64.b64decode(env, validate=True)
            if len(raw) == 32:
                return raw
        except Exception:
            pass
        if len(env) == 32:
            return env.encode("latin-1")
    if MASTER_KEY_PATH.is_file():
        raw = base64.b64decode(MASTER_KEY_PATH.read_bytes())
        if len(raw) == 32:
            return raw
    raise AIConfigMissing(
        f"No AI master key at ${MASTER_KEY_ENV} or {MASTER_KEY_PATH}; "
        "save the provider via the panel first."
    )
