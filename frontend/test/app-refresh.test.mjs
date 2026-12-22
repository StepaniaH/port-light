import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { refreshFleet } from '../js/fleet.js';

// Exercise the actual app coordinator and its SSE callback without booting the UI.
const source = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
const start = source.indexOf('  let loadGeneration = 0;');
const end = source.indexOf('  configureDetail(');
assert.ok(start > 0 && end > start);
const coordinator = source.slice(start, end);
const settle = () => new Promise(resolve => setImmediate(resolve));
const data = { ports: [], summary: { hidden_locked: false } };

function createApp(fetchOccupancy, options = {}) {
  const listeners = {};
  const streams = [];
  const document = { hidden: false };
  class EventSource {
    constructor() { streams.push(this); }
    addEventListener(name, callback) { listeners[name] = callback; }
    close() { this.closed = true; }
  }
  const S = {
    settings: { auto_refresh: true, refresh_ms: 300000 }, route: { name: 'grid' },
    focusHostId: 'local', showHidden: false, hostMaps: {}, currentData: data,
    lockedHitCache: {}, lockedHitInflight: {}, hostRetrying: {},
  };
  const app = runInNewContext(coordinator + '\n({loadPorts, tick, startEventStream, syncEventStream, inFlight: () => refreshInFlight})', {
    S, refreshFleet, hasPeers: options.hasPeers || (() => true), usesFocusedHostView: () => false,
    listedHosts: options.listedHosts || (() => ['local', 'peer1', 'peer2', 'peer3'].map(id => ({ id }))),
    fetchPorts: options.fetchPorts || (opts => fetchOccupancy('local', opts)),
    fetchHostOccupancy: fetchOccupancy,
    fetchHostHealth: options.fetchHostHealth || (async () => ({ scanners: {} })),
    renderScanners: options.renderScanners || (() => {}),
    grid: { setAttribute() {} },
    dataForHost: id => S.hostMaps[id]?.data || null,
    hostBoards: { querySelectorAll: () => [] }, modalOpen: () => false,
    occupancyFingerprint: options.occupancyFingerprint || (() => 'snapshot'),
    render: options.render || (() => {}),
    markRefreshed() {}, setSyncError() {},
    EventSource, window: { EventSource }, document, setInterval() {}, clearInterval() {},
  });
  return { S, app, listeners, streams, document };
}

test('event stream closes on management and hidden pages and resumes on the visible grid', () => {
  const { S, app, streams, document } = createApp(async () => ({ ok: true, data }));
  app.syncEventStream();
  assert.equal(streams.length, 1);
  S.route.name = 'manage';
  app.syncEventStream();
  assert.equal(streams[0].closed, true);
  S.route.name = 'grid';
  app.syncEventStream();
  assert.equal(streams.length, 2);
  document.hidden = true;
  app.syncEventStream();
  assert.equal(streams[1].closed, true);
  document.hidden = false;
  S.settings.auto_refresh = false;
  app.syncEventStream();
  assert.equal(streams.length, 2);
});

test('local SSE events do not poll peers before the configured interval', async () => {
  const fetched = [];
  const { app, listeners } = createApp(async id => {
    fetched.push(id);
    return { ok: true, data };
  });
  app.startEventStream();
  for (let i = 0; i < 2; i++) {
    listeners.refresh();
    await app.inFlight();
  }
  assert.deepEqual(fetched, ['local', 'local']);
  fetched.length = 0;
  await app.tick();
  assert.deepEqual(fetched, ['local', 'peer1', 'peer2', 'peer3'], 'manual/timer refresh still covers the fleet');
});

test('an obsolete queued sweep does not start a request for a newer isolated unlock', async () => {
  const pending = [];
  const { S, app } = createApp((id, opts) => new Promise(resolve => {
    pending.push({ id, isolated: !!opts?.isolated, resolve });
  }));
  const sweep = app.loadPorts();
  S.focusHostId = 'peer3';
  const unlock = app.loadPorts({ isolated: true });
  pending[0].resolve({ ok: true, data });
  await settle();
  const peer3Requests = pending.filter(request => request.id === 'peer3');
  for (const request of pending) request.resolve({ ok: true, data });
  await Promise.all([sweep, unlock]);
  assert.equal(peer3Requests.length, 1, 'stale work must not abort the isolated request');
  assert.equal(peer3Requests[0].isolated, true);
});

