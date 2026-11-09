// One place that knows how to read a pentest scan timestamp.
//
// The field carries two shapes, because two code paths wrote it:
//
//   "2026-11-09T14_08_33"                 - set by the runners on scan start
//   "2026-11-09 14:08:33.1 +0200 EET"     - Go's t.String(), set at creation
//
// The backend now writes the first form everywhere, but documents created
// before that change still carry the second, so both have to render. Reading
// only the first produced "Invalid Date" in the scans table and "NaN days ago"
// on the home dashboard for every scan that was created but never started.
//
// Note that `new Date(...)` does not throw on nonsense - it returns an Invalid
// Date whose toLocaleString() is the literal string "Invalid Date". A try/catch
// around it therefore never fires, which is why the old fallbacks looked like
// they were handling the case and were not.

/** Returns a valid Date, or null if the string cannot be understood. */
export function parseScanDate(dateString) {
  if (!dateString) return null;

  if (typeof dateString !== 'string') {
    const direct = new Date(dateString);
    return isNaN(direct.getTime()) ? null : direct;
  }

  // Runner form: underscores separate the time parts.
  if (dateString.includes('_')) {
    const parsed = new Date(dateString.replace(/_/g, ':'));
    return isNaN(parsed.getTime()) ? null : parsed;
  }

  // Go's t.String(). The trailing zone abbreviation ("EET") is not parseable,
  // so keep the numeric offset and drop the name.
  const goForm = dateString.match(
    /^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(?:\.\d+)?(?: ([+-]\d{4}))?/
  );
  if (goForm) {
    const [, date, time, offset] = goForm;
    const parsed = new Date(`${date}T${time}${offset || ''}`);
    return isNaN(parsed.getTime()) ? null : parsed;
  }

  const parsed = new Date(dateString);
  return isNaN(parsed.getTime()) ? null : parsed;
}

/** Absolute timestamp for a table cell. 'N/A' when absent, 'Unknown' when
 *  present but unreadable - those are different states and should not look
 *  alike. */
export function formatScanDate(dateString) {
  const date = parseScanDate(dateString);
  if (!date) return dateString ? 'Unknown' : 'N/A';

  return date.toLocaleString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: true,
  });
}

/** Relative time for activity feeds. Empty string when unreadable, so the row
 *  renders without a timestamp rather than with "NaN days ago". */
export function timeAgo(dateString) {
  const date = parseScanDate(dateString);
  if (!date) return '';

  const seconds = Math.floor((Date.now() - date.getTime()) / 1000);
  if (seconds < 0) return 'just now';
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} hours ago`;
  return `${Math.floor(seconds / 86400)} days ago`;
}
