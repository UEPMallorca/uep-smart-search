import os
import re
import io
import base64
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
from difflib import SequenceMatcher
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

# Control antiduplicats determinista
MIN_CHARS_HUELLA_DUPLICAT = 120
LLINDAR_SIMILITUD_TEXT_TANDA = 0.90
LLINDAR_SIMILITUD_TITOL_WP = 0.82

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
        "es_cronica_o_cobertura_posterior": types.Schema(type=types.Type.BOOLEAN),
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
        "es_cronica_o_cobertura_posterior",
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
    "images.acblnk.com", "viewstripo.email", "stripo.email", "avast.com",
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
    "unsubscribe", "baixa", "baja", "privacidad", "privacitat", "privadesa", "privacy",
    "cookies", "aviso-legal", "avis-legal", "legal", "gestionar-suscripcion",
    "proteccion-datos", "proteccio-dades", "webversion", "view-email",
    "ver-online", "browser", "mirror", "preferencias", "suscripcion",
    "seu-electronica", "sede-electronica", "/newform/", "/profile/",
    "wp-admin/admin-ajax.php"
)

RUTES_INDEX_GENERIQUES = {
    "noticies", "noticias", "actualitat", "actualidad", "agenda", "cultura",
    "espectacles", "programacio", "programacion", "calendari", "calendario",
    "esdeveniments", "eventos", "sala-de-premsa", "sala-de-prensa", "premsa", "prensa"
}

TEXTOS_ENLLAC_IGNORAR = (
    "haz clic aquí", "clic aquí", "fes clic aquí", "ver en el navegador",
    "veure al navegador", "versión web", "versió web", "darse de baja",
    "donar-se de baixa", "política de privacidad", "política de privadesa", "aviso legal"
)

TEXTOS_ENLLAC_PRIORITARIS = (
    "ver libro", "veure llibre", "ver selección", "veure selecció",
    "más información", "més informació", "aquí", "nota de prensa", "nota de premsa",
    "material gràfic", "material gráfico", "llegir", "leer", "web",
    "pàgina web", "sitio web", "entrades", "entradas", "notícia", "noticia"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "favicon", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer",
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
    r"(?:outlook[-_]|vcard|mail[-_]sig|email[-_]sig|"
    r"pie[-_]de[-_]pagina|peu[-_]de[-_]pagina|footer|"
    r"tarjeta[-_\s]*visita|targeta[-_\s]*visita|business[-_\s]*card|contact[-_\s]*card)",
    re.IGNORECASE,
)

PATRO_FIRMA_PARAULA = re.compile(
    r"(?:^|[_\-\s/])(?:mi[_\-\s]?)?(?:firma|signatura|signature)(?:$|[_\-\s/.])",
    re.IGNORECASE,
)

