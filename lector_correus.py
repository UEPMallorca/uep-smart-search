import os
import re
import io
import json
import time
import shutil
import socket
import subprocess
import tempfile
import html as html_lib
import hashlib
import zipfile
import imaplib
import email
import unicodedata
import xml.etree.ElementTree as ET
from email.header import decode_header
from email.utils import parseaddr
from urllib.parse import urljoin, urlparse, parse_qs, parse_qsl, urlencode, urlunparse, unquote
from datetime import datetime, timedelta
import urllib3
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from docx import Document
from PIL import Image, ImageFilter, ImageEnhance
from google import genai
from google.genai import types

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- CONFIGURACIÓ ---
ESTAT_PUBLICACIO = "publish"
DIES_ENRERE_CORREUS = 5
FITXER_REGISTRE = "correus_processats.json"
MAX_CORREUS_PER_EXECUCIO = 20
IGNORAR_REGISTRE = os.environ.get("IGNORAR_REGISTRE", "false").lower() == "true"
MAX_MIDA_IMATGE_PX = 1200
MAX_MIDA_IMATGE_LECTURA_PX = 1600
MAX_VIDEOS_YOUTUBE = 2

# Remitents verificats del sistema d'edició (no es descarten mai, però sempre es redacten sota les mateixes normes en català)
CORREUS_EDITOR = ("hola@salseoapp.com",)
DOMINIS_INTERNS_IGNORAR = ("salseoapp.com", "uepmallorca.app")

# Autors de cròniques externes (es publiquen íntegrament sense modificar ni una paraula i amb la seva firma)
AUTORS_CRONIQUES = [
    {
        "nom_canon": "Tino Martínez",
        "alies": ["tino martínez", "tino martinez"],
        "emails": [],
        "nomes_signatura_text": True,
        "categoria_forzada": None,
        "wp_user_id": None,
    },
    {
        "nom_canon": "E. Soriano",
        "alies": ["e. soriano", "eduard soriano", "e soriano"],
        "emails": [],
        "nomes_signatura_text": False,
        "categoria_forzada": None,
        "wp_user_id": None,
    },
    {
        "nom_canon": "Antonio Miguel Morales",
        "alies": [
            "antonio miguel morales",
            "antonio m. morales",
            "antonio m morales",
            "antonio morales",
            "a. m. morales",
            "a. miguel morales",
        ],
        "emails": [],
        "nomes_signatura_text": False,
        "categoria_forzada": None,
        "wp_user_id": None,
    },
    {
        "nom_canon": "Perico Gual",
        "alies": ["perico gual", "pere gual", "perico gual de torrella"],
        "emails": [],
        "nomes_signatura_text": False,
        "categoria_forzada": "cinema",
        "wp_user_id": None,
    },
]
# --------------------

MODELS_CLASSIFICACIO = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"]
MODELS_REDACCIO = ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"]

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

_ESTAT_WP = {"connect_timeout": False}

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
    "Upgrade-Insecure-Requests": "1",
}

IMAP_HOST = os.environ["IMAP_HOST"]
IMAP_USER = os.environ["IMAP_USER"]
IMAP_PASSWORD = os.environ["IMAP_PASSWORD"]

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

SCHEMA_FASE1 = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "es_embargada": types.Schema(type=types.Type.BOOLEAN),
        "es_noticia_cultural_mallorca": types.Schema(type=types.Type.BOOLEAN),
        "motiu_descart": types.Schema(type=types.Type.STRING),
        "categoria_slug": types.Schema(type=types.Type.STRING),
        "titol": types.Schema(type=types.Type.STRING),
        "frase_clau": types.Schema(type=types.Type.STRING),
        "metadescripcio": types.Schema(type=types.Type.STRING),
        "etiquetes": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
        "esdeveniment_data_iso": types.Schema(type=types.Type.STRING),
        "esdeveniment_hora_iso": types.Schema(type=types.Type.STRING),
        "esdeveniment_lloc": types.Schema(type=types.Type.STRING),
        "videos_youtube_valids": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER)),
    },
    required=[
        "es_embargada",
        "es_noticia_cultural_mallorca",
        "motiu_descart",
        "categoria_slug",
        "titol",
        "frase_clau",
        "metadescripcio",
        "etiquetes",
        "esdeveniment_data_iso",
        "esdeveniment_hora_iso",
        "esdeveniment_lloc",
        "videos_youtube_valids",
    ],
)

