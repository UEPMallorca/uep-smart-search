import os
import re
import io
import json
import math
import time
import html as html_lib
import unicodedata
from urllib.parse import urljoin, urlparse, parse_qs
from datetime import datetime, timedelta
import requests
from bs4 import BeautifulSoup
from google import genai
from google.genai import types

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
YOUTUBE_API_KEY = (os.environ.get("YOUTUBE_API_KEY") or "").strip()

MODELS_CERCA = ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-3.5-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite"]

# --- CONFIGURACIÓ DE PUBLICACIÓ ---
CAT_CINEMA_ID = 176
IMATGE_DESTACADA_ID = 74218
ESTAT_PUBLICACIO = "publish"  # Canvia a "draft" si vols revisar els tràilers abans de publicar
MAX_TRAILERS_PER_ARTICLE = 12
# ----------------------------------

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
}

PATRO_YOUTUBE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?"
    r"(?:(?:youtube|youtube-nocookie)\.com/(?:watch\?(?:[^\"'\s<>]*&)?v=|embed/|shorts/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)

PATRO_VIMEO = re.compile(
    r"(?:https?://)?(?:www\.|player\.)?vimeo\.com/"
    r"(?:video/|channels/[^/\s?#]+/|groups/[^/\s?#]+/videos/)?"
    r"(\d{6,12})(?:/([a-f0-9]{6,16})(?=[/?#]|$))?",
    re.IGNORECASE,
)

PATRO_DESCARTAR_TRAILER = re.compile(
    r"\b(?:"
    r"reactions?|reaccion(?:es)?|reaccio|reviews?|criticas?|explained|explicado|"
    r"explicacion|ending|final\s+explicado|resumen|parody|parodia|"
    r"fan[\s\-]*made|concept\s+trailer|fake\s+trailer|podcast|gameplay|soundtrack|ost|"
    r"full\s+movie|pelicula\s+completa|making\s+of|behind\s+the\s+scenes|"
    r"interviews?|entrevistas?|featurettes?"
    r")\b",
    re.IGNORECASE,
)

PATRO_INDICADOR_TRAILER = re.compile(
    r"\b(?:trailers?|teasers?|avances?|avanc|previews?|spots?|promos?)\b",
    re.IGNORECASE,
)

PATRO_LATINO = re.compile(r"\b(?:latino(?:america|americano)?|latam)\b", re.IGNORECASE)

STOPWORDS_TRAILER = {
    "the", "and", "for", "with", "from", "into", "that", "this", "your", "his", "her",
    "los", "las", "del", "una", "uno", "unos", "unas", "por", "para", "con", "sin", "que",
    "els", "les", "amb", "per", "dels", "des", "com", "sobre", "entre",
    "une", "pour", "dans", "sur", "avec", "der", "die", "das", "und",
}

_YT_API_ESTAT = {"activa": bool(YOUTUBE_API_KEY)}


def normalitzar_toponim_palma(text):
    if not text:
        return text
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def _norm_ascii(text):
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", html_lib.unescape(str(text)).lower())
    sense_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9\s]", " ", sense_accents)


def _normalitzar_clau_titol(text):
    return re.sub(r"\s+", " ", _norm_ascii(text)).strip()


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


