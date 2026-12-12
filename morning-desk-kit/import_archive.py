#!/usr/bin/env python3
"""
Bring the archive from the Claude version of The Morning Desk into this site.

1. Open the Claude app, press "Copy whole archive (JSON)" at the bottom.
2. Paste into a text file, e.g. archive.json, and save it in this folder.
3. Run:  python import_archive.py archive.json

Each edition becomes docs/data/editions/YYYY-MM-DD.json and docs/data/toc.json
is rebuilt. Editions already here with the same date are replaced. The list of
used stories and links in state/used.json is updated so nothing repeats.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "docs" / "data"
EDITIONS = DATA / "editions"
STATE = ROOT / "state" / "used.json"


def toc_entry(e):
    fic = next((s for s in e.get("sections", []) if s.get("id") == "fiction"), {"items": []})["items"]
    return {"date": e["date"], "weekday": e.get("weekday", ""),
            "banner": (e.get("banner") or {}).get("headline", "")[:120],
            "essay_kind": (e.get("essay") or {}).get("kind", ""), "essay_title": (e.get("essay") or {}).get("title", ""),
            "fiction_urls": [i.get("url", "") for i in fic], "fiction_authors": [i.get("author", "") for i in fic]}


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: python import_archive.py archive.json")
    raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    editions = raw if isinstance(raw, list) else raw.get("editions", [raw])
    editions = [e for e in editions if isinstance(e, dict) and e.get("date")]
    if not editions:
        sys.exit("No editions found in that file.")
    EDITIONS.mkdir(parents=True, exist_ok=True)
    for e in editions:
        (EDITIONS / f"{e['date']}.json").write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")

    toc = [toc_entry(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(EDITIONS.glob("*.json"))]
    toc.sort(key=lambda t: t["date"], reverse=True)
    (DATA / "toc.json").write_text(json.dumps(toc, ensure_ascii=False, indent=1), encoding="utf-8")

    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    for k in ("news_urls", "banner_urls", "essay_urls", "fiction_urls"):
        state.setdefault(k, [])
    for e in editions:
        for s in e.get("sections", []):
            key = "fiction_urls" if s.get("id") == "fiction" else "news_urls"
            state[key] += [i["url"] for i in s.get("items", []) if i.get("url") and i["url"] not in state[key]]
        if (e.get("banner") or {}).get("url"):
            state["banner_urls"].append(e["banner"]["url"])
        if (e.get("essay") or {}).get("url"):
            state["essay_urls"].append(e["essay"]["url"])
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Imported {len(editions)} edition(s). The archive now holds {len(toc)}.")


if __name__ == "__main__":
    main()