SCHEMA_CRONICA = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "categoria_slug": types.Schema(type=types.Type.STRING),
        "titol": types.Schema(type=types.Type.STRING),
        "frase_clau": types.Schema(type=types.Type.STRING),
        "metadescripcio": types.Schema(type=types.Type.STRING),
        "etiquetes": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
    },
    required=[
        "categoria_slug",
        "titol",
        "frase_clau",
        "metadescripcio",
        "etiquetes",
    ],
)

SCHEMA_SELECCIO_IMATGE = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "index_escollit": types.Schema(type=types.Type.INTEGER),
        "motiu": types.Schema(type=types.Type.STRING),
        "imatges_rebutjades_firma_o_dades": types.Schema(
            type=types.Type.ARRAY,
            items=types.Schema(type=types.Type.INTEGER),
        ),
    },
    required=["index_escollit", "motiu", "imatges_rebutjades_firma_o_dades"],
)

PATRO_YOUTUBE_ID = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?"
    r"(?:(?:youtube|youtube-nocookie)\.com/(?:watch\?(?:[^\"'\s<>]*&)?v=|embed/|shorts/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)

DOMINIS_TRACKING_VIDEO = (
    "list-manage.com", "mailchi.mp", "acblnk.com", "hubspot",
    "mailjet", "sendgrid", "brevo", "sendinblue", "mj.am",
)

PARAULES_LINK_VIDEO_TRACKING = (
    "youtube", "video", "vídeo", "videoclip", "trailer", "tràiler",
    "teaser", "clip", "mira el", "ver el", "veure el", "ver vídeo", "veure vídeo",
)

DOMINIS_DESCARREGA_FOTOS = (
    "drive.google.com", "docs.google.com", "dropbox.com", "1drv.ms",
    "onedrive.live.com", "sharepoint.com", "wetransfer.com", "we.tl",
    "gofile.me", "gofile.io", "flickr.com", "photos.app.goo.gl", "box.com", "mega.nz",
)

DOMINIS_ENLLAC_IGNORAR = (
    "instagram.com", "facebook.com", "twitter.com", "x.com", "youtube.com",
    "youtu.be", "youtube-nocookie.com", "tiktok.com", "linkedin.com", "whatsapp.com", "t.me",
    "maps.google", "goo.gl", "google.com/maps", "mailchimp.com", "list-manage.com",
    "images.acblnk.com", "viewstripo.email", "stripo.email",
    "aepd.es", "boe.es", "w3.org", "schemas.microsoft.com",
    "eadministracio.cat",
    "salseoapp.com", "uepmallorca.app",
    "we.tl", "wetransfer.com", "gofile.me", "gofile.io",
    "drive.google.com", "docs.google.com", "dropbox.com", "1drv.ms",
    "onedrive.live.com", "sharepoint.com", "photos.app.goo.gl",
    "flickr.com", "box.com", "mega.nz",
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
    "ver-online", "browser", "mirror", "preferencias", "suscripcion",
    "seu-electronica", "sede-electronica", "/newform/", "/profile/"
)

RUTES_INDEX_GENERIQUES = {
    "noticies", "noticias", "actualitat", "actualidad", "agenda", "cultura",
    "espectacles", "programacio", "programacion", "calendari", "calendario",
    "esdeveniments", "eventos", "sala-de-premsa", "sala-de-prensa", "premsa", "prensa"
}

TEXTOS_ENLLAC_IGNORAR = (
    "haz clic aquí", "clic aquí", "fes clic aquí", "ver en el navegador",
    "veure al navegador", "versión web", "versió web", "darse de baja",
    "donar-se de baixa", "política de privacidad", "aviso legal"
)

