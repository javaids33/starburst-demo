import { lazy } from "react";
import { registerTopbarItem } from "../../shell/extensions";
import type { FeatureModule } from "../../shell/types";
import { SearchBox } from "./SearchBox";
import "./explorer_search.css";

const Page = lazy(() => import("./Page"));

registerTopbarItem({ id: "explorer_search", order: 10, Component: SearchBox });

const mod: FeatureModule = {
  id: "explorer_search",
  title: "Global search",
  section: "Data",
  path: "search",
  icon: "\u2315",
  order: 30,
  hidden: true,
  element: <Page />,
};
export default mod;
