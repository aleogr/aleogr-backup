"""gcp-cloud-sql_access-remove: what gcp-cloud-sql_access-grant gave a component's account,
taken back (stage 6.1c-1): its two roles on the shared project (`part=roles`), or its
database user on the shared instance (`part=users`), removed with mode=apply, or said
(mode=plan, the default). It removes only what it read, and only what is exactly the
tooling's.

The rules are this module's, pinned by its unit tests
(tests/unit/test_gcp_cloud_sql_access_remove.py) and its scenarios (sql-access-remove-*).

1. `sharedProjectId` a GCP project id; `instance` an instance's name; `project` a
   project's name; `projectId` the GCP project of the environment `environment` of that
   project (`aleogr-<environment>-<project>-<random>`); `components` at most five
   component names, `<project>-<component>` 6 to 30 characters; `part` `roles` or
   `users`. Anything else is refused before any command runs. The account of a
   component is `<project>-<component>@<projectId>.iam.gserviceaccount.com`, its database
   user `<project>-<component>@<projectId>.iam`.
2. `part=roles`: one read of the shared project's policy (`gcloud projects
   get-iam-policy`), readable while the instance is stopped. Per component: `needs
   attention` when its account holds `roles/cloudsql.client` or
   `roles/cloudsql.instanceUser` under a condition (never the tooling's:
   gcp-cloud-sql_access-grant grants with `--condition=None`), and nothing of it is
   removed; else `removable` when it holds one of them or both (the roles held are
   named), `absent` when it holds neither. mode=apply
   removes each role held (`gcloud projects remove-iam-policy-binding ...
   --condition=None --format=none`), then reads the policy again, which decides:
   `removed`, or `failed`.
3. `part=users`: the instance first (`gcloud sql instances describe`, and its pending
   operations for ALWAYS with RUNNABLE, as gcp-cloud-sql_database-describe reads them):
   when it is not running, every component is `not-read`, with the sentence `The
   database users were not read: the shared instance is <state>.`, nothing else is read
   and nothing is removed. Running: one read of the users (`gcloud sql users list
   --format=json`). Per component: `absent` when no user has its name; `removable` when
   it has the type `CLOUD_IAM_SERVICE_ACCOUNT`; `needs attention` for a user of that
   name of another type (never removed). mode=apply deletes each `removable` (`gcloud
   sql users delete ... --quiet`), then lists the users again, which decides: `removed`
   (gone, the delete ended well), `absent` (gone though the delete failed), `kept` (the
   delete was refused and the user is still there: Google's first line is said, the
   user's name written `<user>` and the shared project's id `<shared project id>` in it), or `failed` (still there
   though the delete ended well, or the list could not be read).
4. A read that fails ends the whole `failed`, with nothing removed. The status: plan
   `failed`, `blocked` (a component `needs attention`, or the users not read with
   mode=apply), `would-remove` or `unchanged`; apply `failed`, `blocked` (`needs
   attention` or `kept`), `removed` or `unchanged`, in that order of precedence.

5. `part=users`, stage 6.2b: the grants taken back before a user is deleted. Its
   database is `<project>_<environment>`. After the users' list, when a component is
   `removable`: the first SQL read; when it has rows of the database, the second
   (gcp_cloud_sql_database_describe.read_rows, judged there by user_grants: one copy).
   mode=apply, per removable component whose user holds anything there: the gate
   (gcp_cloud_sql_admin_setup.admin_state, once a run, right before the first SQL
   write); `REVOKE ALL ON DATABASE "<db>" FROM "<user>"` (run in `postgres`) when it
   holds anything on the database, `REVOKE ALL ON SCHEMA public FROM "<user>"` (run in
   the database) when it holds anything on the schema; the two reads again; the delete
   only when it holds nothing in either. The database absent: no read of the schema, no
   `REVOKE`, the delete as before. The grants not read, the gate not ready, or still
   held after the `REVOKE`: the user is not deleted, its state is `kept` (status
   `blocked`). A user holding nothing is deleted with no gate. Each write's answer is
   read by common.sql_done alone; the reads after them decide.

Nothing waits. The answer and the block hold the components and nothing else of what
Google answers but the first line of a refused delete: never an account, a member, a
user's name or the shared project's id."""

