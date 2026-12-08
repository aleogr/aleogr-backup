"""project-apply: make what the plan says is missing, in a fixed order, under one
confirmation, and end with a plan that proves it.

The rules are this module's, pinned by its unit tests (tests/unit/test_project_apply.py)
and its scenarios. It was built from skills/project-apply/SKILL.md as that text was
before the skill became a shell over this command (the text is in the repository's
history, at the commit before that change): the same invocations, in the same order, the
same gates, the same prescribed sentences and the same result block. This module runs no
provider command that changes something: every write is a called skill's, through its
plugin's command in `mode=apply`; its own commands are the plan's reads (the plan is
called as a function of this plugin, project_plan.plan) and the wait `sleep 30`.

Layout, by the SKILL.md's steps:

- run(): the arguments, the carried file of a run in more than one command, then
  step_1() ... step_5() and the_files_after_the_cloud(), each a method of Apply;
- step_4(): the declaration's update, the proposal (propose_and_generate), the
  repository's sub-steps 1 to 4 (repository_steps) and the environment's sub-steps 5 to
  13 (one method each: substep_5 ... substep_13), with the addresses' sub-step 12c
  (after the services and the plan made after them, before the database) and the
  database's sub-step 12a driven by DATABASE_STEPS, the table of "Which steps run";
- the answer: Apply.answer() builds the lines and the block of every ending.

A run in more than one command (docs/plans/2026-11-27-scripts-step-3-design.md): before
each step, when the step limit has passed, when a called command was ended by a limit of
the run, or when the instance's wait is refused by the clock, the command ends
`continue` (ctx.continue_run); the next command starts from the top and plans again. What
is carried is only what the answer needs and cannot be read again (Carry).
"""

import importlib.util
import os
import re
import sys

import aleogr_common as common

FAMILY = "orchestrator"
PROVIDER = "aleogr"
ACTION = "project-apply"
DEFAULT_MODE = "apply"  # no mode argument: the skill acts
RESULT_MODE = "apply"  # "mode is always apply"
WRITES = False  # the orchestrator runs no provider command itself
CONTINUES = True  # a run may take more than one command

DECLARATION = ".aleogr/project.json"
LOCAL_CI = ".github/workflows/ci.yml"

GH = "aleogr-repo-github"
CLOUD = "aleogr-cloud-gcp"
REGISTRY = "aleogr-registry-gcp-artifact-registry"
DB = "aleogr-db-gcp-cloud-sql"
GO = "aleogr-stack-go"
DNS = "aleogr-dns-cloudflare"
# Every other plugin's command this skill can call, in any path, in the order it first
# calls them: asked `--suite` (ctx.check_suites) right after the arguments are validated
# and before the first read, so that a plugin of another release ends the run before
# anything is read or written. A unit test checks the lists against the module's calls.
SUITE_COMMANDS = (GH, GO, CLOUD, REGISTRY, DB)  # its own and its plan's
# The DNS plugin's command joins them only for a declaration with an address
# (PP.suite_commands): a project with no `address` asks nothing of it.
ADDRESS_COMMANDS = (DNS,)

API_TRIES = 10  # the wait for just-enabled APIs: tries, the first one included
INSTANCE_TRIES = 30  # the wait for the shared instance, for the whole run
TITLE_LIMIT = 100


def _plan_module():
    """This plugin's project-plan module, loaded by its file path (as project_plan loads
    tools_check: a unit test loads this module by path, where `skills` may be another
    plugin's package)."""
    name = "aleogr_plugin_project_plan"
    if name not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "project_plan.py")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


PP = _plan_module()
NONE = PP.NONE

# ---------------------------------------------------------------------------
# Prescribed sentences, word for word

NOTHING_TO_DO = "nothing to do"
CONFIRM_VISIBILITY_NOT_NEEDED = ("confirmVisibility=%s names a change this plan does not "
                                 "have: nothing was changed.")
CONFIRM_PUBLIC_NOT_NEEDED = ("confirmPublic=%s names a change this plan does not have: "
                             "nothing was changed.")
CONFIRM_PUBLIC_NOT_EXACT = ("confirmPublic=%s does not name exactly what this plan opens to the "
                            "public (%s): nothing was changed.")
# confirmRemove (stage 6.1a): the addresses the plan removes, named exactly.
CONFIRM_REMOVE_NOT_NEEDED = ("confirmRemove=%s names a change this plan does not have: "
                             "nothing was changed.")
CONFIRM_REMOVE_NOT_EXACT = ("confirmRemove=%s does not name exactly what this plan removes "
                            "(%s): nothing was changed.")
NOT_REMOVED = "Nothing was removed: removing %s waits for its confirmation."
REMOVED_SENTENCE = "This run removed %s."
REMOVALS_NOT_ALL = ("The addresses were not all removed: /aleogr:project-plan shows what is "
                    "left.")
REMOVALS_NOT_READ = ("The addresses could not be read or removed; nothing after them was "
                     "removed.")
REMOVE_KEY_NOT_READY = ("The DNS key of the platform is not ready, so nothing was removed: "
                        "/aleogr:platform-plan shows it.")
REMOVE_SHARED_NOT_READY = ("The shared platform, which keeps the DNS key, was not found: "
                           "/aleogr:platform-plan shows what it makes. Nothing was removed.")
REMOVAL_HOW = ("the address %s was not removed: run /aleogr:project-plan, which shows what "
               "is left of it")
REMOVALS_HOW = ("the addresses were not all removed: run /aleogr:project-plan, which shows "
                "what is left")
# The removal of a component (stage 6.1b): its addresses first, then gcp_deploy-remove.
COMPONENT_REMOVED = "The component %s was removed: %s."
COMPONENT_HELD = ("The component %s was not removed: its addresses were not all removed "
                  "first.")
COMPONENT_HOW = ("the component %s was not removed: run /aleogr:project-plan, which shows "
                 "what is left of it")
# The service gone and its account's delete failed: it is said as left, for the owner (a
# later plan reads it again among the accounts left with no service).
COMPONENT_ACCOUNT_HOW = ("the account %s of %s was not removed: remove it in the Service "
                         "accounts page of IAM of %s, or leave it (it costs nothing)")
COMPONENTS_NOT_READ = "The components could not be read or removed."
# Stage 6.1c-1: a component's roles, its database user, its account and its images, a
# declared component's database access, and the database (gcp-cloud-sql_access-remove,
# gcp-cloud-sql_database-remove, gcp_deploy-remove with usersGone,
# gcp-artifact-registry_images-remove), in the design's order.
ACCESS_REMOVED = "The database access of %s was removed: %s."
ACCESS_HOW = ("the database access of %s was not removed: run /aleogr:project-plan, which "
              "shows what is left of it")
DATABASE_REMOVE_HOW = ("the database %s was not removed: run /aleogr:project-plan, which "
                       "shows whether it is still there")
DATABASE_STOPS = ("Nothing after the database was removed: the database users, their "
                  "accounts and the images wait for it.")
# A later command of the run reads both declarations again before each removal of the
# database access or of the database.
ACCESS_COPY_HELD = ("The database access of %s was not removed: the repository's copy of the "
                    "declaration could not be read, or a declaration uses the database for it.")
DATABASE_COPY_HELD = ("The database %s was not removed: the repository's copy of the "
                      "declaration could not be read, or a declaration has a component with "
                      "the database.")
NEEDS_INSTANCE = "Nothing that needs the shared instance was removed."
REMOVAL_NIGHT_STOP_HOW = ("the night stop of the shared instance is not confirmed: run "
                          "/aleogr:platform-plan, make what it shows, then run "
                          "/aleogr:project-plan, which shows what is left to remove")
REMOVAL_START_FAILED_HOW = ("the shared instance could not be started: run "
                            "/aleogr:platform-plan, which shows whether it is running, then "
                            "/aleogr:project-plan, which shows what is left to remove")
REMOVAL_WAIT_HOW = ("the shared instance was started in this run and does not accept calls "
                    "yet: wait some minutes, then run /aleogr:project-plan, which shows what is "
                    "left to remove")
# The database's removal, as gcp-cloud-sql_database-remove says it (its own sentences, word
# for word: a unit test compares them), said again in every later command of the run.
DATABASE_REMOVED_LINE = "Removed the database %s."
DATABASE_GONE_LINE = ("The database %s is gone, though the delete of this run did not end "
                      "well: it was read again and does not exist.")
DATABASE_ABSENT_LINE = "The database %s does not exist."
COPY_LINE = ("The copy of the database %s is %s in the copies bucket of the shared project, "
             "kept until %s.")
RESTORE_LINE = ("To bring it back, for the owner, in a terminal: make the database again, then "
                "import the copy:")
RESTORE_CREATE = "gcloud sql databases create %s --instance=%s --project=<shared project id>"
RESTORE_IMPORT = ("gcloud sql import sql %s gs://<shared project id>-aleogr-copies/%s "
                  "--database=%s --project=<shared project id>")
# The pull request's note, when the whole sentence of what the merge removes is long.
# Stage 6.1c-2: the removal of an environment taken out (confirmRemove=env:dev[,<db>]): its
# addresses, the database access of its accounts, the database, the repository's CI
# secrets, and, last and only by the gate (Apply.project_holds), its GCP project.
ENVIRONMENT_CLOSED = "Closed at once: %s no longer answers without the login."
SECRETS_REMOVED = "The CI secrets of the repository were removed: %s."
SECRETS_LEFT = ("The CI secrets of the repository were not all removed: /aleogr:project-plan "
                "shows which are left.")
SECRETS_REMOVE_HOW = ("the CI secrets of the repository were not all removed: run "
                      "/aleogr:project-plan, which shows which are left")
PROJECT_REMOVED_LINE = "Removed the GCP project %s."
# gcp_environment-remove's own sentence (its UNDELETE_LINE; a unit test holds them equal).
UNDELETE_LINE = ("Google keeps the GCP project %s for 30 days: gcloud projects undelete %s "
                 "brings it back in that time. An environment declared again gets a new GCP "
                 "project.")
PROJECT_STAYS = ("The GCP project %s stays while something of the environment outside it is "
                 "left: %s.")
PROJECT_STAYS_BLOCKED = ("The GCP project %s stays: it holds what this tooling did not make, "
                         "and needs attention.")
PROJECT_STAYS_KEPT = ("The GCP project %s stays: the plan found something of the environment "
                      "outside it that this tooling does not remove.")
PROJECT_NOT_REMOVED = "The GCP project %s was not removed."
# Of an environment taken out (stage 6.3c: of the environment the removal works in; the
# constant of the same name is the function's for dev, PP.TAKEN_OUT, today's text).


def project_changed(environment):
    return ("The GCP project of " + environment + " that the plan finds now is not "
            "the one this run began with: nothing more was removed.")


def environment_how(environment):
    return ("the environment " + environment + " was not all removed: run "
            "/aleogr:project-plan, which shows what is left of it")


def environment_removes_short(environment):
    return ("Applying this after the merge removes the environment " + environment
            + ", under confirmRemove.")


PROJECT_CHANGED = project_changed(PP.TAKEN_OUT)
ENVIRONMENT_HOW = environment_how(PP.TAKEN_OUT)
PROJECT_HOW = ("the GCP project %s was not removed: run /aleogr:project-plan, which shows "
               "what holds it")
ENVIRONMENT_REMOVES_SHORT = environment_removes_short(PP.TAKEN_OUT)
FOLDER_REMOVES_SHORT = "Applying this removes addresses, under confirmRemove."
FOLDER_REMOVES_LIMIT = 140
COMPONENTS_REMOVES_SHORT = ("Applying this removes components and their addresses, under "
                            "confirmRemove.")
GO_STAYS = ("The folder %s stays and is no longer built or deployed: it is the owner's to "
            "remove.")  # go_setup's own sentence, passed on
# Stage 6.3a: the sentences of a GCP project take the environment's name (the first %s).
CREATION_NOTICE = ("The next run creates a Google Cloud project, the GCP project of %s, whose "
                   "id is permanent, with its APIs, the image repository %s with its cleanup "
                   "policy, and the CI identity %s-ci with push access to it.")
# Each later environment whose GCP project is missing too: a run creates at most one.
CREATION_LATER = ("The GCP project of %s is created the same way by a later run: each GCP "
                  "project takes its own run.")
MAKES_IN_CLOUD = "With confirm=yes, this run makes in Google Cloud: %s."
START_NEEDS_CONFIRM = ("With confirm=yes, this run starts the shared database instance (about "
                       "twelve minutes); it then runs, charged by the hour, until the night "
                       "stop.")
CREATES_SENTENCE = "This run creates the GCP project of %s, whose id is permanent."
CREATES_LINE = CREATES_SENTENCE % PP.DECLARED_ENVIRONMENTS[0]  # the first environment's
PROPOSAL_WARNING = ("Applying this change after the merge creates a Google Cloud project, whose "
                    "id is permanent.")
ADDRESS_WARNING = "Applying this after the merge makes the addresses public names."
DATABASE_WARNING = ("Applying this after the merge starts the shared database instance when it "
                    "is stopped: it then runs, charged by the hour, until the night stop.")
# A component declared public (stage 5c).
PUBLIC_WARNING = ("Applying this after the merge opens %s to the public, once project-apply "
                  "runs with confirmPublic=%s: with no login it then answers at %s.")
PUBLIC_DATABASE_WARNING = "Its /db check is then served to anyone."
# One more address of a component that is already public: a tenant added to the one
# that holds the project's address, or an address given to it.
TENANT_PUBLIC_WARNING = ("The component %s is public: applying this after the merge makes %s "
                         "answer with no login too.")
# The pull request's note has a limit (NOTE_LIMIT): when the sentences above do not fit
# beside the others, it carries these, and the answer still carries the whole ones.
PUBLIC_WARNING_SHORT = "Applying this after the merge opens %s to the public."
PUBLIC_WARNING_GENERIC = "Applying this after the merge opens components to the public."
TENANT_PUBLIC_SHORT = "Applying this after the merge makes more addresses answer with no login."
NOTE_LIMIT = 300  # the `note` of github_pull-request-open
NOT_OPENED = "Nothing was opened: opening %s to the public waits for its confirmation."
# The security pass of a confirmed run whose opening waits for its confirmation: what it
# closed, and the stop of a pass that did not end well.
PASS_CLOSED = ("The security pass closed %s: it can only close, and what it closed no "
               "longer answers without the login.")
PASS_NOT_DONE = ("A service of the GCP project of %s may still be open: the security pass "
                 "did not end well. Nothing was opened. Run /aleogr:project-apply "
                 "confirm=yes again: it runs the pass again before anything else.")
OPENS_NEXT_RUN = ("%s would be open to the public, with no login: the next run opens it, only "
                  "with confirmPublic=%s.")
OPENED_SENTENCE = ("This run opened %s to the public: anyone on the internet reaches it with "
                   "no login.")
CLOSED_AT_ONCE = ("Closed at once, before the merge: %s no longer answers without the login.")
# The tooling's services no longer declared that are open (stage 6.1b).
UNDECLARED_CLOSED = ("The service %s was no longer declared and was open: it was closed at "
                     "once.")
UNDECLARED_NOT_CLOSED = ("A service no longer declared may still be open: %s could not be "
                         "closed at once. Run /aleogr:project-plan to see what is left.")
CLOSE_NO_PROJECT = ("The GCP project of %s was not found with the active account: nothing "
                    "was closed there. If the service of %s exists, it may still be open: "
                    "with the right account active, /aleogr:project-apply confirm=yes "
                    "tries again.")
CLOSE_NOT_DONE = ("The service of %s may still be open: it could not be closed at once. "
                  "Nothing was proposed. Run /aleogr:project-apply confirm=yes again: it tries "
                  "to close it again before anything else.")
START_SENTENCE = ("This run started the shared database instance: it runs, charged by the hour, "
                  "until the night stop. To stop it sooner: "
                  "/aleogr-db-gcp-cloud-sql:gcp-cloud-sql_instance-stop, or the workflow "
                  "self-shared-database of aleogr/aleogr (action stop).")
ALREADY_STARTING = ("The shared instance was already starting: this run waited for it and did "
                    "not start it.")
NOTHING_DEPLOYED = ("Nothing is deployed yet: the CI identity can only push images to the "
                    "image repository.")
PLACEHOLDER_LINE = ("The services of %s still run the placeholder image: the first merge to "
                    "the default branch with their deploy jobs deploys them.")
APIS_WAITED = "Waited for the APIs enabled in this run: %s answered on try %d."
APIS_LIMIT = ("The APIs enabled in this run were still refused after 10 tries, about 5 "
              "minutes of waits; nothing after them was made.")
APIS_WAIT_NOT_RUN = ("The wait for the APIs enabled in this run could not be run; nothing after "
                     "them was made.")
NOT_ALL_MADE = "The database of %s was not all made; nothing after it was made."
NOTHING_FOR_DATABASE = "Nothing in Google Cloud was made for the database."
# Stage 6.2b: the platform's database administrator, made ready (its Data API and its
# database user) by gcp-cloud-sql_admin-setup part=user right after the wait; anything but
# `ready` ends the run before the database, and nothing is made in the instance. With the
# instance stopped, its pieces that only platform-apply makes (its account, its role and
# the right to act as it) are read before the start (step 0d): the start is never made for
# a run that the administrator would stop after the wait.
ADMIN_NOT_READY = ("Run /aleogr:platform-plan: the platform's database administrator is not "
                   "ready.")
# The states of gcp-cloud-sql_admin-setup that platform-plan shows and platform-apply fixes.
ADMIN_NOT_MADE = ("missing", "incomplete", "needs attention")
SHARED_AMBIGUOUS = ("More than one GCP project carries the labels of the shared platform: keep "
                    "one, then run /aleogr:project-plan again.")
SHARED_NOT_READY = ("The shared platform was not found or is not ready: /aleogr:platform-plan "
                    "shows what it makes and what it costs.")
SHARED_UNREADABLE = ("The shared project could not be read: check that the active gcloud "
                     "account may list and read projects, then run /aleogr:project-plan again.")
NIGHT_STOP_NOT_CONFIRMED = ("The night stop of the shared instance could not be confirmed, so "
                            "the instance was not started.")
START_STATE_UNKNOWN = "The state of the shared instance is not known, so it was not started."
INSTANCE_LIMIT_STARTED = ("The shared instance started in this run did not accept calls after "
                          "30 tries, about 15 minutes of waits; nothing after it was made.")
INSTANCE_LIMIT = ("The shared instance did not accept calls after 30 tries, about 15 minutes of "
                  "waits; nothing after it was made.")
INSTANCE_WAIT_NOT_RUN = ("The wait for the shared instance started in this run could not be "
                         "run; nothing after it was made.")
# The last %s: the row of the environment (PP.environment_item), `environment dev`.
CREATION_NOT_VISIBLE = ("The GCP project %s was %s in this run, but the search by labels does "
                        "not show it yet: wait a minute, run /aleogr:project-plan, and run "
                        "/aleogr:project-apply confirm=yes only when that plan shows %s as "
                        "exists.")

# Prescribed items' `how`s
CONFIRM_HOW = "/aleogr:project-apply confirm=yes"
CONFIRM_PUBLIC_HOW = "/aleogr:project-apply confirmVisibility=public"
CONFIRM_PRIVATE_HOW = "/aleogr:project-apply confirmVisibility=private"
CONFIRM_START_HOW = "/aleogr:project-apply confirmVisibility=%s confirm=yes"  # start_how
CONFIRM_ALONE = "/aleogr:project-apply"
PR_HOW = "merge %s, then run /aleogr:project-apply confirm=yes"
AFTER_MERGE_HOW = ("%s wait for the run after the merge: merge the pull request, then run "
                   "/aleogr:project-apply confirm=yes (or the confirmVisibility that run asks "
                   "for)")
VERIFY_HOW = "/aleogr:project-plan"
GENERATE_HOW = "run /aleogr:project-apply confirm=yes to generate the components"
BIRTH_ENVIRONMENT_HOW = ("the next run creates the GCP project of %s, whose id is permanent: "
                         "read this plan, then run /aleogr:project-apply confirm=yes")
CREATION_WAIT = ("the GCP project %s was %s in this run: wait a minute, run "
                 "/aleogr:project-plan, and run /aleogr:project-apply confirm=yes only when that "
                 "plan shows %s as exists")
NOT_VISIBLE_HOW = ("the GCP project %s was %s in this run and is not visible to the search by "
                   "labels yet: wait a minute, run /aleogr:project-plan, and run "
                   "/aleogr:project-apply confirm=yes only when that plan shows %s as exists")
APIS_HOW = ("the APIs were just enabled and may need a minute: wait a minute, then run "
            "/aleogr:project-apply confirm=yes")
APIS_HOW_CREATED = "the APIs were just enabled and may need a minute; %s"
SERVICES_HOW = ("the services were not all made as declared: run /aleogr:project-plan, and run "
                "/aleogr:project-apply confirm=yes when it shows what is left")
SECRETS_HOW = ("the repository's CI secrets were not all set: run /aleogr:project-plan, and run "
               "/aleogr:project-apply confirm=yes when it shows what is left")
DATABASE_HOW = ("the database of %s was not all made: run /aleogr:project-plan, and run "
                "/aleogr:project-apply confirm=yes when it shows what is left")
ADMIN_HOW = ("the platform's database administrator is not ready: run /aleogr:platform-plan, "
             "which shows what it lacks, and run /aleogr:project-apply confirm=yes once it "
             "is ready")
# The administrator not found ready for another cause (the instance stopped under the run,
# a read that failed, its database user not read yet): the next run's.
ADMIN_AGAIN_HOW = ("the platform's database administrator was not found ready by this run: run "
                   "/aleogr:project-plan, and run /aleogr:project-apply confirm=yes when it "
                   "shows what is left")
INSTANCE_STATE_HOW = ("the shared instance is %s: wait some minutes, run /aleogr:project-plan, "
                      "and run /aleogr:project-apply confirm=yes once that plan no longer says it "
                      "is %s")
INSTANCE_UNKNOWN_HOW = ("the state of the shared instance is not known: run "
                        "/aleogr:platform-plan, then /aleogr:project-plan")
NIGHT_STOP_HOW = ("the night stop of the shared instance is not confirmed: run "
                  "/aleogr:platform-plan, make what it shows, then run /aleogr:project-apply "
                  "confirm=yes")
START_FAILED_HOW = ("the shared instance could not be started: run /aleogr:platform-plan, which "
                    "shows whether it is running, then /aleogr:project-plan, and run "
                    "/aleogr:project-apply confirm=yes when it shows what is left")
INSTANCE_WAIT_HOW = ("the shared instance was started in this run and does not accept calls "
                     "yet: wait some minutes, run /aleogr:project-plan, and run "
                     "/aleogr:project-apply confirm=yes once that plan no longer says the shared "
                     "instance is starting")
FILES_KEPT_HOW = ("%s; the files written in this folder are kept: run /aleogr:project-apply "
                  "confirm=yes again, which proposes them")
BRANCH_HOW = ("%s; the generated files and the changed declaration are in the local branch %s, "
              "not in this folder: fix the cause, then %s")
BRANCH_ONLY_HOW = ("%s; the changed declaration is in the local branch %s, not in this folder: "
                   "fix the cause, then %s")
BRANCH_NEXT = "declare the components again and run /aleogr:project-apply confirm=yes"

ADDRESS_HOW = "%s; then run /aleogr:project-apply confirm=yes"
ADDRESSES_HOW = ("the addresses were not all made: run /aleogr:project-plan, and run "
                 "/aleogr:project-apply confirm=yes when it shows what is left")
RECORD_FAILED_HOW = ("the DNS record of %s was not made: run /aleogr:project-plan, and run "
                     "/aleogr:project-apply confirm=yes when it shows what is left")
KEY_NOT_READY_HOW = ("the DNS key of the platform is not ready: run /aleogr:platform-plan, make "
                     "what it shows, then run /aleogr:project-apply confirm=yes")

NO_COST = {"fixed": False, "notes": "no cost"}
STARTED_COST = {"fixed": False,
                "notes": "the shared instance started in this run is charged by the hour until "
                         "the night stop"}
START_UNKNOWN_COST = {"fixed": False,
                      "notes": "the start of the shared instance failed and its state is not "
                               "known: it may be charged by the hour until the night stop"}

# ---------------------------------------------------------------------------
# Sentences the SKILL.md leaves to this skill's own words (fixed here)

ARGUMENT_UNKNOWN = ("%s is not an argument of project-apply: its arguments are confirm=yes, "
                    "confirmVisibility=public or private, confirmPublic=<components> and "
                    "confirmRemove=<environments, components, databases and addresses>.")
CONFIRM_INVALID = "confirm is not valid: it must be yes."
VISIBILITY_INVALID = "confirmVisibility is not valid: it must be public or private."
PUBLIC_INVALID = ("confirmPublic is not valid: it must be the names of components, each once, "
                  "separated by commas.")
REMOVE_INVALID = ("confirmRemove is not valid: it must be the environments, the components, "
                  "the databases and the addresses the plan removes, each once, separated by "
                  "commas.")
ARGUMENTS_HOW = ("give only confirm=yes, confirmVisibility=public, confirmVisibility=private, "
                 "confirmPublic=<component>[,<component>] or "
                 "confirmRemove=<environment, component, database or address>[,<environment, "
                 "component, database or address>]")
WOULD_BE_PUBLIC = ("The repository would be public, its whole history visible, and its branch "
                   "protection is created once it is public.")
WOULD_BE_PRIVATE = ("The repository would become private, and its branch protection would stop "
                    "being enforced on the free plan.")
PUBLIC_NEXT_RUN = ("The repository would be public, its whole history visible: the next run "
                   "applies it.")
PRIVATE_NEXT_RUN = ("The repository would become private, and its branch protection would stop "
                    "being enforced on the free plan: the next run applies it.")
FILES_AFTER_CLOUD = ("The files to generate are written in this folder and proposed in one pull "
                     "request after the cloud is made.")
FILES_WITH_SERVICES = ("The files to generate (%s) are proposed with the services, after the "
                       "login is prepared (/aleogr:platform-plan).")
WOULD_WRITE = "With confirm=yes, this run writes in this folder: %s."
WAIT_FOR_MERGE = "%s wait for the run after the merge."
NOT_APPLIED_YET = "%s are not applied in this run: they wait for the run after the merge."
FILES_KEPT = ("The files written in this folder in this run are kept (%s): the next run "
              "proposes them.")
FILES_IN_BRANCH = ("The files written in this run are in the local branch %s, not in this "
                   "folder.")
CONTINUE_LINE = "This run goes on in its next command: %s comes next."
INSTANCE_CONTINUE = "Waiting for the shared instance: try %d of %d."
APIS_CONTINUE = "Waiting for the APIs enabled in this run: try %d of %d."
COMMANDS_LIMIT = ("This run reached its limit of eight commands before %s; nothing after it was "
                  "made.")
COMMANDS_LIMIT_HOW = ("this run reached its limit of eight commands: run /aleogr:project-plan, "
                      "and run /aleogr:project-apply confirm=yes when it shows what is left")

ADDRESSES_SHARED_NOT_READY = ("The shared platform, which keeps the DNS key, was not found: "
                              "/aleogr:platform-plan shows what it makes. No address was made.")
ADDRESSES_NOT_READ = "The addresses could not be read or made; nothing after them was made."
KEY_NOT_READY = ("The DNS key of the platform is not ready, so no DNS record was made: "
                 "/aleogr:platform-plan shows it.")
RECORDS_NOT_MADE = ("The DNS records could not be read or made: the read of the DNS key, of "
                    "the zone or of a name failed. /aleogr:project-plan shows what exists.")
ADDRESSES_NOT_ALL_MADE = "The addresses were not all made; nothing after them was made."
WAITING_FOR_CERTIFICATE = " (waiting for the certificate)"

# The rows an environment's sub-steps make, after its own row (`environment <name>`), by
# today's names; a row of hom is named by PP.row_name (environment_row).
ENVIRONMENT_ITEMS = ("apis", "registry", "ci identity", "services", "addresses", "database",
                     "ci secrets")
OWNER_ACTIONS = ("fix by hand", "prepare the login", PP.PREPARE_PLATFORM)
# What the address skills say of a host in mode=apply: a host goes on to its DNS record
# only when its mapping exists; its record is made when it ends `ready` or `created`.
MAPPED = ("ready", "waiting", "created")
# `refused`: Google marked the host's mapping as failed (the name may be in use
# elsewhere). It is not mapped, so no record is ever made for it.
SETUP_STATES = MAPPED + ("blocked", "other", "refused", "failed")
RECORD_MADE = ("ready", "created")
# What the two removing skills say of a host in mode=apply; a host's mapping is removed
# only when its record ended `removed` or was `absent`.
# .claude/settings.json (stage 6.1a): the one file this module writes itself, and only
# when the folder has none.
SETTINGS_WRITTEN = ("This run wrote .claude/settings.json in this folder: it turns off the "
                    "prompt suggestions of Claude Code in this project.")
SETTINGS_TITLE = "Add the settings of Claude Code"
# Stage 6.1b (fault 3 of the 6.1a run): the file holds from the next session.
SETTINGS_NEXT_SESSION = ("The prompt suggestions are off from the next session of Claude Code "
                         "in this folder.")
SETTINGS_NOT_WRITTEN = ("The file .claude/settings.json could not be written in this folder: "
                        "it is not sent.")
REMOVE_STATES = ("absent", "removed", "blocked", "failed")
# What gcp_deploy-remove says in mode=apply of a component's service and of its account,
# as the carry keeps them for a component whose service is gone (stage 6.1b).
COMPONENT_SERVICE_WORDS = ("removed", "absent")
COMPONENT_ACCOUNT_WORDS = ("removed", "absent", "kept", "kept-database", "failed", None)
GONE = ("absent", "removed")
RECORD_APPLY_STATES = RECORD_MADE + ("other", "failed")
# The end of gcp_address-setup's `how`s, which name the skill itself: here the way on
# is this skill.
SETUP_AGAIN_TAIL = ", then run gcp_address-setup again with the same arguments"
# What the plan may say of the two pieces of a host that a write skill is given, and
# whether sub-step 12c has something to make: the plan module's rules (its last line
# says the same), under their names here.
WRITABLE_MAPPING = PP.WRITABLE_MAPPING
WRITABLE_RECORD = PP.WRITABLE_RECORD
writable = PP.writable
makes_addresses = PP.makes_addresses


# How many hosts one call of a write skill is given, at most: a call reads each host and
# makes what is missing of it, and the step limit only stops a new step, so a call with
# every host of twenty tenants could pass the run's deadline (docs/DESIGN.md section 18).
ADDRESS_BATCH = 5


def address_batches(hosts):
    """The hosts five at a time, in their order: the batches of sub-step 12c. A batch
    with nothing missing invokes no skill, so after a continuation (the next command
    plans again) only what is still missing is asked for."""
    hosts = list(hosts)
    return [hosts[i:i + ADDRESS_BATCH] for i in range(0, len(hosts), ADDRESS_BATCH)]


def removal_row(row):
    """A row of what the plan removes, which only confirmRemove confirms: `removals`
    (stage 6.1a) of any environment, or the one row of an environment taken out (stage
    6.1c-2; stage 6.3c: of any environment, `environment hom`)."""
    item_, environment = PP.row_of(row[0])
    return item_ == "removals" or (environment is not None
                                   and row[0] == PP.environment_item(environment)
                                   and row[1] == PP.TAKEN_OUT_STATE)


def environment_row(name):
    """A row of an environment that its sub-steps make: `environment <name>` and the rows
    of ENVIRONMENT_ITEMS, in any environment (stage 6.3a: `apis hom`)."""
    item, environment = PP.row_of(name)
    return environment is not None and (item in ENVIRONMENT_ITEMS
                                        or item == PP.environment_item(environment))


def plan_of(p, environment):
    """The plan of one environment (Plan.of): its rows by today's names, its outputs and
    its pending items. The plan itself for a declaration with one environment (or none),
    for a failed plan and for `environment` None (a row of the project)."""
    if p is None or environment is None or p.failure is not None \
            or len(getattr(p, "environments", None) or []) < 2:
        return p
    return p.of(environment)


