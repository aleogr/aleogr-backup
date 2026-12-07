"""Unit tests of go_setup remove=yes (stage 6.1b): only a file that is byte for byte what
go_setup writes is removed (main.go with or without the route of the database), never
go.sum, a link or another file; the arguments it refuses; what it says when the folder
stays. Each test runs in a temporary folder of its own. The scenarios go-setup-remove-*
cover the rest, in the direct mode."""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402
import test_go_setup as base  # noqa: E402

PLUGIN = "aleogr-stack-go"
SKILL = "go_setup"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, SKILL)

MODULE = "github.com/example-org/example-repo/web"
ARGS = {"component": "web", "version": "1.27", "remove": "yes", "mode": "apply"}
ALL = ["web/go.mod", "web/main.go", "web/main_test.go", "web/Dockerfile", "web/db.go",
       "web/db_test.go"]


def filled(name, component="web", version="1.27", module=MODULE):
    with open(os.path.join(ROOT, "files", name), "rb") as f:
        data = f.read()
    return (data.replace(b"{{COMPONENT}}", component.encode())
            .replace(b"{{GO_VERSION}}", version.encode()).replace(b"{{MODULE}}", module.encode()))


def dockerfile(version="1.27"):
    return skill.DOCKERFILE.replace("{{GO_VERSION}}", version).encode()


class Context(common.Context):
    """The real context (ctx.remove_file is the shared module's); `refuse` names the
    paths whose removal the system refuses."""

    def __init__(self, args, refuse=(), read_only=False):
        common.Context.__init__(self, PLUGIN, ROOT, SKILL, skill, args.get("mode", "plan"),
                                args, read_only=read_only)
        self.refuse = refuse
        self.removed = []

    def remove_file(self, path):
        self.removed.append(path)
        if path in self.refuse:
            self._may_write("remove %s" % path)
            return False
        with contextlib.redirect_stderr(io.StringIO()):
            return common.Context.remove_file(self, path)

    def read(self, argv, timeout=None):
        raise AssertionError("remove=yes runs no command: %r" % (argv,))


class Folder(base.Folder):
    def generated(self, path="web", database=False, docker=True, version="1.27"):
        self.write(path + "/go.mod", filled("go.mod.tmpl", version=version,
                                            module="github.com/example-org/example-repo/"
                                            + path))
        self.write(path + "/main.go", filled("main-database.go.tmpl" if database
                                             else "main.go.tmpl"))
        self.write(path + "/main_test.go", filled("main_test.go.tmpl"))
        if docker:
            self.write(path + "/Dockerfile", dockerfile(version))
        if database:
            self.write(path + "/db.go", filled("db.go.tmpl"))
            self.write(path + "/db_test.go", filled("db_test.go.tmpl"))

    def remove(self, **over):
        args = {k: v for k, v in dict(ARGS, **over).items() if v is not None}
        ctx = Context(args)
        return skill.run(dict(args), ctx), ctx


def out(r):
    return r.block["outputs"]


def states(r):
    return dict((f["path"], f["state"]) for f in out(r)["files"])


