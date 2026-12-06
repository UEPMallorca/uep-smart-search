import os
import re
import io
import json
import time
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup
from PIL import Image
from google import genai
from google.genai import types

# --- CONFIGURACIÓ ---
HORES_ENRERE_POSTS = 24
MAX_POSTS_PER_TANDA = 2
FITXER_REGISTRE_XARXES = "xarxes_publicades.json"
MODELS_REDACCIO = ["gemini-2.5-pro", "gemini-3.5-flash", "gemini-2.5-flash"]

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_USER = (os.environ.get("WP_USER") or "").strip()
WP_APP_PASSWORD = (os.environ.get("WP_APP_PASSWORD") or "").strip()
WP_AUTH = (WP_USER, WP_APP_PASSWORD) if (WP_USER and WP_APP_PASSWORD) else None

BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

BSKY_HANDLE = (os.environ.get("BSKY_HANDLE") or "").strip().lstrip("@")
BSKY_APP_PASSWORD = (os.environ.get("BSKY_APP_PASSWORD") or "").strip()

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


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
    raise ultim_error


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


def peticio_wp_get(ruta, params=None):
    headers = {
        "User-Agent": BROWSER_UA,
        "Accept": "application/json",
    }
    endpoints = [f"{WP_BASE_URL}{ruta}", f"{WP_ALT_BASE_URL}{ruta}"]
    ultim_error = None

    for endpoint in endpoints:
        for intent in range(3):
            try:
                r = requests.get(
                    endpoint,
                    headers=headers,
                    params=params,
                    auth=WP_AUTH,
                    timeout=25
                )
                if r.status_code == 429:
                    espera = int(r.headers.get("Retry-After", 15 * (intent + 1)))
                    espera = min(max(espera, 10), 45)
                    print(f"  Avís límit de peticions WP (429). Esperant {espera}s abans de reintentar...")
                    time.sleep(espera)
                    continue
                r.raise_for_status()
                return r.json()
            except Exception as e:
                ultim_error = e
                time.sleep(3)
    raise ultim_error


def obtenir_url_imatge_wp(media_id):
    if not media_id:
        return ""
    try:
        media_obj = peticio_wp_get(f"/media/{int(media_id)}")
        sizes = media_obj.get("media_details", {}).get("sizes", {})
        if "large" in sizes:
            return sizes["large"].get("source_url", "")
        if "medium_large" in sizes:
            return sizes["medium_large"].get("source_url", "")
        return media_obj.get("source_url", "")
    except Exception as e:
        print(f"  Avís obtenint URL d'imatge {media_id}: {e}")
        return ""


def obtenir_posts_recents_wp():
    des_de_utc = (datetime.now(timezone.utc) - timedelta(hours=HORES_ENRERE_POSTS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    dades_posts = peticio_wp_get(
        "/posts",
        params={
            "status": "publish",
            "per_page": 10,
            "after": des_de_utc,
            "orderby": "date",
            "order": "asc",
        }
    )
    posts = []
    for p in dades_posts:
        post_id = p.get("id")
        link = (p.get("link") or "").strip()
        titol = normalitzar_toponim_palma(
            BeautifulSoup(p.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
        )
        resum = normalitzar_toponim_palma(
            BeautifulSoup(p.get("excerpt", {}).get("rendered", ""), "html.parser").get_text(strip=True)
        )
        cos_net = normalitzar_toponim_palma(
            BeautifulSoup(p.get("content", {}).get("rendered", ""), "html.parser").get_text(" ", strip=True)
        )
        if not resum:
            resum = cos_net[:220]

        posts.append({
            "id": post_id,
            "link": link,
            "titol": titol,
            "resum": resum[:260],
            "cos": cos_net[:1800],
            "featured_media": p.get("featured_media") or 0,
            "img_url": "",
        })
    return posts


def redactar_copies_xarxes(post):
    prompt_sistema = """
Actua com a responsable de xarxes socials del diari cultural digital UEP! Mallorca.
Redacta un text en català per compartir aquesta notícia publicada al diari.

REGLES ESTRICTES:
- Idioma: Català correcte i natural, to periodístic proper i directe, sense adjectius buits ni sensacionalisme.
- Toponímia: Escriu SEMPRE "Palma" (PROHIBIT escriure "Palma de Mallorca").
- Prohibicions absolutes: NO escriguis mai fórmules com "Llegeix més", "Descobreix-ne més", "Més informació", "Fes clic", "A l'enllaç" ni posis la URL dins del text (l'enllaç ja va integrat a la targeta visual).
- Llargada per a Bluesky ("text_bsky"): Màxim 230 caràcters en total (incloent espais i 2 o 3 hashtags curts al final com #CulturaMallorca #Palma #Teatre #Música #Literatura #Cinema).
- Llargada per a Threads ("text_threads"): Màxim 240 caràcters amb 2 hashtags rellevants.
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
            dades[k] = normalitzar_toponim_palma(dades[k]).strip()
    return dades


def preparar_imatge_bsky(img_url):
    if not img_url:
        return None
    try:
        r = requests.get(img_url, headers={"User-Agent": BROWSER_UA}, timeout=20)
        if r.status_code != 200:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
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
        print(f"  Avís preparant imatge per a Bluesky: {e}")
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
    img_bytes = preparar_imatge_bsky(post["img_url"])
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
        "description": post["resum"][:300],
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


def executar_difusio():
    bsky_actiu = bool(BSKY_HANDLE and BSKY_APP_PASSWORD)
    if not bsky_actiu:
        print("Cap xarxa social configurada als Secrets. Sortint.")
        return

    registre = carregar_registre()
    publicats_bsky = set(registre["bsky"])

    posts = obtenir_posts_recents_wp()
    print(f"Entrades publicades a WordPress en les darreres {HORES_ENRERE_POSTS} hores: {len(posts)}")

    pendents = [p for p in posts if bsky_actiu and p["id"] not in publicats_bsky]
    if not pendents:
        print("No hi ha notícies noves pendents de difondre.")
        return

    did_bsky, jwt_bsky = iniciar_sessio_bsky()
    comptador = 0

    for post in pendents:
        if comptador >= MAX_POSTS_PER_TANDA:
            break
        print(f"\nPreparant difusió per a: [{post['id']}] {post['titol']}")
        try:
            if post["featured_media"]:
                post["img_url"] = obtenir_url_imatge_wp(post["featured_media"])

            copies = redactar_copies_xarxes(post)
            if bsky_actiu and post["id"] not in publicats_bsky:
                publicar_a_bsky(post, copies.get("text_bsky", post["titol"]), did_bsky, jwt_bsky)
                registre["bsky"].append(post["id"])
                publicats_bsky.add(post["id"])

            comptador += 1
            time.sleep(3)
        except Exception as e:
            print(f"  Error difonent entrada {post['id']}: {e}")

    desar_registre(registre)
    print(f"\nDifusió completada. Entrades compartides en aquesta tanda: {comptador}")


if __name__ == "__main__":
    executar_difusio()
