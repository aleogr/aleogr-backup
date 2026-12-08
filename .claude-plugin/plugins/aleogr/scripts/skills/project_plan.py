"""project-plan: compare the project's declaration with its GitHub repository and, when
environments are declared, with its GCP environment dev; print a table of items, state
and action. Read-only: it runs no provider command of its own, only tools-check (in this
plugin, called as a function) and the read modes of the other plugins' commands.

The rules are this module's, pinned by its unit tests (tests/unit/test_project_plan.py)
and its scenarios. It was built from skills/project-plan/SKILL.md as that text was
before the skill became a shell over this command (the text is in the repository's
history, at the commit before that change): the same invocations, in the same order, the
same items, states, actions, lines and result block.

The module keeps three things apart, so that project-apply (step 3) can call the plan
as a function and get the same object:

- reading: gather(args, ctx_or_caller) runs steps 1 to 16 and returns a Reads, which holds
  every input (the declaration, the defaults, each called skill's result) and, when a
  step ended the plan, its Failure; step 13b (read_addresses, stage 5a-2) reads the two
  pieces of each declared address (the components' and the tenants'), only for a
  declaration with an address and only once the services are as declared; step 13c
  (read_not_declared, stage 5b) lists the mappings of the GCP project and the DNS
  records marked with the project, to tell of what is there and no longer declared;
  step 13e (read_undeclared, stage 6.1b) lists every Cloud Run service of the GCP
  project, whenever step 13 ran, and reads the tooling's that are no longer declared;
  step 13f (read_leftovers, stage 6.1c-1), once the services are as declared, reads what
  a component that used the database leaves (its roles, its database user, its account),
  the database no component uses any more and the images of the components no longer
  declared; an environment taken out (read_environment_out, stage 6.1c-2: a
  declaration with `cloud` and no `environments`) reads what is left of it instead of
  steps 9 to 14, to say what its removal removes;
- deciding: the row functions (declaration_row, ..., addresses_row, secrets_row),
  rows(), status(),
  outputs() and pending() are pure functions of a Reads; decide() returns a Plan;
- printing: answer_lines(plan) and run().

plan(args, ctx) gives the Plan; run(args, ctx) prints it.
"""

import importlib.util
import json
import os
import re
import sys

import aleogr_common

FAMILY = "orchestrator"
PROVIDER = "aleogr"
ACTION = "project-plan"
RESULT_MODE = "plan"  # mode is always plan
COST = {"fixed": False, "notes": "read-only plan"}

DECLARATION = ".aleogr/project.json"
LOCAL_CI = ".github/workflows/ci.yml"
# The settings of Claude Code that a project's repository carries (stage 6.1a): one key,
# which turns the prompt suggestions off in the project. project-apply writes the file
# when the folder has none, and it is sent or proposed with the declaration.
SETTINGS_FILE = ".claude/settings.json"
SETTINGS_KEY = "promptSuggestionEnabled"
SETTINGS_CONTENT = '{"promptSuggestionEnabled": false}\n'
# The file in this folder: missing; as declared (a JSON object whose key is false,
# whatever else it holds); or anything else, which is never changed.
SETTINGS_MISSING, SETTINGS_AS_DECLARED, SETTINGS_OTHER = "missing", "as-declared", "other"
SETTINGS_MISSING_LINE = ("This folder has no .claude/settings.json: project-apply writes it "
                         "and sends it with the declaration. It turns off the prompt "
                         "suggestions of Claude Code in this project.")
SETTINGS_OTHER_LINE = ('The .claude/settings.json of this folder does not turn off the prompt '
                       'suggestions of Claude Code, and this tooling does not change it: to '
                       'turn them off in this project, add "promptSuggestionEnabled": false '
                       'to it.')
SCHEMA = ("https://raw.githubusercontent.com/aleogr/aleogr/main/.claude-plugin/schemas/"
          "project.schema.json")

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
SUITE_COMMANDS = (GH, GO, CLOUD, REGISTRY, DB)
# The commands that join them only for a declaration with an address (suite_commands): a
# project with no `address` asks nothing of the DNS plugin, which it may not have.
ADDRESS_COMMANDS = (DNS,)
# The environment of what stays dev's alone in stage 6.3a: ci.yml and its deploy jobs
# (deploy_list, read_ci), and the paths of an environment taken out (a declaration with
# `cloud` and no `environments`). Everything else takes its environment from Reads.env.
TAKEN_OUT = "dev"


def _tools_check():
    """This plugin's tools-check module, loaded by its file path (a unit test loads this
    module by path too, where `skills` may be another plugin's package)."""
    name = "aleogr_plugin_tools_check"
    if name not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools_check.py")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


TC = _tools_check()

# ---------------------------------------------------------------------------
# Fixed sentences (prescribed ones word for word; the others fixed here)

# The command a tool that is not ready names, when the owner ran the plan itself.
PLAN_AGAIN = "/aleogr:project-plan"
NO_DECLARATION = ("There is no .aleogr/project.json in this folder: declare the project first "
                  "with /aleogr:project-declare.")
NO_DECLARATION_HOW = "declare the project first with /aleogr:project-declare"
LOGIN_JUST_ENABLED = ("The login of the organization could not be read yet: the IAP API of the "
                      "GCP project of dev was just enabled; wait a minute, then run "
                      "/aleogr:project-plan again.")
LOGIN_JUST_ENABLED_HOW = ("the IAP API of the GCP project of dev was just enabled: wait a "
                          "minute, then run /aleogr:project-plan again")
SHARED_AMBIGUOUS = ("More than one GCP project carries the labels of the shared platform: keep "
                    "one, then run /aleogr:project-plan again.")
SHARED_UNREADABLE = ("The shared project could not be read: check that the active gcloud "
                     "account may list and read projects, then run /aleogr:project-plan again.")
# In place of a sentence of the record skill that names the shared project's id (the
# read of the secret that failed): that id is in no answer of this skill.
KEY_UNREADABLE = ("The DNS key of the platform could not be read in the shared project: check "
                  "that the active gcloud account may read the secret's value "
                  "(/aleogr:platform-plan shows the key), then run /aleogr:project-plan again.")

EXPOSES_LINE = ("This plan makes the repository public: project-apply runs it only with "
                "confirmVisibility=public.")
UNAVAILABLE_LINE = "main is held by the working rule, not by GitHub."
UNAVAILABLE_PUBLIC_LINE = ("main is held by the working rule, not by GitHub; protection is "
                           "checked again once the repository is public.")
GENERATE_LINE = ("project-apply writes the files in this folder and proposes them, with the "
                 "declaration, in one pull request.")
LOGIN_LINE = ("The services wait for the login of the organization: /aleogr:platform-plan "
              "shows what preparing it makes and what it costs. project-apply creates no "
              "service until it is prepared.")
WAITING_LINE = ("The services of %s still run the placeholder image until CI deploys them: "
                "merge the pull request that carries the deploy jobs, or, once it is merged, "
                "merge a change to the component (re-running an older run deploys nothing "
                "new).")
# Stage 6.3b: in hom, a push deploys nothing; only a merged promotion does.
WAITING_PROMOTE_LINE = ("The services of %s still run the placeholder image until a version "
                        "is promoted to hom: /aleogr:project-promote proposes one.")
# Stage 6.3b: the first line under `In hom:`, the version the declaration promotes.
VERSION_LINE = "Version: %s, the commit promoted to hom."
NOT_PROMOTED_LINE = "Version: not promoted yet; /aleogr:project-promote proposes one."
# Stage 6.3b: after the line of the deploy jobs of dev, those of hom in the file to generate.
PROMOTED_JOBS_LINE = ("It also has the deploy jobs of hom for %s, which build the promoted "
                      "commit %s.")
# The row ci when the declaration at the promoted commit cannot be read: the tooling
# cannot write ci.yml's hom jobs, so it writes nothing (its own item, its `how`).
PROMOTED_UNREADABLE = "needs attention: the promoted commit %s cannot be read"
PROMOTED_UNREADABLE_WHY = "the declaration at the promoted commit %s cannot be read"
PROMOTED_UNREADABLE_HOW = ("%s: bring that commit into this folder (git fetch), or fix the "
                           "version of hom in the declaration, then run /aleogr:project-plan "
                           "again")
ROUTE_LINE = ("The route GET /db is not in %s/main.go, which is not the file the tooling "
              "wrote: add the line mux.HandleFunc(\"GET /db\", dbCheck) to its router.")
NOT_READ_LINE = "The database itself and its grants were not read: the shared instance is %s."
NOT_READ_UNKNOWN_LINE = ("The database itself and its grants were not read: the state of the "
                         "shared instance is not known; /aleogr:platform-plan shows it.")
# Stage 6.2a: what gcp-cloud-sql_database-describe read of the grants, said under the
# table. Stage 6.2b gives the row `database` its states from the same read
# (grants_judged, database_row); these lines stay under the table, so that what a row
# hides behind a higher one is still said.
GRANTS_OPEN_LINE = "The database %s is open to the other projects of the shared instance."
GRANTS_CANNOT_LINE = "%s cannot use the database %s."
GRANTS_ATTENTION_LINE = "The database %s needs attention:"
GRANTS_NOT_READ_LINE = "The grants of the database %s were not read."
GRANTS_ADMIN_LINE = ("Run /aleogr:platform-plan: the platform's database administrator is "
                     "not ready.")
GRANTS_AGAIN_LINE = ("The grants of the database %s were not read: run /aleogr:project-plan "
                     "again.")
# The whys of a read that failed because the platform's administrator is not ready; any
# other is the instance's, and the plan is run again.
GRANTS_ADMIN_WHYS = ("administrator", "data api", "user")
# How the skill's lines of the `other` kind end (its GRANTS_DB_OTHER and
# GRANTS_SCHEMA_OTHER, GRANTS_DB_OWNER, GRANTS_SCHEMA_OWNER, GRANTS_NOBODY): the one place
# where a line of its answer is recognised, to be relayed as written.
GRANTS_OTHER_TAILS = ("which this tooling does not give.", "not by cloudsqlsuperuser.",
                      "not by pg_database_owner.", "not even its owner.")
# Stage 6.2b: the states of the row `database` that the grants give (the plan's table,
# docs/plans/2026-12-07-stage-6-2b.md), in their order after `missing`.
OPEN_STATE = "open to other projects"
CANNOT_STATE = "%s cannot use the database"
GRANTS_NOT_READ = "grants not read"
# The `how` of the row `needs attention` (the grants of somebody else, never changed) and
# of the row `grants not read`, by the read's why.
GRANTS_ATTENTION_HOW = ("look at the grants of the database %s that the plan names: this "
                        "tooling does not give them and never changes them; then run "
                        "/aleogr:project-plan again")
GRANTS_ADMIN_HOW = ("the grants of the database %s were not read: run /aleogr:platform-plan, "
                    "which shows what the platform's database administrator lacks, then "
                    "/aleogr:project-plan once it is ready")
GRANTS_AGAIN_HOW = ("the grants of the database %s were not read: run /aleogr:project-plan "
                    "again")
# The last line of a plan whose only row that is not as declared is `grants not read`.
NOTHING_GRANTS_NOT_READ = ("Nothing else is to be made: the grants of the database are judged "
                           "once they are read.")
START_LINE = ("project-apply starts the shared instance (about twelve minutes); it then runs, "
              "charged by the hour, until the night stop.")
STARTING_LINE = ("The shared instance is starting: project-apply confirm=yes waits until it "
                 "accepts calls, then makes what is missing.")
CREATING_LINE = ("The shared instance is creating: wait some minutes, then run "
                 "/aleogr:project-plan again.")
UNKNOWN_LINE = "The state of the shared instance is not known: /aleogr:platform-plan shows it."
BEFORE_START_LINE = ("If parts of the database are missing and the shared instance is stopped, "
                     "project-apply starts it: it then runs, charged by the hour, until the "
                     "night stop.")
SETTINGS_ONLY_LINE = ("project-apply writes the services' settings; the shared instance is not "
                      "needed for that.")
GO_LINE = ("Go is not installed on this machine, and the database modules of %s are added "
           "with it: install Go (https://go.dev/doc/install), or run from Cloud Shell, which "
           "has it.")
SHARED_PLATFORM_LINE = ("The database of %s needs the shared platform, which was not found or "
                        "is not ready: /aleogr:platform-plan shows what it makes and what it "
                        "costs.")
TOO_LONG_LINE = ("The name of the component %s is too long for a database user in this GCP "
                 "project: its user would have %d characters, and PostgreSQL allows 63; "
                 "choose a shorter component name.")
SECRETS_LINE = "The CI secrets are compared by name only: a secret's value cannot be read back."
KEY_LINE = ("The addresses wait for the DNS key of the platform: /aleogr:platform-plan shows "
            "what preparing it makes. project-apply makes no address until it is ready.")
CERTIFICATE_LINE = ("Google is issuing the certificate of %s: it can take an hour or more. "
                    "/aleogr:project-plan shows when it is ready.")
ADDRESSES_CREATE_LINE = ("project-apply makes the missing mapping and DNS record of %s: a name "
                         "becomes public once Google issues its certificate, and the service "
                         "stays behind the login.")
# Only for a host that itself needs attention and has a piece missing: a host that is
# plainly missing is made while another one needs attention (ADDRESSES_CREATE_LINE).
ADDRESSES_HELD_LINE = ("Not made yet: %s. project-apply makes what is missing of an address "
                       "once that address has nothing to fix by hand.")
ADDRESSES_AS_DECLARED_LINE = "As declared: %s."
ADDRESS_BY_HAND_LINE = ("%s. The owner does this by hand: the tooling never changes or removes "
                        "a mapping or a DNS record.")
# A name that is another project's: nothing is removed, by hand or otherwise.
ADDRESS_OWNER_LINE = ("%s. No record is made for it, and the tooling never changes or removes "
                      "a DNS record.")
# What is in the cloud and no longer declared (step 13c): told, never acted on.
NOT_DECLARED_LINE = "Not declared, still there: %s."
# The end of that line, after what was not read: the commands under it are text for the
# owner, and nothing around the answer runs or offers them.
OWNER_ONLY = "For the owner, in a terminal: nothing here is run or offered by Claude Code."
RECORDS_NOT_READ_KEY = "The DNS records were not read: the DNS key is not ready."
RECORDS_NOT_READ_PLUGIN = ("The DNS records were not read: the plugin %s is not installed."
                           % DNS)
NOT_DECLARED_UNREAD_LINE = "What is no longer declared could not be read: %s."
MAPPINGS_UNREAD = "the read of the domain mappings of the GCP project of dev failed"
RECORDS_UNREAD = "the read of the DNS records marked aleogr:%s failed"
# The command is text for the owner: the tooling never runs it.
REMOVE_MAPPING = "gcloud beta run domain-mappings delete --domain=%s --region=%s --project=%s"
REMOVE_RECORD = "the %s record %s in the DNS zone of %s"
REMOVE_RECORDS = "the %s records %s in the DNS zone of %s"
REMOVE_LINE = "To remove %s: %s."
NOTHING_REMOVED_LINE = "The owner removes these by hand: the tooling does not remove what it did not make."
# What is no longer declared and is the tooling's (stage 6.1a): an action of the plan,
# under a confirmation of its own. Every line that ends `only with confirmRemove=…` names
# the whole confirmation, all the plan removes: project-apply accepts no part of it.
REMOVES_LINE = ("This plan removes %s: project-apply runs it only with confirmRemove=%s.")
# A host one of whose pieces was not read: nothing of it is removed, so a mapping is
# never removed while its record is unknown. The reason follows, as the list gives it.
NOT_READ_WHOLE_LINE = ("Not declared, still there, and not read whole: %s. Nothing of them is "
                       "removed.")
REMOVAL_READ_FAILED = "The read of their pieces failed."
# A declaration of the folder, not merged, that takes away an address the repository's
# copy has.
FOLDER_REMOVES_LINE = "Applying this after the merge removes %s, under confirmRemove."
# A component declared public (stage 5c). The addresses that answer with no login are
# the declared hosts of the component (its own and, when it holds the project's address,
# each tenant's) and the address Cloud Run gives its service.
OPENS_LINE = ("This plan opens %s to the public: project-apply runs it only with "
              "confirmPublic=%s.")
OPENS_AT_LINE = "With no login, %s would answer at: %s."
PUBLIC_LINE = "Public, as declared: %s (%s). Nothing to do."
OWN_ADDRESS = "Cloud Run's own address"
CLOSES_LINE = ("The declaration of this folder no longer declares %s public: project-apply "
               "confirm=yes closes %s before anything else, without waiting for the merge.")
# A component the repository's copy declares public and this folder's declaration, which
# has no environment, no longer has: nothing names the GCP project to close it in.
LEFT_OPEN_LINE = ("The repository declares %s public and the declaration of this folder no "
                  "longer has %s: this tooling does not close %s, and a service that is "
                  "open stays open to the public until the owner closes it.")
# Stage 6.1b, the services no longer declared (step 13e). One of the tooling's that is
# open or in between: an action, the row UNDECLARED_ITEM.
UNDECLARED_ITEM = "services no longer declared"
CLOSES_UNDECLARED_LINE = ("The service %s is no longer declared and is open: project-apply "
                          "closes it at once.")
# What the plan removes of a component, under the line REMOVES_LINE: an account that stays.
KEPT_LINE = ("The account of %s holds more than the tooling gave it, and stays: it needs "
             "attention.")
# A component of the tooling's, no longer declared, that the plan does not remove.
HELD_UNREAD_LINE = ("The component %s is no longer declared, and its addresses were not "
                    "read: nothing of it is removed.")
HELD_LINE = ("The component %s is no longer declared, and nothing of it is removed while %s "
             "%s not removable.")
UNDECLARED_UNREAD_LINE = ("The service %s is no longer declared and was not read whole: "
                          "nothing of it is removed.")
UNDECLARED_NOT_CLOSED_LINE = ("The service %s is no longer declared and is not closed: it "
                              "is removed only once it is behind the login.")
# A service that is not the tooling's: told, never closed or removed.
NOT_TOOLING_LINE = ("The service %s is not this tooling's: it is never closed or removed by "
                    "it, and needs attention.")
LETS_EVERYONE_IN_LINE = "It lets in everyone (allUsers or allAuthenticatedUsers)."
POLICY_UNREAD_LINE = "Its access policy could not be read."
# The proposal of a change that takes a component out (stage 6.1b).
COMPONENT_REMOVES_LINE = ("Applying this after the merge removes the component %s: %s, "
                          "under confirmRemove.")
# Stage 6.1c-1: what a component that used the database leaves, its images, and the
# database no longer used (step 13f). A declared component without the database that
# still has its access, under a confirmation that names it; the database, under one that
# names it.
ACCESS_REMOVES_LINE = ("This plan removes the database access of %s (%s): project-apply runs "
                       "it only with confirmRemove=%s.")
# Under it: the service of a declared component keeps DB_INSTANCE, DB_NAME and DB_USER, since
# no deploy takes a setting off (gcp_deploy-setup's --update-env-vars, the CI's image only).
SETTINGS_KEPT_LINE = "Its service keeps its database settings."
DATABASE_REMOVES_LINE = ("This plan removes the database %s, after a copy kept 30 days: "
                         "project-apply runs it only with confirmRemove=%s.")
DATABASE_REMOVES_IF_LINE = ("This plan removes the database %s if it exists, after a copy "
                            "kept 30 days: project-apply runs it only with confirmRemove=%s.")
ACCOUNT_WAITS_LINE = "The account of %s stays until its database user is removed."
# The skills' own sentences of what is not the tooling's (gcp-cloud-sql_access-remove,
# gcp-cloud-sql_database-remove, gcp-artifact-registry_images-remove).
ROLES_CONDITION_LINE = ("The account of %s holds a role on the shared project under a "
                        "condition, which this tooling never grants: it is not removed, and "
                        "needs attention.")
USER_OTHER_TYPE_LINE = ("A database user named as the account of %s is not of the IAM "
                        "service-account type: it is never removed by this tooling, and needs "
                        "attention.")
COPIES_NOT_READY_LINE = ("The copies bucket of the shared project is not ready: run "
                         "/aleogr:platform-plan, then /aleogr:platform-apply.")
OTHER_IMAGE_LINE = ("The image %s is in the repository %s; its name is not a component's, so "
                    "it is never removed by this tooling.")
USERS_NOT_READ_LINE = "The database users were not read: the shared instance is %s."
ACCESS_UNREAD_LINE = "The database access of %s was not read: nothing of it is removed."
USERS_UNREAD_LINE = "The database user of %s was not read: it is not removed."
DATABASE_UNREAD_LINE = "The database %s was not read: it is not removed."
IMAGES_UNREAD_LINE = "The images of the repository %s were not read: none is removed."
# The proposal of a change that takes the database off a component, or takes out the
# last component with it.
ACCESS_FOLDER_LINE = ("Applying this after the merge removes the database access of %s (its "
                      "roles, its database user), under confirmRemove.")
DATABASE_FOLDER_LINE = ("Applying this after the merge removes the database %s, after a copy "
                        "kept 30 days, under confirmRemove.")
CLOSED_AT_ONCE_LINE = "Its service is closed at once by this run."
# Stage 6.1c-2, an environment taken out (a declaration with `cloud` and no
# `environments`): one name stands for all of it in confirmRemove, the database apart.
# Stage 6.3c: the removal is a function of the environment it works in (Reads.env): each
# name and sentence of it below is made by a function of that environment, and the
# constant of the same name is that function's for dev (TAKEN_OUT), today's text.


def environment_name(environment):
    """The name that stands for an environment taken out in confirmRemove and in
    outputs.removes: `env:<environment>`."""
    return "env:%s" % environment


ENVIRONMENT_NAME = environment_name(TAKEN_OUT)
ENVIRONMENT_ITEM = "environment %s" % TAKEN_OUT
TAKEN_OUT_STATE = "taken out"
MERGED, PROPOSED = "merged", "proposed"  # Reads.environment_out


def environment_removes_line(environment):
    """What the plan removes of an environment taken out; its two %s are the parts and
    the confirmation."""
    return ("This plan removes the environment " + environment + ": %sproject-apply "
            "runs it only with confirmRemove=%s.")


ENVIRONMENT_REMOVES_LINE = environment_removes_line(TAKEN_OUT)
PROJECT_PART = "the GCP project %s, with every service, account and image in it"
SECRETS_PART = "the CI secrets of the repository"
ACCESS_PART = "the database access of %s"
PROJECT_KEEPS_LINE = "Google keeps a deleted GCP project for 30 days."
PROJECT_ATTENTION_LINE = "The GCP project %s is not removed and needs attention:"
# gcp_environment-remove's own sentences (its FINDING_LINES, KEPT_LINE and
# KEPT_NO_SHARED; a unit test holds them equal), by the kind of each finding.
FINDING_LINES = {
    "label": "The GCP project does not have the label %s that the tooling gave it.",
    "api": "The GCP project has the API %s enabled, which the tooling did not enable.",
    "bucket": "The GCP project holds the bucket %s, which the tooling did not make.",
    "service": "The GCP project holds the service %s, which the tooling did not make.",
    "account": "The GCP project holds the account %s, which the tooling did not make.",
    "repository": ("The GCP project holds the image repository %s in %s, which the tooling "
                   "did not make."),
    "pool": ("The GCP project holds the workload identity pool %s, which the tooling did "
             "not make."),
    "provider": ("The GCP project holds the provider %s of the workload identity pool "
                 "github, which the tooling did not make."),
}
PROJECT_KEPT_LINE = ("The GCP project stays until the roles of its accounts on the shared "
                     "platform are removed.")
PROJECT_KEPT_NO_SHARED_LINE = ("The GCP project stays: the shared project was not given, so "
                               "the roles of its accounts on the shared platform were not "
                               "read.")
# The plan's own: something of the environment outside its GCP project is not removed
# by this plan (an address that is not the tooling's or was not read, a role or a
# database user that needs attention or was not read, the database without its copy),
# said by the lines before this one. The GCP project is never deleted before it.
PROJECT_HELD_LINE = ("The GCP project %s stays while something of the environment outside "
                     "it is left.")
# An open service of an environment taken out: closed by any confirmed run, before and
# after the merge.
ENVIRONMENT_CLOSES_LINE = ("The service %s is open: project-apply confirm=yes closes it at "
                           "once, before anything else.")


def environment_folder_line(environment):
    """The proposal of the change that takes the environment out."""
    return ("Applying this after the merge removes the environment " + environment
            + ", with its GCP project, under confirmRemove.")


ENVIRONMENT_FOLDER_LINE = environment_folder_line(TAKEN_OUT)


def environment_other_id(environment):
    """The GCP project that the labels found is not named as the tooling names one; its
    two %s are the project's name."""
    return ("The GCP project that carries the labels of the environment "
            + environment + " of %s is not named as this tooling names it "
            "(aleogr-" + environment + "-%s-<random>): nothing of it is read "
            "or removed.")


ENVIRONMENT_OTHER_ID = environment_other_id(TAKEN_OUT)


def environment_other_labels(environment):
    """The check of that GCP project read a label that is not the declaration's: it is
    not this environment's, and nothing found in it is proposed for removal. Its two %s
    are the project's id and the project's name."""
    return ("The GCP project %s does not carry the labels of the environment "
            + environment + " of %s: nothing of it is read or removed.")


ENVIRONMENT_OTHER_LABELS = environment_other_labels(TAKEN_OUT)


def environment_how(environment):
    """The `how` of the row of an environment taken out that is the owner's to fix."""
    return ("look at what the plan names of the environment " + environment + ": "
            "the tooling never changes or removes what it did not make")


ENVIRONMENT_HOW = environment_how(TAKEN_OUT)
NOTHING_TO_DO = "nothing to do"
# The fixed sentences above that name dev's GCP project (LOGIN_JUST_ENABLED and its how,
# MAPPINGS_UNREAD, MAPPING_OTHER_HOW, TOO_LONG_HOW) are written as dev's; in_environment
# says them of another environment's.
DEV_PROJECT_WORDS = "GCP project of dev"


def in_environment(sentence, environment):
    """A fixed sentence that names the GCP project of dev, said of `environment`'s."""
    return sentence.replace(DEV_PROJECT_WORDS, "GCP project of %s" % environment)

NOTHING_FOR_DATABASE = "Nothing can be made for the database until the shared platform is ready."

KEY_HOW = ("prepare the DNS key of the platform: /aleogr:platform-plan shows what it makes; "
           "then run /aleogr:project-plan again")
MAPPING_OTHER_HOW = ("the address %s is mapped to another service, not to %s: look at its "
                     "domain mapping in the GCP project of dev and, if the address should "
                     "reach %s, remove the mapping by hand (gcloud beta run domain-mappings "
                     "delete --domain=%s --region=%s --project=%s), then run "
                     "/aleogr:project-plan again")
MAPPING_REFUSED_HOW = ("Google refused the mapping of the address %s to %s: the name may be "
                       "in use by another project or by another mapping. The mapping "
                       "serves nothing and is removed by hand: find where the name is "
                       "mapped, then run gcloud beta run domain-mappings delete --domain=%s "
                       "--region=%s --project=%s, then run /aleogr:project-plan again")
RECORD_OWNER_HOW = ("the name %s belongs to another project: the comment of its record in "
                    "the DNS zone %s names that project. Do not remove or change that "
                    "record: change the declaration of %s (the component's name or its "
                    "address) so that it no longer asks for this name, then run "
                    "/aleogr:project-plan again")
RECORD_OTHER_HOW = ("the DNS record of %s is not the one the tooling makes (%s): look at the "
                    "record of that name in the DNS zone %s, in Cloudflare's dashboard, and "
                    "remove or change it by hand, then run /aleogr:project-plan again")
GO_HOW = ("install Go (https://go.dev/doc/install), or run from Cloud Shell, which has it; "
          "then run /aleogr:project-plan again")
LOGIN_HOW = ("prepare the login of the organization: /aleogr:platform-plan shows what it makes "
             "and what it costs; then run /aleogr:project-plan again")
SHARED_HOW = ("the database of %s needs the shared platform: /aleogr:platform-plan shows what "
              "it makes and what it costs; then run /aleogr:project-plan")
TOO_LONG_HOW = ("the name of the component %s is too long for a database user in the GCP "
                "project of dev (its user would have %d characters; PostgreSQL allows 63): "
                "choose a shorter component name, then run /aleogr:project-plan again")
OTHER_REGION_HOW = ("the image repository %s exists in %s and not in the declared region %s: "
                    "delete or move it by hand, then run /aleogr:project-plan again")
NOT_DOCKER_HOW = ("the repository %s in %s is not a Docker repository (its format is %s) and "
                  "a format never changes: remove it by hand, then run /aleogr:project-plan "
                  "again")

# Actions
NONE = "none"
PREPARE_PLATFORM = "prepare the platform"
OWNER_ACTIONS = ("merge it", "fix the folder", "fix by hand", "prepare the login",
                 PREPARE_PLATFORM)
WRITE_ACTIONS = ("create", "update", "send", "propose", "generate", "repair", "enable",
                 "configure", "grant", "set", "remove", "close")

