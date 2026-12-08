"""Unit tests of project-plan's rules, the cases no scenario covers.

gather() is given a caller that answers each invocation from canned result objects and
records it, so no command and no provider runs; the declaration is written in a
temporary folder. The scenarios project-plan-* cover the rest, in the direct mode.
"""

import copy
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
from helpers import called_commands, run_with_other_suite  # noqa: E402

PLUGIN = "aleogr"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "project-plan")
TC = skill.TC
# The end of the line of what is no longer declared (stage 5c), pinned word for word.
OWNER_ONLY = " For the owner, in a terminal: nothing here is run or offered by Claude Code."

PID = "aleogr-dev-demo-ab12"
with open(os.path.join(ROOT, "defaults.json"), encoding="utf-8") as _f:
    SERVICES = json.load(_f)["project"]["services"]
SHARED = "aleogr-shared-ab12"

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


def decl(components=None, environments=False, **extra):
    d = copy.deepcopy(BASE)
    if components is not None:
        d["components"] = components
    if environments:
        d["cloud"] = {"provider": "gcp", "region": "us-central1"}
        d["environments"] = {"dev": {}}
    d.update(extra)
    return d


WEB = {"name": "web", "stack": "go", "path": "web", "version": "1.27"}
WEB_DB = dict(WEB, database=True)


def res(status="unchanged", answer=(), pending=(), data=None, **outputs):
    r = {"status": status, "outputs": outputs, "answer": list(answer),
         "pending": list(pending)}
    if data is not None:
        r["data"] = data
    return r


def describe(**over):
    o = {"exists": True, "id": 1, "ownerId": 2, "url": "https://github.com/example-org/demo",
         "visibility": "private", "defaultBranch": "main", "description": "Demo project",
         "topics": ["aleogr-demo", "sample"],
         "settings": dict(BASE["repo"]["settings"]),
         "protection": {"state": "protected", "matches": True}}
    o.update(over)
    return res(**o)


def everything(components=True, database=False):
    """Every invocation answering "as declared", for a declaration with environments."""
    names = (["web"] if components else [])
    services = [{"component": n, "exists": True, "differences": [], "placeholder": False,
                 "url": "https://demo-%s.run.app" % n} for n in names]
    return {
        "github_repo-describe": describe(),
        "github_checkout-setup": res(state="equal", reason=None),
        "github_pull-request-open": res(folder="ready", changed=[], openPullRequest=None),
        "go_setup": res(route="not-asked", modules="not-asked"),
        "gcp_environment-describe": res(exists=True, billingLinked=True, projectId=PID,
                                        enabledServices=SERVICES + ["sqladmin.googleapis.com"]),
        "gcp-artifact-registry_registry-describe": res(
            exists=True, otherRegions=[], format="DOCKER",
            cleanup={"keep": 5, "deletesTheRest": True, "dryRun": False, "rules": 2},
            push=["serviceAccount:demo-ci@%s.iam.gserviceaccount.com" % PID],
            imagePath="us-central1-docker.pkg.dev/%s/demo" % PID),
        "gcp_ci-identity-setup": res(
            account="demo-ci@%s.iam.gserviceaccount.com" % PID,
            ciVariables={"GCP_PROJECT_ID": PID, "GCP_WIF_PROVIDER": "projects/1/p",
                         "GCP_CI_ACCOUNT": "demo-ci@%s.iam.gserviceaccount.com" % PID}),
        "gcp_login-describe": res(prepared=True, readable=True),
        "gcp_deploy-describe": res(services=services, missing=[], differing=[], waiting=[]),
        "gcp-cloud-sql_database-describe": res(instanceState="running", databaseExists=True,
                                               users=[{"user": True, "client": True,
                                                       "instanceUser": True}], read=True),
        "github_variables-set": res(set=[], already=["GCP_PROJECT_ID"]),
        "github_ci-setup": res(local="as-declared", inRepository=True),
        # Stage 5b: the mappings of the GCP project, read for every declaration with an
        # environment whose services have no action (none here).
        "gcp_address-list": res(mappings=[]),
        # Stage 6.1b: every service of the GCP project of dev, read whenever step 13
        # runs; the declared ones are as the plan reads them already.
        "gcp_deploy-list": res(services=[run_service(n) for n in names], policyUnread=[],
                               accounts=[]),
        # Stage 6.1c-1, step 13f: the declared components without the database hold no
        # role, the instance is stopped, and the repository holds the declared images.
        "gcp-cloud-sql_access-remove": access_removing(),
        "gcp-cloud-sql_database-remove": database_removing(),
        "gcp-artifact-registry_images-remove": images_removing(),
    }


def access_removing(roles=None, users=None, state="stopped", status=None):
    """gcp-cloud-sql_access-remove's answer in mode=plan: `roles` {component: state, or
    (state, roles)} for part=roles (absent when not named), `users` {component: state}
    for part=users (absent when not named), read only while `state` is running."""
    roles, users = roles or {}, users or {}

    def answer(args):
        assert args["mode"] == "plan", args
        names = args["components"].split(",")
        items = []
        for n in names:
            if args["part"] == "roles":
                x = roles.get(n, "absent")
                x, held = x if isinstance(x, tuple) else (
                    x, ["roles/cloudsql.client", "roles/cloudsql.instanceUser"]
                    if x != "absent" else [])
                items.append({"component": n, "state": x, "roles": held})
            elif state == "running":
                items.append({"component": n, "state": users.get(n, "absent")})
            else:
                items.append({"component": n, "state": "not-read"})
        words = [x["state"] for x in items]
        st = status or ("blocked" if "needs attention" in words
                        else "would-remove" if "removable" in words else "unchanged")
        o = {"part": args["part"],
             "instanceState": state if args["part"] == "users" else None,
             "read": args["part"] == "roles" or state == "running", "components": items}
        for word, key in (("removable", "removable"), ("removed", "removed"),
                          ("absent", "absent"), ("needs attention", "needsAttention"),
                          ("kept", "kept"), ("failed", "failed"), ("not-read", "notRead")):
            o[key] = [x["component"] for x in items if x["state"] == word]
        return res(st, **o)
    return answer


def database_removing(state="absent", instance="running", copies="as declared"):
    """gcp-cloud-sql_database-remove's answer in mode=plan."""
    def answer(args):
        assert args["mode"] == "plan", args
        db = "%s_%s" % (args["project"].replace("-", "_"), args["environment"])
        st = ("unchanged" if state in ("absent", "not-read") else "would-remove")
        if state in ("removable", "not-read") and copies != "as declared":
            st = "blocked"
        return res(st, database=db, instanceState=instance, state=state,
                   copies=None if state == "absent" else copies, copy=None, keptUntil=None)
    return answer


def images_removing(packages=None, others=()):
    """gcp-artifact-registry_images-remove: `packages` the repository's (by default, the
    declared components'), `others` names that are not a component's."""
    def answer(args):
        declared = [n for n in args.get("declared", "").split(",") if n]
        found = set(declared if packages is None else packages)
        if args.get("list") == "yes":
            return res(repository="present", components=[], removable=[], removed=[],
                       absent=[], failed=[],
                       undeclaredPackages=sorted(n for n in found if n not in declared),
                       otherPackages=sorted(others))
        assert args["mode"] == "plan", args
        names = args["components"].split(",")
        assert not set(names) & set(declared), args
        items = [{"component": n, "state": "removable" if n in found else "absent"}
                 for n in names]
        return res("would-remove" if any(x["state"] == "removable" for x in items)
                   else "unchanged", repository="present", components=items,
                   removable=[x["component"] for x in items if x["state"] == "removable"],
                   removed=[], absent=[x["component"] for x in items
                                       if x["state"] == "absent"], failed=[],
                   undeclaredPackages=None, otherPackages=None)
    return answer


def run_service(component, tooling=True, database=False, name=None, public=None):
    """An entry of gcp_deploy-list's `services`."""
    return {"name": name or "demo-%s" % component,
            "component": component if tooling else None, "tooling": tooling,
            "database": database, "publicMembers": None if tooling else public}


class FakeCaller(object):
    def __init__(self, cwd, answers, tools=None):
        self._cwd = cwd
        self.answers = answers  # skill -> result, or a list of results (one per call)
        self.tools_state = tools or {}
        self.calls = []

    def call(self, command, skill_name, args):
        for k, v in args.items():
            assert isinstance(v, str), (skill_name, k, v)
        self.calls.append((skill_name, dict(args)))
        a = self.answers[skill_name]
        if isinstance(a, list):
            return copy.deepcopy(a.pop(0))
        if callable(a):
            return a(args)
        return copy.deepcopy(a)

    absent = None  # the failure of a required command that is not installed

    def suites(self, commands, required=()):
        assert self.calls == [], self.calls  # the versions, before the first read
        self.suites_asked = list(commands)
        self.required_asked = list(required)
        return self.absent

    def tools(self, command):
        self.calls.append(("tools-check", {"command": command}))
        state = self.tools_state.get(command, "ok")
        fix = None if state == "ok" else {"gh": "gh auth login", "gcloud": "gcloud auth login",
                                          "go": TC.GO_FIX}[command]
        return TC.Check("local", {"name": command, "command": command, "state": state,
                                  "fix": fix})

    def cwd(self):
        return self._cwd

    def defaults_path(self):
        return os.path.join(ROOT, "defaults.json")

    def skills(self):
        return [c[0] for c in self.calls]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, ".aleogr"))
        # The settings file of Claude Code, as the tooling writes it: a folder without
        # it is TestSettingsFile's.
        os.makedirs(os.path.join(self.dir, ".claude"))
        with open(os.path.join(self.dir, skill.SETTINGS_FILE), "w") as f:
            f.write(skill.SETTINGS_CONTENT)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, data, path=".aleogr/project.json"):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def plan(self, data, answers, args=None, tools=None):
        if data is not None:
            self.write(data)
        caller = FakeCaller(self.dir, answers, tools)
        p = skill.decide(skill.gather(args or {}, caller))
        return p, caller

    def rows(self, p):
        return {i: (s, a) for i, s, a in p.items}


# ---------------------------------------------------------------------------
# The declaration's rules


class TestDeclarationRules(unittest.TestCase):
    def bad(self, d, words):
        with self.assertRaises(skill.Invalid) as e:
            skill.check_declaration(d, "1.26")
        self.assertIn(words, str(e.exception))

    def test_valid(self):
        self.assertFalse(skill.check_declaration(decl(), "1.26"))
        self.assertTrue(skill.check_declaration(
            decl([WEB_DB], environments=True, notes="free text"), "1.26"))
        self.assertFalse(skill.check_declaration(decl([]), "1.26"))
        d = decl(environments=True)
        d["cloud"]["root"] = "tst"
        skill.check_declaration(d, None)

    def test_unknown_keys_at_any_level(self):
        self.bad(dict(decl(), extra=1), "the top level has the unknown key extra")
        d = decl([dict(WEB, color="x")])
        self.bad(d, "components[0] has the unknown key color")
        d = decl(environments=True)
        d["cloud"]["zone"] = "a"
        self.bad(d, "cloud has the unknown key zone")
        d = decl()
        d["repo"]["settings"]["forks"] = True
        self.bad(d, "repo.settings has the unknown key forks")

    def test_top_level(self):
        self.bad([], "not a JSON object")
        d = decl()
        del d["repo"]
        self.bad(d, "lacks the key repo")
        self.bad(dict(decl(), version=2), "version")
        self.bad(dict(decl(), version=True), "version")
        self.bad(dict(decl(), version="1"), "version")
        self.bad(dict(decl(), **{"$schema": 1}), "$schema")
        self.bad(dict(decl(), notes=3), "notes")

    def test_name(self):
        for name in ("", "Demo", "1demo", "demo-", "abcdefghijklmno", 5):
            with self.subTest(name=name):
                self.bad(dict(decl(), name=name), "name must have")
        for name in ("test", "shared", "test-x"):
            with self.subTest(name=name):
                self.bad(dict(decl(), name=name), "reserved")
        skill.check_declaration(dict(decl(), name="abcdefghijklmn"), None)

    def test_repo(self):
        def with_repo(**over):
            d = decl()
            d["repo"].update(over)
            return d
        self.bad(with_repo(provider="gitlab"), "repo.provider")
        for owner in ("-a", "a-", "a" * 40, "a_b"):
            self.bad(with_repo(owner=owner), "repo.owner")
        for name in (".", "..", "a b", "a" * 101, ""):
            self.bad(with_repo(name=name), "repo.name")
        self.bad(with_repo(visibility="internal"), "repo.visibility")
        for desc in ("", "a" * 351, "two\nlines", 'a "quote"', "a `tick`", "$x", "a\\b",
                     "“x”", "„x"):
            with self.subTest(desc=desc):
                self.bad(with_repo(description=desc), "repo.description")
        skill.check_declaration(with_repo(description="a" * 350), None)

    def test_topics(self):
        def with_topics(t):
            d = decl()
            d["repo"]["topics"] = t
            return d
        self.bad(with_topics("x"), "list of strings")
        self.bad(with_topics(["a", "a"]), "repeated")
        self.bad(with_topics(["-a"]), "the topic -a")
        self.bad(with_topics(["a" * 51]), "the topic")
        self.bad(with_topics(["aleogr-demo"]), "derived")
        d = decl()
        del d["repo"]["topics"]
        skill.check_declaration(d, None)
        skill.check_declaration(with_topics(["1x", "aleogr-other"]), None)

    def test_settings(self):
        d = decl()
        d["repo"]["settings"]["wiki"] = "false"
        self.bad(d, "repo.settings.wiki is not a JSON boolean")
        d = decl()
        del d["repo"]["settings"]["issues"]
        self.bad(d, "repo.settings lacks the key issues")
        d = decl()
        d["repo"]["settings"].update(mergeCommit=False, squash=False, rebase=False)
        self.bad(d, "none of mergeCommit, squash and rebase")

    def test_components(self):
        self.bad(decl({"a": 1}), "components is not a list")
        for name in ("changes", "ci", "deploy-web", "true", "off", "Web", "1web",
                     "a" * 21):
            with self.subTest(name=name):
                self.bad(decl([dict(WEB, name=name)]), "name")
        self.bad(decl([WEB, dict(WEB, path="other")]), "two components are named web")
        self.bad(decl([dict(WEB, stack="rust")]), "stack")
        for path in ("/web", "web/", "a//b", ".github", "a/..", "-x", "a.", "A"):
            with self.subTest(path=path):
                self.bad(decl([dict(WEB, path=path)]), "path")
        self.bad(decl([WEB, dict(WEB, name="api")]), "two components have the path web")
        self.bad(decl([WEB, dict(WEB, name="api", path="web/api")]), "inside")
        self.bad(decl([dict(WEB, name="api", path="web/api"), WEB]), "inside")
        skill.check_declaration(decl([WEB, dict(WEB, name="api", path="webapi")]), None)
        for version in ("1.27.4", "1", "v1.27", "1.21", "1.9"):
            with self.subTest(version=version):
                self.bad(decl([dict(WEB, version=version)]), "version")
        for version in ("1.22", "2.0", "1.100"):
            skill.check_declaration(decl([dict(WEB, version=version)]), None)

    def test_database(self):
        self.bad(decl([dict(WEB, database="true")], environments=True), "JSON boolean")
        self.bad(decl([WEB_DB]), "needs cloud and environments")
        self.bad(decl([dict(WEB_DB, version="1.25")], environments=True), "needs Go 1.26")
        skill.check_declaration(decl([dict(WEB_DB, version="1.26")], environments=True),
                                "1.26")
        # false needs nothing, and the defaults are read only for true.
        skill.check_declaration(decl([dict(WEB, database=False)]),
                                lambda: self.fail("defaults read"))

    def test_public(self):
        for value in (True, False):
            skill.check_declaration(decl([dict(WEB, public=value)], environments=True),
                                    lambda: self.fail("defaults read"))
        # With the database and an address, or with neither: it needs no address.
        skill.check_declaration(decl([dict(WEB_DB, address="project", public=True),
                                      dict(WEB, name="api", path="api", public=True)],
                                     environments=True), "1.26")
        for value in ("true", "yes", "no", "", 1, 0, None, ["web"], {"dev": True}):
            self.bad(decl([dict(WEB, public=value)], environments=True),
                     "the key public of the component web is not a JSON boolean")
        self.bad(decl([dict(WEB, public=True)]),
                 "the component web is public, which needs cloud and environments")
        d = decl([dict(WEB, public=True)], environments=True)
        del d["environments"]
        self.bad(d, "the component web is public, which needs cloud and environments")
        # false needs nothing.
        skill.check_declaration(decl([dict(WEB, public=False)]),
                                lambda: self.fail("defaults read"))

    def test_address(self):
        api = dict(WEB, name="api", path="api")
        for value in ("project", "component"):
            skill.check_declaration(decl([dict(WEB, address=value)], environments=True),
                                    lambda: self.fail("defaults read"))
        skill.check_declaration(decl([dict(WEB_DB, address="project"),
                                      dict(api, address="component"),
                                      dict(api, name="job", path="job", address="component")],
                                     environments=True), "1.26")
        for value in ("yes", "no", "", "Project", "host", True, False, None, 1,
                      ["project"], {"project": True}):
            self.bad(decl([dict(WEB, address=value)], environments=True),
                     "the address of the component web must be project or component")
        for value in ("project", "component"):
            self.bad(decl([dict(WEB, address=value)]),
                     "the component web has an address, which needs cloud and environments")
        d = decl([dict(WEB, address="component")], environments=True)
        del d["environments"]
        self.bad(d, "needs cloud and environments")
        self.bad(decl([dict(api, address="project"), dict(WEB, address="project")],
                      environments=True),
                 "the components api and web both have the address project: at most one "
                 "component has it")

    def test_cloud_and_environments(self):
        d = decl(environments=True)
        d["cloud"]["provider"] = "aws"
        self.bad(d, "cloud.provider")
        for region in ("us_central1", "US-central1", "us-central", "uscentral1"):
            d = decl(environments=True)
            d["cloud"]["region"] = region
            self.bad(d, "cloud.region")
        d = decl(environments=True)
        d["cloud"]["root"] = "prd"
        self.bad(d, "cloud.root")
        self.bad(dict(decl(), environments={"dev": {}}), "environments needs cloud")
        self.bad(dict(decl(environments=True), environments={}), "at least one key")
        self.bad(dict(decl(environments=True), environments={"dev": {}, "prd": {}}),
                 "unknown key prd")
        self.bad(dict(decl(environments=True), environments={"hom": {}}),
                 "environments.hom needs environments.dev")
        self.bad(dict(decl(environments=True), environments={"dev": {"x": 1}}),
                 "environments.dev has the unknown key x")
        self.bad(dict(decl(environments=True), name="ab"), "at least three")
        skill.check_declaration(dict(decl(), cloud={"provider": "gcp",
                                                    "region": "us-central1"}), None)
        # <name>-<component> has 6 to 30 characters.
        self.bad(decl([dict(WEB, name="a" * 20)], environments=True, name="abcdefghijkl"),
                 "6 to 30")
        self.bad(decl([dict(WEB, name="w")], environments=True, name="abc"), "6 to 30")
        self.bad(decl([dict(WEB, name="web-")], environments=True), "ends with -")

    def test_layout_does_not_matter(self):
        text = json.dumps(decl([WEB]), indent=7, sort_keys=True)
        skill.check_declaration(skill.parse_json(text), None)
        with self.assertRaises(ValueError):
            skill.parse_json('{"version": NaN}')


class TestArguments(unittest.TestCase):
    def test_rules(self):
        self.assertIsNone(skill.validate_args({}))
        self.assertIsNone(skill.validate_args({"projectId": PID, "readCloud": "yes"}))
        self.assertIn("projectId", skill.validate_args({"projectId": "Bad"}))
        self.assertIn("projectId", skill.validate_args({"projectId": "abcde"}))
        self.assertIn("projectId", skill.validate_args({"projectId": "abcdef-"}))
        self.assertIn("readCloud", skill.validate_args({"readCloud": "no"}))


# ---------------------------------------------------------------------------
# The hosts of a declaration: one rule in code (host, declared_hosts).


class TestDeclaredHosts(unittest.TestCase):
    def test_the_naming_rule(self):
        self.assertEqual(skill.host("demo", "web", "project", "dev", "example.dev"),
                         "demo-dev.example.dev")
        self.assertEqual(skill.host("demo", "web", "component", "dev", "example.dev"),
                         "demo-web-dev.example.dev")
        self.assertEqual(skill.host("my-app", "status-page", "component", "hom", "a.example"),
                         "my-app-status-page-hom.a.example")
        for value in (None, "", "yes", True):
            with self.assertRaises(ValueError):
                skill.host("demo", "web", value, "dev", "example.dev")

    def test_the_hosts_in_the_declarations_order(self):
        d = decl([dict(WEB, address="component"),
                  dict(WEB, name="job", path="job"),
                  dict(WEB, name="admin", path="admin", address="project")],
                 environments=True)
        want = [("web", "demo-web-dev.example.dev", "demo-web"),
                ("admin", "demo-dev.example.dev", "demo-admin")]
        self.assertEqual(skill.declared_hosts(d, "dev", "example.dev"), want)
        self.assertEqual(skill.declared_hosts(skill.Declaration(d), "dev", "example.dev"),
                         want)
        for row in skill.declared_hosts(d, "dev", "example.dev"):
            self.assertIsInstance(row, tuple)

    def test_no_address_no_host(self):
        self.assertEqual(skill.declared_hosts(decl(), "dev", "example.dev"), [])
        self.assertEqual(skill.declared_hosts(decl([WEB_DB], environments=True), "dev",
                                              "example.dev"), [])

    def test_every_host_is_one_the_shapes_accept(self):
        # The longest names the rules allow: 14, 20 and 3 characters, 39 in the label.
        d = decl([dict(WEB, name="c" + "o" * 19, address="component")], environments=True,
                 name="p" + "r" * 13)
        (_, host, service), = skill.declared_hosts(d, "dev", "example.dev")
        self.assertEqual(len(host.split(".")[0]), 39)
        self.assertIsNotNone(re.fullmatch(common.HOST_RE, host))
        self.assertIsNone(common.record_body_refusal(
            common.record_body(host, d["name"])))
        self.assertEqual(service, d["name"] + "-" + d["components"][0]["name"])

    def test_the_domain_of_the_defaults(self):
        with open(os.path.join(ROOT, "defaults.json"), encoding="utf-8") as f:
            domain = json.load(f)["domain"]
        d = decl([dict(WEB, address="project")], environments=True)
        self.assertEqual(skill.declared_hosts(d, "dev", domain),
                         [("web", "demo-dev." + domain, "demo-web")])

    def test_project_declare_and_the_plan_use_the_one_rule(self):
        declare = load_skill(PLUGIN, "project-declare")
        # project-declare has no rules of its own: it loads this very file.
        self.assertEqual(os.path.realpath(declare.PP.__file__),
                         os.path.realpath(skill.__file__))
        with open(declare.__file__, encoding="utf-8") as f:
            self.assertIn("PP.check_declaration(", f.read())
        self.assertEqual(declare.PP.ADDRESS_VALUES, skill.ADDRESS_VALUES)
        self.assertEqual(declare.ADDRESS_ARGS, ("project", "component", "no"))


# ---------------------------------------------------------------------------
# The database's settings: one rule in code (database_settings), used by both commands.
# Until part 3a it was a paragraph that project-plan/SKILL.md and project-apply/SKILL.md
# had to hold byte for byte; both skills are commands now, and the rule is pinned here.


class TestDatabaseSettings(unittest.TestCase):
    def test_one_rule_for_both_commands(self):
        # project-apply builds the settings only through this function, never a copy.
        path = os.path.join(ROOT, "scripts", "skills", "project_apply.py")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("PP.database_settings(", text)
        for name in ("DB_INSTANCE", "DB_NAME", "DB_USER"):
            self.assertNotIn(name, text)

    def test_each_sentence_of_the_rule(self):
        one = skill.database_settings("demo", ["web"], SHARED, "us-central1",
                                      "aleogr-shared", PID).split(";")
        # Exactly three settings, each <NAME>=<value>, after `<c>:`.
        self.assertEqual(one, [
            # the shared instance's connection name
            "web:DB_INSTANCE=%s:us-central1:aleogr-shared" % SHARED,
            # <project>_<environment>
            "web:DB_NAME=demo_dev",
            # the database user of the component's service account
            "web:DB_USER=demo-web@%s.iam" % PID])
        # Every `-` of the project's name is written `_` in the database's name only.
        got = skill.database_settings("my-app", ["web"], SHARED, "r", "i", PID)
        self.assertIn("web:DB_NAME=my_app_dev", got)
        self.assertIn("web:DB_USER=my-app-web@%s.iam" % PID, got)
        # The environment is part of the database's name.
        self.assertIn("web:DB_NAME=demo_hom",
                      skill.database_settings("demo", ["web"], SHARED, "r", "i", PID, "hom"))

    def test_settings(self):
        got = skill.database_settings("my-app", ["web", "api"], SHARED, "us-central1",
                                      "aleogr-shared", PID)
        self.assertEqual(got, ";".join([
            "api:DB_INSTANCE=%s:us-central1:aleogr-shared" % SHARED,
            "api:DB_NAME=my_app_dev",
            "api:DB_USER=my-app-api@%s.iam" % PID,
            "web:DB_INSTANCE=%s:us-central1:aleogr-shared" % SHARED,
            "web:DB_NAME=my_app_dev",
            "web:DB_USER=my-app-web@%s.iam" % PID]))
        self.assertEqual(skill.database_settings("demo", [], SHARED, "r", "i", PID), "")


# ---------------------------------------------------------------------------
# The steps


