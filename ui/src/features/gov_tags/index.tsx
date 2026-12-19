import { lazy } from 'react';
import { registerFeaturePanel, registerTableBadge, registerTableTab } from '../../shell/extensions';
import type { FeatureModule } from '../../shell/types';
import { OwnerBadges } from './Badges';
import { ContactCard } from './ContactCard';

const Page = lazy(() => import('./Page'));
const TagsTab = lazy(() => import('./TagsTab'));

registerTableTab({ id: 'gov_tags', label: 'Tags & contacts', order: 40, Component: TagsTab });
registerTableBadge({ id: 'gov_tags', Component: OwnerBadges });
registerFeaturePanel('table.sidebar', { id: 'gov_tags.contact_card', Component: ContactCard });

const mod: FeatureModule = {
  id: 'gov_tags',
  title: 'Tags & suggestions',
  section: 'Governance',
  path: 'governance/tags',
  icon: '\u2691',
  order: 10,
  element: <Page />,
};
export default mod;
