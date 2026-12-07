"""gcp-cloud-sql_database-describe: an aleogr project's database on the shared Cloud SQL
instance, its users and their connection roles. Read-only.

The rules are this module's, pinned by its unit tests
(tests/unit/test_gcp_cloud_sql_database_describe.py) and its scenarios. It was built
from skills/gcp-cloud-sql_database-describe/SKILL.md as that text was before the skill
became a shell over this command (the text is in the repository's history, at the commit
before that change): the same reads, in the same order, the same states and the same
result block. The result block holds no e-mail: accounts are written by their position.

Stage 6.2a added the read of the grants: two SQL reads through the platform's database
administrator, only when the instance runs and the database exists, and their judgement
(`judge`). Nothing a command printed is ever in a line or in the block: a grantee's or an
owner's name, which comes from the rows of a read that worked, is only ever printed in a
line, only when it is a plain name (`_shown`: a person's address or a name that is prose
is `a role this tooling does not name`), and never used to build a command.

Stage 6.2b added the column `grantable` to both reads (a row without it is `unreadable`)
and the kind `leaving`: the user of a component of the same project that is not among
`accounts` (one leaving the database), whose grants are the removal's to take back. A
user of `accounts`, or a `leaving` one, that may pass a privilege on is an `other`.

`judge` is the one judgement of the rows: the writing skills of this plugin call it as it
is here, loading this module from its file as gcp_cloud_sql_database_remove loads its
sibling (`_sibling("gcp_cloud_sql_database_describe").judge(...)`), never a copy. So are,
beside it, the two reads themselves (`read_rows`), what one user holds by the same rules
(`user_grants`: whether gcp-cloud-sql_access-grant has anything to give or must stop,
whether gcp-cloud-sql_access-remove has anything to take back), and 6.2a's line of the
grants not read (`not_read_line`)."""

import json
import re

import aleogr_common as common

FAMILY = "db"
PROVIDER = "gcp-cloud-sql"
ACTION = "database-describe"
RESULT_MODE = "plan"  # the skill has no mode: its block always says plan

_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_INSTANCE = re.compile(r"^[a-z][a-z0-9-]{0,59}$")
_PROJECT = re.compile(r"^[a-z]([a-z0-9-]{0,12}[a-z0-9])?$")
_ACCOUNT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]"
                      r"\.iam\.gserviceaccount\.com$")
_ENVIRONMENTS = ("dev", "hom", "prd")
_ARGS = ("sharedProjectId", "instance", "project", "environment", "accounts")

CLIENT = "roles/cloudsql.client"
INSTANCE_USER = "roles/cloudsql.instanceUser"

INSTANCE_FAILED = ("The instance %s of the shared project could not be read; nothing was "
                   "changed. Check that it exists and that the active gcloud account may read it.")
POLICY_FAILED = ("The access policy of the shared project could not be read; nothing was "
                 "changed. Check that the active gcloud account may read it.")
LISTS_FAILED = ("The databases and users of the instance %s could not be read although it is "
                "running; nothing was changed.")
NOT_READ = "The database and its users were not read: the shared instance is %s."
OPS_NOT_CHECKED = "Pending operations could not be checked."


DB_OWNER = "cloudsqlsuperuser"
SCHEMA_OWNER = "pg_database_owner"
PUBLIC = "PUBLIC"
# A role's name that a line may print (see _shown), and what stands for any other.
_NAME = re.compile(r"[a-z0-9_.@-]{1,63}")
UNNAMED = "a role this tooling does not name"
# What each place's grantees hold on a database as this tooling makes it (proof 6 of
# stage 6.2, and the three statements of 6.2b).
_DB_OWNER_HOLDS = frozenset(("CONNECT", "CREATE", "TEMPORARY"))
_DB_USER_HOLDS = frozenset(("CONNECT", "TEMPORARY"))
_SCHEMA_CLOUD_SQL_HOLDS = frozenset(("CREATE", "USAGE"))
_SCHEMA_PUBLIC_HOLDS = frozenset(("USAGE",))
_SCHEMA_USER_HOLDS = frozenset(("CREATE",))
_DATABASES_COLUMNS = ("database", "owner", "grantee", "privilege", "grantable", "admin")
_SCHEMA_COLUMNS = ("schema", "owner", "grantee", "privilege", "grantable")
# A user of the project's own: `<project>-<component>@<project id>.iam` (see judge).
_USER = re.compile(r"([a-z0-9-]+)@([a-z][a-z0-9-]{4,28}[a-z0-9])\.iam")
# The whys that mean the administrator is not ready; any other is the instance's.
_ADMIN_WHYS = ("administrator", "data api", "user")

