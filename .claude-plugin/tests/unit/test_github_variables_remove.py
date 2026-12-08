"""Unit tests of github_variables-remove: its arguments, its golden commands (the one
read, the one delete per secret, and that they are this skill's only), the states of the
four secrets in a plan and after an apply, a delete GitHub refuses, a 404, a list that
cannot be read again, and that nothing of GitHub's answer is printed. The scenarios
variables-remove-* cover the rest, in the direct mode.

The skill's run() is given a context whose reads and writes are the real ctx.read and
ctx.write (so each command passes the real allowlists); only execute() is replaced: it
answers each command from a list and records the writes. No provider command runs.
"""

import json
import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402

PLUGIN = "aleogr-repo-github"
SKILL = "github_variables-remove"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, SKILL)

ARGS = {"owner": "example-org", "name": "example-repo", "mode": "apply"}
FOUR = ["GCP_PROJECT_ID", "GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT", "GCP_IMAGE_PATH"]
HOM = ["GCP_HOM_PROJECT_ID", "GCP_HOM_WIF_PROVIDER", "GCP_HOM_CI_ACCOUNT",
       "GCP_HOM_IMAGE_PATH"]
LIST = "gh secret list --repo example-org/example-repo --json name"


def delete(name):
    # The write, word for word, as the plan of stage 6.1c-2 gives it.
    return "gh api -i -X DELETE repos/example-org/example-repo/actions/secrets/%s" % name


def ok(obj=""):
    return common.Completed(0, obj if isinstance(obj, str) else json.dumps(obj), "")


def err(text, code=1):
    return common.Completed(code, "", text)


def names(*n):
    return ok([{"name": x} for x in n])


NO_CONTENT = ok("HTTP/2.0 204 No Content\n\n")
FORBIDDEN = err("gh: Resource not accessible by integration (HTTP 403)")
NOT_FOUND = common.Completed(1, "HTTP/2.0 404 Not Found\n\n{}", "gh: HTTP 404")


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
        if common.read_refusal(argv) is not None:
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


def text_of(r):
    return "\n".join(r.lines) + "\n" + common.render_block(r.block)


class TestArguments(unittest.TestCase):
    def test_each_rule_is_refused_before_any_command(self):
        cases = [({"owner": None}, "owner is missing."),
                 ({"name": None}, "name is missing."),
                 ({"owner": "a_b"}, "owner is not valid"),
                 ({"name": ".."}, "name is not valid"),
                 ({"mode": "now"}, "mode is not valid: it must be plan or apply."),
                 ({"variables": "GCP_PROJECT_ID"},
                  "variables is not an argument of github_variables-remove."),
                 ({"names": "OTHER_TOKEN"},
                  "names is not an argument of github_variables-remove."),
                 ({"kind": "variables"},
                  "kind is not an argument of github_variables-remove."),
                 ({"environment": "prd"}, "environment is not valid: it must be dev or hom."),
                 ({"environment": ""}, "environment is not valid: it must be dev or hom."),
                 ({"environment": "HOM"}, "environment is not valid: it must be dev or hom."),
                 ({"environment": "dev,hom"},
                  "environment is not valid: it must be dev or hom.")]
        for over, sentence in cases:
            with self.subTest(over=over):
                r, ctx = run({}, **over)
                self.assertEqual(r.status, "failed")
                self.assertTrue(r.lines[0].startswith(sentence), r.lines)
                self.assertEqual(ctx.ran, [])
                self.assertEqual(out(r), {"secrets": None, "removed": []})

    def test_the_names_are_the_four_of_the_shared_module(self):
        self.assertEqual(list(skill.NAMES), FOUR)
        self.assertIs(skill.NAMES, common.CI_SECRET_NAMES)


