import os
import re
import io
import json
import time
import xml.etree.ElementTree as ET
from urllib.parse import urljoin
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup
from PIL import Image
from google import genai
from google.genai import types

# --- CONFIGURACIÓ ---
HORES_ENRERE_POSTS = 36
MAX_POSTS_PER_TANDA = 4
FITXER_REGISTRE_XARXES = "xarxes_publicades.json"
MODELS_REDACCIO = ["gemini-2.5-pro", "gemini-3.5-flash", "gemini-2.5-flash"]

SITE_URL = "https://uepmallorca.app"
FEED_URL = f"{SITE_URL}/feed/"
SITEMAP_URL = f"{SITE_URL}/post-sitemap.xml"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ca,es;q=0.9,en;q=0.8",
    "Referer": f"{SITE_URL}/",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

BSKY_HANDLE = (os.environ.get("BSKY_HANDLE") or "").strip().lstrip("@")
BSKY_APP_PASSWORD = (os.environ.get("BSKY_APP_PASSWORD") or "").strip()

FB_PAGE_ID = (os.environ.get("FB_PAGE_ID") or "").strip()
FB_PAGE_TOKEN = (os.environ.get("FB_PAGE_TOKEN") or "").strip()

THREADS_USER_ID = (os.environ.get("THREADS_USER_ID") or "").strip()
THREADS_TOKEN = (os.environ.get("THREADS_TOKEN") or "").strip()

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def netejar_peu_yoast(text):
    if not text:
        return ""
    text = re.sub(
        r"\s*(?:La entrada|L'entrada)\s+.*?\s+(?:se publicó primero en|es va publicar primer a)\s+UEP!\s*Mallorca\.?\s*$",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return re.sub(r"\s+", " ", text).strip()


def generar_amb_fallback(models, contents, config):
    ultim_error = None
    for model_name in models:
        try:
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config
            )
        except Exception as e:
            if "404" in str(e) or "NOT_FOUND" in str(e):
                print(f"Avís: model {model_name} no disponible (404), provant següent...")
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


def carregar_registre():
    registre = {"bsky": [], "facebook": [], "threads": []}
    if os.path.exists(FITXER_REGISTRE_XARXES):
        try:
            with open(FITXER_REGISTRE_XARXES, "r", encoding="utf-8") as f:
                dades = json.load(f)
                if isinstance(dades, dict):
                    for xarxa in registre:
                        if isinstance(dades.get(xarxa), list):
                            registre[xarxa] = dades[xarxa]
        except Exception:
            pass
    return registre


def desar_registre(registre):
    dades_netes = {
        xarxa: ids[-500:] for xarxa, ids in registre.items()
    }
    with open(FITXER_REGISTRE_XARXES, "w", encoding="utf-8") as f:
        json.dump(dades_netes, f, ensure_ascii=False, indent=2)


def descarregar_amb_reintents(url, max_intents=3):
    ultim_error = None
    for intent in range(max_intents):
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=25)
            if r.status_code == 429:
                espera = min(max(int(r.headers.get("Retry-After", 15 * (intent + 1))), 10), 40)
                print(f"  Avís límit temporal (429) a {url}. Esperant {espera}s...")
                ultim_error = RuntimeError(f"HTTP 429 Too Many Requests a {url}")
                time.sleep(espera)
                continue
            r.raise_for_status()
            return r
        except Exception as e:
            ultim_error = e
            time.sleep(3)
    raise ultim_error or RuntimeError(f"No s'ha pogut accedir a {url}")


