"""AI services other than Claude: what is sent, what comes back, what it costs."""

import json
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from refs import budget, cli, compare, config, extract, index, keys, llm, providers, records, resolve, settings
from refs.web.app import create_app

H = {"X-Refs": "1"}
READING = {"kind": "paper", "title": "Automobile Prices in Market Equilibrium", "appendix_to": None,
           "authors": [{"given": "Steven", "family": "Berry"}], "year": 1995, "venue": "Econometrica",
           "volume": "63", "issue": None, "pages": None, "is_working_paper": False, "description": "What it finds.",
           "fields": [], "methods": [], "topics": [], "confidence": "high", "notes": None}


def reply(content=None, usage=None, finish="stop", **message):
    return httpx.Response(200, json={
        "choices": [{"finish_reason": finish, "message": {
            "content": json.dumps(READING) if content is None else content, **message}}],
        "usage": usage or {"prompt_tokens": 5000, "completion_tokens": 1000, "total_tokens": 6000}})


def service(provider, *answers):
    """A client whose service gives these answers in turn, and the requests it got."""
    got, left = [], list(answers)

    def handle(request):
        got.append((request, json.loads(request.content)))
        return left.pop(0)

    http = httpx.Client(transport=httpx.MockTransport(handle))
    return providers.Compatible(providers.PROVIDERS[provider], "sk-test-key", http), got


def choice(provider, model=None):
    p = providers.PROVIDERS[provider]
    return providers.Choice(p, model or p.model)


def read(api, chosen, **kw):
    return llm.read(api, chosen, **{"text": "BY STEVEN BERRY", "image_png": None, "pages": 50,
                                    "known_topics": ["demand"], "effort": "low",
                                    "fields": ["finance"], "methods": ["theory"], **kw})


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: None)
    for p in providers.PROVIDERS.values():
        monkeypatch.delenv(p.key_env, raising=False)


# --- the request ----------------------------------------------------------------------

@pytest.mark.parametrize("provider", ["openai", "google", "openrouter"])
def test_a_paper_is_read(provider):
    api, got = service(provider, reply())
    reading, usage = read(api, choice(provider))
    assert reading.title == READING["title"] and reading.authors[0].family == "Berry"
    request, body = got[0]
    assert str(request.url) == providers.PROVIDERS[provider].url + "/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test-key"
    assert "BY STEVEN BERRY" in body["messages"][1]["content"][0]["text"]
    assert "demand" in body["messages"][0]["content"]
    if provider == "openrouter":
        assert body["reasoning"] == {"effort": "low"} and body["max_tokens"] == 16000
        assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
    else:
        assert body["reasoning_effort"] == "low" and body["max_completion_tokens"] == 16000
        assert "provider" not in body


def test_a_scan_is_sent_as_an_image():
    api, got = service("google", reply())
    read(api, choice("google"), text=None, image_png=b"\x89PNG")
    image, words = got[0][1]["messages"][1]["content"]
    assert image["image_url"]["url"].startswith("data:image/png;base64,") and "scanned" in words["text"]


