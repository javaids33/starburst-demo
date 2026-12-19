import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import mod from "../index";
import Page from "../Page";
import TableUsageTab from "../TableUsageTab";
import { getTableTabs } from "../../../shell/extensions";
import { tableFqn } from "../api";

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (u: string) => {
      const key = Object.keys(routes).find((k) => String(u).includes(k));
      const body = key ? routes[key] : { items: [], total: 0 };
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}
const wrap = (el: React.ReactElement) => (
  <QueryClientProvider
    client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
  >
    <MemoryRouter>{el}</MemoryRouter>
  </QueryClientProvider>
);

afterEach(() => vi.unstubAllGlobals());

describe("usage feature", () => {
  it("declares an Insights module and registers a Usage table tab", () => {
    expect(mod.section).toBe("Insights");
    expect(mod.path).toBe("insights/usage");
    const tabs = getTableTabs({
      catalog: "c",
      schema: "s",
      table: "t",
      connector: "iceberg",
    });
    expect(tabs.some((t) => t.id === "usage" && t.label === "Usage")).toBe(
      true,
    );
  });
  it("builds lowercase fqns", () => {
    expect(
      tableFqn({ catalog: "Iceberg", schema: "Sales", table: "Orders" }),
    ).toBe("iceberg.sales.orders");
  });
  it("renders top tables and bestsellers", async () => {
    mockFetch({
      "tables/top": {
        items: [
          {
            fqn: "iceberg.sales.orders",
            queries: 3,
            distinct_users: 2,
            bytes_read: 10,
            rows_read: 1,
            failed: 0,
            last_used: "2026-01-01",
            score: 9,
          },
        ],
        total: 1,
      },
    });
    render(wrap(<Page />));
    await waitFor(() =>
      expect(
        screen.getAllByText("iceberg.sales.orders").length,
      ).toBeGreaterThan(0),
    );
    expect(screen.getByText("Bestsellers")).toBeInTheDocument();
  });
  it("shows a Tools strip in the table usage tab", async () => {
    mockFetch({
      "tables/iceberg.s.t/usage": {
        fqn: "iceberg.s.t",
        days: 90,
        series: [],
        top_users: [],
        workload_types: [],
        by_tool: [{ tool: "superset", queries: 5, users: 2, sources: [] }],
        by_team: [{ team: "finance", queries: 5, users: 2 }],
        totals: { queries: 5, users: 2, bytes_read: 0 },
      },
    });
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    render(
      wrap(
        <TableUsageTab
          table={{
            catalog: "iceberg",
            schema: "s",
            table: "t",
            connector: "iceberg",
          }}
        />,
      ),
    );
    await waitFor(() => expect(screen.getByText("superset")).toBeTruthy());
    expect(screen.getByText("finance")).toBeTruthy();
  });
});