class TestSteps(Base):
    def test_arguments_fail_before_any_invocation(self):
        p, c = self.plan(decl(), {}, args={"readCloud": "maybe"})
        self.assertEqual((p.status, c.calls), ("failed", []))
        self.assertEqual(p.pending, [{"item": "arguments", "reason": "manual",
                                      "how": "readCloud is not valid: it must be yes"}])
        self.assertEqual(p.outputs["project"], "demo")
        self.assertEqual(p.outputs["items"], [])
        self.assertIsNone(p.outputs["repositoryEnvironments"])

    def test_no_declaration(self):
        shutil.rmtree(os.path.join(self.dir, ".aleogr"))
        p, c = self.plan(None, {})
        self.assertEqual((p.status, c.calls), ("failed", []))
        self.assertEqual(p.failure.sentence, skill.NO_DECLARATION)
        self.assertEqual((p.outputs["project"], p.outputs["repository"],
                          p.outputs["visibility"], p.outputs["exposes"]),
                         (None, None, None, False))

    def test_defaults_missing_a_value(self):
        self.write(decl([WEB_DB], environments=True))
        caller = FakeCaller(self.dir, {})
        caller.defaults_path = lambda: os.path.join(self.dir, "nothing.json")
        r = skill.gather({}, caller)
        self.assertEqual((r.failure.item, caller.calls), ("defaults", []))
        with open(os.path.join(self.dir, "d.json"), "w") as f:
            json.dump({"ci": {"workflowsRepository": "a/b"}}, f)
        caller = FakeCaller(self.dir, {})
        caller.defaults_path = lambda: os.path.join(self.dir, "d.json")
        r = skill.gather({}, caller)
        self.assertEqual(r.failure.item, "defaults")
        self.assertIn("stacks.go.database.minVersion", r.failure.sentence)

    def test_order_without_components_or_environments(self):
        p, c = self.plan(decl(), everything())
        self.assertEqual(c.skills(), ["tools-check", "github_repo-describe",
                                      "github_checkout-setup", "github_pull-request-open"])
        self.assertNotIn("checks", c.calls[1][1])
        self.assertNotIn("head", c.calls[2][1])
        self.assertEqual(c.calls[3][1]["paths"], ".aleogr/project.json,.claude/settings.json")
        self.assertEqual([i for i, _, _ in p.items],
                         ["repository", "settings", "visibility", "declaration", "protection"])
        self.assertEqual(p.status, "unchanged")

    def test_every_called_mode_is_a_read_mode(self):
        self.write("# aleogr-ci 2 web:web:go:1.27 deploy=dev:web\n", ".github/workflows/ci.yml")
        p, c = self.plan(decl([WEB_DB], environments=True), everything(database=True))
        self.assertEqual(p.status, "unchanged")
        for name, args in c.calls:
            if "mode" in args:
                self.assertEqual(args["mode"], "plan", name)
        self.assertEqual(c.skills(), [
            "tools-check", "tools-check", "github_repo-describe", "github_checkout-setup",
            "github_pull-request-open", "go_setup", "gcp_environment-describe",
            "gcp-artifact-registry_registry-describe", "gcp_ci-identity-setup",
            "gcp_login-describe", "gcp_environment-describe", "gcp_deploy-describe",
            "gcp_address-list",  # stage 5b: one read more, also with no address
            "gcp_deploy-list",  # stage 6.1b: one read more, and no line
            "gcp-cloud-sql_database-describe",
            # Stage 6.1c-1, step 13f: the images of the repository, and no line (every
            # component uses the database: no access is read).
            "gcp-artifact-registry_images-remove",
            "github_variables-set",
            "gcp_environment-describe",  # stage 6.3c: the one read of hom, not declared
            "github_ci-setup"])
        deploy = dict(c.calls)["gcp_deploy-describe"]
        self.assertIn("env", deploy)
        self.assertEqual(len(p.items), 14)
        block = json.dumps(p.outputs)
        self.assertNotIn(SHARED, block)
        self.assertNotIn("demo-web@", block)

    def test_go_setup_arguments(self):
        self.write("# aleogr-ci 1 web:web:go:1.27\n", ".github/workflows/ci.yml")
        p, c = self.plan(decl([WEB_DB, dict(WEB, name="api", path="services/api")],
                              environments=True), everything(database=True))
        calls = [a for n, a in c.calls if n == "go_setup"]
        self.assertEqual([a["component"] for a in calls], ["api", "web"])
        self.assertEqual(calls[0], {"component": "api", "path": "services/api",
                                    "version": "1.27",
                                    "module": "github.com/example-org/demo/services/api",
                                    "mode": "plan", "dockerfile": "yes"})
        self.assertEqual(calls[1]["database"], "yes")
        self.assertEqual(calls[1]["minVersion"], "1.26")
        self.assertIn("cloud.google.com/go/cloudsqlconn", calls[1]["modules"])
        self.assertEqual(dict(c.calls)["github_repo-describe"]["checks"], "ci")

    def test_tooling_paths(self):
        d = skill.Declaration(decl([WEB_DB, dict(WEB, name="api", path="services/api")],
                                   environments=True))
        self.assertEqual(d.tooling_paths(), [
            ".aleogr/project.json", ".github/workflows/ci.yml",
            "services/api/go.mod", "services/api/main.go", "services/api/main_test.go",
            "services/api/Dockerfile",
            "web/go.mod", "web/main.go", "web/main_test.go", "web/go.sum", "web/db.go",
            "web/db_test.go", "web/Dockerfile"])
        self.assertEqual(d.components_arg(), "api:services/api:go:1.27,web:web:go:1.27")
        self.assertEqual(skill.Declaration(decl(name="my-app")).database("dev"), "my_app_dev")

    def test_gh_failure_stops_everything(self):
        p, c = self.plan(decl(environments=True), {}, tools={"gh": "not-authenticated"})
        self.assertEqual(c.skills(), ["tools-check"])
        self.assertEqual(p.pending, [{"item": "gh", "reason": "manual",
                                      "how": "gh auth login"}])
        self.assertIsNone(p.outputs["environment"])

    def test_a_tool_names_the_skill_the_owner_ran(self):
        # The plan run by itself names itself; invoked by project-apply, the sentence
        # names the command the owner ran.
        p, _ = self.plan(decl(environments=True), {}, tools={"gh": "not-authenticated"})
        self.assertEqual(p.failure.sentence, "gh is not authenticated: the fix is gh auth "
                         "login, then run /aleogr:project-plan again.")
        self.assertFalse(p.failure.called)
        caller = FakeCaller(self.dir, {}, {"gcloud": "missing"})
        p = skill.decide(skill.gather({}, caller, again="/aleogr:project-apply confirm=yes"))
        self.assertTrue(p.failure.sentence.endswith(
            ", then run /aleogr:project-apply confirm=yes again."), p.failure.sentence)

    def test_a_command_of_another_suite_ends_the_plan_at_once(self):
        a = everything()
        sentence = common.VERSION_SENTENCE.format(callee="aleogr-cloud-gcp", caller="aleogr")

        def mismatch(args):
            raise common.PluginVersion({"status": "failed", "answer": [sentence],
                                        "callError": "version"})

        a["gcp_environment-describe"] = mismatch
        p, c = self.plan(decl(environments=True), a)
        self.assertEqual(c.skills()[-1], "gcp_environment-describe")
        self.assertEqual((p.status, p.items), ("failed", []))
        self.assertEqual(skill.answer_lines(p), [sentence])
        self.assertEqual(p.pending, [{"item": "plugins", "reason": "manual",
                                      "how": sentence[:-1]}])
        self.assertTrue(p.failure.called)

    def test_tools_check_go_never_fails_the_plan(self):
        a = everything(database=True)
        a["go_setup"] = res(status="would-create", route="present", modules="would-add")
        p, c = self.plan(decl([WEB_DB], environments=True), a, tools={"go": "missing"})
        self.assertIn(("tools-check", {"command": "go"}), c.calls)
        rows = self.rows(p)
        self.assertEqual(rows["components"], (skill.NEEDS_GO, "fix by hand"))
        self.assertIn({"item": "go", "reason": "manual", "how": skill.GO_HOW}, p.pending)
        self.assertEqual(p.status, "pending")

    def test_ambiguous_shared_project(self):
        a = everything(database=True)
        a["gcp_environment-describe"] = [
            a["gcp_environment-describe"],
            res(status="failed", answer=["More than one GCP project has the labels x (a, b): "
                                         "none was picked."], exists=None)]
        p, _ = self.plan(decl([WEB_DB], environments=True), a)
        self.assertEqual(p.failure.sentence, skill.SHARED_AMBIGUOUS)
        a = everything(database=True)
        a["gcp_environment-describe"] = [
            a["gcp_environment-describe"], res(status="failed", answer=["boom " + SHARED])]
        p, _ = self.plan(decl([WEB_DB], environments=True), a)
        self.assertEqual(p.failure.sentence, skill.SHARED_UNREADABLE)
        self.assertNotIn(SHARED, json.dumps(p.pending))

    def test_instance_missing_needs_the_shared_platform(self):
        a = everything(database=True)
        a["gcp-cloud-sql_database-describe"] = res(status="failed", answer=["x"],
                                                   instanceState=None)
        a["gcp-cloud-sql_instance-describe"] = res(exists=False)
        p, c = self.plan(decl([WEB_DB], environments=True), a)
        self.assertEqual(self.rows(p)["database"], (skill.SHARED_PLATFORM, "none"))
        self.assertEqual(p.status, "pending")
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_FOR_DATABASE)
        # Any other ending of the instance's read: failed with the database's sentence.
        a["gcp-cloud-sql_database-describe"] = res(status="failed", answer=["Not read."],
                                                   instanceState=None)
        a["gcp-cloud-sql_instance-describe"] = res(exists=True, state="running")
        p, c = self.plan(decl([WEB_DB], environments=True), a)
        self.assertEqual((p.status, p.failure.sentence, p.failure.item),
                         ("failed", "Not read.", "database"))

    def test_user_too_long_skips_12a(self):
        a = everything(database=True)
        long_pid = "aleogr-dev-demo-" + "x" * 14
        a["gcp_environment-describe"]["outputs"]["projectId"] = long_pid
        name = "w" * 16  # demolongname1-<name> has 30 characters, the most allowed
        comp = {"name": name, "stack": "go", "path": "web", "version": "1.27",
                "database": True}
        a["gcp_deploy-list"] = res(services=[], policyUnread=[])
        p, c = self.plan(decl([comp], environments=True, name="demolongname1"), a)
        # dev's, and (stage 6.3c) the one read of hom, not declared: not the shared one.
        self.assertEqual(c.skills().count("gcp_environment-describe"), 2)
        self.assertNotIn("env", dict(c.calls)["gcp_deploy-describe"])
        self.assertEqual(self.rows(p)["database"], (skill.TOO_LONG, "fix by hand"))
        n = len("demolongname1-%s@%s.iam" % (name, long_pid))
        self.assertEqual(n, 65)
        self.assertEqual(p.pending, [{"item": "database", "reason": "manual",
                                      "how": skill.TOO_LONG_HOW % (name, n)}])

    def test_repository_copy_notes(self):
        for state, data, envs, dbs in (
                ("equal", None, ["dev"], ["web"]),
                ("not-sent", None, [], []),
                ("missing", None, [], []),
                ("differs", {"repositoryCopy": {"json": True, "value": {
                    "environments": {"dev": {}},
                    "components": [{"name": "b", "database": True}, {"name": "a"}]}}},
                 ["dev"], ["b"]),
                ("behind", {"repositoryCopy": {"json": True, "value": {"name": "x"}}}, [], []),
                ("needs-attention", {"repositoryCopy": {"json": False, "value": None}},
                 None, None),
                ("differs", None, None, None)):
            with self.subTest(state=state, data=data):
                r = skill.Reads({})
                r.decl = skill.Declaration(decl([WEB_DB], environments=True))
                r.checkout = res(state=state, data=data)
                skill.note_repository_copy(r)
                self.assertEqual((r.repository_environments,
                                  r.repository_database_components), (envs, dbs))

    def test_second_read_of_the_protection(self):
        self.write("# aleogr-ci 1 web:web:go:1.27\n", ".github/workflows/ci.yml")
        a = everything()
        a["github_ci-setup"] = res(local="as-declared", inRepository=False)
        a["github_repo-describe"] = [describe(), describe(protection={"state": "protected",
                                                                      "matches": False})]
        p, c = self.plan(decl([WEB]), a)
        describes = [args for n, args in c.calls if n == "github_repo-describe"]
        self.assertEqual(describes, [{"owner": "example-org", "name": "demo", "checks": "ci"},
                                     {"owner": "example-org", "name": "demo"}])
        self.assertEqual(self.rows(p)["protection"], ("differs", "update"))
        self.assertEqual(p.outputs["checks"], "none")

    def test_deploy_list_from_the_local_file(self):
        r = skill.Reads({})
        r.decl = skill.Declaration(decl([WEB, dict(WEB, name="api", path="api")],
                                        environments=True))
        r.local_ci_first = "# aleogr-ci 2 x deploy=dev:web+gone+web project=demo"
        self.assertEqual(skill.deploy_list(r), ["web"])
        r.local_ci_first = "# aleogr-ci 1 x"
        self.assertEqual(skill.deploy_list(r), [])
        r.deploy = res(missing=["web"])
        self.assertEqual(skill.deploy_list(r), ["api"])
        r.decl = skill.Declaration(decl([WEB]))
        self.assertEqual(skill.deploy_list(r), [])


# ---------------------------------------------------------------------------
# The rows


def reads(**kw):
    r = skill.Reads(kw.pop("args", {}))
    r.decl = skill.Declaration(kw.pop("declaration", decl([WEB], environments=True)))
    r.values = {"keep": 5}
    a = everything()
    r.describe = a["github_repo-describe"]
    r.checkout = a["github_checkout-setup"]
    r.pull_request = a["github_pull-request-open"]
    for k, v in kw.items():
        setattr(r, k, v)
    return r


class TestDeclarationRow(unittest.TestCase):
    def row(self, state, folder="ready", changed=(), open_pr=None, protected=False):
        r = reads(checkout=res(state=state),
                  pull_request=res(folder=folder, changed=list(changed),
                                   openPullRequest=open_pr),
                  describe=describe(protection={"state": "protected" if protected
                                                else "unprotected", "matches": True}))
        return skill.declaration_row(r)[1:]

    def test_cases_in_order(self):
        pr = {"number": 7, "url": "u"}
        self.assertEqual(self.row("needs-attention", open_pr=pr),
                         ("proposed in pull request #7", "merge it"))
        self.assertEqual(self.row("equal"), ("in the repository", "none"))
        self.assertEqual(self.row("equal", changed=[".aleogr/project.json"]),
                         ("in the repository", "none"))
        self.assertEqual(self.row("not-sent", folder="other-branch"), ("not sent yet", "send"))
        self.assertEqual(self.row("behind", folder="other-branch"),
                         ("this folder is behind", "update"))
        self.assertEqual(self.row("needs-attention"),
                         ("this folder needs attention", "fix the folder"))
        for state in ("differs", "missing"):
            self.assertEqual(self.row(state, folder="local-commits"),
                             ("this folder needs attention", "fix the folder"))
        self.assertEqual(self.row("not-sent", folder="other-remote", protected=True),
                         ("this folder needs attention", "fix the folder"))
        self.assertEqual(self.row("differs"), ("changed here", "propose"))
        self.assertEqual(self.row("equal", changed=["web/go.mod"]), ("changed here", "propose"))
        self.assertEqual(self.row("missing"), ("not in the repository", "propose"))
        self.assertEqual(self.row("not-sent", protected=True),
                         ("not in the repository", "propose"))

    def test_read_cloud(self):
        r = reads(checkout=res(state="equal"),
                  pull_request=res(folder="ready", changed=["web/db.go"]))
        self.assertFalse(skill.counts_in_repository(r))
        r.args = {"readCloud": "yes"}
        self.assertTrue(skill.counts_in_repository(r))
        r.checkout = res(state="differs")
        self.assertFalse(skill.counts_in_repository(r))


class TestRepositoryRows(unittest.TestCase):
    def test_settings_names_in_order(self):
        o = everything()["github_repo-describe"]
        o["outputs"].update(description="Other", topics=["sample", "aleogr-demo", "x"])
        o["outputs"]["settings"].update(rebase=True, projects=None)
        r = reads(describe=o)
        self.assertEqual(skill.settings_row(r)[1:],
                         ("differs: description, topics, rebase, projects", "update"))
        o["outputs"].update(description="Demo project", topics=["sample", "aleogr-demo"])
        o["outputs"]["settings"].update(rebase=False, projects=False)
        self.assertEqual(skill.settings_row(r)[1:], ("as declared", "none"))

    def test_protection(self):
        def row(state, matches=True, in_repo=None):
            r = reads(describe=describe(protection={"state": state, "matches": matches}))
            if in_repo is not None:
                r.ci = res(local="as-declared", inRepository=in_repo)
            return skill.protection_row(r)[1:]
        self.assertEqual(row("protected"), ("protected", "none"))
        self.assertEqual(row("protected", in_repo=True), ("protected, requires ci", "none"))
        self.assertEqual(row("protected", in_repo=False), ("protected", "none"))
        self.assertEqual(row("protected", False), ("differs", "update"))
        self.assertEqual(row("unprotected"), ("unprotected", "create"))
        self.assertEqual(row("unavailable"), ("not available on this plan", "none"))

    def test_components_and_ci(self):
        def comp(*statuses, go=None):
            r = reads()
            r.go_setup = [({"name": n}, res(status=s)) for n, s in zip("cab", statuses)]
            if go:
                r.go = TC.Check("local", {"name": "go", "command": "go", "state": go,
                                          "fix": None})
            return skill.components_row(r)[1:]
        self.assertEqual(comp("pending", "would-create", "pending"),
                         ("needs attention: b, c", "fix the folder"))
        self.assertEqual(comp("would-create", "unchanged", go="missing"),
                         (skill.NEEDS_GO, "fix by hand"))
        self.assertEqual(comp("would-create", "unchanged", "would-create"),
                         ("to generate: b, c", "generate"))
        self.assertEqual(comp("unchanged", go="ok"), ("as declared", "none"))
        for local, want in (("as-declared", ("as declared", "none")),
                            ("missing", ("missing", "generate")),
                            ("differs", ("differs", "generate"))):
            self.assertEqual(skill.ci_row(reads(ci=res(local=local)))[1:], want)

    def test_repository_missing_rows(self):
        r = reads(declaration=decl([WEB_DB], environments=True, repo=dict(
            BASE["repo"], visibility="public")), describe=res(exists=False))
        r.repository_environments = []
        p = skill.decide(r)
        self.assertEqual(p.items[:7], [
            ("repository", "missing", "create"), ("settings", skill.FOLLOWS_CREATION, "update"),
            ("visibility", skill.FOLLOWS_CREATION, "none"),
            ("declaration", skill.FOLLOWS_CREATION, "send"),
            ("components", skill.FOLLOWS_CREATION, "none"),
            ("ci", skill.FOLLOWS_CREATION, "none"),
            ("protection", skill.FOLLOWS_CREATION, "create")])
        self.assertEqual([x[0] for x in p.items[7:]],
                         ["environment dev", "apis", "registry", "ci identity", "services",
                          "database", "ci secrets"])
        self.assertTrue(all(x[1:] == (skill.FOLLOWS_CREATION, "none") for x in p.items[7:]))
        self.assertEqual((p.status, p.outputs["exposes"], p.resources), ("would-create", True,
                                                                         []))
        self.assertIn(skill.BEFORE_START_LINE, skill.answer_lines(p))

    def test_declaration_being_changed(self):
        r = reads(declaration=decl([WEB], environments=True, repo=dict(
            BASE["repo"], visibility="public")), checkout=res(state="behind"),
            describe=describe(visibility="private"))
        p = skill.decide(r)
        rows = dict((i, (s, a)) for i, s, a in p.items)
        for item in ("settings", "visibility", "protection", "components", "ci",
                     "environment dev", "services", "ci secrets"):
            self.assertEqual(rows[item], (skill.NOT_CHECKED_MERGE, "none"), item)
        self.assertFalse(p.outputs["exposes"])
        r.checkout = res(state="not-sent")
        r.describe = describe(visibility="private", protection={"state": "unprotected"})
        rows = dict((i, (s, a)) for i, s, a in skill.rows(r))
        self.assertEqual(rows["components"], (skill.NOT_CHECKED_SENT, "none"))
        self.assertEqual(rows["visibility"], ("differs", "update"))
        self.assertEqual(rows["apis"], (skill.NOT_CHECKED_MERGE, "none"))


