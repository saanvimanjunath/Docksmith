#!/usr/bin/env python3
# setup_base_image.py

import os
import sys
import json
import hashlib
import tarfile
import urllib.request
import tempfile
import shutil
from datetime import datetime, timezone

DOCKSMITH_DIR = os.path.expanduser("~/.docksmith")
LAYERS_DIR = os.path.join(DOCKSMITH_DIR, "layers")
IMAGES_DIR = os.path.join(DOCKSMITH_DIR, "images")

# Alpine 3.18 official rootfs
ALPINE_URL = "https://dl-cdn.alpinelinux.org/alpine/v3.18/releases/x86_64/alpine-minirootfs-3.18.0-x86_64.tar.gz"
ALPINE_NAME = "alpine"
ALPINE_TAG = "3.18"


def ensure_dirs():
    os.makedirs(LAYERS_DIR, exist_ok=True)
    os.makedirs(IMAGES_DIR, exist_ok=True)


def sha256_of_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_of_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def compute_manifest_digest(manifest: dict) -> str:
    m = dict(manifest)
    m["digest"] = ""
    serialized = json.dumps(m, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(serialized).hexdigest()


def repack_tar_normalized(src_tar_path: str) -> bytes:
    """
    Repack the Alpine tar with:
    - entries sorted by name
    - timestamps zeroed
    - uid/gid zeroed
    - uname/gname cleared
    This makes the digest reproducible.
    """
    import io

    # First pass: collect all entries and their data
    entries = []
    with tarfile.open(src_tar_path, "r:gz") as src:
        for member in src.getmembers():
            if member.isfile():
                f = src.extractfile(member)
                data = f.read() if f else b""
            else:
                data = None
            entries.append((member, data))

    # Sort by name for reproducibility
    entries.sort(key=lambda x: x[0].name)

    # Second pass: write normalized tar
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as dst:
        for member, data in entries:
            member.mtime = 0
            member.uid = 0
            member.gid = 0
            member.uname = ""
            member.gname = ""
            if data is not None:
                import io as _io
                dst.addfile(member, _io.BytesIO(data))
            else:
                dst.addfile(member)

    return buf.getvalue()


def download_alpine():
    print(f"Downloading Alpine Linux 3.18 rootfs...")
    print(f"URL: {ALPINE_URL}")

    tmp = tempfile.mktemp(suffix=".tar.gz")
    try:
        def progress(block_num, block_size, total_size):
            downloaded = block_num * block_size
            if total_size > 0:
                pct = min(100, downloaded * 100 // total_size)
                print(f"\r  {pct}% ({downloaded // 1024}KB / {total_size // 1024}KB)", end="", flush=True)

        urllib.request.urlretrieve(ALPINE_URL, tmp, reporthook=progress)
        print()  # newline after progress
        print("Download complete.")
        return tmp
    except Exception as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise RuntimeError(f"Download failed: {e}")


def import_alpine(tar_gz_path: str):
    print("Repacking and normalizing tar for reproducibility...")
    raw = repack_tar_normalized(tar_gz_path)

    digest = sha256_of_bytes(raw)
    digest_hex = digest.replace("sha256:", "")
    layer_path = os.path.join(LAYERS_DIR, digest_hex + ".tar")

    print(f"Layer digest: {digest}")

    if os.path.exists(layer_path):
        print("Layer already exists in store, skipping write.")
    else:
        with open(layer_path, "wb") as f:
            f.write(raw)
        print(f"Layer written: {layer_path}")

    size = os.path.getsize(layer_path)

    # Build manifest
    manifest = {
        "name": ALPINE_NAME,
        "tag": ALPINE_TAG,
        "digest": "",
        "created": datetime.now(timezone.utc).isoformat(),
        "config": {
            "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"],
            "Cmd": ["/bin/sh"],
            "WorkingDir": "/",
        },
        "layers": [
            {
                "digest": digest,
                "size": size,
                "createdBy": "Alpine Linux 3.18 base layer",
            }
        ],
    }

    # Compute and set manifest digest
    manifest_digest = compute_manifest_digest(manifest)
    manifest["digest"] = manifest_digest

    manifest_path = os.path.join(IMAGES_DIR, f"{ALPINE_NAME}_{ALPINE_TAG}.json")
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"Manifest written: {manifest_path}")
    print(f"Manifest digest: {manifest_digest}")
    print()
    print(f"Successfully imported {ALPINE_NAME}:{ALPINE_TAG}")
    print(f"You can now use  FROM {ALPINE_NAME}:{ALPINE_TAG}  in your Docksmithfile.")


def main():
    ensure_dirs()

    # Check if already imported
    manifest_path = os.path.join(IMAGES_DIR, f"{ALPINE_NAME}_{ALPINE_TAG}.json")
    if os.path.exists(manifest_path):
        print(f"Alpine {ALPINE_TAG} is already imported.")
        print("If you want to re-import, delete the manifest and layer files first.")
        sys.exit(0)

    tmp_path = None
    try:
        tmp_path = download_alpine()
        import_alpine(tmp_path)
    except Exception as e:
        print(f"\nError: {e}")
        sys.exit(1)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


if __name__ == "__main__":
    main()