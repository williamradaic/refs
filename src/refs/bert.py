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

from contextlib import nullcontext
import json
import math
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

FILES = ("config.json", "tokenizer.json", "model.safetensors")       # the largest last
URL = "https://huggingface.co/{model}/resolve/main/{file}"
BATCH = 8               # larger ones were slower: they outgrow the processor's cache
_MAX_FILE_BYTES = 500 * 1024 * 1024
_TOKEN_BUDGET = 1024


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
    missing = [name for name in FILES if not (where / name).is_file()]
    if not missing:
        return where

    # Reuse one httpx.Client in normal operation; honor monkeypatched httpx.stream in tests.
    use_client = httpx.stream is getattr(httpx._api, "stream", None)
    ctx = httpx.Client(follow_redirects=True, timeout=60) if use_client else nullcontext()
    with ctx as client:
        for name in missing:
            handle, part = tempfile.mkstemp(dir=where, prefix=f".{name}-")
            try:
                url = URL.format(model=model, file=name)
                req = (client.stream("GET", url) if client is not None
                       else httpx.stream("GET", url, follow_redirects=True, timeout=60))
                with os.fdopen(handle, "wb") as out, req as answer:
                    answer.raise_for_status()
                    content_length = answer.headers.get("content-length")
                    if content_length:
                        try:
                            if int(content_length) > _MAX_FILE_BYTES:
                                raise ValueError(f"{name}: exceeds maximum allowed size")
                        except ValueError as err:
                            if "maximum allowed size" in str(err):
                                raise
                    written = 0
                    for chunk in answer.iter_bytes(1 << 20):
                        written += len(chunk)
                        if written > _MAX_FILE_BYTES:
                            raise ValueError(f"{name}: exceeds maximum allowed size")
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
    try:
        file_size = int(data.size)
        if file_size < 8:
            raise ValueError(f"{path.name}: invalid safetensors file (too short)")
        size = int.from_bytes(data[:8].tobytes(), "little")
        data_start = 8 + size
        if size <= 0 or data_start > file_size:
            raise ValueError(f"{path.name}: invalid safetensors header size")
        table = json.loads(data[8:data_start].tobytes())
        if not isinstance(table, dict):
            raise ValueError(f"{path.name}: invalid safetensors header")
        data_len = file_size - data_start
        mv = memoryview(data)
        try:
            arrays = {}
            for name, about in table.items():
                if name == "__metadata__":
                    continue
                if not isinstance(about, dict):
                    raise ValueError(f"{path.name}: malformed tensor metadata for {name}")
                dtype_name = about.get("dtype")
                if dtype_name not in kinds:      # e.g. position ids, whole numbers
                    continue
                offsets = about.get("data_offsets")
                shape = about.get("shape")
                if (not isinstance(offsets, list) or len(offsets) != 2
                        or not all(isinstance(v, int) for v in offsets)
                        or not isinstance(shape, list) or not all(isinstance(d, int) and d >= 0 for d in shape)):
                    raise ValueError(f"{path.name}: malformed offsets/shape for {name}")
                start, end = offsets
                if start < 0 or end < start or end > data_len:
                    raise ValueError(f"{path.name}: tensor offsets out of bounds for {name}")
                dt = np.dtype(kinds[dtype_name])
                if math.prod(shape) * dt.itemsize != end - start:
                    raise ValueError(f"{path.name}: tensor byte size mismatch for {name}")
                view = np.frombuffer(mv[data_start + start:data_start + end], dtype=dt).reshape(shape)
                arrays[name.removeprefix("bert.")] = view.astype(np.float32, copy=True)
            return arrays
        finally:
            mv.release()
    finally:
        mm = getattr(data, "_mmap", None)
        del data
        if mm is not None:
            mm.close()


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
        x *= pair[0]
        x += pair[1]
        return x

    def run(self, ids: "np.ndarray", mask: "np.ndarray") -> "np.ndarray":
        """The last layer, for token ids and a mask (1 = a token, 0 = padding), both texts × length."""
        import numpy as np

        texts, length = ids.shape
        x = self.words[ids]
        x += self.places[:length]
        x = self._norm(x, self.first_norm)
        size = x.shape[-1] // self.heads
        hide = np.where(mask[:, None, None, :] == 1, np.float32(0), np.float32(-1e9))

        def split(y: "np.ndarray") -> "np.ndarray":
            return y.reshape(texts, length, self.heads, size).transpose(0, 2, 1, 3)

        def linear(a: "np.ndarray", w: "np.ndarray", b: "np.ndarray") -> "np.ndarray":
            y = a @ w
            y += b
            return y

        for query, key, value, mix, norm1, widen, narrow, norm2 in self.layers:
            q, k, v = (split(linear(x, w, b)) for w, b in (query, key, value))
            scores = q @ k.transpose(0, 1, 3, 2)
            scores *= np.float32(size ** -0.5)
            scores += hide
            scores -= scores.max(axis=-1, keepdims=True)
            np.exp(scores, out=scores)
            scores /= scores.sum(axis=-1, keepdims=True)
            seen = (scores @ v).transpose(0, 2, 1, 3).reshape(texts, length, -1)
            mixed = linear(seen, mix[0], mix[1])
            mixed += x
            x = self._norm(mixed, norm1)
            ff = _gelu(linear(x, widen[0], widen[1])) @ narrow[0]
            ff += narrow[1]
            ff += x
            x = self._norm(ff, norm2)
        return x

    def embed(self, texts: list[str]) -> "np.ndarray":
        """The first token's vector, which bge models are trained to make the text's."""
        import numpy as np

        if not texts:
            return np.zeros((0, self.words.shape[1]), dtype=np.float32)
        tokens = [e.ids for e in self.tokenizer.encode_batch(texts)]
        rows = np.zeros((len(texts), self.words.shape[1]), dtype=np.float32)
        order = sorted(range(len(texts)), key=lambda i: len(tokens[i]))      # like lengths together: less padding
        start = 0
        n = len(order)
        while start < n:
            end = min(start + BATCH, n)
            while end - start > 1 and (end - start) * max(1, len(tokens[order[end - 1]])) > _TOKEN_BUDGET:
                end -= 1
            batch = order[start:end]
            start = end
            longest = max(1, len(tokens[batch[-1]]))
            ids = np.zeros((len(batch), longest), dtype=np.int64)
            mask = np.zeros_like(ids)
            for row, i in enumerate(batch):
                ids[row, :len(tokens[i])] = tokens[i]
                mask[row, :len(tokens[i])] = 1
            rows[batch] = self.run(ids, mask)[:, 0]
        return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-12)
