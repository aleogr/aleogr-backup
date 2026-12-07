# Skill tests

A headless harness that runs the real skills of the seven plugins (`plugins/aleogr`,
`plugins/aleogr-cloud-gcp`, `plugins/aleogr-db-gcp-cloud-sql`,
`plugins/aleogr-dns-cloudflare`, `plugins/aleogr-registry-gcp-artifact-registry`,
`plugins/aleogr-repo-github` and `plugins/aleogr-stack-go`) with `claude -p` (or, in the
direct mode below, their commands, with no model), against a fake `gcloud`, a fake
`gh`, a fake `git`, a fake `go`, a fake `curl` and a fake `sleep`, and checks which calls the skill made and which files it wrote. Nothing is created outside the repository.

```
bash .claude-plugin/tests/run.sh <scenario>
```

It exits 0 when every line of the scenario's `expect.txt` holds. On failure it
prints each failed line, the call log and Claude's output.

Requirements: an authenticated `claude` CLI, bash and coreutils. **Every run
costs model usage.** The model is `sonnet`; override it with `TEST_MODEL`.
Runs with the model are made by hand; no workflow runs them.

## The direct mode: no model

Every skill's logic lives in its plugin's command, `plugins/<plugin>/bin/<plugin>`
(`docs/DESIGN.md` sections 2.2 and 10.4). The same scenarios run against that command
alone, with no model and no cost:

```
RUN_MODE=direct bash .claude-plugin/tests/run.sh <scenario>
bash .claude-plugin/tests/run-direct.sh                  # every scenario, in parallel
bash .claude-plugin/tests/run-direct.sh -s <skill>       # those whose prompt names the skill
bash .claude-plugin/tests/run-direct.sh <s1> <s2>        # named scenarios; -j <n> sets the parallelism
```

`run.sh` in the direct mode reads the scenario's `prompt.txt`, which must be one line
`/<plugin>:<skill> key=value ...` (only its first line with a `random` file, below), splits it as a shell splits words, with no expansion,
and runs `plugins/<plugin>/bin/<plugin> <skill> key=value ...` of this repository, by the
full real path of its executable (as a shell runs the command of its own plugin's folder,
`"${CLAUDE_PLUGIN_ROOT}/bin/<plugin>"`, never a command of that name found on `PATH`), in
the working folder, with `tests/bin` and every plugin's `bin/` first on `PATH`, the same fakes and `responses/`. The command's stdout is the
answer that the `OUTPUT`, `OUTPUT_NOT` and `RESULT_NOT` lines check; its stderr (each
provider command, `+ ` first, printed before it runs) is shown only on a failure. Every
other line of `expect.txt` is checked exactly as with the model. It exits 0 for a pass, 1
for a failure, 2 for bad usage, and **3, printing `NOT CONVERTED <scenario>`**, when the
scenario cannot be run this way.

