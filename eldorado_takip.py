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
PAKET_RE = re.compile(r"(?<![a-z0-9])(?:[2-9]|\d{2,})\s*x(?![a-z])|(?<![a-z0-9])x\s*(?:[2-9]|\d{2,})(?![a-z0-9])", re.I)  # 2x ve ustu paket; 1x tek unit sayilir

# ---------------- ELDORADO API ----------------

API = "https://www.eldorado.gg/api/v1/item-management/offers"
ILAN_LINK = "https://www.eldorado.gg/anime-pixel-legends-shop/oi/{}"
MAX_SAYFA = 25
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


def _api_sayfa(arama: str, sayfa: int) -> dict:
    """Eldorado API'den bir sayfa; gecici hatalarda 3 kez dener."""
    son_hata = None
    for deneme in range(3):
        try:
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
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            son_hata = e
            time.sleep(3 * (deneme + 1))
    raise requests.RequestException(f"Eldorado API cevap vermedi: {son_hata!r}")


def ilanlari_getir(arama: str) -> list[dict]:
    ilanlar = []
    toplam = MAX_SAYFA
    sayfa = 1
    while sayfa <= min(toplam, MAX_SAYFA):
        veri = _api_sayfa(arama, sayfa)
        toplam = veri.get("totalPages", 1) or 1
        for res in veri.get("results", []):
            o = res.get("offer", res)
            fiyat = fiyat_bul(o)
            oid = o.get("id") or res.get("id")
            if fiyat is None or not oid:
                continue
            satici = (res.get("user") or {}).get("username", "")
            ilanlar.append({"baslik": o.get("offerTitle", ""), "fiyat": fiyat,
                            "link": ILAN_LINK.format(oid), "satici": satici})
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
KUR = None  # 1 USD = ? TRY
_KUR_ZAMANI = 0.0


def kur_al():
    """Kuru 30 dakikada bir yeniler; alinamazsa son bilinen kur kalir."""
    global KUR, _KUR_ZAMANI
    if KUR and time.time() - _KUR_ZAMANI < 1800:
        return
    for url, yol in (
        ("https://open.er-api.com/v6/latest/USD", lambda d: d["rates"]["TRY"]),
        ("https://api.frankfurter.app/latest?from=USD&to=TRY", lambda d: d["rates"]["TRY"]),
    ):
        try:
            KUR = float(yol(requests.get(url, timeout=15).json())) * KUR_CARPAN
            _KUR_ZAMANI = time.time()
            print(f"[KUR] 1 USD = {KUR:.2f} TL (carpan {KUR_CARPAN})")
            return
        except Exception as e:
            print("[KUR] alinamadi:", repr(e)[:120])


def tl(usd: float) -> str:
    return f"{usd * KUR:,.2f} TL (${usd:.2f})" if KUR else f"${usd:.2f}"


def tl_fark(fark: float) -> str:
    return f"{fark * KUR:+,.2f} TL" if KUR else f"{fark:+.2f}$"