def obtenir_posts_des_de_feed():
    # Paràmetre únic per saltar la Proxy Cache del servidor i obtenir les notícies al moment
    url_sense_cache = f"{FEED_URL}?nocache={int(time.time())}"
    r = descarregar_amb_reintents(url_sense_cache)
    root = ET.fromstring(r.content)
    limit_temps = datetime.now(timezone.utc) - timedelta(hours=HORES_ENRERE_POSTS)
    posts = []

    for item in root.findall(".//item"):
        link = (item.findtext("link") or "").strip()
        if not link:
            continue

        pub_date_str = (item.findtext("pubDate") or "").strip()
        if pub_date_str:
            try:
                data_pub = parsedate_to_datetime(pub_date_str)
                if data_pub.tzinfo is None:
                    data_pub = data_pub.replace(tzinfo=timezone.utc)
                if data_pub < limit_temps:
                    continue
            except Exception:
                pass

        guid = (item.findtext("guid") or "").strip()
        m_id = re.search(r"[?&]p=(\d+)", guid)
        post_id = int(m_id.group(1)) if m_id else link

        titol = normalitzar_toponim_palma((item.findtext("title") or "").strip())
        desc_html = item.findtext("description") or ""
        resum = netejar_peu_yoast(
            normalitzar_toponim_palma(
                BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True)
            )
        )

        cos_html = ""
        img_candidates = []
        for elem in item:
            if elem.tag.endswith("encoded"):
                cos_html = elem.text or ""
            elif elem.tag.endswith("content") and elem.attrib.get("url"):
                img_candidates.append(elem.attrib["url"].strip())
            elif elem.tag == "enclosure" and elem.attrib.get("url"):
                if (elem.attrib.get("type") or "").startswith("image/"):
                    img_candidates.append(elem.attrib["url"].strip())

        cos_net = netejar_peu_yoast(
            normalitzar_toponim_palma(
                BeautifulSoup(cos_html or desc_html, "html.parser").get_text(" ", strip=True)
            )
        )
        if not resum:
            resum = cos_net[:240]

        posts.append({
            "id": post_id,
            "link": link,
            "titol": titol,
            "resum": resum[:260],
            "cos": cos_net[:1800],
            "img_candidates": img_candidates,
        })

    posts.reverse()
    return posts


