"""gcp-cloud-sql_admin-setup: the platform's database administrator (stage 6.2a), the
service account of the shared project, with no key, that the account running the tooling
impersonates to run SQL inside the shared instance: made when it is missing (mode=apply),
or said as it is (mode=plan, the default). It never changes or removes an administrator
it did not make right, never starts the instance, and writes nothing inside a database.

The rules are this module's, pinned by its unit tests
(tests/unit/test_gcp_cloud_sql_admin_setup.py) and its scenarios (admin-setup-*).

1. `sharedProjectId` a GCP project id, `instance` an instance's name. Anything else is
   refused before any command runs.
2. The reads, in this order, in both modes:
   - the active account (`gcloud config get-value account`): its member is
     `serviceAccount:` when its domain is `gserviceaccount.com` or ends in it, else
     `user:`; none ends `failed`;
   - the instance (`gcloud sql instances describe`): its state (and, while it looks
     running, its pending operations) and `settings.dataApiAccess` (`on` only for
     `ALLOW_DATA_API`; absent is `off`); it answers on a stopped instance too;
   - the administrator's account (`gcloud iam service-accounts describe`): absent on
     `NOT_FOUND`, or on 404 as a status code (`HTTPError 404`, `code: 404`, `code=404`,
     `[404]`: never the digits alone, which a denial may hold in a project's id); any
     other failure ends `failed`. Absent: every piece is missing and no other read is
     made;
   - its keys made by a user (`gcloud iam service-accounts keys list
     --managed-by=user`);
   - the shared project's policy (`gcloud projects get-iam-policy`);
   - the account's own policy (`gcloud iam service-accounts get-iam-policy`);
   - only while running, the instance's users (`gcloud sql users list`);
   - only while running, with the Data API on, the account, its role and its
     impersonation there, nothing needing attention and the user listed: the first SQL
     read (common.sql_read_command, SQL_READ_DATABASES in the database `postgres`), read
     by common.sql_answer alone.
3. The pieces, in order: `account`, `role` (`roles/cloudsql.instanceUser` on the shared
   project, no condition), `impersonation` (`roles/iam.serviceAccountTokenCreator` on
   the account itself, to the one member of the first read, no condition), `data api`,
   `user` (the IAM database user, a member of `cloudsqlsuperuser`).
4. `needs attention` (status `blocked`, nothing changed, each cause a word of the
   outputs' `attention` and a line): the account is disabled (`disabled`); it has a key
   (`a key`); its member holds on the shared project any role but
   `roles/cloudsql.instanceUser`, or that role under a condition (`another role`); its
   own policy holds anything but that one binding (`another member`: also when the one
   member is someone else); the user is listed with a type other than
   `CLOUD_IAM_SERVICE_ACCOUNT`, or the SQL read answers `admin` other than `true` (`its
   user`). The SQL read is never made as an administrator that needs attention.
5. Otherwise the state: `missing` (the account is absent); `incomplete` (the outputs'
   `missing` names the pieces: `role`, `impersonation` and, only while running, `data
   api` and `user`); `ready, its database user not read` (the first three pieces are
   there, and the instance is not running or the SQL read did not answer: the outputs'
   `why` is then sql_answer's word); `ready` (the SQL read answered `admin` `true`).
6. mode=apply, through ctx.write only, each of the five commands checked against this
   skill's allowlist of writes in both modes first, in the order of the pieces, only
   what is missing. A binding refused because the new account is not visible yet is
   tried again (at most 10 tries, through ctx.wait()). The Data API and the user only
   while running, the Data API first. Then every read again, and that read decides.
   The instance may change state under a run. Not running at the first read and running
   at the read back, with only `data api` and/or `user` still missing (this run never
   tried to make them): the run ends `updated`, the state `incomplete` as read, and a
   line says that the next run makes them. Running at the first read, and the patch or
   the user's create fails: the instance is read again; no longer running, the run goes
   to the read back and ends `updated` (`unchanged` when it made nothing) with that
   same line; still running, `failed`. In a `failed` answer the failure's sentence is
   first and what was made is said after it.
   When this run made the impersonation or the user and the SQL read answers
   `administrator` (a new permission takes a minute or two at Google), the SQL read is
   tried again (at most 5 tries, through ctx.wait()); still refused, the run ends
   `updated` with the state `ready, its database user not read`, never `failed`.
7. `part=user` (stage 6.2b; its only value, absent is the whole of rules 2 to 6), called
   by project-apply before anything is made in the instance: the same reads, then
   - the account absent, `role` or `impersonation` missing, or `needs attention`:
     nothing is made, status `blocked`, the line NOT_READY first;
   - the instance not running: nothing is made, status `pending`;
   - otherwise as rule 6, for the `data api` and the `user` alone, in that order. The
     account and its two bindings are never made by it, nor their commands built: they
     stay platform-apply's. `outputs.state` as in every run: only `ready` lets a caller
     go on.
8. admin_state(ctx, shared, instance): the reads and the judgement of mode=plan (rules
   2 to 5, the active account first), for the other skills of this plugin, which call
   it right before their first SQL write. One copy: run() makes the same reads with the
   same functions. It writes nothing and waits for nothing.

Google's text is never printed: no line and no block holds what a command printed (a
refused impersonation names the address of who ran it). The answer never holds the
shared project's id, an account, a member or a database user: the administrator is `the
platform's database administrator`, and the member is given to gcloud hidden."""

