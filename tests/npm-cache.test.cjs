'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { createSearchCache, CACHE_TTL_MS, MAX_ENTRY_BYTES } = require('../bin/cache.cjs');

const key = { source: 'semantic', query: 'Topics', limit: 5, openAccessOnly: true };
const paper = title => ({ title, source: 'Semantic Scholar', authors: ['Lee'], year: 2020, citations: 1,
  url: 'https://example.org/paper', doi: '', arxivId: '', abstract: 'A result', oaUrl: '', pdfUrl: '', pmcid: '' });
async function setup(t) {
  const baseDir = await fs.mkdtemp(path.join(os.tmpdir(), 'scholardex-cache-test-'));
  t.after(() => fs.rm(baseDir, { recursive: true, force: true }));
  return { baseDir, directory: path.join(baseDir, 'search-v1'), cache: createSearchCache({ baseDir }) };
}
const fail = () => { throw Error('provider must not run on a hit'); };

test('hit survives a fresh cache instance; keys include query, provider, limit and OA mode', async t => {
  const { cache, baseDir, directory } = await setup(t);
  const rows = [paper('first')];
  await cache.load(key, () => rows);
  const fresh = createSearchCache({ baseDir });
  assert.deepEqual(await fresh.load({ ...key, query: '  Topics ' }, fail), rows);
  const stored = await fs.readFile(path.join(directory, (await fs.readdir(directory))[0]), 'utf8');
  assert.ok(!stored.includes(key.query), 'a raw search query must not be persisted');
  for (const patch of [{ query: 'topics' }, { source: 'crossref' }, { limit: 2 }, { openAccessOnly: false }]) {
    let calls = 0;
    const distinct = [paper('new')];
    assert.deepEqual(await fresh.load({ ...key, ...patch }, () => (++calls, distinct)), distinct);
    assert.equal(calls, 1);
  }
});

test('refresh rewrites a valid hit, no-cache reads/writes nothing, failed refresh preserves last good data', async t => {
  const { cache, directory } = await setup(t);
  const rows = [paper('first')], updated = [paper('second')], temp = [paper('uncached')];
  assert.deepEqual(await cache.load(key, () => temp, 'off'), temp);
  await assert.rejects(fs.stat(directory), { code: 'ENOENT' });
  await cache.load(key, () => rows);
  assert.deepEqual(await cache.load(key, () => updated, 'refresh'), updated);
  assert.deepEqual(await cache.load(key, () => temp, 'off'), temp);
  await assert.rejects(cache.load(key, () => { throw Error('429'); }, 'refresh'), /429/);
  assert.deepEqual(await cache.load(key, fail), updated);
});

test('expired and future-dated entries are missed and replaced', async t => {
  const { baseDir } = await setup(t); let clock = 1000000000;
  const cache = createSearchCache({ baseDir, now: () => clock });
  await cache.load(key, () => [paper('initial')]);
  clock += CACHE_TTL_MS - 1;
  assert.equal((await cache.load(key, fail))[0].title, 'initial');
  clock += 1;
  assert.equal((await cache.load(key, () => [paper('expired')]))[0].title, 'expired');
  clock -= 60000;
  assert.equal((await cache.load(key, () => [paper('clock corrected')]))[0].title, 'clock corrected');
});

test('empty, failed, oversized, signed, unexpected or control-bearing data never warms the cache', async t => {
  const { cache, directory } = await setup(t);
  await assert.rejects(cache.load(key, () => { throw Error('network'); }), /network/);
  for (const rows of [[], [paper('x'.repeat(MAX_ENTRY_BYTES))], [{...paper('credential'),pdfUrl:'https://example.org/pdf?token=secret'}],
    [{...paper('unexpected'), headers:{Authorization:'private'}}], [paper('control\x1b[31m')], [{title:'broken'}]]) {
    assert.equal(await cache.load(key, () => rows), rows);
  }
  await assert.rejects(fs.stat(directory), { code: 'ENOENT' });
  await cache.load(key, () => [paper('good')]);
  assert.equal((await cache.load(key, fail))[0].title, 'good');
});

test('corrupt, wrong schema, oversize, and wrong-key files are misses; no stale false hits', async t => {
  const { cache, directory } = await setup(t);
  await cache.load(key, () => [paper('good')]);
  const file = path.join(directory, (await fs.readdir(directory))[0]);
  const previous = JSON.parse(await fs.readFile(file, 'utf8'));
  for (const body of ['{', JSON.stringify({...previous, rows:[{}]}), JSON.stringify({...previous, key:'other'}),
    JSON.stringify({...previous, version:9}), 'x'.repeat(MAX_ENTRY_BYTES + 1)]) {
    await fs.writeFile(file, body);
    assert.equal((await cache.load(key, () => [paper('restored')]))[0].title, 'restored');
    assert.equal((await cache.load(key, fail))[0].title, 'restored');
  }
});