import importlib.util
import json
import os
import re
import sys

import aleogr_common as common

FAMILY = "db"
PROVIDER = "gcp-cloud-sql"
ACTION = "access-remove"
DEFAULT_MODE = "plan"
WRITES = True  # mode=apply removes roles and users, through ctx.write only

PLUGIN = "aleogr-db-gcp-cloud-sql"
SKILL = "gcp-cloud-sql_access-remove"
COST = {"fixed": False, "notes": "removing a role or a database user has no charge"}
REQUIRED = ("sharedProjectId", "instance", "project", "projectId", "environment",
            "components", "part")
ARGUMENTS = REQUIRED + ("mode",)
MAX_COMPONENTS = 5
ENVIRONMENTS = ("dev", "hom", "prd")

CLIENT = "roles/cloudsql.client"
INSTANCE_USER = "roles/cloudsql.instanceUser"
ROLES = (CLIENT, INSTANCE_USER)
IAM_TYPE = "CLOUD_IAM_SERVICE_ACCOUNT"

# The states.
REMOVABLE, ABSENT, REMOVED, ATTENTION, KEPT, FAILED, NOT_READ = (
    "removable", "absent", "removed", "needs attention", "kept", "failed", "not-read")
LISTS = ((REMOVABLE, "removable"), (REMOVED, "removed"), (ABSENT, "absent"),
         (ATTENTION, "needsAttention"), (KEPT, "kept"), (FAILED, "failed"),
         (NOT_READ, "notRead"))

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_INSTANCE = re.compile(r"[a-z][a-z0-9-]{0,59}")
_PROJECT = re.compile(r"[a-z](?:[a-z0-9-]{0,12}[a-z0-9])?")

PROJECT_FORM = ("project must have 1 to 14 lowercase letters, digits and hyphens, starting "
                "with a letter and not ending with a hyphen.")
PROJECT_ID_FORM = ("projectId is not the GCP project of the environment %s of the project %s "
                   "(aleogr-%s-%s-<random>).")
COMPONENTS_FORM = "components must be names separated by , with no empty name."
TOO_MANY = ("components has more than %d components: at most %d in one call."
            % (MAX_COMPONENTS, MAX_COMPONENTS))
COMPONENT_FORM = ("component %s is not a component's name: 1 to 20 lowercase letters, digits "
                  "and hyphens, starting with a letter and not ending with a hyphen, not a "
                  "reserved name and not starting with deploy-.")
COMPONENT_TWICE = "component %s is given twice."
ACCOUNT_LENGTH = ("%s has %d characters: a component's account must have 6 to 30.")
UNUSABLE = ("The roles or the database user of %s cannot be removed with these arguments: "
            "the command is not one this skill may run.")

INSTANCE_FAILED = ("The instance %s of the shared project could not be read; nothing was "
                   "changed. Check that it exists and that the active gcloud account may read it.")
POLICY_FAILED = ("The access policy of the shared project could not be read; nothing was "
                 "changed. Check that the active gcloud account may read it.")
USERS_FAILED = ("The users of the instance %s could not be read although it is running; "
                "nothing was changed.")
OPS_NOT_CHECKED = "Pending operations could not be checked."
NOT_READ_LINE = "The database users were not read: the shared instance is %s."

ROLES_WOULD = "A run with mode=apply would remove the roles of %s on the shared project (%s)."
ROLES_ABSENT = "The account of %s holds no role on the shared project."
ROLES_REMOVED = "Removed the roles of %s on the shared project (%s)."
ROLES_CONDITION = ("The account of %s holds a role on the shared project under a condition, "
                   "which this tooling never grants: it is not removed, and needs attention.")
ROLES_STILL = "The roles of %s on the shared project are still read after their removal."
ROLES_NOT_CONFIRMED = ("The removal of the roles of %s ran, but the policy of the shared "
                       "project could not be read again to confirm it.")
