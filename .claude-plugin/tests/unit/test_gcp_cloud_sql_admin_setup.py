"""Unit tests of gcp-cloud-sql_admin-setup (stage 6.2a): its golden writes and their order,
the member's form, the judgement of each policy shape, each state of the platform's
database administrator, that a stopped instance gives no patch and no user, that no SQL
is run as an administrator that needs attention, the retries, and that no answer ever
holds what a command printed (a fictitious address is planted in every failed answer).
The scenarios admin-setup-* cover the rest, in the direct mode.

The skill's run() is given a context whose reads and writes are the real ctx.read and
ctx.write (each command passes the real allowlists); only execute() is replaced. No
provider command runs.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402

PLUGIN = "aleogr-db-gcp-cloud-sql"
SKILL = "gcp-cloud-sql_admin-setup"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, SKILL)

S = "aleogr-shared-ab12"
I = "aleogr-shared"
WHO = "owner@example.com"
PLANTED = "planted.person@example.net"  # in every failed answer, and never in a result
A = "aleogr-shared-sql-admin@%s.iam.gserviceaccount.com" % S
U = "aleogr-shared-sql-admin@%s.iam" % S
ARGS = {"sharedProjectId": S, "instance": I, "mode": "apply"}

ACCOUNT = "gcloud config get-value account"
INSTANCE = "gcloud sql instances describe %s --project=%s --format=json" % (I, S)
OPS = ("gcloud sql operations list --instance=%s --project=%s --filter=status!=DONE --limit=10 "
       "--format=value(operationType,status)" % (I, S))
ADMIN = "gcloud iam service-accounts describe %s --project=%s --format=json" % (A, S)
KEYS = ("gcloud iam service-accounts keys list --iam-account=%s --managed-by=user --project=%s "
        "--format=json" % (A, S))
POLICY = "gcloud projects get-iam-policy %s --format=json" % S
OWN = "gcloud iam service-accounts get-iam-policy %s --project=%s --format=json" % (A, S)
USERS = "gcloud sql users list --instance=%s --project=%s --format=json" % (I, S)
SQL = ("gcloud sql instances execute-sql %s --project=%s --database=postgres "
       "--impersonate-service-account=%s --format=json --sql=%s"
       % (I, S, A, common.SQL_READ_DATABASES))
# The five writes, as the plan of stage 6.2a gives them (the member shown hidden).
W_ACCOUNT = ("gcloud iam service-accounts create aleogr-shared-sql-admin --project=%s "
             "--display-name=aleogr shared SQL admin --quiet" % S)
W_ROLE = ("gcloud projects add-iam-policy-binding %s --member=serviceAccount:%s "
          "--role=roles/cloudsql.instanceUser --condition=None --quiet" % (S, A))
W_IMPERSONATION = ("gcloud iam service-accounts add-iam-policy-binding %s --project=%s "
                   "--member=<the account that runs this> "
                   "--role=roles/iam.serviceAccountTokenCreator --quiet" % (A, S))
W_DATA_API = ("gcloud sql instances patch %s --project=%s --data-api-access=ALLOW_DATA_API "
              "--quiet" % (I, S))
W_USER = ("gcloud sql users create %s --instance=%s --project=%s "
          "--type=cloud_iam_service_account --database-roles=cloudsqlsuperuser --quiet"
          % (U, I, S))
SLEEP = "sleep 30"
READS_OF_AN_ACCOUNT = [INSTANCE, ADMIN, KEYS, POLICY, OWN]


def ok(obj):
    return common.Completed(0, obj if isinstance(obj, str) else json.dumps(obj), "")


def err(text):
    """A failed answer as gcloud prints it: it names who ran the command."""
    return common.Completed(1, "", "ERROR: %s This command is authenticated as %s." % (
        text, PLANTED))


ABSENT = err("(gcloud.iam.service-accounts.describe) NOT_FOUND: Unknown service account.")
DENIED = err("(gcloud.x) PERMISSION_DENIED: secret-text.")
NOT_VISIBLE = err("(gcloud.projects.add-iam-policy-binding) INVALID_ARGUMENT: Service account "
                  "%s does not exist." % A)
REFUSED = err("(gcloud.sql.instances.execute-sql) PERMISSION_DENIED: Failed to impersonate "
              "[%s]." % A)


def instance(running=False, api="ALLOW_DATA_API", **over):
    settings = {"activationPolicy": "ALWAYS" if running else "NEVER"}
    if api is not None:
        settings["dataApiAccess"] = api
    return dict({"name": I, "state": "RUNNABLE" if running else "STOPPED",
                 "settings": settings}, **over)


THE_ACCOUNT = {"email": A, "displayName": "aleogr shared SQL admin", "projectId": S}
LOGIN = {"role": "roles/cloudsql.instanceUser", "members": ["serviceAccount:" + A]}
ACT = {"role": "roles/iam.serviceAccountTokenCreator", "members": ["user:" + WHO]}
OTHERS = [{"role": "roles/owner", "members": ["user:" + WHO]},
          {"role": "roles/cloudsql.instanceUser",
           "members": ["serviceAccount:demo-web@aleogr-dev-demo-x7k2.iam.gserviceaccount.com"]}]
THE_USER = {"name": U, "type": "CLOUD_IAM_SERVICE_ACCOUNT"}
BUILT_IN = {"name": "postgres", "type": "BUILT_IN"}


def project_policy(*bindings):
    return {"bindings": OTHERS + list(bindings), "etag": "BwX=", "version": 1}


def own_policy(*bindings):
    return dict({"etag": "BwY="}, **({"bindings": list(bindings)} if bindings else {}))


def rows(admin="true", n=2):
    return {"messages": [{"message": "Execution complete. 1 result set(s) returned.",
                          "severity": "INFO"}],
            "results": [{"columns": [{"name": c, "type": "name"} for c in (
                "database", "owner", "grantee", "privilege", "admin")],
                "rows": [{"values": [{"value": v} for v in (
                    "postgres", "cloudsqlsuperuser", "PUBLIC", "CONNECT", admin)]}] * n}]}


class FakeContext(common.Context):
    def __init__(self, args, answers, read_only=False):
        common.Context.__init__(self, PLUGIN, ROOT, SKILL, skill,
                                args.get("mode") or skill.DEFAULT_MODE, args,
                                read_only=read_only)
        self.answers = dict((k, list(v)) for k, v in answers.items())
        self.ran = []
        self.writes = []
        self.given = []  # the arguments as they run, a hidden one as its value

    def execute(self, argv, timeout=None, bearer=None):
        line = " ".join(str(a) for a in argv)
        self.ran.append(line)
        self.given.append([a.value if isinstance(a, common.Hidden) else a for a in argv])
        if common.read_refusal(common._plain(argv), PLUGIN) is not None:
            self.writes.append(line)
        if line == SLEEP:
            return ok("")
        answers = self.answers.get(line)
        if not answers:
            return err("no answer for this command.")
        return answers.pop(0) if len(answers) > 1 else answers[0]


def ready(running=False, api="ALLOW_DATA_API"):
    """Every piece there; running, the user listed and a member."""
    a = {ACCOUNT: [ok(WHO + "\n")], INSTANCE: [ok(instance(running, api))], OPS: [ok("")],
         ADMIN: [ok(THE_ACCOUNT)], KEYS: [ok([])], POLICY: [ok(project_policy(LOGIN))],
         OWN: [ok(own_policy(ACT))], USERS: [ok([BUILT_IN, THE_USER])], SQL: [ok(rows())]}
    return a


def missing(running=False, api="ALLOW_DATA_API"):
    """No account; after the writes, every piece there."""
    a = ready(running, api)
    a.update({ADMIN: [ABSENT, ok(THE_ACCOUNT)], W_ACCOUNT: [ok("")], W_ROLE: [ok("")],
              W_IMPERSONATION: [ok("")], W_DATA_API: [ok("")], W_USER: [ok("")]})
    if running and api != "ALLOW_DATA_API":
        a[INSTANCE] = [ok(instance(True, api)), ok(instance(True))]
    return a


def run(answers, **over):
    common.reset_wait_budget()
    args = {k: v for k, v in dict(ARGS, **over).items() if v is not None}
    ctx = FakeContext(args, answers)
    return skill.run(dict(args), ctx), ctx


def out(r):
    return r.block["outputs"]


def outputs(state, missing=(), attention=(), instance_state="stopped", api="on", why=None):
    return {"state": state, "missing": list(missing), "attention": list(attention),
            "instanceState": instance_state, "dataApi": api, "why": why}


def text_of(r):
    return common.render_answer(r) + json.dumps(r.block)


class TestTheGoldenWrites(unittest.TestCase):
    def test_the_five_writes_argument_for_argument_in_order_and_read_back(self):
        r, ctx = run(missing(running=True, api=None))
        self.assertEqual(ctx.writes, [W_ACCOUNT, W_ROLE, W_IMPERSONATION, W_DATA_API, W_USER])
        again = [INSTANCE, OPS, ADMIN, KEYS, POLICY, OWN, USERS, SQL]
        self.assertEqual(ctx.ran, [ACCOUNT, INSTANCE, OPS, ADMIN] + ctx.writes + again)
        self.assertEqual((r.status, out(r)), ("updated", outputs("ready",
                                                                 instance_state="running")))
        self.assertEqual(r.lines, [skill.MADE[p] for p in skill.PIECES] + [skill.READY_LINE])
        self.assertEqual(r.block["cost"], {
            "fixed": False, "notes": "the administrator has no cost of its own"})

    def test_the_commands_as_the_plan_gives_them(self):
        self.assertEqual(skill.account_write(S), [
            "gcloud", "iam", "service-accounts", "create", "aleogr-shared-sql-admin",
            "--project=" + S, "--display-name=aleogr shared SQL admin", "--quiet"])
        self.assertEqual(skill.role_write(S), W_ROLE.split(" "))
        self.assertEqual(skill.data_api_write(S, I), W_DATA_API.split(" "))
        self.assertEqual(skill.user_write(S, I), W_USER.split(" "))
        self.assertEqual(skill.keys_command(S), KEYS.split(" "))
        self.assertEqual(skill.sql_command(S, I), common.sql_read_command(
            S, I, "postgres", common.SQL_READ_DATABASES))

    def test_the_member_is_given_hidden_and_runs_as_the_active_account(self):
        argv = skill.impersonation_write(S, "user:" + WHO)
        hidden = [a for a in argv if isinstance(a, common.Hidden)]
        self.assertEqual([(h.value, h.shown) for h in hidden], [
            ("--member=user:" + WHO, "--member=<the account that runs this>")])
        self.assertNotIn(WHO, common.show_command(argv))
        r, ctx = run(missing())
        given = [g for g in ctx.given if "add-iam-policy-binding" in g and "iam" in g][0]
        self.assertEqual(given[6], "--member=user:" + WHO)
        self.assertFalse(any(WHO in line for line in ctx.ran))

    def test_they_are_this_skill_s_only_writes(self):
        writes = skill.writes_of(S, I, "user:" + WHO)
        self.assertEqual(list(skill.PIECES), ["account", "role", "impersonation", "data api",
                                              "user"])
        for piece in skill.PIECES:
            self.assertIsNone(common.write_refusal(SKILL, writes[piece], root=ROOT), piece)
        # No other skill may run them: gcp-cloud-sql_access-grant, which gives the same
        # role to a component's account, is refused the administrator's.
        allowed = set()
        for other in list(common.WRITE_SHAPES) + ["platform-apply"]:
            for piece in skill.PIECES:
                if other != SKILL and common.write_refusal(other, writes[piece],
                                                           root=ROOT) is None:
                    allowed.add((other, piece))
        self.assertEqual(allowed, set())
        with open(skill.__file__, encoding="utf-8") as f:
            code = f.read().split('"""', 2)[2]
        self.assertEqual(code.count("ctx.write("), 1)
        for word in ("ctx.run(", "subprocess", "os.environ", "print(", "c.err", "delete",
                     "remove-iam-policy-binding", "set-iam-policy", "activation-policy"):
            self.assertFalse(word in code, word)

    def test_the_plan_writes_nothing(self):
        for running in (False, True):
            with self.subTest(running=running):
                r, ctx = run(missing(running, api=None), mode=None)
                self.assertEqual(ctx.writes, [])
                self.assertEqual(ctx.ran, [ACCOUNT, INSTANCE] + ([OPS] if running else [])
                                 + [ADMIN])
                self.assertEqual((r.status, r.block["mode"]), ("would-update", "plan"))
                pieces = ["account", "role", "impersonation"] + (
                    ["data api", "user"] if running else [])
                self.assertEqual(out(r), outputs(
                    "missing", pieces, instance_state="running" if running else "stopped",
                    api="off"))
                self.assertEqual(r.lines, [skill.ABSENT_LINE] + (
                    [] if running else [skill.DATA_API_OFF]) + [skill.WOULD[p] for p in pieces])

    def test_read_only_refuses_the_writes(self):
        args = dict(ARGS)
        ctx = FakeContext(args, missing(), read_only=True)
        with self.assertRaises(common.WriteRefused):
            skill.run(dict(args), ctx)
        self.assertEqual(ctx.writes, [])

    def test_an_active_account_the_allowlist_does_not_know_stops_before_any_other_read(self):
        for account in ("someone", "a b@example.com", "x@example.com --quiet"):
            with self.subTest(account=account):
                a = missing()
                a[ACCOUNT] = [ok(account + "\n")]
                r, ctx = run(a)
                self.assertEqual((r.status, ctx.ran), ("failed", [ACCOUNT]))
                self.assertEqual(r.lines, [skill.UNUSABLE])