test('many unique keys consume at most 42 live entries per provider; each hit belongs to that exact key', async t => {
  const { cache, directory } = await setup(t);
  const keys = Array.from({length:50}, (_, i) => ({...key, query:'query-' + i}));
  for (const k of keys) await cache.load(k, () => [paper(k.query)]);
  assert.ok((await fs.readdir(directory)).length <= 42);
  for (const k of keys) assert.equal((await cache.load(k, () => [paper(k.query)]))[0].title, k.query);
});

test('parallel overlapping writers leave a complete record; an unavailable cache never breaks search', async t => {
  const { cache, baseDir, directory } = await setup(t);
  await Promise.all(Array.from({length:12}, (_, i) => cache.load(key, async () => [paper('parallel-' + i)], 'refresh')));
  assert.match((await cache.load(key, fail))[0].title, /^parallel-\d+$/);
  const names = await fs.readdir(directory);
  assert.equal(names.length, 1);
  const unavailable = createSearchCache({baseDir:path.join(directory, names[0])});
  assert.equal((await unavailable.load(key, () => [paper('still works')]))[0].title, 'still works');
  assert.equal((await createSearchCache({baseDir}).load(key, fail)).length, 1);
});

test('native search retries only failed providers, reuses successful ones, refreshes on demand and bypasses without replacing', async t => {
  const { baseDir } = await setup(t);
  const { parseSearch, runSearch } = require('../bin/search.cjs');
  let hfCalls = 0, semanticCalls = 0;
  const transport = async input => {
    switch (new URL(input).hostname) {
      case 'huggingface.co':
        return Response.json([{paper:{id:'2501.12345',title:'HF revision ' + (++hfCalls)}}]);
      case 'api.semanticscholar.org':
        if (++semanticCalls === 1) return new Response('rate limited', {status:429});
        return Response.json({data:[{title:'Semantic revision ' + semanticCalls,
          openAccessPdf:{url:'https://example.org/paper.pdf'}}]});
      default: throw Error('unexpected provider');
    }
  };
  const run = async flags => {
    const capture = () => ({ text:'', write(data) { this.text += data; } });
    const stdout = capture(), stderr = capture();
    const options = parseSearch(['search','graph','--source','huggingface','--source','semantic',...flags]);
    const code = await runSearch(options, { fetch:transport, cache:createSearchCache({baseDir}), env:{}, stdout, stderr });
    assert.equal(code, 0);
    return { out:stdout.text, err:stderr.text };
  };
  const first = await run([]);
  assert.match(first.out, /HF revision 1/);
  assert.match(first.err, /semantic unavailable.*429/);
  const recovered = await run([]);
  assert.match(recovered.out, /HF revision 1/);
  assert.match(recovered.out, /Semantic revision 2/);
  assert.equal(recovered.err, '');
  assert.deepEqual([hfCalls, semanticCalls], [1, 2]);
  assert.deepEqual(await run([]), recovered);
  assert.deepEqual([hfCalls, semanticCalls], [1, 2]);
  const refreshed = await run(['--refresh']);
  assert.match(refreshed.out, /HF revision 2/);
  assert.match(refreshed.out, /Semantic revision 3/);
  const uncached = await run(['--no-cache']);
  assert.match(uncached.out, /HF revision 3/);
  assert.deepEqual(await run([]), refreshed);
  assert.deepEqual([hfCalls, semanticCalls], [3, 4]);
  assert.equal(parseSearch(['search','graph','--no-cache','--refresh']), null);
});

test('overlapping Node processes cannot publish a partially written result', async t => {
  const { baseDir, directory, cache } = await setup(t);
  const exec = require('node:util').promisify(require('node:child_process').execFile);
  const program = [
    "const {createSearchCache} = require(process.argv[1]);",
    "const [baseDir, key, rows] = process.argv.slice(2);",
    "createSearchCache({baseDir}).load(JSON.parse(key), () => JSON.parse(rows), 'refresh').catch(() => {process.exitCode=1});"
  ].join('');
  await Promise.all(Array.from({length:4}, (_, i) => exec(process.execPath, ['-e', program,
    require.resolve('../bin/cache.cjs'), baseDir, JSON.stringify(key), JSON.stringify([paper('child-' + i)])])));
  const hit = await cache.load(key, fail);
  assert.equal(hit.length, 1);
  assert.match(hit[0].title, /^child-[0-3]$/);
  assert.deepEqual(hit[0], paper(hit[0].title));
  assert.equal((await fs.readdir(directory)).length, 1);
});
