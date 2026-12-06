"""Unit tests of platform-plan: each item's states and actions, the steps a prerequisite
skips, the steps that stop the plan, the lines under the table, the status, and that the
plan only reads (the read-only runner and `--read-only` calls only).

gather() is given a Caller that answers each invocation from canned result objects and
records it, and a tools-check that is ok; no command runs. The scenarios platform-plan-*
cover the rest in the direct mode.
"""

import copy
import os
import re
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402
from helpers import called_commands, run_with_other_suite, run_without_plugin  # noqa: E402

PLUGIN = "aleogr"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "platform-plan")

PID = "aleogr-shared-ab12"
SERVICES = ["cloudresourcemanager.googleapis.com", "billingbudgets.googleapis.com",
            "sqladmin.googleapis.com", "cloudscheduler.googleapis.com", "iam.googleapis.com",
            "iamcredentials.googleapis.com", "sts.googleapis.com",
            "secretmanager.googleapis.com"]
SECRETS = ["", "GitHub secrets", "", "GCP_SHARED_PROJECT_ID: %s" % PID,
           "GCP_SHARED_WIF_PROVIDER: projects/1/locations/global/workloadIdentityPools/github/"
           "providers/aleogr", "GCP_SHARED_SWITCH_ACCOUNT: a@%s.iam.gserviceaccount.com" % PID,
           "", "Paste them in the repository on GitHub: Settings, Secrets and variables, "
           "Actions, New repository secret."]


def res(status="unchanged", answer=(), pending=(), **outputs):
    return {"status": status, "outputs": outputs, "answer": list(answer),
            "pending": list(pending)}


EXISTS = res(exists=True, projectId=PID, billingLinked=True, enabledServices=SERVICES)
MISSING = res(exists=False, projectId=None)
ALL_ENABLED = res(projectId=PID, enabled=[], alreadyEnabled=SERVICES)
SWITCH_READY = res(answer=["| Part | State |", "This plan changed nothing."] + SECRETS,
                   ready=True, missing=[], lastRunFailed=[])
STOPPED = res(exists=True, state="stopped")
PREPARED = res(prepared=True, readable=True, organization=True)
STORED = res(secret="stored", name="cloudflare-dns")
KEY_READY = res(answer=["The DNS key is stored and Cloudflare accepts it for the zone "
                        "aleogr.dev."], key="ready")
DNS_ARGS = {"projectId": PID, "secret": "cloudflare-dns", "domain": "aleogr.dev"}
COPIES_READY = res(answer=["The copies bucket of the shared project is as declared: the "
                           "instance aleogr-shared writes a copy in it and reads it back, and "
                           "a copy is kept 30 days."],
                   state="as declared", bucketExists=True, missing=[], differs=[])
ADMIN_MADE_LINE = ("The platform's database administrator is made: its account, its role to "
                   "log in and the right of the account that runs this tooling to act as it.")
ADMIN_NOT_READ_LINE = ("The administrator's database user was not read: the shared instance "
                       "is stopped.")
# The administrator as gcp-cloud-sql_admin-setup reads it made, the instance stopped.
ADMIN_STOPPED = res(answer=[ADMIN_MADE_LINE, ADMIN_NOT_READ_LINE],
                    state="ready, its database user not read", missing=[], attention=[],
                    instanceState="stopped", dataApi="on", why=None)

# The same, its database user read (no line of it goes under the table): the default.
ADMIN_READY = res(answer=["The platform's database administrator is ready: its database user "
                          "is a member of cloudsqlsuperuser."],
                  state="ready", missing=[], attention=[], instanceState="running",
                  dataApi="on", why=None)


def answers(**over):
    a = {"gcp_environment-describe": EXISTS, "gcp_login-describe": PREPARED,
         "gcp_secret-describe": STORED, "cloudflare_zone-describe": KEY_READY,
         "gcp_services-enable": ALL_ENABLED,
         "gcp_budget-alert-setup": res(compared=True),
         "gcp-cloud-sql_instance-switch-setup": SWITCH_READY,
         "gcp-cloud-sql_instance-describe": STOPPED,
         "gcp-cloud-sql_copies-setup": COPIES_READY,
         "gcp-cloud-sql_admin-setup": ADMIN_READY}
    a.update(over)
    return a


class FakeCheck(object):
    def __init__(self, state="ok"):
        self.tool = {"name": "gcloud", "command": "gcloud", "state": state,
                     "fix": None if state == "ok" else "gcloud auth login"}

    @property
    def ok(self):
        return self.tool["state"] == "ok"


class FakeCaller(object):
    def __init__(self, answers, tool="ok", defaults=None):
        self.answers = answers
        self.calls = []
        self.tool = tool
        self.path = defaults or os.path.join(ROOT, "defaults.json")

    def call(self, command, name, args):
        for v in args.values():
            assert isinstance(v, str), (name, args)
        self.calls.append((command, name, dict(args)))
        return copy.deepcopy(self.answers[name])

    absent = None  # the failure of a required command that is not installed

    def suites(self, commands, required=()):
        assert self.calls == [], self.calls  # the versions, before the first read
        self.suites_asked = (list(commands), list(required))
        return self.absent

    def tools(self, command):
        self.calls.append(("tools-check", command, {}))
        return FakeCheck(self.tool)

    def defaults_path(self):
        return self.path


def plan(args=None, **kw):
    caller = FakeCaller(answers(**{k: v for k, v in kw.items() if k not in ("tool",)}),
                        tool=kw.get("tool", "ok"))
    p = skill.decide(skill.gather(args or {}, caller))
    return p, caller


def names(caller):
    return [c[1] for c in caller.calls]


def rows(p):
    return dict((i, (s, a)) for i, s, a in p.items)


