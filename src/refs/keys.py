"""Where API keys live: the macOS Keychain, never a file.

`refs setup-key` stores it once; everything else reads it through get_api_key().
An ANTHROPIC_API_KEY environment variable, when set, takes precedence.

The OpenAlex key is optional: OpenAlex (one of the two registries papers are
checked against) answers without one, but only about 100 searches a day; a free
key allows ten times that. Kept the same way, with OPENALEX_API_KEY.
"""

from __future__ import annotations

import os
import threading

SERVICE = "refs"
ACCOUNT = "anthropic-api-key"
OPENALEX_ACCOUNT = "openalex-api-key"
OPENALEX_PAGE = "https://openalex.org/settings/api-key"      # where a free key is made

# Cache the macOS Keychain lookup so repeated calls avoid Security framework IPC.
# Always check ANTHROPIC_API_KEY first so env overrides take effect immediately.
_UNSET = object()
_cached_key: object = _UNSET
_cached_openalex: object = _UNSET
_key_lock = threading.Lock()


def _from_keychain(account: str) -> str | None:
    import keyring
    import keyring.errors
    try:
        return keyring.get_password(SERVICE, account)
    except keyring.errors.NoKeyringError:        # no keychain on this machine at all
        return None


def get_api_key() -> str | None:
    if env_key := os.environ.get("ANTHROPIC_API_KEY"):
        return env_key
    global _cached_key
    with _key_lock:
        if _cached_key is not _UNSET:
            return _cached_key  # type: ignore[return-value]
    val = _from_keychain(ACCOUNT)
    with _key_lock:
        _cached_key = val
    return val


def set_api_key(key: str) -> None:
    import keyring
    keyring.set_password(SERVICE, ACCOUNT, key)
    global _cached_key
    with _key_lock:
        _cached_key = key


def get_openalex_key() -> str | None:
    if env_key := os.environ.get("OPENALEX_API_KEY"):
        return env_key
    global _cached_openalex
    if _cached_openalex is _UNSET:
        import keyring.errors
        try:
            _cached_openalex = _from_keychain(OPENALEX_ACCOUNT)
        except keyring.errors.KeyringError:      # locked, or refused: optional, so do without
            _cached_openalex = None
    return _cached_openalex  # type: ignore[return-value]


def set_openalex_key(key: str | None) -> None:
    """Store the OpenAlex key; None or "" removes it. Its own allowance starts at once."""
    import keyring
    import keyring.errors

    from . import resolve
    global _cached_openalex
    if key:
        keyring.set_password(SERVICE, OPENALEX_ACCOUNT, key)
    else:
        try:
            keyring.delete_password(SERVICE, OPENALEX_ACCOUNT)
        except keyring.errors.PasswordDeleteError:
            pass                                 # there was none
    _cached_openalex = key or None
    resolve.unblock(resolve.OPENALEX)


def openalex_status() -> str:
    """"set" (in the Keychain), "environment" (OPENALEX_API_KEY) or "missing"."""
    if os.environ.get("OPENALEX_API_KEY"):
        return "environment"
    return "set" if get_openalex_key() else "missing"


def invalidate_cache() -> None:
    global _cached_key, _cached_openalex
    with _key_lock:
        _cached_key = _cached_openalex = _UNSET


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


def problem_with_openalex(key: str) -> str | None:
    """Why this OpenAlex key cannot be used, or None if OpenAlex accepts it.
    Asks how much of its daily allowance is left, which is free."""
    import httpx
    key = key.strip()
    if len(key) < 8 or not key.isascii() or any(c.isspace() for c in key):
        return "that does not look like an OpenAlex key"
    try:
        response = httpx.get("https://api.openalex.org/rate-limit", timeout=20,
                             headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        return "could not reach OpenAlex to check the key; try again"
    if response.status_code == 429:              # it knows the key: today's allowance is used up
        return None
    if response.status_code >= 500:
        return "OpenAlex is having trouble and could not check the key; try again later"
    return None if response.is_success else "OpenAlex rejected that key"
