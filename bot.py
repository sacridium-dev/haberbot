"""Saat başı TRT Haber'den bir haber alır, kart üretir, Buffer ile paylaşır."""
import io, json, os, sys, hashlib, html, re, urllib.request
import random, subprocess, wave
import xml.etree.ElementTree as ET
import numpy as np
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

KAYNAK = "TRT Haber"
SURE = 12   # Reels / TikTok videosunun süresi (saniye)
FEEDS = ["https://www.trthaber.com/turkiye_articles.rss",
         "https://www.trthaber.com/gundem_articles.rss"]
SERVISLER = ("twitter", "instagram", "tiktok")
STATE, BEKLEYEN, KARTLAR = Path("state.json"), Path("bekleyen.json"), Path("kartlar")
TR = timezone(timedelta(hours=3))

def oku():
    return json.loads(STATE.read_text()) if STATE.exists() else {"atilan": [], "kanallar": {}}

def foto_adresi(item):
    """Akıştaki haber fotoğrafının adresini bulur (farklı RSS biçimleri)."""
    for el in item.iter():
        ad = el.tag.split("}")[-1].lower()
        if ad in ("enclosure", "content", "thumbnail") and el.get("url"):
            return el.get("url")
        if ad in ("imageurl", "image") and (el.text or "").strip().startswith("http"):
            return el.text.strip()
    for el in item:
        m = re.search(r'<img[^>]+src=["\'](http[^"\']+)', el.text or "")
        if m:
            return html.unescape(m.group(1))
    return None

