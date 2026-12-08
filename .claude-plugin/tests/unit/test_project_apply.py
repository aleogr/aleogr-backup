"""Unit tests of project-apply: every gate before the call it gates (absent, another value,
and the gated call not made), the run in more than one command, and paths no scenario
covers.

Apply is given a plan function that returns fake plans (the rows, outputs and pending
items of a Plan, with a real Declaration) and a call function that answers each
invocation from canned result objects and records it; the context is a stand-in with an
injected step limit, wait and count of commands. No command and no provider runs. The
scenarios project-apply-* cover the rest in the direct mode.
"""

import copy
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402
from helpers import called_commands, run_with_other_suite  # noqa: E402

PLUGIN = "aleogr"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "project-apply")
PP = skill.PP

PID = "aleogr-dev-demo-ab12"
SHARED = "aleogr-shared-ab12"

DECL = {
    "version": 1, "name": "demo",
    "repo": {"provider": "github", "owner": "example-org", "name": "demo",
             "visibility": "private", "description": "Demo project", "topics": [],
             "settings": {"mergeCommit": True, "squash": True, "rebase": False,
                          "deleteBranchOnMerge": True, "issues": True, "wiki": False,
                          "projects": False}},
    "components": [{"name": "web", "stack": "go", "path": "web", "version": "1.27",
                    "database": True}],
    "cloud": {"provider": "gcp", "region": "us-central1"},
    "environments": {"dev": {}},
}

VALUES = {"workflows": "aleogr/aleogr", "deployWorkflow": "deploy-cloud-run.yml",
          "services": ["run.googleapis.com"], "keep": 5, "maxInstances": 2, "cpu": "1",
          "memory": "512Mi", "modules": ["a@v1.0.0", "b@v2.0.0"], "minVersion": "1.26",
          "sharedProject": "shared", "instance": "aleogr-shared"}

ROWS = [("repository", "exists", "none"), ("settings", "as declared", "none"),
        ("visibility", "as declared", "none"), ("declaration", "in the repository", "none"),
        ("components", "as declared", "none"), ("ci", "as declared", "none"),
        ("protection", "protected", "none"), ("environment dev", "exists", "none"),
        ("apis", "enabled", "none"), ("registry", "as declared", "none"),
        ("ci identity", "as declared", "none"), ("services", "as declared", "none"),
        ("database", "as declared", "none"), ("ci secrets", "as declared", "none")]


class FakeReads(object):
    def __init__(self, decl, exists=True, failure=None):
        self.decl = PP.Declaration(decl)
        self.values = dict(VALUES)
        self.exists = exists
        self.failure = failure


class FakePlan(object):
    def __init__(self, rows=None, decl=None, failure=None, **outputs):
        rows = list(rows or ROWS)
        self.items = rows
        self.reads = FakeReads(decl or DECL, failure=failure)
        self.pending = list(outputs.pop("pending", []))
        o = {"exposes": False, "visibility": "private", "generate": False, "checks": "ci",
             "changed": [], "environment": {"name": "dev", "projectId": PID},
             "repositoryEnvironments": ["dev"], "repositoryDatabaseComponents": ["web"],
             "ciVariables": {"GCP_WIF_PROVIDER": "projects/1/p"},
             "urls": {"web": "https://demo-web.run.app"}, "ciDeployComponents": ["web"],
             "defaultBranch": "main",
             "database": {"name": "demo_dev", "instanceState": "running", "start": False,
                          "components": ["web"]}}
        o.update(outputs)
        o["items"] = [{"item": i, "state": s, "action": a} for i, s, a in rows]
        self.outputs = o

    @property
    def failure(self):
        return self.reads.failure


def rows(**changes):
    """ROWS with some rows replaced: name=(state, action)."""
    out = []
    for name, st, act in ROWS:
        key = name.replace(" ", "_")
        if key in changes:
            st, act = changes[key]
        out.append((name, st, act))
    return out


def res(status="unchanged", answer=(), pending=(), data=None, **outputs):
    r = {"status": status, "outputs": outputs, "answer": list(answer),
         "pending": list(pending)}
    if data is not None:
        r["data"] = data
    return r


class FakeCtx(object):
    """The parts of a Context that project-apply uses, with the limits injected."""

    def __init__(self, step=True, waits=None, may_continue=True, plugin="aleogr"):
        self.plugin = plugin
        self.step = step  # bool, or a list of answers, one per step_allowed()
        self.steps_begun = 0
        self.waits = waits  # None: every wait allowed; else a list of answers
        self.may = may_continue
        self.slept = 0
        self.abort = []
        self.continued = None

    def step_allowed(self):
        # As common.Context.step_allowed: the first step of a command is never held by
        # the step limit; `step` answers for the limit itself.
        if isinstance(self.step, list):
            ok = self.step.pop(0) if self.step else True
        else:
            ok = self.step
        if self.steps_begun == 0 or ok:
            self.steps_begun += 1
            return True
        return False

    def wait(self, counted=True):
        if self.waits is not None:
            ok = self.waits.pop(0) if self.waits else True
            if not ok:
                return False
        self.slept += 1
        return True

    def may_continue(self):
        return self.may

    def continue_run(self, line, carry, cost=None, **kw):
        self.continued = (line, copy.deepcopy(carry))
        return self.result("continue", {}, lines=[line, "next: ..."], cost=cost)

    def on_abort(self, lines):
        self.abort = list(lines)

    def plugin_path(self, *parts):
        return os.path.join(ROOT, *parts)

    def result(self, status, outputs, resources=(), pending=(), cost=None, lines=(), **kw):
        block = common.result_block(skill.FAMILY, skill.PROVIDER, skill.ACTION, status,
                                    outputs, mode="apply", resources=resources,
                                    pending=pending, cost=cost)
        return common.Result(block, lines)


class Harness(object):
    """Runs one command of project-apply with fake plans and invocations."""

    def __init__(self, plans, answers, args=None, ctx=None, carry=None):
        self.plans = list(plans)  # one plan per plan made, the last one repeated
        self.answers = answers  # skill -> result, or a list (one per call)
        self.calls = []
        self.plan_calls = []
        self.ctx = ctx or FakeCtx()
        self.args = {"confirm": "yes"} if args is None else args
        self.carry = carry or skill.new_carry()

    def plan(self, a):
        self.plan_calls.append(dict(a))
        if len(self.plans) > 1:
            return self.plans.pop(0)
        return self.plans[0]

    def call(self, command, name, a, read_only):
        for v in a.values():
            assert isinstance(v, str), (name, a)
        self.calls.append((name, dict(a), read_only))
        r = self.answers.get(name, res())
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        return copy.deepcopy(r)

    def run(self):
        apply = TestApply(self.args, self.ctx, self.carry, plan_fn=self.plan,
                          call_fn=self.call)
        self.apply = apply
        self.result = apply.run()
        self.block = self.result.block
        self.lines = list(self.result.lines)
        return self

    def called(self, name):
        return [c for c in self.calls if c[0] == name]


class TestApply(skill.Apply):
    def table_lines(self, plan):  # the plan's own lines need a real Plan
        return ["<table>"]

    def defaults(self, dotted):
        return {"project.deploy.placeholderImage": "us-docker.pkg.dev/cloudrun/container/hello",
                "cloud.region": "us-central1", "platform.switch.timeZone": "America/Sao_Paulo",
                "platform.switch.weeknightStop": "30 22 * * 0-4",
                "platform.switch.weekendStop": "0 4 * * 6,0",
                "platform.switch.repository": "aleogr/aleogr"}[dotted]


# The database to make on a stopped instance: the row of `<start>`.
START_PLAN = dict(rows=rows(database=("missing: roles, settings", "create")),
                  database={"name": "demo_dev", "instanceState": "stopped", "start": True,
                            "components": ["web"]})
SHARED_OK = res(exists=True, projectId=SHARED, enabledServices=["sqladmin.googleapis.com"])
READY = res(read=True)
NOT_READ = res(read=False)
ADMIN_READY = res(state="ready")  # gcp-cloud-sql_admin-setup part=user (stage 6.2b)


def start_answers(**over):
    a = {"gcp_environment-describe": SHARED_OK,
         "gcp-cloud-sql_instance-switch-setup": res(ready=True),
         "gcp-cloud-sql_instance-start": res("updated", state="starting"),
         "gcp-cloud-sql_database-describe": READY,
         "gcp-cloud-sql_admin-setup": ADMIN_READY,
         "gcp-cloud-sql_database-create": res("created"),
         "gcp-cloud-sql_access-grant": res("updated"),
         "gcp_deploy-setup": res("updated")}
    a.update(over)
    return a


def names(h):
    return [c[0] for c in h.calls]


class TestArguments(unittest.TestCase):
    def ctx(self):
        return FakeCtx()

    def test_unknown_or_invalid_argument_fails_before_anything(self):
        for args, sentence in (({"confirm": "no"}, skill.CONFIRM_INVALID),
                               ({"confirmVisibility": "yes"}, skill.VISIBILITY_INVALID),
                               ({"mode": "apply"}, skill.ARGUMENT_UNKNOWN % "mode")):
            with self.subTest(args=args):
                self.assertEqual(skill.validate_args(args), sentence)
        self.assertIsNone(skill.validate_args({"confirm": "yes",
                                               "confirmVisibility": "public"}))

    def test_module_declares_what_the_dispatcher_needs(self):
        self.assertTrue(skill.CONTINUES)
        self.assertFalse(skill.WRITES)  # the orchestrator writes nothing itself
        self.assertEqual((skill.DEFAULT_MODE, skill.RESULT_MODE), ("apply", "apply"))


class TestConfirmGate(unittest.TestCase):
    PLAN = dict(rows=rows(ci_secrets=("missing: GCP_IMAGE_PATH", "set")))

    def test_absent(self):
        h = Harness([FakePlan(**self.PLAN)], {}, args={}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [skill.item("confirm", skill.CONFIRM_HOW)])
        self.assertIn(skill.MAKES_IN_CLOUD % "the repository's CI secrets", h.lines)

    def test_given(self):
        h = Harness([FakePlan(**self.PLAN), FakePlan()],
                    {"github_variables-set": res("updated")}).run()
        self.assertEqual(names(h), ["github_variables-set"])
        self.assertEqual(h.block["status"], "updated")

    def test_confirm_visibility_with_no_such_change_confirms_nothing(self):
        h = Harness([FakePlan(**self.PLAN)], {}, args={"confirmVisibility": "public",
                                                      "confirm": "yes"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.CONFIRM_VISIBILITY_NOT_NEEDED % "public", h.lines)


class TestVisibilityGate(unittest.TestCase):
    PLAN = dict(rows=[("repository", "missing", "create")] + ROWS[1:7], exposes=True,
                visibility="public",
                decl=dict(DECL, repo=dict(DECL["repo"], visibility="public"),
                          components=[]))

    def test_absent(self):
        h = Harness([FakePlan(**self.PLAN)], {}, args={"confirm": "yes"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"],
                         [skill.item("confirm visibility public", skill.CONFIRM_PUBLIC_HOW)])
        self.assertIn(skill.WOULD_BE_PUBLIC, h.lines)

    def test_another_value(self):
        h = Harness([FakePlan(**self.PLAN)], {}, args={"confirmVisibility": "private"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.block["pending"][0]["how"], skill.CONFIRM_PUBLIC_HOW)

    def test_given(self):
        h = Harness([FakePlan(**self.PLAN), FakePlan(rows=ROWS[:7])],
                    {"github_repo-create": res("created")},
                    args={"confirmVisibility": "public"}).run()
        create = h.called("github_repo-create")
        self.assertEqual(len(create), 1)
        self.assertEqual(create[0][1]["confirmVisibility"], "public")
        self.assertEqual(h.block["status"], "created")

    def test_private_needs_its_own_confirmation(self):
        plan = FakePlan(rows=rows(visibility=("differs", "update")), visibility="private")
        h = Harness([plan], {}, args={"confirm": "yes"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"][0]["item"], "confirm visibility private")


class TestStartGates(unittest.TestCase):
    def test_start_needs_confirm_yes_itself(self):
        plan = FakePlan(rows=rows(visibility=("differs", "update"),
                                  database=("missing: roles", "create")), visibility="private",
                        database=START_PLAN["database"])
        h = Harness([plan], start_answers(), args={"confirmVisibility": "private"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"],
                         [skill.item("confirm", skill.CONFIRM_START_HOW % "private")])
        self.assertIn(skill.START_NEEDS_CONFIRM, h.lines)

    def test_a_later_plan_asking_for_the_start_is_held_by_the_same_rule(self):
        first = FakePlan(rows=rows(visibility=("differs", "update"),
                                   services=("missing: web", "create"),
                                   database=(PP.FOLLOWS_SERVICES, "none")),
                         visibility="private")
        later = FakePlan(**START_PLAN)
        h = Harness([first, later], dict(start_answers(),
                                         **{"github_repo-configure": res("updated"),
                                            "gcp_deploy-setup": res("created")}),
                    args={"confirmVisibility": "private"}).run()
        self.assertEqual(len(h.called("gcp_deploy-setup")), 1)
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])
        self.assertIn(skill.START_NEEDS_CONFIRM, h.lines)
        self.assertNotIn(skill.NOT_ALL_MADE % "web", h.lines)

    def test_night_stop_not_ready_never_starts(self):
        for ending in (res(ready=False), res("pending", ready=False), res("failed"),
                       res()):
            with self.subTest(ending=ending):
                h = Harness([FakePlan(**START_PLAN)], start_answers(
                    **{"gcp-cloud-sql_instance-switch-setup": ending})).run()
                self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
                self.assertEqual(h.block["pending"],
                                 [skill.item("database", skill.NIGHT_STOP_HOW)])
                self.assertIn(skill.NIGHT_STOP_NOT_CONFIRMED, h.lines)

    def test_night_stop_read_right_before_the_start_and_read_only(self):
        h = Harness([FakePlan(**START_PLAN), FakePlan()], start_answers()).run()
        order = names(h)
        i = order.index("gcp-cloud-sql_instance-switch-setup")
        # Stage 6.2b: between the night stop and the start, only the administrator's read.
        self.assertEqual(order[i + 1:i + 3], ["gcp-cloud-sql_admin-setup",
                                              "gcp-cloud-sql_instance-start"])
        switch = h.called("gcp-cloud-sql_instance-switch-setup")[0]
        self.assertTrue(switch[2])  # --read-only
        self.assertEqual(switch[1]["mode"], "plan")
        self.assertEqual(switch[1]["projectId"], SHARED)
        start = h.called("gcp-cloud-sql_instance-start")[0]
        self.assertEqual(start[1], {"projectId": SHARED, "instance": "aleogr-shared"})
        self.assertFalse(start[2])

    def test_never_started_when_nothing_is_missing_in_it(self):
        for db_row in (("differs: settings", "update"), ("as declared", "none")):
            with self.subTest(row=db_row):
                plan = FakePlan(rows=rows(database=db_row),
                                database={"name": "demo_dev", "instanceState": "stopped",
                                          "start": False, "components": ["web"]})
                h = Harness([plan, FakePlan()], start_answers()).run()
                self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
                self.assertEqual(h.called("gcp-cloud-sql_database-describe"), [])

    def test_start_registers_the_aborted_runs_lines(self):
        h = Harness([FakePlan(**START_PLAN), FakePlan()], start_answers()).run()
        # The lines of what the run made, then the start's sentence (I2).
        self.assertEqual(h.ctx.abort[-1], skill.START_SENTENCE)
        self.assertEqual(h.ctx.abort[:-1], h.carry["made"])
        self.assertIn(skill.START_SENTENCE, h.lines)
        self.assertEqual(h.block["cost"], skill.STARTED_COST)

    def test_start_failed_with_state_unknown(self):
        failed = res("failed", answer=[skill.START_FAILURES[2], "x"], state=None)
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_instance-start": failed})).run()
        self.assertEqual(h.block["cost"], skill.START_UNKNOWN_COST)
        self.assertIn(skill.START_FAILURES[2], h.lines)
        self.assertNotIn("x", h.lines)
        self.assertEqual(h.called("gcp-cloud-sql_database-describe"), [])
        unknown = res("failed", answer=["Its activation policy is X."], state="unknown")
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_instance-start": unknown})).run()
        self.assertIn(skill.START_STATE_UNKNOWN, h.lines)


class TestGoGate(unittest.TestCase):
    def test_no_go_on_this_machine_makes_nothing(self):
        plan = FakePlan(rows=rows(components=(PP.NEEDS_GO, "fix by hand"),
                                  database=("missing: roles", "create")),
                        database=START_PLAN["database"],
                        pending=[skill.item("go", PP.GO_HOW)])
        h = Harness([plan], start_answers()).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "pending")

    def test_the_code_is_written_before_anything_that_costs(self):
        plan = FakePlan(rows=rows(components=("to generate: web", "generate"),
                                  database=("missing: roles", "create")),
                        generate=True, database=START_PLAN["database"])
        h = Harness([plan, FakePlan()], start_answers(
            go_setup=res("created", written=False, database="written", files=[]))).run()
        self.assertEqual(names(h)[0], "go_setup")
        self.assertTrue(h.carry["wroteCode"])
        go = h.called("go_setup")[0][1]
        self.assertEqual((go["database"], go["dockerfile"], go["mode"]), ("yes", "yes", "apply"))

    def test_a_failed_code_stops_before_the_start(self):
        plan = FakePlan(rows=rows(components=("to generate: web", "generate"),
                                  database=("missing: roles", "create")),
                        generate=True, database=START_PLAN["database"])
        h = Harness([plan], start_answers(
            go_setup=res("failed", answer=["The modules could not be added."]))).run()
        self.assertEqual(names(h), ["go_setup"])
        self.assertIn(skill.NOTHING_FOR_DATABASE, h.lines)
        self.assertIn("The modules could not be added.", h.lines)
        self.assertEqual(h.block["status"], "failed")


class TestInstanceWait(unittest.TestCase):
    def test_thirty_tries_and_the_limit(self):
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_database-describe": NOT_READ})).run()
        self.assertEqual(len(h.called("gcp-cloud-sql_database-describe")), 30)
        self.assertEqual(h.ctx.slept, 29)
        self.assertIn(skill.INSTANCE_LIMIT_STARTED, h.lines)
        self.assertEqual(h.block["pending"], [skill.item("database", skill.INSTANCE_WAIT_HOW)])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.called("gcp-cloud-sql_database-create"), [])

    def test_a_failed_try_counts_as_a_try(self):
        h = Harness([FakePlan(**START_PLAN), FakePlan()], start_answers(
            **{"gcp-cloud-sql_database-describe": [res("failed", answer=["denied"]),
                                                   READY]})).run()
        self.assertEqual(len(h.called("gcp-cloud-sql_database-describe")), 2)
        self.assertEqual(h.ctx.slept, 1)
        self.assertNotIn("denied", h.lines)
        self.assertEqual(len(h.called("gcp-cloud-sql_database-create")), 1)

    def test_the_clock_ends_the_wait_with_continue(self):
        ctx = FakeCtx(waits=[True, True, False])
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_database-describe": NOT_READ}), ctx=ctx).run()
        self.assertEqual(h.block["status"], "continue")
        line, carry = ctx.continued
        self.assertEqual(line, skill.INSTANCE_CONTINUE % (3, 30))
        self.assertEqual((carry["instanceTries"], carry["startedInstance"]), (3, True))
        self.assertEqual(carry["made"], ["gcp-cloud-sql_instance-start: updated"])

    def test_the_eighth_command_ends_as_a_wait_that_cannot_be_run(self):
        ctx = FakeCtx(waits=[False], may_continue=False)
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_database-describe": NOT_READ}), ctx=ctx).run()
        self.assertIn(skill.INSTANCE_WAIT_NOT_RUN, h.lines)
        self.assertEqual(h.block["pending"], [skill.item("database", skill.INSTANCE_WAIT_HOW)])

    def continuation(self, tries, plan_db=None):
        carry = skill.new_carry()
        carry.update(made=["gcp-cloud-sql_instance-start: updated"], changed=True,
                     cloudChanged=True, startedInstance=True, instanceTries=tries)
        plan = FakePlan(rows=rows(database=("missing: roles", "create")),
                        database=plan_db or {"name": "demo_dev", "instanceState": "starting",
                                             "start": False, "components": ["web"]})
        return carry, plan

    def test_a_continuation_waits_and_never_starts(self):
        carry, plan = self.continuation(14)
        h = Harness([plan, FakePlan()], start_answers(
            **{"gcp-cloud-sql_database-describe": [NOT_READ, READY]}), carry=carry).run()
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])
        self.assertEqual(h.carry["instanceTries"], 16)
        self.assertNotIn(skill.ALREADY_STARTING, h.lines)
        self.assertIn(skill.START_SENTENCE, h.lines)
        self.assertEqual(h.lines.count("gcp-cloud-sql_instance-start: updated"), 1)
        self.assertEqual(h.block["cost"], skill.STARTED_COST)

    def test_the_tries_are_thirty_for_the_whole_run(self):
        carry, plan = self.continuation(28)
        h = Harness([plan], start_answers(
            **{"gcp-cloud-sql_database-describe": NOT_READ}), carry=carry).run()
        self.assertEqual(len(h.called("gcp-cloud-sql_database-describe")), 2)
        self.assertIn(skill.INSTANCE_LIMIT_STARTED, h.lines)

    def test_an_instance_someone_else_started(self):
        plan = FakePlan(rows=rows(database=("missing: roles", "create")),
                        database={"name": "demo_dev", "instanceState": "starting",
                                  "start": False, "components": ["web"]})
        h = Harness([plan, FakePlan()], start_answers()).run()
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertIn(skill.ALREADY_STARTING, h.lines)
        self.assertNotIn(skill.START_SENTENCE, h.lines)
        self.assertEqual(h.block["cost"], skill.NO_COST)


class TestPluginsAndSentences(unittest.TestCase):
    """Part 3b: a command of another suite, and the two sentences of section 18."""

    VERSION = common.VERSION_SENTENCE.format(callee="aleogr-repo-github", caller="aleogr")

    def test_a_command_of_another_suite_stops_the_run(self):
        version = {"aleogr-result": 1, "status": "failed", "answer": [self.VERSION],
                   "pending": [], "outputs": {}, "callError": "version"}
        plan = FakePlan(rows=rows(settings=("differs", "update"),
                                  protection=("protected", "update")))
        h = Harness([plan], {"github_repo-configure": version}).run()
        self.assertEqual(names(h), ["github_repo-configure"])  # nothing after it
        self.assertEqual(len(h.plan_calls), 1)
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.lines.count(self.VERSION), 1)
        self.assertEqual(h.block["pending"],
                         [skill.item("plugins", "/aleogr:project-apply confirm=yes")])

    def test_a_failed_read_is_said_once_and_its_how_is_the_skill_as_run(self):
        sentence = ("The repository's Actions secrets could not be read; nothing was set. "
                    "Check ..., then run this skill again.")
        failed = FakePlan(failure=PP.Failure(sentence, "ci secrets", sentence[:-1],
                                             called=True),
                          pending=[skill.item("ci secrets", sentence[:-1])])
        h = Harness([failed], {}, args={"confirmVisibility": "public",
                                        "confirm": "yes"}).run()
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.block["pending"], [skill.item(
            "ci secrets", "/aleogr:project-apply confirmVisibility=public confirm=yes")])
        self.assertNotIn(sentence[:-1], h.lines)
        # A failure of the plan's own (not a called read) keeps its own item.
        own = FakePlan(failure=PP.Failure("No declaration.", "declaration", "declare it"),
                       pending=[skill.item("declaration", "declare it")])
        h = Harness([own], {}).run()
        self.assertEqual(h.block["pending"], [skill.item("declaration", "declare it")])

    def test_the_plan_is_told_the_skill_as_the_owner_ran_it(self):
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), skill.new_carry())
        self.assertEqual(a.again(), "/aleogr:project-apply confirm=yes")
        a = skill.Apply({}, FakeCtx(), skill.new_carry())
        self.assertEqual(a.again(), "/aleogr:project-apply")


class TestSentencesThatFit(unittest.TestCase):
    """Found in the real run of stage 6.1c-2: a `how` printed once per item that shares
    it, and `Nothing is deployed yet` on plans that had not read the services."""

    def apply(self):
        h = Harness([FakePlan()], {})
        return TestApply(h.args, h.ctx, h.carry, plan_fn=h.plan, call_fn=h.call)

    def test_a_how_shared_by_several_items_is_printed_once(self):
        items = [skill.item("components", skill.GENERATE_HOW),
                 skill.item("ci", skill.GENERATE_HOW),
                 skill.item("services", "another thing to do")]
        result = self.apply().answer("pending", items)
        lines = list(result.lines)
        self.assertEqual(lines.count(skill.GENERATE_HOW), 1)
        self.assertEqual(lines.count("another thing to do"), 1)
        # Each item keeps its `how` in the block.
        self.assertEqual(result.block["pending"], items)

    def table_lines(self, plan):
        with mock.patch.object(PP, "answer_lines", return_value=[]):
            return skill.Apply.table_lines(self.apply(), plan)

    def test_nothing_deployed_is_said_when_the_services_were_read_and_none_answers(self):
        self.assertEqual(self.table_lines(FakePlan(urls={})), [skill.NOTHING_DEPLOYED])

    def test_nothing_deployed_is_not_said_when_the_services_were_not_read(self):
        # Before the merge and before the GCP project exists: `urls` is null.
        not_read = rows(environment_dev=("missing", "create"))
        self.assertEqual(self.table_lines(FakePlan(urls=None)), [])
        self.assertEqual(self.table_lines(FakePlan(rows=not_read, urls=None)), [])

    def test_nothing_deployed_is_not_said_when_a_service_answers(self):
        self.assertEqual(self.table_lines(FakePlan()), [])


class TestContinue(unittest.TestCase):
    PLAN = dict(rows=rows(ci_secrets=("missing: GCP_IMAGE_PATH", "set")))

    def test_step_limit_before_a_step(self):
        # The limit has passed: the first step after the plan is still made (every
        # command makes one), and the command continues before the next one.
        ctx = FakeCtx(step=False)
        h = Harness([FakePlan(**self.PLAN)], {"github_variables-set": res("updated")},
                    ctx=ctx).run()
        self.assertEqual(names(h), ["github_variables-set"])
        self.assertEqual(len(h.plan_calls), 1)
        self.assertEqual(h.block["status"], "continue")
        self.assertEqual(ctx.continued[0], skill.CONTINUE_LINE % "the last plan")
        self.assertEqual(ctx.continued[1]["made"], ["github_variables-set: updated"])

    def test_step_limit_on_the_eighth_command(self):
        ctx = FakeCtx(step=False, may_continue=False)
        h = Harness([FakePlan(**self.PLAN)], {"github_variables-set": res("updated")},
                    ctx=ctx).run()
        self.assertEqual(names(h), ["github_variables-set"])
        self.assertIn(skill.COMMANDS_LIMIT % "the last plan", h.lines)
        self.assertEqual(h.block["pending"], [skill.item("run", skill.COMMANDS_LIMIT_HOW)])

    def test_a_step_limit_of_one_step_per_command(self):
        # ALEOGR_STEP_LIMIT=1 with a plan longer than a second: after a merge, the run
        # takes three commands, one step each: the update, the configure, the last plan.
        behind = dict(rows=rows(declaration=("behind", "update")))
        after = dict(rows=rows(settings=("differs", "update")))
        answers = {"github_checkout-setup": res("updated"),
                   "github_repo-configure": res("updated")}
        h1 = Harness([FakePlan(**behind), FakePlan(**after)], answers,
                     ctx=FakeCtx(step=False)).run()
        self.assertEqual(names(h1), ["github_checkout-setup"])
        self.assertEqual(len(h1.plan_calls), 1)
        self.assertEqual(h1.ctx.continued[0], skill.CONTINUE_LINE % "the plan after the update")
        h2 = Harness([FakePlan(**after), FakePlan()], answers, ctx=FakeCtx(step=False),
                     carry=h1.ctx.continued[1]).run()
        self.assertEqual(names(h2), ["github_repo-configure"])
        self.assertEqual(h2.ctx.continued[0], skill.CONTINUE_LINE % "the last plan")
        h3 = Harness([FakePlan()], answers, ctx=FakeCtx(step=False),
                     carry=h2.ctx.continued[1]).run()
        self.assertEqual(h3.calls, [])
        self.assertEqual(h3.block["status"], "updated")
        self.assertEqual(h3.lines[:2], ["github_checkout-setup: updated",
                                        "github_repo-configure: updated"])
        # The same run in one command: the same lines and status.
        one = Harness([FakePlan(**behind), FakePlan(**after), FakePlan()], answers).run()
        self.assertEqual(names(one), ["github_checkout-setup", "github_repo-configure"])
        self.assertEqual((one.lines, one.block), (h3.lines, h3.block))

    def test_a_called_command_ended_by_a_limit(self):
        ctx = FakeCtx()
        cut = res("updated", data={"waitRefused": True})
        h = Harness([FakePlan(rows=rows(services=("missing: web", "create"),
                                        database=(PP.FOLLOWS_SERVICES, "none")))],
                    {"gcp_deploy-setup": cut}, ctx=ctx).run()
        self.assertEqual(h.block["status"], "continue")
        self.assertTrue(ctx.continued[1]["changed"])

    def test_a_continuation_keeps_the_lines_once(self):
        carry = skill.new_carry()
        carry.update(made=["gcp_services-enable: updated"], changed=True)
        h = Harness([FakePlan()], {}, carry=carry).run()
        self.assertEqual(h.lines[0], "gcp_services-enable: updated")
        self.assertEqual(h.block["status"], "updated")  # nothing to do, after a change

    def test_a_continuation_plans_with_the_project_it_created(self):
        carry = skill.new_carry()
        carry.update(project={"id": PID, "how": "created"}, changed=True, wroteCode=True)
        h = Harness([FakePlan()], {}, carry=carry).run()
        self.assertEqual(h.plan_calls[0], {"projectId": PID, "readCloud": "yes"})
        self.assertIn(skill.CREATES_LINE, h.lines)

    def test_carry_values_of_another_type_are_refused(self):
        # A carry is taken whole or not at all (M1): one value of another type refuses it.
        c = dict(skill.new_carry(), made="x", instanceTries="3", startedInstance=True,
                 project={"id": 5})
        self.assertIsNone(skill._valid_carry(c))
        self.assertEqual(skill._valid_carry(skill.new_carry()), skill.new_carry())

    def test_the_digest_holds_the_declaration_and_the_arguments(self):
        a = common.carry_digest(b"{}", {"confirm": "yes"})
        self.assertNotEqual(a, common.carry_digest(b"{} ", {"confirm": "yes"}))
        self.assertNotEqual(a, common.carry_digest(b"{}", {"confirmVisibility": "public",
                                                          "confirm": "yes"}))

    def test_an_api_poll_goes_on_in_the_next_command(self):
        refused = FakePlan(failure=PP.Failure("refused", "registry", "x"),
                           pending=[skill.item("registry", "x")])
        carry = skill.new_carry()
        carry.update(apisEnabled=True, apisTries=8, changed=True)
        h = Harness([refused, refused, refused], {}, carry=carry).run()
        self.assertEqual(len(h.plan_calls), 2)  # tries 9 and 10
        self.assertIn(skill.APIS_LIMIT, h.lines)
        self.assertEqual(h.block["pending"], [skill.item("apis", skill.APIS_HOW)])


