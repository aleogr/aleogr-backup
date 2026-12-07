"""Unit tests of gcp-cloud-sql_access-remove (stage 6.1c-1): its golden writes (a role, a
user), what makes each removable, absent or a matter of attention, the users read only
while the instance runs, the read after the removal that decides, a delete refused kept
with Google's first line, the refusals of arguments, and that no account, user's name or
shared project's id is printed. The scenarios sql-access-remove-* cover the rest, in the
direct mode.

The skill's run() is given a context whose reads and writes are the real ctx.read and
ctx.write (each command passes the real allowlists); only execute() is replaced. No
provider command runs.
"""

import json
import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402
import sql_fixtures as F  # noqa: E402

PLUGIN = "aleogr-db-gcp-cloud-sql"
SKILL = "gcp-cloud-sql_access-remove"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, SKILL)

S = "aleogr-shared-ab12"
P = "aleogr-dev-demo-ab12"
ARGS = {"sharedProjectId": S, "instance": "aleogr-shared", "project": "demo", "projectId": P,
        "environment": "dev", "components": "old", "part": "roles", "mode": "apply"}
CLIENT, IUSER = "roles/cloudsql.client", "roles/cloudsql.instanceUser"

POLICY = "gcloud projects get-iam-policy %s --format=json" % S
INSTANCE = "gcloud sql instances describe aleogr-shared --project=%s --format=json" % S
OPS = ("gcloud sql operations list --instance=aleogr-shared --project=%s "
       "--filter=status!=DONE --limit=10 --format=value(operationType,status)" % S)
USERS = "gcloud sql users list --instance=aleogr-shared --project=%s --format=json" % S
# Stage 6.2b: the two SQL reads, the user on its way out holding nothing in the database:
# no gate and no SQL write (test_gcp_cloud_sql_grants holds the grants taken back).
FIRST = F.FIRST
SECOND = F.second_line("demo_dev")


def account(c="old"):
    return "demo-%s@%s.iam.gserviceaccount.com" % (c, P)


def user(c="old"):
    return "demo-%s@%s.iam" % (c, P)


def remove_role(role, c="old"):
    # The write, word for word, as the plan of stage 6.1c-1 gives it.
    return ("gcloud projects remove-iam-policy-binding %s --member=serviceAccount:%s "
            "--role=%s --condition=None --format=none" % (S, account(c), role))


def delete_user(c="old"):
    return ("gcloud sql users delete %s --instance=aleogr-shared --project=%s --quiet"
            % (user(c), S))


def ok(obj):
    return common.Completed(0, obj if isinstance(obj, str) else json.dumps(obj), "")


def err(text):
    return common.Completed(1, "", "ERROR: " + text)


DENIED = err("(gcloud.x) PERMISSION_DENIED: secret-text")
RUNNING = {"name": "aleogr-shared", "state": "RUNNABLE",
           "settings": {"activationPolicy": "ALWAYS"}}
STOPPED = {"name": "aleogr-shared", "state": "STOPPED", "settings": {"activationPolicy": "NEVER"}}


def binding(role, *components, **kw):
    b = {"role": role, "members": ["serviceAccount:" + account(c) for c in components]}
    if kw.get("condition"):
        b["condition"] = {"expression": "true", "title": "x"}
    return b


def policy(*bindings):
    return {"bindings": [{"role": "roles/owner", "members": ["user:owner@example.com"]}]
            + list(bindings), "etag": "x", "version": 1}


def users(*entries):
    """[(name, type)], with postgres first."""
    return [{"name": "postgres", "type": "BUILT_IN"}] + [
        {"name": n, "type": t, "instance": "aleogr-shared"} for n, t in entries]


