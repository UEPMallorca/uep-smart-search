import os
import re
import json
import time
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse
import urllib3
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from google import genai
from google.genai import types

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

MODELS_CERCA = ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-2.5-pro", "gemini-3.5-pro", "gemini-3-pro-preview", "gemini-3.5-flash", "gemini-3.5-flash-lite"]

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
}

IMATGES_FIXES = {
    "sabado": 74212,
    "domingo": 74213,
    "conciertos_semana": 74214,
    "teatro_semana": 74215,
    "exposiciones_semana": 74216,
    "literatura_semana": 74217,
    "suplement_diumenge": 74224,
}

CATEGORIES_SLUGS = {
    "sabado": ["agenda", "altres", "cultura"],
    "domingo": ["agenda", "altres", "cultura"],
    "conciertos_semana": ["musica"],
    "teatro_semana": ["teatre"],
    "exposiciones_semana": ["exposicions"],
    "literatura_semana": ["literatura"],
    "suplement_diumenge": ["cultura", "agenda", "altres"],
}

PALABRAS_EXCLUIDAS = [
    "eivissa", "ibiza", "formentera", "menorca",
    "maó", "mahón", "mahon", "ciutadella", "alaior", "es mercadal",
    "ferreries", "sant lluís", "sant lluis", "es castell", "es migjorn",
    "sant antoni de portmany", "santa eulària", "santa eularia",
    "sant josep de sa talaia", "sant joan de labritja"
]

TITULOS_IGNORAR = [
    "agenda cultural", "concerts de la setmana", "teatre de la setmana",
    "exposicions de la setmana", "agenda literària", "agenda literaria",
    "presentacions de llibres", "suplement cultural", "esborrany", "borrador"
]

PALABRAS_LITERATURA = [
    "llibre", "llibres", "libro", "libros", "novel·la", "novela",
    "poesia", "poesía", "poemari", "poemario", "assaig", "ensayo",
    "editorial", "edicions", "llibreria", "librería", "escriptor",
    "escriptora", "escritor", "escritora", "literatura", "literari",
    "literària", "literaria", "relats", "relatos", "còmic", "cómic",
    "novel·la gràfica", "novela gráfica", "club de lectura",
    "recital poètic", "recital poético", "rata corner", "quart creixent",
    "drac màgic", "mallorca literària", "lleonard muntaner",
    "documenta balear", "el gall editor", "adia edicions", "nova editorial moll"
]

MESOS_CAT = {
    1: "gener", 2: "febrer", 3: "març", 4: "abril", 5: "maig", 6: "juny",
    7: "juliol", 8: "agost", 9: "setembre", 10: "octubre", 11: "novembre", 12: "desembre"
}

MESOS_ES = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril", 5: "mayo", 6: "junio",
    7: "julio", 8: "agosto", 9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre"
}

# Fonts directes de cartellera teatral per raspat en paral·lel
FONTS_DIRECTES_TEATRE = [
    {
        "nom": "Teatre Principal de Palma",
        "municipi": "Palma",
        "url_llistat": "https://www.teatreprincipal.com/ca/",
        "paraules_url": ["/espectacles/", "/obra/"],
        "ignorar_url": ["/es/", "/en/", "/calendari", "/en-gira", "/guies-de-programaci"],
        "dominis": ["www.teatreprincipal.com", "teatreprincipal.com"],
    },
    {
        "nom": "Teatre Principal d'Inca",
        "municipi": "Inca",
        "url_llistat": "https://teatreprincipalinca.com/ca/temporada/temporada-25-26/",
        "paraules_url": ["/esdeveniment/", "/espectacle/", "/obra/"],
        "ignorar_url": ["/es/", "/cicles/"],
        "dominis": ["teatreprincipalinca.com", "www.teatreprincipalinca.com"],
    },
    {
        "nom": "Teatre de Manacor",
        "municipi": "Manacor",
        "url_llistat": "https://teatredemanacor.koobin.cat/",
        "paraules_url": ["/ca/"],
        "ignorar_url": [
            "galetes", "paquets", "zona-personal", "abonament",
            "ident_unica", "avis-legal", "privacitat", "condicions"
        ],
        "dominis": ["teatredemanacor.koobin.cat", "teatredemanacor.cat", "www.teatredemanacor.cat"],
    },
    {
        "nom": "Auditòrium de Palma",
        "municipi": "Palma",
        "url_llistat": "https://auditoriumpalma.com/es/espectaculos/",
        "paraules_url": ["/espectaculos/", "/espectacles/"],
        "ignorar_url": ["/page/", "/categoria/", "/tag/"],
        "dominis": ["auditoriumpalma.com", "www.auditoriumpalma.com"],
    },
    {
        "nom": "Trui Teatre",
        "municipi": "Palma",
        "url_llistat": "https://truiteatre.es/eventos/",
        "paraules_url": ["/evento/", "/eventos/"],
        "ignorar_url": ["/categoria/", "/page/"],
        "dominis": ["truiteatre.es", "www.truiteatre.es"],
    },
    {
        "nom": "Teatre del Mar",
        "municipi": "Palma",
        "url_llistat": "https://www.teatredelmar.com/ca",
        "paraules_url": ["/espectacle", "/programacio", "/ca/"],
        "ignorar_url": ["/es/", "/en/", "galetes", "privacitat", "avis-legal", "zona-personal"],
        "dominis": ["www.teatredelmar.com", "teatredelmar.com", "teatredelmar.koobin.com"],
    },
    {
        "nom": "Teatre Municipal Xesc Forteza",
        "municipi": "Palma",
        "url_llistat": "https://cultura.palma.es/-/teatre-municipal-xesc-forteza/ca/",
        "paraules_url": ["/teatre-municipal-xesc-forteza", "/espectacle", "/agenda", "/content/"],
        "ignorar_url": ["/es/", "avis-legal", "privacitat"],
        "dominis": ["cultura.palma.es"],
    },
    {
        "nom": "Teatre Municipal Mar i Terra",
        "municipi": "Palma",
        "url_llistat": "https://cultura.palma.es/teatre-mar-i-terra",
        "paraules_url": ["/teatre-mar-i-terra", "/maruja-alfaro", "/espectacle", "/agenda", "/content/"],
        "ignorar_url": ["/es/", "avis-legal", "privacitat"],
        "dominis": ["cultura.palma.es"],
    },
    {
        "nom": "Teatre Municipal Catalina Valls",
        "municipi": "Palma",
        "url_llistat": "https://cultura.palma.es/-/teatre-municipal-catalina-valls-passeig-mallorca-/ca/",
        "paraules_url": ["/teatre-municipal-catalina-valls", "/espectacle", "/agenda", "/content/"],
        "ignorar_url": ["/es/", "avis-legal", "privacitat"],
        "dominis": ["cultura.palma.es"],
    },
    {
        "nom": "Auditori d'Alcúdia",
        "municipi": "Alcúdia",
        "url_llistat": "https://www.auditorialcudia.net/programacio",
        "paraules_url": ["/"],
        "ignorar_url": ["/el-meu-compte", "/crear-compte", "/accedir", "/actualitat", "/l-auditori", "cookies", "legal"],
        "dominis": ["www.auditorialcudia.net", "auditorialcudia.net"],
    },
    {
        "nom": "Auditòrium Sa Màniga",
        "municipi": "Sant Llorenç des Cardassar (Cala Millor)",
        "url_llistat": "https://www.samaniga.es/es/activitats",
        "paraules_url": ["/activitats/", "/activitat/", "/espectacle/"],
        "ignorar_url": ["cookies", "legal", "privacidad"],
        "dominis": ["www.samaniga.es", "samaniga.es"],
    },
]

