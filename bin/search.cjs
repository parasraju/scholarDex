'use strict';

// Plain search fast path: the same public provider APIs as the Python SDK,
// without Python discovery, dependency installation or AI API calls.
const { SaxesParser } = require('saxes');
const { fetch: undiciFetch, EnvHttpProxyAgent, Agent } = require('undici');

const SOURCES = ['arxiv', 'huggingface', 'europe_pmc', 'openalex', 'semantic', 'crossref'];
const USER_AGENT = 'ScholarDex/1.1.1 (+https://github.com/parasraju/scholarDex)';
const DEFAULT_TIMEOUT_MS = 4500;
const METADATA_TIMEOUT_MS = 2500;
const MAX_RESPONSE_BYTES = 8 * 1024 * 1024;
const DEFAULT_LIMIT = 5;
const ARXIV_NS = 'http://arxiv.org/schemas/atom';
const ATOM_NS = 'http://www.w3.org/2005/Atom';

function parseSearch(args) {
  const tokens = [...args];
  let banner = true;
  if (tokens[0] === '--no-banner') {
    tokens.shift();
    banner = false;
  }
  if (tokens.shift() !== 'search') return null;
  const query = [];
  const sources = [];
  let count = DEFAULT_LIMIT;
  let openAccessOnly = true;
  let cacheMode;
  let literal = false;
  for (let i = 0; i < tokens.length; i++) {
    const arg = tokens[i];
    if (literal) {
      query.push(arg);
    } else if (arg === '--') {
      literal = true;
    } else if (arg === '--refresh' || arg === '--no-cache') {
      const mode = arg === '--refresh' ? 'refresh' : 'off';
      if (cacheMode && cacheMode !== mode) return null;
      cacheMode = mode;
    } else if (arg === '--include-all') {
      openAccessOnly = false;
    } else if (arg === '--open-access-only') {
      openAccessOnly = true;
    } else if (arg === '--count' || arg === '-n' || arg.startsWith('--count=')) {
      const value = arg.startsWith('--count=') ? arg.slice(8) : tokens[++i];
      if (!value || !/^\d+$/.test(value) || Number(value) < 1 || Number(value) > 15) return null;
      count = Number(value);
    } else if (arg === '--source' || arg.startsWith('--source=')) {
      const value = arg.startsWith('--source=') ? arg.slice(9) : tokens[++i];
      if (!value || value.startsWith('-')) return null;
      sources.push(value.toLowerCase().replace(/-/g, '_'));
    } else if (arg.startsWith('-')) {
      // Help, summarize and unknown/malformed options use the existing CLI path.
      return null;
    } else {
      query.push(arg);
    }
  }
  const text = query.join(' ').trim();
  if (!text) return null;
  return { query: text, limit: count, openAccessOnly, sources, banner, ...(cacheMode ? { cacheMode } : {}) };
}