import json
import re

import aleogr_common as common

FAMILY = "db"
PROVIDER = "gcp-cloud-sql"
ACTION = "admin-setup"
DEFAULT_MODE = "plan"
WRITES = True  # mode=apply makes the administrator's pieces, through ctx.write only

PLUGIN = "aleogr-db-gcp-cloud-sql"
SKILL = "gcp-cloud-sql_admin-setup"
COST = {"fixed": False, "notes": "the administrator has no cost of its own"}
ARGUMENTS = ("sharedProjectId", "instance", "mode", "part")
PART_USER = "user"  # the only value of `part`

LOGIN_ROLE = "roles/cloudsql.instanceUser"
ACT_AS_ROLE = "roles/iam.serviceAccountTokenCreator"
USER_TYPE = "CLOUD_IAM_SERVICE_ACCOUNT"
DATA_API_ON = "ALLOW_DATA_API"

ACCOUNT, ROLE, IMPERSONATION, DATA_API, USER = (
    "account", "role", "impersonation", "data api", "user")
PIECES = (ACCOUNT, ROLE, IMPERSONATION, DATA_API, USER)

MISSING, INCOMPLETE, ATTENTION = "missing", "incomplete", "needs attention"
NOT_READ, READY = "ready, its database user not read", "ready"
DISABLED, A_KEY, ANOTHER_ROLE, ANOTHER_MEMBER, ITS_USER = (
    "disabled", "a key", "another role", "another member", "its user")

BINDING_TRIES = 10  # per binding, the first one included (so at most 9 waits)
SQL_TRIES = 5  # of the SQL read after this run's writes, the first one included
NOT_VISIBLE = ("NOT_FOUND", "does not exist")
MEMBER_SHOWN = "--member=<the account that runs this>"

# How a failed read says the account does not exist: `NOT_FOUND`, or 404 as a status
# code (`HTTPError 404`, `code: 404`, `code=404`, `[404]`). The digits alone are not it:
# a denial may name a project whose id holds them.
_ABSENT = re.compile(r"(?<![A-Za-z0-9_])NOT_FOUND(?![A-Za-z0-9_])"
                     r"|\bHTTPError 404\b|\bcode\"?\s?[:=]\s?404\b|\[404\]")

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_INSTANCE = re.compile(r"[a-z][a-z0-9-]{0,59}")

NO_ACCOUNT = ("The active gcloud account could not be read; nothing was changed. Run gcloud "
              "auth login.")
INSTANCE_FAILED = ("The instance %s of the shared project could not be read; nothing was "
                   "changed. Check that it exists and that the active gcloud account may read it.")
OPS_NOT_CHECKED = "Pending operations could not be checked."
ADMIN_FAILED = ("The platform's database administrator could not be read; nothing was changed. "
                "Check that the active gcloud account may read the service accounts of the "
                "shared project.")
KEYS_FAILED = ("The keys of the platform's database administrator could not be read; nothing "
               "was changed.")
POLICY_FAILED = ("The access policy of the shared project could not be read; nothing was "
                 "changed. Check that the active gcloud account may read it.")
OWN_POLICY_FAILED = ("The access policy of the platform's database administrator could not be "
                     "read; nothing was changed.")
USERS_FAILED = ("The users of the instance %s could not be read although it is running; "
                "nothing was changed.")
