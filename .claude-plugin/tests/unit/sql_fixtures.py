"""Fixtures of the unit tests of the db plugin's SQL (not a test module: discovery looks
for test*.py): the answers of the two reads, of a write, and of every read of
gcp-cloud-sql_admin-setup's admin_state for an administrator that is ready, with the
fictitious values of the scenarios."""

import json
import os
import sys

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common  # noqa: E402

S = "aleogr-shared-ab12"
I = "aleogr-shared"
WHO = "owner@example.com"
ADMIN = common.sql_admin_account(S)
SU = "cloudsqlsuperuser"
PDO = "pg_database_owner"
ALL = ("CONNECT", "CREATE", "TEMPORARY")
CT = ("CONNECT", "TEMPORARY")
CU = ("CREATE", "USAGE")

FIRST = " ".join(common.sql_read_command(S, I, common.SQL_SYSTEM_DATABASE,
                                         common.SQL_READ_DATABASES))


def second_line(database):
    return " ".join(common.sql_read_command(S, I, database, common.SQL_READ_SCHEMA))


def ok(obj):
    return common.Completed(0, obj if isinstance(obj, str) else json.dumps(obj), "")


def answer(rows, columns):
    """A read's answer as the Data API gives it (proof 7 of stage 6.2)."""
    entry = {"columns": [{"name": c, "type": "text"} for c in columns]}
    if rows:
        entry["rows"] = [{"values": [{"value": row[c]} for c in columns]} for row in rows]
    return ok({"messages": [{"message": "Execution complete. 1 result set(s) returned.",
                             "severity": "INFO"}], "results": [entry]})


def db_rows(database, grants, owner=SU, grantable="false"):
    """The first read's rows of one database: grants is [(grantee, privileges)]."""
    return [{"database": database, "owner": owner, "grantee": g, "privilege": p,
             "grantable": grantable, "admin": "true"}
            for g, privileges in grants for p in privileges]


def first(database, grants, grantable="false"):
    """The first read: `database` with `grants` (none: the database absent), beside the
    database postgres, as Cloud SQL makes it."""
    rows = db_rows("postgres", [("PUBLIC", CT), (SU, ALL)])
    if grants is not None:
        rows += db_rows(database, grants, grantable=grantable)
    return answer(rows, ("database", "owner", "grantee", "privilege", "grantable", "admin"))


def second(grants, grantable="false"):
    rows = [{"schema": "public", "owner": PDO, "grantee": g, "privilege": p,
             "grantable": grantable} for g, privileges in grants for p in privileges]
    return answer(rows, ("schema", "owner", "grantee", "privilege", "grantable"))


SCHEMA_MADE = [("PUBLIC", ("USAGE",)), (SU, CU), (PDO, CU)]
WRITE_DONE = ok({"messages": [{"message": "Execution complete.", "severity": "INFO"}],
                 "results": [{}]})
WRITE_WARNING = ok({"messages": [{"message": "no privileges were granted",
                                  "severity": "WARNING"}], "results": [{}]})

# Every read of admin_state, for an administrator that is ready (the instance running,
# its Data API on).
INSTANCE = "gcloud sql instances describe %s --project=%s --format=json" % (I, S)
OPS = ("gcloud sql operations list --instance=%s --project=%s --filter=status!=DONE --limit=10 "
       "--format=value(operationType,status)" % (I, S))
ACCOUNT = "gcloud config get-value account"
ADMIN_DESCRIBE = "gcloud iam service-accounts describe %s --project=%s --format=json" % (ADMIN, S)
KEYS = ("gcloud iam service-accounts keys list --iam-account=%s --managed-by=user --project=%s "
        "--format=json" % (ADMIN, S))
POLICY = "gcloud projects get-iam-policy %s --format=json" % S
OWN = "gcloud iam service-accounts get-iam-policy %s --project=%s --format=json" % (ADMIN, S)
USERS_JSON = "gcloud sql users list --instance=%s --project=%s --format=json" % (I, S)
LOGIN = {"role": "roles/cloudsql.instanceUser", "members": ["serviceAccount:" + ADMIN]}


def instance(running=True):
    return ok({"name": I, "state": "RUNNABLE" if running else "STOPPED",
               "settings": {"activationPolicy": "ALWAYS" if running else "NEVER",
                            "dataApiAccess": "ALLOW_DATA_API"}})


def project_policy(*bindings):
    return ok({"bindings": [{"role": "roles/owner", "members": ["user:" + WHO]}, LOGIN]
               + list(bindings)})


def admin_ready(users=()):
    """admin_state's reads (but the first SQL read, the caller's), for `ready`."""
    return {
        ACCOUNT: ok(WHO + "\n"),
        INSTANCE: instance(),
        OPS: ok(""),
        ADMIN_DESCRIBE: ok({"email": ADMIN}),
        KEYS: ok([]),
        POLICY: project_policy(),
        OWN: ok({"bindings": [{"role": "roles/iam.serviceAccountTokenCreator",
                               "members": ["user:" + WHO]}]}),
        USERS_JSON: ok([{"name": common.sql_admin_user(S),
                         "type": "CLOUD_IAM_SERVICE_ACCOUNT"}] + list(users)),
    }


def admin_with_a_key():
    """admin_state's reads for an administrator that needs attention (it has a key)."""
    answers = admin_ready()
    answers[KEYS] = ok([{"name": "keys/k"}])
    return answers


class SqlContext(common.Context):
    """A context whose reads and writes are the real ctx.read and ctx.write (each command
    passes the real allowlists); only execute() is replaced. `answers` maps a command's
    whole line to a Completed, a list (answered in order, its last item the later
    calls), or a function of the lines run before it; a SQL write is answered by
    `sql_write` (a Completed or such a function), any other write by OK."""

    def __init__(self, plugin, root, skill_name, module, args, answers, sql_write=WRITE_DONE,
                 writes=None):
        common.Context.__init__(self, plugin, root, skill_name, module,
                                args.get("mode") or module.DEFAULT_MODE, args)
        self.answers = dict((k, list(v) if isinstance(v, list) else v)
                            for k, v in answers.items())
        self.sql_write = sql_write
        self.other_writes = writes or {}
        self.log = []
        self.writes = []

    def execute(self, argv, timeout=None, bearer=None):
        line = " ".join(str(a) for a in argv)
        before = list(self.log)
        self.log.append(line)
        if common.read_refusal(common._plain(argv), self.plugin) is not None:
            self.writes.append(line)
            if argv[1:4] == ["sql", "instances", "execute-sql"]:
                w = self.sql_write
                return w(before) if callable(w) else w
            for prefix, a in self.other_writes.items():
                if line.startswith(prefix):
                    return a(before) if callable(a) else a
            return ok("")
        if argv[0] == "sleep":
            return ok("")
        a = self.answers.get(line)
        if a is None:
            return common.Completed(1, "", "ERROR: no answer")
        if isinstance(a, list):
            return a.pop(0) if len(a) > 1 else a[0]
        return a(before) if callable(a) else a


def after(prefix, then, before):
    """An answer that is `then` once a command starting with `prefix` ran, else
    `before`."""
    def pick(log):
        return then if any(line.startswith(prefix) for line in log) else before
    return pick
