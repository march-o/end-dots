// Evidence probe for the retained and activated locked-browser contracts. Run with
// node --test sdata/dist-arch/tests/probe-chrome-control-locked-prepare.mjs
// A passing case reproduces a gap. No live browser or desktop is contacted.
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import test from 'node:test';
import { fixtureUrl, isFixtureSnapshot } from '../../../.codex/chief-siri-fixture.mjs';

test('installed Chrome Control locked preparation evidence', async t => {
  const root = await mkdtemp(join(tmpdir(), 'chief-chrome-contract-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const data = join(root, 'chrome-data');
  const launcher = join(root, 'fixture-launcher');
  const profiles = join(root, 'profiles.json');
  Object.assign(process.env, {
    TMPDIR: root,
    ASH_CHROME_DATA_DIR: data,
    ASH_CHROME_BINARY: launcher,
    ASH_CHROME_PROFILES_FILE: profiles,
    ASH_CHROME_ALLOW_LOCKED_LAUNCH: '1',
  });
  await mkdir(data);
  await writeFile(launcher, '#!/bin/sh\n: > "$FIXTURE_LAUNCH_MARKER"\n', { mode: 0o700 });
  await writeFile(profiles, JSON.stringify({ schemaVersion: 1, profiles: { personal: { directory: 'Default' } } }));
  await writeFile(join(data, 'Local State'), JSON.stringify({ profile: { info_cache: { Default: {} } } }));

  const releases = join(homedir(), '.local/share/chrome-control/releases');
  async function load(release) {
    const lib = join(releases, release, 'lib');
    const { createChrome } = await import(pathToFileURL(join(lib, 'chrome.mjs')));
    const { createChromeNative } = await import(pathToFileURL(join(lib, 'native.mjs')));
    return { createChrome, createChromeNative };
  }
  const prior = await load('afc38ab6be444a894bcb4ae6d5a5387d626325c3538cebda05d2d46c3c051d98');
  const candidate = await load('4a1189d1a968330d3a384cc63bdbf099b227dc7680647fb546684099e185763f');
  const prepare = { profile: 'personal', url: fixtureUrl, workspaceLabel: 'chief-siri-fixture' };
  const fixtureSnapshot = [{ frameId: 0, result: {
    url: fixtureUrl, title: 'Chief Siri synthetic fixture', text: 'Chief Siri synthetic fixture\n\nFixture ready',
  } }];

  function fixture(name, { wake = false, wrongPlacement = false, visibleAfterRule = false }, libraries = prior) {
    const launchMarker = join(root, name);
    const launched = () => existsSync(launchMarker);
    const snapshots = [];
    const powerSamples = [];
    let initialTitle;
    let workspace;
    let ruleRemoved = false;
    const desktop = {
      hiddenBrowserReady: async () => {
        const displaysOn = wake && launched();
        powerSamples.push(displaysOn);
        return { locked: true, displaysOn, instance: 'fixture', environment: {} };
      },
      sessionReady: async () => { throw Error('UI unavailable: session is locked'); },
      graphicalEnvironment: () => ({ FIXTURE_LAUNCH_MARKER: launchMarker }),
      hyprInstance: async () => 'fixture',
      hyprRead: async operation => {
        switch (operation) {
          case 'clients':
            return launched() ? [{ address: '0x22', initialTitle, workspace: { name: wrongPlacement ? '1' : workspace } }] : [];
          case 'activewindow': return { address: '0x11' };
          case 'activeworkspace': return { id: 1, name: '1' };
          case 'monitors':
            return [{ name: 'DP-1', dpmsStatus: wake && launched(), specialWorkspace: { name: ruleRemoved && visibleAfterRule ? workspace : '' } }];
          default: throw Error('Unexpected compositor read');
        }
      },
      raw: async (_command, args) => {
        const expression = args.at(-1);
        if (expression.includes('hl.window_rule')) {
          assert.equal(launched(), false);
          initialTitle = expression.match(/initial_title = "\^(.*?)\$"/)[1];
          workspace = expression.match(/workspace = "(.*?) silent"/)[1];
          assert.match(expression, /no_initial_focus = true/);
        } else {
          assert.match(expression, /set_enabled\(false\)/);
          ruleRemoved = true;
        }
        return 'ok';
      },
    };
    const bridge = async input => {
      assert.equal(input.profile, 'personal');
      if (input.action === 'list') return { ok: true, profile: 'personal', result: launched() ? [{ id: 7, tabs: [{ id: 8 }] }] : [] };
      assert.equal(input.action, 'snapshot');
      snapshots.push({ signed: Boolean(input.handle?.capability), visible: ruleRemoved && visibleAfterRule });
      return { ok: true, profile: 'personal', result: fixtureSnapshot };
    };
    const native = libraries.createChromeNative({ desktop, bridge });
    const chrome = libraries.createChrome({ native });
    return { prepare: () => chrome.call('workflow.prepare_page', prepare), native, launched, powerSamples, snapshots };
  }

  await t.test('DP-1 turns on during mapping and preparation still reports verified', async () => {
    const run = fixture('wake', { wake: true });
    const result = await run.prepare();
    assert.deepEqual(run.powerSamples, [false, true]);
    assert.equal(result.verified, true);
  });

  await t.test('a visible placement is detected only after launcher invocation', async () => {
    const run = fixture('wrong-placement', { wrongPlacement: true });
    await assert.rejects(run.prepare, { uncertain: true, message: /did not land in hidden/ });
    assert.equal(run.launched(), true);
    assert.deepEqual(run.snapshots, []);
  });

  await t.test('the workflow snapshot omits the signed handle and reads a newly visible workspace', async () => {
    const run = fixture('visible-after-rule', { visibleAfterRule: true });
    const result = await run.prepare();
    assert.equal(result.verified, true);
    assert.ok(result.handle.capability);
    assert.deepEqual(run.snapshots, [{ signed: false, visible: true }]);
    await assert.rejects(run.native('snapshot', { profile: 'personal', tabId: result.handle.tabId, handle: result.handle }), /workspace is visible/);
    assert.equal(run.snapshots.length, 1);
  });

  await t.test('candidate stops on display wake and takes no snapshot', async () => {
    const run = fixture('candidate-wake', { wake: true }, candidate);
    await assert.rejects(run.prepare, { uncertain: true, message: /Display power changed/ });
    assert.deepEqual(run.snapshots, []);
  });

  await t.test('candidate binds its initial snapshot to signed ownership and refuses a visible workspace', async () => {
    const hidden = fixture('candidate-hidden', {}, candidate);
    const prepared = await hidden.prepare();
    assert.equal(prepared.verified, true);
    assert.equal(isFixtureSnapshot(prepared.snapshot), true);
    assert.deepEqual(hidden.snapshots, [{ signed: true, visible: false }]);
    const visible = fixture('candidate-visible', { visibleAfterRule: true }, candidate);
    await assert.rejects(visible.prepare, /workspace is visible/);
    assert.deepEqual(visible.snapshots, []);
  });
});
