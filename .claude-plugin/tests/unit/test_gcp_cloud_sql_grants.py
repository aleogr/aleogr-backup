"""Unit tests of the three writers of stage 6.2b (gcp-cloud-sql_database-create's
closing, gcp-cloud-sql_access-grant's two grants, gcp-cloud-sql_access-remove part=users's
grants taken back): the order of each skill's commands; that no SQL write is built before
admin_state answered ready in that run, and none at all when it did not; that the roles
are not given when a grant is not; that a user holding something is never deleted; and
that no result block holds an account, a user or the shared project's id.

The contexts' reads and writes are the real ctx.read and ctx.write (each command passes
the real allowlists, the five SQL writes included); only execute() is replaced
(sql_fixtures.SqlContext). The scenarios database-create-close-*,
sql-access-grant-grants-* and sql-access-remove-revoke-* cover the rest, in the direct
mode."""

import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402
import sql_fixtures as F  # noqa: E402

PLUGIN = "aleogr-db-gcp-cloud-sql"
ROOT = plugin_root(PLUGIN)
create = load_skill(PLUGIN, "gcp-cloud-sql_database-create")
grant = load_skill(PLUGIN, "gcp-cloud-sql_access-grant")
remove = load_skill(PLUGIN, "gcp-cloud-sql_access-remove")

DB = "demo_dev"
WEB = "demo-web@aleogr-dev-demo-ab12.iam.gserviceaccount.com"
WEB_USER = "demo-web@aleogr-dev-demo-ab12.iam"
OLD_USER = "demo-old@aleogr-dev-demo-ab12.iam"
SECOND = F.second_line(DB)
LIST = ("gcloud sql databases list --instance=%s --project=%s --format=value(name)"
        % (F.I, F.S))
DB_CREATE = "gcloud sql databases create %s --instance=%s --project=%s --quiet" % (DB, F.I, F.S)
REVOKE_PUBLIC = " ".join(common.sql_write_command(F.S, F.I, "postgres",
                                                  common.sql_close_text(DB)))
GRANT_DB = " ".join(common.sql_write_command(F.S, F.I, "postgres",
                                             common.sql_grant_database_text(DB, WEB_USER)))
GRANT_SCHEMA = " ".join(common.sql_write_command(F.S, F.I, DB,
                                                 common.sql_grant_schema_text(WEB_USER)))
REVOKE_DB = " ".join(common.sql_write_command(F.S, F.I, "postgres",
                                              common.sql_revoke_database_text(DB, OLD_USER)))
REVOKE_SCHEMA = " ".join(common.sql_write_command(F.S, F.I, DB,
                                                  common.sql_revoke_schema_text(OLD_USER)))
USERS_VALUE = ("gcloud sql users list --instance=%s --project=%s --format=value(name)"
               % (F.I, F.S))
BINDING = "gcloud projects add-iam-policy-binding"
DELETE = "gcloud sql users delete"
SQL_WRITE = "gcloud sql instances execute-sql"
OPEN = [("PUBLIC", F.CT), (F.SU, F.ALL)]
CLOSED = [(F.SU, F.ALL)]
GIVEN = [(F.SU, F.ALL), (WEB_USER, F.CT)]
SCHEMA_GIVEN = F.SCHEMA_MADE + [(WEB_USER, ("CREATE",))]


def sql_writes(ctx):
    return [w for w in ctx.writes if w.startswith(SQL_WRITE)]


class Checks(unittest.TestCase):
    def gate_before_writes(self, ctx):
        """Every SQL write comes after the gate's first read in this run."""
        writes = [n for n, line in enumerate(ctx.log) if line.startswith(SQL_WRITE)
                  and line in ctx.writes]
        if writes:
            self.assertIn(F.ACCOUNT, ctx.log)
            self.assertLess(ctx.log.index(F.ACCOUNT), writes[0])
            self.assertEqual(ctx.log.count(F.ACCOUNT), 1)

    def clean_block(self, r):
        """The outputs and the pending items (the resources name the instance by its
        project, as before this stage) hold no address, user or shared project's id."""
        text = repr((r.block["outputs"], r.block["pending"]))
        self.assertNotIn("@", common.render_block(r.block))
        for word in ("@", F.S, "gserviceaccount", "sql-admin", "ERROR"):
            self.assertNotIn(word, text)


