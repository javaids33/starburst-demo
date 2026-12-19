import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { useFeatureInstalled } from "../../shell/api";
import { openInEditor } from "../../shell/trino";
import { searchObjects, type SearchHit } from "./api";
import { flatten, groupHits, hitFqn, hitHref, hitSubtitle } from "./model";

export const DEBOUNCE_MS = 150;

/** Topbar entry. Renders nothing unless the explorer_search feature is installed. */
export function SearchBox() {
  const installed = useFeatureInstalled("explorer_search");
  return installed ? <SearchInput /> : null;
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

function SearchInput() {
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [note, setNote] = useState("");
  const q = useDebounced(text.trim(), DEBOUNCE_MS);
  const wrapRef = useRef<HTMLDivElement>(null);

  const { data, isFetching, error } = useQuery({
    queryKey: ["explorer_search", "topbar", q],
    queryFn: () => searchObjects({ q, limit: 20 }),
    enabled: q.length > 0,
    placeholderData: (prev) => prev,
    retry: false,
  });

  const groups = useMemo(() => groupHits(data?.items ?? []), [data]);
  const flat = useMemo(() => flatten(groups), [groups]);

  useEffect(() => setActive(0), [q]);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  const openHit = (hit: SearchHit) => {
    if (hit.object_type === "saved") {
      const s = hit.saved;
      if (!s?.sql) return;
      openInEditor(navigate, s.sql, {
        catalog: s.catalog ?? undefined,
        schema: s.schema_name ?? undefined,
      });
    } else {
      const href = hitHref(hit);
      if (href) navigate(href);
    }
    setOpen(false);
    setText("");
  };

  const copyHit = async (hit: SearchHit) => {
    const value = hitFqn(hit);
    try {
      await navigator.clipboard.writeText(value);
      setNote(`Copied ${value}`);
    } catch {
      setNote("Copy failed");
    }
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((i) => (flat.length ? (i + 1) % flat.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setOpen(true);
      setActive((i) => (flat.length ? (i - 1 + flat.length) % flat.length : 0));
    } else if (e.key === "Enter") {
      const hit = flat[active];
      if (!hit) return;
      e.preventDefault();
      if (e.shiftKey) void copyHit(hit);
      else openHit(hit);
    } else if (e.key === "Escape") {
      setOpen(false);
      setText("");
    }
  };

  const activeHit = flat[active];
  const listId = "explorer-search-list";

  return (
    <div className="es-topbar" ref={wrapRef} role="search">
      <input
        className="es-input"
        type="search"
        role="combobox"
        aria-label="Search tables, columns and saved queries"
        aria-expanded={open && text.trim().length > 0}
        aria-controls={listId}
        aria-activedescendant={
          open && activeHit ? `es-opt-${active}` : undefined
        }
        placeholder="Search objects"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
          setNote("");
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={onKeyDown}
      />
      {open && text.trim().length > 0 && (
        <div
          className="es-panel"
          id={listId}
          role="listbox"
          aria-label="Search results"
        >
          {error ? (
            <div className="es-empty">Search failed</div>
          ) : groups.length === 0 ? (
            <div className="es-empty">
              {isFetching ? "Searching..." : "No matches"}
            </div>
          ) : (
            groups.map((g) => (
              <div key={g.type} className="es-group">
                <div className="es-group-label">{g.label}</div>
                {g.items.map((hit) => {
                  const idx = flat.indexOf(hit);
                  const on = idx === active;
                  return (
                    <div
                      key={`${hit.object_type}|${hit.fqn}|${hit.column_name ?? ""}|${hit.saved_id ?? ""}`}
                      id={`es-opt-${idx}`}
                      role="option"
                      aria-selected={on}
                      className={`es-option${on ? " es-active" : ""}`}
                      onMouseEnter={() => setActive(idx)}
                      onMouseDown={(e) => {
                        e.preventDefault();
                        openHit(hit);
                      }}
                    >
                      <span className="es-name">
                        {hit.column_name ?? hit.name}
                      </span>
                      <span className="es-sub">{hitSubtitle(hit)}</span>
                    </div>
                  );
                })}
              </div>
            ))
          )}
          <div className="es-foot">
            {note || "Enter opens · Shift+Enter copies the name · arrows move"}
          </div>
        </div>
      )}
    </div>
  );
}
