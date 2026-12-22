/* Tests for frontend/js/hosts.js URL/hash builders and fingerprint summary.
   Imports go through the same ?v= specifier as the source modules so both
   sides share one live S instance. */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import { readFileSync } from 'node:fs';
import './helpers/env.mjs';

const entrySrc = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
const version = entrySrc.match(/\?v=(\d+)/);
const V = version ? 'v=' + version[1] : '';

const { dataForHost, displayedHosts, occupancyUrl, portApiUrl, portHash, occupancyFingerprint, usesFocusedHostView, stampHostProvenance, reconcileHostCatalog } = await import('../js/hosts.js?' + V);
const { S } = await import('../js/state.js?' + V);

function withState(patch, fn) {
  const saved = {
    rangeStart: S.rangeStart,
    rangeEnd: S.rangeEnd,
    showHidden: S.showHidden,
    focusHostId: S.focusHostId,
    selectedHostId: S.selectedHostId,
    hostCatalog: S.hostCatalog,
    settings: S.settings,
  };
  try {
    Object.assign(S, patch);
    fn();
  } finally {
    Object.assign(S, saved);
  }
}

const PEER = 'deadbeef00112233';
const withPeers = (fn) =>
  withState({ hostCatalog: { local: { id: 'local', name: '', local: true }, peers: [{ id: PEER, name: 'nas' }] } }, fn);

test('occupancyUrl targets the flat endpoint without peers', () => {
  assert.equal(
    occupancyUrl('local'),
    '/api/ports?range_start=1&range_end=9999&include_hidden=false',
  );
  withPeers(() => {
    assert.notEqual(
      occupancyUrl('local'),
      '/api/ports?range_start=1&range_end=9999&include_hidden=false',
    );
  });
});

test('occupancyUrl encodes state and peer hosts into the query', () => {
  withPeers(() => {
    assert.equal(
      occupancyUrl(PEER),
      '/api/hosts/' + PEER + '/ports?range_start=1&range_end=9999&include_hidden=false',
    );
  });
  withState({ rangeStart: 1000, rangeEnd: 2000, showHidden: true }, () => {
    assert.equal(
      occupancyUrl('local'),
      '/api/ports?range_start=1000&range_end=2000&include_hidden=true',
    );
  });
});

test('portApiUrl switches between flat and per-host endpoints', () => {
  assert.equal(portApiUrl('local', 8080), '/api/ports/8080');
  withPeers(() => {
    assert.equal(portApiUrl('local', 8080), '/api/hosts/local/ports/8080');
    assert.equal(portApiUrl(PEER, 53), '/api/hosts/' + PEER + '/ports/53');
  });
});

test('api endpoints URL-encode peer host ids; hashes pass them through raw', () => {
  const weird = 'a b/c';
  withState(
    { hostCatalog: { local: { id: 'local', name: '', local: true }, peers: [{ id: weird, name: 'x' }] } },
    () => {
      assert.equal(portApiUrl(weird, 80), '/api/hosts/a%20b%2Fc/ports/80');
      assert.equal(portHash(weird, 80), '#/h/a b/c/port/80');
    },
  );
});

test('freshness changes trigger a view refresh', () => {
  const saved = S.currentData;
  try {
    S.currentData = { ports: [], summary: { free: 10, scan_complete: true } };
    const fresh = occupancyFingerprint();
    S.currentData.summary.stale = true;
    assert.notEqual(occupancyFingerprint(), fresh);
  } finally { S.currentData = saved; }
});

test('tab layout renders only the focused host regardless of fleet size', () => {
  const peers = Array.from({ length: 7 }, (_, i) => ({ id: 'peer000' + i, name: 'Peer ' + i }));
  withState({
    focusHostId: peers[4].id,
    settings: { host_layout: 'tabs' },
    hostCatalog: { local: { id: 'local', name: '', local: true }, peers, max_peers: 32 },
  }, () => {
    assert.equal(usesFocusedHostView(), true);
    assert.deepEqual(displayedHosts().map(host => host.id), [peers[4].id]);
  });
});