class TestOrderAndArguments(unittest.TestCase):
    def test_the_steps_in_order(self):
        p, c = plan()
        self.assertEqual(names(c), ["gcloud", "gcp_environment-describe", "gcp_login-describe",
                                    "gcp_secret-describe", "cloudflare_zone-describe",
                                    "gcp_services-enable", "gcp_budget-alert-setup",
                                    "gcp-cloud-sql_instance-switch-setup",
                                    "gcp-cloud-sql_instance-describe",
                                    "gcp-cloud-sql_copies-setup",
                                    "gcp-cloud-sql_admin-setup"])
        self.assertEqual([i for i, _s, _a in p.items], list(skill.ITEMS))
        self.assertEqual(p.status, "unchanged")
        self.assertEqual(skill.last_line(p), "nothing to do")
        args = dict((n, a) for _c, n, a in c.calls)
        self.assertEqual(args["gcp_environment-describe"],
                         {"project": "shared", "platform": "shared"})
        self.assertEqual(args["gcp_services-enable"],
                         {"projectId": PID, "services": ",".join(SERVICES), "mode": "plan"})
        self.assertEqual(args["gcp_budget-alert-setup"],
                         {"displayName": "aleogr", "amount": "100", "currency": "BRL",
                          "thresholds": "0.5,0.9,1.0", "quotaProject": PID, "mode": "plan"})
        self.assertEqual(args["gcp-cloud-sql_instance-switch-setup"],
                         {"projectId": PID, "instance": "aleogr-shared", "region": "us-central1",
                          "timeZone": "America/Sao_Paulo", "weeknightStop": "30 22 * * 0-4",
                          "weekendStop": "0 4 * * 6,0", "repository": "aleogr/aleogr",
                          "mode": "plan"})
        self.assertEqual(args["gcp-cloud-sql_instance-describe"],
                         {"projectId": PID, "instance": "aleogr-shared"})
        self.assertEqual(args["gcp_login-describe"], {"projectId": PID})
        self.assertEqual(args["gcp_secret-describe"],
                         {"projectId": PID, "secret": "cloudflare-dns"})
        self.assertEqual(args["cloudflare_zone-describe"], DNS_ARGS)
        self.assertEqual([cmd for cmd, n, _a in c.calls if n == "cloudflare_zone-describe"],
                         ["aleogr-dns-cloudflare"])
        self.assertEqual(c.suites_asked, (list(skill.SUITE_COMMANDS),
                                          ["aleogr-dns-cloudflare"]))

    def test_project_id_given(self):
        p, c = plan({"projectId": PID})
        self.assertEqual(c.calls[1][2], {"projectId": PID})

    def test_arguments_checked_before_any_command(self):
        for args in ({"projectId": "Bad_Id"}, {"projectId": "ab-"}, {"projectId": "a1234"},
                     {"other": "x"}):
            with self.subTest(args=args):
                p, c = plan(args)
                self.assertEqual(p.status, "failed")
                self.assertEqual(c.calls, [])
                self.assertEqual(p.items, [])

    def test_provider_not_gcp_runs_nothing(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "defaults.json")
        with open(path, "w") as f:
            f.write('{"cloud": {"provider": "aws"}}')
        caller = FakeCaller(answers(), defaults=path)
        p = skill.decide(skill.gather({}, caller))
        self.assertEqual((p.status, caller.calls), ("failed", []))
        self.assertEqual(skill.answer_lines(p), [skill.ONLY_GCP])
        os.remove(path)
        os.rmdir(folder)

    def test_tools_check_failed(self):
        p, c = plan(tool="not-authenticated")
        self.assertEqual(names(c), ["gcloud"])
        self.assertEqual(p.status, "failed")
        self.assertEqual(p.pending, [{"item": "gcloud", "reason": "manual",
                                      "how": "gcloud auth login"}])


class TestItems(unittest.TestCase):
    def test_project_missing(self):
        p, c = plan(**{"gcp_environment-describe": MISSING})
        self.assertEqual(names(c), ["gcloud", "gcp_environment-describe"])
        self.assertEqual(p.status, "would-create")
        r = rows(p)
        self.assertEqual(r["shared project"], ("missing", "create"))
        for name in ("services", "budget alert", "database switch", "database instance"):
            self.assertEqual(r[name], (skill.NOT_CHECKED_PROJECT, "create"))
        self.assertEqual(r["login"], (skill.NOT_CHECKED_PROJECT, "prepare"))
        self.assertEqual(r["dns"], (skill.NOT_CHECKED_PROJECT, "prepare"))
        self.assertEqual((p.outputs["projectId"], p.resources), (None, []))
        self.assertIn(skill.COST_LINE, skill.lines_under(p))

    def test_billing_not_linked_skips_the_budget(self):
        env = res(exists=True, projectId=PID, billingLinked=False, enabledServices=SERVICES)
        p, c = plan(**{"gcp_environment-describe": env})
        self.assertNotIn("gcp_budget-alert-setup", names(c))
        r = rows(p)
        self.assertEqual(r["shared project"], ("billing not linked", "update"))
        self.assertEqual(r["budget alert"], (skill.NOT_CHECKED_SERVICES, "create"))
        self.assertEqual(p.status, "would-update")

    def test_budget_api_not_enabled_skips_the_budget_only(self):
        # The Budget API is needed by the budget alert alone: the switch and the
        # instance, which do not call it, are read and shown as they are.
        svc = res("would-update", projectId=PID, enabled=["billingbudgets.googleapis.com"],
                  alreadyEnabled=SERVICES[:1])
        p, c = plan(**{"gcp_services-enable": svc})
        self.assertNotIn("gcp_budget-alert-setup", names(c))
        self.assertEqual(names(c)[-4:], ["gcp-cloud-sql_instance-switch-setup",
                                         "gcp-cloud-sql_instance-describe",
                                         "gcp-cloud-sql_copies-setup",
                                         "gcp-cloud-sql_admin-setup"])
        r = rows(p)
        self.assertEqual(r["services"], ("missing: billingbudgets.googleapis.com", "update"))
        self.assertEqual(r["budget alert"], (skill.NOT_CHECKED_SERVICES, "create"))
        self.assertEqual(r["database switch"], ("ready", "none"))
        self.assertEqual(r["database instance"], ("exists, stopped", "none"))
        self.assertNotIn(skill.COST_LINE, skill.lines_under(p))

    def test_budget_checked_when_its_api_is_enabled_but_another_is_not(self):
        svc = res("would-update", projectId=PID, enabled=["sts.googleapis.com"],
                  alreadyEnabled=SERVICES[:-1])
        p, c = plan(**{"gcp_services-enable": svc})
        self.assertIn("gcp_budget-alert-setup", names(c))
        self.assertNotIn("gcp-cloud-sql_instance-switch-setup", names(c))

    def test_budget_states(self):
        cases = ((res("would-create"), ("missing", "create")),
                 (res("would-update", compared=True, differs=["amount 50 -> 100", "x"]),
                  ("differs: amount 50 -> 100; x", "update")),
                 (res(compared=True), ("exists", "none")),
                 (res(compared=False), ("exists, not compared", "none")))
        for result, row in cases:
            with self.subTest(row=row):
                p, _ = plan(**{"gcp_budget-alert-setup": result})
                self.assertEqual(rows(p)["budget alert"], row)

    def test_switch_states(self):
        cases = ((res("would-create", ready=False, missing=["role"]), ("missing", "create")),
                 (res("would-update", ready=False, missing=["job-weekend"]),
                  ("incomplete: job-weekend", "update")))
        for result, row in cases:
            with self.subTest(row=row):
                p, c = plan(**{"gcp-cloud-sql_instance-switch-setup": result})
                self.assertEqual(rows(p)["database switch"], row)
                self.assertIn("gcp-cloud-sql_instance-describe", names(c))

    def test_switch_pending_stops_before_the_instance(self):
        how = {"item": "provider", "reason": "manual", "how": "fix the provider by hand"}
        sw = res("pending", answer=["| Part | State |"], pending=[how], ready=False,
                 missing=["provider"])
        p, c = plan(**{"gcp-cloud-sql_instance-switch-setup": sw})
        self.assertNotIn("gcp-cloud-sql_instance-describe", names(c))
        self.assertEqual(p.status, "failed")
        r = rows(p)
        self.assertEqual(r["database switch"], ("incomplete: provider", "blocked"))
        self.assertEqual(r["database instance"], (skill.NOT_CHECKED_SWITCH, "blocked"))
        self.assertEqual(r["login"], ("prepared", "none"))  # read before
        self.assertEqual(p.pending, [how])
        self.assertEqual(p.outputs["projectId"], PID)
        self.assertEqual(len(p.resources), 1)

    def test_a_failed_step_stops_and_nothing_later_is_guessed(self):
        failed = res("failed", answer=["It could not be read."])
        for name, item_name, later in (
                ("gcp_services-enable", "services", "gcp_budget-alert-setup"),
                ("gcp_budget-alert-setup", "budget alert", "gcp-cloud-sql_instance-switch-setup"),
                ("gcp-cloud-sql_instance-switch-setup", "database switch",
                 "gcp-cloud-sql_instance-describe")):
            with self.subTest(name=name):
                p, c = plan(**{name: failed})
                self.assertNotIn(later, names(c))
                self.assertEqual(p.status, "failed")
                self.assertEqual(rows(p)[item_name], ("unknown", "blocked"))
                self.assertEqual([x[0] for x in p.items[-2:]], ["login", "dns"])
                self.assertEqual(p.pending[0]["item"], item_name)
                self.assertIn("It could not be read", p.pending[0]["how"])
        p, c = plan(**{"gcp-cloud-sql_instance-describe": failed})
        self.assertEqual(rows(p)["database instance"], ("unknown", "blocked"))
        p, c = plan(**{"gcp_environment-describe": failed})
        self.assertEqual(names(c), ["gcloud", "gcp_environment-describe"])
        self.assertEqual(p.items, [("shared project", "unknown", "blocked")])

    def test_instance_states(self):
        for state in ("stopped", "running", "starting", "creating"):
            with self.subTest(state=state):
                p, _ = plan(**{"gcp-cloud-sql_instance-describe": res(exists=True,
                                                                        state=state)})
                self.assertEqual(rows(p)["database instance"], ("exists, %s" % state, "none"))
                running = skill.RUNNING_LINE % (PID, "aleogr-shared")
                self.assertEqual(running in skill.lines_under(p), state != "stopped")
                # A running instance is never a difference.
                self.assertEqual(p.status, "unchanged")
        p, _ = plan(**{"gcp-cloud-sql_instance-describe": res(exists=False)})
        self.assertEqual(rows(p)["database instance"], ("missing", "create"))
        self.assertIn(skill.COST_LINE, skill.lines_under(p))

    def test_login_states(self):
        cases = ((PREPARED, ("prepared", "none")),
                 (res(prepared=False, readable=False), ("not prepared", "prepare")),
                 (res(prepared=False, readable=True), ("not prepared", "prepare")),
                 (res("failed", answer=["x"]), ("not checked", "prepare")))
        for result, row in cases:
            with self.subTest(row=row):
                p, _ = plan(**{"gcp_login-describe": result})
                self.assertEqual(rows(p)["login"], row)
                # An unknown login is never none: the plan is not unchanged.
                self.assertEqual(p.status, "unchanged" if row[1] == "none" else "would-update")
                self.assertEqual(skill.LOGIN_NOT_CHECKED_LINE in skill.lines_under(p),
                                 row[0] == "not checked")

    def test_last_runs_failed(self):
        sw = res(answer=SECRETS, ready=True, missing=[], lastRunFailed=["job-weeknight"])
        p, _ = plan(**{"gcp-cloud-sql_instance-switch-setup": sw})
        self.assertIn(skill.LAST_RUN_LINE % "aleogr-shared-stop-weeknight", skill.lines_under(p))
        self.assertEqual(p.status, "unchanged")

    def test_last_line(self):
        p, _ = plan(**{"gcp_login-describe": res(prepared=False)})
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes prepares the login as far as a command can.")
        p, _ = plan(**{"gcp_environment-describe": MISSING})
        self.assertEqual(skill.last_line(p), "9 items need changes: /aleogr:platform-apply "
                         "confirm=yes creates them and prepares the login and the DNS key as "
                         "far as a command can.")

    def test_block_holds_no_organization_or_client(self):
        p, _ = plan()
        text = repr(p.outputs) + repr(p.resources) + repr(p.pending)
        self.assertNotIn("organization", text)
        self.assertNotIn("GCP_SHARED", text)

    def test_secrets_section(self):
        self.assertEqual(skill.switch_secrets(SWITCH_READY), SECRETS[1:])
        self.assertIsNone(skill.switch_secrets(res(answer=["x"])))

    def test_version_mismatch_ends_with_its_sentence(self):
        class Caller(FakeCaller):
            def call(self, command, name, args):
                if name == "gcp_services-enable":
                    raise common.PluginVersion({"answer": ["The plugin x is not the same."]})
                return FakeCaller.call(self, command, name, args)
        c = Caller(answers())
        p = skill.decide(skill.gather({}, c))
        self.assertEqual((p.status, p.items), ("failed", []))
        self.assertEqual(skill.answer_lines(p), ["The plugin x is not the same."])


