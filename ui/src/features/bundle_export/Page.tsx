import { PageHeader, Tabs } from '../../shell/components';
import ExportTab from './ExportTab';

export default function PromotionPage() {
  return (
    <div>
      <PageHeader
        title="Promotion"
        subtitle="Package catalogs, schemas, DDL, comments and Trino Console objects into a signed bundle for another environment."
      />
      <Tabs tabs={[{ id: 'export', label: 'Export', content: <ExportTab /> }]} urlParam="tab" />
    </div>
  );
}