USER_WOULD = "A run with mode=apply would remove the database user of %s."
USER_ABSENT = "The database user of %s does not exist."
USER_REMOVED = "Removed the database user of %s."
USER_OTHER_TYPE = ("A database user named as the account of %s is not of the IAM "
                   "service-account type: it is never removed by this tooling, and needs "
                   "attention.")
USER_KEPT = "The database user of %s could not be removed and needs attention: %s."
USER_GONE = ("The database user of %s is gone, though the delete of this run did not end "
             "well: it was read again and does not exist.")
USER_STILL = "The delete of the database user of %s ended well, but the user is still read."
USER_NOT_CONFIRMED = ("The delete of the database user of %s ran, but the users could not be "
                      "read again.")
GRANTS_WOULD = ("A run with mode=apply would take back the grants of %s on the database %s, "
                "then remove its database user.")
GRANTS_TAKEN = "Took back the grants of %s on the database %s."
GRANTS_KEPT = ("The grants of %s on the database %s could not be taken back: its user was not "
               "removed.")
GATE_LINE = ("The platform's database administrator is not ready: nothing was changed in the "
             "database %s. Run /aleogr:platform-plan.")
GATE_HOW = "/aleogr:platform-plan"
NOTHING = "A run with mode=apply would change nothing."
CHANGED_NOTHING = "This run changed nothing."

AGAIN = "then run gcp-cloud-sql_access-remove again with the same arguments"
HOW_FAILED = ("read the state (gcp-cloud-sql_access-remove with the same arguments and "
              "mode=plan), fix what the answer names, " + AGAIN)
HOW_ATTENTION = ("look at the %s of %s in the shared project: it is not what this tooling "
                 "made, and this tooling never removes it")
HOW_KEPT = ("look at what the database user of %s still owns on the shared instance and "
            "take it away, " + AGAIN)
HOW_NOT_READ = "start the shared instance, " + AGAIN


# ---------------------------------------------------------------------------
# Arguments and commands


def validate(args):
    """(problems, components)."""
    problems = []
    for key in args:
        if key not in ARGUMENTS:
            problems.append("%s is not an argument of %s." % (key, SKILL))
    for key in REQUIRED:
        if not args.get(key):
            problems.append("%s is missing." % key)
    shared = args.get("sharedProjectId")
    if shared and not _PROJECT_ID.fullmatch(shared):
        problems.append("sharedProjectId is not a GCP project id.")
    v = args.get("instance")
    if v and not _INSTANCE.fullmatch(v):
        problems.append("instance must have 1 to 60 lowercase letters, digits and hyphens, "
                        "starting with a letter.")
    project = args.get("project") or ""
    project_id = args.get("projectId") or ""
    environment = args.get("environment") or ""
    ok = bool(project and project_id and environment)
    if project and not _PROJECT.fullmatch(project):
        problems.append(PROJECT_FORM)
        ok = False
    if project_id and not _PROJECT_ID.fullmatch(project_id):
        problems.append("projectId is not a GCP project id.")
        ok = False
    if environment and environment not in ENVIRONMENTS:
        problems.append("environment must be dev, hom or prd.")
        ok = False
    if ok and common.environment_of(project_id, project) != environment:
        problems.append(PROJECT_ID_FORM % (environment, project, environment, project))
    if "part" in args and args["part"] not in ("roles", "users"):
        problems.append("part must be roles or users.")
    components = []
    if args.get("components"):
        names = args["components"].split(",")
        if any(n == "" for n in names):
            problems.append(COMPONENTS_FORM)
        elif len(names) > MAX_COMPONENTS:
            problems.append(TOO_MANY)
        else:
            for name in names:
                if not common.component_name_ok(name):
                    problems.append(COMPONENT_FORM % name)
                elif name in components:
                    if COMPONENT_TWICE % name not in problems:
                        problems.append(COMPONENT_TWICE % name)
                else:
                    components.append(name)
                    local = "%s-%s" % (project, name)
                    if project and not 6 <= len(local) <= 30:
                        problems.append(ACCOUNT_LENGTH % (local, len(local)))
    if "mode" in args and args["mode"] not in ("plan", "apply"):
        problems.append("mode must be plan or apply.")
    return problems, components


