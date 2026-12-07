"""Unit tests of the tenants of an environment (stage 5b, task 1): the declaration's rules,
`project-declare environment=<env> tenant=<name>` and `remove=yes`, the hosts
(`declared_hosts` with tenants, `tenant_hosts`), the rule of names of the four address and
record skills, the guards of the two writes with a host of two labels, and the shape of the
read of a zone's records by a project's comment.

No command runs: the declaration's skill writes one file, the skills are asked to validate
only, and the shapes are asked through the shared module's refusal functions.
"""

import copy
import json
import os
import re
import sys
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from helpers import load_skill, plugin_commands  # noqa: E402

import aleogr_common as common  # noqa: E402
import test_project_declare as TD  # noqa: E402

DNS = "aleogr-dns-cloudflare"
CLOUD = "aleogr-cloud-gcp"
OTHERS = [n for n in plugin_commands() if n != DNS]
KEY = "fixture-key-000000000000000000000000"

declare = TD.skill
PP = load_skill("aleogr", "project-plan")
address_describe = load_skill(CLOUD, "gcp_address-describe")
address_setup = load_skill(CLOUD, "gcp_address-setup")
record_describe = load_skill(DNS, "cloudflare_record-describe")
record_add = load_skill(DNS, "cloudflare_record-add")

WEB = dict(TD.WEB, address="project")
API = dict(TD.WEB, name="api", path="api", address="component")
ZONE = "0123456789abcdef0123456789abcdef"
RECORDS = "https://api.cloudflare.com/client/v4/zones/%s/dns_records" % ZONE
GET = ["curl", "--disable", "--silent", "--show-error", "--max-time", "30", "--config", "-",
       "--request", "GET"]
P = "aleogr-dev-demo-ab12"


def key():
    return common.Hidden(KEY, "<key>")


def decl(tenants=None, components=None):
    d = TD.decl([WEB] if components is None else components, environments=True)
    if tenants is not None:
        d["environments"] = {"dev": {"tenants": list(tenants)}}
    return d


# ---------------------------------------------------------------------------
# The declaration's rules


class TestRules(unittest.TestCase):
    def bad(self, d, words):
        with self.assertRaises(PP.Invalid) as e:
            PP.check_declaration(d, "1.26")
        self.assertIn(words, str(e.exception))

    def test_valid(self):
        for tenants in (["acme"], ["acme", "globex"], ["globex", "acme"], ["a"], ["a" * 30],
                        ["a1", "b2c3"], ["t%d" % i for i in range(20)]):
            PP.check_declaration(decl(tenants), "1.26")
        PP.check_declaration(decl(), "1.26")  # the empty environment, as before
        PP.check_declaration(decl(["acme"], [API, WEB]), "1.26")

    def test_a_name(self):
        for name in ("a-b", "acme-", "-acme", "Acme", "ACME", "1acme", "a" * 31, "", "a_b",
                     "a.b", "a b", "acme\n", "é", 1, None, True, ["acme"], {"name": "acme"}):
            self.bad(decl([name]), "a tenant of environments.dev must have 1 to 30 "
                                   "characters of a-z and 0-9, starting with a letter, with "
                                   "no -")
        self.assertEqual(common.TENANT_RE, r"[a-z][a-z0-9]{0,29}")

    def test_each_once_and_twenty_at_most(self):
        self.bad(decl(["acme", "globex", "acme"]), "the tenant acme is twice")
        self.bad(decl(["t%d" % i for i in range(21)]), "more than 20 tenants")
        self.assertEqual((PP.MAX_TENANTS, common.MAX_TENANTS), (20, 20))

    def test_an_empty_list_is_not_written_and_not_read(self):
        self.bad(decl([]), "an empty list is not written")
        for value in ("acme", {"acme": {}}, None, 3):
            d = decl()
            d["environments"]["dev"]["tenants"] = value
            self.bad(d, "environments.dev.tenants must be a list")

    def test_no_other_key_and_no_other_value(self):
        d = decl()
        d["environments"]["dev"]["hosts"] = ["x"]
        self.bad(d, "environments.dev has the unknown key hosts")
        for value in ([], "x", None, 1, ["acme"]):
            d = decl()
            d["environments"]["dev"] = value
            self.bad(d, "environments.dev must be an object")

    def test_tenants_need_the_project_s_address(self):
        words = "has tenants, which need a component with the address project"
        self.bad(decl(["acme"], [TD.WEB]), words)
        self.bad(decl(["acme"], [API]), words)
        self.bad(decl(["acme"], []), words)
        d = decl(["acme"])
        del d["components"]
        self.bad(d, words)

    def test_the_example(self):
        path = os.path.join(TD.ROOT, "..", "..", "schemas", "examples", "with-tenants.json")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        PP.check_declaration(data, "1.26")
        self.assertEqual(declare.canonical_text(declare.canonical(data)), text)
        self.assertIn('  "environments": { "dev": { "tenants": ["acme", "globex"] } }\n', text)
        self.assertEqual(PP.declared_hosts(data, "dev", "example.dev"), [
            ("api", "demo-api-dev.example.dev", "demo-api"),
            ("web", "demo-dev.example.dev", "demo-web"),
            ("web", "acme.demo-dev.example.dev", "demo-web"),
            ("web", "globex.demo-dev.example.dev", "demo-web")])

    def test_the_schema_says_the_same(self):
        path = os.path.join(TD.ROOT, "..", "..", "schemas", "project.schema.json")
        with open(path, encoding="utf-8") as f:
            schema = json.load(f)
        tenants = schema["properties"]["environments"]["properties"]["dev"]["properties"][
            "tenants"]
        self.assertEqual(tenants["items"]["pattern"], "^%s$" % common.TENANT_RE)
        self.assertEqual((tenants["minItems"], tenants["maxItems"], tenants["uniqueItems"]),
                         (1, common.MAX_TENANTS, True))
        self.assertFalse(
            schema["properties"]["environments"]["properties"]["dev"]["additionalProperties"])


# ---------------------------------------------------------------------------
# The hosts


