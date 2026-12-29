# Package quality checks

Run `node .github/ci/verify.mjs` at the repository root. The package checks workflow automatically verifies each pull request integration candidate and default-branch push using Node 22 and 24 on Linux, macOS, and Windows, with Python 3.12.

See the [shared engineering workflow and builder/reviewer/coordinator instructions](https://github.com/parasraju/plumber/blob/0d8b0a3c6649a543da91af5999d79a37a80e6a58/.github/quality.md). Keep all existing checks, verify the actual installable package, and require a successful matrix and separate review before a head-matched PR merge. No automatic npm publishing.
