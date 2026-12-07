---
description: aleogr project promote. Use in a project's folder to propose that the environment hom runs the head of the default branch. It refuses, changing nothing, unless the declaration declares hom, the folder is that head with no change of its own, the latest run of ci.yml on a push to the default branch is of that commit and ended in success, ci.yml is as declared, and every component with a deploy job has its service in hom; it says when there is nothing to promote. Otherwise it writes the version of hom in .aleogr/project.json and the deploy jobs of hom in ci.yml, and proposes both in one pull request, whose merge deploys. It never deploys and never merges.
---

# project-promote

Proposes, in one pull request, that `hom` runs the commit at the head of the default branch: the declaration's `environments.hom.version` and, in `.github/workflows/ci.yml`, a deploy job of `hom` for each component that has a deploy job, which builds that commit. The pull request is the confirmation: the owner's merge deploys to `hom`. The skill never deploys and never merges.

It refuses, with nothing written, and says the next command, when: the declaration is not valid, has no `cloud` or does not declare `hom`; the plan fails; the folder is not the head of the default branch with no change of its own (behind, changed, or with a tooling pull request open); the latest run of `ci.yml` on a push to the default branch is missing, is of another commit or has not ended (wait for it), or did not end in success (the run is named by its address); `ci.yml` is not as declared; no component has a deploy job, or one lacks its service in `hom`. It says that there is nothing to promote when `hom` already runs the head, or when only `.aleogr/project.json` and `.github/workflows/ci.yml` changed since its version.

When something stops it after it wrote the declaration and before the call that opens the pull request, both files are put back as they were, and nothing is left written. When that call itself stops: if nothing was committed, both files are put back; if the files are in a local branch, the answer says so and what to run; if the call did not tell where the files are, they are left as they are and the answer says how to put them back by hand.

## Arguments

None. An argument (`mode` included) fails before anything is read.

## Run

Run exactly this command with the Bash tool, once, with no argument:

```
"${CLAUDE_PLUGIN_ROOT}/bin/aleogr" project-promote
```

Run it in the foreground, with the Bash tool's `timeout` set to 600000 milliseconds: never in the background.

It prints two kinds of lines:

- Lines that begin with `+ ` are the commands it ran. They are shown by the tool already: never repeat them.
- Every other line is this skill's answer, ending with one fenced `aleogr-result` block.

Give that answer exactly as printed, character for character, the fenced block included and last. Add nothing before it, between its lines or after it; do not summarize, reword, translate or explain it. Run no other command, read no file, and do not run the command a second time, whatever it printed. Never merge the pull request, and never offer to: the merge deploys, and it is the owner's.

Only when the command printed no `aleogr-result` block at all (it was not found, or it stopped with an error), the answer is the sentence `The command ${CLAUDE_PLUGIN_ROOT}/bin/aleogr ended without an answer: it may have changed something before it stopped. Read the state (look at .aleogr/project.json and .github/workflows/ci.yml, and run /aleogr:project-plan) before running it again.` followed by this block, and nothing else:

```aleogr-result
{
  "aleogr-result": 1,
  "family": "orchestrator",
  "provider": "aleogr",
  "action": "project-promote",
  "mode": "apply",
  "status": "failed",
  "resources": [],
  "outputs": {},
  "cost": { "fixed": false, "notes": "the run may have changed something" },
  "pending": [ { "item": "command", "reason": "failed", "how": "update the plugin aleogr, then try again" } ]
}
```
