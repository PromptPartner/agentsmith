<div align="center">
  <img src="site/assets/promptpartner-mark-amber.svg" width="72" height="72" alt="PromptPartner mark">
  <p>
    <a href="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml"><img alt="Verification" src="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml/badge.svg?branch=master"></a>
    <a href="https://github.com/PromptPartner/agentsmith/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/PromptPartner/agentsmith"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-14213D.svg"></a>
  </p>
  <p>
    <a href="README.md">English</a> · <strong>Deutsch</strong> · <a href="README.es.md">Español</a> · <a href="README.fr.md">Français</a> · <a href="README.zh-CN.md">简体中文</a>
  </p>
</div>

# AgentSmith — der Open-Source Agent Harness für Claude Code, Codex und mehr

**Die KI macht die Arbeit. Mit AgentSmith arbeitet sie wie ein guter Mitarbeiter.**

**Erst der Beleg, dann „fertig“.**

**Deine KI sagt „fertig“. Woher weißt du, dass es stimmt?**

Claude Code und Codex haben die falschen Namen: Sie können viel mehr als Code. Sie bearbeiten Tabellen, schreiben Angebote, recherchieren, bereiten Kampagnen vor und bauen Software. Sie sind schnell und klingen sicher. Aber die fehlenden Zeilen, die falsche Quelle und die kaputte Seite musst du selbst finden, oft erst, wenn die Datei schon verschickt ist.

Mit AgentSmith zeigt die KI, wie sie gearbeitet hat. Es gibt dem Agenten deine Regeln, legt für jede Art von Arbeit fest, was „fertig“ heißt, und bewahrt die Belege auf. Du gibst größere Arbeiten ab und siehst, was geprüft wurde, bevor dein Name darauf steht.

## Warum ein starkes Modell allein nicht reicht

Auch der beste neue Mitarbeiter der Welt kennt deine Firma am ersten Tag nicht. Ein klügeres Modell ändert daran nichts. Es kennt deine Preisregeln nicht. Es weiß nicht, welcher Fehler dich einen Kunden kostet und was du unterschreiben würdest.

|  | Der KI-Agent allein | Mit AgentSmith |
|---|---|---|
| Deine Regeln | Er weiß, was du ihm gerade sagst | Einmal aufgeschrieben, in jeder Sitzung geladen |
| „Fertig“ | Der Agent entscheidet | Du entscheidest, für jede Art von Arbeit |
| Beleg | Du hast nur sein Wort | Du siehst, was geprüft wurde und was nicht |
| Ein Fehler | Er kann nächste Woche wiederkommen | Er wird zu einer neuen Regel oder Prüfung, die du freigibst |
| Riskante Aktionen | Hängt von den Einstellungen des Programms ab | Er muss anhalten und fragen. Ein optionaler Schutz blockiert zerstörende Git-Befehle und das Lesen geheimer Dateien |

Für eine kleine, klare Aufgabe brauchst du das vielleicht nicht, und [unser eigener Test](compatibility/evaluations/head-to-head/2026-12-02-results.md) sagt das auch. AgentSmith ist für Arbeit, bei der ein Fehler dich etwas kostet.

## So funktioniert es

1. **Du sagst, was du brauchst,** in normalen Worten.
2. **Die KI bekommt deine Regeln** und erfährt, was „fertig“ bei dieser Art von Arbeit heißt.
3. **Sie macht die Arbeit und prüft sie.** Fehlen Zeilen? Gibt es die Quelle wirklich? Läuft die Software tatsächlich?
4. **Du bekommst das Ergebnis mit dem Beleg:** was geprüft wurde und was nicht.

Bei Software geht es auf Wunsch weiter: Ein Agent baut, ein zweiter prüft, und am Ende entscheidet ein Mensch.

![AgentSmith in vier Schritten: Du sagst, was du brauchst, die KI bekommt deine Regeln, sie arbeitet und prüft, du bekommst das Ergebnis mit Beleg. Aus Fehlern werden neue Regeln oder Prüfungen, die ein Mensch freigibt.](docs/assets/agentsmith-explainer.de.svg)

## Drei Kreisläufe: denken, arbeiten, lernen

Ein guter Mitarbeiter tippt nicht sofort los und hört nicht beim ersten Entwurf auf. AgentSmith gibt der KI dieselbe Gewohnheit:

1. **Denken.** Die KI recherchiert mit echten Quellen und schreibt einen Plan. Ein zweiter Prüfer sieht ihn an, und du gibst ihn frei.
2. **Arbeiten.** Sie macht die Arbeit, prüft, korrigiert und prüft noch einmal. Nach zu vielen Fehlversuchen muss sie anhalten und dich fragen.
3. **Lernen.** Ein Fehler wird zu einer neuen Regel oder Prüfung. Du gibst sie frei, und die nächste Aufgabe beginnt besser.

![Drei Kreisläufe. Denken: Frage, Recherche, Plan, zweite Prüfung, deine Freigabe. Arbeiten: machen, prüfen, korrigieren, noch einmal prüfen. Lernen: Ein Fehler wird zu einer neuen Regel oder Prüfung.](docs/assets/agentsmith-loops.de.svg)

Eine kleine Aufgabe kann direkt bei „Arbeiten“ beginnen. Die Skills für Recherche und Planung sind optional: Du ergänzt sie mit `--with-skills`. Mehr dazu: [Loops and earned autonomy](docs/39-loops-and-autonomy.md) (Englisch).

## Selbstständigkeit muss sich die KI verdienen

Einem neuen Mitarbeiter gibst du am ersten Tag nicht alle Schlüssel. Für eine KI gilt dasselbe. Zuerst schaust du zu, dann berichtet sie nur, dann macht sie kleine und sichere Schritte, und erst danach arbeitet sie allein in klaren Grenzen. Nach einer Überraschung geht es am selben Tag zurück zu Schritt eins.

![Vier Stufen zu mehr Selbstständigkeit: Du schaust zu, sie berichtet nur, kleine sichere Schritte, sie arbeitet allein. Nach einer Überraschung geht es zurück zu Stufe eins.](docs/assets/agentsmith-autonomy.de.svg)

Das ist ein Leitfaden, und du entscheidest über jeden Schritt. Läufe ohne Aufsicht gibt es heute für Software, mit Budget, Stoppschalter und einem getrennten Prüfer. Ein Mensch übernimmt das Ergebnis.

## Was du übergeben kannst

| Arbeit | Zum Beispiel | Bevor sie „fertig“ ist |
|---|---|---|
| Daten und Tabellen | Liste bereinigen, Monatsbericht erstellen | Keine Zeile verloren, Summen stimmen, ein Datensatz von Anfang bis Ende verfolgt |
| Dokumente und Angebote | Angebote, Berichte, Handbücher | Fakten passen zu den Quellen, Links funktionieren, die fertige Datei wurde geöffnet |
| Recherche | Märkte, Wettbewerb, Due Diligence | Jede wichtige Aussage hat eine Quelle, die sie stützt |
| Marketing | Kampagnen, Newsletter, Webseiten | Fakten und Zielgruppe geprüft, ein Mensch gibt den Versand frei |
| Büroarbeit | Sortieren, Planen, Zusammenfassen | Nichts vergessen, richtiger Ort, Freigabe, wo nötig |
| Design | Folien, Diagramme, Bilder | Als fertige Datei angesehen, passt zur Marke |
| Software und IT | Funktionen, Korrekturen, Server | Tests bestanden und wirklich ausgeführt |
| Sicherheitsprüfungen | Systeme und Zugriffsrechte | Befunde nachgestellt, Korrekturen erneut getestet |

