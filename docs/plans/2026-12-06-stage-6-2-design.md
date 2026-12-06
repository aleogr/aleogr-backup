# Stage 6, item 2: the grants inside the shared instance: design

Status: approved by the owner on 2026-12-06; the proofs by hand and the plan of 6.2a come next. Item 2 of stage 6 ([DESIGN.md](../DESIGN.md) section 17), split in two by this design, each with its own plan, pull request and real run:

| Part | What it brings | If it goes wrong |
|---|---|---|
| **6.2a** | the way to run SQL: the Data API turned on in the shared instance, the platform's database administrator, and the read of the grants (the plan says what is open, and changes nothing inside the instance) | nothing inside a database was changed; the row of the platform is made again by one run |
| **6.2b** | the writes: a project's database closed to everyone else, each component allowed into its own database and allowed to create its tables, the same grants taken back when a component leaves, and the check that proves it | a grant is given again by one run; no data is touched |

## Why

Two open items of [DESIGN.md](../DESIGN.md) section 18, both left by stage 4c for "the stage that creates the first table":

- **Inside the shared instance, a project's database user can connect to another project's database.** PostgreSQL gives `CONNECT` on every new database to `PUBLIC`.
- **A component's user can create nothing in its own database**: it has no role and no grant.

Both are closed only by SQL statements run inside the instance, and no command of the tooling runs SQL. The first real project is an identity provider: its database holds its users' accounts, so the fence between projects must be there before its first table.

## Goals

- A database made by the tooling is reachable by the users of its own project's components and by the platform's administrator, and by no other project's user.
- A component with `"database": true` can create, change and read its own tables in its project's database.
- No password, no key file and no secret anywhere, as in stage 4c.
- Nothing new for the owner to type: the same `platform-apply confirm=yes` and `project-apply confirm=yes`.
- The rules of [DESIGN.md](../DESIGN.md) section 10.4 hold for SQL as for every other write: a read before each change, each write in one exact shape on the allowlist, and what the tooling does not recognise is `needs attention`.

## Not in this part

