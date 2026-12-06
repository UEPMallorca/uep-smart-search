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
from urllib.parse import urljoin
from datetime import datetime, timedelta
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from docx import Document
from PIL import Image
from google import genai
from google.genai import types

# --- CONFIGURACIÓ ---
ESTAT_PUBLICACIO = "publish"
DIES_ENRERE_CORREUS = 2
FITXER_REGISTRE = "correus_processats.json"
MAX_CORREUS_PER_EXECUCIO = 20
IGNORAR_REGISTRE = os.environ.get("IGNORAR_REGISTRE", "false").lower() == "true"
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

PARAULES_ENLLAC_IGNORAR = (
    "unsubscribe", "baixa", "baja", "privacidad", "privacitat", "privacy",
    "cookies", "aviso-legal", "avis-legal", "legal", "gestionar-suscripcion",
    "proteccion-datos", "proteccio-dades"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "signature", "firma",
    "footer", "header", "capcalera", "cabecera", "pie", "peu", "escudo", "escut"
)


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
            r = requests.get(
                f"{WP_BASE_URL}/posts",
                headers={"User-Agent": BROWSER_UA},
                params={"per_page": 45, "status": estat},
                auth=WP_AUTH,
                timeout=15
            )
            if r.status_code == 200:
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


def validar_imatge(dades_bytes, nom_referencia=""):
    if not dades_bytes or len(dades_bytes) < 12 * 1024:
        return None
    nom_low = (nom_referencia or "").lower()
    if any(p in nom_low for p in PARAULES_IMATGE_IGNORAR):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        ample, alt = img.size
        if ample < 320 or alt < 220:
            return None
        ratio = ample / float(alt)
        if ratio > 3.5 or ratio < 0.28:
            return None

        format_img = (img.format or "").upper()
        if img.mode not in ("RGB", "RGBA") or format_img not in ("JPEG", "PNG", "WEBP"):
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=88)
            dades_bytes = buf.getvalue()
            ext, mime = "jpg", "image/jpeg"
        else:
            ext_map = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"), "WEBP": ("webp", "image/webp")}
            ext, mime = ext_map[format_img]

        digest = hashlib.md5(dades_bytes).hexdigest()
        return {
            "bytes": dades_bytes,
            "ext": ext,
            "mime": mime,
            "ample": ample,
            "alt": alt,
            "hash": digest,
        }
    except Exception:
        return None


def _url_imatge_de_tag(img_tag, base_url=""):
    for attr in ("data-src", "data-lazy-src", "data-original", "data-full-url", "src"):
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
        r = requests.get(url, headers=headers, timeout=12)
        if r.status_code == 200:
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
        if len(imatges) >= 3:
            break
    return imatges


def extreure_enllacos_utils(html_body, text_body):
    urls = []
    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("http://", "https://")):
                urls.append(href)
    if text_body:
        trobades = re.findall(r"https?://[^\s<>\"'\)\]]+", text_body)
        urls.extend(trobades)

    netes = []
    vistes = set()
    for u in urls:
        u_clean = u.rstrip(".,;:)")
        low = u_clean.lower()
        if u_clean in vistes:
            continue
        if any(dom in low for dom in DOMINIS_ENLLAC_IGNORAR):
            continue
        if any(par in low for par in PARAULES_ENLLAC_IGNORAR):
            continue
        if low.split("?")[0].endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js")):
            continue
        vistes.add(u_clean)
        netes.append(u_clean)
    return netes[:2]