class TestTheMember(unittest.TestCase):
    def test_its_form(self):
        for account, member in (
                ("owner@example.com", "user:owner@example.com"),
                ("ci@aleogr-shared-ab12.iam.gserviceaccount.com",
                 "serviceAccount:ci@aleogr-shared-ab12.iam.gserviceaccount.com"),
                ("123-compute@developer.gserviceaccount.com",
                 "serviceAccount:123-compute@developer.gserviceaccount.com"),
                ("x@gserviceaccount.com", "serviceAccount:x@gserviceaccount.com"),
                ("x@notgserviceaccount.com", "user:x@notgserviceaccount.com"),
                ("gserviceaccount.com@example.com", "user:gserviceaccount.com@example.com")):
            self.assertEqual(skill.member_of(account), member)

    def test_a_service_account_that_runs_the_tooling(self):
        ci = "ci@aleogr-shared-ab12.iam.gserviceaccount.com"
        a = missing()
        a[ACCOUNT] = [ok(ci + "\n")]
        a[OWN] = [ok(own_policy(dict(ACT, members=["serviceAccount:" + ci])))]
        r, ctx = run(a)
        given = [g for g in ctx.given if "add-iam-policy-binding" in g and "iam" in g][0]
        self.assertEqual(given[6], "--member=serviceAccount:" + ci)
        self.assertEqual(r.status, "updated")

    def test_no_active_account_is_failed_before_any_other_read(self):
        for answer in (ok(""), ok("\n"), err("(gcloud.config.get-value) no account.")):
            with self.subTest(answer=answer):
                a = ready()
                a[ACCOUNT] = [answer]
                r, ctx = run(a)
                self.assertEqual((r.status, ctx.ran), ("failed", [ACCOUNT]))
                self.assertEqual(r.lines, [skill.NO_ACCOUNT])
                self.assertEqual(out(r), outputs(None, instance_state=None, api=None))


