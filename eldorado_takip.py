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
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# ---------------- AYARLAR ----------------

# Discord: Sunucu Ayarları > Entegrasyonlar > Webhooklar > Yeni Webhook > URL'yi kopyala
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "BURAYA_WEBHOOK_URL_YAPISTIR")

RAPOR_WEBHOOK = os.environ.get("DISCORD_WEBHOOK_RAPOR", "").strip()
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

# Eldorado TL fiyatini piyasa kurundan ~%3 pahali gosteriyor (6.66 yerine 6.86)
KUR_CARPAN = float(os.environ.get("KUR_CARPAN", "1.03"))
KUR = None  # 1 USD = ? TRY (her calistirmada canli cekilir)


def kur_al():
    global KUR
    for url, yol in (
        ("https://open.er-api.com/v6/latest/USD", lambda d: d["rates"]["TRY"]),
        ("https://api.frankfurter.app/latest?from=USD&to=TRY", lambda d: d["rates"]["TRY"]),
    ):
        try:
            KUR = float(yol(requests.get(url, timeout=15).json())) * KUR_CARPAN
            print(f"[KUR] 1 USD = {KUR:.2f} TL (carpan {KUR_CARPAN})")
            return
        except Exception as e:
            print("[KUR] alinamadi:", repr(e)[:120])
    KUR = None


def tl(usd: float) -> str:
    return f"{usd * KUR:,.2f} TL (${usd:.2f})" if KUR else f"${usd:.2f}"


def tl_fark(fark: float) -> str:
    return f"{fark * KUR:+,.2f} TL" if KUR else f"{fark:+.2f}$"




def embed_yap(baslik, aciklama, renk, url=None, alanlar=None):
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
    return e


def webhook_gonder(webhook, embed, icerik=None, mesaj_id=None):
    """Mesaj_id varsa o mesaji gunceller, yoksa yeni mesaj atar. Mesaj id'sini dondurur."""
    govde = {"embeds": [embed]}
    if icerik:
        govde["content"] = icerik
        govde["allowed_mentions"] = {"parse": ["users", "everyone"]}
    if mesaj_id:
        r = requests.patch(f"{webhook}/messages/{mesaj_id}", json=govde, timeout=20)
        print(f"[DISCORD] mesaj {mesaj_id} guncelleme -> HTTP {r.status_code}")
        if r.status_code != 404:
            r.raise_for_status()
            return mesaj_id
    r = requests.post(webhook, params={"wait": "true"}, json=govde, timeout=20)
    print(f"[DISCORD] yeni mesaj -> HTTP {r.status_code}")
    r.raise_for_status()
    try:
        return r.json().get("id")
    except ValueError:
        return None


def discord_embed(baslik, aciklama, renk, url=None, alanlar=None, icerik=None, webhook=None, mesaj_id=None):
    return webhook_gonder(webhook or DISCORD_WEBHOOK_URL, embed_yap(baslik, aciklama, renk, url, alanlar), icerik, mesaj_id)


def baslik_renk(fark):
    if round(fark, 4) < 0:
        return "📉 Fiyat düştü: ", 0x2ECC71
    if round(fark, 4) > 0:
        return "📈 Fiyat arttı: ", 0xE74C3C
    return "➖ Fiyat aynı: ", 0x95A5A6


# ---------------- ANA DÖNGÜ ----------------


def durum_yukle() -> dict:
    if DURUM_DOSYASI.exists():
        return json.loads(DURUM_DOSYASI.read_text(encoding="utf-8"))
    return {}


def simdi():
    return datetime.now(ZoneInfo("Europe/Istanbul"))


def slot_adi():
    n = simdi()
    return n.strftime("%Y-%m-%d %H:") + ("00" if n.minute < 30 else "30")


CANLI = int(os.environ.get("CANLI_DK", "0") or 0) > 0