class TestWhatIsRemoved(Folder):
    def test_every_generated_file_and_the_folder_is_empty(self):
        self.generated(database=True)
        r, ctx = self.remove()
        self.assertEqual(r.status, "removed")
        self.assertEqual(out(r)["removed"], ALL)
        self.assertEqual(out(r)["stays"], False)
        self.assertEqual(os.listdir("web"), [])
        self.assertEqual(ctx.writes_run, ["remove %s" % p for p in ALL])
        self.assertNotIn(skill.STAYS % "web", r.lines)

    def test_main_go_with_and_without_the_route(self):
        for database in (False, True):
            with self.subTest(database=database):
                self.generated(database=database)
                r, ctx = self.remove()
                self.assertEqual(states(r)["web/main.go"], "same")
                self.assertFalse(os.path.exists("web/main.go"))

    def test_the_check_of_today_and_of_before_stage_6_2b(self):
        # db.go and db_test.go: the templates of today or the ones kept under
        # files/earlier/, in any mix, are nobody's change; anything else is.
        for db, db_test in (("db.go.tmpl", "db_test.go.tmpl"),
                            ("earlier/db.go.tmpl", "earlier/db_test.go.tmpl"),
                            ("earlier/db.go.tmpl", "db_test.go.tmpl")):
            with self.subTest(db=db, db_test=db_test):
                self.generated()
                self.write("web/db.go", filled(db))
                self.write("web/db_test.go", filled(db_test))
                r, ctx = self.remove()
                self.assertEqual((states(r)["web/db.go"], states(r)["web/db_test.go"]),
                                 ("same", "same"))
                self.assertEqual(os.listdir("web"), [])
        self.generated()
        self.write("web/db.go", filled("earlier/db.go.tmpl") + b"\n")
        self.write("web/db_test.go", filled("earlier/db_test.go.tmpl")[:-1])
        r, ctx = self.remove()
        self.assertEqual((states(r)["web/db.go"], states(r)["web/db_test.go"]),
                         ("changed", "changed"))
        self.assertEqual(sorted(os.listdir("web")), ["db.go", "db_test.go"])

    def test_what_go_setup_writes_is_what_is_removed(self):
        # The round trip: go_setup writes a new component, remove=yes takes it all back.
        args = dict(base.ARGS, dockerfile="yes", mode="apply")
        ctx = base.ApplyContext(args)
        r = skill.run(dict(args), ctx)
        self.assertEqual(r.status, "created")
        r, ctx = self.remove(path="web")
        self.assertEqual(out(r)["removed"], ALL[:4])
        self.assertEqual(os.listdir("web"), [])

    def test_go_sum_and_every_other_file_stay(self):
        self.generated(database=True)
        self.write("web/go.sum", b"x h1:y=\n")
        self.write("web/handler.go", b"package main\n")
        self.write("web/sub/main.go", filled("main.go.tmpl"))
        self.write("main.go", filled("main.go.tmpl"))
        r, ctx = self.remove()
        self.assertEqual(sorted(os.listdir("web")), ["go.sum", "handler.go", "sub"])
        self.assertTrue(os.path.exists("web/sub/main.go"))
        self.assertTrue(os.path.exists("main.go"))
        self.assertEqual(out(r)["stays"], True)
        self.assertIn(skill.STAYS % "web", r.lines)
        self.assertNotIn("go.sum", common.render_answer(r))

    def test_a_changed_file_stays(self):
        cases = {
            "web/main.go": filled("main.go.tmpl") + b"// mine\n",
            "web/main_test.go": filled("main_test.go.tmpl", component="api"),
            "web/go.mod": filled("go.mod.tmpl", version="1.26"),
            "web/Dockerfile": dockerfile("1.26"),
            "web/db.go": filled("db.go.tmpl").replace(b"\n", b"\r\n"),
        }
        for path, data in cases.items():
            with self.subTest(path=path):
                self.generated(database=True)
                self.write(path, data)
                r, ctx = self.remove()
                self.assertEqual(states(r)[path], "changed")
                self.assertEqual(base.read(path), data)
                self.assertTrue(out(r)["stays"])

    def test_go_mod_of_any_module_of_this_path_and_no_other(self):
        for module, state in (("github.com/other-org/other-repo/web", "same"),
                              ("github.com/example-org/example-repo/api", "changed"),
                              ("gitlab.com/example-org/example-repo/web", "changed"),
                              ("github.com/example-org/example-repo/web\nrequire x v1",
                               "changed"),
                              ("github.com/example-org/example-repo/web/x", "changed")):
            with self.subTest(module=module):
                self.generated()
                self.write("web/go.mod", filled("go.mod.tmpl", module=module))
                r, ctx = self.remove(mode="plan")
                self.assertEqual(states(r)["web/go.mod"], state)

    def test_a_link_or_a_folder_is_never_removed(self):
        self.generated()
        os.makedirs("real")
        self.write("real/main.go", filled("main.go.tmpl"))
        os.remove("web/main.go")
        os.symlink(os.path.join(self.dir, "real", "main.go"), "web/main.go")
        os.remove("web/Dockerfile")
        os.makedirs("web/Dockerfile")
        r, ctx = self.remove()
        self.assertEqual((states(r)["web/main.go"], states(r)["web/Dockerfile"]),
                         ("changed", "changed"))
        self.assertTrue(os.path.islink("web/main.go"))
        self.assertTrue(os.path.exists("real/main.go"))
        self.assertTrue(os.path.isdir("web/Dockerfile"))

    def test_a_nested_path(self):
        self.generated(path="apps/web")
        r, ctx = self.remove(path="apps/web")
        self.assertEqual(out(r)["removed"], ["apps/web/go.mod", "apps/web/main.go",
                                             "apps/web/main_test.go", "apps/web/Dockerfile"])

    def test_no_folder_and_a_file_instead(self):
        r, ctx = self.remove()
        self.assertEqual((r.status, out(r)["removed"], out(r)["stays"]),
                         ("unchanged", [], False))
        self.write("web", b"x")
        r, ctx = self.remove()
        self.assertEqual(r.status, "failed")
        self.assertEqual(r.lines, ["web is not a folder; nothing was removed."])


