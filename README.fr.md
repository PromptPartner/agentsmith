<div align="center">
  <img src="site/assets/promptpartner-mark-amber.svg" width="72" height="72" alt="PromptPartner mark">
  <p>
    <a href="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml"><img alt="Verification" src="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml/badge.svg?branch=master"></a>
    <a href="https://github.com/PromptPartner/agentsmith/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/PromptPartner/agentsmith"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-14213D.svg"></a>
  </p>
  <p>
    <a href="README.md">English</a> · <a href="README.de.md">Deutsch</a> · <a href="README.es.md">Español</a> · <strong>Français</strong> · <a href="README.zh-CN.md">简体中文</a>
  </p>
</div>

# AgentSmith — le cadre open source pour les agents d’IA

**La preuve avant de déclarer le travail terminé.**

Pour tout travail confié à un agent d’IA : code, données, documents, recherche, design, marketing,
opérations et sécurité. Un profil de travail définit ce que « terminé » signifie pour chaque type.

> **État : décembre 2026.** Optimisé pour **Claude Opus 5.6** dans Claude Code et **GPT-6.3** dans Codex.
> Les règles **lean** par défaut ne contiennent que ce qu’un modèle de pointe ne peut pas savoir ou ne
> doit pas décider seul ; les vérifications de votre projet s’occupent du reste.
> [Ce qui a changé et pourquoi](docs/33-rule-tiers.md).
>
> **Pourquoi :** les modèles de pointe actuels travaillent déjà comme le demandaient la plupart des
> règles de processus. Lors d’un test défini à l’avance, avec Claude Opus 5.5 et GPT-6.2, sur cinq petites tâches de programmation, les
> règles légères n’ont pas fait moins bien que les règles complètes (Claude 29/30 contre 30/30, Codex
> 30/30 contre 30/30) et ont coûté 19 % et 7 % de moins. Les modèles plus anciens ou plus petits
> gardent les règles complètes avec `--tier guided`. [Résultats](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

Votre agent peut faire le travail. AgentSmith lui fait prouver le résultat. Il exécute les
vérifications de votre projet, enregistre une preuve pour chaque résultat et, lors des exécutions sans
surveillance, place un vérificateur distinct entre « l’agent dit que c’est terminé » et « terminé ».
Il mesure aussi, avec et sans vos règles, ce que ces règles changent réellement.

- **Des règles légères pour les modèles de pointe.** Environ 100 lignes : qui vous êtes, quand s’arrêter et demander, les secrets, les commandes Git destructrices, l’identité et ce que « terminé » signifie pour votre type de travail. Les règles de processus que les modèles actuels suivent déjà ont disparu.
- **Des vérifications, pas des rappels.** `agentsmith verify` exécute les vérifications de `.harness/verify.conf` et écrit une preuve ; un hook pre-commit facultatif bloque les commits qui ressemblent à des secrets.
- **Mesuré, pas supposé.** L’évaluation comparative exécute les mêmes tâches avec des règles légères, guidées ou sans règles, et les juge selon une règle fixée à l’avance. Pour l’instant, ce sont des tâches de programmation. Nous publions nos résultats, y compris « non démontré ».
- **Une usine logicielle supervisée.** Elle mène d’une spécification approuvée à une modification vérifiée : un agent la réalise, vos vérifications s’exécutent et un vérificateur distinct examine les preuves. Les exécutions ont un bac à sable, des budgets et un plafond de tentatives, sans accès au réseau, et une personne fusionne. Cette partie fonctionne avec Claude Code et Codex et demande une installation depuis les sources ; l’application autonome ne peut pas encore l’exécuter.
- **Des vérifications pour les données et les fichiers bureautiques.** `agentsmith check` trouve les lignes manquantes, les totaux faux et les clés cassées dans les fichiers de données, les erreurs dans les classeurs Excel, et les restes comme les commentaires ou le texte provisoire dans les fichiers Word et PowerPoint. Cette fonction est expérimentale.
- **OpenClaw et Hermes, expérimental.** AgentSmith installe ses règles, ses skills et la protection des appels d’outils dans un espace de travail de l’assistant. Il n’y exécute pas encore de travail vérifié. [Ce qui fonctionne aujourd’hui](docs/37-personal-assistants.md).
- **Un niveau guidé pour les autres modèles.** `--tier guided` ajoute les règles de processus complètes pour les modèles plus petits ou locaux qui en ont besoin, mesure à l’appui.

**Découvrez la différence sur une tâche.** [Exécutez la démo dans un environnement jetable](docs/02-your-first-hour.md) :
reproduisez un échec, apportez une correction au périmètre limité et examinez les preuves. Ou
[examinez le dossier de preuves existant](docs/demos/first-verified-loop/README.md), qui comprend
le test en échec, la vérification, la sortie du parcours réel, le reçu et la transmission avec reprise.

Lorsque vos vérifications sont fiables, explorez les [exécutions finies maker/checker](docs/21-autonomous-runs.md)
avec un périmètre approuvé et des limites explicites.

![AgentSmith : Claude Code ou Codex travaille avec les règles du projet et des vérifications configurées. Comprendre et délimiter la tâche, vérifier et conserver les preuves, transmettre les décisions et valider les améliorations. Une démo montre le parcours du test en échec jusqu’à la reprise.](docs/assets/agentsmith-explainer.fr.svg)

## Configurer AgentSmith

Choisissez l’une des deux méthodes. Toutes deux utilisent la même configuration guidée et produisent les mêmes fichiers de projet.

### 1. Configuration manuelle

1. Téléchargez l’application autonome pour macOS, Windows ou Linux depuis la [dernière version](https://github.com/PromptPartner/agentsmith/releases/latest). Les exécutables macOS et Windows ne sont actuellement pas signés ; votre système d’exploitation peut donc vous demander une confirmation avant de les lancer.
2. Ouvrez un terminal et exécutez `agentsmith`.
3. Répondez aux questions guidées. AgentSmith affiche le plan exact avant d’écrire quoi que ce soit.

L’assistant peut configurer un projet existant ou créer un dossier vide et initialiser Git pour un nouveau projet. L’application autonome inclut son environnement d’exécution ; Python n’est pas nécessaire.

### 2. Demander à votre agent

Collez ce texte dans Claude Code, Codex ou un autre agent pris en charge :

```text
Install AgentSmith for this project. Follow the official agent guide at
https://github.com/PromptPartner/agentsmith/blob/master/AGENT-INSTALL.md
Inspect the project first, explain your profile recommendation in plain language,
show me the exact installation plan, and ask once before applying it.
```

L’agent inspecte le dépôt sans exécuter le code du projet, recommande un profil à partir d’éléments concrets, présente les fichiers gérés, installe AgentSmith et lance le diagnostic.

> La compilation d’AgentSmith à partir du code source est réservée aux contributeurs et à l’automatisation avancée. Consultez la [documentation de référence de l’installation](INSTALL.md).

## Nouveau projet ou projet existant ?

| Point de départ | Ce que fait AgentSmith | Ce qu’il ne fait pas |
|---|---|---|
| Projet existant | Il inspecte les fichiers, recommande un profil, préserve le contenu qui ne lui appartient pas et ajoute les règles gérées ainsi que la structure de vérification. | Il n’exécute pas le projet pendant l’inspection et ne remplace pas sa configuration existante. |
| Nouveau projet | Il crée ou valide un dossier vide, initialise Git et ajoute AgentSmith. | Il ne choisit ni ne génère de framework d’application. Votre agent peut construire l’application après la configuration. |

La configuration au niveau du projet est proposée par défaut, car les règles suivent le dépôt et peuvent être examinées par les autres contributeurs. Un socle commun à tous les projets d’un utilisateur est disponible dans les **Options avancées**. Une configuration en couches associe ce socle global à un petit profil propre au projet. Consultez les [configurations par projet, globales et en couches](INSTALL.md#where-the-rules-live).

## Profils de travail

Un profil indique à l’agent ce que signifie « terminé » pour le travail en cours. L’assistant recommande un profil et montre les fichiers sur lesquels repose son choix. Vous pouvez l’accepter ou afficher la liste complète.

| Profil | À utiliser pour | Preuve principale |
|---|---|---|
| `software-dev` | Fonctionnalités, corrections, refactorisations, applications, bibliothèques et interfaces produit | Compilation, contrôles, tests, contrôle de sécurité, exécution réelle |
| `devops-setup` | Programmes d’installation, CI, conteneurs, configuration et déploiements | Simulation, idempotence, retour arrière, parcours de déploiement réel |
| `marketing-outreach` | Campagnes, e-mails, newsletters, textes de pages de destination et travail dans le CRM | Relecture du public et des faits, liens, rendu, autorisation d’envoi |
| `document-creation` | Rapports, propositions, spécifications, manuels et wikis | Exactitude des sources, structure, liens, contrôle du fichier rendu |
| `data-crunching` | Nettoyage de données, analyse, SQL, indicateurs et ETL | Reproductibilité, totaux, cas limites, inspection du résultat |
| `general-admin` | Triage, planification, organisation, synthèses et opérations courantes | Exhaustivité, fidélité du résultat, destination et autorisations |
| `deep-research` | Diligence raisonnable, études de marché et recherches avec sources | Qualité des sources, couverture des affirmations, citations, contrôle de la synthèse |
| `creative-design` | Diagrammes, présentations, ressources de marque, images et vidéo | Brief, contrôle visuel et des exports, accessibilité, cohérence de marque |
| `security-audit` | Modèles de menaces, revues de sécurité, tests d’intrusion et audits IAM | Reproduction, preuve de gravité, correction, nouveau test |

`autonomous-loops` est un modificateur avancé pour le travail planifié ou sans supervision. Associez-le au profil de travail principal ; ne l’utilisez pas seul. Le [guide des profils](docs/07-how-to-pick-a-profile.md) explique les cas proches, le changement de profil et leur combinaison.

## Éléments installés

- `AGENTS.md` est l’accord de projet de référence, au niveau léger sauf si vous choisissez `--tier guided`. Claude Code reçoit également un fichier `CLAUDE.md` généré qui l’importe, pour qu’il n’y ait qu’un seul ensemble de règles.
- `.harness/verify.conf` définit les vérifications réelles de ce projet.
- `.agentsmith/state.json` ne consigne que les paramètres appartenant à AgentSmith, afin que les mises à jour et la désinstallation préservent le reste du contenu.
- Des compétences, des serveurs MCP et des hooks facultatifs sont disponibles dans l’étape avancée, repliée par défaut.

Le mode d’autorisation prudent est sélectionné par défaut. AgentSmith ne considère jamais qu’un service externe connecté constitue une autorisation d’y écrire.

## Voir les preuves

La [Première boucle vérifiée](docs/demos/first-verified-loop/README.md) consigne un test en échec avant la correction, une vérification réussie après celle-ci, l’exécution d’une commande réelle, un reçu et une transmission permettant de reprendre le travail. Le [registre de compatibilité](config/agents.json) distingue la prise en charge des instructions du comportement natif testé.

## Documentation et communauté

- [Documentation de référence de l’installation](INSTALL.md)
- [Plan de la documentation](docs/README.md)
- [Comment la vérification devient une preuve](docs/03-verify-means-evidence.md)
- [Compatibilité avec les agents](docs/22-compatibility-contract.md)
- [Contribution](CONTRIBUTING.md) et [assistance](SUPPORT.md)
- [Politique de sécurité](SECURITY.md) et [code de conduite](CODE_OF_CONDUCT.md)

Sous licence MIT. Créé par [PromptPartner](https://promptpartner.ai/).