def indir(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 haberbot"})
    return urllib.request.urlopen(req, timeout=30).read()

def foto_getir(link, adres):
    try:
        if not adres:   # akışta yoksa haber sayfasının kapak görseli
            sayfa = indir(link).decode("utf-8", "ignore")
            m = re.search(r'property=["\']og:image["\'][^>]*content=["\']([^"\']+)', sayfa)
            adres = html.unescape(m.group(1)) if m else None
        if adres:
            return Image.open(io.BytesIO(indir(adres))).convert("RGB")
    except Exception as e:
        print(f"Fotoğraf alınamadı ({link}): {e}")
    return None

def temiz_ozet(ham, baslik, sinir=320):
    """HTML'i temizler, başlığı tekrar etmez, cümle sonunda keser."""
    m = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", ham or "")).split())
    if m.lower().startswith(baslik.lower()[:40]):
        m = m[len(baslik):].lstrip(" .:-–—")
    if len(m) < 25:
        return ""
    if len(m) > sinir:
        kes = m[:sinir]
        nokta = max(kes.rfind(". "), kes.rfind("! "), kes.rfind("? "))
        m = kes[:nokta + 1] if nokta > 120 else kes.rsplit(" ", 1)[0] + "…"
    return m

def sayfa_ozet(link, baslik):
    try:
        sayfa = indir(link).decode("utf-8", "ignore")
        m = re.search(r'property=["\']og:description["\'][^>]*content=["\']([^"\']+)', sayfa)
        return temiz_ozet(m.group(1), baslik) if m else ""
    except Exception:
        return ""

def haberler():
    for url in FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 haberbot"})
            kok = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
        except Exception as e:
            print(f"Akış okunamadı ({url}): {e}")
            continue
        for item in kok.iter("item"):
            baslik = " ".join(html.unescape(item.findtext("title") or "").split())
            link = (item.findtext("link") or "").strip()
            if not baslik or not link:
                continue
            try:
                tarih = parsedate_to_datetime(item.findtext("pubDate"))
                if tarih.tzinfo is None:
                    tarih = tarih.replace(tzinfo=TR)
            except Exception:
                tarih = None
            ham = item.findtext("description") or ""
            for el in item:
                if el.tag.split("}")[-1] == "encoded" and el.text:
                    ham = ham if len(ham) > 80 else el.text
            yield baslik, link, tarih, foto_adresi(item), temiz_ozet(ham, baslik)

SEHIRLER = ("Adana Adıyaman Afyonkarahisar Ağrı Aksaray Amasya Ankara Antalya Ardahan Artvin Aydın Balıkesir "
            "Bartın Batman Bayburt Bilecik Bingöl Bitlis Bolu Burdur Bursa Çanakkale Çankırı Çorum Denizli "
            "Diyarbakır Düzce Edirne Elazığ Erzincan Erzurum Eskişehir Gaziantep Giresun Gümüşhane Hakkâri Hatay "
            "Iğdır Isparta İstanbul İzmir Kahramanmaraş Karabük Karaman Kars Kastamonu Kayseri Kırıkkale "
            "Kırklareli Kırşehir Kilis Kocaeli Konya Kütahya Malatya Manisa Mardin Mersin Muğla Muş Nevşehir "
            "Niğde Ordu Osmaniye Rize Sakarya Samsun Siirt Sinop Sivas Şanlıurfa Şırnak Tekirdağ Tokat "
            "Trabzon Tunceli Uşak Van Yalova Yozgat Zonguldak").split()
KONULAR = [
    (("deprem", "artçı", "afad", "sarsıntı"), ["#deprem", "#afad"]),
    (("dolar", "euro", "altın", "borsa", "faiz", "enflasyon", "merkez bankası", "zam ", "akaryakıt", "benzin",
      "motorin", "ihracat", "ekonomi", "asgari ücret", "emekli"), ["#ekonomi", "#finans"]),
    (("maç", "futbol", "süper lig", "voleybol", "basketbol", "milli takım", "şampiyon", "olimpiyat", "transfer"),
     ["#spor", "#futbol"]),
    (("hava durumu", "meteoroloji", "yağış", "kar ", "fırtına", "sağanak", "sıcaklık", "sarı kod", "turuncu kod"),
     ["#havadurumu", "#meteoroloji"]),
    (("kaza", "yangın", "patlama", "yaralandı", "hayatını kaybetti", "sel ", "çığ", "kurtarıldı"), ["#sondakika", "#kaza"]),
    (("operasyon", "gözaltı", "tutuklandı", "soruşturma", "mahkeme", "dava", "yargı", "ceza"), ["#adalet", "#güvenlik"]),
    (("seçim", "meclis", "tbmm", "kanun", "bakan", "cumhurbaşkan", "belediye", "parti"), ["#siyaset"]),
    (("sağlık", "hastane", "aşı", "grip", "salgın", "doktor"), ["#sağlık"]),
    (("okul", "öğrenci", "üniversite", "sınav", "öğretmen", "eğitim", "meb", "yks", "kpss"), ["#eğitim"]),
    (("teknoloji", "yapay zeka", "siber", "uzay", "savunma", "iha", "sanayi"), ["#teknoloji"]),
    (("savaş", "nato", "ab ", "abd", "rusya", "ukrayna", "gazze", "israil", "suriye", "dışişleri"), ["#dünya", "#dışpolitika"]),
    (("trafik", "köprü", "otoyol", "metro", "tren", "havalimanı", "ulaşım"), ["#ulaşım"]),
]

def kucuk(m):
    return m.replace("İ", "i").replace("I", "ı").lower()

def etiket_bul(metin):
    """Habere göre etiket üretir. Sıra: şehir, konu, genel."""
    sehir = []
    for ad in SEHIRLER:
        if re.search(rf"(?<!\w){ad}(?!\w)|{ad}['’]", metin):
            sehir.append("#" + kucuk(ad))
    kk = " " + kucuk(metin)
    konu = []
    for kelimeler, etiketler in KONULAR:
        if any(" " + k.strip() in kk if k.endswith(" ") is False else (" " + k) in kk for k in kelimeler):
            konu += etiketler
    return sehir[:2], list(dict.fromkeys(konu))[:4]

def kes(m, n):
    if len(m) <= n:
        return m
    nokta = max(m[:n].rfind(". "), m[:n].rfind("! "), m[:n].rfind("? "))
    return m[:nokta + 1] if nokta > n // 2 else m[:n - 1].rsplit(" ", 1)[0] + "…"

def metinleri_yap(baslik, ozet):
    sehir, konu = etiket_bul(baslik + " " + ozet)
    temel = ["#haber", "#sondakika", "#türkiye", "#gündem"]
    insta = list(dict.fromkeys(sehir + konu + temel + ["#haberler", "#keşfet", "#gündemgerçeği"]))[:12]
    tik = list(dict.fromkeys(sehir + konu[:2] + temel + ["#keşfet"]))[:7]
    tw = list(dict.fromkeys(sehir[:1] + konu[:1] + ["#SonDakika"]))[:3]
    govde = baslik + ("\n\n" + ozet if ozet else "")
    alt = f"Kaynak: {KAYNAK}"
    uzun = (f"🔴 {govde}\n\n📲 Gündem Gerçeği: Türkiye gündemi her saat başı burada. Takip et, haberi kaçırma.\n"
            f"{alt}\n\n")
    son = f"\n\n{' '.join(tw)}\n{alt}"
    pay = 270 - len(son)
    tweet = kes(baslik, pay)
    if ozet and len(tweet) + 4 < pay - 40:
        tweet += "\n\n" + kes(ozet, pay - len(tweet) - 2)
    return {"twitter": tweet + son,
            "instagram": kes(uzun, 1800 - len(" ".join(insta))) + " ".join(insta),
            "tiktok": kes(uzun, 1800 - len(" ".join(tik))) + " ".join(tik)}

def font(boyut, kalinlik="ExtraBold"):
    bulunan = sorted(Path("/usr/share/fonts").rglob(f"Inter-{kalinlik}.*"))
    yedek = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    return ImageFont.truetype(str(bulunan[0]) if bulunan else yedek, boyut)

def sar(d, metin, f, genislik):
    satirlar, satir = [], ""
    for kelime in metin.split():
        deneme = f"{satir} {kelime}".strip()
        if satir and d.textlength(deneme, font=f) > genislik:
            satirlar.append(satir)
            satir = kelime
        else:
            satir = deneme
    return satirlar + [satir]

def kart(baslik, foto, yol):
    """1080x1920 kare. Fotoğraf kırpılmaz ve yakınlaştırılmaz; kenarları zemine yumuşakça karışır."""
    W, H = 1080, 1920
    ZEMIN, KIRMIZI = (22, 14, 30), "#e11d2e"
    img = Image.new("RGBA", (W, H), ZEMIN + (255,))
    r = ImageOps.contain(foto, (W, 1000), Image.LANCZOS).convert("RGBA")
    ust = 440 if r.height < 800 else 140
    gecis = 110
    maske = Image.new("L", (1, r.height), 255)
    for y in range(min(gecis, r.height // 2)):
        deger = int(255 * y / gecis)
        maske.putpixel((0, y), deger)
        maske.putpixel((0, r.height - 1 - y), deger)
    img.paste(r, ((W - r.width) // 2, ust), maske.resize(r.size))
    d = ImageDraw.Draw(img)

    # soldaki beyaz şerit + logo
    d.rounded_rectangle([50, 330, 108, 1530], radius=29, fill="white")
    d.ellipse([22, 250, 162, 390], fill="white")
    logo = Image.open(Path(__file__).with_name("logo.png")).convert("RGBA").resize((128, 128), Image.LANCZOS)
    img.alpha_composite(logo, (28, 256))
    f = font(26, "Bold")
    etiket = "GÜNDEM GERÇEĞİ  •  TÜRKİYE"
    serit = Image.new("RGBA", (int(d.textlength(etiket, font=f)) + 8, 40))
    ImageDraw.Draw(serit).text((4, 20), etiket, font=f, fill=ZEMIN, anchor="lm")
    serit = serit.rotate(90, expand=True)
    img.alpha_composite(serit, (59, 1500 - serit.height))

    # yazı: "Kişi: söz" biçimindeyse iki blok
    bas, ayrac, devam = baslik.partition(": ")
    bloklar = [bas + ":", devam] if ayrac and len(bas) <= 60 else [baslik]
    en, alt = 850, 1500
    for boyut in range(56, 30, -2):
        f = font(boyut)
        satirlar = [sar(d, blok, f, en) for blok in bloklar]
        aralik = int(boyut * 1.28)
        yukseklik = aralik * sum(map(len, satirlar)) + 36 * (len(bloklar) - 1)
        if yukseklik <= alt - (ust + r.height - 60):
            break
    y = max(ust + r.height - 60, alt - yukseklik)
    d.rectangle([160, y - 34, 280, y - 24], fill=KIRMIZI)
    for blok in satirlar:
        for satir in blok:
            d.text((160, y), satir, font=f, fill="white")
            y += aralik
        y += 36
    img.convert("RGB").save(yol, quality=95)

HIZ = 44100
GAMLAR = {"minör": [0, 2, 3, 5, 7, 8, 10], "majör": [0, 2, 4, 5, 7, 9, 11], "dorian": [0, 2, 3, 5, 7, 9, 10],
          "frig": [0, 1, 3, 5, 7, 8, 10], "harmonik": [0, 2, 3, 5, 7, 8, 11]}
STILLER = {   # stil: (tempo aralığı, uyan gamlar)
    "nabız": ((92, 112), ["minör", "dorian", "harmonik", "majör"]),
    "piyano": ((64, 82), ["minör", "majör", "dorian"]),
    "gerilim": ((80, 100), ["frig", "harmonik", "minör"]),
    "elektronik": ((118, 132), ["minör", "dorian", "frig"]),
    "zil": ((70, 90), ["majör", "dorian"]),
    "yaylı": ((72, 90), ["minör", "harmonik", "majör"]),
}

def muzik_sec(gecmis, tohum):
    """Son çalınanlara benzemeyen bir müzik seçer: stil+gam+ton+akor dizisi birleşimi bir daha ASLA
    çalınmaz (bitince en eskiler yeniden açılır); art arda aynı stil/ton gelmez, tempo da farklı olur. muzik/ klasöründe mp3 varsa
    hepsini sırayla çalar, hepsi çalınmadan aynısını tekrar etmez."""
    rnd = random.Random(tohum)
    sarkilar = sorted(p.name for p in (Path(__file__).parent / "muzik").glob("*.mp3"))
    if sarkilar:
        son = {x: max((i for i, g in enumerate(gecmis) if g.get("dosya") == x), default=-1) for x in sarkilar}
        en_az = min(son.values())
        return {"ad": "mp3", "dosya": rnd.choice([x for x in sarkilar if son[x] == en_az])}
    anahtar = lambda g: (g.get("ad"), g.get("gam"), g.get("ton"), g.get("prog"))
    tum = [(ad, gam, ton, p) for ad, (_, gamlar) in STILLER.items() for gam in gamlar
           for ton in range(12) for p in range(len(PROGS))]
    for kullanilan in (gecmis, gecmis[-300:], gecmis[-100:]):   # önce hiç çalınmamışlar, bitince en eskiler
        yasak = {anahtar(g) for g in kullanilan}
        adaylar = [k for k in tum if k not in yasak
                   and k[0] not in [g.get("ad") for g in gecmis[-4:]]
                   and k[2] not in [g.get("ton") for g in gecmis[-3:]]]
        if adaylar:
            break
    ad, gam, ton, p = rnd.choice(adaylar)
    t1, t2 = STILLER[ad][0]
    tempo = rnd.choice([t for t in range(t1, t2 + 1) if not gecmis or abs(t - gecmis[-1].get("tempo", 0)) >= 8] or [t1])
    return {"ad": ad, "gam": gam, "ton": ton, "prog": p, "tempo": tempo, "tohum": rnd.randrange(10 ** 9)}

PROGS = [[0, 5, 3, 4], [0, 3, 4, 3], [0, 4, 5, 3], [0, 2, 5, 4], [5, 3, 0, 4], [0, 6, 5, 4]]

def muzik_uret(yol, st):
    """Kodla üretilen, telifsiz, her seferinde farklı fon müziği."""
    rnd = random.Random(st["tohum"])
    gurultu = np.random.default_rng(st["tohum"])
    gam, kok = GAMLAR[st["gam"]], 110 * 2 ** (st["ton"] / 12)
    adim = 60 / st["tempo"] / 2                      # sekizlik nota
    n8 = int(SURE / adim) + 1
    ses = np.zeros(SURE * HIZ)
    prog = PROGS[st.get("prog", 0)]
    poz, motif = rnd.choice([7, 9, 11]), []
    for _ in range(8):
        poz = min(max(poz + rnd.choice([-2, -1, -1, 0, 1, 1, 2]), 5), 13)
        motif.append(poz if rnd.random() > 0.25 else None)

    def hz(d):
        o, i = divmod(d, 7)
        return kok * 2 ** ((gam[i] + 12 * o) / 12)
    def zaman(u):
        return np.arange(int(u * HIZ)) / HIZ
    def koy(z, dalga, guc):
        i = int(z * HIZ)
        if i < len(ses):
            n = min(len(dalga), len(ses) - i)
            ses[i:i + n] += guc * dalga[:n]
    def pluck(f, u, sonum, tini):
        t = zaman(u)
        w = sum(tini ** k * np.sin(2 * np.pi * f * (k + 1) * t) * np.exp(-0.35 * sonum * k * t) for k in range(5))
        return w * np.minimum(1, t / 0.004) * np.exp(-sonum * t)
    def zil(f, u):
        t = zaman(u)
        return np.sin(2 * np.pi * f * t + 2.2 * np.exp(-3 * t) * np.sin(2 * np.pi * f * 3.5 * t)) \
            * np.exp(-1.6 * t) * np.minimum(1, t / 0.003)
    def pad(f, u, atak):
        t = zaman(u)
        w = sum(np.sin(2 * np.pi * f * (1 + c) * k * t + c * 90 * k) / k for c in (-0.004, 0, 0.004) for k in range(1, 7))
        return w / 18 * np.minimum(1, t / atak) * np.minimum(1, (u - t) / atak)
    def kick():
        t = zaman(0.3)
        return np.sin(2 * np.pi * (45 * t + 75 * 0.06 * (1 - np.exp(-t / 0.06)))) * np.exp(-9 * t)
    def hat():
        t = zaman(0.06)
        return np.diff(gurultu.standard_normal(len(t) + 1)) * np.exp(-70 * t) * 0.5

    for n in range(n8):
        z, ak = n * adim, [prog[(n // 8) % 4] + i for i in (0, 2, 4)]
        mel, bar_basi = motif[n % 8], n % 8 == 0
        if n % 4 == 0:
            mel = ak[n // 4 % 3] + 7
        bas = hz(ak[0])
        if st["ad"] == "nabız":
            if n % 2 == 0: koy(z, pluck(bas, 0.4, 8, 0.5), 0.5)
            koy(z, pluck(hz(ak[n % 3] + 7), 0.25, 14, 0.5), 0.18)
            if bar_basi: [koy(z, pad(hz(d + 7), adim * 8, 0.3), 0.18) for d in ak]
        elif st["ad"] == "piyano":
            if n % 2 == 0: koy(z, pluck(hz(ak[n // 2 % 3]), 1.2, 2.5, 0.35), 0.25)
            if mel is not None and (n % 2 == 0 or rnd.random() < 0.3): koy(z, pluck(hz(mel), 1.4, 2.2, 0.3), 0.3)
        elif st["ad"] == "gerilim":
            if bar_basi:
                koy(z, pad(hz(ak[0] - 7), adim * 8, 1.0), 0.3)
                koy(z, pad(hz(ak[0] - 7) * 2 ** (1 / 12), adim * 8, 1.2), 0.07)
                koy(z, zil(hz(mel or 8), 2.5), 0.12)
            if n % 4 in (0, 1): koy(z, kick(), 0.55 if n % 4 == 0 else 0.35)
            if n % (2 if n < 8 else 1) == 0: koy(z, hat(), 0.05)
        elif st["ad"] == "elektronik":
            if n % 2 == 0: koy(z, kick(), 0.7)
            else: koy(z, hat(), 0.09)
            if n % 2 == 1: koy(z, pluck(bas, 0.2, 18, 0.6), 0.35)
            koy(z, pluck(hz(ak[n % 3] + 7), 0.2, 16, 0.7), 0.15)
            if bar_basi: [koy(z, pad(hz(d + 7), adim * 8, 0.1), 0.1) for d in ak]
        elif st["ad"] == "zil":
            if mel is not None and n % 2 == 0: koy(z, zil(hz(mel), 2.0), 0.3)
            if bar_basi:
                koy(z, zil(hz(ak[0] + 7), 3.0), 0.22)
                [koy(z, pad(hz(d), adim * 8, 0.5), 0.12) for d in ak]
        else:  # yaylı
            if bar_basi:
                [koy(z, pad(hz(d), adim * 8, 0.9), 0.22) for d in ak]
                koy(z, pad(hz(ak[0] - 7), adim * 8, 0.5), 0.25)
                koy(z, kick(), 0.5)
            if n % 4 == 0 and mel is not None: koy(z, pad(hz(mel), adim * 3, 0.15), 0.14)
    for gec in (rnd.choice([0.25, 0.375, 0.5]),):     # yankı
        d = int(gec * HIZ)
        ses[d:] += 0.3 * ses[:-d].copy()
        ses[2 * d:] += 0.12 * ses[:-2 * d].copy()
    ses[-int(1.5 * HIZ):] *= np.linspace(1, 0, int(1.5 * HIZ))
    ses[:int(0.03 * HIZ)] *= np.linspace(0, 1, int(0.03 * HIZ))
    ses *= 0.8 / np.abs(ses).max()
    with wave.open(str(yol), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(HIZ)
        w.writeframes((ses * 32767).astype(np.int16).tobytes())

def video(resim, yol, muzik_bilgi):
    """Sabit görüntü + müzik = MP4."""
    if muzik_bilgi["ad"] == "mp3":
        muzik = Path(__file__).parent / "muzik" / muzik_bilgi["dosya"]
    else:
        muzik = Path("fon.wav")
        muzik_uret(muzik, muzik_bilgi)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30",
                    "-i", str(resim), "-stream_loop", "-1", "-i", str(muzik), "-t", str(SURE),
                    "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2",
                    "-movflags", "+faststart", str(yol)], check=True)

def hazirla():
    BEKLEYEN.unlink(missing_ok=True)
    atilan = set(oku()["atilan"])
    sinir = datetime.now(timezone.utc) - timedelta(hours=6)
    adaylar = [h for h in haberler() if h[1] not in atilan and (h[2] is None or h[2] > sinir)]
    for baslik, link, _, adres, ozet in sorted(adaylar, key=lambda h: h[2] or sinir, reverse=True):
        foto = foto_getir(link, adres)
        if foto:
            break                     # fotoğrafı olan en yeni haber
    else:
        print("Fotoğraflı yeni haber yok.")
        return
    KARTLAR.mkdir(exist_ok=True)
    ad = f"{datetime.now(TR):%Y%m%d%H%M}-{hashlib.sha1(link.encode()).hexdigest()[:8]}"
    for eski in KARTLAR.glob("*"):
        eski.unlink()
    yol, duz = KARTLAR / f"{ad}.mp4", KARTLAR / f"{ad}-foto.jpg"
    kare = Path("kare.jpg")
    kart(baslik, foto, kare)
    state = oku()
    tohum = int(hashlib.sha1(f"{link}{datetime.now(TR).isoformat()}".encode()).hexdigest()[:8], 16)
    muzik = muzik_sec(state.get("muzik", []), tohum)
    video(kare, yol, muzik)
    ozet = ozet or sayfa_ozet(link, baslik)
    foto.thumbnail((1600, 1600))
    foto.save(duz, quality=90)        # Twitter için yazısız fotoğraf
    BEKLEYEN.write_text(json.dumps({"baslik": baslik, "link": link, "video": yol.name,
                                    "foto": duz.name,
                                    "muzik": muzik, "metin": metinleri_yap(baslik, ozet)},
                                   ensure_ascii=False))
    print("Hazır:", baslik)

def api(sorgu, degiskenler=None):
    req = urllib.request.Request(
        "https://api.buffer.com",
        data=json.dumps({"query": sorgu, "variables": degiskenler or {}}).encode(),
        headers={"Authorization": f"Bearer {os.environ['BUFFER_API_KEY'].strip()}",
                 "Content-Type": "application/json", "User-Agent": "haberbot"})
    cevap = json.load(urllib.request.urlopen(req, timeout=60))
    if cevap.get("errors"):
        raise RuntimeError("; ".join(e["message"] for e in cevap["errors"]))
    return cevap["data"]

def kanallari_bul():
    sonuc = {}
    for org in api("query { account { organizations { id } } }")["account"]["organizations"]:
        q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service } }"
        for k in api(q, {"o": org["id"]})["channels"]:
            if k["service"] in SERVISLER:
                sonuc.setdefault(k["service"], k["id"])
    return sonuc

GONDER = """mutation($input: CreatePostInput!) { createPost(input: $input) {
  ... on PostActionSuccess { post { id } } ... on MutationError { message } } }"""

def gonder():
    if not BEKLEYEN.exists():
        return
    haber, state = json.loads(BEKLEYEN.read_text()), oku()
    kok = (f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/"
           f"{os.environ['MEDYA_SHA']}/")
    secim = os.environ.get("SADECE") or "hepsi"
    hedefler = SERVISLER if secim == "hepsi" else (secim,)
    if not all(s in state["kanallar"] for s in hedefler):
        state["kanallar"] = kanallari_bul()
    basarili, hatalar = 0, []
    for servis in hedefler:
        if servis not in state["kanallar"]:
            hatalar.append(f"{servis}: Buffer'da bağlı kanal yok")
            continue
        metin = haber["metin"][servis]
        girdi = {"channelId": state["kanallar"][servis], "text": metin,
                 "schedulingType": "automatic", "mode": "shareNow", "needsApproval": False,
                 "assets": [{"image": {"url": kok + haber["foto"]}} if servis == "twitter"
                            else {"video": {"url": kok + haber["video"]}}]}
        if servis == "instagram":
            girdi["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
        if servis == "tiktok":
            girdi["metadata"] = {"tiktok": {"title": haber["baslik"][:90]}}
        try:
            sonuc = api(GONDER, {"input": girdi})["createPost"]
            if "post" not in sonuc:
                raise RuntimeError(sonuc.get("message", sonuc))
            basarili += 1
            print(servis, "gönderildi")
        except Exception as e:
            hatalar.append(f"{servis}: {e}")
    if basarili:
        state["atilan"] = (state["atilan"] + [haber["link"]])[-500:]
        state["muzik"] = (state.get("muzik", []) + [haber["muzik"]])[-3000:]
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    if hatalar:
        sys.exit("HATA -> " + " | ".join(hatalar))

if __name__ == "__main__":
    {"hazirla": hazirla, "gonder": gonder}[sys.argv[1]]()