def generar_amb_fallback(client_genai, models, contents, config):
    ultim_error = None
    for model_name in models:
        try:
            return client_genai.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
        except Exception as e:
            err_str = str(e)
            if "thinking" in err_str.lower() and getattr(config, "thinking_config", None) is not None:
                try:
                    config_sense_thinking = config.model_copy(update={"thinking_config": None})
                    return client_genai.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=config_sense_thinking,
                    )
                except Exception as e2:
                    err_str = str(e2)
                    e = e2
            if any(cod in err_str for cod in ("404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                print(f"Avís: el model {model_name} no està disponible o sense quota, provant següent opció...")
                ultim_error = e
                continue
            raise
    raise ultim_error or RuntimeError("Cap model Gemini disponible.")


def comprovar_connexio_wp(timeout=(10, 15), intents=2):
    ultim_error = None
    for intent in range(intents):
        try:
            r = requests.get(
                f"{WP_BASE_URL}/categories/{CAT_CINEMA_ID}",
                headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
                auth=WP_AUTH,
                timeout=timeout,
            )
            print(f"Connexió amb WordPress verificada (HTTP {r.status_code}).")
            return True
        except requests.exceptions.ConnectTimeout as e:
            ultim_error = e
            if intent < intents - 1:
                time.sleep(3)
        except Exception as e:
            print(f"Avís comprovació prèvia WP ({e}). Continuant igualment...")
            return True
    print(
        f"Avís: uepmallorca.app:443 no respon des d'aquest runner ({ultim_error}). "
        "Avortant abans de gastar quota de Gemini/YouTube."
    )
    return False


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=(12, 40)):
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
                    time.sleep(5)
                else:
                    break
            except Exception as e:
                ultim_error = e
                time.sleep(4 * (intent + 1))
        if timeouts_conn >= 2:
            break  # Mateixa IP i port 443: index.php?rest_route= no evita el bloqueig
    if ultim_error:
        raise ultim_error
    return None


def obtenir_divendres_dt():
    avui = datetime.now()
    dies_fins_divendres = (4 - avui.weekday()) % 7
    return avui + timedelta(days=dies_fins_divendres)


def obtenir_data_divendres():
    return obtenir_divendres_dt().strftime("%d/%m/%Y")


def _normalitzar_marcadors_trailer(html):
    return re.sub(
        r"\[\[TRAILER:(.*?)\]\]",
        lambda m: "[[TRAILER:" + BeautifulSoup(m.group(1), "html.parser").get_text(" ", strip=True) + "]]",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )


def limpiar_y_formatear_html(html):
    html = normalitzar_toponim_palma(html)
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\s*\[\d+(?:[\.,\s]+\d+)*\]", "", html)
    html = _normalitzar_marcadors_trailer(html)
    soup = BeautifulSoup(html, "html.parser")
    for h1 in soup.find_all("h1"):
        h1.name = "h2"
    for h_sub in soup.find_all(["h3", "h4"]):
        h_sub.name = "h2"
    for iframe in soup.find_all("iframe"):
        iframe.decompose()
    for a in soup.find_all("a"):
        a["target"] = "_blank"
        a["rel"] = "noopener noreferrer"
    return str(soup)


def obtenir_o_crear_etiquetes(llista_noms):
    ids = []
    for nom in (llista_noms or []):
        nom_net = normalitzar_toponim_palma(str(nom).strip())
        if not nom_net:
            continue
        try:
            r = peticio_wp("GET", "/tags", params={"search": nom_net}, timeout=(12, 30))
            if r is not None and r.status_code == 200:
                coincidencies = [t for t in r.json() if t["name"].lower() == nom_net.lower()]
                if coincidencies:
                    ids.append(coincidencies[0]["id"])
                    continue
            r_create = peticio_wp("POST", "/tags", json_data={"name": nom_net}, timeout=(12, 30))
            if r_create is not None and r_create.status_code in (200, 201):
                ids.append(r_create.json()["id"])
        except requests.exceptions.ConnectTimeout:
            raise
        except Exception as e:
            print(f"  Avís gestionant etiqueta '{nom_net}': {e}")
    return list(dict.fromkeys(ids))


# --- LOCALITZACIÓ I VALIDACIÓ DE TRÀILERS (YOUTUBE API v3 + VIMEO GROUNDING) ---

def resoldre_redirect_grounding(uri, max_salts=3):
    url_actual = (uri or "").strip()
    for _ in range(max_salts):
        if "vertexaisearch.cloud.google.com/grounding-api-redirect" not in url_actual:
            break
        try:
            r = requests.head(
                url_actual,
                headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
                allow_redirects=False,
                timeout=8,
            )
            loc = r.headers.get("Location")
            if not loc:
                with requests.get(
                    url_actual,
                    headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
                    allow_redirects=False,
                    stream=True,
                    timeout=8,
                ) as r_get:
                    loc = r_get.headers.get("Location")
            if not loc:
                break
            url_nova = urljoin(url_actual, loc.strip())
            if not url_nova.startswith(("http://", "https://")):
                break
            url_actual = url_nova
        except Exception:
            break
    return url_actual


def normalitzar_url_video(url):
    """Retorna (plataforma, id, url_oembed_neta) o None."""
    if not url:
        return None

    m_yt = PATRO_YOUTUBE.search(url)
    if m_yt:
        vid = m_yt.group(1)
        return ("youtube", vid, f"https://www.youtube.com/watch?v={vid}")

    m_vm = PATRO_VIMEO.search(url)
    if m_vm:
        vid = m_vm.group(1)
        h_qs = (parse_qs(urlparse(url).query).get("h") or [""])[0].strip()
        h_hash = m_vm.group(2) or (h_qs if re.fullmatch(r"[a-fA-F0-9]{6,16}", h_qs) else "")
        if h_hash:
            return ("vimeo", vid, f"https://vimeo.com/{vid}/{h_hash}")
        return ("vimeo", vid, f"https://vimeo.com/{vid}")

    return None


def _tokens_titol_peli(titol):
    norm = _norm_ascii(titol)
    tots = norm.split()
    significatius = [
        w for w in tots
        if (len(w) >= 3 or (w.isdigit() and len(w) >= 2)) and w not in STOPWORDS_TRAILER
    ]
    if significatius:
        return significatius
    return [w for w in tots if len(w) >= 2]


def _coincideix_titol_peli(video_norm, titol):
    tokens = _tokens_titol_peli(titol)
    if not tokens:
        return False, 0
    video_tokens = set(video_norm.split())
    hits = sum(1 for tok in tokens if tok in video_tokens)
    if len(tokens) == 1:
        return hits == 1, hits
    if len(tokens) == 2:
        return hits == 2, hits
    minim = max(2, math.ceil(len(tokens) * 0.6))
    return hits >= minim, hits


def _compleix_relevancia_trailer(video, titol_peli, titol_original="", any_actual=2026):
    titol_raw = f"{video.get('titol', '')} {video.get('titol_fallback', '')}".strip()
    titol_norm = _norm_ascii(titol_raw)
    if not titol_norm:
        return False

    if PATRO_DESCARTAR_TRAILER.search(titol_norm):
        return False

    if not PATRO_INDICADOR_TRAILER.search(titol_norm):
        return False

    # Evita tràilers de remakes o pel·lícules antigues amb el mateix nom
    anys_titol = set(re.findall(r"\b(?:19|20)\d{2}\b", f"{titol_peli} {titol_original}"))
    anys_video = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", titol_norm) if y not in anys_titol]
    if anys_video:
        anys_acceptats = {any_actual + 1, any_actual, any_actual - 1, any_actual - 2}
        if not any(y in anys_acceptats for y in anys_video) and any(y <= any_actual - 4 for y in anys_video):
            return False

    ok_es, _ = _coincideix_titol_peli(titol_norm, titol_peli)
    ok_orig, _ = _coincideix_titol_peli(titol_norm, titol_original) if titol_original else (False, 0)
    return ok_es or ok_orig


def puntuar_candidat_trailer(video, titol_peli, titol_original="", any_actual=2026):
    t_norm = _norm_ascii(f"{video.get('titol', '')} {video.get('titol_fallback', '')} {video.get('canal', '')}")
    punts = 0

    if any(k in t_norm for k in ("trailer oficial", "official trailer")):
        punts += 35
    elif PATRO_INDICADOR_TRAILER.search(t_norm):
        punts += 20

    if PATRO_LATINO.search(t_norm):
        punts -= 25
    elif any(k in t_norm for k in ("espanol", "castellano", "vose", "subtitulado", "subtitulat", "catala", "catalan")):
        punts += 15

    if any(k in t_norm for k in (
        "pictures", "studios", "films", "cinema", "spain", "espana", "filmin",
        "avalon", "wanda", "bteam", "golem", "vertice", "karma", "elastica",
        "surtsey", "disney", "warner", "sony", "universal", "paramount", "a24", "mubi",
    )):
        punts += 10

    if str(any_actual) in t_norm or str(any_actual - 1) in t_norm:
        punts += 6
    if video.get("plataforma") == "youtube":
        punts += 3

    titol_eval = _norm_ascii(f"{video.get('titol', '')} {video.get('titol_fallback', '')}")
    _, hits_es = _coincideix_titol_peli(titol_eval, titol_peli)
    _, hits_orig = _coincideix_titol_peli(titol_eval, titol_original) if titol_original else (False, 0)
    punts += max(hits_es, hits_orig) * 5
    return punts


def validar_trailer_oembed(url_video, titol_fallback="", canal_fallback=""):
    info = normalitzar_url_video(url_video)
    if not info:
        return None
    plataforma, vid, url_neta = info
    titol_fb = html_lib.unescape(titol_fallback or "").strip()
    canal_fb = html_lib.unescape(canal_fallback or "").strip()

    try:
        if plataforma == "youtube":
            r = requests.get(
                "https://www.youtube.com/oembed",
                params={"url": url_neta, "format": "json"},
                headers={"User-Agent": BROWSER_HEADERS["User-Agent"]},
                timeout=10,
            )
            if r.status_code != 200:
                return None
            dades = r.json()
            titol = html_lib.unescape((dades.get("title") or "").strip()) or titol_fb
            canal = html_lib.unescape((dades.get("author_name") or "").strip()) or canal_fb
        else:
            r = requests.get(
                "https://vimeo.com/api/oembed.json",
                params={"url": url_neta},
                headers={
                    "User-Agent": BROWSER_HEADERS["User-Agent"],
                    "Referer": "https://uepmallorca.app",
                },
                timeout=10,
            )
            if r.status_code != 200:
                return None
            dades = r.json()
            if not dades.get("html"):
                return None
            titol = html_lib.unescape((dades.get("title") or "").strip())
            canal = html_lib.unescape((dades.get("author_name") or "").strip()) or canal_fb

        return {
            "plataforma": plataforma,
            "id": vid,
            "url": url_neta,
            "titol": titol,
            "titol_fallback": titol_fb,
            "canal": canal,
        }
    except Exception:
        return None


def cercar_trailer_youtube_api(titol_peli, titol_original="", any_actual=2026):
    if not _YT_API_ESTAT["activa"] or not YOUTUBE_API_KEY:
        return None

    consultes = [f"{titol_peli} trailer oficial español {any_actual}"]
    if titol_original and _normalitzar_clau_titol(titol_original) != _normalitzar_clau_titol(titol_peli):
        consultes.append(f"{titol_original} official trailer {any_actual}")

    valids = []
    vistos = set()

    for q in consultes:
        if not _YT_API_ESTAT["activa"]:
            break
        try:
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/search",
                params={
                    "part": "snippet",
                    "q": q,
                    "type": "video",
                    "videoEmbeddable": "true",
                    "regionCode": "ES",
                    "relevanceLanguage": "es",
                    "safeSearch": "moderate",
                    "maxResults": 5,
                    "key": YOUTUBE_API_KEY,
                },
                timeout=12,
            )
        except Exception as e:
            print(f"  [TRAILER YT API] Avís connexió cercant '{titol_peli}': {e}")
            continue

        if r.status_code in (400, 403, 429):
            detall = ""
            try:
                err_json = r.json().get("error", {})
                errors_list = err_json.get("errors") or []
                reasons = [er.get("reason", "") for er in errors_list if isinstance(er, dict)]
                detall = ",".join(filter(None, reasons)) or str(err_json.get("message", ""))[:120]
            except Exception:
                detall = (r.text or "")[:120]
            if r.status_code == 429 or any(
                k in detall.lower()
                for k in ("quota", "key", "limit", "accessnotconfigured", "disabled", "invalid")
            ):
                print(f"  [TRAILER YT API] Clau o quota no disponible ({r.status_code}: {detall}). Passant a grounding.")
                _YT_API_ESTAT["activa"] = False
                return None
            print(f"  [TRAILER YT API] Resposta HTTP {r.status_code}: {detall}")
            continue

        if r.status_code != 200:
            print(f"  [TRAILER YT API] Resposta HTTP {r.status_code} per '{titol_peli}'.")
            continue

        items = r.json().get("items") or []
        for item in items:
            vid = ((item.get("id") or {}).get("videoId") or "").strip()
            if not vid or vid in vistos:
                continue
            vistos.add(vid)
            snippet = item.get("snippet") or {}
            t_snip = html_lib.unescape((snippet.get("title") or "").strip())
            c_snip = html_lib.unescape((snippet.get("channelTitle") or "").strip())
            url_watch = f"https://www.youtube.com/watch?v={vid}"

            cand_pre = {
                "titol": t_snip,
                "titol_fallback": "",
                "canal": c_snip,
            }
            if not _compleix_relevancia_trailer(cand_pre, titol_peli, titol_original, any_actual):
                continue

            validat = validar_trailer_oembed(url_watch, titol_fallback=t_snip, canal_fallback=c_snip)
            if validat and _compleix_relevancia_trailer(validat, titol_peli, titol_original, any_actual):
                valids.append(validat)

        if valids:
            break

    if not valids:
        return None

    valids.sort(key=lambda v: puntuar_candidat_trailer(v, titol_peli, titol_original, any_actual), reverse=True)
    return valids[0]


