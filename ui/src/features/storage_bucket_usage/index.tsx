import { lazy } from 'react';
import type { FeatureModule } from '../../shell/types';

const Page = lazy(() => import('./Page'));

const mod: FeatureModule = {
  id: 'storage_bucket_usage',
  title: 'Storage buckets',
  section: 'Observability',
  parent: 'storage_growth',
  path: 'observability/storage-buckets',
  icon: '\u25A5',
  order: 31,
  element: <Page />,
};
export default mod;