TEXTOS_ENLLAC_PRIORITARIS = (
    "ver libro", "veure llibre", "ver selección", "veure selecció",
    "más información", "més informació", "aquí", "nota de prensa", "nota de premsa",
    "material gràfic", "material gráfico", "llegir", "leer", "web",
    "pàgina web", "sitio web", "entrades", "entradas", "notícia", "noticia"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "favicon", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "signature", "signatura", "firma",
    "footer", "header", "capcalera", "cabecera", "pie-de-pagina", "peu-de-pagina",
    "escudo", "escut", "banner", "franja", "separador", "divider", "bullet",
    "fletxa", "flecha", "arrow", "marca-consell", "marca_consell", "cunya", "cunyalila",
    "placeholder", "default", "avatar", "spinner", "loading", "qr",
    "viewstripo.email", "stripo.email", "hero-poster", "home_feature",
    "wetransfer.com", "gofile.me", "gofile.io", "ajuntament-de-palma", "ajuntament_palma",
    "cta-cercador", "cercador-noticies", "sala_plens",
    "monkey_rewards", "intuit-mc-rewards"
)

PATRO_FIRMA_NOM_ARXIU = re.compile(
    r"(?:signatura|signature|outlook[-_]|vcard|mail[-_]sig|email[-_]sig|"
    r"pie[-_]de[-_]pagina|peu[-_]de[-_]pagina|footer|"
    r"tarjeta[-_\s]*visita|targeta[-_\s]*visita|business[-_\s]*card|contact[-_\s]*card)",
    re.IGNORECASE,
)

PATRO_FIRMA_PARAULA = re.compile(
    r"(?:^|[_\-\s/])(?:mi[_\-\s]?)?firma(?:$|[_\-\s/.])",
    re.IGNORECASE,
)

PATRO_EXCEPCIO_FIRMA_CULTURAL = re.compile(
    r"(?:llibre|libro|ejemplar|exemplar|autor|autores|disc|disco|contract|acord|conveni|manifest)",
    re.IGNORECASE,
)

PATRO_BLOC_FIRMA_HTML = re.compile(
    r"(?:^|[\s_-])(?:signature|signatura|firma|gmail_signature|outlook[-_]?sig(?:nature)?|"
    r"moz-signature|apple-mail-sig|mail[-_]?sig)(?:$|[\s_-])",
    re.IGNORECASE,
)

PATRO_TEXT_DESCARREGA_FOTOS = re.compile(
    r"\b(?:"
    r"descarg(?:a|ar)\s+(?:de\s+)?im[aá]genes|"
    r"desc[aà]rreg(?:a|ar)\s+(?:d'|de\s+)?imatges|"
    r"descarg(?:a|ar)\s+fotos|descarreg(?:a|ar)\s+fotos|"
    r"material\s+gr[aàá]fic[o]?|"
    r"fotos?\s+(?:en\s+)?alta|im[aá]genes?\s+(?:en\s+)?alta|imatges?\s+(?:en\s+)?alta|"
    r"galer[ií]a\s+de\s+fotos|carpeta\s+de\s+(?:fotos|im[aá]genes|imatges)"
    r")\b",
    re.IGNORECASE,
)

PATRO_COMIAT_FIRMA = re.compile(
    r"\b(?:"
    r"cordialment|atentament|salutacions(?:\s+cordials)?|una\s+abra[cç]ada|"
    r"un\s+saludo|saludos(?:\s+cordiales)?|atentamente|recibe\s+un\s+cordial|un\s+abrazo|"
    r"best\s+regards|kind\s+regards|warm\s+regards|sincerely"
    r")\b",
    re.IGNORECASE,
)

PATRO_AVIS_LEGAL_CORREU = re.compile(
    r"\b(?:"
    r"confidencial(?:itat|idad)?|rgpd|lopd|protecci[oó]n?\s+de\s+d(?:at|ad)es|"
    r"exclusivament(?:e)?\s+a(?:l\s+seu|\s+su)\s+destinatari|"
    r"av[ií]s\s+legal|aviso\s+legal"
    r")\b",
    re.IGNORECASE,
)

