import os
import re
import io
import json
import time
import html as html_lib
import hashlib
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse, parse_qs, parse_qsl, urlencode, urlunparse, unquote
from datetime import datetime, timedelta
import urllib3
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from PIL import Image, ImageFilter, ImageEnhance
from google import genai
from google.genai import types

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _extraure_url_real(valor):
    if not valor:
        return ""
    txt = str(valor).strip()
    m = re.search(r"https?://[^\s\]\)\"'>]+", txt)
    return m.group(0) if m else txt


# --- CONFIGURACIÓ ---
ESTAT_PUBLICACIO = "publish"  # Canvia a "draft" si prefereixes revisar-les abans de publicar
FITXER_REGISTRE_URLS = "urls_vigilades.json"
MAX_ENLLACOS_EXPLORAR_PER_WEB = 8
MAX_ENLLACOS_EXPLORAR_TEATRE = 25
MAX_WEBS_PUBLICAR_PER_TANDA = 10
MAX_MIDA_IMATGE_PX = 1200
DIES_MAX_AGENDA_CURTA = 8  # Només funcions d'avui, demà i la setmana en curs (màx. 8 dies vista)

# Institucions autonòmiques, insulars i teatres
FONTS_INSTITUCIONALS = [
    {
        "nom": "CAIB - Govern de les Illes Balears",
        "url_llistat": "https://www.caib.es/webgoib",
        "paraules_url": ["/webgoib/w/", "/webgoib/ca/w/", "/webgoib/es/w/", "/sites/"],
    },
    {
        "nom": "Consell de Mallorca",
        "url_llistat": "https://www.conselldemallorca.es/noticies",
        "paraules_url": ["/content/", "assetentryid", "/noticia", "/actualitat"],
    },
    {
        "nom": "Teatre Principal de Palma",
        "url_llistat": "https://www.teatreprincipal.com/ca/",
        "paraules_url": ["/espectacles/", "/obra/"],
        "ignorar_url": ["/es/", "/en/", "/calendari", "/en-gira", "/guies-de-programaci"],
        "es_teatre": True,
    },
    {
        "nom": "Teatre Principal d'Inca",
        "url_llistat": "https://teatreprincipalinca.com/ca/temporada/temporada-25-26/",
        "paraules_url": ["/esdeveniment/", "/espectacle/", "/obra/"],
        "ignorar_url": ["/es/", "/cicles/"],
        "es_teatre": True,
    },
    {
        "nom": "Teatre de Manacor",
        "url_llistat": "https://teatredemanacor.koobin.cat/",
        "paraules_url": ["/ca/"],
        "ignorar_url": [
            "galetes", "paquets", "zona-personal", "abonament",
            "ident_unica", "avis-legal", "privacitat", "condicions"
        ],
        "dominis_extra": ["teatredemanacor.cat", "teatredemanacor.koobin.cat"],
        "es_teatre": True,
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

# Ajuntaments de Mallorca (sense Ajuntament de Palma)
MUNICIPIS_MALLORCA = [
    ("Ajuntament d'Alaró", "https://ajalaro.net/ca"),
    ("Ajuntament d'Alcúdia", "https://www.alcudia.net/"),
    ("Ajuntament d'Algaida", "https://ajalgaida.net/ca"),
    ("Ajuntament d'Andratx", "https://www.andratx.net/ca"),
    ("Ajuntament d'Ariany", "https://ajariany.net/ca"),
    ("Ajuntament d'Artà", "https://www.arta.cat/"),
    ("Ajuntament de Banyalbufar", "https://ajbanyalbufar.net/ca"),
    ("Ajuntament de Binissalem", "https://www.ajbinissalem.net/"),
    ("Ajuntament de Búger", "https://ajbuger.net/ca"),
    ("Ajuntament de Bunyola", "https://ajbunyola.net/ca"),
    ("Ajuntament de Calvià", "https://www.calvia.com/"),
    ("Ajuntament de Campanet", "https://ajcampanet.net/ca"),
    ("Ajuntament de Campos", "https://ajcampos.net/ca"),
    ("Ajuntament de Capdepera", "https://www.ajcapdepera.net/ca"),
    ("Ajuntament de Consell", "https://ajconsell.net/ca"),
    ("Ajuntament de Costitx", "https://www.ajcostitx.net/ca"),
    ("Ajuntament de Deià", "https://www.ajdeia.net/ca"),
    ("Ajuntament d'Escorca", "https://ajescorca.net/ca"),
    ("Ajuntament d'Esporles", "https://ajesporles.net/ca"),
    ("Ajuntament d'Estellencs", "https://www.ajestellencs.net/ca"),
    ("Ajuntament de Felanitx", "https://www.felanitx.org/"),
    ("Ajuntament de Fornalutx", "https://www.ajfornalutx.net/ca"),
    ("Ajuntament d'Inca", "https://incaciutat.com/"),
    ("Ajuntament de Lloret de Vistalegre", "https://www.ajlloretdevistalegre.net/ca"),
    ("Ajuntament de Lloseta", "https://www.ajlloseta.net/ca"),
    ("Ajuntament de Llubí", "https://www.ajllubi.net/ca"),
    ("Ajuntament de Llucmajor", "https://www.llucmajor.org/ca"),
    ("Ajuntament de Manacor", "https://www.manacor.org/ca"),
    ("Ajuntament de Mancor de la Vall", "https://ajmancordelavall.net/ca"),
    ("Ajuntament de Maria de la Salut", "https://ajmariadelasalut.net/ca"),
    ("Ajuntament de Marratxí", "https://www.marratxi.es/"),
    ("Ajuntament de Montuïri", "https://ajmontuiri.net/ca"),
    ("Ajuntament de Muro", "https://ajmuro.net/ca"),
    ("Ajuntament de Petra", "https://ajpetra.net/ca"),
    ("Ajuntament de Pollença", "https://ajpollenca.net/ca"),
    ("Ajuntament de Porreres", "https://ajporreres.net/ca"),
    ("Ajuntament de Puigpunyent", "https://ajpuigpunyent.net/ca"),
    ("Ajuntament de Sa Pobla", "https://sapobla.cat/ca"),
    ("Ajuntament de Sant Joan", "https://ajsantjoan.net/ca"),
    ("Ajuntament de Sant Llorenç des Cardassar", "https://ajsantllorenc.net/ca"),
    ("Ajuntament de Santa Eugènia", "https://ajsantaeugenia.net/ca"),
    ("Ajuntament de Santa Margalida", "https://ajsantamargalida.net/ca"),
    ("Ajuntament de Santa Maria del Camí", "https://ajsantamariadelcami.net/ca"),
    ("Ajuntament de Santanyí", "https://ajsantanyi.net/ca"),
    ("Ajuntament de Selva", "https://ajselva.net/ca"),
    ("Ajuntament de Sencelles", "https://ajsencelles.net/ca"),
    ("Ajuntament de Ses Salines", "https://ajsessalines.net/ca"),
    ("Ajuntament de Sineu", "https://ajsineu.net/ca"),
    ("Ajuntament de Sóller", "https://www.soller.es/"),
    ("Ajuntament de Son Servera", "https://www.sonservera.es/"),
    ("Ajuntament de Valldemossa", "https://ajvalldemossa.net/ca"),
    ("Ajuntament de Vilafranca de Bonany", "https://ajvilafrancadebonany.net/ca"),
]
# --------------------

MODELS_CLASSIFICACIO = ["gemini-3.5-flash-lite", "gemini-3.5-flash"]
MODELS_REDACCIO = ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"]

WP_BASE_URL = _extraure_url_real("https://uepmallorca.app/wp-json/wp/v2")
WP_ALT_BASE_URL = _extraure_url_real("https://uepmallorca.app/index.php?rest_route=/wp/v2")
WP_CRON_URL = _extraure_url_real("https://uepmallorca.app/wp-cron.php?doing_wp_cron")
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
}

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

PARAULES_URL_NOTICIA_MUNICIPAL = (
    "/notic", "/actualitat", "/actualidad", "/agenda/", "/esdeveniment",
    "/event/", "/cultura/", "/content/", "assetentryid", "/node/", "/premsa/", "/nota/"
)

RUTES_INDEX_GENERIQUES = {
    "noticies", "noticias", "actualitat", "actualidad", "agenda", "cultura",
    "espectacles", "programacio", "programacion", "calendari", "calendario",
    "esdeveniments", "eventos", "nota-legal", "aviso-legal", "avis-legal"
}

PARAULES_URL_IGNORAR = (
    "instagram.com", "facebook.com", "twitter.com", "x.com", "youtube.com",
    "linkedin.com", "whatsapp.com", "mailto:", "tel:", "javascript:",
    "cookies", "galetes", "privacitat", "privacidad", "avis-legal", "aviso-legal",
    "nota-legal", "seu-electronica", "sede-electronica", "eadministracio.cat", "login",
    "cercador", "buscar", "arxiu", "archivo", "historic", "historico",
    "temporades-anteriors", "transparencia", "perfil-contractant", "licitac",
    "ordenanc", "reglament", "directori", "organigrama", "contacte", "mapa-web",
    "planol-", "normativa", "redirect_language", "set_language=", "?page=",
    "events-calendar/day/", "/es/noticias", "/es/areas-municipales",
    "paradistes", "muntar-barres", "sollicituds-per-", "sol-licituds-per-",
    "ocupacio-via", "ocupacio-de-la-via", "autoritzacio-", "jurat-popular",
    "locals-electorals", "eleccions-", "borsa-de-treball", "borsa-extraordinaria",
    "deixalleria", "porta-a-porta", "aparcament"
)

PARAULES_PDF_IGNORAR = (
    "cookies", "privacitat", "privacidad", "avis-legal", "aviso-legal",
    "ordenanc", "reglament", "acta", "decret", "edicte", "pressupost", "contract"
)

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "footer",
    "escudo", "escut", "marca-consell", "marca_consell", "placeholder", "default", "avatar",
    "spinner", "loading", "qr", "sprite", "sense-fons",
    "cta-cercador", "cercador-noticies", "sala_plens"
)

