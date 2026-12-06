import os
import re
import io
import json
import time
import imaplib
import email
from difflib import SequenceMatcher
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
ESTAT_PUBLICACIO = "draft"  # Canvia a "publish" quan validis la prova
DIES_ENRERE_CORREUS = 2
FITXER_REGISTRE = "correus_processats.json"
MAX_CORREUS_PER_EXECUCIO = 8
# --------------------

MODELS_REDACCIO = ["gemini-3.5-pro", "gemini-3-pro-preview", "gemini-3.5-flash"]

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

IMAP_HOST = os.environ["IMAP_HOST"]
IMAP_USER = os.environ["IMAP_USER"]
IMAP_PASSWORD = os.environ["IMAP_PASSWORD"]

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

DOMINIS_ENLLAC_IGNORAR = (
    "instagram.com", "facebook.com", "twitter.com", "x.com", "youtube.com",
    "youtu.be", "tiktok.com", "linkedin.com", "whatsapp.com", "t.me",
    "maps.google", "goo.gl", "google.com/maps", "mailchimp.com", "list-manage.com"
)

PARAULES_ENLLAC_IGNORAR = (
    "unsubscribe", "baixa", "baja", "privacidad", "privacitat", "privacy",
    "cookies", "aviso-legal", "avis-legal", "legal", "gestionar-suscripcion"
)


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def normalitzar_assumpte(assumpte):
    if not assumpte:
        return ""
    s = assumpte.lower().strip()
    s = re.sub(r"^(re|fwd|fw|rv|enc|nota de prensa|nota de premsa|np)\s*:\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[^a-z0-9àèéíòóúüçñ\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def calcular_empremta(correu):
    base = f"{correu.get('assumpte', '')} {correu.get('cos_text', '')[:300]} {correu.get('adjunts_text', '')[:300]}"
    base = re.sub(r"\s+", " ", base.lower()).strip()
    return base[:400]


def es_correu_duplicat(assumpte_norm, empremta, registre):
    if assumpte_norm and len(assumpte_norm) >= 12:
        if assumpte_norm in registre["assumptes"]:
            return True
        for prev_ass in registre["assumptes"]:
            if len(prev_ass) >= 12 and SequenceMatcher(None, assumpte_norm, prev_ass).ratio() >= 0.85:
                return True

    if empremta and len(empremta) >= 60:
        for prev_emp in registre["empremtes"]:
            if len(prev_emp) >= 60 and SequenceMatcher(None, empremta, prev_emp).ratio() >= 0.80:
                return True

    return False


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
    registre = {"ids": [], "assumptes": [], "empremtes": []}
    if os.path.exists(FITXER_REGISTRE):
        try:
            with open(FITXER_REGISTRE, "r", encoding="utf-8") as f:
                dades = json.load(f)
                if isinstance(dades, list):
                    registre["ids"] = dades
                elif isinstance(dades, dict):
                    registre["ids"] = dades.get("ids", [])
                    registre["assumptes"] = dades.get("assumptes", [])
                    registre["empremtes"] = dades.get("empremtes", [])
        except Exception:
            pass
    return registre


def desar_registre_processats(registre):
    dades_netes = {
        "ids": registre["ids"][-500:],
        "assumptes": registre["assumptes"][-300:],
        "empremtes": registre["empremtes"][-300:],
    }
    with open(FITXER_REGISTRE, "w", encoding="utf-8") as f:
        json.dump(dades_netes, f, ensure_ascii=False, indent=2)


def obtenir_entrades_recents_wp():
    entrades = []
    try:
        for estat in ("publish", "draft"):
            r = requests.get(
                f"{WP_BASE_URL}/posts",
                params={"per_page": 40, "status": estat},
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


def extreure_text_pdf(dades_bytes):
    try:
        reader = PdfReader(io.BytesIO(dades_bytes))
        textos = []
        for page in reader.pages[:12]:
            t = page.extract_text() or ""
            if t.strip():
                textos.append(t.strip())
        return "\n\n".join(textos)
    except Exception as e:
        print(f"Avís llegint PDF: {e}")
        return ""


def extreure_text_docx(dades_bytes):
    try:
        doc = Document(io.BytesIO(dades_bytes))
        blocs = []
        for p in doc.paragraphs:
            if p.text.strip():
                blocs.append(p.text.strip())
        for table in doc.tables:
            for row in table.rows:
                celles = [c.text.strip() for c in row.cells if c.text.strip()]
                if celles:
                    blocs.append(" | ".join(celles))
        return "\n".join(blocs)
    except Exception as e:
        print(f"Avís llegint DOCX: {e}")
        return ""


def validar_imatge(dades_bytes):
    if not dades_bytes or len(dades_bytes) < 30 * 1024:
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        ample, alt = img.size
        format_img = (img.format or "").upper()
        if ample < 500 or alt < 250:
            return None
        if format_img not in ("JPEG", "PNG", "WEBP"):
            return None
        ext_map = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"), "WEBP": ("webp", "image/webp")}
        ext, mime = ext_map[format_img]
        return {"bytes": dades_bytes, "ext": ext, "mime": mime, "ample": ample, "alt": alt}
    except Exception:
        return None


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
        if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js")):
            continue
        vistes.add(u_clean)
        netes.append(u_clean)
    return netes[:2]


def llegir_enllac_nota_premsa(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    try:
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code != 200:
            return "", None
        soup = BeautifulSoup(r.text, "html.parser")

        img_valida = None
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            img_url = urljoin(url, og_img["content"].strip())
            try:
                r_img = requests.get(img_url, headers=headers, timeout=12)
                if r_img.status_code == 200:
                    img_valida = validar_imatge(r_img.content)
            except Exception:
                pass

        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        contenidor = soup.find("main") or soup.find("article") or soup.body or soup
        text = contenidor.get_text(separator="\n", strip=True)
        linies = [l.strip() for l in text.splitlines() if len(l.strip()) > 2]
        return "\n".join(linies)[:7000], img_valida
    except Exception as e:
        print(f"Avís llegint enllaç {url}: {e}")
        return "", None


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
            txt_pdf = extreure_text_pdf(payload)
            if len(txt_pdf.strip()) >= 80:
                adjunts_text.append(f"--- ADJUNT PDF ({filename or 'document.pdf'}) ---\n{txt_pdf[:9000]}")
            else:
                pdfs_escanejats.append(payload)
        elif (
            content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or filename_low.endswith(".docx")
        ):
            txt_doc = extreure_text_docx(payload)
            if txt_doc.strip():
                adjunts_text.append(f"--- ADJUNT WORD ({filename or 'document.docx'}) ---\n{txt_doc[:9000]}")
        elif content_type.startswith("image/") or filename_low.endswith((".jpg", ".jpeg", ".png", ".webp")):
            img_ok = validar_imatge(payload)
            if img_ok:
                imatges_candidates.append(img_ok)

    cos_text = "\n".join(text_pla).strip()
    cos_html = "\n".join(text_html).strip()
    if not cos_text and cos_html:
        soup = BeautifulSoup(cos_html, "html.parser")
        cos_text = soup.get_text(separator="\n", strip=True)

    enllacos = extreure_enllacos_utils(cos_html, cos_text)
    textos_web = []
    for u in enllacos:
        print(f"  Llegint enllaç extern del correu: {u}")
        txt_web, img_web = llegir_enllac_nota_premsa(u)
        if txt_web:
            textos_web.append(f"--- CONTINGUT ENLLAÇ ({u}) ---\n{txt_web}")
        if img_web and not imatges_candidates:
            imatges_candidates.append(img_web)

    imatges_candidates.sort(key=lambda x: x["ample"] * x["alt"], reverse=True)
    millor_imatge = imatges_candidates[0] if imatges_candidates else None

    return {
        "message_id": message_id,
        "assumpte": assumpte,
        "remitent": remitent,
        "data": data_str,
        "cos_text": cos_text[:6000],
        "adjunts_text": "\n\n".join(adjunts_text),
        "textos_web": "\n\n".join(textos_web),
        "enllacos": enllacos,
        "millor_imatge": millor_imatge,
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

    entrades_wp_str = "\n".join(f"- {t}" for t in entrades_existents_wp[:50])

    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.

TASCA 1 — FILTRATGE I CONTROL ESTRICTE DE DUPLICATS:
Analitza el correu rebut a hola@uepmallorca.app (incloent adjunts PDF, Word, enllaços o cartells).
Descarta'l (`"es_noticia_cultural_mallorca": false`) si es compleix qualsevol d'aquestes condicions:
- És spam, publicitat comercial, factures, butlletins automàtics sense notícia o correus personals/administratius.
- Tracta de política partidista, successos, esports, economia o notícies que NO són de cultura (arts escèniques, música, literatura, arts visuals, cinema, patrimoni, fires culturals o convocatòries artístiques).
- L'activitat té lloc fora de Mallorca (Eivissa, Menorca, Formentera, península o estranger), llevat de convocatòries d'àmbit balear obertes a creadors de Mallorca.
- És un esdeveniment ja passat o tracta del MATEIX acte, espectacle, llibre, exposició o nota de premsa que ja figura publicat o en esborrany en aquest llistat recent d'UEP! Mallorca (compara el tema, els protagonistes, l'espai i la data, encara que el titular o l'assumpte canviïn lleugerament):
{entrades_wp_str}

TASCA 2 — REDACCIÓ PERIODÍSTICA EN CATALÀ (REGLES UEP! MALLORCA):
Si el correu SÍ és una notícia cultural vàlida i NO duplicada de Mallorca (`"es_noticia_cultural_mallorca": true`), redacta la notícia en català a partir, EXCLUSIVAMENT, del material proporcionat, LLESTA PER PUBLICAR DIRECTAMENT al diari:
- Piràmide invertida i 5W al primer paràgraf (Qui, Què, Quan, On, Per què).
- Humanitza el text perquè la lectura sigui natural i fluida. Frases curtes, dinàmiques, amb vocabulari precís i ric, sense adjectius valoratius ni llenguatge institucional/administratiu. No utilitzis la primera persona ni emetis judicis personals.
- Base estricta: Extreu la màxima informació rellevant del text/adjunts/enllaç per crear un article complet, però NO inventis fets, NO facis suposicions i NO afegeixis dades (com preus o horaris) que no figurin al material original.
- Toponímia i noms propis: Escriu SEMPRE "Palma" (PROHIBIT escriure "Palma de Mallorca"). Respecta els noms propis, institucions i títols d'obres sense traduir-los ni adaptar-los.
- Estructura HTML: Divideix el text lògicament utilitzant només subtítols <h2> descriptius (NO utilitzis H3 ni H4). Aplica negretes exclusivament amb <strong>...</strong> a persones clau, municipis o espais culturals de Mallorca i dates rellevants.
- Densitat de paraula clau: Defineix una "frase_clau" de 2 a 4 paraules i assegura't que apareix de forma natural al "titol", al primer paràgraf (<p>), unes 2 vegades més al llarg del cos i dins de la "metadescripcio".
- Caixa de Dades Pràctiques: ÚNICAMENT si el material conté informació d'agenda (dates, hores, ubicació, preus), extreu-la i col·loca-la al final en format de lista de punts (<ul><li>...</li></ul>) sota un <h2>Dades pràctiques</h2>. Si NO és un esdeveniment amb dades d'agenda, omet aquesta secció.
- Sense blocs interns: NO afegeixis propostes de titulars, ni línia <hr>, ni posts per a xarxes socials dins del cos de l'article.
- Categoria: Tria una sola categoria d'aquesta llista exacta: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura:
{{
  "es_noticia_cultural_mallorca": true,
  "motiu_descart": "",
  "categoria_slug": "cultura",
  "titol": "Titular periodístic o SEO atractiu de màxim 60 caràcters",
  "frase_clau": "Frase clau objectiu SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de màxim 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "contingut_html": "<p>Cos complet de la notícia en HTML net...</p>"
}}
"""

    contents = [material_base]
    if correu["millor_imatge"]:
        contents.append(
            types.Part.from_bytes(
                data=correu["millor_imatge"]["bytes"],
                mime_type=correu["millor_imatge"]["mime"]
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


def pujar_imatge_wordpress(imatge_dict, titol_alt):
    if not imatge_dict:
        return None
    slug_nom = re.sub(r"[^a-z0-9]+", "-", titol_alt.lower()).strip("-")[:50] or "premsa-uep"
    nom_fitxer = f"{slug_nom}.{imatge_dict['ext']}"
    headers = {
        "Content-Disposition": f'attachment; filename="{nom_fitxer}"',
        "Content-Type": imatge_dict["mime"],
    }
    try:
        r = requests.post(
            f"{WP_BASE_URL}/media",
            headers=headers,
            data=imatge_dict["bytes"],
            auth=WP_AUTH,
            timeout=30
        )
        if r.status_code in (200, 201):
            media_id = r.json().get("id")
            requests.post(
                f"{WP_BASE_URL}/media/{media_id}",
                json={"alt_text": titol_alt, "title": titol_alt},
                auth=WP_AUTH,
                timeout=15
            )
            print(f"  Imatge pujada a WordPress (ID {media_id}, {imatge_dict['ample']}x{imatge_dict['alt']} px)")
            return media_id
    except Exception as e:
        print(f"Avís pujant imatge a WordPress: {e}")
    return None


def obtenir_id_categoria_wp(slug):
    for candidat in (slug, "cultura", "altres"):
        try:
            r = requests.get(
                f"{WP_BASE_URL}/categories",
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


def crear_entrada_wordpress(article, imatge_dict):
    titol = normalitzar_toponim_palma((article.get("titol") or "").strip())
    metadesc = normalitzar_toponim_palma((article.get("metadescripcio") or "").strip())
    frase_clau = normalitzar_toponim_palma((article.get("frase_clau") or "").strip())
    contingut = netejar_html(article.get("contingut_html") or "")
    cat_ids = obtenir_id_categoria_wp(article.get("categoria_slug", "cultura"))
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))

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

    media_id = pujar_imatge_wordpress(imatge_dict, titol)
    if media_id:
        payload["featured_media"] = media_id

    resp = requests.post(f"{WP_BASE_URL}/posts", auth=WP_AUTH, json=payload, timeout=30)
    resp.raise_for_status()
    dades = resp.json()
    print(f"  -> Entrada creada ({ESTAT_PUBLICACIO}): [{titol}] ID: {dades.get('id')} (Imatge: {media_id or 'Sense imatge'})")
    return f"{titol} — {metadesc}"


def executar_lector():
    registre = carregar_registre_processats()
    set_ids = set(registre["ids"])
    entrades_wp = obtenir_entrades_recents_wp()

    data_des_de = (datetime.now() - timedelta(days=DIES_ENRERE_CORREUS)).strftime("%d-%b-%Y")
    print(f"Connectant a {IMAP_HOST} ({IMAP_USER}) per revisar correus des de {data_des_de}...")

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
        assumpte_norm = normalitzar_assumpte(assumpte_prev)
        print(f"\nAnalitzant nou correu: {assumpte_prev}")

        if es_correu_duplicat(assumpte_norm, "", registre):
            print("  -> Descartat per duplicat d'assumpte (ja processat anteriorment).")
            registre["ids"].append(msg_id)
            set_ids.add(msg_id)
            continue

        _, msg_data = mail.fetch(num, "(BODY.PEEK[])")
        if not msg_data or not msg_data[0]:
            continue

        correu = parsejar_correu(msg_data[0][1])
        if not correu["message_id"]:
            correu["message_id"] = msg_id

        empremta = calcular_empremta(correu)
        if es_correu_duplicat(assumpte_norm, empremta, registre):
            print("  -> Descartat per duplicat de contingut (ja processat anteriorment).")
            registre["ids"].append(msg_id)
            set_ids.add(msg_id)
            if assumpte_norm:
                registre["assumptes"].append(assumpte_norm)
            continue

        try:
            resultat = processar_amb_gemini(correu, entrades_wp)
            if resultat.get("es_noticia_cultural_mallorca"):
                resum_nova = crear_entrada_wordpress(resultat, correu["millor_imatge"])
                entrades_wp.insert(0, f"{correu['assumpte']} | {resum_nova}")
            else:
                print(f"  -> Descartat: {resultat.get('motiu_descart', 'No és notícia cultural de Mallorca')}")

            registre["ids"].append(msg_id)
            set_ids.add(msg_id)
            if assumpte_norm:
                registre["assumptes"].append(assumpte_norm)
            if empremta:
                registre["empremtes"].append(empremta)
            comptador_nous += 1
            time.sleep(2)
        except Exception as e:
            print(f"  Error processant correu '{assumpte_prev}': {e}")

    mail.logout()
    desar_registre_processats(registre)
    print(f"\nRevisió completada. Correus nous processats en aquesta tanda: {comptador_nous}")


if __name__ == "__main__":
    executar_lector()
