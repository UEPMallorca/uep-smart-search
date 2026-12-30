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

MIN_CHARS_HUELLA_DUPLICAT = 120
LLINDAR_SIMILITUD_TEXT_TANDA = 0.90
LLINDAR_SIMILITUD_TITOL_WP = 0.82

CORREUS_EDITOR = ("hola@salseoapp.com",)
DOMINIS_INTERNS_IGNORAR = ("salseoapp.com", "uepmallorca.app")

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
            "antonio miguel morales", "antonio m. morales", "antonio m morales",
            "antonio morales", "a. m. morales", "a. miguel morales",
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
        "es_embargada", "es_noticia_cultural_mallorca", "es_cronica_o_cobertura_posterior",
        "motiu_descart", "categoria_slug", "titol", "frase_clau", "metadescripcio",
        "etiquetes", "esdeveniment_data_iso", "esdeveniment_hora_iso",
        "esdeveniment_lloc", "videos_youtube_valids",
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
    required=["categoria_slug", "titol", "frase_clau", "metadescripcio", "etiquetes"],
)

SCHEMA_SELECCIO_IMATGE = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "index_escollit": types.Schema(type=types.Type.INTEGER),
        "motiu": types.Schema(type=types.Type.STRING),
        "imatges_rebutjades_firma_o_dades": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER)),
    },
    required=["index_escollit", "motiu", "imatges_rebutjades_firma_o_dades"],
)

PATRO_YOUTUBE_ID = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?"
    r"(?:(?:youtube|youtube-nocookie)\.com/(?:watch\?(?:[^\"'\s<>]*&)?v=|embed/|shorts/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)

DOMINIS_TRACKING_VIDEO = ("list-manage.com", "mailchi.mp", "acblnk.com", "hubspot", "mailjet", "sendgrid", "brevo", "sendinblue", "mj.am")
PARAULES_LINK_VIDEO_TRACKING = ("youtube", "video", "vídeo", "videoclip", "trailer", "tràiler", "teaser", "clip", "mira el", "ver el", "veure el", "ver vídeo", "veure vídeo")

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
    "aepd.es", "boe.es", "w3.org", "schemas.microsoft.com", "eadministracio.cat",
    "salseoapp.com", "uepmallorca.app", *DOMINIS_DESCARREGA_FOTOS,
)

DOMINIS_CORREU_GENERIC = (
    "gmail.com", "googlemail.com", "hotmail.com", "hotmail.es", "outlook.com",
    "outlook.es", "live.com", "msn.com", "yahoo.com", "yahoo.es", "icloud.com",
    "me.com", "mac.com", "telefonica.net", "ono.com", "orange.es", "vodafone.es",
    "movistar.es", "proton.me", "protonmail.com", "gmx.es", "gmx.com", "aol.com", "zoho.com",
)

PARAULES_ENLLAC_IGNORAR = (
    "unsubscribe", "baixa", "baja", "privacidad", "privacitat", "privadesa", "privacy",
    "cookies", "aviso-legal", "avis-legal", "legal", "gestionar-suscripcion",
    "proteccion-datos", "proteccio-dades", "webversion", "view-email",
    "ver-online", "browser", "mirror", "preferencias", "suscripcion",
    "seu-electronica", "sede-electronica", "/newform/", "/profile/", "wp-admin/admin-ajax.php",
)

RUTES_INDEX_GENERIQUES = {
    "noticies", "noticias", "actualitat", "actualidad", "agenda", "cultura",
    "espectacles", "programacio", "programacion", "calendari", "calendario",
    "esdeveniments", "eventos", "sala-de-premsa", "sala-de-prensa", "premsa", "prensa",
}

TEXTOS_ENLLAC_IGNORAR = (
    "haz clic aquí", "clic aquí", "fes clic aquí", "ver en el navegador",
    "veure al navegador", "versión web", "versió web", "darse de baja",
    "donar-se de baixa", "política de privacidad", "política de privadesa", "aviso legal",
)

TEXTOS_ENLLAC_PRIORITARIS = (
    "ver libro", "veure llibre", "ver selección", "veure selecció",
    "más información", "més informació", "aquí", "nota de prensa", "nota de premsa",
    "material gràfic", "material gráfico", "llegir", "leer", "web",
    "pàgina web", "sitio web", "entrades", "entradas", "notícia", "noticia",
)

RUTES_NOTA_PROFUNDA = ("/content/", "assetentryid", "/noticia", "/noticies", "/actualitat", "/nota-premsa", "/cultura/", "/node/", "/w/")

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "favicon", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer",
    "footer", "header", "capcalera", "cabecera", "pie-de-pagina", "peu-de-pagina",
    "escudo", "escut", "banner", "franja", "separador", "divider", "bullet",
    "fletxa", "flecha", "arrow", "marca-consell", "marca_consell", "cunya", "cunyalila",
    "placeholder", "default", "avatar", "spinner", "loading", "qr",
    "viewstripo.email", "stripo.email", "hero-poster", "home_feature",
    "wetransfer.com", "gofile.me", "gofile.io", "ajuntament-de-palma", "ajuntament_palma",
    "cta-cercador", "cercador-noticies", "sala_plens", "monkey_rewards", "intuit-mc-rewards",
)

PATRO_FIRMA_NOM_ARXIU = re.compile(
    r"(?:outlook[-_]|vcard|mail[-_]sig|email[-_]sig|pie[-_]de[-_]pagina|peu[-_]de[-_]pagina|footer|"
    r"tarjeta[-_\s]*visita|targeta[-_\s]*visita|business[-_\s]*card|contact[-_\s]*card)",
    re.IGNORECASE,
)
PATRO_FIRMA_PARAULA = re.compile(r"(?:^|[_\-\s/])(?:mi[_\-\s]?)?(?:firma|signatura|signature)(?:$|[_\-\s/.])", re.IGNORECASE)
PATRO_EXCEPCIO_FIRMA_CULTURAL = re.compile(
    r"(?:llibre|libro|ejemplar|exemplar|autor|autores|disc|disco|contract|acord|conveni|manifest|pacte|protocol|acta|premi|medalla|homenatge)",
    re.IGNORECASE,
)
PATRO_BLOC_FIRMA_HTML = re.compile(
    r"(?:^|[\s_-])(?:signature|signatura|firma|gmail_signature|outlook[-_]?sig(?:nature)?|moz-signature|apple-mail-sig|mail[-_]?sig)(?:$|[\s_-])",
    re.IGNORECASE,
)
PATRO_TEXT_DESCARREGA_FOTOS = re.compile(
    r"\b(?:descarg(?:a|ar)\s+(?:de\s+)?im[aá]genes|desc[aà]rreg(?:a|ar)\s+(?:d'|de\s+)?imatges|"
    r"descarg(?:a|ar)\s+fotos|descarreg(?:a|ar)\s+fotos|material\s+gr[aàá]fic[o]?|"
    r"fotos?\s+(?:en\s+)?alta|im[aá]genes?\s+(?:en\s+)?alta|imatges?\s+(?:en\s+)?alta|"
    r"galer[ií]a\s+de\s+fotos|carpeta\s+de\s+(?:fotos|im[aá]genes|imatges))\b",
    re.IGNORECASE,
)
PATRO_COMIAT_FIRMA = re.compile(
    r"\b(?:cordialment|atentament|salutacions(?:\s+cordials)?|una\s+abra[cç]ada|"
    r"un\s+saludo|saludos(?:\s+cordiales)?|atentamente|recibe\s+un\s+cordial|un\s+abrazo|"
    r"best\s+regards|kind\s+regards|warm\s+regards|sincerely)\b",
    re.IGNORECASE,
)
PATRO_AVIS_LEGAL_CORREU = re.compile(
    r"\b(?:confidencial(?:itat|idad)?|rgpd|lopd|protecci[oó]n?\s+de\s+d(?:at|ad)es|"
    r"exclusivament(?:e)?\s+a(?:l\s+seu|\s+su)\s+destinatari|av[ií]s\s+legal|aviso\s+legal)\b",
    re.IGNORECASE,
)
PATRO_DRUPAL_STYLE_IMG = re.compile(r"^(https?://[^/]+/sites/[^/]+/files/)styles/[^/]+/public/([^?#]+)", re.IGNORECASE)
PATRO_ADAPTIVE_MEDIA_ID = re.compile(r"/o/adaptive-media/image/(\d+)/([^/]+)/", re.IGNORECASE)
PATRO_ASSUMPTE_CORRECCIO = re.compile(
    r"\b(?:corregit|corregida|corregido|rectificaci[oó]n?|fe\s+de\s+erratas?|errat(?:a|es|as)|esmena|"
    r"nou\s+cartell|cartell\s+nou|nuevo\s+cartel|actualitzat|actualitzada|actualizado|actualizada)\b",
    re.IGNORECASE,
)

STOPWORDS_TITOL_DUPLICAT = {
    "amb", "per", "dels", "les", "del", "una", "uns", "unes", "que", "mes",
    "sobre", "entre", "des", "com", "los", "las", "con", "por", "para",
    "palma", "mallorca", "concert", "teatre", "exposicio", "auditorium",
    "principal", "trui", "caixaforum", "cultura", "cultural", "presenta",
    "nou", "nova", "nous", "noves", "llibre", "obra", "novetat", "estrena",
}
STOPWORDS_SLUG_WEB = {
    "amb", "per", "dels", "les", "del", "una", "uns", "unes", "que", "mes",
    "sobre", "entre", "des", "com", "nota", "premsa", "mallorca", "palma",
    "consell", "ajuntament", "govern", "illes", "balears",
}

EXTENSIONS_IMATGE = (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff")
EXTENSIONS_NO_IMATGE = (
    ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".csv",
    ".xls", ".xlsx", ".ppt", ".pptx", ".zip", ".rar", ".7z",
    ".mp3", ".wav", ".mp4", ".mov", ".avi", ".webm",
)
PARAMETRES_RASTREIG = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "mc_cid", "mc_eid", "fbclid", "gclid", "_hsenc", "_hsmi"}

PATRONS_EMBARGAMENT_PREMSA = (
    re.compile(r"\b(?:not[ií]cia|nota(?:\s+de\s+pre(?:msa|nsa))?|informaci[oó]n?|comunicat|comunicado|contingut|contenido|material)\s+embargad[ao]s?\b", re.IGNORECASE),
    re.compile(r"\bembargad[ao]s?\s+(?:fins|hasta|until)\b", re.IGNORECASE),
    re.compile(r"\b(?:sota|bajo|under)\s+embarg(?:ament|o)?\b", re.IGNORECASE),
    re.compile(r"\bembargo\s+(?:de\s+pre(?:msa|nsa)|informativo|informatiu|editorial)\b", re.IGNORECASE),
    re.compile(r"\b(?:prohibit|prohibida|no)\s+(?:la\s+seva\s+)?(?:publicaci[oó]n?|difusi[oó]n?|publicar|difondre|difundir)\s+(?:fins|hasta|abans|antes)\b", re.IGNORECASE),
    re.compile(r"^\s*(?:\[?\s*embargad[ao]\s*\]?)\s*[:\-!]", re.IGNORECASE | re.MULTILINE),
)
PATRONS_FARCIMENT_INSTITUCIONAL = (
    re.compile(r"^(?:tota\s+la\s+informaci[oó]|tots\s+els\s+detalls|el\s+programa\s+complet)\s+(?:institucional|completa|detallada|addicional|del\s+cicle|de\s+l'esdeveniment)?\s*(?:es\s+troba|est[aà]|es\s+pot|es\s+poden)\s+(?:accessible|disponible|consultar|trobar)\b", re.IGNORECASE),
    re.compile(r"^(?:per\s+a\s+m[eé]s\s+informaci[oó]|m[eé]s\s+informaci[oó])\s*(?:,?\s*(?:podeu|es\s+pot)\s+(?:consultar|visitar|accedir)|a\s+(?:la\s+p[aà]gina|el\s+web|el\s+portal)|al\s+web)\b", re.IGNORECASE),
    re.compile(r"^(?:la\s+informaci[oó]\s+institucional|la\s+nota\s+completa)\s+(?:es\s+troba|est[aà])\s+(?:accessible|disponible)\b", re.IGNORECASE),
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
    "Calibri", "Word.Document", "HYPERLINK", "MERGEFORMAT", "PAGEREF", "bjbj",
)


# --- UTILITATS GENERALS I XARXA ---
def _ips_host(host, port=None):
    try:
        return {item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM) if item and item[4]}
    except Exception:
        return set()


def _mateixa_ip_que_wp(host_imap):
    ips_wp, ips_imap = _ips_host("uepmallorca.app", 443), _ips_host(host_imap, 993)
    return bool(ips_wp and ips_imap and (ips_wp & ips_imap))


def _extreure_bytes_fetch(fetch_data):
    for item in (fetch_data or []):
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
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c)).strip()


