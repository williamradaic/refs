"""Where API keys live: the macOS Keychain, never a file.

`refs setup-key` stores it once; everything else reads it through get_api_key().
Each AI service (providers.py) has its own key, and refs uses only the key of the
service chosen in the settings. An environment variable (ANTHROPIC_API_KEY,
OPENAI_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY), when set, takes precedence.

The OpenAlex key is optional: OpenAlex (one of the two registries papers are
checked against) answers without one, but only about 100 searches a day; a free
key allows ten times that. Kept the same way, with OPENALEX_API_KEY.
"""

from __future__ import annotations

import os
import threading

from . import providers

SERVICE = "refs"
OPENALEX_ACCOUNT = "openalex-api-key"
OPENALEX_PAGE = "https://openalex.org/settings/api-key"      # where a free key is made

# Cache the macOS Keychain lookup so repeated calls avoid Security framework IPC.
# Always check the environment first so env overrides take effect immediately.
_UNSET = object()
_cached_keys: dict[str, str | None] = {}       # by service
_cached_openalex: object = _UNSET
_key_lock = threading.Lock()
_load_lock = threading.Lock()


def _load_keyring():
    """The keyring library and its way into the Keychain, loaded when first needed.
    By one thread at a time: the page asks several things at once when it opens,
    and two threads loading it together can fail (a deadlock in Python's import)."""
    with _load_lock:
        import keyring
        import keyring.errors
        keyring.get_keyring()
    return keyring


def _from_keychain(account: str) -> str | None:
    keyring = _load_keyring()
    try:
        return keyring.get_password(SERVICE, account)
    except keyring.errors.NoKeyringError:        # no keychain on this machine at all
        return None


def _account(provider: str) -> str:
    return f"{provider}-api-key"               # as in "anthropic-api-key"


def get_api_key(provider: str = providers.DEFAULT) -> str | None:
    """The key for one AI service, or None (a model on this Mac needs none)."""
    if provider == providers.LOCAL:
        return None
    if env_key := os.environ.get(providers.PROVIDERS[provider].key_env):
        return env_key
    with _key_lock:
        if provider in _cached_keys:
            return _cached_keys[provider]
    val = _from_keychain(_account(provider))
    with _key_lock:
        _cached_keys[provider] = val
    return val


def set_api_key(key: str, provider: str = providers.DEFAULT) -> None:
    keyring = _load_keyring()
    keyring.set_password(SERVICE, _account(provider), key)
    with _key_lock:
        _cached_keys[provider] = key


def api_key_status(provider: str = providers.DEFAULT) -> str:
    """"set" (in the Keychain), "environment" (ANTHROPIC_API_KEY and so on), "missing",
    or "unneeded" for a model on this Mac."""
    if provider == providers.LOCAL:
        return "unneeded"
    if os.environ.get(providers.PROVIDERS[provider].key_env):
        return "environment"
    return "set" if get_api_key(provider) else "missing"


def stored_api_keys() -> list[str]:
    """The AI services with a key in the Keychain."""
    return [p for p in providers.PROVIDERS if api_key_status(p) == "set"]


def delete_api_key(provider: str) -> None:
    keyring = _load_keyring()
    try:
        keyring.delete_password(SERVICE, _account(provider))
    except keyring.errors.PasswordDeleteError:
        pass                                     # there was none
    with _key_lock:
        _cached_keys[provider] = None


def get_openalex_key() -> str | None:
    if env_key := os.environ.get("OPENALEX_API_KEY"):
        return env_key
    global _cached_openalex
    with _key_lock:
        if _cached_openalex is not _UNSET:
            return _cached_openalex  # type: ignore[return-value]
    keyring = _load_keyring()
    try:
        val = _from_keychain(OPENALEX_ACCOUNT)
    except keyring.errors.KeyringError:      # locked, or refused: optional, so do without
        val = None
    with _key_lock:
        _cached_openalex = val
    return val


def set_openalex_key(key: str | None) -> None:
    """Store the OpenAlex key; None or "" removes it. Its own allowance starts at once."""
    from . import resolve
    global _cached_openalex
    keyring = _load_keyring()
    if key:
        keyring.set_password(SERVICE, OPENALEX_ACCOUNT, key)
    else:
        try:
            keyring.delete_password(SERVICE, OPENALEX_ACCOUNT)
        except keyring.errors.PasswordDeleteError:
            pass                                 # there was none
    with _key_lock:
        _cached_openalex = key or None
    resolve.unblock(resolve.OPENALEX)


def openalex_status() -> str:
    """"set" (in the Keychain), "environment" (OPENALEX_API_KEY) or "missing"."""
    if os.environ.get("OPENALEX_API_KEY"):
        return "environment"
    return "set" if get_openalex_key() else "missing"


def invalidate_cache() -> None:
    global _cached_openalex
    with _key_lock:
        _cached_keys.clear()
        _cached_openalex = _UNSET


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
