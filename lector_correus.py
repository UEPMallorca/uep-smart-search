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
from urllib.parse import urljoin, urlparse, parse_qsl, urlencode, urlunparse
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

MODELS_REDACCIO = ["gemini-2.5-pro", "gemini-3.5-flash", "gemini-2.5-flash"]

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
    "web", "pàgina web", "sitio web", "entrades", "entradas"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "signature", "firma",
    "footer", "header", "capcalera", "cabecera", "pie", "peu", "escudo", "escut",
    "banner", "franja", "separador", "divider", "bullet", "fletxa", "flecha", "arrow"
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
            ""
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
    """
    Enquadra un cartell o portada vertical dins un llenç rectangular de 1200x900 px
    amb fons difuminat de la mateixa imatge, sense retallar textos ni cares.
    """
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
    if not dades_bytes or len(dades_bytes) < 8 * 1024:
        return None
    nom_low = (nom_referencia or "").lower()
    if any(p in nom_low for p in PARAULES_IMATGE_IGNORAR):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        ample_orig, alt_orig = img.size
        if ample_orig < 180 or alt_orig < 210:
            return None
        ratio = ample_orig / float(alt_orig)
        if ratio > 2.8 or ratio < 0.28:
            return None

        # Descartar gràfics geomètrics plans o botons de plantilla
        thumb_colors = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR).getcolors(maxcolors=256)
        if thumb_colors is not None and len(thumb_colors) < 18:
            return None

        era_horitzontal_o_quadrada = ratio >= 0.88

        if img.mode in ("RGBA", "LA", "P"):
            fons_blanc = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            fons_blanc.paste(rgba, mask=rgba.split()[3])
            img_rgb = fons_blanc
        else:
            img_rgb = img.convert("RGB")

        if ratio < 0.85:
            # Cartell o portada vertical -> enquadrat rectangular net de 1200x900 px
            img_final = _convertir_vertical_a_rectangular(img_rgb, ample_obj=MAX_MIDA_IMATGE_PX, alt_obj=900)
        else:
            # Foto rectangular o quadrada -> escalada a 1200 px màxim mantenint proporció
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
        r = requests.get(url, headers=headers, timeout=14)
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
                es_prioritari = any(t in anchor_txt for t in TEXTOS_ENLLAC_PRIORITARIS)
                candidates.append((0 if es_prioritari else 1, href))
    if text_body:
        trobades = re.findall(r"https?://[^\s<>\"'\)\]]+", text_body)
        for u in trobades:
            candidates.append((2, u))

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


def llegir_enllac_nota_premsa(url):
    headers = {"User-Agent": BROWSER_UA, "Referer": url}
    try:
        r = requests.get(url, headers=headers, timeout=18)
        if r.status_code != 200:
            return "", []
        soup = BeautifulSoup(r.text, "html.parser")
        imatges_web = []
        vistos_hash = set()

        def afegir_si_valida(img_url, origen):
            if not img_url or len(imatges_web) >= 2:
                return
            img_ok = _descarregar_imatge_url(img_url, headers)
            if img_ok and img_ok["hash"] not in vistos_hash:
                vistos_hash.add(img_ok["hash"])
                print(f"  [{origen}] Trobada: {img_url[:85]} ({img_ok['ample']}x{img_ok['alt']} px)")
                imatges_web.append(img_ok)

        for prop in (("property", "og:image"), ("name", "twitter:image")):
            meta_img = soup.find("meta", attrs={prop[0]: prop[1]})
            if meta_img and meta_img.get("content"):
                afegir_si_valida(urljoin(url, meta_img["content"].strip()), "IMG WEB meta")

        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        for lateral in soup.select("[class*='sidebar'], [class*='lateral'], [id*='sidebar'], [class*='social']"):
            lateral.decompose()

        contenidor = (
            soup.select_one(".asset-content, .journal-content-article, .entry-content, .post-content, article")
            or soup.find("main")
            or soup.body
            or soup
        )

        candidates_web = []
        for img_tag in contenidor.find_all("img"):
            u = _url_imatge_de_tag(img_tag, base_url=url)
            alt_text = img_tag.get("alt", "")
            if u and not any(p in f"{u} {alt_text}".lower() for p in PARAULES_IMATGE_IGNORAR):
                candidates_web.append(u)

        for a_tag in contenidor.find_all("a", href=True):
            href = urljoin(url, a_tag["href"].strip())
            low = href.lower().split("?")[0]
            if low.endswith((".jpg", ".jpeg", ".png", ".webp")) or "/documents/" in low:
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
            afegir_si_valida(u, "IMG WEB carrusel/cos")
            if len(imatges_web) >= 2:
                break

        text = contenidor.get_text(separator="\n", strip=True)
        linies = [l.strip() for l in text.splitlines() if len(l.strip()) > 2]
        return "\n".join(linies)[:4500], imatges_web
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

    for part in msg.walk():
        if part.is_multipart():
            continue
        content_type = (part.get_content_type() or "").lower()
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
                adjunts_text.append(f"--- ADJUNT PDF ({filename or 'document.pdf'}) ---\n{txt_pdf[:9000]}")
            else:
                pdfs_escanejats.append(payload)
        elif (
            content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or filename_low.endswith(".docx")
        ):
            txt_doc, imgs_doc = extreure_docx_i_imatges(payload)
            imatges_adjunts.extend(imgs_doc)
            if txt_doc.strip():
                adjunts_text.append(f"--- ADJUNT WORD ({filename or 'document.docx'}) ---\n{txt_doc[:9000]}")
        else:
            img_ok = validar_imatge(payload, filename)
            if img_ok:
                print(f"  [IMG ADJUNT] Trobada: '{filename or content_type}' ({img_ok['ample']}x{img_ok['alt']} px)")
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

    imatges_html = []
    if not imatges_adjunts and cos_html:
        imatges_html.extend(extreure_imatges_html(cos_html))

    # Prioritzar imatges nativament horitzontals/quadrades i més grans
    criteri_ordre = lambda x: (x.get("nativa_horitzontal", False), x["ample"] * x["alt"])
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
        "cos_text": cos_text[:6000],
        "adjunts_text": "\n\n".join(adjunts_text),
        "textos_web": "\n\n".join(textos_web)[:12000],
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
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.

