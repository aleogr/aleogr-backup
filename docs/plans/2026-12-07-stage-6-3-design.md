# Stage 6, item 3: the environment `hom`: design

Status: approved by the owner on 2026-12-07; the proofs by hand and the plan of 6.3a come next. Item 3 of stage 6 ([DESIGN.md](../DESIGN.md) section 17), split in three by this design, each with its own plan, pull request and real run:

| Part | What it brings | If it goes wrong |
|---|---|---|
| **6.3a** | a second environment: `hom` in the declaration, and the plan and the apply over two environments (the ground, the services, the database, the addresses, the tenants, the CI secrets of `hom`). Nothing is deployed to `hom`: its services run Google's sample image | `dev` is untouched; what was made in `hom` is made again by one run |
| **6.3b** | the promotion: `project-promote`, the version of `hom` in the declaration, the deploy jobs of `hom` in `ci.yml`, and the deploy workflow that builds a named commit | a promotion is a pull request: reverted by another one |
| **6.3c** | the removal of `hom`, and the read of an environment that is in the cloud and no longer declared | the removal stops where it failed and goes on in the next run, as in stage 6.1c-2 |

## Why

A project has up to three environments ([DESIGN.md](../DESIGN.md) section 6). Only `dev` was built: `dev` is written as a fixed word in the three orchestrators, the declaration refuses any other key, and the four CI secrets are one set per repository (section 18, "One environment per deploy"). `hom` is where a product is tried before production. It is built now, on `pilot`, because the first real project is an identity provider and `prd` will follow the path `hom` opens: a second environment next to the first, and a version that reaches it by a decision and not by every push.

## Goals

- A project runs in `dev` and in `hom` at the same time, each in its own GCP project, with no permission from one to the other.
- A version reaches `hom` only by a pull request the owner merges, and only a version that already ran in `dev`.
- The plan says, for each environment, what exists, and which version `hom` runs.
- `hom` is removed by the same path as `dev`, without touching `dev`.
- A declaration with `dev` only prints, plans and applies exactly as today.

## Not in this item