def llegir_enllac_nota_premsa(url):
    headers = {"User-Agent": BROWSER_UA}
    try:
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code != 200:
            return "", []
        soup = BeautifulSoup(r.text, "html.parser")
        imatges_web = []

        for prop in (("property", "og:image"), ("name", "twitter:image")):
            meta_img = soup.find("meta", attrs={prop[0]: prop[1]})
            if meta_img and meta_img.get("content"):
                img_url = urljoin(url, meta_img["content"].strip())
                img_ok = _descarregar_imatge_url(img_url, headers)
                if img_ok:
                    print(f"  [IMG WEB meta] Trobada: {img_url[:80]} ({img_ok['ample']}x{img_ok['alt']} px)")
                    imatges_web.append(img_ok)
                    break

        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        contenidor = soup.find("main") or soup.find("article") or soup.body or soup

        if not imatges_web:
            candidates_web = []
            for a_tag in contenidor.find_all("a", href=True):
                href = urljoin(url, a_tag["href"].strip())
                if href.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
                    candidates_web.append(href)
            for img_tag in contenidor.find_all("img"):
                u = _url_imatge_de_tag(img_tag, base_url=url)
                if u:
                    candidates_web.append(u)

            for u in candidates_web[:8]:
                img_ok = _descarregar_imatge_url(u, headers)
                if img_ok:
                    print(f"  [IMG WEB cos] Trobada: {u[:80]} ({img_ok['ample']}x{img_ok['alt']} px)")
                    imatges_web.append(img_ok)
                    break

        text = contenidor.get_text(separator="\n", strip=True)
        linies = [l.strip() for l in text.splitlines() if len(l.strip()) > 2]
        return "\n".join(linies)[:7000], imatges_web
    except Exception as e:
        print(f"Avís llegint enllaç {url}: {e}")
        return "", []


def parsejar_correu(raw_bytes):
    msg = email.message_from_bytes(raw_bytes)
    assumpte = decodificar_capcalera(msg.get("Subject"))
    remitent = decodificar_capcalera(msg.get("From"))
    data_str = msg.get("Date", "")
    message_id = (msg.get("Message-ID") or "").strip()

    text_pla = []
    text_html = []
    adjunts_text = []
    pdfs_escanejats = []
    imatges_candidates = []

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
            imatges_candidates.extend(imgs_pdf)
            if len(txt_pdf.strip()) >= 80:
                adjunts_text.append(f"--- ADJUNT PDF ({filename or 'document.pdf'}) ---\n{txt_pdf[:9000]}")
            else:
                pdfs_escanejats.append(payload)
        elif (
            content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or filename_low.endswith(".docx")
        ):
            txt_doc, imgs_doc = extreure_docx_i_imatges(payload)
            imatges_candidates.extend(imgs_doc)
            if txt_doc.strip():
                adjunts_text.append(f"--- ADJUNT WORD ({filename or 'document.docx'}) ---\n{txt_doc[:9000]}")
        else:
            img_ok = validar_imatge(payload, filename)
            if img_ok:
                print(f"  [IMG ADJUNT] Trobada: '{filename or content_type}' ({img_ok['ample']}x{img_ok['alt']} px)")
                imatges_candidates.append(img_ok)

    cos_text = "\n".join(text_pla).strip()
    cos_html = "\n".join(text_html).strip()
    if not cos_text and cos_html:
        soup = BeautifulSoup(cos_html, "html.parser")
        cos_text = soup.get_text(separator="\n", strip=True)

    if not imatges_candidates and cos_html:
        imatges_candidates.extend(extreure_imatges_html(cos_html))

    enllacos = extreure_enllacos_utils(cos_html, cos_text)
    textos_web = []
    for u in enllacos:
        print(f"  Llegint enllaç extern del correu: {u}")
        txt_web, imgs_web = llegir_enllac_nota_premsa(u)
        if txt_web:
            textos_web.append(f"--- CONTINGUT ENLLAÇ ({u}) ---\n{txt_web}")
        if imgs_web and not imatges_candidates:
            imatges_candidates.extend(imgs_web)

    uniques = []
    vistos_hash = set()
    for im in imatges_candidates:
        if im["hash"] not in vistos_hash:
            vistos_hash.add(im["hash"])
            uniques.append(im)

    uniques.sort(key=lambda x: (x["ample"] >= x["alt"], x["ample"] * x["alt"]), reverse=True)
    imatges_finals = uniques[:2]

    if imatges_finals:
        print(f"  [IMG SELECCIONADES] {len(imatges_finals)} imatge(s) vàlida(es). Principal: {imatges_finals[0]['ample']}x{imatges_finals[0]['alt']} px")
    else:
        print("  [IMG] Cap imatge vàlida detectada en aquest correu.")

    return {
        "message_id": message_id,
        "assumpte": assumpte,
        "remitent": remitent,
        "data": data_str,
        "cos_text": cos_text[:6000],
        "adjunts_text": "\n\n".join(adjunts_text),
        "textos_web": "\n\n".join(textos_web),
        "enllacos": enllacos,
        "imatges": imatges_finals,
        "pdfs_escanejats": pdfs_escanejats[:1],
    }


