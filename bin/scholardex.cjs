#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const cp = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const PACKAGE_ROOT = path.resolve(__dirname, '..');
const PYTHON_PROBE = 'import json,sys; print(json.dumps({"version":list(sys.version_info[:3]),"executable":sys.executable}))';
const RUNTIME_PROBE = 'import importlib.metadata; from scholardex.cli import app; print(importlib.metadata.version("scholardex"))';
const PROBE_TIMEOUT = 15000;
const BOOTSTRAP_TIMEOUT = 15 * 60 * 1000;
const LOCK_GRACE = 30000;

class LauncherError extends Error {}

function pythonEnvironment(env = process.env) {
  // Isolated mode handles the interpreter itself; scrub inherited path
  // settings too because venv/ensurepip and pip launch subprocesses.
  return Object.fromEntries(Object.entries(env).filter(([key]) => (
    !['PYTHONPATH', 'PYTHONHOME', 'PYTHONUSERBASE'].includes(key.toUpperCase())
  )));
}

function bootstrapEnvironment(env = process.env, platform = process.platform) {
  // An environmental PIP_TARGET/PIP_PREFIX/PIP_PYTHON or a user's pip.conf
  // must never redirect this installation outside its venv. Retain ordinary
  // package index, network, certificate and pip cache settings.
  const networkPip = new Set([
    'PIP_INDEX_URL', 'PIP_EXTRA_INDEX_URL', 'PIP_NO_INDEX', 'PIP_FIND_LINKS',
    'PIP_PROXY', 'PIP_CERT', 'PIP_CLIENT_CERT', 'PIP_TRUSTED_HOST',
    'PIP_TIMEOUT', 'PIP_RETRIES', 'PIP_CACHE_DIR', 'PIP_NO_CACHE_DIR',
  ]);
  const sanitized = Object.fromEntries(Object.entries(pythonEnvironment(env)).filter(([key]) => (
    !key.toUpperCase().startsWith('PIP_') || networkPip.has(key.toUpperCase())
  )));
  sanitized.PIP_CONFIG_FILE = platform === 'win32' ? 'NUL' : '/dev/null';
  return sanitized;
}

