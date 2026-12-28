'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { parseSearch, runSearch, parseArxiv, formatResults } = require('../bin/search.cjs');
const json = payload => new Response(JSON.stringify(payload), { headers: { 'content-type': 'application/json' } });
function capture() {
  let text = '';
  return { write(value) { text += value; }, get text() { return text; }, columns: 110 };
}

const feed = `<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry><id>http://arxiv.org/abs/hep-th/9901001v2</id><title>A &amp; B</title>
  <author><name>Jane Doe</name></author><published>1999-01-01T00:00:00Z</published>
  <summary>Original abstract</summary><arxiv:doi>10.1234/example</arxiv:doi></entry>
  <entry><id>http://arxiv.org/api/errors#bad</id><title>Error</title></entry>
</feed>`;

test('plain search parses existing flags, no-banner, repeatable sources, and counts', () => {
  assert.deepEqual(parseSearch(['--no-banner', 'search', 'quantum', 'computing', '-n', '3',
    '--source', 'arxiv', '--source=europe-pmc', '--include-all']), {
    query: 'quantum computing', limit: 3, openAccessOnly: false,
    sources: ['arxiv', 'europe_pmc'], banner: false
  });
  assert.equal(parseSearch(['search', 'x', '--include-all', '--open-access-only']).openAccessOnly, true);
  assert.equal(parseSearch(['search', 'x', '--count=7']).limit, 7);
});

test('summarization, help, malformed options and other commands are delegated', () => {
  for (const args of [['search','x','--summarize','1'], ['search','x','-s','1'], ['search','--help'],
    ['search','x','--count','16'], ['search','x','--count'], ['search','x','--bogus'], ['library'], []])
    assert.equal(parseSearch(args), null, args.join(' '));
});

test('arXiv XML handles escaped content and legacy identifiers; excludes error records', () => {
  const [p] = parseArxiv(feed);
  assert.equal(parseArxiv(feed).length, 1);
  assert.equal(p.title, 'A & B');
  assert.equal(p.arxivId, 'hep-th/9901001v2');
  assert.equal(p.pdfUrl, 'https://arxiv.org/pdf/hep-th/9901001v2');
  assert.throws(() => parseArxiv('<!DOCTYPE feed [<!ENTITY x "unsafe">]><feed/>'), /DTD/);
});

test('six providers query concurrently, merge duplicate OA records and keep matching URLs', async () => {
  const stdout = capture(), stderr = capture();
  const calls = [];
  let active = 0, maxActive = 0;
  const fetch = async (input, options) => {
    const url = new URL(input);
    calls.push({ url, options });
    active++; maxActive = Math.max(active, maxActive);
    await new Promise(r => setTimeout(r, 8));
    active--;
    switch (url.hostname) {
      case 'export.arxiv.org': return new Response(feed);
      case 'huggingface.co': return json([{paper:{id:'2501.12345',title:'HF model paper',summary:'Original'}}]);
      case 'www.ebi.ac.uk': return json({resultList:{result:[{id:'123',source:'MED',pmcid:'PMC222',
        title:'Medical study',isOpenAccess:'Y',pubYear:'2025',citedByCount:4},
        {title:'Closed paper',isOpenAccess:'N'}]}});
      case 'api.openalex.org': return json({results:[{title:'A & B',doi:'https://doi.org/10.1234/example',
        cited_by_count:42,authorships:[{author:{display_name:'Jane Doe'}}],open_access:{is_oa:true,oa_url:'https://example.org/open'},
        best_oa_location:{is_oa:true,pdf_url:'https://example.org/open.pdf'}}]});
      case 'api.semanticscholar.org': return json({data:[{title:'AI paper',citationCount:7,openAccessPdf:{url:'https://example.org/ai.pdf'}}]});
      case 'api.crossref.org': return json({message:{items:[{title:['A & B'],DOI:'10.1234/example',
        'is-referenced-by-count':83,author:[{given:'Jane',family:'Doe'}]},
        {title:['Unlinked record'],'is-referenced-by-count':100}]}});
      default: throw new Error('unexpected host');
    }
  };
  assert.equal(await runSearch(parseSearch(['search','graph','neural','networks']), {
    fetch, stdout, stderr, env:{OPENALEX_API_KEY:'openalex-key',SEMANTIC_SCHOLAR_API_KEY:'semantic-key'}
  }), 0);
  assert.equal(maxActive, 6);
  assert.equal(calls.length, 6);
  assert.equal(stderr.text, '');
  assert.match(stdout.text, /A & B\s+\|.*83/);
  assert.doesNotMatch(stdout.text, /Unlinked record|Closed paper/);
  assert.match(stdout.text, /Paper links\n1\. https:\/\/example\.org\/open/);
  assert.match(stdout.text, /https:\/\/arxiv\.org\/abs\/2501\.12345/);
  assert.match(stdout.text, /https:\/\/europepmc\.org\/articles\/PMC222/);
  const arxivCall = calls.find(c => c.url.hostname === 'export.arxiv.org');
  assert.equal(arxivCall.url.searchParams.get('search_query'),'all:"graph" AND all:"neural" AND all:"networks"');
  for (const {url, options} of calls) {
    assert.equal(options.redirect, 'error');
    assert.equal(options.headers.Authorization, url.hostname === 'api.openalex.org' ? 'Bearer openalex-key' : undefined);
    assert.equal(options.headers['x-api-key'], url.hostname === 'api.semanticscholar.org' ? 'semantic-key' : undefined);
  }
});