class TestHosts(unittest.TestCase):
    def test_the_components_then_the_tenants_in_the_order_they_were_added(self):
        d = decl(["globex", "acme"], [API, dict(TD.WEB, name="job", path="job"), WEB])
        want = [("api", "demo-api-dev.example.dev", "demo-api"),
                ("web", "demo-dev.example.dev", "demo-web"),
                ("web", "globex.demo-dev.example.dev", "demo-web"),
                ("web", "acme.demo-dev.example.dev", "demo-web")]
        self.assertEqual(PP.declared_hosts(d, "dev", "example.dev"), want)
        self.assertEqual(PP.declared_hosts(PP.Declaration(d), "dev", "example.dev"), want)
        for row in PP.declared_hosts(d, "dev", "example.dev"):
            self.assertIsInstance(row, tuple)
            self.assertEqual(len(row), 3)  # unpacked as three by the plan and the apply

    def test_no_tenant_changes_nothing(self):
        d = decl(None, [API, WEB])
        self.assertEqual(PP.declared_hosts(d, "dev", "example.dev"), [
            ("api", "demo-api-dev.example.dev", "demo-api"),
            ("web", "demo-dev.example.dev", "demo-web")])
        self.assertEqual(PP.tenant_hosts(d, "example.dev"), {})
        self.assertEqual(PP.tenant_hosts(TD.decl(), "example.dev"), {})
        self.assertEqual(PP.tenants(d, "dev"), [])
        self.assertEqual(PP.tenants(TD.decl(), "dev"), [])

    def test_another_environment_has_no_tenant_of_dev(self):
        d = decl(["acme"])
        self.assertEqual(PP.declared_hosts(d, "hom", "example.dev"),
                         [("web", "demo-hom.example.dev", "demo-web")])

    def test_which_host_is_which_tenant_s(self):
        d = decl(["globex", "acme"], [API, WEB])
        want = {"globex.demo-dev.example.dev": ("dev", "globex"),
                "acme.demo-dev.example.dev": ("dev", "acme")}
        found = PP.tenant_hosts(d, "example.dev")
        self.assertEqual(found, want)
        self.assertEqual(list(found), ["globex.demo-dev.example.dev",
                                       "acme.demo-dev.example.dev"])
        self.assertEqual(PP.tenant_hosts(PP.Declaration(d), "example.dev"), want)
        # Every key is a host declared_hosts gives, and the others are components'.
        hosts = [h for _c, h, _s in PP.declared_hosts(d, "dev", "example.dev")]
        self.assertEqual([h for h in hosts if h in found], list(found))
        self.assertEqual([h for h in hosts if h not in found],
                         ["demo-api-dev.example.dev", "demo-dev.example.dev"])

    def test_the_argument_of_the_address_skills(self):
        d = decl(["acme"])
        self.assertEqual(PP.addresses_argument(PP.declared_hosts(d, "dev", "example.dev")),
                         "demo-dev.example.dev=demo-web,acme.demo-dev.example.dev=demo-web")

    def test_the_longest_address_is_one_every_rule_accepts(self):
        # 30 + 1 + 14 + 4: the longest tenant under the longest project's address.
        project = "p" + "r" * 13
        d = decl(["t" * 30], [dict(WEB, name="c" + "o" * 14)])
        d["name"] = project
        PP.check_declaration(d, "1.26")
        host = PP.declared_hosts(d, "dev", "example.dev")[1][1]
        self.assertEqual(host, "%s.%s-dev.example.dev" % ("t" * 30, project))
        self.assertEqual([len(x) for x in host.split(".")[:2]], [30, 18])
        self.assertIsNotNone(re.fullmatch(common.HOST_RE, host))
        self.assertIsNone(common.address_problem(host, project, "example.dev"))
        self.assertIsNone(common.record_body_refusal(common.record_body(host, project)))


# ---------------------------------------------------------------------------
# project-declare


