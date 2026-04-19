# runtime.py
import os
import shutil
import subprocess
import tempfile

from layer_store import extract_layer


def run_in_rootfs(
    rootfs: str,
    command: list[str],
    env: list[str] = None,
    workdir: str = "/",
):
    """
    Execute a command inside rootfs using Linux namespace isolation.
    Uses unshare + chroot so the process cannot see or write to the host filesystem.
    This same function is used for both RUN during build and docksmith run.
    """
    if env is None:
        env = []

    # Build the environment dict
    # Start clean — don't inherit host environment
    env_dict = {}
    env_dict["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    for item in env:
        if "=" in item:
            k, v = item.split("=", 1)
            env_dict[k] = v

    # Ensure workdir exists inside rootfs
    workdir_in_rootfs = os.path.join(rootfs, workdir.lstrip("/"))
    os.makedirs(workdir_in_rootfs, exist_ok=True)

    # We need /proc inside the rootfs for many commands to work
    proc_dir = os.path.join(rootfs, "proc")
    os.makedirs(proc_dir, exist_ok=True)

    # Mount /proc inside the new mount namespace
    # We do this by passing the mount command as part of unshare setup
    # unshare --mount --pid --fork: new mount, pid, fork namespaces
    # Then we bind-mount /proc, chroot, and exec the command

    # We write a small shell script that:
    # 1. bind-mounts /proc into rootfs/proc
    # 2. chroots into rootfs
    # 3. cd to workdir
    # 4. execs the command

    # Escape the command for shell
    cmd_str = " ".join(shell_quote(c) for c in command)
    workdir_escaped = shell_quote(workdir)

    setup_script = f"""
set -e
mount -t proc proc {shell_quote(proc_dir)}
chroot {shell_quote(rootfs)} /bin/sh -c "cd {workdir_escaped} && exec {cmd_str}"
"""

    try:
        result = subprocess.run(
            [
                "unshare",
                "--mount",
                "--pid",
                "--fork",
                "/bin/sh", "-c",
                setup_script,
            ],
            env=env_dict,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Command failed with exit code {result.returncode}: {' '.join(command)}"
            )
    finally:
        # Unmount /proc if it was mounted
        try:
            subprocess.run(
                ["umount", "-l", proc_dir],
                check=False,
                capture_output=True,
            )
        except Exception:
            pass


def shell_quote(s: str) -> str:
    """Simple shell quoting for a single argument."""
    return "'" + s.replace("'", "'\\''") + "'"


def run_container(
    name: str,
    tag: str,
    cmd_override: list[str] = None,
    env_overrides: list[str] = None,
):
    """
    Full container run:
    1. Load image manifest
    2. Extract all layers in order into a temp dir
    3. Run the command in isolation
    4. Clean up
    """
    from image_store import load_image, image_exists

    if not image_exists(name, tag):
        raise RuntimeError(f"Image not found: {name}:{tag}")

    manifest = load_image(name, tag)
    config = manifest.get("config", {})

    # Determine command
    command = cmd_override if cmd_override else config.get("Cmd", [])
    if not command:
        raise RuntimeError(
            f"No command specified and image has no CMD defined. "
            f"Provide a command after the image name."
        )

    # Build environment: image ENV first, then overrides on top
    image_env = config.get("Env", [])
    env_dict = {}
    for item in image_env:
        if "=" in item:
            k, v = item.split("=", 1)
            env_dict[k] = v
    for item in (env_overrides or []):
        if "=" in item:
            k, v = item.split("=", 1)
            env_dict[k] = v  # override takes precedence

    env_list = [f"{k}={v}" for k, v in env_dict.items()]

    workdir = config.get("WorkingDir") or "/"

    # Extract all layers into a temp rootfs
    rootfs = tempfile.mkdtemp(prefix="docksmith_run_")

    try:
        print(f"Assembling filesystem from {len(manifest['layers'])} layer(s)...")
        for layer in manifest["layers"]:
            extract_layer(layer["digest"], rootfs)

        print(f"Starting container...")
        print("-" * 40)

        run_in_rootfs(
            rootfs=rootfs,
            command=command,
            env=env_list,
            workdir=workdir,
        )

        print("-" * 40)
        print("Container exited with code 0")

    except RuntimeError as e:
        print("-" * 40)
        # Extract exit code if present
        msg = str(e)
        print(f"Container exited: {msg}")
        raise

    finally:
        shutil.rmtree(rootfs, ignore_errors=True)