GRANTS_OPEN = ("The database %s is open to the other projects of the shared instance: "
               "PUBLIC holds %s on it.")
GRANTS_LACKS = "Account %d: its user lacks %s."
LACKS_DATABASE = "%s on the database"
LACKS_SCHEMA = "CREATE on the schema public"
GRANTS_DB_OTHER = "On the database %s, %s holds %s, which this tooling does not give."
GRANTS_SCHEMA_OTHER = ("On the schema public of %s, %s holds %s, which this tooling does "
                       "not give.")
# Stage 6.2b: the grantee of these two is a user of a component (of `accounts`, or
# `leaving`): the line names the component (USER_OF), never its database user.
GRANTS_DB_PASS_ON = ("On the database %s, %s may pass on %s, which this tooling does not "
                     "give.")
GRANTS_SCHEMA_PASS_ON = ("On the schema public of %s, %s may pass on %s, which this tooling "
                         "does not give.")
USER_OF = "the user of %s"
USER_OF_ACCOUNT = "the user of account %d"
GRANTS_LEAVING = ("%s is not declared with the database and its user still holds grants on "
                  "%s: they are taken back when it is removed.")
GRANTS_DB_OWNER = "The database %s is owned by %s, not by " + DB_OWNER + "."
GRANTS_SCHEMA_OWNER = "The schema public of %s is owned by %s, not by " + SCHEMA_OWNER + "."
GRANTS_NOBODY = "Nobody holds any privilege on the database %s, not even its owner."
GRANTS_AS_MADE = "The grants of the database %s are as this tooling makes them."
GRANTS_NO_ADMIN = ("The grants of the database %s were not read: the platform's database "
                   "administrator is not ready.")
GRANTS_NO_ANSWER = ("The grants of the database %s were not read: the shared instance did "
                    "not answer the read.")


def database_name(project, environment):
    return "%s_%s" % (project.replace("-", "_"), environment)


def user_name(account):
    return account[:-len(".gserviceaccount.com")]


def _validate(args):
    """(sentences, database): every broken rule's sentence, in table order."""
    problems = []
    for key in _ARGS:
        if not args.get(key):
            problems.append("%s is missing." % key)
    v = args.get("sharedProjectId")
    if v and not _PROJECT_ID.match(v):
        problems.append("sharedProjectId is not a GCP project id.")
    v = args.get("instance")
    if v and not _INSTANCE.match(v):
        problems.append("instance must have 1 to 60 lowercase letters, digits and hyphens, "
                        "starting with a letter.")
    project_ok = bool(args.get("project")) and bool(_PROJECT.match(args["project"]))
    if args.get("project") and not project_ok:
        problems.append("project must have 1 to 14 lowercase letters, digits and hyphens, "
                        "starting with a letter and not ending with a hyphen.")
    env_ok = args.get("environment") in _ENVIRONMENTS
    if args.get("environment") and not env_ok:
        problems.append("environment must be dev, hom or prd.")
    if args.get("accounts"):
        seen = set()
        for n, entry in enumerate(args["accounts"].split(","), 1):
            if not _ACCOUNT.match(entry):
                problems.append("Entry %d of accounts is not the address of a service account "
                                "(<id>@<project id>.iam.gserviceaccount.com)." % n)
                continue
            if entry in seen:
                problems.append("Entry %d of accounts is given twice." % n)
                continue
            seen.add(entry)
            length = len(user_name(entry))
            if length > 63:
                problems.append("The database user of entry %d of accounts would have %d "
                                "characters: PostgreSQL allows 63." % (n, length))
    database = database_name(args["project"], args["environment"]) if (
        project_ok and env_ok) else None
    return problems, database


def _state(policy, state):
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


def _holders(policy, role):
    """The lowercased members of every binding of exactly `role`, condition or not."""
    out = set()
    bindings = policy.get("bindings") if isinstance(policy, dict) else None
    for b in bindings if isinstance(bindings, list) else []:
        if isinstance(b, dict) and b.get("role") == role:
            for m in b.get("members") or []:
                if isinstance(m, str):
                    out.add(m.lower())
    return out


def _lines_of(text):
    return set(line.strip() for line in (text or "").splitlines() if line.strip())


