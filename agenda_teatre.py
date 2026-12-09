import os
import re
import io
import json
import time
import hashlib
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse, parse_qsl, urlencode, urlunparse
from datetime import datetime, timedelta
import urllib3
import requests
from bs4 import BeautifulSoup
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
ESTAT_PUBLICACIO = "publish"  # Canvia a "draft" si prefereixes revisar l'agenda abans de publicar
DIES_FINESTRA_AGENDA = 7      # De dijous a dimecres següent (7 dies vista)
MAX_FITXES_PER_TEATRE = 18
MAX_MIDA_IMATGE_PX = 1200
FITXER_HTML_MAILCHIMP = "agenda_teatre_mailchimp.html"

SALES_TEATRE_MALLORCA = [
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
# --------------------

MODELS_CLASSIFICACIO = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-3.5-pro", "gemini-3.5-flash", "gemini-3.5-flash-lite"]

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

DIES_SETMANA_CA = [
    "Dilluns", "Dimarts", "Dimecres", "Dijous", "Divendres", "Dissabte", "Diumenge"
]
MESOS_CA = [
    "de gener", "de febrer", "de març", "d'abril", "de maig", "de juny",
    "de juliol", "d'agost", "de setembre", "d'octubre", "de novembre", "de desembre"
]

PARAULES_IMATGE_IGNORAR = (
    "logo", "icon", "icono", "facebook", "instagram", "twitter", "youtube",
    "linkedin", "whatsapp", "pixel", "track", "spacer", "footer",
    "escudo", "escut", "placeholder", "default", "avatar", "spinner", "loading", "qr", "sprite"
)

PARAMETRES_RASTREIG = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid"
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


def formatar_data_catala(dt_obj):
    dia_setmana = DIES_SETMANA_CA[dt_obj.weekday()]
    mes_txt = MESOS_CA[dt_obj.month - 1]
    return f"{dia_setmana}, {dt_obj.day} {mes_txt}"


def netejar_url(url):
    url = _extraure_url_real(url)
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
            parsed.path.rstrip("/") or "/",
            parsed.params,
            urlencode(query_neta),
            ""
        ))
    except Exception:
        return url.strip()


def _url_fora_finestra(url, avui_date, limit_date):
    m = re.search(r"(?:^|[-_/])(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[-_/]|$)", url)
    if not m:
        return False
    try:
        data_url = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        return data_url < avui_date or data_url > limit_date
    except ValueError:
        return False


def peticio_http(url, extra_headers=None, timeout=18):
    url_neta = _extraure_url_real(url)
    headers = dict(BROWSER_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    for intent in range(2):
        try:
            try:
                return requests.get(url_neta, headers=headers, timeout=timeout, allow_redirects=True, verify=True)
            except requests.exceptions.SSLError:
                return requests.get(url_neta, headers=headers, timeout=timeout, allow_redirects=True, verify=False)
        except Exception:
            if intent == 0:
                time.sleep(1.5)
            else:
                raise


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=30):
    headers = {"User-Agent": BROWSER_HEADERS["User-Agent"]}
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
                    time.sleep(15 * (intent + 1))
                    continue
                if r.status_code >= 500:
                    time.sleep(4)
                    continue
                return r
            except Exception as e:
                ultim_error = e
                time.sleep(3)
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
            if any(c in str(e) for c in ("404", "NOT_FOUND", "503", "UNAVAILABLE")):
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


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


def validar_imatge(dades_bytes, nom_ref=""):
    if not dades_bytes or len(dades_bytes) < 6 * 1024:
        return None
    if any(p in (nom_ref or "").lower() for p in PARAULES_IMATGE_IGNORAR):
        return None
    try:
        img = Image.open(io.BytesIO(dades_bytes))
        w, h = img.size
        if w < 240 or h < 180:
            return None
        ratio = w / float(h)
        if ratio > 2.9 or ratio < 0.28:
            return None

        thumb_colors = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR).getcolors(maxcolors=256)
        if thumb_colors is not None and len(thumb_colors) < 18:
            return None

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
            "area_orig": w * h,
            "nativa_horitzontal": ratio >= 0.88,
            "hash": hashlib.md5(dades).hexdigest(),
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


