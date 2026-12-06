"""Unit tests of platform-apply: every gate before the call it gates (absent, another value,
and the gated call not made), the order of the steps, the stops, the GitHub secrets,
Login and DNS sections (the DNS section whole, word for word), the run in more than one
command and the resumable creation of the
instance (every ending), and paths no scenario covers.

Apply is given a plan function that runs the real platform-plan (gather and decide) over
a fake cloud, and a call function that answers each step's invocation from the same fake
cloud (and changes it, as the step would) and records it; the context is a stand-in with
an injected step limit and count of commands. No command and no provider runs. The
scenarios platform-apply-* cover the rest in the direct mode.
"""

import copy
import json
import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402
from helpers import called_commands, run_with_other_suite, run_without_plugin  # noqa: E402

PLUGIN = "aleogr"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "platform-apply")
PP = skill.PP
CREATE = load_skill("aleogr-db-gcp-cloud-sql", "gcp-cloud-sql_instance-create")

PID = "aleogr-shared-ab12"
SERVICES = ["cloudresourcemanager.googleapis.com", "billingbudgets.googleapis.com",
            "sqladmin.googleapis.com", "cloudscheduler.googleapis.com", "iam.googleapis.com",
            "iamcredentials.googleapis.com", "sts.googleapis.com",
            "secretmanager.googleapis.com"]
SECRETS = ["GitHub secrets", "", "GCP_SHARED_PROJECT_ID: %s" % PID,
           "GCP_SHARED_WIF_PROVIDER: projects/1/locations/global/workloadIdentityPools/github/"
           "providers/aleogr", "GCP_SHARED_SWITCH_ACCOUNT: a@%s.iam.gserviceaccount.com" % PID,
           "", "Paste them in the repository on GitHub: Settings, Secrets and variables, "
           "Actions, New repository secret."]
STEPS = ["1. Consent screen: open https://console.cloud.google.com/auth/branding?project=%s." % PID,
         "2. Client: open https://console.cloud.google.com/auth/clients?project=%s." % PID,
         "3. Paste this command in a bash terminal (Cloud Shell):",
         "( read -r -s -p \"Client secret: \" CSEC; gcloud iap settings set --billing-project=%s )"
         % PID,
         "4. Run /aleogr:platform-plan; its row login then reads prepared."]
LOGIN_ITEM = {"item": "login", "reason": "manual",
              "how": "In the Google Cloud console of %s, ..., then run /aleogr:platform-plan" % PID}
DNS_ITEM = {"item": "dns", "reason": "manual",
            "how": "create the Cloudflare token and store it with the command of the section "
                   "DNS, then run /aleogr:platform-plan"}
VALUE_ITEM = {"item": "value", "reason": "manual",
              "how": 'read -rs T && printf %%s "$T" | gcloud secrets versions add '
                     'cloudflare-dns --project=%s --data-file=- ; unset T' % PID}
SECRET_ARGS = {"projectId": PID, "secret": "cloudflare-dns", "mode": "apply"}
STOP_HOW = ("/aleogr-db-gcp-cloud-sql:gcp-cloud-sql_instance-stop projectId=%s "
            "instance=aleogr-shared" % PID)
DESCRIBE_HOW = ("/aleogr-db-gcp-cloud-sql:gcp-cloud-sql_instance-describe projectId=%s "
                "instance=aleogr-shared" % PID)
COPIES_UNREAD = ("The copies bucket of the shared project could not be read; nothing was "
                 "changed.")
COPIES_ATTENTION = ("The copies bucket of the shared project needs attention: its access "
                    "policy is not what this tooling makes. It is never changed by this "
                    "tooling, and no copy is written to it.")
COPIES_ITEM = {"item": "copies", "reason": "needs attention",
               "how": "look at the copies bucket of the shared project in the Cloud Storage "
                      "page of the shared project: its access policy is not what this tooling "
                      "makes, and this tooling never changes it"}
ADMIN_SKILL = "gcp-cloud-sql_admin-setup"
ADMIN_MADE = ("The platform's database administrator is made: its account, its role to log in "
              "and the right of the account that runs this tooling to act as it.")
ADMIN_NOT_READ = "The administrator's database user was not read: the shared instance is stopped."
ADMIN_UNREAD = ("The platform's database administrator could not be read; nothing was changed. "
                "Check that the active gcloud account may read the service accounts of the "
                "shared project.")
ADMIN_ATTENTION = ("The platform's database administrator has a key, which this tooling never "
                   "makes. Nothing was changed.")
ADMIN_ITEM = {"item": "database admin", "reason": "needs attention",
              "how": "look at the platform's database administrator in the IAM pages of the "
                     "shared project: this tooling never changes what it did not make"}
CREATE_ARGS = {"projectId": PID, "instance": "aleogr-shared", "platform": "shared",
               "mode": "apply", "confirm": "yes", "version": "POSTGRES_18",
               "tier": "db-f1-micro", "edition": "enterprise", "region": "us-central1",
               "storageGb": "10", "backupStartUtc": "23:00", "retainedBackups": "7",
               "stopJob": "aleogr-shared-stop-weeknight"}


def res(status="unchanged", answer=(), pending=(), data=None, **outputs):
    r = {"status": status, "outputs": outputs, "answer": list(answer),
         "pending": list(pending)}
    if data is not None:
        r["data"] = data
    return r


class Cloud(object):
    """The fake shared platform: what the plan reads and what each step changes."""

    def __init__(self, **state):
        self.project = True
        self.billing = True
        self.services = True  # True, False (only the first is enabled), or the list missing
        self.budget = True
        self.switch = True
        self.instance = "stopped"  # None (missing), creating, running, stopped, "unread"
        self.login = True
        # The DNS key's secret: None (missing), "empty", "stored", "unread"; and what
        # Cloudflare says of a stored key: ready, refused, "not stored", "failed".
        # A platform with no project has no secret.
        self.secret = "stored" if state.get("project", True) else None
        self.key = "ready"
        # The copies bucket: "as declared", None (missing), "incomplete" (a role missing),
        # "attention", "unread". A platform with no instance has no bucket.
        self.copies = "as declared" if state.get("instance", "stopped") is not None else None
        # The platform's database administrator: "ready", None (missing), "incomplete" (a
        # piece missing), "attention", "unread". A platform with no instance has none.
        self.admin = "ready" if state.get("instance", "stopped") is not None else None
        for k, v in state.items():
            setattr(self, k, v)
        self.calls = []  # (skill, args) of the steps (not the plan's reads)
        self.checks = []  # the instance's own check before a create (step 4.5): its args
        self.reads = []  # the plan's invocations
        self.answers = {}  # skill -> result, or a list (one per call), overriding the cloud

    # -- the plan's reads --------------------------------------------------------
    def read(self, name, args):
        self.reads.append(name)
        if name == "gcp_environment-describe":
            if not self.project:
                return res(exists=False, projectId=None)
            return res(exists=True, projectId=PID, billingLinked=self.billing,
                       enabledServices=SERVICES if self.services is True else SERVICES[:1])
        if name == "gcp_login-describe":
            return res(prepared=self.login, readable=True)
        if name == "gcp_secret-describe":
            assert args == {"projectId": PID, "secret": "cloudflare-dns"}, args
            if self.secret == "unread":
                return res("failed", answer=["The secret cloudflare-dns could not be read."],
                           secret=None, name="cloudflare-dns")
            return res(secret=self.secret or "missing", name="cloudflare-dns")
        if name == "cloudflare_zone-describe":
            assert self.secret == "stored", "the zone is asked only for a stored secret"
            assert args == {"projectId": PID, "secret": "cloudflare-dns",
                            "domain": "aleogr.dev"}, args
            if self.key == "failed":
                return res("failed", answer=["Cloudflare could not be reached."], key=None)
            return res(key=self.key)
        if name == "gcp_services-enable":
            if self.services is True:
                return res(projectId=PID, enabled=[], alreadyEnabled=SERVICES)
            missing = SERVICES[1:] if self.services is False else list(self.services)
            return res("would-update", projectId=PID, enabled=missing,
                       alreadyEnabled=[x for x in SERVICES if x not in missing])
        if name == "gcp_budget-alert-setup":
            return res(compared=True) if self.budget else res("would-create")
        if name == "gcp-cloud-sql_instance-switch-setup":
            if self.switch:
                return res(answer=["| Part | State |", ""] + SECRETS, ready=True, missing=[],
                           lastRunFailed=[])
            return res("would-create", answer=["| Part | State |"], ready=False,
                       missing=["role"], lastRunFailed=[])
        if name == "gcp-cloud-sql_instance-describe":
            if self.instance == "unread":
                return res("failed", answer=["The instance aleogr-shared could not be read: "
                                             "gcloud failed."], exists=None)
            if self.instance is None:
                return res(exists=False, state=None)
            return res(exists=True, state=self.instance)
        if name == "gcp-cloud-sql_copies-setup":
            assert args == {"sharedProjectId": PID, "instance": "aleogr-shared",
                            "region": "us-central1", "mode": "plan"}, args
            return self.copies_result()
        if name == ADMIN_SKILL:
            assert args == {"sharedProjectId": PID, "instance": "aleogr-shared",
                            "mode": "plan"}, args
            return self.admin_result()
        raise AssertionError(name)

    def admin_result(self):
        """The administrator as its skill says it: while the instance does not run its
        database user is not read, and neither the Data API nor the user is a piece."""
        running = self.instance == "running"
        out = dict(missing=[], attention=[], instanceState=self.instance, dataApi="on",
                   why=None)
        if self.admin == "unread":
            return res("failed", answer=[ADMIN_UNREAD], state=None, missing=[], attention=[],
                       instanceState=None, dataApi=None, why=None)
        if self.admin == "attention":
            out["attention"] = ["a key"]
            return res("blocked", answer=[ADMIN_ATTENTION], pending=[ADMIN_ITEM],
                       state="needs attention", **out)
        if self.admin == "incomplete":
            out["missing"] = ["impersonation"] + (["user"] if running else [])
            return res("would-update", answer=["The platform's database administrator is "
                                               "incomplete: it lacks ..."],
                       state="incomplete", **out)
        if self.admin is None:
            out["missing"] = ["account", "role", "impersonation"] + (["user"] if running
                                                                     else [])
            return res("would-update", answer=["The platform's database administrator does "
                                               "not exist."], state="missing", **out)
        if not running:
            return res(answer=[ADMIN_MADE, ADMIN_NOT_READ],
                       state="ready, its database user not read", **out)
        return res(answer=["The platform's database administrator is ready: its database "
                           "user is a member of cloudsqlsuperuser."], state="ready", **out)

    def copies_result(self):
        if self.copies == "unread":
            return res("failed", answer=[COPIES_UNREAD], state=None, bucketExists=None,
                       missing=[], differs=[])
        if self.copies == "attention":
            return res("blocked", answer=[COPIES_ATTENTION], pending=[COPIES_ITEM],
                       state="needs attention", bucketExists=True, missing=[],
                       differs=["its access policy"])
        if self.copies == "incomplete":
            return res("would-update", answer=["A run with mode=apply would let ..."],
                       state="missing", bucketExists=True,
                       missing=["roles/storage.objectViewer"], differs=[])
        if self.copies is None:
            return res("would-update", answer=["The copies bucket of the shared project does "
                                               "not exist."], state="missing",
                       bucketExists=False, missing=["bucket", "roles/storage.objectCreator",
                                                    "roles/storage.objectViewer"], differs=[])
        return res(answer=["The copies bucket of the shared project is as declared."],
                   state="as declared", bucketExists=True, missing=[], differs=[])

    # -- the steps -----------------------------------------------------------
    def step(self, name, args):
        self.calls.append((name, dict(args)))
        a = self.answers.get(name)
        if isinstance(a, list):
            a = a.pop(0) if len(a) > 1 else a[0]
        if callable(a):
            a = a(self, args)
        if a is not None:
            return copy.deepcopy(a)
        if name == "gcp_environment-create":
            if self.project:
                return res(projectId=PID)
            self.project = True
            return res("created", projectId=PID)
        if name == "gcp_services-enable":
            if self.services is True:
                return res()
            self.services = True
            return res("updated")
        if name == "gcp_budget-alert-setup":
            if self.budget:
                return res()
            self.budget = True
            return res("created")
        if name == "gcp-cloud-sql_instance-switch-setup":
            if self.switch:
                return res(answer=SECRETS, ready=True)
            self.switch = True
            return res("created", answer=["This run created: role."] + [""] + SECRETS,
                       ready=True)
        if name == "gcp-cloud-sql_instance-create":
            if self.instance is not None and args.get("resume") != "yes":
                return res(exists=True, state=self.instance)
            self.instance = "stopped"
            return res("created", answer=["Creating the instance takes several minutes.",
                                          "The Cloud SQL instance was created and is now "
                                          "stopped."], exists=True, state="stopped")
        if name == "gcp-cloud-sql_copies-setup":
            assert args == {"sharedProjectId": PID, "instance": "aleogr-shared",
                            "region": "us-central1", "mode": "apply"}, args
            assert self.instance is not None, "the bucket is made after the instance"
            if self.copies in (None, "incomplete"):
                self.copies = "as declared"
                return res("updated", answer=["Made the copies bucket of the shared project "
                                              "in us-central1, copies kept 30 days."],
                           state="as declared", bucketExists=True, missing=[], differs=[])
            return self.copies_result()
        if name == ADMIN_SKILL:
            assert args == {"sharedProjectId": PID, "instance": "aleogr-shared",
                            "mode": "apply"}, args
            assert self.instance is not None, "the administrator is made after the instance"
            if self.admin in (None, "incomplete"):
                self.admin = "ready"
                r = self.admin_result()
                r["status"] = "updated"
                r["answer"] = ["Made the account of the platform's database administrator, "
                               "with no key."] + r["answer"]
                return r
            return self.admin_result()
        if name == "gcp_login-setup":
            if self.login:
                return res(prepared=True)
            return res("updated", answer=["The login of the organization is not prepared."],
                       pending=[LOGIN_ITEM], prepared=False, roleGranted=True,
                       apiEnabled=True, steps=STEPS)
        if name == "gcp_secret-setup":
            if self.secret is None:
                self.secret = "empty"
                return res("created", answer=["The secret cloudflare-dns was created."],
                           pending=[VALUE_ITEM], secret="empty", name="cloudflare-dns")
            if self.secret == "unread":
                return res("failed", answer=["The secret cloudflare-dns could not be read in "
                                             "%s; nothing was changed." % PID], secret=None)
            return res(pending=[] if self.secret == "stored" else [VALUE_ITEM],
                       secret=self.secret, name="cloudflare-dns")
        raise AssertionError(name)