def netejar_etiqueta_spam(text):
    if not text:
        return ""
    net = re.sub(r"[\[\(]\s*\*?\s*spam\s*\*?\s*[\]\)]", " ", text, flags=re.IGNORECASE)
    net = re.sub(r"(?im)^\s*\*?\s*spam\s*\*?\s*[:\-–—|]+\s*", "", net)
    net = re.sub(r"\s*\*?\s*\bspam\b\s*\*?\s*[:\-–—|]*\s*", " ", net, flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", net).strip(" -–—|:")


def normalitzar_toponim_palma(text):
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", netejar_etiqueta_spam(text), flags=re.IGNORECASE) if text else text


def es_assumpte_correccio(assumpte):
    return bool(PATRO_ASSUMPTE_CORRECCIO.search(assumpte or ""))


def _normalitzar_text_duplicat(text):
    net = _normalitzar_sense_accents(re.sub(r"https?://\S+", " ", netejar_etiqueta_spam(text or "")))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", net)).strip()


def calcular_huella_contingut(*blocs_text):
    norm = _normalitzar_text_duplicat("\n".join(b for b in blocs_text if b and str(b).strip()))
    if len(norm) < MIN_CHARS_HUELLA_DUPLICAT:
        return "", ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest(), norm


def _es_text_quasi_duplicat(text_norm, textos_vistos_tanda, llindar=LLINDAR_SIMILITUD_TEXT_TANDA):
    if not text_norm or not textos_vistos_tanda:
        return False
    mostra_nova = text_norm[:2500]
    len_nova = len(mostra_nova)
    for prev in textos_vistos_tanda:
        mostra_prev = prev[:2500]
        if not mostra_prev or min(len_nova, len(mostra_prev)) / float(max(len_nova, len(mostra_prev))) < (llindar - 0.08):
            continue
        if SequenceMatcher(None, mostra_nova, mostra_prev).ratio() >= llindar:
            return True
    return False


def _titol_duplicat_en_wp(titol_nou, entrades_wp, dies_marge=DIES_ENRERE_CORREUS, llindar=LLINDAR_SIMILITUD_TITOL_WP, nomes_exacte=False):
    nou_norm = _normalitzar_text_duplicat(titol_nou)
    if len(nou_norm) < 15:
        return False, ""
    tokens_nous = {w for w in nou_norm.split() if len(w) >= 3 and w not in STOPWORDS_TITOL_DUPLICAT}
    data_limit = (datetime.now() - timedelta(days=dies_marge)).date()

    for ent in (entrades_wp or []):
        m_data = re.match(r"^\[(\d{4}-\d{2}-\d{2})\]\s*(.*)$", ent.strip())
        if m_data:
            try:
                if datetime.strptime(m_data.group(1), "%Y-%m-%d").date() < data_limit:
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
        if SequenceMatcher(None, nou_norm, ent_norm).ratio() >= llindar:
            tokens_ent = {w for w in ent_norm.split() if len(w) >= 3 and w not in STOPWORDS_TITOL_DUPLICAT}
            if tokens_nous and tokens_ent and (len(tokens_nous & tokens_ent) / float(len(tokens_nous | tokens_ent))) >= 0.65:
                return True, titol_ent_brut
    return False, ""


def _deduplicar_imatges_hash(imatges, limit=None):
    uniques, vistos = [], set()
    for im in (imatges or []):
        if im and im["hash"] not in vistos:
            vistos.add(im["hash"])
            uniques.append(im)
            if limit and len(uniques) >= limit:
                break
    return uniques


def _es_nom_arxiu_firma(nom_referencia=""):
    low = unquote(nom_referencia or "").lower()
    if not low:
        return False
    return bool(PATRO_FIRMA_NOM_ARXIU.search(low) or (PATRO_FIRMA_PARAULA.search(low) and not PATRO_EXCEPCIO_FIRMA_CULTURAL.search(low)))


def _es_imatge_descartable(ref, forcar_editor=False):
    if _es_nom_arxiu_firma(ref):
        return True
    return (not forcar_editor) and any(p in unquote(ref or "").lower() for p in PARAULES_IMATGE_IGNORAR)


def es_correu_editor(*capcaleres):
    return any(any(ad in str(cap).lower() for ad in CORREUS_EDITOR) for cap in capcaleres if cap)


def es_remitent_cronista(remitent_capcalera):
    nom_r, adreca_r = parseaddr(remitent_capcalera or "")
    rem_norm = _normalitzar_sense_accents(f"{nom_r} {adreca_r}")
    ad_low = adreca_r.strip().lower()
    for autor in AUTORS_CRONIQUES:
        if autor.get("nomes_signatura_text", False):
            continue
        if ad_low and ad_low in [e.strip().lower() for e in autor.get("emails", [])]:
            return True
        if any(al and al in rem_norm for al in (_normalitzar_sense_accents(a) for a in ([autor["nom_canon"]] + autor.get("alies", [])))):
            return True
    return False


def _es_url_index_generic(url):
    try:
        parsed = urlparse(url)
        if parsed.query:
            return False
        segs = [s.lower() for s in parsed.path.split("/") if s]
        return (not segs) or (segs[-1] in RUTES_INDEX_GENERIQUES) or (len(segs) == 1 and segs[0] in ("ca", "es", "en"))
    except Exception:
        return False


def _desembolicar_url_newsletter(url):
    try:
        nltr = (parse_qs(urlparse(url).query).get("nltr") or [""])[0].strip()
        if nltr:
            decoded = base64.b64decode(nltr + "=" * (-len(nltr) % 4)).decode("utf-8", errors="ignore")
            m = re.search(r"(https?://[^;\s\"'<>]+)", decoded)
            if m and "wp-admin/admin-ajax.php" not in m.group(1).lower():
                return m.group(1).strip()
    except Exception:
        pass
    return url


def _parsejar_json_segur(text_resposta):
    txt = re.sub(r"\s*```$", "", re.sub(r"^```json\s*", "", (text_resposta or "").strip(), flags=re.IGNORECASE))
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def detectar_embargo_premsa(correu):
    text = "\n".join(correu.get(k) or "" for k in ("assumpte", "cos_text", "adjunts_text", "textos_web"))
    for patro in PATRONS_EMBARGAMENT_PREMSA:
        m = patro.search(text)
        if m:
            return m.group(0).strip()
    return ""


def comptar_paraules_html(html):
    return len(re.findall(r"\b\w+\b", BeautifulSoup(html, "html.parser").get_text(" ", strip=True))) if html else 0


def netejar_url_tracking(url):
    if not url:
        return ""
    try:
        p = urlparse(url.strip())
        q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() not in PARAMETRES_RASTREIG]
        return urlunparse((p.scheme, p.netloc, p.path, p.params, urlencode(q), p.fragment))
    except Exception:
        return url.strip()


def extreure_web_del_remitent(remitent_capcalera):
    _, adreca = parseaddr(remitent_capcalera or "")
    if "@" not in adreca:
        return ""
    dom = adreca.split("@", 1)[1].strip().lower()
    if not dom or dom in DOMINIS_CORREU_GENERIC or dom in DOMINIS_INTERNS_IGNORAR:
        return ""
    if any(dom.endswith(f".{x}") for x in (*DOMINIS_CORREU_GENERIC, *DOMINIS_INTERNS_IGNORAR)):
        return ""
    return f"https://{dom}" if dom.startswith("www.") else f"https://www.{dom}"


