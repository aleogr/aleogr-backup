"""Unit tests of project-declare: the canonical form against the SKILL.md's examples, the
one file it writes and the rules no scenario covers.

Each test runs in a temporary folder (the current folder of the run). The context's
execute() fails the test: the skill runs no command at all. Its write_file() is the
shared one, so the allowlist of files is checked as in a real run.
"""

import contextlib
import copy
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill, plugin_root  # noqa: E402

PLUGIN = "aleogr"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "project-declare")
PATH = ".aleogr/project.json"

# The SKILL.md as it was before it became a shell over the command: the specification
# the canonical form is checked against.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden",
                       "project-declare.md"), encoding="utf-8") as _f:
    SKILL_MD = _f.read()
with open(os.path.join(ROOT, "defaults.json"), encoding="utf-8") as _f:
    DEFAULTS = json.load(_f)

BASE = {
    "$schema": skill.SCHEMA,
    "version": 1,
    "name": "demo",
    "repo": {
        "provider": "github", "owner": "example-org", "name": "demo",
        "visibility": "private", "description": "Demo project", "topics": ["sample"],
        "settings": {"mergeCommit": True, "squash": True, "rebase": False,
                     "deleteBranchOnMerge": True, "issues": True, "wiki": False,
                     "projects": False},
    },
}
WEB = {"name": "web", "stack": "go", "path": "web", "version": "1.27"}


def decl(components=None, environments=False, **extra):
    d = copy.deepcopy(BASE)
    if components is not None:
        d["components"] = components
    if environments:
        d["cloud"] = {"provider": "gcp", "region": "us-central1"}
        d["environments"] = {"dev": {}}
    d.update(extra)
    return d


class FakeContext(common.Context):
    def __init__(self, args, root=ROOT, mode="apply", read_only=False):
        common.Context.__init__(self, PLUGIN, root, "project-declare", skill, mode, args,
                                read_only=read_only)
        self.files = []

    def execute(self, argv, timeout=None):
        raise AssertionError("project-declare ran a command: %r" % (argv,))

    def write_file(self, path, content):
        self.files.append((path, content))
        return common.Context.write_file(self, path, content)


class Folder(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.mkdtemp()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.dir)

    def put(self, data):
        os.makedirs(".aleogr", exist_ok=True)
        text = data if isinstance(data, str) else json.dumps(data, indent=2) + "\n"
        with open(PATH, "w", encoding="utf-8") as f:
            f.write(text)
        return text

    def content(self):
        with open(PATH, encoding="utf-8") as f:
            return f.read()

    def run_skill(self, root=ROOT, **args):
        ctx = FakeContext(dict(args), root=root)
        with contextlib.redirect_stderr(io.StringIO()):
            r = skill.run(dict(args), ctx)
        self.assertEqual(r.block["mode"], "apply")
        self.assertEqual(r.block["resources"], [])
        self.assertEqual(r.block["pending"], [])
        self.assertEqual(r.block["outputs"]["path"], PATH)
        return r, ctx

    def failed(self, *sentences, **args):
        before = self.content() if os.path.exists(PATH) else None
        r, ctx = self.run_skill(**args)
        self.assertEqual(r.status, "failed", r.lines)
        self.assertEqual(ctx.files, [])
        self.assertEqual(r.block["outputs"]["declaration"], None)
        self.assertEqual(r.block["outputs"]["changes"], [])
        after = self.content() if os.path.exists(PATH) else None
        self.assertEqual(before, after)
        if sentences:
            self.assertEqual(r.lines, list(sentences))
        return r


def _examples():
    return re.findall(r"```json\n(.*?)```", SKILL_MD, re.S)