def extreure_sala_teatre(sala_cfg, avui_date, limit_date):
    url_base = _extraure_url_real(sala_cfg["url_llistat"])
    dominis_ok = {d.lower() for d in sala_cfg.get("dominis", [])}
    filtres = [p.lower() for p in sala_cfg.get("paraules_url", [])]
    ignorar = [p.lower() for p in sala_cfg.get("ignorar_url", [])]

    fitxes = []
    try:
        r = peticio_http(url_base, timeout=18)
        if r.status_code != 200:
            print(f"  Avís HTTP {r.status_code} a {sala_cfg['nom']}")
            return sala_cfg, []

        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "noscript", "dialog"]):
            tag.decompose()
        for soroll in soup.select("[class*='cookie'], [id*='cookie'], [class*='gdpr'], [role='dialog']"):
            soroll.decompose()

        text_llistat = "\n".join(
            l.strip() for l in soup.get_text("\n", strip=True).splitlines() if len(l.strip()) > 2
        )[:7000]

        enllacos = []
        for a in soup.find_all("a", href=True):
            href_abs = netejar_url(urljoin(url_base, a["href"].strip()))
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
            if _url_fora_finestra(href_abs, avui_date, limit_date):
                continue
            if href_abs not in enllacos:
                enllacos.append(href_abs)

        for url_fitxa in enllacos[:MAX_FITXES_PER_TEATRE]:
            try:
                rf = peticio_http(url_fitxa, timeout=16)
                if rf.status_code != 200:
                    continue
                sf = BeautifulSoup(rf.text, "html.parser")

                meta_img = ""
                for prop in (("property", "og:image"), ("name", "twitter:image")):
                    m = sf.find("meta", attrs={prop[0]: prop[1]})
                    if m and m.get("content"):
                        meta_img = urljoin(url_fitxa, m["content"].strip())
                        break

                for tag in sf(["script", "style", "nav", "footer", "aside", "form", "noscript", "dialog"]):
                    tag.decompose()
                for soroll in sf.select(
                    "[class*='cookie'], [id*='cookie'], [class*='gdpr'], [role='dialog'], "
                    "[class*='sidebar'], [class*='related']"
                ):
                    soroll.decompose()

                bloc = None
                for sel in (".espectacle", ".ficha", ".show-detail", ".asset-full-content", "article", "main", ".entry-content"):
                    cand = sf.select_one(sel)
                    if cand and len(cand.get_text(strip=True)) > 120:
                        bloc = cand
                        break
                bloc = bloc or sf.body or sf

                img_candidates = []
                for img in bloc.find_all("img"):
                    u = _url_imatge_de_tag(img, base_url=url_fitxa)
                    if u and not any(p in u.lower() for p in PARAULES_IMATGE_IGNORAR):
                        img_candidates.append(u)
                if meta_img and not any(p in meta_img.lower() for p in PARAULES_IMATGE_IGNORAR):
                    img_candidates.append(meta_img)

                imatge_ok = None
                for u_img in list(dict.fromkeys(img_candidates))[:4]:
                    try:
                        ri = peticio_http(u_img, extra_headers={"Referer": url_fitxa}, timeout=12)
                        if ri.status_code == 200:
                            imatge_ok = validar_imatge(ri.content, u_img)
                            if imatge_ok:
                                break
                    except Exception:
                        pass

                linies = [l.strip() for l in bloc.get_text("\n", strip=True).splitlines() if len(l.strip()) > 2]
                text_net = "\n".join(linies)[:4500]
                if len(text_net) >= 80:
                    fitxes.append({
                        "url": url_fitxa,
                        "text": text_net,
                        "imatge": imatge_ok,
                    })
                time.sleep(0.35)
            except Exception:
                pass

        if not fitxes and len(text_llistat) > 200:
            fitxes.append({
                "url": url_base,
                "text": text_llistat,
                "imatge": None,
            })

        return sala_cfg, fitxes
    except Exception as e:
        print(f"  Avís explorant {sala_cfg['nom']}: {str(e)[:70]}")
        return sala_cfg, []