test('queued local events cannot downgrade or duplicate a pending fleet refresh', async () => {
  const fetched = [];
  let release;
  const first = new Promise(resolve => { release = resolve; });
  const { app, listeners } = createApp(async id => {
    fetched.push(id);
    if (fetched.length === 1) await first;
    return { ok: true, data };
  });
  app.startEventStream();
  listeners.refresh();
  listeners.refresh();
  app.tick();
  listeners.refresh();
  assert.deepEqual(fetched, ['local']);
  release();
  await app.inFlight();
  await app.inFlight();
  assert.deepEqual(fetched, ['local', 'local', 'peer1', 'peer2', 'peer3']);
});

test('local events remain local when a remote machine is focused and respect auto-refresh', async () => {
  const fetched = [];
  const { S, app, listeners } = createApp(async id => {
    fetched.push(id);
    return { ok: true, data };
  });
  S.focusHostId = 'peer3';
  app.startEventStream();
  listeners.refresh();
  await app.inFlight();
  assert.deepEqual(fetched, ['local']);
  S.settings.auto_refresh = false;
  listeners.refresh();
  assert.deepEqual(fetched, ['local']);
  S.settings.auto_refresh = true;
  S.route.name = 'settings';
  listeners.refresh();
  assert.deepEqual(fetched, ['local']);
});

test('304 Not Modified polls skip /health until occupancy changes, degrades, or is manually refreshed', async () => {
  const healthCalls = [];
  let mode = 'initial';
  const healthy = { ports: [], summary: { scan_complete: true, stale: false, sources: { listen: 'ok' } } };
  const degraded = { ports: [], summary: { scan_complete: false, stale: true, sources: { listen: 'failed' } } };
  const { app } = createApp(
    async id => {
      if (mode === 'initial' || mode === 'changed') return { ok: true, data: healthy };
      if (mode === 'degraded-304') return { ok: true, unchanged: true, data: degraded };
      return { ok: true, unchanged: true, data: healthy };
    },
    {
      fetchHostHealth: async id => {
        healthCalls.push(id);
        return { scanners: { proc: true, listen_source: 'proc' } };
      },
    },
  );

  await app.tick();
  assert.deepEqual(healthCalls, ['local', 'peer1', 'peer2', 'peer3']);

  healthCalls.length = 0;
  mode = 'unchanged';
  await app.tick();
  assert.deepEqual(healthCalls, [], 'idle 304 poll must not re-fetch /health');

  await app.tick({ manual: true });
  assert.deepEqual(healthCalls, ['local', 'peer1', 'peer2', 'peer3'], 'manual refresh re-checks /health');

  healthCalls.length = 0;
  mode = 'degraded-304';
  await app.tick();
  assert.deepEqual(healthCalls, ['local', 'peer1', 'peer2', 'peer3'], 'non-ok scanner summary refreshes /health');

  healthCalls.length = 0;
  mode = 'changed';
  await app.tick();
  assert.deepEqual(healthCalls, ['local', 'peer1', 'peer2', 'peer3'], 'changed occupancy refreshes /health');
});

test('single-host 304 polls also reuse cached scanner health', async () => {
  let healthCount = 0;
  let unchanged = false;
  const snapshot = { ports: [], summary: { scan_complete: true, stale: false } };
  const { app } = createApp(
    async () => ({ ok: true, unchanged, data: snapshot }),
    {
      hasPeers: () => false,
      fetchHostHealth: async () => {
        healthCount += 1;
        return { scanners: { proc: true, listen_source: 'ss' } };
      },
    },
  );

  await app.tick();
  assert.equal(healthCount, 1);

  unchanged = true;
  await app.tick();
  assert.equal(healthCount, 1);

  await app.tick({ manual: true });
  assert.equal(healthCount, 2);
});

