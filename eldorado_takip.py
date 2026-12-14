#!/usr/bin/env python3
"""
Eldorado - Anime Pixel Legends unit fiyat takibi -> Discord webhook

Kurulum:
    pip install requests beautifulsoup4

Çalıştırma:
    python eldorado_takip.py

Her unit için ilan listesinden başlığı eşleşen EN UCUZ ilanı bulur.
En ucuz fiyat değişince (veya hedef fiyatın altına inince) Discord'a yazar.
"""

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# ---------------- AYARLAR ----------------

# Discord: Sunucu Ayarları > Entegrasyonlar > Webhooklar > Yeni Webhook > URL'yi kopyala
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "BURAYA_WEBHOOK_URL_YAPISTIR")

KONTROL_ARALIGI_DK = 15

# Her unit için:
#   url      : Eldorado'da o unit'i aratıp/filtreleyip adres çubuğundan kopyaladığın link
#   icerir   : ilan başlığında bu kelimelerden EN AZ BİRİ geçmeli
#   haric    : bu kelimelerden biri geçen ilanlar atlanır (bundle, gear vb.)
#   hedef    : (opsiyonel) bu fiyatın ($) altına inerse ayrıca "HEDEF" uyarısı gönderir
URUNLER = [
    {
        "isim": "Final Moon Fang",
        "url": "https://www.eldorado.gg/anime-pixel-legends-shop/i/552?searchQuery=Fang",
        "icerir": ["fang"],
        "haric": ["bundle", "gear", "skin"],
        "hedef": None,
    },
    {
        "isim": "Number One Hero",
        "url": "https://www.eldorado.gg/anime-pixel-legends-shop/i/552?searchQuery=Number%20One",
        "icerir": ["number one"],
        "haric": ["bundle", "gear", "skin"],
        "hedef": None,
    },
    {
        "isim": "Crimson Lioness",
        "url": "https://www.eldorado.gg/anime-pixel-legends-shop/i/552?searchQuery=Crimson",
        "icerir": ["crimson"],
        "haric": ["bundle", "gear", "skin"],
        "hedef": None,
    },
]

# Cloudflare 403 verirse True yap (pip install playwright && playwright install chromium)
TARAYICI_MODU = False

DURUM_DOSYASI = Path(__file__).with_name("eldorado_durum.json")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

FIYAT_RE = re.compile(r"\$\s*([\d.,]+)\s*/\s*unit", re.I)

# True: "6X", "X6", "3x" gibi paket/çoklu ilanları atlar, sadece tek unit satanlara bakar
SADECE_TEK_UNIT = True
PAKET_RE = re.compile(r"(?<![a-z0-9])\d+\s*x(?![a-z])|(?<![a-z0-9])x\s*\d+(?![a-z0-9])", re.I)

# ---------------- SAYFA OKUMA ----------------

_TANI_YAPILDI = False


def tarayici_tani(url: str):
    """Ilanlar JS ile yuklendigi icin: sayfanin hangi JSON adreslerini cagirdigini loglar."""
    global _TANI_YAPILDI
    if _TANI_YAPILDI:
        return
    _TANI_YAPILDI = True
    import subprocess
    import sys

    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright"], check=False)
    subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=False)
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(user_agent=HEADERS["User-Agent"])

            def on(resp):
                ct = resp.headers.get("content-type", "")
                if "json" in ct:
                    print("[XHR]", resp.status, resp.request.method, resp.url[:300])
                    if "ffer" in resp.url:
                        try:
                            print("[XHR-GOVDE]", resp.text()[:700].replace("\n", " "))
                        except Exception as e:
                            print("[XHR-GOVDE] okunamadi", e)

            pg.on("response", on)
            pg.goto(url, wait_until="networkidle", timeout=60000)
            print("[SAYFA] tarayicida /oi/ link:", pg.content().count("/oi/"))
            for sel in ['input[placeholder*="Search for items"]', 'input[type="search"]', 'input[placeholder*="Search"]']:
                if pg.locator(sel).count():
                    print("[ARAMA] kutu bulundu:", sel)
                    pg.locator(sel).first.fill("Fang")
                    pg.keyboard.press("Enter")
                    pg.wait_for_timeout(6000)
                    print("[SAYFA] aramadan sonra /oi/ link:", pg.content().count("/oi/"))
                    break
            else:
                print("[ARAMA] kutu bulunamadi")
            b.close()
    except Exception as e:
        print("[TANI-HATA]", repr(e)[:400])




def sayfa_getir(url: str) -> str:
    if TARAYICI_MODU:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(user_agent=HEADERS["User-Agent"])
            pg.goto(url, wait_until="networkidle", timeout=60000)
            html = pg.content()
            b.close()
            return html
    r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    return r.text