test('source filters and metadata-only mode use only chosen source', async () => {
  const stdout = capture(), stderr = capture();
  const requests = [];
  const fetch = async input => {
    requests.push(new URL(input));
    return json({message:{items:[{title:['Bibliographic paper'],DOI:'10.1234/example',abstract:'Abstract text'}]}});
  };
  assert.equal(await runSearch(parseSearch(['search','test','--include-all','--source','crossref','-n','1']),
    {fetch, stdout, stderr}), 0);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].hostname, 'api.crossref.org');
  assert.equal(requests[0].searchParams.get('rows'), '1');
  assert.match(stdout.text, /Abstract/);
  assert.match(stdout.text, /1\. https:\/\/doi\.org\/10\.1234\/example/);
});

test('timed out and rate-limited providers do not block remaining source or leak errors', async () => {
  const stdout = capture(), stderr = capture();
  const fetch = async input => {
    const host = new URL(input).hostname;
    if (host === 'export.arxiv.org') return new Promise(() => {});
    if (host === 'api.semanticscholar.org') return new Response('rate limited',{status:429});
    return json([{paper:{id:'2501.12345',title:'HF model paper'}}]);
  };
  assert.equal(await runSearch(parseSearch(['search','test','--source','arxiv','--source','semantic','--source','huggingface']),
    {fetch, stdout, stderr, timeoutMs:30}), 0);
  assert.match(stdout.text, /HF model paper/);
  assert.match(stderr.text, /Research source arxiv unavailable \(timeout\)/);
  assert.match(stderr.text, /Research source semantic unavailable \(HTTP 429\)/);
});

test('no OA result is exit 1; terminal-control URL or unsafe script URL is not printed', async () => {
  const stdout = capture(), stderr = capture();
  const fetch = async () => json({data:[{title:'Unsafe',openAccessPdf:{url:'javascript:alert(1)'}},
    {title:'Control',openAccessPdf:{url:'https://example.org/\u001b[31m'}}]});
  assert.equal(await runSearch(parseSearch(['search','test','--source','semantic']), {fetch,stdout,stderr}), 1);
  assert.equal(stdout.text, '');
  assert.match(stderr.text, /No known open-access results/);
});

test('table rows and borders fit an 80-column terminal', () => {
  const text = formatResults(parseArxiv(feed), 'test', 80);
  const lines = text.split('\n').filter(line => line.startsWith('|') || line.startsWith('+'));
  assert.ok(lines.every(line => line.length <= 80));
});

test('--include-all removes upstream open-only filters and keeps metadata from all searchable indexes', async () => {
  const stdout = capture(), stderr = capture(), urls = [];
  const fetch = async input => {
    const url = new URL(input);
    urls.push(url);
    if (url.hostname === 'www.ebi.ac.uk')
      return json({resultList:{result:[{title:'Closed PMC paper', source:'MED', id:'9', isOpenAccess:'N'}]}});
    if (url.hostname === 'api.openalex.org')
      return json({results:[{title:'Closed Alex paper', doi:'10.1234/a', open_access:{is_oa:false}}]});
    return json({data:[{title:'Closed Semantic paper',url:'https://example.org/semantic',openAccessPdf:null}]});
  };
  const args = ['search','study','--include-all','--source','europe_pmc','--source','openalex','--source','semantic'];
  assert.equal(await runSearch(parseSearch(args), {fetch, stdout, stderr}), 0, stderr.text);
  for (const name of ['Closed PMC paper','Closed Alex paper','Closed Semantic paper']) assert.ok(stdout.text.includes(name));
  assert.equal(urls.find(u => u.hostname === 'api.openalex.org').searchParams.has('filter'), false);
  assert.equal(urls.find(u => u.hostname === 'api.semanticscholar.org').searchParams.has('openAccessPdf'), false);
  assert.doesNotMatch(urls.find(u => u.hostname === 'www.ebi.ac.uk').searchParams.get('query'), /OPEN_ACCESS:Y/);
  assert.doesNotMatch(stdout.text, /Free link/);
});

