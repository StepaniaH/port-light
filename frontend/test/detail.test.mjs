import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import './helpers/env.mjs';

const version = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8').match(/\?v=(\d+)/)[1];
const { S } = await import('../js/state.js?v=' + version);
const { configureDetail, renderDetail, showPortDetail, syncOpenDetail, unlockHidden } = await import('../js/detail.js?v=' + version);
const { portFromList, render } = await import('../js/grid.js?v=' + version);
const detail = document.getElementById('detail-content');
const PEER = 'abcdef123456';
const flush = () => new Promise(resolve => setImmediate(resolve));
const row = port => ({ port, status: 'configured', source_type: 'manual', manual_label: 'demo' });

beforeEach(() => {
  Object.assign(S, { selectedPort: 45000, selectedHostId: 'local', currentData: null,
    hostMaps: {}, hostCatalog: { peers: [] }, route: { name: 'grid' }, meta: {},
    hiddenUnlock: '', pendingAfterUnlock: null, detailShownPort: null });
  detail.innerHTML = '';
  document.activeElement = null;
  window.confirm = () => true;
});

test('drawer buttons send hide, unhide, rename and delete requests', async () => {
  const calls = [];
  globalThis.fetch = async (url, opts = {}) => {
    calls.push({ url, ...opts });
    return { ok: false, status: 500 }; // avoid polling; also exercise the error UI
  };
  for (const [selector, event, hidden] of [
    ['[data-hide-port]', 'click', false], ['[data-unhide-port]', 'click', true],
    ['[data-label-form]', 'submit', false], ['[data-delete-port]', 'click', false],
  ]) {
    renderDetail({ ...row(45000), is_hidden: hidden });
    const control = detail.querySelector(selector);
    assert.ok(control, selector);
    control.dispatchEvent({ type: event, preventDefault() {} });
    await flush();
    assert.ok(detail.querySelector('.detail-error'));
  }
  assert.deepEqual(calls.filter(c => c.method).map(c => [c.method, c.url]), [
    ['POST', '/api/hidden/45000'], ['DELETE', '/api/hidden/45000'],
    ['PATCH', '/api/manual-ports/45000'], ['DELETE', '/api/manual-ports/45000'],
  ]);
});

test('hidden write denial opens unlock dialog with a retry', async () => {
  S.meta.hidden_unlock_required = true;
  globalThis.fetch = async () => ({ ok: false, status: 403 });
  await window._portLightHide(45000);
  assert.equal(typeof S.pendingAfterUnlock, 'function');
});

test('peer without data never reuses the local row or exposes mutation controls', async () => {
  S.currentData = { ports: [row(45000)] };
  S.selectedHostId = PEER;
  assert.equal(portFromList(45000, PEER), null);
  globalThis.fetch = async () => ({ ok: false, status: 404 });
  showPortDetail(45000);
  await flush();
  assert.match(detail.innerHTML, /detail.notFound/);
  assert.equal(detail.querySelector('[data-hide-port]'), null);
  assert.equal(detail.querySelector('[data-delete-port]'), null);
});

test('same port on another host fetches fresh detail', async () => {
  const calls = [];
  globalThis.fetch = async url => {
    calls.push(url);
    return { ok: true, json: async () => url.includes('/history') ? { events: [] } : row(45000) };
  };
  showPortDetail(45000);
  await flush();
  S.selectedHostId = PEER;
  showPortDetail(45000);
  await flush();
  assert.ok(calls.includes('/api/hosts/' + PEER + '/ports/45000?include_hidden=true'));
});

test('history uses the selected host and ignores responses for a previous drawer', async () => {
  const pending = [];
  globalThis.fetch = url => new Promise(resolve => pending.push({ url, resolve }));
  renderDetail(row(45000));
  S.selectedHostId = PEER;
  renderDetail(row(45000));
  assert.equal(pending[1].url, '/api/hosts/' + PEER + '/ports/45000/history?hours=24');
  const body = text => ({ ok: true, json: async () => ({ events: [{ ts: 1, state: 'used', holders: [text] }] }) });
  pending[1].resolve(body('peer-holder'));
  await flush();
  const history = detail.querySelector('#detail-history');
  assert.match(history.innerHTML, /peer-holder/);
  pending[0].resolve(body('local-holder'));
  await flush();
  assert.doesNotMatch(history.innerHTML, /local-holder/);
});

test('owned reservations do not offer manual overwrite or deletion', () => {
  globalThis.fetch = async () => ({ ok: false });
  renderDetail({ ...row(45000), is_reservation: true });
  assert.equal(detail.querySelector('[data-label-form]'), null);
  assert.equal(detail.querySelector('[data-delete-port]'), null);
  assert.match(detail.innerHTML, /detail.reservationHint/);
});

test('unavailable occupancy never renders a free port or mutation controls', async () => {
  globalThis.fetch = async () => ({ ok: false, status: 503 });
  showPortDetail(45000);
  await flush();
  assert.match(detail.innerHTML, /scanner.snapshotUnavailable/);
  assert.doesNotMatch(detail.innerHTML, /status.free/);
  assert.equal(detail.querySelector('[data-hide-port]'), null);
});