PATRO_DRUPAL_STYLE_IMG = re.compile(
    r"^(https?://[^/]+/sites/[^/]+/files/)styles/[^/]+/public/([^?#]+)",
    re.IGNORECASE,
)

EXTENSIONS_IMATGE = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff")
EXTENSIONS_NO_IMATGE = (
    ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".csv",
    ".xls", ".xlsx", ".ppt", ".pptx", ".zip", ".rar", ".7z",
    ".mp3", ".wav", ".mp4", ".mov", ".avi", ".webm",
)

PARAMETRES_RASTREIG = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "mc_cid", "mc_eid", "fbclid", "gclid", "_hsenc", "_hsmi"
}

STOPWORDS_SLUG_WEB = {
    "amb", "per", "dels", "les", "del", "una", "uns", "unes", "que", "mes",
    "sobre", "entre", "des", "com", "nota", "premsa", "mallorca", "palma",
    "consell", "ajuntament", "govern", "illes", "balears"
}

PATRONS_EMBARGAMENT_PREMSA = (
    re.compile(
        r"\b(?:not[ií]cia|nota(?:\s+de\s+pre(?:msa|nsa))?|informaci[oó]n?|comunicat|comunicado|contingut|contenido|material)\s+embargad[ao]s?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bembargad[ao]s?\s+(?:fins|hasta|until)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:sota|bajo|under)\s+embarg(?:ament|o)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bembargo\s+(?:de\s+pre(?:msa|nsa)|informativo|informatiu|editorial)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:prohibit|prohibida|no)\s+(?:la\s+seva\s+)?(?:publicaci[oó]n?|difusi[oó]n?|publicar|difondre|difundir)\s+(?:fins|hasta|abans|antes)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:\[?\s*embargad[ao]\s*\]?)\s*[:\-!]",
        re.IGNORECASE | re.MULTILINE,
    ),
)

PATRONS_FARCIMENT_INSTITUCIONAL = (
    re.compile(
        r"^(?:tota\s+la\s+informaci[oó]|tots\s+els\s+detalls|el\s+programa\s+complet)\s+"
        r"(?:institucional|completa|detallada|addicional|del\s+cicle|de\s+l'esdeveniment)?\s*"
        r"(?:es\s+troba|est[aà]|es\s+pot|es\s+poden)\s+"
        r"(?:accessible|disponible|consultar|trobar)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:per\s+a\s+m[eé]s\s+informaci[oó]|m[eé]s\s+informaci[oó])\s*"
        r"(?:,?\s*(?:podeu|es\s+pot)\s+(?:consultar|visitar|accedir)|a\s+(?:la\s+p[aà]gina|el\s+web|el\s+portal)|al\s+web)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:la\s+informaci[oó]\s+institucional|la\s+nota\s+completa)\s+"
        r"(?:es\s+troba|est[aà])\s+(?:accessible|disponible)\b",
        re.IGNORECASE,
    ),
)

PATRONS_FITXA_EDITORIAL = (
    re.compile(r"\b\d{1,5}\s*p[aà]gines\b", re.IGNORECASE),
    re.compile(r"\b(?:carton[eé]|r[uú]stica|tapa\s+dura|tapa\s+tova|enquadernaci[oó]|sobrecoberta|solapes)\b", re.IGNORECASE),
    re.compile(r"\b(?:isbn|dip[oò]sit\s+legal|p\.?v\.?p\.?)\b", re.IGNORECASE),
    re.compile(r"\b\d+(?:[.,]\d{1,2})?\s*(?:euros|€)\b", re.IGNORECASE),
)

PATRO_SALVAGUARDA_FITXA = re.compile(
    r"\b(?:entrada|entrades|taquilla|concert|espectacle|funci[oó]|teatre|"
    r"subvenci[oó]|pressupost|dotaci[oó]|inversi[oó]|beca|premi|"
    r"presentaci[oó]|es\s+presenta|dilluns|dimarts|dimecres|dijous|divendres|dissabte|diumenge)\b",
    re.IGNORECASE,
)