const str = value => typeof value === 'string' ? value.trim() : '';
const obj = value => value && typeof value === 'object' && !Array.isArray(value) ? value : {};
const arr = value => Array.isArray(value) ? value : [];
const num = (value, fallback = 0) => {
  if (typeof value !== 'number' && typeof value !== 'string') return fallback;
  const n = Number(value);
  return Number.isFinite(n) && str(String(value)) !== '' ? Math.trunc(n) : fallback;
};
const decode = value => { try { return decodeURIComponent(value); } catch { return value; } };
const terminalText = value => str(value).replace(/[\p{Cc}\p{Cf}]/gu, ' ').replace(/\s+/gu, ' ').trim();
const markup = value => terminalText(str(value).replace(/<[^>]+>/g, ' ')
  .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'"));

function publicLink(value) {
  const raw = str(value);
  if (!raw || /[\p{Cc}\p{Cf}\s]/u.test(raw)) return '';
  try {
    const url = new URL(raw);
    return ['https:', 'http:'].includes(url.protocol) && url.hostname && !url.username && !url.password ? raw : '';
  } catch { return ''; }
}

function doi(value) {
  let raw = str(value);
  try {
    const url = new URL(raw);
    if (['http:', 'https:'].includes(url.protocol) && ['doi.org', 'dx.doi.org'].includes(url.hostname)) {
      raw = decode(url.pathname.replace(/^\/+/, ''));
    }
  } catch { /* Bare DOI. */ }
  raw = raw.replace(/^doi:\s*/i, '');
  return /^10\.\d{4,9}\/\S+$/i.test(raw) && !/[\p{Cc}\p{Cf}]/u.test(raw) ? raw : '';
}

function arxivId(value) {
  let raw = str(value).replace(/^arxiv:\s*/i, '');
  try {
    const url = new URL(raw);
    if (['http:', 'https:'].includes(url.protocol) &&
        ['arxiv.org', 'www.arxiv.org', 'export.arxiv.org'].includes(url.hostname)) {
      const path = decode(url.pathname.replace(/^\/+|\/+$/g, ''));
      const match = /^(?:abs|pdf|html)\/(.+)$/.exec(path);
      raw = match ? match[1] : '';
    }
  } catch { /* Bare arXiv ID. */ }
  raw = raw.replace(/\.pdf$/i, '');
  return /^(?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*\/\d{7})(?:v\d+)?$/i.test(raw) ? raw : '';
}

const paper = fields => ({
  title: '', authors: [], year: 0, source: '', url: '', doi: '', arxivId: '',
  citations: 0, abstract: '', oaUrl: '', pdfUrl: '', pmcid: '', ...fields
});
const hasOA = p => Boolean(p.oaUrl || p.pdfUrl || p.pmcid);
const titleKey = value => str(value).normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
const doiKey = value => decode(str(value)).toLowerCase().replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/, '');
const arxivKey = value => str(value).toLowerCase().replace(/v\d+$/i, '');

function identityPairs(a, b) {
  return [[doiKey(a.doi), doiKey(b.doi)], [arxivKey(a.arxivId), arxivKey(b.arxivId)],
    [a.pmcid.toUpperCase(), b.pmcid.toUpperCase()]];
}
const conflicts = pairs => pairs.some(([x, y]) => x && y && x !== y);

function samePaper(a, b) {
  const pairs = identityPairs(a, b);
  if (conflicts(pairs)) return false;
  if (pairs.some(([x, y]) => x && x === y)) return true;
  if (!titleKey(a.title) || titleKey(a.title) !== titleKey(b.title)) return false;
  if (a.year && b.year && Math.abs(a.year - b.year) > 1) return false;
  if (a.authors.length && b.authors.length) {
    const lastNames = names => new Set(names.map(name => str(name).toLowerCase().split(/\s+/).pop()).filter(Boolean));
    const names = lastNames(a.authors);
    if (![...lastNames(b.authors)].some(name => names.has(name))) return false;
  }
  return true;
}

function merge(a, b) {
  const [primary, other] = b.citations > a.citations ? [b, a] : [a, b];
  return paper({
    ...primary,
    authors: other.authors.length > primary.authors.length ? other.authors : primary.authors,
    year: primary.year || other.year,
    url: primary.url || other.url,
    doi: primary.doi || other.doi,
    arxivId: primary.arxivId || other.arxivId,
    citations: Math.max(a.citations, b.citations),
    abstract: a.abstract.length >= b.abstract.length ? a.abstract : b.abstract,
    oaUrl: primary.oaUrl || other.oaUrl,
    pdfUrl: primary.pdfUrl || other.pdfUrl,
    pmcid: primary.pmcid || other.pmcid
  });
}

function dedupe(papers) {
  // Identify ambiguous aliases against the entire result set before merging.
  // Otherwise a weak title-only record arriving first can donate its abstract
  // to the wrong DOI before the conflicting work has even been seen.
  const ambiguousAliases = new Set(papers.filter(p => {
    const matches = papers.filter(other => p !== other && samePaper(p, other));
    return matches.some((a, i) => matches.slice(i + 1).some(b => conflicts(identityPairs(a, b))));
  }));
  const output = [];
  for (let p of papers) {
    if (ambiguousAliases.has(p)) continue;
    if (!titleKey(p.title)) continue;
    const indices = output.flatMap((old, i) => samePaper(old, p) ? [i] : []);
    // A title-only match can point to multiple *different* works. Do not use
    // that ambiguous record to collapse or attach metadata to either one.
    const ambiguous = indices.some((i, n) => indices.slice(n + 1)
      .some(j => conflicts(identityPairs(output[i], output[j]))));
    if (!indices.length || ambiguous) {
      output.push(p);
      continue;
    }
    for (const i of [...indices].reverse()) p = merge(output.splice(i, 1)[0], p);
    output.splice(indices[0], 0, p);
  }
  return output.concat([...ambiguousAliases].filter(p => titleKey(p.title)));
}

