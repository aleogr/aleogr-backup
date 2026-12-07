"""Unit tests of project-promote: the order of the refusals, nothing written before the last
of them, the order of a proposal's steps, the restore after a stop, and that ci.yml is never
written by this module but by the backup's restore.

Promote is given a read of the declaration, a plan function that returns a fake plan (rows,
outputs and pending items, with a real Declaration) and a call function that answers each
invocation from canned result objects; every step is recorded in one list of events, so the
order is checked as it happened. Two tests run with the shared Context in a temporary
folder, so that the allowlist of files, the backup and its restore are the real ones. No
command and no provider runs. The scenarios project-promote-* cover the rest in the direct
mode.
"""

import copy
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill  # noqa: E402

PLUGIN = "aleogr"
skill = load_skill(PLUGIN, "project-promote")
PP = skill.PP

HEAD = "1" * 40
OLD = "a" * 40
OTHER = "2" * 40
URL = "https://github.com/example-org/demo/actions/runs/100000012"
PR_URL = "https://github.com/example-org/demo/pull/7"
DECL_PATH = ".aleogr/project.json"
CI_PATH = ".github/workflows/ci.yml"

DECL = {
    "$schema": PP.SCHEMA, "version": 1, "name": "demo",
    "repo": {"provider": "github", "owner": "example-org", "name": "demo",
             "visibility": "private", "description": "Demo project", "topics": [],
             "settings": {"mergeCommit": True, "squash": True, "rebase": False,
                          "deleteBranchOnMerge": True, "issues": True, "wiki": False,
                          "projects": False}},
    "components": [{"name": "api", "stack": "go", "path": "services/api", "version": "1.27"},
                   {"name": "web", "stack": "go", "path": "web", "version": "1.27"}],
    "cloud": {"provider": "gcp", "region": "us-central1"},
    "environments": {"dev": {}, "hom": {"tenants": ["acme"]}},
}

ROWS = [("repository", "exists", "none"), ("declaration", "in the repository", "none"),
        ("components", "as declared", "none"), ("ci", "as declared", "none"),
        ("environment dev", "exists", "none"), ("services", "as declared", "none"),
        ("environment hom", "exists", "none"), ("services hom", "as declared", "none")]


def decl(version=None, environments=None):
    d = copy.deepcopy(DECL)
    if environments is not None:
        d["environments"] = environments
    if version:
        d["environments"]["hom"]["version"] = version
    return d


def deploy_result(names=("api", "web"), missing=(), status="unchanged"):
    services = [{"component": n, "exists": n not in missing} for n in names]
    return {"status": status, "outputs": {"services": services, "missing": list(missing)}}


class FakeReads(object):
    def __init__(self, data, failure=None, deploy=None):
        self.decl = PP.Declaration(data)
        self.values = {"workflows": "aleogr/aleogr"}
        self.describe = {"outputs": {"defaultBranch": "main"}}
        self.failure = failure
        self.deploy = deploy


class FakePlan(object):
    def __init__(self, data=None, rows=None, failure=None, pending=(), hom=None, **outputs):
        self.reads = FakeReads(data or decl(), failure=failure)
        self.items = list(rows or ROWS)
        self.pending = list(pending)
        self.outputs = {"defaultBranch": "main", "ciDeployComponents": ["api", "web"]}
        self.outputs.update(outputs)
        self.hom = FakeReads(data or decl(), deploy=deploy_result() if hom is None else hom)

    @property
    def failure(self):
        return self.reads.failure

    def of(self, environment):
        assert environment == "hom", environment
        view = copy.copy(self)
        view.reads = self.hom
        return view


def rows(**changes):
    out = []
    for name, st, act in ROWS:
        key = name.replace(" ", "_")
        if key in changes:
            st, act = changes[key]
        out.append((name, st, act))
    return out


def res(status="unchanged", answer=(), pending=(), **outputs):
    return {"status": status, "outputs": outputs, "answer": list(answer),
            "pending": list(pending)}


def run_of(sha=HEAD, status="completed", conclusion="success"):
    return {"headSha": sha, "status": status, "conclusion": conclusion, "url": URL,
            "branch": "main", "event": "push"}


