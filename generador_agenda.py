import os
import re
import json
import argparse
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from openai import OpenAI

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


def es_d_any_anterior(evento, fechas_objetivo):
    anys_valids = {str(f.year) for f in fechas_objetivo}
    any_minim = min(f.year for f in fechas_objetivo)
    anys_passats = [str(y) for y in range(2020, any_minim)]

    texto = f"{evento.get('titol', '')} {evento.get('resum', '')} {evento.get('enllac', '')}".lower()
    te_any_valid = any(re.search(rf"\b{y}\b", texto) for y in anys_valids)
    te_any_passat = any(re.search(rf"\b{y}\b", texto) for y in anys_passats)

    return te_any_passat and not te_any_valid


def coincide_fecha(evento, fechas_objetivo):
    if es_d_any_anterior(evento, fechas_objetivo):
        return False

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


def extraer_ficha_web(url, max_chars=2500):
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        }
        r = requests.get(url, headers=headers, timeout=15)
        if r.status_code != 200:
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside", "form"]):
            tag.decompose()
        contenedor = soup.find("main") or soup.find("article") or soup.body or soup
        texto = contenedor.get_text(separator="\n", strip=True)
        lineas = [l.strip() for l in texto.splitlines() if len(l.strip()) > 2]
        return "\n".join(lineas)[:max_chars]
    except Exception:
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
        text = extraer_ficha_web(url, max_chars=10000)
        if text:
            blocs.append(f"=== CARTELLERA DIRECTA: {nom} ===\n{text}")
        else:
            print(f"Avís: no s'ha pogut llegir text directe de {url}")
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
            f"Redacta una agenda cultural molt completa i detallada per al dissabte {f.strftime('%d/%m/%Y')} a Mallorca. Descarta qualsevol acte que no tingui lloc aquell dia (llevat d'exposicions vigents aquell dissabte).",
            [f]
        )
    elif tipo == "domingo":
        dias = (6 - hoy.weekday()) % 7
        f = hoy + timedelta(days=dias)
        return (
            f"Agenda cultural del diumenge {f.strftime('%d/%m/%Y')} a Mallorca",
            f"Agenda cultural del domingo {f.strftime('%d/%m/%Y')} en Mallorca",
            f"Redacta una agenda cultural molt completa i detallada per al diumenge {f.strftime('%d/%m/%Y')} a Mallorca. Descarta qualsevol acte que no tingui lloc aquell dia (llevat d'exposicions vigents aquell diumenge).",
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
            f"Selecciona ÚNICAMENT exposicions d'art, fotografia, escultura i inauguracions vigents o que obrin portes a Mallorca entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. Descarta concerts, teatre i qualsevol espai de Menorca o Eivissa.",
            fechas
        )
    elif tipo == "literatura_semana":
        fechas = [hoy + timedelta(days=i) for i in range(7)]
        return (
            f"Presentacions de llibres i agenda literària a Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Presentaciones de libros y agenda literaria en Mallorca ({fechas[0].strftime('%d/%m')} - {fechas[-1].strftime('%d/%m/%Y')})",
            f"Selecciona EXCLUSIVAMENT presentacions de llibres, signatures d'autors, recitals poètics, clubs de lectura i xerrades literàries a Mallorca entre el {fechas[0].strftime('%d/%m/%Y')} i el {fechas[-1].strftime('%d/%m/%Y')}. DESCARTA RADICALMENT qualsevol obra de teatre, concert, exposició o acte anterior a avui ({fechas[0].strftime('%d/%m/%Y')}).",
            fechas
        )
    raise ValueError("Tipus no vàlid")