SALAS_MUSICA_PALMA = [
    "Es Gremi", "Auditorium de Palma (auditoriumpalma.com/ca/)", "Trui Teatre",
    "Teatre Principal de Palma", "Teatre Xesc Forteza",
    "Jazz Voyeur Club", "La Movida Cafe Concierto", "CaixaForum Palma",
    "Conservatori Superior de Música"
]

SALAS_MUSICA_PART_FORANA = [
    "Factoria de So (Santa Maria)", "Auditori d'Alcúdia", "Teatre de Manacor (teatredemanacor.koobin.cat)",
    "Teatre Principal d'Inca", "Teatre de Lloseta", "Auditori de Porreres",
    "Auditori Sa Màniga (Cala Millor)", "Teatre d'Artà", "Teatre de Petra",
    "Espai 36 (Sant Llorenç)"
]

SALAS_TEATRO_PALMA = [
    "Teatre Principal de Palma (teatreprincipal.com/ca/)",
    "Teatre del Mar (teatredelmar.com/ca)",
    "Auditorium de Palma (auditoriumpalma.com/es/espectaculos/)",
    "Teatre Xesc Forteza (cultura.palma.es)",
    "Teatre Mar i Terra (cultura.palma.es)",
    "Teatre Municipal Catalina Valls (cultura.palma.es)",
    "Teatre Sans (teatresans.com)",
    "Trui Teatre (truiteatre.es/eventos/)",
    "Sala Assaig"
]

SALAS_TEATRO_PART_FORANA = [
    "Teatre de Manacor (teatredemanacor.koobin.cat)",
    "Teatre Principal d'Inca (teatreprincipalinca.com/ca/temporada/temporada-25-26/)",
    "Teatre de Lloseta",
    "Teatre d'Artà (teatredarta.cat)",
    "Auditori d'Alcúdia (auditorialcudia.net/programacio)",
    "Auditori de Porreres",
    "Auditori Sa Màniga (Cala Millor)",
    "Teatre de Petra",
    "Teatre de Capdepera",
    "Auditori de Peguera",
    "Teatre Sa Teulera (Andratx)"
]

MUSEUS_EXPOSICIONS_PALMA = [
    "Es Baluard Museu", "Casal Solleric", "Fundació Miró Mallorca",
    "CaixaForum Palma", "Museu Fundación Juan March", "La Misericòrdia",
    "Centre de Cultura Sa Nostra", "Museu de Mallorca"
]

GALERIES_ART_PALMA = [
    "Art Palma Contemporani (artpalmacontemporani.com)",
    "Galeria Pelaires", "Galeria Kewenig", "Galeria Baró",
    "6a Taller i Galeria", "Pep Llabrés", "ABA ART",
    "Galería Reus", "Xavier Fiol", "Galería Fermay",
    "Florit / Florit", "BALAZSI", "LA BIBI GALLERY", "a66Gallery"
]

SALAS_EXPOSICIONS_PART_FORANA = [
    "CCA Andratx (ccandratx.eu)", "Museu Sa Bassa Blanca (Alcúdia)",
    "Fundació Toni Catany (Llucmajor)", "Casal de Cultura Can Gelabert (Binissalem)",
    "Galeria Maior (Pollença)", "Museu d'Art Contemporani de sa Pobla (Can Planes)",
    "Claustre de Sant Domingo (Pollença)", "Museu d'Història de Manacor",
    "Fundació Coll Bardolet (Valldemossa)"
]

LLIBRERIES_I_CENTRES_PALMA = [
    "Rata Corner (ratacorner.com)", "Llibreria Quart Creixent (quartcreixent.es)",
    "Llibreria Drac Màgic (llibreriadracmagic.com)", "Llibreria Embat",
    "Ínsula Literària", "Literanta", "La Biblioteca de Babel", "Finis Africae",
    "Ámbito Cultural El Corte Inglés Palma", "Can Alcover (OCB)",
    "Biblioteca Pública de Palma Can Sales", "Biblioteques de Palma (Bibliopalma)"
]

ESPAIS_LITERATURA_PART_FORANA = [
    "Fundació Mallorca Literària (mallorcaliteraria.cat)",
    "Casa Museu Llorenç Villalonga (Binissalem)", "Museu de la Paraula (Sant Joan)",
    "Casa Blai Bonet (Santanyí)", "Institució Pública Antoni M. Alcover (Manacor)",
    "Llibreria Món de Llibres (Manacor)", "Casal de Cultura Can Gelabert (Binissalem)",
    "Biblioteques municipals d'Inca, Manacor, Pollença, Sóller, Felanitx i Alcúdia"
]

EDITORIALS_MALLORCA = [
    "Lleonard Muntaner Editor", "Documenta Balear", "Nova Editorial Moll",
    "AdiA Edicions", "El Gall Editor", "Ensiola Editorial", "Editorial Sloper",
    "Gremi de Llibreters de Mallorca"
]

ESPAIS_AGENDA_PALMA = [
    "Teatre Principal de Palma", "Auditorium de Palma (auditoriumpalma.com/ca/)",
    "Teatre del Mar", "Es Gremi", "Teatre Xesc Forteza", "Teatre Mar i Terra",
    "Es Baluard", "Casal Solleric", "CaixaForum Palma", "Fundació Miró Mallorca",
    "Art Palma Contemporani", "PalmaCultura", "CineCiutat", "La Misericòrdia"
]

ESPAIS_AGENDA_PART_FORANA = [
    "Teatre de Manacor (teatredemanacor.koobin.cat)", "Teatre Principal d'Inca",
    "Auditori d'Alcúdia", "Teatre de Lloseta", "Teatre d'Artà",
    "Auditori de Porreres", "Auditori Sa Màniga (Cala Millor)",
    "Factoria de So (Santa Maria)", "CCA Andratx (ccandratx.eu)", "Auditori de Peguera"
]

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
)

_CACHE_CATEGORIES = {}


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def peticio_wp(metode, ruta, params=None, json_data=None, timeout=(20, 45)):
    headers = {"User-Agent": BROWSER_HEADERS["User-Agent"]}
    endpoints = [f"{WP_BASE_URL}{ruta}", f"{WP_ALT_BASE_URL}{ruta}"]
    ultim_error = None

    for endpoint in endpoints:
        for intent in range(4):
            try:
                r = requests.request(
                    method=metode,
                    url=endpoint,
                    headers=headers,
                    params=params,
                    json=json_data,
                    auth=WP_AUTH,
                    timeout=timeout,
                )
                if r.status_code == 429:
                    espera = min(max(int(r.headers.get("Retry-After", 12 * (intent + 1))), 8), 40)
                    print(f"Avís límit temporal WP (429) a {ruta}. Esperant {espera}s...")
                    ultim_error = RuntimeError(f"HTTP 429 a {endpoint}")
                    time.sleep(espera)
                    continue
                if r.status_code >= 500:
                    ultim_error = RuntimeError(f"HTTP {r.status_code} a {endpoint}")
                    time.sleep(4 * (intent + 1))
                    continue
                return r
            except Exception as e:
                ultim_error = e
                espera = 4 * (intent + 1)
                print(f"Avís connexió WP ({intent + 1}/4) a {ruta}: {e}. Reintentant en {espera}s...")
                time.sleep(espera)
    if ultim_error:
        raise ultim_error
    return None


