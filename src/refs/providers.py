"""Whose model reads papers and answers searches: Claude, OpenAI, Gemini, OpenRouter,
or one that runs on this Mac (local.py).

You choose one service (`ai_provider`), and optionally a model of it
(`ai_model`), on the settings page. Everything the model is asked goes through
llm.complete(), which speaks to a service in one of these ways:

* Claude through Anthropic's own SDK. Their OpenAI-compatible address exists,
  but ignores the effort setting and has no prompt caching.
* The others through the "chat completions" request that OpenAI introduced and
  Google and OpenRouter also accept (`Compatible`, below). OpenRouter in turn
  reaches hundreds of models, open-weights ones among them.
* A model on this Mac through Ollama's own API or chat completions (local.py).

Prices are list prices, checked in December 2026. They are used to keep the
monthly limits. OpenRouter reports what each call cost, so its prices only
serve estimates. A model not listed here is counted at its service's highest
price (`unlisted`): the limits then stop too early rather than too late.
"""

from __future__ import annotations

import json
import random
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

    from .config import Config

EFFORTS = ["low", "medium", "high"]          # the levels all services know
DEFAULT = "anthropic"
LOCAL = "local"                              # a model on this Mac: no key, no cost
# One reading, roughly: three pages, the instructions, and an answer with some thinking.
TYPICAL_READING = {"input_tokens": 5000, "output_tokens": 1000}


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float | None = None          # None: as any other input

    def of(self, usage: dict) -> float:
        write = self.input if self.cache_write is None else self.cache_write
        return (usage.get("input_tokens", 0) * self.input
                + usage.get("output_tokens", 0) * self.output
                + usage.get("cache_read_input_tokens", 0) * self.cache_read
                + usage.get("cache_creation_input_tokens", 0) * write) / 1_000_000


@dataclass(frozen=True)
class Provider:
    """One service."""

    id: str
    label: str                    # in the settings
    name: str                     # what reads your papers: "Claude can read them"
    company: str                  # whose key it is, and who receives the text
    model: str                    # used unless `ai_model` names another
    key_env: str
    key_page: str                 # where a key is made
    key_prefix: str
    unlisted: Price
    prices: dict[str, Price] = field(default_factory=dict)
    url: str = ""                 # "" = Anthropic's own SDK (LOCAL: wherever a server is found)

    @property
    def local(self) -> bool:
        return self.id == LOCAL


PROVIDERS = {p.id: p for p in [
    Provider(
        "anthropic", "Claude (Anthropic)", "Claude", "Anthropic", "claude-haiku-5-5",
        "ANTHROPIC_API_KEY", "https://console.anthropic.com/settings/keys", "sk-ant-",
        unlisted=Price(10.0, 50.0, 1.0, 12.5),
        prices={"claude-haiku-5-5": Price(0.10, 0.50, 0.01, 0.125),
                "claude-sonnet-5-6": Price(2.0, 10.0, 0.10, 2.5),
                "claude-opus-5-6": Price(4.0, 20.0, 0.20, 5.0)}),
    Provider(
        "openai", "OpenAI", "OpenAI", "OpenAI", "gpt-6-luna",
        "OPENAI_API_KEY", "https://platform.openai.com/api-keys", "sk-",
        unlisted=Price(10.0, 50.0, 1.0),
        prices={"gpt-6-luna": Price(0.10, 0.50, 0.01),
                "gpt-5.6-luna": Price(0.20, 1.20, 0.02)},
        url="https://api.openai.com/v1"),
    Provider(
        "google", "Gemini (Google)", "Gemini", "Google", "gemini-3.5-flash-lite",
        "GEMINI_API_KEY", "https://aistudio.google.com/apikey", "",
        unlisted=Price(4.0, 20.0, 0.40),
        prices={"gemini-3.5-flash-lite": Price(0.30, 2.50, 0.03),
                "gemini-3.1-flash-lite": Price(0.25, 1.50, 0.025),
                "gemini-3.8-flash": Price(1.50, 7.50, 0.15)},
        url="https://generativelanguage.googleapis.com/v1beta/openai"),
    Provider(
        "openrouter", "OpenRouter (open-weights models and others)", "OpenRouter", "OpenRouter",
        "thinkingmachines/inkling-2-mini",
        "OPENROUTER_API_KEY", "https://openrouter.ai/settings/keys", "sk-or-",
        unlisted=Price(10.0, 50.0, 1.0),
        # Tried in December 2026 with `refs compare` and one search each. Inkling and Qwen
        # read 20 of 20 papers in 3 seconds each, at $0.35 and $0.28 per 1,000; Inkling also
        # found the papers searched for, Qwen none. Models with a lower list price (gpt-oss-20b,
        # Nemotron Lightning, Solar Mini) cost more, by writing or thinking more, or failed.
        prices={"thinkingmachines/inkling-2-mini": Price(0.06, 0.24, 0.06),
                "qwen/qwen4-35b-a3b": Price(0.04, 0.30, 0.04),
                "mistralai/mistral-5-nano": Price(0.0525, 0.15, 0.0525),
                "mistralai/mistral-5-flash": Price(0.105, 0.30, 0.105),
                "deepseek/deepseek-v4.1-flash-1214": Price(0.15, 0.60, 0.15),
                "google/gemma-4-26b-a4b-it": Price(0.075, 0.30, 0.075),
                "google/gemini-3.5-flash-lite": Price(0.30, 2.50, 0.03),
                "qwen/qwen3.8-27b": Price(0.06, 2.0, 0.06)},
        url="https://openrouter.ai/api/v1"),
    # No model unless you choose one: which there are depends on what you installed.
    Provider(LOCAL, "On this Mac (LM Studio, Ollama)", "a model on this Mac", "the local server", "",
             "", "", "", unlisted=Price(0.0, 0.0, 0.0)),
]}