class TestTheProjectPolicy(unittest.TestCase):
    def judge(self, *bindings):
        return skill.judge_project_policy(project_policy(*bindings), S)

    def test_the_role_alone_or_beside_other_accounts(self):
        self.assertEqual(self.judge(LOGIN), (True, False))
        self.assertEqual(self.judge(dict(LOGIN, members=["user:x@example.com"] + LOGIN["members"])),
                         (True, False))
        self.assertEqual(self.judge(dict(LOGIN, members=[("serviceAccount:" + A).upper()])),
                         (True, False))

    def test_no_role(self):
        self.assertEqual(self.judge(), (False, False))
        self.assertEqual(skill.judge_project_policy({"etag": "x"}, S), (False, False))

    def test_another_role_is_another_role(self):
        for role in ("roles/cloudsql.admin", "roles/cloudsql.client", "roles/owner",
                     "roles/iam.serviceAccountTokenCreator"):
            other = {"role": role, "members": ["user:x@example.com", "serviceAccount:" + A]}
            self.assertEqual(self.judge(LOGIN, other), (True, True), role)
            self.assertEqual(self.judge(other), (False, True), role)

    def test_the_role_under_a_condition_is_another_role(self):
        cond = dict(LOGIN, condition={"title": "t", "expression": "true"})
        self.assertEqual(self.judge(cond), (False, True))
        self.assertEqual(self.judge(LOGIN, cond), (True, True))

    def test_another_account_s_roles_and_a_deleted_namesake_are_not_its(self):
        self.assertEqual(self.judge(LOGIN, {"role": "roles/cloudsql.admin", "members": [
            "serviceAccount:aleogr-shared-sql-switch@%s.iam.gserviceaccount.com" % S,
            "deleted:serviceAccount:%s?uid=123" % A]}), (True, False))

    def test_a_policy_that_cannot_be_judged_is_another_role(self):
        for policy in ([], {"bindings": "x"}, {"bindings": ["x"]},
                       {"bindings": [{"role": "roles/x", "members": "everyone"}]}):
            self.assertEqual(skill.judge_project_policy(policy, S)[1], True, policy)


class TestItsOwnPolicy(unittest.TestCase):
    M = "user:" + WHO

    def judge(self, *bindings):
        return skill.judge_own_policy(own_policy(*bindings), self.M)

    def test_the_one_binding(self):
        self.assertEqual(self.judge(ACT), (True, False))
        self.assertEqual(self.judge(dict(ACT, members=["user:" + WHO.upper()])), (True, False))

    def test_an_empty_policy_is_no_impersonation(self):
        self.assertEqual(self.judge(), (False, False))
        self.assertEqual(skill.judge_own_policy({"bindings": []}, self.M), (False, False))

    def test_anything_else_is_another_member(self):
        for bindings in (
                [dict(ACT, members=["user:someone@example.org"])],  # the one member, another
                [dict(ACT, members=["user:" + WHO, "user:someone@example.org"])],
                [dict(ACT, members=["serviceAccount:" + WHO])],
                [dict(ACT, members=[])],
                [dict(ACT, condition={"title": "t", "expression": "true"})],
                [dict(ACT, role="roles/iam.serviceAccountUser")],
                [ACT, dict(ACT, role="roles/iam.serviceAccountUser")],
                [ACT, ACT],
                [{"role": "roles/iam.serviceAccountAdmin", "members": ["user:" + WHO]}],
                ["x"]):
            self.assertEqual(self.judge(*bindings), (False, True), bindings)
        for policy in ([], {"bindings": "x"}):
            self.assertEqual(skill.judge_own_policy(policy, self.M), (False, True))


class TestTheStates(unittest.TestCase):
    def test_ready_stopped_changes_nothing_in_both_modes_and_reads_no_user(self):
        for mode in ("plan", "apply"):
            with self.subTest(mode=mode):
                r, ctx = run(ready(), mode=mode)
                self.assertEqual(ctx.writes, [])
                self.assertEqual(ctx.ran, [ACCOUNT] + READS_OF_AN_ACCOUNT)
                self.assertEqual((r.status, out(r)), (
                    "unchanged", outputs("ready, its database user not read")))
                self.assertEqual(r.lines, [skill.MADE_LINE, skill.NOT_READ_STATE % "stopped"])

    def test_ready_stopped_with_the_data_api_off_says_who_turns_it_on(self):
        for api in (None, "DISALLOW_DATA_API", "SOMETHING_NEW"):
            with self.subTest(api=api):
                r, ctx = run(ready(api=api))
                self.assertEqual(ctx.writes, [])
                self.assertEqual((r.status, out(r)), (
                    "unchanged", outputs("ready, its database user not read", api="off")))
                self.assertEqual(r.lines, [skill.MADE_LINE, skill.DATA_API_OFF])

    def test_ready_running(self):
        r, ctx = run(ready(True))
        self.assertEqual(ctx.ran, [ACCOUNT, INSTANCE, OPS, ADMIN, KEYS, POLICY, OWN, USERS, SQL])
        self.assertEqual((r.status, out(r)), ("unchanged", outputs("ready",
                                                                   instance_state="running")))
        self.assertEqual(r.lines, [skill.READY_LINE])

    def test_an_instance_that_is_not_running_is_never_read_inside_nor_changed(self):
        cases = (("starting", instance(True, None, state="PENDING_UPDATE"), None),
                 ("creating", instance(True, None, state="PENDING_CREATE"), None),
                 ("unknown", {"name": I, "state": "RUNNABLE", "settings": {}}, None),
                 ("starting", instance(True, None), ok("UPDATE\tRUNNING\n")))
        for state, data, ops in cases:
            with self.subTest(state=state):
                a = missing(True, None)
                a[INSTANCE] = [ok(data)]
                a[OPS] = [ops or ok("")]
                r, ctx = run(a)
                self.assertEqual(ctx.writes, [W_ACCOUNT, W_ROLE, W_IMPERSONATION])
                self.assertNotIn(USERS, ctx.ran)
                self.assertNotIn(SQL, ctx.ran)
                self.assertEqual((r.status, out(r)), ("updated", outputs(
                    "ready, its database user not read", instance_state=state, api="off")))

    def test_pending_operations_that_cannot_be_checked_are_said(self):
        a = ready(True)
        a[OPS] = [DENIED]
        r, ctx = run(a)
        self.assertEqual((r.status, out(r)["state"]), ("unchanged", "ready"))
        self.assertEqual(r.lines, [skill.OPS_NOT_CHECKED, skill.READY_LINE])

    def test_incomplete_names_its_pieces(self):
        cases = (
            (False, project_policy(), own_policy(ACT), ["role"]),
            (False, project_policy(LOGIN), own_policy(), ["impersonation"]),
            (False, project_policy(), own_policy(), ["role", "impersonation"]),
            (True, project_policy(), own_policy(), ["role", "impersonation", "data api",
                                                    "user"]))
        for running, policy, own, pieces in cases:
            with self.subTest(pieces=pieces):
                a = ready(running, None)
                a.update({POLICY: [ok(policy)], OWN: [ok(own)], USERS: [ok([BUILT_IN])]})
                r, ctx = run(a, mode="plan")
                self.assertEqual(ctx.writes, [])
                self.assertNotIn(SQL, ctx.ran)
                self.assertEqual((r.status, out(r)), ("would-update", outputs(
                    "incomplete", pieces, instance_state="running" if running else "stopped",
                    api="off")))
                self.assertEqual(r.lines[0], skill.INCOMPLETE_LINE % skill._and(
                    [skill.LACKS[p] for p in pieces]))
                self.assertEqual(r.lines[-len(pieces):], [skill.WOULD[p] for p in pieces])

    def test_incomplete_is_made_only_what_is_missing(self):
        a = ready(True)
        a.update({USERS: [ok([BUILT_IN]), ok([BUILT_IN, THE_USER])], W_USER: [ok("")]})
        r, ctx = run(a)
        self.assertEqual(ctx.writes, [W_USER])
        self.assertEqual((r.status, out(r)["state"]), ("updated", "ready"))
        a = ready(True, "DISALLOW_DATA_API")
        a.update({INSTANCE: [ok(instance(True, "DISALLOW_DATA_API")), ok(instance(True))],
                  W_DATA_API: [ok("")]})
        r, ctx = run(a)
        self.assertEqual(ctx.writes, [W_DATA_API])
        self.assertEqual((r.status, out(r)["state"]), ("updated", "ready"))

    def test_the_sql_read_is_not_made_without_its_user_or_its_data_api(self):
        for change in ({USERS: [ok([BUILT_IN])]}, {INSTANCE: [ok(instance(True, None))]},
                       {POLICY: [ok(project_policy())]}, {OWN: [ok(own_policy())]}):
            a = ready(True)
            a.update(change)
            r, ctx = run(a, mode="plan")
            self.assertNotIn(SQL, ctx.ran)
            self.assertEqual((r.status, out(r)["state"]), ("would-update", "incomplete"))


