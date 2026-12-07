"""gcp-cloud-sql_access-grant: let one component's service account connect to the shared
Cloud SQL instance as itself, with no password: the database user of the IAM
service-account type first, then the roles roles/cloudsql.client and
roles/cloudsql.instanceUser on the shared project, each when missing (mode=apply), or say
what would be done (mode=plan).

The rules are this module's, pinned by its unit tests
(tests/unit/test_gcp_cloud_sql_access_grant.py) and its scenarios. It was built from
skills/gcp-cloud-sql_access-grant/SKILL.md as that text was before the skill became a
shell over this command (the text is in the repository's history, at the commit before
that change): the same reads in the same order, the user before the roles, nothing made or
granted on an instance that is not running, the one poll of a grant refused because the
account is not visible yet (at most 10 tries and 9 waits per role, through ctx.wait()
only), the prescribed sentences word for word and the same result block. Writes run
through ctx.write only. No password is ever set, read or printed: the user's type is
always cloud_iam_service_account. The result block never holds the account, the user or
the member.

Stage 6.2b added the two grants inside the database `<project>_<environment>`: the
arguments `project` and `environment`, and `account` must be the account of a component
of that project in that environment (`<project>-<component>@aleogr-<environment>-
<project>-<random>.iam.gserviceaccount.com`), else nothing runs. The order: the user (as
before); the two SQL reads (gcp_cloud_sql_database_describe.read_rows, judged there by
user_grants: one copy); the gate (gcp_cloud_sql_admin_setup.admin_state, right before
the first SQL write, once, never when nothing is missing); `GRANT CONNECT, TEMPORARY ON
DATABASE` when CONNECT or TEMPORARY is missing, `GRANT CREATE ON SCHEMA public` (run in
the database) when CREATE is; the two reads again, which decide; then the roles, as
before. Grants not made (the gate, a refusal, the database absent, the reads refused):
the roles are not given and the run ends `pending`, so that roles that are right keep
meaning that the grants are. A user that holds what this tooling does not give, or may
pass a privilege on, is `blocked`: nothing granted, the roles not given. A write's
answer is read by common.sql_done alone, and the reads after it decide."""

import importlib.util
import json
import os
import re
import sys

import aleogr_common as common

FAMILY = "db"
PROVIDER = "gcp-cloud-sql"
ACTION = "access-grant"
DEFAULT_MODE = "plan"
WRITES = True  # mode=apply creates the user and grants the roles, through ctx.write only

PLUGIN = "aleogr-db-gcp-cloud-sql"
SKILL = "gcp-cloud-sql_access-grant"
COST = {"fixed": False, "notes": "roles and database users have no cost"}

CLIENT = "roles/cloudsql.client"
INSTANCE_USER = "roles/cloudsql.instanceUser"
ROLES = (CLIENT, INSTANCE_USER)
TRIES = 10  # per role, the first one included (so at most 9 waits)

_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_INSTANCE = re.compile(r"^[a-z][a-z0-9-]{0,59}$")
_ACCOUNT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]"
                      r"\.iam\.gserviceaccount\.com$")
_PROJECT = re.compile(r"^[a-z]([a-z0-9-]{0,12}[a-z0-9])?$")
_ENVIRONMENTS = ("dev", "hom", "prd")

# The sentences the SKILL.md writes in backquotes, word for word.
INSTANCE_FAILED = ("The instance %s of the shared project could not be read; nothing was "
                   "changed. Check that it exists and that the active gcloud account may read it.")
POLICY_FAILED = ("The access policy of the shared project could not be read; nothing was "
                 "changed. Check that the active gcloud account may read it.")
USERS_FAILED = ("The users of the instance %s could not be read although it is running; "
                "nothing was changed.")
USER_FAILED_BUT_EXISTS = ("The command that creates the database user of the account failed, "
                          "but the user exists.")
USER_NOT_CREATED = "The database user of the account could not be created on the instance %s."
USER_FAILED_UNREAD = ("The command that creates the database user of the account failed and "
                      "the users could not be read: it may exist. Run this same skill again to "
                      "check.")
