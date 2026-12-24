#!/bin/bash
# Installe ou met à jour NotifyGame avec la dernière version publiée :
#   curl -fsSL https://raw.githubusercontent.com/socrux/NotifyGame/main/install.sh | sudo bash
set -euo pipefail

erreur() {
  echo "Erreur : $*" >&2
  exit 1
}

principal() {
  local depot=socrux/NotifyGame dossier infos version empreinte
  [ "$(id -u)" = 0 ] || erreur "à lancer en root (… | sudo bash)."
  [ -d /run/systemd/system ] || erreur "systemd est nécessaire."
  /usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null || erreur "Python 3.12 ou plus est nécessaire (/usr/bin/python3)."
  command -v podman >/dev/null || erreur "podman est nécessaire."

  dossier=$(mktemp -d)
  # shellcheck disable=SC2064 # la valeur d'aujourd'hui : $dossier n'existe plus à la sortie de la fonction
  trap "rm -r '$dossier'" EXIT
  curl -fsSL -o "$dossier/release.json" "https://api.github.com/repos/$depot/releases/latest" || erreur "aucune version publiée, ou GitHub injoignable."
  infos=$(/usr/bin/python3 -I -c '
import json, re, sys
r = json.load(open(sys.argv[1], encoding="utf-8"))
version = re.fullmatch(r"v[\d.]+", r["tag_name"])[0]
empreinte = next(a["digest"] for a in r["assets"] if a["name"] == "mc-discord.py")
print(version, re.fullmatch(r"sha256:([0-9a-f]{64})", empreinte)[1])' "$dossier/release.json" 2>/dev/null) || erreur "la dernière version publiée est incomplète."
  read -r version empreinte <<<"$infos"

  curl -fsSL -o "$dossier/mc-discord.py" "https://github.com/$depot/releases/download/$version/mc-discord.py" || erreur "téléchargement impossible."
  echo "$empreinte  $dossier/mc-discord.py" | sha256sum --check --status || erreur "le fichier téléchargé n'a pas la bonne empreinte, rien n'a été installé."
  /usr/bin/python3 -I "$dossier/mc-discord.py" install </dev/null
}

principal # appelée à la dernière ligne : un téléchargement coupé n'exécute rien
