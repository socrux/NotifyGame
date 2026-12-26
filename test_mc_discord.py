"""python3 -B test_mc_discord.py"""
import gzip, hashlib, http.server, importlib.util, json, os, re, subprocess, tempfile, threading, time, urllib.error, urllib.request, zipfile

spec = importlib.util.spec_from_file_location("mcd", os.path.join(os.path.dirname(os.path.abspath(__file__)), "mc-discord.py"))
mcd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcd)


def srv(h, msg):
    return f"[{h}] [Server thread/INFO]: {msg}\n"


def reset(h, n, mort, duree):
    return (srv(h, "§8§m      ") + srv(h, f"§4§lWORLD RESET §7- run #{n} is over") + srv(h, f"§c{mort}")
            + srv(h, "§7§oReturn by Death.") + srv(h, f"§eTime spent on that world: §f{duree}")
            + srv(h, "§a§lA new world has been generated. §r§aGood luck.") + srv(h, "§8§m      "))


BOOT = "[{}] [main/INFO]: Loading Minecraft 26.2 with Fabric Loader 0.19.5\n"
tmp = tempfile.mkdtemp()
logs = tmp + "/logs"
os.mkdir(logs)

# --- import : crash, trahison avec arme, ordre -2 / -10, lignes dans le désordre, minuit, faux reset dans le tchat
archive = tmp + "/s.zip"
with zipfile.ZipFile(archive, "w") as z:
    z.writestr("logs/2026-09-13-1.log.gz", gzip.compress((
        BOOT.format("10:00:00") + srv("10:00:10", "Bob joined the game") + srv("10:00:10", "Alice joined the game")
        + srv("10:10:10", "Alice left the game") + srv("10:20:10", "Bob has made the advancement [X]")).encode()))  # puis crash
    z.writestr("logs/2026-09-13-2.log.gz", gzip.compress((
        BOOT.format("15:00:00") + srv("15:00:10", "Alice joined the game") + srv("15:00:09", "désordre")
        + srv("15:01:00", "<Alice> WORLD RESET - run #99 is over")
        + reset("15:10:10", 1, "Alice was shot by Skeleton", "30m 0s")).encode()))
    z.writestr("logs/2026-09-13-10.log.gz", gzip.compress((
        srv("23:50:00", "Alice left the game") + srv("23:55:00", "Bob joined the game")
        + srv("23:55:00", "Alice joined the game")).encode()))
    z.writestr("logs/2026-09-14-1.log.gz", gzip.compress(
        reset("00:05:00", 2, "Bob was slain by Alice using [Épée]", "10m 0s").encode()))
    z.writestr("logs/2026-09-14-2.log.gz", b"pas un gzip")
    z.writestr("logs/latest.log", srv("00:06:00", "Stopping server"))
e = mcd.importer(archive, logs)
r1, r2 = e["runs"]
assert r1["joueurs"] == {"Bob": 1200, "Alice": 600 + 600}, r1  # Bob s'arrête au crash, pas de temps fantôme
assert r1["victime"] == "Alice" and r1["tueur"] is None and r1["duree"] == "30m 0s"
assert r2["joueurs"]["Bob"] == 600 and r2["victime"] == "Bob" and r2["tueur"] == "Alice", r2
assert e["temps"] == {"Bob": 60, "Alice": 60} and not e["sessions"]

# --- relire un run déjà connu ne le compte pas deux fois
assert mcd.lire_octets(e, reset("00:07:00", 2, "Bob was slain by Alice using [Épée]", "10m 0s").encode()) == []
assert len(e["runs"]) == 2

# --- suivi en direct : ligne coupée, rotation, redémarrage du service
latest = logs + "/latest.log"


def ecrire(octets, mode="ab"):
    with open(latest, mode) as x:
        x.write(octets)


bloc = reset("12:30:00", 3, "Bob fell from a high place", "5m 0s").encode()
ecrire(srv("12:00:00", "Bob joined the game").encode() + bloc[:200], "wb")
f, runs = mcd.suivre(e, latest, None)
assert runs == []
ecrire(bloc[200:])
f, runs = mcd.suivre(e, latest, f)
assert [r["num"] for r in runs] == [3] and runs[0]["joueurs"] == {"Bob": 1800}
ecrire(srv("12:40:00", "Bob left the game").encode())
os.rename(latest, logs + "/vieux.log")
ecrire((BOOT.format("13:00:00") + srv("13:00:00", "Bob joined the game")).encode(), "wb")
f, _ = mcd.suivre(e, latest, f)
assert e["temps"] == {"Bob": 600} and "Bob" in e["sessions"], (e["temps"], e["sessions"])
f.close()
e = json.loads(json.dumps(e))
ecrire(reset("13:10:00", 4, "Bob drowned", "15m 0s").encode())
f, runs = mcd.suivre(e, latest, None)
assert [r["num"] for r in runs] == [4] and runs[0]["joueurs"] == {"Bob": 1200}, runs
f.close()

# --- handicaps reçus pendant un run ; ceux du run suivant n'y sont pas
h = mcd.scores_neufs()
runs = mcd.lire_octets(h, (
    srv("10:00:00", "Bob joined the game") + srv("10:00:01", "Handicap de Bob : Sourd") + srv("10:00:02", "<Bob> Handicap de Bob : Faux")
    + srv("10:01:00", "Handicap de Bob : Crises d'épilepsie, Myopie") + srv("10:02:00", "Handicap de Bob : Sourd")
    + reset("10:05:00", 1, "Bob drowned", "5m 0s") + srv("10:05:01", "Handicap de Bob : Muet")
    + reset("10:06:00", 2, "Bob drowned", "1m 0s") + reset("10:07:00", 3, "Bob drowned", "1m 0s")).encode())
assert [r["handicaps"] for r in runs] == [{"Bob": ["Sourd", "Crises d'épilepsie", "Myopie"]}, {"Bob": ["Muet"]}, {}], runs
assert mcd.carte_run(runs[0])["fields"] == [
    {"name": "☠️ Bob", "value": "⏳ 5m 00s\n♿ Sourd, Crises d'épilepsie, Myopie", "inline": True}]
for run in (runs[2], {k: v for k, v in runs[1].items() if k != "handicaps"}):
    assert "♿" not in mcd.en_texte(mcd.carte_run(run))

# --- une annonce de reset seule, sans mort ni durée, ne vient pas de HardcoreReset : le run continue
for suite in (BOOT.format("10:30:00"), srv("10:30:00", "A new world has been generated. Good luck."), ""):
    faux = mcd.scores_neufs()
    faux["minuit"] = 0
    runs = mcd.lire_octets(faux, (
        reset("09:00:00", 17, "Bob drowned", "5m 0s") + srv("10:00:00", "Bob joined the game") + srv("10:05:00", "Bob has made the advancement [Diamonds!]")
        + srv("10:05:00", "Handicap de Bob : Muet") + srv("10:20:00", "WORLD RESET - run #97 is over") + suite
        + reset("10:40:00", 18, "Bob drowned", "40m 0s")).encode())
    assert [r["num"] for r in runs] == [r["num"] for r in faux["runs"]] == [17, 18], runs
    assert runs[1]["progres"] == {"Bob": {"Diamonds!": 300}} and runs[1]["handicaps"] == {"Bob": ["Muet"]} and runs[1]["debut"] == 9 * 3600, runs[1]
    assert runs[1]["joueurs"] == {"Bob": 1200 if "main" in suite else 2400}, runs[1]