SECRET_API = "secretmanager.googleapis.com"


def missing(*names):
    return res("would-update", projectId=PID, enabled=list(names),
               alreadyEnabled=[x for x in SERVICES if x not in names])


class TestServicesTheDatabaseNeeds(unittest.TestCase):
    """The final review of stage 5a-1, finding 1: the rows of the switch and of the
    instance wait only for the services they need."""

    def test_the_mapping(self):
        self.assertEqual(skill.SWITCH_SERVICES, (
            "cloudresourcemanager.googleapis.com", "iam.googleapis.com",
            "iamcredentials.googleapis.com", "sts.googleapis.com",
            "cloudscheduler.googleapis.com"))
        self.assertEqual(skill.INSTANCE_SERVICES, ("sqladmin.googleapis.com",
                                                   "cloudscheduler.googleapis.com"))
        needed = set(skill.SWITCH_SERVICES + skill.INSTANCE_SERVICES)
        # Of the shared project's services, only these two hold neither row.
        self.assertEqual(set(SERVICES) - needed, {skill.BUDGET_API, SECRET_API})
        self.assertEqual(needed - set(SERVICES), set())

    def test_the_services_come_from_what_the_two_skills_call(self):
        # Each API of the mapping is one a command of its skill reaches (the word of
        # gcloud that calls it), so the mapping is not wider than the code.
        folder = os.path.join(os.path.dirname(ROOT), "aleogr-db-gcp-cloud-sql", "scripts",
                              "skills")
        words = {"cloudresourcemanager.googleapis.com": '"projects", "get-iam-policy"',
                 "iam.googleapis.com": '"iam", "service-accounts"',
                 "cloudscheduler.googleapis.com": '"scheduler", "jobs"',
                 "sts.googleapis.com": '"workload-identity-pools"',
                 "iamcredentials.googleapis.com": '"workload-identity-pools"'}
        with open(os.path.join(folder, "gcp_cloud_sql_instance_switch_setup.py"),
                  encoding="utf-8") as f:
            switch = f.read()
        for name in skill.SWITCH_SERVICES:
            self.assertIn(words[name], switch, name)
        with open(os.path.join(folder, "gcp_cloud_sql_instance_create.py"),
                  encoding="utf-8") as f:
            create = f.read()
        self.assertIn('"sql", "instances"', create)
        self.assertIn('"scheduler", "jobs", "run"', create)

    def test_only_the_secret_api_missing_reads_both_rows(self):
        p, c = plan(**{"gcp_services-enable": missing(SECRET_API),
                       "gcp_secret-describe": res(secret="missing")})
        self.assertEqual(names(c)[-4:], ["gcp-cloud-sql_instance-switch-setup",
                                         "gcp-cloud-sql_instance-describe",
                                         "gcp-cloud-sql_copies-setup",
                                         "gcp-cloud-sql_admin-setup"])
        self.assertEqual(rows(p), {
            "shared project": ("ready", "none"),
            "services": ("missing: %s" % SECRET_API, "update"),
            "budget alert": ("exists", "none"),
            "database switch": ("ready", "none"),
            "database instance": ("exists, stopped", "none"),
            "copies": ("as declared", "none"),
            "database admin": ("ready", "none"),
            "login": ("prepared", "none"),
            "dns": ("not prepared", "prepare")})
        under = skill.lines_under(p)
        self.assertNotIn(skill.COST_LINE, under)
        self.assertEqual(under, [skill.DNS_API_LINE])
        self.assertEqual(skill.last_line(p), "2 items need changes: /aleogr:platform-apply "
                         "confirm=yes creates it and prepares the DNS key as far as a "
                         "command can.")
        self.assertEqual(p.status, "would-update")
        self.assertIsNone(p.failure)
        self.assertTrue(p.instance_exists)

    def test_the_line_of_the_api_is_plain_and_names_what_enables_it(self):
        self.assertEqual(skill.DNS_API_LINE, "The DNS key waits for the Secret Manager API "
                         "(secretmanager.googleapis.com), which is not enabled in the shared "
                         "project yet: /aleogr:platform-apply confirm=yes enables it, then "
                         "creates the empty secret.")
        for word in ("fail", "error", "refused", "denied", "blocked"):
            self.assertNotIn(word, skill.DNS_API_LINE.lower())
        # Only while that API is to enable and the secret is not there.
        p, _ = plan(**{"gcp_services-enable": missing(SECRET_API)})  # the key is ready
        self.assertNotIn(skill.DNS_API_LINE, skill.lines_under(p))
        p, _ = plan(**{"gcp_secret-describe": res(secret="missing")})
        self.assertNotIn(skill.DNS_API_LINE, skill.lines_under(p))
        p, _ = plan(**{"gcp_services-enable": missing(skill.BUDGET_API),
                       "gcp_secret-describe": res(secret="missing")})
        self.assertNotIn(skill.DNS_API_LINE, skill.lines_under(p))

    def test_the_rows_as_the_platform_really_is(self):
        p, _ = plan(**{"gcp_services-enable": missing(SECRET_API),
                       "gcp-cloud-sql_instance-switch-setup": res(
                           "would-update", ready=False, missing=["job-weekend"],
                           lastRunFailed=[]),
                       "gcp-cloud-sql_instance-describe": res(exists=True, state="running")})
        self.assertEqual(rows(p)["database switch"], ("incomplete: job-weekend", "update"))
        self.assertEqual(rows(p)["database instance"], ("exists, running", "none"))
        self.assertIn(skill.RUNNING_LINE % (PID, "aleogr-shared"), skill.lines_under(p))
        p, _ = plan(**{"gcp_services-enable": missing(SECRET_API),
                       "gcp-cloud-sql_instance-describe": res(exists=False, state=None)})
        self.assertEqual(rows(p)["database instance"], ("missing", "create"))
        self.assertIn(skill.COST_LINE, skill.lines_under(p))  # a real create keeps its cost

    def test_a_needed_service_missing_is_exactly_as_before(self):
        for name in sorted(set(skill.SWITCH_SERVICES + skill.INSTANCE_SERVICES)):
            for others in ((), (SECRET_API,), (skill.BUDGET_API, SECRET_API)):
                with self.subTest(service=name, others=others):
                    p, c = plan(**{"gcp_services-enable": missing(name, *others)})
                    self.assertNotIn("gcp-cloud-sql_instance-switch-setup", names(c))
                    self.assertNotIn("gcp-cloud-sql_instance-describe", names(c))
                    r = rows(p)
                    self.assertEqual(r["database switch"],
                                     (skill.NOT_CHECKED_SERVICES, "create"))
                    self.assertEqual(r["database instance"],
                                     (skill.NOT_CHECKED_SERVICES, "create"))
                    self.assertIn(skill.COST_LINE, skill.lines_under(p))
                    self.assertIsNone(p.instance_exists)

    def test_a_list_that_cannot_be_trusted_is_as_before(self):
        for enabled in (None, [], [SECRET_API, ""]):
            with self.subTest(enabled=enabled):
                svc = res("would-update", projectId=PID, enabled=enabled,
                          alreadyEnabled=SERVICES[:1])
                p, c = plan(**{"gcp_services-enable": svc})
                self.assertEqual(names(c)[-1], "gcp_budget-alert-setup"
                                 if "gcp_budget-alert-setup" in names(c)
                                 else "gcp_services-enable")
                self.assertEqual(rows(p)["database switch"],
                                 (skill.NOT_CHECKED_SERVICES, "create"))


