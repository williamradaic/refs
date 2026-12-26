"""AI models that run on this Mac, in LM Studio, Ollama or another local server.

The service "local" of providers.py. Nothing leaves the Mac and nothing costs
money, but a model on a Mac differs from a service in ways this file deals with:

* The server may not be running. The folder watcher asks ready() first and
  leaves the PDF for later, instead of recording a failed reading.
* A model holds only as many tokens as it was started with, often 4,096: less
  than three pages and the instructions. Ollama is told how many with each
  question, which only its own API allows, and LM Studio when it loads the model.
* One question at a time: several at once only wait for each other in memory.
* Thinking is slow on a Mac: effort "low" turns it off where that is possible.
* Ollama also lists models that run on its own servers. They are never used.

`ai_address` says where the server is; empty means wherever one is found.
"""

from __future__ import annotations

import base64
import dataclasses
import ipaddress
import re
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .providers import Choice, Compatible, Provider, ServiceError, parse_json, strict_schema

OLLAMA, LM_STUDIO, OTHER = "Ollama", "LM Studio", "the server"
# Where each listens unless told otherwise. LM Studio is the one refs suggests: a
# normal app, where a model is picked and downloaded by clicking.
USUAL = [(LM_STUDIO, "http://127.0.0.1:1234"), (OLLAMA, "http://127.0.0.1:11434")]

# Tokens a model is started with. The usual question fits in the first, so that
# reading and searching do not make the server start the model anew each time.
CONTEXTS = (16384, 32768, 65536)
ANSWER, ANSWER_AND_THINKING = 4096, 10000       # tokens it may write
LONGEST = 30                                    # names, tags or matches in one list
AN_IMAGE = 3000                                 # tokens a scanned page may take
IDLE = 300.0                                    # seconds until LM Studio may have its memory back
PATIENCE = 900.0                                # seconds for one answer


@dataclass(frozen=True)
class Model:
    """One model the server has."""

    name: str
    vision: bool | None = None           # None: the server does not say
    thinks: tuple[str, ...] | None = None        # LM Studio: its levels of thinking
    thinking: bool = False
    context: int | None = None           # the most tokens it can hold
    loaded: dict[str, int] = field(default_factory=dict)     # LM Studio: running copies, with their tokens


@dataclass(frozen=True)
class Server:
    kind: str
    url: str
    models: list[Model]
    cloud: list[str]                     # models that run elsewhere, which are not used

    def model(self, name: str) -> Model | None:
        names = {name, f"{name}:latest"} if self.kind == OLLAMA else {name}
        return next((m for m in self.models if m.name in names), None)


def clean_address(text: str) -> str:
    """An address as you may type it ("localhost:1234", "http://…/v1/") in full.
    Raises ValueError with what is wrong with it."""
    text = text.strip()
    if not text:
        return ""
    url = text if "://" in text else f"http://{text}"
    try:
        parts = urlsplit(url)
        fine = parts.scheme in {"http", "https"} and parts.hostname and parts.port != 0
    except ValueError:                           # a port that is no number
        fine = False
    if not fine or any(c.isspace() for c in text):
        raise ValueError(f"{text} is not an address like http://localhost:1234")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Give only the server's address, like http://localhost:1234")
    return re.sub(r"/v1$", "", f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}")


def on_this_mac(url: str) -> bool:
    """Whether an address leads back to this Mac ("" does: only it is searched)."""
    host = urlsplit(url).hostname or "localhost"
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _http(timeout: float = 5.0):
    import httpx
    # trust_env: the Mac's proxy settings would send these questions out and back.
    return httpx.Client(timeout=httpx.Timeout(timeout, connect=3.0), trust_env=False)