class TestPathsNoScenarioCovers(unittest.TestCase):
    def test_shared_project_endings_name_no_id(self):
        cases = ((res(exists=False), skill.SHARED_NOT_READY),
                 (res(exists=True, projectId=SHARED, enabledServices=[]),
                  skill.SHARED_NOT_READY),
                 (res("failed", answer=["More than one GCP project has the labels x (%s)"
                                        % SHARED]), skill.SHARED_AMBIGUOUS),
                 (res("failed", answer=["The projects of %s could not be read." % SHARED]),
                  skill.SHARED_UNREADABLE))
        for ending, sentence in cases:
            with self.subTest(sentence=sentence):
                h = Harness([FakePlan(**START_PLAN)], start_answers(
                    **{"gcp_environment-describe": ending})).run()
                self.assertIn(sentence, h.lines)
                self.assertFalse(any(SHARED in l for l in h.lines))
                self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])

    def test_instance_states_that_make_nothing(self):
        for st, how in (("creating", skill.INSTANCE_STATE_HOW % ("creating", "creating")),
                        ("unknown", skill.INSTANCE_UNKNOWN_HOW)):
            with self.subTest(state=st):
                plan = FakePlan(rows=rows(database=("missing: roles", "create")),
                                database={"name": "demo_dev", "instanceState": st,
                                          "start": False, "components": ["web"]})
                h = Harness([plan], start_answers()).run()
                self.assertEqual(h.calls, [])
                self.assertEqual(h.block["pending"], [skill.item("database", how)])
                self.assertEqual(h.block["status"], "pending")

    def test_settings_only_reads_the_shared_project_then_sets_them(self):
        plan = FakePlan(rows=rows(database=("differs: settings", "update")))
        h = Harness([plan, FakePlan()], start_answers()).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup"])
        env = h.called("gcp_deploy-setup")[0][1]["env"]
        self.assertEqual(env, PP.database_settings("demo", ["web"], SHARED, "us-central1",
                                                   "aleogr-shared", PID))
        self.assertEqual(list(h.called("gcp_deploy-setup")[0][1])[-2:], ["env", "mode"])

    def test_the_item_access_is_carried_last(self):
        access = {"item": "access", "reason": "manual",
                  "how": "/aleogr:project-access person=<e-mail>"}
        plan = FakePlan(rows=rows(services=("missing: web", "create"),
                                  database=(PP.FOLLOWS_SERVICES, "none")))
        later = FakePlan(rows=rows(database=("missing: roles", "create")))
        h = Harness([plan, later, FakePlan()], start_answers(
            **{"gcp_deploy-setup": res("created", pending=[access])})
        ).run()
        self.assertEqual(h.block["pending"][-1], access)
        self.assertEqual(len(h.called("gcp_deploy-setup")), 2)

    def test_proposal_title_and_warnings(self):
        d = copy.deepcopy(DECL)
        plan = FakePlan(rows=rows(declaration=("changed here", "propose"),
                                  database=("not checked until the change is merged",
                                            "none")),
                        decl=d, repositoryEnvironments=[], repositoryDatabaseComponents=[],
                        changed=[".aleogr/project.json", "web/db.go"])
        h = Harness([plan], {"github_pull-request-open": res(
            "created", pullRequest={"number": 7, "url": "https://x/pull/7"})}).run()
        pr = h.called("github_pull-request-open")[0][1]
        self.assertEqual(pr["title"], "Add the database check of web")
        self.assertEqual(pr["note"], "%s %s" % (skill.PROPOSAL_WARNING, skill.DATABASE_WARNING))
        self.assertEqual(pr["paths"].split(",")[:3],
                         [".aleogr/project.json", ".github/workflows/ci.yml", "web/go.mod"])
        self.assertIn(skill.PROPOSAL_WARNING, h.lines)
        self.assertIn(skill.DATABASE_WARNING, h.lines)
        self.assertEqual(h.block["outputs"]["pullRequest"], {"number": 7, "url": "https://x/pull/7"})

    def test_a_refused_push_names_the_local_branch(self):
        plan = FakePlan(rows=rows(declaration=("changed here", "propose")),
                        changed=[".aleogr/project.json"])
        r = res("failed", answer=["The branch aleogr/change-abc123 could not be pushed: x; "
                                  "nothing reached GitHub, and the commit is kept in the local "
                                  "branch aleogr/change-abc123."])
        h = Harness([plan], {"github_pull-request-open": r}).run()
        how = h.block["pending"][0]["how"]
        self.assertIn("aleogr/change-abc123", how)
        self.assertTrue(how.endswith(skill.BRANCH_NEXT))
        self.assertEqual(h.block["status"], "updated")

    def test_the_login_holds_the_files(self):
        plan = FakePlan(rows=rows(ci=("differs", "generate"),
                                  services=("waits for the login", "prepare the login"),
                                  database=(PP.FOLLOWS_SERVICES, "none"),
                                  ci_secrets=("missing: GCP_IMAGE_PATH", "set")),
                        generate=True, pending=[skill.item("login", PP.LOGIN_HOW)])
        h = Harness([plan, plan], {"github_variables-set": res("updated")}).run()
        self.assertEqual(names(h), ["github_variables-set"])  # no go_setup, ci-setup or PR
        self.assertIn(skill.FILES_WITH_SERVICES % skill.LOCAL_CI, h.lines)
        self.assertIn(skill.item("login", PP.LOGIN_HOW), h.block["pending"])
        self.assertNotIn("ci", [x["item"] for x in h.block["pending"]])

    def test_no_invocation_runs_a_provider_command_itself(self):
        # The module has no runner of its own: every command is a called skill's.
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("ctx.write(", "ctx.run(", "ctx.read(", "subprocess"):
            self.assertNotIn(word, text)



# ---------------------------------------------------------------------------
# The addresses (stage 5a-2): sub-step 12c

WEB_HOST, API_HOST = "demo-dev.aleogr.dev", "demo-api-dev.aleogr.dev"
ADDRESS_DECL = dict(DECL, components=[
    {"name": "api", "stack": "go", "path": "api", "version": "1.27", "address": "component"},
    {"name": "web", "stack": "go", "path": "web", "version": "1.27", "address": "project"}])
ADDRESS_ROWS = [r for r in ROWS if r[0] != "database"]
ADDRESS_ROWS.insert([r[0] for r in ADDRESS_ROWS].index("services") + 1,
                    ("addresses", "as declared", "none"))
BOTH = "%s, %s" % (API_HOST, WEB_HOST)
ADDRESSES_ARG = "%s=demo-api,%s=demo-web" % (API_HOST, WEB_HOST)
SHARED_FOUND = res(exists=True, projectId=SHARED, enabledServices=[])


def address_rows(**changes):
    out = []
    for name, st, act in ADDRESS_ROWS:
        key = name.replace(" ", "_")
        if key in changes:
            st, act = changes[key]
        out.append((name, st, act))
    return out


def aplan(row=None, mapping=("missing", "missing"), record=("missing", "missing"),
          rows_=None, **over):
    """A plan of ADDRESS_DECL: the row addresses and each host's two pieces (api, web)."""
    states = {"needs attention": "needs attention", "missing": "missing",
              "waiting for the certificate": "waiting for the certificate"}
    listed = []
    for (c, h), m, rec in zip((("api", API_HOST), ("web", WEB_HOST)), mapping, record):
        a = PP.Address(c, h, "demo-" + c, m, rec, []) if m else None
        listed.append({"component": c, "host": h, "url": "https://" + h,
                       "state": a.state if a else None, "mapping": m, "record": rec})
    o = dict(database=None, repositoryDatabaseComponents=[], addresses=listed,
             repositoryAddresses={"api": "component", "web": "project"},
             urls={"api": "https://demo-api.run.app", "web": "https://demo-web.run.app"})
    o.update(over)
    p = FakePlan(rows=rows_ or address_rows(**({"addresses": row} if row else {})),
                 decl=ADDRESS_DECL, **o)
    p.reads.values.update(domain="aleogr.dev", dnsSecret="cloudflare-dns")
    return p


MISSING = aplan(("missing: " + BOTH, "create"))
WAITING = aplan(("waiting for the certificate: " + BOTH, "none"), ("waiting", "waiting"),
                ("ready", "ready"))


def setup(status="created", pending=(), answer=(), **states):
    """gcp_address-setup's result: api=<state>, web=<state> (default created)."""
    return res(status, answer=answer, pending=pending, addresses=[
        {"host": API_HOST, "service": "demo-api", "state": states.get("api", "created")},
        {"host": WEB_HOST, "service": "demo-web", "state": states.get("web", "created")}])


def added(status="created", key="ready", pending=(), answer=(), **states):
    """cloudflare_record-add's result for the hosts named (in the order api, web)."""
    hosts = [{"host": h, "record": states[n]} for n, h in (("api", API_HOST), ("web", WEB_HOST))
             if n in states]
    return res(status, answer=answer, pending=pending, key=key, hosts=hosts,
               created=[x["host"] for x in hosts if x["record"] == "created"])


def address_answers(**over):
    a = {"gcp_environment-describe": SHARED_FOUND, "gcp_address-setup": setup(),
         "cloudflare_record-add": added(api="created", web="created")}
    a.update(over)
    return a


class Echo(Harness):
    """A harness whose two write skills answer `created` for exactly the hosts they
    were given."""

    def call(self, command, name, a, read_only):
        if name not in ("gcp_address-setup", "cloudflare_record-add"):
            return Harness.call(self, command, name, a, read_only)
        self.calls.append((name, dict(a), read_only))
        hosts = [x.split("=")[0] for x in (a.get("addresses") or a.get("hosts")).split(",")]
        if name == "gcp_address-setup":
            return res("created", addresses=[{"host": h, "service": "s", "state": "created"}
                                             for h in hosts])
        return res("created", key="ready", created=hosts,
                   hosts=[{"host": h, "record": "created"} for h in hosts])