def cargar_noticias_recientes_wp(fechas_objetivo, tipo):
    enriquecidos_wp = []
    try:
        url = "https://uepmallorca.app/wp-json/wp/v2/posts"
        headers = {"User-Agent": "Mozilla/5.0 (compatible; UEPMallorcaBot/1.0)"}
        data_limit = (datetime.now() - timedelta(days=45)).strftime("%Y-%m-%dT00:00:00")
        params = {
            "per_page": 60,
            "status": "publish",
            "orderby": "date",
            "order": "desc",
            "after": data_limit
        }
        r = requests.get(url, headers=headers, params=params, timeout=20)
        if r.status_code != 200:
            print(f"Avís: no s'han pogut llegir les notícies recents de WP (status {r.status_code}).")
            return []

        for post in r.json():
            titol = BeautifulSoup(post.get("title", {}).get("rendered", ""), "html.parser").get_text(strip=True)
            enllac = post.get("link", "")
            contingut_html = post.get("content", {}).get("rendered", "")
            texto_completo = BeautifulSoup(contingut_html, "html.parser").get_text(separator="\n", strip=True)
            candidato = {"titol": titol, "resum": texto_completo, "enllac": enllac}

            if es_agenda_previa(candidato) or not es_de_mallorca(candidato):
                continue
            if tipo == "literatura_semana" and not es_de_literatura(candidato):
                continue
            if coincide_fecha(candidato, fechas_objetivo):
                print(f"Llegint [NOTÍCIA RECENT UEP!]: {titol} -> {enllac}")
                enriquecidos_wp.append({
                    "origen": "NOTÍCIA (uepmallorca.app)",
                    "titol": titol,
                    "resum": texto_completo[:350],
                    "enllac": enllac,
                    "fitxa_completa": texto_completo[:2500]
                })
    except Exception as e:
        print(f"Avís llegint notícies recents de WP: {e}")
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
        origen = "TAQUILLA (entradas.uepmallorca.app)" if ev.get("tipus") == "entrada" else "NOTÍCIA (uepmallorca.app)"
        print(f"Llegint [{origen}]: {ev.get('titol')} -> {enllac}")
        texto_web = extraer_ficha_web(enllac)
        enriquecidos.append({
            "origen": origen,
            "titol": ev.get("titol", ""),
            "resum": ev.get("resum", ""),
            "enllac": enllac,
            "fitxa_completa": texto_web
        })
    return enriquecidos


def _fer_cerca_bloc(client, disciplina, rang_dates, fechas_objetivo, zona, llista_sales, nomes_literatura=False):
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

    prompt_cerca = f"""
AVUI ÉS {avui_str}.
Cerca a internet la programació FUTURA I CONFIRMADA de {disciplina} per a CADA UN d'aquests espais concrets de Mallorca ({zona}) {rang_dates}:
{salas_str}
{restriccio_extra}
REGLA CRÍTICA DE DATES:
- Només són vàlids els actes dins aquestes dates exactes: {dies_permesos}.
- DESCARTA qualsevol acte anterior a {avui_str} o d'anys anteriors ({any_actual - 1}, {any_actual - 2}, etc.).
- Descarta qualsevol acte d'Eivissa, Menorca o Formentera.

REGLA DE FONTS:
- Revisa específicament la programació de CADA espai de la llista (no te'n saltis cap).
- PROHIBIT citar o enllaçar altres mitjans o portals externs (mai youthing.es, bonart.cat, diariodemallorca, ultimahora, dbalears, arabalears, mallorcadiario, artsmallorca, etc.).

Per a CADA espectacle/acte confirmat, indica:
- Títol, autor/a, director/a o companyia/artista.
- Data exacta amb any ({any_actual}) i hora.
- Sala/espai, municipi i preu si consta.
- Sinopsi o descripció de 2-3 frases.

Si d'algun espai concret no hi ha programació confirmada en aquestes dates, no t'inventis res.
"""
    print(f"Cercant [{zona}] -> {salas_str}")
    response = client.responses.create(
        model="gpt-4o",
        tools=[{"type": "web_search"}],
        input=prompt_cerca
    )
    return response.output_text


def _fer_cerca_zona(client, disciplina, rang_dates, fechas_objetivo, zona, llista_sales, nomes_literatura=False, mida_bloc=3):
    resultats = []
    for bloc in dividir_en_blocs(llista_sales, mida=mida_bloc):
        res = _fer_cerca_bloc(client, disciplina, rang_dates, fechas_objetivo, zona, bloc, nomes_literatura=nomes_literatura)
        if res:
            resultats.append(res)
    return "\n\n".join(resultats)