def pending_of(name):
    """(the item by today's name, its environment) of a pending item of the plan
    (PP.pending_name's inverse): the environment is None when the name says none (dev's,
    the project's, an address's)."""
    if isinstance(name, str) and not name.startswith("address: "):
        for environment in PP.DECLARED_ENVIRONMENTS[1:]:
            tail = " " + environment
            if name.endswith(tail):
                return name[:-len(tail)], environment
    return name, None


def owner_row(plan, row):
    """A row whose action is the owner's alone: this run makes nothing of it. The row
    addresses that needs attention is not one while a host of it is plainly missing (of
    its own environment)."""
    item, environment = PP.row_of(row[0])
    if item == "addresses" and row[2] == "fix by hand" \
            and makes_addresses(plan_of(plan, environment)):
        return False
    return row[2] in OWNER_ACTIONS


def item(name, how, reason="manual"):
    return {"item": name, "reason": reason, "how": how}


def _out(result):
    o = result.get("outputs") if isinstance(result, dict) else None
    return o if isinstance(o, dict) else {}


def _status(result):
    return result.get("status") if isinstance(result, dict) else None


def _pending(result):
    p = result.get("pending") if isinstance(result, dict) else None
    return [x for x in (p or []) if isinstance(x, dict)]


def _answer(result):
    lines = result.get("answer") if isinstance(result, dict) else None
    return [l for l in (lines or []) if isinstance(l, str) and l.strip()]


def first_sentence(result):
    """The called skill's sentence of its ending: the first line of its answer."""
    lines = _answer(result)
    if lines:
        return lines[0].strip()
    return "%s ended %s." % (result.get("action") or "A skill", _status(result))


def as_how(sentence):
    """A sentence as the start of a `how`: without its final period or its own advice to
    run it again."""
    s = sentence.strip()
    for tail in (", then run this again.", " Run this same skill again.", "."):
        if s.endswith(tail):
            return s[:-len(tail)]
    return s


def _row(plan, name):
    for row in plan.items:
        if row[0] == name:
            return row
    return None


def action(plan, name):
    row = _row(plan, name)
    return row[2] if row else None


def state(plan, name):
    row = _row(plan, name)
    return row[1] if row else None


def _names_of(state_text, prefix):
    if state_text and state_text.startswith(prefix):
        return [n.strip() for n in state_text[len(prefix):].split(",") if n.strip()]
    return []


def removal_text(names, access=()):
    """`the environment <e>` (stage 6.1c-2), `the component <c>` (or `the components
    <c> and <d>`), `the database access of
    <c>` for a component still declared (`access`, stage 6.1c-1), `the database <db>` and
    `the address <host>` (or `the addresses ...`): what a removal names, in that order."""
    environments = [n for n in names if is_environment_name(n)]
    names = [n for n in names if n not in environments]
    components = [n for n in names if "." not in n and "_" not in n and n not in access]
    accessing = [n for n in names if "." not in n and "_" not in n and n in access]
    databases = [n for n in names if "." not in n and "_" in n]
    hosts = [n for n in names if "." in n]
    parts = ["the environment %s" % n[len(ENVIRONMENT_PREFIX):] for n in environments]
    if components:
        parts.append("the component%s %s" % ("" if len(components) == 1 else "s",
                                             _join(components)))
    if accessing:
        parts.append("the database access of %s" % _join(accessing))
    for db in databases:
        parts.append("the database %s" % db)
    if hosts:
        parts.append(PP.addresses_text(hosts))
    return _join(parts)


def component_sentences(project, x, gone=()):
    """The answer's sentences of a component removed (a carry's entry, and `gone`, the
    pieces of it the skills of stage 6.1c-1 removed: `roles`, `user`, `images`): what of
    it was removed, in the order of a removal, then why its account stays, when it
    does."""
    c = x["component"]
    parts = []
    if x["service"] == "removed":
        parts.append("the service %s-%s" % (project, c))
    if "roles" in gone:
        parts.append("its roles")
    if "user" in gone:
        parts.append("its database user")
    if x["account"] == "removed":
        parts.append("its account")
    if "images" in gone:
        parts.append("its images")
    out = []
    if parts:
        out.append(COMPONENT_REMOVED % (c, _join(parts)))
    if x["account"] == "kept-database":
        out.append(PP.ACCOUNT_WAITS_LINE % c)
    elif x["account"] == "kept":
        out.append(PP.KEPT_LINE % c)
    return out


def access_sentences(c, gone):
    """The answer's sentence of a declared component's database access removed (stage
    6.1c-1): its roles and its database user, those that were removed."""
    parts = [w for p, w in (("roles", "its roles"), ("user", "its database user"))
             if p in gone]
    return [ACCESS_REMOVED % (c, _join(parts))] if parts else []


def component_lines(r, project, c):
    """The sentences of gcp_deploy-remove's answer that name the component or its
    service; when none does, its first sentence."""
    pattern = re.compile(r"(?<![a-z0-9-])(?:%s|%s)(?![a-z0-9-])"
                         % (re.escape("%s-%s" % (project, c)), re.escape(c)))
    lines = [l.strip() for l in _answer(r) if pattern.search(l)]
    return lines or [first_sentence(r) or COMPONENTS_NOT_READ]


def _join(parts):
    parts = list(parts)
    if len(parts) <= 1:
        return "".join(parts)
    if len(parts) == 2:
        return "%s and %s" % tuple(parts)
    return "%s, and %s" % (", ".join(parts[:-1]), parts[-1])


class End(Exception):
    """Ends the run with this Result."""

    def __init__(self, result):
        Exception.__init__(self, "end")
        self.result = result


class Continue(Exception):
    """A limit of the run was reached before `what`: end `continue` when the run may,
    otherwise end by `limit()` (the prose's ending of a wait that passed its limit)."""

    def __init__(self, line, limit):
        Exception.__init__(self, "continue")
        self.line = line
        self.limit = limit


# ---------------------------------------------------------------------------
# The carry: what a command gives the next one of the same run


def new_carry():
    return {
        "made": [],  # the answer's lines of the skills that made something, in order
        "repositoryCreated": False,
        "changed": False,  # something was changed by an earlier command
        "cloudChanged": False,  # something was changed in Google Cloud
        "project": None,  # {"id", "how": created|found}: the GCP project of this run
        "apisEnabled": False,  # sub-step 6 ended updated in this run
        "apisTries": 0,  # tries of an unfinished wait for just-enabled APIs
        "apisPolled": False,  # the one poll of sub-steps 7 to 11 was used in this run
        "apisAnswered": None,  # [skill, try] of APIS_WAITED, once the wait ended
        "startAsked": False,  # gcp-cloud-sql_instance-start was invoked in this run
        "startedInstance": False,
        "instanceTries": 0,
        "alreadyStarting": False,  # this run waited for an instance someone else started
        "wroteCode": False,  # step 0a of sub-step 12a wrote files
        "visibilityApplied": None,  # the confirmVisibility this run applied (I1)
        "access": None,  # the item access of gcp_deploy-setup, as it gave it
        "route": [],  # the items route of go_setup in this run
        "lost": None,  # CARRY_LOST_SENTENCE of a carry a command of this run refused
        "publicConfirmed": None,  # the confirmPublic this run applied, sorted (as I1)
        "publicOpened": [],  # the components this run opened to the public
        "closeDone": False,  # the close at once ran to its end in this run
        "closedAtOnce": [],  # the components whose service that pass closed
        "closeNoProject": [],  # the environments whose GCP project that pass did not find
        # The confirmRemove this run was confirmed with, sorted: what its first
        # command's plan removed (a later command's plan no longer lists a host that
        # is already gone).
        "removeConfirmed": None,
        "removed": [],  # the addresses this run removed
        # Stage 6.1b: the close of the tooling's services no longer declared ran to its
        # end, and the components whose service it closed.
        "undeclaredDone": False,
        "undeclaredClosed": [],
        # The components this run removed: [{"component", "service", "account"}], the
        # words of gcp_deploy-remove for what became of each.
        "componentsRemoved": [],
        # Stage 6.1c-1: the removal of the pieces of components and of the database, as
        # the first command that reached it took it from its first plan (new_removal), and
        # how far it went: a later command of the run goes on from there.
        "removal": None,
        # Stage 6.3a: the environment that `project`, `apisEnabled`, `apisTries`,
        # `apisPolled`, `apisAnswered` and `removal` belong to (ENVIRONMENT_FIELDS). The run
        # reads them only while it works in that environment; entering a later one clears
        # them (Apply.enter). A carry with no such key is dev's.
        "environment": PP.DECLARED_ENVIRONMENTS[0],
    }


# What the carry holds of one environment (its `environment`), and, with them, the
# components a removal took out of it (componentsRemoved: their words say what became of
# each in that environment's GCP project).
ENVIRONMENT_FIELDS = ("project", "apisEnabled", "apisTries", "apisPolled", "apisAnswered",
                      "removal")
ENVIRONMENT_CLEARED = ENVIRONMENT_FIELDS + ("componentsRemoved",)


def removal_open(removal):
    """A removal begun and not ended: a phase not run, a component held or kept, a
    database proposed and not gone, or the removal of an environment taken out."""
    if removal is None:
        return False
    return (removal["environment"] is not None
            or any(p not in removal["done"] for p in phases_of(removal))
            or bool(removal["held"]) or bool(removal["kept"])
            or (removal["database"] is not None and removal["databaseGone"] is None))


PIECES = ("service", "roles", "user", "account", "images")  # in the order of a removal
PHASES = ("service", "roles", "start", "database", "users", "accounts", "images")
# Stage 6.1c-2: of an environment taken out, the roles go last. They are the evidence,
# readable while the instance is stopped, that the environment used the database: a run
# cut or halted before them leaves them, and the next plan proposes the database and
# the users again. (No service, account or image is a piece there.)
ENVIRONMENT_ORDER = ("service", "start", "database", "users", "roles", "accounts", "images")
GONE_PIECES = ("roles", "user", "images")  # what the skills of stage 6.1c-1 removed
DATABASE_GONE = ("removed", "gone", "absent")
COPY_RE = re.compile(r"([a-z][a-z0-9_]{0,13}_(?:dev|hom|prd))/[0-9]{8}T[0-9]{6}Z\.sql\.gz")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def new_removal(pieces, database, start, environment=None):
    return {"pieces": pieces, "database": database, "start": start, "done": [],
            "held": [], "usersGone": [], "kept": [], "gone": {}, "copy": None,
            "databaseGone": None, "environment": environment}


def phases_of(removal):
    """The phases of a removal, in the order a run goes through them: stage 6.1c-1's
    (the roles first), or an environment's (the roles last)."""
    return ENVIRONMENT_ORDER if removal["environment"] is not None else PHASES


# Stage 6.1c-2: the removal of an environment taken out, in the carry's `removal`.
ENVIRONMENT_PREFIX = "env:"
ENVIRONMENT_RE = re.compile(r"env:(dev|hom|prd)")  # what confirmRemove names it by
ENVIRONMENT_PHASES = ("hosts", "secrets", "project")  # around the phases of stage 6.1c-1
PROJECT_PLANNED = ("removable", "blocked", "kept", "absent")  # the first plan's word
PROJECT_GONE = ("removed", "absent")
SECRET_GONE = ("removed", "absent")


def new_environment(name, project_id, hosts, secrets, project):
    """What the first plan removes of an environment taken out, and how far the run
    went: the hosts (and those that ended removed or absent), the CI secrets the plan
    read (whether the four ended removed or absent, and those this run removed), the
    plan's word of the GCP project (only `removable` lets the run delete it) and what
    became of it."""
    return {"name": name, "projectId": project_id, "hosts": hosts, "hostsGone": [],
            "secrets": secrets, "secretsGone": False, "secretsRemoved": [],
            "project": project, "projectGone": None, "done": []}


def _secret_names(v, environment=PP.TAKEN_OUT):
    """True for a list of the four CI secrets' names of `environment`, each once, in their
    order."""
    return _ordered(v, common.ci_secret_names(environment))


def _valid_environment(e, name=PP.TAKEN_OUT):
    """The carry's `removal.environment` as new_environment writes it, of the environment
    `name` (stage 6.3c: the carry's own; dev's alone before)."""
    if e is None:
        return True
    if not isinstance(e, dict) or set(e) != set(new_environment("", None, [], [], "")):
        return False
    if e["name"] != name or name not in PP.DECLARED_ENVIRONMENTS:
        return False
    pid = e["projectId"]
    if pid is not None and not (isinstance(pid, str) and PROJECT_ID_RE.fullmatch(pid)):
        return False
    named = PROJECT_ENVIRONMENT_RE.match(pid) if pid is not None else None
    if named is not None and named.group(1) != name:
        return False  # the GCP project of another environment (stage 6.3c)
    if not _host_names(e["hosts"]) or e["hosts"] != sorted(e["hosts"]) \
            or not _host_names(e["hostsGone"]) \
            or not all(h in e["hosts"] for h in e["hostsGone"]):
        return False
    if not _secret_names(e["secrets"], name) or not _secret_names(e["secretsRemoved"], name) \
            or type(e["secretsGone"]) is not bool:
        return False
    if e["project"] not in PROJECT_PLANNED or e["projectGone"] not in (None,) + PROJECT_GONE:
        return False
    if e["projectGone"] == "removed" and (e["project"] != "removable" or pid is None
                                          or not e["secretsGone"]
                                          or set(e["hostsGone"]) != set(e["hosts"])):
        return False  # never said removed past the gate
    return _ordered(e["done"], ENVIRONMENT_PHASES)


def _ordered(v, order):
    """True for a list of words of `order`, each once, in that order."""
    return (isinstance(v, list) and all(x in order for x in v)
            and v == [x for x in order if x in v])


def _valid_removal(x, name=PP.TAKEN_OUT):
    """The carry's `removal` as new_removal writes it and this module fills it; the
    removal of an environment only of `name`, the carry's environment (stage 6.3c)."""
    if x is None:
        return True
    if not isinstance(x, dict) or set(x) != set(new_removal({}, None, False)):
        return False
    pieces = x["pieces"]
    environment = x["environment"]
    if not _valid_environment(environment, name):
        return False
    if environment is not None and not all(
            isinstance(v, list) and _ordered(v, ("roles", "user"))
            for v in (pieces.values() if isinstance(pieces, dict) else [None])):
        return False  # of an environment, only the database access is a component's piece
    if not isinstance(pieces, dict) \
            or not pieces and x["database"] is None and environment is None \
            or len(pieces) > MAX_CARRIED_LINES or not all(
                isinstance(c, str) and COMPONENT_RE.fullmatch(c) and v
                and _ordered(v, PIECES) for c, v in pieces.items()):
        return False
    if x["database"] is not None and not is_database_name(x["database"]):
        return False
    if type(x["start"]) is not bool or not _ordered(x["done"], phases_of(x)):
        return False
    if environment is not None and environment["projectGone"] == "removed" and (
            x["database"] is not None or any("user" in v for v in pieces.values())) \
            and not all(p in x["done"] for p in ("database", "users", "roles")):
        return False  # never said removed with a phase of the database's not run
    for key in ("held", "usersGone", "kept"):
        if not _component_names(x[key]) or not all(c in pieces for c in x[key]):
            return False
    gone = x["gone"]
    if not isinstance(gone, dict) or not all(
            c in pieces and v and _ordered(v, GONE_PIECES) for c, v in gone.items()):
        return False
    copy = x["copy"]
    if copy is not None and not (
            isinstance(copy, list) and len(copy) == 2 and all(isinstance(v, str) for v in copy)
            and COPY_RE.fullmatch(copy[0]) and COPY_RE.fullmatch(copy[0]).group(1)
            == x["database"] and DATE_RE.fullmatch(copy[1])):
        return False
    if x["databaseGone"] not in (None,) + DATABASE_GONE \
            or (x["databaseGone"] is not None and x["database"] is None) \
            or (copy is not None and x["databaseGone"] not in ("removed", "gone")):
        return False
    return True


# What a carried file may hold (_valid_carry): exactly what this module writes.
LOST_SENTENCES = tuple(common.CARRY_LOST_SENTENCE.format(why=why)
                       for why in common.CARRY_REFUSALS.values())
PROJECT_ID_RE = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")  # as the skills require it
LINE_STATUSES = ("created", "updated", "pending", "failed", "removed")
# Every skill this module calls, by the name its line gives it.
CALLED_SKILLS = (
    "github_checkout-setup", "github_repo-create", "github_repo-configure",
    "github_branch-protect", "github_ci-setup", "github_pull-request-open",
    "github_repo-describe", "github_variables-set", "go_setup",
    "gcp_environment-create", "gcp_services-enable", "gcp_ci-identity-setup",
    "gcp_deploy-setup", "gcp_environment-describe",
    "gcp-artifact-registry_repository-create", "gcp-artifact-registry_cleanup-configure",
    "gcp-artifact-registry_access-grant", "gcp-cloud-sql_instance-switch-setup",
    "gcp-cloud-sql_instance-start", "gcp-cloud-sql_database-describe",
    "gcp-cloud-sql_admin-setup", "gcp-cloud-sql_database-create",
    "gcp-cloud-sql_access-grant",
    "gcp_address-setup", "cloudflare_record-add",
    "cloudflare_record-remove", "gcp_address-remove", "gcp_deploy-remove",
    "gcp-cloud-sql_access-remove", "gcp-cloud-sql_database-remove",
    "gcp-artifact-registry_images-remove",
    "github_variables-remove", "gcp_environment-remove",
)
# The one key=value a line may name, by skill.
LINE_QUALIFIERS = {"go_setup": re.compile(r"component=[a-z][a-z0-9-]{0,62}"),
                   "github_branch-protect": re.compile(r"checks=ci"),
                   "gcp_deploy-setup": re.compile(r"closeOnly=yes")}
LINE_RE = re.compile(r"([a-z0-9_-]+)(?: ([A-Za-z]+=[^ :]+))?: ([a-z]+)")
ACCESS_ITEM = {"item": "access", "reason": "manual",
               "how": "/aleogr:project-access person=<e-mail>"}
ROUTE_HOW_RE = re.compile(
    r'add the line mux\.HandleFunc\("GET /db", dbCheck\) to the router in '
    r"([A-Za-z0-9._/-]{1,200})/main\.go; until then the tests of \1/db_test\.go, which "
    r"expect the route, fail")
MAX_CARRIED_LINES = 64
COMPONENT_RE = re.compile(r"[a-z][a-z0-9-]{0,19}")  # a component's name, as declared
HOST_RE = re.compile(common.HOST_RE)  # an address, as the address skills take it
# A database's name, `<project>_<environment>` (the project's `-` written `_`): the rule of
# database names of the shared module's writes (common._DATABASE).
DATABASE_RE = re.compile(r"[a-z][a-z0-9_]{0,13}_(?:dev|hom|prd)")


def _component_names(v):
    """True for a list of components' names, each once (what a carry may hold)."""
    return (isinstance(v, list) and len(v) <= MAX_CARRIED_LINES and len(set(
        x for x in v if isinstance(x, str))) == len(v)
        and all(isinstance(x, str) and COMPONENT_RE.fullmatch(x) for x in v))


def _host_names(v):
    """True for a list of addresses, each once (what a carry may hold)."""
    return (isinstance(v, list) and len(v) <= MAX_CARRIED_LINES
            and all(isinstance(x, str) and HOST_RE.fullmatch(x) for x in v)
            and len(set(v)) == len(v))


def valid_line(line):
    """True for a line `<skill>[ <key>=<value>]: <status>` of a skill this module calls,
    with a status a called skill gives."""
    if not isinstance(line, str):
        return False
    m = LINE_RE.fullmatch(line)
    if not m or m.group(1) not in CALLED_SKILLS or m.group(3) not in LINE_STATUSES:
        return False
    qualifier = LINE_QUALIFIERS.get(m.group(1))
    if m.group(2) is None:
        return True
    return qualifier is not None and qualifier.fullmatch(m.group(2)) is not None


def _is_int(v, low, high):
    return type(v) is int and low <= v <= high


PROJECT_ENVIRONMENT_RE = re.compile(r"aleogr-(dev|hom|prd)-")  # the id names its environment
OTHER_ENVIRONMENT_PROJECT = ("The GCP project %s given for %s is of another environment: "
                             "nothing was made in it.")


def _valid_carry(c, environments=None):
    """The carry as this module wrote it, or None when anything in it is not what this
    module writes (a file edited by hand): then the run goes on as a new one. Exactly the
    keys of new_carry, each of its type and within its range. A carry written before
    stage 6.3a has no `environment`: it is dev's. Its `environment` is one of
    `environments` (the declaration's; by default every environment the tooling
    declares), and nothing of another environment is in it."""
    base = new_carry()
    if isinstance(c, dict) and "environment" not in c:
        c = dict(c, environment=base["environment"])
    if not isinstance(c, dict) or set(c) != set(base):
        return None
    environment = c["environment"]
    if not isinstance(environment, str) or environment not in PP.DECLARED_ENVIRONMENTS:
        return None
    # Stage 6.3c: an environment no longer declared only while the carry holds nothing
    # of it but its removal as an environment taken out: a GCP project created or found,
    # APIs awaited, a component removed there, or no removal at all, is refused (a run
    # enters such an environment only to remove it: Apply.taken_out_removal).
    taken = environment not in (environments or PP.DECLARED_ENVIRONMENTS)
    flags = ("repositoryCreated", "changed", "cloudChanged", "apisEnabled", "apisPolled",
             "startAsked", "startedInstance", "alreadyStarting", "wroteCode", "closeDone",
             "undeclaredDone")
    if any(type(c[k]) is not bool for k in flags):
        return None
    if not _is_int(c["instanceTries"], 0, INSTANCE_TRIES) \
            or not _is_int(c["apisTries"], 0, API_TRIES):
        return None
    made = c["made"]
    if not isinstance(made, list) or len(made) > MAX_CARRIED_LINES \
            or not all(valid_line(l) for l in made) or len(set(made)) != len(made):
        return None
    project = c["project"]
    if project is not None and not (
            isinstance(project, dict) and set(project) == {"id", "how"}
            and isinstance(project["id"], str) and PROJECT_ID_RE.fullmatch(project["id"])
            and project["how"] in ("created", "found")):
        return None
    named = PROJECT_ENVIRONMENT_RE.match(project["id"]) if project is not None else None
    if named is not None and named.group(1) != environment:
        return None  # a GCP project of another environment
    answered = c["apisAnswered"]
    if answered is not None and not (
            isinstance(answered, list) and len(answered) == 2
            and answered[0] in CALLED_SKILLS + ("aleogr:project-plan",)
            and _is_int(answered[1], 2, API_TRIES)):
        return None
    if c["visibilityApplied"] not in (None, "public", "private"):
        return None
    if c["access"] is not None and c["access"] != ACCESS_ITEM:
        return None
    if c["lost"] is not None and c["lost"] not in LOST_SENTENCES:
        return None
    if not _component_names(c["publicOpened"]) or not _component_names(c["closedAtOnce"]):
        return None
    if not _component_names(c["closeNoProject"]):  # environments' names, each once
        return None
    confirmed = c["publicConfirmed"]
    if confirmed is not None and not (_component_names(confirmed) and confirmed
                                      and confirmed == sorted(confirmed)):
        return None
    if not _host_names(c["removed"]):
        return None
    confirmed = c["removeConfirmed"]
    if confirmed is not None and not (
            isinstance(confirmed, list) and confirmed
            and len(confirmed) <= MAX_CARRIED_LINES
            and all(is_removal_name(x) for x in confirmed)
            and len(set(confirmed)) == len(confirmed)
            and confirmed == removal_order(confirmed)):
        return None
    if not _component_names(c["undeclaredClosed"]):
        return None
    gone = c["componentsRemoved"]
    if not isinstance(gone, list) or len(gone) > MAX_CARRIED_LINES or not all(
            isinstance(x, dict) and set(x) == {"component", "service", "account"}
            and isinstance(x["component"], str) and COMPONENT_RE.fullmatch(x["component"])
            and x["service"] in COMPONENT_SERVICE_WORDS
            and x["account"] in COMPONENT_ACCOUNT_WORDS for x in gone) \
            or len(set(x["component"] for x in gone)) != len(gone):
        return None
    if not _valid_removal(c["removal"], environment):
        return None  # an environment's removal is of the carry's environment alone
    if taken and (c["project"] is not None or c["apisEnabled"] or c["apisTries"]
                  or c["apisPolled"] or c["apisAnswered"] is not None or gone
                  or c["removal"] is None or c["removal"]["environment"] is None):
        return None  # work of an environment no longer declared, or none of its removal
    route = c["route"]
    if not isinstance(route, list) or len(route) > MAX_CARRIED_LINES or not all(
            isinstance(x, dict) and set(x) == {"item", "reason", "how"}
            and x["item"] == "route" and x["reason"] == "manual"
            and isinstance(x["how"], str) and ROUTE_HOW_RE.fullmatch(x["how"])
            for x in route):
        return None
    return dict(c)


# ---------------------------------------------------------------------------
# The arguments


def validate_args(args):
    """None, or the one sentence of the first argument that breaks a rule."""
    for k in args:
        if k not in ("confirm", "confirmVisibility", "confirmPublic", "confirmRemove"):
            return ARGUMENT_UNKNOWN % k
    if "confirm" in args and args["confirm"] != "yes":
        return CONFIRM_INVALID
    if "confirmVisibility" in args and args["confirmVisibility"] not in ("public", "private"):
        return VISIBILITY_INVALID
    if "confirmPublic" in args and public_argument(args["confirmPublic"]) is None:
        return PUBLIC_INVALID
    if "confirmRemove" in args and remove_argument(args["confirmRemove"]) is None:
        return REMOVE_INVALID
    return None


def removal_order(names):
    """Environments (`env:<name>`, stage 6.1c-2) sorted, then components (a name with no
    dot and no `_`, by the rule of component names) sorted, then databases (a name with
    `_`, stage 6.1c-1) sorted, then hosts (with a dot) sorted: the order in which the
    plan's `removes` lists them and confirmRemove names them (stage 6.1b)."""
    names = list(names)
    plain = [n for n in names if not is_environment_name(n)]
    return (sorted(n for n in names if is_environment_name(n))
            + sorted(n for n in plain if "." not in n and "_" not in n)
            + sorted(n for n in plain if "." not in n and "_" in n)
            + sorted(n for n in plain if "." in n))


def is_environment_name(n):
    """`env:` then an environment's name: how confirmRemove names an environment taken
    out (stage 6.1c-2). A component's, a database's and a host's name hold no `:`."""
    return isinstance(n, str) and n.startswith(ENVIRONMENT_PREFIX)


def is_database_name(n):
    """A database's name, `<project>_<environment>` by the rule of database names."""
    return isinstance(n, str) and "." not in n and DATABASE_RE.fullmatch(n) is not None


def is_removal_name(n):
    """An environment's name (`env:` first, stage 6.1c-2), a component's (no dot, no
    `_`), a database's (a `_`, stage 6.1c-1) or a host's (a dot): what confirmRemove may
    name."""
    if not isinstance(n, str):
        return False
    if is_environment_name(n):
        return ENVIRONMENT_RE.fullmatch(n) is not None
    if "." in n:
        return HOST_RE.fullmatch(n) is not None
    if "_" in n:
        return DATABASE_RE.fullmatch(n) is not None
    return COMPONENT_RE.fullmatch(n) is not None


def remove_argument(value):
    """The environments, the components, the databases and the addresses `confirmRemove`
    names, in removal_order, or None when it is not one or more names, each once,
    separated by commas: a name that starts with `env:` is an environment's; one with a
    dot a host's; one with `_` a database's, by the rule of database names; any other a
    component's, by the rule of component names."""
    names = value.split(",") if isinstance(value, str) else []
    if not names or len(names) > MAX_CARRIED_LINES or len(set(names)) != len(names) \
            or not all(is_removal_name(n) for n in names):
        return None
    return removal_order(names)


def public_argument(value):
    """The components `confirmPublic` names, sorted, or None when it is not one or more
    names of components, each once, separated by commas."""
    names = value.split(",") if isinstance(value, str) else []
    if not names or len(set(names)) != len(names) \
            or not all(COMPONENT_RE.fullmatch(n) for n in names):
        return None
    return sorted(names)


def read_declaration_bytes():
    try:
        with open(DECLARATION, "rb") as f:
            return f.read()
    except OSError:
        return b""


# ---------------------------------------------------------------------------
# The run


