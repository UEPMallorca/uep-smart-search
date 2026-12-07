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
# --------------------

MODELS_REDACCIO = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]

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
        for page in reader.pages[:12]:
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
    # 1. Portals Liferay (ex: conselldemallorca.es/inici/-/asset_publisher/.../content/...?p_r_p_assetEntryId=...)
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

    # 2. Contenidors estàndard de notícia / CMS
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

        # Guardar meta tags només com a darrer recurs (a Liferay/Consell sovint són banners genèrics)
        meta_urls = []
        for prop in (("property", "og:image"), ("name", "twitter:image")):
            meta_img = soup.find("meta", attrs={prop[0]: prop[1]})
            if meta_img and meta_img.get("content"):
                u_meta = urljoin(url, meta_img["content"].strip())
                if not any(p in u_meta.lower() for p in PARAULES_IMATGE_IGNORAR):
                    meta_urls.append(u_meta)

        # Netejar menús, capçaleres, peus, barres laterals i notícies relacionades
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        for lateral in soup.select(
            "[class*='sidebar'], [class*='lateral'], [id*='sidebar'], [class*='social'], "
            "[class*='related'], [class*='relacionad'], [class*='altres-noticies'], [class*='otras-noticias']"
        ):
            lateral.decompose()

        contenidor = _localitzar_contenidor_article(soup, url)

        # 1. Extreure PRIMER les imatges reals de dins de l'article / carrusel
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

        # 2. Només si l'article no té cap imatge pròpia, recórrer a og:image / twitter:image
        if not imatges_web:
            for u_meta in meta_urls:
                afegir_si_valida(u_meta, "IMG WEB meta fallback")
                if imatges_web:
                    break

        text = contenidor.get_text(separator="\n", strip=True)
        linies = [l.strip() for l in text.splitlines() if len(l.strip()) > 2]
        return "\n".join(linies)[:12000], imatges_web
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
                adjunts_text.append(f"--- ADJUNT PDF ({filename or 'document.pdf'}) ---\n{txt_pdf[:12000]}")
            else:
                pdfs_escanejats.append(payload)
        elif (
            content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or filename_low.endswith(".docx")
        ):
            txt_doc, imgs_doc = extreure_docx_i_imatges(payload)
            imatges_adjunts.extend(imgs_doc)
            if txt_doc.strip():
                adjunts_text.append(f"--- ADJUNT WORD ({filename or 'document.docx'}) ---\n{txt_doc[:12000]}")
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

    # Prioritat: 1) Adjunts reals -> 2) Fotos de l'article web enllaçat -> 3) Imatges incrustades al correu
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
        "cos_text": cos_text[:8000],
        "adjunts_text": "\n\n".join(adjunts_text),
        "textos_web": "\n\n".join(textos_web)[:18000],
        "enllacos": enllacos,
        "imatges": imatges_finals,
        "pdfs_escanejats": pdfs_escanejats[:1],
    }


def processar_amb_gemini(correu, entrades_existents_wp):
    enllacos_info = []
    for u in correu.get("enllacos", []):
        enllacos_info.append(f"- Enllaç explícit al correu: {u}")
    if correu.get("web_remitent"):
        enllacos_info.append(f"- Domini web del remitent: {correu['web_remitent']}")
    bloc_enllacos = "\n".join(enllacos_info) if enllacos_info else "Cap enllaç extern detectat."

    material_base = (
        f"REMITENT: {correu['remitent']}\n"
        f"ASSUMPTE: {correu['assumpte']}\n"
        f"CAPCALERA_ENVIAMENT_EMAIL_IGNORAR_PER_AGENDA: {correu['data']}\n\n"
        f"--- ENLLAÇOS I WEB DEL REMITENT ---\n{bloc_enllacos}\n\n"
        f"--- COS DEL MISSATGE ---\n{correu['cos_text']}\n\n"
        f"{correu['adjunts_text']}\n\n"
        f"{correu['textos_web']}"
    ).strip()

    entrades_wp_str = "\n".join(f"- {t}" for t in entrades_existents_wp[:55])

    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca. Redacta una notícia periodística en català a partir del text, adjunt o enllaç proporcionat. Aprofita al màxim el text original.
Humanitza el text perquè la lectura sigui natural i fluida.
Organitza la informació segons la piràmide invertida.

TASCA 1 — FILTRATGE I CONTROL ESTRICTE DE DUPLICATS:
Analitza el correu rebut a hola@uepmallorca.app (incloent adjunts PDF, Word, enllaços, cartells o butlletins editorials).

CRITERI GEOGRÀFIC I D'ACCÉS:
1) ACTES PRESENCIALS (concerts, obres de teatre, exposicions, fires, xerrades o presentacions físiques):
   - Només s'accepten si tenen lloc a MALLORCA.
   - DESCARTA qualsevol acte presencial que es celebri fora de Mallorca.