def describe(head=HEAD, run="ok", changed=None, version=None):
    o = {"head": head, "run": run_of() if run == "ok" else run}
    if version:
        o["commit"] = {"sha": version, "components": [], "why": None,
                       "changed": ["services/api/main.go"] if changed is None else changed}
    return res(**o)


def ci_ok(promoted=HEAD):
    return res("updated", ["The file ci.yml was written."], promoted=promoted)


def pr_ok():
    return res("created", ["The pull request #7 was opened: %s." % PR_URL],
               pullRequest={"number": 7, "url": PR_URL, "branch": "aleogr/change-abc123"})


class FakeBackup(object):
    def __init__(self, events, ok=True, restores=True):
        self.events = events
        self.ok = ok
        self.restores = restores

    def restore(self):
        self.events.append(("restore",))
        return self.restores

    def discard(self):
        self.events.append(("discard",))


class FakeCtx(object):
    """The parts of a Context that project-promote uses; every write is an event."""

    def __init__(self, events, backup_ok=True, restores=True, write_ok=True):
        self.events = events
        self.backup_ok = backup_ok
        self.restores = restores
        self.write_ok = write_ok
        self.files = {}

    def backup(self, paths):
        self.events.append(("backup", tuple(paths)))
        return FakeBackup(self.events, self.backup_ok, self.restores)

    def write_file(self, path, content):
        self.events.append(("write", path))
        self.files[path] = content
        return self.write_ok

    def result(self, status, outputs, resources=(), pending=(), cost=None, lines=(), **kw):
        block = common.result_block(skill.FAMILY, skill.PROVIDER, skill.ACTION, status,
                                    outputs, mode="apply", resources=resources,
                                    pending=pending, cost=cost)
        return common.Result(block, lines)


class Harness(object):
    """One run of project-promote with a fake declaration read, plan and calls."""

    def __init__(self, plan=None, answers=None, data=None, read_failure=None, args=None,
                 **ctx):
        self.events = []
        self.ctx = FakeCtx(self.events, **ctx)
        self.plan_obj = plan if plan is not None else FakePlan()
        self.data = data if data is not None else self.plan_obj.reads.decl.data
        self.read_failure = read_failure
        self.args = args or {}
        self.answers = {"github_promotion-describe": describe(),
                        "github_ci-setup": ci_ok(), "github_pull-request-open": pr_ok()}
        self.answers.update(answers or {})
        self.calls = []

    def read(self):
        self.events.append(("read",))
        return FakeReads(self.data, failure=self.read_failure)

    def plan(self):
        self.events.append(("plan",))
        return self.plan_obj

    def call(self, command, name, a):
        for v in a.values():
            assert isinstance(v, str), (name, a)
        self.events.append(("call", name))
        self.calls.append((name, dict(a)))
        r = self.answers[name]
        if isinstance(r, BaseException):
            raise r
        return copy.deepcopy(r)

    def run(self):
        self.result = skill.Promote(self.args, self.ctx, plan_fn=self.plan, call_fn=self.call,
                                    read_fn=self.read).run()
        self.block = self.result.block
        self.lines = list(self.result.lines)
        return self

    def kinds(self):
        return [e[0] if e[0] != "call" else e[1] for e in self.events]

    def writes(self):
        return [e for e in self.events if e[0] in ("backup", "write", "restore")
                or (e[0] == "call" and e[1] in ("github_ci-setup",
                                                 "github_pull-request-open"))]

    def called(self, name):
        return [a for n, a in self.calls if n == name]


WRITES = ("github_ci-setup", "github_pull-request-open")