def cercar_agenda_externa(client, tipo, fechas_objetivo):
    if len(fechas_objetivo) == 1:
        rang_dates = f"el dia {fechas_objetivo[0].strftime('%d/%m/%Y')}"
    else:
        rang_dates = f"entre el {fechas_objetivo[0].strftime('%d/%m/%Y')} i el {fechas_objetivo[-1].strftime('%d/%m/%Y')}"

    cartelleres_directes = extreure_cartelleres_directes(tipo)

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
    elif tipo == "teatro_semana":
        disciplina = "teatre, dansa, circ, monòlegs i arts escèniques"
        sales_palma = SALAS_TEATRO_PALMA
        sales_forana = SALAS_TEATRO_PART_FORANA
    else:
        disciplina = "cultura (concerts, teatre, dansa, exposicions, literatura, cinema i activitats familiars)"
        sales_palma = ESPAIS_AGENDA_PALMA
        sales_forana = ESPAIS_AGENDA_PART_FORANA

    dossier_palma = _fer_cerca_zona(client, disciplina, rang_dates, fechas_objetivo, "Palma", sales_palma, mida_bloc=3)
    dossier_forana = _fer_cerca_zona(client, disciplina, rang_dates, fechas_objetivo, "Part Forana", sales_forana, mida_bloc=3)

    return (
        f"--- CARTELLERES DIRECTES ---\n{cartelleres_directes}\n\n"
        f"--- PALMA ---\n{dossier_palma}\n\n"
        f"--- PART FORANA ---\n{dossier_forana}"
    )


def consolidar_actes(client, eventos, dossier_externo, instruccion_filtro, fechas_objetivo):
    """Converteix tot el dossier brut en una llista JSON neta, sense duplicats ni actes passats, perquè la redacció no n'ometi cap."""
    fecha_hoy = datetime.now().strftime("%d/%m/%Y")
    dies_permesos = ", ".join(f.strftime("%d/%m/%Y") for f in fechas_objetivo)

    dossier_brut = ""
    for i, e in enumerate(eventos, 1):
        dossier_brut += (
            f"=== ELEMENT UEP! {i} [{e['origen']}] ===\n"
            f"Títol: {e['titol']}\n"
            f"Enllaç UEP!: {e['enllac']}\n"
            f"Contingut:\n{e['fitxa_completa'] or e['resum']}\n\n"
        )

    if dossier_externo:
        dossier_brut += f"=== DOSSIER EXTERN I CARTELLERES ===\n{dossier_externo}\n"

    prompt_consolidacio = f"""
Avui és {fecha_hoy}.
DATES VÀLIDES: {dies_permesos}.
OBJECTIU: {instruccion_filtro}

La teva única tasca és extreure TOTS els esdeveniments vàlids del dossier en un JSON estructurat, sense ometre'n cap ni resumir-los.

REGLES ESTRICTES:
1. Inclou ABSOLUTAMENT TOTS els actes confirmats que encaixin amb la disciplina demanada i amb les dates vàlides ({dies_permesos}) o exposicions vigents avui.
2. DESCARTA qualsevol acte anterior a {fecha_hoy}, d'anys passats, fora de disciplina o d'Eivissa/Menorca/Formentera.
3. Si un mateix acte apareix a UEP! i també al dossier extern, fusiona'l en UNA sola entrada conservant SEMPRE l'enllaç d'UEP! Mallorca.
4. No incloguis mai enllaços ni mencions a mitjans externs (mai youthing.es, bonart.cat, Diario de Mallorca, etc.). Només es permeten enllaços d'uepmallorca.app, entradas.uepmallorca.app o la web oficial pròpia de la sala/museu.

Retorna EXCLUSIVAMENT un objecte JSON amb aquesta estructura:
{{
  "actes": [
    {{
      "titol": "Nom de l'obra, concert, exposició o llibre",
      "protagonistes": "Artistes, companyia, direcció o autor/a",
      "data": "Data exacta (o vigència)",
      "hora": "Hora si consta (o buit)",
      "espai": "Sala, teatre, museu o llibreria",
      "municipi": "Municipi de Mallorca",
      "preu": "Preu si consta (o buit)",
      "enllac": "Enllaç d'UEP! o web oficial de la sala si consta (mai altres mitjans)",
      "detalls": "Tota la informació rellevant disponible (sinopsi, estil, context) en 2-4 frases"
    }}
  ]
}}
"""
    print("Consolidant i filtrant llista mestra d'actes...")
    respuesta = client.chat.completions.create(
        model="gpt-4o",
        temperature=0.1,
        max_tokens=8192,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": prompt_consolidacio},
            {"role": "user", "content": dossier_brut}
        ]
    )
    dades = json.loads(respuesta.choices[0].message.content)
    actes = dades.get("actes", [])
    print(f"Total actes confirmats a la llista mestra: {len(actes)}")
    for idx, a in enumerate(actes, 1):
        print(f"  [{idx}/{len(actes)}] {a.get('titol')} — {a.get('espai')} ({a.get('municipi')}) | {a.get('data')}")
    return actes


