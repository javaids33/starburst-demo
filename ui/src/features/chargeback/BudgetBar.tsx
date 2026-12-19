import { budgetTone, budgetWidth } from './model';

/** Budget usage bar; null means no budget is set for the row. */
export function BudgetBar({ pct }: { pct: number | null }) {
  if (pct == null) return <span className="cb-muted">no budget</span>;
  return (
    <div className="cb-budget" data-tone={budgetTone(pct)} data-testid="budget-bar" title={`${pct.toFixed(1)}% of budget used`}>
      <div className="cb-budget-fill" style={{ width: `${budgetWidth(pct)}%` }} />
      <span className="cb-budget-label">{pct.toFixed(0)}%</span>
    </div>
  );
}
