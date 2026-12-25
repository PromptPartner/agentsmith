# Recommended skills (by profile)

Two sources of skills: the **bundled harness skills** (ship in this repo, installed with
`--with-skills`) and platform-specific **plugins**. Claude plugins may be installed with
`./setup.sh --with-plugins ...` or `/plugin install`; Codex-only setup does not invoke that
marketplace. Keep the set tight (R10) — add per need. Skill names below omit invocation syntax:
use `/<name>` in Claude Code and `$<name>` in Codex.

The `<!-- MAP ... -->` line under each profile is a machine-checkable index. Edit the prose and the
MAP line together so recommendations do not drift. Its `bundles:` field names the Claude plugin
bundles of `--with-plugins`. These are not AgentSmith packs (`install --pack`).

## Bundled with the harness (install with `--with-skills`)
Ten small, work-type-neutral skills. Procedural skills prefer a project-local `scripts/<x>.sh`
when present and otherwise carry their fallback in the skill; the rest are repository-native
workflow/reference:
- **handoff** — wrap up a session: durable note + paste-ready kickoff block.
- **verify** — "is this shippable?" with evidence, never a bare "should pass".
- **harness-doctor** — is this project's harness installed correctly and lean?
- **harness-help** — orient a non-coder: your profile, rules, safety mode, what to type next.
- **new-research** — research a question online against primary sources, in a background agent,
  and record the cited findings in a durable `docs/research/` note (R9). The delegation and
  primary-source steps are adapted from Matt Pocock's
  [`research`](https://github.com/mattpocock/skills/blob/main/skills/engineering/research/SKILL.md) (MIT).
- **new-feedback** — scaffold a numbered `docs/feedback/` post-incident (the System-Evolution loop).
- **writing-rules** — the reference for anything an agent reads: a `core/` rule, a profile gate, a
  skill description, a subagent prompt. Its default move is deletion, so it earns
  most on a draft you already have. Adapted from Matt Pocock's
  [`writing-for-agents`](https://github.com/mattpocock/skills) (MIT) — install his upstream skill set for
  the original plus its skill-frontmatter companion.
- **grill-with-docs** — stress-test a fuzzy, single-session repository change while keeping settled
  language, architectural decisions, and the implementation plan durable. Adapted from Matt
  Pocock's [`grill-with-docs`](https://github.com/mattpocock/skills/blob/main/skills/engineering/grill-with-docs/SKILL.md)
  (MIT), made self-contained and plan-complete for AgentSmith.
- **wayfinder** — turn a foggy, multi-session effort into a repository-native decision map,
  operator-accepted terminal spec, and separate implementation-ticket drafts. Adapted from Matt
  Pocock's [`wayfinder`](https://github.com/mattpocock/skills) (MIT), with tracker consent retained.
- **autonomous-run** — prepare/start/status/resume/stop a finite local maker/checker run from an
  accepted spec, with durable receipts and no push, merge, or external writes.

Project mode installs these into `<project>/.claude/skills/` (Claude),
`<project>/.agents/skills/` (Codex), or both. Global mode uses `~/.claude/skills/`,
`~/.agents/skills/`, or both respectively.

## Universal (worth having everywhere)
- **brainstorming**, **writing-plans**, **executing-plans** — from `superpowers`. Plan before you build.
- **systematic-debugging** — from `superpowers`. Find the cause before patching.
- **verification-before-completion** — from `superpowers`. Evidence before "done".
- **requesting-code-review** / **receiving-code-review** — from `superpowers`.
- **mem-search**, **make-plan**, **learn-codebase** — from `claude-mem`. Memory + planning.
- **deep-research** — built in. The engine for the deep-research profile.

## Security skills — where they come from
Every security skill named below ships in the opt-in **`security` plugin bundle**
(`./setup.sh --with-plugins security`), which installs two things: Anthropic's first-party
**`claude-security`** and **`cybersecurity-skills`** ([briiirussell](https://github.com/briiirussell/cybersecurity-skills),
MIT — 29 specialist workflows). The catalog is **registered, not vendored**: upstream maintains it,
updates arrive free, and the harness owns none of it (R10). It installs as one plugin carrying all
29 skills — no per-skill install, which costs nothing since skills load on demand by description.

## software-dev
<!-- MAP software-dev | bundles: dev-workflow,stack-lsp,security | skills: grill-with-docs,test-driven-development,using-git-worktrees,code-review,ui-ux-pro-max,owasp-audit,dependency-audit -->
- **grill-with-docs** — before planning a fuzzy change that can be settled in one session; use
  **wayfinder** when the decision work spans sessions.
- **test-driven-development**, **using-git-worktrees** — `superpowers`.
- the `code-review` skill + the **codex** two-AI gate (plugins) for review.
- language LSP / dev plugins (the stack-lsp plugin bundle) for navigation + fixes.
- **Design system (any front end):** a UI project's look is defined in a root `DESIGN.md` the agent
  reads before every UI change — set it up with `./setup.sh --design-system stub|catalog:<brand>|generate`
  (and `--with-ui-design-hook` for a nudge on UI edits). Two ways to fill it:
  - **awesome-design-md** — a catalog of 50+ ready-made `DESIGN.md` files
    ([VoltAgent/awesome-design-md](https://github.com/VoltAgent/awesome-design-md)); drop one in and adapt it.
  - **ui-ux-pro-max** — third-party (MIT); generates AND persists a full design system (palette, type,
    layout, components) into `DESIGN.md`. Only if the work has a front end; skip it for backend, CLI, or
    library work. Needs **Python 3**, which nothing else here does. Install commands under `creative-design` below.
- **rtk** — token-compressing CLI proxy (Apache-2.0), **auto-installed for this profile** (pass
  `--no-rtk` to skip). Cuts `git`/test/build output 60–90% before it hits the context window. It's
  a binary + hook, not a plugin — details in `../config/plugins.md`.
- **Security (the `security` plugin bundle — `./setup.sh --with-plugins security`):** the profile's quality
  gates now ask for a security pass and a CVE check on every change. These are what you reach for
  when the answer isn't obvious:
  - **`threat-modeling`** — *before* you build anything auth-, money-, or PII-adjacent. The
    cheapest security work there is, because it's the only kind that happens pre-code.
  - **`owasp-audit`** — the workhorse source review (access control, injection, crypto, SSRF).
  - **`api-audit`** for REST/GraphQL/RPC surfaces; **`dependency-audit`** when the mechanical
    `deps` verify phase flags something and you need to judge real exploitability.
  - **`prompt-injection`** — only if the product has LLM features, and then not optional.
  - **`claude-security`** for a full pass on a risky diff: it verifies each finding independently
    before reporting, which is the difference between a review and a list of guesses.

## deep-research
<!-- MAP deep-research | bundles: - | skills: deep-research -->
- **deep-research** (built in) — the primary tool: fan-out search, fetch, adversarial verify, cited synthesis.
- a docs-fetch tool (Context7) for pinning technical claims to current docs.

## creative-design
<!-- MAP creative-design | bundles: - | skills: excalidraw-diagram,ui-ux-pro-max -->
- **excalidraw-diagram** — third-party and not bundled with AgentSmith. Install it separately when
  clean diagrams are part of the work. (Pairs with the excalidraw MCP — see `../config/mcp.example.json`.)
- **ui-ux-pro-max** — third-party (MIT), for real interface work: design systems, colour/type
  pairing, layout rules. Not bundled here and deliberately so — it needs **Python 3**, which
  nothing else in this harness does, and it is only useful if you are actually designing a UI.
  Claude Code users can install it when needed:
  `/plugin marketplace add nextlevelbuilder/ui-ux-pro-max-skill` then
  `/plugin install ui-ux-pro-max@ui-ux-pro-max-skill`.
- a slide/deck skill if your build ships one (e.g. a "document → deck" skill).

## document-creation
<!-- MAP document-creation | bundles: - | skills: deep-research -->
- **deep-research** (built in) for source-grounded reports.
- a docs-fetch tool (Context7) for grounding — see `../config/mcp.example.json`.

## devops-setup
<!-- MAP devops-setup | bundles: security | skills: container-audit,cloud-audit,iam-audit -->
- Leans on **MCP servers** (cloud/CI/registry) and the **sentry-cli** skill for post-deploy
  monitoring more than on bundled skills. Add a skill when you find yourself repeating a runbook.
- **rtk** — token-compressing CLI proxy (Apache-2.0), **auto-installed for this profile** (pass
  `--no-rtk` to skip): compresses noisy `kubectl`/`terraform`/`docker`/test output before the agent
  reads it. Binary + hook, not a plugin — see `../config/plugins.md`.
- **Security (the `security` plugin bundle):** **`container-audit`** (Docker/K8s), **`cloud-audit`**
  (AWS/GCP/Azure misconfiguration), **`iam-audit`** (least-privilege roles). These cover the two
  quality gates this profile added — exposed surface and workload identity — where the answer needs
  more than a checklist. The permissive default is the usual finding, not a bug in your code.

## security-audit
<!-- MAP security-audit | bundles: security | skills: owasp-audit,threat-modeling,finding-triage,security-comms -->
The `security` plugin bundle **is** this profile's toolset — install it (`--with-plugins security`) rather
than working from memory. Match the skill to the engagement:
- **Design/pre-code:** `threat-modeling` (STRIDE, abuse cases).
- **Source & API:** `owasp-audit`, `api-audit`, `crypto-audit`, `secrets-audit`,
  `prompt-injection` (LLM features), `mobile-audit`.
- **Infra & identity:** `cloud-audit`, `container-audit`, `iam-audit`.
- **Supply chain:** `dependency-audit`, `vuln-research`.
- **Live testing** (only inside written scope — see the profile's authorization rule): `recon`,
  `osint-recon`, `web-pentest`, `red-team-engagement`.
- **Blue team / IR:** `incident-triage`, `threat-hunting`, `siem-detection`, `disk-forensics`,
  `soc-operations`, `breach-patterns`.
- **Compliance:** `hipaa-audit`, `pci-audit`, `privacy-engineering`, `csf-mapping`,
  `ai-risk-management`.
- **Delivery — don't skip these:** `finding-triage` (disposition per finding) and `security-comms`
  (the same finding framed for an engineer vs. an exec). They're what turn a findings list into
  something that gets acted on.
- **`claude-security`** as the independent verification pass over your own findings — have it try
  to *refute* each one. Same job the `codex` two-AI gate does for a diff.

## autonomous-loops
<!-- MAP autonomous-loops | bundles: - | skills: using-git-worktrees,verify,wayfinder,autonomous-run -->
- **using-git-worktrees** — one isolated worktree per fix attempt; discard it on reject.
- **verify** — what the *checker* actually runs. The check must be one the maker can't fake.
- **wayfinder** — require an accepted terminal spec before an autonomous run consumes its separate
  implementation ticket.
- **autonomous-run** — the bounded local controller interface once that spec is accepted.
- Otherwise deliberately bare: use the active platform's scheduler (Claude `/loop` or `/schedule`,
  or an external scheduler) and its maker/checker subagent split. Resist bolting on a loop
  framework — the rules are the product (R10).

## marketing-outreach / general-admin / data-crunching
<!-- MAP marketing-outreach | bundles: - | skills: - -->
<!-- MAP general-admin | bundles: - | skills: - -->
<!-- MAP data-crunching | bundles: - | skills: - -->
- These lean on **MCP servers** (ESP/CRM, email/calendar, storage, DB) more than on skills —
  see `../config/mcp.example.json`. Add a skill when you find yourself repeating a workflow.

## Add your own
Drop a folder in `skills/` here (see `README.md` for structure), then `./setup.sh --with-skills`.
Your own brand-specific skills (e.g. a brand-specific diagram skill) are intentionally NOT bundled —
copy a scrubbed version in yourself if you want them on a new machine.
