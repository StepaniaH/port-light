import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import './helpers/env.mjs';

const version = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8').match(/\?v=(\d+)/)[1];
const { S } = await import('../js/state.js?v=' + version);
const { bindAddressView, buildSearchContext, matchesFilter, renderGrid, renderHostBoards, renderHostSwitcher, renderSummary, renderScanners, sizeHostBoards, snapshotGridFocus } = await import('../js/grid.js?v=' + version);

test('machine descriptions are optional escaped text below each title', () => {
  const previous = { settings: S.settings, hostCatalog: S.hostCatalog, hostMaps: S.hostMaps, focusHostId: S.focusHostId };
  const boards = document.getElementById('host-boards');
  try {
    S.settings = { ...S.settings, host_layout: 'waterfall' };
    S.hostMaps = {};
    S.focusHostId = 'local';
    S.hostCatalog = {
      local: { id: 'local', name: 'Hub', local: true, description: '' },
      peers: [{ id: 'peer0001', name: 'NAS', description: '<script>demo</script> · 100.64.0.12' }],
    };
    renderHostBoards();
    assert.equal(boards.querySelectorAll('.host-board').length, 2);
    assert.equal(boards.querySelectorAll('.host-board-description').length, 1);
    assert.match(boards.innerHTML, /&lt;script&gt;demo&lt;\/script&gt;/);
    assert.doesNotMatch(boards.innerHTML, /<script>/);
    S.settings.host_layout = 'tabs';
    S.focusHostId = 'peer0001';
    renderHostBoards();
    assert.equal(boards.querySelectorAll('.host-board').length, 1);
    assert.equal(boards.querySelector('.host-board').getAttribute('data-host'), 'peer0001');
    assert.equal(boards.querySelectorAll('.host-board-description').length, 1);
  } finally {
    Object.assign(S, previous);
    boards.innerHTML = '';
  }
});

test('disabled scanner indicators are neutral, not failure indicators', () => {
  const root = document.createElement('div');
  renderScanners({}, root, { summary: { sources: { listen: 'ok', docker: 'failed', compose: 'disabled' } } });
  assert.equal(root.querySelectorAll('.pill.disabled').length, 1);
  assert.equal(root.querySelectorAll('.pill.bad').length, 1);
});

test('search and summary do not claim free ports from incomplete or stale data', () => {
  for (let port = 41950; port < 42051; port++) S.knownCache[port] = null;
  for (const summary of [{ scan_complete: false }, { scan_complete: true, stale: true }, {}]) {
    const rows = buildSearchContext([], 42000, { summary });
    assert.ok(rows.length > 0);
    assert.ok(rows.every(row => row.status === 'unknown' && row._unavailable));
    renderSummary({ ...summary, used: 0, configured: 0, free: 123 });
    const html = document.getElementById('summary').innerHTML;
    assert.match(html, /scanner.snapshotUnavailable/);
    assert.doesNotMatch(html, /123/);
  }
  const rows = buildSearchContext([], 42000, { summary: { scan_complete: true } });
  assert.ok(rows.every(row => row.status === 'free'));
});

