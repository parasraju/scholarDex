'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const cp = require('node:child_process');
const { EventEmitter } = require('node:events');

const {
  discoverPython, runtimeCache, prepareRuntime, cliArgs, invokeCLI, venvPython,
  pythonEnvironment, bootstrapEnvironment,
} = require('../bin/scholardex.cjs');

const root = path.resolve(__dirname, '..');
const { version } = require('../package.json');
const success = (v = [3, 12, 1], executable = '/usr/bin/python3') => ({
  status: 0, stdout: JSON.stringify({ version: v, executable }),
});
const failure = { status: 1, stdout: 'not Python' };

test('Python discovery prefers explicit executable, including paths with spaces', () => {
  const command = 'C:\\Program Files\\Python\\python.exe';
  const env = { SCHOLARDEX_PYTHON: command, PYTHONHOME: 'old', GEMINI_API_KEY: 'fake' };
  const args = [];
  const python = discoverPython({ env, platform: 'win32', spawnSync: (cmd, argv, options) => {
    args.push({ cmd, argv, options });
    return success([3, 10, 0], command);
  } });
  assert.equal(python.command, command);
  assert.deepEqual(args.map(x => x.cmd), [command]);
  assert.deepEqual(args[0].argv.slice(0, 2), ['-I', '-c']);
  assert.equal(args[0].options.shell, false);
  assert.equal(args[0].options.env.PYTHONHOME, undefined);
  assert.equal(args[0].options.env.GEMINI_API_KEY, 'fake');
});

test('Windows discovers py -3 then Python fallback, rejecting old interpreter', () => {
  const calls = [];
  const result = discoverPython({ env: {}, platform: 'win32', spawnSync: (command, args) => {
    calls.push([command, args[0]]);
    return command === 'py' ? success([3, 9, 99]) : success();
  } });
  assert.deepEqual(calls, [['py', '-3'], ['python', '-I']]);
  assert.equal(result.command, 'python');
});

test('Unix checks python3 and then python on failure', () => {
  const calls = [];
  const result = discoverPython({ env: {}, platform: 'linux', spawnSync: (command) => {
    calls.push(command);
    return command === 'python3' ? failure : success();
  } });
  assert.deepEqual(calls, ['python3', 'python']);
  assert.equal(result.command, 'python');
});

test('discovery reports clean failure, and never silently ignores explicit selection', () => {
  const calls = [];
  assert.throws(() => discoverPython({
    env: { SCHOLARDEX_PYTHON: 'some invalid executable' }, platform: 'linux',
    spawnSync: (command) => { calls.push(command); return failure; },
  }), /SCHOLARDEX_PYTHON.*Python 3\.10/);
  assert.deepEqual(calls, ['some invalid executable']);
  assert.throws(() => discoverPython({ env: {}, platform: 'linux', spawnSync: () => failure }), /Python 3\.10\+ is required/);
});

test('bootstrap strips Python import overrides and pip install-target overrides but preserves auth and network settings', () => {
  const env = {
    PYTHONPATH: '/stale/checkout', PYTHONHOME: '/stale/home', PYTHONUSERBASE: '/old',
    PIP_TARGET: '/bad', PIP_PREFIX: '/bad', PIP_USER: '1', PIP_PYTHON: '/wrong',
    PIP_CONFIG_FILE: '/wrong/config', PIP_INDEX_URL: 'https://example.invalid/simple',
    HTTPS_PROXY: 'http://example.invalid', OPENAI_API_KEY: 'fake',
  };
  const child = pythonEnvironment(env);
  assert.equal(child.PYTHONPATH, undefined);
  assert.equal(child.PYTHONHOME, undefined);
  assert.equal(child.OPENAI_API_KEY, 'fake');
  const bootstrap = bootstrapEnvironment(env, 'linux');
  for (const key of ['PYTHONPATH', 'PYTHONHOME', 'PYTHONUSERBASE', 'PIP_TARGET', 'PIP_PREFIX', 'PIP_USER', 'PIP_PYTHON']) {
    assert.equal(bootstrap[key], undefined);
  }
  assert.equal(bootstrap.PIP_CONFIG_FILE, '/dev/null');
  assert.equal(bootstrap.PIP_INDEX_URL, env.PIP_INDEX_URL);
  assert.equal(bootstrap.HTTPS_PROXY, env.HTTPS_PROXY);
  assert.equal(bootstrap.OPENAI_API_KEY, env.OPENAI_API_KEY);
});