class TestAddresses(unittest.TestCase):
    def test_both_pieces_of_two_hosts_then_the_last_plan(self):
        h = Harness([MISSING, WAITING], address_answers()).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup",
                                    "cloudflare_record-add"])
        # The shared project is read read-only; each skill is invoked in mode=apply.
        self.assertEqual(h.calls[0], ("gcp_environment-describe",
                                      {"project": "shared", "platform": "shared"}, True))
        self.assertEqual(h.calls[1], ("gcp_address-setup", {
            "projectId": PID, "region": "us-central1", "project": "demo",
            "domain": "aleogr.dev", "addresses": ADDRESSES_ARG, "mode": "apply"}, False))
        self.assertEqual(h.calls[2], ("cloudflare_record-add", {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo", "hosts": "%s,%s" % (API_HOST, WEB_HOST), "mode": "apply"},
            False))
        self.assertEqual(len(h.plan_calls), 2)  # the first and the last
        self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        self.assertEqual((h.block["status"], h.block["pending"]), ("updated", []))
        self.assertEqual(h.block["cost"], skill.NO_COST)

    def test_the_answer_lists_each_address_under_its_services_own(self):
        h = Harness([MISSING, WAITING], address_answers()).run()
        self.assertEqual(h.lines[-4:], [
            "api: https://demo-api.run.app",
            "api: https://%s (waiting for the certificate)" % API_HOST,
            "web: https://demo-web.run.app",
            "web: https://%s (waiting for the certificate)" % WEB_HOST])
        # Ready: no mark. Not made, needing attention or not read: no line at all.
        ready = aplan(None, ("ready", "missing"), ("ready", "missing"))
        h = Harness([ready], {}, args={}).run()
        self.assertEqual([l for l in h.lines if "aleogr.dev" in l],
                         ["api: https://%s" % API_HOST])
        # With the database: the address has its /db line under the service's.
        d = copy.deepcopy(ADDRESS_DECL)
        d["components"][1]["database"] = True
        p = aplan(None, ("ready", "waiting"), ("ready", "ready"))
        p.reads.decl = PP.Declaration(d)
        h = Harness([p], {}, args={}).run()
        self.assertEqual(h.lines[-6:], [
            "api: https://demo-api.run.app", "api: https://" + API_HOST,
            "web: https://demo-web.run.app",
            "web: https://%s (waiting for the certificate)" % WEB_HOST,
            "web: https://demo-web.run.app/db",
            "web: https://%s/db (waiting for the certificate)" % WEB_HOST])

    def test_without_confirm_nothing_is_called_and_the_names_are_announced(self):
        h = Harness([MISSING], address_answers(), args={}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"], [skill.item("confirm", skill.CONFIRM_HOW)])
        said = [l for l in h.lines if l.startswith("With confirm=yes")]
        self.assertEqual(len(said), 1)
        self.assertIn("the addresses of the components (a domain mapping and a DNS record "
                      "for each), whose names become public", said[0])
        # Also when the addresses come after services this same run creates.
        follows = aplan(rows_=address_rows(services=("missing: api, web", "create"),
                                           addresses=(PP.ADDRESSES_FOLLOW, "none")),
                        mapping=(None, None), record=(None, None))
        h = Harness([follows], address_answers(), args={}).run()
        self.assertEqual(h.calls, [])
        self.assertIn("whose names become public",
                      [l for l in h.lines if l.startswith("With confirm=yes")][0])

    def test_only_when_the_rows_action_is_create(self):
        # (Stage 5b: or `fix by hand` beside a host that is plainly missing, below. Here
        # the host beside the one that needs attention has nothing missing.)
        made = (("waiting", "waiting"), ("ready", "ready"))
        unread = ((None, None), (None, None))
        for row, pending, pieces in (
                (("as declared", "none"), [], (("ready", "ready"), ("ready", "ready"))),
                (("waiting for the certificate: " + BOTH, "none"), [], made),
                (("needs attention: " + API_HOST, "fix by hand"),
                 [skill.item("address: " + API_HOST, "x")],
                 (("other", "waiting"), ("ready", "ready"))),
                ((PP.WAITS_FOR_KEY, PP.PREPARE_PLATFORM), [skill.item("dns key", PP.KEY_HOW)],
                 unread),
                ((PP.ADDRESSES_FOLLOW, "none"), [], unread),
                ((PP.NOT_CHECKED_MERGE, "none"), [], unread)):
            with self.subTest(row=row):
                # Another row acts, so the run reaches the environment's sub-steps.
                rows_ = address_rows(addresses=row,
                                     ci_secrets=("missing: GCP_IMAGE_PATH", "set"))
                p = aplan(rows_=rows_, pending=pending, mapping=pieces[0],
                          record=pieces[1])
                h = Harness([p], address_answers(**{"github_variables-set": res("updated")})
                            ).run()
                self.assertEqual(names(h), ["github_variables-set"])
                for x in pending:
                    self.assertIn(x, h.block["pending"])

    def test_the_key_not_ready_alone_ends_pending_with_nothing_made(self):
        p = aplan((PP.WAITS_FOR_KEY, PP.PREPARE_PLATFORM), (None, None), (None, None),
                  pending=[skill.item("dns key", PP.KEY_HOW)])
        h = Harness([p], address_answers()).run()
        self.assertEqual(h.calls, [])
        self.assertEqual((h.block["status"], h.block["pending"]),
                         ("pending", [skill.item("dns key", PP.KEY_HOW)]))

    def test_a_blocked_mapping_gets_no_record_and_the_other_host_does(self):
        blocked = setup("created", api="blocked", pending=[
            {"item": API_HOST, "reason": "blocked",
             "how": "turn the login of the service demo-api on and remove any public access "
                    "(gcp_deploy-setup mode=apply does both), then run gcp_address-setup "
                    "again with the same arguments"}],
            answer=["A mapping costs nothing.",
                    "The address %s was not mapped: the login of its service demo-api is "
                    "not on." % API_HOST, "Mapped the address %s to the service demo-web."
                    % WEB_HOST])
        h = Harness([MISSING, MISSING], address_answers(**{
            "gcp_address-setup": blocked, "cloudflare_record-add": added(web="created")})
        ).run()
        self.assertEqual(h.called("cloudflare_record-add")[0][1]["hosts"], WEB_HOST)
        self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        self.assertIn("The address %s was not mapped: the login of its service demo-api is "
                      "not on." % API_HOST, h.lines)
        self.assertNotIn("Mapped the address %s to the service demo-web." % WEB_HOST, h.lines)
        self.assertIn(skill.ADDRESSES_NOT_ALL_MADE, h.lines)
        self.assertEqual(h.block["pending"], [skill.item(
            "address: " + API_HOST,
            "turn the login of the service demo-api on and remove any public access "
            "(gcp_deploy-setup mode=apply does both); then run /aleogr:project-apply "
            "confirm=yes")])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(len(h.plan_calls), 2)  # the last plan still runs

    def test_a_result_is_read_by_its_hosts_never_by_its_status(self):
        # Every status with a host that has no mapping: that host never gets a record.
        for status in ("created", "unchanged", "failed"):
            for bad in ("blocked", "other", "refused", "failed"):
                with self.subTest(status=status, bad=bad):
                    r = setup(status, api=bad, web="waiting")
                    h = Harness([MISSING, MISSING], address_answers(**{
                        "gcp_address-setup": r,
                        "cloudflare_record-add": added(web="created")})).run()
                    self.assertEqual(h.called("cloudflare_record-add")[0][1]["hosts"],
                                     WEB_HOST)
                    self.assertEqual([x["item"] for x in h.block["pending"]],
                                     ["address: " + API_HOST])
        # No host mapped: the record skill is not invoked at all.
        for bad in ("blocked", "other", "refused", "failed"):
            h = Harness([MISSING], address_answers(**{
                "gcp_address-setup": setup("failed" if bad == "failed" else "unchanged",
                                           api=bad, web=bad)})).run()
            self.assertEqual(h.called("cloudflare_record-add"), [])
            self.assertEqual(h.block["status"], "failed" if bad == "failed" else "pending")
            self.assertEqual(len(h.block["pending"]), 2)

    # -- finding 1: a mapping Google refused -----------------------------------

    COMMAND = ("gcloud beta run domain-mappings delete --domain=%s --region=us-central1 "
               "--project=%s" % (API_HOST, PID))
    REFUSED_HOW = ("Google refused the mapping of %s (the name may be in use by another "
                   "project or by another mapping): find where the name is mapped, remove "
                   "this mapping by hand (%s), then run gcp_address-setup again with the "
                   "same arguments" % (API_HOST, COMMAND))
    REFUSED_ANSWER = [
        "A mapping costs nothing.",
        "Google refused the mapping of the address %s to the service demo-api: the name "
        "may be in use by another project or by another mapping. The mapping stays there, "
        "serves nothing, and is removed by hand." % API_HOST,
        "The owner runs, by hand: " + COMMAND,
        "Mapped the address %s to the service demo-web." % WEB_HOST]

    def refused_setup(self, status="created", ran=(), web="created"):
        r = setup(status, api="refused", web=web, answer=self.REFUSED_ANSWER, pending=[
            {"item": API_HOST, "reason": "refused", "how": self.REFUSED_HOW}])
        r["outputs"]["createRan"] = list(ran)
        return r

    def test_a_refused_mapping_gets_no_record_and_the_other_host_does(self):
        h = Harness([MISSING, MISSING], address_answers(**{
            "gcp_address-setup": self.refused_setup(ran=[API_HOST, WEB_HOST]),
            "cloudflare_record-add": added(web="created")})).run()
        # No record for the refused host: it is not even named to the record skill.
        self.assertEqual([c[1]["hosts"] for c in h.called("cloudflare_record-add")],
                         [WEB_HOST])
        self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        self.assertIn(self.REFUSED_ANSWER[1], h.lines)
        self.assertIn("The owner runs, by hand: " + self.COMMAND, h.lines)
        self.assertIn(skill.ADDRESSES_NOT_ALL_MADE, h.lines)
        self.assertEqual(h.block["pending"], [skill.item(
            "address: " + API_HOST,
            "Google refused the mapping of %s (the name may be in use by another project "
            "or by another mapping): find where the name is mapped, remove this mapping by "
            "hand (%s); then run /aleogr:project-apply confirm=yes" % (API_HOST, self.COMMAND))])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup",
                                    "cloudflare_record-add"], "the delete is text only")

    def test_a_create_that_ran_and_was_refused_is_a_change_and_a_failure(self):
        # The only host: its create ran (exit 0) and is read back refused. No record, and
        # the run does not end as if nothing had been done.
        r = self.refused_setup("failed", ran=[API_HOST], web="refused")
        h = Harness([MISSING, MISSING], address_answers(**{"gcp_address-setup": r})).run()
        self.assertEqual(h.called("cloudflare_record-add"), [])
        self.assertNotIn("gcp_address-setup: created", h.lines)
        self.assertEqual(h.block["status"], "updated")  # a create ran: step 5 runs
        self.assertEqual(len(h.plan_calls), 2)
        # Refused without a create of this run: nothing changed, the owner's to do.
        r = self.refused_setup("unchanged", web="refused")
        h = Harness([MISSING], address_answers(**{"gcp_address-setup": r})).run()
        self.assertEqual(h.called("cloudflare_record-add"), [])
        self.assertEqual(h.block["status"], "pending")

    def test_a_failed_create_of_one_host_gets_no_record_and_the_other_goes_on(self):
        failed = setup("created", api="failed", pending=[
            {"item": API_HOST, "reason": "failed",
             "how": "read the state (gcp_address-describe with the same addresses), fix "
                    "what the answer names, then run gcp_address-setup again with the same "
                    "arguments"}],
            answer=["The address %s could not be mapped to the service demo-api." % API_HOST])
        h = Harness([MISSING, MISSING], address_answers(**{
            "gcp_address-setup": failed, "cloudflare_record-add": added(web="created")})
        ).run()
        self.assertEqual([c[1]["hosts"] for c in h.called("cloudflare_record-add")],
                         [WEB_HOST])
        self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        self.assertEqual([x["item"] for x in h.block["pending"]], ["address: " + API_HOST])
        self.assertEqual(h.block["status"], "updated")

    def test_the_plan_after_a_failed_create_makes_no_record_for_the_refused_host(self):
        # The next run: the plan reads what the failed create left (refused), so the row
        # needs attention and nothing of an address is invoked: no create, no record.
        left = aplan(("needs attention: " + API_HOST, "fix by hand"),
                     ("refused", "waiting"), ("missing", "ready"),
                     pending=[skill.item("address: " + API_HOST, "x")])
        self.assertEqual([a["state"] for a in left.outputs["addresses"]],
                         ["needs attention", "waiting for the certificate"])
        h = Harness([left], address_answers()).run()
        self.assertEqual(h.calls, [])
        self.assertIn(skill.item("address: " + API_HOST, "x"), h.block["pending"])
        self.assertEqual(h.block["status"], "pending")
        # ... and the other host, already made, is listed with its mark.
        self.assertIn("web: https://%s (waiting for the certificate)" % WEB_HOST, h.lines)
        self.assertEqual([l for l in h.lines if API_HOST in l and l.startswith("api:")], [])

    # -- finding 5: a POST that ran and is not the tooling's record --------------

    def test_a_post_that_ran_and_is_read_back_other_is_a_change_and_a_failure(self):
        r = res("failed", key="ready", created=[], posted=[API_HOST],
                hosts=[{"host": API_HOST, "record": "failed", "differs": ["proxied"]},
                       {"host": WEB_HOST, "record": "ready"}],
                answer=["A record was written for %s in this run." % API_HOST],
                pending=[{"item": "record: " + API_HOST, "reason": "manual", "how": "x"}])
        h = Harness([MISSING, MISSING], address_answers(**{"cloudflare_record-add": r})).run()
        self.assertIn("A record was written for %s in this run." % API_HOST, h.lines)
        self.assertNotIn("cloudflare_record-add: created", h.lines)
        self.assertEqual(h.block["pending"], [skill.item(
            "address: " + API_HOST, skill.RECORD_FAILED_HOW % API_HOST)])
        self.assertEqual(len(h.plan_calls), 2, "the POST ran: the last plan is made")

    def test_a_setup_that_gives_no_state_per_host_stops_before_the_records(self):
        for r in (res("failed", answer=["The mapping of the address x could not be read."],
                      addresses=[]),
                  res("created", addresses=[{"host": API_HOST, "state": "created"}]),
                  res("unchanged", addresses=[
                      {"host": API_HOST, "state": "ready"},
                      {"host": WEB_HOST, "state": "would-create"}]),
                  res("unchanged")):
            h = Harness([MISSING], address_answers(**{"gcp_address-setup": r})).run()
            self.assertEqual(h.called("cloudflare_record-add"), [])
            self.assertIn(skill.ADDRESSES_NOT_READ, h.lines)
            self.assertEqual(h.block["pending"][0], skill.item("addresses",
                                                               skill.ADDRESSES_HOW))

    def test_the_shared_project_is_found_before_anything_is_made(self):
        for r, sentence in (
                (res(exists=False), skill.ADDRESSES_SHARED_NOT_READY),
                (res("failed", answer=["More than one GCP project carries them."]),
                 skill.SHARED_AMBIGUOUS),
                (res("failed", answer=["gcloud failed."]), skill.SHARED_UNREADABLE)):
            h = Harness([MISSING], address_answers(**{"gcp_environment-describe": r})).run()
            self.assertEqual(names(h), ["gcp_environment-describe"])  # no mapping, no record
            self.assertIn(sentence, h.lines)
            self.assertNotIn(SHARED, " ".join(h.lines))

    def test_the_key_not_ready_at_the_records(self):
        # The plan read the key as ready and the record skill no longer does: the mappings
        # exist, no record is made, and the item is the key's.
        for key in ("not stored", "refused"):
            h = Harness([MISSING, MISSING], address_answers(**{
                "cloudflare_record-add": res("unchanged", key=key, hosts=[], created=[],
                                             answer=["The DNS key is not stored: the secret "
                                                     "x of the project %s." % SHARED])})).run()
            self.assertIn(skill.KEY_NOT_READY, h.lines)
            self.assertIn(skill.item("dns key", skill.KEY_NOT_READY_HOW), h.block["pending"])
            self.assertNotIn("cloudflare_record-add: created", h.lines)
            self.assertNotIn(SHARED, " ".join(h.lines) + str(h.block))

    def test_a_record_run_that_failed_names_no_id(self):
        for r in (res("failed", key=None, hosts=[], created=[],
                      answer=["The secret x of the project %s could not be read." % SHARED]),
                  res("failed", key="ready", hosts=[], created=[], answer=["x"]),
                  res("created", key="ready", created=[API_HOST],
                      hosts=[{"host": API_HOST, "record": "created"}])):
            h = Harness([MISSING, MISSING], address_answers(**{"cloudflare_record-add": r})
                        ).run()
            self.assertIn(skill.RECORDS_NOT_MADE, h.lines)
            self.assertIn(skill.item("addresses", skill.ADDRESSES_HOW), h.block["pending"])
            self.assertNotIn(SHARED, " ".join(h.lines) + str(h.block))

    def test_a_record_that_is_not_the_toolings_or_failed(self):
        how = ("look at the record of the name %s in the DNS zone aleogr.dev, in "
               "Cloudflare's dashboard, and remove or change it by hand" % WEB_HOST)
        other = added("created", api="created", web="other",
                      pending=[{"item": "record: " + WEB_HOST, "reason": "manual", "how": how}],
                      answer=["Created the record of %s." % API_HOST,
                              "%s has a DNS record that is not the one the tooling makes."
                              % WEB_HOST])
        h = Harness([MISSING, MISSING], address_answers(**{"cloudflare_record-add": other})
                    ).run()
        self.assertEqual(h.block["pending"], [skill.item(
            "address: " + WEB_HOST, how + "; then run /aleogr:project-apply confirm=yes")])
        self.assertIn("%s has a DNS record that is not the one the tooling makes." % WEB_HOST,
                      h.lines)
        self.assertIn("cloudflare_record-add: created", h.lines)  # api's was made
        # A failed host: the status is failed while another host was created.
        failed = added("failed", api="failed", web="created",
                       answer=["The record of %s could not be created." % API_HOST])
        h = Harness([MISSING, MISSING], address_answers(**{"cloudflare_record-add": failed})
                    ).run()
        self.assertIn("cloudflare_record-add: created", h.lines)
        self.assertEqual(h.block["pending"], [skill.item(
            "address: " + API_HOST, skill.RECORD_FAILED_HOW % API_HOST)])
        self.assertEqual(h.block["status"], "updated")

    def test_each_skill_only_for_what_the_plan_says_is_missing(self):
        # Every mapping exists: only the records' skill.
        p = aplan(("missing: " + BOTH, "create"), ("waiting", "ready"), ("missing", "missing"))
        h = Harness([p, WAITING], address_answers()).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "cloudflare_record-add"])
        self.assertEqual(h.called("cloudflare_record-add")[0][1]["hosts"],
                         "%s,%s" % (API_HOST, WEB_HOST))
        # Every record exists: only the mappings' skill.
        p = aplan(("missing: " + API_HOST, "create"), ("missing", "ready"), ("ready", "ready"))
        h = Harness([p, WAITING], address_answers(**{
            "gcp_address-setup": setup(api="created", web="ready")})).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup"])
        self.assertEqual(h.lines[0], "gcp_address-setup: created")

    def test_after_the_services_the_plan_is_made_again_first(self):
        first = aplan(rows_=address_rows(services=("missing: api, web", "create"),
                                         addresses=(PP.ADDRESSES_FOLLOW, "none")),
                      mapping=(None, None), record=(None, None))
        h = Harness([first, MISSING, WAITING], address_answers(**{
            "gcp_deploy-setup": res("created")})).run()
        self.assertEqual(names(h), ["gcp_deploy-setup", "gcp_environment-describe",
                                    "gcp_address-setup", "cloudflare_record-add"])
        self.assertEqual(len(h.plan_calls), 3)  # first, after the services, last
        self.assertEqual(h.lines[:3], ["gcp_deploy-setup: created",
                                       "gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        # The services not made as declared: no address.
        h = Harness([first, first], address_answers(**{
            "gcp_deploy-setup": res("failed", answer=["The service demo-api is still open."])
        })).run()
        self.assertEqual(names(h), ["gcp_deploy-setup"])
        # The plan after the services still shows them missing: no address either.
        h = Harness([first, first, first], address_answers(**{
            "gcp_deploy-setup": res("created")})).run()
        self.assertEqual(names(h), ["gcp_deploy-setup"])

    def test_before_the_database(self):
        d = copy.deepcopy(ADDRESS_DECL)
        d["components"][1]["database"] = True
        rows_ = list(ADDRESS_ROWS)
        rows_.insert(rows_.index(("addresses", "as declared", "none")) + 1,
                     ("database", "differs: settings", "update"))
        rows_[rows_.index(("addresses", "as declared", "none"))] = (
            "addresses", "missing: " + BOTH, "create")
        p = aplan(rows_=rows_, database={"name": "demo_dev", "instanceState": "running",
                                         "start": False, "components": ["web"]})
        p.reads.decl = PP.Declaration(d)
        h = Harness([p, WAITING], address_answers(**{
            "gcp_environment-describe": res(exists=True, projectId=SHARED,
                                            enabledServices=["sqladmin.googleapis.com"]),
            "gcp_deploy-setup": res("updated")})).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup",
                                    "cloudflare_record-add", "gcp_environment-describe",
                                    "gcp_deploy-setup"])

    def test_a_run_in_three_commands_carries_nothing_new(self):
        # One step per command: the mappings, then the records, then the last plan.
        mapped = aplan(("missing: " + BOTH, "create"), ("waiting", "waiting"),
                       ("missing", "missing"))
        answers = address_answers()
        h1 = Harness([MISSING], answers, ctx=FakeCtx(step=False)).run()
        self.assertEqual(names(h1), ["gcp_environment-describe", "gcp_address-setup"])
        self.assertEqual(h1.block["status"], "continue")
        self.assertEqual(h1.ctx.continued[0], skill.CONTINUE_LINE % "the DNS records")
        carry = h1.ctx.continued[1]
        self.assertEqual(carry["made"], ["gcp_address-setup: created"])
        self.assertEqual(set(carry), set(skill.new_carry()))  # no new field
        self.assertEqual(skill._valid_carry(carry), carry)
        h2 = Harness([mapped], answers, ctx=FakeCtx(step=False), carry=carry).run()
        self.assertEqual(names(h2), ["gcp_environment-describe", "cloudflare_record-add"])
        self.assertEqual(h2.ctx.continued[0], skill.CONTINUE_LINE % "the last plan")
        carry = h2.ctx.continued[1]
        self.assertEqual(skill._valid_carry(carry), carry)
        h3 = Harness([WAITING], answers, ctx=FakeCtx(step=False), carry=carry).run()
        self.assertEqual(h3.calls, [])
        # The same run in one command: the same lines and block.
        one = Harness([MISSING, WAITING], answers).run()
        self.assertEqual((h3.lines, h3.block), (one.lines, one.block))

    def test_a_skill_ended_by_a_limit_of_the_run(self):
        ctx = FakeCtx()
        cut = setup("created", api="created", web="failed")
        cut["data"] = {"waitRefused": True}
        h = Harness([MISSING], address_answers(**{"gcp_address-setup": cut}), ctx=ctx).run()
        self.assertEqual(h.block["status"], "continue")
        self.assertEqual(ctx.continued[1]["made"], ["gcp_address-setup: created"])
        self.assertTrue(ctx.continued[1]["cloudChanged"])
        self.assertEqual(h.called("cloudflare_record-add"), [])

    def test_the_lines_of_the_two_skills_may_be_carried(self):
        for line in ("gcp_address-setup: created", "cloudflare_record-add: created",
                     "cloudflare_record-add: failed"):
            self.assertTrue(skill.valid_line(line), line)
        self.assertFalse(skill.valid_line("cloudflare_record-add key=x: created"))
        self.assertFalse(skill.valid_line("cloudflare_zone-describe: created"))

    def test_the_proposal_says_the_names_become_public(self):
        def proposed(repository):
            plan = aplan(rows_=address_rows(declaration=("changed here", "propose"),
                                            addresses=(PP.NOT_CHECKED_MERGE, "none")),
                         mapping=(None, None), record=(None, None),
                         repositoryAddresses=repository, changed=[".aleogr/project.json"])
            return Harness([plan], {"github_pull-request-open": res(
                "created", pullRequest={"number": 7, "url": "https://x/pull/7"})}).run()
        for repository in ({}, {"api": "component"}, {"api": "project", "web": "project"},
                           None):
            with self.subTest(repository=repository):
                h = proposed(repository)
                self.assertEqual(h.called("github_pull-request-open")[0][1]["note"],
                                 skill.ADDRESS_WARNING)
                self.assertIn(skill.ADDRESS_WARNING, h.lines)
        # The repository already declares the same addresses: no warning.
        h = proposed({"api": "component", "web": "project"})
        self.assertNotIn("note", h.called("github_pull-request-open")[0][1])
        self.assertNotIn(skill.ADDRESS_WARNING, h.lines)

    # -- stage 5b: the tenants, and the hold rule relaxed -------------------------

    ACME = "acme.demo-dev.aleogr.dev"
    TENANT_DECL = dict(ADDRESS_DECL, environments={"dev": {"tenants": ["acme"]}})

    def tplan(self, row, pieces, **over):
        """A plan of TENANT_DECL: `pieces` is (mapping, record) of api, web and acme."""
        listed = []
        for (c, h, t), (m, rec) in zip((("api", API_HOST, None), ("web", WEB_HOST, None),
                                        ("web", self.ACME, "acme")), pieces):
            a = PP.Address(c, h, "demo-" + c, m, rec, []) if m else None
            x = {"component": c, "host": h, "url": "https://" + h,
                 "state": a.state if a else None, "mapping": m, "record": rec}
            if t:
                x.update(tenant=t, environment="dev")
            listed.append(x)
        o = dict(database=None, repositoryDatabaseComponents=[], addresses=listed,
                 repositoryAddresses={"api": "component", "web": "project"},
                 repositoryTenants=["acme"],
                 urls={"api": "https://demo-api.run.app", "web": "https://demo-web.run.app"})
        o.update(over)
        p = FakePlan(rows=address_rows(addresses=row), decl=self.TENANT_DECL, **o)
        p.reads.values.update(domain="aleogr.dev", dnsSecret="cloudflare-dns")
        return p

    @staticmethod
    def results(setup_states, record_states):
        """The two write skills' results for exactly the hosts named."""
        return {"gcp_environment-describe": SHARED_FOUND,
                "gcp_address-setup": res("created", addresses=[
                    {"host": h, "service": "s", "state": st} for h, st in setup_states]),
                "cloudflare_record-add": res(
                    "created", key="ready",
                    hosts=[{"host": h, "record": st} for h, st in record_states],
                    created=[h for h, st in record_states if st == "created"])}

    READY, MISSING_, WAITING_ = ("ready", "ready"), ("missing", "missing"), ("waiting", "ready")

    def test_a_tenants_mapping_and_record_are_made_as_a_components(self):
        first = self.tplan(("missing: " + self.ACME, "create"),
                           (self.READY, self.READY, self.MISSING_))
        last = self.tplan(("waiting for the certificate: " + self.ACME, "none"),
                          (self.READY, self.READY, self.WAITING_))
        every = [API_HOST, WEB_HOST, self.ACME]
        h = Harness([first, last], self.results(
            [(API_HOST, "ready"), (WEB_HOST, "ready"), (self.ACME, "created")],
            [(API_HOST, "ready"), (WEB_HOST, "ready"), (self.ACME, "created")])).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup",
                                    "cloudflare_record-add"])
        self.assertEqual(h.calls[1][1]["addresses"],
                         "%s=demo-api,%s=demo-web,%s=demo-web" % tuple(every))
        self.assertEqual(h.calls[2][1]["hosts"], ",".join(every))
        self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        self.assertEqual((h.block["status"], h.block["pending"]), ("updated", []))

    def test_a_tenants_address_is_listed_after_its_holders_lines(self):
        d = copy.deepcopy(self.TENANT_DECL)
        d["environments"]["dev"]["tenants"] = ["acme", "globex"]
        d["components"][1]["database"] = True
        globex = "globex.demo-dev.aleogr.dev"
        p = self.tplan(("waiting for the certificate: " + self.ACME, "none"),
                       (self.READY, self.READY, self.WAITING_))
        p.outputs["addresses"].append({
            "component": "web", "host": globex, "url": "https://" + globex,
            "state": "as declared", "mapping": "ready", "record": "ready",
            "tenant": "globex", "environment": "dev"})
        p.reads.decl = PP.Declaration(d)
        h = Harness([p], {}, args={}).run()
        self.assertEqual(h.lines[h.lines.index("api: https://demo-api.run.app"):], [
            "api: https://demo-api.run.app", "api: https://" + API_HOST,
            "web: https://demo-web.run.app", "web: https://" + WEB_HOST,
            "web (acme): https://%s (waiting for the certificate)" % self.ACME,
            "web (globex): https://" + globex,
            # The database's lines: the service's and the component's own address, and
            # none for a tenant.
            "web: https://demo-web.run.app/db", "web: https://%s/db" % WEB_HOST])
        # A tenant never takes its holder's line, whatever their order or states: the
        # holder not made yet, the tenant ready.
        p = self.tplan(("missing: " + WEB_HOST, "create"),
                       (self.READY, self.MISSING_, self.READY))
        h = Harness([p], {}, args={}).run()
        self.assertEqual([l for l in h.lines if "aleogr.dev" in l and "confirm" not in l
                          and not l.startswith("With")],
                         ["api: https://" + API_HOST,
                          "web (acme): https://" + self.ACME])
        # A tenant that is missing, needs attention or was not read has no line.
        for pieces in (self.MISSING_, ("other", "ready"), ("ready", "other"), (None, None)):
            p = self.tplan(("as declared", "none"), (self.READY, self.READY, pieces))
            h = Harness([p], {}, args={}).run()
            self.assertEqual([l for l in h.lines if "(acme)" in l], [])

    ATTENTION_ITEM = skill.item("address: " + API_HOST, "the address x is to fix by hand")

    def test_a_missing_host_is_made_while_another_needs_attention(self):
        # api needs attention; the tenant is plainly missing: it IS made, mapping then
        # record, and api is named to neither skill.
        for bad in (("other", "ready"), ("refused", "ready"), ("refused", "missing"),
                    ("ready", "other"), ("missing", "other"), ("waiting", "other"),
                    ("other", "other"), ("other", "missing")):
            with self.subTest(api=bad):
                row = ("needs attention: " + API_HOST, "fix by hand")
                first = self.tplan(row, (bad, self.READY, self.MISSING_),
                                   pending=[self.ATTENTION_ITEM])
                last = self.tplan(row, (bad, self.READY, self.WAITING_),
                                  pending=[self.ATTENTION_ITEM])
                h = Harness([first, last], self.results(
                    [(WEB_HOST, "ready"), (self.ACME, "created")],
                    [(WEB_HOST, "ready"), (self.ACME, "created")])).run()
                self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup",
                                            "cloudflare_record-add"])
                self.assertEqual(h.calls[1][1]["addresses"],
                                 "%s=demo-web,%s=demo-web" % (WEB_HOST, self.ACME))
                self.assertEqual(h.calls[2][1]["hosts"],
                                 "%s,%s" % (WEB_HOST, self.ACME))
                for _name, a, _ro in h.calls:
                    self.assertNotIn(API_HOST, " ".join(a.values()))
                self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                               "cloudflare_record-add: created"])
                # The run made something and the owner's item is still there.
                self.assertEqual((h.block["status"], h.block["pending"]),
                                 ("updated", [self.ATTENTION_ITEM]))
                self.assertNotIn(skill.ADDRESSES_NOT_ALL_MADE, h.lines)
                self.assertEqual(len(h.plan_calls), 2)

    def test_only_the_record_of_a_missing_host_beside_one_that_needs_attention(self):
        row = ("needs attention: " + API_HOST, "fix by hand")
        first = self.tplan(row, (("other", "ready"), self.READY, ("waiting", "missing")),
                           pending=[self.ATTENTION_ITEM])
        h = Harness([first, first], self.results(
            [], [(WEB_HOST, "ready"), (self.ACME, "created")])).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "cloudflare_record-add"])
        self.assertEqual(h.calls[1][1]["hosts"], "%s,%s" % (WEB_HOST, self.ACME))

    def test_a_host_that_needs_attention_alone_makes_nothing(self):
        # Nothing beside it is missing: the run ends at its first plan, as before.
        row = ("needs attention: " + API_HOST, "fix by hand")
        for others in ((self.READY, self.READY), (self.READY, self.WAITING_)):
            p = self.tplan(row, (("refused", "missing"),) + others,
                           pending=[self.ATTENTION_ITEM])
            h = Harness([p], self.results([], [])).run()
            self.assertEqual(h.calls, [])
            self.assertEqual((h.block["status"], h.block["pending"]),
                             ("pending", [self.ATTENTION_ITEM]))
            self.assertEqual(len(h.plan_calls), 1)

    def test_a_host_that_needs_attention_is_never_given_to_a_write_skill(self):
        # Every pair of states the plan can read for one host (api), beside a tenant
        # that is missing: api is named to a write skill only when nothing of it needs
        # attention.
        for mapping in PP.MAPPING_STATES:
            for record in PP.RECORD_STATES:
                with self.subTest(mapping=mapping, record=record):
                    a = PP.Address("api", API_HOST, "demo-api", mapping, record, [])
                    row = ("%s: %s" % (a.state, API_HOST), PP.ADDRESS_ACTIONS[a.state])
                    if a.state != PP.ATTENTION:
                        row = ("missing: " + self.ACME, "create")
                    p = self.tplan(row, ((mapping, record), self.READY, self.MISSING_))

                    h = Echo([p, p], {"gcp_environment-describe": SHARED_FOUND}).run()
                    written = " ".join(
                        " ".join(a_.values()) for n, a_, _ro in h.calls
                        if n in ("gcp_address-setup", "cloudflare_record-add"))
                    self.assertIn(self.ACME, written)
                    allowed = (mapping in ("missing", "ready", "waiting")
                               and record in ("missing", "ready"))
                    self.assertEqual(API_HOST in written, allowed)
                    self.assertEqual(allowed, a.state != PP.ATTENTION)

    def test_the_check_right_before_each_write_refuses_such_a_host(self):
        ok = {"mapping": "missing", "record": "missing"}
        skill.Apply.only_writable({"a": ok, "b": {"mapping": "waiting", "record": "ready"}},
                                  ["a", "b"])
        for bad in ({"mapping": "other", "record": "ready"},
                    {"mapping": "refused", "record": "missing"},
                    {"mapping": "blocked", "record": "missing"},
                    {"mapping": "ready", "record": "other"},
                    {"mapping": "ready", "record": "owner"},
                    {"mapping": None, "record": None}, None, "x", {}):
            with self.subTest(bad=bad):
                self.assertFalse(skill.writable(bad))
                with self.assertRaises(AssertionError):
                    skill.Apply.only_writable({"a": ok, "b": bad}, ["a", "b"])
        with self.assertRaises(AssertionError):
            skill.Apply.only_writable({"a": ok}, ["a", "c"])  # a host the plan did not read
        with self.assertRaises(AssertionError):
            skill.Apply.only_writable({"a": ok}, [])
        # The two calls of the sub-step are each right after that check.
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for name, hosts in (("gcp_address-setup", "names"),
                            ("cloudflare_record-add", "mapped")):
            call = 'r = self.call(%s, "%s",' % ("CLOUD" if "gcp" in name else "DNS", name)
            self.assertEqual(text.count(call), 1)
            before = text[:text.index(call)].rstrip().splitlines()[-1].strip()
            self.assertEqual(before, "self.only_writable(planned, %s)" % hosts)

    def test_a_host_blocked_in_this_run_beside_one_that_needs_attention(self):
        # The tenant's own service is found open by the setup: blocked, no record for
        # it; web's record (missing) is still made, and api is never named.
        row = ("needs attention: " + API_HOST, "fix by hand")
        first = self.tplan(row, (("other", "ready"), ("waiting", "missing"), self.MISSING_),
                           pending=[self.ATTENTION_ITEM])
        r = self.results([(WEB_HOST, "waiting"), (self.ACME, "blocked")],
                         [(WEB_HOST, "created")])
        r["gcp_address-setup"]["status"] = "unchanged"
        r["gcp_address-setup"]["pending"] = [{"item": self.ACME, "reason": "blocked",
                                              "how": "turn the login on"}]
        h = Harness([first, first], r).run()
        self.assertEqual(h.called("cloudflare_record-add")[0][1]["hosts"], WEB_HOST)
        self.assertEqual([x["item"] for x in h.block["pending"]],
                         ["address: " + self.ACME])
        self.assertIn(skill.ADDRESSES_NOT_ALL_MADE, h.lines)

    def test_without_confirm_the_missing_host_is_announced_beside_the_attention(self):
        row = ("needs attention: " + API_HOST, "fix by hand")
        p = self.tplan(row, (("other", "ready"), self.READY, self.MISSING_),
                       pending=[self.ATTENTION_ITEM])
        h = Harness([p], self.results([], []), args={}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"], [skill.item("confirm", skill.CONFIRM_HOW)])
        self.assertIn("whose names become public",
                      [l for l in h.lines if l.startswith("With confirm=yes")][0])

    def test_makes_addresses_by_the_plan(self):
        row = ("needs attention: " + API_HOST, "fix by hand")
        yes = self.tplan(row, (("other", "ready"), self.READY, self.MISSING_))
        no = self.tplan(row, (("other", "missing"), self.READY, self.WAITING_))
        self.assertTrue(skill.makes_addresses(yes))
        self.assertFalse(skill.makes_addresses(no))
        self.assertTrue(skill.makes_addresses(MISSING))
        self.assertFalse(skill.makes_addresses(WAITING))
        self.assertFalse(skill.makes_addresses(FakePlan()))
        addresses = [r for r in yes.items if r[0] == "addresses"][0]
        self.assertFalse(skill.owner_row(yes, addresses))
        self.assertTrue(skill.owner_row(no, addresses))
        # Every other owner's row is the owner's, whatever the addresses are.
        self.assertTrue(skill.owner_row(yes, ("registry", "in another region",
                                              "fix by hand")))
        self.assertTrue(skill.owner_row(yes, ("services", "waits for the login",
                                              "prepare the login")))
        self.assertTrue(skill.owner_row(yes, ("addresses", PP.WAITS_FOR_KEY,
                                              PP.PREPARE_PLATFORM)))

    # -- stage 5b: the sentence of an address that needs attention, once ----------

    def test_the_sentence_of_an_address_that_needs_attention_is_printed_once(self):
        how = PP.MAPPING_REFUSED_HOW % (API_HOST, "demo-api", API_HOST, "us-central1", PID)
        line = PP.ADDRESS_BY_HAND_LINE % skill._capital(how)
        owner_how = PP.RECORD_OWNER_HOW % (WEB_HOST, "aleogr.dev", "demo")
        owner_line = PP.ADDRESS_OWNER_LINE % skill._capital(owner_how)
        items = [skill.item("address: " + API_HOST, how),
                 skill.item("address: " + WEB_HOST, owner_how)]
        p = aplan(("needs attention: " + BOTH, "fix by hand"), ("refused", "ready"),
                  ("ready", "other"), pending=items)

        class WithTable(TestApply):
            def table_lines(self, plan):
                return ["| addresses | needs attention | fix by hand |", "", line,
                        owner_line, "", "1 item has an action other than none"]

        h = Harness([p], {})
        apply = WithTable(h.args, h.ctx, h.carry, plan_fn=h.plan, call_fn=h.call)
        result = apply.run()
        lines = list(result.lines)
        self.assertEqual(lines.count(line), 1)
        self.assertEqual(lines.count(owner_line), 1)
        self.assertNotIn(how, lines)
        self.assertNotIn(owner_how, lines)
        text = "\n".join(lines).lower()
        self.assertEqual(text.count(how.lower()), 1)
        self.assertEqual(text.count(owner_how.lower()), 1)
        # The items keep their `how` in the block.
        self.assertEqual(result.block["pending"], items)

    def test_every_other_how_is_still_printed(self):
        # An address item whose text no line says (this run's own stop) is printed, and
        # so is every other row's item, also when a line under the table says the same.
        how = PP.MAPPING_REFUSED_HOW % (API_HOST, "demo-api", API_HOST, "us-central1", PID)
        registry = skill.item("registry", "the image repository demo exists in x")
        login = skill.item("login", PP.LOGIN_HOW)
        own = skill.item("address: " + WEB_HOST, "turn the login on; then run "
                                                  "/aleogr:project-apply confirm=yes")
        p = aplan(("needs attention: " + API_HOST, "fix by hand"), ("refused", "ready"),
                  ("ready", "ready"),
                  pending=[registry, login, skill.item("address: " + API_HOST, how), own])

        class WithTable(TestApply):
            def table_lines(self, plan):
                return ["<table>", "",
                        "The image repository demo exists in x. The owner does this by "
                        "hand: project-apply does not.",
                        PP.ADDRESS_BY_HAND_LINE % skill._capital(how)]

        h = Harness([p], {})
        result = WithTable(h.args, h.ctx, h.carry, plan_fn=h.plan, call_fn=h.call).run()
        lines = list(result.lines)
        self.assertEqual([l for l in lines if l in (registry["how"], login["how"], how,
                                                    own["how"])],
                         [registry["how"], login["how"], own["how"]])
        self.assertTrue(skill.said_in(["X y. The owner does this by hand."], "x y"))
        self.assertFalse(skill.said_in(["X y, and more. Z."], "x y"))
        self.assertFalse(skill.said_in(["Another line.", ""], "x y"))

    def test_the_proposal_warns_for_a_tenant_the_repository_does_not_name(self):
        def proposed(repository_tenants, declared=("acme",)):
            d = dict(ADDRESS_DECL, environments={"dev": {"tenants": list(declared)}
                                                 if declared else {}})
            plan = aplan(rows_=address_rows(declaration=("changed here", "propose"),
                                            addresses=(PP.NOT_CHECKED_MERGE, "none")),
                         mapping=(None, None), record=(None, None),
                         repositoryTenants=repository_tenants,
                         changed=[".aleogr/project.json"])
            plan.reads.decl = PP.Declaration(d)
            return Harness([plan], {"github_pull-request-open": res(
                "created", pullRequest={"number": 7, "url": "https://x/pull/7"})}).run()
        for repository_tenants in ([], ["globex"], None):
            h = proposed(repository_tenants)
            self.assertEqual(h.called("github_pull-request-open")[0][1]["note"],
                             skill.ADDRESS_WARNING)
        # The repository names it already, or the folder names none: no warning.
        for repository_tenants, declared in ((["acme"], ("acme",)),
                                             (["globex", "acme"], ("acme",)),
                                             (["acme"], ())):
            h = proposed(repository_tenants, declared)
            self.assertNotIn("note", h.called("github_pull-request-open")[0][1])

    def test_the_three_warnings_fit_the_note_together(self):
        note = " ".join([skill.PROPOSAL_WARNING, skill.DATABASE_WARNING,
                         skill.ADDRESS_WARNING])
        self.assertLessEqual(len(note), 300)  # the limit of github_pull-request-open's note
        self.assertEqual(skill.ADDRESS_WARNING,
                         "Applying this after the merge makes the addresses public names.")

    def test_the_owners_items_of_the_addresses_follow_a_proposal(self):
        key = skill.item("dns key", PP.KEY_HOW)
        plan = aplan(rows_=address_rows(ci=("differs", "generate"),
                                        addresses=(PP.WAITS_FOR_KEY, PP.PREPARE_PLATFORM)),
                     mapping=(None, None), record=(None, None), generate=True,
                     pending=[key], changed=[])
        h = Harness([plan, plan], {
            "github_ci-setup": res("updated"),
            "github_pull-request-open": res(
                "created", pullRequest={"number": 7, "url": "https://x/pull/7"})}).run()
        self.assertIn(key, h.block["pending"])

    def test_host_lines_match_a_whole_host(self):
        r = res(answer=["The address demo-dev.aleogr.dev was not mapped.",
                        "The address demo-dev.aleogr.dev.example was other.",
                        "x-demo-dev.aleogr.dev is another.", "A mapping costs nothing.",
                        "Mapped demo-dev.aleogr.dev."])
        self.assertEqual(skill.host_lines(r, "demo-dev.aleogr.dev"),
                         ["The address demo-dev.aleogr.dev was not mapped.",
                          "Mapped demo-dev.aleogr.dev."])


# ---------------------------------------------------------------------------
# The review of part 3a: a run that takes more than one command

import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

# ---------------------------------------------------------------------------
# Many tenants in one run: the hosts five at a time (review of stage 5b, finding 5)


def tenant_host(t):
    return "%s.demo-dev.aleogr.dev" % t


def many(tenants, pieces=None, row=None, **over):
    """A plan of ADDRESS_DECL with `tenants`: each host's (mapping, record), by host;
    api and web are ready and a tenant is missing unless `pieces` says otherwise."""
    pieces = pieces or {}
    decl = dict(ADDRESS_DECL, environments={"dev": {"tenants": list(tenants)}})
    listed = []
    for c, h, t in [("api", API_HOST, None), ("web", WEB_HOST, None)] + [
            ("web", tenant_host(t), t) for t in tenants]:
        m, rec = pieces.get(h, ("missing", "missing") if t else ("ready", "ready"))
        a = PP.Address(c, h, "demo-" + c, m, rec, []) if m else None
        x = {"component": c, "host": h, "url": "https://" + h,
             "state": a.state if a else None, "mapping": m, "record": rec}
        if t:
            x.update(tenant=t, environment="dev")
        listed.append(x)
    states = [x["state"] for x in listed]
    if row is None:
        if PP.ATTENTION in states:
            row = ("needs attention: x", "fix by hand")
        elif PP.MISSING in states:
            row = ("missing: x", "create")
        else:
            row = ("waiting for the certificate: x", "none")
    o = dict(database=None, repositoryDatabaseComponents=[], addresses=listed,
             repositoryAddresses={"api": "component", "web": "project"},
             repositoryTenants=list(tenants),
             urls={"api": "https://demo-api.run.app", "web": "https://demo-web.run.app"})
    o.update(over)
    p = FakePlan(rows=address_rows(addresses=row), decl=decl, **o)
    p.reads.values.update(domain="aleogr.dev", dnsSecret="cloudflare-dns")
    return p


def writes(h):
    """[(skill, [host, ...])] of the two write skills, in the order they were called."""
    out = []
    for name, a, _ro in h.calls:
        if name == "gcp_address-setup":
            out.append((name, [x.split("=")[0] for x in a["addresses"].split(",")]))
        elif name == "cloudflare_record-add":
            out.append((name, a["hosts"].split(",")))
    return out


SEVEN = ["t%d" % n for n in range(1, 8)]
T = dict((t, tenant_host(t)) for t in ["t%d" % n for n in range(1, 21)])
WAITING_PIECES = ("waiting", "ready")


class TestAddressBatches(unittest.TestCase):
    def test_the_batches_are_of_five_hosts_in_their_order(self):
        self.assertEqual(skill.ADDRESS_BATCH, 5)
        self.assertEqual(skill.address_batches([]), [])
        self.assertEqual(skill.address_batches(range(5)), [[0, 1, 2, 3, 4]])
        self.assertEqual(skill.address_batches(range(6)), [[0, 1, 2, 3, 4], [5]])
        self.assertEqual([len(b) for b in skill.address_batches(range(22))], [5, 5, 5, 5, 2])
        self.assertEqual(sum(skill.address_batches(range(22)), []), list(range(22)))

    def test_seven_missing_tenants_are_made_in_two_batches(self):
        last = many(SEVEN, dict((T[t], WAITING_PIECES) for t in SEVEN))
        h = Echo([many(SEVEN), last], {"gcp_environment-describe": SHARED_FOUND}).run()
        first = [API_HOST, WEB_HOST, T["t1"], T["t2"], T["t3"]]
        second = [T["t4"], T["t5"], T["t6"], T["t7"]]
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_address-setup",
                                    "cloudflare_record-add", "gcp_address-setup",
                                    "cloudflare_record-add"])
        self.assertEqual(writes(h), [("gcp_address-setup", first),
                                     ("cloudflare_record-add", first),
                                     ("gcp_address-setup", second),
                                     ("cloudflare_record-add", second)])
        # Each call, argument for argument.
        self.assertEqual(h.calls[1], ("gcp_address-setup", {
            "projectId": PID, "region": "us-central1", "project": "demo",
            "domain": "aleogr.dev", "mode": "apply",
            "addresses": "%s=demo-api,%s=demo-web,%s=demo-web,%s=demo-web,%s=demo-web"
                         % tuple(first)}, False))
        self.assertEqual(h.calls[2], ("cloudflare_record-add", {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo", "hosts": ",".join(first), "mode": "apply"}, False))
        self.assertEqual(h.calls[3], ("gcp_address-setup", {
            "projectId": PID, "region": "us-central1", "project": "demo",
            "domain": "aleogr.dev", "mode": "apply",
            "addresses": ",".join("%s=demo-web" % x for x in second)}, False))
        self.assertEqual(h.calls[4], ("cloudflare_record-add", {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo", "hosts": ",".join(second), "mode": "apply"}, False))
        # The shared project is read once, and each skill's line is printed once.
        self.assertEqual(h.lines[:2], ["gcp_address-setup: created",
                                       "cloudflare_record-add: created"])
        self.assertEqual([l for l in h.lines if l.endswith(": created")],
                         ["gcp_address-setup: created", "cloudflare_record-add: created"])
        self.assertEqual((h.block["status"], h.block["pending"]), ("updated", []))
        self.assertEqual(len(h.plan_calls), 2)

    def test_no_call_is_given_more_than_five_hosts(self):
        tenants = sorted(T, key=lambda t: int(t[1:]))
        self.assertEqual(len(tenants), common.MAX_TENANTS)
        h = Echo([many(tenants), many(tenants, dict((T[t], WAITING_PIECES) for t in T))],
                 {"gcp_environment-describe": SHARED_FOUND}).run()
        calls = writes(h)
        self.assertEqual([n for n, _ in calls],
                         ["gcp_address-setup", "cloudflare_record-add"] * 5)
        self.assertEqual([len(hosts) for _n, hosts in calls], [5, 5] * 4 + [2, 2])
        every = [API_HOST, WEB_HOST] + [T[t] for t in tenants]
        for skill_name in ("gcp_address-setup", "cloudflare_record-add"):
            given = sum([hosts for n, hosts in calls if n == skill_name], [])
            self.assertEqual(given, every)  # each host once, in the declaration's order
        self.assertEqual(len(h.called("gcp_environment-describe")), 1)

    def test_a_batch_with_nothing_missing_invokes_no_skill(self):
        tenants = sorted(T, key=lambda t: int(t[1:]))
        pieces = dict((T[t], WAITING_PIECES) for t in T)
        pieces[T["t9"]] = ("missing", "missing")     # the batch t9..t13
        pieces[T["t20"]] = ("waiting", "missing")    # the batch t19, t20: the record only
        h = Echo([many(tenants, pieces), many(tenants, dict((T[t], WAITING_PIECES)
                                                            for t in T))],
                 {"gcp_environment-describe": SHARED_FOUND}).run()
        third = [T["t%d" % n] for n in range(9, 14)]
        self.assertEqual(writes(h), [("gcp_address-setup", third),
                                     ("cloudflare_record-add", third),
                                     ("cloudflare_record-add", [T["t19"], T["t20"]])])

    def test_a_host_that_needs_attention_never_enters_a_batch(self):
        # api's mapping reaches another service, t3's was refused, t6's record is
        # another's: none of them is ever named, and the batches are made of the hosts
        # that may be written, five at a time.
        tenants = ["t%d" % n for n in range(1, 11)]
        for bad in (("other", "ready"), ("refused", "missing"), ("missing", "other"),
                    ("ready", "other")):
            with self.subTest(bad=bad):
                pieces = {API_HOST: bad, T["t3"]: bad, T["t6"]: bad}
                h = Echo([many(tenants, pieces)] * 2,
                         {"gcp_environment-describe": SHARED_FOUND}).run()
                first = [WEB_HOST, T["t1"], T["t2"], T["t4"], T["t5"]]
                second = [T["t7"], T["t8"], T["t9"], T["t10"]]
                self.assertEqual(writes(h), [("gcp_address-setup", first),
                                             ("cloudflare_record-add", first),
                                             ("gcp_address-setup", second),
                                             ("cloudflare_record-add", second)])
                for _name, a, _ro in h.calls:
                    for host in (API_HOST, T["t3"], T["t6"]):
                        self.assertNotIn(host, " ".join(a.values()))

    def test_the_run_continues_between_two_batches_and_makes_nothing_twice(self):
        made1 = dict((T[t], WAITING_PIECES) for t in ("t1", "t2", "t3"))
        done = dict((T[t], WAITING_PIECES) for t in SEVEN)
        shared = {"gcp_environment-describe": SHARED_FOUND}
        # The step limit passes during the first batch: its two calls are made (the
        # first step of a command is never held; the second was begun in time), and the
        # command continues before the second batch's first call.
        h1 = Echo([many(SEVEN)], shared, ctx=FakeCtx(step=[True, True, False])).run()
        first = [API_HOST, WEB_HOST, T["t1"], T["t2"], T["t3"]]
        self.assertEqual(writes(h1), [("gcp_address-setup", first),
                                      ("cloudflare_record-add", first)])
        self.assertEqual(h1.block["status"], "continue")
        self.assertEqual(h1.ctx.continued[0], skill.CONTINUE_LINE % "the addresses")
        self.assertEqual(h1.ctx.continued[1]["made"], ["gcp_address-setup: created",
                                                       "cloudflare_record-add: created"])
        self.assertIsNotNone(skill._valid_carry(h1.ctx.continued[1]))
        # The next command plans again: the first batch has nothing missing and is
        # asked for nothing; the second batch is made; the lines are printed once.
        second = [T["t4"], T["t5"], T["t6"], T["t7"]]
        h2 = Echo([many(SEVEN, made1), many(SEVEN, done)], shared,
                  carry=h1.ctx.continued[1]).run()
        self.assertEqual(writes(h2), [("gcp_address-setup", second),
                                      ("cloudflare_record-add", second)])
        self.assertEqual(h2.block["status"], "updated")
        self.assertEqual([l for l in h2.lines if l.endswith(": created")],
                         ["gcp_address-setup: created", "cloudflare_record-add: created"])
        # The same run in one command: the same answer.
        one = Echo([many(SEVEN), many(SEVEN, done)], shared).run()
        self.assertEqual((one.lines, one.block), (h2.lines, h2.block))
        # Over both commands each host was given to each skill once.
        for n in ("gcp_address-setup", "cloudflare_record-add"):
            self.assertEqual(sum([x for k, x in writes(h1) + writes(h2) if k == n], []),
                             first + second)

    def test_one_step_per_command_between_the_mappings_and_the_records_of_a_batch(self):
        # ALEOGR_STEP_LIMIT=1: the first batch's mappings, then (the plan reads them as
        # made) its records, then the second batch's mappings, its records, the last plan.
        shared = {"gcp_environment-describe": SHARED_FOUND}
        b1 = [API_HOST, WEB_HOST, T["t1"], T["t2"], T["t3"]]
        b2 = [T["t4"], T["t5"], T["t6"], T["t7"]]
        mapped1 = dict((T[t], ("waiting", "missing")) for t in ("t1", "t2", "t3"))
        made1 = dict((T[t], WAITING_PIECES) for t in ("t1", "t2", "t3"))
        mapped2 = dict(made1, **dict((T[t], ("waiting", "missing"))
                                     for t in ("t4", "t5", "t6", "t7")))
        done = dict((T[t], WAITING_PIECES) for t in SEVEN)
        carry, seen = None, []
        for plan, want in ((many(SEVEN), ("gcp_address-setup", b1)),
                           (many(SEVEN, mapped1), ("cloudflare_record-add", b1)),
                           (many(SEVEN, made1), ("gcp_address-setup", b2)),
                           (many(SEVEN, mapped2), ("cloudflare_record-add", b2))):
            h = Echo([plan], shared, ctx=FakeCtx(step=False), carry=carry).run()
            self.assertEqual(writes(h), [want])
            self.assertEqual(h.block["status"], "continue")
            carry = h.ctx.continued[1]
            seen.append(h.ctx.continued[0])
        self.assertEqual(seen, [skill.CONTINUE_LINE % "the DNS records",
                                skill.CONTINUE_LINE % "the addresses",
                                skill.CONTINUE_LINE % "the DNS records",
                                skill.CONTINUE_LINE % "the last plan"])
        h = Echo([many(SEVEN, done)], shared, ctx=FakeCtx(step=False), carry=carry).run()
        self.assertEqual(writes(h), [])
        one = Echo([many(SEVEN), many(SEVEN, done)], shared).run()
        self.assertEqual((h.lines, h.block), (one.lines, one.block))

    def answers(self, setups, records):
        return {"gcp_environment-describe": SHARED_FOUND,
                "gcp_address-setup": list(setups), "cloudflare_record-add": list(records)}

    @staticmethod
    def setup_of(hosts, **other):
        return res("created", addresses=[
            {"host": h, "service": "s", "state": other.get(h, "created")} for h in hosts],
            pending=[{"item": h, "reason": st, "how": "do x"} for h, st in other.items()])

    @staticmethod
    def records_of(hosts, key="ready"):
        return res("created" if key == "ready" else "pending", key=key,
                   created=list(hosts) if key == "ready" else [],
                   hosts=[{"host": h, "record": "created"} for h in hosts]
                   if key == "ready" else [])

    def test_a_host_not_made_in_one_batch_holds_no_later_batch(self):
        b1 = [API_HOST, WEB_HOST, T["t1"], T["t2"], T["t3"]]
        b2 = [T["t4"], T["t5"], T["t6"], T["t7"]]
        ok1 = [h for h in b1 if h != T["t2"]]
        h = Harness([many(SEVEN)] * 2, self.answers(
            [self.setup_of(b1, **{T["t2"]: "blocked"}), self.setup_of(b2)],
            [self.records_of(ok1), self.records_of(b2)])).run()
        self.assertEqual(writes(h), [("gcp_address-setup", b1),
                                     ("cloudflare_record-add", ok1),   # never t2's record
                                     ("gcp_address-setup", b2),
                                     ("cloudflare_record-add", b2)])
        self.assertEqual([x["item"] for x in h.block["pending"]], ["address: " + T["t2"]])
        self.assertEqual(h.lines.count(skill.ADDRESSES_NOT_ALL_MADE), 1)

    def test_a_dns_key_that_is_not_ready_ends_the_sub_step_at_the_first_batch(self):
        b1 = [API_HOST, WEB_HOST, T["t1"], T["t2"], T["t3"]]
        for key in PP.KEY_NOT_READY:
            h = Harness([many(SEVEN)] * 2, self.answers(
                [self.setup_of(b1)], [self.records_of(b1, key=key)])).run()
            self.assertEqual(writes(h), [("gcp_address-setup", b1),
                                         ("cloudflare_record-add", b1)])
            self.assertIn(skill.KEY_NOT_READY, h.lines)
            self.assertEqual([x["item"] for x in h.block["pending"]], ["dns key"])
        # Records that could not be read or made: the same, and the run failed.
        h = Harness([many(SEVEN)] * 2, self.answers(
            [self.setup_of(b1)], [res("failed", key="unreadable", hosts=[])])).run()
        self.assertEqual(writes(h), [("gcp_address-setup", b1),
                                     ("cloudflare_record-add", b1)])
        self.assertIn(skill.RECORDS_NOT_MADE, h.lines)

    def test_a_setup_that_gives_no_states_in_a_later_batch_keeps_the_earlier_items(self):
        b1 = [API_HOST, WEB_HOST, T["t1"], T["t2"], T["t3"]]
        b2 = [T["t4"], T["t5"], T["t6"], T["t7"]]
        ok1 = [h for h in b1 if h != T["t2"]]
        h = Harness([many(SEVEN)] * 2, self.answers(
            [self.setup_of(b1, **{T["t2"]: "blocked"}),
             res("failed", answer=["The mapping could not be read."], addresses=[])],
            [self.records_of(ok1)])).run()
        self.assertEqual(writes(h), [("gcp_address-setup", b1),
                                     ("cloudflare_record-add", ok1),
                                     ("gcp_address-setup", b2)])
        self.assertEqual([x["item"] for x in h.block["pending"]],
                         ["address: " + T["t2"], "addresses"])
        self.assertIn(skill.ADDRESSES_NOT_READ, h.lines)

    def test_each_write_skill_is_called_in_one_place_only(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count('self.call(CLOUD, "gcp_address-setup",'), 1)
        self.assertEqual(text.count('self.call(DNS, "cloudflare_record-add",'), 1)
        self.assertEqual(text.count("in address_batches("), 1)


PATCH = "gcloud sql instances patch aleogr-shared --project=%s --activation-policy=ALWAYS" % SHARED


def aborted(written=True, sentence=common.TIME_LIMIT_SENTENCE):
    """A called command aborted by its deadline, as call_plugin returns it."""
    wrote = (common.REFUSED_WRITTEN.format(writes="`%s`" % PATCH) if written
             else common.REFUSED_NOTHING_WRITTEN)
    return res("failed", answer=[sentence, wrote, common.READ_STATE_SENTENCE],
               data={"timeLimit": True})


def block_of(out):
    return json.loads(out.split("```aleogr-result\n", 1)[1].split("\n```", 1)[0])


def next_words(out):
    lines = [l for l in out.splitlines() if l.startswith("next: ")]
    return shlex.split(lines[-1][len("next: "):]) if lines else None


class RealRun(object):
    """Commands of project-apply through the real dispatcher (run_command: the carried
    file, its digest, the aborted result), with fake plans and invocations: the module's
    Apply is replaced, for the time of a command, by a TestApply given this object's plan
    and call functions. The folder holds a declaration whose bytes a call may change."""

    def __init__(self, test, plans, answers, waits=None, on_call=None):
        self.test = test
        self.plans = list(plans)
        self.answers = answers
        self.waits = list(waits or [])
        self.on_call = on_call or {}
        self.calls = []
        self.plan_calls = []
        self.applies = []
        self.top = tempfile.mkdtemp()
        self.folder = os.path.join(self.top, "work")
        os.makedirs(os.path.join(self.folder, ".aleogr"))
        self.write_declaration(json.dumps(DECL))
        os.makedirs(os.path.join(self.top, "tmp"))
        common.set_carry_folder(os.path.join(self.top, "tmp"))
        common.set_clock(lambda: 1000.0)
        self.cwd = os.getcwd()
        os.chdir(self.folder)
        test.addCleanup(self.close)

    def close(self):
        os.chdir(self.cwd)
        common.set_carry_folder()
        common.set_clock()
        shutil.rmtree(self.top)

    def write_declaration(self, text):
        with open(os.path.join(self.folder, skill.DECLARATION), "w") as f:
            f.write(text)

    def carried_files(self):
        folder = common.carry_folder_path()
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def plan(self, a):
        self.plan_calls.append(dict(a))
        return self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]

    def call(self, command, name, a, read_only):
        self.calls.append((name, dict(a), read_only))
        r = self.answers.get(name, res())
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        if name in self.on_call:
            self.on_call[name]()
        if isinstance(r, Exception):
            raise r
        return copy.deepcopy(r)

    def wait(self, counted=True):
        return self.waits.pop(0) if self.waits else True

    def command(self, words):
        run = self

        class Patched(TestApply):
            def __init__(self, args, ctx, carry, lost=None):
                ctx.wait = run.wait
                TestApply.__init__(self, args, ctx, carry, plan_fn=run.plan,
                                   call_fn=run.call, lost=lost)
                run.applies.append(self)

        inv = common.parse_command_line(words)
        out, err = io.StringIO(), io.StringIO()
        saved = skill.Apply
        skill.Apply = Patched
        try:
            code = common.run_command("aleogr", ROOT, inv, skill, "apply", out, err,
                                      environ={})
        finally:
            skill.Apply = saved
        return code, out.getvalue()

    def whole_run(self, words, limit=8):
        """The command, then each `next:` command: the (code, out) of each."""
        got = []
        while len(got) < limit:
            code, out = self.command(words)
            got.append((code, out))
            if code != 0 or block_of(out)["status"] != "continue":
                break
            words = next_words(out)[1:]
        return got

    def called(self, name):
        return [c for c in self.calls if c[0] == name]


# After a merge: the folder is updated (the pull rewrites the declaration), then the
# database is made on a stopped instance, which accepts calls only in the next command.
UPDATE_PLAN = dict(rows=rows(declaration=("behind", "update"),
                             database=("missing: roles, settings", "create")),
                   database=START_PLAN["database"])
STARTING_DB = {"name": "demo_dev", "instanceState": "starting", "start": False,
               "components": ["web"]}
RUNNING_DB = dict(STARTING_DB, instanceState="running")



class TestDeclarationAfterTheUpdate(unittest.TestCase):
    """Found in the real run of part 3a: after a merge the folder is behind; the update
    rewrites the declaration, and what the run makes next must come from the declaration
    as it is then, not from the folder as it was when the command started."""

    def test_the_settings_are_made_from_the_updated_declaration(self):
        merged = copy.deepcopy(DECL)
        merged["repo"]["topics"] = ["go", "sample"]
        merged["repo"]["description"] = "Demo project, merged"
        before = FakePlan(rows=rows(declaration=("behind", "update")))
        after = FakePlan(rows=rows(settings=("differs: topics", "update")), decl=merged)
        done = FakePlan(decl=merged)
        h = Harness([before, after, done],
                    {"github_checkout-setup": res("updated"),
                     "github_repo-configure": res("updated")}).run()
        configure = h.called("github_repo-configure")
        self.assertEqual(len(configure), 1)
        a = configure[0][1]
        self.assertEqual(a["topics"], "aleogr-demo,go,sample")
        self.assertEqual(a["description"], "Demo project, merged")
        self.assertEqual(a["mode"], "apply")
        self.assertEqual(h.block["status"], "updated")
        self.assertIn("github_repo-configure: updated", h.lines)


class TestDigestAfterTheUpdate(unittest.TestCase):
    """C1: the update of the folder rewrites the declaration; the carry saved at the end of
    that command holds the digest of the declaration as it is then."""

    def after_merge(self, edit_between=None):
        run = RealRun(self, [FakePlan(**UPDATE_PLAN), FakePlan(**START_PLAN),
                             FakePlan(rows=rows(database=("missing: roles", "create")),
                                      database=STARTING_DB), FakePlan()],
                      dict(start_answers(**{
                          "github_checkout-setup": res("updated"),
                          "gcp-cloud-sql_database-describe": [NOT_READ, NOT_READ, READY]})),
                      waits=[True, False],  # the clock ends the wait on try 2
                      on_call={"github_checkout-setup": lambda: run.write_declaration(
                          json.dumps(DECL, indent=2) + "\n")})
        code, out = run.command(["project-apply", "confirm=yes"])
        self.assertEqual((code, block_of(out)["status"]), (0, "continue"))
        if edit_between:
            run.write_declaration(edit_between)
        code, out = run.command(next_words(out)[1:])
        return run, code, out

    def test_the_carry_survives_the_update_of_the_folder(self):
        run, code, out = self.after_merge()
        self.assertEqual(code, 0)
        lines = out.split("```aleogr-result")[0].splitlines()
        self.assertNotIn("could not be recalled", out)
        for line in ("github_checkout-setup: updated", "gcp-cloud-sql_instance-start: updated",
                     "gcp-cloud-sql_database-create: created", skill.START_SENTENCE):
            self.assertEqual(lines.count(line), 1, line)
        self.assertNotIn(skill.ALREADY_STARTING, out)
        self.assertEqual(block_of(out)["cost"], skill.STARTED_COST)
        self.assertEqual(block_of(out)["status"], "updated")
        self.assertEqual(len(run.called("gcp-cloud-sql_instance-start")), 1)
        self.assertEqual(len(run.called("github_checkout-setup")), 1)
        self.assertEqual(len(run.called("gcp-cloud-sql_database-describe")), 3)
        self.assertEqual(run.carried_files(), [])

    def test_a_declaration_changed_by_hand_between_commands_is_still_refused(self):
        run, code, out = self.after_merge(edit_between=json.dumps(DECL) + " ")
        self.assertIn(common.CARRY_LOST_SENTENCE.format(
            why=common.CARRY_REFUSALS["mismatch"]), out)
        self.assertNotIn(skill.START_SENTENCE, out)  # the new run started nothing


class TestStartCutByTheDeadline(unittest.TestCase):
    """C2: the start is invoked, and a limit of the run ends it before its result."""

    def cut(self, **ctx_kw):
        ctx = FakeCtx(**ctx_kw)
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_instance-start": aborted()}), ctx=ctx).run()
        return h

    def test_the_start_asked_is_carried_and_costs(self):
        h = self.cut()
        self.assertEqual(h.block["status"], "continue")
        carry = h.ctx.continued[1]
        self.assertTrue(carry["startAsked"])
        self.assertFalse(carry["startedInstance"])
        self.assertEqual(carry["made"], ["gcp-cloud-sql_instance-start: failed"])
        self.assertEqual(h.block["cost"], skill.START_UNKNOWN_COST)
        self.assertEqual(h.ctx.abort[-1], skill.START_SENTENCE)

    def test_on_the_eighth_command_the_answer_says_the_state_is_not_known(self):
        h = self.cut(may_continue=False)
        self.assertIn(skill.START_FAILURES[2], h.lines)
        self.assertNotIn(skill.START_SENTENCE, h.lines)
        self.assertEqual(h.block["cost"], skill.START_UNKNOWN_COST)

    def test_registered_before_the_start_is_invoked(self):
        seen = []
        ctx = FakeCtx()
        h = Harness([FakePlan(**START_PLAN)], start_answers(), ctx=ctx)
        call = h.call

        def spy(command, name, a, read_only):
            if name == "gcp-cloud-sql_instance-start":
                seen.append((list(ctx.abort), h.apply.carry["startAsked"]))
            return call(command, name, a, read_only)

        h.call = spy
        h.run()
        self.assertEqual(seen, [([skill.START_SENTENCE], True)])

    def test_a_start_cut_before_its_write_was_not_asked(self):
        h = Harness([FakePlan(**START_PLAN)], start_answers(
            **{"gcp-cloud-sql_instance-start": aborted(written=False)})).run()
        carry = h.ctx.continued[1]
        self.assertFalse(carry["startAsked"])
        self.assertEqual(carry["made"], [])
        self.assertEqual(h.block["cost"], skill.NO_COST)

    def next_command(self, db, rows_db=("missing: roles", "create"), **answers):
        carry = self.cut().ctx.continued[1]
        plan = FakePlan(rows=rows(database=rows_db), database=db)
        return Harness([plan, FakePlan()], start_answers(**answers), carry=carry).run()

    def test_the_next_command_finds_it_starting(self):
        h = self.next_command(STARTING_DB)
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])
        self.assertNotIn(skill.ALREADY_STARTING, h.lines)
        self.assertIn(skill.START_SENTENCE, h.lines)
        self.assertNotIn(skill.START_FAILURES[2], h.lines)
        self.assertIn("gcp-cloud-sql_instance-start: updated", h.lines)
        self.assertNotIn("gcp-cloud-sql_instance-start: failed", h.lines)
        self.assertEqual(h.block["cost"], skill.STARTED_COST)
        self.assertEqual(len(h.called("gcp-cloud-sql_database-create")), 1)

    def test_the_next_command_finds_it_running(self):
        h = self.next_command(RUNNING_DB)
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h.called("gcp-cloud-sql_database-describe"), [])
        self.assertIn(skill.START_SENTENCE, h.lines)
        self.assertNotIn(skill.ALREADY_STARTING, h.lines)
        self.assertEqual(h.block["cost"], skill.STARTED_COST)

    def test_the_next_command_finds_it_stopped(self):
        # The start did not take effect: as a failed start whose read shows the instance
        # stopped, the run stops; it never starts the instance a second time.
        h = self.next_command(START_PLAN["database"])
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])
        self.assertEqual(h.called("gcp-cloud-sql_database-create"), [])
        self.assertIn(skill.START_FAILURES[0], h.lines)
        self.assertNotIn(skill.START_SENTENCE, h.lines)
        self.assertNotIn(skill.START_FAILURES[2], h.lines)
        self.assertEqual(h.block["cost"], skill.NO_COST)
        self.assertIn(skill.item("database", skill.START_FAILED_HOW), h.block["pending"])

    def test_the_next_command_cannot_read_it(self):
        carry = self.cut().ctx.continued[1]
        plan = FakePlan(rows=rows(database=("missing: roles", "create")),
                        database=dict(STARTING_DB, instanceState="unknown"))
        h = Harness([plan], start_answers(), carry=carry).run()
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertIn(skill.START_FAILURES[2], h.lines)
        self.assertEqual(h.block["cost"], skill.START_UNKNOWN_COST)
        self.assertNotIn(skill.ALREADY_STARTING, h.lines)