def redactar_noticia_cat(client, actes_nets, instruccion_filtro, fechas_objetivo):
    fecha_hoy = datetime.now().strftime("%d/%m/%Y")
    dies_permesos = ", ".join(f.strftime("%d/%m/%Y") for f in fechas_objetivo)
    total = len(actes_nets)

    llista_text = ""
    for i, a in enumerate(actes_nets, 1):
        llista_text += (
            f"=== ACTE {i} DE {total} ===\n"
            f"Títol: {a.get('titol', '')}\n"
            f"Protagonistes: {a.get('protagonistes', '')}\n"
            f"Data: {a.get('data', '')} | Hora: {a.get('hora', '')}\n"
            f"Espai: {a.get('espai', '')} ({a.get('municipi', '')}) | Preu: {a.get('preu', '')}\n"
            f"Enllaç: {a.get('enllac', '')}\n"
            f"Detalls: {a.get('detalls', '')}\n\n"
        )

    prompt_sistema = f"""
Actua com una periodista jove, feminista i experimentada de la secció de cultura del diari digital UEP! Mallorca.
Avui és {fecha_hoy}.
DATES VÀLIDES: {dies_permesos}.
OBJECTIU: {instruccion_filtro}

A la llista adjunta hi ha EXACTAMENT {total} actes confirmats.
REGLA NÚMERO 1 (OBLIGATÒRIA): HAS D'INCLOURE TOTS I CADA UN DELS {total} ACTES (de l'ACTE 1 fins a l'ACTE {total}) dins l'article. NO N'OMETIS NI UN SOL, NO N'ELIMINIS CAP PER ESCURÇAR EL TEXT I NO AGRUPIS DIVERSOS ACTES EN UNA SOLA FRASE TELEGRÀFICA.

Redacta una notícia periodística d'agenda EXTENSA, RICA I DETALLADA en català. Dedica com a mínim 3 o 4 frases desenvolupades a cada acte (explicant de què tracta l'obra, concert, exposició o llibre, qui hi participa, i integrant dia, hora, sala, municipi i preu si consta). Humanitza el text perquè la lectura sigui natural i fluida. Organitza la informació segons la piràmide invertida.

TRACTAMENT DE LA INFORMACIÓ:
- Mirada periodística: Identifica el fet noticiable principal abans de redactar. Mantén un to clar, neutral, rigorós i imparcial. No emetis judicis de valor personals ni utilitzis la primera persona.
- Zero citacions d'altres mitjans: PROHIBIT citar o enllaçar altres mitjans de comunicació o portals culturals externs (mai youthing.es, bonart.cat, Diario de Mallorca, etc.). Integra de manera natural els enllaços proporcionats a la llista amb <a href="..." target="_blank" rel="noopener noreferrer">...</a>. No inventis mai enllaços ni dades.
- Estructura: El primer paràgraf (lead) ha de contenir les 5W (Qui, Què, Quan, On, Per què) de forma directa, obrint amb els protagonistes reals.

ESTIL DE REDACCIÓ:
- Frases curtes, dinàmiques i fluides.
- Vocabulari precís i ric, sense adjectius valoratius ni llenguatge administratiu/institucional. Prohibits tòpics com "epicentre de la cultura", "oferta variada", "promet emocionar" o "experiència única".
- Noms propis, institucions i títols d'obres: mai traduïts ni adaptats; respecta l'original.

SEO I FORMATS (REGLES ESTRICTES):
- Jerarquia de Subtítols (H2): Divideix els {total} actes en 4 o 5 grans blocs temàtics o geogràfics utilitzant només etiquetes <h2> descriptives. NO utilitzis H3 ni H4, ni facis un H2 per a cada acte individual.
- SEO Local i Retenció visual: Aplica negretes (exclusivament amb <strong>...</strong>, mai asteriscos ** ni cites numèriques [1]) únicament a les entitats més importants: noms clau, municipis o espais culturals de Mallorca, i dates rellevants.
- Densitat de Paraules Clau: Assegura't que el concepte clau aparegui al primer paràgraf i unes 2 vegades més al llarg del text.
- NO afegeixis cap caixa ni secció de "Dades pràctiques" al final.

BLOC DE REDACCIÓ AL FINAL (separat per <hr>):
- Propostes de Titular: 3 opcions (màx. 60 caràcters) fugint del to institucional o d'agenda plana: 1) Periodístic, 2) Google Discover, 3) SEO.
- Meta descripció: Màxim 140 caràcters incloent la paraula clau principal.
- Xarxes Socials: Posts per a Instagram, Facebook, Threads i Bluesky (Threads/Bluesky màx. 280 caràcters; Instagram/Facebook to natural; sense "llegeix més"; 3-4 hashtags locals).

Retorna ÚNICAMENT HTML net per a WordPress (sense etiquetes <html>, <head> ni <body>).
"""

    respuesta = client.chat.completions.create(
        model="gpt-4o",
        temperature=0.35,
        max_tokens=8192,
        messages=[
            {"role": "system", "content": prompt_sistema},
            {"role": "user", "content": llista_text}
        ]
    )
    return limpiar_y_formatear_html(respuesta.choices[0].message.content)