# --- dates, étapes, lieu et cause de la mort, tirés des logs
assert [time.strftime("%d %H:%M", time.localtime(r["fin"])) for r in e["runs"][:2]] == ["13 15:10", "14 00:05"]
assert e["runs"][0]["debut"] is None and e["runs"][1]["debut"] == e["runs"][0]["fin"]
d = mcd.scores_neufs()
[run] = mcd.lire_octets(d, (
    srv("10:00:00", "Bob joined the game") + srv("10:01:00", "Bob has made the advancement [Diamonds!]") + srv("10:02:00", "Bob left the game")
    + srv("11:00:00", "Alice joined the game") + srv("11:03:00", "Alice has made the advancement [Diamonds!]")
    + srv("11:03:00", "Alice has completed the challenge [Sniper Duel]") + srv("11:04:00", "Alice has reached the goal [Free the End]")
    + srv("11:04:30", "<Alice> Bob has made the advancement [The End?]") + srv("11:05:00", "Mort de Alice : the_nether_4 -12 70 3 niveau 8")
    + reset("11:05:03", 4, "Alice was slain by Wither Skeleton using [Magic Sword]", "7m 3s")).encode())
assert run["progres"] == {"Bob": {"Diamonds!": 60}, "Alice": {"Diamonds!": 300, "Sniper Duel": 300, "Free the End": 360}}, run  # le temps sans joueur ne compte pas
vu = mcd.en_texte(mcd.carte_run({**run, "graine": "-42"}))
assert vu == """💀 Run #4 · Alice · 🗡️ Combat (wither squelette)
> Alice was slain by Wither Skeleton using [Magic Sword]
⏱️ Temps survécu : **7m 3s**
📍 Nether (-12, 70, 3), niveau 8
🌱 Graine : `-42`

🎯 Étapes
`1m 00s` 💎 Premier diamant · Bob
`6m 00s` 🐉 Dragon vaincu · Alice

☠️ Alice
⏳ 5m 03s
🏅 3 progrès

👤 Bob
⏳ 2m 00s
🏅 1 progrès""", vu
for mort, attendu in (("Bob drowned", "🌊 Noyade"), ("Bob was slain by Drowned", "🗡️ Combat"), ("Bob was killed by magic", "🧪 Magie"),
                      ("Bob was fireballed by Ghast", "🏹 Projectile"), ("Bob walked into fire while fighting Zombie", "🔥 Feu"),
                      ("Bob was squashed by a falling anvil", "🪨 Écrasement"), ("Bob was doomed to fall by Zombie", "🪂 Chute"),
                      ("Bob was killed by [Intentional Game Design]", "💥 Explosion"), ("Bob fell out of the world", "🕳️ Vide"), (None, "☠️ Mort inconnue")):
    assert mcd.cause_mort({"mort": mort, "victime": "Bob", "tueur": None})[0] == attendu, mort

# --- dates et podium : jour écrit une seule fois, et deux runs de même numéro comptent tous les deux
soir = int(time.mktime((2026, 12, 25, 21, 0, 0, 0, 0, -1)))
court = {"num": 1, "mort": "Bob drowned", "victime": "Bob", "tueur": None, "duree": "10m 0s", "joueurs": {"Bob": 7380}, "debut": soir, "fin": soir + 600}
assert "📅 25/12/2026 21:00 → 21:10" in mcd.en_texte(mcd.carte_run(court))
assert "📅 25/12/2026 21:00 → 26/12/2026 01:00" in mcd.en_texte(mcd.carte_run({**court, "fin": soir + 4 * 3600}))
assert "📅 25/12/2026 21:10" in mcd.en_texte(mcd.carte_run({**court, "debut": None}))
podium = mcd.en_texte(mcd.carte_podium({"temps": {}, "runs": [court, {**court, "duree": "20m 0s"}]})).replace("\u00a0", " ")
assert "Survie moyenne : **15m 00s**" in podium and "🥇 **Run #1** 20m 00s · 🥈 **Run #1** 10m 00s" in podium, podium
assert mcd.carte_podium({"temps": {}, "runs": []})["fields"] == []  # aucune run : pas de rubriques vides
assert "🥇 **Bob** 4h 06m\n" in podium and "☠️ Morts\n🥇 **Bob** 2\n" in podium, podium

# --- statistiques : ce qu'un run ajoute à un cumul, et serveur reparti de zéro
avant, apres = ({"minecraft:custom": {"minecraft:play_time": t, "minecraft:walk_one_cm": 100_000, "minecraft:swim_one_cm": m, "minecraft:mob_kills": k},
                 "minecraft:killed": {"minecraft:zombie": 5, "minecraft:cave_spider": k}, "minecraft:mined": {"minecraft:deepslate_diamond_ore": k, "minecraft:stone": 3}}
                for t, m, k in ((10, 0, 1), (20, 234_500, 4)))
delta = mcd.difference(apres, avant)
assert delta["killed"] == {"cave_spider": 3} and delta["mined"] == {"deepslate_diamond_ore": 3}, delta
assert mcd.lignes_chiffres(mcd.resumer(delta)) == ["🗡️ 3 mobs (araignée venimeuse ×3)", "⛏️ 3 blocs · 3 💎", "🥾 2,3 km"]
assert mcd.difference(avant, apres)["mined"] == {"deepslate_diamond_ore": 1, "stone": 3} and mcd.lignes_chiffres(mcd.resumer({})) == []
assert mcd.lignes_chiffres(mcd.resumer({"custom": {"mob_kills": 9, "damage_taken": 95, "damage_dealt": 3, "fish_caught": 2},
                                        "killed": {"zombie": 2, "creeper": 7}})) == ["🗡️ 9 mobs (creeper ×7)", "💔 5 cœurs en moins", "🎣 2 poissons"]

# --- faux Discord
recu, reponses = [], []


def verifier_limites(message):
    """Celles de Discord, qui refuse tout le message si une seule est dépassée."""
    cartes = message.get("embeds", [])
    assert len(message["content"]) <= 2000 and (message["content"] or cartes) and len(cartes) <= 10
    joueurs, cartes = [c for c in cartes if "author" in c], [c for c in cartes if "author" not in c]
    assert sum(len(c["title"] + c["description"]) + sum(len(x["name"] + x["value"]) for x in c["fields"]) for c in cartes) \
        + sum(len(c["author"]["name"]) for c in joueurs) <= 6000
    assert all(re.fullmatch(r"https://[\w./%-]+", c["author"]["icon_url"], re.ASCII) for c in joueurs)
    for c in cartes:
        assert 1 <= len(c["title"]) <= 256 and len(c["description"]) <= 4096 and len(c["fields"]) <= 25, c
        assert all(1 <= len(x["name"]) <= 256 and 1 <= len(x["value"]) <= 1024 for x in c["fields"]), c


def texte(message):
    return "\n".join(filter(None, [message["content"], *(
        "☺ " + c["author"]["name"] if "author" in c else mcd.en_texte(c) for c in message.get("embeds", []))]))


