import { test, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { startEndpointForScanType, planScanLaunch } from '../lib/scan-start.mjs';

// The wizard created a scan and stopped. The scans table could start one, via a
// switch on scan.type that picked nmap/start, zap/start or multi/start
// (components/scans/Scans.js). Rather than copy that switch into the wizard,
// both now read it from here: two copies would be two chances for the wizard's
// idea of "multi" to drift from the runner's, which is the class of bug
// SECEU already hit when the multi runner's nmap profile list went stale.
test('each scan type maps to the route that runs it', () => {
  assert.equal(startEndpointForScanType('network'), 'nmap/start');
  assert.equal(startEndpointForScanType('web'), 'zap/start');
  assert.equal(startEndpointForScanType('multi'), 'multi/start');
});

// An unknown type must not be guessed at. Returning a default would POST a web
// scan's document to the nmap runner, which answers "unsupported scan type"
// after the UI has already claimed the scan was launched.
test('an unknown scan type has no start route', () => {
  for (const t of ['', null, undefined, 'metasploit', 'NETWORK', 'nmap']) {
    assert.equal(startEndpointForScanType(t), null, `${JSON.stringify(t)} must not map to a route`);
  }
});

// Pressing "Launch Scan" twice must not insert two scans.
//
// The wizard creates the document and then starts it. When the start half fails
// the modal stays open showing why, and the obvious next action is to press the
// button again - which used to POST /scan/create a second time and leave a
// duplicate behind. That path is not rare: install.sh falls back to the
// committed bin/server when Go is missing, and that binary predates the id in
// the create response, so every launch on such a host takes it.
describe('planScanLaunch', () => {
  it('creates the scan the first time', () => {
    assert.deepEqual(planScanLaunch({ created: null, scanType: 'network' }),
      { action: 'create' });
  });

  it('starts the scan it already created instead of creating another', () => {
    assert.deepEqual(
      planScanLaunch({ created: { id: '6b1c1855a9dec43186e43969' }, scanType: 'network' }),
      { action: 'start', endpoint: 'nmap/start', scanId: '6b1c1855a9dec43186e43969' });
  });

  it('refuses to create again when the created scan has no usable id', () => {
    // The server answered without one - an older binary. The document exists, so
    // creating a second is the one thing that must not happen.
    const plan = planScanLaunch({ created: { id: null }, scanType: 'network' });
    assert.equal(plan.action, 'blocked');
    assert.match(plan.reason, /could not be started/i);
  });

  it('refuses to create again when the scan type has no runner', () => {
    const plan = planScanLaunch({ created: { id: 'abc' }, scanType: 'metasploit' });
    assert.equal(plan.action, 'blocked');
  });
});