class TestEnvironmentRows(unittest.TestCase):
    def env_reads(self, with_database=False, **over):
        a = everything()
        r = reads(declaration=decl([WEB_DB if with_database else WEB], environments=True))
        r.environment = a["gcp_environment-describe"]
        r.apis = []
        r.registry = a["gcp-artifact-registry_registry-describe"]
        r.identity = a["gcp_ci-identity-setup"]
        r.login = a["gcp_login-describe"]
        r.deploy = a["gcp_deploy-describe"]
        r.secrets = a["github_variables-set"]
        r.ci = a["github_ci-setup"]
        if with_database:
            r.shared = res(exists=True)
            r.shared_project_id = SHARED
            r.database = a["gcp-cloud-sql_database-describe"]
        for k, v in over.items():
            setattr(r, k, v)
        return r

    def rows(self, r):
        return dict((i, (s, a)) for i, s, a in skill.rows(r))

    def test_environment_and_apis(self):
        r = self.env_reads(environment=res(exists=False))
        rows = self.rows(r)
        self.assertEqual(rows["environment dev"], ("missing", "create"))
        self.assertEqual(rows["ci secrets"], (skill.FOLLOWS_ENVIRONMENT, "none"))
        r = self.env_reads(environment=res(exists=True, billingLinked=False))
        self.assertEqual(self.rows(r)["environment dev"], ("billing not linked", "repair"))
        r = self.env_reads(apis=["x", "y"])
        rows = self.rows(r)
        self.assertEqual(rows["apis"], ("to enable: 2", "enable"))
        self.assertEqual(rows["registry"], (skill.FOLLOWS_APIS, "none"))

    def registry(self, **o):
        base = everything()["gcp-artifact-registry_registry-describe"]
        base["outputs"].update(o)
        return base

    def test_registry(self):
        cases = (
            ({"exists": False, "otherRegions": []}, ("missing", "create")),
            ({"exists": False, "otherRegions": ["europe-west1"]},
             ("in another region", "fix by hand")),
            ({"format": "MAVEN", "cleanup": {}}, ("not a Docker repository", "fix by hand")),
            ({"cleanup": {"keep": 4, "deletesTheRest": True, "dryRun": False, "rules": 2}},
             ("cleanup differs", "configure")),
            ({"cleanup": {"keep": 5, "deletesTheRest": False, "dryRun": False, "rules": 2}},
             ("cleanup differs", "configure")),
            ({"cleanup": {"keep": 5, "deletesTheRest": True, "dryRun": True, "rules": 2}},
             ("cleanup differs", "configure")),
            ({"cleanup": {"keep": 5, "deletesTheRest": True, "dryRun": False, "rules": 3}},
             ("cleanup differs", "configure")),
            ({}, ("as declared", "none")))
        for o, want in cases:
            with self.subTest(o=o):
                r = self.env_reads(registry=self.registry(**o))
                self.assertEqual(skill.registry_row(r)[1:], want)

    def test_identity(self):
        account = "demo-ci@%s.iam.gserviceaccount.com" % PID
        mine = ["serviceAccount:" + account]

        def row(status, registry, push=()):
            r = self.env_reads(registry=self.registry(**registry))
            r.registry["outputs"]["push"] = list(push)
            r.identity = res(status=status, account=account, ciVariables=None)
            return skill.identity_row(r)[1:]
        declared, missing = {}, {"exists": False, "otherRegions": []}
        other = {"exists": False, "otherRegions": ["x"]}
        maven = {"format": "MAVEN"}
        differs = {"cleanup": {"keep": 1}}
        self.assertEqual(row("would-create", declared), ("missing", "create"))
        self.assertEqual(row("would-update", missing), ("differs", "update"))
        self.assertEqual(row("unchanged", declared, mine), ("as declared", "none"))
        self.assertEqual(row("unchanged", differs, mine), ("as declared", "none"))
        self.assertEqual(row("unchanged", declared), ("cannot push", "grant"))
        self.assertEqual(row("unchanged", missing, mine), ("cannot push", "grant"))
        self.assertEqual(row("unchanged", other), ("as declared", "none"))
        self.assertEqual(row("unchanged", maven), ("as declared", "none"))
        self.assertEqual(row("would-create", maven), ("missing", "create"))
        self.assertEqual(row("failed", declared), ("needs attention", "fix by hand"))

    def test_identity_how(self):
        r = self.env_reads(identity=res(status="failed", answer=[
            "The pool github is disabled: enable it, then run this again.",
            "The part x could not be read: gcloud failed."], account="a"))
        self.assertEqual(skill.identity_how(r),
                         "The pool github is disabled: enable it; The part x could not be "
                         "read: gcloud failed, then run /aleogr:project-plan again")

    def test_services(self):
        def svc(name, differences=(), placeholder=False, exists=True):
            return {"component": name, "exists": exists, "differences": list(differences),
                    "placeholder": placeholder, "url": None}
        r = self.env_reads(login=res(prepared=False, readable=False))
        self.assertEqual(skill.services_row(r)[1:], ("waits for the login",
                                                     "prepare the login"))
        r = self.env_reads(login=res(status="failed"))
        self.assertEqual(skill.services_row(r)[2], "prepare the login")
        r = self.env_reads(deploy=res(services=[svc("a", exists=False), svc("b", ["cpu"])],
                                      missing=["a"], differing=["b"], waiting=[]))
        self.assertEqual(skill.services_row(r)[1:], ("missing: a", "create"))
        r = self.env_reads(deploy=res(services=[svc("b", ["open"]), svc("c", ["env"], True)],
                                      missing=[], differing=["b", "c"], waiting=[]))
        self.assertEqual(skill.services_row(r)[1:], ("differs: b", "update"))
        r = self.env_reads(deploy=res(services=[svc("c", ["env"], True), svc("a", [], True)],
                                      missing=[], differing=["c"], waiting=["a"]))
        self.assertEqual(skill.services_row(r)[1:],
                         ("waiting for the first deploy: a, c", "none"))
        r = self.env_reads(deploy=res(services=[svc("c", ["env"])], missing=[],
                                      differing=["c"], waiting=[]))
        self.assertEqual(skill.services_row(r)[1:], ("as declared", "none"))

    def db(self, **o):
        return res(**dict({"instanceState": "running", "databaseExists": True, "read": True,
                           "users": [{"user": True, "client": True, "instanceUser": True}]},
                          **o))

    def test_database(self):
        def row(**over):
            return self.rows(self.env_reads(with_database=True, **over))["database"]
        self.assertEqual(row(), ("as declared", "none"))
        self.assertEqual(row(database=self.db(databaseExists=False, users=[
            {"user": False, "client": False, "instanceUser": True}])),
            ("missing: database, user, roles", "create"))
        self.assertEqual(row(database=self.db(instanceState="stopped", databaseExists=None,
                                              read=False, users=[
                                                  {"user": None, "client": True,
                                                   "instanceUser": False}]),
                             deploy=res(services=[{"component": "web", "exists": True,
                                                   "differences": ["env"]}],
                                        missing=[], differing=["web"], waiting=[])),
                         ("missing: roles, settings", "create"))
        self.assertEqual(row(deploy=res(services=[{"component": "web", "exists": True,
                                                   "differences": ["env"]}],
                                        missing=[], differing=["web"], waiting=[])),
                         ("differs: settings", "update"))
        self.assertEqual(row(deploy=res(services=[], missing=["web"], differing=[],
                                        waiting=[])), (skill.FOLLOWS_SERVICES, "none"))
        self.assertEqual(row(registry=self.registry(cleanup={"keep": 1})),
                         (skill.FOLLOWS_SERVICES, "none"))
        self.assertEqual(row(shared=res(exists=False), shared_project_id=None,
                             database=None), (skill.SHARED_PLATFORM, "none"))
        self.assertEqual(row(database=None, instance=res(exists=False)),
                         (skill.SHARED_PLATFORM, "none"))

    def test_database_output_and_lines(self):
        def plan(state, **o):
            r = self.env_reads(with_database=True)
            r.database = self.db(instanceState=state, **o)
            return skill.decide(r)
        p = plan("stopped", users=[{"user": True, "client": False, "instanceUser": True}])
        self.assertEqual(p.outputs["database"], {"name": "demo_dev", "instanceState": "stopped",
                                                 "start": True, "components": ["web"]})
        self.assertIsNone(p.outputs["databaseGrants"])
        self.assertIn(skill.START_LINE, skill.answer_lines(p))
        p = plan("stopped")
        self.assertFalse(p.outputs["database"]["start"])
        self.assertIn(skill.NOT_READ_LINE % "stopped", skill.answer_lines(p))
        self.assertEqual(p.status, "unchanged")
        p = plan("unknown")
        self.assertIn(skill.NOT_READ_UNKNOWN_LINE, skill.answer_lines(p))
        p = plan("creating", databaseExists=False)
        self.assertIn(skill.CREATING_LINE, skill.answer_lines(p))
        p = plan("unknown", databaseExists=False)
        self.assertIn(skill.UNKNOWN_LINE, skill.answer_lines(p))
        self.assertNotIn(skill.START_LINE, skill.answer_lines(p))

    # Stage 6.2a: the lines of the grants, under the table. They change no row, no
    # status and no output.

    HELD = {"connect": True, "temporary": True, "create": True}

    def granted(self, grants, held=None, answer=(), **o):
        """A plan whose database skill gave `grants`, and `held` for its one user."""
        r = self.env_reads(with_database=True)
        user = {"user": True, "client": True, "instanceUser": True}
        if grants is not None:
            user["grants"] = held
        r.database = self.db(grants=grants, users=[user], **o)
        r.database["answer"] = list(answer)
        return skill.decide(r)

    def read_grants(self, **over):
        return dict({"read": True, "why": None, "open": False, "others": 0}, **over)

    def grant_lines(self, p):
        return [l for l in skill.answer_lines(p) if "demo_dev" in l or "platform-plan" in l]

    def test_the_grants_as_made_or_not_looked_for_say_nothing(self):
        plain = skill.decide(self.env_reads(with_database=True))
        for p in (self.granted(None), self.granted(self.read_grants(), self.HELD)):
            self.assertEqual(skill.answer_lines(p), skill.answer_lines(plain))

    def test_an_open_database_is_said(self):
        p = self.granted(self.read_grants(open=True), self.HELD)
        self.assertEqual(self.grant_lines(p), [
            "The database demo_dev is open to the other projects of the shared instance."])

    def test_a_component_whose_user_lacks_a_grant_cannot_use_the_database(self):
        for key in ("connect", "temporary", "create"):
            p = self.granted(self.read_grants(), dict(self.HELD, **{key: False}))
            self.assertEqual(self.grant_lines(p), ["web cannot use the database demo_dev."])
        # A user whose grants were not judged says nothing.
        self.assertEqual(self.grant_lines(self.granted(self.read_grants(), None)), [])

    def test_others_need_attention_and_the_skills_lines_are_relayed_as_written(self):
        others = [
            "On the database demo_dev, reporting holds CONNECT, which this tooling does not give.",
            "On the schema public of demo_dev, reporting holds USAGE, which this tooling does "
            "not give.",
            "The database demo_dev is owned by someone, not by cloudsqlsuperuser.",
            "The schema public of demo_dev is owned by someone, not by pg_database_owner.",
            "Nobody holds any privilege on the database demo_dev, not even its owner."]
        answer = (["The shared instance aleogr-shared is running.",
                   "The database demo_dev exists.",
                   "Account 1: its user lacks CREATE on the schema public.",
                   "The database demo_dev is open to the other projects of the shared "
                   "instance: PUBLIC holds CONNECT on it."] + others
                  + ["Something of another database, which this tooling does not give."])
        p = self.granted(self.read_grants(others=5), self.HELD, answer=answer)
        self.assertEqual(self.grant_lines(p),
                         ["The database demo_dev needs attention:"] + others)
        self.assertNotIn(answer[-1], skill.answer_lines(p))  # it names no database of ours
        # With no `other` counted, nothing of the answer is relayed.
        p = self.granted(self.read_grants(), self.HELD, answer=answer)
        self.assertEqual(self.grant_lines(p), [])

    def test_a_line_about_a_role_the_skill_does_not_name_is_relayed(self):
        """A grantee or an owner the skill does not print (a person's address, prose) is
        `a role this tooling does not name` in its lines, which are relayed as the others."""
        others = [
            "On the database demo_dev, a role this tooling does not name holds CONNECT, "
            "which this tooling does not give.",
            "On the schema public of demo_dev, a role this tooling does not name holds "
            "USAGE, which this tooling does not give.",
            "The database demo_dev is owned by a role this tooling does not name, not by "
            "cloudsqlsuperuser.",
            "The schema public of demo_dev is owned by a role this tooling does not name, "
            "not by pg_database_owner."]
        p = self.granted(self.read_grants(others=4), self.HELD,
                         answer=["The database demo_dev exists."] + others)
        self.assertEqual(self.grant_lines(p),
                         ["The database demo_dev needs attention:"] + others)
        self.assertTrue(all("a role this tooling does not name" in l for l in others))

    def test_the_grants_not_read_for_the_administrator_name_the_platform_plan(self):
        for why in ("administrator", "data api", "user"):
            p = self.granted({"read": False, "why": why, "open": None, "others": None})
            self.assertEqual(self.grant_lines(p), [
                "The grants of the database demo_dev were not read.",
                "Run /aleogr:platform-plan: the platform's database administrator is not "
                "ready."])

    def test_the_grants_not_read_for_another_reason_ask_for_the_plan_again(self):
        for why in ("stopped", "database", "refused", "statement", "unreadable", "new"):
            p = self.granted({"read": False, "why": why, "open": None, "others": None},
                             answer=["Anything, which this tooling does not give."])
            self.assertEqual(self.grant_lines(p), [
                "The grants of the database demo_dev were not read: run "
                "/aleogr:project-plan again."])

    def test_a_shape_of_grants_that_is_not_the_skills_says_nothing(self):
        for grants in ("x", [], {"read": "yes"}, {"read": True, "open": "yes", "others": "2"},
                       {"read": True, "open": 1, "others": True}):
            self.assertEqual(self.grant_lines(self.granted(grants, "x")), [], grants)

    # Stage 6.2b: the row `database` takes its states from the grants, by the plan's
    # table, the first that holds; the lines of 6.2a stay under the table.

    LACKS = {"connect": True, "temporary": True, "create": False}
    SETTINGS = {"deploy": res(services=[{"component": "web", "exists": True,
                                         "differences": ["env"]}],
                              missing=[], differing=["web"], waiting=[])}

    def row_of(self, p):
        return [x for x in p.items if x[0] == "database"][0][1:]

    def test_the_grants_as_made_are_as_declared(self):
        p = self.granted(self.read_grants(), self.HELD)
        self.assertEqual(self.row_of(p), ("as declared", "none"))
        self.assertEqual((p.status, p.pending), ("unchanged", []))
        self.assertEqual(p.outputs["databaseGrants"],
                         {"read": True, "why": None, "open": False, "cannot": [], "others": 0})
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)

    def test_open_is_closed(self):
        p = self.granted(self.read_grants(open=True), self.HELD)
        self.assertEqual(self.row_of(p), ("open to other projects", "close"))
        self.assertEqual(p.status, "would-update")
        self.assertEqual(p.outputs["databaseGrants"]["open"], True)
        self.assertIn("The database demo_dev is open to the other projects of the shared "
                      "instance.", skill.answer_lines(p))
        self.assertEqual(skill.answer_lines(p)[-1], "1 item has an action other than none: "
                         "project-apply makes it.")

    def test_a_component_that_cannot_use_it_is_granted(self):
        p = self.granted(self.read_grants(), self.LACKS)
        self.assertEqual(self.row_of(p), ("web cannot use the database", "grant"))
        self.assertEqual(p.status, "would-update")
        self.assertEqual(p.outputs["databaseGrants"]["cannot"], ["web"])

    def test_two_components_that_cannot_use_it_are_one_row(self):
        api = {"name": "api", "stack": "go", "path": "api", "version": "1.27",
               "database": True}
        r = self.env_reads(with_database=True)
        r.decl = skill.Declaration(decl([api, WEB_DB], environments=True))
        user = {"user": True, "client": True, "instanceUser": True}
        r.database = self.db(grants=self.read_grants(), users=[
            dict(user, grants=self.LACKS), dict(user, grants=dict(self.HELD, connect=False))])
        p = skill.decide(r)
        self.assertEqual(self.row_of(p), ("api, web cannot use the database", "grant"))
        self.assertEqual(p.outputs["databaseGrants"]["cannot"], ["api", "web"])
        self.assertIn("api cannot use the database demo_dev.", skill.answer_lines(p))
        self.assertIn("web cannot use the database demo_dev.", skill.answer_lines(p))

    def test_open_comes_before_cannot_and_the_line_of_the_component_stays(self):
        p = self.granted(self.read_grants(open=True), self.LACKS)
        self.assertEqual(self.row_of(p), ("open to other projects", "close"))
        self.assertIn("web cannot use the database demo_dev.", skill.answer_lines(p))

    def test_missing_comes_before_the_grants(self):
        r = self.env_reads(with_database=True)
        r.database = self.db(grants=self.read_grants(open=True, others=1), users=[
            {"user": True, "client": False, "instanceUser": True, "grants": self.LACKS}])
        p = skill.decide(r)
        self.assertEqual(self.row_of(p), ("missing: roles", "create"))
        self.assertIn("The database demo_dev is open to the other projects of the shared "
                      "instance.", skill.answer_lines(p))

    def test_settings_come_after_the_grants_and_before_attention(self):
        def plan(grants, held, **o):
            r = self.env_reads(with_database=True, **self.SETTINGS)
            user = {"user": True, "client": True, "instanceUser": True, "grants": held}
            r.database = self.db(grants=grants, users=[user])
            return skill.decide(r)
        self.assertEqual(self.row_of(plan(self.read_grants(), self.LACKS)),
                         ("web cannot use the database", "grant"))
        self.assertEqual(self.row_of(plan(self.read_grants(open=True), self.HELD)),
                         ("open to other projects", "close"))
        for grants in (self.read_grants(others=1),
                       {"read": False, "why": "administrator", "open": None, "others": None}):
            self.assertEqual(self.row_of(plan(grants, self.HELD)),
                             ("differs: settings", "update"))

    def test_attention_is_the_owners_counted_and_said(self):
        line = ("On the database demo_dev, other-web@aleogr-dev-other-cd34.iam holds CONNECT, "
                "which this tooling does not give.")
        p = self.granted(self.read_grants(others=1), self.HELD, answer=[line])
        self.assertEqual(self.row_of(p), ("needs attention", "fix by hand"))
        self.assertEqual(p.status, "pending")
        self.assertEqual(p.pending, [skill.pending_item(
            "database", skill.GRANTS_ATTENTION_HOW % "demo_dev")])
        lines = skill.answer_lines(p)
        self.assertIn("The database demo_dev needs attention:", lines)
        self.assertIn(line, lines)
        self.assertEqual(lines[-1], "1 item has an action other than none: it is the owner's "
                         "to do (database), not project-apply's.")
        self.assertEqual(p.outputs["databaseGrants"]["others"], 1)

    def test_attention_and_open_is_closed_and_the_attention_still_said(self):
        line = "On the schema public of demo_dev, reporting holds USAGE, which this tooling " \
               "does not give."
        p = self.granted(self.read_grants(open=True, others=1), self.LACKS, answer=[line])
        self.assertEqual(self.row_of(p), ("open to other projects", "close"))
        self.assertIn("The database demo_dev needs attention:", skill.answer_lines(p))
        self.assertIn(line, skill.answer_lines(p))
        self.assertEqual(p.pending, [])

    def test_the_grants_not_read_hold_the_plan(self):
        for why, how in (("administrator", skill.GRANTS_ADMIN_HOW),
                         ("data api", skill.GRANTS_ADMIN_HOW),
                         ("refused", skill.GRANTS_AGAIN_HOW)):
            p = self.granted({"read": False, "why": why, "open": None, "others": None})
            self.assertEqual(self.row_of(p), ("grants not read", "none"))
            self.assertEqual(p.status, "pending")
            self.assertEqual(p.pending, [skill.pending_item("database", how % "demo_dev")])
            self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_GRANTS_NOT_READ)
            self.assertEqual(p.outputs["databaseGrants"],
                             {"read": False, "why": why, "open": None, "cannot": None,
                              "others": None})

    def test_the_instance_stopped_is_judged_as_today(self):
        p = self.granted(None, instanceState="stopped", databaseExists=None, read=False)
        self.assertEqual(self.row_of(p), ("as declared", "none"))
        self.assertIsNone(p.outputs["databaseGrants"])
        self.assertIn(skill.NOT_READ_LINE % "stopped", skill.answer_lines(p))
        # A grants dict on an instance that is not running is not judged either.
        p = self.granted({"read": False, "why": "stopped", "open": None, "others": None},
                         instanceState="stopped")
        self.assertEqual(self.row_of(p), ("as declared", "none"))

    def test_a_leaving_component_changes_nothing_in_the_row(self):
        p = self.granted(dict(self.read_grants(), leaving=["old"]), self.HELD,
                         answer=["old is not declared with the database and its user still "
                                 "holds grants on demo_dev: they are taken back when it is "
                                 "removed."])
        self.assertEqual(self.row_of(p), ("as declared", "none"))
        self.assertEqual(p.status, "unchanged")

    def test_a_shape_of_grants_that_is_not_the_skills_changes_no_row(self):
        for grants in ("x", [], {"read": "yes"}, {"read": True, "open": "yes", "others": "2"},
                       {"read": True, "open": 1, "others": True},
                       {"read": True, "open": False, "others": -1}):
            p = self.granted(grants, "x")
            self.assertEqual(self.row_of(p), ("as declared", "none"), grants)
            self.assertIsNone(p.outputs["databaseGrants"], grants)

    def test_the_outputs_name_no_account_nor_user(self):
        p = self.granted(self.read_grants(open=True, others=2), self.LACKS)
        text = json.dumps(p.outputs["databaseGrants"])
        self.assertNotIn("@", text)
        self.assertNotIn("iam", text)

    def test_the_sentence_of_the_instance_not_running_names_the_grants_too(self):
        self.assertEqual(skill.NOT_READ_LINE % "stopped", "The database itself and its "
                         "grants were not read: the shared instance is stopped.")
        self.assertTrue(skill.NOT_READ_UNKNOWN_LINE.startswith(
            "The database itself and its grants were not read: the state of the shared "
            "instance "))

    def test_secrets(self):
        r = self.env_reads(secrets=res(status="would-update", set=["A", "B"]))
        self.assertEqual(skill.secrets_row(r)[1:], ("missing: A, B", "set"))
        self.assertIn(skill.SECRETS_LINE, skill.answer_lines(skill.decide(r)))
        r = self.env_reads(secrets=None, identity=res(status="would-create", account="a"))
        self.assertEqual(skill.secrets_row(r)[1:], ("follows the ci identity", "none"))
        r = self.env_reads(secrets=None, registry=self.registry(format="MAVEN"))
        self.assertEqual(skill.secrets_row(r)[1:], ("follows the registry", "none"))
        self.assertNotIn(skill.SECRETS_LINE, skill.answer_lines(skill.decide(r)))

    def test_ci_variables_and_urls(self):
        r = self.env_reads(deploy=res(services=[
            {"component": "web", "exists": True, "differences": [], "url": "https://w"}],
            missing=[], differing=[], waiting=[]))
        p = skill.decide(r)
        self.assertEqual(list(p.outputs["ciVariables"]),
                         ["GCP_PROJECT_ID", "GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT",
                          "GCP_IMAGE_PATH"])
        self.assertEqual(p.outputs["urls"], {"web": "https://w"})
        r.registry["outputs"]["imagePath"] = None
        self.assertIsNone(skill.decide(r).outputs["ciVariables"])
        r.deploy = None
        self.assertIsNone(skill.decide(r).outputs["urls"])


# ---------------------------------------------------------------------------
# The addresses (stage 5a-2): the row, its reads, its lines

API = {"name": "api", "stack": "go", "path": "api", "version": "1.27"}
WEB_HOST, API_HOST = "demo-dev.aleogr.dev", "demo-api-dev.aleogr.dev"
ADDRESSED = [dict(API, address="component"), dict(WEB, address="project")]


def mappings(**states):
    """gcp_address-describe's result: api=<state>, web=<state> (default ready)."""
    items = [{"host": API_HOST, "service": "demo-api", "state": states.get("api", "ready")},
             {"host": WEB_HOST, "service": "demo-web", "state": states.get("web", "ready")}]
    return res(addresses=items)


def records(key="ready", status="unchanged", differs=None, **states):
    """cloudflare_record-describe's result: api=<record>, web=<record> (default ready)."""
    if key != "ready":
        return res(status, answer=["The DNS key is %s." % key], key=key, hosts=[])
    items = []
    for name, host in (("api", API_HOST), ("web", WEB_HOST)):
        x = {"host": host, "record": states.get(name, "ready")}
        if x["record"] == "other":
            x["differs"] = list(differs or ["comment"])
        items.append(x)
    return res(status, key=key, hosts=items)


def addressed(mapping=None, record=None, shared=True, **over):
    """Every invocation answering "as declared" for two components with an address."""
    a = everything()
    services = [{"component": n, "exists": True, "differences": [], "placeholder": False,
                 "url": "https://demo-%s.run.app" % n} for n in ("api", "web")]
    a["gcp_deploy-describe"] = res(services=services, missing=[], differing=[], waiting=[])
    dev = a["gcp_environment-describe"]
    found = res(exists=True, billingLinked=True, projectId=SHARED,
                enabledServices=["secretmanager.googleapis.com", "sqladmin.googleapis.com"])
    a["gcp_environment-describe"] = (
        lambda args: copy.deepcopy((found if shared else res(exists=False))
                                   if args.get("platform") == "shared" else dev))
    a["gcp_address-describe"] = mapping or mappings()
    a["cloudflare_record-describe"] = record or records()
    a["cloudflare_record-list"] = res(key="ready", records=[])
    a.update(over)
    return a