UNUSABLE = ("The platform's database administrator cannot be made by this command with these "
            "values and this gcloud account, so nothing was changed.")

ABSENT_LINE = "The platform's database administrator does not exist."
INCOMPLETE_LINE = "The platform's database administrator is incomplete: it lacks %s."
LACKS = {ROLE: "its role to log in to the shared instance",
         IMPERSONATION: "the right of the account that runs this tooling to act as it",
         DATA_API: "the Data API of the shared instance",
         USER: "its database user"}
WOULD = {
    ACCOUNT: "A run with mode=apply would make its account, with no key.",
    ROLE: ("A run with mode=apply would let it log in to the shared instance (%s on the "
           "shared project)." % LOGIN_ROLE),
    IMPERSONATION: ("A run with mode=apply would let the account that runs this tooling, and "
                    "no other, act as it (%s on it alone)." % ACT_AS_ROLE),
    DATA_API: "A run with mode=apply would turn on the Data API of the shared instance.",
    USER: ("A run with mode=apply would make its database user, a member of "
           "cloudsqlsuperuser."),
}
MADE = {
    ACCOUNT: "Made the account of the platform's database administrator, with no key.",
    ROLE: ("The platform's database administrator may now log in to the shared instance "
           "(%s)." % LOGIN_ROLE),
    IMPERSONATION: ("The account that runs this tooling may now act as the platform's "
                    "database administrator (%s)." % ACT_AS_ROLE),
    DATA_API: "Turned on the Data API of the shared instance.",
    USER: "Made the administrator's database user, a member of cloudsqlsuperuser.",
}
MAKE_FAILED = {
    ACCOUNT: ("The account of the platform's database administrator could not be made. Check "
              "that the active gcloud account may create service accounts in the shared "
              "project."),
    ROLE: ("The platform's database administrator could not be given %s on the shared "
           "project, refused after %%s. Check that the active gcloud account may change who "
           "has access to the shared project." % LOGIN_ROLE),
    IMPERSONATION: ("The account that runs this tooling could not be given %s on the "
                    "platform's database administrator, refused after %%s. Check that the "
                    "active gcloud account may change who has access to it." % ACT_AS_ROLE),
    DATA_API: "The Data API of the shared instance could not be turned on.",
    USER: "The administrator's database user could not be made.",
}
MADE_LINE = ("The platform's database administrator is made: its account, its role to log in "
             "and the right of the account that runs this tooling to act as it.")
READY_LINE = ("The platform's database administrator is ready: its database user is a member "
              "of cloudsqlsuperuser.")
DATA_API_OFF = ("The Data API of the shared instance is off: it is turned on by the first run "
                "that finds the instance running.")
NOT_READ_STATE = "The administrator's database user was not read: the shared instance is %s."
NOT_READ_YET = ("The administrator's database user was not read yet: a new permission takes a "
                "minute or two to work at Google. /aleogr:platform-plan reads it again.")
NOT_READ_ANSWER = ("The administrator's database user was not read: the shared instance did "
                   "not answer the read.")
USER_LATER = ("The shared instance is %s: the administrator's database user is made by the "
              "first run that finds it running.")
STATE_CHANGED = ("The state of the shared instance changed during this run: the Data API and "
                 "the administrator's database user, where missing, are made by the first "
                 "run that finds it running.")
UNCHANGED = " Nothing was changed."
ATTENTION_LINES = {
    DISABLED: "The account of the platform's database administrator is disabled.",
    A_KEY: "The platform's database administrator has a key, which this tooling never makes.",
    ANOTHER_ROLE: ("The platform's database administrator holds on the shared project a role "
                   "this tooling does not give it, or its role to log in under a condition."),
    ANOTHER_MEMBER: ("The access policy of the platform's database administrator is not what "
                     "this tooling makes: someone other than the account that runs this "
                     "tooling may act on it, or a role or a condition is not this tooling's."),
    "user type": ("A database user with the administrator's name is in the shared instance "
                  "and is not the kind this tooling makes."),
    "user role": "The administrator's database user is not a member of cloudsqlsuperuser.",
}
READ_BACK_FAILED = "The platform's database administrator could not be read back to confirm it."
READ_BACK_DIFFERS = ("The platform's database administrator, read back, is %s, not as this "
                     "tooling makes it.")

