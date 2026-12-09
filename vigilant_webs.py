import os
import re
import io
import json
import time
import hashlib
from urllib.parse import urljoin, urlparse, parse_qs, parse_qsl, urlencode, urlunparse
from datetime import datetime
import urllib3
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from PIL import Image, ImageFilter, ImageEnhance
from google import genai
from google.genai import types

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- CONFIGURACIÓ ---
ESTAT_PUBLICACIO = "publish"  # Canvia a "draft" si prefereixes revisar-les abans de publicar
FITXER_REGISTRE_URLS = "urls_vigilades.json"
MAX_NOTICIES_PER_EXECUCIO = 12
MAX_MIDA_IMATGE_PX = 1200

# Llista de pàgines de notícies, agendes o convocatòries a vigilar cada matí i tarda
FONTS_WEB = [
    {
        "nom": "Consell de Mallorca - Cultura",
        "url_llistat": "https://www.conselldemallorca.es/cultura",
        "paraules_url": ["/content/", "assetentryid", "/noticia", "/actualitat"],
    },
    {
        "nom": "Teatre Principal de Palma",
        "url_llistat": "https://www.teatreprincipal.com/ca/programacio",
        "paraules_url": ["/espectacle/", "/obra/", "/programacio/"],
    },
    {
        "nom": "Es Baluard Museu",
        "url_llistat": "https://www.esbaluard.org/exposicions/",
        "paraules_url": ["/exposicions/", "/activitats/"],
    },
    {
        "nom": "Institut d'Estudis Baleàrics (IEB)",
        "url_llistat": "https://www.iebalearics.org/ca/noticies/",
        "paraules_url": ["/noticies/", "/noticia/"],
    },
]
# --------------------

MODELS_CLASSIFICACIO = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-3.5-pro", "gemini-3.5-flash", "gemini-3.5-flash-lite"]

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
}

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

PARAULES_URL_IGNORAR = (
    "instagram.com", "facebook.com", "twitter.com", "x.com", "youtube.com",
    "linkedin.com", "whatsapp.com", "mailto:", "tel:", "javascript:",
    "cookies", "privacitat", "privacidad", "avis-legal", "aviso-legal",
    "seu-electronica", "sede-electronica", "login", "cercador", "buscar"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "footer", "header",
    "escudo", "escut", "banner", "marca-consell", "placeholder", "default", "avatar", "qr"
)

PARAMETRES_RASTREIG = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "_com_liferay_asset_publisher_web_portlet_AssetPublisherPortlet_INSTANCE_qELvW1t0wwOd_redirect"
}


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def netejar_url(url):
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        query_neta = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if k.lower() not in PARAMETRES_RASTREIG and not k.endswith("_redirect")
        ]
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path.rstrip("/") or "/",
            parsed.params,
            urlencode(query_neta),
            ""
        ))
    except Exception:
        return url.strip()


def peticio_http(url, timeout=22):
    try:
        return requests.get(url, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True, verify=True)
    except requests.exceptions.SSLError:
        return requests.get(url, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True, verify=False)


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=30):
    headers = {"User-Agent": BROWSER_HEADERS["User-Agent"]}
    endpoints = [f"{WP_BASE_URL}{ruta}", f"{WP_ALT_BASE_URL}{ruta}"]
    ultim_error = None
    for endpoint in endpoints:
        for intent in range(3):
            try:
                files_actual = None
                if files:
                    nom_f, bytes_f, mime_f = files
                    files_actual = {"file": (nom_f, io.BytesIO(bytes_f), mime_f)}
                r = requests.request(
                    method=metode,
                    url=endpoint,
                    headers=headers,
                    params=params,
                    json=json_data,
                    files=files_actual,
                    data=data_form,
                    auth=WP_AUTH,
                    timeout=timeout,
                )
                if r.status_code == 429:
                    time.sleep(15 * (intent + 1))
                    continue
                if r.status_code >= 500:
                    time.sleep(4)
                    continue
                return r
            except Exception as e:
                ultim_error = e
                time.sleep(3)
    if ultim_error:
        raise ultim_error
    return None


def generar_amb_fallback(models, contents, config):
    ultim_error = None
    for model_name in models:
        try:
            resp = client.models.generate_content(model=model_name, contents=contents, config=config)
            return resp, model_name
        except Exception as e:
            if any(c in str(e) for c in ("404", "NOT_FOUND", "503", "UNAVAILABLE")):
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