def account_of(project, component, project_id):
    return "%s-%s@%s.iam.gserviceaccount.com" % (project, component, project_id)


def user_of(project, component, project_id):
    """The database user: the account without `.gserviceaccount.com`."""
    return "%s-%s@%s.iam" % (project, component, project_id)


def instance_command(shared, instance):
    return ["gcloud", "sql", "instances", "describe", instance, "--project=%s" % shared,
            "--format=json"]


def operations_command(shared, instance):
    return ["gcloud", "sql", "operations", "list", "--instance=%s" % instance,
            "--project=%s" % shared, "--filter=status!=DONE", "--limit=10",
            "--format=value(operationType,status)"]


def users_command(shared, instance):
    return ["gcloud", "sql", "users", "list", "--instance=%s" % instance,
            "--project=%s" % shared, "--format=json"]


def policy_command(shared):
    return ["gcloud", "projects", "get-iam-policy", shared, "--format=json"]


def role_remove_command(shared, account, role):
    """The first write, as the plan of stage 6.1c-1 gives it."""
    return ["gcloud", "projects", "remove-iam-policy-binding", shared,
            "--member=serviceAccount:%s" % account, "--role=%s" % role, "--condition=None",
            "--format=none"]


def user_delete_command(shared, instance, user):
    """The second write."""
    return ["gcloud", "sql", "users", "delete", user, "--instance=%s" % instance,
            "--project=%s" % shared, "--quiet"]


def database_of(project, environment):
    return "%s_%s" % (project.replace("-", "_"), environment)


def revoke_database_command(shared, instance, database, user):
    """The first SQL write (stage 6.2b), run in the database `postgres`."""
    return common.sql_write_command(shared, instance, common.SQL_SYSTEM_DATABASE,
                                    common.sql_revoke_database_text(database, user))


def revoke_schema_command(shared, instance, database, user):
    """The second SQL write, run in the project's database itself."""
    return common.sql_write_command(shared, instance, database,
                                    common.sql_revoke_schema_text(user))


def _sibling(name):
    """The module `name` of this plugin, loaded from its file under a name of its own
    (it works under the plugin's command and under the unit tests alike)."""
    key = "aleogr_db_%s" % name
    if key not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def read_grants(ctx, shared, instance, database, users):
    """The two SQL reads and what they say of each user of `users`: ({user: held}, why),
    `held` gcp_cloud_sql_database_describe.user_grants's dict, or (None, why) with
    sql_answer's word. The database absent (no row of it): no read of the schema, and
    every user holds nothing."""
    D = _sibling("gcp_cloud_sql_database_describe")
    rows, schema_rows, why = D.read_rows(ctx, shared, instance, database)
    if why is not None:
        return None, why
    return {u: D.user_grants(database, u, rows, schema_rows) for u in users}, None


def gate(ctx, shared, instance):
    """Whether the platform's database administrator is ready, judged by this run
    (gcp_cloud_sql_admin_setup.admin_state): only then is a SQL write made."""
    A = _sibling("gcp_cloud_sql_admin_setup")
    state, _ = A.admin_state(ctx, shared, instance)
    return state == A.READY


def _holds(held):
    return held["database"] or held["schema"]


# ---------------------------------------------------------------------------
# Reads


def _json(c, kind=dict):
    if not c.ok or not c.out.strip():
        return None
    try:
        data = json.loads(c.out)
    except ValueError:
        return None
    return data if isinstance(data, kind) else None


def state_of(policy, state):
    if policy == "NEVER":
        return "stopped"
    if policy == "ALWAYS":
        if state == "RUNNABLE":
            return "running"
        if state == "PENDING_CREATE":
            return "creating"
        return "starting"
    return "unknown"


