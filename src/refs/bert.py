"""The search model, run with numpy alone.

The bge models are BERT encoders: a published network of a few matrix products
per layer, small enough that numpy runs it well (on a Mac, through Apple's own
Accelerate library). Running it here, instead of through an inference package,
keeps refs installable on a new Python or macOS as soon as numpy is.

Three files of the model's page on Hugging Face are needed, downloaded once:
its configuration, its tokenizer and its weights (safetensors: a JSON table of
names, shapes and offsets, then the numbers).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

FILES = ("config.json", "tokenizer.json", "model.safetensors")       # the largest last
URL = "https://huggingface.co/{model}/resolve/main/{file}"
BATCH = 8               # larger ones were slower: they outgrow the processor's cache


def folder(cache: Path, model: str) -> Path:
    return cache / model.replace("/", "--")


def downloaded(cache: Path, model: str) -> bool:
    return all((folder(cache, model) / name).is_file() for name in FILES)


def download(cache: Path, model: str) -> Path:
    """Fetch what is missing of the model. A file gets its name only once it is
    complete, so an interrupted download is never mistaken for a model."""
    import httpx

    where = folder(cache, model)
    where.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if (where / name).is_file():
            continue
        handle, part = tempfile.mkstemp(dir=where, prefix=f".{name}-")
        try:
            with os.fdopen(handle, "wb") as out, httpx.stream(
                    "GET", URL.format(model=model, file=name), follow_redirects=True, timeout=60) as answer:
                answer.raise_for_status()
                for chunk in answer.iter_bytes(1 << 20):
                    out.write(chunk)
            os.replace(part, where / name)
        finally:
            Path(part).unlink(missing_ok=True)
    return where


def read_weights(path: Path) -> dict[str, "np.ndarray"]:
    """The arrays of a .safetensors file, as float32."""
    import numpy as np

    kinds = {"F64": "<f8", "F32": "<f4", "F16": "<f2"}
    data = np.memmap(path, dtype=np.uint8, mode="r")
    size = int.from_bytes(data[:8].tobytes(), "little")
    table = json.loads(data[8:8 + size].tobytes())
    arrays = {}
    for name, about in table.items():
        if name == "__metadata__" or about["dtype"] not in kinds:      # e.g. position ids, whole numbers
            continue
        start, end = about["data_offsets"]
        raw = data[8 + size + start:8 + size + end].tobytes()
        arrays[name.removeprefix("bert.")] = (
            np.frombuffer(raw, dtype=kinds[about["dtype"]]).reshape(about["shape"]).astype(np.float32))
    return arrays


def _gelu(x: "np.ndarray") -> "np.ndarray":
    """x · Φ(x), in place; Φ is the normal distribution function (Abramowitz and
    Stegun 7.1.26: off by at most 1e-7). Half of the model's time went here until
    it worked in pieces that fit the processor's cache."""
    import numpy as np

    flat = x.reshape(-1)
    for start in range(0, flat.size, 16384):
        piece = flat[start:start + 16384]
        size = np.abs(piece)
        z = size * np.float32(0.7071067811865476)
        t = z * np.float32(0.3275911)
        t += 1
        np.reciprocal(t, out=t)
        tail = t * np.float32(1.061405429)
        for factor in (-1.453152027, 1.421413741, -0.284496736, 0.254829592):
            tail += np.float32(factor)
            tail *= t
        z *= z
        np.negative(z, out=z)
        np.exp(z, out=z)
        tail *= z
        tail *= size
        tail *= np.float32(0.5)                  # |x| · (1 - Φ(|x|))
        np.maximum(piece, 0, out=piece)
        piece -= tail
    return x


