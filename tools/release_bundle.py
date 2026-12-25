"""Build/verify a bounded TestAtlas deployment bundle using only the standard library."""

import argparse
import hashlib
import io
import json
import os
import re
import stat
import sys
import zipfile
from email.parser import BytesParser
from pathlib import Path

MAX_FILE = 32 * 1024 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024
WHEEL = re.compile(r"testatlas-[0-9][A-Za-z0-9._+]*-py3-none-any\.whl")
SHA = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
FIXED = {"release.py", "README.md", "requirements-runtime.txt"}


class BundleError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise BundleError(reason)


def read_file(path, limit=MAX_FILE):
    require(stat.S_ISREG(path.lstat().st_mode), "regular_file_required")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        require(
            stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and not path.is_symlink(),
            "regular_file_required",
        )
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit, "file_size_outside_profile")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def wheel_metadata(name, data):
    require(WHEEL.fullmatch(name), "unsupported_wheel_name")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        matches = [
            item for item in archive.infolist() if item.filename.endswith(".dist-info/METADATA")
        ]
        require(len(matches) == 1 and matches[0].file_size <= 1024 * 1024, "invalid_wheel_metadata")
        metadata = BytesParser().parsebytes(archive.read(matches[0]))
    version, python = metadata.get("Version", ""), metadata.get("Requires-Python", "")
    require(
        metadata.get("Name", "").lower() == "testatlas"
        and version == name.split("-")[1]
        and 0 < len(python) <= 120,
        "invalid_wheel_metadata",
    )
    return version, python


def inspect_payloads(payloads, expected_source):
    require(COMMIT.fullmatch(expected_source), "invalid_source_commit")
    require(
        "release.json" in payloads and len(payloads["release.json"]) <= 65536, "invalid_manifest"
    )
    manifest = json.loads(payloads["release.json"])
    require(
        isinstance(manifest, dict)
        and set(manifest)
        == {"schema", "project", "version", "requires_python", "source_commit", "files"},
        "invalid_manifest",
    )
    require(
        type(manifest["schema"]) is int
        and manifest["schema"] == 1
        and manifest["project"] == "testatlas",
        "unsupported_manifest",
    )
    require(manifest["source_commit"] == expected_source, "source_commit_mismatch")
    files = manifest["files"]
    require(isinstance(files, dict) and len(files) == 4, "invalid_file_inventory")
    wheels = [name for name in files if WHEEL.fullmatch(name)]
    require(
        len(wheels) == 1
        and set(files) == FIXED | set(wheels)
        and set(payloads) == set(files) | {"release.json"},
        "invalid_file_inventory",
    )
    for name, proof in files.items():
        require(
            isinstance(proof, dict) and set(proof) == {"sha256", "size_bytes"}, "invalid_file_proof"
        )
        require(
            isinstance(proof["sha256"], str)
            and SHA.fullmatch(proof["sha256"])
            and type(proof["size_bytes"]) is int
            and 0 < proof["size_bytes"] <= MAX_FILE,
            "invalid_file_proof",
        )
        require(
            len(payloads[name]) == proof["size_bytes"]
            and digest(payloads[name]) == proof["sha256"],
            "payload_checksum_mismatch",
        )
    version, python = wheel_metadata(wheels[0], payloads[wheels[0]])
    require(
        version == manifest["version"] and python == manifest["requires_python"],
        "wheel_manifest_mismatch",
    )
    return manifest


def archive_payloads(path):
    data = read_file(path, MAX_ARCHIVE)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        require(
            len(entries) == 5
            and len(set(names)) == 5
            and sum(entry.file_size for entry in entries) <= MAX_ARCHIVE,
            "invalid_archive_inventory",
        )
        for entry in entries:
            require(
                (entry.filename in FIXED | {"release.json"} or WHEEL.fullmatch(entry.filename))
                and 0 < entry.file_size <= MAX_FILE
                and not entry.is_dir()
                and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG),
                "invalid_archive_entry",
            )
        return {entry.filename: archive.read(entry) for entry in entries}


