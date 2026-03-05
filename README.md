# ScrapAlarm - Système de Surveillance Web

Système sophistiqué de surveillance web par scraping avec alertes configurables.

## Fonctionnalités

- **Surveillance configurable** : YAML pour ajouter/supprimer facilement des surveillances
- **Multiples stratégies de scraping** : CSS selectors, regex, mots-clés, nouveaux éléments
- **Notifications multi-canal** : Desktop, Email, Webhook, Telegram, Discord (via Apprise)
- **Planification flexible** : Intervalles personnalisables par surveillance
- **Historique & logs** : Suivi complet des détections et erreurs
- **CLI intuitive** : Gestion complète via ligne de commande
- **Anti-détection** : User-Agent rotation, délais configurables
- **Résilience** : Retry automatique, gestion d'erreurs robuste

## Installation

```bash
pip install -e ".[dev]"
```

## Utilisation rapide

```bash
# Lancer toutes les surveillances
scrapalarm run

# Lister les surveillances actives
scrapalarm list

# Ajouter une surveillance
scrapalarm add

# Tester une surveillance spécifique
scrapalarm test <nom>

# Vérifier une seule fois (sans boucle)
scrapalarm check <nom>

# Voir l'historique
scrapalarm history

# Activer/désactiver une surveillance
scrapalarm toggle <nom>
```

## Configuration

Éditez `config/watchers.yaml` pour configurer vos surveillances.

Voir `config/watchers.yaml` pour un exemple complet.
