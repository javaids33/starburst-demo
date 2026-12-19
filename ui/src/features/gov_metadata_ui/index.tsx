import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));
const SuggestionsPage = lazy(() => import('./SuggestionsPage'));

const metadata: FeatureModule = {
  id: 'gov_metadata_ui',
  title: 'Metadata console',
  section: 'Governance',
  path: 'governance/metadata',
  icon: '\u270E',
  order: 20,
  element: <Page />,
};

// Nested under the console in the nav; sub-page of the same feature.
const suggestions: FeatureModule = {
  id: 'gov_metadata_suggestions',
  title: 'Suggestions',
  section: 'Governance',
  parent: 'gov_metadata_ui',
  path: 'governance/suggestions',
  icon: '\u2713',
  order: 30,
  element: <SuggestionsPage />,
};

// Two pages under unrelated paths, so this index default-exports an array (see shell/registry.ts).
export default [metadata, suggestions];
