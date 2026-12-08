"""Unit tests of the shared module aleogr_common and of the plugins' commands.

Run: python3 -m unittest discover -s .claude-plugin/tests/unit
No provider is reached: the runner's tests use stand-in commands in a temporary folder.
"""

import ast
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGINS = os.path.normpath(os.path.join(HERE, "..", "..", "plugins"))
NAMES = sorted(n for n in os.listdir(PLUGINS)
               if os.path.isfile(os.path.join(PLUGINS, n, ".claude-plugin", "plugin.json")))
sys.path.insert(0, os.path.join(PLUGINS, "aleogr", "scripts"))

import aleogr_common as common  # noqa: E402

sys.path.insert(0, HERE)
from helpers import suite_line  # noqa: E402


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


class TestCopies(unittest.TestCase):
    def test_seven_plugins(self):
        self.assertEqual(NAMES, ["aleogr", "aleogr-cloud-gcp", "aleogr-db-gcp-cloud-sql",
                                 "aleogr-dns-cloudflare",
                                 "aleogr-registry-gcp-artifact-registry",
                                 "aleogr-repo-github", "aleogr-stack-go"])

    def test_common_module_is_byte_identical(self):
        ref = read_bytes(os.path.join(PLUGINS, "aleogr", "scripts", "aleogr_common.py"))
        for n in NAMES:
            with self.subTest(plugin=n):
                got = read_bytes(os.path.join(PLUGINS, n, "scripts", "aleogr_common.py"))
                self.assertEqual(got, ref, "scripts/aleogr_common.py of %s differs from "
                                           "the copy in aleogr" % n)

    def test_command_is_byte_identical_and_executable(self):
        ref = read_bytes(os.path.join(PLUGINS, "aleogr", "bin", "aleogr"))
        for n in NAMES:
            with self.subTest(plugin=n):
                path = os.path.join(PLUGINS, n, "bin", n)
                self.assertEqual(read_bytes(path), ref)
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o755)
                self.assertTrue(ref.startswith(b"#!/usr/bin/env python3\n"))

    def test_python_39_grammar_and_no_bytecode_switch(self):
        for n in NAMES:
            root = os.path.join(PLUGINS, n)
            files = [os.path.join(root, "bin", n)]
            for d, _, fs in os.walk(os.path.join(root, "scripts")):
                files += [os.path.join(d, f) for f in fs if f.endswith(".py")]
            for path in files:
                with self.subTest(path=os.path.relpath(path, PLUGINS)):
                    src = read_bytes(path).decode("utf-8")
                    ast.parse(src, filename=path, feature_version=(3, 9))
            entry = read_bytes(os.path.join(root, "bin", n)).decode("utf-8")
            self.assertIn("sys.dont_write_bytecode = True", entry)


WRITES = [
    "gh api -iXPOST repos/o/n",
    "gh api -iX DELETE repos/o/n",
    "gh api -if title=x repos/o/n",
    "gh auth status -at",
    "gh auth status -t",
    "git ls-remote origin",
    "git ls-remote --upload-pack=x .",
    "gcloud projects create aleogr-dev-demo-ab12",
    "gcloud sql instances patch aleogr-shared --activation-policy=ALWAYS",
    "gcloud sql instances create aleogr-shared",
    "gcloud run services update web --region=us-central1",
    "gcloud run deploy web",
    "gcloud projects add-iam-policy-binding demo --member=user:x --role=roles/viewer",
    "gcloud services enable run.googleapis.com",
    "gcloud iam service-accounts create demo-ci",
    "gcloud iam workload-identity-pools create github --location=global",
    "gcloud iam workload-identity-pools providers update-oidc github",
    "gcloud config set project demo",
    "gcloud auth login",
    "gcloud billing projects link demo --billing-account=000000-000000-000000",
    "gh api -X POST repos/o/r/rulesets",
    "gh api -XPOST repos/o/r/rulesets",
    "gh api --method PUT repos/o/r/topics",
    "gh api --method=PATCH repos/o/r",
    "gh api -X DELETE repos/o/r/rulesets/1",
    "gh api repos/o/r -f name=x",
    "gh api repos/o/r -F private=true",
    "gh api repos/o/r --field name=x",
    "gh api repos/o/r --raw-field name=x",
    "gh api repos/o/r --input body.json",
    "gh api repos/o/r --input=body.json",
    "gh api -fname=x repos/o/r",
    "gh api graphql -f query=x",
    "gh auth status --show-token",
    "gh secret set GCP_PROJECT_ID --repo o/r --body x",
    "gh secret delete X --repo o/r",
    "gh variable set X --repo o/r --body y",
    "gh pr create --repo o/r --base main --head b --title t --body b",
    "gh pr merge 1 --repo o/r",
    "gh pr close 1",
    "gh repo create o/r --private",
    "gh repo edit o/r --add-topic x",
    "gh repo clone o/r",
    "gh auth login",
    "git push -u origin main",
    "git commit -m x -- a",
    "git checkout main",
    "git switch main",
    "git add -- a",
    "git pull --ff-only origin main",
    "git fetch",
    "git init -b main",
    "git remote add origin https://github.com/o/r.git",
    "git remote set-url origin x",
    "git config --local user.name x",
    "git config user.name x",
    "git config --unset --get user.name",
    "git branch new-branch",
    "git branch -D old",
    "git -c core.pager=x log",
    "git -c credential.helper= pull origin main",
    "git diff --output=out.txt",
    "go get example.com/dep@v1.0.0",
    "go -C web get example.com/dep@v1.0.0",
    "go mod tidy",
    "go -C web mod tidy",
    "go env -w GOFLAGS=-mod=mod",
    "go build ./...",
    "rm -rf /",
    "sh -c true",
    "sleep 30 && true",
]

