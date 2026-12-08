"""Unit tests of the endings a command reaches when the input or a refusal stops it: an
argument given twice, a read or a write that the tooling does not allow, and the
layout of a nested object of the block (BLOCK_EXPAND).

Run: python3 -m unittest discover -s .claude-plugin/tests/unit
No provider is reached: a stand-in plugin runs against stand-in commands.
"""

import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from helpers import PLUGINS, aleogr_common as common  # noqa: E402
from test_common import UNCONVERTED, StandIns, UnconvertedPlugin  # noqa: E402

SECRET = "s3cr3t-value"

# Stand-in skills, under the names of real skills so that their allowlists apply.
STAND_INS = {
    # A plan that tries a write through the read-only runner.
    "github_repo_describe": '''
FAMILY, PROVIDER, ACTION = "repo", "github", "repo-describe"
def run(args, ctx):
    ctx.read(["gh", "repo", "view", "example-org/example-repo"])
    ctx.read(["gh", "repo", "edit", "other-org/other-repo", "--enable-wiki=true"])
    return ctx.result("unchanged", {})
''',
    # An apply that writes, then tries a write no skill names.
    "github_variables_set": '''
import aleogr_common as common
FAMILY, PROVIDER, ACTION = "repo", "github", "variables-set"
DEFAULT_MODE = "plan"
WRITES = True
def run(args, ctx):
    ctx.write(["gh", "variable", "set", "GCP_REGION", "--repo", "example-org/example-repo",
               "--body", common.Hidden("%s")])
    ctx.write(["gh", "repo", "delete", "other-org/other-repo", "--yes"])
    return ctx.result("updated", {})
''' % SECRET,
    # An apply that writes, registers what an aborted run says, then reaches the time
    # limit of the run while a command is still running.
    "github_repo_create": '''
import aleogr_common as common
FAMILY, PROVIDER, ACTION = "repo", "github", "repo-create"
DEFAULT_MODE = "plan"
WRITES = True
def run(args, ctx):
    ctx.write(["gh", "repo", "create", "example-org/example-repo", "--private", "--add-readme"])
    ctx.on_abort(["The repository example-org/example-repo now exists."])
    raise common.TimeLimit(["gh", "repo", "view", common.Hidden("%s")])
''' % SECRET,
    # A plan that reads deeply nested JSON: an unexpected error of the tooling.
    "github_branch_protect": '''
import json
FAMILY, PROVIDER, ACTION = "repo", "github", "branch-protect"
DEFAULT_MODE = "plan"
def run(args, ctx):
    ctx.on_abort(["A line the module registered."])
    if args.get("how") == "value":
        raise ValueError("%s")
    if args.get("how") == "none":
        return None
    return json.loads("[" * 100000 + "]" * 100000)
''' % SECRET,
    # An apply that writes a file, then tries one it may not write.
    "project_declare": '''
FAMILY, PROVIDER, ACTION = "orchestrator", "aleogr", "project-declare"
DEFAULT_MODE = RESULT_MODE = "apply"
WRITES = True
def run(args, ctx):
    ctx.write_file(".aleogr/project.json", "{}\\n")
    ctx.write_file("other-file.txt", "x\\n")
    return ctx.result("created", {})
''',
}


class StandInPlugin(object):
    """A plugin folder `demo` with the real bin/ and shared module, and the stand-in
    skills above."""

    def __enter__(self):
        self.top = tempfile.mkdtemp()
        root = os.path.join(self.top, "demo")
        os.makedirs(os.path.join(root, "bin"))
        os.makedirs(os.path.join(root, "scripts", "skills"))
        shutil.copy(os.path.join(PLUGINS, "aleogr", "bin", "aleogr"),
                    os.path.join(root, "bin", "demo"))
        shutil.copy(os.path.join(PLUGINS, "aleogr", "scripts", "aleogr_common.py"),
                    os.path.join(root, "scripts"))
        open(os.path.join(root, "scripts", "skills", "__init__.py"), "w").close()
        for name, text in STAND_INS.items():
            with open(os.path.join(root, "scripts", "skills", name + ".py"), "w") as f:
                f.write(text)
        self.command = os.path.join(root, "bin", "demo")
        self.cwd = os.path.join(self.top, "cwd")
        os.makedirs(self.cwd)
        return self

    def run(self, *args):
        with StandIns() as s:
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                       PATH=s.dir + os.pathsep + os.path.dirname(sys.executable))
            p = subprocess.run([sys.executable, self.command] + list(args),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=env, cwd=self.cwd)
            return p.returncode, p.stdout.decode(), p.stderr.decode(), s.ran()

    def __exit__(self, *exc):
        shutil.rmtree(self.top)


def block_of(out):
    return json.loads(out.split("```aleogr-result\n", 1)[1].split("\n```", 1)[0])