test('waterfall keeps all 32 peers visible instead of automatically switching layout', () => {
  const peers = Array.from({ length: 32 }, (_, i) => ({ id: 'peer000' + i, name: 'Peer ' + i }));
  withState({
    focusHostId: 'local',
    settings: { host_layout: 'waterfall' },
    hostCatalog: { local: { id: 'local', name: '', local: true }, peers, max_peers: 32 },
  }, () => {
    assert.equal(usesFocusedHostView(), false);
    assert.equal(displayedHosts().length, 33);
  });
});

test('tabs layout fingerprint reflects background peer changes for the open detail port', () => {
  const savedMaps = S.hostMaps;
  const savedPort = S.selectedPort;
  try {
    withState({
      focusHostId: 'local',
      settings: { host_layout: 'tabs' },
      hostCatalog: { local: { id: 'local', name: 'Hub', local: true }, peers: [{ id: PEER, name: 'NAS' }] },
    }, () => {
      S.hostMaps = { local: { data: { ports: [], summary: { scan_complete: true } } } };
      S.selectedPort = null;
      const closedBefore = occupancyFingerprint();
      S.hostMaps[PEER] = { data: { ports: [{ port: 8080, status: 'used', process: 'nas-app' }], summary: { scan_complete: true } } };
      assert.equal(occupancyFingerprint(), closedBefore, 'background peer changes do not churn grid when drawer is closed');

      S.hostMaps[PEER] = { ...S.hostMaps[PEER], error: 'down' };
      assert.notEqual(occupancyFingerprint(), closedBefore, 'background peer error updates tab indicator even when drawer is closed');
      S.hostMaps[PEER] = { data: S.hostMaps[PEER].data, error: '' };
      assert.equal(occupancyFingerprint(), closedBefore, 'cleared peer error restores fingerprint');

      S.selectedPort = 8080;
      const openLoaded = occupancyFingerprint();
      S.hostMaps[PEER] = { error: 'down', data: S.hostMaps[PEER].data };
      assert.notEqual(occupancyFingerprint(), openLoaded, 'peer error updates open detail fingerprint in tabs mode');
    });
  } finally {
    S.hostMaps = savedMaps;
    S.selectedPort = savedPort;
  }
});

