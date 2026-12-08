---
description: GitHub Actions secrets removed, with the gh CLI. Use to remove from a repository the four Actions secrets this tooling sets for the deploy of one environment (dev, the default - GCP_PROJECT_ID, GCP_WIF_PROVIDER, GCP_CI_ACCOUNT, GCP_IMAGE_PATH - or hom, the same words after GCP_HOM_), when that environment is taken out; in plan mode, to learn which are there. One read of the repository's secrets' names, then one delete per secret of the four that exists. No other secret is ever named or removed (not the four of the other environment), no variable, and never the repository. Plan by default.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" --read-only github_variables-remove), Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" --read-only github_variables-remove *)
---

# github_variables-remove

Removes the four Actions secrets that this tooling sets in a project's repository for one environment, read by its deploy job as `${{ secrets.<NAME> }}`, with the `gh` CLI: for `dev` (the default) `GCP_PROJECT_ID`, `GCP_WIF_PROVIDER`, `GCP_CI_ACCOUNT` and `GCP_IMAGE_PATH`; for `hom` the same words after `GCP_HOM_` (`GCP_HOM_PROJECT_ID`, `GCP_HOM_WIF_PROVIDER`, `GCP_HOM_CI_ACCOUNT` and `GCP_HOM_IMAGE_PATH`). The names are never given: they are always the four of the environment, and no other; the four of the other environment are secrets like any other to the run. It reads the names of the repository's secrets once (`gh secret list`): each of the four is `removable` when it is listed and `absent` when it is not. Any other secret of the repository is not named in the answer, not counted and never removed; no variable is touched, and never the repository.

With `mode=apply` it removes each `removable` secret, in that order, with `gh api -i -X DELETE repos/<owner>/<name>/actions/secrets/<NAME>`, and never asks for one that the read did not list. It stops at the first delete that GitHub refuses, naming the secret and never a word of GitHub's answer. Then it reads the names again, and that read decides: a secret is `removed` when this run deleted it and it is gone, `absent` when it is gone otherwise, `failed` when it was refused, is still listed after its delete, or could not be read again, and `removable` when it was not tried after a refusal.

The status is `would-remove` or `unchanged` with `mode=plan`; `removed` (none of the four is left), `unchanged` (none was there) or `failed` with `mode=apply`. The outputs are `secrets` (each of the four names with its state) and `removed` (the names this run removed). A secret's value cannot be read back and none is ever printed.

## Arguments

Free text after the skill name, as `key=value` pairs.

| Argument | Meaning |
|---|---|
| `owner=<owner>` | The user or organization that owns the repository. Required. |
| `name=<name>` | The repository name. Required. |
| `mode=<plan\|apply>` | `plan` (default) only reads; `apply` removes the secrets of the four that exist. |
| `environment=<dev\|hom>` | The environment whose four secrets are read and removed: `dev` (default) or `hom`. |

`owner` and `name` are required. No other argument is accepted: the secrets are always the four of the environment.

The command checks the arguments itself: pass them as they were given, and never ask for one that is missing.

## Run

Run one of these two commands with the Bash tool, once, with every argument given to this skill, unchanged and in the same order (no argument given: the command alone):

- When the arguments hold `mode=apply`, run exactly:

  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" github_variables-remove <arguments>
  ```

- In every other case (no `mode`, `mode=plan`, or any other value of `mode`), run exactly:

  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" --read-only github_variables-remove <arguments>
  ```

Write each argument inside single quotes, whatever it holds (`'project=demo'`, `'env=web:A=1;web:B=2'`), so the shell passes it as it is and reads nothing in it; a single quote inside an argument is written `'\''`. Never leave an argument unquoted and never use double quotes.

It prints two kinds of lines:

- Lines that begin with `+ ` are the commands it ran. They are shown by the tool already: never repeat them.
- Every other line is this skill's answer, ending with one fenced `aleogr-result` block.

Give that answer exactly as printed, character for character, the fenced block included and last. Add nothing before it, between its lines or after it; do not summarize, reword, translate or explain it. Run no other command, read no file, and do not run the command a second time, whatever it printed.

Only when the command printed no `aleogr-result` block at all (it was not found, or it stopped with an error), the answer is one sentence followed by the block below, and nothing else:

- When the command was the one for `mode=apply`, the sentence is `The command ${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github ended without an answer: it may have changed something before it stopped. Read the state (run this skill with mode=plan, or the plan of the orchestrator) before running it again.` In the block, `"mode": "apply"` takes the place of `"mode": "plan"` and `"notes": "the run may have changed something"` the place of `"notes": "nothing was run"`.
- When it was the `--read-only` command, the sentence is `The command ${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github could not be run: update the plugin aleogr-repo-github, then try again.` and the block is as it is below.

The block:

```aleogr-result
{
  "aleogr-result": 1,
  "family": "repo",
  "provider": "github",
  "action": "variables-remove",
  "mode": "plan",
  "status": "failed",
  "resources": [],
  "outputs": {},
  "cost": { "fixed": false, "notes": "nothing was run" },
  "pending": [ { "item": "command", "reason": "failed", "how": "update the plugin aleogr-repo-github, then try again" } ]
}
```