test('unlockHidden validates against local even when a remote host is focused and refreshes the fleet', async () => {
  sessionStorage.removeItem('port-light-hidden-unlock');
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [{ id: PEER, name: 'Peer Box' }],
  };
  S.focusHostId = PEER;
  S.showHidden = false;
  S.hiddenUnlock = '';

  const pwdInput = document.getElementById('unhide-password');
  pwdInput.value = 'bogus-password';
  const bogusCalls = [];
  globalThis.fetch = async url => {
    bogusCalls.push(String(url));
    // Even if the peer were unlocked, local rejects the password.
    const locked = String(url).includes('/api/hosts/local/');
    return new Response(JSON.stringify({ ports: [], summary: { hidden_locked: locked } }));
  };
  await unlockHidden();
  assert.ok(bogusCalls[0].startsWith('/api/hosts/local/ports?'), 'must probe local, not focused peer');
  assert.equal(sessionStorage.getItem('port-light-hidden-unlock'), null);
  assert.equal(S.hiddenUnlock, '');
  assert.equal(S.showHidden, false);

  pwdInput.value = 'valid-local-secret';
  const okCalls = [];
  globalThis.fetch = async (url, opts = {}) => {
    okCalls.push({ url: String(url), unlock: opts.headers?.['X-Hidden-Unlock'] });
    if (String(url).includes('/api/hosts/' + PEER + '/ports')) {
      return new Response(JSON.stringify({
        ports: [{ port: 9443, status: 'used', is_hidden: true, process: 'vault' }],
        summary: { hidden_locked: false, scan_complete: true, used: 1, configured: 0, free: 99, hidden: 1 },
      }));
    }
    return new Response(JSON.stringify({
      ports: [{ port: 8443, status: 'used', is_hidden: true, process: 'admin' }],
      summary: { hidden_locked: false, scan_complete: true, used: 1, configured: 0, free: 99, hidden: 1 },
    }));
  };
  await unlockHidden();
  assert.equal(sessionStorage.getItem('port-light-hidden-unlock'), 'valid-local-secret');
  assert.equal(S.showHidden, true);
  assert.ok(okCalls.some(c => c.url.includes('/api/hosts/' + PEER + '/ports') && c.unlock === 'valid-local-secret'));
  assert.equal(S.hostMaps[PEER]?.data?.ports?.[0]?.port, 9443);
});

test('detail drawer renders other machines from loaded hostMaps with zero extra network requests', async () => {
  const PEER_FREE = '112233445566';
  const PEER_UNLOADED = '665544332211';
  const PEER_STALE = '998877665544';
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [
      { id: PEER, name: 'Apps <Node>' },
      { id: PEER_FREE, name: 'Backup NAS' },
      { id: PEER_STALE, name: 'Edge Box' },
      { id: PEER_UNLOADED, name: 'Offline Node' },
    ],
  };
  S.hostMaps = {
    local: { data: { ports: [row(45000)], summary: { scan_complete: true } } },
    [PEER]: { data: { ports: [{ port: 45000, status: 'used', process: ' caddy <edge> ' }], summary: { scan_complete: true } } },
    [PEER_FREE]: { data: { ports: [], summary: { scan_complete: true, stale: false } } },
    [PEER_STALE]: { data: { ports: [], summary: { scan_complete: true, stale: true } } },
  };
  const calls = [];
  globalThis.fetch = async url => {
    calls.push(String(url));
    return { ok: false, status: 404 };
  };
  renderDetail(row(45000));
  await flush();

  // Only the local port history endpoint is fetched; zero requests go to peers.
  assert.deepEqual(calls, ['/api/hosts/local/ports/45000/history?hours=24']);
  const section = detail.querySelector('[data-other-machines]');
  assert.ok(section, 'renders otherMachines section');
  assert.match(detail.innerHTML, /detail\.otherMachines/);
  assert.doesNotMatch(detail.innerHTML, /<Node>|<edge>/, 'escapes peer and holder names');
  assert.match(detail.innerHTML, /Apps &lt;Node&gt;/);
  assert.match(detail.innerHTML, /caddy &lt;edge&gt;/);

  const peerLinks = section.querySelectorAll('.detail-other-machine');
  assert.equal(peerLinks.length, 3, 'lists only other machines with loaded data');
  assert.equal(peerLinks[0].getAttribute('href'), '#/h/' + PEER + '/port/45000');
  assert.ok(peerLinks[0].querySelector('.tag.used'));
  assert.ok(peerLinks[1].querySelector('.tag.free'));
  assert.ok(peerLinks[2].querySelector('.tag.unknown'));
});