AGAIN = "run gcp-cloud-sql_admin-setup again with the same arguments"
HOW_ATTENTION = ("look at the platform's database administrator in the IAM pages of the shared "
                 "project (its service account, its keys, its roles and who may act as it) and "
                 "at the users of the shared instance: this tooling never changes what it did "
                 "not make")
NOT_READY = "The platform's database administrator is not ready: run /aleogr:platform-plan."
HOW_NOT_READY = "/aleogr:platform-plan, then /aleogr:platform-apply"
NOT_RUNNING_REASON = ("The shared instance is %s: the Data API and the administrator's database "
                      "user are made only while it runs.")
HOW_NOT_RUNNING = "start the shared instance, then " + AGAIN
HOW_FAILED = "read the state (the same arguments with mode=plan), fix what it names, then " \
             + AGAIN
ITEM = "database admin"


# ---------------------------------------------------------------------------
# Arguments and commands


def validate(args):
    problems = []
    for key in args:
        if key not in ARGUMENTS:
            problems.append("%s is not an argument of %s." % (key, SKILL))
    for key in ("sharedProjectId", "instance"):
        if not args.get(key):
            problems.append("%s is missing." % key)
    v = args.get("sharedProjectId")
    if v and not _PROJECT_ID.fullmatch(v):
        problems.append("sharedProjectId is not a GCP project id.")
    v = args.get("instance")
    if v and not _INSTANCE.fullmatch(v):
        problems.append("instance must have 1 to 60 lowercase letters, digits and hyphens, "
                        "starting with a letter.")
    if "mode" in args and args["mode"] not in ("plan", "apply"):
        problems.append("mode must be plan or apply.")
    if "part" in args and args["part"] != PART_USER:
        problems.append("part must be user.")
    return problems


def member_of(account):
    """The IAM member of the active account: a service account when its domain is
    `gserviceaccount.com` or ends in `.gserviceaccount.com`, else a person."""
    domain = account.rsplit("@", 1)[-1].lower()
    if domain == "gserviceaccount.com" or domain.endswith(".gserviceaccount.com"):
        return "serviceAccount:%s" % account
    return "user:%s" % account


def active_account_command():
    return ["gcloud", "config", "get-value", "account"]


def instance_command(shared, instance):
    return ["gcloud", "sql", "instances", "describe", instance, "--project=%s" % shared,
            "--format=json"]


def operations_command(shared, instance):
    return ["gcloud", "sql", "operations", "list", "--instance=%s" % instance,
            "--project=%s" % shared, "--filter=status!=DONE", "--limit=10",
            "--format=value(operationType,status)"]


def admin_command(shared):
    return ["gcloud", "iam", "service-accounts", "describe", common.sql_admin_account(shared),
            "--project=%s" % shared, "--format=json"]


def keys_command(shared):
    return ["gcloud", "iam", "service-accounts", "keys", "list",
            "--iam-account=" + common.sql_admin_account(shared), "--managed-by=user",
            "--project=" + shared, "--format=json"]


def policy_command(shared):
    return ["gcloud", "projects", "get-iam-policy", shared, "--format=json"]


def own_policy_command(shared):
    return ["gcloud", "iam", "service-accounts", "get-iam-policy",
            common.sql_admin_account(shared), "--project=%s" % shared, "--format=json"]


def users_command(shared, instance):
    return ["gcloud", "sql", "users", "list", "--instance=%s" % instance,
            "--project=%s" % shared, "--format=json"]


def sql_command(shared, instance):
    return common.sql_read_command(shared, instance, common.SQL_SYSTEM_DATABASE,
                                   common.SQL_READ_DATABASES)


def account_write(shared):
    return ["gcloud", "iam", "service-accounts", "create", common.SQL_ADMIN_ID,
            "--project=%s" % shared, "--display-name=aleogr shared SQL admin", "--quiet"]


def role_write(shared):
    return ["gcloud", "projects", "add-iam-policy-binding", shared,
            "--member=serviceAccount:%s" % common.sql_admin_account(shared),
            "--role=%s" % LOGIN_ROLE, "--condition=None", "--quiet"]


def impersonation_write(shared, member):
    """The member is the account that runs the tooling: given hidden, so that it is in
    no line and no block."""
    return ["gcloud", "iam", "service-accounts", "add-iam-policy-binding",
            common.sql_admin_account(shared), "--project=%s" % shared,
            common.Hidden("--member=%s" % member, MEMBER_SHOWN),
            "--role=%s" % ACT_AS_ROLE, "--quiet"]