PATRO_EXCEPCIO_FIRMA_CULTURAL = re.compile(
    r"(?:llibre|libro|ejemplar|exemplar|autor|autores|disc|disco|contract|acord|conveni|manifest|pacte|protocol|acta|premi|medalla|homenatge)",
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

PATRO_ADAPTIVE_MEDIA_ID = re.compile(
    r"/o/adaptive-media/image/(\d+)/([^/]+)/",
    re.IGNORECASE,
)

PATRO_ASSUMPTE_CORRECCIO = re.compile(
    r"\b(?:"
    r"corregit|corregida|corregido|"
    r"rectificaci[oó]n?|fe\s+de\s+erratas?|errat(?:a|es|as)|esmena|"
    r"nou\s+cartell|cartell\s+nou|nuevo\s+cartel|"
    r"actualitzat|actualitzada|actualizado|actualizada"
    r")\b",
    re.IGNORECASE,
)

STOPWORDS_TITOL_DUPLICAT = {
    "amb", "per", "dels", "les", "del", "una", "uns", "unes", "que", "mes",
    "sobre", "entre", "des", "com", "los", "las", "con", "por", "para",
    "palma", "mallorca", "concert", "teatre", "exposicio", "auditorium",
    "principal", "trui", "caixaforum", "cultura", "cultural", "presenta",
    "nou", "nova", "nous", "noves", "llibre", "obra", "novetat", "estrena",
}

EXTENSIONS_IMATGE = (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff")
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
        val = part.get_param(param_name, header_name=header_name)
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


def es_assumpte_correccio(assumpte):
    """Detecta reenviaments amb correccions reals (p. ex. cartell corregit o rectificació)."""
    return bool(PATRO_ASSUMPTE_CORRECCIO.search(assumpte or ""))


def _normalitzar_text_duplicat(text):
    net = netejar_etiqueta_spam(text or "")
    net = re.sub(r"https?://\S+", " ", net)
    net = _normalitzar_sense_accents(net)
    net = re.sub(r"[^a-z0-9]+", " ", net)
    return re.sub(r"\s+", " ", net).strip()


def calcular_huella_contingut(*blocs_text):
    """Retorna (sha256, text_normalitzat) si el contingut supera el mínim de longitud; si no, ('', '')."""
    unit = "\n".join(b for b in blocs_text if b and str(b).strip())
    norm = _normalitzar_text_duplicat(unit)
    if len(norm) < MIN_CHARS_HUELLA_DUPLICAT:
        return "", ""
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    return digest, norm


def _es_text_quasi_duplicat(text_norm, textos_vistos_tanda, llindar=LLINDAR_SIMILITUD_TEXT_TANDA):
    if not text_norm or not textos_vistos_tanda:
        return False
    mostra_nova = text_norm[:2500]
    len_nova = len(mostra_nova)
    for prev in textos_vistos_tanda:
        mostra_prev = prev[:2500]
        len_prev = len(mostra_prev)
        if not len_prev:
            continue
        if min(len_nova, len_prev) / float(max(len_nova, len_prev)) < (llindar - 0.08):
            continue
        if SequenceMatcher(None, mostra_nova, mostra_prev).ratio() >= llindar:
            return True
    return False


def _titol_duplicat_en_wp(
    titol_nou,
    entrades_wp,
    dies_marge=DIES_ENRERE_CORREUS,
    llindar=LLINDAR_SIMILITUD_TITOL_WP,
    nomes_exacte=False,
):
    """Comprova si el titular generat coincideix o és quasi idèntic a una entrada recent de WordPress."""
    nou_norm = _normalitzar_text_duplicat(titol_nou)
    if len(nou_norm) < 15:
        return False, ""

    tokens_nous = {
        w for w in nou_norm.split()
        if len(w) >= 3 and w not in STOPWORDS_TITOL_DUPLICAT
    }
    data_limit = (datetime.now() - timedelta(days=dies_marge)).date()

    for ent in (entrades_wp or []):
        m_data = re.match(r"^\[(\d{4}-\d{2}-\d{2})\]\s*(.*)$", ent.strip())
        if m_data:
            try:
                data_ent = datetime.strptime(m_data.group(1), "%Y-%m-%d").date()
                if data_ent < data_limit:
                    continue
            except Exception:
                pass
            resta = m_data.group(2)
        else:
            resta = ent.strip()

        titol_ent_brut = resta.split(" — ")[0].strip()
        ent_norm = _normalitzar_text_duplicat(titol_ent_brut)
        if not ent_norm:
            continue

        if nou_norm == ent_norm:
            return True, titol_ent_brut

        if nomes_exacte:
            continue

        ratio = SequenceMatcher(None, nou_norm, ent_norm).ratio()
        if ratio >= llindar:
            tokens_ent = {
                w for w in ent_norm.split()
                if len(w) >= 3 and w not in STOPWORDS_TITOL_DUPLICAT
            }
            if tokens_nous and tokens_ent:
                jaccard = len(tokens_nous & tokens_ent) / float(len(tokens_nous | tokens_ent))
                if jaccard >= 0.65:
                    return True, titol_ent_brut

    return False, ""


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


def _desembolicar_url_newsletter(url):
    """Extreu la URL real de links codificats en Base64 (p. ex. The Newsletter Plugin de la UIB: ?action=tnptr&nltr=...)."""
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        nltr = (qs.get("nltr") or [""])[0].strip()
        if nltr:
            pad = "=" * (-len(nltr) % 4)
            decoded = base64.b64decode(nltr + pad).decode("utf-8", errors="ignore")
            m = re.search(r"(https?://[^;\s\"'<>]+)", decoded)
            if m:
                desti = m.group(1).strip()
                if "wp-admin/admin-ajax.php" not in desti.lower():
                    return desti
    except Exception:
        pass
    return url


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
    headers = {"User-Agent": BROWSER_HEADERS["User-Agent"]}
    endpoints = [f"{WP_BASE_URL}{ruta}", f"{WP_ALT_BASE_URL}{ruta}"]
    ultim_error = None

    for endpoint in endpoints:
        timeouts_conn = 0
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
                _ESTAT_WP["connect_timeout"] = False
                if r.status_code == 429:
                    espera = min(max(int(r.headers.get("Retry-After", 12 * (intent + 1))), 8), 40)
                    print(f"  Avís límit temporal WP (429) a {ruta}. Esperant {espera}s...")
                    ultim_error = RuntimeError(f"HTTP 429 a {endpoint}")
                    time.sleep(espera)
                    continue
                if r.status_code >= 500:
                    ultim_error = RuntimeError(f"HTTP {r.status_code} a {endpoint}")
                    time.sleep(4 * (intent + 1))
                    continue
                return r
            except requests.exceptions.ConnectTimeout as e:
                ultim_error = e
                timeouts_conn += 1
                if timeouts_conn < 2:
                    time.sleep(4)
                else:
                    _ESTAT_WP["connect_timeout"] = True
                    break
            except Exception as e:
                ultim_error = e
                time.sleep(4 * (intent + 1))
        if timeouts_conn >= 2:
            break  # Mateixa IP i port 443: index.php?rest_route= no evita el bloqueig
    if ultim_error:
        raise ultim_error
    return None


def connectar_imap_segur(wp_timeout_conn=False):
    mateixa_ip = wp_timeout_conn and _mateixa_ip_que_wp(IMAP_HOST)
    max_intents = 1 if mateixa_ip else 2
    timeout_sock = 10 if mateixa_ip else 15
    ultim_error = None

    for intent in range(max_intents):
        try:
            mail = imaplib.IMAP4_SSL(IMAP_HOST, 993, timeout=timeout_sock)
            mail.login(IMAP_USER, IMAP_PASSWORD)
            return mail
        except Exception as e:
            ultim_error = e
            print(f"  Avís connexió IMAP SSL 993 ({intent + 1}/{max_intents}): {e}")
            if intent < max_intents - 1:
                time.sleep(5)

    if not mateixa_ip:
        try:
            print("  Provant connexió alternativa IMAP STARTTLS (port 143)...")
            mail = imaplib.IMAP4(IMAP_HOST, 143, timeout=12)
            mail.starttls()
            mail.login(IMAP_USER, IMAP_PASSWORD)
            return mail
        except Exception as e:
            print(f"  Avís connexió IMAP STARTTLS 143: {e}")

    raise ultim_error or RuntimeError("No s'ha pogut establir connexió amb el servidor IMAP.")


def _obtenir_carpetes_revisar(mail):
    carpetes = ["INBOX"]
    try:
        status, llista = mail.list()
        if status == "OK" and llista:
            for item in llista:
                if not item:
                    continue
                linia = item.decode("utf-8", errors="replace") if isinstance(item, bytes) else str(item)
                if "\\Noselect" in linia:
                    continue
                m = re.search(r'"([^"]+)"\s*$', linia)
                nom_carpeta = (m.group(1) if m else linia.split()[-1]).strip('"')
                low = nom_carpeta.lower()
                if any(k in low for k in ("spam", "junk", "no deseado", "correu brossa")):
                    if nom_carpeta not in carpetes:
                        carpetes.append(nom_carpeta)
    except Exception:
        pass
    return carpetes


def _seleccionar_carpeta_imap(mail, carpeta_neta):
    for nom_arg in (f'"{carpeta_neta}"', carpeta_neta):
        try:
            st_sel, _ = mail.select(nom_arg, readonly=True)
            if st_sel == "OK":
                return True
        except Exception:
            continue
    return False


def decodificar_capcalera(valor):
    if not valor:
        return ""
    if isinstance(valor, bytes):
        return valor.decode("utf-8", errors="replace").strip()
    valor_str = str(valor)
    try:
        parts = decode_header(valor_str)
    except Exception:
        return valor_str.strip()

    resultat = []
    for text, charset in parts:
        if isinstance(text, bytes):
            enc = (charset or "utf-8").strip()
            if not enc or enc.lower() in ("unknown-8bit", "x-unknown", "default", "none"):
                enc = "utf-8"
            try:
                resultat.append(text.decode(enc, errors="replace"))
            except LookupError:
                resultat.append(text.decode("latin-1", errors="replace"))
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
        json.dump(llista_ids[-1200:], f, ensure_ascii=False, indent=2)


def obtenir_entrades_recents_wp():
    entrades = []
    _ESTAT_WP["connect_timeout"] = False
    try:
        for estat in ("publish", "draft"):
            r = peticio_wp("GET", "/posts", params={"per_page": 45, "status": estat}, timeout=(10, 40))
            if r is not None and r.status_code == 200:
                for p in r.json():
                    data_pub = (p.get("date") or "")[:10]
                    t = BeautifulSoup(p.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    exc = BeautifulSoup(p.get("excerpt", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    if not exc:
                        exc = BeautifulSoup(p.get("content", {}).get("rendered", ""), "html.parser").get_text(strip=True)[:220]
                    if t:
                        prefix_data = f"[{data_pub}] " if data_pub else ""
                        entrades.append(f"{prefix_data}{t} — {exc[:200]}")
    except requests.exceptions.ConnectTimeout as e:
        _ESTAT_WP["connect_timeout"] = True
        print(f"Avís obtenint entrades recents de WP (tall ràpid per ConnectTimeout): {e}")
    except Exception as e:
        print(f"Avís obtenint entrades recents de WP (continuant igualment): {e}")
    return entrades


def obtenir_id_usuari_wp(autor_cfg):
    if autor_cfg.get("wp_user_id"):
        return int(autor_cfg["wp_user_id"])

    noms_cerca = [autor_cfg["nom_canon"]] + autor_cfg.get("alies", [])
    noms_norm = {_normalitzar_sense_accents(n) for n in noms_cerca if n}

    usuaris_trobats = []
    try:
        r = peticio_wp("GET", "/users", params={"per_page": 100, "context": "edit"}, timeout=(10, 30))
        if r is None or r.status_code != 200:
            r = peticio_wp("GET", "/users", params={"per_page": 100}, timeout=(10, 30))
        if r is not None and r.status_code == 200:
            usuaris_trobats = r.json()
    except requests.exceptions.ConnectTimeout:
        raise
    except Exception as e:
        print(f"  Avís consultant usuaris de WordPress: {e}")

    for u in usuaris_trobats:
        uid = u.get("id")
        candidats = [
            u.get("name", ""),
            u.get("slug", "").replace("-", " "),
            u.get("username", ""),
            f"{u.get('first_name', '')} {u.get('last_name', '')}".strip(),
        ]
        for c in candidats:
            c_norm = _normalitzar_sense_accents(c)
            if c_norm and (c_norm in noms_norm or any(al in c_norm for al in noms_norm)):
                return int(uid)

    return None


def detectar_autor_cronica(correu):
    nom_remitent, adreca_remitent = parseaddr(correu.get("remitent") or "")
    remitent_norm = _normalitzar_sense_accents(f"{nom_remitent} {adreca_remitent}")
    adreca_low = adreca_remitent.strip().lower()

    assumpte_norm = _normalitzar_sense_accents(netejar_etiqueta_spam(correu.get("assumpte") or ""))
    text_complet = f"{correu.get('cos_text', '')}\n{correu.get('adjunts_raw', '')}".strip()
    text_norm = _normalitzar_sense_accents(netejar_etiqueta_spam(text_complet))

    for autor in AUTORS_CRONIQUES:
        alies_norm = [_normalitzar_sense_accents(a) for a in ([autor["nom_canon"]] + autor.get("alies", []))]
        emails_autor = [e.strip().lower() for e in autor.get("emails", [])]

        if not autor.get("nomes_signatura_text", False):
            if adreca_low and adreca_low in emails_autor:
                return autor
            if any(al and al in remitent_norm for al in alies_norm):
                return autor

        for al in alies_norm:
            if not al:
                continue
            patro_autor = rf"(?:^|\b(?:per|por|de|cr[oò]nica\s+de|cr[ií]tica\s+de|text\s+de|firma:)\s+|\n\s*){re.escape(al)}(?:\s*$|\s*[.,;:\-\n])"
            if re.search(patro_autor, f"{assumpte_norm}\n{text_norm}", flags=re.MULTILINE):
                return autor

    return None


def _obtenir_text_original_cronica(correu):
    cos = netejar_etiqueta_spam((correu.get("cos_text") or "").strip())
    adjunt_net = netejar_etiqueta_spam((correu.get("adjunts_raw") or "").strip())
    if adjunt_net and len(cos) < 260:
        return adjunt_net
    if cos and adjunt_net and len(adjunt_net) > len(cos) * 2:
        return adjunt_net
    return cos or adjunt_net


def _convertir_cronica_a_html_integre(text_original, titol_entrada=""):
    linies = [netejar_etiqueta_spam(l.strip()) for l in text_original.splitlines()]
    paragrafs_nets = []
    titol_norm = _normalitzar_sense_accents(netejar_etiqueta_spam(titol_entrada))

    for idx, linia in enumerate(linies):
        if not linia:
            continue
        if linia == "--":
            break
        low = linia.lower()
        if low.startswith((
            "enviado desde mi ", "enviat des del meu ", "sent from my ",
            "obteniu outlook", "descarga outlook"
        )):
            continue
        if idx == 0 and titol_norm and _normalitzar_sense_accents(linia) == titol_norm:
            continue
        paragrafs_nets.append(f"<p>{html_lib.escape(linia)}</p>")

    return "\n".join(paragrafs_nets)


def _resoldre_url_youtube_tracking(href):
    """Resol redireccions de rastreig (p. ex. Mailchimp) per descobrir si apunten a un vídeo de YouTube."""
    try:
        r = requests.head(
            href,
            headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
            allow_redirects=True,
            timeout=6,
        )
        m = PATRO_YOUTUBE_ID.search(r.url or "")
        if m:
            return m.group(1)
        if r.status_code in (400, 403, 405, 501):
            with requests.get(
                href,
                headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
                allow_redirects=True,
                stream=True,
                timeout=6,
            ) as r_get:
                url_final = r_get.url or ""
            m2 = PATRO_YOUTUBE_ID.search(url_final)
            if m2:
                return m2.group(1)
    except Exception:
        pass
    return ""


def extreure_videos_youtube(cos_html, cos_text, max_candidats=3):
    """Detecta i valida via oEmbed vídeos de YouTube presents exclusivament al cos del correu."""
    ids = []
    soup_vid = None
    html_net = ""
    if cos_html:
        soup_vid = BeautifulSoup(cos_html, "html.parser")
        for tag_s in soup_vid(["script", "style", "head", "title"]):
            tag_s.decompose()
        html_net = html_lib.unescape(str(soup_vid))

    text_font = f"{html_net}\n{cos_text or ''}"
    for vid in PATRO_YOUTUBE_ID.findall(text_font):
        if vid not in ids:
            ids.append(vid)

    if soup_vid and len(ids) < max_candidats:
        intents_tracking = 0
        vistos_href = set()
        for a in soup_vid.find_all("a", href=True):
            if intents_tracking >= 4 or len(ids) >= max_candidats:
                break
            href = a["href"].strip()
            low_href = href.lower()
            if href in vistos_href or not href.startswith(("http://", "https://")):
                continue
            if not any(dom in low_href for dom in DOMINIS_TRACKING_VIDEO):
                continue
            if any(bad in low_href for bad in PARAULES_ENLLAC_IGNORAR):
                continue

            img_alt = " ".join((img.get("alt") or "") for img in a.find_all("img"))
            pista = " ".join(filter(None, [
                a.get_text(" ", strip=True),
                a.get("title") or "",
                a.get("aria-label") or "",
                img_alt,
            ])).lower()
            if any(bad in pista for bad in ("unsubscribe", "baixa", "baja", "privac", "aviso legal", "avis legal")):
                continue
            if not any(k in pista for k in PARAULES_LINK_VIDEO_TRACKING):
                continue

            vistos_href.add(href)
            intents_tracking += 1
            vid_resolt = _resoldre_url_youtube_tracking(href)
            if vid_resolt and vid_resolt not in ids:
                print(f"  [YOUTUBE] Enllaç de seguiment resolt -> vídeo {vid_resolt}")
                ids.append(vid_resolt)

    videos = []
    for vid in ids:
        if len(videos) >= max_candidats:
            break
        url_watch = f"https://www.youtube.com/watch?v={vid}"
        try:
            r = requests.get(
                "https://www.youtube.com/oembed",
                params={"url": url_watch, "format": "json"},
                headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
                timeout=10,
            )
            if r.status_code == 200:
                dades = r.json()
                titol_v = (dades.get("title") or "").strip()
                thumb_v = (dades.get("thumbnail_url") or "").strip()
                print(f"  [YOUTUBE] Detectat i validat: {url_watch} | '{titol_v[:70]}'")
                videos.append({
                    "id": vid,
                    "url": url_watch,
                    "titol": titol_v,
                    "thumb": thumb_v,
                })
            else:
                print(f"  [YOUTUBE] Vídeo {vid} no disponible o sense inserció permesa (HTTP {r.status_code}).")
        except Exception as e:
            print(f"  [YOUTUBE] Avís consultant oEmbed de {vid}: {e}")

    return videos


def inserir_videos_youtube_html(html_final, videos_youtube):
    """Insereix la URL de YouTube en paràgraf net per activar l'auto-embed natiu (oEmbed) de WordPress."""
    if not videos_youtube:
        return html_final

    blocs_nous = []
    for v in videos_youtube[:MAX_VIDEOS_YOUTUBE]:
        vid = (v.get("id") or "").strip()
        url_watch = (v.get("url") or "").strip()
        if not vid or not url_watch:
            continue
        if re.search(rf"(?:youtube(?:-nocookie)?\.com|youtu\.be)[^\s<>\"']*{re.escape(vid)}", html_final, re.IGNORECASE):
            continue
        blocs_nous.append(f"<p>{url_watch}</p>")

    if not blocs_nous:
        return html_final

    bloc_unificat = "\n\n".join(blocs_nous)
    m_dp = re.search(r"<h2[^>]*>\s*Dades\s+pr[aà]ctiques\s*</h2>", html_final, flags=re.IGNORECASE)
    if m_dp:
        pos = m_dp.start()
        return f"{html_final[:pos].rstrip()}\n\n{bloc_unificat}\n\n{html_final[pos:].lstrip()}"
    return f"{html_final.rstrip()}\n\n{bloc_unificat}"


def obtenir_miniatura_youtube(videos_youtube):
    """Miniatura de suport quan el correu i la web no aporten cap fotografia vàlida."""
    for v in (videos_youtube or []):
        vid = (v.get("id") or "").strip()
        if not vid:
            continue
        candidates_url = [f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg"]
        if v.get("thumb"):
            candidates_url.append(v["thumb"])
        for u in candidates_url:
            try:
                r = _peticio_http_externa(u, timeout=12)
                if r.status_code != 200:
                    continue
                im = validar_imatge(r.content, f"video-{vid}.jpg", mode_lectura=False)
                if im:
                    print(f"  [IMG YOUTUBE] Miniatura de suport obtinguda per a {vid} ({im['ample']}x{im['alt']} px)")
                    return im
            except Exception:
                continue
    return None


def _es_nom_arxiu_firma(nom_referencia=""):
    low = unquote(nom_referencia or "").lower()
    if not low:
        return False
    if PATRO_FIRMA_NOM_ARXIU.search(low):
        return True
    if PATRO_FIRMA_PARAULA.search(low) and not PATRO_EXCEPCIO_FIRMA_CULTURAL.search(low):
        return True
    return False


def _analitzar_context_imatges_html(cos_html):
    """Detecta Content-ID (cid:) i URLs dins blocs de firma o rere una fórmula de comiat."""
    cids_firma = set()
    urls_firma = set()
    if not cos_html:
        return cids_firma, urls_firma

    soup = BeautifulSoup(cos_html, "html.parser")

    def _registrar_img(img):
        src = (img.get("src") or "").strip()
        if src.lower().startswith("cid:"):
            cid_net = unquote(src[4:]).strip("<> ").lower()
            if cid_net:
                cids_firma.add(cid_net)
        elif src:
            urls_firma.add(src)
            urls_firma.add(html_lib.unescape(src))

    for elem in soup.find_all(True):
        ident = " ".join(filter(None, [
            elem.get("id") or "",
            " ".join(elem.get("class") or []),
            elem.get("data-smartmail") or "",
        ]))
        if ident and PATRO_BLOC_FIRMA_HTML.search(ident):
            for img in elem.find_all("img"):
                _registrar_img(img)

    nodes_comiat = [
        s for s in soup.find_all(string=PATRO_COMIAT_FIRMA)
        if s.parent and s.parent.name not in ("script", "style", "head", "title")
    ]
    for node_c in reversed(nodes_comiat):
        bloc_text = node_c.parent.get_text(" ", strip=True) if node_c.parent else str(node_c).strip()
        if len(bloc_text) > 120:
            continue
        text_despres = " ".join(
            t.strip()
            for t in node_c.find_all_next(string=True)
            if t.parent and t.parent.name not in ("script", "style") and t.strip()
        )
        es_final_correu = len(text_despres) <= 600 or (
            len(text_despres) <= 2500 and bool(PATRO_AVIS_LEGAL_CORREU.search(text_despres))
        )
        if es_final_correu:
            for img in node_c.find_all_next("img"):
                _registrar_img(img)
            break

    return cids_firma, urls_firma


def extreure_enllacos_fotos_correu(html_body, text_body=""):
    """Recull enllaços de descàrrega de fotos (Google Drive, imatges directes, etc.) amb el seu context."""
    enllacos = []
    vistes = set()

    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href.startswith(("http://", "https://")) or href in vistes:
                continue
            low_href = href.lower()
            anchor_txt = a.get_text(" ", strip=True)
            prev_txt = ""
            if a.previous_sibling is not None:
                if isinstance(a.previous_sibling, str):
                    prev_txt = a.previous_sibling[-120:]
                else:
                    prev_txt = a.previous_sibling.get_text(" ", strip=True)[-120:]
            parent_txt = ""
            if a.parent and a.parent.name not in ("body", "html", "table", "tbody"):
                pt = a.parent.get_text(" ", strip=True)
                if len(pt) <= 300:
                    parent_txt = pt

            es_domini_fotos = any(d in low_href for d in DOMINIS_DESCARREGA_FOTOS)
            es_img_directa = low_href.split("?")[0].endswith(EXTENSIONS_IMATGE)
            te_avis_fotos = bool(PATRO_TEXT_DESCARREGA_FOTOS.search(f"{anchor_txt} {prev_txt} {parent_txt}"))
            if es_domini_fotos or te_avis_fotos or (es_img_directa and te_avis_fotos):
                vistes.add(href)
                enllacos.append((href, te_avis_fotos))

    if text_body:
        for m in re.finditer(r"https?://[^\s<>\"'\)\]]+", text_body):
            u = m.group(0).rstrip(".,;:)")
            if u in vistes:
                continue
            low_u = u.lower()
            inici = max(0, m.start() - 120)
            context = text_body[inici:m.start()]
            es_domini_fotos = any(d in low_u for d in DOMINIS_DESCARREGA_FOTOS)
            te_avis_fotos = bool(PATRO_TEXT_DESCARREGA_FOTOS.search(context))
            if es_domini_fotos or te_avis_fotos:
                vistes.add(u)
                enllacos.append((u, te_avis_fotos))

    return enllacos


def _resoldre_url_fotos_externa(url):
    try:
        with requests.get(
            url,
            headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
            allow_redirects=True,
            stream=True,
            timeout=8,
        ) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            return (r.url or url).strip(), ctype
    except Exception:
        return url, ""


def _descarregar_fitxer_drive(file_id, nom_fitxer="drive-foto.jpg", max_bytes=15 * 1024 * 1024):
    url_dl = f"https://drive.google.com/uc?export=download&id={file_id}"
    try:
        with requests.get(
            url_dl,
            headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
            allow_redirects=True,
            stream=True,
            timeout=15,
        ) as r:
            if r.status_code != 200:
                return None
            ctype = (r.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                return None
            clen = int(r.headers.get("Content-Length") or 0)
            if clen and clen > max_bytes:
                return None
            buf = io.BytesIO()
            for chunk in r.iter_content(chunk_size=65536):
                buf.write(chunk)
                if buf.tell() > max_bytes:
                    return None
            dades = buf.getvalue()
        return validar_imatge(dades, nom_fitxer, mode_lectura=False, es_inline_email=False, forcar_editor=False)
    except Exception:
        return None


def _descarregar_imatges_fotos_externes(enllacos_fotos, max_imgs=4):
    """Descarrega fotos públiques de Google Drive o URLs directes d'imatge i retorna (imatges, urls_gestionades)."""
    imatges = []
    urls_gestionades = set()
    vistos_hash = set()
    resolucions = 0

    for url_orig, te_avis_fotos in (enllacos_fotos or []):
        if len(imatges) >= max_imgs:
            break
        url_actual = url_orig
        low = url_actual.lower()
        ctype_resolt = ""

        if (
            te_avis_fotos
            and resolucions < 2
            and not any(d in low for d in DOMINIS_DESCARREGA_FOTOS)
            and not low.split("?")[0].endswith(EXTENSIONS_IMATGE)
        ):
            resolucions += 1
            url_actual, ctype_resolt = _resoldre_url_fotos_externa(url_orig)
            low = url_actual.lower()

        if ctype_resolt.startswith("image/") or low.split("?")[0].endswith(EXTENSIONS_IMATGE):
            urls_gestionades.add(url_orig)
            im = _descarregar_imatge_url(url_actual, mode_lectura=False, es_inline_email=False, forcar_editor=False)
            if im and im["hash"] not in vistos_hash:
                vistos_hash.add(im["hash"])
                im["origen_web"] = "LINK_FOTO"
                imatges.append(im)
                print(f"  [IMG LINK] Descarregada '{url_actual[:120]}' ({im['ample']}x{im['alt']} px)")
            continue

        if "drive.google.com" not in low:
            if any(d in low for d in DOMINIS_DESCARREGA_FOTOS):
                urls_gestionades.add(url_orig)
                print(f"  [IMG ENLLAÇ EXTERN] Enllaç de fotos detectat (no automatitzable sense accés): {url_actual[:140]}")
            continue

        urls_gestionades.add(url_orig)
        m_folder = re.search(r"/folders/([A-Za-z0-9_-]{15,})", url_actual)
        m_file = re.search(r"/file/d/([A-Za-z0-9_-]{15,})", url_actual)
        qs_id = (parse_qs(urlparse(url_actual).query).get("id") or [""])[0].strip()

        if m_folder:
            folder_id = m_folder.group(1)
            embed_url = f"https://drive.google.com/embeddedfolderview?id={folder_id}#list"
            try:
                r = requests.get(embed_url, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, timeout=15)
                if r.status_code != 200:
                    print(f"  [IMG DRIVE] Carpeta no accessible públicament (HTTP {r.status_code}): {url_actual[:120]}")
                    continue
                soup_f = BeautifulSoup(r.text, "html.parser")
                entries = soup_f.select(".flip-entry")
                descarregades = 0
                for entry in entries:
                    if len(imatges) >= max_imgs:
                        break
                    eid = (entry.get("id") or "").replace("entry-", "").strip()
                    title_el = entry.select_one(".flip-entry-title")
                    nom_f = (title_el.get_text(" ", strip=True) if title_el else "drive-foto.jpg").strip()
                    nom_low = nom_f.lower()
                    if not eid or nom_low.endswith(EXTENSIONS_NO_IMATGE):
                        continue
                    if _es_nom_arxiu_firma(nom_low):
                        continue
                    im = _descarregar_fitxer_drive(eid, nom_fitxer=nom_f)
                    if im and im["hash"] not in vistos_hash:
                        vistos_hash.add(im["hash"])
                        im["origen_web"] = "DRIVE"
                        imatges.append(im)
                        descarregades += 1
                        print(f"  [IMG DRIVE] Descarregada '{nom_f}' ({im['ample']}x{im['alt']} px)")
                if descarregades == 0:
                    print(f"  [IMG DRIVE] No s'han pogut obtenir imatges públiques de la carpeta: {url_actual[:120]}")
            except Exception as e:
                print(f"  [IMG DRIVE] Avís accedint a carpeta: {e}")
        elif m_file or (qs_id and len(qs_id) >= 15):
            fid = m_file.group(1) if m_file else qs_id
            im = _descarregar_fitxer_drive(fid, nom_fitxer=f"drive-{fid[:8]}.jpg")
            if im and im["hash"] not in vistos_hash:
                vistos_hash.add(im["hash"])
                im["origen_web"] = "DRIVE"
                imatges.append(im)
                print(f"  [IMG DRIVE] Descarregat fitxer {fid[:10]} ({im['ample']}x{im['alt']} px)")
            else:
                print(f"  [IMG DRIVE] Fitxer no accessible públicament o no vàlid: {url_actual[:120]}")
        else:
            print(f"  [IMG DRIVE] Format d'enllaç no reconegut: {url_actual[:120]}")

    return imatges, urls_gestionades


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


def validar_imatge(dades_bytes, nom_referencia="", mode_lectura=False, es_inline_email=False, forcar_editor=False):
    mida_min_bytes = 2 * 1024 if (mode_lectura or forcar_editor) else 7 * 1024
    if not dades_bytes or len(dades_bytes) < mida_min_bytes:
        return None
    if _es_nom_arxiu_firma(nom_referencia):
        return None
    nom_low = unquote(nom_referencia or "").lower()
    if not forcar_editor and any(p in nom_low for p in PARAULES_IMATGE_IGNORAR):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        ample_orig, alt_orig = img.size
        min_w, min_h = (150, 120) if (mode_lectura or forcar_editor) else (240, 180)
        if ample_orig < min_w or alt_orig < min_h:
            return None
        ratio = ample_orig / float(alt_orig)
        if mode_lectura or forcar_editor:
            if ratio > 4.5 or ratio < 0.15:
                return None
        elif es_inline_email:
            if ratio > 2.1 or ratio < 0.35:
                return None
        else:
            if ratio > 2.6 or ratio < 0.28:
                return None

        thumb_colors = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR).getcolors(maxcolors=256)
        min_colors = 3 if (mode_lectura or forcar_editor) else (45 if es_inline_email else 12)
        if thumb_colors is not None and len(thumb_colors) < min_colors:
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

        if mode_lectura:
            img_final = img_rgb
            if img_final.width > MAX_MIDA_IMATGE_LECTURA_PX or img_final.height > MAX_MIDA_IMATGE_LECTURA_PX:
                img_final.thumbnail((MAX_MIDA_IMATGE_LECTURA_PX, MAX_MIDA_IMATGE_LECTURA_PX), Image.Resampling.LANCZOS)
        elif ratio < 0.85:
            img_final = _convertir_vertical_a_rectangular(img_rgb, ample_obj=MAX_MIDA_IMATGE_PX, alt_obj=900)
        else:
            img_final = img_rgb
            if img_final.width > MAX_MIDA_IMATGE_PX or img_final.height > MAX_MIDA_IMATGE_PX:
                img_final.thumbnail((MAX_MIDA_IMATGE_PX, MAX_MIDA_IMATGE_PX), Image.Resampling.LANCZOS)

        ample, alt = img_final.size
        buf = io.BytesIO()
        img_final.save(buf, format="JPEG", quality=90 if mode_lectura else 88, optimize=True)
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
            "nom_ref": nom_referencia or "",
        }
    except Exception:
        return None


def _extreure_info_liferay(url):
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    asset_id = (qs.get("p_r_p_assetEntryId") or [""])[0].strip()
    if not asset_id.isdigit():
        frag = (parsed.fragment or "").strip()
        asset_id = frag if frag.isdigit() else ""
    m_inst = re.search(r"/asset_publisher/([A-Za-z0-9]+)/content/", parsed.path)
    instance_id = m_inst.group(1) if m_inst else ""
    m_grp = re.search(r"/content/[^/?#]+/(\d+)(?:/|$)", parsed.path)
    group_id = m_grp.group(1) if m_grp else ""
    return instance_id, asset_id, group_id


def _clau_enllac_liferay(href):
    parsed = urlparse(href)
    asset_id = (parse_qs(parsed.query).get("p_r_p_assetEntryId") or [""])[0].strip()
    if asset_id.isdigit():
        return f"asset:{asset_id}"
    m_c = re.search(r"/content/([^/?#]+)", parsed.path)
    if m_c:
        return f"content:{_normalitzar_sense_accents(unquote(m_c.group(1)))}"
    return href.split("?")[0].rstrip("/")


def _tokens_slug_url(url):
    try:
        path = unquote(urlparse(url).path)
        m_content = re.search(r"/content/([^/?#]+)", path)
        if m_content:
            raw_slug = m_content.group(1)
        else:
            segments = [s for s in path.split("/") if s and not s.isdigit()]
            raw_slug = segments[-1] if segments else ""
        slug_norm = _normalitzar_sense_accents(re.sub(r"[-_]+", " ", raw_slug))
        return [w for w in re.findall(r"[a-z0-9]{4,}", slug_norm) if w not in STOPWORDS_SLUG_WEB]
    except Exception:
        return []


def _conte_multiples_noticies(tag):
    claus = set()
    for a in tag.find_all("a", href=True):
        href = a["href"].strip()
        if "/content/" in href or "p_r_p_assetEntryId" in href:
            claus.add(_clau_enllac_liferay(href))
            if len(claus) >= 3:
                return True
    return False


def _qualitat_adaptive_media(variant):
    v = (variant or "").lower()
    if "molt-gran" in v or "original" in v or "2000" in v:
        return 6
    if "gran" in v or "large" in v or "1200" in v:
        return 5
    if "preview-1000" in v or "1000" in v:
        return 4
    if "mitjana" in v or "medium" in v or "800" in v:
        return 3
    if "petita" in v or "small" in v or "480" in v:
        return 2
    if "thumb" in v or "300" in v:
        return 1
    return 3


def _deduplicar_cua_imatges_web(cua_imatges):
    """Agrupa variants Liferay /o/adaptive-media/image/<ID>/<mida>/ i conserva només la resolució més alta."""
    millors_am = {}
    ordre_final = []
    pos_am = {}

    for item in cua_imatges:
        u_cand, prio, origen, ctx = item
        m = PATRO_ADAPTIVE_MEDIA_ID.search(u_cand)
        if not m:
            ordre_final.append(item)
            continue
        am_id = m.group(1)
        qual = _qualitat_adaptive_media(m.group(2))
        clau_rank = (prio, -qual)
        if am_id not in millors_am:
            millors_am[am_id] = (clau_rank, item)
            pos_am[am_id] = len(ordre_final)
            ordre_final.append(item)
        else:
            rank_prev, _ = millors_am[am_id]
            if clau_rank < rank_prev:
                millors_am[am_id] = (clau_rank, item)
                ordre_final[pos_am[am_id]] = item

    ordre_final.sort(key=lambda x: x[1])
    return ordre_final


def _puntuar_imatge_per_context(img_dict, text_context=""):
    puntuacio = 0.0
    if img_dict.get("nativa_horitzontal"):
        puntuacio += 22.0
    puntuacio += min(img_dict.get("area_orig", 0) / 50000.0, 26.0)
    puntuacio -= float(img_dict.get("prioritat_web", 1)) * 12.0

    ref_norm = _normalitzar_sense_accents(f"{unquote(img_dict.get('nom_ref', ''))} {img_dict.get('context_imatge', '')}")
    ctx_norm = _normalitzar_sense_accents(text_context)

    paraules_clau = [
        w for w in re.findall(r"[a-zà-ÿ]{4,}", ctx_norm)
        if w not in STOPWORDS_SLUG_WEB
    ]
    coincidencies = sum(1 for w in set(paraules_clau[:25]) if w in ref_norm)
    puntuacio += coincidencies * 6.0
    return puntuacio


def _miniaturitzar_per_visio(dades_bytes, max_costat=512):
    """Redueix només la còpia enviada a Gemini Vision (l'original 1200x900 es manté intacte per a WordPress)."""
    try:
        img = Image.open(io.BytesIO(dades_bytes)).convert("RGB")
        if img.width > max_costat or img.height > max_costat:
            img.thumbnail((max_costat, max_costat), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75, optimize=True)
        return buf.getvalue()
    except Exception:
        return dades_bytes


def _extreure_finish_reason(resp):
    try:
        cands = getattr(resp, "candidates", None) or []
        if cands:
            return str(getattr(cands[0], "finish_reason", "") or "")
    except Exception:
        pass
    return ""


def _validar_lot_imatges_visio(lot, assumpte, text_referencia):
    """Retorna ('ok', [imatge] o []) si el model respon JSON vàlid, o ('error', detall) si falla tècnicament."""
    prompt_foto = (
        "Actua com a filtre estricte de privadesa i edició fotogràfica per a un diari digital.\n"
        f"Assumpte / titular: {netejar_etiqueta_spam(assumpte)}\n"
        f"Context: {(text_referencia or '')[:1000]}\n\n"
        "REGLA CRÍTICA DE PRIVADESA — DESCARTA OBLIGATÒRIAMENT (inclou-la a `imatges_rebutjades_firma_o_dades`) qualsevol imatge que sigui:\n"
        "- Una **firma de correu electrònic** o **targeta de visita / contacte** (encara que dugui un logotip al costat).\n"
        "- Una imatge que contingui **dades personals o de contacte del remitent**: nom i cognoms amb càrrec, número de telèfon, adreça postal, correu electrònic o combinació d'aquests elements.\n"
        "- Un logotip corporatiu/institucional aïllat, segell, escut, bandera, banner de peu de correu, codi QR o captura de pantalla de text.\n"
        "- Una foto que no correspongui a l'esdeveniment o producte cultural descrit.\n\n"
        "Accepta ÚNICAMENT fotografies editorials reals, cartells culturals, portades de llibres/discos o imatges promocionals sense dades personals de la firma del remitent.\n"
        "Retorna NOMÉS un objecte JSON breu amb aquestes tres claus exactes (motiu màxim 120 caràcters):\n"
        '{"index_escollit": <enter 0..N-1 o -1 si cap és vàlida>, "motiu": "<breu explicació>", "imatges_rebutjades_firma_o_dades": [<llista d\'índexs rebutjats>]}'
    )

    parts = [types.Part.from_text(text=prompt_foto)]
    for idx, im in enumerate(lot):
        origen = im.get("origen_web") or "correu"
        desc = f"Imatge {idx} [origen={origen}, p={im.get('prioritat_web', 1)}]: {unquote(im.get('nom_ref') or 'foto')[:140]}"
        if im.get("context_imatge"):
            desc += f" | peu/alt: {im['context_imatge'][:100]}"
        parts.append(types.Part.from_text(text=desc))
        bytes_visio = _miniaturitzar_per_visio(im["bytes"], max_costat=512)
        parts.append(types.Part.from_bytes(data=bytes_visio, mime_type="image/jpeg"))

    contents = [types.Content(role="user", parts=parts)]

    configs_intents = [
        types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=2048,
            thinking_config=types.ThinkingConfig(thinking_budget=256),
            response_mime_type="application/json",
            response_schema=SCHEMA_SELECCIO_IMATGE,
        ),
        types.GenerateContentConfig(
            temperature=0.0,
            max_output_tokens=2048,
            thinking_config=types.ThinkingConfig(thinking_budget=256),
        ),
    ]

    ultim_detall = "error desconegut"
    for model_name in MODELS_REDACCIO:
        for idx_cfg, cfg in enumerate(configs_intents):
            resp = None
            raw_text = ""
            try:
                resp, model_v = generar_amb_fallback([model_name], contents, cfg)
                raw_text = getattr(resp, "text", None) or ""
                dades = _parsejar_json_segur(raw_text)
                try:
                    idx_triat = int(dades.get("index_escollit", -1))
                except (ValueError, TypeError):
                    idx_triat = -1

                rebutjades = set()
                for item in (dades.get("imatges_rebutjades_firma_o_dades") or []):
                    try:
                        rebutjades.add(int(item))
                    except (ValueError, TypeError):
                        pass
                motiu = (dades.get("motiu") or "").strip()

                if idx_triat == -1 or idx_triat in rebutjades or not (0 <= idx_triat < len(lot)):
                    print(f"  [IMG SEGURETAT] Model {model_v} descarta el lot ({motiu or 'firma/dades personals'}).")
                    return "ok", []

                triada = lot[idx_triat]
                print(f"  [IMG SELECCIÓ IA] Model {model_v} aprova índex {idx_triat}/{len(lot)-1} ({triada.get('origen_web', 'correu')}): {motiu[:100]}")
                return "ok", [triada]
            except Exception as e:
                fr = _extreure_finish_reason(resp)
                frag = repr(raw_text[:100])
                ultim_detall = f"{model_name}: {e} | finish_reason={fr or '-'} | text={frag}"
                if idx_cfg == 0:
                    continue
                print(f"  [IMG SEGURETAT] Fallada puntual en visió ({ultim_detall}), provant següent opció...")
                break

    return "error", ultim_detall


def _triar_millor_imatge_amb_gemini(candidates, assumpte, text_referencia):
    """Filtre visual OBLIGATORI (fins i tot amb 1 sola imatge) i fail-closed per protegir firmes i dades personals."""
    if not candidates:
        return []

    mostra = candidates[:6]
    estat, resultat = _validar_lot_imatges_visio(mostra, assumpte, text_referencia)
    if estat == "ok":
        return resultat

    # Si falla el lot complet (p. ex. tall de tokens o bloqueig d'una foto concreta), reintenta una a una mantenint fail-closed
    if len(mostra) > 1:
        print(f"  [IMG SEGURETAT] Reintentant validació individual després d'error en lot ({resultat})...")
        for pos, im in enumerate(mostra[:4], start=1):
            estat_ind, res_ind = _validar_lot_imatges_visio([im], assumpte, text_referencia)
            if estat_ind == "ok" and res_ind:
                print(f"  [IMG SELECCIÓ IA] Aprovada en validació individual (candidata {pos}/{min(len(mostra), 4)}).")
                return res_ind

    print(f"  [IMG SEGURETAT] Error validant imatges amb visió ({resultat}). Es descarten per evitar filtrar firmes (fail-closed).")
    return []


def _url_imatge_de_tag(tag, base_url=""):
    attrs_directes = (
        "data-src", "data-lazy-src", "data-lazy", "data-original",
        "data-full-url", "data-image", "data-large", "data-splide-lazy",
        "data-flickity-lazyload", "data-zoom-image", "data-original-src",
        "data-background", "src"
    )
    for attr in attrs_directes:
        val = (tag.get(attr) or "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val) if base_url else val

    for attr_set in ("data-lazy-srcset", "data-srcset", "srcset"):
        srcset = (tag.get(attr_set) or "").strip()
        if srcset:
            parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
            if parts:
                ultima = parts[-1]
                if not ultima.startswith("data:"):
                    return urljoin(base_url, ultima) if base_url else ultima
    return ""


def _variants_url_alta_resolucio(url):
    """Si és una miniatura Drupal (/sites/.../files/styles/.../public/...), prova primer l'original."""
    if not url:
        return []
    m = PATRO_DRUPAL_STYLE_IMG.match(url)
    if m:
        url_orig = f"{m.group(1)}{m.group(2)}"
        if url_orig != url:
            return [url_orig, url]
    return [url]


def _descarregar_imatge_url(url, referer="", mode_lectura=False, es_inline_email=False, forcar_editor=False):
    if not url or not url.startswith(("http://", "https://")):
        return None
    extra = {"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"}
    if referer:
        extra["Referer"] = referer
    for url_prova in _variants_url_alta_resolucio(url):
        try:
            r = _peticio_http_externa(url_prova, extra_headers=extra, timeout=16)
            if r.status_code == 200:
                ctype = (r.headers.get("Content-Type") or "").lower()
                if ctype and not (ctype.startswith("image/") or "octet-stream" in ctype):
                    continue
                im = validar_imatge(
                    r.content,
                    url_prova,
                    mode_lectura=mode_lectura,
                    es_inline_email=es_inline_email,
                    forcar_editor=forcar_editor,
                )
                if im:
                    return im
        except Exception:
            continue
    return None


def extreure_text_pla_bytes(dades_bytes, charset_hint=None):
    codificacions = []
    if charset_hint:
        codificacions.append(charset_hint)
    codificacions.extend(["utf-8-sig", "utf-8", "cp1252", "iso-8859-15", "latin-1"])

    for enc in dict.fromkeys(codificacions):
        try:
            text = dades_bytes.decode(enc)
            if "\x00" not in text:
                return text.strip()
        except Exception:
            continue
    return dades_bytes.decode("utf-8", errors="replace").replace("\x00", "").strip()


def extreure_rtf(dades_bytes):
    try:
        raw = dades_bytes.decode("cp1252", errors="replace")
        raw = re.sub(r"\{\\(?:fonttbl|colortbl|stylesheet|info|pict|header|footer|footnote|\*\\[a-z]+)[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", " ", raw, flags=re.IGNORECASE)
        raw = raw.replace("\\par", "\n").replace("\\line", "\n").replace("\\tab", "\t")
        raw = raw.replace("\\~", " ").replace("\\-", "").replace("\\_", "-")

        def _hex_to_char(match):
            try:
                return bytes.fromhex(match.group(1)).decode("cp1252", errors="replace")
            except Exception:
                return ""

        raw = re.sub(r"\\'([0-9a-fA-F]{2})", _hex_to_char, raw)
        raw = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), raw)
        raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", raw)
        raw = raw.replace("{", "").replace("}", "")
        linies = [l.strip() for l in raw.splitlines() if l.strip()]
        return "\n".join(linies)
    except Exception as e:
        print(f"Avís llegint RTF: {e}")
        return ""


def extreure_doc_binari(dades_bytes):
    cap = dades_bytes.lstrip()[:16]
    if cap.startswith(b"{\\rtf"):
        return extreure_rtf(dades_bytes), []
    if cap.startswith(b"PK"):
        return extreure_docx_i_imatges(dades_bytes)

    if shutil.which("antiword"):
        try:
            with tempfile.NamedTemporaryFile(suffix=".doc", delete=True) as tmp:
                tmp.write(dades_bytes)
                tmp.flush()
                res = subprocess.run(["antiword", "-w", "0", tmp.name], capture_output=True, text=True, timeout=15)
                if res.returncode == 0 and len(res.stdout.strip()) > 40:
                    return res.stdout.strip(), []
        except Exception:
            pass

    blocs_utf16 = []
    for m in re.finditer(rb"(?:[\x20-\x7e\xa0-\xff]\x00|\r\x00|\n\x00|\t\x00){20,}", dades_bytes):
        try:
            frag = m.group(0).decode("utf-16-le", errors="ignore").strip()
            paraules = re.findall(r"[A-Za-zÀ-ÿ]{3,}", frag)
            if len(paraules) >= 5 and " " in frag:
                if not any(soroll in frag for soroll in SOROLL_OLE2_DOC):
                    blocs_utf16.append(frag)
        except Exception:
            pass

    blocs_cp1252 = []
    for m in re.finditer(rb"[\x20-\x7e\xa0-\xff\r\n\t]{30,}", dades_bytes):
        try:
            frag = m.group(0).decode("cp1252", errors="ignore").strip()
            paraules = re.findall(r"[A-Za-zÀ-ÿ]{3,}", frag)
            if len(paraules) >= 6 and " " in frag:
                if not any(soroll in frag for soroll in SOROLL_OLE2_DOC):
                    blocs_cp1252.append(frag)
        except Exception:
            pass

    text_utf16 = "\n".join(dict.fromkeys(blocs_utf16))
    text_cp1252 = "\n".join(dict.fromkeys(blocs_cp1252))
    text_final = text_cp1252 if len(text_cp1252) >= len(text_utf16) else text_utf16
    return text_final, []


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


def extreure_odt_i_imatges(dades_bytes):
    blocs = []
    imatges = []
    try:
        with zipfile.ZipFile(io.BytesIO(dades_bytes)) as zf:
            if "content.xml" in zf.namelist():
                root = ET.fromstring(zf.read("content.xml"))
                for elem in root.iter():
                    tag_local = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
                    if tag_local in ("p", "h"):
                        text_bloc = "".join(elem.itertext()).strip()
                        if text_bloc:
                            blocs.append(text_bloc)
            for nom in zf.namelist():
                if nom.startswith("Pictures/") and not nom.endswith("/"):
                    img_ok = validar_imatge(zf.read(nom), nom)
                    if img_ok:
                        imatges.append(img_ok)
    except Exception as e:
        print(f"Avís llegint ODT: {e}")

    return "\n".join(blocs), imatges


def extreure_imatges_zip(dades_bytes, max_imgs=6):
    imatges = []
    try:
        with zipfile.ZipFile(io.BytesIO(dades_bytes)) as zf:
            for nom in zf.namelist():
                if len(imatges) >= max_imgs:
                    break
                if nom.endswith("/") or "__MACOSX" in nom:
                    continue
                nom_base = os.path.basename(nom)
                if not nom_base or nom_base.startswith("."):
                    continue
                if not nom_base.lower().endswith(EXTENSIONS_IMATGE):
                    continue
                img_ok = validar_imatge(zf.read(nom), nom_base)
                if img_ok:
                    imatges.append(img_ok)
    except Exception as e:
        print(f"Avís extraient imatges ZIP: {e}")
    return imatges


def extreure_imatges_html(html_body, forcar_editor=False, urls_firma=None):
    imatges_portada = []
    imatges_lectura = []
    if not html_body:
        return imatges_portada, imatges_lectura
    urls_firma_set = set(urls_firma or [])
    soup = BeautifulSoup(html_body, "html.parser")
    urls_candidates = []

    for img_tag in soup.find_all("img"):
        u = _url_imatge_de_tag(img_tag)
        alt_text = img_tag.get("alt", "")
        if not u:
            continue
        if u in urls_firma_set or html_lib.unescape(u) in urls_firma_set or _es_nom_arxiu_firma(f"{u} {alt_text}"):
            print(f"  [IMG FIRMA DESCARTADA] HTML: {u[:100]}")
            continue
        if forcar_editor or not any(p in unquote(f"{u} {alt_text}").lower() for p in PARAULES_IMATGE_IGNORAR):
            urls_candidates.append(u)

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if href.lower().split("?")[0].endswith(EXTENSIONS_IMATGE):
            if _es_nom_arxiu_firma(href):
                print(f"  [IMG FIRMA DESCARTADA] LINK HTML: {href[:100]}")
                continue
            urls_candidates.append(href)

    vistes = set()
    for u in urls_candidates:
        if u in vistes:
            continue
        vistes.add(u)
        img_lec = _descarregar_imatge_url(u, mode_lectura=True, forcar_editor=forcar_editor)
        if img_lec:
            print(f"  [IMG HTML] Trobada: {u[:80]} ({img_lec['ample']}x{img_lec['alt']} px)")
            imatges_lectura.append(img_lec)
            img_por = _descarregar_imatge_url(
                u,
                mode_lectura=False,
                es_inline_email=not forcar_editor,
                forcar_editor=forcar_editor,
            )
            if img_por:
                imatges_portada.append(img_por)
        if len(imatges_lectura) >= 4:
            break
    return imatges_portada, imatges_lectura


def extreure_enllacos_utils(html_body, text_body, enllacos_excloure=None):
    excloure_set = {u.strip() for u in (enllacos_excloure or [])}
    candidates = []
    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href in excloure_set:
                continue
            anchor_txt = a.get_text(" ", strip=True).lower()
            parent_txt = (a.parent.get_text(" ", strip=True).lower() if a.parent else "")
            if any(t in anchor_txt for t in TEXTOS_ENLLAC_IGNORAR):
                continue
            if href.startswith(("http://", "https://")):
                href_final = _desembolicar_url_newsletter(href)
                low_href = href_final.lower()
                es_nota_profunda = any(
                    k in low_href for k in (
                        "/content/", "assetentryid", "/noticia", "/noticies",
                        "/actualitat", "/nota-premsa", "/cultura/", "/node/", "/w/"
                    )
                )
                es_prioritari = any(t in f"{anchor_txt} {parent_txt[:120]}" for t in TEXTOS_ENLLAC_PRIORITARIS)
                prioritat = 0 if es_nota_profunda else (1 if es_prioritari else 2)
                candidates.append((prioritat, href_final))
    if text_body:
        trobades = re.findall(r"https?://[^\s<>\"'\)\]]+", text_body)
        for u in trobades:
            u_raw = u.rstrip(".,;:)")
            if u_raw in excloure_set:
                continue
            u_final = _desembolicar_url_newsletter(u_raw)
            low_u = u_final.lower()
            es_nota_profunda = any(
                k in low_u for k in (
                    "/content/", "assetentryid", "/noticia", "/noticies",
                    "/actualitat", "/nota-premsa", "/cultura/", "/node/", "/w/"
                )
            )
            candidates.append((0 if es_nota_profunda else 3, u_final))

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
    return netes[:3]


def _localitzar_contenidor_article(soup, url):
    instance_id, asset_id, _ = _extreure_info_liferay(url)
    tokens_slug = _tokens_slug_url(url)

    # 1) Encapsular primer dins el portlet exacte de Liferay (/asset_publisher/<instance_id>/content/)
    arrel = soup
    en_portlet = False
    if instance_id:
        portlet = soup.find(id=re.compile(rf"^(?:p_p_id_|portlet_).*INSTANCE_{re.escape(instance_id)}_?$"))
        if portlet and len(portlet.get_text(strip=True)) > 100:
            arrel = portlet
            en_portlet = True
    portlet_ref = arrel if en_portlet else None

    # 2) Cerca per p_r_p_assetEntryId dins el portlet (prioritzant asset-full-content abans que asset-content)
    if asset_id:
        anchor = arrel.find(id=asset_id) or arrel.find(id=re.compile(rf"_{re.escape(asset_id)}$"))
        if anchor:
            for cls_pat in (r"asset-full-content", r"journal-content-article", r"asset-content"):
                p_asset = anchor.find_parent(class_=re.compile(cls_pat))
                if p_asset and not _conte_multiples_noticies(p_asset):
                    return p_asset, True, f"asset_id:{asset_id} ({cls_pat}, portlet={en_portlet})", portlet_ref
            p_portlet = anchor.find_parent(class_=re.compile(r"portlet-body"))
            if p_portlet and len(p_portlet.select(".asset-full-content")) <= 1 and not _conte_multiples_noticies(p_portlet):
                return p_portlet, True, f"asset_id_portlet:{asset_id}", portlet_ref

    # 3) Cerca del titular que coincideixi amb el slug de l'URL i puja fins a incloure el seu carrusel
    if len(tokens_slug) >= 3:
        millor_titol = None
        millor_score = 0
        for tag_t in arrel.find_all(["h1", "h2", "h3", "h4", "span", "div"]):
            if tag_t.name in ("div", "span"):
                classes_t = " ".join(tag_t.get("class") or []).lower()
                if not any(k in classes_t for k in ("title", "titol", "header", "heading")):
                    continue
            txt_t = _normalitzar_sense_accents(tag_t.get_text(" ", strip=True))
            if not txt_t or len(txt_t) > 260:
                continue
            hits = sum(1 for tok in tokens_slug if tok in txt_t)
            if hits >= max(3, int(len(tokens_slug) * 0.55)) and hits > millor_score:
                millor_score = hits
                millor_titol = tag_t

        if millor_titol:
            for cls_pat in (r"asset-full-content", r"journal-content-article", r"asset-content"):
                p_direct = millor_titol.find_parent(class_=re.compile(cls_pat))
                if p_direct and not _conte_multiples_noticies(p_direct):
                    return p_direct, True, f"slug_heading:{millor_titol.name} ({cls_pat}, portlet={en_portlet})", portlet_ref

            actual = millor_titol.parent
            millor_ancestor = None
            for _ in range(6):
                if not actual or actual.name in ("body", "html", "main"):
                    break
                if _conte_multiples_noticies(actual):
                    break
                te_text = len(actual.get_text(" ", strip=True)) >= 180
                te_img = bool(
                    actual.find("img")
                    or re.search(r"background-image|/documents/|/o/adaptive-media/|/image/journal/", str(actual), re.I)
                )
                if te_text and te_img:
                    return actual, True, f"slug_ancestor:{actual.name} (portlet={en_portlet})", portlet_ref
                if te_text and millor_ancestor is None:
                    millor_ancestor = actual
                if en_portlet and actual is arrel:
                    break
                actual = actual.parent
            if millor_ancestor is not None:
                return millor_ancestor, True, f"slug_ancestor_text:{millor_ancestor.name}", portlet_ref

    # 4) Blocs Liferay generals dins arrel
    blocs_liferay = arrel.select(".asset-full-content, .journal-content-article")
    if blocs_liferay:
        scored = []
        for b in blocs_liferay:
            if _conte_multiples_noticies(b):
                continue
            txt_b = _normalitzar_sense_accents(b.get_text(" ", strip=True))
            hits = sum(1 for tok in tokens_slug if tok in txt_b) if tokens_slug else 0
            if len(txt_b) > 140:
                scored.append((hits, len(txt_b), b))
        if scored:
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            return scored[0][2], True, f"liferay_match:hits={scored[0][0]} (portlet={en_portlet})", portlet_ref

    if en_portlet:
        return arrel, (not _conte_multiples_noticies(arrel)), f"portlet_instance:{instance_id}", arrel

    # 5) Selectors estàndard d'altres webs
    for selector, estricte in (
        (".node__content", True), (".field--name-body", True), (".asset-content", True),
        (".entry-content", True), (".post-content", True), ("article", True),
        ("main", False), ("#main-content", False),
    ):
        bloc = soup.select_one(selector)
        if bloc and len(bloc.get_text(strip=True)) > 140 and (not estricte or not _conte_multiples_noticies(bloc)):
            return bloc, estricte, f"selector:{selector}", None

    return soup.body or soup, False, "fallback:body", None


def _recollir_urls_imatge_carrusel(zona, base_url):
    """Extreu exclusivament imatges que pertanyen a un carrusel/slider/galeria (prioritzant enllaços a mida completa)."""
    if not zona:
        return []

    selectors = (
        "[class*='carousel'], [id*='carousel'], "
        "[class*='carrusel'], [id*='carrusel'], "
        "[class*='slider'], [id*='slider'], "
        "[class*='swiper'], [class*='slick'], "
        "[class*='splide'], [class*='flickity'], "
        "[class*='gallery'], [class*='galeria'], "
        "[data-ride='carousel'], [data-testid*='carousel']"
    )

    blocs = zona.select(selectors)
    candidates = []
    vistos = set()

    for bloc in blocs:
        # 1) Primer enllaços directes a fotos en alta resolució (típics de galeries Drupal/WordPress)
        for a in bloc.find_all("a", href=True):
            u = urljoin(base_url, a["href"].strip())
            low = u.lower().split("?")[0]
            if (
                low.endswith(EXTENSIONS_IMATGE)
                or "/documents/" in low
                or "/o/adaptive-media/" in low
                or "/image/journal/" in u.lower()
                or "/sites/default/files/" in low
            ) and u not in vistos and not _es_nom_arxiu_firma(u) and not any(p in unquote(low) for p in PARAULES_IMATGE_IGNORAR):
                vistos.add(u)
                candidates.append((u, a.get_text(" ", strip=True)[:160]))

        # 2) Després tags <img> i <source>
        elements = ([bloc] if getattr(bloc, "name", None) == "img" else [])
        elements.extend(bloc.find_all(["img", "source"]))

        for tag in elements:
            u = _url_imatge_de_tag(tag, base_url=base_url)
            alt = tag.get("alt", "") or tag.get("title", "")
            cap = ""
            fig = tag.find_parent("figure")
            if fig and fig.find("figcaption"):
                cap = fig.find("figcaption").get_text(" ", strip=True)
            ctx = " ".join(filter(None, [alt, cap, bloc.get_text(" ", strip=True)[:220]]))
            if (
                u
                and u not in vistos
                and not _es_nom_arxiu_firma(f"{u} {alt}")
                and not any(p in unquote(f"{u} {alt}").lower() for p in PARAULES_IMATGE_IGNORAR)
            ):
                vistos.add(u)
                candidates.append((u, ctx))

        for elem in [bloc] + bloc.find_all(style=re.compile(r"background-image", re.I)):
            m = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem.get("style", ""), re.I)
            if m and m.group(1):
                u = urljoin(base_url, m.group(1).strip())
                if (
                    u not in vistos
                    and not _es_nom_arxiu_firma(u)
                    and not any(p in unquote(u).lower() for p in PARAULES_IMATGE_IGNORAR)
                ):
                    vistos.add(u)
                    candidates.append((u, bloc.get_text(" ", strip=True)[:220]))

    return candidates


def _recollir_urls_imatge_zona(zona, base_url):
    """Recull imatges de contingut general; el carrusel es tracta separadament."""
    candidates = []
    if not zona:
        return candidates
    vistos = set()

    for a_tag in zona.find_all("a", href=True):
        href = urljoin(base_url, a_tag["href"].strip())
        low = href.lower().split("?")[0]
        if (
            low.endswith(EXTENSIONS_IMATGE)
            or "/documents/" in low
            or "/o/adaptive-media/" in low
            or "/image/journal/" in href.lower()
            or "/sites/default/files/" in low
        ) and href not in vistos and not _es_nom_arxiu_firma(href) and not any(p in unquote(low) for p in PARAULES_IMATGE_IGNORAR):
            vistos.add(href)
            candidates.append((href, a_tag.get_text(" ", strip=True)[:120]))

    for img_tag in zona.find_all("img"):
        u = _url_imatge_de_tag(img_tag, base_url=base_url)
        alt_text = img_tag.get("alt", "") or img_tag.get("title", "")
        cap = ""
        fig = img_tag.find_parent("figure")
        if fig and fig.find("figcaption"):
            cap = fig.find("figcaption").get_text(" ", strip=True)
        ctx_tag = " ".join(filter(None, [alt_text, cap]))
        if (
            u
            and u not in vistos
            and not _es_nom_arxiu_firma(f"{u} {alt_text}")
            and not any(p in unquote(f"{u} {alt_text}").lower() for p in PARAULES_IMATGE_IGNORAR)
        ):
            vistos.add(u)
            candidates.append((u, ctx_tag))

    for source_tag in zona.find_all("source"):
        u_s = _url_imatge_de_tag(source_tag, base_url=base_url)
        if (
            u_s
            and u_s not in vistos
            and not _es_nom_arxiu_firma(u_s)
            and not any(p in unquote(u_s).lower() for p in PARAULES_IMATGE_IGNORAR)
        ):
            vistos.add(u_s)
            candidates.append((u_s, ""))

    for elem_bg in zona.find_all(style=re.compile(r"background-image", re.IGNORECASE)):
        m_bg = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem_bg.get("style", ""), re.IGNORECASE)
        if m_bg and m_bg.group(1):
            u_bg = urljoin(base_url, m_bg.group(1).strip())
            if (
                u_bg not in vistos
                and not _es_nom_arxiu_firma(u_bg)
                and not any(p in unquote(u_bg).lower() for p in PARAULES_IMATGE_IGNORAR)
            ):
                vistos.add(u_bg)
                candidates.append((u_bg, ""))

    return candidates


def _recollir_urls_liferay_html_brut(raw_html, base_url):
    if not raw_html:
        return []
    html_unescaped = html_lib.unescape(raw_html).replace("\\/", "/")
    troballes = re.findall(
        r"""(?:https?://[^"'<>\s\\)]+)?(?:/documents/(?:d/[^"'<>\s\\)]+|\d+/\d+/[^"'<>\s\\)]+)|/o/adaptive-media/image/[^"'<>\s\\)]+|/image/journal/article\?[^"'<>\s\\)]+)""",
        html_unescaped,
        flags=re.IGNORECASE,
    )
    candidates = []
    vistos = set()
    for raw_u in troballes:
        u_clean = raw_u.strip().replace(" ", "%20").rstrip(");,")
        u_abs = urljoin(base_url, u_clean)
        low = unquote(u_abs).lower()
        if _es_nom_arxiu_firma(low) or any(p in low for p in PARAULES_IMATGE_IGNORAR):
            continue
        if low.split("?")[0].endswith((".pdf", ".doc", ".docx", ".zip", ".mp3", ".mp4", ".css", ".js")):
            continue
        if u_abs not in vistos:
            vistos.add(u_abs)
            candidates.append((u_abs, "liferay"))
    return candidates


def llegir_enllac_nota_premsa(url):
    try:
        r = _peticio_http_externa(url, timeout=22)
        if r.status_code != 200:
            print(f"  [ENLLAÇ] Resposta HTTP {r.status_code} a {url[:120]}")
            return "", []

        ctype = (r.headers.get("Content-Type") or "").lower()
        if "application/pdf" in ctype or url.lower().split("?")[0].endswith(".pdf"):
            txt_pdf, imgs_pdf = extreure_pdf_i_imatges(r.content)
            print(f"  [ENLLAÇ PDF] Extret: {len(txt_pdf)} caràcters | Imatges: {len(imgs_pdf)}")
            return txt_pdf[:12000], imgs_pdf

        soup = BeautifulSoup(r.text, "html.parser")
        _, _, group_id_url = _extreure_info_liferay(url)

        meta_urls = []
        for prop in (("property", "og:image"), ("name", "twitter:image")):
            meta_img = soup.find("meta", attrs={prop[0]: prop[1]})
            if meta_img and meta_img.get("content"):
                u_meta = urljoin(url, meta_img["content"].strip())
                if not _es_nom_arxiu_firma(u_meta) and not any(p in unquote(u_meta).lower() for p in PARAULES_IMATGE_IGNORAR):
                    meta_urls.append(u_meta)

        for tag in soup(["nav", "footer", "aside", "dialog"]):
            tag.decompose()
        for lateral in soup.select(
            ".navbar, .site-header, .site-footer, #footer, "
            "[class*='cookie'], [id*='cookie'], [class*='gdpr'], [id*='gdpr'], "
            "[class*='related'], [class*='relacionad'], [class*='altres-noticies'], "
            "[class*='otras-noticias'], [class*='legal-notice'], [class*='avis-legal'], [role='dialog']"
        ):
            lateral.decompose()

        contenidor, es_estricte, debug_cont, portlet_arrel = _localitzar_contenidor_article(soup, url)
        print(f"  [CONTENIDOR WEB] {debug_cont} | estricte={es_estricte} | group_id={group_id_url or '-'}")

        raw_contenidor_html = str(contenidor)
        cua_imatges = []
        urls_en_cua = set()

        def _afegir_cua(u_cand, prio, origen, ctx=""):
            if not u_cand or u_cand in urls_en_cua:
                return
            urls_en_cua.add(u_cand)
            prio_final = prio
            if group_id_url:
                m_doc_grp = re.search(r"/documents/(\d+)/", u_cand)
                if m_doc_grp and m_doc_grp.group(1) != group_id_url:
                    prio_final += 4
            cua_imatges.append((u_cand, prio_final, origen, ctx))

        for u, ctx_i in _recollir_urls_imatge_carrusel(contenidor, url):
            _afegir_cua(u, 0, "CARRUSEL", ctx_i)

        for u, ctx_i in _recollir_urls_imatge_zona(contenidor, url):
            _afegir_cua(u, 1, "ARTICLE", ctx_i)

        for u, ctx_i in _recollir_urls_liferay_html_brut(raw_contenidor_html, url)[:20]:
            _afegir_cua(u, 2, "LIFERAY_RAW", ctx_i)

        # Si el contenidor d'article (p. ex. .asset-content) no tenia imatges, cerca dins el portlet Liferay complet abans de saltar al body
        if not cua_imatges and portlet_arrel is not None and portlet_arrel is not contenidor:
            for u, ctx_i in _recollir_urls_imatge_carrusel(portlet_arrel, url):
                _afegir_cua(u, 2, "PORTLET_CARRUSEL", ctx_i)
            for u, ctx_i in _recollir_urls_imatge_zona(portlet_arrel, url):
                _afegir_cua(u, 2, "PORTLET_ARTICLE", ctx_i)
            for u, ctx_i in _recollir_urls_liferay_html_brut(str(portlet_arrel), url)[:20]:
                _afegir_cua(u, 3, "PORTLET_RAW", ctx_i)

        # Prioritzam og:image / twitter:image ABANS que el fallback genèric del body
        for u_meta in meta_urls:
            _afegir_cua(u_meta, 3, "META", "")

        if not any(item[1] <= 2 for item in cua_imatges):
            for u, ctx_i in _recollir_urls_imatge_zona(soup.body or soup, url):
                _afegir_cua(u, 5, "BODY_FALLBACK", ctx_i)

        cua_imatges = _deduplicar_cua_imatges_web(cua_imatges)

        imatges_web = []
        vistos_hash = set()
        for img_url, prio, origen, ctx_img in cua_imatges[:14]:
            if len(imatges_web) >= 6:
                break
            img_ok = _descarregar_imatge_url(img_url, referer=url, mode_lectura=False)
            if img_ok and img_ok["hash"] not in vistos_hash:
                vistos_hash.add(img_ok["hash"])
                img_ok["prioritat_web"] = prio
                img_ok["origen_web"] = origen
                img_ok["context_imatge"] = ctx_img
                print(f"  [IMG WEB:{origen} p={prio}] ({img_ok['ample']}x{img_ok['alt']} px): {img_ok.get('nom_ref', img_url)[:180]}")
                imatges_web.append(img_ok)

        for tag_txt in contenidor.find_all(["script", "style", "noscript", "form"]):
            tag_txt.decompose()

        text = contenidor.get_text(separator="\n", strip=True)
        linies = [l.strip() for l in text.splitlines() if len(l.strip()) > 2]
        text_final = "\n".join(linies)[:12000]
        print(f"  [ENLLAÇ] Text extret: {len(text_final)} caràcters | Imatges vàlides: {len(imatges_web)}")
        return text_final, imatges_web
    except Exception as e:
        print(f"  Avís llegint enllaç {url}: {e}")
        return "", []


def parsejar_correu(raw_bytes, forcar_editor=False, hashes_processats=None, textos_processats_tanda=None):
    if isinstance(raw_bytes, str):
        raw_bytes = raw_bytes.encode("utf-8", errors="replace")
    msg = email.message_from_bytes(raw_bytes)
    assumpte = netejar_etiqueta_spam(decodificar_capcalera(msg.get("Subject")))
    remitent = decodificar_capcalera(msg.get("From"))
    totes_capcaleres = "\n".join(
        f"{k}: {decodificar_capcalera(v)}" for k, v in msg.items()
    )
    es_editor = forcar_editor or es_correu_editor(totes_capcaleres)
    web_remitent = extreure_web_del_remitent(remitent)
    data_str = msg.get("Date", "")
    message_id = (msg.get("Message-ID") or "").strip()

    if es_editor:
        print("  [SISTEMA D'EDICIÓ — PUBLICACIÓ OBLIGATÒRIA] Correu de hola@salseoapp.com: sense filtres de descart (redacció estàndard en català).")

    text_pla = []
    text_html = []
    adjunts_text = []
    adjunts_raw = []
    pdfs_escanejats = []
    imatges_adjunts = []
    imatges_inline_correu = []
    imatges_lectura_adjunts = []
    imatges_lectura_inline = []
    imatges_mime_pendents = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        content_type = (part.get_content_type() or "").lower()
        disposition = (part.get("Content-Disposition") or "").lower()
        content_id = (part.get("Content-ID") or "").strip()
        filename = _obtenir_nom_fitxer_part(part)
        filename_low = filename.lower()
        es_attachment = ("attachment" in disposition) or bool(filename)
        payload = part.get_payload(decode=True)
        if not payload:
            continue

        if content_type == "text/plain" and not es_attachment:
            charset = part.get_content_charset() or "utf-8"
            text_pla.append(netejar_etiqueta_spam(payload.decode(charset, errors="replace")))
        elif content_type == "text/html" and not es_attachment:
            charset = part.get_content_charset() or "utf-8"
            text_html.append(payload.decode(charset, errors="replace"))

        elif content_type == "application/pdf" or filename_low.endswith(".pdf"):
            txt_pdf, imgs_pdf = extreure_pdf_i_imatges(payload)
            imatges_adjunts.extend(imgs_pdf)
            if len(txt_pdf.strip()) >= 80:
                print(f"  [ADJUNT PDF] Llegit: '{filename or 'document.pdf'}' ({len(txt_pdf)} caràcters, {len(imgs_pdf)} imatge/s)")
                txt_pdf_net = netejar_etiqueta_spam(txt_pdf.strip()[:12000])
                adjunts_raw.append(txt_pdf_net)
                adjunts_text.append(f"--- ADJUNT PDF ({filename or 'document.pdf'}) ---\n{txt_pdf_net}")
            else:
                print(f"  [ADJUNT PDF ESCANEJAT] '{filename or 'document.pdf'}' enviat a lectura visual")
                pdfs_escanejats.append(payload)

        elif (
            content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or filename_low.endswith(".docx")
        ):
            txt_doc, imgs_doc = extreure_docx_i_imatges(payload)
            imatges_adjunts.extend(imgs_doc)
            if txt_doc.strip():
                print(f"  [ADJUNT DOCX] Llegit: '{filename or 'document.docx'}' ({len(txt_doc)} caràcters, {len(imgs_doc)} imatge/s)")
                txt_doc_net = netejar_etiqueta_spam(txt_doc.strip()[:12000])
                adjunts_raw.append(txt_doc_net)
                adjunts_text.append(f"--- ADJUNT WORD ({filename or 'document.docx'}) ---\n{txt_doc_net}")

        elif content_type == "application/msword" or filename_low.endswith(".doc"):
            txt_doc_old, imgs_doc_old = extreure_doc_binari(payload)
            imatges_adjunts.extend(imgs_doc_old)
            if txt_doc_old.strip():
                print(f"  [ADJUNT DOC] Llegit: '{filename or 'document.doc'}' ({len(txt_doc_old)} caràcters)")
                txt_doc_old_net = netejar_etiqueta_spam(txt_doc_old.strip()[:12000])
                adjunts_raw.append(txt_doc_old_net)
                adjunts_text.append(f"--- ADJUNT DOC ({filename or 'document.doc'}) ---\n{txt_doc_old_net}")

        elif (
            content_type == "application/vnd.oasis.opendocument.text"
            or filename_low.endswith(".odt")
        ):
            txt_odt, imgs_odt = extreure_odt_i_imatges(payload)
            imatges_adjunts.extend(imgs_odt)
            if txt_odt.strip():
                print(f"  [ADJUNT ODT] Llegit: '{filename or 'document.odt'}' ({len(txt_odt)} caràcters, {len(imgs_odt)} imatge/s)")
                txt_odt_net = netejar_etiqueta_spam(txt_odt.strip()[:12000])
                adjunts_raw.append(txt_odt_net)
                adjunts_text.append(f"--- ADJUNT ODT ({filename or 'document.odt'}) ---\n{txt_odt_net}")

        elif content_type in ("text/rtf", "application/rtf") or filename_low.endswith(".rtf"):
            txt_rtf = extreure_rtf(payload)
            if txt_rtf.strip():
                print(f"  [ADJUNT RTF] Llegit: '{filename or 'document.rtf'}' ({len(txt_rtf)} caràcters)")
                txt_rtf_net = netejar_etiqueta_spam(txt_rtf.strip()[:12000])
                adjunts_raw.append(txt_rtf_net)
                adjunts_text.append(f"--- ADJUNT RTF ({filename or 'document.rtf'}) ---\n{txt_rtf_net}")

        elif (
            (content_type == "text/plain" and es_attachment)
            or filename_low.endswith((".txt", ".md", ".csv", ".text"))
        ):
            charset = part.get_content_charset()
            txt_adj = extreure_text_pla_bytes(payload, charset_hint=charset)
            if txt_adj.strip():
                print(f"  [ADJUNT TXT] Llegit: '{filename or 'nota.txt'}' ({len(txt_adj)} caràcters)")
                txt_adj_net = netejar_etiqueta_spam(txt_adj.strip()[:12000])
                adjunts_raw.append(txt_adj_net)
                adjunts_text.append(f"--- ADJUNT TEXT ({filename or 'nota.txt'}) ---\n{txt_adj_net}")

        elif (content_type == "text/html" and es_attachment) or filename_low.endswith((".html", ".htm")):
            html_adj = extreure_text_pla_bytes(payload, charset_hint=part.get_content_charset())
            txt_html_adj = netejar_etiqueta_spam(BeautifulSoup(html_adj, "html.parser").get_text("\n", strip=True))
            if txt_html_adj.strip():
                print(f"  [ADJUNT HTML] Llegit: '{filename or 'document.html'}' ({len(txt_html_adj)} caràcters)")
                txt_html_net = txt_html_adj.strip()[:12000]
                adjunts_raw.append(txt_html_net)
                adjunts_text.append(f"--- ADJUNT HTML ({filename or 'document.html'}) ---\n{txt_html_net}")

        elif content_type in ("application/zip", "application/x-zip-compressed") or filename_low.endswith(".zip"):
            imgs_zip = extreure_imatges_zip(payload, max_imgs=6)
            if imgs_zip:
                print(f"  [ADJUNT ZIP] Extretes {len(imgs_zip)} imatge/s de '{filename or 'fotos.zip'}'")
                imatges_adjunts.extend(imgs_zip)

        elif content_type.startswith("image/") or filename_low.endswith(EXTENSIONS_IMATGE):
            imatges_mime_pendents.append((payload, filename, filename_low, content_type, disposition, content_id))

    cos_pla = "\n".join(text_pla).strip()
    cos_html = "\n".join(text_html).strip()
    cos_de_html = ""
    if cos_html:
        soup_cos = BeautifulSoup(cos_html, "html.parser")
        for tag_s in soup_cos(["script", "style", "head", "title"]):
            tag_s.decompose()
        cos_de_html = netejar_etiqueta_spam(soup_cos.get_text(separator="\n", strip=True))

    # Prioritzam sempre l'HTML visible (evita textos antics ocults en plantilles duplicades de Mailchimp)
    if len(cos_de_html) >= 80:
        cos_text = cos_de_html
    else:
        cos_text = cos_pla or cos_de_html

    # Control ràpid antiduplicats per contingut (abans de llegir enllaços externs o cridar Gemini Vision)
    huella_contingut, text_norm_duplicat = calcular_huella_contingut(cos_text, "\n\n".join(adjunts_raw))
    es_correccio = es_assumpte_correccio(assumpte)
    if not es_editor and not es_correccio and huella_contingut:
        clau_hash = f"HASH_TEXT:{huella_contingut}"
        ja_registrat = bool(hashes_processats and clau_hash in hashes_processats)
        quasi_identic = _es_text_quasi_duplicat(text_norm_duplicat, textos_processats_tanda)
        if ja_registrat or quasi_identic:
            motiu_dup = "huella exacta ja registrada" if ja_registrat else "text quasi idèntic en aquesta tanda"
            print(f"  -> [DUPLICAT CONTINGUT] Ometent correu duplicat ({motiu_dup}, hash {huella_contingut[:12]}).")
            return {
                "message_id": message_id,
                "assumpte": assumpte,
                "remitent": remitent,
                "es_editor": es_editor,
                "web_remitent": web_remitent,
                "data": data_str,
                "cos_text": cos_text[:8000],
                "adjunts_raw": "\n\n".join(adjunts_raw),
                "adjunts_text": "\n\n".join(adjunts_text),
                "textos_web": "",
                "enllacos": [],
                "videos_youtube": [],
                "imatges": [],
                "imatges_lectura": [],
                "pdfs_escanejats": [],
                "duplicat_contingut": True,
                "huella_contingut": huella_contingut,
                "text_norm_duplicat": text_norm_duplicat,
            }

    # Detecció de firmes dins l'HTML abans d'acceptar qualsevol imatge MIME o remota
    cids_firma, urls_firma = _analitzar_context_imatges_html(cos_html)

    for payload, filename, filename_low, content_type, disposition, content_id in imatges_mime_pendents:
        cid_net = unquote(content_id).strip("<> ").lower()
        te_nom_real_foto = (
            bool(filename)
            and not re.match(r"^image\d*\.(png|jpe?g|gif|webp)$", filename_low)
            and not any(p in filename_low for p in PARAULES_IMATGE_IGNORAR)
        )
        es_adjunt_explicit = ("attachment" in disposition) and te_nom_real_foto

        if _es_nom_arxiu_firma(filename_low):
            print(f"  [IMG FIRMA DESCARTADA] MIME: '{filename or cid_net or content_type}'")
            continue
        if (cid_net and cid_net in cids_firma) and not es_adjunt_explicit:
            print(f"  [IMG FIRMA DESCARTADA] MIME: '{filename or cid_net or content_type}'")
            continue

        es_inline_plantilla = (not te_nom_real_foto) and (
            "inline" in disposition
            or bool(content_id)
            or not filename
            or bool(re.match(r"^image\d*\.(png|jpe?g|gif|webp)$", filename_low))
        )

        img_lec = validar_imatge(
            payload,
            filename,
            mode_lectura=True,
            es_inline_email=es_inline_plantilla and not es_editor,
            forcar_editor=es_editor,
        )
        img_por = validar_imatge(
            payload,
            filename,
            mode_lectura=False,
            es_inline_email=es_inline_plantilla and not es_editor,
            forcar_editor=es_editor,
        )

        if img_lec:
            if es_inline_plantilla and not es_editor:
                imatges_lectura_inline.append(img_lec)
            else:
                imatges_lectura_adjunts.append(img_lec)

        if img_por:
            if es_inline_plantilla and not es_editor:
                print(f"  [IMG INLINE CORREU] Candidata pendent de validació visual: '{filename or content_type}' ({img_por['ample']}x{img_por['alt']} px)")
                imatges_inline_correu.append(img_por)
            else:
                print(f"  [IMG ADJUNT REAL] Trobada: '{filename or content_type}' ({img_por['ample']}x{img_por['alt']} px)")
                imatges_adjunts.append(img_por)
        elif img_lec:
            print(f"  [IMG LECTURA/COMUNICAT] Trobada per llegir text: '{filename or content_type}' ({img_lec['ample']}x{img_lec['alt']} px)")

    # Vídeos de YouTube cercats estrictament al cos visible del correu
    videos_youtube = extreure_videos_youtube(cos_html, cos_text, max_candidats=3)

    # Enllaços de descàrrega de fotos (Google Drive públic, imatges directes, etc.)
    enllacos_fotos = extreure_enllacos_fotos_correu(cos_html, cos_text)
    imatges_drive, urls_fotos_gestionades = (
        _descarregar_imatges_fotos_externes(enllacos_fotos, max_imgs=4)
        if enllacos_fotos
        else ([], set())
    )

    enllacos = extreure_enllacos_utils(cos_html, cos_text, enllacos_excloure=urls_fotos_gestionades)
    textos_web = []
    imatges_web = []
    for u in enllacos:
        if _es_url_index_generic(u):
            continue
        print(f"  Llegint enllaç extern del correu: {u}")
        txt_web, imgs_web = llegir_enllac_nota_premsa(u)
        if txt_web:
            textos_web.append(f"--- CONTINGUT ENLLAÇ ({u}) ---\n{txt_web}")
        if imgs_web:
            imatges_web.extend(imgs_web)

    # Si el cos del correu era curt i el text real venia d'un enllaç web, comprovam també aquesta huella
    duplicat_web = False
    if not huella_contingut and textos_web:
        huella_contingut, text_norm_duplicat = calcular_huella_contingut("\n\n".join(textos_web))
        if not es_editor and not es_correccio and huella_contingut:
            clau_hash = f"HASH_TEXT:{huella_contingut}"
            if (hashes_processats and clau_hash in hashes_processats) or _es_text_quasi_duplicat(text_norm_duplicat, textos_processats_tanda):
                print(f"  -> [DUPLICAT CONTINGUT WEB] Text d'enllaç idèntic a un correu ja processat (hash {huella_contingut[:12]}).")
                duplicat_web = True

    if duplicat_web:
        return {
            "message_id": message_id,
            "assumpte": assumpte,
            "remitent": remitent,
            "es_editor": es_editor,
            "web_remitent": web_remitent,
            "data": data_str,
            "cos_text": cos_text[:8000],
            "adjunts_raw": "\n\n".join(adjunts_raw),
            "adjunts_text": "\n\n".join(adjunts_text),
            "textos_web": "\n\n".join(textos_web)[:15000],
            "enllacos": [u for u in enllacos if not _es_url_index_generic(u)],
            "videos_youtube": [],
            "imatges": [],
            "imatges_lectura": [],
            "pdfs_escanejats": [],
            "duplicat_contingut": True,
            "huella_contingut": huella_contingut,
            "text_norm_duplicat": text_norm_duplicat,
        }

    imatges_html = list(imatges_inline_correu)
    imatges_lectura_html = list(imatges_lectura_inline)
    if not imatges_adjunts and not imatges_drive and not imatges_web and cos_html:
        imgs_h_por, imgs_h_lec = extreure_imatges_html(cos_html, forcar_editor=es_editor, urls_firma=urls_firma)
        imatges_html.extend(imgs_h_por)
        imatges_lectura_html.extend(imgs_h_lec)

    ctx_global = f"{assumpte}\n{cos_text[:1200]}\n{' '.join(textos_web)[:1200]}"
    criteri_adjunts = lambda x: (
        _puntuar_imatge_per_context(x, ctx_global),
        x.get("nativa_horitzontal", False),
        x.get("area_orig", x["ample"] * x["alt"]),
    )
    criteri_web = lambda x: (
        _puntuar_imatge_per_context(x, ctx_global),
        -x.get("prioritat_web", 1),
        x.get("nativa_horitzontal", False),
        x.get("area_orig", x["ample"] * x["alt"]),
    )

    imatges_adjunts.sort(key=criteri_adjunts, reverse=True)
    imatges_drive.sort(key=criteri_adjunts, reverse=True)
    imatges_web.sort(key=criteri_web, reverse=True)
    imatges_html.sort(key=criteri_adjunts, reverse=True)

    candidates_ordenades = imatges_adjunts + imatges_drive + imatges_web + imatges_html
    uniques = []
    vistos_hash = set()
    for im in candidates_ordenades:
        if im["hash"] not in vistos_hash:
            vistos_hash.add(im["hash"])
            uniques.append(im)

    # Validació visual OBLIGATÒRIA (fins i tot amb 1 sola imatge) i fail-closed contra firmes
    imatges_finals = _triar_millor_imatge_amb_gemini(uniques[:6], assumpte, ctx_global) if uniques else []

    candidates_lectura = imatges_lectura_adjunts + imatges_lectura_html + imatges_web
    uniques_lectura = []
    vistos_hash_lec = set()
    for im in candidates_lectura:
        if im["hash"] not in vistos_hash_lec:
            vistos_hash_lec.add(im["hash"])
            uniques_lectura.append(im)
    imatges_lectura_finals = uniques_lectura[:3]

    if imatges_finals:
        print(
            f"  [IMG DESTACADA] Seleccionada única imatge ({imatges_finals[0]['ample']}x{imatges_finals[0]['alt']} px): "
            f"{imatges_finals[0].get('nom_ref', '')[:160]}"
        )
    else:
        print("  [IMG] Cap imatge vàlida aprovada per a portada en aquest correu.")

    return {
        "message_id": message_id,
        "assumpte": assumpte,
        "remitent": remitent,
        "es_editor": es_editor,
        "web_remitent": web_remitent,
        "data": data_str,
        "cos_text": cos_text[:8000],
        "adjunts_raw": "\n\n".join(adjunts_raw),
        "adjunts_text": "\n\n".join(adjunts_text),
        "textos_web": "\n\n".join(textos_web)[:15000],
        "enllacos": [u for u in enllacos if not _es_url_index_generic(u)],
        "videos_youtube": videos_youtube,
        "imatges": imatges_finals,
        "imatges_lectura": imatges_lectura_finals,
        "pdfs_escanejats": pdfs_escanejats[:1],
        "duplicat_contingut": False,
        "huella_contingut": huella_contingut,
        "text_norm_duplicat": text_norm_duplicat,
    }


def _construir_material_base(correu, incloure_avis_imatges=True):
    enllacos_info = []
    for u in correu.get("enllacos", []):
        enllacos_info.append(f"- Enllaç explícit al correu: {u}")
    if correu.get("web_remitent"):
        enllacos_info.append(f"- Domini web del remitent: {correu['web_remitent']}")
    bloc_enllacos = "\n".join(enllacos_info) if enllacos_info else "Cap enllaç extern detectat."

    bloc_videos = ""
    if correu.get("videos_youtube"):
        linies_vid = [
            f"- VIDEO {i}: {v.get('titol') or '(sense títol)'} | {v['url']}"
            for i, v in enumerate(correu["videos_youtube"], start=1)
        ]
        bloc_videos = (
            "\n--- VÍDEOS DE YOUTUBE DETECTATS AL COS DEL CORREU ---\n"
            + "\n".join(linies_vid)
            + "\n"
        )

    avis_imatges = ""
    if incloure_avis_imatges and correu.get("imatges_lectura"):
        avis_imatges = (
            f"\n--- IMATGES ADJUNTES PER LLEGIR ({len(correu['imatges_lectura'])}) ---\n"
            "ATENCIÓ: S'adjunten imatges/cartells/comunicats del correu. Llegeix-ne el text informatiu i ignora qualsevol firma o dada personal de contacte.\n"
        )

    return (
        f"REMITENT_NOMES_REFERENCIA_INTERNA_NO_CITAR: {correu['remitent']}\n"
        f"ASSUMPTE: {netejar_etiqueta_spam(correu['assumpte'])}\n"
        f"DATA_ENVIAMENT_EMAIL_IGNORAR: {correu['data']}\n\n"
        f"--- ENLLAÇOS I WEB DEL REMITENT ---\n{bloc_enllacos}\n"
        f"{bloc_videos}"
        f"{avis_imatges}\n"
        f"--- COS DEL MISSATGE ---\n{netejar_etiqueta_spam(correu['cos_text'])}\n\n"
        f"{correu['adjunts_text']}\n\n"
        f"{correu['textos_web']}"
    ).strip()


def _construir_contents_multimodal(text_base, correu, paraules_font=0, incloure_imatges=True):
    parts = [types.Part.from_text(text=text_base)]
    if incloure_imatges and paraules_font < 120:
        imgs_per_llegir = correu.get("imatges_lectura") or correu.get("imatges") or []
        for im in imgs_per_llegir[:3]:
            parts.append(
                types.Part.from_bytes(
                    data=im["bytes"],
                    mime_type=im["mime"],
                )
            )
    for pdf_bytes in correu.get("pdfs_escanejats", []):
        parts.append(
            types.Part.from_bytes(
                data=pdf_bytes,
                mime_type="application/pdf",
            )
        )
    return [types.Content(role="user", parts=parts)]


def _processar_cronica_integra(correu, autor_cfg, entrades_existents_wp):
    text_original = _obtenir_text_original_cronica(correu)
    if len(re.findall(r"\b\w+\b", text_original)) < 15 and not correu["pdfs_escanejats"]:
        return {
            "es_noticia_cultural_mallorca": False,
            "motiu_descart": f"Crònica de {autor_cfg['nom_canon']} sense text suficient",
        }

    categoria_forzada = autor_cfg.get("categoria_forzada")
    instruccio_cat = (
        f'Assigna OBLIGATÒRIAMENT `"categoria_slug": "{categoria_forzada}"`.'
        if categoria_forzada
        else 'Una sola d\'aquesta llista exacta: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".'
    )

    prompt_seo_cronica = f"""
Aquest text és una CRÒNICA CULTURAL original escrita per **{autor_cfg['nom_canon']}** per a UEP! Mallorca.
Es publicarà íntegrament sense modificar el text de l'autor. La teva única tasca és generar les metadades SEO de Yoast:

- `"titol"`: Si l'assumpte del correu o la primera línia de la crònica ja és un titular clar de l'obra/espectacle/pel·lícula/concert, respecta'l fidelment (sense paraules com "Crònica:", "Adjunt" o "[SPAM]" davant, màxim 75 caràcters). Si no n'hi ha, proposa un titular periodístic fidel al text (màxim 65 caràcters).
- `"categoria_slug"`: {instruccio_cat}
- `"frase_clau"`: Paraula o frase clau SEO de 2 a 4 paraules que aparegui al text original (respectant l'idioma en què estigui escrita la crònica).
- `"metadescripcio"`: Meta descripció SEO de màxim 140 caràcters en el mateix idioma de la crònica que inclogui la `frase_clau`.
- `"etiquetes"`: Llista de 3 a 5 etiquetes rellevants (incloent el nom de l'autor "{autor_cfg['nom_canon']}" i protagonistes/espais).
"""
    material_cronica = (
        f"AUTOR: {autor_cfg['nom_canon']}\n"
        f"ASSUMPTE: {netejar_etiqueta_spam(correu['assumpte'])}\n\n"
        f"{text_original[:15000]}"
    )
    contents = _construir_contents_multimodal(material_cronica, correu, paraules_font=999, incloure_imatges=False)

    try:
        resp, _ = generar_amb_fallback(
            MODELS_CLASSIFICACIO,
            contents,
            types.GenerateContentConfig(
                system_instruction=prompt_seo_cronica,
                temperature=0.1,
                max_output_tokens=2048,
                thinking_config=types.ThinkingConfig(thinking_budget=512),
                response_mime_type="application/json",
                response_schema=SCHEMA_CRONICA,
            )
        )
        metadades = _parsejar_json_segur(resp.text)
    except Exception as e:
        print(f"  [CRÒNICA FALLBACK SEO] Error obtenint metadades ({e}); usant assumpte del correu.")
        titol_fb = netejar_etiqueta_spam(correu.get("assumpte") or f"Crònica de {autor_cfg['nom_canon']}").strip()[:70]
        metadades = {
            "categoria_slug": categoria_forzada or "cultura",
            "titol": titol_fb,
            "frase_clau": titol_fb[:35],
            "metadescripcio": titol_fb[:135],
            "etiquetes": [autor_cfg["nom_canon"], "Cultura", "Mallorca"],
        }

    if categoria_forzada:
        metadades["categoria_slug"] = categoria_forzada

    titol_final = netejar_etiqueta_spam((metadades.get("titol") or correu["assumpte"]).strip())

    titol_norm = _normalitzar_sense_accents(titol_final)
    for ent in entrades_existents_wp:
        titol_ent = _normalitzar_sense_accents(re.sub(r"^\[\d{4}-\d{2}-\d{2}\]\s*", "", ent).split(" — ")[0])
        if titol_norm and titol_ent and titol_norm == titol_ent:
            return {
                "es_noticia_cultural_mallorca": False,
                "motiu_descart": f"Crònica '{titol_final}' ja publicada exactament amb aquest titular",
            }

    html_integre = _convertir_cronica_a_html_integre(text_original, titol_entrada=titol_final)

    wp_author_id = obtenir_id_usuari_wp(autor_cfg)
    if wp_author_id:
        print(f"  [MODO CRÒNICA] Autor: {autor_cfg['nom_canon']} (Usuari WP ID: {wp_author_id}, Secció: {metadades.get('categoria_slug')}) | Text íntegre ({comptar_paraules_html(html_integre)} paraules)")
    else:
        print(f"  [MODO CRÒNICA] Autor: {autor_cfg['nom_canon']} (Secció: {metadades.get('categoria_slug')} | AVÍS: no s'ha trobat usuari a WordPress; es publicarà amb usuari per defecte)")

    metadades["titol"] = titol_final
    metadades["es_noticia_cultural_mallorca"] = True
    metadades["es_embargada"] = False
    metadades["es_cronica_o_cobertura_posterior"] = True
    metadades["es_cronica_integra"] = True
    metadades["autor_nom"] = autor_cfg["nom_canon"]
    metadades["wp_author_id"] = wp_author_id
    metadades["contingut_html"] = html_integre
    metadades["videos_youtube"] = (correu.get("videos_youtube") or [])[:MAX_VIDEOS_YOUTUBE]
    metadades["esdeveniment_data_iso"] = ""
    metadades["esdeveniment_hora_iso"] = ""
    metadades["esdeveniment_lloc"] = ""
    return metadades


def _fase1_classificar_i_metadades(material_base, correu, entrades_existents_wp, paraules_font=0, mode_editor=False):
    entrades_wp_str = "\n".join(f"- {t}" for t in entrades_existents_wp[:35])

    if mode_editor:
        bloc_filtratge = """
MODE EDICIÓ PRIORITÀRIA (`hola@salseoapp.com` — PUBLICACIÓ OBLIGATÒRIA):
- Aquest correu prové del sistema d'edició d'UEP! Mallorca. **NO APLIQUIS CAP FILTRE DE DESCART**:
  * Estableix OBLIGATÒRIAMENT `"es_embargada": false`, `"es_noticia_cultural_mallorca": true` i `"motiu_descart": ""`.
  * Ignora el control de duplicats, el control d'embargaments i els filtres temàtics.
  * Marca `"es_cronica_o_cobertura_posterior": true` si el text relata un acte ja celebrat (crònica, balanç, resum o discurs ja pronunciat); en cas contrari, `false`.
- **L'EXCEPCIÓ DEL CORREU DE L'EDITOR NOMÉS SALTA FILTRES DE DESCART:** Aplica amb **EXACTAMENT LES MATEIXES NORMES** tota la TASCA 2 i tota la redacció periodística en català (sense exempcions d'idioma, estil, privadesa ni estructura).
"""
    else:
        bloc_filtratge = f"""
TASCA 0 — CONTROL D'EMBARGAMENT DE PREMSA (PRIORITAT ABSOLUTA — PROHIBIT PUBLICAR):
- Si el text, els adjunts o qualsevol imatge adjunta indiquen expressament que la informació és una **notícia embargada** (*"noticia embargada"*, *"nota embargada"*, *"sota embargament"*, *"bajo embargo"*, *"under embargo"*, *"no publicar fins a"*, *"prohibida la seva difusió fins"*, etc.), **NO ES POT PUBLICAR**.
- Retorna immediatament `"es_embargada": true`, `"es_noticia_cultural_mallorca": false`, `"es_cronica_o_cobertura_posterior": false` i `"motiu_descart": "Notícia embargada (prohibit publicar)"`.

TASCA 1 — FILTRATGE D'ACTES CULTURALS, LLENGUA CATALANA, COMUNICATS I NOVETATS:
1) **DEFENSA DE LA LLENGUA CATALANA I REIVINDICACIONS LINGÜÍSTIQUES I CULTURALS (PRIORITAT EDITORIAL — ACCEPTAR I PUBLICAR SEMPRE):**
   - S'accepten i es publiquen **TOTS** els comunicats, manifestos, mobilitzacions, concentracions, campanyes, resolucions, debats institucionals o accions en defensa de la **llengua catalana**, els drets lingüístics, l'ensenyament en català i la normalització lingüística a Mallorca i les Illes Balears (impulsats per entitats com l'**Obra Cultural Balear - OCB**, **Joves de Mallorca per la Llengua**, **Plataforma per la Llengua**, col·lectius docents, creadors o qualsevol agent social, cultural o institucional).
   - **ENCARA QUE hi intervinguin partits polítics, institucions o polèmiques parlamentàries/municipals**, si el tema afecta el català, els drets lingüístics o la política cultural, **S'HA D'ACCEPTAR I PUBLICAR** (`"es_noticia_cultural_mallorca": true`, categoria `"cultura"` o la disciplina corresponent).
2) **CONVOCATÒRIES D'AJUDES AL SECTOR CULTURAL (ACCEPTAR) VS. CONVOCATÒRIES DE PREMSA I TRÀMITS NO CULTURALS (DESCARTAR):**
   - **Ajudes, subvencions, beques i convocatòries per al sector cultural (ACCEPTAR I PUBLICAR SEMPRE):** S'accepten i es publiquen **TOTS** els comunicats i notes informatives sobre convocatòries d'ajudes, subvencions, línies de suport, beques, residències artístiques o inversions dirigides al **sector cultural i creatiu de Mallorca i les Illes Balears** (sales de concerts i espais escènics, companyies, artistes, creadors, editorials, audiovisual, equipaments culturals, etc., com les convocatòries de l'**ICIB**, l'**IEB**, el **Consell de Mallorca**, ajuntaments o el Govern).
   - **Convocatòries de premsa / rodes de premsa / invitacions als mitjans (DESCARTAR):** Descarta qualsevol correu que sigui només un avís per a periodistes (*"Convocatòria de premsa"*, *"Convocatòria als mitjans"*, *"Roda de premsa"*, *"Atenció als mitjans"*).
   - **Tràmits administratius aliens a la cultura (DESCARTAR):** Descarta únicament anuncis purament burocràtics sense interès per al sector cultural (com ara sol·licituds de paradistes de mercat, licitacions d'obres generals o tràmits comercials/administratius genèrics).
3) ACTES CULTURALS, FESTES POPULARS, TELEVISIÓ I COMUNICATS DEL SECTOR CULTURAL A MALLORCA:
   - S'accepten els actes culturals, festius i televisius dirigits al públic general (concerts, teatre, dansa, exposicions, guies culturals, presentacions de llibres, cinema, acords audiovisuals, festes populars, campanades de Cap d'Any i retransmissions especials d'IB3 als pobles, revetles, ball de bot, fires amb programació cultural/festiva) que tinguin lloc a MALLORCA.
   - S'accepten també els **comunicats o posicionaments d'entitats, jurats i associacions culturals de Mallorca** (per exemple, comunicats de jurats de premis com els Ciutat de Palma, associacions d'artistes, comissaris, galeristes, músics, escriptors o gestors culturals de les Illes Balears).
4) ACTES PRESENCIALS O CONCURSOS FORA DE MALLORCA AMB VINCULACIÓ MALLORQUINA:
   - **SÍ QUE S'ACCEPTEN** quan tinguin un **vincle directe amb Mallorca**:
     * Participació o premi d'artistes, centres educatius, companyies, músics, escriptors, comissaris o creadors mallorquins o residents a Mallorca.
     * Projectes, gires o exposicions impulsats, produïts o patrocinats per institucions o entitats de Mallorca.
   - **DESCARTA ESTRICTAMENT** concursos escolars, juvenils o autonòmics de Catalunya, País Valencià o altres comunitats si no hi ha cap centre, guanyador o participant de Mallorca.
5) ESDEVENIMENTS, PREMIS I FITES CULTURALS DE MÀXIMA RELLEVÀNCIA ESTATAL O INTERNACIONAL (SÍ QUE S'ACCEPTEN encara que no hi hagi protagonistes de Mallorca):
   - Únicament grans premis i gales culturals de primer ordre (Premis Goya, Premis Max de Teatre, Premis Feroz, Premis Gaudí, Premis Ondas, Premis Nacionales de Cultura / Literatura / Música / Arts Plàstiques, Premi Cervantes, Premi Planeta, Premi d'Honor de les Lletres Catalanes).
   - Grans festivals o cites culturals de primer nivell (Festival de Sant Sebastià, Festival de Màlaga, Festival de Sitges, Festival de Teatre Clàssic d'Almagro, Festival de Mérida, ARCOmadrid).
6) **NOVETATS EDITORIALS I LLANÇAMENTS DE LLIBRES, CINEMA I MÚSICA (INTERÈS CULTURAL GENERAL — SENSE REQUISIT DE VINCULACIÓ AMB MALLORCA):**
   - **LLIBRES (ACCEPTAR I PUBLICAR SEMPRE):** S'accepta i es publica **OBLIGATÒRIAMENT** (`"es_noticia_cultural_mallorca": true`, categoria `"literatura"`) qualsevol nota de premsa sobre la publicació, llançament, reedició o traducció d'un **llibre concret** (novel·la, assaig, poesia, còmic, biografia, divulgació o àlbum il·lustrat) amb títol, autoria i informació editorial, **ENCARA QUE l'autor/a, l'editorial o la temàtica NO tinguin cap vinculació ni referència a Mallorca** (àmbit català, estatal o internacional).
   - **PROHIBIT descartar un llançament de llibre concret** al·legant «sense vincle directe amb Mallorca» ni etiquetant-lo com a «promoció comercial»: els llibres es publiquen a UEP! Mallorca per interès general.
   - També s'accepten estrenes de cinema/plataformes (`"cinema"`) i llançaments musicals o discogràfics (`"musica"`) accessibles des de Mallorca, encara que no tinguin protagonistes locals.
   - **NOTA SOBRE EL CAMP JSON:** Encara que el camp es digui `"es_noticia_cultural_mallorca"`, marca'l **SEMPRE com a `true`** per a tots els casos vàlids d'aquest punt 6 i del punt 5.

CONTROL ESTRICTE DE DUPLICATS VS. ANUNCI PREVI, CRÒNICA POSTERIOR I ACTUALITZACIONS (MOLT IMPORTANT):
Revisa aquest llistat d'entrades recents publicades o en esborrany a UEP! Mallorca:
{entrades_wp_str}

- **ANUNCI PREVI VS. CRÒNICA / COBERTURA POSTERIOR (NO ÉS DUPLICAT — ACCEPTAR I PUBLICAR SEMPRE):**
  * Si al llistat d'entrades recents només consta **l'anunci previ, la prèvia, el programa o la previsió** d'un acte (un pregó, concert, espectacle, gala, lliurament de premis, inauguració, presentació de llibre, festa popular, etc.), i aquest correu n'és la **crònica, balanç, resum, discurs pronunciat o cobertura posterior** de com ha anat l'acte (redacció en passat o present històric, declaracions realitzades durant l'acte, resum del pregó/intervenció, guanyadors, xifres d'assistència o fotografies de la celebració), **NO ÉS DUPLICAT**.
  * En aquest cas, marca OBLIGATÒRIAMENT `"es_noticia_cultural_mallorca": true` i `"es_cronica_o_cobertura_posterior": true`.
  * Una crònica posterior **NOMÉS** és duplicat si al llistat anterior ja consta publicada una **altra crònica o resum posterior** del mateix acte sense aportar dades ni declaracions noves.
  * Per a anuncis previs, programes futurs, comunicats, ajudes o novetats editorials, marca `"es_cronica_o_cobertura_posterior": false`.
- **NOMÉS ÉS DUPLICAT (DESCARTA amb `"es_noticia_cultural_mallorca": false`)** si el correu tracta **exactament del mateix fet o comunicat ja publicat** en la mateixa fase informativa sense aportar cap novetat substancial (per exemple: un reenviament idèntic de la mateixa nota de premsa o un recordatori sense dades noves).
- **NO ÉS DUPLICAT (ACCEPTA I PUBLICA amb `"es_noticia_cultural_mallorca": true`)** si el correu aporta **fets nous, una evolució, una rèplica, un comunicat posterior o una nova acció** sobre un tema, reivindicació, certamen o polèmica ja tractat anteriorment a UEP! Mallorca.

Descarta (`"es_noticia_cultural_mallorca": false`) si:
- És una notícia embargada (`"es_embargada": true`).
- És només una convocatòria de premsa, roda de premsa o un tràmit purament administratiu aliè al sector cultural (com paradistes o bases no culturals).
- És un concurs escolar, local o autonòmic d'altres comunitats sense cap participant ni guanyador de Mallorca.
- És un duplicat exacte sense cap novetat respecte al llistat anterior d'UEP! Mallorca (recorda: una crònica o resum posterior d'un acte que abans només s'havia anunciat prèviament NO és duplicat).
- És una **promoció comercial, sorteig, rifa, descompte, concurs per a clients o una simple felicitació genèrica de festes/Nadal** sense un llançament cultural concret (una nota de premsa sobre la publicació d'un llibre concret NO és promoció comercial i s'ha d'acceptar sempre).
- Tracta de política partidista **aliena a la cultura i a la llengua catalana** (baralles internes de partits, urbanisme, trànsit, pressupostos generals, successos, esports o economia sense relació amb la cultura ni amb el català).
- És spam no cultural, factures, avisos tècnics/administratius o correus personals.
- No conté informació llegible ni al text ni a cap imatge/PDF adjunt.
- **RECORDATORI FINAL:** No descartis MAI una nota de premsa d'un llibre concret (punt 6) per manca de vinculació amb Mallorca.
"""

    prompt_fase1 = f"""
Analitza el correu rebut a hola@uepmallorca.app (incloent adjunts TXT, RTF, DOC, PDF, Word, ODT, enllaços i **totes les imatges, cartells o comunicats gràfics adjunts**).

IDIOMA OBLIGATORI — SEMPRE EN CATALÀ:
- Encara que el text original, l'assumpte o els adjunts estiguin escrits en **castellà** (o en un altre idioma), **HAS DE GENERAR SEMPRE** el titular, la frase clau, la metadescripció i les etiquetes **íntegrament en català natural i normatiu** (respectant únicament noms propis i títols oficials d'obres o premis).

LECTURA OBLIGATÒRIA D'IMATGES, COMUNICATS I CARTELLS:
- Sovint el text del correu és breu o buit perquè el comunicat complet, la nota de premsa o el programa d'actes es troba **dins una imatge adjunta** o un fitxer adjunt. Llegeix íntegrament tot el text visible abans de classificar (ignorant sempre firmes i dades de contacte del remitent).

{bloc_filtratge}

TASCA 2 — TITULAR PERIODÍSTIC I METADADES SEO (si `"es_noticia_cultural_mallorca": true` i `"es_embargada": false`):
- **Titular periodístic (`"titol"`):** Redacta un ÚNIC titular purament periodístic **en català** de màxim 60 caràcters amb noms o dades concretes, fugint del to institucional pla i sense clickbait. Mai incloguis `[SPAM]`, la paraula `spam` ni dades de la firma del remitent. Si és una actualització, rèplica o nou comunicat sobre un tema ja tractat, enfoca el titular directament en la **nova acció, resposta o comunicat**. Si és la crònica o cobertura posterior d'un acte ja anunciat prèviament (`"es_cronica_o_cobertura_posterior": true`), enfoca el titular en **el que ha passat o en el que s'ha dit** (una idea clau del discurs, una cita, un premiat, una xifra o una fita concreta) i evita repetir la fórmula de l'anunci previ.
- **Toponímia:** Escriu SEMPRE "Palma" (PROHIBIT "Palma de Mallorca").
- **Frase clau SEO (`"frase_clau"`):** Ha de ser concreta i vinculada al protagonista, títol o lloc real (2 a 4 paraules, p. ex. nom de l'autor/a, títol del llibre, grup o espectacle + context). **PROHIBIT** fer servir genèrics buits com *"novetats literàries"*, *"actualitat cultural"* o *"notícies culturals"*.
- **Meta descripció:** Màxim 140 caràcters **en català** incloent la `frase_clau` (2 a 4 paraules en català). Mai incloguis dades de contacte o de la firma del remitent.
- **Categoria:** Una sola d'aquesta llista: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".
- **Vídeos de YouTube (`"videos_youtube_valids"`):** Si apareix la secció `VÍDEOS DE YOUTUBE DETECTATS AL COS DEL CORREU`, retorna la llista d'índexs numèrics (1, 2...) dels vídeos que pertanyin realment a aquesta notícia o acte (com a màxim {MAX_VIDEOS_YOUTUBE}). Descarta vídeos genèrics de canal corporatiu, vídeos de signatura o sense relació directa amb el fet principal. Si no n'hi ha cap o cap no encaixa, retorna `[]`.
- **Camps d'esdeveniment (ACF — NOMÉS PER A L'AGENDA LOCAL DE MALLORCA):**
  - PROHIBIT copiar mai la data/hora d'enviament del correu.
  - Si l'acte principal ja s'ha celebrat (`"es_cronica_o_cobertura_posterior": true`), deixa aquests tres camps buits `""` per no publicar un acte passat com a agenda futura (llevat que la nota anunciï clarament una altra cita futura concreta a Mallorca).
  - Omple `"esdeveniment_data_iso"` ("YYYY-MM-DD"), `"esdeveniment_hora_iso"` ("HH:MM:SS") i `"esdeveniment_lloc"` **ÚNICAMENT** si l'acte presencial futur té lloc a **MALLORCA**. Si no té agenda o és fora de Mallorca, deixa'ls buits `""`.
"""
    contents = _construir_contents_multimodal(material_base, correu, paraules_font=paraules_font, incloure_imatges=True)

    resp, _ = generar_amb_fallback(
        MODELS_CLASSIFICACIO,
        contents,
        types.GenerateContentConfig(
            system_instruction=prompt_fase1,
            temperature=0.15,
            max_output_tokens=2048,
            thinking_config=types.ThinkingConfig(thinking_budget=512),
            response_mime_type="application/json",
            response_schema=SCHEMA_FASE1,
        )
    )
    dades = _parsejar_json_segur(resp.text)
    dades["es_cronica_o_cobertura_posterior"] = bool(dades.get("es_cronica_o_cobertura_posterior", False))
    if mode_editor:
        dades["es_embargada"] = False
        dades["es_noticia_cultural_mallorca"] = True
        dades["motiu_descart"] = ""
    elif dades.get("es_embargada"):
        dades["es_noticia_cultural_mallorca"] = False
        if not dades.get("motiu_descart"):
            dades["motiu_descart"] = "Notícia embargada (prohibit publicar)"
    return dades


def _fase2_redactar_article_periodistic(material_base, correu, metadades, paraules_font=0):
    titol_ref = netejar_etiqueta_spam(metadades.get("titol", ""))
    frase_clau = netejar_etiqueta_spam(metadades.get("frase_clau", ""))

    if paraules_font >= 350:
        instruccio_extensio = (
            f"DESENVOLUPAMENT COMPLET OBLIGATORI: El material font conté abundant informació real ({paraules_font} paraules). "
            "Redacta un article periodístic complet d'entre **350 i 600 paraules** (repartides en 5 a 7 paràgrafs i 2 o 3 subtítols `<h2>`), "
            "integrant TOTS els fets, dates exactes, horaris, repertoris o títols d'obres, autors, intèrprets, xifres econòmiques d'inversió o pressupost públic, fases d'actuació, precedents, terminis i declaracions literals que figuren a la font. "
            "PROHIBIT retallar ni resumir el repertori o els detalls concrets."
        )
    else:
        instruccio_extensio = (
            "EXTENSIÓ AJUSTADA A LA FONT: Desenvolupa totes les dades reals disponibles al material original en 2 o 3 paràgrafs ben estructurats "
            "(entre 180 i 320 paraules), sense inventar ni afegir palla retòrica."
        )

    bloc_post_acte = ""
    if metadades.get("es_cronica_o_cobertura_posterior"):
        bloc_post_acte = (
            "\nENFOCAMENT DE CRÒNICA POSTERIOR (L'ACTE JA S'HA CELEBRAT):\n"
            "- Redacta la peça com una **crònica periodística del que ha passat i del que s'ha dit** (NO com un anunci d'un acte futur). "
            "Prioritza des del primer paràgraf el contingut del discurs/pregó/espectacle, els moments o records destacats, les cites literals (`«...»`), "
            "les xifres d'assistència o premiats si consten. Si la nota també cita cites futures del mateix programa, deixa-les per al bloc final.\n"
        )

    prompt_redaccio = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
- **IDIOMA OBLIGATORI — SEMPRE EN CATALÀ (PROHIBIT PUBLICAR EN CASTELLÀ):** Encara que el correu original, l'assumpte, els adjunts o els enllaços estiguin escrits en **castellà** (o en qualsevol altre idioma), **TRADUEIX I REDACTA TOTA LA NOTÍCIA ÍNTEGRAMENT EN CATALÀ NATURAL I NORMATIU** (mantenint en el seu idioma original únicament els noms propis, entitats i títols oficials d'obres o premis). No copiis mai paràgrafs literals en castellà.