test('renderDetail escapes peer numeric fields and allowlists status classes', () => {
  globalThis.fetch = async () => ({ ok: false });
  renderDetail({
    port: '<img src=x onerror=alert(1)>',
    status: 'used" onclick="alert(1)',
    pid: '<svg onload=alert(1)>',
    source_type: 'docker',
    containers: [{
      name: 'web',
      status: 'running" onmouseover="alert(1)',
      image: 'nginx',
      container_port: '<script>1</script>',
    }, {
      name: 'proto',
      status: 'constructor',
      image: 'busybox',
    }],
    compose_configs: [{
      project_name: 'proj',
      service_name: 'svc',
      compose_file: 'compose.yaml',
      container_port: '<iframe src=x>',
    }],
  });
  assert.doesNotMatch(detail.innerHTML, /<(?:img|svg|script|iframe)\b|"[^"]*\s+on(?:click|mouseover)=/i);
  assert.doesNotMatch(detail.innerHTML, /onclick=|onmouseover=/i);
  assert.match(detail.innerHTML, /&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.match(detail.innerHTML, /&lt;svg onload=alert\(1\)&gt;/);
  assert.match(detail.innerHTML, /&lt;script&gt;1&lt;\/script&gt;/);
  assert.match(detail.innerHTML, /&lt;iframe src=x&gt;/);
  assert.ok(detail.querySelector('.tag.unknown'), 'unknown status maps to allowlisted unknown class');
  assert.equal(detail.querySelectorAll('.tag.exited').length, 2, 'invalid/prototype container statuses map to exited');
});

test('port history resolves status.* keys from en.json instead of raw summary.* keys', async () => {
  const prevI18n = window.PortLightI18n;
  const english = JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8'));
  window.PortLightI18n = {
    locale: () => 'en',
    t(key, vars = {}) {
      const raw = key.split('.').reduce((acc, part) => acc?.[part], english);
      const text = typeof raw === 'string' ? raw : key;
      return text.replace(/\{(\w+)\}/g, (_, name) => String(vars[name] ?? '{' + name + '}'));
    },
  };
  try {
    globalThis.fetch = async () => ({
      ok: true,
      json: async () => ({
        events: [
          { ts: 1700000000, state: 'used', holders: ['nginx'] },
          { ts: 1700000060, state: 'configured', holders: ['app'] },
          { ts: 1700000120, state: 'free', holders: [] },
        ],
      }),
    });
    renderDetail(row(45000));
    await flush();
    const history = detail.querySelector('#detail-history');
    assert.match(history.innerHTML, />in use</);
    assert.match(history.innerHTML, />configured</);
    assert.match(history.innerHTML, />free</);
    assert.doesNotMatch(history.innerHTML, /summary\.|status\./);
  } finally {
    window.PortLightI18n = prevI18n;
  }
});

test('otherMachines shows peer error state instead of stale cached occupancy or free', async () => {
  const PEER_DOWN = '112233445566';
  const PEER_AUTH = '665544332211';
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [
      { id: PEER_DOWN, name: 'Down Box' },
      { id: PEER_AUTH, name: 'Auth Box' },
    ],
  };
  S.hostMaps = {
    local: { data: { ports: [row(45000)], summary: { scan_complete: true } } },
    [PEER_DOWN]: {
      data: { ports: [{ port: 45000, status: 'used', process: 'stale-daemon' }], summary: { scan_complete: true } },
      error: 'down',
    },
    [PEER_AUTH]: { error: 'auth' },
  };
  globalThis.fetch = async () => ({ ok: false, status: 404 });
  renderDetail(row(45000));
  await flush();
  const downLink = detail.querySelector('[data-other-host="' + PEER_DOWN + '"]');
  const authLink = detail.querySelector('[data-other-host="' + PEER_AUTH + '"]');
  assert.ok(downLink);
  assert.ok(authLink);
  assert.equal(downLink.getAttribute('data-other-error'), 'down');
  assert.equal(authLink.getAttribute('data-other-error'), 'auth');
  assert.doesNotMatch(detail.innerHTML, /stale-daemon/);
  assert.match(detail.innerHTML, new RegExp('data-other-host="' + PEER_DOWN + '"[^>]*>[\\s\\S]*?hosts\\.unreachable[\\s\\S]*?<\\/a>'));
  assert.match(detail.innerHTML, new RegExp('data-other-host="' + PEER_AUTH + '"[^>]*>[\\s\\S]*?hosts\\.authFailed[\\s\\S]*?<\\/a>'));
  assert.ok(downLink.querySelector('.tag.unknown'));
  assert.ok(authLink.querySelector('.tag.unknown'));
  assert.equal(downLink.querySelector('.tag.used'), null);
  assert.equal(downLink.querySelector('.tag.free'), null);
});

test('syncOpenDetail avoids refetching an already-loaded free port while updating peer changes', async () => {
  S.route = { name: 'port', port: 45000, hostId: 'local' };
  S.selectedPort = 45000;
  S.selectedHostId = 'local';
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [{ id: PEER, name: 'Peer Box' }],
  };
  S.hostMaps = {
    local: { data: { ports: [], summary: { scan_complete: true, stale: false, hidden_locked: false } } },
  };
  const calls = [];
  globalThis.fetch = async url => {
    calls.push(String(url));
    if (String(url).includes('/history')) return { ok: true, json: async () => ({ events: [] }) };
    return { ok: true, json: async () => ({ port: 45000, status: 'free', source_type: 'unknown' }) };
  };
  showPortDetail(45000);
  await flush();
  assert.equal(calls.filter(u => !u.includes('/history')).length, 1);
  assert.match(detail.innerHTML, /status\.free/);

  syncOpenDetail();
  syncOpenDetail();
  await flush();
  assert.equal(calls.filter(u => !u.includes('/history')).length, 1, 'must not refetch free port on repeated renders');
  assert.doesNotMatch(detail.innerHTML, /detail\.loading/);

  S.hostMaps[PEER] = {
    data: { ports: [{ port: 45000, status: 'used', process: 'peer-api' }], summary: { scan_complete: true } },
  };
  syncOpenDetail();
  await flush();
  assert.equal(calls.filter(u => !u.includes('/history')).length, 1, 'peer update refreshes drawer without refetching port');
  assert.match(detail.innerHTML, /peer-api/);
});

