import { spawnSync } from 'node:child_process';

// No untrusted arguments: Windows needs a command interpreter to launch npm.cmd.
for (const command of ['npm ci --ignore-scripts --no-audit --no-fund', 'npm run ci:verify']) {
  const result = spawnSync(command, { stdio: 'inherit', shell: true });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}