2) NOVETATS CULTURALS I BUTLLETINS EDITORIALS ACCESSIBLES DES DE MALLORCA (SÍ QUE S'ACCEPTEN encara que l'empresa, editorial o plataforma sigui de fora de l'illa):
   - Publicació o llançament de LLIBRES i BUTLLETINS O SELECCIONS TEMÀTIQUES D'EDITORIALS (accepta'ls dins `"literatura"` redactant una crònica periodística de recomanacions i tendències literàries sobre els autors i els temes dels llibres).
   - Estrenes de cinema, documentals o sèries a PLATAFORMES DIGITALS i sales de Mallorca.
   - Llançaments de DISCOS o senzills musicals disponibles a plataformes digitals.
   - Convocatòries, premis culturals o beques d'àmbit balear o estatal obertes a creadors de Mallorca.

Descarta el correu (`"es_noticia_cultural_mallorca": false`) si es compleix qualsevol d'aquestes condicions:
- És spam no cultural, factures, notificacions bancàries/tècniques o correus personals/administratius.
- Tracta exclusivament de política partidista, successos, esports o economia sense relació amb llibres o cultura.
- És un acte presencial fora de Mallorca o un esdeveniment ja passat.
- Tracta del MATEIX acte, espectacle, llibre o nota de premsa que ja figura publicat o en esborrany en aquest llistat recent d'UEP! Mallorca:
{entrades_wp_str}

TASCA 2 — REDACCIÓ PERIODÍSTICA EXTENSA I RIGUROSA (PROHIBIT RESUMIR):
Si el correu SÍ és una notícia cultural vàlida i NO duplicada (`"es_noticia_cultural_mallorca": true`), redacta l'article complet en català seguint aquestes regles estrictes:

Tractament de la informació:
- **Mirada periodística:** Identifica el fet noticiable principal abans de redactar. Aquest fet ha de marcar l'enfocament del lead i l'ordre de la informació. No segueixis l'ordre del text original si perjudica el pols narratiu.
- **Base estricta i extensió completa (MOLT IMPORTANT):** Extreu la màxima informació rellevant del text base, adjunts i enllaç per crear un article profund, ric i complet. **NO resumeixis ni retallis fets, detalls històrics, declaracions, xifres o descripcions del material original.** Desenvolupa tots els blocs informatius en diversos paràgrafs ben articulats (entre 350 i 800 paraules sempre que el material original ho permeti). NO inventis fets, NO facis suposicions i NO afegeixis dades (com ara preus o horaris) que no figurin al text original.
- **To i rigor:** Mantén un to clar, neutral, rigorós i imparcial. No emetis judicis de valor personals ni utilitzis la primera persona.
- **Estructura:** Aplica la piràmide invertida. El primer paràgraf (lead) ha de contenir les 5W (Qui, Què, Quan, On, Per què) de forma directa.

Estil de redacció:
- Frases curtes, dinàmiques i fluides.
- Vocabulari precís i ric, sense adjectius valoratius ni llenguatge administratiu/institucional.
- Noms propis, institucions i títols d'obres: mai traduïts ni adaptats; respecta l'original.
- Toponímia: Escriu SEMPRE "Palma" (PROHIBIT escriure "Palma de Mallorca").

SEO i Formats (Regles estrictes):
- **Propostes de Titular:** Genera 3 opcions de titular (màxim 60 caràcters cada una) dins de `propostes_titular`:
  - `opcio_1_periodistic`: Purament periodístic.
  - `opcio_2_discover`: Optimitzat per a Google Discover (suggerent, que convidi al clic sense ser clickbait).
  - `opcio_3_seo`: Enfocat en la paraula clau (SEO).
  Han de fugir absolutament del to institucional o d'agenda plana (Exemple a evitar: "L'Ajuntament presenta el cicle de teatre"), però han d'il·lustrar, donar a conèixer i intuir el contingut de la notícia. Tria la millor opció (preferentment `opcio_2_discover` o `opcio_3_seo`, màxim 60 caràcters) per al camp principal `"titol"`.
