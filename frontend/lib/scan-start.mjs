// Which pentest route runs a scan of a given type.
//
// POST /scan/create only inserts a document with status "created"; the run is
// started separately by /nmap/start, /zap/start or /multi/start, all of which
// take {scan_id}. The scans table has always known this mapping; the new-scan
// wizard did not, so its "Launch Scan" button created a scan and left it
// unstarted. Both read the mapping from here now.
//
// .mjs so `node --test` can import it directly: the frontend package has no
// "type": "module", so a .js file here is CommonJS to plain Node even though
// Next.js transpiles it as ESM. Same reason as lib/account-policy.mjs.

const START_ENDPOINTS = {
  network: 'nmap/start',
  web: 'zap/start',
  multi: 'multi/start',
};

/**
 * The start route for a scan type, or null when there is none.
 *
 * Null rather than a default: sending a scan to the wrong runner gets
 * "unsupported scan type" back after the UI has already told the operator the
 * scan was launched, which is worse than refusing up front.
 */
export function startEndpointForScanType(scanType) {
  return Object.prototype.hasOwnProperty.call(START_ENDPOINTS, scanType)
    ? START_ENDPOINTS[scanType]
    : null;
}

/**
 * Decides what pressing "Launch Scan" should do, given what the wizard has
 * already done.
 *
 * The wizard creates the scan document and then starts it. Those are two
 * requests, and the second can fail on its own - most routinely on a host where
 * install.sh fell back to the committed bin/server, which predates the id in the
 * create response, so the start half can never run. The modal stays open with
 * the reason, and pressing the button again is the natural thing to try.
 *
 * Once a document exists, creating a second one is the one outcome that must not
 * happen: both are real scans, both show in the table, and both are counted by
 * the dashboard. So after a create, the only moves are "start it" or "say why
 * not" - never "create again".
 *
 * @param {{created: {id: string|null}|null, scanType: string}} state
 */
export function planScanLaunch({ created, scanType }) {
  if (!created) {
    return { action: 'create' };
  }
  const endpoint = startEndpointForScanType(scanType);
  if (!created.id || !endpoint) {
    return {
      action: 'blocked',
      reason: 'Scan was created but could not be started automatically. Start it from the scans table.',
    };
  }
  return { action: 'start', endpoint, scanId: created.id };
}