class TestOrderOfRefusals(unittest.TestCase):
    """Each refusal in its place: a case that breaks every later rule as well ends on the
    earliest one, and none of them writes anything."""

    def refused(self, h, status, sentence):
        h.run()
        self.assertEqual(h.block["status"], status, h.lines)
        self.assertTrue(any(l.startswith(sentence) for l in h.lines), (sentence, h.lines))
        self.assertEqual(h.writes(), [], h.events)
        self.assertNotIn("write", h.kinds())
        return h

    def everything_wrong(self, upto):
        """A Harness whose plan and reads break every rule from step `upto` on."""
        plan = FakePlan(rows=rows(declaration=("this folder is behind", "update"),
                                  ci=("differs", "generate")),
                        ciDeployComponents=[], hom=deploy_result(missing=("api", "web")))
        h = Harness(plan=plan, answers={"github_promotion-describe": describe(run=None)})
        if upto > 3:
            plan.items = rows(ci=("differs", "generate"))
        if upto > 4:
            h.answers["github_promotion-describe"] = describe()
        if upto > 5:
            plan.items = rows()
        if upto > 6:
            plan.outputs["ciDeployComponents"] = ["api", "web"]
        if upto > 7:
            plan.hom.deploy = deploy_result()
        return h

    def test_arguments_first(self):
        h = Harness(args={"mode": "plan"})
        self.refused(h, "failed", "mode is not an argument of project-promote")
        self.assertEqual(h.events, [])

    def test_invalid_declaration_before_the_plan(self):
        failure = PP.Failure("The declaration .aleogr/project.json is not valid JSON.",
                             "declaration", "fix .aleogr/project.json: it is not valid JSON")
        h = self.refused(Harness(read_failure=failure), "failed",
                         "The declaration .aleogr/project.json is not valid JSON.")
        self.assertEqual(h.kinds(), ["read"])

    def test_no_cloud_and_no_hom_before_the_plan(self):
        d = decl()
        del d["cloud"]
        h = self.refused(Harness(data=d), "failed", "The declaration .aleogr/project.json has "
                         "no cloud")
        self.assertEqual(h.kinds(), ["read"])
        h = self.refused(Harness(data=decl(environments={"dev": {}})), "failed",
                         skill.NO_HOM)
        self.assertEqual(h.kinds(), ["read"])

    def test_failed_plan_is_relayed(self):
        failure = PP.Failure("The repository example-org/demo could not be read.", "repository",
                             "x", called=True)
        h = self.refused(Harness(plan=FakePlan(failure=failure)), "failed",
                         "The repository example-org/demo could not be read.")
        self.assertEqual(h.kinds(), ["read", "plan"])
        self.assertEqual(h.block["pending"][0]["how"], "/aleogr:project-promote")

    def test_declaration_row_before_the_run(self):
        h = self.refused(self.everything_wrong(3), "pending",
                         skill.FOLDER_NOT_READY % "this folder is behind")
        self.assertEqual(h.kinds(), ["read", "plan"])
        self.assertEqual(h.block["pending"][0]["how"], skill.BEHIND_HOW)

    def test_open_pull_request_says_its_own_how(self):
        own = {"item": "pull request #4 is open", "reason": "manual",
               "how": "merge https://github.com/example-org/demo/pull/4, then run "
                      "/aleogr:project-apply confirm=yes"}
        plan = FakePlan(rows=rows(declaration=("proposed in pull request #4", "merge it")),
                        pending=[own])
        h = self.refused(Harness(plan=plan), "pending", "This folder is not the head")
        self.assertEqual(h.block["pending"][0]["how"],
                         own["how"] + ", then run /aleogr:project-promote")

    def test_folder_changed_here(self):
        plan = FakePlan(rows=rows(declaration=("changed here", "propose")))
        h = self.refused(Harness(plan=plan), "pending", "This folder is not the head")
        self.assertEqual(h.block["pending"][0]["how"], skill.CHANGED_HOW)

    def test_run_before_ci(self):
        h = self.refused(self.everything_wrong(4), "pending", "The workflow ci.yml has no run")
        self.assertEqual(h.kinds(), ["read", "plan", "github_promotion-describe"])

    def test_ci_before_the_deploy_jobs(self):
        self.refused(self.everything_wrong(5), "pending", "The file ci.yml is not as declared")

    def test_deploy_jobs_before_the_services(self):
        self.refused(self.everything_wrong(6), "pending", skill.NOTHING_DEPLOYS)

    def test_services_of_hom(self):
        h = self.refused(self.everything_wrong(7), "pending",
                         "The environment hom has no service of api and web")
        self.assertEqual(h.block["pending"][0]["item"], "services hom")

    def test_everything_right_proposes(self):
        h = self.everything_wrong(8).run()
        self.assertEqual(h.block["status"], "updated", h.lines)

    def test_service_not_read_counts_as_lacking(self):
        for hom in (None, deploy_result(status="failed"), deploy_result(names=("api",))):
            plan = FakePlan()
            plan.hom.deploy = hom
            h = self.refused(Harness(plan=plan), "pending", "The environment hom has no "
                             "service of")
            self.assertIn("web", h.lines[0])

    def test_a_service_of_a_component_without_deploy_job_is_not_needed(self):
        plan = FakePlan(ciDeployComponents=["api"], hom=deploy_result(missing=("web",)))
        h = Harness(plan=plan).run()
        self.assertEqual(h.block["status"], "updated", h.lines)
        self.assertEqual(h.called("github_ci-setup")[0]["promotedComponents"],
                         "api:services/api")


