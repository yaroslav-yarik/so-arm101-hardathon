#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
runtime="$root/.robot-env"
venv="$runtime/portable-lelab"
lelab_commit=1894ab5ba1a73f8ecea4400426c272739494d104

if command -v uv >/dev/null; then
    uv_bin="$(command -v uv)"
elif [[ -x "$runtime/bin/uv" ]]; then
    uv_bin="$runtime/bin/uv"
else
    printf '%s\n' 'Установите uv и запустите этот скрипт снова.' >&2
    exit 1
fi

mkdir -p "$runtime"
work="$(mktemp -d "$runtime/lelab-build.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT

git init -q "$work/lelab"
git -C "$work/lelab" fetch --quiet --depth 1 https://github.com/huggingface/leLab.git "$lelab_commit"
git -C "$work/lelab" -c advice.detachedHead=false checkout --quiet --detach FETCH_HEAD
git -C "$work/lelab" apply "$root/patches/lelab-teleoperation.patch"

export UV_CACHE_DIR="${UV_CACHE_DIR:-$runtime/cache}"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$runtime/python}"
export npm_config_cache="${npm_config_cache:-$runtime/npm-cache}"
if [[ ! -x "$venv/bin/python" ]]; then
    "$uv_bin" venv --python 3.12 "$venv"
fi
"$uv_bin" pip install --python "$venv/bin/python" --torch-backend=cpu "$work/lelab"

sdk_path="$("$venv/bin/python" -c 'import importlib.util, pathlib; print(pathlib.Path(importlib.util.find_spec("lerobot").origin).parent / "robots/so_follower/so_follower.py")')"
sdk_relative=lerobot/robots/so_follower/so_follower.py
git init -q "$work/sdk"
mkdir -p "$work/sdk/$(dirname -- "$sdk_relative")"
cp -p "$sdk_path" "$work/sdk/$sdk_relative"
sdk_patch="$root/patches/lerobot-shoulder-gain.patch"
if git -C "$work/sdk" apply --check "$sdk_patch" 2>/dev/null; then
    git -C "$work/sdk" apply "$sdk_patch"
    # Replace the file rather than editing in place: uv can hardlink the SDK to its cache.
    mv -- "$work/sdk/$sdk_relative" "$sdk_path"
elif ! git -C "$work/sdk" apply --reverse --check "$sdk_patch" 2>/dev/null; then
    printf '%s\n' 'Патч плеча несовместим с установленной версией LeRobot.' >&2
    exit 1
fi

"$uv_bin" pip check --python "$venv/bin/python"
"$venv/bin/python" "$root/setup_lelab_profiles.py"
printf '\n%s\n' "Запуск LeLab: $venv/bin/lelab"
