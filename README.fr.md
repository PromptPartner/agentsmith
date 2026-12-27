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

# AgentSmith — le cadre d’agent open source pour Claude Code, Codex et d’autres

**L’IA fait le travail. Avec AgentSmith, elle travaille comme un bon employé.**

**La preuve avant de déclarer le travail terminé.**

**Votre IA dit « terminé ». Comment le savez-vous ?**

Claude Code et Codex portent mal leur nom : ils font bien plus que du code. Ils traitent des tableurs, rédigent des offres, font des recherches, préparent des campagnes et créent des logiciels. Ils sont rapides et semblent sûrs d’eux. Mais les lignes manquantes, la mauvaise source et la page cassée, c’est à vous de les trouver, souvent après l’envoi du fichier.

Avec AgentSmith, l’IA montre comment elle a travaillé. Il donne vos règles à l’agent, définit ce que « terminé » signifie pour chaque type de travail et conserve les preuves. Vous confiez des travaux plus importants et vous voyez ce qui a été vérifié avant d’y mettre votre nom.

## Pourquoi un excellent modèle ne suffit pas

Même le meilleur nouvel employé du monde ne connaît pas votre entreprise le premier jour. Un modèle plus intelligent n’y change rien. Il ne connaît pas vos règles de prix. Il ne sait pas quelle erreur vous coûte un client ni ce que vous êtes prêt à signer.

|  | L’agent d’IA seul | Avec AgentSmith |
|---|---|---|
| Vos règles | Il sait ce que vous pensez à lui dire | Écrites une fois, chargées à chaque session |
| « Terminé » | L’agent décide | Vous décidez, pour chaque type de travail |
| Preuve | Vous n’avez que sa parole | Vous voyez ce qui a été vérifié et ce qui ne l’a pas été |
| Une erreur | Elle peut revenir la semaine suivante | Elle devient une règle ou une vérification que vous approuvez |
| Actions risquées | Dépend des réglages de l’outil | Il doit s’arrêter et demander. Une protection facultative bloque les commandes Git destructrices et la lecture de fichiers secrets |

Pour une petite tâche claire, vous n’en avez peut-être pas besoin, et [notre propre test](compatibility/evaluations/head-to-head/2026-12-02-results.md) le dit. AgentSmith est fait pour le travail où une erreur vous coûte quelque chose.

## Comment ça marche

1. **Vous dites ce dont vous avez besoin,** avec des mots simples.
2. **L’IA reçoit vos règles** et sait ce que « terminé » signifie pour ce type de travail.
3. **Elle fait le travail et le vérifie.** Des lignes manquent ? La source existe ? Le logiciel fonctionne vraiment ?
4. **Vous recevez le résultat avec la preuve :** ce qui a été vérifié et ce qui ne l’a pas été.

Pour les logiciels, cela peut aller plus loin : un agent réalise, un deuxième vérifie, et une personne décide à la fin.

![AgentSmith en quatre étapes : vous dites votre besoin, l’IA reçoit vos règles, elle travaille et vérifie, vous recevez le résultat avec la preuve. Les erreurs deviennent des règles ou des vérifications qu’une personne approuve.](docs/assets/agentsmith-explainer.fr.svg)

## Trois boucles : réfléchir, travailler, apprendre

Un bon employé ne commence pas à taper tout de suite et ne s’arrête pas au premier brouillon. AgentSmith donne la même habitude à l’IA :

1. **Réfléchir.** L’IA fait des recherches avec de vraies sources et écrit un plan. Un deuxième relecteur l’examine, et vous l’approuvez.
2. **Travailler.** Elle fait le travail, le vérifie, le corrige et le vérifie encore. Après trop d’échecs, elle doit s’arrêter et vous demander.
3. **Apprendre.** Une erreur devient une règle ou une vérification. Vous l’approuvez, et la tâche suivante commence mieux.

![Trois boucles. Réfléchir : question, recherche, plan, deuxième relecture, vous approuvez. Travailler : faire, vérifier, corriger, vérifier encore. Apprendre : une erreur devient une règle ou une vérification.](docs/assets/agentsmith-loops.fr.svg)

Une petite tâche peut commencer directement par « Travailler ». Les skills de recherche et de planification sont facultatives : ajoutez-les avec `--with-skills`. En savoir plus : [Loops and earned autonomy](docs/39-loops-and-autonomy.md) (en anglais).

## L’autonomie se mérite, elle ne s’active pas

Vous ne donneriez pas toutes les clés à un nouvel employé le premier jour. C’est pareil pour une IA. D’abord vous observez, ensuite elle ne fait que des rapports, puis de petites actions sûres, et seulement après elle travaille seule dans des limites claires. En cas de surprise, elle revient à la première étape le jour même.

![Quatre étapes vers plus d’autonomie : vous observez, elle fait seulement des rapports, petites actions sûres, elle travaille seule. En cas de surprise, retour à la première étape.](docs/assets/agentsmith-autonomy.fr.svg)

C’est un guide, et vous décidez de chaque étape. Les exécutions sans surveillance existent aujourd’hui pour les logiciels, avec un budget, un bouton d’arrêt et un vérificateur séparé. Une personne intègre le résultat.

## Ce que vous pouvez confier