def _get(http, url: str) -> dict | None:
    """The JSON object at an address, or None if there is something else there.
    Raises httpx.HTTPError when nothing answers, ServiceError when a key is asked for."""
    answer = http.get(url)
    if answer.status_code in {401, 403}:
        raise ServiceError(f"the server at {url.split('/api/')[0].removesuffix('/v1/models')} asks for a key, which refs "
                           "does not send to a local server: turn that off in its settings", answer.status_code)
    if not answer.is_success:
        return None
    try:
        found = answer.json()
    except ValueError:
        return None
    return found if isinstance(found, dict) and "error" not in found else None


def _ollama(http, url: str) -> Server | None:
    found = _get(http, f"{url}/api/tags")
    if found is None or not isinstance(found.get("models"), list):
        return None
    models, cloud = [], []
    for m in found["models"]:
        # (Ollama before 0.40 or so leaves the abilities out of this list.)
        can = m.get("capabilities")
        if m.get("remote_host") or m.get("remote_model") or re.search(r"[:-]cloud$", m["name"]):
            cloud.append(m["name"])
        elif can is None or "completion" in can:
            models.append(Model(m["name"], vision=None if can is None else "vision" in can,
                                thinking=bool(can) and "thinking" in can,
                                context=(m.get("details") or {}).get("context_length")))
    return Server(OLLAMA, url, models, cloud)


def _lm_studio(http, url: str) -> Server | None:
    found = _get(http, f"{url}/api/v1/models")
    if found is None or not isinstance(found.get("models"), list):
        return None
    models = []
    for m in found["models"]:
        if m.get("type") != "llm":
            continue
        can = m.get("capabilities") or {}
        levels = (can.get("reasoning") or {}).get("allowed_options")
        models.append(Model(m["key"], vision=can.get("vision"), thinks=tuple(levels) if levels else None,
                            context=m.get("max_context_length"),
                            loaded={i["id"]: (i.get("config") or {}).get("context_length") or 0
                                    for i in m.get("loaded_instances") or []}))
    return Server(LM_STUDIO, url, models, [])


def _other(http, url: str) -> Server | None:
    """Any server with the usual list of models (llama.cpp, Jan, older LM Studio …)."""
    found = _get(http, f"{url}/v1/models")
    if found is None or not isinstance(found.get("data"), list):
        return None
    return Server(OTHER, url, [Model(m["id"]) for m in found["data"] if "embed" not in m["id"].lower()], [])


def look(address: str = "", http=None) -> Server | None:
    """The server at this address, or without one the first found on this Mac
    (one with models before one without). None: nothing answers there."""
    import httpx
    own = http is None
    http = http or _http()
    empty = None
    try:
        for kind, url in [("", address)] if address else USUAL:
            ways = {OLLAMA: [_ollama], LM_STUDIO: [_lm_studio, _other]}.get(kind, [_lm_studio, _ollama, _other])
            for way in ways:
                try:
                    server = way(http, url)
                except httpx.HTTPError:
                    break                        # nothing there: no other way will find it
                except (KeyError, TypeError, AttributeError):
                    continue                     # an answer of another shape
                if server is not None:
                    if server.models:
                        return server
                    empty = empty or server
                    break
        return empty
    finally:
        if own:
            http.close()


def _nothing(address: str) -> str:
    return f"nothing answers at {address}" if address else "no LM Studio server or Ollama is running"


def why_not(server: Server | None, address: str, model: str) -> str | None:
    """Why this model cannot be asked now, or None if it can."""
    if server is None:
        return _nothing(address)
    if server.model(model) is not None:
        return None
    if server.kind == OLLAMA and (model in server.cloud or re.search(r"[:-]cloud$", model)):
        return f"{model} runs on Ollama's servers, not on this Mac"
    return f"{server.kind} has no model called {model}"


