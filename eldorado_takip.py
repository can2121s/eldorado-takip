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

KONTROL_ARALIGI_DK = 30

# Her unit için:
#   url      : Eldorado'da o unit'i aratıp/filtreleyip adres çubuğundan kopyaladığın link
#   icerir   : ilan başlığında bu kelimelerden EN AZ BİRİ geçmeli
#   haric    : bu kelimelerden biri geçen ilanlar atlanır (bundle, gear vb.)
#   hedef    : (opsiyonel) bu fiyatın ($) altına inerse ayrıca "HEDEF" uyarısı gönderir
URUNLER = [
    {
        "isim": "Final Moon Fang",
        "yesil_tl": 3.0,    # fiyat bu TL'ye veya altina inerse yesil
        "kirmizi_tl": 5.0,  # fiyat bu TL'ye veya ustune cikarsa kirmizi
        "arama": "Fang",
        "icerir": ["fang"],
        "haric": ["bundle", "gear", "skin"],
        "hedef": None,
        "hedef_tl": 3.0,
    },
    {
        "isim": "Number One Hero",
        "yesil_tl": 3.0,
        "kirmizi_tl": 5.0,
        "arama": "Number One",
        "icerir": ["number one"],
        "haric": ["bundle", "gear", "skin"],
        "hedef": None,
        "hedef_tl": 3.0,
    },
    {
        "isim": "Crimson Lioness",
        "yesil_tl": 3.0,
        "kirmizi_tl": 5.0,
        "arama": "Crimson",
        "icerir": ["crimson"],
        "haric": ["bundle", "gear", "skin"],
        "hedef": None,
        "hedef_tl": 3.0,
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
    "Accept": "application/json",
}

FIYAT_RE = re.compile(r"\$\s*([\d.,]+)\s*/\s*unit", re.I)

# True: "6X", "X6", "3x" gibi paket/çoklu ilanları atlar, sadece tek unit satanlara bakar
SADECE_TEK_UNIT = True
PAKET_RE = re.compile(r"(?<![a-z0-9])\d+\s*x(?![a-z])|(?<![a-z0-9])x\s*\d+(?![a-z0-9])", re.I)

# ---------------- ELDORADO API ----------------

API = "https://www.eldorado.gg/api/v1/item-management/offers"
ILAN_LINK = "https://www.eldorado.gg/anime-pixel-legends-shop/oi/{}"
MAX_SAYFA = 12
_TANI_YAPILDI = False


def _sayi(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def fiyat_bul(offer: dict):
    """Birim fiyati bulur. Once bilinen anahtarlar, sonra 'price' iceren her anahtar."""
    for anahtar in ("pricePerUnit", "pricePerUnitInUSD", "pricePerUnitInUsd", "price"):
        v = offer.get(anahtar)
        if _sayi(v) is not None:
            return _sayi(v)
        if isinstance(v, dict):
            for kk in ("amount", "value"):
                if _sayi(v.get(kk)) is not None:
                    return _sayi(v[kk])
    for k, v in offer.items():
        if "price" in k.lower():
            if _sayi(v) is not None:
                return _sayi(v)
            if isinstance(v, dict):
                for kk in ("amount", "value"):
                    if _sayi(v.get(kk)) is not None:
                        return _sayi(v[kk])
    return None


def ilanlari_getir(arama: str) -> list[dict]:
    ilanlar = []
    toplam = MAX_SAYFA
    sayfa = 1
    while sayfa <= min(toplam, MAX_SAYFA):
        r = requests.get(
            API,
            params={
                "gameId": 552,
                "category": "CustomItem",
                "searchQuery": arama,
                "pageIndex": sayfa,
                "pageSize": 24,
                "includeDeliveryMedians": "true",
            },
            headers=HEADERS,
            timeout=25,
        )
        r.raise_for_status()
        veri = r.json()
        toplam = veri.get("totalPages", 1)
        for res in veri.get("results", []):
            o = res.get("offer", res)
            global _TANI_YAPILDI
            if not _TANI_YAPILDI:
                _TANI_YAPILDI = True
                print("[TANI] offer anahtarlari:", sorted(o.keys()))
                print("[TANI] fiyat adaylari:", {k: o[k] for k in o if "price" in k.lower()})
            fiyat = fiyat_bul(o)
            oid = o.get("id") or res.get("id")
            if fiyat is None or not oid:
                continue
            ilanlar.append({"baslik": o.get("offerTitle", ""), "fiyat": fiyat, "link": ILAN_LINK.format(oid)})
        sayfa += 1
    return ilanlar


def en_ucuz(urun: dict) -> dict | None:
    tum = ilanlari_getir(urun["arama"])
    print(f"[TANI] {urun['isim']}: API'den {len(tum)} ilan okundu")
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
    uygun.sort(key=lambda x: x["fiyat"])
    print(f"[TANI] {urun['isim']}: {len(uygun)} uygun ilan, en ucuz 3:", [(i['baslik'][:30], i['fiyat']) for i in uygun[:3]])
    return uygun[0] if uygun else None


# ---------------- DISCORD ----------------

KUR = None  # 1 USD = ? TRY (her calistirmada canli cekilir)


def kur_al():
    global KUR
    for url, yol in (
        ("https://open.er-api.com/v6/latest/USD", lambda d: d["rates"]["TRY"]),
        ("https://api.frankfurter.app/latest?from=USD&to=TRY", lambda d: d["rates"]["TRY"]),
    ):
        try:
            KUR = float(yol(requests.get(url, timeout=15).json()))
            print(f"[KUR] 1 USD = {KUR:.2f} TL")
            return
        except Exception as e:
            print("[KUR] alinamadi:", repr(e)[:120])
    KUR = None


def tl(usd: float) -> str:
    return f"{usd * KUR:,.2f} TL (${usd:.2f})" if KUR else f"${usd:.2f}"


def tl_fark(fark: float) -> str:
    return f"{fark * KUR:+,.2f} TL" if KUR else f"{fark:+.2f}$"




def discord_embed(baslik, aciklama, renk, url=None, alanlar=None, icerik=None):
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
    govde = {"embeds": [e]}
    if icerik:
        govde["content"] = icerik
        govde["allowed_mentions"] = {"parse": ["users", "everyone"]}
    r = requests.post(DISCORD_WEBHOOK_URL, json=govde, timeout=20)
    r.raise_for_status()


def degisim_bildir(urun, eski, il):
    yeni = il["fiyat"]
    fark = yeni - eski
    yuzde = fark / eski * 100 if eski else 0
    dustu = fark < 0
    if round(fark, 4) < 0:
        baslik, renk = "📉 Fiyat düştü: ", 0x2ECC71
    elif round(fark, 4) > 0:
        baslik, renk = "📈 Fiyat arttı: ", 0xE74C3C
    else:
        baslik, renk = "➖ Fiyat aynı: ", 0x95A5A6
    discord_embed(
        baslik + urun["isim"],
        il["baslik"],
        renk,
        url=il["link"],
        alanlar=[
            {"name": "Eski", "value": tl(eski), "inline": True},
            {"name": "Yeni", "value": tl(yeni), "inline": True},
            {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
        ],
    )


# ---------------- ANA DÖNGÜ ----------------


def durum_yukle() -> dict:
    if DURUM_DOSYASI.exists():
        return json.loads(DURUM_DOSYASI.read_text(encoding="utf-8"))
    return {}


def kontrol(durum: dict, sadece_degisim: bool = False):
    kur_al()
    for urun in URUNLER:
        try:
            il = en_ucuz(urun)
        except requests.RequestException as e:
            print(f"[HATA] {urun['isim']}: {e}  (403 ise TARAYICI_MODU=True dene)")
            continue

        if il is None:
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
                    alanlar=[{"name": "En ucuz", "value": tl(il["fiyat"]), "inline": True}],
                )
            else:
                degisti = round(il["fiyat"] - eski, 4) != 0
                if degisti or not sadece_degisim:
                    degisim_bildir(urun, eski, il)  # renk degisime gore

            hedef_tl = urun.get("hedef_tl")
            fiyat_tl = il["fiyat"] * KUR
            if hedef_tl and fiyat_tl <= hedef_tl and (not sadece_degisim or eski is None or round(il["fiyat"] - eski, 4) != 0):
                kid = os.environ.get("DISCORD_KULLANICI_ID", "").strip()
                etiket = f"<@{kid}>" if kid else "@everyone"
                discord_embed(
                    f"🎯 HEDEF FİYAT: {anahtar}",
                    f"{il['baslik']}\nŞu an {tl(il['fiyat'])} (hedef: {hedef_tl:.2f} TL ve altı)",
                    0xF1C40F,
                    url=il["link"],
                    icerik=f"{etiket} 🎯 {anahtar} hedefe düştü! Linke bas, satın al.",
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
        canli_dk = int(os.environ.get("CANLI_DK", "0") or 0)
        if canli_dk > 0:
            # canli mod: sure boyunca sik kontrol, sadece degisince mesaj
            bitis = time.time() + canli_dk * 60
            aralik = int(os.environ.get("KONTROL_SN", "120") or 120)
            while True:
                kontrol(durum, sadece_degisim=True)
                if time.time() + aralik >= bitis:
                    break
                time.sleep(aralik)
        else:
            kontrol(durum)
        return
    print("Eldorado takibi başladı. Durdurmak için Ctrl+C.")
    while True:
        kontrol(durum)
        time.sleep(KONTROL_ARALIGI_DK * 60)


if __name__ == "__main__":
    main()
