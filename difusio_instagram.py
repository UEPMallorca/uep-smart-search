import os
import re
import io
import json
import time
import html as html_lib
import unicodedata
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance, ImageOps
from google import genai
from google.genai import types

# --- CONFIGURACIÓ ---
FITXER_REGISTRE = "instagram_publicats.json"
CATEGORIES_PERMESES_SLUGS = ("teatre", "literatura", "musica")
# IDs verificats al log de uepmallorca.app (estalvia 2 peticions a /categories en cada tanda)
CATEGORIES_PERMESES_MAP = {
    172: "literatura",
    165: "musica",
    167: "teatre",
}
# Prioritat si una mateixa notícia està marcada en més d'una de les 3 categories
ORDRE_PRIORITAT_CATS = ("teatre", "literatura", "musica")

# Finestra temporal i ritme per evitar publicar notícies antigues o fer ràfegues
DIES_ENRERE = 3
MAX_POSTS_PER_TANDA = 2
MAX_REGISTRE_IDS = 1500
PAUSA_MIN_ENTRE_PETICIONS_WP = 2.5

# Maquetació visual (1080x1350 = 4:5, proporció òptima del feed d'Instagram)
AMPLADA_IG = 1080
ALTURA_IG = 1350
GENERAR_TARJETA_AMB_TITULAR = True  # Canvia a False si prefereixes la foto neta sense text sobreposat

# Neteja de la imatge temporal pujada a WordPress (no afecta la imatge destacada del post)
ESBORRAR_MEDIA_TEMP_WP = True
# --------------------

DRY_RUN = os.environ.get("DRY_RUN", "false").strip().lower() == "true"

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_ALT_BASE_URL = "https://uepmallorca.app/index.php?rest_route=/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

WP_SESSION = requests.Session()
_ULTIMA_PETICIO_WP = 0.0

IG_USER_ID = (os.environ.get("IG_USER_ID") or "").strip()
IG_ACCESS_TOKEN = (os.environ.get("IG_ACCESS_TOKEN") or "").strip()
IG_API_MODE = (os.environ.get("IG_API_MODE") or "facebook").strip().lower()
IG_API_BASE = (
    "https://graph.instagram.com"
    if IG_API_MODE == "instagram"
    else "https://graph.facebook.com/v26.0"
)

GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
MODELS_REDACCIO = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"]

CATEGORIES_PERMESES_IDS_ENV = (os.environ.get("CATEGORIES_PERMESES_IDS") or "").strip()

ESTIL_CATEGORIES = {
    "teatre": {
        "etiqueta": "TEATRE",
        "color_badge": (196, 54, 68),
        "hashtags": ["#TeatreMallorca", "#Teatre", "#ArtsEscèniques"],
    },
    "literatura": {
        "etiqueta": "LITERATURA",
        "color_badge": (38, 118, 114),
        "hashtags": ["#LiteraturaMallorca", "#Llibres", "#LiteraturaCatalana"],
    },
    "musica": {
        "etiqueta": "MÚSICA",
        "color_badge": (198, 130, 32),
        "hashtags": ["#MúsicaMallorca", "#ConcertsMallorca", "#MúsicaEnDirecte"],
    },
}

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ca-ES,ca;q=0.9,es;q=0.8,en;q=0.7",
}

FONTS_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
)
FONTS_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
)


def _norm_ascii(text):
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", html_lib.unescape(str(text)).lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def normalitzar_toponim_palma(text):
    if not text:
        return ""
    return re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", text, flags=re.IGNORECASE)


def _html_a_text(fragment_html):
    if not fragment_html:
        return ""
    soup = BeautifulSoup(fragment_html, "html.parser")
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", html_lib.unescape(text)).strip()


def _carregar_font(mida, bold=True):
    rutes = FONTS_BOLD if bold else FONTS_REGULAR
    for ruta in rutes:
        if os.path.exists(ruta):
            try:
                return ImageFont.truetype(ruta, mida)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=mida)
    except TypeError:
        return ImageFont.load_default()


def _respectar_pausa_wp():
    global _ULTIMA_PETICIO_WP
    if _ULTIMA_PETICIO_WP > 0:
        transcorregut = time.monotonic() - _ULTIMA_PETICIO_WP
        if transcorregut < PAUSA_MIN_ENTRE_PETICIONS_WP:
            time.sleep(PAUSA_MIN_ENTRE_PETICIONS_WP - transcorregut)


