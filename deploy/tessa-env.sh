#!/bin/sh
# Starts a Tessa container: loads the secrets that the "secrets" service generated into the
# tessa-secrets volume, for every variable that is still empty or unset, then runs the command.
# A value set in the root .env file (or by the caller) always wins over a generated one.
set -eu

secrets_file="${TESSA_SECRETS_FILE:-/secrets/tessa.env}"

if [ -f "$secrets_file" ]; then
  while IFS='=' read -r name value; do
    case "$name" in
      '' | '#'*) continue ;;
    esac
    eval "current=\${$name:-}"
    if [ -z "$current" ]; then
      export "$name=$value"
    fi
  done < "$secrets_file"
fi

exec "$@"