test('renderDetail distinguishes intra-project conflicts and renders rule_violations', () => {
  globalThis.fetch = async () => ({ ok: false });
  renderDetail({
    port: 8080,
    status: 'configured',
    source_type: 'docker',
    conflict: true,
    compose_configs: [
      { project_dir: 'apps/stack', project_name: 'stack', service_name: 'web', compose_file: 'compose.yaml' },
      { project_dir: 'apps/stack', project_name: 'stack', service_name: 'api', compose_file: 'compose.yaml' },
    ],
    rule_violations: [
      { rule: 'apps<1>', project: 'stack', service: 'web', start: 30000, end: 30999 },
    ],
  });
  const conflictBox = detail.querySelector('[data-compose-conflict]');
  assert.ok(conflictBox);
  assert.match(detail.innerHTML, /data-compose-conflict[^>]*>[\s\S]*?detail\.conflictServicesHint/);
  assert.doesNotMatch(detail.innerHTML, /detail\.conflictHint/);
  const ruleBox = detail.querySelector('[data-rule-violation]');
  assert.ok(ruleBox);
  assert.match(detail.innerHTML, /data-rule-violation[^>]*>[\s\S]*?manage\.outsideRule/);
  assert.match(detail.innerHTML, /stack \/ web/);
  assert.match(detail.innerHTML, /apps&lt;1&gt;/);
  assert.match(detail.innerHTML, /30000–30999/);

  renderDetail({
    port: 8080,
    status: 'configured',
    source_type: 'docker',
    conflict: true,
    compose_configs: [
      { project_dir: 'apps/a', project_name: 'a', service_name: 'web', compose_file: 'a/compose.yaml' },
      { project_dir: 'apps/b', project_name: 'b', service_name: 'web', compose_file: 'b/compose.yaml' },
    ],
  });
  assert.ok(detail.querySelector('[data-compose-conflict]'));
  assert.match(detail.innerHTML, /data-compose-conflict[^>]*>[\s\S]*?detail\.conflictHint/);
});

test('locked and unlocked 404 responses render unknown/locked status instead of free or unhide', async () => {
  S.currentData = { ports: [], summary: { scan_complete: true, stale: false, hidden_locked: true } };
  globalThis.fetch = async () => ({ ok: false, status: 404 });
  showPortDetail(45000);
  await flush();
  assert.ok(detail.querySelector('.tag.unknown'));
  assert.equal(detail.querySelector('.tag.free'), null);
  assert.match(detail.innerHTML, /legend\.locked/);
  assert.doesNotMatch(detail.innerHTML, /status\.free/);
  assert.match(detail.innerHTML, /detail\.hiddenLocked/);
  assert.equal(detail.querySelector('[data-unhide-port]'), null);
  assert.equal(detail.querySelector('[data-hide-port]'), null);

  S.currentData = { ports: [], summary: { scan_complete: true, stale: false, hidden_locked: false } };
  S.selectedPort = 45001;
  showPortDetail(45001);
  await flush();
  assert.ok(detail.querySelector('.tag.unknown'));
  assert.equal(detail.querySelector('.tag.free'), null);
  assert.match(detail.innerHTML, /status\.unknown/);
  assert.doesNotMatch(detail.innerHTML, /status\.free/);
  assert.match(detail.innerHTML, /detail\.notFound/);
  assert.equal(detail.querySelector('[data-unhide-port]'), null);
  assert.equal(detail.querySelector('[data-hide-port]'), null);
});

test('port history ignores mismatched port payloads and prototype state keys', async () => {
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ port: 9999, events: [{ ts: 1700000000, state: 'used', holders: ['wrong'] }] }),
  });
  renderDetail(row(45000));
  await flush();
  const wrongHistory = detail.querySelector('#detail-history');
  assert.equal(wrongHistory.hasAttribute('hidden'), true);
  assert.equal(wrongHistory.innerHTML, '');

  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ port: 45000, events: [{ ts: 1700000000, state: 'constructor', holders: ['app'] }] }),
  });
  renderDetail(row(45000));
  await flush();
  const protoHistory = detail.querySelector('#detail-history');
  assert.equal(protoHistory.hidden, false);
  assert.match(protoHistory.innerHTML, /constructor/);
  assert.doesNotMatch(protoHistory.innerHTML, /function Object/);
});