# States of the rows that a case replaces
FOLLOWS_CREATION = "follows the creation"
NOT_CHECKED_MERGE = "not checked until the change is merged"
NOT_CHECKED_SENT = "not checked until the declaration is sent"
FOLLOWS_ENVIRONMENT = "follows the environment"
FOLLOWS_APIS = "follows the apis"
FOLLOWS_SERVICES = "follows the services"
ADDRESSES_FOLLOW = "not checked until the services exist"
WAITS_FOR_KEY = "waits for the DNS key"
# The states of one address (a host), the most urgent first: the row shows the first one
# that a host has, with its hosts.
ATTENTION = "needs attention"
MISSING = "missing"
CERTIFICATE = "waiting for the certificate"
AS_DECLARED = "as declared"
ADDRESS_STATES = (ATTENTION, MISSING, CERTIFICATE, AS_DECLARED)
ADDRESS_ACTIONS = {ATTENTION: "fix by hand", MISSING: "create", CERTIFICATE: "none",
                   AS_DECLARED: "none"}
# What gcp_address-describe and cloudflare_record-describe say of a host, and the words
# of a record that is not the tooling's (anything else they answer is a failed read).
MAPPING_STATES = ("missing", "ready", "waiting", "refused", "other")
RECORD_STATES = ("missing", "ready", "other")
RECORD_DIFFERENCES = ("several", "name", "type", "content", "proxied", "comment", "owner")
KEY_NOT_READY = ("not stored", "refused")
# What the two removing skills say of a piece in mode=plan, and the three classes of a
# host that is no longer declared (stage 6.1a).
REMOVAL_PIECES = ("absent", "removable", "blocked")
# What gcp_deploy-remove says in mode=plan of a component, of its service and of its
# account (stage 6.1b); a component whose addresses were not read.
COMPONENT_STATES = ("failed", "blocked", "removed", "removable", "unchanged")
SERVICE_PIECES = ("absent", "removable", "blocked", "removed", "failed", None)
ACCOUNT_PIECES = ("absent", "removable", "kept", "kept-database", "removed", "failed", None)
HOSTS_UNREAD = "hosts unread"
# The words of gcp_deploy-describe's differences that the security pass closes: a
# service with any of them is open or in between.
OPEN_WORDS = ("public", "open", "login")
REMOVABLE, BLOCKED, UNREAD = "removable", "blocked", "unread"
REMOVAL_BATCH = 5  # the hosts one call of a removing skill takes, at most
# How the read of the records marked with the project ended (Reads.listed_records_state).
RECORDS_READ, RECORDS_KEY, RECORDS_PLUGIN, RECORDS_FAILED = "read", "key", "plugin", "failed"
_HOST = re.compile(aleogr_common.HOST_RE)
_RECORD_TYPE = re.compile(r"[A-Z][A-Z0-9]{0,15}")
SHARED_PLATFORM = "needs the shared platform"
TOO_LONG = "user name too long"
NEEDS_GO = "needs Go on this machine"
POSTGRES_NAME_LIMIT = 63


class Failure(object):
    """A step that ended the plan with failed: the sentence of the answer and the one
    pending item."""

    def __init__(self, sentence, item, how, called=False):
        self.sentence = sentence
        self.item = item
        self.how = how
        # The plan ended on a failed read of a skill it invoked (its sentence is that
        # skill's), or on a command of another suite (PluginVersion).
        self.called = called


def pending_item(item, how):
    return {"item": item, "reason": "manual", "how": how}


# ---------------------------------------------------------------------------
# The declaration's rules (step 1)

_TOP_KEYS = ("$schema", "version", "name", "repo", "components", "cloud", "environments",
             "notes")
_REPO_KEYS = ("provider", "owner", "name", "visibility", "description", "topics", "settings")
SETTINGS_KEYS = ("mergeCommit", "squash", "rebase", "deleteBranchOnMerge", "issues", "wiki",
                 "projects")
_COMPONENT_KEYS = ("name", "stack", "path", "version", "database", "address", "public")
# The values of a component's `address`: the project's own address, or one of its own.
ADDRESS_VALUES = ("project", "component")
_CLOUD_KEYS = ("provider", "region", "root")
_ENVIRONMENT_KEYS = ("tenants",)
# `hom` may also hold the version it runs (stage 6.3b): a full commit id, written only by
# project-promote.
_HOM_KEYS = ("tenants", "version")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
# The environments a declaration may hold, in the order the file writes them: `hom` only
# beside `dev`.
DECLARED_ENVIRONMENTS = ("dev", "hom")
# The environment that runs a promoted version (stage 6.3b).
PROMOTED = "hom"

_NAME = re.compile(r"^[a-z](?:[a-z0-9-]{0,12}[a-z0-9])?$")
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_TOPIC = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
_COMPONENT = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
_PATH_PART = re.compile(r"^[a-z0-9_][a-z0-9_.-]*$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+$")
# A tenant's name, and how many an environment may have (the shared module's rule: the
# guards of the two writes use the same pattern).
_TENANT = re.compile(aleogr_common.TENANT_RE)
MAX_TENANTS = aleogr_common.MAX_TENANTS
_REGION = re.compile(r"^[a-z]+-[a-z]+[0-9]+$")
_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_DESCRIPTION_REFUSED = ('"', "`", "$", "\\", "“", "”", "„")
_RESERVED_COMPONENTS = ("changes", "ci", "true", "false", "null", "yes", "no", "on", "off")


class Invalid(Exception):
    """The declaration breaks a rule: the problem, as a phrase."""


def _is_bool(v):
    return isinstance(v, bool)


def _is_str(v):
    return isinstance(v, str)


def version_tuple(v):
    """`major.minor` as (major, minor) numbers, or None."""
    if not isinstance(v, str) or not _VERSION.match(v):
        return None
    major, minor = v.split(".")
    return int(major), int(minor)


def _unknown_keys(obj, allowed, where):
    for k in obj:
        if k not in allowed:
            raise Invalid("%s has the unknown key %s" % (where, k))


def _required(obj, keys, where):
    for k in keys:
        if k not in obj:
            raise Invalid("%s lacks the key %s" % (where, k))


def _path_problem(path):
    if not isinstance(path, str) or path == "":
        return "is not a non-empty string"
    parts = path.split("/")
    for part in parts:
        if part == "":
            return "has an empty part (it must not start or end with / or hold //)"
        if part in (".", ".."):
            return "has the part %s" % part
        if not _PATH_PART.match(part):
            return ("has the part %s, which must use only a-z, 0-9, -, _ and ., and not "
                    "start with - or ." % part)
        if part.endswith("."):
            return "has the part %s, which ends with ." % part
    return None


def check_declaration(data, min_version=None):
    """Raise Invalid with the first problem of `data` (the parsed file), by the rules of
    "The declaration's rules". `min_version` is stacks.go.database.minVersion of the
    defaults, needed only when a component has "database": true (it is a callable that
    returns the value or raises Invalid... see validate_declaration)."""
    if not isinstance(data, dict):
        raise Invalid("the file is not a JSON object")
    _unknown_keys(data, _TOP_KEYS, "the top level")
    _required(data, ("version", "name", "repo"), "the top level")
    if "$schema" in data and not _is_str(data["$schema"]):
        raise Invalid("$schema is not a string")
    v = data["version"]
    if _is_bool(v) or not isinstance(v, (int, float)) or v != 1:
        raise Invalid("version is not the number 1")
    name = data["name"]
    if not _is_str(name) or not _NAME.match(name):
        raise Invalid("name must have 1 to 14 characters of a-z, 0-9 and -, start with a "
                      "letter and not end with -")
    if name in ("test", "shared") or name.startswith("test-"):
        raise Invalid("name %s is reserved (test, shared and test-... are for tests and the "
                      "shared platform)" % name)
    repo = data["repo"]
    if not isinstance(repo, dict):
        raise Invalid("repo is not an object")
    _unknown_keys(repo, _REPO_KEYS, "repo")
    _required(repo, ("provider", "owner", "name", "visibility", "description", "settings"),
              "repo")
    if repo["provider"] != "github":
        raise Invalid("repo.provider must be github")
    if not _is_str(repo["owner"]) or not _OWNER.match(repo["owner"]):
        raise Invalid("repo.owner must have 1 to 39 characters of A-Z, a-z, 0-9 and -, and "
                      "not start or end with -")
    rname = repo["name"]
    if not _is_str(rname) or not _REPO_NAME.match(rname) or rname in (".", ".."):
        raise Invalid("repo.name must have 1 to 100 characters of A-Z, a-z, 0-9, ., _ and -, "
                      "and not be . or ..")
    if repo["visibility"] not in ("public", "private") or not _is_str(repo["visibility"]):
        raise Invalid("repo.visibility must be public or private")
    d = repo["description"]
    if (not _is_str(d) or not 1 <= len(d) <= 350 or "\n" in d or "\r" in d
            or " " in d or " " in d or any(c in d for c in _DESCRIPTION_REFUSED)):
        raise Invalid("repo.description must have 1 to 350 characters, no line break and "
                      "none of \" ` $ \\ “ ” „")
    if "topics" in repo:
        topics = repo["topics"]
        if not isinstance(topics, list) or not all(_is_str(t) for t in topics):
            raise Invalid("repo.topics is not a list of strings")
        if len(set(topics)) != len(topics):
            raise Invalid("repo.topics has a repeated item")
        for t in topics:
            if not _TOPIC.match(t):
                raise Invalid("the topic %s must have 1 to 50 characters of a-z, 0-9 and -, "
                              "and start with a letter or a digit" % t)
        if "aleogr-%s" % name in topics:
            raise Invalid("repo.topics holds aleogr-%s, which is derived, not typed" % name)
    settings = repo["settings"]
    if not isinstance(settings, dict):
        raise Invalid("repo.settings is not an object")
    _unknown_keys(settings, SETTINGS_KEYS, "repo.settings")
    _required(settings, SETTINGS_KEYS, "repo.settings")
    for k in SETTINGS_KEYS:
        if not _is_bool(settings[k]):
            raise Invalid("repo.settings.%s is not a JSON boolean" % k)
    if not (settings["mergeCommit"] or settings["squash"] or settings["rebase"]):
        raise Invalid("repo.settings has none of mergeCommit, squash and rebase true")

    components = data.get("components", [])
    if not isinstance(components, list):
        raise Invalid("components is not a list")
    names, paths = [], []
    database_any = False
    project_address = None
    for i, c in enumerate(components):
        where = "components[%d]" % i
        if not isinstance(c, dict):
            raise Invalid("%s is not an object" % where)
        _unknown_keys(c, _COMPONENT_KEYS, where)
        _required(c, ("name", "stack", "path", "version"), where)
        cname = c["name"]
        if not _is_str(cname) or not _COMPONENT.match(cname):
            raise Invalid("the name of %s must have 1 to 20 characters of a-z, 0-9 and -, "
                          "starting with a letter" % where)
        if cname in _RESERVED_COMPONENTS or cname.startswith("deploy-"):
            raise Invalid("the component name %s is reserved" % cname)
        if cname in names:
            raise Invalid("two components are named %s" % cname)
        names.append(cname)
        if c["stack"] != "go":
            raise Invalid("the stack of the component %s must be go" % cname)
        why = _path_problem(c["path"])
        if why:
            raise Invalid("the path of the component %s %s" % (cname, why))
        path = c["path"]
        for other in paths:
            if path == other:
                raise Invalid("two components have the path %s" % path)
            if path.startswith(other + "/") or other.startswith(path + "/"):
                raise Invalid("the path %s is inside another component's path" %
                              (path if path.startswith(other + "/") else other))
        paths.append(path)
        vt = version_tuple(c["version"])
        if vt is None:
            raise Invalid("the version of the component %s must be major.minor, such as "
                          "1.27" % cname)
        if vt < (1, 22):
            raise Invalid("the version of the component %s is earlier than 1.22, which the Go "
                          "starting point's routes need" % cname)
        if "database" in c:
            if not _is_bool(c["database"]):
                raise Invalid("the database of the component %s is not a JSON boolean"
                              % cname)
            if c["database"]:
                database_any = True
                if "cloud" not in data or "environments" not in data:
                    raise Invalid("the component %s uses the database, which needs cloud "
                                  "and environments" % cname)
                minimum = min_version() if callable(min_version) else min_version
                if vt < version_tuple(minimum):
                    raise Invalid("the component %s uses the database, which needs Go %s or "
                                  "later" % (cname, minimum))
        if "address" in c:
            address = c["address"]
            if not _is_str(address) or address not in ADDRESS_VALUES:
                raise Invalid("the address of the component %s must be project or component"
                              % cname)
            if "cloud" not in data or "environments" not in data:
                raise Invalid("the component %s has an address, which needs cloud and "
                              "environments" % cname)
            if address == "project":
                if project_address is not None:
                    raise Invalid("the components %s and %s both have the address project: "
                                  "at most one component has it" % (project_address, cname))
                project_address = cname
        if "public" in c:
            if not _is_bool(c["public"]):
                raise Invalid("the key public of the component %s is not a JSON boolean" % cname)
            if c["public"] and ("cloud" not in data or "environments" not in data):
                raise Invalid("the component %s is public, which needs cloud and "
                              "environments" % cname)

    if "cloud" in data:
        cloud = data["cloud"]
        if not isinstance(cloud, dict):
            raise Invalid("cloud is not an object")
        _unknown_keys(cloud, _CLOUD_KEYS, "cloud")
        _required(cloud, ("provider", "region"), "cloud")
        if cloud["provider"] != "gcp":
            raise Invalid("cloud.provider must be gcp")
        if not _is_str(cloud["region"]) or not _REGION.match(cloud["region"]):
            raise Invalid("cloud.region must be a GCP region name such as us-central1")
        if "root" in cloud and cloud["root"] != "tst":
            raise Invalid("cloud.root must be tst")
    if "environments" in data:
        envs = data["environments"]
        if not isinstance(envs, dict) or not envs:
            raise Invalid("environments must be an object with at least one key")
        _unknown_keys(envs, DECLARED_ENVIRONMENTS, "environments")
        if "hom" in envs and "dev" not in envs:
            raise Invalid("environments.hom needs environments.dev")
        if list(envs) != [e for e in DECLARED_ENVIRONMENTS if e in envs]:
            raise Invalid("environments must have dev before hom")
        for ename in envs:
            _check_environment(ename, envs[ename], project_address)
        if "cloud" not in data:
            raise Invalid("environments needs cloud")
        if len(name) < 3:
            raise Invalid("name must have at least three characters with environments")
        for cname in names:
            if cname.endswith("-"):
                raise Invalid("the component name %s ends with -" % cname)
            service = "%s-%s" % (name, cname)
            if not 6 <= len(service) <= 30:
                raise Invalid("the service name %s must have 6 to 30 characters" % service)
    if "notes" in data and not _is_str(data["notes"]):
        raise Invalid("notes is not a string")
    return database_any


def _check_environment(ename, env, project_address):
    """One environment: an empty object, or one with `tenants`, a list of one to
    MAX_TENANTS names, each once, each by the rule of a tenant's name; tenants need a
    component with the address project (`project_address`: its name, or None). `hom`
    may also hold `version`, a full commit id (40 characters of 0-9 and a-f); `dev`
    may not."""
    where = "environments.%s" % ename
    if not isinstance(env, dict):
        raise Invalid("%s must be an object, empty or with tenants" % where)
    _unknown_keys(env, _HOM_KEYS if ename == "hom" else _ENVIRONMENT_KEYS, where)
    if "version" in env and (not _is_str(env["version"])
                             or not _COMMIT.fullmatch(env["version"])):
        raise Invalid("%s.version must be a full commit id of 40 characters of 0-9 and a-f"
                      % where)
    if "tenants" not in env:
        return
    tenants = env["tenants"]
    if not isinstance(tenants, list) or not tenants:
        raise Invalid("%s.tenants must be a list of at least one name (an empty list is "
                      "not written)" % where)
    seen = []
    for t in tenants:
        if not _is_str(t) or not _TENANT.fullmatch(t):
            raise Invalid("a tenant of %s must have 1 to 30 characters of a-z and 0-9, "
                          "starting with a letter, with no -" % where)
        if t in seen:
            raise Invalid("the tenant %s is twice in %s" % (t, where))
        seen.append(t)
    if len(tenants) > MAX_TENANTS:
        raise Invalid("%s has more than %d tenants" % (where, MAX_TENANTS))
    if project_address is None:
        raise Invalid("%s has tenants, which need a component with the address project"
                      % where)


def tenants(declaration, environment):
    """The tenants declared in `environment`, in the order they were added ([] when it
    has none, or the declaration has no such environment)."""
    data = declaration.data if isinstance(declaration, Declaration) else declaration
    env = (data.get("environments") or {}).get(environment)
    found = env.get("tenants") if isinstance(env, dict) else None
    return list(found) if isinstance(found, list) else []


def project_address_component(declaration):
    """The name of the component that has `"address": "project"`, or None."""
    data = declaration.data if isinstance(declaration, Declaration) else declaration
    for c in data.get("components", []):
        if c.get("address") == "project":
            return c["name"]
    return None


def tenant_host(tenant, project, environment, domain):
    """A tenant's address: <tenant>.<project>-<environment>.<domain>, one label before
    the project's own address."""
    return "%s.%s" % (tenant, host(project, None, "project", environment, domain))


def host(project, component, address, environment, domain):
    """The address of a component in an environment, by its declared `address`:
    "project" gives <project>-<environment>.<domain>, "component" gives
    <project>-<component>-<environment>.<domain>. The host is never declared: it is
    always derived here."""
    if address == "project":
        return "%s-%s.%s" % (project, environment, domain)
    if address == "component":
        return "%s-%s-%s.%s" % (project, component, environment, domain)
    raise ValueError("not an address: %r" % (address,))


def declared_hosts(declaration, environment, domain):
    """[(component, host, service)] of the components that declare an `address`, in the
    declaration's order (the order of its `components`; the canonical file has them
    sorted by name), then of the environment's tenants, in the order they were added:
    a tenant's host is <tenant>.<project>-<environment>.<domain>, and its component and
    service are those of the component that has `"address": "project"` (which tenant a
    host is: tenant_hosts). `declaration` is the parsed, valid file (or a Declaration);
    `domain` is `domain` of defaults.json; the service is <project>-<component>, the
    component's Cloud Run service. A declaration with no address gives the empty list."""
    data = declaration.data if isinstance(declaration, Declaration) else declaration
    project = data["name"]
    out = []
    for c in data.get("components", []):
        if c.get("address") in ADDRESS_VALUES:
            out.append((c["name"], host(project, c["name"], c["address"], environment, domain),
                        "%s-%s" % (project, c["name"])))
    holder = project_address_component(data)
    if holder is not None:
        for t in tenants(data, environment):
            out.append((holder, tenant_host(t, project, environment, domain),
                        "%s-%s" % (project, holder)))
    return out


def tenant_hosts(declaration, domain):
    """{host: (environment, tenant)} of every tenant's address in the declaration, in
    the order of declared_hosts for each environment: which of the hosts
    declared_hosts gives is a tenant's, and whose. A host that is not a key is a
    component's. `declaration` and `domain` as in declared_hosts. Empty when no
    environment has tenants, or no component has the address project."""
    data = declaration.data if isinstance(declaration, Declaration) else declaration
    out = {}
    if project_address_component(data) is None:
        return out
    for environment in (data.get("environments") or {}):
        for t in tenants(data, environment):
            out[tenant_host(t, data["name"], environment, domain)] = (environment, t)
    return out


def has_address(data):
    """Whether the parsed declaration (valid or not) gives a component an `address`."""
    components = data.get("components") if isinstance(data, dict) else None
    return any(isinstance(c, dict) and "address" in c
               for c in (components if isinstance(components, list) else []))


def suite_commands(data):
    """The commands asked `--suite` before the first read: the DNS plugin's joins the
    others only for a declaration with an address."""
    return SUITE_COMMANDS + (ADDRESS_COMMANDS if has_address(data) else ())


def required_commands(data):
    """The commands that must be installed before the first read: the DNS plugin's, for
    a declaration with an address (every other command's absence is said where the run
    first needs it)."""
    return ADDRESS_COMMANDS if has_address(data) else ()


def addresses_argument(hosts):
    """`<host>=<service>[,...]`: the argument `addresses` of the address skills."""
    return ",".join("%s=%s" % (h, s) for _c, h, s in hosts)


def _reject_constant(word):
    raise ValueError("not JSON: %s" % word)


def parse_json(text):
    """json.loads, refusing NaN and Infinity (they are not JSON)."""
    return json.loads(text, parse_constant=_reject_constant)


# ---------------------------------------------------------------------------
# The declaration, with the values the steps use


class Declaration(object):
    def __init__(self, data):
        self.data = data
        self.name = data["name"]
        repo = data["repo"]
        self.owner = repo["owner"]
        self.repo_name = repo["name"]
        self.full = "%s/%s" % (self.owner, self.repo_name)
        self.visibility = repo["visibility"]
        self.description = repo["description"]
        self.topics = list(repo.get("topics", []))
        self.settings = repo["settings"]
        self.components = sorted(data.get("components", []), key=lambda c: c["name"])
        self.environments = "environments" in data
        self.cloud = data.get("cloud")
        self.region = self.cloud["region"] if self.cloud else None

    @property
    def declared_topics(self):
        out = ["aleogr-%s" % self.name]
        for t in self.topics:
            if t not in out:
                out.append(t)
        return out

    @property
    def names(self):
        return [c["name"] for c in self.components]

    @property
    def environment_names(self):
        """The declared environments, in the file's order (dev first); [] without
        `environments`."""
        return list(self.data.get("environments") or {})

    @property
    def database_components(self):
        return [c for c in self.components if c.get("database") is True]

    @property
    def database_names(self):
        return [c["name"] for c in self.database_components]

    @property
    def address_names(self):
        return [c["name"] for c in self.components if c.get("address") in ADDRESS_VALUES]

    @property
    def public_names(self):
        """The components declared public (`"public": true`), sorted by name."""
        return [c["name"] for c in self.components if c.get("public") is True]

    @property
    def addresses(self):
        """{component: its declared `address`}."""
        return dict((c["name"], c["address"]) for c in self.components
                    if c.get("address") in ADDRESS_VALUES)

    def version_of(self, environment):
        """The commit `environment` is declared to run (`environments.<environment>.version`,
        only `hom` has one), or None when it has none or is not declared."""
        env = (self.data.get("environments") or {}).get(environment)
        version = env.get("version") if isinstance(env, dict) else None
        return version if isinstance(version, str) else None

    def database(self, environment):
        """<database>: <name>_<environment> with every - written _."""
        return "%s_%s" % (self.name.replace("-", "_"), environment)

    def module(self, component):
        return "github.com/%s/%s/%s" % (self.owner, self.repo_name, component["path"])

    def components_arg(self):
        return ",".join("%s:%s:%s:%s" % (c["name"], c["path"], c["stack"], c["version"])
                        for c in self.components)

    def tooling_paths(self):
        paths = [DECLARATION, LOCAL_CI]
        for c in self.components:
            p = c["path"]
            paths += ["%s/go.mod" % p, "%s/main.go" % p, "%s/main_test.go" % p]
            if c.get("database") is True:
                paths += ["%s/go.sum" % p, "%s/db.go" % p, "%s/db_test.go" % p]
            if self.environments:
                paths.append("%s/Dockerfile" % p)
        return paths

    def user(self, component_name, project_id):
        """The database user of a component's service account (never printed)."""
        return "%s-%s@%s.iam" % (self.name, component_name, project_id)

    def account(self, component_name, project_id):
        return "%s-%s@%s.iam.gserviceaccount.com" % (self.name, component_name, project_id)


def database_settings(project, components, shared_project_id, region, instance, project_id,
                      environment="dev"):
    """The database's settings: the `env` argument of the service skills, the one rule
    project-plan (step 13) and project-apply (sub-step 12a, step e) both use.

    A component <c> that uses the database gets exactly three settings on its service:
    DB_INSTANCE=<shared project id>:<region>:<instance> (the shared instance's connection
    name), DB_NAME=<project>_<environment> with every `-` of the project's name written
    `_` (`demo_dev`; `my-app` gives `my_app_dev`), and DB_USER=<project>-<c>@<project
    id>.iam (the database user of the component's service account). They are written
    `<c>:DB_INSTANCE=...;<c>:DB_NAME=...;<c>:DB_USER=...` for each such component, the
    components sorted by name, all joined by `;`; a component that does not use the
    database gets none, and no other setting is given."""
    database = "%s_%s" % (project.replace("-", "_"), environment)
    entries = []
    for c in sorted(components):
        entries += ["%s:DB_INSTANCE=%s:%s:%s" % (c, shared_project_id, region, instance),
                    "%s:DB_NAME=%s" % (c, database),
                    "%s:DB_USER=%s-%s@%s.iam" % (c, project, c, project_id)]
    return ";".join(entries)


# ---------------------------------------------------------------------------
# The defaults


class Defaults(object):
    """defaults.json of this plugin, read once; get() raises Invalid naming what is
    missing."""

    def __init__(self, path):
        self.path = path
        self._data = None
        self._read = False

    def _load(self):
        if not self._read:
            self._read = True
            try:
                with open(self.path, encoding="utf-8") as f:
                    self._data = parse_json(f.read())
            except (OSError, ValueError, UnicodeDecodeError):
                self._data = None
        if not isinstance(self._data, dict):
            raise Invalid("defaults.json of the plugin aleogr could not be read")
        return self._data

    def get(self, dotted, kind):
        v = self._load()
        for part in dotted.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        ok = {
            "str": lambda x: isinstance(x, str) and x != "",
            "list": lambda x: isinstance(x, list) and all(isinstance(i, str) for i in x),
            "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
            "scalar": lambda x: (isinstance(x, (int, float, str)) and not isinstance(x, bool)
                                 and x != ""),
            "version": lambda x: version_tuple(x) is not None,
        }[kind](v)
        if not ok:
            raise Invalid("defaults.json of the plugin aleogr has no %s" % dotted)
        return v


def _scalar_text(v):
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


# ---------------------------------------------------------------------------
# Reading: steps 1 to 16


# What a Reads holds once per project (stage 6.3a): the declaration and the values, the
# tools, the repository and its copy, the pull request, go_setup, ci.yml (step 15, dev's
# alone) and the second read of the protection (step 16). A fork (Reads.fork) shares
# these by name, and only these: everything else is read per environment and starts
# empty in a fork.
PROJECT_FIELDS = (
    "args", "again", "decl", "values", "gh", "gcloud", "go", "local_ci_first",
    "local_ci_exists", "describe", "describe_checks", "describe2", "checkout",
    "repository_environments", "repository_database_components", "repository_addresses",
    "repository_public", "repository_components", "pull_request", "go_setup",
    "folder_removes", "copy_hosts", "settings_file", "ci", "deploy_list",
    "ci_default_branch", "promotion")