class TestNeedsAttention(unittest.TestCase):
    def attention(self, change, words, causes, sql=False):
        for mode in ("plan", "apply"):
            a = ready(True)
            a.update(change)
            r, ctx = run(a, mode=mode)
            self.assertEqual(ctx.writes, [])
            self.assertEqual(SQL in ctx.ran, sql)
            self.assertEqual((r.status, out(r)), ("blocked", outputs(
                "needs attention", attention=words, instance_state="running")))
            self.assertEqual(r.lines, [skill.ATTENTION_LINES[c] + " Nothing was changed."
                                       for c in causes])
            self.assertEqual([(p["item"], p["reason"]) for p in r.block["pending"]],
                             [("database admin", "needs attention")])

    def test_a_disabled_account(self):
        self.attention({ADMIN: [ok(dict(THE_ACCOUNT, disabled=True))]}, ["disabled"],
                       ["disabled"])

    def test_a_key(self):
        self.attention({KEYS: [ok([{"name": "projects/p/serviceAccounts/a/keys/0123"}])]},
                       ["a key"], ["a key"])
        self.assertEqual(skill.ATTENTION_LINES["a key"] + skill.UNCHANGED,
                         "The platform's database administrator has a key, which this tooling "
                         "never makes. Nothing was changed.")

    def test_another_role(self):
        self.attention({POLICY: [ok(project_policy(LOGIN, {
            "role": "roles/cloudsql.admin", "members": ["serviceAccount:" + A]}))]},
            ["another role"], ["another role"])

    def test_another_member(self):
        self.attention({OWN: [ok(own_policy(dict(ACT, members=["user:someone@example.org"])))]},
                       ["another member"], ["another member"])

    def test_a_user_of_another_type(self):
        for user in ({"name": U, "type": "BUILT_IN"}, {"name": U}, {"name": U, "type": ""},
                     {"name": U, "type": "CLOUD_IAM_USER"}):
            self.attention({USERS: [ok([user])]}, ["its user"], ["user type"])
        self.attention({USERS: [ok([THE_USER, {"name": U, "type": "BUILT_IN"}])]},
                       ["its user"], ["user type"])

    def test_a_user_that_is_not_a_member(self):
        for answer in (rows("false"), rows("t"),
                       {"messages": [], "results": [dict(rows()["results"][0], rows=[
                           {"values": [{"value": v} for v in ("a", "b", "c", "d", "true")]},
                           {"values": [{"value": v} for v in ("a", "b", "c", "d", "false")]}])]}):
            self.attention({SQL: [ok(answer)]}, ["its user"], ["user role"], sql=True)

    def test_every_cause_is_said_and_no_sql_runs_as_it(self):
        self.attention({ADMIN: [ok(dict(THE_ACCOUNT, disabled=True))],
                        KEYS: [ok([{"name": "k"}])],
                        POLICY: [ok(project_policy({"role": "roles/owner",
                                                    "members": ["serviceAccount:" + A]}))],
                        OWN: [ok(own_policy(ACT, ACT))],
                        USERS: [ok([{"name": U, "type": "BUILT_IN"}])]},
                       ["disabled", "a key", "another role", "another member", "its user"],
                       ["disabled", "a key", "another role", "another member", "user type"])

    def test_found_after_this_run_s_writes_it_does_not_say_nothing_was_changed(self):
        a = missing(True)
        a[USERS] = [ok([{"name": U, "type": "BUILT_IN"}])]
        r, ctx = run(a)
        self.assertEqual(ctx.writes, [W_ACCOUNT, W_ROLE, W_IMPERSONATION, W_USER])
        self.assertNotIn(SQL, ctx.ran)
        self.assertEqual((r.status, out(r)["state"]), ("blocked", "needs attention"))
        self.assertEqual(r.lines[-1], skill.ATTENTION_LINES["user type"])