class Apply(object):
    """One command of a run: the steps of the SKILL.md as methods."""

    def __init__(self, args, ctx, carry, plan_fn=None, call_fn=None, lost=None):
        self.args = dict(args)
        self.ctx = ctx
        self.carry = carry
        self._plan_fn = plan_fn or (lambda a: PP.plan(a, ctx, again=self.again()))
        self._call_fn = call_fn or (lambda command, skill, a, read_only:
                                    common.call_plugin(command, skill, a,
                                                       read_only=read_only,
                                                       caller=ctx.plugin))
        self.confirm = args.get("confirm") == "yes"
        self.visibility_arg = args.get("confirmVisibility")
        # confirmPublic: the components named, sorted (None: not given).
        self.public_arg = (public_argument(args["confirmPublic"])
                           if "confirmPublic" in args else None)
        # confirmRemove: the addresses named, sorted (None: not given).
        self.remove_arg = (remove_argument(args["confirmRemove"])
                           if "confirmRemove" in args else None)
        # A carry refused by this command, or by an earlier one of the run (carried in
        # `lost`): the sentence is in the run's last answer, once, whichever command
        # gives it.
        if lost:
            carry["lost"] = lost
        self.sentences = [carry["lost"]] if carry["lost"] else []
        self.first = None  # the plan of step 1
        # The plan whose declaration is the folder's: the first, then the one made
        # after the folder's update (the update rewrites the declaration).
        self.source = None
        self.plan = None  # the plan whose items are applied
        self.db_plan = None  # the database's plan of sub-step 12a
        self.last = None  # the last plan this run invoked
        self.urls_plan = None  # the last plan that read the services
        self.pull_request = None
        self.pending_extra = []  # the pull request skill's own items, ...
        self.start_unknown = False
        self.account = None  # outputs.account of sub-step 10
        self.provider = None  # outputs.provider of sub-step 10
        self.registry_created = False
        self.identity_changed = False
        self.shared_project_id = None
        self.go_done = set()  # components whose go_setup ran in this run
        self.written = []  # files written in this folder in this run
        self.github_unchanged_only = True  # every step of step 4 ended unchanged
        self.values = {}
        # Stage 6.3a: the environment the run works in (enter), the carry's at first, and
        # the plan of that environment its sub-steps and its removal read (plan_of).
        self.env = carry["environment"]
        self.here = None
        self.cloud_changes = 0  # the changes to Google Cloud this command made
        self.cloud_seen = 0  # ... when the environment's steps began
        if carry["apisAnswered"]:
            self.sentences.append(APIS_WAITED % tuple(carry["apisAnswered"]))
        # What an earlier command of this run closed or opened: said in the last answer.
        self.say_closed()
        self.say_opened()
        self.say_removed()
        self.register_abort()

    # -- small helpers --------------------------------------------------------

    @property
    def made(self):
        return self.carry["made"]

    @property
    def project(self):
        """The GCP project this run created or found, while the run works in its
        environment; None in any other."""
        return self.carry["project"] if self.in_carry() else None

    @property
    def apis_enabled(self):
        """Sub-step 6 enabled APIs in this run, in the environment the run works in."""
        return self.carry["apisEnabled"] if self.in_carry() else False

    @property
    def removal(self):
        """The carry's removal, while the run works in its environment; None in any
        other."""
        return self.carry["removal"] if self.in_carry() else None

    def in_carry(self):
        """The run works in the environment the carry's fields belong to."""
        return self.carry["environment"] == self.env

    # -- the environments (stage 6.3a) -----------------------------------------

    def environments(self):
        """The declared environments, in order (dev first); [] without `environments`."""
        d = self.decl()
        return d.environment_names if d is not None else []

    def taken_out(self):
        """Stage 6.3c: the environments taken out after the declared ones (hom), in order:
        those this command's first plan found (PP.taken_out), then the carry's when it is
        an environment no longer declared whose removal the run began (a first plan that
        no longer finds it stops that removal: environment_removal_step)."""
        p = self.first
        out = list(PP.taken_out(p)) if p is not None and p.failure is None else []
        e = self.carry["environment"]
        R = self.carry["removal"]
        if e not in out and e not in self.environments() and e != PP.TAKEN_OUT \
                and R is not None and R["environment"] is not None:
            out.append(e)
        return out

    def order(self):
        """Every environment the run may work in, in the order it goes through them: the
        declared ones (dev taken out when none is declared), then those taken out after
        them (stage 6.3c)."""
        names = list(self.environments())
        if not names and PP.environment_out(self.decl()):
            names = [PP.TAKEN_OUT]
        return names + [e for e in self.taken_out() if e not in names]

    def env_views(self, p):
        """[(environment, its plan)] of the plan `p`, in order: one entry, `p` itself, for
        a declaration with one environment (or none) and for a failed plan."""
        environments = list(getattr(p, "environments", None) or [])
        if p is None or p.failure is not None or len(environments) < 2:
            d = getattr(getattr(p, "reads", None), "decl", None)
            names = (d.environment_names if d is not None else []) or [PP.TAKEN_OUT]
            return [(names[0], p)]
        return [(e, p.of(e)) for e in environments]

    def named(self, name):
        """The name of an item of the environment the run works in: a row's (and the DNS
        key's) by PP.pending_name, `registry hom`; dev's as today."""
        if name in PP.ENVIRONMENT_ROW_ITEMS or name == "dns key":
            return PP.pending_name(name, self.env)
        return name

    def may_enter_next(self):
        """The run may leave the carry's environment for another one in this run: it
        holds nothing there that a next command must recall. Otherwise the run ends as
        today, and the next run finds that environment with nothing to do."""
        return (self.carry["project"] is None and not self.carry["apisEnabled"]
                and not removal_open(self.carry["removal"]))

    def enter(self, environment):
        """The run works in `environment` from here. When the carry's fields are of
        another environment they are cleared and name this one (only once
        may_enter_next allowed it); what this command learnt of the other environment
        (its project's id, its CI identity, the sentences of its removal) is dropped."""
        if self.carry["environment"] != environment:
            fresh = new_carry()
            for k in ENVIRONMENT_CLEARED:
                self.carry[k] = fresh[k]
            self.carry["environment"] = environment
            self.register_abort()
        if self.env != environment:
            self.env = environment
            self.here = None
            self.project_id = None
            self.account = None
            self.provider = None
            self.registry_created = False
            self.identity_changed = False
            self.env_updated = False
            self.dbnames = ()
            self.removal_said = ()  # said: they stay in this command's answer

    def go_to(self, environment, idle):
        """Before the steps (or the removal) of `environment`: True when the run works
        there now, having entered it; False when it may not, and nothing after it is done
        in this run (the last plan names what is left); None when it is passed over.
        `idle`: the environment has nothing to do. The carry's environment is always
        entered; another one only by may_enter_next. One before the carry's (a later
        command of a run that went on in a later environment) is passed over when it is
        idle, or when the run may not leave the carry's, so that it never touches the
        carry and the carry's environment is still worked in."""
        if environment == self.carry["environment"]:
            self.enter(environment)
            return True
        names = self.order()
        current = self.carry["environment"]
        before = (current in names and environment in names
                  and names.index(environment) < names.index(current))
        if idle and before:
            return None
        if not self.may_enter_next():
            return None if before else False
        self.enter(environment)
        return True

    def each_environment(self, idle, step):
        """`step()` in each declared environment, in order, each entered by go_to;
        `idle(environment)`: it has nothing to do there."""
        for environment in self.environments():
            entered = self.go_to(environment, idle(environment))
            if entered is None:
                continue
            if not entered:
                return
            step()

    @property
    def changed(self):
        return self.carry["changed"]

    def mark_changed(self, cloud=False):
        self.carry["changed"] = True
        if cloud:
            self.carry["cloudChanged"] = True
            self.cloud_changes += 1

    def add_line(self, line):
        """A line `<skill>: <status>`, once. A line `<skill>: failed` that a limit of the
        run left (cut) gives way to the same skill's `created` or `updated` that a later
        command of the run found."""
        if line in self.made:
            return
        name, _, st = line.rpartition(": ")
        if st in ("created", "updated") and "%s: failed" % name in self.made:
            self.made[self.made.index("%s: failed" % name)] = line
        else:
            self.made.append(line)
        self.register_abort()

    def register_abort(self):
        """What an aborted run (the time limit, an unexpected error) says this run made:
        the lines of the skills, the creation's line, and the start's sentence once the
        start was asked for (ctx.on_abort; the shared module prints them in place of its
        own sentence of what was written)."""
        lines = list(self.made) + self.creates_line()
        if self.carry["startedInstance"] or self.carry["startAsked"]:
            lines.append(START_SENTENCE)
        self.ctx.on_abort(lines)

    def creates_line(self):
        """[the creation's line] when this run created a GCP project (of the carry's
        environment), else []."""
        p = self.carry["project"]
        if p and p["how"] == "created":
            return [CREATES_SENTENCE % self.carry["environment"]]
        return []

    def start_unknown_now(self):
        """The start was asked for in this run and its outcome is not known (the start
        was cut by a limit of the run, and no later read told)."""
        return self.carry["startAsked"] and not self.carry["startedInstance"]

    def start_took(self):
        """The instance this run asked to start is found starting or running: it is this
        run's start."""
        self.carry["startedInstance"] = True
        self.mark_changed(cloud=True)
        self.add_line("gcp-cloud-sql_instance-start: updated")
        self.register_abort()

    def visibility_applied_earlier(self):
        """confirmVisibility=<value> names the visibility this run already applied (an
        earlier command of it): its check against the plan is then skipped. It confirms
        nothing by itself: the run goes on under the same confirmVisibility it was given."""
        return bool(self.visibility_arg) \
            and self.carry["visibilityApplied"] == self.visibility_arg

    def public_applied_earlier(self):
        """confirmPublic names what this run already opened, or was opening when a limit
        of the run ended the skill (an earlier command of it): its check against the plan
        is then skipped, as visibility_applied_earlier."""
        return self.public_arg is not None \
            and self.carry["publicConfirmed"] == self.public_arg

    def remove_applied_earlier(self):
        """confirmRemove names what the first command of this run was confirmed to
        remove (its first plan listed exactly these): its check against the plan of a
        later command, which no longer lists a host already removed, is then skipped,
        as public_applied_earlier. It removes nothing by itself: each command removes
        only what its own first plan still lists, among these."""
        return self.remove_arg is not None \
            and self.carry["removeConfirmed"] == self.remove_arg

    def say_removed(self):
        hosts = self.carry["removed"]
        if hosts:
            self.say(REMOVED_SENTENCE, REMOVED_SENTENCE % PP.addresses_text(sorted(hosts)))

    def say_closed(self):
        names = self.carry["closedAtOnce"]
        if not names:
            return
        services = _join("the service of %s" % n for n in names)
        if self.source is not None and (PP.environment_out(self.decl())
                                        or self.out_closes(self.source)
                                        or PP.taken_out(self.source)):
            # Stage 6.1c-2: of an environment taken out, before the merge and after it
            # (stage 6.3c: hom's too).
            start = CLOSED_AT_ONCE.split("%s")[0]
            self.sentences = [x for x in self.sentences if not x.startswith(start)]
            self.say(ENVIRONMENT_CLOSED, ENVIRONMENT_CLOSED % services)
        else:
            self.say(CLOSED_AT_ONCE, CLOSED_AT_ONCE % services)

    def say_no_project(self, names):
        """The close at once found no GCP project in these environments: one line each,
        with the components it was to close (the plan's `closes`)."""
        for environment in self.carry["closeNoProject"]:
            sentence = CLOSE_NO_PROJECT % (environment, _join(names))
            if sentence not in self.sentences:
                self.sentences.append(sentence)

    def say_opened(self):
        names = self.carry["publicOpened"]
        if names:
            self.say(OPENED_SENTENCE, OPENED_SENTENCE % _join(names))

    def say(self, form, sentence):
        """A sentence of the run said once: it takes the place of an earlier one of the
        same form (the list it names grew)."""
        start = form.split("%s")[0]
        self.sentences = [x for x in self.sentences if not x.startswith(start)]
        self.sentences.append(sentence)

    def decl(self):
        return self.source.reads.decl if self.source is not None else None

    def again(self):
        """This skill as the owner ran it: `/aleogr:project-apply` and the arguments it
        was given, in their order (validated: confirm, confirmVisibility, confirmPublic
        and confirmRemove only)."""
        return " ".join(["/aleogr:project-apply"]
                        + ["%s=%s" % (k, v) for k, v in self.args.items()])

    def defaults(self, dotted):
        return PP.Defaults(self.ctx.plugin_path("defaults.json")).get(dotted, "scalar")

    def make_plan(self, args, what="the plan", step=True):
        if step:
            self.check_step(what)
        p = self._plan_fn(args)
        self.last = p
        if p.failure is None and p.outputs.get("urls") is not None:
            self.urls_plan = p
        # The shared instance, as any declared environment's view read it (a start asked
        # in hom is found by hom's database when dev's is not read).
        if self.start_unknown_now() and p.failure is None and any(
                ((v.outputs.get("database") or {}).get("instanceState")
                 in ("starting", "running")) for _e, v in self.env_views(p)):
            self.start_took()
        return p

    def plan_args(self):
        """The plan's arguments: the GCP project this run created or found (the plan
        gives it to the environment its id names), and readCloud."""
        a = {}
        if self.carry["project"]:
            a["projectId"] = self.carry["project"]["id"]
        if self.carry["wroteCode"]:
            a["readCloud"] = "yes"
        return a

    def check_step(self, what):
        """Before a step (a call, or a plan after the first): the step limit, which never
        holds the first step after this command's first plan (ctx.step_allowed), so every
        command of a run makes at least one step."""
        if self.ctx.step_allowed():
            return
        raise Continue(CONTINUE_LINE % what, lambda: self.commands_limit(what))

    def call(self, command, skill, a, read_only=False, what=None, step=True, line=None,
             on_cut=None):
        """Invoke a skill (another plugin's command); a limit of the run that ended it
        ends this command `continue`. `step`: the step limit is checked first (not for
        the tries of a wait, which only the clock ends). `line`: the name of its line
        (default the skill's name). `on_cut(result)`: called when a limit ended it."""
        if step:
            self.check_step(what or skill)
        r = self._call_fn(command, skill, a, read_only)
        if isinstance(r, dict) and r.get("callError") == "version":
            # A command of another suite: nothing else is run, said once, and the item is
            # this skill as the owner ran it.
            self.end("failed", [item("plugins", self.again())], sentences=[first_sentence(r)])
        if common.ended_by_limit(r):
            self.cut_line(line or skill, r, cloud=command != GH and command != GO)
            if on_cut is not None:
                on_cut(r)
            raise Continue(CONTINUE_LINE % (what or skill),
                           lambda: self.commands_limit(what or skill))
        return r

    def cut_line(self, name, r, cloud):
        """A called command that a limit of the run ended, having changed something (its
        status `created` or `updated`, or the writes it had already run before it was
        aborted): its line, with the status it gave, once."""
        st = _status(r)
        if st in ("created", "updated"):
            self.add_line("%s: %s" % (name, st))
            self.mark_changed(cloud=cloud)
        elif wrote_before_abort(r):
            self.add_line("%s: %s" % (name, st if st in LINE_STATUSES else "failed"))
            self.mark_changed(cloud=cloud)

    def note(self, name, result):
        """The answer's line of a skill of step 4 that changed something."""
        if _status(result) in ("created", "updated"):
            self.add_line("%s: %s" % (name, _status(result)))
            self.github_unchanged_only = False

    def stop_line(self, name, result):
        """The line of a skill that stopped the run."""
        if _status(result) not in ("unchanged", None):
            self.add_line("%s: %s" % (name, _status(result)))

    def creation_wait(self):
        """The `how` of a run that created or found a GCP project (of the carry's
        environment): wait until the plan shows it."""
        p = self.carry["project"]
        if not p:
            return None
        return CREATION_WAIT % (p["id"], p["how"],
                                PP.environment_item(self.carry["environment"]))

    def apply_how(self, cause):
        """The `how` of a stop in sub-steps 5 to 11: the cause, then the way on."""
        if self.project:
            return "%s; %s" % (cause, self.creation_wait())
        return "%s, then run %s" % (cause, CONFIRM_HOW)

    def status(self, base):
        """The status of an ending, from what was changed in this run (every command of
        it) and the ending's own status. A removal that waits for its confirmation
        makes the ending `pending`, whatever else the run made (stage 6.1b): it is
        never `updated`."""
        st = self.changed_status(base)
        if self.removal_waiting() and st in ("updated", "unchanged", "created"):
            return "pending"
        return st

    def removal_waiting(self):
        """What a confirmed run with no confirmRemove leaves to remove: what this
        command's first plan removes, or else what the last plan of the run removes (a
        service the run closed may be removable once closed). [] when nothing waits."""
        if not self.confirmed() or self.remove_arg is not None:
            return []
        if self.waiting_removal:
            return list(self.waiting_removal)
        if self.last is not None and self.last.failure is None:
            return self.removes(self.last)
        return []

    def changed_status(self, base):
        if self.carry["repositoryCreated"]:
            return "created"
        if self.changed:
            return "updated" if base in ("unchanged", "pending", "failed") else base
        return base

    # -- the answer -----------------------------------------------------------

    def outputs(self):
        d = self.decl()
        last = self.last
        failed = last is None or last.failure is not None
        exists = self.carry["repositoryCreated"]
        if last is not None and not failed:
            exists = exists or bool(last.reads.exists)
        elif self.first is not None and self.first.failure is None:
            exists = exists or bool(self.source.reads.exists)
        return {
            "project": d.name if d else None,
            "repository": d.full if d else None,
            "url": ("https://github.com/%s" % d.full) if (d and exists) else None,
            "items": [] if failed else list(last.outputs["items"]),
            "pullRequest": ({"number": self.pull_request["number"],
                             "url": self.pull_request["url"]}
                            if self.pull_request else None),
        }

    def cost(self):
        if self.carry["startedInstance"]:
            return dict(STARTED_COST)
        if self.start_unknown or self.start_unknown_now():
            return dict(START_UNKNOWN_COST)
        return dict(NO_COST)

    def table_lines(self, plan):
        if plan is None:
            return []
        lines = PP.answer_lines(plan)
        if plan.failure is not None and self.carry["closedAtOnce"]:
            # A failed plan of an environment taken out whose open services this run
            # closed: its lines that they are open are no longer true.
            lines = [l for l in lines if l not in PP.closes_lines(plan.reads)]
        if plan.failure is None:
            # The first environment's: its services are the ones the deploy jobs reach.
            first = (getattr(plan, "environments", None) or [PP.TAKEN_OUT])[0]
            row = _row(plan, PP.environment_item(first))
            # Only when the services were read and none answers: before the merge, and
            # before the GCP project exists, they are not read, and nothing is said.
            if row is not None and not removal_row(row) and plan.outputs.get("urls") == {}:
                lines.append(NOTHING_DEPLOYED)
        return lines

    def address_lines(self):
        lines = []
        if self.pull_request:
            lines.append(self.pull_request["url"])
        source = self.urls_plan
        if self.last is not None and self.last.failure is None \
                and self.last.outputs.get("urls") is not None:
            source = self.last
        d = self.decl()
        if source is not None and d is not None:
            # The first environment's lines as today; then, under `In <environment>:`,
            # each later one's (stage 6.3a).
            for i, (environment, view) in enumerate(self.env_views(source)):
                own = self.url_lines(d, view.outputs)
                if i and own:
                    lines.append("In %s:" % environment)
                lines += own
        if self.last is not None and self.last.failure is None:
            waiting = _names_of(state(self.last, "services"), "waiting for the first deploy: ")
            if waiting:
                lines.append(PLACEHOLDER_LINE % ", ".join(waiting))
        return lines

    @staticmethod
    def url_lines(d, outputs):
        """The addresses of one environment's services, from its plan's outputs."""
        lines = []
        urls = outputs.get("urls") or {}
        # A component with an address has a second line: its own name, once both
        # of its pieces exist, marked until Google has issued its certificate.
        # A tenant's address comes after its holder component's lines, with the
        # tenant's name, and has no /db line.
        own, of_tenants = {}, {}
        for a in outputs.get("addresses") or []:
            if a.get("state") in (PP.AS_DECLARED, PP.CERTIFICATE):
                mark = "" if a["state"] == PP.AS_DECLARED else WAITING_FOR_CERTIFICATE
                if a.get("tenant"):
                    of_tenants.setdefault(a.get("component"), []).append(
                        (a["tenant"], a.get("url"), mark))
                else:
                    own[a.get("component")] = (a.get("url"), mark)
        for n in d.names:
            if urls.get(n):
                lines.append("%s: %s" % (n, urls[n]))
            if n in own:
                lines.append("%s: %s%s" % (n, own[n][0], own[n][1]))
            for tenant, url, mark in of_tenants.get(n, []):
                lines.append("%s (%s): %s%s" % (n, tenant, url, mark))
        for n in d.database_names:
            if urls.get(n):
                lines.append("%s: %s/db" % (n, urls[n]))
            if n in own:
                lines.append("%s: %s/db%s" % (n, own[n][0], own[n][1]))
        return lines

    def final_pending(self, items):
        """`items`, then the items route (before access), then the item access."""
        out = []
        for x in list(items) + list(self.pending_extra) + list(self.carry["route"]):
            if x not in out:
                out.append(x)
        if self.carry["access"] and self.carry["access"] not in out:
            out.append(self.carry["access"])
        return out

    def answer(self, status, pending=(), sentences=(), table=None, lines_first=None):
        """Every ending: the lines of the skills, the creation's line and the start's
        sentence, the table of the last plan with its lines, the prescribed sentences,
        the `how` of each pending item, the addresses, the block."""
        pending = self.final_pending(pending)
        waiting = []
        names = self.removal_waiting()
        if names:
            # Nothing was removed: what waits, and the exact command, in every ending.
            waiting = [NOT_REMOVED % removal_text(names, access=self.decl().names
                                                   if self.decl() else ())]
            if not any(str(x.get("item")).startswith("confirm remove") for x in pending):
                plan = self.first if self.waiting_removal else self.last
                pending.append(self.remove_item(plan))
        lines = list(self.made) + self.creates_line()
        if self.carry["startedInstance"]:
            lines.append(START_SENTENCE)
        if lines_first:
            lines += lines_first
        plan = table if table is not None else self.last
        if lines and plan is not None:
            lines.append("")
        lines += self.table_lines(plan)
        said = list(self.sentences) + list(sentences) + waiting
        if self.start_unknown_now():
            said.append(START_FAILURES[2])
        if self.carry["alreadyStarting"] and not self.carry["startedInstance"] \
                and not self.carry["startAsked"]:
            said.append(ALREADY_STARTING)
        out = []
        for s in said:
            if s and s not in out and s not in lines:
                out.append(s)
        if out:
            lines += [""] + out
        # The sentence of an address that needs attention is the plan's line under the
        # table: its item keeps the `how` in the block, and the text is not said again.
        # A `how` that several items share is printed once; each item keeps it in the block.
        hows = []
        for p in pending:
            if str(p.get("item")).startswith("address: ") and said_in(lines, p["how"]):
                continue
            if p["how"] not in hows:
                hows.append(p["how"])
        if hows:
            lines += [""] + hows
        addresses = self.address_lines()
        if addresses:
            lines += [""] + addresses
        outputs = self.outputs()
        resources = ([{"type": "repository", "id": outputs["repository"],
                       "name": self.decl().repo_name}] if outputs["url"] else [])
        return self.ctx.result(self.status(status), outputs, resources=resources,
                               pending=pending, cost=self.cost(), lines=lines)

    def end(self, *a, **kw):
        raise End(self.answer(*a, **kw))

    # -- limits ---------------------------------------------------------------

    def commands_limit(self, what):
        """The eighth command reached a limit before `what`: end as a wait that passed
        its limit ends, with what was made and what is left."""
        how = self.creation_wait() if self.carry["project"] else COMMANDS_LIMIT_HOW
        self.end("pending", [item("run", how)], sentences=[COMMANDS_LIMIT % what])

    # ======================================================================
    # Step 1

    def step_1(self):
        # The first plan of a command is never held by the step limit: the command just
        # started, and every command must make progress.
        self.first = self.plan = self.make_plan(self.plan_args(), "the plan", step=False)
        p = self.first
        self.source = p
        if self.carry["apisTries"] and self.carry["apisEnabled"]:
            # A continuation of the wait for just-enabled APIs: the plan is its next try.
            p = self.first = self.plan = self.poll_plan(p, self.plan_args())
            self.source = p
        if p.failure is not None:
            # Stage 6.1c-2: the plan of an environment taken out that failed after it
            # read the services still names the open ones (`closes`): a confirmed run
            # closes them now, before it ends on the failure. Nothing else runs.
            # Stage 6.3c: also of an environment taken out after dev (out_closes).
            if PP.environment_out(self.decl()) or self.out_closes(p):
                self.close_at_once(p)
            if getattr(p.failure, "called", False):
                # A failed read of a skill the plan invoked: its sentence is in the table's
                # lines, once; the item's `how` is this skill as the owner ran it.
                self.end("failed", [item(p.failure.item, self.again())])
            self.end("failed", p.pending)
        # A confirmed run whose plan removes something and that has no confirmRemove
        # removes nothing and ends `pending`, whatever else it made (stage 6.1b, fault 1
        # of the 6.1a run): every answer of this command says so (answer()).
        if self.confirmed() and self.remove_arg is None and self.removes(p):
            self.waiting_removal = self.removes(p)
        # Closing at once: before every other stop of the run, a wrong confirmRemove
        # included (closing can only close).
        self.say_closed()  # what an earlier command closed, in this declaration's words
        self.close_at_once(p)
        self.close_undeclared(p)
        # confirmRemove names exactly the components and the addresses this first plan
        # removes, or the run ends here, before any removal and any other write.
        cr = self.remove_arg
        if cr is not None and not self.remove_applied_earlier():
            if cr != self.removes(p):
                self.remove_not_needed(p)
            self.carry["removeConfirmed"] = list(cr)
        self.say_components_removed()  # what an earlier command of this run removed
        if self.remove_applied_earlier() and self.carry["removal"] is not None:
            # Stage 6.1c-1: an earlier command of this run reached the removal, the run's
            # last step; this one goes on with it, from where it was, and with nothing
            # before it (everything before it was made by then).
            self.resume = True
            return
        if state(p, "components") == PP.NEEDS_GO:
            self.end("pending", p.pending)
        # The row database of every environment, and every other row.
        databases = [row for row in p.items if PP.row_of(row[0])[0] == "database"]
        others = [row for row in p.items if row not in databases]
        quiet = all(row[2] == NONE for row in others) and all(
            row[2] == NONE for row in databases
            if row[1] not in (PP.SHARED_PLATFORM, PP.GRANTS_NOT_READ))
        if any(row[1] == PP.SHARED_PLATFORM for row in databases) and quiet:
            self.end("pending", p.pending)
        if any(row[1] == PP.GRANTS_NOT_READ for row in databases) and quiet:
            # Stage 6.2b: the grants not read, and nothing else to do: nothing is changed,
            # and the plan's lines say why (the row's line, with its item).
            self.end("pending", p.pending)
        if all(row[2] == NONE for row in p.items):
            if self.visibility_arg and not self.visibility_applied_earlier():
                self.visibility_not_needed(p)
            if self.public_arg is not None and not self.public_applied_earlier():
                self.public_not_needed(p)
            self.end("unchanged", p.pending)
        acting = [row for row in p.items if row[2] != NONE]
        owners_only = all(owner_row(p, row) for row in acting)
        holds = self.login_holds(p)
        with_generate = all(owner_row(p, row) or row[2] == "generate" for row in acting)
        if owners_only or (holds and with_generate and any(
                row[2] == "generate" for row in acting)):
            self.end("pending", p.pending)

    # -- closing at once (stage 5c) ---------------------------------------------

    waiting_removal = None  # what this command's first plan removes, not confirmed
    resume = False  # this command goes on with the removal an earlier one began

    def confirmed(self):
        """Any confirmation that lets a run go past its first stop: confirm=yes, or a
        confirmVisibility, a confirmPublic or a confirmRemove, which confirm the whole
        plan in its place."""
        return self.confirm or bool(self.visibility_arg) or self.public_arg is not None \
            or self.remove_arg is not None

    def close_at_once(self, p):
        """The folder's declaration, a change that is not merged, no longer declares
        public a component that the repository's copy declares public (the plan's
        `closes`, which needs no read of the cloud): under any confirmation (confirm=yes,
        confirmVisibility, confirmPublic) its service is closed now, before every other
        stop of the run. For each declared environment: the GCP project, read by its
        labels; then gcp_deploy-setup closeOnly=yes, the security pass alone, with the
        folder's components and its `public`. It is the only write to the cloud a run
        makes from a declaration that is not merged, and it can only close. A project
        that cannot be read, or a pass that does not end well, ends the run there:
        nothing is proposed, and the next run tries again. A project that is not found
        (it may not exist yet, or the active account may not see it) does not stop the
        run: the answer says that nothing was closed there. A run with the pass already
        done finds nothing to close and changes nothing."""
        names = sorted(n for n in (p.outputs.get("closes") or []) if isinstance(n, str))
        outs = self.out_closes(p)
        if (not names and not outs) or not self.confirmed():
            return
        if self.carry["closeDone"]:
            return
        if names:
            self.close_declared(p, names)
        # Stage 6.3c: then each environment taken out after dev whose services the plan
        # read open (its entry of `environments`), before and after the merge.
        for environment, entry, closing in outs:
            self.close_environment_out(entry, closing, environment)
        self.carry["closeDone"] = not self.carry["closeNoProject"]

    def out_closes(self, p):
        """Stage 6.3c: [(environment, its entry, its components to close)] of the
        environments taken out after dev that the plan `p` read open (its
        outputs.environments, `declared` false, `closes`), in order; also of a plan that
        failed after it read them."""
        entries = p.outputs.get("environments") if p is not None else None
        entries = entries if isinstance(entries, dict) else {}
        d = getattr(p.reads, "decl", None) if p is not None else None
        out = []
        for environment in PP.DECLARED_ENVIRONMENTS[1:]:
            entry = entries.get(environment)
            if not isinstance(entry, dict) or entry.get("declared") is not False \
                    or not not_declared(d, environment):
                continue
            closing = sorted(n for n in (entry.get("closes") or []) if isinstance(n, str))
            if closing:
                out.append((environment, entry, closing))
        return out

    def close_declared(self, p, names):
        """The close at once of the plan's own `closes` (close_at_once): of dev taken out,
        or of each declared environment."""
        d = self.decl()
        if PP.environment_out(d):
            self.close_environment_out(p.outputs, names)
            return
        # Left open by the pass: only what the folder AND the repository's copy declare
        # public. A component the folder alone declares public is not merged yet, so a
        # service of it that is open is closed as any other.
        keep = set(n for n in (p.outputs.get("repositoryPublic") or [])
                   if isinstance(n, str))
        # A project not found by an earlier command of this run is looked for again:
        # the active account may have changed.
        self.carry["closeNoProject"] = []
        what = "the close of %s" % _join(names)
        stop = (lambda said: self.close_stop(names, said))
        for environment in sorted(d.data.get("environments") or {}):
            r = self.call(CLOUD, "gcp_environment-describe",
                          {"project": d.name, "environment": environment}, read_only=True,
                          what=what, step=False)
            o = _out(r)
            if _status(r) != "unchanged":
                stop([first_sentence(r)])
            if o.get("exists") is not True:
                # No GCP project of this environment was found: it may not exist yet, so
                # the proposal goes on; the active account may also not see it, so the
                # answer says that nothing was closed there.
                if environment not in self.carry["closeNoProject"]:
                    self.carry["closeNoProject"].append(environment)
                self.say_no_project(names)
                continue
            project_id = o.get("projectId")
            if not isinstance(project_id, str) or not PROJECT_ID_RE.fullmatch(project_id):
                stop([])
            # Said closed only once the pass ended well: read again, nothing left open.
            # A component the folder took out (stage 6.1b) is passed too, never public.
            taken_out = [n for n in names if n not in d.names]
            for n in self.security_pass(d, environment, project_id, what, stop, keep,
                                        taken_out):
                if n not in self.carry["closedAtOnce"]:
                    self.carry["closedAtOnce"].append(n)
            self.say_closed()
        # Done only when every environment's project was found (close_at_once):
        # otherwise the next command of the run tries again.

    def close_environment_out(self, outputs, names, expected=PP.TAKEN_OUT):
        """The close at once of an environment taken out (stage 6.1c-2, a declaration
        with `cloud` and no `environments`): the plan's `closes` is every tooling's
        service of the environment that it read open or in between. Under any
        confirmation, before the merge and after it, they are closed now, before every
        other stop of the run, by one gcp_deploy-setup closeOnly=yes on the GCP project
        the plan read them in, with exactly those components and no `public`: the pass
        leaves none of them open. A project the plan does not name, or one that is not
        the environment's by the tooling's rule of names, or a pass that does not end
        well, ends the run there. Stage 6.3c: `outputs` is the plan's block, or the
        entry of an environment taken out after dev, `expected` (hom), whose own GCP
        project alone is passed."""
        d = self.decl()
        names = [n for n in names if COMPONENT_RE.fullmatch(n)]
        if not names:
            return
        stop = (lambda said: self.close_stop(names, said))
        environment = outputs.get("environment")
        environment = environment if isinstance(environment, dict) else {}
        name, project_id = environment.get("name"), environment.get("projectId")
        if name != expected or not isinstance(project_id, str) \
                or not PROJECT_ID_RE.fullmatch(project_id) \
                or common.environment_of(project_id, d.name) != name:
            stop([])
        closed = self.security_pass(d, name, project_id, "the close of %s" % _join(names),
                                    stop, args=undeclared_close_args(d, name, project_id,
                                                                     names))
        for n in closed:
            if n in names and n not in self.carry["closedAtOnce"]:
                self.carry["closedAtOnce"].append(n)
        self.say_closed()

    def security_pass(self, d, environment, project_id, what, stop, keep=None,
                      taken_out=(), args=None):
        """gcp_deploy-setup closeOnly=yes for one environment: the security pass alone,
        with the declaration's components and its `public` (or `args`, the close of the
        services no longer declared). It returns the components whose service it
        closed, once it ended well; a pass that does not end well ends the run through
        `stop`, with what the pass said was still open."""
        a = args if args is not None else close_args(d, environment, project_id, keep,
                                                      taken_out)
        r = self.call(CLOUD, "gcp_deploy-setup", a, what=what, step=False, line=CLOSE_LINE)
        st = _status(r)
        closed = [n for n in (_out(r).get("closed") or [])
                  if isinstance(n, str) and COMPONENT_RE.fullmatch(n)]
        if st in ("created", "updated") or closed or wrote_before_abort(r):
            self.mark_changed(cloud=True)
            self.add_line("%s: %s" % (CLOSE_LINE, st if st in LINE_STATUSES else "failed"))
        if st not in ("updated", "unchanged") or _pending(r) or _out(r).get("toClose"):
            said = [l.strip() for l in _answer(r)
                    if " still " in l or "could not be " in l]
            stop(said[:4] or [first_sentence(r)])
        return closed

    def close_undeclared(self, p):
        """The tooling's services no longer declared that are open or in between (the
        plan's `closesUndeclared`, stage 6.1b): under any confirmation they are closed
        now, before every other stop of the run, by one gcp_deploy-setup closeOnly=yes
        on the GCP project the plan read them in (the environment of dev), with exactly
        those components and no `public`. A pass that does not end well ends the run
        there, as the close at once of stage 5c."""
        # What an earlier command of this run closed: said in this one's answer too.
        self.say_undeclared_closed()
        # Stage 6.3a: in each declared environment, by its own plan, before the done mark.
        closing = [v for _e, v in self.env_views(p) if self.undeclared_names(v)]
        if not closing or not self.confirmed() or self.carry["undeclaredDone"]:
            return
        for v in closing:
            self.close_undeclared_in(v, self.undeclared_names(v))
        self.carry["undeclaredDone"] = True
        self.say_undeclared_closed()

    def undeclared_names(self, p):
        """The plan's `closesUndeclared`, sorted: never a component either declaration
        still has (the plan's rule, kept here)."""
        names = sorted(n for n in (p.outputs.get("closesUndeclared") or [])
                       if isinstance(n, str) and COMPONENT_RE.fullmatch(n))
        return [n for n in names if n not in self.decl().names]

    def close_undeclared_in(self, p, names):
        """The close of `names` in the GCP project the plan `p` read them in."""
        d = self.decl()
        environment = p.outputs.get("environment")
        environment = environment if isinstance(environment, dict) else {}
        name, project_id = environment.get("name"), environment.get("projectId")
        services = ["%s-%s" % (d.name, n) for n in names]
        if not isinstance(name, str) or not isinstance(project_id, str) \
                or not PROJECT_ID_RE.fullmatch(project_id):
            self.close_stop_undeclared(services, [])
        stop = (lambda said: self.close_stop_undeclared(services, said))
        closed = self.security_pass(d, name, project_id, "the close of %s" % _join(services),
                                    stop, args=undeclared_close_args(d, name, project_id,
                                                                     names))
        for n in closed:
            if n in names and n not in self.carry["undeclaredClosed"]:
                self.carry["undeclaredClosed"].append(n)

    def say_undeclared_closed(self):
        name = self.decl().name
        for n in self.carry["undeclaredClosed"]:
            sentence = UNDECLARED_CLOSED % ("%s-%s" % (name, n))
            if sentence not in self.sentences:
                self.sentences.append(sentence)

    def close_stop_undeclared(self, services, said):
        """The close of a service no longer declared did not end well: the run stops."""
        self.end("failed", [item("close", CONFIRM_HOW)],
                 sentences=list(said) + [UNDECLARED_NOT_CLOSED % _join(services)])

    def pass_before_the_question(self, p):
        """An opening waits for its confirmPublic in a confirmed run: nothing is opened,
        and the security pass still runs (it can only close), so that a service opened
        by mistake, or a public component half open or with a public member, does not
        stay open until the confirmation comes. Only when the plan read the services
        (the GCP project of its environment exists), with the declaration's components
        and its `public`. It returns the sentences of what the pass closed; a pass that
        does not end well ends the run. Stage 6.3a: in every declared environment, each
        by its own plan."""
        closed = []
        for _e, v in self.env_views(p):
            for n in self.pass_in(v):
                if n not in closed:
                    closed.append(n)
        if not closed:
            return []
        return [PASS_CLOSED % _join("the service of %s" % n for n in closed)]

    def pass_in(self, p):
        """The security pass in the GCP project the plan `p` read; the components it
        closed."""
        environment = p.outputs.get("environment")
        environment = environment if isinstance(environment, dict) else {}
        name, project_id = environment.get("name"), environment.get("projectId")
        if not isinstance(name, str) or not isinstance(project_id, str) \
                or not PROJECT_ID_RE.fullmatch(project_id):
            return []
        stop = (lambda said: self.end(
            "failed", [item("close", CONFIRM_HOW)],
            sentences=list(said) + [PASS_NOT_DONE % name]))
        return self.security_pass(self.decl(), name, project_id, "the security pass", stop)

    def close_stop(self, names, said):
        """The close at once did not end well: the run stops here and proposes nothing."""
        self.end("failed", [item("close", CONFIRM_HOW)],
                 sentences=list(said) + [CLOSE_NOT_DONE % _join(names)])

    # ======================================================================
    # Step 2

    def step_2(self):
        p = self.plan
        if any(row[2] in ("merge it", "fix the folder") for row in p.items):
            self.end("pending", p.pending)

    # ======================================================================
    # Step 3: confirmation, before any change

    def declaration_action(self, plan):
        """The declaration's action, where a continuation's own proposal counts as none:
        the files step 0a wrote in an earlier command make the declaration `changed here`,
        and they are this run's proposal ("The files after the cloud")."""
        a = action(plan, "declaration")
        if (a == "propose" and self.carry["wroteCode"]
                and state(plan, "declaration") == "changed here"):
            return NONE
        return a

    def environment_acting(self, plan):
        """The rows of every environment that this run makes (stage 6.3a: `apis hom`)."""
        return [row for row in plan.items if environment_row(row[0])
                and row[2] != NONE and not owner_row(plan, row) and not removal_row(row)]

    def exposes(self, plan):
        return plan.outputs.get("exposes") is True

    def to_private(self, plan):
        return action(plan, "visibility") == "update" and plan.outputs.get("visibility") == "private"

    def opens(self, plan):
        """The components the plan would open to the public, sorted (the plan's
        `opens`): what confirmPublic must name, exactly."""
        return sorted(n for n in (plan.outputs.get("opens") or []) if isinstance(n, str))

    def removes(self, plan):
        """The components and the addresses the plan removes (the plan's `removes`), in
        removal_order: what confirmRemove must name, exactly."""
        return removal_order(n for n in (plan.outputs.get("removes") or [])
                             if is_removal_name(n))

    def needed_confirmation(self, plan):
        """The exact command that confirms the plan: the confirmVisibility it needs, the
        confirmPublic it needs, the confirmRemove it needs, each one it needs;
        confirm=yes when it needs none."""
        parts = []
        if self.exposes(plan):
            parts.append("confirmVisibility=public")
        elif self.to_private(plan):
            parts.append("confirmVisibility=private")
        opening = self.opens(plan)
        if opening:
            parts.append("confirmPublic=%s" % ",".join(opening))
        removing = self.removes(plan)
        if removing:
            parts.append("confirmRemove=%s" % ",".join(removing))
        if parts:
            return " ".join([CONFIRM_ALONE] + parts)
        if all(row[2] == NONE for row in plan.items):
            return CONFIRM_ALONE
        return CONFIRM_HOW

    def nothing_changed(self, sentence):
        """The sentence of a confirmation that is refused, which ends `nothing was
        changed`: after a close at once that closed something, `nothing else`."""
        if self.carry["closedAtOnce"] or self.carry["undeclaredClosed"]:
            return sentence.replace(": nothing was changed.", ": nothing else was changed.")
        return sentence

    def visibility_not_needed(self, plan):
        self.end("failed", [item("confirm visibility", self.needed_confirmation(plan))],
                 sentences=[self.nothing_changed(
                     CONFIRM_VISIBILITY_NOT_NEEDED % self.visibility_arg)])

    def public_not_needed(self, plan):
        """confirmPublic does not name exactly what the plan opens: nothing is run."""
        given = ",".join(self.public_arg)
        opening = self.opens(plan)
        sentence = (CONFIRM_PUBLIC_NOT_EXACT % (given, ", ".join(opening)) if opening
                    else CONFIRM_PUBLIC_NOT_NEEDED % given)
        self.end("failed", [item("confirm public", self.needed_confirmation(plan))],
                 sentences=[self.nothing_changed(sentence)])

    def remove_not_needed(self, plan):
        """confirmRemove does not name exactly what the plan removes: nothing is run."""
        given = ",".join(self.remove_arg)
        removing = self.removes(plan)
        sentence = (CONFIRM_REMOVE_NOT_EXACT % (given, ", ".join(removing)) if removing
                    else CONFIRM_REMOVE_NOT_NEEDED % given)
        self.end("failed", [item("confirm remove", self.needed_confirmation(plan))],
                 sentences=[self.nothing_changed(sentence)])

    def remove_item(self, plan):
        """The item of a removal that waits for its confirmation: the exact command."""
        return item("confirm remove %s" % ", ".join(self.removes(plan)),
                    self.needed_confirmation(plan))

    def public_item(self, plan):
        """The item of an opening that waits for its confirmation: the exact command."""
        return item("confirm public %s" % ", ".join(self.opens(plan)),
                    self.needed_confirmation(plan))

    def start_how(self):
        """The command of a start that needs confirm=yes itself: with the
        confirmVisibility this run was given, when it was given one. A confirmPublic is
        not repeated: once its component is open, the plan no longer has that change."""
        parts = []
        if self.visibility_arg:
            parts.append("confirmVisibility=%s" % self.visibility_arg)
        if self.remove_arg is not None:
            # Nothing was removed yet: the removal is the run's last step.
            parts.append("confirmRemove=%s" % ",".join(self.remove_arg))
        return " ".join([CONFIRM_ALONE] + parts + ["confirm=yes"])

    def creation_notice(self, plan):
        """The notice before the first creation: it names each environment whose GCP
        project is missing, and that each takes its own run (stage 6.3a)."""
        missing = [e for e, v in self.env_views(plan)
                   if action(v, PP.environment_item(e)) == "create"]
        if not missing:
            return []
        name = self.decl().name
        return [CREATION_NOTICE % (missing[0], name, name)] + [CREATION_LATER % e
                                                               for e in missing[1:]]

    def starts(self, plan):
        """The plan of some environment starts the shared instance (its
        outputs.database.start)."""
        return any((v.outputs.get("database") or {}).get("start")
                   for _e, v in self.env_views(plan))

    def step_3(self):
        p = self.plan
        cv = self.visibility_arg
        if cv and not ((cv == "public" and self.exposes(p))
                       or (cv == "private" and self.to_private(p))) \
                and not self.visibility_applied_earlier():
            self.visibility_not_needed(p)
        # confirmPublic names exactly the components the plan would open, or nothing runs.
        cp = self.public_arg
        opening = self.opens(p)
        if cp is not None and cp != opening and not self.public_applied_earlier():
            self.public_not_needed(p)
        # An opening that is not confirmed: its item, beside the visibility's when the
        # plan needs both, each with the one command that gives both.
        asks = bool(opening) and cp != opening
        public_items = [self.public_item(p)] if asks else []
        not_opened = [NOT_OPENED % _join(opening)] if asks else []
        if asks and self.confirmed():
            # Nothing is opened without its confirmation; the security pass still runs.
            not_opened += self.pass_before_the_question(p)
        if self.exposes(p) and cv != "public":
            how = self.needed_confirmation(p) if asks else CONFIRM_PUBLIC_HOW
            self.end("pending", [item("confirm visibility public", how)] + public_items,
                     sentences=[WOULD_BE_PUBLIC] + not_opened + self.creation_notice(p))
        if self.to_private(p) and cv != "private":
            how = self.needed_confirmation(p) if asks else CONFIRM_PRIVATE_HOW
            self.end("pending", [item("confirm visibility private", how)] + public_items,
                     sentences=[WOULD_BE_PRIVATE] + not_opened + self.creation_notice(p))
        if asks:
            # Without it the run opens nothing and makes nothing, whatever else was given.
            said = [] if (cv or self.confirm) else self.unconfirmed_sentences(p)
            self.end("pending", public_items, sentences=not_opened + said)
        reaches = self.declaration_action(p) == NONE
        start = bool(self.starts(p)) and reaches
        cr = self.remove_arg
        if (cv or cp is not None or cr is not None) and start and not self.confirm:
            self.end("pending", [item("confirm", self.start_how())],
                     sentences=[START_NEEDS_CONFIRM])
        if not cv and cp is None and cr is None and not self.confirm:
            # A removal the plan lists has its own item, with the exact command; the
            # item confirm stays for whatever else the plan makes.
            removing = self.removes(p)
            others = [row for row in p.items if row[2] != NONE and not removal_row(row)
                      and not owner_row(p, row)]
            items = [item("confirm", CONFIRM_HOW)] if (others or not removing) else []
            if removing:
                items.append(self.remove_item(p))
            self.end("pending", items, sentences=self.unconfirmed_sentences(p))

    def unconfirmed_sentences(self, p):
        """The sentences of a missing confirm=yes: what the confirmed run makes in Google
        Cloud, and the files it writes."""
        out = []
        decl_action = self.declaration_action(p)
        acting = self.environment_acting(p)
        if acting and decl_action == NONE:
            out.append(MAKES_IN_CLOUD % self.what_in_cloud(p))
            if p.outputs.get("generate"):
                if self.login_holds(p):
                    out.append(FILES_WITH_SERVICES % ", ".join(self.files_to_generate(p)))
                else:
                    out.append(FILES_AFTER_CLOUD)
        elif acting and decl_action == "propose":
            out.append(WAIT_FOR_MERGE % _capital(", ".join(row[0] for row in acting)))
        files = self.files_to_generate(p)
        if files and p.outputs.get("generate"):
            out.append(WOULD_WRITE % ", ".join(files))
        return out

    def files_to_generate(self, p):
        d = self.decl()
        files = []
        by_name = {c["name"]: c for c in d.components} if d else {}
        for n in _names_of(state(p, "components"), "to generate: "):
            c = by_name.get(n)
            if c:
                files += ["%s/go.mod" % c["path"], "%s/main.go" % c["path"],
                          "%s/main_test.go" % c["path"]]
        if action(p, "ci") == "generate":
            files.append(LOCAL_CI)
        return files

    def held_files(self, p):
        """The files the login holds: for each component the plan's go_setup would change,
        its starting point when it has no go.mod yet, its Dockerfile when missing, and the
        CI file when it is to generate."""
        out = []
        for c, r in getattr(p.reads, "go_setup", None) or []:
            path = c["path"]
            if _status(r) != "would-create":
                continue
            if not os.path.isfile(os.path.join(path, "go.mod")):
                out += ["%s/go.mod" % path, "%s/main.go" % path, "%s/main_test.go" % path]
            if _out(r).get("dockerfile") == "would-write":
                out.append("%s/Dockerfile" % path)
        if action(p, "ci") == "generate":
            out.append(LOCAL_CI)
        return out

    def what_in_cloud(self, p):
        """What a confirmed run makes in Google Cloud: the first environment's as today;
        then, after `; in <environment>: `, a later one's, only when the run reaches it
        (no GCP project to create and no APIs to enable before it: may_enter_next)."""
        text = ""
        started = False
        for i, (environment, v) in enumerate(self.env_views(p)):
            parts = self.cloud_parts(v, environment, self.opens(p) if not i else [],
                                     not started)
            started = started or bool((v.outputs.get("database") or {}).get("start"))
            if not i:
                text = ", ".join(parts)
            elif parts:
                text += "%sin %s: %s" % ("; " if text else "", environment, ", ".join(parts))
            if action(v, PP.environment_item(environment)) == "create" \
                    or action(v, "apis") == "enable":
                break
        return text

    def cloud_parts(self, p, environment, opening, start):
        """What a confirmed run makes in one environment, by its plan `p`: `opening`, the
        components it opens (said once); `start`: the start of the instance may be said."""
        name = self.decl().name
        dbnames = ", ".join((p.outputs.get("database") or {}).get("components") or [])
        parts = []
        a = (lambda n: action(p, n))
        if a(PP.environment_item(environment)) == "create":
            parts.append("the GCP project of %s, whose id is permanent, its APIs, the image "
                         "repository %s with its cleanup policy, and the CI identity %s-ci with "
                         "push access to it" % (environment, name, name))
        if a(PP.environment_item(environment)) == "repair":
            parts.append("the billing link of the GCP project")
        if a("apis") == "enable":
            parts.append("the APIs to enable")
        if a("registry") == "create":
            parts.append("the image repository %s with its cleanup policy" % name)
        if a("registry") == "configure":
            parts.append("its cleanup policy")
        if a("ci identity") in ("create", "update"):
            parts.append("the CI identity %s-ci and its push access" % name)
        if a("ci identity") == "grant":
            parts.append("the push access of the CI identity")
        if a("services") == "create":
            parts.append("the services of the components behind the login, with the "
                         "placeholder image")
        if a("services") == "update":
            parts.append("the repair of the services")
        if opening:
            parts.append("the opening of %s to the public, with no login"
                         % _join(opening))
        if makes_addresses(p) or (
                state(p, "addresses") == PP.ADDRESSES_FOLLOW
                and a("services") in ("create", "update")):
            parts.append("the addresses of the components (a domain mapping and a DNS record "
                         "for each), whose names become public")
        if start and (p.outputs.get("database") or {}).get("start"):
            parts.append("the start of the shared database instance, which then runs, charged "
                         "by the hour, until the night stop")
        if a("database") == "create":
            parts.append("the database of %s on the shared instance, closed to the other "
                         "projects, with their users, grants, roles and settings" % dbnames)
        if a("database") == "close":
            parts.append("the closing of the database to the other projects of the shared "
                         "instance, with the grants of %s" % dbnames)
        if a("database") == "grant":
            parts.append("the grants of %s on the database" % dbnames)
        if a("database") == "update":
            parts.append("the database settings of the services of %s" % dbnames)
        if a("ci secrets") == "set":
            parts.append("the repository's CI secrets")
        return parts

    # ======================================================================
    # Step 4: act

    def step_4(self):
        p = self.plan
        decl_action = self.declaration_action(p)
        if decl_action == "update":
            self.update_the_folder()
            p = self.plan
            decl_action = self.declaration_action(p)
            if all(row[2] == NONE for row in p.items):
                return  # go to step 5
        generate = p.outputs.get("generate") is True
        cloud_first = generate and decl_action == NONE and bool(self.environment_acting(p))
        holds = self.login_holds(p)
        if generate and holds and decl_action == NONE:
            # "The login holds the files": they are named, and come with the services.
            self.sentences.append(FILES_WITH_SERVICES % ", ".join(self.held_files(p)))
        if decl_action == "propose" or (generate and not cloud_first and not holds):
            self.propose_and_generate(p, after_cloud=False)
        if not cloud_first:
            self.repository_steps(p)
        if self.decl().environments and decl_action == NONE \
                and not self.carry["repositoryCreated"]:
            # Stage 6.3a: the environments in order, each entered by go_to (a later one
            # only by may_enter_next).
            self.each_environment(self.environment_idle, self.environment_steps)

    def environment_idle(self, environment):
        """Nothing for the sub-steps of `environment` to make, by the run's plan."""
        p = plan_of(self.plan, environment)
        return not self.environment_acting(p) and not makes_addresses(p)

    def login_holds(self, p):
        """The services of some environment wait for the login, and the CI file is
        there."""
        return any(row[2] == "prepare the login" for row in p.items
                   if PP.row_of(row[0])[0] == "services") and state(p, "ci") != "missing"

    # -- the declaration's update --------------------------------------------

    def update_the_folder(self):
        d = self.decl()
        a = {"owner": d.owner, "name": d.repo_name}
        if d.components:
            a["head"] = "check"
        a["mode"] = "apply"
        r = self.call(GH, "github_checkout-setup", a)
        st = _status(r)
        if st in ("failed", "pending"):
            self.stop_line("github_checkout-setup", r)
            self.end(st, [item("declaration", as_how(first_sentence(r)))] + _pending(r),
                     sentences=[first_sentence(r)])
        self.note("github_checkout-setup", r)
        if st == "updated":
            self.mark_changed()
            if _pending(r):
                self.end("updated", _pending(r), sentences=[first_sentence(r)])
        p = self.make_plan(self.plan_args(), "the plan after the update")
        if p.failure is not None:
            self.end("failed", [item("verify", VERIFY_HOW)])
        if self.first.outputs.get("settingsFile") == PP.SETTINGS_MISSING \
                and p.outputs.get("settingsFile") is None \
                and SETTINGS_NEXT_SESSION not in self.sentences:
            # The update brought the settings file of Claude Code to this folder.
            self.sentences.append(SETTINGS_NEXT_SESSION)
        opening = self.opens(p)
        if self.exposes(p) or self.to_private(p) or opening:
            # What the merged declaration needs a confirmation of its own for is the
            # next run's: this one was confirmed for the plan it read first.
            items, sentences = [], []
            if self.exposes(p) or self.to_private(p):
                public = self.exposes(p)
                how = CONFIRM_PUBLIC_HOW if public else CONFIRM_PRIVATE_HOW
                items.append(item("confirm visibility %s"
                                  % ("public" if public else "private"),
                                  self.needed_confirmation(p) if opening else how))
                sentences.append(PUBLIC_NEXT_RUN if public else PRIVATE_NEXT_RUN)
            if opening:
                items.append(self.public_item(p))
                sentences.append(OPENS_NEXT_RUN % (_join(opening), ",".join(opening)))
            self.end("pending", items, sentences=sentences + self.creation_notice(p))
        left = [row for row in p.items if row[2] in ("merge it", "fix the folder")]
        decl_left = self.declaration_action(p) in ("update", "propose")
        if left or decl_left:
            items = [x for x in p.pending]
            if decl_left:
                items.append(item("declaration", CONFIRM_HOW))
            self.end("pending", items)
        self.plan = p
        # The folder now holds the repository's declaration: every argument built
        # from here on comes from it, not from the folder as it was.
        self.source = p

    # -- the proposal (the `propose` / `generate` step) ------------------------

    def go_setup_args(self, c):
        d = self.decl()
        a = {"component": c["name"], "path": c["path"], "version": c["version"],
             "module": d.module(c)}
        if d.environments:
            a["dockerfile"] = "yes"
        if c.get("database") is True:
            a["database"] = "yes"
            a["modules"] = ",".join(self.source.reads.values["modules"])
            a["minVersion"] = self.source.reads.values["minVersion"]
        a["mode"] = "apply"
        return a

    def go_setup(self, c):
        """One go_setup in mode=apply; (result, ok). The files it wrote are added to
        self.written."""
        r = self.call(GO, "go_setup", self.go_setup_args(c), what="go_setup of %s" % c["name"],
                      line="go_setup component=%s" % c["name"])
        self.go_done.add(c["name"])
        o = _out(r)
        files = o.get("files") or []
        path = c["path"]
        wrote = []
        if o.get("written") is True:
            wrote += files[:3]
        if o.get("dockerfile") == "written":
            wrote.append("%s/Dockerfile" % path)
        if c.get("database") is True:
            if o.get("database") == "written":
                wrote += ["%s/db.go" % path, "%s/db_test.go" % path]
            if o.get("route") == "added":
                wrote.append("%s/main.go" % path)
            if o.get("modules") == "added":
                wrote += ["%s/go.mod" % path, "%s/go.sum" % path]
        for f in wrote:
            if f not in self.written:
                self.written.append(f)
        if _status(r) == "created":
            self.mark_changed()
        others = [x for x in _pending(r) if x.get("item") != "route"]
        routes = [x for x in _pending(r) if x.get("item") == "route"]
        ok = (_status(r) in ("created", "unchanged") and not others
              and (not routes or c.get("database") is True))
        if ok:
            for x in routes:
                if x not in self.carry["route"]:
                    self.carry["route"].append(x)
        line = "go_setup component=%s" % c["name"]
        if ok:
            self.note(line, r)
        else:
            self.stop_line(line, r)
        return r, ok

    def settings_file(self, plan):
        """The settings file of Claude Code, right before the declaration is sent or
        proposed: written when `plan` says the folder has none and it still has none
        (this module's one write, through the allowlist of file writes); never changed
        when one is there. Its state: only one that is as declared is sent."""
        told = plan.outputs.get("settingsFile")
        if told == PP.SETTINGS_OTHER:
            return PP.SETTINGS_OTHER
        if told != PP.SETTINGS_MISSING:
            return PP.SETTINGS_AS_DECLARED
        now = PP.settings_file_state(os.getcwd())
        if now != PP.SETTINGS_MISSING:
            return now
        if not common.write_file("project-apply", PP.SETTINGS_FILE, PP.SETTINGS_CONTENT):
            self.sentences.append(SETTINGS_NOT_WRITTEN)
            return PP.SETTINGS_OTHER
        self.written.append(PP.SETTINGS_FILE)
        self.mark_changed()
        self.sentences.append(SETTINGS_WRITTEN)
        self.sentences.append(SETTINGS_NEXT_SESSION)
        return PP.SETTINGS_AS_DECLARED

    def tooling_paths(self):
        """<tooling paths>, in the SKILL.md's order."""
        d = self.decl()
        if not d.components:
            return [DECLARATION]
        paths = [DECLARATION, LOCAL_CI]
        for c in d.components:
            p = c["path"]
            paths += ["%s/go.mod" % p, "%s/main.go" % p, "%s/main_test.go" % p]
            if d.environments:
                paths.append("%s/Dockerfile" % p)
            if c.get("database") is True:
                paths += ["%s/go.sum" % p, "%s/db.go" % p, "%s/db_test.go" % p]
        return paths

    def title(self, plan, ci_written):
        d = self.decl()
        only = set(list(plan.outputs.get("changed") or []) + list(self.written))
        if only == {PP.SETTINGS_FILE} and not ci_written:
            # Nothing but the settings file of Claude Code is proposed.
            return SETTINGS_TITLE
        reads = getattr(plan, "reads", None)
        if PP.environment_out(d) and getattr(reads, "repository_environments", None):
            # Stage 6.1c-2: the change takes the environment out.
            return "Remove the environment %s" % ", ".join(reads.repository_environments)
        gone = [e for e in (getattr(reads, "repository_environments", None) or [])
                if not_declared(d, e) and d.environments]
        if gone:
            # Stage 6.3c: the change takes out an environment after dev (hom).
            return "Remove the environment %s" % ", ".join(gone)
        if not d.components:
            return "Change the project declaration"
        among = list(plan.outputs.get("changed") or []) + list(self.written)
        if ci_written:
            among.append(LOCAL_CI)
        ci = LOCAL_CI in among
        tail = " and CI" if ci else ""

        def within(text, short):
            return text if len(text) <= TITLE_LIMIT else short

        starting, check, docker = [], [], []
        changed = set(plan.outputs.get("changed") or [])
        for c in d.components:
            p, n = c["path"], c["name"]
            gomod = "%s/go.mod" % p
            if (gomod in changed and "%s/main_test.go" % p in changed) or (
                    gomod in self.written and "%s/main_test.go" % p in self.written):
                starting.append(n)
            if c.get("database") is True and any(
                    f in among for f in ("%s/db.go" % p, "%s/db_test.go" % p)) or (
                    c.get("database") is True and any(
                        f in self.written for f in ("%s/main.go" % p, gomod, "%s/go.sum" % p))):
                check.append(n)
            if "%s/Dockerfile" % p in among:
                docker.append(n)
        if starting:
            return within("Add the components %s and CI" % ", ".join(sorted(starting)),
                          "Add the components and CI")
        taken_out = sorted(x["name"] for x in self.components_taken_out())
        if taken_out:
            return within("Remove the component%s %s" % ("" if len(taken_out) == 1 else "s",
                                                         ", ".join(taken_out)),
                          "Remove components")
        if check:
            return within("Add the database check of %s%s" % (", ".join(sorted(check)), tail),
                          "Add the database check%s" % tail)
        if docker:
            return within("Add the Dockerfiles of %s%s" % (", ".join(sorted(docker)), tail),
                          "Add the Dockerfiles%s" % tail)
        if ci:
            return "Update CI"
        return "Change the project declaration"

    def adds_environment(self):
        d = self.decl()
        if not d.environments:
            return False
        listed = self.first.outputs.get("repositoryEnvironments")
        return listed is None or any(e not in listed for e in d.environment_names)

    def adds_database(self):
        d = self.decl()
        names = d.database_names
        if not names:
            return False
        listed = self.first.outputs.get("repositoryDatabaseComponents")
        # Stage 6.3b, finding (a): an environment added to a component that already has
        # the database gives it one more database too.
        return listed is None or any(n not in listed for n in names) \
            or self.adds_environment()

    def adds_address(self):
        """The folder's declaration gives a component an address the repository's copy
        does not give it, or names a tenant, whose address is one more public name,
        that the copy does not name (or the copy could not be read)."""
        declared = self.decl().addresses
        if not declared:
            return False
        listed = self.first.outputs.get("repositoryAddresses")
        if listed is None or any(listed.get(n) != v for n, v in declared.items()):
            return True
        # The tenants of each environment, against its own in the copy (stage 6.3a).
        for environment, v in self.env_views(self.first):
            named = PP.tenants(self.decl(), environment)
            copy = v.outputs.get("repositoryTenants")
            if named and (not isinstance(copy, list) or any(t not in copy for t in named)):
                return True
        return False

    def propose_and_generate(self, plan, after_cloud):
        """Sub-steps 1 to 3 of the `propose` / `generate` step: the components' starting
        points, the CI file, the pull request. It always ends the run."""
        d = self.decl()
        # 1. go_setup for each component to generate (none when components is none)
        by_name = {c["name"]: c for c in d.components}
        for n in sorted(_names_of(state(plan, "components"), "to generate: ")):
            c = by_name.get(n)
            if c is None or n in self.go_done:
                continue
            r, ok = self.go_setup(c)
            if not ok:
                self.generation_stop(plan, n, r)
        # 2. the CI file
        ci_written = False
        if action(plan, "ci") == "generate":
            # The plan's own arguments (PP.ci_args), the promotion of hom included
            # (stage 6.3b): the plan and this run reach the same file.
            promoted = plan.outputs.get("ciPromoted")
            a = PP.ci_args(d, self.source.reads.values["workflows"],
                           plan.outputs.get("defaultBranch"),
                           plan.outputs.get("ciDeployComponents") or [],
                           (promoted, plan.outputs.get("ciPromotedComponents") or [])
                           if promoted else None, "apply")
            r = self.call(GH, "github_ci-setup", a)
            ok = _status(r) in ("created", "updated", "unchanged") and not _pending(r)
            if _status(r) in ("created", "updated"):
                ci_written = True
                self.mark_changed()
                if LOCAL_CI not in self.written:
                    self.written.append(LOCAL_CI)
            if not ok:
                self.stop_line("github_ci-setup", r)
                self.generation_stop(plan, "ci", r)
            self.note("github_ci-setup", r)
        # 2b. the generated files of the components the change takes out (stage 6.1b)
        removed_paths = self.remove_generated_files(plan)
        # 3. the pull request
        notes = []
        if self.adds_environment():
            notes.append(PROPOSAL_WARNING)
        if self.adds_database():
            notes.append(DATABASE_WARNING)
        if self.adds_address():
            notes.append(ADDRESS_WARNING)
        removal = self.folder_removes_note()
        public = self.public_notes()
        paths = PP.proposed_paths(self.tooling_paths(), self.settings_file(plan))
        paths += [x for x in removed_paths if x not in paths]
        title = self.title(plan, ci_written)
        a = {"owner": d.owner, "name": d.repo_name, "paths": ",".join(paths),
             "title": title}
        if notes or public or removal:
            a["note"] = pull_request_note(notes, public, removal)
        a["mode"] = "apply"
        r = self.call(GH, "github_pull-request-open", a)
        self.proposal_ending(plan, r, notes + (list(removal[3]) if removal else [])
                             + [full for full, _short in public], after_cloud)

    def components_taken_out(self):
        """The plan's `componentsRemoved`: the components the repository's copy has and
        this folder's change no longer does, each by the copy's rules (its name, path
        and version), and never one the folder still declares."""
        out = []
        names = self.decl().names
        for x in self.first.outputs.get("componentsRemoved") or []:
            if not isinstance(x, dict) or not isinstance(x.get("name"), str) \
                    or not COMPONENT_RE.fullmatch(x["name"]) or x["name"] in names \
                    or not isinstance(x.get("path"), str) \
                    or not isinstance(x.get("version"), str):
                continue
            out.append(x)
        return out

    def files_removable(self, x):
        """A component taken out whose files may be removed: never one whose path is,
        is inside or holds the path of a component the folder still declares (its
        folder stays), nor one the plan says so of (`files`: false)."""
        if x.get("files") is False:
            return False
        p = x["path"]
        return not any(p == q or p.startswith(q + "/") or q.startswith(p + "/")
                       for q in (c.get("path") for c in self.decl().components)
                       if isinstance(q, str))

    def remove_generated_files(self, plan):
        """For each component the change takes out: go_setup remove=yes mode=apply, which
        removes from this folder each file it generated for the component that is still
        byte for byte what it generated. Returns the removed paths, which the pull
        request proposes as deletions; a call that does not end well stops the run (a
        file it removed before it stopped is said by its answer)."""
        out = []
        for x in self.components_taken_out():
            c = x["name"]
            if not self.files_removable(x):
                # Its folder is still a declared component's (a component renamed in
                # place, say): the folder stays, and nothing of it is removed.
                continue
            line = "go_setup component=%s" % c
            r = self.call(GO, "go_setup", {"component": c, "path": x["path"],
                                           "version": x["version"], "remove": "yes",
                                           "mode": "apply"},
                          what="the removal of the files of %s" % c, line=line)
            o = _out(r)
            removed = [f for f in (o.get("removed") or [])
                       if isinstance(f, str) and f.startswith(x["path"] + "/")]
            if _status(r) == "removed" or removed:
                self.add_line("%s: removed" % line)
                self.mark_changed()
                self.github_unchanged_only = False
            if _status(r) not in ("removed", "unchanged"):
                self.generation_stop(plan, line, r)
            out += [f for f in removed if f not in out]
            if o.get("stays") is True:
                sentence = GO_STAYS % x["path"]
                if sentence not in self.sentences:
                    self.sentences.append(sentence)
        return out

    def folder_removes_note(self):
        """(sentence, its short form, its shortest form, the answer's sentences) of what
        applying the change, once merged, removes, under confirmRemove: the addresses
        that the repository's copy declares and the folder's declaration no longer does
        (the plan's `folderRemoves`), and (stage 6.1b) each component it takes out, with
        its addresses, said as the plan says them. None when the change takes nothing
        away. Stage 6.1c-1: also a change that takes `"database": true` off a component,
        or leaves no component with it (the plan's database_off_lines)."""
        reads = self.first.reads
        if PP.environment_out(reads.decl) and getattr(reads, "repository_environments", None):
            # Stage 6.1c-2: the change takes the environment out, and one sentence stands
            # for all of it (the plan's environment_folder_lines), the database's and the
            # close at once beside it.
            lines = [l for l in PP.folder_removes_lines(reads) if isinstance(l, str)]
            if not lines:
                return None
            full = " ".join(lines)
            short = full if len(full) <= NOTE_LIMIT else PP.ENVIRONMENT_FOLDER_LINE
            return (full, short, ENVIRONMENT_REMOVES_SHORT, lines)
        outs = self.folder_out_lines()
        if outs:
            # Stage 6.3c: the change takes out an environment after dev (hom): its
            # sentences (the plan's environment_folder_lines), then the others'.
            environment = outs[0][0]
            rest = self.folder_removes_note_of(reads)
            lines = [l for _e, own in outs for l in own] + (list(rest[3]) if rest else [])
            full = " ".join(lines)
            short = full if len(full) <= NOTE_LIMIT else PP.environment_folder_line(environment)
            return (full, short, environment_removes_short(environment), lines)
        return self.folder_removes_note_of(reads)

    def folder_out_lines(self):
        """Stage 6.3c: [(environment, the proposal's sentences of the change that takes it
        out)] of each environment after dev that the folder's change takes out and the
        first plan's reads found (PP.environment_folder_lines), in order."""
        reads = self.first.reads
        out = []
        for v in PP.out_views(reads) if hasattr(reads, "outs") else []:
            if PP.declaration_row(v)[2] == "propose" \
                    and v.env in (v.repository_environments or []):
                lines = [l for l in PP.environment_folder_lines(v) if isinstance(l, str)]
                if lines:
                    out.append((v.env, lines))
        return out

    def folder_removes_note_of(self, reads):
        """folder_removes_note of the components and the addresses (stage 6.1b)."""
        if self.components_taken_out() or (
                hasattr(reads, "repository_components") and PP.database_off_lines(reads)):
            lines = [l for l in PP.folder_removes_lines(self.first.reads)
                     if isinstance(l, str)]
            if lines:
                full = " ".join(lines)
                short = full if len(full) <= NOTE_LIMIT else COMPONENTS_REMOVES_SHORT
                return (full, short, COMPONENTS_REMOVES_SHORT, lines)
        hosts = sorted(h for h in (self.first.outputs.get("folderRemoves") or [])
                       if isinstance(h, str) and HOST_RE.fullmatch(h))
        if not hosts:
            return None
        full = PP.FOLDER_REMOVES_LINE % PP.addresses_text(hosts)
        return (full, full if len(full) <= FOLDER_REMOVES_LIMIT else FOLDER_REMOVES_SHORT,
                FOLDER_REMOVES_SHORT, [full])

    def public_notes(self):
        """[(sentence, its short form)] of what applying this proposal opens: for each
        component the folder's declaration declares public and the repository's copy
        does not (or the copy could not be read), that the run after the merge opens
        it, under its confirmation, every address that then answers with no login, and
        that its /db check is served to anyone when it uses the database; and, for a
        component both declare public, the addresses this change adds: the ones of an
        address it gives the component (its own and, when it is the project's, each
        tenant's), or of the tenants it adds. Each answers with no login."""
        d = self.decl()
        declared = d.public_names
        if not declared:
            return []
        outputs = self.first.outputs
        copy = outputs.get("repositoryPublic")
        added = [n for n in declared if not isinstance(copy, list) or n not in copy]
        # Stage 6.3a: the addresses of every declared environment, each environment's
        # from its own plan, in order.
        views = self.env_views(self.first)
        of = []  # [(environment, its plan's outputs, {component: its addresses})]
        for environment, v in views:
            of.append((environment, v.outputs, dict(
                (x.get("component"), x.get("addresses") or [])
                for x in v.outputs.get("public") or [] if isinstance(x, dict))))

        def every(n):
            out = []
            for _e, _o, addresses in of:
                out += [h for h in addresses.get(n) or [] if h not in out]
            return out
        out = []
        for n in added:
            full = PUBLIC_WARNING % (n, n, _join(every(n) or [PP.OWN_ADDRESS]))
            if n in d.database_names:
                full += " " + PUBLIC_DATABASE_WARNING
            out.append((full, PUBLIC_WARNING_SHORT % n))
        holder = PP.project_address_component(d)
        copy_addresses = outputs.get("repositoryAddresses")
        for n in declared:
            if n in added:
                continue
            hosts = []
            for environment, o, addresses in of:
                own = [h for h in addresses.get(n) or [] if h != PP.OWN_ADDRESS]
                kind = d.addresses.get(n)
                if kind and isinstance(copy_addresses, dict) and copy_addresses.get(n) == kind:
                    # The address is the repository's already: only the tenants added.
                    listed = o.get("repositoryTenants")
                    new = [t for t in PP.tenants(d, environment)
                           if not isinstance(listed, list) or t not in listed]
                    own = [h for h in own if n == holder and h.split(".")[0] in new]
                hosts += [h for h in own if h not in hosts]
            if hosts:
                out.append((TENANT_PUBLIC_WARNING % (n, _join(hosts)), TENANT_PUBLIC_SHORT))
        return out

    def generation_stop(self, plan, what, r):
        """A stop of sub-step 1 or 2 (or of the pull request before its commit)."""
        cause = first_sentence(r)
        sentences = [cause]
        if self.written:
            sentences.append(FILES_KEPT % ", ".join(self.written))
            items = [item(what, FILES_KEPT_HOW % as_how(cause))] + _pending(r)
            self.end("updated", items, sentences=sentences, table=plan)
        st = _status(r) if _status(r) in ("failed", "pending") else "failed"
        self.end(st, [item(what, as_how(cause))] + _pending(r), sentences=sentences,
                 table=plan)

    def proposal_ending(self, plan, r, notes, after_cloud):
        st = _status(r)
        o = _out(r)
        pr = o.get("pullRequest") if isinstance(o.get("pullRequest"), dict) else None
        if st == "created" and pr:
            self.add_line("github_pull-request-open: created")
            self.mark_changed()
            self.pull_request = {"number": pr.get("number"), "url": pr.get("url")}
            items = [item("pull request #%s is open" % pr.get("number"),
                          PR_HOW % pr.get("url"))] + _pending(r)
            sentences = list(notes)
            later = []
            for row in plan.items:
                if row[2] == NONE or owner_row(plan, row):
                    continue
                if row[0] in ("settings", "visibility", "protection") or (
                        environment_row(row[0]) and not after_cloud):
                    later.append(row[0])
            if later:
                text = ", ".join(later)
                items.append(item("after the merge", AFTER_MERGE_HOW % text))
                sentences.append(NOT_APPLIED_YET % _capital(text))
            items += [x for x in plan.pending if self.owner_item(plan, x)]
            self.end("updated", items, sentences=sentences, table=plan)
        # Any other ending: a stop (proposal_stop).
        st, items, sentences, changed = proposal_stop(r, self.written)
        if changed:
            self.mark_changed()
        self.end(st, items, sentences=sentences, table=plan)

    def owner_item(self, plan, x):
        """The plan's items for `fix by hand` and `prepare the login`, of any environment
        (`registry hom`)."""
        name, environment = pending_of(x.get("item"))
        return name in ("registry", "ci identity", "login", "go", "dns key") or (
            str(name).startswith("address: ")) or (
            name == "database" and state(plan_of(plan, environment), "database") in (
                PP.TOO_LONG, PP.SHARED_PLATFORM, PP.ATTENTION, PP.GRANTS_NOT_READ))

    # -- the repository's sub-steps 1 to 4 -------------------------------------

    def repository_stop(self, what, name, r):
        """A stop of sub-steps 1 to 4: after a change, step 5 still runs."""
        self.stop_line(name, r)
        cause = first_sentence(r)
        items = [item(what, as_how(cause))] + _pending(r)
        if self.changed:
            raise _ToStep5(items, [cause])
        st = _status(r) if _status(r) in ("failed", "pending") else "failed"
        self.end(st, items, sentences=[cause], table=self.first)

    def visibility_done(self, value):
        """This run applied the visibility `value` it was confirmed with."""
        if value and value == self.visibility_arg:
            self.carry["visibilityApplied"] = value

    def visibility_cut(self, r, value):
        """A limit of the run ended the skill that applies the visibility after it
        changed something: the visibility may be applied. The next command's plan reads
        it: still to change, the check of step 3 holds as before; applied, the check is
        skipped for this run's own change (visibility_applied_earlier)."""
        if _status(r) in ("created", "updated") or wrote_before_abort(r):
            self.visibility_done(value)

    def repository_steps(self, p):
        d = self.decl()
        topics = ",".join(sorted(set(d.declared_topics)))
        made_public = False
        created = False
        # 1. the repository
        if action(p, "repository") == "create":
            a = {"owner": d.owner, "name": d.repo_name, "visibility": d.visibility,
                 "description": d.description, "topics": topics}
            if d.visibility == "public":
                a["confirmVisibility"] = "public"
            a["mode"] = "apply"
            public = a.get("confirmVisibility") == "public"
            r = self.call(GH, "github_repo-create", a,
                          on_cut=lambda r: self.visibility_cut(r, "public" if public else None))
            if _status(r) != "created" or _pending(r):
                self.repository_stop("repository", "github_repo-create", r)
            if public:
                self.visibility_done("public")
            self.note("github_repo-create", r)
            self.carry["repositoryCreated"] = True
            self.mark_changed()
            created = True
        # 2. its settings
        if action(p, "settings") == "update" or action(p, "visibility") == "update" or created:
            a = {"owner": d.owner, "name": d.repo_name, "description": d.description,
                 "topics": topics}
            for k in PP.SETTINGS_KEYS:
                a[k] = "true" if d.settings[k] else "false"
            if action(p, "visibility") == "update":
                a["visibility"] = d.visibility
                a["confirmVisibility"] = d.visibility
            a["mode"] = "apply"
            given = a.get("confirmVisibility")
            r = self.call(GH, "github_repo-configure", a,
                          on_cut=lambda r: self.visibility_cut(r, given))
            if _status(r) not in ("updated", "unchanged") or _pending(r):
                self.repository_stop("settings", "github_repo-configure", r)
            self.note("github_repo-configure", r)
            if _status(r) == "updated" and given:
                self.visibility_done(given)
            if _status(r) == "updated":
                self.mark_changed()
                if action(p, "visibility") == "update" and d.visibility == "public":
                    made_public = True
        # 3. the declaration, sent as the first content
        if action(p, "declaration") == "send" or created:
            a = {"owner": d.owner, "name": d.repo_name}
            if self.settings_file(p) == PP.SETTINGS_AS_DECLARED:
                # The birth's first content: the declaration and the settings file.
                a["with"] = PP.SETTINGS_FILE
            a["mode"] = "apply"
            r = self.call(GH, "github_checkout-setup", a)
            if _status(r) not in ("created", "unchanged") or _pending(r):
                self.repository_stop("declaration", "github_checkout-setup", r)
            self.note("github_checkout-setup", r)
            if _status(r) == "created":
                self.mark_changed()
        # 4. the protection
        if action(p, "protection") in ("create", "update") or created or made_public:
            a = {"owner": d.owner, "name": d.repo_name}
            name = "github_branch-protect"
            if p.outputs.get("checks") == "ci":
                a["checks"] = "ci"
                name = "github_branch-protect checks=ci"
            a["mode"] = "apply"
            r = self.call(GH, "github_branch-protect", a, line=name)
            limit = (d.visibility == "private" and _status(r) == "pending"
                     and all(x.get("reason") == "plan-limit" for x in _pending(r))
                     and _pending(r))
            if not limit and (_status(r) not in ("created", "updated", "unchanged")
                              or _pending(r)):
                self.repository_stop("protection", name, r)
            self.note(name, r)
            if _status(r) in ("created", "updated"):
                self.mark_changed()

    # -- the environment's sub-steps 5 to 13 -----------------------------------

    def environment_steps(self):
        """Sub-steps 5 to 13 of the environment the run works in (self.env), by its plan
        (plan_of). After an earlier environment changed Google Cloud in this command (the
        shared instance it started, say), the plan is made again first."""
        if self.ran_environment and self.cloud_changes > self.cloud_seen:
            p = self.make_plan(self.plan_args(), "the plan of %s" % self.env)
            if p.failure is not None:
                raise _Final("updated", [item("verify", VERIFY_HOW)])
            self.plan = p
        self.cloud_seen = self.cloud_changes
        p = self.here = plan_of(self.plan, self.env)
        self.db_plan = p
        ran5 = self.substep_5()
        ran6, updated6 = self.substep_6(ran5)
        if self.project is None and (self.env_updated or updated6):
            self.substep_7()
        self.substep_8()
        self.substep_9()
        ran10 = self.substep_10()
        self.substep_11(ran10)
        ran12 = self.substep_12()
        self.substep_12b(ran12)
        self.substep_12c()
        self.substep_12a()
        self.substep_13()
        self.ran_environment = True

    env_updated = False

    def cloud_stop(self, what, name, r, items=None, sentences=None, step5=True):
        """A stop in sub-steps 5 to 13: step 5 runs when something was changed."""
        self.stop_line(name, r)
        own = items is not None  # sub-steps 12 and 13: their one item, and only it
        if items is None:
            cause = first_sentence(r)
            items = [item(self.named(what), self.apply_how(as_how(cause)))] + _pending(r)
            sentences = [cause] if sentences is None else sentences
        else:
            items = [dict(x, item=self.named(x["item"])) for x in items]
        if self.changed and step5:
            raise _ToStep5(items, sentences or [], own_items=own)
        st = _status(r) if _status(r) in ("failed", "pending") else "failed"
        if self.changed:
            st = "updated"
        self.end(st, items, sentences=sentences or [])

    def substep_5(self):
        p = self.here
        row = PP.environment_item(self.env)
        a = action(p, row)
        if a not in ("create", "repair"):
            return False
        d = self.decl()
        args = {"project": d.name, "environment": self.env}
        if (d.cloud or {}).get("root") == "tst":
            args["root"] = "tst"
        args["mode"] = "apply"
        r = self.call(CLOUD, "gcp_environment-create", args,
                      what="the GCP project of %s" % self.env)
        st = _status(r)
        pid = _out(r).get("projectId")
        named = PROJECT_ENVIRONMENT_RE.match(pid) if isinstance(pid, str) else None
        if named is not None and named.group(1) != self.env:
            # A GCP project of another environment is never taken as this one's.
            self.stop_line("gcp_environment-create", r)
            sentence = OTHER_ENVIRONMENT_PROJECT % (pid, self.env)
            self.end("updated" if self.changed else "failed",
                     [item(row, as_how(sentence))], sentences=[sentence])
        if a == "create" and isinstance(pid, str) and pid and st != "failed":
            self.carry["project"] = {"id": pid,
                                     "how": "created" if st in ("created", "pending")
                                     else "found"}
            self.register_abort()
        if st in ("created", "updated") or (st == "pending" and self.project):
            self.mark_changed(cloud=True)
        if st in ("created", "updated", "unchanged") and not _pending(r):
            self.note("gcp_environment-create", r)
            self.project_id = pid
            self.env_updated = st == "updated" and a == "repair"
            return True
        self.cloud_stop(row, "gcp_environment-create", r)

    project_id = None

    def current_project_id(self):
        """The GCP project of the environment the run works in: the one this run created
        or found there, or the plan's of that environment."""
        if self.project:
            return self.project["id"]
        if self.project_id:
            return self.project_id
        env = (self.here or self.plan).outputs.get("environment") or {}
        return env.get("projectId")

    def services_list(self):
        d = self.decl()
        services = list(self.source.reads.values["services"])
        if d.database_components:
            services.append("sqladmin.googleapis.com")
        return services

    def substep_6(self, ran5):
        if not (action(self.here, "apis") == "enable" or ran5):
            return False, False
        r = self.call(CLOUD, "gcp_services-enable",
                      {"projectId": self.current_project_id(),
                       "services": ",".join(self.services_list()), "mode": "apply"},
                      what="the APIs")
        if _status(r) in ("updated", "unchanged") and not _pending(r):
            self.note("gcp_services-enable", r)
            if _status(r) == "updated":
                self.mark_changed(cloud=True)
                self.carry["apisEnabled"] = True
            return True, _status(r) == "updated"
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        self.cloud_stop("apis", "gcp_services-enable", r)

    # -- the wait for just-enabled APIs ----------------------------------------

    def refused_plan(self, plan):
        """The plan failed on a read that the APIs just enabled (in the carry's
        environment) may still refuse."""
        e = self.carry["environment"]
        return (self.carry["apisEnabled"] and plan.failure is not None
                and plan.failure.item in [PP.pending_name(n, e)
                                          for n in ("registry", "ci identity", "services")])

    def poll_plan(self, plan, args):
        """The plan polled by the wait for just-enabled APIs (sub-step 7, step 5, or the
        first plan of a continuation of that wait)."""
        tries = self.carry["apisTries"] + 1  # this plan is the next try of the run
        while self.refused_plan(plan):
            if tries >= API_TRIES:
                self.apis_limit(APIS_LIMIT)
            self.carry["apisTries"] = tries
            self.api_wait(tries)
            tries += 1
            plan = self.make_plan(args, "the plan", step=False)
        self.apis_answered("aleogr:project-plan", tries)
        return plan

    def apis_answered(self, skill, tries):
        """The wait for just-enabled APIs is over: its tries are spent, and its sentence,
        when it waited, is said once in the run (carried to the run's last answer)."""
        self.carry["apisTries"] = 0
        if tries > 1 and self.carry["apisAnswered"] is None:
            self.carry["apisAnswered"] = [skill, tries]
            self.sentences.append(APIS_WAITED % (skill, tries))

    def api_wait(self, tries):
        if not self.ctx.wait():
            raise Continue(APIS_CONTINUE % (tries, API_TRIES),
                           lambda: self.apis_limit(APIS_WAIT_NOT_RUN))

    def apis_limit(self, sentence):
        """The wait for the APIs (of the carry's environment) passed its limit."""
        how = (APIS_HOW_CREATED % self.creation_wait()) if self.carry["project"] else APIS_HOW
        self.end("updated", [item(PP.pending_name("apis", self.carry["environment"]), how)],
                 sentences=[sentence])

    def poll_call(self, command, skill, args, what):
        """A Google Cloud skill of sub-steps 8 to 11: the first one after an enable is
        polled while it ends failed having changed nothing."""
        polled = self.apis_enabled and not self.carry["apisPolled"]
        self.carry["apisPolled"] = True
        r = self.call(command, skill, args, what=what)
        if not polled:
            return r
        tries = 1
        while _status(r) == "failed":
            if tries >= API_TRIES:
                self.apis_limit(APIS_LIMIT)
            # A continuation goes on with the plan as the next try: it reads the same.
            self.carry["apisTries"] = tries
            self.api_wait(tries)
            tries += 1
            r = self.call(command, skill, args, what=what, step=False)
        self.apis_answered(skill, tries)
        return r

    def substep_7(self):
        args = self.plan_args()
        self.carry["apisPolled"] = True
        p = self.make_plan(args, "the plan")
        if self.apis_enabled:
            p = self.poll_plan(p, args)
        if p.failure is not None:
            raise _Final("updated", [item("verify", VERIFY_HOW)])
        here = plan_of(p, self.env)  # the rows of this environment, by today's names
        acting = [row for row in here.items if row[2] != NONE]
        if all(owner_row(here, row) for row in acting):
            raise _Final("updated", p.pending)
        left = [row[0] for row in acting
                if row[0] in (PP.environment_item(self.env), "apis")]
        if left:
            raise _Final("updated", [item(self.named(n), CONFIRM_HOW) for n in left])
        self.plan = p
        self.here = here
        self.db_plan = here

    def created_or_found(self):
        return self.project is not None

    def substep_8(self):
        if not (action(self.here, "registry") == "create" or self.created_or_found()):
            return
        d = self.decl()
        r = self.poll_call(REGISTRY, "gcp-artifact-registry_repository-create",
                           {"projectId": self.current_project_id(), "project": d.name,
                            "environment": self.env, "region": d.region, "mode": "apply"},
                           "the image repository")
        if _status(r) in ("created", "unchanged") and not _pending(r):
            self.note("gcp-artifact-registry_repository-create", r)
            if _status(r) == "created":
                self.registry_created = True
                self.mark_changed(cloud=True)
            return
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        self.cloud_stop("registry", "gcp-artifact-registry_repository-create", r)

    def substep_9(self):
        if not (action(self.here, "registry") in ("create", "configure")
                or self.created_or_found()):
            return
        d = self.decl()
        r = self.poll_call(REGISTRY, "gcp-artifact-registry_cleanup-configure",
                           {"projectId": self.current_project_id(), "project": d.name,
                            "region": d.region,
                            "keep": PP._scalar_text(self.source.reads.values["keep"]),
                            "mode": "apply"}, "the cleanup policy")
        if _status(r) in ("updated", "unchanged") and not _pending(r):
            self.note("gcp-artifact-registry_cleanup-configure", r)
            if _status(r) == "updated":
                self.mark_changed(cloud=True)
            return
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        self.cloud_stop("registry", "gcp-artifact-registry_cleanup-configure", r)

    def substep_10(self):
        if not (action(self.here, "ci identity") in ("create", "update")
                or self.created_or_found()):
            return False
        d = self.decl()
        r = self.call(GH, "github_repo-describe", {"owner": d.owner, "name": d.repo_name},
                      read_only=True, what="the CI identity")
        o = _out(r)
        if _status(r) != "unchanged" or o.get("exists") is not True:
            self.cloud_stop("ci identity", "github_repo-describe", r)
        v = self.source.reads.values
        r = self.poll_call(CLOUD, "gcp_ci-identity-setup", {
            "projectId": self.current_project_id(), "project": d.name,
            "repository": d.full, "repositoryId": PP._scalar_text(o.get("id")),
            "ownerId": PP._scalar_text(o.get("ownerId")), "branch": o.get("defaultBranch"),
            "workflow": "%s/.github/workflows/%s" % (v["workflows"], v["deployWorkflow"]),
            "mode": "apply"}, "the CI identity")
        if _status(r) in ("created", "updated", "unchanged") and not _pending(r):
            self.note("gcp_ci-identity-setup", r)
            self.account = _out(r).get("account")
            self.provider = _out(r).get("provider")
            if _status(r) in ("created", "updated"):
                self.identity_changed = True
                self.mark_changed(cloud=True)
            return True
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        self.cloud_stop("ci identity", "gcp_ci-identity-setup", r)

    def ci_account(self):
        if self.account:
            return self.account
        return "%s-ci@%s.iam.gserviceaccount.com" % (self.decl().name,
                                                   self.current_project_id())

    def substep_11(self, ran10):
        registry = state(self.here, "registry")
        if not (action(self.here, "ci identity") == "grant" or (
                ran10 and registry not in ("in another region", "not a Docker repository"))):
            return
        d = self.decl()
        r = self.poll_call(REGISTRY, "gcp-artifact-registry_access-grant",
                           {"projectId": self.current_project_id(), "project": d.name,
                            "region": d.region, "identity": self.ci_account(), "role": "push",
                            "mode": "apply"}, "the push access")
        if _status(r) in ("updated", "unchanged") and not _pending(r):
            self.note("gcp-artifact-registry_access-grant", r)
            if _status(r) == "updated":
                self.mark_changed(cloud=True)
            return
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        self.cloud_stop("registry", "gcp-artifact-registry_access-grant", r)

    def deploy_args(self, env=None):
        d = self.decl()
        v = self.source.reads.values
        a = {"projectId": self.current_project_id(), "project": d.name, "environment": self.env,
             "region": d.region, "components": ",".join(d.names),
             "maxInstances": PP._scalar_text(v["maxInstances"]),
             "cpu": PP._scalar_text(v["cpu"]), "memory": PP._scalar_text(v["memory"]),
             "ciAccount": self.ci_account(),
             "placeholderImage": self.defaults("project.deploy.placeholderImage")}
        if env is not None:
            a["env"] = env
        public = d.public_names
        if public:
            # Every call for a declaration with a public component names them: without
            # `public` the security pass would close a service that is open as declared.
            # Only what confirmPublic names, a confirmation checked against the plan
            # (step 3), is opened.
            a["public"] = ",".join(public)
            confirmed = [n for n in (self.public_arg or []) if n in public]
            if confirmed:
                a["confirmPublic"] = ",".join(confirmed)
        a["mode"] = "apply"
        return a

    def deploy_setup(self, a, what):
        """gcp_deploy-setup, and what it opened: the components it opened are this
        run's, and the confirmPublic it was given is then applied."""
        r = self.call(CLOUD, "gcp_deploy-setup", a, what=what,
                      on_cut=lambda r: self.public_cut(r, a))
        opened = [n for n in (_out(r).get("opened") or [])
                  if isinstance(n, str) and COMPONENT_RE.fullmatch(n)]
        for n in opened:
            if n not in self.carry["publicOpened"]:
                self.carry["publicOpened"].append(n)
        if opened:
            self.public_applied()
            self.say_opened()
        return r

    def public_applied(self):
        if self.public_arg:
            self.carry["publicConfirmed"] = list(self.public_arg)

    def public_cut(self, r, a):
        """A limit of the run ended gcp_deploy-setup after it changed something, with a
        confirmPublic: the component may be open. The next command's plan reads it:
        still closed, the check of step 3 holds as before; open, the check is skipped
        for this run's own change (public_applied_earlier)."""
        if a.get("confirmPublic") and (_status(r) in ("created", "updated")
                                       or wrote_before_abort(r)):
            self.public_applied()

    def deploy_ok(self, r):
        """created/updated/unchanged with no pending item but `access`; the item access is
        carried. An opening that waits for its confirmation (the items `confirm public
        <component>`, with nothing else left) is not a stop: nothing was opened, and the
        last plan says what opens it."""
        asks = [x for x in _pending(r) if str(x.get("item")).startswith("confirm public ")]
        others = [x for x in _pending(r) if x.get("item") != "access" and x not in asks]
        for x in _pending(r):
            if x.get("item") == "access":
                self.carry["access"] = x
        allowed = ("created", "updated", "unchanged") + (("pending",) if asks else ())
        return _status(r) in allowed and not others

    def deploy_stop(self, r, database_stop=False):
        """A stop of gcp_deploy-setup: the sentences naming what is still open, and one
        item."""
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        open_lines = [l.strip() for l in _answer(r) if l.strip().startswith("The service ")
                      and (" is still open" in l or " is still without the login" in l)]
        for x in _pending(r):
            if x.get("item") == "access":
                self.carry["access"] = x
        if database_stop:
            return open_lines
        self.cloud_stop("services", "gcp_deploy-setup", r, items=[item("services", SERVICES_HOW)],
                        sentences=open_lines)

    def substep_12(self):
        p = self.here
        if not (action(p, "services") in ("create", "update") and not self.created_or_found()
                and action(p, "ci identity") != "fix by hand"):
            return None
        r = self.deploy_setup(self.deploy_args(), "the services")
        if self.deploy_ok(r):
            self.note("gcp_deploy-setup", r)
            if _status(r) in ("created", "updated"):
                self.mark_changed(cloud=True)
            return _status(r)
        self.deploy_stop(r)

    def substep_12b(self, ran12):
        """The plan again, after the services were made: the rows that waited for them
        (the addresses, the database) are read only now."""
        database = state(self.here, "database") == PP.FOLLOWS_SERVICES
        addresses = state(self.here, "addresses") == PP.ADDRESSES_FOLLOW
        if ran12 not in ("created", "updated") or not (database or addresses):
            return
        p = self.make_plan(self.plan_args(), "the plan of the database" if database
                           else "the plan of the addresses")
        if p.failure is not None:
            raise _Final("updated", [item("verify", VERIFY_HOW)])
        self.db_plan = plan_of(p, self.env)

    # -- sub-step 12c: the addresses -------------------------------------------

    def substep_12c(self):
        """The addresses the plan made after the services says are missing: the mappings
        (gcp_address-setup: it creates only the missing ones), then the DNS records
        (cloudflare_record-add) of the hosts whose mapping exists by that result, never
        of a host whose mapping is blocked, other, refused or failed. Each of the two is
        invoked only when the plan says a piece of its kind is missing.

        Host by host: a host that needs attention by the plan (its mapping `other` or
        `refused`, its record `other`, another project's included) is never named to
        either skill, and it holds no other host: the hosts that are plainly missing are
        made beside it. So the step runs when the row's action is `create`, and also
        when it is `fix by hand` beside a host that is plainly missing (makes_addresses).
        The hosts go five at a time (address_batches): each batch's mappings, then the
        records of the hosts of that batch whose mapping exists, each call a step like
        any other, so a run with many tenants continues between the batches and the
        next command, which plans again, asks only for what is still missing. A host
        that was not made in a batch holds no later batch; a DNS key that is not ready,
        or records that could not be read or made, end the sub-step at once.
        The row has either action only when the row services has none (every service
        exists, its login on, nobody let in without it) and the DNS key is ready, so no
        mapping is made for a service the security pass has not closed, and none waits
        for a record that cannot be made."""
        p = self.db_plan
        if not makes_addresses(p):
            return
        d = self.decl()
        v = self.source.reads.values
        planned = dict((a.get("host"), a) for a in p.outputs.get("addresses") or []
                       if isinstance(a, dict))
        # Only the hosts whose own state allows a write: nothing of them needs attention.
        hosts = [x for x in PP.declared_hosts(d, self.env, v["domain"])
                 if writable(planned.get(x[1]))]
        if not hosts:
            return
        # The shared project, which keeps the key, by this skill's own read, before
        # anything is made (a read: the step limit does not hold it).
        r = self.call(CLOUD, "gcp_environment-describe",
                      {"project": v["sharedProject"], "platform": "shared"}, read_only=True,
                      what="the shared project", step=False)
        shared = _out(r).get("projectId")
        if _status(r) != "unchanged" or _out(r).get("exists") is not True or not shared:
            if _status(r) == "unchanged":
                sentence = ADDRESSES_SHARED_NOT_READY
            elif first_sentence(r).startswith("More than one GCP project"):
                sentence = SHARED_AMBIGUOUS
            else:
                sentence = SHARED_UNREADABLE
            self.address_stop([sentence], [item("addresses", ADDRESSES_HOW)])
        sentences, items = [], []
        failed = False
        # The hosts five at a time (address_batches): each call of a write skill is a
        # step, so the step limit and the continuation apply between the batches.
        for batch in address_batches(hosts):
            failed, stop = self.address_batch(batch, planned, shared, sentences, items,
                                              failed)
            if stop:
                break
        if items:
            self.address_stop(sentences + [ADDRESSES_NOT_ALL_MADE], items, failed=failed)

    def address_batch(self, hosts, planned, shared, sentences, items, failed):
        """One batch of sub-step 12c: the mappings of its hosts, then the DNS records of
        those whose mapping exists. `hosts`: at most ADDRESS_BATCH of the writable hosts,
        as declared_hosts gives them. Adds to `sentences` and `items` what was not
        made; returns (failed, stop): `stop` when nothing of a later batch may be made
        (the DNS key is not ready, or the records could not be read or made)."""
        d = self.decl()
        v = self.source.reads.values
        names = [h for _c, h, _s in hosts]
        # Each skill is invoked only for what the plan says is missing: the mappings'
        # when a host has none, the records' when a mapped host has none.
        unmapped = [h for h in names if planned[h]["mapping"] == "missing"]
        no_record = [h for h in names if planned[h]["record"] != "ready"]
        mapped = list(names)
        # 1. the mappings
        if unmapped:
            setup = self.address_setup_args(hosts)
            self.only_writable(planned, names)
            r = self.call(CLOUD, "gcp_address-setup",
                          setup, what="the addresses")
            states = PP._host_states(_out(r).get("addresses"), names, "state", SETUP_STATES)
            # A create that ran changed the cloud, whatever its host's state is.
            ran = _out(r).get("createRan")
            ran = [h for h in (ran if isinstance(ran, list) else []) if h in names]
            if any(x.get("state") == "created" for x in (states or {}).values()) \
                    or _status(r) in ("created", "updated"):
                self.add_line("gcp_address-setup: created")
                self.mark_changed(cloud=True)
            elif ran:
                self.mark_changed(cloud=True)
            if states is None:
                # A result that is not one state per host (a first read failed, gcloud
                # has no beta commands): its sentence, and nothing of an address goes on.
                self.address_stop(sentences + _answer(r)[:1] + [ADDRESSES_NOT_READ],
                                  items + [item("addresses", ADDRESSES_HOW)], failed=True)
            # A result is read by each host's state, never by its status alone: a host
            # goes on to its record only when its mapping exists.
            mapped = [h for h in names if states[h]["state"] in MAPPED]
            for h in names:
                if h in mapped:
                    continue
                failed = failed or states[h]["state"] == "failed" or h in ran
                sentences += host_lines(r, h)
                hows = [x.get("how") for x in _pending(r) if x.get("item") == h
                        and isinstance(x.get("how"), str)]
                how = hows[0] if hows else None
                if how and how.endswith(SETUP_AGAIN_TAIL):
                    how = how[:-len(SETUP_AGAIN_TAIL)]
                items.append(item("address: %s" % h,
                                  ADDRESS_HOW % how if how else ADDRESSES_HOW))
        # 2. the DNS records, of the hosts whose mapping exists
        if mapped and any(h in no_record for h in mapped):
            self.only_writable(planned, mapped)
            r = self.call(DNS, "cloudflare_record-add",
                          {"projectId": shared, "secret": v["dnsSecret"],
                           "domain": v["domain"], "project": d.name,
                           "hosts": ",".join(mapped), "mode": "apply"},
                          what="the DNS records")
            o = _out(r)
            # A POST that ran may have written, whatever its host's state is.
            if o.get("created") or _status(r) in ("created", "updated"):
                self.add_line("cloudflare_record-add: created")
                self.mark_changed(cloud=True)
            elif o.get("posted"):
                self.mark_changed(cloud=True)
            records = PP._host_states(o.get("hosts"), mapped, "record", RECORD_APPLY_STATES)
            if o.get("key") in PP.KEY_NOT_READY:
                # No later batch: a mapping would wait for a record that cannot be made.
                sentences.append(KEY_NOT_READY)
                items.append(item("dns key", KEY_NOT_READY_HOW))
                return failed, True
            if o.get("key") != "ready" or records is None:
                sentences.append(RECORDS_NOT_MADE)
                items.append(item("addresses", ADDRESSES_HOW))
                return True, True
            for h in mapped:
                st = records[h]["record"]
                if st in RECORD_MADE:
                    continue
                sentences += host_lines(r, h)
                hows = [x.get("how") for x in _pending(r)
                        if x.get("item") == "record: %s" % h
                        and isinstance(x.get("how"), str)]
                if st == "failed" or not hows:
                    failed = failed or st == "failed"
                    items.append(item("address: %s" % h, RECORD_FAILED_HOW % h))
                else:
                    items.append(item("address: %s" % h, ADDRESS_HOW % hows[0]))
        return failed, False

    def address_setup_args(self, hosts):
        """The arguments of gcp_address-setup for a batch of hosts."""
        d = self.decl()
        a = {"projectId": self.current_project_id(), "region": d.region,
             "project": d.name, "domain": self.source.reads.values["domain"],
             "addresses": PP.addresses_argument(hosts)}
        if d.public_names:
            # The services of the components declared public: for those the check
            # before a create also accepts the one shape of an open service.
            a["public"] = ",".join("%s-%s" % (d.name, n) for n in d.public_names)
        a["mode"] = "apply"
        return a

    @staticmethod
    def only_writable(planned, hosts):
        """Right before each write skill is invoked: every host it is given is one
        whose own state, by the plan, allows it. A host that needs attention reaching
        this point is a bug of this module, and nothing is invoked then."""
        refused = [h for h in hosts if not writable(planned.get(h))]
        if not hosts or refused:
            raise AssertionError("a host that needs attention would be written: %s"
                                 % ", ".join(refused))

    def address_stop(self, sentences, items, failed=False):
        """A stop of sub-step 12c: the sentences of what was not made and its items, and
        only those; step 5 runs when something was changed in this run."""
        items = [dict(x, item=self.named(x["item"])) for x in items]
        if self.changed:
            raise _ToStep5(items, sentences, own_items=True)
        self.end("failed" if failed else "pending", items, sentences=sentences)

    # -- sub-step 12a: the database --------------------------------------------

    def database_row(self):
        """The row of "Which steps run", from the database's plan alone."""
        p = self.db_plan
        st = state(p, "database")
        db = p.outputs.get("database") or {}
        instance_state = db.get("instanceState")
        if st == "differs: settings":
            return "settings"
        if db.get("start") is True:
            return "start"
        if instance_state == "running":
            return "running"
        if instance_state == "starting":
            return "starting"
        return "other"

    def substep_12a(self):
        d = self.decl()
        p = self.db_plan
        if not d.database_components or action(p, "database") not in DATABASE_ACTIONS:
            return
        row = self.database_row()
        steps = DATABASE_STEPS[row]
        db = p.outputs.get("database") or {}
        self.dbnames = list(db.get("components") or d.database_names)
        if row == "start" and not self.confirm:
            self.database_stop(None, sentence=START_NEEDS_CONFIRM,
                               one=item("confirm", self.start_how()), status="pending")
        if row == "start" and self.start_unknown_now():
            # This run asked for the start (an earlier command, cut by a limit) and the
            # instance is still stopped: the start did not take effect. As a failed start
            # whose read shows it stopped: stop, and never start it a second time.
            self.carry["startAsked"] = False
            self.register_abort()
            self.database_stop(None, sentence=START_FAILURES[0],
                               one=item("database", START_FAILED_HOW))
        if row == "other":
            st = db.get("instanceState")
            how = (INSTANCE_UNKNOWN_HOW if st == "unknown" or st is None
                   else INSTANCE_STATE_HOW % (st, st))
            self.database_stop(None, sentence=None, one=item("database", how),
                               status="pending", how_only=True)
        if row == "starting" and not self.carry["startedInstance"] \
                and not self.carry["startAsked"]:
            self.carry["alreadyStarting"] = True
        for step in steps:
            getattr(self, "database_" + step)()

    dbnames = ()

    def database_0a(self):
        """The code first, before anything that costs."""
        d = self.decl()
        by_name = {c["name"]: c for c in d.database_components}
        for n in sorted(_names_of(state(self.db_plan, "components"), "to generate: ")):
            c = by_name.get(n)
            if c is None or n in self.go_done:
                continue
            r, ok = self.go_setup(c)
            if _status(r) == "created":
                self.carry["wroteCode"] = True
            if not ok:
                cause = first_sentence(r)
                if self.written:
                    items = [item(n, FILES_KEPT_HOW % as_how(cause))] + _pending(r)
                else:
                    items = [item(n, as_how(cause))] + _pending(r)
                st = "updated" if self.changed else (
                    _status(r) if _status(r) in ("failed", "pending") else "failed")
                sentences = _answer(r)[:1] + [NOTHING_FOR_DATABASE]
                if self.carry["cloudChanged"]:
                    raise _ToStep5(items, sentences, own_items=True)
                self.end(st, items, sentences=sentences)

    def database_0b(self):
        """The shared project, by this skill's own read."""
        r = self.call(CLOUD, "gcp_environment-describe",
                      {"project": self.source.reads.values["sharedProject"],
                       "platform": "shared"}, read_only=True, what="the shared project")
        o = _out(r)
        services = o.get("enabledServices") if isinstance(o.get("enabledServices"), list) else []
        if (_status(r) == "unchanged" and o.get("exists") is True
                and "sqladmin.googleapis.com" in services and o.get("projectId")):
            self.shared_project_id = o["projectId"]
            return
        if _status(r) == "unchanged":
            sentence = SHARED_NOT_READY
        elif first_sentence(r).startswith("More than one GCP project"):
            sentence = SHARED_AMBIGUOUS
        else:
            sentence = SHARED_UNREADABLE
        self.database_stop(r, sentence=sentence)

    def switch_arguments(self):
        return {"region": self.defaults("cloud.region"),
                "timeZone": self.defaults("platform.switch.timeZone"),
                "weeknightStop": self.defaults("platform.switch.weeknightStop"),
                "weekendStop": self.defaults("platform.switch.weekendStop"),
                "repository": self.defaults("platform.switch.repository")}

    def database_0c(self):
        """The night stop, read right before the start."""
        a = {"projectId": self.shared_project_id,
             "instance": self.source.reads.values["instance"]}
        a.update(self.switch_arguments())
        a["mode"] = "plan"
        r = self.call(DB, "gcp-cloud-sql_instance-switch-setup", a, read_only=True,
                      what="the night stop")
        if _out(r).get("ready") is True:
            return
        self.database_stop(r, sentence=NIGHT_STOP_NOT_CONFIRMED,
                           one=item("database", NIGHT_STOP_HOW), status="pending")

    def database_0d(self):
        """Stage 6.2b: the platform's database administrator, read right before the start
        (gcp-cloud-sql_admin-setup part=user mode=plan: it writes nothing, and its account,
        role and impersonation are readable while the instance is stopped). `blocked` (what
        only platform-apply makes is missing or needs attention) ends the run `pending`
        before the start, as step u would after the wait. Anything else goes on: the Data
        API and the database user are step u's, with the instance running."""
        r = self.call(DB, "gcp-cloud-sql_admin-setup",
                      {"sharedProjectId": self.shared_project_id,
                       "instance": self.source.reads.values["instance"], "part": "user",
                       "mode": "plan"}, read_only=True,
                      what="the platform's database administrator")
        if _status(r) != "blocked":
            return
        self.database_stop(r, sentences=[ADMIN_NOT_READY] + _answer(r),
                           one=item("database", ADMIN_HOW), status="pending")

    def database_a(self):
        """The start (only with confirm=yes given, step 3)."""
        if not self.confirm:  # never reached: substep_12a stops first
            self.database_stop(None, sentence=START_NEEDS_CONFIRM,
                               one=item("confirm", self.start_how()), status="pending")
        # Before the start is invoked: from now on, until a read tells, this run may have
        # started the instance (the cost, the aborted run's lines, and never "already
        # starting" for the instance it finds starting later).
        self.check_step("the start of the shared instance")
        self.carry["startAsked"] = True
        self.register_abort()
        r = self.call(DB, "gcp-cloud-sql_instance-start",
                      {"projectId": self.shared_project_id,
                       "instance": self.source.reads.values["instance"]},
                      what="the start of the shared instance", step=False,
                      on_cut=self.start_cut)
        st = _status(r)
        self.carry["startAsked"] = st == "updated"  # its outcome is known from here
        if st == "updated":
            self.carry["startedInstance"] = True
            self.mark_changed(cloud=True)
            self.note("gcp-cloud-sql_instance-start", r)
            self.register_abort()
            return
        self.register_abort()
        if st == "unchanged":
            return
        if _out(r).get("state") == "unknown":
            sentence = START_STATE_UNKNOWN
        else:
            known = [l for l in _answer(r) if l in START_FAILURES]
            sentence = known[0] if known else START_FAILURES[0]
            if _out(r).get("state") is None and sentence == START_FAILURES[2]:
                self.start_unknown = True
        self.database_stop(r, sentence=sentence, one=item("database", START_FAILED_HOW))

    def start_cut(self, r):
        """The start was ended by a limit of the run. When it ran no write (its aborted
        result says nothing had been written) the instance was not asked to start: the
        next command plans again, and the start's every gate runs again. Otherwise its
        outcome is not known until a plan reads the instance."""
        if common.REFUSED_NOTHING_WRITTEN in _answer(r) and _status(r) not in (
                "created", "updated"):
            self.carry["startAsked"] = False
            self.register_abort()

    def database_b(self):
        """The wait for the shared instance: thirty tries for the whole run."""
        d = self.decl()
        accounts = ",".join(d.account(n, self.current_project_id()) for n in self.dbnames)
        args = {"sharedProjectId": self.shared_project_id,
                "instance": self.source.reads.values["instance"], "project": d.name,
                "environment": self.env, "accounts": accounts}
        while True:
            tries = self.carry["instanceTries"] + 1
            r = self.call(DB, "gcp-cloud-sql_database-describe", args, read_only=True,
                          what="the wait for the shared instance",
                          step=tries == 1)
            self.carry["instanceTries"] = tries
            if _status(r) == "unchanged" and _out(r).get("read") is True:
                return
            if tries >= INSTANCE_TRIES:
                self.instance_limit(INSTANCE_LIMIT_STARTED if self.carry["startedInstance"]
                                    else INSTANCE_LIMIT)
            if not self.ctx.wait(counted=False):
                raise Continue(INSTANCE_CONTINUE % (tries, INSTANCE_TRIES),
                               lambda: self.instance_limit(INSTANCE_WAIT_NOT_RUN))

    def instance_limit(self, sentence):
        self.end("pending", [item(self.named("database"), INSTANCE_WAIT_HOW)],
                 sentences=[sentence])

    def database_u(self):
        """Stage 6.2b: the platform's database administrator, before anything is made in
        the instance (gcp-cloud-sql_admin-setup part=user: its Data API and its database
        user, never its account or its bindings). Only `ready` goes on; anything else
        ends the run `pending` before the database, with the skill's own lines: with
        ADMIN_NOT_READY and ADMIN_HOW when what platform-apply makes is not as it must
        be (`blocked`, or a state of ADMIN_NOT_MADE); otherwise (the instance stopped
        under the run, a read that failed, its database user not read yet) with the
        item `database` and the next run's how (ADMIN_AGAIN_HOW)."""
        r = self.call(DB, "gcp-cloud-sql_admin-setup",
                      {"sharedProjectId": self.shared_project_id,
                       "instance": self.source.reads.values["instance"], "part": "user",
                       "mode": "apply"}, what="the platform's database administrator")
        if _status(r) in ("updated", "unchanged") and _out(r).get("state") == "ready":
            self.note("gcp-cloud-sql_admin-setup", r)
            if _status(r) == "updated":
                self.mark_changed(cloud=True)
            return
        if _status(r) == "blocked" or _out(r).get("state") in ADMIN_NOT_MADE:
            self.database_stop(r, sentences=[ADMIN_NOT_READY] + _answer(r),
                               one=item("database", ADMIN_HOW), status="pending")
        self.database_stop(r, sentences=_answer(r), one=item("database", ADMIN_AGAIN_HOW),
                           status="pending")

    def database_c(self):
        d = self.decl()
        r = self.call(DB, "gcp-cloud-sql_database-create",
                      {"sharedProjectId": self.shared_project_id,
                       "instance": self.source.reads.values["instance"], "project": d.name,
                       "environment": self.env, "mode": "apply"}, what="the database")
        # Stage 6.2b: `updated` is a database found open and closed by this run.
        if _status(r) in ("created", "updated", "unchanged") and not _pending(r):
            self.note("gcp-cloud-sql_database-create", r)
            if _status(r) in ("created", "updated"):
                self.mark_changed(cloud=True)
            return
        self.database_stop(r)

    def database_d(self):
        d = self.decl()
        for n in self.dbnames:
            r = self.call(DB, "gcp-cloud-sql_access-grant",
                          {"sharedProjectId": self.shared_project_id,
                           "instance": self.source.reads.values["instance"],
                           "account": d.account(n, self.current_project_id()),
                           "project": d.name, "environment": self.env,
                           "mode": "apply"}, what="the database user of %s" % n)
            if _status(r) in ("updated", "unchanged") and not _pending(r):
                self.note("gcp-cloud-sql_access-grant", r)
                if _status(r) == "updated":
                    self.mark_changed(cloud=True)
                continue
            self.database_stop(r)

    def database_e(self):
        d = self.decl()
        env = PP.database_settings(d.name, d.database_names, self.shared_project_id, d.region,
                                   self.source.reads.values["instance"],
                                   self.current_project_id(), self.env)
        r = self.deploy_setup(self.deploy_args(env=env), "the database settings")
        if self.deploy_ok(r):
            self.note("gcp_deploy-setup", r)
            if _status(r) in ("created", "updated"):
                self.mark_changed(cloud=True)
            return
        open_lines = self.deploy_stop(r, database_stop=True)
        self.database_stop(r, sentences=open_lines)

    def database_stop(self, r, sentence=None, sentences=None, one=None, status=None,
                      how_only=False):
        """A stop of sub-step 12a: the stopping skill's sentence (or this sub-step's), the
        sentence that the database was not all made, and exactly one item."""
        if r is not None:
            self.stop_line(_skill_name(r), r)
            if _status(r) in ("created", "updated"):
                self.mark_changed(cloud=True)
        names = ", ".join(self.dbnames)
        said = []
        if not how_only:
            if sentence is not None:
                said.append(sentence)
            elif sentences:
                said += sentences
            elif r is not None:
                said += _answer(r)
            if sentence != START_NEEDS_CONFIRM:
                said.append(NOT_ALL_MADE % names)
        items = [one or item("database", DATABASE_HOW % names)]
        items = [dict(x, item=self.named(x["item"])) for x in items]
        if status is None:
            status = _status(r) if r is not None and _status(r) in ("failed", "pending") \
                else "failed"
        if self.carry["cloudChanged"]:
            raise _ToStep5(items, said, own_items=True)
        self.end(status, items, sentences=said)

    # -- sub-step 13 -----------------------------------------------------------

    def substep_13(self):
        """The repository's four CI secrets of the environment the run works in, by its
        names (ci_secret_names): dev's GCP_*, hom's GCP_HOM_*. The identity's output
        names its values by dev's words in every environment."""
        p = self.here
        st = state(p, "ci secrets")
        if not (action(p, "ci secrets") == "set" or st in (
                PP.FOLLOWS_ENVIRONMENT, PP.FOLLOWS_APIS, "follows the ci identity")):
            return
        if "fix by hand" in (action(p, "registry"), action(p, "ci identity")):
            return
        provider = self.provider or ((p.outputs.get("ciVariables") or {})
                                     .get("GCP_WIF_PROVIDER"))
        if not provider:
            return
        d = self.decl()
        pid = self.current_project_id()
        values = (pid, provider, self.ci_account(),
                  "%s-docker.pkg.dev/%s/%s" % (d.region, pid, d.name))
        variables = ",".join("%s=%s" % (n, v) for n, v in
                             zip(common.ci_secret_names(self.env), values))
        a = {"owner": d.owner, "name": d.repo_name, "kind": "secrets", "variables": variables}
        if self.created_or_found() or self.registry_created or self.identity_changed:
            a["replace"] = "yes"
        a["mode"] = "apply"
        r = self.call(GH, "github_variables-set", a, what="the CI secrets")
        if _status(r) in ("updated", "unchanged") and not _pending(r):
            self.note("github_variables-set", r)
            if _status(r) == "updated":
                self.mark_changed(cloud=True)
            return
        if _status(r) in ("created", "updated"):
            self.mark_changed(cloud=True)
        self.cloud_stop("ci secrets", "github_variables-set", r,
                        items=[item("ci secrets", SECRETS_HOW)], sentences=[])

    # ======================================================================
    # The removal (stage 6.1a): the run's last step before the closing plan

    def removal_step(self):
        """The components, the database and the addresses that this command's first plan
        removes and confirmRemove names. The addresses first: five hosts a call, and per
        batch the DNS records first (cloudflare_record-remove), then the mappings
        (gcp_address-remove) of the hosts whose record ended `removed` or was `absent`,
        so that no record of ours points at a name Google no longer holds for us. Then
        the pieces of each component (stage 6.1b, stage 6.1c-1), only when every address
        of it ended `removed` or was `absent`, and the database, in the design's order
        (removal_phases): the services, the roles, the start of a stopped instance, the
        database (its copy read back first), the database users, the accounts whose user
        is gone, the images. Each skill reads a piece again and removes it only when it
        is exactly the tooling's. Each host and each component by itself: one that fails
        or is blocked holds no other. Without confirmRemove nothing is removed, and the
        run says so (answer()).

        Only from this command's first plan (never from a plan made after an update of
        the folder), and only what confirmRemove names: in a later command of a run,
        what is already removed is no longer listed, and is not asked for; the pieces of
        the components and the database are those the first command that reached them
        took (the carry's `removal`), and the run goes on from where it was.

        Stage 6.3a: in each declared environment, in order, each entered by go_to (a
        later one only by may_enter_next: never while the removal of an earlier one is
        left open), each by its own plan of the first plan (plan_of), with what
        confirmRemove names of the union."""
        if self.remove_arg is None:
            return
        outs = self.taken_out()
        if not self.environments():
            # An environment taken out, or none: dev's, first, by go_to as any other
            # (stage 6.3c: the carry may be of an environment taken out after it).
            entered = self.go_to(PP.TAKEN_OUT, self.removal_idle(PP.TAKEN_OUT))
            if entered is False:
                return
            if entered:
                self.removal_in(self.first)
        else:
            for environment in self.environments():
                entered = self.go_to(environment, self.removal_idle(environment))
                if entered is None:
                    continue
                if not entered:
                    return
                self.removal_here()
        # Stage 6.3c: then each environment taken out after them, by the same rule
        # (go_to: never while something of an earlier one is open), one removal of an
        # environment a run.
        for environment in outs:
            entered = self.go_to(environment, self.removal_idle(environment))
            if entered is None:
                continue
            if not entered:
                return
            self.taken_out_removal(environment)

    def removal_idle(self, environment):
        """The first plan removes nothing of `environment` (stage 6.3c: of an environment
        taken out, its own names; of any other, nothing but the names of those)."""
        if environment in self.taken_out():
            p = self.out_plan(environment)
            return p is None or not self.removes(p)
        outs = self.out_names()
        return not [n for n in self.removes(plan_of(self.first, environment))
                    if n not in outs]

    def out_plan(self, environment, plan=None):
        """The plan of an environment taken out after the declared ones, of `plan` (by
        default this command's first): Plan.out_of; None when that plan did not find it."""
        p = self.first if plan is None else plan
        if p is None or p.failure is not None or environment not in PP.taken_out(p):
            return None
        return p.out_of(environment)

    def out_names(self):
        """What confirmRemove names of the environments taken out after the declared
        ones (their `env:<name>` and their database), by this command's first plan."""
        out = set()
        for environment in self.taken_out():
            p = self.out_plan(environment)
            if p is not None:
                out |= set(self.removes(p))
        return out

    def taken_out_removal(self, environment):
        """Stage 6.3c: the removal of an environment taken out after the declared ones
        (hom), the run in it (go_to), by its plan of this command's first (Plan.out_of):
        6.1c-2's removal, under its own name (confirmRemove=env:<name>[,<db>]), every call
        with its environment."""
        p = self.out_plan(environment)
        self.here = p
        R = self.removal
        if R is None:
            if p is None:
                return
            removing = self.removes(p)
            name = PP.environment_name(environment)
            if name not in removing or name not in self.remove_arg:
                return
        else:
            removing = self.removes(p) if p is not None else []
        self.environment_removal_step(p, removing)

    def removal_here(self):
        """The removal of the environment the run works in."""
        self.here = plan_of(self.plan, self.env)
        self.removal_in(plan_of(self.first, self.env))

    def removal_in(self, p):
        """The removal of one environment, by `p`, its plan of this command's first (never
        with a name of an environment taken out after the declared ones: stage 6.3c)."""
        outs = self.out_names()
        removing = [n for n in self.removes(p) if n not in outs]
        if self.remove_arg is None or (not removing and self.removal is None):
            return
        R = self.removal
        if (R["environment"] is not None) if R is not None else (
                PP.ENVIRONMENT_NAME in removing and PP.ENVIRONMENT_NAME in self.remove_arg):
            # Stage 6.1c-2: an environment taken out, one name for all of it.
            self.environment_removal_step(p, removing)
            return
        classes = dict((x.get("host"), x.get("removal")) for x in
                       p.outputs.get("notDeclared") or [] if isinstance(x, dict))
        hosts = [h for h in removing if "." in h and h in self.remove_arg
                 and classes.get(h) == PP.REMOVABLE and HOST_RE.fullmatch(h)]
        new = None
        if self.removal is None:
            new = self.removal_of(p, removing)
            if not hosts and not new["pieces"] and new["database"] is None:
                return
        shared, secret, domain = self.removal_shared()
        sentences, items = [], []
        failed = stop = False
        self.hosts_gone = set()
        for batch in PP.removal_batches(hosts):
            failed, stop = self.removal_batch(batch, removing, shared, secret, domain,
                                              sentences, items, failed)
            if stop:
                break
        hosts_left = bool(items)
        if new is not None:
            if stop:
                # Nothing after the addresses was removed (their sentence says so).
                for c in new["pieces"]:
                    items.append(self.removal_item(c))
                if new["database"]:
                    items.append(item("removal: %s" % new["database"],
                                      DATABASE_REMOVE_HOW % new["database"]))
                self.removal_stop(sentences, items, failed)
            for c in self.held_by_hosts(p, new["pieces"]):
                sentences.append(COMPONENT_HELD % c)
                new["held"].append(c)
            if new["pieces"] or new["database"]:
                self.carry["removal"] = new
        if self.removal is not None:
            failed = self.removal_phases(shared, sentences, items) or failed
        if items:
            if hosts_left:
                sentences.append(REMOVALS_NOT_ALL)
            self.removal_stop(sentences, items, failed)

    hosts_gone = None  # the hosts this command's removal found removed or absent

    def removal_shared(self):
        """(the shared project's id, the DNS secret's name, the domain): what every
        removal reads first. The shared project keeps the DNS key, and its policy tells
        a database component's account (gcp_deploy-remove reads it). Nothing is removed
        without it: the run stops here."""
        v = self.source.reads.values
        try:
            domain = v.get("domain") or self.defaults("domain")
            secret = v.get("dnsSecret") or self.defaults("platform.dns.secret")
            shared_name = v.get("sharedProject") or self.defaults("platform.shared.project")
        except PP.Invalid:
            self.removal_stop([REMOVALS_NOT_READ], [item("removals", REMOVALS_HOW)], True)
        r = self.call(CLOUD, "gcp_environment-describe",
                      {"project": shared_name, "platform": "shared"}, read_only=True,
                      what="the shared project", step=False)
        shared = _out(r).get("projectId")
        if _status(r) != "unchanged" or _out(r).get("exists") is not True or not shared:
            if _status(r) == "unchanged":
                sentence = REMOVE_SHARED_NOT_READY
            elif first_sentence(r).startswith("More than one GCP project"):
                sentence = SHARED_AMBIGUOUS
            else:
                sentence = SHARED_UNREADABLE
            self.removal_stop([sentence], [item("removals", REMOVALS_HOW)])
        self.shared_project_id = shared
        return shared, secret, domain

    # -- the removal of an environment taken out (stage 6.1c-2) ---------------------

    def environment_merged(self, p, name=PP.TAKEN_OUT):
        """The plan `p` is of an environment taken out, merged: its declaration (and the
        folder's, read by the run's last update) has `cloud` and no `environments`, and
        the plan read it as in the repository. Nothing of an environment is removed
        from any other plan. Stage 6.3c, `name` after dev (hom): both declarations have
        `cloud` and do not declare it, and `p` is its own plan (Plan.out_of), read as
        merged."""
        if p is None:
            return False
        if name == PP.TAKEN_OUT:
            return (PP.environment_out(p.reads.decl) and PP.environment_out(self.decl())
                    and getattr(p.reads, "environment_out", None) == PP.MERGED)
        return (not_declared(p.reads.decl, name) and not_declared(self.decl(), name)
                and getattr(p.reads, "env", None) == name
                and getattr(p.reads, "environment_out", None) == PP.MERGED)

    def environment_unused(self, p, name):
        """Stage 6.3c: the environment `name` taken out after dev is declared neither by
        this folder's declaration nor by the repository's copy, read by `p` (a copy that
        was not read holds it): nothing of the declarations uses its database or its
        accounts' database access, whatever the components say of dev's."""
        copy = getattr(p.reads, "repository_environments", None) if p is not None else None
        return (not_declared(self.decl(), name) and isinstance(copy, list)
                and name not in copy)

    def out_removal(self):
        """The run's removal is of an environment taken out after dev (stage 6.3c)."""
        R = self.removal
        return R is not None and R["environment"] is not None \
            and R["environment"]["name"] != PP.TAKEN_OUT

    def removal_first_plan(self):
        """This command's first plan of the environment the run's removal is of: the
        first plan itself, or (stage 6.3c) its plan of an environment taken out after
        dev (out_plan; None when it no longer finds it)."""
        if self.out_removal():
            return self.out_plan(self.removal["environment"]["name"])
        return self.first

    def database_free(self, p):
        """The database of the removal may go: of an environment taken out after dev,
        environment_unused; of any other, database_unused (stage 6.1c-1's rule)."""
        if self.out_removal():
            return self.environment_unused(p, self.removal["environment"]["name"])
        return self.database_unused(p)

    def environment_removal_of(self, p, removing):
        """The carry's `removal` of an environment taken out, from the first plan (its
        `removal.environment`), or None when that plan does not remove it by the rules
        kept here: confirmRemove names `env:dev`, the plan's `removes` lists it, and the
        plan is of an environment taken out, merged (environment_merged).

        - the hosts: those the plan removes and read `removable` (its `notDeclared`);
        - the pieces: each account's `roles` and `user`, and nothing else of a
          component (its service, its account and its images go with the GCP project);
        - the database: by stage 6.1c-1's rule (removal_of);
        - the CI secrets the plan read in the repository;
        - the GCP project: the plan's word of it, and its id. The run deletes it only
          when that word is `removable`, and it is taken as `kept` when this module
          takes less than the plan found: a host not removable, a piece or a database
          the plan names and the rules here refuse, or no id."""
        # Stage 6.3c: of the environment the run works in (dev's taken out, or one after
        # it: go_to entered it), under its own name.
        name = self.env
        if name not in PP.DECLARED_ENVIRONMENTS:
            return None
        own = PP.environment_name(name)
        o = p.outputs.get("removal")
        o = o if isinstance(o, dict) else {}
        e = o.get("environment")
        if not isinstance(e, dict) or e.get("name") != name \
                or own not in removing \
                or own not in (self.remove_arg or []) \
                or not self.environment_merged(p, name):
            return None
        d = self.decl()
        classes = dict((x.get("host"), x.get("removal")) for x in
                       p.outputs.get("notDeclared") or [] if isinstance(x, dict))
        named = e.get("hosts") if isinstance(e.get("hosts"), list) else []
        hosts = sorted(set(h for h in named if isinstance(h, str) and HOST_RE.fullmatch(h)
                           and classes.get(h) == PP.REMOVABLE))
        given = e.get("pieces") if isinstance(e.get("pieces"), dict) else {}
        pieces = {}
        for c in sorted(c for c in given if isinstance(c, str)):
            v = given[c]
            if COMPONENT_RE.fullmatch(c) and isinstance(v, list) and v \
                    and _ordered(v, ("roles", "user")):
                pieces[c] = list(v)
        listed = e.get("secrets") if isinstance(e.get("secrets"), list) else []
        secrets = [n for n in common.ci_secret_names(name) if n in listed]
        project = e.get("project") if e.get("project") in PROJECT_PLANNED else "kept"
        found = p.outputs.get("environment")
        found = found if isinstance(found, dict) else {}
        pid = found.get("projectId")
        if found.get("name") != name or not isinstance(pid, str) \
                or not PROJECT_ID_RE.fullmatch(pid) \
                or common.environment_of(pid, d.name) != name:
            pid = None
        proposed = o.get("database")
        db = proposed
        unused = self.database_unused(p) if name == PP.TAKEN_OUT \
            else self.environment_unused(p, name)
        if not (isinstance(db, str) and db in removing and db in self.remove_arg
                and db == d.database(name) and unused):
            db = None
        if pid is None:
            # Nothing in a GCP project is asked for without its id.
            hosts, pieces = [], {}
            project = "absent" if project == "absent" else "kept"
        if project == "removable" and (
                len(hosts) != len(named) or set(pieces) != set(given)
                or any(c != PP.REMOVABLE for c in classes.values())
                or (proposed is not None and db is None)):
            project = "kept"
        if proposed is not None and db is None:
            # The plan proposed the database and this run does not take it: it is left,
            # so no role and no user goes either. The roles are the evidence the next
            # plan reads, and a user is never removed before its database.
            pieces = {}
        return new_removal(pieces, db, o.get("start") is True,
                           new_environment(name, pid, hosts, secrets, project))

    def environment_removal_step(self, p, removing):
        """The removal of an environment taken out, under confirmRemove=env:dev[,<db>],
        in the design's order, each piece from the first plan of the first command that
        reached it (the carry's `removal`; a later command of the run, and a plan made
        after an update of the folder, never add to it): the addresses (the DNS records,
        then the mappings, five hosts a call); the start of a stopped instance when a
        user or the database is to go; the database, its copy read back first; the
        database users; each account's two roles on the shared project, last of these
        (ENVIRONMENT_ORDER: they are the evidence that the environment used the
        database, so a run cut or halted before them leaves them for the next plan);
        the repository's four CI secrets; then, only by the gate (project_holds), the
        GCP project itself, which takes with it the services, the accounts, the images
        and the CI identity. Whatever is left outside the project holds it: it stays,
        and the answer says what holds it."""
        R = self.removal
        if R is None:
            if p is None:
                return
            R = self.environment_removal_of(p, removing)
            if R is None:
                return
            self.carry["removal"] = R
        E = R["environment"]
        name = E["name"]
        name_item = "removal: %s" % PP.environment_name(name)
        pid = E["projectId"]
        found = p.outputs.get("environment") if p is not None else None
        found = found if isinstance(found, dict) else {}
        # Stage 6.3c: an environment taken out after dev whose GCP project this run
        # deleted is no longer found by a later command's plan: nothing of it is left
        # to remove, and its removal ends as it is.
        ended = p is None and E["projectGone"] is not None \
            and name != PP.TAKEN_OUT and not_declared(self.decl(), name)
        if not (self.environment_merged(p, name) or ended) or (
                pid is not None and E["projectGone"] is None
                and found.get("projectId") != pid):
            # This command's first plan no longer reads the environment this run began
            # to remove (the declaration, or the GCP project the labels find).
            self.removal_stop([project_changed(name)], [item(name_item, environment_how(name))])
        self.project_id = pid
        sentences, items = [], []
        failed = False
        shared = None
        if E["hosts"] or R["pieces"] or R["database"] or E["project"] == "removable":
            shared, secret, domain = self.removal_shared()
        # 1. the addresses
        if "hosts" not in E["done"] and shared is not None:
            self.hosts_gone = set(E["hostsGone"])
            stop = False
            left = [h for h in E["hosts"] if h not in E["hostsGone"]]
            for batch in PP.removal_batches(left):
                failed, stop = self.removal_batch(batch, E["hosts"], shared, secret, domain,
                                                  sentences, items, failed)
                for h in batch:
                    if h in self.hosts_gone and h not in E["hostsGone"]:
                        E["hostsGone"].append(h)
                if stop:
                    break
            if stop:
                # Nothing after the addresses was removed (their sentence says so).
                items.append(item(name_item, environment_how(name)))
                self.removal_stop(sentences, items, failed)
            E["done"].append("hosts")
        # 2 to 5. the start, the database, the users, the roles (stage 6.1c-1's phases
        # in the environment's order; no service, account or image is a piece here)
        if shared is not None:
            failed = self.removal_phases(shared, sentences, items) or failed
        # 6. the CI secrets
        if not self.halted and "secrets" not in E["done"]:
            failed = self.phase_secrets(sentences) or failed
            E["done"].append("secrets")
        # 7. the GCP project, by the gate
        said = False
        if not self.halted and "project" not in E["done"]:
            before = len(sentences)
            failed = self.phase_project(shared, sentences) or failed
            said = len(sentences) > before
            E["done"].append("project")
        self.say_components_removed()
        for h in E["hosts"]:
            x = item("removal: %s" % h, REMOVAL_HOW % h)
            if h not in E["hostsGone"] and x not in items:
                items.append(x)
        if any(h not in E["hostsGone"] for h in E["hosts"]):
            sentences.append(REMOVALS_NOT_ALL)
        if not E["secretsGone"]:
            items.append(item("removal: ci secrets", SECRETS_REMOVE_HOW))
        if pid is not None and E["project"] != "absent" and E["projectGone"] is None:
            # The project stays: what holds it.
            holds = self.project_holds()
            if E["project"] == "blocked":
                sentences.append(PROJECT_STAYS_BLOCKED % pid)
            elif E["project"] != "removable":
                sentences.append(PROJECT_STAYS_KEPT % pid)
            elif holds:
                sentences.append(PROJECT_STAYS % (pid, _join(holds)))
            elif not said:
                sentences.append(PROJECT_NOT_REMOVED % pid)
            items.append(item(name_item, PROJECT_HOW % pid))
        if items:
            self.removal_stop(sentences, items, failed)

    def environment_named(self):
        """The run's removal is an environment's, and confirmRemove names it."""
        R = self.removal
        return R is not None and R["environment"] is not None \
            and PP.environment_name(R["environment"]["name"]) in (self.remove_arg or [])

    def phase_secrets(self, sentences):
        """github_variables-remove: mode=apply when the first plan read one of the four
        CI secrets in the repository (the skill reads them again and removes only those
        four names); mode=plan, a read, when it read none, so that the gate knows the
        four are absent in this run. `secretsGone` only when the answer names the four,
        each `removed` or `absent`. True when it failed."""
        E = self.removal["environment"]
        d = self.decl()
        removing = bool(E["secrets"])
        if removing and not self.environment_named():
            raise AssertionError("secrets that are not to remove would be removed")
        # Stage 6.3c: the four of the environment removed, and only those: dev's call is
        # today's, with no `environment`.
        a = {"owner": d.owner, "name": d.repo_name}
        if E["name"] != PP.TAKEN_OUT:
            a["environment"] = E["name"]
        a["mode"] = "apply" if removing else "plan"
        r = self.call(GH, "github_variables-remove", a, read_only=not removing,
                      what="the removal of the CI secrets")
        o = _out(r)
        st = _status(r)
        names = common.ci_secret_names(E["name"])
        took = [n for n in names
                if removing and isinstance(o.get("removed"), list) and n in o["removed"]]
        if took or (removing and st in ("removed", "failed")):
            self.mark_changed()  # a delete ran, or may have
        if took:
            E["secretsRemoved"] = [n for n in names if n in took or n in E["secretsRemoved"]]
            self.add_line("github_variables-remove: removed")
        states = o.get("secrets")
        E["secretsGone"] = (st in ("removed", "unchanged") and isinstance(states, dict)
                            and sorted(states) == sorted(names)
                            and all(states[n] in SECRET_GONE for n in names))
        if not E["secretsGone"]:
            if removing or st == "failed":
                # The skill's own sentences of what failed: they hold no word of
                # GitHub's answer (what was removed is said from the carry).
                sentences.extend(l for l in _answer(r)[:6] if l not in sentences
                                 and not l.startswith("These secrets "))
            sentences.append(SECRETS_LEFT)
        return st == "failed"

    def project_holds(self):
        """The gate of the GCP project's delete: what of the environment outside its
        GCP project is left, or may be, in this run (and in its earlier commands, by the
        carry), as the answer names it. [] only when every address of the removal ended
        removed or absent, every account's roles and user ended removed or absent, the
        database ended removed or absent or was never proposed, the roles' phase ran
        after the database's and the users' when the plan proposed one of those
        (roles_went_last), and the four CI secrets ended removed or absent. Anything
        kept, blocked, failed or not read holds the project: gcp_environment-remove
        mode=apply is not invoked."""
        R = self.removal
        E = R["environment"]
        parts = []
        left = [h for h in E["hosts"] if h not in E["hostsGone"]]
        if left:
            parts.append(PP.addresses_text(left))
        elif E["hosts"] and "hosts" not in E["done"]:
            parts.append("its addresses")
        access = [c for c, v in R["pieces"].items()
                  if c in R["held"] or c in R["kept"]
                  or ("roles" in v and "roles" not in R["done"])
                  or ("user" in v and (c not in R["usersGone"] or "users" not in R["done"]))]
        last = self.roles_went_last()
        if not last:
            # The roles' phase did not run after the database's and the users': never
            # a delete with the evidence gone before what it points at.
            access = list(R["pieces"])
        if access:
            parts.append("the database access of %s" % _join(access))
        if R["database"] is not None and (R["databaseGone"] not in DATABASE_GONE
                                          or "database" not in R["done"] or not last):
            parts.append("the database %s" % R["database"])
        if not E["secretsGone"] or "secrets" not in E["done"]:
            parts.append("the CI secrets of the repository")
        return parts

    def roles_went_last(self):
        """The gate's check of the order: when the first plan proposed the database or
        a database user, the roles' phase ran, and ran after the database's and the
        users' (the carry's `done` is in the order the phases ran)."""
        R = self.removal
        if R["database"] is None and not any("user" in v for v in R["pieces"].values()):
            return True
        done = R["done"]
        return all(x in done for x in ("database", "users", "roles")) \
            and done.index("roles") > max(done.index("database"), done.index("users"))

    def environment_services(self):
        """The APIs the tooling enables in an environment's GCP project, as the plan
        gives them to the project's check: its list, and the Cloud SQL Admin API."""
        services = list(self.source.reads.values["services"])
        if "sqladmin.googleapis.com" not in services:
            services.append("sqladmin.googleapis.com")
        return services

    def phase_project(self, shared, sentences):
        """gcp_environment-remove mode=apply, the run's last removal, only when the
        first plan read the GCP project `removable` and the gate holds nothing
        (project_holds). The skill checks the project again, whole, and refuses by
        itself while an account of it holds a role on the shared project. True when it
        failed."""
        E = self.removal["environment"]
        pid = E["projectId"]
        if pid is None or shared is None or E["project"] != "removable" \
                or self.project_holds():
            return False
        self.only_project(pid, shared)
        d = self.decl()
        r = self.call(CLOUD, "gcp_environment-remove",
                      {"projectId": pid, "project": d.name, "environment": E["name"],
                       "region": d.region, "services": ",".join(self.environment_services()),
                       "sharedProjectId": shared, "mode": "apply"},
                      what="the removal of the GCP project")
        o = _out(r)
        st = _status(r)
        if st in ("removed", "failed"):
            self.mark_changed(cloud=True)  # the delete ran, or may have
        if st == "removed" and o.get("projectId") == pid and o.get("state") == "removed":
            E["projectGone"] = "removed"
            self.add_line("gcp_environment-remove: removed")
            return False
        if st == "unchanged" and o.get("projectId") == pid and o.get("state") == "absent":
            # Already being deleted, or gone: the skill's sentence, and nothing removed
            # by this run.
            E["projectGone"] = "absent"
            for l in _answer(r)[:1]:
                if l not in self.sentences:
                    self.sentences.append(l)
            return False
        # Blocked, kept or failed: the skill's own sentences say what holds it.
        sentences.extend(l for l in (_answer(r)[:10] or [PROJECT_NOT_REMOVED % pid])
                         if l not in sentences)
        return st == "failed"

    def only_project(self, pid, shared):
        """Right before gcp_environment-remove is invoked in mode=apply: confirmRemove
        names the environment; the project is the one the run's removal took from its
        first plan, read `removable` there, the environment's by the tooling's rule of
        names and never the shared project; this command's first plan is still of the
        environment taken out, merged; and the gate holds nothing. Anything else is a
        bug of this module, and nothing is invoked then."""
        R = self.removal
        E = (R or {}).get("environment")
        if not (E is not None and self.environment_named() and not self.halted
                and E["project"] == "removable" and E["projectId"] == pid
                and E["projectGone"] is None and shared and pid != shared
                and common.environment_of(pid, self.decl().name) == E["name"]
                and self.environment_merged(self.removal_first_plan(), E["name"])
                and not self.project_holds()):
            raise AssertionError("a GCP project that is not to remove would be removed: %s"
                                 % pid)

    def removal_of(self, p, removing):
        """The carry's `removal` (new_removal) from the first plan: each component's
        pieces (the plan's `removal`), the database and the start, only for what the
        plan's `removes` lists and confirmRemove names, and only by the plan's rules,
        kept here (a piece that breaks them is not removed):

        - a component no longer declared (removable_components): any of its pieces;
          without the plan's `removal` (a plan of stage 6.1b), its service and its
          account;
        - a component this folder declares without `"database": true`, and the
          repository's copy too (its database access goes): its roles and its user
          only;
        - the database: `<project>_dev`, when neither declaration has a component with
          `"database": true` (a copy that was not read holds it)."""
        d = self.decl()
        o = p.outputs.get("removal")
        o = o if isinstance(o, dict) else None
        given = (o or {}).get("pieces")
        given = given if isinstance(given, dict) else {}
        out = {}
        for c in self.removable_components(p, removing):
            if o is None:
                out[c] = ["service", "account"]
            else:
                v = given.get(c)
                if isinstance(v, list) and v and _ordered(v, PIECES):
                    out[c] = list(v)
        for c in self.access_components(p, removing):
            v = given.get(c)
            if isinstance(v, list) and v and _ordered(v, ("roles", "user")):
                out[c] = list(v)
        db = (o or {}).get("database")
        if not (isinstance(db, str) and db in removing and db in self.remove_arg
                and db == d.database(self.env) and self.database_unused(p)):
            db = None
        start = (o or {}).get("start") is True
        pieces = dict((c, out[c]) for c in removal_order(out))
        return new_removal(pieces, db, start)

    def removable_components(self, p, removing):
        """The components of the first plan's `removes` that confirmRemove names, each a
        component's name, never one this folder's declaration or the repository's copy
        still declares (the plan's rule, kept here: a copy that was not read holds
        every component)."""
        d = self.decl()
        copy = PP.repository_names(p.reads) if hasattr(p.reads, "repository_components") \
            else None
        if copy is None:
            return []
        return [n for n in removing if "." not in n and n in self.remove_arg
                and COMPONENT_RE.fullmatch(n) and n not in d.names and n not in copy]

    def access_components(self, p, removing):
        """The components of the first plan's `removes` that confirmRemove names and that
        both declarations declare without `"database": true` (stage 6.1c-1): only their
        database access goes. A copy that was not read holds every one."""
        d = self.decl()
        copy = getattr(p.reads, "repository_components", None)
        if copy is None:
            return []
        copied = dict((c.get("name"), c) for c in copy if isinstance(c, dict))
        own = dict((c["name"], c) for c in d.components)
        return [n for n in removing if n in self.remove_arg and COMPONENT_RE.fullmatch(n)
                and n in own and own[n].get("database") is not True
                and n in copied and not copied[n].get("database")]

    def database_unused(self, p):
        """No component of this folder's declaration nor of the repository's copy
        declares `"database": true` (a copy that was not read holds the database)."""
        copy = getattr(p.reads, "repository_components", None)
        if copy is None or self.decl().database_components:
            return False
        return not any(isinstance(c, dict) and c.get("database") for c in copy)

    def held_by_hosts(self, p, pieces):
        """The components no longer declared one of whose addresses did not end removed
        or absent in this command (or whose addresses are not known)."""
        d = self.decl()
        out = []
        for c in pieces:
            if c in d.names:
                continue
            hosts = self.component_hosts(p, c)
            if hosts is None or not all(h in (self.hosts_gone or set()) for h in hosts):
                out.append(c)
        return out

    def component_hosts(self, p, component):
        """The hosts of the component's service that the first plan found (step 13c), or
        None when they are not known."""
        if getattr(p.reads, "listed", None) is None:
            return None
        return PP.component_hosts(p.reads, component)

    def removal_item(self, c):
        """The item of a component, or of a declared component's database access, that
        was not all removed."""
        R = self.removal
        if c in self.decl().names or (R is not None and R["environment"] is not None):
            return item("removal: %s" % c, ACCESS_HOW % c)
        return item("removal: %s" % c, COMPONENT_HOW % c)

    # -- the phases of a removal (stage 6.1c-1) ----------------------------------

    def removal_phases(self, shared, sentences, items):
        """The phases of the carry's `removal`, in the design's order, each once a run (a
        later command goes on from the first phase not done): a phase that fails for a
        component holds that component's later phases (`held`); the database that is
        not removed holds every phase after it. Adds to `sentences` and `items` what was
        not removed; True when something failed."""
        R = self.removal
        failed = False
        self.removal_sentences = sentences
        self.removal_specials = {}
        self.removal_first = []
        self.halted = False
        for phase in phases_of(R):
            if phase in R["done"]:
                continue
            failed = getattr(self, "phase_" + phase)(shared) or failed
            if phase not in R["done"]:
                R["done"].append(phase)
            self.say_components_removed()
            if self.halted:
                break
        for x in self.removal_first:
            if x not in items:
                items.append(x)
        for c in R["pieces"]:
            if c in R["held"] or c in R["kept"]:
                x = self.removal_specials.get(c) or self.removal_item(c)
                if x not in items:
                    items.append(x)
        if R["database"] and R["databaseGone"] is None:
            items.append(item("removal: %s" % R["database"],
                              DATABASE_REMOVE_HOW % R["database"]))
        return failed

    removal_sentences = None
    removal_specials = None
    removal_first = None
    halted = False

    def halt(self, said, one=None):
        """Nothing after this phase is removed in this run: every component is held,
        every later phase counts as done, and the sentences say why."""
        R = self.removal
        for c in R["pieces"]:
            if c not in R["held"]:
                R["held"].append(c)
        for phase in phases_of(R):
            if phase not in R["done"]:
                R["done"].append(phase)
        for sentence in said:
            if sentence not in self.removal_sentences:
                self.removal_sentences.append(sentence)
        if one is not None:
            self.removal_first.append(one)
        self.halted = True

    def pieces_of(self, piece):
        """The components of the carry's `removal` with `piece`, in its order, that no
        failed phase holds."""
        R = self.removal
        return [c for c, v in R["pieces"].items() if piece in v and c not in R["held"]]

    def hold(self, c, r=None):
        """A phase did not end well for `c`: its later phases are held; the sentences of
        the skill's answer that name it are said."""
        R = self.removal
        if c not in R["held"]:
            R["held"].append(c)
        if r is not None:
            for l in component_lines(r, self.decl().name, c):
                if l not in self.removal_sentences:
                    self.removal_sentences.append(l)

    def entries_of(self, r, batch, key="state"):
        """{component: its entry} of a skill's answer, for the components of `batch`."""
        out = {}
        for x in _out(r).get("components") or []:
            if isinstance(x, dict) and x.get("component") in batch:
                out.setdefault(x["component"], x)
        return out

    def gone_piece(self, c, piece):
        R = self.removal
        v = R["gone"].setdefault(c, [])
        if piece not in v:
            v.append(piece)
            v.sort(key=GONE_PIECES.index)

    def removal_names(self):
        """What the carry's `removal` may remove: its components and its database."""
        R = self.removal
        return list(R["pieces"]) + ([R["database"]] if R["database"] else [])

    def instance(self):
        return self.source.reads.values["instance"]

    def access_base(self, shared):
        d = self.decl()
        return {"sharedProjectId": shared, "instance": self.instance(), "project": d.name,
                "projectId": self.current_project_id(), "environment": self.env}

    def phase_service(self, shared):
        """6.1b's gcp_deploy-remove for the components with `service`: with the shared
        project for a component with nothing of the database to remove (its service,
        then its account, as in stage 6.1b), without it for one whose roles or user go
        (its account then always stays, `kept-database`, until its user is gone)."""
        R = self.removal
        d = self.decl()
        failed = False
        comps = self.pieces_of("service")
        plain = [c for c in comps if not set(R["pieces"][c]) & {"roles", "user"}]
        database = [c for c in comps if c not in plain]
        for group, with_shared in ((plain, True), (database, False)):
            for batch in PP.removal_batches(group):
                self.only_removable_components(self.removal_names(), batch)
                a = {"projectId": self.current_project_id(), "project": d.name,
                     "region": d.region, "components": ",".join(batch),
                     "ciAccount": self.ci_account()}
                if with_shared:
                    a["sharedProjectId"] = shared
                a["mode"] = "apply"
                r = self.call(CLOUD, "gcp_deploy-remove", a,
                              what="the removal of the components")
                failed = self.deploy_removed(r, batch, a) or failed
        return failed

    def deploy_removed(self, r, batch, a):
        """What gcp_deploy-remove mode=apply answered for `batch`: noted in the carry,
        or the component held. True when it failed."""
        d = self.decl()
        failed = False
        entries = self.entries_of(r, batch)
        took = False
        for c in batch:
            x = entries.get(c)
            service = x.get("service") if x else None
            account = x.get("account") if x else None
            if service in ("removed", "failed") or account in ("removed", "failed"):
                self.mark_changed(cloud=True)  # a delete ran, or may have
            took = took or "removed" in (service, account)
            if x is not None and x.get("state") in ("removed", "unchanged") \
                    and service in COMPONENT_SERVICE_WORDS \
                    and account in COMPONENT_ACCOUNT_WORDS:
                self.note_component(c, service, account)
                continue
            self.hold(c, r)
            if service in GONE and account == "failed":
                pid = a["projectId"]
                self.removal_specials[c] = item("removal: %s" % c, COMPONENT_ACCOUNT_HOW % (
                    "%s-%s" % (d.name, c), pid, pid))
            failed = failed or x is None or x.get("state") == "failed"
        if took:
            self.add_line("gcp_deploy-remove: removed")
        return failed

    def access_allowed(self, comps):
        """The components of `comps` whose database access both declarations, read again
        in this command, still let go (only_access's rule on them); every other one is
        held, with its sentence, and never given to the guard."""
        out = []
        for c in comps:
            if self.access_declared_ok(c):
                out.append(c)
                continue
            self.hold(c)
            sentence = ACCESS_COPY_HELD % c
            if sentence not in self.removal_sentences:
                self.removal_sentences.append(sentence)
        return out

    def access_declared_ok(self, c):
        """No declaration declares `c` with `"database": true`, and a component this
        folder declares is in the repository's copy, read (a copy not read holds it).
        Stage 6.3c, of an environment taken out after dev: neither declaration declares
        that environment (environment_unused), whatever the components say of dev's."""
        if self.out_removal():
            return self.environment_unused(self.first, self.removal["environment"]["name"])
        own = dict((x["name"], x) for x in self.decl().components)
        copy = getattr(self.first.reads, "repository_components", None) \
            if self.first is not None else None
        copied = dict((x.get("name"), x) for x in copy or [] if isinstance(x, dict))
        if (own.get(c) or {}).get("database") is True or (copied.get(c) or {}).get("database"):
            return False
        return not (c in own and (copy is None or c not in copied))

    def phase_roles(self, shared):
        """gcp-cloud-sql_access-remove part=roles mode=apply, five components a call.
        Of an environment taken out (stage 6.1c-2) this phase is the last of the
        database's: only once the database ended removed or absent, or was never
        proposed, and only for a component whose user, when it is to go, this run read
        absent or removed (roles_last). The roles of any other stay, with what they
        point at."""
        failed = False
        comps = self.pieces_of("roles")
        if self.removal["environment"] is not None:
            comps = self.roles_last(comps)
        for batch in PP.removal_batches(self.access_allowed(comps)):
            self.only_access(batch, "roles")
            r = self.call(DB, "gcp-cloud-sql_access-remove",
                          dict(self.access_base(shared), components=",".join(batch),
                               part="roles", mode="apply"),
                          what="the removal of the database roles")
            failed = self.access_removed(r, batch, "roles") or failed
        return failed

    def roles_last(self, comps):
        """Those of `comps` whose roles the removal of an environment may remove now:
        the database and the users' phases ran, the database is not left, and the
        component's user, when the plan named it, ended removed or absent. Every other
        component is held: its roles are the evidence the next plan reads."""
        R = self.removal
        done = R["done"]
        ended = "database" in done and "users" in done and "roles" not in done \
            and (R["database"] is None or R["databaseGone"] in DATABASE_GONE)
        out = []
        for c in comps:
            if ended and c not in R["kept"] and (
                    "user" not in R["pieces"][c] or c in R["usersGone"]):
                out.append(c)
            else:
                self.hold(c)
        return out

    def access_removed(self, r, batch, piece):
        """What gcp-cloud-sql_access-remove mode=apply answered for `batch`: the pieces
        gone, the users read gone (`usersGone`), the users kept, or the component held.
        True when it failed."""
        R = self.removal
        entries = self.entries_of(r, batch)
        if _status(r) in ("removed", "failed"):
            self.mark_changed(cloud=True)  # a removal ran, or may have
        took = False
        for c in batch:
            st = (entries.get(c) or {}).get("state")
            if st == "removed":
                took = True
                self.gone_piece(c, piece)
            if piece == "user" and st in ("removed", "absent"):
                if c not in R["usersGone"]:
                    R["usersGone"].append(c)
            if st in ("removed", "absent"):
                continue
            if piece == "user" and st == "kept":
                # Its user stays (Google refused its delete): its account stays with it,
                # and its images still go.
                if c not in R["kept"]:
                    R["kept"].append(c)
                for l in component_lines(r, self.decl().name, c):
                    if l not in self.removal_sentences:
                        self.removal_sentences.append(l)
                continue
            self.hold(c, r)
        if took:
            self.add_line("gcp-cloud-sql_access-remove: removed")
        return _status(r) == "failed"

    def phase_start(self, shared):
        """The start of the stopped instance, only when the first plan said a removal
        needs it (its `start`, on evidence read while the instance is stopped) and a
        removal that needs it is still to run: the database, or a user. As a creation's
        start (sub-step 12a): the night stop read right before it, never a second
        start, the wait for the instance, every sentence around it; confirmRemove,
        which names that removal, stands for confirm=yes for this start only."""
        R = self.removal
        users = self.pieces_of("user")
        if not R["start"] or not (R["database"] or users):
            return False
        named = [n for n in ([R["database"]] if R["database"] else []) + users
                 if n in (self.remove_arg or [])]
        if self.environment_named():
            named += users  # an environment's accounts go under its own name
        if not named:
            return False
        if not (self.carry["startAsked"] or self.carry["startedInstance"]):
            if not self.removal_night_stop(shared):
                return False
            if not self.removal_start(shared):
                return True
        return self.removal_wait(shared, users)

    def removal_night_stop(self, shared):
        """The night stop, read right before the start: True when it is set up."""
        a = {"projectId": shared, "instance": self.instance()}
        a.update(self.switch_arguments())
        a["mode"] = "plan"
        r = self.call(DB, "gcp-cloud-sql_instance-switch-setup", a, read_only=True,
                      what="the night stop")
        if _out(r).get("ready") is True:
            return True
        self.halt([NIGHT_STOP_NOT_CONFIRMED, NEEDS_INSTANCE],
                  item("instance", REMOVAL_NIGHT_STOP_HOW))
        return False

    def removal_start(self, shared):
        """The start, as sub-step 12a's (database_a): True when the run may wait."""
        self.check_step("the start of the shared instance")
        self.carry["startAsked"] = True
        self.register_abort()
        r = self.call(DB, "gcp-cloud-sql_instance-start",
                      {"projectId": shared, "instance": self.instance()},
                      what="the start of the shared instance", step=False,
                      on_cut=self.start_cut)
        st = _status(r)
        self.carry["startAsked"] = st == "updated"
        if st == "updated":
            self.carry["startedInstance"] = True
            self.mark_changed(cloud=True)
            self.note("gcp-cloud-sql_instance-start", r)
            self.register_abort()
            return True
        self.register_abort()
        if st == "unchanged":
            return True
        if _out(r).get("state") == "unknown":
            sentence = START_STATE_UNKNOWN
        else:
            known = [l for l in _answer(r) if l in START_FAILURES]
            sentence = known[0] if known else START_FAILURES[0]
            if _out(r).get("state") is None and sentence == START_FAILURES[2]:
                self.start_unknown = True
        self.halt([sentence, NEEDS_INSTANCE], item("instance", REMOVAL_START_FAILED_HOW))
        return False

    def removal_wait(self, shared, users):
        """The wait for the shared instance, thirty tries for the whole run, as sub-step
        12a's: the read the removal makes next (gcp-cloud-sql_database-remove mode=plan,
        or part=users mode=plan), until it reads the instance running."""
        R = self.removal
        if R["database"]:
            skill, a = "gcp-cloud-sql_database-remove", {
                "sharedProjectId": shared, "instance": self.instance(),
                "project": self.decl().name, "environment": self.env, "mode": "plan"}
        else:
            skill, a = "gcp-cloud-sql_access-remove", dict(
                self.access_base(shared), components=",".join(users[:PP.REMOVAL_BATCH]),
                part="users", mode="plan")
        while True:
            tries = self.carry["instanceTries"] + 1
            r = self.call(DB, skill, a, read_only=True,
                          what="the wait for the shared instance", step=tries == 1)
            self.carry["instanceTries"] = tries
            st = _out(r).get("instanceState") if _status(r) != "failed" else None
            if self.start_unknown_now():
                if st in ("starting", "running"):
                    self.start_took()
                elif st == "stopped":
                    # The start asked for in an earlier command did not take effect:
                    # never a second start.
                    self.carry["startAsked"] = False
                    self.register_abort()
                    self.halt([START_FAILURES[0], NEEDS_INSTANCE],
                              item("instance", REMOVAL_START_FAILED_HOW))
                    return True
            if st == "running":
                return False
            if st == "starting" and not self.carry["startedInstance"] \
                    and not self.carry["startAsked"]:
                self.carry["alreadyStarting"] = True
            if tries >= INSTANCE_TRIES:
                self.halt([INSTANCE_LIMIT_STARTED if self.carry["startedInstance"]
                           else INSTANCE_LIMIT, NEEDS_INSTANCE],
                          item("instance", REMOVAL_WAIT_HOW))
                return False
            if not self.ctx.wait(counted=False):
                raise Continue(INSTANCE_CONTINUE % (tries, INSTANCE_TRIES),
                               self.removal_wait_limit)

    def removal_wait_limit(self):
        """The eighth command reached the clock's limit during the wait: the run ends,
        with what it removed and what is left."""
        self.say_components_removed()
        self.end("pending", [item("instance", REMOVAL_WAIT_HOW)],
                 sentences=[INSTANCE_WAIT_NOT_RUN, NEEDS_INSTANCE])

    def phase_database(self, shared):
        """gcp-cloud-sql_database-remove mode=apply: the copy, read back, then the
        database. A database that is not removed (nor read absent) holds every phase
        after it: the run says why and stops."""
        R = self.removal
        db = R["database"]
        if db is None:
            return False
        if self.first is None or not self.database_free(self.first):
            # Both declarations read again in this command: the repository's copy not
            # read, or a component with the database in either, keeps the database.
            self.halt([DATABASE_COPY_HELD % db] + ([DATABASE_STOPS] if R["pieces"] else []))
            return False
        self.only_database(db)
        r = self.call(DB, "gcp-cloud-sql_database-remove",
                      {"sharedProjectId": shared, "instance": self.instance(),
                       "project": self.decl().name, "environment": self.env, "mode": "apply"},
                      what="the removal of the database")
        o = _out(r)
        st = _status(r)
        if st == "removed" or (st == "failed" and o.get("copy")):
            # The delete ran, or may have (a copy that failed or was not read back is
            # never followed by it).
            self.mark_changed(cloud=True)
        copy, until = o.get("copy"), o.get("keptUntil")
        if isinstance(copy, str) and isinstance(until, str) and COPY_RE.fullmatch(copy) \
                and COPY_RE.fullmatch(copy).group(1) == db and DATE_RE.fullmatch(until):
            kept = [copy, until]
        else:
            kept = None
        if st == "removed" and o.get("database") == db and o.get("state") in GONE:
            R["databaseGone"] = "removed" if o.get("state") == "removed" else "gone"
            R["copy"] = kept
            self.add_line("gcp-cloud-sql_database-remove: removed")
            return False
        if st == "unchanged" and o.get("database") == db and o.get("state") == "absent":
            R["databaseGone"] = "absent"
            return False
        # Nothing after the database: its sentences, then the item of each piece left.
        self.halt(list(_answer(r) or [first_sentence(r) or COMPONENTS_NOT_READ])
                  + ([DATABASE_STOPS] if R["pieces"] else []))
        return st != "blocked"

    def phase_users(self, shared):
        """gcp-cloud-sql_access-remove part=users: mode=apply for the components with
        `user`; mode=plan for those whose account goes and whose user the plan read
        absent, so that `usersGone` names only users this run read absent or removed."""
        R = self.removal
        failed = False
        users = self.access_allowed(self.pieces_of("user"))
        for batch in PP.removal_batches(users):
            self.only_access(batch, "user")
            r = self.call(DB, "gcp-cloud-sql_access-remove",
                          dict(self.access_base(shared), components=",".join(batch),
                               part="users", mode="apply"),
                          what="the removal of the database users")
            failed = self.access_removed(r, batch, "user") or failed
        read = [c for c in self.pieces_of("account")
                if c not in users and not self.account_gone(c)]
        for batch in PP.removal_batches(read):
            r = self.call(DB, "gcp-cloud-sql_access-remove",
                          dict(self.access_base(shared), components=",".join(batch),
                               part="users", mode="plan"), read_only=True,
                          what="the read of the database users")
            entries = self.entries_of(r, batch)
            for c in batch:
                if (entries.get(c) or {}).get("state") == "absent" \
                        and _status(r) != "failed":
                    if c not in R["usersGone"]:
                        R["usersGone"].append(c)
                else:
                    self.hold(c, r)
        return failed

    def account_gone(self, c):
        for x in self.carry["componentsRemoved"]:
            if x["component"] == c:
                return x["account"] in GONE
        return False

    def phase_accounts(self, shared):
        """gcp_deploy-remove mode=apply with the shared project and `usersGone`: exactly
        the components whose user this run read absent or removed, and whose account
        is still to go (after its service, its roles and its user)."""
        R = self.removal
        d = self.decl()
        failed = False
        comps = [c for c in self.pieces_of("account") if c in R["usersGone"]
                 and c not in R["kept"] and not self.account_gone(c)]
        for batch in PP.removal_batches(comps):
            self.only_removable_components(self.removal_names(), batch)
            a = {"projectId": self.current_project_id(), "project": d.name,
                 "region": d.region, "components": ",".join(batch),
                 "ciAccount": self.ci_account(), "sharedProjectId": shared,
                 "usersGone": ",".join(batch), "mode": "apply"}
            r = self.call(CLOUD, "gcp_deploy-remove", a,
                          what="the removal of the accounts")
            failed = self.deploy_removed(r, batch, a) or failed
            for c in batch:
                if c not in R["held"] and not self.account_gone(c):
                    # Its account stays although its user is gone: it needs attention.
                    self.hold(c, r)
        return failed

    def phase_images(self, shared):
        """gcp-artifact-registry_images-remove mode=apply, every image to remove in one
        call; never one of a component either declaration has."""
        R = self.removal
        d = self.decl()
        comps = self.pieces_of("images")
        if not comps:
            return False
        copy = PP.repository_names(self.first.reads) \
            if hasattr(self.first.reads, "repository_components") else None
        declared = sorted(set(d.names) | set(copy or []))
        self.only_removable_components(self.removal_names(), comps, limit=None)
        r = self.call(REGISTRY, "gcp-artifact-registry_images-remove",
                      {"projectId": self.current_project_id(), "project": d.name,
                       "region": d.region, "components": ",".join(comps),
                       "declared": ",".join(declared), "mode": "apply"},
                      what="the removal of the images")
        if _status(r) in ("removed", "failed"):
            self.mark_changed(cloud=True)
        entries = self.entries_of(r, comps)
        took = False
        for c in comps:
            st = (entries.get(c) or {}).get("state")
            if st == "removed":
                took = True
                self.gone_piece(c, "images")
            elif st != "absent":
                self.hold(c, r)
        if took:
            self.add_line("gcp-artifact-registry_images-remove: removed")
        return _status(r) == "failed"

    # -- the guards: right before a skill that removes is invoked -------------------

    def only_removable_components(self, removing, components, limit=PP.REMOVAL_BATCH):
        """Right before gcp_deploy-remove (or gcp-artifact-registry_images-remove) is
        invoked in mode=apply: every component it is given is one this command's first
        plan removes (or the run's removal took from it) and confirmRemove names, and no
        declaration still has it. Anything else is a bug of this module, and nothing is
        invoked then."""
        copy = None
        if self.first is not None and hasattr(self.first.reads, "repository_components"):
            copy = PP.repository_names(self.first.reads)
        refused = [c for c in components
                   if c not in removing or c not in (self.remove_arg or [])
                   or "." in c or "_" in c or c in self.decl().names
                   or (copy is not None and c in copy)]
        if not components or refused or (limit is not None and len(components) > limit):
            raise AssertionError("a component that is not to remove would be removed: %s"
                                 % ", ".join(refused))

    def only_access(self, components, piece):
        """Right before gcp-cloud-sql_access-remove is invoked in mode=apply: every
        component is one the run's removal took with `piece`, that confirmRemove names,
        and that no declaration declares with `"database": true`; a declared one only
        when both declarations declare it without it. Anything else is a bug of this
        module, and nothing is invoked then."""
        R = self.removal
        d = self.decl()
        own = dict((c["name"], c) for c in d.components)
        copy = getattr(self.first.reads, "repository_components", None) \
            if self.first is not None else None
        copied = dict((c.get("name"), c) for c in copy or [] if isinstance(c, dict))
        refused = []
        out = self.out_removal()
        for c in components:
            named = self.environment_named() if R["environment"] is not None \
                else c in (self.remove_arg or [])
            ok = c in R["pieces"] and piece in R["pieces"][c] and named
            if out:
                # Stage 6.3c: the accounts of an environment taken out after dev, in its
                # own GCP project; `"database": true` is dev's. Only while neither
                # declaration declares it, and only in it.
                if not self.environment_unused(self.first, R["environment"]["name"]) \
                        or self.env != R["environment"]["name"]:
                    ok = False
            elif (own.get(c) or {}).get("database") is True \
                    or (copied.get(c) or {}).get("database"):
                ok = False
            if not out and c in own and (copy is None or c not in copied):
                ok = False
            if not ok:
                refused.append(c)
        if not components or refused or len(components) > PP.REMOVAL_BATCH:
            raise AssertionError("an access that is not to remove would be removed: %s"
                                 % ", ".join(refused))

    def only_database(self, db):
        """Right before gcp-cloud-sql_database-remove is invoked in mode=apply: the
        database is this project's of dev, the run's removal took it, confirmRemove
        names it, and neither this folder's declaration nor the repository's copy, read
        by this command's first plan, has a component with the database (a copy not
        read holds it: database_unused). Anything else is a bug of this module, and
        nothing is invoked then."""
        d = self.decl()
        R = self.removal
        # Stage 6.3c: of an environment taken out after dev, the components' database is
        # dev's; its own is free when no declaration declares it (database_free).
        dev_uses = bool(d.database_components) and not self.out_removal()
        if db != d.database(self.env) or R["database"] != db or db not in (self.remove_arg or []) \
                or dev_uses or db == "postgres" or self.first is None \
                or not self.database_free(self.first) \
                or (R["environment"] is not None and R["environment"]["name"] != self.env):
            raise AssertionError("a database that is not to remove would be removed: %s"
                                 % db)

    def note_component(self, c, service, account):
        """What became of a component whose service is gone: kept in the carry, said in
        the answer of every later command of the run. A later call's words (the account,
        after its user) keep an earlier `removed`."""
        old = [x for x in self.carry["componentsRemoved"] if x["component"] == c]
        if old:
            if old[0]["service"] == "removed":
                service = "removed"
            if old[0]["account"] in GONE and account not in GONE:
                account = old[0]["account"]
        if service == "absent" and account in ("absent", None) and not old:
            return  # nothing of it was there: nothing to say
        entry = {"component": c, "service": service, "account": account}
        gone = [x for x in self.carry["componentsRemoved"] if x["component"] != c]
        self.carry["componentsRemoved"] = gone + [entry]
        self.say_components_removed()

    removal_said = ()

    def say_components_removed(self):
        """The sentences of what this run removed of each component, of each declared
        component's database access and of the database (with its copy and the lines
        that bring it back), from the carry: each time in place of the earlier ones (a
        later phase removes more of a component)."""
        if self.source is None:
            return
        d = self.decl()
        name = d.name
        R = self.carry["removal"] or {}
        gone = R.get("gone") or {}
        entries = dict((x["component"], x) for x in self.carry["componentsRemoved"])
        order = [x["component"] for x in self.carry["componentsRemoved"]]
        order += [c for c in (R.get("pieces") or {}) if c in gone and c not in order]
        said = []
        E = R.get("environment")
        for c in order:
            if (c in d.names or E is not None) and c not in entries:
                said += access_sentences(c, gone.get(c, ()))
            else:
                x = entries.get(c) or {"component": c, "service": "absent", "account": None}
                said += component_sentences(name, x, gone.get(c, ()))
        db, word = R.get("database"), R.get("databaseGone")
        if db and word:
            said.append({"removed": DATABASE_REMOVED_LINE, "gone": DATABASE_GONE_LINE,
                         "absent": DATABASE_ABSENT_LINE}[word] % db)
            if R.get("copy"):
                copy, until = R["copy"]
                instance = self.instance()
                said += [COPY_LINE % (db, copy, until), RESTORE_LINE,
                         RESTORE_CREATE % (db, instance),
                         RESTORE_IMPORT % (instance, copy, db)]
        if E is not None:
            # Stage 6.1c-2: the CI secrets, then the GCP project and how to bring it back.
            if E["secretsRemoved"]:
                said.append(SECRETS_REMOVED % ", ".join(E["secretsRemoved"]))
            if E["projectGone"] == "removed":
                pid = E["projectId"]
                said += [PROJECT_REMOVED_LINE % pid, UNDELETE_LINE % (pid, pid)]
        self.sentences = [s for s in self.sentences if s not in self.removal_said]
        for sentence in said:
            if sentence not in self.sentences:
                self.sentences.append(sentence)
        self.removal_said = said

    def only_removable(self, removing, hosts):
        """Right before each removing skill is invoked in mode=apply: every host it is
        given is one this command's first plan removes and confirmRemove names. Anything
        else reaching this point is a bug of this module, and nothing is invoked then."""
        R = self.removal
        if R is not None and R["environment"] is not None:
            # Stage 6.1c-2: the hosts of an environment go under its own name, and only
            # those the run's removal took from its first plan.
            named = self.environment_named()
            refused = [h for h in hosts if not named or h not in R["environment"]["hosts"]
                       or h not in removing]
        else:
            refused = [h for h in hosts
                       if h not in removing or h not in (self.remove_arg or [])]
        if not hosts or refused or len(hosts) > PP.REMOVAL_BATCH:
            raise AssertionError("a host that is not to remove would be removed: %s"
                                 % ", ".join(refused))

    def note_removed(self, hosts):
        for h in hosts:
            if h not in self.carry["removed"]:
                self.carry["removed"].append(h)
        self.say_removed()

    def removal_batch(self, hosts, removing, shared, secret, domain, sentences, items,
                      failed):
        """One batch: its records, then the mappings of the hosts whose record is gone.
        Adds to `sentences` and `items` what was not removed; returns (failed, stop):
        `stop` when nothing of a later batch may be removed (the DNS key is not ready,
        or a skill's answer is not one state per host)."""
        d = self.decl()

        def left(h, r, state):
            sentences.extend(x for x in host_lines(r, h) if x not in sentences)
            items.append(item("removal: %s" % h, REMOVAL_HOW % h))
            return state == "failed"

        # 1. the DNS records
        self.only_removable(removing, hosts)
        r = self.call(DNS, "cloudflare_record-remove",
                      {"projectId": shared, "secret": secret, "domain": domain,
                       "project": d.name, "hosts": ",".join(hosts), "mode": "apply"},
                      what="the removal of the DNS records")
        o = _out(r)
        took = [h for h in (o.get("removed") if isinstance(o.get("removed"), list) else [])
                if h in hosts]
        if took or _status(r) == "removed":
            self.add_line("cloudflare_record-remove: removed")
            self.mark_changed(cloud=True)
        elif o.get("deleted"):
            self.mark_changed(cloud=True)  # a DELETE that ran may have removed
        if o.get("key") in PP.KEY_NOT_READY:
            sentences.append(REMOVE_KEY_NOT_READY)
            items.append(item("dns key", KEY_NOT_READY_HOW))
            return failed, True
        records = PP._host_states(o.get("hosts"), hosts, "record", REMOVE_STATES)
        if o.get("key") != "ready" or records is None:
            sentences.extend(_answer(r)[:1] + [REMOVALS_NOT_READ])
            items.append(item("removals", REMOVALS_HOW))
            return True, True
        self.note_removed(took)
        gone = [h for h in hosts if records[h]["record"] in GONE]
        for h in hosts:
            if h not in gone:
                failed = left(h, r, records[h]["record"]) or failed
        if not gone:
            return failed, False
        # 2. the mappings, of the hosts whose record is gone
        self.only_removable(removing, gone)
        r = self.call(CLOUD, "gcp_address-remove",
                      {"projectId": self.current_project_id(), "region": d.region,
                       "project": d.name, "domain": domain, "hosts": ",".join(gone),
                       "mode": "apply"},
                      what="the removal of the mappings")
        o = _out(r)
        took = [h for h in (o.get("removed") if isinstance(o.get("removed"), list) else [])
                if h in gone]
        if took or _status(r) == "removed":
            self.add_line("gcp_address-remove: removed")
            self.mark_changed(cloud=True)
        elif o.get("deleteRan"):
            self.mark_changed(cloud=True)  # a delete that ran may have removed
        states = PP._host_states(o.get("addresses"), gone, "state", REMOVE_STATES)
        if states is None:
            sentences.extend(_answer(r)[:1] + [REMOVALS_NOT_READ])
            items.append(item("removals", REMOVALS_HOW))
            return True, True
        self.note_removed(took)
        for h in gone:
            if states[h]["state"] not in GONE:
                failed = left(h, r, states[h]["state"]) or failed
            elif self.hosts_gone is not None:
                self.hosts_gone.add(h)
        return failed, False

    def removal_stop(self, sentences, items, failed=False):
        """A stop of the removal: the sentences of what was not removed and its items,
        and only those; step 5 runs when something was changed in this run."""
        if self.changed:
            raise _ToStep5(items, sentences, own_items=True)
        self.end("failed" if failed else "pending", items, sentences=sentences)

    # ======================================================================
    # Step 5: the plan again, its own reads the proof

    def step_5(self, stop_items=None, stop_sentences=(), own_items=False):
        args = self.plan_args()
        p = self.make_plan(args, "the last plan")
        if self.carry["apisEnabled"]:  # the wait of the carry's environment
            self.carry["apisTries"] = 0
            p = self.poll_plan(p, args)
        if stop_items is not None:
            # A stop that still runs step 5: its table is the answer's, its items are
            # the stop's (for a stop of sub-steps 12, 12a and 13, only those).
            if p.failure is not None:
                stop_items = list(stop_items) + [item("verify", VERIFY_HOW)]
            if not own_items and p.failure is None:
                stop_items = list(stop_items) + self.left_items(p)
            self.end("updated", stop_items, sentences=stop_sentences)
        if p.failure is not None:
            self.end("failed", [item("verify", VERIFY_HOW)])
        if self.files_after_the_cloud(p):
            self.plan = p
            self.propose_and_generate(p, after_cloud=True)
        acting = [row for row in p.items if row[2] != NONE]
        if not acting:
            self.end("unchanged", p.pending)
        if not self.changed:
            self.end("pending", self.left_items(p))
        created = self.carry["project"]
        row = PP.environment_item(self.carry["environment"])
        if created and action(p, row) == "create":
            pid, how = created["id"], created["how"]
            self.end("updated", [item(row, NOT_VISIBLE_HOW % (pid, how, row))],
                     sentences=[CREATION_NOT_VISIBLE % (pid, how, row)])
        self.end("updated", self.left_items(p))

    def left_items(self, p):
        """One item per item the last plan still lists, then its own items for what the
        owner does."""
        out = []
        holds = self.login_holds(p)
        created = self.carry["project"]
        for name, st, act in p.items:
            if act in (NONE, "merge it", "fix the folder") or owner_row(p, (name, st, act)):
                continue
            row, environment = PP.row_of(name)
            if act == "generate":
                if holds:
                    continue
                how = self.creation_wait() if created else GENERATE_HOW
            elif removal_row((name, st, act)):
                out.append(self.remove_item(p))
                continue
            elif environment is not None and row == PP.environment_item(environment) \
                    and act == "create" and not (
                        created and environment == self.carry["environment"]):
                # Stage 6.3a: a later environment's GCP project is its own run's.
                how = BIRTH_ENVIRONMENT_HOW % environment
            elif created:
                how = self.creation_wait()
            else:
                how = self.needed_confirmation(p)
            out.append(item(name, how))
        out += [x for x in p.pending]
        return out

    def files_after_the_cloud(self, p):
        """"The files after the cloud": the last plan, made after the cloud, has files to
        generate (or step 0a wrote files), and nothing holds them."""
        if self.carry["project"] is not None or not self.decl().environments:
            return False
        if not self.ran_environment:
            return False
        decl_action = self.declaration_action(p)
        if decl_action != NONE:
            return False
        if any(row[2] in ("merge it", "fix the folder") for row in p.items):
            return False
        if self.login_holds(p):
            return False
        return p.outputs.get("generate") is True or self.carry["wroteCode"]

    ran_environment = False

    # ======================================================================

    def run(self):
        try:
            self.step_1()
            if not self.resume:
                self.step_2()
                self.step_3()
            try:
                if not self.resume:
                    self.step_4()
                self.removal_step()
            except _ToStep5 as stop:
                self.step_5(stop.items, stop.sentences, stop.own_items)
            except _Final as final:
                self.end(final.status, final.items, sentences=final.sentences)
            self.step_5()
        except End as e:
            return e.result
        except Continue as c:
            if self.ctx.may_continue():
                # The digest of the declaration as it is now (the update of the folder
                # may have rewritten it in this command), and of the arguments: what the
                # next command reads at its start.
                digest = common.carry_digest(read_declaration_bytes(), self.args)
                return self.ctx.continue_run(c.line, self.carry, cost=self.cost(),
                                             digest=digest)
            try:
                c.limit()
            except End as e:
                return e.result
        raise AssertionError("every path ends")  # pragma: no cover