class TestTheEnvironment(unittest.TestCase):
    """Stage 6.3c: environment=hom reads and removes hom's four and never names dev's;
    with no environment every call, output and sentence is dev's, as before."""

    def test_hom_removes_its_four_and_never_names_dev_s(self):
        answers = {LIST: [names("OTHER_TOKEN", *(FOUR + HOM)), names("OTHER_TOKEN", *FOUR)]}
        answers.update((delete(n), [NO_CONTENT]) for n in HOM)
        r, ctx = run(answers, environment="hom")
        self.assertEqual(ctx.ran, [LIST] + [delete(n) for n in HOM] + [LIST])
        self.assertEqual(ctx.writes, [delete(n) for n in HOM])
        self.assertEqual(r.status, "removed")
        self.assertEqual(out(r), {"secrets": dict((n, "removed") for n in HOM),
                                  "removed": HOM})
        text = text_of(r)
        for name in FOUR:
            self.assertNotIn(name, text)
            self.assertNotIn(delete(name), ctx.ran)
        self.assertNotIn("OTHER_TOKEN", text)

    def test_hom_never_names_dev_s_in_any_state(self):
        cases = [
            ({LIST: [names(*FOUR)]}, "plan"),
            ({LIST: [names(*FOUR)]}, "apply"),
            ({LIST: [names(*(FOUR + HOM[:2]))]}, "plan"),
            ({LIST: [names(*(FOUR + HOM)), names(*(FOUR + HOM))],
              delete(HOM[0]): [FORBIDDEN]}, "apply"),
            ({LIST: [names(*(FOUR + HOM[:1])), FORBIDDEN],
              delete(HOM[0]): [NO_CONTENT]}, "apply")]
        for answers, mode in cases:
            with self.subTest(answers=sorted(answers), mode=mode):
                r, ctx = run(answers, environment="hom", mode=mode)
                text = text_of(r)
                for name in FOUR:
                    self.assertNotIn(name, text)
                    self.assertNotIn(delete(name), ctx.ran)
                self.assertEqual(sorted(out(r)["secrets"]), sorted(HOM))

    def test_no_environment_is_dev_as_before(self):
        answers = {LIST: [names("OTHER_TOKEN", *(FOUR + HOM)), names("OTHER_TOKEN", *HOM)]}
        answers.update((delete(n), [NO_CONTENT]) for n in FOUR)
        r, ctx = run(answers)
        r2, ctx2 = run(answers, environment="dev")
        self.assertEqual(ctx.ran, [LIST] + [delete(n) for n in FOUR] + [LIST])
        self.assertEqual(ctx2.ran, ctx.ran)
        self.assertEqual(text_of(r2), text_of(r))
        self.assertEqual(r.block, r2.block)
        self.assertEqual(r.lines, ["These secrets were removed: GCP_PROJECT_ID, "
                                   "GCP_WIF_PROVIDER, GCP_CI_ACCOUNT, GCP_IMAGE_PATH."])
        for name in HOM:
            self.assertNotIn(name, text_of(r))
        self.assertEqual(list(skill.names_of({})), FOUR)
        self.assertEqual(list(skill.names_of({"environment": "hom"})), HOM)


class TestGoldenCommands(unittest.TestCase):
    def test_the_read_and_the_delete(self):
        full = "example-org/example-repo"
        self.assertEqual(" ".join(skill.list_command(full)), LIST)
        self.assertIsNone(common.read_refusal(skill.list_command(full)))
        for name in FOUR + HOM:
            cmd = skill.delete_command(full, name)
            self.assertEqual(" ".join(cmd), delete(name))
            self.assertIsNone(common.write_refusal(SKILL, cmd, root=ROOT))
            self.assertIsNotNone(common.read_refusal(cmd))
        self.assertIsNotNone(common.write_refusal(
            SKILL, skill.delete_command(full, "OTHER_TOKEN"), root=ROOT))

    def test_the_whole_run_in_order(self):
        answers = {LIST: [names("OTHER_TOKEN", *FOUR), names("OTHER_TOKEN")]}
        answers.update((delete(n), [NO_CONTENT]) for n in FOUR)
        r, ctx = run(answers)
        self.assertEqual(ctx.ran, [LIST] + [delete(n) for n in FOUR] + [LIST])
        self.assertEqual(ctx.writes, [delete(n) for n in FOUR])
        self.assertEqual(r.status, "removed")
        self.assertEqual(out(r), {"secrets": dict((n, "removed") for n in FOUR),
                                  "removed": FOUR})
        self.assertEqual(r.block["pending"], [])
        self.assertNotIn("OTHER_TOKEN", text_of(r))
        self.assertNotIn("204", text_of(r))