GRANT_REFUSED = ("The account could not be given the role %s on the shared project. Check that "
                 "the active gcloud account may change who has access to it.")
OPS_NOT_CHECKED = "Pending operations could not be checked."
NO_PASSWORD = "The account connects with no password, as itself."
PLATFORM_ACCOUNT = ("account is an account of the platform itself, which this skill never "
                    "gives access as a component's.")
NOT_RUNNABLE = ("The account's user or roles cannot be passed to the commands of this skill, so "
                "nothing was changed.")

NOT_COMPONENT = ("account must be the account of a component of the project %s in its "
                 "environment %s (%s-<component>@aleogr-%s-%s-<random>.iam.gserviceaccount.com).")

# Stage 6.2b: the two grants.
GATE_LINE = ("The platform's database administrator is not ready: nothing was changed in the "
             "database %s. Run /aleogr:platform-plan.")
GATE_HOW = "/aleogr:platform-plan"
AGAIN_HOW = "run this same skill again with mode=apply"
DB_HOLDS = "Its database user holds CONNECT and TEMPORARY on the database %s."
DB_WOULD = "Its database user would be granted CONNECT and TEMPORARY on the database %s."
DB_GRANTED = "This run granted CONNECT and TEMPORARY on the database %s to its database user."
SCHEMA_HOLDS = "Its database user holds CREATE on the schema public of %s."
SCHEMA_WOULD = "Its database user would be granted CREATE on the schema public of %s."
SCHEMA_GRANTED = "This run granted CREATE on the schema public of %s to its database user."
GRANTS_OTHER = ("The database user of the account holds on the database %s a privilege this "
                "tooling does not give, or may pass one on: nothing is granted to it, and it "
                "needs attention.")
DATABASE_ABSENT = ("The database %s does not exist: the grants of the account, then its roles, "
                   "are given once it is made.")
NOT_GIVEN = ("The grants of the account on the database %s could not be given by this run: "
             "its roles were not given.")
ROLES_HELD = ("Its roles on the shared project were not given: they are given once its grants "
              "are.")
HOW_OTHER = ("look at what the database user of the account holds on the database %s: this "
             "tooling never takes back what it did not give")

NOT_RUNNING = {
    "stopped": ("/aleogr:project-apply confirm=yes",
                "The shared instance is stopped: the database user and its roles are made only "
                "while it runs; /aleogr:project-apply confirm=yes starts it."),
    "starting": ("Wait a few minutes, then /aleogr:project-plan.",
                 "The shared instance is starting: the database user and its roles are made "
                 "once it runs. Wait a few minutes, then run /aleogr:project-plan."),
    "creating": ("Wait a few minutes, then /aleogr:project-plan.",
                 "The shared instance is creating: the database user and its roles are made "
                 "once it runs. Wait a few minutes, then run /aleogr:project-plan."),
    "unknown": ("/aleogr:platform-plan",
                "The state of the shared instance is not one this skill knows: the database "
                "user and its roles are made only while it runs. Run /aleogr:platform-plan."),
}


def user_name(account):
    """`<id>@<project id>.iam`: the account without `.gserviceaccount.com`."""
    return account[:-len(".gserviceaccount.com")]


def database_name(project, environment):
    return "%s_%s" % (project.replace("-", "_"), environment)


def component_account(account, project, environment):
    """Whether `account` is the account of a component of `project` in `environment`:
    `<project>-<component>@aleogr-<environment>-<project>-<random>.iam.gserviceaccount.com`,
    the component a name by the rule of component names."""
    local, _, domain = account.partition("@")
    project_id = domain[:-len(".iam.gserviceaccount.com")]
    return (domain.endswith(".iam.gserviceaccount.com") and local.startswith(project + "-")
            and common.component_name_ok(local[len(project) + 1:])
            and common.environment_of(project_id, project) == environment)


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


def grant_database_command(shared, instance, database, account):
    """The first SQL write, run in the database `postgres`."""
    return common.sql_write_command(shared, instance, common.SQL_SYSTEM_DATABASE,
                                    common.sql_grant_database_text(database,
                                                                   user_name(account)))