class _ToStep5(Exception):
    """A stop after a change: step 5 still runs, its table is the answer's."""

    def __init__(self, items, sentences, own_items=False):
        Exception.__init__(self, "step 5")
        self.items = items
        self.sentences = sentences
        self.own_items = own_items


class _Final(Exception):
    """A stop with the plan just made as the last one (step 5 does not run)."""

    def __init__(self, status, items, sentences=()):
        Exception.__init__(self, "final")
        self.status = status
        self.items = items
        self.sentences = sentences


# "Which steps run" of sub-step 12a: the row (database_row) and its steps, in order.
# The line of the close at once, and its arguments: only what closeOnly=yes reads.
CLOSE_LINE = "gcp_deploy-setup closeOnly=yes"


def close_args(d, environment, project_id, keep=None, taken_out=()):
    """The arguments of gcp_deploy-setup closeOnly=yes for the declaration `d`: its
    components, and the ones it declares public (none: an empty `public`), which the
    pass leaves open. With `keep` (the close at once, from a declaration that is not
    merged), only the public components that are also in `keep` are left open.
    `taken_out` (stage 6.1b): components the declaration no longer has and whose
    service the close at once closes (the repository's copy declares them public);
    they are added to `components` and are never in `public`."""
    public = [n for n in d.public_names if keep is None or n in keep]
    names = list(d.names) + sorted(n for n in taken_out if n not in d.names)
    return {"projectId": project_id, "project": d.name, "environment": environment,
            "region": d.region, "components": ",".join(names),
            "public": ",".join(public), "closeOnly": "yes", "mode": "apply"}