class TestArgumentGivenTwice(unittest.TestCase):
    def test_parse(self):
        repeated = []
        self.assertEqual(common.parse_args(["a=1", "b=2", "a=3", "a=4", "b=5"], repeated),
                         {"a": "1", "b": "2"})
        self.assertEqual(repeated, ["a", "b"])
        with self.assertRaises(common.UsageError):
            common.parse_args(["a=1", "a=2"])
        inv = common.parse_command_line(["s", "a=1", "a=2"])
        self.assertEqual((inv.args, inv.repeated), ({"a": "1"}, ["a"]))
        self.assertEqual(common.parse_command_line(["s", "a=1"]).repeated, [])

    def test_a_failed_result_and_nothing_runs(self):
        plugin = "aleogr-repo-github"
        command = os.path.join(PLUGINS, plugin, "bin", plugin)
        args = ["github_variables-set", "owner=example-org", "name=example-repo",
                "variables=GCP_REGION=us-central1", "owner=other-org", "mode=apply"]
        with StandIns() as s:
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                       PATH=s.dir + os.pathsep + os.path.dirname(sys.executable))
            for extra in ([], ["--json"]):
                p = subprocess.run([sys.executable, command] + extra + args,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=env, cwd=tempfile.gettempdir())
                out = p.stdout.decode()
                self.assertEqual((p.returncode, p.stderr.decode()), (0, ""))
                if extra:
                    obj = json.loads(out)
                    self.assertEqual(obj["answer"], ["The argument owner is given twice."])
                else:
                    self.assertTrue(out.startswith(
                        "The argument owner is given twice.\n\n```aleogr-result\n"))
                    obj = block_of(out)
                self.assertEqual((obj["status"], obj["mode"], obj["action"], obj["outputs"],
                                  obj["cost"], obj["pending"]),
                                 ("failed", "apply", "variables-set", {},
                                  common.NOTHING_RUN_COST, []))
                self.assertNotIn("us-central1", out)
            self.assertEqual(s.ran(), [])

    def test_one_sentence_per_key(self):
        with StandInPlugin() as p:
            code, out, err, ran = p.run("github_repo-describe", "a=1", "b=2", "a=3", "b=4",
                                        "a=5")
        self.assertEqual((code, err, ran), (0, "", []))
        self.assertTrue(out.startswith("The argument a is given twice.\n"
                                       "The argument b is given twice.\n\n"))

    def test_project_declare_writes_nothing(self):
        plugin = "aleogr"
        command = os.path.join(PLUGINS, plugin, "bin", plugin)
        folder = tempfile.mkdtemp()
        try:
            p = subprocess.run([sys.executable, command, "project-declare", "name=demo",
                                "owner=example-org", "description=Demo project",
                                "name=other"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder,
                               env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            out = p.stdout.decode()
            self.assertEqual(p.returncode, 0)
            self.assertTrue(out.startswith("The argument name is given twice.\n\n"))
            block = block_of(out)
            self.assertEqual((block["status"], block["mode"]), ("failed", "apply"))
            self.assertEqual(os.listdir(folder), [])
        finally:
            shutil.rmtree(folder)

    def test_not_converted_still_comes_first(self):
        # A skill with a SKILL.md and no module, in a plugin built for the test.
        with UnconvertedPlugin() as demo:
            code, out, _err = demo.run(UNCONVERTED, "a=1", "a=2")
        self.assertEqual((code, out), (64, ""))


class TestRefusedCommand(unittest.TestCase):
    def test_refused_read_gives_a_result_and_exits_70(self):
        with StandInPlugin() as p:
            code, out, err, ran = p.run("github_repo-describe")
            jcode, jout, _, _ = p.run("--json", "github_repo-describe")
        self.assertEqual(code, common.EXIT_SOFTWARE)
        self.assertEqual(err.splitlines()[-1],
                         "demo: github_repo-describe: refused, not a read")
        self.assertEqual(out.split("\n\n")[0].splitlines(),
                         [common.REFUSED_SENTENCE, common.REFUSED_NOTHING_WRITTEN])
        block = block_of(out)
        self.assertEqual((block["status"], block["mode"], block["outputs"], block["cost"],
                          block["pending"]),
                         ("failed", "plan", {}, common.REFUSED_COST, []))
        self.assertEqual(len(ran), 1)  # the first read ran, the refused one did not
        self.assertNotIn("other-org", out + err)
        self.assertEqual(jcode, common.EXIT_SOFTWARE)
        self.assertEqual(json.loads(jout)["answer"],
                         [common.REFUSED_SENTENCE, common.REFUSED_NOTHING_WRITTEN])

    def test_refused_write_names_what_was_written(self):
        with StandInPlugin() as p:
            code, out, err, ran = p.run("github_variables-set", "mode=apply")
        self.assertEqual(code, common.EXIT_SOFTWARE)
        self.assertEqual(err.splitlines()[-1],
                         "demo: github_variables-set: refused, not an allowed write")
        self.assertEqual(out.split("\n\n")[0].splitlines(), [
            common.REFUSED_SENTENCE,
            "Before it stopped, this run had already run these writes: `gh variable set "
            "GCP_REGION --repo example-org/example-repo --body <value>`."])
        self.assertEqual(block_of(out)["mode"], "apply")
        self.assertEqual(len(ran), 1)
        for never in (SECRET, "other-org", "delete"):
            self.assertNotIn(never, out + err)

    def test_refused_file_names_the_file_written(self):
        with StandInPlugin() as p:
            code, out, err, _ = p.run("project-declare")
            written = os.listdir(p.cwd)
        self.assertEqual(code, common.EXIT_SOFTWARE)
        self.assertEqual(out.split("\n\n")[0].splitlines(), [
            common.REFUSED_SENTENCE,
            "Before it stopped, this run had already run these writes: "
            "`write .aleogr/project.json`."])
        self.assertNotIn("other-file", out + err)
        self.assertEqual(written, [".aleogr"])

    def test_restore_is_recorded(self):
        folder = tempfile.mkdtemp()
        old = os.getcwd()
        try:
            os.chdir(folder)
            os.makedirs("web")
            with open("web/go.mod", "w") as f:
                f.write("module x\n")

            class Writer(object):
                FAMILY, PROVIDER, ACTION, WRITES = "stack", "go", "setup", True

            ctx = common.Context("p", "/x", "go_setup", Writer, "apply", {})
            import contextlib
            import io
            with contextlib.redirect_stderr(io.StringIO()):
                b = ctx.backup(["web/go.mod", "web/go.sum"])
                self.assertTrue(b.restore())
                b.discard()
            self.assertEqual(ctx.writes_run, ["restore web/go.mod web/go.sum"])
        finally:
            os.chdir(old)
            shutil.rmtree(folder)

    def test_cannot_tell(self):
        class Reader(object):
            FAMILY, PROVIDER, ACTION = "repo", "github", "repo-describe"

        ctx = common.Context("p", "/x", "s", Reader, "plan", {})
        del ctx.writes_run
        self.assertEqual(common.refused_result(ctx).lines,
                         [common.REFUSED_SENTENCE, common.REFUSED_UNKNOWN])


class TestAbortedRun(unittest.TestCase):
    def test_the_time_limit_gives_a_result_and_exits_70(self):
        with StandInPlugin() as p:
            code, out, err, ran = p.run("github_repo-create", "mode=apply")
            jcode, jout, _, _ = p.run("--json", "github_repo-create", "mode=apply")
        self.assertEqual(code, common.EXIT_SOFTWARE)
        self.assertEqual(err.splitlines()[-1], "demo: github_repo-create: time limit reached")
        want = [common.TIME_LIMIT_SENTENCE,
                "Before it stopped, this run had already run these writes: `gh repo create "
                "example-org/example-repo --private --add-readme`.",
                "The repository example-org/example-repo now exists.",
                common.READ_STATE_SENTENCE]
        self.assertEqual(out.split("\n\n")[0].splitlines(), want)
        block = block_of(out)
        self.assertEqual((block["status"], block["mode"], block["outputs"], block["cost"],
                          block["pending"]),
                         ("failed", "apply", {}, common.ABORTED_COST, []))
        self.assertEqual(block["cost"]["notes"], "the run may have changed something")
        self.assertEqual(len(ran), 1)
        self.assertNotIn(SECRET, out + err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(jcode, common.EXIT_SOFTWARE)
        self.assertEqual(json.loads(jout)["answer"], want)

    def test_an_unexpected_error_gives_a_result_and_no_traceback(self):
        for how in ("deep", "value", "none"):
            with self.subTest(how=how):
                with StandInPlugin() as p:
                    code, out, err, ran = p.run("github_branch-protect", "how=" + how)
                self.assertEqual(code, common.EXIT_SOFTWARE)
                self.assertNotIn("Traceback", err)
                self.assertNotIn(SECRET, out + err)
                self.assertNotIn("Recursion", out + err)
                self.assertEqual(len(err.splitlines()), 1)
                self.assertEqual(out.split("\n\n")[0].splitlines(), [
                    common.UNEXPECTED_SENTENCE, common.REFUSED_NOTHING_WRITTEN,
                    "A line the module registered.", common.READ_STATE_SENTENCE])
                block = block_of(out)
                self.assertEqual((block["status"], block["mode"], block["cost"]),
                                 ("failed", "plan", common.ABORTED_COST))

    def test_on_abort_replaces_and_clears(self):
        class Reader(object):
            FAMILY, PROVIDER, ACTION = "repo", "github", "repo-describe"

        ctx = common.Context("p", "/x", "s", Reader, "plan", {})
        ctx.on_abort(["a", "b"])
        ctx.on_abort(["c"])
        self.assertEqual(common.aborted_result(ctx, common.UNEXPECTED_SENTENCE).lines,
                         [common.UNEXPECTED_SENTENCE, common.REFUSED_NOTHING_WRITTEN, "c",
                          common.READ_STATE_SENTENCE])
        ctx.on_abort([])
        self.assertEqual(len(common.aborted_result(ctx, common.TIME_LIMIT_SENTENCE).lines), 3)

    def test_a_refusal_is_unchanged(self):
        class Reader(object):
            FAMILY, PROVIDER, ACTION = "repo", "github", "repo-describe"

        ctx = common.Context("p", "/x", "s", Reader, "plan", {})
        ctx.on_abort(["c"])
        self.assertEqual(common.refused_result(ctx).lines,
                         [common.REFUSED_SENTENCE, common.REFUSED_NOTHING_WRITTEN])


class Interrupted(object):
    """A skill made up for the tests: it is interrupted (Ctrl-C) where `how` says."""
    FAMILY, PROVIDER, ACTION = "repo", "github", "repo-create"
    WRITES = True
    how = "before"

    @classmethod
    def run(cls, args, ctx):
        if cls.how == "after a write":
            ctx.writes_run.append("gh repo create example-org/example-repo --private")
            ctx.on_abort(["The repository example-org/example-repo now exists."])
        raise KeyboardInterrupt()


class Caller(Interrupted):
    CALLS_OTHERS = True
    WRITES = False


HANGING_GCLOUD = """#!/bin/sh
echo started >> "$MARK"
exec sleep 60
"""


class TestInterrupted(unittest.TestCase):
    """Ctrl-C (finding 4 of the final review of stage 5a-1): no traceback, exit 130, and
    the result of an aborted run, by the rule every aborted run follows."""

    def command(self, module, mode="apply", json_mode=False):
        inv = common.Invocation("github_repo-create", {}, json_mode=json_mode)
        out, err = io.StringIO(), io.StringIO()
        code = common.run_command("demo", "/x", inv, module, mode, out, err)
        return code, out.getvalue(), err.getvalue()

    def test_before_any_write(self):
        code, out, err = self.command(Interrupted)
        self.assertEqual(code, 130)
        self.assertEqual(code, common.EXIT_INTERRUPTED)
        self.assertEqual(err, "demo: github_repo-create: interrupted\n")
        self.assertEqual(out.split("\n\n")[0].splitlines(), [
            common.INTERRUPTED_SENTENCE, common.REFUSED_NOTHING_WRITTEN,
            common.READ_STATE_SENTENCE])
        block = block_of(out)
        self.assertEqual((block["status"], block["outputs"], block["cost"]),
                         ("failed", {}, common.ABORTED_COST))

    def test_after_a_write_it_names_the_write_and_the_registered_lines(self):
        module = type("M", (Interrupted,), {"how": "after a write"})
        code, out, err = self.command(module)
        self.assertEqual(code, 130)
        want = [common.INTERRUPTED_SENTENCE,
                "Before it stopped, this run had already run these writes: `gh repo create "
                "example-org/example-repo --private`.",
                "The repository example-org/example-repo now exists.",
                common.READ_STATE_SENTENCE]
        self.assertEqual(out.split("\n\n")[0].splitlines(), want)
        self.assertEqual(block_of(out)["cost"]["notes"], "the run may have changed something")
        jcode, jout, _ = self.command(module, json_mode=True)
        self.assertEqual((jcode, json.loads(jout)["answer"]), (130, want))

    def test_a_module_that_calls_others_never_says_nothing_was_written(self):
        code, out, _ = self.command(Caller)
        self.assertEqual(code, 130)
        self.assertEqual(out.split("\n\n")[0].splitlines(), [
            common.INTERRUPTED_SENTENCE, common.REFUSED_UNKNOWN, common.READ_STATE_SENTENCE])

    def test_the_sentence_is_fixed(self):
        self.assertEqual(common.INTERRUPTED_SENTENCE,
                         "This run was interrupted (Ctrl-C); a command that was still "
                         "running may still take effect.")

    def test_outside_a_skill_main_prints_one_line(self):
        out, err = io.StringIO(), io.StringIO()

        def interrupted(*a, **kw):
            raise KeyboardInterrupt()
        old = common._main
        common._main = interrupted
        try:
            code = common.main("demo", "/x", ["tools-check"], out, err)
        finally:
            common._main = old
        self.assertEqual((code, out.getvalue(), err.getvalue()), (130, "", "demo: interrupted\n"))

    def test_ctrl_c_on_a_real_command_while_gcloud_runs(self):
        top = tempfile.mkdtemp(prefix="aleogr-int-")
        try:
            bins = os.path.join(top, "bin")
            os.makedirs(bins)
            with open(os.path.join(bins, "gcloud"), "w") as f:
                f.write(HANGING_GCLOUD)
            os.chmod(os.path.join(bins, "gcloud"), 0o755)
            mark = os.path.join(top, "mark")
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", MARK=mark,
                       PATH=bins + os.pathsep + "/usr/bin" + os.pathsep + "/bin")
            command = os.path.join(PLUGINS, "aleogr", "bin", "aleogr")
            p = subprocess.Popen([sys.executable, command, "tools-check", "command=gcloud"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env, cwd=top)
            try:
                for _ in range(200):
                    if os.path.exists(mark):
                        break
                    time.sleep(0.05)
                self.assertTrue(os.path.exists(mark), "gcloud was started")
                p.send_signal(signal.SIGINT)
                out, err = p.communicate(timeout=30)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.communicate()
            out, err = out.decode(), err.decode()
            self.assertEqual(p.returncode, 130)
            self.assertNotIn("Traceback", out + err)
            self.assertNotIn("KeyboardInterrupt", out + err)
            self.assertEqual(err.splitlines()[-1], "aleogr: tools-check: interrupted")
            self.assertEqual(len([l for l in err.splitlines() if not l.startswith("+ ")]), 1)
            self.assertEqual(out.splitlines()[0], common.INTERRUPTED_SENTENCE)
            self.assertEqual(block_of(out)["status"], "failed")
        finally:
            shutil.rmtree(top, ignore_errors=True)


class TestBlockLayout(unittest.TestCase):
    BLOCK = {"aleogr-result": 1, "status": "updated",
             "outputs": {"path": "p", "declaration": {"name": "demo", "repo": {
                 "topics": ["a"], "settings": {"wiki": False}}}, "changes": ["x"]},
             "pending": []}

    def test_default_is_unchanged(self):
        self.assertEqual(common.render_block(self.BLOCK), "\n".join([
            '{',
            '  "aleogr-result": 1,',
            '  "status": "updated",',
            '  "outputs": {',
            '    "path": "p",',
            '    "declaration": { "name": "demo", "repo": { "topics": ["a"], "settings": '
            '{ "wiki": false } } },',
            '    "changes": ["x"]',
            '  },',
            '  "pending": []',
            '}']))
        self.assertEqual(common.render_block(self.BLOCK, ("outputs",)),
                         common.render_block(self.BLOCK, {"outputs": ()}))

    def test_nested(self):
        self.assertEqual(common.render_block(
            self.BLOCK, {"outputs": {"declaration": ("repo",)}}), "\n".join([
                '{',
                '  "aleogr-result": 1,',
                '  "status": "updated",',
                '  "outputs": {',
                '    "path": "p",',
                '    "declaration": {',
                '      "name": "demo",',
                '      "repo": {',
                '        "topics": ["a"],',
                '        "settings": { "wiki": false }',
                '      }',
                '    },',
                '    "changes": ["x"]',
                '  },',
                '  "pending": []',
                '}']))

    def test_project_declare_matches_its_skill(self):
        """The block of project-declare is laid out as its SKILL.md's example."""
        skill_md = os.path.join(HERE, "golden", "project-declare.md")
        with open(skill_md, encoding="utf-8") as f:
            text = f.read()
        example = text.split("```aleogr-result\n", 1)[1].split("\n```", 1)[0]

        class Declare(object):
            FAMILY, PROVIDER, ACTION = "orchestrator", "aleogr", "project-declare"
            RESULT_MODE = "apply"
            BLOCK_EXPAND = {"outputs": {"declaration": ("repo",)}}

        ctx = common.Context("aleogr", "/x", "project-declare", Declare, "apply", {})
        block = json.loads(example)
        r = ctx.result(block["status"], block["outputs"],
                       cost={"fixed": False, "notes": "writes a local file only"})
        self.assertEqual(common.render_answer(r), "```aleogr-result\n" + example + "\n```\n")
        from helpers import load_skill
        self.assertEqual(load_skill("aleogr", "project-declare").BLOCK_EXPAND,
                         Declare.BLOCK_EXPAND)


# ---------------------------------------------------------------------------
# Stages 6.1a and 6.1b: the removals stay refused commands (a `failed` result, exit 70)
# for every skill but the one each belongs to. Their shapes are in test_writes.py.

P = "aleogr-dev-demo-ab12"
REMOVALS = {
    "cloudflare_record-remove": [
        "curl", "--disable", "--silent", "--show-error", "--max-time", "30", "--config", "-",
        "--request", "DELETE", "https://api.cloudflare.com/client/v4/zones/"
        "0123456789abcdef0123456789abcdef/dns_records/fedcba9876543210fedcba9876543210"],
    "gcp_address-remove": [
        "gcloud", "beta", "run", "domain-mappings", "delete", "--domain=demo-dev.example.dev",
        "--region=us-central1", "--project=" + P, "--quiet"],
    "gcp_access-remove": [
        "gcloud", "iap", "web", "remove-iam-policy-binding", "--resource-type=cloud-run",
        "--service=demo-web", "--region=us-central1", "--project=" + P,
        "--member=user:demo-user@example.com", "--role=roles/iap.httpsResourceAccessor",
        "--condition=None", "--quiet"],
    # Stage 6.1b: the first of the two removals of gcp_deploy-remove (MORE_REMOVALS).
    "gcp_deploy-remove": [
        "gcloud", "run", "services", "delete", "demo-web", "--region=us-central1",
        "--project=" + P, "--quiet"],
}
S = "aleogr-shared-zz99"
# Stage 6.1c-1: the first removal of each of its three skills (MORE_REMOVALS has the
# others).
REMOVALS.update({
    "gcp-cloud-sql_access-remove": [
        "gcloud", "projects", "remove-iam-policy-binding", S,
        "--member=serviceAccount:demo-old@%s.iam.gserviceaccount.com" % P,
        "--role=roles/cloudsql.client", "--condition=None", "--format=none"],
    "gcp-cloud-sql_database-remove": [
        "gcloud", "sql", "export", "sql", "aleogr-shared",
        "gs://%s-aleogr-copies/demo_dev/20261204T153000Z.sql.gz" % S, "--database=demo_dev",
        "--project=" + S],
    "gcp-artifact-registry_images-remove": [
        "gcloud", "artifacts", "packages", "delete", "old", "--repository=demo",
        "--location=us-central1", "--project=" + P, "--quiet"],
})
# Stage 6.1c-2: the first of the four secrets of github_variables-remove (MORE_REMOVALS
# has the three others), and the GCP project of gcp_environment-remove.
SECRET_PATH = "repos/example-org/example-repo/actions/secrets/"
REMOVALS.update({
    "github_variables-remove": ["gh", "api", "-i", "-X", "DELETE",
                                SECRET_PATH + "GCP_PROJECT_ID"],
    "gcp_environment-remove": ["gcloud", "projects", "delete", P, "--quiet"],
})
# The removals of a skill beyond its first: gcp_deploy-remove removes a service, then its
# account; gcp-cloud-sql_access-remove a role, then a user; gcp-cloud-sql_database-remove
# copies, then deletes.
MORE_REMOVALS = [
    ("gcp_deploy-remove", [
        "gcloud", "iam", "service-accounts", "delete",
        "demo-web@%s.iam.gserviceaccount.com" % P, "--project=" + P, "--quiet"]),
    ("gcp-cloud-sql_access-remove", [
        "gcloud", "sql", "users", "delete", "demo-old@%s.iam" % P, "--instance=aleogr-shared",
        "--project=" + S, "--quiet"]),
    ("gcp-cloud-sql_database-remove", [
        "gcloud", "sql", "databases", "delete", "demo_dev", "--instance=aleogr-shared",
        "--project=" + S, "--quiet"]),
] + [("github_variables-remove", ["gh", "api", "-i", "-X", "DELETE", SECRET_PATH + n])
     for n in ("GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT", "GCP_IMAGE_PATH",
               # Stage 6.3c: the four of hom, by the same shape (eight names, no other).
               "GCP_HOM_PROJECT_ID", "GCP_HOM_WIF_PROVIDER", "GCP_HOM_CI_ACCOUNT",
               "GCP_HOM_IMAGE_PATH")]
EVERY_REMOVAL = sorted(REMOVALS.items()) + MORE_REMOVALS
REASONS = {
    "cloudflare_record-remove": "curl DELETE",
    "gcp_address-remove": "gcloud ... delete",
    "gcp_access-remove": ("gcloud remove-iam-policy-binding of a member other than allUsers "
                          "or allAuthenticatedUsers"),
    "gcp_deploy-remove": "gcloud ... delete",
    "gcp-cloud-sql_access-remove": ("gcloud remove-iam-policy-binding of a member other than "
                                    "allUsers or allAuthenticatedUsers"),
    "gcp-cloud-sql_database-remove": "gcloud sql export",
    "gcp-artifact-registry_images-remove": "gcloud ... delete",
    "github_variables-remove": "gh api DELETE",
    "gcp_environment-remove": "gcloud ... delete",
}


def reason(own, argv):
    """Why always_refused refuses the removal `argv` of `own` for another skill."""
    if own == "gcp-cloud-sql_access-remove" and argv[1] == "sql":
        return "gcloud ... delete"
    if own == "gcp-cloud-sql_database-remove" and argv[2] == "databases":
        return "gcloud ... delete"
    return REASONS[own]


REMOVER = """
FAMILY, PROVIDER, ACTION = "demo", "demo", "remove"
DEFAULT_MODE = "plan"
WRITES = True
COMMAND = %r


def run(args, ctx):
    ctx.write(COMMAND)
    return ctx.result("removed", {})
"""


class TestTheRemovalsByAnotherSkill(unittest.TestCase):
    def test_always_refused_by_skill(self):
        self.assertEqual(sorted(REMOVALS), sorted(common.REMOVALS))
        skills = sorted(common.WRITE_SHAPES) + ["project-apply", "project-access",
                                                "project-declare", None]
        for own, argv in EVERY_REMOVAL:
            self.assertIsNone(common.always_refused(argv, own))
            for skill in skills:
                if skill == own:
                    continue
                with self.subTest(removal=own, skill=skill):
                    self.assertEqual(common.always_refused(argv, skill), reason(own, argv))
            self.assertEqual(common.always_refused(argv), reason(own, argv))
            # A read never passes a skill: the removal is no read of any command.
            for plugin in (None, "aleogr", "aleogr-cloud-gcp", "aleogr-dns-cloudflare"):
                self.assertIsNotNone(common.read_refusal(argv, plugin))

    def test_one_argument_more_is_refused_for_its_own_skill(self):
        for own, argv in EVERY_REMOVAL:
            for cmd in (argv + ["--all"], argv + ["x"], argv[:-1], argv[:-1] + [argv[-1] + "0"]):
                with self.subTest(removal=own, cmd=" ".join(cmd)):
                    self.assertEqual(common.always_refused(cmd, own), reason(own, argv))

    def run_as(self, skill, argv, plugin_name):
        """Run a stand-in module that writes `argv`, under the name `skill`, in a copy
        of the command named `plugin_name`: (exit code, answer, the provider commands
        that ran)."""
        top = tempfile.mkdtemp()
        try:
            root = os.path.join(top, plugin_name)
            os.makedirs(os.path.join(root, "bin"))
            os.makedirs(os.path.join(root, "scripts", "skills"))
            command = os.path.join(root, "bin", plugin_name)
            shutil.copy(os.path.join(PLUGINS, "aleogr", "bin", "aleogr"), command)
            shutil.copy(os.path.join(PLUGINS, "aleogr", "scripts", "aleogr_common.py"),
                        os.path.join(root, "scripts"))
            open(os.path.join(root, "scripts", "skills", "__init__.py"), "w").close()
            module = common.module_name(skill)
            with open(os.path.join(root, "scripts", "skills", module + ".py"), "w") as f:
                f.write(REMOVER % (argv,))
            with StandIns() as s:
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                           PATH=s.dir + os.pathsep + os.path.dirname(sys.executable))
                p = subprocess.run([sys.executable, command, skill, "mode=apply"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=env, cwd=top)
                return p.returncode, p.stdout.decode(), s.ran()
        finally:
            shutil.rmtree(top, ignore_errors=True)

    def test_a_removal_written_by_another_skill_ends_refused_and_runs_nothing(self):
        cases = [
            ("gcp_address-setup", "gcp_address-remove", "aleogr-cloud-gcp"),
            ("gcp_access-grant", "gcp_access-remove", "aleogr-cloud-gcp"),
            ("gcp_deploy-setup", "gcp_access-remove", "aleogr-cloud-gcp"),
            ("gcp_access-remove", "gcp_address-remove", "aleogr-cloud-gcp"),
            ("gcp_address-remove", "gcp_access-remove", "aleogr-cloud-gcp"),
            ("project-apply", "gcp_address-remove", "aleogr"),
            ("project-access", "gcp_access-remove", "aleogr"),
            ("gcp_deploy-setup", "gcp_deploy-remove", "aleogr-cloud-gcp"),
            ("gcp_deploy-describe", "gcp_deploy-remove", "aleogr-cloud-gcp"),
            ("gcp_address-remove", "gcp_deploy-remove", "aleogr-cloud-gcp"),
            ("gcp_deploy-remove", "gcp_address-remove", "aleogr-cloud-gcp"),
            ("gcp_deploy-remove", "gcp_access-remove", "aleogr-cloud-gcp"),
            ("project-apply", "gcp_deploy-remove", "aleogr"),
            # Stage 6.1c-1.
            ("gcp-cloud-sql_access-grant", "gcp-cloud-sql_access-remove",
             "aleogr-db-gcp-cloud-sql"),
            ("gcp-cloud-sql_database-remove", "gcp-cloud-sql_access-remove",
             "aleogr-db-gcp-cloud-sql"),
            ("gcp-cloud-sql_database-create", "gcp-cloud-sql_database-remove",
             "aleogr-db-gcp-cloud-sql"),
            ("gcp-cloud-sql_access-remove", "gcp-cloud-sql_database-remove",
             "aleogr-db-gcp-cloud-sql"),
            ("gcp-cloud-sql_copies-setup", "gcp-cloud-sql_database-remove",
             "aleogr-db-gcp-cloud-sql"),
            ("gcp-artifact-registry_cleanup-configure", "gcp-artifact-registry_images-remove",
             "aleogr-registry-gcp-artifact-registry"),
            ("gcp_deploy-remove", "gcp-artifact-registry_images-remove", "aleogr-cloud-gcp"),
            ("project-apply", "gcp-cloud-sql_database-remove", "aleogr"),
            ("project-apply", "gcp-cloud-sql_access-remove", "aleogr"),
            # Stage 6.1c-2.
            ("github_variables-set", "github_variables-remove", "aleogr-repo-github"),
            ("github_repo-configure", "github_variables-remove", "aleogr-repo-github"),
            ("gcp_environment-remove", "github_variables-remove", "aleogr-cloud-gcp"),
            ("project-apply", "github_variables-remove", "aleogr"),
            ("gcp_environment-create", "gcp_environment-remove", "aleogr-cloud-gcp"),
            ("gcp_deploy-remove", "gcp_environment-remove", "aleogr-cloud-gcp"),
            ("github_variables-remove", "gcp_environment-remove", "aleogr-repo-github"),
            ("project-apply", "gcp_environment-remove", "aleogr"),
            ("platform-apply", "gcp_environment-remove", "aleogr"),
        ]
        for skill, removal, plugin_name in cases:
            for own, argv in EVERY_REMOVAL:
                if own != removal:
                    continue
                with self.subTest(skill=skill, removal=" ".join(argv)):
                    code, answer, ran = self.run_as(skill, argv, plugin_name)
                    self.assertEqual(code, common.EXIT_SOFTWARE)
                    self.assertIn('"status": "failed"', answer)
                    self.assertEqual(ran, [])

    def test_its_own_skill_runs_it(self):
        for skill, argv in EVERY_REMOVAL:
            if skill == "cloudflare_record-remove":
                continue
            with self.subTest(skill=skill, argv=" ".join(argv)):
                code, answer, ran = self.run_as(skill, argv, "aleogr-cloud-gcp")
                self.assertEqual(code, common.EXIT_OK)
                self.assertIn('"status": "removed"', answer)
                self.assertEqual(len(ran), 1)
                self.assertTrue(ran[0].endswith(" ".join(argv[1:])))

    def test_the_ci_account_and_an_account_of_another_project_stay_refused(self):
        account = MORE_REMOVALS[0][1]
        for cmd in (account[:4] + ["demo-ci@%s.iam.gserviceaccount.com" % P] + account[5:],
                    account[:4] + ["demo-web@demo-shared-1.iam.gserviceaccount.com"]
                    + account[5:],
                    account[:5] + ["--project=demo-shared-1"] + account[6:]):
            with self.subTest(cmd=" ".join(cmd)):
                self.assertEqual(common.always_refused(cmd, "gcp_deploy-remove"),
                                 "gcloud ... delete")
                code, answer, ran = self.run_as("gcp_deploy-remove", cmd, "aleogr-cloud-gcp")
                self.assertEqual(code, common.EXIT_SOFTWARE)
                self.assertEqual(ran, [])

    def test_a_fifth_secret_and_the_shared_project_stay_refused(self):
        """Stage 6.1c-2: for their own skill too, and nothing runs."""
        secret = REMOVALS["github_variables-remove"]
        project = REMOVALS["gcp_environment-remove"]
        cases = [("github_variables-remove", "gh api DELETE", cmd) for cmd in (
            secret[:5] + [SECRET_PATH + "OTHER_TOKEN"],
            # Stage 6.3c: a ninth name, beside the eight of dev and hom.
            secret[:5] + [SECRET_PATH + "GCP_PRD_PROJECT_ID"],
            secret[:5] + [SECRET_PATH + "GCP_HOM_REGION"],
            secret[:5] + ["repos/example-org/example-repo/actions/variables/"
                          "GCP_HOM_PROJECT_ID"],
            secret[:5] + ["repos/example-org/example-repo/actions/variables/GCP_PROJECT_ID"],
            secret[:5] + ["repos/example-org/example-repo"])]
        cases.append(("github_variables-remove", "gh ... delete",
                      ["gh", "secret", "delete", "GCP_PROJECT_ID", "--repo",
                       "example-org/example-repo"]))
        cases += [("gcp_environment-remove", "gcloud ... delete", cmd) for cmd in (
            project[:3] + [S] + project[4:], project[:3] + ["demo-shared-1"] + project[4:],
            project[:4], project + ["--format=json"])]
        for skill, why, cmd in cases:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertEqual(common.always_refused(cmd, skill), why)
                code, answer, ran = self.run_as(skill, cmd, "aleogr-cloud-gcp")
                self.assertEqual(code, common.EXIT_SOFTWARE)
                self.assertEqual(ran, [])


# ---------------------------------------------------------------------------
# Stage 6.2a: the three guarded reads of the db plugin's command (GUARDED_READS): the
# two SQL reads of the Data API and the list of the administrator's keys. Looked at
# before the general refusals, for that command only; everywhere else they are refused
# as `execute-sql`, `--impersonate-service-account` and `keys` always are.

DB_COMMAND = "aleogr-db-gcp-cloud-sql"
ADMIN = "aleogr-shared-sql-admin@%s.iam.gserviceaccount.com" % S
OTHER_SHARED = "aleogr-shared-yy88"
READ_DATABASES = common.sql_read_command(S, "aleogr-shared", "postgres",
                                         common.SQL_READ_DATABASES)
READ_SCHEMA = common.sql_read_command(S, "aleogr-shared", "demo_dev", common.SQL_READ_SCHEMA)
KEYS_LIST = ["gcloud", "iam", "service-accounts", "keys", "list", "--iam-account=" + ADMIN,
             "--managed-by=user", "--project=" + S, "--format=json"]
GUARDED = [READ_DATABASES, READ_SCHEMA, KEYS_LIST]
SQL_REFUSED = "gcloud sql instances execute-sql"
KEYS_REFUSED = "gcloud iam service-accounts keys"
OTHER_COMMANDS = ("aleogr", "aleogr-cloud-gcp", "aleogr-dns-cloudflare",
                  "aleogr-registry-gcp-artifact-registry", "aleogr-repo-github",
                  "aleogr-stack-go")
SQL_SKILLS = ("gcp-cloud-sql_admin-setup", "gcp-cloud-sql_database-create",
              "gcp-cloud-sql_access-grant", "gcp-cloud-sql_access-remove")


def with_sql(argv, text):
    """The SQL read `argv` with another text."""
    return argv[:-1] + ["--sql=" + text]


def sql_neighbours(argv):
    """The SQL read `argv` in every shape that is not it, each with its name."""
    text = argv[-1][len("--sql="):]
    project, database, account, fmt, sql = argv[5:10]
    return [
        ("one character more", with_sql(argv, text + " ")),
        ("one character more, a letter", with_sql(argv, text + "x")),
        ("one character less", with_sql(argv, text[:-1])),
        ("a second statement", with_sql(argv, text + "; DROP TABLE demo")),
        ("a final semicolon", with_sql(argv, text + ";")),
        ("a statement before", with_sql(argv, "SELECT 1; " + text)),
        ("a text read from a file", with_sql(argv, "@" + text)),
        ("a file", with_sql(argv, "@statements.sql")),
        ("a line more", with_sql(argv, text + "\nDROP TABLE demo")),
        ("another case", with_sql(argv, text.lower())),
        ("an empty text", with_sql(argv, "")),
        ("a write", with_sql(argv, 'REVOKE ALL ON DATABASE "demo_dev" FROM PUBLIC')),
        ("template1", argv[:6] + ["--database=template1"] + argv[7:]),
        ("no database", argv[:6] + argv[7:]),
        ("another account's id",
         argv[:7] + ["--impersonate-service-account=aleogr-shared-sql-switch@%s"
                     ".iam.gserviceaccount.com" % S] + argv[8:]),
        ("a component's account",
         argv[:7] + ["--impersonate-service-account=demo-web@%s.iam.gserviceaccount.com" % S]
         + argv[8:]),
        ("an account of another project than --project",
         argv[:7] + ["--impersonate-service-account=aleogr-shared-sql-admin@%s"
                     ".iam.gserviceaccount.com" % OTHER_SHARED] + argv[8:]),
        ("another project than the account's",
         argv[:5] + ["--project=" + OTHER_SHARED] + argv[6:]),
        ("a person", argv[:7] + ["--impersonate-service-account=demo-user@example.com"]
         + argv[8:]),
        ("no impersonation", argv[:7] + argv[8:]),
        ("a built-in user", argv[:9] + ["--user=postgres"] + argv[9:]),
        ("a built-in user, last", argv + ["--user=postgres"]),
        ("a built-in user for the account", argv[:7] + ["--user=postgres"] + argv[8:]),
        ("no format", argv[:8] + argv[9:]),
        ("another format", argv[:8] + ["--format=yaml"] + argv[9:]),
        ("a release track", argv[:1] + ["beta"] + argv[1:]),
        ("alpha", argv[:1] + ["alpha"] + argv[1:]),
        ("the text before the database", argv[:6] + [sql, account, fmt, database]),
        ("the project last", argv[:5] + [database, account, fmt, sql, project]),
        ("the account before the database", argv[:6] + [account, database, fmt, sql]),
        ("the format last", argv[:8] + [sql, fmt]),
        ("--sql twice", argv + [sql]),
        ("--sql twice, another text last", argv + ["--sql=SELECT 1"]),
        ("--sql twice, another text first", argv[:9] + ["--sql=SELECT 1", sql]),
        ("the flag apart from its value", argv[:9] + ["--sql", text]),
        ("the database apart from its value",
         argv[:6] + ["--database", database.split("=", 1)[1]] + argv[7:]),
        ("a row limit", argv + ["--row-limit=1"]),
        ("a partial result", argv + ["--partial-result-mode=ALLOW_PARTIAL_RESULT"]),
        ("a word more", argv + ["x"]),
        ("another instance word", argv[:4] + ["aleogr-shared", "other"] + argv[5:]),
        ("no instance", argv[:4] + argv[5:]),
        ("a flag before the command", argv[:1] + [project] + argv[1:5] + argv[6:]),
        ("another verb", argv[:3] + ["patch"] + argv[4:]),
    ]


class TestTheGuardedReads(unittest.TestCase):
    def test_the_three_shapes_are_the_db_command_s_only(self):
        self.assertEqual(list(common.GUARDED_READS), [DB_COMMAND])
        self.assertEqual(list(common.GUARDED_READS[DB_COMMAND]), ["gcloud"])
        self.assertEqual(len(common.GUARDED_READS[DB_COMMAND]["gcloud"]), 3)

    def test_each_read_passes_for_the_db_command(self):
        for cmd in GUARDED:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNone(common.read_refusal(cmd, DB_COMMAND))
                self.assertIsNone(common.read_use_refusal(cmd, DB_COMMAND))
                self.assertTrue(common.is_read(cmd, DB_COMMAND))

    def test_refused_in_every_other_command_and_with_none(self):
        for cmd, why in ((READ_DATABASES, SQL_REFUSED), (READ_SCHEMA, SQL_REFUSED),
                         (KEYS_LIST, KEYS_REFUSED)):
            for plugin in OTHER_COMMANDS + (None, "", "aleogr-db", DB_COMMAND + "-x"):
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertEqual(common.read_refusal(cmd, plugin), why)
            self.assertEqual(common.read_refusal(cmd), why)

    def test_refused_by_the_writing_runner_of_every_skill(self):
        skills = sorted(common.WRITE_SHAPES) + ["project-apply", "platform-apply",
                                                "gcp-cloud-sql_database-describe", None]
        self.assertIn("gcp-cloud-sql_admin-setup", skills)
        for cmd, why in ((READ_DATABASES, SQL_REFUSED), (READ_SCHEMA, SQL_REFUSED),
                         (KEYS_LIST, KEYS_REFUSED)):
            self.assertEqual(common.always_refused(cmd), why)
            for skill in skills:
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertEqual(common.always_refused(cmd, skill), why)
                    self.assertEqual(common.write_refusal(
                        skill, cmd, root=os.path.join(PLUGINS, DB_COMMAND),
                        plugin=DB_COMMAND), why)

    def test_each_sql_read_in_another_shape_is_refused(self):
        for argv in (READ_DATABASES, READ_SCHEMA):
            names = [n for n, _cmd in sql_neighbours(argv)]
            self.assertEqual(len(names), len(set(names)))
            for name, cmd in sql_neighbours(argv):
                with self.subTest(read=argv[6], what=name):
                    self.assertNotEqual(cmd, argv)
                    for plugin in (DB_COMMAND, None, "aleogr"):
                        self.assertIsNotNone(common.read_refusal(cmd, plugin))
                    self.assertIsNotNone(common.always_refused(cmd))

    def test_the_two_texts_swapped_between_their_databases(self):
        swapped = [with_sql(READ_DATABASES, common.SQL_READ_SCHEMA),
                   with_sql(READ_SCHEMA, common.SQL_READ_DATABASES)]
        # The second read is never of the system database, the first never of a project's.
        swapped.append(READ_SCHEMA[:6] + ["--database=postgres"] + READ_SCHEMA[7:])
        self.assertEqual(swapped[0], swapped[2])
        swapped.append(READ_DATABASES[:6] + ["--database=demo_dev"] + READ_DATABASES[7:])
        for cmd in swapped:
            with self.subTest(cmd=" ".join(cmd[6:])):
                self.assertEqual(common.read_refusal(cmd, DB_COMMAND), SQL_REFUSED)

    def test_the_database_of_the_second_read_is_a_project_s(self):
        for name in ("demo_dev", "demo_hom", "demo_prd", "my_demo_dev", "a_dev"):
            cmd = READ_SCHEMA[:6] + ["--database=" + name] + READ_SCHEMA[7:]
            self.assertIsNone(common.read_refusal(cmd, DB_COMMAND), name)
        for name in ("postgres", "template0", "template1", "cloudsqladmin", "demo", "Demo_dev",
                     "demo-dev", "demo_dev;x", 'demo_dev"', "demo_dev x", "_dev", ""):
            cmd = READ_SCHEMA[:6] + ["--database=" + name] + READ_SCHEMA[7:]
            with self.subTest(name=name):
                self.assertEqual(common.read_refusal(cmd, DB_COMMAND), SQL_REFUSED)

    def test_execute_sql_with_any_other_text_is_refused_for_every_sql_skill(self):
        # Stage 6.2b: four of these are now the guarded writes of one skill each, in one
        # database each (GUARDED_WRITES); everywhere else they are refused as before.
        texts = ["SELECT 1", 'REVOKE ALL ON DATABASE "demo_dev" FROM PUBLIC',
                 'GRANT CONNECT, TEMPORARY ON DATABASE "demo_dev" TO "demo-web@%s.iam"' % P,
                 'GRANT CREATE ON SCHEMA public TO "demo-web@%s.iam"' % P,
                 'REVOKE ALL ON SCHEMA public FROM "demo-web@%s.iam"' % P,
                 "DROP DATABASE demo_dev", "@statements.sql",
                 common.SQL_READ_DATABASES + "; SELECT 1"]
        root = os.path.join(PLUGINS, DB_COMMAND)
        accepted = {
            ("gcp-cloud-sql_database-create", texts[1], "--database=postgres"),
            ("gcp-cloud-sql_access-grant", texts[2], "--database=postgres"),
            ("gcp-cloud-sql_access-grant", texts[3], "--database=demo_dev"),
            ("gcp-cloud-sql_access-remove", texts[4], "--database=demo_dev"),
        }
        for skill in SQL_SKILLS:
            self.assertIn(skill, common.WRITE_SHAPES)
            for text in texts:
                for base in (READ_DATABASES, READ_SCHEMA):
                    cmd = with_sql(base, text)
                    with self.subTest(skill=skill, text=text, database=base[6]):
                        own = (skill, text, base[6]) in accepted
                        self.assertEqual(common.write_refusal(skill, cmd, root=root,
                                                              plugin=DB_COMMAND),
                                         None if own else SQL_REFUSED)
                        self.assertEqual(common.always_refused(cmd, skill), SQL_REFUSED)
                        self.assertEqual(common.read_refusal(cmd, DB_COMMAND), SQL_REFUSED)
            # And the two reads themselves are no write of it.
            for cmd in (READ_DATABASES, READ_SCHEMA):
                self.assertEqual(common.write_refusal(skill, cmd, root=root,
                                                      plugin=DB_COMMAND), SQL_REFUSED)

    def test_execute_sql_is_refused_wherever_the_word_is(self):
        for cmd in (["gcloud", "sql", "instances", "execute-sql"],
                    ["gcloud", "sql", "instances", "execute-sql", "aleogr-shared",
                     "--sql=SELECT 1"],
                    ["gcloud", "beta", "sql", "instances", "execute-sql", "aleogr-shared"],
                    ["gcloud", "alpha", "beta", "sql", "instances", "execute-sql", "x"],
                    ["gcloud", "sql", "instances", "--project=" + S, "execute-sql", "x"],
                    ["gcloud", "sql", "--project", S, "instances", "execute-sql"]):
            with self.subTest(cmd=" ".join(cmd)):
                self.assertEqual(common.always_refused(cmd), SQL_REFUSED)
                for plugin in (None, DB_COMMAND):
                    self.assertEqual(common.read_refusal(cmd, plugin), SQL_REFUSED)
        # Nor is it reached by flags written before it with their values apart.
        far = ["gcloud", "sql", "--project", "p", "--format", "json", "--database", "d",
               "instances", "execute-sql", "i", "--sql", "SELECT 1"]
        self.assertEqual(common.always_refused(far), SQL_REFUSED)
        for skill in ("gcp-cloud-sql_admin-setup", "gcp-cloud-sql_database-describe"):
            self.assertEqual(common.always_refused(far, skill), SQL_REFUSED)
        for plugin in (None, DB_COMMAND):
            self.assertEqual(common.read_refusal(far, plugin), SQL_REFUSED)
        # A name that only holds the word is not the command.
        self.assertIsNone(common.read_refusal(
            ["gcloud", "sql", "instances", "describe", "execute-sql-1", "--project=" + S,
             "--format=json"]))

    def test_the_keys_of_the_administrator_only(self):
        k = KEYS_LIST
        refused = [
            k[:5] + ["--iam-account=demo-web@%s.iam.gserviceaccount.com" % S] + k[6:],
            k[:5] + ["--iam-account=aleogr-shared-sql-switch@%s.iam.gserviceaccount.com" % S]
            + k[6:],
            k[:5] + ["--iam-account=aleogr-shared-sql-admin@%s.iam.gserviceaccount.com"
                     % OTHER_SHARED] + k[6:],
            k[:7] + ["--project=" + OTHER_SHARED] + k[8:],
            k[:6] + k[7:],  # without --managed-by=user
            k[:6] + ["--managed-by=system"] + k[7:], k[:6] + ["--managed-by=any"] + k[7:],
            k[:-1], k[:-1] + ["--format=yaml"], k + ["--limit=1"], k[:7] + k[8:],
            k[:5] + [k[6], k[5]] + k[7:], k[:1] + ["beta"] + k[1:],
            k[:5] + ["--iam-account", ADMIN] + k[6:],
            ["gcloud", "iam", "service-accounts", "keys", "create", "key.json"] + k[5:],
            ["gcloud", "iam", "service-accounts", "keys", "create", "key.json",
             "--iam-account=" + ADMIN],
            ["gcloud", "iam", "service-accounts", "keys", "delete", "0123abcd"] + k[5:],
            ["gcloud", "iam", "service-accounts", "keys", "get-public-key", "0123abcd"]
            + k[5:],
            ["gcloud", "iam", "service-accounts", "keys", "upload", "key.pem"] + k[5:],
            ["gcloud", "iam", "service-accounts", "keys", "disable", "0123abcd"] + k[5:],
        ]
        skills = sorted(common.WRITE_SHAPES) + [None]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                for plugin in (DB_COMMAND, None) + OTHER_COMMANDS:
                    self.assertIsNotNone(common.read_refusal(cmd, plugin))
                for skill in skills:
                    self.assertIsNotNone(common.always_refused(cmd, skill))
                    self.assertIsNotNone(common.write_refusal(skill, cmd, plugin=DB_COMMAND))

    def test_impersonation_stays_refused_for_everything_else(self):
        flag = "--impersonate-service-account=" + ADMIN
        for cmd in (
                ["gcloud", "sql", "instances", "describe", "aleogr-shared", "--project=" + S,
                 flag, "--format=json"],
                ["gcloud", "sql", "users", "list", "--instance=aleogr-shared",
                 "--project=" + S, flag, "--format=json"],
                ["gcloud", "projects", "get-iam-policy", S, flag, "--format=json"],
                ["gcloud", "sql", "databases", "delete", "demo_dev", "--instance=aleogr-shared",
                 "--project=" + S, flag, "--quiet"],
                ["gcloud", "auth", "print-access-token", flag],
                KEYS_LIST + [flag]):
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(common.read_refusal(cmd, DB_COMMAND))
                self.assertIsNotNone(common.always_refused(cmd))

    def test_nothing_else_of_the_function_changed(self):
        # A read of every command is still one, and a secret is still no read here.
        read = ["gcloud", "sql", "users", "list", "--instance=aleogr-shared",
                "--project=" + S, "--format=json"]
        for plugin in (None, DB_COMMAND, "aleogr"):
            self.assertIsNone(common.read_refusal(read, plugin))
        secret = ["gcloud", "secrets", "versions", "access", "latest", "--secret=demo-key",
                  "--project=" + S]
        self.assertIsNotNone(common.read_refusal(secret, DB_COMMAND))
        self.assertIsNone(common.read_refusal(secret, "aleogr-dns-cloudflare"))
        self.assertEqual(common.read_refusal([], DB_COMMAND), "empty command")
        self.assertIsNotNone(common.read_refusal(["curl", "https://example.com"], DB_COMMAND))

    def test_a_read_written_by_a_module_runs_only_in_the_db_command(self):
        """End to end: a stand-in module reads the first SQL read through ctx.read. In
        the db plugin's command it runs; in another command the run ends refused and
        nothing runs."""
        module = ('FAMILY, PROVIDER, ACTION = "demo", "demo", "read"\n'
                  "COMMAND = %r\n\n\n"
                  "def run(args, ctx):\n"
                  "    ctx.read(COMMAND)\n"
                  '    return ctx.result("unchanged", {})\n' % (READ_DATABASES,))
        for plugin_name, runs in ((DB_COMMAND, True), ("aleogr-cloud-gcp", False)):
            top = tempfile.mkdtemp()
            try:
                root = os.path.join(top, plugin_name)
                os.makedirs(os.path.join(root, "bin"))
                os.makedirs(os.path.join(root, "scripts", "skills"))
                command = os.path.join(root, "bin", plugin_name)
                shutil.copy(os.path.join(PLUGINS, "aleogr", "bin", "aleogr"), command)
                shutil.copy(os.path.join(PLUGINS, "aleogr", "scripts", "aleogr_common.py"),
                            os.path.join(root, "scripts"))
                open(os.path.join(root, "scripts", "skills", "__init__.py"), "w").close()
                with open(os.path.join(root, "scripts", "skills",
                                       "gcp_cloud_sql_database_describe.py"), "w") as f:
                    f.write(module)
                with StandIns() as s:
                    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                               PATH=s.dir + os.pathsep + os.path.dirname(sys.executable))
                    p = subprocess.run(
                        [sys.executable, command, "gcp-cloud-sql_database-describe"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=env, cwd=top)
                    ran = s.ran()
                with self.subTest(plugin=plugin_name):
                    if runs:
                        self.assertEqual(p.returncode, 0, p.stderr.decode())
                        self.assertEqual(len(ran), 1)
                        self.assertIn("execute-sql", ran[0])
                    else:
                        self.assertEqual(p.returncode, common.EXIT_SOFTWARE)
                        self.assertEqual(ran, [])
            finally:
                shutil.rmtree(top, ignore_errors=True)


# ---------------------------------------------------------------------------
# Stage 6.2b: the five SQL writes (GUARDED_WRITES), each in one exact shape, for its one
# skill and through the writing runner only. Everywhere else they are refused as
# `execute-sql` always is.

W_DB = "pilot_dev"
W_USER = "pilot-web@aleogr-dev-pilot-ab12.iam"
CLOSE = common.sql_write_command(S, "aleogr-shared", "postgres", common.sql_close_text(W_DB))
GRANT_DATABASE = common.sql_write_command(S, "aleogr-shared", "postgres",
                                          common.sql_grant_database_text(W_DB, W_USER))
GRANT_SCHEMA = common.sql_write_command(S, "aleogr-shared", W_DB,
                                        common.sql_grant_schema_text(W_USER))
REVOKE_DATABASE = common.sql_write_command(S, "aleogr-shared", "postgres",
                                           common.sql_revoke_database_text(W_DB, W_USER))
REVOKE_SCHEMA = common.sql_write_command(S, "aleogr-shared", W_DB,
                                         common.sql_revoke_schema_text(W_USER))
SQL_WRITES = [
    ("gcp-cloud-sql_database-create", CLOSE),
    ("gcp-cloud-sql_access-grant", GRANT_DATABASE),
    ("gcp-cloud-sql_access-grant", GRANT_SCHEMA),
    ("gcp-cloud-sql_access-remove", REVOKE_DATABASE),
    ("gcp-cloud-sql_access-remove", REVOKE_SCHEMA),
]
DB_ROOT = os.path.join(PLUGINS, DB_COMMAND)


def sql_write_refusal(skill, cmd):
    return common.write_refusal(skill, cmd, root=DB_ROOT, plugin=DB_COMMAND)


def write_neighbours(argv):
    """The SQL write `argv` in shapes that are not it, each with its name."""
    text = argv[-1][len("--sql="):]
    project, database, account, fmt, sql = argv[5:10]
    on_system = database == "--database=postgres"
    return [
        ("one character more", with_sql(argv, text + " ")),
        ("one character more, a letter", with_sql(argv, text + "x")),
        ("one character less", with_sql(argv, text[:-1])),
        ("a second statement", with_sql(argv, text + "; DROP DATABASE pilot_dev")),
        ("a final semicolon", with_sql(argv, text + ";")),
        ("a statement before", with_sql(argv, "SELECT 1; " + text)),
        ("a text read from a file", with_sql(argv, "@" + text)),
        ("a file", with_sql(argv, "@statements.sql")),
        ("a line more", with_sql(argv, text + "\nDROP DATABASE pilot_dev")),
        ("another case", with_sql(argv, text.lower())),
        ("--sql twice", argv + [sql]),
        ("--sql twice, another text last", argv + ["--sql=SELECT 1"]),
        ("--sql twice, another text first", argv[:9] + ["--sql=SELECT 1", sql]),
        ("the flag apart from its value", argv[:9] + ["--sql", text]),
        ("the text before the database", argv[:6] + [sql, account, fmt, database]),
        ("the project last", argv[:5] + [database, account, fmt, sql, project]),
        ("the account before the database", argv[:6] + [account, database, fmt, sql]),
        ("the format last", argv[:8] + [sql, fmt]),
        ("beta first", argv[:1] + ["beta"] + argv[1:]),
        ("alpha first", argv[:1] + ["alpha"] + argv[1:]),
        ("a built-in user", argv[:9] + ["--user=postgres"] + argv[9:]),
        ("a built-in user, last", argv + ["--user=postgres"]),
        ("a built-in user for the account", argv[:7] + ["--user=postgres"] + argv[8:]),
        ("another account's id",
         argv[:7] + ["--impersonate-service-account=aleogr-shared-sql-switch@%s"
                     ".iam.gserviceaccount.com" % S] + argv[8:]),
        ("a component's account",
         argv[:7] + ["--impersonate-service-account=pilot-web@aleogr-dev-pilot-ab12"
                     ".iam.gserviceaccount.com"] + argv[8:]),
        ("an account of another project than --project",
         argv[:7] + ["--impersonate-service-account=aleogr-shared-sql-admin@%s"
                     ".iam.gserviceaccount.com" % OTHER_SHARED] + argv[8:]),
        ("another project than the account's",
         argv[:5] + ["--project=" + OTHER_SHARED] + argv[6:]),
        ("no impersonation", argv[:7] + argv[8:]),
        ("no format", argv[:8] + argv[9:]),
        ("another format", argv[:8] + ["--format=yaml"] + argv[9:]),
        ("no database", argv[:6] + argv[7:]),
        ("the database apart from its value",
         argv[:6] + ["--database", database.split("=", 1)[1]] + argv[7:]),
        ("another database for the text",
         argv[:6] + ["--database=" + ("pilot_dev" if on_system else "postgres")] + argv[7:]),
        ("template1", argv[:6] + ["--database=template1"] + argv[7:]),
        ("a row limit", argv + ["--row-limit=1"]),
        ("a word more", argv + ["x"]),
        ("no instance", argv[:4] + argv[5:]),
        ("a flag before the command", argv[:1] + [project] + argv[1:5] + argv[6:]),
        ("another verb", argv[:3] + ["patch"] + argv[4:]),
    ]


class TestTheGuardedWrites(unittest.TestCase):
    def test_the_five_shapes_are_three_skills_only(self):
        self.assertEqual(sorted(common.GUARDED_WRITES),
                         ["gcp-cloud-sql_access-grant", "gcp-cloud-sql_access-remove",
                          "gcp-cloud-sql_database-create"])
        self.assertEqual([len(common.GUARDED_WRITES[s]) for s in sorted(common.GUARDED_WRITES)],
                         [2, 2, 1])
        # They are not in WRITE_SHAPES: that one has no `execute-sql`.
        for skill, shapes in common.WRITE_SHAPES.items():
            for shape in shapes:
                self.assertNotIn("execute-sql", [x for x in (
                    shape.items if isinstance(shape, common._Shape) else shape)
                    if isinstance(x, str)], skill)

    def test_each_write_passes_for_its_skill(self):
        for skill, cmd in SQL_WRITES:
            with self.subTest(skill=skill, cmd=cmd[-1]):
                self.assertIsNone(sql_write_refusal(skill, cmd))
                self.assertIsNone(common.write_refusal(skill, cmd))
                self.assertTrue(common.is_write_allowed(skill, cmd))

    def test_each_write_is_refused_everywhere_else(self):
        skills = sorted(set(common.WRITE_SHAPES) | set(common.GUARDED_WRITES)) + [
            "project-apply", "platform-apply", "gcp-cloud-sql_database-describe", None, ""]
        for skill, cmd in SQL_WRITES:
            for other in skills:
                if other == skill:
                    continue
                with self.subTest(skill=other, cmd=cmd[-1]):
                    self.assertEqual(sql_write_refusal(other, cmd), SQL_REFUSED)
            self.assertEqual(common.always_refused(cmd), SQL_REFUSED)
            self.assertEqual(common.always_refused(cmd, skill), SQL_REFUSED)
            for plugin in (DB_COMMAND, None) + OTHER_COMMANDS:
                self.assertEqual(common.read_refusal(cmd, plugin), SQL_REFUSED)
                self.assertIsNotNone(common.read_use_refusal(cmd, plugin))

    def test_each_write_in_another_shape_is_refused(self):
        for skill, argv in SQL_WRITES:
            names = [n for n, _cmd in write_neighbours(argv)]
            self.assertEqual(len(names), len(set(names)))
            for name, cmd in write_neighbours(argv):
                with self.subTest(skill=skill, text=argv[-1], what=name):
                    self.assertNotEqual(cmd, argv)
                    for any_skill in sorted(common.GUARDED_WRITES) + [None]:
                        self.assertIsNotNone(sql_write_refusal(any_skill, cmd))
                    self.assertIsNotNone(common.always_refused(cmd, skill))
                    self.assertIsNotNone(common.read_refusal(cmd, DB_COMMAND))

    def test_the_database_s_statements_in_postgres_and_the_schema_s_in_the_database(self):
        moved = [
            ("gcp-cloud-sql_database-create", CLOSE[:6] + ["--database=pilot_dev"] + CLOSE[7:]),
            ("gcp-cloud-sql_access-grant",
             GRANT_DATABASE[:6] + ["--database=pilot_dev"] + GRANT_DATABASE[7:]),
            ("gcp-cloud-sql_access-grant",
             GRANT_SCHEMA[:6] + ["--database=postgres"] + GRANT_SCHEMA[7:]),
            ("gcp-cloud-sql_access-remove",
             REVOKE_DATABASE[:6] + ["--database=pilot_dev"] + REVOKE_DATABASE[7:]),
            ("gcp-cloud-sql_access-remove",
             REVOKE_SCHEMA[:6] + ["--database=postgres"] + REVOKE_SCHEMA[7:]),
        ]
        for skill, cmd in moved:
            with self.subTest(skill=skill, cmd=cmd[6]):
                self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)

    def test_the_names(self):
        bad_dbs = ['pilot"_dev', "pilot _dev", "Pilot_dev", "pilot_DEV", "pilot_test",
                   "pilot", "postgres", "template1", "_dev", "pilot_dev x", ""]
        bad_users = [
            'pilot-web"@aleogr-dev-pilot-ab12.iam', "pilot-web @aleogr-dev-pilot-ab12.iam",
            "Pilot-web@aleogr-dev-pilot-ab12.iam", "pilot-web@aleogr-dev-pilot-AB12.iam",
            # a user of another project, of another environment, of a project whose name
            # only begins the same
            "other-admin@aleogr-dev-other-abcd.iam", "pilot-web@aleogr-hom-pilot-ab12.iam",
            "pilot-web@aleogr-prd-pilot-ab12.iam", "pilot-x-web@aleogr-dev-pilot-x-ab12.iam",
            "pilot-web@aleogr-dev-pilot-x-ab12.iam",
            # the platform's two accounts, in the shared project or written as a project's
            "aleogr-shared-sql-admin@%s.iam" % S, "aleogr-shared-sql-switch@%s.iam" % S,
            "aleogr-shared-sql-admin@aleogr-dev-pilot-ab12.iam",
            # a user of a project's id that is not a component's
            "other-web@aleogr-dev-pilot-ab12.iam", "postgres", "PUBLIC", "cloudsqlsuperuser",
            "pilot-web@aleogr-dev-pilot-ab12.iam.gserviceaccount.com",
            "pilot-web@aleogr-shared-zz99.iam", "pilot-web@example.com", "",
        ]
        builders = [
            ("gcp-cloud-sql_database-create", "postgres",
             lambda db, user: common.sql_close_text(db)),
            ("gcp-cloud-sql_access-grant", "postgres", common.sql_grant_database_text),
            ("gcp-cloud-sql_access-grant", None,
             lambda db, user: common.sql_grant_schema_text(user)),
            ("gcp-cloud-sql_access-remove", "postgres", common.sql_revoke_database_text),
            ("gcp-cloud-sql_access-remove", None,
             lambda db, user: common.sql_revoke_schema_text(user)),
        ]
        for skill, runs_in, build in builders:
            # The good names pass, on every environment.
            for env in ("dev", "hom", "prd"):
                db, user = "pilot_" + env, "pilot-web@aleogr-%s-pilot-ab12.iam" % env
                cmd = common.sql_write_command(S, "aleogr-shared", runs_in or db,
                                               build(db, user))
                self.assertIsNone(sql_write_refusal(skill, cmd), cmd[-1])
            # A project's `-` is `_` in its database.
            cmd = common.sql_write_command(
                S, "aleogr-shared", runs_in or "my_app_dev",
                build("my_app_dev", "my-app-api@aleogr-dev-my-app-zz00.iam"))
            self.assertIsNone(sql_write_refusal(skill, cmd), cmd[-1])
            for db in bad_dbs:
                cmd = common.sql_write_command(S, "aleogr-shared", runs_in or db,
                                               build(db, W_USER))
                with self.subTest(skill=skill, db=db):
                    self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)
            if build(W_DB, "x") == build(W_DB, "y"):
                continue
            for user in bad_users:
                cmd = common.sql_write_command(S, "aleogr-shared", runs_in or W_DB,
                                               build(W_DB, user))
                with self.subTest(skill=skill, user=user):
                    self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)

    def test_a_platform_account_is_refused_even_as_a_component_s(self):
        # A project named `aleogr`: the administrator's and the switch's ids would start
        # with `aleogr-`; they are still not a component's user.
        for local in common.SQL_PLATFORM_IDS:
            user = "%s@aleogr-dev-aleogr-ab12.iam" % local
            for skill, runs_in, text in (
                    ("gcp-cloud-sql_access-grant", "postgres",
                     common.sql_grant_database_text("aleogr_dev", user)),
                    ("gcp-cloud-sql_access-grant", "aleogr_dev",
                     common.sql_grant_schema_text(user)),
                    ("gcp-cloud-sql_access-remove", "postgres",
                     common.sql_revoke_database_text("aleogr_dev", user)),
                    ("gcp-cloud-sql_access-remove", "aleogr_dev",
                     common.sql_revoke_schema_text(user))):
                cmd = common.sql_write_command(S, "aleogr-shared", runs_in, text)
                with self.subTest(skill=skill, text=text):
                    self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)
        user = "aleogr-web@aleogr-dev-aleogr-ab12.iam"
        cmd = common.sql_write_command(S, "aleogr-shared", "aleogr_dev",
                                       common.sql_grant_schema_text(user))
        self.assertIsNone(sql_write_refusal("gcp-cloud-sql_access-grant", cmd))

    def test_no_other_statement(self):
        u = '"%s"' % W_USER
        on_db = [
            # GRANT with any other privilege, ALL, WITH GRANT OPTION, TO PUBLIC
            'GRANT CONNECT ON DATABASE "pilot_dev" TO ' + u,
            'GRANT TEMPORARY ON DATABASE "pilot_dev" TO ' + u,
            'GRANT CREATE ON DATABASE "pilot_dev" TO ' + u,
            'GRANT CONNECT, TEMPORARY, CREATE ON DATABASE "pilot_dev" TO ' + u,
            'GRANT ALL ON DATABASE "pilot_dev" TO ' + u,
            'GRANT ALL PRIVILEGES ON DATABASE "pilot_dev" TO ' + u,
            'GRANT CONNECT, TEMPORARY ON DATABASE "pilot_dev" TO ' + u + " WITH GRANT OPTION",
            'GRANT CONNECT, TEMPORARY ON DATABASE "pilot_dev" TO PUBLIC',
            'GRANT CONNECT, TEMPORARY ON DATABASE "pilot_dev" TO "PUBLIC"',
            'GRANT CONNECT, TEMPORARY ON DATABASE pilot_dev TO ' + u,
            'GRANT cloudsqlsuperuser TO ' + u,
            # REVOKE ... FROM PUBLIC for the removal, the other REVOKE for the close
            'REVOKE CONNECT ON DATABASE "pilot_dev" FROM PUBLIC',
            'REVOKE ALL ON DATABASE "pilot_dev" FROM PUBLIC CASCADE',
            'REVOKE ALL ON DATABASE "pilot_dev" FROM ' + u + " CASCADE",
            'REVOKE ALL ON DATABASE "pilot_dev" FROM "cloudsqlsuperuser"',
            # what no skill writes
            "DROP DATABASE pilot_dev", 'DROP DATABASE "pilot_dev"', "DROP ROLE " + u,
            'ALTER DATABASE "pilot_dev" OWNER TO ' + u, "ALTER ROLE " + u + " SUPERUSER",
            "CREATE ROLE " + u, 'CREATE DATABASE "pilot_dev"', "SET ROLE cloudsqlsuperuser",
            "SET ROLE " + u, "SELECT 1", "",
        ]
        on_schema = [
            "GRANT USAGE ON SCHEMA public TO " + u,
            "GRANT ALL ON SCHEMA public TO " + u,
            "GRANT CREATE, USAGE ON SCHEMA public TO " + u,
            "GRANT CREATE ON SCHEMA public TO " + u + " WITH GRANT OPTION",
            "GRANT CREATE ON SCHEMA public TO PUBLIC",
            "GRANT CREATE ON SCHEMA other TO " + u,
            'GRANT CREATE ON SCHEMA "public" TO ' + u,
            "REVOKE ALL ON SCHEMA public FROM PUBLIC",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
            "REVOKE ALL ON SCHEMA public FROM " + u + " CASCADE",
            "DROP SCHEMA public CASCADE", "DROP TABLE demo", "ALTER SCHEMA public OWNER TO " + u,
            "CREATE TABLE demo (x int)", "SET ROLE cloudsqlsuperuser", "SELECT 1",
        ]
        skills = sorted(set(common.WRITE_SHAPES) | set(common.GUARDED_WRITES))
        for database, texts in (("postgres", on_db + on_schema), (W_DB, on_db + on_schema)):
            for text in texts:
                cmd = common.sql_write_command(S, "aleogr-shared", database, text)
                for skill in skills + [None]:
                    with self.subTest(skill=skill, database=database, text=text):
                        self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)

    def test_the_two_reads_of_6_2b_pass_and_those_of_6_2a_are_refused(self):
        self.assertIn("a.is_grantable AS grantable", common.SQL_READ_DATABASES)
        self.assertIn("a.is_grantable AS grantable", common.SQL_READ_SCHEMA)
        self.assertIsNone(common.read_refusal(READ_DATABASES, DB_COMMAND))
        self.assertIsNone(common.read_refusal(READ_SCHEMA, DB_COMMAND))
        old_databases = common.SQL_READ_DATABASES.replace("a.is_grantable AS grantable, ", "")
        old_schema = common.SQL_READ_SCHEMA.replace(", a.is_grantable AS grantable", "")
        self.assertNotEqual(old_databases, common.SQL_READ_DATABASES)
        self.assertNotEqual(old_schema, common.SQL_READ_SCHEMA)
        for cmd in (with_sql(READ_DATABASES, old_databases), with_sql(READ_SCHEMA, old_schema)):
            with self.subTest(cmd=cmd[-1]):
                self.assertEqual(common.read_refusal(cmd, DB_COMMAND), SQL_REFUSED)
                for skill in sorted(common.GUARDED_WRITES):
                    self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)
        # And a read is no write of any skill.
        for skill in sorted(common.GUARDED_WRITES):
            for cmd in (READ_DATABASES, READ_SCHEMA):
                self.assertEqual(sql_write_refusal(skill, cmd), SQL_REFUSED)

    def test_a_write_runs_only_through_the_writing_runner_of_its_skill(self):
        with StandIns() as s:
            for skill, cmd in SQL_WRITES:
                other = ("gcp-cloud-sql_access-remove" if skill != "gcp-cloud-sql_access-remove"
                         else "gcp-cloud-sql_access-grant")
                err = io.StringIO()
                with self.assertRaises(common.WriteRefused):
                    common.run_write(other, cmd, stream=err)
                self.assertEqual(err.getvalue(), "")
            self.assertEqual(s.ran(), [])
            for skill, cmd in SQL_WRITES:
                common.run_write(skill, cmd, stream=io.StringIO())
            self.assertEqual(len(s.ran()), 5)


if __name__ == "__main__":
    unittest.main()
