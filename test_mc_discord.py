"""python3 -B test_mc_discord.py"""
import base64, gzip, http.server, importlib.util, json, os, re, tempfile, threading, time, urllib.error, urllib.request, zipfile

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

# --- faux Discord
recu, reponses = [], []


class Discord(http.server.BaseHTTPRequestHandler):
    def repondre(self):
        corps = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        code = reponses.pop(0) if reponses else 200
        salon = self.path.split("/")[1].split("?")[0]
        recu.append((self.command, salon, json.loads(corps) if corps else None))
        self.send_response(code)
        if code == 429:
            self.send_header("Retry-After", "7")
        self.end_headers()
        if code == 200:
            self.wfile.write(json.dumps({"id": str(len(recu)), "name": "test"}).encode())
    do_GET = do_POST = do_DELETE = repondre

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
etat = {"scores": {H: e}, "envois": [{"uuid": H, "type": "run", "texte": "run"}, {"uuid": H, "type": "bilan"}], "sauvegardes": [], "depuis": 0, "evenement": 0}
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
assert mcd.message_run(r2, True).startswith("@everyone 🚨") and mcd.message_run(r2, False).startswith("🚨")
os.remove(mcd.ETAT)

# --- le service complet, réglé par la page web : deux serveurs, deux Discord
for d in (f"vol/{H}/mods", f"vol/{H}/logs", f"vol/{P}/mods", "vol/.trash", f"bak/{P}", "bin"):
    os.makedirs(f"{tmp}/{d}")
open(f"{tmp}/vol/{H}/mods/hardcorereset-2.5.0.jar", "w").close()
journal = f"{tmp}/vol/{H}/logs/latest.log"
with open(journal, "w") as x:
    x.write(BOOT.format("20:00:00") + srv("20:00:10", "Alice joined the game"))


def podman(evenements):
    with open(tmp + "/bin/podman", "w") as x:
        x.write("#!/bin/sh\ncat <<'X'\n" + "\n".join(map(json.dumps, evenements)) + "\nX\n")
    os.chmod(tmp + "/bin/podman", 0o755)


podman([])
os.environ["PATH"] = tmp + "/bin:" + os.environ["PATH"]
mcd.sauver(mcd.CONFIG, {"serveurs": {}, "mot_de_passe": "secret"})
service = mcd.Service()
mcd.Page.service = service
page = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mcd.Page)
threading.Thread(target=page.serve_forever, daemon=True).start()


def appel(chemin, corps=None, mdp="secret", genre="application/json"):
    r = urllib.request.Request(f"http://127.0.0.1:{page.server_port}{chemin}", data=corps and json.dumps(corps).encode(), headers={
        "Authorization": "Basic " + base64.b64encode(f"admin:{mdp}".encode()).decode(), "Content-Type": genre})
    try:
        with urllib.request.urlopen(r) as x:
            return x.status, x.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


assert appel("/api/serveurs", mdp="faux")[0] == 401
assert appel("/")[1].startswith("<!doctype html>")
assert [(s["uuid"], s["mod"]) for s in json.loads(appel("/api/serveurs")[1])] == [(P, False), (H, True)]
assert appel(f"/api/serveurs/{H}", {"nom": "x"}, genre="text/plain")[0] == 400  # formulaire d'un autre site
assert "webhook des alertes" in appel(f"/api/serveurs/{P}", {"nom": "P", "alertes": "", "scores": None})[1]
assert "pas une adresse" in appel(f"/api/serveurs/{P}", {"nom": "P", "alertes": "http://192.168.1.1/x", "scores": None})[1]
assert "zip" in appel(f"/api/serveurs/{H}/apercu", {"archive": "/inexistant.zip"})[1]
assert "Runs terminés : **2**" in appel(f"/api/serveurs/{H}/apercu", {"archive": archive})[1] and not service.etat["scores"]

code, reponse = appel(f"/api/serveurs/{H}", {"nom": "Hardcore", "everyone": True, "alertes": None, "scores": base + "/scoresH", "archive": archive})
assert code == 200 and "scoresH" not in reponse and "…resH" in reponse, reponse  # l'adresse complète ne ressort pas
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": base + "/alertesP", "scores": None})[0] == 200
recu.clear()
service.tour()
assert [(r[1], r[2]["content"][:20]) for r in recu] == [("scoresH", "📊 **BILAN DES RUNS**"[:20]), ("alertesP", "🔔 Alertes activées p")], recu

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
textes = [(r[1], (r[2] or {}).get("content", "").split("\n")[0]) for r in recu if r[0] == "POST"]
assert textes[:2] == [("scoresH", "@everyone 🚨 **WORLD RESET — Run #3**"), ("scoresH", "📊 **BILAN DES RUNS**")], textes
assert sorted(textes[2:]) == sorted([
    ("alertesP", "🟢 **Prominence** démarre"), ("alertesP", "🔴 **Prominence** est arrêté"),
    ("alertesP", "💥 **Prominence** s'est arrêté brutalement (code 137 : arrêt forcé ou manque de mémoire)"),
    ("alertesP", "💾 Sauvegarde de **Prominence** terminée (2 Mo)"), ("alertesP", "❌ Sauvegarde de **Prominence** incomplète, à refaire")]), textes

# --- garder un webhook sans le retaper, en désactiver un, redémarrer sans rien perdre
assert appel(f"/api/serveurs/{H}", {"nom": "HC", "everyone": False, "alertes": None, "scores": ""})[0] == 200
assert appel(f"/api/serveurs/{P}", {"nom": "Prominence", "alertes": None, "scores": None})[0] == 200
relance = mcd.Service()
assert relance.cfg["serveurs"][H] == {"nom": "HC", "everyone": False, "alertes": None, "scores": base + "/scoresH"}
assert relance.cfg["serveurs"][P]["alertes"] is None and len(relance.etat["scores"][H]["runs"]) == 3
assert os.stat(mcd.CONFIG).st_mode & 0o777 == 0o600

print("Tout est OK")