class TestAddresses(Base):
    def planned(self, answers=None, components=None, args=None):
        return self.plan(decl(components or ADDRESSED, environments=True),
                         answers or addressed(), args)

    def row(self, p):
        return self.rows(p).get("addresses")

    def test_the_row_is_right_after_services_and_only_with_an_address(self):
        p, c = self.planned()
        items = [i for i, _s, _a in p.items]
        self.assertEqual(items[items.index("services") + 1], "addresses")
        self.assertEqual(self.row(p), ("as declared", "none"))
        self.assertEqual(c.suites_asked, list(skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS))
        # With the database too: services, addresses, database, ci secrets.
        p, c = self.planned(addressed(), [dict(API, address="component"),
                                          dict(WEB_DB, address="project")])
        items = [i for i, _s, _a in p.items]
        self.assertEqual(items[-4:], ["services", "addresses", "database", "ci secrets"])

    def test_no_address_reads_nothing_new_and_prints_the_rows_of_before(self):
        answers = addressed()
        for forbidden in ("gcp_address-describe", "cloudflare_record-describe"):
            del answers[forbidden]  # a call would raise KeyError
        p, c = self.planned(answers, [API, WEB])
        self.assertEqual([i for i, _s, _a in p.items], [
            "repository", "settings", "visibility", "declaration", "components", "ci",
            "protection", "environment dev", "apis", "registry", "ci identity", "services",
            "ci secrets"])
        self.assertEqual(c.suites_asked, list(skill.SUITE_COMMANDS))
        # Stage 6.1c-1: the shared project is read once, by step 12a, for every
        # declaration with a component.
        self.assertEqual(c.calls.count(("gcp_environment-describe", {
            "project": "shared", "platform": "shared"})), 1)
        self.assertNotIn("addresses", p.outputs)
        self.assertNotIn("repositoryAddresses", p.outputs)
        self.assertNotIn("domain", p.reads.values)  # the defaults are not even asked
        self.assertEqual(p.status, "unchanged")

    def test_the_two_reads_their_arguments_and_their_order(self):
        p, c = self.planned()
        names = c.skills()
        # Stage 6.1c-1: the shared project is read by step 12a, before the services, and
        # never again by the addresses' read.
        # (Stage 6.3c: the last read of a GCP project is hom's, after dev's own reads.)
        a, shared, b = (names.index("gcp_address-describe"),
                        [i for i, (n, x) in enumerate(c.calls)
                         if n == "gcp_environment-describe"
                         and x.get("platform") == "shared"][-1],
                        names.index("cloudflare_record-describe"))
        self.assertEqual(names.count("gcp_environment-describe"), 3)
        self.assertTrue(shared < names.index("gcp_deploy-describe") < a < b
                        < names.index("github_variables-set"))
        self.assertEqual(names.count("gcp_address-describe"), 1)
        self.assertEqual(names.count("cloudflare_record-describe"), 1)
        self.assertEqual(dict(c.calls)["gcp_address-describe"], {
            "projectId": PID, "region": "us-central1", "project": "demo",
            "domain": "aleogr.dev",
            "addresses": "%s=demo-api,%s=demo-web" % (API_HOST, WEB_HOST)})
        self.assertEqual(dict(c.calls)["cloudflare_record-describe"], {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo", "hosts": "%s,%s" % (API_HOST, WEB_HOST)})
        # Neither is given a mode: both are reads.
        for name, args in c.calls:
            if name in ("gcp_address-describe", "cloudflare_record-describe"):
                self.assertNotIn("mode", args)

    def test_the_shared_project_is_read_once_with_the_database(self):
        p, c = self.planned(addressed(), [dict(API, address="component"),
                                          dict(WEB_DB, address="project")])
        shared = [a for n, a in c.calls if n == "gcp_environment-describe"
                  and a.get("platform") == "shared"]
        self.assertEqual(len(shared), 1)
        self.assertEqual(self.row(p), ("as declared", "none"))

    def test_each_state_of_the_row(self):
        both = "%s, %s" % (API_HOST, WEB_HOST)
        for mapping, record, state, action, status in (
                (mappings(), records(), "as declared", "none", "unchanged"),
                (mappings(api="waiting", web="waiting"), records(),
                 "waiting for the certificate: " + both, "none", "unchanged"),
                (mappings(api="missing", web="missing"), records(api="missing", web="missing"),
                 "missing: " + both, "create", "would-update"),
                (mappings(api="waiting", web="waiting"), records(api="missing", web="missing"),
                 "missing: " + both, "create", "would-update"),
                (mappings(api="missing", web="missing"), records(),
                 "missing: " + both, "create", "would-update"),
                (mappings(api="ready"), records(api="missing"),
                 "missing: " + API_HOST, "create", "would-update"),
                (mappings(api="other", web="other"), records(),
                 "needs attention: " + both, "fix by hand", "pending"),
                (mappings(), records(api="other", web="other"),
                 "needs attention: " + both, "fix by hand", "pending"),
                # Finding 1: a mapping Google refused is never waiting for a certificate.
                (mappings(api="refused", web="refused"), records(),
                 "needs attention: " + both, "fix by hand", "pending"),
                (mappings(api="refused", web="refused"), records(api="missing", web="missing"),
                 "needs attention: " + both, "fix by hand", "pending"),
                (mappings(api="refused"), records(api="missing"),
                 "needs attention: " + API_HOST, "fix by hand", "pending"),
                (mappings(api="missing", web="missing"), records(key="not stored"),
                 "waits for the DNS key", "prepare the platform", "pending"),
                (mappings(), records(key="refused"),
                 "waits for the DNS key", "prepare the platform", "pending")):
            with self.subTest(state=state):
                p, _c = self.planned(addressed(mapping, record))
                self.assertEqual(self.row(p), (state, action))
                self.assertEqual(p.status, status)

    def test_a_host_is_as_declared_only_with_both_pieces_ready(self):
        for m in skill.MAPPING_STATES:
            for rec in skill.RECORD_STATES:
                a = skill.Address("web", WEB_HOST, "demo-web", m, rec, [])
                expected = (skill.ATTENTION if "other" in (m, rec) or m == "refused" else
                            skill.MISSING if "missing" in (m, rec) else
                            skill.CERTIFICATE if m == "waiting" else skill.AS_DECLARED)
                self.assertEqual(a.state, expected, (m, rec))
        self.assertEqual(skill.Address("w", WEB_HOST, "s", "ready", "ready", []).state,
                         "as declared")

    def test_nothing_to_do_holds_while_the_certificate_is_awaited(self):
        p, _c = self.planned(addressed(mappings(api="waiting")))
        self.assertEqual(self.row(p), ("waiting for the certificate: " + API_HOST, "none"))
        lines = skill.answer_lines(p)
        self.assertEqual(lines[-1], skill.NOTHING_TO_DO)
        self.assertIn(skill.CERTIFICATE_LINE % API_HOST, lines)
        self.assertIn(skill.ADDRESSES_AS_DECLARED_LINE % WEB_HOST, lines)
        self.assertEqual((p.status, p.pending), ("unchanged", []))

    def test_mixed_states_show_the_most_urgent_and_the_lines_cover_the_others(self):
        third = dict(API, name="job", path="job", address="component")
        job = "demo-job-dev.aleogr.dev"

        def answers(m, rec):
            a = addressed()
            a["gcp_deploy-describe"] = res(
                services=[{"component": n, "exists": True, "differences": [],
                           "placeholder": False, "url": "https://x"}
                          for n in ("api", "job", "web")], missing=[], differing=[], waiting=[])
            a["gcp_address-describe"] = res(addresses=[
                {"host": h, "service": "s", "state": st}
                for h, st in zip((API_HOST, job, WEB_HOST), m)])
            a["cloudflare_record-describe"] = res(key="ready", hosts=[
                dict({"host": h, "record": st}, **({"differs": ["proxied", "comment"]}
                                                   if st == "other" else {}))
                for h, st in zip((API_HOST, job, WEB_HOST), rec)])
            return a
        components = [dict(API, address="component"), third, dict(WEB, address="project")]
        # attention (api), missing (job), waiting (web)
        p, _c = self.planned(answers(("ready", "missing", "waiting"),
                                     ("other", "missing", "ready")), components)
        self.assertEqual(self.row(p), ("needs attention: " + API_HOST, "fix by hand"))
        lines = skill.answer_lines(p)
        self.assertIn(skill.ADDRESS_BY_HAND_LINE % skill._capital(
            skill.RECORD_OTHER_HOW % (API_HOST, "proxied, comment", "aleogr.dev")), lines)
        # Stage 5b: a host that is plainly missing is made beside one that needs
        # attention, and the plan says so; nothing is "not made yet" here.
        self.assertIn(skill.ADDRESSES_CREATE_LINE % job, lines)
        self.assertEqual([l for l in lines if l.startswith("Not made yet")], [])
        self.assertIn(skill.CERTIFICATE_LINE % WEB_HOST, lines)
        self.assertEqual([x["item"] for x in p.pending], ["address: " + API_HOST])
        self.assertEqual([a["state"] for a in p.outputs["addresses"]],
                         ["needs attention", "missing", "waiting for the certificate"])
        # missing (job), waiting (web), as declared (api): the row is missing, to create.
        p, _c = self.planned(answers(("ready", "missing", "waiting"),
                                     ("ready", "ready", "ready")), components)
        self.assertEqual(self.row(p), ("missing: " + job, "create"))
        lines = skill.answer_lines(p)
        self.assertIn(skill.ADDRESSES_CREATE_LINE % job, lines)
        self.assertIn(skill.CERTIFICATE_LINE % WEB_HOST, lines)
        self.assertIn(skill.ADDRESSES_AS_DECLARED_LINE % API_HOST, lines)
        self.assertEqual(p.pending, [])

    def test_needs_attention_says_which_piece_and_what_to_look_at(self):
        p, _c = self.planned(addressed(mappings(api="other"),
                                       records(api="other", differs=["type", "content"])))
        hows = [x["how"] for x in p.pending]
        self.assertEqual(hows, [
            skill.MAPPING_OTHER_HOW % (API_HOST, "demo-api", "demo-api", API_HOST,
                                       "us-central1", PID),
            skill.RECORD_OTHER_HOW % (API_HOST, "type, content", "aleogr.dev")])
        self.assertTrue(all(x["item"] == "address: " + API_HOST for x in p.pending))
        lines = skill.answer_lines(p)
        for how in hows:
            self.assertIn(skill.ADDRESS_BY_HAND_LINE % skill._capital(how), lines)
        # A word of `differs` that the record skill does not give is not printed.
        p, _c = self.planned(addressed(record=records(web="other", differs=["<b>", "name"])))
        self.assertEqual(p.pending[0]["how"],
                         skill.RECORD_OTHER_HOW % (WEB_HOST, "name", "aleogr.dev"))

    def test_a_refused_mapping_needs_attention_with_the_command_as_text(self):
        # Finding 1: `Ready` `False`. Never `waiting`, never `missing ... create`.
        self.assertIn("refused", skill.MAPPING_STATES)
        p, c = self.planned(addressed(mappings(api="refused"), records(api="missing")))
        self.assertEqual(self.row(p), ("needs attention: " + API_HOST, "fix by hand"))
        command = ("gcloud beta run domain-mappings delete --domain=%s --region=us-central1 "
                   "--project=%s" % (API_HOST, PID))
        how = ("Google refused the mapping of the address %s to demo-api: the name may be "
               "in use by another project or by another mapping. The mapping serves nothing "
               "and is removed by hand: find where the name is mapped, then run %s, then "
               "run /aleogr:project-plan again" % (API_HOST, command))
        self.assertEqual(p.pending, [skill.pending_item("address: " + API_HOST, how)])
        lines = skill.answer_lines(p)
        self.assertIn(how + ". The owner does this by hand: the tooling never changes or "
                      "removes a mapping or a DNS record.", lines)
        self.assertEqual([(a["state"], a["mapping"], a["record"])
                          for a in p.outputs["addresses"]],
                         [("needs attention", "refused", "missing"),
                          ("as declared", "ready", "ready")])
        text = " ".join(lines)
        self.assertNotIn(skill.CERTIFICATE_LINE % API_HOST, lines)
        self.assertNotIn("project-apply makes the missing mapping and DNS record", text)
        self.assertNotEqual(lines[-1], skill.NOTHING_TO_DO)
        self.assertEqual(p.status, "pending")
        # The plan runs nothing but its reads: the command is text.
        self.assertNotIn("delete", " ".join(c.skills()))

    def test_the_record_of_another_project_is_that_project_s_name(self):
        # Finding 3: never the advice to remove the other project's record.
        p, _c = self.planned(addressed(mappings(api="waiting"),
                                       records(api="other", differs=["owner"])))
        self.assertEqual(self.row(p), ("needs attention: " + API_HOST, "fix by hand"))
        how = ("the name %s belongs to another project: the comment of its record in the "
               "DNS zone aleogr.dev names that project. Do not remove or change that record: "
               "change the declaration of demo (the component's name or its address) so "
               "that it no longer asks for this name, then run /aleogr:project-plan again"
               % API_HOST)
        self.assertEqual(p.pending, [skill.pending_item("address: " + API_HOST, how)])
        lines = skill.answer_lines(p)
        self.assertIn(skill._capital(how) + ". No record is made for it, and the tooling "
                      "never changes or removes a DNS record.", lines)
        self.assertNotIn("remove or change it by hand", " ".join(lines) + p.pending[0]["how"])
        self.assertNotIn("The owner does this by hand", " ".join(lines))
        # With something else differing too, it is still the other project's.
        p, _c = self.planned(addressed(record=records(api="other",
                                                      differs=["proxied", "owner"])))
        self.assertEqual(p.pending[0]["how"], how)
        # Any other comment keeps the advice of a record that is not the tooling's.
        p, _c = self.planned(addressed(record=records(api="other", differs=["comment"])))
        self.assertEqual(p.pending[0]["how"],
                         skill.RECORD_OTHER_HOW % (API_HOST, "comment", "aleogr.dev"))

    def test_the_dns_plugin_is_required_before_the_first_read(self):
        # Finding 7: with an address declared, a missing DNS plugin ends the plan at
        # once, with the fixed sentence, before anything is read.
        sentence = common.NOT_FOUND_SENTENCE.format(command=skill.DNS)

        class Absent(FakeCaller):
            absent = {"status": "failed", "callError": "not-found", "answer": [sentence]}

        self.write(decl(ADDRESSED, environments=True))
        c = Absent(self.dir, addressed())
        p = skill.decide(skill.gather({}, c))
        self.assertEqual(c.calls, [], "nothing is read")
        self.assertEqual(c.required_asked, [skill.DNS])
        self.assertEqual(p.status, "failed")
        self.assertEqual(skill.answer_lines(p), [sentence])
        self.assertEqual(p.pending, [skill.pending_item("plugins", sentence[:-1])])
        # Without an address nothing is required of it.
        p, c = self.planned(addressed(), [API, WEB])
        self.assertEqual(c.required_asked, [])
        self.assertEqual(skill.required_commands({"components": [{"address": "project"}]}),
                         (skill.DNS,))
        self.assertEqual(skill.required_commands({"components": [{}]}), ())
        self.assertEqual(skill.required_commands(None), ())

    def test_the_key_not_ready_shows_no_host_and_names_the_platform_plan(self):
        p, c = self.planned(addressed(mappings(api="other"), records(key="not stored")))
        self.assertEqual(self.row(p), ("waits for the DNS key", "prepare the platform"))
        lines = skill.answer_lines(p)
        self.assertIn(skill.KEY_LINE, lines)
        self.assertIn("/aleogr:platform-plan", skill.KEY_LINE)
        self.assertEqual(p.pending, [skill.pending_item("dns key", skill.KEY_HOW)])
        self.assertEqual([a["state"] for a in p.outputs["addresses"]], [None, None])
        self.assertNotIn("mapped to another service", " ".join(lines))
        self.assertIn("the owner's to do (addresses)", lines[-1])

    def test_no_shared_project_waits_for_the_key_and_reads_no_record(self):
        answers = addressed(shared=False)
        del answers["cloudflare_record-describe"]
        p, c = self.planned(answers)
        self.assertEqual(self.row(p), ("waits for the DNS key", "prepare the platform"))
        self.assertNotIn("cloudflare_record-describe", c.skills())

    def test_not_read_while_the_services_are_not_there(self):
        for deploy, services in (
                (res(services=[], missing=["api", "web"], differing=[], waiting=[]),
                 "missing: api, web"),
                (res(services=[{"component": "api", "exists": True,
                                "differences": ["open"]}], missing=[], differing=["api"],
                     waiting=[]), "differs: api"),
                (res(services=[{"component": "api", "exists": True,
                                "differences": ["login"]}], missing=[], differing=["api"],
                     waiting=[]), "differs: api")):
            with self.subTest(services=services):
                answers = addressed(**{"gcp_deploy-describe": deploy})
                del answers["gcp_address-describe"], answers["cloudflare_record-describe"]
                p, c = self.planned(answers)
                self.assertEqual(self.rows(p)["services"][0], services)
                self.assertEqual(self.row(p), (skill.ADDRESSES_FOLLOW, "none"))
                self.assertEqual(skill.ADDRESSES_FOLLOW, "not checked until the services exist")
                # Stage 6.1c-1: read once, by step 12a, never by the addresses' read.
                self.assertEqual(c.calls.count(("gcp_environment-describe", {
                    "project": "shared", "platform": "shared"})), 1)
        # The login not prepared: the same.
        answers = addressed(**{"gcp_login-describe": res(prepared=False, readable=True)})
        del answers["gcp_address-describe"], answers["cloudflare_record-describe"]
        p, c = self.planned(answers)
        self.assertEqual(self.row(p), (skill.ADDRESSES_FOLLOW, "none"))

    def test_read_when_the_services_only_wait_for_their_first_deploy(self):
        # A service that runs the placeholder differs in nothing else: its login is on.
        deploy = res(services=[{"component": n, "exists": True, "differences": [],
                                "placeholder": True, "url": "https://x"}
                               for n in ("api", "web")],
                     missing=[], differing=[], waiting=["api", "web"])
        p, c = self.planned(addressed(mappings(api="missing", web="missing"),
                                      records(api="missing", web="missing"),
                                      **{"gcp_deploy-describe": deploy}))
        self.assertEqual(self.rows(p)["services"],
                         ("waiting for the first deploy: api, web", "none"))
        self.assertEqual(self.row(p)[1], "create")

    def test_not_checked_until_the_change_is_merged(self):
        answers = addressed(**{"github_checkout-setup": res(state="differs"),
                               "github_pull-request-open": res(
                                   folder="ready", changed=[".aleogr/project.json"],
                                   openPullRequest=None)})
        del answers["gcp_address-describe"], answers["cloudflare_record-describe"]
        p, c = self.planned(answers)
        self.assertEqual(self.rows(p)["declaration"], ("changed here", "propose"))
        self.assertEqual(self.row(p), (skill.NOT_CHECKED_MERGE, "none"))
        self.assertEqual(self.row(p), self.rows(p)["services"])
        # A repository that does not exist: the row follows the creation, as the others.
        p, c = self.planned(addressed(**{"github_repo-describe": res(exists=False)}))
        self.assertEqual(self.row(p), (skill.FOLLOWS_CREATION, "none"))

    def test_a_failed_read_fails_the_plan_with_the_skills_sentence(self):
        for over, sentence in (
                ({"gcp_address-describe": res("failed", answer=["The mapping failed."],
                                              addresses=[])}, "The mapping failed."),
                ({"cloudflare_record-describe": res("failed", answer=["The read failed."],
                                                    key="ready", hosts=[])},
                 "The read failed."),
                ({"cloudflare_record-describe": res("failed", answer=["No secret read."],
                                                    key=None, hosts=[])}, "No secret read."),
                # A result that is not one state per host asked, or a state no skill gives.
                ({"gcp_address-describe": res(addresses=[
                    {"host": API_HOST, "service": "demo-api", "state": "ready"}],
                    answer=["Short."])}, "Short."),
                ({"gcp_address-describe": mappings(api="blocked")},
                 "gcp_address-describe ended failed."),
                ({"cloudflare_record-describe": res(key="ready", answer=["Odd."], hosts=[
                    {"host": API_HOST, "record": "ready"},
                    {"host": API_HOST, "record": "ready"}])}, "Odd.")):
            with self.subTest(sentence=sentence):
                answers = addressed(**over)
                if "gcp_address-describe" in over:
                    answers["gcp_address-describe"]["action"] = "gcp_address-describe"
                p, c = self.planned(answers)
                self.assertEqual(p.status, "failed")
                self.assertEqual(p.items, [])
                self.assertEqual(skill.answer_lines(p), [sentence])
                self.assertEqual(p.pending[0]["item"], "addresses")
                self.assertTrue(p.failure.called)
                self.assertNotIn("github_variables-set", c.skills())  # nothing read after
                if "gcp_address-describe" in over:
                    self.assertNotIn("cloudflare_record-describe", c.skills())

    def test_a_failed_read_never_names_the_shared_project(self):
        # The record skill's sentence of a secret it could not read names the project
        # that holds it: the plan says its own sentence instead.
        failed = res("failed", key=None, hosts=[], answer=[
            "The secret cloudflare-dns of the project %s could not be read. Check that the "
            "active gcloud account is signed in." % SHARED])
        p, _c = self.planned(addressed(record=failed))
        self.assertEqual(skill.answer_lines(p), [skill.KEY_UNREADABLE])
        self.assertEqual(p.pending, [skill.pending_item("addresses",
                                                        skill.KEY_UNREADABLE[:-1])])
        self.assertTrue(p.failure.called)
        self.assertNotIn(SHARED, json.dumps([p.outputs, p.pending, skill.answer_lines(p)]))
        self.assertIn("/aleogr:platform-plan", skill.KEY_UNREADABLE)

    def test_a_shared_project_that_cannot_be_read_fails_the_plan(self):
        dev = everything()["gcp_environment-describe"]
        for answer, sentence in (
                (["More than one GCP project carries the labels."], skill.SHARED_AMBIGUOUS),
                (["gcloud failed."], skill.SHARED_UNREADABLE)):
            answers = addressed()
            answers["gcp_environment-describe"] = (
                lambda args, answer=answer: res("failed", answer=answer)
                if args.get("platform") == "shared" else copy.deepcopy(dev))
            p, c = self.planned(answers)
            self.assertEqual(skill.answer_lines(p), [sentence])
            self.assertEqual(p.pending[0]["item"], "addresses")
            self.assertNotIn("cloudflare_record-describe", c.skills())

    def test_the_outputs_list_each_address_and_never_the_shared_project(self):
        p, _c = self.planned(addressed(mappings(web="waiting")))
        self.assertEqual(p.outputs["addresses"], [
            {"component": "api", "host": API_HOST, "url": "https://" + API_HOST,
             "state": "as declared", "mapping": "ready", "record": "ready"},
            {"component": "web", "host": WEB_HOST, "url": "https://" + WEB_HOST,
             "state": "waiting for the certificate", "mapping": "waiting",
             "record": "ready"}])
        self.assertEqual(p.outputs["repositoryAddresses"],
                         {"api": "component", "web": "project"})
        self.assertEqual(list(p.outputs)[-4:], ["databaseGrants", "database", "addresses",
                                                "repositoryAddresses"])
        text = json.dumps([p.outputs, p.pending, skill.answer_lines(p)])
        self.assertNotIn(SHARED, text)
        self.assertNotIn("cloudflare-dns", text)

    def test_the_repository_copy_of_the_addresses(self):
        copy_of = {"json": True, "value": decl([dict(API, address="project"), WEB],
                                               environments=True)}
        answers = addressed(**{"github_checkout-setup": res(
            state="differs", data={"repositoryCopy": copy_of})})
        answers["github_pull-request-open"] = res(folder="ready",
                                                  changed=[".aleogr/project.json"],
                                                  openPullRequest=None)
        p, _c = self.planned(answers)
        self.assertEqual(p.outputs["repositoryAddresses"], {"api": "project"})
        answers["github_checkout-setup"] = res(state="differs")
        p, _c = self.planned(answers)
        self.assertIsNone(p.outputs["repositoryAddresses"])

    def test_the_database_row_does_not_follow_the_addresses(self):
        # An action on the addresses holds nothing of the database.
        p, _c = self.planned(addressed(mappings(api="missing")),
                             [dict(API, address="component"),
                              dict(WEB_DB, address="project")])
        self.assertEqual(self.row(p)[1], "create")
        self.assertEqual(self.rows(p)["database"], ("as declared", "none"))

    def test_the_defaults_give_the_domain_and_the_secret(self):
        p, _c = self.planned()
        self.assertEqual((p.reads.values["domain"], p.reads.values["dnsSecret"],
                          p.reads.values["sharedProject"]),
                         ("aleogr.dev", "cloudflare-dns", "shared"))
        self.assertEqual(p.reads.hosts, [("api", API_HOST, "demo-api"),
                                         ("web", WEB_HOST, "demo-web")])

    def test_the_module_reads_no_secret_and_runs_no_curl(self):
        # The plan never holds the key: it has no read of its own for it.
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("read_secret(", "bearer", "curl", "secrets versions", "ctx.write("):
            self.assertNotIn(word, text)


# ---------------------------------------------------------------------------
# Stage 5b: the tenants in the row, and what is no longer declared

ACME, GLOBEX = "acme.demo-dev.aleogr.dev", "globex.demo-dev.aleogr.dev"
FOUR = (API_HOST, WEB_HOST, ACME, GLOBEX)


def with_tenants(*names):
    d = decl(ADDRESSED, environments=True)
    d["environments"] = {"dev": {"tenants": list(names)}}
    return d


def four(mapping=None, record=None, differs=None, **over):
    """addressed() for the two components and the tenants acme and globex: the state of
    each host's mapping and record by position (api, web, acme, globex)."""
    mapping = mapping or ("ready",) * 4
    record = record or ("ready",) * 4
    a = addressed()
    a["gcp_address-describe"] = res(addresses=[
        {"host": h, "service": "s", "state": st} for h, st in zip(FOUR, mapping)])
    a["cloudflare_record-describe"] = res(key="ready", hosts=[
        dict({"host": h, "record": st}, **({"differs": list(differs or ["comment"])}
                                           if st == "other" else {}))
        for h, st in zip(FOUR, record)])
    a.update(over)
    return a


def listed(*hosts):
    """gcp_address-list's result."""
    return res(mappings=[{"host": h, "service": "demo-web"} for h in sorted(hosts)])


def marked(*records, **over):
    """cloudflare_record-list's result: (name, type) pairs."""
    o = dict(key="ready", records=[{"name": n, "type": t} for n, t in sorted(records)])
    o.update(over)
    return res(**o)


def delete(host):
    return ("gcloud beta run domain-mappings delete --domain=%s --region=us-central1 "
            "--project=%s" % (host, PID))


def judged(a, mapping="blocked", record="blocked", over=None):
    """Adds to the answers `a` the two removing skills in mode=plan (stage 6.1a): of
    each host asked, the mapping is `mapping` when gcp_address-list names the host and
    the record is `record` when cloudflare_record-list does, `absent` otherwise.
    `over`: {host: (its mapping, its record)}."""
    over = over or {}

    def names(skill_name, key, field):
        try:
            return [x[field] for x in a[skill_name]["outputs"][key]]
        except (KeyError, TypeError):
            return []

    def of_mappings(args):
        assert args["mode"] == "plan", args
        hosts = args["hosts"].split(",")
        found = names("gcp_address-list", "mappings", "host")
        return res(addresses=[
            {"host": h, "reason": None,
             "state": over[h][0] if h in over else (mapping if h in found else "absent")}
            for h in hosts])

    def of_records(args):
        assert args["mode"] == "plan", args
        hosts = args["hosts"].split(",")
        found = names("cloudflare_record-list", "records", "name")
        return res(key="ready", hosts=[
            {"host": h, "differs": [],
             "record": over[h][1] if h in over else (record if h in found else "absent")}
            for h in hosts])

    a["gcp_address-remove"] = of_mappings
    a["cloudflare_record-remove"] = of_records
    return a


class TestTenants(Base):
    def row(self, p):
        return self.rows(p).get("addresses")

    def test_the_tenants_hosts_are_read_after_the_components(self):
        p, c = self.plan(with_tenants("acme", "globex"), four())
        self.assertEqual(self.row(p), ("as declared", "none"))
        self.assertEqual(dict(c.calls)["gcp_address-describe"]["addresses"],
                         "%s=demo-api,%s=demo-web,%s=demo-web,%s=demo-web" % FOUR)
        self.assertEqual(dict(c.calls)["cloudflare_record-describe"]["hosts"],
                         ",".join(FOUR))
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)
        self.assertEqual(p.status, "unchanged")

    def test_the_block_names_the_tenant_of_a_host_and_keeps_the_holder(self):
        p, _c = self.plan(with_tenants("acme", "globex"), four())
        ready = {"state": "as declared", "mapping": "ready", "record": "ready"}
        self.assertEqual(p.outputs["addresses"], [
            dict(ready, component="api", host=API_HOST, url="https://" + API_HOST),
            dict(ready, component="web", host=WEB_HOST, url="https://" + WEB_HOST),
            dict(ready, component="web", host=ACME, url="https://" + ACME, tenant="acme",
                 environment="dev"),
            dict(ready, component="web", host=GLOBEX, url="https://" + GLOBEX,
                 tenant="globex", environment="dev")])
        # A component's entry has neither key, and the keys come last.
        self.assertEqual(list(p.outputs["addresses"][1]),
                         ["component", "host", "url", "state", "mapping", "record"])
        self.assertEqual(list(p.outputs["addresses"][2])[-2:], ["tenant", "environment"])
        self.assertEqual(p.outputs["repositoryTenants"], ["acme", "globex"])
        # Without tenants the block has no such key.
        p, _c = self.plan(decl(ADDRESSED, environments=True), addressed())
        self.assertNotIn("repositoryTenants", p.outputs)
        self.assertTrue(all("tenant" not in a for a in p.outputs["addresses"]))

    def test_a_tenant_missing_is_the_rows_state_to_create(self):
        for mapping, record in ((("ready", "ready", "missing", "ready"), None),
                                (None, ("ready", "ready", "missing", "ready")),
                                (("ready", "ready", "missing", "ready"),
                                 ("ready", "ready", "missing", "ready"))):
            p, _c = self.plan(with_tenants("acme", "globex"), four(mapping, record))
            self.assertEqual(self.row(p), ("missing: " + ACME, "create"))
            lines = skill.answer_lines(p)
            self.assertIn(skill.ADDRESSES_CREATE_LINE % ACME, lines)
            self.assertIn(skill.ADDRESSES_AS_DECLARED_LINE
                          % ", ".join(sorted((API_HOST, WEB_HOST, GLOBEX))), lines)
            self.assertEqual(p.status, "would-update")
            self.assertEqual(lines[-1], "1 item has an action other than none: "
                                        "project-apply makes it.")

    def test_a_tenant_that_needs_attention_beside_a_missing_one(self):
        # globex's mapping reaches another service; acme is plainly missing. The row
        # keeps the most urgent state; acme is announced as made, and nothing is held.
        p, _c = self.plan(with_tenants("acme", "globex"),
                          four(("ready", "ready", "missing", "other"),
                               ("ready", "ready", "missing", "ready")))
        self.assertEqual(self.row(p), ("needs attention: " + GLOBEX, "fix by hand"))
        lines = skill.answer_lines(p)
        self.assertIn(skill.ADDRESSES_CREATE_LINE % ACME, lines)
        self.assertEqual([l for l in lines if l.startswith("Not made yet")], [])
        # The last line never denies the write the line above announces.
        self.assertEqual(lines[-1], "1 item has an action other than none: project-apply "
                                    "makes what is missing of it, and the rest is the "
                                    "owner's to do (addresses).")
        self.assertTrue(skill.makes_addresses(p))
        self.assertEqual(p.status, "pending")
        self.assertEqual([x["item"] for x in p.pending], ["address: " + GLOBEX])
        self.assertEqual([a["state"] for a in p.outputs["addresses"]],
                         ["as declared", "as declared", "missing", "needs attention"])

    def test_not_made_yet_is_only_a_host_that_itself_needs_attention(self):
        # globex: its mapping is another's and it has no record. That record is not
        # made while the mapping is to fix; acme, plainly missing, is.
        p, _c = self.plan(with_tenants("acme", "globex"),
                          four(("ready", "ready", "missing", "other"),
                               ("ready", "ready", "missing", "missing")))
        lines = skill.answer_lines(p)
        self.assertIn(skill.ADDRESSES_HELD_LINE % GLOBEX, lines)
        self.assertIn(skill.ADDRESSES_CREATE_LINE % ACME, lines)
        self.assertNotIn(ACME, skill.ADDRESSES_HELD_LINE % GLOBEX)
        # Both pieces of the host that needs attention exist: no such line.
        p, _c = self.plan(with_tenants("acme", "globex"),
                          four(("ready", "ready", "ready", "refused")))
        self.assertEqual([l for l in skill.answer_lines(p) if l.startswith("Not made yet")],
                         [])

    def test_the_sentence_of_an_address_that_needs_attention_is_said_once(self):
        # In the plan's answer: the line under the table, and no other line with it. The
        # item keeps its `how` in the block.
        for mapping, record, differs in (
                (("ready", "ready", "ready", "other"), None, None),
                (("ready", "ready", "ready", "refused"), None, None),
                (None, ("ready", "ready", "ready", "other"), ["content"]),
                (None, ("ready", "ready", "ready", "other"), ["owner"])):
            p, _c = self.plan(with_tenants("acme", "globex"),
                              four(mapping, record, differs))
            self.assertEqual(len(p.pending), 1)
            how = p.pending[0]["how"]
            lines = skill.answer_lines(p)
            start = how[:60]
            self.assertEqual(len([l for l in lines if start.lower() in l.lower()]), 1,
                             lines)
            self.assertEqual(" ".join(lines).lower().count(how.lower()), 1)


class TestNotDeclared(Base):
    """What is in the cloud and no longer declared, with a piece that is not the
    tooling's (the two removing skills answer `blocked` here): told, for the owner,
    in the words of stage 5b. TestRemovals has what the plan removes."""

    def planned(self, answers, components=None, tenants=None):
        d = decl(ADDRESSED if components is None else components, environments=True)
        if tenants:
            d["environments"] = {"dev": {"tenants": list(tenants)}}
        return self.plan(d, answers)

    def base(self, **over):
        a = addressed()
        a["gcp_address-list"] = listed(API_HOST, WEB_HOST)
        a["cloudflare_record-list"] = marked((API_HOST, "CNAME"), (WEB_HOST, "CNAME"))
        a.update(over)
        return judged(a)

    def under(self, p):
        lines = skill.answer_lines(p)
        return lines[lines.index("") + 1:-2] if "" in lines[:-2] else []

    OLD = "demo-old-dev.aleogr.dev"
    CLOSING = "The owner removes these by hand: the tooling does not remove what it did not make."

    def test_everything_declared_adds_nothing(self):
        plain, _c = self.planned(addressed())
        p, c = self.planned(self.base())
        self.assertEqual(skill.answer_lines(p), skill.answer_lines(plain))
        self.assertEqual(p.outputs, plain.outputs)
        self.assertNotIn("notDeclared", p.outputs)
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)

    def test_the_two_reads_their_arguments_and_their_place(self):
        p, c = self.planned(self.base())
        names = c.skills()
        self.assertEqual(names.count("gcp_address-list"), 1)
        self.assertEqual(names.count("cloudflare_record-list"), 1)
        self.assertTrue(names.index("cloudflare_record-describe")
                        < names.index("gcp_address-list")
                        < names.index("cloudflare_record-list")
                        < names.index("github_variables-set"))
        self.assertEqual(dict(c.calls)["gcp_address-list"],
                         {"projectId": PID, "region": "us-central1"})
        self.assertEqual(dict(c.calls)["cloudflare_record-list"], {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo"})
        # The shared project is not read again for it.
        self.assertEqual(len([a for n, a in c.calls if n == "gcp_environment-describe"
                              and a.get("platform") == "shared"]), 1)

    def test_a_mapping_only_a_record_only_and_both(self):
        for mappings_, records_, entry, removal in (
                ([self.OLD], [], {"host": self.OLD, "mapping": True, "record": None, "removal": "blocked"},
                 delete(self.OLD)),
                ([], [(self.OLD, "CNAME")],
                 {"host": self.OLD, "mapping": False, "record": "CNAME", "removal": "blocked"},
                 "the CNAME record %s in the DNS zone of aleogr.dev" % self.OLD),
                ([self.OLD], [(self.OLD, "CNAME")],
                 {"host": self.OLD, "mapping": True, "record": "CNAME", "removal": "blocked"},
                 "%s, and the CNAME record %s in the DNS zone of aleogr.dev"
                 % (delete(self.OLD), self.OLD))):
            with self.subTest(entry=entry):
                p, _c = self.planned(self.base(**{
                    "gcp_address-list": listed(API_HOST, WEB_HOST, *mappings_),
                    "cloudflare_record-list": marked(
                        (API_HOST, "CNAME"), (WEB_HOST, "CNAME"), *records_)}))
                self.assertEqual(p.outputs["notDeclared"], [entry])
                self.assertEqual(self.under(p), [
                    "Not declared, still there: %s.%s" % (self.OLD, OWNER_ONLY),
                    "To remove %s: %s." % (self.OLD, removal), self.CLOSING])

    def test_a_mapping_made_by_hand_is_told_by_its_host(self):
        """gcp_address-list gives `service` null for a mapping whose service is not one
        of this tooling's names: the comparison uses the hosts only, so the list is
        read, and the mapping is told like any other that is not declared."""
        hand = "handmade.aleogr.dev"
        mappings_ = listed(API_HOST, WEB_HOST, self.OLD)
        mappings_["outputs"]["mappings"].append({"host": hand, "service": None})
        p, _c = self.planned(self.base(**{
            "gcp_address-list": mappings_,
            "cloudflare_record-list": marked((API_HOST, "CNAME"), (WEB_HOST, "CNAME"))}))
        self.assertEqual(p.outputs["notDeclared"], [
            {"host": self.OLD, "mapping": True, "record": None, "removal": "blocked"},
            {"host": hand, "mapping": True, "record": None, "removal": "blocked"}])
        self.assertEqual(self.under(p), [
            "Not declared, still there: %s, %s.%s" % (self.OLD, hand, OWNER_ONLY),
            "To remove %s: %s." % (self.OLD, delete(self.OLD)),
            "To remove %s: %s." % (hand, delete(hand)), self.CLOSING])
        self.assertNotIn("could not be read", " ".join(skill.answer_lines(p)))
        # A declared host mapped by hand to another service is still a declared host.
        mappings_ = res(mappings=[{"host": API_HOST, "service": None},
                                  {"host": WEB_HOST, "service": "demo-web"}])
        p, _c = self.planned(self.base(**{
            "gcp_address-list": mappings_,
            "cloudflare_record-list": marked((API_HOST, "CNAME"), (WEB_HOST, "CNAME"))}))
        self.assertNotIn("notDeclared", p.outputs)
        self.assertEqual(self.under(p), [])

    def test_it_changes_no_row_no_status_and_not_nothing_to_do(self):
        plain, _c = self.planned(addressed())
        p, _c = self.planned(self.base(**{
            "gcp_address-list": listed(API_HOST, WEB_HOST, self.OLD),
            "cloudflare_record-list": marked((self.OLD, "CNAME"))}))
        self.assertEqual(p.items, plain.items)
        self.assertEqual((p.status, p.pending), ("unchanged", []))
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)
        rest = dict(p.outputs)
        del rest["notDeclared"]
        self.assertEqual(rest, plain.outputs)
        # Beside a row that acts: the row, its count and its lines are as without it.
        acting, _c = self.planned(addressed(mappings(web="missing")))
        p, _c = self.planned(self.base(**{
            "gcp_address-describe": mappings(web="missing"),
            "gcp_address-list": listed(API_HOST, self.OLD)}))
        self.assertEqual((p.items, p.status), (acting.items, acting.status))
        self.assertEqual(skill.answer_lines(p)[-1], skill.answer_lines(acting)[-1])
        own = skill.answer_lines(acting)
        got = skill.answer_lines(p)
        self.assertEqual(got[:len(own) - 2], own[:-2])  # after the other address lines
        self.assertEqual(got[len(own) - 2], "Not declared, still there: %s.%s"
                         % (self.OLD, OWNER_ONLY))

    def test_the_hosts_are_sorted_each_once_with_every_type(self):
        z, a = "demo-z-dev.aleogr.dev", "aaa.demo-dev.aleogr.dev"
        p, _c = self.planned(self.base(**{
            "gcp_address-list": listed(z, a, API_HOST, WEB_HOST),
            "cloudflare_record-list": marked((z, "TXT"), (z, "A"), (z, "A"),
                                             (a, "CNAME"))}))
        self.assertEqual(p.outputs["notDeclared"], [
            {"host": a, "mapping": True, "record": "CNAME", "removal": "blocked"},
            {"host": z, "mapping": True, "record": "A, TXT", "removal": "blocked"}])
        under = self.under(p)
        self.assertEqual(under[0], "Not declared, still there: %s, %s.%s"
                         % (a, z, OWNER_ONLY))
        self.assertEqual(under[2], "To remove %s: %s, and the A, TXT records %s in the DNS "
                                   "zone of aleogr.dev." % (z, delete(z), z))
        self.assertEqual(under[-1], self.CLOSING)
        self.assertEqual(len(under), 4)

    def test_a_declared_name_is_never_listed_whatever_its_record_is(self):
        # A record of another type on a declared name is the row's matter, not this one.
        p, _c = self.planned(self.base(**{
            "cloudflare_record-list": marked((WEB_HOST, "A"), (WEB_HOST, "CNAME"))}))
        self.assertNotIn("notDeclared", p.outputs)

    def test_a_tenant_taken_out_of_the_declaration_is_listed(self):
        with_acme = four(**{"gcp_address-list": listed(*FOUR),
                            "cloudflare_record-list": marked(*[(h, "CNAME") for h in FOUR])})
        p, _c = self.plan(with_tenants("acme", "globex"), with_acme)
        self.assertNotIn("notDeclared", p.outputs)
        a = self.base(**{"gcp_address-list": listed(API_HOST, WEB_HOST, ACME),
                         "cloudflare_record-list": marked(
                             (API_HOST, "CNAME"), (WEB_HOST, "CNAME"), (ACME, "CNAME"))})
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["notDeclared"],
                         [{"host": ACME, "mapping": True, "record": "CNAME", "removal": "blocked"}])
        self.assertEqual(self.under(p), [
            "Not declared, still there: %s.%s" % (ACME, OWNER_ONLY),
            "To remove %s: %s, and the CNAME record %s in the DNS zone of aleogr.dev."
            % (ACME, delete(ACME), ACME), self.CLOSING])
        self.assertEqual(self.rows(p)["addresses"], ("as declared", "none"))
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)

    # -- a declaration with no address ------------------------------------------

    def no_address(self, **over):
        a = addressed()
        for name in ("gcp_address-describe", "cloudflare_record-describe",
                     "cloudflare_record-list"):
            del a[name]  # a call would raise KeyError
        a.update(over)
        return judged(a)

    def test_no_address_and_no_mapping_is_one_read_and_nothing_else(self):
        p, c = self.planned(self.no_address(), [API, WEB])
        self.assertEqual(c.skills().count("gcp_address-list"), 1)
        self.assertEqual(c.skills()[c.skills().index("gcp_deploy-describe") + 1],
                         "gcp_address-list")
        # No defaults of an address, nothing of the DNS plugin: the block and the lines
        # are those of before. The shared project is read once, by step 12a (stage
        # 6.1c-1).
        self.assertEqual(c.calls.count(("gcp_environment-describe", {
            "project": "shared", "platform": "shared"})), 1)
        self.assertEqual(c.suites_asked, list(skill.SUITE_COMMANDS))
        self.assertEqual(c.required_asked, [])
        self.assertNotIn("domain", p.reads.values)
        for key in ("addresses", "repositoryAddresses", "notDeclared", "repositoryTenants"):
            self.assertNotIn(key, p.outputs)
        self.assertEqual(self.under(p), [])
        self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                         ("unchanged", skill.NOTHING_TO_DO))

    def test_no_address_and_a_mapping_found_reads_the_records_too(self):
        p, c = self.planned(self.no_address(**{
            "gcp_address-list": listed(WEB_HOST),
            "cloudflare_record-list": marked((WEB_HOST, "CNAME"), (API_HOST, "CNAME"))}),
            [API, WEB])
        names = c.skills()
        at = names.index("gcp_address-list")
        # Stage 6.1c-1: the shared project was read by step 12a, and is not read again.
        self.assertEqual(names[at:at + 2], ["gcp_address-list", "cloudflare_record-list"])
        self.assertEqual(c.calls.count(("gcp_environment-describe", {
            "project": "shared", "platform": "shared"})), 1)
        self.assertEqual(c.calls[at + 1][1], {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo"})
        self.assertEqual(p.outputs["notDeclared"], [
            {"host": API_HOST, "mapping": False, "record": "CNAME", "removal": "blocked"},
            {"host": WEB_HOST, "mapping": True, "record": "CNAME", "removal": "blocked"}])
        self.assertEqual(self.under(p), [
            "Not declared, still there: %s, %s.%s" % (API_HOST, WEB_HOST, OWNER_ONLY),
            "To remove %s: the CNAME record %s in the DNS zone of aleogr.dev."
            % (API_HOST, API_HOST),
            "To remove %s: %s, and the CNAME record %s in the DNS zone of aleogr.dev."
            % (WEB_HOST, delete(WEB_HOST), WEB_HOST), self.CLOSING])
        # No row of addresses, the rows and the status of before; no shared id anywhere.
        self.assertNotIn("addresses", self.rows(p))
        self.assertNotIn("addresses", p.outputs)
        self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                         ("unchanged", skill.NOTHING_TO_DO))
        self.assertNotIn(SHARED, json.dumps(p.outputs) + " ".join(skill.answer_lines(p)))

    def test_no_address_a_mapping_and_the_key_not_ready_or_no_shared_project(self):
        line = ("Not declared, still there: %s. The DNS records were not read: "
                "the DNS key is not ready.%s" % (WEB_HOST, OWNER_ONLY))
        for key in ("not stored", "refused"):
            p, c = self.planned(self.no_address(**{
                "gcp_address-list": listed(WEB_HOST),
                "cloudflare_record-list": res(key=key, records=[])}), [API, WEB])
            self.assertEqual(self.under(p), [line, "To remove %s: %s." % (
                WEB_HOST, delete(WEB_HOST)), self.CLOSING])
            self.assertEqual(p.outputs["notDeclared"],
                             [{"host": WEB_HOST, "mapping": True, "record": None, "removal": "blocked"}])
            self.assertEqual(p.status, "unchanged")
        # No shared project: no secret holds the key, and the record skill is not invoked.
        a = self.no_address(**{"gcp_address-list": listed(WEB_HOST)})
        dev = everything()["gcp_environment-describe"]
        a["gcp_environment-describe"] = (
            lambda args: copy.deepcopy(res(exists=False) if args.get("platform") == "shared"
                                       else dev))
        p, c = self.planned(a, [API, WEB])
        self.assertNotIn("cloudflare_record-list", c.skills())
        self.assertEqual(self.under(p)[0], line)

    def test_no_address_a_mapping_and_no_dns_plugin_says_so_and_does_not_fail(self):
        sentence = common.NOT_FOUND_SENTENCE.format(command=skill.DNS)
        absent = {"status": "failed", "callError": "not-found", "answer": [sentence],
                  "outputs": {}, "pending": []}
        p, c = self.planned(self.no_address(**{
            "gcp_address-list": listed(WEB_HOST), "cloudflare_record-list": absent}),
            [API, WEB])
        self.assertEqual(p.status, "unchanged")
        self.assertIsNone(p.failure)
        self.assertEqual(self.under(p), [
            "Not declared, still there: %s. The DNS records were not read: the "
            "plugin aleogr-dns-cloudflare is not installed.%s" % (WEB_HOST, OWNER_ONLY),
            "To remove %s: %s." % (WEB_HOST, delete(WEB_HOST)), self.CLOSING])
        self.assertNotIn(sentence, skill.answer_lines(p))
        # It is still not required, and not asked for its suite, without an address.
        self.assertEqual((c.suites_asked, c.required_asked),
                         (list(skill.SUITE_COMMANDS), []))

    def test_no_address_and_a_shared_project_that_cannot_be_read(self):
        a = self.no_address(**{"gcp_address-list": listed(WEB_HOST)})
        dev = everything()["gcp_environment-describe"]
        a["gcp_environment-describe"] = (
            lambda args: copy.deepcopy(res("failed", answer=["It failed for %s." % SHARED])
                                       if args.get("platform") == "shared" else dev))
        p, c = self.planned(a, [API, WEB])
        self.assertIsNone(p.failure)
        self.assertNotIn("cloudflare_record-list", c.skills())
        self.assertEqual(self.under(p), [
            "What is no longer declared could not be read: the read of the DNS records "
            "marked aleogr:demo failed.",
            "Not declared, still there: %s.%s" % (WEB_HOST, OWNER_ONLY),
            "To remove %s: %s." % (WEB_HOST, delete(WEB_HOST)), self.CLOSING])
        self.assertNotIn(SHARED, " ".join(skill.answer_lines(p)) + json.dumps(p.outputs))

    # -- the key, and the reads that fail -----------------------------------------

    def test_the_key_not_ready_compares_the_mappings_only(self):
        for key in ("not stored", "refused"):
            a = self.base(**{"cloudflare_record-describe": records(key=key),
                             "gcp_address-list": listed(API_HOST, self.OLD)})
            del a["cloudflare_record-list"]  # not invoked: the key is known not ready
            p, c = self.planned(a)
            self.assertEqual(self.rows(p)["addresses"],
                             ("waits for the DNS key", "prepare the platform"))
            under = self.under(p)
            self.assertEqual(under, [
                skill.KEY_LINE,
                "Not declared, still there: %s. The DNS records were not read: "
                "the DNS key is not ready.%s" % (self.OLD, OWNER_ONLY),
                "To remove %s: %s." % (self.OLD, delete(self.OLD)), self.CLOSING])
            self.assertEqual(p.outputs["notDeclared"],
                             [{"host": self.OLD, "mapping": True, "record": None, "removal": "blocked"}])
        # Nothing found: no line at all about it (the row's own line tells of the key).
        a = self.base(**{"cloudflare_record-describe": records(key="not stored")})
        del a["cloudflare_record-list"]
        p, _c = self.planned(a)
        self.assertEqual(self.under(p), [skill.KEY_LINE])

    def test_a_failed_read_of_either_list_is_a_line_never_a_failed_plan(self):
        plain, _c = self.planned(addressed())
        failed = res("failed", answer=["The domain mappings of %s could not be read in "
                                       "us-central1." % PID], mappings=None)
        mappings_line = ("What is no longer declared could not be read: the read of the "
                         "domain mappings of the GCP project of dev failed.")
        records_line = ("What is no longer declared could not be read: the read of the DNS "
                        "records marked aleogr:demo failed.")
        both_line = ("What is no longer declared could not be read: the read of the domain "
                     "mappings of the GCP project of dev failed, and the read of the DNS "
                     "records marked aleogr:demo failed.")
        bad_records = (
            res("failed", answer=["Cloudflare refused the read of %s." % SHARED],
                key="ready", records=None),
            res("failed", key=None, records=None),
            res(key="ready", records=None),
            res(key="ready", records=[{"name": "x"}]),
            res(key="ready", records=[{"name": "*.aleogr.dev", "type": "CNAME"}]),
            res(key="ready", records=[{"name": "demo-dev.example.net", "type": "CNAME"}]),
            res(key="ready", records=[{"name": WEB_HOST, "type": "cname"}]),
            res(key="other", records=[]),
            "not a result")
        bad_mappings = (failed, res(mappings=None), res(mappings="x"),
                        res(mappings=[{"host": "UPPER.example.dev", "service": "s"}]),
                        res(mappings=[{"service": "s"}]), res("failed", mappings=[]), None)
        for bad in bad_mappings:
            p, c = self.planned(self.base(**{"gcp_address-list": bad}))
            self.assertIsNone(p.failure)
            self.assertEqual(self.under(p), [mappings_line])
            self.assertEqual((p.items, p.status, p.outputs),
                             (plain.items, plain.status, plain.outputs))
            self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)
            # With an address the records are still read and compared.
            self.assertIn("cloudflare_record-list", c.skills())
        for bad in bad_records:
            p, _c = self.planned(self.base(**{"cloudflare_record-list": bad}))
            self.assertIsNone(p.failure)
            self.assertEqual(self.under(p), [records_line])
            self.assertEqual((p.items, p.status, p.outputs),
                             (plain.items, plain.status, plain.outputs))
            self.assertNotIn(SHARED, " ".join(skill.answer_lines(p)))
        p, _c = self.planned(self.base(**{"gcp_address-list": failed,
                                          "cloudflare_record-list": bad_records[0]}))
        self.assertEqual(self.under(p), [both_line])
        # What one list shows is still told when the other was not read.
        p, _c = self.planned(self.base(**{
            "gcp_address-list": failed,
            "cloudflare_record-list": marked((self.OLD, "CNAME"))}))
        self.assertEqual(self.under(p), [
            mappings_line, "Not declared, still there: %s.%s" % (self.OLD, OWNER_ONLY),
            "To remove %s: the CNAME record %s in the DNS zone of aleogr.dev."
            % (self.OLD, self.OLD), self.CLOSING])
        p, _c = self.planned(self.base(**{
            "gcp_address-list": listed(self.OLD),
            "cloudflare_record-list": bad_records[0]}))
        self.assertEqual(self.under(p), [
            records_line, "Not declared, still there: %s.%s" % (self.OLD, OWNER_ONLY),
            "To remove %s: %s." % (self.OLD, delete(self.OLD)), self.CLOSING])
        # Without an address a failed list of mappings asks nothing more.
        p, c = self.planned(self.no_address(**{"gcp_address-list": failed}), [API, WEB])
        self.assertEqual(self.under(p), [mappings_line])
        # The GCP project of dev, and the shared project by step 12a (stage 6.1c-1), and
        # the one read of hom, not declared (stage 6.3c).
        self.assertEqual(c.skills().count("gcp_environment-describe"), 3)

    def test_not_read_while_the_services_have_an_action_or_the_plan_stops_before(self):
        for deploy in (res(services=[], missing=["api", "web"], differing=[], waiting=[]),
                       res(services=[{"component": "web", "exists": True,
                                      "differences": ["open"], "placeholder": False}],
                           missing=[], differing=["web"], waiting=[])):
            a = self.base(**{"gcp_deploy-describe": deploy})
            for name in ("gcp_address-list", "cloudflare_record-list"):
                del a[name]
            p, c = self.planned(a)
            self.assertIsNone(p.failure)
            self.assertNotIn("notDeclared", p.outputs)
        # The login not prepared: the services are not read, nor the mappings.
        a = self.base(**{"gcp_login-describe": res(prepared=False, readable=True)})
        for name in ("gcp_address-list", "cloudflare_record-list"):
            del a[name]
        p, c = self.planned(a)
        self.assertIsNone(p.failure)
        # No component: no service, no list.
        a = everything(components=False)
        del a["gcp_address-list"]
        p, c = self.plan(decl(environments=True), a)
        self.assertIsNone(p.failure)

    def test_read_when_the_services_only_wait_for_their_first_deploy(self):
        deploy = res(services=[], missing=[], differing=[], waiting=["api", "web"])
        p, c = self.planned(self.base(**{"gcp_deploy-describe": deploy,
                                         "gcp_address-list": listed(self.OLD)}))
        self.assertEqual(p.outputs["notDeclared"][0]["host"], self.OLD)

    def test_both_reads_are_reads_and_the_removal_is_text(self):
        p, c = self.planned(self.base(**{"gcp_address-list": listed(self.OLD)}))
        for name, args in c.calls:
            if name in ("gcp_address-list", "cloudflare_record-list"):
                self.assertNotIn("mode", args)
        self.assertNotIn("delete", " ".join(c.skills()))
        # The module has no runner of its own: the command it prints is a sentence.
        with open(skill.__file__, encoding="utf-8") as f:
            text = f.read()
        for word in ("ctx.read(", "ctx.write(", "ctx.run(", "subprocess", '["gcloud"'):
            self.assertNotIn(word, text)
        self.assertEqual(skill.REMOVE_MAPPING % ("h", "r", "p"),
                         "gcloud beta run domain-mappings delete --domain=h --region=r "
                         "--project=p")