VIS_DECL = dict(DECL, repo=dict(DECL["repo"], visibility="public"), components=[],
                environments={})
PRIV_DECL = dict(DECL, components=[], environments={})
REPO_ROWS = ROWS[:7]


def repo_rows(**changes):
    return [(n, changes.get(n.replace(" ", "_"), (st, act))[0],
             changes.get(n.replace(" ", "_"), (st, act))[1]) for n, st, act in REPO_ROWS]


class TestVisibilityAppliedEarlier(unittest.TestCase):
    """I1: a run confirmed with confirmVisibility=<value> that applied it in an earlier
    command goes on in the next one."""

    def test_public_at_birth(self):
        birth = FakePlan(rows=repo_rows(repository=("missing", "create")), exposes=True,
                         visibility="public", decl=VIS_DECL)
        ctx = FakeCtx(step=[True, False])  # the step limit right after the creation
        h = Harness([birth], {"github_repo-create": res("created")}, ctx=ctx,
                    args={"confirmVisibility": "public"}).run()
        self.assertEqual(h.block["status"], "continue")
        carry = h.ctx.continued[1]
        self.assertEqual(carry["visibilityApplied"], "public")
        later = FakePlan(rows=repo_rows(settings=("differs", "update"),
                                        declaration=("not sent", "send"),
                                        protection=("missing", "create")),
                         visibility="public", decl=VIS_DECL)
        h2 = Harness([later, FakePlan(rows=REPO_ROWS, decl=VIS_DECL)],
                     {"github_repo-configure": res("updated"),
                      "github_checkout-setup": res("created"),
                      "github_branch-protect": res("created")},
                     carry=carry, args={"confirmVisibility": "public"}).run()
        self.assertNotIn(skill.CONFIRM_VISIBILITY_NOT_NEEDED % "public", h2.lines)
        self.assertEqual(names(h2), ["github_repo-configure", "github_checkout-setup",
                                     "github_branch-protect"])
        self.assertEqual(h2.block["status"], "created")

    def test_private(self):
        change = FakePlan(rows=repo_rows(visibility=("differs", "update"),
                                         protection=("protected", "update")),
                          visibility="private", decl=PRIV_DECL)
        ctx = FakeCtx(step=[True, False])
        h = Harness([change], {"github_repo-configure": res("updated")}, ctx=ctx,
                    args={"confirmVisibility": "private"}).run()
        carry = h.ctx.continued[1]
        self.assertEqual(carry["visibilityApplied"], "private")
        self.assertEqual(h.called("github_repo-configure")[0][1]["confirmVisibility"],
                         "private")
        later = FakePlan(rows=repo_rows(protection=("protected", "update")),
                         visibility="private", decl=PRIV_DECL)
        h2 = Harness([later, FakePlan(rows=REPO_ROWS, decl=PRIV_DECL)],
                     {"github_branch-protect": res("updated")}, carry=carry,
                     args={"confirmVisibility": "private"}).run()
        self.assertEqual(names(h2), ["github_branch-protect"])
        self.assertEqual(h2.block["status"], "updated")
        # Everything made: nothing to do, not a failure.
        h3 = Harness([FakePlan(rows=REPO_ROWS, decl=PRIV_DECL)], {}, carry=carry,
                     args={"confirmVisibility": "private"}).run()
        self.assertEqual(h3.block["status"], "updated")
        self.assertNotIn(skill.CONFIRM_VISIBILITY_NOT_NEEDED % "private", h3.lines)

    def test_the_flag_confirms_nothing_by_itself(self):
        carry = skill.new_carry()
        carry.update(visibilityApplied="public", changed=True)
        # Another change of visibility: its own confirmation, as before.
        private = FakePlan(rows=repo_rows(visibility=("differs", "update")),
                           visibility="private", decl=PRIV_DECL)
        h = Harness([private], {}, carry=copy.deepcopy(carry),
                    args={"confirmVisibility": "public"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"][0]["item"], "confirm visibility private")
        # An exposure without confirmVisibility=public in this command's arguments.
        public = FakePlan(rows=repo_rows(visibility=("differs", "update")), exposes=True,
                          visibility="public", decl=VIS_DECL)
        h = Harness([public], {}, carry=copy.deepcopy(carry), args={"confirm": "yes"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"][0]["item"], "confirm visibility public")
        # A visibility applied by this run, but another one named: the check holds.
        h = Harness([FakePlan(rows=REPO_ROWS, decl=PRIV_DECL)], {},
                    carry=copy.deepcopy(carry), args={"confirmVisibility": "private"}).run()
        self.assertIn(skill.CONFIRM_VISIBILITY_NOT_NEEDED % "private", h.lines)
        # The start needs confirm=yes itself, whatever the flag.
        start = FakePlan(**START_PLAN)
        h = Harness([start], start_answers(), carry=copy.deepcopy(carry),
                    args={"confirmVisibility": "public"}).run()
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])


class TestAbortedOrchestrator(unittest.TestCase):
    """I2: the aborted answer of a run that calls other commands never says that nothing
    was written."""

    def test_the_lines_made_so_far(self):
        run = RealRun(self, [FakePlan(**UPDATE_PLAN), FakePlan(**START_PLAN)],
                      start_answers(**{
                          "github_checkout-setup": res("updated"),
                          "gcp-cloud-sql_database-create": common.TimeLimit(["gcloud"])}))
        code, out = run.command(["project-apply", "confirm=yes"])
        self.assertEqual(code, common.EXIT_SOFTWARE)
        lines = out.split("\n\n")[0].splitlines()
        self.assertEqual(lines, [common.TIME_LIMIT_SENTENCE, "github_checkout-setup: updated",
                                 "gcp-cloud-sql_instance-start: updated",
                                 skill.START_SENTENCE, common.READ_STATE_SENTENCE])
        self.assertNotIn(common.REFUSED_NOTHING_WRITTEN, out)

    def test_nothing_made_yet_says_it_is_not_known(self):
        run = RealRun(self, [FakePlan(**UPDATE_PLAN)],
                      {"github_checkout-setup": ValueError("x")})
        code, out = run.command(["project-apply", "confirm=yes"])
        self.assertEqual(code, common.EXIT_SOFTWARE)
        self.assertEqual(out.split("\n\n")[0].splitlines(),
                         [common.UNEXPECTED_SENTENCE, common.REFUSED_UNKNOWN,
                          common.READ_STATE_SENTENCE])

    def test_the_lines_are_registered_as_each_is_added(self):
        h = Harness([FakePlan(**UPDATE_PLAN), FakePlan(**START_PLAN), FakePlan()],
                    start_answers(**{"github_checkout-setup": res("updated")})).run()
        self.assertEqual(h.ctx.abort, h.carry["made"] + [skill.START_SENTENCE])


class TestCarryContent(unittest.TestCase):
    """M1: a carried file is taken only as this module writes it."""

    def valid(self, **over):
        c = skill.new_carry()
        c.update(made=["github_checkout-setup: updated", "go_setup component=web: created",
                       "github_branch-protect checks=ci: updated"],
                 project={"id": PID, "how": "created"}, instanceTries=30, apisTries=10,
                 apisAnswered=["gcp_ci-identity-setup", 3], visibilityApplied="private",
                 access=dict(skill.ACCESS_ITEM),
                 route=[{"item": "route", "reason": "manual",
                         "how": "add the line mux.HandleFunc(\"GET /db\", dbCheck) to the "
                                "router in web/main.go; until then the tests of "
                                "web/db_test.go, which expect the route, fail"}])
        c.update(over)
        return c

    def test_what_this_module_writes_is_taken(self):
        c = self.valid()
        self.assertEqual(skill._valid_carry(c), c)

    def test_each_value_out_of_range_refuses_it(self):
        bad = {
            "instanceTries": [31, -1, True, 1.0], "apisTries": [11, -1, False],
            "startAsked": [1, "true", None], "startedInstance": [0], "changed": ["yes"],
            "project": [{"id": "Bad_Id", "how": "created"}, {"id": PID, "how": "made"},
                        {"id": PID}, {"id": PID, "how": "found", "x": 1}, "x",
                        {"id": "ab", "how": "found"}],
            "made": [["rm -rf: updated"], ["github_repo-create: deleted"],
                     ["github_repo-create created"], ["go_setup component=Web: created"],
                     ["github_repo-create checks=ci: created"],
                     ["github_repo-create: created", "github_repo-create: created"],
                     [5], "github_repo-create: created"],
            "apisAnswered": [["gcp_x", 3], ["aleogr:project-plan", 1],
                             ["aleogr:project-plan", 11], "aleogr:project-plan"],
            "visibilityApplied": ["internal", True],
            "access": [{"item": "access", "reason": "manual", "how": "rm -rf /"},
                       dict(skill.ACCESS_ITEM, extra=1)],
            "route": [[{"item": "route", "reason": "manual", "how": "x"}],
                      [dict(skill.ACCESS_ITEM)], {"item": "route"}],
        }
        for key, values in bad.items():
            for v in values:
                with self.subTest(key=key, value=v):
                    self.assertIsNone(skill._valid_carry(self.valid(**{key: v})))

    def test_a_key_more_or_less_refuses_it(self):
        c = self.valid()
        c["extra"] = 1
        self.assertIsNone(skill._valid_carry(c))
        c = self.valid()
        del c["made"]
        self.assertIsNone(skill._valid_carry(c))

    def test_a_file_edited_by_hand_goes_on_as_a_new_run(self):
        run = RealRun(self, [FakePlan(**START_PLAN), FakePlan()], start_answers(
            **{"gcp-cloud-sql_database-describe": [NOT_READ, READY]}), waits=[False])
        code, out = run.command(["project-apply", "confirm=yes"])
        self.assertEqual(block_of(out)["status"], "continue")
        words = next_words(out)[1:]
        name = run.carried_files()[0]
        path = os.path.join(common.carry_folder_path(), name)
        with open(path) as f:
            record = json.load(f)
        record["carry"]["instanceTries"] = 31
        with open(path, "w") as f:
            json.dump(record, f)
        code, out = run.command(words)
        self.assertIn(common.CARRY_LOST_SENTENCE.format(
            why=common.CARRY_REFUSALS["invalid"]), out)
        fresh = run.applies[-1].carry  # nothing of the edited file is taken
        self.assertEqual((fresh["instanceTries"], fresh["startedInstance"], fresh["made"]),
                         (0, False, []))
        self.assertIn(name, run.carried_files())  # not this run's own: left to the sweep

    def test_a_refusal_in_a_command_that_continues_reaches_the_last_answer_once(self):
        # Command 1 continues; its file is edited by hand; command 2 refuses it, goes on
        # as a new run and continues itself; command 3 ends the run. The sentence of the
        # refusal is in the run's last answer, once, and in no `continue` answer.
        run = RealRun(self, [FakePlan(**START_PLAN), FakePlan(**START_PLAN), FakePlan()],
                      start_answers(**{"gcp-cloud-sql_database-describe":
                                       [NOT_READ, NOT_READ, READY]}),
                      waits=[False, False])
        code, out = run.command(["project-apply", "confirm=yes"])
        self.assertEqual(block_of(out)["status"], "continue")
        words = next_words(out)[1:]
        path = os.path.join(common.carry_folder_path(), run.carried_files()[0])
        with open(path) as f:
            record = json.load(f)
        record["carry"]["instanceTries"] = 31
        with open(path, "w") as f:
            json.dump(record, f)
        lost = common.CARRY_LOST_SENTENCE.format(why=common.CARRY_REFUSALS["invalid"])
        code, out = run.command(words)
        self.assertEqual(block_of(out)["status"], "continue")
        self.assertNotIn(lost, out)
        self.assertEqual(run.applies[-1].carry["lost"], lost)
        code, out = run.command(next_words(out)[1:])
        self.assertNotEqual(block_of(out)["status"], "continue")
        self.assertEqual(out.split("```aleogr-result")[0].splitlines().count(lost), 1)

    def test_the_sentence_carried_must_be_one_of_the_fixed_ones(self):
        for why in common.CARRY_REFUSALS.values():
            c = self.valid(lost=common.CARRY_LOST_SENTENCE.format(why=why))
            self.assertEqual(skill._valid_carry(c), c)
        for v in ("An earlier part of this run could not be recalled: rm -rf.", "", 1, True):
            with self.subTest(value=v):
                self.assertIsNone(skill._valid_carry(self.valid(lost=v)))


class TestApiTriesAcrossCommands(unittest.TestCase):
    """M2: the ten tries of the wait for just-enabled APIs are the run's, and its sentence
    is said once."""

    REGISTRY = dict(rows=rows(apis=("missing: run.googleapis.com", "enable"),
                              registry=("missing", "create")))

    REFUSED = FakePlan(failure=PP.Failure("refused", "registry", "x"),
                       pending=[skill.item("registry", "x")])

    def first_command(self):
        # Sub-step 7's plan is refused after the enable: tries 1 to 3, and the clock ends
        # the third wait.
        ctx = FakeCtx(waits=[True, True, False])
        h = Harness([FakePlan(**self.REGISTRY), self.REFUSED],
                    {"gcp_services-enable": res("updated")}, ctx=ctx).run()
        self.assertEqual(h.block["status"], "continue")
        self.assertEqual(ctx.continued[0], skill.APIS_CONTINUE % (3, 10))
        return ctx.continued[1]

    def test_the_tries_go_on_from_the_carry(self):
        carry = self.first_command()
        self.assertEqual((carry["apisTries"], carry["apisPolled"]), (3, True))
        h = Harness([self.REFUSED], {}, carry=carry).run()
        self.assertEqual(len(h.plan_calls), 7)  # tries 4 to 10
        self.assertIn(skill.APIS_LIMIT, h.lines)

    def test_the_sentence_is_said_once(self):
        carry = self.first_command()
        later = FakePlan(rows=rows(registry=("missing", "create")))
        h = Harness([later, FakePlan()], {
            "gcp-artifact-registry_repository-create": [res("failed", answer=["x"]),
                                                        res("created")]},
            carry=carry).run()
        said = [l for l in h.lines if l.startswith("Waited for the APIs")]
        self.assertEqual(said, [skill.APIS_WAITED % ("aleogr:project-plan", 4)])
        # The poll of the run was used: the registry's failure is a stop, not a new poll.
        self.assertEqual(len(h.called("gcp-artifact-registry_repository-create")), 1)

    def test_a_sentence_of_an_earlier_command_is_in_the_last_answer(self):
        carry = skill.new_carry()
        carry.update(apisEnabled=True, apisPolled=True, changed=True,
                     apisAnswered=["gcp_ci-identity-setup", 3])
        h = Harness([FakePlan()], {}, carry=carry).run()
        self.assertEqual([l for l in h.lines if l.startswith("Waited")],
                         [skill.APIS_WAITED % ("gcp_ci-identity-setup", 3)])


class TestLineOfACutCommand(unittest.TestCase):
    """M4: a called command that made something and was then ended by a limit leaves its
    line, once."""

    PLAN = dict(rows=rows(services=("missing: web", "create"),
                          database=(PP.FOLLOWS_SERVICES, "none")))

    def test_its_status_then_unchanged(self):
        ctx = FakeCtx()
        h = Harness([FakePlan(**self.PLAN)], {"gcp_deploy-setup": res(
            "created", data={"waitRefused": True})}, ctx=ctx).run()
        carry = ctx.continued[1]
        self.assertEqual(carry["made"], ["gcp_deploy-setup: created"])
        h = Harness([FakePlan(**self.PLAN), FakePlan()],
                    {"gcp_deploy-setup": res("unchanged")}, carry=carry).run()
        self.assertEqual(h.lines.count("gcp_deploy-setup: created"), 1)
        self.assertNotIn("gcp_deploy-setup: unchanged", h.lines)

    def test_an_aborted_command_that_had_written(self):
        ctx = FakeCtx()
        h = Harness([FakePlan(**self.PLAN)], {"gcp_deploy-setup": aborted()}, ctx=ctx).run()
        carry = ctx.continued[1]
        self.assertEqual(carry["made"], ["gcp_deploy-setup: failed"])
        self.assertTrue(carry["cloudChanged"])
        h = Harness([FakePlan(**self.PLAN), FakePlan()],
                    {"gcp_deploy-setup": res("created")}, carry=carry).run()
        self.assertEqual([l for l in h.lines if l.startswith("gcp_deploy-setup")],
                         ["gcp_deploy-setup: created"])

    def test_an_aborted_command_that_had_written_nothing(self):
        ctx = FakeCtx()
        Harness([FakePlan(**self.PLAN)], {"gcp_deploy-setup": aborted(written=False)},
                ctx=ctx).run()
        self.assertEqual(ctx.continued[1]["made"], [])
        self.assertFalse(ctx.continued[1]["changed"])

    def test_its_line_has_the_name_of_its_line(self):
        plan = FakePlan(rows=rows(components=("to generate: web", "generate"),
                                  declaration=("changed here", "propose")),
                        generate=True)
        ctx = FakeCtx()
        Harness([plan], {"go_setup": res("created", data={"waitRefused": True})},
                ctx=ctx).run()
        self.assertEqual(ctx.continued[1]["made"], ["go_setup component=web: created"])


# A component declared public (stage 5c)

PUBLIC_DECL = dict(DECL, components=[dict(DECL["components"][0], public=True)])
OPENING = dict(rows=rows(services=("differs: web", "update")), decl=PUBLIC_DECL,
               opens=["web"], repositoryPublic=["web"],
               public=[{"component": "web", "state": "closed",
                        "addresses": [PP.OWN_ADDRESS]}])
OPEN_NOW = dict(decl=PUBLIC_DECL, opens=[], repositoryPublic=["web"],
                public=[{"component": "web", "state": "open",
                         "addresses": [PP.OWN_ADDRESS]}])
PUBLIC_HOW = "/aleogr:project-apply confirmPublic=web"


class TestPublicArgument(unittest.TestCase):
    def test_the_names_of_components_each_once(self):
        for value in ("web", "web,api", "a1-b"):
            self.assertIsNone(skill.validate_args({"confirmPublic": value}), value)
        self.assertEqual(skill.public_argument("web,api"), ["api", "web"])
        for value in ("", "web,web", "Web", "web,", ",web", "web api", "yes=1", "web;api"):
            self.assertEqual(skill.validate_args({"confirmPublic": value}),
                             skill.PUBLIC_INVALID, value)

    def test_it_is_accepted_beside_the_other_two(self):
        self.assertIsNone(skill.validate_args({"confirm": "yes", "confirmPublic": "web",
                                               "confirmVisibility": "public"}))


class TestPublicGate(unittest.TestCase):
    PASS = ("gcp_deploy-setup", {
        "projectId": PID, "project": "demo", "environment": "dev", "region": "us-central1",
        "components": "web", "public": "web", "closeOnly": "yes", "mode": "apply"}, False)

    def asked(self, h, status="pending"):
        self.assertEqual(h.block["status"], status)
        self.assertEqual(h.block["pending"], [skill.item("confirm public web", PUBLIC_HOW)])
        self.assertIn(skill.NOT_OPENED % "web", h.lines)
        self.assertEqual([l for l in h.lines if "nothing was changed" in l], [])

    def test_with_no_confirmation_at_all_nothing_is_run(self):
        h = Harness([FakePlan(**OPENING)], {}, args={}).run()
        self.assertEqual(h.calls, [])
        self.asked(h)

    def test_confirm_yes_does_not_open_and_the_security_pass_still_runs(self):
        # The pass alone, with the declaration's components and its public: it can only
        # close. It closed nothing: the answer says only that nothing was opened.
        h = Harness([FakePlan(**OPENING)], {}).run()
        self.assertEqual(h.calls, [self.PASS])
        self.asked(h)
        self.assertEqual([l for l in h.lines if "security pass" in l
                          or l.startswith("gcp_deploy-setup")], [])

    def test_what_the_pass_closed_is_said(self):
        d = dict(DECL, components=[
            {"name": "api", "stack": "go", "path": "api", "version": "1.27"},
            dict(DECL["components"][0], public=True)])
        closed = res("updated", closeOnly=True, closed=["api"], toClose=[])
        h = Harness([FakePlan(**dict(OPENING, decl=d))], {"gcp_deploy-setup": closed}).run()
        a = h.calls[0][1]
        self.assertEqual((a["components"], a["public"], a["closeOnly"]), ("api,web", "web", "yes"))
        self.assertNotIn("confirmPublic", a)
        self.assertEqual(len(h.calls), 1)
        self.asked(h, "updated")  # something was changed: the status says so
        self.assertIn("gcp_deploy-setup closeOnly=yes: updated", h.lines)
        self.assertIn(skill.PASS_CLOSED % "the service of api", h.lines)

    def test_a_pass_that_does_not_end_well_ends_the_run_and_says_so(self):
        still = "The service demo-api is still without the login."
        for r, status in (
                (res("failed", answer=[still], closed=["api"], toClose=["api"]), "updated"),
                (res("failed", answer=["It could not be read."]), "failed"),
                (res("updated", closed=[], toClose=["api"]), "updated"),
                (res("pending", pending=[skill.item("x", "y")]), "failed")):
            h = Harness([FakePlan(**OPENING)], {"gcp_deploy-setup": r}).run()
            self.assertEqual(h.calls, [self.PASS])
            self.assertEqual(h.block["status"], status)
            self.assertEqual(h.block["pending"], [skill.item("close", skill.CONFIRM_HOW)])
            self.assertIn(skill.PASS_NOT_DONE % "dev", h.lines)
            self.assertEqual([l for l in h.lines if "security pass closed" in l], [])
        h = Harness([FakePlan(**OPENING)], {"gcp_deploy-setup": res(
            "failed", answer=[still], closed=["api"], toClose=["api"])}).run()
        self.assertIn(still, h.lines)

    def test_the_pass_needs_the_gcp_project_the_plan_read(self):
        for environment in (None, {"name": "dev", "projectId": None},
                            {"name": "dev", "projectId": "Not An Id"}):
            h = Harness([FakePlan(**dict(OPENING, environment=environment))], {}).run()
            self.assertEqual(h.calls, [], environment)
            self.asked(h)

    def test_absent_nothing_else_of_the_plan_runs_either(self):
        plan = FakePlan(**dict(OPENING, rows=rows(services=("differs: web", "update"),
                                                  ci_secrets=("missing: X", "set"))))
        h = Harness([plan], {"github_variables-set": res("updated")}).run()
        self.assertEqual(h.calls, [self.PASS])
        self.assertEqual(h.block["status"], "pending")

    def test_another_name_fails_and_names_what_the_plan_opens(self):
        for given in ("api", "api,web"):
            h = Harness([FakePlan(**OPENING)], {}, args={"confirmPublic": given}).run()
            self.assertEqual(h.calls, [])
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(skill.CONFIRM_PUBLIC_NOT_EXACT % (given, "web"), h.lines)
            self.assertEqual(h.block["pending"], [skill.item("confirm public", PUBLIC_HOW)])

    def test_a_plan_that_opens_nothing_refuses_it(self):
        with_action = dict(OPEN_NOW, rows=rows(ci_secrets=("missing: X", "set")))
        for plan in (FakePlan(**OPEN_NOW), FakePlan(**with_action)):
            h = Harness([plan], {"github_variables-set": res("updated")},
                        args={"confirmPublic": "web"}).run()
            self.assertEqual(h.calls, [])
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(skill.CONFIRM_PUBLIC_NOT_NEEDED % "web", h.lines)

    def test_given_it_confirms_the_whole_plan_and_is_passed_on(self):
        first = FakePlan(**dict(OPENING, rows=rows(services=("differs: web", "update"),
                                                   ci_secrets=("missing: X", "set"))))
        h = Harness([first, FakePlan(**OPEN_NOW)],
                    {"gcp_deploy-setup": res("updated", opened=["web"]),
                     "github_variables-set": res("updated")},
                    args={"confirmPublic": "web"}).run()
        self.assertEqual(names(h), ["gcp_deploy-setup", "github_variables-set"])
        a = h.called("gcp_deploy-setup")[0][1]
        self.assertEqual((a["public"], a["confirmPublic"], a["mode"]), ("web", "web", "apply"))
        self.assertEqual((h.block["status"], h.block["pending"]), ("updated", []))
        self.assertIn(skill.OPENED_SENTENCE % "web", h.lines)
        self.assertEqual(h.carry["publicOpened"], ["web"])
        self.assertEqual(h.carry["publicConfirmed"], ["web"])

    def test_public_is_passed_without_a_confirmation_when_nothing_opens(self):
        # Without `public` the security pass would close what is open as declared.
        plan = FakePlan(**dict(OPEN_NOW, rows=rows(services=("differs: web", "update"))))
        h = Harness([plan, FakePlan(**OPEN_NOW)], {"gcp_deploy-setup": res("updated")}).run()
        a = h.called("gcp_deploy-setup")[0][1]
        self.assertEqual(a["public"], "web")
        self.assertNotIn("confirmPublic", a)
        self.assertNotIn(skill.OPENED_SENTENCE % "web", h.lines)

    def test_a_declaration_with_no_public_component_passes_neither(self):
        plan = FakePlan(rows=rows(services=("differs: web", "update")))
        h = Harness([plan, FakePlan()], {"gcp_deploy-setup": res("updated")}).run()
        a = h.called("gcp_deploy-setup")[0][1]
        self.assertNotIn("public", a)
        self.assertNotIn("confirmPublic", a)

    def test_with_a_visibility_change_one_command_gives_both(self):
        plan = FakePlan(**dict(OPENING, visibility="private",
                               rows=rows(visibility=("differs", "update"),
                                         services=("differs: web", "update"))))
        how = "/aleogr:project-apply confirmVisibility=private confirmPublic=web"
        # A confirmed run: the security pass alone runs, and nothing else.
        for args in ({"confirm": "yes"}, {"confirmVisibility": "private"}):
            h = Harness([plan], {}, args=args).run()
            self.assertEqual(h.calls, [self.PASS], args)
            self.assertEqual(h.block["status"], "pending")
            self.assertEqual(h.block["pending"][-1], skill.item("confirm public web", how))
            self.assertIn(skill.NOT_OPENED % "web", h.lines)
        h = Harness([plan], {}, args={}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"][-1], skill.item("confirm public web", how))

    def test_a_continuation_is_not_refused_for_its_own_opening(self):
        # The command before opened web under confirmPublic=web: this one's plan no
        # longer opens it, and the same arguments are not refused.
        carry = skill.new_carry()
        carry["publicConfirmed"] = ["web"]
        carry["publicOpened"] = ["web"]
        h = Harness([FakePlan(**OPEN_NOW)], {}, args={"confirmPublic": "web"},
                    carry=carry).run()
        self.assertNotEqual(h.block["status"], "failed")
        self.assertIn(skill.OPENED_SENTENCE % "web", h.lines)

    def test_an_opening_the_callee_did_not_confirm_is_not_a_stop(self):
        a = TestApply({"confirm": "yes"}, FakeCtx(), skill.new_carry(),
                      plan_fn=None, call_fn=None)
        asks = {"item": "confirm public web", "reason": "manual", "how": "x"}
        self.assertTrue(a.deploy_ok(res("pending", pending=[asks])))
        self.assertTrue(a.deploy_ok(res("updated", pending=[asks])))
        self.assertFalse(a.deploy_ok(res("pending")))
        self.assertFalse(a.deploy_ok(res("pending", pending=[
            asks, {"item": "service demo-web", "reason": "manual", "how": "x"}])))

    def test_the_carry_of_another_shape_is_refused(self):
        for key, value in (("publicOpened", ["Web"]), ("publicOpened", "web"),
                           ("closedAtOnce", [1]), ("publicConfirmed", "web"),
                           ("publicConfirmed", ["b", "a"]), ("closeDone", "yes")):
            c = skill.new_carry()
            c[key] = value
            self.assertFalse(skill._valid_carry(c), (key, value))
        c = skill.new_carry()
        c.update(publicOpened=["web"], closedAtOnce=["api"], publicConfirmed=["api", "web"],
                 closeDone=True)
        self.assertTrue(skill._valid_carry(c))


class TestPublicAddresses(unittest.TestCase):
    def test_the_public_services_are_named_to_the_address_setup(self):
        d = copy.deepcopy(ADDRESS_DECL)
        d["components"][1]["public"] = True
        first, last = copy.deepcopy(MISSING), copy.deepcopy(WAITING)
        for p in (first, last):
            p.reads.decl = PP.Declaration(d)
        h = Harness([first, last], address_answers()).run()
        self.assertEqual(h.called("gcp_address-setup")[0][1]["public"], "demo-web")

    def test_no_public_component_no_such_argument(self):
        h = Harness([MISSING, WAITING], address_answers()).run()
        self.assertNotIn("public", h.called("gcp_address-setup")[0][1])


class TestPublicProposal(unittest.TestCase):
    PR = res("created", pullRequest={"number": 7, "url": "https://x/pull/7"})

    def proposed(self, decl, **outputs):
        plan = FakePlan(rows=rows(declaration=("changed here", "propose"),
                                  services=("not checked until the change is merged",
                                            "none")),
                        decl=decl, changed=[".aleogr/project.json"], **outputs)
        return Harness([plan], {"github_pull-request-open": self.PR}).run()

    def test_it_warns_with_the_addresses_and_the_database_check(self):
        hosts = ["demo-dev.aleogr.dev", PP.OWN_ADDRESS]
        h = self.proposed(PUBLIC_DECL, repositoryPublic=[], opens=[], public=[
            {"component": "web", "state": "missing", "addresses": hosts}])
        full = "%s %s" % (skill.PUBLIC_WARNING % ("web", "web", skill._join(hosts)),
                          skill.PUBLIC_DATABASE_WARNING)
        self.assertIn(full, h.lines)
        self.assertIn("/db", full)
        self.assertEqual(h.called("github_pull-request-open")[0][1]["note"], full)
        self.assertEqual(names(h), ["github_pull-request-open"])  # nothing of the cloud

    def test_no_database_no_such_sentence_and_a_copy_not_read_warns(self):
        d = dict(DECL, components=[{"name": "web", "stack": "go", "path": "web",
                                    "version": "1.27", "public": True}])
        for copy_public in ([], None):
            h = self.proposed(d, repositoryPublic=copy_public, opens=[], public=[],
                              repositoryDatabaseComponents=[], database=None)
            note = h.called("github_pull-request-open")[0][1]["note"]
            self.assertEqual(note, skill.PUBLIC_WARNING % ("web", "web", PP.OWN_ADDRESS))
            self.assertNotIn("/db", note)

    def test_already_public_in_the_repository_no_warning(self):
        h = self.proposed(PUBLIC_DECL, repositoryPublic=["web"], opens=[], public=[])
        self.assertNotIn("note", h.called("github_pull-request-open")[0][1])
        self.assertEqual([l for l in h.lines if "to the public" in l], [])

    def test_a_tenant_added_to_a_public_component_warns_with_its_address(self):
        d = copy.deepcopy(ADDRESS_DECL)
        d["components"][1]["public"] = True
        d["environments"] = {"dev": {"tenants": ["acme"]}}
        hosts = [WEB_HOST, "acme." + WEB_HOST, PP.OWN_ADDRESS]
        plan = aplan(rows_=address_rows(declaration=("changed here", "propose"),
                                        addresses=(PP.NOT_CHECKED_MERGE, "none")),
                     mapping=(None, None), record=(None, None), repositoryTenants=[],
                     repositoryPublic=["web"], opens=[], changed=[".aleogr/project.json"],
                     public=[{"component": "web", "state": "open", "addresses": hosts}])
        plan.reads.decl = PP.Declaration(d)
        h = Harness([plan], {"github_pull-request-open": self.PR}).run()
        sentence = skill.TENANT_PUBLIC_WARNING % ("web", "acme." + WEB_HOST)
        self.assertIn(sentence, h.lines)
        self.assertIn(sentence, h.called("github_pull-request-open")[0][1]["note"])

    def address_added(self, kind, copy_addresses, tenants=(), copy_tenants=()):
        """A proposal from ADDRESS_DECL with web public in both, web's address `kind`
        here and `copy_addresses` in the repository's copy."""
        d = copy.deepcopy(ADDRESS_DECL)
        d["components"][1]["public"] = True
        d["components"][1]["address"] = kind
        if tenants:
            d["environments"] = {"dev": {"tenants": list(tenants)}}
        decl = PP.Declaration(d)
        own = (["demo-web-dev.aleogr.dev"] if kind == "component"
               else [WEB_HOST] + ["%s.%s" % (t, WEB_HOST) for t in tenants])
        plan = aplan(rows_=address_rows(declaration=("changed here", "propose"),
                                        addresses=(PP.NOT_CHECKED_MERGE, "none")),
                     mapping=(None, None), record=(None, None),
                     repositoryTenants=list(copy_tenants),
                     repositoryAddresses=copy_addresses,
                     repositoryPublic=["web"], opens=[], changed=[".aleogr/project.json"],
                     public=[{"component": "web", "state": "open",
                              "addresses": own + [PP.OWN_ADDRESS]}])
        plan.reads.decl = decl
        h = Harness([plan], {"github_pull-request-open": self.PR}).run()
        return h, own

    def test_an_address_added_to_a_public_component_warns_with_its_hosts(self):
        # The component is public already: the address it is given answers with no
        # login. The project's address brings each tenant's, said in the same sentence.
        for kind, tenants in (("component", ()), ("project", ()), ("project", ("acme",))):
            h, own = self.address_added(kind, {}, tenants)
            self.assertEqual(len(own), 1 + len(tenants), kind)
            sentence = skill.TENANT_PUBLIC_WARNING % ("web", skill._join(own))
            self.assertEqual(h.lines.count(sentence), 1, kind)
            self.assertNotIn(PP.OWN_ADDRESS, sentence)
            self.assertIn(sentence, h.called("github_pull-request-open")[0][1]["note"])
            self.assertEqual(len([l for l in h.lines if "answer with no login too" in l]), 1)
        # An address of another kind in the repository's copy is a new address too.
        h, own = self.address_added("project", {"web": "component"})
        self.assertIn(skill.TENANT_PUBLIC_WARNING % ("web", skill._join(own)), h.lines)

    def test_an_address_the_repository_already_has_does_not_warn(self):
        h, _own = self.address_added("project", {"api": "component", "web": "project"},
                                     tenants=("acme",), copy_tenants=("acme",))
        self.assertEqual([l for l in h.lines if "answer with no login too" in l], [])

    def test_the_same_short_form_is_said_once(self):
        twice = [("a " + "x" * 300, skill.TENANT_PUBLIC_SHORT),
                 ("b " + "x" * 300, skill.TENANT_PUBLIC_SHORT)]
        self.assertEqual(skill.pull_request_note([], twice), skill.TENANT_PUBLIC_SHORT)

    def test_the_note_keeps_within_its_limit(self):
        notes = [skill.PROPOSAL_WARNING, skill.DATABASE_WARNING, skill.ADDRESS_WARNING]
        long = "x" * 300
        one = [("full " + long, "short one")]
        self.assertEqual(skill.pull_request_note(["a"], [("full", "short")]), "a full")
        self.assertEqual(skill.pull_request_note(["a"], one), "a short one")
        note = skill.pull_request_note(notes, one)
        self.assertLessEqual(len(note), skill.NOTE_LIMIT)
        self.assertIn("short one", note)
        many = [("full " + long, skill.PUBLIC_WARNING_SHORT % ("component-%d" % i))
                for i in range(8)]
        note = skill.pull_request_note(notes, many)
        self.assertLessEqual(len(note), skill.NOTE_LIMIT)
        self.assertTrue(note.endswith(skill.PUBLIC_WARNING_GENERIC))
        self.assertEqual(skill.pull_request_note(notes, []), " ".join(notes))
        for sentence in (skill.PUBLIC_WARNING, skill.PUBLIC_DATABASE_WARNING,
                         skill.TENANT_PUBLIC_WARNING, skill.PUBLIC_WARNING_SHORT,
                         skill.PUBLIC_WARNING_GENERIC, skill.TENANT_PUBLIC_SHORT):
            for ch in '"`$\\':  # what the note of a pull request may not hold
                self.assertNotIn(ch, sentence)


class TestCloseAtOnce(unittest.TestCase):
    """The folder's declaration no longer declares public what the repository's copy
    does: with confirm=yes the service is closed before every other stop."""

    PR = res("created", pullRequest={"number": 7, "url": "https://x/pull/7"})
    FOUND = res(exists=True, projectId=PID)
    CLOSED = res("updated", closeOnly=True, closed=["web"], toClose=[], missing=[],
                 services=[{"component": "web", "exists": True, "open": False}])
    NOTHING = res("unchanged", closeOnly=True, closed=[], toClose=[], missing=[],
                  services=[{"component": "web", "exists": True, "open": False}])

    def plan(self, declaration=("changed here", "propose"), **over):
        o = dict(closes=["web"], repositoryPublic=["web"], changed=[".aleogr/project.json"])
        o.update(over)
        return FakePlan(rows=rows(declaration=declaration,
                                  services=("not checked until the change is merged",
                                            "none")), **o)

    def answers(self, **over):
        a = {"gcp_environment-describe": self.FOUND, "gcp_deploy-setup": self.CLOSED,
             "github_pull-request-open": self.PR}
        a.update(over)
        return a

    def test_it_closes_first_then_goes_on_as_usual(self):
        h = Harness([self.plan()], self.answers()).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup",
                                    "github_pull-request-open"])
        self.assertEqual(h.calls[0], ("gcp_environment-describe",
                                      {"project": "demo", "environment": "dev"}, True))
        self.assertEqual(h.calls[1], ("gcp_deploy-setup", {
            "projectId": PID, "project": "demo", "environment": "dev",
            "region": "us-central1", "components": "web", "public": "",
            "closeOnly": "yes", "mode": "apply"}, False))
        self.assertIn("gcp_deploy-setup closeOnly=yes: updated", h.lines)
        self.assertIn(skill.CLOSED_AT_ONCE % "the service of web", h.lines)
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.carry["closedAtOnce"], ["web"])
        self.assertTrue(h.carry["closeDone"])

    def test_the_folders_other_public_components_stay_open(self):
        d = dict(DECL, components=[
            {"name": "api", "stack": "go", "path": "api", "version": "1.27", "public": True},
            {"name": "web", "stack": "go", "path": "web", "version": "1.27"}])
        p = self.plan(decl=d, repositoryPublic=["api", "web"], database=None,
                      repositoryDatabaseComponents=[])
        h = Harness([p], self.answers()).run()
        a = h.called("gcp_deploy-setup")[0][1]
        self.assertEqual((a["components"], a["public"]), ("api,web", "api"))
        self.assertNotIn("confirmPublic", a)

    def test_it_comes_before_the_stop_that_waits_for_the_merge(self):
        p = self.plan(declaration=("proposed in pull request #4", "merge it"))
        h = Harness([p], self.answers()).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup"])
        self.assertIn(skill.CLOSED_AT_ONCE % "the service of web", h.lines)

    def test_with_no_confirmation_nothing_is_read_or_closed(self):
        # A plain run only plans: with a visibility change too, it still closes nothing.
        for p in (self.plan(), self.to_private()):
            h = Harness([p], self.answers(), args={}).run()
            self.assertEqual(h.calls, [])
            self.assertEqual(h.block["status"], "pending")

    def to_private(self, **over):
        o = dict(visibility="private")
        o.update(over)
        p = self.plan(**o)
        p.items[:] = [(n, "differs", "update") if n == "visibility" else (n, s, a)
                      for n, s, a in p.items]
        p.outputs["items"] = [{"item": i, "state": s, "action": a} for i, s, a in p.items]
        return p

    def test_confirm_visibility_alone_closes_first_then_proposes(self):
        # confirmVisibility confirms the whole plan in place of confirm=yes: the close
        # comes first, as under confirm=yes, and then the proposal.
        h = Harness([self.to_private()], self.answers(),
                    args={"confirmVisibility": "private"}).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup",
                                    "github_pull-request-open"])
        self.assertEqual(h.calls[1][1]["closeOnly"], "yes")
        self.assertIn(skill.CLOSED_AT_ONCE % "the service of web", h.lines)
        self.assertEqual(h.block["status"], "updated")
        self.assertTrue(h.carry["closeDone"])

    def test_any_confirmation_closes_before_its_own_refusal(self):
        # A confirmation the plan does not need is refused, after the close: closing
        # comes before every other stop.
        for args, sentence in (
                ({"confirmVisibility": "private"},
                 skill.CONFIRM_VISIBILITY_NOT_NEEDED % "private"),
                ({"confirmPublic": "web"}, skill.CONFIRM_PUBLIC_NOT_NEEDED % "web")):
            h = Harness([self.plan()], self.answers(), args=args).run()
            self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup"], args)
            self.assertIn(skill.CLOSED_AT_ONCE % "the service of web", h.lines)
            self.assertTrue(sentence.endswith(": nothing was changed."))
            self.assertNotIn(sentence, h.lines)  # the close changed something
            self.assertIn(sentence.replace("nothing was", "nothing else was"), h.lines)
            # A close that found nothing to close: the sentence is as ever.
            h = Harness([self.plan()], self.answers(**{"gcp_deploy-setup": self.NOTHING}),
                        args=args).run()
            self.assertIn(sentence, h.lines)

    def test_a_plan_that_closes_nothing_makes_no_such_call(self):
        h = Harness([self.plan(closes=[])], self.answers()).run()
        self.assertEqual(names(h), ["github_pull-request-open"])

    def test_already_closed_changes_nothing_and_says_nothing(self):
        h = Harness([self.plan()], self.answers(**{"gcp_deploy-setup": self.NOTHING})).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup",
                                    "github_pull-request-open"])
        self.assertEqual([l for l in h.lines if "Closed at once" in l
                          or l.startswith("gcp_deploy-setup")], [])
        self.assertEqual(h.carry["closedAtOnce"], [])

    def test_a_gcp_project_not_found_is_said_and_does_not_stop_the_proposal(self):
        h = Harness([self.plan()],
                    self.answers(**{"gcp_environment-describe": res(exists=False)})).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "github_pull-request-open"])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.lines.count(skill.CLOSE_NO_PROJECT % ("dev", "web")), 1)
        self.assertEqual([l for l in h.lines if "Closed at once" in l], [])
        self.assertEqual(h.carry["closeNoProject"], ["dev"])
        # Not done: the next command of the run looks for the project again.
        self.assertFalse(h.carry["closeDone"])

    def test_a_project_not_found_is_looked_for_again_by_a_later_command_of_the_run(self):
        # The active account may have changed: the close is tried again, and done.
        carry = skill.new_carry()
        carry["closeNoProject"] = ["dev"]
        h = Harness([self.plan()], self.answers(), carry=carry).run()
        self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup",
                                    "github_pull-request-open"])
        self.assertEqual([l for l in h.lines if "was not found" in l], [])
        self.assertTrue(h.carry["closeDone"])
        self.assertEqual(h.carry["closeNoProject"], [])

    def test_a_component_only_the_folder_declares_public_is_not_left_open(self):
        # The folder takes public from web and gives it to api, not merged: the pass
        # leaves open only what the repository's copy also declares public.
        d = dict(DECL, components=[
            {"name": "api", "stack": "go", "path": "api", "version": "1.27", "public": True},
            {"name": "web", "stack": "go", "path": "web", "version": "1.27"}])
        p = self.plan(decl=d, repositoryPublic=["web"], database=None,
                      repositoryDatabaseComponents=[])
        h = Harness([p], self.answers()).run()
        a = h.called("gcp_deploy-setup")[0][1]
        self.assertEqual((a["components"], a["public"]), ("api,web", ""))

    def test_the_carry_holds_only_names_of_environments_not_found(self):
        carry = skill.new_carry()
        carry["closeNoProject"] = ["dev"]
        self.assertIsNotNone(skill._valid_carry(carry))
        for bad in ("dev", ["Dev"], ["dev", "dev"], [1]):
            carry["closeNoProject"] = bad
            self.assertIsNone(skill._valid_carry(carry), bad)

    def test_each_declared_environment_is_closed(self):
        d = dict(DECL, environments={"dev": {}, "prod": {}})
        h = Harness([self.plan(decl=d)], self.answers()).run()
        self.assertEqual([c[1]["environment"] for c in h.called("gcp_deploy-setup")],
                         ["dev", "prod"])

    def stopped(self, h, status="failed"):
        self.assertNotIn("github_pull-request-open", names(h))
        self.assertEqual(h.block["status"], status)
        self.assertEqual(h.block["pending"], [skill.item("close", skill.CONFIRM_HOW)])
        self.assertIn(skill.CLOSE_NOT_DONE % "web", h.lines)
        self.assertEqual([l for l in h.lines if "Closed at once" in l], [])
        self.assertFalse(h.carry["closeDone"])
        self.assertEqual(h.carry["closedAtOnce"], [])

    def test_a_project_that_cannot_be_read_stops_the_run(self):
        for r in (res("failed", answer=["The project could not be read."]),
                  res(exists=True, projectId="Not An Id"), res(exists=True)):
            h = Harness([self.plan()], self.answers(**{"gcp_environment-describe": r})).run()
            self.assertEqual(names(h), ["gcp_environment-describe"])
            self.stopped(h)

    def test_a_pass_that_does_not_end_well_stops_the_run(self):
        still = "The service demo-web is still without the login."
        # A pass that changed something before it failed: the run's status says so
        # (updated, as any stop after a change), and it is never said closed.
        for r, status in (
                (res("failed", answer=[still], closeOnly=True, closed=["web"],
                     toClose=["web"]), "updated"),
                (res("failed", answer=["It could not be read."]), "failed"),
                (res("updated", closed=[], toClose=["web"]), "updated"),
                (res("pending", pending=[skill.item("x", "y")]), "failed"),
                (res("would-update", toClose=["web"]), "failed")):
            h = Harness([self.plan()], self.answers(**{"gcp_deploy-setup": r})).run()
            self.assertEqual(names(h), ["gcp_environment-describe", "gcp_deploy-setup"])
            self.stopped(h, status)
        h = Harness([self.plan()], self.answers(**{"gcp_deploy-setup": res(
            "failed", answer=[still], closed=["web"], toClose=["web"])})).run()
        self.assertIn(still, h.lines)

    def test_done_in_this_run_it_is_not_done_again(self):
        carry = skill.new_carry()
        carry["closeDone"] = True
        carry["closedAtOnce"] = ["web"]
        h = Harness([self.plan()], self.answers(), carry=carry).run()
        self.assertEqual(names(h), ["github_pull-request-open"])
        self.assertIn(skill.CLOSED_AT_ONCE % "the service of web", h.lines)

    def test_the_arguments_are_only_what_the_pass_reads(self):
        d = PP.Declaration(PUBLIC_DECL)
        self.assertEqual(skill.close_args(d, "dev", PID), {
            "projectId": PID, "project": "demo", "environment": "dev",
            "region": "us-central1", "components": "web", "public": "web",
            "closeOnly": "yes", "mode": "apply"})


