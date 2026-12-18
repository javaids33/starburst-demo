#!/bin/sh
# Copy seed catalogs into the writable dynamic-catalog volume, without overwriting
# catalogs created or altered at runtime via CREATE/ALTER CATALOG.
for f in /seed/*.properties; do
  n=$(basename "$f")
  [ -f "/catalog/$n" ] || cp "$f" "/catalog/$n"
done
chmod -R a+rw /catalog
ls /catalog