class TestRemovals(Base):
    """Stage 6.1a: a host that is no longer declared and is the tooling's is an action
    of the plan, under confirmRemove; one with a piece that is not the tooling's stays
    the owner's; one whose pieces were not all read is told, and nothing of it is
    removed."""

    OLD = "demo-old-dev.aleogr.dev"
    GONE = "demo-gone-dev.aleogr.dev"

    def answers(self, hosts=None, record_hosts=None, **kw):
        hosts = [self.OLD] if hosts is None else hosts
        record_hosts = hosts if record_hosts is None else record_hosts
        a = addressed()
        a["gcp_address-list"] = listed(API_HOST, WEB_HOST, *hosts)
        a["cloudflare_record-list"] = marked(
            (API_HOST, "CNAME"), (WEB_HOST, "CNAME"), *[(h, "CNAME") for h in record_hosts])
        return judged(a, kw.pop("mapping", "removable"), kw.pop("record", "removable"), **kw)

    def planned(self, answers):
        return self.plan(decl(ADDRESSED, environments=True), answers)

    def under(self, p):
        lines = skill.answer_lines(p)
        return lines[lines.index("") + 1:-2] if "" in lines[:-2] else []

    def test_a_plan_with_no_such_host_makes_no_new_call(self):
        a = addressed()  # no answer for either removing skill: a call would raise
        a["gcp_address-list"] = listed(API_HOST, WEB_HOST)
        a["cloudflare_record-list"] = marked((API_HOST, "CNAME"), (WEB_HOST, "CNAME"))
        p, c = self.planned(a)
        self.assertNotIn("gcp_address-remove", c.skills())
        self.assertNotIn("cloudflare_record-remove", c.skills())
        for key in ("notDeclared", "removes", "folderRemoves"):
            self.assertNotIn(key, p.outputs)
        self.assertNotIn("removals", self.rows(p))
        self.assertEqual(skill.answer_lines(p)[-1], skill.NOTHING_TO_DO)

    def test_a_removable_host_is_an_action_under_its_confirmation(self):
        p, c = self.planned(self.answers())
        self.assertEqual(p.outputs["notDeclared"], [
            {"host": self.OLD, "mapping": True, "record": "CNAME", "removal": "removable"}])
        self.assertEqual(p.outputs["removes"], [self.OLD])
        self.assertEqual(p.items[-1],
                         ("removals", "1 address no longer declared", "remove"))
        self.assertEqual(p.status, "would-update")
        self.assertEqual(self.under(p), [
            "This plan removes the address %s: project-apply runs it only with "
            "confirmRemove=%s." % (self.OLD, self.OLD)])
        self.assertEqual(skill.answer_lines(p)[-1],
                         "1 item has an action other than none: project-apply makes it.")
        self.assertNotIn("gcloud", " ".join(skill.answer_lines(p)))
        self.assertEqual(p.pending, [])

    def test_the_two_calls_their_arguments_and_their_place(self):
        p, c = self.planned(self.answers())
        names = c.skills()
        self.assertEqual(names[names.index("cloudflare_record-list") + 1:][:2],
                         ["gcp_address-remove", "cloudflare_record-remove"])
        self.assertEqual((names.count("gcp_address-remove"),
                          names.count("cloudflare_record-remove")), (1, 1))
        calls = dict(c.calls)
        self.assertEqual(calls["gcp_address-remove"], {
            "projectId": PID, "region": "us-central1", "project": "demo",
            "domain": "aleogr.dev", "hosts": self.OLD, "mode": "plan"})
        self.assertEqual(calls["cloudflare_record-remove"], {
            "projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
            "project": "demo", "hosts": self.OLD, "mode": "plan"})
        self.assertNotIn(SHARED, json.dumps(p.outputs) + " ".join(skill.answer_lines(p)))

    def test_one_piece_gone_and_the_other_the_tooling_s_is_removable(self):
        for over in ((("removable", "absent")), ("absent", "removable")):
            p, _c = self.planned(self.answers(over={self.OLD: over}))
            self.assertEqual(p.outputs["removes"], [self.OLD], over)

    def test_two_hosts_are_sorted_and_joined_by_a_comma_in_the_argument(self):
        p, _c = self.planned(self.answers([self.OLD, self.GONE]))
        self.assertEqual(p.outputs["removes"], [self.GONE, self.OLD])
        self.assertEqual(self.under(p), [
            "This plan removes the addresses %s, %s: project-apply runs it only with "
            "confirmRemove=%s,%s." % (self.GONE, self.OLD, self.GONE, self.OLD)])
        self.assertEqual(p.items[-1],
                         ("removals", "2 addresses no longer declared", "remove"))

    def test_a_blocked_piece_keeps_the_host_for_the_owner(self):
        for over in (("blocked", "removable"), ("removable", "blocked"),
                     ("blocked", "absent"), ("absent", "blocked")):
            p, _c = self.planned(self.answers(over={self.OLD: over}))
            self.assertNotIn("removes", p.outputs)
            self.assertNotIn("removals", self.rows(p))
            self.assertEqual(p.outputs["notDeclared"][0]["removal"], "blocked")
            self.assertEqual(self.under(p)[0],
                             "Not declared, still there: %s.%s" % (self.OLD, OWNER_ONLY))
            self.assertEqual(self.under(p)[-1], skill.NOTHING_REMOVED_LINE)
            self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                             ("unchanged", skill.NOTHING_TO_DO))

    def test_a_host_outside_the_rule_of_names_is_never_passed(self):
        hand, other = "handmade.aleogr.dev", "other-dev.aleogr.dev"
        deep = "a.b.demo-dev.aleogr.dev"
        a = self.answers([self.OLD, hand, other, deep], record_hosts=[self.OLD])
        p, c = self.planned(a)
        for name, args in c.calls:
            if name in ("gcp_address-remove", "cloudflare_record-remove"):
                self.assertEqual(args["hosts"], self.OLD)
        classes = dict((x["host"], x["removal"]) for x in p.outputs["notDeclared"])
        self.assertEqual(classes, {self.OLD: "removable", hand: "blocked",
                                   other: "blocked", deep: "blocked"})
        self.assertEqual(p.outputs["removes"], [self.OLD])
        under = self.under(p)
        self.assertTrue(under[0].startswith("This plan removes the address %s:" % self.OLD))
        self.assertEqual(under[1], "Not declared, still there: %s, %s, %s.%s"
                         % (deep, hand, other, OWNER_ONLY))
        self.assertEqual(len(under), 6)
        self.assertNotIn("To remove %s" % self.OLD, " ".join(under))

    def test_the_key_not_ready_leaves_every_host_not_read(self):
        a = self.answers()
        a["cloudflare_record-describe"] = records(key="not stored")
        del a["cloudflare_record-list"]
        del a["cloudflare_record-remove"]  # not invoked: the list was not read
        p, c = self.planned(a)
        self.assertIn("gcp_address-remove", c.skills())
        self.assertNotIn("removes", p.outputs)
        self.assertNotIn("removals", self.rows(p))
        self.assertEqual(p.outputs["notDeclared"], [
            {"host": self.OLD, "mapping": True, "record": None, "removal": "unread"}])
        self.assertEqual(self.under(p), [
            skill.KEY_LINE,
            "Not declared, still there, and not read whole: %s. Nothing of them is "
            "removed. The DNS records were not read: the DNS key is not ready." % self.OLD])
        self.assertNotIn("gcloud", " ".join(self.under(p)))

    def test_a_failed_list_of_records_leaves_every_host_not_read(self):
        a = self.answers()
        a["cloudflare_record-list"] = res("failed", key="ready", records=None)
        del a["cloudflare_record-remove"]
        p, c = self.planned(a)
        self.assertNotIn("removes", p.outputs)
        self.assertEqual(self.under(p), [
            "What is no longer declared could not be read: the read of the DNS records "
            "marked aleogr:demo failed.",
            "Not declared, still there, and not read whole: %s. Nothing of them is "
            "removed." % self.OLD])

    def test_a_call_in_plan_mode_that_fails_or_lacks_the_host_is_not_read(self):
        ok_m = res(addresses=[{"host": self.OLD, "state": "removable", "reason": None}])
        ok_r = res(key="ready", hosts=[{"host": self.OLD, "record": "removable",
                                        "differs": []}])
        bad = (res("failed", answer=["It failed."], addresses=None),
               res(addresses=[]), res(addresses=None), None, "x",
               res(addresses=[{"host": self.GONE, "state": "removable"}]),
               res(addresses=[{"host": self.OLD, "state": "removed"}]),
               res(addresses=[{"host": self.OLD, "state": "removable"}] * 2))
        line = ("Not declared, still there, and not read whole: %s. Nothing of them is "
                "removed. The read of their pieces failed." % self.OLD)
        for b in bad:
            a = self.answers()
            a["gcp_address-remove"] = b
            a["cloudflare_record-remove"] = ok_r
            p, _c = self.planned(a)
            self.assertIsNone(p.failure)
            self.assertNotIn("removes", p.outputs)
            self.assertEqual(self.under(p), [line])
            self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                             ("unchanged", skill.NOTHING_TO_DO))
        for b in (res("failed", key="ready", hosts=None), res(key="not stored", hosts=[]),
                  res(key="refused", hosts=[]), res(key="ready", hosts=[]), None,
                  res(key=None, hosts=[{"host": self.OLD, "record": "removable"}]),
                  res(key="ready", hosts=[{"host": self.OLD, "record": "ready"}])):
            a = self.answers()
            a["gcp_address-remove"] = ok_m
            a["cloudflare_record-remove"] = b
            p, _c = self.planned(a)
            self.assertNotIn("removes", p.outputs)
            self.assertEqual(self.under(p), [line])

    def test_nothing_found_by_the_second_read_is_not_read(self):
        p, _c = self.planned(self.answers(over={self.OLD: ("absent", "absent")}))
        self.assertNotIn("removes", p.outputs)
        self.assertEqual(p.outputs["notDeclared"][0]["removal"], "unread")

    def test_five_hosts_a_call(self):
        hosts = ["demo-h%d-dev.aleogr.dev" % i for i in range(7)]
        p, c = self.planned(self.answers(hosts))
        for name in ("gcp_address-remove", "cloudflare_record-remove"):
            asked = [a["hosts"].split(",") for n, a in c.calls if n == name]
            self.assertEqual([len(x) for x in asked], [5, 2])
            self.assertEqual(asked[0] + asked[1], hosts)
        self.assertEqual(p.outputs["removes"], hosts)
        self.assertEqual(p.items[-1][1], "7 addresses no longer declared")

    def test_the_three_classes_together(self):
        blocked, unread = "demo-b-dev.aleogr.dev", "demo-u-dev.aleogr.dev"
        a = self.answers([self.OLD, blocked, unread], over={
            blocked: ("blocked", "removable"), unread: ("absent", "absent")})
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removes"], [self.OLD])
        self.assertEqual(self.under(p), [
            "This plan removes the address %s: project-apply runs it only with "
            "confirmRemove=%s." % (self.OLD, self.OLD),
            "Not declared, still there: %s.%s" % (blocked, OWNER_ONLY),
            "To remove %s: %s, and the CNAME record %s in the DNS zone of aleogr.dev."
            % (blocked, delete(blocked), blocked),
            skill.NOTHING_REMOVED_LINE,
            "Not declared, still there, and not read whole: %s. Nothing of them is "
            "removed. The read of their pieces failed." % unread])
        self.assertEqual(skill.answer_lines(p)[-1],
                         "1 item has an action other than none: project-apply makes it.")

    def test_a_declared_host_is_never_passed_whatever_is_at_it(self):
        p, c = self.planned(self.answers())
        for name, args in c.calls:
            if name in ("gcp_address-remove", "cloudflare_record-remove"):
                for h in (API_HOST, WEB_HOST):
                    self.assertNotIn(h, args["hosts"].split(","))

    def test_a_declaration_with_no_address_removes_the_last_one(self):
        a = addressed()
        for name in ("gcp_address-describe", "cloudflare_record-describe"):
            del a[name]
        a["gcp_address-list"] = listed(WEB_HOST)
        a["cloudflare_record-list"] = marked((WEB_HOST, "CNAME"))
        judged(a, "removable", "removable")
        p, c = self.plan(decl([API, WEB], environments=True), a)
        self.assertEqual(p.outputs["removes"], [WEB_HOST])
        self.assertEqual(dict(c.calls)["cloudflare_record-remove"]["domain"], "aleogr.dev")
        self.assertNotIn(SHARED, json.dumps(p.outputs) + " ".join(skill.answer_lines(p)))

    # -- the folder's declaration, not merged -----------------------------------

    def folder(self, copy_value, data):
        a = addressed()
        a["github_checkout-setup"] = res(
            "pending", state="differs", reason=None,
            data={"repositoryCopy": {"json": True, "value": copy_value}})
        a["github_pull-request-open"] = res(folder="ready", changed=[".aleogr/project.json"],
                                            openPullRequest=None)
        return self.plan(data, a)

    def test_a_folder_that_takes_an_address_away_says_what_the_merge_removes(self):
        copy_value = with_tenants("acme", "globex")
        line = "Applying this after the merge removes the address %s, under confirmRemove."
        p, c = self.folder(copy_value, with_tenants("globex"))
        self.assertEqual(self.rows(p)["declaration"], ("changed here", "propose"))
        self.assertIn(line % ACME, skill.answer_lines(p))
        self.assertEqual(p.outputs["folderRemoves"], [ACME])
        self.assertNotIn("removes", p.outputs)
        self.assertNotIn("gcp_address-remove", c.skills())  # no cloud is read
        # A component's address taken away, and with the project's every tenant's.
        only_api = decl([dict(API, address="component"), WEB], environments=True)
        p, _c = self.folder(copy_value, only_api)
        self.assertIn("Applying this after the merge removes the addresses %s, %s, %s, "
                      "under confirmRemove." % (ACME, WEB_HOST, GLOBEX),
                      skill.answer_lines(p))
        # The last address taken away: the domain is read from the defaults.
        p, _c = self.folder(decl(ADDRESSED, environments=True),
                            decl([API, WEB], environments=True))
        self.assertEqual(p.outputs["folderRemoves"], sorted([API_HOST, WEB_HOST]))
        # A change that takes nothing away, and one that adds: no line.
        for data in (with_tenants("acme", "globex", "initech"),
                     decl(ADDRESSED, environments=True, version=1)):
            p, _c = self.folder(with_tenants("acme"), with_tenants("acme", "initech"))
            self.assertNotIn("folderRemoves", p.outputs)
            self.assertNotIn("under confirmRemove", " ".join(skill.answer_lines(p)))

    def test_a_copy_that_cannot_be_read_says_nothing(self):
        a = addressed()
        a["github_checkout-setup"] = res("pending", state="differs", reason=None,
                                         data={"repositoryCopy": {"json": False}})
        a["github_pull-request-open"] = res(folder="ready", changed=[".aleogr/project.json"],
                                            openPullRequest=None)
        p, _c = self.plan(with_tenants("acme"), a)
        self.assertIsNone(p.reads.folder_removes)
        self.assertNotIn("folderRemoves", p.outputs)


