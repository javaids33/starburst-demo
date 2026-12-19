-- A contacts row whose four fields were all cleared (set to null) must not count as "tagged".
CREATE OR REPLACE VIEW gov_inventory_untagged AS
SELECT o.*
FROM gov_inventory_objects o
WHERE NOT EXISTS (SELECT 1 FROM gov_tags_tags t WHERE t.fqn = o.fqn)
  AND NOT EXISTS (
    SELECT 1 FROM gov_tags_contacts c
    WHERE c.fqn = o.fqn
      AND (c.owner IS NOT NULL OR c.team IS NOT NULL OR c.oncall IS NOT NULL OR c.support_channel IS NOT NULL)
  );