def _parsejar_retry_after(valor, per_defecte=20):
    if not valor:
        return per_defecte
    txt = str(valor).strip()
    if txt.isdigit():
        return min(max(int(txt), 5), 60)
    try:
        dt = parsedate_to_datetime(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        segons = int((dt - datetime.now(timezone.utc)).total_seconds())
        return min(max(segons, 5), 60)
    except Exception:
        return per_defecte


def _resum_resposta_429(r):
    parts = []
    for hdr in (
        "Server",
        "Retry-After",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "CF-Ray",
        "X-LiteSpeed-Cache",
    ):
        val = r.headers.get(hdr)
        if val:
            parts.append(f"{hdr}={val}")
    cos_net = re.sub(
        r"\s+",
        " ",
        BeautifulSoup(r.text or "", "html.parser").get_text(" ", strip=True),
    )[:220]
    info_hdr = ", ".join(parts) if parts else "sense capçaleres de límit"
    return f"{info_hdr} | cos='{cos_net}'"


def carregar_registre():
    if os.path.exists(FITXER_REGISTRE):
        try:
            with open(FITXER_REGISTRE, "r", encoding="utf-8") as f:
                dades = json.load(f)
            if isinstance(dades, dict):
                return {str(k): v for k, v in dades.items()}
            if isinstance(dades, list):
                return {str(x): {"data": ""} for x in dades}
        except Exception as e:
            print(f"Avís llegint {FITXER_REGISTRE}: {e}")
    return {}


def desar_registre(registre_dict):
    claus = list(registre_dict.keys())[-MAX_REGISTRE_IDS:]
    retallat = {k: registre_dict[k] for k in claus}
    with open(FITXER_REGISTRE, "w", encoding="utf-8") as f:
        json.dump(retallat, f, ensure_ascii=False, indent=2)


def peticio_wp(metode, ruta, params=None, json_data=None, files=None, data_form=None, timeout=(10, 40)):
    global _ULTIMA_PETICIO_WP
    headers = {"User-Agent": BROWSER_HEADERS["User-Agent"]}
    endpoints = [f"{WP_BASE_URL}{ruta}", f"{WP_ALT_BASE_URL}{ruta}"]
    ultim_error = None
    max_intents_429 = 2

    for endpoint in endpoints:
        timeouts_conn = 0
        tallar_endpoints = False
        for intent in range(3):
            _respectar_pausa_wp()
            try:
                files_actual = None
                if files:
                    nom_f, bytes_f, mime_f = files
                    files_actual = {"file": (nom_f, io.BytesIO(bytes_f), mime_f)}

                r = WP_SESSION.request(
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
                    print(f"  [429 DIAG] {ruta} -> {_resum_resposta_429(r)}")
                    ultim_error = RuntimeError(f"HTTP 429 a {endpoint}")
                    tallar_endpoints = True  # Mateix servidor/límit: index.php?rest_route= no evita el 429
                    if intent < max_intents_429 - 1:
                        espera = _parsejar_retry_after(r.headers.get("Retry-After"), per_defecte=20)
                        print(f"  Avís límit temporal WP (429) a {ruta}. Esperant {espera}s (intent {intent + 1}/{max_intents_429})...")
                        time.sleep(espera)
                        continue
                    break
                if r.status_code >= 500:
                    ultim_error = RuntimeError(f"HTTP {r.status_code} a {endpoint}")
                    if intent < 2:
                        time.sleep(4 * (intent + 1))
                        continue
                    break
                return r
            except requests.exceptions.ConnectTimeout as e:
                ultim_error = e
                timeouts_conn += 1
                if timeouts_conn < 2:
                    time.sleep(4)
                else:
                    tallar_endpoints = True
                    break
            except Exception as e:
                ultim_error = e
                if intent < 2:
                    time.sleep(4 * (intent + 1))
            finally:
                _ULTIMA_PETICIO_WP = time.monotonic()
        if tallar_endpoints:
            break
    if ultim_error:
        raise ultim_error
    return None


def resoldre_categories_permeses():
    """Retorna {cat_id_int: clau_normalitzada ('teatre'|'literatura'|'musica')}."""
    if not CATEGORIES_PERMESES_IDS_ENV and CATEGORIES_PERMESES_MAP:
        mapa = dict(CATEGORIES_PERMESES_MAP)
        resum = ", ".join(f"{cid}->{clau}" for cid, clau in mapa.items())
        print(f"Categories actives per a Instagram (configuració fixa): {resum}")
        return mapa

    r = peticio_wp("GET", "/categories", params={"per_page": 100}, timeout=(10, 30))
    if r is None or r.status_code != 200:
        raise RuntimeError(f"No s'han pogut obtenir les categories de WordPress (HTTP {r.status_code if r else 'sense resposta'}).")

    totes = r.json()
    mapa = {}
    trobades_claus = set()

    if CATEGORIES_PERMESES_IDS_ENV:
        ids_manual = {
            int(x.strip()) for x in CATEGORIES_PERMESES_IDS_ENV.split(",")
            if x.strip().isdigit()
        }
        for c in totes:
            cid = int(c["id"])
            if cid in ids_manual:
                slug_norm = _norm_ascii(c.get("slug", ""))
                nom_norm = _norm_ascii(c.get("name", ""))
                clau = slug_norm if slug_norm in CATEGORIES_PERMESES_SLUGS else (
                    nom_norm if nom_norm in CATEGORIES_PERMESES_SLUGS else "teatre"
                )
                mapa[cid] = clau
                trobades_claus.add(clau)
        return mapa

    for c in totes:
        slug_norm = _norm_ascii(c.get("slug", ""))
        if slug_norm in CATEGORIES_PERMESES_SLUGS:
            mapa[int(c["id"])] = slug_norm
            trobades_claus.add(slug_norm)

    for c in totes:
        cid = int(c["id"])
        if cid in mapa:
            continue
        nom_norm = _norm_ascii(c.get("name", ""))
        if nom_norm in CATEGORIES_PERMESES_SLUGS and nom_norm not in trobades_claus:
            mapa[cid] = nom_norm
            trobades_claus.add(nom_norm)

    faltants = [s for s in CATEGORIES_PERMESES_SLUGS if s not in trobades_claus]
    if faltants:
        disponibles = ", ".join(f"{c['id']}:{c['slug']} ({c['name']})" for c in totes)
        print(f"Avís: no s'han trobat aquestes categories exactes: {faltants}")
        print(f"Categories disponibles a WP: {disponibles}")

    if not mapa:
        raise RuntimeError("Cap de les categories permeses (teatre, literatura, musica) s'ha pogut resoldre.")

    resum = ", ".join(f"{cid}->{clau}" for cid, clau in mapa.items())
    print(f"Categories actives per a Instagram: {resum}")
    return mapa


def obtenir_posts_candidats(mapa_categories):
    """Obté posts recents publicats exclusivament en Teatre, Literatura o Música (sense _embed per alleugerir la crida)."""
    cat_ids_str = ",".join(str(cid) for cid in mapa_categories.keys())
    des_de_iso = (datetime.now(timezone.utc) - timedelta(days=DIES_ENRERE)).strftime("%Y-%m-%dT%H:%M:%S")

    r = peticio_wp(
        "GET",
        "/posts",
        params={
            "status": "publish",
            "categories": cat_ids_str,
            "after": des_de_iso,
            "per_page": 12,
            "orderby": "date",
            "order": "desc",
            "_fields": "id,date,title,excerpt,content,categories,featured_media",
        },
        timeout=(10, 40),
    )
    if r is None or r.status_code != 200:
        raise RuntimeError(f"Error llegint entrades de WordPress (HTTP {r.status_code if r else 'sense resposta'}).")

    return r.json()


def triar_categoria_principal(post, mapa_categories):
    ids_post = set(int(x) for x in (post.get("categories") or []))
    matching = {mapa_categories[cid] for cid in ids_post if cid in mapa_categories}
    if not matching:
        return None
    for clau in ORDRE_PRIORITAT_CATS:
        if clau in matching:
            return clau
    return next(iter(matching))


def obtenir_url_imatge_destacada(post):
    media_id = int(post.get("featured_media") or 0)
    if not media_id:
        return ""

    embedded = post.get("_embedded") or {}
    llista_media = embedded.get("wp:featuredmedia") or []
    if llista_media and isinstance(llista_media[0], dict):
        src = (llista_media[0].get("source_url") or "").strip()
        if src:
            return src

    r = peticio_wp("GET", f"/media/{media_id}", params={"_fields": "id,source_url"}, timeout=(10, 25))
    if r is not None and r.status_code == 200:
        return (r.json().get("source_url") or "").strip()
    return ""


def _embolic_linies_text(draw, text, font, amplada_max, max_linies=3):
    paraules = text.split()
    linies = []
    actual = ""

    for paraula in paraules:
        prova = f"{actual} {paraula}".strip()
        ample = draw.textbbox((0, 0), prova, font=font)[2]
        if ample <= amplada_max or not actual:
            actual = prova
        else:
            linies.append(actual)
            actual = paraula
            if len(linies) == max_linies - 1:
                break

    if actual:
        linies.append(actual)

    usades = sum(len(l.split()) for l in linies)
    if usades < len(paraules) and linies:
        darrera = linies[-1].rstrip(".,;: ")
        while darrera and draw.textbbox((0, 0), f"{darrera}…", font=font)[2] > amplada_max:
            parts = darrera.split()
            if len(parts) > 1:
                darrera = " ".join(parts[:-1]).rstrip(".,;: ")
            else:
                darrera = darrera[:-1]
        linies[-1] = f"{darrera}…" if darrera else "…"

    return linies[:max_linies]


def adaptar_imatge_instagram(url_imatge, titol, categoria_clau):
    """Descarrega la imatge (encara que sigui WebP/PNG) i genera un JPEG RGB 1080x1350 (< 7,5 MB)."""
    global _ULTIMA_PETICIO_WP
    _respectar_pausa_wp()
    try:
        r = WP_SESSION.get(
            url_imatge,
            headers={"User-Agent": BROWSER_HEADERS["User-Agent"], "Accept": "image/*,*/*;q=0.8"},
            timeout=25,
        )
        if r.status_code == 429:
            print(f"  [429 DIAG] {url_imatge} -> {_resum_resposta_429(r)}")
        r.raise_for_status()
    finally:
        _ULTIMA_PETICIO_WP = time.monotonic()

    img = Image.open(io.BytesIO(r.content))
    img = ImageOps.exif_transpose(img)

    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        fons_base = Image.new("RGB", rgba.size, (18, 22, 28))
        fons_base.paste(rgba, mask=rgba.split()[3])
        img_rgb = fons_base
    else:
        img_rgb = img.convert("RGB")

    # Fons desenfocat 4:5 (1080x1350)
    fons = ImageOps.fit(img_rgb, (AMPLADA_IG, ALTURA_IG), method=Image.Resampling.LANCZOS)
    fons = fons.filter(ImageFilter.GaussianBlur(radius=30))
    fons = ImageEnhance.Brightness(fons).enhance(0.46 if GENERAR_TARJETA_AMB_TITULAR else 0.62)

    if GENERAR_TARJETA_AMB_TITULAR:
        marge_x = 46
        zona_foto_top = 48
        zona_foto_max_w = AMPLADA_IG - (marge_x * 2)
        zona_foto_max_h = 820

        escala = min(zona_foto_max_w / float(img_rgb.width), zona_foto_max_h / float(img_rgb.height))
        nou_w = max(1, int(img_rgb.width * escala))
        nou_h = max(1, int(img_rgb.height * escala))
        davant = img_rgb.resize((nou_w, nou_h), Image.Resampling.LANCZOS)

        pos_x = (AMPLADA_IG - nou_w) // 2
        pos_y = zona_foto_top + (zona_foto_max_h - nou_h) // 2
        fons.paste(davant, (pos_x, pos_y))

        # Degradat inferior fosc per garantir contrast del titular
        canvas_rgba = fons.convert("RGBA")
        overlay = Image.new("RGBA", (AMPLADA_IG, ALTURA_IG), (0, 0, 0, 0))
        d_ov = ImageDraw.Draw(overlay)
        y_inici_grad = 760
        for y in range(y_inici_grad, ALTURA_IG):
            prog = (y - y_inici_grad) / float(ALTURA_IG - y_inici_grad)
            alpha = int(min(238, (prog ** 1.35) * 245))
            d_ov.line([(0, y), (AMPLADA_IG, y)], fill=(12, 15, 22, alpha))

        composat = Image.alpha_composite(canvas_rgba, overlay).convert("RGB")
        draw = ImageDraw.Draw(composat)

        cfg_cat = ESTIL_CATEGORIES.get(categoria_clau, ESTIL_CATEGORIES["teatre"])
        font_badge = _carregar_font(28, bold=True)
        font_titol = _carregar_font(54, bold=True)
        font_peu = _carregar_font(26, bold=False)

        x_text = 64
        amplada_text = AMPLADA_IG - (x_text * 2)

        # Pastilla de categoria
        etiqueta = cfg_cat["etiqueta"]
        bbox_b = draw.textbbox((0, 0), etiqueta, font=font_badge)
        b_w = bbox_b[2] - bbox_b[0]
        b_h = bbox_b[3] - bbox_b[1]
        y_badge = 918
        draw.rounded_rectangle(
            [x_text, y_badge, x_text + b_w + 38, y_badge + b_h + 22],
            radius=10,
            fill=cfg_cat["color_badge"],
        )
        draw.text((x_text + 19, y_badge + 8 - bbox_b[1]), etiqueta, font=font_badge, fill=(255, 255, 255))

        # Titular (màx. 3 línies)
        linies = _embolic_linies_text(draw, normalitzar_toponim_palma(titol), font_titol, amplada_text, max_linies=3)
        y_cursor = y_badge + b_h + 52
        for linia in linies:
            draw.text((x_text, y_cursor), linia, font=font_titol, fill=(255, 255, 255))
            y_cursor += 68

        # Peu discret de marca
        draw.line([(x_text, 1254), (AMPLADA_IG - x_text, 1254)], fill=(255, 255, 255), width=1)
        draw.text((x_text, 1272), "UEP! MALLORCA  ·  uepmallorca.app", font=font_peu, fill=(220, 224, 230))
        img_final = composat
    else:
        escala = min((AMPLADA_IG - 32) / float(img_rgb.width), (ALTURA_IG - 32) / float(img_rgb.height))
        nou_w = max(1, int(img_rgb.width * escala))
        nou_h = max(1, int(img_rgb.height * escala))
        davant = img_rgb.resize((nou_w, nou_h), Image.Resampling.LANCZOS)
        fons.paste(davant, ((AMPLADA_IG - nou_w) // 2, (ALTURA_IG - nou_h) // 2))
        img_final = fons

    # Garantir JPEG <= 7,5 MB (límit oficial de la API: 8 MB)
    for qualitat in (90, 84, 78, 72):
        buf = io.BytesIO()
        img_final.save(buf, format="JPEG", quality=qualitat, optimize=True)
        dades = buf.getvalue()
        if len(dades) <= 7_500_000:
            return dades

    buf = io.BytesIO()
    img_final.save(buf, format="JPEG", quality=65, optimize=True)
    return buf.getvalue()


def _caption_respatller(titol, extracte, categoria_clau):
    cfg = ESTIL_CATEGORIES.get(categoria_clau, ESTIL_CATEGORIES["teatre"])
    resum = normalitzar_toponim_palma(extracte or "").strip()
    if len(resum) > 360:
        resum = resum[:357].rsplit(" ", 1)[0] + "…"
    tags = " ".join(cfg["hashtags"] + ["#CulturaMallorca", "#Mallorca", "#UEPMallorca"])
    blocs = [f"{normalitzar_toponim_palma(titol)}"]
    if resum:
        blocs.append(resum)
    blocs.append("Tota la informació i detalls a l'enllaç de la bio.")
    blocs.append(tags)
    return "\n\n".join(blocs)[:2200]


def generar_caption_instagram(titol, extracte, text_cos, categoria_clau):
    if not client:
        return _caption_respatller(titol, extracte, categoria_clau)

    cfg = ESTIL_CATEGORIES.get(categoria_clau, ESTIL_CATEGORIES["teatre"])
    tags_base = " ".join(cfg["hashtags"] + ["#CulturaMallorca", "#Mallorca", "#UEPMallorca"])

    prompt = f"""
Redacta un text per a una publicació del feed d'Instagram d'UEP! Mallorca en **català natural i normatiu**.

DADES REALS DE LA NOTÍCIA (NO INVENTIS RES):
- Categoria: {cfg['etiqueta']}
- Titular: {titol}
- Extracte: {extracte}
- Cos (fragment): {text_cos[:2400]}

REGLES ESTRICTES:
1. Entre 3 i 5 frases curtes en total (màxim ~700 caràcters abans dels hashtags).
2. Entra directe al fet concret (qui, què, data i lloc si consten a la notícia).
3. PROHIBIT clixés buits com "cita ineludible", "vetllada màgica", "viatge sonor", "per a tots els públics" o excés d'emojis (màxim 2 emojis discrets).
4. Escriu SEMPRE "Palma" (PROHIBIT "Palma de Mallorca").
5. NO escriguis cap URL (ni http:// ni https://), perquè a Instagram els enllaços del peu de foto no es poden clicar. Tanca el text amb una crida natural com: "Tota la notícia completa a l'enllaç de la bio."
6. Acaba amb una línia separada de 5 a 7 hashtags en català partint d'aquests ({tags_base}) i afegint-ne 1 o 2 propis del protagonista o municipi si escau.
7. Retorna NOMÉS el text final llest per publicar, sense cometes ni comentaris previs.
"""
    ultim_error = None
    for model_name in MODELS_REDACCIO:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.35,
                    max_output_tokens=600,
                ),
            )
            txt = (getattr(resp, "text", None) or "").strip()
            txt = re.sub(r"https?://\S+", "", txt)
            txt = normalitzar_toponim_palma(re.sub(r"[ \t]{2,}", " ", txt)).strip()
            if len(txt) >= 40:
                return txt[:2200]
        except Exception as e:
            err_str = str(e)
            if any(cod in err_str for cod in ("404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")):
                ultim_error = e
                continue
            print(f"  Avís generant caption amb {model_name}: {e}")
            break

    if ultim_error:
        print(f"  Avís: Gemini no disponible ({ultim_error}), usant caption de respatller.")
    return _caption_respatller(titol, extracte, categoria_clau)


def pujar_jpeg_temporal_wp(post_id, jpeg_bytes, titol):
    nom_fitxer = f"ig-tmp-{post_id}-{int(time.time())}.jpg"
    r = peticio_wp(
        "POST",
        "/media",
        files=(nom_fitxer, jpeg_bytes, "image/jpeg"),
        data_form={"title": f"IG tmp {titol[:50]}", "alt_text": titol[:250]},
        timeout=(10, 45),
    )
    if r is None or r.status_code not in (200, 201):
        codi = r.status_code if r is not None else "sense resposta"
        detall = (r.text[:250] if r is not None else "")
        raise RuntimeError(f"Error pujant JPEG temporal a WP (HTTP {codi}): {detall}")

    dades = r.json()
    return int(dades["id"]), (dades.get("source_url") or "").strip()


def esborrar_media_temporal_wp(media_id):
    if not media_id or not ESBORRAR_MEDIA_TEMP_WP:
        return
    try:
        r = peticio_wp("DELETE", f"/media/{int(media_id)}", params={"force": "true"}, timeout=(10, 25))
        if r is not None and r.status_code in (200, 204):
            print(f"  [WP MEDIA] Imatge temporal ID {media_id} eliminada.")
        else:
            codi = r.status_code if r is not None else "sense resposta"
            print(f"  [WP MEDIA] Avís eliminant imatge temporal ID {media_id} (HTTP {codi}).")
    except Exception as e:
        print(f"  [WP MEDIA] Avís eliminant imatge temporal ID {media_id}: {e}")


def comprovar_url_jpeg_publica(url):
    """Comprova que una petició neutra (com la de Meta, sense Accept: image/webp) rebi image/jpeg."""
    global _ULTIMA_PETICIO_WP
    headers = {"User-Agent": "curl/8.0.1", "Accept": "*/*"}
    _respectar_pausa_wp()
    try:
        r = requests.head(url, headers=headers, allow_redirects=True, timeout=12)
        if r.status_code in (403, 405, 501):
            _ULTIMA_PETICIO_WP = time.monotonic()
            _respectar_pausa_wp()
            with requests.get(url, headers=headers, allow_redirects=True, stream=True, timeout=12) as r_get:
                status = r_get.status_code
                ctype = (r_get.headers.get("Content-Type") or "").lower()
        else:
            status = r.status_code
            ctype = (r.headers.get("Content-Type") or "").lower()

        if status != 200:
            print(f"  [IMG CHECK] ATENCIÓ: {url} retorna HTTP {status}.")
            return False
        if "jpeg" not in ctype and "jpg" not in ctype:
            print(f"  [IMG CHECK] ATENCIÓ: Content-Type='{ctype}' (Meta exigeix image/jpeg; revisa WebP Express / CDN).")
            return False
        return True
    except Exception as e:
        print(f"  [IMG CHECK] Avís comprovant URL pública ({e}). Intentant publicar igualment...")
        return True
    finally:
        _ULTIMA_PETICIO_WP = time.monotonic()


def _formatejar_error_meta(r):
    try:
        err = r.json().get("error", {})
        codi = err.get("code")
        msg = err.get("message", r.text[:250])
        if codi == 190:
            return f"TOKEN CADUCAT O INVÀLID (code=190): {msg}"
        return f"code={codi} | {msg}"
    except Exception:
        return (r.text or "")[:300]


def comprovar_quota_instagram():
    try:
        r = requests.get(
            f"{IG_API_BASE}/{IG_USER_ID}/content_publishing_limit",
            params={"fields": "quota_usage,config", "access_token": IG_ACCESS_TOKEN},
            timeout=15,
        )
        if r.status_code != 200:
            print(f"Avís consultant quota IG (HTTP {r.status_code}): {_formatejar_error_meta(r)}")
            return None
        data = r.json().get("data") or []
        if data:
            usada = int(data[0].get("quota_usage", 0))
            total = int((data[0].get("config") or {}).get("quota_total", 50))
            print(f"Quota Instagram 24h: {usada}/{total}")
            return max(0, total - usada)
    except Exception as e:
        print(f"Avís consultant quota IG: {e}")
    return None


def publicar_imatge_instagram(image_url_jpeg, caption, alt_text=""):
    # 1) Crear contenidor de media
    payload = {
        "image_url": image_url_jpeg,
        "caption": caption[:2200],
        "access_token": IG_ACCESS_TOKEN,
    }
    if alt_text:
        payload["alt_text"] = alt_text[:1000]

    r1 = requests.post(f"{IG_API_BASE}/{IG_USER_ID}/media", data=payload, timeout=25)
    if r1.status_code != 200:
        raise RuntimeError(f"Error creant contenidor IG (HTTP {r1.status_code}): {_formatejar_error_meta(r1)}")
    creation_id = r1.json().get("id")
    if not creation_id:
        raise RuntimeError(f"Resposta inesperada creant contenidor IG: {r1.text[:250]}")

    # 2) Esperar processament de la imatge per part de Meta
    for _ in range(12):
        r_st = requests.get(
            f"{IG_API_BASE}/{creation_id}",
            params={"fields": "status_code", "access_token": IG_ACCESS_TOKEN},
            timeout=15,
        )
        if r_st.status_code != 200:
            raise RuntimeError(f"Error consultant estat contenidor IG (HTTP {r_st.status_code}): {_formatejar_error_meta(r_st)}")
        estat = r_st.json().get("status_code")
        if estat == "FINISHED":
            break
        if estat in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Contenidor IG en estat {estat}: {r_st.text[:250]}")
        time.sleep(3)
    else:
        raise RuntimeError(f"Temps exhaurit esperant processament IG del contenidor {creation_id}.")

    # 3) Publicar contenidor
    r2 = requests.post(
        f"{IG_API_BASE}/{IG_USER_ID}/media_publish",
        data={"creation_id": creation_id, "access_token": IG_ACCESS_TOKEN},
        timeout=25,
    )
    if r2.status_code != 200:
        raise RuntimeError(f"Error publicant a IG (HTTP {r2.status_code}): {_formatejar_error_meta(r2)}")

    ig_media_id = r2.json().get("id")
    if not ig_media_id:
        raise RuntimeError(f"Resposta inesperada a media_publish IG: {r2.text[:250]}")
    return str(ig_media_id)


def executar_difusio_instagram():
    if not DRY_RUN and (not IG_USER_ID or not IG_ACCESS_TOKEN):
        raise RuntimeError("Falten IG_USER_ID i/o IG_ACCESS_TOKEN (necessaris quan DRY_RUN=false).")

    print(f"Iniciant difusió Instagram (mode={IG_API_MODE}, endpoint={IG_API_BASE}, dry_run={DRY_RUN})...")

    registre = carregar_registre()
    mapa_cats = resoldre_categories_permeses()

    disponibles_quota = None
    if not DRY_RUN:
        disponibles_quota = comprovar_quota_instagram()
        if disponibles_quota == 0:
            print("Quota diària d'Instagram esgotada per avui. Sortint sense error.")
            return

    posts = obtenir_posts_candidats(mapa_cats)
    print(f"Entrades recents (darrers {DIES_ENRERE} dies) en Teatre/Literatura/Música: {len(posts)}")

    pendents = []
    for p in posts:
        pid = str(p.get("id"))
        if pid in registre:
            continue
        cat_clau = triar_categoria_principal(p, mapa_cats)
        if not cat_clau:
            continue
        if not int(p.get("featured_media") or 0):
            print(f"  [SALTADA] ID {pid} sense imatge destacada (obligatòria a Instagram).")
            continue
        pendents.append((p, cat_clau))

    # Publicam primer la més antiga entre les pendents per mantenir ordre cronològic
    pendents.reverse()

    limit_tanda = MAX_POSTS_PER_TANDA
    if disponibles_quota is not None:
        limit_tanda = min(limit_tanda, disponibles_quota)
    seleccionats = pendents[:limit_tanda]

    if not seleccionats:
        print("Cap entrada nova pendent de publicar a Instagram.")
        return

    publicats_tanda = 0
    error_fatal = False

    for post, cat_clau in seleccionats:
        pid = str(post["id"])
        titol = normalitzar_toponim_palma(_html_a_text((post.get("title") or {}).get("rendered", "")))
        extracte = normalitzar_toponim_palma(_html_a_text((post.get("excerpt") or {}).get("rendered", "")))
        cos_text = normalitzar_toponim_palma(_html_a_text((post.get("content") or {}).get("rendered", "")))

        print(f"\nProcessant [{cat_clau.upper()}] ID {pid}: {titol}")
        media_tmp_id = None

        try:
            url_img_wp = obtenir_url_imatge_destacada(post)
            if not url_img_wp:
                print(f"  [SALTADA] No s'ha pogut obtenir source_url de la portada per a ID {pid}.")
                continue

            jpeg_bytes = adaptar_imatge_instagram(url_img_wp, titol, cat_clau)
            caption = generar_caption_instagram(titol, extracte, cos_text, cat_clau)
            alt_text = f"{ESTIL_CATEGORIES[cat_clau]['etiqueta']}: {titol}"

            if DRY_RUN:
                nom_preview = f"preview_ig_{pid}.jpg"
                with open(nom_preview, "wb") as f:
                    f.write(jpeg_bytes)
                print(f"  [DRY_RUN] Imatge desada: {nom_preview} ({len(jpeg_bytes) // 1024} KB, {AMPLADA_IG}x{ALTURA_IG})")
                print(f"  [DRY_RUN] Caption:\n---\n{caption}\n---")
                publicats_tanda += 1
                continue

            media_tmp_id, url_tmp_jpeg = pujar_jpeg_temporal_wp(pid, jpeg_bytes, titol)
            print(f"  [WP MEDIA] JPEG temporal pujat (ID {media_tmp_id}): {url_tmp_jpeg}")
            comprovar_url_jpeg_publica(url_tmp_jpeg)

            ig_media_id = publicar_imatge_instagram(url_tmp_jpeg, caption, alt_text=alt_text)
            print(f"  [IG OK] Publicat! IG Media ID: {ig_media_id}")

            registre[pid] = {
                "ig_id": ig_media_id,
                "categoria": cat_clau,
                "titol": titol[:120],
                "data": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            desar_registre(registre)
            publicats_tanda += 1

            # Dona un petit marge a Meta abans d'eliminar el fitxer temporal
            time.sleep(4)
        except requests.exceptions.ConnectTimeout as e:
            print(f"  Tall ràpid per ConnectTimeout amb WordPress processant ID {pid}: {e}")
            error_fatal = True
            break
        except Exception as e:
            print(f"  Error publicant ID {pid} a Instagram: {e}")
            error_fatal = True
            if "code=190" in str(e) or "HTTP 429" in str(e):
                break
        finally:
            if media_tmp_id:
                esborrar_media_temporal_wp(media_tmp_id)

    print(f"\nTanda Instagram finalitzada. Processades en aquesta execució: {publicats_tanda}")
    if error_fatal and not DRY_RUN:
        raise SystemExit(1)


if __name__ == "__main__":
    executar_difusio_instagram()
