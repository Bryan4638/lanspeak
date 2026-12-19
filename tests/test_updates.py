"""Actualizaciones: firma, GitHub (simulado), reparto por la red local e instalación."""

import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from app import config
from app.core import update_key, updates
from app.core.identity import Identity
from app.core.peers import PeerManager
from app.core.updates import SIG_CONTEXT, UpdateError, UpdateService, is_newer, parse_version, verify_manifest
from app.storage.db import Database
from tests.test_peers import wait_for


def _load_release_script():
    # packaging/ choca con la librería «packaging» de PyPI: se carga por ruta
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "packaging" / "release_manifest.py"
    spec = importlib.util.spec_from_file_location("release_manifest", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


release_manifest = _load_release_script()

KEY = SigningKey.generate()
OTHER = SigningKey.generate()
KEY_NAME = updates.platform_asset_keys()[0]


@pytest.fixture(autouse=True)
def _public_key(monkeypatch):
    monkeypatch.setattr(update_key, "PUBLIC_KEY", KEY.verify_key.encode().hex())


def make_release(tmp_path: Path, version="1.2.0", payload=b"instalador-nuevo" * 5000, key=KEY, protocol=None):
    name = f"LanSpeak-{version}-installer.bin"
    (tmp_path / "gh").mkdir(exist_ok=True)
    (tmp_path / "gh" / name).write_bytes(payload)
    manifest = {
        "app": "lanspeak", "version": version, "protocol": protocol or config.PROTOCOL_VERSION,
        "notes": "- Novedad importante", "assets": {
            KEY_NAME: {"name": name, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()},
        },
    }
    raw = json.dumps(manifest).encode()
    sig = key.sign(SIG_CONTEXT + raw).signature.hex().encode()
    return raw, sig, name, payload


class FakeGitHub:
    """Hace de api.github.com + descargas, sin red."""

    def __init__(self, tmp_path, raw, sig, name, payload=None):
        self.raw, self.sig, self.name, self.calls = raw, sig, name, []
        self.payload = payload if payload is not None else (tmp_path / "gh" / name).read_bytes()

    def __call__(self, url, dest=None, on_progress=None, cancelled=None, timeout=20):
        self.calls.append(url)
        if url == updates.API_LATEST:
            return json.dumps({"html_url": "https://example/rel", "body": "## Novedades\n- Algo",
                               "assets": [{"name": n, "browser_download_url": f"https://dl/{n}"}
                                          for n in ("manifest.json", "manifest.json.sig", self.name)]}).encode()
        if url.endswith("/manifest.json"):
            return self.raw
        if url.endswith("/manifest.json.sig"):
            return self.sig
        if url.endswith(self.name):
            Path(dest).write_bytes(self.payload)
            if on_progress:
                on_progress(len(self.payload), len(self.payload))
            return None
        raise AssertionError(url)


def offline(*a, **k):
    raise OSError("sin internet")


class Peer:
    def __init__(self, name, tmp_path, fetch=offline, current="1.0.0"):
        self.pm = PeerManager(Identity.generate(), name, host="127.0.0.1")
        self.db = Database(tmp_path / f"{name}.db")
        self.up = UpdateService(self.pm, self.db, tmp_path / f"{name}-updates", fetch=fetch,
                                current=current, first_check_delay=3600)

    @property
    def id(self):
        return self.pm.identity.peer_id


async def link(a, b):
    a.pm.connect_manual("127.0.0.1", b.pm.port)
    await wait_for(lambda: b.id in a.pm.connections and a.id in b.pm.connections)


# ------------------------------------------------------------------ unidades
def test_versions():
    assert parse_version("v0.10.0") == (0, 10) == parse_version("0.10")
    assert is_newer("0.10.0", "0.9.9") and is_newer("1.0", "0.99")
    assert not is_newer("0.9.0", "0.9") and not is_newer("0.9.0", "0.10.0")


def test_signature_checks(tmp_path):
    raw, sig, *_ = make_release(tmp_path)
    assert verify_manifest(raw, sig)["version"] == "1.2.0"
    assert verify_manifest(raw, bytes.fromhex(sig.decode()))["version"] == "1.2.0"  # binaria también
    with pytest.raises(UpdateError):
        verify_manifest(raw.replace(b"1.2.0", b"6.6.6"), sig)  # manipulado
    raw2, sig2, *_ = make_release(tmp_path, key=OTHER)
    with pytest.raises(UpdateError):
        verify_manifest(raw2, sig2)  # firmado por otro
    bad = json.dumps({"app": "lanspeak", "version": "2", "assets": {"x": {"name": "../../etc/passwd", "size": 1,
                                                                            "sha256": "0" * 64}}}).encode()
    with pytest.raises(UpdateError):
        verify_manifest(bad, KEY.sign(SIG_CONTEXT + bad).signature)  # nombre peligroso


def test_release_script_matches_app():
    assert release_manifest.SIG_CONTEXT == SIG_CONTEXT
    assert release_manifest.asset_key("LanSpeak-1.0.0-windows-x64-setup.exe") == "windows-x64"
    assert release_manifest.asset_key("LanSpeak-1.0.0-macos-arm64.dmg") == "macos-arm64"
    assert release_manifest.asset_key("LanSpeak-1.0.0-linux-x86_64.AppImage") == "linux-x86_64"
    assert release_manifest.asset_key("LanSpeak-1.0.0-linux-x86_64.tar.gz") is None
    assert release_manifest.protocol_version() == config.PROTOCOL_VERSION


# ------------------------------------------------------------------- GitHub
async def test_github_check_download_and_install(tmp_path, monkeypatch):
    raw, sig, name, payload = make_release(tmp_path)
    gh = FakeGitHub(tmp_path, raw, sig, name)
    a = Peer("ana", tmp_path, fetch=gh)
    await a.pm.start()
    try:
        await a.up.check()
        assert a.up.state == "available" and a.up.latest_version == "1.2.0"
        assert "Novedades" in a.up.notes and not a.up.required
        a.up.download()
        await wait_for(lambda: a.up.state == "ready")
        assert a.up.source == "GitHub"
        assert (a.up.folder / name).read_bytes() == payload

        # Instalar: lanza el instalador y pide cerrar la app
        launched, quit_ = [], []
        monkeypatch.setattr(updates, "install_supported", lambda: (True, ""))
        a.up.launcher = lambda p: launched.append(p) or True
        a.up.request_quit = lambda: quit_.append(True)
        a.up.install()
        assert launched == [a.up.folder / name] and quit_ == [True] and a.up.state == "installing"
    finally:
        await a.up.close()
        await a.pm.stop()


async def test_tampered_download_is_rejected(tmp_path):
    raw, sig, name, _ = make_release(tmp_path)
    gh = FakeGitHub(tmp_path, raw, sig, name, payload=b"malware" * 100)
    a = Peer("ana", tmp_path, fetch=gh)
    await a.pm.start()
    try:
        await a.up.check()
        a.up.download()
        await wait_for(lambda: a.up.state != "downloading" and a.up.error)
        assert a.up.state == "available" and "no coincide" in a.up.error
        assert not (a.up.folder / name).exists()
    finally:
        await a.pm.stop()


async def test_survives_restart_and_cleans_old(tmp_path):
    raw, sig, name, payload = make_release(tmp_path)
    a = Peer("ana", tmp_path, fetch=FakeGitHub(tmp_path, raw, sig, name))
    await a.pm.start()
    await a.up.check()
    a.up.download()
    await wait_for(lambda: a.up.state == "ready")
    await a.pm.stop()
    # Al reabrir recuerda el manifiesto y el instalador verificado
    again = UpdateService(PeerManager(Identity.generate(), "x"), a.db, a.up.folder, fetch=offline, current="1.0.0")
    await again.start()
    assert again.state == "ready" and again.latest_version == "1.2.0"
    await again.close()
    # Ya instalada (versión actual = 1.2.0): no avisa, pero conserva el instalador para los colegas
    installed = UpdateService(PeerManager(Identity.generate(), "y"), a.db, a.up.folder, fetch=offline, current="1.2.0")
    await installed.start()
    assert installed.state == "idle" and KEY_NAME in installed._verified
    await installed.close()


# --------------------------------------------------------------- red local
async def test_lan_distribution_without_internet(tmp_path):
    raw, sig, name, payload = make_release(tmp_path)
    a = Peer("ana", tmp_path, fetch=FakeGitHub(tmp_path, raw, sig, name))
    b = Peer("beto", tmp_path, fetch=offline)          # sin internet
    c = Peer("carla", tmp_path, fetch=offline, current="1.2.0")  # ya actualizada, sin instalador
    for p in (a, b, c):
        await p.pm.start()
    try:
        await a.up.check()
        a.up.download()
        await wait_for(lambda: a.up.state == "ready")
        await link(a, b)
        await link(b, c)
        # Beto se entera por Ana y se lo descarga de ella
        await wait_for(lambda: b.up.state == "available" and KEY_NAME in b.up.lan_sources)
        b.up.download()
        await wait_for(lambda: b.up.state == "ready")
        assert b.up.source == "ana" and (b.up.folder / name).read_bytes() == payload
        # Carla ya la tiene instalada: conoce el manifiesto pero no avisa
        await wait_for(lambda: c.up.latest_version == "1.2.0")
        assert c.up.state == "idle"
    finally:
        for p in (a, b, c):
            await p.up.close()
            await p.pm.stop()


async def test_lan_rejects_forged_manifest_and_bad_bytes(tmp_path):
    raw, sig, name, payload = make_release(tmp_path)
    gh = FakeGitHub(tmp_path, raw, sig, name)
    a = Peer("ana", tmp_path, fetch=gh)
    b = Peer("beto", tmp_path, fetch=gh)
    for p in (a, b):
        await p.pm.start()
    try:
        await link(a, b)
        # 1) Manifiesto firmado con otra clave: ignorado
        (tmp_path / "forged").mkdir()
        fake_raw, fake_sig, *_ = make_release(tmp_path / "forged", version="9.9.9", key=OTHER)
        await a.pm.send(b.id, {"t": updates.UPD_HAVE, "manifest": fake_raw, "sig": fake_sig,
                               "assets": [KEY_NAME], "port": a.pm.port})
        await asyncio.sleep(0.3)
        assert b.up.manifest is None

        # 2) Ana dice tener el instalador pero sirve basura: Beto lo descarta y tira de GitHub
        await a.up.check()
        (a.up.folder / name).write_bytes(b"x" * len(payload))  # corrompido después de verificar
        a.up._verified.add(KEY_NAME)
        await a.up._announce_all()
        await wait_for(lambda: KEY_NAME in b.up.lan_sources)
        b.up.download()
        await wait_for(lambda: b.up.state == "ready")
        assert b.up.source == "GitHub" and (b.up.folder / name).read_bytes() == payload
    finally:
        for p in (a, b):
            await p.up.close()
            await p.pm.stop()


async def test_required_when_protocol_changes(tmp_path):
    raw, sig, name, _ = make_release(tmp_path, protocol=config.PROTOCOL_VERSION + 1)
    a = Peer("ana", tmp_path, fetch=FakeGitHub(tmp_path, raw, sig, name))
    await a.pm.start()
    try:
        await a.up.check()
        assert a.up.required
    finally:
        await a.pm.stop()


async def test_source_checkout_cannot_self_install(tmp_path):
    raw, sig, name, _ = make_release(tmp_path)
    a = Peer("ana", tmp_path, fetch=FakeGitHub(tmp_path, raw, sig, name))
    await a.pm.start()
    try:
        await a.up.check()
        a.up.download()
        await wait_for(lambda: a.up.state == "ready")
        ok, why = a.up.can_install
        assert not ok and "código fuente" in why
        a.up.install()
        assert a.up.state == "ready" and a.up.error
    finally:
        await a.pm.stop()
