import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { request } from 'node:https';
import test from 'node:test';
import { createFixture, fixtureUrl, isFixtureSnapshot } from '../../../.codex/chief-siri-fixture.mjs';

test('fixture HTTPS serves only the exact endpoint and never accepts a write', async t => {
  // OpenSSL reopens /dev/stdout, so give it a shell pipe rather than Node's socket.
  const pem = execFileSync('bash', ['-o', 'pipefail', '-c', 'openssl "$@" | cat', 'openssl',
    'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-noenc',
    '-days', '1', '-subj', '/CN=Chief Siri synthetic test',
    '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', '/dev/stdout', '-out', '/dev/stdout',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });
  const certificate = pem.toString().match(/-----BEGIN CERTIFICATE-----[\s\S]+?-----END CERTIFICATE-----/)[0];
  const endpoint = new URL(fixtureUrl);
  const server = createFixture({ key: pem, cert: certificate });
  // Use an ephemeral port so the test never claims the owner fixture port.
  server.listen(0, endpoint.hostname);
  t.after(() => new Promise(resolve => server.close(resolve)));
  await once(server, 'listening');

  function read({ path = endpoint.pathname, method = 'GET', host = endpoint.host } = {}) {
    return new Promise((resolve, reject) => {
      const client = request({
        hostname: endpoint.hostname, port: server.address().port,
        ca: certificate, path, method, headers: { Host: host },
      }, response => {
        response.setEncoding('utf8');
        let body = '';
        response.on('data', chunk => { body += chunk; });
        response.on('error', reject);
        response.on('end', () => resolve({ status: response.statusCode, headers: response.headers, body }));
      });
      client.on('error', reject);
      client.end();
    });
  }

  const page = await read();
  assert.equal(page.status, 200);
  assert.match(page.body, /<p>Fixture ready<\/p>/);
  assert.equal(page.headers['cache-control'], 'no-store');
  assert.match(page.headers['content-security-policy'], /form-action 'none'/);
  assert.equal((await read({ method: 'HEAD' })).body, '');
  for (const options of [
    { path: '/' }, { path: endpoint.pathname + '?extra' }, { method: 'POST' }, { host: endpoint.hostname },
  ]) {
    assert.equal((await read(options)).status, 404);
  }
});

test('fixture verification requires the exact top-level URL and marker', () => {
  const snapshot = { frameId: 0, result: {
    url: fixtureUrl, title: 'Chief Siri synthetic fixture', text: 'Chief Siri synthetic fixture\n\nFixture ready',
  } };
  assert.equal(isFixtureSnapshot([snapshot]), true);
  assert.equal(isFixtureSnapshot([{ ...snapshot, frameId: 1 }]), false);
  assert.equal(isFixtureSnapshot([{ ...snapshot, result: { ...snapshot.result, url: 'chrome-error://chromewebdata/' } }]), false);
  assert.equal(isFixtureSnapshot([{ ...snapshot, result: { ...snapshot.result, text: '' } }]), false);
});