def ilanlari_ayikla(html: str, taban_url: str) -> list[dict]:
    """Sayfadaki tüm ilanları {baslik, fiyat, link} olarak döndürür."""
    soup = BeautifulSoup(html, "html.parser")
    ilanlar = []
    for a in soup.select('a[href*="/oi/"]'):
        metin = a.get_text(" ", strip=True)
        m = FIYAT_RE.search(metin)
        if not m:
            continue
        try:
            fiyat = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        baslik = metin[: m.start()].strip()
        ilanlar.append({"baslik": baslik, "fiyat": fiyat, "link": urljoin(taban_url, a["href"])})
    return ilanlar


def en_ucuz(urun: dict) -> dict | None:
    html = sayfa_getir(urun["url"])
    tum = ilanlari_ayikla(html, urun["url"])
    print(f"[TANI] {urun['isim']}: html={len(html)} karakter, /oi/ link={html.count('/oi/')}, okunan ilan={len(tum)}")
    if not tum:
        print("[TANI] sayfa basi:", re.sub(r"\s+", " ", html[:300]))
    else:
        print("[TANI] ilk basliklar:", [i["baslik"][:40] for i in tum[:5]])
    uygun = []
    for il in tum:
        b = il["baslik"].lower()
        if not any(k.lower() in b for k in urun["icerir"]):
            continue
        if any(h.lower() in b for h in urun["haric"]):
            continue
        if SADECE_TEK_UNIT and PAKET_RE.search(il["baslik"]):
            continue
        uygun.append(il)
    return min(uygun, key=lambda x: x["fiyat"]) if uygun else None


# ---------------- DISCORD ----------------


def discord_embed(baslik, aciklama, renk, url=None, alanlar=None):
    e = {
        "title": baslik,
        "description": aciklama,
        "color": renk,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if url:
        e["url"] = url
    if alanlar:
        e["fields"] = alanlar
    r = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": [e]}, timeout=20)
    r.raise_for_status()


def degisim_bildir(urun, eski, il):
    yeni = il["fiyat"]
    fark = yeni - eski
    yuzde = fark / eski * 100 if eski else 0
    dustu = fark < 0
    discord_embed(
        ("📉 Fiyat düştü: " if dustu else "📈 Fiyat arttı: ") + urun["isim"],
        il["baslik"],
        0x2ECC71 if dustu else 0xE74C3C,
        url=il["link"],
        alanlar=[
            {"name": "Eski", "value": f"${eski:.2f}", "inline": True},
            {"name": "Yeni", "value": f"${yeni:.2f}", "inline": True},
            {"name": "Değişim", "value": f"{fark:+.2f}$ ({yuzde:+.1f}%)", "inline": True},
        ],
    )


# ---------------- ANA DÖNGÜ ----------------


def durum_yukle() -> dict:
    if DURUM_DOSYASI.exists():
        return json.loads(DURUM_DOSYASI.read_text(encoding="utf-8"))
    return {}


def kontrol(durum: dict):
    for urun in URUNLER:
        try:
            il = en_ucuz(urun)
        except requests.RequestException as e:
            print(f"[HATA] {urun['isim']}: {e}  (403 ise TARAYICI_MODU=True dene)")
            continue

        if il is None:
            if os.environ.get("GITHUB_ACTIONS"):
                tarayici_tani(urun["url"])
            print(f"[UYARI] {urun['isim']}: eşleşen ilan yok (url / icerir / haric ayarını kontrol et)")
            continue

        anahtar = urun["isim"]
        eski = durum.get(anahtar)
        print(f"[{datetime.now():%H:%M:%S}] {anahtar}: ${il['fiyat']:.2f} (önceki: {eski}) - {il['baslik']}")

        try:
            if eski is None:
                discord_embed(
                    f"🔔 Takip başladı: {anahtar}",
                    il["baslik"],
                    0x3498DB,
                    url=il["link"],
                    alanlar=[{"name": "En ucuz", "value": f"${il['fiyat']:.2f}", "inline": True}],
                )
            elif il["fiyat"] != eski:
                degisim_bildir(urun, eski, il)

            hedef = urun.get("hedef")
            if hedef and il["fiyat"] <= hedef and (eski is None or eski > hedef):
                discord_embed(
                    f"🎯 HEDEF FİYAT: {anahtar}",
                    f"{il['baslik']}\n${il['fiyat']:.2f} (hedef: ${hedef:.2f})",
                    0xF1C40F,
                    url=il["link"],
                )
        except requests.RequestException as e:
            print(f"[HATA] Discord gönderilemedi: {e}")
            continue

        durum[anahtar] = il["fiyat"]
        DURUM_DOSYASI.write_text(json.dumps(durum, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    if "BURAYA" in DISCORD_WEBHOOK_URL:
        raise SystemExit("Önce DISCORD_WEBHOOK_URL ayarını doldur.")
    durum = durum_yukle()
    if os.environ.get("GITHUB_ACTIONS"):
        kontrol(durum)  # bulutta tek sefer çalışır, zamanlamayı GitHub yapar
        return
    print("Eldorado takibi başladı. Durdurmak için Ctrl+C.")
    while True:
        kontrol(durum)
        time.sleep(KONTROL_ARALIGI_DK * 60)


if __name__ == "__main__":
    main()