def _outputs(state, database, exists, users, read, grants=None):
    """`grants` is None where the grants were not looked for (the instance is not
    running, the database does not exist, the run failed before)."""
    return {"instanceState": state, "database": database, "databaseExists": exists,
            "users": users, "read": read, "grants": grants}


def _shown(name):
    """A role's name as a line shows it. A name read from the database is PostgreSQL's
    free text, and a person's database user is an e-mail address: it is printed only
    when it is `PUBLIC` or made of lowercase letters, digits, `_`, `.`, `@` and `-` (at
    most 63), and either holds no `@` or ends in `.iam` (the user of a service account).
    Anything else is UNNAMED: no address and no sentence of a name reaches a line."""
    if name == PUBLIC:
        return name
    if _NAME.fullmatch(name) and ("@" not in name or name.endswith(".iam")):
        return name
    return UNNAMED


def _printable(text):
    """What cannot be printed becomes `?`, so a privilege cannot break a line in two."""
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def _well_formed(rows, columns):
    return all(isinstance(row, dict) and all(isinstance(row.get(c), str) for c in columns)
               for row in rows)


def _by_grantee(rows):
    """({grantee: set of privileges}, {grantee: set of the privileges it may pass on}, the
    grantees in the order of the rows). Only `false` is a privilege it may not pass on:
    any other value of `grantable` is taken as one it may, so a value never seen cannot
    make a row read as this tooling makes it."""
    held = {}
    passes = {}
    order = []
    for row in rows:
        if row["grantee"] not in held:
            held[row["grantee"]] = set()
            passes[row["grantee"]] = set()
            order.append(row["grantee"])
        held[row["grantee"]].add(row["privilege"])
        if row["grantable"] != "false":
            passes[row["grantee"]].add(row["privilege"])
    return held, passes, order


def _privileges(names):
    return ", ".join(_printable(n) for n in sorted(names))


def _project_of(database):
    """The project of the database `<project>_<environment>` (a project's name has no `_`:
    its `-` are written `_`)."""
    return database.rsplit("_", 1)[0].replace("_", "-")


def _project_id_of(names):
    """The one project id of the users `names` (`<id>@<project id>.iam`), or None when
    there is none or more than one."""
    ids = set(n.split("@", 1)[1][:-len(".iam")] for n in names if "@" in n)
    return ids.pop() if len(ids) == 1 else None


def _leaving_component(grantee, project, project_id, names):
    """The component whose user `grantee` is when it is `leaving`: a user
    `<project>-<component>@<project id>.iam` of the project id of the accounts, that is not
    the user of one of them; else None. A user of a project whose name only begins the same
    (`pilot-x-web@…` beside `pilot`) is in another project id: not leaving."""
    if project_id is None or grantee in names:
        return None
    m = _USER.fullmatch(grantee)
    if m is None or m.group(2) != project_id or not m.group(1).startswith(project + "-"):
        return None
    component = m.group(1)[len(project) + 1:]
    return component if common.component_name_ok(component) else None


def _user_shown(grantee, project, names, component=None):
    """How a line of what a component's user may pass on names it: by its component
    (USER_OF), `component` when it is `leaving`; a user of `accounts` whose name is not
    `<project>-<component>@…` by its account's number, as GRANTS_LACKS does."""
    if component is None:
        m = _USER.fullmatch(grantee)
        if m is not None and m.group(1).startswith(project + "-"):
            name = m.group(1)[len(project) + 1:]
            if common.component_name_ok(name):
                component = name
    if component is not None:
        return USER_OF % component
    return USER_OF_ACCOUNT % (names.index(grantee) + 1)


