import os
import re
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from google import genai
from google.genai import types

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def obtenir_data_divendres():
    avui = datetime.now()
    dies_fins_divendres = (4 - avui.weekday()) % 7
    divendres = avui + timedelta(days=dies_fins_divendres)
    return divendres.strftime("%d/%m/%Y")


def limpiar_y_formatear_html(html):
    html = re.sub(r"^```html\s*", "", html.strip(), flags=re.IGNORECASE)
    html = re.sub(r"\s*```$", "", html.strip())
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"\s*\[\d+(?:[\.,\s]+\d+)*\]", "", html)
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a"):
        a["target"] = "_blank"
        a["rel"] = "noopener noreferrer"
    return str(soup)


def cercar_dossier_estrenes(data_divendres):
    avui_str = datetime.now().strftime("%d/%m/%Y")
    any_actual = datetime.now().year
    prompt_cerca = f"""
AVUI ÉS {avui_str}.
Cerca a Google les 5 o 6 pel·lícules principals que s'estrenen aquest divendres {data_divendres} (any {any_actual}) a les sales de cinema de Mallorca:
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

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt_cerca,
        config=types.GenerateContentConfig(
            tools=[{"google_search": {}}],
            temperature=0.2,
            max_output_tokens=8192,
        )
    )
    return response.text or ""


def redactar_estrenes_cat(data_divendres, dossier):
    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
Redacta una crònica periodística en català d'estrenes de cinema a Mallorca per al divendres {data_divendres} a partir, exclusivament, del dossier proporcionat. Aprofita al màxim el material del dossier. Humanitza el text perquè la lectura sigui natural i fluida. Organitza la informació segons la piràmide invertida.

TRACTAMENT DE LA INFORMACIÓ:
- Mirada periodística: Identifica el fet noticiable principal (l'estrena més potent o el fil conductor de la cartellera) abans de redactar. Aquest fet ha de marcar l'enfocament del lead i l'ordre de la informació. Mantén un to clar, neutral, rigorós i imparcial. No emetis judicis de valor personals ni utilitzis la primera persona.
- Base estricta: Extre