class TestTheRun(unittest.TestCase):
    """Only the head whose run of ci.yml completed with success is promoted."""

    def outcome(self, run, head=HEAD):
        h = Harness(answers={"github_promotion-describe": describe(head=head, run=run)}).run()
        self.assertNotIn("write", h.kinds())
        self.assertEqual([c for c in h.kinds() if c in WRITES], [])
        return h

    def test_no_run(self):
        h = Harness(answers={"github_promotion-describe": res(head=HEAD, run=None)}).run()
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.lines[0], skill.NO_RUN % ("main", HEAD[:7]))
        self.assertEqual(h.writes(), [])

    def test_a_run_of_another_commit(self):
        h = self.outcome(run_of(sha=OTHER))
        self.assertEqual(h.block["status"], "pending")
        self.assertEqual(h.lines[0], skill.RUN_OTHER % ("main", OTHER[:7], HEAD[:7]))

    def test_a_run_in_progress(self):
        for status in ("in_progress", "queued", None):
            h = self.outcome(run_of(status=status, conclusion=None))
            self.assertEqual(h.block["status"], "pending")
            self.assertTrue(h.lines[0].startswith("The run of ci.yml on the commit 1111111 "
                                                  "has not ended"), h.lines)

    def test_a_run_that_failed_is_named(self):
        for conclusion in ("failure", "cancelled", "skipped", None):
            h = self.outcome(run_of(conclusion=conclusion))
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(URL, h.lines[0])
            self.assertIn(URL, h.block["pending"][0]["how"])

    def test_a_failed_read_is_relayed(self):
        h = Harness(answers={"github_promotion-describe": res(
            "failed", ["The runs of ci.yml in example-org/demo could not be read: x."],
            head=HEAD)}).run()
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.lines[0], "The runs of ci.yml in example-org/demo could not be "
                                     "read: x.")
        self.assertEqual(h.writes(), [])

    def test_a_head_that_is_not_a_commit(self):
        h = self.outcome(run_of(), head="1111111")
        self.assertEqual(h.block["status"], "failed")

    def test_the_read_asks_the_run_and_the_version(self):
        h = Harness().run()
        self.assertEqual(h.called("github_promotion-describe")[0],
                         {"owner": "example-org", "name": "demo", "branch": "main",
                          "run": "yes"})
        plan = FakePlan(data=decl(version=OLD))
        h = Harness(plan=plan, answers={"github_promotion-describe": describe(
            version=OLD)}).run()
        self.assertEqual(h.called("github_promotion-describe")[0]["commit"], OLD)


