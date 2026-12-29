"""From npm run ci:verify: exercise the installable npm package and Python wheel."""
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd=ROOT, env=None, capture=False):
    result = subprocess.run(args, cwd=cwd, env=env, stdout=subprocess.PIPE if capture else None,
                            text=True, encoding="utf-8")
    if capture and result.returncode:
        print(result.stdout, file=sys.stderr)
    result.check_returncode()
    return result.stdout.strip() if capture else None


def verify(temp):
    version = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
    # Use the actual npm CLI without a shell or Windows .cmd quoting.
    npm = [os.environ["npm_node_execpath"], os.environ["npm_execpath"]]
    node = npm[0]
    for source in sorted((ROOT / "bin").glob("*.cjs")):
        run(node, "--check", source)
    # Discover future Node regressions as well. A runner can return 0 with no tests.
    tests = sorted((ROOT / "tests").glob("*.test.cjs"))
    if not tests:
        raise RuntimeError("No Node test files discovered")
    tap = run(node, "--test", "--test-reporter=tap", *tests, capture=True)
    print(tap, flush=True)
    passed = re.search(r"^# pass (\d+)$", tap, re.MULTILINE)
    # node:test counts a file that declares zero tests as a passing file subtest.
    empty_files = len(re.findall(r"^ok \d+ - [^\n]*\.test\.cjs$", tap, re.MULTILINE))
    if not passed or int(passed[1]) <= empty_files:
        raise RuntimeError("No Node test cases passed")

    consumer = temp / "consumer"
    consumer.mkdir()
    (consumer / "package.json").write_text('{"name":"ci-consumer","private":true}', encoding="utf-8")
    pack = json.loads(run(*npm, "pack", "--json", "--pack-destination", temp, capture=True))
    tarball = temp / pack[0]["filename"]
    run(*npm, "install", "--ignore-scripts", "--no-audit", "--no-fund", tarball, cwd=consumer)
    package = consumer / "node_modules" / "scholardex"
    cli = package / json.loads((package / "package.json").read_text(encoding="utf-8"))["bin"]["scholardex"]
    env = {**os.environ, "HOME": str(temp), "USERPROFILE": str(temp), "PYTHONUTF8": "1",
           "SCHOLARDEX_CACHE_DIR": str(temp / "cache"), "SCHOLARDEX_PYTHON": "not-a-python"}
    shim = Path("node_modules", ".bin", "scholardex.cmd" if os.name == "nt" else "scholardex")
    if not (consumer / shim).is_file():
        raise RuntimeError("No local scholardex npm bin shim")
    # Invoke the exact installed shim, never a global binary from PATH.
    shim_command = ["cmd.exe", "/d", "/c", str(shim)] if os.name == "nt" else [consumer / shim]
    if run(*shim_command, "--version", cwd=consumer, env=env, capture=True) != version:
        raise RuntimeError("Installed npm binary reports the wrong version")
    command = [node, "--require", ROOT / ".ci" / "mock-provider.cjs", cli,
               "--no-banner", "search", "packed fixture", "--source", "huggingface"]
    first = run(*command, cwd=consumer, env=env, capture=True)
    cached = run(*command, cwd=consumer, env=env, capture=True)
    if (first != cached or "Offline fixture" not in first or "2401.00001" not in first
            or (consumer / "calls.txt").read_text().splitlines() != ["fetch"]):
        raise RuntimeError("Packaged CLI failed the search -> table/ID -> persistent cache round trip")

    # Build from the *distributed* sources, not the checkout: omitted Python modules
    # must fail installation/tests. -I also prevents imports from the checkout.
    run(sys.executable, "-m", "venv", temp / "venv")
    bindir = temp / "venv" / ("Scripts" if os.name == "nt" else "bin")
    python = bindir / ("python.exe" if os.name == "nt" else "python")
    run(python, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", temp, package, cwd=consumer)
    wheel, = temp.glob("scholardex-*.whl")
    run(python, "-m", "pip", "install", wheel, "ruff==0.11.13", cwd=consumer)
    run(python, "-m", "ruff", "check", "--no-cache", "--select", "E9,F63,F7,F82",
        "scholardex", "tests", ".ci")
    wheel_version = run(python, "-I", "-c",
                        'from importlib.metadata import version; print(version("scholardex"))',
                        cwd=consumer, env=env, capture=True)
    if wheel_version != version:
        raise RuntimeError(f"npm {version} and wheel {wheel_version} disagree")
    # unittest discovery exits successfully for an empty directory; fail closed.
    run(python, "-I", "-c", """
import sys, unittest
suite = unittest.defaultTestLoader.discover(sys.argv[1])
if not suite.countTestCases(): raise SystemExit("No Python tests discovered")
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful() or result.testsRun == len(result.skipped))
""", ROOT / "tests", cwd=consumer, env=env)
    run(python, "-I", "-c", """
import pymupdf
with pymupdf.open() as pdf:
    pdf.new_page().insert_text((72, 72), "Text from a synthetic research paper.")
    pdf.save("offline paper.pdf")
""", cwd=consumer, env=env)
    entry = bindir / ("scholardex.exe" if os.name == "nt" else "scholardex")
    result = run(entry, "--no-banner", "get", "offline paper.pdf", cwd=consumer, env=env, capture=True)
    if "offline paper" not in result or "Available text" not in result:
        raise RuntimeError("Installed wheel CLI failed to read the local PDF")
    print(f"Verified npm + wheel consumers at {version}, including cached search and local PDF.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="scholardex gate ") as work:
        verify(Path(work))