test('syncOpenDetail is a no-op on polls where the inspected port did not change', async () => {
  S.route = { name: 'port', port: 45000, hostId: 'local' };
  S.selectedPort = 45000;
  S.selectedHostId = 'local';
  S.currentData = {
    ports: [row(45000)],
    summary: { scan_complete: true, stale: false, hidden_locked: false },
  };
  let historyCalls = 0;
  globalThis.fetch = async url => {
    if (String(url).includes('/history')) {
      historyCalls += 1;
      return { ok: true, json: async () => ({ port: 45000, events: [{ ts: 1700000000, state: 'used', holders: ['app'] }] }) };
    }
    return { ok: false, status: 404 };
  };
  showPortDetail(45000);
  await flush();
  assert.equal(historyCalls, 1);
  const headingBefore = detail.querySelector('h2');
  const historyBefore = detail.querySelector('#detail-history');
  assert.ok(headingBefore);
  assert.equal(historyBefore.hidden, false);

  // Another port appears on poll while port 45000 itself is unchanged.
  S.currentData = {
    ports: [row(45000), row(45001)],
    summary: { scan_complete: true, stale: false, hidden_locked: false },
  };
  syncOpenDetail();
  await flush();
  assert.equal(detail.querySelector('h2'), headingBefore, 'detail DOM must not be rebuilt on no-op poll');
  assert.equal(historyCalls, 1, 'history must not be re-fetched on no-op poll');

  // When port 45000 updates, previous history stays visible while fresh history loads in background.
  let resolveFreshHistory;
  globalThis.fetch = url => {
    if (String(url).includes('/history')) {
      historyCalls += 1;
      return new Promise(resolve => { resolveFreshHistory = resolve; });
    }
    return Promise.resolve({ ok: false, status: 404 });
  };
  S.currentData = {
    ports: [{ ...row(45000), manual_label: 'renamed-demo' }],
    summary: { scan_complete: true, stale: false, hidden_locked: false },
  };
  syncOpenDetail();
  const pendingHistory = detail.querySelector('#detail-history');
  assert.ok(pendingHistory);
  assert.equal(pendingHistory.hasAttribute('hidden'), false, 'history stays visible while refreshing same port');
  assert.match(pendingHistory.innerHTML, /app/);
  assert.match(detail.innerHTML, /renamed-demo/);

  resolveFreshHistory({
    ok: true,
    json: async () => ({ port: 45000, events: [{ ts: 1700000060, state: 'configured', holders: ['new-holder'] }] }),
  });
  await flush();
  assert.match(detail.querySelector('#detail-history').innerHTML, /new-holder/);
  assert.equal(historyCalls, 2);
});

test('renderDetail keeps desktop focus on .port-cell and #search, but focuses closeBtn in mobile modal', () => {
  const prevMatchMedia = window.matchMedia;
  const panel = document.getElementById('detail-panel');
  const prevContains = panel.classList.contains;
  try {
    globalThis.fetch = async () => ({ ok: false });
    panel.classList.contains = cls => cls === 'hidden';

    // Desktop with focused .port-cell: preserve focus for arrow-key grid browsing.
    window.matchMedia = () => ({ matches: false });
    const cell = document.createElement('button');
    cell.setAttribute('class', 'port-cell used');
    cell.focus();
    renderDetail(row(45000));
    assert.equal(document.activeElement, cell, 'desktop focus stays on .port-cell');

    // Desktop with focused #search: preserve focus on #search.
    const search = document.createElement('input');
    search.setAttribute('id', 'search');
    search.focus();
    renderDetail(row(45000));
    assert.equal(document.activeElement, search, 'desktop focus stays on #search');

    // Desktop with no external grid/search focus: focus closeBtn.
    document.activeElement = null;
    renderDetail(row(45000));
    assert.equal(document.activeElement, detail.querySelector('[data-close-detail]'));

    // Mobile modal overlay (<= 900px): always focus closeBtn even if .port-cell had focus.
    window.matchMedia = q => ({ matches: q.includes('900px') });
    cell.focus();
    renderDetail(row(45000));
    assert.equal(document.activeElement, detail.querySelector('[data-close-detail]'));
  } finally {
    window.matchMedia = prevMatchMedia;
    panel.classList.contains = prevContains;
  }
});

test('renderDetail omits empty action-row when no port UI links are configured', () => {
  globalThis.fetch = async () => ({ ok: false });
  S.meta = { ui_links: [] };
  S.selectedHostId = 'local';
  renderDetail(row(45000));
  const localRows = detail.querySelectorAll('.action-row');
  assert.equal(localRows.length, 1, 'only the Hide/Delete action row renders on local');
  assert.ok(localRows[0].querySelector('[data-hide-port]'));

  S.selectedHostId = PEER;
  renderDetail(row(45000));
  assert.equal(detail.querySelectorAll('.action-row').length, 0, 'no empty action-row on remote peer');
});

