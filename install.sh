#!/bin/sh
# Install the two optional Daymark tools in a personal host profile.
# Read the whole function before running anything when piped to sh.
set -eu

install_daymark() {
    if [ "$#" -ne 1 ]; then
        echo "Usage: sh install.sh hermes|openclaw|both" >&2
        exit 2
    fi
    case "$1" in
        hermes|openclaw) hosts=$1 ;;
        both) hosts='hermes openclaw' ;;
        *) echo "Choose hermes, openclaw or both." >&2; exit 2 ;;
    esac
    for host in $hosts; do
        command -v "$host" >/dev/null || {
            echo "Missing $host on PATH. Install the host CLI first." >&2
            exit 1
        }
    done
    umask 077
    export DAYMARK_HOME="${DAYMARK_HOME:-$HOME/.daymark}"
    runtime="$DAYMARK_HOME/runtime"
    if [ -L "$runtime" ]; then
        echo "Refusing a runtime symlink at $runtime" >&2
        exit 1
    fi
    if [ -e "$runtime" ]; then
        if [ ! -f "$runtime/.daymark-managed" ] || [ ! -x "$runtime/bin/daymark" ]; then
            echo "Cannot reuse $runtime. Inspect it or select a new DAYMARK_HOME." >&2
            exit 1
        fi
    else
        python3 -I -c 'import sys, venv; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
            echo 'Daymark requires Python 3.11+ with venv.' >&2
            exit 1
        }
        mkdir -p "$DAYMARK_HOME"
        mkdir "$runtime"
        # Clean up only the newly created environment if installation fails.
        trap 'rm -rf -- "$runtime"' EXIT
        python3 -I -m venv "$runtime"
        case "$0" in
            install.sh|*/install.sh)
                src=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd)
                mkdir "$runtime/source"
                cp -R "$src/pyproject.toml" "$src/README.md" "$src/LICENSE" "$src/src" "$runtime/source/"
                package="$runtime/source" ;;
            *)
                package='https://github.com/dzhdada12123/daymark-memory/archive/refs/heads/main.zip' ;;
        esac
        "$runtime/bin/python" -I -m pip --disable-pip-version-check --no-input install --no-deps "$package" </dev/null
        rm -rf -- "$runtime/source"
        touch "$runtime/.daymark-managed"
        trap - EXIT
    fi
    "$runtime/bin/daymark" install "$1" </dev/null
    printf 'Daymark CLI: %s\n' "$runtime/bin/daymark"
}

install_daymark "$@"
