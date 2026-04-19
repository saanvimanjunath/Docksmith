# builder.py
import os
import re
import json
import glob
import shutil
import hashlib
import tempfile
import time

from layer_store import (
    create_layer_tar, extract_layer, layer_exists, compute_sha256_of_file
)
from image_store import save_image, load_image, image_exists, make_manifest
from cache import compute_cache_key, lookup, store


DOCKSMITH_DIR = os.path.expanduser("~/.docksmith")


def parse_docksmithfile(path: str) -> list[tuple[str, str]]:
    """
    Parse a Docksmithfile into a list of (instruction, argument) tuples.
    Handles line continuations with backslash.
    """
    valid = {"FROM", "COPY", "RUN", "WORKDIR", "ENV", "CMD"}
    instructions = []

    with open(path) as f:
        lines = f.readlines()

    # Join continuation lines
    joined = []
    buf = ""
    for line in lines:
        line = line.rstrip("\n")
        if line.endswith("\\"):
            buf += line[:-1] + " "
        else:
            buf += line
            joined.append(buf.strip())
            buf = ""
    if buf.strip():
        joined.append(buf.strip())

    for i, line in enumerate(joined, 1):
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if not parts:
            continue
        instr = parts[0].upper()
        arg = parts[1] if len(parts) > 1 else ""
        if instr not in valid:
            raise ValueError(f"Unknown instruction '{instr}' at line {i}")
        instructions.append((instr, arg, i))

    return instructions


def resolve_glob(pattern: str, context_dir: str) -> list[str]:
    """Resolve a glob pattern relative to context_dir. Returns absolute paths."""
    full_pattern = os.path.join(context_dir, pattern)
    matches = glob.glob(full_pattern, recursive=True)
    return sorted(matches)


def collect_copy_files(src_pattern: str, context_dir: str) -> dict[str, str]:
    """
    Collect files matching src_pattern from context_dir.
    Returns {relative_path: sha256hex}.
    """
    matches = resolve_glob(src_pattern, context_dir)
    result = {}
    for abs_path in matches:
        if os.path.isfile(abs_path):
            rel = os.path.relpath(abs_path, context_dir)
            result[rel] = compute_sha256_of_file(abs_path).replace("sha256:", "")
    return result


def apply_copy_to_rootfs(src_pattern: str, dest: str, context_dir: str, rootfs: str):
    """
    Copy files matching src_pattern into rootfs at dest.
    Creates missing directories.
    """
    matches = resolve_glob(src_pattern, context_dir)
    if not matches:
        raise FileNotFoundError(f"COPY: no files matched '{src_pattern}'")

    dest_in_rootfs = os.path.join(rootfs, dest.lstrip("/"))
    os.makedirs(dest_in_rootfs, exist_ok=True)

    for abs_path in matches:
        if os.path.isfile(abs_path):
            shutil.copy2(abs_path, dest_in_rootfs)
        elif os.path.isdir(abs_path):
            dir_name = os.path.basename(abs_path)
            shutil.copytree(abs_path, os.path.join(dest_in_rootfs, dir_name),
                            dirs_exist_ok=True)


def make_delta_tar_from_rootfs_paths(file_paths: list[str], rootfs: str) -> tuple[str, int]:
    """
    Given a list of absolute paths inside rootfs, create a delta tar layer.
    """
    files = []
    for abs_path in file_paths:
        rel = os.path.relpath(abs_path, rootfs)
        files.append((abs_path, rel))
    from layer_store import create_layer_tar
    return create_layer_tar(files)


def snapshot_rootfs(rootfs: str) -> set[str]:
    """Return set of all relative file paths currently in rootfs."""
    result = set()
    for root, dirs, files in os.walk(rootfs):
        for f in files:
            abs_path = os.path.join(root, f)
            rel = os.path.relpath(abs_path, rootfs)
            result.add(rel)
        for d in dirs:
            abs_path = os.path.join(root, d)
            rel = os.path.relpath(abs_path, rootfs)
            result.add(rel)
    return result


def diff_rootfs(before: set[str], rootfs: str) -> list[str]:
    """Return absolute paths of files/dirs added or changed since before snapshot."""
    after = snapshot_rootfs(rootfs)
    new_entries = after - before
    result = []
    for rel in sorted(new_entries):
        result.append(os.path.join(rootfs, rel))
    return result


