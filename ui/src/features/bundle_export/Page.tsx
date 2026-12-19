import { PageHeader, Tabs } from '../../shell/components';
import ExportTab from './ExportTab';
import { useProviders } from './model';

export default function PromotionPage() {
  const providers = useProviders();
  const signing = providers.data?.signing;
  const tail =
    signing === undefined
      ? ''
      : signing
        ? ' Bundles are signed.'
        : ' Bundles are unsigned until CONSOLE_BUNDLE_KEY is set on the API.';
  return (
    <div>
      <PageHeader
        title="Promotion"
        subtitle={`Package catalogs, schemas, DDL, comments and Trino Console objects into a bundle for another environment.${tail}`}
      />
      <Tabs tabs={[{ id: 'export', label: 'Export', content: <ExportTab /> }]} urlParam="tab" />
    </div>
  );
}
