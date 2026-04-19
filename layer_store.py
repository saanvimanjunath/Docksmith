# layer_store.py
import os
import hashlib
import tarfile

DOCKSMITH_DIR = os.path.expanduser("~/.docksmith")
LAYERS_DIR = os.path.join(DOCKSMITH_DIR, "layers")


def ensure_dirs():
    os.makedirs(LAYERS_DIR, exist_ok=True)


def compute_sha256_of_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def compute_sha256_of_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def create_layer_tar(files: list[tuple[str, str]]) -> tuple[str, int]:
    """
    Create a content-addressed tar layer from a list of (src_path, tar_path) tuples.
    tar_path is the path inside the tar archive.
    Entries are sorted by tar_path for reproducibility.
    File timestamps are zeroed for reproducibility.
    Returns (digest, size_in_bytes).
    """
    ensure_dirs()

    import io
    buf = io.BytesIO()

    with tarfile.open(fileobj=buf, mode="w") as tar:
        sorted_files = sorted(files, key=lambda x: x[1])
        for src_path, tar_path in sorted_files:
            info = tar.gettarinfo(src_path, arcname=tar_path)
            # Zero out timestamps for reproducibility
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            if info.isfile():
                with open(src_path, "rb") as f:
                    tar.addfile(info, f)
            else:
                tar.addfile(info)

    raw = buf.getvalue()
    digest = compute_sha256_of_bytes(raw)
    digest_hex = digest.replace("sha256:", "")

    layer_path = os.path.join(LAYERS_DIR, digest_hex + ".tar")
    if not os.path.exists(layer_path):
        with open(layer_path, "wb") as f:
            f.write(raw)

    return digest, len(raw)


def create_layer_tar_from_dir(src_dir: str, dest_prefix: str) -> tuple[str, int]:
    """
    Create a layer tar from an entire directory.
    dest_prefix is the path prefix inside the tar (e.g. '/app').
    """
    files = []
    for root, dirs, filenames in os.walk(src_dir):
        # Also add directory entries
        for d in sorted(dirs):
            full = os.path.join(root, d)
            rel = os.path.relpath(full, src_dir)
            tar_path = os.path.join(dest_prefix, rel).lstrip("/")
            files.append((full, tar_path))
        for fname in sorted(filenames):
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, src_dir)
            tar_path = os.path.join(dest_prefix, rel).lstrip("/")
            files.append((full, tar_path))
    return create_layer_tar(files)


def extract_layer(digest: str, dest_dir: str):
    """Extract a layer tar into dest_dir."""
    digest_hex = digest.replace("sha256:", "")
    layer_path = os.path.join(LAYERS_DIR, digest_hex + ".tar")
    if not os.path.exists(layer_path):
        raise FileNotFoundError(f"Layer not found on disk: {digest}")
    with tarfile.open(layer_path, "r") as tar:
        tar.extractall(dest_dir)


def layer_exists(digest: str) -> bool:
    digest_hex = digest.replace("sha256:", "")
    return os.path.exists(os.path.join(LAYERS_DIR, digest_hex + ".tar"))


def get_layer_path(digest: str) -> str:
    digest_hex = digest.replace("sha256:", "")
    return os.path.join(LAYERS_DIR, digest_hex + ".tar")