# ---------------------------------------------------------------------------
# A component declared public (stage 5c)

WEB_PUBLIC = dict(WEB, public=True)


def served(**opened):
    """gcp_deploy-describe's result for api and web, read with `public`: each service
    says whether it is open (name=True/False; None: the service does not exist)."""
    services = []
    for n in ("api", "web"):
        state = opened.get(n, False)
        s = {"component": n, "exists": state is not None,
             "differences": [] if state else ["closed"], "placeholder": False,
             "url": "https://demo-%s.run.app" % n, "open": bool(state)}
        if n not in opened:
            s["differences"] = []
        services.append(s)
    differing = [s["component"] for s in services if s["differences"]]
    missing = [s["component"] for s in services if not s["exists"]]
    return res(services=services, missing=missing, differing=differing, waiting=[])


class TestPublic(Base):
    DECLARED = [API, WEB_PUBLIC]

    def planned(self, deploy, components=None, answers=None, **over):
        a = answers or addressed()
        a["gcp_deploy-describe"] = deploy
        a.update(over)
        return self.plan(decl(components or self.DECLARED, environments=True), a)

    def copy_declares(self, components, folder=None, pull_request=None, state="differs",
                      environments=True):
        """A folder whose declaration is a change not merged: the repository's copy has
        `components`."""
        copy_of = {"json": True, "value": decl(components, environments=True)}
        a = addressed(**{"github_checkout-setup": res(
            state=state, data={"repositoryCopy": copy_of})})
        a["github_pull-request-open"] = pull_request or res(
            folder="ready", changed=[".aleogr/project.json"], openPullRequest=None)
        return self.plan(decl(folder or [API, WEB], environments=environments), a)

    def test_the_public_components_are_passed_to_the_read_of_the_services(self):
        p, c = self.planned(served(web=True))
        a = [x[1] for x in c.calls if x[0] == "gcp_deploy-describe"][0]
        self.assertEqual(a["public"], "web")
        p, c = self.planned(served(), [API, WEB])
        a = [x[1] for x in c.calls if x[0] == "gcp_deploy-describe"][0]
        self.assertNotIn("public", a)  # the call of before, for every other declaration
        for key in ("public", "opens", "closes", "repositoryPublic"):
            self.assertNotIn(key, p.outputs)
        self.assertEqual(skill.public_lines(p.reads), [])

    def test_open_as_declared_is_one_line_and_nothing_to_do(self):
        p, _c = self.planned(served(web=True))
        self.assertEqual(self.rows(p)["services"], ("as declared", "none"))
        line = skill.PUBLIC_LINE % ("web", skill.OWN_ADDRESS)
        self.assertEqual(line, "Public, as declared: web (Cloud Run's own address). "
                               "Nothing to do.")
        self.assertIn(line, skill.answer_lines(p))
        self.assertEqual(p.outputs["opens"], [])
        self.assertEqual(p.outputs["public"], [
            {"component": "web", "state": "open", "addresses": [skill.OWN_ADDRESS]}])
        self.assertEqual(p.outputs["repositoryPublic"], ["web"])
        self.assertEqual(p.status, "unchanged")

    def test_closed_the_plan_opens_it_only_under_its_confirmation(self):
        p, _c = self.planned(served(web=False))
        self.assertEqual(self.rows(p)["services"], ("differs: web", "update"))
        lines = skill.answer_lines(p)
        first = skill.OPENS_LINE % ("web", "web")
        self.assertEqual(first, "This plan opens web to the public: project-apply runs it "
                                "only with confirmPublic=web.")
        self.assertEqual(lines[lines.index(first) + 1],
                         skill.OPENS_AT_LINE % ("web", skill.OWN_ADDRESS))
        self.assertEqual(p.outputs["opens"], ["web"])
        self.assertEqual(p.outputs["public"][0]["state"], "closed")
        self.assertNotIn(skill.PUBLIC_LINE % ("web", skill.OWN_ADDRESS), lines)

    def test_a_service_that_does_not_exist_is_opened_by_the_plan_too(self):
        p, _c = self.planned(served(web=None))
        self.assertEqual(self.rows(p)["services"], ("missing: web", "create"))
        self.assertEqual(p.outputs["opens"], ["web"])
        self.assertEqual(p.outputs["public"][0]["state"], "missing")
        self.assertIn(skill.OPENS_LINE % ("web", "web"), skill.answer_lines(p))

    def test_two_components_are_named_together_each_with_its_addresses(self):
        p, _c = self.planned(served(api=False, web=False), [dict(API, public=True),
                                                            WEB_PUBLIC])
        lines = skill.answer_lines(p)
        self.assertIn(skill.OPENS_LINE % ("api, web", "api,web"), lines)
        self.assertIn(skill.OPENS_AT_LINE % ("api", skill.OWN_ADDRESS), lines)
        self.assertIn(skill.OPENS_AT_LINE % ("web", skill.OWN_ADDRESS), lines)
        self.assertEqual(p.outputs["opens"], ["api", "web"])

    def test_every_address_that_answers_with_no_login_is_named(self):
        d = copy.deepcopy(with_tenants("acme", "globex"))  # ADDRESSED is shared
        d["components"][1]["public"] = True
        self.write(d)
        a = four()
        a["gcp_deploy-describe"] = served(web=True)
        p, _c = self.plan(None, a)
        hosts = [WEB_HOST, ACME, GLOBEX, skill.OWN_ADDRESS]
        self.assertEqual(skill.public_addresses(p.reads, "web"), hosts)
        self.assertEqual(skill.public_addresses(p.reads, "api"), [API_HOST, skill.OWN_ADDRESS])
        self.assertIn(skill.PUBLIC_LINE % ("web", ", ".join(hosts)), skill.answer_lines(p))

    def test_services_that_were_not_read_say_nothing(self):
        # The login is not prepared: step 13 is not reached.
        p, _c = self.planned(served(web=True),
                             **{"gcp_login-describe": res(prepared=False, readable=True)})
        self.assertEqual(skill.public_states(p.reads), {})
        # The component is still listed with its addresses, which a proposal names.
        self.assertEqual((p.outputs["opens"], p.outputs["public"]), ([], [
            {"component": "web", "state": None, "addresses": [skill.OWN_ADDRESS]}]))
        self.assertEqual(skill.public_lines(p.reads), [])
        # A callee that does not say whether a service is open: it is not taken as open.
        p, _c = self.planned(addressed()["gcp_deploy-describe"])
        self.assertEqual(skill.public_states(p.reads), {"web": "closed"})

    def test_the_repository_copy_of_what_is_public(self):
        p, _c = self.copy_declares([API, WEB_PUBLIC], folder=[API, WEB_PUBLIC])
        self.assertEqual(p.outputs["repositoryPublic"], ["web"])
        p, _c = self.copy_declares([API, WEB], folder=[API, WEB_PUBLIC])
        self.assertEqual(p.outputs["repositoryPublic"], [])
        a = addressed(**{"github_checkout-setup": res(state="differs")})
        p, _c = self.plan(decl([API, WEB_PUBLIC], environments=True), a)
        self.assertIsNone(p.outputs["repositoryPublic"])

    def test_public_taken_away_and_not_merged_is_closed_before_anything_else(self):
        p, c = self.copy_declares([API, WEB_PUBLIC])
        self.assertEqual(self.rows(p)["declaration"], ("changed here", "propose"))
        self.assertEqual(p.outputs["closes"], ["web"])
        self.assertEqual(p.outputs["repositoryPublic"], ["web"])
        line = skill.CLOSES_LINE % ("web", "its service")
        self.assertEqual(line, "The declaration of this folder no longer declares web "
                               "public: project-apply confirm=yes closes its service before "
                               "anything else, without waiting for the merge.")
        self.assertEqual(skill.answer_lines(p).count(line), 1)
        self.assertNotIn("gcp_deploy-describe", c.skills())  # no read of the cloud
        # Already proposed, waiting for the merge: still said.
        p, _c = self.copy_declares([API, WEB_PUBLIC], state="needs-attention",
                                   pull_request=res(folder="ready", changed=[],
                                                    openPullRequest={"number": 4,
                                                                     "url": "u"}))
        self.assertEqual(self.rows(p)["declaration"][1], "merge it")
        self.assertEqual(p.outputs["closes"], ["web"])

    def test_two_taken_away_are_one_line(self):
        p, _c = self.copy_declares([dict(API, public=True), WEB_PUBLIC])
        self.assertEqual(p.outputs["closes"], ["api", "web"])
        self.assertIn(skill.CLOSES_LINE % ("api, web", "their services"),
                      skill.answer_lines(p))

    def test_what_is_not_a_change_of_this_folder_closes_nothing(self):
        # Still public here; a folder that is only behind.
        for folder, state in (([API, WEB_PUBLIC], "differs"), ([API, WEB], "behind")):
            pr = res(folder="other-branch" if state == "behind" else "ready",
                     changed=[], openPullRequest=None)
            p, _c = self.copy_declares([API, WEB_PUBLIC], folder=folder, state=state,
                                       pull_request=pr)
            self.assertNotIn("closes", p.outputs, (folder, state))
            self.assertEqual(skill.closes_lines(p.reads), [])
            self.assertNotIn("leftOpen", p.outputs)
        # Merged: both declare the same, nothing is closed by the plan's word.
        p, _c = self.planned(served(web=True))
        self.assertNotIn("closes", p.outputs)
        self.assertNotIn("leftOpen", p.outputs)

    def test_a_public_component_no_longer_in_the_folder_is_closed_at_once(self):
        # Stage 6.1b: removed (or renamed) in the folder, its service is closed at once
        # as one whose `public` was taken away: it joins `closes`, with its line, and
        # outputs.leftOpen is no more.
        p, c = self.copy_declares([API, WEB_PUBLIC], folder=[API])
        self.assertEqual(self.rows(p)["declaration"], ("changed here", "propose"))
        self.assertEqual(p.outputs["closes"], ["web"])
        self.assertNotIn("leftOpen", p.outputs)
        lines = skill.answer_lines(p)
        self.assertEqual(lines.count(skill.CLOSES_LINE % ("web", "its service")), 1)
        self.assertFalse(any(l.startswith("The repository declares") for l in lines))
        self.assertNotIn("gcp_deploy-describe", c.skills())  # no read of the cloud
        # One taken away and one removed: one line.
        p, _c = self.copy_declares([dict(API, public=True), WEB_PUBLIC], folder=[API])
        self.assertEqual(p.outputs["closes"], ["api", "web"])
        other = dict(API, name="other", path="other")
        p, _c = self.copy_declares([other, dict(API, public=True), WEB_PUBLIC],
                                   folder=[other])
        self.assertEqual(p.outputs["closes"], ["api", "web"])
        self.assertIn(skill.CLOSES_LINE % ("api, web", "their services"),
                      skill.answer_lines(p))

    def test_environments_removed_leave_every_public_component_open(self):
        # A declaration with no environment names no GCP project to close in: today's
        # sentence stays, and nothing is in `closes`.
        plain = [{"name": "api", "stack": "go", "path": "api", "version": "1.27"}, WEB]
        p, _c = self.copy_declares([plain[0], dict(WEB, public=True)], folder=plain,
                                   environments=False)
        self.assertIsNone(p.failure)
        self.assertEqual(self.rows(p)["declaration"], ("changed here", "propose"))
        self.assertNotIn("closes", p.outputs)
        self.assertNotIn("leftOpen", p.outputs)
        self.assertEqual(skill.left_open_lines(p.reads), [
            skill.LEFT_OPEN_LINE % ("web", "it", "its service") + " " + skill.OWNER_ONLY])
        self.assertIn(skill.left_open_lines(p.reads)[0], skill.answer_lines(p))

    def test_the_line_of_what_is_no_longer_declared_ends_for_the_owner(self):
        self.assertEqual(skill.OWNER_ONLY, OWNER_ONLY.strip())
        self.assertEqual(skill.OWNER_ONLY, "For the owner, in a terminal: nothing here is "
                                           "run or offered by Claude Code.")


def removing(entries=None, status=None):
    """gcp_deploy-remove's answer in mode=plan: {component: (service, account)} or
    {component: an entry}; a component not named is removable, service and account."""
    entries = entries or {}

    def answer(args):
        assert args["mode"] == "plan", args
        out = []
        for n in args["components"].split(","):
            x = entries.get(n, ("removable", "removable"))
            if isinstance(x, tuple):
                service, account = x
                state = "removable" if "removable" in (service, account) else "unchanged"
                x = {"component": n, "service": service, "account": account,
                     "state": state}
                if account == "kept-database":
                    x["note"] = "The account of %s stays until its database user is removed." % n
                elif account == "kept":
                    x["note"] = skill.KEPT_LINE % n
            out.append(dict(x, component=n))
        words = [x["state"] for x in out]
        st = status or ("failed" if "failed" in words else "blocked" if "blocked" in words
                        else "would-remove" if "removable" in words else "unchanged")
        return res(st, components=out,
                   **dict((w, [x["component"] for x in out if x["state"] == w])
                          for w in ("removable", "removed", "blocked", "failed")))
    return answer


def undeclared_described(**differences):
    """gcp_deploy-describe of the undeclared components: {component: its differences}
    (None: the service does not exist)."""
    def answer(args):
        services = []
        for n in args["components"].split(","):
            words = differences.get(n, [])
            services.append({"component": n, "exists": words is not None,
                             "differences": words or [], "placeholder": False,
                             "url": None})
        return res(services=services, missing=[], differing=[], waiting=[])
    return answer


class TestUndeclaredServices(Base):
    """Stage 6.1b, step 13e: every service of the GCP project of dev, declared or not.
    The tooling's that are no longer declared are closed at once when open, and removed
    under confirmRemove when gcp_deploy-remove calls them removable and every address
    pointing at them is removed too; a service that is not the tooling's is told."""

    def answers(self, services=(), described=None, removed=None, mappings=(),
                database=False, **over):
        a = everything(database=database)
        a["gcp_deploy-list"] = res(services=[run_service("web")] + list(services),
                                   policyUnread=[])
        real = a["gcp_deploy-describe"]
        undeclared = described or undeclared_described()
        a["gcp_deploy-describe"] = (
            lambda args: copy.deepcopy(real) if args["components"] == "web"
            else undeclared(args))
        a["gcp_deploy-remove"] = removed or removing()
        a["gcp_address-list"] = res(mappings=[{"host": h, "service": s}
                                              for h, s in mappings])
        a.update(over)
        return a

    def planned(self, answers, components=None, database=False):
        self.write("# aleogr-ci 2 web:web:go:1.27 deploy=dev:web\n",
                   ".github/workflows/ci.yml")
        return self.plan(decl(components or ([WEB_DB] if database else [WEB]),
                              environments=True), answers)

    def under(self, p):
        lines = skill.answer_lines(p)
        return lines[lines.index("") + 1:-2] if "" in lines[:-2] else []

    def calls(self, c, name):
        return [a for n, a in c.calls if n == name]

    def test_nothing_undeclared_is_one_read_and_no_line(self):
        a = self.answers()
        del a["gcp_deploy-remove"]  # a call would raise
        p, c = self.planned(a)
        self.assertEqual(self.calls(c, "gcp_deploy-list"), [
            {"projectId": PID, "project": "demo", "region": "us-central1",
             "accounts": "yes"}])  # stage 6.1c-1: the accounts left with no service
        self.assertEqual(len(self.calls(c, "gcp_deploy-describe")), 1)
        names = c.skills()
        self.assertEqual(names[names.index("gcp_address-list") + 1], "gcp_deploy-list")
        for key in ("closesUndeclared", "removes", "notTooling", "componentsRemoved",
                    "leftOpen"):
            self.assertNotIn(key, p.outputs)
        self.assertEqual(self.under(p), [])
        self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                         ("unchanged", skill.NOTHING_TO_DO))

    def test_a_failed_list_ends_the_plan_as_a_failed_read_of_the_services(self):
        for answer in (res("failed", answer=["The Cloud Run services could not be read."],
                           services=None, policyUnread=[]),
                       res(services=None, policyUnread=[]),
                       res(services=[{"name": "demo-old", "component": "other",
                                      "tooling": True}]),
                       res(services=[run_service("old"), run_service("old")])):
            with self.subTest(answer=answer):
                p, c = self.planned(self.answers(**{"gcp_deploy-list": answer}))
                self.assertEqual(p.status, "failed")
                self.assertEqual(p.pending[0]["item"], "services")
                self.assertNotIn("gcp_deploy-remove", c.skills())

    def test_a_closed_undeclared_service_is_removed_under_its_confirmation(self):
        p, c = self.planned(self.answers([run_service("old")]))
        self.assertEqual(self.calls(c, "gcp_deploy-describe")[1], {
            "projectId": PID, "project": "demo", "region": "us-central1",
            "components": "old", "maxInstances": "2", "cpu": "1", "memory": "512Mi",
            "ciAccount": "demo-ci@%s.iam.gserviceaccount.com" % PID,
            "environment": "dev"})
        # Stage 6.1c-1: step 12a reads the shared project for every declaration with a
        # component, so its id is passed (it is the GCP project's id in these answers).
        self.assertEqual(self.calls(c, "gcp_deploy-remove"), [
            {"projectId": PID, "project": "demo", "region": "us-central1",
             "components": "old", "ciAccount": "demo-ci@%s.iam.gserviceaccount.com" % PID,
             "sharedProjectId": PID, "mode": "plan"}])
        self.assertEqual(p.outputs["removes"], ["old"])
        self.assertNotIn("closesUndeclared", p.outputs)
        self.assertEqual(p.items[-1], ("removals", "1 component no longer declared",
                                       "remove"))
        line = ("This plan removes the component old (its service, its account): "
                "project-apply runs it only with confirmRemove=old.")
        self.assertEqual(self.under(p), [line])
        self.assertEqual(p.status, "would-update")
        self.assertNotIn("demo-old@", json.dumps(p.outputs))

    def test_the_shared_project_is_always_passed_when_step_12a_found_it(self):
        a = self.answers([run_service("old", database=True)], database=True,
                         removed=removing({"old": ("removable", "kept-database")}))
        p, c = self.planned(a, database=True)
        self.assertTrue(p.reads.shared_project_id)
        self.assertEqual(self.calls(c, "gcp_deploy-remove")[0]["sharedProjectId"],
                         p.reads.shared_project_id)
        self.assertEqual(p.outputs["removes"], ["old"])
        self.assertEqual(self.under(p)[-2:], [
            "This plan removes the component old (its service): project-apply runs it only "
            "with confirmRemove=old.",
            # Stage 6.1c-1: its user was not read (the instance is stopped) and no role
            # of it is left: its account waits for its user.
            "The account of old stays until its database user is removed."])
        # Kept for any other reason: its own sentence.
        a = self.answers([run_service("old")], removed=removing({"old": ("removable",
                                                                         "kept")}))
        p, c = self.planned(a)
        self.assertEqual(self.calls(c, "gcp_deploy-remove")[0]["sharedProjectId"], PID)
        self.assertEqual(self.under(p)[-1], "The account of old holds more than the "
                                            "tooling gave it, and stays: it needs attention.")

    def test_an_account_left_alone_is_removed_alone(self):
        a = self.answers([run_service("old")], removed=removing({"old": ("absent",
                                                                         "removable")}))
        p, _c = self.planned(a)
        self.assertEqual(self.under(p), [
            "This plan removes the component old (its account): project-apply runs it "
            "only with confirmRemove=old."])

    def test_an_open_undeclared_service_is_closed_at_once(self):
        for words in (["public", "login", "agent"], ["open"], ["login"], ["public"]):
            with self.subTest(words=words):
                a = self.answers([run_service("old")],
                                 described=undeclared_described(old=words),
                                 removed=removing({"old": {
                                     "service": "blocked", "account": None,
                                     "state": "blocked", "reason": "not-closed"}}))
                p, _c = self.planned(a)
                self.assertEqual(p.outputs["closesUndeclared"], ["old"])
                self.assertNotIn("removes", p.outputs)
                self.assertEqual(self.rows(p)[skill.UNDECLARED_ITEM],
                                 ("open: demo-old", "close"))
                items = [i for i, _s, _a in p.items]
                self.assertEqual(items.index(skill.UNDECLARED_ITEM),
                                 items.index("services") + 1)
                self.assertEqual(self.under(p), [
                    "The service demo-old is no longer declared and is open: project-apply "
                    "closes it at once."])
                self.assertEqual((p.status, skill.answer_lines(p)[-1]), (
                    "would-update",
                    "1 item has an action other than none: project-apply makes it."))
        # Closed (the login's agent alone is not an opening), or gone: nothing to close.
        for words in (["agent"], ["labels", "ci"], None):
            a = self.answers([run_service("old")], described=undeclared_described(old=words))
            p, _c = self.planned(a)
            self.assertNotIn("closesUndeclared", p.outputs, words)

    def addressed_answers(self, old_host):
        a = addressed()
        a["gcp_deploy-list"] = res(services=[run_service("api"), run_service("web"),
                                             run_service("old")], policyUnread=[])
        real = a["gcp_deploy-describe"]
        a["gcp_deploy-describe"] = (
            lambda args: copy.deepcopy(real) if args["components"] == "api,web"
            else undeclared_described()(args))
        a["gcp_deploy-remove"] = removing()
        a["gcp_address-list"] = res(mappings=[
            {"host": API_HOST, "service": "demo-api"}, {"host": WEB_HOST, "service": "demo-web"},
            {"host": old_host, "service": "demo-old"}])
        a["cloudflare_record-list"] = marked((API_HOST, "CNAME"), (WEB_HOST, "CNAME"),
                                             (old_host, "CNAME"))
        return a

    def test_its_addresses_go_with_it_in_one_confirmation(self):
        old_host = "demo-old-dev.aleogr.dev"
        a = self.addressed_answers(old_host)
        judged(a, "removable", "removable")
        p, _c = self.plan(decl(ADDRESSED, environments=True), a)
        self.assertEqual(p.outputs["removes"], ["old", old_host])
        self.assertEqual(p.items[-1], ("removals", "1 component and 1 address no longer "
                                                  "declared", "remove"))
        self.assertIn(
            "This plan removes the component old (its service, its account) and the "
            "address %s: project-apply runs it only with confirmRemove=old,%s."
            % (old_host, old_host), self.under(p))
        # An address of it that is not the tooling's holds the whole component.
        a = judged(self.addressed_answers(old_host), "blocked", "removable")
        p, _c = self.plan(decl(ADDRESSED, environments=True), a)
        self.assertNotIn("removes", p.outputs)
        self.assertIn("The component old is no longer declared, and nothing of it is "
                      "removed while the address %s is not removable." % old_host,
                      self.under(p))

    def test_its_addresses_not_read_hold_it(self):
        # The row services has an action: the mappings are not read (step 13c), so the
        # addresses of the component are not known.
        a = self.answers([run_service("old")])
        a["gcp_deploy-describe"] = (
            lambda args: res(services=[{"component": n, "exists": True,
                                        "differences": ["size"], "placeholder": False,
                                        "url": None}
                                       for n in args["components"].split(",")],
                             missing=[], differing=args["components"].split(","),
                             waiting=[]))
        p, c = self.planned(a)
        self.assertNotIn("gcp_address-list", c.skills())
        self.assertNotIn("removes", p.outputs)
        self.assertIn("The component old is no longer declared, and its addresses were "
                      "not read: nothing of it is removed.", self.under(p))

    def test_a_component_not_read_whole_is_told(self):
        for removed in (removing({"old": {"service": None, "account": None,
                                          "state": "failed"}}),
                        (lambda args: res("failed", components=[]))):
            p, _c = self.planned(self.answers([run_service("old")], removed=removed))
            self.assertNotIn("removes", p.outputs)
            self.assertEqual(self.under(p), [
                "The service demo-old is no longer declared and was not read whole: "
                "nothing of it is removed."])
            self.assertEqual(p.status, "unchanged")

    def test_five_a_call_sorted(self):
        names = ["c%d" % i for i in range(7)]
        p, c = self.planned(self.answers([run_service(n) for n in reversed(names)]))
        self.assertEqual([x["components"] for x in self.calls(c, "gcp_deploy-remove")],
                         ["c0,c1,c2,c3,c4", "c5,c6"])
        self.assertEqual(p.outputs["removes"], names)
        self.assertEqual(self.rows(p)["removals"][0], "7 components no longer declared")

    def test_a_service_that_is_not_the_tooling_s_is_told_and_nothing_else(self):
        other = [run_service(None, tooling=False, name="handmade", public=True),
                 run_service(None, tooling=False, name="demo-labels", public=False),
                 run_service(None, tooling=False, name="unread", public=None)]
        a = self.answers(other)
        del a["gcp_deploy-remove"]
        p, c = self.planned(a)
        self.assertEqual(len(self.calls(c, "gcp_deploy-describe")), 1)
        self.assertEqual(p.outputs["notTooling"], ["demo-labels", "handmade", "unread"])
        tail = "is not this tooling's: it is never closed or removed by it, and needs attention."
        self.assertEqual(self.under(p), [
            "The service demo-labels " + tail,
            "The service handmade " + tail,
            "It lets in everyone (allUsers or allAuthenticatedUsers).",
            "The service unread " + tail,
            "Its access policy could not be read."])
        self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                         ("unchanged", skill.NOTHING_TO_DO))
        for key in ("closesUndeclared", "removes"):
            self.assertNotIn(key, p.outputs)
        # Read again as not the tooling's by the removing skill: told the same way.
        a = self.answers([run_service("old")], removed=removing({"old": {
            "service": "blocked", "account": None, "state": "blocked",
            "reason": "not-tooling"}}))
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["notTooling"], ["demo-old"])
        self.assertEqual(self.under(p), ["The service demo-old " + tail])

    def test_a_declared_service_is_never_undeclared(self):
        # Listed with broken rules, a declared component's service is the services'
        # row's (gcp_deploy-describe), never a service no longer declared.
        a = self.answers()
        a["gcp_deploy-list"] = res(services=[run_service(None, tooling=False,
                                                         name="demo-web")])
        del a["gcp_deploy-remove"]
        p, _c = self.planned(a)
        self.assertNotIn("notTooling", p.outputs)
        self.assertEqual(self.under(p), [])

    def test_only_what_neither_declaration_has_is_removed(self):
        p, _c = self.planned(self.answers([run_service("old")]))
        r = p.reads
        self.assertEqual(skill.removal_candidates(r), ["old"])
        # The repository's copy still declares it: removed after the merge, never before.
        r.repository_components = [{"name": "old"}]
        self.assertEqual(skill.removal_candidates(r), [])
        # The copy could not be read: none.
        r.repository_components = None
        self.assertEqual(skill.removal_candidates(r), [])
        self.assertEqual(skill.removed_components(r), [])