def judge(database, accounts, database_rows, schema_rows, project_id=None):
    """(grants, per account, lines) of the two reads' rows, by the table of the plan.

    `database` is `<project>_<environment>`; `accounts` the addresses of the service
    accounts whose users are declared with it (`<id>@<project id>.iam.gserviceaccount.com`,
    may be empty); `database_rows` the first read's rows (every database of the instance:
    the others' are left out), `schema_rows` the second's (the schema `public` of
    `database`), each a dict of text as common.sql_answer gives them, with the columns of
    _DATABASES_COLUMNS and _SCHEMA_COLUMNS. `project_id` is the project id of the
    project's users; None takes the one of `accounts` (none when they are of several or
    there is none: then nobody is `leaving`).

    Returns:
    - grants: {"read": True, "why": None, "open": bool (PUBLIC holds anything on the
      database), "others": int (the count of `other` lines), "leaving": [component, ...]
      (in the order of the rows, each once)};
    - per account: one {"connect", "temporary", "create"} of bools per entry of
      `accounts`, in order;
    - lines: the open line, then each account's lack, then the `other` lines, then the
      `leaving` lines; or the one line of a database as this tooling makes it.

    A row that is neither Cloud SQL's, nor PUBLIC's on the database, nor a grant of this
    tooling to the user of an account, nor one of a `leaving` user, is an `other`: said in a
    line and counted, never changed. So is a privilege the user of an account, or a
    `leaving` user, may pass on (`grantable`); it is not judged for any other grantee."""
    names = [user_name(a) for a in accounts]
    project = _project_of(database)
    if project_id is None:
        project_id = _project_id_of(names)
    lines = []
    others = []
    leaving = []

    def leaving_of(grantee):
        component = _leaving_component(grantee, project, project_id, names)
        if component is not None and component not in leaving:
            leaving.append(component)
        return component

    # The database.
    rows = [r for r in database_rows if r["database"] == database]
    held, passes, order = _by_grantee(rows)
    db_owner = rows[0]["owner"] if rows else None
    if not rows:
        others.append(GRANTS_NOBODY % database)
    elif db_owner != DB_OWNER:
        others.append(GRANTS_DB_OWNER % (database, _shown(db_owner)))
    is_open = PUBLIC in held
    if is_open:
        lines.append(GRANTS_OPEN % (database, _privileges(held[PUBLIC])))
    for grantee in order:
        if grantee == PUBLIC:
            continue
        component = leaving_of(grantee)
        if component is not None:
            extra = set()
        elif grantee in names:
            extra = held[grantee] - _DB_USER_HOLDS
        elif grantee == db_owner:
            extra = held[grantee] - _DB_OWNER_HOLDS
        else:
            extra = held[grantee]
        if extra:
            others.append(GRANTS_DB_OTHER % (database, _shown(grantee), _privileges(extra)))
        if (component is not None or grantee in names) and passes[grantee]:
            others.append(GRANTS_DB_PASS_ON % (
                database, _user_shown(grantee, project, names, component),
                _privileges(passes[grantee])))

    # Its schema `public`.
    schema_held, schema_passes, schema_order = _by_grantee(schema_rows)
    schema_owner = schema_rows[0]["owner"] if schema_rows else None
    if schema_rows and schema_owner != SCHEMA_OWNER:
        others.append(GRANTS_SCHEMA_OWNER % (database, _shown(schema_owner)))
    for grantee in schema_order:
        component = None if grantee == PUBLIC else leaving_of(grantee)
        if grantee == PUBLIC:
            extra = schema_held[grantee] - _SCHEMA_PUBLIC_HOLDS
        elif component is not None:
            extra = set()
        elif grantee in names:
            extra = schema_held[grantee] - _SCHEMA_USER_HOLDS
        elif grantee in (schema_owner, DB_OWNER):
            extra = schema_held[grantee] - _SCHEMA_CLOUD_SQL_HOLDS
        else:
            extra = schema_held[grantee]
        if extra:
            others.append(GRANTS_SCHEMA_OTHER % (database, _shown(grantee),
                                                 _privileges(extra)))
        if (component is not None or grantee in names) and schema_passes[grantee]:
            others.append(GRANTS_SCHEMA_PASS_ON % (
                database, _user_shown(grantee, project, names, component),
                _privileges(schema_passes[grantee])))

    # The accounts.
    per_account = []
    lacking = []
    for n, name in enumerate(names, 1):
        on_db = held.get(name, set())
        item = {"connect": "CONNECT" in on_db, "temporary": "TEMPORARY" in on_db,
                "create": "CREATE" in schema_held.get(name, set())}
        per_account.append(item)
        missing = [p for p, key in (("CONNECT", "connect"), ("TEMPORARY", "temporary"))
                   if not item[key]]
        parts = []
        if missing:
            parts.append(LACKS_DATABASE % ", ".join(missing))
        if not item["create"]:
            parts.append(LACKS_SCHEMA)
        if len(parts) == 2:
            lacking.append(GRANTS_LACKS % (n, "both %s and %s" % tuple(parts)))
        elif parts:
            lacking.append(GRANTS_LACKS % (n, parts[0]))
    lines.extend(lacking)
    lines.extend(others)
    lines.extend(GRANTS_LEAVING % (component, database) for component in leaving)
    if not lines:
        lines.append(GRANTS_AS_MADE % database)
    grants = {"read": True, "why": None, "open": is_open, "others": len(others),
              "leaving": leaving}
    return grants, per_account, lines


