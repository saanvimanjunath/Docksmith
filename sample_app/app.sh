#!/bin/sh

GREETING=${GREETING:-Hello}
TARGET=${TARGET:-World}

echo "${GREETING}, ${TARGET}!"
echo "Running inside a Docksmith container."
echo "Working directory: $(pwd)"
echo "Environment variables:"
env | sort
```