function runProbe(executable, args, env, spawnSync = cp.spawnSync) {
  try {
    return spawnSync(executable, args, {
      env: pythonEnvironment(env),
      shell: false,
      windowsHide: true,
      encoding: 'utf8',
      timeout: PROBE_TIMEOUT,
      maxBuffer: 128 * 1024,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  } catch {
    return null;
  }
}

function discoverPython({ env = process.env, platform = process.platform, spawnSync = cp.spawnSync } = {}) {
  const explicit = typeof env.SCHOLARDEX_PYTHON === 'string' && env.SCHOLARDEX_PYTHON.trim();
  const candidates = explicit
    ? [{ command: explicit, args: [] }]
    : platform === 'win32'
      ? [{ command: 'py', args: ['-3'] }, { command: 'python', args: [] }, { command: 'python3', args: [] }]
      : [{ command: 'python3', args: [] }, { command: 'python', args: [] }];

  for (const candidate of candidates) {
    const result = runProbe(candidate.command, [...candidate.args, '-I', '-c', PYTHON_PROBE], env, spawnSync);
    if (!result || result.error || result.status !== 0) continue;
    try {
      const info = JSON.parse(result.stdout);
      const [major, minor, patch] = info.version || [];
      if ([major, minor, patch].every(Number.isInteger)
        && (major > 3 || (major === 3 && minor >= 10))
        && typeof info.executable === 'string' && info.executable) {
        return { ...candidate, version: [major, minor, patch], executable: info.executable };
      }
    } catch {
      // An unrelated executable or an interrupted probe isn't Python.
    }
  }

  if (explicit) {
    throw new LauncherError('SCHOLARDEX_PYTHON does not identify a working Python 3.10+ executable. Set it to one executable path, with no arguments.');
  }
  throw new LauncherError('Python 3.10+ is required. Install Python from https://www.python.org/downloads/ and add it to PATH, or set SCHOLARDEX_PYTHON to its executable.');
}

function cacheBase(env = process.env, platform = process.platform) {
  if (env.SCHOLARDEX_CACHE_DIR) return path.resolve(env.SCHOLARDEX_CACHE_DIR);
  if (platform === 'win32') {
    return path.join(env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'scholardex', 'Cache');
  }
  if (platform === 'darwin') return path.join(os.homedir(), 'Library', 'Caches', 'scholardex');
  return path.join(env.XDG_CACHE_HOME && path.isAbsolute(env.XDG_CACHE_HOME) ? env.XDG_CACHE_HOME : path.join(os.homedir(), '.cache'), 'scholardex');
}

function sourceFiles(packageRoot) {
  const files = ['pyproject.toml', 'README.md'];
  if (fs.existsSync(path.join(packageRoot, 'LICENSE'))) files.push('LICENSE');
  const walk = (dir) => {
    for (const entry of fs.readdirSync(path.join(packageRoot, dir), { withFileTypes: true })) {
      const rel = path.join(dir, entry.name);
      if (entry.isDirectory() && entry.name !== '__pycache__') walk(rel);
      else if (entry.isFile() && entry.name.endsWith('.py')) files.push(rel);
    }
  };
  walk('scholardex');
  return files.sort();
}

function runtimeCache({ packageRoot = PACKAGE_ROOT, version, python, env = process.env, platform = process.platform, arch = process.arch }) {
  // npm package versions may be reused locally during a development build.
  // Including the exact bundled Python source prevents accidentally running
  // an older cached package with the same version.
  if (typeof version !== 'string' || !/^[0-9A-Za-z][0-9A-Za-z._+-]*$/.test(version)) {
    throw new LauncherError('Invalid bundled package version.');
  }
  const hash = crypto.createHash('sha256');
  hash.update(JSON.stringify([python.executable, python.version, platform, arch]));
  for (const rel of sourceFiles(packageRoot)) {
    hash.update(JSON.stringify(rel));
    hash.update(fs.readFileSync(path.join(packageRoot, rel)));
  }
  return path.join(cacheBase(env, platform), 'npm-runtime', version + '-' + platform + '-' + arch + '-' + hash.digest('hex').slice(0, 24));
}

function venvPython(runtime, platform = process.platform) {
  return path.join(runtime, 'venv', platform === 'win32' ? 'Scripts' : 'bin',
    platform === 'win32' ? 'python.exe' : 'python');
}

function readJSON(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
}

function readyRuntime(directory, { version, platform, env, spawnSync }) {
  const ready = readJSON(path.join(directory, 'ready.json'));
  // A manifest is only a pointer to an immutable, separately built runtime.
  // Never trust an arbitrary path or a partially written manifest.
  if (!ready || ready.version !== version || !/^runtime-[0-9A-Za-z]+$/.test(ready.runtime || '')) return null;
  const executable = venvPython(path.join(directory, ready.runtime), platform);
  const check = runProbe(executable, ['-I', '-c', RUNTIME_PROBE], env, spawnSync);
  return check && !check.error && check.status === 0 && String(check.stdout).trim() === version
    ? executable : null;
}

function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    // A permission error isn't evidence that the process is dead.
    return error.code !== 'ESRCH';
  }
}

function tryLock(lockPath, token) {
  try {
    fs.writeFileSync(lockPath, JSON.stringify({ pid: process.pid, token }), { flag: 'wx', mode: 0o600 });
    return true;
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
    return false;
  }
}