def test_the_schema_is_strict_and_self_contained():
    schema = providers.strict_schema(llm.Reading)
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text and "default" not in text
    assert schema["properties"]["title"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert set(schema["required"]) == set(llm.Reading.model_fields)
    person = schema["properties"]["authors"]["items"]
    assert person["additionalProperties"] is False and person["required"] == ["given", "family"]


# --- the cost ---------------------------------------------------------------------------

def test_cost_from_list_prices_counts_hidden_thinking_and_cached_input():
    api, _ = service("google", reply(usage={"prompt_tokens": 5000, "completion_tokens": 200, "total_tokens": 6000,
                                            "prompt_tokens_details": {"cached_tokens": 4000}}))
    _, usage = read(api, choice("google"))
    assert llm.cost(usage) == pytest.approx((1000 * 0.30 + 1000 * 2.50 + 4000 * 0.03) / 1e6)


def test_openrouter_says_what_it_charged():
    api, _ = service("openrouter", reply(usage={"prompt_tokens": 5000, "completion_tokens": 1000, "cost": 0.00042}))
    assert llm.cost(read(api, choice("openrouter", "some/new-model"))[1]) == 0.00042


def test_an_unlisted_model_counts_at_the_highest_price():
    p = providers.PROVIDERS["openai"]
    new = choice("openai", "gpt-9")
    assert not new.listed and all(new.per_pdf >= choice("openai", m).per_pdf for m in p.prices)


def test_records_from_before_keep_their_haiku_cost():
    assert llm.cost({"input_tokens": 5000, "output_tokens": 1000}) == pytest.approx(0.001)
    assert llm.cost({}) == 0


# --- trouble ------------------------------------------------------------------------------

def error(status, message="", **more):
    return httpx.Response(status, json={"error": {"message": message, **more}})


def test_busy_is_tried_again():
    api, got = service("openai", error(429, "slow down"), error(503), reply())
    assert read(api, choice("openai"))[0].year == 1995 and len(got) == 3


def test_an_error_inside_a_good_answer_is_an_error():
    broken = httpx.Response(200, json={"choices": [{"error": {"code": 502, "message": "host died"}}]})
    api, got = service("openrouter", broken, reply())
    assert read(api, choice("openrouter"))[0].year == 1995 and len(got) == 2


@pytest.mark.parametrize("answer, says", [
    (error(401, "Incorrect API key provided: sk-ab***yz"), "OpenAI rejected the API key"),
    (error(429, "quota", code="insufficient_quota"), "out of credit"),
    (error(400, "bad schema"), "bad schema"),
])
def test_what_cannot_be_helped_is_said_once(answer, says):
    api, got = service("openai", answer)
    with pytest.raises(llm.ServiceError, match=says) as raised:
        read(api, choice("openai"))
    assert len(got) == 1 and "sk-ab" not in str(raised.value)


DEPLETED = "Your prepayment credits are depleted. Please go to AI Studio to manage your project and billing."
KEY_LIMIT = {"limit_source": "openrouter_key_limit"}


@pytest.mark.parametrize("provider, answer, says", [
    ("openai", error(429, "The balance is depleted.", code="credit_balance_exhausted"), "OpenAI account is out of credit"),
    ("openai", error(429, "x", type="insufficient_quota", code=None), "OpenAI account is out of credit"),
    ("openai", error(429, "x", type="insufficient_quota", code="project_spend_limit_exceeded"), "limit set at OpenAI"),
    ("google", error(402, DEPLETED, code=402), "Google account is out of credit"),
    ("google", httpx.Response(429, json=[{"error": {"code": 429, "message": DEPLETED}}]), "Google account is out of credit"),
    ("openrouter", error(402, "Insufficient credits", code=402), "OpenRouter account is out of credit"),
    ("openrouter", error(403, "Key limit exceeded", code=403, metadata=KEY_LIMIT), "limit set at OpenRouter"),
])
def test_no_money_left_is_said_at_once(provider, answer, says):
    api, got = service(provider, answer)
    with pytest.raises(llm.ServiceError, match=says):
        read(api, choice(provider))
    assert len(got) == 1


def test_a_model_openrouter_keeps_from_the_account():
    said = "The request is prohibited due to a violation of provider Terms Of Service."
    api, got = service("openrouter", error(403, said, code=403))
    with pytest.raises(llm.ServiceError, match="does not let this account use this model"):
        read(api, choice("openrouter", "google/gemini-3.5-flash-lite"))
    assert len(got) == 1


def test_too_much_at_once_for_the_balance_is_tried_again():
    busy = error(402, "in flight", code=402, metadata={"limit_source": "openrouter_in_flight_budget"})
    api, got = service("openrouter", busy, reply())
    assert read(api, choice("openrouter"))[0].year == 1995 and len(got) == 2


def test_googles_error_in_a_list():
    bad = httpx.Response(400, json=[{"error": {"code": 400, "message": "Please pass a valid API key"}}])
    api, _ = service("google", bad)
    with pytest.raises(llm.ServiceError, match="Google rejected the API key"):
        read(api, choice("google"))


@pytest.mark.parametrize("provider, refusal", [
    ("openai", (400, "Unrecognized request argument supplied: reasoning_effort")),
    ("openrouter", (404, "No endpoints found that can handle the requested parameters.")),
])
def test_a_model_without_effort_is_asked_without_it(provider, refusal):
    api, got = service(provider, error(*refusal), reply(), reply())
    read(api, choice(provider)), read(api, choice(provider))
    assert [("reasoning" in b or "reasoning_effort" in b) for _, b in got] == [True, False, False]


@pytest.mark.parametrize("answer, why", [
    (reply(finish="length"), "max_tokens"), (reply("", refusal="no"), "refusal"),
    (reply("{}"), "wrong shape")])
def test_no_usable_answer_still_counts_its_cost(answer, why):
    api, _ = service("openai", answer)
    with pytest.raises(llm.ReadingError, match=why) as raised:
        read(api, choice("openai"))
    assert llm.cost(raised.value.usage) == pytest.approx(0.001)


def test_json_in_a_code_block_is_read():
    api, _ = service("openrouter", reply(f"```json\n{json.dumps(READING)}\n```"))
    assert read(api, choice("openrouter"))[0].year == 1995


# --- keys and settings ----------------------------------------------------------------------

@pytest.fixture
def keychain(monkeypatch):
    kept = {}
    monkeypatch.setattr("keyring.get_password", lambda s, a: kept.get(a))
    monkeypatch.setattr("keyring.set_password", lambda s, a, k: kept.__setitem__(a, k))
    monkeypatch.setattr("keyring.delete_password", lambda s, a: kept.pop(a))
    keys.invalidate_cache()
    yield kept
    keys.invalidate_cache()


@pytest.fixture
def lib(tmp_path, monkeypatch, keychain):
    root = tmp_path / "Dropbox"
    (root / "phd").mkdir(parents=True)
    (root / "papers-dump").mkdir()
    monkeypatch.setenv("REFS_DROPBOX_ROOT", str(root))
    monkeypatch.setenv("REFS_INDEX_DB", str(tmp_path / "index.db"))
    monkeypatch.setenv("REFS_CONFIG", str(tmp_path / "config.toml"))
    return root


def checked(monkeypatch, *answers):
    asked, left = [], list(answers)

    def get(url, **kw):
        asked.append(url)
        return left.pop(0)

    monkeypatch.setattr(httpx, "get", get)
    return asked


def test_a_key_is_checked_for_free(monkeypatch):
    ok = httpx.Response(200, json={})
    asked = checked(monkeypatch, ok, ok, ok)
    assert providers.problem_with(choice("openai"), "sk-12345678") is None
    assert providers.problem_with(choice("openrouter"), "sk-or-12345678") is None
    assert asked == ["https://api.openai.com/v1/models/gpt-6-luna", "https://openrouter.ai/api/v1/key",
                     "https://openrouter.ai/api/v1/model/thinkingmachines/inkling-2-mini"]
    assert "starts with sk-or-" in providers.problem_with(choice("openrouter"), "sk-12345678")
    checked(monkeypatch, error(400, "Please pass a valid API key"))
    assert providers.problem_with(choice("google"), "12345678") == "Google rejected that key"
    checked(monkeypatch, error(404))
    assert providers.problem_with(choice("google", "gemini-0"), "12345678") == "Google has no model called gemini-0"


def test_each_service_has_its_own_key(lib, keychain, monkeypatch):
    monkeypatch.setattr(providers, "problem_with", lambda chosen, key: None)
    client = TestClient(create_app(watch=False))
    answer = client.post("/api/settings/key", json={"key": "sk-openai", "provider": "openai"}, headers=H)
    assert answer.json() == {"key": "set"} and keychain == {"openai-api-key": "sk-openai"}
    with pytest.raises(SystemExit, match="Anthropic"):      # Claude is still the one in use
        llm.client(config.load())
    client.post("/api/settings", json={"changes": {"ai_provider": "openai"}}, headers=H)
    assert isinstance(llm.client(config.load()), providers.Compatible)
    shown = client.get("/api/settings")
    assert "sk-openai" not in shown.text and shown.json()["ai"]["name"] == "OpenAI"
    assert client.post("/api/settings/key", json={"key": "x", "provider": "nobody"}, headers=H).status_code == 400


def test_another_service_starts_with_its_own_model(lib):
    settings.save({"ai_model": "claude-sonnet-5-6"})
    assert providers.of(config.load()).model == "claude-sonnet-5-6"
    settings.save({"ai_provider": "google"})
    assert providers.of(config.load()).model == providers.PROVIDERS["google"].model
    with pytest.raises(settings.SettingError):
        settings.save({"ai_provider": "nobody"})
    with pytest.raises(settings.SettingError):
        settings.save({"ai_model": "two words"})


def test_a_model_the_service_lacks_is_not_saved(lib, keychain, monkeypatch):
    client = TestClient(create_app(watch=False))
    changes = {"changes": {"ai_provider": "google", "ai_model": "gemini-0"}}
    keychain["google-api-key"] = "12345678"
    checked(monkeypatch, error(404))
    answer = client.post("/api/settings", json=changes, headers=H)
    assert answer.status_code == 400 and answer.json()["key"] == "ai_model"
    keys.invalidate_cache()
    checked(monkeypatch, error(500))                         # cannot be asked: saved
    assert client.post("/api/settings", json=changes, headers=H).status_code == 200


def test_uninstall_takes_every_key(lib, keychain):
    from refs import doctor
    keychain |= {"anthropic-api-key": "a", "openrouter-api-key": "b"}
    items = [what for what, _ in doctor.leftovers(config.load(), True, False)]
    assert "the Anthropic API key in the Keychain" in items and "the OpenRouter API key in the Keychain" in items
    doctor.uninstall(config.load(), True, False)
    assert keychain == {}


# --- refs compare ------------------------------------------------------------------------------

def test_compare_scores_efforts_and_leaves_the_library_alone(lib, keychain, monkeypatch, capsys):
    cfg = config.load()
    record = resolve.Record(title=READING["title"], year=1995, authors=[{"given": "Steven", "family": "Berry"}])
    with closing(index.connect(cfg)) as conn:
        for path, h in [("phd/a.pdf", "h1"), ("phd/referee/secret.pdf", "h2")]:
            conn.execute("INSERT INTO paths (path, hash) VALUES (?, ?)", (path, h))
            records.write_json(records.reads_dir(cfg) / f"{h}.json", {
                "hash": h, "status": "verified", "reading": READING, "registry": {"record": record.to_dict()}})
        conn.commit()
    before = {p: p.read_bytes() for p in cfg.absolute(cfg.state_dir).rglob("*") if p.is_file()}
    monkeypatch.setattr(extract, "read_pdf", lambda path, **kw: extract.PdfInfo(pages=9, has_text=True, text="x"))
    wrong = json.dumps({**READING, "title": "Something Else Entirely"})
    api, got = service("openai", reply(wrong), reply())
    monkeypatch.setattr(providers, "client", lambda provider, key: api)
    keychain["openai-api-key"] = "sk-openai"

    command = ["compare", "--model", "openai", "--effort", "low", "high", "--misses"]
    assert cli.main(command) == 1 and got == []              # says the cost, spends nothing
    assert cli.main([*command, "--yes"]) == 0
    out = capsys.readouterr().out
    assert [b["reasoning_effort"] for _, b in got] == ["low", "high"]      # one paper: not the confidential one
    assert "Something Else Entirely" in out and "effort low: 1 differ" in out and "effort high: 0 differ" in out
    assert before == {p: p.read_bytes() for p in cfg.absolute(cfg.state_dir).rglob("*") if p.is_file()}
    with closing(index.connect(cfg)) as conn:
        assert budget.spent_this_month(conn) == pytest.approx(0.002)


def test_compare_wants_every_author_and_no_extra(lib, monkeypatch):
    three = [{"family": f} for f in ("Berry", "Levinsohn", "Pakes")]
    api, _ = service("openai", reply())
    monkeypatch.setattr(extract, "read_pdf", lambda *a, **k: extract.PdfInfo(pages=9, has_text=True, text="x"))
    [score] = compare.run(config.load(), [("a.pdf", {"title": READING["title"], "authors": three, "year": 1995})],
                          [(api, choice("openai"), "low")])
    assert score.title == 1 and score.authors == 0 and score.year == 1


def test_compare_names_a_different_year(lib, monkeypatch):
    api, _ = service("openai", reply())
    monkeypatch.setattr(extract, "read_pdf", lambda *a, **k: extract.PdfInfo(pages=9, has_text=True, text="x"))
    [score] = compare.run(config.load(), [("a.pdf", {"title": READING["title"], "authors": [{"family": "Berry"}],
                                                     "year": 1993})], [(api, choice("openai"), "low")])
    assert score.year == 0 and score.misses == ["a.pdf: year 1995, the registry has 1993"]