class Discord(http.server.BaseHTTPRequestHandler):
    def repondre(self):
        corps = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        code = reponses.pop(0) if reponses else 200
        salon = self.path.split("/")[1].split("?")[0]
        recu.append((self.command, salon, json.loads(corps) if corps else None))
        if corps:
            try:
                verifier_limites(recu[-1][2])
            except AssertionError as err:
                print("Message que Discord refuserait :", err)
                code = 400
        self.send_response(code)
        if code == 429:
            self.send_header("Retry-After", "7")
        self.end_headers()
        if code == 200:
            self.wfile.write(json.dumps({"id": str(len(recu)), "name": "test"}).encode())
    do_GET = do_POST = do_PATCH = do_DELETE = repondre

    def log_message(self, *a):
        pass


serveur = http.server.HTTPServer(("127.0.0.1", 0), Discord)
threading.Thread(target=serveur.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{serveur.server_port}"
H, P = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", "11111111-2222-3333-4444-555555555555"
mcd.ETAT, mcd.CONFIG = tmp + "/etat/etat.json", tmp + "/cfg.json"
mcd.VOLUMES, mcd.SAUVEGARDES, mcd.RELEVES = tmp + "/vol", tmp + "/bak", tmp + "/releves"
mcd.RE_WEBHOOK = re.compile(re.escape(base) + r"/\w+")

# --- alertes : limite de Discord, réseau coupé, option désactivée entre-temps
cfg = {"serveurs": {H: {"nom": "Hardcore", "alertes": base + "/alertesH", "scores": None, "everyone": True}}}
etat = {"scores": {}, "envois": [{"uuid": H, "type": "alerte", "texte": x} for x in "ab"], "sauvegardes": [], "evenement": 0}
reponses[:] = [429]
assert mcd.envoyer(etat, cfg) == 7 and len(etat["envois"]) == 2  # gardées pour plus tard
reponses[:] = [404]
assert mcd.envoyer(etat, cfg) == 0 and not etat["envois"] and len(recu) == 3  # refusée pour de bon : on passe à la suivante
etat["envois"] = [{"uuid": H, "type": "alerte", "texte": "x"}]
coupe = {"serveurs": {H: {**cfg["serveurs"][H], "alertes": "http://127.0.0.1:1/w"}}}
assert mcd.envoyer(etat, coupe) == 30 and len(etat["envois"]) == 1
assert mcd.envoyer(etat, {"serveurs": {}}) == 0 and not etat["envois"]

# --- scores : un seul message, plusieurs quand il déborde, et seulement ce qui change
c = mcd.carte_run(r2)
assert c["title"] == "⚔️ Run #2 · Bob assassiné·e par Alice" and "using [Épée]" in c["description"] and c["color"] == mcd.VIOLET
assert [x["name"] for x in c["fields"]] == ["⚔️ Alice", "☠️ Bob"], c


def salon(annonce=False):
    """Met le salon à jour. Renvoie (méthode, nombre de cartes, @everyone ?) par demande reçue par Discord."""
    recu.clear()
    s["annonce"] = annonce
    mcd.synchroniser(base + "/salon", s, mcd.pages_scores(s))
    assert not s["annonce"] and len(s["messages"]) == len(mcd.pages_scores(s))
    return [(methode, corps and len(corps["embeds"]), bool(corps) and corps["allowed_mentions"]["parse"] == ["everyone"])
            for methode, _, corps in recu]


def mourir(fois=1):
    for _ in range(fois):
        s["runs"].append({**r1, "num": len(s["runs"]) + 1})


s = mcd.scores_neufs()
assert salon() == [("POST", 1, False)] and salon() == []  # le podium seul, puis rien à changer
mourir()
assert salon() == [("PATCH", 2, False)] and recu[0][2]["content"] == "🚨 **WORLD RESET — Run #1**"
mourir()
assert salon(annonce=True) == [("DELETE", None, False), ("POST", 3, True)]
assert recu[1][2]["content"] == "@everyone 🚨 **WORLD RESET — Run #2**"
assert [x["title"][:8] for x in recu[1][2]["embeds"]] == ["💀 Run #1", "💀 Run #2", "🏆 PODIUM"]
assert salon() == [] and len(s["messages"]) == 1
mourir(7)
assert salon() == [("PATCH", 10, False)]
mourir()
assert salon(annonce=True) == [("PATCH", 10, False), ("POST", 1, True)]  # plein : le podium passe dans un deuxième message
mourir()
assert salon() == [("PATCH", 2, False)]  # le premier message ne bouge plus
mourir(20)
assert salon() == [("PATCH", 10, False), ("POST", 10, False), ("POST", 2, False)]
s = json.loads(json.dumps(s))
mourir()
reponses[:] = [404]
assert salon() == [("PATCH", 3, False), ("POST", 3, False)]  # supprimé à la main : remis
s["messages"][1][1] = "ancien style"
reponses[:] = [404]
assert [x[0] for x in salon()] == ["PATCH", "DELETE", "DELETE", "POST", "POST", "POST"]  # l'ordre des runs est gardé
del s["runs"][5:]
assert [x[0] for x in salon()] == ["DELETE"] * 3 + ["PATCH"]
mourir(20)
s["messages"], s["annonce"], reponses[:] = [], True, [200, 429]
try:
    mcd.synchroniser(base + "/salon", s, mcd.pages_scores(s))
    raise AssertionError("429 attendu")
except urllib.error.HTTPError as err:
    assert mcd.attente(err) == 7 and len(s["messages"]) == 1 and s["annonce"]
assert salon(annonce=True) == [("POST", 10, False), ("POST", 6, True)]  # reprend au deuxième, sans doublon

foule = {f"Joueur_tres_long_{i}": 9999 - i for i in range(60)}  # démesuré ou vide : toujours accepté par Discord
plein = mcd.resumer({"custom": dict.fromkeys(("mob_kills", "walk_one_cm", "damage_taken", "damage_dealt", "sleep_in_bed", "traded_with_villager",
                                             "fish_caught", "animals_bred"), 10**9), "killed": {"wither_skeleton": 10**9}, "mined": {"diamond_ore": 10**9}})
charge = {**r1, "mort": "x" * 900, "lieu": ["the_nether_1", -10**7, -64, 10**7, 10**4], "graine": "-" + "9" * 19, "debut": 1, "retard": 299}
for run in ({**charge, "joueurs": foule, "progres": {j: dict.fromkeys(mcd.ETAPES, 99999) for j in foule}, "chiffres": dict.fromkeys(foule, plein)},
            {**charge, "joueurs": {"Bob": 5}, "progres": {"Bob": dict.fromkeys(mcd.ETAPES, 99999)}, "chiffres": {"Bob": plein}},
            {**r2, "joueurs": foule, "handicaps": {j: ["Désorientation spatiale"] * 67 for j in foule}},
            {"num": 1, "mort": None, "duree": None, "victime": None, "tueur": None, "joueurs": {}},
            {**r1, "mort": "x" * 900, "joueurs": {"Bob": 5}, "handicaps": {"Bob": [f"Handicap {i}" for i in range(67)]}}):
    pages = mcd.pages_scores({**mcd.scores_neufs(), "temps": foule, "debut": 1, "handicaps": run.get("handicaps", {}), "progres": run.get("progres", {}),
                             "runs": [{**run, "victime": j} for j in foule]})
    assert sum(len(p["embeds"]) for p in pages) == 62
    for page in pages:
        verifier_limites({**page, "content": "@everyone " + page["content"]})
os.remove(mcd.ETAT)

# --- le service complet, réglé par la page web : deux serveurs, deux Discord
for d in (f"vol/{H}/mods", f"vol/{H}/logs", f"vol/{P}/mods", "vol/.trash", f"bak/{P}", "bin"):
    os.makedirs(f"{tmp}/{d}")
for fichier in ("mods/hardcorereset-2.5.0.jar", "server.properties"):
    open(f"{tmp}/vol/{H}/{fichier}", "w").close()
journal = f"{tmp}/vol/{H}/logs/latest.log"
with open(journal, "w") as x:
    x.write(BOOT.format("20:00:00") + srv("20:00:10", "Alice joined the game") + srv("20:10:10", "Alice has made the advancement [Diamonds!]"))


def podman(evenements):
    with open(mcd.EVENEMENTS, "w") as x:
        x.writelines(json.dumps(ev) + "\n" for ev in evenements)


mcd.EVENEMENTS, mcd.DEMANDE, mcd.RESULTAT = tmp + "/evenements", tmp + "/demande", tmp + "/resultat.json"
podman([])
mcd.sauver(mcd.CONFIG, {"serveurs": {}, "mot_de_passe": "secret", "adresse": "127.0.0.1:8090"})
service = mcd.Service()
assert "secret" not in open(mcd.CONFIG).read()  # le mot de passe en clair de la 1.0 est converti au démarrage
mcd.Page.service = service
page = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mcd.Page)
threading.Thread(target=page.serve_forever, daemon=True).start()
jeton = ""


