import { OBJECT_TYPES, type ObjectType, type SearchHit } from "./api";

export const GROUP_ORDER: readonly ObjectType[] = [
  "table",
  "view",
  "column",
  "saved",
];
export const GROUP_LABEL: Record<ObjectType, string> = {
  table: "Tables",
  view: "Views",
  column: "Columns",
  saved: "Saved queries",
};

export interface HitGroup {
  type: ObjectType;
  label: string;
  items: SearchHit[];
}

/** Groups hits by object type in GROUP_ORDER. Within a group the server's rank order is kept. */
export function groupHits(items: SearchHit[]): HitGroup[] {
  return GROUP_ORDER.map((type) => ({
    type,
    label: GROUP_LABEL[type],
    items: items.filter((h) => h.object_type === type),
  })).filter((g) => g.items.length > 0);
}

/** Flat list in display order, used for keyboard navigation. */
export function flatten(groups: HitGroup[]): SearchHit[] {
  return groups.flatMap((g) => g.items);
}

/** Catalog explorer path for a table, view or column hit. Saved queries have no catalog path. */
export function hitHref(hit: SearchHit): string | null {
  if (hit.object_type === "saved") return null;
  const [c, s, t] = hit.fqn.split(".");
  if (!c || !s || !t) return null;
  return `/catalogs/${encodeURIComponent(c)}/${encodeURIComponent(s)}/${encodeURIComponent(t)}`;
}

/** Text copied with Shift+Enter: the fqn, with the column name appended for column hits. */
export function hitFqn(hit: SearchHit): string {
  if (hit.object_type === "saved") return hit.name;
  return hit.column_name ? `${hit.fqn}.${hit.column_name}` : hit.fqn;
}

/** Short secondary label shown under the name. */
export function hitSubtitle(hit: SearchHit): string {
  if (hit.object_type === "saved") return hit.comment || "Saved query";
  return hit.column_name ? hit.fqn : hit.comment || hit.fqn;
}

/** Parses the `types` URL param ('table,view') into known object types. */
export function parseTypes(raw: string | null): ObjectType[] {
  return (raw ?? "")
    .split(",")
    .map((t) => t.trim())
    .filter((t): t is ObjectType =>
      (OBJECT_TYPES as readonly string[]).includes(t),
    );
}