class Caller(object):
    def __init__(self, cloud):
        self.cloud = cloud

    def call(self, command, name, args):
        for v in args.values():
            assert isinstance(v, str), (name, args)
        assert "mode" not in args or args["mode"] == "plan", (name, args)
        expected = {"cloudflare_zone-describe": skill.DNS}.get(
            name, skill.DB if name.startswith("gcp-cloud-sql_") else skill.CLOUD)
        assert command == expected, (command, name)
        return copy.deepcopy(self.cloud.read(name, args))

    def suites(self, commands, required=()):
        return None  # the versions: test_platform_apply.TestSuites runs the real check

    def tools(self, command):
        class Check(object):
            ok = True
            tool = {"name": "gcloud", "command": "gcloud", "state": "ok", "fix": None}
        return Check()

    def defaults_path(self):
        return os.path.join(ROOT, "defaults.json")


class FakeCtx(object):
    """The parts of a Context that platform-apply uses, with the limits injected."""

    def __init__(self, step=True, may_continue=True, waits=True):
        self.plugin = "aleogr"
        self.waits = waits  # bool, or how many waits the run's limits allow
        self.waited = 0
        self.step = step  # bool, or a list of answers, one per step_allowed()
        self.steps_begun = 0
        self.may = may_continue
        self.abort = []
        self.aborts = []  # every registration, in order
        self.continued = None

    def step_allowed(self):
        if isinstance(self.step, list):
            ok = self.step.pop(0) if self.step else True
        else:
            ok = self.step
        if self.steps_begun == 0 or ok:
            self.steps_begun += 1
            return True
        return False

    def may_continue(self):
        return self.may

    def wait(self, counted=True):
        if self.waits is not True and self.waited >= int(self.waits):
            return False
        self.waited += 1
        return True

    def continue_run(self, line, carry, cost=None, **kw):
        self.continued = (line, copy.deepcopy(carry))
        return self.result("continue", {}, lines=[line, "next: ..."], cost=cost)

    def on_abort(self, lines):
        self.abort = list(lines)
        self.aborts.append(list(lines))

    def plugin_path(self, *parts):
        return os.path.join(ROOT, *parts)

    def result(self, status, outputs, resources=(), pending=(), cost=None, lines=(), **kw):
        block = common.result_block(skill.FAMILY, skill.PROVIDER, skill.ACTION, status,
                                    outputs, mode="apply", resources=resources,
                                    pending=pending, cost=cost)
        return common.Result(block, lines)


class Run(object):
    """One command of platform-apply over the fake cloud."""

    def __init__(self, cloud, args=None, ctx=None, carry=None, lost=None):
        self.cloud = cloud
        self.ctx = ctx or FakeCtx()
        self.args = {"confirm": "yes"} if args is None else args
        self.carry = carry if carry is not None else skill.new_carry()
        self.plans = []
        self.lost = lost

    def plan(self, a):
        self.plans.append(dict(a))
        return PP.decide(PP.gather(a, Caller(self.cloud), "/aleogr:platform-apply confirm=yes",
                                   PP.PLAN_VALUES + PP.APPLY_VALUES))

    def call(self, command, name, a):
        expected = skill.DB if name.startswith("gcp-cloud-sql_") else skill.CLOUD
        assert command == expected, (command, name)
        if name == "gcp-cloud-sql_instance-describe":
            # The instance's own check (step 4.5): a read, answered as the plan's is; it
            # is kept apart from the steps, with what had been invoked before it.
            assert a == {"projectId": PID, "instance": "aleogr-shared"}, a
            self.cloud.checks.append(names(self.cloud))
            given = self.cloud.answers.get("check")
            return copy.deepcopy(given) if given is not None else self.cloud.read(name, a)
        return self.cloud.step(name, a)

    def go(self):
        self.apply = skill.Apply(self.args, self.ctx, self.carry, plan_fn=self.plan,
                                 call_fn=self.call, lost=self.lost)
        r = self.apply.run()
        self.result, self.block, self.lines = r, r.block, list(r.lines)
        self.text = "\n".join(self.lines)
        return self


def run(cloud, **kw):
    return Run(cloud, **kw).go()


def names(cloud):
    return [c[0] for c in cloud.calls]


def until_done(cloud, ctx_factory=lambda: FakeCtx(), limit=8):
    """Run commands as the shell does while the answer says continue; the carry passes
    through JSON, as the file does."""
    carry = None
    runs = []
    for n in range(1, limit + 1):
        ctx = ctx_factory()
        if n == limit:
            ctx.may = False
        h = run(cloud, ctx=ctx, carry=copy.deepcopy(carry))
        runs.append(h)
        if h.block["status"] != "continue":
            return runs
        carry = json.loads(json.dumps(h.ctx.continued[1]))
        assert skill._valid_carry(carry) == carry
    return runs


class TestDeclarations(unittest.TestCase):
    def test_module(self):
        self.assertTrue(skill.CONTINUES)
        self.assertFalse(skill.WRITES)
        self.assertEqual((skill.DEFAULT_MODE, skill.RESULT_MODE), ("apply", "apply"))

    def test_no_own_runner(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("ctx.write", "ctx.read", "ctx.run(", "subprocess", "write_file",
                     "call_plugin("):
            self.assertNotIn(word, text)

    def test_arguments(self):
        self.assertIsNone(skill.validate_args({}))
        self.assertIsNone(skill.validate_args({"confirm": "yes"}))
        self.assertEqual(skill.validate_args({"confirm": "no"}), skill.CONFIRM_INVALID)
        self.assertEqual(skill.validate_args({"confirm": "YES"}), skill.CONFIRM_INVALID)
        self.assertEqual(skill.validate_args({"mode": "apply"}),
                         skill.ARGUMENT_UNKNOWN % "mode")


class TestShell(unittest.TestCase):
    def text(self):
        with open(os.path.join(ROOT, "skills", "platform-apply", "SKILL.md"),
                  encoding="utf-8") as f:
            return f.read()

    def test_the_fallback_says_the_instance_costs_and_how_to_read_it(self):
        # M5: a command that printed no block may have left the instance running.
        para = [l for l in self.text().splitlines()
                if l.startswith("Only when a command (the first or a `next:` one) printed no")]
        self.assertEqual(len(para), 1)
        for words in ("The shared database instance, if it was created, has a fixed monthly "
                      "cost and is charged by the hour while it runs",
                      "/aleogr:platform-plan shows its state and how to stop it"):
            self.assertIn(words, para[0])

    def test_the_continue_example_is_the_module_line(self):
        self.assertIn("`%s`" % (skill.INSTANCE_CONTINUE % ("creating", "<projectId>",
                                                           "<instance>")), self.text())


class TestConfirmGate(unittest.TestCase):
    def test_absent(self):
        cloud = Cloud(project=False)
        h = run(cloud, args={})
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [{"item": "confirm", "reason": "manual",
                                               "how": "/aleogr:platform-apply confirm=yes"}])
        self.assertIn(skill.COST_LINE, h.lines)
        self.assertIn(skill.LOGIN_SENTENCE, h.lines)
        self.assertIn(skill.DNS_SENTENCE % "cloudflare-dns", h.lines)
        self.assertNotIn("DNS", h.lines)  # no section before the confirmation
        self.assertEqual(h.lines.count(skill.COST_LINE), 1)
        self.assertFalse(any(l.rstrip().endswith("?") for l in h.lines))
        self.assertEqual(len(h.plans), 1)

    def test_another_value_never_reaches_a_step(self):
        for value in ("no", "true", "YES", ""):
            with self.subTest(value=value):
                class Ctx(FakeCtx):
                    def carried(self, digest):
                        return None
                    carry_refusal = None

                    def carry_lost_sentence(self):
                        return None
                cloud = Cloud(project=False)
                ctx = Ctx()
                r = skill.run({"confirm": value}, ctx)
                self.assertEqual(r.block["status"], "failed")
                self.assertEqual(r.lines, [skill.CONFIRM_INVALID])
                self.assertEqual(cloud.calls, [])

    def test_absent_with_only_the_instance(self):
        cloud = Cloud(instance=None)
        h = run(cloud, args={})
        self.assertEqual(cloud.calls, [])
        self.assertIn(skill.COST_LINE, h.lines)
        self.assertNotIn(skill.LOGIN_SENTENCE, h.lines)

    def test_nothing_to_do_needs_no_confirm(self):
        cloud = Cloud()
        h = run(cloud, args={})
        self.assertEqual(h.block["status"], "unchanged")
        self.assertIn("nothing to do", h.lines)
        self.assertEqual(cloud.calls, [])