# ---------------------------------------------------------------------------
# Stage 6.1a: confirmRemove and the removal, the run's last step

OLD = "demo-old-dev.aleogr.dev"
GONE = "demo-gone-dev.aleogr.dev"
REMOVAL_VALUES = {"domain": "aleogr.dev", "dnsSecret": "cloudflare-dns",
                  "sharedProject": "shared"}


def removal_row(n=1):
    return ("removals", "%d address%s no longer declared" % (n, "" if n == 1 else "es"),
            "remove")


def rplan(hosts=(OLD,), rows_=None, classes=None, **outputs):
    """A plan that removes `hosts`: the row, `removes` and each host's entry."""
    classes = classes or {}
    removing = sorted(h for h in hosts if classes.get(h, "removable") == "removable")
    p = FakePlan(rows=list(rows_ or ROWS) + ([removal_row(len(removing))] if removing
                                               else []),
                 notDeclared=[{"host": h, "mapping": True, "record": "CNAME",
                               "removal": classes.get(h, "removable")}
                              for h in sorted(hosts)], **outputs)
    if removing:
        p.outputs["removes"] = removing
    p.reads.values.update(REMOVAL_VALUES)
    return p


def records_removed(states, key="ready", answer=()):
    """cloudflare_record-remove mode=apply: {host: state}."""
    removed = [h for h, st in states.items() if st == "removed"]
    status = ("failed" if "failed" in states.values() else "blocked" if "blocked"
              in states.values() else "removed" if removed else "unchanged")
    return res(status, answer=answer, key=key,
               hosts=[{"host": h, "record": st, "differs": []} for h, st in states.items()],
               removed=removed, deleted=removed)