test('a title-only record must not collapse distinct works with conflicting DOIs', async () => {
  const stdout = capture(), stderr = capture();
  const fetch = async () => json({message:{items:[
    {title:['Annual Report'], DOI:'10.1234/first'},
    {title:['Annual Report'], DOI:'10.1234/second'},
    {title:['Annual Report']}
  ]}});
  assert.equal(await runSearch(parseSearch(['search','report','--include-all','--source','crossref']), {fetch,stdout,stderr}), 0);
  assert.match(stdout.text, /https:\/\/doi\.org\/10\.1234\/first/);
  assert.match(stdout.text, /https:\/\/doi\.org\/10\.1234\/second/);
});

test('all providers down is reported as an outage, not as no open-access results', async () => {
  const stdout = capture(), stderr = capture();
  const fetch = async () => new Response('unavailable', {status:503});
  assert.equal(await runSearch(parseSearch(['search','study','--source','openalex']), {fetch,stdout,stderr}), 1);
  assert.match(stderr.text, /all selected research sources/i);
  assert.doesNotMatch(stderr.text, /no known open-access results/i);
});


test('ambiguous title-only records never attach evidence to conflicting DOI works, regardless of input order', async () => {
  const { dedupe } = require('../bin/search.cjs');
  const base = { title: 'Editorial', year: 0, citations: 0, source: 'Crossref', authors: [], url: '', doi: '', arxivId: '', abstract: '', oaUrl: '', pdfUrl: '', pmcid: '' };
  const a = { ...base, doi: '10.1000/a' };
  const b = { ...base, doi: '10.1000/b' };
  const weak = { ...base, abstract: 'Ambiguous paper evidence' };
  for (const order of [[a,b,weak],[a,weak,b],[b,a,weak],[b,weak,a],[weak,a,b],[weak,b,a]]) {
    const actual = dedupe(order);
    assert.deepEqual(actual.filter(p => p.doi).map(p => p.doi).sort(), [a.doi,b.doi]);
    assert.ok(actual.filter(p => p.doi).every(p => p.abstract === ''));
  }
});


test('search table displays usable paper IDs, with complete long IDs below narrow tables', () => {
  const papers = [{ title:'Preprint', arxivId:'1706.03762', doi:'', pmcid:'', url:'', oaUrl:'', pdfUrl:'', authors:[], abstract:'', year:2017, citations:1, source:'arXiv' },
    { title:'Long DOI', arxivId:'', doi:'10.1000/this-is-a-very-long-identifier', pmcid:'', url:'', oaUrl:'', pdfUrl:'', authors:[], abstract:'', year:2020, citations:2, source:'Crossref' }];
  const output = formatResults(papers,'query',80);
  const [table,links] = output.split('Paper links');
  assert.match(table,/Paper ID/); assert.match(table,/1706\.03762/);
  assert.match(table,/10\.1000/); assert.match(links,/Paper ID: 10\.1000\/this-is-a-very-long-identifier/);
  assert.ok(table.split('\n').filter(l=>l.startsWith('|')||l.startsWith('+')).every(l=>l.length<=80));
});

test('malformed success responses are provider failures, not empty scholarly results', async () => {
  for (const source of ['huggingface', 'europe_pmc', 'openalex', 'semantic', 'crossref']) {
    const stdout = capture(), stderr = capture();
    const fetch = async () => json({error:'do-not-log-provider-message'});
    assert.equal(await runSearch(parseSearch(['search','study','--source',source]), {fetch,stdout,stderr}), 1);
    assert.equal(stdout.text, '');
    assert.match(stderr.text, new RegExp('Research source '+source+' unavailable \\(invalid response\\)'));
    assert.match(stderr.text, /All selected research sources are unavailable/);
    assert.doesNotMatch(stderr.text, /No known open-access results|do-not-log-provider-message/);
  }
});

test('malformed provider data warns without losing healthy results; valid empty data is not an outage', async () => {
  const stdout = capture(), stderr = capture();
  const fetch = async input => new URL(input).hostname === 'api.openalex.org'
    ? json({results:null}) : json([{paper:{id:'2501.12345',title:'Healthy provider result'}}]);
  assert.equal(await runSearch(parseSearch(['search','study','--source','openalex','--source','huggingface']), {fetch,stdout,stderr}),0);
  assert.match(stdout.text,/Healthy provider result/);
  assert.match(stderr.text,/Research source openalex unavailable \(invalid response\)/);

  const emptyOut = capture(), emptyErr = capture();
  assert.equal(await runSearch(parseSearch(['search','study','--source','openalex']), {fetch:async () => json({results:[]}),stdout:emptyOut,stderr:emptyErr}),1);
  assert.match(emptyErr.text,/No known open-access results/);
  assert.doesNotMatch(emptyErr.text,/unavailable/);
});