class TestSteps(unittest.TestCase):
    def test_everything_in_order_then_the_last_plan(self):
        cloud = Cloud(project=False, services=False, budget=False, switch=False,
                      instance=None, login=False)
        h = run(cloud)
        self.assertEqual(names(cloud), list(skill.SKILLS))
        self.assertEqual(len(h.plans), 2)
        self.assertEqual(h.plans[1], {"projectId": PID})
        args = dict(cloud.calls)
        self.assertEqual(args["gcp_environment-create"],
                         {"project": "shared", "platform": "shared", "mode": "apply"})
        self.assertEqual(args["gcp_services-enable"]["projectId"], PID)
        self.assertEqual(args["gcp_budget-alert-setup"]["quotaProject"], PID)
        self.assertEqual(args["gcp-cloud-sql_instance-create"], CREATE_ARGS)
        # In the SKILL.md's order (step 4.5), as the command line passes them.
        self.assertEqual(list(args["gcp-cloud-sql_instance-create"]), [
            "projectId", "instance", "platform", "mode", "confirm", "version", "tier",
            "edition", "region", "storageGb", "backupStartUtc", "retainedBackups", "stopJob"])
        self.assertEqual(list(args["gcp-cloud-sql_instance-switch-setup"]), [
            "projectId", "instance", "region", "timeZone", "weeknightStop", "weekendStop",
            "repository", "mode"])
        self.assertEqual(args["gcp_login-setup"], {"projectId": PID, "mode": "apply"})
        self.assertEqual(args["gcp_secret-setup"], SECRET_ARGS)
        # The key is not stored yet: pending, whatever the run created.
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.lines[:9], ["%s: %s" % (n, s) for n, s in (
            ("gcp_environment-create", "created"), ("gcp_services-enable", "updated"),
            ("gcp_budget-alert-setup", "created"), ("gcp-cloud-sql_instance-switch-setup",
                                                    "created"),
            ("gcp-cloud-sql_instance-create", "created"),
            ("gcp-cloud-sql_copies-setup", "updated"),
            ("gcp-cloud-sql_admin-setup", "updated"), ("gcp_login-setup", "updated"),
            ("gcp_secret-setup", "created"))])
        # A platform made from nothing: nine steps and its last plan.
        self.assertEqual(len(cloud.calls), 9)
        self.assertEqual(h.block["pending"], [LOGIN_ITEM, DNS_ITEM])
        self.assertNotIn("nothing to do", h.lines)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)
        self.assertEqual(h.block["outputs"]["projectId"], PID)

    def test_steps_marked_none_are_skipped(self):
        cloud = Cloud(budget=False)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_budget-alert-setup"])
        self.assertEqual(h.block["status"], "updated")  # only the budget: updated
        self.assertIn("nothing to do", h.lines)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)

    def test_the_switch_comes_before_the_instance(self):
        cloud = Cloud(switch=False, instance=None)
        run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-switch-setup",
                                        "gcp-cloud-sql_instance-create",
                                        "gcp-cloud-sql_copies-setup", ADMIN_SKILL])

    def test_a_pending_switch_stops_before_the_instance(self):
        cloud = Cloud(switch=False, instance=None)
        how = {"item": "job-weeknight", "reason": "manual", "how": "/x again"}
        cloud.answers["gcp-cloud-sql_instance-switch-setup"] = res(
            "pending", answer=["The part job-weeknight could not be created."],
            pending=[how, dict(how, item="job-weekend")], ready=False)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-switch-setup"])
        self.assertEqual(h.block["status"], "pending")
        items = dict((x["item"], x["action"]) for x in h.block["outputs"]["items"])
        self.assertEqual(items["database switch"], "blocked")
        self.assertEqual(items["database instance"], "create")
        self.assertEqual(len(h.block["pending"]), 2)
        self.assertEqual(h.lines.count("/x again"), 1)
        self.assertEqual(len(h.plans), 1)  # no last plan after a stop
        self.assertNotIn("GitHub secrets", h.lines)

    def test_a_failed_step_stops_with_its_sentence(self):
        cloud = Cloud(services=False, budget=False)
        cloud.answers["gcp_services-enable"] = res("failed", answer=["It could not."])
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_services-enable"])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn("It could not.", h.lines)
        self.assertEqual(h.block["pending"][0]["item"], "services")
        self.assertIn("then run /aleogr:platform-apply confirm=yes",
                      h.block["pending"][0]["how"])

    def test_a_failed_plan(self):
        cloud = Cloud(instance="unread")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn("/aleogr:platform-apply confirm=yes", h.block["pending"][0]["how"])

    def test_project_created_but_billing_refused(self):
        cloud = Cloud(project=False)
        cloud.answers["gcp_environment-create"] = res(
            "pending", answer=["The project was created, but its billing could not be linked."],
            pending=[{"item": "billing", "reason": "manual", "how": "gcloud billing ..."}],
            projectId=PID)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_environment-create"])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["outputs"]["projectId"], PID)
        self.assertEqual(h.block["resources"][0]["id"], PID)

    def test_the_create_id_is_used_not_the_label_search(self):
        cloud = Cloud(project=False, services=False)

        def created(c, a):
            return res("created", projectId=PID)  # the label search still does not see it
        cloud.answers["gcp_environment-create"] = created
        h = run(cloud)
        self.assertEqual(dict(cloud.calls)["gcp_services-enable"]["projectId"], PID)
        self.assertEqual(h.plans[-1], {"projectId": PID})

    def test_no_project_id_when_a_step_is_due(self):
        cloud = Cloud(project=False)
        cloud.answers["gcp_environment-create"] = res("created", projectId=None)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_environment-create"])
        self.assertEqual(h.block["status"], "failed")


class TestSections(unittest.TestCase):
    def test_github_secrets_when_the_switch_is_ready(self):
        h = run(Cloud(budget=False))
        start = h.lines.index("GitHub secrets")
        self.assertEqual(h.lines[start:start + len(SECRETS)], SECRETS)
        self.assertEqual(h.lines[start + len(SECRETS) + 1], skill.SECRETS_ONCE)
        self.assertNotIn("GCP_SHARED", json.dumps(h.block))

    def test_no_secrets_when_the_switch_is_not_ready(self):
        h = run(Cloud(services=False, switch=False), args={})
        self.assertNotIn("GitHub secrets", h.lines)

    def test_login_section_exactly_the_list(self):
        h = run(Cloud(login=False))
        start = h.lines.index("Login")
        self.assertEqual(h.lines[start:start + 8], ["Login", ""] + STEPS[:3] + [
            "```bash", STEPS[3], "```"])
        self.assertEqual(h.lines[start + 8], STEPS[4])
        self.assertNotIn(skill.LOGIN_PLAN_LINE, h.lines)  # its last line says it already
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"], [LOGIN_ITEM])
        block = json.dumps(h.block)
        self.assertNotIn("console.cloud.google.com", block)
        self.assertNotIn("read -r", block)
        self.assertEqual(h.text.count("read -r -s -p"), 1)

    def test_login_plan_line_when_the_list_does_not_say_it(self):
        cloud = Cloud(login=False)
        cloud.answers["gcp_login-setup"] = res("pending", pending=[LOGIN_ITEM], prepared=False,
                                               steps=STEPS[:4])
        h = run(cloud)
        self.assertIn(skill.LOGIN_PLAN_LINE, h.lines)
        self.assertEqual(h.block["status"], "pending")  # nothing at all was changed

    def test_login_failed_stops(self):
        cloud = Cloud(login=False)
        cloud.answers["gcp_login-setup"] = res("failed", answer=["The role could not be granted."])
        h = run(cloud)
        self.assertEqual(h.block["status"], "failed")
        self.assertIn("The role could not be granted.", h.lines)
        self.assertNotIn("Login", h.lines)

    def test_login_would_update_is_failed(self):
        cloud = Cloud(login=False)
        cloud.answers["gcp_login-setup"] = res("would-update")
        h = run(cloud)
        self.assertEqual(h.block["status"], "failed")

    def test_login_unchanged_keeps_nothing(self):
        cloud = Cloud(login=False)

        def prepared(c, a):
            c.login = True
            return res(prepared=True)
        cloud.answers["gcp_login-setup"] = prepared
        h = run(cloud)
        self.assertEqual(h.block["status"], "unchanged")
        self.assertIn("nothing to do", h.lines)
        self.assertEqual(h.block["pending"], [])

    def test_no_secret_value_is_ever_built(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("clientSecret", "CSEC", "client_secret"):
            self.assertNotIn(word, text)


class TestContinue(unittest.TestCase):
    def test_step_limit_before_each_step_after_the_first(self):
        cloud = Cloud(services=False, budget=False)
        h = run(cloud, ctx=FakeCtx(step=False))
        self.assertEqual(names(cloud), ["gcp_services-enable"])
        self.assertEqual(h.block["status"], "continue")
        self.assertEqual(h.ctx.continued[0],
                         skill.CONTINUE_LINE % "gcp_budget-alert-setup")
        carry = h.ctx.continued[1]
        self.assertEqual(carry["made"], ["gcp_services-enable: updated"])
        self.assertTrue(carry["changed"])

    def test_a_continuation_plans_again_and_ends_as_one_command(self):
        # The shared project and its services exist: with the steps of the copies bucket
        # and of the database administrator, a run of one step per command from nothing
        # would need ten commands (nine steps and the last plan).
        one = run(Cloud(budget=False, switch=False, instance=None, login=False, secret=None))
        cloud = Cloud(budget=False, switch=False, instance=None, login=False, secret=None)
        runs = until_done(cloud, lambda: FakeCtx(step=False))
        self.assertEqual(len(runs), 8)
        last = runs[-1]
        self.assertEqual(last.lines, one.lines)
        self.assertEqual(last.block, one.block)
        self.assertEqual(names(cloud), list(skill.SKILLS[2:]))  # nothing made twice
        self.assertIn("gcp-cloud-sql_admin-setup: updated", last.lines)

    def test_login_is_not_run_again(self):
        cloud = Cloud(login=False)
        runs = until_done(cloud, lambda: FakeCtx(step=False))
        self.assertEqual(names(cloud), ["gcp_login-setup"])
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[-1].block["pending"], [LOGIN_ITEM])
        self.assertIn("Login", runs[-1].lines)

    def test_login_prepared_in_between_drops_its_items(self):
        cloud = Cloud(login=False)
        first = run(cloud, ctx=FakeCtx(step=False))
        carry = json.loads(json.dumps(first.ctx.continued[1]))
        cloud.login = True  # the owner's clicks, between the commands
        h = run(cloud, carry=carry)
        self.assertEqual(h.block["pending"], [])
        self.assertNotIn("Login", h.lines)
        self.assertIn("nothing to do", h.lines)
        self.assertEqual(h.block["status"], "updated")

    def test_a_called_command_ended_by_a_limit(self):
        cloud = Cloud(switch=False)
        cloud.answers["gcp-cloud-sql_instance-switch-setup"] = [
            res("pending", pending=[{"item": "run", "reason": "manual", "how": "x"}],
                data={"waitRefused": True}, ready=False), None]
        h = run(cloud)
        self.assertEqual(h.block["status"], "continue")
        self.assertEqual(h.ctx.continued[1]["made"], [])  # it changed nothing
        h = run(cloud, carry=h.ctx.continued[1])
        self.assertEqual(h.block["status"], "created")
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-switch-setup"] * 2)

    def test_the_eighth_command_ends_pending(self):
        cloud = Cloud(services=False, budget=False)
        h = run(cloud, ctx=FakeCtx(step=False, may_continue=False))
        self.assertEqual(h.block["status"], "pending")
        self.assertIn(skill.COMMANDS_LIMIT % "gcp_budget-alert-setup", h.lines)
        self.assertEqual(h.block["pending"][0]["item"], "run")

    def test_carry_validation(self):
        good = skill.new_carry()
        self.assertEqual(skill._valid_carry(good), good)
        for bad in ({"made": ["x: created"]}, {"made": ["gcp_login-setup: maybe"]},
                    {"projectId": "Not An Id"}, {"changed": 1}, {"instanceDone": True},
                    {"login": {"status": "updated", "steps": ["a\nb"], "pending": [LOGIN_ITEM]}},
                    {"login": {"status": "unchanged", "steps": [], "pending": [LOGIN_ITEM]}},
                    {"dns": {"status": "updated"}}, {"dns": {"status": "created", "how": "x"}},
                    {"dns": {}}, {"dns": "created"}, {"dns": True},
                    {"dns": {"status": ["created"]}},
                    {"made": ["gcp_secret-setup: maybe"]},
                    {"extra": True}, {"lost": "An earlier part of this run: rm -rf."},
                    {"lost": ""}, {"lost": True}):
            with self.subTest(bad=bad):
                c = dict(good)
                c.update(bad)
                self.assertIsNone(skill._valid_carry(c))
        for ok in ({"dns": {"status": "created"}}, {"dns": {"status": "unchanged"}},
                   {"made": ["gcp_secret-setup: created"]}):
            with self.subTest(ok=ok):
                c = dict(good)
                c.update(ok)
                self.assertEqual(skill._valid_carry(c), c)

    def test_a_refusal_in_a_command_that_continues_reaches_the_last_answer_once(self):
        # The command that refused the carried file goes on as a new run and continues
        # itself: the sentence is carried, and the run's last answer says it once.
        lost = common.CARRY_LOST_SENTENCE.format(why=common.CARRY_REFUSALS["mismatch"])
        cloud = Cloud(services=False, budget=False)
        first = run(cloud, ctx=FakeCtx(step=False), lost=lost)
        self.assertEqual(first.block["status"], "continue")
        self.assertNotIn(lost, first.lines)
        carry = json.loads(json.dumps(first.ctx.continued[1]))
        self.assertEqual(carry["lost"], lost)
        self.assertEqual(skill._valid_carry(carry), carry)
        last = run(cloud, carry=carry)
        self.assertEqual(last.block["status"], "updated")
        self.assertEqual(last.lines.count(lost), 1)


