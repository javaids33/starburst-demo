# CDC profile

1. `scripts/tc.sh up --profile sources --profile cdc` (src-postgres, Redpanda, Kafka Connect).
2. Recreate Trino once so it mounts `deploy/cdc/topics/` at `/etc/trino/kafka-topics`
   (property `kafka.table-description-dir`): `docker compose -f deploy/compose.yaml -f deploy/services/cdc.yaml up -d trino`.
   Without the mount the profile still works; only the Trino kafka catalog needs it.
3. `deploy/cdc/register-connector.sh` registers `connector-template.json` (topics `shop.public.<table>`).
4. `CREATE CATALOG cdc USING kafka WITH ("kafka.nodes"='redpanda:9092', "kafka.table-description-supplier"='FILE',
   "kafka.table-description-dir"='/etc/trino/kafka-topics', "kafka.table-names"='shop_public.orders', "kafka.hide-internal-columns"='false')`
   then `SELECT * FROM cdc.shop_public.orders`.

Add a description file `topics/<topic>.json` per topic to expose more tables.