READS = [
    "gcloud --version",
    "gcloud auth list --filter=status:ACTIVE --format=value(account)",
    "gcloud projects list --filter=labels.aleogr-project=demo --format=value(projectId)",
    "gcloud projects describe demo --format=json",
    "gcloud projects get-iam-policy demo --format=json",
    "gcloud billing projects describe demo --format=value(billingEnabled)",
    "gcloud services list --enabled --project=demo --format=value(config.name)",
    "gcloud organizations list --format=value(name)",
    "gcloud iap settings get --organization=1 --format=json",
    "gcloud iap web get-iam-policy --resource-type=cloud-run --service=web",
    "gcloud iam service-accounts describe a --project=demo --format=value(email)",
    "gcloud iam service-accounts get-iam-policy a --project=demo --format=json",
    "gcloud iam workload-identity-pools describe github --project=demo --location=global",
    "gcloud iam workload-identity-pools providers describe github --workload-identity-pool=github",
    "gcloud iam workload-identity-pools providers list --workload-identity-pool=github",
    "gcloud run services describe web --project=demo --region=us-central1 --format=json",
    "gcloud run services get-iam-policy web --project=demo --region=us-central1",
    "gcloud artifacts repositories describe demo --location=us-central1 --format=json",
    "gcloud artifacts repositories list --location=all --project=demo",
    "gcloud artifacts repositories get-iam-policy demo --location=us-central1",
    "gcloud sql instances describe aleogr-shared --project=demo --format=json",
    "gcloud sql operations list --instance=aleogr-shared --filter=status!=DONE",
    "gcloud sql backups list --instance=aleogr-shared --limit=1",
    "gcloud sql databases list --instance=aleogr-shared --format=value(name)",
    "gcloud sql users list --instance=aleogr-shared --format=value(name)",
    "gcloud.cmd --version",
    "gh --version",
    "gh auth status",
    "gh api repos/o/r",
    "gh api repos/o/r/rulesets",
    "gh api user",
    "gh api repos/o/r/commits?per_page=2",
    "gh api repos/o/r/contents/.aleogr/project.json -H Accept:application/vnd.github.raw",
    "gh api -X GET search/repositories -f q=x",
    "gh api --method GET repos/o/r -F per_page=2",
    "gh api --method=get repos/o/r",
    "gh api --paginate repos/o/r/rulesets --jq .[].id",
    "gh repo view o/r --json name",
    "gh pr list --repo o/r --state open --json number,url,headRefName,isCrossRepository",
    "gh pr view 1 --repo o/r",
    "gh secret list --repo o/r --json name",
    "gh variable list --repo o/r --json name,value",
    "git status --porcelain -- a",
    "git rev-parse --is-inside-work-tree",
    "git rev-parse HEAD",
    "git diff --name-only origin/main HEAD",
    "git log -1 --format=%ae HEAD",
    "git ls-files --error-unmatch a",
    "git remote get-url origin",
    "git config --get remote.origin.url",
    "git config --local --get user.name",
    "git branch --show-current",
    "git rev-list --count origin/main..HEAD",
    "git -C web status --short",
    "go version",
    "go env GOVERSION",
    "go -C web version",
    "sleep 30",
]


def argv(cmd):
    return cmd.split(" ")