class TestDeclare(TD.Folder):
    def tenants(self):
        return PP.tenants(json.loads(self.content()), "dev")

    def test_add_then_a_second_then_one_already_there(self):
        self.put(decl())
        r, _ = self.run_skill(environment="dev", tenant="globex")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"], ["environments.dev.tenants"])
        self.assertTrue(self.content().endswith(
            '  "environments": { "dev": { "tenants": ["globex"] } }\n}\n'))
        r, _ = self.run_skill(environment="dev", tenant="acme")
        self.assertEqual(r.status, "updated")
        # In the order they were added, never sorted.
        self.assertTrue(self.content().endswith(
            '  "environments": { "dev": { "tenants": ["globex", "acme"] } }\n}\n'))
        self.assertEqual(r.block["outputs"]["declaration"]["environments"],
                         {"dev": {"tenants": ["globex", "acme"]}})
        text = self.content()
        r, ctx = self.run_skill(environment="dev", tenant="globex")
        self.assertEqual((r.status, ctx.files, self.content()), ("unchanged", [], text))

    def test_remove(self):
        self.put(decl(["acme", "globex"]))
        r, _ = self.run_skill(environment="dev", tenant="acme", remove="yes")
        self.assertEqual((r.status, self.tenants()), ("updated", ["globex"]))
        self.assertEqual(r.block["outputs"]["changes"], ["environments.dev.tenants"])
        text = self.content()
        r, ctx = self.run_skill(environment="dev", tenant="acme", remove="yes")
        self.assertEqual((r.status, ctx.files, self.content()), ("unchanged", [], text))
        # The last one: the key is not written, the environment is `{}` again.
        r, _ = self.run_skill(environment="dev", tenant="globex", remove="yes")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"], ["environments.dev.tenants"])
        self.assertTrue(self.content().endswith('  "environments": { "dev": {} }\n}\n'))
        self.assertNotIn("tenants", self.content())

    def test_everything_in_one_call_of_a_new_declaration(self):
        r, _ = self.run_skill(name="demo", owner="example-org", description="Demo project",
                              component="web", stack="go", address="project",
                              environment="dev", tenant="acme")
        self.assertEqual(r.status, "created")
        self.assertIn("environments.dev", r.block["outputs"]["changes"])
        self.assertEqual(self.tenants(), ["acme"])

    def test_the_address_and_the_tenant_in_one_call(self):
        self.put(TD.decl([TD.WEB], environments=True))
        r, _ = self.run_skill(component="web", address="project", environment="dev",
                              tenant="acme")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"],
                         ["components.web", "environments.dev.tenants"])

    def test_every_other_change_keeps_the_tenants(self):
        self.put(decl(["globex", "acme"]))
        for args, changed in (
                ({"component": "api", "stack": "go"}, ["components.api"]),
                ({"topics": "sample,more"}, ["repo.topics"]),
                ({"component": "web", "database": "yes"}, ["components.web"]),
                ({"component": "api", "address": "component"}, ["components.api"]),
                ({"description": "Another text"}, ["repo.description"]),
                ({"notes": "a note"}, ["notes"]),
                ({"cloudRoot": "tst"}, ["cloud.root"]),
                ({"environment": "dev", "component": "web", "version": "1.28"},
                 ["components.web"])):
            with self.subTest(args=args):
                r, _ = self.run_skill(**args)
                self.assertEqual((r.status, r.block["outputs"]["changes"]),
                                 ("updated", changed))
                self.assertEqual(self.tenants(), ["globex", "acme"])
                self.assertIn('"environments": { "dev": { "tenants": ["globex", "acme"] } }',
                              self.content())
        text = self.content()
        r, ctx = self.run_skill(environment="dev")
        self.assertEqual((r.status, ctx.files, self.content()), ("unchanged", [], text))

    def test_a_name(self):
        self.put(decl(["acme"]))
        for name in ("a-b", "Acme", "a" * 31, "", "1a", "a_b", "acme,globex", "a.b"):
            self.failed(declare.TENANT_INVALID % name, environment="dev", tenant=name)
            self.failed(declare.TENANT_INVALID % name, environment="dev", tenant=name,
                        remove="yes")
        r, _ = self.run_skill(environment="dev", tenant="a" * 30)
        self.assertEqual(r.status, "updated")

    def test_the_twenty_first(self):
        self.put(decl(["t%d" % i for i in range(19)]))
        r, _ = self.run_skill(environment="dev", tenant="last")
        self.assertEqual((r.status, len(self.tenants())), ("updated", 20))
        self.failed(declare.TENANT_LIMIT % ("more", 21, "dev", 20), environment="dev",
                    tenant="more")
        # One already there, and a removal, are not a twenty-first.
        r, _ = self.run_skill(environment="dev", tenant="last")
        self.assertEqual(r.status, "unchanged")
        r, _ = self.run_skill(environment="dev", tenant="t0", remove="yes")
        self.assertEqual((r.status, len(self.tenants())), ("updated", 19))

    def test_a_tenant_needs_the_project_s_address(self):
        for components in ([TD.WEB], [API], []):
            self.put(TD.decl(components, environments=True))
            self.failed(declare.TENANT_NEEDS_ADDRESS % "acme", environment="dev",
                        tenant="acme")
        self.put(TD.decl([TD.WEB], environments=True))
        self.failed(declare.TENANT_NEEDS_ADDRESS % "acme", environment="dev", tenant="acme",
                    component="web", address="component")
        # Removing one that is not there asks for nothing.
        r, _ = self.run_skill(environment="dev", tenant="acme", remove="yes")
        self.assertEqual(r.status, "unchanged")

    def test_the_environment_is_named(self):
        self.put(decl(["acme"]))
        self.failed(declare.TENANT_NEEDS_ENVIRONMENT, tenant="globex")
        self.failed(declare.TENANT_NEEDS_ENVIRONMENT, tenant="acme", remove="yes")
        self.failed(declare.ENVIRONMENT_VALUE % "prd", environment="prd", tenant="globex")

    def test_remove_only_beside_a_tenant_and_only_as_yes(self):
        self.put(decl(["acme"]))
        self.failed(declare.REMOVE_NEEDS_TENANT, remove="yes")
        self.failed(declare.REMOVE_NEEDS_TENANT, remove="yes", description="Another one")
        # Stage 6.1b: component= alone takes the component out; the last one is refused.
        self.failed(declare.REMOVE_LAST_COMPONENT % "web", remove="yes", component="web")
        for value in ("no", "", "true", "Yes", "YES", "1", "acme"):
            self.failed(declare.REMOVE_VALUE % value, environment="dev", tenant="acme",
                        remove=value)
            self.failed(declare.REMOVE_VALUE % value, environment="dev", tenant="globex",
                        remove=value)
        self.assertEqual(self.tenants(), ["acme"])

    def test_the_project_s_address_stays_while_there_are_tenants(self):
        self.put(decl(["acme"], [API, WEB]))
        for value in ("no", "component"):
            self.failed(declare.ADDRESS_HOLDS_TENANTS % (value, "web", "dev", "dev"),
                        component="web", address=value)
        # Another component's address is not held, and the same value changes nothing.
        r, _ = self.run_skill(component="web", address="project")
        self.assertEqual(r.status, "unchanged")
        r, _ = self.run_skill(component="api", address="no")
        self.assertEqual(r.status, "updated")
        # With the last tenant taken out in the same call, or before, it may go.
        r, _ = self.run_skill(component="web", address="no", environment="dev",
                              tenant="acme", remove="yes")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"],
                         ["components.web", "environments.dev.tenants"])
        self.assertNotIn("tenants", self.content())
        self.assertNotIn("address", self.content())

    def test_a_file_with_bad_tenants_is_not_valid(self):
        for tenants in (["a-b"], [], ["acme", "acme"]):
            d = decl()
            d["environments"]["dev"]["tenants"] = tenants
            self.put(d)
            r = self.failed(environment="dev", tenant="globex")
            self.assertTrue(r.lines[0].startswith(
                "The declaration .aleogr/project.json is not valid: "), r.lines)

    def test_the_arguments_of_the_table(self):
        self.assertIn("tenant", declare.ARGUMENTS)
        self.assertIn("remove", declare.ARGUMENTS)
        path = os.path.join(TD.ROOT, "skills", "project-declare", "SKILL.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        rows = re.findall(r"^\| `([A-Za-z]+)=", text, re.M)
        self.assertEqual(tuple(rows), tuple(declare.ARGUMENTS))


# ---------------------------------------------------------------------------
# The rule of names of the four skills


ACCEPTED = ("demo-dev.example.dev", "demo-web-dev.example.dev", "acme.demo-dev.example.dev",
            "a.demo-dev.example.dev", "a1b2.demo-dev.example.dev",
            "%s.demo-dev.example.dev" % ("t" * 30))
# A tenant's address of another environment of the project: an address of the project
# for a skill that does not know the environment (the record skills), and for an address
# skill only in the GCP project of that environment.
OTHER_ENVIRONMENT = ("acme.demo-hom.example.dev", "acme.demo-prd.example.dev")
# (host, what is wrong): the word address_problem gives.
REFUSED = (
    ("x.acme.demo-dev.example.dev", "domain"),          # three labels
    ("a.b.c.demo-dev.example.dev", "domain"),
    ("demo-dev.acme.example.dev", "domain"),            # the two labels the other way
    ("demo-dev.demo-dev.example.dev", "domain"),        # a first label with a -
    ("a-b.demo-dev.example.dev", "domain"),
    ("%s.demo-dev.example.dev" % ("t" * 31), "domain"),  # 31 characters
    ("acme.demo-dev.example.net", "domain"),
    ("acme.demo-dev.notexample.dev", "domain"),
    ("acme.other-dev.example.dev", "tenant"),            # another project's tenant
    ("acme.demos-dev.example.dev", "tenant"),
    ("acme.demo.example.dev", "tenant"),
    ("acme.globex.example.dev", "tenant"),
    # A tenant hangs under the project's own address only (the review's probes): not
    # under the address of a project whose name begins with this one's, not under a
    # component's address, not under a label that only looks like an environment's.
    ("acme.demo-b-dev.example.dev", "tenant"),
    ("acme.demo-api-dev.example.dev", "tenant"),
    ("acme.demo-web-dev.example.dev", "tenant"),
    ("acme.demo-dev-dev.example.dev", "tenant"),
    ("acme.demo-stg.example.dev", "tenant"),
    ("acme.demo-devx.example.dev", "tenant"),
    ("acme.demo-.example.dev", "domain"),                # no host at all by its form
    ("other-dev.example.dev", "project"),
    ("acme.example.dev", "project"),
    ("demo.example.dev", "project"),
)


class TestComponentRemoval(TD.Folder):
    """Stage 6.1b: `project-declare component=<name> remove=yes` takes the component out
    of the declaration, with four refusals, the declaration unchanged."""

    def components(self):
        return [c["name"] for c in json.loads(self.content()).get("components", [])]

    def test_it_takes_the_component_out(self):
        self.put(decl(["acme"], [API, WEB]))
        r, ctx = self.run_skill(component="api", remove="yes")
        self.assertEqual(r.status, "updated", r.lines)
        self.assertEqual(self.components(), ["web"])
        self.assertEqual(r.block["outputs"]["changes"], ["components.api"])
        self.assertEqual(r.lines[0], "The declaration .aleogr/project.json was updated; "
                                     "these keys changed: components.api.")
        # The tenants and the rest stay as they were.
        self.assertEqual(json.loads(self.content())["environments"],
                         {"dev": {"tenants": ["acme"]}})
        # With other keys of the project, one component per call.
        self.put(decl(None, [API, WEB]))
        r, _ = self.run_skill(component="api", remove="yes", description="Another one")
        self.assertEqual(r.status, "updated")
        self.assertEqual(r.block["outputs"]["changes"], ["repo.description",
                                                         "components.api"])

    def test_the_last_component_is_never_removed(self):
        self.put(decl(None, [WEB]))
        self.failed("`component=web` is the last component of the declaration: it is never "
                    "removed, the declaration keeps one.", component="web", remove="yes")

    def test_the_holder_of_the_project_s_address_while_there_are_tenants(self):
        self.put(decl(["acme"], [API, WEB]))
        self.failed(declare.REMOVE_ADDRESS_HOLDER % ("web", "dev", "dev"), component="web",
                    remove="yes")
        self.assertEqual(self.components(), ["api", "web"])
        # Without tenants it goes.
        self.put(decl(None, [API, WEB]))
        r, _ = self.run_skill(component="web", remove="yes")
        self.assertEqual((r.status, self.components()), ("updated", ["api"]))

    def test_one_not_declared_is_nothing_to_do(self):
        text = self.put(decl(None, [API, WEB]))
        r, ctx = self.run_skill(component="www", remove="yes")
        self.assertEqual(r.status, "unchanged")
        self.assertEqual(r.lines, ["The declaration has no component `www`: nothing to do."])
        self.assertEqual(ctx.files, [])
        self.assertEqual(self.content(), text)

    def test_no_setting_of_a_component_beside_it(self):
        self.put(decl(None, [API, WEB]))
        for k, v in (("stack", "go"), ("path", "api"), ("version", "1.27"),
                     ("database", "no"), ("address", "no"), ("public", "no")):
            r = self.failed(component="api", remove="yes", **{k: v})
            self.assertEqual(r.lines[0], "`remove=yes` takes the component `api` out: give "
                                         "none of its settings with it (`%s`)." % k)
        self.assertEqual(self.components(), ["api", "web"])

    def test_remove_must_be_yes_and_a_tenant_goes_as_before(self):
        self.put(decl(["acme"], [API, WEB]))
        self.failed(declare.REMOVE_VALUE % "no", component="api", remove="no")
        r, _ = self.run_skill(component="api", environment="dev", tenant="acme",
                              remove="yes")
        self.assertEqual(r.status, "updated")
        self.assertEqual(self.components(), ["api", "web"])  # the tenant went, not api
        self.assertEqual(json.loads(self.content())["environments"], {"dev": {}})


class TestEnvironmentRemoval(TD.Folder):
    """Stage 6.1c-2: `project-declare environment=dev remove=yes` takes the environment out
    of the declaration, and of every component what it has in an environment; `cloud`
    stays. Nothing else is given beside the two."""

    LAST = ("Nothing is removed in the cloud by this: /aleogr:project-apply confirm=yes "
            "proposes the change, and after the merge shows what it would remove.")
    DB = dict(TD.WEB, name="api", path="api", database=True, address="component",
              public=True)
    JOB = dict(TD.WEB, name="job", path="job")

    def tail(self, r):
        """The answer's lines after the file's block."""
        return r.lines[r.lines.index("```") + 1:]

    def test_it_takes_the_environment_out(self):
        d = decl(["globex", "acme"], [self.DB, self.JOB, WEB])
        d["cloud"]["root"] = "tst"
        d["notes"] = "a note"
        self.put(d)
        r, ctx = self.run_skill(environment="dev", remove="yes")
        self.assertEqual(r.status, "updated", r.lines)
        changed = ["components.api", "components.web", "environments.dev"]
        self.assertEqual(r.block["outputs"]["changes"], changed)
        self.assertEqual(r.lines[0], "The declaration .aleogr/project.json was updated; "
                                     "these keys changed: %s." % ", ".join(changed))
        after = json.loads(self.content())
        self.assertNotIn("environments", after)
        self.assertEqual(after["cloud"], {"provider": "gcp", "region": "us-central1",
                                          "root": "tst"})
        self.assertEqual(after["components"],
                         [dict(TD.WEB, name="api", path="api"), self.JOB, TD.WEB])
        self.assertEqual(after["notes"], "a note")
        self.assertEqual(after["repo"], d["repo"])
        self.assertEqual(r.block["outputs"]["declaration"], after)
        self.assertEqual(len(ctx.files), 1)
        self.assertEqual(self.tail(r), [
            "",
            "The environment `dev` left the declaration, with its tenants: `globex`, "
            "`acme`.",
            "The component `api` lost `database`, `address`, `public`.",
            "The component `web` lost `address`.",
            "",
            self.LAST])
        # The result is a declaration the rules accept, and the plan's reader too.
        PP.check_declaration(after, "1.26")
        self.assertIn('  "cloud": { "provider": "gcp", "region": "us-central1", '
                      '"root": "tst" },\n  "notes"', self.content())

    def test_an_environment_with_nothing_in_it(self):
        self.put(TD.decl([TD.WEB], environments=True))
        r, _ = self.run_skill(environment="dev", remove="yes")
        self.assertEqual((r.status, r.block["outputs"]["changes"]),
                         ("updated", ["environments.dev"]))
        self.assertEqual(self.tail(r), ["", "The environment `dev` left the declaration.",
                                        "", self.LAST])
        self.assertTrue(self.content().endswith(
            '  "cloud": { "provider": "gcp", "region": "us-central1" }\n}\n'))

    def test_one_not_declared_is_nothing_to_do(self):
        line = "The declaration has no environment `dev`: nothing to do."
        self.assertEqual(declare.REMOVE_ENVIRONMENT_NOT_DECLARED % "dev", line)
        first = TD.decl([TD.WEB])
        # A second time: the declaration the first removal left, `cloud` without
        # `environments`.
        second = TD.decl([TD.WEB], cloud={"provider": "gcp", "region": "us-central1"})
        # A project name too short for an environment asks for nothing here.
        short = TD.decl([TD.WEB], name="ab")
        for d in (first, second, short):
            text = self.put(d)
            r, ctx = self.run_skill(environment="dev", remove="yes")
            self.assertEqual((r.status, r.lines), ("unchanged", [line]))
            self.assertEqual(r.block["outputs"]["changes"], [])
            self.assertEqual(ctx.files, [])
            self.assertEqual(self.content(), text)

    def test_no_other_argument_beside_the_two(self):
        self.put(decl(["acme"], [self.DB, WEB]))
        for k, v in (("description", "Another one"), ("cloudRoot", "tst"), ("notes", "n"),
                     ("topics", "more"), ("visibility", "private"), ("wiki", "true"),
                     ("name", "demo"), ("owner", "example-org"), ("repoName", "demo")):
            with self.subTest(argument=k):
                self.failed("`remove=yes` takes the environment `dev` out: give no other "
                            "argument with it (`%s`)." % k,
                            environment="dev", remove="yes", **{k: v})
        self.failed("`remove=yes` takes the environment `dev` out: give no other argument "
                    "with it (`notes`, `cloudRoot`).",
                    environment="dev", remove="yes", notes="n", cloudRoot="tst")
        # A component's setting has its own sentence first, and nothing is written.
        r = self.failed(environment="dev", remove="yes", public="no")
        self.assertEqual(r.lines[0], declare.DESCRIBE_COMPONENT % "`public`")
        # Beside a tenant or a component it is their removal, as before.
        r, _ = self.run_skill(environment="dev", remove="yes", tenant="acme")
        self.assertEqual(r.block["outputs"]["changes"], ["environments.dev.tenants"])
        r, _ = self.run_skill(environment="dev", remove="yes", component="api")
        self.assertEqual(r.block["outputs"]["changes"], ["components.api"])
        self.assertIn("environments", json.loads(self.content()))

    def test_remove_must_be_yes_and_the_environment_dev(self):
        self.put(decl(["acme"]))
        for value in ("no", "", "true", "Yes", "YES", "1", "dev"):
            self.failed(declare.REMOVE_VALUE % value, environment="dev", remove=value)
        self.failed(declare.ENVIRONMENT_VALUE % "prd", environment="prd", remove="yes")
        self.failed(declare.REMOVE_NEEDS_TENANT, remove="yes")

    def test_no_declaration_at_all(self):
        r = self.failed(environment="dev", remove="yes")
        self.assertEqual(r.lines, ["These required arguments are missing: `name`, `owner`, "
                                   "`description`."])
        self.assertFalse(os.path.exists(TD.PATH))

    def test_the_three_uses_of_remove(self):
        self.assertEqual(
            declare.REMOVE_NEEDS_TENANT,
            "`remove` given without `tenant`, `component` or `environment`: it takes a "
            "tenant out of an environment (`environment=dev tenant=<name>`), a component "
            "out of the declaration (`component=<name>`) or the environment out of it "
            "(`environment=dev`), one per call, and nothing else is removed by "
            "project-declare.")
        self.assertEqual(declare.REMOVE_ENVIRONMENT_LINE, self.LAST)

    def test_declared_again_it_comes_back_empty(self):
        self.put(decl(["acme"], [self.DB, WEB]))
        self.run_skill(environment="dev", remove="yes")
        r, _ = self.run_skill(environment="dev")
        self.assertEqual((r.status, r.block["outputs"]["changes"]),
                         ("updated", ["environments.dev"]))
        after = json.loads(self.content())
        self.assertEqual(after["environments"], {"dev": {}})
        self.assertEqual(after["components"], [dict(TD.WEB, name="api", path="api"), TD.WEB])


class TestTheRuleOfNames(unittest.TestCase):
    def test_the_shared_rule(self):
        for host in ACCEPTED + OTHER_ENVIRONMENT:
            self.assertIsNone(common.address_problem(host, "demo", "example.dev"), host)
        for host, wrong in REFUSED:
            if re.fullmatch(common.HOST_RE, host):  # the skills check the form first
                self.assertEqual(common.address_problem(host, "demo", "example.dev"),
                                 wrong, host)
        # With the environment known, a tenant's address is of that one only.
        for host in OTHER_ENVIRONMENT:
            self.assertEqual(common.address_problem(host, "demo", "example.dev", "dev"),
                             "tenant", host)
        self.assertIsNone(common.address_problem("acme.demo-hom.example.dev", "demo",
                                                 "example.dev", "hom"))
        for host in ACCEPTED:
            self.assertIsNone(common.address_problem(host, "demo", "example.dev", "dev"),
                              host)
        # The projects `demo` and `demo-b`: neither writes a tenant's address of the other.
        self.assertIsNone(common.address_problem("acme.demo-b-dev.example.dev", "demo-b",
                                                 "example.dev"))
        self.assertEqual(common.address_problem("acme.demo-dev.example.dev", "demo-b",
                                                "example.dev"), "tenant")
        # The projects `a` and `a-b`: a tenant of one is not an address of the other.
        self.assertEqual(common.address_problem("acme.a-dev.example.dev", "a-b",
                                                "example.dev"), "tenant")
        self.assertIsNone(common.address_problem("acme.a-b-dev.example.dev", "a-b",
                                                 "example.dev"))

    def address_args(self, host, service="demo-web"):
        return {"projectId": P, "region": "us-central1", "project": "demo",
                "domain": "example.dev", "addresses": "%s=%s" % (host, service)}

    def test_the_address_skills(self):
        sentences = {
            "domain": address_describe.HOST_DOMAIN % (1, "example.dev", "demo", "example.dev"),
            "project": address_describe.HOST_PROJECT % (1, "demo"),
            "tenant": address_describe.HOST_TENANT % (1, "example.dev", "demo-dev")}
        self.assertEqual(
            sentences["tenant"],
            "address 1 has a host of two labels under example.dev whose second label is "
            "not the project's own address, demo-dev.")
        for skill in (address_describe, address_setup):
            for host in ACCEPTED:
                with self.subTest(skill=skill.ACTION, host=host):
                    problems = skill.validate(self.address_args(host))[0]
                    self.assertEqual(problems, [])
            for host, wrong in REFUSED:
                with self.subTest(skill=skill.ACTION, host=host):
                    problems = skill.validate(self.address_args(host))[0]
                    if not re.fullmatch(common.HOST_RE, host):
                        self.assertEqual(problems, [address_describe.HOST_FORM % 1])
                    else:
                        self.assertEqual(problems, [sentences[wrong]])
            # P is the GCP project of dev: a tenant's address of hom or prd is not its.
            for host in OTHER_ENVIRONMENT:
                with self.subTest(skill=skill.ACTION, host=host):
                    self.assertEqual(skill.validate(self.address_args(host))[0],
                                     [sentences["tenant"]])
            hom = dict(self.address_args("acme.demo-hom.example.dev"),
                       projectId="aleogr-hom-demo-0a1b")
            self.assertEqual(skill.validate(hom)[0], [])
            self.assertEqual(
                skill.validate(dict(hom, addresses="acme.demo-dev.example.dev=demo-web"))[0],
                [address_describe.HOST_TENANT % (1, "example.dev", "demo-hom")])
            # A GCP project that names no environment of the project (a read of another
            # place, by hand): any of the three, and the create's guard refuses the write.
            for other in ("demo-project-1", "aleogr-dev-other-ab12"):
                args = dict(self.address_args("acme.demo-hom.example.dev"), projectId=other)
                self.assertEqual(skill.validate(args)[0], [])
                args["addresses"] = "acme.demo-b-dev.example.dev=demo-web"
                self.assertEqual(skill.validate(args)[0], [
                    address_describe.HOST_TENANT % (1, "example.dev",
                                                    "demo-dev, demo-hom or demo-prd")])
            for host in ("Acme.demo-dev.example.dev", "acme.Demo-dev.example.dev",
                         "ACME.DEMO-DEV.EXAMPLE.DEV", "1acme.demo-dev.example.dev",
                         "a_b.demo-dev.example.dev", "*.demo-dev.example.dev"):
                with self.subTest(skill=skill.ACTION, host=host):
                    problems = skill.validate(self.address_args(host))[0]
                    self.assertEqual(problems, [address_describe.HOST_FORM % 1])
            # A tenant's address reaches a service of its own project only.
            problems = skill.validate(self.address_args("acme.demo-dev.example.dev",
                                                        "other-web"))[0]
            self.assertEqual(problems, [address_describe.SERVICE_PROJECT % (1, "demo")])

    def test_the_record_skills(self):
        base = {"projectId": "demo-shared-1", "secret": "cloudflare-dns",
                "domain": "example.dev", "project": "demo"}
        words = {"domain": "each host must be one label under example.dev",
                 "project": "each host must begin with demo-",
                 "tenant": "a host of two labels under example.dev must have the project's "
                           "own address as its second label, demo-dev, demo-hom or "
                           "demo-prd."}
        for skill in (record_describe, record_add):
            for host in ACCEPTED + OTHER_ENVIRONMENT:
                with self.subTest(skill=skill.ACTION, host=host):
                    self.assertIsNone(skill.validate(dict(base, hosts=host)))
            self.assertIsNone(skill.validate(dict(base, hosts=",".join(ACCEPTED))))
            for host, wrong in REFUSED:
                with self.subTest(skill=skill.ACTION, host=host):
                    sentence = skill.validate(dict(base, hosts=host))
                    self.assertTrue(sentence.startswith("hosts is not valid: "), sentence)
                    if not re.fullmatch(common.HOST_RE, host):
                        self.assertIn("name in lower case", sentence)
                        continue
                    self.assertIn(words[wrong], sentence)
                    sentence = skill.validate(dict(
                        base, hosts="demo-dev.example.dev,%s" % host))
                    self.assertIn(words[wrong], sentence)
            for host in ("Acme.demo-dev.example.dev", "acme.Demo-dev.example.dev",
                         "1acme.demo-dev.example.dev", "a_b.demo-dev.example.dev"):
                with self.subTest(skill=skill.ACTION, host=host):
                    self.assertIn("name in lower case", skill.validate(dict(base, hosts=host)))


# ---------------------------------------------------------------------------
# The guards of the two writes


TENANT_HOST = "acme.demo-dev.example.dev"
TENANT_BODY = ('{"type":"CNAME","name":"acme.demo-dev.example.dev",'
               '"content":"ghs.googlehosted.com","proxied":false,"ttl":1,'
               '"comment":"aleogr:demo"}')
TENANT_POST = ["curl", "--disable", "--silent", "--show-error", "--max-time", "30", "--config",
               "-", "--request", "POST", "--header", "Content-Type: application/json",
               "--data", TENANT_BODY, RECORDS]
TENANT_CREATE = ["gcloud", "beta", "run", "domain-mappings", "create", "--service=demo-web",
                 "--domain=acme.demo-dev.example.dev", "--region=us-central1",
                 "--project=aleogr-dev-demo-ab12"]


def create(project_id, host, service):
    return ["gcloud", "beta", "run", "domain-mappings", "create", "--service=" + service,
            "--domain=" + host, "--region=us-central1", "--project=" + project_id]


class TestGuards(unittest.TestCase):
    def test_the_rule_of_the_labels(self):
        yes = (("demo-dev.example.dev", "demo"), ("demo-web-dev.example.dev", "demo"),
               ("acme.demo-dev.example.dev", "demo"), ("a.a-b-dev.example.dev", "a-b"),
               ("%s.demo-dev.example.dev" % ("t" * 30), "demo"),
               # What stage 5a accepted stays: any depth after a first label with a -.
               ("demo-dev.sub.example.dev", "demo"), ("demo-dev.example.net", "demo"),
               # A tenant of any of the project's three environments.
               ("acme.demo-hom.example.dev", "demo"), ("acme.demo-prd.example.dev", "demo"),
               ("acme.a-b-dev.example.dev", "a-b"),
               # Not the guards' to know, in a name of one label: the component `b` of
               # `a`, or the project `a-b`.
               ("a-b-dev.example.dev", "a"))
        no = (("acme.other-dev.example.dev", "demo"), ("acme.demos-dev.example.dev", "demo"),
              ("acme.demo.example.dev", "demo"), ("acme.example.dev", "demo"),
              ("acme.a-dev.example.dev", "a-b"), ("acme.a-bc-dev.example.dev", "a-b"),
              # A tenant hangs under the project's own address, <project>-<environment>,
              # and under nothing else that begins with <project>- (the review's probes):
              # the tenant of the project `demo-b`, a tenant under a component's address.
              ("acme.a-b-dev.example.dev", "a"), ("acme.demo-b-dev.example.dev", "demo"),
              ("acme.demo-api-dev.example.dev", "demo"),
              ("acme.demo-web-dev.example.dev", "demo"),
              ("acme.demo-dev-dev.example.dev", "demo"), ("acme.demo-stg.example.dev", "demo"),
              ("acme.demo-devx.example.dev", "demo"), ("acme.demo-.example.dev", "demo"),
              ("acme.demo-dev", "dem"), ("acme.demo-dev.example.dev", "demo-b"),
              ("other-dev.example.dev", "demo"), ("demo.example.dev", "demo"),
              ("demodev.example.dev", "demo"), ("www.example.dev", "demo"),
              # A first label that is no tenant's name and has no -.
              ("%s.demo-dev.example.dev" % ("t" * 31), "demo"),
              ("acme", "demo"), ("acme.demo-", "dem"),
              # A first label with a - is held to the project, whatever comes after it.
              ("other-x.demo-dev.example.dev", "demo"), ("a-b.demo-dev.example.dev", "demo"))
        for host, project in yes:
            self.assertTrue(common.host_names_project(host, project), (host, project))
        for host, project in no:
            self.assertFalse(common.host_names_project(host, project), (host, project))
        # With the environment (the mapping's guard knows it from the GCP project's id).
        for host, environment, said in (
                ("acme.demo-dev.example.dev", "dev", True),
                ("acme.demo-hom.example.dev", "dev", False),
                ("acme.demo-prd.example.dev", "dev", False),
                ("acme.demo-hom.example.dev", "hom", True),
                ("acme.demo-dev.example.dev", "prd", False),
                ("acme.demo-b-dev.example.dev", "dev", False),
                # A first label with a - is not a tenant's: as stage 5a accepted it.
                ("demo-hom.example.dev", "dev", True), ("demo-web-dev.example.dev", "hom", True)):
            self.assertEqual(common.host_names_project(host, "demo", environment), said,
                             (host, environment))
        self.assertEqual(common.own_addresses("demo"), ("demo-dev", "demo-hom", "demo-prd"))
        self.assertEqual(common.own_addresses("demo", "hom"), ("demo-hom",))
        self.assertEqual(common.own_addresses_text("demo"), "demo-dev, demo-hom or demo-prd")
        self.assertEqual(common.own_addresses_text("demo", "dev"), "demo-dev")
        self.assertEqual(common.environment_of("aleogr-dev-demo-ab12", "demo"), "dev")
        self.assertEqual(common.environment_of("aleogr-hom-a-b-ab12", "a-b"), "hom")
        for project_id, project in (("aleogr-dev-demo-ab12", "dem"), ("demo-project-1", "demo"),
                                    ("aleogr-dev-demo-b-ab12", "demo"), (None, "demo"),
                                    ("aleogr-shared-ab12", "shared"),
                                    ("aleogr-dev-demo-ab12\n", "demo")):
            self.assertIsNone(common.environment_of(project_id, project), project_id)

    def test_no_two_projects_derive_the_same_tenant_address(self):
        """`<project>-<environment>` gives its project in one way only (an environment is
        three letters after the last `-`), also for a project whose own name ends in
        `-dev`: so a tenant's address that one project's guard accepts is accepted by no
        other project's. (In a name of one label the projects `a` and `a-dev` still meet,
        `a-dev-dev` being the component `dev` of one and the own address of the other:
        the collision stage 5a recorded, DESIGN 6.1.)"""
        projects = ("a", "a-dev", "a-dev-dev", "a-b", "a-b-dev", "a-hom", "ab", "dev",
                    "demo", "demo-b", "demo-api", "demo-prd")
        for p in projects:
            self.assertIsNotNone(re.fullmatch(common._PROJECT_NAME, p), p)
        owners = {}
        for p in projects:
            for label in common.own_addresses(p):
                owners.setdefault(label, []).append(p)
        self.assertEqual([x for x in owners.values() if len(x) > 1], [])
        for label, (owner,) in owners.items():
            host = "acme.%s.example.dev" % label
            self.assertEqual([p for p in projects if common.host_names_project(host, p)],
                             [owner], host)
            self.assertEqual([p for p in projects
                              if common.address_problem(host, p, "example.dev") is None],
                             [owner], host)
        self.assertTrue(common.host_names_project("a-dev-dev.example.dev", "a"))
        self.assertTrue(common.host_names_project("a-dev-dev.example.dev", "a-dev"))

    # The record

    def test_the_record_of_a_tenant_is_the_same_exact_record(self):
        self.assertEqual(common.record_body(TENANT_HOST, "demo"), TENANT_BODY)
        self.assertIsNone(common.record_body_refusal(TENANT_BODY))
        self.assertEqual(TENANT_POST[1:-2], list(common.CURL_POST))
        self.assertEqual(len(TENANT_POST), 15)
        self.assertIsNone(common.write_refusal("cloudflare_record-add", TENANT_POST,
                                               plugin=DNS, bearer=key()))
        self.assertIsNotNone(common.write_refusal("cloudflare_record-add", TENANT_POST,
                                                  plugin=DNS))
        for plugin in [None] + OTHERS:
            self.assertIsNotNone(common.write_refusal("cloudflare_record-add", TENANT_POST,
                                                      plugin=plugin, bearer=key()))
        argv = record_add.create_command(ZONE, TENANT_HOST, "demo")
        self.assertEqual([getattr(a, "value", a) for a in argv], TENANT_POST)
        self.assertNotIn(ZONE, common.show_command(argv))

    def test_a_project_never_writes_the_record_of_another_project_s_tenant(self):
        for host, project in (("acme.other-dev.example.dev", "demo"),
                              ("acme.a-dev.example.dev", "a-b"),
                              ("acme.demos-dev.example.dev", "demo"),
                              ("acme.demo.example.dev", "demo"),
                              ("acme.example.dev", "demo"),
                              # The review's probes: the tenant of `demo-b`, a tenant
                              # under a component's address.
                              ("acme.demo-b-dev.example.dev", "demo"),
                              ("acme.demo-api-dev.example.dev", "demo"),
                              ("acme.a-b-dev.example.dev", "a"),
                              ("acme.demo-stg.example.dev", "demo"),
                              ("%s.demo-dev.example.dev" % ("t" * 31), "demo"),
                              ("a-b.demo-dev.example.dev", "demo")):
            with self.subTest(host=host, project=project):
                data = common.record_body(host, project)
                self.assertEqual(common.record_body_refusal(data),
                                 "the record's name is not an address of the project of its "
                                 "comment")
                self.assertIsNotNone(common.write_refusal(
                    "cloudflare_record-add", TENANT_POST[:-2] + [data, RECORDS], plugin=DNS,
                    bearer=key()))

    def test_upper_case_is_no_host(self):
        for host in ("Acme.demo-dev.example.dev", "acme.Demo-dev.example.dev",
                     "ACME.demo-dev.example.dev"):
            data = common.record_body(host, "demo")
            self.assertEqual(common.record_body_refusal(data), "the record's name is not a host")
            self.assertIsNotNone(common.write_refusal("gcp_address-setup",
                                                      create(P, host, "demo-web")))

    def test_what_the_record_s_guard_cannot_know(self):
        """The body carries no domain: a name three labels deep whose first two are a
        tenant's and a project's passes the guard; the skills' validate refuses it."""
        host = "acme.demo-dev.sub.example.dev"
        self.assertIsNone(common.record_body_refusal(common.record_body(host, "demo")))
        self.assertIsNone(common.write_refusal("gcp_address-setup",
                                               create(P, host, "demo-web")))
        base = {"projectId": "demo-shared-1", "secret": "cloudflare-dns",
                "domain": "example.dev", "project": "demo"}
        self.assertIn("one label under example.dev",
                      record_add.validate(dict(base, hosts=host, mode="apply")))
        self.assertEqual(address_setup.validate({
            "projectId": P, "region": "us-central1", "project": "demo",
            "domain": "example.dev", "addresses": "%s=demo-web" % host, "mode": "apply"})[0],
            [address_describe.HOST_DOMAIN % (1, "example.dev", "demo", "example.dev")])

    # The mapping

    def test_the_mapping_of_a_tenant_is_the_same_exact_create(self):
        self.assertEqual(" ".join(TENANT_CREATE),
                         "gcloud beta run domain-mappings create --service=demo-web "
                         "--domain=acme.demo-dev.example.dev --region=us-central1 "
                         "--project=aleogr-dev-demo-ab12")
        self.assertIsNone(common.write_refusal("gcp_address-setup", TENANT_CREATE))
        self.assertIsNone(common.write_refusal("gcp_address-setup", TENANT_CREATE,
                                               plugin=CLOUD))
        self.assertEqual(address_setup.create_command(P, "us-central1", TENANT_HOST,
                                                      "demo-web"), TENANT_CREATE)
        for extra in (["--quiet"], ["--async"], ["--force-override"]):
            self.assertIsNotNone(common.write_refusal("gcp_address-setup",
                                                      TENANT_CREATE + extra))
        self.assertIsNotNone(common.write_refusal("gcp_address-describe", TENANT_CREATE))

    def test_the_mapping_s_project_is_the_one_of_the_gcp_project(self):
        allowed = (
            (P, "acme.demo-dev.example.dev", "demo-web"),
            ("aleogr-hom-demo-0a1b", "acme.demo-hom.example.dev", "demo-web"),
            ("aleogr-dev-a-b-ab12", "acme.a-b-dev.example.dev", "a-b-web"),
            ("aleogr-dev-a-ab12", "acme.a-dev.example.dev", "a-webby"),
            ("aleogr-prd-demo-0a1b", "acme.demo-prd.example.dev", "demo-web"),
            # Not the guard's to know, in a name of one label (the names of `a` and
            # `a-b`, DESIGN 6.1).
            ("aleogr-dev-a-ab12", "a-b-dev.example.dev", "a-webby"),
        )
        for case in allowed:
            with self.subTest(allowed=case):
                self.assertIsNone(common.write_refusal("gcp_address-setup", create(*case)))
        refused = (
            # Another project's tenant address, by the second label.
            (P, "acme.other-dev.example.dev", "demo-web"),
            (P, "acme.demos-dev.example.dev", "demo-web"),
            (P, "acme.demo.example.dev", "demo-web"),
            (P, "acme.example.dev", "demo-web"),
            ("aleogr-dev-a-b-ab12", "acme.a-dev.example.dev", "a-b-web"),
            ("aleogr-dev-a-b-ab12", "acme.a-bc-dev.example.dev", "a-b-web"),
            # The review's probes: the tenant `acme` of the project `demo-b`, a tenant
            # under a component's address, a tenant of hom in the GCP project of dev.
            (P, "acme.demo-b-dev.example.dev", "demo-web"),
            (P, "acme.demo-api-dev.example.dev", "demo-web"),
            (P, "acme.demo-web-dev.example.dev", "demo-web"),
            (P, "acme.demo-hom.example.dev", "demo-web"),
            (P, "acme.demo-prd.example.dev", "demo-web"),
            ("aleogr-hom-demo-0a1b", "acme.demo-dev.example.dev", "demo-web"),
            ("aleogr-dev-a-ab12", "acme.a-b-dev.example.dev", "a-webby"),
            (P, "acme.demo-stg.example.dev", "demo-web"),
            # A first label that is neither the project's nor a tenant's name.
            (P, "%s.demo-dev.example.dev" % ("t" * 31), "demo-web"),
            (P, "other-x.demo-dev.example.dev", "demo-web"),
            # The service is still the project's, and the GCP project a project's.
            (P, "acme.demo-dev.example.dev", "other-web"),
            ("aleogr-shared-ab12", "acme.shared-dev.example.dev", "shared-web"),
            ("demo-project-1", "acme.demo-dev.example.dev", "demo-web"),
        )
        for case in refused:
            with self.subTest(refused=case):
                self.assertIsNotNone(common.write_refusal("gcp_address-setup", create(*case)))
                self.assertIsNotNone(common._address_check(create(*case)[1:]))


# ---------------------------------------------------------------------------
# The read of a zone's records by a project's comment


BY_COMMENT = GET + [RECORDS + "?comment.exact=aleogr:demo&per_page=100"]


class TestRecordsOfAProject(unittest.TestCase):
    def test_the_golden_command(self):
        self.assertEqual(
            " ".join(BY_COMMENT),
            "curl --disable --silent --show-error --max-time 30 --config - --request GET "
            "https://api.cloudflare.com/client/v4/zones/0123456789abcdef0123456789abcdef/"
            "dns_records?comment.exact=aleogr:demo&per_page=100")
        self.assertEqual(common.records_of_url(ZONE, "demo"), BY_COMMENT[-1])
        self.assertEqual(BY_COMMENT[1:-1], list(common.CURL_GET))
        self.assertEqual(common.RECORDS_PER_PAGE, 100)
        self.assertIsNone(common.read_refusal(BY_COMMENT, DNS))
        self.assertTrue(common.is_read(BY_COMMENT, DNS))
        for project in ("a", "a-b", "p" + "r" * 13, "my-app2"):
            self.assertIsNone(common.read_refusal(
                GET + [common.records_of_url(ZONE, project)], DNS), project)

    def test_only_the_dns_command_and_only_with_the_key(self):
        self.assertIsNone(common.read_use_refusal(BY_COMMENT, DNS, key()))
        self.assertEqual(common.read_use_refusal(BY_COMMENT, DNS),
                         "curl without the key on its standard input")
        for plugin in [None, "", "no-such-plugin"] + OTHERS:
            self.assertEqual(common.read_refusal(BY_COMMENT, plugin),
                             "curl is not a provider command")
            self.assertIsNotNone(common.read_use_refusal(BY_COMMENT, plugin, key()))
        self.assertEqual(len(OTHERS), 6)

    def test_it_is_never_a_write(self):
        for skill in sorted(common.WRITE_SHAPES) + ["cloudflare_record-describe",
                                                    "cloudflare_record-list"]:
            for plugin in [None] + plugin_commands():
                self.assertIsNotNone(common.write_refusal(skill, BY_COMMENT, plugin=plugin,
                                                          bearer=key()), (skill, plugin))

    def test_the_url_is_matched_in_full(self):
        def url(u):
            return GET + [u]
        q = RECORDS + "?comment.exact=aleogr:demo&per_page=100"
        refused = [
            # Another comment prefix, or none.
            url(RECORDS + "?comment.exact=other:demo&per_page=100"),
            url(RECORDS + "?comment.exact=demo&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr-demo&per_page=100"),
            url(RECORDS + "?comment.exact=Aleogr:demo&per_page=100"),
            url(RECORDS + "?comment.exact=xaleogr:demo&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:&per_page=100"),
            url(RECORDS + "?comment.exact=&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr%3Ademo&per_page=100"),
            # A project that is not a project's name.
            url(RECORDS + "?comment.exact=aleogr:Demo&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:demo-&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:1demo&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:%s&per_page=100" % ("d" * 15)),
            url(RECORDS + "?comment.exact=aleogr:demo*&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:demo%2A&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:demo,other&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:demo other&per_page=100"),
            # Another way to filter by comment.
            url(RECORDS + "?comment=aleogr:demo&per_page=100"),
            url(RECORDS + "?comment.contains=aleogr:demo&per_page=100"),
            url(RECORDS + "?comment.startswith=aleogr:&per_page=100"),
            url(RECORDS + "?comment.present=true&per_page=100"),
            url(RECORDS + "?commentXexact=aleogr:demo&per_page=100"),
            # An extra parameter, before, between or after.
            url(q + "&page=2"), url(q + "&type=CNAME"), url(q + "&match=any"),
            url(q + "&name=demo-dev.example.dev"), url(q + "&comment.exact=aleogr:other"),
            url(q + "&"), url(q + "#x"), url(q + "%00"), url(q + " --output x"),
            url(q + "\n"), url(q + "\n--output x"),
            url(RECORDS + "?page=1&comment.exact=aleogr:demo&per_page=100"),
            url(RECORDS + "?comment.exact=aleogr:demo&match=any&per_page=100"),
            url(RECORDS + "?per_page=100&comment.exact=aleogr:demo"),
            # A missing per_page, or another one.
            url(RECORDS + "?comment.exact=aleogr:demo"),
            url(RECORDS + "?comment.exact=aleogr:demo&per_page="),
            url(RECORDS + "?comment.exact=aleogr:demo&per_page=50"),
            url(RECORDS + "?comment.exact=aleogr:demo&per_page=1000"),
            url(RECORDS + "?comment.exact=aleogr:demo&per_page=5000000"),
            url(RECORDS + "?comment.exact=aleogr:demo&perXpage=100"),
            # No filter at all: every record of the zone.
            url(RECORDS), url(RECORDS + "?per_page=100"), url(RECORDS + "?"),
            # Another host, scheme, zone form or path.
            url(q.replace("api.cloudflare.com", "api.cloudflare.com.example.dev")),
            url(q.replace("api.cloudflare.com", "example.dev")),
            url(q.replace("api.cloudflare.com", "apiXcloudflare.com")),
            url(q.replace("https://", "http://")),
            url(q.replace("https://", "https://user@")),
            url(q.replace(ZONE, ZONE[:-1])), url(q.replace(ZONE, ZONE + "0")),
            url(q.replace(ZONE, ZONE.upper())), url(q.replace(ZONE, "g" * 32)),
            url(q.replace("/zones/", "/accounts/")),
            url(q.replace("/dns_records?", "/dns_records/?")),
            url(q.replace("/dns_records?", "/dns_records/export?")),
            url(q.replace("/dns_records?", "/dns_records/abc?")),
            url(q.replace("/dns_records?", "/../x/dns_records?")),
            url(q.replace("/client/v4", "/client/v5")),
            # The arguments before the URL, exactly.
            BY_COMMENT[1:], BY_COMMENT + ["x"], BY_COMMENT + ["--output", "x"],
            BY_COMMENT[:-1] + ["--output", "x", BY_COMMENT[-1]],
            ["curl"] + BY_COMMENT[2:], BY_COMMENT[:9] + ["POST", BY_COMMENT[-1]],
            BY_COMMENT[:9] + ["DELETE", BY_COMMENT[-1]], BY_COMMENT[:8] + [BY_COMMENT[-1]],
            BY_COMMENT[:4] + ["--max-time", "300"] + BY_COMMENT[6:],
            BY_COMMENT[:-1] + ["--header", "X: y", BY_COMMENT[-1]],
        ]
        for cmd in refused:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(common.read_refusal(cmd, DNS))
                self.assertIsNotNone(common.read_use_refusal(cmd, DNS, key()))

    def test_the_key_is_in_no_argument_and_in_no_shown_line(self):
        ctx = common.Context(DNS, os.path.join(TD.ROOT, "..", DNS), "cloudflare_record-list",
                             record_describe, "plan", {})
        calls = []

        def execute(argv, timeout=None, **kw):
            calls.append((list(argv), kw))
            return common.Completed(0, '{"success":true,"echo":"%s"}' % KEY, "")
        ctx.execute = execute
        k = key()
        done = ctx.read(BY_COMMENT, bearer=k)
        self.assertEqual(calls, [(BY_COMMENT, {"bearer": k})])
        self.assertNotIn(KEY, done.out)
        self.assertNotIn(KEY, " ".join(BY_COMMENT))
        self.assertNotIn(KEY, common.show_command(BY_COMMENT))
        with self.assertRaises(common.ReadRefused):
            ctx.read(BY_COMMENT)
        with self.assertRaises(common.ReadRefused):
            ctx.read(GET + [RECORDS + "?comment.exact=aleogr:demo"], bearer=k)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