class Client(Compatible):
    """Asks the model at `provider.url` ("" = where one is found)."""

    retries = 1                                  # the network is not to blame here

    def __init__(self, provider: Provider, http=None) -> None:
        super().__init__(provider, "", http or _http(PATIENCE))
        self._headers = {}
        self.address = provider.url
        self._turn = threading.Lock()
        self._started: dict[str, str] = {}       # LM Studio: what this client loaded -> its server
        self._rest: threading.Timer | None = None

    def close(self) -> None:
        if self._rest is not None:
            self._rest.cancel()
        acquired = self._turn.acquire(timeout=5.0)
        try:
            if acquired:
                self._unload_locked()
            super().close()
        finally:
            if acquired:
                self._turn.release()

    def _unload_locked(self) -> None:
        import httpx
        if not self._started:
            return
        with _http() as http:
            while self._started:
                copy, server = self._started.popitem()
                try:
                    http.post(f"{server}/api/v1/models/unload", json={"instance_id": copy})
                except httpx.HTTPError:
                    pass                     # closed, and its memory free

    def _unload(self) -> None:
        """Take what this client loaded out of LM Studio's memory again. (Ollama
        does so by itself after five minutes.) What you loaded there stays."""
        if not self._turn.acquire(blocking=False):
            return                               # in use: its answer starts the wait again
        try:
            self._unload_locked()
        finally:
            self._turn.release()

    def _unload_later(self) -> None:
        if self._rest is not None:
            self._rest.cancel()
        self._rest = threading.Timer(IDLE, self._unload)
        self._rest.daemon = True
        self._rest.start()

    def ready(self, model: str) -> str | None:
        """Why the model cannot be asked now, or None if it can."""
        try:
            with _http() as http:
                return why_not(look(self.address, http), self.address, model)
        except ServiceError as error:
            return str(error)

    def complete(self, *, model: str, system: list[str], text: str, image_png: bytes | None,
                 output: type, effort: str, max_tokens: int) -> tuple[object | None, dict, str]:
        import json
        schema = _bounded(strict_schema(output))
        # Servers hold most models to the schema, but not all: say it in words too.
        system = [*system, "Answer with one JSON object and nothing else. Its JSON schema:\n"
                  + json.dumps(schema, separators=(",", ":"))]
        with self._turn:
            with _http() as http:
                server = look(self.address, http)
            if problem := why_not(server, self.address, model):
                raise ServiceError(problem)
            self.provider = dataclasses.replace(self.provider, url=f"{server.url}/v1", company=server.kind)
            has = server.model(model)
            if image_png is not None and has.vision is False:
                raise ServiceError(f"{model} cannot read images, and this PDF is a scan: choose a model with vision")

            thinking = effort != "low"
            write = min(max_tokens, ANSWER_AND_THINKING if thinking else ANSWER)
            # Rather too many than too few: most text takes 4 or 5 characters a token.
            needed = (int(sum(map(len, [*system, text])) / 2.5) + write
                      + (AN_IMAGE if image_png is not None else 0))
            context = next((c for c in CONTEXTS if c >= needed), CONTEXTS[-1])
            context = min(context, has.context or context)
            if server.kind == OLLAMA:
                parsed, usage, stop = self._ask_ollama(server, has, system, text, image_png, output, schema, effort,
                                                       write, context)
            else:
                if server.kind == LM_STUDIO:
                    has = self._load(server, has, needed, context)
                try:
                    parsed, usage, stop = self._ask_other(has, system, text, image_png, output, schema, effort, write)
                finally:
                    if self._started:
                        self._unload_later()
            return _once(parsed), usage, stop

    def _ask_ollama(self, server: Server, model: Model, system: list[str], text: str, image_png: bytes | None,
                    output: type, schema: dict, effort: str, write: int, context: int):
        question: dict = {"role": "user", "content": text}
        if image_png is not None:
            question["images"] = [base64.standard_b64encode(image_png).decode("ascii")]
        body = {"model": model.name, "stream": False, "format": schema,
                "messages": [{"role": "system", "content": "\n\n".join(system)}, question],
                "truncate": False,               # an error, rather than a question cut short
                "options": {"num_ctx": context, "num_predict": write, "temperature": 0}}
        if model.thinking:
            body["think"] = effort != "low"
        answer = self._post(body, f"{server.url}/api/chat")
        usage = {"input_tokens": answer.get("prompt_eval_count") or 0, "output_tokens": answer.get("eval_count") or 0}
        if answer.get("done_reason") == "length":
            return None, usage, "max_tokens"
        parsed = parse_json((answer.get("message") or {}).get("content"), output)
        return parsed, usage, "stop" if parsed is not None else "an answer of the wrong shape"

    def _load(self, server: Server, model: Model, needed: int, context: int) -> Model:
        """LM Studio: a running copy of the model that holds the question, started if there is none."""
        for copy, holds in model.loaded.items():
            if holds >= min(needed, context):
                return dataclasses.replace(model, name=copy)
        if model.loaded:                         # yours: a second copy may not fit in memory
            raise ServiceError(f"LM Studio has {model.name} loaded with a context length of {max(model.loaded.values()):,}, and "
                               f"this needs {context:,}: eject the model there, and it is loaded again with enough")
        started = self._post({"model": model.name, "context_length": context}, f"{server.url}/api/v1/models/load")
        name = started.get("instance_id") or model.name
        self._started[name] = server.url
        return dataclasses.replace(model, name=name)

    def _ask_other(self, model: Model, system: list[str], text: str, image_png: bytes | None,
                   output: type, schema: dict, effort: str, write: int):
        body = {"model": model.name, "max_tokens": write, "temperature": 0,
                "messages": [{"role": "system", "content": "\n\n".join(system)},
                             {"role": "user", "content": self._content(text, image_png)}],
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": output.__name__, "strict": True, "schema": schema}}}
        if (level := _level(model.thinks, effort)) and model.name not in self._no_effort:
            try:
                return self._read(self._post(body | {"reasoning_effort": level}), output)
            except ServiceError as error:
                if error.status not in {400, 422} or "reasoning" not in str(error).lower():
                    raise
                self._no_effort.add(model.name)
        return self._read(self._post(body), output)


def _bounded(schema):
    """The schema with an end to its lists: a small model can go on filling one for ever."""
    if isinstance(schema, list):
        return [_bounded(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    return {k: _bounded(v) for k, v in schema.items()} | ({"maxItems": LONGEST} if schema.get("type") == "array" else {})


def _once(answer):
    """The answer without what it repeats in a list, as small models do."""
    for name, value in answer if answer is not None else ():
        if isinstance(value, list):
            setattr(answer, name, [v for n, v in enumerate(value) if v not in value[:n]])
    return answer


def _level(levels: tuple[str, ...] | None, effort: str) -> str | None:
    """The `reasoning_effort` that asks for this effort, of the levels LM Studio
    lists for the model ("off", "on", "low" …); None: leave it to the model."""
    if levels is None:
        return None
    names = {"off": "none", "on": "medium"}
    offered = {names.get(level, level) for level in levels}
    wanted = {"low": ("none", "minimal", "low"), "medium": ("medium", "high"), "high": ("high", "medium")}[effort]
    return next((level for level in wanted if level in offered), None)


def problem_with(choice: Choice) -> str | None:
    """Why the chosen model cannot be used now, or None if it can."""
    try:
        return why_not(look(choice.provider.url), choice.provider.url, choice.model)
    except ServiceError as error:
        return str(error)


def offered(address: str) -> dict:
    """What the settings page shows of the server: its name, its models (those
    that read scans first) and what is wrong, if anything is."""
    here = {"here": on_this_mac(address), "server": None, "models": [], "cloud": 0, "problem": ""}
    try:
        server = look(address)
    except ServiceError as error:
        return here | {"problem": str(error)}
    if server is None:
        return here | {"problem": _nothing(address)}
    models = sorted(server.models, key=lambda m: m.vision is False)
    return here | {"server": server.kind, "url": server.url, "cloud": len(server.cloud),
                   "models": [{"name": m.name, "vision": m.vision} for m in models]}
