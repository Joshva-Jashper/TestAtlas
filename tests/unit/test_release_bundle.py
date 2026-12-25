"""Deployment bundles reject changed/mixed inputs before unpacking or installation."""

import importlib.util
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools/release_bundle.py"
spec = importlib.util.spec_from_file_location("release_bundle", TOOL)
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)
SOURCE = "a" * 40


@pytest.fixture
def inputs(tmp_path):
    wheel = tmp_path / "testatlas-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as z:
        z.writestr(
            "testatlas-0.1.0.dist-info/METADATA",
            "Name: testatlas\nVersion: 0.1.0\nRequires-Python: >=3.12,<3.14\n",
        )
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("httpx==0.28.1 --hash=sha256:" + "b" * 64 + "\n")
    readme = tmp_path / "README.md"
    readme.write_text("Source {{SOURCE_COMMIT}} version {{VERSION}}\n")
    return wheel, requirements, readme


def built(tmp_path, inputs):
    path = tmp_path / "release.zip"
    bundle.build(*inputs, SOURCE, path)
    return path


def test_reproducible_bounded_bundle_standalone_verification_and_private_unpack(tmp_path, inputs):
    first = built(tmp_path, inputs)
    second = tmp_path / "second.zip"
    os.utime(inputs[0], (1000, 1000))
    bundle.build(*inputs, SOURCE, second)
    assert first.read_bytes() == second.read_bytes()
    assert stat.S_IMODE(first.stat().st_mode) == 0o600
    manifest, payloads = bundle.verify(first, SOURCE)
    assert set(payloads) == set(manifest["files"]) | {"release.json"}
    assert len(payloads) == 5 and manifest["source_commit"] == SOURCE
    assert payloads["README.md"] == f"Source {SOURCE} version 0.1.0\n".encode()
    destination = tmp_path / "extracted"
    bundle.unpack(first, destination, SOURCE)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in destination.iterdir())
    before = {p.name: p.read_bytes() for p in destination.iterdir()}
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(destination / "release.py"),
            "verify",
            "--directory",
            str(destination),
            "--expected-source",
            SOURCE,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout)["payload_files_verified"] == 4
    assert json.loads(result.stdout)["authorship_verified"] is False
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == before


@pytest.mark.parametrize("fault", ["changed", "extra", "missing", "symlink", "source", "proof"])
def test_changed_directory_never_verifies_or_repairs(tmp_path, inputs, fault):
    path = built(tmp_path, inputs)
    destination = tmp_path / "files"
    bundle.unpack(path, destination, SOURCE)
    expected = SOURCE
    if fault == "changed":
        (destination / "README.md").write_text("changed")
    elif fault == "extra":
        (destination / ".env").write_text("private-do-not-bundle")
    elif fault == "missing":
        (destination / "release.py").unlink()
    elif fault == "symlink":
        (destination / "README.md").unlink()
        (destination / "README.md").symlink_to(inputs[2])
    elif fault == "source":
        expected = "b" * 40
    else:
        manifest = json.loads((destination / "release.json").read_bytes())
        manifest["files"]["README.md"]["size_bytes"] = True
        (destination / "release.json").write_text(json.dumps(manifest))
    before = {p.name: p.read_bytes() for p in destination.iterdir()}
    with pytest.raises(bundle.BundleError):
        bundle.verify(destination, expected, directory=True)
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == before


@pytest.mark.parametrize("fault", ["traversal", "duplicate", "link", "oversized", "tamper"])
def test_archive_inventory_and_bytes_checked_before_creating_destination(tmp_path, inputs, fault):
    good = built(tmp_path, inputs)
    payloads = bundle.archive_payloads(good)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        for name, data in payloads.items():
            if name == "README.md":
                if fault == "traversal":
                    name = "../README.md"
                elif fault == "tamper":
                    data = b"changed"
                elif fault == "oversized":
                    data = b"x" * (bundle.MAX_FILE + 1)
                elif fault == "link":
                    entry = zipfile.ZipInfo(name)
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(entry, b"/outside")
                    continue
            archive.writestr(name, data)
        if fault == "duplicate":
            with pytest.warns(UserWarning):
                archive.writestr("README.md", b"duplicate")
    destination = tmp_path / "never"
    with pytest.raises(bundle.BundleError):
        bundle.unpack(bad, destination, SOURCE)
    assert not destination.exists()


def test_existing_outputs_are_preserved_and_cli_errors_hide_paths(tmp_path, inputs):
    path = built(tmp_path, inputs)
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        bundle.build(*inputs, SOURCE, path)
    assert path.read_bytes() == original
    destination = tmp_path / "existing"
    destination.mkdir()
    (destination / "keep").write_text("preserve")
    with pytest.raises(FileExistsError):
        bundle.unpack(path, destination, SOURCE)
    assert (destination / "keep").read_text() == "preserve"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(TOOL),
            "verify",
            "--archive",
            str(tmp_path / "private-missing"),
            "--expected-source",
            SOURCE,
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["status"] == "blocked"
    assert "private-missing" not in result.stdout and not result.stderr


def test_unpack_failure_removes_only_created_outputs(tmp_path, inputs, monkeypatch):
    path = built(tmp_path, inputs)
    write = bundle.exclusive_file
    calls = 0

    def fail_second(target, data):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("private-write-failure")
        write(target, data)

    monkeypatch.setattr(bundle, "exclusive_file", fail_second)
    destination = tmp_path / "incomplete"
    with pytest.raises(OSError):
        bundle.unpack(path, destination, SOURCE)
    assert not destination.exists()
    assert bundle.verify(path, SOURCE)[0]["source_commit"] == SOURCE


def test_malformed_deep_manifest_cli_fails_without_traceback(tmp_path, inputs):
    path = built(tmp_path, inputs)
    destination = tmp_path / "deep"
    bundle.unpack(path, destination, SOURCE)
    (destination / "release.json").write_text("[" * 1500 + "]" * 1500)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(TOOL),
            "verify",
            "--directory",
            str(destination),
            "--expected-source",
            SOURCE,
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout)["reason_code"] in {
        "invalid_manifest",
        "bundle_unavailable_or_invalid",
    }