const compareText = (a, b) => a < b ? -1 : a > b ? 1 : 0;
function rank(papers) {
  return [...papers].sort((a, b) =>
    b.citations - a.citations || b.year - a.year ||
    compareText(titleKey(a.title), titleKey(b.title)) ||
    compareText(a.doi || a.url, b.doi || b.url));
}

function endpoint(base, params) {
  const url = new URL(base);
  for (const [key, value] of Object.entries(params)) url.searchParams.set(key, String(value));
  return url.href;
}

function arxivQuery(query) {
  // Each term needs an explicit field in arXiv's Atom syntax.
  const parts = query.match(/"[^"]*"|'[^']*'|\S+/g) || [];
  return parts.map(term => term.replace(/^["']|["']$/g, '')).filter(Boolean)
    .map(term => 'all:"' + term.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"').join(' AND ');
}

function parseArxiv(xml) {
  const entries = [];
  let current = null;
  const stack = [];
  const parser = new SaxesParser({ xmlns: true });
  parser.on('doctype', () => { throw new Error('Unexpected DTD in paper feed'); });
  parser.on('error', error => { throw error; });
  parser.on('opentag', tag => {
    const frame = { uri: tag.uri, local: tag.local, text: '' };
    stack.push(frame);
    if (tag.uri === ATOM_NS && tag.local === 'entry') current = { authors: [] };
  });
  parser.on('text', text => { if (stack.length) stack[stack.length - 1].text += text; });
  parser.on('cdata', text => { if (stack.length) stack[stack.length - 1].text += text; });
  parser.on('closetag', () => {
    const node = stack.pop();
    const parent = stack[stack.length - 1];
    if (!current) return;
    const text = terminalText(node.text);
    if (node.uri === ATOM_NS && parent?.local === 'entry') {
      if (['id', 'title', 'published', 'summary'].includes(node.local)) current[node.local] = text;
    } else if (node.uri === ATOM_NS && node.local === 'name' && parent?.local === 'author' && text) {
      current.authors.push(text);
    } else if (node.uri === ARXIV_NS && node.local === 'doi') {
      current.doi = text;
    }
    if (node.uri === ATOM_NS && node.local === 'entry') {
      const ident = arxivId(current.id);
      if (ident && current.title) {
        const url = 'https://arxiv.org/abs/' + ident;
        entries.push(paper({ title: current.title, authors: current.authors,
          year: num(str(current.published).slice(0, 4)), source: 'arXiv', url, oaUrl: url,
          pdfUrl: 'https://arxiv.org/pdf/' + ident, arxivId: ident,
          doi: doi(current.doi), abstract: str(current.summary) }));
      }
      current = null;
    }
  });
  parser.write(xml).close();
  return entries;
}

function huggingfaceItem(item) {
  const wrapped = obj(item.paper);
  const raw = Object.keys(wrapped).length ? wrapped : item;
  const ident = arxivId(raw.id);
  if (!ident || !str(raw.title)) return paper({});
  return paper({
    title: terminalText(raw.title), year: num(str(raw.publishedAt).slice(0, 4)),
    authors: arr(raw.authors).map(a => str(typeof a === 'string' ? a : obj(a).name)).filter(Boolean),
    source: 'Hugging Face Papers', url: 'https://huggingface.co/papers/' + ident,
    oaUrl: 'https://arxiv.org/abs/' + ident, pdfUrl: 'https://arxiv.org/pdf/' + ident,
    arxivId: ident, abstract: str(raw.summary)
  });
}

function europeItem(item) {
  const id = str(item.id);
  const source = str(item.source);
  const pmc = (str(item.pmcid) || (source === 'PMC' ? id : '')).toUpperCase();
  const open = str(item.isOpenAccess).toUpperCase() === 'Y';
  const pmcid = open && /^PMC\d+$/.test(pmc) ? pmc : '';
  let oaUrl = pmcid ? 'https://europepmc.org/articles/' + pmcid : '';
  let pdfUrl = '';
  if (open) for (const link of arr(obj(item.fullTextUrlList).fullTextUrl).map(obj)) {
    if (!['OA', 'F'].includes(str(link.availabilityCode).toUpperCase())) continue;
    const url = publicLink(link.url);
    if (!url) continue;
    if (str(link.documentStyle).toLowerCase() === 'pdf') pdfUrl ||= url;
    oaUrl ||= url;
  }
  let authors = arr(obj(item.authorList).author).map(obj)
    .map(a => str(a.fullName) || [str(a.firstName), str(a.lastName)].filter(Boolean).join(' ')).filter(Boolean);
  if (!authors.length) authors = str(item.authorString).split(',').map(str).filter(Boolean);
  const identifier = doi(item.doi);
  return paper({
    title: markup(item.title), authors, year: num(item.pubYear), source: 'Europe PMC',
    url: /^[A-Z]+$/.test(source) && /^[A-Za-z0-9.-]+$/.test(id)
      ? `https://europepmc.org/article/${source}/${id}` : identifier ? 'https://doi.org/' + identifier : '',
    doi: identifier, citations: num(item.citedByCount), abstract: markup(item.abstractText),
    oaUrl: oaUrl || pdfUrl, pdfUrl, pmcid
  });
}

function openalexAbstract(index) {
  const words = new Map();
  for (const [word, positions] of Object.entries(obj(index))) {
    for (const pos of arr(positions)) if (Number.isInteger(pos) && pos >= 0 && pos < 100000) words.set(pos, word);
  }
  return [...words.entries()].sort(([a], [b]) => a - b).map(([, word]) => word).join(' ');
}

function openalexItem(item) {
  const ids = obj(item.ids), access = obj(item.open_access), loc = obj(item.best_oa_location);
  const open = access.is_oa === true;
  let oaUrl = open ? publicLink(access.oa_url) : '';
  let pdfUrl = '';
  if (open && loc.is_oa === true) {
    pdfUrl = publicLink(loc.pdf_url);
    oaUrl ||= publicLink(loc.landing_page_url);
  }
  if (oaUrl && !pdfUrl && new URL(oaUrl).pathname.toLowerCase().endsWith('.pdf')) pdfUrl = oaUrl;
  const identifier = doi(item.doi) || doi(ids.doi);
  const preprint = arxivId(ids.arxiv);
  if (preprint && !oaUrl) {
    oaUrl = 'https://arxiv.org/abs/' + preprint;
    pdfUrl = 'https://arxiv.org/pdf/' + preprint;
  }
  return paper({
    title: terminalText(item.title) || terminalText(item.display_name),
    authors: arr(item.authorships).map(a => str(obj(obj(a).author).display_name)).filter(Boolean),
    year: num(item.publication_year), source: 'OpenAlex',
    url: identifier ? 'https://doi.org/' + identifier : publicLink(item.id), doi: identifier,
    arxivId: preprint, citations: num(item.cited_by_count),
    abstract: openalexAbstract(item.abstract_inverted_index), oaUrl: oaUrl || pdfUrl, pdfUrl
  });
}

function semanticItem(item) {
  const ids = obj(item.externalIds);
  const pdfUrl = publicLink(obj(item.openAccessPdf).url);
  return paper({
    title: terminalText(item.title), authors: arr(item.authors).map(a => str(obj(a).name)).filter(Boolean),
    year: num(item.year), source: 'Semantic Scholar', url: publicLink(item.url),
    doi: doi(ids.DOI), arxivId: arxivId(ids.ArXiv), citations: num(item.citationCount),
    abstract: str(item.abstract), oaUrl: pdfUrl, pdfUrl
  });
}

function crossrefItem(item) {
  const id = doi(item.DOI);
  const year = ['issued', 'published-print', 'published-online']
    .map(k => num(arr(arr(obj(item[k])['date-parts'])[0])[0])).find(Boolean) || 0;
  return paper({
    title: markup(arr(item.title)[0]),
    authors: arr(item.author).map(obj)
      .map(a => [str(a.given), str(a.family)].filter(Boolean).join(' ') || str(a.name)).filter(Boolean),
    year, source: 'Crossref', url: publicLink(item.URL) || (id ? 'https://doi.org/' + id : ''),
    doi: id, citations: num(item['is-referenced-by-count']), abstract: markup(item.abstract)
  });
}

class ProviderError extends Error {
  constructor(label) { super(label); this.label = label; }
}

class InvalidSearchArgument extends ProviderError {}

async function boundedBody(response) {
  const contentLength = Number(response.headers?.get?.('content-length') || 0);
  if (contentLength > MAX_RESPONSE_BYTES) {
    await response.body?.cancel?.();
    throw new ProviderError('response too large');
  }
  if (!response.body?.getReader) {
    const text = await response.text();
    if (Buffer.byteLength(text) > MAX_RESPONSE_BYTES) throw new ProviderError('response too large');
    return text;
  }
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_RESPONSE_BYTES) {
        await reader.cancel();
        throw new ProviderError('response too large');
      }
      chunks.push(Buffer.from(value));
    }
    return Buffer.concat(chunks, total).toString('utf8');
  } finally {
    reader.releaseLock();
  }
}

async function request(url, context, headers = {}) {
  const controller = new AbortController();
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new ProviderError('timeout'));
    }, context.timeoutMs);
  });
  const get = async () => {
    const options = {
      headers: { 'User-Agent': USER_AGENT, ...headers },
      redirect: 'error',
      signal: controller.signal
    };
    if (context.dispatcher) options.dispatcher = context.dispatcher;
    const response = await context.fetch(url, options);
    if (!response.ok) {
      await response.body?.cancel?.();
      throw new ProviderError('HTTP ' + response.status);
    }
    return boundedBody(response);
  };
  try {
    return await Promise.race([get(), timeout]);
  } finally {
    clearTimeout(timer);
  }
}