test('multi-host slow-local / fast-peer switch isolates host rows, summary, and dirty-tracked label drafts', async () => {
  const peerData = {
    ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'REMOTE-ONLY' }],
    summary: { scan_complete: true, used: 0, configured: 1, free: 99 },
  };
  const localData = {
    ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'LOCAL-ONLY' }],
    summary: { scan_complete: true, used: 0, configured: 1, free: 99 },
  };
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [{ id: PEER, name: 'Peer 1' }],
  };
  S.hostMaps = { [PEER]: { data: peerData } };
  S.focusHostId = PEER;
  S.selectedHostId = PEER;
  S.selectedPort = 8080;
  S.route = { name: 'port', port: 8080, hostId: PEER };

  const pendingFetches = [];
  globalThis.fetch = url => new Promise(resolve => { pendingFetches.push({ url: String(url), resolve }); });

  // 1. Peer finishes first and user opens peer1:8080.
  render();
  syncOpenDetail();
  assert.equal(S.currentData, peerData);
  assert.match(detail.innerHTML, /REMOTE-ONLY/);
  assert.equal(detail.querySelector('[data-label-form]'), null);
  assert.equal(detail.querySelector('[data-hide-port]'), null);
  assert.equal(detail.querySelector('[data-delete-port]'), null);

  // 2. User returns to unloaded local and opens port 8080 (e.g. via #search Enter) before local finishes loading.
  S.focusHostId = 'local';
  S.selectedHostId = 'local';
  S.selectedPort = 8080;
  S.route = { name: 'port', port: 8080, hostId: 'local' };
  render();
  assert.equal(S.currentData, null, 'unloaded local must clear S.currentData instead of reusing peer data');
  assert.equal(portFromList(8080, 'local'), null, 'portFromList(8080, local) must not fall back to peer S.currentData');
  const summaryEl = document.getElementById('summary');
  assert.doesNotMatch(summaryEl.innerHTML, />99</, 'summary must not paint previous peer counts under unloaded local');

  showPortDetail(8080, portFromList(8080, 'local'));
  assert.match(detail.innerHTML, /detail\.loading/, 'unloaded local port shows pending loading state');
  assert.doesNotMatch(detail.innerHTML, /REMOTE-ONLY/, 'peer manual label must never bleed into local drawer');
  assert.equal(detail.querySelector('[data-label-form]'), null, 'pending local drawer exposes no label editor');
  assert.equal(detail.querySelector('[data-hide-port]'), null, 'pending local drawer exposes no hide button');
  assert.equal(detail.querySelector('[data-delete-port]'), null, 'pending local drawer exposes no delete button');
  assert.ok(
    pendingFetches.some(f => f.url === '/api/hosts/local/ports/8080?include_hidden=true'),
    'fetches strictly from local host endpoint',
  );

  // 3. Local occupancy finally arrives -> drawer renders LOCAL-ONLY across title, manual box, and input value.
  S.hostMaps.local = { data: localData };
  render();
  syncOpenDetail();
  assert.equal(S.currentData, localData);
  assert.match(detail.innerHTML, /class="detail-sub">LOCAL-ONLY</);
  assert.match(detail.innerHTML, /<div class="info-box"><span class="info-name">detail\.manual<\/span> — LOCAL-ONLY<\/div>/);
  assert.match(detail.innerHTML, /data-other-host="abcdef123456"[^>]*>[\s\S]*?REMOTE-ONLY/);
  const form = detail.querySelector('[data-label-form]');
  assert.ok(form);
  assert.equal(form.getAttribute('data-label-host'), 'local');
  assert.equal(form.getAttribute('data-label-form'), '8080');
  const input = detail.querySelector('[data-label-input]');
  assert.ok(input);
  assert.equal(input.value, 'LOCAL-ONLY');
  assert.equal(input.getAttribute('data-dirty'), null);

  // 4. Server-side rename (without local user input) updates input.value instead of reverting to old value.
  S.hostMaps.local = {
    data: {
      ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'SERVER-UPDATED' }],
      summary: localData.summary,
    },
  };
  syncOpenDetail();
  const afterServerRename = detail.querySelector('[data-label-input]');
  assert.equal(afterServerRename.value, 'SERVER-UPDATED');
  assert.equal(afterServerRename.getAttribute('data-dirty'), null);

  // 5. Genuine user typing sets data-dirty and survives multiple background polls on local:8080.
  afterServerRename.focus();
  afterServerRename.value = 'MY-DRAFT';
  afterServerRename.dispatchEvent({ type: 'input' });
  assert.equal(afterServerRename.getAttribute('data-dirty'), 'true');

  S.hostMaps.local = {
    data: {
      ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'SERVER-UPDATED', process: 'poll-1' }],
      summary: localData.summary,
    },
  };
  syncOpenDetail();
  const afterPoll1 = detail.querySelector('[data-label-input]');
  assert.equal(afterPoll1.value, 'MY-DRAFT', 'first background poll preserves genuine user draft');
  assert.equal(afterPoll1.getAttribute('data-dirty'), 'true', 'data-dirty persists across re-render');

  S.hostMaps.local = {
    data: {
      ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'SERVER-UPDATED', process: 'poll-2' }],
      summary: localData.summary,
    },
  };
  syncOpenDetail();
  const afterPoll2 = detail.querySelector('[data-label-input]');
  assert.equal(afterPoll2.value, 'MY-DRAFT', 'second background poll still preserves genuine user draft');
  assert.equal(afterPoll2.getAttribute('data-dirty'), 'true');

  // 6. Successful save clears data-dirty so later server updates flow into the input again.
  let tickCalls = 0;
  configureDetail({ refresh: () => { tickCalls += 1; }, loadPorts: null });
  globalThis.fetch = async (url, opts = {}) => {
    if (opts.method === 'PATCH') return { ok: true, status: 200 };
    return { ok: false, status: 404 };
  };
  const submitForm = detail.querySelector('[data-label-form]');
  submitForm.dispatchEvent({ type: 'submit', preventDefault() {} });
  await flush();
  assert.equal(tickCalls, 1);
  assert.equal(detail.querySelector('[data-label-input]').getAttribute('data-dirty'), null);

  S.hostMaps.local = {
    data: {
      ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'AFTER-SAVE' }],
      summary: localData.summary,
    },
  };
  syncOpenDetail();
  assert.equal(detail.querySelector('[data-label-input]').value, 'AFTER-SAVE');
  configureDetail({ refresh: undefined, loadPorts: undefined });
});