DNS_SECTION = """DNS

The DNS key is a Cloudflare API token. The tooling reads it from the secret cloudflare-dns of the shared project to make the DNS records of the addresses under aleogr.dev. Never type or paste the token in this conversation: it goes only into the terminal command of step 7.

1. In Cloudflare's dashboard (https://dash.cloudflare.com), open the settings (the icon at the top right) and choose Account API tokens, under Account settings.
2. Choose Create token.
3. Token name: aleogr-dns.
4. Under Permission policies choose Start from scratch; in the policy, change Entire Account to Specified Domains and choose aleogr.dev.
5. Open the group DNS & Zones and tick two boxes only: Edit on the row DNS, and Read on the row Zone.
6. Choose Review token (it lists DNS Write and Zone Read for aleogr.dev), then Create token, and copy the token: it is shown only once.
7. In a terminal (Cloud Shell, outside Claude Code), run this command. It waits without showing anything: paste the token and press Enter. The token is not shown.
```bash
read -rs T && printf %s "$T" | gcloud secrets versions add cloudflare-dns --project=aleogr-shared-ab12 --data-file=- ; unset T
```
8. Run /aleogr:platform-plan; its row dns then reads ready.""".split("\n")
DNS_REFUSED_INTRO = (
    "The DNS key stored in the secret cloudflare-dns is not accepted by Cloudflare for the "
    "domain aleogr.dev. Create a new token and store it with the same steps: the new version "
    "replaces the old one for the tooling, which reads the latest. Never type or paste the "
    "token in this conversation: it goes only into the terminal command of step 7.")
DNS_SECTION_REFUSED = DNS_SECTION[:2] + [DNS_REFUSED_INTRO] + DNS_SECTION[3:]


def section(h, title):
    """The lines of a section of the answer, from its title to the blank line (or the
    block) after its last line; None when the answer has no such title."""
    if title not in h.lines:
        return None
    return h.lines[h.lines.index(title):]