class FakeContext(common.Context):
    def __init__(self, args, answers, read_only=False):
        common.Context.__init__(self, PLUGIN, ROOT, SKILL, skill,
                                args.get("mode") or skill.DEFAULT_MODE, args,
                                read_only=read_only)
        self.answers = dict((k, list(v)) for k, v in answers.items())
        self.ran = []
        self.writes = []

    def execute(self, argv, timeout=None, bearer=None):
        line = " ".join(argv)
        self.ran.append(line)
        if common.read_refusal(argv, PLUGIN) is not None:
            self.writes.append(line)
        answers = self.answers.get(line)
        if not answers:
            return err("no answer")
        return answers.pop(0) if len(answers) > 1 else answers[0]


def run(answers, **over):
    args = {k: v for k, v in dict(ARGS, **over).items() if v is not None}
    ctx = FakeContext(args, answers)
    return skill.run(dict(args), ctx), ctx


def out(r):
    return r.block["outputs"]


def entry(r, c="old"):
    return [e for e in out(r)["components"] if e["component"] == c][0]


def text_of(r):
    return common.render_answer(r)


def roles_held(*held):
    """The policy with the roles held, then with none."""
    return {POLICY: [ok(policy(*[binding(r, "old") for r in held])), ok(policy())],
            remove_role(CLIENT): [ok("Updated IAM policy for project [%s]." % S)],
            remove_role(IUSER): [ok("Updated IAM policy for project [%s]." % S)]}


def running_users(*entries_before, **kw):
    after = kw.get("after", [])
    return {INSTANCE: [ok(RUNNING)], OPS: [ok("")],
            USERS: [ok(users(*entries_before)), ok(users(*after))],
            delete_user(): [kw.get("delete", ok("Deleting Cloud SQL user...done."))],
            FIRST: [F.first("demo_dev", [(F.SU, F.ALL)])], SECOND: [F.second(F.SCHEMA_MADE)]}


