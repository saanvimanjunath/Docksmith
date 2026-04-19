#!/usr/bin/env python3
# docksmith.py

import sys
import os


def usage():
    print("""
Docksmith - A simplified container build and runtime system

Usage:
  docksmith build -t <name:tag> [--no-cache] <context>
  docksmith run [-e KEY=VALUE] <name:tag> [cmd...]
  docksmith images
  docksmith rmi <name:tag>

Commands:
  build       Build an image from a Docksmithfile
  run         Run a container from an image
  images      List all images in the local store
  rmi         Remove an image and its layer files

Flags:
  -t          Image name and tag (required for build)
  --no-cache  Skip cache lookups for this build
  -e          Override or add an environment variable (repeatable, for run)
""")


def cmd_build(args):
    no_cache = False
    tag = None
    context = None

    i = 0
    while i < len(args):
        if args[i] == "--no-cache":
            no_cache = True
        elif args[i] == "-t":
            i += 1
            if i >= len(args):
                print("Error: -t requires a value like name:tag")
                sys.exit(1)
            tag = args[i]
        else:
            context = args[i]
        i += 1

    if not tag:
        print("Error: -t <name:tag> is required")
        sys.exit(1)
    if not context:
        print("Error: context directory is required")
        sys.exit(1)
    if not os.path.isdir(context):
        print(f"Error: context '{context}' is not a directory")
        sys.exit(1)

    from builder import build
    try:
        build(context_dir=context, tag=tag, no_cache=no_cache)
    except Exception as e:
        print(f"\nBuild failed: {e}")
        sys.exit(1)


def cmd_run(args):
    env_overrides = []
    image_tag = None
    cmd_override = []

    i = 0
    while i < len(args):
        if args[i] == "-e":
            i += 1
            if i >= len(args):
                print("Error: -e requires a value like KEY=VALUE")
                sys.exit(1)
            env_overrides.append(args[i])
        elif image_tag is None:
            image_tag = args[i]
        else:
            cmd_override.append(args[i])
        i += 1

    if not image_tag:
        print("Error: image name:tag is required")
        sys.exit(1)

    if ":" in image_tag:
        name, tag = image_tag.split(":", 1)
    else:
        name, tag = image_tag, "latest"

    from runtime import run_container
    try:
        run_container(
            name=name,
            tag=tag,
            cmd_override=cmd_override if cmd_override else None,
            env_overrides=env_overrides,
        )
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)


def cmd_images():
    from image_store import list_images
    images = list_images()

    if not images:
        print("No images found.")
        return

    # Print table
    fmt = "{:<20} {:<10} {:<15} {:<30}"
    print(fmt.format("NAME", "TAG", "ID", "CREATED"))
    print("-" * 75)
    for img in sorted(images, key=lambda x: x.get("created", "")):
        name = img.get("name", "")
        tag = img.get("tag", "")
        digest = img.get("digest", "")
        # First 12 chars of the hex part
        short_id = digest.replace("sha256:", "")[:12]
        created = img.get("created", "")
        print(fmt.format(name, tag, short_id, created))


def cmd_rmi(args):
    if not args:
        print("Error: rmi requires <name:tag>")
        sys.exit(1)

    image_tag = args[0]
    if ":" in image_tag:
        name, tag = image_tag.split(":", 1)
    else:
        name, tag = image_tag, "latest"

    from image_store import delete_image
    from layer_store import get_layer_path

    try:
        manifest = delete_image(name, tag)
    except FileNotFoundError as e:
        print(f"Error: {e}")
        sys.exit(1)

    # Delete all layer files belonging to this image
    removed_layers = []
    for layer in manifest.get("layers", []):
        digest = layer["digest"]
        path = get_layer_path(digest)
        if os.path.exists(path):
            os.remove(path)
            removed_layers.append(digest[:19])  # sha256: + first 12 hex

    print(f"Removed image: {name}:{tag}")
    if removed_layers:
        print(f"Removed {len(removed_layers)} layer file(s):")
        for d in removed_layers:
            print(f"  {d}...")


def main():
    if len(sys.argv) < 2:
        usage()
        sys.exit(1)

    command = sys.argv[1]
    args = sys.argv[2:]

    if command == "build":
        cmd_build(args)
    elif command == "run":
        cmd_run(args)
    elif command == "images":
        cmd_images()
    elif command == "rmi":
        cmd_rmi(args)
    elif command in ("-h", "--help", "help"):
        usage()
    else:
        print(f"Error: Unknown command '{command}'")
        usage()
        sys.exit(1)


if __name__ == "__main__":
    main()