class Reads(object):
    """Everything the plan read, and the Failure that ended it (or None).

    One Reads per environment (stage 6.3a): `env` names it, `dev` by default. The plan's
    own Reads is dev's; `others` holds a fork for each other declared environment, in
    order (fork, view). A fork reads and writes the fields of PROJECT_FIELDS through the
    Reads it was made from (a write of one from a fork is refused), and holds its own of
    every other."""

    def __init__(self, args, env="dev"):
        self.args = dict(args)
        self.again = None
        self.decl = None  # Declaration
        self.values = {}  # the defaults' values the steps pass
        self.gh = None  # tools-check command=gh (a tools_check.Check)
        self.gcloud = None
        self.go = None  # tools-check command=go, when step 8 invoked it
        self.local_ci_first = None  # the first line of the local ci.yml (step 3)
        self.local_ci_exists = False
        self.describe = None  # step 4
        self.describe_checks = None  # "ci" or None: the checks step 4 passed
        self.describe2 = None  # step 16
        self.checkout = None  # step 5
        self.repository_environments = None
        self.repository_database_components = None
        self.repository_addresses = None  # {component: address} of the repository's copy
        # The components the repository's copy declares public (None: the copy could
        # not be read).
        self.repository_public = None
        # The components of the repository's copy, each {name, path, version, database,
        # public} (None: the copy could not be read).
        self.repository_components = None
        self.pull_request = None  # step 6
        self.go_setup = []  # step 8: (component, result)
        # The hosts that the repository's copy declares and the folder's declaration
        # no longer does (None: not known).
        self.folder_removes = None
        # The domain of those hosts, and {component: [host]} of the repository's copy
        # (folder_removes), for the components the folder no longer has.
        self.copy_hosts = {}
        # .claude/settings.json in this folder (settings_file_state); as declared until
        # the folder is read.
        self.settings_file = SETTINGS_AS_DECLARED
        self.ci = None  # step 15
        self.deploy_list = None  # the deploy list of step 15
        self.ci_default_branch = None
        # Step 15 (stage 6.3b), when hom has a version: github_promotion-describe of that
        # commit (the components declared at it, each with its path then).
        self.promotion = None
        self.others = []  # the forks of the other declared environments, in order
        # Stage 6.3c: the forks of the environments taken out that read_taken_out found
        # (never the plan's own Reads, which reads dev taken out itself), in order.
        self.outs = []
        self._start(env)

    def _start(self, env):
        """The fields read per environment, empty."""
        self.env = env
        self.failure = None
        self.repository_tenants = None  # the tenants of env in the repository's copy
        self.environment = None  # step 9
        self.apis = None  # the APIs to enable (step 9)
        self.registry = None  # step 10
        self.identity = None  # step 11
        self.login = None  # step 12
        self.shared = None  # step 12a
        self.shared_project_id = None  # never printed
        self.deploy = None  # step 13
        self.deploy_env = False  # step 13 got env
        self.hosts = []  # [(component, host, service)] of the declared addresses
        self.mappings = None  # step 13b: gcp_address-describe
        self.address_shared = None  # step 13b: the shared project, when 12a did not read it
        self.dns_key = None  # step 13b: "ready", "not stored" or "refused"
        self.records = None  # step 13b: cloudflare_record-describe
        self.listed = None  # step 13c: gcp_address-list
        self.listed_records = None  # step 13c: cloudflare_record-list, when invoked
        self.listed_records_state = None  # RECORDS_READ, _KEY, _PLUGIN, _FAILED or None
        self.listed_domain = None  # step 13c: the domain of the records' zone
        # Step 13d (stage 6.1a), only when step 13c found a host no longer declared:
        # what the records' removal needs (the shared project's id, never printed, and
        # the secret's name), the domain of the hosts, and each removing skill's
        # answer in mode=plan, by batch: [(hosts, result)].
        self.listed_dns = None
        self.removal_domain = None
        self.removal_mappings = []
        self.removal_records = []
        # Step 13e (stage 6.1b), whenever step 13 ran: every Cloud Run service of the
        # GCP project of the environment (gcp_deploy-list); gcp_deploy-describe of the
        # tooling's services no longer declared; gcp_deploy-remove mode=plan of those
        # that may be removed, five a call: [(components, result)].
        self.services_listed = None
        self.undeclared_describe = None
        self.undeclared_removals = []
        # Step 13f (stage 6.1c-1), after 13e: what a component that used the database
        # leaves and its images. gcp-cloud-sql_access-remove mode=plan, five components
        # a call, part=roles then part=users: [(components, result)]; gcp_deploy-remove
        # mode=plan of the accounts left with no service: [(components, result)];
        # gcp-cloud-sql_database-remove mode=plan; gcp-artifact-registry_images-remove
        # list=yes, then mode=plan with the images it may remove.
        self.access_roles = []
        self.access_users = []
        self.account_removals = []
        self.database_removal = None
        self.images_listed = None
        self.images_removal = None
        # Stage 6.1c-2, an environment taken out (read_environment_out): MERGED when the
        # declaration counts as in the repository (the plan removes), PROPOSED when the
        # folder's change is not merged and the repository's copy has environments (the
        # plan only says and closes), None when its reads did not run.
        # gcp_deploy-describe of every service of the tooling's in the GCP project;
        # gcp_environment-remove mode=plan; github_variables-remove mode=plan.
        self.environment_out = None
        self.environment_services = None
        # The plan failed on a read made after the services' (the project's check, the
        # names of the secrets, and every read after read_environment_out, steps 15 and
        # 16): the open services are still named (environment_closes),
        # so that a confirmed project-apply closes them before it ends on the failure.
        self.closes_stand = False
        self.project_removal = None
        self.secrets_removal = None
        self.database = None  # step 13a
        self.instance = None  # step 13a, after a failed read of the instance
        self.secrets = None  # step 14

    def __getattr__(self, name):
        # Only for a name that is not the object's own: in a fork, a field of the project.
        main = self.__dict__.get("_main")
        if main is not None and name in PROJECT_FIELDS:
            return getattr(main, name)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        if name in PROJECT_FIELDS and self.__dict__.get("_main") is not None:
            raise AttributeError("a fork does not change what is read once per project: %s"
                                 % name)
        object.__setattr__(self, name, value)

    @property
    def main(self):
        """The Reads of the first environment: this one, or the one it was forked from."""
        return self.__dict__.get("_main") or self

    def fork(self, environment):
        """A new Reads for `environment`: the fields of PROJECT_FIELDS are this one's, and
        every field read per environment starts empty, but for what the project already
        says of it (its tenants in the repository's copy, its declared hosts)."""
        main = self.main
        f = Reads.__new__(Reads)
        object.__setattr__(f, "_main", main)
        f.others = []
        f.outs = []
        f._start(environment)
        if main.describe is not None and not main.exists:
            f.repository_tenants = []
        elif main.checkout is not None:
            f.repository_tenants = copy_tenants(main, environment)
        d = main.decl
        if d is not None and d.address_names and "domain" in main.values:
            f.hosts = declared_hosts(d, environment, main.values["domain"])
        return f

    def view(self, environment):
        """The Reads of a declared environment: the first one's is the plan's own, any
        other's is its fork, made the first time it is asked for."""
        main = self.main
        if environment == main.env:
            return main
        for f in main.others:
            if f.env == environment:
                return f
        f = main.fork(environment)
        main.others.append(f)
        return f

    # Shortcuts
    @property
    def exists(self):
        return bool(self.describe and _out(self.describe).get("exists") is True)

    @property
    def project_id(self):
        if self.environment is None:
            return None
        return _out(self.environment).get("projectId")


def _out(result):
    o = result.get("outputs") if isinstance(result, dict) else None
    return o if isinstance(o, dict) else {}


def _failed(result):
    return not isinstance(result, dict) or result.get("status") == "failed"


def cause(result):
    """The sentence a called skill gave for its failure, as it gave it."""
    lines = result.get("answer") if isinstance(result, dict) else None
    text = " ".join(l.strip() for l in (lines or []) if isinstance(l, str) and l.strip())
    if text:
        return text
    return "%s ended failed." % (result.get("action") if isinstance(result, dict) else "A skill")


def _how(sentence):
    return sentence[:-1] if sentence.endswith(".") else sentence


class Caller(object):
    """How gather() invokes the skills: call(command, skill, args) for another plugin's
    command, tools(command) for this plugin's tools-check. The command's Caller uses the
    context; a unit test gives its own."""

    def __init__(self, ctx):
        self.ctx = ctx

    def call(self, command, skill, args):
        return self.ctx.call(command, skill, args)

    def suites(self, commands, required=()):
        """Every command the plan can call, asked `--suite` before its first read
        (ctx.check_suites): PluginVersion on a command of another suite. Returns None,
        or the not-found failure of a command of `required` that is not installed."""
        return self.ctx.check_suites(commands, required=required)

    def tools(self, command):
        return TC.check(command, self.ctx.read)

    def cwd(self):
        return os.getcwd()

    def defaults_path(self):
        return self.ctx.plugin_path("defaults.json")


def _read_text(path):
    """(text, exists). A folder or a file that cannot be read counts as absent for ci.yml,
    as the Read tool cannot read it either."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(), True
    except FileNotFoundError:
        return None, False
    except (OSError, UnicodeDecodeError):
        return None, None


def settings_file_state(cwd):
    """The state of .claude/settings.json in the folder `cwd`: SETTINGS_MISSING (nothing
    is there), SETTINGS_AS_DECLARED (a JSON object whose key promptSuggestionEnabled is
    false), or SETTINGS_OTHER (anything else: not a file, not read, not JSON, not an
    object, the key absent or not false). Only a missing file is ever written."""
    path = os.path.join(cwd, SETTINGS_FILE)
    if not os.path.lexists(path):
        return SETTINGS_MISSING
    if os.path.islink(path) or not os.path.isfile(path):
        return SETTINGS_OTHER
    text, exists = _read_text(path)
    if text is None:
        return SETTINGS_MISSING if exists is False else SETTINGS_OTHER
    try:
        data = parse_json(text)
    except ValueError:
        return SETTINGS_OTHER
    if isinstance(data, dict) and data.get(SETTINGS_KEY) is False:
        return SETTINGS_AS_DECLARED
    return SETTINGS_OTHER


def proposed_paths(paths, settings_file):
    """The paths of a proposal: the tooling's, and the settings file unless the one in
    the folder is not the tooling's (it is then never sent by this tooling)."""
    return list(paths) + ([] if settings_file == SETTINGS_OTHER else [SETTINGS_FILE])


def validate_args(args):
    if "projectId" in args and not _PROJECT_ID.match(args["projectId"]):
        return ("projectId is not valid: it must have 6 to 30 characters of a-z, 0-9 and -, "
                "start with a letter and not end with -.")
    if "readCloud" in args and args["readCloud"] != "yes":
        return "readCloud is not valid: it must be yes."
    return None


def read_declaration(r, caller):
    """Step 1. Sets r.decl and r.values, or r.failure."""
    text, exists = _read_text(os.path.join(caller.cwd(), DECLARATION))
    if exists is False:
        r.failure = Failure(NO_DECLARATION, "declaration", NO_DECLARATION_HOW)
        return
    if text is None:
        r.failure = Failure("The declaration .aleogr/project.json could not be read.",
                            "declaration", "make .aleogr/project.json a readable file")
        return
    try:
        data = parse_json(text)
    except ValueError:
        r.failure = Failure("The declaration .aleogr/project.json is not valid JSON.",
                            "declaration", "fix .aleogr/project.json: it is not valid JSON")
        return
    defaults = Defaults(caller.defaults_path())

    def min_version():
        try:
            return defaults.get("stacks.go.database.minVersion", "version")
        except Invalid as e:
            raise _DefaultsProblem(str(e))
    try:
        check_declaration(data, min_version)
    except _DefaultsProblem as e:
        r.failure = Failure("%s." % _capital(str(e)), "defaults", str(e))
        return
    except Invalid as e:
        r.failure = Failure("The declaration .aleogr/project.json is not valid: %s." % e,
                            "declaration", "fix .aleogr/project.json: %s" % e)
        return
    d = Declaration(data)
    r.decl = d
    wanted = []
    if d.components:
        wanted.append(("workflows", "ci.workflowsRepository", "str"))
    if d.environments:
        wanted += [("services", "project.services", "list"),
                   ("keep", "project.registry.keep", "number"),
                   ("workflows", "ci.workflowsRepository", "str"),
                   ("deployWorkflow", "ci.deployWorkflow", "str")]
        if d.components:
            wanted += [("maxInstances", "project.deploy.maxInstances", "scalar"),
                       ("cpu", "project.deploy.cpu", "scalar"),
                       ("memory", "project.deploy.memory", "scalar"),
                       # Stage 6.1c-1: step 12a reads the shared project for every
                       # declaration with a component (a removal needs its id).
                       ("sharedProject", "platform.shared.project", "str"),
                       ("instance", "platform.database.instance", "str")]
    if environment_out(d) or taken_out_candidates(d):
        # Stage 6.1c-2: what the reads of an environment taken out pass (stage 6.3c:
        # also when one that is not declared may be read, hom beside a declared dev).
        wanted += [("services", "project.services", "list"),
                   ("maxInstances", "project.deploy.maxInstances", "scalar"),
                   ("cpu", "project.deploy.cpu", "scalar"),
                   ("memory", "project.deploy.memory", "scalar"),
                   ("sharedProject", "platform.shared.project", "str"),
                   ("instance", "platform.database.instance", "str")]
    if d.database_components:
        wanted += [("modules", "stacks.go.database.modules", "list"),
                   ("minVersion", "stacks.go.database.minVersion", "version"),
                   ("sharedProject", "platform.shared.project", "str"),
                   ("instance", "platform.database.instance", "str")]
    if d.address_names:
        wanted += [("domain", "domain", "str"),
                   ("dnsSecret", "platform.dns.secret", "str"),
                   ("sharedProject", "platform.shared.project", "str")]
    try:
        for key, dotted, kind in wanted:
            r.values[key] = defaults.get(dotted, kind)
    except Invalid as e:
        r.failure = Failure("%s." % _capital(str(e)), "defaults", str(e))
        r.decl = d
        return
    if d.address_names:
        r.hosts = declared_hosts(d, r.env, r.values["domain"])


class _DefaultsProblem(Exception):
    pass


def _capital(s):
    return s[:1].upper() + s[1:]


def _tool_failure(chk, item, again=None):
    """A tool that is not ready (tools-check): its fix, then the command the owner ran
    (`again`: the plan's own by default; the skill that invoked the plan passes its own,
    as the owner gave it)."""
    tool = chk.tool
    words = TC.STATE_WORDS[tool["state"]]
    return Failure("%s is %s: the fix is %s, then run %s again."
                   % (tool["name"], words, tool["fix"], again or PLAN_AGAIN), item,
                   tool["fix"])


def _call_failure(result, item):
    sentence = cause(result)
    return Failure(sentence, item, _how(sentence), called=True)


def copy_tenants(r, environment):
    """The tenants of `environment` in the repository's copy of the declaration, from
    what github_checkout-setup read: the folder's own when the copy is equal to it, []
    when there is no copy, None when the copy could not be read."""
    state = _out(r.checkout).get("state")
    if state == "equal":
        return tenants(r.decl, environment)
    if state in ("not-sent", "missing"):
        return []
    data = r.checkout.get("data") if isinstance(r.checkout, dict) else None
    copy = data.get("repositoryCopy") if isinstance(data, dict) else None
    if not isinstance(copy, dict) or not copy.get("json"):
        return None
    value = copy.get("value")
    envs = value.get("environments") if isinstance(value, dict) else None
    env = envs.get(environment) if isinstance(envs, dict) else None
    listed = env.get("tenants") if isinstance(env, dict) else None
    return [t for t in (listed if isinstance(listed, list) else []) if isinstance(t, str)]


def note_repository_copy(r):
    """Step 5's note of the repository's copy: its environments (its own keys, in its
    order) and its database components, from what github_checkout-setup read (its
    --json `data`); the tenants of r's environment (a fork holds its own)."""
    d = r.decl
    state = _out(r.checkout).get("state")
    if state == "equal":
        r.repository_environments = d.environment_names
        r.repository_database_components = list(d.database_names)
        r.repository_addresses = d.addresses
        r.repository_tenants = copy_tenants(r, r.env)
        r.repository_public = list(d.public_names)
        r.repository_components = [_copy_component(c) for c in d.components]
        return
    if state in ("not-sent", "missing"):
        r.repository_environments, r.repository_database_components = [], []
        r.repository_addresses = {}
        r.repository_tenants = []
        r.repository_public = []
        r.repository_components = []
        return
    data = r.checkout.get("data") if isinstance(r.checkout, dict) else None
    copy = data.get("repositoryCopy") if isinstance(data, dict) else None
    if not isinstance(copy, dict) or not copy.get("json"):
        r.repository_environments, r.repository_database_components = None, None
        r.repository_addresses = None
        r.repository_public = None
        r.repository_components = None
        return
    value = copy.get("value")
    envs = value.get("environments") if isinstance(value, dict) else None
    r.repository_environments = list(envs) if isinstance(envs, dict) else []
    comps = value.get("components") if isinstance(value, dict) else None
    r.repository_database_components = sorted(
        c["name"] for c in (comps if isinstance(comps, list) else [])
        if isinstance(c, dict) and c.get("database") is True and isinstance(c.get("name"),
                                                                            str))
    r.repository_addresses = dict(
        (c["name"], c["address"]) for c in (comps if isinstance(comps, list) else [])
        if isinstance(c, dict) and isinstance(c.get("name"), str)
        and isinstance(c.get("address"), str))
    r.repository_tenants = copy_tenants(r, r.env)
    r.repository_public = sorted(
        c["name"] for c in (comps if isinstance(comps, list) else [])
        if isinstance(c, dict) and c.get("public") is True and isinstance(c.get("name"),
                                                                          str))
    r.repository_components = sorted(
        (_copy_component(c) for c in (comps if isinstance(comps, list) else [])
         if isinstance(c, dict) and isinstance(c.get("name"), str)),
        key=lambda c: c["name"])


def _copy_component(c):
    """What the plan keeps of a component of the repository's copy: its name, path and
    version as the copy has them (None when one is not a string), and whether it uses
    the database and is declared public."""
    return {"name": c["name"],
            "path": c.get("path") if isinstance(c.get("path"), str) else None,
            "version": c.get("version") if isinstance(c.get("version"), str) else None,
            "database": c.get("database") is True, "public": c.get("public") is True}


def gather(args, caller, again=None):
    """Steps 1 to 16. Returns a Reads; r.failure is set when a step ended the plan.
    `again`: the command the owner ran, named by the sentence of a tool that is not
    ready (_tool_failure). A called command of another suite (PluginVersion) ends the
    plan at once with its sentence: nothing after it is read, and no row is decided
    from what was read before it."""
    r = Reads(args)
    r.again = again
    try:
        _gather(args, caller, r)
    except aleogr_common.PluginVersion as e:
        r.failure = Failure(e.sentence, "plugins", _how(e.sentence), called=True)
    return r


def _gather(args, caller, r):
    # Step 1
    read_declaration(r, caller)
    if r.failure:
        return r
    r.settings_file = settings_file_state(caller.cwd())
    problem = validate_args(args)
    if problem:
        r.failure = Failure(problem, "arguments", _how(problem))
        return r
    # The versions, before the first read (PluginVersion ends the plan, as in gather).
    # A declaration with an address needs the DNS plugin's command: when it is not
    # installed the plan ends here, with its fixed sentence, before the first read.
    absent = caller.suites(suite_commands(r.decl.data), required_commands(r.decl.data))
    if absent is not None:
        sentence = cause(absent)
        r.failure = Failure(sentence, "plugins", _how(sentence), called=True)
        return r
    d = r.decl

    # Step 2
    r.gh = caller.tools("gh")
    if not r.gh.ok:
        r.failure = _tool_failure(r.gh, "gh", r.again)
        return r
    if d.environments or environment_out(d):
        r.gcloud = caller.tools("gcloud")
        if not r.gcloud.ok:
            r.failure = _tool_failure(r.gcloud, "gcloud", r.again)
            return r

    # Step 3
    if d.components:
        text, exists = _read_text(os.path.join(caller.cwd(), LOCAL_CI))
        r.local_ci_exists = bool(exists) and text is not None
        if r.local_ci_exists:
            r.local_ci_first = text.splitlines()[0] if text.splitlines() else ""

    # Step 4
    r.describe_checks = "ci" if r.local_ci_exists else None
    a = {"owner": d.owner, "name": d.repo_name}
    if r.describe_checks:
        a["checks"] = "ci"
    r.describe = caller.call(GH, "github_repo-describe", a)
    if _failed(r.describe):
        r.failure = _call_failure(r.describe, "repository")
        return r
    if not r.exists:
        r.repository_environments, r.repository_database_components = [], []
        r.repository_addresses = {}
        r.repository_tenants = []
        r.repository_public = []
        r.repository_components = []
        return r

    # Step 5
    a = {"owner": d.owner, "name": d.repo_name, "mode": "plan"}
    if d.components:
        a["head"] = "check"
    r.checkout = caller.call(GH, "github_checkout-setup", a)
    if _failed(r.checkout):
        r.failure = _call_failure(r.checkout, "declaration")
        return r
    note_repository_copy(r)
    r.folder_removes = folder_removes(r, caller)

    # Step 6
    paths = proposed_paths(d.tooling_paths() if d.components else [DECLARATION],
                           r.settings_file)
    r.pull_request = caller.call(GH, "github_pull-request-open",
                                 {"owner": d.owner, "name": d.repo_name,
                                  "paths": ",".join(paths), "mode": "plan"})
    if _failed(r.pull_request):
        r.failure = _call_failure(r.pull_request, "declaration")
        return r

    # Step 7
    action = declaration_row(r)[2]
    out = environment_out_when(r)
    if not d.components:
        if d.environments and counts_in_repository(r):
            if not read_environments(r, caller):
                return r
        elif out:
            if not read_environment_out(r, caller, out):
                return r
        # Stage 6.3c: then each environment that is not declared (hom).
        read_taken_out(r, caller)
        return r
    if action not in ("propose", NONE):
        if out:
            # A change that is proposed or held: its open services are still closed.
            read_environment_out(r, caller, out)
        if not r.failure:
            read_taken_out(r, caller)
        return r

    # Step 8
    for c in d.components:
        a = {"component": c["name"], "path": c["path"], "version": c["version"],
             "module": d.module(c), "mode": "plan"}
        if d.environments:
            a["dockerfile"] = "yes"
        if c.get("database") is True:
            a["database"] = "yes"
            a["modules"] = ",".join(r.values["modules"])
            a["minVersion"] = r.values["minVersion"]
        result = caller.call(GO, "go_setup", a)
        if _failed(result):
            r.failure = _call_failure(result, c["name"])
            return r
        r.go_setup.append((c, result))
    if modules_to_add(r):
        r.go = caller.tools("go")

    if d.environments and counts_in_repository(r):
        if not read_environments(r, caller):
            return r
    elif out:
        if not read_environment_out(r, caller, out):
            return r
    # Stage 6.3c: after the declared environments, each one that is not declared (hom).
    if not read_taken_out(r, caller):
        return r

    # Step 15
    if not read_ci(r, caller):
        # Stage 6.1c-2: the services of an environment taken out were read, in a GCP
        # project that is the environment's: the open ones are still named.
        r.closes_stand = bool(r.environment_out)
        return r
    # Step 16
    expected = ci_expected(r)
    if action == NONE and (r.describe_checks == "ci") != expected:
        a = {"owner": d.owner, "name": d.repo_name}
        if expected:
            a["checks"] = "ci"
        r.describe2 = caller.call(GH, "github_repo-describe", a)
        if _failed(r.describe2):
            r.failure = _call_failure(r.describe2, "repository")
            r.closes_stand = bool(r.environment_out)
            return r
    return r


def modules_to_add(r):
    """The database components whose go_setup gave modules would-add."""
    return [c["name"] for c, res in r.go_setup
            if c.get("database") is True and _out(res).get("modules") == "would-add"]


def read_environments(r, caller):
    """Steps 9 to 14 in each declared environment, dev first (stage 6.3a): r's, then,
    when it did not end the plan, a fork's for each other one (Reads.view), in order.
    A failed read in a later environment fails the plan as one in dev does: its item is
    the row's name in that environment (row_name), and its sentence names it. False when
    the plan ended (r.failure is set)."""
    if not read_environment(r, caller):
        return False
    for environment in r.decl.environment_names:
        v = r.view(environment)
        if v is r:
            continue
        if not read_environment(v, caller):
            f = v.failure
            r.failure = Failure("In %s: %s" % (environment, f.sentence),
                                row_name(f.item, environment), f.how, called=f.called)
            return False
    return True


def project_id_environment(r):
    """The environment that the argument projectId is applied to: the one its id names
    (aleogr-<environment>-...) when it is declared, else the first one. Every other
    environment is found by its labels."""
    d = r.decl
    named = aleogr_common.environment_of(r.args.get("projectId"), d.name)
    return named if named in d.environment_names else r.main.env


def read_environment(r, caller):
    """Steps 9 to 14 in the environment r.env. False when one of them ended the plan
    (r.failure is set)."""
    d = r.decl
    # Step 9
    if "projectId" in r.args and project_id_environment(r) == r.env:
        a = {"projectId": r.args["projectId"]}
    else:
        a = {"project": d.name, "environment": r.env}
    r.environment = caller.call(CLOUD, "gcp_environment-describe", a)
    if _failed(r.environment):
        r.failure = _call_failure(r.environment, environment_item(r.env))
        return False
    env = _out(r.environment)
    if env.get("exists") is not True or env.get("billingLinked") is not True:
        return True
    wanted = list(r.values["services"])
    if d.database_components:
        wanted.append("sqladmin.googleapis.com")
    enabled = env.get("enabledServices") if isinstance(env.get("enabledServices"), list) else []
    r.apis = [s for s in wanted if s not in enabled]
    if r.apis:
        return True
    project_id = env.get("projectId")

    # Step 10
    r.registry = caller.call(REGISTRY, "gcp-artifact-registry_registry-describe",
                             {"projectId": project_id, "project": d.name, "region": d.region})
    if _failed(r.registry):
        r.failure = _call_failure(r.registry, "registry")
        return False

    # Step 11
    describe = _out(r.describe)
    r.identity = caller.call(CLOUD, "gcp_ci-identity-setup", {
        "projectId": project_id, "project": d.name,
        "repository": d.full,
        "repositoryId": _scalar_text(describe.get("id")),
        "ownerId": _scalar_text(describe.get("ownerId")),
        "branch": describe.get("defaultBranch"),
        "workflow": "%s/.github/workflows/%s" % (r.values["workflows"],
                                                 r.values["deployWorkflow"]),
        "mode": "plan"})
    if _failed(r.identity) and _out(r.identity).get("account") is None:
        r.failure = _call_failure(r.identity, "ci identity")
        return False
    if not d.components:
        return True

    # Step 12
    r.login = caller.call(CLOUD, "gcp_login-describe", {"projectId": project_id})
    login = _out(r.login)
    prepared = (not _failed(r.login)) and login.get("prepared") is True
    if not prepared:
        if (login.get("readable") is False and "the IAP API is off" in cause(r.login)
                and "iap.googleapis.com" in enabled):
            r.failure = Failure(in_environment(LOGIN_JUST_ENABLED, r.env), "services",
                                in_environment(LOGIN_JUST_ENABLED_HOW, r.env))
            return False
        # Step 13 is not run: go straight to step 14.
        return read_secrets(r, caller)

    # Step 12a: for every declaration with a component (stage 6.1c-1: a removal needs
    # the shared project's id). A failed read ends the plan here for a declaration with
    # a database component; for one without, it is kept, and ends the plan only where a
    # read needs the shared project (step 13b, step 13f), with the same sentence.
    if not too_long_users(r):
        rows_so_far = [environment_row(r), apis_row(r), registry_row(r), identity_row(r)]
        if all(row[2] == NONE for row in rows_so_far):
            r.shared = caller.call(CLOUD, "gcp_environment-describe",
                                   {"project": r.values["sharedProject"], "platform": "shared"})
            if _failed(r.shared) and d.database_components:
                r.failure = shared_failure(r.shared, "database")
                return False
            shared = _out(r.shared) if not _failed(r.shared) else {}
            services = shared.get("enabledServices")
            if (shared.get("exists") is True and isinstance(services, list)
                    and "sqladmin.googleapis.com" in services):
                r.shared_project_id = shared.get("projectId")

    # Step 13
    a = {"projectId": project_id, "project": d.name, "region": d.region,
         "components": ",".join(d.names),
         "maxInstances": _scalar_text(r.values["maxInstances"]),
         "cpu": _scalar_text(r.values["cpu"]), "memory": _scalar_text(r.values["memory"]),
         "ciAccount": _out(r.identity).get("account"), "environment": r.env}
    if r.shared_project_id and d.database_components:
        a["env"] = database_settings(d.name, d.database_names, r.shared_project_id,
                                     d.region, r.values["instance"], project_id, r.env)
        r.deploy_env = True
    if d.public_names:
        # Only for a declaration with a public component: for those the open shape is
        # the declared one, and the result says of each service whether it is open.
        a["public"] = ",".join(d.public_names)
    r.deploy = caller.call(CLOUD, "gcp_deploy-describe", a)
    if _failed(r.deploy):
        r.failure = _call_failure(r.deploy, "services")
        return False

    # Step 13b (the addresses' row is printed before the database's, and read before it)
    if not read_addresses(r, caller):
        return False
    # Step 13c (after the row's reads; it ends no plan)
    read_not_declared(r, caller)
    # Step 13d (only when 13c found a host no longer declared; it ends no plan)
    read_removals(r, caller)
    # Step 13e (stage 6.1b): every service of the GCP project, declared or not
    if not read_undeclared(r, caller, a):
        return False

    # Step 13a
    missing = _out(r.deploy).get("missing") or []
    if (r.shared_project_id and d.database_components and not any(n in missing for n in d.database_names)
            and services_row(r)[2] == NONE):
        accounts = ",".join(d.account(n, project_id) for n in d.database_names)
        r.database = caller.call(DB, "gcp-cloud-sql_database-describe", {
            "sharedProjectId": r.shared_project_id, "instance": r.values["instance"],
            "project": d.name, "environment": r.env, "accounts": accounts})
        if _failed(r.database):
            if _out(r.database).get("instanceState") is None:
                r.instance = caller.call(DB, "gcp-cloud-sql_instance-describe", {
                    "projectId": r.shared_project_id, "instance": r.values["instance"]})
                if _out(r.instance).get("exists") is False and not _failed(r.instance):
                    return read_secrets(r, caller)
            r.failure = _call_failure(r.database, "database")
            return False

    # Step 13f (stage 6.1c-1), after 13e and 13a: what a component that used the
    # database leaves, the database no longer used, and the images of the components no
    # longer declared
    if not read_leftovers(r, caller, a):
        return False

    # Step 14
    return read_secrets(r, caller)