def read_instance(ctx, shared, instance):
    """(state, notes), or (None, notes) for a read that failed."""
    data = _json(ctx.read(instance_command(shared, instance)))
    if data is None:
        return None, []
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    policy = settings.get("activationPolicy")
    state = state_of(policy, data.get("state"))
    notes = []
    if state == "running":
        ops = ctx.read(operations_command(shared, instance))
        if not ops.ok:
            notes.append(OPS_NOT_CHECKED)
        elif any(line.split()[:1] == ["UPDATE"] for line in ops.out.splitlines()):
            state = "starting"
    return state, notes


def roles_held(policy, account):
    """(held, conditional): the roles of ROLES that serviceAccount:<account> holds with no
    condition, and whether it holds one of them under a condition (then nothing of it is
    removed: the tooling never grants a conditional binding)."""
    member = ("serviceAccount:%s" % account).lower()
    held, conditional = [], False
    bindings = policy.get("bindings") if isinstance(policy, dict) else None
    for b in bindings if isinstance(bindings, list) else []:
        if not isinstance(b, dict) or b.get("role") not in ROLES:
            continue
        members = b.get("members") if isinstance(b.get("members"), list) else []
        if not any(isinstance(m, str) and m.lower() == member for m in members):
            continue
        if b.get("condition"):
            conditional = True
        elif b["role"] not in held:
            held.append(b["role"])
    return [r for r in ROLES if r in held], conditional


def read_users(ctx, shared, instance):
    """{name: type} of the instance's users, or None for a read that failed."""
    data = _json(ctx.read(users_command(shared, instance)), list)
    if data is None:
        return None
    users = {}
    for u in data:
        if not isinstance(u, dict) or not isinstance(u.get("name"), str):
            return None
        users[u["name"]] = u.get("type")
    return users


def first_line(c, shared, user):
    """The first line of Google's answer to a refused delete, without gcloud's own
    prefix, with the shared project's id and the user's name taken out."""
    for line in c.text.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^ERROR:\s*(\([^)]*\)\s*)?", "", line)
        line = line.replace(user, "<user>").replace(shared, "<shared project id>")
        line = line.rstrip(".").strip()
        return line[:300] or "no reason was given"
    return "no reason was given"


# ---------------------------------------------------------------------------
# The result


def outputs(part, items, state=None, read=False):
    o = {"part": part, "instanceState": state, "read": read,
         "components": [dict(i) for i in items]}
    for word, key in LISTS:
        o[key] = [i["component"] for i in items if i["state"] == word]
    return o


def status_of(items, mode, not_read=False):
    words = [i["state"] for i in items]
    if FAILED in words:
        return "failed"
    if ATTENTION in words or KEPT in words or (not_read and mode == "apply"):
        return "blocked"
    if REMOVED in words:
        return "removed"
    if REMOVABLE in words and mode != "apply":
        return "would-remove"
    return "unchanged"


def run(args, ctx):
    mode = args.get("mode") or DEFAULT_MODE
    shown_mode = mode if mode in ("plan", "apply") else DEFAULT_MODE
    problems, components = validate(args)
    part = args.get("part") if args.get("part") in ("roles", "users") else None
    if problems:
        return ctx.result("failed", outputs(part, []), cost=dict(COST), lines=problems,
                          mode=shown_mode)
    shared, instance = args["sharedProjectId"], args["instance"]
    project, project_id = args["project"], args["projectId"]

    # Every write of every component, checked against the allowlist in both modes.
    for c in components:
        account = account_of(project, c, project_id)
        user = user_of(project, c, project_id)
        planned = [role_remove_command(shared, account, r) for r in ROLES] + [
            user_delete_command(shared, instance, user)]
        if part == "users":
            database = database_of(project, args["environment"])
            planned += [revoke_database_command(shared, instance, database, user),
                        revoke_schema_command(shared, instance, database, user)]
        if any(common.write_refusal(SKILL, argv, root=ctx.root) for argv in planned):
            return ctx.result("failed", outputs(part, []), cost=dict(COST),
                              lines=[UNUSABLE % c], mode=shown_mode)

    if part == "roles":
        return run_roles(args, ctx, components, mode, shown_mode)
    return run_users(args, ctx, components, mode, shown_mode)


