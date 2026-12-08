"""Unit tests of github_promotion-describe's rules: the exact commands, the outputs and
each `why`.

The skill's run() is given a context whose read() answers from a dict, so no provider
command runs. The scenarios gh-promotion-describe-* cover the rest, in the direct mode.
"""

import json
import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402

PLUGIN = "aleogr-repo-github"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "github_promotion-describe")

HEAD = "a" * 40
COMMIT = "b" * 40
ARGS = {"owner": "example-org", "name": "example-repo", "branch": "main"}
REV_PARSE = "git rev-parse HEAD"
RUNS = ("gh api repos/example-org/example-repo/actions/workflows/ci.yml/runs"
        "?branch=main&event=push&per_page=1")
SHOW = "git show %s:.aleogr/project.json" % COMMIT
DIFF = "git diff --name-only --no-renames %s HEAD" % COMMIT
URL = "https://github.com/example-org/example-repo/actions/runs/7"


def ok(obj):
    return common.Completed(0, obj if isinstance(obj, str) else json.dumps(obj), "")


def fail(text, code=1):
    return common.Completed(code, "", text)


def runs(*items):
    return ok({"total_count": len(items), "workflow_runs": list(items)})


def a_run(sha=HEAD, status="completed", conclusion="success"):
    return {"id": 7, "head_sha": sha, "status": status, "conclusion": conclusion,
            "html_url": URL, "head_branch": "main", "event": "push"}


def declaration(components):
    return ok({"version": 1, "name": "demo", "components": components})


def component(name, path):
    return {"name": name, "stack": "go", "path": path, "version": "1.27"}


class FakeContext(common.Context):
    def __init__(self, answers, args):
        common.Context.__init__(self, PLUGIN, ROOT, "github_promotion-describe", skill,
                                "plan", args)
        self.answers = answers
        self.calls = []

    def read(self, argv, timeout=None):
        assert common.read_refusal(argv, PLUGIN) is None, argv
        line = " ".join(argv)
        self.calls.append(line)
        return self.answers.get(line, common.Completed(0, "", ""))


def run(answers, **extra):
    args = dict(ARGS, **extra)
    ctx = FakeContext(dict({REV_PARSE: ok(HEAD + "\n")}, **answers), args)
    return skill.run(dict(args), ctx), ctx


class TestModule(unittest.TestCase):
    def test_read_only(self):
        self.assertEqual(skill.DEFAULT_MODE, "plan")
        self.assertFalse(skill.WRITES)
        self.assertEqual((skill.FAMILY, skill.PROVIDER, skill.ACTION),
                         ("repo", "github", "promotion-describe"))

    def test_the_reads_are_reads_of_the_allowlist(self):
        # No read shape is added: each command is already a read of READS.
        for line in (REV_PARSE, RUNS, SHOW, DIFF):
            with self.subTest(line=line):
                self.assertIsNone(common.read_refusal(line.split(" "), PLUGIN))
                self.assertIsNone(common.read_refusal(line.split(" ")))


class TestArguments(unittest.TestCase):
    def test_missing_and_invalid_run_nothing(self):
        base = dict(ARGS)
        cases = [
            ({"name": "x", "branch": "main"}, "owner is missing."),
            ({"owner": "o", "branch": "main"}, "name is missing."),
            ({"owner": "o", "name": "x"}, "branch is missing."),
            ({"owner": "-o", "name": "x", "branch": "main"}, "owner is not valid"),
            ({"owner": "o", "name": "a b", "branch": "main"}, "name is not valid"),
            (dict(base, branch="main&event=pull_request"), skill.BRANCH_RULE),
            (dict(base, branch="a?b"), skill.BRANCH_RULE),
            (dict(base, branch="b" * 101), skill.BRANCH_RULE),
            (dict(base, run="no"), skill.RUN_RULE),
            (dict(base, run=""), skill.RUN_RULE),
            (dict(base, commit="B" * 40), skill.COMMIT_RULE),
            (dict(base, commit="b" * 39), skill.COMMIT_RULE),
            (dict(base, commit="HEAD"), skill.COMMIT_RULE),
            (dict(base, commit=""), skill.COMMIT_RULE),
        ]
        for args, sentence in cases:
            with self.subTest(args=args):
                ctx = FakeContext({}, args)
                r = skill.run(dict(args), ctx)
                self.assertEqual(r.status, "failed")
                self.assertTrue(r.lines[0].startswith(sentence), r.lines)
                self.assertEqual(ctx.calls, [])
                self.assertEqual(r.block["outputs"], {"head": None})