# --- gcp-cloud-sql_database-create ---

CREATE_ARGS = {"sharedProjectId": F.S, "instance": F.I, "project": "demo",
               "environment": "dev", "mode": "apply"}


def run_create(first, mode="apply", admin=None, listed=True, made=False, sql_write=F.WRITE_DONE):
    answers = dict(F.admin_ready() if admin is None else admin)
    answers[LIST] = (F.after(DB_CREATE, F.ok("postgres\n%s\n" % DB), F.ok("postgres\n"))
                     if made else F.ok("postgres\n%s\n" % DB if listed else "postgres\n"))
    answers[F.FIRST] = first
    args = dict(CREATE_ARGS, mode=mode)
    ctx = F.SqlContext(PLUGIN, ROOT, create.SKILL, create, args, answers, sql_write=sql_write)
    return create.run(dict(args), ctx), ctx


def closes(then=CLOSED, before=OPEN):
    return F.after(REVOKE_PUBLIC, F.first(DB, then), F.first(DB, before))


class TestCreateCloses(Checks):
    def test_new_database_is_made_then_closed(self):
        r, ctx = run_create(closes(), made=True)
        self.assertEqual(r.status, "created")
        self.assertEqual(r.block["outputs"], {"instanceState": "running", "database": DB,
                                              "exists": True, "open": False, "why": None})
        self.assertEqual(ctx.writes, [DB_CREATE, REVOKE_PUBLIC])
        order = [ctx.log.index(x) for x in (DB_CREATE, F.FIRST, F.ACCOUNT, REVOKE_PUBLIC)]
        self.assertEqual(order, sorted(order))
        self.assertEqual(ctx.log[-1], F.FIRST)
        self.assertIn(create.CLOSED_BY_RUN % DB, r.lines)
        self.gate_before_writes(ctx)
        self.clean_block(r)

    def test_found_open_is_closed(self):
        r, ctx = run_create(closes())
        self.assertEqual((r.status, sql_writes(ctx)), ("updated", [REVOKE_PUBLIC]))
        self.gate_before_writes(ctx)

    def test_found_closed_judges_no_administrator(self):
        r, ctx = run_create(F.first(DB, CLOSED))
        self.assertEqual((r.status, ctx.writes), ("unchanged", []))
        self.assertNotIn(F.ACCOUNT, ctx.log)
        self.assertEqual(r.block["outputs"]["open"], False)
        self.assertIn(create.CLOSED % DB, r.lines)

    def test_plan_says_and_writes_nothing(self):
        r, ctx = run_create(F.first(DB, OPEN), mode="plan")
        self.assertEqual((r.status, ctx.writes), ("would-update", []))
        self.assertNotIn(F.ACCOUNT, ctx.log)
        self.assertIn(create.OPEN_WOULD % DB, r.lines)
        r, ctx = run_create(F.first(DB, OPEN), mode="plan", listed=False)
        self.assertEqual((r.status, ctx.writes), ("would-create", []))
        self.assertNotIn(F.FIRST, ctx.log)
        self.assertIn("closed to the other projects", r.lines[-1])

    def test_gate_not_ready_writes_no_sql(self):
        for admin in (F.admin_with_a_key(), dict(F.admin_ready(), **{F.KEYS: F.ok("x")})):
            r, ctx = run_create(closes(), admin=admin)
            self.assertEqual((r.status, sql_writes(ctx)), ("pending", []))
            self.assertEqual(r.block["pending"][0]["item"], "grants")
            self.assertIn(create.GATE_LINE % DB, r.lines)
            self.assertEqual(r.block["outputs"]["why"], "administrator")

    def test_the_answer_is_not_the_exit_code(self):
        r, ctx = run_create(F.first(DB, OPEN), sql_write=F.WRITE_WARNING)
        self.assertEqual((r.status, r.block["outputs"]["open"]), ("pending", True))
        self.assertEqual(r.block["outputs"]["why"], "statement")
        self.assertIn(create.STILL_OPEN % DB, r.lines)

    def test_read_refused(self):
        refused = common.Completed(1, "", "ERROR: Failed to impersonate [x@example.net].")
        r, ctx = run_create(refused, mode="plan")
        self.assertEqual((r.status, r.block["outputs"]["open"], r.block["outputs"]["why"]),
                         ("unchanged", None, "administrator"))
        r, ctx = run_create(refused)
        self.assertEqual((r.status, ctx.writes), ("pending", []))
        self.assertNotIn("example.net", "\n".join(r.lines))