def embed_yap(baslik, aciklama, renk, url=None, alanlar=None, altbilgi=None):
    e = {
        "title": baslik[:256],
        "description": (aciklama or "")[:4000],
        "color": renk,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if url:
        e["url"] = url
    if alanlar:
        e["fields"] = alanlar
    if altbilgi:
        e["footer"] = {"text": altbilgi}
    return e


def _istek(yontem, url, **kw):
    """Discord istegi. Hiz siniri (429) veya sunucu hatasinda bekleyip tekrar dener."""
    r = None
    for _ in range(5):
        try:
            r = requests.request(yontem, url, timeout=20, **kw)
        except requests.RequestException:
            time.sleep(3)
            continue
        if r.status_code == 429:
            try:
                bekle = float(r.json().get("retry_after", 2))
            except ValueError:
                bekle = 2
            time.sleep(min(bekle, 30) + 0.5)
            continue
        if r.status_code >= 500:
            time.sleep(3)
            continue
        return r
    if r is None:
        raise requests.RequestException("Discord'a ulasilamadi")
    return r


def webhook_gonder(webhook, embed, icerik=None, mesaj_id=None):
    """mesaj_id varsa o mesaji gunceller (mesaj silinmisse yenisini atar). Mesaj id'sini dondurur."""
    govde = {"embeds": [embed]}
    if icerik:
        govde["content"] = icerik
        govde["allowed_mentions"] = {"parse": ["users", "everyone"]}
    if mesaj_id:
        r = _istek("PATCH", f"{webhook}/messages/{mesaj_id}", json=govde)
        print(f"[DISCORD] mesaj {mesaj_id} guncelleme -> HTTP {r.status_code}")
        if r.status_code != 404:
            r.raise_for_status()
            return mesaj_id
    r = _istek("POST", webhook, params={"wait": "true"}, json=govde)
    print(f"[DISCORD] yeni mesaj -> HTTP {r.status_code}")
    r.raise_for_status()
    try:
        return r.json().get("id")
    except ValueError:
        return None


def discord_embed(baslik, aciklama, renk, url=None, alanlar=None, icerik=None,
                  webhook=None, mesaj_id=None, altbilgi=None):
    return webhook_gonder(webhook or DISCORD_WEBHOOK_URL,
                          embed_yap(baslik, aciklama, renk, url, alanlar, altbilgi), icerik, mesaj_id)


def baslik_renk(fark):
    if round(fark, 4) < 0:
        return "📉 Fiyat düştü: ", 0x2ECC71
    if round(fark, 4) > 0:
        return "📈 Fiyat arttı: ", 0xE74C3C
    return "➖ Fiyat aynı: ", 0x95A5A6


def webhook_bilgi():
    """Hangi webhook hangi kanala yaziyor; tani icin (token yazdirilmaz)."""
    for ad, url in (("ana", DISCORD_WEBHOOK_URL), ("gecmis", RAPOR_WEBHOOK)):
        if not url:
            print(f"[WEBHOOK] {ad}: ayarli degil")
            continue
        try:
            d = requests.get(url, timeout=15).json()
            print(f"[WEBHOOK] {ad}: webhook {d.get('id')} -> kanal {d.get('channel_id')} ({d.get('name')})")
        except Exception as e:
            print(f"[WEBHOOK] {ad}: okunamadi {e!r}"[:150])
    if RAPOR_WEBHOOK and RAPOR_WEBHOOK == DISCORD_WEBHOOK_URL:
        print("[UYARI] ana ve gecmis webhook ayni kanal!")


# ---------------- DURUM ----------------


def durum_yukle() -> dict:
    try:
        if DURUM_DOSYASI.exists():
            return json.loads(DURUM_DOSYASI.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        print("[UYARI] durum dosyasi okunamadi:", e)
    return {}


def durum_yaz(durum: dict):
    DURUM_DOSYASI.write_text(json.dumps(durum, ensure_ascii=False, indent=2), encoding="utf-8")


def simdi():
    return datetime.now(ZoneInfo("Europe/Istanbul"))


def saat_goster(s):
    """'2026-12-15 01:40' -> bugunse '01:40', dunse 'dün 01:40', daha eskiyse '13.12 01:40'."""
    if not s or len(s) < 16:
        return s or "-"
    try:
        t = datetime.strptime(s, "%Y-%m-%d %H:%M").date()
    except ValueError:
        return s
    bugun = simdi().date()
    if t == bugun:
        return s[11:]
    if (bugun - t).days == 1:
        return "dün " + s[11:]
    return t.strftime("%d.%m ") + s[11:]


CANLI = int(os.environ.get("CANLI_DK", "0") or 0) > 0
CANLI_ALTBILGI = "🟢 Canlı · her 2 dakikada güncellenir"

# Daha once acilip yetim kalan canli mesajlar (ilk calismada silinir)
ESKI_MESAJLAR = [
    "1582117040561455290", "1582117051013800167", "1582117059284836433",
    "1582133252205051915", "1582133260845195497", "1582133268231233731",
    "1582156140287099042", "1582156151422853181", "1582156162579566816",
]


def repo_kaydet(mesaj="durum"):
    """Bulutta durum dosyasini hemen repoya yazar; mesaj id'leri ve degisimler kaybolmasin."""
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


_TEMIZLIK_YAPILDI = False


def mesaj_sil(mid) -> bool:
    """Mesaji hangi webhook attiysa onunla siler (ana veya gecmis). Silindiyse True."""
    for wh in dict.fromkeys(u for u in (DISCORD_WEBHOOK_URL, RAPOR_WEBHOOK) if u):
        try:
            r = _istek("DELETE", f"{wh}/messages/{mid}")
        except requests.RequestException:
            continue
        if r.status_code == 204:
            return True
    return False


def eski_mesajlari_sil(durum: dict):
    """Calisma basinda bir kez: guncellenmeyen (yetim) canli mesajlari kanallardan siler."""
    global _TEMIZLIK_YAPILDI
    if _TEMIZLIK_YAPILDI:
        return
    _TEMIZLIK_YAPILDI = True
    if not CANLI or os.environ.get("MESAJLARI_YENILE") == "1":
        durum["_mesaj"] = {}  # hepsini sil, gerekirse yeniden acilir
    aktif = set(durum["_mesaj"].values())
    tum = list(dict.fromkeys(durum.get("_tum_mesajlar", []) + ESKI_MESAJLAR + list(aktif)))
    for mid in tum:
        if mid and mid not in aktif:
            print(f"[TEMIZLIK] eski mesaj {mid}: {'silindi' if mesaj_sil(mid) else 'zaten yok'}")
    durum["_tum_mesajlar"] = [m for m in tum if m in aktif]
    durum.pop("_silinen", None)


def unit_kontrol(durum: dict, urun: dict):
    il = en_ucuz(urun)
    if il is None:
        print(f"[UYARI] {urun['isim']}: eşleşen ilan yok")
        return

    a = urun["isim"]
    eski = durum.get(a)
    yeni = il["fiyat"]
    print(f"[{simdi():%H:%M:%S}] {a}: ${yeni:.2f} (önceki: {eski}) - {il['baslik']} / {il.get('satici', '')}")
    degisti = eski is not None and round(yeni - eski, 4) != 0
    if degisti:
        durum["_onceki"][a] = eski
        durum["_degisim"][a] = simdi().strftime("%Y-%m-%d %H:%M")
    aciklama = il["baslik"] + (f"\nSatıcı: {il['satici']}" if il.get("satici") else "")

    # 1) Canli kanal: her unit icin TEK mesaj, 2 dakikada bir yerinde guncellenir.
    #    Renk en son fiyat degisimine gore: artti=kirmizi, dustu=yesil, hic degismediyse gri.
    if CANLI:
        onceki = durum["_onceki"].get(a)
        if onceki is None:
            baslik, renk = "➖ Fiyat aynı: ", 0x95A5A6
            alanlar = [{"name": "Güncel", "value": tl(yeni), "inline": True}]
        else:
            fark = yeni - onceki
            baslik, renk = baslik_renk(fark)
            yuzde = fark / onceki * 100 if onceki else 0
            alanlar = [
                {"name": "Önceki", "value": tl(onceki), "inline": True},
                {"name": "Güncel", "value": tl(yeni), "inline": True},
                {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
            ]
        alanlar.append({"name": "Son değişim", "value": saat_goster(durum["_degisim"].get(a)), "inline": True})
        alanlar.append({"name": "Son kontrol", "value": simdi().strftime("%H:%M"), "inline": True})
        once_id = durum["_mesaj"].get(a)
        mid = discord_embed(baslik + a, aciklama, renk, url=il["link"], alanlar=alanlar,
                            mesaj_id=once_id, altbilgi=CANLI_ALTBILGI)
        if mid and mid != once_id:
            durum["_mesaj"][a] = mid
            tum = durum.setdefault("_tum_mesajlar", [])
            if once_id:
                mesaj_sil(once_id)  # baska kanalda kalmis olabilir
                if once_id in tum:
                    tum.remove(once_id)
            if mid not in tum:
                tum.append(mid)
            durum_yaz(durum)
            repo_kaydet("canli mesaj id")

    # 2) Hedef uyarisi (ayri mesaj + etiket -> telefona bildirim)
    hedef_tl = urun.get("hedef_tl")
    if hedef_tl and KUR and yeni * KUR <= hedef_tl and (degisti or eski is None):
        kid = os.environ.get("DISCORD_KULLANICI_ID", "").strip()
        etiket = f"<@{kid}>" if kid else "@everyone"
        discord_embed(
            f"🎯 HEDEF FİYAT: {a}",
            f"{aciklama}\nŞu an {tl(yeni)} (hedef: {hedef_tl:.2f} TL ve altı)",
            0xF1C40F, url=il["link"],
            icerik=f"{etiket} 🎯 {a} hedefe düştü! Linke bas, satın al.",
        )

    # 3) Gecmis kanali: fiyat her degistiginde alt alta yeni mesaj
    if not CANLI:
        if eski is None:
            discord_embed(f"🔔 Takip başladı: {a}", aciklama, 0x3498DB, url=il["link"],
                          alanlar=[{"name": "En ucuz", "value": tl(yeni), "inline": True}],
                          webhook=RAPOR_WEBHOOK or None)
        else:
            fark = yeni - eski
            baslik, renk = baslik_renk(fark)
            yuzde = fark / eski * 100 if eski else 0
            discord_embed(baslik + a, aciklama, renk, url=il["link"], webhook=RAPOR_WEBHOOK or None,
                          alanlar=[
                              {"name": "Eski", "value": tl(eski), "inline": True},
                              {"name": "Yeni", "value": tl(yeni), "inline": True},
                              {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
                          ])
    elif RAPOR_WEBHOOK and degisti:
        fark = yeni - eski
        baslik, renk = baslik_renk(fark)
        yuzde = fark / eski * 100 if eski else 0
        discord_embed(
            baslik + a, aciklama, renk, url=il["link"], webhook=RAPOR_WEBHOOK,
            alanlar=[
                {"name": "Eski", "value": tl(eski), "inline": True},
                {"name": "Yeni", "value": tl(yeni), "inline": True},
                {"name": "Değişim", "value": f"{tl_fark(fark)} ({yuzde:+.1f}%)", "inline": True},
                {"name": "Saat", "value": simdi().strftime("%H:%M"), "inline": True},
            ],
        )

    # Mesajlar gittikten sonra kaydet (Discord hata verirse bir sonraki turda tekrar denenir)
    durum[a] = yeni
    if degisti:
        durum_yaz(durum)
        repo_kaydet("fiyat degisti")


def kontrol(durum: dict):
    kur_al()
    for k in ("_mesaj", "_onceki", "_degisim"):
        durum.setdefault(k, {})
    durum.setdefault("_tum_mesajlar", [])
    eski_mesajlari_sil(durum)
    for urun in URUNLER:
        try:
            unit_kontrol(durum, urun)
        except Exception as e:  # tek unit hatasi digerlerini ve donguyu durdurmasin
            print(f"[HATA] {urun['isim']}: {e!r}"[:300])
    durum_yaz(durum)


def main():
    if "BURAYA" in DISCORD_WEBHOOK_URL:
        raise SystemExit("Önce DISCORD_WEBHOOK_URL ayarını doldur.")
    durum = durum_yukle()
    for k in ("_yenilendi_bu_calisma", "_rapor_fiyat", "_rapor_slot", "_degisim_ts", "_baz", "_baz_slot"):
        durum.pop(k, None)
    if os.environ.get("GITHUB_ACTIONS"):
        webhook_bilgi()
        canli_dk = int(os.environ.get("CANLI_DK", "0") or 0)
        if canli_dk <= 0:
            kontrol(durum)
            return
        # canli mod: sure boyunca tam 2 dakikada bir kontrol
        bitis = time.time() + canli_dk * 60
        aralik = int(os.environ.get("KONTROL_SN", "120") or 120)
        while True:
            bas = time.time()
            try:
                kontrol(durum)
            except Exception as e:
                print("[HATA] kontrol:", repr(e)[:300])
            bekle = max(aralik - (time.time() - bas), 5)
            if time.time() + bekle >= bitis:
                break
            time.sleep(bekle)
        return
    print("Eldorado takibi başladı. Durdurmak için Ctrl+C.")
    while True:
        try:
            kontrol(durum)
        except Exception as e:
            print("[HATA] kontrol:", repr(e)[:300])
        time.sleep(KONTROL_ARALIGI_DK * 60)


if __name__ == "__main__":
    main()