Redacta una notícia periodística en català a partir del text, adjunt, enllaç o **imatges/comunicats adjunts** proporcionats. Aprofita al màxim cada dada real del material original (incloent tot el text dels adjunts TXT, RTF, DOC, PDF, Word, ODT, enllaços i de les imatges o cartells adjunts) i escriu amb rigor informatiu, precisió i pols periodístic real.

{instruccio_extensio}
{bloc_post_acte}
LLISTA NEGRA DE CLIXÉS I FÓRMULES DE IA PROHIBIDES (NO LES ESCRIGUIS MAI):
- PROHIBIT obrir amb frases tòpiques o poètiques buides com *"s'ha omplert de música i solidaritat"*, *"ha vibrat amb"*, *"un viatge sonor"*, *"una cita ineludible"*, *"una vetllada màgica"*. Entra DIRECTE al fet concret des de la primera paraula.
- PROHIBIT usar crosses burocràtiques o de farciment com *"equipament cultural"*, *"del territori"*, *"espai de referència"*, *"per a la ciutadania"*, *"ha remarcat la importància"*, *"posa en valor"*, *"per la seva banda"*, *"catalitzadors socials"*, *"memòria col·lectiva"*, *"dinamització institucional"*.
- PROHIBIT tancaments institucionals genèrics del tipus *"Tota la informació es pot consultar al web..."* o *"Per a més informació, visitau..."*. L'article acaba amb l'última dada periodística rellevant.
- **PROHIBIT FITXES COMERCIALS I DETALLS DE CATÀLEG EDITORIAL:** En notícies de llibres, còmics o discos, **NO incloguis MAI** dades comercials o tècniques de catàleg com el nombre de pàgines, tipus d'enquadernació o format (*cartoné*, *rústica*, *tapa dura*, *tapa tova*, *sobrecoberta*, dimensions, *ISBN*, *dipòsit legal*, *EAN*, *PVP* o preu de venda al públic en euros). Centra't en la temàtica, l'argument, la trajectòria de l'autor/a, l'editorial, la col·lecció o el context cultural. (El preu sí que és vàlid per a entrades d'espectacles/concerts o per a imports de subvencions i inversions públiques).
- **PROHIBIT REDUNDÀNCIES PER ENCAIXAR LA `frase_clau`:** No escriguis mai pleonasmes ni fórmules forçades com *"aquesta novetat de les novetats literàries"*, *"en el marc de les novetats literàries"* ni repeteixis la mateixa arrel lèxica seguida.

