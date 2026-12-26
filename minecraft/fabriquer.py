#!/usr/bin/env python3
"""Fabrique notifygame-stats.jar : python3 fabriquer.py <dossier d'un serveur Fabric 26.2 déjà lancé une fois>"""
import json, pathlib, subprocess, sys, tempfile, zipfile

ICI, SERVEUR = pathlib.Path(__file__).resolve().parent, pathlib.Path(sys.argv[1]).resolve()
DESCRIPTION = {
    "schemaVersion": 1, "id": "notifygame_stats", "version": "1.0.0", "name": "NotifyGame stats",
    "description": "Enregistre les statistiques et le lieu à chaque mort, pour NotifyGame.", "environment": "server",
    "entrypoints": {"main": ["notifygame.StatsALaMort"]}, "depends": {"minecraft": "~26.2", "fabric-api": "*"}}

with tempfile.TemporaryDirectory() as sortie:
    subprocess.run(["podman", "run", "--rm", "--network", "none", "-v", f"{ICI}:/src:ro", "-v", f"{SERVEUR}:/s:ro",
                    "-v", f"{sortie}:/sortie", "docker.io/library/eclipse-temurin:25-jdk", "bash", "-c",
                    "javac -Xlint:all,-classfile,-processing -proc:none -d /sortie -cp $(find /s/versions /s/libraries "
                    "/s/mods /s/.fabric/processedMods -name '*.jar' | tr '\\n' ':') /src/StatsALaMort.java"], check=True)
    classe = pathlib.Path(sortie, "notifygame/StatsALaMort.class").read_bytes()

jar = ICI / "notifygame-stats.jar"
with zipfile.ZipFile(jar, "w", zipfile.ZIP_DEFLATED) as z:
    for nom, contenu in (("fabric.mod.json", json.dumps(DESCRIPTION, indent=1, ensure_ascii=False)), ("notifygame/StatsALaMort.class", classe)):
        z.writestr(zipfile.ZipInfo(nom), contenu, zipfile.ZIP_DEFLATED)  # date fixe : même source, même fichier
print(jar, jar.stat().st_size, "octets")