EXTENSIONS_IMATGE = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff")

FITXERS_PLACEHOLDER_MUNICIPIS = {
    "ajarta.png", "algaida-sense-fons.png", "ariany_1.png", "banyalbufar.png",
    "buger_1.png", "campanet.png", "ses-salines.png", "sineu.png", "valldemossa.png",
    "selva_0.png"
}

PARAMETRES_RASTREIG = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid"
}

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

STOPWORDS_SLUG = {
    "amb", "per", "dels", "les", "del", "una", "uns", "unes", "que", "mes",
    "sobre", "entre", "des", "com", "nota", "premsa", "mallorca", "palma",
    "consell", "ajuntament", "govern", "illes", "balears"
}


def _norm_ascii(text):
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def _eliminar_paragrafs_farciment_institucional(soup):
    for p in list(soup.find_all("p")):
        text_p = p.get_text(" ", strip=True)
        if not text_p or len(text_p) > 220:
            continue
        if any(patro.search(text_p) for patro in PATRONS_FARCIMENT_INSTITUCIONAL):
            p.decompose()


def netejar_url(url):
    url = _extraure_url_real(url)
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


def _extreure_info_liferay(url):
    """Extreu (instance_id, asset_id, group_id) d'una URL d'asset_publisher de Liferay."""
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


def _clau_dedup_url(url):
    """Evita processar dues vegades la mateixa notícia de Liferay amb paràmetres diferents."""
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        asset_id = (qs.get("p_r_p_assetEntryId") or [""])[0].strip()
        if asset_id.isdigit():
            return f"liferay-asset:{asset_id}"
        m_content = re.search(r"/content/([^/?#]+)", parsed.path)
        if m_content:
            return f"liferay-content:{_norm_ascii(unquote(m_content.group(1)))}"
        return netejar_url(url)
    except Exception:
        return url


def _tokens_slug_url(url):
    """Extreu paraules significatives del slug de la notícia (p. ex. /content/<slug>/)."""
    try:
        path = unquote(urlparse(url).path)
        m_content = re.search(r"/content/([^/?#]+)", path)
        if m_content:
            raw_slug = m_content.group(1)
        else:
            segments = [s for s in path.split("/") if s and not s.isdigit()]
            raw_slug = segments[-1] if segments else ""
        slug_norm = _norm_ascii(re.sub(r"[-_]+", " ", raw_slug))
        return [w for w in re.findall(r"[a-z0-9]{4,}", slug_norm) if w not in STOPWORDS_SLUG]
    except Exception:
        return []


def _es_url_index_generic(url):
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


def _url_fora_finestra_curta(url):
    m = re.search(r"(?:^|[-_/])(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[-_/]|$)", url)
    if not m:
        return False
    try:
        data_url = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        avui = datetime.now().date()
        limit = avui + timedelta(days=DIES_MAX_AGENDA_CURTA)
        return data_url < avui or data_url > limit
    except ValueError:
        return False