# --- gcp-cloud-sql_access-grant ---

GRANT_ARGS = {"sharedProjectId": F.S, "instance": F.I, "account": WEB, "project": "demo",
              "environment": "dev", "mode": "apply"}
ROLES = [{"role": "roles/cloudsql.client", "members": ["serviceAccount:" + WEB]},
         {"role": "roles/cloudsql.instanceUser", "members": ["serviceAccount:" + WEB]}]


def run_grant(first, second, mode="apply", admin=None, sql_write=F.WRITE_DONE, **over):
    answers = dict(F.admin_ready() if admin is None else admin)
    answers[F.POLICY] = F.after(BINDING, F.project_policy(*ROLES), F.project_policy())
    answers[USERS_VALUE] = F.ok("postgres\n%s\n" % WEB_USER)
    answers[F.FIRST] = first
    answers[SECOND] = second
    args = dict(GRANT_ARGS, mode=mode, **over)
    ctx = F.SqlContext(PLUGIN, ROOT, grant.SKILL, grant, args, answers, sql_write=sql_write)
    common.reset_wait_budget()
    return grant.run(dict(args), ctx), ctx


def granted(prefix, then, before):
    return F.after(prefix, then, before)


class TestGrantGives(Checks):
    def test_none_held_two_grants_then_the_roles(self):
        r, ctx = run_grant(granted(GRANT_DB, F.first(DB, GIVEN), F.first(DB, CLOSED)),
                           granted(GRANT_SCHEMA, F.second(SCHEMA_GIVEN),
                                   F.second(F.SCHEMA_MADE)))
        self.assertEqual(r.status, "updated")
        self.assertEqual(sql_writes(ctx), [GRANT_DB, GRANT_SCHEMA])
        bindings = [n for n, l in enumerate(ctx.log) if l.startswith(BINDING)]
        self.assertEqual(len(bindings), 2)
        self.assertLess(ctx.log.index(GRANT_SCHEMA), bindings[0])
        # the two reads again, after the writes and before the roles
        self.assertLess(ctx.log.index(GRANT_SCHEMA),
                        max(n for n, l in enumerate(ctx.log) if l == SECOND))
        self.assertEqual(r.block["outputs"]["grants"], {"read": True, "why": None,
                                                        "connect": True, "temporary": True,
                                                        "create": True})
        self.gate_before_writes(ctx)
        self.clean_block(r)

    def test_all_held_no_gate_no_grant(self):
        r, ctx = run_grant(F.first(DB, GIVEN), F.second(SCHEMA_GIVEN))
        self.assertEqual(sql_writes(ctx), [])
        self.assertNotIn(F.ACCOUNT, ctx.log)
        self.assertEqual(r.status, "updated")  # the roles
        self.assertEqual(len([w for w in ctx.writes if w.startswith(BINDING)]), 2)

    def test_only_what_is_missing(self):
        r, ctx = run_grant(F.first(DB, GIVEN),
                           granted(GRANT_SCHEMA, F.second(SCHEMA_GIVEN),
                                   F.second(F.SCHEMA_MADE)))
        self.assertEqual(sql_writes(ctx), [GRANT_SCHEMA])
        r, ctx = run_grant(granted(GRANT_DB, F.first(DB, GIVEN), F.first(DB, CLOSED)),
                           F.second(SCHEMA_GIVEN))
        self.assertEqual(sql_writes(ctx), [GRANT_DB])

    def test_a_grant_not_given_holds_the_roles_back(self):
        r, ctx = run_grant(F.first(DB, CLOSED), F.second(F.SCHEMA_MADE),
                           sql_write=F.WRITE_WARNING)
        self.assertEqual(r.status, "pending")
        self.assertEqual([w for w in ctx.writes if w.startswith(BINDING)], [])
        self.assertIn(grant.NOT_GIVEN % DB, r.lines)
        self.assertEqual(r.block["pending"][0]["item"], "grants")

    def test_gate_not_ready(self):
        r, ctx = run_grant(F.first(DB, CLOSED), F.second(F.SCHEMA_MADE),
                           admin=F.admin_with_a_key())
        self.assertEqual((r.status, ctx.writes), ("pending", []))
        self.assertIn(grant.GATE_LINE % DB, r.lines)

    def test_database_absent(self):
        r, ctx = run_grant(F.first(DB, None), F.second(F.SCHEMA_MADE))
        self.assertEqual((r.status, ctx.writes), ("pending", []))
        self.assertNotIn(SECOND, ctx.log)
        self.assertEqual(r.block["outputs"]["grants"]["why"], "database")

    def test_a_user_that_may_pass_on_is_blocked(self):
        for first, second in ((F.first(DB, GIVEN, grantable="true"), F.second(SCHEMA_GIVEN)),
                              (F.first(DB, [(F.SU, F.ALL), (WEB_USER, F.ALL)]),
                               F.second(SCHEMA_GIVEN))):
            r, ctx = run_grant(first, second)
            self.assertEqual((r.status, ctx.writes), ("blocked", []))
            r, ctx = run_grant(first, second, mode="plan")
            self.assertEqual((r.status, ctx.writes), ("blocked", []))

    def test_an_account_of_another_project_runs_nothing(self):
        for account, project, environment in (
                ("other-web@aleogr-dev-other-cd34.iam.gserviceaccount.com", "demo", "dev"),
                (WEB, "demo", "hom"), (WEB, "demo-x", "dev"),
                ("pilot-x-web@aleogr-dev-pilot-x-ab12.iam.gserviceaccount.com", "pilot", "dev"),
                ("demo-web@aleogr-shared-ab12.iam.gserviceaccount.com", "demo", "dev")):
            r, ctx = run_grant(F.first(DB, GIVEN), F.second(SCHEMA_GIVEN), account=account,
                               project=project, environment=environment)
            self.assertEqual((r.status, ctx.log), ("failed", []), account)
        r, ctx = run_grant(F.first(DB, GIVEN), F.second(SCHEMA_GIVEN), project=None,
                           environment=None)
        self.assertEqual(r.lines, ["project is missing.", "environment is missing."])

    def test_plan_says_what_is_missing(self):
        r, ctx = run_grant(F.first(DB, CLOSED), F.second(F.SCHEMA_MADE), mode="plan")
        self.assertEqual((r.status, ctx.writes), ("would-update", []))
        self.assertIn(grant.DB_WOULD % DB, r.lines)
        self.assertIn(grant.SCHEMA_WOULD % DB, r.lines)
        self.assertNotIn(F.ACCOUNT, ctx.log)


