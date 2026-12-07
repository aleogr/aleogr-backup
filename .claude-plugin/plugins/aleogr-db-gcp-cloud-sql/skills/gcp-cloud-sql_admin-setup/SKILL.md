---
description: Google Cloud SQL (gcp-cloud-sql) admin setup. Use to make the platform's database administrator - a service account of the shared project, with no key, that only the account running the tooling may act as, with the Data API of the shared instance turned on and its database user a member of cloudsqlsuperuser - or to say how it is. It never changes or removes an administrator it did not make right, never starts the instance and writes nothing inside a database. Plan by default. No cost of its own.
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" --read-only gcp-cloud-sql_admin-setup), Bash("${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" --read-only gcp-cloud-sql_admin-setup *)
---

# gcp-cloud-sql_admin-setup

The platform's database administrator is the service account `aleogr-shared-sql-admin` of the shared project, with no key: the account that runs the tooling acts as it to run SQL inside the shared instance (the Data API, `gcloud sql instances execute-sql`). It has five pieces, in this order:

1. `account`: the service account itself;
2. `role`: `roles/cloudsql.instanceUser` on the shared project, with no condition;
3. `impersonation`: `roles/iam.serviceAccountTokenCreator` on that account alone, given to the account that runs the tooling and to no one else;
4. `data api`: the Data API of the shared instance turned on;
5. `user`: its database user in the shared instance, a member of `cloudsqlsuperuser`.

This skill reads, in this order: the active account (`gcloud config get-value account`), the instance (`gcloud sql instances describe`, which answers on a stopped instance too), the administrator's account (`gcloud iam service-accounts describe`), its keys (`gcloud iam service-accounts keys list --managed-by=user`), the shared project's policy (`gcloud projects get-iam-policy`), the account's own policy (`gcloud iam service-accounts get-iam-policy`) and, only while the instance runs, its users (`gcloud sql users list`) and one fixed SQL read made as the administrator, which tells whether its user is a member of `cloudsqlsuperuser`. It says the state:

- `missing`: the account does not exist.
- `incomplete`: the account exists and a piece is missing; the pieces `data api` and `user` are looked at only while the instance runs.
- `ready, its database user not read`: the first three pieces are there, and the instance is not running or the SQL read did not answer (a new permission takes a minute or two to work at Google).
- `ready`: the SQL read answered that the user is a member of `cloudsqlsuperuser`.
- `needs attention`: the account is disabled, it has a key, it holds on the shared project a role this tooling does not give it, someone else may act as it, a database user of its name is not the kind this tooling makes, or its user is not a member of `cloudsqlsuperuser`. Nothing is changed, and no SQL is run as it.

With `mode=apply` it makes what is missing, in the order of the pieces: the account (`gcloud iam service-accounts create`), its role (`gcloud projects add-iam-policy-binding`), the impersonation (`gcloud iam service-accounts add-iam-policy-binding`) and, only while the instance runs, the Data API (`gcloud sql instances patch ... --data-api-access=ALLOW_DATA_API`) and the user (`gcloud sql users create ... --database-roles=cloudsqlsuperuser`). A binding refused while the new account is not visible yet is tried again, at most 10 times with a wait of 30 seconds between tries. Then everything is read again, and that read decides; a SQL read refused because the new permission does not work yet is tried again, at most 5 times, and a read still refused ends `updated`, never `failed`. It never starts the instance: with it stopped, the first three pieces are made and the two others are left to the first run that finds it running. The status is `would-update`, `updated`, `unchanged`, `blocked` (`needs attention`), `pending` (the run's waits are spent) or `failed`.

With `part=user` (what `/aleogr:project-apply` calls before it makes anything in the instance) it makes only the Data API and the user, never the account nor its two bindings, which are the platform's. After the same reads: the account absent, its role or its impersonation missing, or `needs attention`: nothing is made, the status is `blocked` and the answer says `The platform's database administrator is not ready: run /aleogr:platform-plan.`; the instance not running: nothing is made, the status is `pending`; otherwise the Data API then the user, where missing, as above. Only the state `ready` lets the caller go on.

The answer never holds the shared project's id, an account, a member, a database user or what a command printed: the administrator is `the platform's database administrator`. It has no cost of its own.

## Arguments

Free text after the skill name, as `key=value` pairs. All are required except `mode` and `part`.

| Argument | Meaning |
|---|---|
| `sharedProjectId=<id>` | The GCP project of the shared platform, which holds the instance and the administrator. |
| `instance=<name>` | The Cloud SQL instance name (the shared platform uses `aleogr-shared`). |
| `mode=plan\|apply` | `plan` (default) reports and changes nothing; `apply` executes. |
| `part=user` | Only the Data API and the database user; absent, the whole administrator. |

The command checks the arguments itself: pass them as they were given, and never ask for one that is missing.

## Run

Run one of these two commands with the Bash tool, once, with every argument given to this skill, unchanged and in the same order (no argument given: the command alone):

- When the arguments hold `mode=apply`, run exactly:

  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" gcp-cloud-sql_admin-setup <arguments>
  ```

- In every other case (no `mode`, `mode=plan`, or any other value of `mode`), run exactly:

  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/aleogr-db-gcp-cloud-sql" --read-only gcp-cloud-sql_admin-setup <arguments>
  ```

Run it in the foreground, with the Bash tool's `timeout` set to 600000 milliseconds, once: never in the background, and never a second time.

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
  "action": "admin-setup",
  "mode": "plan",
  "status": "failed",
  "resources": [],
  "outputs": {},
  "cost": { "fixed": false, "notes": "nothing was run" },
  "pending": [ { "item": "command", "reason": "failed", "how": "update the plugin aleogr-db-gcp-cloud-sql, then try again" } ]
}
```