def generar_amb_fallback(models, contents, config):
    ultim_error = None
    for model_name in models:
        try:
            return client.models.generate_content(model=model_name, contents=contents, config=config), model_name
        except Exception as e:
            err_str = str(e)
            if ("thinking" in err_str.lower() or "400" in err_str or "INVALID_ARGUMENT" in err_str) and getattr(config, "thinking_config", None) is not None:
                try:
                    cfg2 = config.model_copy(update={"thinking_config": None})
                    return client.models.generate_content(model=model_name, contents=contents, config=cfg2), model_name
                except Exception as e2:
                    err_str, e = str(e2), e2
            if any(cod in err_str for cod in ("400", "INVALID_ARGUMENT", "404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                print(f"  Avís: model {model_name} ha fallat ({err_str[:120]}), provant següent...")
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


def _peticio_http_externa(url, extra_headers=None, timeout=22):
    headers = {**BROWSER_HEADERS, **(extra_headers or {})}
    try:
        return requests.get(url, headers=headers, timeout=timeout, allow_redirects=True, verify=True)
    except requests.exceptions.SSLError:
        print(f"  Avís certificat SSL a {url[:75]}, reintentant sense verificació...")
        return requests.get(url, headers=headers, timeout=timeout, allow_redirects=True, verify=False)


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=(10, 40)):
    headers = {"User-Agent": BROWSER_HEADERS["User-Agent"]}
    ultim_error = None
    for endpoint in (f"{WP_BASE_URL}{ruta}", f"{WP_ALT_BASE_URL}{ruta}"):
        timeouts_conn = 0
        for intent in range(3):
            try:
                files_actual = {"file": (files[0], io.BytesIO(files[1]), files[2])} if files else None
                r = requests.request(
                    method=metode, url=endpoint, headers=headers, params=params,
                    json=json_data, files=files_actual, data=data_form, auth=WP_AUTH, timeout=timeout,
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
            break
    if ultim_error:
        raise ultim_error
    return None


def connectar_imap_segur(wp_timeout_conn=False):
    mateixa_ip = wp_timeout_conn and _mateixa_ip_que_wp(IMAP_HOST)
    max_intents, timeout_sock = (1, 10) if mateixa_ip else (2, 15)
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
                nom = (m.group(1) if m else linia.split()[-1]).strip('"')
                if any(k in nom.lower() for k in ("spam", "junk", "no deseado", "correu brossa")) and nom not in carpetes:
                    carpetes.append(nom)
    except Exception:
        pass
    return carpetes


def _seleccionar_carpeta_imap(mail, carpeta_neta):
    for nom_arg in (f'"{carpeta_neta}"', carpeta_neta):
        try:
            if mail.select(nom_arg, readonly=True)[0] == "OK":
                return True
        except Exception:
            continue
    return False


def decodificar_capcalera(valor):
    if not valor:
        return ""
    if isinstance(valor, bytes):
        return valor.decode("utf-8", errors="replace").strip()
    try:
        parts = decode_header(str(valor))
    except Exception:
        return str(valor).strip()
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
                return dades if isinstance(dades, list) else (dades.get("ids", []) if isinstance(dades, dict) else [])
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
                        entrades.append(f"{f'[{data_pub}] ' if data_pub else ''}{t} — {exc[:200]}")
    except requests.exceptions.ConnectTimeout as e:
        _ESTAT_WP["connect_timeout"] = True
        print(f"Avís obtenint entrades recents de WP (tall ràpid per ConnectTimeout): {e}")
    except Exception as e:
        print(f"Avís obtenint entrades recents de WP (continuant igualment): {e}")
    return entrades


def obtenir_id_usuari_wp(autor_cfg):
    if autor_cfg.get("wp_user_id"):
        return int(autor_cfg["wp_user_id"])
    noms_norm = {_normalitzar_sense_accents(n) for n in ([autor_cfg["nom_canon"]] + autor_cfg.get("alies", [])) if n}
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
        candidats = [u.get("name", ""), u.get("slug", "").replace("-", " "), u.get("username", ""), f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()]
        for c in candidats:
            c_norm = _normalitzar_sense_accents(c)
            if c_norm and (c_norm in noms_norm or any(al in c_norm for al in noms_norm)):
                return int(u.get("id"))
    return None


def detectar_autor_cronica(correu):
    nom_r, adreca_r = parseaddr(correu.get("remitent") or "")
    rem_norm = _normalitzar_sense_accents(f"{nom_r} {adreca_r}")
    ad_low = adreca_r.strip().lower()
    assumpte_norm = _normalitzar_sense_accents(netejar_etiqueta_spam(correu.get("assumpte") or ""))
    text_norm = _normalitzar_sense_accents(netejar_etiqueta_spam(f"{correu.get('cos_text', '')}\n{correu.get('adjunts_raw', '')}".strip()))

    for autor in AUTORS_CRONIQUES:
        alies_norm = [_normalitzar_sense_accents(a) for a in ([autor["nom_canon"]] + autor.get("alies", []))]
        if not autor.get("nomes_signatura_text", False):
            if ad_low and ad_low in [e.strip().lower() for e in autor.get("emails", [])]:
                return autor
            if any(al and al in rem_norm for al in alies_norm):
                return autor
        for al in alies_norm:
            if al and re.search(rf"(?:^|\b(?:per|por|de|cr[oò]nica\s+de|cr[ií]tica\s+de|text\s+de|firma:)\s+|\n\s*){re.escape(al)}(?:\s*$|\s*[.,;:\-\n])", f"{assumpte_norm}\n{text_norm}", flags=re.MULTILINE):
                return autor
    return None


def _obtenir_text_original_cronica(correu):
    cos = netejar_etiqueta_spam((correu.get("cos_text") or "").strip())
    adj = netejar_etiqueta_spam((correu.get("adjunts_raw") or "").strip())
    if adj and (len(cos) < 260 or (cos and len(adj) > len(cos) * 2)):
        return adj
    return cos or adj


def _convertir_cronica_a_html_integre(text_original, titol_entrada=""):
    paragrafs = []
    titol_norm = _normalitzar_sense_accents(netejar_etiqueta_spam(titol_entrada))
    for idx, linia in enumerate(netejar_etiqueta_spam(l.strip()) for l in text_original.splitlines()):
        if not linia:
            continue
        if linia == "--":
            break
        if linia.lower().startswith(("enviado desde mi ", "enviat des del meu ", "sent from my ", "obteniu outlook", "descarga outlook")):
            continue
        if idx == 0 and titol_norm and _normalitzar_sense_accents(linia) == titol_norm:
            continue
        paragrafs.append(f"<p>{html_lib.escape(linia)}</p>")
    return "\n".join(paragrafs)


# --- YOUTUBE ---
def _resoldre_url_youtube_tracking(href):
    try:
        r = requests.head(href, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, allow_redirects=True, timeout=6)
        m = PATRO_YOUTUBE_ID.search(r.url or "")
        if m:
            return m.group(1)
        if r.status_code in (400, 403, 405, 501):
            with requests.get(href, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, allow_redirects=True, stream=True, timeout=6) as r_get:
                m2 = PATRO_YOUTUBE_ID.search(r_get.url or "")
                if m2:
                    return m2.group(1)
    except Exception:
        pass
    return ""


def extreure_videos_youtube(cos_html, cos_text, max_candidats=3):
    ids, soup_vid, html_net = [], None, ""
    if cos_html:
        soup_vid = BeautifulSoup(cos_html, "html.parser")
        for tag_s in soup_vid(["script", "style", "head", "title"]):
            tag_s.decompose()
        html_net = html_lib.unescape(str(soup_vid))

    for vid in PATRO_YOUTUBE_ID.findall(f"{html_net}\n{cos_text or ''}"):
        if vid not in ids:
            ids.append(vid)

    if soup_vid and len(ids) < max_candidats:
        intents, vistos = 0, set()
        for a in soup_vid.find_all("a", href=True):
            if intents >= 4 or len(ids) >= max_candidats:
                break
            href = a["href"].strip()
            low_href = href.lower()
            if href in vistos or not href.startswith(("http://", "https://")) or not any(d in low_href for d in DOMINIS_TRACKING_VIDEO) or any(b in low_href for b in PARAULES_ENLLAC_IGNORAR):
                continue
            pista = " ".join(filter(None, [a.get_text(" ", strip=True), a.get("title") or "", a.get("aria-label") or "", " ".join(img.get("alt") or "" for img in a.find_all("img"))])).lower()
            if any(b in pista for b in ("unsubscribe", "baixa", "baja", "privac", "aviso legal", "avis legal")) or not any(k in pista for k in PARAULES_LINK_VIDEO_TRACKING):
                continue
            vistos.add(href)
            intents += 1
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
            r = requests.get("https://www.youtube.com/oembed", params={"url": url_watch, "format": "json"}, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, timeout=10)
            if r.status_code == 200:
                d = r.json()
                titol_v = (d.get("title") or "").strip()
                print(f"  [YOUTUBE] Detectat i validat: {url_watch} | '{titol_v[:70]}'")
                videos.append({"id": vid, "url": url_watch, "titol": titol_v, "thumb": (d.get("thumbnail_url") or "").strip()})
            else:
                print(f"  [YOUTUBE] Vídeo {vid} no disponible o sense inserció permesa (HTTP {r.status_code}).")
        except Exception as e:
            print(f"  [YOUTUBE] Avís consultant oEmbed de {vid}: {e}")
    return videos


def inserir_videos_youtube_html(html_final, videos_youtube):
    if not videos_youtube:
        return html_final
    blocs_nous = [
        f"<p>{v['url'].strip()}</p>"
        for v in videos_youtube[:MAX_VIDEOS_YOUTUBE]
        if (v.get("id") or "").strip() and (v.get("url") or "").strip()
        and not re.search(rf"(?:youtube(?:-nocookie)?\.com|youtu\.be)[^\s<>\"']*{re.escape(v['id'].strip())}", html_final, re.IGNORECASE)
    ]
    if not blocs_nous:
        return html_final
    bloc = "\n\n".join(blocs_nous)
    m_dp = re.search(r"<h2[^>]*>\s*Dades\s+pr[aà]ctiques\s*</h2>", html_final, flags=re.IGNORECASE)
    if m_dp:
        return f"{html_final[:m_dp.start()].rstrip()}\n\n{bloc}\n\n{html_final[m_dp.start():].lstrip()}"
    return f"{html_final.rstrip()}\n\n{bloc}"


def obtenir_miniatura_youtube(videos_youtube):
    for v in (videos_youtube or []):
        vid = (v.get("id") or "").strip()
        if not vid:
            continue
        for u in ([f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg"] + ([v["thumb"]] if v.get("thumb") else [])):
            try:
                r = _peticio_http_externa(u, timeout=12)
                if r.status_code == 200:
                    im = validar_imatge(r.content, f"video-{vid}.jpg", mode_lectura=False)
                    if im:
                        print(f"  [IMG YOUTUBE] Miniatura de suport obtinguda per a {vid} ({im['ample']}x{im['alt']} px)")
                        return im
            except Exception:
                continue
    return None


# --- IMATGES, FIRMES I DRIVE ---
def _analitzar_context_imatges_html(cos_html):
    cids_firma, urls_firma = set(), set()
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
            urls_firma.update((src, html_lib.unescape(src)))

    for elem in soup.find_all(True):
        ident = " ".join(filter(None, [elem.get("id") or "", " ".join(elem.get("class") or []), elem.get("data-smartmail") or ""]))
        if ident and PATRO_BLOC_FIRMA_HTML.search(ident):
            for img in elem.find_all("img"):
                _registrar_img(img)

    nodes_comiat = [s for s in soup.find_all(string=PATRO_COMIAT_FIRMA) if s.parent and s.parent.name not in ("script", "style", "head", "title")]
    for node_c in reversed(nodes_comiat):
        bloc_text = node_c.parent.get_text(" ", strip=True) if node_c.parent else str(node_c).strip()
        if len(bloc_text) > 120:
            continue
        text_despres = " ".join(t.strip() for t in node_c.find_all_next(string=True) if t.parent and t.parent.name not in ("script", "style") and t.strip())
        if len(text_despres) <= 600 or (len(text_despres) <= 2500 and PATRO_AVIS_LEGAL_CORREU.search(text_despres)):
            for img in node_c.find_all_next("img"):
                _registrar_img(img)
            break
    return cids_firma, urls_firma


def extreure_enllacos_fotos_correu(html_body, text_body=""):
    enllacos, vistes = [], set()
    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href.startswith(("http://", "https://")) or href in vistes:
                continue
            low_href = href.lower()
            prev_txt = ""
            if a.previous_sibling is not None:
                prev_txt = a.previous_sibling[-120:] if isinstance(a.previous_sibling, str) else a.previous_sibling.get_text(" ", strip=True)[-120:]
            parent_txt = a.parent.get_text(" ", strip=True) if (a.parent and a.parent.name not in ("body", "html", "table", "tbody")) else ""
            parent_txt = parent_txt if len(parent_txt) <= 300 else ""
            te_avis = bool(PATRO_TEXT_DESCARREGA_FOTOS.search(f"{a.get_text(' ', strip=True)} {prev_txt} {parent_txt}"))
            if any(d in low_href for d in DOMINIS_DESCARREGA_FOTOS) or te_avis:
                vistes.add(href)
                enllacos.append((href, te_avis))
    if text_body:
        for m in re.finditer(r"https?://[^\s<>\"'\)\]]+", text_body):
            u = m.group(0).rstrip(".,;:)")
            if u in vistes:
                continue
            te_avis = bool(PATRO_TEXT_DESCARREGA_FOTOS.search(text_body[max(0, m.start() - 120):m.start()]))
            if any(d in u.lower() for d in DOMINIS_DESCARREGA_FOTOS) or te_avis:
                vistes.add(u)
                enllacos.append((u, te_avis))
    return enllacos


def _descarregar_fitxer_drive(file_id, nom_fitxer="drive-foto.jpg", max_bytes=15 * 1024 * 1024):
    try:
        with requests.get(f"https://drive.google.com/uc?export=download&id={file_id}", headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, allow_redirects=True, stream=True, timeout=15) as r:
            if r.status_code != 200 or "text/html" in (r.headers.get("Content-Type") or "").lower():
                return None
            if int(r.headers.get("Content-Length") or 0) > max_bytes:
                return None
            buf = io.BytesIO()
            for chunk in r.iter_content(chunk_size=65536):
                buf.write(chunk)
                if buf.tell() > max_bytes:
                    return None
        return validar_imatge(buf.getvalue(), nom_fitxer, mode_lectura=False)
    except Exception:
        return None


def _descarregar_imatges_fotos_externes(enllacos_fotos, max_imgs=4):
    imatges, urls_gestionades, vistos_hash, resolucions = [], set(), set(), 0
    for url_orig, te_avis in (enllacos_fotos or []):
        if len(imatges) >= max_imgs:
            break
        url_actual, low, ctype_resolt = url_orig, url_orig.lower(), ""
        if te_avis and resolucions < 2 and not any(d in low for d in DOMINIS_DESCARREGA_FOTOS) and not low.split("?")[0].endswith(EXTENSIONS_IMATGE):
            resolucions += 1
            try:
                with requests.get(url_orig, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, allow_redirects=True, stream=True, timeout=8) as r:
                    url_actual, ctype_resolt = (r.url or url_orig).strip(), (r.headers.get("Content-Type") or "").lower()
                    low = url_actual.lower()
            except Exception:
                pass

        if ctype_resolt.startswith("image/") or low.split("?")[0].endswith(EXTENSIONS_IMATGE):
            urls_gestionades.add(url_orig)
            im = _descarregar_imatge_url(url_actual, mode_lectura=False)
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
            try:
                r = requests.get(f"https://drive.google.com/embeddedfolderview?id={m_folder.group(1)}#list", headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, timeout=15)
                if r.status_code != 200:
                    print(f"  [IMG DRIVE] Carpeta no accessible públicament (HTTP {r.status_code}): {url_actual[:120]}")
                    continue
                descarregades = 0
                for entry in BeautifulSoup(r.text, "html.parser").select(".flip-entry"):
                    if len(imatges) >= max_imgs:
                        break
                    eid = (entry.get("id") or "").replace("entry-", "").strip()
                    title_el = entry.select_one(".flip-entry-title")
                    nom_f = (title_el.get_text(" ", strip=True) if title_el else "drive-foto.jpg").strip()
                    if not eid or nom_f.lower().endswith(EXTENSIONS_NO_IMATGE) or _es_nom_arxiu_firma(nom_f):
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
        elif m_file or len(qs_id) >= 15:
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
    fons = img_rgb.resize((int(w * escala_fons), int(h * escala_fons)), Image.Resampling.LANCZOS)
    left, top = max((fons.width - ample_obj) // 2, 0), max((fons.height - alt_obj) // 2, 0)
    fons = ImageEnhance.Brightness(fons.crop((left, top, left + ample_obj, top + alt_obj)).filter(ImageFilter.GaussianBlur(radius=28))).enhance(0.76)

    escala_davant = min((alt_obj - 72) / float(h), (ample_obj - 80) / float(w))
    davant = img_rgb.resize((int(w * escala_davant), int(h * escala_davant)), Image.Resampling.LANCZOS)
    fons.paste(davant, ((ample_obj - davant.width) // 2, (alt_obj - davant.height) // 2))
    return fons


def validar_imatge(dades_bytes, nom_referencia="", mode_lectura=False, es_inline_email=False, forcar_editor=False):
    mida_min = 2 * 1024 if (mode_lectura or forcar_editor) else 7 * 1024
    if not dades_bytes or len(dades_bytes) < mida_min or _es_imatge_descartable(nom_referencia, forcar_editor=forcar_editor):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        w, h = img.size
        min_w, min_h = (150, 120) if (mode_lectura or forcar_editor) else (240, 180)
        if w < min_w or h < min_h:
            return None
        ratio = w / float(h)
        max_r, min_r = (4.5, 0.15) if (mode_lectura or forcar_editor) else ((2.1, 0.35) if es_inline_email else (2.6, 0.28))
        if ratio > max_r or ratio < min_r:
            return None

        thumb_colors = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR).getcolors(maxcolors=256)
        min_colors = 3 if (mode_lectura or forcar_editor) else (45 if es_inline_email else 12)
        if thumb_colors is not None and len(thumb_colors) < min_colors:
            return None

        if img.mode in ("RGBA", "LA", "P"):
            img_rgb = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            img_rgb.paste(rgba, mask=rgba.split()[3])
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

        buf = io.BytesIO()
        img_final.save(buf, format="JPEG", quality=90 if mode_lectura else 88, optimize=True)
        dades_finals = buf.getvalue()
        return {
            "bytes": dades_finals, "ext": "jpg", "mime": "image/jpeg",
            "ample": img_final.size[0], "alt": img_final.size[1],
            "area_orig": w * h, "nativa_horitzontal": ratio >= 0.88,
            "hash": hashlib.md5(dades_finals).hexdigest(), "nom_ref": nom_referencia or "",
        }
    except Exception:
        return None


def _puntuar_imatge_per_context(img_dict, text_context=""):
    puntuacio = (22.0 if img_dict.get("nativa_horitzontal") else 0.0) + min(img_dict.get("area_orig", 0) / 50000.0, 26.0) - float(img_dict.get("prioritat_web", 1)) * 12.0
    ref_norm = _normalitzar_sense_accents(f"{unquote(img_dict.get('nom_ref', ''))} {img_dict.get('context_imatge', '')}")
    paraules = [w for w in re.findall(r"[a-zà-ÿ]{4,}", _normalitzar_sense_accents(text_context)) if w not in STOPWORDS_SLUG_WEB]
    return puntuacio + sum(1 for w in set(paraules[:25]) if w in ref_norm) * 6.0


def _miniaturitzar_per_visio(dades_bytes, max_costat=512):
    try:
        img = Image.open(io.BytesIO(dades_bytes)).convert("RGB")
        if img.width > max_costat or img.height > max_costat:
            img.thumbnail((max_costat, max_costat), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75, optimize=True)
        return buf.getvalue()
    except Exception:
        return dades_bytes


def _validar_lot_imatges_visio(lot, assumpte, text_referencia):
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
        desc = f"Imatge {idx} [origen={im.get('origen_web') or 'correu'}, p={im.get('prioritat_web', 1)}]: {unquote(im.get('nom_ref') or 'foto')[:140]}"
        if im.get("context_imatge"):
            desc += f" | peu/alt: {im['context_imatge'][:100]}"
        parts.extend((types.Part.from_text(text=desc), types.Part.from_bytes(data=_miniaturitzar_per_visio(im["bytes"]), mime_type="image/jpeg")))

    contents = [types.Content(role="user", parts=parts)]
    configs = (
        types.GenerateContentConfig(temperature=0.0, max_output_tokens=2048, thinking_config=types.ThinkingConfig(thinking_budget=256), response_mime_type="application/json", response_schema=SCHEMA_SELECCIO_IMATGE),
        types.GenerateContentConfig(temperature=0.0, max_output_tokens=2048, thinking_config=types.ThinkingConfig(thinking_budget=256)),
    )

    ultim_detall = "error desconegut"
    for model_name in MODELS_REDACCIO:
        for idx_cfg, cfg in enumerate(configs):
            resp, raw_text = None, ""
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
                cands = getattr(resp, "candidates", None) or []
                fr = str(getattr(cands[0], "finish_reason", "") or "") if cands else ""
                ultim_detall = f"{model_name}: {e} | finish_reason={fr or '-'} | text={raw_text[:100]!r}"
                if idx_cfg == 0:
                    continue
                print(f"  [IMG SEGURETAT] Fallada puntual en visió ({ultim_detall}), provant següent opció...")
                break
    return "error", ultim_detall


def _triar_millor_imatge_amb_gemini(candidates, assumpte, text_referencia):
    if not candidates:
        return []
    mostra = candidates[:6]
    estat, resultat = _validar_lot_imatges_visio(mostra, assumpte, text_referencia)
    if estat == "ok":
        return resultat
    if len(mostra) > 1:
        print(f"  [IMG SEGURETAT] Reintentant validació individual després d'error en lot ({resultat})...")
        for pos, im in enumerate(mostra[:4], start=1):
            estat_ind, res_ind = _validar_lot_imatges_visio([im], assumpte, text_referencia)
            if estat_ind == "ok" and res_ind:
                print(f"  [IMG SELECCIÓ IA] Aprovada en validació individual (candidata {pos}/{min(len(mostra), 4)}).")
                return res_ind
    print(f"  [IMG SEGURETAT] Error validant imatges amb visió ({resultat}). Es descarten per evitar filtrar firmes (fail-closed).")
    return []


# --- WEB, LIFERAY I LECTORS D'ADJUNTS ---
def _url_imatge_de_tag(tag, base_url=""):
    for attr in ("data-src", "data-lazy-src", "data-lazy", "data-original", "data-full-url", "data-image", "data-large", "data-splide-lazy", "data-flickity-lazyload", "data-zoom-image", "data-original-src", "data-background", "src"):
        val = (tag.get(attr) or "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val) if base_url else val
    for attr_set in ("data-lazy-srcset", "data-srcset", "srcset"):
        srcset = (tag.get(attr_set) or "").strip()
        parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()] if srcset else []
        if parts and not parts[-1].startswith("data:"):
            return urljoin(base_url, parts[-1]) if base_url else parts[-1]
    return ""


def _descarregar_imatge_url(url, referer="", mode_lectura=False, es_inline_email=False, forcar_editor=False):
    if not url or not url.startswith(("http://", "https://")):
        return None
    extra = {"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8", **({"Referer": referer} if referer else {})}
    m = PATRO_DRUPAL_STYLE_IMG.match(url)
    variants = [f"{m.group(1)}{m.group(2)}", url] if (m and f"{m.group(1)}{m.group(2)}" != url) else [url]
    for url_prova in variants:
        try:
            r = _peticio_http_externa(url_prova, extra_headers=extra, timeout=16)
            if r.status_code == 200:
                ctype = (r.headers.get("Content-Type") or "").lower()
                if ctype and not (ctype.startswith("image/") or "octet-stream" in ctype):
                    continue
                im = validar_imatge(r.content, url_prova, mode_lectura=mode_lectura, es_inline_email=es_inline_email, forcar_editor=forcar_editor)
                if im:
                    return im
        except Exception:
            continue
    return None


def extreure_text_pla_bytes(dades_bytes, charset_hint=None):
    encs = ([charset_hint] if charset_hint else []) + ["utf-8-sig", "utf-8", "cp1252", "iso-8859-15", "latin-1"]
    for enc in dict.fromkeys(encs):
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
        raw = raw.replace("\\par", "\n").replace("\\line", "\n").replace("\\tab", "\t").replace("\\~", " ").replace("\\-", "").replace("\\_", "-")
        raw = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m.group(1)).decode("cp1252", errors="replace"), raw)
        raw = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), raw)
        raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", raw).replace("{", "").replace("}", "")
        return "\n".join(l.strip() for l in raw.splitlines() if l.strip())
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

    def _extreure_blocs(patro, encoding, min_paraules):
        blocs = []
        for m in re.finditer(patro, dades_bytes):
            frag = m.group(0).decode(encoding, errors="ignore").strip()
            if len(re.findall(r"[A-Za-zÀ-ÿ]{3,}", frag)) >= min_paraules and " " in frag and not any(s in frag for s in SOROLL_OLE2_DOC):
                blocs.append(frag)
        return "\n".join(dict.fromkeys(blocs))

    t16 = _extreure_blocs(rb"(?:[\x20-\x7e\xa0-\xff]\x00|\r\x00|\n\x00|\t\x00){20,}", "utf-16-le", 5)
    t1252 = _extreure_blocs(rb"[\x20-\x7e\xa0-\xff\r\n\t]{30,}", "cp1252", 6)
    return (t1252 if len(t1252) >= len(t16) else t16), []


def extreure_pdf_i_imatges(dades_bytes):
    textos, imatges = [], []
    try:
        for page in PdfReader(io.BytesIO(dades_bytes)).pages[:15]:
            t = (page.extract_text() or "").strip()
            if t:
                textos.append(t)
            try:
                for img_file in getattr(page, "images", []):
                    im = validar_imatge(img_file.data, getattr(img_file, "name", ""))
                    if im:
                        imatges.append(im)
            except Exception:
                pass
    except Exception as e:
        print(f"Avís llegint PDF: {e}")
    return "\n\n".join(textos), imatges


def extreure_docx_i_imatges(dades_bytes):
    blocs, imatges = [], []
    try:
        doc = Document(io.BytesIO(dades_bytes))
        blocs.extend(p.text.strip() for p in doc.paragraphs if p.text.strip())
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
                    im = validar_imatge(zf.read(nom), nom)
                    if im:
                        imatges.append(im)
    except Exception as e:
        print(f"Avís extraient imatges DOCX: {e}")
    return "\n".join(blocs), imatges


def extreure_odt_i_imatges(dades_bytes):
    blocs, imatges = [], []
    try:
        with zipfile.ZipFile(io.BytesIO(dades_bytes)) as zf:
            if "content.xml" in zf.namelist():
                for elem in ET.fromstring(zf.read("content.xml")).iter():
                    if (elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag) in ("p", "h"):
                        t = "".join(elem.itertext()).strip()
                        if t:
                            blocs.append(t)
            for nom in zf.namelist():
                if nom.startswith("Pictures/") and not nom.endswith("/"):
                    im = validar_imatge(zf.read(nom), nom)
                    if im:
                        imatges.append(im)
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
                nom_base = os.path.basename(nom)
                if nom.endswith("/") or "__MACOSX" in nom or not nom_base or nom_base.startswith(".") or not nom_base.lower().endswith(EXTENSIONS_IMATGE):
                    continue
                im = validar_imatge(zf.read(nom), nom_base)
                if im:
                    imatges.append(im)
    except Exception as e:
        print(f"Avís extraient imatges ZIP: {e}")
    return imatges


def extreure_imatges_html(html_body, forcar_editor=False, urls_firma=None):
    imatges_portada, imatges_lectura = [], []
    if not html_body:
        return imatges_portada, imatges_lectura
    urls_firma_set = set(urls_firma or [])
    soup = BeautifulSoup(html_body, "html.parser")
    urls_candidates = []

    for img_tag in soup.find_all("img"):
        u = _url_imatge_de_tag(img_tag)
        if not u:
            continue
        ref = f"{u} {img_tag.get('alt', '')}"
        if u in urls_firma_set or html_lib.unescape(u) in urls_firma_set or _es_nom_arxiu_firma(ref):
            print(f"  [IMG FIRMA DESCARTADA] HTML: {u[:100]}")
            continue
        if not _es_imatge_descartable(ref, forcar_editor=forcar_editor):
            urls_candidates.append(u)

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        if href.lower().split("?")[0].endswith(EXTENSIONS_IMATGE):
            if _es_nom_arxiu_firma(href):
                print(f"  [IMG FIRMA DESCARTADA] LINK HTML: {href[:100]}")
            else:
                urls_candidates.append(href)

    for u in dict.fromkeys(urls_candidates):
        img_lec = _descarregar_imatge_url(u, mode_lectura=True, forcar_editor=forcar_editor)
        if img_lec:
            print(f"  [IMG HTML] Trobada: {u[:80]} ({img_lec['ample']}x{img_lec['alt']} px)")
            imatges_lectura.append(img_lec)
            img_por = _descarregar_imatge_url(u, mode_lectura=False, es_inline_email=not forcar_editor, forcar_editor=forcar_editor)
            if img_por:
                imatges_portada.append(img_por)
        if len(imatges_lectura) >= 4:
            break
    return imatges_portada, imatges_lectura


def extreure_enllacos_utils(html_body, text_body, enllacos_excloure=None):
    excloure = {u.strip() for u in (enllacos_excloure or [])}
    candidates = []
    if html_body:
        for a in BeautifulSoup(html_body, "html.parser").find_all("a", href=True):
            href = a["href"].strip()
            if href in excloure or not href.startswith(("http://", "https://")):
                continue
            anchor_txt = a.get_text(" ", strip=True).lower()
            if any(t in anchor_txt for t in TEXTOS_ENLLAC_IGNORAR):
                continue
            href_final = _desembolicar_url_newsletter(href)
            pista = f"{anchor_txt} {(a.parent.get_text(' ', strip=True).lower() if a.parent else '')[:120]}"
            prio = 0 if any(k in href_final.lower() for k in RUTES_NOTA_PROFUNDA) else (1 if any(t in pista for t in TEXTOS_ENLLAC_PRIORITARIS) else 2)
            candidates.append((prio, href_final))
    if text_body:
        for u in re.findall(r"https?://[^\s<>\"'\)\]]+", text_body):
            u_raw = u.rstrip(".,;:)")
            if u_raw in excloure:
                continue
            u_final = _desembolicar_url_newsletter(u_raw)
            candidates.append((0 if any(k in u_final.lower() for k in RUTES_NOTA_PROFUNDA) else 3, u_final))

    candidates.sort(key=lambda x: x[0])
    netes, vistes = [], set()
    for _, u in candidates:
        u_clean = netejar_url_tracking(u.rstrip(".,;:)"))
        low = u_clean.lower()
        if not u_clean or u_clean in vistes or any(d in low for d in DOMINIS_ENLLAC_IGNORAR) or any(p in low for p in PARAULES_ENLLAC_IGNORAR) or low.split("?")[0].endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js")):
            continue
        vistes.add(u_clean)
        netes.append(u_clean)
    return netes[:3]


def _extreure_info_liferay(url):
    p = urlparse(url)
    asset_id = (parse_qs(p.query).get("p_r_p_assetEntryId") or [""])[0].strip()
    if not asset_id.isdigit():
        asset_id = (p.fragment or "").strip() if (p.fragment or "").strip().isdigit() else ""
    m_inst = re.search(r"/asset_publisher/([A-Za-z0-9]+)/content/", p.path)
    m_grp = re.search(r"/content/[^/?#]+/(\d+)(?:/|$)", p.path)
    return (m_inst.group(1) if m_inst else ""), asset_id, (m_grp.group(1) if m_grp else "")


def _clau_enllac_liferay(href):
    p = urlparse(href)
    aid = (parse_qs(p.query).get("p_r_p_assetEntryId") or [""])[0].strip()
    if aid.isdigit():
        return f"asset:{aid}"
    m_c = re.search(r"/content/([^/?#]+)", p.path)
    return f"content:{_normalitzar_sense_accents(unquote(m_c.group(1)))}" if m_c else href.split("?")[0].rstrip("/")


def _tokens_slug_url(url):
    try:
        path = unquote(urlparse(url).path)
        m = re.search(r"/content/([^/?#]+)", path)
        raw_slug = m.group(1) if m else ([s for s in path.split("/") if s and not s.isdigit()][-1:] or [""])[0]
        return [w for w in re.findall(r"[a-z0-9]{4,}", _normalitzar_sense_accents(re.sub(r"[-_]+", " ", raw_slug))) if w not in STOPWORDS_SLUG_WEB]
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


def _localitzar_contenidor_article(soup, url):
    instance_id, asset_id, _ = _extreure_info_liferay(url)
    tokens_slug = _tokens_slug_url(url)

    arrel, en_portlet = soup, False
    if instance_id:
        portlet = soup.find(id=re.compile(rf"^(?:p_p_id_|portlet_).*INSTANCE_{re.escape(instance_id)}_?$"))
        if portlet and len(portlet.get_text(strip=True)) > 100:
            arrel, en_portlet = portlet, True
    portlet_ref = arrel if en_portlet else None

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

    if len(tokens_slug) >= 3:
        millor_titol, millor_score = None, 0
        for tag_t in arrel.find_all(["h1", "h2", "h3", "h4", "span", "div"]):
            if tag_t.name in ("div", "span") and not any(k in " ".join(tag_t.get("class") or []).lower() for k in ("title", "titol", "header", "heading")):
                continue
            txt_t = _normalitzar_sense_accents(tag_t.get_text(" ", strip=True))
            if not txt_t or len(txt_t) > 260:
                continue
            hits = sum(1 for tok in tokens_slug if tok in txt_t)
            if hits >= max(3, int(len(tokens_slug) * 0.55)) and hits > millor_score:
                millor_score, millor_titol = hits, tag_t
        if millor_titol:
            for cls_pat in (r"asset-full-content", r"journal-content-article", r"asset-content"):
                p_dir = millor_titol.find_parent(class_=re.compile(cls_pat))
                if p_dir and not _conte_multiples_noticies(p_dir):
                    return p_dir, True, f"slug_heading:{millor_titol.name} ({cls_pat}, portlet={en_portlet})", portlet_ref
            actual, millor_anc = millor_titol.parent, None
            for _ in range(6):
                if not actual or actual.name in ("body", "html", "main") or _conte_multiples_noticies(actual):
                    break
                te_text = len(actual.get_text(" ", strip=True)) >= 180
                if te_text and (actual.find("img") or re.search(r"background-image|/documents/|/o/adaptive-media/|/image/journal/", str(actual), re.I)):
                    return actual, True, f"slug_ancestor:{actual.name} (portlet={en_portlet})", portlet_ref
                if te_text and millor_anc is None:
                    millor_anc = actual
                if en_portlet and actual is arrel:
                    break
                actual = actual.parent
            if millor_anc is not None:
                return millor_anc, True, f"slug_ancestor_text:{millor_anc.name}", portlet_ref

    scored = [
        (sum(1 for tok in tokens_slug if tok in txt_b) if tokens_slug else 0, len(txt_b), b)
        for b in arrel.select(".asset-full-content, .journal-content-article")
        if not _conte_multiples_noticies(b) and len((txt_b := _normalitzar_sense_accents(b.get_text(" ", strip=True)))) > 140
    ]
    if scored:
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return scored[0][2], True, f"liferay_match:hits={scored[0][0]} (portlet={en_portlet})", portlet_ref

    if en_portlet:
        return arrel, (not _conte_multiples_noticies(arrel)), f"portlet_instance:{instance_id}", arrel

    for selector, estricte in ((".node__content", True), (".field--name-body", True), (".asset-content", True), (".entry-content", True), (".post-content", True), ("article", True), ("main", False), ("#main-content", False)):
        bloc = soup.select_one(selector)
        if bloc and len(bloc.get_text(strip=True)) > 140 and (not estricte or not _conte_multiples_noticies(bloc)):
            return bloc, estricte, f"selector:{selector}", None

    return soup.body or soup, False, "fallback:body", None


def _recollir_urls_imatge_blocs(blocs, base_url, incloure_ctx_bloc=False):
    candidates, vistos = [], set()
    for bloc in (blocs or []):
        ctx_bloc = bloc.get_text(" ", strip=True)[:220] if incloure_ctx_bloc else ""
        for a in bloc.find_all("a", href=True):
            u = urljoin(base_url, a["href"].strip())
            low = u.lower().split("?")[0]
            if (low.endswith(EXTENSIONS_IMATGE) or any(k in u.lower() for k in ("/documents/", "/o/adaptive-media/", "/image/journal/", "/sites/default/files/"))) and u not in vistos and not _es_imatge_descartable(u):
                vistos.add(u)
                candidates.append((u, a.get_text(" ", strip=True)[:160]))

        tags_img = ([bloc] if getattr(bloc, "name", None) == "img" else []) + bloc.find_all(["img", "source"])
        for tag in tags_img:
            u = _url_imatge_de_tag(tag, base_url=base_url)
            alt = tag.get("alt", "") or tag.get("title", "")
            if not u or u in vistos or _es_imatge_descartable(f"{u} {alt}"):
                continue
            fig = tag.find_parent("figure")
            cap = fig.find("figcaption").get_text(" ", strip=True) if (fig and fig.find("figcaption")) else ""
            vistos.add(u)
            candidates.append((u, " ".join(filter(None, [alt, cap, ctx_bloc]))))

        elems_bg = ([bloc] if incloure_ctx_bloc else []) + bloc.find_all(style=re.compile(r"background-image", re.I))
        for elem in elems_bg:
            m = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem.get("style", ""), re.I)
            if m and m.group(1):
                u = urljoin(base_url, m.group(1).strip())
                if u not in vistos and not _es_imatge_descartable(u):
                    vistos.add(u)
                    candidates.append((u, ctx_bloc))
    return candidates


def _recollir_urls_imatge_carrusel(zona, base_url):
    if not zona:
        return []
    sel = "[class*='carousel'], [id*='carousel'], [class*='carrusel'], [id*='carrusel'], [class*='slider'], [id*='slider'], [class*='swiper'], [class*='slick'], [class*='splide'], [class*='flickity'], [class*='gallery'], [class*='galeria'], [data-ride='carousel'], [data-testid*='carousel']"
    return _recollir_urls_imatge_blocs(zona.select(sel), base_url, incloure_ctx_bloc=True)


def _recollir_urls_imatge_zona(zona, base_url):
    return _recollir_urls_imatge_blocs([zona], base_url, incloure_ctx_bloc=False) if zona else []


def _recollir_urls_liferay_html_brut(raw_html, base_url):
    if not raw_html:
        return []
    html_un = html_lib.unescape(raw_html).replace("\\/", "/")
    troballes = re.findall(r"""(?:https?://[^"'<>\s\\)]+)?(?:/documents/(?:d/[^"'<>\s\\)]+|\d+/\d+/[^"'<>\s\\)]+)|/o/adaptive-media/image/[^"'<>\s\\)]+|/image/journal/article\?[^"'<>\s\\)]+)""", html_un, flags=re.I)
    candidates, vistos = [], set()
    for raw_u in troballes:
        u_abs = urljoin(base_url, raw_u.strip().replace(" ", "%20").rstrip(");,"))
        if u_abs in vistos or _es_imatge_descartable(u_abs) or u_abs.lower().split("?")[0].endswith((".pdf", ".doc", ".docx", ".zip", ".mp3", ".mp4", ".css", ".js")):
            continue
        vistos.add(u_abs)
        candidates.append((u_abs, "liferay"))
    return candidates


def _deduplicar_cua_imatges_web(cua_imatges):
    def _qual(v):
        vl = (v or "").lower()
        for clau, val in (("molt-gran", 6), ("original", 6), ("2000", 6), ("gran", 5), ("large", 5), ("1200", 5), ("preview-1000", 4), ("1000", 4), ("mitjana", 3), ("medium", 3), ("800", 3), ("petita", 2), ("small", 2), ("480", 2), ("thumb", 1), ("300", 1)):
            if clau in vl:
                return val
        return 3

    millors_am, ordre, pos_am = {}, [], {}
    for item in cua_imatges:
        m = PATRO_ADAPTIVE_MEDIA_ID.search(item[0])
        if not m:
            ordre.append(item)
            continue
        am_id, rank = m.group(1), (item[1], -_qual(m.group(2)))
        if am_id not in millors_am:
            millors_am[am_id], pos_am[am_id] = (rank, item), len(ordre)
            ordre.append(item)
        elif rank < millors_am[am_id][0]:
            millors_am[am_id] = (rank, item)
            ordre[pos_am[am_id]] = item
    ordre.sort(key=lambda x: x[1])
    return ordre


def llegir_enllac_nota_premsa(url):
    try:
        r = _peticio_http_externa(url, timeout=22)
        if r.status_code != 200:
            print(f"  [ENLLAÇ] Resposta HTTP {r.status_code} a {url[:120]}")
            return "", []
        if "application/pdf" in (r.headers.get("Content-Type") or "").lower() or url.lower().split("?")[0].endswith(".pdf"):
            txt_pdf, imgs_pdf = extreure_pdf_i_imatges(r.content)
            print(f"  [ENLLAÇ PDF] Extret: {len(txt_pdf)} caràcters | Imatges: {len(imgs_pdf)}")
            return txt_pdf[:12000], imgs_pdf

        soup = BeautifulSoup(r.text, "html.parser")
        _, _, group_id_url = _extreure_info_liferay(url)

        meta_urls = []
        for attr, val in (("property", "og:image"), ("name", "twitter:image")):
            m_img = soup.find("meta", attrs={attr: val})
            if m_img and m_img.get("content"):
                u_meta = urljoin(url, m_img["content"].strip())
                if not _es_imatge_descartable(u_meta):
                    meta_urls.append(u_meta)

        for tag in soup(["nav", "footer", "aside", "dialog"]):
            tag.decompose()
        for lat in soup.select(".navbar, .site-header, .site-footer, #footer, [class*='cookie'], [id*='cookie'], [class*='gdpr'], [id*='gdpr'], [class*='related'], [class*='relacionad'], [class*='altres-noticies'], [class*='otras-noticias'], [class*='legal-notice'], [class*='avis-legal'], [role='dialog']"):
            lat.decompose()

        contenidor, es_estricte, debug_cont, portlet_arrel = _localitzar_contenidor_article(soup, url)
        print(f"  [CONTENIDOR WEB] {debug_cont} | estricte={es_estricte} | group_id={group_id_url or '-'}")

        cua, vistos_u = [], set()

        def _afegir(u_cand, prio, origen, ctx=""):
            if not u_cand or u_cand in vistos_u:
                return
            vistos_u.add(u_cand)
            m_grp = re.search(r"/documents/(\d+)/", u_cand) if group_id_url else None
            cua.append((u_cand, prio + (4 if (m_grp and m_grp.group(1) != group_id_url) else 0), origen, ctx))

        for u, ctx_i in _recollir_urls_imatge_carrusel(contenidor, url):
            _afegir(u, 0, "CARRUSEL", ctx_i)
        for u, ctx_i in _recollir_urls_imatge_zona(contenidor, url):
            _afegir(u, 1, "ARTICLE", ctx_i)
        for u, ctx_i in _recollir_urls_liferay_html_brut(str(contenidor), url)[:20]:
            _afegir(u, 2, "LIFERAY_RAW", ctx_i)
        if not cua and portlet_arrel is not None and portlet_arrel is not contenidor:
            for u, ctx_i in _recollir_urls_imatge_carrusel(portlet_arrel, url):
                _afegir(u, 2, "PORTLET_CARRUSEL", ctx_i)
            for u, ctx_i in _recollir_urls_imatge_zona(portlet_arrel, url):
                _afegir(u, 2, "PORTLET_ARTICLE", ctx_i)
            for u, ctx_i in _recollir_urls_liferay_html_brut(str(portlet_arrel), url)[:20]:
                _afegir(u, 3, "PORTLET_RAW", ctx_i)
        for u_meta in meta_urls:
            _afegir(u_meta, 3, "META", "")
        if not any(item[1] <= 2 for item in cua):
            for u, ctx_i in _recollir_urls_imatge_zona(soup.body or soup, url):
                _afegir(u, 5, "BODY_FALLBACK", ctx_i)

        imatges_web, vistos_hash = [], set()
        for img_url, prio, origen, ctx_img in _deduplicar_cua_imatges_web(cua)[:14]:
            if len(imatges_web) >= 6:
                break
            im = _descarregar_imatge_url(img_url, referer=url, mode_lectura=False)
            if im and im["hash"] not in vistos_hash:
                vistos_hash.add(im["hash"])
                im.update({"prioritat_web": prio, "origen_web": origen, "context_imatge": ctx_img})
                print(f"  [IMG WEB:{origen} p={prio}] ({im['ample']}x{im['alt']} px): {im.get('nom_ref', img_url)[:180]}")
                imatges_web.append(im)

        for tag_txt in contenidor.find_all(["script", "style", "noscript", "form"]):
            tag_txt.decompose()
        text_final = "\n".join(l.strip() for l in contenidor.get_text(separator="\n", strip=True).splitlines() if len(l.strip()) > 2)[:12000]
        print(f"  [ENLLAÇ] Text extret: {len(text_final)} caràcters | Imatges vàlides: {len(imatges_web)}")
        return text_final, imatges_web
    except Exception as e:
        print(f"  Avís llegint enllaç {url}: {e}")
        return "", []


# --- PARSEJADOR DE CORREUS ---
def parsejar_correu(raw_bytes, forcar_editor=False, hashes_processats=None, textos_processats_tanda=None):
    if isinstance(raw_bytes, str):
        raw_bytes = raw_bytes.encode("utf-8", errors="replace")
    msg = email.message_from_bytes(raw_bytes)
    assumpte = netejar_etiqueta_spam(decodificar_capcalera(msg.get("Subject")))
    remitent = decodificar_capcalera(msg.get("From"))
    es_editor = forcar_editor or es_correu_editor("\n".join(f"{k}: {decodificar_capcalera(v)}" for k, v in msg.items()))
    web_remitent = extreure_web_del_remitent(remitent)
    data_str = msg.get("Date", "")
    message_id = (msg.get("Message-ID") or "").strip()

    if es_editor:
        print("  [SISTEMA D'EDICIÓ — PUBLICACIÓ OBLIGATÒRIA] Correu de hola@salseoapp.com: sense filtres de descart (redacció estàndard en català).")

    text_pla, text_html, adjunts_text, adjunts_raw, pdfs_escanejats = [], [], [], [], []
    imatges_adjunts, imatges_inline_correu = [], []
    imatges_lectura_adjunts, imatges_lectura_inline = [], []
    imatges_mime_pendents = []

    def _desar_adjunt(etiqueta_log, etiqueta_bloc, filename, nom_defecte, text, imgs=None):
        if imgs:
            imatges_adjunts.extend(imgs)
        t_net = netejar_etiqueta_spam((text or "").strip()[:12000])
        if t_net:
            extra_img = f", {len(imgs)} imatge/s" if imgs is not None else ""
            print(f"  [ADJUNT {etiqueta_log}] Llegit: '{filename or nom_defecte}' ({len(text)} caràcters{extra_img})")
            adjunts_raw.append(t_net)
            adjunts_text.append(f"--- ADJUNT {etiqueta_bloc} ({filename or nom_defecte}) ---\n{t_net}")

    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = (part.get_content_type() or "").lower()
        disp = (part.get("Content-Disposition") or "").lower()
        cid = (part.get("Content-ID") or "").strip()
        filename = _obtenir_nom_fitxer_part(part)
        f_low = filename.lower()
        es_att = ("attachment" in disp) or bool(filename)
        payload = part.get_payload(decode=True)
        if not payload:
            continue

        if ctype == "text/plain" and not es_att:
            text_pla.append(netejar_etiqueta_spam(payload.decode(part.get_content_charset() or "utf-8", errors="replace")))
        elif ctype == "text/html" and not es_att:
            text_html.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
        elif ctype == "application/pdf" or f_low.endswith(".pdf"):
            txt_pdf, imgs_pdf = extreure_pdf_i_imatges(payload)
            if len(txt_pdf.strip()) >= 80:
                _desar_adjunt("PDF", "PDF", filename, "document.pdf", txt_pdf, imgs_pdf)
            else:
                imatges_adjunts.extend(imgs_pdf)
                print(f"  [ADJUNT PDF ESCANEJAT] '{filename or 'document.pdf'}' enviat a lectura visual")
                pdfs_escanejats.append(payload)
        elif ctype == "application/vnd.openxmlformats-officedocument.wordprocessingml.document" or f_low.endswith(".docx"):
            txt_d, imgs_d = extreure_docx_i_imatges(payload)
            _desar_adjunt("DOCX", "WORD", filename, "document.docx", txt_d, imgs_d)
        elif ctype == "application/msword" or f_low.endswith(".doc"):
            txt_d, imgs_d = extreure_doc_binari(payload)
            _desar_adjunt("DOC", "DOC", filename, "document.doc", txt_d, imgs_d)
        elif ctype == "application/vnd.oasis.opendocument.text" or f_low.endswith(".odt"):
            txt_d, imgs_d = extreure_odt_i_imatges(payload)
            _desar_adjunt("ODT", "ODT", filename, "document.odt", txt_d, imgs_d)
        elif ctype in ("text/rtf", "application/rtf") or f_low.endswith(".rtf"):
            _desar_adjunt("RTF", "RTF", filename, "document.rtf", extreure_rtf(payload))
        elif (ctype == "text/plain" and es_att) or f_low.endswith((".txt", ".md", ".csv", ".text")):
            _desar_adjunt("TXT", "TEXT", filename, "nota.txt", extreure_text_pla_bytes(payload, part.get_content_charset()))
        elif (ctype == "text/html" and es_att) or f_low.endswith((".html", ".htm")):
            html_adj = extreure_text_pla_bytes(payload, part.get_content_charset())
            _desar_adjunt("HTML", "HTML", filename, "document.html", BeautifulSoup(html_adj, "html.parser").get_text("\n", strip=True))
        elif ctype in ("application/zip", "application/x-zip-compressed") or f_low.endswith(".zip"):
            imgs_zip = extreure_imatges_zip(payload, max_imgs=6)
            if imgs_zip:
                print(f"  [ADJUNT ZIP] Extretes {len(imgs_zip)} imatge/s de '{filename or 'fotos.zip'}'")
                imatges_adjunts.extend(imgs_zip)
        elif ctype.startswith("image/") or f_low.endswith(EXTENSIONS_IMATGE):
            imatges_mime_pendents.append((payload, filename, f_low, ctype, disp, cid))

    cos_pla = "\n".join(text_pla).strip()
    cos_html = "\n".join(text_html).strip()
    cos_de_html = ""
    if cos_html:
        soup_cos = BeautifulSoup(cos_html, "html.parser")
        for tag_s in soup_cos(["script", "style", "head", "title"]):
            tag_s.decompose()
        cos_de_html = netejar_etiqueta_spam(soup_cos.get_text(separator="\n", strip=True))
    cos_text = cos_de_html if len(cos_de_html) >= 80 else (cos_pla or cos_de_html)

    def _retornar_duplicat(huella, t_norm, textos_w="", enllacos_ok=None):
        return {
            "message_id": message_id, "assumpte": assumpte, "remitent": remitent,
            "es_editor": es_editor, "web_remitent": web_remitent, "data": data_str,
            "cos_text": cos_text[:8000], "adjunts_raw": "\n\n".join(adjunts_raw),
            "adjunts_text": "\n\n".join(adjunts_text), "textos_web": textos_w[:15000],
            "enllacos": enllacos_ok or [], "videos_youtube": [], "imatges": [],
            "imatges_lectura": [], "pdfs_escanejats": [], "duplicat_contingut": True,
            "huella_contingut": huella, "text_norm_duplicat": t_norm,
        }

    huella_contingut, text_norm_duplicat = calcular_huella_contingut(cos_text, "\n\n".join(adjunts_raw))
    es_correccio = es_assumpte_correccio(assumpte)
    if not es_editor and not es_correccio and huella_contingut:
        ja_reg = bool(hashes_processats and f"HASH_TEXT:{huella_contingut}" in hashes_processats)
        if ja_reg or _es_text_quasi_duplicat(text_norm_duplicat, textos_processats_tanda):
            print(f"  -> [DUPLICAT CONTINGUT] Ometent correu duplicat ({'huella exacta ja registrada' if ja_reg else 'text quasi idèntic en aquesta tanda'}, hash {huella_contingut[:12]}).")
            return _retornar_duplicat(huella_contingut, text_norm_duplicat)

    cids_firma, urls_firma = _analitzar_context_imatges_html(cos_html)
    for payload, filename, f_low, ctype, disp, cid in imatges_mime_pendents:
        cid_net = unquote(cid).strip("<> ").lower()
        te_nom_real = bool(filename) and not re.match(r"^image\d*\.(png|jpe?g|gif|webp)$", f_low) and not any(p in f_low for p in PARAULES_IMATGE_IGNORAR)
        if _es_nom_arxiu_firma(f_low) or ((cid_net and cid_net in cids_firma) and not (("attachment" in disp) and te_nom_real)):
            print(f"  [IMG FIRMA DESCARTADA] MIME: '{filename or cid_net or ctype}'")
            continue

        es_inline = (not te_nom_real) and ("inline" in disp or bool(cid) or not filename or bool(re.match(r"^image\d*\.(png|jpe?g|gif|webp)$", f_low)))
        img_lec = validar_imatge(payload, filename, mode_lectura=True, es_inline_email=es_inline and not es_editor, forcar_editor=es_editor)
        img_por = validar_imatge(payload, filename, mode_lectura=False, es_inline_email=es_inline and not es_editor, forcar_editor=es_editor)

        if img_lec:
            (imatges_lectura_inline if (es_inline and not es_editor) else imatges_lectura_adjunts).append(img_lec)
        if img_por:
            if es_inline and not es_editor:
                print(f"  [IMG INLINE CORREU] Candidata pendent de validació visual: '{filename or ctype}' ({img_por['ample']}x{img_por['alt']} px)")
                imatges_inline_correu.append(img_por)
            else:
                print(f"  [IMG ADJUNT REAL] Trobada: '{filename or ctype}' ({img_por['ample']}x{img_por['alt']} px)")
                imatges_adjunts.append(img_por)
        elif img_lec:
            print(f"  [IMG LECTURA/COMUNICAT] Trobada per llegir text: '{filename or ctype}' ({img_lec['ample']}x{img_lec['alt']} px)")

    videos_youtube = extreure_videos_youtube(cos_html, cos_text, max_candidats=3)
    enllacos_fotos = extreure_enllacos_fotos_correu(cos_html, cos_text)
    imatges_drive, urls_fotos_gest = _descarregar_imatges_fotos_externes(enllacos_fotos, max_imgs=4) if enllacos_fotos else ([], set())

    enllacos = extreure_enllacos_utils(cos_html, cos_text, enllacos_excloure=urls_fotos_gest)
    textos_web, imatges_web = [], []
    for u in enllacos:
        if _es_url_index_generic(u):
            continue
        print(f"  Llegint enllaç extern del correu: {u}")
        txt_w, imgs_w = llegir_enllac_nota_premsa(u)
        if txt_w:
            textos_web.append(f"--- CONTINGUT ENLLAÇ ({u}) ---\n{txt_w}")
        if imgs_w:
            imatges_web.extend(imgs_w)

    if not huella_contingut and textos_web:
        huella_contingut, text_norm_duplicat = calcular_huella_contingut("\n\n".join(textos_web))
        if not es_editor and not es_correccio and huella_contingut and ((hashes_processats and f"HASH_TEXT:{huella_contingut}" in hashes_processats) or _es_text_quasi_duplicat(text_norm_duplicat, textos_processats_tanda)):
            print(f"  -> [DUPLICAT CONTINGUT WEB] Text d'enllaç idèntic a un correu ja processat (hash {huella_contingut[:12]}).")
            return _retornar_duplicat(huella_contingut, text_norm_duplicat, "\n\n".join(textos_web), [u for u in enllacos if not _es_url_index_generic(u)])

    imatges_html, imatges_lectura_html = list(imatges_inline_correu), list(imatges_lectura_inline)
    if not imatges_adjunts and not imatges_drive and not imatges_web and cos_html:
        imgs_h_por, imgs_h_lec = extreure_imatges_html(cos_html, forcar_editor=es_editor, urls_firma=urls_firma)
        imatges_html.extend(imgs_h_por)
        imatges_lectura_html.extend(imgs_h_lec)

    ctx_global = f"{assumpte}\n{cos_text[:1200]}\n{' '.join(textos_web)[:1200]}"
    criteri_adj = lambda x: (_puntuar_imatge_per_context(x, ctx_global), x.get("nativa_horitzontal", False), x.get("area_orig", x["ample"] * x["alt"]))
    criteri_web = lambda x: (_puntuar_imatge_per_context(x, ctx_global), -x.get("prioritat_web", 1), x.get("nativa_horitzontal", False), x.get("area_orig", x["ample"] * x["alt"]))
    for ll in (imatges_adjunts, imatges_drive, imatges_html):
        ll.sort(key=criteri_adj, reverse=True)
    imatges_web.sort(key=criteri_web, reverse=True)

    uniques = _deduplicar_imatges_hash(imatges_adjunts + imatges_drive + imatges_web + imatges_html)
    imatges_finals = _triar_millor_imatge_amb_gemini(uniques[:6], assumpte, ctx_global) if uniques else []
    imatges_lectura_finals = _deduplicar_imatges_hash(imatges_lectura_adjunts + imatges_lectura_html + imatges_web, limit=3)

    if imatges_finals:
        print(f"  [IMG DESTACADA] Seleccionada única imatge ({imatges_finals[0]['ample']}x{imatges_finals[0]['alt']} px): {imatges_finals[0].get('nom_ref', '')[:160]}")
    else:
        print("  [IMG] Cap imatge vàlida aprovada per a portada en aquest correu.")

    return {
        "message_id": message_id, "assumpte": assumpte, "remitent": remitent,
        "es_editor": es_editor, "web_remitent": web_remitent, "data": data_str,
        "cos_text": cos_text[:8000], "adjunts_raw": "\n\n".join(adjunts_raw),
        "adjunts_text": "\n\n".join(adjunts_text), "textos_web": "\n\n".join(textos_web)[:15000],
        "enllacos": [u for u in enllacos if not _es_url_index_generic(u)],
        "videos_youtube": videos_youtube, "imatges": imatges_finals,
        "imatges_lectura": imatges_lectura_finals, "pdfs_escanejats": pdfs_escanejats[:1],
        "duplicat_contingut": False, "huella_contingut": huella_contingut,
        "text_norm_duplicat": text_norm_duplicat,
    }


# --- IA GEMINI (CLASSIFICACIÓ, CRÒNIQUES I REDACCIÓ) ---
def _construir_material_base(correu, incloure_avis_imatges=True):
    enllacos_info = [f"- Enllaç explícit al correu: {u}" for u in correu.get("enllacos", [])]
    if correu.get("web_remitent"):
        enllacos_info.append(f"- Domini web del remitent: {correu['web_remitent']}")
    bloc_enllacos = "\n".join(enllacos_info) if enllacos_info else "Cap enllaç extern detectat."

    bloc_videos = ""
    if correu.get("videos_youtube"):
        bloc_videos = "\n--- VÍDEOS DE YOUTUBE DETECTATS AL COS DEL CORREU ---\n" + "\n".join(
            f"- VIDEO {i}: {v.get('titol') or '(sense títol)'} | {v['url']}"
            for i, v in enumerate(correu["videos_youtube"], start=1)
        ) + "\n"

    avis_imgs = (
        f"\n--- IMATGES ADJUNTES PER LLEGIR ({len(correu['imatges_lectura'])}) ---\n"
        "ATENCIÓ: S'adjunten imatges/cartells/comunicats del correu. Llegeix-ne el text informatiu i ignora qualsevol firma o dada personal de contacte.\n"
    ) if (incloure_avis_imatges and correu.get("imatges_lectura")) else ""

    return (
        f"REMITENT_NOMES_REFERENCIA_INTERNA_NO_CITAR: {correu['remitent']}\n"
        f"ASSUMPTE: {netejar_etiqueta_spam(correu['assumpte'])}\n"
        f"DATA_ENVIAMENT_EMAIL_IGNORAR: {correu['data']}\n\n"
        f"--- ENLLAÇOS I WEB DEL REMITENT ---\n{bloc_enllacos}\n{bloc_videos}{avis_imgs}\n"
        f"--- COS DEL MISSATGE ---\n{netejar_etiqueta_spam(correu['cos_text'])}\n\n"
        f"{correu['adjunts_text']}\n\n{correu['textos_web']}"
    ).strip()


def _construir_contents_multimodal(text_base, correu, paraules_font=0, incloure_imatges=True):
    parts = [types.Part.from_text(text=text_base)]
    if incloure_imatges and paraules_font < 120:
        for im in (correu.get("imatges_lectura") or correu.get("imatges") or [])[:3]:
            parts.append(types.Part.from_bytes(data=im["bytes"], mime_type=im["mime"]))
    for pdf_bytes in correu.get("pdfs_escanejats", []):
        parts.append(types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"))
    return [types.Content(role="user", parts=parts)]


def _processar_cronica_integra(correu, autor_cfg, entrades_existents_wp):
    text_original = _obtenir_text_original_cronica(correu)
    if len(re.findall(r"\b\w+\b", text_original)) < 15 and not correu["pdfs_escanejats"]:
        return {"es_noticia_cultural_mallorca": False, "motiu_descart": f"Crònica de {autor_cfg['nom_canon']} sense text suficient"}

    cat_forz = autor_cfg.get("categoria_forzada")
    instruccio_cat = f'Assigna OBLIGATÒRIAMENT `"categoria_slug": "{cat_forz}"`.' if cat_forz else 'Una sola d\'aquesta llista exacta: "musica", "teatre", "exposicions", "literatura", "cinema", "cultura".'
    prompt_seo = f"""
Aquest text és una CRÒNICA CULTURAL original escrita per **{autor_cfg['nom_canon']}** per a UEP! Mallorca.
Es publicarà íntegrament sense modificar el text de l'autor. La teva única tasca és generar les metadades SEO de Yoast:

- `"titol"`: Si l'assumpte del correu o la primera línia de la crònica ja és un titular clar de l'obra/espectacle/pel·lícula/concert, respecta'l fidelment (sense paraules com "Crònica:", "Adjunt" o "[SPAM]" davant, màxim 75 caràcters). Si no n'hi ha, proposa un titular periodístic fidel al text (màxim 65 caràcters).
- `"categoria_slug"`: {instruccio_cat}
- `"frase_clau"`: Paraula o frase clau SEO de 2 a 4 paraules que aparegui al text original (respectant l'idioma en què estigui escrita la crònica).
- `"metadescripcio"`: Meta descripció SEO de màxim 140 caràcters en el mateix idioma de la crònica que inclogui la `frase_clau`.
- `"etiquetes"`: Llista de 3 a 5 etiquetes rellevants (incloent el nom de l'autor "{autor_cfg['nom_canon']}" i protagonistes/espais).
"""
    contents = _construir_contents_multimodal(
        f"AUTOR: {autor_cfg['nom_canon']}\nASSUMPTE: {netejar_etiqueta_spam(correu['assumpte'])}\n\n{text_original[:15000]}",
        correu, paraules_font=999, incloure_imatges=False,
    )
    try:
        resp, _ = generar_amb_fallback(
            MODELS_CLASSIFICACIO, contents,
            types.GenerateContentConfig(system_instruction=prompt_seo, temperature=0.1, max_output_tokens=2048, thinking_config=types.ThinkingConfig(thinking_budget=512), response_mime_type="application/json", response_schema=SCHEMA_CRONICA),
        )
        metadades = _parsejar_json_segur(resp.text)
    except Exception as e:
        print(f"  [CRÒNICA FALLBACK SEO] Error obtenint metadades ({e}); usant assumpte del correu.")
        titol_fb = netejar_etiqueta_spam(correu.get("assumpte") or f"Crònica de {autor_cfg['nom_canon']}").strip()[:70]
        metadades = {"categoria_slug": cat_forz or "cultura", "titol": titol_fb, "frase_clau": titol_fb[:35], "metadescripcio": titol_fb[:135], "etiquetes": [autor_cfg["nom_canon"], "Cultura", "Mallorca"]}

    if cat_forz:
        metadades["categoria_slug"] = cat_forz
    titol_final = netejar_etiqueta_spam((metadades.get("titol") or correu["assumpte"]).strip())

    titol_norm = _normalitzar_sense_accents(titol_final)
    for ent in entrades_existents_wp:
        if titol_norm and titol_norm == _normalitzar_sense_accents(re.sub(r"^\[\d{4}-\d{2}-\d{2}\]\s*", "", ent).split(" — ")[0]):
            return {"es_noticia_cultural_mallorca": False, "motiu_descart": f"Crònica '{titol_final}' ja publicada exactament amb aquest titular"}

    html_integre = _convertir_cronica_a_html_integre(text_original, titol_entrada=titol_final)
    wp_author_id = obtenir_id_usuari_wp(autor_cfg)
    detall_u = f"Usuari WP ID: {wp_author_id}, Secció: {metadades.get('categoria_slug')}" if wp_author_id else f"Secció: {metadades.get('categoria_slug')} | AVÍS: no s'ha trobat usuari a WordPress; es publicarà amb usuari per defecte"
    print(f"  [MODO CRÒNICA] Autor: {autor_cfg['nom_canon']} ({detall_u}) | Text íntegre ({comptar_paraules_html(html_integre)} paraules)")

    metadades.update({
        "titol": titol_final, "es_noticia_cultural_mallorca": True, "es_embargada": False,
        "es_cronica_o_cobertura_posterior": True, "es_cronica_integra": True,
        "autor_nom": autor_cfg["nom_canon"], "wp_author_id": wp_author_id,
        "contingut_html": html_integre, "videos_youtube": (correu.get("videos_youtube") or [])[:MAX_VIDEOS_YOUTUBE],
        "esdeveniment_data_iso": "", "esdeveniment_hora_iso": "", "esdeveniment_lloc": "",
    })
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
    resp, _ = generar_amb_fallback(
        MODELS_CLASSIFICACIO,
        _construir_contents_multimodal(material_base, correu, paraules_font=paraules_font, incloure_imatges=True),
        types.GenerateContentConfig(system_instruction=prompt_fase1, temperature=0.15, max_output_tokens=2048, thinking_config=types.ThinkingConfig(thinking_budget=512), response_mime_type="application/json", response_schema=SCHEMA_FASE1),
    )
    dades = _parsejar_json_segur(resp.text)
    dades["es_cronica_o_cobertura_posterior"] = bool(dades.get("es_cronica_o_cobertura_posterior", False))
    if mode_editor:
        dades.update({"es_embargada": False, "es_noticia_cultural_mallorca": True, "motiu_descart": ""})
    elif dades.get("es_embargada"):
        dades["es_noticia_cultural_mallorca"] = False
        dades["motiu_descart"] = dades.get("motiu_descart") or "Notícia embargada (prohibit publicar)"
    return dades


def _fase2_redactar_article_periodistic(material_base, correu, metadades, paraules_font=0):
    titol_ref = netejar_etiqueta_spam(metadades.get("titol", ""))
    frase_clau = netejar_etiqueta_spam(metadades.get("frase_clau", ""))

    instruccio_extensio = (
        f"DESENVOLUPAMENT COMPLET OBLIGATORI: El material font conté abundant informació real ({paraules_font} paraules). "
        "Redacta un article periodístic complet d'entre **350 i 600 paraules** (repartides en 5 a 7 paràgrafs i 2 o 3 subtítols `<h2>`), "
        "integrant TOTS els fets, dates exactes, horaris, repertoris o títols d'obres, autors, intèrprets, xifres econòmiques d'inversió o pressupost públic, fases d'actuació, precedents, terminis i declaracions literals que figuren a la font. "
        "PROHIBIT retallar ni resumir el repertori o els detalls concrets."
    ) if paraules_font >= 350 else (
        "EXTENSIÓ AJUSTADA A LA FONT: Desenvolupa totes les dades reals disponibles al material original en 2 o 3 paràgrafs ben estructurats "
        "(entre 180 i 320 paraules), sense inventar ni afegir palla retòrica."
    )

    bloc_post_acte = (
        "\nENFOCAMENT DE CRÒNICA POSTERIOR (L'ACTE JA S'HA CELEBRAT):\n"
        "- Redacta la peça com una **crònica periodística del que ha passat i del que s'ha dit** (NO com un anunci d'un acte futur). "
        "Prioritza des del primer paràgraf el contingut del discurs/pregó/espectacle, els moments o records destacats, les cites literals (`«...»`), "
        "les xifres d'assistència o premiats si consten. Si la nota també cita cites futures del mateix programa, deixa-les per al bloc final.\n"
    ) if metadades.get("es_cronica_o_cobertura_posterior") else ""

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
    resp, model_usat = generar_amb_fallback(
        MODELS_REDACCIO,
        _construir_contents_multimodal(material_base, correu, paraules_font=paraules_font, incloure_imatges=True),
        types.GenerateContentConfig(system_instruction=prompt_redaccio, temperature=0.25, max_output_tokens=6144, thinking_config=types.ThinkingConfig(thinking_budget=1024)),
    )
    return netejar_etiqueta_spam((resp.text or "").strip()), model_usat


def processar_amb_gemini(correu, entrades_existents_wp):
    paraules_font = len(re.findall(r"\b\w+\b", f"{correu['cos_text']} {correu['adjunts_text']} {correu['textos_web']}".strip()))
    material_base = _construir_material_base(correu, incloure_avis_imatges=(paraules_font < 120))
    es_editor = bool(correu.get("es_editor"))

    if not es_editor:
        motiu_embargo = detectar_embargo_premsa(correu)
        if motiu_embargo:
            return {"es_embargada": True, "es_noticia_cultural_mallorca": False, "motiu_descart": f"Notícia embargada detectada ('{motiu_embargo}') — prohibit publicar"}
        autor_cronica = detectar_autor_cronica(correu)
        if autor_cronica:
            return _processar_cronica_integra(correu, autor_cronica, entrades_existents_wp)
        if paraules_font < 40 and not correu["pdfs_escanejats"] and not (correu.get("imatges_lectura") or correu.get("imatges")):
            return {"es_noticia_cultural_mallorca": False, "motiu_descart": f"Contingut insuficient ({paraules_font} paraules; possible enllaç sense text accessible)"}

    metadades = _fase1_classificar_i_metadades(material_base, correu, entrades_existents_wp, paraules_font=paraules_font, mode_editor=es_editor)
    if not es_editor and (metadades.get("es_embargada") or not metadades.get("es_noticia_cultural_mallorca")):
        return metadades

    videos_correu = correu.get("videos_youtube") or []
    if videos_correu:
        indices_v = [int(i) for i in (metadades.get("videos_youtube_valids") or []) if isinstance(i, int) and 1 <= i <= len(videos_correu)]
        videos_valids = [videos_correu[i - 1] for i in dict.fromkeys(indices_v)][:MAX_VIDEOS_YOUTUBE]
        metadades["videos_youtube"] = videos_valids
        print(
            f"  [YOUTUBE] Seleccionats per inserir ({len(videos_valids)}): " + ", ".join(f"{v['id']} ('{v.get('titol', '')[:50]}')" for v in videos_valids)
            if videos_valids else "  [YOUTUBE] Cap vídeo del correu seleccionat com a pertinent per a la notícia."
        )
    else:
        metadades["videos_youtube"] = []

    metadades["es_editor"] = es_editor
    etiqueta_log = "[TITULAR EDITOR]" if es_editor else ("[TITULAR CRÒNICA POST-ACTE]" if metadades.get("es_cronica_o_cobertura_posterior") else "[TITULAR PERIODÍSTIC]")
    print(f"  {etiqueta_log} {metadades.get('titol', '')}")

    html_article, model_usat = _fase2_redactar_article_periodistic(material_base, correu, metadades, paraules_font=paraules_font)
    print(f"  {'[REDACCIÓ EDITOR]' if es_editor else '[REDACCIÓ]'} Model: {model_usat} | Paraules font: {paraules_font} -> Paraules article: {comptar_paraules_html(html_article)}")
    metadades["contingut_html"] = html_article
    return metadades


# --- PUBLICACIÓ WORDPRESS ---
def netejar_html(html, preservar_paragrafs=False):
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", re.sub(r"\s*```$", "", re.sub(r"^```html\s*", "", normalitzar_toponim_palma(html).strip(), flags=re.IGNORECASE)))
    soup = BeautifulSoup(html, "html.parser")
    for h in soup.find_all(["h1", "h3", "h4"]):
        h.name = "h2"
    for tag in soup.find_all(["img", "figure"] if preservar_paragrafs else ["img", "figure", "iframe"]):
        tag.decompose()
    if not preservar_paragrafs:
        for p in list(soup.find_all("p")):
            text_p = p.get_text(" ", strip=True)
            if text_p and len(text_p) <= 220 and any(pat.search(text_p) for pat in PATRONS_FARCIMENT_INSTITUCIONAL):
                p.decompose()
                continue
            if p.find(["ul", "ol", "table"]):
                continue
            frases = re.split(r'(?<=[.!?])\s+(?=(?:<[^>]+>)*[A-ZÀ-Ý«"“])', p.decode_contents())
            conservades, canviat = [], False
            for frag in frases:
                pla = BeautifulSoup(frag, "html.parser").get_text(" ", strip=True)
                if len(pla) <= 220 and not re.search(r"<a\b", frag, re.I) and not PATRO_SALVAGUARDA_FITXA.search(pla) and sum(1 for pat in PATRONS_FITXA_EDITORIAL if pat.search(pla)) >= 2:
                    canviat = True
                else:
                    conservades.append(frag)
            if canviat:
                if conservades:
                    p.clear()
                    for node in list(BeautifulSoup(" ".join(conservades).strip(), "html.parser").contents):
                        p.append(node)
                else:
                    p.decompose()
    for a in soup.find_all("a", href=True):
        href_net = netejar_url_tracking(a["href"])
        if href_net.startswith(("http://", "https://")):
            a["href"], a["target"], a["rel"] = href_net, "_blank", "noopener noreferrer"
    return str(soup)


def pujar_imatge_wordpress(imatge_dict, titol_alt):
    if not imatge_dict:
        return None
    slug_nom = re.sub(r"[^a-z0-9]+", "-", netejar_etiqueta_spam(titol_alt).lower()).strip("-")[:45] or "premsa-uep"
    nom_fitxer = f"{slug_nom}.{imatge_dict['ext']}"
    r = peticio_wp("POST", "/media", files=(nom_fitxer, imatge_dict["bytes"], imatge_dict["mime"]), data_form={"title": titol_alt, "alt_text": titol_alt}, timeout=(10, 45))
    if r is not None and r.status_code in (200, 201):
        media_id = r.json().get("id")
        print(f"  Imatge destacada pujada a WordPress (ID {media_id}, {imatge_dict['ample']}x{imatge_dict['alt']} px)")
        return media_id
    print(f"  Avís pujant imatge '{nom_fitxer}' (HTTP {r.status_code if r is not None else 'sense resposta'})")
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
                coinc = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
                if coinc:
                    ids.append(coinc[0]["id"])
                    continue
            r_c = peticio_wp("POST", "/tags", json_data={"name": nom_net}, timeout=(10, 30))
            if r_c is not None and r_c.status_code in (200, 201):
                ids.append(r_c.json()["id"])
        except requests.exceptions.ConnectTimeout:
            raise
        except Exception as e:
            print(f"  Avís gestionant etiqueta '{nom_net}': {e}")
    return ids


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
    r = peticio_wp("POST", f"/posts/{int(post_id)}", json_data={"featured_media": media_int, "meta": {"_thumbnail_id": str(media_int)}}, timeout=(10, 40))
    return bool(r is not None and r.status_code == 200 and r.json().get("featured_media") == media_int)


def construir_payload_acf(article):
    ev_data = (article.get("esdeveniment_data_iso") or "").strip()
    ev_hora = (article.get("esdeveniment_hora_iso") or "").strip()
    ev_lloc = normalitzar_toponim_palma((article.get("esdeveniment_lloc") or "").strip())
    data_acf = ev_data.replace("-", "") if re.match(r"^\d{4}-\d{2}-\d{2}$", ev_data) else ""
    hora_acf = f"{ev_hora}:00" if re.match(r"^\d{2}:\d{2}$", ev_hora) else (ev_hora if re.match(r"^\d{2}:\d{2}:\d{2}$", ev_hora) else "")
    acf = {"data": data_acf, "hora": hora_acf, "lloc": ev_lloc}
    return bool(data_acf or hora_acf or ev_lloc), acf


def crear_entrada_wordpress(article, imatges_correu):
    if not article.get("es_editor") and article.get("es_embargada"):
        print("  -> Bloquejat: intent de publicar notícia embargada.")
        return ""

    es_cronica = bool(article.get("es_cronica_integra"))
    wp_author_id = article.get("wp_author_id")
    videos_youtube = article.get("videos_youtube") or []
    netejador = netejar_etiqueta_spam if es_cronica else normalitzar_toponim_palma

    titol = netejador((article.get("titol") or "").strip())
    metadesc = netejador((article.get("metadescripcio") or "").strip())
    frase_clau = netejador((article.get("frase_clau") or "").strip())
    contingut_final = netejar_etiqueta_spam((article.get("contingut_html") or "").strip()) if es_cronica else netejar_html(article.get("contingut_html") or "")
    contingut_final = inserir_videos_youtube_html(contingut_final, videos_youtube)

    cat_ids = obtenir_id_categoria_wp(article.get("categoria_slug", "cultura"))
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))

    imatge_portada = imatges_correu[0] if imatges_correu else (obtenir_miniatura_youtube(videos_youtube) if videos_youtube else None)
    media_id = pujar_imatge_wordpress(imatge_portada, titol) if imatge_portada else None
    if media_id:
        time.sleep(1.5)

    te_acf, acf_dict = construir_payload_acf(article)
    meta_dict = {"_yoast_wpseo_focuskw": frase_clau, "_yoast_wpseo_metadesc": metadesc, **({"_thumbnail_id": str(int(media_id))} if media_id else {})}
    payload = {
        "title": titol, "content": contingut_final, "excerpt": metadesc, "status": "draft",
        "categories": cat_ids, "tags": tag_ids, "meta": meta_dict,
        **({"author": int(wp_author_id)} if wp_author_id else {}),
        **({"acf": acf_dict} if te_acf else {}),
        **({"featured_media": int(media_id)} if media_id else {}),
    }

    resp = peticio_wp("POST", "/posts", json_data=payload, timeout=(10, 45))
    resp.raise_for_status()
    dades = resp.json()
    post_id = dades.get("id")
    featured_actual = dades.get("featured_media") or 0

    if media_id:
        if int(featured_actual) != int(media_id):
            print(f"  -> Vinculació portada post {post_id} (ID {media_id}): {'OK' if vincular_imatge_a_post(post_id, media_id) else 'Revisar'}")
        else:
            try:
                peticio_wp("POST", f"/media/{int(media_id)}", json_data={"post": int(post_id)}, timeout=(10, 30))
            except Exception:
                pass

    if ESTAT_PUBLICACIO != "draft":
        time.sleep(1)
        upd = {"status": ESTAT_PUBLICACIO, "content": contingut_final, **({"author": int(wp_author_id)} if wp_author_id else {}), **({"featured_media": int(media_id)} if media_id else {})}
        r_pub = peticio_wp("POST", f"/posts/{int(post_id)}", json_data=upd, timeout=(10, 45))
        if r_pub is not None and r_pub.status_code == 200:
            dades = r_pub.json()
            featured_actual = dades.get("featured_media") or featured_actual

    acf_g = dades.get("acf") if isinstance(dades.get("acf"), dict) else acf_dict
    info_ev = f" | ACF WP: data='{acf_g.get('data', '')}' / hora='{acf_g.get('hora', '')}' / lloc='{acf_g.get('lloc', '')}'" if te_acf else ""
    info_autor = f" | Autor: {article.get('autor_nom', 'Redacció')}" if es_cronica else ""
    info_yt = f" | YouTube: {len(videos_youtube)}" if videos_youtube else ""
    print(f"  -> Entrada creada ({ESTAT_PUBLICACIO}): [{titol}] ID: {post_id} (Portada: {featured_actual or 'Cap'}{info_autor}{info_yt}{info_ev})")
    return f"{titol} — {metadesc}"


