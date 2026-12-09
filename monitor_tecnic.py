import os
import ssl
import socket
import smtplib
from email.mime.text import MIMEText
from urllib.parse import urljoin, urlparse
from datetime import datetime, timezone
import urllib3
import requests
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- CONFIGURACIÓ ---
WEBS_A_VIGILAR = [
    "https://uepmallorca.app",
    "https://entradas.uepmallorca.app",
    # Afegeix aquí qualsevol altra web teva que vulguis vigilar
]

DIES_AVIS_SSL = 15
MAX_ENLLACOS_PER_WEB = 45
TEMPS_MAXIM_CARREGA_SEG = 10.0

# Dominis que bloquegen robots automàtics amb 403/429 encara que l'enllaç funcioni al navegador
DOMINIS_IGNORAR_COMPROVACIO = (
    "instagram.com", "facebook.com", "twitter.com", "x.com",
    "linkedin.com", "tiktok.com", "youtube.com", "youtu.be"
)

SMTP_HOST = (os.environ.get("SMTP_HOST") or os.environ.get("IMAP_HOST") or "").strip()
SMTP_USER = (os.environ.get("IMAP_USER") or "").strip()
SMTP_PASSWORD = (os.environ.get("IMAP_PASSWORD") or "").strip()
CORREU_ALERTA_DESTI = (os.environ.get("ALERT_EMAIL") or SMTP_USER).strip()
# --------------------

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def comprovar_certificat_ssl(url):
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return ["La web no utilitza HTTPS."]
    hostname = parsed.hostname
    port = parsed.port or 443
    problemes = []
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, port), timeout=12) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
                data_fi_str = cert.get("notAfter")
                if data_fi_str:
                    data_fi = datetime.strptime(data_fi_str, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                    dies_restants = (data_fi - datetime.now(timezone.utc)).days
                    print(f"  [SSL] {hostname}: vàlid ({dies_restants} dies restants)")
                    if dies_restants < 0:
                        problemes.append(f"Certificat SSL CADUCAT fa {abs(dies_restants)} dies.")
                    elif dies_restants <= DIES_AVIS_SSL:
                        problemes.append(f"Certificat SSL a punt de caducar: queden {dies_restants} dies ({data_fi.strftime('%d/%m/%Y')}).")
    except ssl.SSLCertVerificationError as e:
        problemes.append(f"Error de verificació del certificat SSL: {e}")
    except Exception as e:
        problemes.append(f"No s'ha pogut comprovar el certificat SSL: {e}")
    return problemes


def comprovar_enllac(url):
    try:
        r = requests.head(url, headers=HEADERS, timeout=12, allow_redirects=True)
        if r.status_code in (403, 405, 406, 501):
            r = requests.get(url, headers=HEADERS, timeout=14, allow_redirects=True, stream=True)
            r.close()
        return r.status_code, ""
    except Exception as e:
        return 0, str(e)


def revisar_web(url_principal):
    print(f"\nComprovant estat tècnic de: {url_principal}")
    incidencies = []

    # 1. Certificat SSL
    incidencies.extend(comprovar_certificat_ssl(url_principal))

    # 2. Càrrega de la portada
    try:
        inici = datetime.now()
        r = requests.get(url_principal, headers=HEADERS, timeout=20, allow_redirects=True)
        durada = (datetime.now() - inici).total_seconds()
        print(f"  [HTTP] Estat: {r.status_code} | Temps de resposta: {durada:.2f}s")

        if r.status_code >= 400:
            incidencies.append(f"La portada ha respost amb error HTTP {r.status_code}.")
            return incidencies
        if durada > TEMPS_MAXIM_CARREGA_SEG:
            incidencies.append(f"Temps de càrrega lent: {durada:.1f} segons (límit: {TEMPS_MAXIM_CARREGA_SEG}s).")
        if len(r.text.strip()) < 300:
            incidencies.append("La pàgina ha carregat gairebé buida (possible error de PHP o plantilla).")
    except Exception as e:
        incidencies.append(f"Web inaccessible o caiguda: {e}")
        return incidencies

    # 3. Revisió d'enllaços de la portada
    soup = BeautifulSoup(r.text, "html.parser")
    enllacos = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url_abs = urljoin(url_principal, href).split("#")[0]
        parsed = urlparse(url_abs)
        if parsed.scheme not in ("http", "https"):
            continue
        if any(dom in parsed.netloc.lower() for dom in DOMINIS_IGNORAR_COMPROVACIO):
            continue
        if url_abs not in enllacos and url_abs.rstrip("/") != url_principal.rstrip("/"):
            enllacos.append(url_abs)

    enllacos_a_revisar = enllacos[:MAX_ENLLACOS_PER_WEB]
    print(f"  [ENLLAÇOS] Comprovant {len(enllacos_a_revisar)} enllaços...")

    trencats = []
    for link in enllacos_a_revisar:
        codi, err = comprovar_enllac(link)
        if codi == 404 or codi == 410 or codi >= 500:
            trencats.append(f"HTTP {codi} -> {link}")
        elif codi == 0:
            trencats.append(f"Sense resposta ({err[:60]}) -> {link}")

    if trencats:
        incidencies.append(f"S'han detectat {len(trencats)} enllaç(os) trencat(s):\n    - " + "\n    - ".join(trencats))
    else:
        print("  [ENLLAÇOS] Tots els enllaços comprovats responen correctament.")

    return incidencies


def enviar_correu_alerta(informe_text):
    if not (SMTP_HOST and SMTP_USER and SMTP_PASSWORD and CORREU_ALERTA_DESTI):
        print("AVÍS: Faltan credencials SMTP/IMAP per enviar el correu d'alerta.")
        print(informe_text)
        return

    msg = MIMEText(informe_text, "plain", "utf-8")
    msg["Subject"] = f"[ALERTA TÈCNICA WEB] Incidència detectada ({datetime.now().strftime('%d/%m/%Y')})"
    msg["From"] = SMTP_USER
    msg["To"] = CORREU_ALERTA_DESTI

    try:
        with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=20) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
        print(f"Correu d'alerta enviat correctament a {CORREU_ALERTA_DESTI} (port 465 SSL).")
    except Exception:
        with smtplib.SMTP(SMTP_HOST, 587, timeout=20) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
        print(f"Correu d'alerta enviat correctament a {CORREU_ALERTA_DESTI} (port 587 STARTTLS).")


def executar_monitor():
    informe = []
    for web in WEBS_A_VIGILAR:
        errors_web = revisar_web(web)
        if errors_web:
            bloc = f"WEB: {web}\n" + "\n".join(f"  * {e}" for e in errors_web)
            informe.append(bloc)

    if informe:
        cos_alerta = (
            f"El monitor tècnic automàtic ha detectat les següents incidències ({datetime.now().strftime('%d/%m/%Y %H:%M')} UTC):\n\n"
            + "\n\n".join(informe)
        )
        print("\n--- INCIDÈNCIES DETECTADES ---")
        print(cos_alerta)
        enviar_correu_alerta(cos_alerta)
    else:
        print("\nComprovació finalitzada sense incidències. No s'envia cap correu.")


if __name__ == "__main__":
    executar_monitor()