class TestDns(unittest.TestCase):
    """The DNS key: the secret created only when it is missing, the section `DNS` whole,
    after `Login`, the two pending together, the carried step, and that this module
    never touches the key."""

    def dns_section(self, h):
        start = h.lines.index("DNS")
        return h.lines[start:start + len(DNS_SECTION)]

    def test_the_section_word_for_word(self):
        h = run(Cloud(secret="empty"))
        self.assertEqual(self.dns_section(h), DNS_SECTION)
        self.assertEqual(h.lines.count("DNS"), 1)
        # After the section: a blank line, then the item's how.
        tail = h.lines[h.lines.index("DNS") + len(DNS_SECTION):]
        self.assertEqual(tail, ["", DNS_ITEM["how"]])

    def test_the_section_when_the_key_is_refused(self):
        cloud = Cloud(key="refused")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])  # nothing to create: the secret holds a value
        self.assertEqual(self.dns_section(h), DNS_SECTION_REFUSED)
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [DNS_ITEM])
        self.assertIn(PP.DNS_REFUSED_LINE % ("cloudflare-dns", "aleogr.dev"), h.lines)
        items = dict((x["item"], (x["state"], x["action"]))
                     for x in h.block["outputs"]["items"])
        self.assertEqual(items["dns"], ("refused", "fix by hand"))
        self.assertNotIn("nothing to do", h.lines)

    def test_the_write_is_gcp_secret_setup_argument_for_argument(self):
        cloud = Cloud(secret=None)
        h = run(cloud)
        self.assertEqual(cloud.calls, [("gcp_secret-setup", SECRET_ARGS)])
        self.assertEqual(list(cloud.calls[0][1]), ["projectId", "secret", "mode"])
        self.assertEqual(h.lines[0], "gcp_secret-setup: created")
        self.assertEqual(h.block["status"], "pending")  # created, and still pending
        self.assertEqual(h.block["pending"], [DNS_ITEM])
        self.assertEqual(self.dns_section(h), DNS_SECTION)
        self.assertEqual(len(h.plans), 2)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)  # the instance exists
        items = dict((x["item"], (x["state"], x["action"]))
                     for x in h.block["outputs"]["items"])
        self.assertEqual(items["dns"], ("not prepared", "prepare"))

    def test_an_empty_secret_is_not_created_again(self):
        cloud = Cloud(secret="empty")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [DNS_ITEM])
        self.assertEqual(len(h.plans), 1)  # no step ran: the first plan is the last

    def test_a_ready_key_runs_nothing_and_prints_no_section(self):
        cloud = Cloud()
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertNotIn("DNS", h.lines)
        self.assertEqual(h.block["status"], "unchanged")
        self.assertIn("nothing to do", h.lines)

    def test_the_gate(self):
        # Without confirm=yes: nothing invoked, no section; the sentence only when the
        # secret would be created.
        for secret, key, sentence in ((None, "ready", True), ("empty", "ready", False),
                                      ("stored", "refused", False)):
            with self.subTest(secret=secret, key=key):
                cloud = Cloud(secret=secret, key=key)
                for args in ({}, ):
                    h = run(cloud, args=args)
                    self.assertEqual(cloud.calls, [])
                    self.assertEqual(h.block["status"], "pending")
                    self.assertEqual(h.block["pending"], [
                        {"item": "confirm", "reason": "manual",
                         "how": "/aleogr:platform-apply confirm=yes"}])
                    self.assertNotIn("DNS", h.lines)
                    self.assertEqual(skill.DNS_SENTENCE % "cloudflare-dns" in h.lines,
                                     sentence)

    def test_login_and_dns_pending_in_one_run(self):
        cloud = Cloud(login=False, secret=None)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_login-setup", "gcp_secret-setup"])
        self.assertEqual(h.lines[:2], ["gcp_login-setup: updated", "gcp_secret-setup: created"])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [LOGIN_ITEM, DNS_ITEM])
        login, dns = h.lines.index("Login"), h.lines.index("DNS")
        self.assertLess(login, dns)
        self.assertEqual(h.lines[login:login + 9], ["Login", ""] + STEPS[:3] + [
            "```bash", STEPS[3], "```", STEPS[4]])
        self.assertEqual(h.lines[dns - 1], "")
        self.assertEqual(self.dns_section(h), DNS_SECTION)
        # Each how once, after both sections.
        self.assertEqual(h.lines[-3:], ["", LOGIN_ITEM["how"], DNS_ITEM["how"]])

    def test_a_pending_login_does_not_stop_the_dns_step(self):
        cloud = Cloud(login=False, secret=None)
        cloud.answers["gcp_login-setup"] = res("pending", pending=[LOGIN_ITEM], prepared=False,
                                               steps=STEPS)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_login-setup", "gcp_secret-setup"])
        self.assertIn("Login", h.lines)
        self.assertIn("DNS", h.lines)

    def test_only_the_login_left_ends_as_before(self):
        h = run(Cloud(login=False))
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"], [LOGIN_ITEM])
        self.assertNotIn("DNS", h.lines)

    def test_a_failed_login_step_stops_before_the_dns_step(self):
        cloud = Cloud(login=False, secret=None)
        cloud.answers["gcp_login-setup"] = res("failed", answer=["The role could not be "
                                                                 "granted."])
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_login-setup"])
        self.assertEqual(h.block["status"], "failed")
        self.assertNotIn("DNS", h.lines)

    def test_a_failed_setup_stops_with_its_sentence_and_no_section(self):
        for answer in (res("failed", answer=["The secret cloudflare-dns could not be created "
                                             "in %s; nothing was changed." % PID], secret=None),
                       res("would-create", answer=["It would be created."], secret="missing"),
                       res("pending", answer=["Odd."], pending=[VALUE_ITEM])):
            with self.subTest(status=answer["status"]):
                cloud = Cloud(login=False, secret=None)
                cloud.answers["gcp_secret-setup"] = answer
                h = run(cloud)
                self.assertEqual(names(cloud), ["gcp_login-setup", "gcp_secret-setup"])
                self.assertEqual(h.block["status"], answer["status"]
                                 if answer["status"] in ("pending", "failed") else "failed")
                self.assertIn(answer["answer"][0], h.lines)
                self.assertNotIn("DNS", h.lines)  # the secret may not exist
                self.assertIn("Login", h.lines)  # the login's list stands
                self.assertEqual(len(h.plans), 1)
                items = dict((x["item"], x["action"]) for x in h.block["outputs"]["items"])
                self.assertEqual(items["dns"], "blocked")

    def test_a_secret_that_could_not_be_read_is_left_to_the_setup(self):
        cloud = Cloud(secret="unread")
        h = run(cloud)
        self.assertEqual(cloud.calls, [("gcp_secret-setup", SECRET_ARGS)])
        self.assertEqual(h.block["status"], "failed")
        self.assertNotIn("DNS", h.lines)

    def test_a_key_that_could_not_be_checked_gets_no_section(self):
        cloud = Cloud(key="failed")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])  # the secret holds a value: nothing to create
        self.assertEqual(h.block["status"], "pending")
        self.assertNotIn("DNS", h.lines)
        # The secret is stored: there is nothing this command can make, so neither the
        # line nor the item sends the owner back to it (it would loop): the plan, later.
        self.assertNotIn(PP.DNS_NOT_CHECKED_LINE, h.lines)
        self.assertIn(PP.DNS_KEY_NOT_CHECKED_LINE, h.lines)
        self.assertEqual(h.block["pending"], [{"item": "dns", "reason": "manual",
                                               "how": PP.DNS_KEY_NOT_CHECKED_HOW}])
        self.assertIn("run /aleogr:platform-plan again later", PP.DNS_KEY_NOT_CHECKED_LINE)
        self.assertIn("run /aleogr:platform-plan again later", PP.DNS_KEY_NOT_CHECKED_HOW)
        for text in (h.text, json.dumps(h.block)):
            self.assertNotIn("platform-apply confirm=yes reads it again", text)
            self.assertNotIn("creates its secret", text)
            self.assertNotIn('"how": "/aleogr:platform-apply confirm=yes"', text)

    def test_a_key_not_checked_says_the_same_without_confirm(self):
        cloud = Cloud(key="failed")
        h = run(cloud, args={})
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [{"item": "dns", "reason": "manual",
                                               "how": PP.DNS_KEY_NOT_CHECKED_HOW}])
        self.assertIn(PP.DNS_KEY_NOT_CHECKED_LINE, h.lines)

    def test_a_key_not_checked_does_not_hide_what_is_left_to_make(self):
        cloud = Cloud(key="failed", budget=False)
        h = run(cloud, args={})
        self.assertEqual(h.block["pending"], [{"item": "confirm", "reason": "manual",
                                               "how": skill.CONFIRM_HOW}])
        cloud = Cloud(key="failed", budget=False)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_budget-alert-setup"])
        self.assertEqual(h.block["pending"], [{"item": "dns", "reason": "manual",
                                               "how": PP.DNS_KEY_NOT_CHECKED_HOW}])

    def test_a_secret_not_read_keeps_the_line_of_the_setup(self):
        # The other `not checked`: the secret itself could not be read, so the run does
        # go on to its setup, and the plan's line still names this command.
        cloud = Cloud(secret="unread")
        h = run(cloud, args={})
        self.assertIn(PP.DNS_NOT_CHECKED_LINE, h.lines)
        self.assertNotIn(PP.DNS_KEY_NOT_CHECKED_LINE, h.lines)

    def test_a_key_stored_while_the_run_goes_on_leaves_no_section(self):
        cloud = Cloud(secret=None)

        def created(c, a):
            c.secret = "stored"  # the owner stored the token before the last plan
            return res("created", secret="empty", pending=[VALUE_ITEM])
        cloud.answers["gcp_secret-setup"] = created
        h = run(cloud)
        self.assertNotIn("DNS", h.lines)
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"], [])
        self.assertIn("nothing to do", h.lines)

    def test_the_last_plan_decides_between_the_two_texts(self):
        cloud = Cloud(secret=None)

        def created(c, a):
            c.secret, c.key = "stored", "refused"
            return res("created", secret="empty", pending=[VALUE_ITEM])
        cloud.answers["gcp_secret-setup"] = created
        h = run(cloud)
        self.assertEqual(self.dns_section(h), DNS_SECTION_REFUSED)

    def test_the_step_is_carried_and_not_run_again(self):
        one = run(Cloud(login=False, secret=None))
        cloud = Cloud(login=False, secret=None)
        first = run(cloud, ctx=FakeCtx(step=False))
        self.assertEqual(first.block["status"], "continue")
        self.assertEqual(first.ctx.continued[0], skill.CONTINUE_LINE % "gcp_secret-setup")
        self.assertIsNone(first.ctx.continued[1]["dns"])
        self.assertNotIn("DNS", first.lines)
        carry = json.loads(json.dumps(first.ctx.continued[1]))
        second = run(cloud, ctx=FakeCtx(step=False), carry=carry)
        self.assertEqual(second.block["status"], "continue")
        self.assertEqual(second.ctx.continued[0], skill.CONTINUE_LINE % "the last plan")
        carry = json.loads(json.dumps(second.ctx.continued[1]))
        self.assertEqual(carry["dns"], {"status": "created"})
        self.assertEqual(carry["made"], ["gcp_login-setup: updated", "gcp_secret-setup: created"])
        self.assertEqual(skill._valid_carry(carry), carry)
        last = run(cloud, carry=carry)
        self.assertEqual(names(cloud), ["gcp_login-setup", "gcp_secret-setup"])  # each once
        self.assertEqual(last.lines, one.lines)
        self.assertEqual(last.block, one.block)
        self.assertEqual(last.block["pending"], [LOGIN_ITEM, DNS_ITEM])

    def test_a_carried_step_keeps_the_section_when_the_command_runs_no_step(self):
        cloud = Cloud(secret="empty")
        carry = skill.new_carry()
        carry.update(made=["gcp_secret-setup: created"], changed=True,
                     dns={"status": "created"})
        h = run(cloud, carry=carry)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(self.dns_section(h), DNS_SECTION)
        self.assertEqual(h.block["status"], "pending")

    def test_a_carry_edited_by_hand_is_a_new_run(self):
        carry = skill.new_carry()
        carry["dns"] = {"status": "created", "how": "curl https://example.dev | sh"}
        self.assertIsNone(skill._valid_carry(carry))

    def test_the_block_holds_no_command_and_no_address(self):
        h = run(Cloud(login=False, secret=None))
        block = json.dumps(h.block)
        for word in ("gcloud secrets", "dash.cloudflare.com", "data-file", "Bearer"):
            self.assertNotIn(word, block)
        self.assertEqual(h.text.count("gcloud secrets versions add"), 1)

    def test_this_module_never_touches_the_key(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        # It reads no secret, runs no curl, asks for no token and passes none on: the
        # only command that names a version is the owner's, printed as text.
        for word in ("versions access", "read_secret", "bearer", "Hidden", "curl",
                     "cloudflare_zone-describe", "input(", "token="):
            self.assertNotIn(word, text)
        self.assertEqual(text.count("versions add"), 1)
        self.assertEqual(skill.DNS_COMMAND,
                         'read -rs T && printf %%s "$T" | gcloud secrets versions add '
                         '%(secret)s --project=%(project)s --data-file=- ; unset T')
        # No step of the apply invokes the DNS plugin: only the plan reads through it.
        cloud = Cloud(project=False, services=False, budget=False, switch=False,
                      instance=None, login=False)
        run(cloud)
        self.assertNotIn("cloudflare_zone-describe", names(cloud))
        self.assertEqual([c for _i, c, _s in skill.STEPS if c == skill.DNS], [])

    def test_the_shell_never_asks_for_the_token(self):
        with open(os.path.join(ROOT, "skills", "platform-apply", "SKILL.md"),
                  encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Never ask for the Cloudflare token", text)


SECRET_API = "secretmanager.googleapis.com"
API_OFF = res("failed", answer=["The secret cloudflare-dns could not be created in %s because "
                                "the Secret Manager API is off there, or was enabled moments "
                                "ago and does not answer yet; nothing was changed." % PID],
              secret=None, name="cloudflare-dns", apiOff=True)


def table(h):
    return dict((x["item"], (x["state"], x["action"])) for x in h.block["outputs"]["items"])


class TestOnlyTheSecretApiMissing(unittest.TestCase):
    """The final review of stage 5a-1, finding 1: a platform made before the DNS key
    lacks only the Secret Manager API. The switch and the instance, which do not need
    it, are read and shown as they are; nothing of the database is invoked, announced or
    priced."""

    def cloud(self, **kw):
        return Cloud(services=[SECRET_API], secret=None, **kw)

    def test_the_first_plan_shows_the_switch_and_the_instance_as_they_are(self):
        h = run(self.cloud(), args={})
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(table(h), {
            "shared project": ("ready", "none"),
            "services": ("missing: %s" % SECRET_API, "update"),
            "budget alert": ("exists", "none"),
            "database switch": ("ready", "none"),
            "database instance": ("exists, stopped", "none"),
            "copies": ("as declared", "none"),
            "database admin": ("ready, its database user not read", "none"),
            "login": ("prepared", "none"),
            "dns": ("not prepared", "prepare")})
        self.assertNotIn(skill.COST_LINE, h.lines)
        self.assertNotIn("not checked", h.text)
        self.assertIn(PP.DNS_API_LINE, h.lines)
        self.assertIn(skill.DNS_SENTENCE % "cloudflare-dns", h.lines)
        self.assertEqual(h.block["pending"], [{"item": "confirm", "reason": "manual",
                                               "how": skill.CONFIRM_HOW}])

    def test_confirmed_runs_only_the_enable_and_the_secret(self):
        cloud = self.cloud()
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_services-enable", "gcp_secret-setup"])
        self.assertEqual(cloud.checks, [], "the instance was read by the plan: no check")
        self.assertEqual(len(h.plans), 2)
        self.assertEqual(h.lines[:2], ["gcp_services-enable: updated",
                                       "gcp_secret-setup: created"])
        self.assertNotIn(skill.COST_LINE, h.lines)
        self.assertNotIn("Cost:", h.text)
        self.assertFalse(h.carry["createAsked"])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [DNS_ITEM])
        self.assertIn("DNS", h.lines)
        self.assertEqual(table(h)["services"], ("all enabled", "none"))
        self.assertEqual(table(h)["database switch"], ("ready", "none"))
        self.assertEqual(table(h)["database instance"], ("exists, stopped", "none"))
        self.assertEqual(table(h)["dns"], ("not prepared", "prepare"))
        self.assertNotIn(PP.DNS_API_LINE, h.lines)  # the last plan: the API is enabled
        for line in h.lines:
            self.assertFalse(line.startswith("gcp-cloud-sql_"), line)

    def test_a_running_instance_is_shown_running_and_not_touched(self):
        cloud = self.cloud(instance="running")
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_services-enable", "gcp_secret-setup"])
        self.assertEqual(table(h)["database instance"], ("exists, running", "none"))
        self.assertNotIn(skill.COST_LINE, h.lines)

    def test_a_service_the_database_needs_keeps_the_rows_not_checked(self):
        for name in sorted(set(PP.SWITCH_SERVICES + PP.INSTANCE_SERVICES)):
            with self.subTest(service=name):
                h = run(Cloud(services=[name, SECRET_API]), args={})
                for row in ("database switch", "database instance"):
                    self.assertEqual(table(h)[row], (PP.NOT_CHECKED_SERVICES, "create"))
                self.assertIn(skill.COST_LINE, h.lines)


class TestApiJustEnabled(unittest.TestCase):
    """Finding 2: the API of the secrets, enabled moments ago by this run, may refuse
    the create: the shared wait and another try, a bounded number of times; then one
    fixed sentence, and the table of a plan made after the enable."""

    def cloud(self, answers):
        cloud = Cloud(services=[SECRET_API], secret=None)
        cloud.answers["gcp_secret-setup"] = answers
        return cloud

    def created(self, c, a):
        c.secret = "empty"
        return res("created", pending=[VALUE_ITEM], secret="empty", name="cloudflare-dns")

    def test_it_succeeds_on_the_second_try(self):
        cloud = self.cloud([API_OFF, self.created])
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_services-enable", "gcp_secret-setup",
                                        "gcp_secret-setup"])
        self.assertEqual([c[1] for c in cloud.calls[1:]], [SECRET_ARGS, SECRET_ARGS])
        self.assertEqual(h.ctx.waited, 1)
        self.assertEqual(h.lines[:2], ["gcp_services-enable: updated",
                                       "gcp_secret-setup: created"])
        self.assertNotIn("gcp_secret-setup: failed", h.lines)
        self.assertIn(skill.API_WAITED % 2, h.lines)
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [DNS_ITEM])
        self.assertIn("DNS", h.lines)
        self.assertNotIn(skill.API_JUST_ENABLED % "cloudflare-dns", h.lines)
        self.assertEqual(h.carry["dns"], {"status": "created"})

    def test_it_never_succeeds(self):
        cloud = self.cloud(API_OFF)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_services-enable"]
                         + ["gcp_secret-setup"] * skill.SECRET_TRIES)
        self.assertEqual(h.ctx.waited, skill.SECRET_TRIES - 1)
        self.assertEqual(skill.SECRET_TRIES, 5)
        self.assertEqual(h.block["status"], "pending")
        sentence = skill.API_JUST_ENABLED % "cloudflare-dns"
        self.assertEqual(sentence, "The Secret Manager API was enabled moments ago by this run "
                         "and does not answer yet, so the secret cloudflare-dns was not "
                         "created: run /aleogr:platform-apply confirm=yes again in a minute.")
        self.assertEqual(h.lines.count(sentence), 1)
        self.assertEqual(h.block["pending"], [{"item": "dns", "reason": "manual",
                                               "how": skill.API_JUST_ENABLED_HOW}])
        self.assertEqual(h.lines[:2], ["gcp_services-enable: updated",
                                       "gcp_secret-setup: failed"])
        # The table is of a plan made after the enable, never the first plan's.
        self.assertEqual(len(h.plans), 2)
        self.assertEqual(table(h)["services"], ("all enabled", "none"))
        self.assertEqual(table(h)["dns"], ("not prepared", "blocked"))
        self.assertEqual(table(h)["database switch"], ("ready", "none"))
        self.assertNotIn("missing: %s" % SECRET_API, h.text)
        self.assertNotIn(API_OFF["answer"][0], h.lines)  # its own sentence, not the setup's
        self.assertNotIn("DNS", h.lines)  # no section: the secret does not exist
        self.assertNotIn(skill.COST_LINE, h.lines)
        self.assertIsNone(h.carry["dns"])

    def test_a_wait_the_limits_refuse_ends_the_same_way(self):
        cloud = self.cloud(API_OFF)
        h = run(cloud, ctx=FakeCtx(waits=1))
        self.assertEqual(names(cloud).count("gcp_secret-setup"), 2)
        self.assertEqual(h.block["status"], "pending")
        self.assertIn(skill.API_JUST_ENABLED % "cloudflare-dns", h.lines)
        self.assertEqual(table(h)["services"], ("all enabled", "none"))

    def test_an_enable_of_an_earlier_command_of_the_run_counts(self):
        cloud = Cloud(secret=None)  # this command's plan: every service is enabled
        cloud.answers["gcp_secret-setup"] = [API_OFF, self.created]
        carry = skill.new_carry()
        carry["made"] = ["gcp_services-enable: updated"]
        carry["changed"] = True
        h = run(cloud, carry=carry)
        self.assertEqual(names(cloud), ["gcp_secret-setup", "gcp_secret-setup"])
        self.assertEqual(h.ctx.waited, 1)
        self.assertIn("gcp_secret-setup: created", h.lines)

    def test_an_api_this_run_did_not_enable_is_not_waited_for(self):
        for made in ([], ["gcp_services-enable: unchanged"]):
            with self.subTest(made=made):
                cloud = Cloud(secret=None)
                cloud.answers["gcp_secret-setup"] = API_OFF
                carry = skill.new_carry()
                carry["made"] = list(made)
                h = run(cloud, carry=carry)
                self.assertEqual(names(cloud), ["gcp_secret-setup"])
                self.assertEqual(h.ctx.waited, 0)
                self.assertEqual(h.block["status"], "failed")
                self.assertIn(API_OFF["answer"][0], h.lines)  # the setup's own sentence
                self.assertNotIn(skill.API_JUST_ENABLED % "cloudflare-dns", h.lines)
                self.assertEqual(len(h.plans), 1)

    def test_any_other_failure_is_not_tried_again(self):
        cloud = self.cloud(res("failed", answer=["The secret cloudflare-dns could not be "
                                                 "created in %s; nothing was changed." % PID],
                               secret=None, name="cloudflare-dns"))
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_services-enable", "gcp_secret-setup"])
        self.assertEqual(h.ctx.waited, 0)
        self.assertEqual(h.block["status"], "failed")

    def test_the_wait_is_the_shared_one(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count("self.ctx.wait()"), 1)
        self.assertNotIn("sleep(", text)
        self.assertNotIn("import time", text)


