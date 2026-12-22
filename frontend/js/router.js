/* Hash router: #/, #/settings/:panel(/:analysisSection), #/port/:n, #/h/:host(/port/:n). */

import { S, SETTINGS_PANELS } from './state.js?v=137';
import { settingsBtn, appEl, syncHeaderHeight } from './dom.js?v=137';
import { hostById, hasPeers, usesFocusedHostView } from './hosts.js?v=137';
import { applyPendingGridFocus, syncAddButton } from './grid.js?v=137';
import { closeDetail, showPortDetail } from './detail.js?v=137';


  export function parseHash(hash) {
    const raw = String(hash || '#/').replace(/^#\/?/, '');
    const parts = raw.split('/').filter(Boolean);
    if (parts[0] === 'settings') {
      let section = parts[1];
      if (SETTINGS_PANELS.indexOf(section) < 0) {
        section = S.route.name === 'settings' && S.settingsPanel ? S.settingsPanel : 'appearance';
      }
      if (section === 'analysis') {
        const analysisSection = parts.length === 3 && /^[a-z][a-z0-9-]{0,39}$/.test(parts[2]) ? parts[2] : undefined;
        return analysisSection ? { name: 'settings', section, analysisSection } : { name: 'settings', section };
      }
      return { name: 'settings', section: section };
    }
    if (parts[0] === 'manage') return { name: 'manage', section: ['conflicts', 'reservations', 'rules'].includes(parts[1]) ? parts[1] : 'conflicts' };
    if (parts[0] === 'doctor') return { name: 'doctor' };
    if (parts[0] === 'workspace' && /^[a-z][a-z0-9-]{0,39}$/.test(parts[1] || '')) {
      if (parts.length === 2) return { name: 'workspace', key: parts[1] };
      const port = Number(parts[3]);
      if (parts.length === 4 && parts[2] === 'port' && /^\d+$/.test(parts[3]) && port >= 1 && port <= 65535) {
        return { name: 'workspace', key: parts[1], port };
      }
      return { name: 'grid', hostId: 'local' };
    }
    let hostId = 'local';
    let rest = parts;
    if (parts[0] === 'h' && parts[1]) {
      hostId = parts[1];
      rest = parts.slice(2);
      if (hostId !== 'local' && !/^[a-z0-9]{8,16}$/.test(hostId)) hostId = 'local';
    }
    if (rest[0] === 'port' && /^\d+$/.test(rest[1] || '')) {
      const n = parseInt(rest[1], 10);
      if (n >= 1 && n <= 65535) return { name: 'port', port: n, hostId: hostId };
    }
    return { name: 'grid', hostId: hostId };
  }

  function replaceHash(want) {
    if ((location.hash || '') === want) return;
    if (typeof history !== 'undefined' && history && typeof history.replaceState === 'function') {
      history.replaceState(null, '', want);
    } else {
      location.hash = want;
    }
  }

  export function parseRoute() {
    return parseHash(location.hash);
  }

  export function applyRoute({ render, refresh, settingsPage, doctorPage, managementPage, workspacePage }) {
    const parsed = parseRoute();
    const unknownHost = !!(
      (parsed.name === 'grid' || parsed.name === 'port') &&
      parsed.hostId &&
      parsed.hostId !== 'local' &&
      !hostById(parsed.hostId)
    );
    const next = unknownHost ? { name: 'grid', hostId: 'local' } : parsed;
    const prev = S.route.name;
    const previousPanel = S.settingsPanel;
    const previousHostId = S.focusHostId;
    S.route = next;
    const onSettings = S.route.name === 'settings';
    const onDoctor = S.route.name === 'doctor';
    const onManage = S.route.name === 'manage';
    const onExtension = S.route.name === 'workspace';
    const onWorkspace = onSettings || onDoctor || onManage || onExtension;
    if (!onSettings && prev === 'settings') settingsPage?.close?.();
    document.getElementById('view-workspace')?.classList.toggle('hidden', !onExtension);
    if (!onExtension) workspacePage?.close();
    for (const link of document.querySelectorAll('#ui-links a')) {
      const active = onExtension && link.getAttribute('href') === '#/workspace/' + S.route.key;
      link.classList.toggle('active', active);
      if (active) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    const manageView = document.getElementById('view-manage');
    if (manageView) manageView.classList.toggle('hidden', !onManage);
    document.getElementById('view-grid').classList.toggle('hidden', onWorkspace);
    document.getElementById('view-settings').classList.toggle('hidden', !onSettings);
    document.getElementById('view-doctor').classList.toggle('hidden', !onDoctor);
    appEl.classList.toggle('page-settings', onWorkspace);
    settingsBtn.classList.toggle('active', onSettings || onDoctor);
    settingsBtn.setAttribute('aria-current', (onSettings || onDoctor) ? 'page' : 'false');
    document.getElementById('btn-refresh').hidden = onSettings || onDoctor || onExtension;
    const manageButton = document.getElementById('btn-manage');
    manageButton?.classList.toggle('active', onManage);
    for (const link of document.querySelectorAll('#port-menu a')) {
      const current = onManage && link.getAttribute('href') === '#/manage/' + S.route.section;
      if (current) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    syncHeaderHeight();
    if (onExtension) {
      S.pendingGridFocus = null;
      closeDetail(true);
      workspacePage?.open(S.route);
      return;
    }
    if (onManage) {
      S.focusHostId = 'local';
      syncAddButton();
      S.pendingGridFocus = null;
      closeDetail(true);
      managementPage.open(S.route.section);
      return;
    }
    if (onSettings) {
      S.pendingGridFocus = null;
      closeDetail(true);
      S.settingsPanel = S.route.section || 'appearance';
      const want = '#/settings/' + S.settingsPanel +
        (S.settingsPanel === 'analysis' && S.route.analysisSection ? '/' + S.route.analysisSection : '');
      replaceHash(want);
      if (prev === 'settings') {
        settingsPage.show(S.settingsPanel, previousPanel !== S.settingsPanel);
        return;
      }
      settingsPage.open(S.settingsPanel);
      return;
    }
    if (onDoctor) {
      S.pendingGridFocus = null;
      closeDetail(true);
      if (prev !== 'doctor') doctorPage.open();
      return;
    }
    if (['settings', 'doctor', 'manage', 'workspace'].includes(prev)) refresh();
    const resolvedHostId = S.route.hostId && hostById(S.route.hostId) ? S.route.hostId : 'local';
    if (unknownHost) {
      replaceHash('#/');
    } else if (resolvedHostId === 'local' && String(location.hash || '').startsWith('#/h/')) {
      replaceHash(S.route.name === 'port' ? '#/port/' + S.route.port : '#/');
    }
    S.focusHostId = resolvedHostId;
    if (usesFocusedHostView() && S.focusHostId !== previousHostId) refresh();
    if (S.route.name === 'port') {
      S.selectedPort = S.route.port;
      S.selectedHostId = resolvedHostId;
      S.focusHostId = resolvedHostId;
      if (S.currentData || hasPeers()) render();
      else showPortDetail(S.route.port);
      return;
    }
    if (unknownHost) S.selectedHostId = 'local';
    closeDetail(true);
    if (unknownHost || S.currentData || hasPeers() || ['settings', 'doctor', 'manage', 'workspace'].includes(prev)) render();
    applyPendingGridFocus();
  }
