#!/bin/sh
# Run as PUID:PGID (like linuxserver.io images) so files on the NAS keep the right owner.
set -e

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

mkdir -p /config
if [ "$(id -u)" = "0" ]; then
    chown "$PUID:$PGID" /config
    # cache dir for thumbnails etc.
    export CACHE_DIRECTORY="${CACHE_DIRECTORY:-/config/cache}"
    mkdir -p "$CACHE_DIRECTORY" && chown "$PUID:$PGID" "$CACHE_DIRECTORY"
    export HOME=/config
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$@"
fi
exec "$@"