TASCA 1 — FILTRATGE I CONTROL ESTRICTE DE DUPLICATS:
Analitza el correu rebut a hola@uepmallorca.app (incloent adjunts PDF, Word, enllaços, cartells o butlletins editorials).

CRITERI GEOGRÀFIC I D'ACCÉS (MOLT IMPORTANT):
1) ACTES PRESENCIALS (concerts, obres de teatre, exposicions, fires, xerrades o presentacions físiques):
   - Només s'accepten si tenen lloc a MALLORCA.
   - DESCARTA qualsevol acte presencial que es celebri a Madrid, Barcelona, Eivissa, Menorca, Formentera o qualsevol altre lloc fora de Mallorca.
2) NOVETATS CULTURALS I BUTLLETINS EDITORIALS ACCESSIBLES DES DE MALLORCA (SÍ QUE S'ACCEPTEN encara que l'empresa, editorial o plataforma sigui de fora de l'illa):
   - Publicació o llançament de LLIBRES (novetats editorials, novel·la, poesia, assaig, còmic) d'editorials de Mallorca o de fora de l'illa (Planeta, Grup 62, Anagrama, Penguin, editorials independents, etc.).
   - BUTLLETINS O SELECCIONS TEMÀTIQUES D'EDITORIALS (com ara "Planeta de Libros Actualidad" o reculls de lectures sobre un tema d'actualitat com IA, assaig polític, economia, narrativa, etc.): ACCEPTA'LS com a notícia de la categoria `"literatura"`, transformant la selecció comercial en un article periodístic de recomanacions i tendències literàries sobre els autors i els temes que aborden els llibres.
   - Estrenes de cinema, documentals o sèries a PLATAFORMES DIGITALS (Filmin, Movistar Plus+, 3Cat, IB3, Netflix, Max, Prime Video, Disney+, Apple TV+, etc.) i estrenes a sales de Mallorca.
   - Llançaments de DISCOS o senzills musicals disponibles a plataformes digitals.
   - Convocatòries, premis culturals o beques d'àmbit balear o estatal obertes a creadors de Mallorca.

Descarta el correu (`"es_noticia_cultural_mallorca": false`) si es compleix qualsevol d'aquestes condicions:
- És spam no cultural, factures, notificacions bancàries/tècniques o correus personals/administratius.
- Tracta exclusivament de política partidista, successos, esports o economia sense relació amb llibres o cultura.
- És un acte presencial fora de Mallorca o un esdeveniment ja passat.
- Tracta del MATEIX acte, espectacle, llibre, butlletí o nota de premsa que ja figura publicat o en esborrany en aquest llistat recent d'UEP! Mallorca (compara el tema, els protagonistes, l'espai/editorial i la data, encara que el titular o l'assumpte canviïn lleugerament):
{entrades_wp_str}