// Missing/malformed result envelopes are provider failures, not zero matches.
function resultRows(value) {
  if (!Array.isArray(value)) throw new ProviderError('invalid response');
  return value;
}

async function fetchPapers(source, query, limit, context, openAccessOnly) {
  const json = async (url, headers) => JSON.parse(await request(url, context, headers));
  if (source === 'arxiv') {
    return parseArxiv(await request(endpoint('https://export.arxiv.org/api/query', {
      search_query: arxivQuery(query), start: 0, max_results: limit, sortBy: 'relevance'
    }), context)).slice(0, limit);
  }
  if (source === 'huggingface') {
    const data = await json(endpoint('https://huggingface.co/api/papers/search', { q: query.slice(0, 250), limit }));
    return resultRows(Array.isArray(data) ? data : obj(data).papers).map(obj).map(huggingfaceItem)
      .filter(p => p.title).slice(0, limit);
  }
  if (source === 'europe_pmc') {
    const data = await json(endpoint('https://www.ebi.ac.uk/europepmc/webservices/rest/search', {
      query: openAccessOnly ? '(' + query + ') AND OPEN_ACCESS:Y' : query, format: 'json', resultType: 'core', pageSize: limit
    }));
    return resultRows(obj(obj(data).resultList).result).map(obj)
      .map(europeItem)
      .filter(p => p.title && (!openAccessOnly || hasOA(p))).slice(0, limit);
  }
  if (source === 'openalex') {
    const key = str(context.env.OPENALEX_API_KEY);
    const data = await json(endpoint('https://api.openalex.org/works', {
      search: query, ...(openAccessOnly && { filter: 'is_oa:true' }), per_page: limit,
      select: 'id,doi,title,display_name,publication_year,authorships,cited_by_count,abstract_inverted_index,open_access,best_oa_location,ids'
    }), key ? { Authorization: 'Bearer ' + key } : {});
    return resultRows(obj(data).results).map(obj).map(openalexItem)
      .filter(p => p.title && (!openAccessOnly || hasOA(p))).slice(0, limit);
  }
  if (source === 'semantic') {
    const key = str(context.env.SEMANTIC_SCHOLAR_API_KEY);
    const data = await json(endpoint('https://api.semanticscholar.org/graph/v1/paper/search', {
      query, limit, fields: 'title,authors,year,externalIds,abstract,citationCount,url,openAccessPdf', ...(openAccessOnly && { openAccessPdf: '' })
    }), key ? { 'x-api-key': key } : {});
    return resultRows(obj(data).data).map(obj).map(semanticItem).filter(p => p.title && (!openAccessOnly || hasOA(p))).slice(0, limit);
  }
  if (source === 'crossref') {
    const data = await json(endpoint('https://api.crossref.org/works', {
      query, rows: limit, select: 'title,author,issued,DOI,abstract,URL,is-referenced-by-count'
    }));
    return resultRows(obj(obj(data).message).items).map(obj).map(crossrefItem).filter(p => p.title).slice(0, limit);
  }
  return [];
}

