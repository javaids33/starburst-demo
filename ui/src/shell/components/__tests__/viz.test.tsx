import { render, screen } from '@testing-library/react';
import { BarList, Gantt, Heatmap, Sparkline, TimeSeriesChart, layoutDag } from '../index';

describe('charts', () => {
  it('TimeSeriesChart renders each kind', () => {
    for (const kind of ['line', 'area', 'bar'] as const) {
      const { unmount, container } = render(<TimeSeriesChart kind={kind} stacked width={400} x="t" series={[{ key: 'a' }, { key: 'b' }]} data={[{ t: '1', a: 1, b: 2 }, { t: '2', a: 3, b: 1 }]} />);
      expect(screen.getByTestId('timeseries')).toHaveAttribute('data-kind', kind);
      expect(container.querySelector('svg')).not.toBeNull();
      unmount();
    }
  });
  it('BarList scales to max', () => {
    render(<BarList items={[{ label: 'a', value: 50 }, { label: 'b', value: 100 }]} />);
    const fills = document.querySelectorAll<HTMLElement>('.sk-barlist-fill');
    expect(fills[0].style.width).toBe('50%');
    expect(fills[1].style.width).toBe('100%');
  });
  it('Sparkline draws a polyline', () => {
    const { container } = render(<Sparkline values={[1, 3, 2]} />);
    expect(container.querySelector('polyline')?.getAttribute('points')?.split(' ')).toHaveLength(3);
  });
  it('Heatmap has 7x24 cells', () => {
    const matrix = Array.from({ length: 7 }, (_, d) => Array.from({ length: 24 }, (_, h) => d * h));
    const { container } = render(<Heatmap matrix={matrix} />);
    expect(container.querySelectorAll('.sk-heatmap-cell')).toHaveLength(168);
  });
  it('Gantt positions bars proportionally', () => {
    render(<Gantt items={[{ id: 'a', label: 'A', start: 0, end: 50, state: 'FINISHED' }, { id: 'b', label: 'B', start: 50, end: 100, state: 'FAILED' }]} />);
    expect(screen.getByTestId('gantt-bar-a').style.width).toBe('50%');
    expect(screen.getByTestId('gantt-bar-b').style.left).toBe('50%');
    expect(screen.getByTestId('gantt-bar-b')).toHaveAttribute('data-tone', 'danger');
  });
});

describe('DagView layout', () => {
  const nodes = ['a', 'b', 'c', 'd'].map((id) => ({ id }));
  const edges = [{ source: 'a', target: 'b' }, { source: 'a', target: 'c' }, { source: 'b', target: 'd' }, { source: 'c', target: 'd' }];
  it('lays a diamond out left to right', () => {
    const p = layoutDag(nodes, edges, 'LR');
    expect(p.a.x).toBeLessThan(p.b.x);
    expect(p.a.x).toBeLessThan(p.c.x);
    expect(p.b.x).toBeCloseTo(p.c.x);
    expect(p.b.x).toBeLessThan(p.d.x);
    expect(p.b.y).not.toBeCloseTo(p.c.y);
  });
  it('lays a diamond out top to bottom', () => {
    const p = layoutDag(nodes, edges, 'TB');
    expect(p.a.y).toBeLessThan(p.b.y);
    expect(p.b.y).toBeLessThan(p.d.y);
  });
  it('ignores edges to unknown nodes', () => {
    expect(() => layoutDag(nodes, [{ source: 'a', target: 'zz' }])).not.toThrow();
  });
});