def undeclared_close_args(d, environment, project_id, names):
    """The arguments of gcp_deploy-setup closeOnly=yes for the tooling's services no
    longer declared that are open (stage 6.1b): exactly those components, and no
    `public`, so that the pass leaves none of them open and reads no other service."""
    return {"projectId": project_id, "project": d.name, "environment": environment,
            "region": d.region, "components": ",".join(names), "closeOnly": "yes",
            "mode": "apply"}


# The actions of the row `database` that run sub-step 12a (stage 6.2b adds `close` and
# `grant`, only ever read with the instance running: the instance is started only for
# `create`, by the plan's outputs.database.start).
DATABASE_ACTIONS = ("create", "close", "grant", "update")
# "u" (stage 6.2b): the platform's database administrator, after the wait and before
# anything is made in the instance; "0d", its read before the start, after the night stop.
DATABASE_STEPS = {
    "settings": ("0b", "e"),
    "start": ("0a", "0b", "0c", "0d", "a", "b", "u", "c", "d", "e"),
    "running": ("0a", "0b", "u", "c", "d", "e"),
    "starting": ("0a", "0b", "b", "u", "c", "d", "e"),
    "other": (),
}

# The sentences of a failed start, fixed and with no name (gcp-cloud-sql_instance-start).
START_FAILURES = (
    "The instance could not be started: it is still stopped, so it is not charged by the "
    "hour.",
    "The instance could not be read, so it was not started.",
    "The instance could not be started, and the read after the failure could not tell "
    "whether it is running: it may be charged by the hour until it is stopped.",
    "The instance does not exist, so it was not started.",
)