class TestTheRoles(unittest.TestCase):
    def test_both_held_removed_argument_for_argument_and_read_again(self):
        r, ctx = run(roles_held(CLIENT, IUSER))
        self.assertEqual(ctx.writes, [remove_role(CLIENT), remove_role(IUSER)])
        self.assertEqual(ctx.ran, [POLICY, remove_role(CLIENT), remove_role(IUSER), POLICY])
        self.assertEqual(skill.role_remove_command(S, account(), CLIENT),
                         remove_role(CLIENT).split(" "))
        self.assertEqual(r.status, "removed")
        self.assertEqual(entry(r), {"component": "old", "state": "removed",
                                    "roles": [CLIENT, IUSER]})
        self.assertEqual(out(r)["removed"], ["old"])
        self.assertEqual(r.lines, [skill.ROLES_REMOVED % ("old", CLIENT + " and " + IUSER)])

    def test_one_held_only_that_one_is_removed(self):
        r, ctx = run(roles_held(IUSER))
        self.assertEqual(ctx.writes, [remove_role(IUSER)])
        self.assertEqual(entry(r)["roles"], [IUSER])

    def test_none_held(self):
        for mode in ("plan", "apply"):
            r, ctx = run({POLICY: [ok(policy(binding(CLIENT, "web")))]}, mode=mode)
            self.assertEqual((r.status, ctx.writes, ctx.ran), ("unchanged", [], [POLICY]))
            self.assertEqual(entry(r)["state"], "absent")
            self.assertEqual(r.lines[0], skill.ROLES_ABSENT % "old")

    def test_the_plan_writes_nothing(self):
        r, ctx = run(roles_held(CLIENT, IUSER), mode=None)
        self.assertEqual((r.status, ctx.writes, r.block["mode"]),
                         ("would-remove", [], "plan"))
        self.assertEqual(out(r)["removable"], ["old"])
        self.assertEqual(r.lines, [skill.ROLES_WOULD % ("old", CLIENT + " and " + IUSER)])

    def test_another_member_s_roles_are_not_this_component_s(self):
        a = {POLICY: [ok(policy(binding(CLIENT, "web"), binding(IUSER, "web"),
                                {"role": CLIENT, "members": [
                                    "serviceAccount:demo-old@aleogr-dev-other-ab12.iam."
                                    "gserviceaccount.com"]}))]}
        r, ctx = run(a)
        self.assertEqual((ctx.writes, entry(r)["state"]), ([], "absent"))

    def test_a_conditional_binding_needs_attention(self):
        for bindings in ([binding(CLIENT, "old", condition=True)],
                         [binding(CLIENT, "old"), binding(IUSER, "old", condition=True)]):
            with self.subTest(bindings=bindings):
                r, ctx = run({POLICY: [ok(policy(*bindings))]})
                self.assertEqual((r.status, ctx.writes), ("blocked", []))
                self.assertEqual(entry(r)["state"], "needs attention")
                self.assertIn(skill.ROLES_CONDITION % "old", r.lines)

    def test_the_read_again_decides(self):
        a = roles_held(CLIENT)
        a[POLICY] = [ok(policy(binding(CLIENT, "old")))]
        r, ctx = run(a)
        self.assertEqual((r.status, entry(r)["state"]), ("failed", "failed"))
        self.assertIn(skill.ROLES_STILL % "old", r.lines)
        a[POLICY] = [ok(policy(binding(CLIENT, "old"))), DENIED]
        r, ctx = run(a)
        self.assertIn(skill.ROLES_NOT_CONFIRMED % "old", r.lines)
        # A removal refused (not found: gone meanwhile) and gone on the read: removed.
        a = roles_held(CLIENT)
        a[remove_role(CLIENT)] = [err("Policy binding with the specified principal, role, "
                                      "and condition not found!")]
        r, ctx = run(a)
        self.assertEqual(entry(r)["state"], "removed")

    def test_a_policy_that_cannot_be_read(self):
        for answer in (DENIED, ok("not json"), ok([])):
            r, ctx = run({POLICY: [answer]})
            self.assertEqual((r.status, ctx.writes), ("failed", []))
            self.assertEqual(r.lines, [skill.POLICY_FAILED])
            self.assertNotIn("secret-text", text_of(r))

    def test_several_components_each_by_itself(self):
        a = {POLICY: [ok(policy(binding(CLIENT, "old", "new"), binding(IUSER, "new"))),
                      ok(policy())],
             remove_role(CLIENT): [ok("")], remove_role(CLIENT, "new"): [ok("")],
             remove_role(IUSER, "new"): [ok("")]}
        r, ctx = run(a, components="old,new,gone")
        self.assertEqual(ctx.writes, [remove_role(CLIENT), remove_role(CLIENT, "new"),
                                      remove_role(IUSER, "new")])
        self.assertEqual((out(r)["removed"], out(r)["absent"]), (["old", "new"], ["gone"]))


