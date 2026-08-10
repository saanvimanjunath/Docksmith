# ⚓ Docksmith

**Docksmith** is a lightweight, simplified container build and runtime system built from scratch in Python using native Linux OS primitives. It implements image layering, deterministic build caching, and isolated container execution using Linux namespaces and `chroot`—delivering reproducible container builds and execution without depending on Docker, containerd, or external container engines.

---

## ✨ Features

- **Layered File Storage**: Images are composed of immutable tarball layer diffs, stored with SHA-256 content addressing in `~/.docksmith/layers/`.
- **Deterministic Build Caching**: Hashes build steps (instruction, environment, working directory, and source file content) to reuse cached layers and avoid redundant execution.
- **Linux Primitive Isolation**: Executes container commands isolated in distinct PID and Mount namespaces (`unshare`) bound within a custom root filesystem via `chroot` and a mounted `/proc`.
- **`Docksmithfile` Specification**: Supports standard container construction directives including `FROM`, `COPY`, `RUN`, `WORKDIR`, `ENV`, and `CMD`.
- **Standalone Base Image Setup**: Built-in script (`setup_base_image.py`) downloads, normalizes, and imports an Alpine Linux 3.18 rootfs as a base image layer.

---

## 🏗️ Architecture & How It Works

```
                     ┌────────────────────────────────┐
                     │          Docksmith CLI         │
                     │          (docksmith.py)        │
                     └───────────────┬────────────────┘
                                     │
           ┌─────────────────────────┴─────────────────────────┐
           ▼                                                   ▼
┌──────────────────────┐                            ┌──────────────────────┐
│    Container Build   │                            │   Container Runtime  │
│     (builder.py)     │                            │     (runtime.py)     │
└──────────┬───────────┘                            └──────────┬───────────┘
           │                                                   │
           ├─► Parse Docksmithfile                             ├─► Unpack Image Layers
           ├─► Check Cache (cache.py)                          ├─► Prepare RootFS & /proc
           ├─► Run Commands in RootFS                          └─► Execute via `unshare`
           ├─► Compute Layer Diffs (layer_store.py)                + `chroot`
           └─► Create Image Manifest (image_store.py)
```

1. **Layer Storage (`layer_store.py`)**: Individual build steps produce delta tarballs containing only modified or newly created files. Layers are referenced by their SHA-256 digests.
2. **Image Manifest Store (`image_store.py`)**: Images are JSON manifests saved in `~/.docksmith/images/`. A manifest records the image name, tag, creation timestamp, configuration defaults (`Env`, `Cmd`, `WorkingDir`), and an ordered list of layer digests.
3. **Build Engine & Caching (`builder.py` & `cache.py`)**: Step execution state is snapshotted before and after commands. If a cache key matches an existing layer and build cache is enabled, the layer is instantly re-extracted. Otherwise, a diff is captured as a new layer.
4. **Isolated Runtime (`runtime.py`)**: Assembles the merged root filesystem (RootFS) from image layers into a temporary directory, mounts virtual `/proc`, and executes commands using `unshare --mount --pid --fork` + `chroot`.

---

## 📋 Prerequisites

- **Operating System**: Linux (required for `chroot`, `unshare`, `mount`, `umount`).
- **Python**: Python 3.8+
- **Privileges**: `root` or `sudo` execution privileges required for namespace creation and `chroot`.

---

## 🚀 Quickstart

### 1. Initialize Base Image

Run `setup_base_image.py` to download and import Alpine Linux 3.18 as the default base image:

```bash
sudo python3 setup_base_image.py
```

### 2. Build a Container Image

Navigate to the sample application (or any directory containing a `Docksmithfile`):

```bash
cd sample_app
sudo python3 ../docksmith.py build -t my-app:v1 .
```

### 3. Run the Container

Execute your built container:

```bash
sudo python3 ../docksmith.py run my-app:v1
```

Or run with custom environment variable overrides or command overrides:

```bash
sudo python3 ../docksmith.py run -e GREETING="Hello World" my-app:v1 /bin/sh -c "echo \$GREETING"
```

---

## 📄 `Docksmithfile` Reference

A `Docksmithfile` defines the recipe for building a container image. Supported instructions:

| Instruction | Description | Example |
| :--- | :--- | :--- |
| `FROM` | Base image and tag | `FROM alpine:3.18` |
| `WORKDIR` | Set container working directory | `WORKDIR /app` |
| `ENV` | Set environment variables | `ENV PORT=8080` |
| `COPY` | Copy files/folders from context to rootfs | `COPY app.sh /app/app.sh` |
| `RUN` | Execute shell command inside rootfs layer | `RUN chmod +x /app/app.sh` |
| `CMD` | Set default container execution command | `CMD ["/app/app.sh"]` |

### Sample `Docksmithfile`

```dockerfile
FROM alpine:3.18

WORKDIR /app

ENV APP_ENV=production

COPY app.sh /app/app.sh

RUN chmod +x /app/app.sh

CMD ["/app/app.sh"]
```

---

## 🛠️ CLI Commands Reference

### `docksmith build`
Builds a new image from a context directory containing a `Docksmithfile`.

```bash
docksmith build -t <name:tag> [--no-cache] <context_directory>
```
- `-t`: Required image tag (format: `name:tag`).
- `--no-cache`: Force build execution without layer cache lookups.

### `docksmith run`
Runs a command inside a new container instance instantiated from an image.

```bash
docksmith run [-e KEY=VALUE] <name:tag> [command...]
```
- `-e`: Set or override environment variables (repeatable).
- `command...`: Optional command override (defaults to image `CMD`).

### `docksmith images`
Lists all images stored locally in `~/.docksmith/images/`.

```bash
docksmith images
```

### `docksmith rmi`
Removes an image manifest and its associated layer files.

```bash
docksmith rmi <name:tag>
```

---

## 🧪 Validation & Test Scenarios

The system has been validated across 8 end-to-end test scenarios:

1. **Cold Build**: All build steps result in `[CACHE MISS]`.
2. **Warm Rebuild**: All steps result in `[CACHE HIT]` for near-instant build times.
3. **Edit + Rebuild**: Changing a source file triggers partial miss from that step downward (cascade invalidation).
4. **Image Listing**: `docksmith images` accurately lists Name, Tag, Short ID, and Creation Timestamp.
5. **Container Execution**: `docksmith run` starts container process, streams output, and exits cleanly with status code.
6. **Environment Overrides**: `docksmith run -e KEY=val` successfully overrides `ENV` defaults inside runtime.
7. **Host Filesystem Isolation**: Files written inside container execution do not leak onto host filesystem.
8. **Image & Layer Cleanup**: `docksmith rmi` completely removes image manifest and layer tarballs from disk.

---

## 📂 Project Structure

```
Docksmith/
├── docksmith.py            # CLI entry point (build, run, images, rmi)
├── builder.py              # Docksmithfile parsing and build engine
├── runtime.py              # Linux namespace & chroot runtime isolation
├── cache.py                # Deterministic build caching key lookup & store
├── image_store.py          # Image manifest persistence and lookup
├── layer_store.py          # Tarball layer creation and extraction
├── setup_base_image.py     # Base image setup (Alpine 3.18 rootfs importer)
└── sample_app/             # Example container application
    ├── Docksmithfile       # Example build recipe
    └── app.sh              # Example app script
```

---