class TestTheSqlRead(unittest.TestCase):
    def test_an_answer_that_is_not_rows_is_not_read_whatever_the_exit_code(self):
        status = {"messages": [], "status": {"code": 3, "message": "Execution failed. pq: x "
                                                                    + PLANTED}}
        warned = dict(rows(), messages=[{"message": "no privileges " + PLANTED,
                                         "severity": "WARNING"}])
        no_admin = rows()
        no_admin["results"][0]["columns"][4]["name"] = "other"
        cases = ((ok(status), "statement"), (ok(warned), "statement"), (ok("{}"), "statement"),
                 (ok("not json " + PLANTED), "unreadable"), (ok(rows(n=0)), "unreadable"),
                 (ok(no_admin), "unreadable"), (REFUSED, "administrator"),
                 (err("HTTPError 400: The instance doesn't allow using ExecuteSql to access "
                      "this instance."), "data api"),
                 (err("HTTPError 409: The instance or operation is not in an appropriate state "
                      "to handle the request."), "stopped"),
                 (err('pq: password authentication failed for user "x".'), "user"),
                 (err("anything else."), "unreadable"),
                 (common.Completed(1, json.dumps(rows()), ""), "unreadable"))
        for answer, why in cases:
            with self.subTest(why=why):
                a = ready(True)
                a[SQL] = [answer]
                r, ctx = run(a)
                self.assertEqual(ctx.writes, [])
                self.assertEqual(ctx.ran.count(SQL), 1)  # nothing made: not tried again
                self.assertNotIn(SLEEP, ctx.ran)
                self.assertEqual((r.status, out(r)), ("unchanged", outputs(
                    "ready, its database user not read", instance_state="running", why=why)))
                self.assertEqual(r.lines, [skill.MADE_LINE, skill.NOT_READ_YET if (
                    why == "administrator") else skill.NOT_READ_ANSWER])
                self.assertNotIn(PLANTED, text_of(r))

    def test_refused_after_this_run_s_writes_it_is_tried_again(self):
        a = missing(True)
        a[SQL] = [REFUSED, REFUSED, ok(rows())]
        r, ctx = run(a)
        self.assertEqual((ctx.ran.count(SQL), ctx.ran.count(SLEEP)), (3, 2))
        self.assertEqual(ctx.ran.count(USERS), 1)  # the SQL read alone is tried again
        self.assertEqual((r.status, out(r)), ("updated", outputs("ready",
                                                                 instance_state="running")))

    def test_still_refused_after_five_tries_it_ends_updated_never_failed(self):
        a = missing(True)
        a[SQL] = [REFUSED]
        r, ctx = run(a)
        self.assertEqual((ctx.ran.count(SQL), ctx.ran.count(SLEEP)), (5, 4))
        self.assertEqual((r.status, out(r)), ("updated", outputs(
            "ready, its database user not read", instance_state="running",
            why="administrator")))
        self.assertEqual(r.lines[-2:], [skill.MADE_LINE, skill.NOT_READ_YET])
        self.assertEqual(r.block["pending"], [])

    def test_a_spent_wait_budget_still_ends_updated(self):
        a = missing(True)
        a[SQL] = [REFUSED]
        common.reset_wait_budget()
        args = dict(ARGS)
        ctx = FakeContext(args, a)
        ctx.wait = lambda counted=True: False
        r = skill.run(dict(args), ctx)
        self.assertEqual((ctx.ran.count(SQL), r.status, out(r)["why"]),
                         (1, "updated", "administrator"))

    def test_only_the_user_made_is_reason_enough_to_try_again(self):
        a = ready(True)
        a.update({USERS: [ok([BUILT_IN]), ok([BUILT_IN, THE_USER])], W_USER: [ok("")],
                  SQL: [REFUSED, ok(rows())]})
        r, ctx = run(a)
        self.assertEqual((ctx.ran.count(SQL), ctx.ran.count(SLEEP)), (2, 1))
        self.assertEqual((r.status, out(r)["state"]), ("updated", "ready"))

    def test_another_refusal_is_not_tried_again(self):
        a = missing(True)
        a[SQL] = [err('pq: password authentication failed for user "x".')]
        r, ctx = run(a)
        self.assertEqual((ctx.ran.count(SQL), ctx.ran.count(SLEEP)), (1, 0))
        self.assertEqual((r.status, out(r)["why"]), ("updated", "user"))

    def test_the_member_found_after_the_tries_is_not_a_member(self):
        a = missing(True)
        a[SQL] = [REFUSED, ok(rows("false"))]
        r, ctx = run(a)
        self.assertEqual((r.status, out(r)["attention"]), ("blocked", ["its user"]))
        self.assertEqual(r.lines[-1], skill.ATTENTION_LINES["user role"])