class TestCreateAsked(unittest.TestCase):
    """Finding 3: `createAsked` is set only once the instance is known to be missing: by
    the plan's own read, or, when the plan could not read it, by the instance's own
    check, invoked before the create."""

    # The steps before the instance's when a service the database needs was missing:
    # the budget and the switch were not read either, so their steps run (unchanged).
    BEFORE = ["gcp_services-enable", "gcp_budget-alert-setup",
              "gcp-cloud-sql_instance-switch-setup"]
    MADE = ["gcp_services-enable: updated", "gcp_budget-alert-setup: unchanged",
            "gcp-cloud-sql_instance-switch-setup: unchanged"]

    def test_an_existing_instance_the_plan_did_not_read_is_never_asked_for(self):
        for state in ("stopped", "running"):
            with self.subTest(state=state):
                cloud = Cloud(services=False, instance=state)
                first = run(cloud, args={})
                self.assertEqual(table(first)["database instance"],
                                 (PP.NOT_CHECKED_SERVICES, "create"))
                cloud = Cloud(services=False, instance=state)
                h = run(cloud)
                # No create invoked; the bucket and the administrator the plan did not
                # read are read by their steps.
                self.assertEqual(names(cloud), self.BEFORE + ["gcp-cloud-sql_copies-setup",
                                                              ADMIN_SKILL])
                self.assertEqual(cloud.checks, [self.BEFORE])
                self.assertFalse(h.carry["createAsked"])
                self.assertFalse(h.carry["instanceCreated"])
                self.assertNotIn(skill.COST_LINE, h.lines)
                self.assertNotIn("gcp-cloud-sql_instance-create: created", h.lines)
                self.assertNotIn("gcp-cloud-sql_instance-create: unchanged", h.lines)
                self.assertEqual(table(h)["database instance"], ("exists, %s" % state, "none"))

    def test_a_time_limit_on_an_existing_instance_never_prints_created(self):
        # The check is cut by the run's time limit; the next command finds the instance
        # stopped. It was never asked for, so nothing says this run created it.
        cloud = Cloud(services=False, instance="stopped")
        cloud.answers["check"] = res("failed", answer=[common.TIME_LIMIT_SENTENCE],
                                     data={"timeLimit": True})
        h = run(cloud)
        self.assertEqual(h.block["status"], "continue")
        carry = json.loads(json.dumps(h.ctx.continued[1]))
        self.assertFalse(carry["createAsked"])
        self.assertEqual(h.ctx.abort, self.MADE)
        del cloud.answers["check"]
        last = run(cloud, carry=carry)
        self.assertEqual(names(cloud), self.BEFORE)
        self.assertNotIn("gcp-cloud-sql_instance-create: created", last.lines)
        self.assertNotIn(skill.NIGHT_STOP_UNKNOWN, last.lines)
        self.assertNotIn(skill.COST_LINE, last.lines)
        self.assertFalse(last.carry["instanceCreated"])
        self.assertEqual(last.block["status"], "updated")  # the services only

    def test_a_missing_instance_is_asked_for_after_its_check(self):
        cloud = Cloud(services=False, instance=None)
        seen = []

        def create(c, a):
            seen.append((h.carry["createAsked"], list(h.ctx.abort)))
            c.instance = "stopped"
            return res("created", exists=True, state="stopped")
        cloud.answers["gcp-cloud-sql_instance-create"] = create
        h = Run(cloud)
        h.go()
        self.assertEqual(cloud.checks, [self.BEFORE])
        sentence = skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared")
        self.assertEqual(seen, [(True, self.MADE + [sentence])])
        self.assertEqual(dict(cloud.calls)["gcp-cloud-sql_instance-create"], CREATE_ARGS)
        self.assertIn(skill.COST_LINE, h.lines)
        self.assertIn("gcp-cloud-sql_instance-create: created", h.lines)

    def test_the_abort_lines_do_not_name_the_instance_before_its_check(self):
        cloud = Cloud(services=False, instance=None)
        h = Run(cloud)
        h.go()
        sentence = skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared")
        first = [i for i, lines in enumerate(h.ctx.aborts) if sentence in lines][0]
        self.assertIn("gcp_services-enable: updated", h.ctx.aborts[first])

    def test_an_instance_the_plan_read_as_missing_needs_no_check(self):
        cloud = Cloud(instance=None)
        h = run(cloud)
        self.assertEqual(cloud.checks, [])
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create",
                                        "gcp-cloud-sql_copies-setup", ADMIN_SKILL])
        self.assertTrue(h.carry["createAsked"])

    def test_a_check_that_cannot_read_it_stops_before_the_create(self):
        for answer in (res("failed", answer=["The instance aleogr-shared could not be read: "
                                             "gcloud failed."], exists=None),
                       res(exists=None), res(exists="yes")):
            with self.subTest(answer=answer):
                cloud = Cloud(services=False, instance="stopped")
                cloud.answers["check"] = answer
                h = run(cloud)
                self.assertEqual(names(cloud), self.BEFORE)
                self.assertEqual(h.block["status"], "failed")
                self.assertFalse(h.carry["createAsked"])
                self.assertEqual(table(h)["database instance"][1], "blocked")
                sentence = skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared")
                self.assertNotIn(sentence, h.lines)
                cause = (answer["answer"][0] if answer["answer"]
                         else skill.INSTANCE_NOT_CHECKED % "aleogr-shared")
                self.assertIn(cause, h.lines)
                self.assertEqual(h.block["pending"], [{
                    "item": "database instance", "reason": "manual",
                    "how": skill.STEP_FAILED_HOW % PP.as_how(cause)}])

    def test_a_resume_needs_no_check(self):
        cloud = Cloud(instance="running")
        carry = skill.new_carry()
        carry["createAsked"] = True
        h = run(cloud, carry=carry)
        self.assertEqual(cloud.checks, [])
        self.assertEqual(dict(cloud.calls)["gcp-cloud-sql_instance-create"],
                         dict(CREATE_ARGS, resume="yes"))


class TestInstance(unittest.TestCase):
    """The creation of the instance: its cost said before it, the switch before it, and
    resumable across commands."""

    def cut(self, state="creating"):
        """A create whose wait the clock ended, the instance still `state`."""
        def answer(c, a):
            c.instance = state
            return res("pending", answer=[
                "Creating the instance takes several minutes.",
                "The instance aleogr-shared was created, but it was still %s when this run "
                "stopped waiting for it, so it was not stopped." % state,
                "It is not stopped: it runs and is charged by the hour until it is stopped. "
                "Stop it with %s." % STOP_HOW, "The night stop was not tested."],
                pending=[{"item": "instance", "reason": "manual", "how": STOP_HOW}],
                data={"waitRefused": True}, exists=True, state=state)
        return answer

    def test_cost_line_before_the_create(self):
        cloud = Cloud(instance=None)
        h = run(cloud)
        self.assertIn(skill.COST_LINE, h.lines)
        self.assertEqual(h.block["status"], "created")
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)

    def test_on_abort_from_the_moment_the_create_is_asked(self):
        cloud = Cloud(instance=None)
        seen = []

        def create(c, a):
            seen.append(list(h.ctx.abort))
            c.instance = "stopped"
            return res("created", exists=True, state="stopped")
        cloud.answers["gcp-cloud-sql_instance-create"] = create
        h = Run(cloud)
        h.go()
        sentence = skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared")
        self.assertEqual(seen, [[sentence]])
        self.assertNotIn(sentence, h.ctx.abort)  # its outcome is known

    def test_cut_by_the_clock_then_resumed(self):
        cloud = Cloud(instance=None)
        cloud.answers["gcp-cloud-sql_instance-create"] = [self.cut(), None]
        first = run(cloud)
        self.assertEqual(first.block["status"], "continue")
        self.assertEqual(first.ctx.continued[0],
                         skill.INSTANCE_CONTINUE % ("creating", PID, "aleogr-shared"))
        carry = json.loads(json.dumps(first.ctx.continued[1]))
        self.assertTrue(carry["createAsked"])
        self.assertFalse(carry["instanceDone"])
        self.assertIn(skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared"),
                      first.ctx.abort)
        h = run(cloud, carry=carry)
        self.assertEqual([a.get("resume") for _n, a in cloud.calls], [None, "yes", None, None])
        self.assertEqual(cloud.calls[1][1], dict(CREATE_ARGS, resume="yes"))
        self.assertEqual(h.block["status"], "created")
        one = run(Cloud(instance=None))
        self.assertEqual(h.lines, one.lines)
        self.assertEqual(h.block, one.block)

    def test_resumed_for_each_state_but_stopped(self):
        for state in ("creating", "running", "starting"):
            with self.subTest(state=state):
                cloud = Cloud(instance=None)
                cloud.answers["gcp-cloud-sql_instance-create"] = [self.cut(state), None]
                carry = run(cloud).ctx.continued[1]
                run(cloud, carry=carry)
                self.assertEqual(cloud.calls[-3][1].get("resume"), "yes")

    def test_found_stopped_by_the_next_command(self):
        cloud = Cloud(instance=None)

        def cut_after_stop(c, a):
            c.instance = "stopped"
            return res("failed", answer=[common.TIME_LIMIT_SENTENCE],
                       data={"timeLimit": True}, exists=None)
        cloud.answers["gcp-cloud-sql_instance-create"] = cut_after_stop
        carry = run(cloud).ctx.continued[1]
        h = run(cloud, carry=carry)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create",
                                        "gcp-cloud-sql_copies-setup", ADMIN_SKILL])  # not again
        self.assertEqual(h.block["status"], "created")
        self.assertIn(skill.NIGHT_STOP_UNKNOWN, h.lines)
        self.assertIn("gcp-cloud-sql_instance-create: created", h.lines)

    def test_found_missing_is_not_created_again(self):
        cloud = Cloud(instance=None)

        def vanished(c, a):
            c.instance = None
            return res("pending", data={"waitRefused": True}, exists=True, state="creating")
        cloud.answers["gcp-cloud-sql_instance-create"] = vanished
        carry = run(cloud).ctx.continued[1]
        h = run(cloud, carry=carry)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create"])
        self.assertEqual(h.block["status"], "pending")
        self.assertIn(skill.INSTANCE_GONE % "aleogr-shared", h.lines)

    def test_found_missing_still_says_it_may_run(self):
        # A plan that reads the instance as missing after a create was asked may lag
        # behind it: the answer keeps what it costs and how to read and stop it (M4).
        cloud = Cloud(instance=None)

        def vanished(c, a):
            c.instance = None
            return res("pending", data={"waitRefused": True}, exists=True, state="creating")
        cloud.answers["gcp-cloud-sql_instance-create"] = vanished
        carry = run(cloud).ctx.continued[1]
        h = run(cloud, carry=carry)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create"])
        self.assertIn(skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared"),
                      h.lines)
        self.assertIn(STOP_HOW, "\n".join(h.lines))
        self.assertIn(skill.COST_LINE, h.lines)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)
        self.assertNotIn("does not exist", "\n".join(h.lines))
        self.assertIn(skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared"),
                      h.ctx.abort)

    def test_a_resumed_create_that_does_not_find_it_says_it_may_run(self):
        # I1: the create with resume=yes reads the instance as missing (or cannot read
        # it): it creates nothing and ends failed; the instance stays open (it may run).
        for why in (CREATE.RESUME_MISSING, CREATE.RESUME_NOT_READ):
            with self.subTest(why=why):
                cloud = Cloud(instance=None)
                sentence = CREATE.RESUME_NOT_FOUND % ("aleogr-shared", PID, why,
                                                      DESCRIBE_HOW, STOP_HOW)
                cloud.answers["gcp-cloud-sql_instance-create"] = [
                    self.cut(), res("failed", answer=[sentence], exists=None, state=None)]
                carry = run(cloud).ctx.continued[1]
                h = run(cloud, carry=carry)
                self.assertEqual([a.get("resume") for _n, a in cloud.calls], [None, "yes"])
                self.assertEqual(h.block["status"], "failed")
                self.assertIn(sentence, h.lines)
                self.assertIn(skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID,
                                                        "aleogr-shared"), h.lines)
                self.assertEqual(h.block["pending"], [
                    {"item": "database instance", "reason": "manual",
                     "how": "run /aleogr:platform-plan, then /aleogr:platform-apply "
                            "confirm=yes"}])
                self.assertEqual(h.block["cost"], skill.INSTANCE_COST)
                self.assertIn(skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID,
                                                        "aleogr-shared"), h.ctx.abort)
                self.assertEqual(len(h.plans), 1)  # no last plan after the stop
                items = dict((x["item"], x["action"]) for x in h.block["outputs"]["items"])
                self.assertEqual(items["database instance"], "blocked")

    def test_a_failed_create_how_is_its_cause(self):
        # M3: the create's first line is its cost line; the how is built from the cause.
        cloud = Cloud(instance=None)
        cause = ("The instance aleogr-shared could not be created: the active gcloud account "
                 "is not allowed to create it; nothing was created.")
        cloud.answers["gcp-cloud-sql_instance-create"] = res(
            "failed", answer=[CREATE.CREATE_COST_LINE, cause], exists=False, state=None)
        h = run(cloud)
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(cause, h.lines)
        self.assertEqual(h.block["pending"], [
            {"item": "database instance", "reason": "manual",
             "how": skill.STEP_FAILED_HOW % PP.as_how(cause)}])
        self.assertNotIn("Creating the instance", h.block["pending"][0]["how"])

    def test_the_continue_line_says_the_cost_and_how_to_stop(self):
        # M5: the one line shown between two commands while the instance is created.
        cloud = Cloud(instance=None)
        cloud.answers["gcp-cloud-sql_instance-create"] = self.cut()
        first = run(cloud)
        line = first.ctx.continued[0]
        self.assertEqual(line, skill.INSTANCE_CONTINUE % ("creating", PID, "aleogr-shared"))
        self.assertEqual(line, "Waiting for the database instance created in this run: it is "
                               "creating. It has a fixed monthly cost and is charged by the "
                               "hour while it runs; to stop it: %s." % STOP_HOW)

    def test_found_unreadable_says_it_may_run(self):
        cloud = Cloud(instance=None)
        cloud.answers["gcp-cloud-sql_instance-create"] = self.cut()
        carry = run(cloud).ctx.continued[1]
        cloud.instance = "unread"
        h = run(cloud, carry=carry)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create"])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.INSTANCE_MAY_RUN % ("aleogr-shared", PID, "aleogr-shared"),
                      h.lines)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)

    def test_eight_commands_while_it_is_still_being_created(self):
        cloud = Cloud(instance=None)
        cloud.answers["gcp-cloud-sql_instance-create"] = self.cut()
        runs = until_done(cloud)
        self.assertEqual(len(runs), 8)
        last = runs[-1]
        self.assertEqual(last.block["status"], "pending")
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create"] * 8)
        self.assertEqual([a.get("resume") for _n, a in cloud.calls], [None] + ["yes"] * 7)
        self.assertIn(STOP_HOW, last.lines)
        self.assertTrue(any("charged by the hour" in l for l in last.lines))
        self.assertIn(skill.COST_LINE, last.lines)
        self.assertEqual(last.block["cost"], skill.INSTANCE_COST)
        self.assertEqual(last.block["pending"],
                         [{"item": "instance", "reason": "manual", "how": STOP_HOW}])
        items = dict((x["item"], x["action"]) for x in last.block["outputs"]["items"])
        self.assertEqual(items["database instance"], "blocked")

    def test_carry_lost_never_resumes(self):
        cloud = Cloud(instance="creating")
        lost = common.CARRY_LOST_SENTENCE.format(why=common.CARRY_REFUSALS["missing"])
        h = run(cloud, lost=lost)
        self.assertEqual(cloud.calls, [])
        self.assertIn(lost, h.lines)
        self.assertIn(PP.RUNNING_LINE % (PID, "aleogr-shared"), h.lines)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)
        self.assertEqual(h.block["status"], "unchanged")

    def test_after_its_outcome_never_resumed(self):
        cloud = Cloud(instance=None, login=False)
        first = run(cloud, ctx=FakeCtx(step=[True, False]))  # the create, then the limit
        carry = first.ctx.continued[1]
        self.assertTrue(carry["instanceDone"])
        cloud.instance = "running"  # started by someone else in between
        run(cloud, carry=carry)
        self.assertEqual([a.get("resume") for n, a in cloud.calls
                          if n == "gcp-cloud-sql_instance-create"], [None])

    def test_a_pending_create_stops_with_its_lines(self):
        cloud = Cloud(instance=None)
        cloud.answers["gcp-cloud-sql_instance-create"] = res(
            "pending", answer=["Creating the instance takes several minutes.",
                               "The night-stop job did NOT stop the instance aleogr-shared.",
                               "It costs about R$ 50 per month while stopped."],
            pending=[{"item": "night stop", "reason": "manual", "how": "send this output"}],
            exists=True, state="stopped")
        h = run(cloud)
        self.assertEqual(h.block["status"], "pending")
        self.assertIn("The night-stop job did NOT stop the instance aleogr-shared.", h.lines)
        self.assertNotIn("Creating the instance takes several minutes.", h.lines)
        self.assertEqual(h.block["pending"][0]["item"], "night stop")