test('unlockHidden never assigns local data to S.currentData when focused peer fails to load', async () => {
  sessionStorage.removeItem('port-light-hidden-unlock');
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [{ id: PEER, name: 'Peer Box' }],
  };
  S.focusHostId = PEER;
  S.currentData = null;
  S.showHidden = false;
  S.hiddenUnlock = '';

  const pwdInput = document.getElementById('unhide-password');
  pwdInput.value = 'valid-local-secret';
  globalThis.fetch = async url => {
    if (String(url).includes('/api/hosts/' + PEER + '/ports')) {
      return { ok: false, status: 502 };
    }
    return new Response(JSON.stringify({
      ports: [{ port: 8443, status: 'used', is_hidden: true, process: 'local-admin' }],
      summary: { hidden_locked: false, scan_complete: true, used: 1, configured: 0, free: 99, hidden: 1 },
    }));
  };
  await unlockHidden();
  assert.equal(S.hostMaps.local?.data?.ports?.[0]?.port, 8443);
  assert.equal(S.currentData, null, 'S.currentData must stay null when focused peer has no data');
});

test('delayed port detail response cannot overwrite list-rendered row or dirty label draft', async () => {
  const localData = {
    ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'LOCAL-ONLY' }],
    summary: { scan_complete: true, used: 0, configured: 1, free: 99 },
  };
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [{ id: PEER, name: 'Peer 1' }],
  };
  S.hostMaps = {};
  S.focusHostId = 'local';
  S.selectedHostId = 'local';
  S.selectedPort = 8080;
  S.route = { name: 'port', port: 8080, hostId: 'local' };

  let resolveDelayedPort;
  globalThis.fetch = url => {
    if (String(url).includes('/history')) {
      return Promise.resolve({ ok: true, json: async () => ({ events: [] }) });
    }
    return new Promise(resolve => { resolveDelayedPort = resolve; });
  };

  // 1. Open unloaded local:8080 -> fires single-port request.
  showPortDetail(8080);
  assert.equal(typeof resolveDelayedPort, 'function');

  // 2. Local list snapshot arrives and renders LOCAL-ONLY; user edits the label draft.
  S.hostMaps.local = { data: localData };
  syncOpenDetail();
  const input = detail.querySelector('[data-label-input]');
  assert.ok(input);
  assert.equal(input.value, 'LOCAL-ONLY');
  input.value = 'MY-DRAFT';
  input.dispatchEvent({ type: 'input' });

  // 3. Earlier in-flight single-port response resolves late with an older free stub -> must be ignored!
  resolveDelayedPort({
    ok: true,
    status: 200,
    json: async () => ({ port: 8080, status: 'free', source_type: 'unknown' }),
  });
  await flush();

  const stillInput = detail.querySelector('[data-label-input]');
  assert.ok(stillInput, 'late free response must not wipe out the label editor');
  assert.equal(stillInput.value, 'MY-DRAFT', 'late free response must not wipe out the user draft');
  assert.match(detail.innerHTML, /LOCAL-ONLY/);
  assert.doesNotMatch(detail.innerHTML, /status\.free/);
});

