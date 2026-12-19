import { RATINGS, type Blocker, type Rating } from './types';
import { RATING_COLOR, RATING_HELP, type Thresholds } from './model';

export function RatingBadge({ rating, limited }: { rating: Rating; limited?: boolean }) {
  return (
    <span
      className="sk-badge"
      data-rating={rating}
      style={{ color: rating === 'dormant' ? 'var(--text)' : RATING_COLOR[rating] }}
      title={limited ? 'Never read, but the usage history is shorter than the cold window' : undefined}
    >
      {rating}
      {limited ? '*' : ''}
    </span>
  );
}

export function BlockerBadges({ blockers, safe }: { blockers: Blocker[]; safe: boolean }) {
  if (blockers.length === 0) return <span className="sk-badge" data-tone="success">safe</span>;
  return (
    <div className="dh-blockers">
      {!safe ? null : <span className="sk-badge" data-tone="success">safe</span>}
      {blockers.map((b) => (
        <span key={b.kind} className="sk-badge" data-tone={b.severity === 'hard' ? 'danger' : 'warn'} title={b.message}>
          {b.kind.replace(/_/g, ' ')}
        </span>
      ))}
    </div>
  );
}

export function Legend({ thresholds }: { thresholds: Thresholds }) {
  return (
    <div className="dh-legend" aria-label="rating legend">
      {RATINGS.map((r) => (
        <span key={r}>
          <span className="dh-swatch" style={{ background: RATING_COLOR[r], boxShadow: r === 'dormant' ? 'inset 0 0 0 1px var(--text-muted)' : undefined }} />
          <b>{r}</b> {RATING_HELP[r](thresholds)}
        </span>
      ))}
    </div>
  );
}