REGLES ESTRICTES D'EXACTITUD, DETALL I CITES LITERALS (MOLT IMPORTANT):
- **PROHIBIT RESUMIR REPERTORIS, DATES NI ROLS:** Si la font cita dates exactes (dia de la setmana, número i mes), hores, títols de peces o obres, compositors, directors, solistes, entitats beneficiàries, partides econòmiques o l'equip tècnic, **inclou-los TOTS amb precisió** (usa cometes baixes `«...»` per a títols de peces/cançons i cursiva `<em>...</em>` per a títols d'obres majors o lemes; no incloguis mai dades comercials de catàleg com pàgines, enquadernació, ISBN o preu de venda de llibres).
- **CITES TEXTUALS OBLIGATÒRIES:** Si el material original inclou declaracions d'autoritats, artistes o organitzadors, reprodueix-ne fragments breus **entrecomillats literalment** (`«...»`) en lloc de parafrasejar-los amb llenguatge institucional pla.
- **ORDRE TEMÀTIC ESTRICTE:** Agrupa sempre el programa artístic, els intèrprets i l'equip tècnic/escènic dins els blocs artístics corresponents. Si hi ha presència o declaracions institucionals (batles, consellers, presidents), col·loca-les **SEMPRE en un últim subtítol `<h2>` independent** al final de la notícia, sense barrejar-hi dades de l'espectacle ni de l'equip tècnic.
- **ZERO INVENCIONS I ZERO [SPAM]:** Utilitza EXCLUSIVAMENT dades reals de la font. Mai escriguis `[SPAM]`, `SPAM`, el nom del cap de premsa (`REMITENT_NOMES_REFERENCIA_INTERNA_NO_CITAR`), `salseoapp.com` ni la data d'enviament de l'email (`DATA_ENVIAMENT_EMAIL_IGNORAR`).
- **PRIVADESA I SIGNATURES:** NO incloguis MAI dades de la firma del remitent del correu (nom i càrrec de la persona de comunicació o premsa, telèfons de contacte, adreça postal del remitent ni correu electrònic).