@dataclass(frozen=True)
class Choice:
    """The service and model in use."""

    provider: Provider
    model: str

    @property
    def listed(self) -> bool:
        return self.provider.local or self.model in self.provider.prices

    @property
    def price(self) -> Price:
        return self.provider.prices.get(self.model, self.provider.unlisted)

    @property
    def per_pdf(self) -> float:
        """A guess at what reading one PDF costs, in dollars."""
        return self.price.of(TYPICAL_READING)

    def about(self) -> dict:
        """What the page needs to name it."""
        p = self.provider
        return {"provider": p.id, "name": p.name, "company": p.company, "model": self.model,
                "per_pdf": self.per_pdf, "listed": self.listed, "local": p.local}


def of(cfg: "Config") -> Choice:
    provider = PROVIDERS[cfg.ai_provider]
    model = cfg.ai_model or provider.model
    if provider.local:                           # it goes by the model's own name
        provider = replace(provider, name=model or provider.name, url=cfg.ai_address)
    return Choice(provider, model)


class ServiceError(Exception):
    """The service could not be reached, or refused the request."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


# --- The answer's shape ---------------------------------------------------------------

def strict_schema(model: type) -> dict:
    """A pydantic model as the JSON schema all three services accept: every field
    required, no others allowed, and nested models written out in place."""
    whole = model.model_json_schema()
    definitions = whole.pop("$defs", {})

    def clean(node):
        if isinstance(node, list):
            return [clean(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return clean(definitions[node["$ref"].rsplit("/", 1)[-1]])
        out = {k: clean(v) for k, v in node.items() if k not in {"title", "default", "properties"}}
        if "properties" in node:                  # (a field may itself be called "title")
            out["properties"] = {name: clean(v) for name, v in node["properties"].items()}
            out["required"] = list(node["properties"])
            out["additionalProperties"] = False
        return out

    return clean(whole)


def parse_json(text: str, model: type):
    """The reply as `model`, or None. Some open models wrap JSON in a ``` block."""
    from pydantic import ValidationError
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    try:
        return model.model_validate_json(text)
    except ValidationError:
        return None


# --- Chat completions: OpenAI, Gemini, OpenRouter ----------------------------------------

RETRIES = 5
_RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


class Compatible:
    """A client for one service that accepts OpenAI's chat completions request."""

    retries = RETRIES

    def __init__(self, provider: Provider, key: str, http: "httpx.Client | None" = None) -> None:
        import httpx
        self.provider = provider
        self._http = http or httpx.Client(timeout=httpx.Timeout(180.0, connect=15.0))
        self._headers = {"Authorization": f"Bearer {key}"}
        self._no_effort: set[str] = set()         # models found to have no effort setting

    def close(self) -> None:
        self._http.close()

    def complete(self, *, model: str, system: list[str], text: str, image_png: bytes | None,
                 output: type, effort: str, max_tokens: int) -> tuple[object | None, dict, str]:
        """One question. Returns the parsed answer (None if there is no usable
        one), the token usage, and why the model stopped."""
        body = {
            "model": model,
            "messages": [{"role": "system", "content": "\n\n".join(system)},
                         {"role": "user", "content": self._content(text, image_png)}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": output.__name__, "strict": True, "schema": strict_schema(output)}},
        }
        if self.provider.id == "openrouter":
            # Only hosts that honour the schema, and none that keeps what it is
            # sent: these can be unpublished papers.
            body |= {"max_tokens": max_tokens,
                     "provider": {"require_parameters": True, "data_collection": "deny"}}
            with_effort = {"reasoning": {"effort": effort}}
        else:
            body["max_completion_tokens"] = max_tokens
            with_effort = {"reasoning_effort": effort}

        if model in self._no_effort:
            answer = self._post(body)
        else:
            try:
                answer = self._post(body | with_effort)
            except ServiceError as error:
                # A model without an effort setting refuses it (OpenRouter: finds no host).
                if not (error.status == 400 and "reasoning" in str(error).lower()
                        or error.status == 404 and self.provider.id == "openrouter"):
                    raise
                answer = self._post(body)
                self._no_effort.add(model)
        return self._read(answer, output)

    @staticmethod
    def _content(text: str, image_png: bytes | None) -> list[dict]:
        content: list[dict] = []
        if image_png is not None:
            import base64
            data = base64.standard_b64encode(image_png).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}})
        return [*content, {"type": "text", "text": text}]

    @staticmethod
    def _read(answer: dict, output: type) -> tuple[object | None, dict, str]:
        counts = answer.get("usage") or {}
        prompt = counts.get("prompt_tokens") or 0
        cached = (counts.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        # The total also holds thinking that completion_tokens may leave out.
        written = max(counts.get("completion_tokens") or 0, (counts.get("total_tokens") or 0) - prompt)
        usage = {"input_tokens": max(0, prompt - cached), "output_tokens": written,
                 "cache_read_input_tokens": cached}
        if isinstance(counts.get("cost"), (int, float)):       # OpenRouter says what it charged
            usage["cost"] = float(counts["cost"])
        choices = answer.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        stop = choice.get("finish_reason") or "no answer"
        if message.get("refusal") or stop == "content_filter":
            return None, usage, "refusal"
        if stop == "length":
            return None, usage, "max_tokens"
        # (LM Studio puts the whole answer of some models under their thinking.)
        parsed = parse_json(message.get("content") or message.get("reasoning_content"), output)
        return parsed, usage, stop if parsed is not None else "an answer of the wrong shape"

    def _post(self, body: dict, url: str = "") -> dict:
        import httpx
        url = url or f"{self.provider.url}/chat/completions"
        for attempt in range(self.retries + 1):
            wait = min(30.0, 0.5 * 2 ** attempt) * random.uniform(0.75, 1.0)
            try:
                response = self._http.post(url, json=body, headers=self._headers)
            except httpx.TransportError as error:
                failure = ServiceError(f"could not reach {self.provider.company} ({type(error).__name__})")
            else:
                status, answer = response.status_code, _json(response)
                problem = _error_in(answer)
                if response.is_success and problem is None:
                    return answer
                if response.is_success:           # an error found once the answer had begun
                    code = problem.get("code")
                    status = code if isinstance(code, int) else 502
                failure = ServiceError(_explain(self.provider, status, problem or {}), status)
                if status not in _RETRY_STATUS and not _momentary(problem) or _spent(status, problem or {}):
                    raise failure
                try:
                    wait = max(wait, min(60.0, float(response.headers.get("retry-after", 0))))
                except ValueError:                # a date: our own wait will do
                    pass
            if attempt == self.retries:
                raise failure
            time.sleep(wait)
        raise AssertionError("unreachable")


def _json(response: "httpx.Response"):
    try:
        return response.json()
    except json.JSONDecodeError:
        return {"error": {"message": "an answer that is not JSON"}}


def _error_in(answer) -> dict | None:
    """The error in a reply, if it is one. Google wraps some of its in a list,
    and OpenRouter can put one on the choice."""
    if isinstance(answer, list):
        answer = answer[0] if answer else {}
    if not isinstance(answer, dict):
        return {"message": "an answer of an unknown shape"}
    choices = answer.get("choices")
    first_choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    error = answer.get("error") or first_choice.get("error")
    if not error:
        return None
    return error if isinstance(error, dict) else {"message": str(error)}


def _bad_key(status: int, message: str) -> bool:
    # Google answers 400, not 401, to a key it does not know.
    return status == 401 or status == 400 and "api key" in message.lower()


def _limit_source(error: dict | None) -> str:
    metadata = (error or {}).get("metadata")
    return str(metadata.get("limit_source") or "") if isinstance(metadata, dict) else ""


def _momentary(error: dict | None) -> bool:
    """OpenRouter's "too many paid requests at once for this balance": it passes."""
    return _limit_source(error) == "openrouter_in_flight_budget"


def _spent(status: int, error: dict) -> str | None:
    """"credit" or "limit" when money is the problem, so that asking again cannot
    help. OpenAI sends both as 429, like a momentary rate limit; Google answers
    402, or 429 with a sentence about credits."""
    code, said = str(error.get("code") or ""), str(error.get("message") or "").lower()
    if code.endswith(("_spend_limit_exceeded", "_usage_limit_exceeded")) \
            or _limit_source(error) == "openrouter_key_limit":
        return "limit"
    if _momentary(error):
        return None
    if status == 402 or "insufficient_quota" in (code, error.get("type")) or code == "credit_balance_exhausted" \
            or status == 429 and "credits are depleted" in said:
        return "credit"
    return None


def _explain(provider: Provider, status: int, error: dict) -> str:
    said = " ".join(str(error.get("message") or "").split())[:300]
    if _bad_key(status, said):                    # (some repeat part of the key: not passed on)
        return f"{provider.company} rejected the API key"
    if spent := _spent(status, error):
        return (f"the {provider.company} account is out of credit" if spent == "credit"
                else f"a spending limit set at {provider.company} is reached")
    if status == 429:
        return f"{provider.company}'s rate limit is reached"
    if status == 403 and provider.id == "openrouter" and "terms of service" in said.lower():
        # Seen for Gemini, December 2026: the key and the model are fine, every request is refused.
        return "OpenRouter does not let this account use this model (its provider's terms of service); try another"
    return f"{provider.company} answered {status}: {said or 'no reason given'}"


# --- Clients, one per service, address and key ----------------------------------------------------

_lock = threading.Lock()
_clients: dict[tuple[str, str, str], object] = {}


def client(provider: Provider, key: str):
    with _lock:
        api = _clients.get((provider.id, provider.url, key))
        if api is None:
            if provider.local:
                from . import local
                api = local.Client(provider)
            elif provider.url:
                api = Compatible(provider, key)
            else:
                import anthropic
                # max_retries: the SDK waits and retries on rate limits and server errors.
                api = anthropic.Anthropic(api_key=key, max_retries=RETRIES)
            _clients[provider.id, provider.url, key] = api
        return api


def close_clients() -> None:
    with _lock:
        for api in _clients.values():
            try:
                api.close()
            except Exception:
                pass
        _clients.clear()


# --- Checking a key and a model (free) -----------------------------------------------------

def problem_with(choice: Choice, key: str) -> str | None:
    """Why this key and model cannot be used, or None if the service accepts
    them. Asks for the model's description, which costs nothing."""
    from contextlib import nullcontext

    provider, key = choice.provider, key.strip()
    if provider.local:
        from . import local
        return local.problem_with(choice)
    if len(key) < 8 or not key.isascii() or any(c.isspace() for c in key) \
            or not key.startswith(provider.key_prefix):
        return (f"that does not look like an API key from {provider.company}"
                + (f" (it starts with {provider.key_prefix})" if provider.key_prefix else ""))
    unreachable = f"could not reach {provider.company} to check the key; try again"
    no_model = f"{provider.company} has no model called {choice.model}"
    if (not choice.model or ".." in choice.model or any(c in choice.model for c in "?#")
            or any(c.isspace() for c in choice.model)):
        return no_model
    if not provider.url:
        import anthropic
        try:
            with anthropic.Anthropic(api_key=key) as api:
                api.models.retrieve(choice.model)
        except anthropic.AuthenticationError:
            return "Anthropic rejected that key"
        except anthropic.NotFoundError:
            return no_model
        except anthropic.APIConnectionError:
            return unreachable
        except anthropic.APIStatusError as error:
            return f"Anthropic could not check the key (it answered {error.status_code})"
        return None

    import httpx
    # OpenRouter describes models to anyone, so its key is checked on its own.
    paths = [f"/models/{choice.model}"] if provider.id != "openrouter" else ["/key", f"/model/{choice.model}"]
    headers = {"Authorization": f"Bearer {key}"}
    use_client = httpx.get is getattr(httpx._api, "get", None)
    ctx = httpx.Client(timeout=20, headers=headers) if use_client else nullcontext()
    try:
        with ctx as http_client:
            for path in paths:
                response = (http_client.get(provider.url + path) if http_client is not None
                            else httpx.get(provider.url + path, timeout=20, headers=headers))
                said = str((_error_in(_json(response)) or {}).get("message") or "")
                if _bad_key(response.status_code, said):
                    return f"{provider.company} rejected that key"
                if response.status_code == 404:
                    return no_model
                if response.status_code == 403:       # an OpenAI key limited to other things
                    return f"{provider.company} does not let that key use {choice.model}"
                if not response.is_success and response.status_code != 429:
                    return f"{provider.company} could not check the key (it answered {response.status_code})"
    except httpx.HTTPError:
        return unreachable
    return None