test('bind address view is optional and keeps full addresses out of visual elision', () => {
  const off = bindAddressView(['10.0.0.8'], { enabled: false });
  assert.equal(off.html, '');

  const on = bindAddressView([
    '10.0.0.8', '10.0.0.9', '2001:db8:85a3::8a2e:370:7334',
  ], { enabled: true, showV4: true, showV6: true, density: 'compact' });
  assert.match(on.html, /bind-family">v4/);
  assert.match(on.html, /bind-family">v6/);
  assert.match(on.html, /2001:…:7334/);
  assert.match(on.html, /bind-more">\+1/);
  assert.ok(on.titleParts.some((part) => part.includes('2001:db8:85a3::8a2e:370:7334')));
});

test('bind address view omits wildcard-only families from cards', () => {
  const onlyWildcards = bindAddressView(['0.0.0.0', '::'], { enabled: true });
  assert.equal(onlyWildcards.html, '');
  assert.deepEqual(onlyWildcards.ariaParts, []);

  const mixed = bindAddressView(['0.0.0.0', 'fd12::19'], { enabled: true });
  assert.doesNotMatch(mixed.html, /v4/);
  assert.match(mixed.html, /v6/);
  assert.match(mixed.html, /fd12::19/);
});

test('bind address cards retain specific addresses beside same-family wildcards', () => {
  const view = bindAddressView([
    '0.0.0.0', '::ffff:0:0', '192.0.2.1', '192.0.2.2',
    '0:0:0:0:0:0:0:0', 'fd12::19',
  ], { enabled: true });
  assert.deepEqual(view.summaries.map(row => row.addresses), [
    ['192.0.2.1', '192.0.2.2'], ['fd12::19'],
  ]);
  assert.match(view.html, /bind-more">\+1/);
  assert.doesNotMatch(view.html, /0\.0\.0\.0/);
});

test('grid cards render selected bind families and expose exact values in title', () => {
  const previous = Object.assign({}, S.settings);
  const root = document.createElement('div');
  document.body.appendChild(root);
  const row = {
    port: 5353, status: 'used', source_type: 'host', protocol: 'udp',
    ips: ['192.168.1.20', 'fd12:3456:789a:1::19'], bind_scope: 'lan',
    containers: [], compose_configs: [], known_service: { name: 'mDNS' }, urls: [],
  };
  try {
    Object.assign(S.settings, {
      show_bind_addresses: true, show_bind_ipv4: true, show_bind_ipv6: false,
      grid_density: 'standard', show_access_badge: true, show_protocol_badge: true,
    });
    renderGrid([row], root, { ports: [row], summary: { scan_complete: true } }, 'local');
    assert.equal(root.querySelectorAll('.bind-address-row').length, 1);
    assert.match(root.innerHTML, /class="bind-family">v4<\/span>/);
    const card = root.querySelector('.port-cell');
    assert.match(card.getAttribute('title'), /IPv4 192\.168\.1\.20/);
    assert.doesNotMatch(card.getAttribute('title'), /IPv6/);
  } finally {
    S.settings = previous;
    root.remove();
  }
});

test('bind address accessibility labels use complete locale templates', () => {
  const previous = window.PortLightI18n;
  try {
    for (const locale of ['en', 'zh-CN']) {
      const messages = JSON.parse(readFileSync(new URL('../locales/' + locale + '.json', import.meta.url), 'utf8'));
      window.PortLightI18n = {
        t(key, vars = {}) {
          return key.split('.').reduce((value, part) => value[part], messages)
            .replace(/\{(\w+)\}/g, (_, name) => vars[name]);
        },
      };
      const view = bindAddressView(['0.0.0.0', '192.0.2.1', '2001:db8::1'], { enabled: true });
      assert.deepEqual(view.ariaParts, locale === 'en'
        ? ['IPv4: 192.0.2.1', 'IPv6: 2001:db8::1']
        : ['IPv4：192.0.2.1', 'IPv6：2001:db8::1']);
    }
  } finally {
    window.PortLightI18n = previous;
  }
});

test('collapsed grouped runs surface rule violation badges and preserve summary focus across multi-host refreshes', () => {
  const previous = {
    groupMode: S.groupMode,
    kindFilters: new Set(S.kindFilters),
    hostCatalog: S.hostCatalog,
    hostMaps: S.hostMaps,
    focusHostId: S.focusHostId,
    settings: S.settings,
  };
  const boards = document.getElementById('host-boards');
  try {
    S.groupMode = 'project';
    S.kindFilters = new Set();
    S.settings = { ...S.settings, host_layout: 'waterfall' };
    const cfg = { project_name: 'stack', project_dir: 'apps/stack', service_name: 'worker' };
    const makeRun = (start, violating) => Array.from({ length: 5 }, (_, i) => ({
      port: start + i,
      status: 'configured',
      protocol: 'tcp',
      compose_configs: [cfg],
      rule_violations: violating ? [{ project: 'stack', service: 'worker', rule: 'apps', start: 30000, end: 30999 }] : [],
    }));
    S.hostCatalog = {
      local: { id: 'local', name: 'Hub', local: true },
      peers: [{ id: 'peer0001', name: 'Worker Node' }],
    };
    S.hostMaps = {
      local: { data: { ports: makeRun(8000, false), summary: { scan_complete: true, used: 0, configured: 5, free: 90 } } },
      peer0001: { data: { ports: makeRun(8000, true), summary: { scan_complete: true, used: 0, configured: 5, free: 90 } } },
    };
    S.focusHostId = 'local';

    renderHostBoards();
    const peerSummary = boards.querySelector('#host-grid-peer0001 details[data-run] > summary');
    assert.ok(peerSummary, 'peer collapsed run summary rendered');
    assert.ok(peerSummary.querySelector('.port-run-rule'), 'rule violation badge rendered on collapsed summary');
    assert.match(document.getElementById('host-grid-peer0001').innerHTML, /manage\.outsideRule/);
    assert.doesNotMatch(document.getElementById('host-grid-local').innerHTML, /manage\.outsideRule/);

    peerSummary.focus();
    assert.deepEqual(snapshotGridFocus(), {
      run: peerSummary.parentNode.getAttribute('data-run'),
      host: 'peer0001',
    });

    renderHostBoards();
    const refreshedPeerSummary = boards.querySelector('#host-grid-peer0001 details[data-run] > summary');
    assert.equal(document.activeElement, refreshedPeerSummary, 'focus stays on the same host run summary');

    S.kindFilters = new Set(['conflicts']);
    assert.equal(matchesFilter({ status: 'configured', conflict: false, rule_violations: [{ rule: 'apps' }] }), true);
    assert.equal(matchesFilter({ status: 'configured', conflict: false, rule_violations: [] }), false);
    renderHostBoards();
    assert.match(boards.querySelector('#host-grid-local').innerHTML, /grid\.empty/);
    assert.ok(boards.querySelector('#host-grid-peer0001 details[data-run]'));
  } finally {
    Object.assign(S, previous);
    boards.innerHTML = '';
    document.activeElement = null;
  }
});

test('grid and summary neutralize hostile peer payloads in numeric and status fields', () => {
  const previous = { searchTerm: S.searchTerm, groupMode: S.groupMode, settings: { ...S.settings } };
  const root = document.createElement('div');
  document.body.appendChild(root);
  try {
    renderSummary({
      scan_complete: true,
      used: '<img src=x onerror=alert(1)>',
      configured: '<b>2</b>',
      free: '<svg onload=alert(1)>',
      hidden: { valueOf: () => 1, toString: () => '<script>alert(1)</script>' },
    });
    const summaryHtml = document.getElementById('summary').innerHTML;
    assert.doesNotMatch(summaryHtml, /<img|<svg|<script|onerror|onload/i);

    const maliciousRows = [
      { port: '<img src=x onerror=alert(1)>', status: 'used', process: 'evil' },
      { port: '8080<script>x</script>', status: 'configured', process: 'evil2' },
      { port: 8080, status: 'used" onclick="alert(1)', process: 'ok-svc' },
    ];
    for (const term of ['', 'evil']) {
      S.searchTerm = term;
      renderGrid(maliciousRows, root, { ports: maliciousRows, summary: { scan_complete: true } }, 'peer0001');
      assert.doesNotMatch(root.innerHTML, /<img|<script|onerror|onclick/i);
    }
    S.searchTerm = '';
    renderGrid([maliciousRows[2]], root, { ports: [maliciousRows[2]], summary: { scan_complete: true } }, 'peer0001');
    const cell = root.querySelector('.port-cell');
    assert.ok(cell, 'valid integer port still renders');
    assert.equal(cell.getAttribute('onclick'), null);
    assert.match(cell.className, /\blocked\b/);
  } finally {
    Object.assign(S, previous);
    root.remove();
  }
});

test('renderHostBoards reuses host shells, patches only changed boards, and marks stale error state', () => {
  const previous = {
    settings: S.settings,
    hostCatalog: S.hostCatalog,
    hostMaps: S.hostMaps,
    focusHostId: S.focusHostId,
    selectedHostId: S.selectedHostId,
    selectedPort: S.selectedPort,
  };
  const boards = document.getElementById('host-boards');
  const switcher = document.getElementById('host-switcher');
  try {
    S.settings = { ...S.settings, host_layout: 'waterfall' };
    S.focusHostId = 'local';
    S.selectedHostId = 'local';
    S.selectedPort = null;
    S.hostCatalog = {
      local: { id: 'local', name: 'Hub', local: true, description: 'Primary' },
      peers: [{ id: 'peer0001', name: 'NAS', description: 'Tailscale · 100.64.0.12' }],
    };
    const localPort = { port: 8080, status: 'used', process: 'nginx', protocol: 'tcp' };
    S.hostMaps = {
      local: { data: { ports: [localPort], summary: { scan_complete: true, used: 1, configured: 0, free: 99 } } },
    };
    boards.innerHTML = '';
    renderHostBoards();
    const initialBoards = boards.querySelectorAll('.host-board');
    assert.equal(initialBoards.length, 2);
    const localCellBefore = boards.querySelector('#host-grid-local .port-cell');
    assert.ok(localCellBefore, 'local rendered immediately while peer is still loading');
    assert.match(boards.querySelector('#host-grid-peer0001').innerHTML, /hosts\.loading/);

    S.hostMaps.peer0001 = {
      data: { ports: [{ port: 3000, status: 'used', process: 'plex', protocol: 'tcp' }], summary: { scan_complete: true, used: 1, configured: 0, free: 99 } },
    };
    renderHostBoards();
    const afterPeerBoards = boards.querySelectorAll('.host-board');
    assert.equal(afterPeerBoards[0], initialBoards[0], 'local board shell reused in place');
    assert.equal(afterPeerBoards[1], initialBoards[1], 'peer board shell reused in place');
    assert.equal(boards.querySelector('#host-grid-local .port-cell'), localCellBefore, 'unchanged local grid DOM not rebuilt');
    assert.ok(boards.querySelector('#host-grid-peer0001 .port-cell[data-port="3000"]'), 'peer board patched in place');

    // Unreachable peer retaining cached data gets .is-error on board and error dot on tab chip.
    S.hostMaps.peer0001 = { ...S.hostMaps.peer0001, error: 'down' };
    renderHostBoards();
    renderHostSwitcher();
    assert.match(afterPeerBoards[1].className, /\bis-error\b/);
    assert.ok(boards.querySelector('#host-grid-peer0001 .port-cell[data-port="3000"]'), 'stale ports stay visible under dimmed board');
    const peerTab = switcher.querySelector('[data-host-switch="peer0001"]');
    assert.ok(peerTab);
    assert.match(peerTab.className, /\bis-error\b/);
    assert.ok(peerTab.querySelector('.host-chip-error'));

    // Unreachable peer without cached data clears the loading placeholder.
    S.hostMaps.peer0001 = { error: 'auth' };
    renderHostBoards();
    assert.equal(boards.querySelector('#host-grid-peer0001').innerHTML, '');
  } finally {
    Object.assign(S, previous);
    boards.innerHTML = '';
    switcher.innerHTML = '';
  }
});

test('sizeHostBoards batches height reads before writes and skips masonry spans in single-column mode', () => {
  const previousSettings = S.settings;
  const previousMatchMedia = window.matchMedia;
  try {
    S.settings = { ...S.settings, host_layout: 'waterfall' };
    window.matchMedia = () => ({ matches: false });
    const events = [];
    const makeBoard = (id, height) => {
      let rowEnd = '';
      return {
        getBoundingClientRect() {
          events.push('read:' + id);
          return { height };
        },
        style: {
          get gridRowEnd() { return rowEnd; },
          set gridRowEnd(val) {
            events.push('write:' + id + '=' + val);
            rowEnd = val;
          },
        },
      };
    };
    const b1 = makeBoard('a', 120.2);
    const b2 = makeBoard('b', 200);
    sizeHostBoards([b1, b2]);
    assert.deepEqual(events, ['read:a', 'read:b', 'write:a=span 137', 'write:b=span 216']);

    // Single-column mobile viewport clears gridRowEnd without calling getBoundingClientRect.
    events.length = 0;
    window.matchMedia = q => ({ matches: q.includes('900px') });
    sizeHostBoards([b1, b2]);
    assert.deepEqual(events, ['write:a=', 'write:b=']);

    // Tabs layout also clears gridRowEnd even on wide viewports.
    window.matchMedia = () => ({ matches: false });
    sizeHostBoards([b1]);
    events.length = 0;
    S.settings = { ...S.settings, host_layout: 'tabs' };
    sizeHostBoards([b1]);
    assert.deepEqual(events, ['write:a=']);
  } finally {
    S.settings = previousSettings;
    window.matchMedia = previousMatchMedia;
  }
});

test('multi-host search matches machine names and descriptions', () => {
  const previous = {
    searchTerm: S.searchTerm,
    searchPortNum: S.searchPortNum,
    hostCatalog: S.hostCatalog,
    hostMaps: S.hostMaps,
    settings: S.settings,
  };
  const localRoot = document.createElement('div');
  const peerRoot = document.createElement('div');
  document.body.appendChild(localRoot);
  document.body.appendChild(peerRoot);
  try {
    S.hostCatalog = {
      local: { id: 'local', name: 'Hub', local: true, description: 'Office router' },
      peers: [{ id: 'peer0001', name: 'NAS', description: 'Tailscale · 100.64.0.12' }],
    };
    const localRows = [{ port: 8080, status: 'used', process: 'caddy', protocol: 'tcp' }];
    const peerRows = [{ port: 9000, status: 'used', process: 'minio', protocol: 'tcp' }];
    S.searchPortNum = null;
    S.searchTerm = 'nas';
    renderGrid(localRows, localRoot, { ports: localRows, summary: { scan_complete: true } }, 'local');
    renderGrid(peerRows, peerRoot, { ports: peerRows, summary: { scan_complete: true } }, 'peer0001');
    assert.equal(localRoot.querySelectorAll('.port-cell').length, 0);
    assert.equal(peerRoot.querySelectorAll('.port-cell').length, 1);

    S.searchTerm = '100.64.0.12';
    renderGrid(localRows, localRoot, { ports: localRows, summary: { scan_complete: true } }, 'local');
    renderGrid(peerRows, peerRoot, { ports: peerRows, summary: { scan_complete: true } }, 'peer0001');
    assert.equal(localRoot.querySelectorAll('.port-cell').length, 0);
    assert.equal(peerRoot.querySelectorAll('.port-cell').length, 1);
  } finally {
    Object.assign(S, previous);
    localRoot.remove();
    peerRoot.remove();
  }
});