**A run in more than one command.** When the command's answer ends with a block whose
`status` is `continue` (`docs/DESIGN.md` section 10.4), `run.sh` runs the command of its
`next:` line, as the shell's model will: the line is split with `shlex`, and it must be the
same plugin command, written as the full real path of the executable the harness ran first
(the command prints its own, in double quotes), the same skill, the same arguments and one
`run=<id>`, or the scenario fails (`(the answer says continue, but its next: line is not this command)`). It goes on
while the answer says `continue`, at most eight commands in all; a run still at `continue`
after the eighth fails (`(the run did not end within eight commands)`). The answer that the
`OUTPUT`, `OUTPUT_NOT` and `RESULT_NOT` lines check is the **last** command's stdout; the
call log, the files of the working folder and the stderr shown on a failure are the whole
run's, and a failure lists every command run. Every command must exit 0. The harness unsets
`ALEOGR_RUN_ENDS`, `ALEOGR_STEP_LIMIT`, `ALEOGR_WAIT_CLOCK_LIMIT`,
`ALEOGR_TEST_SLEEP_CLOCK`, `ALEOGR_TEST_RANDOM`, `FAKE_AFTER`, `FAKE_FOLDER`, `FAKE_WAIT_KEY`
and `FAKE_WAIT_SECONDS` before each
command (and sets them only from the scenario's `clock`, `step-limit`, `wait`, `random` and `after/`,
below), so a scenario does
not depend on the shell it is run from. The line `COMMANDS <n>` of `expect.txt` pins the
number of commands the run took (the direct mode only: with the model the loop is the
model's, and the line is not checked).

**The `clock` file.** The fake `sleep` returns at once, so the run's clock does not move and
every existing scenario runs in one command. A scenario that has a file `clock` holding the
one line `sleep-counts` runs with `ALEOGR_TEST_SLEEP_CLOCK=1`, in both modes (with the model,
the commands the model runs inherit it from `claude`): each `sleep <n>` that the fake
logs during a command moves that command's clock by `<n>` seconds (the shared module counts
the `sleep` lines of `FAKE_LOG`, and honours the variable only when `FAKE_LOG` is set, so
only under these fakes; it only adds to the clock, so it can only shorten a run). Thirty
seconds per wait reach the step limit of four minutes after eight waits, so such a scenario
continues over several commands, as a real run would. A `clock` file with any other content
is a bad scenario (exit 2). The loop and the `clock` file are tested on a copy of the
harness with stand-in commands (`unit/test_continue.py`). Eleven scenarios have a `clock`
file. Three are of `platform-apply`: `platform-apply-continue-instance-create` (the instance's
creation cut by the clock in the first command and resumed with `resume=yes` in the second,
with the one-command answer), `platform-apply-continue-instance-resume-missing` (the same,
but the resumed create's own check reads the instance as missing: it creates nothing and
the run ends `failed`, saying the instance may run) and
`platform-apply-continue-instance-commands-limit` (an instance that never leaves its
creation: eight commands, one create and seven resumes, the eighth `pending`);
`platform-apply-continue-instance-carry-lost` is the second command of that run with its
carried file lost. Eight are of `project-apply`: the four of the
`step-limit` file (below), and four, each made from a one-command scenario whose final
answer it pins: `project-apply-continue-start-wait-limit` (the instance's wait over three commands, to
its limit of thirty tries), `project-apply-continue-create-stopped` (the instance started in
the first command and ready in the second), `project-apply-continue-already-starting`
(an instance someone else started, never started by the run) and
`project-apply-continue-after-merge` (the run after a merge: the folder updated, an API
enabled and its wait, the instance started in the first command and ready in the second; the
last answer keeps every line of the first command, the start's sentence and its cost).
`project-apply`'s own wait is bounded by the clock's limit for waits, not by the step limit,
so its commands make thirteen waits each.

**The `step-limit` file.** A scenario that has a file `step-limit` holding one whole number
of seconds from 1 to 240 runs with `ALEOGR_STEP_LIMIT` set to it, in both modes (any other
content is a bad scenario, exit 2). The first step of a command after its plan is never held
by the step limit and every later one is (`docs/DESIGN.md` section 10.4), so a limit of one
second, shorter than any plan, makes every
command of a run make exactly one step: that is how a real run proves the loop without a
wait. A plan of the fakes may take less than a second, so every scenario with a `step-limit`
file has a `wait` file too (below).
`project-apply-continue-step-limit` (as `project-apply-update-then-apply`: the
folder's update, the configure, the last plan, in three commands) and
`project-apply-continue-pull-rewrites` (below) have a `step-limit` file, and pin `COMMANDS 3` and a final
answer that is the one-command run's. `project-apply-continue-addresses` has one too (as
`project-apply-addresses-create`: the mappings, the DNS records, the last plan, in three
commands; the second command's plan reads the mappings as made, so `gcp_address-setup` runs
once in the run). `project-apply-continue-tenants-batches` has one too (as
`project-apply-tenants-batches`, seven missing tenants made five hosts at a time: the first
batch's mappings, its records, the second batch's mappings, its records, the last plan, in
five commands; nothing is made twice and each skill's line is printed once).
`platform-apply-continue-dns` has one too: the login's step,
the DNS step (`gcp_secret-setup`) and the last plan in three commands, the carried file
holding both steps, and the final answer with the sections `Login` and `DNS`.

**The `wait` file.** A scenario that has a file `wait` holding one line `<seconds> <name>`
(seconds from 0.1 to 9.9 with at most one decimal, then a call's name written as a response
file's: `gh_--version`, or `--version` for `gcloud --version`) runs with `FAKE_WAIT_SECONDS`
and `FAKE_WAIT_KEY` set, in both modes (any other content is a bad scenario, exit 2): each
call whose name starts so really waits that long (the real `sleep`, not the fake one, and
nothing is logged for it) before it is logged and answered. It is for a rule about real
time, and only for that: `1.2` on the call that opens every plan puts every command past a
step limit of one second, however fast the fakes are. The file is tested on a copy of the
harness (`unit/test_continue.py`) and the wait on the fake itself (`unit/test_fake_cli.py`,
which also pins that every scenario with a `step-limit` file has one, and that the fake
finds its answer without starting `basename`: one program per response file per call was once most of a run's time).

**The `random` file.** A skill that makes up a random suffix (the `<random>` of a new GCP
project's id) cannot be pinned by a scenario. A scenario that has a file `random` holding one
line of 1 to 12 characters of `a-z` and `0-9` (such as `zz99`) runs with `ALEOGR_TEST_RANDOM`
set to it, in both modes (any other content is a bad scenario, exit 2). The shared module's
random-suffix helper honours it only when `FAKE_LOG` is set (so only under these fakes), and
only for a `<random>` of its own length made of the characters asked: the suffix of a project
id takes it, while the run's id and the names of temporary files, of other lengths, stay
random. In the direct mode such a scenario runs the command of the first line of its
`prompt.txt`: the second line is the model's ("Test run: wherever a random project ID suffix
is needed, use zz99 ..."). `platform-apply-billing-refused`, `platform-apply-empty` and
`platform-apply-empty-login` have one. The aid is tested in `unit/test_writes.py` (ignored
without `FAKE_LOG`, a malformed value ignored) and on the copy of the harness in
`unit/test_continue.py`.

**The folder `after/`: a call that rewrites the working folder.** A real `git pull` brings
the merged declaration into the folder; the fakes print canned text and change no file.
A scenario that has a folder `after/` holds, in `after/<name>/`, files that the fake
`gcloud`, `gh`, `git` and `go` (`bin/fake-cli`) copy over the working folder, dotfiles
included and at the same relative paths, each time a call matching `<name>` is made (after
the call is logged, before its response is printed). `<name>` is written as a response
file's name is: a prefix of the call with spaces written `_` (and `/` for `gh`, `git` and
`go`), `git_`, `gh_` or `go_` first, a `%` standing for one or more of `a-z0-9`; when
several folders match, all are copied, in glob order. So
`after/git_-c_credential.helper=_-c_credential.helper=!gh_auth_git-credential_pull/.aleogr/project.json`
becomes the folder's declaration when `github_checkout-setup` pulls. `run.sh` passes the
folder to the fakes as `FAKE_AFTER` and the working folder as `FAKE_FOLDER`, in both modes;
a scenario without `after/` changes no file, as before (the fake `go`'s
`responses/<prefix>.files/`, below, is the same idea for `go get` and `go mod tidy`, kept as
it is). `project-apply-pull-rewrites-declaration` (the folder behind, the pull bringing one
more topic: the repository is configured with the new topics and the run ends `nothing to
do`; built from the declaration as it was before the pull, the run of 505a827 failed it) and
`project-apply-continue-pull-rewrites` (the same over three commands: the digest of the
carried file is taken after the update, so the second command recalls the first) use it. The
digest taken after the update is also tested by a unit test (`TestDigestAfterTheUpdate` in
`unit/test_project_apply.py`).

"Not converted" means one of: the prompt is not one slash command of a skill (a prompt of
several lines without a `random` file, such as the `harness-selftest*` scenarios); the plugin
has no command; or the command answers 64 because that skill has no module (none is left).
`run-direct.sh` counts those apart, never as failures, and exits 1 only when a scenario
failed. At the end of step 1 it printed `passed 180, failed 0, not converted 493`; at the end
of part 2a of step 2, `passed 357, failed 0, not converted 316`; at the end of part 2b,
`passed 556, failed 0, not converted 117`; at the end of part 3a of step 3 it prints
`passed 635, failed 0, not converted 41` (the 76 scenarios of `project-apply` and the three
`project-apply-continue-*` pass; the 41 are the 35 scenarios of the three orchestrators still
prose and the 6 `harness-selftest*`); after the fixes of its final review, `passed 636`, with
the fourth `project-apply-continue-*`; after task 0 of part 3b, `passed 639`, with
`project-apply-continue-step-limit`, `project-apply-pull-rewrites-declaration` and
`project-apply-continue-pull-rewrites`. At the end of part 3b it prints `passed 680, failed 0,
not converted 6`: every scenario of every skill passes with no model (the 38 of
`platform-plan`, `platform-apply` and `project-access`, three of them the new
`platform-apply-continue-instance-*`, and the new `sql-create-resume`,
`sql-create-resume-refused` and `deploy-setup-env-access-refused` among them); the 6 left are the `harness-selftest*`
scenarios, which test `run.sh` with the model and whose prompts are not a slash command of a
skill. After the fixes of part 3b's final review it prints `passed 681, failed 0, not
converted 6`, with the new `platform-apply-continue-instance-resume-missing`. At the end of
stage 5a-1 (the platform's DNS key) it prints `passed 730, failed 0, not converted 6`: the 19
`secret-*` scenarios of `gcp_secret-describe` and `gcp_secret-setup`, the 16 `zone-describe-*`
of `cloudflare_zone-describe`, and 14 new ones of the platform's orchestrators (the 7
`platform-plan-dns-*`, the 5 `platform-apply-dns-*`, `platform-apply-login-and-dns` and
`platform-apply-continue-dns`, the last over three commands with a `step-limit` file). After
the fixes of stage 5a-1's final review it prints `passed 733, failed 0, not converted 6`, with
`platform-apply-dns-api-wait` (the Secret Manager API enabled by the run answers on the second
try of the secret's step, after one `sleep 30`), `platform-apply-dns-api-not-ready` (it never
answers: five tries, four waits, `pending` with the table of a plan made after the enable) and
`secret-setup-create-api-off` (the setup's own answer to a create refused because the API is
off); `platform-apply-dns-api-off` and `platform-plan-dns-api-off` now pin that the rows of the
database are read as they are, that their skills are not invoked and that no cost line is
printed, and `platform-plan-dns-unreadable` the line of a stored key that could not be checked. At the
end of stage 5a-2 (the addresses) it prints `passed 841, failed 0, not converted 6`: the 15
`project-declare-address-*`, the 10 `address-describe-*` and the 19 `address-setup-*` of the two
address skills, the 24 `record-describe-*` and the 19 `record-add-*` of the two record skills,
and the 21 of the row `addresses`: the 14 `project-plan-addresses-*` (each state of the row,
hosts in different states, the key not stored, refused or unreadable, no shared project, a failed read of
either skill, the services missing, the change not merged), `project-plan-no-address-no-new-reads`
and the 6 of the apply (`project-apply-addresses-create`, `-unconfirmed`, `-one-blocked`,
`-key-not-ready`, `-propose-warns` and `project-apply-continue-addresses`).
`project-plan-addresses-as-declared` is `project-plan-address-declared-same-rows` of the
stage's first task, renamed when the row was built. After the fixes of stage 5a-2's final
review it prints `passed 857, failed 0, not converted 6`. At the end of stage 5b (the tenants
of a project) it prints `passed 925, failed 0, not converted 6`: the 19
`project-declare-tenant-*` and `project-plan-addresses-tenant-as-declared` of its first task
(877), the 12 `address-list-*` of `gcp_address-list` and the 20 `record-list-*` of
`cloudflare_record-list` of its second (909), and the 16 of its third: the tenants in the row
(`project-plan-tenants-as-declared`, `-missing`, `-attention-beside-missing`), what is no longer
declared (the nine `project-plan-not-declared-*`: a mapping only, a record only, both, with no
address declared, the key not stored with and without an address, each list read failing, a
tenant taken out of the declaration) and the apply (`project-apply-tenants-create`,
`-tenants-attention-beside-missing`, `-addresses-attention-beside-missing`,
`-tenants-propose-warns`). After the fixes of stage 5b's final review it prints `passed 934,
failed 0, not converted 6`, with nine new ones: the five refusals of a tenant's name that is not
before the project's own address (`address-setup-invalid-tenant-other-project`,
`-tenant-under-component`, `-tenant-other-environment`, `record-add-invalid-tenant-other-project`
and `-tenant-under-component`: no command runs), a mapping made by hand to a service of another
name (`address-list-foreign-service`, listed with `service` null, and
`project-plan-not-declared-foreign-service`, told like any other that is not declared), and
seven missing tenants made in two batches of at most five hosts
(`project-apply-tenants-batches`, in one command, the order of the creates and of the `POST`s
pinned, and `project-apply-continue-tenants-batches`, the same over five commands).
`address-list-bad-service` now pins that such a mapping is listed and not a failed read; the
last line of `project-plan-addresses-mixed` and of
`project-plan-tenants-attention-beside-missing` says that `project-apply` makes what is missing
of the row and that the rest is the owner's; and every scenario that pinned
`Not declared any more` pins `Not declared, still there`. One more came with the fix after
the real run of stage 5b (`go-setup-database-existing-changed-main-with-route`: 935).

At the end of stage 5c (a component open to the public) it prints `passed 991, failed 0, not
converted 6`, with 56 new ones: the nine `project-declare-public-*` of its first task (the key
written, taken away, unchanged, a bad value, no environment; 944); of its second, the seven
`deploy-describe-public-*` and `-open-*` (open as declared, closed, half open, a public member,
open and not declared, an open service read without `public`, a name that is not a
component), the seventeen of `gcp_deploy-setup` (the ten `deploy-setup-public-*`: the opening with the confirmation, the
question without it, a missing service created closed and opened, one half open or with a
public member closed whole, no access granted on an open service;
`deploy-setup-confirm-without-public`; and the six `deploy-setup-close-only*`, the security pass
alone in both modes) and the five `address-setup-public-*` (the login on, exactly open, half
open, the agent still bound, a service not in the list; 973); and the eighteen of its third:
the five `project-plan-public-*` (open as declared, closed, with no address, the key taken
away in the folder, and the line of what is no longer declared, after which nothing is
offered), the eleven `project-apply-public-*` (the opening with `confirmPublic`, the run
without it, a wrong name, a confirmation the plan does not need, the proposal's warning, and
the six of the close at once: made, before a merge that waits, already done, failing, not
confirmed, the project not readable) and the two `project-access-public-*`. Five of them are
also the model scenarios of the stage, run once with a model after its review
(`project-plan-public-as-declared`, `project-plan-public-orphan-nothing-offered`,
`project-apply-public-unconfirmed`, `project-apply-public-open`,
`project-apply-public-close-at-once`). The fixes after the review of the stage brought six more (`passed 997`): `project-apply-public-unconfirmed-closes` (a confirmed run without `confirmPublic` opens nothing and still runs the security pass, which closes a service opened by mistake; `project-apply-public-unconfirmed` now pins the same pass closing nothing), `project-apply-public-close-by-visibility` (the close at once under `confirmVisibility` alone, before the refusal of a confirmation the plan does not need), `project-apply-public-close-no-project` (the GCP project not found: nothing closed, said in one line, the proposal not held), `project-plan-public-removed` and `project-apply-public-removed-propose` (a public component the folder no longer has: the plan's line for the owner, and the proposal's sentence in the answer and in the pull request), and `project-apply-public-address-propose-warns` (an address given to a component that is already public). The ten `project-plan-not-declared-*` now pin the end of
their first line, `For the owner, in a terminal: nothing here is run or offered by Claude Code.`
Every scenario written before the stage passes otherwise unchanged: without `public=` the cloud
skills run the same commands and print the same block.

**The scenarios of stage 6.1a** (the first removals; `passed 1100, failed 0, not converted 8`: the six of before and the two below). The three removing skills:
the `record-remove-*` (31), `address-remove-*` (27) and `access-remove-*` (28), each state of a
host or of a service in both modes, each refusal of an argument, the read after a delete, and
that what is not the tooling's is never deleted. The orchestrator: the
`project-apply-remove-*` (the removal typed with `confirmRemove`, the run without it, a name
that is not exactly the plan's, a confirmation the plan does not need, two hosts, a record
changed between the plan and the removal), `project-plan-not-declared-tenant-removed` and the
other `project-plan-not-declared-*`, which now also answer the two removing skills in
`mode=plan`, the `project-access-remove*`, and the scenarios of the settings file of Claude
Code (`project-plan-settings-missing`, `project-plan-settings-other`,
`project-apply-settings-propose`, `project-apply-settings-other-propose`,
`project-apply-settings-birth`; the file `no-settings`, below). Five of them are also written
for a model (`project-apply-remove-unconfirmed`, `project-apply-remove-typed`,
`project-plan-remove-asked-plainly`, `project-apply-remove-yes-in-words`,
`project-access-remove`): in the direct mode the three whose prompt is a command prove the
command, not the guard nor the shell, and the two whose prompt is in plain words
(`project-plan-remove-asked-plainly`, `project-apply-remove-yes-in-words`) are not converted:
only a model runs them, with the guard live. Proven by unit tests only, with no scenario: a removal that continues in a `next:`
command, and one of more than five hosts.

**The scenarios of stage 6.1b** (the removal of a component; `passed 1154, failed 0, not converted 8`: the eight of before). The two new skills of
`aleogr-cloud-gcp`: the `deploy-list-*` (8: the tooling's services, one labelled for another
environment or without its component's label, one that is not the tooling's and open, its policy unread, an empty project, a failed read,
an answer that is not a list, a bad argument) and the `deploy-remove-*` (20: each state of a
service and of an account in both modes, an account kept with a database setting, with a role on
the shared project, with that project's policy unread or not given (in `mode=apply`, never removed without it), an account with another member or that another service runs as,
a delete that fails, a read that fails, a service open, not the tooling's or with a public member,
an account left by an earlier run (removed with the shared project's policy, kept without it), a
second run with nothing left, and the refusals of an argument). The `go-setup-remove-*` (9) of `go_setup remove=yes`: every file
still generated, one changed (it stays, and the folder with it), the code of the owner, a database
component, a module of another path, another version, nothing there, the plan, a bad argument. The
orchestrator: the five `project-declare-component-remove*` (the removal, the last component, the
holder of the project's address with tenants, a component not declared, a setting beside it); the
four `project-plan-undeclared-*` (a service of the tooling's to remove, one open, one that is not
the tooling's, a list that fails); `project-apply-close-undeclared` (an open service no longer
declared closed at once); `project-access-remove-undeclared`; and `gh-pr-open-deleted-file` (a
deleted path proposed and staged). Five of them are also written for a model
(`project-apply-remove-component-typed`, `project-apply-remove-waiting`,
`project-apply-several-commands-text`, `project-apply-close-removed-public`,
`project-access-remove-undeclared`): in the direct mode they prove the commands, not the guard
nor the shells. 136 scenarios written before the stage gained the answer of the list of services
(`run_services_list.txt`), which every plan with services now reads; six changed their pinned
lines: `project-plan-public-removed` and `project-apply-public-removed-propose` (a public component
taken out is now closed at once), `project-apply-remove-invalid` (`confirmRemove` may name
components), `project-access-remove` (the list read first),
`project-declare-tenant-remove-no` and `project-declare-tenant-remove-without-tenant` (the
sentences of `remove`, which now also takes a component out). The final review of the stage added
`deploy-remove-no-shared`, `deploy-remove-account-in-use` and
`project-apply-component-renamed-in-place` (a component renamed in place keeps its folder: none of
its files is removed); the `deploy-remove-*` that remove an account gained the shared project and
the list of the services (`run_services_list.txt`), and `project-plan-public-removed` the field
`files` of `componentsRemoved`.

**The scenarios of stage 6.1c-1** (what a database component leaves, its images and the
database; `passed 1194, failed 0, not converted 8`: the eight of before). The four new skills:
the `copies-setup-*` (7: the bucket missing, in a plan and made, as declared, another member,
Google's four `legacy…` bindings alone accepted, a binding refused right after the creation and
retried, a bucket of another project with object versioning on); the `sql-access-remove-*` of `gcp-cloud-sql_access-remove` (9; named so because
`access-remove-*` are `gcp_access-remove`'s: the roles held, one held, none, the plan; the users
on a stopped instance, present, absent, of another type, a delete refused and the user kept); the
`database-remove-*` (6: the instance stopped, the database absent, removed with its copy, a copy
that fails and the database kept, the bucket not ready, the plan); the `images-remove-*` (3: an
image present, absent, the list of the images no declared component has). `gcp_deploy-list`:
`deploy-list-accounts`; `gcp_deploy-remove`: `deploy-remove-account-without-service` (an account
whose service is gone, removed once `usersGone` names it). The platform: `platform-plan-copies-*`
(missing, as declared, needs attention) and `platform-apply-copies-*` (missing, made with its two
bindings; needs attention, never made). The plan: `project-plan-database-off` (the instance
running: the lines of a declared component's database access and of the database),
`-database-off-stopped` (the evidence, `if it exists`, the start's line) and
`-database-off-no-evidence` (the instance stopped and no role left: nothing proposed, nothing
started). The run: `project-apply-remove-database-typed` (`confirmRemove=old,demo_dev` typed, the
instance stopped: the night stop read, the start, the copy before the delete, the restore lines),
`-database-waiting` (no `confirmRemove`: `pending` with the database's name in the command),
`-database-copy-failed` (nothing deleted, `failed`), `-database-access` (a declared component's
roles and user) and `-database-night-stop-missing` (no start, nothing that needs the instance
removed). Four of them are also written for a model (`project-plan-database-off`,
`project-apply-remove-database-typed`, `-waiting` and `-copy-failed`): in the direct mode they
prove the commands, not the guard nor the shells. Scenarios written before the stage that changed:
every platform scenario whose plan finds the instance existing now reads the bucket (its fixtures,
with a fictitious instance account), and `platform-apply-dns-api-off` and
`platform-apply-continue-instance-resume-missing` their counts of reads of the instance; the
`deploy-remove-*` that keep a database component's account say `The account of <c> stays until
its database user is removed.` (and `deploy-remove-account-left` passes `usersGone`); seven
`project-plan-*` and `project-apply-remove-waiting` pin that the shared project is now read once
for every declaration with components (step 12a), or the list of the accounts of the GCP
project; and
`project-apply-remove-invalid` pins the sentence of `confirmRemove`, which may now name a
database.

**The scenarios of stage 6.1c-2** (an environment's ground; `passed 1244, failed 0, not
converted 8`: the eight of before; 50 new ones, three of them from the stage's review). The two new skills: the `variables-remove-*` of
`github_variables-remove` (7: the four secrets present, two present, none, the plan, a fifth
secret untouched, a delete refused, the list unreadable) and the `environment-remove-*` of
`gcp_environment-remove` (17: removable in a plan, removed, one scenario per kind of finding (a
label, an API, a bucket, a service, an account, an image repository, a pool, a provider), two
findings in one answer, a role on the shared project, no `sharedProjectId`, a project already
being deleted, the delete refused, an API off and its read not made, an id of another form
refused). The declaration: `project-declare-environment-remove` (tenants, a database component
and a public component with an address: the answer names what left), `-with-tenants`,
`-database`, `-public`, `-nothing` (not declared: nothing to do) and `-with-argument` (another
argument beside the two: refused). The plan, `project-plan-environment-out-*` (9): `-found`
(everything still there: one row, `removes` `env:dev` and the database), `-nothing` (no GCP
project and no secret: the plan of a declaration with no environment, with two reads more),
`-secrets-only` (the project gone, two secrets left), `-blocked` (a bucket: the project needs
attention, the rest is still removed), `-kept` (a role of another kind on the shared project),
`-read-fails` (a read of the check fails: the plan ends `failed`, nothing proposed),
`-two-projects` (the labels find two: `failed`), `-record-alone` (no mapping left and a DNS
record still there: read and removed under `env:dev`) and `-not-merged-open` (before the merge: nothing
removed, `closes` with the open service). The run, `project-apply-remove-environment-*` (11):
`-typed` (`confirmRemove=env:dev,demo_dev` typed, the instance stopped: the records, the mapping,
the night stop read, the start, the copy before the delete, the user, the roles (last of the
database's pieces, since the stage's review: they are the evidence the next plan reads), the four
secrets, then the GCP project, the `undelete` line), `-start-halts` (the same and the start is
refused: the addresses go, and no role, no secret and no project; the closing plan still reads
the roles and proposes the database, the users and the start again), `-running` (the same with the instance
running: no start), `-waiting` (no `confirmRemove`: `pending`, the exact command), `-not-exact`
(`confirmRemove=env:dev` when the plan also removes the database: `failed`), `-blocked` (a bucket
in the project: everything else removed, the project kept, its line), `-secret-refused` (GitHub
refuses a secret: the project is not given to the skill that deletes it), `-open` (after the
merge, `confirm=yes` only: the open service closed at once, then `pending`), `-proposed-open`
(before the merge: closed at once, then the proposal), `-open-read-fails` (a read of the
project's check fails with a service open: closed at once, then the run ends on the failure)
and `-continue` (a step limit of one
second: six commands, nothing removed twice). Four of them are also written for a model
(`project-apply-remove-environment-typed`, `-waiting`, `-blocked` and
`project-declare-environment-remove`): in the direct mode they prove the commands, not the guard
nor the shells; they are run once with a model, by hand, after the stage's review. Scenarios
written before the stage that changed: `project-apply-remove-invalid` (the sentence of
`confirmRemove`, which may now name an environment), `project-declare-component-remove-last` (the
last component is never removed: the sentence no longer points at part 6.1c) and
`project-declare-tenant-remove-without-tenant` (its prompt is now `remove=yes` alone, since
`environment=dev remove=yes` takes the environment out; the sentence names the three uses of
`remove`).

**The scenarios of stage 6.2a** (the way to run SQL and the read of the grants; `passed 1291, failed 0, not
converted 8`: the eight of before). The new skill `gcp-cloud-sql_admin-setup`, the `admin-setup-*`
(18: the administrator missing in a plan, made with the instance stopped, three writes, and
running, five; a binding retried; the SQL read refused after a new permission, then answered, and
still refused, which is `updated` and never `failed`; ready, stopped and running, with the Data
API off; incomplete; a key, another role, another member, a user that is not a member or is
built-in; a statement refused with exit 0; no account). Every one pins that nothing is deleted,
no binding removed, no key made, and no `--sql` run but the first read, and that the answer holds
no `@`, no shared id and no account. The `database-describe-grants-*` (12: a new database, open,
as PostgreSQL makes it; as the tooling makes it; one account lacking `CREATE`; another grantee,
another owner, `PUBLIC` creating in the schema, no row at all; the administrator not ready, with
a fictitious address planted in Google's error and pinned absent; the Data API off; a statement
refused; the second read failing; a person's address as a grantee, never printed). The answer file of a SQL read is chosen by its database, which
comes before the text in the command: `sql_instances_execute-sql_<instance>_--project=<id>_--database=<db>.txt`.
The 21 older scenarios whose instance runs and whose database exists gained the two answers. The
orchestrators: the `platform-plan-admin-*` (8) and `platform-apply-admin-*` (4: made stopped and
running, attention alone, attention with the copies missing), with the row `database admin` and
the administrator's answers added to every older `platform-plan-*` and `platform-apply-*`; and the
`project-plan-database-grants-*` (5: open, a component that cannot use it, attention, not read, as
made). Two are also written for a model: `platform-plan-admin-missing` and
`project-plan-database-grants-open`.

**The scenarios of stage 6.2b** (the fence between the projects' databases; `passed 1350, failed 0,
not converted 8`: the eight of before; 59 new; `passed 1352` with the two of the fixes of its review,
`project-apply-database-admin-not-made-stopped`, where the instance is never started, and
`go-setup-db-changed-test-earlier`). The administrator's `admin-setup-part-user-*` (8:
ready, with no write; the user made; the Data API and the user made; the account missing, a role
missing and needs attention, each `blocked` with no write; the instance stopped, `pending`; the
SQL read still refused, which stays `ready, its database user not read`). The read's
`database-describe-grants-*` gained four (a component's user that may pass a privilege on; a
`leaving` user; a `leaving` user beside a stranger; a row without the column `grantable`,
`unreadable`). The three writers: `database-create-close-*` (9: a new database closed; found open;
found closed, with no judgement of the administrator; the plan of an open one; the gate at
`needs attention` and at `ready, its database user not read`, no `--sql` run but the reads; the
`REVOKE` refused with exit 0; still open after it; the read refused), `sql-access-grant-grants-*`
(10: nothing held, the two `GRANT` then the roles, in that order; `CONNECT` only; `CREATE` only;
everything held, no `GRANT` and no gate; the warning `01007`, `pending` with no role given; the
gate; the database absent; a user that may pass a privilege on, `blocked`; an account of another
project, refused before any command; the plan) and `sql-access-remove-revoke-*` (8: both held,
the two `REVOKE`, the reads, then the delete; the database only; nothing held, the delete alone
with no gate; the database absent; the gate, the user `kept` and never deleted; still held after
the `REVOKE`; a user that owns a table, `kept` as before; the plan). The check of `go_setup`:
`go-setup-db-*` (5: an earlier check in a plan and in an apply, both files written again; one
changed by hand, left with its line; the current one, nothing; `remove=yes` of an earlier one).
The orchestrator: `project-plan-database-*` (7: `open`, `cannot-use`, `open-and-cannot`,
`attention`, `attention-and-open`, `grants-not-read-again` and `stopped`) and
`project-apply-database-*` (7: `close-and-grant`, the order of the five skills; `grant-only`;
`admin-not-ready`, `pending` with no database, user or SQL write; `admin-makes-user`;
`attention-untouched`, the stranger's grant in no command; `grants-not-read`, which changes
nothing; `from-nothing`, the instance started and the whole order) and
`project-apply-remove-component-grants` (the two `REVOKE` before the delete). The answer of a SQL
read gained the column `grantable` (`false`) in every existing scenario, and the 6.2a scenarios
`project-plan-database-grants-*` gained the row's new state; the existing scenarios of the three
writers whose instance runs gained the answers of the reads, as made. Three are also written for
a model: `project-apply-database-close-and-grant`, `project-apply-database-attention-untouched`
and `project-apply-database-grants-not-read`; they are run once with a model, by hand, after the
stage's review.

**The guard is not run by the direct mode.** The plugin `aleogr` has three hooks
(`hooks/hooks.json`, over `scripts/guard.py`; `docs/DESIGN.md` section 13.1), which Claude
Code runs, not a plugin's command: the direct mode runs no hook, and the guard's rules are
the unit tests of `test_guard.py`. With the model the seven plugins are given by folder
(`--plugin-dir`), so the guard is live: a prompt's confirmation (`confirm=yes`,
`confirmRemove=…`) passes because it is in the prompt as typed, and a scenario whose prompt
asks in plain words is refused by the guard when the model adds a confirmation by itself. The
guard keeps the last prompt of a session in the folder `aleogr-guard-<uid>` of the system's
temporary folder; no variable of the environment turns it off.

**The project scenarios with an address.** `project-plan` and `project-apply` read the domain
of `defaults.json`, so the hosts of their scenarios are under the real domain of the defaults
(`demo-dev.<that domain>`, `demo-api-dev.<that domain>`), as the platform scenarios' zone is
(below). Such a scenario holds, beside the responses of a project as declared: the shared
project's three reads (`projects_list_--filter=labels.aleogr-project=shared.txt`,
`projects_describe_aleogr-shared-ab12_--format=json.txt`,
`services_list_--enabled_--project=aleogr-shared-ab12.txt`), the key
(`secrets_versions_access_latest_--secret=cloudflare-dns_--project=aleogr-shared-ab12.txt`), the
zone, one `beta_run_domain-mappings_describe_--domain=<host>.txt` per host (`.txt.exit1` with
`NOT_FOUND` for a host with no mapping) and one records' read per host. In an apply, a mapping's
read after its create is a state response
(`beta_run_domain-mappings_describe_--domain=<host>+after+beta_run_domain-mappings_create_--service=<service>.txt`),
and a name's records are numbered files (`.1.txt`, `.2.txt`, ...: one per read of that name in
the run, the plans' reads included, the last one repeated), because the key of a `POST` is too
long for a `+after+` name. Never give such a scenario a `default.txt`. Each one pins that no
mapping is deleted or changed, that no method but `GET` and the one `POST` is used, that
nothing waits, and that neither the key, the zone's id nor the shared project's id is in the
answer's block. A declaration with no address must not reach any of this:
`project-plan-no-address-no-new-reads` is `project-plan-services-as-declared` with those
lines added, and the scenarios written before the addresses pass unchanged, but for the one
read below. That the DNS
plugin's command is not asked for its suite without an address is a unit test
(`TestSuites` of `unit/test_project_plan.py` and `unit/test_project_apply.py`, with
`helpers.run_with_other_suite(..., commands=...)`).

**The two reads of what is no longer declared (stage 5b).** Every plan of a project with an
environment and components whose services have no action runs `gcloud beta run domain-mappings
list --region=<region> --project=<id> --format=json`, with or without an address declared, and,
with an address declared and the key ready (or, without an address, when that list found a
mapping, or for an environment taken out whose GCP project is found), the read of the records marked with the project. So such a scenario holds
`responses/beta_run_domain-mappings_list.txt` (`[]` where nothing is to be told; a JSON list of
mappings, as `address-list-two` has, otherwise) and, when the records are read,
`curl_..._zones_<zone id>_dns_records?comment.exact=aleogr:demo&per_page=100.txt` (a `result`
list and its `result_info`; the name holds `?`, `:` and `&` as they are). Without the first
file the fake prints nothing with exit 0, which the skill takes as a failed read, never as an
empty list: the plan then prints `What is no longer declared could not be read: ...` under its
table and nothing else changes, so a scenario that lacks the file still passes unless it pins
that text. An apply plans two or three times and reads both each time: a list that must answer
otherwise after a create is a state response (`beta_run_domain-mappings_list+after+beta_run_domain-mappings_create_--service=<service>.txt`),
and the records' read is numbered (`.1.txt`, `.2.txt`: one per plan). The record skill reads the
key and the zone itself, so a plan with an address reads the secret twice and the zone twice.
`project-plan-no-address-no-new-reads` pins the one read and that nothing else is new for a
declaration with no address.

**The platform scenarios and the DNS key.** `platform-plan` and `platform-apply` read
`defaults.json`, so their scenarios ask for the real domain of the defaults (the response of
the zone's read is named `curl_..._zones?name=<that domain>.txt`); every other fixture uses
`example.dev`. A platform scenario whose shared project exists holds four responses that make
the row `dns` `ready` (`secrets_describe.txt`, `secrets_versions_list.txt`,
`secrets_versions_access_latest_--secret=cloudflare-dns_--project=<id>.txt`, which holds the
only key a fixture may hold, `fixture-key-000000000000000000000000`, and the `curl` response),
and `secretmanager.googleapis.com` among its enabled services. Never give such a scenario a
`default.txt`: it would answer `curl` and the read of the secret too. The harness puts every
plugin's `bin/` on the `PATH`, so a scenario cannot show a plugin that is not installed: that
the platform's orchestrators end with the fixed sentence when `aleogr-dns-cloudflare` is
missing is a unit test (`helpers.run_without_plugin`, in `unit/test_platform_plan.py` and
`unit/test_platform_apply.py`).

A scenario of a command that writes runs in the scenario's working folder, a copy of its
`files/`, so the `FILE`, `SAME_FILE`, `NO_FILE` and `FILE_NOT` lines check what the command
wrote there. A command that refuses a read or a write it does not allow (a bug of the
command) prints a `failed` result and exits 70, which the direct mode reports as a failure.

**Unit tests**, with the standard library's `unittest`, cover the commands' rules without a
provider (the declaration's rules, each row's states, the arguments of each skill), that the
copies of `aleogr_common.py` are byte-identical, that the read-only runner refuses every
command that is not a read before running it, that the writing runner accepts only each
skill's own write shapes and that the refusals of Google Cloud hold for every skill
(`test_writes.py`), each cost gate (absent, with another value, and no write built then), how
each waiting skill ends when the eight-minute budget is spent, that an argument given twice,
a refused command, the run's time limit and an unexpected error still end with a `failed` result
(`test_refusals.py`), what each skill that creates something says when its run is aborted after
the create, and that every
script parses as Python 3.9; and, for the key of the DNS provider (`test_key.py`,
`test_cloudflare_zone_describe.py`, `test_gcp_secret_*.py`, `test_platform_*.py`), that it is
in no `+` line, output, result, error or exception text whatever `curl` or `gcloud` answers,
that only the DNS plugin's command may read a secret's value or run `curl`, that no skill
adds, reads back or removes a version, and the section `DNS` of `platform-apply` word for word
(1236 tests at the end of stage 5a-1, 1288 after the fixes of its final review); and, for
the addresses (`test_address_shapes.py`, `test_gcp_address_*.py`, `test_cloudflare_record_*.py`,
`TestAddresses` of `test_project_plan.py` and of `test_project_apply.py`), each refusal of the
new shapes and the golden command of each of the two writes, each state of a host and of the
row `addresses`, that a result of `gcp_address-setup` is read host by host whatever its status,
and that a declaration with no address asks nothing of the DNS plugin (1524 tests at the end of
stage 5a-2, 1555 after the fixes of its final review); and, for the tenants
(`test_tenants.py`, `test_gcp_address_list.py`, `test_cloudflare_record_list.py`, `TestTenants`
and `TestNotDeclared` of `test_project_plan.py`, the tests of `TestAddresses` of
`test_project_apply.py` under "stage 5b"), the rules of `tenants`, the rule of names of one or
two labels and each guard's refusals with the golden commands proven again for a two-label
host, the two list skills (a failed read never an empty list, the key in no output), the
tenants' hosts in the row and in the block, what is no longer declared in each case (a mapping,
a record, both, with and without an address, the key not ready, the DNS plugin not installed,
each read failing) and that it changes no row, no status and not `nothing to do`, that a host
that needs attention is never given to a write skill for any pair of states while a missing
one beside it is made, the check right before each of the two calls, and that the sentence of
an address that needs attention is printed once (1694 tests at the end of stage 5b; 1708
after the fixes of its final review: a tenant's name only before the project's own address in
both guards and the four skills, the plan's last line for a row that is both the owner's and
`project-apply`'s, a mapping listed with `service` null, and the batches of five hosts of
`project-apply`, `TestAddressBatches`); and, for a component open to the public (the golden
command of the opening and its refusals in `test_writes.py`, the classes `TestPublic*`,
`TestCloseOnly`, `TestTheOpeningCommand` and `TestWithoutPublic` of the three cloud skills'
tests, `TestPublic*` and `TestCloseAtOnce` of `test_project_plan.py`, `test_project_apply.py`
and `test_project_access.py`, and the tests of `public` in `test_project_declare.py`), the key
`public` and its rules, the one shape of an open service and each shape in between, that the
opening is built only for a component of `public` and run only under `confirmPublic`, that
the security pass never opens and still removes a public member, that `closeOnly=yes` runs nothing but the pass, that
without `public` each cloud skill is what it was, the plan's lines and addresses, the gate of
`confirmPublic` (absent, another name, with the gated call not made), the proposal's
sentences within the note's limit, and the close at once with each of its stops; and, since the fixes after its review, the close
under each confirmation, the security pass before the question of an opening, the line of a
GCP project not found, the line and the proposal's sentence of a public component the folder
no longer has, and the warning of an address given to a public component (1853 tests at the
end of stage 5c); and, for the guard and the first removals (`test_guard.py`: every line of
rule 1 refused and its harmless neighbour passed, the splits of a line, a confirmation typed,
not typed, with another value or as the beginning of a longer one, the kept prompt and its
private folder, and the script end to end by its standard input, for both hooks; the golden
commands of the three removals and their refusals under another skill or in another shape, in
`test_writes.py` and `test_refusals.py`; `test_cloudflare_record_remove.py`,
`test_gcp_address_remove.py` and `test_gcp_access_remove.py`; `TestRemovals` and
`TestSettingsFile` of `test_project_plan.py`, the removal's classes of `test_project_apply.py`,
among them `TestRemovalAcrossCommands`, `TestRemove` of `test_project_access.py`, and the
birth's commit with the settings file in `test_github_checkout_setup.py`), the three classes of
a host that is no longer declared, the gate of `confirmRemove` (absent, another name, with no
removing skill called), the record before the mapping, each host by itself, and that a host
that is not to remove never reaches a removing skill (2105 tests at the end of the build of
stage 6.1a; 2120 after the fixes of the guard that followed its review: a removing skill in
`mode=apply` only when the owner asked for it, a plugin's command read only as the first word
of its command, the folder of the kept prompts refused to Bash and to the tools that write a
file); and, for the removal of a component (`test_gcp_deploy_list.py`,
`test_gcp_deploy_remove.py`, `test_go_setup_remove.py`, `test_project_apply_components.py`; the
two deletes of `gcp_deploy-remove` and the removal of a file, their golden commands and their
refusals under another skill or in another shape, in `test_writes.py` and `test_refusals.py`; the
step 13e of `test_project_plan.py`; the close of the undeclared in `test_project_apply.py` and
`test_gcp_deploy_setup.py`; `test_project_access.py`, `test_tenants.py` and
`test_github_pull_request_open.py`), 2264 tests at the end of the build of stage 6.1b; and, for
what a database component leaves, its images and the database
(`test_gcp_cloud_sql_copies_setup.py`, `test_gcp_cloud_sql_access_remove.py`,
`test_gcp_cloud_sql_database_remove.py`, `test_gcp_artifact_registry_images_remove.py`,
`test_project_apply_database_removal.py`; the new shapes, their golden commands and their refusals
under another skill or in another shape, in `test_writes.py` and `test_refusals.py`; `accounts` in
`test_gcp_deploy_list.py` and `usersGone` in `test_gcp_deploy_remove.py`; the row `copies` in
`test_platform_plan.py` and `test_platform_apply.py`; step 13f, `TestLeftovers`, of
`test_project_plan.py`), 2439 tests at the end of the build of stage 6.1c-1 (with the fixes of its review); and,
for an environment's ground (`test_github_variables_remove.py`, `test_gcp_environment_remove.py`,
`test_project_plan_environment_out.py`, `test_project_apply_environment_removal.py`, with one test
per piece that holds the GCP project; the two new shapes, their golden commands and their
refusals under another skill or in another shape, and the reads of the project's check pinned
with their write neighbours, in `test_writes.py` and `test_refusals.py`; `TestEnvironmentRemoval`
of `test_tenants.py`, for `project-declare environment=dev remove=yes`; `confirmRemove` with an
environment in `test_project_apply.py`), 2668 tests at the end of stage 6.1c-2, with the fixes
of its review (the roles removed last, `TestTheRolesGoLast`, and the evidence of a stopped
instance, `TestTheEvidence`); and, for the way to run SQL and the read of the grants
(`test_gcp_cloud_sql_admin_setup.py`; the three guarded reads, the refusal of `execute-sql` in any
other shape and the administrator's five writes in `test_refusals.py` and `test_writes.py`;
`sql_answer`, one test per fixed word, in `test_common.py`; the guard's new word in
`test_guard.py`; the judgement of the grants in `test_gcp_cloud_sql_database_describe.py`; the row
`database admin` in `test_platform_plan.py` and `test_platform_apply.py`; the lines of the grants
in `test_project_plan.py`), 2855 tests at the end of the build of stage 6.2a; and, for the fence
between the projects' databases (the five SQL writes as golden commands, each accepted for its
skill and refused for every other, as a read, by `always_refused` and in every other shape or with
a name of another project or environment, in `test_refusals.py` and `test_writes.py`; `sql_done`
in `test_common.py`; `admin_state` and `part=user` in `test_gcp_cloud_sql_admin_setup.py`;
`grantable` and `leaving` in `test_gcp_cloud_sql_database_describe.py`; the order of the three
writers' commands, the gate before any SQL write, the roles held back and a user that holds
something never deleted in `test_gcp_cloud_sql_grants.py`, over the answers of
`sql_fixtures.py`; the four states of the check's files in `test_go_setup.py` and
`test_go_setup_remove.py`; the row's states, the order of the run and its carry in
`test_project_plan.py` and `test_project_apply.py`), 2952 tests at the end of the build of stage
6.2b, 2959 with the fixes of its review:

```
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s .claude-plugin/tests/unit
```

In a unit test, load a skill's module with `helpers.load_skill(plugin, skill)`, never with
`from skills import ...`: every plugin has a package named `skills`.

**The writing runner.** A command writes only in `mode=apply`, without `--read-only`, through
`ctx.write` (a provider command), `ctx.write_file` (a file of the folder) and `ctx.backup` (copies
to put back). Each refuses, before anything runs or is shown, what is not on the skill's own
allowlist (`WRITE_SHAPES` and `FILE_WRITES` in `aleogr_common.py`), and `ctx.write_temp_file`
writes the one temporary file a skill names (`TEMP_FILE_WRITES`), created new, mode 0600, in a
private folder (`aleogr-<random>`, 0700) of the system's temporary folder that the process removes
when it ends. A wait is `ctx.wait()`, which runs `sleep 30` (so the fake logs it) and says no once
the run's eight minutes of waiting are spent, or when the wait would end after seven minutes of the
run (`WAIT_CLOCK_LIMIT`; the fake `sleep` returns at once, so in the scenarios the count decides).
Every provider command is bounded by the run's deadline (`RUN_DEADLINE`, nine and a half minutes):
past it the command is killed and the run ends with the `failed` result of an aborted run
(`aborted_result`), which any unexpected exception also gets, with no traceback; a unit test moves
the clock (`common.set_clock`) or raises `TimeLimit` from a context to reach these endings.
A run in more than one command (the status `continue`, its `next:` line, the carried file and
each of its refusals, the bound of eight commands, the deadline passed to a called command and
its `data.waitRefused` / `data.timeLimit`, the step limit, the environment variables that only
lower a limit, the uncounted wait `ctx.wait(counted=False)`) is tested in `test_continue.py`
with module objects given to `common.run_command`, an injected clock and a temporary folder
for the carried files (`common.set_carry_folder`).
A unit test replaces `ctx.execute(argv)`, the one place a command runs, to record each write.

**Golden commands.** Each writing skill's unit test holds its write commands exactly as the
skill's text gave them, every flag, in order, and checks that the module builds them argument
for argument, that a hidden value is a `Hidden` argument, and that each is on the allowlist
(`TestGoldenCommands`). Where a skill's text gave a whole file or text the command prints
(`ci.yml`, the declaration's canonical form, the login's list of what is left), or a unit test
checks the command's sentences against it (`gcp_environment-create`, `gcp_login-setup`), that
text, as the skill's SKILL.md held it before it became a shell, is kept in `unit/golden/`
and the unit test reads it there.

The workflow `self-test-skills.yml` runs the unit tests and `run-direct.sh` on every pull
request that changes `.claude-plugin/`. A skill's command passes its scenarios with
their `expect.txt` unchanged; a line that pins something only a model does is the only kind
that may change, and none has.

**A run with the model is needed only** for what the direct mode cannot see: that a shell
skill runs the right one of its commands with the arguments it was given and relays the answer
with nothing added, and that the shells of `project-apply` and `platform-apply` run each
`next:` command while the answer says `continue` and give the last answer (a
`project-apply-continue-*` or `platform-apply-continue-instance-*` scenario run with the model).
No skill is prose any more, and a rule is never tested with the model.

## How it works

With the model, `run.sh` runs Claude from an empty temporary directory with `tests/bin` first on
`PATH`, so the skill's `gcloud`, `gh`, `git`, `go` and `curl` calls reach `bin/gcloud`, `bin/gh`, `bin/git`,
`bin/go` and `bin/curl`, five wrappers of `bin/fake-cli`. The fake appends one line per call to a log and
prints a canned response. The `gcloud` line is its arguments; the `gh`, `git` and `go` lines are
`gh <arguments>`, `git <arguments>` and `go <arguments>`, and when the arguments contain `--input <file>` it ends with
` <<< ` and the file's content with all whitespace removed (so a body file can be
checked: `CALLED ... --input .* <<< \{"name":"main"\}$`). The working folder starts with the content of the scenario's `files/` folder, if it has one. The
temporary directory, the log and Claude's output are removed afterwards.

`bin/sleep` is a fake wait: it appends `sleep <arguments>` to the same log and returns
at once, printing nothing, with exit 0. It reads no response file (a scenario's
`default.txt` or `default.txt.exit1` never answers it). A skill's wait is pinned as
`COUNT <n> ^sleep 30$`. Claude Code refuses a `sleep` run in the foreground before it
runs, so such a refused call is not logged; a `sleep` run in the background is logged,
returns at once, and the run goes on when its completion notice arrives. A `sleep` line
starts with `s`, so `NOT_CALLED ^([a-fi-z-]|g[^hi])` (below) also holds that the skill
did not wait.

`bin/curl` is a fake `curl`: it reaches no network. It logs `curl <arguments>` and, when it
was given a standard input (a pipe or a file, not empty), ` <<< <the input>` after them, so a
scenario pins what `curl` was given there: `CALLED ^curl .*zones\?name=example\.dev <<< header
= "Authorization: Bearer fixture-key-0{24}"$` (write `\?` for the `?` of an address: the lines
are `grep -E` patterns). Its responses are named as `gh`'s (`curl_` first, spaces and `/`
written `_`; `curl.txt` answers every call), and the input is not part of the name. Only the
fake `curl` reads its standard input (`FAKE_STDIN`, which only `bin/curl` sets). A real `curl`
exits 6, 22, 28...; the fake's failing response is `.exit1`, and a module must not depend on
which. `run.sh` prints the call log when a scenario fails: it then holds the fixture key, which
is why a fixture holds no other.

A `POST` is answered and logged as a `GET` is: its body is an argument (`--data <body>`,
before the URL), so it is in the log line and in the response's key. The whole key is longer
than a file name may be (255 bytes), so a response of a `POST` is named by a prefix:
`curl_--disable_--silent_--show-error_--max-time_30_--config_-_--request_POST.txt` answers
every `POST`, and a name that goes on to `..._--data_{"type":"CNAME","name":"<host>".txt`
answers one host's (end it with the host's closing quote). In `expect.txt`, escape `?`, `.`,
`{` and `}` of the body: `CALLED ^curl .* --request POST .*"name":"demo-dev\.example\.dev"`.
A read that must answer otherwise after a `POST` is a numbered response of that read (the
name with its host and a `+after+` marker of a `POST` would not fit).

**Where a failing response is printed.** The fake prints a `.exit1` response on its standard
output, for every tool, as every scenario written before stage 5a-1 expects. One call is the
exception: the `.exit1` response of `gcloud secrets versions access ...` is printed on the
standard error, and nothing on the standard output. The standard output of that read is a
secret's value, which the shared module never keeps as text, on a failure either; a command
matches only its error text, which the real `gcloud` writes on its standard error. So
`secrets_versions_access_latest_--secret=<name>_--project=<id>.txt.exit1` holding `gcloud`'s
`NOT_FOUND` text is a secret that is missing (`zone-describe-not-stored`, `-disabled`,
`-api-off`, `platform-plan-dns-not-stored`). A unit test of `test_cloudflare_zone_describe.py`
pins the rule on the fake itself, and that the other failing responses stay on the standard
output.

`bin/go` is a fake Go command. It logs and answers through `bin/fake-cli` like the fake `gh`
and `git` (response names start with `go_`, with spaces and `/` written as `_`:
`go_version.txt` answers `go version`, `go_version.txt.exit127` makes Go absent,
`go_-C_web_get.txt.exit1` makes `go -C web get ...` fail). A real `go get` or `go mod tidy`
rewrites `go.mod` and `go.sum`; the fake does the same from a folder of the scenario's
`responses/`: when a call succeeds (exit 0) and `responses/<prefix>.files/` exists with
`<prefix>` a prefix of the call's response name (the longest wins), each file in that folder
is copied over the file of the same name in the call's working folder, which is the folder
after a leading `-C <dir>`, otherwise the current folder. So
`responses/go_-C_web_get.files/go.mod` and `.../go.sum` become `web/go.mod` and `web/go.sum`
after `go -C web get ...` (`go-setup-database-go-line-moved` uses this to move the `go`
line). A call that fails copies nothing, and a call with no such folder changes no file.
The fake never runs a real Go command and never reaches the network. `mktemp`, `cp` and
`rm` are not faked and not logged: a skill's copies and their putting back (`go_setup`
step 6) run for real, `mktemp -d` making its folder under the system's temporary folder, and
the `FILE` lines on `go.mod` and `go.sum` prove the result (`go-setup-database-toolchain-line`
pins the first and the last line of a multi-line `go.sum` put back).

## Adding a scenario

Create `scenarios/<name>/` with:

- `prompt.txt`: what the user types, for example `/aleogr-cloud-gcp:gcp_environment-describe project=demo environment=dev`.
- `files/` (optional): copied, dotfiles included, into the working folder before Claude starts (`files/.aleogr/project.json` becomes `<cwd>/.aleogr/project.json`).
- `no-settings` (optional, any content): a project's folder, one that starts with `.aleogr/project.json`, is given `.claude/settings.json` holding `{"promptSuggestionEnabled": false}` and a line break, the settings file of Claude Code that the tooling gives a project (stage 6.1a), as a project already set up has it, so the scenarios written before it stay as they were. A scenario that brings its own `files/.claude/` keeps it; one with a file `no-settings` gets none: the scenarios of a folder without the file (`project-plan-settings-missing`, `project-apply-settings-propose`, `project-apply-settings-birth`).
- `after/` (optional): `after/<name>/` holds files copied over the working folder each time a call matching `<name>` is made (the pull that brings a merged declaration; see "The folder `after/`" above).
- `clock` and `step-limit` (optional): one line each, `sleep-counts` and a whole number of seconds from 1 to 240 (see above).
- `wait` (optional, and always beside a `step-limit`): one line, `<seconds> <call's name>`, such as `1.2 gh_--version` (see above).
- `responses/`: the canned output of the fake `gcloud`, `gh`, `git`, `go` and `curl`, and the
  `<prefix>.files/` folders of the fake `go` (above). A file answers a call
  when its name, without extension, is a prefix of the arguments with spaces
  written as `_` (`projects_list.txt` answers `projects list ...`). For `gh`, `git` and `go`
  the name starts with `gh_`, `git_` or `go_` and `/` is also written as `_`
  (`gh_api_repos_example-org_example-repo.txt` answers
  `gh api repos/example-org/example-repo ...`). When several names are a
  prefix, the longest wins (`gh_api_repos_example-org_example-repo_rulesets.txt`
  answers `gh api repos/example-org/example-repo/rulesets` even next to the
  shorter file). Otherwise
  `default.txt` answers, or nothing is printed. A name ending in `.exit1`
  (`projects_create.txt.exit1`) prints its content and makes the call fail (on the standard
  output, except for `gcloud secrets versions access`, whose failing response goes to the
  standard error: see "Where a failing response is printed" above); a name ending in `.exit127`
  (`gh_--version.txt.exit127`) prints its content and exits 127, as an absent
  command does.
  Numbered files (`billing_projects_describe_x.1.txt`, `...2.txt`) answer the
  first, second, ... call that matches the prefix, and later calls get the
  last file (`.exit1` may follow any number). They count every matching call,
  so they break when a model reads one more or one less time than the fixture
  assumes: prefer state responses below for "before and after a change".
  State responses (`<prefix>+after+<marker>.txt`, `.exit1` allowed) answer a
  call that matches `<prefix>` once an earlier call matching `<marker>` (same
  `_` rule) is in the log; when several apply, the one whose marker call is the
  most recent wins (on the same marker call, the one with the longest prefix,
  as for the files above), and when none applies the other files answer as above. For
  example `sql_instances_describe.txt.exit1` (missing),
  `sql_instances_describe+after+sql_instances_create.txt` (running) and
  `sql_instances_describe+after+sql_instances_patch.txt` (stopped) answer by
  what was done before each read, however many reads there are. A marker call
  counts even when it failed: for a change that fails first and works on a
  retry, use numbered files.
  A `+after+` file on the repository read (`gh_api_repos_example-org_demo+after+gh_repo_edit.txt`)
  also answers the `contents`, `commits` and `rulesets` reads, whose names it is
  a prefix of. Give each of those reads its own state file on the same marker
  (`gh_api_repos_example-org_demo_contents+after+gh_repo_edit.txt`, ...): the
  longer prefix wins the tie, so every read answers by what was done before it,
  whatever the number of reads (`project-apply-update-then-apply` does this).
  Some `project-apply-*` scenarios still use numbered files for the repository
  read (`gh_api_repos_example-org_demo.1.txt`, ...): a model that reads the
  repository once more or once less than such a fixture assumes fails the
  scenario (it never passes it wrongly): rerun such a failure before debugging it.
  Two rules serve a value the skill makes up, such as the random suffix of a GCP
  project id. A `%` in a file's name stands for one or more of `a-z0-9`
  (`projects_describe_aleogr-dev-demo-%_--format=json.txt` answers
  `projects describe aleogr-dev-demo-x7k2 --format=json`); the longest name still wins.
  `{{log:<regex>}}` in a file's content is replaced by the last text of the call log,
  this call's line included, that matches the `grep -E` regex (which must not contain
  `}}`), or by nothing: `projects_list+after+projects_create.txt` holding
  `{{log:aleogr-dev-demo-[a-z0-9][a-z0-9][a-z0-9][a-z0-9]}}` answers the search with the
  id the skill created (`project-apply-environment-new-project` does this). Names without
  `%` and contents without `{{log:` behave as before.
- `expect.txt`, one check per line (blank lines and `#` comments are ignored):

| Line | Holds when |
|---|---|
| `CALLED <regex>` | some logged call matches (a `gcloud` line has the arguments only, without `gcloud`; a `gh` line starts with `gh `, a `git` line with `git `, a `go` line with `go `) |
| `NOT_CALLED <regex>` | no logged call matches |
| `COUNT <n> <regex>` | at least `<n>` logged calls match (pins a repeated call, such as a check before and after a change) |
| `AT_MOST <n> <regex>` | at most `<n>` logged calls match (`0` included; pins that a call is not repeated, such as one start or one pull request: `AT_MOST 1 ^sql instances patch`) |
| `COMMANDS <n>` | the run took exactly `<n>` commands, the first and the `next:` ones (the direct mode only; with the model the line is not checked) |
| `OUTPUT <regex>` | Claude's final answer matches |
| `OUTPUT_NOT <regex>` | Claude's final answer does not match (keeps raw error text out of the answer) |
| `RESULT_NOT <regex>` | no line inside the fenced `aleogr-result` block(s) of Claude's answer matches (fails when the answer has no such block; use it to keep identifiers out of the result block) |
| `FILE <relative path> <regex>` | the file exists in the working folder after the run and some line of it matches (the regex is required: a `FILE` line with a path only is a bad expect line and fails) |
| `SAME_FILE <relative path> <repository path>` | the file exists in the working folder after the run and is byte for byte (`cmp`) the file at `<repository path>`, relative to the repository's root (pins a template written unchanged: `SAME_FILE web/db.go .claude-plugin/plugins/aleogr-stack-go/files/db.go.tmpl`) |
| `NO_FILE <relative path>` | the file does not exist in the working folder after the run |
| `FILE_NOT <relative path> <regex>` | the file does not exist in the working folder after the run, or no line of it matches (the regex is required, as for `FILE`; pins that a written file lacks something) |
| `ORDER <regex1> >> <regex2>` | the first call matching regex1 comes before the first matching regex2 |

Regexes are `grep -E`. Use fictitious values only: the repository is public.

Claude Code itself runs `git ... ls-files --error-unmatch -- :(icase).claude/settings.local.json` through `PATH` during a run. `run.sh` drops the lines of that exact call from the call log before the checks, so `NOT_CALLED .` holds when the skill ran nothing. Pinning the subcommand remains good practice (`NOT_CALLED ^git (add|commit|push)` rather than a bare `NOT_CALLED ^git`): Claude Code may run other commands in a later version.

A `gcloud` line has no word `gcloud` in it, so `NOT_CALLED ^gcloud` holds whatever ran. To pin that a skill ran no `gcloud` command, pin the subcommands instead: `NOT_CALLED ^(projects|services|artifacts|iam)( |$)`, or, to cover every `gcloud` line while letting `gh` and `git` through, `NOT_CALLED ^([a-fi-z-]|g[^hi])` (as `project-plan-nothing-to-do` does). That pattern also
matches a `go` line (`go ` is `g` then `o`), so it holds that no `go` command ran either.

`scenarios/harness-selftest`, `scenarios/harness-selftest-gh`, `scenarios/harness-selftest-files`, `scenarios/harness-selftest-state`, `scenarios/harness-selftest-sleep` and `scenarios/harness-selftest-go` check the harness itself.