test('waterfall multi-host sweep renders progressively as each host resolves and skips idle 304 renders', async () => {
  const resolvers = {};
  let renderCount = 0;
  let versionCounter = 0;
  let SRef;
  const { S, app } = createApp(
    id => new Promise(resolve => { resolvers[id] = resolve; }),
    {
      occupancyFingerprint: () => JSON.stringify(
        ['local', 'peer1', 'peer2', 'peer3'].map(id => ({
          id,
          ver: SRef.hostMaps[id]?.data?._ver || 0,
          err: SRef.hostMaps[id]?.error || '',
        })),
      ),
      render() { renderCount += 1; },
    },
  );
  SRef = S;

  const sweep = app.tick();
  await settle();
  assert.equal(renderCount, 0, 'nothing rendered while all hosts are still pending');

  // Local resolves fast -> renders immediately before slow peers settle.
  resolvers.local({ ok: true, data: { _ver: ++versionCounter, ports: [], summary: { hidden_locked: false } } });
  await settle();
  await settle();
  assert.equal(renderCount, 1, 'local rendered progressively in waterfall mode');

  // Peer1 resolves next -> renders progressively again.
  resolvers.peer1({ ok: true, data: { _ver: ++versionCounter, ports: [], summary: { hidden_locked: false } } });
  await settle();
  await settle();
  assert.equal(renderCount, 2, 'peer1 rendered progressively before peer2/peer3 finish');

  // Peer2 fails -> renders error progressively.
  resolvers.peer2({ ok: false });
  await settle();
  await settle();
  assert.equal(S.hostMaps.peer2.error, 'down');
  assert.equal(renderCount, 3, 'peer2 error rendered progressively');

  // Peer3 resolves last.
  resolvers.peer3({ ok: true, data: { _ver: ++versionCounter, ports: [], summary: { hidden_locked: false } } });
  await sweep;
  assert.equal(renderCount, 4, 'final host rendered without duplicate post-sweep render');

  // Idle 304 sweep where nothing changed triggers zero renders.
  const idleSweep = app.tick();
  await settle();
  for (const id of ['local', 'peer1', 'peer2', 'peer3']) {
    if (resolvers[id]) {
      resolvers[id](id === 'peer2'
        ? { ok: false }
        : { ok: true, unchanged: true, data: S.hostMaps[id].data });
    }
  }
  await settle();
  if (resolvers.peer3) resolvers.peer3({ ok: true, unchanged: true, data: S.hostMaps.peer3.data });
  await idleSweep;
  assert.equal(renderCount, 4, 'idle 304 poll does not trigger unnecessary renders');
});

test('i18n.js eagerly kicks off initial locale load, memoizes boot calls, and allows switching back', async () => {
  const i18nSrc = readFileSync(new URL('../i18n.js', import.meta.url), 'utf8');
  const fetched = [];
  const attrs = {};
  const fakeWindow = {};
  const ctx = {
    window: fakeWindow,
    navigator: { language: 'en-US', languages: ['en-US'] },
    localStorage: { getItem: () => null },
    NodeFilter: { SHOW_TEXT: 4 },
    document: {
      documentElement: {
        lang: '',
        setAttribute(k, v) { attrs[k] = v; },
      },
      body: {},
      querySelectorAll: () => [],
    },
    fetch: async url => {
      fetched.push(String(url));
      const code = String(url).match(/locales\/([^.]+)\.json/)[1];
      return {
        ok: true,
        json: async () => ({ greeting: code === 'fr' ? 'Bonjour' : 'Hello' }),
      };
    },
  };
  runInNewContext(i18nSrc, ctx);
  assert.equal(fetched.length, 1, 'initial locale fetch starts eagerly on script execution');
  assert.match(fetched[0], /\/locales\/en\.json\?v=\d+/);

  const p1 = fakeWindow.PortLightI18n.load();
  const p2 = fakeWindow.PortLightI18n.load('auto');
  assert.equal(p1, p2, 'repeated default load() reuses memoized boot promise');
  assert.equal(await p1, 'en');
  assert.equal(fetched.length, 1, 'no duplicate fetch for initial locale');
  assert.equal(fakeWindow.PortLightI18n.t('greeting'), 'Hello');

  assert.equal(await fakeWindow.PortLightI18n.load('fr'), 'fr');
  assert.equal(fakeWindow.PortLightI18n.t('greeting'), 'Bonjour');
  assert.equal(fetched.length, 2);

  // Switching back to en must not get stuck on the cleared boot promise.
  assert.equal(await fakeWindow.PortLightI18n.load('en'), 'en');
  assert.equal(fakeWindow.PortLightI18n.t('greeting'), 'Hello');
  assert.equal(fetched.length, 2, 'en served from cache without refetch');
});