class TestComponentsRemoved(Base):
    """Stage 6.1b: the proposal of a change that takes a component out of the
    declaration says what applying it after the merge removes, and gives project-apply
    the component's paths."""

    def copy_declares(self, components, folder):
        copy_of = {"json": True, "value": decl(components, environments=True)}
        a = addressed(**{"github_checkout-setup": res(
            state="differs", data={"repositoryCopy": copy_of})})
        a["github_pull-request-open"] = res(folder="ready",
                                            changed=[".aleogr/project.json"],
                                            openPullRequest=None)
        return self.plan(decl(folder, environments=True), a)

    def test_the_sentence_and_the_paths(self):
        old = {"name": "old", "stack": "go", "path": "services/old", "version": "1.26"}
        p, c = self.copy_declares([API, WEB, old], [API, WEB])
        self.assertEqual(p.outputs["componentsRemoved"], [
            {"name": "old", "path": "services/old", "version": "1.26", "database": False,
             "files": True}])
        lines = skill.answer_lines(p)
        self.assertIn("Applying this after the merge removes the component old: its service "
                      "and its account, under confirmRemove.", lines)
        self.assertNotIn("gcp_deploy-list", c.skills())  # no read of the cloud
        self.assertNotIn("removes", p.outputs)

    def test_a_database_component_public_with_an_address(self):
        old = {"name": "old", "stack": "go", "path": "old", "version": "1.27",
               "database": True, "public": True, "address": "component"}
        p, _c = self.copy_declares([dict(API, address="component"), WEB, old],
                                   [dict(API, address="component"), WEB])
        lines = skill.answer_lines(p)
        # Stage 6.1c-1: its roles, its database user and its account go too, and the
        # database, which no component uses any more.
        i = lines.index("Applying this after the merge removes the component old: its "
                        "service, its roles, its database user, its account and its "
                        "address demo-old-dev.aleogr.dev, under confirmRemove.")
        self.assertEqual(lines[i + 1:i + 2], ["Its service is closed at once by this run."])
        self.assertIn("Applying this after the merge removes the database demo_dev, after "
                      "a copy kept 30 days, under confirmRemove.", lines)
        self.assertNotIn("Its account, its database user and its roles stay for part 6.1c.",
                         lines)
        self.assertEqual(p.outputs["closes"], ["old"])
        self.assertEqual(p.outputs["componentsRemoved"][0]["database"], True)
        # Its host is said with it, not again; folderRemoves still has it.
        self.assertFalse(any(l.startswith("Applying this after the merge removes the "
                                          "address") for l in lines))
        self.assertEqual(p.outputs["folderRemoves"], ["demo-old-dev.aleogr.dev"])

    def test_a_component_renamed_in_place_keeps_its_files(self):
        # old at the path of a component the folder still declares (renamed in place),
        # inside it, or holding it: removed from the cloud, never its files.
        for path in (API["path"], API["path"] + "/old"):
            old = {"name": "old", "stack": "go", "path": path, "version": "1.27"}
            p, _c = self.copy_declares([API, WEB, old], [API, WEB])
            self.assertEqual(p.outputs["componentsRemoved"][0]["files"], False, path)
            self.assertIn("Applying this after the merge removes the component old: its "
                          "service and its account, under confirmRemove.",
                          skill.answer_lines(p))
        new = dict(API, path="svc/api")
        old = {"name": "old", "stack": "go", "path": "svc", "version": "1.27"}
        p, _c = self.copy_declares([new, WEB, old], [new, WEB])
        self.assertEqual(p.outputs["componentsRemoved"][0]["files"], False)
        # A path that only begins with the same letters is another folder.
        old = {"name": "old", "stack": "go", "path": API["path"] + "x", "version": "1.27"}
        p, _c = self.copy_declares([API, WEB, old], [API, WEB])
        self.assertEqual(p.outputs["componentsRemoved"][0]["files"], True)

    def test_nothing_without_a_change_that_takes_a_component_out(self):
        p, _c = self.copy_declares([API, WEB], [API, WEB])
        self.assertNotIn("componentsRemoved", p.outputs)
        # A component the copy has with a path outside the rules is never named.
        bad = {"name": "old", "stack": "go", "path": "../old", "version": "1.27"}
        p, _c = self.copy_declares([API, WEB, bad], [API, WEB])
        self.assertNotIn("componentsRemoved", p.outputs)


class TestLeftovers(Base):
    """Stage 6.1c-1, step 13f: what a component that used the database leaves (its two
    roles on the shared project, its database user, its account), its images, and the
    database no longer used. The plan only reads and says; it proposes a start of the
    stopped instance only on evidence readable while it is stopped."""

    answers = TestUndeclaredServices.answers
    under = TestUndeclaredServices.under
    calls = TestUndeclaredServices.calls

    def planned(self, answers, components=None):
        self.write("# aleogr-ci 2 web:web:go:1.27 deploy=dev:web\n",
                   ".github/workflows/ci.yml")
        return self.plan(decl(components or [WEB], environments=True), answers)

    def leftover(self, roles=None, users=None, state="stopped", database=None, **over):
        """A declaration of web (no database) whose access is read as `roles` and
        `users`, the database read as `database` (database_removing's arguments)."""
        a = self.answers(**over)
        a["gcp-cloud-sql_access-remove"] = access_removing(roles, users, state)
        a["gcp-cloud-sql_database-remove"] = database_removing(**(database or {}))
        return a

    # A deploy never takes a setting off (--update-env-vars; the CI changes the image only).
    KEEPS = "Its service keeps its database settings."
    WEB_OFF = ("This plan removes the database access of web (its roles, its database "
               "user%s): project-apply runs it only with confirmRemove=web.")

    def test_every_component_uses_the_database_one_read_and_no_line(self):
        # pilot as it is today: every component declares the database. Step 13f reads
        # the images of the repository, and nothing else; no line, no key.
        a = self.answers(database=True)
        del a["gcp-cloud-sql_access-remove"], a["gcp-cloud-sql_database-remove"]
        p, c = self.planned(a, [WEB_DB])
        self.assertEqual(self.calls(c, "gcp-artifact-registry_images-remove"), [
            {"projectId": PID, "project": "demo", "region": "us-central1",
             "declared": "web", "list": "yes"}])
        self.assertEqual(self.under(p), [])
        for key in ("removes", "removal"):
            self.assertNotIn(key, p.outputs)
        self.assertEqual(p.status, "unchanged")

    def test_no_database_and_nothing_left_reads_and_says_nothing(self):
        # A declaration that never had a database: the roles are read (none held), the
        # instance is read stopped, and with no evidence nothing more is read.
        p, c = self.planned(self.leftover())
        base = {"sharedProjectId": PID, "instance": "aleogr-shared", "project": "demo",
                "projectId": PID, "environment": "dev", "components": "web",
                "mode": "plan"}
        self.assertEqual(self.calls(c, "gcp-cloud-sql_access-remove"), [
            dict(base, part="roles"), dict(base, part="users")])
        self.assertNotIn("gcp-cloud-sql_database-remove", c.skills())
        self.assertEqual(self.under(p), [])
        self.assertNotIn("removes", p.outputs)
        self.assertEqual((p.status, skill.answer_lines(p)[-1]),
                         ("unchanged", skill.NOTHING_TO_DO))
        # Running: the users and the database are read, evidence or not; none is there.
        p, c = self.planned(self.leftover(state="running"))
        self.assertEqual(self.calls(c, "gcp-cloud-sql_database-remove"), [
            {"sharedProjectId": PID, "instance": "aleogr-shared", "project": "demo",
             "environment": "dev", "mode": "plan"}])
        self.assertEqual(self.under(p), [])
        self.assertNotIn("removes", p.outputs)

    def test_the_database_taken_off_the_last_component_stopped(self):
        # web no longer declares the database, here and in the repository; its account
        # still holds the two roles: evidence, so the stopped instance is to be started.
        p, c = self.planned(self.leftover(roles={"web": "removable"},
                                          database={"state": "not-read",
                                                    "instance": "stopped"}))
        self.assertEqual(len(self.calls(c, "gcp-cloud-sql_database-remove")), 1)
        self.assertEqual(p.items[-1], ("removals", "the database access of web, the "
                                       "database demo_dev", "remove"))
        self.assertEqual(self.under(p), [
            # Each line names the whole confirmation: project-apply accepts no part of it.
            (self.WEB_OFF % " if it exists").replace("=web.", "=web,demo_dev."),
            self.KEEPS,
            "This plan removes the database demo_dev if it exists, after a copy kept 30 "
            "days: project-apply runs it only with confirmRemove=web,demo_dev.",
            skill.START_LINE])
        self.assertEqual(p.outputs["removes"], ["web", "demo_dev"])
        self.assertEqual(p.outputs["removal"], {"pieces": {"web": ["roles", "user"]},
                                                "database": "demo_dev", "start": True})
        self.assertEqual(p.status, "would-update")
        self.assertNotIn(PID + "-aleogr-copies", json.dumps(p.outputs))

    def test_the_database_taken_off_the_last_component_running(self):
        p, _c = self.planned(self.leftover(roles={"web": "removable"},
                                           users={"web": "removable"}, state="running",
                                           database={"state": "removable"}))
        self.assertEqual(self.under(p), [
            (self.WEB_OFF % "").replace("=web.", "=web,demo_dev."),
            self.KEEPS,
            "This plan removes the database demo_dev, after a copy kept 30 days: "
            "project-apply runs it only with confirmRemove=web,demo_dev."])
        self.assertEqual(p.outputs["removal"], {"pieces": {"web": ["roles", "user"]},
                                                "database": "demo_dev", "start": False})
        # Running and nothing of web left: only the database, found by its read.
        p, _c = self.planned(self.leftover(state="running",
                                           database={"state": "removable"}))
        self.assertEqual(p.outputs["removes"], ["demo_dev"])
        self.assertEqual(p.items[-1], ("removals", "the database demo_dev", "remove"))

    def test_one_of_two_loses_the_database_and_the_database_stays(self):
        a = self.leftover(roles={"web": "removable"}, users={"web": "removable"},
                          state="running")
        del a["gcp-cloud-sql_database-remove"]  # a call would raise
        p, c = self.planned(a, [dict(API, database=True), WEB])
        self.assertEqual([x["components"] for x in self.calls(
            c, "gcp-cloud-sql_access-remove")], ["web", "web"])
        self.assertEqual(p.outputs["removes"], ["web"])
        self.assertIn(self.WEB_OFF % "", self.under(p))
        under = self.under(p)
        self.assertEqual(under[under.index(self.WEB_OFF % "") + 1], self.KEEPS)
        # A declared database component's access is never read for a removal.
        self.assertFalse(any("api" in x["components"].split(",") for x in self.calls(
            c, "gcp-cloud-sql_access-remove")))

    def test_the_repository_copy_still_declares_it_nothing_before_the_merge(self):
        a = self.leftover(roles={"web": "removable"}, users={"web": "removable"},
                          state="running")
        a["github_checkout-setup"] = res(state="differs", data={"repositoryCopy": {
            "json": True, "value": decl([WEB_DB], environments=True)}})
        p, c = self.planned(a)
        self.assertNotIn("gcp-cloud-sql_access-remove", c.skills())
        self.assertNotIn("removes", p.outputs)

    def test_an_undeclared_database_component_whole(self):
        a = self.leftover(roles={"old": "removable"}, users={"old": "removable"},
                          state="running",
                          services=[run_service("old", database=True)],
                          removed=removing({"old": ("removable", "kept-database")}))
        a["gcp-artifact-registry_images-remove"] = images_removing(["web", "old"])
        p, c = self.planned(a, [WEB_DB])
        self.assertEqual(self.under(p), [
            "This plan removes the component old (its service, its roles, its database "
            "user, its account, its images): project-apply runs it only with "
            "confirmRemove=old."])
        self.assertEqual(p.outputs["removal"]["pieces"], {
            "old": ["service", "roles", "user", "account", "images"]})
        self.assertEqual(self.calls(c, "gcp-artifact-registry_images-remove")[1], {
            "projectId": PID, "project": "demo", "region": "us-central1",
            "declared": "web", "components": "old", "mode": "plan"})
        # The database stays: web uses it.
        self.assertNotIn("gcp-cloud-sql_database-remove", c.skills())

    def test_an_account_left_is_evidence_and_waits_for_its_user(self):
        accounts = [{"name": "demo-old", "component": "old"}]
        a = self.leftover(database={"state": "not-read", "instance": "stopped"})
        a["gcp_deploy-list"] = res(services=[run_service("web")], policyUnread=[],
                                   accounts=accounts)
        a["gcp_deploy-remove"] = removing({"old": ("absent", "removable")})
        p, c = self.planned(a)
        self.assertEqual(self.calls(c, "gcp_deploy-remove"), [
            {"projectId": PID, "project": "demo", "region": "us-central1",
             "components": "old", "ciAccount": "demo-ci@%s.iam.gserviceaccount.com" % PID,
             "sharedProjectId": PID, "usersGone": "old", "mode": "plan"}])
        self.assertEqual(p.outputs["removal"], {
            "pieces": {"old": ["user", "account"]}, "database": "demo_dev", "start": True})
        self.assertEqual(p.outputs["removes"], ["old", "demo_dev"])
        self.assertEqual(self.under(p)[0], (
            "This plan removes the component old (its database user if it exists, its "
            "account): project-apply runs it only with confirmRemove=old,demo_dev."))
        self.assertIn(skill.START_LINE, self.under(p))
        # Holding more than the tooling gave it: no evidence, its own sentence, no start.
        a["gcp_deploy-remove"] = removing({"old": ("absent", "kept")})
        p, c = self.planned(a)
        self.assertNotIn("gcp-cloud-sql_database-remove", c.skills())
        self.assertNotIn("removes", p.outputs)
        self.assertEqual(self.under(p), [skill.KEPT_LINE % "old"])

    def test_a_role_under_a_condition_is_no_evidence(self):
        # Stopped, web's account holds a role the tooling does not recognise (needs
        # attention, never removed): no evidence, so no database user, no database and
        # no start are proposed on it.
        a = self.leftover(roles={"web": "needs attention"},
                          database={"state": "not-read", "instance": "stopped"})
        del a["gcp-cloud-sql_database-remove"]  # a call would raise
        p, _c = self.planned(a)
        self.assertNotIn(skill.START_LINE, self.under(p))
        self.assertNotIn("removes", p.outputs)
        self.assertFalse((p.outputs.get("removal") or {}).get("start"))

    def test_no_evidence_while_stopped_starts_nothing(self):
        # An undeclared service with no role and no database setting: 6.1b's removal, and
        # no start (its user, if any, is found once the instance runs).
        a = self.leftover(services=[run_service("old")], database={"state": "not-read"})
        del a["gcp-cloud-sql_database-remove"]  # a call would raise
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removal"], {
            "pieces": {"old": ["service", "account"]}, "database": None, "start": False})
        self.assertNotIn(skill.START_LINE, self.under(p))

    def test_what_is_not_the_toolings_is_said_and_never_removed(self):
        a = self.leftover(roles={"web": "needs attention"},
                          users={"web": "needs attention"}, state="running",
                          database={"state": "removable", "copies": "needs attention"})
        a["gcp-artifact-registry_images-remove"] = images_removing(["web"],
                                                                   others=["web%2Fx"])
        p, _c = self.planned(a)
        self.assertNotIn("removes", p.outputs)
        self.assertEqual(self.under(p), [
            skill.ROLES_CONDITION_LINE % "web", skill.USER_OTHER_TYPE_LINE % "web",
            skill.COPIES_NOT_READY_LINE,
            "The image web%2Fx is in the repository demo; its name is not a component's, "
            "so it is never removed by this tooling."])

    def test_an_image_alone_and_one_the_copy_declares(self):
        a = self.leftover()
        a["gcp-artifact-registry_images-remove"] = images_removing(["web", "old"])
        p, c = self.planned(a)
        listed, planned = self.calls(c, "gcp-artifact-registry_images-remove")
        self.assertEqual(listed["declared"], "web")
        self.assertEqual(planned["components"], "old")
        self.assertEqual(p.outputs["removes"], ["old"])
        self.assertEqual(p.outputs["removal"]["pieces"], {"old": ["images"]})
        self.assertEqual(p.items[-1], ("removals", "1 component no longer declared",
                                       "remove"))
        self.assertEqual(self.under(p), [
            "This plan removes the component old (its images): project-apply runs it "
            "only with confirmRemove=old."])
        # The repository's copy still declares it: never before the merge; the copy not
        # read: none.
        r = p.reads
        r.repository_components = [{"name": "old"}]
        self.assertEqual(skill.image_candidates(r), [])
        r.repository_components = None
        self.assertEqual(skill.image_candidates(r), [])

    def test_reads_that_fail_are_said_and_remove_nothing(self):
        a = self.leftover()
        a["gcp-cloud-sql_access-remove"] = res("failed", answer=["It failed."],
                                               components=[])
        a["gcp-artifact-registry_images-remove"] = res("failed", answer=["It failed."])
        p, _c = self.planned(a)
        self.assertIsNone(p.failure)
        self.assertEqual(self.under(p), [
            "The database access of web was not read: nothing of it is removed.",
            "The images of the repository demo were not read: none is removed."])
        self.assertNotIn("removes", p.outputs)

    def test_evidence_and_the_instance_starting_is_said(self):
        p, c = self.planned(self.leftover(roles={"web": "removable"}, state="starting"))
        self.assertNotIn("gcp-cloud-sql_database-remove", c.skills())
        self.assertEqual(p.outputs["removal"], {"pieces": {"web": ["roles"]},
                                                "database": None, "start": False})
        self.assertIn("The database users were not read: the shared instance is "
                      "starting.", self.under(p))

    def test_the_shared_project_unreadable(self):
        dev = everything()["gcp_environment-describe"]
        failing = (lambda args: copy.deepcopy(
            res("failed", answer=["It failed for %s." % SHARED])
            if args.get("platform") == "shared" else dev))
        # Only declared components to look at: nothing of them is read, no failure.
        a = self.leftover()
        a["gcp_environment-describe"] = failing
        p, c = self.planned(a)
        self.assertIsNone(p.failure)
        self.assertNotIn("gcp-cloud-sql_access-remove", c.skills())
        # A component no longer declared: the plan ends, with today's sentence.
        a = self.leftover(services=[run_service("old")])
        a["gcp_environment-describe"] = failing
        p, c = self.planned(a)
        self.assertEqual((p.status, p.pending[0]["item"]), ("failed", "removals"))
        self.assertEqual(skill.answer_lines(p), [skill.SHARED_UNREADABLE])

    def test_five_a_call(self):
        names = ["a%d" % i for i in range(6)]
        comps = [dict(WEB, name=n, path=n) for n in names]
        a = self.leftover(**{"gcp_deploy-list": res(services=[], policyUnread=[],
                                                    accounts=[])})
        p, c = self.planned(a, comps)
        self.assertEqual([x["components"] for x in self.calls(
            c, "gcp-cloud-sql_access-remove") if x["part"] == "roles"],
            ["a0,a1,a2,a3,a4", "a5"])

    def test_not_read_while_the_services_have_an_action(self):
        a = self.leftover(roles={"web": "removable"})
        a["gcp_deploy-describe"] = res(services=[], missing=["web"], differing=[],
                                       waiting=[])
        p, c = self.planned(a)
        for name in ("gcp-cloud-sql_access-remove", "gcp-artifact-registry_images-remove"):
            self.assertNotIn(name, c.skills())
        self.assertNotIn("removes", p.outputs)

    def test_the_proposal_that_takes_the_database_off(self):
        a = addressed(**{"github_checkout-setup": res(
            state="differs", data={"repositoryCopy": {"json": True, "value": decl(
                [API, WEB_DB], environments=True)}})})
        a["github_pull-request-open"] = res(folder="ready",
                                            changed=[".aleogr/project.json"],
                                            openPullRequest=None)
        p, _c = self.plan(decl([API, WEB], environments=True), a)
        lines = skill.answer_lines(p)
        self.assertIn("Applying this after the merge removes the database access of web "
                      "(its roles, its database user), under confirmRemove.", lines)
        self.assertIn("Applying this after the merge removes the database demo_dev, after "
                      "a copy kept 30 days, under confirmRemove.", lines)
        # Another component still uses it: the database stays.
        p, _c = self.plan(decl([dict(API, database=True), WEB], environments=True), a)
        lines = skill.answer_lines(p)
        self.assertFalse(any("removes the database demo_dev" in l for l in lines))


class TestStatusAndLastLine(unittest.TestCase):
    def plan(self, items):
        r = reads()
        p = skill.Plan(r, items, skill.status(r, items), {}, [], [])
        return p.status, skill._last_line(p)

    def test_status(self):
        base = [("repository", "exists", "none"), ("settings", "as declared", "none")]
        self.assertEqual(self.plan(base), ("unchanged", skill.NOTHING_TO_DO))
        self.assertEqual(self.plan(base + [("database", skill.SHARED_PLATFORM, "none")]),
                         ("pending", skill.NOTHING_FOR_DATABASE))
        self.assertEqual(self.plan([("repository", "missing", "create")])[0], "would-create")
        status, line = self.plan(base + [("declaration", "x", "merge it"),
                                         ("services", "x", "prepare the login")])
        self.assertEqual(status, "pending")
        self.assertNotIn("nothing to do", line)
        self.assertIn("owner's to do (declaration, services)", line)
        status, line = self.plan(base + [("ci identity", "x", "grant"),
                                         ("registry", "x", "fix by hand")])
        self.assertEqual(status, "would-update")
        self.assertIn("project-apply makes 1 of them, and 1 is the owner's to do (registry)",
                      line)
        for action in skill.WRITE_ACTIONS:
            self.assertEqual(self.plan(base + [("x", "y", action)])[0], "would-update")
        status, line = self.plan(base + [("addresses", skill.WAITS_FOR_KEY,
                                          skill.PREPARE_PLATFORM)])
        self.assertEqual(status, "pending")
        self.assertIn("it is the owner's to do (addresses), not project-apply's", line)
        self.assertEqual(self.plan(base + [("addresses", "waiting for the certificate: h",
                                            "none")]), ("unchanged", skill.NOTHING_TO_DO))

    def last(self, items, addresses):
        r = reads()
        items = [("repository", "exists", "none")] + list(items)
        p = skill.Plan(r, items, skill.status(r, items), {"addresses": addresses}, [], [])
        return skill.makes_addresses(p), skill._last_line(p)

    def test_the_row_addresses_that_is_both_the_owner_s_and_project_apply_s(self):
        """A host that needs attention beside one that is plainly missing: the last line
        follows the rule of project-apply's sub-step 12c (makes_addresses), so it never
        says `not project-apply's` of a row whose missing host the next command makes."""
        def host(state, mapping, record):
            return {"host": state, "state": state, "mapping": mapping, "record": record}
        attention = host(skill.ATTENTION, "other", "ready")
        missing = host(skill.MISSING, "missing", "missing")
        record_only = host(skill.MISSING, "waiting", "missing")
        row = ("addresses", "needs attention: h", "fix by hand")
        head = "1 item has an action other than none: "
        for beside in (missing, record_only):
            self.assertEqual(self.last([row], [attention, beside]), (
                True, head + "project-apply makes what is missing of it, and the rest is "
                             "the owner's to do (addresses)."))
        # Nothing plainly missing beside it: the owner's alone, as before.
        owners = head + "it is the owner's to do (addresses), not project-apply's."
        for others in ([attention], [attention, host(skill.AS_DECLARED, "ready", "ready")],
                       [attention, host(skill.CERTIFICATE, "waiting", "ready")],
                       # A host that itself needs attention and has a piece missing.
                       [host(skill.ATTENTION, "other", "missing")],
                       [host(skill.ATTENTION, "missing", "other")],
                       [attention, None, "x"], []):
            self.assertEqual(self.last([row], others), (False, owners))
        # The row to create is project-apply's, and no row is no write.
        self.assertEqual(self.last([("addresses", "missing: h", "create")], [missing]),
                         (True, head + "project-apply makes it."))
        self.assertEqual(self.last([], [missing])[0], False)
        # Beside other rows: the wording of a mix, the row counted on both sides.
        self.assertEqual(
            self.last([row, ("ci secrets", "x", "send")], [attention, missing])[1],
            "2 items have an action other than none: project-apply makes 2 of them, and 1 "
            "is the owner's to do (the rest of addresses).")
        self.assertEqual(
            self.last([("declaration", "x", "merge it"), row, ("ci secrets", "x", "send")],
                      [attention, missing])[1],
            "3 items have an action other than none: project-apply makes 2 of them, and 2 "
            "are the owner's to do (declaration, the rest of addresses).")
        self.assertEqual(
            self.last([("declaration", "x", "merge it"), row], [attention, missing])[1],
            "2 items have an action other than none: project-apply makes 1 of them, and 2 "
            "are the owner's to do (declaration, the rest of addresses).")
        self.assertEqual(
            self.last([("declaration", "x", "merge it"), row], [attention])[1],
            "2 items have an action other than none: they are the owner's to do "
            "(declaration, addresses), not project-apply's.")
        # One rule, in one place: project-apply's is the plan's.
        apply_module = load_skill(PLUGIN, "project-apply")
        self.assertIs(apply_module.makes_addresses, apply_module.PP.makes_addresses)
        self.assertIs(apply_module.writable, apply_module.PP.writable)
        self.assertEqual(apply_module.PP.__file__, skill.__file__)


class TestCommand(unittest.TestCase):
    def test_run_never_uses_the_plain_runner_and_prints_the_failure_alone(self):
        d = tempfile.mkdtemp()
        old = os.getcwd()
        try:
            os.chdir(d)

            class Ctx(common.Context):
                def run(self, argv, timeout=None):
                    raise AssertionError("project-plan only reads")

                def call(self, *a, **k):
                    raise AssertionError("no declaration: nothing is invoked")
            ctx = Ctx(PLUGIN, ROOT, "project-plan", skill, "plan", {})
            result = skill.run({}, ctx)
        finally:
            os.chdir(old)
            shutil.rmtree(d)
        self.assertEqual(result.lines, [skill.NO_DECLARATION])
        b = result.block
        self.assertEqual((b["action"], b["mode"], b["status"], b["cost"]),
                         ("project-plan", "plan", "failed",
                          {"fixed": False, "notes": "read-only plan"}))
        self.assertEqual(list(b["outputs"]), [
            "project", "repository", "visibility", "exposes", "items", "generate", "checks",
            "changed", "environment", "repositoryEnvironments",
            "repositoryDatabaseComponents", "ciVariables", "urls", "ciDeployComponents",
            "defaultBranch", "databaseGrants", "database"])


class TestSuites(unittest.TestCase):
    """The versions are checked before the first read: every plugin command this
    orchestrator can call is asked `--suite` right after its arguments are validated."""

    def test_every_command_it_calls_is_in_its_list(self):
        # Its two lists: the commands of every declaration, and the DNS plugin's, which
        # joins them only for a declaration with an address.
        listed = list(skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS)
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(called_commands(skill) - set(listed), set())
        self.assertEqual(set(listed) - called_commands(skill), set())
        self.assertEqual(skill.ADDRESS_COMMANDS, ("aleogr-dns-cloudflare",))
        self.assertNotIn("aleogr-dns-cloudflare", skill.SUITE_COMMANDS)

    def test_the_dns_plugin_is_asked_only_for_a_declaration_with_an_address(self):
        every = skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS
        dns = skill.ADDRESS_COMMANDS[0]
        # No address: the DNS plugin's command is on the PATH and is not run at all.
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-plan", skill, {}, None,
            declaration=decl([WEB], environments=True), commands=every)
        self.assertEqual(logs[dns], [])
        self.assertEqual(dict((c, logs[c]) for c in skill.SUITE_COMMANDS),
                         dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        # With an address it is asked with the others, before anything is read, and a
        # DNS plugin of another suite ends the plan before anything.
        addressed = decl([dict(WEB, address="project")], environments=True)
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-plan", skill, {}, dns, declaration=addressed, commands=every)
        sentence = common.VERSION_SENTENCE.format(callee=dns, caller="aleogr")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines.count(sentence), 1)
        self.assertEqual(logs, dict((c, ["--suite"]) for c in every))
        self.assertEqual(ran, [])

    def test_the_dns_plugin_not_installed_ends_before_the_first_read(self):
        # Finding 7, through the real check: no provider command runs.
        every = skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS
        dns = skill.ADDRESS_COMMANDS[0]
        addressed = decl([dict(WEB, address="project")], environments=True)
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-plan", skill, {}, None, declaration=addressed, absent=dns,
            commands=every)
        sentence = common.NOT_FOUND_SENTENCE.format(command=dns)
        self.assertEqual((result.status, result.lines), ("failed", [sentence]))
        self.assertEqual([x["item"] for x in result.block["pending"]], ["plugins"])
        self.assertEqual(ran, [])
        self.assertEqual(logs, dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        result, logs, ran = run_with_other_suite(
            PLUGIN, "project-plan", skill, {}, None,
            declaration=decl([WEB], environments=True), absent=dns, commands=every)
        self.assertNotIn(sentence, result.lines)

    def test_suite_commands_of_a_declaration(self):
        self.assertEqual(skill.suite_commands(decl([WEB], environments=True)),
                         skill.SUITE_COMMANDS)
        self.assertEqual(skill.suite_commands(decl([dict(WEB, address="component")],
                                                   environments=True)),
                         skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS)
        # Before the declaration is checked: anything that is not one has no address.
        for data in (None, [], "x", {"components": "x"}, {"components": [1, None]}):
            self.assertEqual(skill.suite_commands(data), skill.SUITE_COMMANDS)
        # An address of a value the rules refuse still counts: the plan then fails on it.
        self.assertEqual(skill.suite_commands({"components": [{"address": 5}]}),
                         skill.SUITE_COMMANDS + skill.ADDRESS_COMMANDS)

    def test_another_suite_on_the_last_plugin_ends_before_anything(self):
        other = skill.SUITE_COMMANDS[-1]
        result, logs, ran = run_with_other_suite(PLUGIN, "project-plan", skill, {},
                                                 other, declaration=decl([WEB], environments=True))
        sentence = common.VERSION_SENTENCE.format(callee=other, caller="aleogr")
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.lines.count(sentence), 1)
        self.assertEqual([l for l in result.lines if l.startswith("|")], [])  # no table
        # Each command asked once for its suite, and nothing invoked or run.
        self.assertEqual(logs, dict((c, ["--suite"]) for c in skill.SUITE_COMMANDS))
        self.assertEqual(ran, [])