class TestNothingToPromote(unittest.TestCase):
    def test_the_head_is_the_version(self):
        plan = FakePlan(data=decl(version=HEAD))
        h = Harness(plan=plan, answers={"github_promotion-describe": describe(
            version=HEAD, changed=[])}).run()
        self.assertEqual(h.block["status"], "unchanged")
        self.assertEqual(h.lines, [skill.NOTHING_SAME % HEAD[:7]])
        self.assertEqual(h.writes(), [])

    def test_only_the_generated_files_changed(self):
        for changed in ([DECL_PATH], [CI_PATH], [DECL_PATH, CI_PATH], []):
            plan = FakePlan(data=decl(version=OLD))
            h = Harness(plan=plan, answers={"github_promotion-describe": describe(
                version=OLD, changed=changed)}).run()
            self.assertEqual(h.block["status"], "unchanged", changed)
            self.assertEqual(h.writes(), [])

    def test_a_change_of_code_is_promoted(self):
        plan = FakePlan(data=decl(version=OLD))
        h = Harness(plan=plan, answers={"github_promotion-describe": describe(
            version=OLD, changed=[DECL_PATH, "web/main.go"])}).run()
        self.assertEqual(h.block["status"], "updated")


class TestTheProposal(unittest.TestCase):
    def test_the_order(self):
        h = Harness().run()
        self.assertEqual(h.kinds(), ["read", "plan", "github_promotion-describe", "backup",
                                     "write", "github_ci-setup",
                                     "github_pull-request-open", "discard"])
        self.assertEqual(h.events[3], ("backup", (DECL_PATH, CI_PATH)))
        self.assertEqual(h.events[4], ("write", DECL_PATH))

    def test_the_declaration_written(self):
        h = Harness().run()
        text = h.ctx.files[DECL_PATH]
        self.assertIn('"environments": { "dev": {}, "hom": { "tenants": ["acme"], '
                      '"version": "%s" } }' % HEAD, text)
        expected = decl(version=HEAD)
        self.assertEqual(text, skill.PD.canonical_text(skill.PD.canonical(expected)))
        self.assertNotIn("version", decl()["environments"]["hom"])  # the plan's left alone

    def test_the_ci_setup_arguments(self):
        h = Harness().run()
        a = h.called("github_ci-setup")[0]
        self.assertEqual(a["mode"], "apply")
        self.assertEqual(a["ref"], "latest")
        self.assertEqual(a["promoted"], HEAD)
        self.assertEqual(a["promotedComponents"], "api:services/api,web:web")
        self.assertEqual(a["deployComponents"], "api,web")
        plan = h.plan_obj
        self.assertEqual(a, PP.ci_args(plan.reads.decl, "aleogr/aleogr", "main", ["api", "web"],
                                       (HEAD, ["api:services/api", "web:web"]), "apply",
                                       ref="latest"))

    def test_the_head_paths_are_today_s(self):
        # The promoted version had api elsewhere: the head is promoted, with its own path.
        plan = FakePlan(data=decl(version=OLD))
        h = Harness(plan=plan, answers={"github_promotion-describe": describe(
            version=OLD)}).run()
        a = h.called("github_ci-setup")[0]
        self.assertEqual(a["promoted"], HEAD)
        self.assertEqual(a["promotedComponents"], "api:services/api,web:web")

    def test_the_pull_request(self):
        h = Harness().run()
        a = h.called("github_pull-request-open")[0]
        self.assertEqual(a["paths"], ".aleogr/project.json,.github/workflows/ci.yml")
        self.assertEqual(a["title"], "Promote 1111111 to hom")
        self.assertEqual(a["mode"], "apply")
        self.assertEqual(a["note"], skill.NOTE % ("api and web", HEAD))
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["outputs"], {
            "commit": HEAD, "components": ["api", "web"],
            "pullRequest": {"number": 7, "url": PR_URL}})
        self.assertEqual(h.block["pending"][0]["item"], "pull request #7 is open")
        self.assertIn(skill.PROPOSED % (HEAD[:7], HEAD, "api and web"), h.lines)
        self.assertEqual(h.lines[-1], PR_URL)

    def test_the_note_fits(self):
        names = ["component-%02d" % i for i in range(20)]
        text = skill.note(names, HEAD)
        self.assertLessEqual(len(text), skill.NOTE_LIMIT)
        self.assertEqual(text, skill.NOTE_SHORT % HEAD)
        for t in (skill.NOTE % ("api and web", HEAD), skill.NOTE_SHORT % HEAD):
            self.assertFalse(re.search(r'["`$\\\n]', t))

    def test_it_never_deploys_or_merges(self):
        h = Harness().run()
        self.assertEqual([n for n, _a in h.calls], ["github_promotion-describe",
                                                    "github_ci-setup",
                                                    "github_pull-request-open"])
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("gcp_deploy", "pr merge", "ctx.write(", "ctx.run(", "ctx.remove_file"):
            self.assertNotIn(word, text)

    def test_the_item_after_the_pull_request(self):
        h = Harness().run()
        how = h.block["pending"][0]["how"]
        self.assertEqual(how, skill.MERGE_HOW % (PR_URL, HEAD[:7]))
        self.assertTrue(how.startswith("merge %s: the merge deploys the commit 1111111 to "
                                       "hom." % PR_URL))
        self.assertNotEqual(how, skill.PA.PR_HOW % PR_URL)