def environment_out(d):
    """The mode `environment out` (stage 6.1c-2): the declaration has `cloud` and no
    `environments`. It is what project-declare environment=dev remove=yes leaves, and
    what a declaration written by hand with `cloud` alone is: the plan reads what is
    left of the environment dev and, when something is, proposes its removal."""
    return d is not None and bool(d.cloud) and not d.environments


def environment_out_when(r, environment=TAKEN_OUT):
    """Whether the reads of an environment taken out run, and as what: MERGED when the
    declaration counts as in the repository (counts_in_repository: readCloud's rule
    included), PROPOSED when the folder's declaration is a change that is not merged
    (proposed here, in an open pull request, or held by the folder) and the
    repository's copy has environments, None otherwise.

    Stage 6.3c, `environment` that is not dev (hom): None when it is declared or the
    declaration has no `cloud`, PROPOSED only when the repository's copy declares it
    and the change is proposed here or in an open pull request (never for a folder that
    needs attention), and otherwise the same rule."""
    d = r.decl
    if environment == TAKEN_OUT:
        if not environment_out(d):
            return None
        copied = bool(r.repository_environments)
    else:
        if d is None or not d.cloud or environment in d.environment_names:
            return None
        copied = environment in (r.repository_environments or [])
    if counts_in_repository(r):
        return MERGED
    # A folder that needs attention (another branch, a change of its own) says nothing
    # of hom: a branch older than hom's declaration is not a change that takes it out.
    held = ("propose", "merge it", "fix the folder") if environment == TAKEN_OUT \
        else ("propose", "merge it")
    if declaration_row(r)[2] in held and copied:
        return PROPOSED
    return None


def taken_out_candidates(d):
    """Stage 6.3c: the environments of DECLARED_ENVIRONMENTS, after dev, that a
    declaration with `cloud` does not declare, in order: each gets one read, step 9 by
    its labels (read_taken_out). dev taken out is the plan's own Reads (environment_out),
    never one of these."""
    if d is None or not d.cloud:
        return []
    return [e for e in DECLARED_ENVIRONMENTS
            if e != TAKEN_OUT and e not in d.environment_names]


def read_taken_out(r, caller):
    """Stage 6.3c, after the reads of the declared environments (or of dev taken out):
    each environment of taken_out_candidates whose reads are to run
    (environment_out_when) gets one read, gcp_environment-describe by its labels, on its
    own fork (Reads.fork, with no declared host: nothing is declared in it). Not found,
    or found with labels that are not its own: nothing more is read of it and nothing
    is said. Found: read_environment_out's reads, on the fork, and the fork joins
    r.outs. A failed read fails the plan with the item `environment <name>`, its
    sentence after `In <name>: `; the open services already read still stand (the
    fork's own rule, environment_closes), and so do those of dev taken out. False when
    the plan ended."""
    main = r.main
    for environment in taken_out_candidates(main.decl):
        when = environment_out_when(main, environment)
        if when is None:
            continue
        v = main.fork(environment)
        v.hosts = []
        ok = read_environment_out(v, caller, when)
        if v.environment_out is not None:
            main.outs.append(v)
        if not ok:
            f = v.failure
            main.failure = Failure("In %s: %s" % (environment, f.sentence),
                                   environment_item(environment), f.how, called=f.called)
            main.closes_stand = bool(main.environment_out)
            return False
    return True


def own_labels(r):
    """Whether step 9's answer reads the GCP project's labels as the project's and r's
    environment's (gcp_environment-describe's `labels`)."""
    labels = _out(r.environment).get("labels")
    return (isinstance(labels, dict) and labels.get("aleogr-project") == r.decl.name
            and labels.get("aleogr-environment") == r.env)


def read_environment_out(r, caller, when):
    """The reads of an environment taken out, instead of steps 9 to 14 (nothing is made
    in it: steps 10, 11, 12, 13, 13a and 14 are not run). Step 9, by the labels and
    never by `projectId`; then, the GCP project found, read_environment_ground; then,
    found or not, github_variables-remove mode=plan (the names of the repository's
    secrets). A failed read of the project, of the shared project, of the services, of
    the project's check or of the secrets ends the plan: nothing of an environment is
    proposed for removal on a read that failed. A failure of the project's check or of
    the secrets' read comes after the services were read, as does any failure of a
    later step of the plan (15, 16): the plan still names the open ones (`closes`, with
    `outputs.environment`), and nothing else. False when the plan ended.

    Every read is of r.env (stage 6.3c): dev's are today's, word for word. On a fork
    (an environment after dev, read_taken_out) a GCP project not found, or whose labels
    are not its own, ends the reads there (r.environment_out is then None): its secrets
    are read only with its GCP project, and by its own four names."""
    d = r.decl
    fork = r.main is not r
    r.environment_out = when
    r.environment = caller.call(CLOUD, "gcp_environment-describe",
                                {"project": d.name, "environment": r.env})
    exists = _out(r.environment).get("exists")
    if _failed(r.environment) or exists not in (True, False):
        r.failure = _call_failure(r.environment, environment_item(r.env))
        return False
    if fork and (not exists or not own_labels(r)):
        r.environment_out = None
        return True
    if exists and not read_environment_ground(r, caller):
        return False
    a = {"owner": d.owner, "name": d.repo_name}
    if r.env != TAKEN_OUT:
        a["environment"] = r.env
    a["mode"] = "plan"
    r.secrets_removal = caller.call(GH, "github_variables-remove", a)
    if secrets_left(r) is None:
        r.failure = _call_failure(r.secrets_removal, "ci secrets")
        r.closes_stand = True
        return False
    return True


def read_environment_ground(r, caller):
    """What is left of an environment taken out whose GCP project step 9 found, all
    read-only: step 12a (the shared project); steps 13c and 13d (no host is declared, so
    every mapping of the GCP project and every record of the project is `not
    declared`); gcp_deploy-list accounts=yes and, for the tooling's services,
    gcp_deploy-describe with no `public` (which are open); step 13f's reads of the
    database access of every account of the list and of every declared component
    (part=roles, part=users, then the database, by stage 6.1c-1's rules; no image is
    read: the images go with the project); then gcp_environment-remove mode=plan, the
    check of the project itself, with the tooling's list of APIs and
    sqladmin.googleapis.com. A GCP project whose id is not the environment's by the
    tooling's rule of names, or whose labels the check reads as not the declaration's,
    ends the plan: nothing found in it is proposed for removal. False when a read ended
    the plan. Every call names r.env (stage 6.3c), never another environment."""
    d = r.decl
    project_id = r.project_id
    item = environment_item(r.env)
    if aleogr_common.environment_of(project_id, d.name) != r.env:
        sentence = environment_other_id(r.env) % (d.name, d.name)
        r.failure = Failure(sentence, item, _how(sentence))
        return False
    # Step 12a
    r.shared = caller.call(CLOUD, "gcp_environment-describe",
                           {"project": r.values["sharedProject"], "platform": "shared"})
    if _failed(r.shared):
        r.failure = shared_failure(r.shared, item)
        return False
    shared = _out(r.shared)
    shared_id = shared.get("projectId") if shared.get("exists") is True else None
    services = shared.get("enabledServices")
    if shared_id and isinstance(services, list) and "sqladmin.googleapis.com" in services:
        r.shared_project_id = shared_id
    # Steps 13c and 13d
    read_not_declared(r, caller)
    read_removals(r, caller)
    # The services and the accounts
    result = caller.call(CLOUD, "gcp_deploy-list",
                         {"projectId": project_id, "project": d.name, "region": d.region,
                          "accounts": "yes"})
    r.services_listed = result if isinstance(result, dict) else {"status": "failed"}
    if listed_services(r) is None or listed_accounts(r) is None:
        r.failure = _call_failure(r.services_listed, "services")
        return False
    names = listed_tooling(r)
    if names:
        r.environment_services = caller.call(CLOUD, "gcp_deploy-describe", {
            "projectId": project_id, "project": d.name, "region": d.region,
            "components": ",".join(names),
            "maxInstances": _scalar_text(r.values["maxInstances"]),
            "cpu": _scalar_text(r.values["cpu"]), "memory": _scalar_text(r.values["memory"]),
            "ciAccount": "%s-ci@%s.iam.gserviceaccount.com" % (d.name, project_id),
            "environment": r.env})
        if _failed(r.environment_services):
            r.failure = _call_failure(r.environment_services, "services")
            return False
    # Step 13f, without the accounts' and the images' own reads
    look = access_components(r)
    if look and r.shared_project_id:
        base = {"sharedProjectId": r.shared_project_id, "instance": r.values["instance"],
                "project": d.name, "projectId": project_id, "environment": r.env}
        for batch in removal_batches(look):
            r.access_roles.append((batch, caller.call(
                DB, "gcp-cloud-sql_access-remove",
                dict(base, components=",".join(batch), part="roles", mode="plan"))))
        for batch in removal_batches(look):
            result = caller.call(DB, "gcp-cloud-sql_access-remove",
                                 dict(base, components=",".join(batch), part="users",
                                      mode="plan"))
            r.access_users.append((batch, result))
            if _out(result).get("instanceState") != "running":
                break
        state = instance_state_read(r)
        if state == "running" or (state == "stopped" and evidence(r)):
            r.database_removal = caller.call(DB, "gcp-cloud-sql_database-remove", {
                "sharedProjectId": r.shared_project_id, "instance": r.values["instance"],
                "project": d.name, "environment": r.env, "mode": "plan"})
    # The check of the GCP project itself
    wanted = list(r.values["services"])
    if "sqladmin.googleapis.com" not in wanted:
        wanted.append("sqladmin.googleapis.com")
    a = {"projectId": project_id, "project": d.name, "environment": r.env,
         "region": d.region, "services": ",".join(wanted)}
    if shared_id:
        a["sharedProjectId"] = shared_id
    a["mode"] = "plan"
    r.project_removal = caller.call(CLOUD, "gcp_environment-remove", a)
    if project_checked(r) is None:
        r.failure = _call_failure(r.project_removal, item)
        r.closes_stand = True
        return False
    if any(f["kind"] == "label" for f in project_checked(r)[1]):
        sentence = environment_other_labels(r.env) % (project_id, d.name)
        r.failure = Failure(sentence, item, _how(sentence))
        return False
    return True


def read_addresses(r, caller):
    """Step 13b: the two pieces of every declared address, both read-only and once each
    for all hosts: the mappings (gcp_address-describe), then the DNS records
    (cloudflare_record-describe, with the key kept in the shared project, found as the
    database's rows find it). Only when the row services has no action: every declared
    service exists and differs in nothing (its login is on and nobody is let in without
    it), so an address is never read, and never made, for a service the security pass
    has not closed. False when a read ended the plan."""
    d = r.decl
    if not r.hosts or services_row(r)[2] != NONE:
        return True
    names = [h for _c, h, _s in r.hosts]
    r.mappings = caller.call(CLOUD, "gcp_address-describe", {
        "projectId": r.project_id, "region": d.region, "project": d.name,
        "domain": r.values["domain"], "addresses": addresses_argument(r.hosts)})
    if _failed(r.mappings) or _host_states(_out(r.mappings).get("addresses"), names, "state",
                                           MAPPING_STATES) is None:
        r.failure = _call_failure(r.mappings, "addresses")
        return False
    shared = r.shared
    if shared is None:
        shared = r.address_shared = caller.call(
            CLOUD, "gcp_environment-describe",
            {"project": r.values["sharedProject"], "platform": "shared"})
    if _failed(shared):
        r.failure = shared_failure(shared, "addresses")
        return False
    shared_id = _out(shared).get("projectId")
    if _out(shared).get("exists") is not True or not shared_id:
        # No shared project: no secret holds the key.
        r.dns_key = KEY_NOT_READY[0]
        return True
    r.records = caller.call(DNS, "cloudflare_record-describe", {
        "projectId": shared_id, "secret": r.values["dnsSecret"],
        "domain": r.values["domain"], "project": d.name, "hosts": ",".join(names)})
    key = _out(r.records).get("key")
    if not _failed(r.records) and key in KEY_NOT_READY:
        r.dns_key = key
        return True
    if (_failed(r.records) or key != "ready"
            or _host_states(_out(r.records).get("hosts"), names, "record",
                            RECORD_STATES) is None):
        r.failure = _call_failure(r.records, "addresses")
        if shared_id in r.failure.sentence:
            r.failure = Failure(KEY_UNREADABLE, "addresses", _how(KEY_UNREADABLE), called=True)
        return False
    r.dns_key = "ready"
    return True


def shared_failure(result, item):
    """The Failure of a read of the shared project that failed (steps 12a, 13b, 13f)."""
    sentence = (SHARED_AMBIGUOUS if cause(result).startswith("More than one GCP project")
                else SHARED_UNREADABLE)
    return Failure(sentence, item, _how(sentence))


def _host_states(listed, names, field, allowed):
    """{host: its item} of a called skill's list of hosts, or None when the list is not
    exactly the hosts asked for, each once, with a state the skill gives."""
    if not isinstance(listed, list) or len(listed) != len(names):
        return None
    out = {}
    for x in listed:
        if not isinstance(x, dict) or x.get("host") not in names or x["host"] in out \
                or x.get(field) not in allowed:
            return None
        out[x["host"]] = x
    return out


def read_not_declared(r, caller):
    """Step 13c: what is in the cloud and no longer declared, two reads, both read-only.
    Only when the row services has no action, as the addresses' own reads (or for an
    environment taken out, stage 6.1c-2, whose services have no row: no host is
    declared, so everything found is no longer declared).

    - gcp_address-list, for every declaration with an environment, with or without an
      address (so that the last address taken out of a declaration is still seen): the
      one `domain-mappings list` of the region. Every mapping of the GCP project of dev
      is the project's.
    - cloudflare_record-list, only when the declaration has an address or the list found
      a mapping (a project that never had an address asks nothing of the DNS provider and
      reads no secret),
      and not when the row's own read already said that the DNS key is not ready. For
      an environment taken out it is read whenever the GCP project was found, with or
      without a mapping: a record whose mapping is already gone (deleted by hand, or by
      a run cut between the two) is still the environment's, outside its GCP project
      (records_unread: what holds the project when this read was not made).

    It never ends the plan: a failed read is a line under the table. A command of
    another suite still ends it (PluginVersion, as everywhere); a DNS plugin that is not
    installed, which only a declaration without an address can reach here, is said."""
    d = r.decl
    if not r.environment_out and (not d.components or services_row(r)[2] != NONE):
        return
    result = caller.call(CLOUD, "gcp_address-list",
                         {"projectId": r.project_id, "region": d.region})
    # Anything that is not a result is a failed read, never "not asked".
    r.listed = result if isinstance(result, dict) else {"status": "failed"}
    found = listed_mappings(r)
    if not r.hosts and not found and not r.environment_out:
        return
    if r.hosts:
        if r.dns_key != "ready":
            r.listed_records_state = RECORDS_KEY
            return
        domain, secret = r.values["domain"], r.values["dnsSecret"]
        shared = r.shared if r.shared is not None else r.address_shared
    else:
        # No address is declared and a mapping was found: only now are the defaults of
        # an address and the shared project read.
        defaults = Defaults(caller.defaults_path())
        try:
            domain = defaults.get("domain", "str")
            secret = defaults.get("platform.dns.secret", "str")
            shared_name = defaults.get("platform.shared.project", "str")
        except Invalid:
            # With no mapping found (an environment taken out): no domain or no DNS
            # secret is known, so the tooling made no record. Nothing is read.
            if found:
                r.listed_records_state = RECORDS_FAILED
            return
        r.listed_domain = domain
        shared = r.shared
        if shared is None:
            shared = caller.call(CLOUD, "gcp_environment-describe",
                                 {"project": shared_name, "platform": "shared"})
        if _failed(shared):
            r.listed_records_state = RECORDS_FAILED
            return
    r.listed_domain = domain
    shared_id = _out(shared).get("projectId")
    if _out(shared).get("exists") is not True or not shared_id:
        r.listed_records_state = RECORDS_KEY  # no shared project: no secret holds the key
        return
    r.listed_dns = {"projectId": shared_id, "secret": secret}
    r.listed_records = caller.call(DNS, "cloudflare_record-list", {
        "projectId": shared_id, "secret": secret, "domain": domain, "project": d.name})
    result = r.listed_records
    if isinstance(result, dict) and result.get("callError") == "not-found":
        r.listed_records_state = RECORDS_PLUGIN
    elif not _failed(result) and _out(result).get("key") in KEY_NOT_READY:
        r.listed_records_state = RECORDS_KEY
    elif (not _failed(result) and _out(result).get("key") == "ready"
          and _listed_records(result, domain) is not None):
        r.listed_records_state = RECORDS_READ
    else:
        r.listed_records_state = RECORDS_FAILED


def read_undeclared(r, caller, deploy_args):
    """Step 13e (stage 6.1b), whenever step 13 ran, with or without an address:
    gcp_deploy-list on the GCP project of dev, read-only. A failed list (or one that is
    not the skill's) ends the plan as a failed read of the services. Every listed
    service that is not a declared component's is no longer declared; for those that
    are the tooling's, gcp_deploy-describe with their components (open, closed or in
    between: step 13's arguments, without `env` and `public`), then gcp_deploy-remove
    mode=plan with those that may be removed (removal_candidates), five a call, with
    the shared project's id when step 12a found it. A plan with no such service makes
    no call after the list. A failed describe ends the plan as step 13's does; a
    removing call that fails leaves its components not read. False when the plan
    ended."""
    d = r.decl
    result = caller.call(CLOUD, "gcp_deploy-list",
                         {"projectId": r.project_id, "project": d.name, "region": d.region,
                          "accounts": "yes"})
    r.services_listed = result if isinstance(result, dict) else {"status": "failed"}
    if listed_services(r) is None:
        r.failure = _call_failure(r.services_listed, "services")
        return False
    names = undeclared_tooling(r)
    if not names:
        return True
    a = dict((k, v) for k, v in deploy_args.items() if k not in ("env", "public"))
    a["components"] = ",".join(names)
    r.undeclared_describe = caller.call(CLOUD, "gcp_deploy-describe", a)
    if _failed(r.undeclared_describe):
        r.failure = _call_failure(r.undeclared_describe, "services")
        return False
    for batch in removal_batches(removal_candidates(r)):
        a = {"projectId": r.project_id, "project": d.name, "region": d.region,
             "components": ",".join(batch), "ciAccount": deploy_args["ciAccount"],
             "mode": "plan"}
        if r.shared_project_id:
            a["sharedProjectId"] = r.shared_project_id
        r.undeclared_removals.append(
            (batch, caller.call(CLOUD, "gcp_deploy-remove", a)))
    return True


def listed_services(r):
    """[{name, component, tooling, database, publicMembers}] of gcp_deploy-list, or None
    when it was not invoked, its read failed or its list is not the skill's (a failed
    read is never an empty list). A service said to be the tooling's must be named
    <project>-<its component>."""
    result = r.services_listed
    if result is None or _failed(result):
        return None
    items = _out(result).get("services")
    if not isinstance(items, list):
        return None
    out, seen = [], set()
    for x in items:
        if not isinstance(x, dict) or not isinstance(x.get("name"), str) \
                or x["name"] in seen or not isinstance(x.get("tooling"), bool):
            return None
        if x["tooling"] and (x.get("component") != aleogr_common.component_of_service(
                x["name"], r.decl.name) or x.get("component") is None):
            return None
        seen.add(x["name"])
        out.append(x)
    return out


def undeclared_services(r):
    """The listed services that are not a component's of this folder's declaration,
    sorted by name ([] when the list was not read)."""
    d = r.decl
    declared = set("%s-%s" % (d.name, n) for n in d.names)
    return sorted((x for x in listed_services(r) or [] if x["name"] not in declared),
                  key=lambda x: x["name"])


def undeclared_tooling(r):
    """The components of the tooling's services no longer declared, sorted."""
    return sorted(x["component"] for x in undeclared_services(r) if x["tooling"])


def repository_names(r):
    """The components of the repository's copy, or None when it could not be read."""
    if r.repository_components is None:
        return None
    return [c["name"] for c in r.repository_components]


def removal_candidates(r):
    """The tooling's components no longer declared that gcp_deploy-remove reads in
    mode=plan: those the repository's copy does not declare either. A component that
    only this folder's change takes out is removed after the merge, never before; when
    the copy could not be read, none is."""
    copy = repository_names(r)
    if copy is None:
        return []
    return [n for n in undeclared_tooling(r) if n not in copy]


def removal_batches(hosts):
    """The hosts five at a time, in their order: what one call of a removing skill
    takes."""
    hosts = list(hosts)
    return [hosts[i:i + REMOVAL_BATCH] for i in range(0, len(hosts), REMOVAL_BATCH)]


def removal_hosts(r):
    """The hosts no longer declared that may be named to a removing skill: those that
    follow the project's rule of names, under the domain, for the environment that the
    GCP project's id names. Each skill refuses its whole call for one host outside the
    rule, so such a host is never passed (it is `blocked`, for the owner). [] when the
    domain or the environment is not known."""
    d = r.decl
    domain = r.removal_domain
    environment = aleogr_common.environment_of(r.project_id, d.name)
    if not domain or environment is None:
        return []
    return [x["host"] for x in not_declared_found(r)
            if aleogr_common.address_problem(x["host"], d.name, domain, environment) is None]


def read_removals(r, caller):
    """Step 13d (stage 6.1a): only when step 13c found a host that is no longer
    declared, the two removing skills in mode=plan, which read each piece of each such
    host and say whether it is the tooling's (`removable`), gone (`absent`) or not the
    tooling's (`blocked`): gcp_address-remove, and cloudflare_record-remove only when
    the list of records was read. Five hosts a call. A plan with no such host makes no
    call here. It never ends the plan: a call that fails leaves its hosts not read."""
    if not not_declared_found(r):
        return
    d = r.decl
    r.removal_domain = r.listed_domain or r.values.get("domain")
    hosts = removal_hosts(r)
    for batch in removal_batches(hosts):
        result = caller.call(CLOUD, "gcp_address-remove", {
            "projectId": r.project_id, "region": d.region, "project": d.name,
            "domain": r.removal_domain, "hosts": ",".join(batch), "mode": "plan"})
        r.removal_mappings.append((batch, result))
    if r.listed_records_state != RECORDS_READ or not r.listed_dns:
        return
    for batch in removal_batches(hosts):
        result = caller.call(DNS, "cloudflare_record-remove", {
            "projectId": r.listed_dns["projectId"], "secret": r.listed_dns["secret"],
            "domain": r.removal_domain, "project": d.name, "hosts": ",".join(batch),
            "mode": "plan"})
        r.removal_records.append((batch, result))


def _removal_pieces(calls, key, field, ready=False):
    """{host: its piece's state} of the answers of one removing skill in mode=plan. A
    call that failed, or whose list is not exactly its hosts with a state of the skill,
    gives none of its hosts (they are not read)."""
    out = {}
    for batch, result in calls:
        if _failed(result) or (ready and _out(result).get("key") != "ready"):
            continue
        states = _host_states(_out(result).get(key), batch, field, REMOVAL_PIECES)
        for h, x in (states or {}).items():
            out[h] = x[field]
    return out


def removal_classes(r):
    """{host: REMOVABLE, BLOCKED or UNREAD} of every host that is no longer declared.

    - BLOCKED: the host does not follow the project's rule of names (it was passed to
      no skill), or a piece of it that was read is not the tooling's;
    - UNREAD: no piece is blocked and one could not be read (the list of records was
      not read, a call in mode=plan failed or did not name the host), or nothing was
      found at it by the second read;
    - REMOVABLE: both pieces were read, each `removable` or `absent`, one at least
      `removable`."""
    passed = removal_hosts(r)
    mappings = _removal_pieces(r.removal_mappings, "addresses", "state")
    records = _removal_pieces(r.removal_records, "hosts", "record", ready=True)
    out = {}
    for x in not_declared_found(r):
        h = x["host"]
        pieces = (mappings.get(h), records.get(h))
        if h not in passed and r.removal_domain and aleogr_common.environment_of(
                r.project_id, r.decl.name) is not None:
            out[h] = BLOCKED
        elif "blocked" in pieces:
            out[h] = BLOCKED
        elif None in pieces or "removable" not in pieces:
            out[h] = UNREAD
        else:
            out[h] = REMOVABLE
    return out


def removes(r):
    """The hosts the plan removes, sorted (stage 6.1a). What confirmRemove must name,
    exactly, is removed_components(r) then these (outputs.removes)."""
    return sorted(h for h, c in removal_classes(r).items() if c == REMOVABLE)


def closes_undeclared(r):
    """The tooling's components no longer declared whose service is open or in between,
    sorted: project-apply closes them at once, under any confirmation. Open is any of
    the words of the security pass in gcp_deploy-describe's differences (an access
    policy that lets everyone in, the invoker check off, the login's list open to
    everyone, the login off); a service the describe did not name is taken as open,
    since closing can only close. A component already in `closes` (the repository's
    copy declares it public) is closed by that path."""
    if r.failure or r.undeclared_describe is None or _failed(r.undeclared_describe):
        return []
    already = set(closes(r))
    return [n for n in open_components(r.undeclared_describe, undeclared_tooling(r))
            if n not in already]


def open_components(described, names):
    """Those of `names` whose service gcp_deploy-describe's answer reads as open or in
    between (a word of OPEN_WORDS among its differences), in their order; a service the
    answer does not name, or names with no list of differences, is taken as open, and
    one that does not exist is not."""
    by = {}
    for x in _out(described).get("services") or []:
        if isinstance(x, dict) and isinstance(x.get("component"), str):
            by.setdefault(x["component"], x)
    out = []
    for n in names:
        x = by.get(n)
        if x is not None and x.get("exists") is False:
            continue
        words = x.get("differences") if x is not None else None
        if x is None or not isinstance(words, list) \
                or any(w in OPEN_WORDS for w in words):
            out.append(n)
    return out


def component_removals(r):
    """{component: its entry} of gcp_deploy-remove's answers in mode=plan. An entry
    must be one of the call's components, with words of the skill; a call that failed
    before its reads (no list) gives none of its components (they are not read)."""
    out = {}
    for batch, result in r.undeclared_removals:
        entries = _out(result).get("components")
        for x in entries if isinstance(entries, list) else []:
            if (isinstance(x, dict) and x.get("component") in batch
                    and x["component"] not in out
                    and x.get("state") in COMPONENT_STATES
                    and x.get("service") in SERVICE_PIECES
                    and x.get("account") in ACCOUNT_PIECES):
                out[x["component"]] = x
    return out


def mapped_services(r):
    """{host: service} of the mappings gcp_address-list found (the service None when the
    mapping names none), or None when they were not read."""
    if listed_mappings(r) is None:
        return None
    out = {}
    for x in _out(r.listed).get("mappings"):
        service = x.get("service")
        out[x["host"]] = service if isinstance(service, str) else None
    return out


def component_hosts(r, component):
    """The hosts whose mapping serves the component's service, sorted: the addresses
    step 13c found pointing at it. None when the mappings were not read."""
    mapped = mapped_services(r)
    if mapped is None:
        return None
    service = "%s-%s" % (r.decl.name, component)
    return sorted(h for h, s in mapped.items() if s == service)


def held_components(r):
    """{component: why} of the components no longer declared that the plan would remove
    something of and does not: HOSTS_UNREAD when the mappings were not read (the
    addresses of a component go before it, so they must be known), or the sorted hosts
    pointing at it that the plan does not remove (a component goes only once every
    address of it is removed or absent). A component with a service is one
    gcp_deploy-remove calls removable; one with no service (stage 6.1c-1: an account
    left, an image) is held by the same rule."""
    hosts_removed = set(removes(r))
    candidates = removal_candidates(r)
    entries = component_removals(r)
    out = {}
    for n in leftover_names(r):
        if n in candidates and (entries.get(n) or {}).get("state") != REMOVABLE:
            continue
        hosts = component_hosts(r, n)
        if hosts is None:
            out[n] = HOSTS_UNREAD
        else:
            left = [h for h in hosts if h not in hosts_removed]
            if left:
                out[n] = left
    return out


def removed_components(r):
    """The components no longer declared that the plan removes something of, sorted:
    the tooling's, no longer declared here nor in the repository's copy, every address
    of which the plan removes (or that has none), with their pieces (leftover_pieces).
    With the declared components whose database access goes, the database and the
    hosts of removes(r), what confirmRemove must name, exactly."""
    pieces = leftover_pieces(r)
    return sorted(n for n in pieces if n not in r.decl.names)


def access_removed(r):
    """The declared components whose database access the plan removes, sorted (stage
    6.1c-1)."""
    pieces = leftover_pieces(r)
    return sorted(n for n in pieces if n in r.decl.names)


def removal_entries(r):
    """outputs.removes: the components the plan removes something of (those no longer
    declared, and the declared ones whose database access goes), sorted, then the
    database, then the hosts, sorted, as confirmRemove names them."""
    if r.environment_out:
        # Stage 6.1c-2: one name stands for the environment, the database apart.
        return environment_removes(r)
    database = database_removed(r)
    return (sorted(removed_components(r) + access_removed(r))
            + ([database] if database else []) + removes(r))