function clearStaleLock(lockPath) {
  let owner, modified;
  try {
    owner = readJSON(lockPath);
    modified = fs.statSync(lockPath).mtimeMs;
  } catch (error) {
    if (error.code === 'ENOENT') return;
    throw error;
  }
  // A just-created lock may not yet have its owner metadata written.
  if (owner && pidAlive(owner.pid)) return;
  if ((!owner || !Number.isInteger(owner.pid)) && Date.now() - modified < LOCK_GRACE) return;
  // This is a best-effort lease, not the integrity boundary: if two stale
  // cleaners race, they may both build, but their unique venvs cannot modify
  // one another and only a complete manifest is published.
  try {
    const fresh = readJSON(lockPath);
    if (fresh && pidAlive(fresh.pid)) return;
    if (fs.statSync(lockPath).mtimeMs !== modified) return;
    fs.unlinkSync(lockPath);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
}

function releaseLock(lockPath, token) {
  try {
    if (readJSON(lockPath)?.token === token) fs.unlinkSync(lockPath);
  } catch {
    // The next invocation can recover a stale lock if termination interrupted cleanup.
  }
}

function runBootstrapStep(command, args, env, spawnSync, failureMessage) {
  let result;
  try {
    result = spawnSync(command, args, {
      env,
      shell: false,
      windowsHide: true,
      encoding: 'utf8',
      timeout: BOOTSTRAP_TIMEOUT,
      maxBuffer: 1024 * 1024,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
  } catch {
    throw new LauncherError(failureMessage);
  }
  if (!result || result.error || result.status !== 0) {
    // Do not echo pip output or raw exception details: configuration can include
    // private package-index URLs and credentials.
    throw new LauncherError(failureMessage);
  }
}

function copyPythonSource(packageRoot, target) {
  // pip builds from a writable private copy. The npm installation itself can
  // be read-only and concurrent invocations must not mutate its package source.
  for (const rel of sourceFiles(packageRoot)) {
    const dest = path.join(target, rel);
    fs.mkdirSync(path.dirname(dest), { recursive: true, mode: 0o700 });
    fs.copyFileSync(path.join(packageRoot, rel), dest);
  }
}

function buildRuntime(directory, options) {
  const { packageRoot, version, python, platform, env, spawnSync, stderr } = options;
  const bootstrapEnv = bootstrapEnvironment(env, platform);
  const runtime = fs.mkdtempSync(path.join(directory, 'runtime-'));
  const source = path.join(runtime, 'source');
  const executable = venvPython(runtime, platform);
  let published = false;
  const tempManifest = path.join(directory, 'ready-' + crypto.randomBytes(16).toString('hex') + '.tmp');
  try {
    stderr.write('ScholarDex: Preparing its isolated Python runtime (first run; requires internet for dependencies)...\n');
    runBootstrapStep(python.command, [...python.args, '-I', '-m', 'venv', path.join(runtime, 'venv')], bootstrapEnv, spawnSync,
      'Could not create a Python virtual environment. Make sure your Python includes venv and ensurepip (on Debian/Ubuntu, install python3-venv).');
    copyPythonSource(packageRoot, source);
    runBootstrapStep(executable, [
      '-I', '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--quiet',
      '--prefer-binary', source,
    ], bootstrapEnv, spawnSync, 'Could not install ScholarDex in its isolated Python runtime. Check internet access, Python/pip support, or your package index configuration.');
    const check = runProbe(executable, ['-I', '-c', RUNTIME_PROBE], env, spawnSync);
    if (!check || check.error || check.status !== 0 || String(check.stdout).trim() !== version) {
      throw new LauncherError('The isolated ScholarDex installation could not be verified. Retry, or use a supported Python 3.10+ installation.');
    }
    fs.rmSync(source, { recursive: true, force: true });
    fs.writeFileSync(tempManifest, JSON.stringify({ version, runtime: path.basename(runtime) }), { flag: 'wx', mode: 0o600 });
    fs.renameSync(tempManifest, path.join(directory, 'ready.json'));
    published = true;
    return executable;
  } finally {
    try { fs.rmSync(tempManifest, { force: true }); } catch {}
    // Only remove our own failed runtime. No other invocation is ever using an
    // unpublished venv; complete venvs are not relocated or externally removed.
    if (!published) {
      try { fs.rmSync(runtime, { recursive: true, force: true }); } catch {}
    }
  }
}

async function prepareRuntime({
  packageRoot = PACKAGE_ROOT, version, python, env = process.env, platform = process.platform, arch = process.arch,
  spawnSync = cp.spawnSync, stderr = process.stderr, waitMs = 1000, lockWaitMs = BOOTSTRAP_TIMEOUT,
}) {
  const options = { packageRoot, version, python, env, platform, arch, spawnSync, stderr };
  const directory = runtimeCache(options);
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  const lockPath = path.join(directory, 'bootstrap.lock');
  const token = crypto.randomBytes(16).toString('hex');
  const deadline = Date.now() + lockWaitMs;
  let waiting = false;
  while (true) {
    const ready = readyRuntime(directory, options);
    if (ready) return ready;
    if (tryLock(lockPath, token)) {
      try {
        // A competing invocation may have published between the prior check and
        // the lock acquisition, so check the pointer again before rebuilding.
        return readyRuntime(directory, options) || buildRuntime(directory, options);
      } finally {
        releaseLock(lockPath, token);
      }
    }
    clearStaleLock(lockPath);
    if (Date.now() >= deadline) throw new LauncherError('Another ScholarDex invocation is preparing its runtime. Retry when that invocation finishes.');
    if (!waiting) {
      stderr.write('ScholarDex: Waiting for another invocation to prepare the runtime...\n');
      waiting = true;
    }
    await delay(waitMs);
  }
}

function cliArgs(args) {
  return ['-I', '-m', 'scholardex.cli', ...args];
}

function invokeCLI(executable, args, { env = process.env, spawn = cp.spawn } = {}) {
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = spawn(executable, cliArgs(args), { env: pythonEnvironment(env), stdio: 'inherit', shell: false, windowsHide: false });
    } catch {
      reject(new LauncherError('Could not launch ScholarDex in its Python runtime.'));
      return;
    }
    const forward = new Map();
    for (const signal of ['SIGINT', 'SIGTERM']) {
      const listener = () => {
        try { child.kill(signal); } catch {}
      };
      forward.set(signal, listener);
      process.on(signal, listener);
    }
    const cleanup = () => {
      for (const [signal, listener] of forward) process.removeListener(signal, listener);
    };
    child.once('error', () => {
      cleanup();
      reject(new LauncherError('Could not launch ScholarDex in its Python runtime.'));
    });
    child.once('exit', (code, signal) => {
      cleanup();
      resolve(Number.isInteger(code) ? code : (128 + (os.constants.signals[signal] || 1)));
    });
  });
}