SOROLL_OLE2_DOC = (
    "Root Entry", "WordDocument", "SummaryInformation", "DocumentSummaryInformation",
    "CompObj", "MsoDataStore", "Microsoft Word", "Normal.dot", "Times New Roman",
    "Calibri", "Word.Document", "HYPERLINK", "MERGEFORMAT", "PAGEREF", "bjbj"
)


def _ips_host(host, port=None):
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return {item[4][0] for item in infos if item and item[4]}
    except Exception:
        return set()


def _mateixa_ip_que_wp(host_imap):
    ips_wp = _ips_host("uepmallorca.app", 443)
    ips_imap = _ips_host(host_imap, 993)
    return bool(ips_wp and ips_imap and (ips_wp & ips_imap))


def _extreure_bytes_fetch(fetch_data):
    if not fetch_data:
        return None
    for item in fetch_data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            return bytes(item[1])
    return None


def _obtenir_nom_fitxer_part(part):
    nom = part.get_filename()
    if nom:
        return decodificar_capcalera(nom).strip()

    for header_name, param_name in (("content-disposition", "filename"), ("content-type", "name")):
        val = part.get_param(param_name, header=header_name)
        if isinstance(val, tuple) and len(val) >= 3:
            try:
                return val[2].encode("latin-1").decode(val[0] or "utf-8", errors="replace").strip()
            except Exception:
                return str(val[2]).strip()
        if val:
            return decodificar_capcalera(str(val)).strip()

    for hdr in (part.get("Content-Disposition") or "", part.get("Content-Type") or ""):
        m = re.search(r'(?:filename|name)\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', hdr, flags=re.IGNORECASE)
        if m:
            return decodificar_capcalera(m.group(1)).strip()

    return ""


def _normalitzar_sense_accents(text):
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def netejar_etiqueta_spam(text):
    """Elimina marques com [SPAM], SPAM:, spam -, **SPAM** o similars sense alterar el contingut."""
    if not text:
        return ""
    net = re.sub(r"[\[\(]\s*\*?\s*spam\s*\*?\s*[\]\)]", " ", text, flags=re.IGNORECASE)
    net = re.sub(r"(?im)^\s*\*?\s*spam\s*\*?\s*[:\-–—|]+\s*", "", net)
    net = re.sub(r"\s*\*?\s*\bspam\b\s*\*?\s*[:\-–—|]*\s*", " ", net, flags=re.IGNORECASE)
    net = re.sub(r"[ \t]{2,}", " ", net)
    return net.strip(" -–—|:")


def es_correu_editor(*capcaleres):
    for cap in capcaleres:
        if not cap:
            continue
        cap_str = str(cap).lower()
        if any(adreca in cap_str for adreca in CORREUS_EDITOR):
            return True
    return False


def es_remitent_cronista(remitent_capcalera):
    nom_remitent, adreca_remitent = parseaddr(remitent_capcalera or "")
    remitent_norm = _normalitzar_sense_accents(f"{nom_remitent} {adreca_remitent}")
    adreca_low = adreca_remitent.strip().lower()
    for autor in AUTORS_CRONIQUES:
        if autor.get("nomes_signatura_text", False):
            continue
        emails_autor = [e.strip().lower() for e in autor.get("emails", [])]
        if adreca_low and adreca_low in emails_autor:
            return True
        alies_norm = [_normalitzar_sense_accents(a) for a in ([autor["nom_canon"]] + autor.get("alies", []))]
        if any(al and al in remitent_norm for al in alies_norm):
            return True
    return False


def _es_url_index_generic(url):
    try:
        parsed = urlparse(url)
        if parsed.query:
            return False
        segments = [s.lower() for s in parsed.path.split("/") if s]
        if not segments:
            return True
        if segments[-1] in RUTES_INDEX_GENERIQUES:
            return True
        if len(segments) == 1 and segments[0] in ("ca", "es", "en"):
            return True
        return False
    except Exception:
        return False