def data_api_write(shared, instance):
    return ["gcloud", "sql", "instances", "patch", instance, "--project=%s" % shared,
            "--data-api-access=%s" % DATA_API_ON, "--quiet"]


def user_write(shared, instance):
    return ["gcloud", "sql", "users", "create", common.sql_admin_user(shared),
            "--instance=%s" % instance, "--project=%s" % shared,
            "--type=cloud_iam_service_account", "--database-roles=cloudsqlsuperuser", "--quiet"]


def writes_of(shared, instance, member, pieces=PIECES):
    """The writes of `pieces` (the five by default), by piece. Only those asked for are
    built: part=user never builds the account's create nor a binding."""
    build = {ACCOUNT: lambda: account_write(shared), ROLE: lambda: role_write(shared),
             IMPERSONATION: lambda: impersonation_write(shared, member),
             DATA_API: lambda: data_api_write(shared, instance),
             USER: lambda: user_write(shared, instance)}
    return dict((p, build[p]()) for p in pieces)


# ---------------------------------------------------------------------------
# Reads and judgement


def _json(c, kind=dict):
    """The JSON of a read that worked, when it is a `kind`; else None. A list read that
    printed nothing is an empty list."""
    if not c.ok:
        return None
    if not c.out.strip():
        return [] if kind is list else None
    try:
        data = json.loads(c.out)
    except ValueError:
        return None
    return data if isinstance(data, kind) else None


def instance_state(policy, state):
    """The state table of gcp-cloud-sql_instance-describe (before the operations)."""
    if policy == "NEVER":
        return "stopped"
    if policy == "ALWAYS":
        if state == "RUNNABLE":
            return "running"
        if state == "PENDING_CREATE":
            return "creating"
        return "starting"
    return "unknown"


def judge_project_policy(policy, shared):
    """(held, other) of the shared project's policy: whether the administrator holds its
    role to log in as this tooling gives it (no condition), and whether it holds there
    anything else (another role, or that role under a condition)."""
    bindings = policy.get("bindings", []) if isinstance(policy, dict) else None
    if not isinstance(bindings, list):
        return False, True
    member = ("serviceAccount:%s" % common.sql_admin_account(shared)).lower()
    held, other = False, False
    for b in bindings:
        if not isinstance(b, dict):
            other = True
            continue
        members = b.get("members")
        if not isinstance(members, list):
            if members is not None:
                other = True
            continue
        if not any(isinstance(m, str) and m.lower() == member for m in members):
            continue
        if b.get("role") == LOGIN_ROLE and not b.get("condition"):
            held = True
        else:
            other = True
    return held, other


def judge_own_policy(policy, member):
    """(held, other) of the administrator's own policy: whether it is exactly one binding
    of the impersonation's role to `member` alone, with no condition, and whether it
    holds anything else (another member, even alone; another role; a condition)."""
    bindings = policy.get("bindings", []) if isinstance(policy, dict) else None
    if not isinstance(bindings, list):
        return False, True
    if not bindings:
        return False, False
    if len(bindings) == 1:
        b = bindings[0]
        if (isinstance(b, dict) and b.get("role") == ACT_AS_ROLE and not b.get("condition")
                and isinstance(b.get("members"), list) and len(b["members"]) == 1
                and isinstance(b["members"][0], str)
                and b["members"][0].lower() == member.lower()):
            return True, False
    return False, True


def judge_users(users, shared):
    """(listed, other): whether the administrator's user is among the instance's users,
    and whether an entry of that name is not an IAM service-account user."""
    name = common.sql_admin_user(shared)
    listed, other = False, False
    for u in users:
        if not isinstance(u, dict) or u.get("name") != name:
            continue
        listed = True
        if u.get("type") != USER_TYPE:
            other = True
    return listed, other


def read_user(ctx, shared, instance):
    """The first SQL read, as the administrator: (READY, None), (ATTENTION, None) when it
    is not a member of `cloudsqlsuperuser`, or (NOT_READ, why)."""
    rows, why = common.sql_answer(ctx.read(sql_command(shared, instance)))
    if why:
        return NOT_READ, why
    answers = set(row.get("admin") for row in rows)
    if not rows or None in answers:
        return NOT_READ, "unreadable"
    if answers == {"true"}:
        return READY, None
    return ATTENTION, None


