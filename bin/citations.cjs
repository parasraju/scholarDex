'use strict';

const { Agent, EnvHttpProxyAgent, fetch: undiciFetch } = require('undici');
const { arxivId, doi, publicLink, request, terminalText } = require('./search.cjs');

const HELP = [
  'Usage: scholardex citations <paper> [--direction incoming|outgoing|both] [-n N]',
  '  <paper>          DOI, arXiv, PMID, PMC, Semantic Scholar or OpenAlex ID,',
  '                   or a supported paper URL.',
  '  --direction      Incoming: papers that cite it. Outgoing: papers it cites.',
  '                   Default: both. If Semantic Scholar rate-limits a DOI, arXiv',
  '                   ID or PMID lookup, ScholarDex tries OpenAlex.',
  '  -n, --count N    Up to N records per direction (1-100, default 5).',
  '  --help           Show this help.',
  'Example: scholardex citations 1706.03762 --direction outgoing -n 3',
  'An optional SEMANTIC_SCHOLAR_API_KEY can reduce anonymous rate limiting.',
].join('\n') + '\n';

const DIRECTIONS = {
  incoming: ['citations', 'citingPaper', 'Incoming citations (papers that cite this paper)'],
  outgoing: ['references', 'citedPaper', 'Outgoing references (papers this paper cites)'],
};

function paperID(input) {
  if (typeof input !== 'string' || !input.trim() || input.length > 2048 || /[\p{Cf}\p{Cc}]/u.test(input)) return '';
  let value = input.trim();
  if (/^https?:/i.test(value)) {
    if (!publicLink(value)) return '';
    const u = new URL(value);
    if (u.port) return '';
    const host = u.hostname.toLowerCase().replace(/^www\./, '');
    const path = u.pathname.replace(/\/$/, '');
    if (host === 'huggingface.co' && /^\/papers\/[^/]+$/.test(path)) value = path.slice(8);
    else if (host === 'semanticscholar.org') {
      const m = /^\/paper\/(?:[^/]+\/)?([a-f0-9]{40})$/i.exec(path);
      return m ? m[1].toLowerCase() : '';
    } else if (host === 'ncbi.nlm.nih.gov') {
      const pmc = /^\/pmc\/articles\/PMC([1-9]\d*)$/i.exec(path);
      return pmc ? 'PMCID:' + pmc[1] : '';
    } else if (host === 'europepmc.org' || host === 'pmc.ncbi.nlm.nih.gov') {
      const pmc = /^\/(?:articles|article\/PMC)\/(PMC[1-9]\d*)$/i.exec(path);
      if (pmc) return 'PMCID:' + pmc[1].toUpperCase().slice(3);
      const med = /^\/article\/MED\/([1-9]\d*)$/i.exec(path);
      return med ? 'PMID:' + med[1] : '';
    } else if (host === 'openalex.org' || host === 'api.openalex.org') {
      const m = /^\/(?:works\/)?(W[1-9]\d*)$/i.exec(path);
      return m ? 'OPENALEX:' + m[1].toUpperCase() : '';
    } else if (host === 'pubmed.ncbi.nlm.nih.gov') {
      const m = /^\/([1-9]\d*)$/.exec(path);
      return m ? 'PMID:' + m[1] : '';
    } else if (!['doi.org', 'dx.doi.org', 'arxiv.org', 'export.arxiv.org'].includes(host)) return '';
  }
  const pmid = /^PMID:([1-9]\d*)$/i.exec(value);
  if (pmid) return 'PMID:' + pmid[1];
  const pmc = /^(?:PMC|PMCID:(?:PMC)?)([1-9]\d*)$/i.exec(value);
  if (pmc) return 'PMCID:' + pmc[1];
  const alex = /^(?:OPENALEX:)?(W[1-9]\d*)$/i.exec(value);
  if (alex) return 'OPENALEX:' + alex[1].toUpperCase();
  if (/^[a-f0-9]{40}$/i.test(value)) return value.toLowerCase();
  const d = doi(value);
  if (d) return 'DOI:' + d;
  const a = arxivId(value);
  return a ? 'ARXIV:' + a.replace(/v\d+$/i, '') : '';
}

function parse(args) {
  let count = 5, direction = 'both', id = '';
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '-n' || arg === '--count' || arg.startsWith('--count=')) {
      const value = arg.startsWith('--count=') ? arg.slice(8) : args[++i];
      if (!/^[1-9]\d{0,2}$/.test(value || '') || Number(value) > 100) return null;
      count = Number(value);
    } else if (arg === '--direction' || arg.startsWith('--direction=')) {
      direction = arg.startsWith('--direction=') ? arg.slice(12) : args[++i];
      if (!['both', 'incoming', 'outgoing'].includes(direction)) return null;
    } else if (arg.startsWith('-') || id || !(id = paperID(arg))) return null;
  }
  return id ? { id, count, directions: direction === 'both' ? ['incoming', 'outgoing'] : [direction] } : null;
}

function resultLink(p) {
  const open = publicLink(p.openAccessPdf?.url);
  if (open) return open;
  const d = doi(p.externalIds?.DOI);
  if (d) return 'https://doi.org/' + d.split('/').map(encodeURIComponent).join('/');
  const a = arxivId(p.externalIds?.ArXiv);
  if (a) return 'https://arxiv.org/abs/' + a;
  return publicLink(p.url) || (/^[a-f0-9]{40}$/i.test(p.paperId || '') ? 'https://www.semanticscholar.org/paper/' + p.paperId : '');
}