# ---------------------------------------------------------------------------
# Step 13f (stage 6.1c-1): what a component that used the database leaves (its two
# roles on the shared project, its database user, its account), its images, and the
# database no longer used.


def read_leftovers(r, caller, deploy_args):
    """Step 13f, after 13e and 13a, whenever 13e's list was read and the row services
    has no action (as the addresses' own reads: a component no longer declared goes
    only once its addresses are known, and a declared one loses its access only once
    its service is as declared; that service keeps its database settings all the same,
    DB_INSTANCE, DB_NAME and DB_USER, since no deploy takes a setting off, and the
    plan says so: SETTINGS_KEPT_LINE). With the shared project found by step 12a
    and components to look at (access_components): gcp-cloud-sql_access-remove
    part=roles mode=plan, five a call (the shared project's policy, readable while the
    instance is stopped); gcp_deploy-remove mode=plan of the accounts left with no
    service, with usersGone naming them, so that the skill judges each account as the
    run judges it once its user is gone (a plan removes nothing); part=users mode=plan,
    which reads the instance first and the users only while it runs (a first call that
    finds it not running ends these calls), when there is evidence, when step 13a read
    the instance running, or when step 13a did not read it (a declaration without the
    database); then, when the database is no longer used
    (database_unused) and the instance runs, or is stopped and the leftovers are
    evidence (evidence()), gcp-cloud-sql_database-remove mode=plan. Then, whether the
    shared project was found or not, gcp-artifact-registry_images-remove list=yes with
    the components of both declarations, and mode=plan with the images it may remove.
    A read of the shared project that failed in step 12a ends the plan here, with its
    sentence, only when a component no longer declared is to be looked at (the declared
    ones' access is then not read). Every other call ends no plan:
    one that fails leaves its pieces not read. False when the plan ended."""
    d = r.decl
    if listed_services(r) is None or services_row(r)[2] != NONE:
        return True
    look = access_components(r)
    if r.shared is not None and _failed(r.shared):
        # A declaration without a database component whose shared project could not be
        # read (step 12a): the plan ends only for a component no longer declared, whose
        # roles and user may be left; the declared ones' access is read next time.
        if any(n not in d.names for n in look):
            r.failure = shared_failure(r.shared, "removals")
            return False
        look = []
    if look and r.shared_project_id:
        base = {"sharedProjectId": r.shared_project_id, "instance": r.values["instance"],
                "project": d.name, "projectId": r.project_id, "environment": r.env}
        for batch in removal_batches(look):
            r.access_roles.append((batch, caller.call(
                DB, "gcp-cloud-sql_access-remove",
                dict(base, components=",".join(batch), part="roles", mode="plan"))))
        for batch in removal_batches(leftover_accounts(r)):
            r.account_removals.append((batch, caller.call(CLOUD, "gcp_deploy-remove", {
                "projectId": r.project_id, "project": d.name, "region": d.region,
                "components": ",".join(batch), "ciAccount": deploy_args["ciAccount"],
                "sharedProjectId": r.shared_project_id, "usersGone": ",".join(batch),
                "mode": "plan"})))
        known = instance_state(r)  # step 13a's read, for a declaration with the database
        if evidence(r) or known == "running" or (known is None and r.database is None):
            for batch in removal_batches(look):
                result = caller.call(DB, "gcp-cloud-sql_access-remove",
                                     dict(base, components=",".join(batch), part="users",
                                          mode="plan"))
                r.access_users.append((batch, result))
                if _out(result).get("instanceState") != "running":
                    break
        state = instance_state_read(r)
        if database_unused(r) and (state == "running" or (state == "stopped"
                                                          and evidence(r))):
            r.database_removal = caller.call(DB, "gcp-cloud-sql_database-remove", {
                "sharedProjectId": r.shared_project_id, "instance": r.values["instance"],
                "project": d.name, "environment": r.env, "mode": "plan"})
    copy = repository_names(r)
    declared = ",".join(sorted(set(d.names) | set(copy or [])))
    a = {"projectId": r.project_id, "project": d.name, "region": d.region,
         "declared": declared}
    r.images_listed = caller.call(REGISTRY, "gcp-artifact-registry_images-remove",
                                  dict(a, list="yes"))
    names = image_candidates(r)
    if names:
        r.images_removal = caller.call(REGISTRY, "gcp-artifact-registry_images-remove",
                                       dict(a, components=",".join(names), mode="plan"))
    return True


def listed_accounts(r):
    """The components of the accounts gcp_deploy-list found with no service of the same
    name (`accounts`), sorted, or None when they were not read or are not the skill's
    (each `<project>-<component>`, a component's name, never the CI account's)."""
    result = r.services_listed
    if result is None or _failed(result):
        return None
    items = _out(result).get("accounts")
    if not isinstance(items, list):
        return None
    out = []
    for x in items:
        n = x.get("component") if isinstance(x, dict) else None
        if (not isinstance(n, str) or n in out or n == "ci"
                or aleogr_common.component_of_service(x.get("name"), r.decl.name) != n):
            return None
        out.append(n)
    return sorted(out)


def leftover_accounts(r):
    """The components no longer declared, here nor in the repository's copy, whose
    account gcp_deploy-list found with no service, sorted ([] when the copy could not
    be read: a component only this folder's change takes out is never removed before
    the merge)."""
    if r.environment_out:
        # Stage 6.1c-2: every account left with no service is the environment's.
        return list(listed_accounts(r) or [])
    copy = repository_names(r)
    if copy is None:
        return []
    return [n for n in listed_accounts(r) or [] if n not in r.decl.names and n not in copy]


def access_off(r):
    """The declared components without `"database": true` that the repository's copy
    declares without it too, in the declaration's order: their database access, if they
    have any, goes. A component the copy does not have yet, or still declares with the
    database, keeps it until the merge; when the copy could not be read, every one
    does."""
    if r.repository_components is None:
        return []
    copy = dict((c["name"], c) for c in r.repository_components)
    return [c["name"] for c in r.decl.components
            if c.get("database") is not True and c["name"] in copy
            and not copy[c["name"]]["database"]]


def access_components(r):
    """The components whose database access step 13f reads, sorted: the tooling's no
    longer declared (a service, an account left), and the declared ones without the
    database (access_off). Only a name whose account the tooling can have made
    (`<project>-<component>`, 6 to 30 characters)."""
    d = r.decl
    if r.environment_out:
        # Stage 6.1c-2: every account of the list (a service's, one left with no
        # service) and every declared component: none uses the database any more.
        names = set(listed_tooling(r)) | set(leftover_accounts(r)) | set(d.names)
    else:
        names = set(removal_candidates(r)) | set(leftover_accounts(r)) | set(access_off(r))
    return sorted(n for n in names
                  if aleogr_common.component_of_service("%s-%s" % (d.name, n), d.name) == n)


def database_unused(r):
    """The database of dev is no longer used: neither this folder's declaration nor the
    repository's copy declares a component with `"database": true` (the copy read)."""
    if r.decl.database_components or r.repository_database_components is None:
        return False
    return not r.repository_database_components


def image_candidates(r):
    """The images the plan may remove, sorted: gcp-artifact-registry_images-remove's
    `undeclaredPackages` (named as a component, not a declared one), never one the
    repository's copy declares ([] when the copy could not be read, or the list is not
    the skill's)."""
    copy = repository_names(r)
    result = r.images_listed
    if copy is None or result is None or _failed(result):
        return []
    names = _out(result).get("undeclaredPackages")
    if not isinstance(names, list) or not all(
            isinstance(n, str) and aleogr_common.component_name_ok(n) for n in names):
        return []
    return sorted(set(n for n in names if n not in r.decl.names and n not in copy))


def leftover_names(r):
    """Every component no longer declared that step 13e or 13f found something of
    (a service, an account left, an image), sorted."""
    return sorted(set(removal_candidates(r)) | set(leftover_accounts(r))
                  | set(image_candidates(r)))


ROLE_STATES = ("removable", "absent", ATTENTION)
USER_STATES = ("removable", "absent", ATTENTION, "not-read")
IMAGE_STATES = ("removable", "absent")
INSTANCE_STATES = ("running", "stopped", "starting", "creating", "unknown")


def _entries(calls, states, key="state"):
    """{component: its entry} of one skill's answers in mode=plan: an entry must be one
    of its call's components, once, with a state of the skill; a call that failed gives
    none of its components (they are not read)."""
    out = {}
    for batch, result in calls:
        if _failed(result):
            continue
        entries = _out(result).get("components")
        for x in entries if isinstance(entries, list) else []:
            if (isinstance(x, dict) and x.get("component") in batch
                    and x["component"] not in out and x.get(key) in states):
                out[x["component"]] = x
    return out


def roles_read(r):
    return _entries(r.access_roles, ROLE_STATES)


def users_read(r):
    return _entries(r.access_users, USER_STATES)


def accounts_read(r):
    """{component: gcp_deploy-remove's entry} of the accounts left with no service."""
    out = {}
    for batch, result in r.account_removals:
        entries = _out(result).get("components")
        for x in entries if isinstance(entries, list) else []:
            if (isinstance(x, dict) and x.get("component") in batch
                    and x["component"] not in out
                    and x.get("state") in COMPONENT_STATES
                    and x.get("account") in ACCOUNT_PIECES):
                out[x["component"]] = x
    return out


def images_read(r):
    result = r.images_removal
    if result is None or _failed(result):
        return {}
    return dict((n, x["state"]) for n, x in _entries(
        [(image_candidates(r), result)], IMAGE_STATES).items())


def instance_state_read(r):
    """The shared instance's state as part=users read it, or None."""
    for _batch, result in r.access_users:
        state = _out(result).get("instanceState")
        if not _failed(result) and state in INSTANCE_STATES:
            return state
    return None


def evidence(r):
    """The components whose leftovers, read while the instance is stopped, say that they
    used the database, sorted: an account holding roles/cloudsql.client or
    roles/cloudsql.instanceUser on the shared project as the tooling gives them
    (`removable`; a role under a condition needs attention, is never removed, and is no
    evidence), or an account left with no service (unless gcp_deploy-remove reads it as
    holding more than the tooling gave it: it needs attention, and is no evidence). Only
    on such evidence does a plan propose to start a stopped instance.

    For an environment taken out (stage 6.1c-2), also a service of the tooling that
    gcp_deploy-list reads with the database settings (`database: true`): the roles are
    removed last there, and this still points at the database and the users when the
    roles are gone and the GCP project is not."""
    look = set(access_components(r))
    out = set(n for n, x in roles_read(r).items() if x["state"] == "removable")
    accounts = accounts_read(r)
    out |= set(n for n in leftover_accounts(r)
               if (accounts.get(n) or {}).get("account") != "kept")
    if r.environment_out:
        out |= set(x["component"] for x in listed_services(r) or []
                   if x["tooling"] and x.get("database") is True)
    return sorted(out & look)


def leftover_pieces(r):
    """{component: its pieces} of every component the plan removes something of, each
    in the order a run removes them: `service`, `roles`, `user`, `account`, `images`
    (stage 6.1c-1). A component no longer declared, held by its addresses
    (held_components), or whose service gcp_deploy-remove read as blocked or failed (or
    did not name), gives nothing; a declared one (access_off) gives only its roles and
    its user.

    - `roles`: part=roles read them held;
    - `user`: part=users read it (`removable`), or the instance is stopped and the
      component's own leftovers are evidence (its user is then removed if it exists);
    - `account`: gcp_deploy-remove calls the account of a service removable (6.1b's
      rule); or it is `kept-database` (or an account left, `removable` or
      `kept-database`) and its user goes or was read absent, and nothing of its access
      needs attention: the run removes it after its user;
    - `images`: the image is in the repository."""
    if r.failure or r.decl is None:
        return {}
    if r.environment_out:
        return environment_pieces(r) if r.environment_out == MERGED else {}
    candidates = removal_candidates(r)
    entries = component_removals(r)
    accounts = accounts_read(r)
    held = held_components(r)
    roles, users, images = roles_read(r), users_read(r), images_read(r)
    state = instance_state_read(r)
    own = set(evidence(r))
    out = {}
    for n in leftover_names(r) + access_off(r):
        declared = n in r.decl.names
        pieces = []
        account = None
        if not declared:
            if n in held:
                continue
            if n in candidates:
                x = entries.get(n)
                if x is None or x.get("state") in ("failed", BLOCKED):
                    continue
                if x.get("service") == REMOVABLE:
                    pieces.append("service")
                account = x.get("account")
            else:
                x = accounts.get(n)
                if x is not None and x.get("state") != "failed":
                    account = x.get("account")
        role = (roles.get(n) or {}).get("state")
        if role == REMOVABLE:
            pieces.append("roles")
        user = (users.get(n) or {}).get("state")
        cleared = user in (REMOVABLE, "absent")
        if user == REMOVABLE:
            pieces.append("user")
        elif state == "stopped" and n in own and user in (None, "not-read"):
            pieces.append("user")
            cleared = True
        attention = ATTENTION in (role, user)
        if not declared:
            if account == REMOVABLE and n in candidates:
                pieces.append("account")
            elif account in (REMOVABLE, "kept-database") and cleared and not attention:
                pieces.append("account")
            if images.get(n) == REMOVABLE:
                pieces.append("images")
        if pieces:
            out[n] = pieces
    return out


def users_unsure(r):
    """The components whose database user the plan removes without having read it (the
    instance stopped): it is removed if it exists."""
    users = users_read(r)
    return sorted(n for n, pieces in leftover_pieces(r).items()
                  if "user" in pieces and (users.get(n) or {}).get("state") != REMOVABLE)


def database_removed(r):
    """The database the plan removes (stage 6.1c-1), or None: gcp-cloud-sql_database-remove
    read it `removable`, or did not read it (`not-read`, the instance stopped, with
    evidence), with the copies bucket as declared."""
    result = r.database_removal
    if r.failure or result is None or _failed(result):
        return None
    o = _out(result)
    if o.get("database") != r.decl.database(r.env) or o.get("copies") != AS_DECLARED:
        return None
    if o.get("state") == REMOVABLE or (o.get("state") == "not-read"
                                       and o.get("instanceState") == "stopped"):
        return o["database"]
    return None


def database_unsure(r):
    return bool(database_removed(r)) and _out(r.database_removal).get("state") != REMOVABLE


def removal_start(r):
    """A removal needs the stopped instance: a user or the database not read."""
    return instance_state_read(r) == "stopped" and bool(users_unsure(r) or database_unsure(r))


def removal_output(r):
    """outputs.removal (stage 6.1c-1), beside outputs.removes: each component's pieces,
    the database removed (or None) and whether the run starts the stopped instance."""
    if r.environment_out:
        # Stage 6.1c-2: no component is named beside the environment; its pieces are
        # the environment's.
        return {"pieces": {}, "database": database_removed(r), "start": removal_start(r),
                "environment": environment_removal(r)}
    return {"pieces": leftover_pieces(r), "database": database_removed(r),
            "start": removal_start(r)}


# ---------------------------------------------------------------------------
# Stage 6.1c-2: an environment taken out, decided from read_environment_out's reads.

PROJECT_STATES = ("removable", "blocked", "kept", "absent")
KEPT = "kept"
SECRET_STATES = ("removable", "absent")


def listed_tooling(r):
    """The components of the tooling's services gcp_deploy-list found, sorted."""
    return sorted(x["component"] for x in listed_services(r) or [] if x["tooling"])


def secrets_left(r):
    """The CI secrets github_variables-remove read in the repository, in the tooling's
    order, or None when they were not read or the answer is not the skill's (exactly
    the four names of r.env, ci_secret_names, each `removable` or `absent`)."""
    result = r.secrets_removal
    if result is None or _failed(result):
        return None
    found = _out(result).get("secrets")
    names = aleogr_common.ci_secret_names(r.env)
    if not isinstance(found, dict) or sorted(found) != sorted(names) \
            or any(found[n] not in SECRET_STATES for n in names):
        return None
    return [n for n in names if found[n] == REMOVABLE]


def project_checked(r):
    """(state, findings, sharedRoles) of gcp_environment-remove mode=plan, or None when
    it was not called, failed or its answer is not the skill's: the state one of
    PROJECT_STATES, about the GCP project step 9 found, `blocked` exactly when there
    is a finding, each finding of a kind the plan has the line of."""
    result = r.project_removal
    if result is None or _failed(result):
        return None
    o = _out(result)
    state, findings = o.get("state"), o.get("findings")
    if state not in PROJECT_STATES or o.get("projectId") != r.project_id \
            or not isinstance(findings, list) or (state == BLOCKED) != bool(findings):
        return None
    for f in findings:
        if not isinstance(f, dict) or f.get("kind") not in FINDING_LINES \
                or not isinstance(f.get("name"), str) or not f["name"] \
                or (f["kind"] == "repository" and not isinstance(f.get("location"), str)):
            return None
    return state, findings, o.get("sharedRoles")


def finding_lines(r):
    """gcp_environment-remove's line of each thing its check did not recognise."""
    checked = project_checked(r)
    out = []
    for f in checked[1] if checked else []:
        if f["kind"] == "repository":
            out.append(FINDING_LINES["repository"] % (f["name"], f["location"]))
        else:
            out.append(FINDING_LINES[f["kind"]] % f["name"])
    return out


def environment_found(r):
    """Whether the reads of an environment taken out found something of it: its GCP
    project, or one of the repository's CI secrets."""
    if r.failure or not r.environment_out:
        return False
    checked = project_checked(r)
    return (checked is not None and checked[0] != "absent") or bool(secrets_left(r))


def environment_closes(r):
    """The components of the tooling's services of an environment taken out that are
    open or in between, sorted: project-apply closes them at once under any
    confirmation, before the merge and after it. Also for a plan that failed on a read
    made after the services' (closes_stand); never for one that failed before or at
    them, nor for a GCP project that is not the environment's."""
    if (r.failure and not r.closes_stand) or not r.environment_out \
            or r.environment_services is None or _failed(r.environment_services):
        return []
    return open_components(r.environment_services, listed_tooling(r))


def environment_pieces(r):
    """{component: ["roles", "user"]} of the database access the removal of the
    environment removes:

    - `roles` when part=roles read them held, and the users and the database are
      judged (access_unsettled): the roles are the evidence that the environment used
      the database, a run removes them last, and a plan that cannot say what becomes
      of a user or of the database leaves them where they are;
    - `user` when part=users read it, or the instance is stopped and there is evidence
      (evidence(), of any component): the users cannot be read then, so the user of
      every component looked at is removed if it exists, by stage 6.1c-1's rule for a
      stopped instance.

    The service, the account and the images are never pieces here: they go with the
    GCP project."""
    roles, users = roles_read(r), users_read(r)
    state = instance_state_read(r)
    unsure = state == "stopped" and bool(evidence(r))
    settled = not access_unsettled(r)
    out = {}
    for n in access_components(r):
        pieces = []
        if (roles.get(n) or {}).get("state") == REMOVABLE and settled:
            pieces.append("roles")
        user = (users.get(n) or {}).get("state")
        if user == REMOVABLE or (unsure and user in (None, "not-read")):
            pieces.append("user")
        if pieces:
            out[n] = pieces
    return out


def records_unread(r):
    """An environment taken out: the list of the project's DNS records was to be read
    and was not, where the tooling may have made one: the read failed (the defaults of
    an address or the shared project included), or a DNS key is stored and Cloudflare
    refuses it. A record may then be left with no mapping to show its host, so the GCP
    project stays. Not when the DNS was never set up, where nothing could make a record:
    no shared project, no key stored, or the DNS plugin not installed."""
    if not r.environment_out:
        return False
    if r.listed_records_state == RECORDS_FAILED:
        return True
    return r.listed_records_state == RECORDS_KEY and r.listed_records is not None \
        and _out(r.listed_records).get("key") == "refused"


def environment_held(r):
    """Whether something of the environment outside its GCP project is there, or may
    be, and is not removed by this plan, so that the project must stay (it is never
    deleted while something of the environment outside it is left):

    - the mappings were not read, or the DNS records were not (records_unread), or a
      host found, by its mapping or by its record alone, is not removable (a piece of
      it is not the tooling's, or was not read);
    - with the shared platform found and components to look at: a component's roles
      were not read or need attention; or the users or the database are not judged
      (access_unsettled)."""
    if listed_mappings(r) is None or records_unread(r) \
            or any(c != REMOVABLE for c in removal_classes(r).values()):
        return True
    look = access_components(r)
    if not look or not r.shared_project_id:
        return False
    roles = roles_read(r)
    if any((roles.get(n) or {}).get("state") not in (REMOVABLE, "absent") for n in look):
        return True
    return access_unsettled(r)


def access_unsettled(r):
    """An environment taken out, the shared platform found and components to look at:
    whether this plan cannot say what becomes of a database user or of the database.
    The shared instance is neither running nor stopped (its users and the database
    cannot be judged); a database user needs attention, or was not read while the
    instance runs; the database was to be read (the instance runs, or is stopped with
    evidence) and its read failed, or it is there, or may be, and is not removed (the
    copies bucket is not ready). The GCP project stays then (environment_held), and so
    does every role (environment_pieces)."""
    look = access_components(r)
    if not look or not r.shared_project_id:
        return False
    users = users_read(r)
    state = instance_state_read(r)
    if state not in ("running", "stopped"):
        return True
    words = [(users.get(n) or {}).get("state") for n in look]
    if ATTENTION in words or (state == "running"
                              and any(w not in (REMOVABLE, "absent") for w in words)):
        return True
    if state == "running" or evidence(r):
        result = r.database_removal
        if result is None or _failed(result):
            return True
        if _out(result).get("state") != "absent" and not database_removed(r):
            return True
    return False


def environment_project(r):
    """What the plan says of the GCP project of an environment taken out, one of
    PROJECT_STATES: `absent` (step 9 found none, or the check read it as being
    deleted); `blocked` (the check found something the tooling did not make: never
    deleted); `kept` (environment_held, or the check read a role of its accounts on
    the shared platform, or could not read them, and this plan removes no role);
    `removable` (project-apply deletes it, last, once every piece of the removal
    ended removed or absent: the check runs again then, and holds it while a role is
    left)."""
    checked = project_checked(r)
    if checked is None:
        return "absent"
    state = checked[0]
    if state in ("absent", BLOCKED):
        return state
    if environment_held(r):
        return KEPT
    if state == KEPT and not any("roles" in x for x in environment_pieces(r).values()):
        return KEPT
    return REMOVABLE


def environment_removal(r):
    """outputs.removal.environment: the name, the hosts removed (sorted), each
    component's pieces of database access, the CI secrets removed, and the state of
    the GCP project (environment_project). None but for a merged declaration."""
    if r.failure or r.decl is None or r.environment_out != MERGED:
        return None
    return {"name": r.env, "hosts": removes(r), "pieces": environment_pieces(r),
            "secrets": secrets_left(r) or [], "project": environment_project(r)}


def environment_removes(r):
    """outputs.removes of an environment taken out: `env:<r.env>` when the plan removes
    something of it (an address, a component's database access, a CI secret, the GCP
    project, the database), then the database when it is removed or may exist (stage
    6.1c-1's rule of evidence). [] when it removes nothing."""
    e = environment_removal(r)
    if e is None:
        return []
    database = database_removed(r)
    if not (e["hosts"] or e["pieces"] or e["secrets"] or e["project"] == REMOVABLE
            or database):
        return []
    return [environment_name(r.env)] + ([database] if database else [])


def environment_out_row(r):
    """The one row of an environment taken out, or None when nothing of it was found:
    `remove` when the plan removes something of it, `fix by hand` when all that is
    left is the owner's (a GCP project that holds what the tooling did not make, an
    address that is not the tooling's)."""
    if r.environment_out != MERGED or not environment_found(r):
        return None
    return (environment_item(r.env), TAKEN_OUT_STATE,
            "remove" if environment_removes(r) else "fix by hand")


def environment_out_lines(r):
    """The lines of an environment taken out, under its row: what the plan removes,
    with the confirmation it needs (each part only when it exists); the database's
    line and the start's cost line of stage 6.1c-1; that Google keeps a deleted GCP
    project; what the project's check found; then what stays and why, in the other
    skills' sentences, and that the GCP project stays with it."""
    if r.environment_out != MERGED or not environment_found(r):
        return []
    e = environment_removal(r)
    names = environment_removes(r)
    out = []
    if names:
        parts = []
        if e["hosts"]:
            parts.append("its address%s (%s)" % ("" if len(e["hosts"]) == 1 else "es",
                                                 ", ".join(e["hosts"])))
        if e["pieces"]:
            parts.append(ACCESS_PART % ", ".join(sorted(e["pieces"])))
        if e["secrets"]:
            parts.append(SECRETS_PART)
        if e["project"] == REMOVABLE:
            parts.append(PROJECT_PART % r.project_id)
        # What confirmRemove must name, whole (stage 6.3c: with hom taken out beside
        # another environment's removal, every name of the plan; with one, its own).
        confirmation = ",".join(confirmed_removes(r))
        out.append(environment_removes_line(r.env) % (_and(parts) + ": " if parts else "",
                                                      confirmation))
        database = database_removed(r)
        if database:
            out.append((DATABASE_REMOVES_IF_LINE if database_unsure(r)
                        else DATABASE_REMOVES_LINE) % (database, confirmation))
        if removal_start(r):
            out.append(START_LINE)
        if e["project"] == REMOVABLE:
            out.append(PROJECT_KEEPS_LINE)
    checked = project_checked(r)
    if checked is None or checked[0] == "absent":
        return out
    if e["project"] == BLOCKED:
        out.append(PROJECT_ATTENTION_LINE % r.project_id)
        out += finding_lines(r)
    out += not_declared_lines(r, removal=lambda _r: [])
    out += leftover_lines(r)
    if e["project"] == KEPT:
        if environment_held(r):
            out.append(PROJECT_HELD_LINE % r.project_id)
        elif checked[2] is None:
            out.append(PROJECT_KEPT_NO_SHARED_LINE)
        else:
            out.append(PROJECT_KEPT_LINE)
    return out


def environment_folder_lines(r):
    """The proposal's sentences of the change that takes the environment out, when its
    reads found something of it: what applying it after the merge removes; the
    database's sentence of stage 6.1c-1 when the repository's copy declares a
    component with the database; and that an open service is closed at once."""
    if not environment_found(r):
        return []
    out = [environment_folder_line(r.env)]
    if r.repository_database_components:
        out.append(DATABASE_FOLDER_LINE % r.decl.database(r.env))
    if environment_closes(r):
        out.append(CLOSED_AT_ONCE_LINE)
    return out


def not_tooling(r):
    """The services no longer declared that are not the tooling's, sorted by name: the
    list's, and a component's whose service gcp_deploy-remove read as not the
    tooling's. Never closed or removed: they need attention, for the owner."""
    names = set(x["name"] for x in undeclared_services(r) if not x["tooling"])
    for n, x in component_removals(r).items():
        if x.get("state") == BLOCKED and x.get("reason") == "not-tooling":
            names.add("%s-%s" % (r.decl.name, n))
    return sorted(names)


def components_removed(r):
    """The components the repository's copy has and this folder's declaration, a change
    that is not merged, no longer does, in the copy's order (by name), each as the copy
    gives it: what applying the change, once merged, removes. Only for a folder whose
    change project-apply proposes, and only a component whose name, path and version
    follow the declaration's rules (its files are removed by them)."""
    d = r.decl
    if r.failure or d is None or r.repository_components is None:
        return []
    if _out(r.checkout).get("state") != "differs" or declaration_row(r)[2] != "propose":
        return []
    return [c for c in r.repository_components
            if c["name"] not in d.names and _COMPONENT.fullmatch(c["name"])
            and c["name"] not in _RESERVED_COMPONENTS
            and c["path"] is not None and _path_problem(c["path"]) is None
            and c["version"] is not None and _VERSION.fullmatch(c["version"])]


def paths_overlap(a, b):
    """Two paths of components that are the same folder, or one inside the other."""
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def keeps_folder(r, c):
    """A component taken out whose path is, is inside or holds the path of a component
    the folder still declares (a component renamed in place, say): its folder stays,
    and none of its files is removed (they may be the declared component's)."""
    return any(paths_overlap(c["path"], x["path"]) for x in r.decl.components)


def listed_mappings(r):
    """[host] of the mappings gcp_address-list found, or None when it was not invoked
    or its read failed (a failed read is never an empty list). A list that is not the
    skill's (an item with no host name) counts as a failed read."""
    if r.listed is None or _failed(r.listed):
        return None
    items = _out(r.listed).get("mappings")
    if not isinstance(items, list):
        return None
    out = []
    for x in items:
        if not isinstance(x, dict) or not isinstance(x.get("host"), str) \
                or not _HOST.fullmatch(x["host"]):
            return None
        out.append(x["host"])
    return out


