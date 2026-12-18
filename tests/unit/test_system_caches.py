"""Only use synthetic downloads and help indexes under the test client HOME."""

import io
import plistlib
import subprocess
import zipfile
from pathlib import Path

from test_clean_now import API, old
from test_clean_now import client as client

HELP = "Library/Caches/com.apple.helpd/"
UPDATE = "Library/Caches/ollama/updates/" + "a" * 64 + "/Ollama-darwin.zip"


def test_pending_update_distinguished_from_settings_and_generated_data(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "Ollama.app/Contents/Info.plist",
            plistlib.dumps(
                {"CFBundleIdentifier": "com.electron.ollama", "CFBundleVersion": "999.9.9"}
            ),
        )
    archive = old(UPDATE, buf.getvalue())
    settings = old(HELP + "HSTS.plist")
    index = old(HELP + "Generated/demo/en_US.cshelpindex")
    response = client.get(API + "/preview")
    assert str(Path.home()) not in response.text
    data = response.json()
    assert not data["token"] and not data["groups"]
    reasons = {r["label"]: r["reason"] for r in data["exclusions"]}
    assert reasons["Ollama"] == "update"
    assert reasons["macOS 도움말 설정"] == "settings"
    assert reasons["macOS 도움말 색인"] == "unverified"
    assert all(p.exists() for p in (archive, settings, index))


def register(book):
    uid = plistlib.UID
    return old(
        HELP + "CSHelpIndex.plist",
        plistlib.dumps(
            {
                "$archiver": "NSKeyedArchiver",
                "$top": {"IndexedBooks": uid(1)},
                "$objects": [
                    "$null",
                    {"NS.keys": [uid(2)], "NS.objects": [uid(3)]},
                    book,
                    {"bookID": uid(2)},
                ],
            },
            fmt=plistlib.FMT_BINARY,
        ),
    )


def test_retired_help_index_requires_unchanged_independent_response(client):
    pages = Path.home() / "Pages"
    pages.mkdir()
    source = pages / "index.html"
    source.write_text("<html><head><title>Dahri</title></head><body>Help fixture</body></html>")
    book = "com.apple.Safari.help*15.1"
    target = Path.home() / HELP / "Generated" / book / "en_US.cshelpindex"
    target.parent.mkdir(parents=True)

    def generate():
        subprocess.run(
            [
                "/usr/bin/hiutil",
                "-I",
                "corespotlight",
                "-C",
                "-l",
                "en_US",
                "-f",
                str(target),
                str(pages),
            ],
            check=True,
        )
        decoded = subprocess.run(
            ["/usr/bin/compression_tool", "-decode", "-a", "lzfse"],
            input=target.read_bytes(),
            capture_output=True,
            check=True,
        ).stdout
        assert b"CSSearchableItem" in decoded
        return target.read_bytes()

    encoded = generate()
    target = old(HELP + "Generated/" + book + "/en_US.cshelpindex", encoded)
    backup = old(HELP + "fsCachedData/ABADBABE-DADE-1234-9876-001122334455", encoded)
    register(book)
    assert not client.get(API + "/preview").json()["token"]
    register("com.apple.Safari.help*17.1")
    grant = client.get(API + "/preview").json()["token"]
    assert grant
    backup.write_bytes(b"replaced")
    assert client.post(API + "/run", json={"token": grant}).json()["deleted_count"] == 0
    assert target.exists()
    old(str(backup.relative_to(Path.home())), encoded)
    grant = client.get(API + "/preview").json()["token"]
    assert client.post(API + "/run", json={"token": grant}).json()["deleted_count"] == 1
    assert not target.exists() and backup.read_bytes() == encoded
    assert generate() and source.exists() and backup.read_bytes() == encoded


def test_arbitrary_compressed_duplicate_not_a_help_index(client):
    encoded = subprocess.run(
        ["/usr/bin/compression_tool", "-encode", "-a", "lzfse"],
        input=plistlib.dumps({"demo": list(range(100))}),
        capture_output=True,
        check=True,
    ).stdout
    old(HELP + "Generated/com.apple.Safari.help*14.1/en_US.cshelpindex", encoded)
    old(HELP + "fsCachedData/ABADBABE-DADE-1234-9876-001122334455", encoded)
    register("com.apple.Safari.help*15.1")
    assert not client.get(API + "/preview").json()["token"]