| Travail | Par exemple | Avant d’être « terminé » |
|---|---|---|
| Données et tableurs | Nettoyer une liste, créer un rapport mensuel | Aucune ligne perdue, totaux justes, un enregistrement suivi du début à la fin |
| Documents et offres | Propositions, rapports, manuels | Les faits correspondent aux sources, les liens marchent, le fichier final a été ouvert |
| Recherche | Marchés, concurrents, due diligence | Chaque affirmation importante a une source qui la confirme |
| Marketing | Campagnes, newsletters, pages web | Faits et public vérifiés, une personne approuve l’envoi |
| Travail de bureau | Trier, planifier, résumer | Rien d’oublié, au bon endroit, approbation si nécessaire |
| Design | Présentations, diagrammes, images | Regardé comme fichier final, conforme à la marque |
| Logiciels et informatique | Fonctions, corrections, serveurs | Les tests passent et le résultat a vraiment été exécuté |
| Revues de sécurité | Systèmes et droits d’accès | Constats reproduits, corrections testées de nouveau |

Certaines de ces vérifications sont des commandes qui s’exécutent seules. D’autres sont des étapes de relecture pour l’agent et pour vous. Les détails sont dans les [profils de travail](#profils-de-travail).

## Il apprend des erreurs, et vous gardez le contrôle

Quand quelque chose se passe mal, `agentsmith new-feedback` ouvre une fiche en cinq étapes : ce qui s’est passé, pourquoi c’était possible, la plus petite correction, où elle se trouve et comment vous savez qu’elle fonctionne. La meilleure correction est une vérification, car l’agent ne peut pas l’oublier. Ce n’est pas une IA qui se réécrit elle-même : une personne approuve chaque changement.

PromptPartner utilise sa propre version de ce cadre depuis plus de 12 mois et l’améliore chaque mois. Le dépôt public a commencé en juillet 2026.

## Avec quels agents il fonctionne

| Agent | Ce que vous avez aujourd’hui |
|---|---|
| Claude Code, Codex | Toutes les fonctions. Les résultats des tests avec les vrais programmes sont [publics](compatibility/evaluations) |
| 16 autres, comme Cursor, GitHub Copilot et Gemini CLI | Les règles à l’endroit où chaque outil les lit. Pas encore testé avec les vrais programmes |
| OpenClaw, Hermes | Expérimental : règles, skills et une protection qui bloque les actions dangereuses, dans un espace de travail. [Ce qui fonctionne aujourd’hui](docs/37-personal-assistants.md) |

## Questions fréquentes

### Claude Code et Codex ne suffisent-ils pas ?

Pour une petite tâche claire, ils suffisent souvent. Nous avons testé cinq petites tâches de programmation, et les deux modèles ont fait à peu près aussi bien sans AgentSmith. Nous l’avons [publié](compatibility/evaluations/head-to-head/2026-12-02-results.md). Mais un modèle puissant ne connaît toujours pas vos règles, et quand il dit « terminé », vous n’avez que sa parole. AgentSmith ajoute les règles, les vérifications et la preuve.

### Le prochain modèle ne rendra-t-il pas cela inutile ?

Il rendra certaines règles inutiles, et nous les supprimons. Pour Opus 5.5 et GPT-6.2, nous avons réduit les règles par défaut à environ 100 lignes, [après un test](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md). Il reste ce qu’aucun modèle ne peut savoir : votre façon de travailler, ce que « terminé » veut dire pour vous et ce qui demande votre accord.

### Claude Code n’est-il pas déjà un cadre d’agent (agent harness) ?

Si. Claude Code et Codex en sont : ils donnent à un modèle des outils, des fichiers et un espace de travail. AgentSmith est la couche au-dessus. Il ajoute vos règles, vos vérifications et la preuve, et il les garde quand vous changez d’outil ou de modèle.

### Pourquoi une IA dit-elle « terminé » quand ce n’est pas vrai ?

Un modèle de langage écrit un texte qui convient. « Tous les tests passent » est facile à écrire, même si aucun test n’a été lancé. AgentSmith ne se contente donc pas de demander à l’agent. `agentsmith verify` lance vos vérifications comme de vraies commandes et enregistre le résultat.

### Ne puis-je pas simplement écrire un CLAUDE.md ou un AGENTS.md ?

Si, et c’est un bon début. AgentSmith écrit ces fichiers pour vous et ajoute ce qu’un fichier texte ne peut pas faire : des vérifications qui s’exécutent, un reçu pour chaque résultat et une méthode fixe pour transformer une erreur en vérification.

### Je ne programme pas. Est-ce pour moi ?

Oui. Il y a des profils de travail pour les données, les documents, la recherche, le marketing, l’exploitation et le design. Pour l’installer, vous ouvrez un terminal une fois, ou vous le demandez à votre agent d’IA. C’est pour les logiciels qu’il y a aujourd’hui le plus de vérifications automatiques. Pour le reste, davantage de vérifications sont des étapes de relecture pour l’agent et pour vous.

### Les résultats sont-ils meilleurs, et est-ce plus cher ?

Nous n’avons pas prouvé de meilleurs résultats, et nous le disons. Dans notre test de programmation, Claude a réussi 29 tâches sur 30 avec les règles complètes et 27 sur 30 sans elles, un écart trop faible pour conclure. Codex a tout réussi dans les deux cas. Les règles complètes consommaient aussi plus : 54 % de coût en plus avec Claude et 75 % de tokens en plus avec Codex. Les règles légères, aujourd’hui par défaut, ont utilisé [19 % et 7 % de moins que les règles complètes](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

### Où est le piège ?

L’installation prend un peu de temps, et les règles et vérifications consomment quelques tokens de plus. AgentSmith lui-même est gratuit, sous licence MIT, et fonctionne sur votre ordinateur, sans compte. Vous payez votre outil d’IA comme avant, et il traite vos données comme avant. L’installation montre le plan avant d’écrire quoi que ce soit, et vous pouvez le [désinstaller](INSTALL.md). PromptPartner l’a créé pour son propre travail et utilise toujours sa propre version.

## Ce que contient la version actuelle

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