def _listed_records(result, domain):
    """[(name, type)] of cloudflare_record-list's records, or None when the list is not
    the skill's: each a host name under the domain and a record type."""
    items = _out(result).get("records")
    if not isinstance(items, list):
        return None
    out = []
    for x in items:
        if (not isinstance(x, dict) or not isinstance(x.get("name"), str)
                or not _HOST.fullmatch(x["name"]) or not x["name"].endswith("." + domain)
                or not isinstance(x.get("type"), str)
                or not _RECORD_TYPE.fullmatch(x["type"])):
            return None
        out.append((x["name"], x["type"]))
    return out


def read_secrets(r, caller):
    """Step 14. False when it ended the plan."""
    d = r.decl
    variables = _out(r.identity).get("ciVariables")
    image = _out(r.registry).get("imagePath")
    if identity_row(r)[2] != NONE or not isinstance(variables, dict) or not image:
        return True
    # The names are the environment's (ci_secret_names); the values are the identity's,
    # whose keys are dev's names in every environment, and the registry's image path.
    values = [variables.get(k) for k in aleogr_common.CI_SECRET_NAMES[:3]] + [image]
    value = ",".join("%s=%s" % (n, v) for n, v in
                     zip(aleogr_common.ci_secret_names(r.env), values))
    r.secrets = caller.call(GH, "github_variables-set", {
        "owner": d.owner, "name": d.repo_name, "kind": "secrets", "variables": value,
        "mode": "plan"})
    if _failed(r.secrets):
        r.failure = _call_failure(r.secrets, "ci secrets")
        return False
    return True


def deploy_list(r):
    """The components that get a deploy job (step 15), sorted."""
    d = r.decl
    if not d.environments:
        return []
    if r.deploy is not None:
        missing = _out(r.deploy).get("missing") or []
        return [n for n in d.names if n not in missing]
    first = r.local_ci_first or ""
    # The marker of version 3 (stage 6.3b, a promotion) lists dev's jobs as version 2 does.
    if first.startswith("# aleogr-ci 2 ") or first.startswith("# aleogr-ci 3 "):
        for word in first.split():
            if word.startswith("deploy=%s:" % TAKEN_OUT):
                listed = word[len("deploy=%s:" % TAKEN_OUT):].split("+")
                return sorted(n for n in set(listed) if n in d.names)
    return []


def ci_args(d, workflows, branch, deploy, promotion, mode, ref=None):
    """The arguments of github_ci-setup, the one place they are built (step 15,
    project-apply's sub-step 2, project-promote). `deploy`: the components that get a
    deploy job of dev; `promotion`: None, or (the commit promoted to hom, ["name:path"]
    of the components deployed to hom at it, each with its path at that commit), passed
    only beside deploy jobs and with at least one component; `ref`: None (the skill's
    default, keep) or `keep` / `latest`."""
    a = {"owner": d.owner, "name": d.repo_name, "components": d.components_arg(),
         "workflows": workflows, "defaultBranch": branch}
    deploy = list(deploy or [])
    if deploy:
        a.update({"deploy": TAKEN_OUT, "deployComponents": ",".join(deploy),
                  "project": d.name, "region": d.region})
        if promotion and promotion[1]:
            a.update({"promoted": promotion[0],
                      "promotedComponents": ",".join(promotion[1])})
    if ref is not None:
        a["ref"] = ref
    a["mode"] = mode
    return a


def promoted_components(r):
    """The components that get a job of hom (stage 6.3b): those the declaration declares at
    the promoted commit (step 15's github_promotion-describe) that the deploy list still
    lists, each as "name:path" with its path at that commit, sorted by name. [] when hom
    has no version; None when the promoted commit or its declaration could not be read
    (the row ci then needs attention, and nothing writes ci.yml)."""
    d = r.decl
    version = d.version_of(PROMOTED) if d is not None else None
    if not version:
        return []
    commit = _out(r.promotion).get("commit")
    listed = commit.get("components") if isinstance(commit, dict) else None
    if not isinstance(listed, list) or commit.get("sha") != version:
        return None
    deploy = r.deploy_list if r.deploy_list is not None else deploy_list(r)
    out = []
    for c in listed:
        if not isinstance(c, dict) or not _is_str(c.get("name")) \
                or not _is_str(c.get("path")):
            return None
        if c["name"] in deploy:
            out.append((c["name"], c["path"]))
    return ["%s:%s" % c for c in sorted(out)]


def promotion_why(r):
    """Why the promoted commit could not be read: github_promotion-describe's `why`."""
    commit = _out(r.promotion).get("commit")
    why = commit.get("why") if isinstance(commit, dict) else None
    if _is_str(why) and why:
        return why
    return PROMOTED_UNREADABLE_WHY % r.decl.version_of(PROMOTED)[:7]


def read_ci(r, caller):
    """Step 15. False when it ended the plan. When hom has a version (stage 6.3b), the
    declaration at that commit is read first (github_promotion-describe), and the
    components it gives (promoted_components) get their job of hom."""
    d = r.decl
    r.deploy_list = deploy_list(r)
    r.ci_default_branch = _out(r.describe).get("defaultBranch")
    version = d.version_of(PROMOTED)
    if version:
        r.promotion = caller.call(GH, "github_promotion-describe", {
            "owner": d.owner, "name": d.repo_name, "branch": r.ci_default_branch or "main",
            "commit": version})
        if _failed(r.promotion):
            r.failure = _call_failure(r.promotion, "ci")
            return False
    promoted = promoted_components(r)
    r.ci = caller.call(GH, "github_ci-setup", ci_args(
        d, r.values["workflows"], r.ci_default_branch, r.deploy_list,
        (version, promoted) if promoted else None, "plan"))
    if _failed(r.ci):
        r.failure = _call_failure(r.ci, "ci")
        return False
    return True


def ci_expected(r):
    """The protection is expected to require the check ci: step 15 ran and found ci.yml
    on the default branch."""
    return r.ci is not None and not _failed(r.ci) and _out(r.ci).get("inRepository") is True


# ---------------------------------------------------------------------------
# Deciding: the rows


def _names(names):
    return ", ".join(sorted(names))


def counts_in_repository(r):
    """The declaration counts as in the repository (see the SKILL)."""
    row = declaration_row(r)
    if row[2] == NONE:
        return True
    return (r.args.get("readCloud") == "yes" and row[1] == "changed here"
            and _out(r.checkout).get("state") == "equal")


def _protection(r):
    source = r.describe2 if r.describe2 is not None else r.describe
    p = _out(source).get("protection")
    return p if isinstance(p, dict) else {}


def declaration_row(r):
    co = _out(r.checkout)
    pr = _out(r.pull_request)
    state = co.get("state")
    open_pr = pr.get("openPullRequest")
    folder = pr.get("folder")
    changed = pr.get("changed") or []
    protected = _out(r.describe).get("protection", {}) or {}
    protected = protected.get("state") == "protected"
    # A file the tooling generates changed in this folder, or the settings file is
    # still to write: both are a difference of the folder, proposed with the declaration.
    generated = any(p != DECLARATION for p in changed) \
        or r.settings_file == SETTINGS_MISSING
    if open_pr:
        return ("declaration", "proposed in pull request #%s" % open_pr.get("number"),
                "merge it")
    if state == "equal" and not generated:
        return ("declaration", "in the repository", NONE)
    if state == "not-sent" and not protected:
        return ("declaration", "not sent yet", "send")
    if state == "behind":
        return ("declaration", "this folder is behind", "update")
    if state == "needs-attention" or (
            (state in ("differs", "missing") or (state == "not-sent" and protected))
            and folder != "ready"):
        return ("declaration", "this folder needs attention", "fix the folder")
    if state == "differs" or (state == "equal" and generated):
        return ("declaration", "changed here", "propose")
    return ("declaration", "not in the repository", "propose")


def settings_row(r):
    d = r.decl
    o = _out(r.describe)
    names = []
    if o.get("description") != d.description:
        names.append("description")
    got = o.get("topics") if isinstance(o.get("topics"), list) else []
    if set(got) != set(d.declared_topics):
        names.append("topics")
    got = o.get("settings") if isinstance(o.get("settings"), dict) else {}
    for k in SETTINGS_KEYS:
        if got.get(k) is not d.settings[k]:
            names.append(k)
    if names:
        return ("settings", "differs: %s" % ", ".join(names), "update")
    return ("settings", "as declared", NONE)


def visibility_row(r):
    if _out(r.describe).get("visibility") == r.decl.visibility:
        return ("visibility", "as declared", NONE)
    return ("visibility", "differs", "update")


def protection_row(r):
    p = _protection(r)
    state = p.get("state")
    if state == "protected":
        if p.get("matches") is True:
            return ("protection", "protected, requires ci" if ci_expected(r) else "protected",
                    NONE)
        return ("protection", "differs", "update")
    if state == "unavailable":
        return ("protection", "not available on this plan", NONE)
    return ("protection", "unprotected", "create")


def components_row(r):
    by = {}
    for c, res in r.go_setup:
        by.setdefault(res.get("status"), []).append(c["name"])
    if by.get("pending"):
        return ("components", "needs attention: %s" % _names(by["pending"]), "fix the folder")
    if r.go is not None and not r.go.ok:
        return ("components", NEEDS_GO, "fix by hand")
    if by.get("would-create"):
        return ("components", "to generate: %s" % _names(by["would-create"]), "generate")
    return ("components", "as declared", NONE)


def ci_row(r):
    if promoted_components(r) is None:
        return ("ci", PROMOTED_UNREADABLE % r.decl.version_of(PROMOTED)[:7], "fix by hand")
    local = _out(r.ci).get("local")
    if local == "as-declared":
        return ("ci", "as declared", NONE)
    if local == "missing":
        return ("ci", "missing", "generate")
    return ("ci", "differs", "generate")


def environment_row(r):
    env = _out(r.environment)
    item = environment_item(r.env)
    if env.get("exists") is not True:
        return (item, "missing", "create")
    if env.get("billingLinked") is not True:
        return (item, "billing not linked", "repair")
    return (item, "exists", NONE)


def apis_row(r):
    if r.apis:
        return ("apis", "to enable: %d" % len(r.apis), "enable")
    return ("apis", "enabled", NONE)


def registry_row(r):
    o = _out(r.registry)
    cleanup = o.get("cleanup") if isinstance(o.get("cleanup"), dict) else {}
    if o.get("exists") is not True:
        if o.get("otherRegions"):
            return ("registry", "in another region", "fix by hand")
        return ("registry", "missing", "create")
    if o.get("format") != "DOCKER":
        return ("registry", "not a Docker repository", "fix by hand")
    keep = r.values.get("keep")
    if (cleanup.get("keep") != keep or isinstance(cleanup.get("keep"), bool)
            or cleanup.get("deletesTheRest") is not True or cleanup.get("dryRun") is True
            or cleanup.get("rules") != 2):
        return ("registry", "cleanup differs", "configure")
    return ("registry", "as declared", NONE)


def identity_row(r):
    if _failed(r.identity):
        return ("ci identity", "needs attention", "fix by hand")
    o = _out(r.identity)
    status = r.identity.get("status")
    registry = registry_row(r)[1]
    push = _out(r.registry).get("push") or []
    can_push = ("serviceAccount:%s" % o.get("account")) in push
    if status == "would-create":
        return ("ci identity", "missing", "create")
    if status == "would-update":
        return ("ci identity", "differs", "update")
    if registry in ("as declared", "cleanup differs"):
        if can_push:
            return ("ci identity", "as declared", NONE)
        return ("ci identity", "cannot push", "grant")
    if registry == "missing":
        return ("ci identity", "cannot push", "grant")
    return ("ci identity", "as declared", NONE)


def login_prepared(r):
    return (r.login is not None and not _failed(r.login)
            and _out(r.login).get("prepared") is True)


def service_lists(r):
    """(missing, differing, waiting) of step 13 for the row services: a component whose
    only difference is env is as declared (and waiting when it runs the placeholder)."""
    o = _out(r.deploy)
    by = {}
    for s in o.get("services") or []:
        if isinstance(s, dict):
            by[s.get("component")] = s
    missing = list(o.get("missing") or [])
    differing, waiting = [], list(o.get("waiting") or [])
    for n in o.get("differing") or []:
        s = by.get(n, {})
        if s.get("differences") == ["env"]:
            if s.get("placeholder") is True:
                waiting.append(n)
        else:
            differing.append(n)
    return missing, differing, waiting


def services_row(r):
    if not login_prepared(r):
        return ("services", "waits for the login", "prepare the login")
    missing, differing, waiting = service_lists(r)
    if missing:
        return ("services", "missing: %s" % _names(missing), "create")
    if differing:
        return ("services", "differs: %s" % _names(differing), "update")
    if waiting:
        return ("services", "waiting for the first deploy: %s" % _names(waiting), NONE)
    return ("services", "as declared", NONE)


def _services_read(r):
    """{component: its item} of step 13's result, or None when the services were not
    read (the plan failed, the login is not prepared, the cloud is not checked)."""
    if r.failure or r.decl is None or r.deploy is None or _failed(r.deploy):
        return None
    return dict((s.get("component"), s) for s in (_out(r.deploy).get("services") or [])
                if isinstance(s, dict))


def public_states(r):
    """{component: "open", "closed" or "missing"} of the components declared public
    whose service step 13 read: `open` is the one shape of an open service (the skill
    says so of each service), `missing` a service that does not exist, and `closed`
    everything else: closed as every other service, or in between, which the security
    pass closes whole before anything opens it."""
    by = _services_read(r)
    if by is None:
        return {}
    out = {}
    for n in r.decl.public_names:
        s = by.get(n)
        if s is None:
            continue
        if s.get("exists") is not True:
            out[n] = "missing"
        else:
            out[n] = "open" if s.get("open") is True else "closed"
    return out


def opens(r):
    """The components this plan would open to the public, sorted: declared public, and
    their service is missing (it is created closed and opened in the same run) or is
    not open. project-apply opens them only with confirmPublic naming exactly these."""
    states = public_states(r)
    return [n for n in sorted(states) if states[n] in ("closed", "missing")]


def public_addresses(r, component):
    """Every address at which a public component answers with no login, as text: its
    declared hosts (its own and, when it holds the project's address, each tenant's:
    the mappings are not read while the row services has an action, so these are the
    declared ones), then the address Cloud Run gives its service."""
    return [h for c, h, _s in r.hosts if c == component] + [OWN_ADDRESS]


def closes(r):
    """The components whose service project-apply confirm=yes closes at once, sorted:
    the repository's copy declares them public and this folder's declaration, a change
    that is not merged, no longer does: it still has them and does not declare them
    public, or (stage 6.1b) no longer has them at all (the component was removed or
    renamed). It needs no read of the cloud. A folder that is only behind the
    repository is not a change: it is updated, and then declares what the repository
    does."""
    d = r.decl
    if environment_out(d):
        # Stage 6.1c-2: every open service of an environment taken out, read.
        return environment_closes(r)
    if r.failure or d is None or not d.environments or not r.repository_public:
        return []
    if r.checkout is None or r.pull_request is None \
            or declaration_row(r)[2] not in ("propose", "merge it", "fix the folder"):
        return []
    return sorted(n for n in set(r.repository_public) if n not in d.public_names)


def left_open(r):
    """The components whose service nothing closes, sorted: the repository's copy
    declares them public and this folder's declaration, a change that is not merged,
    has no environment at all, so nothing names the GCP project to close them in. The
    plan says so, and the owner closes them. (A folder with environments closes them:
    they are in `closes`.)"""
    d = r.decl
    if r.failure or d is None or d.environments or d.cloud or not r.repository_public:
        # A folder with `cloud` (stage 6.1c-2, an environment taken out) reads the GCP
        # project and closes what is open: `closes`.
        return []
    if r.checkout is None or r.pull_request is None \
            or declaration_row(r)[2] not in ("propose", "merge it", "fix the folder"):
        return []
    return sorted(set(r.repository_public))


def too_long_users(r):
    """[(component, length)] of the database components whose user has more than 63
    characters, with projectId of step 9."""
    pid = r.project_id
    if not pid:
        return []
    out = []
    for n in r.decl.database_names:
        n_len = len(r.decl.user(n, pid))
        if n_len > POSTGRES_NAME_LIMIT:
            out.append((n, n_len))
    return out


def shared_platform_missing(r):
    """The shared project was not found or has no Cloud SQL Admin API (step 12a), or the
    shared instance does not exist (step 13a)."""
    if r.shared is not None and not r.shared_project_id:
        return True
    return r.instance is not None and _out(r.instance).get("exists") is False


def database_words(r):
    o = _out(r.database)
    words = []
    if r.database is not None:
        if o.get("databaseExists") is False:
            words.append("database")
        users = [u for u in (o.get("users") or []) if isinstance(u, dict)]
        if any(u.get("user") is False for u in users):
            words.append("user")
        if any(u.get("client") is False or u.get("instanceUser") is False for u in users):
            words.append("roles")
    services = {s.get("component"): s for s in (_out(r.deploy).get("services") or [])
                if isinstance(s, dict)}
    if any("env" in (services.get(n, {}).get("differences") or [])
           for n in r.decl.database_names):
        words.append("settings")
    return words


def database_row(r, earlier):
    """`earlier`: the rows environment, apis, registry, ci identity and services."""
    missing = _out(r.deploy).get("missing") or []
    if (any(row[2] != NONE for row in earlier)
            or any(n in missing for n in r.decl.database_names)):
        return ("database", FOLLOWS_SERVICES, NONE)
    if too_long_users(r):
        return ("database", TOO_LONG, "fix by hand")
    if shared_platform_missing(r) or r.shared is None:
        return ("database", SHARED_PLATFORM, NONE)
    words = database_words(r)
    if any(w in words for w in ("database", "user", "roles")):
        return ("database", "missing: %s" % ", ".join(words), "create")
    # Stage 6.2b: the grants, by the plan's table, the first that holds. One run makes
    # everything the rows above it name; `needs attention` is never changed.
    g = grants_judged(r)
    if g is not None and g["read"] and g["open"]:
        return ("database", OPEN_STATE, "close")
    if g is not None and g["read"] and g["cannot"]:
        return ("database", CANNOT_STATE % ", ".join(g["cannot"]), "grant")
    if words == ["settings"]:
        return ("database", "differs: settings", "update")
    if g is not None and g["read"] and g["others"]:
        return ("database", ATTENTION, "fix by hand")
    if g is not None and not g["read"]:
        return ("database", GRANTS_NOT_READ, NONE)
    return ("database", "as declared", NONE)


class Address(object):
    """One declared address as the plan read it: its two pieces and its state."""

    def __init__(self, component, host, service, mapping, record, differs):
        # `component` is the holder's for a tenant's host: the component that has the
        # project's address, whose service the tenant's address reaches.
        self.component, self.host, self.service = component, host, service
        self.mapping, self.record, self.differs = mapping, record, differs
        if mapping in ("other", "refused") or record == "other":
            # A mapping Google refused is never `waiting`: it is fixed by hand, and no
            # record is made for its name.
            self.state = ATTENTION
        elif mapping == "missing" or record == "missing":
            self.state = MISSING
        elif mapping == "waiting":
            self.state = CERTIFICATE
        else:
            self.state = AS_DECLARED


def addresses_read(r):
    """[Address] in the declaration's order, or None when the two pieces were not both
    read (the services are not there yet, or the key is not ready)."""
    if r.mappings is None or r.records is None or r.dns_key != "ready":
        return None
    names = [h for _c, h, _s in r.hosts]
    mappings = _host_states(_out(r.mappings).get("addresses"), names, "state", MAPPING_STATES)
    records = _host_states(_out(r.records).get("hosts"), names, "record", RECORD_STATES)
    if mappings is None or records is None:
        return None
    out = []
    for c, h, s in r.hosts:
        differs = records[h].get("differs")
        differs = [w for w in (differs if isinstance(differs, list) else [])
                   if w in RECORD_DIFFERENCES]
        out.append(Address(c, h, s, mappings[h]["state"], records[h]["record"], differs))
    return out


def _hosts_in(addresses, state):
    return sorted(a.host for a in addresses if a.state == state)


def addresses_row(r):
    """One state for the row, by the worst of its hosts (ADDRESS_STATES, in order)."""
    if services_row(r)[2] != NONE or r.mappings is None:
        return ("addresses", ADDRESSES_FOLLOW, NONE)
    if r.dns_key in KEY_NOT_READY:
        return ("addresses", WAITS_FOR_KEY, PREPARE_PLATFORM)
    addresses = addresses_read(r) or []
    for state in ADDRESS_STATES[:-1]:
        hosts = _hosts_in(addresses, state)
        if hosts:
            return ("addresses", "%s: %s" % (state, ", ".join(hosts)), ADDRESS_ACTIONS[state])
    return ("addresses", AS_DECLARED, NONE)


def address_hows(r):
    """[(host, how, line)] of what the owner fixes by hand, one per piece that is not
    the tooling's, in the declaration's order; `line` is the answer's line of it."""
    out = []

    def add(host, how, form=ADDRESS_BY_HAND_LINE):
        out.append((host, how, form % _capital(how)))

    for a in addresses_read(r) or []:
        if a.mapping == "other":
            add(a.host, in_environment(MAPPING_OTHER_HOW % (
                a.host, a.service, a.service, a.host, r.decl.region, r.project_id), r.env))
        if a.mapping == "refused":
            add(a.host, MAPPING_REFUSED_HOW % (a.host, a.service, a.host, r.decl.region,
                                               r.project_id))
        if a.record == "other" and "owner" in a.differs:
            add(a.host, RECORD_OWNER_HOW % (a.host, r.values["domain"], r.decl.name),
                ADDRESS_OWNER_LINE)
        elif a.record == "other":
            add(a.host, RECORD_OTHER_HOW % (a.host, ", ".join(a.differs) or "other",
                                            r.values["domain"]))
    return out


def secrets_row(r):
    if r.secrets is not None:
        if r.secrets.get("status") == "unchanged":
            return ("ci secrets", "as declared", NONE)
        # The names github_variables-set gives: those read_secrets passed it, the
        # environment's own (ci_secret_names).
        return ("ci secrets", "missing: %s" % ", ".join(_out(r.secrets).get("set") or []),
                "set")
    if identity_row(r)[2] != NONE:
        return ("ci secrets", "follows the ci identity", NONE)
    return ("ci secrets", "follows the registry", NONE)


def _environment_items(d, environment):
    items = [environment_item(environment), "apis", "registry", "ci identity"]
    if d.components:
        items.append("services")
        if d.address_names:
            items.append("addresses")
        if d.database_components:
            items.append("database")
        items.append("ci secrets")
    return items


def environment_item(environment):
    """The name of the row of an environment's GCP project: `environment <name>`."""
    return "environment %s" % environment


# The rows of an environment, but its first (environment_item), by today's names.
ENVIRONMENT_ROW_ITEMS = ("apis", "registry", "ci identity", "services", UNDECLARED_ITEM,
                         "addresses", "database", "ci secrets", "removals")


def row_name(item, environment):
    """The name in the table of the row `item` of `environment` (stage 6.3a): dev's rows
    keep today's names; a row of another environment is the same word followed by a
    space and the environment's name (`apis hom`), and its first row already names it
    (`environment hom`). The one place a row's name is built. Also the name of a pending
    item of that environment."""
    if environment == "dev" or item == environment_item(environment):
        return item
    return "%s %s" % (item, environment)


def row_of(name):
    """The inverse of row_name: (item, environment) of a row of the table, the item by
    today's name; the environment is None for a row of the project."""
    for environment in DECLARED_ENVIRONMENTS:
        if name == environment_item(environment):
            return name, environment
    for environment in DECLARED_ENVIRONMENTS[1:]:
        tail = " " + environment
        if name.endswith(tail) and name[:-len(tail)] in ENVIRONMENT_ROW_ITEMS:
            return name[:-len(tail)], environment
    if name in ENVIRONMENT_ROW_ITEMS:
        return name, "dev"
    return name, None


def views(r):
    """The Reads of each declared environment, in order (dev first): the plan's own and
    its forks ([] without `environments`)."""
    d = r.decl
    if d is None or not d.environments:
        return []
    return [r.view(e) for e in d.environment_names]


def later_views(r):
    """The forks of the environments after the first, for the plan's own Reads; [] for a
    fork."""
    return views(r)[1:] if r.main is r else []


def out_views(r):
    """Stage 6.3c: the forks of the environments taken out after dev that the plan found
    (read_taken_out: hom, not declared, its GCP project found by its own labels), in
    order, for the plan's own Reads; [] for a fork. dev taken out is never one: it is
    the plan's own Reads (environment_out)."""
    return list(r.outs) if r.main is r else []


def taken_out(p):
    """Stage 6.3c: the environments taken out after dev of the plan `p` (a Plan) whose
    reads found something of them, in order (Plan.out_of gives each one's plan)."""
    return list(getattr(p, "taken_out", []))


def view_items(items, environment):
    """The rows of the project, then those of `environment` by today's names: what
    Plan.of gives that environment."""
    out = []
    for name, state, action in items:
        item, e = row_of(name)
        if e is None or e == environment:
            out.append((item, state, action))
    return out


def project_rows(r):
    """The rows of the project, in order, from `repository` to `protection` (and the one
    row of an environment taken out)."""
    d = r.decl
    out = [("repository", "exists", NONE) if r.exists else ("repository", "missing", "create")]
    if not r.exists:
        out += [("settings", FOLLOWS_CREATION, "update"),
                ("visibility", FOLLOWS_CREATION, NONE),
                ("declaration", FOLLOWS_CREATION, "send")]
        if d.components:
            out += [("components", FOLLOWS_CREATION, NONE), ("ci", FOLLOWS_CREATION, NONE)]
        out.append(("protection", FOLLOWS_CREATION, "create"))
        return out

    decl = declaration_row(r)
    changing = decl[2] in ("merge it", "update", "fix the folder", "propose")
    if changing:
        out += [("settings", NOT_CHECKED_MERGE, NONE), ("visibility", NOT_CHECKED_MERGE, NONE)]
    else:
        out += [settings_row(r), visibility_row(r)]
    out.append(decl)
    if d.components:
        if decl[2] in ("merge it", "update", "fix the folder"):
            out += [("components", NOT_CHECKED_MERGE, NONE), ("ci", NOT_CHECKED_MERGE, NONE)]
        elif decl[2] == "send":
            out += [("components", NOT_CHECKED_SENT, NONE), ("ci", NOT_CHECKED_SENT, NONE)]
        else:
            out += [components_row(r), ci_row(r)]
    out.append(("protection", NOT_CHECKED_MERGE, NONE) if changing else protection_row(r))
    if not d.environments:
        # Stage 6.1c-2: an environment taken out has one row, and only when something
        # of it was found; the rows of what it held are not printed.
        taken_out = environment_out_row(r)
        if taken_out is not None:
            out.append(taken_out)
    return out


def environment_rows(r):
    """The rows of the environment r.env, in order, by today's names: each follows the
    rows of its own environment, never another's."""
    d = r.decl
    items = _environment_items(d, r.env)
    if not r.exists:
        return [(i, FOLLOWS_CREATION, NONE) for i in items]
    if not counts_in_repository(r):
        return [(i, NOT_CHECKED_MERGE, NONE) for i in items]
    env = environment_row(r)
    if env[2] != NONE:
        return [env] + [(i, FOLLOWS_ENVIRONMENT, NONE) for i in items[1:]]
    apis = apis_row(r)
    if apis[2] != NONE:
        return [env, apis] + [(i, FOLLOWS_APIS, NONE) for i in items[2:]]
    env_rows = [env, apis, registry_row(r), identity_row(r)]
    if d.components:
        services = services_row(r)
        env_rows.append(services)
        earlier = list(env_rows)  # the database follows these rows, not the addresses
        undeclared = undeclared_row(r)
        if undeclared is not None:
            # Stage 6.1b: only when a service of the tooling's no longer declared is
            # open; project-apply closes it at once, before every other stop.
            env_rows.append(undeclared)
        if d.address_names:
            env_rows.append(addresses_row(r))
        if d.database_components:
            env_rows.append(database_row(r, earlier))
        env_rows.append(secrets_row(r))
        removals = removals_row(r)
        if removals is not None:
            # Only when the plan removes something: the last row, as it is made last.
            env_rows.append(removals)
    return env_rows


def rows(r):
    """The items, in order: [(item, state, action)]: the project's, then each declared
    environment's (dev first), named by row_name. [] on failed."""
    if r.failure:
        return []
    out = project_rows(r)
    for v in views(r):
        out += [(row_name(i, v.env), s, a) for i, s, a in environment_rows(v)]
    for v in out_views(r):
        # Stage 6.3c: the one row of each environment taken out after dev (hom), after
        # the rows of the declared environments (and after dev's, taken out too).
        row = environment_out_row(v)
        if row is not None:
            out.append(row)
    return out


# ---------------------------------------------------------------------------
# Deciding: status, outputs, pending


def _row(items, name):
    for row in items:
        if row[0] == name:
            return row
    return None


def _rows_of(items, item):
    """The rows `item` of every environment, in the table's order."""
    return [row for row in items if row_of(row[0])[0] == item]