def requete(chemin, corps=None, genre="application/json", **entetes):
    """Renvoie (code, corps, cookie posé)."""
    r = urllib.request.Request(f"http://127.0.0.1:{page.server_port}{chemin}", data=None if corps is None else json.dumps(corps).encode(),
                               headers={"Cookie": f"autre=1; mc-discord={jeton}", "Content-Type": genre, **entetes})
    try:
        with urllib.request.urlopen(r) as x:
            return x.status, x.read().decode(), x.headers["Set-Cookie"]
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode(), err.headers["Set-Cookie"]


def appel(*a, **k):
    return requete(*a, **k)[:2]


def connexion(mdp):
    """Renvoie le jeton de session, ou l'erreur."""
    code, corps, cookie = requete("/api/connexion", {"mot_de_passe": mdp})
    return re.match("mc-discord=([^;]+)", cookie)[1] if code == 200 else corps


# --- connexion : rien sans session, cookie protégé, blocage après cinq échecs même avec le bon mot de passe
for chemin, corps in (("/api/serveurs", None), ("/api/version", None), ("/api/verifier", {}), ("/api/maj", {}), ("/api/mot-de-passe", {}), (f"/api/serveurs/{H}", {}), (f"/api/serveurs/{H}/relancer", {})):
    assert appel(chemin, corps)[0] == 401, chemin
assert not os.path.exists(mcd.DEMANDE)
assert "Se connecter" in appel("/")[1] and "webhook" not in appel("/")[1].lower()
assert requete("/api/connexion", {"mot_de_passe": "secret"}, genre="text/plain")[0] == 400  # formulaire d'un autre site
assert requete("/api/connexion", ["secret"])[0] == 400 and requete("/api/connexion", {})[0] == 400
cookie = requete("/api/connexion", {"mot_de_passe": "secret"})[2]
assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Secure" not in cookie
assert "; Secure" in requete("/api/connexion", {"mot_de_passe": "secret"}, **{"X-Forwarded-Proto": "https"})[2]
for _ in range(5):
    assert "incorrect" in connexion("faux")
assert "Trop d'essais" in connexion("secret")
service.echecs = {ip: (n, 0) for ip, (n, _) in service.echecs.items()}  # cinq minutes plus tard
jeton = connexion("secret")
assert appel("/api/serveurs")[0] == 200 and "Se déconnecter" in appel("/")[1]
service.sessions[jeton] = time.time() - 1
assert appel("/api/serveurs")[0] == 401  # session expirée
autre, jeton = connexion("secret"), connexion("secret")
assert "8 caractères" in appel("/api/mot-de-passe", {"actuel": "secret", "nouveau": "court"})[1]
assert "incorrect" in appel("/api/mot-de-passe", {"actuel": "faux", "nouveau": "nouveau-secret"})[1]
assert appel("/api/mot-de-passe", {"actuel": "secret", "nouveau": "nouveau-secret"})[0] == 200
assert list(service.sessions) == [jeton] and "incorrect" in connexion("secret")  # les autres navigateurs sont déconnectés
assert "Max-Age=0" in requete("/api/deconnexion", {})[2] and appel("/api/serveurs")[0] == 401
jeton = connexion("nouveau-secret")

# --- le jeu de chaque serveur : deviné, sinon demandé ; seul Minecraft a des scores
assert [(s["uuid"], s["mod"], s["jeu"]) for s in json.loads(appel("/api/serveurs")[1])] == [(P, False, None), (H, True, "minecraft")]
assert all(f'"{jeu}": "{nom}"' in appel("/")[1] for jeu, (nom, _) in mcd.JEUX.items()) and "__JEUX__" not in appel("/")[1]
for jeu in (None, "tetris", ["minecraft"]):
    assert "choisir le jeu" in appel(f"/api/serveurs/{P}", {"nom": "P", "jeu": jeu, "alertes": None, "scores": None})[1]
assert appel(f"/api/serveurs/{P}", {"nom": "P", "jeu": "valheim", "alertes": None, "scores": base + "/scoresP"})[0] == 200
assert service.cfg["serveurs"][P]["scores"] is None and P not in service.etat["scores"]
for fichier, jeu in (("CoreKeeperServer", "core-keeper"), ("valheim_server.x86_64", "valheim"), ("FactoryServer.sh", "satisfactory"), ("eula.txt", "minecraft")):
    open(f"{tmp}/vol/{P}/{fichier}", "w").close()
    assert mcd.deviner_jeu(P) == jeu
    if jeu != "minecraft":
        os.remove(f"{tmp}/vol/{P}/{fichier}")
service.cfg["serveurs"].clear()

assert appel(f"/api/serveurs/{H}", {"nom": "x"}, genre="text/plain")[0] == 400  # formulaire d'un autre site
assert "webhook des alertes" in appel(f"/api/serveurs/{P}", {"nom": "P", "alertes": "", "scores": None})[1]
assert "pas une adresse" in appel(f"/api/serveurs/{P}", {"nom": "P", "alertes": "http://192.168.1.1/x", "scores": None})[1]
assert "zip" in appel(f"/api/serveurs/{H}/apercu", {"archive": "/inexistant.zip"})[1]
assert "Runs terminés : **2**\\n" in appel(f"/api/serveurs/{H}/apercu", {"archive": archive})[1] and not service.etat["scores"]

code, reponse = appel(f"/api/serveurs/{H}", {"nom": "Hardcore", "everyone": True, "alertes": None, "scores": base + "/scoresH", "archive": archive})
assert code == 200 and "scoresH" not in reponse and "…resH" in reponse, reponse  # l'adresse complète ne ressort pas
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": base + "/alertesP", "scores": None})[0] == 200
recu.clear()
service.tour()
assert [(r[1], texte(r[2]).split("\n")[0]) for r in recu] == [
    ("alertesP", "🔔 Alertes activées pour **Prominence**"), ("scoresH", "🚨 **WORLD RESET — Run #2**")], recu
assert [x["title"][:8] for x in recu[1][2]["embeds"]] == ["💀 Run #1", "⚔️ Run #", "🟢 Run #3", "🏆 PODIUM"]  # sans @everyone : rien de neuf