async function searchPapers(options, context) {
  const selected = options.sources?.length ? options.sources : SOURCES;
  const unknown = selected.filter(source => !SOURCES.includes(source));
  if (unknown.length) throw new InvalidSearchArgument('Unknown research source. Available: ' + SOURCES.join(', '));
  // Promise.all retains input order, so arrival time cannot affect rank/deduplication.
  const groups = await Promise.all(SOURCES.filter(source => selected.includes(source)).map(async source => {
    try {
      // Crossref is metadata-only: give it a smaller budget when other sources
      // are also supplying OA links. Keep the full budget in metadata mode.
      const providerContext = source === 'crossref' && options.openAccessOnly && selected.length > 1
        ? { ...context, timeoutMs: Math.min(context.timeoutMs, METADATA_TIMEOUT_MS) } : context;
      const fetchRows = () => fetchPapers(source, options.query, options.limit, providerContext, options.openAccessOnly);
      return context.cache
        ? await context.cache.load({ source, query: options.query, limit: options.limit, openAccessOnly: options.openAccessOnly }, fetchRows, options.cacheMode)
        : await fetchRows();
    } catch (error) {
      const label = error instanceof ProviderError ? error.label : error?.name === 'AbortError' ? 'timeout' : 'request failed';
      context.stderr.write(`Research source ${source} unavailable (${label}).\n`);
      return null;
    }
  }));
  if (groups.every(group => group === null)) throw new ProviderError('All selected research sources are unavailable. Retry later.');
  const papers = rank(dedupe(groups.filter(group => group !== null).flat()));
  return options.openAccessOnly ? papers.filter(hasOA) : papers;
}

