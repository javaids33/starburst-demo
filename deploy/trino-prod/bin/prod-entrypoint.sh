#!/bin/sh
# Stage this environment's config as the "base" dir of the shared console entrypoint, set
# node.environment from PROD_ENV_NAME (console_<name>), then hand over to it.
set -e
mkdir -p /etc/trino/base
for f in /etc/trino/env-etc/*; do cp "$f" /etc/trino/base/; done
{
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in node.environment=*) ;; *) printf '%s\n' "$line" ;; esac
  done < /etc/trino/env-etc/node.properties
  printf 'node.environment=console_%s\n' "${PROD_ENV_NAME:-prod}"
} > /etc/trino/base/node.properties
exec sh /etc/trino/bin/console-entrypoint.sh