def generar_amb_fallback(client, models, contents, config):
    ultim_error = None
    for model_name in models:
        try:
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config
            )
        except Exception as e:
            if "404" in str(e) or "NOT_FOUND" in str(e) or "503" in str(e) or "UNAVAILABLE" in str(e):
                print(f"Avís: el model {model_name} no està disponible, provant següent opció...")
                ultim_error = e
                continue
            raise
    raise ultim_error


def dividir_en_blocs(llista, mida=3):
    return [llista[i:i + mida] for i in range(0, len(llista), mida)]


def es_de_mallorca(evento):
    texto = f"{evento.get('titol', '')} {evento.get('resum', '')} {evento.get('enllac', '')}".lower()
    return not any(re.search(rf"\b{re.escape(p)}\b", texto) for p in PALABRAS_EXCLUIDAS)


def es_de_literatura(evento):
    texto = f"{evento.get('titol', '')} {evento.get('resum', '')}".lower()
    return any(p in texto for p in PALABRAS_LITERATURA)


def es_agenda_previa(evento):
    titulo = evento.get("titol", "").lower()
    return any(t in titulo for t in TITULOS_IGNORAR)


def coincide_fecha(evento, fechas_objetivo):
    texto = f"{evento.get('titol', '')} {evento.get('resum', '')}".lower()
    for f in fechas_objetivo:
        mes_cat = MESOS_CAT[f.month]
        mes_es = MESOS_ES[f.month]
        prep = "d'" if f.month in (4, 8, 10) else "de "
        patrones = [
            f.strftime("%d/%m/%Y"),
            f.strftime("%d/%m"),
            f.strftime("%Y-%m-%d"),
            f"{f.day} {prep}{mes_cat}",
            f"{f.day:02d} {prep}{mes_cat}",
            f"{f.day} de {mes_cat}",
            f"{f.day} {mes_cat}",
            f"{f.day} {mes_cat[:3]}",
            f"{f.day} de {mes_es}",
            f"{f.day:02d} de {mes_es}"
        ]
        if any(re.search(rf"(?<!\d){re.escape(p)}(?!\d)", texto) for p in patrones):
            return True
    return False


def _url_fora_finestra(url, fechas_objetivo):
    if not fechas_objetivo:
        return False
    m = re.search(r"(?:^|[-_/])(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[-_/]|$)", url)
    if not m:
        return False
    try:
        data_url = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        inici = fechas_objetivo[0].date()
        fi = fechas_objetivo[-1].date()
        return data_url < inici or data_url > fi
    except ValueError:
        return False


def _peticio_get_segura(url, timeout=(12, 20)):
    for intent in range(2):
        try:
            try:
                return requests.get(url, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True, verify=True)
            except requests.exceptions.SSLError:
                return requests.get(url, headers=BROWSER_HEADERS, timeout=timeout, allow_redirects=True, verify=False)
        except Exception:
            if intent == 0:
                time.sleep(1.5)
            else:
                raise


def extraer_ficha_web(url, max_chars=3200):
    if not url:
        return ""
    try:
        r = _peticio_get_segura(url, timeout=(12, 20))
        if r.status_code != 200:
            print(f"Avís HTTP {r.status_code} en {url}")
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form", "dialog"]):
            tag.decompose()
        for soroll in soup.select(
            "[class*='cookie'], [id*='cookie'], [class*='gdpr'], [id*='gdpr'], "
            "[class*='legal-notice'], [class*='avis-legal'], [role='dialog'], "
            "[class*='sidebar'], [class*='related']"
        ):
            soroll.decompose()

        contenedor = None
        for sel in (".espectacle", ".ficha", ".show-detail", ".asset-full-content", "article", "main", ".entry-content"):
            cand = soup.select_one(sel)
            if cand and len(cand.get_text(strip=True)) > 120:
                contenedor = cand
                break
        contenedor = contenedor or soup.body or soup

        texto = contenedor.get_text(separator="\n", strip=True)
        lineas = [l.strip() for l in texto.splitlines() if len(l.strip()) > 2]
        return "\n".join(lineas)[:max_chars]
    except Exception as e:
        print(f"Error llegint {url}: {e}")
        return ""


def _raspar_una_sala_teatre(sala_cfg, fechas_objetivo):
    url_base = sala_cfg["url_llistat"]
    dominis_ok = {d.lower() for d in sala_cfg.get("dominis", [])}
    filtres = [p.lower() for p in sala_cfg.get("paraules_url", [])]
    ignorar = [p.lower() for p in sala_cfg.get("ignorar_url", [])]

    try:
        r = _peticio_get_segura(url_base, timeout=(12, 20))
        if r.status_code != 200:
            return sala_cfg, ""

        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "noscript", "dialog"]):
            tag.decompose()
        for soroll in soup.select("[class*='cookie'], [id*='cookie'], [class*='gdpr'], [role='dialog']"):
            soroll.decompose()

        text_llistat = "\n".join(
            l.strip() for l in soup.get_text("\n", strip=True).splitlines() if len(l.strip()) > 2
        )[:6000]

        enllacos = []
        for a in soup.find_all("a", href=True):
            href_abs = urljoin(url_base, a["href"].strip()).split("#")[0]
            low = href_abs.lower()
            if not href_abs.startswith(("http://", "https://")):
                continue
            if urlparse(href_abs).netloc.lower() not in dominis_ok:
                continue
            if href_abs.rstrip("/") == url_base.rstrip("/"):
                continue
            if any(bad in low for bad in ignorar):
                continue
            if filtres and not any(f in low for f in filtres):
                continue
            if _url_fora_finestra(href_abs, fechas_objetivo):
                continue
            if href_abs not in enllacos:
                enllacos.append(href_abs)

        fitxes_txt = []
        for url_fitxa in enllacos[:14]:
            txt = extraer_ficha_web(url_fitxa, max_chars=2600)
            if len(txt) >= 100:
                fitxes_txt.append(f"[FITXA OFICIAL: {url_fitxa}]\n{txt}")
            time.sleep(0.3)

        if fitxes_txt:
            return sala_cfg, "\n\n".join(fitxes_txt)
        if len(text_llistat) > 180:
            return sala_cfg, f"[CARTELLERA GENERAL: {url_base}]\n{text_llistat}"
        return sala_cfg, ""
    except Exception as e:
        print(f"  Avís cartellera teatre {sala_cfg['nom']}: {str(e)[:60]}")
        return sala_cfg, ""


