import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import mod from "../index";
import { groupHits, hitFqn, hitHref, parseTypes } from "../model";
import { SearchBox } from "../SearchBox";
import type { SearchHit } from "../api";

const hit = (over: Partial<SearchHit>): SearchHit => ({
  object_type: "table",
  fqn: "iceberg.sales.nation",
  name: "nation",
  column_name: null,
  comment: "",
  reads_30d: 0,
  score: 1,
  updated_at: null,
  saved_id: null,
  saved: null,
  ...over,
});

function mockFetch(search: SearchHit[]) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (u: string) => {
      calls.push(String(u));
      if (String(u).includes("/api/v1/features")) {
        return new Response(
          JSON.stringify([
            { id: "explorer_search", title: "Global search", status: "ok" },
          ]),
          {
            status: 200,
          },
        );
      }
      return new Response(
        JSON.stringify({ items: search, total: search.length }),
        { status: 200 },
      );
    }),
  );
  return calls;
}

function Probe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.pathname}</div>;
}

function renderBox() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/"]}>
        <SearchBox />
        <Routes>
          <Route path="*" element={<Probe />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("explorer_search module", () => {
  it("is a hidden Data module and stays out of the nav", () => {
    expect(mod.id).toBe("explorer_search");
    expect(mod.section).toBe("Data");
    expect(mod.hidden).toBe(true);
    expect(mod.path.startsWith("/")).toBe(false);
  });
});

describe("model helpers", () => {
  it("groups hits in fixed order and keeps rank order inside a group", () => {
    const groups = groupHits([
      hit({
        object_type: "column",
        column_name: "n_nationkey",
        fqn: "iceberg.sales.nation",
      }),
      hit({ name: "orders", fqn: "iceberg.sales.orders" }),
      hit({ name: "nation_v", fqn: "iceberg.sales.nation_v" }),
    ]);
    expect(groups.map((g) => g.type)).toEqual(["table", "column"]);
    expect(groups[0].items.map((h) => h.name)).toEqual(["orders", "nation_v"]);
  });

  it("builds catalog links and copy text", () => {
    expect(hitHref(hit({}))).toBe("/catalogs/iceberg/sales/nation");
    expect(hitHref(hit({ object_type: "saved", saved: null }))).toBeNull();
    expect(
      hitFqn(hit({ object_type: "column", column_name: "n_nationkey" })),
    ).toBe("iceberg.sales.nation.n_nationkey");
    expect(hitFqn(hit({}))).toBe("iceberg.sales.nation");
  });
});

describe("SearchBox", () => {
  it("debounces, shows grouped results and Enter opens the catalog page", async () => {
    const calls = mockFetch([
      hit({}),
      hit({
        object_type: "column",
        column_name: "n_nationkey",
        name: "n_nationkey",
      }),
    ]);
    renderBox();
    const input = await screen.findByRole("combobox");
    fireEvent.change(input, { target: { value: "nation" } });
    expect(await screen.findByText("Tables")).toBeTruthy();
    expect(screen.getByText("Columns")).toBeTruthy();
    await waitFor(() =>
      expect(calls.some((u) => u.includes("/explorer_search/?q=nation"))).toBe(
        true,
      ),
    );
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() =>
      expect(screen.getByTestId("loc").textContent).toBe(
        "/catalogs/iceberg/sales/nation",
      ),
    );
  });

  it("Shift+Enter copies the fqn of the active hit", async () => {
    mockFetch([hit({})]);
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    renderBox();
    const input = await screen.findByRole("combobox");
    fireEvent.change(input, { target: { value: "nation" } });
    await screen.findByText("Tables");
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith("iceberg.sales.nation"),
    );
    expect(screen.getByTestId("loc").textContent).toBe("/");
  });

  it("arrow keys move the active option", async () => {
    mockFetch([
      hit({ name: "a", fqn: "iceberg.s.a" }),
      hit({ name: "b", fqn: "iceberg.s.b" }),
    ]);
    renderBox();
    const input = await screen.findByRole("combobox");
    fireEvent.change(input, { target: { value: "x" } });
    await screen.findByText("Tables");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() =>
      expect(screen.getByTestId("loc").textContent).toBe(
        "/catalogs/iceberg/s/b",
      ),
    );
  });

  it("renders nothing when the feature is not installed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify([]), { status: 200 })),
    );
    const { container } = renderBox();
    await waitFor(() => expect(container.querySelector("input")).toBeNull());
  });
});

describe("search page helpers", () => {
  it("parseTypes keeps only known object types", () => {
    expect(parseTypes("table,view,bogus")).toEqual(["table", "view"]);
    expect(parseTypes(null)).toEqual([]);
  });
});