class TestCanonicalForm(Folder):
    """The golden file: what the skill writes, byte for byte, against the SKILL.md."""

    def test_the_example_of_the_skill_md(self):
        example = _examples()[0]
        self.assertEqual(skill.canonical_text(skill.canonical(json.loads(example))), example)

    def test_the_endings_of_the_skill_md(self):
        two, env = _examples()[1], _examples()[2]
        comps = [{"name": "web", "stack": "go", "path": "web", "version": "1.27"},
                 {"name": "api", "stack": "go", "path": "services/api", "version": "1.27"}]
        text = skill.canonical_text(skill.canonical(decl(comps)))
        self.assertTrue(text.endswith(two), text)
        d = decl(comps, environments=True)
        d["cloud"]["root"] = "tst"
        text = skill.canonical_text(skill.canonical(d))
        self.assertTrue(text.endswith(env), text)

    def test_the_database_key_and_notes(self):
        d = decl([dict(WEB, database=True), {"name": "api", "stack": "go", "path": "api",
                                             "version": "1.27", "database": False}],
                 environments=True, notes='Free "text"\nhere')
        text = skill.canonical_text(skill.canonical(d))
        self.assertIn('    { "name": "api", "stack": "go", "path": "api", "version": "1.27" },\n'
                      '    { "name": "web", "stack": "go", "path": "web", "version": "1.27", '
                      '"database": true }\n  ],\n', text)
        self.assertTrue(text.endswith('  "environments": { "dev": {} },\n'
                                      '  "notes": "Free \\"text\\"\\nhere"\n}\n'))

    def test_the_address_key_is_last_in_its_line(self):
        d = decl([dict(WEB, address="project", database=True),
                  {"name": "api", "address": "component", "stack": "go", "path": "api",
                   "version": "1.27"},
                  dict(WEB, name="job", path="job")], environments=True)
        text = skill.canonical_text(skill.canonical(d))
        self.assertIn(
            '    { "name": "api", "stack": "go", "path": "api", "version": "1.27", '
            '"address": "component" },\n'
            '    { "name": "job", "stack": "go", "path": "job", "version": "1.27" },\n'
            '    { "name": "web", "stack": "go", "path": "web", "version": "1.27", '
            '"database": true, "address": "project" }\n  ],\n', text)

    def test_the_example_with_addresses_is_canonical(self):
        path = os.path.join(ROOT, "..", "..", "schemas", "examples", "with-addresses.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        self.assertEqual(skill.canonical_text(skill.canonical(data)), text)
        self.assertEqual(skill.PP.declared_hosts(data, "dev", "example.dev"), [
            ("api", "demo-api-dev.example.dev", "demo-api"),
            ("web", "demo-dev.example.dev", "demo-web")])

    def test_the_public_key_is_last_in_its_line_and_only_when_true(self):
        d = decl([dict(WEB, public=True, address="project", database=True),
                  {"name": "api", "public": True, "stack": "go", "path": "api",
                   "version": "1.27"},
                  dict(WEB, name="job", path="job", public=False)], environments=True)
        text = skill.canonical_text(skill.canonical(d))
        self.assertIn(
            '    { "name": "api", "stack": "go", "path": "api", "version": "1.27", '
            '"public": true },\n'
            '    { "name": "job", "stack": "go", "path": "job", "version": "1.27" },\n'
            '    { "name": "web", "stack": "go", "path": "web", "version": "1.27", '
            '"database": true, "address": "project", "public": true }\n  ],\n', text)

    def test_the_example_with_public_is_canonical(self):
        path = os.path.join(ROOT, "..", "..", "schemas", "examples", "with-public.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        self.assertEqual(skill.canonical_text(skill.canonical(data)), text)
        self.assertEqual([c["name"] for c in data["components"] if c.get("public")],
                         ["api"])

    def test_a_new_declaration_is_written_exactly(self):
        r, ctx = self.run_skill(name="demo", owner="example-org", description="Demo project",
                                topics="sample")
        self.assertEqual(r.status, "created")
        self.assertEqual(ctx.files, [(PATH, _examples()[0])])
        self.assertEqual(self.content(), _examples()[0])
        self.assertEqual(r.lines[2], "```json")
        self.assertEqual("\n".join(r.lines[3:-1]) + "\n", _examples()[0])

    def test_the_only_file_is_on_the_allowlist(self):
        self.assertIsNone(common.file_refusal("project-declare", PATH))
        self.assertEqual(skill.DEFAULT_MODE, "apply")
        self.assertEqual(skill.RESULT_MODE, "apply")
        self.assertTrue(skill.WRITES)


class TestNoWriteWithoutApply(Folder):
    def test_read_only_and_plan_runs_write_nothing(self):
        for mode, ro in (("plan", False), ("apply", True)):
            ctx = FakeContext({"mode": mode} if mode == "plan" else {}, mode=mode,
                              read_only=ro)
            with self.assertRaises(common.WriteRefused):
                ctx.write_file(PATH, "{}\n")
        # mode= is not an argument of the skill: refused before anything is written.
        r = self.failed("`mode` is not an argument of project-declare.",
                        name="demo", owner="example-org", description="Demo project",
                        mode="plan")
        self.assertFalse(os.path.exists(".aleogr"))

    def test_the_dispatcher_refuses_read_only(self):
        out, err = io.StringIO(), io.StringIO()
        code = common.main(PLUGIN, ROOT, ["--read-only", "project-declare", "name=demo",
                                          "owner=example-org", "description=Demo"],
                           stdout=out, stderr=err)
        self.assertEqual(code, 0)
        self.assertIn(common.READ_ONLY_APPLY_SENTENCE, out.getvalue())
        self.assertFalse(os.path.exists(".aleogr"))


class TestUnchanged(Folder):
    def test_another_layout_is_left_byte_for_byte(self):
        d = decl([WEB])
        d["repo"]["topics"] = ["zeta", "sample"]
        del d["$schema"]
        text = self.put(json.dumps(d, indent=4))  # no final newline either
        r, ctx = self.run_skill(topics="sample,zeta,sample", visibility="private")
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(ctx.files, [])
        self.assertEqual(self.content(), text)
        self.assertEqual(r.block["outputs"]["declaration"], d)
        self.assertEqual(r.block["outputs"]["changes"], [])
        self.assertEqual("\n".join(r.lines[3:-1]), text)

    def test_empty_components_absent_topics_and_false_database(self):
        d = decl([dict(WEB, database=False)])
        del d["repo"]["topics"]
        text = self.put(d)
        r, _ = self.run_skill(topics="", component="web", database="no")
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(self.content(), text)
        d = decl([])
        text = self.put(d)
        r, _ = self.run_skill()
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(self.content(), text)

    def test_a_rewrite_drops_an_empty_components_list(self):
        self.put(decl([]))
        r, _ = self.run_skill(wiki="true")
        self.assertEqual(r.status, "updated")
        self.assertNotIn("components", self.content())
        self.assertEqual(r.block["outputs"]["changes"], ["repo.settings.wiki"])


class TestUpdates(Folder):
    def test_only_the_given_keys_change(self):
        d = decl([WEB], environments=True, notes="keep me")
        d["cloud"]["region"] = "europe-west1"
        self.put(d)
        r, _ = self.run_skill(issues="false")
        self.assertEqual(r.status, "updated")
        want = skill.canonical(d)
        want["repo"]["settings"]["issues"] = False
        self.assertEqual(json.loads(self.content()), want)
        self.assertEqual(r.block["outputs"]["changes"], ["repo.settings.issues"])

    def test_the_order_of_changes(self):
        self.put(decl([WEB], notes="old"))
        r, _ = self.run_skill(notes="new", component="api", stack="go", description="X",
                              environment="dev", cloudRoot="tst", topics="")
        self.assertEqual(r.block["outputs"]["changes"],
                         ["repo.description", "repo.topics", "components.api", "cloud",
                          "environments.dev", "notes"])

    def test_root_on_an_existing_cloud_is_cloud_root(self):
        d = decl([WEB])
        d["cloud"] = {"provider": "gcp", "region": "us-east1"}
        self.put(d)
        r, _ = self.run_skill(cloudRoot="tst")
        self.assertEqual(r.block["outputs"]["changes"], ["cloud.root"])
        self.assertIn('"cloud": { "provider": "gcp", "region": "us-east1", "root": "tst" }',
                      self.content())
        self.assertNotIn("environments", self.content())

    def test_environment_keeps_an_existing_region(self):
        d = decl([WEB])
        d["cloud"] = {"provider": "gcp", "region": "us-east1"}
        self.put(d)
        r, _ = self.run_skill(environment="dev")
        self.assertEqual(r.block["outputs"]["changes"], ["environments.dev"])
        self.assertIn('"region": "us-east1"', self.content())

    def test_notes_empty_removes_the_key(self):
        self.put(decl(notes="x"))
        r, _ = self.run_skill(notes="")
        self.assertEqual(r.block["outputs"]["changes"], ["notes"])
        self.assertNotIn("notes", self.content())

    def test_topics_replace_the_list(self):
        self.put(decl())
        r, _ = self.run_skill(topics="docs,docs,api")
        self.assertIn('"topics": ["api", "docs"]', self.content())
        r, _ = self.run_skill(topics="")
        self.assertIn('"topics": []', self.content())

    def test_version_and_database_of_an_existing_component(self):
        self.put(decl([dict(WEB, database=True)], environments=True))
        r, _ = self.run_skill(component="web", version="1.26")
        self.assertEqual(r.status, "updated")
        self.assertIn('"version": "1.26", "database": true }', self.content())
        r, _ = self.run_skill(component="web", database="no", version="1.22")
        self.assertIn('{ "name": "web", "stack": "go", "path": "web", "version": "1.22" }',
                      self.content())

    def test_the_address_of_an_existing_component(self):
        self.put(decl([dict(WEB, database=True), dict(WEB, name="api", path="api")],
                      environments=True))
        r, _ = self.run_skill(component="web", address="project")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"], ["components.web"])
        self.assertIn('"version": "1.27", "database": true, "address": "project" }',
                      self.content())
        # The same value again: nothing is written.
        text = self.content()
        r, ctx = self.run_skill(component="web", address="project")
        self.assertEqual((r.status, ctx.files, self.content()), ("unchanged", [], text))
        # Another component takes one of its own; the first one keeps the project's.
        r, _ = self.run_skill(component="api", address="component")
        self.assertEqual(r.block["outputs"]["changes"], ["components.api"])
        self.assertIn('"path": "api", "version": "1.27", "address": "component" }',
                      self.content())
        # project to component is a change of the one key.
        r, _ = self.run_skill(component="web", address="component")
        self.assertEqual(r.block["outputs"]["changes"], ["components.web"])
        self.assertIn('"database": true, "address": "component" }', self.content())
        # Now the project's address is free for the other one.
        r, _ = self.run_skill(component="api", address="project")
        self.assertEqual(r.status, "updated")
        # no removes the key, and the database stays; no again changes nothing.
        r, _ = self.run_skill(component="web", address="no")
        self.assertEqual(r.block["outputs"]["changes"], ["components.web"])
        self.assertIn('"version": "1.27", "database": true }', self.content())
        r, ctx = self.run_skill(component="web", address="no")
        self.assertEqual((r.status, ctx.files), ("unchanged", []))
        # database=no keeps the address of the other component.
        r, _ = self.run_skill(component="api", version="1.26")
        self.assertIn('"version": "1.26", "address": "project" }', self.content())

    def test_an_address_with_a_new_component_and_a_new_environment(self):
        self.put(decl([WEB]))
        r, _ = self.run_skill(component="api", stack="go", address="component",
                              environment="dev")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"],
                         ["components.api", "cloud", "environments.dev"])
        got = json.loads(self.content())
        self.assertEqual(got["components"][0],
                         {"name": "api", "stack": "go", "path": "api",
                          "version": DEFAULTS["stacks"]["go"]["version"],
                          "address": "component"})
        self.assertEqual(list(got["components"][0]),
                         ["name", "stack", "path", "version", "address"])

    def test_the_public_key_of_an_existing_component(self):
        self.put(decl([dict(WEB, database=True, address="project"),
                       dict(WEB, name="api", path="api")], environments=True))
        line = skill.COMPONENT_PUBLIC_LINE % ("api", "api")
        self.assertEqual(line, "The declaration only states that the component `api` is "
                               "public: nothing is open until project-apply runs with "
                               "confirmPublic=api.")
        # no on a component that is not public changes nothing.
        r, ctx = self.run_skill(component="api", public="no")
        self.assertEqual((r.status, ctx.files), ("unchanged", []))
        # yes writes the key, with no address, and says once that nothing is open.
        r, _ = self.run_skill(component="api", public="yes")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"], ["components.api"])
        self.assertIn('"path": "api", "version": "1.27", "public": true }', self.content())
        self.assertEqual(r.lines[-2:], ["", line])
        self.assertEqual(r.lines.count(line), 1)
        # yes again changes nothing, and the line is not said.
        text = self.content()
        r, ctx = self.run_skill(component="api", public="yes")
        self.assertEqual((r.status, ctx.files), ("unchanged", []))
        self.assertEqual(self.content(), text)
        self.assertFalse([x for x in r.lines if "confirmPublic" in x])
        # Another key of the public component: the line is not said again.
        r, _ = self.run_skill(component="api", version="1.28")
        self.assertEqual(r.status, "updated")
        self.assertIn('"version": "1.28", "public": true }', self.content())
        self.assertFalse([x for x in r.lines if "confirmPublic" in x])
        # A second component made public: its line only; the keys of the other are kept.
        r, _ = self.run_skill(component="web", public="yes")
        self.assertIn('"database": true, "address": "project", "public": true }',
                      self.content())
        self.assertEqual([x for x in r.lines if "confirmPublic" in x],
                         [skill.COMPONENT_PUBLIC_LINE % ("web", "web")])
        # no takes the key away and keeps the rest; nothing is said about opening.
        r, _ = self.run_skill(component="web", public="no")
        self.assertEqual(r.block["outputs"]["changes"], ["components.web"])
        self.assertIn('"database": true, "address": "project" }', self.content())
        self.assertIn('"version": "1.28", "public": true }', self.content())
        self.assertFalse([x for x in r.lines if "confirmPublic" in x])

    def test_public_with_a_new_component_and_a_new_declaration(self):
        r, _ = self.run_skill(name="demo", owner="example-org", description="D",
                              visibility="public", environment="dev", component="web",
                              stack="go", public="yes")
        self.assertEqual(r.status, "created")
        self.assertEqual(r.block["outputs"]["declaration"]["components"],
                         [dict(WEB, public=True)])
        # The repository's line, then the component's.
        self.assertEqual(r.lines[-4:], ["", skill.PUBLIC_LINE, "",
                                        skill.COMPONENT_PUBLIC_LINE % ("web", "web")])
        r, _ = self.run_skill(component="api", stack="go", public="yes")
        self.assertEqual(r.block["outputs"]["changes"], ["components.api"])
        self.assertEqual(r.lines[-1], skill.COMPONENT_PUBLIC_LINE % ("api", "api"))
        # A new component with public=no has no key.
        r, _ = self.run_skill(component="job", stack="go", public="no")
        self.assertEqual(r.block["outputs"]["declaration"]["components"][1],
                         dict(WEB, name="job", path="job"))

    def test_a_false_public_in_the_file_is_no_key(self):
        text = self.put(decl([dict(WEB, public=False)]))
        r, ctx = self.run_skill(component="web", public="no")
        self.assertEqual((r.status, ctx.files), ("unchanged", []))
        self.assertEqual(self.content(), text)
        r, _ = self.run_skill(wiki="true")
        self.assertNotIn("public", self.content().replace('"visibility"', ""))

    def test_the_public_line(self):
        r, _ = self.run_skill(name="demo", owner="example-org", description="D",
                              visibility="public")
        self.assertEqual(r.lines[-1], skill.PUBLIC_LINE)
        r, _ = self.run_skill(wiki="true")  # already public: no line
        self.assertNotIn(skill.PUBLIC_LINE, r.lines)
        r, _ = self.run_skill(visibility="private")
        self.assertNotIn(skill.PUBLIC_LINE, r.lines)
        r, _ = self.run_skill(visibility="public")
        self.assertEqual(r.block["outputs"]["changes"], ["repo.visibility"])
        self.assertEqual(r.lines[-1], skill.PUBLIC_LINE)
        r, _ = self.run_skill(visibility="public")
        self.assertEqual(r.status, "unchanged")
        self.assertNotIn(skill.PUBLIC_LINE, r.lines)

    def test_new_declaration_defaults(self):
        r, _ = self.run_skill(name="demo", owner="example-org", description="D",
                              component="web", stack="go", database="yes",
                              environment="dev", notes="n", squash="false")
        self.assertEqual(r.status, "created")
        got = json.loads(self.content())
        self.assertEqual(got["repo"]["name"], "demo")
        self.assertEqual(got["repo"]["visibility"], DEFAULTS["repo"]["visibility"])
        self.assertIs(got["repo"]["settings"]["squash"], False)
        self.assertEqual(got["components"], [dict(WEB, database=True)])
        self.assertEqual(got["cloud"], DEFAULTS["cloud"])
        self.assertEqual(r.block["outputs"]["changes"][-4:],
                         ["components.web", "cloud", "environments.dev", "notes"])


class TestFailures(Folder):
    def test_one_sentence_per_problem(self):
        self.failed("`color` is not an argument of project-declare.",
                    "These required arguments are missing: `owner`, `description`.",
                    skill.NAME_RESERVED % "shared",
                    name="shared", color="red")

    def test_the_prescribed_sentences(self):
        self.put(decl([WEB]))
        self.failed(skill.DATABASE_VALUE % "maybe", component="web", database="maybe")
        self.failed(skill.ROOT_VALUE % "", environment="dev", cloudRoot="")
        self.failed(skill.ENVIRONMENT_VALUE % "prd", environment="prd")
        self.failed(skill.VERSION_INVALID % "1.27.4", component="web", version="1.27.4")
        self.failed(skill.PATH_NESTED % ("web/api", "web"), component="api", stack="go",
                    path="web/api")
        self.failed(skill.ANOTHER_COMPONENT % ("path", "x", "path", "web", "web"),
                    component="web", path="x")
        self.failed(skill.ANOTHER_PROJECT % ("owner", "other", "owner", "example-org"),
                    owner="other")
        self.failed(skill.DESCRIBE_COMPONENT % "`path`, `version`", path="x", version="1.27")

    def test_the_address(self):
        text = self.put(decl([dict(WEB, address="project"), dict(WEB, name="api", path="api")],
                             environments=True))
        for value in ("yes", "", "Project", "true", "host.example.dev"):
            self.failed(skill.ADDRESS_VALUE % value, component="api", address=value)
        self.failed(skill.DESCRIBE_COMPONENT % "`address`", address="project")
        self.failed(skill.DESCRIBE_COMPONENT % "`database`, `address`", address="x",
                    database="yes")
        # One component at most has the project's address: the sentence names it.
        self.failed(skill.ADDRESS_TAKEN % "web", component="api", address="project")
        self.failed(skill.ADDRESS_TAKEN % "web", component="job", stack="go",
                    address="project")
        self.assertEqual(self.content(), text)
        self.assertIn("`web`", skill.ADDRESS_TAKEN % "web")

    def test_public(self):
        text = self.put(decl([WEB], environments=True))
        for value in ("true", "", "Yes", "false", "project"):
            self.failed(skill.PUBLIC_VALUE % value, component="web", public=value)
        self.failed(skill.DESCRIBE_COMPONENT % "`public`", public="yes")
        self.failed(skill.DESCRIBE_COMPONENT % "`database`, `public`", public="x",
                    database="yes")
        self.assertEqual(self.content(), text)

    def test_public_needs_an_environment(self):
        self.put(decl([WEB]))
        self.failed(skill.PUBLIC_NEEDS_ENVIRONMENT, component="web", public="yes")
        self.failed(skill.PUBLIC_NEEDS_ENVIRONMENT, component="api", stack="go",
                    public="yes")
        # `no` asks for nothing.
        r, _ = self.run_skill(component="web", public="no")
        self.assertEqual(r.status, "unchanged")
        # The environment in the same call brings the cloud; no address is needed.
        r, _ = self.run_skill(component="web", public="yes", environment="dev")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"],
                         ["components.web", "cloud", "environments.dev"])
        self.assertNotIn("address", self.content())

    def test_a_file_with_a_bad_public_is_not_valid(self):
        self.put(decl([dict(WEB, public="yes")], environments=True))
        r = self.failed(wiki="true")
        self.assertIn("is not a JSON boolean", r.lines[0])
        self.put(decl([dict(WEB, public=True)]))
        r = self.failed(wiki="true")
        self.assertIn("is public, which needs cloud and environments", r.lines[0])

    def test_an_address_needs_an_environment(self):
        self.put(decl([WEB]))
        for value in ("project", "component"):
            self.failed(skill.ADDRESS_NEEDS_ENVIRONMENT % value, component="web",
                        address=value)
        # `no` asks for nothing.
        r, _ = self.run_skill(component="web", address="no")
        self.assertEqual(r.status, "unchanged")
        r, _ = self.run_skill(component="web", address="project", environment="dev")
        self.assertEqual(r.status, "updated")

    def test_a_file_with_a_bad_address_is_not_valid(self):
        for comps, words in (
                ([dict(WEB, address="yes")], "must be project or component"),
                ([dict(WEB, address="project"),
                  dict(WEB, name="api", path="api", address="project")],
                 "both have the address project")):
            self.put(decl(comps, environments=True))
            r = self.failed(wiki="true")
            self.assertIn(words, r.lines[0])
        self.put(decl([dict(WEB, address="component")]))
        r = self.failed(wiki="true")
        self.assertIn("needs cloud and environments", r.lines[0])

    def test_a_folder_inside_the_new_one(self):
        self.put(decl([{"name": "api", "stack": "go", "path": "web/api", "version": "1.27"}]))
        self.failed(skill.PATH_NESTED % ("web", "api"), component="web", stack="go")

    def test_the_path_rule(self):
        self.put(decl())
        r = self.failed(component="web", stack="go", path="web/")
        self.assertTrue(r.lines[0].startswith("`path=web/` cannot hold a component: it "))

    def test_database_version_and_defaults(self):
        self.put(decl([dict(WEB, version="1.22")], environments=True))
        self.failed(skill.DATABASE_VERSION % ("web", "1.22", "1.26", "1.26"),
                    component="web", database="yes")
        r, _ = self.run_skill(component="web", database="yes", version="1.26")
        self.assertEqual(r.status, "updated")
        root = self.defaults_root(lambda d: d["stacks"]["go"].pop("database"))
        # The file itself now breaks the rule: the defaults' value is needed to read it.
        r, _ = self.run_skill(root=root, wiki="true")
        self.assertEqual(r.lines, [skill.NO_MIN_VERSION % "go"])

    def test_defaults_provider_and_cloud(self):
        root = self.defaults_root(lambda d: d["repo"].update(provider="gitlab"))
        r, _ = self.run_skill(root=root, name="demo", owner="o", description="D")
        self.assertEqual(r.lines, [skill.PROVIDER_DEFAULTS])
        root = self.defaults_root(lambda d: d["cloud"].update(region="Moon"))
        r, _ = self.run_skill(root=root, name="demo", owner="o", description="D",
                              environment="dev")
        self.assertEqual(r.lines, [skill.CLOUD_DEFAULTS])
        self.assertFalse(os.path.exists(".aleogr"))

    def test_an_invalid_file(self):
        d = decl()
        d["repo"]["color"] = "red"
        self.put(d)
        self.failed(skill.NOT_VALID % "repo has the unknown key color", wiki="true")

    def test_the_merge_method(self):
        self.put(decl())
        self.failed(skill.NO_MERGE_METHOD, squash="false", mergeCommit="false")

    def defaults_root(self, change):
        root = tempfile.mkdtemp(dir=self.dir)
        d = copy.deepcopy(DEFAULTS)
        change(d)
        with open(os.path.join(root, "defaults.json"), "w") as f:
            json.dump(d, f)
        return root