async function main(args = process.argv.slice(2)) {
  try {
    const { version } = require(path.join(PACKAGE_ROOT, 'package.json'));
    if (args.length === 1 && (args[0] === '--version' || args[0] === '-V')) {
      process.stdout.write(version + '\n');
      return 0;
    }
    const plain = args[0] === '--no-banner' ? args.slice(1) : args;
    if (!plain.length || (plain.length === 1 && ['--help', '-h'].includes(plain[0]))) {
      process.stdout.write(`ScholarDex: research papers from your terminal

Usage:
  scholardex search <query>       Search six research indexes and list links
  scholardex citations <paper>     Find citing papers and references
  scholardex get <paper>          Show paper details
  scholardex open <paper>         Open a paper in your browser
  scholardex summarize <paper>    Summarize a paper using your chosen AI
  scholardex config --show        View AI settings
  scholardex library              View saved summaries
  scholardex export --format all  Export your library
  scholardex --version            Show installed version

Run scholardex search --help for search options.
`);
      return 0;
    }
    const endOptions = plain.indexOf('--');
    const optionTokens = plain.slice(1, endOptions === -1 ? undefined : endOptions);
    if (plain[0] === 'search' && optionTokens.some(arg => ['--help', '-h'].includes(arg))) {
      process.stdout.write(`Usage: scholardex search <query> [options]

Options:
  -n, --count <N>         Results per source (1–15, default 5)
  --source <name>         Select source (repeatable: arxiv, huggingface,
                          europe_pmc, openalex, semantic, crossref)
  --include-all           Include metadata-only results
  --open-access-only      Only known free-access results (default)
  --refresh               Fetch fresh results, updating the search cache
  --no-cache              Bypass the search cache
  -s, --summarize <N>     Summarize result N (requires configured AI and Python)
  --save / --no-save      Save the summary to the local library
  --help                  Show this help

Every search displays numbered paper links below the table.
`);
      return 0;
    }
    if (plain[0] === 'citations') {
      return await require('./citations.cjs').runCitations(plain.slice(1));
    }
    if (plain[0] === 'search') {
      const { parseSearch, runSearch } = require('./search.cjs');
      const search = parseSearch(args);
      if (search !== null) {
        try {
          return await runSearch(search);
        } catch {
          process.stderr.write('ScholarDex: Search could not be completed. Try another query or retry later.\n');
          return 1;
        }
      }
      // The advanced summarize path uses the Python engine; ordinary invalid
      // search syntax should be rejected immediately without installing Python.
      const advanced = optionTokens.some(arg =>
        arg === '--summarize' || arg.startsWith('--summarize=') || /^-s(?:\d+)?$/.test(arg));
      if (advanced && optionTokens.some(arg => ['--refresh','--no-cache'].includes(arg))) {
        process.stderr.write('Cache options apply to native search, not --summarize.\n');
        return 2;
      }
      if (!advanced) {
        process.stderr.write('Invalid search arguments. Run scholardex search --help.\n');
        return 2;
      }
    }
    const python = discoverPython();
    const executable = await prepareRuntime({ version, python });
    return await invokeCLI(executable, args);
  } catch (error) {
    process.stderr.write('ScholarDex: ' + (error instanceof LauncherError ? error.message : 'Could not prepare or access the cached Python runtime. Check the cache directory and write permissions.') + '\n');
    return 1;
  }
}

module.exports = { LauncherError, pythonEnvironment, bootstrapEnvironment, discoverPython, cacheBase, runtimeCache, prepareRuntime, venvPython, cliArgs, invokeCLI, main };
if (require.main === module) {
  main().then(code => { process.exitCode = code; }, () => { process.exitCode = 1; });
}