# --- gcp-cloud-sql_access-remove part=users ---

REMOVE_ARGS = {"sharedProjectId": F.S, "instance": F.I, "project": "demo",
               "projectId": "aleogr-dev-demo-ab12", "environment": "dev",
               "components": "old", "part": "users", "mode": "apply"}
OLD_ENTRY = {"name": OLD_USER, "type": "CLOUD_IAM_SERVICE_ACCOUNT"}
HELD = [(F.SU, F.ALL), (OLD_USER, F.CT)]
SCHEMA_HELD = F.SCHEMA_MADE + [(OLD_USER, ("CREATE",))]


def run_remove(first, second, mode="apply", admin=None, delete_ok=True):
    answers = dict(F.admin_ready(users=[OLD_ENTRY]) if admin is None else admin)
    gone = F.ok([{"name": common.sql_admin_user(F.S), "type": "CLOUD_IAM_SERVICE_ACCOUNT"}])
    present = F.ok([{"name": common.sql_admin_user(F.S), "type": "CLOUD_IAM_SERVICE_ACCOUNT"},
                    OLD_ENTRY])
    answers[F.USERS_JSON] = F.after(DELETE, gone if delete_ok else present, present)
    answers[F.FIRST] = first
    answers[SECOND] = second
    args = dict(REMOVE_ARGS, mode=mode)
    refused = common.Completed(1, "", "ERROR: role cannot be dropped")
    ctx = F.SqlContext(PLUGIN, ROOT, remove.SKILL, remove, args, answers,
                       writes={DELETE: F.ok("") if delete_ok else refused})
    return remove.run(dict(args), ctx), ctx


