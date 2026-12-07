import os
import re
import io
import json
import time
import hashlib
import zipfile
import imaplib
import email
from email.header import decode_header
from email.utils import parseaddr
from urllib.parse import urljoin, urlparse, parse_qs, parse_qsl, urlencode, urlunparse
from datetime import datetime, timedelta
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from docx import Document
from PIL import Image, ImageFilter, ImageEnhance
from google import genai
from google.genai import types

# --- CONFIGURACIÓ ---
ESTAT_PUBLICACIO = "publish"
DIES_ENRERE_CORREUS = 2
FITXER_REGISTRE = "correus_processats.json"
MAX_CORREUS_PER_EXECUCIO = 20
IGNORAR_REGISTRE = os.environ.get("IGNORAR_REGISTRE", "false").lower() == "true"
MAX_MIDA_IMATGE_PX = 1200
MIN_PARAULES_ARTICLE = 320
# --------------------

MODELS_CLASSIFICACIO = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-3.5-pro", "gemini-3.5-flash", "gemini-3.5-flash-lite"]

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

IMAP_HOST = os.environ["IMAP_HOST"]
IMAP_USER = os.environ["IMAP_USER"]
IMAP_PASSWORD = os.environ["IMAP_PASSWORD"]

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

DOMINIS_ENLLAC_IGNORAR = (
    "instagram.com", "facebook.com", "twitter.com", "x.com", "youtube.com",
    "youtu.be", "tiktok.com", "linkedin.com", "whatsapp.com", "t.me",
    "maps.google", "goo.gl", "google.com/maps", "mailchimp.com", "list-manage.com",
    "aepd.es", "boe.es", "w3.org", "schemas.microsoft.com"
)

DOMINIS_CORREU_GENERIC = (
    "gmail.com", "googlemail.com", "hotmail.com", "hotmail.es", "outlook.com",
    "outlook.es", "live.com", "msn.com", "yahoo.com", "yahoo.es", "icloud.com",
    "me.com", "mac.com", "telefonica.net", "ono.com", "orange.es", "vodafone.es",
    "movistar.es", "proton.me", "protonmail.com", "gmx.es", "gmx.com", "aol.com", "zoho.com"
)

PARAULES_ENLLAC_IGNORAR = (
    "unsubscribe", "baixa", "baja", "privacidad", "privacitat", "privacy",
    "cookies", "aviso-legal", "avis-legal", "legal", "gestionar-suscripcion",
    "proteccion-datos", "proteccio-dades", "webversion", "view-email",
    "ver-online", "browser", "mirror", "preferencias", "suscripcion"
)

TEXTOS_ENLLAC_IGNORAR = (
    "haz clic aquí", "clic aquí", "fes clic aquí", "ver en el navegador",
    "veure al navegador", "versión web", "versió web", "darse de baja",
    "donar-se de baixa", "política de privacidad", "aviso legal"
)

TEXTOS_ENLLAC_PRIORITARIS = (
    "ver libro", "veure llibre", "ver selección", "veure selecció",
    "más información", "més informació", "aquí", "nota de prensa", "nota de premsa",
    "llegir", "leer", "web", "pàgina web", "sitio web", "entrades", "entradas"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "signature", "firma",
    "footer", "header", "capcalera", "cabecera", "pie", "peu", "escudo", "escut",
    "banner", "franja", "separador", "divider", "bullet", "fletxa", "flecha", "arrow",
    "marca-consell", "placeholder", "default", "avatar", "spinner", "loading", "qr"
)

PARAMETRES_RASTREIG = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "mc_cid", "mc_eid", "fbclid", "gclid", "_hsenc", "_hsmi"
}


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def comptar_paraules_html(html):
    if not html:
        return 0
    text_net = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return len(re.findall(r"\b\w+\b", text_net))


def netejar_url_tracking(url):
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        query_neta = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if k.lower() not in PARAMETRES_RASTREIG
        ]
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(query_neta),
            parsed.fragment
        ))
    except Exception:
        return url.strip()


def extreure_web_del_remitent(remitent_capcalera):
    _, adreca = parseaddr(remitent_capcalera or "")
    if "@" not in adreca:
        return ""
    domini = adreca.split("@", 1)[1].strip().lower()
    if not domini or domini in DOMINIS_CORREU_GENERIC:
        return ""
    if any(domini.endswith(f".{gen}") for gen in DOMINIS_CORREU_GENERIC):
        return ""
    if domini.startswith("www."):
        return f"https://{domini}"
    return f"https://www.{domini}"


def generar_amb_fallback(models, contents, config):
    ultim_error = None
    for model_name in models:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config
            )
            return resp, model_name
        except Exception as e:
            err_str = str(e)
            if "404" in err_str or "NOT_FOUND" in err_str or "503" in err_str or "UNAVAILABLE" in err_str:
                print(f"  Avís: model {model_name} no disponible, provant següent...")
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=30):
    headers = {"User-Agent": BROWSER_UA}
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
                    espera = min(max(int(r.headers.get("Retry-After", 12 * (intent + 1))), 8), 40)
                    print(f"  Avís límit temporal WP (429) a {ruta}. Esperant {espera}s...")
                    ultim_error = RuntimeError(f"HTTP 429 a {endpoint}")
                    time.sleep(espera)
                    continue
                if r.status_code >= 500:
                    ultim_error = RuntimeError(f"HTTP {r.status_code} a {endpoint}")
                    time.sleep(4)
                    continue
                return r
            except Exception as e:
                ultim_error = e
                time.sleep(3)
    if ultim_error:
        raise ultim_error
    return None


def decodificar_capcalera(valor):
    if not valor:
        return ""
    parts = decode_header(valor)
    resultat = []
    for text, charset in parts:
        if isinstance(text, bytes):
            resultat.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            resultat.append(str(text))
    return "".join(resultat).strip()


def carregar_registre_processats():
    if os.path.exists(FITXER_REGISTRE):
        try:
            with open(FITXER_REGISTRE, "r", encoding="utf-8") as f:
                dades = json.load(f)
                if isinstance(dades, list):
                    return dades
                if isinstance(dades, dict):
                    return dades.get("ids", [])
        except Exception:
            pass
    return []