def repo_kaydet(mesaj="durum"):
    """Bulutta (GitHub Actions) durum dosyasini hemen repoya yazar; mesaj id'leri kaybolmasin."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    try:
        k = ["git", "-c", "user.name=bot", "-c", "user.email=bot@users.noreply.github.com"]
        subprocess.run(["git", "add", str(DURUM_DOSYASI)], check=False, timeout=30)
        if subprocess.run(["git", "diff", "--cached", "--quiet"], timeout=30).returncode == 0:
            return
        subprocess.run(k + ["commit", "-q", "-m", mesaj], check=False, timeout=30)
        for _ in range(4):
            r1 = subprocess.run(k + ["pull", "-q", "--rebase", "-X", "theirs", "origin", "main"], timeout=60)
            if r1.returncode == 0 and subprocess.run(["git", "push", "-q"], timeout=60).returncode == 0:
                return
            time.sleep(3)
    except Exception as e:
        print("[UYARI] repo_kaydet:", repr(e)[:120])


def kontrol(durum: dict):
    kur_al()
    for k in ("_mesaj", "_onceki", "_degisim", "_degisim_ts", "_baz", "_baz_slot", "_rapor_fiyat", "_rapor_slot"):
        durum.setdefault(k, {})
    slot = slot_adi()
    if not CANLI and durum["_mesaj"]:
        for mid in list(durum["_mesaj"].values()):
            try:
                requests.delete(f"{DISCORD_WEBHOOK_URL}/messages/{mid}", timeout=20)
            except requests.RequestException:
                pass
        durum["_mesaj"] = {}
    if os.environ.get("MESAJLARI_YENILE") == "1" and not durum.get("_yenilendi_bu_calisma"):
        for mid in list(durum["_mesaj"].values()):
            try:
                requests.delete(f"{DISCORD_WEBHOOK_URL}/messages/{mid}", timeout=20)
            except requests.RequestException:
                pass
        durum["_mesaj"] = {}
        durum["_yenilendi_bu_calisma"] = True
    for urun in URUNLER:
        try:
            il = en_ucuz(urun)
        except requests.RequestException as e:
            print(f"[HATA] {urun['isim']}: {e}")
            continue
        if il is None:
            print(f"[UYARI] {urun['isim']}: eşleşen ilan yok")
            continue

        a = urun["isim"]
        eski = durum.get(a)
        yeni = il["fiyat"]
        print(f"[{simdi():%H:%M:%S}] {a}: ${yeni:.2f} (önceki: {eski}) - {il['baslik']}")
        degisti = eski is not None and round(yeni - eski, 4) != 0
        if degisti:
            durum["_onceki"][a] = eski
            durum["_degisim"][a] = simdi().strftime("%H:%M")
            durum["_degisim_ts"][a] = time.time()
            durum[a] = yeni
            DURUM_DOSYASI.write_text(json.dumps(durum, ensure_ascii=False, indent=2), encoding="utf-8")
            repo_kaydet("fiyat degisti")
        onceki = durum["_onceki"].get(a)
        if durum["_baz_slot"].get(a) != slot:
            durum["_baz"][a] = eski if eski is not None else yeni
            durum["_baz_slot"][a] = slot

        try:
            # 1) Canli kanal: renk, en son fiyat degisimine gore (artti=kirmizi, dustu=yesil, hic degismediyse gri)
            if onceki is None:
                baslik, renk = "➖ Güncel: ", 0x95A5A6
                alanlar = [{"name": "Güncel fiyat", "value": tl(yeni), "inline": True}]
            else:
                fark = yeni - onceki
                baslik, renk = baslik_renk(fark)
                yuzde = fark / onceki * 100 if onceki else 0
                alanlar = [
                    {"name": "Önceki", "value": tl(onceki), "inline": True},
                    {"name": "Güncel", "value": tl(yeni), "inline": True},
                    {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
                ]
            if CANLI:
                alanlar.append({"name": "Son değişim", "value": durum["_degisim"].get(a, "-"), "inline": True})
                alanlar.append({"name": "Son kontrol", "value": simdi().strftime("%H:%M"), "inline": True})
                once_id = durum["_mesaj"].get(a)
                durum["_mesaj"][a] = discord_embed(
                    baslik + a, il["baslik"], renk, url=il["link"], alanlar=alanlar,
                    mesaj_id=once_id,
                )
                if durum["_mesaj"][a] != once_id:
                    # yeni mesaj acildi: id'yi hemen kaydet ki sonraki calismalar yeni mesaj atmasin
                    DURUM_DOSYASI.write_text(json.dumps(durum, ensure_ascii=False, indent=2), encoding="utf-8")
                    repo_kaydet("canli mesaj id")

            # 2) Hedef uyarisi (yeni mesaj + etiket, telefona bildirim duser)
            hedef_tl = urun.get("hedef_tl")
            if hedef_tl and yeni * KUR <= hedef_tl and (degisti or eski is None):
                kid = os.environ.get("DISCORD_KULLANICI_ID", "").strip()
                etiket = f"<@{kid}>" if kid else "@everyone"
                discord_embed(
                    f"🎯 HEDEF FİYAT: {a}",
                    f"{il['baslik']}\nŞu an {tl(yeni)} (hedef: {hedef_tl:.2f} TL ve altı)",
                    0xF1C40F, url=il["link"],
                    icerik=f"{etiket} 🎯 {a} hedefe düştü! Linke bas, satın al.",
                )

            # 3) Rapor: normal modda her kontrolde (eskisi gibi) yeni mesaj, canli modda :00/:30'da rapor kanalina
            if not CANLI:
                if eski is None:
                    discord_embed(f"🔔 Takip başladı: {a}", il["baslik"], 0x3498DB, url=il["link"],
                                  alanlar=[{"name": "En ucuz", "value": tl(yeni), "inline": True}],
                                  webhook=RAPOR_WEBHOOK or None)
                else:
                    fark = yeni - eski
                    baslik, renk = baslik_renk(fark)
                    yuzde = fark / eski * 100 if eski else 0
                    discord_embed(
                        baslik + a, il["baslik"], renk, url=il["link"],
                        alanlar=[
                            {"name": "Eski", "value": tl(eski), "inline": True},
                            {"name": "Yeni", "value": tl(yeni), "inline": True},
                            {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
                        ],
                        webhook=RAPOR_WEBHOOK or None,
                    )
            elif RAPOR_WEBHOOK and durum["_rapor_slot"].get(a) != slot:
                rf = durum["_rapor_fiyat"].get(a)
                saat = slot[-5:]
                if rf is None:
                    discord_embed(f"🔔 Takip başladı: {a}", il["baslik"], 0x3498DB, url=il["link"],
                                  alanlar=[{"name": "En ucuz", "value": tl(yeni), "inline": True}],
                                  webhook=RAPOR_WEBHOOK)
                else:
                    fark = yeni - rf
                    baslik, renk = baslik_renk(fark)
                    yuzde = fark / rf * 100 if rf else 0
                    discord_embed(
                        f"{baslik}{a} ({saat})", il["baslik"], renk, url=il["link"],
                        alanlar=[
                            {"name": "Eski", "value": tl(rf), "inline": True},
                            {"name": "Yeni", "value": tl(yeni), "inline": True},
                            {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
                        ],
                        webhook=RAPOR_WEBHOOK,
                    )
                durum["_rapor_slot"][a] = slot
                durum["_rapor_fiyat"][a] = yeni
        except requests.RequestException as e:
            print(f"[HATA] Discord gönderilemedi: {e}")
            continue

        durum[a] = yeni
        DURUM_DOSYASI.write_text(json.dumps(durum, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    if "BURAYA" in DISCORD_WEBHOOK_URL:
        raise SystemExit("Önce DISCORD_WEBHOOK_URL ayarını doldur.")
    durum = durum_yukle()
    durum.pop("_yenilendi_bu_calisma", None)
    if os.environ.get("GITHUB_ACTIONS"):
        canli_dk = int(os.environ.get("CANLI_DK", "0") or 0)
        if canli_dk > 0:
            # canli mod: sure boyunca sik kontrol, sadece degisince mesaj
            bitis = time.time() + canli_dk * 60
            aralik = int(os.environ.get("KONTROL_SN", "120") or 120)
            while True:
                kontrol(durum)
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