def directory_payloads(path):
    require(path.is_dir() and not path.is_symlink(), "directory_required")
    entries = list(path.iterdir())
    require(len(entries) == 5, "invalid_file_inventory")
    require(
        all(
            entry.name in FIXED | {"release.json"} or WHEEL.fullmatch(entry.name)
            for entry in entries
        ),
        "invalid_file_inventory",
    )
    return {
        entry.name: read_file(entry, 65536 if entry.name == "release.json" else MAX_FILE)
        for entry in entries
    }


def verify(path, expected_source, *, directory=False):
    payloads = directory_payloads(path) if directory else archive_payloads(path)
    return inspect_payloads(payloads, expected_source), payloads


def exclusive_file(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
    except BaseException:
        path.unlink()
        raise


def build(wheel, requirements, readme, source, output):
    require(COMMIT.fullmatch(source), "invalid_source_commit")
    payloads = {
        wheel.name: read_file(wheel),
        "requirements-runtime.txt": read_file(requirements, 4 * 1024 * 1024),
        "README.md": read_file(readme, 128 * 1024),
        "release.py": read_file(Path(__file__), 128 * 1024),
    }
    version, python = wheel_metadata(wheel.name, payloads[wheel.name])
    payloads["README.md"] = (
        payloads["README.md"]
        .decode("utf-8")
        .replace("{{SOURCE_COMMIT}}", source)
        .replace("{{VERSION}}", version)
        .encode()
    )
    manifest = {
        "schema": 1,
        "project": "testatlas",
        "version": version,
        "requires_python": python,
        "source_commit": source,
        "files": {
            name: {"size_bytes": len(data), "sha256": digest(data)}
            for name, data in sorted(payloads.items())
        },
    }
    payloads["release.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    inspect_payloads(payloads, source)
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(payloads.items()):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o600) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, data)
    data = result.getvalue()
    require(len(data) <= MAX_ARCHIVE, "archive_size_outside_profile")
    exclusive_file(output, data)
    return {
        "status": "created",
        "source_commit": source,
        "version": version,
        "archive_sha256": digest(data),
        "wheel_sha256": digest(payloads[wheel.name]),
    }


def unpack(archive, destination, source):
    manifest, payloads = verify(archive, source)
    # Verify all bytes before creating a new private directory; never replace existing paths.
    destination.mkdir(mode=0o700)
    created = []
    try:
        for name, data in sorted(payloads.items()):
            path = destination / name
            exclusive_file(path, data)
            created.append(path)
    except (OSError, KeyboardInterrupt):
        for path in created:
            path.unlink()
        destination.rmdir()
        raise
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build")
    for name in ("wheel", "requirements", "readme", "output"):
        create.add_argument("--" + name, type=Path, required=True)
    create.add_argument("--source-commit", required=True)
    check = commands.add_parser("verify")
    inputs = check.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--archive", type=Path)
    inputs.add_argument("--directory", type=Path)
    check.add_argument("--expected-source", required=True)
    extract = commands.add_parser("unpack")
    extract.add_argument("--archive", type=Path, required=True)
    extract.add_argument("--destination", type=Path, required=True)
    extract.add_argument("--expected-source", required=True)
    args = parser.parse_args()
    try:
        if args.command == "build":
            report = build(
                args.wheel, args.requirements, args.readme, args.source_commit, args.output
            )
        else:
            manifest = (
                unpack(args.archive, args.destination, args.expected_source)
                if args.command == "unpack"
                else verify(
                    args.directory or args.archive,
                    args.expected_source,
                    directory=args.directory is not None,
                )[0]
            )
            report = {
                "status": "unpacked" if args.command == "unpack" else "verified",
                "source_commit": manifest["source_commit"],
                "version": manifest["version"],
                "payload_files_verified": len(manifest["files"]),
                "authorship_verified": False,
            }
        print(json.dumps(report))
        return 0
    except (
        BundleError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        zipfile.BadZipFile,
    ) as error:
        reason = str(error) if isinstance(error, BundleError) else "bundle_unavailable_or_invalid"
        print(json.dumps({"status": "blocked", "reason_code": reason}))
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"status": "blocked", "reason_code": "interrupted"}))
        return 130


if __name__ == "__main__":
    sys.exit(main())
