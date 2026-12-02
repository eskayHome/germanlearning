#!/usr/bin/env python3
"""Build example sentences for the app from Tatoeba bulk exports.

Tatoeba (https://tatoeba.org) publishes free exports under CC BY 2.0 FR.
Download these two files from https://tatoeba.org/en/downloads :
  - sentences_detailed.tsv   (or sentences.csv: id<TAB>lang<TAB>text)
  - links.csv                (sentence_id<TAB>translation_id)

Usage (run from the german-app folder):
  python tools/import_tatoeba.py sentences_detailed.tsv links.csv

Writes data/sentences.json: German sentences that contain one of the
vocabulary words, each with an English translation where Tatoeba has one.
Attribution is kept in each record (source id and licence).
"""
import csv
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOCAB = os.path.join(BASE, "data", "vocab.json")
VOCAB_EXTRA = os.path.join(BASE, "data", "vocab_extra.json")
OUT = os.path.join(BASE, "data", "sentences.json")
MAX_PER_WORD = 3


def load_words():
    words = []
    for path in (VOCAB, VOCAB_EXTRA):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                words += json.load(f)
    # Use the bare word (drop the article) for matching, e.g. "der Apfel" -> "Apfel".
    out = []
    for w in words:
        parts = w["de"].split()
        base = parts[-1] if parts[0] in ("der", "die", "das") else w["de"]
        out.append((base, w))
    return out


def main(sentences_path, links_path):
    words = load_words()
    german, english = {}, {}
    with open(sentences_path, encoding="utf-8") as f:
        for row in csv.reader(f, delimiter="\t"):
            if len(row) < 3:
                continue
            sid, lang, text = row[0], row[1], row[2]
            if lang == "deu":
                german[sid] = text
            elif lang == "eng":
                english[sid] = text

    translation = {}
    with open(links_path, encoding="utf-8") as f:
        for a, b in csv.reader(f, delimiter="\t"):
            if a in german and b in english:
                translation.setdefault(a, b)

    results, counts = [], {}
    for sid, text in german.items():
        for base, word in words:
            if counts.get(base, 0) >= MAX_PER_WORD:
                continue
            if re.search(r"\b" + re.escape(base) + r"\b", text):
                en_id = translation.get(sid)
                results.append({
                    "level": word["level"],
                    "word": word["de"],
                    "de": text,
                    "en": english.get(en_id, ""),
                    "source": f"Tatoeba #{sid}",
                    "licence": "CC BY 2.0 FR",
                })
                counts[base] = counts.get(base, 0) + 1
                break

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Wrote {len(results)} sentences to {OUT}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