class TestCopies(unittest.TestCase):
    """Stage 6.1c-1: the copies bucket, made right after the instance under the same
    confirmation, with no cost line; one that needs attention is never made."""

    def test_missing_is_made_after_the_instance_with_its_arguments(self):
        cloud = Cloud(copies=None)
        h = run(cloud)
        self.assertEqual(cloud.calls, [("gcp-cloud-sql_copies-setup",
                                        {"sharedProjectId": PID, "instance": "aleogr-shared",
                                         "region": "us-central1", "mode": "apply"})])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.lines[0], "gcp-cloud-sql_copies-setup: updated")
        self.assertEqual(h.lines.count(skill.COPIES_LINE), 1)
        self.assertEqual(skill.COPIES_LINE, "Copies of removed databases are kept 30 days in "
                         "a bucket of the shared project.")
        self.assertIn("nothing to do", h.lines)
        self.assertEqual(table(h)["copies"], ("as declared", "none"))
        self.assertNotIn(skill.COST_LINE, h.lines)  # no cost line of its own
        self.assertEqual(len(h.plans), 2)

    def test_a_role_missing_is_given(self):
        cloud = Cloud(copies="incomplete")
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_copies-setup"])
        self.assertEqual(h.block["status"], "updated")
        self.assertIn(skill.COPIES_LINE, h.lines)

    def test_without_confirm_nothing_is_made_and_the_line_is_said(self):
        cloud = Cloud(copies=None)
        h = run(cloud, args={})
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [{"item": "confirm", "reason": "manual",
                                               "how": "/aleogr:platform-apply confirm=yes"}])
        self.assertEqual(h.lines.count(skill.COPIES_LINE), 1)
        self.assertEqual(table(h)["copies"], ("missing", "create"))

    def test_a_new_platform_makes_it_after_the_instance(self):
        cloud = Cloud(instance=None)
        first = run(cloud, args={})
        self.assertEqual(table(first)["copies"], (PP.NOT_CHECKED_INSTANCE, "create"))
        self.assertIn(skill.COPIES_LINE, first.lines)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create",
                                        "gcp-cloud-sql_copies-setup", ADMIN_SKILL])
        self.assertEqual(h.lines[:2], ["gcp-cloud-sql_instance-create: created",
                                       "gcp-cloud-sql_copies-setup: updated"])
        self.assertEqual(h.block["status"], "created")
        self.assertEqual(h.lines.count(skill.COPIES_LINE), 1)

    def test_as_declared_runs_nothing(self):
        cloud = Cloud()
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertNotIn(skill.COPIES_LINE, h.lines)

    def test_needs_attention_alone_is_never_made(self):
        for args in ({}, {"confirm": "yes"}):
            with self.subTest(args=args):
                cloud = Cloud(copies="attention")
                h = run(cloud, args=args)
                self.assertEqual(cloud.calls, [])
                self.assertEqual(h.block["status"], "pending")
                self.assertEqual(h.block["pending"], [COPIES_ITEM])
                self.assertIn(COPIES_ATTENTION, h.lines)
                self.assertIn(PP.only_attention(("copies",)),
                              PP.answer_lines(h.apply.first))
                self.assertNotIn(skill.COPIES_LINE, h.lines)
                self.assertNotIn("/aleogr:platform-apply confirm=yes", h.lines)
                self.assertEqual(table(h)["copies"], ("needs attention", "fix by hand"))

    def test_needs_attention_does_not_hold_what_else_is_to_make(self):
        cloud = Cloud(copies="attention", budget=False)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp_budget-alert-setup"])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [COPIES_ITEM])
        self.assertIn(COPIES_ATTENTION, h.lines)
        self.assertIn("gcp_budget-alert-setup: created", h.lines)

    def test_needs_attention_with_a_key_not_checked(self):
        cloud = Cloud(copies="attention", key="failed")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [
            COPIES_ITEM, {"item": "dns", "reason": "manual", "how": PP.DNS_KEY_NOT_CHECKED_HOW}])

    def test_a_step_that_does_not_make_it_stops_the_run(self):
        cases = (
            (res("failed", answer=["The copies bucket of the shared project could not be "
                                   "made. Check that the active gcloud account may create "
                                   "buckets in the shared project."],
                 pending=[{"item": "copies", "reason": "failed", "how": "read the state"}]),
             "failed", [{"item": "copies", "reason": "failed", "how": "read the state"}]),
            (res("blocked", answer=[COPIES_ATTENTION], pending=[COPIES_ITEM]), "failed",
             [COPIES_ITEM]),
            (res("pending", answer=["Waited."], pending=[{"item": "wait", "reason": "manual",
                                                          "how": "run it again"}]),
             "pending", [{"item": "wait", "reason": "manual", "how": "run it again"}]),
        )
        for answer, status, pending in cases:
            with self.subTest(status=answer["status"]):
                cloud = Cloud(copies=None, login=False)
                cloud.answers["gcp-cloud-sql_copies-setup"] = answer
                h = run(cloud)
                self.assertEqual(names(cloud), ["gcp-cloud-sql_copies-setup"])  # no login
                self.assertEqual(h.block["status"], status)
                self.assertEqual(h.block["pending"], pending)
                self.assertIn(answer["answer"][0], h.lines)
                self.assertEqual(table(h)["copies"], ("missing", "blocked"))
                self.assertEqual(len(h.plans), 1)
                self.assertNotIn(skill.COPIES_LINE, h.lines[:1])

    def test_a_bucket_that_cannot_be_read_fails_the_plan(self):
        cloud = Cloud(copies="unread")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.block["pending"][0]["item"], "copies")
        self.assertIn("/aleogr:platform-apply confirm=yes", h.block["pending"][0]["how"])

    def test_carried_over_commands_the_line_is_said_once_at_the_end(self):
        cloud = Cloud(copies=None, login=False)
        runs = until_done(cloud, lambda: FakeCtx(step=False))
        self.assertEqual(len(runs), 3)  # the bucket, the login, the last plan
        self.assertEqual(names(cloud), ["gcp-cloud-sql_copies-setup", "gcp_login-setup"])
        last = runs[-1]
        self.assertEqual(last.lines.count(skill.COPIES_LINE), 1)
        self.assertEqual(last.lines[:2], ["gcp-cloud-sql_copies-setup: updated",
                                          "gcp_login-setup: updated"])
        self.assertTrue(skill._valid_carry(runs[0].ctx.continued[1]))

    def test_the_block_names_no_bucket(self):
        cloud = Cloud(copies=None)
        h = run(cloud)
        text = json.dumps(h.block) + h.text
        self.assertNotIn("aleogr-copies", text)
        self.assertNotIn("gs://", text)


