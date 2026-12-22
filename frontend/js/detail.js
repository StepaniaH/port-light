/* Port detail drawer: desktop side panel, mobile modal, hide/unhide actions. */

import { S, saveView } from './state.js?v=138';
import { t, tx, escapeHtml, safeHref, errorText } from './text.js?v=138';
import { appEl, detailPanel, detailBackdrop, detailContent, unhideBtn, syncHeaderHeight } from './dom.js?v=138';
import { trapTab } from './a11y.js?v=138';
import { api, fetchHostOccupancy } from './api.js?v=138';
import { portApiUrl, hasPeers, listedHosts, hostName, gridHash, portHash, dataForHost, stampHostProvenance } from './hosts.js?v=138';
import { isLease, remainingSeconds, fmtRemaining } from './leases.js?v=138';
import {
  render, syncHiddenButton, getKnownForFree, hiddenOccupancy, buildSearchContext,
  getCellLabel, showCopyToast, applyPendingGridFocus, freeStub, pendingStub,
  portFromList,
} from './grid.js?v=138';
import { closeModals, modalOpen, openModal } from './modal.js?v=138';
import { portUiLinksHtml } from './ui-links.js?v=138';

const ALLOWED_STATUSES = new Set(['used', 'configured', 'free', 'unknown']);
const CONTAINER_STATUSES = new Set([
  'created', 'dead', 'removing', 'exited',
  'paused', 'restarting', 'running',
]);

function safeStatus(status) {
  return ALLOWED_STATUSES.has(status) ? status : 'unknown';
}

function hostSnapshotState(hostId) {
  const data = dataForHost(hostId);
  const summaryData = data && data.summary;
  return {
    hiddenLocked: !!(summaryData && summaryData.hidden_locked),
    unavailable: !!(summaryData && (summaryData.scan_complete !== true || summaryData.stale)),
  };
}

function currentLocale() {
  return window.PortLightI18n?.locale?.() || 'en';
}

function detailRowSignature(row) {
  try {
    return JSON.stringify(row);
  } catch (e) {
    return '';
  }
}

function detailLeaseText(row) {
  return row && isLease(row) ? fmtRemaining(remainingSeconds(row.expires_at)) : '';
}

function isConfirmedLocalRow(p, activeHost) {
  return (!activeHost || activeHost === 'local') &&
    (!S.selectedHostId || S.selectedHostId === 'local') &&
    !!(p && (!p._hostId || p._hostId === 'local') && !p._pending && !p._unavailable && !p._missing && p.status !== 'unknown');
}

function detailUiLinksHtml(port, hostId, locale, row) {
  if (!isConfirmedLocalRow(row, hostId)) return '';
  return portUiLinksHtml(S.meta.ui_links, port, locale);
}