def mappings_removed(states, answer=()):
    """gcp_address-remove mode=apply: {host: state}."""
    removed = [h for h, st in states.items() if st == "removed"]
    status = ("failed" if "failed" in states.values() else "blocked" if "blocked"
              in states.values() else "removed" if removed else "unchanged")
    return res(status, answer=answer,
               addresses=[{"host": h, "state": st, "reason": None}
                          for h, st in states.items()],
               removed=removed, deleteRan=removed)


def removal_answers(record=None, mapping=None):
    return {"gcp_environment-describe": SHARED_OK,
            "cloudflare_record-remove": record or records_removed({OLD: "removed"}),
            "gcp_address-remove": mapping or mappings_removed({OLD: "removed"})}


REMOVERS = ("cloudflare_record-remove", "gcp_address-remove")


class TestRemoveArgument(unittest.TestCase):
    def test_hosts_each_once_separated_by_commas(self):
        self.assertEqual(skill.remove_argument("%s,%s" % (OLD, GONE)), [GONE, OLD])
        self.assertEqual(skill.remove_argument("acme.demo-dev.aleogr.dev"),
                         ["acme.demo-dev.aleogr.dev"])
        for bad in ("", ",", OLD + ",", "%s,%s" % (OLD, OLD), "Yes", "Demo.example.dev",
                    "web,web", "-web", "a" * 21, "web_x", "web,", "Web",
                    "demo-dev.example.dev ", "*.example.dev", "a b.example.dev",
                    "demo-dev.example.dev;x", "https://demo-dev.example.dev", "-x.dev"):
            self.assertIsNone(skill.remove_argument(bad), bad)
            self.assertEqual(skill.validate_args({"confirmRemove": bad}),
                             skill.REMOVE_INVALID)
        self.assertIsNone(skill.validate_args({"confirmRemove": OLD}))
        self.assertIsNone(skill.validate_args({"confirmRemove": OLD, "confirm": "yes",
                                               "confirmVisibility": "public",
                                               "confirmPublic": "web"}))
        # Stage 6.1c-1: a database too. Stage 6.1c-2: an environment too.
        self.assertIn("confirmRemove=<environments, components, databases and addresses>",
                      skill.ARGUMENT_UNKNOWN)
        self.assertIn("confirmRemove=<environment, component, database or address>"
                      "[,<environment, component, database or address>]",
                      skill.ARGUMENTS_HOW)

    def test_components_and_hosts_in_one_list_components_first(self):
        # Stage 6.1b: a name without a dot is a component's, one with a dot a host's;
        # each sorted, the components first, as the plan's `removes` lists them.
        self.assertEqual(skill.remove_argument("%s,web,api" % OLD), ["api", "web", OLD])
        self.assertEqual(skill.remove_argument("web"), ["web"])
        self.assertIsNone(skill.validate_args({"confirmRemove": "web,%s" % OLD}))


