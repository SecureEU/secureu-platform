import { test, expect } from '@playwright/test';
import {
  buildMethodChartData,
  MALFORMED_LABEL,
  OTHER_LABEL,
} from '../components/sqs/charts/httpMethodBuckets.mjs';

/**
 * SQS chart arithmetic.
 *
 * The headline case: a pie chart's slices must sum to the total the stat card
 * above it reports. They did not. "Other" was built from ranks 6-10 of a size-10
 * terms aggregation rather than the real remainder, and the
 * "Malformed / non-HTTP" slice was summed from those same buckets - but each
 * distinct piece of garbage has a doc_count near 1, so malformed requests almost
 * never make the top 10. The slice structurally undercounted the very signal its
 * own comment says it exists to show.
 *
 * These are pure functions, so no page is loaded.
 */

const slice = (data, name) => data.find(entry => entry.name === name);
const sum = data => data.reduce((total, entry) => total + entry.value, 0);

test.describe('buildMethodChartData', () => {
  test('slices sum to the total the backend reports', () => {
    // 900 + 80 + 2 in the buckets, 60 outside them = 1042 documents.
    const buckets = [
      { key: 'GET', doc_count: 900 },
      { key: 'POST', doc_count: 80 },
      { key: '\\x16\\x03\\x01', doc_count: 2 },
    ];

    const data = buildMethodChartData(buckets, { otherCount: 60, malformedCount: 50 });

    expect(sum(data)).toBe(1042);
  });

  test('malformed count comes from the backend, not the top-N buckets', () => {
    const buckets = [
      { key: 'GET', doc_count: 900 },
      { key: '\\x16\\x03\\x01', doc_count: 2 },
    ];

    const data = buildMethodChartData(buckets, { otherCount: 4900, malformedCount: 4800 });

    // 4800, not the 2 that happened to reach the top 10.
    expect(slice(data, MALFORMED_LABEL).value).toBe(4800);
  });

  test('"Other" counts documents outside the top-N, not just ranks 6-10', () => {
    const buckets = Array.from({ length: 8 }, (_, i) => ({
      key: ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS', 'TRACE'][i],
      doc_count: 100 - i,
    }));

    const withRemainder = buildMethodChartData(buckets, { otherCount: 5000, malformedCount: 0 });
    const withoutRemainder = buildMethodChartData(buckets, { otherCount: 0, malformedCount: 0 });

    expect(slice(withRemainder, OTHER_LABEL).value)
      .toBe(slice(withoutRemainder, OTHER_LABEL).value + 5000);
  });

  test('malformed documents outside the buckets are not double counted', () => {
    // 1000 in buckets + 500 outside. 400 of the outside ones are malformed, so
    // "Other" (standard only) must be 100, not 500.
    const buckets = [{ key: 'GET', doc_count: 1000 }];

    const data = buildMethodChartData(buckets, { otherCount: 500, malformedCount: 400 });

    expect(slice(data, OTHER_LABEL).value).toBe(100);
    expect(slice(data, MALFORMED_LABEL).value).toBe(400);
    expect(sum(data)).toBe(1500);
  });

  test('standard methods are never labelled malformed', () => {
    const buckets = [
      { key: 'PROPFIND', doc_count: 10 },
      { key: 'CONNECT', doc_count: 5 },
    ];

    const data = buildMethodChartData(buckets, { otherCount: 0, malformedCount: 0 });

    expect(slice(data, MALFORMED_LABEL)).toBeUndefined();
    expect(sum(data)).toBe(15);
  });

  test('falls back to the buckets when the backend sends no malformed count', () => {
    const buckets = [
      { key: 'GET', doc_count: 900 },
      { key: '\\x16\\x03', doc_count: 2 },
    ];

    const data = buildMethodChartData(buckets);

    expect(slice(data, MALFORMED_LABEL).value).toBe(2);
  });

  test('an inconsistent response never produces a negative slice', () => {
    const buckets = [{ key: 'GET', doc_count: 100 }];

    const data = buildMethodChartData(buckets, { otherCount: 10, malformedCount: 999 });

    for (const entry of data) expect(entry.value).toBeGreaterThanOrEqual(0);
  });

  test('empty input renders nothing rather than a zeroed chart', () => {
    expect(buildMethodChartData([])).toEqual([]);
    expect(buildMethodChartData(null)).toEqual([]);
    expect(buildMethodChartData(undefined, { malformedCount: 50 })).toEqual([]);
  });
});
