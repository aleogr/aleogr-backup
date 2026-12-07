---
description: GitHub promotion describe, with git and the gh CLI. Use to learn what a promotion to hom needs: the head of this folder, with run=yes the latest run of ci.yml on a push to the branch (its commit, status, conclusion and address), and with commit=<40 hex> the name and path of each component declared at that commit and the files changed since. Read-only; project-promote and project-plan call it.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" github_promotion-describe), Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" github_promotion-describe *)
---

# github_promotion-describe

Reads, with `git` in the current folder and with the `gh` CLI, what a promotion to `hom` needs to know, and reports it. It never creates, changes or deletes anything and has no `mode`.

## Arguments

Free text after the skill name, as `key=value` pairs.

| Argument | Meaning |
|---|---|
| `owner=<owner>` | The user or organization that owns the repository. |
| `name=<name>` | The repository name. |
| `branch=<branch>` | The default branch, whose pushes run `ci.yml`. |
| `run=yes` | Also read the latest run of `ci.yml` on a push to the branch. |
| `commit=<40 hex>` | Also read the components declared at that commit, and the files changed since. |

The command checks the arguments itself: pass them as they were given, and never ask for one that is missing.

## Run

Run exactly this command with the Bash tool, once, with every argument given to this skill, unchanged and in the same order (no argument given: the command alone):

```
"${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" github_promotion-describe <arguments>
```

Write each argument inside single quotes, whatever it holds (`'project=demo'`, `'env=web:A=1;web:B=2'`), so the shell passes it as it is and reads nothing in it; a single quote inside an argument is written `'\''`. Never leave an argument unquoted and never use double quotes.

It prints two kinds of lines:

- Lines that begin with `+ ` are the commands it ran. They are shown by the tool already: never repeat them.
- Every other line is this skill's answer, ending with one fenced `aleogr-result` block.

Give that answer exactly as printed, character for character, the fenced block included and last. Add nothing before it, between its lines or after it; do not summarize, reword, translate or explain it. Run no other command, read no file, and do not run the command a second time, whatever it printed.

Only when the command printed no `aleogr-result` block at all (it was not found, or it stopped with an error), the answer is the sentence `The command ${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github could not be run: update the plugin aleogr-repo-github, then try again.` followed by this block, and nothing else:

```aleogr-result
{
  "aleogr-result": 1,
  "family": "repo",
  "provider": "github",
  "action": "promotion-describe",
  "mode": "plan",
  "status": "failed",
  "resources": [],
  "outputs": {},
  "cost": { "fixed": false, "notes": "nothing was run" },
  "pending": [ { "item": "command", "reason": "failed", "how": "update the plugin aleogr-repo-github, then try again" } ]
}
```