test('startApp fetches meta, settings, hosts, and initial i18n concurrently in deterministic order', async () => {
  const bootStart = source.indexOf('  function startApp() {');
  const bootEnd = source.lastIndexOf('})();');
  assert.ok(bootStart > 0 && bootEnd > bootStart);
  const bootSlice = source.slice(bootStart, bootEnd);
  const order = [];
  const started = [];
  const pending = {};
  const deferred = name => {
    started.push(name);
    return new Promise(resolve => { pending[name] = resolve; });
  };
  const S = {
    sortMode: 'port-asc', rangeStart: 1, rangeEnd: 9999,
    meta: {}, settings: { locale: 'auto' }, hostCatalog: {},
    focusHostId: 'local', showHidden: false, hiddenUnlock: '', kindFilters: new Set(),
  };
  const PortLightI18n = {
    load(pref) {
      if (pref === undefined) return deferred('i18n-boot');
      order.push('i18n:' + pref);
      return Promise.resolve(pref);
    },
    applyDom() { order.push('applyDom'); },
    setSampleCopies() { order.push('samples'); },
  };
  runInNewContext(bootSlice, {
    S,
    sortSelect: { value: '' },
    rangeStartInput: { value: '' },
    rangeEndInput: { value: '' },
    enhanceSelects() {},
    syncFilterUI() {},
    applyAppearance() {},
    fetchMeta: () => deferred('meta'),
    fetchSettings: () => deferred('settings'),
    fetchHosts: () => deferred('hosts'),
    applyServerSettings(doc) { order.push('settings:' + doc.values.locale); S.settings.locale = doc.values.locale; },
    reconcileHostCatalog(catalog) { S.hostCatalog = catalog; },
    hostById: () => ({ id: 'local' }),
    renderUiLinks() {},
    syncSupporterHeader() { order.push('supporter'); },
    syncHiddenButton() {},
    applyRoute() { order.push('route'); },
    setupRefresh() { order.push('refresh'); },
    syncHeaderHeight() {},
    PortLightI18n,
    window: { PortLightI18n },
    document: {
      documentElement: { setAttribute() {} },
      getElementById: () => ({ textContent: '' }),
    },
  });
  assert.deepEqual(started.sort(), ['hosts', 'i18n-boot', 'meta', 'settings'], 'all boot requests launch concurrently');
  // Resolve out of order (hosts -> settings -> i18n -> meta) to verify deterministic application order.
  pending.hosts({ local: { id: 'local' }, peers: [] });
  pending.settings({ values: { locale: 'ja' } });
  pending['i18n-boot']('en');
  pending.meta({ version: '1.0.0', preview: { samples: {} } });
  await settle();
  await settle();
  assert.deepEqual(order, ['samples', 'supporter', 'settings:ja', 'i18n:ja', 'applyDom', 'supporter', 'route', 'refresh']);
});