def extreure_cartelleres_teatre_directes(fechas_objetivo):
    print(f"Explorant en paral·lel {len(FONTS_DIRECTES_TEATRE)} cartelleres teatrals directes...")
    blocs = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        futurs = {executor.submit(_raspar_una_sala_teatre, s, fechas_objetivo): s for s in FONTS_DIRECTES_TEATRE}
        for futur in as_completed(futurs):
            sala_cfg, contingut = futur.result()
            if contingut:
                print(f"  -> {sala_cfg['nom']} ({sala_cfg['municipi']}): OK ({len(contingut)} caràcters)")
                blocs.append(f"=== SALA TEATRAL: {sala_cfg['nom']} ({sala_cfg['municipi']}) | WEB: {sala_cfg['url_llistat']} ===\n{contingut}")
    return "\n\n".join(blocs)


def extreure_cartelleres_directes(tipo, fechas_objetivo):
    if tipo == "literatura_semana":
        fonts = [
            ("FUNDACIÓ MALLORCA LITERÀRIA (web oficial: https://www.mallorcaliteraria.cat/ca/agenda)", "https://www.mallorcaliteraria.cat/ca/agenda"),
        ]
    else:
        fonts = [
            ("AUDITORIUM DE PALMA (web oficial: https://auditoriumpalma.com/ca/)", "https://auditoriumpalma.com/ca/"),
            ("YOUTHING (només dades objectives, PROHIBIT citar o enllaçar youthing.es)", "https://youthing.es/"),
        ]
        if tipo in ("sabado", "domingo", "suplement_diumenge"):
            fonts.append(("FUNDACIÓ MALLORCA LITERÀRIA (web oficial: https://www.mallorcaliteraria.cat/ca/agenda)", "https://www.mallorcaliteraria.cat/ca/agenda"))

    blocs = []
    for nom, url in fonts:
        print(f"Llegint cartellera directa: {url}")
        text = extraer_ficha_web(url, max_chars=9000)
        if text:
            print(f"  -> OK ({len(text)} caràcters). Mostra: {text[:150].replace(chr(10), ' ')}")
            blocs.append(f"=== CARTELLERA DIRECTA: {nom} ===\n{text}")
        else:
            print(f"  -> BUIT: no s'ha pogut llegir text directe de {url}")

    if tipo in ("teatro_semana", "sabado", "domingo", "suplement_diumenge"):
        bloc_teatres = extreure_cartelleres_teatre_directes(fechas_objetivo)
        if bloc_teatres:
            blocs.append(bloc_teatres)

    return "\n\n".join(blocs)


def limpiar_y_formatear_html(html):
    html = normalitzar_toponim_palma(html)
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\s*\[\d+(?:[\.,\s]+\d+)*\]", "", html)
    soup = BeautifulSoup(html, "html.parser")
    for p in list(soup.find_all("p")):
        text_p = p.get_text(" ", strip=True)
        if text_p and len(text_p) <= 220 and any(patro.search(text_p) for patro in PATRONS_FARCIMENT_INSTITUCIONAL):
            p.decompose()
    for a in soup.find_all("a"):
        a["target"] = "_blank"
        a["rel"] = "noopener noreferrer"
    return str(soup)


def configurar_formato(tipo):
    hoy = datetime.now()
    if tipo == "sabado":
        dias = (5 - hoy.weekday()) % 7
        f = hoy + timedelta(days=dias)
        return (
            f"Agenda cultural del dissabte {f.strftime('%d/%m/%Y')} a Mallorca",
            f"Redacta una agenda cultural molt extensa, rica i detallada per al dissabte {f.strftime('%d/%m/%Y')} a Mallorca. Descarta qualsevol acte que no tingui lloc aquell dia (llevat d'exposicions vigents aquell dissabte).",
            [f]
        )
    elif tipo == "domingo":
        dias = (6 - hoy.weekday()) % 7
        f = hoy + timedelta(days=dias)
        return (
            f"Agenda cultural del diumenge {f.strftime('%d/%m/%Y')} a Mallorca",
            f"Redacta una agenda cultural molt extensa, rica i detallada per al diumenge {f.strftime('%d/%m/%Y')} a Mallorca. Descarta qualsevol acte que no tingui lloc aquell dia (llevat d'exposicions vigents aquell diumenge).",
            [f]
        )
    elif tipo == "conciertos_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Concerts de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona ÚNICAMENT concerts i música en directe entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. Descarta teatre i altres disciplines.",
            fechas
        )
    elif tipo == "teatro_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Teatre de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona ÚNICAMENT arts escèniques (teatre de text, dansa, circ, teatre familiar, musical teatral i monòlegs escènics) amb funció confirmada entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. DESCARTA ESTRICTAMENT concerts de música, tributs musicals, gales esportives i funcions fora d'aquests 7 dies (com les de 2027).",
            fechas
        )
    elif tipo == "exposiciones_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Exposicions de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona ÚNICAMENT exposicions d'art, fotografia, escultura i inauguracions vigents o que obrin portes a Mallorca entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. Descarta concerts, teatre i qualsevol espai de Menorca o Eivissa.",
            fechas
        )
    elif tipo == "literatura_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Presentacions de llibres i agenda literària a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona EXCLUSIVAMENT presentacions de llibres, signatures d'autors, recitals poètics, clubs de lectura i xerrades literàries a Mallorca entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}, i afegeix al final un bloc <h2> amb els darrers llibres recomanats o ressenyats a UEP! Mallorca (els elements marcats com a RECOMANACIÓ LITERÀRIA). DESCARTA RADICALMENT qualsevol obra de teatre, concert o acte anterior a avui ({fechas[0].strftime('%d/%m/%Y')}).",
            fechas
        )
    elif tipo == "suplement_diumenge":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Suplement cultural de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Redacta un suplement cultural setmanal complet per a Mallorca entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')} estructurat obligatòriament en aquests 4 blocs <h2>: 1) Avanç destacat de la setmana (les cites principals de música, teatre, art i llibres), 2) Fires, mercats i cultura popular (fires als pobles, ball de bot, xeremiers, glosa i festes tradicionals), 3) Cultura en família (teatre infantil, contacontes a biblioteques i tallers per a infants) i 4) Convocatòries, premis i beques culturals obertes a les Illes Balears.",
            fechas
        )
    raise ValueError("Tipus no vàlid")


def obtenir_id_categoria_wp(slug):
    if slug in _CACHE_CATEGORIES:
        return _CACHE_CATEGORIES[slug]
    try:
        r = peticio_wp("GET", "/categories", params={"slug": slug}, timeout=(15, 30))
        if r is not None and r.status_code == 200 and r.json():
            cat_id = r.json()[0]["id"]
            _CACHE_CATEGORIES[slug] = cat_id
            return cat_id
    except Exception as e:
        print(f"Avís obtenint ID de categoria '{slug}': {e}")
    return None


def obtenir_categoria_publicacio(tipo):
    for slug in CATEGORIES_SLUGS.get(tipo, ["altres"]):
        cat_id = obtenir_id_categoria_wp(slug)
        if cat_id:
            print(f"Categoria de publicació assignada: '{slug}' (ID {cat_id})")
            return [cat_id]
    return []


