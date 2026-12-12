"""Optional CPU-only local embeddings for scoped memory retrieval.

No files are downloaded and no session text or vectors are cached. Callers
must filter privacy and state before passing candidates to this module.
"""

from __future__ import annotations

import os
from pathlib import Path

MAX_CANDIDATES = 160
MAX_LENGTH = 128
BATCH_SIZE = 16
MIN_SIMILARITY = 0.32

_backend = None
_backend_dir = None


def _load_backend(path):
    global _backend, _backend_dir
    resolved = str(Path(path).expanduser().resolve())
    if _backend is not None and _backend_dir == resolved:
        return _backend
    root = Path(resolved)
    model, tokenizer_file = root / "model_quantized.onnx", root / "tokenizer.json"
    if not model.is_file() or not tokenizer_file.is_file():
        return None
    # Optional dependencies are intentionally imported only after opt-in.
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(tokenizer_file))
    tokenizer.enable_truncation(max_length=MAX_LENGTH)
    padding = tokenizer.padding or {}
    pad_token = padding.get("pad_token")
    pad_id = padding.get("pad_id")
    if pad_token is None or pad_id is None:
        pad_token = next((token for token in ("[PAD]", "<pad>") if tokenizer.token_to_id(token) is not None), None)
        if pad_token is None:
            return None
        pad_id = tokenizer.token_to_id(pad_token)
    tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_token)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
    _backend_dir, _backend = resolved, (np, tokenizer, session)
    return _backend


def similarities(query, texts):
    """Return one similarity per text, or None if opt-in/inference fails."""
    path = os.environ.get("RPLAB_EMBEDDING_DIR", "").strip()
    if (not path or not isinstance(query, str) or not query.strip() or not isinstance(texts, list)
            or not texts or len(texts) > MAX_CANDIDATES
            or not all(isinstance(text, str) and text for text in texts)):
        return None
    try:
        backend = _load_backend(path)
        if backend is None:
            return None
        np, tokenizer, session = backend
        names = [item.name for item in session.get_inputs()]
        if ("input_ids" not in names or "attention_mask" not in names
                or any(name not in ("input_ids", "attention_mask", "token_type_ids") for name in names)):
            return None
        def encode(batch):
            encoded = tokenizer.encode_batch([text[:4096] for text in batch])
            ids = np.asarray([entry.ids for entry in encoded], dtype=np.int64)
            mask = np.asarray([entry.attention_mask for entry in encoded], dtype=np.int64)
            if ids.ndim != 2 or mask.shape != ids.shape or ids.shape[1] > MAX_LENGTH:
                raise ValueError("invalid tokenizer output")
            available = {"input_ids": ids, "attention_mask": mask,
                         "token_type_ids": np.asarray([entry.type_ids for entry in encoded], dtype=np.int64)}
            output = np.asarray(session.run(None, {name: available[name] for name in names})[0], dtype=np.float32)
            if (output.ndim != 3 or output.shape[:2] != ids.shape or output.shape[2] == 0
                    or not np.isfinite(output).all()):
                raise ValueError("invalid model output")
            weights = mask.astype(np.float32)[..., None]
            counts = weights.sum(axis=1)
            if np.any(counts <= 0):
                raise ValueError("empty token mask")
            pooled = (output * weights).sum(axis=1) / counts
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            if not np.isfinite(norms).all() or np.any(norms <= 1e-12):
                raise ValueError("invalid vector norm")
            return pooled / norms

        query_vector = encode([query])[0]
        scores = np.concatenate([encode(texts[start:start + BATCH_SIZE]) @ query_vector
                                 for start in range(0, len(texts), BATCH_SIZE)])
        if not np.isfinite(scores).all():
            return None
        return [float(value) for value in scores]
    except Exception:
        # A broken optional model should never interrupt normal play.
        return None