def obtenir_noticies_teatre_wp():
    """
    Recull les entrades de la categoria 'teatre' publicades a UEP! Mallorca els darrers 10 dies
    per complementar la cartellera amb sales alternatives o funcions enviades per nota de premsa.
    """
    items_wp = []
    try:
        rc = peticio_wp("GET", "/categories", params={"slug": "teatre"}, timeout=15)
        if rc is None or rc.status_code != 200 or not rc.json():
            return items_wp
        cat_id = rc.json()[0]["id"]
        des_de_iso = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%dT00:00:00")
        rp = peticio_wp(
            "GET",
            "/posts",
            params={"categories": cat_id, "after": des_de_iso, "per_page": 25, "status": "publish"},
            timeout=20,
        )
        if rp is not None and rp.status_code == 200:
            for p in rp.json():
                titol = BeautifulSoup(p.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
                cos = BeautifulSoup(p.get("content", {}).get("rendered", ""), "html.parser").get_text("\n", strip=True)
                link = p.get("link", "")
                if titol and cos:
                    items_wp.append({
                        "titol": titol,
                        "url": link,
                        "text": cos[:3000],
                    })
    except Exception as e:
        print(f"Avís consultant entrades de teatre a WP: {e}")
    return items_wp


def generar_agenda_teatral_amb_gemini(resultats_sales, entrades_teatre_wp):
    avui = datetime.now()
    limit_dt = avui + timedelta(days=DIES_FINESTRA_AGENDA)
    avui_iso = avui.strftime("%Y-%m-%d")
    limit_iso = limit_dt.strftime("%Y-%m-%d")
    rang_titol = f"del {avui.day} {MESOS_CA[avui.month - 1]} al {limit_dt.day} {MESOS_CA[limit_dt.month - 1]}"

    blocs_material = []
    imatges_pool = []

    for sala_cfg, fitxes in resultats_sales:
        if not fitxes:
            continue
        bloc_sala = [f"### SALA: {sala_cfg['nom']} ({sala_cfg['municipi']}) | WEB: {sala_cfg['url_llistat']}"]
        for idx, f in enumerate(fitxes, start=1):
            bloc_sala.append(f"[FITXA {idx}] URL: {f['url']}\n{f['text'][:3200]}")
            if f.get("imatge"):
                imatges_pool.append(f["imatge"])
        blocs_material.append("\n\n".join(bloc_sala))

    if entrades_teatre_wp:
        bloc_wp = ["### NOTÍCIES DE TEATRE JA PUBLICADES A UEP! MALLORCA (PER COMPLEMENTAR SALES INDEPENDENTS O MUNICIPAL)"]
        for w in entrades_teatre_wp:
            bloc_wp.append(f"- {w['titol']} ({w['url']}): {w['text'][:1500]}")
        blocs_material.append("\n".join(bloc_wp))

    material_total = "\n\n========================================\n\n".join(blocs_material)

    # Fase 1: Extracció estructurada i filtratge estricte per data (7 dies) i disciplina escènica
    prompt_f1 = f"""
AVUI ÉS: **{avui_iso}** ({formatar_data_catala(avui)}).
FINESTRA EXACTA DE L'AGENDA TEATRAL: del **{avui_iso}** al **{limit_iso}** (incloent tots dos dies).

Analitza tota la informació recollida dels teatres i auditoris de Mallorca i extreu EXCLUSIVAMENT els espectacles d'**ARTS ESCÈNIQUES** amb funció programada dins la finestra **{avui_iso} a {limit_iso}**:
- **DISCIPLINES ACCEPTADES:** Teatre de text, dramatúrgia contemporània, comèdia teatral, dansa, arts del moviment, circ escènic, teatre familiar/infantil, musical teatral i monòlegs d'humor escènic.
- **DESCARTA ESTRICTAMENT:**
  * Concerts de música pop, rock, tributs musicals o recitals simfònics sense dramatúrgia teatral.
  * Gales esportives, actes institucionals, tallers tancats o exposicions.
  * Qualsevol funció anterior a **{avui_iso}** o posterior a **{limit_iso}** (per exemple, funcions de finals de desembre o de 2027).
  * Duplicats del mateix espectacle i sessió (si surt tant al web del teatre com a les notícies de WP, queda't amb la fitxa oficial del teatre).

Per a cada funció vàlida dins la finestra **{avui_iso} a {limit_iso}**, retorna un objecte dins l'array `"funcions"` ordenat cronològicament per `"data_iso"` i `"hora"`:
- `"data_iso"`: Format exacte `"YYYY-MM-DD"`.
- `"dia_formatat"`: Ex. `"Dijous, 10 de desembre"`.
- `"hora"`: Ex. `"20.00 h"` (si hi ha doble sessió el mateix dia, indica ambdues: `"18.00 h i 20.30 h"`).
- `"titol_obra"`: Títol original de l'espectacle.
- `"companyia_o_autoria"`: Companyia, autoria o direcció (només si consta al text; si no, `""`).
- `"sala"`: Nom del teatre o auditori.
- `"municipi"`: Municipi de Mallorca (escriu SEMPRE `"Palma"`, mai `"Palma de Mallorca"`).
- `"categoria_escenica"`: `"Teatre"`, `"Dansa"`, `"Teatre familiar"`, `"Musical"` o `"Humor"`.
- `"sinopsi_curta"`: Resum periodístic objectiu i directe d'1 o 2 frases (màxim 240 caràcters) amb els fets reals de l'obra. Zero adjectius promocionals.
- `"url_oficial"`: Enllaç directe a la fitxa de l'espectacle o del teatre.

Retorna EXCLUSIVAMENT un JSON vàlid:
{{
  "total_funcions": 0,
  "funcions": [
    {{
      "data_iso": "2026-12-11",
      "dia_formatat": "Divendres, 11 de desembre",
      "hora": "20.00 h",
      "titol_obra": "...",
      "companyia_o_autoria": "...",
      "sala": "...",
      "municipi": "Palma",
      "categoria_escenica": "Teatre",
      "sinopsi_curta": "...",
      "url_oficial": "https://..."
    }}
  ]
}}
"""
    resp1, _ = generar_amb_fallback(
        MODELS_CLASSIFICACIO,
        [material_total[:45000]],
        types.GenerateContentConfig(
            system_instruction=prompt_f1,
            temperature=0.1,
            max_output_tokens=8192,
            response_mime_type="application/json",
        )
    )
    dades_agenda = json.loads(re.sub(r"^```json\s*|\s*```$", "", (resp1.text or "").strip(), flags=re.IGNORECASE))
    funcions = dades_agenda.get("funcions") or []

    # Validació extra de dates en Python per seguretat
    funcions_valides = []
    for f in funcions:
        d_iso = (f.get("data_iso") or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", d_iso):
            if avui_iso <= d_iso <= limit_iso:
                funcions_valides.append(f)

    if not funcions_valides:
        print("No s'han trobat funcions teatrals dins els pròxims 7 dies.")
        return None, None

    funcions_valides.sort(key=lambda x: (x.get("data_iso", ""), x.get("hora", "")))
    print(f"Total de funcions teatrals confirmades per a l'agenda ({avui_iso} a {limit_iso}): {len(funcions_valides)}")

    # Fase 2: Redacció periodística en HTML net agrupada per dies
    prompt_f2 = f"""
Actua com a cap de la secció d'arts escèniques del diari digital UEP! Mallorca.
Redacta la **Cartellera Teatral de la Setmana** ({rang_titol}) a partir EXCLUSIVAMENT del JSON de funcions verificades proporcionat.

ESTRUCTURA I ESTIL OBLIGATORIS:
- **Primer paràgraf (lead):** Presenta directament en 2 o 3 línies el repàs setmanal de les arts escèniques a Mallorca ({rang_titol}), destacant alguns dels títols, sales i municipis protagonistes de la setmana. Inclou-hi la frase clau `"cartellera teatral a Mallorca"`.
- **Agrupació cronològica per dia (`<h2>`):** Crea un subtítol `<h2>` per a cada dia que tengui funcions (per exemple: `<h2>Dijous, 10 de desembre</h2>`, `<h2>Divendres, 11 de desembre</h2>`, etc.). No utilitzis H1, H3 ni H4.
- **Format de cada espectacle dins el seu dia:** Presenta cada funció amb un bloc `<ul><li>...</li></ul>` o paràgraf ben estructurat que contingui:
  * **Títol de l'obra** en negreta (`<strong>`), companyia/autoria (si hi és), **sala i municipi** (escriu SEMPRE **"Palma"**, mai "Palma de Mallorca") i **hora exacta**.
  * La sinopsi directa en to periodístic (sense tòpics promocionals).
  * Un enllaç HTML net al final ancorat sobre el nom de la sala o de l'espectacle (`<a href="URL" target="_blank" rel="noopener noreferrer">Fitxa i entrades al Teatre Principal</a>`).
- **Tancament net:** Acaba amb l'última funció de l'últim dia. PROHIBIT posar frases formulàries de tancament del tipus *"Tota la informació es pot consultar..."*.
- Retorna **ÚNICAMENT el codi HTML net** (`<p>`, `<h2>`, `<ul>`, `<li>`, `<strong>`, `<a>`), sense ```html ni imatges inserides.
"""
    resp2, model_usat = generar_amb_fallback(
        MODELS_REDACCIO,
        [json.dumps(funcions_valides, ensure_ascii=False, indent=2)],
        types.GenerateContentConfig(
            system_instruction=prompt_f2,
            temperature=0.2,
            max_output_tokens=8192,
        )
    )
    html_agenda = normalitzar_toponim_palma((resp2.text or "").strip())
    html_agenda = re.sub(r"^```html\s*|\s*```$", "", html_agenda, flags=re.IGNORECASE).strip()

    # Seleccionar la millor imatge horitzontal entre les fitxes recollides
    imatges_pool.sort(key=lambda x: (x["nativa_horitzontal"], x["area_orig"]), reverse=True)
    millor_imatge = imatges_pool[0] if imatges_pool else None

    titol_entrada = normalitzar_toponim_palma(f"Agenda teatral a Mallorca: {rang_titol}")
    if len(titol_entrada) > 68:
        titol_entrada = f"Cartellera teatral a Mallorca ({avui.day}/{avui.month:02d} - {limit_dt.day}/{limit_dt.month:02d})"

    metadesc = normalitzar_toponim_palma(
        f"Consulta la cartellera teatral a Mallorca {rang_titol}: funcions, horaris i sales a Palma, Inca, Manacor i part forana."
    )[:140]

    article = {
        "titol": titol_entrada,
        "contingut_html": html_agenda,
        "frase_clau": "cartellera teatral a Mallorca",
        "metadescripcio": metadesc,
        "etiquetes": ["Teatre", "Agenda teatral", "Arts escèniques", "Mallorca", "Palma"],
        "total_funcions": len(funcions_valides),
        "model_usat": model_usat,
    }
    return article, millor_imatge


def obtenir_id_categoria_teatre():
    for slug in ("teatre", "cultura"):
        try:
            r = peticio_wp("GET", "/categories", params={"slug": slug}, timeout=15)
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
        except Exception:
            pass
    return list(dict.fromkeys(ids))


def publicar_agenda_wordpress(article, imatge):
    titol = article["titol"]
    contingut = article["contingut_html"]
    metadesc = article["metadescripcio"]

    cat_ids = obtenir_id_categoria_teatre()
    tag_ids = obtenir_o_crear_etiquetes(article["etiquetes"])

    media_id = None
    if imatge:
        slug_img = re.sub(r"[^a-z0-9]+", "-", titol.lower()).strip("-")[:45] or "agenda-teatre"
        rm = peticio_wp(
            "POST",
            "/media",
            files=(f"{slug_img}.jpg", imatge["bytes"], "image/jpeg"),
            data_form={"title": titol, "alt_text": titol},
            timeout=35,
        )
        if rm is not None and rm.status_code in (200, 201):
            media_id = rm.json().get("id")
            print(f"Imatge destacada pujada a WordPress (Media ID: {media_id})")

    meta_dict = {
        "_yoast_wpseo_focuskw": article["frase_clau"],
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

    rp = peticio_wp("POST", "/posts", json_data=payload, timeout=30)
    rp.raise_for_status()
    post_id = rp.json().get("id")

    if ESTAT_PUBLICACIO != "draft":
        time.sleep(1)
        upd = {"status": ESTAT_PUBLICACIO, "categories": cat_ids, "tags": tag_ids}
        if media_id:
            upd["featured_media"] = int(media_id)
        peticio_wp("POST", f"/posts/{int(post_id)}", json_data=upd, timeout=25)
        try:
            requests.get(WP_CRON_URL, headers={"User-Agent": BROWSER_HEADERS["User-Agent"]}, timeout=10)
        except Exception:
            pass

    print(f"Agenda teatral publicada ({ESTAT_PUBLICACIO}): [{titol}] ID {post_id} ({article['total_funcions']} funcions)")


def executar_generador_agenda_teatre():
    avui_date = datetime.now().date()
    limit_date = avui_date + timedelta(days=DIES_FINESTRA_AGENDA)
    print(f"Generant agenda teatral de Mallorca ({avui_date} a {limit_date}) en {len(SALES_TEATRE_MALLORCA)} sales...")

    resultats_sales = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        futurs = {executor.submit(extreure_sala_teatre, s, avui_date, limit_date): s for s in SALES_TEATRE_MALLORCA}
        for futur in as_completed(futurs):
            sala_cfg, fitxes = futur.result()
            print(f"  {sala_cfg['nom']}: {len(fitxes)} fitxa(es) explorada(es)")
            resultats_sales.append((sala_cfg, fitxes))

    ordre_sales = {s["nom"]: i for i, s in enumerate(SALES_TEATRE_MALLORCA)}
    resultats_sales.sort(key=lambda x: ordre_sales.get(x[0]["nom"], 99))

    entrades_wp = obtenir_noticies_teatre_wp()
    print(f"Entrades recents de teatre a WordPress per complementar: {len(entrades_wp)}")

    article, imatge = generar_agenda_teatral_amb_gemini(resultats_sales, entrades_wp)
    if not article:
        return

    # Desar còpia HTML neta per enganxar directament al butlletí de Mailchimp
    with open(FITXER_HTML_MAILCHIMP, "w", encoding="utf-8") as f:
        f.write(f"<h1>{article['titol']}</h1>\n{article['contingut_html']}\n")
    print(f"Còpia HTML per a Mailchimp desada a '{FITXER_HTML_MAILCHIMP}'.")

    publicar_agenda_wordpress(article, imatge)


if __name__ == "__main__":
    executar_generador_agenda_teatre()