def obtenir_o_crear_etiquetes(llista_noms):
    ids = []
    for nom in llista_noms:
        nom_net = normalitzar_toponim_palma(nom.strip())
        if not nom_net:
            continue
        try:
            r = peticio_wp("GET", "/tags", params={"search": nom_net}, timeout=(15, 30))
            if r is not None and r.status_code == 200:
                coincidencies = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
                if coincidencies:
                    ids.append(coincidencies[0]["id"])
                    continue
            r_create = peticio_wp("POST", "/tags", json_data={"name": nom_net}, timeout=(15, 30))
            if r_create is not None and r_create.status_code in (200, 201):
                ids.append(r_create.json()["id"])
        except Exception as e:
            print(f"Avís gestionant etiqueta '{nom_net}': {e}")
    return list(dict.fromkeys(ids))


def cargar_noticias_recientes_wp(fechas_objetivo, tipo):
    """Consulta directament les categories corresponents de uepmallorca.app via API de WordPress."""
    mapa_categories = {
        "exposiciones_semana": [("exposicions", 90, False)],
        "teatro_semana": [("teatre", 45, True)],
        "conciertos_semana": [("musica", 45, True)],
        "literatura_semana": [("literatura", 30, False)],
        "sabado": [("teatre", 45, True), ("musica", 45, True), ("literatura", 30, True), ("exposicions", 90, False)],
        "domingo": [("teatre", 45, True), ("musica", 45, True), ("literatura", 30, True), ("exposicions", 90, False)],
        "suplement_diumenge": [("teatre", 30, True), ("musica", 30, True), ("literatura", 30, False), ("exposicions", 60, False)],
    }

    enriquecidos_wp = []
    urls_vistes = set()

    for slug, dies_enrere, exigir_data in mapa_categories.get(tipo, []):
        time.sleep(1.5)
        cat_id = obtenir_id_categoria_wp(slug)
        if not cat_id:
            print(f"Avís: no s'ha trobat la categoria WP '{slug}'.")
            continue

        data_limit = (datetime.now() - timedelta(days=dies_enrere)).strftime("%Y-%m-%dT00:00:00")
        params = {
            "categories": cat_id,
            "per_page": 35,
            "status": "publish",
            "orderby": "date",
            "order": "desc",
            "after": data_limit,
            "_fields": "id,date,title,content,link",
        }
        try:
            r = peticio_wp("GET", "/posts", params=params, timeout=(20, 40))
            if r is None or r.status_code != 200:
                codi = r.status_code if r is not None else "sense resposta"
                print(f"Avís llegint categoria '{slug}' (status {codi}).")
                continue

            posts = r.json()
            print(f"Categoria WP '{slug}' (ID {cat_id}): {len(posts)} posts trobats en els darrers {dies_enrere} dies.")

            for post in posts:
                enllac = post.get("link", "")
                if enllac and enllac.rstrip("/") in urls_vistes:
                    continue

                titol = BeautifulSoup(post.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                contingut_html = post.get("content", {}).get("rendered", "")
                texto_completo = BeautifulSoup(contingut_html, "html.parser").get_text(separator="\n", strip=True)
                candidato = {"titol": titol, "resum": texto_completo, "enllac": enllac}

                if es_agenda_previa(candidato) or not es_de_mallorca(candidato):
                    continue

                coincideix = coincide_fecha(candidato, fechas_objetivo)
                if exigir_data and not coincideix:
                    continue

                if enllac:
                    urls_vistes.add(enllac.rstrip("/"))

                if tipo == "literatura_semana" and not coincideix:
                    origen = "RECOMANACIÓ LITERÀRIA (uepmallorca.app/category/literatura)"
                else:
                    origen = f"NOTÍCIA UEP! [{slug}] (uepmallorca.app)"

                print(f"  -> Afegit [{origen}]: {titol}")
                enriquecidos_wp.append({
                    "origen": origen,
                    "titol": titol,
                    "resum": texto_completo[:400],
                    "enllac": enllac,
                    "fitxa_completa": texto_completo[:3000]
                })
        except Exception as e:
            print(f"Avís llegint categoria '{slug}' de WP: {e}")

    return enriquecidos_wp


def cargar_eventos_enriquecidos(fechas_objetivo, tipo):
    enriquecidos = cargar_noticias_recientes_wp(fechas_objetivo, tipo)
    urls_vistes = {ev["enllac"].rstrip("/") for ev in enriquecidos if ev.get("enllac")}

    try:
        with open("hemeroteca_vectors.json", "r", encoding="utf-8") as f:
            datos = json.load(f)
    except FileNotFoundError:
        datos = []

    if tipo == "literatura_semana":
        entradas = []
        noticias = [
            a for a in datos
            if a.get("tipus") != "entrada"
            and not es_agenda_previa(a)
            and es_de_mallorca(a)
            and es_de_literatura(a)
            and coincide_fecha(a, fechas_objetivo)
        ]
    else:
        entradas = [
            a for a in datos
            if a.get("tipus") == "entrada" and es_de_mallorca(a) and coincide_fecha(a, fechas_objetivo)
        ]
        noticias = [
            a for a in datos
            if a.get("tipus") != "entrada"
            and not es_agenda_previa(a)
            and es_de_mallorca(a)
            and coincide_fecha(a, fechas_objetivo)
        ]

    seleccion = entradas[:35] + noticias[:25]

    for ev in seleccion:
        enllac = ev.get("enllac", "")
        if enllac and enllac.rstrip("/") in urls_vistes:
            continue
        if enllac:
            urls_vistes.add(enllac.rstrip("/"))

        es_taquilla = ev.get("tipus") == "entrada" or "entradas.uepmallorca.app" in enllac
        origen = "TAQUILLA (entradas.uepmallorca.app)" if es_taquilla else "NOTÍCIA (uepmallorca.app)"

        if es_taquilla:
            print(f"Llegint [{origen}]: {ev.get('titol')} -> {enllac}")
            texto_web = extraer_ficha_web(enllac)
            time.sleep(0.3)
        else:
            # Evitar ràfegues de connexions HTTP contra uepmallorca.app; usar el resum ja indexat
            texto_web = ev.get("resum", "")

        enriquecidos.append({
            "origen": origen,
            "titol": ev.get("titol", ""),
            "resum": ev.get("resum", ""),
            "enllac": enllac,
            "fitxa_completa": texto_web
        })

    print(f"Total elements UEP! carregats (categories WP + taquilla): {len(enriquecidos)}")
    return enriquecidos


def _fer_cerca_bloc(client, disciplina, rang_dates, fechas_objetivo, zona, llista_sales, nomes_literatura=False, es_convocatoria=False, nomes_teatre=False):
    salas_str = ", ".join(llista_sales)
    avui_str = datetime.now().strftime("%d/%m/%Y")
    any_actual = fechas_objetivo[0].year
    dies_permesos = ", ".join(f.strftime("%d/%m/%Y") for f in fechas_objetivo)

    restriccio_extra = ""
    if nomes_literatura:
        restriccio_extra = """
FILTRE LITERARI ESTRICTE:
- Cerca EXCLUSIVAMENT presentacions de llibres, signatures d'autors, recitals poètics, clubs de lectura i xerrades sobre llibres.
- PROHIBIT incloure obres de teatre, concerts, exposicions d'art o altres actes culturals.
"""
    elif nomes_teatre:
        restriccio_extra = """
FILTRE ESCÈNIC ESTRICTE:
- Cerca EXCLUSIVAMENT teatre de text, dansa, circ escènic, teatre familiar, musical teatral i monòlegs d'humor.
- PROHIBIT incloure concerts de música pop/rock/tributs, recitals simfònics o gales no teatrals encara que se celebrin en un teatre o auditori.
"""

    if es_convocatoria:
        regla_dates = f"""
REGLA CRÍTICA DE DATES:
- Cerca convocatòries, premis culturals, certàmens literaris o d'arts visuals i beques de Mallorca i les Illes Balears amb termini d'inscripció OBERT a partir d'avui ({avui_str}).
- DESCARTA qualsevol convocatòria ja tancada o d'anys anteriors ({any_actual - 1}, {any_actual - 2}, etc.).
"""
    else:
        regla_dates = f"""
REGLA CRÍTICA DE DATES:
- Només són vàlids els actes dins aquestes dates exactes: {dies_permesos}.
- DESCARTA qualsevol acte anterior a {avui_str}, posterior a {fechas_objetivo[-1].strftime('%d/%m/%Y')} (mai funcions de 2027) o d'anys anteriors ({any_actual - 1}, {any_actual - 2}, etc.).
- Descarta qualsevol acte d'Eivissa, Menorca o Formentera.
"""

    prompt_cerca = f"""
AVUI ÉS {avui_str}.
Cerca a Google la programació FUTURA I CONFIRMADA de {disciplina} per a CADA UN d'aquests àmbits o espais concrets de Mallorca ({zona}) {rang_dates}:
{salas_str}
{restriccio_extra}
{regla_dates}
REGLA DE FONTS:
- Revisa específicament cada punt de la llista.
- PROHIBIT citar o enllaçar altres mitjans o portals externs (mai youthing.es, bonart.cat, diariodemallorca, ultimahora, dbalears, arabalears, mallorcadiario, artsmallorca, etc.).
- Escriu sempre "Palma" (mai "Palma de Mallorca").

Per a CADA espectacle, acte o convocatòria confirmada, dona una fitxa extensa amb:
- Títol complet, autor/a, director/a, entitat convocant o companyia/artista.
- Data exacta amb any ({any_actual}) i hora (o termini d'inscripció).
- Sala/espai, municipi i preu o dotació si consta.
- Sinopsi, programa o descripció detallada de 3-4 frases.

Si d'algun punt concret no hi ha programació confirmada, no t'inventis res.
"""
    print(f"Cercant amb Gemini [{zona}] -> {salas_str}")
    response = generar_amb_fallback(
        client,
        MODELS_CERCA,
        prompt_cerca,
        types.GenerateContentConfig(
            tools=[{"google_search": {}}],
            temperature=0.2,
            max_output_tokens=8192,
        )
    )
    time.sleep(2)
    return response.text or ""


def _fer_cerca_zona(client, disciplina, rang_dates, fechas_objetivo, zona, llista_sales, nomes_literatura=False, mida_bloc=3, es_convocatoria=False, nomes_teatre=False):
    resultats = []
    for bloc in dividir_en_blocs(llista_sales, mida=mida_bloc):
        res = _fer_cerca_bloc(
            client, disciplina, rang_dates, fechas_objetivo, zona, bloc,
            nomes_literatura=nomes_literatura, es_convocatoria=es_convocatoria, nomes_teatre=nomes_teatre
        )
        if res:
            resultats.append(res)
    return "\n\n".join(resultats)


def cercar_agenda_externa(client, tipo, fechas_objetivo):
    if len(fechas_objetivo) == 1:
        rang_dates = f"el dia {fechas_objetivo[0].strftime('%d/%m/%Y')}"
    else:
        rang_dates = f"entre el {fechas_objetivo[0].strftime('%d/%m/%Y')} i el {fechas_objetivo[-1].strftime('%d/%m/%Y')}"

    cartelleres_directes = extreure_cartelleres_directes(tipo, fechas_objetivo)

    if tipo == "suplement_diumenge":
        d_destacats = _fer_cerca_bloc(
            client,
            "principals estrenes i cites destacades de teatre, concerts, exposicions i literatura",
            rang_dates, fechas_objetivo, "Avanç destacat Mallorca",
            ["Teatre Principal de Palma", "Auditorium de Palma", "Es Baluard Museu", "Es Gremi", "Teatre de Manacor", "Teatre Principal d'Inca"]
        )
        d_fires = _fer_cerca_bloc(
            client,
            "fires als pobles de Mallorca, mercats artesanals, mostres gastronòmiques, ball de bot, xeremiers, glosa i festes populars",
            rang_dates, fechas_objetivo, "Fires i cultura popular Mallorca",
            ["Fires i festes populars als municipis de Mallorca", "Ball de bot, xeremiers i glosa a Mallorca", "Mercats artesanals i fires tradicionals de Mallorca"]
        )
        d_familia = _fer_cerca_bloc(
            client,
            "teatre infantil i familiar, contacontes a biblioteques, tallers infantils a museus i activitats culturals per a famílies",
            rang_dates, fechas_objetivo, "Cultura en família Mallorca",
            ["Biblioteques de Palma i biblioteques municipals de Mallorca", "CaixaForum Palma, Es Baluard i Fundació Miró Mallorca (tallers familiars)", "Teatre Principal de Palma, Teatre del Mar i Auditori d'Alcúdia (programació familiar)"]
        )
        d_convocatories = _fer_cerca_bloc(
            client,
            "convocatòries culturals, premis literaris, certàmens d'arts visuals, residències artístiques i beques de creació",
            "amb termini obert", fechas_objetivo, "Convocatòries i premis Illes Balears",
            ["Premis literaris i certàmens culturals a Mallorca i Illes Balears", "Beques, residències artístiques i convocatòries d'arts visuals (Consell de Mallorca, Govern Balear, ajuntaments, fundacions)"],
            es_convocatoria=True
        )
        return (
            f"--- CARTELLERES DIRECTES ---\n{cartelleres_directes}\n\n"
            f"--- BLOC 1: AVANÇ DESTACAT DE LA SETMANA ---\n{d_destacats}\n\n"
            f"--- BLOC 2: FIRES, MERCATS I CULTURA POPULAR ---\n{d_fires}\n\n"
            f"--- BLOC 3: CULTURA EN FAMÍLIA ---\n{d_familia}\n\n"
            f"--- BLOC 4: CONVOCATÒRIES, PREMIS I BEQUES ---\n{d_convocatories}"
        )

    if tipo == "literatura_semana":
        disc_lit = "presentacions de llibres, signatures d'autors, recitals poètics i clubs de lectura"
        d_palma = _fer_cerca_zona(client, disc_lit, rang_dates, fechas_objetivo, "Palma", LLIBRERIES_I_CENTRES_PALMA, nomes_literatura=True, mida_bloc=4)
        d_forana = _fer_cerca_zona(client, disc_lit, rang_dates, fechas_objetivo, "Part Forana", ESPAIS_LITERATURA_PART_FORANA, nomes_literatura=True, mida_bloc=4)
        d_edit = _fer_cerca_zona(client, disc_lit, rang_dates, fechas_objetivo, "Editorials", EDITORIALS_MALLORCA, nomes_literatura=True, mida_bloc=4)
        return (
            f"--- CARTELLERA DIRECTA MALLORCA LITERÀRIA ---\n{cartelleres_directes}\n\n"
            f"--- LLIBRERIES I BIBLIOTEQUES DE PALMA ---\n{d_palma}\n\n"
            f"--- PART FORANA ---\n{d_forana}\n\n"
            f"--- EDITORIALS MALLORQUINES ---\n{d_edit}"
        )

    if tipo == "exposiciones_semana":
        disc_expo = "exposicions d'art contemporani, fotografia, escultura i inauguracions (tant noves inauguracions com mostres vigents)"
        d_museus = _fer_cerca_zona(client, disc_expo, rang_dates, fechas_objetivo, "Museus de Palma", MUSEUS_EXPOSICIONS_PALMA, mida_bloc=4)
        d_galeries = _fer_cerca_zona(client, disc_expo, rang_dates, fechas_objetivo, "Galeries Art Palma", GALERIES_ART_PALMA, mida_bloc=5)
        d_forana = _fer_cerca_zona(client, disc_expo, rang_dates, fechas_objetivo, "Part Forana", SALAS_EXPOSICIONS_PART_FORANA, mida_bloc=4)
        return (
            f"--- CARTELLERES DIRECTES (AUDITORIUM I YOUTHING) ---\n{cartelleres_directes}\n\n"
            f"--- MUSEUS DE PALMA ---\n{d_museus}\n\n"
            f"--- GALERIES ART PALMA CONTEMPORANI ---\n{d_galeries}\n\n"
            f"--- PART FORANA ---\n{d_forana}"
        )

    if tipo == "conciertos_semana":
        disciplina = "concerts, festivals, jazz, clàssica i música en directe"
        sales_palma = SALAS_MUSICA_PALMA
        sales_forana = SALAS_MUSICA_PART_FORANA
        es_teatre = False
    elif tipo == "teatro_semana":
        disciplina = "teatre, dansa, circ, monòlegs i arts escèniques"
        sales_palma = SALAS_TEATRO_PALMA
        sales_forana = SALAS_TEATRO_PART_FORANA
        es_teatre = True
    else:
        disciplina = "cultura (concerts, teatre, dansa, exposicions, literatura, cinema i activitats familiars)"
        sales_palma = ESPAIS_AGENDA_PALMA
        sales_forana = ESPAIS_AGENDA_PART_FORANA
        es_teatre = False

    dossier_palma = _fer_cerca_zona(client, disciplina, rang_dates, fechas_objetivo, "Palma", sales_palma, mida_bloc=3, nomes_teatre=es_teatre)
    dossier_forana = _fer_cerca_zona(client, disciplina, rang_dates, fechas_objetivo, "Part Forana", sales_forana, mida_bloc=3, nomes_teatre=es_teatre)

    return (
        f"--- CARTELLERES DIRECTES ---\n{cartelleres_directes}\n\n"
        f"--- PALMA ---\n{dossier_palma}\n\n"
        f"--- PART FORANA ---\n{dossier_forana}"
    )


def redactar_noticia_cat(client, eventos, instruccion_filtro, fechas_objetivo, tipo, titol_referencia, dossier_externo=""):
    fecha_hoy = datetime.now().strftime("%d/%m/%Y")
    dies_permesos = ", ".join(f.strftime("%d/%m/%Y") for f in fechas_objetivo)

    dossier = ""
    for i, e in enumerate(eventos, 1):
        dossier += (
            f"=== ELEMENT UEP! {i} [{e['origen']}] ===\n"
            f"Títol: {e['titol']}\n"
            f"Resum breu: {e['resum']}\n"
            f"Enllaç: {e['enllac']}\n"
            f"TEXT COMPLET DE LA PÀGINA:\n{e['fitxa_completa']}\n\n"
        )

    if dossier_externo:
        dossier += (
            "=== PROGRAMACIÓ EXTERNA I CARTELLERES DIRECTES DE MALLORCA ===\n"
            f"{dossier_externo}\n\n"
        )

    extra_bloc = ""
    if tipo == "literatura_semana":
        extra_bloc = """
- BLOC DE LLIBRES RECOMANATS: A més de les presentacions i actes literaris de la setmana, dedica el darrer bloc <h2> (per exemple, "Darreres recomanacions literàries") a destacar els llibres recomanats, novetats o entrevistes recents marcats com a [RECOMANACIÓ LITERÀRIA] al dossier d'UEP! Mallorca, integrant-hi els seus enllaços naturals. No incloguis actes passats dins aquest bloc, només recomanacions de lectura o novetats editorials recents.
"""
    elif tipo == "teatro_semana":
        extra_bloc = f"""
- RIGOR DE CARTELLERA ESCÈNICA (MOLT IMPORTANT):
  * Prioritza les fitxes oficials extretes de les [CARTELLERES DIRECTES] dels teatres (Teatre Principal de Palma, Teatre Principal d'Inca, Teatre de Manacor, Auditòrium de Palma, Trui Teatre, Teatre del Mar, teatres municipals de Palma, Auditori d'Alcúdia i Sa Màniga) i les notícies/taquilla d'UEP! Mallorca.
  * Verifica cada data abans d'escriure: només hi poden figurar funcions compreses estrictament dins dels 7 dies indicats ({dies_permesos}). Descarta qualsevol funció posterior (com estrenes de gener, febrer o març de 2027).
  * Si una fitxa oficial té URL directa del teatre (i no és youthing ni un mitjà de comunicació), pots enllaçar-la de manera natural sobre el nom de la sala o de l'espectacle.
"""
    elif tipo == "suplement_diumenge":
        extra_bloc = """
- ESTRUCTURA OBLIGATÒRIA DEL SUPLEMENT DE DIUMENGE (4 BLOCS H2): Organitza el text en aquests 4 subtítols <h2> exactes:
  1) <h2>Avanç destacat de la setmana</h2> (les cites més rellevants de teatre, concerts, exposicions i llibres de la setmana entrant a Mallorca)
  2) <h2>Fires, mercats i cultura popular</h2> (fires als pobles, mercats artesanals, ball de bot, xeremiers, glosa i festes tradicionals)
  3) <h2>Cultura en família</h2> (teatre infantil, contacontes a biblioteques i tallers per a infants)
  4) <h2>Convocatòries, premis i beques culturals</h2> (certàmens literaris, premis d'arts visuals, residències i beques amb termini obert a les Illes Balears)
"""

    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
Avui és {fecha_hoy}.
DATES VÀLIDES: {dies_permesos}.
TEMA DE REFERÈNCIA: {titol_referencia}.
OBJECTIU: {instruccion_filtro}

Redacta una notícia periodística d'agenda MOLT EXTENSA, RICA I DETALLADA en català a partir del dossier proporcionat, LLESTA PER PUBLICAR DIRECTAMENT al diari (sense notes internes, sense propostes de titulars, sense línia <hr> ni posts de xarxes dins del cos). Humanitza el text perquè la lectura sigui natural i fluida. Organitza la informació segons la piràmide invertida.

TRACTAMENT DE LA INFORMACIÓ I EXTENSIÓ OBLIGATÒRIA:
- TOPONÍMIA OBLIGATÒRIA: La capital de Mallorca s'anomena sempre "Palma" (PROHIBIT escriure "Palma de Mallorca" en cap part del titular, el text, les etiquetes o la meta descripció).
- PRIORITAT UEP! MALLORCA: Inclou TOTS i CADA UN dels elements marcats com a [TAQUILLA (entradas.uepmallorca.app)] i [NOTÍCIA UEP!] que encaixin amb les dates vàlides ({dies_permesos}) o que siguin exposicions confirmades com a vigents avui ({fecha_hoy}). NO n'ometis ni un sol.
- Afegeix també TOTS els actes confirmats de les [CARTELLERES DIRECTES] i la [PROGRAMACIÓ EXTERNA] que caiguin dins d'aquestes dates ({dies_permesos}) o convocatòries obertes en el suplement de diumenge. Si un acte apareix a UEP! i també fora, fusiona'l mantenint SEMPRE l'enllaç d'UEP! Mallorca.
{extra_bloc}- EXTENSIÓ PER ESPECTACLE (REGLA D'OR): Desenvolupa cada proposta principal en profunditat (4 o 5 frases ben construïdes per acte, formant un o dos paràgrafs propis per a cada espectacle rellevant). Explica de què tracta l'obra, concert, exposició, fira, convocatòria o llibre, qui l'interpreta, dirigeix o convoca, el context de la proposta, i integra-hi de manera fluida el dia exacte, l'hora (o termini), la sala o municipi i el preu o dotació si consta. PROHIBIT resumir, condensar o agrupar diversos espectacles en llistes curtes o frases telegràfiques.
- Control de dates i disciplina: Descarta qualsevol acte anterior a {fecha_hoy} (llevat d'exposicions vigents o recomanacions literàries recents), qualsevol acte posterior a {fechas_objetivo[-1].strftime('%d/%m/%Y')} (llevat de convocatòries obertes del suplement de diumenge) i qualsevol acte d'Eivissa, Menorca o Formentera.
- Zero citacions d'altres mitjans: PROHIBIT citar o enllaçar altres mitjans de comunicació o portals culturals externs (mai youthing.es, bonart.cat, Diario de Mallorca, etc.). De youthing.es només s'aprofiten les dades objectives sense citar mai la font. Si un acte no té notícia a UEP!, remet únicament al nom de la sala/llibreria/museu/entitat (o a la seva web oficial si consta al dossier).
- Mirada periodística i estructura: El primer paràgraf (lead) ha de contenir les 5W (Qui, Què, Quan, On, Per què) de forma directa, obrint amb els protagonistes reals. To clar, neutral i rigorós, sense primera persona.

ESTIL DE REDACCIÓ:
- Frases clares, dinàmiques i ben enllaçades.
- Vocabulari precís i ric, sense adjectius valoratius ni llenguatge administratiu/institucional. Prohibits tòpics com "epicentre de la cultura", "oferta variada", "promet emocionar" o "experiència única". No acabis mai l'article amb frases formulàries del tipus "Tota la informació institucional es troba accessible...".
- Noms propis, institucions i títols d'obres: mai traduïts ni adaptats; respecta l'original.
- Integra els enllaços d'UEP! o dels teatres oficials de manera natural dins les frases amb <a href="..." target="_blank" rel="noopener noreferrer">...</a>.

SEO I FORMATS (REGLES ESTRICTES):
- Jerarquia de Subtítols (H2): Divideix el text en 4 o 5 grans blocs temàtics o geogràfics utilitzant només etiquetes <h2> descriptives. NO utilitzis H3 ni H4, ni facis un H2 per a cada acte individual.
- SEO Local i Retenció visual: Aplica negretes (exclusivament amb <strong>...</strong>, mai asteriscos ** ni cites numèriques [1]) únicament a les entitats més importants: noms clau, municipis o espais culturals de Mallorca, i dates rellevants.
- Optimització Yoast SEO: Defineix una "frase_clau" de 2 a 4 paraules (per exemple "concerts a Mallorca", "teatre a Mallorca", "exposicions a Mallorca", "agenda cultural Mallorca", etc.) i assegura't que aquesta frase exacta apareix dins del "titol", dins del primer paràgraf (<p>) del cos i dins de la "metadescripcio".
- NO afegeixis cap caixa de "Dades pràctiques", ni línia <hr>, ni propostes de titulars ni posts de xarxes socials al final del text.

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura exacta:
{{
  "titol": "Titular periodístic atractiu de màxim 65 caràcters que inclogui la frase_clau",
  "frase_clau": "Frase clau objectiu SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de 125 a 145 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cultura", "Mallorca", "Palma"],
  "contingut_html": "<p>Cos complet de l'article en HTML net...</p>"
}}
"""

    respuesta = generar_amb_fallback(
        client,
        MODELS_REDACCIO,
        dossier[:55000],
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
    return json.loads(texto)


def publicar_wordpress(article, tipo, titol_defecte):
    contingut_net = limpiar_y_formatear_html(article["contingut_html"])
    titol = normalitzar_toponim_palma((article.get("titol") or titol_defecte).strip())
    metadesc = normalitzar_toponim_palma((article.get("metadescripcio") or "").strip())
    frase_clau = normalitzar_toponim_palma((article.get("frase_clau") or "").strip())

    # Còpia de seguretat local abans de pujar a WordPress
    try:
        with open("ultima_agenda.html", "w", encoding="utf-8") as f:
            f.write(f"<h1>{titol}</h1>\n{contingut_net}\n")
    except Exception:
        pass

    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))
    cat_ids = obtenir_categoria_publicacio(tipo)
    imatge_id = IMATGES_FIXES[tipo]

    payload = {
        "title": titol,
        "content": contingut_net,
        "excerpt": metadesc,
        "status": "publish",
        "categories": cat_ids,
        "featured_media": imatge_id,
        "tags": tag_ids,
        "meta": {
            "_yoast_wpseo_focuskw": frase_clau,
            "_yoast_wpseo_metadesc": metadesc,
        },
    }
    resp = peticio_wp("POST", "/posts", json_data=payload, timeout=(20, 45))
    resp.raise_for_status()
    dades = resp.json()
    print(f"Entrada publicada! [{titol}] (tipus={tipo}, imatge={imatge_id}, cats={cat_ids}) ID: {dades.get('id')} -> {dades.get('link')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tipus",
        required=True,
        choices=[
            "sabado",
            "domingo",
            "conciertos_semana",
            "teatro_semana",
            "exposiciones_semana",
            "literatura_semana",
            "suplement_diumenge"
        ]
    )
    args = parser.parse_args()

    titulo_cat, instruccion, fechas = configurar_formato(args.tipus)
    eventos = cargar_eventos_enriquecidos(fechas, args.tipus)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    dossier_externo = cercar_agenda_externa(client, args.tipus, fechas)

    if not eventos and not dossier_externo:
        print("No s'han trobat esdeveniments per a aquest filtre.")
    else:
        article = redactar_noticia_cat(client, eventos, instruccion, fechas, args.tipus, titulo_cat, dossier_externo)
        if article and article.get("contingut_html"):
            publicar_wordpress(article, args.tipus, titulo_cat)