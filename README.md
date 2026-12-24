# NotifyGame

Notifications Discord pour des serveurs de jeu gérés par [Pelican](https://pelican.dev) sous Podman, réglées serveur par serveur sur une petite page web.

- **Alertes** : démarrage, arrêt, crash, sauvegarde terminée ou ratée.
- **Scores** (serveurs Minecraft avec le mod HardcoreReset) : un message par run, puis un bilan unique avec les temps de jeu, les morts et les trahisons. Les anciens scores s'importent depuis un zip de sauvegarde Crafty.

Chaque serveur a ses propres webhooks, donc son propre Discord.

## Installer ou mettre à jour

Sur la machine où tourne Wings (Python 3.12 ou plus, aucune dépendance) :

```bash
sudo python3 mc-discord.py install
```

La commande affiche l'adresse de la page et son mot de passe. L'adresse d'écoute (`ADRESSE`) et les dossiers de Pelican se changent en haut du fichier. La page est en HTTP : ne l'ouvrir que sur un réseau privé ou un VPN.

| Quoi | Où |
| :--- | :--- |
| Réglages, webhooks et mot de passe | `/etc/mc-discord.json` |
| Historique des scores | `/var/lib/mc-discord/etat.json` |
| Journal | `journalctl -u mc-discord` |

## Tests

```bash
python3 -B test_mc_discord.py
```
