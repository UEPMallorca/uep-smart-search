import os
import re
import json
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from google import genai
from google.genai import types

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

MODELS_CERCA = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-3.5-pro", "gemini-3-pro-preview", "gemini-3.5-flash-lite"]

# --- CONFIGURACIÓ DE PUBLICACIÓ ---
CAT_CINEMA_ID = 176
IMATGE_DESTACADA_ID = 74218
ESTAT_PUBLICACIO = "publish"
# ----------------------------------

WP_BASE_URL = "https://uepmallorca.app/wp-json/wp/v2"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])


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
            if "404" in str(e) or "NOT_FOUND" in str(e):
                print(f"Avís: el model {model_name} no està disponible (404), provant següent opció...")
                ultim_error = e
                continue
            raise
    raise ultim_error


def obtenir_data_divendres():
    avui = datetime.now()
    dies_fins_divendres = (4 - avui.weekday()) % 7
    divendres = avui + timedelta(days=dies_fins_divendres)
    return divendres.strftime("%d/%m/%Y")


def limpiar_y_formatear_html(html):
    html = re.sub(r"\bPalma\s+de\s+Mallorca\b", "Palma", html, flags=re.IGNORECASE)
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\s*\[\d+(?:[\.,\s]+\d+)*\]", "", html)
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a"):
        a["target"] = "_blank"
        a["rel"] = "noopener noreferrer"
    return str (soup)


def obtenir_o_crear_etiquetes(llista_noms):
    ids = []
    for nom in llista_noms:
        nom_net = nom.strip()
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


def cercar_dossier_estrenes(data_divendres):
    avui_str = datetime.now().strftime("%d/%m/%Y")
    any_actual = datetime.now().year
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
        )
    )
    return response.text or ""


def redactar_estrenes_cat(data_divendres, dossier):
    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
Redacta una crònica periodística en català d'estrenes de cinema a Mallorca per al divendres {data_divendres} a partir, exclusivament, del dossier proporcionat, LLESTA PER PUBLICAR DIRECTAMENT al diari (sense notes internes, sense propostes de titulars i sense posts de xarxes dins del cos). Aprofita al màxim el material del dossier. Humanitza el text perquè la lectura sigui natural i fluida. Organitza la informació segons la piràmide invertida.

TRACTAMENT DE LA INFORMACIÓ:
- Mirada periodística: Identifica el fet noticiable principal (l'estrena més potent o el fil conductor de la cartellera) abans de redactar. Aquest fet ha de marcar l'enfocament del lead i l'ordre de la informació. Mantén un to clar, neutral, rigorós i imparcial. No emetis judicis de valor personals ni utilitzis la primera persona.
- Base estricta: Extreu la màxima informació rellevant del dossier per crear un article profund i complet. NO inventis fets, NO facis suposicions i NO afegeixis dades que no figurin al dossier.
- Protagonisme absolut per a les pel·lícules (80% cinema, 20% sales): Dedica el gruix de cada paràgraf a explicar bé de què va la pel·lícula, quin enfocament té, qui la dirigeix, qui la protagonitza i quin interès cultural aporta. NO facis llistats mecànics ni paràgrafs buits parlant només de cines.
- Prohibit repetir fórmules ni dates: La data d'estrena ({data_divendres}) només s'escriu UNA vegada, al primer paràgraf (lead). NO repeteixis mai "també s'estrena divendres", "arriba a Espanya i Mallorca", etc. Per indicar les sales, fes servir una sola frase curta i natural al final del comentari de cada film (ex: "Es pot veure a <strong>CineCiutat</strong> i <strong>Augusta</strong> en VOSE.").
- Zero citacions d'altres mitjans: PROHIBIT citar o enllaçar altres diaris, revistes o portals externs.
- Estructura i estil: Piràmide invertida, 5W al lead, frases curtes i fluides, sense tòpics ("epicentre cultural", "oferta variada", "no es pot perdre"). Noms propis, sales de Mallorca i títols originals sense traduir.
- SEO i format HTML: Agrupa les pel·lícules en 3 blocs temàtics amb subtítols <h2> descriptius (sense H3 ni H4). Aplica negretes només amb <strong>...</strong> a directors, intèrprets clau, sales/municipis de Mallorca i la data d'estrena. NO afegeixis cap secció de "Dades pràctiques" ni línia <hr> al final.
- Optimització Yoast SEO: Defineix una "frase_clau" de 2 a 4 paraules (per exemple "estrenes cinema Mallorca" o el nom de la pel·lícula principal + "Mallorca") i assegura't que aquesta frase exacta apareix dins del "titol", dins del primer paràgraf (<p>) del text i dins de la "metadescripcio".

Retorna EXCLUSIVAMENT un objecte JSON vàlid amb aquesta estructura exacta:
{{
  "titol": "Titular periodístic atractiu de màxim 60 caràcters que inclogui la frase_clau",
  "frase_clau": "Frase clau objectiu SEO de 2 a 4 paraules",
  "metadescripcio": "Meta descripció SEO de 125 a 140 caràcters que inclogui la frase_clau",
  "etiquetes": ["Cinema", "Estrenes", "Mallorca", "Palma", "CineCiutat"],
  "contingut_html": "<p>Cos complet de l'article en HTML net...</p>"
}}
"""

    respuesta = generar_amb_fallback(
        client,
        MODELS_REDACCIO,
        dossier,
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


def publicar_wordpress(article):
    contingut_net = limpiar_y_formatear_html(article["contingut_html"])
    tag_ids = obtenir_o_crear_etiquetes(article.get("etiquetes", []))
    metadesc = article.get("metadescripcio", "")
    frase_clau = article.get("frase_clau", "")

    payload = {
        "title": article["titol"],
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
    resp = requests.post(f"{WP_BASE_URL}/posts", auth=WP_AUTH, json=payload, timeout=30)
    resp.raise_for_status()
    dades = resp.json()
    print(f"Entrada creada ({ESTAT_PUBLICACIO})! [{article['titol']}] ID: {dades.get('id')} -> {dades.get('link')}")


if __name__ == "__main__":
    data_divendres = obtenir_data_divendres()
    print(f"Cercant estrenes per al divendres {data_divendres}...")
    dossier = cercar_dossier_estrenes(data_divendres)
    if dossier:
        article = redactar_estrenes_cat(data_divendres, dossier)
        if article and article.get("contingut_html"):
            publicar_wordpress(article)