class Bert:
    """Texts in, one unit-length vector per text out."""

    def __init__(self, where: Path):
        from tokenizers import Tokenizer

        about = json.loads((where / "config.json").read_text(encoding="utf-8"))
        if about.get("model_type") != "bert" or about.get("hidden_act") != "gelu":
            raise ValueError(f"{where.name}: refs can only run BERT models such as BAAI/bge-small-en-v1.5")
        self.heads: int = about["num_attention_heads"]
        self.eps: float = about["layer_norm_eps"]
        self.tokenizer = Tokenizer.from_file(str(where / "tokenizer.json"))
        self.tokenizer.enable_truncation(about["max_position_embeddings"])
        self.tokenizer.no_padding()
        weights = read_weights(where / "model.safetensors")
        self.words = weights["embeddings.word_embeddings.weight"]
        self.places = weights["embeddings.position_embeddings.weight"] \
            + weights["embeddings.token_type_embeddings.weight"][0]
        self.first_norm = self._pair(weights, "embeddings.LayerNorm")
        parts = ("attention.self.query", "attention.self.key", "attention.self.value", "attention.output.dense",
                 "attention.output.LayerNorm", "intermediate.dense", "output.dense", "output.LayerNorm")
        self.layers = [[self._pair(weights, f"encoder.layer.{n}.{part}") for part in parts]
                       for n in range(about["num_hidden_layers"])]

    @staticmethod
    def _pair(weights: dict, name: str) -> tuple["np.ndarray", "np.ndarray"]:
        weight = weights[f"{name}.weight"]
        return (weight.T.copy() if weight.ndim == 2 else weight), weights[f"{name}.bias"]

    def _norm(self, x: "np.ndarray", pair: tuple) -> "np.ndarray":
        import numpy as np

        x = x - x.mean(axis=-1, keepdims=True)
        x /= np.sqrt((x * x).mean(axis=-1, keepdims=True) + np.float32(self.eps))
        return x * pair[0] + pair[1]

    def run(self, ids: "np.ndarray", mask: "np.ndarray") -> "np.ndarray":
        """The last layer, for token ids and a mask (1 = a token, 0 = padding), both texts × length."""
        import numpy as np

        texts, length = ids.shape
        x = self._norm(self.words[ids] + self.places[:length], self.first_norm)
        size = x.shape[-1] // self.heads
        hide = np.where(mask[:, None, None, :] == 1, np.float32(0), np.float32(-1e9))

        def split(y: "np.ndarray") -> "np.ndarray":
            return y.reshape(texts, length, self.heads, size).transpose(0, 2, 1, 3)

        for query, key, value, mix, norm1, widen, narrow, norm2 in self.layers:
            q, k, v = (split(x @ w + b) for w, b in (query, key, value))
            scores = q @ k.transpose(0, 1, 3, 2)
            scores *= np.float32(size ** -0.5)
            scores += hide
            scores -= scores.max(axis=-1, keepdims=True)
            np.exp(scores, out=scores)
            scores /= scores.sum(axis=-1, keepdims=True)
            seen = (scores @ v).transpose(0, 2, 1, 3).reshape(texts, length, -1)
            x = self._norm(x + seen @ mix[0] + mix[1], norm1)
            x = self._norm(x + _gelu(x @ widen[0] + widen[1]) @ narrow[0] + narrow[1], norm2)
        return x

    def embed(self, texts: list[str]) -> "np.ndarray":
        """The first token's vector, which bge models are trained to make the text's."""
        import numpy as np

        tokens = [e.ids for e in self.tokenizer.encode_batch(texts)]
        rows = np.zeros((len(texts), self.words.shape[1]), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda i: len(tokens[i]))      # like lengths together: less padding
        for start in range(0, len(order), BATCH):
            batch = order[start:start + BATCH]
            longest = len(tokens[batch[-1]])
            ids = np.zeros((len(batch), longest), dtype=np.int64)
            mask = np.zeros_like(ids)
            for row, i in enumerate(batch):
                ids[row, :len(tokens[i])] = tokens[i]
                mask[row, :len(tokens[i])] = 1
            rows[batch] = self.run(ids, mask)[:, 0]
        return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-12)