def adaptar_noticia_es(client, html_cat):
    prompt_sistema = """
Actua com una periodista experimentada d'UEP! Mallorca.
Genera una versió íntegra en castellà de la notícia següent (incloent les 3 opcions de titular de màxim 60 caràcters, la meta descripció de màxim 140 caràcters i els posts per a xarxes socials després de l'<hr>).

REGLES ESTRICTES:
1. No ha de ser una traducció literal, sinó una adaptació periodística amb el mateix rigor, sense resumir ni ometre absolutament cap esdeveniment, detall, horari, preu ni enllaç (<a href="..." target="_blank" rel="noopener noreferrer">).
2. Contextualitza lleugerament els conceptes culturals, festivitats o institucions molt locals perquè un lector castellanoparlant no familiaritzat els comprengui, mantenint l'essència original, però EVITA explicacions innecessàries com "Consell de Mallorca (gobierno insular)" o "Xeremiers (gaiteros)".
3. Respecta els noms propis, espais culturals, festivals i títols originals d'obres sense traduir-los.
4. Mantén la mateixa estructura de <h2> i <p> (sense H3, H4 ni secció de "Datos prácticos").
5. PROHIBIT citar o mencionar altres mitjans de comunicació o portals externs (mai "Más información en youthing.es", "bonart.cat" ni similars).
6. Sense tòpics ni llenguatge administratiu. A les xarxes socials, no utilitzis "lee más" ni un to excessivament promocional, i inclou 3 o 4 hashtags rellevants i locals.
7. Utilitza EXCLUSIVAMENT HTML net (<strong> per a negretes, mai asteriscos **).

Retorna ÚNICAMENT HTML net per a WordPress (sense etiquetes <html>, <head> ni <body>).
"""

    respuesta = client.chat.completions.create(
        model="gpt-4o",
        temperature=0.3,
        max_tokens=8192,
        messages=[
            {"role": "system", "content": prompt_sistema},
            {"role": "user", "content": html_cat}
        ]
    )
    return limpiar_y_formatear_html(respuesta.choices[0].message.content)


def enviar_borrador_wordpress(titulo, contenido_html):
    url = "https://" + "uepmallorca.app/wp-json/wp/v2/posts"
    auth = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
    payload = {
        "title": titulo,
        "content": contenido_html,
        "status": "draft"
    }
    resp = requests.post(url, auth=auth, json=payload, timeout=30)
    resp.raise_for_status()
    print(f"Esborrany creat correctament! [{titulo}] ID: {resp.json().get('id')}")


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
            "literatura_semana"
        ]
    )
    args = parser.parse_args()

    titulo_cat, titulo_es, instruccion, fechas = configurar_formato(args.tipus)
    eventos = cargar_eventos_enriquecidos(fechas, args.tipus)
    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    dossier_externo = cercar_agenda_externa(client, args.tipus, fechas)

    if not eventos and not dossier_externo:
        print("No s'han trobat esdeveniments per a aquest filtre.")
    else:
        actes_nets = consolidar_actes(client, eventos, dossier_externo, instruccion, fechas)
        if not actes_nets:
            print("No han quedat actes confirmats després del filtre de dates i disciplina.")
        else:
            html_cat = redactar_noticia_cat(client, actes_nets, instruccion, fechas)
            if html_cat:
                enviar_borrador_wordpress(f"[ESBORRANY CAT] {titulo_cat}", html_cat)
                html_es = adaptar_noticia_es(client, html_cat)
                if html_es:
                    enviar_borrador_wordpress(f"[BORRADOR ES] {titulo_es}", html_es)