def read_instance(ctx, shared, instance):
    """The instance as it is now: (state, `on` or `off` of the Data API, notes), or None
    when it could not be read. While it looks running, its pending operations are read
    too: an update under way is `starting`."""
    data = _json(ctx.read(instance_command(shared, instance)))
    if data is None:
        return None
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    state = instance_state(settings.get("activationPolicy"), data.get("state"))
    notes = []
    if state == "running":
        ops = ctx.read(operations_command(shared, instance))
        if not ops.ok:
            notes.append(OPS_NOT_CHECKED)
        elif any(line.split()[:1] == ["UPDATE"] for line in ops.out.splitlines()):
            state = "starting"
    return state, "on" if settings.get("dataApiAccess") == DATA_API_ON else "off", notes


def _blank():
    return {"failed": None, "notes": [], "state": None, "missing": [], "attention": [],
            "causes": [], "instanceState": None, "dataApi": None, "why": None}


def outputs_of(j):
    return {"state": j["state"], "missing": list(j["missing"]),
            "attention": list(j["attention"]), "instanceState": j["instanceState"],
            "dataApi": j["dataApi"], "why": j["why"]}


def _cause(j, word, line=None):
    if word not in j["attention"]:
        j["attention"].append(word)
    j["causes"].append(line or word)


def judge(ctx, shared, instance, member):
    """Every read, in order, and what they say: a dict with `failed` (a sentence, or
    None), the outputs' keys, `notes` and `causes` (the keys of ATTENTION_LINES)."""
    j = _blank()

    read = read_instance(ctx, shared, instance)
    if read is None:
        j["failed"] = INSTANCE_FAILED % instance
        return j
    state, j["dataApi"], j["notes"] = read
    running = state == "running"
    j["instanceState"] = state

    c = ctx.read(admin_command(shared))
    if not c.ok:
        if _ABSENT.search(c.text):
            j["state"] = MISSING
            j["missing"] = [ACCOUNT, ROLE, IMPERSONATION]
            if running:
                j["missing"] += ([DATA_API] if j["dataApi"] == "off" else []) + [USER]
            return j
        j["failed"] = ADMIN_FAILED
        return j
    account = _json(c)
    if account is None:
        j["failed"] = ADMIN_FAILED
        return j
    if account.get("disabled") not in (None, False):
        _cause(j, DISABLED)

    keys = _json(ctx.read(keys_command(shared)), list)
    if keys is None:
        j["failed"] = KEYS_FAILED
        return j
    if keys:
        _cause(j, A_KEY)

    policy = _json(ctx.read(policy_command(shared)))
    if policy is None:
        j["failed"] = POLICY_FAILED
        return j
    role, other = judge_project_policy(policy, shared)
    if other:
        _cause(j, ANOTHER_ROLE)

    own = _json(ctx.read(own_policy_command(shared)))
    if own is None:
        j["failed"] = OWN_POLICY_FAILED
        return j
    impersonation, other = judge_own_policy(own, member)
    if other:
        _cause(j, ANOTHER_MEMBER)

    listed = False
    if running:
        users = _json(ctx.read(users_command(shared, instance)), list)
        if users is None:
            j["failed"] = USERS_FAILED % instance
            return j
        listed, other = judge_users(users, shared)
        if other:
            _cause(j, ITS_USER, "user type")

    if j["attention"]:
        j["state"] = ATTENTION
        return j
    missing = ([] if role else [ROLE]) + ([] if impersonation else [IMPERSONATION])
    if running:
        missing += ([DATA_API] if j["dataApi"] == "off" else []) + ([] if listed else [USER])
    j["missing"] = missing
    if missing:
        j["state"] = INCOMPLETE
        return j
    if not running:
        j["state"] = NOT_READ
        return j
    _say_user(j, *read_user(ctx, shared, instance))
    return j


def read_member(ctx):
    """The first read: the member of the active account, or None when it is not read."""
    c = ctx.read(active_account_command())
    account = c.out.strip() if c.ok else ""
    return member_of(account) if account else None