class TestKeyNotChecked(unittest.TestCase):
    """Finding 8: a stored key that could not be checked sends the owner to the plan,
    later, never to platform-apply (which has nothing to make)."""

    FAILED = res("failed", answer=["Cloudflare could not be reached."], key=None)

    def test_the_line_and_the_last_line(self):
        p, _ = plan(**{"cloudflare_zone-describe": self.FAILED})
        self.assertEqual(rows(p)["dns"], ("not checked", "prepare"))
        self.assertEqual(skill.lines_under(p), [skill.DNS_KEY_NOT_CHECKED_LINE])
        self.assertEqual(skill.DNS_KEY_NOT_CHECKED_LINE, "The DNS key is stored, but whether "
                         "Cloudflare accepts it could not be checked; nothing is to be made "
                         "for it: run /aleogr:platform-plan again later.")
        self.assertEqual(skill.last_line(p), skill.ONLY_KEY_NOT_CHECKED)
        text = "\n".join(skill.answer_lines(p))
        self.assertNotIn("platform-apply", text)
        self.assertNotIn("nothing to do", text)
        self.assertEqual(p.status, "would-update")

    def test_it_is_not_counted_among_what_apply_makes(self):
        p, _ = plan(**{"cloudflare_zone-describe": self.FAILED,
                       "gcp_budget-alert-setup": res("would-create")})
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")
        self.assertIn(skill.DNS_KEY_NOT_CHECKED_LINE, skill.lines_under(p))

    def test_a_secret_that_was_not_read_keeps_its_line(self):
        p, _ = plan(**{"gcp_secret-describe": res("failed", answer=["x"], secret=None)})
        self.assertEqual(skill.lines_under(p), [skill.DNS_NOT_CHECKED_LINE])
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes prepares the DNS key as far as a command can.")