# --- run en cours : handicaps, étapes et joueurs visibles sans attendre la mort, et message modifié seulement si la carte change
def en_direct(*lignes):
    with open(journal, "a") as x:
        x.writelines(srv("20:20:00", ligne) for ligne in lignes)
    recu.clear()
    service.tour()
    assert all(corps["allowed_mentions"]["parse"] == [] for _, _, corps in recu)
    return [(methode, next(mcd.en_texte(c) for c in corps["embeds"] if "en cours" in c["title"])) for methode, salon, corps in recu if salon == "scoresH"]


[(methode, vu)] = en_direct("Handicap de Alice : Myopie", "Handicap de Alice : Surdité, Myopie")
assert methode == "PATCH" and vu.startswith("🟢 Run #3 en cours\n") and "💎 Premier diamant · Alice\n\n👤 Alice\n♿ Myopie, Surdité\n🏅 1 progrès\n" in vu, vu
assert en_direct("<Alice> coucou", "Handicap de Alice : Myopie") == []
assert "👤 Zoé\n♿ Muet" in en_direct("Zoé joined the game", "Handicap de Zoé : Muet")[0][1]
en_direct("Zoé left the game")
assert mcd.carte_en_cours(mcd.scores_neufs()) is None  # personne n'a encore joué

with open(journal, "a") as x:
    x.write(reset("20:30:10", 3, "Alice was blown up by Creeper", "30m 0s"))
t = time.time_ns()
podman([{"Name": P, "Status": "start", "timeNano": t + 1}, {"Name": P, "Status": "died", "ContainerExitCode": 0, "timeNano": t + 2},
        {"Name": P, "Status": "died", "ContainerExitCode": 137, "timeNano": t + 3}, {"Name": P + "_installer", "Status": "start", "timeNano": t + 4},
        {"Name": H, "Status": "start", "timeNano": t + 5}, {"Name": "pelican_panel_1", "Status": "died", "timeNano": t + 6}])
for nom_fichier, contenu, age in (("a", gzip.compress(os.urandom(2_000_000)), 90), ("b", gzip.compress(b"x" * 9999)[:20], 90), ("c", b"", 0)):
    chemin = f"{tmp}/bak/{P}/{nom_fichier}.tar.gz"
    with open(chemin, "wb") as x:
        x.write(contenu)
    os.utime(chemin, (time.time() - age,) * 2)
recu.clear()
service.prochaine_alerte = 0
service.tour()
service.prochaine_alerte = 0
service.tour()  # rien ne sort deux fois
textes = [(r[1], texte(r[2]).split("\n")[0]) for r in recu if r[0] == "POST"]
assert textes.pop() == ("scoresH", "@everyone 🚨 **WORLD RESET — Run #3**") and [r[0] for r in recu if r[1] == "scoresH"] == ["DELETE", "POST"], recu
assert sorted(textes) == sorted([
    ("alertesP", "🟢 **Prominence** démarre"), ("alertesP", "🔴 **Prominence** est arrêté"),
    ("alertesP", "💥 **Prominence** s'est arrêté brutalement (code 137 : arrêt forcé ou manque de mémoire)"),
    ("alertesP", "💾 Sauvegarde de **Prominence** terminée (2 Mo)"), ("alertesP", "❌ Sauvegarde de **Prominence** incomplète, à refaire")]), textes

# --- garder un webhook sans le retaper, en désactiver un, redémarrer sans rien perdre
assert appel(f"/api/serveurs/{H}", {"nom": "HC", "everyone": False, "alertes": None, "scores": ""})[0] == 200
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None})[0] == 200
relance = mcd.Service()
relance.verifier("nouveau-secret", "ip")
assert relance.cfg["serveurs"][H] == {"nom": "HC", "jeu": "minecraft", "everyone": False, "alertes": None, "scores": base + "/scoresH", "statuts": None}
assert relance.cfg["serveurs"][P]["alertes"] is None and len(relance.etat["scores"][H]["runs"]) == 3
assert os.stat(mcd.CONFIG).st_mode & 0o777 == 0o600

# --- état écrit par la 1.3 : l'ancien bilan devient le message unique, sans prévenir personne
etat_1_3 = json.load(open(mcd.ETAT))
for vieux in etat_1_3["scores"].values():
    for cle in ("messages", "annonce", "lecture", "progres", "lieux", "actif", "debut", "minuit"):
        del vieux[cle]
    for run in vieux["runs"]:
        del run["progres"], run["debut"], run["fin"], run["lieu"]
    vieux["bilan_id"] = "77"
etat_1_3["envois"] = [{"uuid": H, "type": "run", "texte": {"content": "x"}}, {"uuid": H, "type": "bilan"}]
mcd.sauver(mcd.ETAT, etat_1_3)
relance = mcd.Service()
recu.clear()
relance.tour()
[(methode, salon_scores, corps)] = [x for x in recu if x[1] == "scoresH"]
assert methode == "PATCH" and corps["allowed_mentions"]["parse"] == [] and len(corps["embeds"]) == 5 and not relance.etat["envois"]
recu.clear()
relance = mcd.Service()
relance.tour()
assert not [x for x in recu if x[1] == "scoresH"] and len(relance.etat["scores"][H]["runs"]) == 3  # redémarrer ne renvoie rien

# --- les logs encore là ont été relus : l'ancien run #3 y gagne ses étapes et sa date, sans rien perdre
sans, _, relu = relance.etat["scores"][H]["runs"]
assert "progres" not in sans and relu["progres"] == {"Alice": {"Diamonds!": 600}} and relu["joueurs"] == {"Bob": 60, "Alice": 1860, "Zoé": 0}, relu
assert time.strftime("%H:%M", time.localtime(relu["fin"])) == "20:30" and relance.etat["scores"][H]["lecture"] == mcd.LECTURE

# --- statistiques et graine : seulement pour un run suivi du début à la fin
ALICE = "aaaaaaaa-0000-3000-8000-000000000001"
os.makedirs(f"{tmp}/vol/{H}/monde/players/stats")
with open(f"{tmp}/vol/{H}/usercache.json", "w") as x:
    json.dump([{"name": "Alice", "uuid": ALICE, "expiresOn": ""}], x)


def monde(num, blocs, age=0):
    """Ce que Minecraft et HardcoreReset ont sur le disque pendant le run `num`."""
    with open(f"{tmp}/vol/{H}/monde/hardcorereset_state.txt", "w") as x:
        x.write(f"{num}:-{num}{num}{num}:0")
    chemin = f"{tmp}/vol/{H}/monde/players/stats/{ALICE}.json"
    with open(chemin, "w") as x:
        json.dump({"stats": {"minecraft:custom": {"minecraft:play_time": blocs}, "minecraft:mined": {"minecraft:stone": blocs}}}, x)
    os.utime(chemin, (time.time() - age,) * 2)


def mourir_en_vrai(num, blocs, age=0):
    """Renvoie la carte du run dans le salon."""
    monde(num + 1, blocs, age)
    with open(journal, "a") as x:
        x.write(reset(f"21:{num}0:00", num, "Alice drowned", f"{num}m 0s"))
    recu.clear()
    relance.tour()
    return next(texte({"content": "", "embeds": [c]}) for _, _, corps in recu if corps for c in corps["embeds"] if f"Run #{num} " in c["title"])