def admin_state(ctx, shared, instance):
    """The state of the platform's database administrator, by the reads and the judgement
    of mode=plan (the active account, then judge()), for the other skills of this plugin:
    `(state, why)`. Writes nothing and waits for nothing; `shared` and `instance` are the
    caller's, already checked.

    `state` is the outputs' `state` of mode=plan: READY, NOT_READ, MISSING, INCOMPLETE,
    ATTENTION, or None when a read failed (mode=plan ends `failed`). Only READY lets a
    caller write with SQL. `why` is None for READY, else a short text of this tooling's
    own words (never Google's): for NOT_READ, sql_answer's word, or `instance <state>`
    when the instance is not running; for MISSING and INCOMPLETE, `missing: <pieces>`;
    for ATTENTION, `needs attention: <causes>`; for None, `not read`."""
    member = read_member(ctx)
    if member is None:
        return None, "not read"
    j = judge(ctx, shared, instance, member)
    return j["state"], _why(j)


def _why(j):
    state = j["state"]
    if j["failed"] or state is None:
        return "not read"
    if state == READY:
        return None
    if state == NOT_READ:
        return j["why"] or "instance %s" % j["instanceState"]
    if state == ATTENTION:
        return "needs attention: %s" % ", ".join(j["attention"])
    return "missing: %s" % ", ".join(j["missing"])


def not_ready_for_user(j):
    """part=user: whether the pieces platform-apply makes are not as they must be (the
    account absent, its role or impersonation missing, or anything needing attention)."""
    return (j["state"] in (MISSING, ATTENTION)
            or (j["state"] == INCOMPLETE
                and any(p in j["missing"] for p in (ACCOUNT, ROLE, IMPERSONATION))))


def _say_user(j, verdict, why):
    """Put the SQL read's verdict in a judgement whose every piece is there."""
    j["state"], j["why"], j["attention"], j["causes"] = verdict, why, [], []
    if verdict == ATTENTION:
        _cause(j, ITS_USER, "user role")


def _and(words):
    if len(words) == 1:
        return words[0]
    return "%s and %s" % (", ".join(words[:-1]), words[-1])


def _tries(n):
    return "%d %s" % (n, "try" if n == 1 else "tries")


def state_lines(j, changed=False):
    """The lines of a judgement that did not fail. `changed`: this run wrote something,
    so no line says that nothing was changed."""
    lines = list(j["notes"])
    state = j["state"]
    if state == ATTENTION:
        return lines + [ATTENTION_LINES[c] + ("" if changed else UNCHANGED)
                        for c in j["causes"]]
    if state == MISSING:
        lines.append(ABSENT_LINE)
    elif state == INCOMPLETE:
        lines.append(INCOMPLETE_LINE % _and([LACKS[p] for p in j["missing"]]))
    elif state == READY:
        lines.append(READY_LINE)
    else:
        lines.append(MADE_LINE)
        if j["instanceState"] != "running":
            lines.append(DATA_API_OFF if j["dataApi"] == "off"
                         else NOT_READ_STATE % j["instanceState"])
        elif j["why"] == "administrator":
            lines.append(NOT_READ_YET)
        else:
            lines.append(NOT_READ_ANSWER)
    if state in (MISSING, INCOMPLETE) and j["instanceState"] != "running":
        lines.append(DATA_API_OFF if j["dataApi"] == "off" else USER_LATER % j["instanceState"])
    return lines


# ---------------------------------------------------------------------------
# The run


