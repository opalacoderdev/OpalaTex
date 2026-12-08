import test from 'node:test';
import assert from 'node:assert/strict';
import { INDEX_CONCURRENCY, createDriveClient } from '../../drive/client.js';
import { createFakeDrive, goodToken } from '../../drive/__tests__/fakeDrive.js';
import { createMemoryKv } from '../../platform/kv.js';
import { createWorkspace } from '../workspace.js';

function setup({ fetchImpl } = {}) {
  const fake = createFakeDrive();
  const container = fake.folder('OpalaTex');
  const root = fake.folder('thesis', container);
  const other = fake.folder('other-project', container);
  fake.write('main.tex', 'A', root);
  fake.write('chapters/one.tex', 'one', root);
  fake.write('chapters/deep/two.tex', 'two', root);
  fake.write('.opalatex/session/chats.json', '{"version":1}', root);
  fake.write('elsewhere.tex', 'not this project', other);
  const drive = createDriveClient({ getToken: goodToken(), fetchImpl: fetchImpl?.(fake) || fake.fetchImpl, sleep: async () => {} });
  const kv = createMemoryKv();
  const fresh = () => createWorkspace({ drive, kv, root });
  return { fake, root, other, drive, kv, fresh, workspace: fresh() };
}

const listings = (fake) => fake.calls.filter((call) => call.path === '/drive/v3/files' && call.params.q?.includes(' in parents and trashed')).length;
const paths = (workspace) => [...workspace.index.files.keys()].sort();
const folderOf = (fake, name) => [...fake.files.values()].find((file) => file.name === name).id;

test('a sync that finds nothing changed asks Drive once and walks nothing', async () => {
  const { fake, workspace } = setup();
  await workspace.refresh();
  const before = fake.calls.length;
  await workspace.refresh();
  assert.deepEqual(fake.calls.slice(before).map((call) => call.path), ['/drive/v3/changes']);
});

test('the change token survives a restart, so the first sync after it is cheap too', async () => {
  const { fake, fresh } = setup();
  await fresh().refresh();
  const before = listings(fake);
  const reopened = fresh();
  await reopened.refresh();
  assert.equal(listings(fake), before);
  assert.ok(paths(reopened).includes('chapters/deep/two.tex'));
});

test('a file whose content changed is updated in place, without a walk', async () => {
  const { fake, root, workspace } = setup();
  await workspace.refresh();
  const before = listings(fake);
  fake.write('.opalatex/session/chats.json', '{"version":1,"chats":[]}', root);
  await workspace.refresh();
  assert.equal(listings(fake), before);
  assert.equal((await workspace.readInternalText('.opalatex/session/chats.json')).content, '{"version":1,"chats":[]}');
});

test('a new file in a known folder is added without a walk; other projects are ignored', async () => {
  const { fake, root, other, workspace } = setup();
  await workspace.refresh();
  const before = listings(fake);
  fake.write('chapters/three.tex', 'three', root);
  fake.write('more.tex', 'elsewhere', other);
  await workspace.refresh();
  assert.equal(listings(fake), before);
  assert.ok(paths(workspace).includes('chapters/three.tex'));
  assert.ok(!paths(workspace).includes('more.tex'));
});

test('a new folder, a rename, a move or a removal walks the project again', async () => {
  const cases = {
    'new folder': ({ fake, root }) => fake.write('appendix/a.tex', 'a', root),
    rename: ({ fake }) => fake.update(folderOf(fake, 'one.tex'), { name: 'uno.tex' }),
    move: ({ fake }) => fake.update(folderOf(fake, 'two.tex'), { parents: [folderOf(fake, 'chapters')] }),
    'renamed folder': ({ fake }) => fake.update(folderOf(fake, 'deep'), { name: 'deeper' }),
    trash: ({ fake }) => fake.update(folderOf(fake, 'one.tex'), { trashed: true }),
    removal: ({ fake }) => fake.remove(folderOf(fake, 'main.tex')),
  };
  const expected = {
    'new folder': (list) => list.includes('appendix/a.tex'),
    rename: (list) => list.includes('chapters/uno.tex') && !list.includes('chapters/one.tex'),
    move: (list) => list.includes('chapters/two.tex') && !list.includes('chapters/deep/two.tex'),
    'renamed folder': (list) => list.includes('chapters/deeper/two.tex'),
    trash: (list) => !list.includes('chapters/one.tex'),
    removal: (list) => !list.includes('main.tex'),
  };
  for (const [name, act] of Object.entries(cases)) {
    const context = setup();
    await context.workspace.refresh();
    const before = listings(context.fake);
    act(context);
    await context.workspace.refresh();
    assert.ok(listings(context.fake) > before, `${name}: walked again`);
    assert.ok(expected[name](paths(context.workspace)), `${name}: ${paths(context.workspace).join(', ')}`);
  }
});