class TestApply(unittest.TestCase):
    def test_a_stopped_instance_gives_no_patch_and_no_user(self):
        for api in ("ALLOW_DATA_API", None):
            with self.subTest(api=api):
                r, ctx = run(missing(api=api))
                self.assertEqual(ctx.writes, [W_ACCOUNT, W_ROLE, W_IMPERSONATION])
                self.assertEqual(ctx.ran, [ACCOUNT, INSTANCE, ADMIN] + ctx.writes
                                 + READS_OF_AN_ACCOUNT)
                self.assertEqual((r.status, out(r)), ("updated", outputs(
                    "ready, its database user not read", api="on" if api else "off")))
                self.assertEqual(r.lines, [skill.MADE[p] for p in skill.PIECES[:3]] + [
                    skill.MADE_LINE,
                    skill.NOT_READ_STATE % "stopped" if api else skill.DATA_API_OFF])

    def test_the_data_api_already_on_is_not_patched(self):
        r, ctx = run(missing(True))
        self.assertEqual(ctx.writes, [W_ACCOUNT, W_ROLE, W_IMPERSONATION, W_USER])
        self.assertEqual((r.status, out(r)["state"]), ("updated", "ready"))

    def test_a_binding_refused_while_the_account_is_not_visible_is_tried_again(self):
        for write in (W_ROLE, W_IMPERSONATION):
            with self.subTest(write=write):
                a = missing()
                a[write] = [NOT_VISIBLE, err("NOT_FOUND: again."), ok("")]
                r, ctx = run(a)
                self.assertEqual((ctx.ran.count(write), ctx.ran.count(SLEEP)), (3, 2))
                self.assertEqual(r.status, "updated")
                self.assertNotIn(PLANTED, text_of(r))

    def test_a_binding_refused_for_another_reason_is_failed_at_once(self):
        a = missing()
        a[W_ROLE] = [DENIED]
        r, ctx = run(a)
        self.assertEqual(ctx.writes, [W_ACCOUNT, W_ROLE])
        self.assertNotIn(SLEEP, ctx.ran)
        self.assertEqual(r.status, "failed")
        self.assertEqual(r.lines, [skill.MAKE_FAILED["role"] % "1 try", skill.MADE["account"]])

    def test_a_binding_never_visible_ends_after_ten_tries(self):
        a = missing()
        a[W_ROLE] = [NOT_VISIBLE]
        r, ctx = run(a)
        self.assertEqual((ctx.ran.count(W_ROLE), ctx.ran.count(SLEEP)), (10, 9))
        self.assertEqual(r.status, "failed")
        self.assertEqual(r.lines, [skill.MAKE_FAILED["role"] % "10 tries",
                                   skill.MADE["account"]])

    def test_a_spent_wait_budget_ends_pending(self):
        a = missing()
        a[W_ROLE] = [NOT_VISIBLE]
        common.reset_wait_budget()
        args = dict(ARGS)
        ctx = FakeContext(args, a)

        def refuse(counted=True):
            ctx.wait_refused = True
            return False
        ctx.wait = refuse
        r = skill.run(dict(args), ctx)
        self.assertEqual((r.status, ctx.writes), ("pending", [W_ACCOUNT, W_ROLE]))
        self.assertEqual(r.lines[-1], common.WAIT_BUDGET_SENTENCE)

    def test_a_write_that_fails_stops_the_run(self):
        for write, piece, before in ((W_ACCOUNT, "account", []),
                                     (W_DATA_API, "data api", list(skill.PIECES[:3])),
                                     (W_USER, "user", list(skill.PIECES[:4]))):
            with self.subTest(piece=piece):
                a = missing(True, None)
                a[write] = [DENIED]
                r, ctx = run(a)
                self.assertEqual(ctx.writes[-1], write)
                self.assertEqual(len(ctx.writes), len(before) + 1)
                self.assertEqual(r.status, "failed")
                # The failure is said first: a caller's cause is the first sentence.
                self.assertEqual(r.lines, [skill.MAKE_FAILED[piece]]
                                 + [skill.MADE[p] for p in before])
                self.assertEqual(common.render_answer(r).splitlines()[0][:len(
                    skill.MAKE_FAILED[piece])], skill.MAKE_FAILED[piece])
                self.assertNotIn(PLANTED, text_of(r))

    def test_the_read_back_decides(self):
        made = [skill.MADE[p] for p in skill.PIECES[:3]]
        a = missing()
        a[POLICY] = [ok(project_policy())]  # the role is still not there
        r, ctx = run(a)
        self.assertEqual((r.status, out(r)["state"], out(r)["missing"]),
                         ("failed", "incomplete", ["role"]))
        self.assertEqual(r.lines, [skill.READ_BACK_DIFFERS % "incomplete"] + made)
        a = missing()
        a[KEYS] = [DENIED]
        r, ctx = run(a)
        self.assertEqual((r.status, r.lines), ("failed", [skill.READ_BACK_FAILED] + made))

    def test_a_failed_answer_says_the_failure_first(self):
        """platform-apply says the cause of a stop with the skill's first sentence: never
        a `Made ...` line."""
        cases = []
        for write in (W_ROLE, W_IMPERSONATION, W_DATA_API, W_USER):
            a = missing(True, None)
            a[write] = [DENIED]
            cases.append(a)
        a = missing()
        a[POLICY] = [ok(project_policy())]
        cases.append(a)
        a = missing()
        a[OWN] = [DENIED]
        cases.append(a)
        firsts = set(skill.MAKE_FAILED.values()) | {skill.READ_BACK_FAILED}
        for a in cases:
            r, ctx = run(a)
            self.assertEqual(r.status, "failed")
            self.assertIn(skill.MADE["account"], r.lines[1:])
            first = r.lines[0]
            self.assertFalse(first.startswith(("Made", "Turned")), first)
            self.assertTrue(first in firsts or first == skill.READ_BACK_DIFFERS % "incomplete"
                            or any(first == f % "1 try" for f in (
                                skill.MAKE_FAILED["role"], skill.MAKE_FAILED["impersonation"])),
                            first)

    def test_an_instance_that_started_during_the_run_is_not_a_failure(self):
        """Stopped at the first read, running at the read back: the Data API and the user
        were never this run's to make, so what is still missing is the next run's."""
        for api, account, lacking in (
                ("ALLOW_DATA_API", ABSENT, ["user"]), (None, ABSENT, ["data api", "user"]),
                ("ALLOW_DATA_API", None, ["user"])):
            with self.subTest(api=api, account=account is not None):
                a = missing(api=api)
                a[INSTANCE] = [ok(instance(False, api)), ok(instance(True, api))]
                a[USERS] = [ok([BUILT_IN])]
                if account is None:  # only the role is missing
                    a[ADMIN] = [ok(THE_ACCOUNT)]
                    a[POLICY] = [ok(project_policy()), ok(project_policy(LOGIN))]
                r, ctx = run(a)
                writes = [W_ROLE] if account is None else [W_ACCOUNT, W_ROLE, W_IMPERSONATION]
                self.assertEqual(ctx.writes, writes)  # no patch and no user: not this run's
                self.assertNotIn(SQL, ctx.ran)
                self.assertEqual((r.status, out(r)), ("updated", outputs(
                    "incomplete", lacking, instance_state="running",
                    api="on" if api else "off")))
                made = ["role"] if account is None else list(skill.PIECES[:3])
                self.assertEqual(r.lines, [skill.MADE[p] for p in made] + [
                    skill.INCOMPLETE_LINE % skill._and([skill.LACKS[p] for p in lacking]),
                    skill.STATE_CHANGED])
                self.assertEqual(r.block["pending"], [])
        self.assertEqual(skill.STATE_CHANGED, (
            "The state of the shared instance changed during this run: the Data API and the "
            "administrator's database user, where missing, are made by the first run that "
            "finds it running."))

    def test_started_during_the_run_another_piece_still_missing_is_failed(self):
        a = missing()
        a[INSTANCE] = [ok(instance(False)), ok(instance(True))]
        a[USERS] = [ok([BUILT_IN])]
        a[POLICY] = [ok(project_policy())]  # the role, which this run made, is not there
        r, ctx = run(a)
        self.assertEqual((r.status, out(r)["missing"]), ("failed", ["role", "user"]))
        self.assertEqual(r.lines[0], skill.READ_BACK_DIFFERS % "incomplete")

    def test_running_all_along_a_piece_still_missing_is_failed(self):
        a = missing(True)
        a[USERS] = [ok([BUILT_IN])]  # the user this run made is not listed
        r, ctx = run(a)
        self.assertEqual(ctx.writes[-1], W_USER)
        self.assertEqual((r.status, out(r)["missing"]), ("failed", ["user"]))
        self.assertEqual(r.lines[0], skill.READ_BACK_DIFFERS % "incomplete")

    def test_an_instance_that_stopped_during_the_run_is_not_a_failure(self):
        """Running at the first read, and the patch or the user's create fails: the
        instance is read again; no longer running, the run ends with what it made."""
        for write, before in ((W_DATA_API, list(skill.PIECES[:3])),
                              (W_USER, list(skill.PIECES[:4]))):
            for state in ("stopped", "starting"):
                with self.subTest(write=write, state=state):
                    a = missing(True, None)
                    a[write] = [DENIED]
                    patched = "ALLOW_DATA_API" if write == W_USER else None
                    gone = (instance(False, patched) if state == "stopped" else
                            instance(True, patched, state="MAINTENANCE"))
                    a[INSTANCE] = [ok(instance(True, None)), ok(gone)]
                    r, ctx = run(a)
                    self.assertEqual(ctx.writes[-1], write)
                    self.assertEqual(len(ctx.writes), len(before) + 1)
                    # The instance alone, then the whole read back.
                    self.assertEqual(ctx.ran[-6:], [INSTANCE] + READS_OF_AN_ACCOUNT)
                    self.assertEqual((r.status, out(r)), ("updated", outputs(
                        "ready, its database user not read", instance_state=state,
                        api="on" if patched else "off")))
                    self.assertEqual(r.lines, [skill.MADE[p] for p in before] + [
                        skill.MADE_LINE,
                        skill.NOT_READ_STATE % state if patched else skill.DATA_API_OFF,
                        skill.STATE_CHANGED])
                    self.assertNotIn(PLANTED, text_of(r))

    def test_stopped_during_the_run_with_nothing_made_is_unchanged(self):
        a = ready(True)
        a[USERS] = [ok([BUILT_IN])]
        a[W_USER] = [DENIED]
        a[INSTANCE] = [ok(instance(True)), ok(instance(False))]
        r, ctx = run(a)
        self.assertEqual(ctx.writes, [W_USER])
        self.assertEqual((r.status, out(r)["state"]),
                         ("unchanged", "ready, its database user not read"))
        self.assertEqual(r.lines, [skill.MADE_LINE, skill.NOT_READ_STATE % "stopped",
                                   skill.STATE_CHANGED])

    def test_still_running_a_failed_patch_or_user_is_failed(self):
        for write, piece in ((W_DATA_API, "data api"), (W_USER, "user")):
            with self.subTest(piece=piece):
                a = missing(True, None)
                a[write] = [DENIED]
                r, ctx = run(a)
                self.assertEqual(ctx.ran[-3:], [write, INSTANCE, OPS])  # no read back
                self.assertEqual((r.status, r.lines[0]), ("failed", skill.MAKE_FAILED[piece]))
        # An instance that cannot be read again is failed as well.
        a = missing(True, None)
        a[W_USER] = [DENIED]
        a[INSTANCE] = [ok(instance(True, None)), DENIED]
        r, ctx = run(a)
        self.assertEqual((r.status, r.lines[0]), ("failed", skill.MAKE_FAILED["user"]))
        self.assertEqual(ctx.ran[-1], INSTANCE)


