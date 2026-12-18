"""Download proofs are local. The only home in these tests is pytest's temporary one."""

import base64
import hashlib
import io
import json
import tarfile
import time
import zipfile

from test_clean_now import API, old
from test_clean_now import client as client

from dahri_core.maintenance.handle_guard import HandleProbeResult


def tar(name, kind="gz"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:" + kind) as stream:
        entry = tarfile.TarInfo(name)
        entry.size = 2
        stream.addfile(entry, io.BytesIO(b"ok"))
    return buf.getvalue()


def zipped(name, data):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as stream:
        stream.writestr(name, data)
    return buf.getvalue()


def zsh():
    return old(
        ".zcompdump",
        b"""#files: 1\tversion: 5.9

_comps=(
'foo' '_foo'
)

_services=(
)

_patcomps=(
)

_postpatcomps=(
)

_compautos=(
)


autoload -Uz _foo

typeset -gUa _comp_assocs
_comp_assocs=( '' )
""",
    )


def rust():
    target = "aarch64-apple-darwin"
    root = f".rustup/toolchains/stable-{target}/"
    manifest = root + "lib/rustlib/"
    pkg = tar(f"rustc-1.90.0-{target}/rustc/bin/rustc", "xz")
    digest = hashlib.sha256(pkg).hexdigest()
    old(manifest + "components", b"rustc\n")
    old(manifest + "manifest-rustc", b"file:bin/rustc\n")
    old(root + "bin/rustc", b"\xcf\xfa\xed\xfe" + bytes(64)).chmod(0o755)
    proof = old(
        manifest + "multirust-channel-manifest.toml",
        f"""
manifest-version = "2"
[pkg.rustc.target.{target}]
available = true
xz_url = "https://static.rust-lang.org/dist/rustc-1.90.0-{target}.tar.xz"
xz_hash = "{digest}"
""".encode(),
    )
    return old(".rustup/downloads/" + digest, pkg), proof


def runtime(python=True):
    root, tool, version, name, url, exe = (
        (
            ".pyenv",
            "python-build",
            "3.12.10",
            "Python-3.12.10",
            "www.python.org/ftp/python/3.12.10",
            "python3.12",
        )
        if python
        else (
            ".rbenv",
            "ruby-build",
            "3.3.6",
            "ruby-3.3.6",
            "cache.ruby-lang.org/pub/ruby/3.3",
            "ruby",
        )
    )
    pkg = tar(name + "/configure")
    filename = name + (".tgz" if python else ".tar.gz")
    recipe = f'install_package "{name}" "https://{url}/{filename}#{hashlib.sha256(pkg).hexdigest()}" standard'
    old(f"{root}/plugins/{tool}/share/{tool}/{version}", recipe.encode())
    exe_path = old(f"{root}/versions/{version}/bin/{exe}", b"\xcf\xfa\xed\xfe" + bytes(64))
    exe_path.chmod(0o755)
    return old(f"{root}/cache/{filename}", pkg), exe_path


def arduino():
    root = "Library/Arduino15/"
    pkg = tar("avr-1.8.6/platform.txt", "bz2")
    name = "avr-1.8.6.tar.bz2"
    platform = {
        "architecture": "avr",
        "version": "1.8.6",
        "archiveFileName": name,
        "checksum": "SHA-256:" + hashlib.sha256(pkg).hexdigest(),
        "size": str(len(pkg)),
        "url": "https://downloads.arduino.cc/cores/" + name,
    }
    metadata = json.dumps({"packages": [{"name": "arduino", "platforms": [platform]}]}).encode()
    old(root + "package_index.json", metadata)
    base = root + "packages/arduino/hardware/avr/1.8.6/"
    old(base + "platform.txt", b"name=Arduino AVR Boards\nversion=1.8.6")
    proof = old(base + "installed.json", metadata)
    return old(root + "staging/packages/" + name, pkg), proof


def nuget():
    root = ".local/share/NuGet/http-cache/670c1461c29885f9aa22c281d8b7da90845b38e4$ps:_api.nuget.org_v3_index.json/"
    base = ".nuget/packages/demo/1.2.3/"
    pkg = zipped("demo.nuspec", b"<package/>")
    old(base + "demo.1.2.3.nupkg.sha512", base64.b64encode(hashlib.sha512(pkg).digest()))
    old(base + ".nupkg.metadata", b'{"version":2}')
    proof = old(base + "demo.1.2.3.nupkg", pkg)
    return old(root + "nupkg_demo.1.2.3.dat", pkg), proof


def composer():
    root = "Library/Caches/composer/"
    pkg = zipped("demo-ref/composer.json", b'{"name":"vendor/demo"}')
    url = "https://api.github.com/repos/vendor/demo/zipball/" + "a" * 40
    dist = {"type": "zip", "url": url, "shasum": hashlib.sha1(pkg).hexdigest()}
    index = {"packages": {"vendor/demo": [{"name": "vendor/demo", "dist": dist}]}}
    proof = old(
        root + "repo/https---repo.packagist.org/provider-vendor~demo.json",
        json.dumps(index).encode(),
    )
    return old(
        root + "files/vendor/demo/" + hashlib.sha1(url.encode()).hexdigest() + ".zip", pkg
    ), proof


def conda():
    root = "miniconda3/pkgs/"
    name = "demo-1.2.3-py312_0"
    pkg = tar("info/index.json", "bz2")
    record = {
        "name": "demo",
        "version": "1.2.3",
        "build": "py312_0",
        "fn": name + ".tar.bz2",
        "sha256": hashlib.sha256(pkg).hexdigest(),
    }
    old(root + name + "/info/index.json", json.dumps(record).encode())
    paths = {
        "paths_version": 1,
        "paths": [
            {
                "_path": "bin/demo",
                "path_type": "hardlink",
                "sha256": hashlib.sha256(b"ok").hexdigest(),
            }
        ],
    }
    old(root + name + "/info/paths.json", json.dumps(paths).encode())
    old(root + name + "/bin/demo", b"ok")
    proof = old(root + name + "/info/repodata_record.json", json.dumps(record).encode())
    return old(root + name + ".tar.bz2", pkg), proof


def opam():
    pkg = tar("demo/README")

    def copy(algo):
        digest = hashlib.new(algo, pkg).hexdigest()
        return old(f".opam/download-cache/{algo}/{digest[:2]}/{digest}", pkg)

    return copy("sha256"), copy("sha512")


def test_only_complete_copies_are_removed(client):
    copies = [rust(), runtime(), runtime(False), arduino(), nuget(), composer(), opam()]
    dump = zsh()
    saved = [
        *conda(),  # The external paths list does not match the archived contents.
        old(".zcompdump.bak", dump.read_bytes()),
        old(".rustup/downloads/" + "b" * 64, copies[0][0].read_bytes()),
        old("Library/Arduino15/staging/libraries/user.zip", zipped("user", b"ok")),
    ]
    before = client.get(API + "/preview").json()
    assert {g["label"] for g in before["groups"]} == {
        "zsh",
        "rustup",
        "pyenv",
        "rbenv",
        "Arduino",
        "NuGet",
        "Composer",
        "opam",
    }
    result = client.post(API + "/run", json={"token": before["token"]}).json()
    assert result["deleted_count"] == len(copies) + 1 and not dump.exists()
    assert all(not target.exists() and proof.exists() for target, proof in copies)
    assert all(p.exists() for p in saved)


def test_lost_evidence_corruption_and_install_in_progress(client, monkeypatch):
    copies = [rust(), runtime(), runtime(False), arduino(), nuget(), composer(), opam()]
    token = client.get(API + "/preview").json()["token"]
    assert token
    for _, proof in copies[2:]:
        proof.unlink()
    # Same name, valid archive, different contents.
    old(str(copies[1][0]), tar("Python-3.12.10/other"))
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult(
            "direct", frozenset(), frozenset({"rustup"}), time.monotonic()
        ),
    )
    assert client.get(API + "/preview").json()["token"] is None
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["skipped_count"] == len(copies) and result["deleted_count"] == 0
    assert all(p.exists() for p, _ in copies)


