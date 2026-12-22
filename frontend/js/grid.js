/* Grid view: summary bar, host columns, occupancy cells, filters/sort/search. */

import { groupPorts, portRuns } from './port-groups.js?v=136';
import { S } from './state.js?v=136';
import { t, tx, collate, escapeHtml, safeHref } from './text.js?v=136';
import { KIND_MATCHERS } from './kinds.js?v=136';
import { isLease } from './leases.js?v=136';
import { cardBindAddresses, summarizeBindAddresses } from './bind-addresses.js?v=136';
import { scanWarningMarkup, scanWarningState, wireScanWarnings } from './scan-warning.js?v=136';
import { appEl, grid, hostBoards, hostSwitcher, summary, detailPanel, searchInput, unhideBtn, syncHeaderHeight } from './dom.js?v=136';
import { hasPeers, listedHosts, displayedHosts, usesFocusedHostView, hostById, hostName, dataForHost, portApiUrl } from './hosts.js?v=136';
import { api } from './api.js?v=136';

const ALLOWED_STATUSES = new Set(['used', 'configured', 'free', 'unknown']);
function safeStatus(status) {
  return ALLOWED_STATUSES.has(status) ? status : 'unknown';
}
function safePortNumber(port) {
  return typeof port === 'number' && Number.isInteger(port) && port >= 1 && port <= 65535 ? port : null;
}
function safeSummaryCount(value) {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : 0;
}

const expandedRuns = new Set();

function isSingleColumnBoards() {
  if (usesFocusedHostView()) return true;
  try {
    return !!window.matchMedia('(max-width: 900px)').matches;
  } catch (e) {
    return false;
  }
}

export function sizeHostBoards(boards) {
  const list = Array.from(boards || (hostBoards ? hostBoards.querySelectorAll('.host-board') : []));
  if (!list.length) return;
  if (isSingleColumnBoards()) {
    for (const board of list) {
      if (board.style.gridRowEnd) board.style.gridRowEnd = '';
    }
    return;
  }
  // One-pixel grid rows preserve masonry flow without leaving empty CSS columns.
  // Batch all height reads before any style writes to avoid forced reflow loops.
  const spans = list.map(board => Math.ceil(board.getBoundingClientRect().height) + 16);
  for (let i = 0; i < list.length; i++) {
    const value = 'span ' + spans[i];
    if (list[i].style.gridRowEnd !== value) list[i].style.gridRowEnd = value;
  }
}

const boardSizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(entries => {
  sizeHostBoards(entries.map(entry => entry.target));
});


  export function syncFilterUI() {
    document.querySelectorAll('#filters .chip').forEach(function (c) {
      const key = (c.dataset && (c.dataset.filter || c.dataset.kind))
        || c.getAttribute('data-filter')
        || c.getAttribute('data-kind');
      const on = S.kindFilters.has(key);
      c.classList.toggle('active', on);
      c.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  export function syncHiddenButton() {
    unhideBtn.classList.toggle('active', S.showHidden);
    unhideBtn.setAttribute('aria-pressed', S.showHidden ? 'true' : 'false');
    const title = t(S.showHidden ? 'action.hiddenVisible' : 'action.showHidden');
    unhideBtn.title = title;
    unhideBtn.setAttribute('aria-label', title);
    const label = unhideBtn.querySelector('span');
    if (label) label.textContent = title;
  }

  export function snapshotGridFocus() {
    const el = document.activeElement;
    if (!el) return null;
    if ((el.classList && el.classList.contains('port-cell')) || (el.closest && el.closest('.port-cell') === el)) {
      return { port: el.getAttribute('data-port'), host: el.getAttribute('data-host') || 'local' };
    }
    if (String(el.tagName || '').toLowerCase() === 'summary' && el.closest) {
      const detail = el.closest('details[data-run]');
      if (detail && detail.querySelector('summary') === el) {
        const host = detail.getAttribute('data-host')
          || detail.closest('[data-host]')?.getAttribute('data-host')
          || 'local';
        return { run: detail.getAttribute('data-run'), host: host };
      }
    }
    return null;
  }

  export function restoreGridFocus(rootEl, hostId, snap) {
    if (!rootEl || !snap) return;
    const targetHost = hostId || 'local';
    if (snap.host && snap.host !== targetHost) return;
    if (snap.port && /^\d+$/.test(String(snap.port))) {
      const again = rootEl.querySelector('.port-cell[data-port="' + String(snap.port) + '"]');
      if (again) again.focus({ preventScroll: true });
      return;
    }
    if (snap.run) {
      const detail = Array.from(rootEl.querySelectorAll('details[data-run]')).find(
        el => el.getAttribute('data-run') === snap.run
      );
      const summaryEl = detail && detail.querySelector('summary');
      if (summaryEl) summaryEl.focus({ preventScroll: true });
    }
  }

  export function applyPendingGridFocus() {
    if (['settings', 'doctor', 'manage'].includes(S.route.name)) {
      S.pendingGridFocus = null;
      return;
    }
    const pending = S.pendingGridFocus;
    S.pendingGridFocus = null;
    if (!pending) return;
    const port = pending.port || pending;
    if (!/^\d+$/.test(String(port))) return;
    const hostId = pending.hostId || 'local';
    const root = document.getElementById('host-grid-' + hostId) || grid;
    const cell = root.querySelector('.port-cell[data-port="' + String(port) + '"]');
    if (cell) cell.focus({ preventScroll: true });
  }

  export function gridRootFrom(el) {
    if (!el || !el.closest) return grid;
    return el.closest('.host-grid, #grid') || grid;
  }

  export function gridCells(root) {
    root = root || gridRootFrom(document.activeElement);
    return Array.prototype.slice.call(root.querySelectorAll('.port-cell')).filter(cell => !cell.closest('details:not([open])'));
  }

  export function cellsByRow(cells) {
    const rows = [];
    let lastTop = null;
    let row = [];
    for (let i = 0; i < cells.length; i++) {
      const top = Math.round(cells[i].getBoundingClientRect().top);
      if (lastTop === null || Math.abs(top - lastTop) > 16) {
        row = [];
        rows.push(row);
        lastTop = top;
      }
      row.push(cells[i]);
    }
    return rows;
  }

  export function moveGridFocus(key, root) {
    const cells = gridCells(root);
    if (!cells.length) return;
    const current = document.activeElement;
    const idx = cells.indexOf(current);
    if (idx < 0) return;
    let next = null;
    if (key === 'ArrowLeft') next = cells[Math.max(0, idx - 1)];
    else if (key === 'ArrowRight') next = cells[Math.min(cells.length - 1, idx + 1)];
    else if (key === 'Home') next = cells[0];
    else if (key === 'End') next = cells[cells.length - 1];
    else if (key === 'ArrowUp' || key === 'ArrowDown' || key === 'PageUp' || key === 'PageDown') {
      const rows = cellsByRow(cells);
      let foundR = -1;
      let foundC = -1;
      for (let r = 0; r < rows.length; r++) {
        const c = rows[r].indexOf(current);
        if (c >= 0) { foundR = r; foundC = c; break; }
      }
      if (foundR < 0) return;
      const page = Math.max(1, Math.min(8, rows.length - 1));
      const delta = (key === 'PageUp' || key === 'PageDown') ? page : 1;
      let destR = (key === 'ArrowDown' || key === 'PageDown') ? foundR + delta : foundR - delta;
      if (key === 'PageUp' || key === 'PageDown') {
        destR = Math.max(0, Math.min(rows.length - 1, destR));
      }
      if (destR < 0 || destR >= rows.length || destR === foundR) return;
      const destRow = rows[destR];
      const from = current.getBoundingClientRect();
      const fromMid = (from.left + from.right) / 2;
      next = destRow[Math.min(foundC, destRow.length - 1)];
      let best = Infinity;
      for (let c = 0; c < destRow.length; c++) {
        const box = destRow[c].getBoundingClientRect();
        const d = Math.abs((box.left + box.right) / 2 - fromMid);
        if (d < best) { best = d; next = destRow[c]; }
      }
    }
    if (next && next !== current) next.focus();
  }

  function scanUnavailable(s) {
    return !s || s.scan_complete !== true || !!s.stale;
  }

  export function freeStub(port) {
    return {
      port: port,
      status: 'free',
      source_type: 'unknown',
      known_service: S.knownCache[port] || null,
      containers: [],
      compose_configs: [],
      urls: [],
      conflict: false,
      is_hidden: false,
    };
  }

  export function pendingStub(port) {
    return {
      port: port,
      status: 'free',
      source_type: 'unknown',
      known_service: S.knownCache[port] || null,
      containers: [],
      compose_configs: [],
      urls: [],
      conflict: false,
      is_hidden: false,
      _pending: true,
    };
  }

  export function getKnownForFree(port) {
    if (Object.prototype.hasOwnProperty.call(S.knownCache, port)) return S.knownCache[port];
    const found = portFromList(port);
    if (found && found.known_service) return found.known_service;
    return null;
  }

  export function prefetchKnown(port) {
    if (S.knownCache[port] !== undefined || S.knownInflight[port]) return;
    S.knownInflight[port] = true;
    api('/api/known-ports/' + port).then(function (res) {
      if (res.status === 404) {
        S.knownCache[port] = null;
        return null;
      }
      if (!res.ok) {
        S.knownCache[port] = null;
        return null;
      }
      return res.json();
    }).then(function (body) {
      delete S.knownInflight[port];
      if (!body) return;
      S.knownCache[port] = {
        name: body.name,
        description: body.description,
        category: body.category,
        is_access_port: body.is_access_port,
      };
      if ((S.currentData || hasPeers()) && S.searchPortNum !== null && !S.knownRenderFrame) {
        S.knownRenderFrame = requestAnimationFrame(function () {
          S.knownRenderFrame = 0;
          if ((S.currentData || hasPeers()) && S.searchPortNum !== null) render();
        });
      }
    }).catch(function () {
      S.knownCache[port] = null;
      delete S.knownInflight[port];
    });
  }

  export function hiddenOccupancy(port, dataCtx) {
    const rows = (dataCtx && dataCtx.summary && dataCtx.summary.hidden_occupancy) || [];
    for (let i = 0; i < rows.length; i++) {
      if (rows[i] && rows[i].port === port) {
        const status = rows[i].status;
        if (status === 'used' || status === 'configured' || status === 'free') return status;
        return 'free';
      }
    }
    return 'free';
  }

  export function probeLockedHit(port, hostId) {
    const key = (hostId || 'local') + ':' + port;
    if (S.lockedHitCache[key] || S.lockedHitInflight[key]) return;
    S.lockedHitInflight[key] = true;
    api(portApiUrl(hostId || 'local', port)).then(function (res) {
      S.lockedHitCache[key] = res.status === 404 ? 'locked' : 'free';
      delete S.lockedHitInflight[key];
      if (S.searchPortNum === port) render();
    }).catch(function () {
      delete S.lockedHitInflight[key];
    });
  }

  export function getCellLabel(p) {
    if (p.containers && p.containers.length > 0) return p.containers[0].name;
    if (p.process) return p.process;
    if (p.manual_label) return p.manual_label;
    if (p.compose_configs && p.compose_configs.length > 0) return p.compose_configs[0].service_name;
    if (p.known_service) return p.known_service.name;
    return '';
  }

  export function buildSearchContext(ports, hitPort, dataCtx, hostId) {
    dataCtx = dataCtx || S.currentData;
    hostId = hostId || 'local';
    const allPortNums = new Set(ports.filter(function (p) { return p && safePortNumber(p.port) !== null; }).map(function (p) { return p.port; }));
    const hitExists = allPortNums.has(hitPort);
    const hiddenNums = new Set((dataCtx && dataCtx.summary && dataCtx.summary.hidden_ports) || []);
    const locked = !!(dataCtx && dataCtx.summary && dataCtx.summary.hidden_locked);
    const result = [];

    function synthetic(port, hidden) {
      prefetchKnown(port);
      if (scanUnavailable(dataCtx && dataCtx.summary)) {
        return { port: port, status: 'unknown', _synthetic: true, _unavailable: true,
          is_hidden: !!hidden, known_service: getKnownForFree(port) };
      }
      if (!hidden) {
        return { port: port, status: 'free', _synthetic: true, known_service: getKnownForFree(port) };
      }
      return {
        port: port,
        status: hiddenOccupancy(port, dataCtx),
        is_hidden: true,
        _synthetic: true,
        known_service: getKnownForFree(port),
      };
    }

    if (!hitExists) {
      if (hiddenNums.has(hitPort)) {
        result.push(synthetic(hitPort, true));
      } else if (locked) {
        const kind = S.lockedHitCache[(hostId || 'local') + ':' + hitPort];
        if (kind === 'free') {
          result.push(synthetic(hitPort, false));
        } else {
          prefetchKnown(hitPort);
          if (!kind) probeLockedHit(hitPort, hostId);
          result.push({
            port: hitPort,
            status: 'free',
            is_hidden: true,
            _synthetic: true,
            _locked: true,
            known_service: getKnownForFree(hitPort),
          });
        }
      } else {
        result.push(synthetic(hitPort, false));
      }
    }

    let before = 0, after = 0;
    const neighborCap = 3;
    for (let p = hitPort - 1; p >= Math.max(1, hitPort - 50) && before < neighborCap; p--) {
      if (allPortNums.has(p)) {
        const entry = ports.find(function (x) { return x.port === p; });
        if (entry) {
          result.unshift(entry);
          before++;
        }
      } else if (hiddenNums.has(p)) {
        result.unshift(synthetic(p, true));
        before++;
      } else if (!locked) {
        result.unshift(synthetic(p, false));
        before++;
      }
    }
    for (let p = hitPort + 1; p <= Math.min(65535, hitPort + 50) && after < neighborCap; p++) {
      if (allPortNums.has(p)) {
        const entry = ports.find(function (x) { return x.port === p; });
        if (entry) {
          result.push(entry);
          after++;
        }
      } else if (hiddenNums.has(p)) {
        result.push(synthetic(p, true));
        after++;
      } else if (!locked) {
        result.push(synthetic(p, false));
        after++;
      }
    }

    if (hitExists) {
      const hit = ports.find(function (p) { return p.port === hitPort; });
      result.push(hit);
    }

    result.sort(function (a, b) { return a.port - b.port; });
    const seen = new Set();
    return result.filter(function (p) {
      if (seen.has(p.port)) return false;
      seen.add(p.port);
      return true;
    });
  }

  export function matchesFilter(p) {
    if (S.statusFilter === 'used' && p.status !== 'used') return false;
    if (S.statusFilter === 'configured' && p.status !== 'configured') return false;
    const kinds = Array.from(S.kindFilters);
    for (let i = 0; i < kinds.length; i++) {
      const match = KIND_MATCHERS[kinds[i]];
      if (match && !match(p)) return false;
    }
    return true;
  }

  export function sortPorts(arr) {
    switch (S.sortMode) {
      case 'port-desc': return arr.sort(function (a, b) { return b.port - a.port; });
      case 'name-asc':
        return arr.sort(function (a, b) { return collate(getCellLabel(a) || '~', getCellLabel(b) || '~'); });
      case 'name-desc':
        return arr.sort(function (a, b) { return collate(getCellLabel(b) || '~', getCellLabel(a) || '~'); });
      case 'status':
        return arr.sort(function (a, b) {
          const order = { used: 0, configured: 1, free: 2 };
          return (order[a.status] ?? 9) - (order[b.status] ?? 9) || a.port - b.port;
        });
      default: return arr.sort(function (a, b) { return a.port - b.port; });
    }
  }

  export function sortPortRuns(rows) {
    const ranks = new Map(sortPorts([...rows]).map((row, index) => [row.port, index]));
    const rank = run => Math.min(...run.map(row => ranks.get(row.port)));
    return portRuns(rows).sort((a, b) => rank(a) - rank(b));
  }

  export function portFromList(port, hostId) {
    const data = dataForHost(hostId || S.selectedHostId || 'local');
    if (!data || !data.ports) return null;
    return data.ports.find(function (p) { return p.port === port; }) || null;
  }

  export function bindAddressView(ips, options) {
    options = options || {};
    if (!options.enabled) return { html: '', ariaParts: [], titleParts: [], summaries: [] };
    const summaries = summarizeBindAddresses(ips, {
      showV4: options.showV4,
      showV6: options.showV6,
      density: options.density,
      omitWildcards: true,
    });
    const html = summaries.length ? '<div class="bind-addresses" aria-hidden="true">' +
      summaries.map(function (row) {
        return '<div class="bind-address-row"><span class="bind-family">' + escapeHtml(row.family) +
          '</span><span class="bind-value">' + escapeHtml(row.display) + '</span>' +
          (row.additional ? '<span class="bind-more">+' + escapeHtml(String(row.additional)) + '</span>' : '') +
          '</div>';
      }).join('') + '</div>' : '';
    return {
      html,
      summaries,
      ariaParts: summaries.map(function (row) {
        const vars = { family: row.label, address: row.primary, count: row.additional };
        return row.additional ? t('grid.bindAddressMore', vars) : t('grid.bindAddress', vars);
      }),
      titleParts: summaries.map(function (row) {
        return row.label + ' ' + row.addresses.join(', ');
      }),
    };
  }

  export function renderSummary(s) {
    if (!s) {
      let html = '';
      if (hasPeers()) {
        html += '<span class="legend-host">' + escapeHtml(t('hosts.legendHost', { name: hostName(S.focusHostId) })) + '</span>';
        const map = S.hostMaps[S.focusHostId];
        if (!map || !map.error) {
          html += '<span class="stat is-static">' + escapeHtml(t('hosts.loading')) + '</span>';
        }
      }
      summary.innerHTML = html;
      return;
    }
    const warnings = scanWarningState(summary);
    function toggle(active, attrs, dot, n, label) {
      return '<button type="button" class="stat' + (active ? ' active' : '') + '" ' + attrs +
        ' aria-pressed="' + (active ? 'true' : 'false') + '">' +
        '<span class="dot ' + escapeHtml(dot) + '"></span><span class="num">' + escapeHtml(String(n)) +
        '</span> ' + escapeHtml(label) + '</button>';
    }
    const usedCount = safeSummaryCount(s.used);
    const configuredCount = safeSummaryCount(s.configured);
    const freeText = !scanUnavailable(s) ? String(safeSummaryCount(s.free)) : '—';
    const hiddenCount = safeSummaryCount(s.hidden);
    let html = '';
    if (hasPeers()) {
      html += '<span class="legend-host">' + escapeHtml(t('hosts.legendHost', { name: hostName(S.focusHostId) })) + '</span>';
    }
    html += toggle(S.statusFilter === 'used', 'data-status="used"', 'used', usedCount, t('legend.inUse')) +
      toggle(S.statusFilter === 'configured', 'data-status="configured"', 'configured', configuredCount, t('legend.configured')) +
      '<span class="stat is-static"><span class="dot free"></span><span class="num">' + escapeHtml(freeText) +
      '</span> ' + escapeHtml(t('legend.free')) + '</span>';
    if (hiddenCount > 0) {
      html += toggle(S.kindFilters.has('hidden'), 'data-kind="hidden"', 'hidden', hiddenCount,
        t('legend.hidden') + (s.hidden_locked ? ' (' + t('legend.locked') + ')' : ''));
    }
    if (scanUnavailable(s)) {
      html += scanWarningMarkup(s, S.focusHostId || 'local', 'summary');
    }
    summary.innerHTML = html;
    wireScanWarnings(summary, warnings);
  }

  function currentLocale() {
    return window.PortLightI18n?.locale?.() || 'en';
  }

  function sampleDisplay(text) {
    return text && window.PortLightI18n?.sampleText ? window.PortLightI18n.sampleText(text) : text;
  }

  function hostDisplayName(h) {
    return sampleDisplay(h.name || h.id);
  }

  function hostDisplayDescription(h) {
    return h.description ? sampleDisplay(h.description) : '';
  }

  function hostBoardIdentityHtml(h) {
    const name = hostDisplayName(h);
    const desc = hostDisplayDescription(h);
    return '<h2 class="host-board-title" id="host-title-' + escapeHtml(h.id) + '">' +
      escapeHtml(name) +
      (h.local ? ' <span class="host-local">' + escapeHtml(t('hosts.thisMachine')) + '</span>' : '') +
      '</h2>' +
      (desc ? '<p class="host-board-description" title="' + escapeHtml(desc) + '">' +
        escapeHtml(desc) + '</p>' : '');
  }

  function hostBoardShellHtml(h) {
    const map = S.hostMaps[h.id] || {};
    const cls = 'host-board' + (h.id === S.focusHostId ? ' is-active' : '') + (map.error ? ' is-error' : '');
    return '<article class="' + cls +
      '" data-host="' + escapeHtml(h.id) + '" aria-labelledby="host-title-' + escapeHtml(h.id) + '">' +
      '<header class="host-board-head"><div class="host-board-identity">' +
      hostBoardIdentityHtml(h) +
      '</div><div class="host-board-pills scanner-dots" data-host-pills="' +
      escapeHtml(h.id) + '"></div></header>' +
      '<p class="host-board-counts" data-host-counts="' + escapeHtml(h.id) + '"></p>' +
      '<div class="host-board-error hidden" hidden data-host-error="' + escapeHtml(h.id) + '">' +
      '<div class="host-scan-notice"></div><button type="button" class="btn-secondary" data-host-retry="' +
      escapeHtml(h.id) + '">' + escapeHtml(t('hosts.retry')) + '</button></div>' +
      '<div class="host-grid" id="host-grid-' + escapeHtml(h.id) +
      '" tabindex="-1" role="region" data-i18n-aria="grid.aria" aria-label="' + escapeHtml(t('grid.aria')) + '"></div></article>';
  }

  function hostGridSignature(h, map) {
    const selectedHere = (S.selectedHostId || 'local') === h.id ? S.selectedPort : null;
    return JSON.stringify({
      data: map.data || null,
      emptyError: !map.data && !!map.error,
      hostName: hostDisplayName(h),
      hostDesc: hostDisplayDescription(h),
      statusFilter: S.statusFilter,
      kindFilters: Array.from(S.kindFilters).sort(),
      sortMode: S.sortMode,
      groupMode: S.groupMode,
      searchTerm: S.searchTerm,
      searchPortNum: S.searchPortNum,
      rangeStart: S.rangeStart,
      rangeEnd: S.rangeEnd,
      showHidden: S.showHidden,
      selected: selectedHere,
      settings: {
        show_status_text: !!S.settings.show_status_text,
        show_access_badge: !!S.settings.show_access_badge,
        show_protocol_badge: !!S.settings.show_protocol_badge,
        show_bind_addresses: !!S.settings.show_bind_addresses,
        show_bind_ipv4: S.settings.show_bind_ipv4 !== false,
        show_bind_ipv6: S.settings.show_bind_ipv6 !== false,
        grid_density: S.settings.grid_density || 'standard',
      },
      searchCaches: S.searchPortNum !== null
        ? { known: S.knownCache, locked: S.lockedHitCache[h.id + ':' + S.searchPortNum] || '' }
        : null,
      locale: currentLocale(),
    });
  }

  export function renderHostSwitcher() {
    if (!hostSwitcher) return;
    const html = listedHosts().map(function (h) {
      const on = h.id === S.focusHostId;
      const map = S.hostMaps[h.id];
      const err = !!(map && map.error);
      const errTitle = err
        ? ' title="' + escapeHtml(t(map.error === 'auth' ? 'hosts.authFailed' : 'hosts.unreachable')) + '"'
        : '';
      return '<button type="button" class="host-chip' + (on ? ' active' : '') + (err ? ' is-error' : '') +
        '" id="host-tab-' + escapeHtml(h.id) + '" role="tab" aria-controls="host-boards" tabindex="' + (on ? '0' : '-1') + '" aria-selected="' + (on ? 'true' : 'false') +
        '" data-host-switch="' + escapeHtml(h.id) + '"' + errTitle + '>' +
        escapeHtml(hostDisplayName(h)) +
        (err ? '<span class="host-chip-error" aria-hidden="true"></span>' : '') +
        '</button>';
    }).join('');
    if (hostSwitcher._lastHtml === html && hostSwitcher.childNodes.length) return;
    const focused = hostSwitcher.contains(document.activeElement) && document.activeElement.getAttribute('data-host-switch');
    hostSwitcher.innerHTML = html;
    hostSwitcher._lastHtml = html;
    if (focused) {
      const button = document.getElementById('host-tab-' + focused);
      if (button) button.focus({ preventScroll: true });
    }
  }

  export function renderHostBoards() {
    if (!hostBoards) return;
    const restore = snapshotGridFocus();
    const warnings = scanWarningState(hostBoards);
    const hosts = displayedHosts();
    const existingBoards = Array.from(hostBoards.childNodes || []).filter(
      el => el && el.tagName && el.tagName.toLowerCase() === 'article' && el.getAttribute && el.getAttribute('data-host') !== null
    );
    const canReuse = existingBoards.length === hosts.length &&
      existingBoards.every((el, i) =>
        el.getAttribute('data-host') === hosts[i].id &&
        el.querySelector('.host-board-identity') &&
        el.querySelector('.host-grid')
      );
    let boards;
    if (canReuse) {
      boards = existingBoards;
    } else {
      boardSizeObserver?.disconnect();
      hostBoards.innerHTML = hosts.map(hostBoardShellHtml).join('');
      boards = Array.from(hostBoards.childNodes || []).filter(
        el => el && el.tagName && el.tagName.toLowerCase() === 'article'
      );
      for (const board of boards) boardSizeObserver?.observe(board);
    }
    const loc = currentLocale();
    hosts.forEach(function (h, i) {
      const board = boards[i];
      if (!board) return;
      const map = S.hostMaps[h.id] || {};
      const nextClass = 'host-board' + (h.id === S.focusHostId ? ' is-active' : '') + (map.error ? ' is-error' : '');
      if (board.className !== nextClass) board.className = nextClass;

      const identity = board.querySelector('.host-board-identity');
      const identityHtml = hostBoardIdentityHtml(h);
      if (identity) {
        if (canReuse && board._identityHtml !== identityHtml) {
          identity.innerHTML = identityHtml;
        }
        board._identityHtml = identityHtml;
      }

      const root = board.querySelector('.host-grid');
      const err = board.querySelector('[data-host-error="' + h.id + '"]');
      const counts = board.querySelector('[data-host-counts="' + h.id + '"]');
      const pills = board.querySelector('[data-host-pills="' + h.id + '"]');

      const showErr = !!(map.error || (map.data && scanUnavailable(map.data.summary)));
      if (err) {
        err.hidden = !showErr;
        err.className = showErr ? 'host-board-error' : 'host-board-error hidden';
        const notice = err.querySelector('.host-scan-notice');
        if (notice) {
          const noticeHtml = !showErr ? ''
            : !map.error ? scanWarningMarkup(map.data.summary, h.id, 'board')
            : escapeHtml(t(map.error === 'auth' ? 'hosts.authFailed' : 'hosts.unreachable'));
          if (err._noticeHtml !== noticeHtml) {
            notice.innerHTML = noticeHtml;
            err._noticeHtml = noticeHtml;
            if (showErr && !map.error) wireScanWarnings(err, warnings);
          }
        }
        const retry = err.querySelector('[data-host-retry]');
        if (retry) {
          retry.disabled = !!S.hostRetrying[h.id];
          const retryText = t('hosts.retry');
          if (retry.textContent !== retryText) retry.textContent = retryText;
        }
      }

      if (counts) {
        const countsHtml = map.data && map.data.summary
          ? ['used', 'configured'].map(state => '<span>' +
              escapeHtml(t('status.' + state)) + '<strong>' + escapeHtml(String(safeSummaryCount(map.data.summary[state]))) + '</strong></span>').join('')
          : '';
        if (counts._countsHtml !== countsHtml) {
          counts.innerHTML = countsHtml;
          counts._countsHtml = countsHtml;
        }
      }

      if (pills) {
        const pillsSig = JSON.stringify({
          scanners: map.scanners || {},
          summary: map.data && map.data.summary
            ? {
              sources: map.data.summary.sources || null,
              stale: !!map.data.summary.stale,
              compose_truncated: !!map.data.summary.compose_truncated,
              compose_incomplete: !!map.data.summary.compose_incomplete,
            }
            : null,
          locale: loc,
        });
        if (pills._pillsSig !== pillsSig) {
          renderScanners(map.scanners || {}, pills, map.data);
          pills._pillsSig = pillsSig;
        }
      }

      if (root) {
        const gridAria = t('grid.aria');
        if (root.getAttribute('aria-label') !== gridAria) root.setAttribute('aria-label', gridAria);
        const sig = hostGridSignature(h, map);
        if (!canReuse || root._gridSig !== sig) {
          root._gridSig = sig;
          if (map.data) renderGrid(map.data.ports, root, map.data, h.id, restore);
          else if (!map.error) root.innerHTML = '<div class="empty">' + escapeHtml(t('hosts.loading')) + '</div>';
          else root.innerHTML = '';
        }
      }
    });
    sizeHostBoards(boards);
  }

  export function showCopyToast(cell) {
    cell.querySelectorAll('.copy-toast').forEach(function (tEl) { tEl.remove(); });
    const toast = document.createElement('div');
    toast.className = 'copy-toast';
    toast.setAttribute('role', 'status');
    toast.setAttribute('aria-live', 'polite');
    toast.textContent = t('grid.copied');
    cell.appendChild(toast);
    requestAnimationFrame(function () { toast.classList.add('show'); });
    clearTimeout(cell._copyToastTimer);
    cell._copyToastTimer = setTimeout(function () {
      toast.classList.remove('show');
      setTimeout(function () { toast.remove(); }, 200);
    }, 900);
  }

  export function syncAddButton() {
    const local = !hasPeers() || S.focusHostId === 'local';
    for (const [id, label] of [['btn-add', 'action.add'], ['btn-free', 'action.findFree']]) {
      const btn = document.getElementById(id);
      if (!btn) continue;
      btn.disabled = !local;
      const title = local ? t(label) : t('hosts.localOnly');
      btn.title = title;
      btn.setAttribute('aria-label', title);
    }
  }

  export function render() {
    const multi = hasPeers();
    appEl.classList.toggle('multi-host', multi);
    appEl.classList.toggle('tabbed-hosts', usesFocusedHostView());
    syncAddButton();
    if (multi) {
      grid.hidden = true;
      grid.classList.add('hidden');
      hostBoards.hidden = false;
      hostBoards.classList.remove('hidden');
      const tabbed = usesFocusedHostView();
      hostSwitcher.hidden = !tabbed;
      hostSwitcher.classList.toggle('hidden', !tabbed);
      if (tabbed) {
        renderHostSwitcher();
        hostBoards.setAttribute('role', 'tabpanel');
        hostBoards.setAttribute('aria-labelledby', 'host-tab-' + S.focusHostId);
      } else {
        hostSwitcher.innerHTML = '';
        hostBoards.removeAttribute('role');
        hostBoards.removeAttribute('aria-labelledby');
      }
      renderHostBoards();
      const focused = dataForHost(S.focusHostId);
      S.currentData = focused || null;
      renderSummary(focused ? focused.summary : null);
    } else {
      grid.hidden = false;
      grid.classList.remove('hidden');
      if (hostBoards) {
        hostBoards.hidden = true;
        hostBoards.classList.add('hidden');
        hostBoards.innerHTML = '';
      }
      if (hostSwitcher) {
        hostSwitcher.hidden = true;
        hostSwitcher.classList.add('hidden');
        hostSwitcher.innerHTML = '';
      }
      if (!S.currentData || (S.currentData._hostId && S.currentData._hostId !== 'local')) {
        S.currentData = dataForHost('local');
      }
      if (!S.currentData) {
        renderSummary(null);
        grid.innerHTML = '<div class="empty">' + escapeHtml(t(
          S.hostMaps.local && S.hostMaps.local.error ? 'hosts.unreachable' : 'hosts.loading'
        )) + '</div>';
        return;
      }
      renderSummary(S.currentData.summary);
      renderGrid(S.currentData.ports, grid, S.currentData, 'local');
    }

  }

  export function renderGrid(ports, rootEl, dataCtx, hostId, restore) {
    rootEl = rootEl || grid;
    dataCtx = dataCtx || S.currentData;
    hostId = hostId || 'local';
    ports = ports || [];
    let displayPorts;

    const hostInfo = hasPeers() ? hostById(hostId) : null;
    const hostSearchTokens = hasPeers()
      ? [hostName(hostId), hostInfo ? hostDisplayDescription(hostInfo) : '']
      : [];

    if (S.searchPortNum !== null) {
      displayPorts = buildSearchContext(ports, S.searchPortNum, dataCtx, hostId).filter(function (p) {
        if (p.port === S.searchPortNum) return true;
        return matchesFilter(p);
      });
    } else {
      displayPorts = ports.filter(function (p) {
        if (!p || safePortNumber(p.port) === null) return false;
        if (!S.searchTerm && (p.port < S.rangeStart || p.port > S.rangeEnd)) return false;
        if (!S.showHidden && p.is_hidden) return false;
        if (!matchesFilter(p)) return false;
        if (S.searchTerm) {
          const haystack = [
            String(p.port), p.process || '', p.manual_label || '',
            p.known_service ? p.known_service.name : '',
            p.known_service ? p.known_service.description : '',
            ...(p.containers || []).map(function (c) {
              return c.name + ' ' + (c.compose_project || '') + ' ' + (c.compose_service || '') +
                ' ' + c.image + ' ' + (c.status || '') + ' ' + (c.bind_ips || []).join(' ') + ' ' + (c.protocol || '');
            }),
            ...(p.compose_configs || []).map(function (c) {
              return (c.project_name || '') + ' ' + (c.project_dir || '') + ' ' +
                c.service_name + ' ' + c.compose_file + ' ' + (c.host_ip || '');
            }),
            p.protocol || '', p.bind_scope || '', p.source_type || '', p.machine || '',
            p.pid ? String(p.pid) : '', (p.ips || []).join(' '),
            p.known_service ? (p.known_service.category || '') : '',
            ...(p.urls || []),
            ...hostSearchTokens,
          ].join(' ').toLowerCase();
          if (!haystack.includes(S.searchTerm)) return false;
        }
        return true;
      });
    }

    displayPorts = sortPorts(displayPorts.slice());

    const focusSnap = restore !== undefined ? restore : snapshotGridFocus();
    const restorePort = focusSnap && (!focusSnap.host || focusSnap.host === hostId) ? focusSnap.port : null;

    const cellSelected = function (p) {
      return p.port === S.selectedPort && (S.selectedHostId || 'local') === hostId;
    };

    if (displayPorts.length === 0) {
      const inRange = (dataCtx.ports || []).filter(function (p) {
        return p && safePortNumber(p.port) !== null && p.port >= S.rangeStart && p.port <= S.rangeEnd && (S.showHidden || !p.is_hidden);
      });
      const noFacet = !S.searchTerm && S.searchPortNum === null && S.kindFilters.size === 0 && S.statusFilter === 'all';
      const key = noFacet && inRange.length === 0 ? 'grid.emptyNone' : 'grid.empty';
      const active = document.activeElement;
      const gridHadFocus = active === rootEl || (active && rootEl.contains(active));
      rootEl.innerHTML = '<div class="empty">' + escapeHtml(t(key)) + '</div>';
      if (gridHadFocus) rootEl.focus({ preventScroll: true });
      return;
    }

    const renderCell = function (p) {
      const status = safeStatus(p.status);
      const portText = escapeHtml(String(p.port));
      const lockedHit = !!(p._locked && p._synthetic);
      let cls = p._unavailable || status === 'unknown' || lockedHit ? 'locked'
        : status === 'used' ? 'used' : status === 'configured' ? 'configured' : 'free';
      if (p.is_hidden) cls += ' hidden';
      const conflict = p.conflict ? ' conflict' : '';
      const selected = cellSelected(p) ? ' selected' : '';
      const isSearchHit = S.searchPortNum !== null && p.port === S.searchPortNum;
      const searchHit = isSearchHit ? ' search-hit' : '';
      const searchNear = S.searchPortNum !== null && !isSearchHit ? ' search-near' : '';
      const label = getCellLabel(p);
      const labelText = label ? '<div class="port-label">' + escapeHtml(label) + '</div>' : '';
      const statusLabel = p._unavailable || status === 'unknown' ? t('status.unknown')
        : lockedHit ? t('legend.locked') : t('status.' + status);
      const statusText = S.settings.show_status_text && !lockedHit && !p._unavailable && status !== 'free'
        ? '<span class="status-text">' + escapeHtml(t('status.' + status)) + '</span>' : '';
      const accessBadge = S.settings.show_access_badge && p.known_service && p.known_service.is_access_port
        ? '<span class="access-badge">' + escapeHtml(t('grid.web')) + '</span>' : '';
      const protoBadge = S.settings.show_protocol_badge && p.protocol && p.protocol !== 'tcp'
        ? '<span class="proto-badge">' + escapeHtml(p.protocol) + '</span>' : '';
      const ruleBadge = p.rule_violations?.length ? '<span class="proto-badge">' + escapeHtml(t('manage.outsideRule')) + '</span>' : '';
      const leaseBadge = isLease(p)
        ? '<span class="lease-badge" role="img" aria-label="' + escapeHtml(t('grid.leaseBadge')) +
          '" title="' + escapeHtml(t('grid.leaseBadge')) + '"></span>'
        : '';

      const bindView = bindAddressView(
        cardBindAddresses(p),
        {
          enabled: !!S.settings.show_bind_addresses,
          showV4: S.settings.show_bind_ipv4 !== false,
          showV6: S.settings.show_bind_ipv6 !== false,
          density: S.settings.grid_density || 'standard',
        });

      const ariaParts = [String(p.port), statusLabel, label, p.protocol].filter(Boolean).concat(bindView.ariaParts);
      const titleParts = [p.port, p.protocol, p.bind_scope, label].filter(Boolean).concat(bindView.titleParts);
      return '<button type="button" class="port-cell ' + cls + conflict + selected + searchHit + searchNear + '"' +
        ' data-port="' + portText + '" data-host="' + escapeHtml(hostId) + '"' +
        ' aria-label="' + escapeHtml(ariaParts.join(', ')) + '"' +
        ' aria-selected="' + (cellSelected(p) ? 'true' : 'false') + '"' +
        ' title="' + escapeHtml(titleParts.join(' · ')) + '">' +
        '<div class="port-num">' + portText + '</div>' +
        labelText +
        bindView.html +
        '<div class="cell-meta"><span class="indicator"></span>' + protoBadge + accessBadge + leaseBadge + ruleBadge + statusText + '</div>' +
        '</button>';
    };
    rootEl._portRuns = new Map();
    rootEl._renderPortRun = run => sortPorts(run.slice()).map(renderCell).join('');
    if (!rootEl._runListener) {
      rootEl._runListener = true;
      rootEl.addEventListener('toggle', event => {
        const detail = event.target;
        if (!detail.matches?.('details[data-run]')) return;
        const runKey = detail.getAttribute('data-run');
        const run = rootEl._portRuns.get(runKey);
        const container = detail.querySelector('.group-ports');
        if (!run || !container) return;
        const runHost = detail.getAttribute('data-host') || hostId;
        const key = runHost + ':' + runKey;
        if (detail.open) {
          expandedRuns.add(key);
          if (expandedRuns.size > 1024) expandedRuns.delete(expandedRuns.values().next().value);
          if (!container.children.length) container.innerHTML = rootEl._renderPortRun(run);
        } else { expandedRuns.delete(key); container.innerHTML = ''; }
      }, true);
    }
    const opened = new Set(Array.from(rootEl.querySelectorAll('details[data-run][open]')).map(el => el.getAttribute('data-run')));
    if (S.groupMode && S.groupMode !== 'none' && !S.searchTerm && S.searchPortNum === null) {
      rootEl.innerHTML = groupPorts(displayPorts, S.groupMode).map(group => '<section class="port-group"><h3>' +
        escapeHtml(group.label || t('manage.other')) + '</h3><div class="group-ports">' + sortPortRuns(group.rows).map(run => {
          if (run.length < 4) return rootEl._renderPortRun(run);
          const firstPort = escapeHtml(String(run[0].port));
          const lastPort = escapeHtml(String(run.at(-1).port));
          const runStatus = safeStatus(run[0].status);
          const key = group.key + ':' + run[0].port;
          rootEl._portRuns.set(key, run);
          const open = opened.has(key) || expandedRuns.has(hostId + ':' + key) || run.some(p => cellSelected(p) || String(p.port) === String(restorePort));
          return '<details class="port-run" data-run="' + escapeHtml(key) + '" data-host="' + escapeHtml(hostId) + '"' + (open ? ' open' : '') + '><summary>' +
            '<span class="port-run-heading"><strong>' + firstPort + '–' + lastPort + '</strong><span>' +
            escapeHtml(t('manage.portCount', { count: run.length })) + '</span><span class="port-run-state">' +
            escapeHtml(t('status.' + runStatus)) + '</span>' +
            (run[0].conflict ? '<span class="port-run-conflict">' + escapeHtml(t('manage.conflicts')) + '</span>' : '') +
            (run[0].rule_violations?.length ? '<span class="port-run-conflict port-run-rule">' + escapeHtml(t('manage.outsideRule')) + '</span>' : '') + '</span>' +
            '</summary><div class="group-ports">' + (open ? rootEl._renderPortRun(run) : '') + '</div></details>';
        }).join('') + '</div></section>').join('');
    } else rootEl.innerHTML = displayPorts.map(renderCell).join('');

    restoreGridFocus(rootEl, hostId, focusSnap);
  }

  export function renderScanners(scanners, hostEl, data) {
    const host = hostEl || document.getElementById('scanner-pills');
    if (!host) return;
    const items = [
      ['proc', 'host'],
      ['docker', 'docker'],
      ['compose', 'compose'],
    ];
    const truncated = !!(data && data.summary && data.summary.compose_truncated);
    const incomplete = !!(data && data.summary && data.summary.compose_incomplete);
    host.innerHTML = items.map(function (pair) {
      const name = t('scanner.' + pair[1]);
      const sourceState = data && data.summary && data.summary.sources &&
        data.summary.sources[pair[0] === 'proc' ? 'listen' : pair[0]];
      const ok = sourceState ? sourceState === 'ok' && !data.summary.stale : !!scanners[pair[0]];
      const source = scanners.listen_source;
      let title = t(ok ? 'scanner.available' : 'scanner.unavailable', { name: name });
      if (pair[0] === 'proc' && ok && source && source !== 'none') {
        const via = t('scanner.via.' + source, { name: name });
        if (via && via.indexOf('scanner.via.') === -1) title = via;
      }
      if (pair[0] === 'compose' && truncated) {
        title = t('scanner.truncated', { name: name });
      } else if (pair[0] === 'compose' && incomplete) {
        title = t('scanner.incomplete', { name: name });
      }
      if (sourceState === 'disabled') title = t('scanner.disabled', { name: name });
      const disabled = sourceState === 'disabled';
      const warn = !disabled && pair[0] === 'compose' && (truncated || incomplete);
      return '<span class="pill' + (disabled ? ' disabled' : ok ? ' ok' : ' bad') + (warn ? ' warn' : '') + '" role="img" title="' +
        escapeHtml(title) + '" aria-label="' + escapeHtml(title) + '"></span>';
    }).join('');
  }