def _finish(ctx, part, items, lines, pending, mode, shown_mode, state=None, read=False,
            not_read=False):
    status = status_of(items, mode, not_read)
    if status == "unchanged" and not not_read:
        lines.append(CHANGED_NOTHING if mode == "apply" else NOTHING)
    return ctx.result(status, outputs(part, items, state, read), cost=dict(COST),
                      lines=lines, pending=pending, mode=shown_mode)


def run_roles(args, ctx, components, mode, shown_mode):
    shared, project, project_id = args["sharedProjectId"], args["project"], args["projectId"]
    policy = _json(ctx.read(policy_command(shared)))
    if policy is None:
        return ctx.result("failed", outputs("roles", []), cost=dict(COST),
                          lines=[POLICY_FAILED], mode=shown_mode,
                          pending=[{"item": "roles", "reason": FAILED, "how": HOW_FAILED}])
    items, lines, pending = [], [], []
    for c in components:
        held, conditional = roles_held(policy, account_of(project, c, project_id))
        item = {"component": c, "state": ABSENT, "roles": held}
        items.append(item)
        if conditional:
            item["state"] = ATTENTION
            lines.append(ROLES_CONDITION % c)
            pending.append({"item": c, "reason": ATTENTION,
                            "how": HOW_ATTENTION % ("roles", c)})
        elif held:
            item["state"] = REMOVABLE
            if mode != "apply":
                lines.append(ROLES_WOULD % (c, " and ".join(held)))
        else:
            lines.append(ROLES_ABSENT % c)
    if mode != "apply":
        return _finish(ctx, "roles", items, lines, pending, mode, shown_mode, read=True)

    removing = [i for i in items if i["state"] == REMOVABLE]
    for i in removing:
        account = account_of(project, i["component"], project_id)
        for role in i["roles"]:
            ctx.write(role_remove_command(shared, account, role))
    if removing:
        after = _json(ctx.read(policy_command(shared)))
        for i in removing:
            c = i["component"]
            if after is None:
                i["state"] = FAILED
                lines.append(ROLES_NOT_CONFIRMED % c)
                pending.append({"item": c, "reason": FAILED, "how": HOW_FAILED})
                continue
            still, conditional = roles_held(after, account_of(project, c, project_id))
            if still or conditional:
                i["state"] = FAILED
                lines.append(ROLES_STILL % c)
                pending.append({"item": c, "reason": FAILED, "how": HOW_FAILED})
            else:
                i["state"] = REMOVED
                lines.append(ROLES_REMOVED % (c, " and ".join(i["roles"])))
    return _finish(ctx, "roles", items, lines, pending, mode, shown_mode, read=True)