- **Meta descripció:** Proposa una meta descripció d'un màxim de 140 caràcters que inclogui la paraula clau principal del text.
- **Jerarquia de Subtítols (H2):** Divideix el text lògicament utilitzant només etiquetes `<h2>`. Aquests subtítols han de ser descriptius i respondre a la intenció de cerca del lector (ex: detalls de l'obra, història de la peça, restauració, trajectòria de l'artista). No utilitzis H3 ni H4.
- **SEO Local i Retenció visual:** Aplica negretes exclusivament amb `<strong>...</strong>` a les entitats més importants per facilitar l'escaneig visual: noms de persones clau, municipis o espais culturals de Mallorca, i dates rellevants.
- **Densitat de Paraules Clau:** Identifica la temàtica principal (`frase_clau` de 2 a 4 paraules) i assegura't que el concepte clau aparegui de forma natural al primer paràgraf i unes 2 vegades més al llarg del text.
- **Enllaç al web del remitent / nota:** Revisa el bloc `ENLLAÇOS I WEB DEL REMITENT`. Si hi ha un enllaç explícit del correu o un domini web corporatiu del remitent, integra **un sol enllaç HTML net** (`<a href="URL" target="_blank" rel="noopener noreferrer">text descriptiu en català</a>`) de manera natural dins del cos o a `<h2>Dades pràctiques</h2>`. PROHIBIT inventar cap URL si s'indica "Cap enllaç extern detectat."
- **Caixa de Dades Pràctiques:** ÚNICAMENT si el text base conté informació d'agenda (dates, hores, ubicació, preus), extreu-la i col·loca-la al final de l'article en format de llista de punts (`<ul><li>...</li></ul>`) sota un `<h2>Dades pràctiques</h2>`. Si no és un esdeveniment o no hi ha aquesta informació, ignora aquesta regla.
- **Neteja del cos HTML (`contingut_html`):** Dins de `contingut_html` posa ÚNICAMENT el text periodístic (paràgrafs `<p>`, subtítols `<h2>`, negretes `<strong>`, enllaç `<a>` i, si escau, `<h2>Dades pràctiques</h2>` amb `<ul>`). NO posis dins de `contingut_html` les 3 propostes de titular, ni `<hr>`, ni els textos de xarxes socials (aquests van als seus camps separats del JSON).
- **Categoria:** Tria una sola categoria d'aquesta llista exacta: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".
- **Camps d'esdeveniment (ACF):**
  * PROHIBIT copiar mai "CAPCALERA_ENVIAMENT_EMAIL_IGNORAR_PER_AGENDA" ni la data/hora d'enviament del correu.
  * Només si el cos de la nota o cartell indica expressament la data d'un acte futur o estrena, omple:
    - "esdeveniment_data_iso": format exacte "YYYY-MM-DD" (o "" si no n'hi ha).
    - "esdeveniment_hora_iso": format 24h "HH:MM:SS" (o "" si no n'hi ha).
    - "esdeveniment_lloc": espai i municipi (ex: "Església de la Sang, Palma", o "" si no n'hi ha).

Xarxes Socials (camps separats del JSON):
Redacta un post adaptat en català per a cada xarxa (`instagram`, `facebook`, `threads`, `bluesky`):
- `threads` i `bluesky`: Màxim 280 caràcters, directes i informatius.
- `instagram` i `facebook`: To natural i fluid.
- Regla general RRSS: No utilitzis la fórmula "llegeix més" ni un to excessivament promocional. Inclou 3 o 4 etiquetes (hashtags) rellevants i locals (ex: #CulturaMallorca #Palma).

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura:
{{
  "es_noticia_cultural_mallorca": true,
  "motiu_descart": "",
  "categoria_slug": "cultura",
  "propostes_titular": {{
    "opcio_1_periodistic": "Titular periodístic de màx. 60 caràcters",
    "opcio_2_discover": "Titular Google Discover de màx. 60 caràcters",
    "opcio_3_seo": "Titular SEO amb paraula clau de màx. 60 caràcters"
  }},
  "titol": "Titular escollit de màxim 60 caràcters",
  "frase_clau": "Paraula o frase clau principal de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de màxim 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "esdeveniment_data_iso": "",
  "esdeveniment_hora_iso": "",
  "esdeveniment_lloc": "",
  "contingut_html": "<p>Cos complet i extens de la notícia en HTML net...</p>",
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

    respuesta = generar_amb_fallback(
        MODELS_REDACCIO,
        contents,
        types.GenerateContentConfig(
            system_instruction=prompt_sistema,
            temperature=0.35,
            max_output_tokens=16384,
            response_mime_type="application/json",
        )
    )
    texto = (respuesta.text or "").strip()
    texto = re.sub(r"^```json\s*", "", texto, flags=re.IGNORECASE)
    texto = re.sub(r"\s*```$", "", texto)
    dades = json.loads(texto)

    props = dades.get("propostes_titular") or {}
    if props:
        print("  [TITULARS PROPOSATS]")
        for k, v in props.items():
            print(f"    - {k}: {v}")
    rrss = dades.get("xarxes_socials") or {}
    if rrss:
        print("  [PROPOSTES RRSS GENERADES]")
        for xarxa, copy in rrss.items():
            print(f"    - {xarxa}: {copy}")

    return dades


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