function truncate(text, width) {
  const chars = [...text];
  let cells = 0, truncated = '';
  for (const char of chars) {
    const next = /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe10-\ufe6f\uff00-\uff60\uffe0-\uffe6\u{1f300}-\u{1faff}]/u.test(char) ? 2 : /\p{M}/u.test(char) ? 0 : 1;
    if (cells + next > width) break;
    truncated += char;
    cells += next;
  }
  return { text: truncated, cells, clipped: truncated.length < text.length };
}
function cell(text, width, right = false) {
  text = terminalText(String(text));
  let item = truncate(text, width);
  if (item.clipped && width >= 3) {
    item = truncate(text, width - 3);
    item.text += '...'; item.cells += 3;
  }
  const pad = ' '.repeat(Math.max(0, width - item.cells));
  return right ? pad + item.text : item.text + pad;
}
function citationIdentifier(p) {
  // Use the same validator as the citations command so every displayed ID is usable.
  const { paperID } = require('./citations.cjs');
  for (const candidate of [p.arxivId, p.doi, p.pmcid, p.url, p.oaUrl, p.pdfUrl]) {
    const id = paperID(candidate);
    if (id) return id.replace(/^(?:DOI|ARXIV|OPENALEX):/, '').replace(/^PMCID:/, 'PMC');
  }
  return '';
}
function formatResults(papers, query, columns = 100) {
  const ids = papers.map(citationIdentifier);
  const compact = columns < 72;
  const wide = columns >= 100;
  const rows = papers.map((p, i) => {
    const common = [i + 1, p.title, ids[i] || '-'];
    const cites = p.citations > 0 ? p.citations : '-';
    return compact ? [...common, cites] : [...common, p.year || '?', cites,
      p.source || 'unknown', hasOA(p) ? 'Free link' : p.abstract ? 'Abstract' : 'Metadata'];
  });
  const idWidth = Math.max(8, Math.min(wide ? 24 : 15, Math.max(...ids.map(id => id.length), 8)));
  const widths = compact ? [3, 0, idWidth, 5] : [3, 0, idWidth, 4, 5, wide ? 16 : 9, 9];
  const overhead = widths.reduce((sum, width) => sum + width, 0) + 3 * widths.length + 1;
  widths[1] = Math.max(8, Math.min(64, columns - overhead));
  const heading = compact ? ['#', 'Title', 'Paper ID', 'Cites'] : ['#', 'Title', 'Paper ID', 'Year', 'Cites', 'Source', 'Access'];
  const rule = '+' + widths.map(w => '-'.repeat(w + 2)).join('+') + '+';
  const row = data => '| ' + data.map((val, i) => cell(val, widths[i], (compact ? [0, 3] : [0, 3, 4]).includes(i))).join(' | ') + ' |';
  const lines = ['Results for "' + terminalText(query) + '"', rule, row(heading), rule,
    ...rows.map(row), rule, '', 'Paper links'];
  for (const [i, p] of papers.entries()) {
    const url = publicLink(p.oaUrl) || publicLink(p.pdfUrl) || publicLink(p.url) ||
      (doi(p.doi) ? 'https://doi.org/' + doi(p.doi) : '');
    lines.push(`${i + 1}. ${url || 'No link available'}`);
    if (ids[i] && truncate(ids[i], widths[2]).clipped) lines.push('   Paper ID: ' + ids[i]);
  }
  return lines.join('\n') + '\n';
}