test('a token Drive no longer accepts is replaced by a walk, not reported as offline', async () => {
  const { fake, kv, root, fresh } = setup();
  await fresh().refresh();
  const saved = await kv.get(`index:${root}`);
  await kv.set(`index:${root}`, { ...saved, changesToken: '999999' });
  const workspace = fresh();
  const before = listings(fake);
  await workspace.refresh();
  assert.ok(listings(fake) > before);
  assert.equal(workspace.offline, false);
});

test('folders are listed several at a time, and the walk reports its progress', async () => {
  let inFlight = 0;
  let peak = 0;
  const slow = (fake) => async (input, init) => {
    inFlight += 1;
    peak = Math.max(peak, inFlight);
    await new Promise((resolve) => setTimeout(resolve, 5));
    try { return await fake.fetchImpl(input, init); } finally { inFlight -= 1; }
  };
  const { fake, root, workspace } = setup({ fetchImpl: slow });
  for (let index = 0; index < 20; index += 1) fake.write(`parts/p${index}/x.tex`, 'x', root);
  const progress = [];
  await workspace.refresh({ onProgress: (event) => progress.push(event) });
  assert.ok(peak > 1, `peak ${peak}`);
  assert.ok(peak <= INDEX_CONCURRENCY, `peak ${peak}`);
  assert.equal(workspace.index.files.size, 24);
  const last = progress.at(-1);
  assert.equal(last.phase, 'index');
  assert.equal(last.files, 24);
  assert.equal(last.folders, workspace.index.folders.size);
});

test('a listing that fails ends the walk with that error and keeps the last index', async () => {
  const { fake, workspace } = setup();
  await workspace.refresh();
  const kept = paths(workspace);
  fake.failures.push(...Array(200).fill(503));
  await workspace.refresh();
  assert.equal(workspace.offline, true);
  assert.deepEqual(paths(workspace), kept);
});

test('a conversation download reports the bytes received', async () => {
  const { fake, root, workspace } = setup();
  const big = JSON.stringify({ version: 1, chats: [], messages: Array(2000).fill({ content: 'x'.repeat(50) }) });
  fake.write('.opalatex/session/chats.json', big, root);
  await workspace.refresh();
  const seen = [];
  await workspace.readInternalText('.opalatex/session/chats.json', { onProgress: (event) => seen.push(event) });
  assert.ok(seen.length >= 1);
  assert.deepEqual(seen.at(-1), { received: Buffer.byteLength(big), total: Buffer.byteLength(big) });
});

test('a folder that cannot be listed fails the walk; the index in use is kept', async () => {
  let failFolder = null;
  const flaky = (fake) => async (input, init) => {
    if (failFolder && new URL(input).searchParams.get('q')?.startsWith(`'${failFolder}' in parents`)) {
      return new Response(JSON.stringify({ error: { message: 'Forbidden' } }), { status: 403 });
    }
    return fake.fetchImpl(input, init);
  };
  const { fake, root, workspace, drive } = setup({ fetchImpl: flaky });
  await workspace.refresh();
  const kept = paths(workspace);
  fake.write('appendix/a.tex', 'a', root);
  failFolder = folderOf(fake, 'deep');
  await assert.rejects(drive.buildIndex(root), { status: 403 });
  await workspace.refresh();
  assert.equal(workspace.offline, true);
  assert.deepEqual(paths(workspace), kept);
});