class TestRemoval(unittest.TestCase):
    def run_(self, plans, answers=None, args=None, **kw):
        return Harness(plans, removal_answers() if answers is None else answers,
                       args={"confirmRemove": OLD} if args is None else args, **kw).run()

    def test_typed_the_record_then_the_mapping_then_the_plan(self):
        h = self.run_([rplan(), FakePlan()])
        self.assertEqual(names(h), ["gcp_environment-describe", "cloudflare_record-remove",
                                    "gcp_address-remove"])
        self.assertEqual(h.calls[0], ("gcp_environment-describe",
                                      {"project": "shared", "platform": "shared"}, True))
        self.assertEqual(h.calls[1][1:], ({
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo", "hosts": OLD, "mode": "apply"}, False))
        self.assertEqual(h.calls[2][1:], ({
            "projectId": PID, "region": "us-central1", "project": "demo",
            "domain": "aleogr.dev", "hosts": OLD, "mode": "apply"}, False))
        self.assertEqual(len(h.plan_calls), 2)
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"], [])
        self.assertEqual(h.lines[:2], ["cloudflare_record-remove: removed",
                                       "gcp_address-remove: removed"])
        self.assertIn("This run removed the address %s." % OLD, h.lines)
        self.assertNotIn(SHARED, " ".join(h.lines) + str(h.block))

    def test_confirm_yes_alone_makes_the_rest_and_removes_nothing(self):
        first = rplan(rows_=rows(ci_secrets=("missing: GCP_IMAGE_PATH", "set")))
        h = self.run_([first, rplan()], {"github_variables-set": res("updated")},
                      args={"confirm": "yes"})
        self.assertEqual(names(h), ["github_variables-set"])
        # Stage 6.1b (fault 1 of the 6.1a run): a removal waiting is never `updated`.
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.lines[0], "github_variables-set: updated")
        self.assertEqual(h.block["pending"], [skill.item(
            "confirm remove %s" % OLD, "/aleogr:project-apply confirmRemove=%s" % OLD)])
        self.assertIn("Nothing was removed: removing the address %s waits for its "
                      "confirmation." % OLD, h.lines)
        # Nothing else to make: the run ends pending, with the same item.
        h = self.run_([rplan()], {}, args={"confirm": "yes"})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [skill.item(
            "confirm remove %s" % OLD, "/aleogr:project-apply confirmRemove=%s" % OLD)])

    def test_no_confirmation_at_all_changes_nothing(self):
        h = self.run_([rplan()], {}, args={})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [skill.item(
            "confirm remove %s" % OLD, "/aleogr:project-apply confirmRemove=%s" % OLD)])
        first = rplan(rows_=rows(ci_secrets=("missing: GCP_IMAGE_PATH", "set")))
        h = self.run_([first], {}, args={})
        self.assertEqual(h.calls, [])
        self.assertEqual([x["item"] for x in h.block["pending"]],
                         ["confirm", "confirm remove %s" % OLD])
        self.assertEqual(h.block["pending"][0]["how"], skill.CONFIRM_HOW)

    def test_not_exactly_what_the_plan_removes_fails_before_anything(self):
        both = rplan((OLD, GONE))
        for plan, given, sentence in (
                (rplan(), GONE, skill.CONFIRM_REMOVE_NOT_EXACT % (GONE, OLD)),
                (both, OLD, skill.CONFIRM_REMOVE_NOT_EXACT % (OLD, "%s, %s" % (GONE, OLD))),
                (rplan(), "%s,%s" % (OLD, GONE),
                 skill.CONFIRM_REMOVE_NOT_EXACT % ("%s,%s" % (GONE, OLD), OLD)),
                (FakePlan(), OLD, skill.CONFIRM_REMOVE_NOT_NEEDED % OLD),
                # A host the plan lists as blocked or not read is not one it removes.
                (rplan(classes={OLD: "blocked"}), OLD, skill.CONFIRM_REMOVE_NOT_NEEDED % OLD),
                (rplan(classes={OLD: "unread"}), OLD, skill.CONFIRM_REMOVE_NOT_NEEDED % OLD),
                # Something else to make does not make it pass.
                (FakePlan(rows=rows(ci_secrets=("missing: GCP_IMAGE_PATH", "set"))), OLD,
                 skill.CONFIRM_REMOVE_NOT_NEEDED % OLD)):
            for extra in ({}, {"confirm": "yes"}):
                h = self.run_([plan], {"github_variables-set": res("updated")},
                              args=dict({"confirmRemove": given}, **extra))
                self.assertEqual(h.calls, [], (given, extra))
                self.assertEqual(len(h.plan_calls), 1)
                self.assertEqual(h.block["status"], "failed")
                self.assertIn(sentence, h.lines)
                self.assertEqual(h.block["pending"][0]["item"], "confirm remove")
        # The exact command: what the plan does remove, or confirm=yes when nothing.
        h = self.run_([both], {}, args={"confirmRemove": OLD})
        self.assertEqual(h.block["pending"][0]["how"],
                         "/aleogr:project-apply confirmRemove=%s,%s" % (GONE, OLD))

    def test_judged_against_the_first_plan_not_one_made_after_an_update(self):
        behind = FakePlan(rows=rows(declaration=("behind", "update")))
        h = self.run_([behind, rplan()], {"github_checkout-setup": res("updated")})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        # confirm=yes: the folder is updated, the plan after it lists the removal, and
        # this run removes nothing: the removal is the next run's.
        h = self.run_([behind, rplan(), rplan()], {"github_checkout-setup": res("updated")},
                      args={"confirm": "yes"})
        self.assertEqual(names(h), ["github_checkout-setup"])
        self.assertEqual(h.block["pending"], [skill.item(
            "confirm remove %s" % OLD, "/aleogr:project-apply confirmRemove=%s" % OLD)])

    def test_it_is_the_last_step_after_everything_that_is_made(self):
        first = rplan(rows_=rows(ci_secrets=("missing: GCP_IMAGE_PATH", "set")))
        answers = removal_answers()
        answers["github_variables-set"] = res("updated")
        h = self.run_([first, FakePlan()], answers)
        self.assertEqual(names(h), ["github_variables-set", "gcp_environment-describe",
                                    "cloudflare_record-remove", "gcp_address-remove"])
        self.assertEqual(h.block["status"], "updated")
        # A stop of what is made, after a change: nothing is removed in that run.
        answers["github_variables-set"] = res("failed", answer=["It failed."])
        first = rplan(rows_=rows(settings=("differs", "update"),
                                 ci_secrets=("missing: GCP_IMAGE_PATH", "set")))
        answers["github_repo-configure"] = res("updated")
        h = self.run_([first, rplan()], answers)
        for name in REMOVERS:
            self.assertEqual(h.called(name), [])

    def test_a_record_that_is_not_gone_keeps_its_mapping(self):
        for state in ("blocked", "failed"):
            answers = removal_answers(records_removed(
                {OLD: state}, answer=["The record of %s is not the tooling's." % OLD]))
            h = self.run_([rplan()], answers)
            self.assertEqual(h.called("gcp_address-remove"), [], state)
            self.assertEqual(h.block["status"], "failed" if state == "failed" else "pending")
            self.assertEqual(h.block["pending"],
                             [skill.item("removal: %s" % OLD, skill.REMOVAL_HOW % OLD)])
            self.assertIn("The record of %s is not the tooling's." % OLD, h.lines)
            self.assertIn(skill.REMOVALS_NOT_ALL, h.lines)
            self.assertNotIn("This run removed", " ".join(h.lines))

    def test_a_record_already_gone_lets_the_mapping_go(self):
        h = self.run_([rplan(), FakePlan()],
                      removal_answers(records_removed({OLD: "absent"})))
        self.assertEqual([c[1]["hosts"] for c in h.called("gcp_address-remove")], [OLD])
        self.assertEqual(h.lines[0], "gcp_address-remove: removed")
        self.assertIn("This run removed the address %s." % OLD, h.lines)

    def test_one_host_blocked_or_failed_does_not_hold_the_others(self):
        answers = removal_answers(
            records_removed({GONE: "blocked", OLD: "removed"}),
            mappings_removed({OLD: "removed"}))
        h = self.run_([rplan((OLD, GONE)), rplan((GONE,), classes={GONE: "blocked"})],
                      answers, args={"confirmRemove": "%s,%s" % (GONE, OLD)})
        self.assertEqual([c[1]["hosts"] for c in h.called("cloudflare_record-remove")],
                         ["%s,%s" % (GONE, OLD)])
        self.assertEqual([c[1]["hosts"] for c in h.called("gcp_address-remove")], [OLD])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"],
                         [skill.item("removal: %s" % GONE, skill.REMOVAL_HOW % GONE)])
        self.assertIn("This run removed the address %s." % OLD, h.lines)
        # The mapping of one fails: the other's is still removed in the same call.
        answers = removal_answers(
            records_removed({GONE: "removed", OLD: "removed"}),
            mappings_removed({GONE: "failed", OLD: "removed"}))
        h = self.run_([rplan((OLD, GONE)), rplan((GONE,))], answers,
                      args={"confirmRemove": "%s,%s" % (GONE, OLD)})
        self.assertEqual(h.block["pending"],
                         [skill.item("removal: %s" % GONE, skill.REMOVAL_HOW % GONE)])
        self.assertEqual(len(h.plan_calls), 2)  # the closing plan still runs

    def test_the_key_not_ready_removes_nothing(self):
        for key in ("not stored", "refused"):
            answers = removal_answers(res(key=key, hosts=[], removed=[], deleted=[]))
            h = self.run_([rplan()], answers)
            self.assertEqual(h.called("gcp_address-remove"), [])
            self.assertIn(skill.REMOVE_KEY_NOT_READY, h.lines)
            self.assertEqual(h.block["status"], "pending")

    def test_an_answer_that_is_not_one_state_per_host_stops_the_removal(self):
        for bad in (res("failed", answer=["It failed."], key="ready", hosts=None),
                    res(key="ready", hosts=[]), res(key=None, hosts=None),
                    res(key="ready", hosts=[{"host": GONE, "record": "removed"}]),
                    res(key="ready", hosts=[{"host": OLD, "record": "removable"}])):
            h = self.run_([rplan()], removal_answers(bad))
            self.assertEqual(h.called("gcp_address-remove"), [])
            self.assertIn(skill.REMOVALS_NOT_READ, h.lines)
            self.assertEqual(h.block["status"], "failed")
        for bad in (res("failed", addresses=None), res(addresses=[]),
                    res(addresses=[{"host": OLD, "state": "removable"}])):
            h = self.run_([rplan(), rplan()], removal_answers(mapping=bad))
            self.assertIn(skill.REMOVALS_NOT_READ, h.lines)
            # The record was removed: the closing plan runs, and the status says so.
            self.assertEqual(h.block["status"], "updated")
            self.assertEqual(h.block["pending"],
                             [skill.item("removals", skill.REMOVALS_HOW)])

    def test_no_shared_project_removes_nothing(self):
        answers = removal_answers()
        answers["gcp_environment-describe"] = res(exists=False)
        h = self.run_([rplan()], answers)
        for name in REMOVERS:
            self.assertEqual(h.called(name), [])
        self.assertIn(skill.REMOVE_SHARED_NOT_READY, h.lines)

    def test_only_a_host_the_plan_says_removable_is_ever_passed(self):
        # The plan's entry of a host it names in `removes` does not say removable (a
        # plan that contradicts itself): the host is passed to no skill.
        p = rplan()
        p.outputs["notDeclared"][0]["removal"] = "blocked"
        h = self.run_([p, p])
        self.assertEqual(h.calls, [])
        a = TestApply({"confirmRemove": OLD}, FakeCtx(), skill.new_carry(),
                      plan_fn=lambda a: rplan(), call_fn=lambda *a: res())
        for hosts in ([], [GONE], [OLD, GONE], [OLD] * 6):
            with self.assertRaises(AssertionError):
                a.only_removable([OLD, GONE], hosts)
        a.only_removable([OLD], [OLD])

    def test_five_hosts_a_call_each_batch_its_records_then_its_mappings(self):
        hosts = ["demo-h%d-dev.aleogr.dev" % i for i in range(7)]
        answers = {"gcp_environment-describe": SHARED_OK,
                   "cloudflare_record-remove": [
                       records_removed(dict((x, "removed") for x in hosts[:5])),
                       records_removed(dict((x, "removed") for x in hosts[5:]))],
                   "gcp_address-remove": [
                       mappings_removed(dict((x, "removed") for x in hosts[:5])),
                       mappings_removed(dict((x, "removed") for x in hosts[5:]))]}
        h = self.run_([rplan(hosts), FakePlan()], answers,
                      args={"confirmRemove": ",".join(reversed(hosts))})
        self.assertEqual([(c[0], c[1]["hosts"]) for c in h.calls[1:]], [
            ("cloudflare_record-remove", ",".join(hosts[:5])),
            ("gcp_address-remove", ",".join(hosts[:5])),
            ("cloudflare_record-remove", ",".join(hosts[5:])),
            ("gcp_address-remove", ",".join(hosts[5:]))])
        self.assertIn("This run removed the addresses %s." % ", ".join(hosts), h.lines)
        self.assertEqual(h.block["status"], "updated")

    def test_needed_confirmation_names_every_confirmation_the_plan_needs(self):
        p = rplan(exposes=True, opens=["web"], visibility="public")
        a = TestApply({}, FakeCtx(), skill.new_carry(), plan_fn=lambda a: p,
                      call_fn=lambda *a: res())
        self.assertEqual(a.needed_confirmation(p),
                         "/aleogr:project-apply confirmVisibility=public confirmPublic=web "
                         "confirmRemove=%s" % OLD)
        self.assertEqual(a.needed_confirmation(rplan((OLD, GONE))),
                         "/aleogr:project-apply confirmRemove=%s,%s" % (GONE, OLD))

    def test_a_start_still_needs_confirm_yes_and_the_command_repeats_the_removal(self):
        p = rplan(**START_PLAN) if False else rplan(
            rows_=START_PLAN["rows"], database=START_PLAN["database"])
        h = self.run_([p], {})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["pending"], [skill.item(
            "confirm", "/aleogr:project-apply confirmRemove=%s confirm=yes" % OLD)])


class TestRemovalAcrossCommands(unittest.TestCase):
    """A run in more than one command: the next command has the same arguments, and its
    first plan no longer lists a host that is already gone."""

    ARGS = {"confirmRemove": "%s,%s" % (GONE, OLD)}
    HOSTS = ["demo-h%d-dev.aleogr.dev" % i for i in range(6)]

    def test_the_carry_remembers_what_the_first_plan_removed(self):
        hosts = self.HOSTS
        args = {"confirmRemove": ",".join(hosts)}
        answers = {"gcp_environment-describe": SHARED_OK,
                   "cloudflare_record-remove": records_removed(
                       dict((x, "removed") for x in hosts[:5])),
                   "gcp_address-remove": mappings_removed(
                       dict((x, "removed") for x in hosts[:5]))}
        # The step limit has passed: one step (the first batch's records), then continue.
        h1 = Harness([rplan(hosts)], answers, args=args, ctx=FakeCtx(step=False)).run()
        self.assertEqual(names(h1), ["gcp_environment-describe", "cloudflare_record-remove"])
        self.assertEqual(h1.block["status"], "continue")
        carry = h1.ctx.continued[1]
        self.assertEqual(carry["removeConfirmed"], hosts)
        self.assertEqual(carry["removed"], hosts[:5])
        self.assertEqual(carry["made"], ["cloudflare_record-remove: removed"])
        self.assertEqual(skill._valid_carry(carry), carry)
        # The next command: its plan still lists the six (five mappings are left); the
        # records are asked again and are absent, the mappings go.
        answers["cloudflare_record-remove"] = records_removed(
            dict((x, "absent") for x in hosts[:5]))
        h2 = Harness([rplan(hosts)], answers, args=args,
                     ctx=FakeCtx(step=[True, True, False]), carry=carry).run()
        self.assertEqual(names(h2), ["gcp_environment-describe", "cloudflare_record-remove",
                                     "gcp_address-remove"])
        self.assertEqual(h2.block["status"], "continue")
        carry = h2.ctx.continued[1]
        # The third: the plan lists only the last host, which is not exactly what
        # confirmRemove names any more; the run does not end failed for it.
        answers["cloudflare_record-remove"] = records_removed({hosts[5]: "removed"})
        answers["gcp_address-remove"] = mappings_removed({hosts[5]: "removed"})
        h3 = Harness([rplan(hosts[5:]), FakePlan()], answers, args=args,
                     carry=carry).run()
        self.assertEqual([c[1]["hosts"] for c in h3.calls[1:]], [hosts[5], hosts[5]])
        self.assertEqual(h3.block["status"], "updated")
        self.assertEqual(h3.block["pending"], [])
        self.assertIn("This run removed the addresses %s." % ", ".join(hosts), h3.lines)
        self.assertEqual(h3.lines[:2], ["cloudflare_record-remove: removed",
                                        "gcp_address-remove: removed"])

    def test_a_later_plan_with_nothing_left_ends_well(self):
        carry = skill.new_carry()
        carry.update(removeConfirmed=[GONE, OLD], removed=[GONE, OLD], changed=True,
                     cloudChanged=True, made=["cloudflare_record-remove: removed",
                                              "gcp_address-remove: removed"])
        h = Harness([FakePlan()], {}, args=self.ARGS, carry=carry).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "updated")
        self.assertIn("This run removed the addresses %s, %s." % (GONE, OLD), h.lines)

    def test_another_run_s_carry_or_other_arguments_do_not_pass(self):
        # The same plan with nothing to remove, and no carry: failed.
        h = Harness([FakePlan()], {}, args=self.ARGS).run()
        self.assertEqual(h.block["status"], "failed")
        # A carry confirmed for other hosts does not cover these arguments.
        carry = skill.new_carry()
        carry.update(removeConfirmed=[OLD])
        h = Harness([FakePlan()], {}, args=self.ARGS, carry=carry).run()
        self.assertEqual(h.block["status"], "failed")

    def test_a_later_command_removes_only_what_its_own_plan_still_lists(self):
        # Carried as confirmed, but this command's plan says GONE is now blocked (its
        # record was changed by hand between the commands): only OLD is passed.
        carry = skill.new_carry()
        carry.update(removeConfirmed=[GONE, OLD])
        later = rplan((OLD, GONE), classes={GONE: "blocked"})
        h = Harness([later, later], removal_answers(), args=self.ARGS, carry=carry).run()
        for name in REMOVERS:
            self.assertEqual([c[1]["hosts"] for c in h.called(name)], [OLD])
        # A host the later plan newly lists, which was never confirmed, is not passed.
        new = "demo-new-dev.aleogr.dev"
        later = rplan((OLD, new))
        h = Harness([later, later], removal_answers(), args=self.ARGS, carry=carry).run()
        for name in REMOVERS:
            self.assertEqual([c[1]["hosts"] for c in h.called(name)], [OLD])

    def test_what_a_carry_may_hold(self):
        c = skill.new_carry()
        self.assertEqual((c["removeConfirmed"], c["removed"]), (None, []))
        c.update(removeConfirmed=[GONE, OLD], removed=[OLD],
                 made=["cloudflare_record-remove: removed", "gcp_address-remove: removed"])
        self.assertEqual(skill._valid_carry(c), c)
        for key, values in (
                ("removeConfirmed", [[], [OLD, GONE], [OLD, OLD], ["Not a host"], OLD,
                                     [1], ["yes; rm"]]),
                ("removed", [None, [OLD, OLD], ["UPPER.dev"], OLD, [None]]),
                ("made", [["gcp_address-remove: deleted"], ["gcp_access-remove: removed"]])):
            for v in values:
                bad = dict(c)
                bad[key] = v
                self.assertIsNone(skill._valid_carry(bad), (key, v))


class TestRemovalProposal(unittest.TestCase):
    PR = res("created", pullRequest={"number": 7, "url": "https://x/pull/7"})

    def proposed(self, hosts, **outputs):
        plan = FakePlan(rows=rows(declaration=("changed here", "propose"),
                                  services=("not checked until the change is merged",
                                            "none")),
                        changed=[".aleogr/project.json"], folderRemoves=hosts, **outputs)
        return Harness([plan], {"github_pull-request-open": self.PR}).run()

    def test_the_answer_and_the_pull_request_say_what_the_merge_removes(self):
        line = "Applying this after the merge removes the address %s, under confirmRemove."
        h = self.proposed([OLD])
        self.assertIn(line % OLD, h.lines)
        self.assertEqual(h.called("github_pull-request-open")[0][1]["note"], line % OLD)
        self.assertEqual(names(h), ["github_pull-request-open"])  # nothing is removed
        h = self.proposed([])
        self.assertNotIn("note", h.called("github_pull-request-open")[0][1])

    def test_a_long_list_is_short_in_the_note_and_whole_in_the_answer(self):
        hosts = sorted("tenant%d.demo-dev.aleogr.dev" % i for i in range(12))
        h = self.proposed(hosts)
        note = h.called("github_pull-request-open")[0][1]["note"]
        self.assertEqual(note, skill.FOLDER_REMOVES_SHORT)
        self.assertLessEqual(len(note), skill.NOTE_LIMIT)
        self.assertIn("Applying this after the merge removes the addresses %s, under "
                      "confirmRemove." % ", ".join(hosts), h.lines)

    def test_the_note_stays_within_its_limit_beside_the_other_sentences(self):
        removal = (PP.FOLDER_REMOVES_LINE % PP.addresses_text([OLD]),) * 2
        notes = [skill.PROPOSAL_WARNING, skill.DATABASE_WARNING, skill.ADDRESS_WARNING]
        note = skill.pull_request_note(notes, [], removal)
        self.assertLessEqual(len(note), skill.NOTE_LIMIT)
        self.assertIn(skill.FOLDER_REMOVES_SHORT, note)
        note = skill.pull_request_note(notes[1:], [], removal)
        self.assertLessEqual(len(note), skill.NOTE_LIMIT)
        self.assertIn(removal[0], note)


class TestSuites(unittest.TestCase):
    """The versions are checked before the first read: every plugin command this
    orchestrator can call is asked `--suite` right after its arguments are validated."""

    def test_every_command_it_calls_is_in_its_list(self):
        # Its two lists: the commands of every declaration, and the DNS plugin's, which
        # joins them only for a declaration with an address.
        listed = list(skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS)
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(called_commands(skill, PP) - set(listed), set())
        self.assertEqual(set(listed) - called_commands(skill, PP), set())
        self.assertEqual((skill.SUITE_COMMANDS, skill.ADDRESS_COMMANDS),
                         (PP.SUITE_COMMANDS, PP.ADDRESS_COMMANDS))

    def test_the_dns_plugin_is_asked_only_for_a_declaration_with_an_address(self):
        every = skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS
        dns = skill.ADDRESS_COMMANDS[0]
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-apply", skill, {"confirm": "yes"}, None, declaration=DECL,
            commands=every)
        self.assertEqual(logs[dns], [])  # on the PATH, and not run at all
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-apply", skill, {"confirm": "yes"}, dns, declaration=ADDRESS_DECL,
            commands=every)
        sentence = common.VERSION_SENTENCE.format(callee=dns, caller="aleogr")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines.count(sentence), 1)
        self.assertEqual(logs, dict((c, ["--suite"]) for c in every))
        self.assertEqual(ran, [])

    def test_the_dns_plugin_not_installed_ends_before_the_first_read(self):
        # Finding 7: with an address declared its command is required with the others.
        every = skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS
        dns = skill.ADDRESS_COMMANDS[0]
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-apply", skill, {"confirm": "yes"}, None,
            declaration=ADDRESS_DECL, absent=dns, commands=every)
        sentence = common.NOT_FOUND_SENTENCE.format(command=dns)
        self.assertEqual((result.status, result.lines), ("failed", [sentence]))
        self.assertEqual(result.block["pending"], [skill.item(
            "plugins", "The command %s was not found: install the plugin %s of the aleogr "
            "marketplace (/plugin install %s@aleogr)" % (dns, dns, dns))])
        self.assertEqual(ran, [], "no provider command ran: not one read")
        self.assertEqual(logs, dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        # Without an address the run does not end on it (it asks nothing of the plugin).
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-apply", skill, {"confirm": "yes"}, None, declaration=DECL,
            absent=dns, commands=every)
        self.assertNotIn(sentence, result.lines)

    def test_another_suite_on_the_last_plugin_ends_before_anything(self):
        other = skill.SUITE_COMMANDS[-1]
        result, logs, ran = run_with_other_suite(PLUGIN, "project-apply", skill, {"confirm": "yes"},
                                                 other, declaration=DECL)
        sentence = common.VERSION_SENTENCE.format(callee=other, caller="aleogr")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines.count(sentence), 1)
        self.assertEqual([l for l in result.lines if l.startswith("|")], [])  # no table
        # Each command asked once for its suite, and nothing invoked or run.
        self.assertEqual(logs, dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        self.assertEqual(ran, [])


class TestSettingsFile(unittest.TestCase):
    """.claude/settings.json (stage 6.1a): the one file this module writes, only when the
    folder has none, right before the declaration is sent or proposed."""

    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.mkdtemp()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.dir)

    def run_apply(self, plan, answers=None):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            h = Harness([plan, FakePlan(rows=REPO_ROWS, decl=PRIV_DECL)], answers or {}).run()
        return h, err.getvalue()

    def proposal(self, **outputs):
        return FakePlan(rows=repo_rows(declaration=("changed here", "propose")),
                        decl=PRIV_DECL, **outputs)

    def read(self):
        with open(".claude/settings.json", "rb") as f:
            return f.read()

    def test_missing_is_written_and_proposed(self):
        pr = res("created", pullRequest={"number": 7, "url": "u"})
        h, err = self.run_apply(self.proposal(settingsFile="missing"),
                                {"github_pull-request-open": pr})
        self.assertEqual(self.read(), b'{"promptSuggestionEnabled": false}\n')
        self.assertEqual(err, "+ write .claude/settings.json\n")
        a = h.called("github_pull-request-open")[0][1]
        self.assertEqual(a["paths"], ".aleogr/project.json,.claude/settings.json")
        self.assertEqual(a["title"], "Add the settings of Claude Code")
        self.assertIn(skill.SETTINGS_WRITTEN, h.lines)
        self.assertEqual(h.block["status"], "updated")

    def test_a_changed_declaration_keeps_its_title(self):
        pr = res("created", pullRequest={"number": 7, "url": "u"})
        h, _ = self.run_apply(self.proposal(settingsFile="missing",
                                            changed=[".aleogr/project.json"]),
                              {"github_pull-request-open": pr})
        self.assertEqual(h.called("github_pull-request-open")[0][1]["title"],
                         "Change the project declaration")

    def test_as_declared_is_proposed_and_not_written(self):
        pr = res("created", pullRequest={"number": 7, "url": "u"})
        h, err = self.run_apply(self.proposal(changed=[".aleogr/project.json"]),
                                {"github_pull-request-open": pr})
        self.assertFalse(os.path.exists(".claude"))
        self.assertEqual(err, "")
        self.assertEqual(h.called("github_pull-request-open")[0][1]["paths"],
                         ".aleogr/project.json,.claude/settings.json")
        self.assertNotIn(skill.SETTINGS_WRITTEN, h.lines)

    def test_other_is_never_written_and_never_proposed(self):
        os.makedirs(".claude")
        with open(".claude/settings.json", "w") as f:
            f.write('{"model": "x"}')
        pr = res("created", pullRequest={"number": 7, "url": "u"})
        h, err = self.run_apply(self.proposal(settingsFile="other",
                                              changed=[".aleogr/project.json"]),
                                {"github_pull-request-open": pr})
        self.assertEqual(self.read(), b'{"model": "x"}')
        self.assertEqual(err, "")
        self.assertEqual(h.called("github_pull-request-open")[0][1]["paths"],
                         ".aleogr/project.json")

    def test_a_file_that_came_since_the_plan_is_never_overwritten(self):
        for text, sent in (('{"model": "x"}', False),
                           ('{"promptSuggestionEnabled": false, "model": "x"}', True)):
            with self.subTest(text=text):
                os.makedirs(".claude", exist_ok=True)
                with open(".claude/settings.json", "w") as f:
                    f.write(text)
                pr = res("created", pullRequest={"number": 7, "url": "u"})
                h, err = self.run_apply(self.proposal(settingsFile="missing"),
                                        {"github_pull-request-open": pr})
                self.assertEqual(self.read(), text.encode())
                self.assertEqual(err, "")
                self.assertEqual(
                    ".claude/settings.json" in
                    h.called("github_pull-request-open")[0][1]["paths"], sent)

    def test_the_birth_sends_it_with_the_declaration(self):
        birth = FakePlan(rows=repo_rows(declaration=("not sent yet", "send")),
                         decl=PRIV_DECL, settingsFile="missing")
        h, err = self.run_apply(birth, {"github_checkout-setup": res("created")})
        self.assertEqual(self.read(), b'{"promptSuggestionEnabled": false}\n')
        self.assertEqual(h.called("github_checkout-setup")[0][1],
                         {"owner": "example-org", "name": "demo",
                          "with": ".claude/settings.json", "mode": "apply"})
        self.assertIn(skill.SETTINGS_WRITTEN, h.lines)

    def test_the_birth_of_a_folder_that_has_it(self):
        birth = FakePlan(rows=repo_rows(declaration=("not sent yet", "send")),
                         decl=PRIV_DECL)
        h, err = self.run_apply(birth, {"github_checkout-setup": res("created")})
        self.assertEqual(h.called("github_checkout-setup")[0][1]["with"],
                         ".claude/settings.json")
        self.assertFalse(os.path.exists(".claude"))

    def test_the_birth_never_sends_one_that_is_not_the_toolings(self):
        birth = FakePlan(rows=repo_rows(declaration=("not sent yet", "send")),
                         decl=PRIV_DECL, settingsFile="other")
        h, err = self.run_apply(birth, {"github_checkout-setup": res("created")})
        self.assertNotIn("with", h.called("github_checkout-setup")[0][1])
        self.assertFalse(os.path.exists(".claude"))

    def test_the_module_writes_this_file_and_no_other(self):
        self.assertEqual(common.FILE_WRITES["project-apply"], [r"\.claude/settings\.json"])
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count("write_file("), 1)
        self.assertIn('common.write_file("project-apply", PP.SETTINGS_FILE, '
                      'PP.SETTINGS_CONTENT)', text)
        for path in (".aleogr/project.json", ".claude/settings.local.json", "x/settings.json",
                     ".claude/settings.json.bak"):
            with self.assertRaises(common.WriteRefused):
                common.write_file("project-apply", path, "{}")