- `prd`, and anything with a fixed cost (item 4 of stage 6).
- Going back to an older version: a version goes back by promoting a revert.
- Copying data from `dev` to `hom`.
- A person let into one environment only: `project-access` already walks every declared environment, and stays so.
- A project with `hom` and no `dev`.
- The open items of section 18 that this item does not need (the settings a component keeps after it leaves the database, the instance started for a removal of users only, the shared project's id in two outputs).

## What must never happen

- A push to the default branch deploying to `hom` something nobody promoted.
- A run for `hom` changing or removing anything of `dev`, or the reverse.
- An identity of one environment holding a role in the other's GCP project.

## Decided by the owner (2026-12-07)

1. **A promotion is a pull request.** The declaration says which version `hom` runs; the tooling proposes the change; the owner merges; CI deploys. Not a manual button in GitHub (a dashboard, and a new trigger the CI identity refuses), and not a deploy to both on every push (no promotion at all).
2. **`hom` rebuilds from the promoted commit**, inside its own GCP project. Not a copy of the image that ran in `dev`: that needs a permission that crosses environments and a second flow in CI. Accepted trade: the same code, not the same bytes. `prd` is expected to follow the same path; its design may reopen this.

## Approaches considered (Claude's calls)

- **Where the CI secrets of `hom` live.** Chosen: four more repository secrets with their own names, `GCP_HOM_PROJECT_ID`, `GCP_HOM_WIF_PROVIDER`, `GCP_HOM_CI_ACCOUNT` and `GCP_HOM_IMAGE_PATH`; the four of `dev` keep their names, so nothing that runs today changes. Discarded: GitHub environments with scoped secrets (paid in a private repository, and they change the subject of the OIDC token); renaming the secrets of `dev` (a migration of every project for nothing).
- **Where the version of `hom` is written.** Chosen: in the declaration (`environments.hom.version`, a full commit id) and, from it, literally in `ci.yml`, as the region already is. Discarded: a tag (nothing to review, and a trigger the identity refuses); a file of its own (a second source of truth).
- **How the plan sees an environment taken out.** Chosen: one more read. Discarded: guessing it from the names of the CI secrets (an environment whose apply stopped before the secrets would be missed).

## The declaration (6.3a, 6.3b)

- `environments` accepts the keys `dev` and `hom`. `hom` requires `dev`. Each holds its own `tenants`; `hom` may also hold `version` (6.3b), 40 hexadecimal characters, written only by `project-promote`.
- `project-declare environment=hom` adds `"hom": {}`. `tenant=<name>` takes `environment=dev|hom` and keeps `dev` as its default, so today's commands mean the same.
- `address`, `public` and `database` stay keys of a component and hold for every environment: a public component is open in `hom` too, and every confirmation that names addresses names those of both.
- `project-declare environment=dev remove=yes` is refused while `hom` is declared.

## Two environments in the plan and the apply (6.3a)

- Everything by environment exists once per environment, by the names section 1 already gives: the GCP project `aleogr-hom-<project>-<random>` in the folder `hom` (for `pilot`, `tst/hom`), its APIs, its registry, its CI identity `<project>-ci` with the same condition (nothing in it is by environment), its services (same names: the GCP project tells them apart), the database `<project>_hom` in the shared instance with its users and grants, the addresses `<project>-hom.<domain>` and `<tenant>.<project>-hom.<domain>`.
- The provider skills already take `environment=dev|hom|prd`; the work is in `project-plan`, `project-apply` and `project-declare`, where `dev` is a fixed word, and in the carry of a run across commands, which must name the environment it is in.
- The plan prints the rows of an environment once per declared environment, `dev` first. With `dev` only, the output is byte for byte today's.
- The apply finishes `dev` before it starts `hom`; a fault in `hom` never undoes or holds `dev`, and the next run finds `dev` with nothing to do and goes on in `hom`. A run takes the confirmations of today, with no new argument: each names what it covers in both environments, and the announcement of a new GCP project names each.
- A carry written before this stage names no environment and is read as `dev`'s, the only one there was.
- The shared module changes (the carry, the names of the secrets), so the seven plugins are touched in each part.
- `github_variables-set` writes the four `GCP_HOM_*` secrets for `hom`; the row of the secrets compares the names of each environment's four.
- `ci.yml` is not changed by 6.3a: `hom` gets no deploy job until a promotion.

## The promotion (6.3b)

- **`project-promote`**, a new skill of the plugin `aleogr`. It promotes the head of the default branch, and nothing else: it refuses unless the folder is at that head with no change of its own, and unless the latest run of `ci.yml` on a push to the default branch is of that commit and ended in success (otherwise it says to wait for the run, or names the run that failed). It also refuses when `hom` is not declared, when no `hom` service exists (read from the cloud, as the plan reads the services), or when that commit is already the version. So the components at the promoted commit are those of the folder's declaration. It then writes `environments.hom.version` and `ci.yml` in the folder and proposes both in one pull request, by the path `project-apply` already uses. It never deploys.
- **`ci.yml`** gains, per promoted component, a job `deploy-<component>-hom`. It runs only on a push to the default branch in which `ci.yml` itself changed: the job `changes`, which already filters paths, gains an output that is true when `.github/workflows/ci.yml` changed, and the job has `needs: [changes]` and an `if:` on the event, the branch and that output. The triggers of the file stay `pull_request` and `push`, with no `paths:`. It does not wait for the component's check (the commit was checked and deployed in `dev`); it passes the promoted commit as `ref` and the `GCP_HOM_*` secrets. The marker becomes version 3 and carries the commit and the components of `hom`. A declaration without a promoted `hom` writes today's file.
- **What `hom` deploys changes only by a promotion.** The components of the `hom` jobs are those declared at the promotion whose `hom` service exists. A component added later gets its `hom` service from `project-apply` and its `hom` job at the next promotion (its folder does not exist at the older commit). A component removed loses its job at once.
- **`deploy-cloud-run.yml`** gains one optional input, `ref`: validated in the first step as 40 hexadecimal characters, given to the checkout, and used as the image's tag. Without it the workflow does what it does today. Its check (`check.sh`) is changed with it.
- The plan says the version `hom` is declared to run, and `not promoted yet` before the first.

## The removal (6.3c)

- `project-declare environment=hom remove=yes` takes the key `hom` out; the components keep their keys, which `dev` still uses.
- **An environment in the cloud and not declared.** For a declaration with `cloud`, the plan reads the GCP project of each of `dev` and `hom`, declared or not. One found and not declared is an environment taken out, and its removal is proposed under `confirmRemove=env:hom[,<db>]`, in the phases and the order of stage 6.1c-2, on the names of `hom` only: the addresses, the database after its copy, the users, the roles, the four `GCP_HOM_*` secrets, the GCP project. The rule of today, `cloud` with no `environments`, becomes a case of this one.
- The delete shape of a secret accepts the eight names; `github_variables-remove` removes the four of the environment it is given.
- The `hom` jobs leave `ci.yml` in the proposal that follows the removal from the declaration.

## Facts to prove by hand before each plan

| Part | Fact |
|---|---|
| 6.3a | the folder `tst/hom` exists or is made by `gcp_environment-create` as `tst/dev` was; the billing account accepts one more linked project |
| 6.3b | the read of the latest successful run of a workflow on a branch: its exact `gh` shape and the field with the commit |
| 6.3b | a called workflow that checks out another commit still presents the token of the run that called it (`ref` of the default branch, `job_workflow_ref` of the deploy workflow), so the identity's condition passes. It is expected to hold (the token is the run's, not the checkout's). If it cannot be proven without a deploy, it is the first step of the real run; if it fails there is no fallback in this design: the part stops and the way a version reaches `hom` goes back to the owner |
| 6.3c | none known: the reads and writes are those of stage 6.1c-2 |

## Cost

No fixed cost is added. A GCP project, its services scaled to zero, its domain mappings and a database in the shared instance are free or within what `dev` already costs; the images of `hom` are a second copy under the same cleanup policy. `hom` of `pilot` stays after the real runs, as `dev` does: `pilot` is the reference project. The removal is run for real on a disposable project, removed the same day.

## Known limits (to carry to section 18)

- A promotion also runs the checks and the `dev` deploys of every component, because it changes `ci.yml`; they redeploy the head.
- A change of `ci.yml` for another reason redeploys to `hom` the version it already runs.
- The image in `hom` is rebuilt, not the one that ran in `dev`.
- The success of the run does not prove a component was deployed by that very run: an untouched component's deploy is skipped, and its last deploy is an older commit's. `hom` builds every promoted component at the one commit.

## Build and tests

Per part: rules proven by scenarios in the direct mode and unit tests; at most five model scenarios, run once; one final review. The existing scenarios with `dev` only must pass unchanged, except where 6.3c adds the read of `hom` to a plan with `cloud` (a mechanical change of their recorded answers). Fixtures use `aleogr-hom-demo-ab12`.

## Real runs

- 6.3a: on `pilot`: declare `hom`, apply, see `pilot-hom` answer behind the login with the sample image, `dev` unchanged, the plan clean for both.
- 6.3b: on `pilot`: promote, merge, see `hom` run the commit and `/db` answer in `pilot_hom`; a push that touches one component deploys to `dev` only.
- 6.3c: on a disposable project with `dev` and `hom`: remove `hom`, see `dev` whole, then remove the project the same day.

## Left to the builder

- The exact text of the rows of a second environment and of the marker of version 3.
- How `project-promote` shares the proposal's code with `project-apply`.
- How the carry names the environment, keeping a carry written before this stage readable or refused cleanly.
- The order of the versions of the seven plugins.