def pull_request_note(notes, public, removal=None):
    """The `note` of the pull request, within its limit: the sentences of the proposal
    and the whole ones of what it opens; when they do not fit, the short ones of what it
    opens; then without the sentence of the addresses' names, which an opening says
    more of; then one sentence for every opening. `public`: [(sentence, short form)].
    A short form is said once. `removal`: the (sentence, short form) of what applying
    the change removes, or None; it is in every note, right after `notes`, in its
    shortest form when the whole one does not leave room for what the change opens."""
    forms = [None]
    if removal:
        # Its short form (the whole sentence when it is not long), then, when the note
        # still does not fit, the shortest one.
        shortest = removal[2] if len(removal) > 2 else FOLDER_REMOVES_SHORT
        forms = [removal[1]] + ([shortest] if removal[1] != shortest else [])
    per_form = [_note_tries(list(notes) + ([form] if form else []), public)
                for form in forms]
    if removal:
        # What the change opens is said whole before the removal is: first without the
        # sentence of the addresses' names, then with the removal's shortest form, and
        # only then with shorter sentences of the openings.
        whole = [s for s, _x in public]
        for form in forms:
            for base in (list(notes), [n for n in notes if n != ADDRESS_WARNING]):
                text = " ".join(base + [form] + whole)
                if len(text) <= NOTE_LIMIT:
                    return text
    for i in range(len(per_form[0])):
        for tries in per_form:
            text = " ".join(tries[i])
            if len(text) <= NOTE_LIMIT:
                return text
    return " ".join(per_form[-1][-1])