TASCA 2 — REDACCIÓ PERIODÍSTICA I DISSENY HTML EN CATALÀ (REGLES UEP! MALLORCA):
Si el correu SÍ és una notícia cultural vàlida i NO duplicada (`"es_noticia_cultural_mallorca": true`), redacta la notícia en català a partir, EXCLUSIVAMENT, del material proporcionat, LLESTA PER PUBLICAR DIRECTAMENT al diari:
- Piràmide invertida i 5W al primer paràgraf (Qui, Què, Quan, On, Per què).
- Si parteixes d'un butlletí editorial amb diversos llibres temàtics: redacta una crònica literària atractiva sobre les propostes editorials que aborden aquests temes d'actualitat, organitzant cada eix temàtic o bloc de llibres amb subtítols <h2> descriptius. Elimina qualsevol reclam comercial ("Ver libro", "Descobreix", "Compra").
- Humanitza el text perquè la lectura sigui natural i fluida. Frases curtes, dinàmiques, amb vocabulari precís i ric, sense adjectius valoratius ni llenguatge institucional/publicitari. No utilitzis la primera persona ni emetis judicis personals.
- Base estricta: Extreu la màxima informació rellevant del text/adjunts/enllaç per crear un article complet, però NO inventis fets, NO facis suposicions i NO afegeixis dades que no figurin al material original.
- Toponímia i noms propis: Escriu SEMPRE "Palma" (PROHIBIT escriure "Palma de Mallorca"). Respecta els noms propis, institucions, editorials i títols d'obres sense traduir-los ni adaptar-los.
- Estructura HTML neta i ben jerarquitzada: Divideix el text lògicament en paràgrafs curts (<p>) i subtítols <h2> descriptius (NO utilitzis H3 ni H4). Aplica negretes exclusivament amb <strong>...</strong> a autors, protagonistes, municipis, editorials, plataformes o espais culturals i dates rellevants.
- Enllaç al web del remitent / entitat (MOLT IMPORTANT):
  * Revisa el bloc `ENLLAÇOS I WEB DEL REMITENT`. Si hi ha un enllaç explícit del correu o un domini web corporatiu del remitent, insereix **un sol enllaç HTML net** (`<a href="URL" target="_blank" rel="noopener noreferrer">text descriptiu en català</a>`) de manera natural dins del cos de la notícia o com a punt final dins de `<h2>Dades pràctiques</h2>` (per exemple: `<li><strong>Web oficial:</strong> <a href="..." target="_blank" rel="noopener noreferrer">nom de l'entitat o espai</a></li>`).
  * Prioritza sempre l'enllaç explícit del correu si n'hi ha; si no n'hi ha cap, usa el domini web del remitent.
  * PROHIBIT inventar cap URL si `ENLLAÇOS I WEB DEL REMITENT` indica "Cap enllaç extern detectat."
- Densitat de paraula clau: Defineix una "frase_clau" de 2 a 4 paraules i assegura't que apareix de forma natural al "titol", al primer paràgraf (<p>), unes 2 vegades més al llarg del cos i dins de la "metadescripcio".
- Caixa de Dades Pràctiques: Si el material conté informació d'agenda presencial o d'estrena (dates, hores, ubicació o plataforma, preus, web oficial), extreu-la i col·loca-la al final en format de llista de punts (<ul><li>...</li></ul>) sota un <h2>Dades pràctiques</h2>. Si és una novetat editorial sense acte d'agenda però tens l'enllaç web de l'editorial/llibre, pots incloure una llista breu amb l'editorial i l'enllaç oficial.
- Sense blocs interns: NO afegeixis propostes de titulars, ni línia <hr>, ni posts per a xarxes socials dins del cos de l'article.
- Categoria: Tria una sola categoria d'aquesta llista exacta: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".
- Camps d'esdeveniment (ACF) — MOLT IMPORTANT:
  * PROHIBIT copiar mai "CAPCALERA_ENVIAMENT_EMAIL_IGNORAR_PER_AGENDA" ni la data/hora d'enviament del correu.
  * Només si el cos de la nota o cartell indica expressament la data d'un acte futur o estrena, omple:
    - "esdeveniment_data_iso": data d'inici de l'acte en format exacte "YYYY-MM-DD" (ex: "2026-12-15"). Si no hi ha data d'acte, deixa "".
    - "esdeveniment_hora_iso": hora de l'acte en format 24h "HH:MM:SS" (ex: "20:00:00"). Si no hi figura hora concreta al text, deixa "".
    - "esdeveniment_lloc": espai i municipi (ex: "Teatre Principal, Palma" o plataforma, o "" si no hi figura).
  * Si és un llibre, un butlletí editorial, un disc o una notícia general sense data d'agenda futura, deixa TOTS AQUESTS CAMPS BUITS ("").

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura:
{{
  "es_noticia_cultural_mallorca": true,
  "motiu_descart": "",
  "categoria_slug": "cultura",
  "titol": "Titular periodístic o SEO atractiu de màxim 60 caràcters",
  "frase_clau": "Frase clau objectiu SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de màxim 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "esdeveniment_data_iso": "",
  "esdeveniment_hora_iso": "",
  "esdeveniment_lloc": "",
  "contingut_html": "<p>Cos complet de la notícia en HTML net...</p>"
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
            temperature=0.25,
            max_output_tokens=16384,
            response_mime_type="application/json",
        )
    )
    texto = (respuesta.text or "").strip()
    texto = re.sub(r"^```json\s*", "", texto, flags=re.IGNORECASE)
    texto = re.sub(r"\s*```$", "", texto)
    return json.loads(texto)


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