PUSH_REFUSED = res("failed", [
    "The branch aleogr/change-abc123 could not be pushed: x; nothing reached GitHub, and "
    "the commit is kept in the local branch aleogr/change-abc123.",
    "This folder is back on main."])
PUSHED_NOT_OPENED = res("updated", [
    "The branch aleogr/change-abc123 is on GitHub, but the pull request was not opened: x.",
    "Open it with: gh pr create ..."],
    pending=[{"item": "open the pull request", "reason": "manual",
              "how": "gh pr create --repo example-org/demo --head aleogr/change-abc123"}])
NOT_COMMITTED = res("failed", ["The account of gh could not be read: x.",
                               "Nothing was committed, and nothing reached GitHub."])


class TestStopOfThePullRequest(unittest.TestCase):
    """A stop of github_pull-request-open itself: files in a local branch are said as
    project-apply says them, with this skill as the next command; files that the answer
    tells were not committed are put back; anything else is left, and said."""

    def test_push_refused_names_this_skill(self):
        h = Harness(answers={"github_pull-request-open": PUSH_REFUSED}).run()
        st, items, sentences, _ = skill.PA.proposal_stop(
            PUSH_REFUSED, [DECL_PATH, CI_PATH], again="run /aleogr:project-promote again")
        self.assertEqual(h.block["status"], st)
        self.assertEqual(h.block["pending"], items)
        how = items[0]["how"]
        self.assertIn("are in the local branch aleogr/change-abc123, not in this folder", how)
        self.assertTrue(how.endswith(": fix the cause, then run /aleogr:project-promote "
                                     "again"), how)
        for s in sentences:
            self.assertIn(s, h.lines)
        self.assertNotIn("restore", h.kinds())
        self.assertIn("discard", h.kinds())

    def test_project_apply_s_text_is_unchanged_by_default(self):
        _st, items, _s, _c = skill.PA.proposal_stop(PUSH_REFUSED, [DECL_PATH])
        self.assertTrue(items[0]["how"].endswith(skill.PA.BRANCH_NEXT))

    def test_a_pushed_branch_keeps_the_command_that_opens_it(self):
        h = Harness(answers={"github_pull-request-open": PUSHED_NOT_OPENED}).run()
        self.assertTrue(h.block["pending"][0]["how"].endswith(
            "gh pr create --repo example-org/demo --head aleogr/change-abc123"))
        self.assertNotIn("restore", h.kinds())

    def test_nothing_committed_restores(self):
        for r in (NOT_COMMITTED,
                  res("failed", ["The change in this folder conflicts with what the "
                                 "repository has now; nothing was committed.",
                                 "Nothing reached GitHub."]),
                  res("unchanged", ["No tooling pull request is open."]),
                  dict(res("failed", ["The command could not be found."]),
                       callError="not-found")):
            h = Harness(answers={"github_pull-request-open": r}).run()
            self.assertEqual(h.kinds()[-3:], ["github_pull-request-open", "restore",
                                              "discard"], r)
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(skill.RESTORED, h.lines)
            self.assertTrue(h.block["pending"][0]["how"].endswith(
                "fix the cause, then run /aleogr:project-promote again"))
            self.assertEqual(h.block["outputs"]["commit"], None)

    def test_an_uncertain_answer_leaves_the_files_and_says_so(self):
        staged = res("failed", [
            "The changed files could not be committed: git refused the commit; nothing "
            "reached GitHub.",
            "The named files stay staged in this folder, and the empty local branch "
            "aleogr/change-abc123 is kept."])
        still = res("failed", ["The changed files could not be committed: x.",
                               "This folder is still on aleogr/change-abc123: git refused "
                               "to switch it back to main."])
        aborted = res("failed", [common.REFUSED_WRITTEN.format(writes="git switch -c x")])
        no_result = dict(res("failed", ["The command gave no result."]),
                         callError="no-result")
        for r in (staged, still, aborted, no_result):
            h = Harness(answers={"github_pull-request-open": r}).run()
            self.assertNotIn("restore", h.kinds(), r)
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(skill.UNKNOWN, h.lines)
            self.assertEqual(h.block["pending"][0]["how"], skill.UNKNOWN_HOW)

    def test_an_abort_of_the_call_leaves_the_files(self):
        h = Harness(answers={"github_pull-request-open": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            h.run()
        self.assertEqual(h.kinds()[-2:], ["github_pull-request-open", "discard"])


class TestRestore(unittest.TestCase):
    """A stop before the pull request's call puts both files back."""

    def stopped(self, h, status="failed"):
        h.run()
        self.assertEqual(h.block["status"], status, h.lines)
        self.assertIn("restore", h.kinds())
        self.assertNotIn("github_pull-request-open", h.kinds())
        self.assertIn(skill.RESTORED, h.lines)
        self.assertEqual(h.block["outputs"]["commit"], None)
        self.assertFalse(any(l.startswith("github_ci-setup: ") for l in h.lines), h.lines)
        return h

    def test_ci_setup_fails(self):
        h = self.stopped(Harness(answers={"github_ci-setup": res(
            "failed", ["The head of the branch main of aleogr/aleogr could not be read."])}))
        self.assertEqual(h.kinds()[-3:], ["github_ci-setup", "restore", "discard"])

    def test_ci_setup_pending(self):
        own = {"item": "workflows", "reason": "manual", "how": "x"}
        h = self.stopped(Harness(answers={"github_ci-setup": res(
            "updated", ["Written."], pending=[own], promoted=HEAD)}), status="failed")
        self.assertIn(own, h.block["pending"])
        h = self.stopped(Harness(answers={"github_ci-setup": res(
            "pending", ["Waits."], promoted=HEAD)}), status="pending")

    def test_ci_setup_without_the_promotion(self):
        self.stopped(Harness(answers={"github_ci-setup": ci_ok(promoted=None)}))
        self.stopped(Harness(answers={"github_ci-setup": ci_ok(promoted=OTHER)}))

    def test_the_declaration_not_written(self):
        h = self.stopped(Harness(write_ok=False))
        self.assertNotIn("github_ci-setup", h.kinds())

    def test_a_restore_that_fails_says_so(self):
        h = Harness(answers={"github_ci-setup": res("failed", ["Failed."])},
                    restores=False).run()
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.NOT_RESTORED, h.lines)
        self.assertEqual(h.block["pending"][0]["how"], skill.NOT_RESTORED_HOW)
        self.assertNotIn("discard", h.kinds())  # the copies are kept

    def test_a_backup_that_fails_writes_nothing(self):
        h = Harness(backup_ok=False).run()
        self.assertEqual(h.block["status"], "failed")
        self.assertEqual(h.lines[0], skill.BACKUP_FAILED)
        self.assertNotIn("write", h.kinds())
        self.assertNotIn("github_ci-setup", h.kinds())

    def test_an_abort_restores_and_goes_on(self):
        for error in (common.TimeLimit(["sleep", "30"]), KeyboardInterrupt(), RuntimeError("x")):
            h = Harness(answers={"github_ci-setup": error})
            with self.assertRaises(type(error)):
                h.run()
            self.assertEqual(h.kinds()[-2:], ["github_ci-setup", "restore"])


class TestCiYmlIsNeverWrittenHere(unittest.TestCase):
    """The entry of ci.yml in FILE_WRITES["project-promote"] exists only for the backup and
    its restore: this module writes ci.yml only by restoring it."""

    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.mkdtemp()
        os.chdir(self.dir)
        os.makedirs(".aleogr")
        os.makedirs(".github/workflows")
        with open(DECL_PATH, "w", encoding="utf-8") as f:
            f.write(skill.PD.canonical_text(skill.PD.canonical(decl())))
        with open(CI_PATH, "w", encoding="utf-8") as f:
            f.write("# aleogr-ci 2 the file as it was\n")
        with open(DECL_PATH, "rb") as f:
            self.decl_before = f.read()
        with open(CI_PATH, "rb") as f:
            self.ci_before = f.read()

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.dir, ignore_errors=True)

    def context(self):
        ctx = common.Context(PLUGIN, "/x", "project-promote", skill, "apply", {})

        def execute(argv, timeout=None, bearer=None):
            raise AssertionError("no command runs: %r" % (argv,))
        ctx.execute = execute
        return ctx

    def run_with(self, ci_answer):
        ctx = self.context()

        def call(command, name, a):
            if name == "github_promotion-describe":
                return describe()
            if name == "github_ci-setup":
                # The other plugin's command writes ci.yml, as github_ci-setup does.
                with open(CI_PATH, "w", encoding="utf-8") as f:
                    f.write("# aleogr-ci 3 written by github_ci-setup\n")
                return ci_answer
            return pr_ok()
        plan = FakePlan()
        r = skill.Promote({}, ctx, plan_fn=lambda: plan, call_fn=call,
                          read_fn=lambda: FakeReads(decl())).run()
        return ctx, r

    def test_a_proposal_writes_only_the_declaration(self):
        import io
        from unittest import mock
        with mock.patch("sys.stderr", io.StringIO()):
            ctx, r = self.run_with(ci_ok())
        self.assertEqual(r.block["status"], "updated")
        self.assertEqual(ctx.writes_run, ["write " + DECL_PATH])

    def test_the_only_write_of_ci_yml_is_the_restore(self):
        import io
        from unittest import mock
        with mock.patch("sys.stderr", io.StringIO()):
            ctx, r = self.run_with(res("failed", ["Failed."]))
        self.assertEqual(r.block["status"], "failed")
        self.assertEqual(ctx.writes_run, ["write " + DECL_PATH,
                                          "restore %s %s" % (DECL_PATH, CI_PATH)])
        with open(DECL_PATH, "rb") as f:
            self.assertEqual(f.read(), self.decl_before)
        with open(CI_PATH, "rb") as f:
            self.assertEqual(f.read(), self.ci_before)

    def test_the_text_writes_no_other_file(self):
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        calls = re.findall(r"write_file\(([^,]+),", text)
        self.assertEqual(calls, ["DECLARATION"])
        self.assertEqual(common.FILE_WRITES["project-promote"],
                         [r"\.aleogr/project\.json", r"\.github/workflows/ci\.yml"])

    def test_without_writes_nothing_runs(self):
        # --read-only (or any run that may not write): the backup itself is refused.
        ctx = common.Context(PLUGIN, "/x", "project-promote", skill, "apply", {},
                             read_only=True)
        with self.assertRaises(common.WriteRefused):
            ctx.backup([DECL_PATH, CI_PATH])


class TestModule(unittest.TestCase):
    def test_constants(self):
        self.assertEqual((skill.FAMILY, skill.PROVIDER, skill.ACTION),
                         ("orchestrator", "aleogr", "project-promote"))
        self.assertEqual(skill.DEFAULT_MODE, "apply")
        self.assertTrue(skill.WRITES)
        self.assertFalse(getattr(skill, "CONTINUES", False))

    def test_the_skill_md(self):
        path = os.path.join(os.path.dirname(os.path.dirname(skill.__file__)), "..", "skills",
                            "project-promote", "SKILL.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/bin/aleogr" project-promote\n', text)
        self.assertIn('"action": "project-promote"', text)


if __name__ == "__main__":
    unittest.main()
