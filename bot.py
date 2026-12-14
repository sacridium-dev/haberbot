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
            yield baslik, link, tarih, foto_adresi(item)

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
    zaman = datetime.now(TR).strftime("%d.%m.%Y %H:%M")
    d.text((1020, 1550), f"Haber ve fotoğraf: {KAYNAK}  •  {zaman}", font=font(24, "Medium"),
           fill="#c9c3d1", anchor="ra")
    img.convert("RGB").save(yol, quality=95)

def muzik_uret(yol, tohum):
    """Her habere ayrı, kodla üretilen telifsiz fon müziği (ton, tempo, akor ve ritim değişir)."""
    rnd = random.Random(tohum)
    hiz = 44100
    ses = np.zeros(SURE * hiz)
    def nota(zaman, frekans, uzunluk, guc, sonum, tini):
        i = int(zaman * hiz)
        n = min(int(uzunluk * hiz), len(ses) - i)
        if n <= 0:
            return
        t = np.arange(n) / hiz
        zarf = np.minimum(1, t / 0.008) * np.exp(-sonum * t)
        ses[i:i + n] += guc * zarf * (np.sin(2 * np.pi * frekans * t) + tini * np.sin(4 * np.pi * frekans * t))
    ton = 98 * 2 ** (rnd.randrange(8) / 12)
    akorlar = rnd.choice([[0, -4, 3, -2], [0, 5, -4, -2], [0, 3, -2, 5], [0, -2, -4, -5], [0, 7, 5, 3]])
    motif = [rnd.choice([4, 6, 8, 9.51, 12]) for _ in range(rnd.choice([4, 6, 8]))]
    adim = 60 / rnd.randrange(96, 137) / 2
    bas_her = rnd.choice([2, 4])
    tini = rnd.uniform(0.1, 0.6)
    for n in range(int(SURE / adim)):
        z, kok = n * adim, ton * 2 ** (akorlar[(n // 8) % 4] / 12)
        if n % bas_her == 0:
            nota(z, kok / 2, 0.45, 0.45, 8, 0.3)
        nota(z, kok * motif[n % len(motif)], 0.25, 0.12, 14, tini)
        if n % 8 == 0:
            for k in (2, 2.378, 3):
                nota(z, kok * k, adim * 8, 0.06, 1.2, 0.2)
    son = int(1.5 * hiz)
    ses[-son:] *= np.linspace(1, 0, son)
    ses *= 0.7 / np.abs(ses).max()
    with wave.open(str(yol), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(hiz)
        w.writeframes((ses * 32767).astype(np.int16).tobytes())

def video(resim, yol, tohum):
    """Sabit görüntü + müzik = MP4. Depoda muzik/ klasöründe mp3 varsa birini seçer."""
    sarkilar = sorted(Path(__file__).parent.glob("muzik/*.mp3"))
    if sarkilar:
        muzik = random.Random(tohum).choice(sarkilar)
    else:
        muzik = Path("fon.wav")
        muzik_uret(muzik, tohum)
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
    for baslik, link, _, adres in sorted(adaylar, key=lambda h: h[2] or sinir, reverse=True):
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
    video(kare, yol, link)
    foto.thumbnail((1600, 1600))
    foto.save(duz, quality=90)        # Twitter için yazısız fotoğraf
    BEKLEYEN.write_text(json.dumps({"baslik": baslik, "link": link, "video": yol.name,
                                    "foto": duz.name}, ensure_ascii=False))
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
        metin = f"{haber['baslik']}\n\nKaynak: {KAYNAK}"
        if servis == "twitter" and len(metin) > 260:
            metin = f"{haber['baslik'][:235].rsplit(' ', 1)[0]}…\n\nKaynak: {KAYNAK}"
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
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1))
    if hatalar:
        sys.exit("HATA -> " + " | ".join(hatalar))

if __name__ == "__main__":
    {"hazirla": hazirla, "gonder": gonder}[sys.argv[1]]()
