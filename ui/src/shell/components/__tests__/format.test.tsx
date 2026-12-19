import { render, screen } from '@testing-library/react';
import { fmtBytes, fmtDuration, fmtNumber, fmtUsd, relativeTime, RelativeTime } from '../index';

describe('formatters', () => {
  it('fmtDuration', () => {
    expect(fmtDuration(0.25)).toBe('250ms');
    expect(fmtDuration(12.34)).toBe('12s');
    expect(fmtDuration(3.21)).toBe('3.2s');
    expect(fmtDuration(303)).toBe('5m 03s');
    expect(fmtDuration(7500)).toBe('2h 05m');
    expect(fmtDuration(90000)).toBe('1d 1h');
    expect(fmtDuration(null)).toBe('-');
  });
  it('fmtBytes', () => {
    expect(fmtBytes(0)).toBe('0 B');
    expect(fmtBytes(1536)).toBe('1.5 KB');
    expect(fmtBytes(5 * 1024 ** 3)).toBe('5.0 GB');
    expect(fmtBytes(undefined)).toBe('-');
  });
  it('fmtNumber / fmtUsd', () => {
    expect(fmtNumber(1234567)).toBe('1,234,567');
    expect(fmtNumber(1500, { compact: true })).toBe('1.5K');
    expect(fmtUsd(12.5)).toBe('$12.50');
    expect(fmtUsd(0.0012)).toBe('$0.0012');
  });
  it('relativeTime', () => {
    const now = Date.parse('2026-01-01T12:00:00Z');
    expect(relativeTime(now - 300_000, now)).toBe('5m ago');
    expect(relativeTime(now + 7_200_000, now)).toBe('in 2h');
    expect(relativeTime(now - 1000, now)).toBe('just now');
    expect(relativeTime('garbage', now)).toBe('-');
  });
  it('RelativeTime renders a time element', () => {
    render(<RelativeTime value={Date.now() - 120_000} refreshMs={0} />);
    expect(screen.getByText('2m ago').tagName).toBe('TIME');
  });
});