class TestTheReadsThatFail(unittest.TestCase):
    def test_each_ends_failed_with_its_own_sentence_and_no_write(self):
        cases = ((INSTANCE, skill.INSTANCE_FAILED % I, [ACCOUNT, INSTANCE]),
                 (ADMIN, skill.ADMIN_FAILED, None), (KEYS, skill.KEYS_FAILED, None),
                 (POLICY, skill.POLICY_FAILED, None), (OWN, skill.OWN_POLICY_FAILED, None),
                 (USERS, skill.USERS_FAILED % I, None))
        for command, sentence, ran in cases:
            for answer in (DENIED, ok("not json " + PLANTED), ok('"text"')):
                with self.subTest(command=command, answer=answer):
                    a = ready(True)
                    a[command] = [answer]
                    r, ctx = run(a)
                    self.assertEqual(ctx.writes, [])
                    self.assertEqual(ctx.ran[-1], command)
                    self.assertNotIn(SQL, ctx.ran)
                    self.assertEqual((r.status, r.lines), ("failed", [sentence]))
                    self.assertEqual(out(r)["state"], None)
                    self.assertNotIn(PLANTED, text_of(r))

    def test_an_account_absent_by_not_found_or_the_status_404_only(self):
        for text, absent in (("NOT_FOUND: Unknown service account.", True),
                             ("HTTPError 404: no such account.", True),
                             ("the request failed, code: 404.", True),
                             ("the request failed (code=404).", True),
                             ('{"error": {"code": 404}}', True),
                             ("[404] no such account.", True),
                             ("PERMISSION_DENIED: you may not.", False),
                             # A denial whose text only holds the digits is a denial.
                             ("PERMISSION_DENIED: Permission denied on resource project "
                              "aleogr-shared-x404.", False),
                             ("PERMISSION_DENIED: project 404404 [aleogr-shared-404]", False),
                             ("HTTPError 4040: odd.", False),
                             ("HTTPError 403: request 1404 refused, code: 4041.", False),
                             ("RESOURCE_NOT_FOUND_OR_DENIED: no.", False)):
            a = ready()
            a[ADMIN] = [err(text)]
            r, ctx = run(a, mode="plan")
            self.assertEqual(r.status, "would-update" if absent else "failed", text)
            self.assertEqual(ctx.ran, [ACCOUNT, INSTANCE, ADMIN])
            if not absent:
                self.assertEqual((r.lines, out(r)["state"]), ([skill.ADMIN_FAILED], None))
                r, ctx = run(a)
                self.assertEqual((r.status, ctx.writes), ("failed", []), text)

    def test_an_empty_list_of_keys_or_users_is_none(self):
        a = ready(True)
        a.update({KEYS: [ok("")], USERS: [ok("")]})
        r, ctx = run(a, mode="plan")
        self.assertEqual((r.status, out(r)["missing"]), ("would-update", ["user"]))


class TestNothingOfGoogleIsPrinted(unittest.TestCase):
    """Every answer that can fail is made to fail with a text that names a fictitious
    address, one command at a time and all at once, in both modes: no line and no block
    ever holds it, nor the shared project's id, an account or the active account."""

    def check(self, r, ctx):
        text = text_of(r)
        for word in (PLANTED, "planted", "ERROR", "authenticated", S, "gserviceaccount", "@",
                     WHO, "sql-admin"):
            self.assertNotIn(word, text, word)

    def test_one_failed_answer_at_a_time_and_all_at_once(self):
        for base in (ready(True), missing(True, None), missing(False)):
            commands = [c for c in base if c != ACCOUNT]
            for mode in ("plan", "apply"):
                for command in commands:
                    for bad in (DENIED, NOT_VISIBLE, REFUSED, ok("garbage " + PLANTED)):
                        a = dict(base)
                        a[command] = [bad]
                        self.check(*run(a, mode=mode))
                a = dict((c, [DENIED]) for c in commands)
                a[ACCOUNT] = base[ACCOUNT]
                self.check(*run(a, mode=mode))

    def test_the_states_themselves(self):
        for answers in (ready(), ready(True), ready(api=None), missing(), missing(True, None)):
            for mode in ("plan", "apply"):
                self.check(*run(answers, mode=mode))


# ---------------------------------------------------------------------------
# Stage 6.2b: admin_state, the one judgement the other skills of the plugin call, and
# part=user.

SCENARIOS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                          "scenarios"))
FAKE_BIN = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                         "bin"))


class ScenarioContext(common.Context):
    """A context whose commands are answered by a scenario's responses, through the fake
    CLI of the scenarios (tests/bin): mode=plan and admin_state see the same answers."""

    def __init__(self, scenario, log):
        common.Context.__init__(self, PLUGIN, ROOT, SKILL, skill, "plan",
                                {"mode": "plan"}, read_only=True)
        self.responses = os.path.join(SCENARIOS, scenario, "responses")
        self.log = log
        self.ran = []

    def execute(self, argv, timeout=None, bearer=None):
        plain = [a.value if isinstance(a, common.Hidden) else a for a in argv]
        self.ran.append(" ".join(plain))
        env = dict(os.environ, FAKE_LOG=self.log, FAKE_RESPONSES=self.responses,
                   PYTHONDONTWRITEBYTECODE="1")
        for k in ("FAKE_AFTER", "FAKE_FOLDER", "FAKE_WAIT_KEY", "FAKE_WAIT_SECONDS"):
            env.pop(k, None)
        p = subprocess.run([os.path.join(FAKE_BIN, plain[0])] + plain[1:],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env)
        return common.Completed(p.returncode, p.stdout.decode(), p.stderr.decode())


def state_of(answers):
    common.reset_wait_budget()
    ctx = FakeContext({"mode": "plan"}, answers, read_only=True)
    return skill.admin_state(ctx, S, I), ctx


class TestAdminState(unittest.TestCase):
    def test_each_scenario_of_6_2a_gives_the_state_mode_plan_gives(self):
        names = sorted(n for n in os.listdir(SCENARIOS)
                       if n.startswith("admin-setup-") and not n.startswith("admin-setup-part-"))
        self.assertGreaterEqual(len(names), 18)
        top = tempfile.mkdtemp(prefix="aleogr-admin-state-")
        try:
            for n in names:
                with self.subTest(scenario=n):
                    common.reset_wait_budget()
                    plan_ctx = ScenarioContext(n, os.path.join(top, n + ".plan.log"))
                    r = skill.run({"sharedProjectId": S, "instance": I, "mode": "plan"},
                                  plan_ctx)
                    common.reset_wait_budget()
                    ctx = ScenarioContext(n, os.path.join(top, n + ".state.log"))
                    state, why = skill.admin_state(ctx, S, I)
                    self.assertEqual(state, out(r)["state"])
                    self.assertEqual(ctx.ran, plan_ctx.ran)
                    if state == skill.READY:
                        self.assertIsNone(why)
                    else:
                        self.assertTrue(why)
                    if r.status == "failed":
                        self.assertEqual((state, why), (None, "not read"))
                    if state == skill.NOT_READ and out(r)["why"]:
                        self.assertEqual(why, out(r)["why"])
        finally:
            shutil.rmtree(top)

    def test_each_state_and_its_why(self):
        bad_role = ready(True)
        bad_role[POLICY] = [ok(project_policy())]
        key = ready(True)
        key[KEYS] = [ok([{"name": "k"}])]
        refused = ready(True)
        refused[SQL] = [REFUSED]
        no_user = ready(True)
        no_user[USERS] = [ok([BUILT_IN])]
        failed = ready(True)
        failed[POLICY] = [DENIED]
        no_account = ready(True)
        no_account[ACCOUNT] = [ok("")]
        cases = ((ready(True), (skill.READY, None)),
                 (ready(), (skill.NOT_READ, "instance stopped")),
                 (refused, (skill.NOT_READ, "administrator")),
                 (missing(), (skill.MISSING, "missing: account, role, impersonation")),
                 (missing(True, None), (skill.MISSING, "missing: account, role, "
                                                       "impersonation, data api, user")),
                 (bad_role, (skill.INCOMPLETE, "missing: role")),
                 (no_user, (skill.INCOMPLETE, "missing: user")),
                 (key, (skill.ATTENTION, "needs attention: a key")),
                 (failed, (None, "not read")),
                 (no_account, (None, "not read")))
        for answers, want in cases:
            with self.subTest(want=want):
                got, ctx = state_of(answers)
                self.assertEqual(got, want)
                self.assertEqual(ctx.writes, [])
                self.assertNotIn(SLEEP, ctx.ran)

    def test_it_writes_nothing_and_waits_for_nothing(self):
        for answers in (ready(True), ready(), missing(True, None)):
            a = dict(answers)
            a[SQL] = [REFUSED]
            got, ctx = state_of(a)
            self.assertEqual(ctx.writes, [])
            self.assertNotIn(SLEEP, ctx.ran)
            self.assertLessEqual(ctx.ran.count(SQL), 1)

    def test_nothing_of_google_is_in_the_why(self):
        for command in (INSTANCE, ADMIN, KEYS, POLICY, OWN, USERS, SQL):
            a = ready(True)
            a[command] = [DENIED]
            (state, why), ctx = state_of(a)
            for word in (PLANTED, "ERROR", S, "@", "secret"):
                self.assertNotIn(word, str(why))


