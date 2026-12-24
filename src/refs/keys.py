"""Where the Anthropic API key lives: the macOS Keychain, never a file.

`refs setup-key` stores it once; everything else reads it through get_api_key().
An ANTHROPIC_API_KEY environment variable, when set, takes precedence.
"""

from __future__ import annotations

import os
import threading

SERVICE = "refs"
ACCOUNT = "anthropic-api-key"

# Cache the macOS Keychain lookup so repeated calls avoid Security framework IPC.
# Always check ANTHROPIC_API_KEY first so env overrides take effect immediately.
_UNSET = object()
_cached_key: object = _UNSET
_key_lock = threading.Lock()


def get_api_key() -> str | None:
    if env_key := os.environ.get("ANTHROPIC_API_KEY"):
        return env_key
    global _cached_key
    with _key_lock:
        if _cached_key is not _UNSET:
            return _cached_key  # type: ignore[return-value]
    import keyring
    import keyring.errors
    try:
        val = keyring.get_password(SERVICE, ACCOUNT)
    except keyring.errors.NoKeyringError:        # no keychain on this machine at all
        return None
    with _key_lock:
        _cached_key = val
    return val


def set_api_key(key: str) -> None:
    import keyring
    keyring.set_password(SERVICE, ACCOUNT, key)
    global _cached_key
    with _key_lock:
        _cached_key = key


def invalidate_cache() -> None:
    global _cached_key
    with _key_lock:
        _cached_key = _UNSET


def problem_with(key: str) -> str | None:
    """Why this key cannot be used, or None if Anthropic accepts it. Asks for
    the model's description: free, and it only succeeds with a valid key."""
    import anthropic

    from . import llm

    key = key.strip()
    if not key.startswith("sk-ant-") or any(c.isspace() for c in key):
        return "that does not look like an Anthropic API key (it starts with sk-ant-)"
    try:
        with anthropic.Anthropic(api_key=key) as api:
            api.models.retrieve(llm.MODEL)
    except anthropic.AuthenticationError:
        return "Anthropic rejected that key"
    except anthropic.APIConnectionError:
        return "could not reach Anthropic to check the key; try again"
    return None