# ---------------------------------------------------------------------------
# Stage 6.3a: `hom` beside `dev`


def hom_decl(dev=None, hom=None, components=None):
    """A declaration with `dev` and `hom` (each with the tenants given) and the component
    `web` with the project's address."""
    d = decl([dict(WEB, address="project")] if components is None else components,
             environments=True)
    d["environments"] = {"dev": {"tenants": dev} if dev else {},
                         "hom": {"tenants": hom} if hom else {}}
    return d


class TestHomRules(unittest.TestCase):
    """check_declaration: `hom` only beside `dev`, `dev` first, and no `version` yet."""

    def bad(self, data, words):
        with self.assertRaises(skill.PP.Invalid) as e:
            skill.PP.check_declaration(data, "1.26")
        self.assertIn(words, str(e.exception))

    def test_hom_beside_dev_is_valid(self):
        skill.PP.check_declaration(hom_decl(["acme"], ["globex"]), "1.26")

    def test_hom_alone_is_invalid(self):
        d = hom_decl()
        del d["environments"]["dev"]
        self.bad(d, "environments.hom needs environments.dev")

    def test_dev_is_written_first(self):
        d = hom_decl()
        d["environments"] = {"hom": {}, "dev": {}}
        self.bad(d, "environments must have dev before hom")

    def test_another_environment_key_is_refused(self):
        d = hom_decl()
        d["environments"]["hom"]["image"] = "x"
        self.bad(d, "environments.hom has the unknown key image")

    def test_another_environment_is_refused(self):
        d = hom_decl()
        d["environments"]["prd"] = {}
        self.bad(d, "environments has the unknown key prd")

    def test_tenants_of_hom_need_the_project_s_address(self):
        self.bad(hom_decl(hom=["globex"], components=[WEB]),
                 "environments.hom has tenants, which need a component with the address "
                 "project")

    def test_the_database_of_an_environment(self):
        d = skill.PP.Declaration(decl(name="my-app"))
        self.assertEqual((d.database("dev"), d.database("hom")), ("my_app_dev", "my_app_hom"))

    def test_the_example_with_hom_is_valid_and_canonical(self):
        path = os.path.join(ROOT, "..", "..", "schemas", "examples", "with-hom.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        skill.PP.check_declaration(data, "1.26")
        self.assertEqual(skill.canonical_text(skill.canonical(data)), text)
        self.assertEqual(len(data["components"]), 2)
        self.assertEqual(skill.PP.project_address_component(data), "web")
        self.assertEqual([skill.PP.tenants(data, e) for e in ("dev", "hom")],
                         [["acme"], ["globex"]])
        self.assertIn('  "environments": { "dev": { "tenants": ["acme"] }, '
                      '"hom": { "tenants": ["globex"] } }\n', text)


# ---------------------------------------------------------------------------
# Stage 6.3b: the version of `hom`

COMMIT = "a" * 40


class TestHomVersion(unittest.TestCase):
    """check_declaration and Declaration.version_of: `hom` may hold the commit it runs,
    40 characters of 0-9 and a-f; `dev` may not."""

    def bad(self, data, words):
        with self.assertRaises(skill.PP.Invalid) as e:
            skill.PP.check_declaration(data, "1.26")
        self.assertEqual(str(e.exception), words)

    def test_a_version_in_hom_is_valid(self):
        for commit in (COMMIT, "0123456789abcdef0123456789abcdef01234567"):
            with self.subTest(commit=commit):
                d = hom_decl(["acme"], ["globex"])
                d["environments"]["hom"]["version"] = commit
                skill.PP.check_declaration(d, "1.26")
                self.assertEqual(skill.PP.Declaration(d).version_of("hom"), commit)
                self.assertIsNone(skill.PP.Declaration(d).version_of("dev"))
        d = hom_decl()
        d["environments"]["hom"] = {"version": COMMIT}
        skill.PP.check_declaration(d, "1.26")

    def test_a_version_in_dev_is_refused(self):
        d = hom_decl()
        d["environments"]["dev"]["version"] = COMMIT
        self.bad(d, "environments.dev has the unknown key version")
        d = decl([WEB], environments=True)
        d["environments"]["dev"]["version"] = COMMIT
        self.bad(d, "environments.dev has the unknown key version")

    def test_a_version_not_a_full_commit_is_refused(self):
        for value in ("a" * 39, "a" * 41, "A" * 40, "0123456789ABCDEF0123456789abcdef01234567",
                      "g" * 40, "aaaaaaa", "", COMMIT + "\n", " " + COMMIT[1:], 1, None,
                      True, [COMMIT]):
            with self.subTest(value=value):
                d = hom_decl()
                d["environments"]["hom"]["version"] = value
                self.bad(d, "environments.hom.version must be a full commit id of 40 "
                            "characters of 0-9 and a-f")

    def test_version_of_without_one(self):
        self.assertIsNone(skill.PP.Declaration(hom_decl()).version_of("hom"))
        self.assertIsNone(skill.PP.Declaration(decl([WEB], environments=True))
                          .version_of("hom"))
        self.assertIsNone(skill.PP.Declaration(decl([WEB])).version_of("hom"))

    def test_the_canonical_order_is_tenants_then_version(self):
        d = hom_decl(["acme"], ["globex"])
        d["environments"]["hom"] = {"version": COMMIT, "tenants": ["globex"]}
        c = skill.canonical(d)
        self.assertEqual(list(c["environments"]["hom"]), ["tenants", "version"])
        self.assertIn('  "environments": { "dev": { "tenants": ["acme"] }, "hom": { "tenants": '
                      '["globex"], "version": "%s" } }\n' % COMMIT, skill.canonical_text(c))
        d["environments"]["hom"] = {"version": COMMIT}
        self.assertIn('  "environments": { "dev": { "tenants": ["acme"] }, "hom": { "version": '
                      '"%s" } }\n' % COMMIT, skill.canonical_text(skill.canonical(d)))

    def test_the_example_with_version_is_valid_and_canonical(self):
        path = os.path.join(ROOT, "..", "..", "schemas", "examples", "with-version.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        skill.PP.check_declaration(data, "1.26")
        self.assertEqual(skill.canonical_text(skill.canonical(data)), text)
        self.assertEqual(skill.PP.Declaration(data).version_of("hom"), COMMIT)
        self.assertIn('  "environments": { "dev": { "tenants": ["acme"] }, '
                      '"hom": { "tenants": ["globex"], "version": "%s" } }\n' % COMMIT, text)

    def test_a_changed_version_is_a_change(self):
        d = hom_decl()
        e = copy.deepcopy(d)
        e["environments"]["hom"]["version"] = COMMIT
        self.assertEqual(skill.changes(skill.canonical(d), skill.canonical(e)),
                         ["environments.hom.version"])
        self.assertEqual(skill.changes(skill.canonical(e), skill.canonical(e)), [])


class TestHomVersionKept(Folder):
    """project-declare has no argument for the version and keeps it, whatever it writes."""

    def put_version(self, hom=None):
        d = hom_decl(["acme"], hom)
        d["environments"]["hom"]["version"] = COMMIT
        return self.put(skill.canonical_text(skill.canonical(d)))

    def hom(self):
        return json.loads(self.content())["environments"]["hom"]

    def test_kept_by_a_tenant_of_hom(self):
        self.put_version()
        r, _ = self.run_skill(environment="hom", tenant="globex")
        self.assertEqual(r.block["outputs"]["changes"], ["environments.hom.tenants"])
        self.assertEqual(self.hom(), {"tenants": ["globex"], "version": COMMIT})
        self.run_skill(environment="hom", tenant="globex", remove="yes")
        self.assertEqual(self.hom(), {"version": COMMIT})

    def test_kept_by_a_tenant_of_dev(self):
        self.put_version(["globex"])
        r, _ = self.run_skill(environment="dev", tenant="initech")
        self.assertEqual(r.block["outputs"]["changes"], ["environments.dev.tenants"])
        self.assertEqual(self.hom(), {"tenants": ["globex"], "version": COMMIT})

    def test_kept_by_environment_hom(self):
        text = self.put_version(["globex"])
        r, ctx = self.run_skill(environment="hom")
        self.assertEqual((r.status, ctx.files), ("unchanged", []))
        self.assertEqual(self.content(), text)
        r, _ = self.run_skill(environment="hom", cloudRoot="tst")
        self.assertEqual(r.block["outputs"]["changes"], ["cloud.root"])
        self.assertEqual(self.hom(), {"tenants": ["globex"], "version": COMMIT})

    def test_kept_by_a_component(self):
        self.put_version()
        r, _ = self.run_skill(component="api", stack="go")
        self.assertEqual(r.block["outputs"]["changes"], ["components.api"])
        self.assertEqual(self.hom(), {"version": COMMIT})
        self.run_skill(component="api", remove="yes")
        self.assertEqual(self.hom(), {"version": COMMIT})


class TestHom(Folder):
    """project-declare by the table of stage 6.3a."""

    def environments(self):
        return json.loads(self.content())["environments"]

    def updated(self, changes, **args):
        r, _ = self.run_skill(**args)
        self.assertEqual(r.status, "updated", r.lines)
        self.assertEqual(r.block["outputs"]["changes"], changes)
        return r

    # environment=hom
    def test_environment_hom_adds_it_after_dev(self):
        self.put(decl([WEB], environments=True))
        self.updated(["environments.hom"], environment="hom")
        self.assertEqual(list(self.environments()), ["dev", "hom"])
        self.assertEqual(self.environments(), {"dev": {}, "hom": {}})
        self.assertIn('  "environments": { "dev": {}, "hom": {} }\n', self.content())

    def test_environment_hom_needs_dev(self):
        self.put(decl([WEB]))
        self.failed(skill.HOM_NEEDS_DEV, environment="hom")
        os.remove(PATH)
        r = self.failed(name="demo", owner="example-org", description="Demo project",
                        environment="hom")
        self.assertEqual(r.lines, [skill.HOM_NEEDS_DEV])

    def test_environment_hom_already_declared_changes_nothing(self):
        text = self.put(skill.canonical_text(skill.canonical(hom_decl(["acme"], ["globex"]))))
        r, ctx = self.run_skill(environment="hom")
        self.assertEqual((r.status, ctx.files), ("unchanged", []))
        self.assertEqual(self.content(), text)

    # tenant= with environment=dev or hom
    def test_a_tenant_goes_to_the_environment_named(self):
        self.put(hom_decl())
        self.updated(["environments.hom.tenants"], environment="hom", tenant="globex")
        self.assertEqual(self.environments(), {"dev": {}, "hom": {"tenants": ["globex"]}})
        self.updated(["environments.dev.tenants"], environment="dev", tenant="acme")
        self.assertEqual(self.environments(), {"dev": {"tenants": ["acme"]},
                                               "hom": {"tenants": ["globex"]}})
        self.updated(["environments.hom.tenants"], environment="hom", tenant="globex",
                     remove="yes")
        self.assertEqual(self.environments(), {"dev": {"tenants": ["acme"]}, "hom": {}})

    def test_a_tenant_of_hom_adds_hom_beside_dev(self):
        self.put(decl([dict(WEB, address="project")], environments=True))
        self.updated(["environments.hom"], environment="hom", tenant="globex")
        self.assertEqual(self.environments(), {"dev": {}, "hom": {"tenants": ["globex"]}})

    def test_the_limit_of_tenants_is_per_environment(self):
        twenty = ["t%d" % i for i in range(skill.PP.MAX_TENANTS)]
        self.put(hom_decl(dev=twenty))
        self.updated(["environments.hom.tenants"], environment="hom", tenant="more")
        self.put(hom_decl(hom=twenty))
        self.failed(skill.TENANT_LIMIT % ("more", 21, "hom", 20), environment="hom",
                    tenant="more")
        self.updated(["environments.dev.tenants"], environment="dev", tenant="more")

    def test_the_address_project_is_judged_per_environment(self):
        self.put(hom_decl(components=[WEB]))
        self.failed(skill.TENANT_NEEDS_ADDRESS % "globex", environment="hom", tenant="globex")
        self.put(hom_decl(hom=["globex"]))
        for value in ("component", "no"):
            self.failed(skill.ADDRESS_HOLDS_TENANTS % (value, "web", "hom", "hom"),
                        component="web", address=value)
        self.put(hom_decl(dev=["acme"], hom=["globex"]))
        self.failed(skill.ADDRESS_HOLDS_TENANTS % ("no", "web", "dev", "dev"),
                    component="web", address="no")
        # The last tenant of hom taken out with the address in the same call.
        self.put(hom_decl(hom=["globex"]))
        self.updated(["components.web", "environments.hom.tenants"], environment="hom",
                     tenant="globex", remove="yes", component="web", address="component")

    # environment=dev remove=yes while hom is declared
    def test_dev_is_not_taken_out_before_hom(self):
        self.put(hom_decl())
        self.failed(skill.REMOVE_DEV_BEFORE_HOM, environment="dev", remove="yes")
        self.assertEqual(skill.REMOVE_DEV_BEFORE_HOM,
                         "The environment hom is declared: dev is not taken out before it.")


    # a component's remove=yes, address, public, database
    def test_a_component_s_keys_hold_for_both_environments(self):
        self.put(hom_decl(components=[WEB, dict(WEB, name="api", path="api")]))
        r = self.updated(["components.api"], component="api", public="yes")
        self.assertIn(skill.COMPONENT_PUBLIC_LINE % ("api", "api"), r.lines)
        self.updated(["components.web"], component="web", database="yes")
        self.updated(["components.web"], component="web", address="project")
        self.updated(["components.api"], component="api", remove="yes")
        self.assertEqual(self.environments(), {"dev": {}, "hom": {}})
        self.put(hom_decl(hom=["globex"], components=[dict(WEB, address="project"),
                                                       dict(WEB, name="api", path="api")]))
        self.failed(skill.REMOVE_ADDRESS_HOLDER % ("web", "hom", "hom"), component="web",
                    remove="yes")

    def test_the_canonical_form_writes_dev_before_hom(self):
        d = hom_decl(["acme"], ["globex"])
        d["environments"] = {"hom": d["environments"]["hom"], "dev": d["environments"]["dev"]}
        out = skill.canonical(d)
        self.assertEqual(list(out["environments"]), ["dev", "hom"])
        self.assertIn('  "environments": { "dev": { "tenants": ["acme"] }, '
                      '"hom": { "tenants": ["globex"] } }\n', skill.canonical_text(out))


# ---------------------------------------------------------------------------
# Stage 6.3c: `environment=hom remove=yes`

KEPT = [dict(WEB, name="api", path="services/api", database=True),
        dict(WEB, address="project", public=True)]


class TestHomRemoval(Folder):
    """`environment=hom remove=yes` takes `hom` out, with its tenants and its version, and
    nothing else."""

    def dev_alone(self):
        d = decl(copy.deepcopy(KEPT), environments=True)
        d["environments"] = {"dev": {"tenants": ["acme"]}}
        return skill.canonical_text(skill.canonical(d))

    def with_hom(self, tenants=None, version=None):
        d = json.loads(self.dev_alone())
        d["environments"]["hom"] = {"tenants": tenants} if tenants else {}
        if version:
            d["environments"]["hom"]["version"] = version
        return self.put(skill.canonical_text(skill.canonical(d)))

    def removed(self):
        r, ctx = self.run_skill(environment="hom", remove="yes")
        self.assertEqual(r.status, "updated", r.lines)
        self.assertEqual(r.block["outputs"]["changes"], ["environments.hom"])
        self.assertEqual(len(ctx.files), 1)
        return r

    def test_the_sentences(self):
        self.assertEqual(skill.ENVIRONMENT_LEFT_TENANTS % ("hom", "`globex`"),
                         "The environment `hom` left the declaration, with its tenants: "
                         "`globex`.")
        self.assertEqual(skill.ENVIRONMENT_LEFT % "hom",
                         "The environment `hom` left the declaration.")
        self.assertEqual(skill.VERSION_LEFT % COMMIT[:7],
                         "The version aaaaaaa promoted to hom left with it.")
        self.assertEqual(skill.REMOVE_ENVIRONMENT_LINE,
                         "Nothing is removed in the cloud by this: /aleogr:project-apply "
                         "confirm=yes proposes the change, and after the merge shows what "
                         "it would remove.")
        self.assertFalse(hasattr(skill, "REMOVE_HOM"))

    def test_the_answer_with_tenants(self):
        self.with_hom(["globex", "initech"])
        r = self.removed()
        tail = r.lines[r.lines.index("```", 3) + 1:]
        self.assertEqual(tail, ["", "The environment `hom` left the declaration, with its "
                                "tenants: `globex`, `initech`.", "",
                                skill.REMOVE_ENVIRONMENT_LINE])

    def test_the_answer_with_a_version(self):
        self.with_hom(version=COMMIT)
        r = self.removed()
        tail = r.lines[r.lines.index("```", 3) + 1:]
        self.assertEqual(tail, ["", "The environment `hom` left the declaration.",
                                "The version aaaaaaa promoted to hom left with it.", "",
                                skill.REMOVE_ENVIRONMENT_LINE])
        self.with_hom(["globex"], COMMIT)
        r = self.removed()
        tail = r.lines[r.lines.index("```", 3) + 1:]
        self.assertEqual(tail, ["", "The environment `hom` left the declaration, with its "
                                "tenants: `globex`.",
                                "The version aaaaaaa promoted to hom left with it.", "",
                                skill.REMOVE_ENVIRONMENT_LINE])

    def test_the_components_keep_their_keys(self):
        self.with_hom(["globex"], COMMIT)
        self.removed()
        d = json.loads(self.content())
        self.assertEqual(d["components"], KEPT)
        self.assertEqual(d["cloud"], {"provider": "gcp", "region": "us-central1"})
        self.assertEqual(d["environments"], {"dev": {"tenants": ["acme"]}})

    def test_the_file_with_dev_alone_is_the_file_before_hom(self):
        before = self.dev_alone()
        self.put(before)
        self.run_skill(environment="hom")
        self.run_skill(environment="hom", tenant="globex")
        self.assertNotEqual(self.content(), before)
        self.removed()
        self.assertEqual(self.content(), before)
        for tenants, version in ((None, None), (["globex"], None), (None, COMMIT),
                                 (["globex", "initech"], COMMIT)):
            with self.subTest(tenants=tenants, version=version):
                self.with_hom(tenants, version)
                self.removed()
                self.assertEqual(self.content(), before)

    def test_the_root_and_the_notes_stay(self):
        d = json.loads(self.dev_alone())
        d["cloud"]["root"] = "tst"
        d["notes"] = "kept"
        before = skill.canonical_text(skill.canonical(d))
        d["environments"]["hom"] = {"tenants": ["globex"]}
        self.put(skill.canonical_text(skill.canonical(d)))
        self.removed()
        self.assertEqual(self.content(), before)

    def test_hom_not_declared_is_nothing_to_do(self):
        for text in (self.dev_alone(), json.dumps(decl([WEB]), indent=2) + "\n"):
            with self.subTest(text=text[-40:]):
                self.put(text)
                r, ctx = self.run_skill(environment="hom", remove="yes")
                self.assertEqual((r.status, ctx.files), ("unchanged", []))
                self.assertEqual(r.lines, [skill.REMOVE_ENVIRONMENT_NOT_DECLARED % "hom"])
                self.assertEqual(r.lines, ["The declaration has no environment `hom`: "
                                           "nothing to do."])
                self.assertEqual(self.content(), text)

    def test_another_argument_is_refused(self):
        self.with_hom(["globex"])
        self.failed(skill.REMOVE_ENVIRONMENT_ALONE % ("hom", "`cloudRoot`"),
                    environment="hom", remove="yes", cloudRoot="tst")
        self.failed(skill.REMOVE_VALUE % "no", environment="hom", remove="no")

    def test_dev_after_hom_left(self):
        self.with_hom(["globex"], COMMIT)
        self.failed(skill.REMOVE_DEV_BEFORE_HOM, environment="dev", remove="yes")
        self.removed()
        r, _ = self.run_skill(environment="dev", remove="yes")
        self.assertEqual(r.status, "updated", r.lines)
        self.assertEqual(r.block["outputs"]["changes"],
                         ["components.api", "components.web", "environments.dev"])
        self.assertNotIn("environments", json.loads(self.content()))


if __name__ == "__main__":
    unittest.main()