# --- EXECUCIÓ PRINCIPAL ---
def executar_lector():
    ids_processats = carregar_registre_processats()
    set_ids = set() if IGNORAR_REGISTRE else set(ids_processats)
    entrades_wp = obtenir_entrades_recents_wp()
    textos_processats_tanda = []

    data_des_de = (datetime.now() - timedelta(days=DIES_ENRERE_CORREUS)).strftime("%d-%b-%Y")
    print(f"Connectant a {IMAP_HOST} ({IMAP_USER}) per revisar correus des de {data_des_de} (ignorar_registre={IGNORAR_REGISTRE})...")

    mail = connectar_imap_segur(wp_timeout_conn=_ESTAT_WP["connect_timeout"])
    cua_editor, cua_normals, vistos_cua = [], [], set()

    for carpeta in _obtenir_carpetes_revisar(mail):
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

        uids_correu = [u.decode("ascii", errors="ignore").strip() for u in data[0].split() if u.strip().isdigit()]
        if carpeta_neta == "INBOX":
            print(f"Correus trobats a INBOX en els darrers {DIES_ENRERE_CORREUS} dies: {len(uids_correu)}")

        for uid in reversed(uids_correu):
            try:
                st_hdr, header_data = mail.uid("fetch", uid, "(BODY.PEEK[HEADER])")
            except Exception as e:
                print(f"  Avís llegint capçalera UID {uid} a '{carpeta_neta}': {e}")
                continue
            raw_hdr = _extreure_bytes_fetch(header_data) if st_hdr == "OK" else None
            if not raw_hdr:
                continue

            msg_hdr = email.message_from_bytes(raw_hdr)
            msg_id = (msg_hdr.get("Message-ID") or f"uid-{carpeta_neta}-{uid}").strip()
            if msg_id in vistos_cua:
                continue
            vistos_cua.add(msg_id)

            es_ed = es_correu_editor("\n".join(f"{k}: {decodificar_capcalera(v)}" for k, v in msg_hdr.items()))
            es_cron = es_remitent_cronista(decodificar_capcalera(msg_hdr.get("From")))
            assumpte_prev = netejar_etiqueta_spam(decodificar_capcalera(msg_hdr.get("Subject")))

            if es_ed:
                if f"PUBLISHED:{msg_id}" not in set_ids:
                    cua_editor.append((carpeta_neta, uid, msg_id, assumpte_prev, True, False))
            elif es_cron:
                if f"PUBLISHED_CRONICA:{msg_id}" not in set_ids:
                    cua_editor.append((carpeta_neta, uid, msg_id, assumpte_prev, False, True))
            elif carpeta_neta == "INBOX" and msg_id not in set_ids:
                cua_normals.append((carpeta_neta, uid, msg_id, assumpte_prev, False, False))

    if cua_editor:
        print(f"Correus prioritaris (editor / cròniques) pendents: {len(cua_editor)}")

    comptador_nous, carpeta_actual, tall_connexio_wp = 0, None, False
    for carpeta_neta, uid, msg_id, assumpte_prev, es_ed, es_cron in (cua_editor + cua_normals[:MAX_CORREUS_PER_EXECUCIO]):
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

        correu = parsejar_correu(raw_msg, forcar_editor=es_ed, hashes_processats=set_ids, textos_processats_tanda=textos_processats_tanda)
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
                es_dup_wp, titol_dup_wp = (False, "")
                if not es_ed and not es_assumpte_correccio(correu.get("assumpte")):
                    es_dup_wp, titol_dup_wp = _titol_duplicat_en_wp(
                        resultat.get("titol", ""), entrades_wp, nomes_exacte=bool(resultat.get("es_cronica_o_cobertura_posterior"))
                    )
                if es_dup_wp:
                    print(f"  -> [DUPLICAT TITULAR WP] Descartat abans de publicar: massa similar a '{titol_dup_wp}'.")
                else:
                    resum_nova = crear_entrada_wordpress(resultat, correu["imatges"])
                    entrades_wp.insert(0, f"[{datetime.now().strftime('%Y-%m-%d')}] {resum_nova}")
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