async function group(direction, id, count, context) {
  const [route, key, title] = DIRECTIONS[direction];
  const endpoint = new URL('https://api.semanticscholar.org/graph/v1/paper/' + encodeURIComponent(id) + '/' + route);
  endpoint.searchParams.set('fields', 'title,year,url,externalIds,openAccessPdf');
  endpoint.searchParams.set('limit', String(count));
  const auth = context.env.SEMANTIC_SCHOLAR_API_KEY?.trim();
  const payload = JSON.parse(await request(endpoint, context, auth ? { 'x-api-key': auth } : {}));
  if (!Array.isArray(payload?.data)) throw new Error('invalid response');
  return render(title, payload.data.slice(0, count).map(x => x?.[key]));
}

function render(title, records) {
  const papers = records.filter(p => p && typeof p.title === 'string' && terminalText(p.title));
  const lines = [title];
  if (!papers.length) {
    lines.push(records.length ? 'No usable paper metadata in this page.' : 'No indexed records returned.');
  } else {
    papers.forEach((p, i) => lines.push((i + 1) + '. ' + terminalText(p.title) + (Number.isInteger(p.year) ? ' (' + p.year + ')' : '')));
    lines.push('', 'Paper links');
    papers.forEach((p, i) => lines.push((i + 1) + '. ' + (resultLink(p) || 'No link available')));
  }
  return lines.join('\n');
}


function openAlexFallback(id, count, context) {
  if (!/^(?:DOI|ARXIV|PMID|OPENALEX):/.test(id)) return null;
  const [prefix, ...parts] = id.split(':');
  const stable = prefix.toLowerCase() + ':' + encodeURIComponent(parts.join(':'));
  const key = context.env.OPENALEX_API_KEY?.trim();
  const headers = key ? { Authorization: 'Bearer ' + key } : {};
  const base = 'https://api.openalex.org/works';
  // Only requested on a rate limit; a shared Promise avoids resolving twice
  // when both directions fail. Never send Semantic Scholar credentials here.
  let resolved;
  return async direction => {
    resolved ??= prefix === 'OPENALEX' ? Promise.resolve(parts[0]) : request(base + '/' + stable + '?select=id', context, headers)
      .then(raw => /^https:\/\/openalex\.org\/(W\d+)$/.exec(JSON.parse(raw)?.id)?.[1]);
    const work = await resolved;
    if (!work) throw new Error('unrecognized OpenAlex work');
    const url = new URL(base);
    url.searchParams.set('filter', (direction === 'incoming' ? 'cites:' : 'cited_by:') + work);
    url.searchParams.set('per_page', String(count));
    url.searchParams.set('select', 'id,title,doi,publication_year,open_access');
    const data = JSON.parse(await request(url, context, headers));
    if (!Array.isArray(data?.results)) throw new Error('invalid OpenAlex response');
    return render(DIRECTIONS[direction][2] + ' [OpenAlex]', data.results.slice(0, count).map(w => ({
      title: w?.title, year: w?.publication_year, externalIds: { DOI: w?.doi },
      url: w?.id, openAccessPdf: { url: w?.open_access?.is_oa === true ? w.open_access.oa_url : '' },
    })));
  };
}

function failure(error) {
  switch (error?.label) {
    case 'HTTP 429': return 'rate limit reached. Try again later or configure SEMANTIC_SCHOLAR_API_KEY.';
    case 'HTTP 401':
    case 'HTTP 403': return 'access denied. Check the optional Semantic Scholar API key.';
    case 'HTTP 404': return 'paper not found in Semantic Scholar.';
    case 'timeout': return 'Semantic Scholar timed out. Try again later.';
    default: return 'could not retrieve citation metadata from Semantic Scholar.';
  }
}

async function runCitations(args, overrides = {}) {
  const out = overrides.stdout || process.stdout, err = overrides.stderr || process.stderr;
  if (args.includes('--help') || args.includes('-h')) { out.write(HELP); return 0; }
  const input = parse(args);
  if (!input) { err.write('Invalid citation arguments.\n' + HELP); return 2; }
  const env = overrides.env || process.env;
  let dispatcher;
  try {
    if (!overrides.fetch) {
      dispatcher = env.HTTPS_PROXY || env.https_proxy || env.HTTP_PROXY || env.http_proxy ? new EnvHttpProxyAgent() : new Agent();
    }
    const context = { fetch: overrides.fetch || undiciFetch, env, dispatcher, timeoutMs: overrides.timeoutMs || 6500 };
    const fallback = openAlexFallback(input.id, input.count, context);
    const results = await Promise.allSettled(input.directions.map(async d => {
      try { return await (input.id.startsWith('OPENALEX:') ? fallback(d) : group(d, input.id, input.count, context)); }
      catch (error) {
        if (error?.label === 'HTTP 429' && fallback) {
          try { return await fallback(d); }
          catch { /* Preserve the actionable original error if both fail. */ }
        }
        throw error;
      }
    }));
    let failed = false;
    for (const [i, r] of results.entries()) {
      if (r.status === 'fulfilled') out.write(r.value + '\n\n');
      else { failed = true; err.write('ScholarDex: ' + input.directions[i] + ': ' + (input.id.startsWith('OPENALEX:') ? 'could not retrieve citation metadata from OpenAlex.' : failure(r.reason)) + '\n'); }
    }
    return failed ? 1 : 0;
  } finally {
    if (dispatcher) await dispatcher.destroy().catch(() => {});
  }
}

module.exports = { runCitations, paperID };