def grant_schema_command(shared, instance, database, account):
    """The second SQL write, run in the project's database itself."""
    return common.sql_write_command(shared, instance, database,
                                    common.sql_grant_schema_text(user_name(account)))


def read_grants(ctx, shared, instance, database, account):
    """The two SQL reads and what they say of the account's user: (held, why). `held` is
    gcp_cloud_sql_database_describe.user_grants's dict, or None with `why`: sql_answer's
    word, or `database` when the first read has no row of the database (it does not
    exist: the second read is not made)."""
    D = _sibling("gcp_cloud_sql_database_describe")
    rows, schema_rows, why = D.read_rows(ctx, shared, instance, database)
    if why is not None:
        return None, why
    if schema_rows is None:
        return None, "database"
    return D.user_grants(database, user_name(account), rows, schema_rows), None


def gate(ctx, shared, instance):
    """Whether the platform's database administrator is ready, judged by this run
    (gcp_cloud_sql_admin_setup.admin_state): only then is a SQL write made."""
    A = _sibling("gcp_cloud_sql_admin_setup")
    state, _ = A.admin_state(ctx, shared, instance)
    return state == A.READY


def _validate(args):
    problems = []
    rules = [
        ("sharedProjectId", lambda v: _PROJECT_ID.match(v),
         "sharedProjectId is not a GCP project id."),
        ("instance", lambda v: _INSTANCE.match(v),
         "instance must have 1 to 60 lowercase letters, digits and hyphens, starting with a "
         "letter."),
        ("account", lambda v: _ACCOUNT.match(v),
         "account must be the address of a service account "
         "(<id>@<project id>.iam.gserviceaccount.com), with no prefix."),
    ]
    for key, ok, sentence in rules:
        v = args.get(key)
        if not v:
            problems.append("%s is missing." % key)
        elif not ok(v):
            problems.append(sentence)
        elif key == "account" and v.split("@", 1)[0] in common.SQL_PLATFORM_IDS:
            problems.append(PLATFORM_ACCOUNT)
        elif key == "account" and len(user_name(v)) > 63:
            problems.append("The database user of account would have %d characters: PostgreSQL "
                            "allows 63." % len(user_name(v)))
    project, environment = args.get("project"), args.get("environment")
    if not project:
        problems.append("project is missing.")
    elif not _PROJECT.match(project):
        problems.append("project must have 1 to 14 lowercase letters, digits and hyphens, "
                        "starting with a letter and not ending with a hyphen.")
    if not environment:
        problems.append("environment is missing.")
    elif environment not in _ENVIRONMENTS:
        problems.append("environment must be dev, hom or prd.")
    account = args.get("account")
    if (not problems and not component_account(account, project, environment)):
        problems.append(NOT_COMPONENT % (project, environment, project, environment,
                                         project))
    if "mode" in args and args["mode"] not in ("plan", "apply"):
        problems.append("mode must be plan or apply.")
    return problems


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


def describe_command(shared, instance):
    return ["gcloud", "sql", "instances", "describe", instance, "--project=%s" % shared,
            "--format=json"]


def operations_command(shared, instance):
    return ["gcloud", "sql", "operations", "list", "--instance=%s" % instance,
            "--project=%s" % shared, "--filter=status!=DONE", "--limit=10",
            "--format=value(operationType,status)"]


def policy_command(shared):
    return ["gcloud", "projects", "get-iam-policy", shared, "--format=json"]


def users_command(shared, instance):
    return ["gcloud", "sql", "users", "list", "--instance=%s" % instance,
            "--project=%s" % shared, "--format=value(name)"]


def user_create_command(account, shared, instance):
    """Step 5, as the SKILL.md writes it: the IAM service-account type, no password."""
    return ["gcloud", "sql", "users", "create", user_name(account), "--instance=%s" % instance,
            "--project=%s" % shared, "--type=cloud_iam_service_account", "--quiet"]