def user_grants(database, user, database_rows, schema_rows):
    """What the database user `user` (`<id>@<project id>.iam`) holds on `database` and on
    its schema `public`, by the same rows and rules as judge, for the writing skills of
    this plugin (stage 6.2b): {"connect", "temporary", "create": bools (the three
    privileges this tooling gives it), "database": bool (it holds anything on the
    database), "schema": bool (anything on the schema), "other": bool (it holds there a
    privilege this tooling does not give, or may pass one on: judge's `other` lines for
    the user of an account)}. `database_rows` are the first read's (every database:
    the others' are left out), `schema_rows` the second's, or None when it was not
    made (the database does not exist)."""
    rows = [r for r in database_rows if r["database"] == database]
    held, passes, _ = _by_grantee(rows)
    schema_held, schema_passes, _ = _by_grantee(
        [r for r in schema_rows or [] if r["schema"] == "public"])
    on_db = held.get(user, set())
    on_schema = schema_held.get(user, set())
    other = bool(on_db - _DB_USER_HOLDS or on_schema - _SCHEMA_USER_HOLDS
                 or passes.get(user) or schema_passes.get(user))
    return {"connect": "CONNECT" in on_db, "temporary": "TEMPORARY" in on_db,
            "create": "CREATE" in on_schema, "database": bool(on_db),
            "schema": bool(on_schema), "other": other}


def database_listed(database, database_rows):
    """Whether the first read has rows of `database`: a database that exists always has
    some (its owner's, PostgreSQL's defaults filled in); none is a database absent."""
    return any(r["database"] == database for r in database_rows)


def not_read_line(database, why):
    """6.2a's line of the grants not read, by sql_answer's `why`."""
    return (GRANTS_NO_ADMIN if why in _ADMIN_WHYS else GRANTS_NO_ANSWER) % database


def _not_read(database, why):
    grants = {"read": False, "why": why, "open": None, "others": None, "leaving": None}
    return grants, not_read_line(database, why)


def read_rows(ctx, shared, instance, database, schema=True, listed_only=True):
    """The two reads, as the administrator: (database rows, schema rows, why). The first
    read's rows are every database's; the second read's, of the schema `public` of
    `database`, only when `schema` and, with `listed_only`, the first read has rows of
    `database` (else None: the writing skills read no schema of a database absent). `why` is sql_answer's word for the first read that did not answer, a row
    without the columns of the read is `unreadable`; then no rows are given. One copy
    of the reads, for this skill and for the writing skills of this plugin."""
    rows, why = common.sql_answer(ctx.read(common.sql_read_command(
        shared, instance, common.SQL_SYSTEM_DATABASE, common.SQL_READ_DATABASES)))
    if why is None and not _well_formed(rows, _DATABASES_COLUMNS):
        why = "unreadable"
    if why is not None:
        return None, None, why
    if not schema or (listed_only and not database_listed(database, rows)):
        return rows, None, None
    schema_rows, why = common.sql_answer(ctx.read(common.sql_read_command(
        shared, instance, database, common.SQL_READ_SCHEMA)))
    if why is None and not _well_formed(schema_rows, _SCHEMA_COLUMNS):
        why = "unreadable"
    if why is not None:
        return None, None, why
    return rows, [r for r in schema_rows if r["schema"] == "public"], None


def _read_grants(ctx, shared, instance, database, accounts):
    """The two reads and their judgement: (grants, per account or None, lines). The
    second read is made only when the first answered. Neither failing fails the skill."""
    rows, schema_rows, why = read_rows(ctx, shared, instance, database, listed_only=False)
    if why is not None:
        grants, line = _not_read(database, why)
        return grants, None, [line]
    return judge(database, accounts, rows, schema_rows or [])


def _account_sentence(n, account, item):
    if item["user"] is None:
        user = "not read as a user of the instance"
    elif item["user"]:
        user = "a user of the instance"
    else:
        user = "not a user of the instance"
    if item["client"] and item["instanceUser"]:
        roles = "both %s and %s" % (CLIENT, INSTANCE_USER)
    elif item["client"]:
        roles = "%s only" % CLIENT
    elif item["instanceUser"]:
        roles = "%s only" % INSTANCE_USER
    else:
        roles = "neither %s nor %s" % (CLIENT, INSTANCE_USER)
    return "Account %d (%s): %s; it holds %s." % (n, account, user, roles)