class TestDns(unittest.TestCase):
    """The row dns: the two reads in their order, each state and action, the lines under
    the table and the last line."""

    def dns(self, secret=STORED, zone=KEY_READY, **kw):
        over = {"gcp_secret-describe": secret, "cloudflare_zone-describe": zone}
        over.update(kw)
        return plan(**over)

    def test_the_row_is_last_after_login(self):
        p, _ = self.dns()
        self.assertEqual([x[0] for x in p.items][-2:], ["login", "dns"])
        self.assertEqual(rows(p)["dns"], ("ready", "none"))
        self.assertEqual((p.status, skill.last_line(p)), ("unchanged", "nothing to do"))

    def test_the_secret_is_read_first_and_the_zone_only_when_it_is_stored(self):
        for secret, asked in ((STORED, True), (res(secret="empty"), False),
                              (res(secret="missing"), False), (res("failed"), False),
                              (res(secret="other"), False), (res(secret=None), False),
                              (res("failed", secret="stored"), False)):
            with self.subTest(secret=secret):
                _p, c = self.dns(secret=secret)
                n = names(c)
                self.assertEqual("cloudflare_zone-describe" in n, asked)
                self.assertEqual(n.index("gcp_secret-describe"),
                                 n.index("gcp_login-describe") + 1)
                if asked:
                    self.assertEqual(n.index("cloudflare_zone-describe"),
                                     n.index("gcp_secret-describe") + 1)

    def test_states(self):
        not_checked = ("not checked", "prepare")
        cases = (
            (res(secret="missing"), KEY_READY, ("not prepared", "prepare")),
            (res(secret="empty"), KEY_READY, ("not prepared", "prepare")),
            (res("failed", answer=["x"], secret=None), KEY_READY, not_checked),
            (res(secret="something"), KEY_READY, not_checked),
            (STORED, KEY_READY, ("ready", "none")),
            (STORED, res(key="not stored"), ("not prepared", "prepare")),
            (STORED, res(key="refused"), ("refused", "fix by hand")),
            (STORED, res("failed", answer=["x"], key=None), not_checked),
            (STORED, res("failed", key="ready"), not_checked),
            (STORED, res(key="other"), not_checked),
            (STORED, {"status": "failed", "callError": "no-result", "answer": ["x"]},
             not_checked),
        )
        for secret, zone, row in cases:
            with self.subTest(secret=secret, zone=zone):
                p, _ = self.dns(secret=secret, zone=zone)
                self.assertEqual(rows(p)["dns"], row)
                # Only ready is none: anything else is never `nothing to do`.
                self.assertEqual(p.status, "unchanged" if row[1] == "none" else "would-update")
                self.assertEqual(skill.last_line(p) == "nothing to do", row[1] == "none")
                self.assertIsNone(p.failure)  # a failed read is the row's, not the plan's
                under = skill.lines_under(p)
                # Not checked: the secret not read (apply reads it again and may create
                # it), or a stored key Cloudflare was not asked about (nothing to make:
                # the plan again, later). One line or the other, never both.
                stored = secret is STORED
                self.assertEqual(skill.DNS_NOT_CHECKED_LINE in under,
                                 row[0] == "not checked" and not stored)
                self.assertEqual(skill.DNS_KEY_NOT_CHECKED_LINE in under,
                                 row[0] == "not checked" and stored)
                self.assertEqual(skill.last_line(p) == skill.ONLY_KEY_NOT_CHECKED,
                                 row[0] == "not checked" and stored)
                self.assertNotIn(skill.DNS_API_LINE, under)  # every service is enabled
                refused = skill.DNS_REFUSED_LINE % ("cloudflare-dns", "aleogr.dev")
                self.assertEqual(refused in under, row[0] == "refused")

    def test_the_refused_line_names_the_section_of_platform_apply(self):
        self.assertEqual(
            skill.DNS_REFUSED_LINE % ("cloudflare-dns", "example.dev"),
            "The DNS key stored in the secret cloudflare-dns is not accepted by Cloudflare "
            "for the domain example.dev: the section DNS of /aleogr:platform-apply "
            "confirm=yes says how to create a new token and store it.")

    def test_last_lines(self):
        start = "/aleogr:platform-apply confirm=yes "
        not_prepared = res(secret="empty")
        cases = (
            (dict(secret=not_prepared), "1 item needs changes: " + start
             + "prepares the DNS key as far as a command can."),
            (dict(zone=res(key="refused")), "1 item needs changes: " + start
             + "shows how to store a new DNS key."),
            (dict(secret=not_prepared, **{"gcp_login-describe": res(prepared=False)}),
             "2 items need changes: " + start
             + "prepares the login and the DNS key as far as a command can."),
            (dict(zone=res(key="refused"), **{"gcp_login-describe": res(prepared=False)}),
             "2 items need changes: " + start
             + "prepares the login as far as a command can and shows how to store a new DNS "
               "key."),
            (dict(secret=not_prepared,
                  **{"gcp-cloud-sql_instance-describe": res(exists=False)}),
             "4 items need changes: " + start
             + "creates them and prepares the DNS key as far as a command can."),
            (dict(zone=res(key="refused"), **{
                "gcp_login-describe": res(prepared=False),
                "gcp-cloud-sql_instance-describe": res(exists=False),
                "gcp_budget-alert-setup": res("would-create")}),
             "6 items need changes: " + start
             + "creates them, prepares the login as far as a command can and shows how to "
               "store a new DNS key."),
        )
        for kw, line in cases:
            with self.subTest(line=line):
                p, _ = self.dns(**kw)
                self.assertEqual(skill.last_line(p), line)

    def test_the_row_stays_when_a_later_step_stops_the_plan(self):
        failed = res("failed", answer=["It could not be read."])
        p, _ = self.dns(zone=res(key="refused"), **{"gcp_services-enable": failed})
        self.assertEqual(rows(p)["dns"], ("refused", "fix by hand"))
        self.assertEqual(p.status, "failed")

    def test_a_secret_that_is_not_stored_needs_no_dns_plugin_call(self):
        class Caller(FakeCaller):
            def call(self, command, name, args):
                assert command != "aleogr-dns-cloudflare", name
                return FakeCaller.call(self, command, name, args)
        c = Caller(answers(**{"gcp_secret-describe": res(secret="missing")}))
        p = skill.decide(skill.gather({}, c))
        self.assertEqual(rows(p)["dns"], ("not prepared", "prepare"))

    def test_nothing_of_a_key_or_a_zone_can_reach_the_answer(self):
        # The plan takes one word from each read (outputs.secret, outputs.key): whatever
        # else a result holds is in no row, line, output or pending item.
        zone = res(answer=["zone 0123456789abcdef0123456789abcdef"], key="refused",
                   zoneId="0123456789abcdef0123456789abcdef",
                   token="fixture-key-000000000000000000000000")
        p, _ = self.dns(zone=zone)
        text = repr((p.items, p.outputs, p.pending, p.resources, skill.answer_lines(p)))
        for word in ("fixture-key", "0123456789abcdef", "Bearer"):
            self.assertNotIn(word, text)

    def test_the_dns_provider_must_be_cloudflare(self):
        with open(os.path.join(ROOT, "defaults.json"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('"provider": "cloudflare"', text)
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "defaults.json")
        with open(path, "w") as f:
            f.write(text.replace('"provider": "cloudflare"', '"provider": "other"'))
        caller = FakeCaller(answers(), defaults=path)
        p = skill.decide(skill.gather({}, caller))
        self.assertEqual((p.status, caller.calls), ("failed", []))
        self.assertEqual(skill.answer_lines(p), [skill.ONLY_CLOUDFLARE])
        os.remove(path)
        os.rmdir(folder)

    def test_the_defaults_name_the_secret_and_the_service(self):
        import json
        with open(os.path.join(ROOT, "defaults.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["platform"]["dns"], {"provider": "cloudflare",
                                                "secret": "cloudflare-dns"})
        self.assertEqual(d["platform"]["shared"]["services"], SERVICES)


ATTENTION = ("The copies bucket of the shared project needs attention: its access policy is "
             "not what this tooling makes. It is never changed by this tooling, and no copy is "
             "written to it.")
ATTENTION_HOW = ("look at the copies bucket of the shared project in the Cloud Storage page of "
                 "the shared project: its access policy is not what this tooling makes, and "
                 "this tooling never changes it")


def copies(state, status=None, answer=(), bucket=True, missing=(), pending=()):
    st = status or {"as declared": "unchanged", "missing": "would-update",
                    "needs attention": "blocked"}[state]
    return res(st, answer=answer, pending=pending, state=state, bucketExists=bucket,
               missing=list(missing), differs=[])


# The sentence as it was before it served two rows (stage 6.1c-1): word for word.
ONLY_COPIES_ATTENTION = ("Nothing is to be made by /aleogr:platform-apply: the copies bucket "
                         "of the shared project needs attention, by hand.")
ABSENT = copies("missing", bucket=False,
                missing=["bucket", "roles/storage.objectCreator", "roles/storage.objectViewer"],
                answer=["The copies bucket of the shared project does not exist."])
NEEDS = copies("needs attention", answer=[ATTENTION],
               pending=[{"item": "copies", "reason": "needs attention", "how": ATTENTION_HOW}])


class TestCopies(unittest.TestCase):
    """Stage 6.1c-1: the row copies, after the instance's, read by
    gcp-cloud-sql_copies-setup (plan) once the instance exists."""

    def test_read_last_once_the_instance_exists_with_its_arguments(self):
        p, c = plan()
        self.assertEqual(names(c)[-3:-1], ["gcp-cloud-sql_instance-describe",
                                           "gcp-cloud-sql_copies-setup"])
        call = [x for x in c.calls if x[1] == "gcp-cloud-sql_copies-setup"][0]
        self.assertEqual(call[0], "aleogr-db-gcp-cloud-sql")
        self.assertEqual(call[2], {"sharedProjectId": PID, "instance": "aleogr-shared",
                                   "region": "us-central1", "mode": "plan"})
        items = [x[0] for x in p.items]
        self.assertEqual(items[items.index("database instance") + 1], "copies")
        self.assertEqual(rows(p)["copies"], ("as declared", "none"))
        self.assertEqual((p.status, skill.last_line(p)), ("unchanged", "nothing to do"))
        self.assertNotIn(skill.COPIES_LINE, skill.lines_under(p))

    def test_the_line_of_the_copies(self):
        self.assertEqual(skill.COPIES_LINE, "Copies of removed databases are kept 30 days in "
                         "a bucket of the shared project.")

    def test_missing(self):
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": ABSENT})
        self.assertEqual(rows(p)["copies"], ("missing", "create"))
        self.assertEqual(p.status, "would-update")
        self.assertIn(skill.COPIES_LINE, skill.lines_under(p))
        self.assertNotIn(skill.COST_LINE, skill.lines_under(p))  # no cost line of its own
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")

    def test_a_role_missing_on_a_bucket_that_exists(self):
        r = copies("missing", missing=["roles/storage.objectViewer"])
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": r})
        self.assertEqual(rows(p)["copies"], ("incomplete: roles/storage.objectViewer",
                                             "update"))
        self.assertIn(skill.COPIES_LINE, skill.lines_under(p))

    def test_needs_attention_is_never_made(self):
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": NEEDS})
        self.assertEqual(rows(p)["copies"], ("needs attention", "fix by hand"))
        self.assertIsNone(p.failure)
        self.assertEqual(p.status, "would-update")
        under = skill.lines_under(p)
        self.assertIn(ATTENTION, under)
        self.assertNotIn(skill.COPIES_LINE, under)
        self.assertEqual(skill.last_line(p), ONLY_COPIES_ATTENTION)
        self.assertNotIn("platform-apply confirm=yes", skill.last_line(p))
        self.assertEqual(skill.attention_pending(p.reads, "copies"),
                         [{"item": "copies", "reason": "needs attention",
                           "how": ATTENTION_HOW}])
        # Not counted among what platform-apply makes.
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": NEEDS,
                       "gcp_budget-alert-setup": res("would-create")})
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")
        self.assertIn(ATTENTION, skill.lines_under(p))

    def test_a_failed_read_stops_the_plan(self):
        failed = res("failed", answer=["The copies bucket of the shared project could not be "
                                       "read; nothing was changed."], state=None)
        for result in (failed, res("would-create"), res("pending")):
            with self.subTest(result=result):
                p, _ = plan(**{"gcp-cloud-sql_copies-setup": result})
                self.assertEqual(p.status, "failed")
                self.assertEqual(rows(p)["copies"], ("unknown", "blocked"))
                self.assertEqual(rows(p)["database instance"], ("exists, stopped", "none"))
                self.assertEqual(p.pending[0]["item"], "copies")
                self.assertEqual([x[0] for x in p.items[-2:]], ["login", "dns"])

    def test_not_read_while_the_instance_is_not_there(self):
        p, c = plan(**{"gcp-cloud-sql_instance-describe": res(exists=False)})
        self.assertNotIn("gcp-cloud-sql_copies-setup", names(c))
        self.assertEqual(rows(p)["copies"], (skill.NOT_CHECKED_INSTANCE, "create"))
        self.assertEqual(skill.NOT_CHECKED_INSTANCE,
                         "not checked, will be checked after the instance exists")
        self.assertIn(skill.COPIES_LINE, skill.lines_under(p))
        p, c = plan(**{"gcp_environment-describe": MISSING})
        self.assertEqual(rows(p)["copies"], (skill.NOT_CHECKED_PROJECT, "create"))
        p, c = plan(**{"gcp_services-enable": missing("sqladmin.googleapis.com")})
        self.assertNotIn("gcp-cloud-sql_copies-setup", names(c))
        self.assertEqual(rows(p)["copies"], (skill.NOT_CHECKED_SERVICES, "create"))
        how = {"item": "provider", "reason": "manual", "how": "fix the provider by hand"}
        sw = res("pending", answer=["x"], pending=[how], ready=False, missing=["provider"])
        p, c = plan(**{"gcp-cloud-sql_instance-switch-setup": sw})
        self.assertEqual(rows(p)["copies"], (skill.NOT_CHECKED_SWITCH, "blocked"))
        p, c = plan(**{"gcp-cloud-sql_instance-describe": res("failed", answer=["x"])})
        self.assertNotIn("gcp-cloud-sql_copies-setup", names(c))
        self.assertEqual(rows(p)["copies"], (skill.NOT_CHECKED, "blocked"))

    def test_nothing_of_the_bucket_reaches_the_answer(self):
        r = copies("needs attention", answer=[ATTENTION], pending=NEEDS["pending"])
        r["outputs"]["bucket"] = "gs://%s-aleogr-copies" % PID
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": r})
        text = repr((p.items, p.outputs, p.pending, skill.answer_lines(p)))
        self.assertNotIn("aleogr-copies", text)
        self.assertNotIn("gcp-sa-cloud-sql", text)