def grant_command(shared, account, role):
    """Step 6, as the SKILL.md writes it."""
    return ["gcloud", "projects", "add-iam-policy-binding", shared,
            "--member=serviceAccount:%s" % account, "--role=%s" % role, "--condition=None",
            "--quiet"]


def holds(policy, account, role):
    """Whether a binding of exactly `role` lists serviceAccount:<account> (case aside),
    with or without a condition."""
    member = ("serviceAccount:%s" % account).lower()
    bindings = policy.get("bindings") if isinstance(policy, dict) else None
    for b in bindings if isinstance(bindings, list) else []:
        if isinstance(b, dict) and b.get("role") == role:
            for m in b.get("members") or []:
                if isinstance(m, str) and m.lower() == member:
                    return True
    return False


def _json(c):
    if not c.ok:
        return None
    try:
        data = json.loads(c.out)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _listed(c, user):
    return any(line.strip() == user for line in c.out.splitlines())


def _not_visible_yet(c):
    """The one decision made by an error's text: the account is not visible yet."""
    return "does not exist" in c.text or "NOT_FOUND" in c.text


def _tries(n):
    return "%d %s" % (n, "try" if n == 1 else "tries")


def _no_grants():
    return {"read": False, "why": None, "connect": False, "temporary": False, "create": False}


