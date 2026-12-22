"""Draws 60 pictures with Polish text (chats, notes, invoices, tickets) and a query for each, to test the OCR part."""

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parents[1] / "testdata" / "screens"
rng = random.Random(7)
FONTS = ["segoeui.ttf", "arial.ttf", "calibri.ttf", "georgia.ttf", "consola.ttf"]
CASES = [  # (lines on the picture, what a person would type)
    (["Sieć: DomNet_5G", "Hasło do Wi-Fi: Zielony!Żółw42"], "hasło do wifi"),
    (["Faktura VAT nr 118/2026", "Usługi hydrauliczne", "Do zapłaty: 649,00 zł"], "faktura za hydraulika"),
    (["Przychodnia Zdrowie", "Wizyta u dentysty", "środa 14:30, gabinet 7"], "wizyta dentysta"),
    (["Szarlotka babci", "6 jabłek, cynamon, kostka masła", "piec 50 minut w 180 stopniach"], "przepis na szarlotkę"),
    (["PKP Intercity", "Wrocław Gł. - Gdańsk Gł.", "wagon 12, miejsce 45"], "bilet do Gdańska"),
    (["Politechnika", "Egzamin: Teoria sterowania", "sala 214, godz. 9:00"], "egzamin teoria sterowania"),
    (["Kod do paczkomatu", "Odbierz: 482 193", "Paczka czeka 48 godzin"], "kod do paczkomatu"),
    (["Gwarancja 24 miesiące", "Pralka Bosch Serie 6", "nr seryjny 99810-22"], "gwarancja na pralkę"),
    (["Umowa najmu mieszkania", "Czynsz: 1850 zł miesięcznie", "Kaucja: 3000 zł"], "umowa najmu"),
    (["Marek: będę o ósmej na lotnisku", "Ty: super, czekam przy wyjściu"], "Marek lotnisko"),
    (["Error 0x80070005", "Odmowa dostępu do rejestru", "Uruchom ponownie jako administrator"], "odmowa dostępu"),
    (["Rozkład jazdy: linia 15", "Dworzec 7:12 7:32 7:52", "Rynek 7:20 7:40 8:00"], "rozkład jazdy linia 15"),
    (["Trening A", "przysiad 5x5 80 kg", "wyciskanie 5x5 60 kg"], "trening przysiady"),
    (["Regulamin parkingu", "Opłata za godzinę 4 zł", "Zakaz postoju ciężarówek"], "regulamin parkingu"),
    (["Lista prezentów", "Mama: książka", "Tata: wiertarka", "Ola: puzzle"], "lista prezentów"),
]

OUT.mkdir(parents=True, exist_ok=True)
truth = []
for n in range(60):
    lines, query = CASES[n % len(CASES)]
    dark, size = rng.random() < 0.4, rng.choice([22, 28, 36])
    back, ink = ("#16181d", "#e8e8ea") if dark else (rng.choice(["#ffffff", "#f4efe2", "#e8f0fb"]), "#23252b")
    font = ImageFont.truetype(rng.choice(FONTS), size)
    im = Image.new("RGB", (rng.choice([720, 1080]), rng.choice([900, 1280])), back)
    draw, y = ImageDraw.Draw(im), rng.randint(60, 300)
    for line in lines:
        draw.text((50, y), line, font=font, fill=ink)
        y += int(size * 2.1)
    if n >= 30:  # as if photographed: tilted, soft, compressed
        im = im.rotate(rng.uniform(-4, 4), expand=True, fillcolor="#7a7468", resample=Image.Resampling.BICUBIC)
        im = im.filter(ImageFilter.GaussianBlur(0.8))
    name = f"obraz_{n:03}.jpg"
    im.save(OUT / name, quality=60 if n >= 30 else 88)
    truth.append({"file": name, "case": n % len(CASES), "query": query})
(OUT / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
