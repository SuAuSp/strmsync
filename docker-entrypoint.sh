#!/bin/sh
set -eu

if [ "$(id -u)" -eq 0 ]; then
    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"

    case "$PUID" in
        ''|*[!0-9]*)
            echo "error: PUID must be a non-negative integer, got: $PUID" >&2
            exit 1
            ;;
    esac
    case "$PGID" in
        ''|*[!0-9]*)
            echo "error: PGID must be a non-negative integer, got: $PGID" >&2
            exit 1
            ;;
    esac

    if [ "$PUID" -eq 0 ] || [ "$PGID" -eq 0 ]; then
        echo "warning: running StrmSync with PUID=$PUID PGID=$PGID (root)" >&2
        exec "$@"
    fi

    current_gid="$(id -g strmsync)"
    if [ "$current_gid" != "$PGID" ]; then
        groupmod -o -g "$PGID" strmsync
    fi
    current_uid="$(id -u strmsync)"
    if [ "$current_uid" != "$PUID" ]; then
        usermod -o -u "$PUID" -g "$PGID" strmsync
    fi

    db_path="${STRMSYNC_DATABASE_PATH:-/app/data/strmsync.sqlite3}"
    data_dir="$(dirname "$db_path")"
    mkdir -p /app/data "$data_dir"
    chown -R "$PUID:$PGID" /app/data "$data_dir"

    export HOME=/app
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
fi

exec "$@"