def _parsejar_json_segur(text_resposta):
    txt = (text_resposta or "").strip()
    txt = re.sub(r"^```json\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*```$", "", txt)
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def detectar_embargo_premsa(correu):
    blocs_revisio = [
        correu.get("assumpte") or "",
        correu.get("cos_text") or "",
        correu.get("adjunts_text") or "",
        correu.get("textos_web") or "",
    ]
    text_complet = "\n".join(blocs_revisio)
    for patro in PATRONS_EMBARGAMENT_PREMSA:
        m = patro.search(text_complet)
        if m:
            return m.group(0).strip()
    return ""


def normalitzar_toponim_palma(text):
    if not text:
        return text
    text_net = netejar_etiqueta_spam(text)
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text_net, flags=re.IGNORECASE)


def _eliminar_paragrafs_farciment_institucional(soup):
    for p in list(soup.find_all("p")):
        text_p = p.get_text(" ", strip=True)
        if not text_p or len(text_p) > 220:
            continue
        if any(patro.search(text_p) for patro in PATRONS_FARCIMENT_INSTITUCIONAL):
            p.decompose()


def _eliminar_frases_fitxa_editorial(soup):
    """Elimina frases soltes de fitxa comercial de llibre (pàgines + cartoné/ISBN/preu) sense tocar entrades ni actes."""
    for p in list(soup.find_all("p")):
        if p.find(["ul", "ol", "table"]):
            continue
        inner_html = p.decode_contents()
        frases = re.split(r'(?<=[.!?])\s+(?=(?:<[^>]+>)*[A-ZÀ-Ý«"“])', inner_html)
        conservades = []
        canviat = False

        for frag in frases:
            pla = BeautifulSoup(frag, "html.parser").get_text(" ", strip=True)
            es_fitxa_pura = (
                len(pla) <= 220
                and not re.search(r"<a\b", frag, re.IGNORECASE)
                and not PATRO_SALVAGUARDA_FITXA.search(pla)
                and sum(1 for pat in PATRONS_FITXA_EDITORIAL if pat.search(pla)) >= 2
            )
            if es_fitxa_pura:
                canviat = True
            else:
                conservades.append(frag)

        if canviat:
            if conservades:
                nou_inner = " ".join(conservades).strip()
                p.clear()
                frag_soup = BeautifulSoup(nou_inner, "html.parser")
                for node in list(frag_soup.contents):
                    p.append(node)
            else:
                p.decompose()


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
    if not domini or domini in DOMINIS_CORREU_GENERIC or domini in DOMINIS_INTERNS_IGNORAR:
        return ""
    if any(domini.endswith(f".{gen}") for gen in DOMINIS_CORREU_GENERIC):
        return ""
    if any(domini.endswith(f".{dom}") for dom in DOMINIS_INTERNS_IGNORAR):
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
            es_400 = ("400" in err_str or "INVALID_ARGUMENT" in err_str)
            if ("thinking" in err_str.lower() or es_400) and getattr(config, "thinking_config", None) is not None:
                try:
                    config_sense_thinking = config.model_copy(update={"thinking_config": None})
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=config_sense_thinking
                    )
                    return resp, model_name
                except Exception as e2:
                    err_str = str(e2)
                    e = e2
            if any(cod in err_str for cod in ("400", "INVALID_ARGUMENT", "404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                print(f"  Avís: model {model_name} ha fallat ({err_str[:120]}), provant següent...")
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


def _peticio_http_externa(url, extra_headers=None, timeout=22):
    headers = dict(BROWSER_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    try:
        return requests.get(url, headers=headers, timeout=timeout, allow_redirects=True, verify=True)
    except requests.exceptions.SSLError:
        print(f"  Avís certificat SSL a {url[:75]}, reintentant sense verificació...")
        return requests.get(url, headers=headers, timeout=timeout, allow_redirects=True, verify=False)


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=(10, 40)):
    headers = {"User-Agent": BROWSER_HEADERS
