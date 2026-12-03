import os
import re
import json
import time
import argparse
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from google import genai
from google.genai import types

MODELS_CERCA = ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
MODELS_REDACCIO = ["gemini-3.5-pro", "gemini-3-pro-preview", "gemini-3.5-flash-lite"]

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
    "presentacions de llibres", "esborrany", "borrador"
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

SALAS_MUSICA_PALMA = [
    "Es Gremi", "Auditorium de Palma (auditoriumpalma.com/ca/)", "Trui Teatre",
    "Teatre Principal de Palma", "Teatre Xesc Forteza",
    "Jazz Voyeur Club", "La Movida Cafe Concierto", "CaixaForum Palma",
    "Conservatori Superior de Música"
]

SALAS_MUSICA_PART_FORANA = [
    "Factoria de So (Santa Maria)", "Auditori d'Alcúdia", "Teatre de Manacor (teatredemanacor.cat)",
    "Teatre Principal d'Inca", "Teatre de Lloseta", "Auditori de Porreres",
    "Auditori Sa Màniga (Cala Millor)", "Teatre d'Artà", "Teatre de Petra",
    "Espai 36 (Sant Llorenç)"
]

SALAS_TEATRO_PALMA = [
    "Teatre Principal de Palma (teatreprincipal.com)",
    "Teatre del Mar (teatredelmar.com)",
    "Auditorium de Palma (auditoriumpalma.com/ca/)",
    "Teatre Xesc Forteza (palmacultura.cat)",
    "Teatre Mar i Terra (palmacultura.cat)",
    "Teatre Municipal Catalina Valls",
    "Teatre Sans (teatresans.com)",
    "Trui Teatre (truiteatre.es)",
    "Sala Assaig"
]

SALAS_TEATRO_PART_FORANA = [
    "Teatre de Manacor (teatredemanacor.cat)",
    "Teatre Principal d'Inca (teatreprincipalinca.com)",
    "Teatre de Lloseta",
    "Teatre d'Artà (teatredarta.cat)",
    "Auditori d'Alcúdia (auditorialcudia.net)",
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
    "Teatre de Manacor (teatredemanacor.cat)", "Teatre Principal d'Inca",
    "Auditori d'Alcúdia", "Teatre de Lloseta", "Teatre d'Artà",
    "Auditori de Porreres", "Auditori Sa Màniga (Cala Millor)",
    "Factoria de So (Santa Maria)", "CCA Andratx (ccandratx.eu)", "Auditori de Peguera"
]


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


def extraer_ficha_web(url, max_chars=3000):
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        }
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code != 200:
            print(f"Avís HTTP {r.status_code} en {url}")
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        contenedor = soup.find("main") or soup.find("article") or soup.body or soup
        texto = contenedor.get_text(separator="\n", strip=True)
        lineas = [l.strip() for l in texto.splitlines() if len(l.strip()) > 2]
        return "\n".join(lineas)[:max_chars]
    except Exception as e:
        print(f"Error llegint {url}: {e}")
        return ""


def extreure_cartelleres_directes(tipo):
    if tipo == "literatura_semana":
        fonts = [
            ("FUNDACIÓ MALLORCA LITERÀRIA (web oficial: https://www.mallorcaliteraria.cat/ca/agenda)", "https://www.mallorcaliteraria.cat/ca/agenda"),
        ]
    else:
        fonts = [
            ("AUDITORIUM DE PALMA (web oficial: https://auditoriumpalma.com/ca/)", "https://auditoriumpalma.com/ca/"),
            ("YOUTHING (només dades objectives, PROHIBIT citar o enllaçar youthing.es)", "https://youthing.es/"),
        ]
        if tipo in ("sabado", "domingo"):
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
    return "\n\n".join(blocs)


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


def configurar_formato(tipo):
    hoy = datetime.now()
    if tipo == "sabado":
        dias = (5 - hoy.weekday()) % 7
        f = hoy + timedelta(days=dias)
        return (
            f"Agenda cultural del dissabte {f.strftime('%d/%m/%Y')} a Mallorca",
            f"Agenda cultural del sábado {f.strftime('%d/%m/%Y')} en Mallorca",
            f"Redacta una agenda cultural molt extensa, rica i detallada per al dissabte {f.strftime('%d/%m/%Y')} a Mallorca. Descarta qualsevol acte que no tingui lloc aquell dia (llevat d'exposicions vigents aquell dissabte).",
            [f]
        )
    elif tipo == "domingo":
        dias = (6 - hoy.weekday()) % 7
        f = hoy + timedelta(days=dias)
        return (
            f"Agenda cultural del diumenge {f.strftime('%d/%m/%Y')} a Mallorca",
            f"Agenda cultural del domingo {f.strftime('%d/%m/%Y')} en Mallorca",
            f"Redacta una agenda cultural molt extensa, rica i detallada per al diumenge {f.strftime('%d/%m/%Y')} a Mallorca. Descarta qualsevol acte que no tingui lloc aquell dia (llevat d'exposicions vigents aquell diumenge).",
            [f]
        )
    elif tipo == "conciertos_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Concerts de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Conciertos de la semana en Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona ÚNICAMENT concerts i música en directe entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. Descarta teatre i altres disciplines.",
            fechas
        )
    elif tipo == "teatro_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Teatre de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Teatro de la semana en Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona ÚNICAMENT teatre, dansa, monòlegs i arts escèniques entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. Descarta concerts.",
            fechas
        )
    elif tipo == "exposiciones_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Exposicions de la setmana a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Exposiciones de la semana en Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona ÚNICAMENT exposicions d'art, fotografia, escultura i inauguracions vigents o que obrin portes a Mallorca entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. Descarta concerts,
