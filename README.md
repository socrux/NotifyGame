# NotifyGame

Notifications Discord pour des serveurs de jeu gérés par [Pelican](https://pelican.dev) sous Podman, réglées serveur par serveur sur une petite page web.

- **Alertes** : démarrage, arrêt, crash, sauvegarde terminée ou ratée.
- **En ligne ou hors ligne** : un seul message par salon, modifié sur place. Les serveurs qui ont le même webhook partagent le message.
- **Scores** (serveurs Minecraft avec le mod HardcoreReset) : un seul message avec toutes les runs et le podium (temps de jeu, morts, trahisons), mis à jour à chaque mort. Il continue dans un deuxième message quand il est plein. Les anciens scores s'importent depuis un zip de sauvegarde Crafty.

Chaque serveur a ses propres webhooks, donc son propre Discord.

### En ligne ou hors ligne

L'état vient de Wings, qui l'écrit chaque minute dans `states.json` : un changement apparaît donc en une à deux minutes. Le message est réécrit toutes les 10 minutes même sans changement. Si sa date « Vérifié » a plus de 20 minutes, c'est la machine entière (ou ce service) qui ne répond plus.

### Scores

Modifier un message ne prévient personne. Avec « Mentionner @everyone », le dernier message est donc supprimé puis renvoyé à chaque run, pour que la notification parte. À chaque démarrage, les messages sont comparés à ce qu'ils devraient être et corrigés si besoin : un changement de style s'applique ainsi aux anciennes runs.

### Handicaps par run

Le message d'un run liste aussi les handicaps reçus par chaque joueur, si un mod les écrit dans le log du serveur sous cette forme :

```
[12:00:00] [Server thread/INFO]: Handicap de Joueur : Myopie, Muet
```

## Installer

Sur la machine où tourne Wings (systemd, Podman, Python 3.12 ou plus, aucune autre dépendance) :

```bash
curl -fsSL https://raw.githubusercontent.com/socrux/NotifyGame/main/install.sh | sudo bash
```

Le script télécharge la dernière version publiée, vérifie son empreinte SHA-256, demande l'adresse d'écoute de la page, puis affiche le mot de passe. Si le service ne démarre pas, tout est remis comme avant.

La page est en HTTP : ne l'ouvrir que sur un réseau privé ou un VPN, ou passer par [HTTPS](#https-facultatif). Avec l'adresse proposée, `127.0.0.1:8090`, elle n'est joignable que depuis la machine elle-même.

Les fichiers de Pelican sont cherchés dans `/srv/data/pelican`, sinon dans `/var/lib/pelican`.

## Mettre à jour

Avec le bouton en bas de la page, quand une nouvelle version est publiée. Rien ne se fait sans clic, et l'ancienne version revient toute seule si la nouvelle ne démarre pas. Relancer la commande d'installation fait la même chose. Les réglages, le mot de passe et l'historique sont gardés, y compris depuis la 1.0.

L'ancienne version reste dans `/usr/local/bin/mc-discord.ancien`. Pour y revenir plus tard (sauf à la 1.0, qui ne sait pas lire le nouveau mot de passe) :

```bash
sudo python3 /usr/local/bin/mc-discord.ancien install
```

## Mot de passe oublié

```bash
sudo mc-discord mot-de-passe
```

La commande affiche un nouveau mot de passe, à changer ensuite dans la page. Elle lève aussi le blocage de 5 minutes qui suit 5 mots de passe faux.

## Où sont les choses

| Quoi | Où |
| :--- | :--- |
| Adresse d'écoute, réglages, webhooks et mot de passe haché | `/etc/mc-discord.json` (lien vers `/var/lib/mc-discord/config.json`) |
| Historique des scores, message des statuts | `/var/lib/mc-discord/etat.json` |
| Journal du service | `journalctl -u mc-discord` |
| Journal des mises à jour | `journalctl -u mc-discord-maj` |

Pour changer l'adresse d'écoute, modifier `adresse` avec `sudo nano /etc/mc-discord.json` (pas avec `sed -i`, qui remplacerait le lien), puis `sudo systemctl restart mc-discord`.

## Sécurité

Le service qui sert la page n'est pas root et ne peut écrire que dans `/var/lib/mc-discord`. Son seul droit particulier est de lire tous les fichiers de la machine, pour les logs et les sauvegardes de Pelican. Deux petites unités à part font ce qui demande plus de droits :

- `mc-discord-evenements` lance `podman events` et écrit la liste que le service lit ;
- `mc-discord-maj` installe la dernière version publiée ici, et rien d'autre. La page peut seulement la déclencher.

L'empreinte protège d'un téléchargement abîmé ou modifié en route. Elle vient de GitHub, comme le fichier : la confiance repose donc sur ce dépôt.

## HTTPS (facultatif)

Avec [Caddy](https://caddyserver.com) sur la même machine, garder l'adresse d'écoute `127.0.0.1:8090` et mettre dans le `Caddyfile` :

```
notify.exemple.fr {
    reverse_proxy 127.0.0.1:8090
}
```

Le nom doit mener à la machine. S'il n'est pas public, ajouter `tls internal` dans le bloc et installer le certificat de Caddy sur ses appareils. Rien à régler dans NotifyGame : Caddy signale le HTTPS (`X-Forwarded-Proto`), et le cookie de connexion devient `Secure`. Le blocage après 5 mots de passe faux vaut alors pour tous les visiteurs à la fois, puisqu'ils arrivent tous par Caddy.

## Tests et publication

```bash
python3 -B test_mc_discord.py
```

GitHub les lance à chaque envoi. Pour publier une version : changer `VERSION` dans `mc-discord.py`, puis envoyer l'étiquette correspondante (`v1.4` pour `VERSION = "1.4"`). La release est créée si les tests passent.

## Licence

[MIT](LICENSE)