def cercar_trailer_grounding(titol_peli, titol_original="", any_actual=2026, nomes_vimeo=True):
    nom_orig = (
        f" ({titol_original})"
        if titol_original and _normalitzar_clau_titol(titol_original) != _normalitzar_clau_titol(titol_peli)
        else ""
    )
    if nomes_vimeo:
        prompt = (
            f"Cerca a Vimeo (site:vimeo.com) el tràiler oficial o teaser "
            f"de la pel·lícula \"{titol_peli}\"{nom_orig} ({any_actual})."
        )
    else:
        prompt = (
            f"Cerca a Vimeo o YouTube el tràiler oficial (en espanyol, català o VOSE) "
            f"de la pel·lícula \"{titol_peli}\"{nom_orig} ({any_actual}). "
            f"Prioritza canals oficials de la distribuïdora o productora."
        )

    try:
        resp = generar_amb_fallback(
            client,
            MODELS_CERCA,
            prompt,
            types.GenerateContentConfig(
                tools=[{"google_search": {}}],
                temperature=0.0,
                max_output_tokens=2048,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
    except Exception as e:
        print(f"  [TRAILER GROUNDING] Avís cercant '{titol_peli}': {e}")
        return None

    urls_candidates = []
    if resp and getattr(resp, "candidates", None):
        meta = getattr(resp.candidates[0], "grounding_metadata", None)
        chunks = getattr(meta, "grounding_chunks", None) or []
        for ch in chunks:
            web = getattr(ch, "web", None)
            uri = getattr(web, "uri", None) if web else None
            t_chunk = html_lib.unescape((getattr(web, "title", "") or "").strip()) if web else ""
            if uri:
                url_real = resoldre_redirect_grounding(uri)
                norm = normalitzar_url_video(url_real)
                if norm and (not nomes_vimeo or norm[0] == "vimeo"):
                    urls_candidates.append((url_real, t_chunk))

    valids = []
    vistos = set()
    for url_real, t_chunk in urls_candidates:
        norm = normalitzar_url_video(url_real)
        if not norm or (norm[0], norm[1]) in vistos:
            continue
        vistos.add((norm[0], norm[1]))
        validat = validar_trailer_oembed(url_real, titol_fallback=t_chunk)
        if validat and _compleix_relevancia_trailer(validat, titol_peli, titol_original, any_actual):
            valids.append(validat)

    if not valids:
        return None

    valids.sort(key=lambda v: puntuar_candidat_trailer(v, titol_peli, titol_original, any_actual), reverse=True)
    return valids[0]


def _obtenir_llista_pelicules(article):
    pelicules = [
        p for p in (article.get("pelicules") or [])
        if isinstance(p, dict) and (p.get("titol") or "").strip()
    ]
    vistos = {_normalitzar_clau_titol(p["titol"]) for p in pelicules}

    html_raw = _normalitzar_marcadors_trailer(article.get("contingut_html") or "")
    for m in re.finditer(r"\[\[TRAILER:([^\]]+)\]\]", html_raw, re.IGNORECASE):
        t_marc = m.group(1).strip()
        clau = _normalitzar_clau_titol(t_marc)
        if t_marc and clau and clau not in vistos:
            vistos.add(clau)
            pelicules.append({"titol": t_marc, "titol_original": ""})
    return pelicules


def cercar_trailers_per_pelicules(pelicules, any_actual):
    """Retorna un mapa {clau_titol_normalitzat: trailer_dict} sense inventar URLs."""
    mapa_trailers = {}
    if not pelicules:
        return mapa_trailers

    for peli in pelicules[:MAX_TRAILERS_PER_ARTICLE]:
        if not isinstance(peli, dict):
            continue
        titol_peli = (peli.get("titol") or "").strip()
        titol_orig = (peli.get("titol_original") or "").strip()
        if not titol_peli:
            continue

        trailer = None
        if _YT_API_ESTAT["activa"] and YOUTUBE_API_KEY:
            trailer = cercar_trailer_youtube_api(titol_peli, titol_orig, any_actual)

        # Respatller via grounding: només Vimeo si la API de YouTube ha funcionat sense resultat;
        # Vimeo o YouTube si YOUTUBE_API_KEY no estava disponible o ha esgotat quota.
        if not trailer:
            trailer = cercar_trailer_grounding(
                titol_peli,
                titol_orig,
                any_actual,
                nomes_vimeo=(_YT_API_ESTAT["activa"] and bool(YOUTUBE_API_KEY)),
            )

        if trailer:
            canal_txt = trailer.get("canal") or "-"
            print(
                f"  [TRAILER OK] {titol_peli} -> {trailer['plataforma'].upper()} | "
                f"canal='{canal_txt}' | {trailer['url']} ('{trailer.get('titol', '')[:65]}')"
            )
            clau_es = _normalitzar_clau_titol(titol_peli)
            if clau_es:
                mapa_trailers[clau_es] = trailer
            if titol_orig:
                clau_orig = _normalitzar_clau_titol(titol_orig)
                if clau_orig:
                    mapa_trailers[clau_orig] = trailer
        else:
            print(f"  [TRAILER] Sense tràiler oficial validat per a '{titol_peli}'.")

    return mapa_trailers


def _trobar_trailer_al_mapa(clau_raw, mapa_trailers):
    clau = _normalitzar_clau_titol(clau_raw)
    if not clau:
        return None
    if clau in mapa_trailers:
        return mapa_trailers[clau]
    # Coincidència per subcadena només si és inequívoca
    coincidencies = [
        v for k, v in mapa_trailers.items()
        if k and len(k) >= 4 and (clau in k or k in clau)
    ]
    urls_uniques = {v["url"]: v for v in coincidencies}
    if len(urls_uniques) == 1:
        return next(iter(urls_uniques.values()))
    return None


def inserir_trailers_html(html, mapa_trailers):
    """Substitueix marcadors [[TRAILER:Títol]] per paràgrafs <p>URL</p> independents i retorna (html, n_inserits)."""
    if not html:
        return html, 0

    soup = BeautifulSoup(html, "html.parser")
    patro_marcador = re.compile(r"\[\[TRAILER:([^\]]+)\]\]", re.IGNORECASE)
    urls_inserides = set()

    for node in list(soup.find_all(string=patro_marcador)):
        if node.parent is None or node.parent.name in ("script", "style"):
            continue
        text_node = str(node)
        matches = list(patro_marcador.finditer(text_node))
        if not matches:
            continue

        urls_bloc = []
        for m in matches:
            trailer = _trobar_trailer_al_mapa(m.group(1), mapa_trailers)
            if trailer and trailer["url"] not in urls_inserides:
                urls_inserides.add(trailer["url"])
                urls_bloc.append(trailer["url"])

        parent_block = node.find_parent(["p", "blockquote", "ul", "ol"])
        anchor_insert = parent_block if parent_block is not None else node

        nou_text = re.sub(r"[ \t]{2,}", " ", patro_marcador.sub("", text_node))
        if node.previous_sibling is None:
            nou_text = nou_text.lstrip()
        if node.next_sibling is None:
            nou_text = nou_text.rstrip()

        if urls_bloc:
            cursor = anchor_insert
            for u in urls_bloc:
                new_p = soup.new_tag("p")
                new_p.string = u
                cursor.insert_after(new_p)
                cursor.insert_after("\n\n")
                cursor = new_p

        node.replace_with(nou_text)

        if (
            parent_block is not None
            and parent_block.name == "p"
            and not parent_block.get_text(strip=True)
            and not parent_block.find(["img", "a", "iframe"])
        ):
            parent_block.decompose()

    return str(soup), len(urls_inserides)


# --- CERCA DE DOSSIER, REDACCIÓ I PUBLICACIÓ ---

def cercar_dossier_estrenes(data_divendres, any_actual):
    avui_str = datetime.now().strftime("%d/%m/%Y")
    prompt_cerca = f"""
AVUI ÉS {avui_str}.
Cerca a Google les pel·lícules que s'estrenen aquest divendres {data_divendres} (any {any_actual}) a les sales de cinema de Mallorca:
CineCiutat (Palma), Aficine (Augusta, Ocimax Palma, Rívoli), Artesiete FAN (Palma), Cinesa Mallorca Fashion Outlet / Festival Park (Marratxí) i Ocine Premium Porto Pi (Palma).

REGLA CRÍTICA DE DATES:
- Verifica que siguin estrenes confirmades per al {data_divendres} i descarta pel·lícules d'anys anteriors ({any_actual - 1}, {any_actual - 2}, etc.).

Elabora un dossier informatiu detallat en text pla per a un periodista de cultura. Per a CADA pel·lícula, cerca i inclou obligatòriament:
- Títol exacte (i títol original si és estrangera).
- Direcció i guió.
- Repartiment principal (3-5 noms).
- País, gènere i context (si ve d'algun festival, si adapta una novel·la, etc.).
- Sinopsi completa (3-4 frases explicant bé l'argument i el conflicte).
- Sales concretes de Mallorca on es projecta i si té passis en VOSE.

PROHIBIT incloure referències ni atribucions a altres mitjans de comunicació o portals externs. No escriguis cap article encara, només el dossier ric en dades sobre les pel·lícules.
"""

    response = generar_amb_fallback(
        client,
        MODELS_CERCA,
        prompt_cerca,
        types.GenerateContentConfig(
            tools=[{"google_search": {}}],
            temperature=0.2,
            max_output_tokens=8192,
        ),
    )
    return getattr(response, "text", None) or ""


def redactar_estrenes_cat(data_divendres, dossier):
    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
- **IDIOMA OBLIGATORI — SEMPRE EN CATALÀ:** Encara que alguna fitxa del dossier estigui en castellà, tradueix i redacta TOT l'article íntegrament en català natural i normatiu (respectant únicament noms propis, sales i títols originals de pel·lícules).

Redacta una crònica periodística en català d'estrenes de cinema a Mallorca per al divendres {data_divendres} a partir, exclusivament, del dossier proporcionat, LLESTA PER PUBLICAR DIRECTAMENT al diari (sense notes internes, sense propostes de titulars i sense posts de xarxes dins del cos). Escriu amb rigor informatiu, precisió i pols periodístic real, organitzant la informació segons la piràmide invertida.

LLISTA NEGRA DE CLIXÉS I FÓRMULES DE IA PROHIBIDES (NO LES ESCRIGUIS MAI):
- PROHIBIT obrir amb frases buides o promocionals com *"la cartellera s'omple de..."*, *"un viatge emocional"*, *"una proposta imperdible"*, *"captivarà el públic"*, *"una cita ineludible"*, *"promet emocionar"*, *"experiència única"*, *"epicentre cultural"*, *"oferta variada"* o *"no es pot perdre"*. Entra DIRECTE als títols i fets concrets des de la primera paraula.
- PROHIBIT usar crosses burocràtiques o de farciment com *"equipament cultural"*, *"del territori"*, *"per a la ciutadania"*, *"per la seva banda"*, *"posa en valor"* ni tancaments genèrics.

TRACTAMENT DE LA INFORMACIÓ:
- Mirada periodística: Identifica l'estrena més potent o el fil conductor de la cartellera abans de redactar. Aquest fet marca l'enfocament del lead i l'ordre de la informació. Mantén un to clar, neutral, rigorós i imparcial. Mai emetis judicis de valor personals ni utilitzis la primera persona.
- Base estricta i zero retallades: Extreu TOTA la informació rellevant del dossier (títol original si n'hi ha, direcció, guió, repartiment principal, país, recorregut per festivals o origen literari, argument complet i sales/VOSE). NO inventis fets ni suposis dades fora del dossier.
- Protagonisme absolut per a les pel·lícules (80% cinema, 20% sales): Dedica el gruix de cada paràgraf a explicar bé de què va la pel·lícula, quin enfocament té, qui la dirigeix, qui la protagonitza i quin context cultural aporta. NO facis llistats mecànics ni paràgrafs buits parlant només de cines.
- Prohibit repetir fórmules ni dates: La data d'estrena ({data_divendres}) només s'escriu UNA vegada, al primer paràgraf (lead). NO repeteixis mai "també s'estrena divendres", "arriba a Espanya i Mallorca", etc. Per indicar les sales, fes servir una sola frase curta i natural al final del comentari de cada film (ex: "Es pot veure a <strong>CineCiutat</strong> i <strong>Augusta</strong> en VOSE.").
- Zero citacions d'altres mitjans: PROHIBIT citar o enllaçar altres diaris, revistes o portals externs.
- Estructura i estil: Piràmide invertida, 5W al lead, frases curtes i directes. Noms propis, sales de Mallorca i títols originals sense traduir. Escriu SEMPRE **"Palma"** (PROHIBIT "Palma de Mallorca").
- SEO i format HTML: Agrupa les pel·lícules en 3 blocs temàtics amb subtítols <h2> descriptius (sense H3 ni H4). Aplica negretes només amb <strong>...</strong> a directors, intèrprets clau, sales/municipis de Mallorca i la data d'estrena. NO afegeixis cap secció de "Dades pràctiques" ni línia <hr> al final.
- **MARCADORS DE TRÀILER (OBLIGATORI — NO INSERIR `<iframe>` NI URLs):**
  * Just després del comentari de CADA pel·lícula, afegeix un paràgraf independent amb aquest marcador exacte: `<p>[[TRAILER:Títol exacte de la pel·lícula]]</p>` (sense format addicional ni claudàtors interns).
  * El sistema substituirà automàticament aquest marcador pel tràiler oficial validat (YouTube o Vimeo) o l'eliminarà si no n'hi ha. PROHIBIT escriure cap URL de vídeo ni cap etiqueta `<iframe>`.
  * Llista totes les pel·lícules tractades dins la clau JSON `"pelicules"` amb el mateix `"titol"` exacte del marcador i `"titol_original"` si és estrangera.
- Optimització Yoast SEO: Defineix una "frase_clau" de 2 a 4 paraules (per exemple "estrenes cinema Mallorca" o el nom de la pel·lícula principal + "Mallorca") i assegura't que aquesta frase exacta apareix dins del "titol", dins del primer paràgraf (<p>) del text i dins de la "metadescripcio".

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura exacta:
{{
  "titol": "Titular periodístic atractiu de màxim 60 caràcters que inclogui la frase_clau",
  "frase_clau": "Frase clau objectiu SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de 125 a 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cinema", "Estrenes", "Mallorca", "Palma", "CineCiutat"],
  "pelicules": [
    {{"titol": "Títol exacte usat al marcador", "titol_original": "Títol original o buit"}}
  ],
  "contingut_html": "<p>Cos complet de l'article en HTML net...</p>"
}}
"""

    respuesta = generar_amb_fallback(
        client,
        MODELS_REDACCIO,
        dossier,
        types.GenerateContentConfig(
            system_instruction=prompt_sistema,
            temperature=0.25,
            max_output_tokens=16384,
            response_mime_type="application/json",
        ),
    )
    return _parsejar_json_segur(getattr(respuesta, "text", None) or "")


def publicar_wordpress(article, data_divendres, mapa_trailers=None):
    titol = normalitzar_toponim_palma((article.get("titol") or f"Estrenes de cinema a Mallorca ({data_divendres})").strip())
    contingut_net = limpiar_y_formatear_html(article["contingut_html"])
    contingut_net, n_inserits = inserir_trailers_html(contingut_net, mapa_trailers or {})
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))
    metadesc = normalitzar_toponim_palma((article.get("metadescripcio") or "").strip())
    frase_clau = normalitzar_toponim_palma((article.get("frase_clau") or "").strip())

    payload = {
        "title": titol,
        "content": contingut_net,
        "excerpt": metadesc,
        "status": ESTAT_PUBLICACIO,
        "categories": [CAT_CINEMA_ID],
        "featured_media": IMATGE_DESTACADA_ID,
        "tags": tag_ids,
        "meta": {
            "_yoast_wpseo_focuskw": frase_clau,
            "_yoast_wpseo_metadesc": metadesc,
        },
    }
    resp = peticio_wp("POST", "/posts", json_data=payload, timeout=(12, 45))
    if resp is None:
        raise RuntimeError("No s'ha rebut resposta de WordPress en publicar l'article de cinema.")
    resp.raise_for_status()
    dades = resp.json()
    print(
        f"Entrada creada ({ESTAT_PUBLICACIO})! [{titol}] ID: {dades.get('id')} "
        f"(Tràilers inserits: {n_inserits}) -> {dades.get('link')}"
    )


if __name__ == "__main__":
    if not comprovar_connexio_wp():
        raise SystemExit(1)

    divendres_dt = obtenir_divendres_dt()
    data_divendres = divendres_dt.strftime("%d/%m/%Y")
    any_actual = divendres_dt.year

    print(f"Cercant estrenes per al divendres {data_divendres}...")
    dossier = cercar_dossier_estrenes(data_divendres, any_actual)
    if dossier:
        article = redactar_estrenes_cat(data_divendres, dossier)
        if article and article.get("contingut_html"):
            if YOUTUBE_API_KEY:
                print("Cercant tràilers oficials (prioritat YouTube Data API v3, respatller Vimeo via grounding)...")
            else:
                print("Avís: YOUTUBE_API_KEY no definida. Cercant tràilers oficials mitjançant grounding (Vimeo/YouTube)...")
            pelicules = _obtenir_llista_pelicules(article)
            mapa_trailers = cercar_trailers_per_pelicules(pelicules, any_actual)
            publicar_wordpress(article, data_divendres, mapa_trailers=mapa_trailers)
