'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { runCitations } = require('../bin/citations.cjs');
const json = data => new Response(JSON.stringify(data));
const collect = () => ({ text: '', write(s) { this.text += s; } });

async function run(args, fetch, env = {}) {
  const stdout = collect(), stderr = collect(), urls = [];
  const status = await runCitations(args, {
    stdout, stderr, env, fetch: async (uri, opts) => {
      const url = new URL(uri); urls.push(url);
      return fetch(url, opts);
    },
  });
  return { status, out: stdout.text, err: stderr.text, urls };
}

test('both directions use correct graph edges and numbered links', async () => {
  const calls = await run(['https://doi.org/10.1234/example', '-n', '2'], (url, opts) => {
    assert.equal(url.hostname, 'api.semanticscholar.org');
    assert.equal(url.searchParams.get('limit'), '2');
    assert.match(decodeURIComponent(url.pathname), /\/paper\/DOI:10\.1234\/example\//);
    assert.equal(opts.headers['x-api-key'], 'optional-test-key');
    return url.pathname.endsWith('/citations') ? json({ data: [
      { citingPaper: { title: 'Later\npaper', year: 2025, externalIds: { DOI: '10.1234/later' } } },
      { citingPaper: null },
    ] }) : json({ data: [
      { citedPaper: { title: 'Earlier work', externalIds: { ArXiv: '1901.00001' }, url: 'javascript:ignored' } },
    ] });
  }, { SEMANTIC_SCHOLAR_API_KEY: 'optional-test-key' });
  assert.equal(calls.status, 0);
  assert.equal(calls.urls.length, 2);
  assert.match(calls.out, /Incoming citations.*\n1\. Later paper \(2025\)\n\nPaper links\n1\. https:\/\/doi\.org\/10\.1234\/later/);
  assert.match(calls.out, /Outgoing references.*\n1\. Earlier work\n\nPaper links\n1\. https:\/\/arxiv\.org\/abs\/1901\.00001/);
  assert.doesNotMatch(calls.out + calls.err, /optional-test-key|javascript:ignored/);
});

test('supports legacy and modern arXiv DOI, PubMed, HF and Semantic Scholar URLs', async () => {
  const hash = 'a'.repeat(40);
  for (const [arg, expected] of [
    ['https://arxiv.org/pdf/hep-th/9901001v3.pdf', 'ARXIV:hep-th/9901001'],
    ['arXiv:1706.03762v2', 'ARXIV:1706.03762'],
    ['https://huggingface.co/papers/1706.03762', 'ARXIV:1706.03762'],
    ['https://pubmed.ncbi.nlm.nih.gov/12345/', 'PMID:12345'],
    ['https://www.semanticscholar.org/paper/a-title/' + hash, hash],
    ['DOI:10.1234/sample', 'DOI:10.1234/sample'],
  ]) {
    const r = await run(['--direction=incoming', arg], () => json({ data: [] }));
    assert.equal(r.status, 0, arg);
    assert.equal(r.urls.length, 1);
    assert.equal(decodeURIComponent(r.urls[0].pathname), '/graph/v1/paper/' + expected + '/citations');
    assert.match(r.out, /No indexed records/);
  }
});

test('help or invalid arguments do not touch the network', async () => {
  const help = await run(['--help']);
  assert.equal(help.status, 0); assert.equal(help.urls.length, 0); assert.match(help.out, /--direction/);
  for (const args of [[], ['not an id'], ['10.1234/ex', '--direction', 'wrong'], ['10.1234/ex', '-n', '101'],
    ['10.1234/ex', '--count=0'], ['10.1234/ex', '--count'], ['10.1234/ex', '1706.03762'],
    ['https://arxiv.org.invalid/abs/1706.03762'], ['https://x:y@doi.org/10.1234/ex']]) {
    const r = await run(args); assert.equal(r.status, 2, args.join(' ')); assert.equal(r.urls.length, 0);
  }
});

test('partial lookup preserves valid direction, marks failure, and does not print keys or server text', async () => {
  const r = await run(['1706.03762'], url => url.pathname.endsWith('/references')
    ? json({ data: [{ citedPaper: { title: 'Retained paper', url: 'javascript:ignored' } }] })
    : new Response('do-not-log-this', { status: 429 }), { SEMANTIC_SCHOLAR_API_KEY: 'private-test-key' });
  assert.equal(r.status, 1); assert.match(r.out, /Retained paper/); assert.match(r.out, /No link available/);
  assert.match(r.err, /incoming: rate limit/); assert.doesNotMatch(r.out + r.err, /private-test-key|do-not-log-this|javascript:/);
});

test('provider outage, invalid shape and unknown paper are not reported as zero citations', async () => {
  for (const [res, expected] of [
    [() => json({}), /could not retrieve/],
    [() => new Response('', { status: 404 }), /paper not found/],
    [() => new Response('', { status: 403 }), /access denied/],
  ]) {
    const r = await run(['10.1234/example', '--direction', 'outgoing'], res);
    assert.equal(r.status, 1);
    assert.match(r.err, expected);
    assert.equal(r.out, '');
  }
});


test('429 retries only affected directions against OpenAlex without sharing credentials', async () => {
  let resolutions = 0;
  const r = await run(['https://doi.org/10.1234/part:one'], (url, opts) => {
    if (url.hostname === 'api.semanticscholar.org') {
      assert.equal(opts.headers['x-api-key'], 'semantic-only-key');
      assert.equal(opts.headers.Authorization, undefined);
      return new Response('', { status: 429 });
    }
    assert.equal(url.hostname, 'api.openalex.org');
    assert.equal(opts.headers.Authorization, 'Bearer openalex-only-key');
    assert.equal(opts.headers['x-api-key'], undefined);
    if (url.pathname !== '/works') {
      resolutions++;
      assert.equal(decodeURIComponent(url.pathname), '/works/doi:10.1234/part:one');
      return json({ id: 'https://openalex.org/W234' });
    }
    const filter = url.searchParams.get('filter');
    assert.ok(['cites:W234', 'cited_by:W234'].includes(filter));
    return json({ results: [{ title: filter === 'cites:W234' ? 'A later work' : 'An earlier work',
      id: 'https://openalex.org/W321', publication_year: 2021, doi: 'https://doi.org/10.1234/second',
      open_access: { is_oa: true, oa_url: 'https://example.org/paper.pdf' },
    }] });
  }, { SEMANTIC_SCHOLAR_API_KEY: 'semantic-only-key', OPENALEX_API_KEY: 'openalex-only-key' });
  assert.equal(r.status, 0); assert.equal(r.err, ''); assert.equal(resolutions, 1);
  assert.match(r.out, /Incoming citations.*\[OpenAlex\]\n1\. A later work/);
  assert.match(r.out, /Outgoing references.*\[OpenAlex\]\n1\. An earlier work/);
  assert.match(r.out, /Paper links\n1\. https:\/\/example\.org\/paper\.pdf/);
  assert.doesNotMatch(r.out, /semantic-only-key|openalex-only-key/);
});

test('Europe PMC search links resolve to PubMed and PubMed Central identifiers', async () => {
  for (const [arg, id] of [
    ['https://europepmc.org/article/MED/12345', 'PMID:12345'],
    ['https://europepmc.org/articles/PMC12345', 'PMCID:12345'],
    ['https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/', 'PMCID:12345'],
  ]) {
    const r = await run([arg, '--direction', 'outgoing'], () => json({ data: [] }));
    assert.equal(r.status, 0);
    assert.equal(decodeURIComponent(r.urls[0].pathname), '/graph/v1/paper/' + id + '/references');
  }
});


test('legacy NCBI PMC article links resolve only on the recognized host and path', async () => {
  const legacy = 'https://www.ncbi.nlm.nih.gov/pmc/articles/PMC2228573/';
  const valid = await run([legacy, '--direction', 'incoming'], () => json({ data: [] }));
  assert.equal(valid.status, 0, valid.err);
  assert.equal(valid.urls.length, 1);
  assert.equal(decodeURIComponent(valid.urls[0].pathname), '/graph/v1/paper/PMCID:2228573/citations');
  for (const url of [legacy.replace('/pmc/articles/', '/books/'), legacy + 'figure/1/',
                     legacy.replace('PMC2228573', 'PMC0'), legacy.replace('www.ncbi.nlm.nih.gov', 'example.org')]) {
    const invalid = await run([url]);
    assert.equal(invalid.status, 2, url);
    assert.equal(invalid.urls.length, 0, url);
  }
});

test('paper IDs copied from the search table can drive citations directly', async () => {
  for (const [id,expected] of [['PMC12345','PMCID:12345'],['PMID:12345','PMID:12345'],['a'.repeat(40),'a'.repeat(40)]]) {
    const r=await run([id,'--direction','outgoing'],()=>json({data:[]}));
    assert.equal(r.status,0,r.err); assert.equal(decodeURIComponent(r.urls[0].pathname),'/graph/v1/paper/'+expected+'/references');
  }
  const r=await run(['W12345','--direction','incoming'],url=>{assert.equal(url.hostname,'api.openalex.org');assert.equal(url.searchParams.get('filter'),'cites:W12345');return json({results:[]});});
  assert.equal(r.status,0,r.err); assert.match(r.out,/OpenAlex/);
});