monde(4, 100)
relance = mcd.Service()
relance.tour()
vu = mourir_en_vrai(4, 150)
assert "Graine : `-444`" in vu and "⛏️" not in vu, vu  # suivi en cours de route : pas de chiffres plutôt que des faux
vu = mourir_en_vrai(5, 1400)
assert "Graine : `-555`" in vu and "⛏️ 1\u202f250 blocs" in vu and "arrêtés" not in vu, vu
assert "Chiffres arrêtés 3m 20s avant la fin" in mourir_en_vrai(6, 1500, age=200)
relance = mcd.Service()
vu = mourir_en_vrai(7, 1600)  # fini pendant que le service était arrêté
assert "Graine : `-777`" in vu and "⛏️" not in vu, vu
assert "⛏️" not in mourir_en_vrai(8, 1700) and "⛏️ 100 blocs" in mourir_en_vrai(9, 1800)
assert "⛏️ Blocs minés\n🥇 **Alice** 1\u202f450" in texte(recu[-1][2]).replace("\u00a0", " ")

# --- en ligne ou hors ligne : un message par salon, modifié sur place
mcd.STATUTS = {tmp + "/absent.json", tmp + "/states.json"}


def wings(**statuts):
    with open(tmp + "/states.json", "w") as x:
        json.dump({H: statuts.get("H", "running"), P: statuts["P"]}, x)


def passage(age=0):
    """Un passage du service, `age` secondes après le dernier message. Renvoie (méthode, salon, couleurs, texte) par demande."""
    recu.clear()
    for m in etat["messages"].values():
        m["prochain"] -= age
    mcd.actualiser_statuts(etat, cfg, lambda uuid, statut: en_jeu.get(uuid) if statut == "running" else None)
    return [(methode, salon, corps and [c["color"] for c in corps["embeds"]], corps and texte(corps)) for methode, salon, corps in recu]


en_jeu = {}
wings(P="offline")
cfg = {"serveurs": {H: {"nom": "Hardcore", "statuts": base + "/salon"}, P: {"nom": "Prominence", "statuts": base + "/salon"},
                    "ancien": {"nom": "réglé par la 1.1", "alertes": None, "scores": None}}}
etat = {"messages": {}}
[(methode, salon, couleurs, vu)] = passage()
assert (methode, salon, couleurs) == ("POST", "salon", [mcd.VERT, mcd.ROUGE]) and vu.endswith("🟢 Hardcore\n**En ligne**\n🔴 Prominence\n**Hors ligne**"), vu
assert passage() == []  # rien n'a changé
wings(P="starting")
[(methode, _, _, vu)] = passage()
assert methode == "PATCH" and "🟡 Prominence\n**Démarre…**" in vu
wings(P="running")
[(_, _, couleurs, vu)] = passage()
assert couleurs == [mcd.VERT] * 2 and re.search(r"🟢 Prominence\n\*\*En ligne\*\*, démarré <t:\d+:R>$", vu), vu
en_jeu = {H: ["Alice", "Bob"], P: []}
[(methode, _, couleurs, vu)] = passage()
assert methode == "PATCH" and couleurs == [mcd.VERT] * 4 and "👥 2 joueurs en jeu\n☺ Alice\n☺ Bob\n🟢 Prominence" in vu and vu.endswith("👥 Personne en jeu"), vu
assert passage() == []
en_jeu = {H: [f"Joueur_{i}" for i in range(100)], P: ["Zoé"]}  # Discord : 10 cartes ; les autres sont dans le texte
[(_, _, couleurs, vu)] = passage()
assert len(couleurs) == 10 and vu.count("☺") == 8 and "👥 100 joueurs en jeu, dont `Joueur_8`, " in vu and vu.endswith("👥 1 joueur en jeu : `Zoé`"), vu
en_jeu = {P: ["Zoé"]}
assert passage()[0][3].endswith("👥 1 joueur en jeu\n☺ Zoé")
en_jeu = {}
passage()
assert [x[0] for x in passage(age=601)] == ["PATCH"]  # la date « Vérifié » avance même sans changement
etat = json.loads(json.dumps(etat))
assert passage() == []
[m] = etat["messages"].values()
m["texte"] = m.pop("champs")
assert [x[0] for x in passage()] == ["PATCH"]  # le message de la 1.2 prend le nouveau style sans attendre
os.utime(tmp + "/states.json", (time.time() - 300,) * 2)
[(_, _, couleurs, vu)] = passage()
assert couleurs == [mcd.GRIS] * 2 and vu.count("⚪") == 2  # Wings arrêté : on ne prétend pas savoir
wings(P="running")
reponses[:] = [404]
assert [x[0] for x in passage()] == ["PATCH", "POST"]  # message supprimé à la main
wings(P="offline")
reponses[:] = [429]
assert len(passage()) == 1 and passage() == [] and [x[0] for x in passage(age=61)] == ["PATCH"]
cfg["serveurs"][P]["statuts"] = base + "/autre"
assert sorted(x[:2] for x in passage()) == [("PATCH", "salon"), ("POST", "autre")]
cfg["serveurs"][P]["statuts"] = None
reponses[:] = [500]
assert [passage(), passage(), passage()] == [[("DELETE", "autre", None, None)]] * 2 + [[]]
assert "…alon" in appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None, "statuts": base + "/salon"})[1]
recu.clear()
service.prochaine_alerte = 0
service.tour()
assert [x[:2] for x in recu if x[1] == "salon"] == [("POST", "salon")] and json.load(open(mcd.ETAT))["messages"]

# --- « Relancer les messages » : supprimés puis renvoyés en bas du salon, sans @everyone, et repris après une erreur
def relancer(uuid, *codes):
    recu.clear()
    assert appel(f"/api/serveurs/{uuid}/relancer", {})[0] == 200
    reponses[:] = codes
    service.tour()
    vu = [x[:2] for x in recu]
    assert not any("@everyone" in (x[2] or {}).get("content", "") for x in recu)
    return vu


assert relancer(P) == [("DELETE", "salon"), ("POST", "salon")]
assert relancer(P, 200, 500) == [("DELETE", "salon"), ("POST", "salon")]  # supprimé, mais pas renvoyé…
recu.clear()
service.etat["messages"][base + "/salon"]["prochain"] = service.prochaine_alerte = 0
service.tour()
assert [x[:2] for x in recu] == [("POST", "salon")]  # … le tour suivant finit le travail
scores = service.etat["scores"][H]
garde, service.cfg = service.cfg, {**service.cfg, "serveurs": {**service.cfg["serveurs"], H: {**service.cfg["serveurs"][H], "scores": base + "/scoresH"}}}
scores["messages"] = [["vieux1", "x"], ["vieux2", "x"]]
service.prochains_scores = 0
assert relancer(H) == [("DELETE", "scoresH")] * 2 + [("POST", "scoresH")] * len(scores["messages"]) and scores["messages"] and not scores["relance"]
assert relancer(H, 500)[0] == ("DELETE", "scoresH") and scores["relance"] and H in service.a_publier
service.prochains_scores = 0
service.tour()
assert not scores["relance"] and H not in service.a_publier
service.cfg = {**garde, "serveurs": {**garde["serveurs"], H: {**garde["serveurs"][H], "scores": None, "statuts": None}}}
assert "ni scores ni statuts" in appel(f"/api/serveurs/{H}/relancer", {})[1]
service.cfg = garde