class TestOnlyReads(unittest.TestCase):
    def test_calls_are_read_only(self):
        seen = []

        def fake(command, name, args=None, timeout=None, read_only=False, caller=None):
            seen.append((name, read_only, caller))
            return {"status": "unchanged", "outputs": {"exists": False}}
        real = common.call_plugin
        common.call_plugin = fake
        try:
            class Ctx(object):
                plugin = "aleogr"

                def plugin_path(self, *parts):
                    return os.path.join(ROOT, *parts)

                def read(self, argv, timeout=None):
                    return common.Completed(0, "x\n", "")
            c = skill.Caller(Ctx())
            c.call("aleogr-cloud-gcp", "gcp_environment-describe", {"project": "shared"})
        finally:
            common.call_plugin = real
        self.assertEqual(seen, [("gcp_environment-describe", True, "aleogr")])

    def test_no_own_runner(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("ctx.write", "ctx.run(", "subprocess", "write_file", "mode=apply"):
            self.assertNotIn(word, text)
        self.assertFalse(getattr(skill, "WRITES", False))
        self.assertTrue(re.search(r'"mode": "plan"', text))


class TestSuites(unittest.TestCase):
    """The versions are checked before the first read: every plugin command this
    orchestrator can call is asked `--suite` right after its arguments are validated."""

    def test_every_command_it_calls_is_in_its_list(self):
        listed = list(skill.SUITE_COMMANDS)
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(called_commands(skill) - set(listed), set())
        self.assertEqual(set(listed) - called_commands(skill), set())

    def test_another_suite_on_the_last_plugin_ends_before_anything(self):
        other = skill.SUITE_COMMANDS[-1]
        result, logs, ran = run_with_other_suite(PLUGIN, "platform-plan", skill, {},
                                                 other, declaration=None)
        sentence = common.VERSION_SENTENCE.format(callee=other, caller="aleogr")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines.count(sentence), 1)
        self.assertEqual([l for l in result.lines if l.startswith("|")], [])  # no table
        # Each command asked once for its suite, and nothing invoked or run.
        self.assertEqual(logs, dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        self.assertEqual(ran, [])

    def test_the_dns_plugin_is_in_the_list_and_required(self):
        self.assertEqual(skill.SUITE_COMMANDS[-1], "aleogr-dns-cloudflare")
        self.assertEqual(skill.REQUIRED_COMMANDS, ("aleogr-dns-cloudflare",))

    def test_the_dns_plugin_not_installed_ends_with_the_fixed_sentence(self):
        result, logs, ran = run_without_plugin(PLUGIN, "platform-plan", skill, {},
                                               "aleogr-dns-cloudflare")
        sentence = common.NOT_FOUND_SENTENCE.format(command="aleogr-dns-cloudflare")
        self.assertEqual(sentence, "The command aleogr-dns-cloudflare was not found: install "
                         "the plugin aleogr-dns-cloudflare of the aleogr marketplace (/plugin "
                         "install aleogr-dns-cloudflare@aleogr), then run this again.")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines, [sentence])
        self.assertEqual(result.block["outputs"], {"projectId": None, "items": []})
        self.assertEqual([x["item"] for x in result.block["pending"]], ["plugins"])
        # The installed commands asked once for their suite; nothing invoked, nothing run.
        self.assertEqual(logs, {"aleogr-cloud-gcp": ["--suite"],
                                "aleogr-db-gcp-cloud-sql": ["--suite"]})
        self.assertEqual(ran, [])