def status(r, items):
    if r.failure:
        return "failed"
    actions = [a for _, _, a in items]
    if all(a == NONE for a in actions):
        # Stage 6.2b: the grants not read hold the plan as the shared platform does, in
        # any environment.
        held = any(row[1] in (SHARED_PLATFORM, GRANTS_NOT_READ)
                   for row in _rows_of(items, "database"))
        return "pending" if held else "unchanged"
    if _row(items, "repository")[2] == "create":
        return "would-create"
    if any(a in WRITE_ACTIONS for a in actions):
        return "would-update"
    return "pending"


def exposes(r, items):
    if r.failure:
        return False
    if r.decl.visibility != "public":
        return False
    if not r.exists:
        return True
    visibility = _row(items, "visibility")
    return visibility is not None and visibility[1] == "differs"


def instance_state(r):
    if r.database is None or _failed(r.database):
        return None
    return _out(r.database).get("instanceState")


_WHY_RE = re.compile(r"[a-z][a-z ]{0,30}")


def grants_judged(r):
    """What the row `database` takes of the grants (stage 6.2b), from the one call of
    gcp-cloud-sql_database-describe of step 13a, or None when they were not looked at
    (the instance not running, the database absent, no read of the database) or the shape
    is not the skill's (as grants_lines, which then says nothing):
    {"read": False, "why": <sql_answer's word or None>} when the instance runs and they
    were not read; else {"read": True, "why": None, "open": bool, "others": int, "cannot":
    [the declared components whose user lacks CONNECT, TEMPORARY or CREATE, in the
    declaration's order]}. A `leaving` component (the removal's) changes nothing here."""
    if r.database is None or _failed(r.database):
        return None
    o = _out(r.database)
    grants = o.get("grants")
    if o.get("instanceState") != "running" or not isinstance(grants, dict):
        return None
    if grants.get("read") is False:
        why = grants.get("why")
        return {"read": False,
                "why": why if isinstance(why, str) and _WHY_RE.fullmatch(why) else None}
    is_open, others = grants.get("open"), grants.get("others")
    if grants.get("read") is not True or not isinstance(is_open, bool) \
            or not isinstance(others, int) or isinstance(others, bool) or others < 0:
        return None
    cannot = []
    users = o.get("users")
    names = r.decl.database_names
    if isinstance(users, list) and len(users) == len(names):
        for name, user in zip(names, users):
            held = user.get("grants") if isinstance(user, dict) else None
            if isinstance(held, dict) and any(held.get(k) is not True
                                              for k in ("connect", "temporary", "create")):
                cannot.append(name)
    return {"read": True, "why": None, "open": is_open, "others": others, "cannot": cannot}


def grants_output(r):
    """outputs.databaseGrants: what the row says of the grants, for project-apply and
    the owner. None when they were not looked at; the components only, never a user."""
    g = grants_judged(r)
    if g is None:
        return None
    if not g["read"]:
        return {"read": False, "why": g["why"], "open": None, "cannot": None, "others": None}
    return {"read": True, "why": None, "open": g["open"], "cannot": list(g["cannot"]),
            "others": g["others"]}


def grants_lines(r):
    """The lines of the grants of the database, under the table (stage 6.2a): only when
    gcp-cloud-sql_database-describe read them or said why not. Nothing found, or a shape
    that is not the skill's: no line. The skill's own lines of the `other` kind are
    relayed as it wrote them (they name the database and a grantee inside the instance,
    never an answer of Google); every other line is this module's."""
    if r.database is None or _failed(r.database):
        return []
    o = _out(r.database)
    grants = o.get("grants")
    if not isinstance(grants, dict):
        return []
    database = r.decl.database(r.env)
    if grants.get("read") is False:
        if grants.get("why") in GRANTS_ADMIN_WHYS:
            return [GRANTS_NOT_READ_LINE % database, GRANTS_ADMIN_LINE]
        return [GRANTS_AGAIN_LINE % database]
    if grants.get("read") is not True:
        return []
    out = []
    if grants.get("open") is True:
        out.append(GRANTS_OPEN_LINE % database)
    users = o.get("users")
    names = r.decl.database_names
    if isinstance(users, list) and len(users) == len(names):
        for name, user in zip(names, users):
            held = user.get("grants") if isinstance(user, dict) else None
            if isinstance(held, dict) and any(held.get(k) is not True
                                              for k in ("connect", "temporary", "create")):
                out.append(GRANTS_CANNOT_LINE % (name, database))
    others = grants.get("others")
    if isinstance(others, int) and not isinstance(others, bool) and others > 0:
        out.append(GRANTS_ATTENTION_LINE % database)
        for line in r.database.get("answer") or []:
            line = line.strip() if isinstance(line, str) else ""
            if line.endswith(GRANTS_OTHER_TAILS) and database in line and line not in out:
                out.append(line)
    return out


def database_output(r, items):
    d = r.decl
    if r.failure or d is None or not d.database_components:
        return None
    state = instance_state(r)
    row = _row(items, "database")
    components = _row(items, "components")
    start = bool(state == "stopped" and row is not None and row[2] == "create"
                 and not (components is not None and components[1] == NEEDS_GO))
    return {"name": d.database(r.env), "instanceState": state, "start": start,
            "components": list(d.database_names)}


def ci_variables(r):
    if r.failure:
        return None
    variables = _out(r.identity).get("ciVariables")
    image = _out(r.registry).get("imagePath")
    if not isinstance(variables, dict) or not image:
        return None
    return {"GCP_PROJECT_ID": variables.get("GCP_PROJECT_ID"),
            "GCP_WIF_PROVIDER": variables.get("GCP_WIF_PROVIDER"),
            "GCP_CI_ACCOUNT": variables.get("GCP_CI_ACCOUNT"),
            "GCP_IMAGE_PATH": image}


def urls(r):
    if r.failure or r.deploy is None:
        return None
    by = {s.get("component"): s for s in (_out(r.deploy).get("services") or [])
          if isinstance(s, dict)}
    out = {}
    for n in r.decl.names:
        s = by.get(n)
        if s and s.get("exists") is True and s.get("url"):
            out[n] = s["url"]
    return out


def addresses_output(r):
    """One item per declared address, in the declaration's order (the components', then
    the tenants'): its component, its host, its URL, its state, and the state of each of
    its two pieces as the skills gave it (all three None while the two pieces were not
    both read). A tenant's address also names its tenant and its environment, and its
    component is the holder's: the component that has the project's address."""
    read = dict((a.host, a) for a in (addresses_read(r) or []))
    of_tenants = tenant_hosts(r.decl, r.values["domain"]) if r.hosts else {}
    out = []
    for c, h, _s in r.hosts:
        a = read.get(h)
        x = {"component": c, "host": h, "url": "https://%s" % h,
             "state": a.state if a else None,
             "mapping": a.mapping if a else None,
             "record": a.record if a else None}
        if h in of_tenants:
            x["tenant"] = of_tenants[h][1]
            x["environment"] = of_tenants[h][0]
        out.append(x)
    return out


def not_declared_found(r):
    """[{host, mapping, record}], sorted by host, each host once: a mapping of the GCP
    project of dev whose host is not a declared host (`mapping` true), and a DNS record
    marked with the project, of any type, whose name is not a declared host (`record`
    its type; the types, sorted and joined by `, `, when a name has several). [] when
    there is none, or when nothing was read. A list that was not read adds nothing: only
    what was seen is told."""
    declared = set(h for _c, h, _s in r.hosts)
    found = {}
    for h in listed_mappings(r) or []:
        if h not in declared:
            found.setdefault(h, {"mapping": False, "types": []})["mapping"] = True
    if r.listed_records_state == RECORDS_READ:
        for name, kind in _listed_records(r.listed_records, r.listed_domain) or []:
            if name not in declared and records_environment(r, name):
                types = found.setdefault(name, {"mapping": False, "types": []})["types"]
                if kind not in types:
                    types.append(kind)
    return [{"host": h, "mapping": found[h]["mapping"],
             "record": ", ".join(sorted(found[h]["types"])) or None}
            for h in sorted(found)]


def host_environment(host, project, domain):
    """The environment an address of `project` under `domain` names by the label just
    before the domain (`<project>-...-<environment>`), or None."""
    if not host.endswith("." + domain):
        return None
    label = host[:-len(domain) - 1].split(".")[-1]
    for environment in DECLARED_ENVIRONMENTS:
        if label.startswith(project + "-") and label.endswith("-" + environment):
            return environment
    return None


def records_environment(r, name):
    """Whether a DNS record marked with the project, listed by cloudflare_record-list
    (which lists the project's records of every environment), is told in r's
    environment (stage 6.3a): with one environment declared, every one that names it or
    names no environment (a record of an environment taken out of the file by hand is
    not seen: it stays); with more, the names of r's environment, and in the first
    environment's also those that name no declared environment, so that each record is
    told once, by one environment. Stage 6.3c: in an environment taken out that is
    read on a fork (hom, read_taken_out), only the names of that environment: a record
    of another environment, or of none, is never told in its removal."""
    d = r.decl
    if r.main is not r and r.environment_out:
        return host_environment(name, d.name, r.listed_domain) == r.env
    environments = d.environment_names
    if len(environments) < 2:
        return host_environment(name, d.name, r.listed_domain) in (None, r.env)
    named = host_environment(name, d.name, r.listed_domain)
    if named in environments:
        return named == r.env
    return r.env == environments[0]


def not_declared(r):
    """not_declared_found, each entry with its `removal` (stage 6.1a): `removable` (the
    plan removes it, under confirmRemove), `blocked` (a piece is not the tooling's: for
    the owner) or `unread` (a piece could not be read: nothing of it is removed)."""
    classes = removal_classes(r)
    return [dict(x, removal=classes[x["host"]]) for x in not_declared_found(r)]


def addresses_text(hosts):
    """`the address <host>`, or `the addresses <host>, <host>`."""
    return "the address%s %s" % ("" if len(hosts) == 1 else "es", ", ".join(hosts))


def not_declared_lines(r, removal=None):
    """The lines of what is no longer declared, after the other address lines: a failed
    read of either list; then the hosts the plan removes, with the confirmation it
    needs; then the hosts with a piece that is not the tooling's, what removes each,
    for the owner; then the hosts one of whose pieces was not read. `removal`: what
    gives the lines of what the plan removes (removes_lines by default; an environment
    taken out says them itself, in its own line)."""
    said = removal or removes_lines
    if r.listed is None:
        # Stage 6.1c-1: no host and no component no longer declared is removed without
        # the mappings; a declared component's database access and the database are.
        return said(r)
    out = []
    unread = []
    if listed_mappings(r) is None:
        unread.append(in_environment(MAPPINGS_UNREAD, r.env))
    if r.listed_records_state == RECORDS_FAILED:
        unread.append(RECORDS_UNREAD % r.decl.name)
    if unread:
        out.append(NOT_DECLARED_UNREAD_LINE % ", and ".join(unread))
    entries = not_declared(r)
    if not entries:
        if not unread and records_unread(r):
            # An environment taken out, no mapping found, and a key Cloudflare refuses.
            out.append(RECORDS_NOT_READ_KEY)
        return out + said(r)
    not_read = ""
    if r.listed_records_state == RECORDS_KEY:
        not_read = " " + RECORDS_NOT_READ_KEY
    elif r.listed_records_state == RECORDS_PLUGIN:
        not_read = " " + RECORDS_NOT_READ_PLUGIN
    out += said(r)
    blocked = [x for x in entries if x["removal"] == BLOCKED]
    if blocked:
        line = NOT_DECLARED_LINE % ", ".join(x["host"] for x in blocked)
        out.append(line + not_read + " " + OWNER_ONLY)
        for x in blocked:
            parts = []
            if x["mapping"]:
                parts.append(REMOVE_MAPPING % (x["host"], r.decl.region, r.project_id))
            if x["record"]:
                parts.append((REMOVE_RECORDS if ", " in x["record"] else REMOVE_RECORD)
                             % (x["record"], x["host"], r.listed_domain))
            out.append(REMOVE_LINE % (x["host"], ", and ".join(parts)))
        out.append(NOTHING_REMOVED_LINE)
    left = [x["host"] for x in entries if x["removal"] == UNREAD]
    if left:
        line = NOT_READ_WHOLE_LINE % ", ".join(left)
        if not_read:
            line += not_read
        elif r.listed_records_state == RECORDS_READ:
            # Both lists were read: a call in mode=plan failed, or did not name them.
            line += " " + REMOVAL_READ_FAILED
        out.append(line)
    return out


PIECE_WORDS = (("service", "its service"), ("roles", "its roles"),
               ("user", "its database user"), ("account", "its account"),
               ("images", "its images"))


def _pieces_text(r, n, pieces):
    unsure = users_unsure(r)
    words = []
    for piece, word in PIECE_WORDS:
        if piece in pieces:
            words.append(word + (" if it exists" if piece == "user" and n in unsure
                                 else ""))
    return ", ".join(words)


def removes_lines(r):
    """The lines of what the plan removes, with the confirmation it needs: the components
    no longer declared (stage 6.1b), each with what of it goes, and the hosts, in one
    sentence; the database access of each declared component that loses it (with the
    line that its service keeps its database settings), and the database (stage
    6.1c-1), each in its own; the start's cost line when the run starts
    the stopped instance; then what stays, and why."""
    components, hosts = removed_components(r), removes(r)
    pieces = leftover_pieces(r)
    confirmation = ",".join(confirmed_removes(r))
    out = []
    if components or hosts:
        what = ["the component %s (%s)" % (n, _pieces_text(r, n, pieces[n]))
                for n in components]
        if hosts:
            what.append(addresses_text(hosts))
        out.append(REMOVES_LINE % (_and(what), confirmation))
    for n in access_removed(r):
        out.append(ACCESS_REMOVES_LINE % (n, _pieces_text(r, n, pieces[n]),
                                          confirmation))
        out.append(SETTINGS_KEPT_LINE)
    database = database_removed(r)
    if database:
        out.append((DATABASE_REMOVES_IF_LINE if database_unsure(r) else DATABASE_REMOVES_LINE)
                   % (database, confirmation))
    if removal_start(r):
        out.append(START_LINE)
    return out + leftover_lines(r)


def leftover_lines(r):
    """What of the components no longer declared, of the declared ones' database access,
    of the database and of the images stays, and why: an account that holds more than
    the tooling gave it, an account that waits for its user, a role or a user that is
    not the tooling's, a copies bucket that is not ready, a read that failed, an image
    whose name is not a component's."""
    if r.failure or r.decl is None:
        return []
    d = r.decl
    out = []
    pieces = leftover_pieces(r)
    held = held_components(r)
    entries = component_removals(r)
    accounts = accounts_read(r)
    roles, users = roles_read(r), users_read(r)
    own = evidence(r)
    # An environment taken out (stage 6.1c-2) removes no account: it goes with the project.
    for n in [] if r.environment_out else leftover_names(r):
        if n in held:
            continue
        x = entries.get(n) if n in removal_candidates(r) else accounts.get(n)
        account = (x or {}).get("account")
        if x is not None and n in removal_candidates(r) and x.get("state") in (
                "failed", BLOCKED):
            continue
        if account == "kept":
            out.append(KEPT_LINE % n)
        elif account in (REMOVABLE, "kept-database") and "account" not in pieces.get(n, []):
            out.append(ACCOUNT_WAITS_LINE % n)
    for n in access_components(r):
        if (roles.get(n) or {}).get("state") == ATTENTION:
            out.append(ROLES_CONDITION_LINE % n)
        if (users.get(n) or {}).get("state") == ATTENTION:
            out.append(USER_OTHER_TYPE_LINE % n)
    unread = [n for batch, result in r.access_roles if _failed(result) for n in batch]
    if unread:
        out.append(ACCESS_UNREAD_LINE % ", ".join(unread))
    state = instance_state_read(r)
    if own and (state is None or state not in ("running", "stopped")):
        # Evidence, and the users not read: said, never removed.
        if state is None:
            out.append(USERS_UNREAD_LINE % ", ".join(own))
        else:
            out.append(USERS_NOT_READ_LINE % state)
    result = r.database_removal
    if result is not None:
        o = _out(result)
        if _failed(result):
            out.append(DATABASE_UNREAD_LINE % d.database(r.env))
        elif o.get("state") in (REMOVABLE, "not-read") and o.get("copies") != AS_DECLARED:
            out.append(COPIES_NOT_READY_LINE)
    for result in (r.images_listed, r.images_removal):
        if result is not None and _failed(result):
            out.append(IMAGES_UNREAD_LINE % d.name)
            break
    others = _out(r.images_listed).get("otherPackages") if r.images_listed else None
    if isinstance(others, list) and not _failed(r.images_listed):
        out += [OTHER_IMAGE_LINE % (x, d.name) for x in others if isinstance(x, str)]
    return out


def closes_undeclared_lines(r):
    return [CLOSES_UNDECLARED_LINE % ("%s-%s" % (r.decl.name, n))
            for n in closes_undeclared(r)]


def undeclared_lines(r):
    """The lines of the services no longer declared that the plan neither closes nor
    removes, after what is no longer declared of the addresses: a component of the
    tooling's held by its addresses or not read whole, then each service that is not
    the tooling's (and whether it lets everyone in). They change no row and no
    status: they are for the owner."""
    d = r.decl
    out = []
    entries = component_removals(r)
    held = held_components(r)
    closing = closes_undeclared(r)
    for n in removal_candidates(r):
        service = "%s-%s" % (d.name, n)
        x = entries.get(n)
        if n in held:
            if held[n] == HOSTS_UNREAD:
                out.append(HELD_UNREAD_LINE % n)
            else:
                out.append(HELD_LINE % (n, addresses_text(held[n]),
                                        "is" if len(held[n]) == 1 else "are"))
        elif x is None or x.get("state") == "failed":
            out.append(UNDECLARED_UNREAD_LINE % service)
        elif (x.get("state") == BLOCKED and x.get("reason") == "not-closed"
              and n not in closing):
            out.append(UNDECLARED_NOT_CLOSED_LINE % service)
    for n in leftover_names(r):
        # Stage 6.1c-1: an account left or an image, of a component with no service.
        if n in held and n not in removal_candidates(r):
            if held[n] == HOSTS_UNREAD:
                out.append(HELD_UNREAD_LINE % n)
            else:
                out.append(HELD_LINE % (n, addresses_text(held[n]),
                                        "is" if len(held[n]) == 1 else "are"))
    listed = dict((x["name"], x) for x in undeclared_services(r))
    for name in not_tooling(r):
        out.append(NOT_TOOLING_LINE % name)
        x = listed.get(name)
        if x is not None and not x["tooling"]:
            if x.get("publicMembers") is True:
                out.append(LETS_EVERYONE_IN_LINE)
            elif x.get("publicMembers") is None:
                out.append(POLICY_UNREAD_LINE)
    return out


def removals_row(r):
    """The row of what the plan removes, or None when it removes nothing: the
    components (stage 6.1b), then the addresses."""
    c, n = len(removed_components(r)), len(removes(r))
    access, database = access_removed(r), database_removed(r)
    if not c and not n and not access and not database:
        return None
    parts = []
    if c:
        parts.append("%d component%s" % (c, "" if c == 1 else "s"))
    if n:
        parts.append("%d address%s" % (n, "" if n == 1 else "es"))
    states = ["%s no longer declared" % " and ".join(parts)] if parts else []
    if access:
        # Stage 6.1c-1: a declared component that no longer uses the database.
        states.append("the database access of %s" % ", ".join(access))
    if database:
        states.append("the database %s" % database)
    return ("removals", ", ".join(states), "remove")


def undeclared_row(r):
    """The row of the tooling's services no longer declared that are open (stage
    6.1b), or None when there is none: project-apply closes them at once."""
    names = closes_undeclared(r)
    if not names:
        return None
    return (UNDECLARED_ITEM, "open: %s" % ", ".join("%s-%s" % (r.decl.name, n)
                                                    for n in names), "close")


def folder_removes(r, caller):
    """The hosts that the repository's copy of the declaration declares (a component's
    address, a tenant's) and the folder's declaration no longer does, sorted: what
    applying the folder's change, once merged, removes. [] when there is none; None
    when the copy or the domain could not be read. Only for a folder whose declaration
    differs from the copy."""
    d = r.decl
    if _out(r.checkout).get("state") != "differs":
        return []
    if r.repository_addresses is None:
        return None
    if not r.repository_addresses:
        return []
    domain = r.values.get("domain")
    if not domain:
        try:
            domain = Defaults(caller.defaults_path()).get("domain", "str")
        except Invalid:
            return None
    # Every environment the folder declares, dev first (stage 6.3a); for an environment
    # taken out, dev's. An environment after the first that the copy does not declare
    # made no address: none of its hosts is named.
    environments = d.environment_names or [TAKEN_OUT]
    environments = environments[:1] + [e for e in environments[1:]
                                        if e in (r.repository_environments or [])]
    taken = []
    for environment in environments:
        copy = {"name": d.name,
                "components": [{"name": n, "address": a}
                               for n, a in sorted(r.repository_addresses.items())
                               if a in ADDRESS_VALUES],
                "environments": {environment: {"tenants": [
                    t for t in (copy_tenants(r, environment) or [])
                    if _TENANT.fullmatch(t)]}}}
        declared = set(h for _c, h, _s in declared_hosts(d, environment, domain))
        taken += [(c, h) for c, h, _s in declared_hosts(copy, environment, domain)
                  if h not in declared and _HOST.fullmatch(h)]
    for c, h in taken:
        r.copy_hosts.setdefault(c, [])
        if h not in r.copy_hosts[c]:
            r.copy_hosts[c].append(h)
    for c in r.copy_hosts:
        r.copy_hosts[c].sort()
    return sorted(set(h for _c, h in taken))


def folder_removes_lines(r):
    """The proposal's sentences of what applying the change, once merged, removes: each
    component it takes out (stage 6.1b), then the addresses it takes away that are not
    a component's taken out (those are said with their component)."""
    if declaration_row(r)[2] != "propose":
        return []
    if environment_out(r.decl) and r.repository_environments:
        # Stage 6.1c-2: the change takes the environment out, and one sentence stands
        # for all of it.
        return environment_folder_lines(r)
    out = component_removes_lines(r)
    theirs = set(h for c in components_removed(r) for h in r.copy_hosts.get(c["name"], []))
    hosts = [h for h in r.folder_removes or [] if h not in theirs]
    if hosts:
        out.append(FOLDER_REMOVES_LINE % addresses_text(hosts))
    return out + database_off_lines(r)


def database_off_lines(r):
    """Stage 6.1c-1: the proposal's sentences of a change that takes `"database": true`
    off a component the repository's copy declares with it (its access goes), and of
    one that leaves no component with it (the database goes, after its copy). Only when
    both declarations have environments."""
    d = r.decl
    if (not r.repository_environments or not d.environments
            or r.repository_components is None):
        return []
    out = []
    for c in r.repository_components:
        x = [y for y in d.components if y["name"] == c["name"]]
        if c["database"] and x and x[0].get("database") is not True:
            out.append(ACCESS_FOLDER_LINE % c["name"])
    if r.repository_database_components and not d.database_components:
        # One line per environment the folder declares, dev first.
        for environment in d.environment_names:
            out.append(DATABASE_FOLDER_LINE % d.database(environment))
    return out


def _and(words):
    """`a`, `a and b`, `a, b and c`."""
    words = list(words)
    if len(words) < 2:
        return "".join(words)
    return "%s and %s" % (", ".join(words[:-1]), words[-1])


def component_removes_lines(r):
    """For each component the change takes out, what applying it after the merge
    removes, under confirmRemove: its service, a database component's roles and
    database user (stage 6.1c-1), its account and its addresses; and, when the
    repository's copy declares it public, that its service is closed at once by this
    run (it is in `closes`). Only when both declarations have environments: without one
    there is no service, or nothing removes it."""
    if not r.repository_environments or not r.decl.environments:
        return []
    out = []
    for c in components_removed(r):
        n = c["name"]
        parts = ["its service"]
        if c["database"]:
            parts += ["its roles", "its database user"]
        parts.append("its account")
        hosts = r.copy_hosts.get(n, [])
        if hosts:
            parts.append("its address%s %s" % ("" if len(hosts) == 1 else "es",
                                               ", ".join(hosts)))
        out.append(COMPONENT_REMOVES_LINE % (n, _and(parts)))
        if c["public"] and n in closes(r):
            out.append(CLOSED_AT_ONCE_LINE)
    return out


# The keys of outputs that are the project's: the block of a later environment
# (outputs.environments) is the same function's block on its fork without them.
PROJECT_OUTPUTS = ("project", "repository", "visibility", "exposes", "items", "generate",
                   "checks", "changed", "repositoryEnvironments",
                   "repositoryDatabaseComponents", "ciDeployComponents", "defaultBranch",
                   "repositoryAddresses", "settingsFile", "repositoryPublic",
                   "folderRemoves", "componentsRemoved", "closes", "ciPromoted",
                   "ciPromotedComponents")


def outputs(r, items):
    """The result block: environment_outputs of the first environment, today's block for
    dev, byte for byte. With a later environment declared (stage 6.3a) it gains
    `environments`, {name: that environment's block without the project's keys}, and
    `removes` and `opens` become the union of every environment's, each name once, in
    today's order: they are what a confirmation is compared with."""
    out = environment_outputs(r, items)
    later = later_views(r)
    outs = [v for v in out_views(r) if environment_found(v) or environment_closes(v)]
    if r.failure is not None:
        # Stage 6.3c: an environment taken out after dev whose services were read before
        # the failure: its entry, for project-apply's close and nothing else.
        closing = [v for v in outs if environment_closes(v)]
        if closing:
            out["environments"] = dict((v.env, taken_out_outputs(v)) for v in closing)
        return out
    if not later and not outs:
        return out
    every = [r] + later + outs
    environments = dict(
        (v.env, dict((k, x) for k, x in environment_outputs(v, view_items(items, v.env))
                     .items() if k not in PROJECT_OUTPUTS)) for v in later)
    for v in outs:
        environments[v.env] = taken_out_outputs(v)
    out["environments"] = environments
    union = union_removes(every)
    if union:
        out["removes"] = union
    if later and r.decl.public_names:
        out["opens"] = confirmed_opens(r)
    return out


def taken_out_outputs(v):
    """Stage 6.3c: the entry of outputs.environments of an environment taken out after
    dev (a fork of out_views), what project-apply needs to remove it, always these
    keys: `declared` false; `environment`, {name, projectId} of its GCP project while it
    is there (as outputs.environment of dev taken out), else None; `removes`, its own
    names (removal_entries: env:<name>, then its database); `removal`, as
    outputs.removal of dev taken out (removal_output), None when `removes` is empty;
    `notDeclared`, its hosts no longer declared with their removal (not_declared);
    `closes`, the components of its tooling's services that are open
    (environment_closes). A plan that failed keeps only `environment` and `closes`, when
    its services were read before the failure."""
    failed = v.main.failure is not None or v.failure is not None
    closing = environment_closes(v)
    checked = project_checked(v)
    environment = None
    if (not failed and environment_found(v) and checked is not None
            and checked[0] != "absent") or (failed and closing):
        environment = {"name": v.env, "projectId": v.project_id}
    removes = [] if failed else removal_entries(v)
    return {"declared": False, "environment": environment, "removes": removes,
            "removal": removal_output(v) if removes else None,
            "notDeclared": [] if failed else not_declared(v), "closes": closing}


def union_removes(every):
    """The union of the removal_entries of the Reads of `every` environment, each name
    once, in today's order: the components (no longer declared, and the declared ones
    whose database access goes), sorted; then each environment's database, in the
    environments' order; then the hosts, sorted. Stage 6.3c: before them, the name of
    each environment taken out (`env:dev`, then `env:hom`); its database is one of the
    databases, and nothing else of it is named."""
    names, components, databases, hosts = [], set(), [], set()
    for v in every:
        entries = removal_entries(v)
        if not entries:
            continue
        if v.environment_out:
            # Stage 6.3c: an environment taken out, by its one name (environments
            # first, in order), its database apart.
            names.append(entries[0])
            for database in entries[1:]:
                if database not in databases:
                    databases.append(database)
            continue
        components |= set(removed_components(v) + access_removed(v))
        database = database_removed(v)
        if database and database not in databases:
            databases.append(database)
        hosts |= set(removes(v))
    return names + sorted(components) + databases + sorted(hosts)


def confirmed_removes(r):
    """What confirmRemove must name, whole: the union of every declared environment's
    removal_entries (union_removes) when there is more than one, else r's own. Stage
    6.3c: the environments taken out after dev (out_views) count as more."""
    later = later_views(r.main)
    outs = out_views(r.main)
    if not later and not outs:
        return removal_entries(r)
    return union_removes([r.main] + later + outs)


def confirmed_opens(r):
    """What confirmPublic must name, whole: the union of every declared environment's
    opens, sorted, when there is more than one, else r's own."""
    later = later_views(r.main)
    if not later:
        return opens(r)
    return sorted(set(n for v in [r.main] + later for n in opens(v)))


