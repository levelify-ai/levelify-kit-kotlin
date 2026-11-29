"""Upload the verified files to the bucket with create-only writes.

Usage: python3 -I upload_bundle.py FILES_DIR SHA256SUMS ENDPOINT_URL BUCKET

Uses the AWS CLI's S3 API (R2 is S3-compatible); credentials come from the
AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY environment variables.

  1. FILES_DIR must hold exactly the files SHA256SUMS lists, with those digests.
  2. It lists every key under ai/levelify/ in the bucket. A key SHA256SUMS does
     not list stops the run. A listed key that already exists is downloaded and
     compared: different bytes stop the run, equal bytes are left alone. All of
     this happens before the first write, so a stop writes nothing.
  3. It uploads only the missing files, each with If-None-Match: * (R2 refuses
     the write with 412 if the key exists by then) and Content-MD5 (R2 refuses
     bytes that arrive changed). Version directories go first, maven-metadata.xml
     and its sidecars last. A refused write stops the run.
  4. It lists the bucket again: the keys under ai/levelify/ must be exactly the
     listed paths.
So a rerun after a partial run uploads only what is missing, and no run ever
replaces an object.
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile

PREFIX = "ai/levelify/"
CONTENT_TYPES = {
    ".aar": "application/octet-stream",
    ".jar": "application/java-archive",
    ".pom": "application/xml",
    ".xml": "application/xml",
    ".module": "application/json",
}


def fail(message):
    print(f"::error::upload-bundle: {message}")
    sys.exit(1)


def read_sums(sums_path):
    expected = {}
    with open(sums_path, "r", encoding="ascii") as handle:
        for line in handle.read().splitlines():
            digest, path = line.split("  ", 1)
            expected[path] = digest
    return expected


def sha256_file(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def local_files(files_dir):
    found = set()
    for root, dirs, files in os.walk(files_dir):
        for name in files:
            full = os.path.join(root, name)
            if os.path.islink(full) or not os.path.isfile(full):
                fail(f"{full} is not a regular file")
            found.add(os.path.relpath(full, files_dir).replace(os.sep, "/"))
    return found


def aws(endpoint, *args):
    command = ["aws", "--endpoint-url", endpoint, "--no-cli-pager", "s3api", *args]
    return subprocess.run(command, capture_output=True, text=True)


def list_keys(endpoint, bucket):
    result = aws(endpoint, "list-objects-v2", "--bucket", bucket, "--prefix", PREFIX, "--output", "json")
    if result.returncode != 0:
        fail(f"cannot list the bucket: {result.stderr.strip()}")
    if not result.stdout.strip():
        return set()
    data = json.loads(result.stdout)
    return {item["Key"] for item in data.get("Contents", []) or []}


def upload_order(paths):
    # Version directories first (the planner before the kit, as the kit depends on it),
    # then each module's maven-metadata.xml and its sidecars.
    def key(path):
        is_metadata = "/maven-metadata.xml" in path
        return (is_metadata, path)

    return sorted(paths, key=key)


def content_type(path):
    for suffix, kind in CONTENT_TYPES.items():
        if path.endswith(suffix):
            return kind
    return "text/plain"


def main(argv):
    if len(argv) != 5:
        fail("usage: upload_bundle.py FILES_DIR SHA256SUMS ENDPOINT_URL BUCKET")
    files_dir, sums_path, endpoint, bucket = argv[1:]
    expected = read_sums(sums_path)

    found = local_files(files_dir)
    if found != set(expected):
        fail(
            "the verified files differ from SHA256SUMS: "
            f"extra {sorted(found - set(expected))}, missing {sorted(set(expected) - found)}"
        )
    for path, digest in expected.items():
        if sha256_file(os.path.join(files_dir, path)) != digest:
            fail(f"{path} no longer matches SHA256SUMS")

    existing = list_keys(endpoint, bucket)
    unexpected = sorted(existing - set(expected))
    if unexpected:
        fail(f"the bucket holds keys this release does not list; nothing was written: {unexpected}")

    present = []
    with tempfile.TemporaryDirectory() as scratch:
        for path in sorted(existing):
            copy = os.path.join(scratch, "existing")
            result = aws(endpoint, "get-object", "--bucket", bucket, "--key", path, copy)
            if result.returncode != 0:
                fail(f"cannot read the existing {path}: {result.stderr.strip()}")
            actual = sha256_file(copy)
            os.remove(copy)
            if actual != expected[path]:
                fail(
                    f"{path} is already published with SHA-256 {actual}, not {expected[path]}; "
                    "refusing to overwrite it, and nothing was written"
                )
            present.append(path)

    to_upload = upload_order(set(expected) - set(present))
    print(f"already published with the same bytes: {len(present)}; to upload: {len(to_upload)}")

    uploaded = []
    for path in to_upload:
        source = os.path.join(files_dir, path)
        with open(source, "rb") as handle:
            md5 = base64.b64encode(hashlib.md5(handle.read()).digest()).decode("ascii")
        result = aws(
            endpoint,
            "put-object",
            "--bucket", bucket,
            "--key", path,
            "--body", source,
            "--if-none-match", "*",
            "--content-md5", md5,
            "--content-type", content_type(path),
        )
        if result.returncode != 0:
            fail(f"the bucket refused {path} (it was not replaced): {result.stderr.strip()}")
        uploaded.append(path)
        print(f"uploaded {path}")

    after = list_keys(endpoint, bucket)
    if after != set(expected):
        fail(
            "after the upload the bucket's keys differ from SHA256SUMS: "
            f"extra {sorted(after - set(expected))}, missing {sorted(set(expected) - after)}"
        )

    lines = [
        "## Upload to the bucket",
        "",
        f"{len(uploaded)} uploaded, {len(present)} already present with the same bytes, 0 replaced.",
        "",
        "| Path | SHA-256 | Result |",
        "| --- | --- | --- |",
    ]
    for path in sorted(expected):
        state = "uploaded" if path in uploaded else "already present, same bytes"
        lines.append(f"| `{path}` | `{expected[path]}` | {state} |")
    record = "\n".join(lines) + "\n"
    print(record)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(record)


if __name__ == "__main__":
    main(sys.argv)