- Migrations: how a component's tables are versioned and applied is the component's code, and comes with the first real project. This part gives the component the right to create them.
- A fence between two components of the same project: they share one database and the schema `public`, each owning what it creates. A component that wants another to read its tables grants that itself.
- Hiding names: a user of any project can still read the names of the other databases and roles of the instance (PostgreSQL's catalogs are shared), and can still connect to the database `postgres`, which holds nothing. Both go to section 18 as known limits.
- Narrowing the two IAM connection roles (section 18, "The two connection roles are on the shared project without a condition"): unchanged.
- The environment `hom` and production (items 3 and 4 of stage 6).

**The fence protects against accidents and against a compromised component, not against the owner**: whoever administers the shared project can do anything in the instance ([`PROVIDER-FACTS.md`](../PROVIDER-FACTS.md)).

## Approaches considered

Chosen by the owner on 2026-12-06, on Claude's recommendation.

| | Approach | For | Against |
|---|---|---|---|
| **A (chosen)** | Cloud SQL's Data API: `gcloud sql instances execute-sql`, authenticated by IAM | no password, no new tool, no network opened; it reads as well as writes; each statement is one `gcloud` command of an exact shape, like every other write | a recent feature of Google's: several facts to prove by hand first |
| B | `psql` through the Cloud SQL Auth Proxy | the classic way | two new tools and a process running beside the command; hard outside Cloud Shell (item 7 of stage 6) |
| C | `gcloud sql import sql` of a file put in a bucket | only what already exists | it cannot read before it changes |
| D | each component grants itself at start-up | nothing new on the platform | a component cannot close its database to the others, and the fence would live in each project's code |

Two calls that come with A, also agreed on 2026-12-06:

- **Who runs the statements: a service account of the platform**, which the account running the tooling impersonates. Not the owner's own account as a database user: its e-mail address would become a user name read back by every plan.
- **Where the real runs are made**: `pilot`, which gets its database back and keeps it, and one throwaway project with a database component, which proves that one project cannot enter the other's database and is removed whole the same day.

## How SQL is run

As Google documents it (read on 2026-12-06) and as the nine proofs showed the same day ([`PROVIDER-FACTS.md`](../PROVIDER-FACTS.md), "Seen by hand on 2026-12-06, for stage 6.2"):

- The Data API is off by default and is turned on per instance (`gcloud sql instances patch <instance> --data-api-access=ALLOW_DATA_API`). **Google refuses that patch while the instance is stopped**; on a running instance it is accepted and restarts nothing. The setting is read by `gcloud sql instances describe`, stopped or not.
- `gcloud sql instances execute-sql <instance> --database=<db> --sql=<statement>` sends one request to the Cloud SQL Admin API (`instances.executeSql`); with IAM authentication the statement runs as the caller, who must be an IAM user of the instance. The caller needs `cloudsql.instances.executesql`, which `roles/cloudsql.instanceUser` holds.
- It works only while the instance runs. A request is cancelled after 30 seconds. It is meant for small administrative statements.
- A database role can be given to an IAM user when it is created (`gcloud sql users create … --database-roles=<role>`), with no SQL.

### The platform's database administrator (6.2a)

A new piece of the shared platform ([DESIGN.md](../DESIGN.md) section 6.8), made by a new skill of the db plugin, `gcp-cloud-sql_admin-setup`, and shown as a new row of the platform's plan, `database admin`, right after `copies`:

1. the service account `aleogr-shared-sql-admin` in the shared project (the name in `defaults.json`, beside the instance's), with no key;
2. on the shared project, `roles/cloudsql.instanceUser` for it, without a condition (it logs in and calls the Data API; proof 4 showed it needs nothing else);
3. on that account only, `roles/iam.serviceAccountTokenCreator` for the account that runs the tooling, so that it may impersonate it. As with the login's role ([DESIGN.md](../DESIGN.md) section 6.8), the account is read from `gcloud` and never printed;
4. the Data API turned on in the instance. **Made only while the instance runs** (proof 2);
5. its database user, of the IAM service-account type, with the role `cloudsqlsuperuser`, which owns the databases Cloud SQL creates (proof 5). **Made only while the instance runs.**

Pieces 1 to 3 are made by `platform-apply confirm=yes` with the instance stopped. **Pieces 4 and 5 need the instance running** (changed by proof 2: the design first had piece 4 made with the instance stopped), and the platform never starts it. With the instance stopped the row reads `ready, its database user not read` when the Data API is on, and says in a line that the Data API is off when it is (the setting is read on a stopped instance); both are then made by the first `project-apply` that has the instance running and something to make in a database (it calls `gcp-cloud-sql_admin-setup … part=user mode=apply` before the grants: the Data API first, then the user). A platform whose instance runs gets both from `platform-apply` itself.

**The impersonation is not ready at once**: a new binding of piece 3 took between half a minute and a minute and a half to work (proof 4). A read that is refused for it is `grants not read`, never an error, and the next run reads.

States of the row: `ready` / `none`; `ready, its database user not read` / `none` (instance stopped); `missing` / `create`; `incomplete: <pieces>` / `update`; `needs attention` / `fix by hand` (the account holds a key, a role the tooling did not give, or someone else may impersonate it: counted and said, never changed); `not checked, will be checked after the instance exists`.

Cost: none known. An account, two bindings and a setting of the instance are free, and Google's pricing page names no charge for the Data API (proof 1, read on 2026-12-06: the absence of a price, not a written promise).

### The shapes

Every statement is one `gcloud sql instances execute-sql aleogr-shared --project=<shared id> --database=<db> --impersonate-service-account=<admin> --format=json --sql=<text>`. The exact flags are fixed by proof 3.

- **`gcloud sql instances execute-sql` is refused everywhere by default** in the shared module, as `sql export` and `sql import` are, and by the guard of Claude Code's own commands ([DESIGN.md](../DESIGN.md) section 13.1). It is accepted only when its `--sql` text is, **whole**, one of the fixed texts below.
- **The reads take no name.** Each read is one constant text, the same for every project; the command filters the rows it gets. So nothing a declaration holds can ever reach a read's SQL.
- **The writes are four templates**, each accepted for one skill only. The names put in them are checked twice, by the skill and by the allowlist: the database by the rule of `gcp-cloud-sql_database-create` (`<project>_<environment>`, lower-case letters, digits and `_`), the user by the rule of `gcp-cloud-sql_access-grant` (`<project>-<component>@<project id>.iam`, lower-case letters, digits, `-`, `.` and `@`). Neither can hold a quote, a space or a `;`. Both are written between double quotes.
- **One statement per command.** No `;` inside a text, and no text that starts with `@`: `--sql` would run several statements, or read them from a file (proof 3).
- **The exit code is not the answer** (proof 7). A statement PostgreSQL refuses exits 0 with a `status` and no `results`; a `GRANT` that grants nothing exits 0 with a warning among `messages`. The command reads the JSON: an answer with a `status`, with a message that is not `INFO`, or without `results` is a refusal. And each write is followed by the read, which is what says the grant is there.
- **Google's error text is never printed as it comes**: a refused impersonation names the address of the account that ran the command (proof 4). The command prints its own sentence, and of Google's only a line it recognises.

| Kind | Skill | Text |
|---|---|---|
| read | `gcp-cloud-sql_database-describe` (and the reads of the writing skills) | who owns each database and who holds which privilege on it (from `pg_database`, with the defaults filled in when the list is empty) |
| read | the same, with `--database=<db>` | who holds which privilege on the schema `public` of this database, and who owns it (from `pg_namespace`) |
| write | `gcp-cloud-sql_database-create` | `REVOKE ALL ON DATABASE "<db>" FROM PUBLIC` |
| write | `gcp-cloud-sql_access-grant` | `GRANT CONNECT, TEMPORARY ON DATABASE "<db>" TO "<user>"` |
| write | `gcp-cloud-sql_access-grant` | `GRANT CREATE ON SCHEMA public TO "<user>"` (run in `<db>`) |
| write | `gcp-cloud-sql_access-remove` | `REVOKE ALL ON DATABASE "<db>" FROM "<user>"` and `REVOKE ALL ON SCHEMA public FROM "<user>"` (run in `<db>`) |

The exact text of the two reads is settled in the plan, from the real answers of proof 6: the texts used in the proof (`pg_database` and `pg_namespace` through `aclexplode`, with `acldefault` when the list is empty) gave one row per grantee and privilege, every value as text, and no `rows` key when nothing is returned.

**Why the schema `public`** (Claude's call): a component's tables then work with no setting of the connection, as every migration tool expects. On PostgreSQL 15 and later nobody but the database's owner may create in `public`, so the grant is needed, and it is given per user.

## What a database is, as declared (6.2b)

For the database `<project>_<environment>`:

- its owner is the one Cloud SQL gives (proof 5), and `PUBLIC` holds nothing on it;
- each component declared with `"database": true` has `CONNECT` and `TEMPORARY` on it, and `CREATE` on its schema `public`;
- nobody else holds anything on it, beside its owner and the roles Cloud SQL itself puts there. Proof 6 fixed the list: on the database, its owner, the role `cloudsqlsuperuser`; on its schema `public`, the owner `pg_database_owner`, `cloudsqlsuperuser` with `CREATE` and `USAGE`, and `PUBLIC` with `USAGE` only. The read of every database also lists `postgres`, `cloudsqladmin`, `template0` and `template1`, which are not a project's and are left out.

What differs, and what a run does:

| Read | State of the row `database` | A run |
|---|---|---|
| `PUBLIC` holds `CONNECT` | `open to other projects` / `close` | revokes it, first of all the grants |
| a declared component's user lacks a grant | `<component> cannot use the database` / `grant` | gives what is missing |
| a user of the project whose component is not declared with the database holds a grant | as today: the removal's row, under `confirmRemove` | revokes, then removes the user |
| any other grantee on the database or on its `public` | `needs attention` / `fix by hand`, named in a line | nothing: never revoked |
| the grants could not be read (the administrator is not ready, the Data API refused) | `grants not read` / `none`, with the line `Run /aleogr:platform-plan: the platform's database administrator is not ready.` | nothing; the run ends `pending` |

**The order of `project-apply`** ([DESIGN.md](../DESIGN.md) section 6.4) becomes: the database; **the closing of the database**; the administrator's user when missing; each component's user; **its two grants**; its two connection roles; the settings. The roles and the settings stay last, so the rule of stage 4c still holds for everything made from this part on: with the instance stopped, settings and roles that are right mean that the user, and now the grants, exist. With the instance stopped the grants are not read, and the plan's line says so, as it says of the database today.

**A project made before this part** would read `as declared` while the instance is stopped and be closed only by a plan that reads the instance running. None exists: `pilot` has no database today, and the throwaway project was removed.

**Nothing here starts the instance by itself for a grant alone** when the rest reads right with the instance stopped: the grants are not read then. A missing database, user or role starts it, as today, and the grants are made in that run.

### When a component leaves the database

`gcp-cloud-sql_access-remove part=users` takes back the user's two grants (the two `REVOKE`, when the database still exists) before it deletes the user: PostgreSQL does not drop a role that still holds a privilege (proof 8: Google refuses the delete, and accepts it after the two `REVOKE`). Google's refusal is the same sentence for a grant and for a table owned, with only a count of objects: after the two `REVOKE`, what is still refused is a user that owns something. A user that owns tables is still refused by Google and stays `kept` and `needs attention`, as stage 6.1c-1 says: the tooling never drops a table. When the database itself is removed (it goes before the users), there is nothing to take back.

### The check

`GET /db` of the Go starting point (`db.go`, written by `go_setup database=yes`, [DESIGN.md](../DESIGN.md) section 11.5) proves both goals from inside the service:

- after `SELECT 1`, it opens a transaction, creates a table, and rolls the transaction back: nothing is left. Its answers: `database: ok, tables can be created`; `database: ok, tables cannot be created`;
- a connection that PostgreSQL refuses for lack of the privilege answers `database: refused (this component has no access to this database)`, apart from `database: not reachable (the shared instance may be stopped)`.

A `db.go` already in a repository and unchanged by hand is replaced by the proposal of the next `project-apply`, as generated files are today; one changed by hand is left, with the plan's line.

## Facts to prove by hand before the plan

Cost: the shared instance is started once (about twelve minutes, then about R$ 0.06 an hour) and stopped by the owner at the end. A throwaway database, two throwaway service accounts and their users are made in the shared project and removed the same day. Each fact goes to [`PROVIDER-FACTS.md`](../PROVIDER-FACTS.md). The owner runs each command in Cloud Shell, one at a time.

1. The Data API's price (Google's pricing page), and whether it is generally available. **Before anything is turned on.**
2. Turning it on: the command's answer, whether it works on a stopped instance, whether it restarts a running one, and how `gcloud sql instances describe` shows it.
3. Whether Cloud Shell's `gcloud` has `sql instances execute-sql`, in which track, its flags (`--database`, `--sql`, impersonation, the output format), and how it chooses IAM authentication.
4. The least the administrator needs: `roles/cloudsql.instanceUser` alone, or `roles/cloudsql.client` too; and how long after the `serviceAccountTokenCreator` binding the impersonation works.
5. `gcloud sql users create … --type=cloud_iam_service_account --database-roles=cloudsqlsuperuser`: that the flag exists and what `users list` shows. Who owns a database made by `gcloud sql databases create`. Whether the administrator, as a member of `cloudsqlsuperuser`, may run the `REVOKE` on the database and the `GRANT` on its schema `public`.
6. The real answer of the two reads: its shape for rows, for no row, and the grantees Cloud SQL itself puts on a new database and on its `public`.
7. The answers of a refusal: a statement that PostgreSQL refuses, a database that does not exist, a caller that is not a user of the instance, the Data API off, the instance stopped. And the exit code of each.
8. The fence itself, with two throwaway users: after the `REVOKE`, the one without a grant is refused in the database (and with which error), the one with the grants connects and creates a table. Then `gcloud sql users delete` for a user that only holds grants, and after the two `REVOKE`.
9. Whether a component's account, which already holds `roles/cloudsql.instanceUser`, can call the Data API as itself, and that it gets no more than its own user's rights. Expected: yes and yes; it is written down as a fact of the platform.

A proof that fails changes the design before the plan, and the owner is told: above all 5 (the fallback is a statement that first takes the role of the owner) and 2.

**The nine were made on 2026-12-06**, by the owner in Cloud Shell, and are recorded in [`PROVIDER-FACTS.md`](../PROVIDER-FACTS.md). Proof 5 held, so the fallback is not needed. What they changed here: the Data API is turned on only while the instance runs (2); the allowlist also refuses a text that starts with `@` (3); the answer is read from the JSON and not from the exit code, and Google's error text is not printed (4, 7); the list of Cloud SQL's own grantees (6). The instance ran about a quarter of an hour (about R$ 0.02) and was stopped by the owner; three throwaway service accounts (one stood for the administrator), their users and the database `proof_dev` were removed the same day. **The Data API was left turned on in the shared instance**, the owner told: the last proof needed it on with the instance stopped, and it cannot be turned off there without a start. The real run of 6.2a therefore finds piece 4 made.

## Known limits (to carry to section 18)

- The names of every database and role of the instance are readable by every user of it.
- Every user can connect to the database `postgres`.
- The administrator can do anything in every database; whoever may impersonate it can too. Only the account that ran `platform-apply` may.
- The grants are not read while the instance is stopped.
- Two components of one project share the schema `public`.
- A copy brought back by hand ([DESIGN.md](../DESIGN.md) section 6.4) does not carry the database's grants: the next `project-apply` gives them again.

## Build and tests

- Rules are proven by free tests: scenarios in the direct mode for every state of the tables above and every refusal of proof 7, and unit tests of the allowlist (each text accepted whole, and refused with one character more, a second statement, another skill, a name with a quote).
- The shared module stays byte-identical in the seven plugins.
- Model scenarios, run once after the review: at most two for 6.2a (`platform-plan` with the row missing; `project-plan` with a database `open to other projects`) and three for 6.2b (`project-apply` that closes and grants; one with a grantee that needs attention; one whose grants could not be read).
- One review per part.

## Real runs

**6.2a**, at no cost beyond a start of the instance if the owner wants to see the user made: `platform-plan` shows `database admin` missing; `platform-apply confirm=yes` makes it; `platform-plan` reads `ready`.

**6.2b**, in `pilot` and one throwaway project:

1. `pilot`: `admin` and `status` get `"database": true`; after the merge, one `project-apply confirm=yes` starts the instance and makes everything; `GET /db` of both answers `database: ok, tables can be created`.
2. The throwaway project, with one database component: the same.
3. The fence, by hand: the owner points the throwaway service at `pilot_dev` with one command; its `GET /db` answers `database: refused`; the next plan shows the setting as different and the run puts it back.
4. `pilot`: `status` loses `"database": true`; `confirmRemove` takes back its grants and removes its user and roles; `admin` still answers `ok`.
5. The throwaway project is removed whole (`confirmRemove=env:dev,<db>`), the same day.
6. The instance is left to the night stop, or stopped by the owner. `pilot` keeps its database, with `admin`.

## Left to the builder

- The exact text of the two reads and the parsing of their answers.
- The exact sentences of the new states, in the style of the plan's existing lines.
- Whether the read of the grants is a part of `gcp-cloud-sql_database-describe` or a mode of its own, as long as the plan makes at most one read per database plus one for the instance.
