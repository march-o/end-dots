import { createHash } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { fixtureUrl, isFixtureSnapshot } from './chief-siri-fixture.mjs';

const worktree = join(homedir(), '.config/dotfiles-worktrees/chief-chrome-siri');
if (await realpath(process.cwd()) !== worktree || import.meta.dirname !== join(worktree, '.codex')) {
  throw Error('Chief Chrome is scoped to the dedicated desktop worktree');
}

const release = '4a1189d1a968330d3a384cc63bdbf099b227dc7680647fb546684099e185763f';
const runtime = join(homedir(), '.local/share/chrome-control/releases', release);
const current = join(homedir(), '.local/share/chrome-control/current');
const desktopLibrary = join(homedir(), '.local/share/ash-worker-tools/releases',
  '0b2cf970a2ce11b915e1e69a1c3fdc6efb0b004f8fb9795eec677138d03e142f', 'runtime.mjs');
const desktopHash = '3be4b1ab0daff40ed4843a3be1e9cb3a526ff1482d18354aafdc48d4922b50b1';
if (createHash('sha256').update(await readFile(desktopLibrary)).digest('hex') !== desktopHash) {
  throw Error('Vetted desktop capability digest mismatch');
}
// Import the published capability exports only. The worker plugin and RPC runner are never started.
const { desktopNative, desktopLease } = await import(pathToFileURL(desktopLibrary));
const { bridgeRequest } = await import(pathToFileURL(join(runtime, 'lib/client.mjs')));
const { createChrome } = await import(pathToFileURL(join(runtime, 'lib/chrome.mjs')));
const { createChromeNative } = await import(pathToFileURL(join(runtime, 'lib/native.mjs')));
const chrome = createChrome({ native: createChromeNative({ desktop: desktopNative }) });
const profile = 'personal';
const workflow = 'workflow.prepare_page';
// A supplied URL is private registration configuration, never model input.
// The activation registration deliberately has no approved HTTPS fixture bound.
const fixture = process.argv[2];
if (fixture !== undefined && fixture !== fixtureUrl) {
  throw Error('Only the exact Chief Siri synthetic HTTPS fixture can be registered');
}
let attempted = false;

async function checkRelease() {
  if (await realpath(current) !== runtime) throw Error('The pinned Chrome Control release is inactive');
}

async function bridgeStatus() {
  await checkRelease();
  const status = await bridgeRequest({ action: 'status', profile });
  if (status.ok !== true) throw Error('Personal Chrome Control status is unavailable');
  const selected = status.profiles?.[profile];
  return { profile, connected: selected?.connected === true, protocolVersion: selected?.protocolVersion ?? null,
    implementationVersion: selected?.implementationVersion ?? null };
}

async function lockedDesktop() {
  const session = await desktopNative.hiddenBrowserReady();
  if (session.locked !== true || session.displaysOn !== false) throw Error('The desktop must already be locked with displays off');
  const read = operation => desktopNative.hyprRead(operation, { instanceId: session.instance },
    desktopNative.graphicalEnvironment(session.environment));
  const [monitors, workspace, focus] = await Promise.all(['monitors', 'activeworkspace', 'activewindow'].map(read));
  if (monitors.length !== 1 || monitors[0].name !== 'DP-1' || monitors[0].dpmsStatus !== false || monitors[0].specialWorkspace?.id !== 0) {
    throw Error('The verified DP-1 Off desktop layout is required');
  }
  if (!Number.isInteger(workspace.id) || !/^0x[0-9a-f]+$/i.test(focus.address ?? '')) throw Error('Desktop focus or workspace is unknown');
  return { instance: session.instance, workspace: workspace.id, focus: focus.address };
}

async function prepare() {
  if (!fixture) throw Error('No approved HTTPS fixture is bound to this registration');
  if (attempted) throw Error('The one-shot preparation was already attempted');
  return desktopLease(workflow, async () => {
    const bridge = await bridgeStatus();
    if (!bridge.connected || bridge.protocolVersion !== 2 || bridge.implementationVersion !== '1.2.0') {
      throw Error('The compatible personal Chrome extension is disconnected');
    }
    const before = await lockedDesktop();
    attempted = true;
    process.env.ASH_CHROME_ALLOW_LOCKED_LAUNCH = '1';
    try {
      const result = await chrome.call(workflow, { profile, url: fixture, workspaceLabel: 'chief-siri-fixture' });
      const after = await lockedDesktop();
      if (JSON.stringify(before) !== JSON.stringify(after) || !result.handle?.capability ||
          !isFixtureSnapshot(result.snapshot)) throw Error('Desktop, signed ownership, or fixture verification failed');
      return { outcome: result.outcome, verified: result.verified, handle: result.handle };
    } catch {
      throw Error('Preparation did not verify. Treat the effect as uncertain and inspect before any retry');
    } finally {
      delete process.env.ASH_CHROME_ALLOW_LOCKED_LAUNCH;
    }
  });
}

const inputSchema = { type: 'object', properties: {}, additionalProperties: false };
const tools = [
  { name: 'status', description: 'Read the scoped personal Chrome Control bridge and registration status.', inputSchema },
  { name: 'prepare_page', description: 'Run Chrome Control workflow.prepare_page for the single preapproved HTTPS fixture. Requires locked DP-1 Off and a connected personal bridge.', inputSchema },
];
const result = (value, isError = false) => ({ content: [{ type: 'text', text: JSON.stringify(value) }], isError });
const send = message => process.stdout.write(`${JSON.stringify(message)}\n`);
for await (const line of createInterface({ input: process.stdin })) {
  let request;
  try { request = JSON.parse(line); } catch { send({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Invalid JSON' } }); continue; }
  const { id, method, params } = request ?? {};
  if (id === undefined) continue;
  const respond = value => send({ jsonrpc: '2.0', id, result: value });
  if (method === 'initialize') {
    const version = params?.protocolVersion;
    respond({ protocolVersion: ['2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'].includes(version) ? version : '2025-03-26',
      capabilities: { tools: {} }, serverInfo: { name: 'chief-chrome', version: '1.0.0' } });
  } else if (method === 'ping') respond({});
  else if (method === 'tools/list') respond({ tools });
  else if (method === 'tools/call') {
    try {
      const args = params?.arguments ?? {};
      if (typeof args !== 'object' || Array.isArray(args) || Object.keys(args).length) throw Error('This server accepts no tool arguments');
      if (params?.name === 'status') respond(result({ ...await bridgeStatus(), release, workflow, fixtureBound: Boolean(fixture) }));
      else if (params?.name === 'prepare_page') respond(result(await prepare()));
      else throw Error('Unknown tool');
    } catch (error) { respond(result({ error: error.message }, true)); }
  } else send({ jsonrpc: '2.0', id, error: { code: -32601, message: 'Unknown method' } });
}