def obtenir_posts_des_de_sitemap():
    url_sense_cache = f"{SITEMAP_URL}?nocache={int(time.time())}"
    r = descarregar_amb_reintents(url_sense_cache)
    root = ET.fromstring(r.content)
    limit_temps = datetime.now(timezone.utc) - timedelta(hours=HORES_ENRERE_POSTS)
    urls_recents = []

    for url_elem in root.findall(".//{*}url"):
        loc = (url_elem.findtext("{*}loc") or "").strip()
        lastmod = (url_elem.findtext("{*}lastmod") or "").strip()
        if not loc or loc.rstrip("/") == SITE_URL:
            continue
        if lastmod:
            try:
                dt = datetime.fromisoformat(lastmod.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt < limit_temps:
                    continue
            except Exception:
                pass
        urls_recents.append(loc)

    posts = []
    for link in urls_recents[-8:]:
        posts.append({
            "id": link,
            "link": link,
            "titol": "",
            "resum": "",
            "cos": "",
            "img_candidates": [],
        })
    return posts


def completar_dades_des_de_web(post):
    if post["titol"] and post["img_candidates"] and post["cos"]:
        return
    try:
        r = descarregar_amb_reintents(post["link"], max_intents=3)
        soup = BeautifulSoup(r.text, "html.parser")

        candidates = list(post["img_candidates"])
        for prop in (("property", "og:image"), ("name", "twitter:image"), ("property", "og:image:secure_url")):
            tag = soup.find("meta", attrs={prop[0]: prop[1]})
            if tag and tag.get("content"):
                u = urljoin(post["link"], tag["content"].strip())
                if u not in candidates:
                    candidates.append(u)

        article_tag = soup.find("article") or soup.find("main") or soup.body
        if article_tag:
            for img_tag in article_tag.find_all("img"):
                src = (img_tag.get("data-src") or img_tag.get("data-lazy-src") or img_tag.get("src") or "").strip()
                if not src or src.startswith("data:"):
                    continue
                u = urljoin(post["link"], src)
                low = u.lower()
                if any(bad in low for bad in ("logo", "icon", "avatar", "gravatar", "emoji", "pixel")):
                    continue
                if u not in candidates:
                    candidates.append(u)

        post["img_candidates"] = candidates

        if not post["titol"]:
            og_title = soup.find("meta", property="og:title")
            if og_title and og_title.get("content"):
                post["titol"] = normalitzar_toponim_palma(og_title["content"].strip())
            elif soup.find("h1"):
                post["titol"] = normalitzar_toponim_palma(soup.find("h1").get_text(strip=True))

        if not post["resum"]:
            og_desc = soup.find("meta", property="og:description")
            if og_desc and og_desc.get("content"):
                post["resum"] = netejar_peu_yoast(normalitzar_toponim_palma(og_desc["content"].strip()))[:260]

        if not post["cos"] and article_tag:
            post["cos"] = netejar_peu_yoast(normalitzar_toponim_palma(article_tag.get_text(" ", strip=True)))[:1800]
            if not post["resum"]:
                post["resum"] = post["cos"][:240]
    except Exception as e:
        print(f"  Avís llegint fitxa web {post['link']}: {e}")


def obtenir_posts_recents():
    try:
        posts = obtenir_posts_des_de_feed()
        print(f"Entrades recents llegides des del canal RSS ({FEED_URL}): {len(posts)}")
        return posts
    except Exception as e:
        print(f"Avís accedint al canal RSS ({e}). Provant sitemap de Yoast...")
        posts = obtenir_posts_des_de_sitemap()
        print(f"Entrades recents llegides des del sitemap ({SITEMAP_URL}): {len(posts)}")
        return posts


def redactar_copies_xarxes(post):
    prompt_sistema = """
Actua com a responsable de xarxes socials del diari cultural digital UEP! Mallorca.
Redacta un text en català per compartir aquesta notícia publicada al diari.

REGLES ESTRICTES:
- Idioma: Català correcte i natural, to periodístic proper i directe, sense adjectius buits ni sensacionalisme.
- Toponímia: Escriu SEMPRE "Palma" (PROHIBIT escriure "Palma de Mallorca").
- Prohibicions absolutes: NO escriguis mai fórmules com "Llegeix més", "Descobreix-ne més", "Més informació", "Fes clic", "A l'enllaç", "La entrada..." ni posis la URL dins del text (l'enllaç ja va integrat a la targeta visual).
- Llargada per a Bluesky ("text_bsky"): Màxim 230 caràcters en total (incloent espais i 2 o 3 hashtags curts al final com #CulturaMallorca #Palma #Teatre #Música #Literatura #Cinema).
- Llargada per a Threads ("text_threads"): Entre 180 i 280 caràcters, to conversacional i clar, amb 1 o 2 hashtags rellevants al final.
- Llargada per a Facebook ("text_facebook"): Entre 220 i 380 caràcters, explicant el què, qui, on i quan de manera atractiva, amb 3 hashtags al final.

Retorna EXCLUSIVAMENT un objecte JSON vàlid:
{
  "text_bsky": "...",
  "text_threads": "...",
  "text_facebook": "..."
}
"""
    material = (
        f"TITULAR: {post['titol']}\n"
        f"RESUM: {post['resum']}\n"
        f"COS: {post['cos']}"
    )
    resp = generar_amb_fallback(
        MODELS_REDACCIO,
        [material],
        types.GenerateContentConfig(
            system_instruction=prompt_sistema,
            temperature=0.35,
            max_output_tokens=2048,
            response_mime_type="application/json",
        )
    )
    txt = (resp.text or "").strip()
    txt = re.sub(r"^```json\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*```$", "", txt)
    dades = json.loads(txt)
    for k in ("text_bsky", "text_threads", "text_facebook"):
        if k in dades:
            dades[k] = netejar_peu_yoast(normalitzar_toponim_palma(dades[k])).strip()
    return dades


def preparar_imatge_bsky(img_candidates):
    for img_url in img_candidates[:5]:
        if not img_url:
            continue
        try:
            r = descarregar_amb_reintents(img_url, max_intents=2)
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            if img.width < 250 or img.height < 180:
                continue
            if img.width > 1200:
                nou_alt = int(img.height * (1200 / float(img.width)))
                img = img.resize((1200, nou_alt), Image.Resampling.LANCZOS)

            for qualitat in (84, 72, 60):
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=qualitat, optimize=True)
                dades = buf.getvalue()
                if len(dades) <= 900 * 1024:
                    return dades
        except Exception as e:
            print(f"  Avís preparant imatge ({img_url[:70]}): {e}")
    return None