class TestPlan(unittest.TestCase):
    def test_a_plan_reads_once_and_writes_nothing(self):
        for mode in ("plan", None):
            r, ctx = run({LIST: [names("GCP_CI_ACCOUNT", "OTHER_TOKEN")]}, mode=mode)
            self.assertEqual(ctx.ran, [LIST])
            self.assertEqual(r.status, "would-remove")
            self.assertEqual(r.block["mode"], "plan")
            self.assertEqual(out(r)["secrets"], {
                "GCP_PROJECT_ID": "absent", "GCP_WIF_PROVIDER": "absent",
                "GCP_CI_ACCOUNT": "removable", "GCP_IMAGE_PATH": "absent"})
            self.assertEqual(out(r)["removed"], [])
            self.assertEqual(r.lines, [
                "apply would remove these secrets: GCP_CI_ACCOUNT.",
                "These secrets do not exist: GCP_PROJECT_ID, GCP_WIF_PROVIDER, "
                "GCP_IMAGE_PATH."])

    def test_none_of_the_four_is_unchanged_in_both_modes(self):
        for mode in ("plan", "apply"):
            r, ctx = run({LIST: [names("OTHER_TOKEN")]}, mode=mode)
            self.assertEqual(ctx.ran, [LIST])
            self.assertEqual(r.status, "unchanged")
            self.assertEqual(out(r), {"secrets": dict((n, "absent") for n in FOUR),
                                      "removed": []})

    def test_a_name_in_another_case_is_another_secret(self):
        r, ctx = run({LIST: [names("gcp_project_id", "GCP_PROJECT_IDS")]})
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(ctx.writes, [])


class TestTheRead(unittest.TestCase):
    def test_its_failures_as_github_variables_set_s(self):
        cases = [(err("gh: command not found", 127), "gh is not installed"),
                 (err("To get started with GitHub CLI, please run: gh auth login"),
                  "gh is not logged in"),
                 (err("gh: Not Found (HTTP 404)"),
                  "The repository example-org/example-repo was not found"),
                 (FORBIDDEN, "The repository's Actions secrets could not be read; nothing "
                             "was removed."),
                 (ok("not json"), "The repository's Actions secrets could not be read"),
                 (ok({"name": "x"}), "The repository's Actions secrets could not be read"),
                 (ok([{"title": "x"}]), "The repository's Actions secrets could not be read"),
                 (ok(""), "The repository's Actions secrets could not be read")]
        for answer, sentence in cases:
            with self.subTest(sentence=sentence):
                r, ctx = run({LIST: [answer]})
                self.assertEqual(r.status, "failed")
                self.assertTrue(r.lines[0].startswith(sentence), r.lines)
                self.assertEqual(ctx.writes, [])
                self.assertEqual(out(r)["secrets"], None)
                self.assertNotIn("Resource not accessible", text_of(r))