def carregar_registre_urls():
    if os.path.exists(FITXER_REGISTRE_URLS):
        try:
            with open(FITXER_REGISTRE_URLS, "r", encoding="utf-8") as f:
                dades = json.load(f)
                if isinstance(dades, list):
                    return dades
        except Exception:
            pass
    return []


def desar_registre_urls(llista):
    with open(FITXER_REGISTRE_URLS, "w", encoding="utf-8") as f:
        json.dump(llista[-1500:], f, ensure_ascii=False, indent=2)


def obtenir_entrades_recents_wp():
    entrades = []
    try:
        for estat in ("publish", "draft"):
            r = peticio_wp("GET", "/posts", params={"per_page": 45, "status": estat}, timeout=20)
            if r is not None and r.status_code == 200:
                for p in r.json():
                    t = BeautifulSoup(p.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    if t:
                        entrades.append(t)
    except Exception:
        pass
    return entrades


def _convertir_vertical_a_rectangular(img_rgb, ample_obj=1200, alt_obj=900):
    w, h = img_rgb.size
    escala_fons = max(ample_obj / float(w), alt_obj / float(h))
    fons = img_rgb.resize((int(w * escala_fons), int(h * escala_fons)), Image.Resampling.LANCZOS)
    left = max((fons.width - ample_obj) // 2, 0)
    top = max((fons.height - alt_obj) // 2, 0)
    fons = fons.crop((left, top, left + ample_obj, top + alt_obj))
    fons = fons.filter(ImageFilter.GaussianBlur(radius=28))
    fons = ImageEnhance.Brightness(fons).enhance(0.76)

    escala_davant = min((alt_obj - 72) / float(h), (ample_obj - 80) / float(w))
    davant = img_rgb.resize((int(w * escala_davant), int(h * escala_davant)), Image.Resampling.LANCZOS)
    fons.paste(davant, ((ample_obj - davant.width) // 2, (alt_obj - davant.height) // 2))
    return fons


def validar_imatge(dades_bytes, nom_ref=""):
    if not dades_bytes or len(dades_bytes) < 9 * 1024:
        return None
    if any(p in (nom_ref or "").lower() for p in PARAULES_IMATGE_IGNORAR):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        w, h = img.size
        if w < 240 or h < 180:
            return None
        ratio = w / float(h)
        if ratio > 2.8 or ratio < 0.30:
            return None

        if img.mode in ("RGBA", "LA", "P"):
            fons = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            fons.paste(rgba, mask=rgba.split()[3])
            img_rgb = fons
        else:
            img_rgb = img.convert("RGB")

        if ratio < 0.85:
            img_final = _convertir_vertical_a_rectangular(img_rgb, MAX_MIDA_IMATGE_PX, 900)
        else:
            img_final = img_rgb
            if img_final.width > MAX_MIDA_IMATGE_PX or img_final.height > MAX_MIDA_IMATGE_PX:
                img_final.thumbnail((MAX_MIDA_IMATGE_PX, MAX_MIDA_IMATGE_PX), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img_final.save(buf, format="JPEG", quality=88, optimize=True)
        dades = buf.getvalue()
        return {
            "bytes": dades,
            "ext": "jpg",
            "mime": "image/jpeg",
            "ample": img_final.width,
            "alt": img_final.height,
            "area_orig": w * h,
            "nativa_horitzontal": ratio >= 0.88,
            "hash": hashlib.md5(dades).hexdigest(),
        }
    except Exception:
        return None


def descobrir_enllacos_nous(font_cfg, urls_vistos_set):
    url_base = font_cfg["url_llistat"]
    domini_base = urlparse(url_base).netloc.lower()
    filtres_ruta = [p.lower() for p in font_cfg.get("paraules_url", [])]
    enllacos = []

    try:
        r = peticio_http(url_base, timeout=22)
        if r.status_code != 200:
            print(f"  Avís HTTP {r.status_code} llegint {url_base}")
            return []

        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["nav", "footer", "header"]):
            tag.decompose()

        for a in soup.find_all("a", href=True):
            href_abs = urljoin(url_base, a["href"].strip())
            href_net = netejar_url(href_abs)
            low = href_net.lower()

            if not href_net.startswith(("http://", "https://")):
                continue
            if urlparse(href_net).netloc.lower() != domini_base:
                continue
            if href_net.rstrip("/") == url_base.rstrip("/"):
                continue
            if any(bad in low for bad in PARAULES_URL_IGNORAR):
                continue
            if filtres_ruta and not any(f in low for f in filtres_ruta):
                continue
            if href_net in urls_vistos_set or href_net in enllacos:
                continue

            enllacos.append(href_net)
    except Exception as e:
        print(f"  Error explorant {font_cfg['nom']}: {e}")

    return enllacos[:10]


def extreure_contingut_pagina(url):
    r = peticio_http(url, timeout=22)
    if r.status_code != 200:
        return "", None

    ctype = (r.headers.get("Content-Type") or "").lower()
    if "application/pdf" in ctype or url.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(r.content))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:12]).strip()
        return text[:14000], None

    soup = BeautifulSoup(r.text, "html.parser")
    meta_imgs = []
    for prop in (("property", "og:image"), ("name", "twitter:image")):
        tag = soup.find("meta", attrs={prop[0]: prop[1]})
        if tag and tag.get("content"):
            meta_imgs.append(urljoin(url, tag["content"].strip()))

    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
        tag.decompose()

    parsed = urlparse(url)
    asset_id = (parse_qs(parsed.query).get("p_r_p_assetEntryId") or [""])[0]
    contenidor = None
    if asset_id.isdigit() and soup.find(id=asset_id):
        contenidor = soup.find(id=asset_id).find_parent(class_=re.compile(r"asset-full-content|portlet-body"))

    if not contenidor:
        for sel in (".asset-full-content", ".node__content", ".journal-content-article", ".entry-content", "article", "main"):
            bloc = soup.select_one(sel)
            if bloc and len(bloc.get_text(strip=True)) > 150:
                contenidor = bloc
                break
    contenidor = contenidor or soup.body or soup

    candidates_img = []
    for img in contenidor.find_all("img"):
        src = (img.get("data-src") or img.get("data-lazy-src") or img.get("src") or "").strip()
        if src and not src.startswith("data:"):
            candidates_img.append(urljoin(url, src))
    candidates_img.extend(meta_imgs)

    imatges_valides = []
    for u_img in dict.fromkeys(candidates_img):
        try:
            ri = peticio_http(u_img, timeout=14)
            if ri.status_code == 200:
                im_ok = validar_imatge(ri.content, u_img)
                if im_ok:
                    imatges_valides.append(im_ok)
                    if len(imatges_valides) >= 3:
                        break
        except Exception:
            pass

    imatges_valides.sort(key=lambda x: (x["nativa_horitzontal"], x["area_orig"]), reverse=True)
    millor_imatge = imatges_valides[0] if imatges_valides else None

    linies = [l.strip() for l in contenidor.get_text("\n", strip=True).splitlines() if len(l.strip()) > 2]
    return "\n".join(linies)[:14000], millor_imatge


def redactar_amb_gemini(font_nom, url_origen, text_pagina, entrades_wp):
    if len(re.findall(r"\b\w+\b", text_pagina)) < 60:
        return None

    entrades_str = "\n".join(f"- {t}" for t in entrades_wp[:50])
    prompt_f1 = f"""
Analitza aquesta pàgina extreta automàticament de **{font_nom}** ({url_origen}).
Determina si és una notícia, convocatòria o acte cultural rellevant per a Mallorca (o amb artistes/institucions de Mallorca) i que NO estigui duplicada amb aquestes entrades recents d'UEP! Mallorca:
{entrades_str}

Retorna EXCLUSIVAMENT JSON vàlid:
{{
  "publicar": true,
  "motiu": "",
  "categoria_slug": "cultura",
  "titol": "Titular periodístic en català de màx. 60 caràcters (mai Palma de Mallorca)",
  "frase_clau": "Frase clau SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de màx. 140 caràcters",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "esdeveniment_data_iso": "",
  "esdeveniment_hora_iso": "",
  "esdeveniment_lloc": ""
}}
"""
    resp1, _ = generar_amb_fallback(
        MODELS_CLASSIFICACIO,
        [f"URL: {url_origen}\n\n{text_pagina[:12000]}"],
        types.GenerateContentConfig(
            system_instruction=prompt_f1,
            temperature=0.2,
            response_mime_type="application/json",
        )
    )
    meta = json.loads(re.sub(r"^```json\s*|\s*```$", "", (resp1.text or "").strip(), flags=re.IGNORECASE))
    if not meta.get("publicar"):
        print(f"  -> Descartada ({meta.get('motiu', 'Sense interès cultural')})")
        return None

    prompt_f2 = f"""
Actua com a periodista cultural del diari digital UEP! Mallorca.
Redacta una notícia en català rigorosa, clara i fluida a partir EXCLUSIVAMENT del text proporcionat, amb piràmide invertida i les 5W al primer paràgraf.
- Zero palla retòrica i zero dades inventades.
- Escriu SEMPRE "Palma" (prohibit "Palma de Mallorca").
- Retorna NOMÉS HTML net (<p>, <h2>, <strong>) sense titular H1 ni imatges.
- Inclou un sol enllaç HTML net cap a la font oficial (<a href="{url_origen}" target="_blank" rel="noopener noreferrer">Més informació a {font_nom}</a>) integrat de manera natural.
- Afegeix <h2>Dades pràctiques</h2> amb <ul><li>...</li></ul> NOMÉS si hi ha més d'un dia, més d'un horari o diversos actes programats.
"""
    resp2, _ = generar_amb_fallback(
        MODELS_REDACCIO,
        [f"FONT: {font_nom} ({url_origen})\n\n{text_pagina[:12000]}"],
        types.GenerateContentConfig(system_instruction=prompt_f2, temperature=0.25)
    )
    meta["contingut_html"] = normalitzar_toponim_palma((resp2.text or "").strip())
    return meta


def publicar_a_wordpress(article, imatge):
    titol = normalitzar_toponim_palma(article["titol"].strip())
    metadesc = normalitzar_toponim_palma(article["metadescripcio"].strip())
    contingut = re.sub(r"^```html\s*|\s*```$", "", article["contingut_html"], flags=re.IGNORECASE).strip()

    cat_ids = []
    for slug in (article.get("categoria_slug", "cultura"), "cultura"):
        rc = peticio_wp("GET", "/categories", params={"slug": slug}, timeout=15)
        if rc is not None and rc.status_code == 200 and rc.json():
            cat_ids = [rc.json()[0]["id"]]
            break

    media_id = None
    if imatge:
        slug_img = re.sub(r"[^a-z0-9]+", "-", titol.lower()).strip("-")[:45] or "web-uep"
        rm = peticio_wp(
            "POST",
            "/media",
            files=(f"{slug_img}.jpg", imatge["bytes"], "image/jpeg"),
            data_form={"title": titol, "alt_text": titol},
            timeout=35,
        )
        if rm is not None and rm.status_code in (200, 201):
            media_id = rm.json().get("id")

    payload = {
        "title": titol,
        "content": contingut,
        "excerpt": metadesc,
        "status": ESTAT_PUBLICACIO,
        "categories": cat_ids,
        "meta": {
            "_yoast_wpseo_focuskw": article.get("frase_clau", ""),
            "_yoast_wpseo_metadesc": metadesc,
        },
    }
    if media_id:
        payload["featured_media"] = int(media_id)
        payload["meta"]["_thumbnail_id"] = str(int(media_id))

    ev_data = article.get("esdeveniment_data_iso", "").replace("-", "")
    ev_hora = article.get("esdeveniment_hora_iso", "")
    ev_lloc = normalitzar_toponim_palma(article.get("esdeveniment_lloc", ""))
    if ev_data or ev_hora or ev_lloc:
        payload["acf"] = {"data": ev_data, "hora": ev_hora, "lloc": ev_lloc}

    rp = peticio_wp("POST", "/posts", json_data=payload, timeout=30)
    rp.raise_for_status()
    print(f"  -> Publicada ({ESTAT_PUBLICACIO}): [{titol}] ID {rp.json().get('id')}")


def executar_vigilancia():
    urls_vistos = carregar_registre_urls()
    set_vistos = set(urls_vistos)
    entrades_wp = obtenir_entrades_recents_wp()
    publicades = 0

    for font in FONTS_WEB:
        if publicades >= MAX_NOTICIES_PER_EXECUCIO:
            break
        print(f"\nRevisant font: {font['nom']} ({font['url_llistat']})")
        noves_urls = descobrir_enllacos_nous(font, set_vistos)
        print(f"  Enllaços nous detectats: {len(noves_urls)}")

        for url in noves_urls:
            if publicades >= MAX_NOTICIES_PER_EXECUCIO:
                break
            print(f"  Analitzant: {url}")
            try:
                text_pag, imatge = extreure_contingut_pagina(url)
                article = redactar_amb_gemini(font["nom"], url, text_pag, entrades_wp)
                if article:
                    publicar_a_wordpress(article, imatge)
                    entrades_wp.insert(0, article["titol"])
                    publicades += 1
            except Exception as e:
                print(f"  Error processant {url}: {e}")

            urls_vistos.append(url)
            set_vistos.add(url)
            time.sleep(2)

    desar_registre_urls(urls_vistos)
    print(f"\nVigilància completada. Notícies noves publicades: {publicades}")


if __name__ == "__main__":
    executar_vigilancia()