class TestHead(unittest.TestCase):
    def test_head_alone(self):
        r, ctx = run({})
        self.assertEqual(ctx.calls, [REV_PARSE])
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(r.block["outputs"], {"head": HEAD})
        self.assertEqual(r.block["mode"], "plan")
        self.assertEqual(r.lines, ["The head of this folder is %s." % HEAD])

    def test_head_not_read(self):
        for c, word in ((fail("fatal: not a git repository", 128), "not a git checkout"),
                        (fail("git: command not found", 127), "git is not installed"),
                        (ok("not a sha\n"), "full commit id")):
            with self.subTest(word=word):
                r, ctx = run({REV_PARSE: c}, run="yes", commit=COMMIT)
                self.assertEqual(r.status, "failed")
                self.assertIn(word, r.lines[0])
                self.assertEqual(ctx.calls, [REV_PARSE])
                self.assertIsNone(r.block["outputs"]["head"])


class TestRun(unittest.TestCase):
    def test_the_exact_commands(self):
        _, ctx = run({RUNS: runs(a_run())}, run="yes")
        self.assertEqual(ctx.calls, [REV_PARSE, RUNS])

    def test_the_latest_run(self):
        for status, conclusion in (("completed", "success"), ("in_progress", None),
                                   ("completed", "failure")):
            with self.subTest(status=status, conclusion=conclusion):
                r, _ = run({RUNS: runs(a_run("c" * 40, status, conclusion))}, run="yes")
                self.assertEqual(r.status, "unchanged")
                self.assertEqual(r.block["outputs"], {"head": HEAD, "run": {
                    "headSha": "c" * 40, "status": status, "conclusion": conclusion,
                    "url": URL, "branch": "main", "event": "push"}})

    def test_only_the_first_run_is_read(self):
        r, _ = run({RUNS: runs(a_run(), a_run("c" * 40))}, run="yes")
        self.assertEqual(r.block["outputs"]["run"]["headSha"], HEAD)

    def test_no_run(self):
        r, _ = run({RUNS: ok({"total_count": 0, "workflow_runs": []})}, run="yes")
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(r.block["outputs"], {"head": HEAD, "run": None})
        self.assertIn("The workflow ci.yml has no run on a push to main.", r.lines)

    def test_fields_not_text_are_null(self):
        r, _ = run({RUNS: runs({"head_sha": 1, "status": None})}, run="yes")
        self.assertEqual(r.block["outputs"]["run"], {
            "headSha": None, "status": None, "conclusion": None, "url": None,
            "branch": None, "event": None})

    def test_a_failed_read(self):
        cases = [(fail("gh: command not found", 127), "gh is not installed"),
                 (fail("HTTP 401: Bad credentials"), "gh auth login"),
                 (fail("gh: Not Found (HTTP 404)"), "was not found"),
                 (fail("gh: Server Error (HTTP 502)"), "an error of its own"),
                 (ok("[]"), "did not give the list of runs"),
                 (ok({"workflow_runs": ["x"]}), "did not give the list of runs"),
                 (ok("not json"), "did not give the list of runs")]
        for c, words in cases:
            with self.subTest(words=words):
                r, ctx = run({RUNS: c}, run="yes", commit=COMMIT)
                self.assertEqual(r.status, "failed")
                self.assertIn(words, r.lines[0])
                self.assertEqual(ctx.calls, [REV_PARSE, RUNS])
                self.assertEqual(r.block["outputs"]["head"], HEAD)
                self.assertIsNone(r.block["outputs"]["run"])

    def test_exit_0_with_an_error_line_is_that_error(self):
        r, _ = run({RUNS: ok("gh: Not Found (HTTP 404)\n")}, run="yes")
        self.assertEqual(r.status, "failed")
        self.assertIn("could not be trusted", r.lines[-1])