test('CLI preserves argument boundaries, stdio and the child exit code', async () => {
  const args = ['search', 'quantum computing', 'semi;colon', '--api-key', 'dummy'];
  assert.deepEqual(cliArgs(args), ['-I', '-m', 'scholardex.cli', ...args]);
  const status = await invokeCLI('/a path/python', args, {
    env: { PYTHONPATH: '/stale', SCHOLARDEX_AI_API_KEY: 'fake' },
    spawn: (executable, argv, options) => {
      assert.equal(executable, '/a path/python');
      assert.deepEqual(argv, cliArgs(args));
      assert.equal(options.stdio, 'inherit');
      assert.equal(options.shell, false);
      assert.equal(options.env.PYTHONPATH, undefined);
      assert.equal(options.env.SCHOLARDEX_AI_API_KEY, 'fake');
      const child = new EventEmitter();
      child.kill = () => {};
      queueMicrotask(() => child.emit('exit', 7, null));
      return child;
    },
  });
  assert.equal(status, 7);
});

function fixture(t) {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'scholardex launcher tests '));
  t.after(() => fs.rmSync(temp, { recursive: true, force: true }));
  const packageRoot = path.join(temp, 'npm source package');
  const moduleDir = path.join(packageRoot, 'scholardex');
  fs.mkdirSync(moduleDir, { recursive: true });
  fs.writeFileSync(path.join(packageRoot, 'pyproject.toml'), '[project]\nname="scholardex"\nversion="' + version + '"\n');
  fs.writeFileSync(path.join(packageRoot, 'README.md'), '# test fixture');
  fs.writeFileSync(path.join(moduleDir, '__init__.py'), 'VERSION = "' + version + '"\n');
  const env = { SCHOLARDEX_CACHE_DIR: path.join(temp, 'user cache'), PYTHONPATH: '/old', PIP_TARGET: '/bad' };
  const python = { command: '/path to/python3', args: [], executable: '/path to/python3', version: [3, 12, 2] };
  const installs = [];
  const venvs = [];
  const completed = new Set();
  let failInstall = false;
  const settings = {
    packageRoot, version, env, python, platform: process.platform, arch: process.arch,
    stderr: { write() {} }, waitMs: 5, lockWaitMs: 1000,
    spawnSync: (command, args, options) => {
      assert.equal(options.shell, false);
      assert.equal(options.env.PYTHONPATH, undefined);
      assert.equal(args[0], '-I');
      if (args[1] === '-m' && args[2] === 'venv') {
        const runtime = path.dirname(args[3]);
        venvs.push(runtime);
        fs.mkdirSync(path.dirname(venvPython(runtime)), { recursive: true });
        fs.writeFileSync(venvPython(runtime), 'fake Python');
        return { status: 0 };
      }
      if (args[1] === '-m' && args[2] === 'pip') {
        const staging = args.at(-1);
        assert.notEqual(staging, packageRoot);
        assert.equal(options.env.PIP_TARGET, undefined);
        assert.equal(fs.readFileSync(path.join(staging, 'pyproject.toml'), 'utf8'), fs.readFileSync(path.join(packageRoot, 'pyproject.toml'), 'utf8'));
        installs.push(command);
        if (failInstall) return { status: 1, stdout: 'private secret' };
        completed.add(command);
        return { status: 0 };
      }
      return completed.has(command) && fs.existsSync(command) ? { status: 0, stdout: version + '\n' } : failure;
    },
  };
  return { settings, installs, venvs, completed, setFailInstall: v => { failInstall = v; } };
}

test('runtime is versioned, built in private staging, and reused without reinstall', async t => {
  const { settings, installs, venvs } = fixture(t);
  const cache = runtimeCache(settings);
  assert(path.basename(cache).startsWith(version + '-'));
  const first = await prepareRuntime(settings);
  const second = await prepareRuntime(settings);
  assert.equal(first, second);
  assert.equal(installs.length, 1);
  assert.equal(venvs.length, 1);
  assert.equal(fs.existsSync(path.join(venvs[0], 'source')), false);
  assert.equal(fs.existsSync(path.join(cache, 'bootstrap.lock')), false);
  assert.equal(fs.existsSync(path.join(cache, 'ready.json')), true);
  fs.writeFileSync(path.join(settings.packageRoot, 'scholardex', '__init__.py'), 'VERSION = "changed"\n');
  assert.notEqual(runtimeCache(settings), cache);
});