def run(args, ctx):
    mode = args.get("mode") or DEFAULT_MODE
    shown_mode = mode if mode in ("plan", "apply") else DEFAULT_MODE
    problems = validate(args)
    if problems:
        return ctx.failed(problems, outputs_of(_blank()), cost=dict(COST), mode=shown_mode)
    shared, instance = args["sharedProjectId"], args["instance"]
    part = args.get("part")

    def result(status, j, lines, pending=()):
        return ctx.result(status, outputs_of(j), cost=dict(COST), lines=lines,
                          pending=list(pending), mode=shown_mode)

    def failed(j, lines):
        return result("failed", j, lines,
                      [{"item": ITEM, "reason": "failed", "how": HOW_FAILED}])

    def blocked(j, lines):
        return result("blocked", j, lines, [
            {"item": ITEM, "reason": "needs attention", "how": HOW_ATTENTION}])

    # Read 1: who runs this, the one member that may act as the administrator.
    member = read_member(ctx)
    if member is None:
        return failed(_blank(), [NO_ACCOUNT])

    # Every write this run can make, checked against the allowlist in both modes.
    pieces = (DATA_API, USER) if part == PART_USER else PIECES
    writes = writes_of(shared, instance, member, pieces)
    if any(common.write_refusal(SKILL, writes[p], root=ctx.root) for p in pieces):
        return failed(_blank(), [UNUSABLE])

    j = judge(ctx, shared, instance, member)
    if j["failed"]:
        return failed(j, j["notes"] + [j["failed"]])
    if part == PART_USER and not_ready_for_user(j):
        # The account and its bindings are platform-apply's: never made here.
        attention = j["state"] == ATTENTION
        return result("blocked", j, [NOT_READY] + state_lines(j), [{
            "item": ITEM, "reason": "needs attention" if attention else "not ready",
            "how": HOW_ATTENTION if attention else HOW_NOT_READY}])
    if j["state"] == ATTENTION:
        return blocked(j, state_lines(j))
    if part == PART_USER and j["instanceState"] != "running":
        return result("pending", j, state_lines(j) + [UNCHANGED.strip()], [{
            "item": ITEM, "reason": NOT_RUNNING_REASON % j["instanceState"],
            "how": HOW_NOT_RUNNING}])
    todo = [p for p in pieces if p in j["missing"]]
    if not todo:
        return result("unchanged", j, state_lines(j))
    if mode != "apply":
        return result("would-update", j, state_lines(j) + [WOULD[p] for p in todo])

    # In a `failed` answer the failure is said first and what was made after it: a
    # caller (platform-apply) says the cause of its stop with the first sentence.
    lines, made = [], []
    moved = None  # the piece whose write failed on an instance that is no longer running
    for piece in todo:
        if piece in (DATA_API, USER) and j["instanceState"] != "running":
            continue  # never reached: judge names them only while running
        tries = 0
        while True:
            tries += 1
            c = ctx.write(writes[piece])
            if c.ok:
                lines.append(MADE[piece])
                made.append(piece)
                break
            if piece not in (ROLE, IMPERSONATION):
                if piece in (DATA_API, USER):
                    # The instance may have stopped under this run: read again, it
                    # decides whether this is a failure or the next run's to make.
                    now = read_instance(ctx, shared, instance)
                    if now is not None and now[0] != "running":
                        moved = piece
                        break
                return failed(j, [MAKE_FAILED[piece]] + lines)
            visible_later = any(w in c.text for w in NOT_VISIBLE)
            if not visible_later or tries >= BINDING_TRIES or not ctx.wait():
                sentence = MAKE_FAILED[piece] % _tries(tries)
                if ctx.wait_refused:
                    return result("pending", j, lines + [sentence, common.WAIT_BUDGET_SENTENCE],
                                  [ctx.wait_budget_item()])
                return failed(j, [sentence] + lines)
        if moved:
            break

    after = judge(ctx, shared, instance, member)
    if after["failed"]:
        return failed(after, [MAKE_FAILED[moved] if moved else READ_BACK_FAILED] + lines)
    # A new permission takes a minute or two to work at Google: the SQL read alone is
    # tried again, and a read still refused is never a failure.
    tries = 1
    while (after["state"] == NOT_READ and after["why"] == "administrator"
           and (IMPERSONATION in made or USER in made)
           and tries < SQL_TRIES and ctx.wait()):
        tries += 1
        _say_user(after, *read_user(ctx, shared, instance))
    if after["state"] == ATTENTION:
        return blocked(after, lines + state_lines(after, changed=bool(made)))
    if moved:
        # The write failed and the instance is no longer running: with it read back not
        # running, and nothing else missing, what was not made is the next run's.
        if after["instanceState"] == "running" or after["state"] in (MISSING, INCOMPLETE):
            return failed(after, [MAKE_FAILED[moved]] + lines)
        return result("updated" if made else "unchanged", after,
                      lines + state_lines(after) + [STATE_CHANGED])
    if after["state"] in (MISSING, INCOMPLETE):
        # Not running at the first read and running now: the Data API and the user were
        # never this run's to make, so they alone still missing is no failure.
        later = (after["state"] == INCOMPLETE and j["instanceState"] != "running"
                 and all(p in (DATA_API, USER) for p in after["missing"]))
        if not later:
            return failed(after, [READ_BACK_DIFFERS % after["state"]] + lines)
        return result("updated", after, lines + state_lines(after) + [STATE_CHANGED])
    return result("updated", after, lines + state_lines(after))