test('multi-host loadPorts and tick never assign local data to S.currentData when focused peer is unavailable and still render', async () => {
  let renderCalls = 0;
  let SRef;
  const localData = { ports: [{ port: 8080, status: 'configured', manual_label: 'LOCAL' }], summary: { hidden_locked: false } };
  const { S, app } = createApp(
    async id => (id === 'local' ? { ok: true, data: localData } : { ok: false }),
    {
      occupancyFingerprint: () => JSON.stringify({
        local: !!SRef.hostMaps.local?.data,
        peer1Err: SRef.hostMaps.peer1?.error || '',
      }),
      render() { renderCalls += 1; },
    },
  );
  SRef = S;
  S.focusHostId = 'peer1';
  S.currentData = null;

  await app.tick();
  assert.equal(S.currentData, null, 'focused peer1 failed, so S.currentData must remain null rather than falling back to local');
  assert.ok(renderCalls >= 1, 'progressive/post-sweep render still runs when focused host has no data');
});

test('single-host loadPorts and tick keep S.hostMaps.local synchronized with S.currentData on success and error', async () => {
  let mode = 'ok';
  const freshLocal = {
    ports: [{ port: 8080, status: 'configured', manual_label: 'FRESH-LOCAL' }],
    summary: { scan_complete: true, hidden_locked: false },
  };
  const oldLocal = {
    ports: [{ port: 8080, status: 'configured', manual_label: 'LOCAL-ONLY' }],
    summary: { scan_complete: true, hidden_locked: false },
  };
  const { S, app } = createApp(
    async () => (mode === 'ok' ? { ok: true, data: freshLocal } : { ok: false }),
    { hasPeers: () => false },
  );
  S.hostMaps = { local: { data: oldLocal, error: 'down' } };
  S.currentData = oldLocal;

  await app.tick();
  assert.equal(S.currentData, freshLocal);
  assert.equal(S.hostMaps.local.data, freshLocal, 'single-host tick must also update S.hostMaps.local.data');
  assert.equal(S.hostMaps.local.error, '', 'single-host tick must clear S.hostMaps.local.error on success');

  mode = 'fail';
  await app.tick();
  assert.equal(S.hostMaps.local.error, 'down', 'single-host failure must record S.hostMaps.local.error = down');
});

test('delayed health response from old peer URL cannot write stale occupancy back after same-ID URL change', async () => {
  let peerUrl = 'http://10.0.0.2:2100';
  let releaseOldHealth;
  const oldPeerData = {
    ports: [{ port: 8080, status: 'used', manual_label: 'FROM-A' }],
    summary: { scan_complete: true, hidden_locked: false },
  };
  const { S, app } = createApp(
    async id => {
      if (id === 'local') return { ok: true, data };
      if (peerUrl === 'http://10.0.0.2:2100') return { ok: true, data: oldPeerData };
      return { ok: false };
    },
    {
      listedHosts: () => [{ id: 'local' }, { id: 'peer1', url: peerUrl }],
      fetchHostHealth: id => {
        if (id === 'peer1' && peerUrl === 'http://10.0.0.2:2100' && !releaseOldHealth) {
          return new Promise(resolve => { releaseOldHealth = resolve; });
        }
        return Promise.resolve(peerUrl === 'http://10.0.0.2:2100' ? { scanners: { docker: true } } : null);
      },
    },
  );
  S.focusHostId = 'peer1';
  S.currentData = null;

  // 1. Start sweep against Host A: occupancy resolves with FROM-A while health hangs.
  const firstSweep = app.loadPorts();
  await settle();
  await settle();
  assert.equal(typeof releaseOldHealth, 'function');

  // 2. User edits peer1's URL to unreachable Host B under the same peer ID (evicting S.hostMaps.peer1).
  peerUrl = 'http://10.0.0.99:2100';
  delete S.hostMaps.peer1;
  S.currentData = null;

  // 3. Delayed Host A health response finally arrives before any new refresh runs.
  releaseOldHealth({ scanners: { docker: true } });
  await firstSweep;
  assert.equal(S.hostMaps.peer1, undefined, 'stale Promise.all closure must not repopulate S.hostMaps.peer1 with FROM-A');
  assert.equal(S.currentData, null);

  // 4. Subsequent refresh against unreachable Host B records error=down with zero stale FROM-A data.
  await app.tick();
  assert.equal(S.hostMaps.peer1?.error, 'down');
  assert.equal(S.hostMaps.peer1?.data, undefined);
  assert.equal(S.currentData, null);
});
