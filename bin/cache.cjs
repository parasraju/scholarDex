'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
const { createHash } = require('node:crypto');

const VERSION = 1;
const CACHE_TTL_MS = 6 * 60 * 60 * 1000;
const MAX_ENTRY_BYTES = 128 * 1024;
const sources = ['arxiv', 'huggingface', 'europe_pmc', 'openalex', 'semantic', 'crossref'];
const strings = ['title', 'source', 'url', 'doi', 'arxivId', 'abstract', 'oaUrl', 'pdfUrl', 'pmcid'];
const publicFields = new Set([...strings, 'year', 'citations', 'authors']);

const unsafe = /[\p{Cc}\p{Cf}]/u;
const safeText = value => typeof value === 'string' && !unsafe.test(value);

function cacheableLink(value) {
  if (!value) return true;
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password &&
      ![...url.searchParams.keys()].some(k => /token|secret|signature|credential|^(?:api.?key|key|sig|auth|password|policy)$/i.test(k));
  } catch { return false; }
}

// Persist only the normalized public-paper schema, never transport options,
// request headers, the raw query, provider envelopes, or signed download links.
function cacheable(rows, limit) {
  return Array.isArray(rows) && rows.length > 0 && rows.length <= limit &&
    rows.every(p => p && typeof p === 'object' && Object.keys(p).every(k => publicFields.has(k)) &&
      strings.every(k => typeof p[k] === 'string' && (k === 'abstract' ? !unsafe.test(p[k].replace(/[\r\n\t]/g, '')) : safeText(p[k]))) && p.title.length > 0 &&
      Number.isSafeInteger(p.year) && Number.isSafeInteger(p.citations) &&
      Array.isArray(p.authors) && p.authors.every(safeText) &&
      [p.url, p.oaUrl, p.pdfUrl].every(cacheableLink));
}

function createSearchCache({ baseDir, now = Date.now }) {
  const directory = path.join(baseDir, 'search-v' + VERSION);
  async function read(file, key, limit) {
    let handle;
    try {
      handle = await fs.open(file, 'r');
      const stat = await handle.stat();
      if (!stat.isFile() || stat.size <= 0 || stat.size > MAX_ENTRY_BYTES) return null;
      const data = JSON.parse(await handle.readFile('utf8'));
      const age = now() - data.at;
      if (data.version === VERSION && data.key === key && Number.isSafeInteger(data.at) &&
          age >= 0 && age < CACHE_TTL_MS && cacheable(data.rows, limit)) return data.rows;
    } catch { /* Missing, corrupt, unsupported or inaccessible entries are misses. */ }
    finally { if (handle) await handle.close().catch(() => {}); }
    return null;
  }

  async function write(file, key, rows) {
    // A slot on disk is replaced, not appended to. Readers check the full
    // digest, so two searches assigned the same slot only evict, never mix.
    const data = JSON.stringify({ version: VERSION, key, at: now(), rows });
    if (Buffer.byteLength(data) > MAX_ENTRY_BYTES) return;
    const temp = file + '.pending';
    let handle;
    let own = false;
    try {
      await fs.mkdir(directory, { recursive: true, mode: 0o700 });
      try {
        handle = await fs.open(temp, 'wx', 0o600);
        own = true;
      } catch (err) {
        // Simultaneous writers needn't block search. A crash leaves at most
        // one pending file per slot; reclaim it on a later visit.
        if (err.code === 'EEXIST') {
          const stat = await fs.lstat(temp);
          if (stat.isFile() && Date.now() - stat.mtimeMs > CACHE_TTL_MS) await fs.unlink(temp);
        }
        return;
      }
      await handle.writeFile(data, 'utf8');
      await handle.close(); handle = null;
      await fs.rename(temp, file);
      own = false;
    } catch { /* Caching is optional, including when permissions/disk space change. */ }
    finally {
      if (handle) await handle.close().catch(() => {});
      if (own) await fs.unlink(temp).catch(() => {});
    }
  }

  return {
    async load({ source, query, limit, openAccessOnly }, fetchRows, mode = 'default') {
      const provider = sources.indexOf(source);
      if (mode === 'off' || provider < 0) return fetchRows();
      const key = createHash('sha256').update(JSON.stringify([VERSION, source, query.trim(), limit, openAccessOnly])).digest('hex');
      // Separate provider banks prevent two results of the same all-source search
      // from evicting each other. Each provider owns 42 of 252 slots.
      const slot = provider * 42 + parseInt(key.slice(0, 8), 16) % 42;
      const file = path.join(directory, String(slot) + '.json');
      if (mode !== 'refresh') {
        const hit = await read(file, key, limit);
        if (hit !== null) return hit;
      }
      // Only successful, nonempty provider results are saved; never persist a
      // timeout, 429, malformed record, or failure disguised as an empty list.
      const rows = await fetchRows();
      if (cacheable(rows, limit)) await write(file, key, rows);
      return rows;
    }
  };
}

module.exports = { createSearchCache, CACHE_TTL_MS, MAX_ENTRY_BYTES };
