"""Check what a clean Gradle build fetched for ai.levelify, and record it.

Usage: python3 -I check_fetch.py GRADLE_USER_HOME SHA256SUMS DEPENDENCIES_REPORT VERSION

Passes only when all of these hold:
  - the `dependencies` report resolves ai.levelify:levelify-kit:VERSION and
    ai.levelify:levelify-kit-planner:VERSION exactly: no FAILED, and no ai.levelify
    version replaced by another (" -> ");
  - Gradle's file cache holds the kit's AAR, the planner's JAR and at least one
    metadata file (.pom or .module) for each;
  - every ai.levelify file in that cache is a listed path with the listed SHA-256.
Prints the record (resolved versions, the runtime classpath tree and each fetched
file with its SHA-256) and appends it to the job summary.
"""

import hashlib
import os
import re
import sys

MODULES = ("levelify-kit", "levelify-kit-planner")
ALLOWED_TAILS = ("", " (*)", " (c)", " (n)")


def fail(message):
    print(f"::error::check-fetch: {message}")
    sys.exit(1)


def read_sums(sums_path):
    expected = {}
    with open(sums_path, "r", encoding="ascii") as handle:
        for line in handle.read().splitlines():
            digest, path = line.split("  ", 1)
            expected[path] = digest
    return expected


def runtime_tree(report):
    lines = report.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("releaseRuntimeClasspath")), None)
    if start is None:
        fail("the dependencies report has no releaseRuntimeClasspath section")
    tree = []
    for line in lines[start:]:
        if not line.strip():
            break
        tree.append(line)
    return tree


def check_report(tree, version):
    text = "\n".join(tree)
    if "FAILED" in text:
        fail("the runtime classpath has an unresolved dependency (FAILED)")
    for line in tree:
        if "ai.levelify:" in line and " -> " in line:
            fail(f"an ai.levelify version was replaced: {line.strip()}")
    for module in MODULES:
        coordinate = f"ai.levelify:{module}:{version}"
        found = False
        for line in tree:
            match = re.search(r"--- (\S+)(.*)$", line)
            if match and match.group(1) == coordinate and match.group(2) in ALLOWED_TAILS:
                found = True
        if not found:
            fail(f"the runtime classpath does not resolve {coordinate}")


def cached_files(gradle_user_home):
    root = os.path.join(gradle_user_home, "caches", "modules-2", "files-2.1", "ai.levelify")
    if not os.path.isdir(root):
        fail(f"Gradle's cache has no ai.levelify files ({root})")
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            full = os.path.join(dirpath, name)
            parts = os.path.relpath(full, root).split(os.sep)
            # files-2.1/<group>/<module>/<version>/<sha1 of the file>/<file name>
            if len(parts) != 4:
                fail(f"unexpected file in Gradle's cache: {full}")
            module, version, _, filename = parts
            files.append((f"ai/levelify/{module}/{version}/{filename}", full))
    return files


def main(argv):
    if len(argv) != 5:
        fail("usage: check_fetch.py GRADLE_USER_HOME SHA256SUMS DEPENDENCIES_REPORT VERSION")
    gradle_user_home, sums_path, report_path, version = argv[1:]
    expected = read_sums(sums_path)
    with open(report_path, "r", encoding="utf-8") as handle:
        tree = runtime_tree(handle.read())
    check_report(tree, version)

    fetched = {}
    for path, full in cached_files(gradle_user_home):
        with open(full, "rb") as handle:
            data = handle.read()
        digest = hashlib.sha256(data).hexdigest()
        if path not in expected:
            fail(f"Gradle fetched {path}, which this release does not list")
        if digest != expected[path]:
            fail(f"Gradle fetched {path} with SHA-256 {digest}, not the listed {expected[path]}")
        fetched[path] = (len(data), digest)

    required = [
        f"ai/levelify/levelify-kit/{version}/levelify-kit-{version}.aar",
        f"ai/levelify/levelify-kit-planner/{version}/levelify-kit-planner-{version}.jar",
    ]
    for path in required:
        if path not in fetched:
            fail(f"Gradle did not fetch {path}")
    for module in MODULES:
        base = f"ai/levelify/{module}/{version}/{module}-{version}"
        if f"{base}.pom" not in fetched and f"{base}.module" not in fetched:
            fail(f"Gradle fetched no metadata (.pom or .module) for {module}")

    lines = [
        "## Clean app fetch",
        "",
        f"Resolved from an empty Gradle cache: `ai.levelify:levelify-kit:{version}` and "
        f"`ai.levelify:levelify-kit-planner:{version}`. Every ai.levelify file Gradle fetched "
        "matches SHA256SUMS.",
        "",
        "| Fetched file | Bytes | SHA-256 |",
        "| --- | ---: | --- |",
    ]
    for path in sorted(fetched):
        size, digest = fetched[path]
        lines.append(f"| `{path}` | {size} | `{digest}` |")
    lines += ["", "Runtime classpath (`releaseRuntimeClasspath`):", "", "```text", *tree, "```"]
    record = "\n".join(lines) + "\n"
    print(record)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(record)


if __name__ == "__main__":
    main(sys.argv)