def environment_outputs(r, items):
    """The result block of the environment r.env, with `items` the project's rows and
    that environment's by today's names."""
    d = r.decl
    failed = r.failure is not None
    environment = None
    if d is not None and d.environments and not failed:
        pid = None
        if r.environment is not None and _out(r.environment).get("exists") is True:
            pid = _out(r.environment).get("projectId")
        environment = {"name": r.env, "projectId": pid}
    elif d is not None and not failed and r.environment_out and environment_found(r) \
            and project_checked(r) is not None and project_checked(r)[0] != "absent":
        # Stage 6.1c-2: the GCP project of an environment taken out, while it is there.
        environment = {"name": r.env, "projectId": r.project_id}
    elif d is not None and failed and environment_closes(r):
        # A plan that failed after it read the services of an environment taken out:
        # the GCP project they are open in, for project-apply's close and nothing else.
        environment = {"name": r.env, "projectId": r.project_id}
    ci_ran = r.ci is not None and not _failed(r.ci)
    out = _outputs(r, items, d, environment, ci_ran)
    if d is not None and ci_ran and d.version_of(PROMOTED):
        # Stage 6.3b, only when hom has a version: the promotion step 15 passed to
        # github_ci-setup (none: null, and the components [] or, unread, null), which
        # project-apply passes back through ci_args.
        promoted = promoted_components(r)
        out["ciPromoted"] = d.version_of(PROMOTED) if promoted else None
        out["ciPromotedComponents"] = promoted
    if d is not None and d.address_names and not failed:
        # Only for a declaration with an address: without one the block is what it was.
        out["addresses"] = addresses_output(r)
        out["repositoryAddresses"] = r.repository_addresses
        if tenants(d, r.env):
            # Only for a declaration with tenants: the tenants of the repository's copy
            # (None when the copy could not be read).
            out["repositoryTenants"] = r.repository_tenants
    if d is not None and not failed:
        # Only when something is there and no longer declared: without it the block is
        # what it was.
        entries = not_declared(r)
        if entries:
            out["notDeclared"] = entries
        if removal_entries(r):
            # Only when the plan removes something: what confirmRemove must name, the
            # components (stage 6.1b), then the database (stage 6.1c-1), then the hosts;
            # and, beside it, each component's pieces, the database and whether the run
            # starts the stopped instance for the removal.
            out["removes"] = removal_entries(r)
            out["removal"] = removal_output(r)
        if closes_undeclared(r):
            # Stage 6.1b: the tooling's services no longer declared that are open.
            out["closesUndeclared"] = closes_undeclared(r)
        if not_tooling(r) and not r.environment_out:
            # (In an environment taken out, the project's check names such a service.)
            out["notTooling"] = not_tooling(r)
        if r.folder_removes and declaration_row(r)[2] == "propose":
            # Only for a folder's change, not merged, that takes an address away (every
            # such address, those of a component taken out included).
            out["folderRemoves"] = list(r.folder_removes)
        if components_removed(r):
            # Stage 6.1b: the components that change takes out, for project-apply,
            # which removes their generated files in the same proposal.
            # `files`: false when its folder is still a declared component's, whose
            # files are never removed.
            out["componentsRemoved"] = [
                {"name": c["name"], "path": c["path"], "version": c["version"],
                 "database": c["database"], "files": not keeps_folder(r, c)}
                for c in components_removed(r)]
    if d is not None and not failed and r.settings_file != SETTINGS_AS_DECLARED:
        # Only when the settings file of the folder is not as declared: without it the
        # block is what it was.
        out["settingsFile"] = r.settings_file
    if d is not None and not failed and (d.public_names or r.repository_public):
        # Only for a declaration with a public component, or one whose repository's
        # copy has one: without either the block is what it was.
        out["repositoryPublic"] = r.repository_public
    if d is not None and not failed and d.public_names:
        states = public_states(r)
        out["public"] = [{"component": n, "state": states.get(n),
                          "addresses": public_addresses(r, n)} for n in d.public_names]
        out["opens"] = opens(r)
    if d is not None and closes(r) and (not failed or environment_out(d)):
        # (closes() is empty for a failed plan, but for an environment taken out whose
        # services were read before the failure.)
        out["closes"] = closes(r)
    if d is not None and not failed and r.env == PROMOTED and d.environments:
        # Stage 6.3b: the version hom is declared to run (null before the first
        # promotion), right after `environment`.
        keys = list(out)
        at = keys.index("environment") + 1
        out = dict([(k, out[k]) for k in keys[:at]] + [("version", d.version_of(PROMOTED))]
                   + [(k, out[k]) for k in keys[at:]])
    return out


def public_lines(r):
    """The lines of the components declared public, after the services' own: what the
    plan would open, with the confirmation it needs and every address that would answer
    with no login, then what is open as declared, with nothing to do."""
    states = public_states(r)
    out = []
    opening = opens(r)
    if opening:
        out.append(OPENS_LINE % (", ".join(opening), ",".join(confirmed_opens(r))))
        for n in opening:
            out.append(OPENS_AT_LINE % (n, ", ".join(public_addresses(r, n))))
    for n in r.decl.public_names:
        if states.get(n) == "open":
            out.append(PUBLIC_LINE % (n, ", ".join(public_addresses(r, n))))
    return out


def closes_lines(r):
    names = closes(r)
    if not names:
        return []
    if environment_out(r.decl):
        return [ENVIRONMENT_CLOSES_LINE % ("%s-%s" % (r.decl.name, n)) for n in names]
    return [CLOSES_LINE % (", ".join(names),
                           "its service" if len(names) == 1 else "their services")]


def settings_file_lines(r, declaration):
    """The line of .claude/settings.json: a missing one, when the declaration is sent or
    proposed (project-apply then writes it and sends it with it); one that is not the
    tooling's, always, with what to add. It holds nothing and changes no row but the
    declaration's own (a missing file is a difference of the folder)."""
    if r.settings_file == SETTINGS_OTHER:
        return [SETTINGS_OTHER_LINE]
    if r.settings_file == SETTINGS_MISSING and declaration is not None \
            and declaration[2] in ("send", "propose"):
        return [SETTINGS_MISSING_LINE]
    return []


def left_open_lines(r):
    names = left_open(r)
    if not names:
        return []
    one = len(names) == 1
    line = LEFT_OPEN_LINE % (", ".join(names), "it" if one else "them",
                             "its service" if one else "their services")
    return [line + " " + OWNER_ONLY]


def _outputs(r, items, d, environment, ci_ran):
    return {
        "project": d.name if d else None,
        "repository": d.full if d else None,
        "visibility": d.visibility if d else None,
        "exposes": exposes(r, items),
        "items": [{"item": i, "state": s, "action": a} for i, s, a in items],
        "generate": any(a == "generate" for _, _, a in items),
        "checks": "ci" if ci_expected(r) else "none",
        "changed": list(_out(r.pull_request).get("changed") or []) if (
            r.pull_request is not None and not _failed(r.pull_request)) else [],
        "environment": environment,
        "repositoryEnvironments": r.repository_environments,
        "repositoryDatabaseComponents": r.repository_database_components,
        "ciVariables": ci_variables(r),
        "urls": urls(r),
        "ciDeployComponents": sorted(r.deploy_list or []) if ci_ran else None,
        "defaultBranch": r.ci_default_branch if ci_ran else None,
        # Stage 6.2b: what the row `database` says of the grants (grants_output).
        "databaseGrants": (grants_output(r) if database_output(r, items) is not None
                           else None),
        "database": database_output(r, items),
    }


def identity_how(r):
    """The ci identity's sentence, as a `how`: the cause and what the owner does."""
    parts = []
    for line in r.identity.get("answer") or []:
        line = line.strip()
        for tail in (", then run this again.", "."):
            if line.endswith(tail):
                line = line[:-len(tail)]
                break
        if line:
            parts.append(line)
    return "%s, then run /aleogr:project-plan again" % "; ".join(parts)


def registry_how(r, state):
    o = _out(r.registry)
    if state == "in another region":
        return OTHER_REGION_HOW % (r.decl.name, ", ".join(o.get("otherRegions") or []),
                                   r.decl.region)
    return NOT_DOCKER_HOW % (r.decl.name, r.decl.region, o.get("format"))


def _attention_item(result):
    for p in result.get("pending") or []:
        if isinstance(p, dict) and p.get("item") == "this folder needs attention":
            return p
    pending = result.get("pending") or []
    return pending[0] if pending else None


def pending(r, items, later=True):
    """The pending items: the project's, then r's environment's, then (`later`, the
    plan's own Reads only) those of each later environment, each named by
    pending_name."""
    if r.failure:
        return [pending_item(r.failure.item, r.failure.how)]
    out = []

    def add(item):
        if item is not None and item not in out:
            out.append(item)
    for x in project_pending(r, items) + environment_pending(r, items):
        add(x)
    for v in later_views(r) if later else []:
        for x in environment_pending(v, view_items(items, v.env)):
            add(dict(x, item=pending_name(x["item"], v.env)))
    for v in out_views(r) if later else []:
        # Stage 6.3c: an environment taken out after dev that is the owner's to fix.
        row = _row(items, environment_item(v.env))
        if row is not None and row[1] == TAKEN_OUT_STATE and row[2] == "fix by hand":
            add(pending_item(row[0], environment_how(v.env)))
    return out


def pending_name(item, environment):
    """The name of a pending item of `environment`: row_name's, but for an address's,
    whose host already names its environment."""
    if item.startswith("address: "):
        return item
    return row_name(item, environment)


def project_pending(r, items):
    out = []

    def add(item):
        if item is not None and item not in out:
            out.append(item)
    decl = _row(items, "declaration")
    if decl[2] == "merge it":
        pr = _out(r.pull_request).get("openPullRequest") or {}
        add(pending_item("pull request #%s is open" % pr.get("number"),
                         "merge %s, then run /aleogr:project-apply confirm=yes" % pr.get("url")))
    if decl[2] == "fix the folder":
        if _out(r.checkout).get("state") == "needs-attention":
            add(_attention_item(r.checkout))
        else:
            add(_attention_item(r.pull_request))
    components = _row(items, "components")
    if components is not None and components[2] == "fix the folder":
        for _, res in r.go_setup:
            if res.get("status") == "pending":
                for p in res.get("pending") or []:
                    add(p)
    for c, res in r.go_setup:
        if c.get("database") is True and _out(res).get("route") == "manual":
            for p in res.get("pending") or []:
                if isinstance(p, dict) and p.get("item") == "route":
                    add(p)
    if components is not None and components[1] == NEEDS_GO:
        add(pending_item("go", GO_HOW))
    ci = _row(items, "ci")
    if ci is not None and ci[2] == "fix by hand":  # only the promoted commit unread
        add(pending_item("ci", PROMOTED_UNREADABLE_HOW % promotion_why(r)))
    return out


def environment_pending(r, items):
    """The pending items of the environment r.env, by today's names, with `items` its
    rows by today's names."""
    out = []

    def add(item):
        if item is not None and item not in out:
            out.append(item)
    registry = _row(items, "registry")
    if registry is not None and registry[2] == "fix by hand":
        add(pending_item("registry", registry_how(r, registry[1])))
    identity = _row(items, "ci identity")
    if identity is not None and identity[2] == "fix by hand":
        add(pending_item("ci identity", identity_how(r)))
    services = _row(items, "services")
    if services is not None and services[2] == "prepare the login":
        add(pending_item("login", LOGIN_HOW))
    addresses = _row(items, "addresses")
    if addresses is not None and addresses[2] == PREPARE_PLATFORM:
        add(pending_item("dns key", KEY_HOW))
    if addresses is not None and addresses[2] == "fix by hand":
        for host, how, _line in address_hows(r):
            add(pending_item("address: %s" % host, how))
    taken_out = _row(items, environment_item(r.env))
    if (taken_out is not None and taken_out[1] == TAKEN_OUT_STATE
            and taken_out[2] == "fix by hand"):
        add(pending_item(environment_item(r.env), environment_how(r.env)))
    database = _row(items, "database")
    if database is not None and database[1] == TOO_LONG:
        for n, length in too_long_users(r):
            add(pending_item("database", in_environment(TOO_LONG_HOW % (n, length), r.env)))
    if database is not None and database[1] == SHARED_PLATFORM:
        add(pending_item("database", SHARED_HOW % ", ".join(r.decl.database_names)))
    if database is not None and database[1] == ATTENTION:
        add(pending_item("database", GRANTS_ATTENTION_HOW % r.decl.database(r.env)))
    if database is not None and database[1] == GRANTS_NOT_READ:
        g = grants_judged(r) or {}
        add(pending_item("database", (GRANTS_ADMIN_HOW if g.get("why") in GRANTS_ADMIN_WHYS
                                      else GRANTS_AGAIN_HOW) % r.decl.database(r.env)))
    return out


def resources(r):
    if r.decl is not None and r.exists:
        return [{"type": "repository", "id": r.decl.full, "name": r.decl.repo_name}]
    return []


class Plan(object):
    """What the plan decided: the Reads it came from, the rows, the status, the outputs,
    the pending items and the resources. project-apply takes this object.

    `environments`: the declared environments, dev first ([] without `environments`).
    of(environment) gives one environment's plan; project-apply reads an environment only
    through it."""

    def __init__(self, reads, items, status, outputs, pending, resources,
                 environments=None, taken_out=None):
        self.reads = reads
        self.items = items
        self.status = status
        self.outputs = outputs
        self.pending = pending
        self.resources = resources
        self.environments = list(environments or [])
        # Stage 6.3c: the environments taken out after dev that the plan found (hom),
        # in order: out_of(environment) gives each one's plan.
        self.taken_out = list(taken_out or [])
        self._of = {}

    @property
    def failure(self):
        return self.reads.failure

    def of(self, environment):
        """The plan of one declared environment: its `reads`, its `outputs`
        (environment_outputs on its Reads) and its `pending` (the project's and its own,
        by today's names), and as `items` the project's rows followed by its own rows by
        today's names (view_items). The status is judged on those rows. The plan itself
        for a declaration with one environment, and for a failed plan."""
        if environment not in self.environments:
            raise ValueError("not a declared environment: %r" % (environment,))
        if self.failure is not None or len(self.environments) == 1:
            return self
        if environment not in self._of:
            v = self.reads.view(environment)
            items = view_items(self.items, environment)
            self._of[environment] = Plan(
                v, items, status(v, items), environment_outputs(v, items),
                pending(v, items, later=False), self.resources, [environment])
        return self._of[environment]

    def out_of(self, environment):
        """Stage 6.3c: the plan of an environment taken out after dev (one of
        `taken_out`): its fork as `reads`, as `items` the project's rows and its own
        row (view_items), as `outputs` its entry of outputs.environments
        (taken_out_outputs: the keys `environment`, `removes`, `removal`, `notDeclared`
        and `closes` of dev taken out, with `declared` false), its `pending`, and no
        declared environment."""
        if environment not in self.taken_out:
            raise ValueError("not an environment taken out: %r" % (environment,))
        key = ("out", environment)
        if key not in self._of:
            v = [x for x in out_views(self.reads) if x.env == environment][0]
            items = view_items(self.items, environment)
            self._of[key] = Plan(v, items, status(v, items), taken_out_outputs(v),
                                 pending(v, items, later=False), self.resources, [])
        return self._of[key]


def decide(r):
    items = rows(r)
    environments = r.decl.environment_names if r.decl is not None else []
    outs = [v.env for v in out_views(r) if environment_found(v) or environment_closes(v)]
    return Plan(r, items, status(r, items), outputs(r, items), pending(r, items),
                resources(r), environments, outs)


def plan(args, ctx, caller=None, again=None):
    """The whole plan, read and decided, not printed. `again`: the command the owner ran
    when another skill invokes the plan (project-apply), for the sentence of a tool that
    is not ready; by default the plan's own, /aleogr:project-plan."""
    return decide(gather(args, caller or Caller(ctx), again))


# ---------------------------------------------------------------------------
# Printing


def _lines_under(p):
    r = p.reads
    d = r.decl
    items = p.items
    row = (lambda name: _row(items, name))
    out = []
    visibility = row("visibility")
    if visibility[2] == "update":
        out.append("visibility: needs confirmVisibility=%s" % d.visibility)
    if p.outputs["exposes"]:
        out.append(EXPOSES_LINE)
    if row("protection")[1] == "not available on this plan":
        out.append(UNAVAILABLE_PUBLIC_LINE if (visibility[1] == "differs"
                                              and d.visibility == "public")
                   else UNAVAILABLE_LINE)
    decl = row("declaration")
    if decl[2] in ("merge it", "fix the folder"):
        how = [x for x in p.pending if x["item"].startswith("pull request #")
               or x["item"] == "this folder needs attention"]
        if how:
            out.append("%s: %s; project-apply stops until it is done."
                       % (_capital(how[0]["item"]), how[0]["how"]))
    out += closes_lines(r)
    out += left_open_lines(r)
    out += folder_removes_lines(r)
    out += settings_file_lines(r, decl)
    components = row("components")
    if components is not None and components[2] == "fix the folder":
        for _, res in r.go_setup:
            if res.get("status") == "pending":
                for x in res.get("pending") or []:
                    out.append("%s: %s; project-apply stops until it is done."
                               % (x["item"], x["how"]))
    ci = row("ci")
    if (components is not None and components[2] == "generate") or (
            ci is not None and ci[2] == "generate"):
        out.append(GENERATE_LINE)
    if ci is not None and ci[2] == "generate" and d.environments:
        listed = r.deploy_list or []
        if listed:
            out.append("ci.yml is generated with the deploy jobs of %s for %s."
                       % (TAKEN_OUT, ", ".join(listed)))
        else:
            out.append("ci.yml is generated without deploy jobs.")
        promoted = promoted_components(r) if listed else []
        if promoted:
            # Stage 6.3b: the jobs of hom, at the promoted commit.
            out.append(PROMOTED_JOBS_LINE % (", ".join(c.split(":", 1)[0] for c in promoted),
                                             d.version_of(PROMOTED)[:7]))
        later = [n for n in d.names if n not in listed]
        if later:
            out.append("The deploy job of %s comes once its service exists." % ", ".join(later))
    if ci is not None and ci[2] == "fix by hand":
        # Stage 6.3b: the promoted commit could not be read.
        how = [x for x in p.pending if x["item"] == "ci"]
        if how:
            out.append("%s. The owner does this by hand: project-apply does not."
                       % _capital(how[0]["how"]))
    environments = getattr(p, "environments", [])
    # Stage 6.3c: the lines of each environment taken out after dev (hom), after every
    # other environment's, under its name.
    outs = [(v.env, taken_out_lines(v)) for v in out_views(r)]
    outs = [(e, lines) for e, lines in outs if lines]
    if len(environments) > 1 or outs:
        # Stage 6.3b: the project's lines first, then each environment's under its name,
        # the first one's included.
        out += project_environment_lines(p)
        first = environments[0] if environments else TAKEN_OUT
        lines = environment_lines(p.of(first) if environments else p, out, project=False)
        if lines:
            out += ["In %s:" % first] + lines
    else:
        out += environment_lines(p, out)
    for environment in environments[1:]:
        lines = version_lines(d, environment)
        lines += environment_lines(p.of(environment), out, project=False)
        if lines:
            out += ["In %s:" % environment] + lines
    for environment, lines in outs:
        out += ["In %s:" % environment] + lines
    return out


def taken_out_lines(v):
    """Stage 6.3c: the lines of an environment taken out after dev (a fork of
    out_views), under `In <name>:`, in 6.1c-2's sentences and order for dev taken out:
    its open services (closed at once); the proposal's sentences of the change that
    takes it out, when that change is proposed; then what the plan removes of it and
    what stays (environment_out_lines). No version line: it is not declared."""
    out = environment_closes_lines(v)
    if declaration_row(v)[2] == "propose" and v.env in (v.repository_environments or []):
        out += environment_folder_lines(v)
    return out + environment_out_lines(v)


def environment_closes_lines(v):
    """The open services of an environment taken out, each in its line."""
    return [ENVIRONMENT_CLOSES_LINE % ("%s-%s" % (v.decl.name, n))
            for n in environment_closes(v)]


def version_lines(d, environment):
    """The first line under `In hom:` (stage 6.3b): the version the declaration promotes
    to it, or that none is promoted yet; none for another environment."""
    if environment != PROMOTED:
        return []
    version = d.version_of(PROMOTED)
    return [VERSION_LINE % version[:7] if version else NOT_PROMOTED_LINE]


def project_environment_lines(p):
    """The lines of the project that environment_lines(project=True) says among the first
    environment's (a route to add by hand, Go to install), said before any environment's
    when more than one is declared (stage 6.3b)."""
    r = p.reads
    out = []
    for c, res in r.go_setup:
        if c.get("database") is True and _out(res).get("route") == "manual":
            out.append(ROUTE_LINE % c["path"])
    components = _row(p.items, "components")
    if components is not None and components[1] == NEEDS_GO:
        out.append(GO_LINE % ", ".join(modules_to_add(r)))
    return out


def environment_lines(p, said, project=True):
    """The lines under the table of the environment of p.reads, p being its plan (Plan.of):
    its rows' lines, by the same functions as dev's. `project`: also the lines of the
    project that today's order puts among them (a route to add by hand, Go to install):
    the first environment's only. `said`: the lines already said, so that the start of
    the shared instance is said once."""
    r = p.reads
    d = r.decl
    items = p.items
    row = (lambda name: _row(items, name))
    components = row("components")
    out = []
    for name in ("registry", "ci identity"):
        x = row(name)
        if x is not None and x[2] == "fix by hand":
            how = [i for i in p.pending if i["item"] == name]
            if how:
                out.append("%s. The owner does this by hand: project-apply does not."
                           % _capital(how[0]["how"]))
    services = row("services")
    if services is not None and services[2] == "prepare the login":
        out.append(LOGIN_LINE)
    if services is not None and services[1].startswith("waiting for the first deploy: "):
        out.append((WAITING_PROMOTE_LINE if r.env == PROMOTED else WAITING_LINE)
                   % services[1][len("waiting for the first deploy: "):])
    out += public_lines(r)
    out += closes_undeclared_lines(r)
    out += _address_lines(r, row("addresses"))
    if r.environment_out:
        # Stage 6.1c-2: an environment taken out says everything in its own lines.
        out += environment_out_lines(r)
    else:
        out += not_declared_lines(r)
        out += undeclared_lines(r)
    for c, res in r.go_setup if project else []:
        if c.get("database") is True and _out(res).get("route") == "manual":
            out.append(ROUTE_LINE % c["path"])
    database = row("database")
    state = instance_state(r)
    if database is not None:
        if database[1] == "as declared" and state in ("stopped", "starting", "creating"):
            out.append(NOT_READ_LINE % state)
        elif database[1] == "as declared" and state == "unknown":
            out.append(NOT_READ_UNKNOWN_LINE)
        out += grants_lines(r)
        if database[2] == "create":
            if state == "stopped" and components[1] != NEEDS_GO:
                if START_LINE not in out + said:  # said once, with a removal's start too
                    out.append(START_LINE)
            elif state == "starting":
                out.append(STARTING_LINE)
            elif state == "creating":
                out.append(CREATING_LINE)
            elif state == "unknown":
                out.append(UNKNOWN_LINE)
        if database[1].startswith("follows "):
            out.append(BEFORE_START_LINE)
        if database[1] == "differs: settings":
            out.append(SETTINGS_ONLY_LINE)
    if project and components is not None and components[1] == NEEDS_GO:
        out.append(GO_LINE % ", ".join(modules_to_add(r)))
    if database is not None and database[1] == SHARED_PLATFORM:
        out.append(SHARED_PLATFORM_LINE % ", ".join(d.database_names))
    if database is not None and database[1] == TOO_LONG:
        for n, length in too_long_users(r):
            out.append(TOO_LONG_LINE % (n, length))
    secrets = row("ci secrets")
    if secrets is not None and secrets[2] == "set":
        out.append(SECRETS_LINE)
    return out


def _address_lines(r, row):
    """The lines of the row addresses: the key, one line per piece to fix by hand, and,
    when the hosts are in different states, a line for each state the row does not
    show."""
    if row is None:
        return []
    if row[2] == PREPARE_PLATFORM:
        return [KEY_LINE]
    addresses = addresses_read(r)
    if row[1] == ADDRESSES_FOLLOW or not addresses:
        return []
    out = [line for _host, _how, line in address_hows(r)]
    attention = _hosts_in(addresses, ATTENTION)
    # A host that needs attention is never made, whatever it lacks; a host that is
    # plainly missing is made also while another one needs attention.
    held = sorted(a.host for a in addresses if a.state == ATTENTION
                  and "missing" in (a.mapping, a.record))
    if held:
        out.append(ADDRESSES_HELD_LINE % ", ".join(held))
    missing = _hosts_in(addresses, MISSING)
    if missing:
        out.append(ADDRESSES_CREATE_LINE % ", ".join(missing))
    waiting = _hosts_in(addresses, CERTIFICATE)
    if waiting:
        out.append(CERTIFICATE_LINE % ", ".join(waiting))
    declared = _hosts_in(addresses, AS_DECLARED)
    if declared and (attention or missing or waiting):
        out.append(ADDRESSES_AS_DECLARED_LINE % ", ".join(declared))
    return out


# What the plan may say of the two pieces of a host that a write skill is given: nothing
# of it is to fix by hand. A host whose mapping is `other` or `refused`, or whose record
# is `other` (another project's included), is never named to either write skill.
WRITABLE_MAPPING = ("missing", "ready", "waiting")
WRITABLE_RECORD = ("missing", "ready")


def writable(planned):
    """Whether the plan's entry of a host (outputs.addresses) lets the write skills be
    given it: both pieces were read, and neither needs attention."""
    return (isinstance(planned, dict) and planned.get("mapping") in WRITABLE_MAPPING
            and planned.get("record") in WRITABLE_RECORD)


def makes_addresses(p):
    """Whether project-apply has something to make of the row addresses by this plan:
    the row's action is `create`, or it is `fix by hand` and a host beside the one that
    needs attention is plainly missing (a host's problem never holds the other hosts).
    One rule for the plan's last line and for project-apply's sub-step 12c."""
    row = _row(p.items, "addresses")
    a = row[2] if row else None
    if a == "create":
        return True
    return a == "fix by hand" and any(
        isinstance(x, dict) and x.get("state") == MISSING and writable(x)
        for x in p.outputs.get("addresses") or [])


LAST_BOTH_ONE = ("%s: project-apply makes what is missing of it, and the rest is the owner's "
                 "to do (%s).")
REST_OF = "the rest of %s"


def _last_line(p):
    items = p.items
    databases = _rows_of(items, "database")
    acting = [row for row in items if row[2] != NONE]
    if not acting:
        if any(row[1] == SHARED_PLATFORM for row in databases):
            return NOTHING_FOR_DATABASE
        if any(row[1] == GRANTS_NOT_READ for row in databases):
            return NOTHING_GRANTS_NOT_READ
        return NOTHING_TO_DO
    owners = [row for row in acting if row[2] in OWNER_ACTIONS]
    made = len(acting) - len(owners)
    n = len(acting)
    # The row addresses that needs attention for one host while another is plainly
    # missing is both: project-apply makes what is missing, and the rest is the
    # owner's. It counts on both sides, and is named as `the rest of addresses`.
    both = [row[0] for row in owners if row_of(row[0])[0] == "addresses"
            and makes_addresses(p if row[0] == "addresses" else p.of(row_of(row[0])[1]))]
    made += len(both)
    head = "%d item%s %s an action other than none" % (n, "" if n == 1 else "s",
                                                     "has" if n == 1 else "have")
    if not owners:
        return "%s: project-apply makes %s." % (head, "it" if n == 1 else "them")
    if both and n == 1:
        return LAST_BOTH_ONE % (head, both[0])
    owned = ", ".join(REST_OF % row[0] if row[0] in both else row[0] for row in owners)
    if not made:
        return "%s: %s the owner's to do (%s), not project-apply's." % (
            head, "it is" if n == 1 else "they are", owned)
    return ("%s: project-apply makes %d of them, and %d %s the owner's to do (%s)."
            % (head, made, len(owners), "is" if len(owners) == 1 else "are", owned))


def answer_lines(p):
    if p.failure:
        # An environment taken out whose services were read before the failure: which
        # are open, and that a confirmed project-apply still closes them.
        out = [p.failure.sentence] + closes_lines(p.reads)
        for v in out_views(p.reads):
            # Stage 6.3c: and those of an environment taken out after dev.
            lines = environment_closes_lines(v)
            if lines:
                out += ["In %s:" % v.env] + lines
        return out
    table = [(i, s, a) for i, s, a in p.items]
    lines = aleogr_common.render_table(["Item", "State", "Action"], table)
    under = _lines_under(p)
    if under:
        lines += [""] + under
    lines += ["", _last_line(p)]
    return lines


def run(args, ctx):
    p = plan(args, ctx)
    return ctx.result(p.status, p.outputs, resources=p.resources, pending=p.pending,
                      cost=dict(COST), lines=answer_lines(p))