def revoked(first_then, second_then):
    return (F.after(REVOKE_DB, F.first(DB, first_then), F.first(DB, HELD)),
            F.after(REVOKE_SCHEMA, F.second(second_then), F.second(SCHEMA_HELD)))


class TestRemoveTakesBack(Checks):
    def test_both_held_two_revokes_the_reads_the_delete(self):
        r, ctx = run_remove(*revoked(CLOSED, F.SCHEMA_MADE))
        self.assertEqual(r.status, "removed")
        self.assertEqual(sql_writes(ctx), [REVOKE_DB, REVOKE_SCHEMA])
        delete = [n for n, l in enumerate(ctx.log) if l.startswith(DELETE)][0]
        reads = [n for n, l in enumerate(ctx.log) if l in (F.FIRST, SECOND)]
        self.assertLess(ctx.log.index(REVOKE_SCHEMA), reads[-1])
        self.assertLess(reads[-1], delete)
        self.assertIn(remove.GRANTS_TAKEN % ("old", DB), r.lines)
        self.gate_before_writes(ctx)
        self.clean_block(r)

    def test_database_only(self):
        r, ctx = run_remove(F.after(REVOKE_DB, F.first(DB, CLOSED), F.first(DB, HELD)),
                            F.second(F.SCHEMA_MADE))
        self.assertEqual((r.status, sql_writes(ctx)), ("removed", [REVOKE_DB]))

    def test_none_held_deletes_with_no_gate(self):
        r, ctx = run_remove(F.first(DB, CLOSED), F.second(F.SCHEMA_MADE))
        self.assertEqual((r.status, sql_writes(ctx)), ("removed", []))
        self.assertNotIn(F.ACCOUNT, ctx.log)

    def test_database_absent(self):
        r, ctx = run_remove(F.first(DB, None), F.second(SCHEMA_HELD))
        self.assertEqual((r.status, sql_writes(ctx)), ("removed", []))
        self.assertNotIn(SECOND, ctx.log)

    def test_a_user_holding_something_is_never_deleted(self):
        cases = [
            (revoked(HELD, F.SCHEMA_MADE), None),  # still held
            (revoked(CLOSED, SCHEMA_HELD), None),
            ((F.first(DB, HELD), F.second(SCHEMA_HELD)), F.admin_with_a_key()),  # the gate
            ((common.Completed(1, "", "ERROR: x"), F.second(SCHEMA_HELD)), None),  # not read
        ]
        for (first, second), admin in cases:
            r, ctx = run_remove(first, second, admin=admin)
            self.assertEqual(r.status, "blocked")
            self.assertEqual([l for l in ctx.log if l.startswith(DELETE)], [])
            self.assertEqual(r.block["outputs"]["kept"], ["old"])
            self.assertIn(remove.GRANTS_KEPT % ("old", DB), r.lines)
        r, ctx = run_remove(F.first(DB, HELD), F.second(SCHEMA_HELD),
                            admin=F.admin_with_a_key())
        self.assertEqual(sql_writes(ctx), [])
        self.assertIn(remove.GATE_LINE % DB, r.lines)

    def test_owns_a_table_stays_kept(self):
        r, ctx = run_remove(*revoked(CLOSED, F.SCHEMA_MADE), delete_ok=False)
        self.assertEqual((r.status, r.block["outputs"]["kept"]), ("blocked", ["old"]))

    def test_plan(self):
        r, ctx = run_remove(F.first(DB, HELD), F.second(SCHEMA_HELD), mode="plan")
        self.assertEqual((r.status, ctx.writes), ("would-remove", []))
        self.assertIn(remove.GRANTS_WOULD % ("old", DB), r.lines)
        self.assertNotIn(F.ACCOUNT, ctx.log)


if __name__ == "__main__":
    unittest.main()