def admin(state, status=None, answer=(), missing=(), attention=(), instance="stopped",
          data_api="on", why=None, pending=()):
    """A result of gcp-cloud-sql_admin-setup in mode=plan, as that skill gives it."""
    st = status or {"ready": "unchanged", "ready, its database user not read": "unchanged",
                    "missing": "would-update", "incomplete": "would-update",
                    "needs attention": "blocked"}[state]
    return res(st, answer=answer, pending=pending, state=state, missing=list(missing),
               attention=list(attention), instanceState=instance, dataApi=data_api, why=why)


ADMIN = "gcp-cloud-sql_admin-setup"
DATA_API_OFF = ("The Data API of the shared instance is off: it is turned on by the first run "
                "that finds the instance running.")
NOT_READ_YET = ("The administrator's database user was not read yet: a new permission takes a "
                "minute or two to work at Google. /aleogr:platform-plan reads it again.")
ADMIN_ABSENT = admin("missing", missing=["account", "role", "impersonation"],
                     answer=["The platform's database administrator does not exist.",
                             "The shared instance is stopped: the administrator's database "
                             "user is made by the first run that finds it running.",
                             "A run with mode=apply would make its account, with no key."])
HAS_KEY = ("The platform's database administrator has a key, which this tooling never makes. "
           "Nothing was changed.")
OTHER_ROLE = ("The platform's database administrator holds on the shared project a role this "
              "tooling does not give it, or its role to log in under a condition. Nothing was "
              "changed.")
ADMIN_HOW = "look at the platform's database administrator in the IAM pages"
ADMIN_NEEDS = admin("needs attention", attention=["a key", "another role"],
                    answer=[HAS_KEY, OTHER_ROLE],
                    pending=[{"item": "database admin", "reason": "needs attention",
                              "how": ADMIN_HOW}])
ONLY_ADMIN_ATTENTION = ("Nothing is to be made by /aleogr:platform-apply: the platform's "
                        "database administrator needs attention, by hand.")
ONLY_BOTH_ATTENTION = ("Nothing is to be made by /aleogr:platform-apply: the copies bucket of "
                       "the shared project and the platform's database administrator need "
                       "attention, by hand.")


