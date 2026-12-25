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

# --- handicaps reçus pendant un run, en partant d'un état écrit par la 1.1 ; ceux du run suivant n'y sont pas
h = mcd.scores_neufs()
del h["handicaps"]
runs = mcd.lire_octets(h, (
    srv("10:00:00", "Bob joined the game") + srv("10:00:01", "Handicap de Bob : Sourd") + srv("10:00:02", "<Bob> Handicap de Bob : Faux")
    + srv("10:01:00", "Handicap de Bob : Crises d'épilepsie, Myopie") + srv("10:02:00", "Handicap de Bob : Sourd")
    + reset("10:05:00", 1, "Bob drowned", "5m 0s") + srv("10:05:01", "Handicap de Bob : Muet")
    + reset("10:06:00", 2, "Bob drowned", "1m 0s") + reset("10:07:00", 3, "Bob drowned", "1m 0s")).encode())
assert [r["handicaps"] for r in runs] == [{"Bob": ["Sourd", "Crises d'épilepsie", "Myopie"]}, {"Bob": ["Muet"]}, {}], runs
assert mcd.message_run(runs[0], False)["embeds"][0]["fields"] == [
    {"name": "☠️ Bob", "value": "⏳ 5m 00s\n♿ Sourd\n♿ Crises d'épilepsie\n♿ Myopie", "inline": True}]
for run in (runs[2], {k: v for k, v in runs[1].items() if k != "handicaps"}):
    assert "♿" not in mcd.en_texte(mcd.message_run(run, False))

# --- faux Discord
recu, reponses = [], []


def verifier_limites(message):
    """Celles de Discord, qui refuse tout le message si une seule est dépassée."""
    assert len(message["content"]) <= 2000 and (message["content"] or message["embeds"])
    for c in message.get("embeds", []):
        assert 1 <= len(c["title"]) <= 256 and len(c["description"]) <= 4096 and len(c["fields"]) <= 25, c
        assert all(1 <= len(x["name"]) <= 256 and 1 <= len(x["value"]) <= 1024 for x in c["fields"]), c
        assert len(c["title"] + c["description"]) + sum(len(x["name"] + x["value"]) for x in c["fields"]) <= 6000, c


def texte(message):
    return mcd.en_texte(message) if "embeds" in message else message["content"]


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
mcd.VOLUMES, mcd.SAUVEGARDES = tmp + "/vol", tmp + "/bak"
mcd.RE_WEBHOOK = re.compile(re.escape(base) + r"/\w+")

# --- envoi : limite, bilan supprimé à la main, réseau coupé, option désactivée entre-temps
cfg = {"serveurs": {H: {"nom": "Hardcore", "alertes": base + "/alertesH", "scores": base + "/scoresH", "everyone": True}}}
etat = {"scores": {H: e}, "envois": [{"uuid": H, "type": "run", "texte": "run"}, {"uuid": H, "type": "bilan"}], "sauvegardes": [], "evenement": 0}
reponses[:] = [429]
assert mcd.envoyer(etat, cfg) == 7 and len(etat["envois"]) == 2  # gardés pour plus tard
assert mcd.envoyer(etat, cfg) == 0 and not etat["envois"] and e["bilan_id"]
assert recu[1][2]["allowed_mentions"] == {"parse": ["everyone"]} and recu[2][2]["allowed_mentions"] == {"parse": []}
etat["envois"] = [{"uuid": H, "type": "bilan"}]
reponses[:] = [404]
assert mcd.envoyer(etat, cfg) == 0 and [r[0] for r in recu[-2:]] == ["DELETE", "POST"]
etat["envois"] = [{"uuid": H, "type": "alerte", "texte": "x"}]
coupe = {"serveurs": {H: {**cfg["serveurs"][H], "alertes": "http://127.0.0.1:1/w"}}}
assert mcd.envoyer(etat, coupe) == 30 and len(etat["envois"]) == 1
assert mcd.envoyer(etat, {"serveurs": {}}) == 0 and not etat["envois"]
carte = mcd.message_run(r2, True)
assert carte["content"].startswith("@everyone 🚨") and mcd.message_run(r2, False)["content"].startswith("🚨")
assert carte["embeds"][0]["title"] == "⚔️ Bob assassiné·e par Alice" and "using [Épée]" in carte["embeds"][0]["description"]
assert [x["name"] for x in carte["embeds"][0]["fields"]] == ["⚔️ Alice", "☠️ Bob"], carte
foule = {f"Joueur_tres_long_{i}": 9999 - i for i in range(60)}  # démesuré, vide : toujours accepté par Discord
for run in ({**r2, "joueurs": foule, "handicaps": {j: ["Désorientation spatiale"] * 67 for j in foule}},
            {"num": 1, "mort": None, "duree": None, "victime": None, "tueur": None, "joueurs": {}},
            {**r1, "mort": "x" * 900, "joueurs": {"Bob": 5}, "handicaps": {"Bob": [f"Handicap {i}" for i in range(67)]}}):
    verifier_limites(mcd.message_run(run, True))
    verifier_limites(mcd.message_bilan({"temps": foule, "runs": [{**run, "victime": j} for j in foule]}))