TRACTAMENT I ESTIL PERIODÍSTIC:
- **Piràmide invertida i 5W:** El primer paràgraf (lead) respon directament Qui, Què, Quan (data i hora exactes si consten), On i Per què.
  * Si la notícia tracta sobre la defensa de la llengua catalana, drets lingüístics o reivindicacions culturals, exposa amb claredat i rigor les demandes, els arguments de les entitats implicades i el context institucional o social.
  * Si el correu és un nou comunicat, rèplica, actualització o nova fase sobre un assumpte cultural ja tractat prèviament, destaca des de la primera frase quin és el **nou fet, posicionament o decisió**.
  * Si l'acte se celebra fora de Mallorca i compta amb artistes o institucions de Mallorca, destaca'ls des del primer paràgraf.
- **Frases curtes, directes i precises:** Mai en primera persona. Respecta els noms propis i títols d'obres sense traduir-los. Escriu SEMPRE **"Palma"** (PROHIBIT "Palma de Mallorca").

ESTRUCTURA HTML NETA:
- Retorna **ÚNICAMENT el codi HTML del cos de la notícia** (sense ```html, sense titular H1 inicial, sense <hr>, sense imatges ni peus de foto inserits i sense `<iframe>` ni URLs de YouTube inserides; els vídeos validats s'insereixen automàticament després).
- **Subtítols (`<h2>`):** Divideix el text lògicament amb 2 o 3 subtítols `<h2>` descriptius i periodístics (NO utilitzis H3 ni H4). Si la notícia és curta (menys de 220 paraules), no posis cap subtítol `<h2>`.
- **Llistes dins del cos:** Si la nota detalla diverses cites futures, actuacions previstes o exposicions d'una temporada, pots presentar-les amb una llista clara `<ul><li><strong>Títol / Data:</strong> descripció...</li></ul>`.
- **Paraula clau (`{frase_clau}`):** Integra "{frase_clau}" una vegada al primer paràgraf i, com a molt, una altra vegada a la resta de l'article **NOMÉS si encaixa de forma completament natural**. Si sona artificial o repetitiva, omet la segona aparició.
- **Negretes (`<strong>`):** Aplica negretes exclusivament a entitats clau (persones, artistes, establiments, municipis o espais culturals i dates rellevants).
- **Caixa de Dades Pràctiques (CRITERI ESTRICTE — NO ABUSAR-NE):**
  * Col·loca al final un bloc `<h2>Dades pràctiques</h2>` amb `<ul><li>...</li></ul>` **ÚNICAMENT** quan la notícia reculli un esdeveniment o programació amb **més d'un horari o sessió**, que s'allargui **més d'un dia**, o que inclogui **diversos actes o cites programades** (festivals, fires, cicles, exposicions de diversos dies, múltiples presentacions o diversos concerts).
  * **PROHIBIT posar `<h2>Dades pràctiques</h2>`** si es tracta d'un **acte únic d'un sol dia i un sol horari**, ni tampoc si és una inversió/subvenció d'obres, un comunicat, novetat editorial, disc o notícia sense agenda.
- **Enllaç al web del remitent / entitat:** Revisa `ENLLAÇOS I WEB DEL REMITENT`. Si hi consta un enllaç explícit del correu o un domini web corporatiu del remitent, integra **un sol enllaç HTML net** (`<a href="URL" target="_blank" rel="noopener noreferrer">nom de l'entitat o recurs</a>`) ancorat sobre una paraula o nom real dins d'una frase informativa. No creïs mai un paràgraf de tancament només per dir que la informació és al web. Si s'indica "Cap enllaç extern detectat.", no posis cap enllaç.

Titular periodístic de referència: "{titol_ref}"
"""
    contents = _construir_contents_multimodal(material_base, correu, paraules_font=paraules_font, incloure_imatges=True)

    resp, model_usat = generar_amb_fallback(
        MODELS_REDACCIO,
        contents,
        types.GenerateContentConfig(
            system_instruction=prompt_redaccio,
            temperature=0.25,
            max_output_tokens=6144,
            thinking_config=types.ThinkingConfig(thinking_budget=1024),
        )
    )
    html_generat = netejar_etiqueta_spam((resp.text or "").strip())
    return html_generat, model_usat


def processar_amb_gemini(correu, entrades_existents_wp):
    bloc_contingut_real = f"{correu['cos_text']} {correu['adjunts_text']} {correu['textos_web']}".strip()
    paraules_font = len(re.findall(r"\b\w+\b", bloc_contingut_real))
    material_base = _construir_material_base(correu, incloure_avis_imatges=(paraules_font < 120))
    es_editor = bool(correu.get("es_editor"))

    if not es_editor:
        motiu_embargo = detectar_embargo_premsa(correu)
        if motiu_embargo:
            return {
                "es_embargada": True,
                "es_noticia_cultural_mallorca": False,
                "motiu_descart": f"Notícia embargada detectada ('{motiu_embargo}') — prohibit publicar",
            }

        autor_cronica = detectar_autor_cronica(correu)
        if autor_cronica:
            return _processar_cronica_integra(correu, autor_cronica, entrades_existents_wp)

        te_imatges_lectura = bool(correu.get("imatges_lectura") or correu.get("imatges"))
        if paraules_font < 40 and not correu["pdfs_escanejats"] and not te_imatges_lectura:
            return {
                "es_noticia_cultural_mallorca": False,
                "motiu_descart": f"Contingut insuficient ({paraules_font} paraules; possible enllaç sense text accessible)",
            }

    metadades = _fase1_classificar_i_metadades(
        material_base,
        correu,
        entrades_existents_wp,
        paraules_font=paraules_font,
        mode_editor=es_editor,
    )
    if not es_editor and (metadades.get("es_embargada") or not metadades.get("es_noticia_cultural_mallorca")):
        return metadades

    videos_correu = correu.get("videos_youtube") or []
    if videos_correu:
        indices_v = [
            int(i) for i in (metadades.get("videos_youtube_valids") or [])
            if isinstance(i, int) and 1 <= i <= len(videos_correu)
        ]
        videos_valids = [videos_correu[i - 1] for i in dict.fromkeys(indices_v)][:MAX_VIDEOS_YOUTUBE]
        metadades["videos_youtube"] = videos_valids
        if videos_valids:
            resum_v = ", ".join(f"{v['id']} ('{v.get('titol', '')[:50]}')" for v in videos_valids)
            print(f"  [YOUTUBE] Seleccionats per inserir ({len(videos_valids)}): {resum_v}")
        else:
            print("  [YOUTUBE] Cap vídeo del correu seleccionat com a pertinent per a la notícia.")
    else:
        metadades["videos_youtube"] = []

    metadades["es_editor"] = es_editor
    etiqueta_log = (
        "[TITULAR EDITOR]"
        if es_editor
        else ("[TITULAR CRÒNICA POST-ACTE]" if metadades.get("es_cronica_o_cobertura_posterior") else "[TITULAR PERIODÍSTIC]")
    )
    print(f"  {etiqueta_log} {metadades.get('titol', '')}")

    html_article, model_usat = _fase2_redactar_article_periodistic(
        material_base,
        correu,
        metadades,
        paraules_font=paraules_font,
    )
    num_paraules = comptar_paraules_html(html_article)
    etiqueta_red = "[REDACCIÓ EDITOR]" if es_editor else "[REDACCIÓ]"
    print(f"  {etiqueta_red} Model: {model_usat} | Paraules font: {paraules_font} -> Paraules article: {num_paraules}")

    metadades["contingut_html"] = html_article
    return metadades


def pujar_imatge_wordpress(imatge_dict, titol_alt):
    if not imatge_dict:
        return None
    slug_nom = re.sub(r"[^a-z0-9]+", "-", netejar_etiqueta_spam(titol_alt).lower()).strip("-")[:45] or "premsa-uep"
    nom_fitxer = f"{slug_nom}.{imatge_dict['ext']}"

    r = peticio_wp(
        "POST",
        "/media",
        files=(nom_fitxer, imatge_dict["bytes"], imatge_dict["mime"]),
        data_form={"title": titol_alt, "alt_text": titol_alt},
        timeout=(10, 45),
    )
    if r is not None and r.status_code in (200, 201):
        dades_media = r.json()
        media_id = dades_media.get("id")
        print(f"  Imatge destacada pujada a WordPress (ID {media_id}, {imatge_dict['ample']}x{imatge_dict['alt']} px)")
        return media_id

    codi = r.status_code if r is not None else "sense resposta"
    print(f"  Avís pujant imatge '{nom_fitxer}' (HTTP {codi})")
    return None


def obtenir_id_categoria_wp(slug):
    for candidat in (slug, "cultura", "altres"):
        try:
            r = peticio_wp("GET", "/categories", params={"slug": candidat}, timeout=(10, 30))
            if r is not None and r.status_code == 200 and r.json():
                return [r.json()[0]["id"]]
        except requests.exceptions.ConnectTimeout:
            raise
        except Exception:
            pass
    return []


def obtenir_o_crear_etiquetes(llista_noms):
    ids = []
    for nom in llista_noms:
        nom_net = normalitzar_toponim_palma(nom.strip())
        if not nom_net:
            continue
        try:
            r = peticio_wp("GET", "/tags", params={"search": nom_net}, timeout=(10, 30))
            if r is not None and r.status_code == 200:
                coincidencies = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
                if coincidencies:
                    ids.append(coincidencies[0]["id"])
                    continue
            r_create = peticio_wp("POST", "/tags", json_data={"name": nom_net}, timeout=(10, 30))
            if r_create is not None and r_create.status_code in (200, 201):
                ids.append(r_create.json()["id"])
        except requests.exceptions.ConnectTimeout:
            raise
        except Exception as e:
            print(f"  Avís gestionant etiqueta '{nom_net}': {e}")
    return ids


def netejar_html(html, preservar_paragrafs=False):
    html = normalitzar_toponim_palma(html)
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    soup = BeautifulSoup(html, "html.parser")
    for h1 in soup.find_all("h1"):
        h1.name = "h2"
    for h_sub in soup.find_all(["h3", "h4"]):
        h_sub.name = "h2"
    tags_eliminar = ["img", "figure"] if preservar_paragrafs else ["img", "figure", "iframe"]
    for img_extra in soup.find_all(tags_eliminar):
        img_extra.decompose()
    if not preservar_paragrafs:
        _eliminar_paragrafs_farciment_institucional(soup)
        _eliminar_frases_fitxa_editorial(soup)
    for a in soup.find_all("a", href=True):
        href_net = netejar_url_tracking(a["href"])
        if href_net.startswith(("http://", "https://")):
            a["href"] = href_net
            a["target"] = "_blank"
            a["rel"] = "noopener noreferrer"
    return str(soup)


def vincular_imatge_a_post(post_id, media_id):
    if not (post_id and media_id):
        return False
    media_int = int(media_id)
    try:
        peticio_wp("POST", f"/media/{media_int}", json_data={"post": int(post_id)}, timeout=(10, 30))
    except requests.exceptions.ConnectTimeout:
        raise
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
        timeout=(10, 40),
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
    es_editor = bool(article.get("es_editor"))
    if not es_editor and article.get("es_embargada"):
        print("  -> Bloquejat: intent de publicar notícia embargada.")
        return ""

    es_cronica = bool(article.get("es_cronica_integra"))
    wp_author_id = article.get("wp_author_id")
    videos_youtube = article.get("videos_youtube") or []

    if es_cronica:
        titol = netejar_etiqueta_spam((article.get("titol") or "").strip())
        metadesc = netejar_etiqueta_spam((article.get("metadescripcio") or "").strip())
        frase_clau = netejar_etiqueta_spam((article.get("frase_clau") or "").strip())
        contingut_final = netejar_etiqueta_spam((article.get("contingut_html") or "").strip())
    else:
        titol = normalitzar_toponim_palma((article.get("titol") or "").strip())
        metadesc = normalitzar_toponim_palma((article.get("metadescripcio") or "").strip())
        frase_clau = normalitzar_toponim_palma((article.get("frase_clau") or "").strip())
        contingut_final = netejar_html(article.get("contingut_html") or "", preservar_paragrafs=False)

    contingut_final = inserir_videos_youtube_html(contingut_final, videos_youtube)

    cat_ids = obtenir_id_categoria_wp(article.get("categoria_slug", "cultura"))
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))

    imatge_portada = imatges_correu[0] if imatges_correu else None
    if not imatge_portada and videos_youtube:
        imatge_portada = obtenir_miniatura_youtube(videos_youtube)

    media_id_principal = None
    if imatge_portada:
        media_id_principal = pujar_imatge_wordpress(imatge_portada, titol)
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
        "content": contingut_final,
        "excerpt": metadesc,
        "status": "draft",
        "categories": cat_ids,
        "tags": tag_ids,
        "meta": meta_dict,
    }
    if wp_author_id:
        payload["author"] = int(wp_author_id)
    if te_acf:
        payload["acf"] = acf_dict
    if media_id_principal:
        payload["featured_media"] = int(media_id_principal)

    resp = peticio_wp("POST", "/posts", json_data=payload, timeout=(10, 45))
    resp.raise_for_status()
    dades = resp.json()
    post_id = dades.get("id")

    featured_actual = dades.get("featured_media") or 0
    if media_id_principal:
        if int(featured_actual) != int(media_id_principal):
            ok = vincular_imatge_a_post(post_id, media_id_principal)
            print(f"  -> Vinculació portada post {post_id} (ID {media_id_principal}): {'OK' if ok else 'Revisar'}")
        else:
            try:
                peticio_wp("POST", f"/media/{int(media_id_principal)}", json_data={"post": int(post_id)}, timeout=(10, 30))
            except Exception:
                pass

    if ESTAT_PUBLICACIO != "draft":
        time.sleep(1)
        update_pub = {
            "status": ESTAT_PUBLICACIO,
            "content": contingut_final,
        }
        if wp_author_id:
            update_pub["author"] = int(wp_author_id)
        if media_id_principal:
            update_pub["featured_media"] = int(media_id_principal)
        r_pub = peticio_wp("POST", f"/posts/{int(post_id)}", json_data=update_pub, timeout=(10, 45))
        if r_pub is not None and r_pub.status_code == 200:
            dades = r_pub.json()
            featured_actual = dades.get("featured_media") or featured_actual

    acf_guardat = dades.get("acf") if isinstance(dades.get("acf"), dict) else acf_dict
    info_ev = (
        f" | ACF WP: data='{acf_guardat.get('data', '')}' / hora='{acf_guardat.get('hora', '')}' / lloc='{acf_guardat.get('lloc', '')}'"
        if te_acf else ""
    )
    info_autor = f" | Autor: {article.get('autor_nom', 'Redacció')}" if es_cronica else ""
    info_yt = f" | YouTube: {len(videos_youtube)}" if videos_youtube else ""
    print(f"  -> Entrada creada ({ESTAT_PUBLICACIO}): [{titol}] ID: {post_id} (Portada: {featured_actual or 'Cap'}{info_autor}{info_yt}{info_ev})")
    return f"{titol} — {metadesc}"


def executar_lector():
    ids_processats = carregar_registre_processats()
    set_ids = set() if IGNORAR_REGISTRE else set(ids_processats)
    entrades_wp = obtenir_entrades_recents_wp()
    textos_processats_tanda = []

    data_des_de = (datetime.now() - timedelta(days=DIES_ENRERE_CORREUS)).strftime("%d-%b-%Y")
    print(f"Connectant a {IMAP_HOST} ({IMAP_USER}) per revisar correus des de {data_des_de} (ignorar_registre={IGNORAR_REGISTRE})...")

    mail = connectar_imap_segur(wp_timeout_conn=_ESTAT_WP["connect_timeout"])
    carpetes_revisar = _obtenir_carpetes_revisar(mail)

    cua_editor = []
    cua_normals = []
    vistos_cua = set()

    for carpeta in carpetes_revisar:
        carpeta_neta = carpeta.strip('"')
        if not _seleccionar_carpeta_imap(mail, carpeta_neta):
            continue

        try:
            status, data = mail.uid("search", None, f'(SINCE "{data_des_de}")')
        except Exception as e:
            print(f"  Avís cercant correus a '{carpeta_neta}': {e}")
            continue

        if status != "OK" or not data or not data[0]:
            continue

        uids_correu = [
            u.decode("ascii", errors="ignore").strip()
            for u in data[0].split()
            if u.strip().isdigit()
        ]
        if carpeta_neta == "INBOX":
            print(f"Correus trobats a INBOX en els darrers {DIES_ENRERE_CORREUS} dies: {len(uids_correu)}")

        for uid in reversed(uids_correu):
            try:
                st_hdr, header_data = mail.uid("fetch", uid, "(BODY.PEEK[HEADER])")
            except Exception as e:
                print(f"  Avís llegint capçalera UID {uid} a '{carpeta_neta}': {e}")
                continue

            if st_hdr != "OK":
                continue

            raw_hdr = _extreure_bytes_fetch(header_data)
            if not raw_hdr:
                continue

            msg_hdr = email.message_from_bytes(raw_hdr)
            msg_id = (msg_hdr.get("Message-ID") or f"uid-{carpeta_neta}-{uid}").strip()
            if msg_id in vistos_cua:
                continue
            vistos_cua.add(msg_id)

            totes_cap = "\n".join(f"{k}: {decodificar_capcalera(v)}" for k, v in msg_hdr.items())
            es_ed = es_correu_editor(totes_cap)
            es_cron = es_remitent_cronista(decodificar_capcalera(msg_hdr.get("From")))
            assumpte_prev = netejar_etiqueta_spam(decodificar_capcalera(msg_hdr.get("Subject")))

            if es_ed:
                if f"PUBLISHED:{msg_id}" in set_ids:
                    continue
                cua_editor.append((carpeta_neta, uid, msg_id, assumpte_prev, True, False))
            elif es_cron:
                if f"PUBLISHED_CRONICA:{msg_id}" in set_ids:
                    continue
                cua_editor.append((carpeta_neta, uid, msg_id, assumpte_prev, False, True))
            elif carpeta_neta == "INBOX":
                if msg_id in set_ids:
                    continue
                cua_normals.append((carpeta_neta, uid, msg_id, assumpte_prev, False, False))

    if cua_editor:
        print(f"Correus prioritaris (editor / cròniques) pendents: {len(cua_editor)}")

    cua_final = cua_editor + cua_normals[:MAX_CORREUS_PER_EXECUCIO]

    comptador_nous = 0
    carpeta_actual = None
    tall_connexio_wp = False
    for carpeta_neta, uid, msg_id, assumpte_prev, es_ed, es_cron in cua_final:
        if carpeta_neta != carpeta_actual:
            if not _seleccionar_carpeta_imap(mail, carpeta_neta):
                print(f"  Avís: no s'ha pogut reobrir '{carpeta_neta}'. Saltant '{assumpte_prev}'.")
                carpeta_actual = None
                continue
            carpeta_actual = carpeta_neta

        etiqueta = f"[EDITOR PRIORITARI - {carpeta_neta}] " if es_ed else (f"[CRÒNICA - {carpeta_neta}] " if es_cron else "")
        print(f"\nAnalitzant nou correu {etiqueta}: {assumpte_prev}")

        try:
            st_msg, msg_data = mail.uid("fetch", uid, "(BODY.PEEK[])")
        except Exception as e:
            print(f"  Avís: error descarregant correu '{assumpte_prev}' (UID {uid}): {e}")
            continue

        if st_msg != "OK":
            print(f"  Avís: resposta IMAP '{st_msg}' descarregant '{assumpte_prev}' (UID {uid}).")
            continue

        raw_msg = _extreure_bytes_fetch(msg_data)
        if not raw_msg:
            print(f"  Avís: no s'han pogut obtenir els bytes de '{assumpte_prev}' (UID {uid}, possiblement esborrat o mogut).")
            continue

        correu = parsejar_correu(
            raw_msg,
            forcar_editor=es_ed,
            hashes_processats=set_ids,
            textos_processats_tanda=textos_processats_tanda,
        )
        if not correu["message_id"]:
            correu["message_id"] = msg_id

        if correu.get("duplicat_contingut"):
            if msg_id not in ids_processats:
                ids_processats.append(msg_id)
            set_ids.add(msg_id)
            comptador_nous += 1
            continue

        try:
            resultat = processar_amb_gemini(correu, entrades_wp)
            if es_ed or (resultat.get("es_noticia_cultural_mallorca") and not resultat.get("es_embargada")):
                es_dup_wp = False
                titol_dup_wp = ""
                if not es_ed and not es_assumpte_correccio(correu.get("assumpte")):
                    es_post_acte = bool(resultat.get("es_cronica_o_cobertura_posterior"))
                    es_dup_wp, titol_dup_wp = _titol_duplicat_en_wp(
                        resultat.get("titol", ""),
                        entrades_wp,
                        nomes_exacte=es_post_acte,
                    )

                if es_dup_wp:
                    print(f"  -> [DUPLICAT TITULAR WP] Descartat abans de publicar: massa similar a '{titol_dup_wp}'.")
                else:
                    resum_nova = crear_entrada_wordpress(resultat, correu["imatges"])
                    data_avui = datetime.now().strftime("%Y-%m-%d")
                    entrades_wp.insert(0, f"[{data_avui}] {resum_nova}")
                    if es_ed:
                        pub_key = f"PUBLISHED:{msg_id}"
                        if pub_key not in ids_processats:
                            ids_processats.append(pub_key)
                        set_ids.add(pub_key)
                    if resultat.get("es_cronica_integra") or es_cron:
                        cron_key = f"PUBLISHED_CRONICA:{msg_id}"
                        if cron_key not in ids_processats:
                            ids_processats.append(cron_key)
                        set_ids.add(cron_key)
            else:
                print(f"  -> Descartat: {resultat.get('motiu_descart', 'No és notícia cultural de Mallorca')}")

            if msg_id not in ids_processats:
                ids_processats.append(msg_id)
            set_ids.add(msg_id)

            huella = correu.get("huella_contingut")
            if not es_ed and huella:
                hash_key = f"HASH_TEXT:{huella}"
                if hash_key not in ids_processats:
                    ids_processats.append(hash_key)
                set_ids.add(hash_key)
            if not es_ed and correu.get("text_norm_duplicat"):
                textos_processats_tanda.append(correu["text_norm_duplicat"])

            comptador_nous += 1
            time.sleep(2)
        except requests.exceptions.ConnectTimeout as e:
            print(f"  Tall ràpid: uepmallorca.app:443 ha deixat de respondre processant '{assumpte_prev}' ({e}). S'interromp la tanda.")
            tall_connexio_wp = True
            break
        except Exception as e:
            print(f"  Error processant correu '{assumpte_prev}': {e}")

    try:
        mail.logout()
    except Exception:
        pass
    desar_registre_processats(ids_processats)
    print(f"\nRevisió completada. Correus nous processats en aquesta tanda: {comptador_nous}")
    if tall_connexio_wp:
        raise SystemExit(1)


if __name__ == "__main__":
    executar_lector()