def run(args, ctx):
    mode = args.get("mode") or DEFAULT_MODE
    empty = {"instanceState": None, "user": None, "client": False, "instanceUser": False,
             "granted": [], "userCreated": False, "grants": _no_grants()}
    problems = _validate(args)
    if problems:
        return ctx.failed(problems, dict(empty), cost=dict(COST),
                          mode=mode if mode in ("plan", "apply") else DEFAULT_MODE)
    shared = args["sharedProjectId"]
    instance = args["instance"]
    account = args["account"]
    database = database_name(args["project"], args["environment"])
    user = user_name(account)
    resources = [{"type": "instance", "id": "%s/%s" % (shared, instance), "name": instance,
                  "labels": {}}]
    access_how = ("/%s:%s sharedProjectId=%s instance=%s account=<e-mail> project=%s "
                  "environment=%s mode=apply"
                  % (PLUGIN, SKILL, shared, instance, args["project"], args["environment"]))

    def access_item(reason):
        return {"item": "access", "reason": reason, "how": access_how}

    def grants_item(reason, how=AGAIN_HOW):
        return {"item": "grants", "reason": reason, "how": how}

    # Step 1: the instance and its state.
    d = _json(ctx.read(describe_command(shared, instance)))
    if d is None:
        return ctx.failed(INSTANCE_FAILED % instance, dict(empty), cost=dict(COST))
    settings = d.get("settings") if isinstance(d.get("settings"), dict) else {}
    policy_value = settings.get("activationPolicy")
    state = state_of(policy_value, d.get("state"))
    lines = []
    if policy_value == "ALWAYS" and d.get("state") == "RUNNABLE":
        ops = ctx.read(operations_command(shared, instance))
        if not ops.ok:
            lines.append(OPS_NOT_CHECKED)
        elif any(line.split()[:1] == ["UPDATE"] for line in ops.out.splitlines()):
            state = "starting"
    lines.insert(0, "The shared instance %s is %s." % (instance, state))

    o = dict(empty, instanceState=state, grants=_no_grants())

    def result(status, pending=(), said=()):
        return ctx.result(status, dict(o, grants=dict(o["grants"])), resources=resources,
                          cost=dict(COST), pending=list(pending), lines=lines + list(said))

    # Step 2: the shared project's policy, whatever the state.
    policy = _json(ctx.read(policy_command(shared)))
    if policy is None:
        return result("failed", said=[POLICY_FAILED])
    o["client"] = holds(policy, account, CLIENT)
    o["instanceUser"] = holds(policy, account, INSTANCE_USER)

    def roles_sentence():
        held = [r for r in ROLES if o[_key(r)]]
        if not held:
            return "The account %s holds neither %s nor %s." % (account, CLIENT, INSTANCE_USER)
        return "The account %s holds %s." % (account, " and ".join(held))

    # Step 4 (first half): not running: nothing is read, made or granted.
    if state != "running":
        how, sentence = NOT_RUNNING[state]
        item = {"item": "instance",
                "reason": "The shared instance is %s: the database user and its roles are made "
                          "only while it runs." % state, "how": how}
        return result("pending", [item], [sentence, roles_sentence(),
                                          "Its database user was not read.",
                                          "Nothing was changed."])

    # Step 3: the users of the instance.
    c = ctx.read(users_command(shared, instance))
    if not c.ok:
        return result("failed", said=[USERS_FAILED % instance])
    o["user"] = _listed(c, user)
    missing = [r for r in ROLES if not o[_key(r)]]

    # Every write this run could make, checked against the allowlist in both modes.
    planned = ([] if o["user"] else [user_create_command(account, shared, instance)]) + [
        grant_command(shared, account, r) for r in missing] + [
        grant_database_command(shared, instance, database, account),
        grant_schema_command(shared, instance, database, account)]
    if any(common.write_refusal(SKILL, argv, root=ctx.root) for argv in planned):
        return result("failed", said=[NOT_RUNNABLE])

    def read():
        """The two SQL reads, into the outputs: (held, why)."""
        held, why = read_grants(ctx, shared, instance, database, account)
        o["grants"] = _no_grants()
        o["grants"]["why"] = why
        if held is not None:
            o["grants"].update(read=True, connect=held["connect"],
                               temporary=held["temporary"], create=held["create"])
        return held, why

    def not_read_line(why):
        if why == "database":
            return DATABASE_ABSENT % database
        return _sibling("gcp_cloud_sql_database_describe").not_read_line(database, why)

    # Step 4 (second half): the plan.
    if mode == "plan":
        o["granted"] = list(missing)
        said = []
        if o["user"]:
            said.append("The account %s is a user of the instance." % account)
        else:
            said.append("The account %s is not a user of the instance: it would be made one, "
                        "of the IAM service-account type." % account)
        held, why = read()
        blocked = False
        lacks = False
        if held is None:
            said.append(not_read_line(why))
            lacks = why == "database"
        elif held["other"]:
            blocked = True
            said.append(GRANTS_OTHER % database)
        else:
            db_ok = held["connect"] and held["temporary"]
            said.append((DB_HOLDS if db_ok else DB_WOULD) % database)
            said.append((SCHEMA_HOLDS if held["create"] else SCHEMA_WOULD) % database)
            lacks = not (db_ok and held["create"])
        for r in ROLES:
            said.append("It %s %s." % ("would be granted" if r in missing else "holds", r))
        said.extend([NO_PASSWORD, "This plan changed nothing."])
        if blocked:
            return result("blocked", [grants_item("needs attention", HOW_OTHER % database)],
                          said)
        status = "would-update" if missing or not o["user"] or lacks else "unchanged"
        return result(status, said=said)

    said = []
    items = []

    # Step 5: the user first.
    if not o["user"]:
        made = ctx.write(user_create_command(account, shared, instance))
        v = ctx.read(users_command(shared, instance))
        if not v.ok:
            o["user"] = None
            if made.ok:
                o["userCreated"] = True
                said.append("The database user of the account was created, but the users "
                            "could not be read to confirm it; no role was granted.")
                return result("updated", [access_item(
                    "The database user of the account could not be confirmed, so no role was "
                    "granted.")], said + [roles_sentence(), NO_PASSWORD])
            said.append(USER_FAILED_UNREAD)
            return result("failed", [access_item(
                "The database user of the account could not be confirmed, so no role was "
                "granted.")], said + [roles_sentence()])
        if not _listed(v, user):
            o["user"] = False
            said.append(USER_NOT_CREATED % instance)
            return result("failed", [access_item(
                "The database user of the account could not be made, so no role was "
                "granted.")], said + [roles_sentence()])
        o["user"] = True
        o["userCreated"] = True
        said.append(USER_FAILED_BUT_EXISTS if not made.ok else
                    "The account %s was made a user of the instance, of the IAM "
                    "service-account type." % account)
    else:
        said.append("The account %s is a user of the instance." % account)

    # Step 6 (stage 6.2b): the two grants, before the roles.
    def held_back(status, item, more):
        """The grants are not as they must be: the roles are not given."""
        return result(status, [item], said + more + [ROLES_HELD, roles_sentence(),
                                                     NO_PASSWORD])

    held, why = read()
    if held is None:
        return held_back("pending", grants_item(
            "The database does not exist yet." if why == "database" else
            "The grants of the database were not read."), [not_read_line(why)])
    if held["other"]:
        return held_back("blocked", grants_item("needs attention", HOW_OTHER % database),
                         [GRANTS_OTHER % database])
    grant_db = not (held["connect"] and held["temporary"])
    grant_schema = not held["create"]
    gave = []
    if grant_db or grant_schema:
        # The gate, right before the first SQL write of this run.
        if not gate(ctx, shared, instance):
            return held_back("pending", grants_item(
                "The platform's database administrator is not ready, so nothing was "
                "granted.", GATE_HOW), [GATE_LINE % database])
        if grant_db:
            common.sql_done(ctx.write(grant_database_command(shared, instance, database,
                                                             account)))
        if grant_schema:
            common.sql_done(ctx.write(grant_schema_command(shared, instance, database,
                                                           account)))
        held, why = read()
        if held is None or held["other"] or not (
                held["connect"] and held["temporary"] and held["create"]):
            more = [not_read_line(why)] if held is None else []
            return held_back("pending", grants_item(
                "The grants of the account on the database could not be given or confirmed."),
                more + [NOT_GIVEN % database])
        gave = ([DB_GRANTED % database] if grant_db else []) + (
            [SCHEMA_GRANTED % database] if grant_schema else [])
        said.extend(gave)
    else:
        said.extend([DB_HOLDS % database, SCHEMA_HOLDS % database])

    # Step 7: the roles, each when missing, in order.
    granted = []
    for role in missing:
        tries = 0
        accepted = False
        budget_spent = False
        while True:
            tries += 1
            g = ctx.write(grant_command(shared, account, role))
            if g.ok:
                accepted = True
                break
            if not _not_visible_yet(g) or tries >= TRIES:
                break
            if not ctx.wait():
                # A wait that cannot be run counts as the refusal that ends the poll.
                budget_spent = True
                break
        if not accepted:
            said.append(GRANT_REFUSED % role)
            if budget_spent:
                # The run's wait budget ended the poll: a second run goes on.
                said.append(common.WAIT_BUDGET_SENTENCE)
            said.append("The grant of the role %s was refused after %s." % (role, _tries(tries)))
            if granted:
                back = _json(ctx.read(policy_command(shared)))
                if back is not None:
                    o["client"] = holds(back, account, CLIENT)
                    o["instanceUser"] = holds(back, account, INSTANCE_USER)
                o["granted"] = list(granted)
                said.append(roles_sentence())
            else:
                said.append(roles_sentence())
            return result("failed", [access_item(
                "A role could not be granted to the account on the shared project.")], said)
        granted.append(role)
        o["granted"] = list(granted)

    if granted:
        back = _json(ctx.read(policy_command(shared)))
        if back is None:
            items = [access_item("The roles granted by this run could not be read back to "
                                 "confirm them.")]
            said.append("This run granted %s; the policy could not be read back to confirm it."
                        % " and ".join(granted))
        else:
            o["client"] = holds(back, account, CLIENT)
            o["instanceUser"] = holds(back, account, INSTANCE_USER)
            unseen = [r for r in granted if not o[_key(r)]]
            said.append("This run granted %s." % " and ".join(granted))
            if unseen:
                items = [access_item("A role granted by this run is not yet seen in the policy "
                                     "of the shared project.")]
                said.append("The policy read back does not show %s yet." % " and ".join(unseen))
    said.append(roles_sentence())
    said.append(NO_PASSWORD)
    status = "updated" if (o["userCreated"] or granted or gave) else "unchanged"
    return result(status, items, said)


def _key(role):
    return "client" if role == CLIENT else "instanceUser"