async function runSearch(options, overrides = {}) {
  const output = overrides.stdout || process.stdout;
  const error = overrides.stderr || process.stderr;
  let dispatcher;
  const context = {
    fetch: overrides.fetch || undiciFetch,
    timeoutMs: overrides.timeoutMs || DEFAULT_TIMEOUT_MS,
    env: overrides.env || process.env,
    stderr: error
  };
  try {
    if (overrides.cache) context.cache = overrides.cache;
    else if (!overrides.fetch && options.cacheMode !== 'off') {
      const { createSearchCache } = require('./cache.cjs');
      const { cacheBase } = require('./scholardex.cjs');
      context.cache = createSearchCache({ baseDir: cacheBase(context.env) });
    }
    // Avoid creating a proxy agent in mock tests; environment routing supports
    // HTTPS_PROXY, HTTP_PROXY and NO_PROXY without embedding credentials.
    if (!overrides.fetch) {
      const useProxy = EnvHttpProxyAgent &&
        (context.env.HTTPS_PROXY || context.env.https_proxy || context.env.HTTP_PROXY || context.env.http_proxy);
      dispatcher = useProxy ? new EnvHttpProxyAgent() : new Agent();
      context.dispatcher = dispatcher;
    }
    const papers = await searchPapers(options, context);
    if (!papers.length) {
      error.write(options.openAccessOnly
        ? 'No known open-access results. Try --include-all for metadata-only matches.\n'
        : 'No results found. Check provider warnings or try another query.\n');
      return 1;
    }
    output.write(formatResults(papers, options.query, output.columns || 100));
    return 0;
  } catch (err) {
    error.write(err instanceof ProviderError ? err.label + '\n' : 'Search could not complete.\n');
    return err instanceof InvalidSearchArgument ? 2 : 1;
  } finally {
    // No abandoned connection should keep a one-off npx process alive.
    if (dispatcher) await dispatcher.destroy().catch(() => {});
  }
}

module.exports = { parseSearch, runSearch, parseArxiv, dedupe, rank, formatResults, request, doi, arxivId, publicLink, terminalText, ProviderError };