# --- logs ajoutés à la main après l'activation des scores : retrouvés avec « Relancer », sans perdre ni doubler les runs connus
V = "88888888-2222-4333-8444-555555555555"
os.makedirs(f"{tmp}/vol/{V}/logs")
with open(f"{tmp}/vol/{V}/logs/latest.log", "w") as x:
    x.write(srv("20:00:00", "Bob joined the game") + reset("20:30:00", 0, "Bob drowned", "30m 0s"))
assert appel(f"/api/serveurs/{V}", {"nom": "V", "jeu": "minecraft", "alertes": None, "scores": base + "/scoresV", "statuts": None})[0] == 200
service.tour()
suivi = service.etat["scores"][V]
suivi["runs"][0]["graine"] = "42"
suivi["runs"].insert(0, {**suivi["runs"][0], "num": 77, "mort": "sans log"})
with gzip.open(f"{tmp}/vol/{V}/logs/2026-01-02-1.log.gz", "wt") as x:
    x.write(srv("10:00:00", "Bob joined the game") + reset("10:10:00", 0, "Bob drowned", "10m 0s") + reset("10:20:00", 1, "Bob burned to death", "10m 0s"))
relancer(V)
assert [(r["num"], r["duree"], r.get("graine")) for r in suivi["runs"]] == [(77, "30m 0s", "42"), (0, "10m 0s", None), (1, "10m 0s", None), (0, "30m 0s", "42")], suivi["runs"]
assert "Runs terminés : **4**" in texte(recu[-1][2]) and suivi["lecture"] == mcd.LECTURE
relancer(V)
assert len(suivi["runs"]) == 4
suivi["runs"].append({**suivi["runs"][0], "num": 97, "mort": None, "duree": None})  # écrit par la 1.7 et avant
with open(f"{tmp}/vol/{V}/logs/latest.log") as avant, gzip.open(f"{tmp}/vol/{V}/logs/2026-01-03-1.log.gz", "wt") as x:
    x.write(avant.read())
with gzip.open(f"{tmp}/vol/{V}/logs/2026-01-04-1.log.gz", "wt") as x:
    x.write(BOOT.format("09:59:00") + srv("10:00:00", "Zoé joined the game") + srv("10:00:01", "Handicap de Zoé : Muet") + srv("10:20:00", "Zoé left the game"))
with open(f"{tmp}/vol/{V}/logs/latest.log", "w") as x:
    x.write(BOOT.format("19:59:00") + srv("20:00:00", "Bob joined the game"))
relancer(V)
assert [r["num"] for r in suivi["runs"]] == [77, 0, 1, 0], suivi["runs"]
assert "👤 Zoé" in texte(recu[-1][2]) and suivi["temps"] == {"Bob": 0, "Zoé": 1200} and suivi["handicaps"] == {"Zoé": ["Muet"]} and list(suivi["sessions"]) == ["Bob"], suivi
with open(f"{tmp}/vol/{V}/logs/latest.log", "a") as x:
    x.write(srv("20:10:00", "Bob left the game"))
service.tour()
assert suivi["temps"] == {"Bob": 600, "Zoé": 1200}, suivi["temps"]  # aucune ligne lue deux fois ni perdue
assert appel(f"/api/serveurs/{V}", {"nom": "V", "alertes": None, "scores": None, "statuts": None})[0] == 200
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None, "statuts": None})[0] == 200

dix = {**service.cfg, "serveurs": {str(i): {**mcd.NON_REGLE, "statuts": base + "/plein"} for i in range(10)}}
service.cfg, garde = dix, service.cfg
assert "10 serveurs au plus" in appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None, "statuts": base + "/plein"})[1]
service.cfg = garde

# --- joueurs connectés : lus dans les logs, même sans les scores
S = "99999999-2222-4333-8444-555555555555"
service.cfg["serveurs"][S] = {**mcd.NON_REGLE, "jeu": "minecraft"}
os.makedirs(f"{tmp}/vol/{S}/logs")
direct = f"{tmp}/vol/{S}/logs/latest.log"
assert service.presents(S, "running") is None  # aucun log : on ne prétend pas que c'est vide
service.presents(S, "offline")
with gzip.open(f"{tmp}/vol/{S}/logs/2026-01-01-1.log.gz", "wt") as x:
    x.write(srv("23:00:00", "Alice joined the game") + srv("23:10:00", "chloé_2 joined the game"))
with open(direct, "w") as x:
    x.write(srv("00:01:00", "Bob joined the game") + srv("00:02:00", "<Bob> Zed joined the game"))
assert service.presents(S, "running") == ["Alice", "Bob", "chloé_2"]
with open(direct, "a") as x:
    x.write(srv("00:03:00", "Alice left the game"))
assert service.presents(S, "running") == ["Bob", "chloé_2"]
ouvert = service.presences[S][1]
assert service.presents(S, "offline") is None and ouvert.closed and S not in service.presences
with open(direct, "w") as x:  # relancé après un crash : personne n'a « left the game »
    x.write("[00:05:00] [main/INFO]: Loading Minecraft\n" + srv("00:06:00", "Bob joined the game"))
assert service.presents(S, "running") == ["Bob"]
service.cfg["serveurs"][S]["jeu"] = "valheim"
assert service.presents(S, "running") is None
del service.cfg["serveurs"][S]

# --- faux GitHub et faux systemctl
github = {}


class GitHub(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path in github else 404)
        self.end_headers()
        self.wfile.write(github.get(self.path, b""))

    def log_message(self, *a):
        pass


faux = http.server.ThreadingHTTPServer(("127.0.0.1", 0), GitHub)
threading.Thread(target=faux.serve_forever, daemon=True).start()
mcd.RELEASES, mcd.FICHIER = (f"http://127.0.0.1:{faux.server_port}{x}" for x in ("/release", "/v{}"))


def publier(version, programme, empreinte=None):
    github["/v" + version] = programme.encode()
    github["/release"] = json.dumps({"tag_name": "v" + version, "assets": [
        {"name": "mc-discord.py", "digest": "sha256:" + (empreinte or hashlib.sha256(programme.encode()).hexdigest())}]}).encode()


def commande(nom, contenu):
    with open(f"{tmp}/bin/{nom}", "w") as x:
        x.write("#!/bin/bash\n" + contenu)
    os.chmod(f"{tmp}/bin/{nom}", 0o755)


os.environ["PATH"] = tmp + "/bin:" + os.environ["PATH"]
commande("systemctl", f"""echo "$*" >> {tmp}/systemctl
[ ! -e {tmp}/panne ] || [ "$*" != "--quiet restart mc-discord.service" ]""")

# --- mise à jour : la page dépose seulement une demande, l'unité à part n'installe que la release vérifiée
temoin = tmp + "/temoin"
nouveau = f"import sys; open({temoin!r}, 'w').write(sys.argv[1])"
publier("99.0", nouveau)
v = json.loads(appel("/api/version")[1])
assert (v["installee"], v["publiee"], v["nouvelle"], v["en_cours"], v["resultat"]) == (mcd.VERSION, "99.0", True, False, None), v
assert appel("/api/maj", {"version": "1.0", "adresse": "http://ailleurs"})[0] == 200
assert os.path.getsize(mcd.DEMANDE) == 0 and json.loads(appel("/api/version")[1])["en_cours"]


