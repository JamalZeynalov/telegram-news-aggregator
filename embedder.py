"""Text to vectors, fully local and free: a multilingual sentence-embedding model
(fastembed/ONNX, ~220 MB, downloaded once into .models/)."""

import asyncio
import logging

import numpy as np

log = logging.getLogger("embedder")

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MIN_LETTERS = 4      # short texts ("🔴 ТРИВОГА!") still work for filters
MAX_CHARS = 2000
LOAD_WAIT = 180      # seconds a post waits for the model right after a restart


class Embedder:
    def __init__(self, models_dir: str):
        self.models_dir = models_dir
        self.model = None
        self.loaded = asyncio.Event()  # set when loading ends, even if it failed

    async def load(self) -> None:
        """Load in a thread: the first run downloads the model (~1 min)."""
        def load():
            from fastembed import TextEmbedding
            return TextEmbedding(MODEL, cache_dir=self.models_dir)
        try:
            self.model = await asyncio.get_running_loop().run_in_executor(None, load)
            log.info("Dedup model ready")
        except Exception:
            log.exception("Dedup model failed to load; text dedup disabled")
        finally:
            self.loaded.set()

    async def embed(self, text: str) -> np.ndarray | None:
        """A unit vector, or None when the text is too short or there is no model."""
        # Right after a restart Telegram replays recent posts before the model is up:
        # wait for it, or those posts slip past the filters and dedup.
        if self.model is None and not self.loaded.is_set():
            try:
                await asyncio.wait_for(self.loaded.wait(), LOAD_WAIT)
            except asyncio.TimeoutError:
                pass
        if self.model is None or sum(c.isalpha() for c in text) < MIN_LETTERS:
            return None
        vec = await asyncio.get_running_loop().run_in_executor(
            None, lambda: next(iter(self.model.embed([text[:MAX_CHARS]]))))
        vec = np.asarray(vec, dtype=np.float32)
        return vec / (np.linalg.norm(vec) or 1.0)
