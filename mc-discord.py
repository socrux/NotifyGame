#!/usr/bin/env python3
"""Scores HardcoreReset et alertes des serveurs Pelican, publiés sur Discord.

Installer ou mettre à jour :  sudo python3 mc-discord.py install
Tout se règle ensuite sur la page web, serveur par serveur.
"""
import base64
import glob
import gzip
import hmac
import http.server
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from collections import Counter

VOLUMES = "/srv/data/pelican/volumes"
SAUVEGARDES = "/srv/data/pelican/backups"
CONFIG = "/etc/mc-discord.json"
ETAT = "/var/lib/mc-discord/etat.json"
PROGRAMME = "/usr/local/bin/mc-discord"
UNITE = "/etc/systemd/system/mc-discord.service"
ADRESSE = ("10.0.0.5", 8090)  # adresse du tunnel : la page n'est pas joignable depuis Internet
NON_REGLE = {"nom": None, "alertes": None, "scores": None, "everyone": True}

RE_LIGNE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] \[(.+?)/[A-Z]+\]:?\s*(.*)$")
RE_COULEUR = re.compile(r"§.")
RE_JOURNAL = re.compile(r"(?:^|/)(\d{4}-\d\d-\d\d)-(\d+)\.log\.gz$")
RE_WEBHOOK = re.compile(r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")
RE_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

# ---------------------------------------------------------------- lecture des logs


def scores_neufs():
    return {
        "runs": [], "connus": [], "temps": {}, "sessions": {}, "bloc": None,
        "horloge": 0, "seconde": None, "inode": None, "position": 0,
        "bilan_id": None,
    }


def fermer_sessions(e, fin, garder=False):
    for joueur, debut in e["sessions"].items():
        e["temps"][joueur] = e["temps"].get(joueur, 0) + max(0, fin - debut)
    e["sessions"] = {j: fin for j in e["sessions"]} if garder else {}


def finir_run(e):
    """Enregistre le run du bloc en cours. Renvoie None s'il est déjà connu."""
    run, e["bloc"] = e["bloc"], None
    mort = run["mort"] or ""
    premier = mort.split()[0] if mort else None
    run["victime"] = premier if premier in e["connus"] else None
    par = re.search(r"\b(?:by|par) (\w+)", mort)
    run["tueur"] = par[1] if run["victime"] and par and par[1] in e["connus"] and par[1] != premier else None
    if any((r["num"], r["mort"], r["duree"]) == (run["num"], run["mort"], run["duree"]) for r in e["runs"]):
        return None
    e["runs"].append(run)
    return run


def lire_ligne(e, ligne):
    """Met l'état à jour avec une ligne de log. Renvoie le run si elle le termine."""
    m = RE_LIGNE.match(RE_COULEUR.sub("", ligne))
    if not m:
        return None
    seconde = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
    fil, msg = m[4], m[5].strip()
    avant = e["horloge"]
    if e["seconde"] is not None:
        # Écart le plus court : passe minuit, et tolère deux lignes écrites dans le désordre.
        e["horloge"] += (seconde - e["seconde"] + 43200) % 86400 - 43200
    e["seconde"] = seconde

    if fil == "main":  # ce fil n'écrit qu'au démarrage : après un crash, personne n'a « left the game »
        fermer_sessions(e, avant)
        return finir_run(e) if e["bloc"] else None
    if fil != "Server thread" or not msg:
        return None

    if m := re.fullmatch(r"WORLD RESET - run #(\d+) is over", msg):
        fini = finir_run(e) if e["bloc"] else None
        fermer_sessions(e, e["horloge"], garder=True)
        e["bloc"] = {"num": int(m[1]), "mort": None, "duree": None, "joueurs": e["temps"]}
        e["temps"] = {}
        return fini
    if e["bloc"]:
        if m := re.fullmatch(r"Time spent on that world:\s*(.+)", msg):
            e["bloc"]["duree"] = m[1]
            return finir_run(e)
        if msg.startswith("A new world has been generated"):
            return finir_run(e)
        if e["bloc"]["mort"] is None:
            e["bloc"]["mort"] = msg
        return None
    if m := re.fullmatch(r"(\w+) joined the game", msg):
        e["sessions"][m[1]] = e["horloge"]
        if m[1] not in e["connus"]:
            e["connus"].append(m[1])
    elif m := re.fullmatch(r"(\w+) left the game", msg):
        if m[1] in e["sessions"]:
            debut = e["sessions"].pop(m[1])
            e["temps"][m[1]] = e["temps"].get(m[1], 0) + max(0, e["horloge"] - debut)
    elif msg.startswith("Stopping server"):
        fermer_sessions(e, e["horloge"])
    return None


def lire_octets(e, octets):
    lignes = octets.decode("utf-8", "replace").split("\n")
    return [run for ligne in lignes if (run := lire_ligne(e, ligne.rstrip("\r")))]


def lire_nouveau(e, f):
    octets = f.read()
    fin = octets.rfind(b"\n") + 1  # une ligne à moitié écrite attend le prochain passage
    e["position"] += fin
    f.seek(e["position"])
    return lire_octets(e, octets[:fin])


def suivre(e, chemin, f):
    """Lit la suite de latest.log. Renvoie (fichier ouvert, runs terminés)."""
    # shortcut: si le log tourne pendant que ce service est arrêté, sa fin n'est pas lue ; réimporter le zip.
    runs = []
    while True:
        if f is None:
            try:
                f = open(chemin, "rb")
            except FileNotFoundError:
                return None, runs
            st = os.fstat(f.fileno())
            if st.st_ino != e["inode"] or st.st_size < e["position"]:
                e["inode"], e["position"] = st.st_ino, 0
            f.seek(e["position"])
        try:
            st = os.stat(chemin)
            remplace = st.st_ino != e["inode"] or st.st_size < e["position"]
        except FileNotFoundError:
            remplace = False
        runs += lire_nouveau(e, f)
        if not remplace:
            return f, runs
        f.close()
        f = None


# ---------------------------------------------------------------- messages


def duree(secondes):
    h, reste = divmod(int(secondes), 3600)
    m, s = divmod(reste, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s" if m else f"{s}s"


def par_valeur(d):
    return sorted(d.items(), key=lambda kv: -kv[1])


def message_run(run, everyone):
    texte = f"{'@everyone ' if everyone else ''}🚨 **WORLD RESET — Run #{run['num']}**"
    if run["duree"]:
        texte += f"\n⏱️ Temps survécu : **{run['duree']}**"
    for joueur, t in par_valeur(run["joueurs"]):
        signe = " ☠️" if joueur == run["victime"] else " ⚔️" if joueur == run["tueur"] else ""
        texte += f"\n👤 {joueur}{signe} — {duree(t)}"
    if run["tueur"]:
        texte += f"\n⚔️ **{run['victime']} assassiné·e par {run['tueur']}** — {run['mort']}"
    elif run["mort"]:
        texte += f"\n💀 {run['mort']}"
    return texte


def message_bilan(e):
    totaux = Counter(e["temps"])
    for run in e["runs"]:
        totaux.update(run["joueurs"])
    morts = Counter(r["victime"] for r in e["runs"] if r["victime"])
    trahisons = sum(1 for r in e["runs"] if r["tueur"])

    texte = "📊 **BILAN DES RUNS**"
    texte += f"\n🪦 Runs terminés : **{len(e['runs'])}**"
    texte += f"\n🏆 Temps de jeu total : **{duree(sum(totaux.values()))}**\n"
    for joueur, t in par_valeur(totaux):
        texte += f"\n👤 {joueur} — {duree(t)}"
    texte += "\n\n☠️ **CLASSEMENT DES MORTS**"
    for i, (joueur, n) in enumerate(par_valeur(morts)):
        rang = "🥇🥈🥉"[i] if i < 3 else f"**{i + 1}.**"
        texte += f"\n{rang} {joueur} — **{n} mort{'s' if n > 1 else ''}**"
    if trahisons:
        texte += f"\n\n⚔️ Trahisons recensées : **{trahisons}**"
    return texte


# ---------------------------------------------------------------- Discord


def discord(url, methode, texte=None, mentions=()):
    corps = None
    if texte is not None:
        if len(texte) > 1900:
            texte = texte[:1897] + "..."
        corps = json.dumps({"content": texte, "allowed_mentions": {"parse": list(mentions)}}).encode()
    requete = urllib.request.Request(url, data=corps, method=methode, headers={
        "Content-Type": "application/json",
        "User-Agent": "MinecraftStatsBot/2.0",  # Discord refuse celui de Python (HTTP 403)
    })
    with urllib.request.urlopen(requete, timeout=15) as r:
        return json.loads(r.read() or b"{}")


def envoyer(etat, cfg):
    """Vide la file d'envoi. Renvoie le nombre de secondes à attendre avant de réessayer."""
    while etat["envois"]:
        envoi = etat["envois"][0]
        serveur = cfg["serveurs"].get(envoi["uuid"], {})
        url = serveur.get("alertes" if envoi["type"] == "alerte" else "scores")
        try:
            if not url:
                pass  # désactivé entre-temps
            elif envoi["type"] == "bilan":  # un seul bilan dans le salon, toujours sous le dernier run
                e = etat["scores"][envoi["uuid"]]
                if e["bilan_id"]:
                    try:
                        discord(f"{url}/messages/{e['bilan_id']}", "DELETE")
                    except urllib.error.HTTPError as err:
                        if err.code != 404:
                            raise
                    e["bilan_id"] = None
                e["bilan_id"] = discord(url + "?wait=true", "POST", message_bilan(e))["id"]
            else:
                discord(url, "POST", envoi["texte"], ["everyone"] if envoi["type"] == "run" else [])
        except urllib.error.HTTPError as err:
            if err.code == 429 or err.code >= 500:
                return max(5, float(err.headers.get("Retry-After") or 30))
            print(f"Message refusé par Discord (HTTP {err.code}), abandonné : {envoi}")
        except OSError as err:
            print(f"Discord injoignable, nouvel essai dans 30 s : {err}")
            return 30
        etat["envois"].pop(0)
        sauver(ETAT, etat)
    return 0


def alerter(etat, uuid, texte):
    etat["envois"].append({"uuid": uuid, "type": "alerte", "texte": texte})


# ---------------------------------------------------------------- alertes des serveurs


def alertes_serveurs(etat, cfg):
    debut = time.time()
    sortie = subprocess.run(
        ["podman", "events", "--stream=false", "--since", str(int(etat["depuis"]) - 5), "--filter", "type=container",
         "--filter", "event=start", "--filter", "event=died", "--format", "json"],
        capture_output=True, text=True, timeout=60, check=True).stdout
    for ligne in sortie.splitlines():
        ev = json.loads(ligne)
        if ev["timeNano"] <= etat["evenement"]:
            continue
        etat["evenement"] = ev["timeNano"]
        serveur = cfg["serveurs"].get(ev["Name"])  # Wings donne au conteneur l'uuid du serveur
        if not serveur or not serveur["alertes"]:
            continue
        code = ev.get("ContainerExitCode") or 0
        if ev["Status"] == "start":
            texte = f"🟢 **{serveur['nom']}** démarre"
        elif code == 0:
            texte = f"🔴 **{serveur['nom']}** est arrêté"
        else:
            cause = "arrêt forcé ou manque de mémoire" if code == 137 else "crash probable"
            texte = f"💥 **{serveur['nom']}** s'est arrêté brutalement (code {code} : {cause})"
        alerter(etat, ev["Name"], texte)
    etat["depuis"] = debut


def fichiers_sauvegarde(uuid):
    return glob.glob(f"{SAUVEGARDES}/{uuid}/*.tar.gz")


def alertes_sauvegardes(etat, cfg):
    vues, presentes = set(etat["sauvegardes"]), []
    for uuid, serveur in cfg["serveurs"].items():
        if not serveur["alertes"]:
            continue
        for chemin in fichiers_sauvegarde(uuid):
            if chemin not in vues:
                try:
                    st = os.stat(chemin)
                except FileNotFoundError:
                    continue
                if time.time() - st.st_mtime < 60:  # encore en cours d'écriture
                    continue
                # Wings peut laisser une archive tronquée quand une sauvegarde échoue.
                if subprocess.run(["gzip", "-t", chemin], capture_output=True).returncode == 0:
                    alerter(etat, uuid, f"💾 Sauvegarde de **{serveur['nom']}** terminée ({st.st_size / 1e6:.0f} Mo)")
                else:
                    alerter(etat, uuid, f"❌ Sauvegarde de **{serveur['nom']}** incomplète, à refaire")
            presentes.append(chemin)
    etat["sauvegardes"] = presentes


# ---------------------------------------------------------------- service


def charger(chemin, cle, defaut):
    """Repart de `defaut` si le fichier n'existe pas ou date de la première version (sans `cle`)."""
    try:
        with open(chemin) as f:
            contenu = json.load(f)
    except FileNotFoundError:
        return defaut
    return contenu if cle in contenu else defaut


def sauver(chemin, contenu):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin + ".tmp", "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(contenu, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())  # une coupure ne doit pas laisser un fichier vide
    os.replace(chemin + ".tmp", chemin)


def importer(archive, dossier_logs):
    """Reconstruit l'historique : logs de la sauvegarde Crafty s'il y en a une, puis ceux du serveur."""
    e = scores_neufs()

    def cle(chemin):
        m = RE_JOURNAL.search(chemin)
        return m[1], int(m[2])

    def lire_gz(nom_fichier, octets):
        try:
            lire_octets(e, gzip.decompress(octets))
        except (OSError, EOFError, zlib.error) as err:
            print(f"{nom_fichier} illisible, ignoré : {err}")

    if archive:
        try:
            with zipfile.ZipFile(archive) as z:
                noms = [n for n in z.namelist() if n.startswith("logs/")]
                if not noms:
                    raise ValueError("Ce zip ne contient pas de dossier logs/ à sa racine.")
                for n in sorted(filter(RE_JOURNAL.search, noms), key=cle):
                    lire_gz(n, z.read(n))
                if "logs/latest.log" in noms:
                    lire_octets(e, z.read("logs/latest.log"))
        except (OSError, zipfile.BadZipFile) as err:
            raise ValueError(f"Impossible de lire ce zip sur la VM : {err}")
    for chemin in sorted(filter(RE_JOURNAL.search, glob.glob(dossier_logs + "/*.log.gz")), key=cle):
        with open(chemin, "rb") as f:
            lire_gz(chemin, f.read())
    f, _ = suivre(e, dossier_logs + "/latest.log", None)
    if f:
        f.close()
    return e


def verifier_webhook(quoi, demande, actuel):
    """None = désactivé, vide = garder l'actuel, sinon une nouvelle adresse."""
    if demande is None:
        return None
    url = str(demande).strip()
    if not url:
        if not actuel:
            raise ValueError(f"Il manque l'adresse du webhook des {quoi}.")
        return actuel
    if not RE_WEBHOOK.fullmatch(url):
        raise ValueError(f"Webhook des {quoi} : ce n'est pas une adresse de webhook Discord.")
    try:
        discord(url, "GET")
    except OSError as err:
        raise ValueError(f"Webhook des {quoi} refusé par Discord : {err}")
    return url


class Service:
    def __init__(self):
        self.cfg = charger(CONFIG, "serveurs", {"serveurs": {}})
        self.etat = charger(ETAT, "scores", {
            "scores": {}, "envois": [], "sauvegardes": [], "depuis": time.time(), "evenement": time.time_ns()})
        self.ouverts = {}  # uuid → latest.log ouvert
        self.verrou = threading.Lock()
        self.prochain_envoi = self.prochaine_alerte = 0

    def tour(self):
        cfg, etat, change = self.cfg, self.etat, False
        for uuid, serveur in cfg["serveurs"].items():
            if not serveur["scores"]:
                continue
            e = etat["scores"][uuid]
            position = (e["inode"], e["position"])
            self.ouverts[uuid], runs = suivre(e, f"{VOLUMES}/{uuid}/logs/latest.log", self.ouverts.get(uuid))
            change = change or position != (e["inode"], e["position"])
            for run in runs:
                print(f"{serveur['nom']} : run #{run['num']} terminé, {run['mort']}")
                etat["envois"].append({"uuid": uuid, "type": "run", "texte": message_run(run, serveur["everyone"])})
            if runs:
                self.demander_bilan(uuid)
        if time.time() >= self.prochaine_alerte:
            self.prochaine_alerte = time.time() + 15
            try:
                alertes_serveurs(etat, cfg)
                alertes_sauvegardes(etat, cfg)
            except (subprocess.SubprocessError, OSError, ValueError, KeyError) as err:
                print(f"Alertes indisponibles : {err!r}")
            change = True
        if change:
            sauver(ETAT, etat)
        if etat["envois"] and time.time() >= self.prochain_envoi:
            self.prochain_envoi = time.time() + envoyer(etat, cfg)

    def demander_bilan(self, uuid):
        bilan = {"uuid": uuid, "type": "bilan"}
        self.etat["envois"] = [x for x in self.etat["envois"] if x != bilan] + [bilan]

    def liste(self):
        serveurs = []
        for uuid in sorted(filter(RE_UUID.fullmatch, os.listdir(VOLUMES))):
            s = self.cfg["serveurs"].get(uuid, NON_REGLE)
            serveurs.append({
                "uuid": uuid, "nom": s["nom"], "everyone": s["everyone"],
                "mod": bool(glob.glob(f"{VOLUMES}/{uuid}/mods/hardcorereset*.jar")),
                "historique": len(self.etat["scores"][uuid]["runs"]) if uuid in self.etat["scores"] else None,
                # l'adresse complète permet d'écrire dans le salon : elle ne sort jamais d'ici
                **{quoi: s[quoi] and "…" + s[quoi][-4:] for quoi in ("alertes", "scores")}})
        return serveurs

    def regler(self, uuid, demande):
        avant = self.cfg["serveurs"].get(uuid, NON_REGLE)
        serveur = {"nom": str(demande.get("nom") or "").strip()[:80] or uuid[:8], "everyone": bool(demande.get("everyone"))}
        for quoi in ("alertes", "scores"):
            serveur[quoi] = verifier_webhook(quoi, demande.get(quoi), avant[quoi])
        nouveau = None
        if serveur["scores"] and (demande.get("archive") or uuid not in self.etat["scores"]):
            nouveau = importer(demande.get("archive"), f"{VOLUMES}/{uuid}/logs")
        with self.verrou:
            if nouveau:
                nouveau["bilan_id"] = self.etat["scores"].get(uuid, {}).get("bilan_id")
                self.etat["scores"][uuid] = nouveau
                if f := self.ouverts.pop(uuid, None):
                    f.close()
            if serveur["scores"] != avant["scores"] and uuid in self.etat["scores"]:
                self.etat["scores"][uuid]["bilan_id"] = None  # l'ancien bilan est dans un autre salon
            if serveur["scores"] and (nouveau or serveur["scores"] != avant["scores"]):
                self.demander_bilan(uuid)
            if serveur["alertes"] and serveur["alertes"] != avant["alertes"]:
                self.etat["sauvegardes"] += fichiers_sauvegarde(uuid)
                alerter(self.etat, uuid, f"🔔 Alertes activées pour **{serveur['nom']}**")
            self.cfg = {**self.cfg, "serveurs": {**self.cfg["serveurs"], uuid: serveur}}
            sauver(ETAT, self.etat)
            sauver(CONFIG, self.cfg)


# ---------------------------------------------------------------- page web


class Page(http.server.BaseHTTPRequestHandler):
    service = None
    timeout = 30

    def repondre(self, code, corps, genre="application/json"):
        octets = (corps if isinstance(corps, str) else json.dumps(corps, ensure_ascii=False)).encode()
        self.send_response(code)
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="mc-discord", charset="UTF-8"')
        self.send_header("Content-Type", genre + "; charset=utf-8")
        self.send_header("Content-Length", str(len(octets)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(octets)

    def refuse(self):
        attendu = "Basic " + base64.b64encode(f"admin:{self.service.cfg['mot_de_passe']}".encode()).decode()
        if hmac.compare_digest((self.headers.get("Authorization") or "").encode(), attendu.encode()):
            return False
        time.sleep(1)  # freine les essais de mots de passe
        self.repondre(401, {"erreur": "Mot de passe demandé."})
        return True

    def do_GET(self):
        if self.refuse():
            return
        if self.path == "/":
            self.repondre(200, HTML, "text/html")
        elif self.path == "/api/serveurs":
            self.repondre(200, self.service.liste())
        else:
            self.repondre(404, {"erreur": "Page inconnue."})

    def do_POST(self):
        if self.refuse():
            return
        m = re.fullmatch(r"/api/serveurs/([0-9a-f-]{36})(/apercu)?", self.path)
        taille = int(self.headers.get("Content-Length") or 0)
        # Exiger du JSON empêche un autre site ouvert dans le navigateur d'envoyer ce formulaire à notre place.
        if self.headers.get("Content-Type") != "application/json" or taille > 10_000:
            return self.repondre(400, {"erreur": "Requête refusée."})
        if not m or m[1] not in os.listdir(VOLUMES):
            return self.repondre(404, {"erreur": "Serveur inconnu."})
        try:
            demande = json.loads(self.rfile.read(taille))
            if m[2]:
                e = importer(demande.get("archive"), f"{VOLUMES}/{m[1]}/logs")
                self.repondre(200, {"bilan": message_bilan(e), "runs": [message_run(r, False) for r in e["runs"]]})
            else:
                self.service.regler(m[1], demande)
                self.repondre(200, self.service.liste())
        except ValueError as err:
            self.repondre(400, {"erreur": str(err)})

    def log_message(self, *args):
        pass


def ouvrir_page(service):
    Page.service = service
    while True:  # l'adresse n'existe pas tant que le tunnel n'est pas monté
        try:
            http.server.ThreadingHTTPServer(ADRESSE, Page).serve_forever()
        except OSError as err:
            print(f"Page web indisponible sur {ADRESSE[0]}:{ADRESSE[1]}, nouvel essai dans 30 s : {err}")
            time.sleep(30)


def lancer():
    service = Service()
    threading.Thread(target=ouvrir_page, args=(service,), daemon=True).start()
    print("Surveillance démarrée")
    while True:
        with service.verrou:
            service.tour()
        time.sleep(2)


def installer():
    if os.geteuid() != 0:
        sys.exit("À lancer avec sudo.")
    cfg = charger(CONFIG, "serveurs", {"serveurs": {}, "mot_de_passe": secrets.token_urlsafe(9)})
    sauver(CONFIG, cfg)
    if os.path.realpath(__file__) != PROGRAMME:
        shutil.copyfile(__file__, PROGRAMME)
    with open(UNITE, "w") as f:
        f.write(f"""[Unit]
Description=Scores et alertes Minecraft sur Discord
Wants=network-online.target
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 -u {PROGRAMME} service
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
""")
    for commande in (["daemon-reload"], ["enable", "mc-discord"], ["restart", "mc-discord"]):
        subprocess.run(["systemctl", *commande], check=True)
    print(f"Installé. Ouvre http://{ADRESSE[0]}:{ADRESSE[1]} (utilisateur : admin, mot de passe : {cfg['mot_de_passe']})")


HTML = """<!doctype html>
<html lang="fr">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Discord · serveurs Minecraft</title>
<style>
:root { color-scheme: dark; --fond:#0b0b0d; --carte:#18181b; --trait:#2e2e33; --texte:#f4f4f5; --doux:#a1a1aa; --bleu:#3b82f6; --vert:#4ade80; --rouge:#f87171; }
* { box-sizing: border-box; }
body { margin:0; background:var(--fond); color:var(--texte); font:16px/1.5 system-ui, sans-serif; }
main { max-width:760px; margin:0 auto; padding:40px 20px 80px; }
h1 { font-size:1.75rem; margin:0 0 4px; }
.doux, small { color:var(--doux); font-size:.875rem; }
form { background:var(--carte); border:1px solid var(--trait); border-radius:12px; padding:20px; margin-top:20px; display:grid; gap:16px; }
.tete { display:flex; gap:12px; align-items:end; flex-wrap:wrap; }
.tete label { flex:1 1 260px; }
label { display:grid; gap:4px; font-size:.875rem; color:var(--doux); }
input[type=text], input[type=url] { width:100%; font:inherit; color:var(--texte); background:var(--fond); border:1px solid var(--trait); border-radius:8px; padding:9px 12px; }
:focus-visible { outline:2px solid var(--bleu); outline-offset:2px; }
.option { border-top:1px solid var(--trait); padding-top:16px; display:grid; gap:10px; }
.case { display:flex; gap:10px; align-items:start; font-size:1rem; color:var(--texte); cursor:pointer; }
.case input { width:18px; height:18px; margin:3px 0 0; flex:none; accent-color:var(--bleu); }
.case small { display:block; }
.detail { display:grid; gap:12px; padding-left:28px; }
.ligne { display:flex; gap:8px; flex-wrap:wrap; } .ligne input { flex:1 1 240px; width:auto; }
button { font:inherit; font-weight:600; border-radius:8px; padding:9px 16px; border:1px solid var(--trait); background:transparent; color:var(--texte); cursor:pointer; }
button.principal { background:var(--bleu); border-color:var(--bleu); color:#fff; }
button:disabled { opacity:.5; cursor:wait; }
.pied { display:flex; gap:14px; align-items:center; flex-wrap:wrap; }
.ok { color:var(--vert); } .erreur { color:var(--rouge); }
pre { margin:0; white-space:pre-wrap; font:inherit; font-size:.875rem; background:var(--fond); border:1px solid var(--trait); border-radius:8px; padding:12px; max-height:360px; overflow:auto; }
[hidden] { display:none !important; }
</style>
<main>
<h1>Notifications Discord</h1>
<div class="doux">Chaque serveur a ses propres options et ses propres salons.</div>
<div id="serveurs"><p class="doux">Chargement…</p></div>
</main>
<template>
<form>
  <div class="tete"><label>Nom affiché sur Discord<input type="text" name="nom" maxlength="80" required></label><span class="doux id"></span></div>
  <div class="option">
    <label class="case"><input type="checkbox" name="alertes"><span>Alertes du serveur<small>Démarrage, arrêt, crash, sauvegarde terminée ou ratée</small></span></label>
    <div class="detail d-alertes"><label>Webhook du salon<input type="url" name="url-alertes" autocomplete="off"></label></div>
  </div>
  <div class="option o-scores">
    <label class="case"><input type="checkbox" name="scores"><span>Scores des runs<small class="infos"></small></span></label>
    <div class="detail d-scores">
      <label>Webhook du salon<input type="url" name="url-scores" autocomplete="off"></label>
      <label class="case"><input type="checkbox" name="everyone"><span>Mentionner @everyone à chaque run</span></label>
      <label>Importer d'anciens scores (facultatif) : chemin du zip Crafty sur la VM
        <span class="ligne"><input type="text" name="archive" placeholder="/chemin/vers/sauvegarde.zip" autocomplete="off"><button type="button" class="apercu">Aperçu</button></span></label>
      <pre hidden></pre>
    </div>
  </div>
  <div class="pied"><button class="principal">Enregistrer</button><span role="status"></span></div>
</form>
</template>
<script>
const zone = document.getElementById('serveurs'), modele = document.querySelector('template');
async function api(chemin, corps) {
  const r = await fetch('/api/serveurs' + chemin, corps && {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(corps)});
  const d = await r.json();
  if (!r.ok) throw new Error(d.erreur);
  return d;
}
function carte(s) {
  const f = modele.content.cloneNode(true).querySelector('form'), c = f.elements, etat = f.querySelector('[role=status]'), pre = f.querySelector('pre');
  f.dataset.uuid = s.uuid;
  c.nom.value = s.nom || '';
  c.nom.placeholder = 'Prominence II';
  f.querySelector('.id').textContent = s.uuid.slice(0, 8);
  c.everyone.checked = s.everyone;
  f.querySelector('.o-scores').hidden = !s.mod && !s.scores;
  f.querySelector('.infos').textContent = s.historique === null ? 'Temps de jeu, morts et trahisons (mod HardcoreReset)' : s.historique + ' runs enregistrés';
  for (const quoi of ['alertes', 'scores']) {
    c[quoi].checked = !!s[quoi];
    c['url-' + quoi].placeholder = s[quoi] ? 'Déjà enregistré (' + s[quoi] + '), vide = garder' : 'https://discord.com/api/webhooks/…';
    const montrer = () => f.querySelector('.d-' + quoi).hidden = !c[quoi].checked;
    c[quoi].onchange = montrer; montrer();
  }
  async function agir(attente, action) {
    f.querySelectorAll('button').forEach(b => b.disabled = true);
    etat.className = 'doux'; etat.textContent = attente;
    try { await action(); } catch (e) { etat.className = 'erreur'; etat.textContent = e.message; }
    f.querySelectorAll('button').forEach(b => b.disabled = false);
  }
  f.querySelector('.apercu').onclick = () => agir('Lecture des logs…', async () => {
    const d = await api('/' + s.uuid + '/apercu', {archive: c.archive.value.trim()});
    pre.textContent = [d.bilan, ...d.runs.reverse()].join('\\n\\n———\\n\\n').replaceAll('**', '');
    pre.hidden = false;
    etat.textContent = 'Aperçu seulement : rien n\\'est encore enregistré.';
  });
  f.onsubmit = ev => { ev.preventDefault(); agir('Enregistrement…', async () => {
    const liste = await api('/' + s.uuid, {nom: c.nom.value, everyone: c.everyone.checked, archive: c.archive.value.trim(),
      alertes: c.alertes.checked ? c['url-alertes'].value : null, scores: c.scores.checked ? c['url-scores'].value : null});
    const neuve = carte(liste.find(x => x.uuid === s.uuid)), e = neuve.querySelector('[role=status]');
    f.replaceWith(neuve);
    e.className = 'ok'; e.textContent = 'Enregistré.';
  }); };
  return f;
}
api('').then(l => zone.replaceChildren(...l.map(carte)), e => { zone.textContent = e.message; });
</script>
"""

if __name__ == "__main__":
    if sys.argv[1:] == ["service"]:
        lancer()
    elif sys.argv[1:] == ["install"]:
        installer()
    else:
        sys.exit(__doc__)