test('dataForHost never falls back to S.currentData in multi-host mode', () => {
  const savedMaps = S.hostMaps;
  const savedCurrent = S.currentData;
  const peerData = { ports: [{ port: 8080, status: 'configured', manual_label: 'REMOTE-ONLY' }], summary: { scan_complete: true, configured: 1 } };
  const localData = { ports: [{ port: 8080, status: 'configured', manual_label: 'LOCAL-ONLY' }], summary: { scan_complete: true, configured: 1 } };
  try {
    withPeers(() => {
      S.hostMaps = { [PEER]: { data: peerData } };
      S.currentData = peerData;
      assert.equal(dataForHost(PEER), peerData);
      assert.equal(dataForHost('local'), null, 'unloaded local must not inherit peer S.currentData');
      assert.equal(dataForHost(), null, 'omitted hostId defaults to unloaded local and must return null');

      S.hostMaps.local = { data: localData };
      assert.equal(dataForHost('local'), localData);
    });

    // Single-host mode (no peers) still falls back to S.currentData for local only.
    S.hostMaps = {};
    S.currentData = localData;
    assert.equal(dataForHost('local'), localData);
    assert.equal(dataForHost(), localData);
    assert.equal(dataForHost(PEER), null);

    // Provenance guard: peer-stamped snapshot is NEVER returned for local even in single-host mode.
    const stampedPeer = stampHostProvenance({
      ports: [{ port: 8080, status: 'configured', manual_label: 'REMOTE-ONLY' }],
      summary: { scan_complete: true, configured: 1 },
    }, PEER);
    S.currentData = stampedPeer;
    S.hostMaps = { local: { data: stampedPeer } };
    assert.equal(dataForHost('local'), null);
    assert.equal(dataForHost(), null);
    assert.equal(occupancyFingerprint(), '');

    // Single-host mode prefers fresher local S.currentData over older S.hostMaps.local.data.
    const fresherLocal = stampHostProvenance({
      ports: [{ port: 8080, status: 'configured', manual_label: 'FRESH-LOCAL' }],
      summary: { scan_complete: true, configured: 1 },
    }, 'local');
    S.hostMaps = { local: { data: localData } };
    S.currentData = fresherLocal;
    assert.equal(dataForHost('local'), fresherLocal);

    // reconcileHostCatalog prunes removed peer state and resets focus/selection safely.
    withPeers(() => {
      S.hostMaps = { [PEER]: { data: stampedPeer }, local: { error: 'down' } };
      S.hostRetrying = { [PEER]: true };
      S.lockedHitCache = { [PEER + ':8080']: 'free', 'local:8080': 'locked' };
      S.lockedHitInflight = { [PEER + ':8080']: true };
      S.focusHostId = PEER;
      S.selectedHostId = PEER;
      S.selectedPort = 8080;
      S.currentData = stampedPeer;
      S.occupancyKey = 'old-key';

      reconcileHostCatalog({ local: { id: 'local', name: 'Hub', local: true }, peers: [] });
      assert.equal(S.hostMaps[PEER], undefined);
      assert.equal(S.hostRetrying[PEER], undefined);
      assert.equal(S.lockedHitCache[PEER + ':8080'], undefined);
      assert.equal(S.lockedHitCache['local:8080'], 'locked');
      assert.equal(S.lockedHitInflight[PEER + ':8080'], undefined);
      assert.equal(S.focusHostId, 'local');
      assert.equal(S.selectedHostId, 'local');
      assert.equal(S.selectedPort, null);
      assert.equal(S.currentData, null);
      assert.equal(S.occupancyKey, '');
    });

    // Editing an existing peer's URL or auth under the same ID invalidates stale endpoint caches,
    // while display-only edits (name/description) preserve the loaded snapshot without flicker.
    withState({
      hostCatalog: {
        local: { id: 'local', name: 'Hub', local: true },
        peers: [{ id: PEER, name: 'NAS', url: 'http://10.0.0.2:2100', username: 'admin', has_auth: true }],
      },
      focusHostId: PEER,
      selectedHostId: PEER,
    }, () => {
      S.hostMaps = { [PEER]: { data: stampedPeer } };
      S.lockedHitCache = { [PEER + ':8080']: 'free' };
      S.detailShownPort = 8080;
      S.portDetailGen = 5;

      // Display-only rename keeps cached data intact.
      reconcileHostCatalog({
        local: { id: 'local', name: 'Hub', local: true },
        peers: [{ id: PEER, name: 'Main NAS', url: 'http://10.0.0.2:2100', username: 'admin', has_auth: true }],
      });
      assert.equal(S.hostMaps[PEER]?.data, stampedPeer);
      assert.equal(S.lockedHitCache[PEER + ':8080'], 'free');
      assert.equal(S.detailShownPort, 8080);
      assert.equal(S.portDetailGen, 5);

      // Changing upstream URL under the same peer ID evicts old endpoint state.
      reconcileHostCatalog({
        local: { id: 'local', name: 'Hub', local: true },
        peers: [{ id: PEER, name: 'Main NAS', url: 'http://10.0.0.99:2100', username: 'admin', has_auth: true }],
      });
      assert.equal(S.hostMaps[PEER], undefined);
      assert.equal(S.lockedHitCache[PEER + ':8080'], undefined);
      assert.equal(S.focusHostId, PEER);
      assert.equal(S.selectedHostId, PEER);
      assert.equal(S.detailShownPort, null);
      assert.equal(S.portDetailGen, 6);
      assert.equal(S.currentData, null);
    });
  } finally {
    S.hostMaps = savedMaps;
    S.currentData = savedCurrent;
  }
});
