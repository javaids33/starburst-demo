import { WorkflowHistory } from './History';

/** Tab body rendered by workflow_ui's DAG editor through the 'workflow.history' slot. */
export function HistoryPanel(props: { dagId?: string; dag?: unknown }) {
  if (!props.dagId) return null;
  return <WorkflowHistory workflowId={props.dagId} workflowType="dag" />;
}
