---
name: new-research
description: Research a question online against primary sources and record the cited findings in a durable note in docs/research/. Use when asked to research a topic, look something up, compare options or tools, gather docs or API facts, check a claim, or start a research note and capture sources. Part of the Agentsmith harness; the reading runs in a background agent with a fresh context, and the note stays in the repo, never silently deleted (R9).
compatibility: Needs filesystem access; web search and fetch for online research; subagents optional. The fast path uses the cross-platform Agentsmith CLI.
---

# Research a question and keep the findings

The job is a sourced answer, and a note that lets the next person check every claim in it.

## 1. Pin the question

Write the question in one sentence, with its scope (versions, dates, region, the decision it
feeds). If the request leaves a choice that changes the answer, ask one question or state the
assumption you took.

## 2. Open the note first

Findings go into the note as they are found, so nothing lives only in a context window.

- **CLI:** `agentsmith new-research "topic name"` writes `docs/research/<slug>.md` from the
  template and refuses to overwrite. When the command is not on PATH, use
  `.agentsmith/agentsmith` (macOS, Linux) or `.agentsmith\agentsmith.cmd` (Windows).
- **No CLI:** slug = the topic lowercased, every run of other characters turned into `-`, ends
  trimmed. If the file exists, append to it. Otherwise create it with the title
  `# Research: <topic>`, this banner, and the sections **Question / scope**, **Sources
  consulted**, **Findings**, **Open questions / what was not checked**:

  > Source material and findings. Never delete this in a cleanup or history rewrite;
  > move it to `docs/research/_archive/` if it becomes obsolete.

## 3. Hand the reading to a background agent

When the answer needs more than a few pages, start a background agent with a fresh context and
keep working. Its brief carries: the question, the note path, steps 4 and 5 of this skill, and
"write findings into the note; return a summary of five lines or fewer with the note path".
Several independent sub-questions get one agent each. With no subagents available, do steps 4
and 5 yourself.

## 4. Search and read

- Search from several angles: the official name, the error text, the spec number, the
  competitor's name, the year.
- **Primary sources first:** official docs, source code, specs and standards, release notes,
  first-party APIs, filings, datasets. A secondary write-up is a pointer to the primary source,
  not a citation.
- **Trace each claim to the source that owns it.** A blog quoting the docs means you cite the
  docs, after reading them.
- **Open what you cite.** Never cite a search snippet or a page you did not load.
- For library and API facts, read the docs of the version in use and record the version.
- Record each source as you open it: URL, title, owner, date accessed.

## 5. Check before you write

- A load-bearing claim needs a primary source or two independent sources. Otherwise mark it
  **single-sourced**.
- Search once for evidence against the main conclusion. Record what you found, including nothing.
- State conflicts between sources; do not average them away.
- Keep fact (sourced) apart from inference (yours), and mark which is which.

## 6. Write the note and report

- **Findings:** the answer first, then each finding with its citation.
- **Open questions:** what you did not check, and why.
- In your reply: the answer in a few lines, the note path, and a reminder to commit the note
  (R9: research lives in git, not in memory). Where the repository keeps `docs/research/` out of
  Git on purpose, say where the note is backed up instead.

---
*The delegation and primary-source steps are adapted from Matt Pocock's
[`research`](https://github.com/mattpocock/skills/blob/7739eaed7f8f3915437a8def198a6d0d7206dbc7/skills/engineering/research/SKILL.md)
(MIT). Agentsmith adds the check step and keeps notes in `docs/research/`, which R9 protects.*
