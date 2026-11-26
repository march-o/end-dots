import { createServer } from 'node:https';
import { pathToFileURL } from 'node:url';

export const fixtureUrl = 'https://127.0.0.1:44673/chief-siri-fixture';
const endpoint = new URL(fixtureUrl);
const title = 'Chief Siri synthetic fixture';
const marker = 'Fixture ready';
const page = `<!doctype html><meta charset="utf-8"><title>${title}</title>`
  + `<main><h1>${title}</h1><p>${marker}</p></main>`;

export function isFixtureSnapshot(snapshot) {
  if (!Array.isArray(snapshot) || snapshot.length !== 1) return false;
  const [{ frameId, result }] = snapshot;
  return frameId === 0 && result?.url === fixtureUrl && result.title === title &&
    typeof result.text === 'string' && result.text.split('\n').includes(marker);
}

export function createFixture(tls) {
  return createServer(tls, (request, response) => {
    response.setHeader('Cache-Control', 'no-store');
    response.setHeader('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'; form-action 'none'");
    if (request.headers.host !== endpoint.host || request.url !== endpoint.pathname ||
        !['GET', 'HEAD'].includes(request.method)) {
      response.writeHead(404).end();
      return;
    }
    response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    response.end(request.method === 'HEAD' ? undefined : page);
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  // The owner supplies a PEM bundle for the fixture's IP using private stdin.
  // Never supply the OpenAI key to this fixture.
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const pem = Buffer.concat(chunks);
  const server = createFixture({ key: pem, cert: pem });
  server.listen(Number(endpoint.port), endpoint.hostname, () => process.stdout.write(`${fixtureUrl}\n`));
}
