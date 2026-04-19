# image_store.py
import os
import json
import hashlib
from datetime import datetime, timezone

DOCKSMITH_DIR = os.path.expanduser("~/.docksmith")
IMAGES_DIR = os.path.join(DOCKSMITH_DIR, "images")


def ensure_dirs():
    os.makedirs(IMAGES_DIR, exist_ok=True)


def _manifest_path(name: str, tag: str) -> str:
    safe = f"{name}_{tag}.json".replace("/", "_")
    return os.path.join(IMAGES_DIR, safe)


def compute_manifest_digest(manifest: dict) -> str:
    """
    Compute digest by serializing with digest="" then SHA-256 the bytes.
    """
    m = dict(manifest)
    m["digest"] = ""
    serialized = json.dumps(m, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(serialized).hexdigest()


def save_image(manifest: dict):
    ensure_dirs()
    # Compute and set digest
    digest = compute_manifest_digest(manifest)
    manifest["digest"] = digest
    path = _manifest_path(manifest["name"], manifest["tag"])
    with open(path, "w") as f:
        json.dump(manifest, f, indent=2)


def load_image(name: str, tag: str) -> dict:
    path = _manifest_path(name, tag)
    if not os.path.exists(path):
        raise FileNotFoundError(f"Image not found: {name}:{tag}")
    with open(path, "r") as f:
        return json.load(f)


def image_exists(name: str, tag: str) -> bool:
    return os.path.exists(_manifest_path(name, tag))


def list_images() -> list[dict]:
    ensure_dirs()
    images = []
    for fname in os.listdir(IMAGES_DIR):
        if fname.endswith(".json"):
            with open(os.path.join(IMAGES_DIR, fname)) as f:
                images.append(json.load(f))
    return images


def delete_image(name: str, tag: str) -> dict:
    path = _manifest_path(name, tag)
    if not os.path.exists(path):
        raise FileNotFoundError(f"Image not found: {name}:{tag}")
    with open(path) as f:
        manifest = json.load(f)
    os.remove(path)
    return manifest


def make_manifest(name: str, tag: str, layers: list[dict],
                  env: list[str], cmd: list, workdir: str,
                  created: str = None) -> dict:
    return {
        "name": name,
        "tag": tag,
        "digest": "",
        "created": created or datetime.now(timezone.utc).isoformat(),
        "config": {
            "Env": env,
            "Cmd": cmd,
            "WorkingDir": workdir,
        },
        "layers": layers,
    }