test('incomplete or damaged runtime is replaced instead of being launched', async t => {
  const { settings, installs } = fixture(t);
  const cache = runtimeCache(settings);
  fs.mkdirSync(cache, { recursive: true });
  fs.writeFileSync(path.join(cache, 'ready.json'), '{"version":"' + version + '","runtime":"../../outside"}');
  const first = await prepareRuntime(settings);
  fs.unlinkSync(first);
  const second = await prepareRuntime(settings);
  assert.notEqual(first, second);
  assert.equal(installs.length, 2);
});

test('failed bootstrap cleans up only its own runtime, does not publish, and retries', async t => {
  const { settings, installs, venvs, setFailInstall } = fixture(t);
  const cache = runtimeCache(settings);
  setFailInstall(true);
  await assert.rejects(prepareRuntime(settings), error => /Could not install ScholarDex/.test(error.message) && !error.message.includes('private secret'));
  assert(!fs.existsSync(venvs[0]));
  assert(!fs.existsSync(path.join(cache, 'ready.json')));
  assert(!fs.existsSync(path.join(cache, 'bootstrap.lock')));
  setFailInstall(false);
  await prepareRuntime(settings);
  assert.equal(installs.length, 2);
});

test('stale dead-process bootstrap lease is recovered', async t => {
  const { settings, installs } = fixture(t);
  const cache = runtimeCache(settings);
  fs.mkdirSync(cache, { recursive: true });
  // A definitely ended short-lived process supplies a real dead PID.
  const ended = cp.spawnSync(process.execPath, ['-e', '']);
  fs.writeFileSync(path.join(cache, 'bootstrap.lock'), JSON.stringify({ pid: ended.pid, token: 'dead-owner' }));
  await prepareRuntime(settings);
  assert.equal(installs.length, 1);
});

test('a live bootstrap lease is not stolen and waiting reader uses completed manifest', async t => {
  const { settings, installs, completed } = fixture(t);
  const cache = runtimeCache(settings);
  fs.mkdirSync(cache, { recursive: true });
  const lock = path.join(cache, 'bootstrap.lock');
  const owner = JSON.stringify({ pid: process.pid, token: 'another-invocation' });
  fs.writeFileSync(lock, owner);
  const runtime = fs.mkdtempSync(path.join(cache, 'runtime-'));
  const executable = venvPython(runtime);
  fs.mkdirSync(path.dirname(executable), { recursive: true });
  fs.writeFileSync(executable, 'fake Python');
  completed.add(executable);
  const reader = prepareRuntime(settings);
  setTimeout(() => fs.writeFileSync(path.join(cache, 'ready.json'), JSON.stringify({ version, runtime: path.basename(runtime) })), 30);
  assert.equal(await reader, executable);
  assert.equal(fs.readFileSync(lock, 'utf8'), owner);
  assert.equal(installs.length, 0);
});

test('version requires no Python', () => {
  const result = cp.spawnSync(process.execPath, [path.join(root, 'bin', 'scholardex.cjs'), '--version'], {
    env: { ...process.env, SCHOLARDEX_PYTHON: 'invalid-python' }, encoding: 'utf8',
  });
  assert.equal(result.status, 0);
  assert.equal(result.stdout.trim(), version);
  assert.equal(result.stderr, '');
});

test('CLI and search help require no Python setup', () => {
  for (const args of [['--help'], ['search', '--help']]) {
    const result = cp.spawnSync(process.execPath, [path.join(root, 'bin', 'scholardex.cjs'), ...args], {
      env: { ...process.env, SCHOLARDEX_PYTHON: 'invalid-python' }, encoding: 'utf8',
    });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /scholardex search/);
    assert.equal(result.stderr, '');
  }
});

test('invalid ordinary search syntax fails quickly without Python', () => {
  const result = cp.spawnSync(process.execPath, [path.join(root, 'bin', 'scholardex.cjs'), 'search', 'quantum', '--open', '1'], {
    env: { ...process.env, SCHOLARDEX_PYTHON: 'invalid-python' }, encoding: 'utf8',
  });
  assert.equal(result.status, 2);
  assert.match(result.stderr, /search --help/);
});

test('search -h works, but --help after the option terminator is a literal query term', () => {
  const cli = path.join(root,'bin','scholardex.cjs');
  const help = cp.spawnSync(process.execPath,[cli,'search','-h'],{encoding:'utf8'});
  assert.equal(help.status,0,help.stderr);
  assert.match(help.stdout,/Usage: scholardex search/);
  const literal = cp.spawnSync(process.execPath,[cli,'search','--source','unknown','--','--help'],{encoding:'utf8'});
  assert.equal(literal.status,2,literal.stdout);
  assert.match(literal.stderr,/Unknown research source/);
});