def peticio_http(url, extra_headers=None, timeout=18):
    url_neta = _extraure_url_real(url)
    headers = dict(BROWSER_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    ultim_error = None
    for intent in range(2):
        try:
            try:
                return requests.get(url_neta, headers=headers, timeout=timeout, allow_redirects=True, verify=True)
            except requests.exceptions.SSLError:
                return requests.get(url_neta, headers=headers, timeout=timeout, allow_redirects=True, verify=False)
        except Exception as e:
            ultim_error = e
            if intent == 0:
                time.sleep(1.5)
    raise ultim_error


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=30):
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
                if r.status_code == 429:
                    time.sleep(15 * (intent + 1))
                    continue
                if r.status_code >= 500:
                    time.sleep(4)
                    continue
                return r
            except requests.exceptions.ConnectTimeout as e:
                ultim_error = e
                timeouts_conn += 1
                if timeouts_conn < 2:
                    time.sleep(4)
                else:
                    break
            except Exception as e:
                ultim_error = e
                time.sleep(3)
        if timeouts_conn >= 2:
            break  # Mateixa IP i port 443: index.php?rest_route= no evita el bloqueig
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
            err_str = str(e)
            if "thinking" in err_str.lower() and getattr(config, "thinking_config", None) is not None:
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
            if any(c in err_str for c in ("404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                print(f"  Avís: model {model_name} no disponible o sense quota, provant següent...")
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
                    return [_extraure_url_real(u) for u in dades if u]
        except Exception:
            pass
    return []


def desar_registre_urls(llista):
    with open(FITXER_REGISTRE_URLS, "w", encoding="utf-8") as f:
        json.dump(llista[-3500:], f, ensure_ascii=False, indent=2)


def obtenir_entrades_recents_wp():
    entrades = []
    try:
        for estat in ("publish", "draft"):
            r = peticio_wp("GET", "/posts", params={"per_page": 50, "status": estat}, timeout=20)
            if r is not None and r.status_code == 200:
                for p in r.json():
                    t = BeautifulSoup(p.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    exc = BeautifulSoup(p.get("excerpt", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                    if t:
                        entrades.append(f"{t} — {exc[:140]}")
    except Exception:
        pass
    return entrades


def construir_llista_fonts():
    totes_fonts = []
    for inst in FONTS_INSTITUCIONALS:
        copia = dict(inst)
        copia["url_llistat"] = _extraure_url_real(copia.get("url_llistat", ""))
        totes_fonts.append(copia)

    for nom_aj, url_aj in MUNICIPIS_MALLORCA:
        totes_fonts.append({
            "nom": nom_aj,
            "url_llistat": _extraure_url_real(url_aj),
            "paraules_url": list(PARAULES_URL_NOTICIA_MUNICIPAL),
            "es_municipal": True,
        })
    return totes_fonts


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


def validar_imatge(dades_bytes, nom_ref="", origen="", context_imatge="", prioritat=2, verbose=False):
    def _descarta(motiu):
        if verbose:
            print(f"    [IMG DESCARTADA] ({origen}) {nom_ref[:140]} -> {motiu}")
        return None

    if not dades_bytes or len(dades_bytes) < 5 * 1024:
        return _descarta(f"mida massa petita ({len(dades_bytes) if dades_bytes else 0} bytes)")

    nom_low = unquote(nom_ref or "").lower()
    for p in PARAULES_IMATGE_IGNORAR:
        if p in nom_low:
            return _descarta(f"paraula ignorada '{p}'")

    nom_fitxer_base = os.path.basename(urlparse(nom_low).path)
    if nom_fitxer_base in FITXERS_PLACEHOLDER_MUNICIPIS:
        return _descarta(f"placeholder municipal '{nom_fitxer_base}'")

    try:
        img = Image.open(io.BytesIO(dades_bytes))
        w, h = img.size
        if w < 200 or h < 150:
            return _descarta(f"dimensions insuficients ({w}x{h})")
        ratio = w / float(h)
        if ratio > 2.9 or ratio < 0.28:
            return _descarta(f"proporció extrema ({ratio:.2f}, {w}x{h})")

        thumb_colors = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR).getcolors(maxcolors=256)
        if thumb_colors is not None and len(thumb_colors) < 18:
            return _descarta(f"pocs colors ({len(thumb_colors)})")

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
            "orig_w": w,
            "orig_h": h,
            "area_orig": w * h,
            "nativa_horitzontal": ratio >= 0.88,
            "hash": hashlib.md5(dades).hexdigest(),
            "url": nom_ref,
            "origen": origen,
            "context_imatge": context_imatge,
            "prioritat": prioritat,
        }
    except Exception as e:
        return _descarta(f"error obrint imatge ({e})")


def _url_imatge_de_tag(img_tag, base_url=""):
    attrs_directes = (
        "data-src", "data-lazy-src", "data-lazy", "data-original",
        "data-full-url", "data-image", "data-large", "data-splide-lazy",
        "data-flickity-lazyload", "data-zoom-image", "data-original-src",
        "data-background", "src"
    )
    for attr in attrs_directes:
        val = (img_tag.get(attr) or "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val) if base_url else val

    for attr_set in ("data-lazy-srcset", "data-srcset", "srcset"):
        srcset = (img_tag.get(attr_set) or "").strip()
        if srcset:
            parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
            if parts:
                ultima = parts[-1]
                if not ultima.startswith("data:"):
                    return urljoin(base_url, ultima) if base_url else ultima
    return ""


def _trobar_thumb_en_card(a_tag, base_url):
    """Intenta recuperar la miniatura associada a una targeta de notícia del llistat."""
    def _img_de_node(node):
        img = node.find("img")
        if img:
            u = _url_imatge_de_tag(img, base_url=base_url)
            alt = img.get("alt", "") or ""
            if u and not any(p in unquote(f"{u} {alt}").lower() for p in PARAULES_IMATGE_IGNORAR):
                return u
        for elem_bg in [node] + node.find_all(style=re.compile(r"background-image", re.I)):
            m_bg = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem_bg.get("style", ""), re.I)
            if m_bg and m_bg.group(1):
                u_bg = urljoin(base_url, m_bg.group(1).strip())
                if not any(p in unquote(u_bg).lower() for p in PARAULES_IMATGE_IGNORAR):
                    return u_bg
        return ""

    u_directa = _img_de_node(a_tag)
    if u_directa:
        return u_directa

    clau_target = _clau_dedup_url(netejar_url(urljoin(base_url, a_tag.get("href", "").strip())))
    actual = a_tag.parent
    for _ in range(3):
        if not actual or actual.name in ("body", "html", "main"):
            break
        claus_card = set()
        for a2 in actual.find_all("a", href=True):
            h2 = a2.get("href", "").strip()
            if not h2 or h2.startswith("#") or h2.lower().startswith(("javascript:", "mailto:", "tel:")):
                continue
            claus_card.add(_clau_dedup_url(netejar_url(urljoin(base_url, h2))))
        if len(claus_card) == 1 and clau_target in claus_card:
            u_card = _img_de_node(actual)
            if u_card:
                return u_card
        elif len(claus_card) > 1:
            break
        actual = actual.parent
    return ""


def _recollir_urls_imatge_carrusel(zona, base_url):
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
        elements = ([bloc] if getattr(bloc, "name", None) == "img" else [])
        elements.extend(bloc.find_all(["img", "source"]))
        for tag in elements:
            u = _url_imatge_de_tag(tag, base_url=base_url)
            alt = tag.get("alt", "") or tag.get("title", "")
            cap = ""
            fig = tag.find_parent("figure")
            if fig and fig.find("figcaption"):
                cap = fig.find("figcaption").get_text(" ", strip=True)
            ctx = " ".join(filter(None, [alt, cap, bloc.get_text(" ", strip=True)[:180]]))
            if u and u not in vistos and not any(p in unquote(f"{u} {alt}").lower() for p in PARAULES_IMATGE_IGNORAR):
                vistos.add(u)
                candidates.append((u, ctx))

        for elem in [bloc] + bloc.find_all(style=re.compile(r"background-image", re.I)):
            m = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem.get("style", ""), re.I)
            if m and m.group(1):
                u = urljoin(base_url, m.group(1).strip())
                if u not in vistos and not any(p in unquote(u).lower() for p in PARAULES_IMATGE_IGNORAR):
                    vistos.add(u)
                    candidates.append((u, bloc.get_text(" ", strip=True)[:180]))

        for a in bloc.find_all("a", href=True):
            u = urljoin(base_url, a["href"].strip())
            low = u.lower().split("?")[0]
            if (
                low.endswith(EXTENSIONS_IMATGE)
                or "/documents/" in low
                or "/o/adaptive-media/" in low
                or "/image/journal/" in u.lower()
                or "/sites/default/files/" in low
            ) and u not in vistos and not any(p in unquote(low) for p in PARAULES_IMATGE_IGNORAR):
                vistos.add(u)
                candidates.append((u, a.get_text(" ", strip=True)[:140]))
    return candidates


def _recollir_urls_imatge_zona(zona, base_url):
    candidates = []
    if not zona:
        return candidates
    vistos = set()

    for img in zona.find_all("img"):
        u = _url_imatge_de_tag(img, base_url=base_url)
        alt_txt = img.get("alt", "") or img.get("title", "")
        cap = ""
        fig = img.find_parent("figure")
        if fig and fig.find("figcaption"):
            cap = fig.find("figcaption").get_text(" ", strip=True)
        ctx = " ".join(filter(None, [alt_txt, cap]))
        if u and u not in vistos and not any(p in unquote(f"{u} {alt_txt}").lower() for p in PARAULES_IMATGE_IGNORAR):
            vistos.add(u)
            candidates.append((u, ctx))

    for source in zona.find_all("source"):
        u_s = _url_imatge_de_tag(source, base_url=base_url)
        if u_s and u_s not in vistos and not any(p in unquote(u_s).lower() for p in PARAULES_IMATGE_IGNORAR):
            vistos.add(u_s)
            candidates.append((u_s, ""))

    for a_tag in zona.find_all("a", href=True):
        href = urljoin(base_url, a_tag["href"].strip())
        low = href.lower().split("?")[0]
        if (
            low.endswith(EXTENSIONS_IMATGE)
            or "/documents/" in low
            or "/o/adaptive-media/" in low
            or "/image/journal/" in href.lower()
            or "/sites/default/files/" in low
        ) and href not in vistos and not any(p in unquote(low) for p in PARAULES_IMATGE_IGNORAR):
            vistos.add(href)
            candidates.append((href, a_tag.get_text(" ", strip=True)[:120]))

    for elem_bg in zona.find_all(style=re.compile(r"background-image", re.IGNORECASE)):
        m_bg = re.search(r"url\(['\"]?(.*?)['\"]?\)", elem_bg.get("style", ""), re.IGNORECASE)
        if m_bg and m_bg.group(1):
            u_bg = urljoin(base_url, m_bg.group(1).strip())
            if u_bg not in vistos and not any(p in unquote(u_bg).lower() for p in PARAULES_IMATGE_IGNORAR):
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
        if any(p in low for p in PARAULES_IMATGE_IGNORAR):
            continue
        if low.split("?")[0].endswith((".pdf", ".doc", ".docx", ".zip", ".mp3", ".mp4", ".css", ".js")):
            continue
        if u_abs not in vistos:
            vistos.add(u_abs)
            candidates.append((u_abs, "liferay"))
    return candidates


def _extreure_enllacos_de_soup(soup, url_base, dominis_permesos, filtres_ruta, urls_vistos_set, ignorar_extra=()):
    enllacos = []
    thumbs_map = {}
    claus_enllacos = {}
    seccio_secundaria = None

    for a in soup.find_all("a", href=True):
        href_abs = urljoin(url_base, a["href"].strip())
        href_net = netejar_url(href_abs)
        low = href_net.lower()
        anchor_norm = _norm_ascii(a.get_text(" ", strip=True))

        if not href_net.startswith(("http://", "https://")):
            continue
        netloc = urlparse(href_net).netloc.lower()
        if netloc not in dominis_permesos:
            continue
        if href_net.rstrip("/") == url_base.rstrip("/"):
            continue
        if any(bad in low for bad in PARAULES_URL_IGNORAR):
            continue
        if any(bad in low for bad in ignorar_extra):
            continue

        if _es_url_index_generic(href_net):
            if not seccio_secundaria and (
                anchor_norm in ("noticies", "noticias", "actualitat", "actualidad", "agenda", "cultura", "programacio", "espectacles")
                or any(low.endswith(s) for s in ("/noticies", "/agenda", "/actualitat", "/espectacles"))
            ):
                seccio_secundaria = href_net
            continue

        if filtres_ruta and not any(f in low for f in filtres_ruta):
            continue
        if _url_fora_finestra_curta(href_net):
            continue
        if href_net in urls_vistos_set:
            continue

        clau = _clau_dedup_url(href_net)
        thumb = _trobar_thumb_en_card(a, url_base)

        if clau in claus_enllacos:
            url_prev = claus_enllacos[clau]
            if thumb and not thumbs_map.get(url_prev):
                thumbs_map[url_prev] = thumb
            continue

        claus_enllacos[clau] = href_net
        enllacos.append(href_net)
        if thumb:
            thumbs_map[href_net] = thumb

    return enllacos, thumbs_map, seccio_secundaria


def descobrir_enllacos_nous(font_cfg, urls_vistos_set):
    url_base = _extraure_url_real(font_cfg["url_llistat"])
    dominis_permesos = {urlparse(url_base).netloc.lower()}
    for d_extra in font_cfg.get("dominis_extra", []):
        dominis_permesos.add(d_extra.lower())

    filtres_ruta = [p.lower() for p in font_cfg.get("paraules_url", [])]
    ignorar_extra = [p.lower() for p in font_cfg.get("ignorar_url", [])]
    es_teatre = bool(font_cfg.get("es_teatre"))
    limit_links = MAX_ENLLACOS_EXPLORAR_TEATRE if es_teatre else MAX_ENLLACOS_EXPLORAR_PER_WEB

    claus_vistes_set = {_clau_dedup_url(u) for u in urls_vistos_set if u}

    try:
        r = peticio_http(url_base, timeout=16)
        if r.status_code != 200:
            return font_cfg, [], {}, f"HTTP {r.status_code}"

        soup = BeautifulSoup(r.text, "html.parser")
        enllacos, thumbs_map, seccio_secundaria = _extreure_enllacos_de_soup(
            soup, url_base, dominis_permesos, filtres_ruta, urls_vistos_set, ignorar_extra
        )

        ha_de_seguir_seccio = (
            seccio_secundaria
            and seccio_secundaria != url_base
            and (es_teatre or (font_cfg.get("es_municipal") and len(enllacos) < 3))
        )
        if ha_de_seguir_seccio:
            try:
                r_sec = peticio_http(seccio_secundaria, timeout=15)
                if r_sec.status_code == 200:
                    soup_sec = BeautifulSoup(r_sec.text, "html.parser")
                    mes_enllacos, mes_thumbs, _ = _extreure_enllacos_de_soup(
                        soup_sec, seccio_secundaria, dominis_permesos, filtres_ruta, urls_vistos_set, ignorar_extra
                    )
                    claus_actuals = {_clau_dedup_url(u) for u in enllacos}
                    for u in mes_enllacos:
                        c = _clau_dedup_url(u)
                        if c not in claus_actuals and c not in claus_vistes_set:
                            enllacos.append(u)
                            claus_actuals.add(c)
                            if mes_thumbs.get(u):
                                thumbs_map[u] = mes_thumbs[u]
            except Exception:
                pass

        enllacos_filtrats = [u for u in enllacos if _clau_dedup_url(u) not in claus_vistes_set]
        return font_cfg, enllacos_filtrats[:limit_links], thumbs_map, None
    except Exception as e:
        return font_cfg, [], {}, str(e)[:60]


def _llegir_pdf_adjunt_pagina(pdf_url, referer_url):
    try:
        r = peticio_http(pdf_url, extra_headers={"Referer": referer_url}, timeout=16)
        if r.status_code == 200:
            reader = PdfReader(io.BytesIO(r.content))
            text = "\n".join((p.extract_text() or "") for p in reader.pages[:8]).strip()
            return text[:8500]
    except Exception:
        pass
    return ""


def _conte_multiples_noticies(tag):
    """Retorna True si el bloc agrupa una graella de diverses notícies (p. ex. 'Notícies' de portada)."""
    claus = set()
    for a in tag.find_all("a", href=True):
        href = a["href"].strip()
        if "/content/" in href or "p_r_p_assetEntryId" in href:
            claus.add(_clau_dedup_url(href))
            if len(claus) >= 3:
                return True
    return False


def _localitzar_contenidor_article(soup, url):
    """
    Aïlla estrictament el bloc de la notícia (evitant banners de portada, targetes promo o altres notícies).
    Retorna (tag, es_estricte, descripcio_debug).
    """
    instance_id, asset_id, _ = _extreure_info_liferay(url)
    tokens_slug = _tokens_slug_url(url)

    # 1) Encapsular primer en el portlet exacte de Liferay (/asset_publisher/<instance_id>/content/)
    arrel = soup
    en_portlet = False
    if instance_id:
        portlet = soup.find(id=re.compile(rf"^(?:p_p_id_|portlet_).*INSTANCE_{re.escape(instance_id)}_?$"))
        if portlet and len(portlet.get_text(strip=True)) > 100:
            arrel = portlet
            en_portlet = True

    # 2) Cerca directa per p_r_p_assetEntryId dins del portlet
    if asset_id:
        anchor = arrel.find(id=asset_id) or arrel.find(id=re.compile(rf"_{re.escape(asset_id)}$"))
        if anchor:
            p_asset = anchor.find_parent(class_=re.compile(r"asset-full-content|journal-content-article|asset-content"))
            if p_asset and not _conte_multiples_noticies(p_asset):
                return p_asset, True, f"asset_id:{asset_id} (portlet={en_portlet})"
            p_portlet = anchor.find_parent(class_=re.compile(r"portlet-body"))
            if p_portlet and len(p_portlet.select(".asset-full-content")) <= 1 and not _conte_multiples_noticies(p_portlet):
                return p_portlet, True, f"asset_id_portlet:{asset_id}"

    # 3) Cerca del titular que coincideix amb el slug de l'URL (clau per /inici/-/asset_publisher/...)
    if len(tokens_slug) >= 3:
        millor_titol = None
        millor_score = 0
        for tag_t in arrel.find_all(["h1", "h2", "h3", "h4", "span", "div"]):
            if tag_t.name in ("div", "span"):
                classes_t = " ".join(tag_t.get("class") or []).lower()
                if not any(k in classes_t for k in ("title", "titol", "header", "heading")):
                    continue
            txt_t = _norm_ascii(tag_t.get_text(" ", strip=True))
            if not txt_t or len(txt_t) > 260:
                continue
            hits = sum(1 for tok in tokens_slug if tok in txt_t)
            if hits >= max(3, int(len(tokens_slug) * 0.55)) and hits > millor_score:
                millor_score = hits
                millor_titol = tag_t

        if millor_titol:
            p_direct = millor_titol.find_parent(class_=re.compile(r"asset-full-content|journal-content-article|asset-content"))
            if p_direct and not _conte_multiples_noticies(p_direct):
                return p_direct, True, f"slug_heading:{millor_titol.name} (portlet={en_portlet})"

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
                    return actual, True, f"slug_ancestor:{actual.name} (portlet={en_portlet})"
                if te_text and millor_ancestor is None:
                    millor_ancestor = actual
                if en_portlet and actual is arrel:
                    break
                actual = actual.parent
            if millor_ancestor is not None:
                return millor_ancestor, True, f"slug_ancestor_text:{millor_ancestor.name}"

    # 4) Blocs Liferay generals dins d'arrel prioritzant coincidència amb el slug
    blocs_liferay = arrel.select(".asset-full-content, .journal-content-article")
    if blocs_liferay:
        scored = []
        for b in blocs_liferay:
            if _conte_multiples_noticies(b):
                continue
            txt_b = _norm_ascii(b.get_text(" ", strip=True))
            hits = sum(1 for tok in tokens_slug if tok in txt_b) if tokens_slug else 0
            if len(txt_b) > 140:
                scored.append((hits, len(txt_b), b))
        if scored:
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            return scored[0][2], True, f"liferay_match:hits={scored[0][0]} (portlet={en_portlet})"

    if en_portlet:
        return arrel, (not _conte_multiples_noticies(arrel)), f"portlet_instance:{instance_id}"

    # 5) Selectors estàndard de webs culturals / municipals
    for sel, estricte in (
        (".espectacle", True), (".ficha", True), (".show-detail", True),
        ("article", True), (".entry-content", True), (".node__content", True),
        (".node", True), ("main", False),
    ):
        bloc = soup.select_one(sel)
        if bloc and len(bloc.get_text(strip=True)) > 140 and (not estricte or not _conte_multiples_noticies(bloc)):
            return bloc, estricte, f"selector:{sel}"

    return soup.body or soup, False, "fallback:body"


def extreure_contingut_pagina(url, thumb_llistat=""):
    url = _extraure_url_real(url)
    r = peticio_http(url, timeout=18)
    if r.status_code != 200:
        return "", []

    ctype = (r.headers.get("Content-Type") or "").lower()
    if "application/pdf" in ctype or url.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(r.content))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:10]).strip()
        return text[:9000], []

    soup = BeautifulSoup(r.text, "html.parser")
    _, _, group_id_url = _extreure_info_liferay(url)

    dates_meta = []
    for prop in ("article:published_time", "article:modified_time", "og:updated_time"):
        m = soup.find("meta", property=prop)
        if m and m.get("content"):
            dates_meta.append(m["content"].strip())
    for t_tag in soup.find_all("time")[:3]:
        dt_attr = (t_tag.get("datetime") or t_tag.get_text(strip=True) or "").strip()
        if dt_attr:
            dates_meta.append(dt_attr)

    meta_imgs = []
    for prop in (("property", "og:image"), ("name", "twitter:image")):
        tag = soup.find("meta", attrs={prop[0]: prop[1]})
        if tag and tag.get("content"):
            u_m = urljoin(url, tag["content"].strip())
            if not any(p in unquote(u_m).lower() for p in PARAULES_IMATGE_IGNORAR):
                meta_imgs.append(u_m)

    # Eliminam navegació, peu i soroll evident sense esborrar <script>/<form> abans d'inspeccionar l'article
    for tag in soup(["nav", "footer", "aside", "dialog"]):
        tag.decompose()
    for soroll in soup.select(
        ".navbar, .menu, .site-header, .site-footer, #footer, "
        "[class*='related'], [class*='relacionad'], [class*='altres-noticies'], "
        "[class*='cookie'], [id*='cookie'], [class*='gdpr'], [id*='gdpr'], "
        "[class*='legal-notice'], [class*='avis-legal'], [role='dialog']"
    ):
        soroll.decompose()

    contenidor, es_estricte, debug_cont = _localitzar_contenidor_article(soup, url)
    print(f"    [CONTENIDOR] {debug_cont} | estricte={es_estricte} | group_id={group_id_url or '-'}")

    raw_contenidor_html = str(contenidor)

    # Llista ordenada per prioritat: (url, prioritat, origen, context)
    cua_imatges = []
    urls_en_cua = set()

    def _afegir_cua(u_cand, prioritat, origen, ctx=""):
        if not u_cand or u_cand in urls_en_cua:
            return
        urls_en_cua.add(u_cand)
        prio_final = prioritat
        if group_id_url:
            m_doc_grp = re.search(r"/documents/(\d+)/", u_cand)
            if m_doc_grp and m_doc_grp.group(1) != group_id_url:
                prio_final += 4
        cua_imatges.append((u_cand, prio_final, origen, ctx))

    # 1) Carrusel dins del contenidor de la notícia
    for u, ctx in _recollir_urls_imatge_carrusel(contenidor, url):
        _afegir_cua(u, 0, "CARRUSEL", ctx)

    # 2) Miniatura exacta capturada a la targeta del llistat (/noticies)
    if thumb_llistat:
        _afegir_cua(thumb_llistat, 1, "LISTING_THUMB", "targeta del llistat oficial")

    # 3) Imatges generals dins del contenidor de la notícia
    for u, ctx in _recollir_urls_imatge_zona(contenidor, url):
        _afegir_cua(u, 2, "ARTICLE", ctx)

    # 4) URLs Liferay dins l'HTML del contenidor (incloent possibles <script> interns del carrusel)
    for u, ctx in _recollir_urls_liferay_html_brut(raw_contenidor_html, url)[:16]:
        _afegir_cua(u, 3, "LIFERAY_RAW", ctx)

    # 5) Només si no hem aïllat un contenidor estricte i no tenim cap candidata, miram body
    if not es_estricte and not cua_imatges:
        for u, ctx in _recollir_urls_imatge_zona(soup.body or soup, url):
            _afegir_cua(u, 4, "BODY_FALLBACK", ctx)

    # 6) Meta og:image / twitter:image com a darrer recurs
    for u_meta in meta_imgs:
        _afegir_cua(u_meta, 5, "META", "")

    cua_imatges.sort(key=lambda x: x[1])

    imatges_valides = []
    hashes_vists = set()
    img_headers = {
        "Referer": url,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }

    for u_img, prio, origen, ctx in cua_imatges[:14]:
        if len(imatges_valides) >= 6:
            break
        try:
            ri = peticio_http(u_img, extra_headers=img_headers, timeout=14)
            if ri.status_code != 200:
                continue
            im_ok = validar_imatge(
                ri.content,
                u_img,
                origen=origen,
                context_imatge=ctx,
                prioritat=prio,
                verbose=(origen in ("CARRUSEL", "LISTING_THUMB")),
            )
            if im_ok and im_ok["hash"] not in hashes_vists:
                hashes_vists.add(im_ok["hash"])
                print(
                    f"    [IMG WEB:{origen} p={prio}] Vàlida "
                    f"({im_ok['orig_w']}x{im_ok['orig_h']} -> {im_ok['ample']}x{im_ok['alt']} px): {u_img[:180]}"
                )
                imatges_valides.append(im_ok)
        except Exception:
            pass

    imatges_valides.sort(
        key=lambda x: (-x["prioritat"], x["nativa_horitzontal"], x["area_orig"]),
        reverse=True,
    )

    # Ara sí, netejam script/style/noscript/form abans d'extreure el text
    for tag_txt in contenidor.find_all(["script", "style", "noscript", "form"]):
        tag_txt.decompose()

    pdfs_adjunts = []
    for a_tag in contenidor.find_all("a", href=True):
        href_abs = urljoin(url, a_tag["href"].strip())
        low_href = href_abs.lower().split("?")[0]
        if low_href.endswith(".pdf") and not any(bad in low_href for bad in PARAULES_PDF_IGNORAR):
            if href_abs not in pdfs_adjunts:
                pdfs_adjunts.append(href_abs)

    linies = [l.strip() for l in contenidor.get_text("\n", strip=True).splitlines() if len(l.strip()) > 2]
    cos_net = "\n".join(linies)[:8500]

    if len(cos_net) < 1200 and pdfs_adjunts:
        txt_pdf = _llegir_pdf_adjunt_pagina(pdfs_adjunts[0], url)
        if len(txt_pdf) > 100:
            print(f"    [PDF WEB] Programa llegit ({len(txt_pdf)} caràcters): {pdfs_adjunts[0][:90]}")
            cos_net = f"{cos_net}\n\n--- PROGRAMA PDF ADJUNT ---\n{txt_pdf}"[:12000]

    if dates_meta:
        cos_net = f"DATA_METADADES_PAGINA: {' | '.join(dict.fromkeys(dates_meta))}\n{cos_net}"
    return cos_net, imatges_valides