class TestCommit(unittest.TestCase):
    def test_the_exact_commands(self):
        _, ctx = run({SHOW: declaration([]), DIFF: ok("")}, commit=COMMIT)
        self.assertEqual(ctx.calls, [REV_PARSE, SHOW, DIFF])
        _, ctx = run({RUNS: runs(a_run()), SHOW: declaration([]), DIFF: ok("")},
                     run="yes", commit=COMMIT)
        self.assertEqual(ctx.calls, [REV_PARSE, RUNS, SHOW, DIFF])

    def test_components_and_changed(self):
        r, _ = run({SHOW: declaration([component("web", "web"),
                                       component("api", "services/api")]),
                    DIFF: ok(".aleogr/project.json\n.github/workflows/ci.yml\n")},
                   commit=COMMIT)
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(r.block["outputs"], {"head": HEAD, "commit": {
            "sha": COMMIT,
            "components": [{"name": "web", "path": "web"},
                           {"name": "api", "path": "services/api"}],
            "why": None,
            "changed": [".aleogr/project.json", ".github/workflows/ci.yml"]}})

    def test_no_components_and_nothing_changed(self):
        r, _ = run({SHOW: ok({"version": 1, "name": "demo"}), DIFF: ok("")},
                   commit=COMMIT)
        self.assertEqual(r.block["outputs"]["commit"],
                         {"sha": COMMIT, "components": [], "why": None, "changed": []})

    def why(self, show, diff=None):
        r, _ = run({SHOW: show, DIFF: diff if diff is not None else ok("web/main.go\n")},
                   commit=COMMIT)
        self.assertEqual(r.status, "unchanged")
        out = r.block["outputs"]["commit"]
        self.assertIsNone(out["components"])
        return out

    def test_commit_missing(self):
        out = self.why(fail("fatal: path '.aleogr/project.json' does not exist in '%s'"
                            % COMMIT, 128),
                       fail("fatal: bad object %s" % COMMIT, 128))
        self.assertEqual(out["why"], "the commit bbbbbbb is not in this folder")
        self.assertIsNone(out["changed"])

    def test_no_declaration(self):
        for text in ("fatal: path '.aleogr/project.json' does not exist in '%s'" % COMMIT,
                     "fatal: path '.aleogr/project.json' exists on disk, but not in '%s'"
                     % COMMIT):
            with self.subTest(text=text):
                out = self.why(fail(text, 128))
                self.assertEqual(out["why"], "the commit bbbbbbb has no .aleogr/project.json")
                self.assertEqual(out["changed"], ["web/main.go"])

    def test_declaration_not_read_otherwise(self):
        out = self.why(fail("fatal: something else", 128))
        self.assertEqual(out["why"], "the .aleogr/project.json of the commit bbbbbbb could "
                                     "not be read: git failed")

    def test_not_json(self):
        for text in ("{", "", "not json"):
            with self.subTest(text=text):
                out = self.why(ok(text))
                self.assertEqual(out["why"], "the .aleogr/project.json of the commit "
                                             "bbbbbbb is not valid JSON")

    def test_no_list_of_components(self):
        for data in ([], "null", {"components": {}}, {"components": None}):
            with self.subTest(data=data):
                out = self.why(ok(data))
                self.assertEqual(out["why"], "the .aleogr/project.json of the commit "
                                             "bbbbbbb has no list of components")

    def test_a_component_that_breaks_the_rules(self):
        bad = [["web"], [{"name": "web"}], [component("Web", "web")],
               [component("ci", "ci")], [component("deploy-x", "x")],
               [component("w" * 21, "w")], [component("web", "")],
               [component("web", "/web")], [component("web", "web/")],
               [component("web", "a//b")], [component("web", "../web")],
               [component("web", "a/./b")], [component("web", "-web")],
               [component("web", ".web")], [component("web", "web.")],
               [component("web", "Web")], [component("web", 3)],
               [component("web", "web"), component("web", "api")]]
        for components in bad:
            with self.subTest(components=components):
                out = self.why(declaration(components))
                self.assertEqual(out["why"], "the .aleogr/project.json of the commit "
                                             "bbbbbbb has a component whose name or path "
                                             "breaks the rules")

    def test_the_diff_fails_otherwise(self):
        r, _ = run({SHOW: declaration([]), DIFF: fail("fatal: something else", 128)},
                   commit=COMMIT)
        self.assertEqual(r.status, "failed")
        self.assertEqual(r.lines[0], "The files changed since the commit bbbbbbb could not "
                                     "be read: git failed.")

    def test_lines(self):
        r, _ = run({SHOW: declaration([component("web", "web")]), DIFF: ok("a\nb\n")},
                   commit=COMMIT)
        self.assertEqual(r.lines, ["The head of this folder is %s." % HEAD,
                                   "The commit bbbbbbb declares the components: web.",
                                   "Files changed since the commit bbbbbbb: 2."])


class TestATrailingNewlineIsRefused(unittest.TestCase):
    """One exact shape: a value that ends in a newline is not that shape."""

    def test_the_patterns_refuse_it(self):
        self.assertIsNone(skill._SHA.match("a" * 40 + "\n"))
        self.assertTrue(skill._SHA.match("a" * 40))
        self.assertIsNone(skill._BRANCH.match("main\n"))
        self.assertIsNone(skill._PATH_PART.match("api\n"))


if __name__ == "__main__":
    unittest.main()