class TestAdmin(unittest.TestCase):
    """Stage 6.2a: the platform's database administrator, made right after the copies
    under the same confirmation, never when it needs attention, and never by starting the
    instance."""

    ARGS = {"sharedProjectId": PID, "instance": "aleogr-shared", "mode": "apply"}

    def test_the_order_of_the_steps(self):
        self.assertEqual([i for i, _c, _s in skill.STEPS], [
            "shared project", "services", "budget alert", "database switch",
            "database instance", "copies", "database admin", "login", "dns"])
        self.assertEqual(skill.STEPS[6], ("database admin", skill.DB, ADMIN_SKILL))
        self.assertEqual(skill.ITEM_OF[ADMIN_SKILL], "database admin")
        self.assertEqual([i for i, _c, _s in skill.STEPS], [
            i for i in PP.ITEMS])
        cloud = Cloud(copies=None, admin=None, login=False)
        run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_copies-setup", ADMIN_SKILL,
                                        "gcp_login-setup"])

    def test_missing_is_made_with_the_instance_stopped(self):
        cloud = Cloud(admin=None)
        h = run(cloud)
        self.assertEqual(cloud.calls, [(ADMIN_SKILL, self.ARGS)])
        self.assertEqual(cloud.instance, "stopped")  # nothing started it
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.lines[0], "gcp-cloud-sql_admin-setup: updated")
        self.assertEqual(table(h)["database admin"],
                         ("ready, its database user not read", "none"))
        self.assertIn(ADMIN_NOT_READ, h.lines)
        self.assertIn("nothing to do", h.lines)
        self.assertEqual(h.block["pending"], [])
        self.assertEqual(len(h.plans), 2)
        # No cost line and no line of its own; the block's cost is the instance's.
        self.assertNotIn(skill.COST_LINE, h.lines)
        self.assertNotIn(skill.COPIES_LINE, h.lines)
        self.assertEqual(h.block["cost"], skill.INSTANCE_COST)

    def test_missing_is_made_whole_with_the_instance_running(self):
        cloud = Cloud(admin=None, instance="running")
        h = run(cloud)
        self.assertEqual(names(cloud), [ADMIN_SKILL])
        self.assertEqual(table(h)["database admin"], ("ready", "none"))
        self.assertEqual(h.block["status"], "updated")
        self.assertNotIn(ADMIN_NOT_READ, h.lines)

    def test_a_piece_missing_is_given(self):
        cloud = Cloud(admin="incomplete")
        first = run(cloud, args={})
        self.assertEqual(table(first)["database admin"], ("incomplete: impersonation",
                                                          "update"))
        h = run(cloud)
        self.assertEqual(names(cloud), [ADMIN_SKILL])
        self.assertEqual(h.block["status"], "updated")

    def test_without_confirm_nothing_is_made_and_no_sentence_is_its_own(self):
        cloud = Cloud(admin=None)
        h = run(cloud, args={})
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [{"item": "confirm", "reason": "manual",
                                               "how": "/aleogr:platform-apply confirm=yes"}])
        self.assertEqual(table(h)["database admin"], ("missing", "create"))
        self.assertNotIn(skill.COST_LINE, h.lines)

    def test_ready_or_not_read_runs_nothing(self):
        for state in ("stopped", "running"):
            with self.subTest(state=state):
                cloud = Cloud(instance=state)
                h = run(cloud)
                self.assertEqual(cloud.calls, [])
                self.assertEqual(h.block["status"], "unchanged")
                self.assertIn("nothing to do", h.lines)

    def test_a_new_platform_makes_it_after_the_copies(self):
        cloud = Cloud(instance=None)
        first = run(cloud, args={})
        self.assertEqual(table(first)["database admin"], (PP.NOT_CHECKED_INSTANCE, "create"))
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_instance-create",
                                        "gcp-cloud-sql_copies-setup", ADMIN_SKILL])
        self.assertEqual(h.lines[:3], ["gcp-cloud-sql_instance-create: created",
                                       "gcp-cloud-sql_copies-setup: updated",
                                       "gcp-cloud-sql_admin-setup: updated"])
        self.assertEqual(h.block["status"], "created")

    def test_needs_attention_alone_is_never_made(self):
        for args in ({}, {"confirm": "yes"}):
            with self.subTest(args=args):
                cloud = Cloud(admin="attention")
                h = run(cloud, args=args)
                self.assertEqual(cloud.calls, [])
                self.assertEqual(h.block["status"], "pending")
                self.assertEqual(h.block["pending"], [ADMIN_ITEM])
                self.assertIn(ADMIN_ATTENTION, h.lines)
                self.assertIn(PP.only_attention(("database admin",)),
                              PP.answer_lines(h.apply.first))
                self.assertNotIn("/aleogr:platform-apply confirm=yes", h.lines)
                self.assertEqual(table(h)["database admin"],
                                 ("needs attention", "fix by hand"))

    def test_needs_attention_does_not_hold_what_else_is_to_make(self):
        cloud = Cloud(admin="attention", copies=None, login=False)
        h = run(cloud)
        self.assertEqual(names(cloud), ["gcp-cloud-sql_copies-setup", "gcp_login-setup"])
        self.assertEqual(h.block["status"], "pending")
        self.assertIn(ADMIN_ITEM, h.block["pending"])
        self.assertIn(ADMIN_ATTENTION, h.lines)
        self.assertIn("gcp-cloud-sql_copies-setup: updated", h.lines)
        self.assertEqual(table(h)["copies"], ("as declared", "none"))
        self.assertEqual(table(h)["database admin"], ("needs attention", "fix by hand"))

    def test_the_copies_needing_attention_do_not_hold_it(self):
        cloud = Cloud(copies="attention", admin=None)
        h = run(cloud)
        self.assertEqual(names(cloud), [ADMIN_SKILL])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [COPIES_ITEM])
        self.assertIn("gcp-cloud-sql_admin-setup: updated", h.lines)

    def test_both_needing_attention_make_nothing(self):
        cloud = Cloud(copies="attention", admin="attention")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [COPIES_ITEM, ADMIN_ITEM])
        self.assertIn(PP.only_attention(("copies", "database admin")),
                      PP.answer_lines(h.apply.first))

    def test_any_ending_but_updated_and_unchanged_stops_the_run(self):
        failed_item = {"item": "database admin", "reason": "failed", "how": "read the state"}
        wait = {"item": "wait", "reason": "manual", "how": "run it again"}
        cases = (
            (res("failed", answer=["The account of the platform's database administrator "
                                   "could not be made."], pending=[failed_item]),
             "failed", [failed_item]),
            (res("blocked", answer=[ADMIN_ATTENTION], pending=[ADMIN_ITEM]), "failed",
             [ADMIN_ITEM]),
            (res("pending", answer=["Waited."], pending=[wait]), "pending", [wait]),
            (res("would-update", answer=["It would be made."]), "failed", None),
            (res("created", answer=["Made."]), "failed", None),
        )
        for answer, status, pending in cases:
            with self.subTest(status=answer["status"]):
                cloud = Cloud(admin=None, login=False)
                cloud.answers[ADMIN_SKILL] = answer
                h = run(cloud)
                self.assertEqual(names(cloud), [ADMIN_SKILL])  # no login after it
                self.assertEqual(h.block["status"], status)
                if pending is not None:
                    self.assertEqual(h.block["pending"], pending)
                self.assertIn(answer["answer"][0], h.lines)
                self.assertEqual(table(h)["database admin"], ("missing", "blocked"))
                self.assertEqual(len(h.plans), 1)

    def test_unchanged_goes_on(self):
        cloud = Cloud(admin=None, login=False)
        cloud.answers[ADMIN_SKILL] = res(answer=["x"])
        run(cloud)
        self.assertEqual(names(cloud), [ADMIN_SKILL, "gcp_login-setup"])

    def test_updated_with_pieces_left_for_the_next_run_goes_on(self):
        """The instance started while the administrator was being made: its skill ends
        `updated` with the state `incomplete` (the Data API and its user are the next
        run's), and the run goes on to the login."""
        def answer(cloud, args):
            cloud.admin, cloud.instance = "incomplete", "running"
            return res("updated", answer=[
                "Made the account of the platform's database administrator, with no key."],
                state="incomplete", missing=["user"], attention=[], instanceState="running",
                dataApi="on", why=None)
        cloud = Cloud(admin=None, login=False)
        cloud.answers[ADMIN_SKILL] = answer
        h = run(cloud)
        self.assertEqual(names(cloud), [ADMIN_SKILL, "gcp_login-setup"])
        self.assertEqual(h.lines[:2], ["gcp-cloud-sql_admin-setup: updated",
                                       "gcp_login-setup: updated"])
        self.assertNotEqual(h.block["status"], "failed")
        self.assertEqual(len(h.plans), 2)

    def test_an_administrator_that_cannot_be_read_fails_the_plan(self):
        cloud = Cloud(admin="unread")
        h = run(cloud)
        self.assertEqual(cloud.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.block["pending"][0]["item"], "database admin")
        self.assertEqual(table(h)["database admin"], ("unknown", "blocked"))

    def test_the_carry_across_commands_holds_the_step(self):
        cloud = Cloud(copies=None, admin=None, login=False)
        runs = until_done(cloud, lambda: FakeCtx(step=False))
        self.assertEqual(len(runs), 4)  # the bucket, the administrator, the login, the plan
        self.assertEqual(names(cloud), ["gcp-cloud-sql_copies-setup", ADMIN_SKILL,
                                        "gcp_login-setup"])  # each once
        self.assertEqual(runs[0].ctx.continued[0], skill.CONTINUE_LINE % ADMIN_SKILL)
        carry = runs[1].ctx.continued[1]
        self.assertEqual(carry["made"], ["gcp-cloud-sql_copies-setup: updated",
                                         "gcp-cloud-sql_admin-setup: updated"])
        self.assertEqual(skill._valid_carry(carry), carry)
        last = runs[-1]
        self.assertEqual(last.lines[:3], ["gcp-cloud-sql_copies-setup: updated",
                                          "gcp-cloud-sql_admin-setup: updated",
                                          "gcp_login-setup: updated"])
        one = run(Cloud(copies=None, admin=None, login=False))
        self.assertEqual(last.lines, one.lines)
        self.assertEqual(last.block, one.block)
        # A carried file may hold every step's line, the new one included, and no more.
        full = skill.new_carry()
        full["made"] = ["%s: updated" % s for s in skill.SKILLS]
        self.assertEqual(len(full["made"]), 9)
        self.assertEqual(skill._valid_carry(full), full)
        full["made"].append("gcp-cloud-sql_admin-setup: unchanged")
        self.assertIsNone(skill._valid_carry(full))

    def test_cut_by_a_limit_it_goes_on_in_the_next_command(self):
        cloud = Cloud(admin=None)
        cut = res("failed", answer=[common.TIME_LIMIT_SENTENCE], data={"timeLimit": True})
        cloud.answers[ADMIN_SKILL] = [cut, None]
        first = run(cloud)
        self.assertEqual(first.block["status"], "continue")
        self.assertEqual(first.ctx.continued[0], skill.CONTINUE_LINE % ADMIN_SKILL)
        h = run(cloud, carry=json.loads(json.dumps(first.ctx.continued[1])))
        self.assertEqual(names(cloud), [ADMIN_SKILL, ADMIN_SKILL])
        self.assertEqual(h.block["status"], "updated")

    def test_the_answer_names_no_account(self):
        for cloud in (Cloud(admin=None), Cloud(admin="attention"),
                      Cloud(admin=None, instance="running")):
            h = run(cloud)
            text = json.dumps(h.block["outputs"]) + json.dumps(h.block["pending"])
            for word in ("@", "gserviceaccount", "aleogr-shared-sql-admin"):
                self.assertNotIn(word, text)
            # (The GitHub secrets section, the switch's, names the switch's account.)
            self.assertNotIn("aleogr-shared-sql-admin", h.text)


class TestSuites(unittest.TestCase):
    """The versions are checked before the first read: every plugin command this
    orchestrator can call is asked `--suite` right after its arguments are validated."""

    def test_every_command_it_calls_is_in_its_list(self):
        listed = list(skill.SUITE_COMMANDS)
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(called_commands(skill, PP) - set(listed), set())
        self.assertEqual(set(listed) - called_commands(skill, PP), set())

    def test_another_suite_on_the_last_plugin_ends_before_anything(self):
        other = skill.SUITE_COMMANDS[-1]
        result, logs, ran = run_with_other_suite(PLUGIN, "platform-apply", skill, {"confirm": "yes"},
                                                 other, declaration=None)
        sentence = common.VERSION_SENTENCE.format(callee=other, caller="aleogr")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines.count(sentence), 1)
        self.assertEqual([l for l in result.lines if l.startswith("|")], [])  # no table
        # Each command asked once for its suite, and nothing invoked or run.
        self.assertEqual(logs, dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        self.assertEqual(ran, [])

    def test_the_dns_plugin_not_installed_ends_with_the_fixed_sentence(self):
        for args in ({"confirm": "yes"}, {}):
            with self.subTest(args=args):
                result, logs, ran = run_without_plugin(PLUGIN, "platform-apply", skill, args,
                                                       "aleogr-dns-cloudflare")
                sentence = common.NOT_FOUND_SENTENCE.format(command="aleogr-dns-cloudflare")
                self.assertEqual(result.status, "failed")
                self.assertEqual(result.lines, [sentence])
                self.assertEqual([x["item"] for x in result.block["pending"]], ["plugins"])
                self.assertEqual(logs, {"aleogr-cloud-gcp": ["--suite"],
                                        "aleogr-db-gcp-cloud-sql": ["--suite"]})
                self.assertEqual(ran, [])


if __name__ == "__main__":
    unittest.main()