def run(args, ctx):
    problems, database = _validate(args)
    if problems:
        return ctx.failed(problems, _outputs(None, database, None, [], False))
    shared = args["sharedProjectId"]
    instance = args["instance"]
    accounts = args["accounts"].split(",")
    resources = [{"type": "instance", "id": "%s/%s" % (shared, instance), "name": instance,
                  "labels": {}}]

    # Step 1: the instance and its state.
    c = ctx.read(["gcloud", "sql", "instances", "describe", instance,
                  "--project=%s" % shared, "--format=json"])
    data = None
    if c.ok:
        try:
            data = json.loads(c.out)
        except ValueError:
            data = None
    if not isinstance(data, dict):
        return ctx.failed(INSTANCE_FAILED % instance, _outputs(None, database, None, [], False))
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    policy = settings.get("activationPolicy")
    state = _state(policy, data.get("state"))
    notes = []
    if policy == "ALWAYS" and data.get("state") == "RUNNABLE":
        ops = ctx.read(["gcloud", "sql", "operations", "list", "--instance=%s" % instance,
                        "--project=%s" % shared, "--filter=status!=DONE", "--limit=10",
                        "--format=value(operationType,status)"])
        if not ops.ok:
            notes.append(OPS_NOT_CHECKED)
        elif any(line.split()[:1] == ["UPDATE"] for line in ops.out.splitlines()):
            state = "starting"

    # Step 2: the shared project's policy, whatever the state.
    p = ctx.read(["gcloud", "projects", "get-iam-policy", shared, "--format=json"])
    iam = None
    if p.ok:
        try:
            iam = json.loads(p.out)
        except ValueError:
            iam = None
    if not isinstance(iam, dict):
        return ctx.failed(notes + [POLICY_FAILED], _outputs(state, database, None, [], False),
                          resources=resources)
    clients = _holders(iam, CLIENT)
    instance_users = _holders(iam, INSTANCE_USER)
    users = []
    for n, account in enumerate(accounts, 1):
        member = ("serviceAccount:%s" % account).lower()
        users.append({"account": n, "user": None, "client": member in clients,
                      "instanceUser": member in instance_users, "grants": None})

    # Step 3: the databases and the users, only while running.
    exists = None
    read = False
    if state == "running":
        dbs = ctx.read(["gcloud", "sql", "databases", "list", "--instance=%s" % instance,
                        "--project=%s" % shared, "--format=value(name)"])
        if not dbs.ok:
            return ctx.failed(notes + [LISTS_FAILED % instance],
                              _outputs(state, database, None, users, False),
                              resources=resources)
        exists = database in _lines_of(dbs.out)
        us = ctx.read(["gcloud", "sql", "users", "list", "--instance=%s" % instance,
                       "--project=%s" % shared, "--format=value(name)"])
        if not us.ok:
            return ctx.failed(notes + [LISTS_FAILED % instance],
                              _outputs(state, database, exists, users, False),
                              resources=resources)
        names = _lines_of(us.out)
        for item, account in zip(users, accounts):
            item["user"] = user_name(account) in names
        read = True

    # Step 4: the grants, only when the instance runs and the database exists.
    grants = None
    grant_lines = []
    if read and exists:
        grants, per_account, grant_lines = _read_grants(ctx, shared, instance, database,
                                                        accounts)
        if per_account is not None:
            for item, held in zip(users, per_account):
                item["grants"] = held

    lines = ["The shared instance %s is %s." % (instance, state)]
    if state == "unknown":
        if policy is None:
            lines.append("Its activation policy is absent.")
        else:
            lines.append("Its activation policy is %s, which is not a known value." % policy)
    lines.extend(notes)
    if read:
        lines.append("The database %s %s." % (database, "exists" if exists else "does not exist"))
    else:
        lines.append(NOT_READ % state)
    for n, (account, item) in enumerate(zip(accounts, users), 1):
        lines.append(_account_sentence(n, account, item))
    lines.extend(grant_lines)
    return ctx.result("unchanged", _outputs(state, database, exists, users, read, grants),
                      resources=resources, lines=lines)