def run_users(args, ctx, components, mode, shown_mode):
    shared, instance = args["sharedProjectId"], args["instance"]
    project, project_id = args["project"], args["projectId"]
    state, notes = read_instance(ctx, shared, instance)
    if state is None:
        return ctx.result("failed", outputs("users", []), cost=dict(COST),
                          lines=[INSTANCE_FAILED % instance], mode=shown_mode,
                          pending=[{"item": "users", "reason": FAILED, "how": HOW_FAILED}])
    lines = list(notes)
    if state != "running":
        items = [{"component": c, "state": NOT_READ} for c in components]
        lines.append(NOT_READ_LINE % state)
        pending = []
        if mode == "apply":
            pending.append({"item": "instance",
                            "reason": "The shared instance is %s: the database users are "
                                      "read and removed only while it runs." % state,
                            "how": HOW_NOT_READ})
        return _finish(ctx, "users", items, lines, pending, mode, shown_mode, state=state,
                       not_read=True)
    users = read_users(ctx, shared, instance)
    if users is None:
        return ctx.result("failed", outputs("users", [], state), cost=dict(COST),
                          lines=lines + [USERS_FAILED % instance], mode=shown_mode,
                          pending=[{"item": "users", "reason": FAILED, "how": HOW_FAILED}])
    items, pending = [], []
    for c in components:
        user = user_of(project, c, project_id)
        item = {"component": c, "state": ABSENT}
        items.append(item)
        if user not in users:
            lines.append(USER_ABSENT % c)
        elif users[user] != IAM_TYPE:
            item["state"] = ATTENTION
            lines.append(USER_OTHER_TYPE % c)
            pending.append({"item": c, "reason": ATTENTION,
                            "how": HOW_ATTENTION % ("database user", c)})
        else:
            item["state"] = REMOVABLE

    # Stage 6.2b: what the users on their way out hold in the database.
    database = database_of(project, args["environment"])
    removing = [i for i in items if i["state"] == REMOVABLE]
    names = dict((i["component"], user_of(project, i["component"], project_id))
                 for i in removing)
    held, why = (read_grants(ctx, shared, instance, database, list(names.values()))
                 if removing else ({}, None))
    if why is not None:
        lines.append(_sibling("gcp_cloud_sql_database_describe").not_read_line(database, why))
    if mode != "apply":
        for i in removing:
            c = i["component"]
            if held is not None and _holds(held[names[c]]):
                lines.append(GRANTS_WOULD % (c, database))
            else:
                lines.append(USER_WOULD % c)
        return _finish(ctx, "users", items, lines, pending, mode, shown_mode, state=state,
                       read=True)

    def keep(i, how):
        i["state"] = KEPT
        lines.append(GRANTS_KEPT % (i["component"], database))
        pending.append({"item": i["component"], "reason": KEPT, "how": how})

    if held is None:
        for i in removing:
            keep(i, HOW_FAILED)
        removing = []
    holders = [i for i in removing if _holds(held[names[i["component"]]])]
    if holders:
        # The gate, once a run, right before the first SQL write.
        if not gate(ctx, shared, instance):
            lines.append(GATE_LINE % database)
            pending.append({"item": "grants", "reason": "The platform's database "
                            "administrator is not ready, so no grant was taken back.",
                            "how": GATE_HOW})
            for i in holders:
                keep(i, GATE_HOW)
        else:
            for i in holders:
                user = names[i["component"]]
                if held[user]["database"]:
                    common.sql_done(ctx.write(revoke_database_command(shared, instance,
                                                                      database, user)))
                if held[user]["schema"]:
                    common.sql_done(ctx.write(revoke_schema_command(shared, instance,
                                                                    database, user)))
            after, why = read_grants(ctx, shared, instance, database,
                                     [names[i["component"]] for i in holders])
            if why is not None:
                lines.append(_sibling("gcp_cloud_sql_database_describe").not_read_line(
                    database, why))
            for i in holders:
                if after is None or _holds(after[names[i["component"]]]):
                    keep(i, HOW_FAILED)
                else:
                    lines.append(GRANTS_TAKEN % (i["component"], database))
    removing = [i for i in removing if i["state"] == REMOVABLE]

    done = {}
    for i in removing:
        user = user_of(project, i["component"], project_id)
        done[i["component"]] = ctx.write(user_delete_command(shared, instance, user))
    if removing:
        after = read_users(ctx, shared, instance)
        for i in removing:
            c = i["component"]
            user = user_of(project, c, project_id)
            d = done[c]
            if after is None:
                i["state"] = FAILED
                lines.append(USER_NOT_CONFIRMED % c)
                pending.append({"item": c, "reason": FAILED, "how": HOW_FAILED})
            elif user not in after:
                i["state"] = REMOVED if d.ok else ABSENT
                lines.append(USER_REMOVED % c if d.ok else USER_GONE % c)
            elif d.ok:
                i["state"] = FAILED
                lines.append(USER_STILL % c)
                pending.append({"item": c, "reason": FAILED, "how": HOW_FAILED})
            else:
                i["state"] = KEPT
                lines.append(USER_KEPT % (c, first_line(d, shared, user)))
                pending.append({"item": c, "reason": ATTENTION, "how": HOW_KEPT % c})
    return _finish(ctx, "users", items, lines, pending, mode, shown_mode, state=state,
                   read=True)