class TestGrantsOfTheDatabase(unittest.TestCase):
    """Stage 6.2b: the row `database` closed and granted, the administrator made ready
    after the wait, and the run held where it must be."""

    DB_STEPS = ["gcp_environment-describe", "gcp-cloud-sql_admin-setup",
                "gcp-cloud-sql_database-create", "gcp-cloud-sql_access-grant",
                "gcp_deploy-setup"]

    def db_names(self, h):
        return [n for n in names(h) if n.startswith(("gcp-cloud-sql", "gcp_environment",
                                                     "gcp_deploy-setup"))]

    def test_close_and_grant_run_the_steps_in_order_with_the_instance_running(self):
        for row in (("open to other projects", "close"),
                    ("web cannot use the database", "grant")):
            with self.subTest(row=row):
                h = Harness([FakePlan(rows=rows(database=row)), FakePlan()], start_answers(
                    **{"gcp-cloud-sql_database-create": res("updated")})).run()
                self.assertEqual(self.db_names(h), self.DB_STEPS)
                self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
                self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])
                admin = h.called("gcp-cloud-sql_admin-setup")[0]
                self.assertEqual(admin[1], {"sharedProjectId": SHARED,
                                            "instance": "aleogr-shared", "part": "user",
                                            "mode": "apply"})
                self.assertFalse(admin[2])
                grant = h.called("gcp-cloud-sql_access-grant")[0][1]
                self.assertEqual((grant["project"], grant["environment"]), ("demo", "dev"))
                self.assertIn("gcp-cloud-sql_database-create: updated", h.lines)
                self.assertEqual(h.block["status"], "updated")

    def test_the_administrator_comes_after_the_wait_and_before_the_database(self):
        h = Harness([FakePlan(**START_PLAN), FakePlan()], start_answers()).run()
        order = names(h)
        self.assertEqual(order[order.index("gcp-cloud-sql_instance-start"):][:5],
                         ["gcp-cloud-sql_instance-start", "gcp-cloud-sql_database-describe",
                          "gcp-cloud-sql_admin-setup", "gcp-cloud-sql_database-create",
                          "gcp-cloud-sql_access-grant"])

    def test_the_settings_alone_never_call_the_administrator(self):
        plan = FakePlan(rows=rows(database=("differs: settings", "update")))
        h = Harness([plan, FakePlan()], start_answers()).run()
        self.assertEqual(h.called("gcp-cloud-sql_admin-setup"), [])

    # The read before the start (part=user mode=plan) of an administrator whose pieces of
    # platform-apply are all there, on a stopped instance: `pending`, never `blocked`.
    STOPPED_READ = res("pending", answer=["The shared instance is stopped."],
                       state="ready, its database user not read")
    NOT_MADE = (
        res("blocked", answer=["The platform's database administrator is not ready: run "
                               "/aleogr:platform-plan."], state="missing"),
        res("blocked", answer=["The platform's database administrator is not ready: run "
                               "/aleogr:platform-plan."], state="incomplete"),
        res("blocked", answer=["The account of the platform's database administrator is "
                               "disabled."], state="needs attention"),
        res("failed", answer=["The administrator's database user could not be made."],
            state="incomplete"),
        res("unchanged", state="needs attention"))
    NOT_READY_OTHERWISE = (
        res("pending", answer=["The shared instance is stopped."], state="ready, its "
            "database user not read"),
        res("updated", answer=["Made the administrator's database user, a member of "
                               "cloudsqlsuperuser."], state="ready, its database user "
            "not read"),
        res("failed", answer=["The instance could not be read."], state=None))

    def admin_endings(self, ending, plan):
        """The answers of gcp-cloud-sql_admin-setup: on a start, the read before it (of
        an administrator whose account, role and impersonation are there), then
        `ending` after the wait."""
        if plan.items[12][2] == "create":
            return [self.STOPPED_READ, ending]
        return ending

    def plans(self):
        return (FakePlan(rows=rows(database=("open to other projects", "close"))),
                FakePlan(**START_PLAN))

    def test_an_administrator_not_ready_ends_the_run_before_the_database(self):
        for ending in self.NOT_MADE + self.NOT_READY_OTHERWISE:
            for plan in self.plans():
                with self.subTest(ending=ending["status"], state=ending["outputs"]["state"],
                                  plan=plan.items[12]):
                    h = Harness([plan, FakePlan()], start_answers(
                        **{"gcp-cloud-sql_admin-setup": self.admin_endings(ending, plan)})
                    ).run()
                    for later in ("gcp-cloud-sql_database-create",
                                  "gcp-cloud-sql_access-grant", "gcp_deploy-setup"):
                        self.assertEqual(h.called(later), [])
                    for line in ending["answer"]:
                        self.assertIn(line, h.lines)
                    self.assertEqual(len(h.block["pending"]), 1)
                    if ending in self.NOT_MADE:
                        self.assertIn(skill.ADMIN_NOT_READY, h.lines)
                        self.assertEqual(h.block["pending"][0],
                                         skill.item("database", skill.ADMIN_HOW))
                    else:
                        # Not what platform-apply makes: the next run's, not platform-plan's.
                        self.assertNotIn(skill.ADMIN_NOT_READY, h.lines)
                        self.assertEqual(h.block["pending"][0],
                                         skill.item("database", skill.ADMIN_AGAIN_HOW))
                    started = plan.items[12][2] == "create"
                    self.assertEqual(h.block["status"], "updated" if started
                                     or ending["status"] == "updated" else "pending")

    def test_an_administrator_not_made_stops_a_start_before_it(self):
        """Stage 6.2b, the review's cost finding: with the instance stopped and the database
        to make, the administrator's pieces that only platform-apply makes are read before
        the start; `blocked` ends the run `pending` and the instance is never started."""
        for ending in self.NOT_MADE[:3]:
            with self.subTest(state=ending["outputs"]["state"]):
                h = Harness([FakePlan(**START_PLAN)], start_answers(
                    **{"gcp-cloud-sql_admin-setup": ending})).run()
                admin = h.called("gcp-cloud-sql_admin-setup")
                self.assertEqual(len(admin), 1)
                self.assertEqual(admin[0][1], {"sharedProjectId": SHARED,
                                               "instance": "aleogr-shared", "part": "user",
                                               "mode": "plan"})
                self.assertTrue(admin[0][2])  # read-only
                for later in ("gcp-cloud-sql_instance-start",
                              "gcp-cloud-sql_database-describe",
                              "gcp-cloud-sql_database-create",
                              "gcp-cloud-sql_access-grant", "gcp_deploy-setup"):
                    self.assertEqual(h.called(later), [])
                self.assertEqual(names(h)[-2:], ["gcp-cloud-sql_instance-switch-setup",
                                                 "gcp-cloud-sql_admin-setup"])
                self.assertEqual(h.block["status"], "pending")
                self.assertEqual(h.block["pending"], [skill.item("database", skill.ADMIN_HOW)])
                self.assertNotIn("gcp-cloud-sql_instance-start: updated", h.lines)
                self.assertIn(skill.ADMIN_NOT_READY, h.lines)
                for line in ending["answer"]:
                    self.assertIn(line, h.lines)
                self.assertFalse(h.carry["startAsked"])
                self.assertFalse(h.carry["startedInstance"])

    def test_a_stopped_instance_alone_never_stops_the_start(self):
        """The read before the start answers `pending` (the instance stopped), or `failed`
        (a read refused): the run goes on, and step u judges after the wait."""
        for read in (self.STOPPED_READ, res("failed", answer=["x."], state=None),
                     res("unchanged", state="ready")):
            with self.subTest(read=read["status"]):
                h = Harness([FakePlan(**START_PLAN), FakePlan()], start_answers(
                    **{"gcp-cloud-sql_admin-setup": [read, ADMIN_READY]})).run()
                admin = h.called("gcp-cloud-sql_admin-setup")
                self.assertEqual([a[1]["mode"] for a in admin], ["plan", "apply"])
                self.assertEqual(len(h.called("gcp-cloud-sql_instance-start")), 1)
                self.assertEqual(len(h.called("gcp-cloud-sql_access-grant")), 1)
                self.assertEqual(h.block["status"], "updated")

    def test_the_read_before_the_start_is_made_again_by_a_later_command(self):
        """A command cut by the step limit right before the read (its step) ends
        `continue` with nothing started; the next command plans again and reads the
        administrator before the start, as the first would have."""
        h = Harness([FakePlan(**START_PLAN)], start_answers(),
                    ctx=FakeCtx(step=[True, True, False])).run()
        self.assertEqual(h.block["status"], "continue")
        self.assertEqual(h.called("gcp-cloud-sql_admin-setup"), [])
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertFalse(h.carry["startAsked"])
        h2 = Harness([FakePlan(**START_PLAN), FakePlan()], start_answers(
            **{"gcp-cloud-sql_admin-setup": self.NOT_MADE[0]}), carry=h.carry).run()
        self.assertEqual(h2.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h2.block["status"], "pending")
        self.assertEqual(h2.block["pending"], [skill.item("database", skill.ADMIN_HOW)])

    def test_the_administrator_made_ready_by_this_run_is_said_and_carried(self):
        made = res("updated", answer=["Made the administrator's database user, a member of "
                                      "cloudsqlsuperuser."], state="ready")
        plan = FakePlan(rows=rows(database=("web cannot use the database", "grant")))
        h = Harness([plan, FakePlan()], start_answers(
            **{"gcp-cloud-sql_admin-setup": made})).run()
        self.assertIn("gcp-cloud-sql_admin-setup: updated", h.lines)
        self.assertTrue(skill.valid_line("gcp-cloud-sql_admin-setup: updated"))
        carry = dict(skill.new_carry(), made=["gcp-cloud-sql_admin-setup: updated"],
                     changed=True, cloudChanged=True)
        self.assertEqual(skill._valid_carry(carry), carry)
        self.assertEqual(len(h.called("gcp-cloud-sql_access-grant")), 1)

    def test_the_admin_line_is_kept_by_the_next_command(self):
        carry = skill.new_carry()
        carry.update(made=["gcp-cloud-sql_admin-setup: updated"], changed=True,
                     cloudChanged=True)
        h = Harness([FakePlan()], {}, carry=carry).run()
        self.assertEqual(h.lines[0], "gcp-cloud-sql_admin-setup: updated")

    def test_a_database_still_open_or_a_grant_not_made_stops_before_the_settings(self):
        held = res("pending", answer=["The platform's database administrator is not ready: "
                                      "nothing was changed in the database demo_dev. Run "
                                      "/aleogr:platform-plan."],
                   pending=[skill.item("grants", "x")])
        for skill_name in ("gcp-cloud-sql_database-create", "gcp-cloud-sql_access-grant"):
            with self.subTest(skill=skill_name):
                plan = FakePlan(rows=rows(database=("open to other projects", "close")))
                answers = {"gcp-cloud-sql_database-create": res("unchanged"),
                           skill_name: held}
                h = Harness([plan, FakePlan()], start_answers(**answers)).run()
                self.assertEqual(h.called("gcp_deploy-setup"), [])
                self.assertEqual(h.block["status"], "pending")
                if skill_name == "gcp-cloud-sql_database-create":
                    self.assertEqual(h.called("gcp-cloud-sql_access-grant"), [])

    def test_the_grants_not_read_with_nothing_else_change_nothing(self):
        item = skill.item("database", PP.GRANTS_ADMIN_HOW % "demo_dev")
        plan = FakePlan(rows=rows(database=(PP.GRANTS_NOT_READ, "none")), pending=[item])
        h = Harness([plan], start_answers()).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [item])
        # With something else to make, the run makes it; the database is not touched.
        plan = FakePlan(rows=rows(database=(PP.GRANTS_NOT_READ, "none"),
                                  ci_secrets=("missing: GCP_IMAGE_PATH", "set")),
                        pending=[item])
        h = Harness([plan, FakePlan()], {"github_variables-set": res("updated")}).run()
        self.assertEqual(names(h), ["github_variables-set"])

    def test_attention_alone_is_the_owners_and_changes_nothing(self):
        item = skill.item("database", PP.GRANTS_ATTENTION_HOW % "demo_dev")
        plan = FakePlan(rows=rows(database=(PP.ATTENTION, "fix by hand")), pending=[item])
        h = Harness([plan], start_answers()).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.block["pending"], [item])

    def test_the_steps_of_each_row(self):
        self.assertEqual(skill.DATABASE_ACTIONS, ("create", "close", "grant", "update"))
        self.assertEqual(skill.DATABASE_STEPS["start"],
                         ("0a", "0b", "0c", "0d", "a", "b", "u", "c", "d", "e"))
        # The administrator's read before the start: after the night stop, right before it.
        start = skill.DATABASE_STEPS["start"]
        self.assertEqual(start.index("0d"), start.index("0c") + 1)
        self.assertEqual(start.index("a"), start.index("0d") + 1)
        for row, steps in skill.DATABASE_STEPS.items():
            self.assertEqual("0d" in steps, row == "start")
        self.assertEqual(skill.DATABASE_STEPS["running"], ("0a", "0b", "u", "c", "d", "e"))
        self.assertEqual(skill.DATABASE_STEPS["starting"],
                         ("0a", "0b", "b", "u", "c", "d", "e"))
        self.assertEqual(skill.DATABASE_STEPS["settings"], ("0b", "e"))
        for steps in skill.DATABASE_STEPS.values():
            if "u" in steps:
                self.assertLess(steps.index("u"), steps.index("c"))
                if "b" in steps:
                    self.assertGreater(steps.index("u"), steps.index("b"))



# -- Stage 6.3a: the run over two environments ---------------------------------------

HOM_PID = "aleogr-hom-demo-ab12"
DECL2 = dict(DECL, environments={"dev": {}, "hom": {}})
PROJECT_ROWS = ROWS[:7]


def env_rows(environment, **changes):
    """The rows of one environment's view (Plan.of): the project's rows, then its own by
    today's names, its first row naming it."""
    out = []
    for name, st, act in rows(**changes):
        if name == "environment dev":
            name = PP.environment_item(environment)
        out.append((name, st, act))
    return out


class FakePlan2(object):
    """A plan of a declaration with dev and hom: the whole plan's rows (hom's by
    PP.row_name, after dev's), its outputs (dev's, and hom's under `environments`), and
    of(environment), each view a FakePlan."""

    environments = ["dev", "hom"]

    def __init__(self, dev=None, hom=None, decl=None, dev_out=None, hom_out=None, **whole):
        decl = decl or DECL2
        base = {"repositoryEnvironments": ["dev", "hom"]}
        self.views = {
            "dev": FakePlan(rows=dev or env_rows("dev"), decl=decl,
                            **dict(base, **(dev_out or {}))),
            "hom": FakePlan(rows=hom or env_rows("hom"), decl=decl, **dict(
                base, environment={"name": "hom", "projectId": HOM_PID},
                urls={"web": "https://demo-web-hom.run.app"},
                database={"name": "demo_hom", "instanceState": "running", "start": False,
                          "components": ["web"]}, **(hom_out or {})))}
        dev_view, hom_view = self.views["dev"], self.views["hom"]
        self.reads = dev_view.reads
        self.items = list(dev_view.items) + [
            (PP.row_name(n, "hom"), st, act) for n, st, act in hom_view.items[7:]]
        self.pending = list(dev_view.pending) + [
            dict(i, item=PP.pending_name(i["item"], "hom")) for i in hom_view.pending]
        o = dict(dev_view.outputs)
        o["environments"] = {"hom": dict(hom_view.outputs)}
        o.update(whole)
        o["items"] = [{"item": i, "state": s, "action": a} for i, s, a in self.items]
        self.outputs = o

    @property
    def failure(self):
        return self.reads.failure

    def of(self, environment):
        return self.views[environment]


def deploy_envs(h):
    return [(c[1]["environment"], c[1]["projectId"]) for c in h.called("gcp_deploy-setup")]


class TestMayEnterNext(unittest.TestCase):
    """The rule that lets hom start in the run that made dev: one method, three
    conditions, each holding it alone."""

    def apply(self, **carry):
        c = skill.new_carry()
        c.update(carry)
        return skill.Apply({"confirm": "yes"}, FakeCtx(), c)

    def test_a_fresh_carry_may_enter_the_next_environment(self):
        self.assertTrue(self.apply().may_enter_next())

    def test_each_condition_holds_it_alone(self):
        removal = skill.new_removal({"web": ["service"]}, None, False)
        for carry in ({"project": {"id": PID, "how": "created"}},
                      {"project": {"id": PID, "how": "found"}},
                      {"apisEnabled": True},
                      {"removal": removal}):
            self.assertFalse(self.apply(**carry).may_enter_next(), carry)

    def test_a_removal_ended_does_not_hold_it(self):
        removal = skill.new_removal({"web": ["service"]}, None, False)
        removal["done"] = list(skill.phases_of(removal))
        self.assertFalse(skill.removal_open(removal))
        self.assertTrue(self.apply(removal=removal).may_enter_next())


class TestTheCarryByEnvironment(unittest.TestCase):
    def test_a_new_carry_names_dev(self):
        self.assertEqual(skill.new_carry()["environment"], "dev")

    def test_the_accessors_answer_their_empty_value_outside_the_carry_s_environment(self):
        c = skill.new_carry()
        removal = skill.new_removal({"web": ["service"]}, None, False)
        c.update(project={"id": PID, "how": "created"}, apisEnabled=True, removal=removal)
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), c)
        self.assertEqual((a.project, a.apis_enabled, a.removal),
                         ({"id": PID, "how": "created"}, True, removal))
        a.env = "hom"
        self.assertEqual((a.project, a.apis_enabled, a.removal), (None, False, None))
        # The carry itself is untouched: only entering hom clears it.
        self.assertEqual(c["project"], {"id": PID, "how": "created"})

    def test_entering_another_environment_clears_its_fields_only(self):
        c = skill.new_carry()
        c.update(made=["gcp_deploy-setup: created"], changed=True,
                 apisTries=3, apisPolled=True)
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), c)
        a.enter("hom")
        self.assertEqual(c["environment"], "hom")
        self.assertEqual((c["apisTries"], c["apisPolled"]), (0, False))
        self.assertEqual((c["made"], c["changed"]), (["gcp_deploy-setup: created"], True))
        self.assertEqual(skill._valid_carry(c), c)

    def test_a_carry_written_before_this_stage_is_dev_s(self):
        old = skill.new_carry()
        del old["environment"]
        old["project"] = {"id": PID, "how": "created"}
        valid = skill._valid_carry(old)
        self.assertEqual(valid["environment"], "dev")
        self.assertEqual(valid["project"], {"id": PID, "how": "created"})

    def test_an_environment_not_declared_or_unknown_is_refused(self):
        for environment, declared in (("prd", None), ("hom", ["dev"]), ("", None), (None, None),
                                      (1, None), (["hom"], None)):
            c = dict(skill.new_carry(), environment=environment)
            self.assertIsNone(skill._valid_carry(c, declared), environment)
        c = dict(skill.new_carry(), environment="hom")
        self.assertEqual(skill._valid_carry(c, ["dev", "hom"]), c)

    def test_a_project_of_another_environment_is_refused(self):
        c = dict(skill.new_carry(), environment="hom",
                 project={"id": PID, "how": "created"})
        self.assertIsNone(skill._valid_carry(c, ["dev", "hom"]))
        c["project"] = {"id": HOM_PID, "how": "created"}
        self.assertEqual(skill._valid_carry(c, ["dev", "hom"]), c)
        c = dict(skill.new_carry(), project={"id": HOM_PID, "how": "found"})
        self.assertIsNone(skill._valid_carry(c))

    def test_the_declared_environments_of_the_file(self):
        self.assertEqual(skill.declared_environments(DECL2), ["dev", "hom"])
        self.assertEqual(skill.declared_environments(DECL), ["dev"])
        self.assertEqual(skill.declared_environments(dict(DECL, environments={})),
                         [PP.TAKEN_OUT])
        self.assertIsNone(skill.declared_environments(None))


class TestTwoEnvironments(unittest.TestCase):
    MISSING = ("missing: web", "create")

    def test_dev_is_made_before_hom_each_in_its_own_project(self):
        first = FakePlan2(dev=env_rows("dev", services=self.MISSING),
                          hom=env_rows("hom", services=self.MISSING))
        again = FakePlan2(hom=env_rows("hom", services=self.MISSING))
        h = Harness([first, again, FakePlan2()],
                    {"gcp_deploy-setup": res("created")}).run()
        self.assertEqual(deploy_envs(h), [("dev", PID), ("hom", HOM_PID)])
        self.assertEqual(h.carry["environment"], "hom")
        self.assertEqual(h.block["status"], "updated")
        # Three plans: the first, hom's own after dev changed the cloud, the last.
        self.assertEqual(len(h.plan_calls), 3)

    def test_hom_alone_leaves_dev_untouched(self):
        first = FakePlan2(hom=env_rows("hom", services=self.MISSING))
        h = Harness([first, FakePlan2()], {"gcp_deploy-setup": res("created")}).run()
        self.assertEqual(deploy_envs(h), [("hom", HOM_PID)])
        self.assertEqual(len(h.plan_calls), 2)  # no plan of hom: dev changed nothing

    def test_a_stop_in_dev_holds_hom(self):
        first = FakePlan2(dev=env_rows("dev", services=self.MISSING),
                          hom=env_rows("hom", services=self.MISSING))
        h = Harness([first, first], {"gcp_deploy-setup": res("failed", answer=["No."])}).run()
        self.assertEqual(deploy_envs(h), [("dev", PID)])
        self.assertEqual(h.carry["environment"], "dev")

    def test_apis_enabled_in_dev_hold_hom_in_a_later_command(self):
        # A later command of a run whose dev enabled APIs: dev has nothing left by its
        # plan, but the carry still waits for its APIs: hom is not entered.
        c = dict(skill.new_carry(), apisEnabled=True, changed=True)
        first = FakePlan2(hom=env_rows("hom", services=self.MISSING))
        h = Harness([first, first], {"gcp_deploy-setup": res("created")}, carry=c,
                    ctx=FakeCtx(step=False)).run()
        self.assertEqual(h.called("gcp_deploy-setup"), [])
        self.assertEqual(h.carry["environment"], "dev")

    def test_a_carry_of_hom_goes_on_in_hom_and_passes_dev_over(self):
        c = dict(skill.new_carry(), environment="hom", changed=True)
        first = FakePlan2(hom=env_rows("hom", services=self.MISSING))
        h = Harness([first, FakePlan2()], {"gcp_deploy-setup": res("created")}, carry=c).run()
        self.assertEqual(deploy_envs(h), [("hom", HOM_PID)])
        self.assertEqual(h.carry["environment"], "hom")

    def test_a_project_of_dev_given_for_hom_is_never_taken(self):
        first = FakePlan2(hom=env_rows("hom", environment_dev=("missing", "create")))
        h = Harness([first], {"gcp_environment-create": res("unchanged", projectId=PID)}).run()
        self.assertEqual(names(h), ["gcp_environment-create"])
        self.assertEqual(h.called("gcp_environment-create")[0][1]["environment"], "hom")
        self.assertIsNone(h.carry["project"])
        sentence = skill.OTHER_ENVIRONMENT_PROJECT % (PID, "hom")
        self.assertIn(sentence, h.lines)
        self.assertEqual(h.block["pending"], [skill.item("environment hom", sentence[:-1])])
        self.assertEqual(h.block["status"], "failed")

    def test_the_secrets_of_hom_by_their_own_names(self):
        first = FakePlan2(hom=env_rows("hom", ci_secrets=("missing: GCP_HOM_PROJECT_ID", "set")),
                          hom_out={"ciVariables": {"GCP_WIF_PROVIDER": "projects/2/p"}})
        h = Harness([first, FakePlan2()], {"github_variables-set": res("updated")}).run()
        calls = h.called("github_variables-set")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["variables"], ",".join((
            "GCP_HOM_PROJECT_ID=" + HOM_PID, "GCP_HOM_WIF_PROVIDER=projects/2/p",
            "GCP_HOM_CI_ACCOUNT=demo-ci@%s.iam.gserviceaccount.com" % HOM_PID,
            "GCP_HOM_IMAGE_PATH=us-central1-docker.pkg.dev/%s/demo" % HOM_PID)))

    def test_dev_not_idle_is_passed_over_while_the_carry_holds_hom(self):
        # A later command of a run whose carry is hom's and holds the GCP project it
        # created: dev has something to do, but the run may not leave hom; dev is passed
        # over and hom's steps still run.
        c = dict(skill.new_carry(), environment="hom",
                 project={"id": HOM_PID, "how": "created"})
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), c)
        a.environments = lambda: ["dev", "hom"]
        self.assertIsNone(a.go_to("dev", False))
        seen = []
        a.each_environment(lambda e: False, lambda: seen.append(a.env))
        self.assertEqual(seen, ["hom"])
        self.assertEqual(c["environment"], "hom")
        self.assertEqual(c["project"], {"id": HOM_PID, "how": "created"})
        # A later environment still waits for the carry's: hom held by dev's APIs.
        c = dict(skill.new_carry(), apisEnabled=True)
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), c)
        a.environments = lambda: ["dev", "hom"]
        self.assertFalse(a.go_to("hom", False))

    def test_a_start_cut_in_hom_is_found_by_hom_s_database(self):
        # The start was asked in hom and cut by a limit; dev's database is not read: the
        # instance found running in hom's view is this run's start, and it costs.
        c = dict(skill.new_carry(), environment="hom", startAsked=True)
        plan = FakePlan2(dev_out={"database": None})
        self.assertIsNone(plan.outputs.get("database"))
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), c, plan_fn=lambda args: plan)
        a.make_plan({}, step=False)
        self.assertTrue(c["startedInstance"])
        self.assertIn("gcp-cloud-sql_instance-start: updated", a.made)


PUBLIC_DECL2 =dict(DECL2, components=[dict(DECL["components"][0], public=True)])


class TestAConfirmationOfTheUnion(unittest.TestCase):
    """confirmPublic is compared with what the whole plan opens: the union of both
    environments', each named once."""

    def plan(self):
        public = [{"component": "web", "state": "open", "addresses": [PP.OWN_ADDRESS]}]
        closed = [{"component": "web", "state": "closed", "addresses": [PP.OWN_ADDRESS]}]
        return FakePlan2(decl=PUBLIC_DECL2,
                         hom=env_rows("hom", services=("differs: web", "update")),
                         dev_out={"opens": [], "repositoryPublic": ["web"], "public": public},
                         hom_out={"opens": ["web"], "repositoryPublic": ["web"],
                                  "public": closed},
                         opens=["web"])

    def test_the_union_is_accepted_and_opens_hom_only(self):
        after = FakePlan2(decl=PUBLIC_DECL2, dev_out={"opens": [], "repositoryPublic": ["web"]},
                          hom_out={"opens": [], "repositoryPublic": ["web"]}, opens=[])
        h = Harness([self.plan(), after], {"gcp_deploy-setup": res("updated", opened=["web"])},
                    args={"confirmPublic": "web"}).run()
        self.assertNotIn(skill.CONFIRM_PUBLIC_NOT_EXACT % ("web", "web"), h.lines)
        opened = [c[1] for c in h.called("gcp_deploy-setup") if "confirmPublic" in c[1]]
        self.assertEqual([(a["environment"], a["projectId"]) for a in opened],
                         [("hom", HOM_PID)])
        self.assertEqual(h.block["status"], "updated")

    def test_more_than_the_union_is_refused(self):
        h = Harness([self.plan()], {}, args={"confirmPublic": "api,web"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.CONFIRM_PUBLIC_NOT_EXACT % ("api,web", "web"), h.lines)



# ---------------------------------------------------------------------------
# Stage 6.3b: the promotion of hom in ci.yml, the database's notice of an environment
# added, and the stop of a proposal

PROMOTED = "a" * 40
PROMOTED_DECL = dict(DECL, environments={"dev": {}, "hom": {"version": PROMOTED}})
CREATED_PR = res("created", pullRequest={"number": 7, "url": "https://x/pull/7"})


class TestPromotionInApply(unittest.TestCase):
    def generate(self, decl, **outputs):
        dev = env_rows("dev", ci=("differs", "generate"))
        plan = FakePlan2(dev=dev, decl=decl, dev_out=dict(generate=True, **outputs),
                         generate=True, **outputs)
        h = Harness([plan, plan], {"github_ci-setup": res("updated"),
                                   "github_pull-request-open": CREATED_PR}).run()
        calls = h.called("github_ci-setup")
        self.assertEqual(len(calls), 1)
        return calls[0][1]

    def test_the_ci_file_is_generated_with_the_plans_own_arguments(self):
        a = self.generate(PROMOTED_DECL, ciPromoted=PROMOTED,
                          ciPromotedComponents=["web:web"])
        self.assertEqual(a, PP.ci_args(PP.Declaration(PROMOTED_DECL), VALUES["workflows"],
                                       "main", ["web"], (PROMOTED, ["web:web"]), "apply"))
        self.assertEqual((a["promoted"], a["promotedComponents"]), (PROMOTED, "web:web"))
        self.assertNotIn("ref", a)  # the skill's default: keep

    def test_no_promotion_passes_none(self):
        for outputs in ({}, {"ciPromoted": None, "ciPromotedComponents": []},
                        {"ciPromoted": None, "ciPromotedComponents": None}):
            a = self.generate(DECL2, **outputs)
            self.assertEqual(a, PP.ci_args(PP.Declaration(DECL2), VALUES["workflows"], "main",
                                           ["web"], None, "apply"), outputs)
            self.assertNotIn("promoted", a)

    def test_an_environment_added_warns_of_the_database_too(self):
        # Finding (a): web already has the database in the repository's copy, which
        # declares dev alone; the folder adds hom, which makes one more database.
        def proposed(repository_environments):
            plan = FakePlan(rows=rows(declaration=("changed here", "propose"),
                                      database=("not checked until the change is merged",
                                                "none")),
                            decl=DECL2, repositoryEnvironments=repository_environments,
                            repositoryDatabaseComponents=["web"],
                            changed=[".aleogr/project.json"])
            return Harness([plan], {"github_pull-request-open": CREATED_PR}).run()
        h = proposed(["dev"])
        self.assertEqual(h.called("github_pull-request-open")[0][1]["note"],
                         "%s %s" % (skill.PROPOSAL_WARNING, skill.DATABASE_WARNING))
        self.assertTrue(h.apply.adds_database())
        h = proposed(["dev", "hom"])
        self.assertNotIn("note", h.called("github_pull-request-open")[0][1])
        self.assertFalse(h.apply.adds_database())

    def test_what_project_promote_imports_exists(self):
        for name in ("proposal_stop", "pull_request_note", "first_sentence"):
            self.assertTrue(callable(getattr(skill, name)), name)
        self.assertEqual(skill.PR_HOW, "merge %s, then run /aleogr:project-apply confirm=yes")


class TestProposalStop(unittest.TestCase):
    """The stop of a proposal, a module function (stage 6.3b): its text is the one
    Apply.proposal_ending said."""

    PUSHED = ("The branch aleogr/change-abc123 could not be pushed: x; nothing reached "
              "GitHub, and the commit is kept in the local branch aleogr/change-abc123.")

    def test_a_local_branch(self):
        r = res("failed", answer=[self.PUSHED])
        cause = self.PUSHED
        st, items, sentences, changed = skill.proposal_stop(r, [skill.LOCAL_CI])
        self.assertEqual((st, changed), ("updated", True))
        self.assertEqual(items, [skill.item("declaration", skill.BRANCH_HOW % (
            skill.as_how(cause), "aleogr/change-abc123", skill.BRANCH_NEXT))])
        self.assertEqual(sentences, [cause, skill.FILES_IN_BRANCH % "aleogr/change-abc123"])
        st, items, sentences, changed = skill.proposal_stop(r, [])
        self.assertEqual(items, [skill.item("declaration", skill.BRANCH_ONLY_HOW % (
            skill.as_how(cause), "aleogr/change-abc123", skill.BRANCH_NEXT))])
        self.assertEqual(sentences, [cause])

    def test_the_other_endings(self):
        updated = res("updated", answer=["The branch is on GitHub."])
        self.assertEqual(skill.proposal_stop(updated, []), (
            "updated", [skill.item("declaration", "The branch is on GitHub")],
            ["The branch is on GitHub."], True))
        failed = res("failed", answer=["GitHub refused it.", "More.", "And more."])
        self.assertEqual(skill.proposal_stop(failed, [".aleogr/project.json"]), (
            "updated", [skill.item("declaration", skill.FILES_KEPT_HOW % "GitHub refused it")],
            ["GitHub refused it.", skill.FILES_KEPT % ".aleogr/project.json"], False))
        self.assertEqual(skill.proposal_stop(failed, []), (
            "failed", [skill.item("declaration", "GitHub refused it")],
            ["GitHub refused it.", "More."], False))
        same = res("unchanged", answer=["Nothing to propose."])
        self.assertEqual(skill.proposal_stop(same, []), (
            "failed", [skill.item("declaration", skill.VERIFY_HOW)],
            ["Nothing to propose."], False))

    def test_proposal_ending_says_it(self):
        plan = FakePlan(rows=rows(declaration=("changed here", "propose")),
                        changed=[".aleogr/project.json"])
        r = res("failed", answer=[self.PUSHED])
        h = Harness([plan], {"github_pull-request-open": r}).run()
        st, items, sentences, _changed = skill.proposal_stop(r, [])
        self.assertEqual(h.block["status"], st)
        self.assertEqual(h.block["pending"][0], items[0])
        for sentence in sentences:
            self.assertIn(sentence, h.lines)


if __name__ == "__main__":
    unittest.main()
