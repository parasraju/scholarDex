'use strict';
// Preload only in the isolated npm consumer, before the CLI loads undici.
// A second call for an identical query (including from a new process) is a failure.
const fs = require('node:fs');
const path = require('node:path');
const { createRequire } = require('node:module');
const { strict: assert } = require('node:assert');
const consumer = createRequire(path.join(process.cwd(), 'package.json'));
const fromPackage = createRequire(consumer.resolve('scholardex/package.json'));
const undici = fromPackage('undici');
undici.fetch = async (url) => {
  fs.appendFileSync('calls.txt', 'fetch\n');
  const endpoint = new URL(url);
  assert.equal(endpoint.origin + endpoint.pathname, 'https://huggingface.co/api/papers/search');
  assert.equal(endpoint.searchParams.get('q'), 'packed fixture');
  return new Response(JSON.stringify({ papers: [{ paper: {
    id: '2401.00001', title: 'Offline fixture', authors: [{ name: 'Fixture Author' }],
  } }] }), { headers: { 'content-type': 'application/json' } });
};
