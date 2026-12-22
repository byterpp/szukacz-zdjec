"""Measures search quality on 3600 photos with human-written Polish captions and 60 pictures with Polish text.

Prepare once: make_screens.py, then index_testset.py. Takes about a minute.
"""

import json
import random
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from szukacz.db import Index  # noqa: E402
from szukacz.models import Siglip  # noqa: E402
from szukacz.search import SURE, text_scores  # noqa: E402

DATA = ROOT / "testdata"
index, siglip = Index(DATA / "index.sqlite"), Siglip(ROOT / "models" / "siglip2")
ids, matrix = index.vectors()
place = {int(p): n for n, p in enumerate(ids)}
by_name = {r["path"]: place[r["id"]] for r in index.rows("SELECT id, path FROM photos WHERE vector IS NOT NULL")}

captions = [json.loads(line) for line in open(DATA / "xm3600/captions/captions.jsonl", encoding="utf-8")]
sample = random.Random(1).sample(captions, 1200)
photo = [(r["pl"]["caption"][0], [by_name[r["image/key"] + ".jpg"]]) for r in sample]
truth = json.loads((DATA / "screens/truth.json").read_text(encoding="utf-8"))
screen = [(q, [by_name[t["file"]] for t in truth if t["query"] == q]) for q in dict.fromkeys(t["query"] for t in truth)]


def scores(queries):
    picture = np.stack([siglip.query(q) for q, _ in queries]) @ matrix.T
    text = np.zeros_like(picture)
    for n, (q, _) in enumerate(queries):
        for i, s in text_scores(index, q, len(ids)).items():
            text[n, place[i]] = s
    return picture, text


def report(name, queries, picture, text, weight):
    total = picture + weight * text
    found = {k: [] for k in (1, 5, 10, 20)}
    for row, (_, right) in zip(total, queries, strict=True):
        order = np.argsort(-row, kind="stable")
        for k in found:
            found[k].append(len(set(order[:k]) & set(right)) / min(k, len(right)))
    print(f"{name:8} weight {weight:4}: " + "  ".join(f"top{k} {np.mean(v):.1%}" for k, v in found.items()))


print(len(ids), "pictures")
p, t = scores(photo)
sp, st = scores(screen)
for w in (0, 0.05, 0.1, 0.15, 0.2, 0.3):
    report("photos", photo, p, t, w)
    report("screens", screen, sp, st, w)

right = np.array([p[n, r[0]] for n, (_, r) in enumerate(photo)])
print("similarity of the right photo, percentiles 5/10/25/50:", np.percentile(right, [5, 10, 25, 50]).round(3))
print("similarity of the best wrong photo, percentiles 50/90:",
      np.percentile(np.sort(p, axis=1)[:, -2], [50, 90]).round(3))

# Short everyday queries. A photo counts as right when one of its English captions mentions the thing.
WORDS = {
    "pies": "dogs?|pupp(y|ies)", "kot": "cats?|kittens?", "rower": "bicycles?|bikes?|cyclists?", "samochód": "cars?",
    "tort": "cakes?", "kawa": "coffee|cappuccino|latte", "pociąg": "trains?|locomotives?", "most": "bridges?",
    "koń": "horses?", "motocykl": "motorcycles?|motorbikes?", "łódka": "boats?", "samolot": "(air)?planes?|aircrafts?",
    "kwiaty": "flowers?", "ptak": "birds?", "zamek": "castles?", "kościół": "church(es)?|cathedrals?",
    "plaża": "beach(es)?", "śnieg": r"snow\w*", "wodospad": "waterfalls?", "gitara": "guitars?", "zegar": "clocks?",
    "autobus": "bus(es)?", "książka": "books?", "krowa": "cows?|cattle", "schody": "stairs|staircase|steps",
    "rzeka": "rivers?", "zupa": "soups?", "góry": "mountains?", "jezioro": "lakes?", "ryba": "fish(es)?",
    "grzyby": "mushrooms?", "but": "shoes?|boots?", "drzewo": "trees?", "las": "forests?|woods",
    "dziecko": "child(ren)?|kids?|bab(y|ies)|boys?|girls?|toddlers?",
}
hits, plain_hits, precision, recall = [], [], [], []
for word, english in WORDS.items():
    pattern = re.compile(rf"\b({english})\b", re.I)
    good = np.zeros(len(ids), bool)
    for r in captions:
        good[by_name[r["image/key"] + ".jpg"]] = any(pattern.search(c) for c in r["en"]["caption"])
    row, plain = matrix @ siglip.query(word), matrix @ siglip.text(word)
    best = min(10, good.sum())
    hits.append(good[np.argsort(-row)[:10]].sum() / best)
    plain_hits.append(good[np.argsort(-plain)[:10]].sum() / best)
    precision.append((good & (row >= SURE)).sum() / max(1, (row >= SURE).sum()))
    recall.append((good & (row >= SURE)).sum() / good.sum())
print(f"{len(WORDS)} short queries, right in the top 10: {np.mean(hits):.1%} (without the corrections: "
      f"{np.mean(plain_hits):.1%}). Above SURE: precision {np.mean(precision):.1%}, recall {np.mean(recall):.1%}")
print(f"above SURE={SURE}: {np.mean(right >= SURE):.1%} of right photos, {np.mean(p >= SURE):.2%} of all pairs")
