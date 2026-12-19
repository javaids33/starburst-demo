#!/bin/sh
# Trino Console Trino entrypoint: assemble /etc/trino from the read-only base config
# (/etc/trino/base) plus optional per-feature fragments:
#   /etc/trino/conf.d/*.properties    appended to config.properties
#   /etc/trino/listeners/*.properties extra event listeners
# Features mount files into those dirs from their own deploy/services/<id>.yaml.
set -e
BASE=/etc/trino/base
OUT=/etc/trino

for f in jvm.config node.properties log.properties; do
  [ -f "$BASE/$f" ] && cp "$BASE/$f" "$OUT/$f"
done

# config.properties = base (minus event-listener.config-files, rebuilt below) + conf.d
# (pure sh: the image has no grep/sed)
: > "$OUT/config.properties.tmp"
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in event-listener.config-files=*) ;; *) printf '%s
' "$line" >> "$OUT/config.properties.tmp" ;; esac
done < "$BASE/config.properties"
for f in "$OUT"/conf.d/*.properties; do
  [ -f "$f" ] || continue
  printf '\n# --- %s\n' "$(basename "$f")" >> "$OUT/config.properties.tmp"
  cat "$f" >> "$OUT/config.properties.tmp"
  printf '\n' >> "$OUT/config.properties.tmp"
done

LISTENERS="$BASE/http-event-listener.properties"
for f in "$OUT"/listeners/*.properties; do
  [ -f "$f" ] && LISTENERS="$LISTENERS,$f"
done
printf '\nevent-listener.config-files=%s\n' "$LISTENERS" >> "$OUT/config.properties.tmp"
mv "$OUT/config.properties.tmp" "$OUT/config.properties"

exec /usr/lib/trino/bin/launcher run --etc-dir "$OUT"