let shownDetail = null;
let tick;
let loadPorts;
export function configureDetail(actions) {
  tick = actions.refresh;
  loadPorts = actions.loadPorts;
}


  export function setDetailOpen(open) {
    appEl.classList.toggle('detail-open', open);
    document.documentElement.classList.toggle('detail-open', open);
    detailPanel.classList.toggle('hidden', !open);
    detailBackdrop.classList.toggle('hidden', !open);
    syncDetailModal();
  }

  export function syncDetailModal() {
    const open = !detailPanel.classList.contains('hidden');
    const overlay = open && window.matchMedia('(max-width: 900px)').matches;
    if (open) {
      detailPanel.setAttribute('role', 'dialog');
      detailPanel.setAttribute('aria-modal', overlay ? 'true' : 'false');
    } else {
      detailPanel.removeAttribute('role');
      detailPanel.setAttribute('aria-modal', 'false');
    }
    [
      document.querySelector('.skip-link'),
      document.getElementById('app-header'),
      document.getElementById('view-grid'),
      document.getElementById('view-settings'),
    ].forEach(function (el) {
      if (!el) return;
      if (overlay) el.setAttribute('inert', '');
      else el.removeAttribute('inert');
    });
  }

  export function showDetailError(msg) {
    const old = detailContent.querySelector('.detail-error');
    if (old) old.remove();
    const p = document.createElement('p');
    p.className = 'detail-error';
    p.setAttribute('role', 'alert');
    p.textContent = msg;
    const row = detailContent.querySelector('.action-row');
    if (row) detailContent.insertBefore(p, row);
    else detailContent.appendChild(p);
  }

  export function showPortDetail(port, fallback) {
    const hostId = S.selectedHostId || 'local';
    const gen = ++S.portDetailGen;
    const snapState = hostSnapshotState(hostId);
    const locale = currentLocale();
    const local = portFromList(port, hostId);
    if (local) {
      S.detailShownPort = port;
      shownDetail = {
        hostId,
        port,
        row: local,
        rowKey: detailRowSignature(local),
        fromList: true,
        pending: false,
        hiddenLocked: snapState.hiddenLocked,
        unavailable: snapState.unavailable,
        showHidden: S.showHidden,
        locale,
        leaseText: detailLeaseText(local),
        uiLinksHtml: detailUiLinksHtml(port, hostId, locale, local),
        otherHtml: '',
      };
      renderDetail(local);
      return;
    }
    const stub = fallback && fallback.port === port && (!fallback._hostId || fallback._hostId === hostId)
      ? fallback
      : pendingStub(port);
    S.detailShownPort = port;
    shownDetail = {
      hostId,
      port,
      row: stub,
      rowKey: detailRowSignature(stub),
      fromList: false,
      pending: !!stub._pending,
      hiddenLocked: snapState.hiddenLocked,
      unavailable: snapState.unavailable,
      showHidden: S.showHidden,
      locale,
      leaseText: detailLeaseText(stub),
      uiLinksHtml: detailUiLinksHtml(port, hostId, locale, stub),
      otherHtml: '',
    };
    renderDetail(stub);
    const openedHost = hostId;
    api(portApiUrl(hostId, port) + '?include_hidden=true').then(function (res) {
      if (gen !== S.portDetailGen || S.selectedPort !== port || S.selectedHostId !== openedHost) return null;
      if (res.status === 404) {
        const data = dataForHost(openedHost);
        const locked = !!(data && data.summary && data.summary.hidden_locked);
        const missingRow = stampHostProvenance(Object.assign(freeStub(port), {
          status: 'unknown',
          _missing: true,
          _locked: locked,
          is_hidden: false,
        }), openedHost);
        const latestState = hostSnapshotState(openedHost);
        const latestLocale = currentLocale();
        shownDetail = {
          hostId: openedHost,
          port,
          row: missingRow,
          rowKey: detailRowSignature(missingRow),
          fromList: false,
          pending: false,
          hiddenLocked: latestState.hiddenLocked,
          unavailable: latestState.unavailable,
          showHidden: S.showHidden,
          locale: latestLocale,
          leaseText: '',
          uiLinksHtml: '',
          otherHtml: '',
        };
        renderDetail(missingRow);
        return null;
      }
      if (!res.ok) {
        if (res.status === 503) {
          const unavailableRow = stampHostProvenance({ ...pendingStub(port), _pending: false, _unavailable: true }, openedHost);
          const latestState = hostSnapshotState(openedHost);
          const latestLocale = currentLocale();
          S.detailShownPort = port;
          shownDetail = {
            hostId: openedHost,
            port,
            row: unavailableRow,
            rowKey: detailRowSignature(unavailableRow),
            fromList: false,
            pending: false,
            hiddenLocked: latestState.hiddenLocked,
            unavailable: true,
            showHidden: S.showHidden,
            locale: latestLocale,
            leaseText: '',
            uiLinksHtml: '',
            otherHtml: '',
          };
          renderDetail(unavailableRow);
        } else {
          S.detailShownPort = null;
          shownDetail = null;
          showDetailError(t('detail.actionFailed'));
        }
        return null;
      }
      return res.json();
    }).then(function (row) {
      if (!row || gen !== S.portDetailGen || S.selectedPort !== port || S.selectedHostId !== openedHost) return;
      stampHostProvenance(row, openedHost);
      if (row.known_service) S.knownCache[port] = row.known_service;
      const latestState = hostSnapshotState(openedHost);
      const latestLocale = currentLocale();
      shownDetail = {
        hostId: openedHost,
        port,
        row,
        rowKey: detailRowSignature(row),
        fromList: false,
        pending: false,
        hiddenLocked: latestState.hiddenLocked,
        unavailable: latestState.unavailable,
        showHidden: S.showHidden,
        locale: latestLocale,
        leaseText: detailLeaseText(row),
        uiLinksHtml: detailUiLinksHtml(port, openedHost, latestLocale, row),
        otherHtml: '',
      };
      renderDetail(row);
    }).catch(function () {
      if (gen === S.portDetailGen) {
        S.detailShownPort = null;
        shownDetail = null;
      }
    });
  }

  export function syncOpenDetail() {
    if (S.selectedPort === null) return;
    const hostId = S.selectedHostId || 'local';
    const entry = portFromList(S.selectedPort, hostId);
    const snapState = hostSnapshotState(hostId);
    const locale = currentLocale();
    const sameRendered =
      S.detailShownPort === S.selectedPort &&
      shownDetail &&
      shownDetail.port === S.selectedPort &&
      shownDetail.hostId === hostId &&
      !detailPanel.classList.contains('hidden') &&
      detailContent.childNodes.length > 0;
    if (entry) {
      const rowKey = detailRowSignature(entry);
      const nextOtherHtml = otherMachinesHtml(S.selectedPort, hostId);
      const leaseText = detailLeaseText(entry);
      const uiLinksHtml = detailUiLinksHtml(S.selectedPort, hostId, locale, entry);
      if (
        sameRendered &&
        shownDetail.fromList &&
        !shownDetail.pending &&
        shownDetail.rowKey === rowKey &&
        shownDetail.otherHtml === nextOtherHtml &&
        shownDetail.hiddenLocked === snapState.hiddenLocked &&
        shownDetail.unavailable === snapState.unavailable &&
        shownDetail.showHidden === S.showHidden &&
        shownDetail.locale === locale &&
        shownDetail.leaseText === leaseText &&
        shownDetail.uiLinksHtml === uiLinksHtml
      ) {
        return;
      }
      S.portDetailGen += 1;
      S.detailShownPort = S.selectedPort;
      shownDetail = {
        hostId,
        port: S.selectedPort,
        row: entry,
        rowKey,
        fromList: true,
        pending: false,
        hiddenLocked: snapState.hiddenLocked,
        unavailable: snapState.unavailable,
        showHidden: S.showHidden,
        locale,
        leaseText,
        uiLinksHtml,
        otherHtml: nextOtherHtml,
      };
      renderDetail(entry);
      return;
    }
    if (S.route.name !== 'port') {
      closeDetail(true);
      return;
    }
    const matchesShown = sameRendered && !shownDetail.fromList;
    if (!matchesShown ||
        shownDetail.hiddenLocked !== snapState.hiddenLocked ||
        shownDetail.unavailable !== snapState.unavailable ||
        shownDetail.showHidden !== S.showHidden) {
      S.detailShownPort = null;
      showPortDetail(S.selectedPort);
      return;
    }
    if (shownDetail.pending) return;
    const nextOtherHtml = otherMachinesHtml(S.selectedPort, hostId);
    const uiLinksHtml = detailUiLinksHtml(S.selectedPort, hostId, locale, shownDetail.row);
    if (
      nextOtherHtml !== shownDetail.otherHtml ||
      locale !== shownDetail.locale ||
      uiLinksHtml !== shownDetail.uiLinksHtml
    ) {
      shownDetail.locale = locale;
      shownDetail.uiLinksHtml = uiLinksHtml;
      shownDetail.otherHtml = nextOtherHtml;
      renderDetail(shownDetail.row);
    }
  }

  function otherMachinesHtml(portNum, currentHostId) {
    if (!hasPeers()) return '';
    const activeHost = currentHostId || 'local';
    const others = listedHosts().filter(function (h) {
      return h.id !== activeHost && S.hostMaps[h.id] && (S.hostMaps[h.id].data || S.hostMaps[h.id].error);
    });
    if (!others.length) return '';
    const rows = others.map(function (h) {
      const hostMap = S.hostMaps[h.id] || {};
      let state = 'unknown';
      let holder = '';
      let tagLabel = '';
      let errorAttr = '';
      if (hostMap.error) {
        state = 'unknown';
        const errKind = hostMap.error === 'auth' ? 'auth' : 'down';
        errorAttr = ' data-other-error="' + errKind + '"';
        holder = t(errKind === 'auth' ? 'hosts.authFailed' : 'hosts.unreachable');
        tagLabel = t('settings.scanners.state.failed');
      } else {
        const hostData = hostMap.data || {};
        const match = (hostData.ports || []).find(function (r) {
          return r.port === portNum && (S.showHidden || !r.is_hidden);
        });
        if (match) {
          state = safeStatus(match.status);
          if (state === 'used' || state === 'configured') holder = getCellLabel(match);
        } else {
          const hiddenNums = (hostData.summary && hostData.summary.hidden_ports) || [];
          if (hiddenNums.indexOf(portNum) >= 0) {
            state = safeStatus(hiddenOccupancy(portNum, hostData));
          } else if (hostData.summary && hostData.summary.hidden_locked) {
            state = S.lockedHitCache[h.id + ':' + portNum] === 'free' ? 'free' : 'unknown';
          } else if (hostData.summary && hostData.summary.scan_complete === true && !hostData.summary.stale) {
            state = 'free';
          }
        }
        tagLabel = t('status.' + state);
      }
      return '<a class="detail-other-machine" href="' + escapeHtml(portHash(h.id, portNum)) +
        '" data-other-host="' + escapeHtml(h.id) + '"' + errorAttr + '>' +
        '<span class="detail-other-name">' + escapeHtml(hostName(h.id)) + '</span>' +
        '<span class="detail-other-meta">' +
        (holder ? '<span class="detail-other-holder">' + escapeHtml(holder) + '</span>' : '') +
        '<span class="tag ' + state + '">' + escapeHtml(tagLabel || state) + '</span>' +
        '</span></a>';
    }).join('');
    return '<section class="detail-other-machines" data-other-machines>' +
      '<div class="section-title">' + escapeHtml(t('detail.otherMachines')) + '</div>' +
      rows + '</section>';
  }

  export function renderDetail(p) {
    const opening = detailPanel.classList.contains('hidden');
    setDetailOpen(true);
    const name = getCellLabel(p);
    const portStr = escapeHtml(String(p.port));
    const status = safeStatus(p.status);
    const activeHost = S.selectedHostId || 'local';
    const otherHtml = p._pending ? '' : otherMachinesHtml(p.port, activeHost);
    let html = '<div class="detail-head"><div><h2><button type="button" class="detail-copy-port" data-copy-port="' +
      portStr + '" title="' + escapeHtml(t('detail.copyPort')) + '" aria-label="' +
      escapeHtml(t('detail.copyPort') + ': ' + String(p.port)) + '">' + portStr + '</button></h2>' +
      (name ? '<div class="detail-sub">' + escapeHtml(name) + '</div>' : '') +
      '</div><button type="button" class="close-btn" data-close-detail aria-label="' +
      escapeHtml(t('detail.close')) + '">×</button></div>';

    if (p._pending || p._unavailable || (!p._missing && p.status === 'unknown')) {
      html += '<p class="modal-hint">' + escapeHtml(t(p._unavailable || p.status === 'unknown' ? 'scanner.snapshotUnavailable' : 'detail.loading')) + '</p>';
      if (!p._pending) html += otherHtml;
    } else {
    const remote = S.selectedHostId && S.selectedHostId !== 'local';
    if (remote) {
      html += '<p class="modal-hint">' + escapeHtml(t('detail.remoteReadOnly', { name: hostName(S.selectedHostId) })) + '</p>';
    }
    const statusLabel = p._missing
      ? t(p._locked ? 'legend.locked' : 'status.unknown')
      : t('status.' + status);
    html += '<div class="row"><span class="key">' + escapeHtml(t('detail.status')) + '</span><span class="tag ' + status + '">' +
      escapeHtml(statusLabel) + '</span></div>';
    if (p._missing) {
      html += '<p class="detail-error" role="alert">' +
        escapeHtml(t(p._locked ? 'detail.hiddenLocked' : 'detail.notFound')) + '</p>';
    }
    html += '<div class="row"><span class="key">' + escapeHtml(t('detail.source')) + '</span><span class="val">' +
      escapeHtml(tx('sourceType', p.source_type || 'unknown')) + '</span></div>';
    if (p.protocol) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.protocol')) + '</span><span class="val">' + escapeHtml(p.protocol) + '</span></div>';
    if (p.ip) {
      html += '<div class="row"><span class="key">' + escapeHtml(t('detail.bind')) + '</span><span class="val">' +
        escapeHtml((p.ips && p.ips.join(', ')) || p.ip) +
        (p.bind_scope ? ' <span class="tag scope">' + escapeHtml(tx('scope', p.bind_scope)) + '</span>' : '') +
        '</span></div>';
    }

    if (p.process) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.process')) + '</span><span class="val">' + escapeHtml(p.process) + '</span></div>';
    if (p.pid) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.pid')) + '</span><span class="val">' + escapeHtml(String(p.pid)) + '</span></div>';

    if (p.urls && p.urls.length > 0) {
      html += '<div class="section-title">' + escapeHtml(t('detail.open')) + '</div>';
      for (let i = 0; i < p.urls.length; i++) {
        const href = safeHref(p.urls[i]);
        if (!href) continue;
        html += '<div class="row"><span class="key">' + escapeHtml(t('detail.url')) + '</span><span class="val"><a class="detail-link" href="' +
          escapeHtml(href) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(href) + '</a></span></div>';
      }
    }

    if (p.known_service) {
      html += '<div class="info-box"><span class="info-name">' + escapeHtml(p.known_service.name) +
        '</span> — ' + escapeHtml(p.known_service.description) + '</div>';
      if (p.known_service.is_access_port !== undefined) {
        const isAccess = p.known_service.is_access_port;
        html += '<div class="info-box access-box"><span class="info-name">' +
          escapeHtml(t(isAccess ? 'detail.accessPort' : 'detail.internalPort')) + '</span> — ' +
          escapeHtml(t(isAccess ? 'detail.accessHint' : 'detail.internalHint')) +
          '</div>';
      }
    }

    if (p.conflict) {
      const configs = Array.isArray(p.compose_configs) ? p.compose_configs : [];
      const projectCount = new Set(configs.map(function (c) {
        return c.project_dir || c.project_name || '';
      })).size;
      const serviceCount = new Set(configs.map(function (c) {
        return (c.project_dir || c.project_name || '') + '\0' + (c.service_name || '');
      })).size;
      let conflictText;
      if (projectCount > 1) {
        conflictText = t('detail.conflictHint', { n: projectCount });
      } else {
        conflictText = t('detail.conflictServicesHint', { n: Math.max(serviceCount, 2) });
      }
      html += '<div class="info-box conflict-box" data-compose-conflict><span class="info-name">' + escapeHtml(t('detail.conflict')) +
        '</span> — ' + escapeHtml(conflictText) + '</div>';
    }

    if (Array.isArray(p.rule_violations) && p.rule_violations.length > 0) {
      for (let i = 0; i < p.rule_violations.length; i++) {
        const v = p.rule_violations[i];
        if (!v || typeof v !== 'object') continue;
        const target = [v.project, v.service].filter(Boolean).join(' / ');
        const range = v.start != null && v.end != null ? String(v.start) + '–' + String(v.end) : '';
        const details = [
          target,
          v.rule ? t('manage.rule') + ': ' + String(v.rule) : '',
          range,
        ].filter(Boolean).join(' · ');
        html += '<div class="info-box conflict-box" data-rule-violation><span class="info-name">' +
          escapeHtml(t('manage.outsideRule')) + '</span>' +
          (details ? ' — ' + escapeHtml(details) : '') + '</div>';
      }
    }

    if (p.bind_scope === 'public' && p.known_service && p.known_service.is_access_port) {
      html += '<div class="info-box conflict-box"><span class="info-name">' +
        escapeHtml(t('detail.publicBind')) + '</span> — ' + escapeHtml(t('detail.publicBindHint')) + '</div>';
    }

    if (p.containers && p.containers.length > 0) {
      html += '<div class="section-title">' + escapeHtml(t('detail.containers')) + '</div>';
      for (let i = 0; i < p.containers.length; i++) {
        const c = p.containers[i];
        const tag = CONTAINER_STATUSES.has(c.status) ? c.status : 'exited';
        html += '<div class="row"><span class="key">' + escapeHtml(c.name) + '</span><span class="tag ' + tag + '">' +
          escapeHtml(t('status.' + tag)) + '</span></div>';
        html += '<div class="row"><span class="key">' + escapeHtml(t('detail.image')) + '</span><span class="val">' + escapeHtml(c.image) + '</span></div>';
        if (c.compose_project) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.project')) + '</span><span class="val">' + escapeHtml(c.compose_project) + '</span></div>';
        if (c.compose_service) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.service')) + '</span><span class="val">' + escapeHtml(c.compose_service) + '</span></div>';
        if (c.network_mode) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.network')) + '</span><span class="val">' + escapeHtml(c.network_mode) + '</span></div>';
        if (c.bind_ips && c.bind_ips.length) {
          html += '<div class="row"><span class="key">' + escapeHtml(t('detail.bind')) + '</span><span class="val">' +
            escapeHtml(c.bind_ips.join(', ')) + '</span></div>';
        }
        if (c.protocol && c.protocol !== 'tcp') {
          html += '<div class="row"><span class="key">' + escapeHtml(t('detail.protocol')) + '</span><span class="val">' +
            escapeHtml(c.protocol) + '</span></div>';
        }
        if (c.container_port) {
          html += '<div class="row"><span class="key">' + escapeHtml(t('detail.containerPort')) + '</span><span class="val">' +
            escapeHtml(String(c.container_port)) + '</span></div>';
        }
      }
    }

    if (p.compose_configs && p.compose_configs.length > 0) {
      html += '<div class="section-title">' + escapeHtml(t('detail.compose')) + '</div>';
      for (let i = 0; i < p.compose_configs.length; i++) {
        const cc = p.compose_configs[i];
        html += '<div class="row"><span class="key">' + escapeHtml(t('detail.project')) + '</span><span class="val">' + escapeHtml(cc.project_name || cc.project_dir) + '</span></div>';
        html += '<div class="row"><span class="key">' + escapeHtml(t('detail.service')) + '</span><span class="val">' + escapeHtml(cc.service_name) + '</span></div>';
        html += '<div class="row"><span class="key">' + escapeHtml(t('detail.file')) + '</span><span class="val">' + escapeHtml(cc.compose_file) + '</span></div>';
        if (cc.host_ip) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.bind')) + '</span><span class="val">' + escapeHtml(cc.host_ip) + '</span></div>';
        if (cc.protocol && cc.protocol !== 'tcp') html += '<div class="row"><span class="key">' + escapeHtml(t('detail.protocol')) + '</span><span class="val">' + escapeHtml(cc.protocol) + '</span></div>';
        if (cc.network_mode) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.network')) + '</span><span class="val">' + escapeHtml(cc.network_mode) + '</span></div>';
        if (cc.container_port) html += '<div class="row"><span class="key">' + escapeHtml(t('detail.containerPort')) + '</span><span class="val">' + escapeHtml(String(cc.container_port)) + '</span></div>';
      }
    }

    if (p.manual_label) {
      html += '<div class="info-box"><span class="info-name">' + escapeHtml(t('detail.manual')) + '</span> — ' + escapeHtml(p.manual_label) + '</div>';
    }

    if (isLease(p)) {
      const left = fmtRemaining(remainingSeconds(p.expires_at));
      html += '<div class="info-box"><span class="info-name">' +
        escapeHtml(t('detail.expiresIn', { time: left })) + '</span></div>';
    }

    if (p.is_reservation) {
      html += '<p class="modal-hint">' + escapeHtml(t('detail.reservationHint')) + '</p>';
    }

    html += otherHtml;

    const confirmedLocal = isConfirmedLocalRow(p, activeHost);
    if (confirmedLocal && !p.is_reservation && (p.manual_label != null || p.source_type === 'manual')) {
      html += '<form class="detail-label-form" data-label-host="' + escapeHtml(activeHost) +
        '" data-label-form="' + portStr + '"><label><span class="key">' +
        escapeHtml(t('detail.label')) + '</span><input type="text" maxlength="80" value="' +
        escapeHtml(p.manual_label || '') + '" data-label-input></label><button type="submit" class="btn-secondary">' +
        escapeHtml(t('detail.saveLabel')) + '</button></form>';
    }

    if (confirmedLocal) {
    html += '<div class="action-row">';
    if (p.is_hidden) {
      html += '<button type="button" class="btn-unhide" data-unhide-port="' + portStr + '">' + escapeHtml(t('detail.unhide')) + '</button>';
    } else {
      html += '<button type="button" class="btn-hide" data-hide-port="' + portStr + '">' + escapeHtml(t('detail.hide')) + '</button>';
    }
    if (!p.is_reservation && (p.manual_label != null || p.source_type === 'manual')) {
      html += '<button type="button" class="btn-delete" data-delete-port="' + portStr + '">' + escapeHtml(t('detail.delete')) + '</button>';
    }
    html += '</div>';
    }
    }

    const prevLabel = detailContent.querySelector('[data-label-input]');
    const prevForm = prevLabel && prevLabel.closest('[data-label-form]');
    const sameTarget = !!(
      prevForm &&
      prevForm.getAttribute('data-label-host') === String(activeHost) &&
      prevForm.getAttribute('data-label-form') === String(p.port)
    );
    const userEdited = !!(sameTarget && prevLabel && prevLabel.getAttribute('data-dirty') === 'true');
    const prevDraft = sameTarget && prevLabel ? prevLabel.value : null;
    const prevStart = sameTarget && prevLabel ? prevLabel.selectionStart : null;
    const prevEnd = sameTarget && prevLabel ? prevLabel.selectionEnd : null;
    const labelDirty = userEdited && prevDraft != null && prevDraft !== (p.manual_label || '');

    const active = document.activeElement;
    const inDetail = active && detailContent.contains(active);
    let keep = '';
    if (inDetail && active && active.getAttribute) {
      if (active.hasAttribute('data-close-detail')) keep = 'close';
      else if (active.hasAttribute('data-hide-port')) keep = 'hide';
      else if (active.hasAttribute('data-unhide-port')) keep = 'unhide';
      else if (active.hasAttribute('data-delete-port')) keep = 'delete';
      else if (active.hasAttribute('data-copy-port')) keep = 'copy';
      else if (sameTarget && active.hasAttribute('data-label-input')) keep = 'label';
    }

    const locale = currentLocale();
    if (isConfirmedLocalRow(p, activeHost)) {
      const linkHtml = portUiLinksHtml(S.meta.ui_links, p.port, locale);
      if (linkHtml) html += '<div class="action-row">' + linkHtml + '</div>';
    }
    const prevHistoryEl = detailContent.querySelector('#detail-history');
    const preserveHistory = !!(
      prevHistoryEl &&
      !prevHistoryEl.hidden &&
      !prevHistoryEl.hasAttribute('hidden') &&
      prevHistoryEl.innerHTML &&
      prevHistoryEl.getAttribute('data-history-host') === String(activeHost) &&
      prevHistoryEl.getAttribute('data-history-port') === String(p.port)
    );
    const prevHistoryHtml = preserveHistory ? prevHistoryEl.innerHTML : '';
    if (!p._pending && !p._unavailable && p.status !== 'unknown' && !p._missing) {
      html += '<section id="detail-history" data-history-host="' + escapeHtml(activeHost) +
        '" data-history-port="' + portStr + '"' + (preserveHistory ? '' : ' hidden') + '></section>';
    }
    if (shownDetail && shownDetail.port === p.port && shownDetail.hostId === activeHost) {
      shownDetail.otherHtml = otherHtml;
      shownDetail.locale = locale;
    }
    detailContent.innerHTML = html;
    if (!p._pending && !p._unavailable && p.status !== 'unknown' && !p._missing) {
      const historyHost = detailContent.querySelector('#detail-history');
      if (preserveHistory && historyHost) historyHost.innerHTML = prevHistoryHtml;
      loadPortHistory(p.port, S.selectedHostId || 'local', historyHost);
    }
    const closeBtn = detailContent.querySelector('[data-close-detail]');
    if (closeBtn) closeBtn.addEventListener('click', function () { closeDetail(); });
    const hideBtn = detailContent.querySelector('[data-hide-port]');
    if (hideBtn) hideBtn.addEventListener('click', function () { window._portLightHide(p.port); });
    const showBtn = detailContent.querySelector('[data-unhide-port]');
    if (showBtn) showBtn.addEventListener('click', function () { window._portLightUnhide(p.port); });
    const delBtn = detailContent.querySelector('[data-delete-port]');
    if (delBtn) delBtn.addEventListener('click', function () { window._portLightDeleteManual(p.port); });
    const copyBtn = detailContent.querySelector('[data-copy-port]');
    if (copyBtn) {
      copyBtn.addEventListener('click', function () {
        navigator.clipboard.writeText(String(p.port)).then(function () {
          showCopyToast(copyBtn);
        }).catch(function () {});
      });
    }
    const labelForm = detailContent.querySelector('[data-label-form]');
    if (labelForm) {
      labelForm.addEventListener('submit', function (e) {
        e.preventDefault();
        const input = labelForm.querySelector('[data-label-input]');
        window._portLightSaveLabel(p.port, input ? input.value : '');
      });
    }
    const labelInput = detailContent.querySelector('[data-label-input]');
    if (labelInput) {
      labelInput.addEventListener('input', function () {
        labelInput.setAttribute('data-dirty', 'true');
      });
      if (labelDirty && prevDraft != null) {
        labelInput.value = prevDraft;
        labelInput.setAttribute('data-dirty', 'true');
        if (keep === 'label' && prevStart != null) {
          try { labelInput.setSelectionRange(prevStart, prevEnd); } catch (e) {}
        }
      } else if (keep === 'label' && prevStart != null) {
        try { labelInput.setSelectionRange(prevStart, prevEnd); } catch (e) {}
      }
    }
    const focusEl = keep === 'close' ? closeBtn
      : keep === 'hide' ? hideBtn
      : keep === 'unhide' ? showBtn
      : keep === 'delete' ? delBtn
      : keep === 'copy' ? copyBtn
      : keep === 'label' ? labelInput
      : closeBtn;
    const isOverlay = (() => {
      try { return !!window.matchMedia('(max-width: 900px)').matches; }
      catch (e) { return false; }
    })();
    const activeEl = document.activeElement;
    const keepExternalFocus = !isOverlay && activeEl && (
      (activeEl.classList && activeEl.classList.contains('port-cell')) ||
      (activeEl.closest && activeEl.closest('.port-cell') === activeEl) ||
      activeEl.id === 'search'
    );
    if (keep && focusEl) focusEl.focus({ preventScroll: true });
    else if (opening && closeBtn && !detailPanel.contains(activeEl) && !keepExternalFocus) {
      closeBtn.focus({ preventScroll: true });
    }
  }

  export function closeDetail(skipHash) {
    const hostId = S.selectedHostId || S.focusHostId;
    if (S.selectedPort !== null) S.pendingGridFocus = { port: S.selectedPort, hostId: hostId };
    const wasOpen = !detailPanel.classList.contains('hidden') || S.selectedPort !== null;
    setDetailOpen(false);
    S.selectedPort = null;
    S.detailShownPort = null;
    shownDetail = null;
    S.portDetailGen += 1;
    if (wasOpen) detailContent.innerHTML = '';
    if (!skipHash && S.route.name === 'port') {
      location.hash = gridHash(hostId);
      return;
    }
    if (wasOpen && (S.currentData || hasPeers()) && S.route.name !== 'settings') render();
    applyPendingGridFocus();
  }

  export async function unlockHidden() {
    const password = document.getElementById('unhide-password').value;
    if (!password) return;
    const prevUnlock = S.hiddenUnlock;
    const prevShow = S.showHidden;
    S.hiddenUnlock = password;
    S.showHidden = true;
    const data = loadPorts
      ? await loadPorts({ isolated: true, hostId: 'local' })
      : await fetchHostOccupancy('local', { isolated: true }).then(function (r) { return r && r.ok ? r.data : null; });
    if (!data || (data.summary && data.summary.hidden_locked)) {
      S.hiddenUnlock = prevUnlock;
      S.showHidden = prevShow;
      if (!prevUnlock) sessionStorage.removeItem('port-light-hidden-unlock');
      const input = document.getElementById('unhide-password');
      const err = document.getElementById('unhide-error');
      if (input) {
        input.value = '';
        input.setAttribute('aria-invalid', 'true');
        input.focus();
      }
      if (err) {
        err.hidden = false;
        err.classList.remove('hidden');
        err.textContent = t(!data ? 'modal.unlockFailed' : 'modal.wrongPassword');
      }
      return;
    }
    sessionStorage.setItem('port-light-hidden-unlock', password);
    S.showHidden = true;
    if (hasPeers()) {
      if (!S.hostMaps.local) S.hostMaps.local = {};
      S.hostMaps.local.data = data;
      S.hostMaps.local.error = '';
      S.currentData = dataForHost(S.focusHostId) || null;
    } else {
      S.currentData = data;
      if (!S.hostMaps.local) S.hostMaps.local = {};
      S.hostMaps.local.data = data;
      S.hostMaps.local.error = '';
    }
    const followup = S.pendingAfterUnlock;
    S.pendingAfterUnlock = null;
    closeModals();
    document.getElementById('unhide-password').value = '';
    syncHiddenButton();
    saveView();
    if (tick) {
      await tick();
    } else if (loadPorts) {
      const refreshed = await loadPorts();
      if (hasPeers()) S.currentData = dataForHost(S.focusHostId) || null;
      else if (refreshed) S.currentData = refreshed;
    } else if (hasPeers()) {
      await Promise.all(listedHosts().map(async function (h) {
        const res = await fetchHostOccupancy(h.id);
        const cur = h.id === 'local'
          ? h
          : listedHosts().find(function (x) { return x && x.id === h.id; });
        if (!cur || cur.url !== h.url || cur.username !== h.username || !!cur.has_auth !== !!h.has_auth) return;
        if (res && !res.stale && res.ok && res.data) {
          if (!S.hostMaps[h.id]) S.hostMaps[h.id] = {};
          S.hostMaps[h.id].data = res.data;
          S.hostMaps[h.id].error = '';
        }
      }));
      S.currentData = dataForHost(S.focusHostId) || null;
    }
    if (followup) followup();
    else render();
    const focusKey = S.pendingUnlockFocus;
    S.pendingUnlockFocus = 'eye';
    let focusEl = unhideBtn;
    if (focusKey === 'chip') focusEl = document.querySelector('#filters [data-filter="hidden"]');
    else if (focusKey === 'stat') focusEl = document.querySelector('#summary button.stat[data-kind="hidden"]');
    if (focusEl) focusEl.focus({ preventScroll: true });
  }

  async function mutateDetail(url, opts, afterOk) {
    const port = S.selectedPort;
    const hostId = S.selectedHostId;
    try {
      const res = await api(url, opts);
      if (port !== S.selectedPort || hostId !== S.selectedHostId) return;
      if (res.status === 403 && S.meta.hidden_unlock_required) {
        S.pendingAfterUnlock = function () { mutateDetail(url, opts, afterOk); };
        openModal('unhide-modal');
        return;
      }
      if (!res.ok) { showDetailError(t('detail.actionFailed')); return; }
      await afterOk();
    } catch (err) {
      if (port === S.selectedPort && hostId === S.selectedHostId) showDetailError(t('detail.actionFailed'));
    }
  }

  function blockedByRemoteProvenance() {
    if (S.selectedHostId && S.selectedHostId !== 'local') return true;
    if (shownDetail && shownDetail.row && shownDetail.row._hostId && shownDetail.row._hostId !== 'local') return true;
    return false;
  }

  window._portLightHide = function (port) {
    if (blockedByRemoteProvenance()) return;
    return mutateDetail('/api/hidden/' + port, { method: 'POST' }, tick);
  };
  window._portLightUnhide = function (port) {
    if (blockedByRemoteProvenance()) return;
    return mutateDetail('/api/hidden/' + port, { method: 'DELETE' }, tick);
  };
  window._portLightDeleteManual = function (port) {
    if (blockedByRemoteProvenance()) return;
    if (!window.confirm(t('detail.deleteConfirm', { port: port }))) return;
    return mutateDetail('/api/manual-ports/' + port, { method: 'DELETE' }, function () {
      closeDetail();
      tick();
    });
  };
  window._portLightSaveLabel = function (port, label) {
    if (blockedByRemoteProvenance()) return;
    const rawLabel = String(label ?? '');
    return mutateDetail('/api/manual-ports/' + port, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label: rawLabel.trim().slice(0, 80) }),
    }, function () {
      const form = detailContent.querySelector('[data-label-form="' + String(port) + '"]');
      const input = form && form.getAttribute('data-label-host') === (S.selectedHostId || 'local')
        ? form.querySelector('[data-label-input]')
        : null;
      if (input && input.value === rawLabel) input.removeAttribute('data-dirty');
      if (tick) return tick();
    });
  };

  export async function addManualPort() {
    const port = parseInt(document.getElementById('add-port').value, 10);
    const label = document.getElementById('add-label').value.trim();
    const errEl = document.getElementById('add-error');
    function showAddError(msg) {
      if (!errEl) return;
      errEl.hidden = false;
      errEl.classList.remove('hidden');
      errEl.textContent = msg;
    }
    if (!port || port < 1 || port > 65535) {
      showAddError(t('modal.invalidPort'));
      return;
    }

    const res = await api('/api/manual-ports', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ port: port, label: label, machine: 'localhost' }),
    });
    if (res.status === 403 && S.meta.hidden_unlock_required) {
      S.pendingAfterUnlock = function () { addManualPort(); };
      openModal('unhide-modal');
      return;
    }
    if (!res.ok) {
      const body = await res.json().catch(function () { return {}; });
      showAddError(errorText(body, res.status) || t('modal.addFailed'));
      return;
    }

    closeModals();
    document.getElementById('add-port').value = '';
    document.getElementById('add-label').value = '';
    tick();
  }



  const HISTORY_STATE_KEYS = {
    used: 'status.used',
    configured: 'status.configured',
    free: 'status.free',
  };

  async function loadPortHistory(port, hostId, host) {
    try {
      const res = await api(portApiUrl(hostId, port) + '/history?hours=24');
      if (!res.ok) return;
      const body = await res.json();
      if (!host || S.selectedPort !== port || S.selectedHostId !== hostId
          || detailContent.querySelector('#detail-history') !== host
          || !body || typeof body !== 'object'
          || (body.port !== undefined && body.port !== port)
          || !Array.isArray(body.events)) return;
      if (!body.events.length) {
        host.innerHTML = '';
        host.hidden = true;
        host.setAttribute('hidden', '');
        return;
      }
      const loc = window.PortLightI18n ? PortLightI18n.locale() : undefined;
      const items = body.events.slice(-5).filter(ev => ev && typeof ev === 'object').map(function (ev) {
        const ts = Number(ev.ts);
        const dt = Number.isFinite(ts) ? new Date(ts * 1000) : null;
        const time = dt ? dt.toLocaleTimeString(loc, { hour: '2-digit', minute: '2-digit' }) : '';
        const iso = dt ? dt.toISOString() : '';
        const stateKey = typeof ev.state === 'string' && Object.hasOwn(HISTORY_STATE_KEYS, ev.state)
          ? HISTORY_STATE_KEYS[ev.state] : null;
        const stateText = stateKey ? t(stateKey) : String(ev.state || '');
        const who = (Array.isArray(ev.holders) && ev.holders.length)
          ? '<span class="history-holders">' + escapeHtml(ev.holders.join(', ')) + '</span>' : '';
        return '<div class="history-event"><time datetime="' + escapeHtml(iso) + '">' +
          escapeHtml(time) + '</time><span>' + escapeHtml(stateText) + '</span>' + who + '</div>';
      }).join('');
      if (!items) return;
      host.innerHTML = '<h3 class="history-title">' + escapeHtml(t('history.title')) + '</h3>' + items;
      host.hidden = false;
      host.removeAttribute('hidden');
    } catch (err) { /* history is best-effort */ }
  }