class TestTheUsers(unittest.TestCase):
    def test_removed_argument_for_argument_and_listed_again(self):
        r, ctx = run(running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT")), part="users")
        self.assertEqual(ctx.writes, [delete_user()])
        self.assertEqual(ctx.ran, [INSTANCE, OPS, USERS, FIRST, SECOND, delete_user(), USERS])
        self.assertEqual(skill.user_delete_command(S, "aleogr-shared", user()),
                         delete_user().split(" "))
        self.assertEqual((r.status, entry(r)), ("removed", {"component": "old",
                                                            "state": "removed"}))
        self.assertEqual((out(r)["instanceState"], out(r)["read"]), ("running", True))
        self.assertEqual(r.lines, [skill.USER_REMOVED % "old"])

    def test_the_plan(self):
        r, ctx = run(running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT")), part="users",
                     mode="plan")
        self.assertEqual((r.status, ctx.writes), ("would-remove", []))
        self.assertEqual(r.lines, [skill.USER_WOULD % "old"])

    def test_absent(self):
        r, ctx = run(running_users(("demo-web@%s.iam" % P, "CLOUD_IAM_SERVICE_ACCOUNT")),
                     part="users")
        self.assertEqual((r.status, ctx.writes, entry(r)["state"]),
                         ("unchanged", [], "absent"))
        self.assertIn(skill.USER_ABSENT % "old", r.lines)

    def test_another_type_needs_attention_and_stays(self):
        for kind in ("BUILT_IN", "CLOUD_IAM_USER", None):
            with self.subTest(kind=kind):
                r, ctx = run(running_users((user(), kind)), part="users")
                self.assertEqual((r.status, ctx.writes, entry(r)["state"]),
                                 ("blocked", [], "needs attention"))
                self.assertIn(skill.USER_OTHER_TYPE % "old", r.lines)

    def test_not_running_reads_no_user(self):
        for instance, state in ((STOPPED, "stopped"),
                                (dict(RUNNING, state="MAINTENANCE"), "starting"),
                                ({"settings": {}}, "unknown")):
            for mode in ("plan", "apply"):
                with self.subTest(state=state, mode=mode):
                    r, ctx = run({INSTANCE: [ok(instance)]}, part="users", mode=mode)
                    self.assertEqual(ctx.ran, [INSTANCE])
                    self.assertEqual(entry(r), {"component": "old", "state": "not-read"})
                    self.assertEqual(out(r)["notRead"], ["old"])
                    self.assertEqual((out(r)["instanceState"], out(r)["read"]),
                                     (state, False))
                    self.assertEqual(r.lines, [skill.NOT_READ_LINE % state])
                    self.assertEqual(r.status, "blocked" if mode == "apply" else "unchanged")
        # A start still running (an UPDATE operation): starting.
        a = running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"))
        a[OPS] = [ok("UPDATE\tRUNNING\n")]
        r, ctx = run(a, part="users")
        self.assertEqual((out(r)["instanceState"], ctx.writes), ("starting", []))

    def test_a_refusal_is_kept_with_google_s_first_line(self):
        refused = err("(gcloud.sql.users.delete) HTTPError 400: Invalid request: failed to "
                      "delete user %s: role \"%s\" cannot be dropped because some objects "
                      "depend on it.\nDetails: owner of table t in %s" % (user(), user(), S))
        a = running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"),
                          after=[(user(), "CLOUD_IAM_SERVICE_ACCOUNT")], delete=refused)
        r, ctx = run(a, part="users")
        self.assertEqual((r.status, entry(r)["state"]), ("blocked", "kept"))
        self.assertEqual(out(r)["kept"], ["old"])
        line = ("HTTPError 400: Invalid request: failed to delete user <user>: role "
                "\"<user>\" cannot be dropped because some objects depend on it")
        self.assertIn(skill.USER_KEPT % ("old", line), r.lines)
        self.assertEqual(r.block["pending"][0]["item"], "old")
        text = text_of(r)
        for word in (S, P, "@", "Details"):
            self.assertNotIn(word, text)

    def test_after_the_delete(self):
        # Gone though the delete failed: absent; still there though it ended well: failed;
        # the list not read again: failed.
        a = running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"), delete=DENIED)
        r, ctx = run(a, part="users")
        self.assertEqual(entry(r)["state"], "absent")
        self.assertIn(skill.USER_GONE % "old", r.lines)
        a = running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"),
                          after=[(user(), "CLOUD_IAM_SERVICE_ACCOUNT")])
        r, ctx = run(a, part="users")
        self.assertEqual((r.status, entry(r)["state"]), ("failed", "failed"))
        self.assertIn(skill.USER_STILL % "old", r.lines)
        a = running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"))
        a[USERS] = [ok(users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"))), DENIED]
        r, ctx = run(a, part="users")
        self.assertIn(skill.USER_NOT_CONFIRMED % "old", r.lines)
        self.assertEqual(r.status, "failed")

    def test_failed_reads(self):
        for answers, line in (({INSTANCE: [DENIED]}, skill.INSTANCE_FAILED % "aleogr-shared"),
                              ({USERS: [DENIED]}, skill.USERS_FAILED % "aleogr-shared"),
                              ({USERS: [ok({"a": 1})]}, skill.USERS_FAILED % "aleogr-shared"),
                              ({USERS: [ok([{"type": "x"}])]},
                               skill.USERS_FAILED % "aleogr-shared")):
            with self.subTest(line=line):
                a = running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT"))
                a.update(answers)
                r, ctx = run(a, part="users")
                self.assertEqual((r.status, ctx.writes), ("failed", []))
                self.assertIn(line, r.lines)

    def test_postgres_and_the_ci_account_are_never_a_component_s(self):
        r, ctx = run(running_users(("postgres", "CLOUD_IAM_SERVICE_ACCOUNT"),
                                   ("demo-ci@%s.iam" % P, "CLOUD_IAM_SERVICE_ACCOUNT")),
                     part="users", components="ci")
        self.assertEqual((r.status, ctx.ran), ("failed", []))


class TestTheWrites(unittest.TestCase):
    def test_they_are_this_skill_s_only_writes(self):
        for line in (remove_role(CLIENT), remove_role(IUSER), delete_user()):
            argv = line.split(" ")
            self.assertIsNone(common.write_refusal(SKILL, argv, root=ROOT))
            for other in ("gcp-cloud-sql_access-grant", "gcp-cloud-sql_database-remove",
                          "gcp_deploy-remove", "gcp_access-remove", "project-apply"):
                self.assertIsNotNone(common.write_refusal(other, argv, root=ROOT))
        with open(skill.__file__, encoding="utf-8") as f:
            code = f.read().split('"""', 2)[2]
        self.assertEqual(code.count("ctx.write("), 4)  # a role, a user, the two REVOKE
        for word in ("ctx.run(", "subprocess", "os.environ", "print("):
            self.assertNotIn(word, code, word)

    def test_read_only_refuses_the_removals(self):
        args = dict(ARGS)
        ctx = FakeContext(args, roles_held(CLIENT), read_only=True)
        with self.assertRaises(common.WriteRefused):
            skill.run(dict(args), ctx)
        self.assertEqual(ctx.writes, [])


class TestTheArguments(unittest.TestCase):
    def refused(self, sentence, **over):
        r, ctx = run(roles_held(CLIENT), **over)
        self.assertEqual((r.status, ctx.ran), ("failed", []))
        self.assertIn(sentence, r.lines)

    def test_refusals(self):
        for key in skill.REQUIRED:
            self.refused("%s is missing." % key, **{key: None})
        self.refused("part must be roles or users.", part="all")
        self.refused("environment must be dev, hom or prd.", environment="qa")
        self.refused(skill.PROJECT_ID_FORM % ("hom", "demo", "hom", "demo"), environment="hom")
        self.refused(skill.PROJECT_ID_FORM % ("dev", "demo", "dev", "demo"),
                     projectId="aleogr-dev-other-ab12")
        self.refused(skill.PROJECT_ID_FORM % ("dev", "demo", "dev", "demo"), projectId=S)
        self.refused(skill.COMPONENT_FORM % "ci", components="ci")
        self.refused(skill.COMPONENT_FORM % "deploy-x", components="deploy-x")
        self.refused(skill.COMPONENT_TWICE % "old", components="old,old")
        self.refused(skill.COMPONENTS_FORM, components="old,")
        self.refused(skill.TOO_MANY, components="a,b,c,d,e,f")
        self.refused("sharedProjectId is not a GCP project id.", sharedProjectId="X")
        self.refused("mode must be plan or apply.", mode="yes")
        self.refused("account is not an argument of gcp-cloud-sql_access-remove.",
                     account=account())

    def test_five_components_are_accepted(self):
        r, ctx = run({POLICY: [ok(policy())]}, components="a1,b1,c1,d1,e1")
        self.assertEqual(r.status, "unchanged")


class TestNothingPrivateIsPrinted(unittest.TestCase):
    def test_no_account_user_or_shared_project(self):
        for over, answers in (({}, roles_held(CLIENT, IUSER)),
                              ({"part": "users"},
                               running_users((user(), "CLOUD_IAM_SERVICE_ACCOUNT")))):
            r, ctx = run(answers, **over)
            text = text_of(r)
            for word in (S, P, "@", "gserviceaccount", "example.com", "ERROR"):
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