def build(
    context_dir: str,
    tag: str,
    no_cache: bool = False
):
    """
    Main build function.
    tag is "name:latest" or "name:tag".
    """
    # Parse tag
    if ":" in tag:
        image_name, image_tag = tag.split(":", 1)
    else:
        image_name, image_tag = tag, "latest"

    # Find Docksmithfile
    docksmithfile = os.path.join(context_dir, "Docksmithfile")
    if not os.path.exists(docksmithfile):
        raise FileNotFoundError(f"No Docksmithfile found in {context_dir}")

    instructions = parse_docksmithfile(docksmithfile)
    total_steps = len(instructions)

    # Build state
    layers = []           # accumulated layer dicts for the manifest
    env_state = {}        # current ENV key->value
    workdir = ""          # current WORKDIR
    cmd = []              # CMD
    prev_digest = None    # digest of last layer-producing step
    cache_broken = False  # once True, all subsequent steps are misses
    original_created = None  # preserved from existing manifest if all cache hits

    # Check if image already exists (for preserving created timestamp on full cache hit)
    all_cache_hits = True  # optimistic, flipped on first miss

    build_start = time.time()

    # We'll work in a temporary rootfs directory
    rootfs = tempfile.mkdtemp(prefix="docksmith_build_")

    try:
        step_num = 0

        for (instr, arg, lineno) in instructions:
            step_num += 1
            print(f"Step {step_num}/{total_steps} : {instr} {arg}", end="", flush=True)

            # ----------------------------------------------------------------
            # FROM
            # ----------------------------------------------------------------
            if instr == "FROM":
                print()  # newline, no cache status for FROM
                from_tag = arg.strip()
                if ":" in from_tag:
                    base_name, base_tag = from_tag.split(":", 1)
                else:
                    base_name, base_tag = from_tag, "latest"

                if not image_exists(base_name, base_tag):
                    raise RuntimeError(
                        f"Base image '{from_tag}' not found in local store. "
                        f"Run setup_base_image.py first."
                    )

                base_manifest = load_image(base_name, base_tag)
                # Use base image layers as starting point
                layers = list(base_manifest["layers"])
                prev_digest = base_manifest["digest"]

                # Extract all base layers into rootfs
                for layer in base_manifest["layers"]:
                    extract_layer(layer["digest"], rootfs)

                # Inherit base config defaults (our instructions override these)
                base_env = base_manifest.get("config", {}).get("Env", [])
                for e in base_env:
                    if "=" in e:
                        k, v = e.split("=", 1)
                        env_state[k] = v

                continue

            # ----------------------------------------------------------------
            # WORKDIR
            # ----------------------------------------------------------------
            if instr == "WORKDIR":
                workdir = arg.strip()
                print()
                continue

            # ----------------------------------------------------------------
            # ENV
            # ----------------------------------------------------------------
            if instr == "ENV":
                # Support KEY=VALUE format
                match = re.match(r'(\w+)=(.*)', arg.strip())
                if not match:
                    raise ValueError(f"ENV format must be KEY=VALUE at line {lineno}")
                k, v = match.group(1), match.group(2)
                env_state[k] = v
                print()
                continue

            # ----------------------------------------------------------------
            # CMD
            # ----------------------------------------------------------------
            if instr == "CMD":
                try:
                    cmd = json.loads(arg.strip())
                except json.JSONDecodeError:
                    raise ValueError(
                        f"CMD must be a JSON array like [\"python\", \"app.py\"] at line {lineno}"
                    )
                print()
                continue

            # ----------------------------------------------------------------
            # COPY
            # ----------------------------------------------------------------
            if instr == "COPY":
                parts = arg.split()
                if len(parts) < 2:
                    raise ValueError(f"COPY requires <src> <dest> at line {lineno}")
                src_pattern = parts[0]
                dest = parts[1]

                # Collect file hashes for cache key
                copy_hashes = collect_copy_files(src_pattern, context_dir)

                cache_key = None
                if not no_cache and not cache_broken:
                    cache_key = compute_cache_key(
                        prev_digest or "",
                        f"COPY {arg}",
                        workdir,
                        env_state,
                        copy_hashes,
                    )
                    cached_digest = lookup(cache_key)
                    if cached_digest and layer_exists(cached_digest):
                        # Cache hit
                        t_start = time.time()
                        extract_layer(cached_digest, rootfs)
                        elapsed = time.time() - t_start
                        # Find size
                        from layer_store import get_layer_path
                        size = os.path.getsize(get_layer_path(cached_digest))
                        layers.append({
                            "digest": cached_digest,
                            "size": size,
                            "createdBy": f"COPY {arg}",
                        })
                        prev_digest = cached_digest
                        print(f" [CACHE HIT] {elapsed:.2f}s")
                        continue

                # Cache miss
                cache_broken = True
                all_cache_hits = False
                t_start = time.time()

                # Ensure workdir exists in rootfs
                if workdir:
                    os.makedirs(os.path.join(rootfs, workdir.lstrip("/")), exist_ok=True)

                before = snapshot_rootfs(rootfs)
                apply_copy_to_rootfs(src_pattern, dest, context_dir, rootfs)
                new_files = diff_rootfs(before, rootfs)

                digest, size = make_delta_tar_from_rootfs_paths(new_files, rootfs)
                elapsed = time.time() - t_start

                if cache_key:
                    store(cache_key, digest)

                layers.append({
                    "digest": digest,
                    "size": size,
                    "createdBy": f"COPY {arg}",
                })
                prev_digest = digest
                print(f" [CACHE MISS] {elapsed:.2f}s")
                continue

            # ----------------------------------------------------------------
            # RUN
            # ----------------------------------------------------------------
            if instr == "RUN":
                cache_key = None
                if not no_cache and not cache_broken:
                    cache_key = compute_cache_key(
                        prev_digest or "",
                        f"RUN {arg}",
                        workdir,
                        env_state,
                    )
                    cached_digest = lookup(cache_key)
                    if cached_digest and layer_exists(cached_digest):
                        t_start = time.time()
                        extract_layer(cached_digest, rootfs)
                        elapsed = time.time() - t_start
                        from layer_store import get_layer_path
                        size = os.path.getsize(get_layer_path(cached_digest))
                        layers.append({
                            "digest": cached_digest,
                            "size": size,
                            "createdBy": f"RUN {arg}",
                        })
                        prev_digest = cached_digest
                        print(f" [CACHE HIT] {elapsed:.2f}s")
                        continue

                # Cache miss
                cache_broken = True
                all_cache_hits = False
                t_start = time.time()

                # Ensure workdir exists in rootfs
                if workdir:
                    os.makedirs(os.path.join(rootfs, workdir.lstrip("/")), exist_ok=True)

                before = snapshot_rootfs(rootfs)

                # Execute inside the rootfs using isolation
                from runtime import run_in_rootfs
                env_list = [f"{k}={v}" for k, v in env_state.items()]
                run_in_rootfs(
                    rootfs=rootfs,
                    command=["/bin/sh", "-c", arg],
                    env=env_list,
                    workdir=workdir or "/",
                )

                new_files = diff_rootfs(before, rootfs)
                digest, size = make_delta_tar_from_rootfs_paths(new_files, rootfs)
                elapsed = time.time() - t_start

                if cache_key:
                    store(cache_key, digest)

                layers.append({
                    "digest": digest,
                    "size": size,
                    "createdBy": f"RUN {arg}",
                })
                prev_digest = digest
                print(f" [CACHE MISS] {elapsed:.2f}s")
                continue

        # --------------------------------------------------------------------
        # Done — write the manifest
        # --------------------------------------------------------------------
        total_elapsed = time.time() - build_start

        # Preserve created timestamp if all cache hits
        created = None
        if image_exists(image_name, image_tag):
            existing = load_image(image_name, image_tag)
            if all_cache_hits:
                created = existing.get("created")

        env_list = [f"{k}={v}" for k, v in env_state.items()]
        manifest = make_manifest(
            name=image_name,
            tag=image_tag,
            layers=layers,
            env=env_list,
            cmd=cmd,
            workdir=workdir,
            created=created,
        )
        save_image(manifest)

        digest_short = manifest["digest"].replace("sha256:", "")[:12]
        print(f"\nSuccessfully built sha256:{digest_short} {image_name}:{image_tag} ({total_elapsed:.2f}s)")

    finally:
        shutil.rmtree(rootfs, ignore_errors=True)