verifier_limites(mcd.message_bilan(mcd.scores_neufs()))
os.remove(mcd.ETAT)

# --- le service complet, réglé par la page web : deux serveurs, deux Discord
for d in (f"vol/{H}/mods", f"vol/{H}/logs", f"vol/{P}/mods", "vol/.trash", f"bak/{P}", "bin"):
    os.makedirs(f"{tmp}/{d}")
open(f"{tmp}/vol/{H}/mods/hardcorereset-2.5.0.jar", "w").close()
journal = f"{tmp}/vol/{H}/logs/latest.log"
with open(journal, "w") as x:
    x.write(BOOT.format("20:00:00") + srv("20:00:10", "Alice joined the game"))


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
for chemin, corps in (("/api/serveurs", None), ("/api/version", None), ("/api/maj", {}), ("/api/mot-de-passe", {}), (f"/api/serveurs/{H}", {})):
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

assert [(s["uuid"], s["mod"]) for s in json.loads(appel("/api/serveurs")[1])] == [(P, False), (H, True)]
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
    ("scoresH", "📊 BILAN DES RUNS"), ("alertesP", "🔔 Alertes activées pour **Prominence**")], recu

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
assert textes[:2] == [("scoresH", "@everyone 🚨 **WORLD RESET — Run #3**"), ("scoresH", "📊 BILAN DES RUNS")], textes
assert sorted(textes[2:]) == sorted([
    ("alertesP", "🟢 **Prominence** démarre"), ("alertesP", "🔴 **Prominence** est arrêté"),
    ("alertesP", "💥 **Prominence** s'est arrêté brutalement (code 137 : arrêt forcé ou manque de mémoire)"),
    ("alertesP", "💾 Sauvegarde de **Prominence** terminée (2 Mo)"), ("alertesP", "❌ Sauvegarde de **Prominence** incomplète, à refaire")]), textes

# --- garder un webhook sans le retaper, en désactiver un, redémarrer sans rien perdre
assert appel(f"/api/serveurs/{H}", {"nom": "HC", "everyone": False, "alertes": None, "scores": ""})[0] == 200
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None})[0] == 200
relance = mcd.Service()
relance.verifier("nouveau-secret", "ip")
assert relance.cfg["serveurs"][H] == {"nom": "HC", "everyone": False, "alertes": None, "scores": base + "/scoresH", "statuts": None}
assert relance.cfg["serveurs"][P]["alertes"] is None and len(relance.etat["scores"][H]["runs"]) == 3
assert os.stat(mcd.CONFIG).st_mode & 0o777 == 0o600

# --- en ligne ou hors ligne : un message par salon, modifié sur place
mcd.STATUTS = {tmp + "/absent.json", tmp + "/states.json"}


def wings(**statuts):
    with open(tmp + "/states.json", "w") as x:
        json.dump({H: statuts.get("H", "running"), P: statuts["P"]}, x)


def passage(age=0):
    """Un passage du service, `age` secondes après le dernier message. Renvoie (méthode, salon, couleur, texte) par demande."""
    recu.clear()
    for m in etat["messages"].values():
        m["prochain"] -= age
    mcd.actualiser_statuts(etat, cfg)
    return [(methode, salon, corps and corps["embeds"][0]["color"], corps and texte(corps)) for methode, salon, corps in recu]


wings(P="offline")
cfg = {"serveurs": {H: {"nom": "Hardcore", "statuts": base + "/salon"}, P: {"nom": "Prominence", "statuts": base + "/salon"},
                    "ancien": {"nom": "réglé par la 1.1", "alertes": None, "scores": None}}}
etat = {"messages": {}}
[(methode, salon, couleur, vu)] = passage()
assert (methode, salon, couleur) == ("POST", "salon", mcd.ORANGE) and vu.endswith("🟢 Hardcore\n**En ligne**\n\n🔴 Prominence\n**Hors ligne**"), vu
assert passage() == []  # rien n'a changé
wings(P="starting")
[(methode, _, _, vu)] = passage()
assert methode == "PATCH" and "🟡 Prominence\n**Démarre…**" in vu
wings(P="running")
[(_, _, couleur, vu)] = passage()
assert couleur == mcd.VERT and re.search(r"🟢 Prominence\n\*\*En ligne\*\*\ndémarré <t:\d+:R>$", vu), vu
assert [x[0] for x in passage(age=601)] == ["PATCH"]  # la date « Vérifié » avance même sans changement
etat = json.loads(json.dumps(etat))
assert passage() == []
[m] = etat["messages"].values()
m["texte"] = m.pop("champs")
assert [x[0] for x in passage()] == ["PATCH"]  # le message de la 1.2 prend le nouveau style sans attendre
os.utime(tmp + "/states.json", (time.time() - 300,) * 2)
[(_, _, couleur, vu)] = passage()
assert couleur == mcd.GRIS and vu.count("⚪") == 2  # Wings arrêté : on ne prétend pas savoir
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
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None, "statuts": None})[0] == 200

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
