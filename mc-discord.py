#!/usr/bin/env python3
"""Alertes, statuts et scores des serveurs de jeu Pelican, publiés sur Discord.

Installer ou mettre à jour :  sudo python3 mc-discord.py install
Mot de passe oublié :         sudo mc-discord mot-de-passe
Tout se règle ensuite sur la page web, serveur par serveur.
"""
import contextlib
import glob
import gzip
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from collections import Counter

VERSION = "1.8"
RELEASES = "https://api.github.com/repos/socrux/NotifyGame/releases/latest"
FICHIER = "https://github.com/socrux/NotifyGame/releases/download/v{}/mc-discord.py"

PELICAN = "/srv/data/pelican" if os.path.isdir("/srv/data/pelican") else "/var/lib/pelican"
VOLUMES = PELICAN + "/volumes"
SAUVEGARDES = PELICAN + "/backups"
STATUTS = {PELICAN + "/states.json", "/var/lib/pelican/states.json"}  # le second si seuls les volumes ont été déplacés
LIEN_CONFIG = "/etc/mc-discord.json"  # mène à CONFIG : le service ne peut pas écrire dans /etc
CONFIG = "/var/lib/mc-discord/config.json"
ETAT = "/var/lib/mc-discord/etat.json"
DEMANDE = "/var/lib/mc-discord/maj-demandee"
RELEVES = "/var/lib/mc-discord/releves"  # statistiques brutes de chaque run : de quoi enrichir les anciennes cartes plus tard
RESULTAT = "/var/lib/mc-discord-maj/resultat.json"
EVENEMENTS = "/run/mc-discord-evenements.json"
PROGRAMME = "/usr/local/bin/mc-discord"
UNITES = "/etc/systemd/system/"
ADRESSE = "127.0.0.1:8090"  # proposée à l'installation ; celle qui sert est dans CONFIG
NON_REGLE = {"nom": None, "jeu": None, "alertes": None, "scores": None, "statuts": None, "everyone": True}
SESSION = 7 * 86400  # durée d'une connexion à la page
VERT, ORANGE, ROUGE, VIOLET, OR, GRIS = 0x2ECC71, 0xE67E22, 0xE74C3C, 0x9B59B6, 0xF1C40F, 0x95A5A6
# Alertes et statuts marchent pour tous les jeux ; seul Minecraft a des infos à lui (les scores). Les fichiers servent à deviner le jeu.
JEUX = {
    "minecraft": ("Minecraft", ["server.properties", "eula.txt"]),
    "core-keeper": ("Core Keeper", ["CoreKeeperServer*"]),
    "valheim": ("Valheim", ["valheim_server*"]),
    "satisfactory": ("Satisfactory", ["FactoryServer*"]),
}
CARTES = 10  # au plus dans un message Discord
TETES = "https://minotar.net/helm/{}/64.png"  # chargée par Discord, pas par ce service ; tête par défaut si le pseudo est inconnu
LECTURE = 3  # à augmenter quand lire_ligne change : les logs sont relus pour compléter les anciennes runs