def _note_tries(notes, public):
    """The notes to try, from the whole one to the shortest (pull_request_note)."""
    full = [f for f, _s in public]
    short = []
    for _f, x in public:
        if x not in short:
            short.append(x)
    fewer = [n for n in notes if n != ADDRESS_WARNING]
    tries = [notes + full, notes + short, fewer + short]
    if public:
        tries.append(fewer + [PUBLIC_WARNING_GENERIC])
    return tries


def said_in(lines, how):
    """Whether a line already says `how`: the plan's line of an address to fix by hand
    is that text, capitalized, then who does it."""
    start = _capital(how) + ". "
    return any(isinstance(l, str) and l.startswith(start) for l in lines)


def host_lines(result, host):
    """The sentences of a called skill's answer that name `host` (and no longer name:
    the host is not followed by another character of a name)."""
    pattern = re.compile(r"(?<![a-z0-9.-])%s(?![a-z0-9-]|\.[a-z0-9])" % re.escape(host))
    return [l.strip() for l in _answer(result) if pattern.search(l)]


WROTE_PREFIX = common.REFUSED_WRITTEN.split("{writes}")[0]


def wrote_before_abort(result):
    """True when a called command's aborted (or refused) result says it had already run
    writes before it stopped."""
    return any(l.startswith(WROTE_PREFIX) for l in _answer(result))