class TestAdmin(unittest.TestCase):
    """Stage 6.2a: the row `database admin`, after the copies', read by
    gcp-cloud-sql_admin-setup (plan) once the instance exists."""

    def test_the_items_in_order(self):
        self.assertEqual(skill.ITEMS, ("shared project", "services", "budget alert",
                                       "database switch", "database instance", "copies",
                                       "database admin", "login", "dns"))
        p, _ = plan()
        self.assertEqual([x[0] for x in p.items], list(skill.ITEMS))
        self.assertEqual([x["item"] for x in p.outputs["items"]], list(skill.ITEMS))

    def test_read_right_after_the_copies_with_its_arguments(self):
        p, c = plan()
        self.assertEqual(names(c)[-2:], ["gcp-cloud-sql_copies-setup", ADMIN])
        call = c.calls[-1]
        self.assertEqual(call[0], "aleogr-db-gcp-cloud-sql")
        self.assertEqual(call[2], {"sharedProjectId": PID, "instance": "aleogr-shared",
                                   "mode": "plan"})
        self.assertEqual(rows(p)["database admin"], ("ready", "none"))
        self.assertEqual((p.status, skill.last_line(p)), ("unchanged", "nothing to do"))
        self.assertEqual(skill.lines_under(p), [])

    def test_ready_its_user_not_read(self):
        p, _ = plan(**{ADMIN: ADMIN_STOPPED})
        self.assertEqual(rows(p)["database admin"],
                         ("ready, its database user not read", "none"))
        self.assertEqual((p.status, skill.last_line(p)), ("unchanged", "nothing to do"))
        # The skill's own line, as it wrote it; its other line is not relayed.
        self.assertEqual(skill.lines_under(p), [ADMIN_NOT_READ_LINE])

    def test_the_lines_relayed_are_the_skills_own(self):
        for line in (DATA_API_OFF, NOT_READ_YET, ADMIN_NOT_READ_LINE,
                     "The administrator's database user was not read: the shared instance "
                     "did not answer the read."):
            with self.subTest(line=line):
                r = admin("ready, its database user not read", answer=[ADMIN_MADE_LINE, line],
                          data_api="off" if line == DATA_API_OFF else "on")
                p, _ = plan(**{ADMIN: r})
                self.assertEqual(skill.lines_under(p), [line])
                self.assertEqual(rows(p)["database admin"][1], "none")

    def test_the_data_api_off_is_said_for_a_missing_administrator_too(self):
        r = admin("missing", missing=["account", "role", "impersonation"], data_api="off",
                  answer=["The platform's database administrator does not exist.",
                          DATA_API_OFF,
                          "A run with mode=apply would make its account, with no key."])
        p, _ = plan(**{ADMIN: r})
        self.assertEqual(skill.lines_under(p), [DATA_API_OFF])

    def test_missing(self):
        p, _ = plan(**{ADMIN: ADMIN_ABSENT})
        self.assertEqual(rows(p)["database admin"], ("missing", "create"))
        self.assertEqual(p.status, "would-update")
        self.assertEqual(skill.lines_under(p), [])  # no cost line, no line of its own
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")

    def test_incomplete_names_its_pieces(self):
        r = admin("incomplete", missing=["impersonation", "data api", "user"],
                  instance="running", data_api="off",
                  answer=["The platform's database administrator is incomplete: it lacks x."])
        p, _ = plan(**{ADMIN: r})
        self.assertEqual(rows(p)["database admin"],
                         ("incomplete: impersonation, data api, user", "update"))
        self.assertEqual(p.status, "would-update")
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")

    def test_needs_attention_is_never_made(self):
        p, _ = plan(**{ADMIN: ADMIN_NEEDS})
        self.assertEqual(rows(p)["database admin"], ("needs attention", "fix by hand"))
        self.assertIsNone(p.failure)
        self.assertEqual(p.status, "would-update")
        self.assertEqual(p.reads.attention, ("database admin",))
        # Every line of the skill, as it wrote them.
        self.assertEqual(skill.lines_under(p), [HAS_KEY, OTHER_ROLE])
        self.assertEqual(skill.last_line(p), ONLY_ADMIN_ATTENTION)
        self.assertNotIn("confirm=yes", skill.last_line(p))
        self.assertEqual(skill.attention_pending(p.reads, "database admin"),
                         [{"item": "database admin", "reason": "needs attention",
                           "how": ADMIN_HOW}])
        # Its own `how` when the skill gave none.
        bare = admin("needs attention", attention=["a key"], answer=[HAS_KEY])
        p, _ = plan(**{ADMIN: bare})
        self.assertEqual(skill.attention_pending(p.reads, "database admin"),
                         [{"item": "database admin", "reason": "needs attention",
                           "how": skill.ATTENTION_HOW["database admin"]}])
        # Not counted among what platform-apply makes.
        p, _ = plan(**{ADMIN: ADMIN_NEEDS, "gcp_budget-alert-setup": res("would-create")})
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")
        self.assertIn(HAS_KEY, skill.lines_under(p))

    def test_one_sentence_serves_both_rows(self):
        self.assertEqual(skill.only_attention(("copies",)), ONLY_COPIES_ATTENTION)
        self.assertEqual(skill.only_attention(("database admin",)), ONLY_ADMIN_ATTENTION)
        p, c = plan(**{"gcp-cloud-sql_copies-setup": NEEDS, ADMIN: ADMIN_NEEDS})
        # A copies bucket that needs attention does not hold the administrator's read.
        self.assertEqual(names(c)[-1], ADMIN)
        self.assertEqual(p.reads.attention, ("copies", "database admin"))
        self.assertEqual(skill.last_line(p), ONLY_BOTH_ATTENTION)
        self.assertEqual(skill.lines_under(p), [ATTENTION, HAS_KEY, OTHER_ROLE])
        # One needs attention, the other is to be made: only the other is counted.
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": NEEDS, ADMIN: ADMIN_ABSENT})
        self.assertEqual(rows(p)["database admin"], ("missing", "create"))
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")
        p, _ = plan(**{"gcp-cloud-sql_copies-setup": ABSENT, ADMIN: ADMIN_NEEDS})
        self.assertEqual(rows(p)["copies"], ("missing", "create"))
        self.assertEqual(skill.last_line(p), "1 item needs changes: /aleogr:platform-apply "
                         "confirm=yes creates it.")
        # With a stored key that could not be checked: still nothing to make.
        p, _ = plan(**{ADMIN: ADMIN_NEEDS,
                       "cloudflare_zone-describe": res("failed", answer=["x"])})
        self.assertEqual(skill.last_line(p), ONLY_ADMIN_ATTENTION)

    def test_a_failed_read_stops_the_plan(self):
        failed = res("failed", answer=["The platform's database administrator could not be "
                                       "read; nothing was changed."], state=None)
        odd = (failed, res("would-create"), res("pending"), res("blocked", state="ready"),
               res("unchanged", state="missing"), res("would-update", state="ready"),
               res("unchanged", state="something else"), res("unchanged"), "text", None)
        for result in odd:
            with self.subTest(result=result):
                p, _ = plan(**{ADMIN: result})
                self.assertEqual(p.status, "failed")
                self.assertEqual(p.failure.item, "database admin")
                self.assertEqual(rows(p)["database admin"], ("unknown", "blocked"))
                self.assertEqual(rows(p)["copies"], ("as declared", "none"))
                self.assertEqual(p.pending[0]["item"], "database admin")
                self.assertEqual([x[0] for x in p.items[-3:]],
                                 ["database admin", "login", "dns"])
        p, _ = plan(**{ADMIN: failed})
        self.assertEqual(skill.answer_lines(p)[-1],
                         "The item database admin is blocked: The platform's database "
                         "administrator could not be read; nothing was changed, then run "
                         "/aleogr:platform-plan again.")

    def test_not_read_when_the_copies_read_failed(self):
        failed = res("failed", answer=["It could not be read."], state=None)
        p, c = plan(**{"gcp-cloud-sql_copies-setup": failed})
        self.assertNotIn(ADMIN, names(c))
        self.assertEqual(rows(p)["database admin"], ("not checked", "blocked"))

    def test_not_read_while_the_instance_is_not_there(self):
        p, c = plan(**{"gcp-cloud-sql_instance-describe": res(exists=False)})
        self.assertNotIn(ADMIN, names(c))
        self.assertEqual(rows(p)["database admin"], (skill.NOT_CHECKED_INSTANCE, "create"))
        p, c = plan(**{"gcp_environment-describe": MISSING})
        self.assertEqual(rows(p)["database admin"], (skill.NOT_CHECKED_PROJECT, "create"))
        p, c = plan(**{"gcp_services-enable": missing("sqladmin.googleapis.com")})
        self.assertNotIn(ADMIN, names(c))
        self.assertEqual(rows(p)["database admin"], (skill.NOT_CHECKED_SERVICES, "create"))
        how = {"item": "provider", "reason": "manual", "how": "fix the provider by hand"}
        sw = res("pending", answer=["x"], pending=[how], ready=False, missing=["provider"])
        p, c = plan(**{"gcp-cloud-sql_instance-switch-setup": sw})
        self.assertEqual(rows(p)["database admin"], (skill.NOT_CHECKED_SWITCH, "blocked"))
        failed = res("failed", answer=["It could not be read."])
        p, c = plan(**{"gcp-cloud-sql_instance-describe": failed})
        self.assertEqual(rows(p)["database admin"], ("not checked", "blocked"))
        # The two rows wait together, word for word.
        for kw in ({"gcp-cloud-sql_instance-describe": res(exists=False)},
                   {"gcp_environment-describe": MISSING},
                   {"gcp_services-enable": missing("sqladmin.googleapis.com")},
                   {"gcp-cloud-sql_instance-switch-setup": sw},
                   {"gcp-cloud-sql_instance-describe": failed}):
            p, _ = plan(**kw)
            self.assertEqual(rows(p)["database admin"], rows(p)["copies"])

    def test_nothing_of_google_or_of_an_account_is_relayed(self):
        # Whatever the skill's other lines hold, only its lines of the three kinds go
        # under the table; a failed read's first line is the skill's own sentence.
        planted = "ERROR: (gcloud) owner@example.com aleogr-shared-ab12 PERMISSION_DENIED"
        r = admin("ready, its database user not read",
                  answer=[planted, ADMIN_MADE_LINE, ADMIN_NOT_READ_LINE, planted])
        p, _ = plan(**{ADMIN: r})
        self.assertNotIn("owner@example.com", "\n".join(skill.answer_lines(p)))
        r = admin("missing", missing=["account"], answer=[planted])
        p, _ = plan(**{ADMIN: r})
        self.assertNotIn("owner@example.com", "\n".join(skill.answer_lines(p)))


if __name__ == "__main__":
    unittest.main()