class TestThePlan(Folder):
    def test_it_removes_nothing(self):
        self.generated()
        args = dict(ARGS, mode="plan")
        ctx = Context(args, read_only=True)
        r = skill.run(dict(args), ctx)
        self.assertEqual((r.status, r.block["mode"]), ("would-remove", "plan"))
        self.assertEqual(out(r)["toRemove"], ALL[:4])
        self.assertEqual((out(r)["removed"], ctx.removed), ([], []))
        self.assertEqual(sorted(os.listdir("web")),
                         ["Dockerfile", "go.mod", "main.go", "main_test.go"])
        r = skill.run({k: v for k, v in ARGS.items() if k != "mode"}, Context({}))
        self.assertEqual((r.status, r.block["mode"]), ("would-remove", "plan"))

    def test_apply_with_read_only_refuses(self):
        self.generated()
        ctx = common.Context(PLUGIN, ROOT, SKILL, skill, "apply", dict(ARGS), read_only=True)
        with self.assertRaises(common.WriteRefused):
            skill.run(dict(ARGS), ctx)
        self.assertTrue(os.path.exists("web/go.mod"))


class TestARemovalThatFails(Folder):
    def test_it_says_what_was_removed(self):
        self.generated()
        ctx = Context(dict(ARGS), refuse=("web/main_test.go",))
        r = skill.run(dict(ARGS), ctx)
        self.assertEqual(r.status, "failed")
        self.assertEqual(out(r)["removed"], ["web/go.mod", "web/main.go"])
        self.assertEqual(r.lines, [
            "web/go.mod and web/main.go were removed; web/main_test.go could not be removed.",
            skill.STAYS % "web"])
        ctx = Context(dict(ARGS), refuse=("web/main_test.go",))
        r = skill.run(dict(ARGS), ctx)
        self.assertEqual(r.lines[0], "web/main_test.go could not be removed; nothing was "
                                     "removed.")


class TestTheArguments(Folder):
    def test_refusals(self):
        self.generated()
        for over, sentence in (
                ({"module": MODULE}, skill.REMOVE_NOT_WITH % "module"),
                ({"dockerfile": "yes"}, skill.REMOVE_NOT_WITH % "dockerfile"),
                ({"database": "yes"}, skill.REMOVE_NOT_WITH % "database"),
                ({"modules": base.MODULES}, skill.REMOVE_NOT_WITH % "modules"),
                ({"minVersion": "1.26"}, skill.REMOVE_NOT_WITH % "minVersion"),
                ({"extra": "1"}, "extra is not an argument of go_setup."),
                ({"remove": "no"}, "remove must be yes."),
                ({"remove": ""}, "remove must be yes."),
                ({"version": None}, "Missing required argument: version; nothing was read or "
                                    "removed."),
                ({"version": "1.27.1"}, "version must be <major>.<minor>, such as 1.27."),
                ({"path": "../web"}, None),
                ({"path": ".github"}, None),
                ({"mode": "yes"}, "mode must be plan or apply.")):
            with self.subTest(over=over):
                r, ctx = self.remove(**over)
                self.assertEqual((r.status, ctx.removed), ("failed", []))
                if sentence:
                    self.assertIn(sentence, r.lines)
        self.assertEqual(len(os.listdir("web")), 4)

    def test_only_through_ctx_remove_file(self):
        with open(skill.__file__, encoding="utf-8") as f:
            code = f.read()
        self.assertEqual(code.count("ctx.remove_file("), 1)
        for word in ("os.remove", "os.unlink", "shutil.rmtree", "rmdir"):
            self.assertNotIn(word, code)
        self.assertNotIn("go.sum", skill.REMOVE_FILES)


if __name__ == "__main__":
    unittest.main()