Einige dieser Prüfungen sind Befehle, die von selbst laufen. Andere sind Prüfschritte für den Agenten und für dich. Die Details stehen bei den [Arbeitsprofilen](#arbeitsprofile).

## Es lernt aus Fehlern, und du behältst die Kontrolle

Wenn etwas schiefgeht, legt `agentsmith new-feedback` ein Protokoll mit fünf Schritten an: was passiert ist, warum es möglich war, die kleinste Korrektur, wo sie liegt und woran du erkennst, dass sie wirkt. Die beste Korrektur ist eine Prüfung, denn eine Prüfung kann der Agent nicht vergessen. Das ist keine KI, die sich selbst umschreibt: Ein Mensch gibt jede Änderung frei.

PromptPartner nutzt seit mehr als 12 Monaten eine eigene Version dieses Harness und verbessert sie jeden Monat. Das öffentliche Repository gibt es seit Juli 2026.

## Mit welchen Agenten es funktioniert

| Agent | Was du heute bekommst |
|---|---|
| Claude Code, Codex | Alle Funktionen. Die Testprotokolle mit den echten Programmen sind [öffentlich](compatibility/evaluations) |
| 16 weitere, zum Beispiel Cursor, GitHub Copilot und Gemini CLI | Die Regeln dort, wo das jeweilige Werkzeug sie liest. Noch nicht mit den echten Programmen getestet |
| OpenClaw, Hermes | Experimentell: Regeln, Skills und ein Schutz, der gefährliche Aktionen blockiert, in einem Arbeitsbereich. [Was heute funktioniert](docs/37-personal-assistants.md) |

## Häufige Fragen

### Sind Claude Code und Codex allein nicht gut genug?

Für eine kleine, klare Aufgabe reichen sie oft aus. Wir haben fünf kleine Programmieraufgaben getestet, und beide Modelle waren ohne AgentSmith etwa gleich gut. Das haben wir [veröffentlicht](compatibility/evaluations/head-to-head/2026-12-02-results.md). Aber auch ein starkes Modell kennt deine Regeln nicht, und wenn es „fertig“ sagt, hast du nur sein Wort. AgentSmith liefert die Regeln, die Prüfungen und den Beleg dazu.

### Macht das nächste Modell das nicht überflüssig?

Einige Regeln ja, und die streichen wir. Für Opus 5.5 und GPT-6.2 haben wir die Standardregeln [nach einem Test](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md) auf etwa 100 Zeilen gekürzt. Es bleibt, was kein Modell wissen kann: wie du arbeitest, was „fertig“ für dich heißt und was deine Freigabe braucht.

### Ist Claude Code nicht schon ein Agent Harness?

Doch. Claude Code und Codex sind Harnesses: Sie geben einem Modell Werkzeuge, Dateien und einen Arbeitsplatz. AgentSmith ist die Schicht darüber. Es ergänzt deine Regeln, deine Prüfungen und den Beleg, und das alles bleibt, wenn du das Programm oder das Modell wechselst.

### Warum sagt eine KI „fertig“, obwohl es nicht stimmt?

Ein Sprachmodell schreibt Text, der passt. „Alle Tests bestanden“ ist schnell geschrieben, auch wenn kein Test lief. Deshalb fragt AgentSmith nicht nur den Agenten. `agentsmith verify` führt deine Prüfungen als echte Befehle aus und speichert das Ergebnis.

### Kann ich nicht einfach eine CLAUDE.md oder AGENTS.md schreiben?

Das kannst du, und es ist ein guter Anfang. AgentSmith schreibt diese Dateien für dich und ergänzt, was eine Textdatei nicht kann: Prüfungen, die laufen, einen Beleg für jedes Ergebnis und einen festen Weg, aus einem Fehler eine neue Prüfung zu machen.

### Ich programmiere nicht. Ist das etwas für mich?

Ja. Es gibt Arbeitsprofile für Daten, Dokumente, Recherche, Marketing, Betrieb und Design. Zur Einrichtung öffnest du einmal ein Terminal, oder du bittest deinen KI-Agenten darum. Bei Software laufen heute die meisten Prüfungen automatisch. Bei anderer Arbeit sind mehr davon Prüfschritte für den Agenten und für dich.

### Werden die Ergebnisse besser, und kostet es mehr?

Bessere Ergebnisse haben wir nicht bewiesen, und das sagen wir offen. In unserem Programmiertest löste Claude 29 von 30 Aufgaben mit den vollen Regeln und 27 von 30 ohne. Der Abstand ist zu klein für ein Urteil. Codex löste beide Male alle. Die vollen Regeln verbrauchten auch mehr: 54 % mehr Kosten bei Claude und 75 % mehr Tokens bei Codex. Die schlanken Regeln, heute der Standard, brauchten [19 % und 7 % weniger als die vollen](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

### Wo ist der Haken?

Die Einrichtung braucht etwas Zeit, und Regeln und Prüfungen verbrauchen ein paar Tokens mehr. AgentSmith selbst ist kostenlos, hat eine MIT-Lizenz und läuft auf deinem Computer, ohne Konto. Du bezahlst dein KI-Programm wie bisher, und es geht mit deinen Daten um wie bisher. Die Einrichtung zeigt den Plan, bevor sie etwas schreibt, und du kannst AgentSmith wieder [deinstallieren](INSTALL.md). PromptPartner hat es für die eigene Arbeit gebaut und nutzt weiterhin eine eigene Version.

## Was in der aktuellen Version steckt

> **Stand: Dezember 2026.** Abgestimmt auf **Claude Opus 5.6** in Claude Code und **GPT-6.3** in Codex.
> Die schlanken Standardregeln (**lean**) enthalten nur, was ein aktuelles Spitzenmodell nicht wissen
> kann oder nicht allein entscheiden darf; die Prüfungen deines Projekts erzwingen den Rest.
> [Was sich geändert hat und warum](docs/33-rule-tiers.md).
>
> **Warum:** Aktuelle Spitzenmodelle arbeiten bereits so, wie es die meisten Prozessregeln verlangten.
> In einem vorab festgelegten Test mit Claude Opus 5.5 und GPT-6.2 und fünf kleinen Programmieraufgaben lagen die schlanken Regeln
> nicht hinter den vollständigen (Claude 29/30 gegenüber 30/30, Codex 30/30 gegenüber 30/30) und
> kosteten 19 % bzw. 7 % weniger. Ältere oder kleinere Modelle behalten mit `--tier guided` die vollständigen Regeln. [Ergebnisse](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

Dein Agent kann die Arbeit erledigen. AgentSmith sorgt dafür, dass er das Ergebnis belegt. Es führt
die Prüfungen deines Projekts aus, hält für jedes Ergebnis einen Beleg fest und setzt bei
unbeaufsichtigten Läufen einen separaten Prüfer zwischen „der Agent sagt fertig“ und „fertig“.
Außerdem misst es, mit und ohne deine Regeln, was diese Regeln tatsächlich ändern.

- **Schlanke Regeln für Spitzenmodelle.** Rund 100 Zeilen: wer du bist, wann der Agent anhalten und fragen muss, Geheimnisse, zerstörerische Git-Befehle, Identität und was „fertig“ für deine Art von Arbeit bedeutet. Prozessregeln, die aktuelle Modelle ohnehin befolgen, sind entfallen.
- **Prüfungen statt Erinnerungen.** `agentsmith verify` führt die Prüfungen aus `.harness/verify.conf` aus und schreibt einen Beleg; ein optionaler Pre-Commit-Hook blockiert Commits, die wie Geheimnisse aussehen.
- **Gemessen statt angenommen.** Die Head-to-Head-Auswertung führt dieselben Aufgaben mit schlanken, ausführlichen oder ganz ohne Regeln aus und beurteilt sie nach einer vorab festgelegten Regel. Bisher sind es Programmieraufgaben. Wir veröffentlichen unsere Ergebnisse, auch „nicht belegt“.
- **Eine beaufsichtigte Software-Fabrik.** Sie führt von einer freigegebenen Spezifikation zu einer geprüften Änderung: Ein Agent setzt sie um, deine Prüfungen laufen, und ein separater Prüfer kontrolliert die Belege. Die Läufe haben eine Sandbox, kein Netzwerk, Budgets und eine Obergrenze für Versuche. Zusammenführen muss ein Mensch. Dieser Teil funktioniert mit Claude Code und Codex und braucht eine Installation aus dem Quellcode; die eigenständige Anwendung kann ihn noch nicht ausführen.
- **Prüfungen für Daten und Office-Dateien.** `agentsmith check` findet fehlende Zeilen, falsche Summen und fehlerhafte Schlüssel in Datendateien, Fehler in Excel-Dateien sowie Reste wie Kommentare und Platzhaltertext in Word- und PowerPoint-Dateien. Die Funktion ist experimentell.
- **OpenClaw und Hermes, experimentell.** AgentSmith installiert Regeln, Skills und den Schutz für Tool-Aufrufe in einem Arbeitsbereich des Assistenten. Geprüfte Läufe gibt es dort noch nicht. [Was heute funktioniert](docs/37-personal-assistants.md).
- **Ausführliche Stufe für andere Modelle.** `--tier guided` ergänzt die vollständigen Prozessregeln für kleinere oder lokale Modelle, die sie nachweislich brauchen.

**Erlebe den Unterschied an einer Aufgabe.** [Führe die Demo in einer Wegwerfumgebung aus](docs/02-your-first-hour.md):
Reproduziere einen Fehler, nimm eine klar begrenzte Korrektur vor und prüfe die Belege. Oder
[sieh dir das vorhandene Belegpaket an](docs/demos/first-verified-loop/README.md), einschließlich
fehlschlagendem Test, Verifikation, Ausgabe des tatsächlichen Ablaufs, Prüfprotokoll sowie Übergabe und Fortsetzung.

Wenn deine Prüfungen verlässlich sind, erkunde [endliche Maker/Checker-Durchläufe](docs/21-autonomous-runs.md)
mit freigegebenem Umfang und ausdrücklichen Grenzen.

## AgentSmith einrichten

Wähle einen von zwei Wegen. Beide verwenden dieselbe geführte Einrichtung und erzeugen dieselben Projektdateien.

### 1. Manuell einrichten

1. Lade die eigenständige Anwendung für macOS, Windows oder Linux aus der [neuesten Version](https://github.com/PromptPartner/agentsmith/releases/latest) herunter. Die Builds für macOS und Windows sind derzeit nicht signiert. Dein Betriebssystem fragt daher möglicherweise nach einer Bestätigung, bevor du sie ausführst.
2. Öffne ein Terminal und führe `agentsmith` aus.
3. Beantworte die geführten Fragen. AgentSmith zeigt dir den genauen Plan, bevor es etwas schreibt.

Der Assistent kann ein bestehendes Projekt konfigurieren oder für ein neues Projekt einen leeren Ordner anlegen und Git initialisieren. Die eigenständige Anwendung enthält ihre Laufzeitumgebung; Python ist nicht erforderlich.

### 2. Deinen Agenten beauftragen

Füge diesen Text in Claude Code, Codex oder einen anderen unterstützten Agenten ein:

```text
Install AgentSmith for this project. Follow the official agent guide at
https://github.com/PromptPartner/agentsmith/blob/master/AGENT-INSTALL.md
Inspect the project first, explain your profile recommendation in plain language,
show me the exact installation plan, and ask once before applying it.
```

Der Agent untersucht das Repository, ohne Projektcode auszuführen, empfiehlt anhand der gefundenen Hinweise ein Profil, zeigt eine Vorschau der verwalteten Dateien, installiert AgentSmith und führt die Diagnoseprüfung aus.

> AgentSmith aus dem Quellcode zu erstellen ist für Mitwirkende und fortgeschrittene Automatisierung gedacht. Siehe die [Installationsreferenz](INSTALL.md).

## Neues oder bestehendes Projekt?

| Ausgangspunkt | Was AgentSmith macht | Was AgentSmith nicht macht |
|---|---|---|
| Bestehendes Projekt | Untersucht die Dateien, empfiehlt ein Profil, bewahrt fremde Inhalte und ergänzt verwaltete Regeln sowie ein Prüfgerüst. | Es führt bei der Untersuchung keinen Projektcode aus und ersetzt keine bestehende Projektkonfiguration. |
| Neues Projekt | Erstellt oder prüft einen leeren Ordner, initialisiert Git und fügt AgentSmith hinzu. | Es wählt oder erzeugt kein Anwendungsframework. Dein Agent kann die Anwendung nach der Einrichtung erstellen. |

Die Projekteinrichtung ist die Voreinstellung, weil die Regeln mit dem Repository weitergegeben und von Mitwirkenden geprüft werden können. Ein benutzerweit geltender Kern für alle Projekte ist unter **Erweiterte Optionen** verfügbar. Eine mehrschichtige Einrichtung kombiniert diesen benutzerweiten Kern mit einem kleinen projektspezifischen Profil. Siehe [projektbezogene, benutzerweite und mehrschichtige Einrichtungen](INSTALL.md#where-the-rules-live).

## Arbeitsprofile

Ein Profil sagt dem Agenten, was für die jeweilige Arbeit „fertig“ bedeutet. Der Assistent empfiehlt ein Profil und zeigt, auf welche Dateien er seine Wahl stützt. Du kannst es annehmen oder die vollständige Liste anzeigen.

| Profil | Geeignet für | Wichtigster Nachweis |
|---|---|---|
| `software-dev` | Funktionen, Fehlerbehebungen, Refactorings, Anwendungen, Bibliotheken und Produktoberflächen | Build, Prüfungen, Tests, Sicherheitsprüfung, echter Aufruf |
| `devops-setup` | Installationsprogramme, CI, Container, Konfiguration und Bereitstellungen | Probelauf, Idempotenz, Rücknahme, echter Bereitstellungsablauf |
| `marketing-outreach` | Kampagnen, E-Mail, Newsletter, Landingpage-Texte und CRM-Arbeit | Zielgruppen- und Faktenprüfung, Links, Darstellung, Sendefreigabe |
| `document-creation` | Berichte, Angebote, Spezifikationen, Handbücher und Wikis | Quellengenauigkeit, Struktur, Links, Prüfung der gerenderten Datei |
| `data-crunching` | Datenbereinigung, Analyse, SQL, Kennzahlen und ETL | Reproduzierbarkeit, Summen, Grenzfälle, Prüfung der Ausgabe |
| `general-admin` | Triage, Terminplanung, Organisation, Zusammenfassungen und Routineaufgaben | Vollständigkeit, originalgetreue Ausgabe, Ziel- und Freigabeprüfungen |
| `deep-research` | Due Diligence, Marktforschung und Untersuchungen mit Quellenangaben | Quellenqualität, Abdeckung der Aussagen, Quellenangaben, Prüfung der Synthese |
| `creative-design` | Diagramme, Präsentationen, Markenmaterial, Bilder und Videos | Briefing, Sicht- und Exportprüfung, Barrierefreiheit, Markenkonsistenz |
| `security-audit` | Bedrohungsmodelle, Sicherheitsprüfungen, Penetrationstests und IAM-Audits | Reproduktion, Schweregradbelege, Behebung, erneuter Test |

`autonomous-loops` ist eine erweiterte Ergänzung für geplante oder unbeaufsichtigte Arbeit. Kombiniere sie mit dem wichtigsten Arbeitsprofil; verwende sie nicht allein. Der [Profil-Leitfaden](docs/07-how-to-pick-a-profile.md) erklärt Grenzfälle, Wechsel und Kombinationen.

## Was installiert wird

- `AGENTS.md` ist die maßgebliche Projektvereinbarung, in der schlanken Stufe, sofern du nicht `--tier guided` wählst. Claude Code erhält außerdem eine erzeugte `CLAUDE.md`, die sie importiert, damit es nur ein Regelwerk gibt.
- `.harness/verify.conf` definiert die tatsächlichen Prüfungen für dieses Projekt.
- `.agentsmith/state.json` speichert nur Einstellungen, die AgentSmith gehören, damit Aktualisierungen und das Entfernen fremde Inhalte bewahren.
- Optionale Skills, MCP-Server und Hooks sind im eingeklappten erweiterten Schritt verfügbar.

Der vorsichtige Berechtigungsmodus ist die Voreinstellung. AgentSmith betrachtet einen verbundenen externen Dienst niemals als Erlaubnis, darauf zu schreiben.

## Die Nachweise ansehen

Die [erste verifizierte Schleife](docs/demos/first-verified-loop/README.md) dokumentiert einen fehlschlagenden Test vor der Korrektur, eine danach erfolgreiche Prüfung, einen echten Befehlsaufruf, einen Nachweis und eine fortsetzbare Übergabe. Das [Support-Verzeichnis](config/agents.json) trennt die Unterstützung für Anweisungen von getestetem nativem Verhalten.

## Dokumentation und Community

- [Installationsreferenz](INSTALL.md)
- [Dokumentationsübersicht](docs/README.md)
- [Wie Prüfungen zu Belegen werden](docs/03-verify-means-evidence.md)
- [Agentenkompatibilität](docs/22-compatibility-contract.md)
- [Mitwirken](CONTRIBUTING.md) und [Support](SUPPORT.md)
- [Sicherheitsrichtlinie](SECURITY.md) und [Verhaltenskodex](CODE_OF_CONDUCT.md)

MIT-lizenziert. Erstellt von [PromptPartner](https://promptpartner.ai/).
