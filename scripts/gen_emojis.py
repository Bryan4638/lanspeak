"""Genera app/ui/assets/emojis.json (selector de emojis) — se ejecuta una sola vez.

    curl -o /tmp/emoji-test.txt https://unicode.org/Public/emoji/15.1/emoji-test.txt
    uv run --with emoji python scripts/gen_emojis.py /tmp/emoji-test.txt

- Categorías y orden: emoji-test.txt de Unicode (solo «fully-qualified»).
- Nombres en español: paquete `emoji` (datos CLDR).
- Sin variantes de tono de piel y hasta Emoji 14.0 (las fuentes de sistemas
  algo antiguos no traen los más nuevos y saldrían como cuadrados).
"""

import json
import re
import sys
from pathlib import Path

import emoji

GROUPS = {  # grupo de Unicode → (clave, nombre en español)
    "Smileys & Emotion": "Caras y emociones",
    "People & Body": "Personas",
    "Animals & Nature": "Animales y naturaleza",
    "Food & Drink": "Comida y bebida",
    "Travel & Places": "Viajes y lugares",
    "Activities": "Actividades",
    "Objects": "Objetos",
    "Symbols": "Símbolos",
    "Flags": "Banderas",
}
SKIN = re.compile("[\U0001F3FB-\U0001F3FF]")
MAX_VERSION = 14.0


def main(src: str) -> None:
    if hasattr(emoji, "config") and hasattr(emoji.config, "load_language"):
        emoji.config.load_language("es")  # emoji >= 2.13 carga los idiomas aparte
    groups, items, group = list(GROUPS.values()), [], None
    for line in Path(src).read_text(encoding="utf-8").splitlines():
        if line.startswith("# group:"):
            group = line.split(":", 1)[1].strip()
            continue
        if "; fully-qualified" not in line or group not in GROUPS:
            continue
        m = re.search(r"#\s*(\S+)\s+E(\d+\.\d+)\s+(.*)$", line)
        if not m:
            continue
        char, ver, en = m.group(1), float(m.group(2)), m.group(3)
        if ver > MAX_VERSION or SKIN.search(char):
            continue
        data = emoji.EMOJI_DATA.get(char) or emoji.EMOJI_DATA.get(char.replace("️", ""))
        es = (data or {}).get("es", "").strip(":").replace("_", " ")
        items.append([groups.index(GROUPS[group]), char, es or en, en])
    out = Path(__file__).resolve().parents[1] / "app" / "ui" / "assets" / "emojis.json"
    out.write_text(json.dumps({"groups": groups, "emojis": items}, ensure_ascii=False, separators=(",", ":")),
                   encoding="utf-8")
    print(f"{len(items)} emojis → {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main(sys.argv[1])