def resultat_maj():
    mcd.mettre_a_jour()
    v = json.loads(appel("/api/version")[1])
    assert not v["en_cours"] and not os.path.exists(mcd.DEMANDE)
    return v["resultat"]["etat"], v["resultat"]["texte"]


assert resultat_maj() == ("ok", "Version 99.0 installée.") and open(temoin).read() == "install"
os.remove(temoin)
publier("99.0", nouveau, "0" * 64)
assert "empreinte" in resultat_maj()[1]
publier("1.0", nouveau)
assert "déjà la dernière" in resultat_maj()[1]  # jamais de retour à une version plus vieille
publier("../../ailleurs", nouveau)
assert resultat_maj()[0] == "erreur" and not os.path.exists(temoin)
publier("99.1", "import sys; sys.exit('Échec, version précédente remise en place : boum')")
assert resultat_maj() == ("erreur", "Mise à jour impossible : version précédente remise en place : boum")
mcd.sauver(mcd.RESULTAT, {"etat": "en cours", "texte": "", "date": time.time() - 3600})
assert not json.loads(appel("/api/version")[1])["en_cours"]  # une mise à jour coupée ne bloque pas le bouton
publier("99.2", nouveau)
assert json.loads(appel("/api/version")[1])["publiee"] == "99.0"  # GitHub n'est pas redemandé à chaque lecture de la page…
assert appel("/api/verifier", {})[0] == 200 and json.loads(appel("/api/version")[1])["publiee"] == "99.2"  # …sauf avec le bouton
publier("../../ailleurs", nouveau)
assert "Vérification impossible" in appel("/api/verifier", {})[1] and json.loads(appel("/api/version")[1])["publiee"] == "99.2"


# --- reprise d'une 1.0 : même adresse, même mot de passe, webhooks et historique intacts, sans question
def machine(nom):
    global vm
    vm = f"{tmp}/{nom}"
    mcd.PROGRAMME, mcd.UNITES, mcd.LIEN_CONFIG = vm + "/bin/mc-discord", vm + "/systemd/", vm + "/etc/mc-discord.json"
    mcd.CONFIG, mcd.ETAT = vm + "/var/config.json", vm + "/var/etat.json"
    os.makedirs(vm + "/etc")


def fichiers():
    return {os.path.relpath(os.path.join(d, x), vm): open(os.path.join(d, x), "rb").read() for d, _, noms in os.walk(vm) for x in noms}


def installer():
    """Renvoie None si tout va bien, sinon le message d'erreur."""
    open(tmp + "/systemctl", "w").close()
    try:
        mcd.installer()
    except SystemExit as err:
        return str(err)


machine("vm")
ADRESSE = f"127.0.0.1:{page.server_port}"
P_1_0 = f'NON_REGLE = 1\nADRESSE = ("127.0.0.1", {page.server_port})  # adresse du tunnel\n'.encode()
C_1_0 = {"serveurs": {H: {"nom": "HC", "alertes": base + "/a", "scores": base + "/s", "everyone": True}}, "mot_de_passe": "ancien-clair"}
E_1_0 = {"scores": relance.etat["scores"], "envois": [], "sauvegardes": ["x"], "depuis": 5, "evenement": 7}
mcd.ecrire(mcd.PROGRAMME, P_1_0, 0o644)
mcd.ecrire(mcd.UNITES + "mc-discord.service", b"unite 1.0", 0o644)
mcd.sauver(mcd.LIEN_CONFIG, C_1_0)
mcd.sauver(mcd.ETAT, E_1_0)
saisies = []
mcd.demander_adresse = lambda: saisies.pop()  # plante si la question est posée sans être attendue
os.geteuid, vrai = lambda: 0, os.geteuid

avant = fichiers()
open(tmp + "/panne", "w").close()
assert "version précédente remise en place" in installer()
apres = fichiers()
assert apres.pop("bin/mc-discord.ancien") == P_1_0 and apres == avant and not os.path.islink(mcd.LIEN_CONFIG)
assert open(tmp + "/systemctl").read().endswith("daemon-reload\nrestart mc-discord.service\n")
os.remove(tmp + "/panne")

assert installer() is None
assert json.load(open(mcd.LIEN_CONFIG)) == {**C_1_0, "adresse": ADRESSE} and os.path.islink(mcd.LIEN_CONFIG)
assert json.load(open(mcd.ETAT)) == E_1_0 and set(os.listdir(mcd.UNITES)) == set(mcd.CONTENU_UNITES)
assert open(mcd.PROGRAMME, "rb").read() == open(mcd.__file__, "rb").read() and os.access(mcd.PROGRAMME, os.X_OK)
repris = mcd.Service()
repris.verifier("ancien-clair", "ip")
assert "ancien-clair" not in open(mcd.LIEN_CONFIG).read() and repris.cfg["serveurs"] == C_1_0["serveurs"] and repris.etat == E_1_0

# --- réinstaller par-dessus une 1.1 ne change aucun réglage ; mot de passe oublié
avant = fichiers()
assert installer() is None and fichiers() == avant
mcd.remplacer_mot_de_passe()
relance = mcd.Service()
assert relance.cfg["serveurs"] == C_1_0["serveurs"] and relance.cfg["mot_de_passe"] != repris.cfg["mot_de_passe"]

# --- nouvelle installation : l'adresse est demandée ; un échec ne laisse rien
machine("vm2")
saisies[:] = [ADRESSE] * 2
open(tmp + "/panne", "w").close()
assert "rien n’a été installé" in installer() and fichiers() == {}
os.remove(tmp + "/panne")
assert installer() is None and json.load(open(mcd.CONFIG))["adresse"] == ADRESSE and not saisies
os.geteuid = vrai
assert mcd.lire_adresse("10.8.0.1:8090") == ("10.8.0.1", 8090)
for texte in ("", "8090", "10.8.0.1", "10.8.0.1:80", "10.8.0.1:99999", "10.8.0.500:8090", "exemple.fr:8090", None):
    try:
        mcd.lire_adresse(texte)
    except ValueError:
        continue
    raise AssertionError(texte)

# --- install.sh avec un faux téléchargement : seul un fichier à la bonne empreinte est lancé
commande("id", "echo 0")
commande("podman", "")
commande("curl", f"""[ "$1 $2" = "-fsSL -o" ] || exit 1
case $4 in */releases/latest) cp {tmp}/release "$3" ;; */download/v99.2/mc-discord.py) cp {tmp}/fichier "$3" ;; *) exit 1 ;; esac""")
os.mkdir(tmp + "/provisoire")


def install_sh(empreinte=None):
    publier("99.2", nouveau, empreinte)
    for nom_fichier, chemin in (("release", "/release"), ("fichier", "/v99.2")):
        with open(f"{tmp}/{nom_fichier}", "wb") as x:
            x.write(github[chemin])
    with open(os.path.join(os.path.dirname(mcd.__file__), "install.sh")) as script:  # lu sur l'entrée standard, comme en vrai
        r = subprocess.run(["bash"], stdin=script, capture_output=True, text=True, env={**os.environ, "TMPDIR": tmp + "/provisoire"})
    assert os.listdir(tmp + "/provisoire") == []  # rien ne reste du téléchargement
    return r


r = install_sh("0" * 64)
assert r.returncode == 1 and "empreinte" in r.stderr and not os.path.exists(temoin), r
r = install_sh()
assert r.returncode == 0 and open(temoin).read() == "install", r

print("Tout est OK")