class TestSettingsFile(Base):
    """.claude/settings.json (stage 6.1a): judged in the folder, written only by
    project-apply and only when the folder has none."""

    def put(self, text):
        with open(os.path.join(self.dir, skill.SETTINGS_FILE), "w") as f:
            f.write(text)

    def remove(self):
        shutil.rmtree(os.path.join(self.dir, ".claude"))

    def test_content_is_exactly_the_one_key_and_a_line_break(self):
        self.assertEqual(skill.SETTINGS_CONTENT, '{"promptSuggestionEnabled": false}\n')
        self.assertEqual(skill.SETTINGS_FILE, ".claude/settings.json")
        self.assertEqual(common.CLAUDE_SETTINGS_PATH, skill.SETTINGS_FILE)

    def test_states(self):
        state = lambda: skill.settings_file_state(self.dir)
        self.assertEqual(state(), "as-declared")
        self.put('{"model": "x", "promptSuggestionEnabled": false}')
        self.assertEqual(state(), "as-declared")
        for text in ("", "not json", "[]", "null", "{}", '{"promptSuggestionEnabled": true}',
                     '{"promptSuggestionEnabled": 0}', '{"promptSuggestionEnabled": null}',
                     '{"promptSuggestionEnabled": "false"}', '{"model": "x"}'):
            with self.subTest(text=text):
                self.put(text)
                self.assertEqual(state(), "other")
        self.remove()
        self.assertEqual(state(), "missing")
        os.makedirs(os.path.join(self.dir, ".claude"))
        self.assertEqual(state(), "missing")
        os.makedirs(os.path.join(self.dir, skill.SETTINGS_FILE))
        self.assertEqual(state(), "other")

    def test_a_link_is_never_the_toolings(self):
        target = os.path.join(self.dir, "elsewhere.json")
        with open(target, "w") as f:
            f.write(skill.SETTINGS_CONTENT)
        os.remove(os.path.join(self.dir, skill.SETTINGS_FILE))
        os.symlink(target, os.path.join(self.dir, skill.SETTINGS_FILE))
        self.assertEqual(skill.settings_file_state(self.dir), "other")
        os.remove(target)  # a link that leads nowhere is not a missing file
        self.assertEqual(skill.settings_file_state(self.dir), "other")

    def test_proposed_paths(self):
        self.assertEqual(skill.proposed_paths(["a"], "as-declared"), ["a", ".claude/settings.json"])
        self.assertEqual(skill.proposed_paths(["a"], "missing"), ["a", ".claude/settings.json"])
        self.assertEqual(skill.proposed_paths(["a"], "other"), ["a"])

    def test_as_declared_changes_nothing(self):
        p, c = self.plan(decl(), everything())
        self.assertEqual(dict((i, (s, a)) for i, s, a in p.items)["declaration"],
                         ("in the repository", "none"))
        self.assertNotIn("settingsFile", p.outputs)
        self.assertFalse([l for l in skill.answer_lines(p) if "settings.json" in l])

    def test_missing_is_a_difference_of_the_folder(self):
        self.remove()
        p, c = self.plan(decl(), everything())
        self.assertEqual(dict((i, (s, a)) for i, s, a in p.items)["declaration"],
                         ("changed here", "propose"))
        self.assertEqual(p.outputs["settingsFile"], "missing")
        self.assertIn(skill.SETTINGS_MISSING_LINE, skill.answer_lines(p))
        self.assertEqual(dict(c.calls)["github_pull-request-open"]["paths"],
                         ".aleogr/project.json,.claude/settings.json")
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".claude")))  # a plan writes nothing

    def test_missing_at_a_birth_is_sent_with_the_declaration(self):
        r = reads(checkout=res(state="not-sent"),
                  pull_request=res(folder="ready", changed=[], openPullRequest=None),
                  describe=describe(protection={"state": "unprotected", "matches": True}))
        r.settings_file = "missing"
        row = skill.declaration_row(r)
        self.assertEqual(row[1:], ("not sent yet", "send"))
        self.assertEqual(skill.settings_file_lines(r, row), [skill.SETTINGS_MISSING_LINE])

    def test_missing_does_not_hide_an_open_proposal_or_a_folder_to_fix(self):
        r = reads(checkout=res(state="equal"),
                  pull_request=res(folder="ready", changed=[],
                                   openPullRequest={"number": 7, "url": "u"}))
        r.settings_file = "missing"
        self.assertEqual(skill.declaration_row(r)[2], "merge it")
        self.assertEqual(skill.settings_file_lines(r, skill.declaration_row(r)), [])
        r = reads(checkout=res(state="behind"), pull_request=res(folder="ready", changed=[]))
        r.settings_file = "missing"
        self.assertEqual(skill.declaration_row(r)[2], "update")

    def test_other_is_told_never_proposed_and_holds_nothing(self):
        self.put('{"model": "x"}')
        p, c = self.plan(decl(), everything())
        self.assertEqual(dict((i, (s, a)) for i, s, a in p.items)["declaration"],
                         ("in the repository", "none"))
        self.assertEqual(p.outputs["settingsFile"], "other")
        self.assertIn(skill.SETTINGS_OTHER_LINE, skill.answer_lines(p))
        self.assertIn('add "promptSuggestionEnabled": false', skill.SETTINGS_OTHER_LINE)
        self.assertEqual(dict(c.calls)["github_pull-request-open"]["paths"],
                         ".aleogr/project.json")
        self.assertEqual(p.status, "unchanged")
        with open(os.path.join(self.dir, skill.SETTINGS_FILE)) as f:
            self.assertEqual(f.read(), '{"model": "x"}')



# ---------------------------------------------------------------------------
# Stage 6.3a: the plan over two environments

HOM_PID = "aleogr-hom-demo-ab12"

# The answer of a dev-only declaration with the database, every read as declared, as
# the plan printed it before stage 6.3a.
RECORDED_ANSWER = [
    "| Item | State | Action |", "|---|---|---|", "| repository | exists | none |",
    "| settings | as declared | none |", "| visibility | as declared | none |",
    "| declaration | in the repository | none |", "| components | as declared | none |",
    "| ci | as declared | none |", "| protection | protected, requires ci | none |",
    "| environment dev | exists | none |", "| apis | enabled | none |",
    "| registry | as declared | none |", "| ci identity | as declared | none |",
    "| services | as declared | none |", "| database | as declared | none |",
    "| ci secrets | as declared | none |", "", "nothing to do"]

# Its outputs, as recorded before stage 6.3a (the rows of `items` are the table's).
RECORDED_OUTPUTS = {
    "changed": [], "checks": "ci", "ciDeployComponents": ["web"],
    "ciVariables": {"GCP_CI_ACCOUNT": "demo-ci@%s.iam.gserviceaccount.com" % PID,
                    "GCP_IMAGE_PATH": "us-central1-docker.pkg.dev/%s/demo" % PID,
                    "GCP_PROJECT_ID": PID, "GCP_WIF_PROVIDER": "projects/1/p"},
    "database": {"components": ["web"], "instanceState": "running", "name": "demo_dev",
                 "start": False},
    "databaseGrants": None, "defaultBranch": "main",
    "environment": {"name": "dev", "projectId": PID}, "exposes": False,
    "generate": False, "project": "demo", "repository": "example-org/demo",
    "repositoryDatabaseComponents": ["web"], "repositoryEnvironments": ["dev"],
    "urls": {"web": "https://demo-web.run.app"}, "visibility": "private"}


class TestTwoEnvironments(Base):
    def hom(self, components=(WEB,)):
        d = decl(list(components), environments=True)
        d["environments"]["hom"] = {}
        return d

    def test_fork_shares_exactly_the_project_fields(self):
        r = reads(declaration=self.hom())
        r.repository_tenants = ["acme"]
        f = r.fork("hom")
        self.assertEqual((f.env, f.main), ("hom", r))
        for name in skill.PROJECT_FIELDS:
            self.assertNotIn(name, f.__dict__)
            self.assertIs(getattr(f, name), getattr(r, name))
            with self.assertRaises(AttributeError):
                setattr(f, name, None)
        own = set(f.__dict__) - {"_main"}
        self.assertEqual(own, set(r.__dict__) - set(skill.PROJECT_FIELDS))
        for name in own:
            if isinstance(getattr(r, name), (list, dict)):
                self.assertIsNot(getattr(f, name), getattr(r, name), name)
        self.assertEqual((r.env, r.main, r.others), ("dev", r, []))
        self.assertIs(r.view("hom"), r.view("hom"))
        self.assertIs(r.view("dev"), r)

    def test_row_name_and_its_inverse(self):
        self.assertEqual(skill.row_name("apis", "dev"), "apis")
        self.assertEqual(skill.row_name("apis", "hom"), "apis hom")
        self.assertEqual(skill.row_name("ci secrets", "hom"), "ci secrets hom")
        self.assertEqual(skill.row_name("environment hom", "hom"), "environment hom")
        for env in ("dev", "hom"):
            for item in (skill.environment_item(env),) + skill.ENVIRONMENT_ROW_ITEMS:
                self.assertEqual(skill.row_of(skill.row_name(item, env)), (item, env))
        for item in ("repository", "settings", "declaration", "ci", "protection"):
            self.assertEqual(skill.row_of(item), (item, None))

    def test_of_dev_of_a_dev_only_plan_is_the_plan(self):
        p, _c = self.plan(decl([WEB], environments=True), everything())
        self.assertEqual(p.environments, ["dev"])
        self.assertIs(p.of("dev"), p)
        with self.assertRaises(ValueError):
            p.of("hom")

    def test_the_recorded_answer_and_outputs_of_dev_only(self):
        p, _c = self.plan(decl([WEB_DB], environments=True), everything(database=True))
        self.assertEqual(skill.answer_lines(p), RECORDED_ANSWER)
        outputs = dict(p.outputs)
        items = outputs.pop("items")
        self.assertEqual(outputs, RECORDED_OUTPUTS)
        self.assertEqual(["| %s | %s | %s |" % (i["item"], i["state"], i["action"])
                          for i in items], RECORDED_ANSWER[2:-2])
        self.assertNotIn("environments", p.outputs)
        p, _c = self.plan(decl([WEB], environments=True), everything())
        self.assertEqual(skill.answer_lines(p),
                         [l for l in RECORDED_ANSWER if "database" not in l])
        self.assertEqual(p.outputs["database"], None)

    def test_no_call_of_a_fork_carries_the_project_id_of_dev(self):
        holder = {"env": None}
        a = everything(database=True)

        def by_environment(answer):
            # An answer of hom names hom's GCP project, never dev's.
            def call(args):
                text = json.dumps(answer(args) if callable(answer) else answer)
                if holder["env"] == "hom":
                    text = text.replace(PID, HOM_PID)
                return json.loads(text)
            return call

        answers = dict((k, by_environment(v)) for k, v in a.items())
        read = skill.read_environment

        def read_environment(r, caller):
            holder["env"] = r.env
            try:
                return read(r, caller)
            finally:
                holder["env"] = None

        self.write(self.hom([WEB_DB]))
        caller = FakeCaller(self.dir, answers)
        hom_calls = []
        original = caller.call

        def call(command, skill_name, args):
            if holder["env"] == "hom":
                hom_calls.append((skill_name, dict(args)))
            return original(command, skill_name, args)

        caller.call = call
        skill.read_environment = read_environment
        try:
            p = skill.decide(skill.gather({}, caller))
        finally:
            skill.read_environment = read
        self.assertIsNone(p.failure)
        self.assertEqual(p.environments, ["dev", "hom"])
        self.assertTrue(hom_calls)
        for name, args in hom_calls:
            self.assertNotIn(PID, json.dumps(args), name)
        self.assertIn(HOM_PID, json.dumps(hom_calls))
        secrets = [args for name, args in hom_calls if name == "github_variables-set"]
        self.assertEqual(len(secrets), 1)
        self.assertTrue(secrets[0]["variables"].startswith(
            "GCP_HOM_PROJECT_ID=%s,GCP_HOM_WIF_PROVIDER=" % HOM_PID), secrets)
        self.assertEqual(p.of("hom").outputs["environment"],
                         {"name": "hom", "projectId": HOM_PID})
        self.assertEqual(p.outputs["environments"]["hom"]["environment"],
                         {"name": "hom", "projectId": HOM_PID})
        self.assertIs(p.of("dev").reads, p.reads)
        self.assertIs(p.of("hom").reads, p.reads.view("hom"))

    def test_a_record_of_hom_taken_out_by_hand_is_not_told_in_dev(self):
        # The declaration is dev only (hom taken out by hand): a marked record that names
        # hom is not dev's, so dev's plan never removes it; dev's and those that name no
        # environment are told as before.
        r = reads()
        r.listed_domain = "aleogr.dev"
        self.assertEqual(r.decl.environment_names, ["dev"])
        self.assertFalse(skill.records_environment(r, "demo-hom.aleogr.dev"))
        self.assertFalse(skill.records_environment(r, "acme.demo-web-hom.aleogr.dev"))
        for name in ("demo-dev.aleogr.dev", "demo-old-dev.aleogr.dev",
                     "acme.demo-dev.aleogr.dev", "other.aleogr.dev", "demo.aleogr.dev"):
            self.assertTrue(skill.records_environment(r, name), name)
        # With both declared, each record is told by its own environment, as before.
        r = reads(declaration=self.hom())
        r.listed_domain = "aleogr.dev"
        f = r.fork("hom")
        f.listed_domain = "aleogr.dev"
        self.assertEqual((skill.records_environment(r, "demo-hom.aleogr.dev"),
                          skill.records_environment(f, "demo-hom.aleogr.dev")), (False, True))
        self.assertEqual((skill.records_environment(r, "other.aleogr.dev"),
                          skill.records_environment(f, "other.aleogr.dev")), (True, False))

    def test_folder_removes_names_no_host_of_an_environment_the_copy_lacks(self):
        # One unmerged change adds hom and takes web's address away; the repository's copy
        # is dev only: hom's address never existed, and only dev's is removed.
        folder = self.hom([WEB])
        copy_value = decl([dict(WEB, address="component")], environments=True)
        r = reads(declaration=folder,
                  checkout=res(state="differs",
                               data={"repositoryCopy": {"json": True, "value": copy_value}}))
        r.values = {"keep": 5, "domain": "aleogr.dev"}
        skill.note_repository_copy(r)
        self.assertEqual(r.repository_environments, ["dev"])
        self.assertEqual(skill.folder_removes(r, None), ["demo-web-dev.aleogr.dev"])
        self.assertEqual(r.copy_hosts, {"web": ["demo-web-dev.aleogr.dev"]})
        # A copy that declares hom too: both of its hosts.
        copy_value["environments"]["hom"] = {}
        r = reads(declaration=folder,
                  checkout=res(state="differs",
                               data={"repositoryCopy": {"json": True, "value": copy_value}}))
        r.values = {"keep": 5, "domain": "aleogr.dev"}
        skill.note_repository_copy(r)
        self.assertEqual(skill.folder_removes(r, None),
                         ["demo-web-dev.aleogr.dev", "demo-web-hom.aleogr.dev"])



# ---------------------------------------------------------------------------
# Stage 6.3b: the version of hom, its read, ci.yml's promotion and the lines of each
# environment

PROMOTED = "a" * 40
API = {"name": "api", "stack": "go", "path": "services/api", "version": "1.27"}


def promotion(components=None, why=None, sha=PROMOTED, status="unchanged"):
    """github_promotion-describe's answer with commit=: `components` [(name, path)] of the
    declaration at the commit (None: not read, with `why`)."""
    listed = None if components is None else [{"name": n, "path": x} for n, x in components]
    return res(status, head="b" * 40,
               commit={"sha": sha, "components": listed, "why": why,
                       "changed": None if components is None else []})


class TestPromotion(Base):
    def hom(self, components=(API, WEB), version=PROMOTED):
        d = decl(list(components), environments=True)
        d["environments"]["hom"] = {"version": version} if version else {}
        return d

    def answers(self, promoted=None, **over):
        a = everything()
        services = [{"component": n, "exists": True, "differences": [], "placeholder": False,
                     "url": "https://demo-%s.run.app" % n} for n in ("api", "web")]
        a["gcp_deploy-describe"] = res(services=services, missing=[], differing=[],
                                       waiting=[])
        a["gcp_deploy-list"] = res(services=[run_service("api"), run_service("web")],
                                   policyUnread=[], accounts=[])
        a["github_promotion-describe"] = promoted or promotion(
            [("web", "web"), ("api", "api")])
        a.update(over)
        return a

    def ci_calls(self, c):
        return [args for name, args in c.calls if name == "github_ci-setup"]

    def test_promoted_components_per_case(self):
        r = reads(declaration=self.hom())
        r.deploy_list = ["api", "web"]
        # hom has a version: the components at the commit, each with its path then,
        # sorted by name, whatever order the commit's declaration gives.
        r.promotion = promotion([("web", "web"), ("api", "old/api")])
        self.assertEqual(skill.promoted_components(r), ["api:old/api", "web:web"])
        # A component the deploy list no longer lists (removed, or with no service)
        # loses its job; one the commit does not declare (added after) has none.
        r.promotion = promotion([("web", "web"), ("old", "old"), ("api", "services/api")])
        r.deploy_list = ["web"]
        self.assertEqual(skill.promoted_components(r), ["web:web"])
        r.deploy_list = []
        self.assertEqual(skill.promoted_components(r), [])
        # The commit or its declaration not read, or another commit's answer: None.
        r.deploy_list = ["api", "web"]
        for bad in (promotion(None, why="the commit aaaaaaa is not in this folder"),
                    promotion([("web", "web")], sha="c" * 40), None, res(head="b" * 40)):
            r.promotion = bad
            self.assertIsNone(skill.promoted_components(r), bad)
        # hom with no version, or not declared: [] and nothing read.
        for d in (self.hom(version=None), decl([API, WEB], environments=True)):
            r = reads(declaration=d)
            r.deploy_list = ["api", "web"]
            self.assertEqual(skill.promoted_components(r), [])

    def test_ci_args_is_the_one_shape(self):
        d = skill.Declaration(self.hom())
        promoted = (PROMOTED, ["web:web"])
        self.assertEqual(skill.ci_args(d, "o/w", "main", [], promoted, "plan"), {
            "owner": "example-org", "name": "demo",
            "components": "api:services/api:go:1.27,web:web:go:1.27", "workflows": "o/w",
            "defaultBranch": "main", "mode": "plan"})
        self.assertEqual(skill.ci_args(d, "o/w", "main", ["api", "web"], promoted, "apply",
                                       ref="latest"), {
            "owner": "example-org", "name": "demo",
            "components": "api:services/api:go:1.27,web:web:go:1.27", "workflows": "o/w",
            "defaultBranch": "main", "deploy": "dev", "deployComponents": "api,web",
            "project": "demo", "region": "us-central1", "promoted": PROMOTED,
            "promotedComponents": "web:web", "ref": "latest", "mode": "apply"})
        for none in (None, (PROMOTED, [])):
            self.assertNotIn("promoted", skill.ci_args(d, "o/w", "main", ["web"], none, "plan"))

    def test_the_plan_reads_the_promotion_and_passes_it(self):
        p, c = self.plan(self.hom(), self.answers())
        self.assertIsNone(p.failure)
        skills = c.skills()
        self.assertEqual(skills.count("github_promotion-describe"), 1)
        self.assertLess(skills.index("github_promotion-describe"),
                        skills.index("github_ci-setup"))
        read = [a for n, a in c.calls if n == "github_promotion-describe"][0]
        self.assertEqual(read, {"owner": "example-org", "name": "demo", "branch": "main",
                                "commit": PROMOTED})
        calls = self.ci_calls(c)
        self.assertEqual(len(calls), 1)
        self.assertEqual((calls[0]["promoted"], calls[0]["promotedComponents"]),
                         (PROMOTED, "api:api,web:web"))
        self.assertEqual(p.outputs["ciPromoted"], PROMOTED)
        self.assertEqual(p.outputs["ciPromotedComponents"], ["api:api", "web:web"])
        self.assertEqual(p.outputs["environments"]["hom"]["version"], PROMOTED)
        self.assertEqual(list(p.outputs["environments"]["hom"])[:2], ["environment", "version"])
        self.assertNotIn("ciPromoted", p.outputs["environments"]["hom"])
        # What project-apply passes back reaches the same call (but for its mode).
        o = p.outputs
        again = skill.ci_args(skill.Declaration(self.hom()), p.reads.values["workflows"],
                              o["defaultBranch"], o["ciDeployComponents"],
                              (o["ciPromoted"], o["ciPromotedComponents"]), "plan")
        self.assertEqual(again, calls[0])

    def test_no_version_reads_no_promotion(self):
        p, c = self.plan(self.hom(version=None), self.answers())
        self.assertNotIn("github_promotion-describe", c.skills())
        self.assertNotIn("promoted", self.ci_calls(c)[0])
        self.assertNotIn("ciPromoted", p.outputs)
        self.assertNotIn("ciPromotedComponents", p.outputs)
        self.assertIsNone(p.outputs["environments"]["hom"]["version"])
        self.assertIn(skill.NOT_PROMOTED_LINE, skill.answer_lines(p))
        # A dev-only declaration: no read, no key, no version.
        p, c = self.plan(decl([API, WEB], environments=True), self.answers())
        self.assertNotIn("github_promotion-describe", c.skills())
        self.assertNotIn("ciPromoted", p.outputs)
        self.assertNotIn("version", p.outputs)

    def test_a_promoted_commit_not_read_needs_attention(self):
        why = "the commit aaaaaaa is not in this folder"
        p, c = self.plan(self.hom(), self.answers(promotion(None, why=why)))
        self.assertIsNone(p.failure)
        self.assertEqual(self.rows(p)["ci"],
                         ("needs attention: the promoted commit aaaaaaa cannot be read",
                          "fix by hand"))
        self.assertIn({"item": "ci", "reason": "manual",
                       "how": skill.PROMOTED_UNREADABLE_HOW % why}, p.pending)
        self.assertNotIn("promoted", self.ci_calls(c)[0])
        self.assertEqual((p.outputs["ciPromoted"], p.outputs["ciPromotedComponents"]),
                         (None, None))
        self.assertEqual(p.status, "pending")
        lines = skill.answer_lines(p)
        self.assertIn("%s. The owner does this by hand: project-apply does not."
                      % (skill.PROMOTED_UNREADABLE_HOW % why).capitalize(), lines)

    def test_a_failed_read_of_the_promotion_fails_the_plan(self):
        failed = res("failed", answer=["The head of this folder could not be read: x."],
                     head=None)
        p, c = self.plan(self.hom(), self.answers(failed))
        self.assertEqual((p.status, p.failure.item, p.failure.sentence),
                         ("failed", "ci", "The head of this folder could not be read: x."))
        self.assertNotIn("github_ci-setup", c.skills())

    def test_an_empty_promotion_passes_none(self):
        # The commit declares only components that no longer get a deploy job.
        p, c = self.plan(self.hom(), self.answers(promotion([("old", "old")])))
        self.assertNotIn("promoted", self.ci_calls(c)[0])
        self.assertEqual((p.outputs["ciPromoted"], p.outputs["ciPromotedComponents"]),
                         (None, []))
        self.assertEqual(self.rows(p)["ci"], ("as declared", "none"))

    def test_deploy_list_reads_the_marker_of_version_3(self):
        r = reads(declaration=self.hom())
        for n in ("2", "3"):
            r.local_ci_first = ("# aleogr-ci %s api:services/api:go:1.27,web:web:go:1.27 "
                                "deploy=dev:api+web project=demo branch=main region=r%s"
                                % (n, " promoted=%s hom=api:api" % PROMOTED if n == "3"
                                   else ""))
            self.assertEqual(skill.deploy_list(r), ["api", "web"], n)

    # -- the lines under the table ------------------------------------------

    def lines_of(self, data, answers):
        p, _c = self.plan(data, answers)
        self.assertIsNone(p.failure)
        return skill._lines_under(p)

    def test_each_environment_says_its_own_lines_under_its_heading(self):
        route = {"item": "route", "reason": "manual", "how": "add the route"}
        a = everything(database=True)
        a["go_setup"] = res(route="manual", modules="present", pending=[route])
        a["github_variables-set"] = res(status="would-update", set=["X"])
        both = decl([WEB_DB], environments=True)
        both["environments"]["hom"] = {}
        route_line = skill.ROUTE_LINE % "web"
        # dev only: as before 6.3b, no heading, the route among dev's lines.
        self.assertEqual(self.lines_of(decl([WEB_DB], environments=True), a),
                         [route_line, skill.SECRETS_LINE])
        # dev and hom: the project's line first, then each environment's under its name.
        self.assertEqual(self.lines_of(both, a),
                         [route_line, "In dev:", skill.SECRETS_LINE, "In hom:",
                          skill.NOT_PROMOTED_LINE, skill.SECRETS_LINE])
        # Go to install is the project's line too.
        a["go_setup"] = res(status="would-create", route="present", modules="would-add")
        p, _c = self.plan(both, a, tools={"go": "missing"})
        lines = skill._lines_under(p)
        go_line = skill.GO_LINE % "web"
        self.assertLess(lines.index(go_line), lines.index("In hom:"))
        self.assertNotIn("In dev:", lines[:lines.index(go_line)])

    def test_the_placeholder_line_of_hom_names_the_promotion(self):
        a = self.answers()
        services = [{"component": n, "exists": True, "differences": [], "placeholder": True,
                     "url": "https://demo-%s.run.app" % n} for n in ("api", "web")]
        a["gcp_deploy-describe"] = res(services=services, missing=[], differing=[],
                                       waiting=["api", "web"])
        self.assertEqual(self.lines_of(self.hom(), a), [
            "In dev:", skill.WAITING_LINE % "api, web", "In hom:",
            skill.VERSION_LINE % "aaaaaaa", skill.WAITING_PROMOTE_LINE % "api, web"])
        self.assertEqual(self.lines_of(decl([API, WEB], environments=True), a),
                         [skill.WAITING_LINE % "api, web"])

    def test_with_nothing_to_say_hom_says_its_version(self):
        self.assertEqual(self.lines_of(self.hom(), self.answers()),
                         ["In hom:", "Version: aaaaaaa, the commit promoted to hom."])
        self.assertEqual(self.lines_of(self.hom(version=None), self.answers()),
                         ["In hom:", "Version: not promoted yet; /aleogr:project-promote "
                          "proposes one."])

    def test_a_dev_only_plan_says_its_lines_as_before(self):
        # The lines of a dev-only plan are those of its one environment, whole, with no
        # heading and no version, on the fixtures of this file that say something.
        a = everything(database=True)
        a["github_variables-set"] = res(status="would-update", set=["X"])
        a["go_setup"] = res(route="manual", modules="present", pending=[])
        for data in (decl([WEB_DB], environments=True), decl([WEB], environments=True),
                     decl([WEB])):
            p, _c = self.plan(data, a)
            lines = skill._lines_under(p)
            self.assertEqual(lines, skill.environment_lines(p, []) if data.get(
                "environments") else [], data)
            self.assertFalse([l for l in lines if l.startswith(("In ", "Version:"))])


if __name__ == "__main__":
    unittest.main()
