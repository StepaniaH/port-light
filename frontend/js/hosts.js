/* Host catalog, occupancy selectors, and route URLs. */

import { S } from './state.js?v=137';
import { t } from './text.js?v=137';
import { usesFocusedFleet } from './fleet.js?v=137';

  let hostRequestPruner = null;
  export function registerHostRequestPruner(fn) {
    hostRequestPruner = typeof fn === 'function' ? fn : null;
  }
  export function stampHostProvenance(payload, hostId) {
    if (!payload || typeof payload !== 'object') return payload;
    const owner = hostId || 'local';
    if (Object.isExtensible(payload)) {
      Object.defineProperty(payload, '_hostId', {
        value: owner,
        configurable: true,
        enumerable: false,
      });
    }
    if (Array.isArray(payload.ports)) {
      for (let i = 0; i < payload.ports.length; i++) {
        const row = payload.ports[i];
        if (row && typeof row === 'object' && Object.isExtensible(row)) {
          Object.defineProperty(row, '_hostId', {
            value: owner,
            configurable: true,
            enumerable: false,
          });
        }
      }
    }
    return payload;
  }
  function isForHost(obj, id) {
    return !!(obj && (!obj._hostId || obj._hostId === id));
  }
  export function hasPeers() {
    return !!(S.hostCatalog.peers && S.hostCatalog.peers.length);
  }
  export function listedHosts() {
    const local = S.hostCatalog.local || { id: 'local', name: '', local: true };
    return [local].concat(S.hostCatalog.peers || []);
  }
  export function usesFocusedHostView() {
    return usesFocusedFleet(S.settings.host_layout);
  }
  export function displayedHosts() {
    const hosts = listedHosts();
    if (!usesFocusedHostView()) return hosts;
    return [hostById(S.focusHostId) || hosts[0]];
  }
  export function hostById(id) {
    const hosts = listedHosts();
    for (let i = 0; i < hosts.length; i++) {
      if (hosts[i].id === id) return hosts[i];
    }
    return null;
  }
  export function hostName(id) {
    const row = hostById(id);
    const name = (row && row.name) || id || t('hosts.thisMachine');
    return window.PortLightI18n?.sampleText ? window.PortLightI18n.sampleText(name) : name;
  }
  export function occupancyUrl(hostId) {
    const q = 'range_start=' + S.rangeStart + '&range_end=' + S.rangeEnd + '&include_hidden=' + S.showHidden;
    if (!hasPeers() && hostId === 'local') return '/api/ports?' + q;
    return '/api/hosts/' + encodeURIComponent(hostId) + '/ports?' + q;
  }
  export function portApiUrl(hostId, port) {
    if (!hasPeers() && hostId === 'local') return '/api/ports/' + port;
    return '/api/hosts/' + encodeURIComponent(hostId || 'local') + '/ports/' + port;
  }
  export function gridHash(hostId) {
    hostId = hostId || S.focusHostId;
    if (!hasPeers() || hostId === 'local') return '#/';
    return '#/h/' + hostId;
  }
  export function portHash(hostId, port) {
    hostId = hostId || S.selectedHostId || S.focusHostId;
    if (!hasPeers() || hostId === 'local') return '#/port/' + port;
    return '#/h/' + hostId + '/port/' + port;
  }
  export function dataForHost(hostId) {
    const targetId = hostId || 'local';
    if (hasPeers()) {
      return (S.hostMaps[targetId] && isForHost(S.hostMaps[targetId].data, targetId))
        ? S.hostMaps[targetId].data
        : null;
    }
    if (targetId !== 'local') return null;
    if (isForHost(S.currentData, 'local')) return S.currentData;
    if (S.hostMaps.local && isForHost(S.hostMaps.local.data, 'local')) return S.hostMaps.local.data;
    return null;
  }
  function peerEndpointKey(peer) {
    if (!peer || typeof peer !== 'object') return '';
    return String(peer.url || '') + '\0' + String(peer.username || '') + '\0' + (peer.has_auth ? '1' : '0');
  }
  export function reconcileHostCatalog(nextCatalog) {
    const prevCatalog = S.hostCatalog || {};
    const prevPeers = Array.isArray(prevCatalog.peers) ? prevCatalog.peers : [];
    const prevEndpointById = new Map();
    for (let i = 0; i < prevPeers.length; i++) {
      const p = prevPeers[i];
      if (p && p.id) prevEndpointById.set(p.id, peerEndpointKey(p));
    }
    const catalog = nextCatalog && typeof nextCatalog === 'object'
      ? {
        local: nextCatalog.local || prevCatalog.local || { id: 'local', name: '', description: '', local: true },
        peers: Array.isArray(nextCatalog.peers) ? nextCatalog.peers : [],
        readonly: !!nextCatalog.readonly,
        max_peers: Number(nextCatalog.max_peers) || Number(prevCatalog.max_peers) || 32,
      }
      : { local: { id: 'local', name: '', description: '', local: true }, peers: [], readonly: false, max_peers: 32 };
    const hadPeers = hasPeers();
    const prevFocus = S.focusHostId || 'local';
    S.hostCatalog = catalog;
    const nowHasPeers = hasPeers();
    const allowedIds = new Set(['local']);
    const unchangedIds = new Set(['local']);
    for (let i = 0; i < catalog.peers.length; i++) {
      const p = catalog.peers[i];
      if (!p || !p.id) continue;
      allowedIds.add(p.id);
      if (prevEndpointById.has(p.id) && prevEndpointById.get(p.id) === peerEndpointKey(p)) {
        unchangedIds.add(p.id);
      }
    }
    if (S.hostMaps) {
      Object.keys(S.hostMaps).forEach(function (id) {
        if (!unchangedIds.has(id)) delete S.hostMaps[id];
      });
    }
    if (S.hostRetrying) {
      Object.keys(S.hostRetrying).forEach(function (id) {
        if (!unchangedIds.has(id)) delete S.hostRetrying[id];
      });
    }
    if (S.lockedHitCache) {
      Object.keys(S.lockedHitCache).forEach(function (key) {
        const hostPrefix = key.split(':')[0];
        if (!unchangedIds.has(hostPrefix)) delete S.lockedHitCache[key];
      });
    }
    if (S.lockedHitInflight) {
      Object.keys(S.lockedHitInflight).forEach(function (key) {
        const hostPrefix = key.split(':')[0];
        if (!unchangedIds.has(hostPrefix)) delete S.lockedHitInflight[key];
      });
    }
    if (hostRequestPruner) {
      hostRequestPruner(unchangedIds, { resetLocal: hadPeers !== nowHasPeers });
    }
    if (!allowedIds.has(S.focusHostId)) {
      S.focusHostId = 'local';
    }
    if (!allowedIds.has(S.selectedHostId)) {
      S.selectedHostId = 'local';
      S.selectedPort = null;
      S.detailShownPort = null;
      S.portDetailGen = (S.portDetailGen || 0) + 1;
    } else if (!unchangedIds.has(S.selectedHostId)) {
      S.detailShownPort = null;
      S.portDetailGen = (S.portDetailGen || 0) + 1;
    }
    if (
      hadPeers ||
      prevFocus !== S.focusHostId ||
      (S.currentData && S.currentData._hostId && S.currentData._hostId !== (S.focusHostId || 'local'))
    ) {
      S.currentData = null;
    }
    S.currentData = dataForHost(S.focusHostId) || null;
    S.occupancyKey = '';
    return catalog;
  }
  function detailPeerSlice(hostId, portNum) {
    const m = S.hostMaps[hostId];
    if (!m) return null;
    const data = m.data;
    const summary = data && data.summary;
    const match = data && Array.isArray(data.ports)
      ? data.ports.find(function (r) { return r && r.port === portNum; }) || null
      : null;
    const hiddenOcc = summary && Array.isArray(summary.hidden_occupancy)
      ? summary.hidden_occupancy.find(function (r) { return r && r.port === portNum; }) || null
      : null;
    const hiddenListed = !!(summary && Array.isArray(summary.hidden_ports) && summary.hidden_ports.indexOf(portNum) >= 0);
    return {
      id: hostId,
      error: m.error || '',
      loaded: !!data,
      scan_complete: summary ? summary.scan_complete : null,
      stale: !!(summary && summary.stale),
      hidden_locked: !!(summary && summary.hidden_locked),
      hidden_listed: hiddenListed,
      hidden_occ: hiddenOcc,
      locked_hit: S.lockedHitCache[hostId + ':' + portNum] || '',
      match: match,
    };
  }
  export function occupancyFingerprint() {
    if (!hasPeers()) {
      const localData = dataForHost('local');
      if (!localData) return '';
      return JSON.stringify({ ports: localData.ports, summary: localData.summary });
    }
    const visible = displayedHosts();
    const boards = visible.map(function (h) {
      const m = S.hostMaps[h.id] || {};
      return {
        id: h.id,
        ports: m.data && m.data.ports,
        summary: m.data && m.data.summary,
        error: m.error || '',
        scanners: m.scanners || null,
      };
    });
    if (usesFocusedHostView()) {
      const tabErrors = listedHosts().map(function (h) {
        return (S.hostMaps[h.id] && S.hostMaps[h.id].error) || '';
      });
      if (S.selectedPort !== null) {
        const shownIds = new Set(visible.map(function (h) { return h.id; }));
        const detailPeers = listedHosts()
          .filter(function (h) { return !shownIds.has(h.id); })
          .map(function (h) { return detailPeerSlice(h.id, S.selectedPort); });
        return JSON.stringify({ boards: boards, tabErrors: tabErrors, detailPort: S.selectedPort, detailPeers: detailPeers });
      }
      return JSON.stringify({ boards: boards, tabErrors: tabErrors });
    }
    return JSON.stringify(boards);
  }
