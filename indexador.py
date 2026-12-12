import os
import re
import json
import time
from urllib.parse import urljoin, urlparse
import urllib3
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from openai import OpenAI

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
load_dotenv()

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

FITXER_VECTORS = "hemeroteca_vectors.json"
MODEL_EMBEDDINGS = "text-embedding-3-small"

WP_POSTS_ENDPOINTS = [
    "https://uepmallorca.app/wp-json/wp/v2/posts",
    "https://uepmallorca.app/index.php?rest_route=/wp/v2/posts",
]

TAQUILLA_BASE_URL = "https://entradas.uepmallorca.app"
TAQUILLA_ENDPOINTS_API = [
    "https://entradas.uepmallorca.app/wp-json/wp/v2/product",
    "https://entradas.uepmallorca.app/wp-json/tribe/events/v1/events",
    "https://entradas.uepmallorca.app/wp-json/wp/v2/posts",
]

HEADERS_CHROME = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
}


def netejar_html_text(html_brut):
    if not html_brut:
        return ""
    text = BeautifulSoup(str(html_brut), "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def normalitzar_clau_url(url):
    return (url or "").strip().rstrip("/").lower()


def peticio_amb_reintents(url, params=None, intents=4, timeout=(15, 35)):
    ultim_error = None
    for intent in range(intents):
        try:
            try:
                r = requests.get(url, headers=HEADERS_CHROME, params=params, timeout=timeout, allow_redirects=True, verify=True)
            except requests.exceptions.SSLError:
                r = requests.get(url, headers=HEADERS_CHROME, params=params, timeout=timeout, allow_redirects=True, verify=False)

            if r.status_code == 429:
                espera = min(max(int(r.headers.get("Retry-After", 10 * (intent + 1))), 6), 35)
                print(f"  Avís límit temporal (429) a {url}. Esperant {espera}s...")
                time.sleep(espera)
                continue
            if r.status_code >= 500:
                raise RuntimeError(f"HTTP {r.status_code}")
            return r
        except Exception as e:
            ultim_error = e
            if intent < intents - 1:
                espera = 4 * (intent + 1)
                print(f"  Avís connexió ({intent + 1}/{intents}) a {url[:65]}: {e}. Reintentant en {espera}s...")
                time.sleep(espera)
    raise ultim_error or RuntimeError(f"No s'ha pogut connectar a {url}")


def carregar_cache_existent():
    if not os.path.exists(FITXER_VECTORS):
        return [], {}
    try:
        with open(FITXER_VECTORS, "r", encoding="utf-8") as f:
            dades = json.load(f)
        if not isinstance(dades, list):
            return [], {}
        mapa = {}
        for item in dades:
            clau = normalitzar_clau_url(item.get("enllac"))
            if clau and item.get("vector"):
                mapa[clau] = item
        return dades, mapa
    except Exception as e:
        print(f"Avís llegint {FITXER_VECTORS} previ: {e}")
        return [], {}


def descarregar_noticies_uep(total_pagines=6, per_pagina=50):
    print(f"1/3. Descarregant fins a {total_pagines * per_pagina} notícies d'UEP! Mallorca ({total_pagines} blocs de {per_pagina})...")
    noticies = []
    urls_vistes = set()

    for page in range(1, total_pagines + 1):
        params = {
            "per_page": per_pagina,
            "page": page,
            "status": "publish",
            "_fields": "id,date,title,excerpt,content,link",
        }
        resposta_ok = None
        for endpoint in WP_POSTS_ENDPOINTS:
            try:
                r = peticio_amb_reintents(endpoint, params=params, intents=3, timeout=(15, 35))
                if r.status_code == 200:
                    resposta_ok = r
                    break
                if r.status_code == 400:
                    # Fi de paginació a WordPress
                    resposta_ok = r
                    break
            except Exception as e:
                print(f"  Avís endpoint {endpoint} (pàg. {page}): {e}")

        if resposta_ok is None:
            print(f"  Avís: s'atura la paginació a la pàgina {page} per temps d'espera del servidor.")
            break
        if resposta_ok.status_code == 400:
            break

        posts = resposta_ok.json()
        if not isinstance(posts, list) or not posts:
            break

        for p in posts:
            enllac = (p.get("link") or "").strip()
            clau = normalitzar_clau_url(enllac)
            if not clau or clau in urls_vistes:
                continue
            urls_vistes.add(clau)

            titol = netejar_html_text(p.get("title", {}).get("rendered", ""))
            resum = netejar_html_text(p.get("excerpt", {}).get("rendered", ""))
            cos = netejar_html_text(p.get("content", {}).get("rendered", ""))
            if not resum:
                resum = cos[:320]

            if titol:
                noticies.append({
                    "tipus": "noticia",
                    "titol": titol,
                    "resum": resum[:450],
                    "contingut": cos[:1800],
                    "enllac": enllac,
                    "data": (p.get("date") or "")[:10],
                })

        print(f"  -> Pàgina {page}/{total_pagines} descarregada ({len(noticies)} notícies acumulades)")
        time.sleep(0.8)

    return noticies


def descarregar_taquilla_uep():
    print("2/3. Descarregant esdeveniments de taquilla (entradas.uepmallorca.app)...")
    esdeveniments = []
    urls_vistes = set()

    # Intent 1: API REST (WooCommerce / Tribe Events / WP Posts)
    for api_url in TAQUILLA_ENDPOINTS_API:
        try:
            r = peticio_amb_reintents(api_url, params={"per_page": 100}, intents=2, timeout=(12, 25))
            if r.status_code != 200:
                continue
            dades = r.json()
            llista = dades.get("events") if isinstance(dades, dict) else dades
            if not isinstance(llista, list) or not llista:
                continue

            for ev in llista:
                enllac = (ev.get("link") or ev.get("url") or "").strip()
                clau = normalitzar_clau_url(enllac)
                if not clau or clau in urls_vistes:
                    continue

                raw_titol = ev.get("title", {})
                titol = netejar_html_text(raw_titol.get("rendered", "") if isinstance(raw_titol, dict) else raw_titol)
                raw_desc = ev.get("excerpt", {}) or ev.get("description", "")
                resum = netejar_html_text(raw_desc.get("rendered", "") if isinstance(raw_desc, dict) else raw_desc)
                if not resum:
                    raw_content = ev.get("content", {})
                    resum = netejar_html_text(raw_content.get("rendered", "") if isinstance(raw_content, dict) else raw_content)[:350]

                if titol:
                    urls_vistes.add(clau)
                    esdeveniments.append({
                        "tipus": "entrada",
                        "titol": titol,
                        "resum": resum[:450],
                        "contingut": resum[:1500],
                        "enllac": enllac,
                        "data": (ev.get("start_date") or ev.get("date") or "")[:10],
                    })
            if esdeveniments:
                print(f"  -> {len(esdeveniments)} esdeveniments obtinguts via API de taquilla.")
                return esdeveniments
        except Exception:
            continue

    # Intent 2: Lectura directa de la cartellera HTML de entradas.uepmallorca.app/ca/
    for url_web in (f"{TAQUILLA_BASE_URL}/ca/", TAQUILLA_BASE_URL):
        try:
            r = peticio_amb_reintents(url_web, intents=3, timeout=(12, 25))
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = urljoin(url_web, a["href"].strip()).split("#")[0]
                low = href.lower()
                if not href.startswith(TAQUILLA_BASE_URL):
                    continue
                if any(bad in low for bad in ("/cart", "/carrito", "/checkout", "/finalitzar", "/mi-cuenta", "/el-meu-compte", "/wp-admin", "/wp-login", "cookies", "legal", "privaci")):
                    continue
                if href.rstrip("/") in (TAQUILLA_BASE_URL, f"{TAQUILLA_BASE_URL}/ca", f"{TAQUILLA_BASE_URL}/es"):
                    continue

                clau = normalitzar_clau_url(href)
                if clau in urls_vistes:
                    continue

                contenidor = a.find_parent(["article", "li", "div"]) or a
                titol = netejar_html_text(a.get_text(" ", strip=True))
                if len(titol) < 4:
                    h_tag = contenidor.find(["h2", "h3", "h4"])
                    if h_tag:
                        titol = netejar_html_text(h_tag.get_text(" ", strip=True))
                resum = netejar_html_text(contenidor.get_text(" ", strip=True))

                if len(titol) >= 4:
                    urls_vistes.add(clau)
                    esdeveniments.append({
                        "tipus": "entrada",
                        "titol": titol[:180],
                        "resum": resum[:450],
                        "contingut": resum[:1500],
                        "enllac": href,
                        "data": "",
                    })
            if esdeveniments:
                break
        except Exception as e:
            print(f"  Avís llegint web de taquilla {url_web}: {e}")

    print(f"  -> {len(esdeveniments)} esdeveniments de taquilla recollits.")
    return esdeveniments


def calcular_embeddings(items, mapa_cache):
    print("3/3. Generant i actualitzant vectors semàntics...")
    pendents_idx = []
    textos_pendents = []

    for idx, it in enumerate(items):
        clau = normalitzar_clau_url(it.get("enllac"))
        antic = mapa_cache.get(clau)
        if antic and antic.get("titol") == it.get("titol") and isinstance(antic.get("vector"), list) and antic["vector"]:
            it["vector"] = antic["vector"]
        else:
            text_emb = f"{it.get('titol', '')}. {it.get('resum', '')} {it.get('contingut', '')}".strip()[:4000]
            pendents_idx.append(idx)
            textos_pendents.append(text_emb)

    print(f"  -> Vectors reutilitzats de memòria cau: {len(items) - len(pendents_idx)} | Nous per calcular: {len(pendents_idx)}")

    if pendents_idx and client:
        mida_lot = 25
        for inici in range(0, len(pendents_idx), mida_lot):
            sub_idx = pendents_idx[inici:inici + mida_lot]
            sub_txt = textos_pendents[inici:inici + mida_lot]
            for intent in range(3):
                try:
                    resp = client.embeddings.create(model=MODEL_EMBEDDINGS, input=sub_txt)
                    for pos, emb_obj in enumerate(resp.data):
                        items[sub_idx[pos]]["vector"] = emb_obj.embedding
                    break
                except Exception as e:
                    print(f"  Avís OpenAI embeddings (intent {intent + 1}/3): {e}")
                    time.sleep(4 * (intent + 1))

    # Eliminar el camp auxiliar 'contingut' per mantenir el JSON lleuger
    for it in items:
        it.pop("contingut", None)

    return [it for it in items if isinstance(it.get("vector"), list) and it["vector"]]


def executar_indexador():
    dades_previes, mapa_cache = carregar_cache_existent()

    noticies = descarregar_noticies_uep(total_pagines=6, per_pagina=50)
    esdeveniments = descarregar_taquilla_uep()

    if not noticies and not esdeveniments:
        if dades_previes:
            print("Avís: no s'han pogut descarregar dades noves per tall temporal del servidor. Es conserva l'índex anterior intacte.")
            return
        raise RuntimeError("No s'han pogut obtenir notícies ni esdeveniments i no existeix còpia prèvia.")

    tots_elements = esdeveniments + noticies
    resultat_final = calcular_embeddings(tots_elements, mapa_cache)

    if not resultat_final and dades_previes:
        print("Avís: cap vector vàlid generat. Es conserva l'índex anterior.")
        return

    with open(FITXER_VECTORS, "w", encoding="utf-8") as f:
        json.dump(resultat_final, f, ensure_ascii=False)

    print(f"Indexació completada: {len(resultat_final)} elements desats a '{FITXER_VECTORS}' ({len(esdeveniments)} taquilla, {len(noticies)} notícies).")


if __name__ == "__main__":
    executar_indexador()
