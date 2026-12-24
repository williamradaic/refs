"""The search model run with numpy (bert.py), against the reference implementation.

tests/data/tiny-bert is a BERT of the bge models' kind with random weights, two
layers and a made-up vocabulary, saved by Hugging Face's `transformers`
together with the vectors it computed for a few texts of 1 to 700 words.
"""

import json
import shutil
from pathlib import Path

import httpx
import numpy as np
import pytest

from refs import bert, embed

TINY = Path(__file__).parent / "data" / "tiny-bert"


def test_the_vectors_are_the_reference_implementations():
    texts = json.loads((TINY / "texts.json").read_text())
    vectors = bert.Bert(TINY).embed(texts)
    assert np.abs(vectors - np.load(TINY / "vectors.npy")).max() < 1e-5


def test_gelu():
    from math import erf, sqrt
    x = np.linspace(-9, 9, 40_001, dtype=np.float32)
    exact = np.array([v * (1 + erf(v / sqrt(2))) / 2 for v in x.tolist()])
    assert np.abs(bert._gelu(x.copy()) - exact).max() < 2e-6


def test_other_kinds_of_model_are_refused(tmp_path):
    shutil.copytree(TINY, tmp_path / "m")
    (tmp_path / "m" / "config.json").write_text('{"model_type": "gpt2"}')
    with pytest.raises(ValueError, match="BERT"):
        bert.Bert(tmp_path / "m")


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """Hugging Face, serving the tiny model; `hub.broken` names a file that breaks off."""
    class Hub:
        broken, asked = None, []

        @staticmethod
        def answer(request):
            name = request.url.path.rsplit("/", 1)[-1]
            Hub.asked.append(name)
            if name == Hub.broken:
                def half():
                    yield b"half"
                    raise httpx.ReadError("cut off")
                return httpx.Response(200, content=half())
            return httpx.Response(200, content=(TINY / name).read_bytes())

    Hub.asked = []
    client = httpx.Client(transport=httpx.MockTransport(Hub.answer))
    monkeypatch.setattr(httpx, "stream", client.stream)
    monkeypatch.setattr(embed, "CACHE_DIR", tmp_path / "refs" / "models")
    monkeypatch.setattr(embed, "_encoders", {})
    embed.set_encoder(None)
    return Hub


def test_the_model_is_downloaded_once_and_replaces_fastembeds_copy(hub):
    old = embed.CACHE_DIR.parent / "fastembed"
    old.mkdir(parents=True)
    encode = embed.encoder("BAAI/bge-small-en-v1.5")
    assert encode(["w1 w2", "w3"], False).shape == (2, 16)
    assert bert.downloaded(embed.CACHE_DIR, "BAAI/bge-small-en-v1.5") and not old.exists()
    embed._encoders.clear()
    embed.encoder("BAAI/bge-small-en-v1.5")
    assert hub.asked == list(bert.FILES)


def test_a_download_that_breaks_off_is_not_taken_for_a_model(hub):
    hub.broken = "model.safetensors"
    with pytest.raises(httpx.ReadError):
        embed.encoder("BAAI/bge-small-en-v1.5")
    assert not bert.downloaded(embed.CACHE_DIR, "BAAI/bge-small-en-v1.5")
    where = bert.folder(embed.CACHE_DIR, "BAAI/bge-small-en-v1.5")
    assert sorted(p.name for p in where.iterdir()) == ["config.json", "tokenizer.json"]
    hub.broken = None
    embed.encoder("BAAI/bge-small-en-v1.5")
    assert hub.asked.count("config.json") == 1