class TestApply(unittest.TestCase):
    def test_only_what_was_read_is_asked_for(self):
        answers = {LIST: [names("GCP_IMAGE_PATH", "GCP_PROJECT_ID"), names()],
                   delete("GCP_PROJECT_ID"): [NO_CONTENT],
                   delete("GCP_IMAGE_PATH"): [NO_CONTENT]}
        r, ctx = run(answers)
        self.assertEqual(ctx.writes, [delete("GCP_PROJECT_ID"), delete("GCP_IMAGE_PATH")])
        self.assertEqual(r.status, "removed")
        self.assertEqual(out(r)["secrets"], {
            "GCP_PROJECT_ID": "removed", "GCP_WIF_PROVIDER": "absent",
            "GCP_CI_ACCOUNT": "absent", "GCP_IMAGE_PATH": "removed"})

    def test_a_refusal_stops_the_run_and_names_the_secret_only(self):
        answers = {LIST: [names(*FOUR), names(*FOUR)], delete("GCP_PROJECT_ID"): [FORBIDDEN]}
        r, ctx = run(answers)
        self.assertEqual(ctx.writes, [delete("GCP_PROJECT_ID")])
        self.assertEqual(r.status, "failed")
        self.assertEqual(out(r), {"secrets": {
            "GCP_PROJECT_ID": "failed", "GCP_WIF_PROVIDER": "removable",
            "GCP_CI_ACCOUNT": "removable", "GCP_IMAGE_PATH": "removable"}, "removed": []})
        self.assertTrue(r.lines[0].startswith(
            "GitHub refused to remove the secret GCP_PROJECT_ID; nothing was removed."))
        self.assertNotIn("Resource not accessible", text_of(r))
        self.assertNotIn("403", text_of(r))
        self.assertEqual(len(r.block["pending"]), 1)

    def test_a_refusal_after_a_removal(self):
        answers = {LIST: [names(*FOUR), names(*FOUR[1:])],
                   delete("GCP_PROJECT_ID"): [NO_CONTENT],
                   delete("GCP_WIF_PROVIDER"): [FORBIDDEN]}
        r, ctx = run(answers)
        self.assertEqual(ctx.writes, [delete("GCP_PROJECT_ID"), delete("GCP_WIF_PROVIDER")])
        self.assertEqual(r.status, "failed")
        self.assertEqual(out(r)["removed"], ["GCP_PROJECT_ID"])
        self.assertEqual(out(r)["secrets"]["GCP_WIF_PROVIDER"], "failed")
        self.assertEqual(out(r)["secrets"]["GCP_IMAGE_PATH"], "removable")
        self.assertIn("the secrets before it were removed and the rest were not", r.lines[1])

    def test_a_404_is_not_a_refusal_and_the_list_decides(self):
        # The secret went away between the read and its delete: the run goes on.
        answers = {LIST: [names(*FOUR), names()], delete("GCP_PROJECT_ID"): [NOT_FOUND]}
        answers.update((delete(n), [NO_CONTENT]) for n in FOUR[1:])
        r, ctx = run(answers)
        self.assertEqual(len(ctx.writes), 4)
        self.assertEqual(r.status, "removed")
        self.assertEqual(out(r)["secrets"]["GCP_PROJECT_ID"], "absent")
        self.assertEqual(out(r)["removed"], FOUR[1:])
        self.assertIn("These secrets are gone, though not by a delete of this run that ended "
                      "well: GCP_PROJECT_ID.", r.lines)

    def test_every_secret_gone_by_404_is_unchanged(self):
        answers = {LIST: [names("GCP_CI_ACCOUNT"), names()],
                   delete("GCP_CI_ACCOUNT"): [NOT_FOUND]}
        r, _ctx = run(answers)
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(out(r)["removed"], [])

    def test_a_secret_still_listed_after_its_delete_is_failed(self):
        answers = {LIST: [names("GCP_CI_ACCOUNT"), names("GCP_CI_ACCOUNT")],
                   delete("GCP_CI_ACCOUNT"): [NO_CONTENT]}
        r, _ctx = run(answers)
        self.assertEqual(r.status, "failed")
        self.assertEqual(out(r)["secrets"]["GCP_CI_ACCOUNT"], "failed")
        self.assertEqual(out(r)["removed"], [])
        self.assertTrue(r.lines[0].startswith(
            "The delete of the secret GCP_CI_ACCOUNT ended well, but the secret is still"))

    def test_a_list_that_cannot_be_read_again_says_nothing_removed(self):
        answers = {LIST: [names(*FOUR[:2]), FORBIDDEN]}
        answers.update((delete(n), [NO_CONTENT]) for n in FOUR[:2])
        r, _ctx = run(answers)
        self.assertEqual(r.status, "failed")
        self.assertEqual(out(r), {"secrets": {
            "GCP_PROJECT_ID": "failed", "GCP_WIF_PROVIDER": "failed",
            "GCP_CI_ACCOUNT": "absent", "GCP_IMAGE_PATH": "absent"}, "removed": []})
        self.assertIn("could not be read again", r.lines[0])

    def test_an_exit_0_next_to_gh_s_error_line_is_that_error(self):
        lying = common.Completed(0, "", "gh: Forbidden (HTTP 403)")
        answers = {LIST: [names("GCP_CI_ACCOUNT"), names("GCP_CI_ACCOUNT")],
                   delete("GCP_CI_ACCOUNT"): [lying]}
        r, _ctx = run(answers)
        self.assertEqual(r.status, "failed")
        self.assertEqual(out(r)["secrets"]["GCP_CI_ACCOUNT"], "failed")
        self.assertTrue(r.lines[0].startswith("GitHub refused to remove the secret"))

    def test_read_only_never_writes(self):
        args = dict(ARGS)
        ctx = FakeContext(args, {LIST: [names(*FOUR)]}, read_only=True)
        with self.assertRaises(common.WriteRefused):
            skill.run(dict(args), ctx)
        self.assertEqual(ctx.writes, [])


class TestTheSkillFile(unittest.TestCase):
    def test_it_is_a_shell_over_the_command(self):
        with open(os.path.join(ROOT, "skills", SKILL, "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" github_variables-remove '
                      '<arguments>', text)
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/bin/aleogr-repo-github" --read-only '
                      'github_variables-remove <arguments>', text)
        self.assertIn('"action": "variables-remove"', text)
        self.assertNotIn("variables-set", text)
        for name in FOUR + HOM:
            self.assertIn(name, text)
        self.assertIn("`environment=<dev\\|hom>`", text)
        self.assertEqual((skill.FAMILY, skill.PROVIDER, skill.ACTION),
                         ("repo", "github", "variables-remove"))


if __name__ == "__main__":
    unittest.main()