test('deleting last peer cleans peer state when local is failing and unifies single-host snapshot when local responds', async () => {
  const { savePeersPage } = await import('../js/settings.js?v=' + version);
  const { dataForHost } = await import('../js/hosts.js?v=' + version);
  const { fetchHostOccupancy } = await import('../js/api.js?v=' + version);
  const gridEl = document.getElementById('grid');

  // Scenario A: local is failing while peer1:8080 is open; user deletes peer1 in Settings.
  S.hostCatalog = {
    local: { id: 'local', name: 'Hub', local: true },
    peers: [{ id: PEER, name: 'Peer 1', url: 'http://10.0.0.2:2100' }],
    readonly: false,
    max_peers: 32,
  };
  globalThis.fetch = async url => {
    if (String(url).includes('/api/hosts/' + PEER + '/ports')) {
      return new Response(JSON.stringify({
        ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'REMOTE-ONLY' }],
        summary: { scan_complete: true, used: 0, configured: 1, free: 99 },
      }));
    }
    if (String(url) === '/api/hosts') {
      return new Response(JSON.stringify({
        local: { id: 'local', name: 'Hub', local: true },
        peers: [],
        readonly: false,
        max_peers: 32,
      }));
    }
    return { ok: false, status: 500 };
  };

  const peerRes = await fetchHostOccupancy(PEER);
  assert.equal(peerRes.ok, true);
  S.hostMaps = { local: { error: 'down' }, [PEER]: { data: peerRes.data, error: '' } };
  S.hostRetrying = { [PEER]: true };
  S.lockedHitCache = { [PEER + ':8080']: 'free', 'local:8080': 'free' };
  S.lockedHitInflight = { [PEER + ':8080']: true };
  S.focusHostId = PEER;
  S.selectedHostId = PEER;
  S.selectedPort = 8080;
  S.route = { name: 'port', port: 8080, hostId: PEER };
  render();
  syncOpenDetail();
  assert.equal(S.currentData, peerRes.data);

  // Delete last peer via Settings -> savePeersPage.
  S.peersDirty = true;
  S.peersDraft = [];
  assert.equal(await savePeersPage(), true);
  assert.equal(S.hostMaps[PEER], undefined, 'removed peer entry must be pruned from hostMaps');
  assert.equal(S.hostRetrying[PEER], undefined, 'removed peer entry must be pruned from hostRetrying');
  assert.equal(S.lockedHitCache[PEER + ':8080'], undefined, 'removed peer entry must be pruned from lockedHitCache');
  assert.equal(S.lockedHitInflight[PEER + ':8080'], undefined, 'removed peer entry must be pruned from lockedHitInflight');
  assert.equal(S.focusHostId, 'local');
  assert.equal(S.selectedHostId, 'local');
  assert.equal(S.selectedPort, null);
  assert.equal(S.currentData, null, 'S.currentData must not retain deleted peer snapshot when local has no data');
  assert.equal(dataForHost('local'), null);
  assert.equal(portFromList(8080, 'local'), null);

  // Returning to single-host grid while local is still failing must clear grid and never show REMOTE-ONLY.
  gridEl.innerHTML = '<button class="port-cell">STALE-DOM</button>';
  render();
  assert.doesNotMatch(gridEl.innerHTML, /STALE-DOM|REMOTE-ONLY/);
  assert.match(gridEl.innerHTML, /hosts\.unreachable/);

  // Provenance write gate: even if a peer-stamped row reaches renderDetail on local, no write controls render.
  const patchCalls = [];
  globalThis.fetch = async (url, opts = {}) => {
    patchCalls.push({ url: String(url), method: opts.method || 'GET' });
    return { ok: false, status: 500 };
  };
  S.selectedHostId = 'local';
  S.selectedPort = 8080;
  renderDetail(peerRes.data.ports[0]);
  assert.equal(detail.querySelector('[data-label-form]'), null, 'peer-stamped row must not expose label form on local');
  assert.equal(detail.querySelector('[data-hide-port]'), null, 'peer-stamped row must not expose hide button on local');
  assert.equal(detail.querySelector('[data-unhide-port]'), null, 'peer-stamped row must not expose unhide button on local');
  assert.equal(detail.querySelector('[data-delete-port]'), null, 'peer-stamped row must not expose delete button on local');

  // Even if showPortDetail receives a peer-stamped fallback on local, it rejects it to pending loading.
  showPortDetail(8080, peerRes.data.ports[0]);
  assert.match(detail.innerHTML, /detail\.loading/);
  assert.doesNotMatch(detail.innerHTML, /REMOTE-ONLY/);
  assert.equal(detail.querySelector('[data-label-form]'), null);

  // Scenario B: multi-host local had LOCAL-ONLY; after deleting last peer, single-host refresh gets FRESH-LOCAL.
  const oldLocal = {
    ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'LOCAL-ONLY' }],
    summary: { scan_complete: true, used: 0, configured: 1, free: 99 },
  };
  const freshLocal = {
    ports: [{ port: 8080, status: 'configured', source_type: 'manual', manual_label: 'FRESH-LOCAL' }],
    summary: { scan_complete: true, used: 0, configured: 1, free: 99 },
  };
  S.hostMaps = { local: { data: oldLocal, error: '' } };
  S.currentData = freshLocal;
  assert.equal(dataForHost('local'), freshLocal, 'single-host dataForHost must prefer fresher S.currentData over stale hostMaps.local');
  assert.equal(portFromList(8080, 'local')?.manual_label, 'FRESH-LOCAL');
  render();
  assert.match(gridEl.innerHTML, /FRESH-LOCAL/);
  showPortDetail(8080, portFromList(8080, 'local'));
  assert.match(detail.innerHTML, /FRESH-LOCAL/);
  assert.doesNotMatch(detail.innerHTML, /LOCAL-ONLY/);
  assert.equal(patchCalls.filter(c => c.method === 'PATCH').length, 0);
});