def desar_registre_processats(llista_ids):
    with open(FITXER_REGISTRE, "w", encoding="utf-8") as f:
        json.dump(llista_ids[-600:], f, ensure_ascii=False, indent=2)


def obtenir_entrades_recents_wp():
    entrades = []
    try:
        for estat in ("publish", "draft"):
            r = peticio_wp("GET", "/posts", params={"per_page": 45, "status": estat}, timeout=20)
            if r is not None and r.status_code == 200:
                for p in r.json():
                    t = BeautifulSoup(p.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    exc = BeautifulSoup(p.get("excerpt", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    if not exc:
                        exc = BeautifulSoup(p.get("content", {}).get("rendered", ""), "html.parser").get_text(strip=True)[:220]
                    if t:
                        entrades.append(f"{t} — {exc[:180]}")
    except Exception as e:
        print(f"Avís obtenint entrades recents de WP: {e}")
    return entrades


def _convertir_vertical_a_rectangular(img_rgb, ample_obj=1200, alt_obj=900):
    w, h = img_rgb.size
    escala_fons = max(ample_obj / float(w), alt_obj / float(h))
    fons = img_rgb.resize(
        (int(w * escala_fons), int(h * escala_fons)),
        Image.Resampling.LANCZOS
    )
    left = max((fons.width - ample_obj) // 2, 0)
    top = max((fons.height - alt_obj) // 2, 0)
    fons = fons.crop((left, top, left + ample_obj, top + alt_obj))
    fons = fons.filter(ImageFilter.GaussianBlur(radius=28))
    fons = ImageEnhance.Brightness(fons).enhance(0.76)

    marge_v = 36
    alt_util = alt_obj - (marge_v * 2)
    escala_davant = min(alt_util / float(h), (ample_obj - 80) / float(w))
    davant = img_rgb.resize(
        (int(w * escala_davant), int(h * escala_davant)),
        Image.Resampling.LANCZOS
    )

    pos_x = (ample_obj - davant.width) // 2
    pos_y = (alt_obj - davant.height) // 2
    fons.paste(davant, (pos_x, pos_y))
    return fons


def validar_imatge(dades_bytes, nom_referencia=""):
    if not dades_bytes or len(dades_bytes) < 9 * 1024:
        return None
    nom_low = (nom_referencia or "").lower()
    if any(p in nom_low for p in PARAULES_IMATGE_IGNORAR):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        ample_orig, alt_orig = img.size
        if ample_orig < 220 or alt_orig < 200:
            return None
        ratio = ample_orig / float(alt_orig)
        if ratio > 2.6 or ratio < 0.30:
            return None

        thumb_colors = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR).getcolors(maxcolors=256)
        if thumb_colors is not None and len(thumb_colors) < 22:
            return None

        era_horitzontal_o_quadrada = ratio >= 0.88
        area_orig = ample_orig * alt_orig

        if img.mode in ("RGBA", "LA", "P"):
            fons_blanc = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            fons_blanc.paste(rgba, mask=rgba.split()[3])
            img_rgb = fons_blanc
        else:
            img_rgb = img.convert("RGB")

        if ratio < 0.85:
            img_final = _convertir_vertical_a_rectangular(img_rgb, ample_obj=MAX_MIDA_IMATGE_PX, alt_obj=900)
        else:
            img_final = img_rgb
            if img_final.width > MAX_MIDA_IMATGE_PX or img_final.height > MAX_MIDA_IMATGE_PX:
                img_final.thumbnail((MAX_MIDA_IMATGE_PX, MAX_MIDA_IMATGE_PX), Image.Resampling.LANCZOS)

        ample, alt = img_final.size
        buf = io.BytesIO()
        img_final.save(buf, format="JPEG", quality=88, optimize=True)
        dades_finals = buf.getvalue()

        digest = hashlib.md5(dades_finals).hexdigest()
        return {
            "bytes": dades_finals,
            "ext": "jpg",
            "mime": "image/jpeg",
            "ample": ample,
            "alt": alt,
            "area_orig": area_orig,
            "nativa_horitzontal": era_horitzontal_o_quadrada,
            "hash": digest,
        }
    except Exception:
        return None


def _url_imatge_de_tag(img_tag, base_url=""):
    for attr in ("data-src", "data-lazy-src", "data-lazy", "data-original", "data-full-url", "src"):
        val = (img_tag.get(attr) or "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val) if base_url else val
    srcset = (img_tag.get("srcset") or img_tag.get("data-srcset") or "").strip()
    if srcset:
        parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
        if parts:
            ultima = parts[-1]
            if not ultima.startswith("data:"):
                return urljoin(base_url, ultima) if base_url else ultima
    return ""


def _descarregar_imatge_url(url, headers):
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code == 200:
            ctype = (r.headers.get("Content-Type") or "").lower()
            if ctype and not (ctype.startswith("image/") or "octet-stream" in ctype):
                return None
            return validar_imatge(r.content, url)
    except Exception:
        pass
    return None


def extreure_pdf_i_imatges(dades_bytes):
    textos = []
    imatges = []
    try:
        reader = PdfReader(io.BytesIO(dades_bytes))
        for page in reader.pages[:15]:
            t = page.extract_text() or ""
            if t.strip():
                textos.append(t.strip())
            try:
                for img_file in getattr(page, "images", []):
                    img_ok = validar_imatge(img_file.data, getattr(img_file, "name", ""))
                    if img_ok:
                        imatges.append(img_ok)
            except Exception:
                pass
    except Exception as e:
        print(f"Avís llegint PDF: {e}")
    return "\n\n".join(textos), imatges


def extreure_docx_i_imatges(dades_bytes):
    blocs = []
    imatges = []
    try:
        doc = Document(io.BytesIO(dades_bytes))
        for p in doc.paragraphs:
            if p.text.strip():
                blocs.append(p.text.strip())
        for table in doc.tables:
            for row in table.rows:
                celles = [c.text.strip() for c in row.cells if c.text.strip()]
                if celles:
                    blocs.append(" | ".join(celles))
    except Exception as e:
        print(f"Avís llegint text DOCX: {e}")

    try:
        with zipfile.ZipFile(io.BytesIO(dades_bytes)) as zf:
            for nom in zf.namelist():
                if nom.startswith("word/media/"):
                    img_ok = validar_imatge(zf.read(nom), nom)
                    if img_ok:
                        imatges.append(img_ok)
    except Exception as e:
        print(f"Avís extraient imatges DOCX: {e}")

    return "\n".join(blocs), imatges


def extreure_imatges_html(html_body):
    imatges = []
    if not html_body:
        return imatges
    soup = BeautifulSoup(html_body, "html.parser")
    headers = {"User-Agent": BROWSER_UA}
    urls_candidates = []

    for img_tag in soup.find_all("img"):
        u = _url_imatge_de_tag(img_tag)
        alt_text = img_tag.get("alt", "")
        if u and not any(p in f"{u} {alt_text}".lower() for p in PARAULES_IMATGE_IGNORAR):
            urls_candidates.append(u)

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if href.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
            urls_candidates.append(href)

    vistes = set()
    for u in urls_candidates:
        if u in vistes:
            continue
        vistes.add(u)
        img_ok = _descarregar_imatge_url(u, headers)
        if img_ok:
            print(f"  [IMG HTML] Trobada: {u[:80]} ({img_ok['ample']}x{img_ok['alt']} px)")
            imatges.append(img_ok)
        if len(imatges) >= 4:
            break
    return imatges


def extreure_enllacos_utils(html_body, text_body):
    candidates = []
    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            anchor_txt = a.get_text(" ", strip=True).lower()
            if any(t in anchor_txt for t in TEXTOS_ENLLAC_IGNORAR):
                continue
            if href.startswith(("http://", "https://")):
                low_href = href.lower()
                es_nota_profunda = any(
                    k in low_href for k in ("/content/", "assetentryid", "/noticia", "/actualitat", "/nota-premsa", "/cultura/")
                )
                es_prioritari = any(t in anchor_txt for t in TEXTOS_ENLLAC_PRIORITARIS)
                prioritat = 0 if es_nota_profunda else (1 if es_prioritari else 2)
                candidates.append((prioritat, href))
    if text_body:
        trobades = re.findall(r"https?://[^\s<>\"'\)\]]+", text_body)
        for u in trobades:
            low_u = u.lower()
            es_nota_profunda = any(
                k in low_u for k in ("/content/", "assetentryid", "/noticia", "/actualitat", "/nota-premsa", "/cultura/")
            )
            candidates.append((0 if es_nota_profunda else 3, u))

    candidates.sort(key=lambda x: x[0])

    netes = []
    vistes = set()
    for _, u in candidates:
        u_clean = netejar_url_tracking(u.rstrip(".,;:)"))
        low = u_clean.lower()
        if not u_clean or u_clean in vistes:
            continue
        if any(dom in low for dom in DOMINIS_ENLLAC_IGNORAR):
            continue
        if any(par in low for par in PARAULES_ENLLAC_IGNORAR):
            continue
        if low.split("?")[0].endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js")):
            continue
        vistes.add(u_clean)
        netes.append(u_clean)
    return netes[:4]


def _localitzar_contenidor_article(soup, url):
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    asset_id = (qs.get("p_r_p_assetEntryId") or [parsed.fragment or ""])[0].strip()
    if asset_id and asset_id.isdigit():
        anchor = soup.find(id=asset_id)
        if anchor:
            parent_asset = anchor.find_parent(class_=re.compile(r"asset-full-content|asset-abstract|portlet-body"))
            if parent_asset:
                return parent_asset

    full_liferay = soup.select_one(".asset-full-content")
    if full_liferay:
        return full_liferay

    for selector in (".journal-content-article", ".asset-content", ".entry-content", ".post-content", "article", "main"):
        bloc = soup.select_one(selector)
        if bloc and len(bloc.get_text(strip=True)) > 120:
            return bloc

    return soup.body or soup


def llegir_enllac_nota_premsa(url):
    headers = {"User-Agent": BROWSER_UA, "Referer": url}
    try:
        r = requests.get(url, headers=headers, timeout=20)
        if r.status_code != 200:
            return "", []
        soup = BeautifulSoup(r.text, "html.parser")
        imatges_web = []
        vistos_hash = set()

        def afegir_si_valida(img_url, origen):
            if not img_url or len(imatges_web) >= 3:
                return
            img_ok = _descarregar_imatge_url(img_url, headers)
            if img_ok and img_ok["hash"] not in vistos_hash:
                vistos_hash.add(img_ok["hash"])
                print(f"  [{origen}] Trobada: {img_url[:85]} ({img_ok['ample']}x{img_ok['alt']} px)")
                imatges_web.append(img_ok)

        meta_urls = []
        for prop in (("property", "og:image"), ("name", "twitter:image")):
            meta_img = soup.find("meta", attrs={prop[0]: prop[1]})
            if meta_img and meta_img.get("content"):
                u_meta = urljoin(url, meta_img["content"].strip())
                if not any(p in u_meta.lower() for p in PARAULES_IMATGE_IGNORAR):
                    meta_urls.append(u_meta)

        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        for lateral in soup.select(
            "[class*='sidebar'], [class*='lateral'], [id*='sidebar'], [class*='social'], "
            "[class*='related'], [class*='relacionad'], [class*='altres-noticies'], [class*='otras-noticias']"
        ):
            lateral.decompose()

        contenidor = _localitzar_contenidor_article(soup, url)

        candidates_web = []
        for img_tag in contenidor.find_all("img"):
            u = _url_imatge_de_tag(img_tag, base_url=url)
            alt_text = img_tag.get("alt", "")
            if u and not any(p in f"{u} {alt_text}".lower() for p in PARAULES_IMATGE_IGNORAR):
                candidates_web.append(u)

        for source_tag in contenidor.find_all("source"):
            srcset = (source_tag.get("srcset") or "").strip()
            if srcset:
                parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
                if parts:
                    u_src = urljoin(url, parts[-1])
                    if not any(p in u_src.lower() for p in PARAULES_IMATGE_IGNORAR):
                        candidates_web.append(u_src)

        for a_tag in contenidor.find_all("a", href=True):
            href = urljoin(url, a_tag["href"].strip())
            low = href.lower().split("?")[0]
            if low.endswith((".jpg", ".jpeg", ".png", ".webp")) or "/documents/" in low or "/image/journal/" in href.lower():
                if not any(p in low for p in PARAULES_IMATGE_IGNORAR):
                    candidates_web.append(href)

        for elem_bg in contenidor.find_all(style=re.compile(r"background-image", re.IGNORECASE)):
            m_bg = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem_bg.get("style", ""))
            if m_bg and m_bg.group(1):
                u_bg = urljoin(url, m_bg.group(1).strip())
                if not any(p in u_bg.lower() for p in PARAULES_IMATGE_IGNORAR):
                    candidates_web.append(u_bg)

        urls_vistes = set()
        for u in candidates_web:
            if u in urls_vistes:
                continue
            urls_vistes.add(u)
            afegir_si_valida(u, "IMG WEB article")
            if len(imatges_web) >= 3:
                break

        if not imatges_web:
            for u_meta in meta_urls:
                afegir_si_valida(u_meta, "IMG WEB meta fallback")
                if imatges_web:
                    break

        text = contenidor.get_text(separator="\n", strip=True)
        linies = [l.strip() for l in text.splitlines() if len(l.strip()) > 2]
        return "\n".join(linies)[:16000], imatges_web
    except Exception as e:
        print(f"Avís llegint enllaç {url}: {e}")
        return "", []


def parsejar_correu(raw_bytes):
    msg = email.message_from_bytes(raw_bytes)
    assumpte = decodificar_capcalera(msg.get("Subject"))
    remitent = decodificar_capcalera(msg.get("From"))
    web_remitent = extreure_web_del_remitent(remitent)
    data_str = msg.get("Date", "")
    message_id = (msg.get("Message-ID") or "").strip()

    text_pla = []
    text_html = []
    adjunts_text = []
    pdfs_escanejats = []
    imatges_adjunts = []
    imatges_inline_correu = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        content_type = (part.get_content_type() or "").lower()
        disposition = (part.get("Content-Disposition") or "").lower()
        content_id = (part.get("Content-ID") or "").strip()
        filename = decodificar_capcalera(part.get_filename() or "")
        filename_low = filename.lower()
        payload = part.get_payload(decode=True)
        if not payload:
            continue

        if content_type == "text/plain" and not filename:
            charset = part.get_content_charset() or "utf-8"
            text_pla.append(payload.decode(charset, errors="replace"))
        elif content_type == "text/html" and not filename:
            charset = part.get_content_charset() or "utf-8"
            text_html.append(payload.decode(charset, errors="replace"))
        elif content_type == "application/pdf" or filename_low.endswith(".pdf"):
            txt_pdf, imgs_pdf = extreure_pdf_i_imatges(payload)
            imatges_adjunts.extend(imgs_pdf)
            if len(txt_pdf.strip()) >= 80:
                adjunts_text.append(f"--- ADJUNT PDF ({filename or 'document.pdf'}) ---\n{txt_pdf[:16000]}")
            else:
                pdfs_escanejats.append(payload)
        elif (
            content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or filename_low.endswith(".docx")
        ):
            txt_doc, imgs_doc = extreure_docx_i_imatges(payload)
            imatges_adjunts.extend(imgs_doc)
            if txt_doc.strip():
                adjunts_text.append(f"--- ADJUNT WORD ({filename or 'document.docx'}) ---\n{txt_doc[:16000]}")
        elif content_type.startswith("image/"):
            img_ok = validar_imatge(payload, filename)
            if img_ok:
                es_inline_plantilla = (
                    "inline" in disposition
                    or bool(content_id)
                    or not filename
                    or re.match(r"^image\d+\.(png|jpe?g|gif)$", filename_low)
                )
                if es_inline_plantilla:
                    print(f"  [IMG INLINE CORREU] Detectada: '{filename or content_type}' ({img_ok['ample']}x{img_ok['alt']} px)")
                    imatges_inline_correu.append(img_ok)
                else:
                    print(f"  [IMG ADJUNT REAL] Trobada: '{filename}' ({img_ok['ample']}x{img_ok['alt']} px)")
                    imatges_adjunts.append(img_ok)

    cos_text = "\n".join(text_pla).strip()
    cos_html = "\n".join(text_html).strip()
    if not cos_text and cos_html:
        soup = BeautifulSoup(cos_html, "html.parser")
        cos_text = soup.get_text(separator="\n", strip=True)

    enllacos = extreure_enllacos_utils(cos_html, cos_text)
    textos_web = []
    imatges_web = []
    for u in enllacos:
        parsed_u = urlparse(u)
        if parsed_u.path in ("", "/") and not parsed_u.query:
            continue
        print(f"  Llegint enllaç extern del correu: {u}")
        txt_web, imgs_web = llegir_enllac_nota_premsa(u)
        if txt_web:
            textos_web.append(f"--- CONTINGUT ENLLAÇ ({u}) ---\n{txt_web}")
        if imgs_web:
            imatges_web.extend(imgs_web)

    imatges_html = list(imatges_inline_correu)
    if not imatges_adjunts and not imatges_web and cos_html:
        imatges_html.extend(extreure_imatges_html(cos_html))

    criteri_ordre = lambda x: (x.get("nativa_horitzontal", False), x.get("area_orig", x["ample"] * x["alt"]))
    imatges_adjunts.sort(key=criteri_ordre, reverse=True)
    imatges_web.sort(key=criteri_ordre, reverse=True)
    imatges_html.sort(key=criteri_ordre, reverse=True)

    candidates_ordenades = imatges_adjunts + imatges_web + imatges_html

    uniques = []
    vistos_hash = set()
    for im in candidates_ordenades:
        if im["hash"] not in vistos_hash:
            vistos_hash.add(im["hash"])
            uniques.append(im)

    imatges_finals = uniques[:2]

    if imatges_finals:
        print(f"  [IMG SELECCIONADES] {len(imatges_finals)} imatge(s) vàlida(es). Principal: {imatges_finals[0]['ample']}x{imatges_finals[0]['alt']} px")
    else:
        print("  [IMG] Cap imatge vàlida detectada en aquest correu.")

    return {
        "message_id": message_id,
        "assumpte": assumpte,
        "remitent": remitent,
        "web_remitent": web_remitent,
        "data": data_str,
        "cos_text": cos_text[:10000],
        "adjunts_text": "\n\n".join(adjunts_text),
        "textos_web": "\n\n".join(textos_web)[:22000],
        "enllacos": enllacos,
        "imatges": imatges_finals,
        "pdfs_escanejats": pdfs_escanejats[:1],
    }


def _construir_material_base(correu):
    enllacos_info = []
    for u in correu.get("enllacos", []):
        enllacos_info.append(f"- Enllaç explícit al correu: {u}")
    if correu.get("web_remitent"):
        enllacos_info.append(f"- Domini web del remitent: {correu['web_remitent']}")
    bloc_enllacos = "\n".join(enllacos_info) if enllacos_info else "Cap enllaç extern detectat."

    return (
        f"REMITENT: {correu['remitent']}\n"
        f"ASSUMPTE: {correu['assumpte']}\n"
        f"CAPCALERA_ENVIAMENT_EMAIL_IGNORAR_PER_AGENDA: {correu['data']}\n\n"
        f"--- ENLLAÇOS I WEB DEL REMITENT ---\n{bloc_enllacos}\n\n"
        f"--- COS DEL MISSATGE ---\n{correu['cos_text']}\n\n"
        f"{correu['adjunts_text']}\n\n"
        f"{correu['textos_web']}"
    ).strip()


def _fase1_classificar_i_metadades(material_base, correu, entrades_existents_wp):
    entrades_wp_str = "\n".join(f"- {t}" for t in entrades_existents_wp[:55])

    prompt_fase1 = f"""
Analitza el correu rebut a hola@uepmallorca.app (incloent adjunts PDF, Word, enllaços, cartells o butlletins editorials).

TASCA 1 — FILTRATGE I CONTROL ESTRICTE DE DUPLICATS:
1) ACTES PRESENCIALS (concerts, obres de teatre, exposicions, fires, xerrades o presentacions físiques):
   - Només s'accepten si tenen lloc a MALLORCA. DESCARTA qualsevol acte presencial fora de Mallorca.
2) NOVETATS CULTURALS I BUTLLETINS EDITORIALS ACCESSIBLES DES DE MALLORCA (SÍ QUE S'ACCEPTEN encara que l'editorial o plataforma sigui de fora):
   - Publicació o llançament de LLIBRES i BUTLLETINS O SELECCIONS TEMÀTIQUES D'EDITORIALS (categoria `"literatura"`).
   - Estrenes de cinema, documentals o sèries a PLATAFORMES DIGITALS o sales de Mallorca (`"cinema"`).
   - Llançaments de DISCOS o senzills musicals en plataformes digitals (`"musica"`).
   - Convocatòries, premis culturals o beques obertes a creadors de Mallorca (`"cultura"`).

Descarta (`"es_noticia_cultural_mallorca": false`) si:
- És spam no cultural, factures, avisos tècnics/administratius o correus personals.
- Tracta exclusivament de política partidista, successos, esports o economia sense relació cultural.
- És un acte presencial fora de Mallorca o ja passat.
- Tracta del MATEIX acte, espectacle, llibre o nota de premsa que ja figura en aquest llistat d'UEP! Mallorca:
{entrades_wp_str}

TASCA 2 — METADADES SEO, TITULARS I XARXES SOCIALS (si `"es_noticia_cultural_mallorca": true`):
- **Propostes de Titular** (màxim 60 caràcters cada una, fugint del to institucional d'agenda plana, però il·lustrant el contingut real):
  - `opcio_1_periodistic`: Purament periodístic.
  - `opcio_2_discover`: Optimitzat per a Google Discover (suggerent, sense clickbait).
  - `opcio_3_seo`: Enfocat en la paraula clau (SEO).
  - Posa a `"titol"` la millor opció (preferentment `opcio_2_discover` o `opcio_3_seo`, màxim 60 caràcters).
- **Toponímia:** Escriu SEMPRE "Palma" (PROHIBIT "Palma de Mallorca").
- **Meta descripció:** Màxim 140 caràcters incloent la `frase_clau` (2 a 4 paraules).
- **Categoria:** Una sola d'aquesta llista: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".
- **Camps d'esdeveniment (ACF):**
  - PROHIBIT copiar mai la data/hora d'enviament del correu.
  - Només si el text o cartell indica expressament la data d'un acte futur o estrena, omple `"esdeveniment_data_iso"` ("YYYY-MM-DD"), `"esdeveniment_hora_iso"` ("HH:MM:SS") i `"esdeveniment_lloc"` (ex: "Església de la Sang, Palma"). Si no, deixa'ls buits `""`.
- **Xarxes Socials:** Posts en català per a `instagram`, `facebook`, `threads` (màx. 280 caràcters) i `bluesky` (màx. 280 caràcters), sense "llegeix més" i amb 3 o 4 hashtags locals.

Retorna EXCLUSIVAMENT un objecte JSON vàlid:
{{
  "es_noticia_cultural_mallorca": true,
  "motiu_descart": "",
  "categoria_slug": "cultura",
  "propostes_titular": {{
    "opcio_1_periodistic": "...",
    "opcio_2_discover": "...",
    "opcio_3_seo": "..."
  }},
  "titol": "...",
  "frase_clau": "...",
  "metadescripcio": "...",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "esdeveniment_data_iso": "",
  "esdeveniment_hora_iso": "",
  "esdeveniment_lloc": "",
  "xarxes_socials": {{
    "instagram": "...",
    "facebook": "...",
    "threads": "...",
    "bluesky": "..."
  }}
}}
"""
    contents = [material_base]
    if correu["imatges"]:
        contents.append(
            types.Part.from_bytes(
                data=correu["imatges"][0]["bytes"],
                mime_type=correu["imatges"][0]["mime"]
            )
        )
    for pdf_bytes in correu["pdfs_escanejats"]:
        contents.append(
            types.Part.from_bytes(
                data=pdf_bytes,
                mime_type="application/pdf"
            )
        )

    resp, _ = generar_amb_fallback(
        MODELS_CLASSIFICACIO,
        contents,
        types.GenerateContentConfig(
            system_instruction=prompt_fase1,
            temperature=0.2,
            max_output_tokens=4096,
            response_mime_type="application/json",
        )
    )
    txt = (resp.text or "").strip()
    txt = re.sub(r"^```json\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*```$", "", txt)
    return json.loads(txt)


def _fase2_redactar_article_extens(material_base, correu, metadades, instruccio_extra=""):
    titol_ref = metadades.get("titol", "")
    frase_clau = metadades.get("frase_clau", "")

    prompt_redaccio = f"""
Actua com una periodista cultural experimentada del diari digital UEP! Mallorca.
La teva missió és redactar una NOTÍCIA PERIODÍSTICA COMPLETA, EXTENSA I RIGUROSA EN CATALÀ a partir del material proporcionat.

PROHIBICIÓ ABSOLUTA DE RESUMIR O FER TEXTOS CURTS:
- NO facis un resum breu ni un text superficial de 4 o 5 línies.
- Extreu i desenvolupa **TOTA** la informació rellevant del text base, adjunts, notes de premsa i enllaços: antecedents, context històric o artístic, descripció detallada de l'obra/llibre/exposició/espectacle, noms complets dels autors, comissaris, intèrprets o participants, cites textuals (si n'hi ha a l'original), programació i dades pràctiques.
- Extensió objectiu: redacta un article periodístic complet de **450 a 850 paraules** (aprofitant cada dada rellevant disponible al material original, sense inventar res).

TRACTAMENT I ESTIL PERIODÍSTIC:
- **Piràmide invertida:** Identifica el fet noticiable principal abans de redactar. El primer paràgraf (lead) ha de respondre de forma directa i clara les **5W (Qui, Què, Quan, On, Per què)**.
- **Rigor i sobrietat:** Mantén un to periodístic clar, seriós, fluid i rigorós. Prohibits els adjectius valoratius buits ("espectacular", "inoblidable", "cita imprescindible"), el llenguatge publicitari/promocional i les fórmules burocràtiques o institucionals. No utilitzis mai la primera persona.
- **Fidelitat estricta als fets:** NO inventis fets, NO facis suposicions i NO afegeixis preus, horaris o dades que no figurin expressament al material original.
- **Noms propis i toponímia:** Respecta l'original dels noms propis, institucions i títols d'obres sense traduir-los. Escriu SEMPRE **"Palma"** (PROHIBIT escriure "Palma de Mallorca").

ESTRUCTURA HTML NETA (REGLES ESTRICTES):
- Retorna **ÚNICAMENT el codi HTML del cos de la notícia** (sense ```html, sense titular H1 inicial, sense propostes de titulars, sense <hr> i sense textos per a xarxes socials).
- **Paràgrafs (`<p>`):** Organitza el relat en 5 a 9 paràgrafs ben articulats i d'extensió equilibrada.
- **Subtítols (`<h2>`):** Divideix l'article en 2 o 4 blocs temàtics amb subtítols `<h2>` descriptius que responguin a l'interès del lector (per exemple: detalls de la restauració, trajectòria de l'autora, contingut de l'obra, programació). NO utilitzis H3 ni H4.
- **Paraula clau (`{frase_clau}`):** Integra el concepte "{frase_clau}" de manera natural al primer paràgraf i un parell de vegades més al llarg del text.
- **Negretes d'escaneig SEO local (`<strong>`):** Aplica negretes exclusivament a noms de persones clau, municipis o espais culturals de Mallorca, obres/editorials i dates rellevants.
- **Enllaç al web del remitent / entitat:** Revisa la secció `ENLLAÇOS I WEB DEL REMITENT` del material. Si hi consta un enllaç explícit del correu o un domini web corporatiu del remitent, insereix **un sol enllaç HTML net** (`<a href="URL" target="_blank" rel="noopener noreferrer">text descriptiu en català</a>`) de manera natural dins d'un paràgraf o dins de `<h2>Dades pràctiques</h2>`. Si s'indica "Cap enllaç extern detectat.", no posis cap enllaç.
- **Caixa de Dades Pràctiques:** ÚNICAMENT si el material original conté informació d'agenda d'un acte o esdeveniment (dates, hores, ubicació, entrades/preus), afegeix al final un bloc `<h2>Dades pràctiques</h2>` seguit d'una llista `<ul><li>...</li></ul>`. Si no és un esdeveniment d'agenda, no posis aquest bloc.

Titular de referència de l'article: "{titol_ref}"
{instruccio_extra}
"""
    contents = [material_base]
    if correu["imatges"]:
        contents.append(
            types.Part.from_bytes(
                data=correu["imatges"][0]["bytes"],
                mime_type=correu["imatges"][0]["mime"]
            )
        )
    for pdf_bytes in correu["pdfs_escanejats"]:
        contents.append(
            types.Part.from_bytes(
                data=pdf_bytes,
                mime_type="application/pdf"
            )
        )

    resp, model_usat = generar_amb_fallback(
        MODELS_REDACCIO,
        contents,
        types.GenerateContentConfig(
            system_instruction=prompt_redaccio,
            temperature=0.35,
            max_output_tokens=8192,
        )
    )
    html_generat = (resp.text or "").strip()
    return html_generat, model_usat


def processar_amb_gemini(correu, entrades_existents_wp):
    material_base = _construir_material_base(correu)
    paraules_font = len(re.findall(r"\b\w+\b", material_base))

    metadades = _fase1_classificar_i_metadades(material_base, correu, entrades_existents_wp)
    if not metadades.get("es_noticia_cultural_mallorca"):
        return metadades

    props = metadades.get("propostes_titular") or {}
    if props:
        print("  [TITULARS PROPOSATS]")
        for k, v in props.items():
            print(f"    - {k}: {v}")
    rrss = metadades.get("xarxes_socials") or {}
    if rrss:
        print("  [PROPOSTES RRSS GENERADES]")
        for xarxa, copy in rrss.items():
            print(f"    - {xarxa}: {copy}")

    html_article, model_usat = _fase2_redactar_article_extens(material_base, correu, metadades)
    num_paraules = comptar_paraules_html(html_article)
    print(f"  [REDACCIÓ FASE 2] Model: {model_usat} | Paraules font: {paraules_font} -> Paraules article: {num_paraules}")

    # Si el material original té contingut suficient i l'article ha sortit massa curt, forçar ampliació completa
    if paraules_font >= 110 and num_paraules < MIN_PARAULES_ARTICLE:
        print(f"  [AMPLIACIÓ AUTOMÀTICA] Article massa curt ({num_paraules} paraules). Regenerant versió extensa...")
        instruccio_ampliacio = (
            f"\nATENCIÓ: L'esborrany anterior només tenia {num_paraules} paraules i ha deixat fora molta informació del material original. "
            f"Torna a redactar l'article sencer incorporant TOTS els fets, noms, detalls històrics, descripcions, declaracions i dades "
            f"del text base perquè arribi com a mínim a 450-650 paraules amb diversos paràgrafs (<p>) i subtítols <h2> ben desenvolupats."
        )
        html_ampliat, model_amp = _fase2_redactar_article_extens(
            material_base, correu, metadades, instruccio_extra=instruccio_ampliacio
        )
        paraules_amp = comptar_paraules_html(html_ampliat)
        print(f"  [REDACCIÓ AMPLIADA] Model: {model_amp} | Noves paraules article: {paraules_amp}")
        if paraules_amp > num_paraules:
            html_article = html_ampliat

    metadades["contingut_html"] = html_article
    return metadades


def pujar_imatge_wordpress(imatge_dict, titol_alt, sufix=""):
    if not imatge_dict:
        return None, None
    slug_nom = re.sub(r"[^a-z0-9]+", "-", titol_alt.lower()).strip("-")[:45] or "premsa-uep"
    nom_fitxer = f"{slug_nom}{sufix}.{imatge_dict['ext']}"

    r = peticio_wp(
        "POST",
        "/media",
        files=(nom_fitxer, imatge_dict["bytes"], imatge_dict["mime"]),
        data_form={"title": titol_alt, "alt_text": titol_alt},
        timeout=35,
    )
    if r is not None and r.status_code in (200, 201):
        dades_media = r.json()
        media_id = dades_media.get("id")
        source_url = dades_media.get("source_url", "")
        print(f"  Imatge pujada a WordPress (ID {media_id}, {imatge_dict['ample']}x{imatge_dict['alt']} px)")
        return media_id, source_url

    codi = r.status_code if r is not None else "sense resposta"
    print(f"  Avís pujant imatge '{nom_fitxer}' (HTTP {codi})")
    return None, None


def obtenir_id_categoria_wp(slug):
    for candidat in (slug, "cultura", "altres"):
        try:
            r = peticio_wp("GET", "/categories", params={"slug": candidat}, timeout=15)
            if r is not None and r.status_code == 200 and r.json():
                return [r.json()[0]["id"]]
        except Exception:
            pass
    return []


def obtenir_o_crear_etiquetes(llista_noms):
    ids = []
    for nom in llista_noms:
        nom_net = normalitzar_toponim_palma(nom.strip())
        if not nom_net:
            continue
        r = peticio_wp("GET", "/tags", params={"search": nom_net}, timeout=15)
        if r is not None and r.status_code == 200:
            coincidencies = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
            if coincidencies:
                ids.append(coincidencies[0]["id"])
                continue
        r_create = peticio_wp("POST", "/tags", json_data={"name": nom_net}, timeout=15)
        if r_create is not None and r_create.status_code in (200, 201):
            ids.append(r_create.json()["id"])
    return ids


def netejar_html(html):
    html = normalitzar_toponim_palma(html)
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    soup = BeautifulSoup(html, "html.parser")
    for h1 in soup.find_all("h1"):
        h1.name = "h2"
    for h_sub in soup.find_all(["h3", "h4"]):
        h_sub.name = "h2"
    for a in soup.find_all("a", href=True):
        href_net = netejar_url_tracking(a["href"])
        if href_net.startswith(("http://", "https://")):
            a["href"] = href_net
            a["target"] = "_blank"
            a["rel"] = "noopener noreferrer"
    return str(soup)


def inserir_segona_imatge_cos(html, url_imatge, titol_alt):
    if not url_imatge:
        return html
    soup = BeautifulSoup(html, "html.parser")
    figura = soup.new_tag(
        "figure",
        attrs={"class": "wp-block-image aligncenter size-large", "style": "margin: 24px auto; text-align: center;"}
    )
    img_tag = soup.new_tag(
        "img",
        src=url_imatge,
        alt=titol_alt,
        style="max-width: 100%; height: auto; border-radius: 6px; display: inline-block;"
    )
    figura.append(img_tag)

    h2_list = soup.find_all("h2")
    if h2_list:
        h2_list[-1].insert_before(figura)
    else:
        soup.append(figura)
    return str(soup)


def vincular_imatge_a_post(post_id, media_id):
    if not (post_id and media_id):
        return False
    media_int = int(media_id)
    try:
        peticio_wp("POST", f"/media/{media_int}", json_data={"post": int(post_id)}, timeout=15)
    except Exception:
        pass

    time.sleep(1)
    r = peticio_wp(
        "POST",
        f"/posts/{int(post_id)}",
        json_data={
            "featured_media": media_int,
            "meta": {"_thumbnail_id": str(media_int)},
        },
        timeout=25,
    )
    if r is not None and r.status_code == 200 and r.json().get("featured_media") == media_int:
        return True
    return False


def construir_payload_acf(article):
    ev_data_iso = (article.get("esdeveniment_data_iso") or "").strip()
    ev_hora_iso = (article.get("esdeveniment_hora_iso") or "").strip()
    ev_lloc = normalitzar_toponim_palma((article.get("esdeveniment_lloc") or "").strip())

    data_acf = ev_data_iso.replace("-", "") if re.match(r"^\d{4}-\d{2}-\d{2}$", ev_data_iso) else ""

    if re.match(r"^\d{2}:\d{2}$", ev_hora_iso):
        hora_acf = f"{ev_hora_iso}:00"
    elif re.match(r"^\d{2}:\d{2}:\d{2}$", ev_hora_iso):
        hora_acf = ev_hora_iso
    else:
        hora_acf = ""

    acf_dict = {
        "data": data_acf,
        "hora": hora_acf,
        "lloc": ev_lloc,
    }
    te_dades = bool(data_acf or hora_acf or ev_lloc)
    return te_dades, acf_dict


def crear_entrada_wordpress(article, imatges_correu):
    titol = normalitzar_toponim_palma((article.get("titol") or "").strip())
    metadesc = normalitzar_toponim_palma((article.get("metadescripcio") or "").strip())
    frase_clau = normalitzar_toponim_palma((article.get("frase_clau") or "").strip())
    contingut_sense_img2 = netejar_html(article.get("contingut_html") or "")
    cat_ids = obtenir_id_categoria_wp(article.get("categoria_slug", "cultura"))
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))

    media_id_principal = None
    if imatges_correu:
        media_id_principal, _ = pujar_imatge_wordpress(imatges_correu[0], titol, sufix="-1")
        time.sleep(1.5)

    media_id_segona = None
    url_segona = None
    if len(imatges_correu) > 1:
        media_id_segona, url_segona = pujar_imatge_wordpress(imatges_correu[1], titol, sufix="-2")
        time.sleep(1.5)

    te_acf, acf_dict = construir_payload_acf(article)

    meta_dict = {
        "_yoast_wpseo_focuskw": frase_clau,
        "_yoast_wpseo_metadesc": metadesc,
    }
    if media_id_principal:
        meta_dict["_thumbnail_id"] = str(int(media_id_principal))

    payload = {
        "title": titol,
        "content": contingut_sense_img2,
        "excerpt": metadesc,
        "status": "draft",
        "categories": cat_ids,
        "tags": tag_ids,
        "meta": meta_dict,
    }
    if te_acf:
        payload["acf"] = acf_dict
    if media_id_principal:
        payload["featured_media"] = int(media_id_principal)

    resp = peticio_wp("POST", "/posts", json_data=payload, timeout=30)
    resp.raise_for_status()
    dades = resp.json()
    post_id = dades.get("id")

    featured_actual = dades.get("featured_media") or 0
    if media_id_principal:
        if int(featured_actual) != int(media_id_principal):
            ok = vincular_imatge_a_post(post_id, media_id_principal)
            if not ok and media_id_segona:
                print(f"  Avís: provant segona imatge (ID {media_id_segona}) com a portada...")
                ok = vincular_imatge_a_post(post_id, media_id_segona)
                if ok:
                    media_id_principal = media_id_segona
            print(f"  -> Vinculació portada post {post_id} (ID {media_id_principal}): {'OK' if ok else 'Revisar'}")
        else:
            try:
                peticio_wp("POST", f"/media/{int(media_id_principal)}", json_data={"post": int(post_id)}, timeout=15)
            except Exception:
                pass

    if media_id_segona and post_id:
        try:
            peticio_wp("POST", f"/media/{int(media_id_segona)}", json_data={"post": int(post_id)}, timeout=15)
        except Exception:
            pass

    contingut_final = (
        inserir_segona_imatge_cos(contingut_sense_img2, url_segona, titol)
        if url_segona else contingut_sense_img2
    )
    if ESTAT_PUBLICACIO != "draft" or url_segona:
        time.sleep(1)
        update_pub = {
            "status": ESTAT_PUBLICACIO,
            "content": contingut_final,
        }
        if media_id_principal:
            update_pub["featured_media"] = int(media_id_principal)
        r_pub = peticio_wp("POST", f"/posts/{int(post_id)}", json_data=update_pub, timeout=25)
        if r_pub is not None and r_pub.status_code == 200:
            dades = r_pub.json()
            featured_actual = dades.get("featured_media") or featured_actual

    acf_guardat = dades.get("acf") if isinstance(dades.get("acf"), dict) else acf_dict
    info_ev = (
        f" | ACF WP: data='{acf_guardat.get('data', '')}' / hora='{acf_guardat.get('hora', '')}' / lloc='{acf_guardat.get('lloc', '')}'"
        if te_acf else ""
    )
    print(f"  -> Entrada creada ({ESTAT_PUBLICACIO}): [{titol}] ID: {post_id} (Portada: {featured_actual or 'Cap'}{info_ev})")
    return f"{titol} — {metadesc}"


def executar_lector():
    ids_processats = carregar_registre_processats()
    set_ids = set() if IGNORAR_REGISTRE else set(ids_processats)
    entrades_wp = obtenir_entrades_recents_wp()

    data_des_de = (datetime.now() - timedelta(days=DIES_ENRERE_CORREUS)).strftime("%d-%b-%Y")
    print(f"Connectant a {IMAP_HOST} ({IMAP_USER}) per revisar correus des de {data_des_de} (ignorar_registre={IGNORAR_REGISTRE})...")

    mail = imaplib.IMAP4_SSL(IMAP_HOST, 993)
    mail.login(IMAP_USER, IMAP_PASSWORD)
    mail.select("INBOX")

    status, data = mail.search(None, f'(SINCE "{data_des_de}")')
    if status != "OK" or not data or not data[0]:
        print("No s'han trobat correus recents.")
        mail.logout()
        return

    ids_correu = data[0].split()
    print(f"Correus trobats a la bústia en els darrers {DIES_ENRERE_CORREUS} dies: {len(ids_correu)}")

    comptador_nous = 0
    for num in reversed(ids_correu):
        if comptador_nous >= MAX_CORREUS_PER_EXECUCIO:
            break

        _, header_data = mail.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT)])")
        if not header_data or not header_data[0]:
            continue
        raw_hdr = header_data[0][1]
        msg_hdr = email.message_from_bytes(raw_hdr)
        msg_id = (msg_hdr.get("Message-ID") or f"uid-{num.decode()}").strip()

        if msg_id in set_ids:
            continue

        assumpte_prev = decodificar_capcalera(msg_hdr.get("Subject"))
        print(f"\nAnalitzant nou correu: {assumpte_prev}")

        _, msg_data = mail.fetch(num, "(BODY.PEEK[])")
        if not msg_data or not msg_data[0]:
            continue

        correu = parsejar_correu(msg_data[0][1])
        if not correu["message_id"]:
            correu["message_id"] = msg_id

        try:
            resultat = processar_amb_gemini(correu, entrades_wp)
            if resultat.get("es_noticia_cultural_mallorca"):
                resum_nova = crear_entrada_wordpress(resultat, correu["imatges"])
                entrades_wp.insert(0, f"{correu['assumpte']} | {resum_nova}")
            else:
                print(f"  -> Descartat: {resultat.get('motiu_descart', 'No és notícia cultural de Mallorca')}")

            if msg_id not in ids_processats:
                ids_processats.append(msg_id)
            set_ids.add(msg_id)
            comptador_nous += 1
            time.sleep(2)
        except Exception as e:
            print(f"  Error processant correu '{assumpte_prev}': {e}")

    mail.logout()
    desar_registre_processats(ids_processats)
    print(f"\nRevisió completada. Correus nous processats en aquesta tanda: {comptador_nous}")


if __name__ == "__main__":
    executar_lector()