def test_rejects_extra_shell_code_and_unsafe_downloads(client):
    dump = zsh()
    old(
        ".zcompdump",
        dump.read_bytes().replace(b"autoload", b"my_function() { echo mine; }\nautoload"),
    )
    target, _ = runtime()
    target.touch()
    linked, _ = nuget()
    linked.with_name("keep").hardlink_to(linked)
    other, proof = opam()
    proof.unlink()
    proof.symlink_to(other)
    assert client.get(API + "/preview").json()["token"] is None


def test_lost_extracted_files_and_replaced_archives_are_preserved(client):
    archive, proof = conda()
    package, _ = nuget()
    before = client.get(API + "/preview").json()
    assert before["token"]
    (proof.parents[1] / "bin/demo").unlink()
    package.rename(package.with_name("kept"))
    old(str(package), package.with_name("kept").read_bytes())
    outcome = client.post(API + "/run", json={"token": before["token"]}).json()
    assert outcome["skipped_count"] == 1 and package.exists() and archive.exists()


def test_active_installer_during_final_probe(client, monkeypatch):
    target, _ = arduino()
    token = client.get(API + "/preview").json()["token"]
    assert token
    snapshots = iter([frozenset(), frozenset({"arduino-cli"})])
    monkeypatch.setattr(
        client.app.state.dahri.handle_guard,
        "probe",
        lambda **_: HandleProbeResult("direct", frozenset(), next(snapshots), time.monotonic()),
    )
    outcome = client.post(API + "/run", json={"token": token}).json()
    assert outcome["skipped_count"] == 1 and target.exists()


def test_unverified_or_private_sources_are_not_included(client):
    nuget_archive, _ = nuget()
    folder = nuget_archive.parent
    folder.rename(folder.with_name("f" * 40 + folder.name[40:]))
    _, index = composer()
    meta = json.loads(index.read_bytes())
    meta["packages"]["vendor/demo"][0]["dist"]["shasum"] = ""
    old(str(index), json.dumps(meta).encode())
    cp, _ = runtime()
    recipe = cp.parents[1] / "plugins/python-build/share/python-build/3.12.10"
    old(str(recipe), recipe.read_bytes().replace(b"www.python.org", b"mirror.invalid"))
    assert client.get(API + "/preview").json()["token"] is None


def test_last_copy_disappears_during_final_probe(client, monkeypatch):
    target, other = opam()
    token = client.get(API + "/preview").json()["token"]
    calls = 0

    def probe(**_):
        nonlocal calls
        calls += 1
        if calls == 2:
            other.unlink()
        return HandleProbeResult("direct", frozenset(), frozenset(), time.monotonic())

    monkeypatch.setattr(client.app.state.dahri.handle_guard, "probe", probe)
    result = client.post(API + "/run", json={"token": token}).json()
    assert result["skipped_count"] == 1 and target.exists()


def test_recent_and_unverified_downloads_explain_zero_without_disclosing_names(client):
    import os

    dump = zsh()
    os.utime(dump)
    old(".pyenv/cache/Python-3.12.2.tar.xz", b"not-installed")
    response = client.get(API + "/preview")
    data = response.json()
    assert not data["groups"] and data["token"] is None
    reasons = {(r["label"], r["reason"]) for r in data["exclusions"]}
    assert ("zsh", "recent") in reasons and ("pyenv", "unverified") in reasons
    assert "Python-3.12.2" not in response.text