def part_user(answers, mode="apply"):
    return run(answers, mode=mode, part="user")


class TestPartUser(unittest.TestCase):
    def test_it_never_builds_the_account_nor_a_binding(self):
        def boom(*a, **k):
            raise AssertionError("part=user built a write of platform-apply")
        saved = (skill.account_write, skill.role_write, skill.impersonation_write)
        skill.account_write = skill.role_write = skill.impersonation_write = boom
        try:
            no_role = ready(True)
            no_role[POLICY] = [ok(project_policy())]
            key = ready(True)
            key[KEYS] = [ok([{"name": "k"}])]
            no_user = ready(True, None)
            no_user[USERS] = [ok([BUILT_IN]), ok([BUILT_IN, THE_USER])]
            no_user[INSTANCE] = [ok(instance(True, None)), ok(instance(True))]
            no_user.update({W_DATA_API: [ok("")], W_USER: [ok("")]})
            for answers in (ready(True), ready(), missing(), missing(True, None), no_role,
                            key, no_user):
                for mode in ("plan", "apply"):
                    r, ctx = part_user(answers, mode)
                    for w in (W_ACCOUNT, W_ROLE, W_IMPERSONATION):
                        self.assertNotIn(w, ctx.ran)
        finally:
            skill.account_write, skill.role_write, skill.impersonation_write = saved

    def test_not_ready_is_blocked_and_makes_nothing(self):
        no_role = ready(True)
        no_role[POLICY] = [ok(project_policy())]
        no_act = ready(True)
        no_act[OWN] = [ok(own_policy())]
        key = ready(True)
        key[KEYS] = [ok([{"name": "k"}])]
        for answers, state, reason in ((missing(True, None), "missing", "not ready"),
                                       (missing(), "missing", "not ready"),
                                       (no_role, "incomplete", "not ready"),
                                       (no_act, "incomplete", "not ready"),
                                       (key, "needs attention", "needs attention")):
            with self.subTest(state=state, reason=reason):
                r, ctx = part_user(answers)
                self.assertEqual((r.status, out(r)["state"], ctx.writes),
                                 ("blocked", state, []))
                self.assertEqual(r.lines[0], "The platform's database administrator is not "
                                             "ready: run /aleogr:platform-plan.")
                self.assertEqual([(p["item"], p["reason"]) for p in r.block["pending"]],
                                 [("database admin", reason)])
                self.assertNotIn(SQL, ctx.ran)

    def test_the_instance_not_running_is_pending_and_makes_nothing(self):
        for answers in (ready(), ready(api=None)):
            r, ctx = part_user(answers)
            self.assertEqual((r.status, out(r)["state"], ctx.writes),
                             ("pending", skill.NOT_READ, []))
            self.assertIn("Nothing was changed.", r.lines)
            self.assertEqual(r.block["pending"][0]["reason"],
                             skill.NOT_RUNNING_REASON % "stopped")

    def test_it_makes_the_data_api_then_the_user_and_reads_again(self):
        a = ready(True, None)
        a[USERS] = [ok([BUILT_IN]), ok([BUILT_IN, THE_USER])]
        a[INSTANCE] = [ok(instance(True, None)), ok(instance(True))]
        a.update({W_DATA_API: [ok("")], W_USER: [ok("")]})
        r, ctx = part_user(a)
        self.assertEqual(ctx.writes, [W_DATA_API, W_USER])
        self.assertEqual((r.status, out(r)["state"]), ("updated", skill.READY))
        self.assertEqual(ctx.ran[-1], SQL)
        r, ctx = part_user(a, mode="plan")
        self.assertEqual((r.status, ctx.writes), ("would-update", []))
        self.assertEqual(r.lines[-2:], [skill.WOULD[skill.DATA_API], skill.WOULD[skill.USER]])

    def test_ready_makes_nothing(self):
        r, ctx = part_user(ready(True))
        self.assertEqual((r.status, out(r)["state"], ctx.writes), ("unchanged", "ready", []))

    def test_a_refused_read_after_the_user_waits_and_stays_not_read(self):
        a = ready(True)
        a[USERS] = [ok([BUILT_IN]), ok([BUILT_IN, THE_USER])]
        a[SQL] = [REFUSED]
        a[W_USER] = [ok("")]
        r, ctx = part_user(a)
        self.assertEqual(ctx.writes, [W_USER])
        self.assertEqual(ctx.ran.count(SLEEP), skill.SQL_TRIES - 1)
        self.assertEqual((r.status, out(r)["state"], out(r)["why"]),
                         ("updated", skill.NOT_READ, "administrator"))

    def test_the_instance_stopping_under_the_run_is_not_a_failure(self):
        a = ready(True, None)
        a[INSTANCE] = [ok(instance(True, None)), ok(instance(False))]
        a[W_DATA_API] = [err("(gcloud.sql.instances.patch) FAILED_PRECONDITION: stopped.")]
        r, ctx = part_user(a)
        self.assertEqual(ctx.writes, [W_DATA_API])
        self.assertEqual(r.status, "unchanged")
        self.assertIn(skill.STATE_CHANGED, r.lines)


class TestArguments(unittest.TestCase):
    def test_refused_before_any_command(self):
        cases = (({"sharedProjectId": None}, "sharedProjectId is missing."),
                 ({"instance": None}, "instance is missing."),
                 ({"sharedProjectId": "Bad_Id"}, "sharedProjectId is not a GCP project id."),
                 ({"sharedProjectId": S + "\n"}, "sharedProjectId is not a GCP project id."),
                 ({"instance": "-x"}, "instance must have 1 to 60 lowercase letters, digits "
                                      "and hyphens, starting with a letter."),
                 ({"mode": "destroy"}, "mode must be plan or apply."),
                 ({"part": "users"}, "part must be user."),
                 ({"part": ""}, "part must be user."),
                 ({"region": "us-central1"}, "region is not an argument of %s." % SKILL))
        for over, sentence in cases:
            with self.subTest(over=over):
                r, ctx = run(ready(), **over)
                self.assertEqual((r.status, ctx.ran), ("failed", []))
                self.assertIn(sentence, r.lines)
                self.assertEqual(r.block["mode"], "apply" if "mode" not in over else "plan")

    def test_the_default_mode_is_plan(self):
        r, ctx = run(missing(), mode=None)
        self.assertEqual((r.block["mode"], ctx.writes), ("plan", []))
        self.assertEqual((skill.DEFAULT_MODE, skill.WRITES, skill.ACTION),
                         ("plan", True, "admin-setup"))


if __name__ == "__main__":
    unittest.main()
