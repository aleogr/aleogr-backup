# Working agreements

Read this first. The design is in [`docs/DESIGN.md`](docs/DESIGN.md): section 17 has the order of what is left, section 18 the open items and the records of the real runs. It is large: search it, do not read it whole.

## The owner

- Talk to the owner in **Portuguese**, in plain words. Everything versioned is in **English**.
- The owner does not write code. Lead with the outcome, use tables and lists, say what was verified and what was not, and name your own mistakes plainly.
- **One command at a time**: give one command or step, wait for its result, then give the next. Commands that can be chained with `&&` (updates, reads, nothing that costs or cannot be undone) go together in one line.
- Check the real state (a pull request, a branch, a merge) before stating it.
- The tooling must stay simple, fluid, automated and easy to use.

## One task, one conversation

- **Each new task runs in a new conversation.** A long conversation costs more with every message.
- Claude decides the scope of a task and when to change conversation: as a rule, at the end of a part (its pull request merged and its real run recorded), and before starting a design or a build.
- **Claude always hands the owner the prompt of the next conversation**, ready to paste: where things stand, the next step, and the facts that cannot be versioned (below). The rules of this file are not repeated in it.
- A conversation starts by checking the repository's state, reading what the prompt names, saying in a few lines what it understood the next step to be, and asking how much of the weekly limit is left.

## Cost

- **Money**: nothing with a cost is created without the owner seeing the amount and saying yes. What is created only to prove a path is removed the same day. The shared database instance stays stopped.
- **The owner's plan**: ask how much of the weekly limit is left before each part, and size the work to it.
  - Rules are proven by free tests: scenarios in the direct mode and unit tests.
  - At most five paid model scenarios per part, run once.
  - Builder agents run on the tier below the most capable model, asked for by its family name and never by an exact version, so that the current version is the one used. The most capable model is kept for the design, the plan, the coordination and the final review. A conversation starts by checking which model serves it, and says so when it is not the most capable.
  - One fresh agent per task; one final review per part; a second round only for a finding about cost, exposure or a write that should not happen.
  - Do small things yourself rather than through an agent.

## How a part is made

Design for the owner's approval → plan → build → one review → pull request → real run in Google Cloud Shell → record in `docs/DESIGN.md`.

- When work is built, reviewed and pushed, open the pull request without asking and watch it. **The owner merges; Claude never merges.**
- Develop only on the branch the session names. `main` is protected. A forced push is denied: do not work around it. After each merge, restart the branch from `main`.
- Commits are signed. Check how signing works in the session before the first commit; if a commit is not signed, stop and say so.
- Before a real run, stop before any step that costs or cannot be undone. Never assume the owner knows a console's pages.

## What never goes in a versioned file

- This repository is **public**. No organization, folder, billing account or project id or number, no e-mail, no OAuth client id, no token, key or secret. Fixtures use fictitious values.
- The names of the reference project and of its GitHub organization appear only under `docs/`.
- Identifiers of the test projects may be shown in a private conversation. **Secrets never**: an API token, an access token, a login or verification code, a password. Do not ask for a picture of a page that shows one.
- The owner's e-mail addresses are private: never send them to an outside service, write them in the repository or repeat them.

## The repository

- Never create `.github/README.md`. Do not change the root `README.md`.
- Seven plugins under `.claude-plugin/plugins/`. Each skill is a thin `SKILL.md` over its plugin's command (`bin/<plugin>`, Python 3, standard library only, grammar of 3.9), with its rules in `scripts/skills/<module>.py`. `scripts/aleogr_common.py` is byte-identical in the seven plugins.
- A skill reads before it changes. Reads and writes go through allowlists; each write is accepted in one exact shape. The tooling never changes or removes what it did not make: what it does not recognise is `needs attention`, for the owner.
- Tests, under `.claude-plugin/tests/`: `run-direct.sh` runs every scenario with no model (`-s <skill>` for one skill); `RUN_MODE=direct run.sh <scenario>` runs one; `python3 -m unittest discover -s .claude-plugin/tests/unit` runs the unit tests. `run.sh` with no `RUN_MODE` uses a model and is paid.
- Do not give the owner a diagnostic command that changes their terminal beyond the line itself.
- Scratch files go in `.superpowers/` (ignored by git) or in the session's scratch folder.