RE_LIGNE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\] \[(.+?)/[A-Z]+\]:?\s*(.*)$")
RE_COULEUR = re.compile(r"§.")
RE_JOURNAL = re.compile(r"(?:^|/)(\d{4}-\d\d-\d\d)-(\d+)\.log\.gz$")
RE_WEBHOOK = re.compile(r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")
RE_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

# ---------------------------------------------------------------- lecture des logs


def scores_neufs():
    return {
        "runs": [], "connus": [], "bloc": None, "lecture": LECTURE,
        "temps": {}, "sessions": {}, "handicaps": {}, "progres": {}, "lieux": {}, "actif": 0, "debut": None,  # run en cours
        "horloge": 0, "seconde": None, "minuit": None, "inode": None, "position": 0,
        "messages": [], "annonce": False, "relance": False,  # [identifiant, empreinte] de chaque message du salon
        "bilan_id": None,  # avant la 1.4 ; gardé pour pouvoir y revenir
    }


def minuit(instant):
    """Le début de la journée : chaque fichier de log ne couvre qu'un jour, à l'heure de la machine."""
    return int(time.mktime((*time.localtime(instant)[:3], 0, 0, 0, 0, 0, -1)))


def fermer_sessions(e, fin, garder=False):
    for joueur, debut in e["sessions"].items():
        e["temps"][joueur] = e["temps"].get(joueur, 0) + max(0, fin - debut)
    e["sessions"] = {j: fin for j in e["sessions"]} if garder else {}


def cle_run(run):
    return run["num"], run["mort"], run["duree"]


def completer(runs, sources):
    """Ajoute à des runs déjà connus les informations qui leur manquent, sans rien remplacer."""
    connus = {cle_run(r): r for r in sources}
    for run in runs:
        for cle, valeur in connus.get(cle_run(run), {}).items():
            if not run.get(cle):
                run[cle] = valeur


def fusionner(connus, lus):
    """Les runs déjà connus, complétés, plus ceux que les logs ont en plus. Ceux qui n'ont plus de logs sont les plus anciens."""
    connus = [r for r in connus if r["mort"] or r["duree"]]  # avant la 1.8, une annonce seule comptait pour un run
    completer(connus, lus)
    gardes, dans_logs = {cle_run(r): r for r in connus}, {cle_run(r) for r in lus}
    return [r for r in connus if cle_run(r) not in dans_logs] + [gardes.get(cle_run(r), r) for r in lus]


def reprendre(ancien, lu):
    """L'état relu dans les logs, avec les runs qui n'y sont plus et les messages du salon."""
    return {**lu, **{cle: ancien[cle] for cle in ("messages", "annonce", "relance", "bilan_id") if cle in ancien},
            "runs": fusionner(ancien.get("runs", []), lu["runs"])}


def finir_run(e):
    """Enregistre le run du bloc en cours. Renvoie None s'il est déjà connu, ou si rien n'a suivi l'annonce."""
    run, e["bloc"] = e["bloc"], None
    if "joueurs" not in run:
        return None
    mort = run["mort"] or ""
    premier = mort.split()[0] if mort else None
    run["victime"] = premier if premier in e["connus"] else None
    par = re.search(r"\b(?:by|par) (\w+)", mort)
    run["tueur"] = par[1] if run["victime"] and par and par[1] in e["connus"] and par[1] != premier else None
    run["lieu"] = run.pop("lieux", {}).get(run["victime"])
    if any(cle_run(r) == cle_run(run) for r in e["runs"]):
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
    if e["sessions"] and fil != "main":  # le monde n'avance que s'il y a quelqu'un
        e["actif"] += e["horloge"] - avant

    if fil == "main":  # ce fil n'écrit qu'au démarrage : après un crash, personne n'a « left the game »
        fermer_sessions(e, avant)
        return finir_run(e) if e["bloc"] else None
    if fil != "Server thread" or not msg:
        return None

    if m := re.fullmatch(r"Handicap de (\w+) : (.+)", msg):  # écrit par le mod handicap-par-run
        recus = e["handicaps"].setdefault(m[1], [])
        recus += [h for h in m[2].split(", ") if h not in recus]
        return None
    if m := re.fullmatch(r"Mort de (\w+) : (\w+) (-?\d+) (-?\d+) (-?\d+) niveau (\d+)", msg):  # par le mod notifygame-stats
        e["lieux"].setdefault(m[1], [m[2], *map(int, m.groups()[2:])])
        return None
    if m := re.fullmatch(r"(\w+) has (?:made the advancement|reached the goal|completed the challenge) \[(.+)\]", msg):
        e["progres"].setdefault(m[1], {}).setdefault(m[2], int(e["actif"]))
        return None
    if m := re.fullmatch(r"WORLD RESET - run #(\d+) is over", msg):
        fini = finir_run(e) if e["bloc"] else None
        e["bloc"] = {"num": int(m[1]), "mort": None, "duree": None}
        return fini
    if e["bloc"]:
        if msg.startswith("A new world has been generated"):
            return finir_run(e)
        if "joueurs" not in e["bloc"]:  # HardcoreReset écrit toujours la mort et la durée ; une annonce seule est un essai, le run continue
            fermer_sessions(e, e["horloge"], garder=True)
            instant = None if e["minuit"] is None else e["minuit"] + seconde
            e["bloc"].update(joueurs=e["temps"], debut=e["debut"], fin=instant, **{cle: e[cle] for cle in ("handicaps", "progres", "lieux")})
            e.update(temps={}, handicaps={}, progres={}, lieux={}, actif=0, debut=instant)
        if m := re.fullmatch(r"Time spent on that world:\s*(.+)", msg):
            e["bloc"]["duree"] = m[1]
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
            e["minuit"] = minuit(st.st_mtime)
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


# ---------------------------------------------------------------- statistiques de Minecraft


def relever(uuid):
    """Le run en cours, sa graine, et les statistiques des joueurs, que Minecraft cumule depuis la création du serveur."""
    etats = glob.glob(f"{VOLUMES}/{uuid}/*/hardcorereset_state.txt")
    if not etats:  # HardcoreReset ne l'écrit qu'à la première mort
        return None
    etat = max(etats, key=os.path.getmtime)
    with open(etat, encoding="utf-8") as f:
        num, graine = f.read().split(":")[:2]
    with open(f"{VOLUMES}/{uuid}/usercache.json", encoding="utf-8") as f:
        noms = {j["uuid"]: j["name"] for j in json.load(f)}
    joueurs, dates = {}, {}
    for chemin in glob.glob(os.path.dirname(etat) + "/players/stats/*.json"):
        if nom := noms.get(os.path.basename(chemin)[:-5]):
            dates[nom] = os.path.getmtime(chemin)
            with open(chemin, encoding="utf-8") as f:
                joueurs[nom] = json.load(f)["stats"]
    return {"num": int(num), "graine": str(int(graine)), "joueurs": joueurs, "dates": dates}


def difference(apres, avant):
    """Ce qu'un joueur a fait entre deux relevés."""
    def temps(stats):
        return stats.get("minecraft:custom", {}).get("minecraft:play_time", 0)

    if temps(apres) < temps(avant):  # le serveur est reparti de zéro
        avant = {}
    return {genre.removeprefix("minecraft:"): {
        cle.removeprefix("minecraft:"): n - avant.get(genre, {}).get(cle, 0)
        for cle, n in liste.items() if n > avant.get(genre, {}).get(cle, 0)} for genre, liste in apres.items()}


def resumer(stats):
    """Les chiffres affichés. Les statistiques brutes restent dans RELEVES, pour pouvoir en montrer d'autres plus tard."""
    perso, mines, tues = (stats.get(genre, {}) for genre in ("custom", "mined", "killed"))
    return {
        "mobs": perso.get("mob_kills", 0), "proie": max(tues.items(), key=lambda x: x[1], default=None), "blocs": sum(mines.values()),
        "diamants": sum(n for bloc, n in mines.items() if bloc.endswith("diamond_ore")),
        "metres": sum(n for cle, n in perso.items() if cle.endswith("_one_cm")) // 100,
        "perdus": perso.get("damage_taken", 0) / 20, "infliges": perso.get("damage_dealt", 0) / 20,  # en cœurs
        "nuits": perso.get("sleep_in_bed", 0), "echanges": perso.get("traded_with_villager", 0),
        "poissons": perso.get("fish_caught", 0), "naissances": perso.get("animals_bred", 0),
    }


def detailler(uuid, runs):
    """Les runs avec leurs chiffres, tirés des relevés."""
    detail = []
    for run in runs:
        releve = charger(f"{RELEVES}/{uuid}/{run['releve']}.json", "joueurs", {}) if run.get("releve") else {}
        detail.append({**run, "retard": releve.get("retard", 0),
                       "chiffres": {j: resumer(stats) for j, stats in releve.get("joueurs", {}).items()}})
    return detail


# ---------------------------------------------------------------- messages

# Le premier motif trouvé dans le message de mort l'emporte. Minuscules exprès : « Drowned » est un mob, « drowned » une noyade.
CAUSES = [
    (r"out of the world|confines|same world", "🕳️ Vide"),
    (r"blown up|blew up|with a bang|Intentional", "💥 Explosion"),
    (r"fireballed|shot by|pummeled", "🏹 Projectile"),
    (r"stalactite|anvil|falling block|suffocated|squashed|squished", "🪨 Écrasement"),
    (r"\bfell\b|doomed to fall|hit the ground|kinetic|stalagmite", "🪂 Chute"),
    (r"drowned", "🌊 Noyade"),
    (r"lava|danger zone", "🌋 Lave"),
    (r"flames|fire|burned|roasted", "🔥 Feu"),
    (r"starved", "🍗 Faim"),
    (r"dehydration", "🥵 Soif"),
    (r"withered", "🥀 Effet Wither"),
    (r"cactus|pricked|berry bush", "🌵 Plante piquante"),
    (r"stung", "🐝 Abeilles"),
    (r"froze", "🧊 Froid"),
    (r"lightning", "⚡ Foudre"),
    (r"sonically", "📢 Cri du Warden"),
    (r"magic", "🧪 Magie"),
    (r"slain|killed|impaled|smashed|speared|because of", "🗡️ Combat"),
]
MOBS = {  # noms du jeu en français ; un mob absent d'ici garde son nom anglais
    "bee": "abeille", "blaze": "blaze", "bogged": "embourbé", "breeze": "breeze", "cave_spider": "araignée venimeuse",
    "chicken": "poule", "cod": "morue", "cow": "vache", "creaking": "grinceur", "creeper": "creeper", "drowned": "noyé",
    "elder_guardian": "grand gardien", "ender_dragon": "ender dragon", "enderman": "enderman", "endermite": "endermite",
    "evoker": "évocateur", "ghast": "ghast", "glow_squid": "poulpe luisant", "guardian": "gardien", "hoglin": "hoglin",
    "horse": "cheval", "husk": "momifié", "iron_golem": "golem de fer", "magma_cube": "cube de magma", "parched": "desséché",
    "phantom": "phantom", "pig": "cochon", "piglin": "piglin", "piglin_brute": "piglin barbare", "pillager": "pillard",
    "polar_bear": "ours blanc", "pufferfish": "poisson-globe", "rabbit": "lapin", "ravager": "ravageur", "salmon": "saumon",
    "sheep": "mouton", "shulker": "shulker", "silverfish": "poisson d'argent", "skeleton": "squelette", "slime": "slime",
    "spider": "araignée", "squid": "poulpe", "stray": "vagabond", "vex": "vex", "villager": "villageois", "vindicator": "vindicateur",
    "wandering_trader": "marchand ambulant", "warden": "warden", "witch": "sorcière", "wither": "wither",
    "wither_skeleton": "wither squelette", "wolf": "loup", "zoglin": "zoglin", "zombie": "zombie",
    "zombie_villager": "zombie-villageois", "zombified_piglin": "piglin zombifié",
}
ETAPES = {  # les progrès qui racontent un run ; les autres sont seulement comptés
    "Monster Hunter": "🗡️ Premier monstre tué", "Sweet Dreams": "🛏️ Première nuit au lit", "What a Deal!": "🤝 Premier échange",
    "Acquire Hardware": "🔩 Premier fer", "Suit Up": "🛡️ Armure en fer", "Hot Stuff": "🪣 Seau de lave",
    "Ice Bucket Challenge": "🟪 Obsidienne", "Diamonds!": "💎 Premier diamant", "Cover Me with Diamonds": "💠 Armure en diamant",
    "Enchanter": "✨ Premier enchantement", "We Need to Go Deeper": "🔥 Entrée dans le Nether",
    "A Terrible Fortress": "🏰 Forteresse du Nether", "Those Were the Days": "🐷 Bastion", "Into Fire": "🥢 Bâton de blaze",
    "Local Brewery": "🧪 Première potion", "Hidden in the Depths": "🟤 Débris antiques", "Cover Me in Debris": "⬛ Armure en netherite",
    "Spooky Scary Skeleton": "💀 Crâne de wither squelette", "Withering Heights": "☠️ Wither invoqué",
    "Bring Home the Beacon": "🔦 Balise", "Zombie Doctor": "💉 Zombie-villageois soigné", "Postmortal": "🗿 Totem utilisé",
    "Hero of the Village": "🦸 Raid gagné", "Eye Spy": "👁️ Portail de l'End trouvé", "The End?": "🌌 Entrée dans l'End",
    "Free the End": "🐉 Dragon vaincu", "The City at the End of the Game": "🏙️ Cité de l'End", "Sky's the Limit": "🪽 Élytres",
}


def duree(secondes):
    h, reste = divmod(int(secondes), 3600)
    m, s = divmod(reste, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s" if m else f"{s}s"


def duree_courte(secondes):
    """Sans les secondes au-delà d'une heure : la place est comptée."""
    return duree(secondes).rsplit(" ", 1)[0] if secondes >= 3600 else duree(secondes)


def par_valeur(d):
    return sorted(d.items() if isinstance(d, dict) else d, key=lambda kv: -kv[1])


def champ(nom, lignes, limite=1024):
    """Un cadre d'une carte Discord, qui refuse les textes vides ou trop longs."""
    texte = "\n".join(lignes) or "—"
    if len(texte) > limite:
        texte = texte[:limite - 2].rsplit("\n", 1)[0] + "\n…"
    return {"name": nom, "value": texte, "inline": True}


def carte(titre, description, couleur, champs):
    return {"title": titre[:256], "description": description, "color": couleur, "fields": champs[:25]}


def en_secondes(texte):
    """« 1h 24m 10s », écrit par HardcoreReset."""
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+) ?([dhms])", texte or ""))


def nombre(n):
    return f"{n:,.0f}".replace(",", " ")


def pluriel(n, mot):
    return f"{nombre(n)} {mot}{'s' if n > 1 else ''}"


def distance(metres):
    return f"{metres / 1000:.1f} km".replace(".", ",") if metres >= 1000 else f"{metres} m"


def nom_mob(nom):
    return MOBS.get(nom.lower().replace(" ", "_"), nom.replace("_", " "))


def cause_mort(run):
    """La cause en français, et le mob en cause s'il y en a un."""
    if run["tueur"]:
        return "⚔️ Trahison", None
    texte = re.sub(r" (using|with|wielding) \[.*", "", (run["mort"] or "").removeprefix(run["victime"] or ""))
    cause = next((nom for motif, nom in CAUSES if re.search(motif, texte)), "☠️ Mort inconnue")
    # Une majuscule : ni « by magic », ni « by a falling anvil ».
    par = re.search(r"\b(?:by|from|due to|because of|fighting|escape|hurt) ((?:[A-Z][\w'-]* ?)+)", texte)
    return cause, par and nom_mob(par[1].strip())


def lignes_chiffres(c):
    """Les chiffres d'un joueur pendant un run, sans ceux qui sont à zéro. Lignes courtes : Discord met trois joueurs côte à côte."""
    mob, n = c["proie"] or (None, 0)
    lignes = [
        c["mobs"] and f"🗡️ {pluriel(c['mobs'], 'mob')}" + (f" ({nom_mob(mob)} ×{nombre(n)})" if mob else ""),
        c["blocs"] and f"⛏️ {pluriel(c['blocs'], 'bloc')}" + (f" · {nombre(c['diamants'])} 💎" if c["diamants"] else ""),
        c["metres"] and f"🥾 {distance(c['metres'])}"]
    lignes += [f"{signe} {pluriel(c[cle], mot)}{suite}" for cle, signe, mot, suite in (
        ("perdus", "💔", "cœur", " en moins"), ("infliges", "👊", "cœur", " infligés"), ("nuits", "🛌", "nuit", ""),
        ("echanges", "🤝", "échange", ""), ("poissons", "🎣", "poisson", ""), ("naissances", "🐣", "naissance", "")) if c[cle] >= 0.5]
    return [ligne for ligne in lignes if ligne]


def champ_etapes(progres):
    """Le premier à atteindre chaque étape, dans l'ordre."""
    premiers = {}
    for joueur, obtenus in progres.items():
        for titre, t in obtenus.items():
            if titre in ETAPES and (titre not in premiers or t < premiers[titre][0]):
                premiers[titre] = t, joueur
    lignes = [f"`{duree(t)}` {ETAPES[titre]} · {joueur}" for titre, (t, joueur) in sorted(premiers.items(), key=lambda x: x[1])]
    return [{**champ("🎯 Étapes", lignes, 1000), "inline": False}] if lignes else []


def carte_run(run):
    # get() : les runs d'avant la 1.5 n'ont que ce que leurs logs ont permis de retrouver.
    victime, tueur, progres, (cause, mob) = run["victime"], run["tueur"], run.get("progres") or {}, cause_mort(run)
    if tueur:
        titre = f"⚔️ Run #{run['num']} · {victime} assassiné·e par {tueur}"
    else:
        titre = " · ".join(filter(None, [f"💀 Run #{run['num']}", victime, cause + (f" ({mob})" if mob else "")]))
    lignes = [f"> {run['mort'][:300]}"] if run["mort"] else []
    lignes.append(f"⏱️ Temps survécu : **{run['duree'] or 'inconnu'}**")
    if run.get("fin"):  # Discord montre l'heure de celui qui lit
        jours = ["", *(f"<t:{t}:d> <t:{t}:t>" for t in (run.get("debut"), run["fin"]) if t)]
        if len(jours) == 3 and minuit(run["debut"]) == minuit(run["fin"]):  # le même jour n'est écrit qu'une fois
            jours[2] = f"<t:{run['fin']}:t>"
        lignes.append("📅 " + " → ".join(jours[1:]))
    if run.get("lieu"):
        monde, x, y, z, niveau = run["lieu"]
        monde = "Nether" if "nether" in monde else "End" if "end" in monde else "Surface"
        lignes.append(f"📍 {monde} ({x}, {y}, {z}), niveau {niveau}")
    if run.get("graine"):
        lignes.append(f"🌱 Graine : `{run['graine']}`")
    if run.get("retard", 0) > 60:  # sans le mod notifygame-stats, Minecraft n'écrit ses statistiques que toutes les 5 minutes
        lignes.append(f"-# Chiffres arrêtés {duree(run['retard'])} avant la fin.")
    champs = champ_etapes(progres)
    for joueur, t in par_valeur(run["joueurs"]):
        signe = "☠️" if joueur == victime else "⚔️" if joueur == tueur else "👤"
        details = [f"⏳ {duree_courte(t)}"]
        if recus := run.get("handicaps", {}).get(joueur):
            details.append(f"♿ {', '.join(recus)}")
        if c := run.get("chiffres", {}).get(joueur):
            details += lignes_chiffres(c)
        if joueur in progres:
            details.append(f"🏅 {len(progres[joueur])} progrès")
        champs.append(champ(f"{signe} {joueur}", details, min(1024, 3400 // min(24, len(run["joueurs"])))))
    return carte(titre, "\n".join(lignes), VIOLET if tueur else ROUGE, champs)


def carte_en_cours(e):
    """Le run pas encore fini, ou None si personne n'y a joué. Sans durées : le message serait modifié sans arrêt."""
    joueurs = sorted({*e["temps"], *e["sessions"], *e["handicaps"]}, key=str.lower)
    if not joueurs:
        return None
    champs = champ_etapes(e["progres"])
    for joueur in joueurs[:24]:
        details = [f"♿ {', '.join(recus)}"] if (recus := e["handicaps"].get(joueur)) else []
        if joueur in e["progres"]:
            details.append(f"🏅 {len(e['progres'][joueur])} progrès")
        champs.append(champ(f"👤 {joueur}", details, 3400 // min(24, len(joueurs)) if len(joueurs) > 3 else 1024))
    numero = f" #{e['runs'][-1]['num'] + 1}" if e["runs"] else ""
    depuis = f"📅 <t:{e['debut']}:d> <t:{e['debut']}:t>, <t:{e['debut']}:R>" if e["debut"] else ""
    return carte(f"🟢 Run{numero} en cours", depuis, VERT, champs)


def classement(titre, scores, montrer, maximum):
    """Une ligne pleine largeur : en colonnes, tout se coupe dès que la fenêtre de Discord est étroite."""
    places = [f"{'🥇🥈🥉'[i] if i < 3 else f'{i + 1}.'} **{nom}** {montrer(n)}".replace(" ", "\u00a0")  # une place ne se coupe pas
              for i, (nom, n) in enumerate(par_valeur(scores)[:maximum])]
    return {**champ(titre, [" · ".join(places)]), "inline": False}


def carte_podium(e):
    runs, totaux, progres = e["runs"], Counter(e["temps"]), Counter()
    sommes = {cle: Counter() for cle in ("mobs", "blocs", "diamants", "metres")}
    for run in runs:
        totaux.update(run["joueurs"])
        progres.update({joueur: len(obtenus) for joueur, obtenus in (run.get("progres") or {}).items()})
        for joueur, c in run.get("chiffres", {}).items():
            for cle, somme in sommes.items():
                somme[joueur] += c[cle]
    durees = [(f"Run #{r['num']}", t) for r in runs if (t := en_secondes(r["duree"]))]  # deux runs peuvent avoir le même numéro
    trahisons = sum(1 for r in runs if r["tueur"])

    texte = f"🪦 Runs terminés : **{len(runs)}**\n⏳ Temps de jeu total : **{duree(sum(totaux.values()))}**"
    if durees:
        texte += f"\n📏 Survie moyenne : **{duree(sum(t for _, t in durees) / len(durees))}**"
    if trahisons:
        texte += f"\n⚔️ Trahisons : **{trahisons}**"

    champs = []
    for nom, scores, montrer, maximum in (
            ("⏱️ Plus longues runs", durees, duree_courte, 5),
            ("⏳ Temps de jeu", totaux, duree_courte, 10),
            ("☠️ Morts", Counter(r["victime"] for r in runs if r["victime"]), nombre, 10),
            ("🪦 Causes de mort", Counter(cause_mort(r)[0] for r in runs), nombre, 5),
            ("🗡️ Mobs tués", +sommes["mobs"], nombre, 5),  # + retire les zéros
            ("⛏️ Blocs minés", +sommes["blocs"], nombre, 5),
            ("💎 Diamants minés", +sommes["diamants"], nombre, 5),
            ("🥾 Distance", +sommes["metres"], distance, 5),
            ("🏅 Progrès", +progres, nombre, 5)):
        if scores:
            champs.append(classement(nom, scores, montrer, maximum))
    return carte("🏆 PODIUM", texte, OR, champs)


def pages_scores(e):
    """Tout le salon : les runs du plus ancien au plus récent, puis le podium, en aussi peu de messages que possible."""
    pages, place = [], 0
    for c in filter(None, [*map(carte_run, e["runs"]), carte_en_cours(e), carte_podium(e)]):
        taille = len(c["title"] + c["description"]) + sum(len(x["name"] + x["value"]) for x in c["fields"])
        if not pages or len(pages[-1]["embeds"]) == CARTES or taille > place:  # Discord : 6000 caractères par message
            pages.append({"content": "", "embeds": []})
            place = 5900
        pages[-1]["embeds"].append(c)
        place -= taille
    if e["runs"]:  # hors des cartes : c'est ce qu'on lit dans la notification du téléphone
        pages[-1]["content"] = f"🚨 **WORLD RESET — Run #{e['runs'][-1]['num']}**"
    return pages


def en_texte(c):
    """Une carte en texte simple, pour l'aperçu de la page."""
    texte = "\n".join([c["title"], c["description"], *(f"\n{x['name']}\n{x['value']}" for x in c["fields"])])
    return re.sub(r"<t:(\d+):([dt])>", lambda m: time.strftime("%d/%m/%Y" if m[2] == "d" else "%H:%M", time.localtime(int(m[1]))), texte)


# ---------------------------------------------------------------- Discord


def discord(url, methode, message=None, mentions=()):
    """`message` : un texte simple, ou une carte."""
    corps = None
    if message is not None:
        if isinstance(message, str):
            message = {"content": message if len(message) <= 1900 else message[:1897] + "..."}
        corps = json.dumps({**message, "allowed_mentions": {"parse": list(mentions)}}).encode()
    requete = urllib.request.Request(url, data=corps, method=methode, headers={
        "Content-Type": "application/json",
        "User-Agent": "MinecraftStatsBot/2.0",  # Discord refuse celui de Python (HTTP 403)
    })
    with urllib.request.urlopen(requete, timeout=15) as r:
        return json.loads(r.read() or b"{}")


def supprimer(url, message):
    try:
        discord(f"{url}/messages/{message}", "DELETE")
    except urllib.error.HTTPError as err:
        if err.code != 404:  # déjà supprimé à la main
            raise


def attente(err):
    """Secondes avant de réessayer, ou None si Discord refuse pour de bon."""
    if isinstance(err, urllib.error.HTTPError):
        return max(5, float(err.headers.get("Retry-After") or 30)) if err.code == 429 or err.code >= 500 else None
    return 30


def envoyer(etat, cfg):
    """Vide la file des alertes. Renvoie le nombre de secondes à attendre avant de réessayer."""
    while etat["envois"]:
        envoi = etat["envois"][0]
        url = cfg["serveurs"].get(envoi["uuid"], {}).get("alertes")
        try:
            if url:  # sinon désactivé entre-temps
                discord(url, "POST", envoi["texte"])
        except OSError as err:
            if delai := attente(err):
                print(f"Discord injoignable, nouvel essai dans {delai:.0f} s : {err}")
                return delai
            print(f"Message refusé par Discord ({err}), abandonné : {envoi}")
        etat["envois"].pop(0)
        sauver(ETAT, etat)
    return 0


def synchroniser(url, e, pages):
    """Met le salon des scores à jour en ne touchant qu'aux messages qui changent. Reprend où il en était après une erreur."""
    messages = e["messages"]

    def garder(nombre):
        while len(messages) > nombre:
            supprimer(url, messages[-1][0])
            messages.pop()

    if e["relance"]:
        garder(0)
        e["relance"] = False
    # Modifier un message ne prévient personne : pour @everyone, le dernier est supprimé puis renvoyé.
    garder(len(pages) - 1 if e["annonce"] else len(pages))
    for i, page in enumerate(pages):
        empreinte = hashlib.sha256(json.dumps(page).encode()).hexdigest()
        if i < len(messages) and messages[i][1] != empreinte:
            try:
                discord(f"{url}/messages/{messages[i][0]}", "PATCH", page)
                messages[i][1] = empreinte
            except urllib.error.HTTPError as err:
                if err.code != 404:
                    raise
                garder(i + 1)  # supprimé à la main : les suivants repartent aussi, pour rester dans l'ordre
                messages.pop()
        if i >= len(messages):
            annonce = e["annonce"] and page is pages[-1]
            envoi = {**page, "content": "@everyone " + page["content"]} if annonce else page
            messages.append([discord(url + "?wait=true", "POST", envoi, ["everyone"] if annonce else [])["id"], empreinte])
    e["annonce"] = False


def alerter(etat, uuid, texte):
    etat["envois"].append({"uuid": uuid, "type": "alerte", "texte": texte})


# ---------------------------------------------------------------- alertes des serveurs


def alertes_serveurs(etat, cfg):
    # shortcut: la liste est relue en entier et ne se vide qu'au redémarrage ; à revoir au-delà de quelques Mo.
    with open(EVENEMENTS, encoding="utf-8") as f:
        lignes = f.readlines()
    for ligne in lignes:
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


# ---------------------------------------------------------------- en ligne ou hors ligne


def lire_statuts():
    """État de chaque serveur selon Wings, qui réécrit ce fichier chaque minute. Vide s'il ne le fait plus."""
    dates = {chemin: os.path.getmtime(chemin) for chemin in STATUTS if os.path.exists(chemin)}
    chemin = max(dates, key=dates.get, default=None)
    if not chemin or time.time() - dates[chemin] > 180:
        return {}
    with open(chemin, "rb") as f:
        return json.load(f)


def cartes_statut(nom, statut, depuis, joueurs, places):
    """La carte d'un serveur, puis une petite carte par joueur : Discord n'accepte une image à côté d'un nom qu'en tête de carte."""
    signe, texte, verbe, couleur = {
        "running": ("🟢", "En ligne", "démarré", VERT), "offline": ("🔴", "Hors ligne", "arrêté", ROUGE),
        "starting": ("🟡", "Démarre…", None, ORANGE), "stopping": ("🟡", "S'arrête…", None, ORANGE),
    }.get(statut, ("⚪", "État inconnu", None, GRIS))
    # Discord affiche « il y a 3 heures » et le tient à jour tout seul.
    lignes = [f"**{texte}**" + (f", {verbe} <t:{depuis}:R>" if verbe and depuis else "")]
    if joueurs is not None:
        lignes.append(f"👥 {pluriel(len(joueurs), 'joueur') if joueurs else 'Personne'} en jeu")
    joueurs = joueurs or []
    if sans_tete := ", ".join(f"`{j}`" for j in joueurs[places:]):
        lignes[-1] += (", dont " if places else " : ") + (sans_tete if len(sans_tete) <= 350 else sans_tete[:350].rsplit(",", 1)[0] + "…")
    return [carte(f"{signe} {nom}", "\n".join(lignes), couleur, [])] + [
        {"color": couleur, "author": {"name": j, "icon_url": TETES.format(urllib.parse.quote(j))}} for j in joueurs[:places]]


def actualiser_statuts(etat, cfg, presents):
    """Un message par salon, modifié sur place, avec tous les serveurs qui partagent son webhook."""
    vus, messages, salons = etat.setdefault("statuts", {}), etat.setdefault("messages", {}), {}
    for uuid, serveur in cfg["serveurs"].items():
        if serveur.get("statuts"):
            salons.setdefault(serveur["statuts"], []).append((serveur["nom"], uuid))
    for url in set(messages) - set(salons):
        try:
            if messages[url]["id"]:
                supprimer(url, messages[url]["id"])
        except OSError as err:  # sinon il annoncerait pour toujours le dernier état connu
            print(f"Ancien message des statuts pas encore supprimé : {err}")
            continue
        del messages[url]
    if not salons:
        return
    lus, maintenant = lire_statuts(), int(time.time())
    for uuid, statut in lus.items():
        if uuid not in vus or vus[uuid][0] != statut:
            vus[uuid] = [statut, maintenant if uuid in vus else None]
    for url, serveurs in salons.items():
        cartes, a_venir = [], len(serveurs)
        for nom, uuid in sorted(serveurs):
            a_venir -= 1
            statut = lus.get(uuid)
            cartes += cartes_statut(nom, statut, vus.get(uuid, [None, None])[1], presents(uuid, statut),
                                    max(0, CARTES - len(cartes) - 1 - a_venir))
        m = messages.setdefault(url, {"id": None, "champs": None, "prochain": 0})
        # Réécrit toutes les 10 min même sans changement : si toute la machine tombe, la date le montre.
        if maintenant < m["prochain"] and m.get("champs", ()) in (None, cartes):  # () : message écrit par la 1.2
            continue
        complet = {"content": f"## 📡 État des serveurs\nVérifié <t:{maintenant}:R>\n"
                              "-# Au-delà de 20 minutes, la machine ne répond plus.", "embeds": cartes[:CARTES]}
        try:
            if m["id"] and m.get("relance"):
                supprimer(url, m["id"])
                m["id"] = None
            if m["id"]:
                try:
                    discord(f"{url}/messages/{m['id']}", "PATCH", complet)
                except urllib.error.HTTPError as err:
                    if err.code != 404:
                        raise
                    m["id"] = None  # supprimé à la main : on en remet un
            if not m["id"]:
                m["id"] = discord(url + "?wait=true", "POST", complet)["id"]
            m.update(champs=cartes, prochain=maintenant + 600, relance=False)
        except OSError as err:
            delai = max(60, attente(err) or 600)
            m.update(champs=None, prochain=maintenant + delai)
            print(f"Statuts pas envoyés, nouvel essai dans {delai:.0f} s : {err}")


# ---------------------------------------------------------------- service


def charger(chemin, cle, defaut):
    """Repart de `defaut` si le fichier n'existe pas ou date de la première version (sans `cle`)."""
    try:
        with open(chemin, "rb") as f:
            contenu = json.load(f)
    except FileNotFoundError:
        return defaut
    return contenu if cle in contenu else defaut


def ecrire(chemin, octets, mode):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(chemin + ".tmp")
    with open(chemin + ".tmp", "xb") as f:  # x : root n'écrit jamais à travers un lien posé dans le dossier du service
        os.fchmod(f.fileno(), mode)
        f.write(octets)
        f.flush()
        os.fsync(f.fileno())  # une coupure ne doit pas laisser un fichier vide
    os.replace(chemin + ".tmp", chemin)


def sauver(chemin, contenu):
    ecrire(chemin, json.dumps(contenu, indent=1, ensure_ascii=False).encode(), 0o600)


def importer(archive, dossier_logs, derniers=0):
    """Reconstruit l'historique : logs de la sauvegarde Crafty s'il y en a une, puis ceux du serveur (0 = tous)."""
    e = scores_neufs()

    def cle(chemin):
        m = RE_JOURNAL.search(chemin)
        return m[1], int(m[2])

    def lire_gz(nom_fichier, octets):
        e["minuit"] = int(time.mktime(time.strptime(cle(nom_fichier)[0], "%Y-%m-%d")))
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
                    e["minuit"] = minuit(time.mktime((*z.getinfo("logs/latest.log").date_time, 0, 0, -1)))
                    lire_octets(e, z.read("logs/latest.log"))
        except (OSError, zipfile.BadZipFile) as err:
            raise ValueError(f"Impossible de lire ce zip sur la VM : {err}")
    for chemin in sorted(filter(RE_JOURNAL.search, glob.glob(dossier_logs + "/*.log.gz")), key=cle)[-derniers:]:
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


def hacher(mot_de_passe, sel=None):
    sel = sel or secrets.token_hex(16)
    return {"sel": sel, "hache": hashlib.scrypt(mot_de_passe.encode(), salt=bytes.fromhex(sel), n=2**14, r=8, p=5).hex()}


def derniere_release():
    """Numéro et empreinte SHA-256 de la dernière version publiée sur GitHub."""
    with urllib.request.urlopen(RELEASES, timeout=15) as r:
        release = json.load(r)
    m = re.fullmatch(r"v(\d+(?:\.\d+)*)", release["tag_name"])
    empreintes = [a["digest"] for a in release["assets"] if a["name"] == "mc-discord.py"]
    if not m or not empreintes or not re.fullmatch(r"sha256:[0-9a-f]{64}", empreintes[0] or ""):
        raise ValueError("la dernière version publiée sur GitHub est incomplète")
    return m[1], empreintes[0].removeprefix("sha256:")


def deviner_jeu(uuid):
    return next((jeu for jeu, (_, fichiers) in JEUX.items() if any(glob.glob(f"{VOLUMES}/{uuid}/{f}") for f in fichiers)), None)


def plus_recente(version):
    return [int(n) for n in version.split(".")] > [int(n) for n in VERSION.split(".")]


class Service:
    def __init__(self):
        self.cfg = charger(CONFIG, "serveurs", {"serveurs": {}})
        if isinstance(self.cfg.get("mot_de_passe"), str):  # la 1.0 le gardait en clair
            self.cfg["mot_de_passe"] = hacher(self.cfg["mot_de_passe"])
            sauver(CONFIG, self.cfg)
        self.etat = charger(ETAT, "scores", {
            "scores": {}, "envois": [], "sauvegardes": [], "evenement": time.time_ns()})
        for e in self.etat["scores"].values():
            if "messages" not in e:  # avant la 1.4 : l'ancien bilan devient le premier message
                e["messages"], e["annonce"] = [[e["bilan_id"], None]] if e["bilan_id"] else [], False
            e.setdefault("lecture", 0)  # avant la 1.5 : ses logs seront relus
            for cle, valeur in scores_neufs().items():
                e.setdefault(cle, valeur)
        self.etat["envois"] = [x for x in self.etat["envois"] if x["type"] == "alerte"]
        # Tous au démarrage : si une mise à jour change le style, les anciens messages suivent.
        self.a_publier = {uuid for uuid, s in self.cfg["serveurs"].items() if s["scores"]}
        for uuid in self.a_publier:
            if not os.path.exists(f"{RELEVES}/{uuid}/depart.json"):
                self.relever(uuid)
        self.ouverts = {}  # uuid → latest.log ouvert
        self.en_cours = {}  # uuid → carte du run en cours, pour ne modifier le message que si elle change
        self.presences = {}  # uuid → (lecture en cours, latest.log ouvert), pour les joueurs connectés
        self.verrou = threading.Lock()
        self.prochain_envoi = self.prochains_scores = self.prochaine_alerte = self.prochaine_version = 0
        self.publiee = None
        self.sessions = {}  # jeton → fin ; en mémoire, donc un redémarrage déconnecte
        self.echecs = {}  # adresse IP → (nombre, fin du blocage)
        self.verrou_acces = threading.Lock()

    def tour(self):
        cfg, etat, change = self.cfg, self.etat, False
        for uuid, serveur in cfg["serveurs"].items():
            if not serveur["scores"]:
                continue
            e = etat["scores"][uuid]
            position, direct = (e["inode"], e["position"]), self.ouverts.get(uuid)
            self.ouverts[uuid], runs = suivre(e, f"{VOLUMES}/{uuid}/logs/latest.log", direct)
            change = change or position != (e["inode"], e["position"])
            if e["lecture"] != LECTURE:
                e.update(reprendre(e, importer(None, f"{VOLUMES}/{uuid}/logs")))  # des logs ont pu être ajoutés à la main depuis
                if f := self.ouverts.pop(uuid):  # rouvert au prochain tour, là où la relecture s'est arrêtée
                    f.close()
                change = True
            for run in runs:
                print(f"{serveur['nom']} : run #{run['num']} terminé, {run['mort']}")
            if self.en_cours.get(uuid) != (en_cours := carte_en_cours(e)):
                self.en_cours[uuid] = en_cours
                self.a_publier.add(uuid)
            if runs:
                self.relever(uuid, runs[0], bool(direct) and len(runs) == 1)
                self.a_publier.add(uuid)
                e["annonce"] = serveur["everyone"]
        if time.time() >= self.prochaine_alerte:
            self.prochaine_alerte = time.time() + 15
            try:
                alertes_serveurs(etat, cfg)
                alertes_sauvegardes(etat, cfg)
            except (subprocess.SubprocessError, OSError, ValueError, KeyError) as err:
                print(f"Alertes indisponibles : {err!r}")
            try:
                actualiser_statuts(etat, cfg, self.presents)
            except (OSError, ValueError) as err:  # lu pendant que Wings l'écrivait : le prochain tour est dans 15 s
                print(f"Statuts illisibles : {err!r}")
            change = True
        if change:
            sauver(ETAT, etat)
        if etat["envois"] and time.time() >= self.prochain_envoi:
            self.prochain_envoi = time.time() + envoyer(etat, cfg)
        if self.a_publier and time.time() >= self.prochains_scores:
            self.publier_scores()

    def presents(self, uuid, statut):
        """Les joueurs connectés d'après les logs, ou None si on ne sait pas. À part des scores, que tous les serveurs n'ont pas."""
        if statut != "running" or (self.cfg["serveurs"][uuid].get("jeu") or deviner_jeu(uuid)) != "minecraft":
            _, f = self.presences.pop(uuid, (None, None))  # relu au retour : après un crash, personne n'a « left the game »
            if f:
                f.close()
            return None
        dossier = f"{VOLUMES}/{uuid}/logs"
        try:
            # shortcut: 7 fichiers relus au départ ; un joueur connecté depuis plus longtemps n'est pas vu avant sa reconnexion.
            e, f = self.presences.get(uuid) or (importer(None, dossier, 7), None)
            self.presences[uuid] = e, suivre(e, dossier + "/latest.log", f)[0]
        except OSError as err:
            return print(f"Joueurs connectés illisibles : {err}")
        return sorted(e["sessions"], key=str.lower) if e["seconde"] is not None else None

    def relever(self, uuid, run=None, direct=False):
        """Range les statistiques du run fini, puis note le point de départ du suivant.

        Pas `direct` : le run a fini pendant que ce service était arrêté, les statistiques débordent déjà sur le suivant."""
        depart = f"{RELEVES}/{uuid}/depart.json"
        try:
            fin, debut = relever(uuid), charger(depart, "joueurs", None)
        except (OSError, ValueError, KeyError) as err:
            return print(f"Statistiques illisibles : {err!r}")
        if not fin:
            return None
        if run and debut and debut["num"] == run["num"]:
            run["graine"] = debut["graine"]
            if direct and debut["entier"]:  # sinon il manquerait le début du run
                attentes = [time.time() - fin["dates"][j] for j in self.etat["scores"][uuid]["sessions"] if j in fin["dates"]]
                run["releve"] = f"{run['num']}-{run['fin']}"
                sauver(f"{RELEVES}/{uuid}/{run['releve']}.json", {"retard": max(attentes, default=0), "joueurs": {
                    j: difference(stats, debut["joueurs"].get(j, {})) for j, stats in fin["joueurs"].items() if j in run["joueurs"]}})
        sauver(depart, {**fin, "entier": direct})

    def publier_scores(self):
        for uuid in sorted(self.a_publier):
            url = self.cfg["serveurs"][uuid]["scores"]
            try:
                if url:  # sinon désactivé entre-temps
                    e = self.etat["scores"][uuid]
                    synchroniser(url, e, pages_scores({**e, "runs": detailler(uuid, e["runs"])}))
                self.a_publier.discard(uuid)
            except OSError as err:
                if delai := attente(err):
                    self.prochains_scores = time.time() + delai
                else:
                    self.a_publier.discard(uuid)
                print(f"Scores pas envoyés, {f'nouvel essai dans {delai:.0f} s' if delai else 'refusés par Discord'} : {err}")
            sauver(ETAT, self.etat)

    def liste(self):
        serveurs = []
        for uuid in sorted(filter(RE_UUID.fullmatch, os.listdir(VOLUMES))):
            s = self.cfg["serveurs"].get(uuid, NON_REGLE)
            serveurs.append({
                "uuid": uuid, "nom": s["nom"], "jeu": s.get("jeu") or deviner_jeu(uuid), "everyone": s["everyone"],
                "mod": bool(glob.glob(f"{VOLUMES}/{uuid}/mods/hardcorereset*.jar")),
                "historique": len(self.etat["scores"][uuid]["runs"]) if uuid in self.etat["scores"] else None,
                # l'adresse complète permet d'écrire dans le salon : elle ne sort jamais d'ici
                **{quoi: s.get(quoi) and "…" + s[quoi][-4:] for quoi in ("alertes", "scores", "statuts")}})
        return serveurs

    def regler(self, uuid, demande):
        avant = self.cfg["serveurs"].get(uuid, NON_REGLE)
        jeu = str(demande.get("jeu") or avant.get("jeu") or deviner_jeu(uuid))
        if jeu not in JEUX:
            raise ValueError("Il faut choisir le jeu de ce serveur.")
        serveur = {"nom": str(demande.get("nom") or "").strip()[:80] or uuid[:8], "jeu": jeu, "everyone": bool(demande.get("everyone"))}
        for quoi in ("alertes", "scores", "statuts"):
            voulu = None if quoi == "scores" and jeu != "minecraft" else demande.get(quoi)
            serveur[quoi] = verifier_webhook(quoi, voulu, avant.get(quoi))
        if serveur["statuts"] and sum(s.get("statuts") == serveur["statuts"] for u, s in self.cfg["serveurs"].items() if u != uuid) >= CARTES:
            raise ValueError(f"Un message Discord montre {CARTES} serveurs au plus : prends un autre salon pour celui-ci.")
        nouveau = None
        if serveur["scores"] and (demande.get("archive") or uuid not in self.etat["scores"]):
            nouveau = importer(demande.get("archive"), f"{VOLUMES}/{uuid}/logs")
        with self.verrou:
            if nouveau:
                self.etat["scores"][uuid] = reprendre(self.etat["scores"].get(uuid, {}), nouveau)
                if f := self.ouverts.pop(uuid, None):
                    f.close()
            if serveur["scores"] != avant["scores"] and uuid in self.etat["scores"]:
                self.etat["scores"][uuid]["messages"] = []  # les anciens sont dans un autre salon
            if serveur["scores"] and not avant["scores"]:
                self.relever(uuid)
            if serveur["scores"] and (nouveau or serveur["scores"] != avant["scores"]):
                self.a_publier.add(uuid)
            if serveur["alertes"] and serveur["alertes"] != avant["alertes"]:
                self.etat["sauvegardes"] += fichiers_sauvegarde(uuid)
                alerter(self.etat, uuid, f"🔔 Alertes activées pour **{serveur['nom']}**")
            self.cfg = {**self.cfg, "serveurs": {**self.cfg["serveurs"], uuid: serveur}}
            sauver(ETAT, self.etat)
            sauver(CONFIG, self.cfg)

    def relancer(self, uuid):
        """Relit les logs de ce serveur, supprime ses messages (scores et statuts) et les renvoie en bas de leur salon, sans @everyone."""
        with self.verrou:
            serveur = self.cfg["serveurs"].get(uuid, NON_REGLE)
            if not serveur["scores"] and not serveur.get("statuts"):
                raise ValueError("Ce serveur n'a ni scores ni statuts à relancer.")
            if serveur["scores"]:
                self.etat["scores"][uuid].update(relance=True, lecture=0)  # 0 : ses logs seront relus
                self.a_publier.add(uuid)
            if m := self.etat.get("messages", {}).get(serveur.get("statuts")):
                m.update(relance=True, prochain=0)
                self.prochaine_alerte = 0
            sauver(ETAT, self.etat)

    def verifier(self, mot_de_passe, ip):
        with self.verrou_acces:  # un essai à la fois, sinon des essais simultanés passeraient sous la limite
            nombre, fin = self.echecs.get(ip, (0, 0))
            if time.time() < fin:
                raise ValueError(f"Trop d'essais, réessaie dans {int(fin - time.time()) // 60 + 1} min.")
            attendu = self.cfg["mot_de_passe"]
            if not hmac.compare_digest(hacher(str(mot_de_passe), attendu["sel"])["hache"], attendu["hache"]):
                nombre += 1
                self.echecs[ip] = nombre, time.time() + 300 if nombre % 5 == 0 else 0
                raise ValueError("Mot de passe incorrect.")
            self.echecs.pop(ip, None)

    def connecter(self, mot_de_passe, ip):
        self.verifier(mot_de_passe, ip)
        jeton = secrets.token_urlsafe(32)
        self.sessions = {j: fin for j, fin in self.sessions.items() if fin > time.time()} | {jeton: time.time() + SESSION}
        return jeton

    def changer_mot_de_passe(self, demande, ip, jeton):
        nouveau = str(demande.get("nouveau") or "")
        if len(nouveau) < 8:
            raise ValueError("Le nouveau mot de passe doit avoir au moins 8 caractères.")
        self.verifier(demande.get("actuel"), ip)
        with self.verrou:
            self.cfg = {**self.cfg, "mot_de_passe": hacher(nouveau)}
            sauver(CONFIG, self.cfg)
        self.sessions = {jeton: self.sessions[jeton]}  # déconnecte les autres navigateurs

    def chercher_version(self):
        self.prochaine_version = time.time() + 600  # GitHub limite le nombre de demandes par heure
        self.publiee = derniere_release()[0]

    def versions(self):
        if time.time() >= self.prochaine_version:
            try:
                self.chercher_version()
            except Exception as err:  # réseau coupé ou réponse inattendue : la page marche sans
                print(f"Dernière version inconnue : {err!r}")
        resultat = charger(RESULTAT, "etat", None)
        return {
            "installee": VERSION, "publiee": self.publiee, "nouvelle": bool(self.publiee and plus_recente(self.publiee)),
            "resultat": resultat,
            # au-delà de 30 min, l'unité de mise à jour a été coupée par systemd
            "en_cours": os.path.exists(DEMANDE) or bool(
                resultat and resultat["etat"] == "en cours" and time.time() - resultat["date"] < 1800)}


# ---------------------------------------------------------------- page web


class Page(http.server.BaseHTTPRequestHandler):
    service = None
    timeout = 30

    def repondre(self, code, corps, genre="application/json", jeton=None):
        octets = (corps if isinstance(corps, str) else json.dumps(corps, ensure_ascii=False)).encode()
        self.send_response(code)
        if jeton is not None:  # vide = déconnexion
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""  # derrière un Caddy
            self.send_header("Set-Cookie", f"mc-discord={jeton}; Path=/; Max-Age={SESSION if jeton else 0}; "
                                           f"HttpOnly; SameSite=Strict{secure}")
        self.send_header("Content-Type", genre + "; charset=utf-8")
        self.send_header("Content-Length", str(len(octets)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(octets)

    def session(self):
        """Le jeton du navigateur s'il est connecté, sinon None."""
        m = re.search(r"(?:^|; )mc-discord=([\w-]+)", self.headers.get("Cookie") or "")
        return m[1] if m and self.service.sessions.get(m[1], 0) > time.time() else None

    def do_GET(self):
        if self.path == "/":
            self.repondre(200, HTML if self.session() else CONNEXION, "text/html")
        elif not self.session():
            self.repondre(401, {"erreur": "Il faut se connecter."})
        elif self.path == "/api/serveurs":
            self.repondre(200, self.service.liste())
        elif self.path == "/api/version":
            self.repondre(200, self.service.versions())
        else:
            self.repondre(404, {"erreur": "Page inconnue."})

    def do_POST(self):
        taille = self.headers.get("Content-Length") or ""
        # Exiger du JSON empêche un autre site ouvert dans le navigateur d'envoyer ce formulaire à notre place.
        if self.headers.get("Content-Type") != "application/json" or not re.fullmatch(r"\d{1,4}", taille, re.ASCII):
            return self.repondre(400, {"erreur": "Requête refusée."})
        try:
            demande = json.loads(self.rfile.read(int(taille)))
            if not isinstance(demande, dict):
                raise ValueError("Requête refusée.")
            self.agir(demande, self.client_address[0], self.session())
        except ValueError as err:
            self.repondre(400, {"erreur": str(err)})

    def agir(self, demande, ip, jeton):
        if self.path == "/api/connexion":
            return self.repondre(200, {}, jeton=self.service.connecter(demande.get("mot_de_passe"), ip))
        if not jeton:
            return self.repondre(401, {"erreur": "Il faut se connecter."})
        if self.path == "/api/deconnexion":
            self.service.sessions.pop(jeton, None)
            return self.repondre(200, {}, jeton="")
        if self.path == "/api/mot-de-passe":
            self.service.changer_mot_de_passe(demande, ip, jeton)
            return self.repondre(200, {})
        if self.path == "/api/verifier":
            try:
                self.service.chercher_version()
            except Exception as err:
                raise ValueError(f"Vérification impossible, réessaie dans quelques minutes : {err}")
            return self.repondre(200, {})
        if self.path == "/api/maj":  # mc-discord-maj.path voit ce fichier vide ; rien d'autre n'est transmis
            open(DEMANDE, "w").close()
            return self.repondre(200, {})
        m = re.fullmatch(r"/api/serveurs/([0-9a-f-]{36})(/apercu|/relancer)?", self.path)
        if not m or m[1] not in os.listdir(VOLUMES):
            return self.repondre(404, {"erreur": "Serveur inconnu."})
        if m[2] == "/relancer":
            self.service.relancer(m[1])
            self.repondre(200, {})
        elif m[2]:
            e = importer(demande.get("archive"), f"{VOLUMES}/{m[1]}/logs")
            self.repondre(200, {"bilan": en_texte(carte_podium(e)), "runs": [en_texte(carte_run(r)) for r in e["runs"]]})
        else:
            self.service.regler(m[1], demande)
            self.repondre(200, self.service.liste())

    def log_message(self, *args):
        pass


def lire_adresse(texte):
    """« 10.8.0.1:8090 » → ("10.8.0.1", 8090)"""
    m = re.fullmatch(r"([\d.]+):(\d{4,5})", str(texte), re.ASCII)
    try:
        hote, port = str(ipaddress.IPv4Address(m[1])), int(m[2])
    except (TypeError, ValueError):
        port = 0
    if not 1024 <= port < 65536:
        raise ValueError(f"Adresse d'écoute incorrecte : {texte} (exemple : {ADRESSE}, port de 1024 à 65535)")
    return hote, port


def ouvrir_page(service, adresse):
    Page.service = service
    while True:  # l'adresse n'existe pas tant que le tunnel n'est pas monté
        try:
            http.server.ThreadingHTTPServer(adresse, Page).serve_forever()
        except OSError as err:
            print(f"Page web indisponible sur {adresse[0]}:{adresse[1]}, nouvel essai dans 30 s : {err}")
            time.sleep(30)


def lancer():
    service = Service()
    threading.Thread(target=ouvrir_page, args=(service, lire_adresse(service.cfg["adresse"])), daemon=True).start()
    print(f"Surveillance démarrée, version {VERSION}")
    while True:
        with service.verrou:
            service.tour()
        # Premier tour réussi : systemd considère le service démarré, sinon l'installation remet l'ancienne version.
        if prise := os.environ.pop("NOTIFY_SOCKET", None):
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.sendto(b"READY=1", prise)
        time.sleep(2)


# ---------------------------------------------------------------- installation

CONTENU_UNITES = {
    # Seule unité qui a besoin de podman, donc de tous les droits : elle ne fait qu'écrire la liste que le service lit.
    "mc-discord-evenements.service": f"""[Unit]
Description=Démarrages et arrêts des conteneurs, pour mc-discord

[Service]
ExecStart=podman events --since 168h --filter type=container --filter event=start --filter event=died --format json
StandardOutput=truncate:{EVENEMENTS}
StandardError=journal
UMask=0077
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
""",
    # Ni root, ni écriture hors de /var/lib/mc-discord. Seul droit gardé : lire les fichiers de Pelican.
    "mc-discord.service": f"""[Unit]
Description=Scores et alertes Minecraft sur Discord
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=0

[Service]
Type=notify
ExecStart=/usr/bin/python3 -I -u {PROGRAMME} service
Restart=always
RestartSec=10
TimeoutStartSec=600
DynamicUser=yes
StateDirectory=mc-discord
StateDirectoryMode=0700
UMask=0077
AmbientCapabilities=CAP_DAC_READ_SEARCH
CapabilityBoundingSet=CAP_DAC_READ_SEARCH
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
ProtectProc=invisible
ProcSubset=pid
ProtectClock=yes
ProtectControlGroups=yes
ProtectHostname=yes
ProtectKernelLogs=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallFilter=~@privileged @resources

[Install]
WantedBy=multi-user.target
""",
    # La page ne peut que déposer un fichier vide ; c'est cette paire, en root, qui installe la release officielle.
    "mc-discord-maj.path": f"""[Unit]
Description=Demande de mise à jour de mc-discord

[Path]
PathExists={DEMANDE}

[Install]
WantedBy=multi-user.target
""",
    "mc-discord-maj.service": f"""[Unit]
Description=Mise à jour de mc-discord vers la dernière version publiée

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -u {PROGRAMME} maj
TimeoutStartSec=1800
StateDirectory=mc-discord-maj
ProtectHome=yes
PrivateTmp=yes
""",
}
A_LANCER = [u for u in CONTENU_UNITES if u != "mc-discord-maj.service"]


def systemctl(*arguments):
    if subprocess.run(["systemctl", "--quiet", *arguments]).returncode:
        sys.exit(f"« systemctl {' '.join(arguments)} » a échoué, le détail est dans « journalctl -u mc-discord »")


def demander_adresse():
    """Lue sur le terminal, car l'entrée standard est prise par le script (… | sudo bash)."""
    try:
        with open("/dev/tty") as terminal:
            print("Adresse d'écoute de la page web. Pour l'ouvrir depuis une autre machine, donne l'adresse de ton VPN.")
            while True:
                print(f"Adresse [{ADRESSE}] : ", end="", flush=True)
                reponse = terminal.readline().strip() or ADRESSE
                try:
                    lire_adresse(reponse)
                    return reponse
                except ValueError as err:
                    print(err)
    except OSError:  # pas de terminal
        return ADRESSE


def photo(chemin):
    """Contenu et droits d'un fichier, ou None s'il n'existe pas."""
    try:
        with open(chemin, "rb") as f:
            return f.read(), os.fstat(f.fileno()).st_mode & 0o777
    except FileNotFoundError:
        return None


def remettre(avant):
    """Revient aux fichiers d'avant l'installation et relance ce qui tournait."""
    nouvelles = [u for u in A_LANCER if avant[UNITES + u] is None]
    if nouvelles:
        subprocess.run(["systemctl", "--quiet", "disable", "--now", *nouvelles])
        subprocess.run(["systemctl", "reset-failed", *nouvelles], stderr=subprocess.DEVNULL)
    for chemin, contenu in avant.items():
        if contenu:
            ecrire(chemin, *contenu)
        else:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(chemin)
    subprocess.run(["systemctl", "daemon-reload"])
    for unite in A_LANCER:
        if unite not in nouvelles:
            subprocess.run(["systemctl", "restart", unite])


def verifier_page(adresse):
    try:
        socket.create_server((adresse[0], 0)).close()
    except OSError:
        return print(f"{adresse[0]} n'existe pas encore sur cette machine : la page s'ouvrira avec le tunnel.")
    for essai in range(10):
        try:
            with urllib.request.urlopen(f"http://{adresse[0]}:{adresse[1]}/", timeout=5) as r:
                if "Notifications Discord" in r.read().decode():
                    return None
        except OSError:
            pass
        time.sleep(1)
    raise ValueError(f"la page web ne répond pas sur {adresse[0]}:{adresse[1]}")


def installer():
    if os.geteuid() != 0:
        sys.exit("À lancer avec sudo.")
    if not os.path.isdir(VOLUMES):
        sys.exit(f"Wings n'est pas installé ici : il n'y a pas de dossier {VOLUMES}.")
    with open(__file__, "rb") as f:
        programme = f.read()
    mot_de_passe = None
    cfg = charger(LIEN_CONFIG, "serveurs", None) or charger(CONFIG, "serveurs", None)
    if not cfg:
        mot_de_passe = secrets.token_urlsafe(9)
        cfg = {"serveurs": {}, "mot_de_passe": hacher(mot_de_passe)}

    chemins = [PROGRAMME, CONFIG, *(UNITES + u for u in CONTENU_UNITES)]
    if not os.path.islink(LIEN_CONFIG):  # 1.0 ou nouvelle installation
        chemins.append(LIEN_CONFIG)
    if not os.path.exists(ETAT):
        chemins.append(ETAT)
    avant = {chemin: photo(chemin) for chemin in chemins}
    if "adresse" not in cfg:  # la 1.0 l'avait en dur dans le programme
        m = re.search(rb'^ADRESSE = \("([\d.]+)", (\d+)\)', avant[PROGRAMME][0] if avant[PROGRAMME] else b"", re.MULTILINE)
        cfg["adresse"] = f"{m[1].decode()}:{m[2].decode()}" if m else demander_adresse()
    adresse = lire_adresse(cfg["adresse"])

    try:
        if avant[PROGRAMME] and avant[PROGRAMME][0] != programme:
            ecrire(PROGRAMME + ".ancien", avant[PROGRAMME][0], 0o755)
        ecrire(PROGRAMME, programme, 0o755)
        if cfg != charger(CONFIG, "serveurs", None):
            sauver(CONFIG, cfg)
        if LIEN_CONFIG in avant:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(LIEN_CONFIG + ".tmp")
            os.symlink(CONFIG, LIEN_CONFIG + ".tmp")
            os.replace(LIEN_CONFIG + ".tmp", LIEN_CONFIG)
        for unite, contenu in CONTENU_UNITES.items():
            ecrire(UNITES + unite, contenu.encode(), 0o644)
        systemctl("daemon-reload")
        systemctl("enable", *A_LANCER)
        for unite in A_LANCER:
            systemctl("restart", unite)
        verifier_page(adresse)
    except BaseException as err:  # même un Ctrl+C ne doit rien laisser à moitié installé
        remettre(avant)
        sys.exit(f"Échec, {'version précédente remise en place' if avant[PROGRAMME] else 'rien n’a été installé'} : {err}")
    print(f"Version {VERSION} installée. Ouvre http://{cfg['adresse']}"
          + (f" (mot de passe : {mot_de_passe})" if mot_de_passe else " (même mot de passe qu'avant)"))


def mettre_a_jour():
    """Lancé en root par mc-discord-maj.service : installe la dernière release officielle, et rien d'autre."""
    def noter(etat, texte):
        print(texte)
        sauver(RESULTAT, {"etat": etat, "texte": texte, "date": time.time()})

    noter("en cours", "Mise à jour demandée")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(DEMANDE)
    try:
        version, empreinte = derniere_release()
        if not plus_recente(version):
            return noter("ok", f"La version {VERSION} est déjà la dernière.")
        with urllib.request.urlopen(FICHIER.format(version), timeout=60) as r:
            octets = r.read(10_000_000)
        if hashlib.sha256(octets).hexdigest() != empreinte:
            raise ValueError("le fichier téléchargé n'a pas la bonne empreinte, rien n'a été installé")
        with tempfile.TemporaryDirectory() as dossier:
            ecrire(dossier + "/mc-discord.py", octets, 0o600)
            r = subprocess.run([sys.executable, "-I", dossier + "/mc-discord.py", "install"], capture_output=True, text=True)
        print(r.stdout + r.stderr)
        if r.returncode:
            raise ValueError((r.stderr.strip() or "l'installation s'est arrêtée").splitlines()[-1].removeprefix("Échec, "))
        noter("ok", f"Version {version} installée.")
    except Exception as err:  # quoi qu'il arrive, la page doit savoir que c'est fini
        noter("erreur", f"Mise à jour impossible : {err}")


def remplacer_mot_de_passe():
    if os.geteuid() != 0:
        sys.exit("À lancer avec sudo.")
    mot_de_passe = secrets.token_urlsafe(9)
    systemctl("stop", "mc-discord")  # sinon il pourrait réécrire l'ancien par-dessus
    sauver(CONFIG, {**charger(CONFIG, "serveurs", None), "mot_de_passe": hacher(mot_de_passe)})
    systemctl("start", "mc-discord")
    print(f"Nouveau mot de passe : {mot_de_passe}")


TETE = """<!doctype html>
<html lang="fr">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Discord · serveurs de jeu</title>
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
.onglets { display:flex; gap:8px; flex-wrap:wrap; margin-top:24px; }
.onglets button[aria-pressed=true] { background:var(--texte); border-color:var(--texte); color:var(--fond); }
.tete label.jeu { flex:0 1 170px; }
select, input[type=text], input[type=url], input[type=password] { width:100%; font:inherit; color:var(--texte); background:var(--fond); border:1px solid var(--trait); border-radius:8px; padding:9px 12px; }
select { height:41px; }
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
.pied { display:flex; gap:14px; align-items:center; flex-wrap:wrap; } .haut { justify-content:space-between; }
.ok { color:var(--vert); } .erreur { color:var(--rouge); }
pre { margin:0; white-space:pre-wrap; font:inherit; font-size:.875rem; background:var(--fond); border:1px solid var(--trait); border-radius:8px; padding:12px; max-height:360px; overflow:auto; }
[hidden] { display:none !important; }
</style>
<script>
async function api(chemin, corps) {
  const r = await fetch('/api' + chemin, corps && {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(corps)});
  if (r.status === 401) location.reload();
  const d = await r.json();
  if (!r.ok) throw new Error(d.erreur);
  return d;
}
async function agir(f, attente, action) {
  const etat = f.querySelector('[role=status]'), boutons = f.querySelectorAll('button');
  boutons.forEach(b => b.disabled = true);
  etat.className = 'doux'; etat.textContent = attente;
  try { await action(etat); } catch (e) { etat.className = 'erreur'; etat.textContent = e.message; }
  boutons.forEach(b => b.disabled = false);
}
</script>
"""

CONNEXION = TETE + """<main>
<h1>Notifications Discord</h1>
<form>
  <label>Mot de passe<input type="password" name="mdp" autocomplete="current-password" required autofocus></label>
  <div class="pied"><button class="principal">Se connecter</button><span role="status"></span></div>
  <small>Oublié ? Sur la machine : sudo mc-discord mot-de-passe</small>
</form>
</main>
<script>
const f = document.querySelector('form');
f.onsubmit = ev => { ev.preventDefault(); agir(f, 'Connexion…', async () => {
  await api('/connexion', {mot_de_passe: f.elements.mdp.value});
  location.reload();
}); };
</script>
"""

HTML = (TETE + """<main>
<div class="pied haut"><h1>Notifications Discord</h1><button id="deconnexion">Se déconnecter</button></div>
<div class="doux">Chaque serveur a ses propres options et ses propres salons.</div>
<nav class="onglets" aria-label="Jeux"></nav>
<p id="vide" class="doux">Chargement…</p>
<div id="serveurs"></div>
<form id="version">
  <div class="pied"><span class="infos"></span><button class="principal" hidden></button></div>
  <span role="status"></span>
</form>
<form id="acces">
  <div class="tete">
    <label>Mot de passe actuel<input type="password" name="actuel" autocomplete="current-password" required></label>
    <label>Nouveau, 8 caractères au moins<input type="password" name="nouveau" autocomplete="new-password" minlength="8" required></label>
  </div>
  <div class="pied"><button>Changer le mot de passe</button><span role="status"></span></div>
</form>
</main>
<template>
<form>
  <div class="tete"><label>Nom affiché sur Discord<input type="text" name="nom" maxlength="80" required></label><label class="jeu">Jeu<select name="jeu" required><option value="">À choisir</option></select></label><span class="doux id"></span></div>
  <div class="option">
    <label class="case"><input type="checkbox" name="alertes"><span>Alertes du serveur<small>Démarrage, arrêt, crash, sauvegarde terminée ou ratée</small></span></label>
    <div class="detail d-alertes"><label>Webhook du salon<input type="url" name="url-alertes" autocomplete="off"></label></div>
  </div>
  <div class="option">
    <label class="case"><input type="checkbox" name="statuts"><span>En ligne ou hors ligne<small>Un seul message, toujours à jour, avec les joueurs connectés (Minecraft). Mieux dans un salon à part, où personne n'écrit. Avec le même webhook, plusieurs serveurs partagent le message.</small></span></label>
    <div class="detail d-statuts"><label>Webhook du salon<input type="url" name="url-statuts" autocomplete="off"></label></div>
  </div>
  <div class="option o-scores">
    <label class="case"><input type="checkbox" name="scores"><span>Scores des runs<small>Un seul message avec toutes les runs (étapes, handicaps, statistiques) et le podium. <span class="infos"></span></small></span></label>
    <div class="detail d-scores">
      <label>Webhook du salon<input type="url" name="url-scores" autocomplete="off"></label>
      <label class="case"><input type="checkbox" name="everyone"><span>Mentionner @everyone à chaque run</span></label>
      <label>Importer d'anciens scores (facultatif) : chemin du zip Crafty sur la VM, hors de /tmp
        <span class="ligne"><input type="text" name="archive" placeholder="/chemin/vers/sauvegarde.zip" autocomplete="off"><button type="button" class="apercu">Aperçu</button></span></label>
      <pre hidden></pre>
    </div>
  </div>
  <div class="pied"><button class="principal">Enregistrer</button><button type="button" class="relancer">Relancer les messages</button><span role="status"></span></div>
</form>
</template>
<script>
const JEUX = __JEUX__, zone = document.getElementById('serveurs'), modele = document.querySelector('template');
const onglets = document.querySelector('.onglets'), vide = document.getElementById('vide');
for (const [jeu, nom] of Object.entries(JEUX)) modele.content.querySelector('select').add(new Option(nom, jeu));

function montrer(jeu) {
  history.replaceState(null, '', '#' + jeu);
  const cartes = [...zone.children], noms = cartes.some(f => !f.dataset.jeu) ? {...JEUX, '': 'À classer'} : JEUX;
  onglets.replaceChildren(...Object.entries(noms).map(([cle, nom]) => {
    const b = document.createElement('button'), n = cartes.filter(f => f.dataset.jeu === cle).length;
    b.textContent = n ? nom + ' (' + n + ')' : nom;
    b.setAttribute('aria-pressed', cle === jeu);
    b.onclick = () => { montrer(cle); onglets.querySelector('[aria-pressed=true]').focus(); };
    return b;
  }));
  for (const f of cartes) f.hidden = f.dataset.jeu !== jeu;
  vide.hidden = cartes.some(f => !f.hidden);
  vide.textContent = 'Aucun serveur ' + noms[jeu] + ' pour le moment. Les infos propres à ce jeu seront ajoutées plus tard.';
}

function carte(s) {
  const f = modele.content.cloneNode(true).querySelector('form'), c = f.elements, pre = f.querySelector('pre');
  f.dataset.uuid = s.uuid;
  c.nom.value = s.nom || '';
  c.nom.placeholder = 'Prominence II';
  f.querySelector('.id').textContent = s.uuid.slice(0, 8);
  c.everyone.checked = s.everyone;
  f.dataset.jeu = c.jeu.value = s.jeu || '';
  c.jeu.onchange = () => f.querySelector('.o-scores').hidden = c.jeu.value !== 'minecraft' || !s.mod && !s.scores;
  c.jeu.onchange();
  f.querySelector('.infos').textContent = s.historique === null ? '' : s.historique + ' runs enregistrés.';
  for (const quoi of ['alertes', 'scores', 'statuts']) {
    c[quoi].checked = !!s[quoi];
    c['url-' + quoi].placeholder = s[quoi] ? 'Déjà enregistré (' + s[quoi] + '), vide = garder' : 'https://discord.com/api/webhooks/…';
    c[quoi].onchange = () => f.querySelector('.d-' + quoi).hidden = !c[quoi].checked;
    c[quoi].onchange();
  }
  f.querySelector('.apercu').onclick = () => agir(f, 'Lecture des logs…', async etat => {
    const d = await api('/serveurs/' + s.uuid + '/apercu', {archive: c.archive.value.trim()});
    pre.textContent = [d.bilan, ...d.runs.reverse()].join('\\n\\n———\\n\\n').replaceAll('**', '');
    pre.hidden = false;
    etat.textContent = 'Aperçu seulement : rien n\\'est encore enregistré.';
  });
  const relancer = f.querySelector('.relancer');
  relancer.hidden = !s.scores && !s.statuts;
  relancer.onclick = () => agir(f, 'Demande envoyée…', async etat => {
    await api('/serveurs/' + s.uuid + '/relancer', {});
    etat.className = 'ok'; etat.textContent = 'Les scores et les statuts repartent en bas de leur salon, sans @everyone.';
  });
  f.onsubmit = ev => { ev.preventDefault(); agir(f, 'Enregistrement…', async () => {
    const liste = await api('/serveurs/' + s.uuid, {nom: c.nom.value, jeu: c.jeu.value, everyone: c.everyone.checked, archive: c.archive.value.trim(),
      alertes: c.alertes.checked ? c['url-alertes'].value : null, scores: c.scores.checked ? c['url-scores'].value : null,
      statuts: c.statuts.checked ? c['url-statuts'].value : null});
    const neuve = carte(liste.find(x => x.uuid === s.uuid)), e = neuve.querySelector('[role=status]');
    f.replaceWith(neuve);
    montrer(neuve.dataset.jeu);  // le jeu a pu changer
    e.className = 'ok'; e.textContent = 'Enregistré.';
  }); };
  return f;
}
api('/serveurs').then(l => {
  zone.replaceChildren(...l.map(carte));
  const jeu = location.hash.slice(1);
  montrer(jeu in JEUX ? jeu : 'minecraft');
}).catch(e => { vide.textContent = e.message; });

document.getElementById('deconnexion').onclick = async () => { await api('/deconnexion', {}); location.reload(); };

const acces = document.getElementById('acces');
acces.onsubmit = ev => { ev.preventDefault(); agir(acces, 'Enregistrement…', async etat => {
  await api('/mot-de-passe', {actuel: acces.elements.actuel.value, nouveau: acces.elements.nouveau.value});
  acces.reset();
  etat.className = 'ok'; etat.textContent = 'Mot de passe changé.';
}); };

const maj = document.getElementById('version'), bouton = maj.querySelector('button');
let minuteur, nouvelle = false, enCours = false;
async function version() {
  let v;
  try { v = await api('/version'); enCours = v.en_cours; }
  finally {  // la page ne répond plus pendant le redémarrage : on insiste
    clearTimeout(minuteur);
    minuteur = setTimeout(() => version().catch(() => {}), enCours ? 2000 : 60000);
  }
  const etat = maj.querySelector('[role=status]'), r = v.resultat;
  nouvelle = v.nouvelle;
  maj.querySelector('.infos').textContent = 'Version ' + v.installee + ' installée, dernière publiée : ' + (v.publiee || 'inconnue');
  bouton.textContent = nouvelle ? 'Passer à la version ' + v.publiee : 'Vérifier les mises à jour';
  bouton.classList.toggle('principal', nouvelle);
  bouton.hidden = v.en_cours;
  etat.className = v.en_cours || !r ? 'doux' : r.etat;
  etat.textContent = v.en_cours ? 'Mise à jour en cours, il faudra ensuite se reconnecter…'
    : r ? new Date(r.date * 1000).toLocaleString('fr-FR', {dateStyle:'short', timeStyle:'short'}) + ' : ' + r.texte : '';
}
maj.onsubmit = ev => { ev.preventDefault(); agir(maj, nouvelle ? 'Demande envoyée…' : 'Vérification…', async etat => {
  if (nouvelle) {
    await api('/maj', {});
    enCours = true;
    return version().catch(() => {});  // déjà en train de redémarrer
  }
  await api('/verifier', {});
  await version();
  etat.className = 'ok'; etat.textContent = nouvelle ? 'Nouvelle version disponible.' : 'Tu as déjà la dernière version.';
}); };
version().catch(e => { maj.querySelector('.infos').textContent = e.message; });
</script>
""").replace("__JEUX__", json.dumps({jeu: nom for jeu, (nom, _) in JEUX.items()}))

if __name__ == "__main__":
    if sys.argv[1:] == ["service"]:
        lancer()
    elif sys.argv[1:] == ["install"]:
        try:
            installer()
        except ValueError as err:
            sys.exit(f"Rien n'a été changé : {err}")
    elif sys.argv[1:] == ["maj"]:
        mettre_a_jour()
    elif sys.argv[1:] == ["mot-de-passe"]:
        remplacer_mot_de_passe()
    else:
        sys.exit(__doc__)