def _skill_name(result):
    """The skill name of a called skill's result, for its line (`gcp-cloud-sql_access-grant`,
    `gcp_deploy-setup`, ...)."""
    action_name = result.get("action") or "skill"
    provider = result.get("provider")
    if provider == "gcp-cloud-sql":
        return "gcp-cloud-sql_%s" % action_name
    if provider == "gcp-artifact-registry":
        return "gcp-artifact-registry_%s" % action_name
    if provider == "gcp":
        return "gcp_%s" % action_name
    if provider == "github":
        return "github_%s" % action_name
    if provider == "go":
        return "go_%s" % action_name
    return action_name


def proposal_stop(result, written, again=None):
    """The stop of a proposal: github_pull-request-open's `result` did not open the pull
    request. `written`: the files this run wrote in the folder, in order. `again`: the next
    command once the cause is fixed, when the files are in a local branch (project-promote's
    "run /aleogr:project-promote again"); None keeps project-apply's (BRANCH_NEXT). Returns
    (status, items, sentences, changed): what the run ends with, and whether something was
    changed all the same (a commit in a local branch, a branch pushed). One text for
    project-apply and project-promote."""
    st = _status(result)
    cause = first_sentence(result)
    branch = _local_branch(result)
    if branch:
        own = _pending(result)
        nxt = None
        for x in own:
            if x.get("item") == "open the pull request":
                nxt = x.get("how")
        rest = [x for x in own if x.get("item") != "open the pull request"]
        template = BRANCH_HOW if written else BRANCH_ONLY_HOW
        how = template % (as_how(cause), branch, nxt or again or BRANCH_NEXT)
        sentences = [cause]
        if written:
            sentences.append(FILES_IN_BRANCH % branch)
        return "updated", [item("declaration", how)] + rest, sentences, True
    if st == "updated":
        return ("updated", [item("declaration", as_how(cause))] + _pending(result), [cause],
                True)
    if written:
        # As a stop of the generation (Apply.generation_stop): the files are kept.
        return ("updated", [item("declaration", FILES_KEPT_HOW % as_how(cause))]
                + _pending(result), [cause, FILES_KEPT % ", ".join(written)], False)
    if st == "unchanged":
        return "failed", [item("declaration", VERIFY_HOW)], [cause], False
    return (st if st in ("failed", "pending") else "failed",
            [item("declaration", as_how(cause))] + _pending(result),
            _answer(result)[:2] or [cause], False)


def _local_branch(r):
    """The local branch `aleogr/change-<random>` the pull request skill committed to and
    named (a refused push, or a branch pushed with no pull request), or None."""
    import re
    if _status(r) not in ("failed", "updated"):
        return None
    for line in _answer(r):
        if "the commit is kept in the local branch " in line or (
                _status(r) == "updated" and "is on GitHub, but the pull request was not "
                "opened" in line):
            m = re.search(r"aleogr/change-[a-z0-9]{6}", line)
            if m:
                return m.group(0)
    return None


def _capital(s):
    return s[:1].upper() + s[1:]


def _parsed(raw):
    """The declaration's bytes as JSON, or None: only to know, before the first read,
    whether it has an address (the plan reads and checks the file itself)."""
    try:
        return PP.parse_json(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def not_declared(d, environment):
    """Stage 6.3c: the declaration `d` has `cloud` and does not declare `environment`."""
    return d is not None and bool(d.cloud) and environment not in d.environment_names


def declared_environments(parsed):
    """The environments the declaration's file declares, in its order; the one of an
    environment taken out (PP.TAKEN_OUT) when it declares none; None when the file is not
    a declaration's JSON (the plan then fails on it)."""
    if not isinstance(parsed, dict):
        return None
    environments = parsed.get("environments")
    if isinstance(environments, dict) and environments:
        return list(environments)
    return [PP.TAKEN_OUT]


def run(args, ctx):
    raw = read_declaration_bytes()
    carried = ctx.carried(common.carry_digest(raw, args))
    carry = new_carry()
    if carried is not None:
        valid = _valid_carry(carried, declared_environments(_parsed(raw)))
        if valid is None:
            ctx.refuse_carry("invalid")  # a carry this module did not write: a new run
        else:
            carry = valid
    lost = ctx.carry_lost_sentence()
    problem = validate_args(args)
    if problem:
        return ctx.result("failed", {"project": None, "repository": None, "url": None,
                                     "items": [], "pullRequest": None},
                          pending=[item("arguments", ARGUMENTS_HOW)], cost=dict(NO_COST),
                          lines=[problem])
    # The versions of every plugin this run can call, before its first read: a plugin of
    # another release ends it here (PluginVersion: failed, its one sentence), before the
    # plan reads anything and before any step writes.
    # A declaration with an address needs the DNS plugin's command: when it is not
    # installed the run ends here, with its fixed sentence, before the first read.
    parsed = _parsed(raw)
    absent = ctx.check_suites(PP.suite_commands(parsed), required=PP.required_commands(parsed))
    if absent is not None:
        sentence = PP.cause(absent)
        return ctx.result("failed", {"project": None, "repository": None, "url": None,
                                     "items": [], "pullRequest": None},
                          pending=[item("plugins", as_how(sentence))], cost=dict(NO_COST),
                          lines=[sentence])
    return Apply(args, ctx, carry, lost=lost).run()
