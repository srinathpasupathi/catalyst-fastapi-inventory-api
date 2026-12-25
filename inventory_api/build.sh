#!/bin/sh
# Builds the folder that is uploaded to AppSail. The CLI zips it as it is and
# does not run pip, so the dependencies have to be inside. The platform flags
# fetch Linux wheels: pydantic-core is compiled, and a macOS or Windows copy
# would not load on AppSail.
set -eu
cd "$(dirname "$0")"

rm -rf build
mkdir build
"${PYTHON:-python3}" -m pip install \
  --disable-pip-version-check --quiet --no-deps --no-compile \
  --platform manylinux2014_x86_64 --implementation cp --python-version 3.13 \
  --only-binary=:all: --requirement requirements.txt --target build
cp main.py api.py ledger.py store.py build/
echo "Built $(pwd)/build"