def _puntuar_imatge_per_context(img_dict, text_context=""):
    puntuacio = 0.0
    prio = img_dict.get("prioritat", 3)
    puntuacio += max(0, (5 - prio)) * 14.0
    if img_dict.get("nativa_horitzontal"):
        puntuacio += 20.0
    puntuacio += min(img_dict.get("area_orig", 0) / 60000.0, 22.0)

    ref_norm = _norm_ascii(f"{unquote(img_dict.get('url', ''))} {img_dict.get('context_imatge', '')}")
    ctx_norm = _norm_ascii(text_context)
    paraules_clau = [
        w for w in re.findall(r"[a-z0-9]{4,}", ctx_norm)
        if w not in STOPWORDS_SLUG
    ]
    coincidencies = sum(1 for w in set(paraules_clau[:25]) if w in ref_norm)
    puntuacio += coincidencies * 6.0
    return puntuacio


def _triar_millor_imatge_amb_gemini(candidates, titol, text_context):
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    mostra = candidates[:6]
    prompt_foto = (
        "Tens diverses imatges candidates per il·lustrar una notícia cultural de Mallorca.\n"
        f"Titular: {titol}\n"
        f"Context: {(text_context or '')[:1200]}\n\n"
        "Respon ÚNICAMENT amb el número d'índex (0, 1, 2...) de la fotografia real més adequada i fidel a aquest titular/acte.\n"
        "DESCARTA banners promocionals genèrics, cartells d'altres campanyes, codis QR, icones/mans decoratives, "
        "captures de text o fotos antigues no relacionades amb l'acte descrit."
    )
    contents = [prompt_foto]
    for idx, im in enumerate(mostra):
        desc = f"Imatge {idx} [origen={im.get('origen')}, p={im.get('prioritat', 3)}, {im.get('orig_w')}x{im.get('orig_h')} px]: {unquote(im.get('url') or '')[:140]}"
        if im.get("context_imatge"):
            desc += f" | peu/alt: {im['context_imatge'][:100]}"
        contents.append(desc)
        contents.append(types.Part.from_bytes(data=im["bytes"], mime_type=im["mime"]))

    try:
        resp, model_v = generar_amb_fallback(
            MODELS_CLASSIFICACIO,
            contents,
            types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=64,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        resposta_txt = (resp.text or "").strip()
        m = re.search(r"\b([0-9])\b", resposta_txt)
        if m:
            idx_triat = int(m.group(1))
            if 0 <= idx_triat < len(mostra):
                triada = mostra[idx_triat]
                print(
                    f"    [IMG SELECCIÓ IA] Model {model_v} tria índex {idx_triat}/{len(mostra)-1} "
                    f"({triada.get('origen')}, p={triada.get('prioritat', '?')}, {triada.get('ample')}x{triada.get('alt')} px): {triada.get('url', '')[:160]}"
                )
                return triada
        print(f"    [IMG SELECCIÓ IA] Resposta no numèrica ('{resposta_txt}'), usant puntuació per context.")
    except Exception as e:
        print(f"    [IMG SELECCIÓ IA] Avís error consultant visió ({e}), usant puntuació per context.")

    mostra.sort(key=lambda x: _puntuar_imatge_per_context(x, f"{titol} {text_context}"), reverse=True)
    return mostra[0]


def redactar_article_agrupat_per_web(font_cfg, items_candidats, entrades_wp):
    avui = datetime.now()
    data_avui_iso = avui.strftime("%Y-%m-%d")
    data_limit_curt_iso = (avui + timedelta(days=DIES_MAX_AGENDA_CURTA)).strftime("%Y-%m-%d")
    es_teatre = bool(font_cfg.get("es_teatre"))

    blocs_entrada = []
    contents_f1 = []
    for idx, it in enumerate(items_candidats, start=1):
        blocs_entrada.append(
            f"=== ITEM {idx} ===\n"
            f"URL: {it['url']}\n"
            f"{it['text'][:6500]}"
        )
    material_complet = "\n\n".join(blocs_entrada)
    contents_f1.append(material_complet)

    for it in items_candidats[:3]:
        imgs_it = it.get("imatges") or []
        if imgs_it:
            contents_f1.append(
                types.Part.from_bytes(
                    data=imgs_it[0]["bytes"],
                    mime_type=imgs_it[0]["mime"],
                )
            )

    entrades_str = "\n".join(f"- {t}" for t in entrades_wp[:50])

    regla_finestra_teatre = (
        f"- **FINESTRA CURTA OBLIGATÒRIA PER A TEATRES I PROGRAMACIÓ (MOLT IMPORTANT):** "
        f"Com que aquesta font és un teatre o cartellera (`{font_cfg['nom']}`), conserva ÚNICAMENT els espectacles o funcions "
        f"que tinguin lloc entre **AVUI ({data_avui_iso})** i el **{data_limit_curt_iso}** (avui, demà i els pròxims {DIES_MAX_AGENDA_CURTA} dies). "
        f"**DESCARTA ESTRICTAMENT** qualsevol funció programada per a més endavant (d'aquí a dues setmanes, el mes vinent o l'any que ve)."
        if es_teatre else
        f"- Si és un espectacle, concert, funció teatral o agenda amb data futura, prioritza els actes immediats entre **{data_avui_iso}** i **{data_limit_curt_iso}** (descarta programacions a llarg termini de mesos següents)."
    )

    prompt_f1 = f"""
AVUI ÉS: **{data_avui_iso}** (finestra d'actualitat immediata: fins al **{data_limit_curt_iso}**).
Has rebut {len(items_candidats)} elements extrets de **{font_cfg['nom']}** ({font_cfg['url_llistat']}).

IDIOMA OBLIGATORI — SEMPRE EN CATALÀ:
- Encara que la web original estigui en castellà, genera SEMPRE el titular, la frase clau, la metadescripció i les etiquetes íntegrament en català natural i normatiu.

TASCA 1 — FILTRATGE ESTRICTE D'ACTES CULTURALS I FESTIUS, SUBSTÀNCIA INFORMATIVA I DATES:
Revisa cada element (`ITEM 1`, `ITEM 2`, etc., i les imatges/cartells adjunts si n'hi ha) i conserva ÚNICAMENT els que compleixin TOTES aquestes condicions:
1. **NOMÉS ACTES CULTURALS I FESTIUS OBERTS AL PÚBLIC (PROHIBIT CRIDADES A PARADISTES, MERCATS O TRÀMITS):**
   - Ha de tractar d'**actes culturals o festius dirigits al públic**: concerts, teatre, dansa, exposicions, presentacions de llibres, cinema, conferències culturals, patrimoni, festes populars, revetles, ball de bot o fires amb programació cultural/festiva concreta.
   - **DESCARTA ESTRICTAMENT** qualsevol crida o obertura de sol·licituds per participar com a paradista, venedor, artesà comercial, foodtruck o muntar barres en mercats, mostres o festes.
   - **DESCARTA** tràmits administratius, subvencions genèriques, borses de treball, eleccions, obres públiques, urbanisme, plens polítics, esports o avisos de serveis municipals.
2. **CONTINGUT PERIODÍSTIC REAL (PROHIBIT PUBLICAR NOTES BUIDES O GENÈRIQUES):**
   - L'element (o el seu PDF/cartell adjunt) ha de contenir **dades concretes i verificables**: dates i hores d'actes concrets, noms d'artistes, companyies, ponents, títols d'espectacles/llibres/exposicions o espais concrets.
   - **DESCARTA ESTRICTAMENT** qualsevol nota genèrica de 3 o 4 línies que només digui que s'ha presentat un programa sense detallar-ne els actes concrets.
3. **ZERO DATES PASSADES I ZERO PROGRAMACIÓ A LLARG TERMINI:**
   - Si és un espectacle, concert, exposició, xerrada o festa amb data de celebració ja finalitzada ABANS d'avui (**{data_avui_iso}**), **DESCARTA'L**.
   {regla_finestra_teatre}
   - Si és una exposició permanent o antiga iniciada fa mesos/anys sense cap acte nou recent, **DESCARTA'L**.
   - Si és una notícia sense agenda futura però publicada fa més de 5 dies respecte d'avui (**{data_avui_iso}**), **DESCARTA'L** (és arxiu antic).
4. **VINCLE AMB MALLORCA:** Ha de tenir lloc a Mallorca o comptar amb artistes/institucions de Mallorca.
5. **NO DUPLICAT:** No pot tractar d'un fet o programa que ja consti en aquest llistat recent d'UEP! Mallorca:
{entrades_str}

TASCA 2 — TITULAR PERIODÍSTIC, CATEGORIA, ETIQUETES I METADADES SEO:
- Si **cap element** passa el filtre, retorna `"publicar": false` i `"items_valids": []`.
- Si passa **1 sol element**, prepara metadades per a una notícia individual amb fets concrets.
- Si passen **2 o més elements**, prepara metadades per a **UN ÚNIC ARTICLE AGRUPAT** que reuneixi les propostes culturals i festives vigents de **{font_cfg['nom']}** dins d'aquesta setmana.
- **`"titol"`**: Redacta un ÚNIC titular purament periodístic en català de màxim 60 caràcters amb noms o dades concretes, fugint del to institucional pla i sense clickbait.
- **`"categoria_slug"`**: Tria OBLIGATÒRIAMENT un sol slug d'aquesta llista exacta: `"musica"`, `"teatre"`, `"exposicions"`, `"literatura"`, `"cinema"`, `"cultura"`.
- **`"etiquetes"`**: Genera OBLIGATÒRIAMENT entre 4 i 6 etiquetes rellevants en català (incloent sempre el municipi/teatre, `"Mallorca"` i els temes o protagonistes principals).
- **Meta descripció:** Màxim 140 caràcters en català incloent la `frase_clau` (2 a 4 paraules).
- **Camps d'esdeveniment (ACF):** Només si el text indica expressament la data d'un acte entre {data_avui_iso} i {data_limit_curt_iso}, omple `"esdeveniment_data_iso"` ("YYYY-MM-DD"), `"esdeveniment_hora_iso"` ("HH:MM:SS") i `"esdeveniment_lloc"`. Si no (o si agrupa diversos actes de dies diferents), deixa'ls buits `""`.
- Escriu SEMPRE **"Palma"** (PROHIBIT "Palma de Mallorca").

Retorna EXCLUSIVAMENT JSON vàlid:
{{
  "publicar": true,
  "items_valids": [1],
  "motiu_descart": "",
  "categoria_slug": "cultura",
  "titol": "Titular periodístic en català de màx. 60 caràcters",
  "frase_clau": "Frase clau SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de màx. 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "esdeveniment_data_iso": "",
  "esdeveniment_hora_iso": "",
  "esdeveniment_lloc": ""
}}
"""
    resp1, _ = generar_amb_fallback(
        MODELS_CLASSIFICACIO,
        contents_f1,
        types.GenerateContentConfig(
            system_instruction=prompt_f1,
            temperature=0.15,
            response_mime_type="application/json",
        )
    )
    meta = json.loads(re.sub(r"^```json\s*|\s*```$", "", (resp1.text or "").strip(), flags=re.IGNORECASE))

    indices_valids = [
        int(i) for i in (meta.get("items_valids") or [])
        if isinstance(i, int) and 1 <= i <= len(items_candidats)
    ]
    if not meta.get("publicar") or not indices_valids:
        print(f"  -> Cap acte cultural/festiu vigent a {font_cfg['nom']} ({meta.get('motiu_descart', 'Sense actes culturals dins el termini')})")
        return None, None

    items_filtrats = [items_candidats[i - 1] for i in dict.fromkeys(indices_valids)]
    print(f"  -> Actes culturals/festius vigents de {font_cfg['nom']}: {len(items_filtrats)}")

    blocs_filtrats = []
    contents_f2 = []
    for idx, it in enumerate(items_filtrats, start=1):
        blocs_filtrats.append(
            f"=== NOVETAT {idx} ===\n"
            f"ENLLAÇ DIRECTE: {it['url']}\n"
            f"{it['text'][:7500]}"
        )
    material_redaccio = "\n\n".join(blocs_filtrats)
    contents_f2.append(material_redaccio)

    for it in items_filtrats[:2]:
        imgs_it = it.get("imatges") or []
        if imgs_it:
            contents_f2.append(
                types.Part.from_bytes(
                    data=imgs_it[0]["bytes"],
                    mime_type=imgs_it[0]["mime"],
                )
            )

    titol_ref = meta.get("titol", "")
    frase_clau = meta.get("frase_clau", "")

    avis_dates_teatre = (
        f"\n- **RESTRICCIÓ DE DATES:** Si la pàgina esmenta funcions d'altres mesos o de fora del període **{data_avui_iso} a {data_limit_curt_iso}**, "
        f"ignora-les completament i redacta EXCLUSIVAMENT sobre les funcions programades aquesta setmana (fins al {data_limit_curt_iso})."
        if es_teatre else ""
    )

    if len(items_filtrats) == 1:
        instruccio_format = f"""
Redacta una **notícia periodística individual** en català a partir EXCLUSIVAMENT de les dades reals d'aquest acte cultural o festiu de **{font_cfg['nom']}** (avui és {data_avui_iso}).{avis_dates_teatre}
- **Piràmide invertida i 5W:** El primer paràgraf (lead) respon directament Qui, Què, Quan (data i hora exactes si consten), On i Per què.
- **Subtítols (`<h2>`):** Divideix el text lògicament amb 2 o 3 subtítols `<h2>` descriptius i periodístics si hi ha prou volum de dades (més de 220 paraules). Si la notícia és curta (menys de 220 paraules), **NO posis cap subtítol `<h2>`**.
- **Llistes d'actes:** Si hi ha diverses cites o activitats concretes del programa dins la setmana, detalla-les amb una llista clara `<ul><li><strong>Dia i hora:</strong> acte i lloc...</li></ul>`.
- **Enllaç oficial sense farciment:** Integra un sol enllaç HTML net (`<a href="{items_filtrats[0]['url']}" target="_blank" rel="noopener noreferrer">nom de l'entitat o recurs</a>`) ancorat sobre una paraula o nom real dins d'una frase informativa. No creïs mai un paràgraf de tancament només per dir que la informació és al web.
- **Caixa de Dades Pràctiques (CRITERI ESTRICTE — NO ABUSAR-NE):**
  * Col·loca al final un bloc `<h2>Dades pràctiques</h2>` amb `<ul><li>...</li></ul>` **ÚNICAMENT** quan la notícia reculli un esdeveniment o programació amb **més d'un horari o sessió**, que s'allargui **més d'un dia**, o que inclogui **diversos actes o cites programades** que no s'hagin llistat ja al cos.
  * **PROHIBIT posar `<h2>Dades pràctiques</h2>`** si es tracta d'un **acte únic d'un sol dia i un sol horari**, ni tampoc si és una novetat editorial o notícia sense agenda.
"""
    else:
        instruccio_format = f"""
Redacta **UN ÚNIC ARTICLE PERIODÍSTIC AGRUPAT** en català que reuneixi les **{len(items_filtrats)} propostes culturals i festives immediates** de **{font_cfg['nom']}** (avui és {data_avui_iso}).{avis_dates_teatre}
- **Primer paràgraf (lead):** Resumeix de manera directa i clara el conjunt d'actes culturals o festius d'aquesta setmana a **{font_cfg['nom']}** responent les 5W principals.
- **Cos de l'article:** Dedica un bloc amb subtítol `<h2>...</h2>` a **cadascuna de les {len(items_filtrats)} propostes** (NO utilitzis H3 ni H4), explicant tots els detalls rellevants (protagonistes, dies, espais, horaris, repertori i contingut) sense inventar res.
- **Enllaços directes sense farciment:** Dins de cada bloc `<h2>`, ancora l'enllaç HTML net (`<a href="URL_DE_LA_NOVETAT" target="_blank" rel="noopener noreferrer">nom de l'obra o acte</a>`) sobre una paraula real de la narració, evitant frases formulàries de tancament.
- No afegeixis un bloc final redundant de `<h2>Dades pràctiques</h2>`, ja que les dades de cada proposta van dins del seu propi apartat `<h2>`.
"""

    prompt_f2 = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
- **IDIOMA OBLIGATORI — SEMPRE EN CATALÀ (PROHIBIT PUBLICAR EN CASTELLÀ):** Encara que la web original o el PDF adjunt estiguin escrits en **castellà** (o en un altre idioma), **TRADUEIX I REDACTA TOTA LA NOTÍCIA ÍNTEGRAMENT EN CATALÀ NATURAL I NORMATIU** (mantenint en el seu idioma original únicament els noms propis, entitats i títols oficials d'obres o premis). No copiis mai paràgrafs literals en castellà.

Redacta la notícia en català a partir del material proporcionat, aprofitant cada dada real del text original amb rigor informatiu, precisió i pols periodístic real.

{instruccio_format}

LLISTA NEGRA DE CLIXÉS I FÓRMULES DE IA PROHIBIDES (NO LES ESCRIGUIS MAI):
- PROHIBIT obrir amb frases tòpiques o poètiques buides com *"s'ha omplert de música i solidaritat"*, *"ha vibrat amb"*, *"un viatge sonor"*, *"una cita ineludible"*, *"una vetllada màgica"*. Entra DIRECTE al fet concret des de la primera paraula.
- PROHIBIT usar crosses burocràtiques o de farciment com *"equipament cultural"*, *"del territori"*, *"espai de referència"*, *"per a la ciutadania"*, *"ha remarcat la importància"*, *"posa en valor"*, *"per la seva banda"*, *"catalitzadors socials"*, *"memòria col·lectiva"*, *"dinamització institucional"*, *"combina iniciatives de diferents àmbits"*, *"per facilitar la participació veïnal"*, *"pensades per a totes les edats"*.
- PROHIBIT tancaments institucionals genèrics del tipus *"Tota la informació es pot consultar al web..."* o *"Per a més informació, visitau..."*. L'article acaba amb l'última dada periodística rellevant.

REGLES ESTRICTES D'EXACTITUD, DETALL I CITES LITERALS (MOLT IMPORTANT):
- **PROHIBIT RESUMIR REPERTORIS, DATES NI ROLS:** Si la font cita dates exactes (dia de la setmana, número i mes), hores, títols de peces o obres, compositors, directors, solistes, entitats beneficiàries, partides econòmiques o l'equip tècnic, **inclou-los TOTS amb precisió** (usa cometes baixes `«...»` per a títols de peces/cançons i cursiva `<em>...</em>` per a títols d'obres majors o lemes).
- **CITES TEXTUALS OBLIGATÒRIES:** Si el material original inclou declaracions d'autoritats, artistes o organitzadors, reprodueix-ne fragments breus **entrecomillats literalment** (`«...»`) en lloc de parafrasejar-los amb llenguatge institucional pla.
- **ORDRE TEMÀTIC ESTRICTE:** Agrupa sempre el programa artístic, els intèrprets i l'equip tècnic/escènic dins els blocs artístics corresponents. Si hi ha presència o declaracions institucionals (batles, consellers, presidents), col·loca-les **SEMPRE en un últim subtítol `<h2>` independent** al final de la notícia, sense barrejar-hi dades de l'espectacle ni de l'equip tècnic.
- **ZERO INVENCIONS I ZERO METADADES INTERNES:** Utilitza EXCLUSIVAMENT els fets reals de la font. No esmentis MAI `DATA_METADADES_PAGINA`, noms de responsables de premsa ni referències a tràmits administratius electrònics.
- **Frases curtes, directes i precises:** Vocabulari precís i ric, sense adjectius valoratius ni llenguatge administratiu o promocional. Mai en primera persona.
- **Noms propis i toponímia:** Respecta l'original dels noms propis, institucions i títols d'obres sense traduir-los (i l'article salat dels topònims mallorquins: *sa Pobla*, *es Mercadal*, etc.). Escriu SEMPRE **"Palma"** (PROHIBIT escriure "Palma de Mallorca").
- **Paraula clau (`{frase_clau}`):** Integra "{frase_clau}" de manera natural al primer paràgraf i un parell de vegades més només si encaixa sense forçar la frase.
- **Negretes (`<strong>`):** Aplica negretes exclusivament a entitats clau (persones, artistes, establiments, municipis o espais culturals de Mallorca i dates rellevants).
- **HTML net:** Retorna **ÚNICAMENT el codi HTML del cos de la notícia** (`<p>`, `<h2>`, `<strong>`, `<em>`, `<ul>`, `<li>`, `<a>`), sense ```html, sense titular H1 inicial, sense `<hr>` i sense imatges ni peus de foto inserits.

Titular periodístic de referència: "{titol_ref}"
"""
    resp2, model_usat = generar_amb_fallback(
        MODELS_REDACCIO,
        contents_f2,
        types.GenerateContentConfig(
            system_instruction=prompt_f2,
            temperature=0.25,
            max_output_tokens=6144,
        )
    )
    print(f"  [REDACCIÓ WEB] Model: {model_usat} | Titular: {titol_ref}")
    meta["contingut_html"] = normalitzar_toponim_palma((resp2.text or "").strip())

    # Selecció visual de la millor imatge entre totes les candidates dels elements aprovats
    candidates_uniques = []
    hashes_vists = set()
    for it in items_filtrats:
        for im in (it.get("imatges") or []):
            if im["hash"] not in hashes_vists:
                hashes_vists.add(im["hash"])
                candidates_uniques.append(im)

    candidates_uniques.sort(
        key=lambda x: (-x.get("prioritat", 3), x.get("nativa_horitzontal", False), x.get("area_orig", 0)),
        reverse=True,
    )
    millor_img = _triar_millor_imatge_amb_gemini(
        candidates_uniques,
        titol_ref,
        material_redaccio,
    )

    return meta, millor_img


def obtenir_id_categoria_wp(slug):
    slug_net = _norm_ascii(slug or "").replace(" ", "-")
    for candidat in (slug_net, "cultura", "altres"):
        if not candidat:
            continue
        try:
            r = peticio_wp("GET", "/categories", params={"slug": candidat}, timeout=15)
            if r is not None and r.status_code == 200 and r.json():
                return [r.json()[0]["id"]]
        except Exception:
            pass
    try:
        r_all = peticio_wp("GET", "/categories", params={"per_page": 20}, timeout=15)
        if r_all is not None and r_all.status_code == 200:
            cats = [c for c in r_all.json() if c.get("slug") not in ("uncategorized", "sense-categoria")]
            if cats:
                return [cats[0]["id"]]
    except Exception:
        pass
    return []


def obtenir_o_crear_etiquetes(llista_noms):
    ids = []
    for nom in (llista_noms or []):
        nom_net = normalitzar_toponim_palma(str(nom).strip())
        if not nom_net:
            continue
        try:
            r = peticio_wp("GET", "/tags", params={"search": nom_net}, timeout=15)
            if r is not None and r.status_code == 200:
                coincidencies = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
                if coincidencies:
                    ids.append(coincidencies[0]["id"])
                    continue
            r_create = peticio_wp("POST", "/tags", json_data={"name": nom_net}, timeout=15)
            if r_create is not None and r_create.status_code in (200, 201):
                ids.append(r_create.json()["id"])
        except Exception as e:
            print(f"    Avís creant etiqueta '{nom_net}': {e}")
    return list(dict.fromkeys(ids))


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


def disparar_wp_cron():
    try:
        requests.get(WP_CRON_URL, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, timeout=10)
    except Exception:
        pass


def publicar_a_wordpress(article, imatge, font_nom=""):
    titol = normalitzar_toponim_palma(article["titol"].strip())
    metadesc = normalitzar_toponim_palma(article["metadescripcio"].strip())
    contingut = re.sub(r"^```html\s*|\s*```$", "", article["contingut_html"], flags=re.IGNORECASE).strip()
    contingut = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", contingut)

    soup = BeautifulSoup(contingut, "html.parser")
    for h1 in soup.find_all("h1"):
        h1.name = "h2"
    for h_sub in soup.find_all(["h3", "h4"]):
        h_sub.name = "h2"
    for img_tag in soup.find_all(["img", "figure"]):
        img_tag.decompose()
    _eliminar_paragrafs_farciment_institucional(soup)
    contingut = str(soup)

    cat_ids = obtenir_id_categoria_wp(article.get("categoria_slug", "cultura"))
    llista_tags = list(article.get("etiquetes") or [])
    if font_nom and not any(_norm_ascii(font_nom) in _norm_ascii(t) for t in llista_tags):
        llista_tags.append(font_nom)
    tag_ids = obtenir_o_crear_etiquetes(llista_tags)
    print(f"    [CAT/TAGS] Categoria WP IDs: {cat_ids} ({article.get('categoria_slug')}) | Etiquetes IDs: {tag_ids} ({llista_tags})")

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
            print(
                f"    [IMG WP] Pujada correctament (Media ID: {media_id}, {imatge['ample']}x{imatge['alt']} px, "
                f"origen={imatge.get('origen', '?')}): {imatge.get('url', '')[:160]}"
            )
        else:
            codi_m = rm.status_code if rm is not None else "sense resposta"
            print(f"    [IMG WP] Avís error pujant imatge (HTTP {codi_m})")
    else:
        print("    [IMG WP] Cap imatge vàlida trobada a la pàgina d'origen.")

    meta_dict = {
        "_yoast_wpseo_focuskw": normalitzar_toponim_palma(article.get("frase_clau", "")),
        "_yoast_wpseo_metadesc": metadesc,
    }
    if media_id:
        meta_dict["_thumbnail_id"] = str(int(media_id))

    payload = {
        "title": titol,
        "content": contingut,
        "excerpt": metadesc,
        "status": "draft",
        "categories": cat_ids,
        "tags": tag_ids,
        "meta": meta_dict,
    }
    if media_id:
        payload["featured_media"] = int(media_id)

    ev_data = (article.get("esdeveniment_data_iso") or "").replace("-", "")
    ev_hora = article.get("esdeveniment_hora_iso") or ""
    ev_lloc = normalitzar_toponim_palma(article.get("esdeveniment_lloc") or "")
    if ev_data or ev_hora or ev_lloc:
        payload["acf"] = {"data": ev_data, "hora": ev_hora, "lloc": ev_lloc}

    rp = peticio_wp("POST", "/posts", json_data=payload, timeout=30)
    rp.raise_for_status()
    dades = rp.json()
    post_id = dades.get("id")

    featured_actual = dades.get("featured_media") or 0
    if media_id:
        if int(featured_actual) != int(media_id):
            ok = vincular_imatge_a_post(post_id, media_id)
            print(f"    [IMG WP] Vinculació portada post {post_id}: {'OK' if ok else 'Revisar'}")
        else:
            try:
                peticio_wp("POST", f"/media/{int(media_id)}", json_data={"post": int(post_id)}, timeout=15)
            except Exception:
                pass

    if ESTAT_PUBLICACIO != "draft":
        time.sleep(1)
        update_pub = {
            "status": ESTAT_PUBLICACIO,
            "categories": cat_ids,
            "tags": tag_ids,
        }
        if media_id:
            update_pub["featured_media"] = int(media_id)
        r_pub = peticio_wp("POST", f"/posts/{int(post_id)}", json_data=update_pub, timeout=25)
        if r_pub is not None and r_pub.status_code == 200:
            featured_actual = r_pub.json().get("featured_media") or featured_actual
        disparar_wp_cron()

    print(f"  -> Publicada ({ESTAT_PUBLICACIO}): [{titol}] ID {post_id} (Portada: {featured_actual or 'Cap'})")


def executar_vigilancia():
    urls_vistos = carregar_registre_urls()
    set_vistos = set(urls_vistos)
    entrades_wp = obtenir_entrades_recents_wp()
    totes_fonts = construir_llista_fonts()

    print(f"Explorant en paral·lel {len(totes_fonts)} fonts (CAIB, institucions, teatres i 52 ajuntaments de Mallorca)...")

    fonts_amb_novetats = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        futurs = {executor.submit(descobrir_enllacos_nous, f, set_vistos): f for f in totes_fonts}
        for futur in as_completed(futurs):
            font_cfg, noves_urls, thumbs_map, error = futur.result()
            if error:
                print(f"  Avís {font_cfg['nom']}: {error}")
            elif noves_urls:
                print(f"  {font_cfg['nom']}: {len(noves_urls)} enllaç(os) nou(s)")
                fonts_amb_novetats.append((font_cfg, noves_urls, thumbs_map))

    ordre_noms = {f["nom"]: idx for idx, f in enumerate(totes_fonts)}
    fonts_amb_novetats.sort(key=lambda x: ordre_noms.get(x[0]["nom"], 999))

    webs_publicades = 0
    for font_cfg, noves_urls, thumbs_map in fonts_amb_novetats:
        if webs_publicades >= MAX_WEBS_PUBLICAR_PER_TANDA:
            break

        print(f"\nProcessant novetats de: {font_cfg['nom']}")
        items_candidats = []
        claus_tanda = set()
        for url in noves_urls:
            clau = _clau_dedup_url(url)
            if clau in claus_tanda:
                continue
            claus_tanda.add(clau)
            try:
                text_pag, imatges_pag = extreure_contingut_pagina(url, thumb_llistat=thumbs_map.get(url, ""))
                if len(re.findall(r"\b\w+\b", text_pag)) >= 50:
                    items_candidats.append({
                        "url": url,
                        "text": text_pag,
                        "imatges": imatges_pag,
                    })
                urls_vistos.append(url)
                set_vistos.add(url)
            except Exception as e:
                print(f"  Avís llegint {url}: {e}")
            time.sleep(0.5)

        if not items_candidats:
            continue

        try:
            article, imatge_destacada = redactar_article_agrupat_per_web(font_cfg, items_candidats, entrades_wp)
            if article:
                publicar_a_wordpress(article, imatge_destacada, font_nom=font_cfg["nom"])
                entrades_wp.insert(0, article["titol"])
                webs_publicades += 1
        except Exception as e:
            print(f"  Error processant el bloc de {font_cfg['nom']}: {e}")

    desar_registre_urls(urls_vistos)
    print(f"\nVigilància completada. Webs amb novetats culturals publicades en aquesta tanda: {webs_publicades}")


if __name__ == "__main__":
    executar_vigilancia()
