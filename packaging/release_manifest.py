"""Manifiesto firmado de las actualizaciones de LanSpeak.

    # Una sola vez: crea la clave de firma (privada) y muestra la pública
    uv run python packaging/release_manifest.py keygen

    # CI (o a mano): manifiesto de los instaladores de una carpeta
    UPDATE_SIGNING_KEY=<hex> python packaging/release_manifest.py make out/ --version 0.10.0 --notes-file notes.md

    # Añadir el .dmg de macOS a una Release ya publicada (lo construyes en tu Mac)
    uv run python packaging/release_manifest.py add v0.10.0 dist/LanSpeak-0.10.0-macos-x86_64.dmg

La clave privada se lee de UPDATE_SIGNING_KEY o de ~/.config/lanspeak/update-signing.key.
Solo necesita PyNaCl (no importa la app entera, para que CI vaya rápido).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parent.parent
SIG_CONTEXT = b"lanspeak-update-v1:"  # igual que app/core/updates.py
KEY_FILE = Path.home() / ".config" / "lanspeak" / "update-signing.key"
PUBLIC_KEY_PY = ROOT / "app" / "core" / "update_key.py"

# nombre de archivo -> clave del instalador en el manifiesto
PATTERNS = [
    (re.compile(r"-windows-x64-setup\.exe$"), lambda m: "windows-x64"),
    (re.compile(r"-macos-(x86_64|arm64)\.dmg$"), lambda m: f"macos-{m.group(1)}"),
    (re.compile(r"-linux-(x86_64|arm64)\.AppImage$"), lambda m: f"linux-{m.group(1)}"),
]


def asset_key(name: str) -> str | None:
    for rx, key in PATTERNS:
        if m := rx.search(name):
            return key(m)
    return None


def protocol_version() -> int:
    src = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    return int(re.search(r"^PROTOCOL_VERSION\s*=\s*(\d+)", src, re.M).group(1))


def load_key() -> SigningKey:
    hexkey = os.environ.get("UPDATE_SIGNING_KEY", "").strip()
    if not hexkey and KEY_FILE.exists():
        hexkey = KEY_FILE.read_text().strip()
    if not hexkey:
        sys.exit("Falta la clave de firma: UPDATE_SIGNING_KEY o " + str(KEY_FILE))
    return SigningKey(bytes.fromhex(hexkey))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def describe(path: Path) -> tuple[str, dict]:
    key = asset_key(path.name)
    if not key:
        raise SystemExit(f"No sé qué instalador es {path.name}")
    return key, {"name": path.name, "size": path.stat().st_size, "sha256": sha256(path)}


def write_signed(manifest: dict, out_dir: Path, key: SigningKey) -> None:
    raw = json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True).encode()
    sig = key.sign(SIG_CONTEXT + raw).signature
    (out_dir / "manifest.json").write_bytes(raw)
    (out_dir / "manifest.json.sig").write_text(sig.hex())
    print(f"manifest.json firmado · versión {manifest['version']} · " + ", ".join(sorted(manifest["assets"])))


# ------------------------------------------------------------------ comandos
def cmd_keygen(args) -> None:
    if KEY_FILE.exists() and not args.force:
        sys.exit(f"Ya existe {KEY_FILE} (usa --force para reemplazarla: las apps instaladas dejarían de aceptar "
                 "las actualizaciones firmadas con la nueva)")
    key = SigningKey.generate()
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(key.encode().hex())
    KEY_FILE.chmod(0o600)
    pub = key.verify_key.encode().hex()
    PUBLIC_KEY_PY.write_text(
        '"""Clave pública que verifica las actualizaciones (Ed25519).\n\n'
        "La privada la tiene solo quien publica (secreto UPDATE_SIGNING_KEY de GitHub y\n"
        '~/.config/lanspeak/update-signing.key). Generada con packaging/release_manifest.py keygen.\n"""\n\n'
        f'PUBLIC_KEY = "{pub}"\n', encoding="utf-8")
    print(f"Clave privada: {KEY_FILE}  (¡haz una copia de seguridad!)")
    print(f"Clave pública: {pub}  (escrita en {PUBLIC_KEY_PY.relative_to(ROOT)})")


def cmd_make(args) -> None:
    folder = Path(args.dir)
    assets = dict(describe(p) for p in sorted(folder.iterdir()) if p.is_file() and asset_key(p.name))
    if not assets:
        sys.exit(f"No hay instaladores en {folder}")
    notes = Path(args.notes_file).read_text(encoding="utf-8").strip() if args.notes_file else ""
    manifest = {
        "app": "lanspeak",
        "version": args.version.lstrip("v"),
        "protocol": args.protocol or protocol_version(),
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "notes": notes,
        "assets": assets,
    }
    write_signed(manifest, folder, load_key())


def cmd_add(args) -> None:
    """Añade instaladores a una Release publicada y vuelve a firmar el manifiesto."""
    key = load_key()
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        subprocess.run(["gh", "release", "download", args.tag, "-p", "manifest.json", "-D", tmp], check=True)
        manifest = json.loads((tmpd / "manifest.json").read_text(encoding="utf-8"))
        files = [Path(f) for f in args.files]
        for f in files:
            k, desc = describe(f)
            manifest["assets"][k] = desc
            print(f"+ {k}: {f.name}")
        write_signed(manifest, tmpd, key)
        subprocess.run(["gh", "release", "upload", args.tag, "--clobber", *map(str, files),
                        str(tmpd / "manifest.json"), str(tmpd / "manifest.json.sig")], check=True)
    print("Release actualizada")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen", help="crea la clave de firma")
    k.add_argument("--force", action="store_true")
    m = sub.add_parser("make", help="genera manifest.json(.sig) para los instaladores de una carpeta")
    m.add_argument("dir")
    m.add_argument("--version", required=True)
    m.add_argument("--notes-file")
    m.add_argument("--protocol", type=int)
    a = sub.add_parser("add", help="añade instaladores (p. ej. el .dmg) a una Release publicada")
    a.add_argument("tag")
    a.add_argument("files", nargs="+")
    args = p.parse_args()
    {"keygen": cmd_keygen, "make": cmd_make, "add": cmd_add}[args.cmd](args)


if __name__ == "__main__":
    main()
