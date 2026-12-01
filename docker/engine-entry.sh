#!/bin/sh
set -eu

# Stream the Server image's reviewed hooks into the disposable engine container.
# The existing data mounts carry the input, output and per-task config paths.
image=${ZOTERO_PDF2ZH_FROM_IMAGE:-awwaawwa/pdfmathtranslate-next:2.10.2@sha256:d7ff3755f8ae93a7d42a655ce228722990dbdddd5eaff7ea86ee8a3fb80bf453}
container=$(cat /etc/hostname)
tar --exclude='__pycache__' -C /app/server -cf - utils | docker run --rm -i --volumes-from "$container" \
    -e TZ -e http_proxy -e https_proxy -e HF_ENDPOINT --entrypoint sh "$image" -ec '
    code=$(mktemp -d)
    tar -xf - -C "$code"
    cli=$(readlink -f "$(command -v pdf2zh_next)")
    exec "$(dirname "$cli")/python" "$code/utils/engine_command.py" "$@"
' sh "$@"