class StandIns(object):
    """A folder of stand-in gcloud, gh, git, go, curl and sleep that record being run."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp()
        self.marks = os.path.join(self.dir, "ran")
        for tool in ("gcloud", "gcloud.cmd", "gh", "git", "go", "curl", "sleep", "rm", "sh"):
            p = os.path.join(self.dir, tool)
            with open(p, "w") as f:
                f.write('#!/bin/sh\necho "$0 $*" >> "%s"\necho out\necho err >&2\nexit 3\n'
                        % self.marks)
            os.chmod(p, 0o755)
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = self.dir
        common.reset_suite_checks()
        return self

    def ran(self):
        if not os.path.exists(self.marks):
            return []
        with open(self.marks) as f:
            return f.read().splitlines()

    def __exit__(self, *exc):
        os.environ["PATH"] = self.old_path
        for f in os.listdir(self.dir):
            os.remove(os.path.join(self.dir, f))
        os.rmdir(self.dir)


class TestReadOnlyRunner(unittest.TestCase):
    def test_refuses_writes_before_running_them(self):
        with StandIns() as s:
            for cmd in WRITES:
                with self.subTest(cmd=cmd):
                    err = io.StringIO()
                    with self.assertRaises(common.ReadRefused):
                        common.run_read(argv(cmd), stream=err)
                    self.assertEqual(err.getvalue(), "", "a refused command is not shown")
            self.assertEqual(s.ran(), [], "a refused command ran")

    def test_accepts_reads_and_runs_them(self):
        with StandIns() as s:
            for cmd in READS:
                with self.subTest(cmd=cmd):
                    self.assertIsNone(common.read_refusal(argv(cmd)))
                    err = io.StringIO()
                    c = common.run_read(argv(cmd), stream=err)
                    self.assertEqual(c, (3, "out\n", "err\n"))
                    self.assertEqual((c.code, c.out, c.err), (3, "out\n", "err\n"))
                    self.assertFalse(c.ok)
                    self.assertTrue(err.getvalue().startswith("+ " + argv(cmd)[0]))
            self.assertEqual(len(s.ran()), len(READS))

    def test_runner_shows_then_runs_and_reports_a_missing_command(self):
        with StandIns():
            err = io.StringIO()
            c = common.run(["no-such-command-here", "x y"], stream=err)
            self.assertEqual(err.getvalue(), "+ no-such-command-here 'x y'\n")
            self.assertEqual(c.code, 127)
            self.assertEqual(c.out, "")

    def test_context_is_read_only_unless_the_module_writes(self):
        class Reader(object):
            pass

        class Writer(object):
            WRITES = True

        self.assertTrue(common.Context("p", "/x", "s", Reader, "apply", {}).read_only)
        self.assertTrue(common.Context("p", "/x", "s", Writer, "plan", {}).read_only)
        self.assertFalse(common.Context("p", "/x", "s", Writer, "apply", {}).read_only)
        with StandIns() as s:
            ctx = common.Context("p", "/x", "s", Reader, "apply", {})
            with self.assertRaises(common.ReadRefused):
                ctx.run(argv("gcloud projects create x"))
            self.assertEqual(s.ran(), [])


class TestArguments(unittest.TestCase):
    def test_key_value(self):
        self.assertEqual(common.parse_args(["projectId=demo-12", "instance=aleogr-shared"]),
                         {"projectId": "demo-12", "instance": "aleogr-shared"})
        self.assertEqual(common.parse_args(["variables=A=1,B=2", "empty="]),
                         {"variables": "A=1,B=2", "empty": ""})
        self.assertEqual(common.parse_args(["description=Status $(whoami)"]),
                         {"description": "Status $(whoami)"})
        self.assertEqual(list(common.parse_args(["b=1", "a=2"])), ["b", "a"])

    def test_bad_arguments(self):
        for tokens in (["noequals"], ["=x"], ["1a=x"], ["a-b=x"], ["a=1", "a=2"]):
            with self.subTest(tokens=tokens):
                with self.assertRaises(common.UsageError):
                    common.parse_args(tokens)

    def test_format_args(self):
        self.assertEqual(common.format_args({"a": "1", "b": None}), ["a=1", "b="])

    def test_command_line(self):
        inv = common.parse_command_line(["--json", "gcp_environment-describe", "project=x"])
        self.assertEqual((inv.json, inv.has, inv.skill, inv.args),
                         (True, False, "gcp_environment-describe", {"project": "x"}))
        inv = common.parse_command_line(["--has", "go_setup", "plan"])
        self.assertEqual((inv.has, inv.skill, inv.mode), (True, "go_setup", "plan"))
        inv = common.parse_command_line(["--has", "go_setup"])
        self.assertIsNone(inv.mode)
        for bad in ([], ["--json"], ["--has"], ["--has", "a", "b", "c"], ["--verbose", "x"],
                    ["Bad"], ["x", "y"]):
            with self.subTest(argv=bad):
                with self.assertRaises(common.UsageError):
                    common.parse_command_line(bad)

    def test_module_name(self):
        self.assertEqual(common.module_name("gcp-cloud-sql_instance-describe"),
                         "gcp_cloud_sql_instance_describe")


class TestCallPlugin(unittest.TestCase):
    def test_missing_command(self):
        with StandIns():
            got = common.call_plugin("aleogr-not-installed", "x_describe", {"a": "1"})
        self.assertEqual(got["status"], "failed")
        self.assertEqual(got["callError"], "not-found")
        self.assertEqual(got["answer"], [common.NOT_FOUND_SENTENCE.format(
            command="aleogr-not-installed")])
        self.assertIn("aleogr-not-installed", got["answer"][0])

    def test_found_command(self):
        with StandIns() as s:
            p = os.path.join(s.dir, "aleogr-fake")
            with open(p, "w") as f:
                f.write('#!/bin/sh\n' + suite_line() +
                        'echo \'{"aleogr-result": 1, "status": "unchanged", "args": "\'"$*"\'"}\'\n')
            os.chmod(p, 0o755)
            got = common.call_plugin("aleogr-fake", "y_describe", {"a": "1", "b": "x y"})
            self.assertEqual(got["status"], "unchanged")
            self.assertEqual(got["args"], "--json y_describe a=1 b=x y")
            with open(p, "w") as f:
                f.write("#!/bin/sh\nexit 64\n")
            self.assertEqual(common.call_plugin("aleogr-fake", "z")["callError"],
                             "not-converted")
            with open(p, "w") as f:
                f.write("#!/bin/sh\necho not json\n")
            self.assertEqual(common.call_plugin("aleogr-fake", "z")["callError"], "no-result")


class TestSuite(unittest.TestCase):
    """`<command> --suite` and the check call_plugin makes before its first call to a
    command of another plugin."""

    def stand_in(self, s, name, suite):
        """A command that logs every run and answers `--suite` with `suite`."""
        p = os.path.join(s.dir, name)
        with open(p, "w") as f:
            f.write('#!/bin/sh\necho "$*" >> "%s/%s.log"\n'
                    '[ "$1" = --suite ] && { printf "%%s" \'%s\'; exit 0; }\n'
                    'echo \'{"aleogr-result": 1, "status": "unchanged"}\'\n'
                    % (s.dir, name, suite))
        os.chmod(p, 0o755)
        return os.path.join(s.dir, name + ".log")

    def log(self, path):
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return f.read().splitlines()

    def test_the_digest_and_the_option(self):
        with open(common.__file__, "rb") as f:
            import hashlib
            digest = hashlib.sha256(f.read()).hexdigest()[:12]
        self.assertEqual(common.suite_digest(), digest)
        self.assertTrue(common.parse_command_line(["--suite"]).suite)
        for bad in (["--suite", "x"], ["--json", "--suite"]):
            with self.assertRaises(common.UsageError):
                common.parse_command_line(bad)
        for n in NAMES:
            p = subprocess.run([os.path.join(PLUGINS, n, "bin", n), "--suite"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((p.returncode, p.stdout, p.stderr),
                             (0, (digest + "\n").encode(), b""), n)

    def test_the_same_suite_is_asked_once(self):
        with StandIns() as s:
            log = self.stand_in(s, "aleogr-fake", common.suite_digest() + "\n")
            for _ in range(3):
                self.assertEqual(common.call_plugin("aleogr-fake", "x")["status"],
                                 "unchanged")
            self.assertEqual(self.log(log), ["--suite"] + ["--json x"] * 3)

    def test_another_suite_runs_nothing_on_that_command(self):
        # A digest with no letter is its own upper case: then that case is the same suite.
        upper = common.suite_digest().upper()
        if upper == common.suite_digest():
            upper = "ABCDEF012345"
        for answer in ("0123456789ab\n", "", "%s\n%s\n" % (common.suite_digest(),
                                                            common.suite_digest()),
                       upper, common.suite_digest() + "0",
                       "usage: aleogr-fake <skill>\n"):
            with self.subTest(answer=answer), StandIns() as s:
                log = self.stand_in(s, "aleogr-fake", answer)
                sentence = common.VERSION_SENTENCE.format(callee="aleogr-fake",
                                                          caller="aleogr")
                for _ in range(2):
                    got = common.call_plugin("aleogr-fake", "x", {"a": "1"},
                                             caller="aleogr")
                    self.assertEqual((got["status"], got["callError"], got["answer"]),
                                     ("failed", "version", [sentence]))
                self.assertEqual(self.log(log), ["--suite"])  # no skill was invoked
                self.assertIn("/plugin marketplace update aleogr", sentence)
                # ctx.call raises it, with this plugin as the caller.
                ctx = common.Context("aleogr-db-gcp-cloud-sql", "/x", "s", object(),
                                     "plan", {})
                with self.assertRaises(common.PluginVersion) as cm:
                    ctx.call("aleogr-fake", "x")
                self.assertIn("as the plugin aleogr-db-gcp-cloud-sql:", cm.exception.sentence)
                self.assertEqual(self.log(log), ["--suite"])

    def test_a_missing_command_is_not_asked(self):
        with StandIns() as s:
            got = common.call_plugin("aleogr-not-installed", "x")
            self.assertEqual(got["callError"], "not-found")
            self.assertEqual(s.ran(), [])

    def test_check_suites_probes_each_command_once_before_any_call(self):
        with StandIns() as s:
            logs = [self.stand_in(s, n, common.suite_digest() + "\n")
                    for n in ("aleogr-fa", "aleogr-fb")]
            self.assertIsNone(common.check_suites(["aleogr-fa", "aleogr-fb", "aleogr-fa"]))
            self.assertIsNone(common.check_suites(["aleogr-fa", "aleogr-fb"]))
            self.assertEqual([self.log(l) for l in logs], [["--suite"], ["--suite"]])
            # The probe is the one call_plugin makes: it is not asked again.
            common.call_plugin("aleogr-fb", "x")
            self.assertEqual(self.log(logs[1]), ["--suite", "--json x"])

    def test_check_suites_a_mismatch_is_the_version_failure(self):
        with StandIns() as s:
            good = self.stand_in(s, "aleogr-fa", common.suite_digest() + "\n")
            bad = self.stand_in(s, "aleogr-fb", "0123456789ab\n")
            got = common.check_suites(["aleogr-fa", "aleogr-fb"], caller="aleogr")
            self.assertEqual((got["status"], got["callError"], got["answer"]),
                             ("failed", "version", [common.VERSION_SENTENCE.format(
                                 callee="aleogr-fb", caller="aleogr")]))
            self.assertEqual((self.log(good), self.log(bad)), (["--suite"], ["--suite"]))
            # call_plugin keeps the answer: nothing is ever run on that command.
            self.assertEqual(common.call_plugin("aleogr-fb", "x")["callError"], "version")
            self.assertEqual(self.log(bad), ["--suite"])
            ctx = common.Context("aleogr", "/x", "s", object(), "plan", {})
            with self.assertRaises(common.PluginVersion) as cm:
                ctx.check_suites(["aleogr-fa", "aleogr-fb"])
            self.assertEqual(cm.exception.sentence, common.VERSION_SENTENCE.format(
                callee="aleogr-fb", caller="aleogr"))
            self.assertEqual(s.ran(), [])

    def test_check_suites_a_command_not_installed_is_not_a_failure(self):
        with StandIns() as s:
            log = self.stand_in(s, "aleogr-fa", common.suite_digest() + "\n")
            self.assertIsNone(common.check_suites(["aleogr-not-installed", "aleogr-fa"]))
            ctx = common.Context("aleogr", "/x", "s", object(), "plan", {})
            self.assertIsNone(ctx.check_suites(["aleogr-not-installed", "aleogr-fa"]))
            self.assertEqual(self.log(log), ["--suite"])
            # Unless the module names it as required: then its not-found failure.
            got = ctx.check_suites(["aleogr-fa", "aleogr-not-installed"],
                                   required=["aleogr-not-installed"])
            self.assertEqual((got["callError"], got["answer"]), ("not-found", [
                common.NOT_FOUND_SENTENCE.format(command="aleogr-not-installed")]))

    def test_a_module_that_meets_another_suite_ends_failed(self):
        # Any module that calls another plugin: the run ends failed with the sentence
        # alone, exit 0, and the module runs nothing after the call.
        after = []

        def run(args, ctx):
            ctx.call("aleogr-fake", "x")
            after.append(True)
            return ctx.result("unchanged", {})

        module = type("M", (), {"FAMILY": "cloud", "PROVIDER": "gcp", "ACTION": "x",
                                "run": staticmethod(run)})
        with StandIns() as s:
            self.stand_in(s, "aleogr-fake", "ffffffffffff\n")
            out, err = io.StringIO(), io.StringIO()
            inv = common.parse_command_line(["--json", "x"])
            code = common.run_command("aleogr-cloud-gcp", "/x", inv, module, "plan", out,
                                      err, environ={})
        obj = json.loads(out.getvalue())
        self.assertEqual((code, obj["status"], after), (0, "failed", []))
        self.assertEqual(obj["answer"], [common.VERSION_SENTENCE.format(
            callee="aleogr-fake", caller="aleogr-cloud-gcp")])
        self.assertEqual(obj["cost"], common.VERSION_COST)


class TestAnswer(unittest.TestCase):
    def test_block_layout(self):
        block = common.result_block(
            "orchestrator", "aleogr", "project-plan", "would-create",
            {"items": [{"item": "repository", "state": "missing", "action": "create"},
                       {"item": "ci", "state": "as declared", "action": "none"}],
             "topics": ["a", "b"], "settings": {"squash": True}, "empty": [], "none": None},
            resources=[{"type": "repository", "id": "o/r", "name": "r", "labels": {}}])
        text = common.render_block(block)
        self.assertEqual(text, "\n".join([
            '{',
            '  "aleogr-result": 1,',
            '  "family": "orchestrator",',
            '  "provider": "aleogr",',
            '  "action": "project-plan",',
            '  "mode": "plan",',
            '  "status": "would-create",',
            '  "resources": [',
            '    { "type": "repository", "id": "o/r", "name": "r", "labels": {} }',
            '  ],',
            '  "outputs": {',
            '    "items": [',
            '      { "item": "repository", "state": "missing", "action": "create" },',
            '      { "item": "ci", "state": "as declared", "action": "none" }',
            '    ],',
            '    "topics": ["a", "b"],',
            '    "settings": { "squash": true },',
            '    "empty": [],',
            '    "none": null',
            '  },',
            '  "cost": { "fixed": false, "notes": "read-only" },',
            '  "pending": []',
            '}']))
        self.assertEqual(json.loads(text), block)

    def test_answer_and_json(self):
        r = common.Result(common.result_block("db", "p", "a", "unchanged", {"exists": False}),
                          ["One line."])
        text = common.render_answer(r)
        self.assertTrue(text.startswith("One line.\n\n```aleogr-result\n{\n"))
        self.assertTrue(text.endswith("\n}\n```\n"))
        obj = json.loads(common.render_json(r))
        self.assertEqual(obj["answer"], ["One line."])
        self.assertEqual(obj["outputs"], {"exists": False})
        self.assertNotIn("data", obj)

    def test_data_goes_only_into_the_json_document(self):
        r = common.Result(common.result_block("db", "p", "a", "unchanged", {}), ["Line."],
                          data={"copy": {"secret-ish": 1}})
        self.assertNotIn("secret-ish", common.render_answer(r))
        self.assertEqual(json.loads(common.render_json(r))["data"], {"copy": {"secret-ish": 1}})

    def test_table(self):
        self.assertEqual(common.render_table(["item", "state", "action"],
                                             [["repository", "a|b", None]]),
                         ["| item | state | action |", "|---|---|---|",
                          "| repository | a\\|b |  |"])


UNCONVERTED = "demo-not-converted"


class UnconvertedPlugin(object):
    """A plugin folder `demo` built for the test: the real bin/ and shared module, and one
    skill, UNCONVERTED, that has a SKILL.md and no module: the example of a skill that is
    not converted, which no real skill has to stay."""

    def __enter__(self):
        import shutil
        self.top = tempfile.mkdtemp()
        root = os.path.join(self.top, "demo")
        os.makedirs(os.path.join(root, "bin"))
        os.makedirs(os.path.join(root, "scripts", "skills"))
        os.makedirs(os.path.join(root, "skills", UNCONVERTED))
        shutil.copy(os.path.join(PLUGINS, "aleogr", "bin", "aleogr"),
                    os.path.join(root, "bin", "demo"))
        shutil.copy(os.path.join(PLUGINS, "aleogr", "scripts", "aleogr_common.py"),
                    os.path.join(root, "scripts"))
        open(os.path.join(root, "scripts", "skills", "__init__.py"), "w").close()
        with open(os.path.join(root, "skills", UNCONVERTED, "SKILL.md"), "w") as f:
            f.write("---\ndescription: a skill with no module.\n---\n")
        self.command = os.path.join(root, "bin", "demo")
        return self

    def run(self, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([sys.executable, self.command] + list(args),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env, cwd=tempfile.gettempdir())
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def __exit__(self, *exc):
        import shutil
        shutil.rmtree(self.top)


class TestCommands(unittest.TestCase):
    def call(self, plugin, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([os.path.join(PLUGINS, plugin, "bin", plugin)] + list(args),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env, cwd=tempfile.gettempdir())
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def test_exit_codes(self):
        sql = "aleogr-db-gcp-cloud-sql"
        self.assertEqual(self.call(sql, "--has", "gcp-cloud-sql_instance-describe")[0], 0)
        self.assertEqual(self.call(sql, "--has", "gcp-cloud-sql_instance-describe",
                                   "plan")[0], 0)
        # A skill with a SKILL.md and no module, in a plugin built for the test: the
        # example of a skill not converted.
        with UnconvertedPlugin() as demo:
            self.assertEqual(demo.run("--has", UNCONVERTED)[0], 64)
            code, out, err = demo.run(UNCONVERTED)
            self.assertEqual((code, out), (64, ""))
            self.assertEqual(len(err.splitlines()), 1)
            self.assertEqual(demo.run("no-such-skill")[0], 2)
        for converted in ("project-apply", "platform-plan", "platform-apply"):
            self.assertEqual(self.call("aleogr", "--has", converted)[0], 0, converted)
        self.assertEqual(self.call(sql, "no-such-skill")[0], 2)
        self.assertEqual(self.call(sql, "--bogus")[0], 2)
        self.assertEqual(self.call(sql, "gcp-cloud-sql_instance-describe", "x")[0], 2)
        self.assertEqual(self.call(sql)[0], 2)
        for n in NAMES:
            with self.subTest(plugin=n):
                self.assertEqual(self.call(n, "--has", "no-such-skill")[0], 2)

    def test_failed_result_is_exit_0(self):
        sql = "aleogr-db-gcp-cloud-sql"
        code, out, err = self.call(sql, "gcp-cloud-sql_instance-describe", "projectId=demo-12")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("instance is missing.\n"))
        self.assertIn('"status": "failed"', out)
        code, out, _ = self.call(sql, "--json", "gcp-cloud-sql_instance-describe")
        obj = json.loads(out)
        self.assertEqual((code, obj["status"], obj["answer"]),
                         (0, "failed", ["projectId is missing."]))
        self.assertEqual(obj["outputs"], {"exists": None})


# Stage 6.2a: the answers of `gcloud sql instances execute-sql --format=json`, as the
# proofs by hand gave them (docs/PROVIDER-FACTS.md, "Seen by hand on 2026-12-06, for
# stage 6.2"), with fictitious names.
SQL_SHARED = "aleogr-shared-zz99"
SQL_ADMIN = "aleogr-shared-sql-admin@%s.iam.gserviceaccount.com" % SQL_SHARED
SQL_CALLER = "demo-person@example.com"  # fictitious: who ran the command
SQL_WARNING = ("WARNING: This command is using service account impersonation. All API calls "
               "will be executed as [%s].\n" % SQL_ADMIN)
SQL_COMPLETE = {"message": "Execution complete. 1 result set(s) returned.", "severity": "INFO"}
SQL_ERROR = "ERROR: (gcloud.sql.instances.execute-sql) "
SQL_FAILED = SQL_ERROR + ("HTTPError 400: Invalid request: Some of your SQL statements failed "
                          "to execute. Details: pq: ")


def sql_done(results, messages=None, **more):
    """An answer of exit 0: the JSON on the standard output, the impersonation's warning
    on the error output."""
    doc = {"messages": [SQL_COMPLETE] if messages is None else messages,
           "metadata": {"sqlStatementExecutionTime": "0.002s"}}
    if results is not None:
        doc["results"] = results
    doc.update(more)
    return common.Completed(0, json.dumps(doc, indent=2) + "\n", SQL_WARNING)


def sql_error(text):
    """An answer of exit 1: one ERROR line and no JSON."""
    return common.Completed(1, "", SQL_WARNING + text + "\n")


def sql_entry(names, *rows):
    entry = {"columns": [{"name": n, "type": "TEXT"} for n in names]}
    if rows:
        entry["rows"] = [{"values": [{"value": v} for v in row]} for row in rows]
    return entry


class TestTheNamesOfTheSqlAdministrator(unittest.TestCase):
    def test_the_names(self):
        self.assertEqual(common.SQL_ADMIN_ID, "aleogr-shared-sql-admin")
        self.assertEqual(common.sql_admin_account(SQL_SHARED), SQL_ADMIN)
        self.assertEqual(common.sql_admin_user(SQL_SHARED),
                         "aleogr-shared-sql-admin@%s.iam" % SQL_SHARED)
        self.assertEqual(common.SQL_SYSTEM_DATABASE, "postgres")

    def test_the_two_texts_word_for_word(self):
        self.assertEqual(
            common.SQL_READ_DATABASES,
            "SELECT d.datname AS database, pg_get_userbyid(d.datdba) AS owner, CASE WHEN "
            "a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee, "
            "a.privilege_type AS privilege, a.is_grantable AS grantable, "
            "pg_has_role(current_user, 'cloudsqlsuperuser', "
            "'member') AS admin FROM pg_database d CROSS JOIN LATERAL "
            "aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a ORDER BY 1, 3, 4")
        self.assertEqual(
            common.SQL_READ_SCHEMA,
            "SELECT n.nspname AS schema, pg_get_userbyid(n.nspowner) AS owner, CASE WHEN "
            "a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee, "
            "a.privilege_type AS privilege, a.is_grantable AS grantable FROM pg_namespace n "
            "CROSS JOIN LATERAL "
            "aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) a WHERE n.nspname = "
            "'public' ORDER BY 3, 4")
        for text in (common.SQL_READ_DATABASES, common.SQL_READ_SCHEMA):
            self.assertNotIn(";", text)
            self.assertFalse(text.startswith("@"))
            self.assertTrue(text.startswith("SELECT "))

    def test_the_command_of_a_read(self):
        self.assertEqual(
            common.sql_read_command(SQL_SHARED, "aleogr-shared", "postgres",
                                    common.SQL_READ_DATABASES),
            ["gcloud", "sql", "instances", "execute-sql", "aleogr-shared",
             "--project=" + SQL_SHARED, "--database=postgres",
             "--impersonate-service-account=" + SQL_ADMIN, "--format=json",
             "--sql=" + common.SQL_READ_DATABASES])
        argv = common.sql_read_command(SQL_SHARED, "aleogr-shared", "demo_dev",
                                       common.SQL_READ_SCHEMA)
        self.assertEqual(argv[6:], ["--database=demo_dev",
                                    "--impersonate-service-account=" + SQL_ADMIN,
                                    "--format=json", "--sql=" + common.SQL_READ_SCHEMA])
        # The database comes before the text.
        self.assertLess(argv.index("--database=demo_dev"),
                        argv.index("--sql=" + common.SQL_READ_SCHEMA))

    def test_the_commands_built_are_the_reads_of_the_db_command(self):
        db = "aleogr-db-gcp-cloud-sql"
        for argv in (common.sql_read_command(SQL_SHARED, "aleogr-shared",
                                             common.SQL_SYSTEM_DATABASE,
                                             common.SQL_READ_DATABASES),
                     common.sql_read_command(SQL_SHARED, "aleogr-shared", "demo_dev",
                                             common.SQL_READ_SCHEMA)):
            self.assertIsNone(common.read_refusal(argv, db))
            self.assertIsNotNone(common.read_refusal(argv))


class TestSqlAnswer(unittest.TestCase):
    """sql_answer is the one reader of an execute-sql answer: rows, or one of SQL_WHYS,
    and nothing of what Google printed."""

    def test_the_whys(self):
        self.assertEqual(common.SQL_WHYS, ("administrator", "data api", "stopped", "user",
                                           "database", "refused", "statement", "unreadable"))

    def why(self, completed, expected):
        got = common.sql_answer(completed)
        self.assertEqual(got, (None, expected))
        self.assertIn(expected, common.SQL_WHYS)

    def test_rows_of_two_columns(self):
        done = sql_done([sql_entry(["grantee", "privilege"],
                                   ["PUBLIC", "CONNECT"], ["cloudsqlsuperuser", "CREATE"])])
        self.assertEqual(common.sql_answer(done), (
            [{"grantee": "PUBLIC", "privilege": "CONNECT"},
             {"grantee": "cloudsqlsuperuser", "privilege": "CREATE"}], None))

    def test_every_value_is_text(self):
        done = sql_done([sql_entry(["database", "admin"], ["demo_dev", "true"])])
        self.assertEqual(common.sql_answer(done),
                         ([{"database": "demo_dev", "admin": "true"}], None))

    def test_a_read_with_no_row_has_no_rows_key(self):
        done = sql_done([sql_entry(["schema", "owner", "grantee", "privilege"])],
                        messages=[{"message": "Execution complete. 1 result set(s) returned.",
                                   "severity": "INFO"}])
        self.assertNotIn('"rows"', done.out)
        self.assertEqual(common.sql_answer(done), ([], None))

    def test_only_the_standard_output_is_read_on_exit_0(self):
        entry = sql_entry(["x"], ["1"])
        self.assertEqual(common.sql_answer(common.Completed(
            0, json.dumps({"messages": [SQL_COMPLETE], "results": [entry]}),
            SQL_WARNING + "Failed to impersonate\n")), ([{"x": "1"}], None))
        # JSON on the error output alone is not an answer.
        self.why(common.Completed(0, "", json.dumps({"results": [entry]})), "unreadable")

    def test_administrator(self):
        text = (SQL_ERROR + "PERMISSION_DENIED: Failed to impersonate [%s]. Make sure the "
                "account that's trying to impersonate it has access to the service account "
                "itself and the \"roles/iam.serviceAccountTokenCreator\" role. This command "
                "is authenticated as %s which is the active account specified by the "
                "[core/account] property.\n- '@type': type.googleapis.com/google.rpc.ErrorInfo"
                "\n  reason: IAM_PERMISSION_DENIED" % (SQL_ADMIN, SQL_CALLER))
        done = sql_error(text)
        self.assertIn(SQL_CALLER, done.err)
        got = common.sql_answer(done)
        self.assertEqual(got, (None, "administrator"))
        # The address of who ran the command is in nothing returned.
        self.assertNotIn(SQL_CALLER, repr(got))
        self.assertNotIn("example.com", repr(got))

    def test_data_api(self):
        self.why(sql_error(
            SQL_ERROR + "HTTPError 400: Invalid request: The instance doesn't allow using "
            "ExecuteSql to access this instance. You can allow it by patching the instance "
            "with {settings: { dataApiAccess: \"ALLOW_DATA_API\" }}."), "data api")

    def test_stopped(self):
        self.why(sql_error(SQL_ERROR + "HTTPError 409: The instance or operation is not in an "
                           "appropriate state to handle the request."), "stopped")

    def test_user(self):
        self.why(sql_error(SQL_FAILED + "password authentication failed for user "
                           "\"aleogr-shared-sql-admin@%s.iam\"." % SQL_SHARED), "user")

    def test_database(self):
        self.why(sql_error(SQL_FAILED + "database \"demo_dev\" does not exist."), "database")

    def test_refused(self):
        self.why(sql_error(SQL_FAILED + "permission denied for database \"demo_dev\"."),
                 "refused")

    def test_statement_a_status_and_no_results(self):
        # A statement PostgreSQL refuses after the connection was made: exit 0.
        self.why(sql_done(None, messages=[], status={
            "code": 3, "message": "Execution failed. All statements are aborted. Details: "
                                  "pq: syntax error at or near \"SELEC\""}), "statement")
        # A status beside rows is still a refusal.
        self.why(sql_done([sql_entry(["x"], ["1"])], status={"code": 3, "message": "x"}),
                 "statement")

    def test_statement_a_message_that_is_not_info(self):
        warning = {"message": "Message: no privileges were granted for \"demo_dev\" - Code: "
                              "01007", "severity": "WARNING"}
        self.why(sql_done([{}], messages=[warning, SQL_COMPLETE]), "statement")
        self.why(sql_done([sql_entry(["x"], ["1"])], messages=[warning, SQL_COMPLETE]),
                 "statement")
        self.why(sql_done([sql_entry(["x"], ["1"])], messages=[{"message": "no severity"}]),
                 "statement")

    def test_statement_no_results_or_not_exactly_one(self):
        self.why(sql_done(None), "statement")
        self.why(sql_done([]), "statement")
        # `SELECT 1 AS x; SELECT 2 AS y`: two entries.
        self.why(sql_done([sql_entry(["x"], ["1"]), sql_entry(["y"], ["2"])],
                          messages=[{"message": "Execution complete. 2 result set(s) "
                                                "returned.", "severity": "INFO"}]),
                 "statement")

    def test_statement_an_entry_with_a_status(self):
        # A result entry that carries its own status failed, whatever rows are beside it.
        entry = sql_entry(["x"], ["1"])
        entry["status"] = {"code": 3, "message": "pq: boom"}
        self.why(sql_done([entry]), "statement")
        self.why(sql_done([dict(sql_entry(["x"], ["1"]), status={})]), "statement")
        self.why(sql_done([dict(sql_entry(["x"], ["1"]), status=None)]), "statement")

    def test_statement_an_entry_with_a_partial_result(self):
        # Rows cut short are not the answer of the read.
        for cut in (True, "true", 1):
            self.why(sql_done([dict(sql_entry(["x"], ["1"]), partialResult=cut)]), "statement")
        # A `partialResult` that is not truthy is a whole answer.
        for whole in (False, None):
            done = sql_done([dict(sql_entry(["x"], ["1"]), partialResult=whole)])
            self.assertEqual(common.sql_answer(done), ([{"x": "1"}], None))

    def test_statement_a_write_s_empty_entry(self):
        # A write gives `{}`: here it is a refusal, a read always has `columns`.
        self.why(sql_done([{}]), "statement")

    def test_unreadable(self):
        entry = sql_entry(["a", "b"], ["1", "2"])
        short = {"columns": entry["columns"], "rows": [{"values": [{"value": "1"}]}]}
        long = {"columns": entry["columns"],
                "rows": [{"values": [{"value": "1"}, {"value": "2"}, {"value": "3"}]}]}
        null = {"columns": entry["columns"],
                "rows": [{"values": [{"value": "1"}, {"value": None}]}]}
        absent = {"columns": entry["columns"], "rows": [{"values": [{"value": "1"}, {}]}]}
        twice = sql_entry(["a", "a"], ["1", "2"])
        for done in (
                sql_error(SQL_ERROR + "HTTPError 500: Internal error."),
                sql_error(""),
                common.Completed(127, "", "gcloud: command not found\n"),
                common.Completed(124, "", "gcloud: timed out\n"),
                common.Completed(0, "", ""),
                common.Completed(0, "Listed 0 items.\n", ""),
                common.Completed(0, "[]\n", ""),
                common.Completed(0, "null\n", ""),
                common.Completed(0, '"text"\n', ""),
                sql_done([short]), sql_done([long]), sql_done([null]), sql_done([absent]),
                sql_done([twice]),
                sql_done([{"columns": "x"}]), sql_done([{"columns": [{"type": "TEXT"}]}]),
                sql_done([{"columns": entry["columns"], "rows": "x"}]),
                sql_done([{"columns": entry["columns"], "rows": [["1", "2"]]}]),
                sql_done([entry], messages="x"), sql_done("x"), sql_done(["x"]),
                # The JSON of an answer printed by a command that failed.
                common.Completed(1, sql_done([entry]).out, "")):
            with self.subTest(done=done):
                self.why(done, "unreadable")

    def test_a_failure_is_never_read_as_rows(self):
        # Exit 1 with a known sentence and a JSON answer beside it: the sentence wins.
        entry = sql_entry(["x"], ["1"])
        done = common.Completed(1, json.dumps({"results": [entry]}),
                                SQL_FAILED + "database \"demo_dev\" does not exist.\n")
        self.assertEqual(common.sql_answer(done), (None, "database"))

    def test_nothing_of_google_s_text_is_returned(self):
        secret = "pq: relation \"demo-person@example.com\" does not exist"
        for done in (sql_error(SQL_ERROR + secret),
                     sql_done(None, messages=[], status={"code": 3, "message": secret}),
                     sql_done([{}], messages=[{"message": secret, "severity": "WARNING"}]),
                     common.Completed(0, secret, secret)):
            rows, why = common.sql_answer(done)
            self.assertIsNone(rows)
            self.assertIn(why, common.SQL_WHYS)


# Stage 6.2b: the five SQL writes, word for word, and the reading of their answer.
SQL_DB = "pilot_dev"
SQL_USER = "pilot-web@aleogr-dev-pilot-ab12.iam"


class TestTheTextsOfTheSqlWrites(unittest.TestCase):
    def test_the_five_texts_word_for_word(self):
        self.assertEqual(common.sql_close_text(SQL_DB),
                         'REVOKE ALL ON DATABASE "pilot_dev" FROM PUBLIC')
        self.assertEqual(common.sql_grant_database_text(SQL_DB, SQL_USER),
                         'GRANT CONNECT, TEMPORARY ON DATABASE "pilot_dev" TO '
                         '"pilot-web@aleogr-dev-pilot-ab12.iam"')
        self.assertEqual(common.sql_grant_schema_text(SQL_USER),
                         'GRANT CREATE ON SCHEMA public TO "pilot-web@aleogr-dev-pilot-ab12.iam"')
        self.assertEqual(common.sql_revoke_database_text(SQL_DB, SQL_USER),
                         'REVOKE ALL ON DATABASE "pilot_dev" FROM '
                         '"pilot-web@aleogr-dev-pilot-ab12.iam"')
        self.assertEqual(common.sql_revoke_schema_text(SQL_USER),
                         'REVOKE ALL ON SCHEMA public FROM "pilot-web@aleogr-dev-pilot-ab12.iam"')
        for text in (common.sql_close_text(SQL_DB),
                     common.sql_grant_database_text(SQL_DB, SQL_USER),
                     common.sql_grant_schema_text(SQL_USER),
                     common.sql_revoke_database_text(SQL_DB, SQL_USER),
                     common.sql_revoke_schema_text(SQL_USER)):
            self.assertNotIn(";", text)
            self.assertFalse(text.startswith("@"))

    def test_the_command_of_a_write_is_in_the_words_of_a_read(self):
        text = common.sql_grant_schema_text(SQL_USER)
        argv = common.sql_write_command(SQL_SHARED, "aleogr-shared", SQL_DB, text)
        self.assertEqual(argv, ["gcloud", "sql", "instances", "execute-sql", "aleogr-shared",
                                "--project=" + SQL_SHARED, "--database=pilot_dev",
                                "--impersonate-service-account=" + SQL_ADMIN,
                                "--format=json", "--sql=" + text])
        self.assertEqual(argv, common.sql_read_command(SQL_SHARED, "aleogr-shared", SQL_DB,
                                                       text))
        # A write is no read, in any command.
        for plugin in (None, "aleogr-db-gcp-cloud-sql"):
            self.assertIsNotNone(common.read_refusal(argv, plugin))


class TestSqlDone(unittest.TestCase):
    """sql_done is the one reader of a SQL write's answer: done, or one of SQL_WHYS, and
    nothing of what Google printed."""

    def not_done(self, completed, expected):
        self.assertEqual(common.sql_done(completed), (False, expected))
        self.assertIn(expected, common.SQL_WHYS)

    def test_a_write_s_empty_entry_is_done(self):
        self.assertEqual(common.sql_done(sql_done([{}])), (True, None))
        # Without messages, too; and only the standard output is read.
        self.assertEqual(common.sql_done(common.Completed(0, json.dumps({"results": [{}]}),
                                                          "Failed to impersonate\n")),
                         (True, None))

    def test_a_status(self):
        self.not_done(sql_done(None, messages=[], status={
            "code": 3, "message": "Execution failed. All statements are aborted. Details: "
                                  "pq: must be owner of database pilot_dev"}), "statement")
        self.not_done(sql_done([{}], status={"code": 3, "message": "x"}), "statement")
        self.not_done(sql_done([{"status": {"code": 3, "message": "x"}}]), "statement")

    def test_a_grant_that_granted_nothing(self):
        warning = {"message": "Message: no privileges were granted for \"pilot_dev\" - Code: "
                              "01007", "severity": "WARNING"}
        self.not_done(sql_done([{}], messages=[warning, SQL_COMPLETE]), "statement")
        self.not_done(sql_done([{}], messages=[{"message": "no severity"}]), "statement")

    def test_anything_else_of_exit_0_is_statement(self):
        entry = sql_entry(["x"], ["1"])
        for done in (sql_done(None), sql_done([]), sql_done([{}, {}]), sql_done([entry]),
                     sql_done([{"rows": []}]), sql_done("x"), sql_done(["x"]),
                     sql_done([{}], messages="x"),
                     common.Completed(0, "", ""), common.Completed(0, "[]\n", ""),
                     common.Completed(0, "null\n", ""), common.Completed(0, "{}\n", ""),
                     common.Completed(0, "Listed 0 items.\n", ""),
                     # JSON on the error output alone is not an answer.
                     common.Completed(0, "", json.dumps({"results": [{}]}))):
            with self.subTest(done=done):
                self.not_done(done, "statement")

    def test_each_failure_of_exit_1(self):
        for text, why in (
                (SQL_ERROR + "PERMISSION_DENIED: Failed to impersonate [%s]." % SQL_ADMIN,
                 "administrator"),
                (SQL_ERROR + "HTTPError 400: Invalid request: The instance doesn't allow using "
                 "ExecuteSql to access this instance. You can allow it by patching the "
                 "instance with {settings: { dataApiAccess: \"ALLOW_DATA_API\" }}.",
                 "data api"),
                (SQL_ERROR + "HTTPError 409: The instance or operation is not in an "
                 "appropriate state to handle the request.", "stopped"),
                (SQL_FAILED + "password authentication failed for user "
                 "\"aleogr-shared-sql-admin@%s.iam\"." % SQL_SHARED, "user"),
                (SQL_FAILED + "database \"pilot_dev\" does not exist.", "database"),
                (SQL_FAILED + "permission denied for database \"pilot_dev\".", "refused"),
                (SQL_ERROR + "HTTPError 500: Internal error.", "unreadable"),
                ("", "unreadable")):
            with self.subTest(why=why):
                self.not_done(sql_error(text), why)
        # The JSON of a write that worked, printed by a command that failed, is not done.
        self.not_done(common.Completed(1, sql_done([{}]).out, ""), "unreadable")
        self.not_done(common.Completed(124, "", "gcloud: timed out\n"), "unreadable")

    def test_nothing_of_google_s_text_is_returned(self):
        text = (SQL_ERROR + "PERMISSION_DENIED: Failed to impersonate [%s]. This command is "
                "authenticated as %s which is the active account specified by the "
                "[core/account] property.\n  reason: IAM_PERMISSION_DENIED"
                % (SQL_ADMIN, SQL_CALLER))
        done = sql_error(text)
        self.assertIn(SQL_CALLER, done.err)
        got = common.sql_done(done)
        self.assertEqual(got, (False, "administrator"))
        self.assertNotIn(SQL_CALLER, repr(got))
        self.assertNotIn("example.com", repr(got))
        secret = "pq: role \"demo-person@example.com\" does not exist"
        for done in (sql_done(None, messages=[], status={"code": 3, "message": secret}),
                     sql_done([{}], messages=[{"message": secret, "severity": "WARNING"}]),
                     common.Completed(0, secret, secret)):
            got = common.sql_done(done)
            self.assertEqual(got, (False, "statement"))
            self.assertNotIn("example.com", repr(got))


class TestCiSecretNames(unittest.TestCase):
    """Stage 6.3a: the four CI secrets of each environment, in order; since stage 6.3c a
    delete accepts the eight, and no other name."""

    def test_the_two_sets_in_order(self):
        self.assertIs(common.ci_secret_names("dev"), common.CI_SECRET_NAMES)
        self.assertEqual(list(common.ci_secret_names("dev")),
                         ["GCP_PROJECT_ID", "GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT",
                          "GCP_IMAGE_PATH"])
        self.assertEqual(list(common.ci_secret_names("hom")),
                         ["GCP_HOM_PROJECT_ID", "GCP_HOM_WIF_PROVIDER", "GCP_HOM_CI_ACCOUNT",
                          "GCP_HOM_IMAGE_PATH"])
        self.assertFalse(set(common.ci_secret_names("dev"))
                         & set(common.ci_secret_names("hom")))

    def test_any_other_environment_is_refused(self):
        for environment in ("prd", "", "Dev", "HOM", None, "dev ", "taken-out"):
            with self.subTest(environment=environment):
                with self.assertRaises(ValueError):
                    common.ci_secret_names(environment)

    def test_the_delete_accepts_the_eight_names_and_no_other(self):
        def argv(name):
            return ["gh", "api", "-i", "-X", "DELETE",
                    "repos/example-org/example-repo/actions/secrets/" + name]
        for name in common.ci_secret_names("dev") + common.ci_secret_names("hom"):
            with self.subTest(name=name):
                self.assertIsNone(common.write_refusal("github_variables-remove", argv(name)))
        for name in ("GCP_PRD_PROJECT_ID", "GCP_HOM_REGION", "GCP_HOM_PROJECT_ID0",
                     "gcp_hom_project_id", "OTHER_TOKEN"):
            with self.subTest(name=name):
                self.assertIsNotNone(
                    common.write_refusal("github_variables-remove", argv(name)))


class TestTheWritesOfAPromotion(unittest.TestCase):
    """Stage 6.3b: project-promote writes the declaration, and backs up (and restores) it
    and ci.yml; it may write no other file and remove none."""

    def test_the_entry(self):
        self.assertEqual(common.FILE_WRITES["project-promote"],
                         [r"\.aleogr/project\.json", r"\.github/workflows/ci\.yml"])
        self.assertNotIn("project-promote", common.FILE_REMOVES)

    def test_the_two_files_and_nothing_else(self):
        for path in (".aleogr/project.json", ".github/workflows/ci.yml"):
            with self.subTest(path=path):
                self.assertIsNone(common.file_refusal("project-promote", path))
                self.assertIsNotNone(common.file_refusal("project-promote", path,
                                                         removing=True))
        for path in (".aleogr/project.jsonx", "x.aleogr/project.json", "aleogr/project.json",
                     ".aleogr/other.json", ".aleogr/project.json/x", "./.aleogr/project.json",
                     ".github/workflows/ci.yaml", ".github/workflows/deploy.yml",
                     ".github/workflows/ci.yml.bak", "github/workflows/ci.yml",
                     ".claude/settings.json", "web/go.mod", "web/Dockerfile", "README.md",
                     "/tmp/.aleogr/project.json", "../.aleogr/project.json",
                     ".aleogr/../.aleogr/project.json"):
            with self.subTest(path=path):
                self.assertIsNotNone(common.file_refusal("project-promote", path))

    def test_a_backup_of_the_two_files_and_its_restore(self):
        old = os.getcwd()
        folder = tempfile.mkdtemp()
        try:
            os.chdir(folder)
            os.makedirs(".aleogr")
            os.makedirs(os.path.join(".github", "workflows"))
            for path, text in ((".aleogr/project.json", "{}\n"),
                               (".github/workflows/ci.yml", "name: ci\n")):
                with open(path, "w") as f:
                    f.write(text)
            record = []
            backup = common.Backup("project-promote",
                                   [".aleogr/project.json", ".github/workflows/ci.yml"],
                                   stream=io.StringIO(), record=record)
            self.assertTrue(backup.ok)
            common.write_file("project-promote", ".aleogr/project.json", "changed\n",
                              stream=io.StringIO())
            with open(".github/workflows/ci.yml", "w") as f:
                f.write("changed\n")
            self.assertTrue(backup.restore())
            self.assertEqual(record, ["restore .aleogr/project.json .github/workflows/ci.yml"])
            with open(".aleogr/project.json") as f:
                self.assertEqual(f.read(), "{}\n")
            with open(".github/workflows/ci.yml") as f:
                self.assertEqual(f.read(), "name: ci\n")
            backup.discard()
            with self.assertRaises(common.WriteRefused):
                common.Backup("project-promote", [".aleogr/project.json", "web/go.mod"],
                              stream=io.StringIO())
            with self.assertRaises(common.WriteRefused):
                common.write_file("project-promote", ".claude/settings.json", "{}\n",
                                  stream=io.StringIO())
        finally:
            os.chdir(old)
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
