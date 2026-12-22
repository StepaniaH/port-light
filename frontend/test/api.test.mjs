import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import './helpers/env.mjs';

const version = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8').match(/\?v=(\d+)/)[1];
const { S } = await import('../js/state.js?v=' + version);
const { fetchPorts, fetchHostOccupancy, fetchHostHealth, pruneHostRequests } = await import('../js/api.js?v=' + version);

test('304 retains its body when the app discarded the earlier poll', async () => {
  S.rangeStart = 42000;
  S.rangeEnd = 42010;
  const data = { ports: [{ port: 42000, status: 'used' }] };
  globalThis.fetch = async () => new Response(JSON.stringify(data), { headers: { etag: '"new"' } });
  await fetchPorts(); // A superseded app refresh can discard this result.
  globalThis.fetch = async (_url, opts) => {
    assert.equal(opts.headers['If-None-Match'], '"new"');
    return new Response(null, { status: 304 });
  };
  assert.deepEqual((await fetchPorts()).data, data);
  assert.deepEqual((await fetchPorts()).data, data);
});

test('unlock aborts a pending poll and does not reuse its conditional cache', async () => {
  S.rangeStart = 42100;
  globalThis.fetch = async (_url, opts) => new Promise((_resolve, reject) => {
    opts.signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
  });
  const pending = fetchPorts();
  globalThis.fetch = async (_url, opts) => {
    assert.equal(opts.headers['If-None-Match'], undefined);
    return new Response('{"ports":[]}', { headers: { etag: '"unlocked"' } });
  };
  await fetchPorts({ isolated: true });
  assert.equal((await pending).stale, true);
  assert.equal((await fetchPorts()).ok, true);
});

test('failed isolated unlock probe preserves the conditional poll ETag and cached body', async () => {
  S.rangeStart = 42200;
  S.rangeEnd = 42210;
  S.showHidden = false;
  S.hiddenUnlock = '';
  const cached = { ports: [{ port: 42200, status: 'used' }], summary: { hidden_locked: true } };
  globalThis.fetch = async () => new Response(JSON.stringify(cached), { headers: { etag: '"poll-etag"' } });
  await fetchPorts();

  S.showHidden = true;
  S.hiddenUnlock = 'wrong-password';
  globalThis.fetch = async (_url, opts) => {
    assert.equal(opts.headers['If-None-Match'], undefined);
    assert.equal(opts.headers['X-Hidden-Unlock'], 'wrong-password');
    return new Response(JSON.stringify({ ports: [], summary: { hidden_locked: true } }), {
      headers: { etag: '"probe-etag"' },
    });
  };
  await fetchPorts({ isolated: true });

  S.showHidden = false;
  S.hiddenUnlock = '';
  let seenIfNoneMatch = null;
  globalThis.fetch = async (_url, opts) => {
    seenIfNoneMatch = opts.headers['If-None-Match'];
    return new Response(null, { status: 304 });
  };
  const resumed = await fetchPorts();
  assert.equal(seenIfNoneMatch, '"poll-etag"');
  assert.equal(resumed.unchanged, true);
  assert.deepEqual(resumed.data, cached);
});

test('fetchHostOccupancy stamps non-enumerable _hostId and pruneHostRequests aborts/evicts removed hosts', async () => {
  const peerId = 'deadbeef00112233';
  const prevCatalog = S.hostCatalog;
  try {
    S.hostCatalog = { local: { id: 'local', name: 'Hub', local: true }, peers: [{ id: peerId, name: 'Peer' }] };
    const peerBody = { ports: [{ port: 8080, status: 'used', process: 'caddy' }], summary: { scan_complete: true } };
    globalThis.fetch = async () => new Response(JSON.stringify(peerBody), { headers: { etag: '"peer-1"' } });
    const res = await fetchHostOccupancy(peerId);
    assert.equal(res.ok, true);
    assert.equal(res.data._hostId, peerId);
    assert.equal(res.data.ports[0]._hostId, peerId);
    assert.deepEqual(res.data, peerBody, 'non-enumerable _hostId preserves deepEqual');
    assert.equal(JSON.stringify(res.data), JSON.stringify(peerBody), 'non-enumerable _hostId preserves JSON');

    // Start in-flight occupancy + health requests for peerId and prune peerId -> must abort both and drop ETag cache.
    let aborted = false;
    let healthAborted = false;
    globalThis.fetch = async (_url, opts) => new Promise((_resolve, reject) => {
      opts.signal.addEventListener('abort', () => {
        if (String(_url).endsWith('/health')) healthAborted = true;
        else aborted = true;
        reject(new DOMException('Aborted', 'AbortError'));
      });
    });
    const inflight = fetchHostOccupancy(peerId);
    const inflightHealth = fetchHostHealth(peerId);
    pruneHostRequests(new Set(['local']), { resetLocal: true });
    assert.equal(aborted, true);
    assert.equal(healthAborted, true);
    assert.equal((await inflight).stale, true);
    assert.equal(await inflightHealth, null);

    // Subsequent local fetch after resetLocal:true must not send stale If-None-Match header.
    let seenLocalHeader;
    globalThis.fetch = async (_url, opts) => {
      seenLocalHeader = opts.headers['If-None-Match'];
      return new Response(JSON.stringify({ ports: [], summary: { scan_complete: true } }));
    };
    const localRes = await fetchPorts();
    assert.equal(seenLocalHeader, undefined);
    assert.equal(localRes.data._hostId, 'local');
  } finally {
    S.hostCatalog = prevCatalog;
  }
});