def extreure_facets_hashtags_bsky(text):
    facets = []
    for m in re.finditer(r"(?:^|\s)(#[A-Za-zÀ-ÿ0-9_]+)", text):
        tag_complet = m.group(1)
        tag_sense_coixinet = tag_complet[1:]
        inici_char = m.start(1)
        fi_char = m.end(1)
        byte_start = len(text[:inici_char].encode("utf-8"))
        byte_end = len(text[:fi_char].encode("utf-8"))
        facets.append({
            "index": {
                "byteStart": byte_start,
                "byteEnd": byte_end,
            },
            "features": [
                {
                    "$type": "app.bsky.richtext.facet#tag",
                    "tag": tag_sense_coixinet,
                }
            ],
        })
    return facets


def retallar_text_bsky(text, maxim=290):
    text = re.sub(r"https?://\S+", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    if len(text) <= maxim:
        return text
    tallat = text[:maxim - 1].rsplit(" ", 1)[0]
    if tallat.endswith("#"):
        tallat = tallat[:-1].strip()
    return f"{tallat}…"


def iniciar_sessio_bsky():
    r = requests.post(
        "https://bsky.social/xrpc/com.atproto.server.createSession",
        json={"identifier": BSKY_HANDLE, "password": BSKY_APP_PASSWORD},
        timeout=20
    )
    r.raise_for_status()
    dades = r.json()
    return dades["did"], dades["accessJwt"]


def publicar_a_bsky(post, text_bsky, did, jwt):
    text_final = retallar_text_bsky(text_bsky, maxim=290)
    facets = extreure_facets_hashtags_bsky(text_final)
    headers_auth = {"Authorization": f"Bearer {jwt}"}

    thumb_blob = None
    img_bytes = preparar_imatge_bsky(post["img_candidates"])
    if img_bytes:
        r_blob = requests.post(
            "https://bsky.social/xrpc/com.atproto.repo.uploadBlob",
            headers={**headers_auth, "Content-Type": "image/jpeg"},
            data=img_bytes,
            timeout=25
        )
        if r_blob.status_code == 200:
            thumb_blob = r_blob.json().get("blob")

    external_card = {
        "uri": post["link"],
        "title": post["titol"][:250],
        "description": netejar_peu_yoast(post["resum"])[:300],
    }
    if thumb_blob:
        external_card["thumb"] = thumb_blob

    record = {
        "$type": "app.bsky.feed.post",
        "text": text_final,
        "langs": ["ca"],
        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "embed": {
            "$type": "app.bsky.embed.external",
            "external": external_card,
        },
    }
    if facets:
        record["facets"] = facets

    r_post = requests.post(
        "https://bsky.social/xrpc/com.atproto.repo.createRecord",
        headers={**headers_auth, "Content-Type": "application/json"},
        json={
            "repo": did,
            "collection": "app.bsky.feed.post",
            "record": record,
        },
        timeout=25
    )
    r_post.raise_for_status()
    print(f"  [BSKY] Publicat: {post['titol']} (Imatge: {'Sí' if thumb_blob else 'No'})")


def publicar_a_facebook(post, text_facebook):
    text_net = re.sub(r"https?://\S+", "", text_facebook).strip()
    r = requests.post(
        f"https://graph.facebook.com/{FB_PAGE_ID}/feed",
        data={
            "message": text_net,
            "link": post["link"],
            "access_token": FB_PAGE_TOKEN,
        },
        timeout=25
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Facebook API ({r.status_code}): {r.text[:250]}")
    print(f"  [FACEBOOK] Publicat: {post['titol']} (ID: {r.json().get('id', 'OK')})")


def publicar_a_threads(post, text_threads):
    text_net = re.sub(r"https?://\S+", "", text_threads).strip()
    if len(text_net) > 480:
        text_net = text_net[:479].rsplit(" ", 1)[0] + "…"

    base_url = f"https://graph.threads.net/v1.0/{THREADS_USER_ID}"
    r_create = requests.post(
        f"{base_url}/threads",
        data={
            "media_type": "TEXT",
            "text": text_net,
            "link_attachment": post["link"],
            "access_token": THREADS_TOKEN,
        },
        timeout=25,
    )
    if r_create.status_code not in (200, 201):
        raise RuntimeError(f"Threads crear contenidor ({r_create.status_code}): {r_create.text[:250]}")

    creation_id = r_create.json().get("id")
    if not creation_id:
        raise RuntimeError(f"Threads no ha retornat creation_id: {r_create.text[:250]}")

    time.sleep(5)

    r_pub = requests.post(
        f"{base_url}/threads_publish",
        data={
            "creation_id": creation_id,
            "access_token": THREADS_TOKEN,
        },
        timeout=25,
    )
    if r_pub.status_code not in (200, 201):
        raise RuntimeError(f"Threads publicar ({r_pub.status_code}): {r_pub.text[:250]}")

    print(f"  [THREADS] Publicat: {post['titol']} (ID: {r_pub.json().get('id', 'OK')})")


def executar_difusio():
    bsky_actiu = bool(BSKY_HANDLE and BSKY_APP_PASSWORD)
    fb_actiu = bool(FB_PAGE_ID and FB_PAGE_TOKEN)
    threads_actiu = bool(THREADS_USER_ID and THREADS_TOKEN)

    if not (bsky_actiu or fb_actiu or threads_actiu):
        print("Cap xarxa social configurada als Secrets. Sortint.")
        return

    registre = carregar_registre()
    publicats_bsky = {str(x) for x in registre["bsky"]}
    publicats_fb = {str(x) for x in registre["facebook"]}
    publicats_threads = {str(x) for x in registre["threads"]}

    posts = obtenir_posts_recents()
    pendents = []
    for p in posts:
        pid = str(p["id"])
        plink = p["link"]
        falta_bsky = bsky_actiu and pid not in publicats_bsky and plink not in publicats_bsky
        falta_fb = fb_actiu and pid not in publicats_fb and plink not in publicats_fb
        falta_threads = threads_actiu and pid not in publicats_threads and plink not in publicats_threads
        if falta_bsky or falta_fb or falta_threads:
            pendents.append(p)

    if not pendents:
        print("No hi ha notícies noves pendents de difondre.")
        return

    did_bsky, jwt_bsky = (None, None)
    if bsky_actiu and any(str(p["id"]) not in publicats_bsky and p["link"] not in publicats_bsky for p in pendents):
        did_bsky, jwt_bsky = iniciar_sessio_bsky()

    comptador = 0
    for post in pendents:
        if comptador >= MAX_POSTS_PER_TANDA:
            break
        try:
            completar_dades_des_de_web(post)
            if not post["titol"]:
                continue

            pid = str(post["id"])
            plink = post["link"]
            print(f"\nPreparant difusió per a: [{pid}] {post['titol']}")
            copies = redactar_copies_xarxes(post)

            if bsky_actiu and pid not in publicats_bsky and plink not in publicats_bsky:
                try:
                    publicar_a_bsky(post, copies.get("text_bsky", post["titol"]), did_bsky, jwt_bsky)
                    registre["bsky"].append(post["id"])
                    publicats_bsky.add(pid)
                except Exception as e_bsky:
                    print(f"  Error a Bluesky ({post['id']}): {e_bsky}")

            if fb_actiu and pid not in publicats_fb and plink not in publicats_fb:
                try:
                    publicar_a_facebook(post, copies.get("text_facebook", post["titol"]))
                    registre["facebook"].append(post["id"])
                    publicats_fb.add(pid)
                except Exception as e_fb:
                    print(f"  Error a Facebook ({post['id']}): {e_fb}")

            if threads_actiu and pid not in publicats_threads and plink not in publicats_threads:
                try:
                    publicar_a_threads(post, copies.get("text_threads", post["titol"]))
                    registre["threads"].append(post["id"])
                    publicats_threads.add(pid)
                except Exception as e_th:
                    print(f"  Error a Threads ({post['id']}): {e_th}")

            comptador += 1
            time.sleep(3)
        except Exception as e:
            print(f"  Error difonent entrada {post['id']}: {e}")

    desar_registre(registre)
    print(f"\nDifusió completada. Entrades compartides en aquesta tanda: {comptador}")


if __name__ == "__main__":
    executar_difusio()