def processar_amb_gemini(correu, entrades_existents_wp):
    material_base = (
        f"REMITENT: {correu['remitent']}\n"
        f"ASSUMPTE: {correu['assumpte']}\n"
        f"DATA CORREU: {correu['data']}\n\n"
        f"--- COS DEL MISSATGE ---\n{correu['cos_text']}\n\n"
        f"{correu['adjunts_text']}\n\n"
        f"{correu['textos_web']}"
    ).strip()

    entrades_wp_str = "\n".join(f"- {t}" for t in entrades_existents_wp[:55])

    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.

TASCA 1 — FILTRATGE I CONTROL ESTRICTE DE DUPLICATS:
Analitza el correu rebut a hola@uepmallorca.app (incloent adjunts PDF, Word, enllaços o cartells).

CRITERI GEOGRÀFIC I D'ACCÉS (MOLT IMPORTANT):
1) ACTES PRESENCIALS (concerts, obres de teatre, exposicions, fires, xerrades o presentacions físiques):
   - Només s'accepten si tenen lloc a MALLORCA.
   - DESCARTA qualsevol acte presencial que es celebri a Madrid, Barcelona, Eivissa, Menorca, Formentera o qualsevol altre lloc fora de Mallorca.
2) NOVETATS CULTURALS ACCESSIBLES DES DE MALLORCA (SÍ QUE S'ACCEPTEN encara que l'empresa o plataforma sigui de fora de l'illa):
   - Publicació o llançament de LLIBRES (novetats editorials, novel·la, poesia, assaig, còmic) d'editorials de Mallorca o de fora de l'illa (Catalunya, Madrid, València, etc.), sobretot en català o castellà o d'interès cultural general.
   - Estrenes de cinema, documentals o sèries a PLATAFORMES DIGITALS (Filmin, Movistar Plus+, 3Cat, IB3, Netflix, Max, Prime Video, Disney+, Apple TV+, etc.) i estrenes a sales de Mallorca.
   - Llançaments de DISCOS o senzills musicals disponibles a plataformes digitals.
   - Convocatòries, premis culturals o beques d'àmbit balear o estatal obertes a creadors de Mallorca.

Descarta el correu (`"es_noticia_cultural_mallorca": false`) si es compleix qualsevol d'aquestes condicions:
- És spam, publicitat comercial, factures, butlletins automàtics sense notícia o correus personals/administratius.
- Tracta de política partidista, successos, esports, economia o notícies que NO són de cultura.
- És un acte presencial fora de Mallorca o un esdeveniment ja passat.
- Tracta del MATEIX acte, espectacle, llibre, estrena o nota de premsa que ja figura publicat o en esborrany en aquest llistat recent d'UEP! Mallorca (compara el tema, els protagonistes, l'espai/plataforma i la data, encara que el titular o l'assumpte canviïn lleugerament):
{entrades_wp_str}

TASCA 2 — REDACCIÓ PERIODÍSTICA EN CATALÀ (REGLES UEP! MALLORCA):
Si el correu SÍ és una notícia cultural vàlida i NO duplicada (`"es_noticia_cultural_mallorca": true`), redacta la notícia en català a partir, EXCLUSIVAMENT, del material proporcionat, LLESTA PER PUBLICAR DIRECTAMENT al diari:
- Piràmide invertida i 5W al primer paràgraf (Qui, Què, Quan, On, Per què).
- Humanitza el text perquè la lectura sigui natural i fluida. Frases curtes, dinàmiques, amb vocabulari precís i ric, sense adjectius valoratius ni llenguatge institucional/administratiu. No utilitzis la primera persona ni emetis judicis personals.
- Base estricta: Extreu la màxima informació rellevant del text/adjunts/enllaç per crear un article complet, però NO inventis fets, NO facis suposicions i NO afegeixis dades (com preus o horaris) que no figurin al material original.
- Toponímia i noms propis: Escriu SEMPRE "Palma" (PROHIBIT escriure "Palma de Mallorca"). Respecta els noms propis, institucions i títols d'obres sense traduir-los ni adaptar-los.
- Estructura HTML: Divideix el text lògicament utilitzant només subtítols <h2> descriptius (NO utilitzis H3 ni H4). Aplica negretes exclusivament amb <strong>...</strong> a persones clau, municipis, editorials, plataformes o espais culturals i dates rellevants.
- Densitat de paraula clau: Defineix una "frase_clau" de 2 a 4 paraules i assegura't que apareix de forma natural al "titol", al primer paràgraf (<p>), unes 2 vegades més al llarg del cos i dins de la "metadescripcio".
- Caixa de Dades Pràctiques: ÚNICAMENT si el material conté informació d'agenda presencial o d'estrena (dates, hores, ubicació o plataforma, preus), extreu-la i col·loca-la al final en format de llista de punts (<ul><li>...</li></ul>) sota un <h2>Dades pràctiques</h2>. Si és una novetat editorial sense acte d'agenda, omet aquesta secció.
- Sense blocs interns: NO afegeixis propostes de titulars, ni línia <hr>, ni posts per a xarxes socials dins del cos de l'article.
- Categoria: Tria una sola categoria d'aquesta llista exacta: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".
- Camps d'esdeveniment (ACF): Si la notícia correspon a un acte presencial a Mallorca o una estrena amb data concreta, omple "esdeveniment_data" (ex: "15 de desembre de 2026" o "Del 12 al 14 de desembre de 2026"), "esdeveniment_hora" (ex: "20.00 h", o "" si no hi figura) i "esdeveniment_lloc" (ex: "Teatre Principal, Palma" o la plataforma, o "" si no hi figura). Si és un llibre o notícia sense data d'acte, deixa els tres camps buits (""). NO inventis cap dada.

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura:
{{
  "es_noticia_cultural_mallorca": true,
  "motiu_descart": "",
  "categoria_slug": "cultura",
  "titol": "Titular periodístic o SEO atractiu de màxim 60 caràcters",
  "frase_clau": "Frase clau objectiu SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de màxim 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "esdeveniment_data": "",
  "esdeveniment_hora": "",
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
            temperature=0.3,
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
    headers = {"User-Agent": BROWSER_UA}

    endpoints = [f"{WP_BASE_URL}/media", f"{WP_ALT_BASE_URL}/media"]

    for endpoint in endpoints:
        try:
            files = {
                "file": (nom_fitxer, io.BytesIO(imatge_dict["bytes"]), imatge_dict["mime"])
            }
            data_form = {
                "title": titol_alt,
                "alt_text": titol_alt,
            }
            r = requests.post(
                endpoint,
                headers=headers,
                files=files,
                data=data_form,
                auth=WP_AUTH,
                timeout=30
            )
            if r.status_code in (200, 201):
                dades_media = r.json()
                media_id = dades_media.get("id")
                source_url = dades_media.get("source_url", "")
                print(f"  Imatge pujada a WordPress (ID {media_id}, {imatge_dict['ample']}x{imatge_dict['alt']} px)")
                return media_id, source_url
            else:
                print(f"  Avís pujant imatge a {endpoint} (HTTP {r.status_code})")
        except Exception as e:
            print(f"  Avís pujant imatge a {endpoint}: {e}")

    return None, None


def obtenir_id_categoria_wp(slug):
    for candidat in (slug, "cultura", "altres"):
        try:
            r = requests.get(
                f"{WP_BASE_URL}/categories",
                headers={"User-Agent": BROWSER_UA},
                params={"slug": candidat},
                timeout=15
            )
            if r.status_code == 200 and r.json():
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
        r = requests.get(
            f"{WP_BASE_URL}/tags",
            headers={"User-Agent": BROWSER_UA},
            params={"search": nom_net},
            auth=WP_AUTH,
            timeout=15
        )
        if r.status_code == 200:
            coincidencies = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
            if coincidencies:
                ids.append(coincidencies[0]["id"])
                continue
        r_create = requests.post(
            f"{WP_BASE_URL}/tags",
            headers={"User-Agent": BROWSER_UA},
            json={"name": nom_net},
            auth=WP_AUTH,
            timeout=15
        )
        if r_create.status_code in (200, 201):
            ids.append(r_create.json()["id"])
    return ids


def netejar_html(html):
    html = normalitzar_toponim_palma(html)
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a"):
        a["target"] = "_blank"
        a["rel"] = "noopener noreferrer"
    return str(soup)


def inserir_segona_imatge_cos(html, url_imatge, titol_alt):
    if not url_imatge:
        return html
    soup = BeautifulSoup(html, "html.parser")
    figura = soup.new_tag("figure", attrs={"class": "wp-block-image size-large"})
    img_tag = soup.new_tag("img", src=url_imatge, alt=titol_alt)
    figura.append(img_tag)

    h2_list = soup.find_all("h2")
    if h2_list:
        h2_list[-1].insert_before(figura)
    else:
        soup.append(figura)
    return str(soup)


def vincular_imatge_a_post(post_id, media_id):
    headers = {"User-Agent": BROWSER_UA}
    try:
        requests.post(
            f"{WP_BASE_URL}/media/{media_id}",
            headers=headers,
            auth=WP_AUTH,
            json={"post": post_id},
            timeout=15
        )
    except Exception:
        pass

    for endpoint in (f"{WP_BASE_URL}/posts/{post_id}", f"{WP_ALT_BASE_URL}/posts/{post_id}"):
        try:
            r = requests.post(
                endpoint,
                headers=headers,
                auth=WP_AUTH,
                json={"featured_media": int(media_id)},
                timeout=20
            )
            if r.status_code == 200 and r.json().get("featured_media") == int(media_id):
                return True
        except Exception:
            pass
    return False


def crear_entrada_wordpress(article, imatges_correu):
    titol = normalitzar_toponim_palma((article.get("titol") or "").strip())
    metadesc = normalitzar_toponim_palma((article.get("metadescripcio") or "").strip())
    frase_clau = normalitzar_toponim_palma((article.get("frase_clau") or "").strip())
    contingut = netejar_html(article.get("contingut_html") or "")
    cat_ids = obtenir_id_categoria_wp(article.get("categoria_slug", "cultura"))
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))

    ev_data = normalitzar_toponim_palma((article.get("esdeveniment_data") or "").strip())
    ev_hora = normalitzar_toponim_palma((article.get("esdeveniment_hora") or "").strip())
    ev_lloc = normalitzar_toponim_palma((article.get("esdeveniment_lloc") or "").strip())

    media_id_principal = None
    if imatges_correu:
        media_id_principal, _ = pujar_imatge_wordpress(imatges_correu[0], titol, sufix="-1")

    if len(imatges_correu) > 1:
        media_id_segona, url_segona = pujar_imatge_wordpress(imatges_correu[1], titol, sufix="-2")
        if url_segona:
            contingut = inserir_segona_imatge_cos(contingut, url_segona, titol)
    else:
        media_id_segona = None

    payload = {
        "title": titol,
        "content": contingut,
        "excerpt": metadesc,
        "status": ESTAT_PUBLICACIO,
        "categories": cat_ids,
        "tags": tag_ids,
        "meta": {
            "_yoast_wpseo_focuskw": frase_clau,
            "_yoast_wpseo_metadesc": metadesc,
        },
    }

    if ev_data or ev_hora or ev_lloc:
        payload["acf"] = {
            "data": ev_data,
            "hora": ev_hora,
            "lloc": ev_lloc,
        }

    if media_id_principal:
        payload["featured_media"] = int(media_id_principal)

    resp = requests.post(
        f"{WP_BASE_URL}/posts",
        headers={"User-Agent": BROWSER_UA},
        auth=WP_AUTH,
        json=payload,
        timeout=30
    )
    resp.raise_for_status()
    dades = resp.json()
    post_id = dades.get("id")
    featured_actual = dades.get("featured_media")

    if media_id_principal:
        if featured_actual != int(media_id_principal):
            ok = vincular_imatge_a_post(post_id, media_id_principal)
            print(f"  -> Forçant vinculació de portada (ID {media_id_principal}) al post {post_id}: {'OK' if ok else 'Revisar'}")
        else:
            vincular_imatge_a_post(post_id, media_id_principal)

    if media_id_segona and post_id:
        try:
            requests.post(
                f"{WP_BASE_URL}/media/{media_id_segona}",
                headers={"User-Agent": BROWSER_UA},
                auth=WP_AUTH,
                json={"post": post_id},
                timeout=15
            )
        except Exception:
            pass

    info_ev = f" | ACF: {ev_data} / {ev_hora} / {ev_lloc}" if ev_data else ""
    print(f"  -> Entrada creada ({ESTAT_PUBLICACIO}): [{titol}] ID: {post_id} (Portada: {media_id_principal or 'Sense imatge'}{info_ev})")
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
