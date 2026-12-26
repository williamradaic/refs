"""Models that run on this Mac: finding their server, asking them, and waiting for it."""

import json
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from refs import ask, config, index, ingest, llm, local, providers, records, settings
from refs.web.app import create_app
from test_providers import READING, keychain, lib, read  # noqa: F401 (fixtures)

H = {"X-Refs": "1"}
OLLAMA, STUDIO, OTHER = "http://127.0.0.1:11434", "http://127.0.0.1:1234", "http://127.0.0.1:8080"


def tag(name, *can, **more):
    return {"name": name, "model": name, "capabilities": ["completion", *can],
            "details": {"context_length": 262144}, **more}


@pytest.fixture
def mac(monkeypatch):
    """A made-up Mac: `at[url]` is what answers there (JSON, or a function of the
    request's body), and `at.asked` what was asked."""
    class Mac(dict):
        asked = []

    at = Mac()
    at.asked = []

    def handle(request):
        url, body = str(request.url), json.loads(request.content or b"null")
        at.asked.append((url, body))
        if not any(known.startswith(f"{request.url.scheme}://{request.url.netloc.decode()}/") for known in at):
            raise httpx.ConnectError("refused")
        answer = at.get(url, httpx.Response(404, text="not found"))
        answer = answer(body) if callable(answer) else answer
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    monkeypatch.setattr(local, "_http", lambda timeout=5.0: httpx.Client(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: None)
    providers._clients.clear()
    yield at
    providers._clients.clear()


def ollama(at, *models, answer=None):
    at[f"{OLLAMA}/api/tags"] = {"models": list(models)}
    at[f"{OLLAMA}/api/chat"] = answer or {"message": {"content": json.dumps(READING)}, "done_reason": "stop",
                                          "prompt_eval_count": 3000, "eval_count": 400}


def chosen(model, address=""):
    return providers.of(config.Config(**{**vars(config.load()), "ai_provider": "local", "ai_model": model, "ai_address": address}))


def asked(at, end):
    return [body for url, body in at.asked if url.endswith(end)]


# --- finding a server -------------------------------------------------------------------

def test_the_server_is_found_and_its_models_listed(lib, mac):
    assert local.look() is None
    assert local.offered("")["problem"] == "no LM Studio server or Ollama is running"
    mac[f"{STUDIO}/api/v1/models"] = {"models": [{"type": "embedding", "key": "nomic"}]}
    assert local.offered("")["server"] == "LM Studio"        # nothing to ask in it, though: the other one is better
    ollama(mac, tag("text-only"), tag("sees", "vision"), {**tag("nomic"), "capabilities": ["embedding"]})
    found = local.offered("")
    assert found["server"] == "Ollama" and [m["name"] for m in found["models"]] == ["sees", "text-only"]
    mac[f"{STUDIO}/api/v1/models"] = {"models": [
        {"type": "llm", "key": "qwen/qwen3.5-9b", "capabilities": {"vision": True}, "loaded_instances": []}]}
    found = local.offered("")                                # both have models: LM Studio comes first
    assert found["server"] == "LM Studio" and found["models"] == [{"name": "qwen/qwen3.5-9b", "vision": True}]


def test_any_server_with_a_list_of_models_will_do(lib, mac):
    mac[f"{OTHER}/v1/models"] = {"object": "list", "data": [{"id": "qwen"}, {"id": "text-embedding-3"}]}
    mac[f"{OTHER}/v1/chat/completions"] = {"choices": [{"message": {"content": json.dumps(READING)}, "finish_reason": "stop"}],
                                           "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    choice = chosen("qwen", OTHER)
    reading, usage = read(providers.client(choice.provider, ""), choice)
    [body] = asked(mac, "/chat/completions")
    assert reading.title == READING["title"] and usage["cost"] == 0
    assert body["response_format"]["type"] == "json_schema" and "reasoning_effort" not in body


def test_models_on_ollamas_own_servers_are_never_used(lib, mac):
    ollama(mac, tag("gpt-oss:120b-cloud", remote_host="https://ollama.com:443"), tag("big", remote_model="big"),
           {"name": "old:cloud"}, tag("mine"))
    found = local.offered("")
    assert [m["name"] for m in found["models"]] == ["mine"] and found["cloud"] == 3
    for name in ("gpt-oss:120b-cloud", "big", "new:cloud"):
        choice = chosen(name)
        with pytest.raises(llm.ServiceError, match="runs on Ollama's servers"):
            read(providers.client(choice.provider, ""), choice)
    assert asked(mac, "/api/chat") == []


@pytest.mark.parametrize("typed, kept", [
    ("", ""), ("localhost:11434", "http://localhost:11434"), (" http://127.0.0.1:1234/v1/ ", "http://127.0.0.1:1234"),
    ("https://box.example/llm/", "https://box.example/llm")])
def test_an_address_is_tidied(typed, kept):
    assert local.clean_address(typed) == kept


@pytest.mark.parametrize("typed", ["ftp://x", "http://", "two words", "localhost:port", "http://me:pw@host"])
def test_what_is_no_address_is_refused(lib, typed):
    with pytest.raises(settings.SettingError):
        settings.save({"ai_address": typed})


def test_an_address_elsewhere_is_told_apart():
    assert all(map(local.on_this_mac, ["", "http://localhost:1", "http://127.0.0.1:1", "http://[::1]:1"]))
    assert not any(map(local.on_this_mac, ["http://192.168.1.5:11434", "http://localhost.example.com", "https://ollama.com"]))


def test_the_macs_proxy_is_not_used(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    with local._http() as http:
        assert not http._mounts


# --- asking ----------------------------------------------------------------------------------

def test_ollama_is_given_room_for_the_question(lib, mac):
    ollama(mac, tag("qwen3.5:4b", "vision", "thinking"))
    choice = chosen("qwen3.5:4b")
    api = providers.client(choice.provider, "")
    reading, usage = read(api, choice)
    assert reading.title == READING["title"] and usage == {"input_tokens": 3000, "output_tokens": 400, "cost": 0}
    read(api, choice, text="word " * 12000, effort="high")
    small, large = asked(mac, "/api/chat")
    assert small["options"]["num_ctx"] == 16384 and small["think"] is False and small["truncate"] is False
    assert large["options"]["num_ctx"] == 65536 and large["think"] is True
    assert small["format"]["properties"]["authors"]["maxItems"] == local.LONGEST
    assert '"appendix_to"' in small["messages"][0]["content"]        # the shape is said in words too


def test_what_a_small_model_repeats_is_dropped(lib, mac):
    ollama(mac, tag("small"), answer={"message": {"content": json.dumps({**READING, "authors": READING["authors"] * 5})},
                                      "done_reason": "stop"})
    choice = chosen("small")
    reading, _ = read(providers.client(choice.provider, ""), choice)
    assert len(reading.authors) == 1
    assert "think" not in asked(mac, "/api/chat")[0]


def test_a_scan_needs_a_model_that_sees(lib, mac):
    ollama(mac, tag("blind"), tag("sees", "vision"))
    for name in ("blind", "sees"):
        choice = chosen(name)
        api = providers.client(choice.provider, "")
        if name == "blind":
            with pytest.raises(llm.ServiceError, match="cannot read images"):
                read(api, choice, text=None, image_png=b"png")
        else:
            read(api, choice, text=None, image_png=b"png")
    [body] = asked(mac, "/api/chat")
    assert body["messages"][1]["images"] == ["cG5n"]


def studio(at, loaded=(), levels=("off", "on")):
    at[f"{STUDIO}/api/v1/models"] = {"models": [{
        "type": "llm", "key": "qwen", "max_context_length": 40000,
        "capabilities": {"vision": True, "reasoning": {"allowed_options": list(levels), "default": "on"}},
        "loaded_instances": [{"id": i, "config": {"context_length": c}} for i, c in loaded]}]}
    at[f"{STUDIO}/api/v1/models/load"] = {"status": "loaded", "instance_id": "qwen"}
    # (Some models' answers come back under their thinking.)
    at[f"{STUDIO}/v1/chat/completions"] = {"choices": [{"finish_reason": "stop", "message": {
        "content": "", "reasoning_content": json.dumps(READING)}}]}


def test_lm_studio_loads_the_model_with_room_enough(lib, mac):
    choice = chosen("qwen")
    studio(mac)
    api = providers.client(choice.provider, "")
    assert read(api, choice)[0].title == READING["title"]
    assert asked(mac, "/load") == [{"model": "qwen", "context_length": 16384}]
    api._rest.cancel()
    api._unload()                                            # after five idle minutes: its memory is given back
    assert asked(mac, "/unload") == [{"instance_id": "qwen"}]
    studio(mac, loaded=[("qwen:2", 20000)])                  # loaded already: that one is asked
    read(api, choice)
    assert len(asked(mac, "/load")) == 1
    last = asked(mac, "/chat/completions")[-1]
    assert last["model"] == "qwen:2" and last["reasoning_effort"] == "none"
    studio(mac, loaded=[("qwen", 4096)])                     # yours, and too small: not touched
    with pytest.raises(llm.ServiceError, match="context length of 4,096"):
        read(api, choice)
    api.close()
    assert len(asked(mac, "/load")) == len(asked(mac, "/unload")) == 1


def test_effort_goes_by_what_the_model_has():
    assert [local._level(("off", "on"), e) for e in providers.EFFORTS] == ["none", "medium", "medium"]
    assert [local._level(("low", "medium", "high"), e) for e in providers.EFFORTS] == ["low", "medium", "high"]
    assert local._level(None, "low") is None


def test_a_server_that_wants_a_key_says_so(lib, mac):
    mac[f"{STUDIO}/api/v1/models"] = httpx.Response(401, json={"error": "unauthorized"})
    assert "asks for a key" in local.offered(STUDIO)["problem"]


# --- the settings ------------------------------------------------------------------------------

def test_choosing_a_model_on_this_mac(lib, mac, keychain):
    client = TestClient(create_app(watch=False))
    ollama(mac, tag("qwen3.5:4b", "vision"))
    assert client.post("/api/settings/local", json={"address": ""}).status_code in {400, 403}     # not from another site
    assert client.post("/api/settings/local", json={"address": "a b"}, headers=H).status_code == 400
    assert client.post("/api/settings/local", json={}, headers=H).json()["models"][0]["name"] == "qwen3.5:4b"

    def save(**changes):
        return client.post("/api/settings", json={"changes": {"ai_provider": "local", **changes}}, headers=H)

    assert save().status_code == 200                         # no model yet: as without a key
    assert settings.api_key_status(config.load()) == "missing" and ingest.reader(config.load()) is None
    assert save(ai_model="nope").json() == {"error": "Ollama has no model called nope", "key": "ai_model"}
    shown = save(ai_model="qwen3.5:4b").json()["ai"]
    assert shown["name"] == "qwen3.5:4b" and shown["local"] and shown["per_pdf"] == 0
    assert isinstance(llm.client(config.load()), local.Client)
    assert client.post("/api/settings/key", json={"key": "12345678", "provider": "local"}, headers=H).status_code == 400


# --- while the server is closed -----------------------------------------------------------------

def paper():
    import pdfs
    cfg = config.load()
    path = cfg.absolute(cfg.library) / "a.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pdfs.make(["An Unnumbered Paper\nAda Byron\n" + "We study things. " * 60]))
    return path


def test_a_pdf_waits_for_a_closed_server(lib, mac, keychain):
    from refs import scan
    settings.save({"ai_provider": "local", "ai_model": "qwen3.5:4b"})
    paper()
    cfg = config.load()
    with closing(index.connect(cfg)) as conn:
        scan.scan(cfg, conn)
        todo = [p for p in ingest.unread_files(cfg, conn) if p[0].endswith("/a.pdf")]
        [item] = ingest.ingest(cfg, conn, todo)
        assert item.put_off and "no LM Studio server or Ollama is running" in item.skipped
        assert records.load_read(cfg, item.file_hash) is None       # not a failed reading: still to do
        assert "running" in ingest.why_not(conn, item.file_hash)


def test_searching_with_a_local_model_ignores_the_spent_limit(lib, mac, monkeypatch):
    settings.save({"ai_provider": "local", "ai_model": "qwen3.5:4b"})
    monkeypatch.setattr(ask, "spent_this_month", lambda conn: 99.0)
    item = {"work_id": "w1", "hash": "h1", "authors": ["Berry"], "year": 1995, "title": "Cars", "venue": "", "kind": "paper",
            "tags": [], "description": "", "status": "verified", "locations": []}
    monkeypatch.setattr(index, "search", lambda *a, **k: [item])
    ollama(mac, tag("qwen3.5:4b"), answer={"message": {"content": '{"matches": [{"id": "1", "why": "cars"}]}'}, "done_reason": "stop"})
    cfg = config.load()
    with closing(index.connect(cfg)) as conn:
        found = ask.search(cfg, conn, ["paper", "on", "cars"], {}, mode="force")
    assert found.asked and found.message == "ranked by qwen3.5:4b from 1 candidates (free)"
