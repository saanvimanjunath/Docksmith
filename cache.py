# cache.py
import os
import json
import hashlib

DOCKSMITH_DIR = os.path.expanduser("~/.docksmith")
CACHE_DIR = os.path.join(DOCKSMITH_DIR, "cache")
CACHE_INDEX = os.path.join(CACHE_DIR, "index.json")


def ensure_dirs():
    os.makedirs(CACHE_DIR, exist_ok=True)


def _load_index() -> dict:
    if not os.path.exists(CACHE_INDEX):
        return {}
    with open(CACHE_INDEX) as f:
        return json.load(f)


def _save_index(index: dict):
    ensure_dirs()
    with open(CACHE_INDEX, "w") as f:
        json.dump(index, f, indent=2)


def compute_file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_cache_key(
    prev_digest: str,
    instruction_text: str,
    workdir: str,
    env_state: dict,
    copy_file_hashes: dict = None  # {path: sha256hex}, only for COPY
) -> str:
    """
    Deterministically compute a cache key from all relevant inputs.
    """
    h = hashlib.sha256()

    h.update(prev_digest.encode("utf-8"))
    h.update(b"\x00")

    h.update(instruction_text.encode("utf-8"))
    h.update(b"\x00")

    h.update(workdir.encode("utf-8"))
    h.update(b"\x00")

    # ENV: sorted by key
    for k in sorted(env_state.keys()):
        h.update(f"{k}={env_state[k]}".encode("utf-8"))
        h.update(b"\x00")
    h.update(b"\x01")  # separator after env block

    # COPY file hashes: sorted by path
    if copy_file_hashes:
        for p in sorted(copy_file_hashes.keys()):
            h.update(p.encode("utf-8"))
            h.update(b"\x00")
            h.update(copy_file_hashes[p].encode("utf-8"))
            h.update(b"\x00")

    return h.hexdigest()


def lookup(cache_key: str) -> str | None:
    """Return layer digest if cache hit, else None."""
    index = _load_index()
    return index.get(cache_key)


def store(cache_key: str, layer_digest: str):
    index = _load_index()
    index[cache_key] = layer_digest
    _save_index(index)