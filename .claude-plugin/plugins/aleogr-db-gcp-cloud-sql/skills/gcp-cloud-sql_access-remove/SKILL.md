---
description: Google Cloud SQL (gcp-cloud-sql) access remove. Use to take back what gcp-cloud-sql_access-grant gave the accounts of components that no longer use the database - their two connection roles on the shared project (part=roles), or their database users on the shared instance, after taking back their grants in the project's database (part=users). It removes only what it read and only what is exactly the tooling's; never another member, the CI account, postgres or a user of another type. Plan by default. No cost.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" --read-only gcp-cloud-sql_access-remove), Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" --read-only gcp-cloud-sql_access-remove *)
---

# gcp-cloud-sql_access-remove

For each component, its account is `<project>-<component>@<projectId>.iam.gserviceaccount.com` and its database user `<project>-<component>@<projectId>.iam`, as gcp-cloud-sql_access-grant made them.

- `part=roles` reads the shared project's access policy once (it answers while the instance is stopped). A component is `removable` when its account holds `roles/cloudsql.client` or `roles/cloudsql.instanceUser` (the roles held are named), `absent` when it holds neither, and `needs attention` when it holds one under a condition, which this tooling never grants (nothing of it is removed). With `mode=apply` each role held is removed (`gcloud projects remove-iam-policy-binding ... --condition=None`), then the policy is read again, and that read decides: `removed`, or `failed`.
- `part=users` reads the instance first. While it is not running, the users cannot be read: every component is `not-read`, and the answer says `The database users were not read: the shared instance is <state>.` Running, the users are read once: a component is `removable` when its user exists, of the IAM service-account type; `absent` when it does not exist; `needs attention` when a user of that name is of another type (never removed). With `mode=apply` each `removable` user is deleted (`gcloud sql users delete`), then the users are read again, and that read decides: `removed`, `absent` (gone though the delete failed), `kept` (the delete was refused, for example because the user still owns something: the answer gives Google's first line, and the user needs attention), or `failed`.

With `part=users`, before a user is deleted, what it holds in the project's database `<project>_<environment>` is taken back: `REVOKE ALL` on the database and on its schema `public`, each only when the read finds it held, through the platform's database administrator, and only when that administrator is judged `ready` by this same run; the reads after them decide. A user that still holds something, or whose grants could not be read, is not deleted: it is `kept`. When the database no longer exists there is nothing to take back.

A read that fails ends the answer `failed`, with nothing removed. The status is `would-remove`, `removed`, `unchanged`, `blocked` (a component needs attention or was kept, or, with `mode=apply`, the users were not read) or `failed`. It waits for nothing and never starts the instance. The answer holds the components and nothing else of what Google answers but the first line of a refused delete: no account, no user's name, never the shared project's id.

## Arguments

Free text after the skill name, as `key=value` pairs. All are required except `mode`.

| Argument | Meaning |
|---|---|
| `sharedProjectId=<id>` | The GCP project of the shared platform, which holds the instance and the roles. |
| `instance=<name>` | The Cloud SQL instance name (the shared platform uses `aleogr-shared`). |
| `project=<project name>` | The project's name: the accounts are `<project name>-<component>`. |
| `projectId=<id>` | The GCP project of the environment (`aleogr-<environment>-<project name>-<random>`), which holds the accounts. |
| `environment=dev\|hom\|prd` | The environment of `projectId`; the database is `<project>_<environment>` (the project's `-` written `_`). |
| `components=<name>[,<name>...]` | The components, at most five, separated by commas, none twice, each a component's name. |
| `part=roles\|users` | `roles`: the two roles on the shared project; `users`: the database users on the instance. |
| `mode=plan\|apply` | `plan` (default) reports and changes nothing; `apply` executes. |

The command checks the arguments itself: pass them as they were given, and never ask for one that is missing.

## Run

Run one of these two commands with the Bash tool, once, with every argument given to this skill, unchanged and in the same order (no argument given: the command alone):

- When the arguments hold `mode=apply`, run exactly:

  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" gcp-cloud-sql_access-remove <arguments>
  ```

- In every other case (no `mode`, `mode=plan`, or any other value of `mode`), run exactly:

  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" --read-only gcp-cloud-sql_access-remove <arguments>
  ```

Write each argument inside single quotes, whatever it holds (`'project=demo'`, `'env=web:A=1;web:B=2'`), so the shell passes it as it is and reads nothing in it; a single quote inside an argument is written `'\''`. Never leave an argument unquoted and never use double quotes.

It prints two kinds of lines:

- Lines that begin with `+ ` are the commands it ran. They are shown by the tool already: never repeat them.
- Every other line is this skill's answer, ending with one fenced `aleogr-result` block.

Give that answer exactly as printed, character for character, the fenced block included and last. Add nothing before it, between its lines or after it; do not summarize, reword, translate or explain it. Run no other command, read no file, and do not run the command a second time, whatever it printed.

Only when the command printed no `aleogr-result` block at all (it was not found, or it stopped with an error), the answer is one sentence followed by the block below, and nothing else:

- When the command was the one for `mode=apply`, the sentence is `The command ${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql ended without an answer: it may have changed something before it stopped. Read the state (run this skill with mode=plan, or the plan of the orchestrator) before running it again.` In the block, `"mode": "apply"` takes the place of `"mode": "plan"` and `"notes": "the run may have changed something"` the place of `"notes": "nothing was run"`.
- When it was the `--read-only` command, the sentence is `The command ${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql could not be run: update the plugin aleogr-db-gcp-cloud-sql, then try again.` and the block is as it is below.

The block:

```aleogr-result
{
  "aleogr-result": 1,
  "family": "db",
  "provider": "gcp-cloud-sql",
  "action": "access-remove",
  "mode": "plan",
  "status": "failed",
  "resources": [],
  "outputs": {},
  "cost": { "fixed": false, "notes": "nothing was run" },
  "pending": [ { "item": "command", "reason": "failed", "how": "update the plugin aleogr-db-gcp-cloud-sql, then try again" } ]
}
```
