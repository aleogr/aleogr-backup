"""Unit tests of project-plan's mode `environment out` (stage 6.1c-2): a declaration with
`cloud` and no `environments`. The plan reads what is left of the environment dev (its
GCP project, by the labels, and the repository's CI secrets) and, when something is,
proposes its removal under one name, `env:dev`, the database apart.

gather() is given test_project_plan's caller, which answers each invocation from canned
result objects. The scenarios project-plan-environment-out-* cover the rest, in the
direct mode.
"""

import copy
import json
import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import aleogr_common as common, load_skill  # noqa: E402
import test_project_plan as base  # noqa: E402

skill = base.skill
res = base.res
PID = base.PID
SHARED = base.SHARED
WEB, API = base.WEB, {"name": "api", "stack": "go", "path": "services/api",
                      "version": "1.27"}
NAMES = list(common.CI_SECRET_NAMES)
OLD = "demo-dev.aleogr.dev"
TENANT = "acme.demo-dev.aleogr.dev"
ROW = ("environment dev", "taken out", "remove")
SERVICES = ",".join(base.SERVICES + ["sqladmin.googleapis.com"])
THIRTY = "Google keeps a deleted GCP project for 30 days."


def out_decl(components=None, **extra):
    """What project-declare environment=dev remove=yes leaves: `cloud`, no
    `environments`, each component with its four keys."""
    d = base.decl([WEB] if components is None else components, **extra)
    d["cloud"] = {"provider": "gcp", "region": "us-central1"}
    return d


def with_environment(components=None, tenants=None):
    """The repository's copy before the merge: the same project with its environment."""
    d = base.decl(components or [dict(WEB, address="project", public=True)],
                  environments=True)
    if tenants:
        d["environments"]["dev"]["tenants"] = list(tenants)
    return d


def projects(found=True, shared=True, sql=True, project_id=PID):
    """gcp_environment-describe: the GCP project of dev by its labels, and the shared
    project."""
    def answer(args):
        if args.get("platform") == "shared":
            if not shared:
                return res(exists=False, projectId=None, enabledServices=[])
            return res(exists=True, projectId=SHARED, billingLinked=True,
                       enabledServices=["sqladmin.googleapis.com"] if sql else [])
        if args == {"project": "demo", "environment": "hom"}:
            # Stage 6.3c: the one read of hom, not declared, after dev's: not found.
            return res(exists=False, projectId=None, billingLinked=False,
                       enabledServices=[], labels={})
        assert args == {"project": "demo", "environment": "dev"}, args
        if not found:
            return res(exists=False, projectId=None, billingLinked=False,
                       enabledServices=[], labels={})
        return res(exists=True, billingLinked=True, projectId=project_id,
                   enabledServices=list(base.SERVICES))
    return answer


def checked(state="removable", findings=(), shared_roles=False):
    """gcp_environment-remove's answer in mode=plan."""
    def answer(args):
        assert args["mode"] == "plan", args
        status = {"removable": "would-remove", "blocked": "blocked"}.get(state, "unchanged")
        return res(status, projectId=args["projectId"], state=state,
                   findings=list(findings), sharedRoles=shared_roles)
    return answer


def secrets(*found):
    """github_variables-remove's answer in mode=plan: the secrets that are there."""
    return res("would-remove" if found else "unchanged",
               secrets=dict((n, "removable" if n in found else "absent") for n in NAMES),
               removed=[])


def described(**differences):
    """gcp_deploy-describe of the services of the list: {component: its differences}."""
    return base.undeclared_described(**differences)


def answers(found=True, left=(), services=("web",), accounts=(), **over):
    a = {
        "github_repo-describe": base.describe(),
        "github_checkout-setup": res(state="equal", reason=None),
        "github_pull-request-open": res(folder="ready", changed=[], openPullRequest=None),
        "go_setup": res(route="not-asked", modules="not-asked"),
        "github_ci-setup": res(local="as-declared", inRepository=True),
        "gcp_environment-describe": projects(found),
        "gcp_address-list": res(mappings=[]),
        "cloudflare_record-list": base.marked(),
        "gcp_deploy-list": res(
            services=[base.run_service(n) for n in services], policyUnread=[],
            accounts=[{"name": "demo-%s" % n, "component": n} for n in accounts]),
        "gcp_deploy-describe": described(),
        "gcp-cloud-sql_access-remove": base.access_removing(),
        "gcp-cloud-sql_database-remove": base.database_removing(),
        "gcp_environment-remove": checked(),
        "github_variables-remove": secrets(*left),
    }
    a.update(over)
    return a


def not_merged(a, copy_of=None, changed=True, pull_request=None):
    """The folder's change is not merged: the repository's copy has the environment."""
    a["github_checkout-setup"] = res(state="differs", data={"repositoryCopy": {
        "json": True, "value": copy_of or with_environment()}})
    a["github_pull-request-open"] = res(
        folder="ready", changed=[".aleogr/project.json"] if changed else [],
        openPullRequest=pull_request)
    return a


def addresses(a, *hosts, **kw):
    """The mappings and the records of `hosts`, each read by the two removing skills."""
    a["gcp_address-list"] = base.listed(*hosts)
    a["cloudflare_record-list"] = base.marked(*[(h, "CNAME") for h in hosts])
    return base.judged(a, kw.pop("mapping", "removable"), kw.pop("record", "removable"),
                       **kw)


class Out(base.Base):
    def planned(self, a, data=None, args=None, tools=None):
        self.write("# aleogr-ci 2 web:web:go:1.27\n", ".github/workflows/ci.yml")
        return self.plan(out_decl() if data is None else data, a, args, tools)

    def under(self, p):
        lines = skill.answer_lines(p)
        return lines[lines.index("") + 1:-2] if "" in lines[:-2] else []

    def calls(self, c, name):
        return [a for n, a in c.calls if n == name]


class TestTheMode(Out):
    def test_the_mode_is_cloud_without_environments(self):
        for data, expected in ((out_decl(), True), (base.decl([WEB]), False),
                               (base.decl([WEB], environments=True), False)):
            self.assertEqual(skill.environment_out(skill.Declaration(data)), expected)

    def test_step_2_checks_gcloud(self):
        p, c = self.planned(answers(), tools={"gcloud": "missing"})
        self.assertEqual(p.status, "failed")
        self.assertIn(("tools-check", {"command": "gcloud"}), c.calls)
        self.assertEqual(c.skills(), ["tools-check", "tools-check"])
        # A declaration with neither cloud nor environments asks nothing of gcloud.
        p, c = self.planned(answers(), base.decl([WEB]))
        self.assertNotIn(("tools-check", {"command": "gcloud"}), c.calls)
        for name in ("gcp_environment-describe", "github_variables-remove"):
            self.assertNotIn(name, c.skills())

    def test_nothing_found_is_the_plan_of_a_declaration_with_no_environment(self):
        a = answers(found=False)
        for name in ("gcp_address-list", "gcp_deploy-list", "gcp_deploy-describe",
                     "gcp-cloud-sql_access-remove", "gcp-cloud-sql_database-remove",
                     "gcp_environment-remove"):
            del a[name]  # a call would raise
        p, c = self.planned(a)
        plain, plain_calls = self.planned(answers(), base.decl([WEB]))
        self.assertEqual(p.items, plain.items)
        self.assertEqual(p.outputs, plain.outputs)
        self.assertEqual(skill.answer_lines(p), skill.answer_lines(plain))
        self.assertEqual((p.status, p.pending), ("unchanged", []))
        # The two reads, after step 8 and before step 15, and no call more but (stage
        # 6.3c) the one read of hom, not declared, after them.
        extra = [("tools-check", {"command": "gcloud"}),
                 ("gcp_environment-describe", {"project": "demo", "environment": "dev"}),
                 ("github_variables-remove", {"owner": "example-org", "name": "demo",
                                              "mode": "plan"}),
                 ("gcp_environment-describe", {"project": "demo", "environment": "hom"})]
        self.assertEqual([x for x in c.calls if x not in plain_calls.calls], extra)
        self.assertEqual(len(c.calls), len(plain_calls.calls) + 4)
        names = c.skills()
        self.assertEqual(names[names.index("go_setup") + 1:][:4],
                         ["gcp_environment-describe", "github_variables-remove",
                          "gcp_environment-describe", "github_ci-setup"])

    def test_the_project_is_found_by_its_labels_never_by_projectId(self):
        p, c = self.planned(answers(), args={"projectId": "aleogr-dev-other-zz99"})
        self.assertEqual(self.calls(c, "gcp_environment-describe")[0],
                         {"project": "demo", "environment": "dev"})
        self.assertEqual(self.calls(c, "gcp_environment-remove")[0]["projectId"], PID)

    def test_the_reads_of_a_project_found_in_their_order_and_none_of_the_making_steps(self):
        p, c = self.planned(addresses(answers(left=NAMES), OLD))
        names = c.skills()
        self.assertEqual(names[names.index("go_setup") + 1:names.index("github_ci-setup")], [
            "gcp_environment-describe", "gcp_environment-describe", "gcp_address-list",
            "cloudflare_record-list", "gcp_address-remove", "cloudflare_record-remove",
            "gcp_deploy-list", "gcp_deploy-describe", "gcp-cloud-sql_access-remove",
            "gcp-cloud-sql_access-remove", "gcp_environment-remove",
            "github_variables-remove",
            "gcp_environment-describe"])  # stage 6.3c: the one read of hom
        for name in ("gcp-artifact-registry_registry-describe", "gcp_ci-identity-setup",
                     "gcp_login-describe", "gcp-cloud-sql_database-describe",
                     "github_variables-set", "gcp-artifact-registry_images-remove",
                     "gcp_deploy-remove"):
            self.assertNotIn(name, names)
        self.assertEqual(self.calls(c, "gcp_deploy-list"), [
            {"projectId": PID, "project": "demo", "region": "us-central1",
             "accounts": "yes"}])
        described_with = self.calls(c, "gcp_deploy-describe")[0]
        self.assertNotIn("public", described_with)
        self.assertNotIn("env", described_with)
        self.assertEqual(described_with["components"], "web")
        self.assertEqual(described_with["ciAccount"],
                         "demo-ci@%s.iam.gserviceaccount.com" % PID)
        self.assertEqual(self.calls(c, "gcp_environment-remove"), [
            {"projectId": PID, "project": "demo", "environment": "dev",
             "region": "us-central1", "services": SERVICES, "sharedProjectId": SHARED,
             "mode": "plan"}])
        self.assertEqual(self.calls(c, "github_variables-remove"), [
            {"owner": "example-org", "name": "demo", "mode": "plan"}])
        for _n, args in c.calls:
            self.assertNotEqual(args.get("mode"), "apply")

    def test_every_account_of_the_list_and_every_declared_component_is_looked_at(self):
        a = answers(services=("web", "old"), accounts=("gone",))
        p, c = self.planned(a, out_decl([API, WEB]))
        self.assertEqual([x["components"] for x in self.calls(
            c, "gcp-cloud-sql_access-remove")], ["api,gone,old,web"] * 2)
        self.assertEqual(self.calls(c, "gcp_deploy-describe")[0]["components"], "old,web")


class TestTheRemoval(Out):
    def test_the_project_alone(self):
        p, _c = self.planned(answers())
        self.assertEqual(p.items[-1], ROW)
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: the GCP project %s, with every "
            "service, account and image in it: project-apply runs it only with "
            "confirmRemove=env:dev." % PID, THIRTY])
        self.assertEqual(p.outputs["removes"], ["env:dev"])
        self.assertEqual(p.outputs["removal"], {
            "pieces": {}, "database": None, "start": False,
            "environment": {"name": "dev", "hosts": [], "pieces": {}, "secrets": [],
                            "project": "removable"}})
        self.assertEqual(p.outputs["environment"], {"name": "dev", "projectId": PID})
        self.assertEqual((p.status, p.pending), ("would-update", []))
        self.assertEqual(skill.answer_lines(p)[-1],
                         "1 item has an action other than none: project-apply makes it.")
        for key in ("closes", "notDeclared", "notTooling", "closesUndeclared"):
            self.assertNotIn(key, p.outputs)

    def test_everything_of_it_with_the_instance_running(self):
        a = addresses(answers(left=NAMES), OLD, TENANT)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(
            {"web": "removable"}, {"web": "removable"}, "running")
        a["gcp-cloud-sql_database-remove"] = base.database_removing("removable")
        a["gcp_environment-remove"] = checked("kept", shared_roles=True)
        p, c = self.planned(a)
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: its addresses (%s, %s), the database "
            "access of web, the CI secrets of the repository and the GCP project %s, "
            "with every service, account and image in it: project-apply runs it only "
            "with confirmRemove=env:dev,demo_dev." % (TENANT, OLD, PID),
            "This plan removes the database demo_dev, after a copy kept 30 days: "
            "project-apply runs it only with confirmRemove=env:dev,demo_dev.", THIRTY])
        self.assertEqual(p.outputs["removes"], ["env:dev", "demo_dev"])
        self.assertEqual(p.outputs["removal"], {
            "pieces": {}, "database": "demo_dev", "start": False,
            "environment": {"name": "dev", "hosts": [TENANT, OLD],
                            "pieces": {"web": ["roles", "user"]}, "secrets": NAMES,
                            "project": "removable"}})
        self.assertEqual([i for i, _s, _a in p.items],
                         ["repository", "settings", "visibility", "declaration",
                          "components", "ci", "protection", "environment dev"])
        self.assertEqual(self.calls(c, "gcp-cloud-sql_database-remove"), [
            {"sharedProjectId": SHARED, "instance": "aleogr-shared", "project": "demo",
             "environment": "dev", "mode": "plan"}])
        # No e-mail, no shared project id, no secret's value in the block or a line.
        text = json.dumps(p.outputs) + "\n".join(skill.answer_lines(p))
        for word in (SHARED, "@", "gserviceaccount"):
            self.assertNotIn(word, text)

    def test_the_instance_stopped_with_evidence_starts_it_and_says_the_cost(self):
        a = answers()
        a["gcp-cloud-sql_access-remove"] = base.access_removing({"web": "removable"})
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "not-read", instance="stopped")
        a["gcp_environment-remove"] = checked("kept", shared_roles=True)
        p, _c = self.planned(a)
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: the database access of web and the "
            "GCP project %s, with every service, account and image in it: project-apply "
            "runs it only with confirmRemove=env:dev,demo_dev." % PID,
            "This plan removes the database demo_dev if it exists, after a copy kept 30 "
            "days: project-apply runs it only with confirmRemove=env:dev,demo_dev.",
            skill.START_LINE, THIRTY])
        self.assertEqual(p.outputs["removal"]["start"], True)
        self.assertEqual(p.outputs["removal"]["environment"]["pieces"],
                         {"web": ["roles", "user"]})

    def test_the_instance_stopped_without_evidence_proposes_no_start(self):
        # Truly none: no role, no account left with no service, and no service of the
        # tooling with the database settings.
        a = answers()
        del a["gcp-cloud-sql_database-remove"]  # a call would raise
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removes"], ["env:dev"])
        self.assertEqual(p.outputs["removal"]["start"], False)
        self.assertEqual(p.outputs["removal"]["environment"]["pieces"], {})
        self.assertNotIn(skill.START_LINE, self.under(p))


class TestTheEvidence(Out):
    """The roles are removed last (project-apply), so a run cut or halted before them
    leaves them for the next plan. A second piece of evidence, free and already read,
    stands when the roles are gone and the GCP project is not: a service of the tooling
    with the database settings. And on any evidence, with the instance stopped, the
    user of every component looked at is removed if it exists."""

    def with_settings(self, *names, **kw):
        services = kw.pop("services", ("web",))
        a = answers(services=services, **kw)
        a["gcp_deploy-list"] = res(
            services=[base.run_service(n, database=n in names) for n in services],
            policyUnread=[], accounts=[])
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "not-read", instance="stopped")
        return a

    def test_the_plan_after_a_run_halted_at_the_start_proposes_the_same_again(self):
        # Run 1 removed the addresses and halted at the start (project-apply: the roles
        # stay then). The plan of run 2: the roles are read as before.
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing({"web": "removable"})
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "not-read", instance="stopped")
        a["gcp_environment-remove"] = checked("kept", shared_roles=True)
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removes"], ["env:dev", "demo_dev"])
        self.assertEqual(p.outputs["removal"], {
            "pieces": {}, "database": "demo_dev", "start": True,
            "environment": {"name": "dev", "hosts": [],
                            "pieces": {"web": ["roles", "user"]}, "secrets": NAMES,
                            "project": "removable"}})
        self.assertIn(skill.START_LINE, self.under(p))

    def test_a_service_with_the_database_settings_is_evidence_with_no_role_left(self):
        # The finding of the review, as the old order left it: the roles gone, the
        # service still there, the instance stopped. The database, the user and the
        # start are proposed, not the GCP project alone.
        p, c = self.planned(self.with_settings("web"))
        self.assertEqual(skill.evidence(p.reads), ["web"])
        self.assertEqual(p.outputs["removes"], ["env:dev", "demo_dev"])
        self.assertEqual(p.outputs["removal"], {
            "pieces": {}, "database": "demo_dev", "start": True,
            "environment": {"name": "dev", "hosts": [], "pieces": {"web": ["user"]},
                            "secrets": [], "project": "removable"}})
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: the database access of web and the "
            "GCP project %s, with every service, account and image in it: project-apply "
            "runs it only with confirmRemove=env:dev,demo_dev." % PID,
            "This plan removes the database demo_dev if it exists, after a copy kept 30 "
            "days: project-apply runs it only with confirmRemove=env:dev,demo_dev.",
            skill.START_LINE, THIRTY])
        self.assertEqual(len(self.calls(c, "gcp-cloud-sql_database-remove")), 1)

    def test_a_service_without_the_settings_or_not_the_toolings_is_none(self):
        a = self.with_settings()
        del a["gcp-cloud-sql_database-remove"]  # a call would raise
        p, _c = self.planned(a)
        self.assertEqual(skill.evidence(p.reads), [])
        a = self.with_settings()
        a["gcp_deploy-list"] = res(services=[
            base.run_service("web"),
            dict(base.run_service("other", tooling=False, name="other"), database=True)],
            policyUnread=[], accounts=[])
        del a["gcp-cloud-sql_database-remove"]
        p, _c = self.planned(a)
        self.assertEqual(skill.evidence(p.reads), [])
        self.assertEqual(p.outputs["removal"]["start"], False)

    def test_on_any_evidence_a_stopped_instance_gives_every_component_its_user(self):
        # Only web holds the roles; api (declared) and old (a service no longer
        # declared) are looked at too: their users cannot be read, so each goes if it
        # exists.
        a = answers(services=("web", "old"))
        a["gcp-cloud-sql_access-remove"] = base.access_removing({"web": "removable"})
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "not-read", instance="stopped")
        p, _c = self.planned(a, out_decl([API, WEB]))
        self.assertEqual(p.outputs["removal"]["environment"]["pieces"], {
            "api": ["user"], "old": ["user"], "web": ["roles", "user"]})
        self.assertEqual(p.outputs["removal"]["start"], True)
        # ... and the same on the second evidence alone.
        p, _c = self.planned(self.with_settings("old", services=("web", "old")),
                             out_decl([API, WEB]))
        self.assertEqual(p.outputs["removal"]["environment"]["pieces"], {
            "api": ["user"], "old": ["user"], "web": ["user"]})

    def test_a_running_instance_is_read_and_the_settings_change_nothing(self):
        a = self.with_settings("web")
        a["gcp-cloud-sql_access-remove"] = base.access_removing(state="running")
        a["gcp-cloud-sql_database-remove"] = base.database_removing("absent")
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removes"], ["env:dev"])
        self.assertEqual(p.outputs["removal"]["environment"]["pieces"], {})
        self.assertEqual(p.outputs["removal"]["start"], False)

    def test_the_settings_are_evidence_before_the_merge_too_and_remove_nothing(self):
        a = not_merged(self.with_settings("web"))
        p, _c = self.planned(a)
        self.assertNotIn("removes", p.outputs)

    def test_with_environments_declared_the_settings_are_no_evidence(self):
        # Stage 6.1c-1's rule is unchanged: a declared database component's service has
        # the settings, and that proposes nothing.
        r = skill.Reads({})
        r.decl = skill.Declaration(base.decl([WEB], environments=True))
        r.services_listed = res(services=[base.run_service("web", database=True),
                                          base.run_service("old", database=True)],
                                policyUnread=[], accounts=[])
        r.repository_components = [{"name": "web", "database": False}]
        self.assertEqual(skill.evidence(r), [])
        r.environment_out = skill.MERGED
        self.assertEqual(skill.evidence(r), ["old", "web"])

    def test_the_roles_stay_while_a_user_or_the_database_is_not_judged(self):
        # They are removed last by a run, and never by a plan that cannot say what
        # becomes of what they point at.
        roles = {"web": "removable"}
        cases = []
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(roles, state="starting")
        cases.append(("starting", a, {}))
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(roles, state="running")
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "removable", copies="missing")
        cases.append(("no copy", a, {}))
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(
            roles, {"web": "removable"}, "running")
        a["gcp-cloud-sql_database-remove"] = res("failed", answer=["It failed."])
        cases.append(("database unread", a, {"web": ["user"]}))
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(roles)
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "not-read", instance="stopped", copies="missing")
        cases.append(("stopped, no copy", a, {"web": ["user"]}))
        for name, a, pieces in cases:
            p, _c = self.planned(a)
            e = p.outputs["removal"]["environment"]
            self.assertEqual((e["pieces"], e["project"]), (pieces, "kept"), name)
            self.assertIsNone(p.outputs["removal"]["database"], name)

    def test_only_the_secrets_left(self):
        a = answers(found=False, left=NAMES[:2])
        del a["gcp_environment-remove"], a["gcp_deploy-list"]
        p, _c = self.planned(a)
        self.assertEqual(p.items[-1], ROW)
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: the CI secrets of the repository: "
            "project-apply runs it only with confirmRemove=env:dev."])
        self.assertEqual(p.outputs["removes"], ["env:dev"])
        self.assertEqual(p.outputs["removal"], {
            "pieces": {}, "database": None, "start": False,
            "environment": {"name": "dev", "hosts": [], "pieces": {},
                            "secrets": NAMES[:2], "project": "absent"}})
        self.assertIsNone(p.outputs["environment"])

    def test_a_project_being_deleted_is_absent(self):
        a = answers(left=NAMES[:1], **{"gcp_environment-remove": checked("absent")})
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removal"]["environment"]["project"], "absent")
        self.assertIsNone(p.outputs["environment"])
        self.assertNotIn(THIRTY, self.under(p))
        # ... and with no secret left, nothing is found.
        p, _c = self.planned(answers(**{"gcp_environment-remove": checked("absent")}))
        self.assertNotIn("removes", p.outputs)
        self.assertNotIn("environment dev", self.rows(p))


class TestTheProjectStays(Out):
    BUCKET = {"kind": "bucket", "name": "demo-uploads"}
    REPOSITORY = {"kind": "repository", "name": "other", "location": "europe-west1"}

    def test_a_finding_blocks_the_project_and_the_rest_is_still_removed(self):
        a = answers(left=NAMES, **{"gcp_environment-remove": checked(
            "blocked", [self.BUCKET, self.REPOSITORY])})
        p, _c = self.planned(a)
        self.assertEqual(p.items[-1], ROW)
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: the CI secrets of the repository: "
            "project-apply runs it only with confirmRemove=env:dev.",
            "The GCP project %s is not removed and needs attention:" % PID,
            "The GCP project holds the bucket demo-uploads, which the tooling did not "
            "make.",
            "The GCP project holds the image repository other in europe-west1, which the "
            "tooling did not make."])
        self.assertEqual(p.outputs["removal"]["environment"]["project"], "blocked")
        self.assertEqual(p.outputs["removes"], ["env:dev"])

    def test_a_finding_and_nothing_else_is_the_owners(self):
        p, _c = self.planned(answers(**{"gcp_environment-remove": checked(
            "blocked", [self.BUCKET])}))
        self.assertEqual(p.items[-1], ("environment dev", "taken out", "fix by hand"))
        self.assertNotIn("removes", p.outputs)
        self.assertNotIn("removal", p.outputs)
        self.assertEqual(p.status, "pending")
        self.assertEqual(p.pending, [skill.pending_item("environment dev",
                                                        skill.ENVIRONMENT_HOW)])
        self.assertEqual(self.under(p), [
            "The GCP project %s is not removed and needs attention:" % PID,
            "The GCP project holds the bucket demo-uploads, which the tooling did not "
            "make."])
        self.assertEqual(skill.answer_lines(p)[-1],
                         "1 item has an action other than none: it is the owner's to do "
                         "(environment dev), not project-apply's.")

    def test_the_lines_of_the_findings_are_the_skills_own(self):
        other = load_skill("aleogr-cloud-gcp", "gcp_environment-remove")
        self.assertEqual(skill.FINDING_LINES, other.FINDING_LINES)
        self.assertEqual(skill.PROJECT_KEPT_LINE, other.KEPT_LINE)
        self.assertEqual(skill.PROJECT_KEPT_NO_SHARED_LINE, other.KEPT_NO_SHARED)
        self.assertEqual(sorted(skill.PROJECT_STATES),
                         sorted([other.REMOVABLE, other.BLOCKED, other.KEPT, other.ABSENT]))

    def test_kept_by_a_role_this_plan_does_not_remove(self):
        # The check read a role of the project's accounts on the shared platform, and
        # the plan found none it removes (a role other than the database's two).
        a = answers(left=NAMES, **{"gcp_environment-remove": checked(
            "kept", shared_roles=True)})
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removal"]["environment"]["project"], "kept")
        self.assertEqual(self.under(p), [
            "This plan removes the environment dev: the CI secrets of the repository: "
            "project-apply runs it only with confirmRemove=env:dev.",
            skill.PROJECT_KEPT_LINE])
        # With nothing else to remove, it is the owner's.
        p, _c = self.planned(answers(**{"gcp_environment-remove": checked(
            "kept", shared_roles=True)}))
        self.assertEqual(p.items[-1][2], "fix by hand")
        self.assertEqual(self.under(p), [skill.PROJECT_KEPT_LINE])

    def test_kept_without_the_shared_project(self):
        a = answers(**{"gcp_environment-describe": projects(shared=False),
                       "gcp_environment-remove": checked("kept", shared_roles=None)})
        del a["gcp-cloud-sql_access-remove"]  # no shared platform: no read of it
        p, c = self.planned(a)
        self.assertNotIn("sharedProjectId", self.calls(c, "gcp_environment-remove")[0])
        self.assertEqual(self.under(p), [skill.PROJECT_KEPT_NO_SHARED_LINE])
        self.assertNotIn("removes", p.outputs)

    def test_a_shared_project_without_the_database_api_is_still_given_to_the_check(self):
        a = answers(**{"gcp_environment-describe": projects(sql=False)})
        del a["gcp-cloud-sql_access-remove"]
        p, c = self.planned(a)
        self.assertEqual(self.calls(c, "gcp_environment-remove")[0]["sharedProjectId"],
                         SHARED)
        self.assertEqual(p.outputs["removal"]["environment"]["project"], "removable")

    def held(self, a, lines):
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["removal"]["environment"]["project"], "kept", lines)
        under = self.under(p)
        self.assertEqual(under[-1], skill.PROJECT_HELD_LINE % PID)
        self.assertNotIn(THIRTY, under)
        self.assertNotIn("the GCP project %s, with" % PID, under[0])
        for line in lines:
            self.assertIn(line, under)
        return p

    def test_an_address_that_is_not_the_toolings_holds_the_project(self):
        a = addresses(answers(left=NAMES), OLD, TENANT, over={OLD: ("blocked", "blocked")})
        p = self.held(a, ["Not declared, still there: %s.%s" % (OLD, base.OWNER_ONLY)])
        self.assertEqual(p.outputs["removal"]["environment"]["hosts"], [TENANT])
        self.assertIn("its address (%s)" % TENANT, self.under(p)[0])
        self.assertEqual([x["removal"] for x in p.outputs["notDeclared"]],
                         ["removable", "blocked"])

    def test_addresses_not_read_hold_the_project(self):
        a = answers(left=NAMES, **{"gcp_address-list": res("failed")})
        self.held(a, [skill.NOT_DECLARED_UNREAD_LINE % skill.MAPPINGS_UNREAD])
        a = addresses(answers(left=NAMES), OLD)
        a["cloudflare_record-list"] = res(key="not stored", records=None)
        self.held(a, ["Not declared, still there, and not read whole: %s. Nothing of "
                      "them is removed. %s" % (OLD, skill.RECORDS_NOT_READ_KEY)])

    # A DNS record of the project with no mapping (a mapping deleted by hand, or a run
    # cut between the mapping and its record): the records are read whenever the GCP
    # project is found, with or without a mapping.

    def records_only(self, *hosts, **kw):
        a = answers(left=NAMES)
        a["cloudflare_record-list"] = base.marked(*[(h, "CNAME") for h in hosts])
        return base.judged(a, "removable", kw.pop("record", "removable"), **kw)

    def test_a_record_with_no_mapping_is_read_and_removed(self):
        p, c = self.planned(self.records_only(OLD))
        self.assertEqual(self.calls(c, "cloudflare_record-list"), [
            {"projectId": SHARED, "secret": "cloudflare-dns", "domain": "aleogr.dev",
             "project": "demo"}])
        self.assertEqual(self.calls(c, "cloudflare_record-remove")[0]["hosts"], OLD)
        self.assertEqual(p.outputs["notDeclared"], [
            {"host": OLD, "mapping": False, "record": "CNAME", "removal": "removable"}])
        e = p.outputs["removal"]["environment"]
        self.assertEqual((e["hosts"], e["project"]), ([OLD], "removable"))
        self.assertIn("its address (%s)" % OLD, self.under(p)[0])
        self.assertEqual(p.outputs["removes"], ["env:dev"])

    def test_the_records_are_read_with_no_mapping_and_none_found_changes_nothing(self):
        p, c = self.planned(answers(left=NAMES))
        self.assertEqual(len(self.calls(c, "cloudflare_record-list")), 1)
        for name in ("gcp_address-remove", "cloudflare_record-remove"):
            self.assertNotIn(name, c.skills())
        self.assertEqual(p.outputs["removal"]["environment"]["project"], "removable")
        self.assertNotIn("notDeclared", p.outputs)

    def test_a_record_with_no_mapping_that_is_not_the_toolings_holds_the_project(self):
        a = self.records_only(OLD, record="blocked")
        p = self.held(a, ["Not declared, still there: %s.%s" % (OLD, base.OWNER_ONLY)])
        self.assertEqual(p.outputs["removal"]["environment"]["hosts"], [])

    def test_a_record_with_no_mapping_whose_read_failed_holds_the_project(self):
        a = self.records_only(OLD)
        a["cloudflare_record-remove"] = res("failed", answer=["It failed."])
        p = self.held(a, [])
        self.assertEqual(p.outputs["notDeclared"][0]["removal"], "unread")

    def test_the_records_not_read_with_no_mapping_hold_the_project(self):
        for answer in (res("failed", answer=["It failed."]),
                       res(key="ready", records=[{"name": "x"}]), None):
            a = answers(left=NAMES, **{"cloudflare_record-list": answer})
            self.held(a, [skill.NOT_DECLARED_UNREAD_LINE % (skill.RECORDS_UNREAD % "demo")])

    def test_a_key_cloudflare_refuses_with_no_mapping_holds_the_project(self):
        a = answers(left=NAMES, **{
            "cloudflare_record-list": res(key="refused", records=None)})
        self.held(a, [skill.RECORDS_NOT_READ_KEY])

    def test_a_project_with_no_dns_at_all_is_as_before(self):
        # No key was ever stored, no shared project, or the DNS plugin is not installed:
        # the tooling made no record, and nothing is held on that account.
        absent = {"status": "failed", "callError": "not-found", "answer": ["Not installed."]}
        for answer in (res(key="not stored", records=None), absent):
            p, c = self.planned(answers(left=NAMES, **{"cloudflare_record-list": answer}))
            self.assertEqual(p.outputs["removal"]["environment"]["project"], "removable")
            self.assertEqual(self.under(p)[1:], [THIRTY])
        a = answers(left=NAMES, **{"gcp_environment-describe": projects(shared=False)})
        del a["cloudflare_record-list"]  # a call would raise
        p, _c = self.planned(a)
        self.assertNotIn(skill.PROJECT_HELD_LINE % PID, self.under(p))

    def test_a_role_or_a_user_that_needs_attention_holds_the_project(self):
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(
            {"web": "needs attention"})
        self.held(a, [skill.ROLES_CONDITION_LINE % "web"])
        a["gcp-cloud-sql_access-remove"] = base.access_removing(
            {"web": "removable"}, {"web": "needs attention"}, "running")
        self.held(a, [skill.USER_OTHER_TYPE_LINE % "web"])

    def test_a_read_of_the_access_that_failed_holds_the_project(self):
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = res("failed", answer=["It failed."])
        self.held(a, [skill.ACCESS_UNREAD_LINE % "web"])

    def test_an_instance_that_is_starting_holds_the_project(self):
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(
            {"web": "removable"}, state="starting")
        p = self.held(a, [skill.USERS_NOT_READ_LINE % "starting"])
        # The roles stay with the users that were not read: they are the evidence.
        self.assertEqual(p.outputs["removal"]["environment"]["pieces"], {})

    def test_a_database_without_its_copy_holds_the_project(self):
        a = answers(left=NAMES)
        a["gcp-cloud-sql_access-remove"] = base.access_removing(state="running")
        a["gcp-cloud-sql_database-remove"] = base.database_removing(
            "removable", copies="missing")
        p = self.held(a, [skill.COPIES_NOT_READY_LINE])
        self.assertEqual(p.outputs["removes"], ["env:dev"])
        self.assertIsNone(p.outputs["removal"]["database"])
        a["gcp-cloud-sql_database-remove"] = res("failed", answer=["It failed."])
        self.held(a, [skill.DATABASE_UNREAD_LINE % "demo_dev"])


class TestTheWrongProject(Out):
    def failed(self, a, words, item="environment dev"):
        p, c = self.planned(a)
        self.assertEqual((p.status, p.items), ("failed", []))
        self.assertIn(words, skill.answer_lines(p)[0])
        self.assertEqual(len(skill.answer_lines(p)), 1)
        self.assertEqual(p.pending[0]["item"], item)
        for key in ("removes", "removal", "closes"):
            self.assertNotIn(key, p.outputs)
        return c

    def test_the_labels_find_two_projects(self):
        sentence = ("More than one GCP project carries the labels of dev of demo: keep "
                    "one.")
        a = answers(**{"gcp_environment-describe": res("failed", answer=[sentence],
                                                       exists=None)})
        c = self.failed(a, sentence)
        self.assertEqual(c.skills()[-1], "gcp_environment-describe")
        self.assertNotIn("github_variables-remove", c.skills())

    def test_an_answer_that_does_not_say_whether_it_exists_is_a_failed_read(self):
        a = answers(**{"gcp_environment-describe": res(exists=None)})
        self.failed(a, "ended failed")

    def test_a_project_not_named_as_the_tooling_names_it(self):
        for other in ("aleogr-shared-ab12", "aleogr-dev-other-ab12", "aleogr-hom-demo-ab12",
                      "my-project"):
            a = answers(**{"gcp_environment-describe": projects(project_id=other)})
            c = self.failed(a, "is not named as this tooling names it "
                               "(aleogr-dev-demo-<random>)")
            self.assertEqual(c.skills()[-1], "gcp_environment-describe")
            self.assertEqual(len(self.calls(c, "gcp_environment-describe")), 1)

    def test_a_label_that_is_not_the_declarations_ends_the_plan(self):
        # The check's own finding: nothing found in that project is proposed, not its
        # addresses, not its accounts' roles, and not the repository's secrets.
        a = addresses(answers(left=NAMES), OLD)
        a["gcp_environment-remove"] = checked(
            "blocked", [{"kind": "label", "name": "aleogr-project=demo"}])
        self.failed(a, "The GCP project %s does not carry the labels of the environment "
                       "dev of demo: nothing of it is read or removed." % PID)

    def test_the_shared_project_unread_ends_the_plan(self):
        def answer(args):
            if args.get("platform") == "shared":
                return res("failed", answer=["It failed."], exists=None)
            return projects()(args)
        self.failed(answers(**{"gcp_environment-describe": answer}),
                    skill.SHARED_UNREADABLE)

    def test_a_failed_read_ends_the_plan(self):
        for name, item in (("gcp_deploy-list", "services"),
                           ("gcp_deploy-describe", "services"),
                           ("gcp_environment-remove", "environment dev"),
                           ("github_variables-remove", "ci secrets")):
            a = answers(left=NAMES, **{name: res("failed", answer=["It failed."])})
            self.failed(a, "It failed.", item)

    def test_an_answer_that_is_not_the_skills_is_a_failed_read(self):
        for name, answer in (
                ("gcp_environment-remove", res(projectId="aleogr-dev-other-ab12",
                                               state="removable", findings=[])),
                ("gcp_environment-remove", res(projectId=PID, state="removable",
                                               findings=[{"kind": "bucket", "name": "b"}])),
                ("gcp_environment-remove", res(projectId=PID, state="blocked",
                                               findings=[{"kind": "disk", "name": "d"}])),
                ("gcp_environment-remove", res(projectId=PID, state="removed",
                                               findings=[])),
                ("gcp_environment-remove", res(projectId=PID, state=None, findings=None)),
                ("github_variables-remove", res(secrets=None, removed=[])),
                ("github_variables-remove", res(secrets={"GCP_PROJECT_ID": "removable"},
                                                removed=[])),
                ("github_variables-remove", res(
                    secrets=dict((n, "removed") for n in NAMES), removed=[])),
                ("gcp_deploy-list", res(services=[base.run_service("web")],
                                        policyUnread=[]))):
            p, _c = self.planned(answers(**{name: answer}))
            self.assertEqual(p.status, "failed", answer)
            self.assertNotIn("removes", p.outputs)


class TestAFailedReadAfterTheServices(Out):
    """A read that fails once the services were read (the project's check, the names of
    the secrets) ends the plan and still says which services are open: a confirmed
    project-apply closes them before it ends on that failure."""
    OPEN = ("The service demo-web is open: project-apply confirm=yes closes it at once, "
            "before anything else.")
    FAILED = res("failed", answer=["It failed."])

    def opened(self, **over):
        return answers(left=NAMES, **dict(
            {"gcp_deploy-describe": described(web=["public"])}, **over))

    def test_the_open_services_and_the_project_stay_in_the_outputs(self):
        for name, item in (("gcp_environment-remove", "environment dev"),
                           ("github_variables-remove", "ci secrets")):
            for before_the_merge in (False, True):
                a = self.opened(**{name: self.FAILED})
                p, _c = self.planned(not_merged(a) if before_the_merge else a)
                self.assertEqual((p.status, p.items), ("failed", []), name)
                self.assertEqual(p.pending[0]["item"], item)
                self.assertEqual(p.outputs["closes"], ["web"])
                self.assertEqual(p.outputs["environment"], {"name": "dev", "projectId": PID})
                self.assertEqual(skill.answer_lines(p), [p.failure.sentence, self.OPEN])
                for key in ("removes", "removal", "notDeclared"):
                    self.assertNotIn(key, p.outputs)

    def test_a_failure_of_a_later_step_of_the_plan_keeps_them_too(self):
        # Steps 15 and 16 come after the reads of the environment: github_ci-setup
        # mode=plan, and the second github_repo-describe.
        for over, item, count in (
                ({"github_ci-setup": self.FAILED}, "ci", 1),
                # (ci.yml is in the folder and not in the repository: the protection is
                # read again without the check; only with the declaration merged.)
                ({"github_repo-describe": [base.describe(), self.FAILED],
                  "github_ci-setup": res(local="as-declared", inRepository=False)},
                 "repository", 2)):
            for before_the_merge in (False, True) if count == 1 else (False,):
                a = self.opened(**over)
                if isinstance(a["github_repo-describe"], list):
                    a["github_repo-describe"] = list(a["github_repo-describe"])
                p, c = self.planned(not_merged(a) if before_the_merge else a)
                self.assertEqual((p.status, p.items), ("failed", []), item)
                self.assertEqual(p.pending[0]["item"], item)
                self.assertEqual(len(self.calls(c, "github_repo-describe")), count)
                self.assertEqual(p.outputs["closes"], ["web"])
                self.assertEqual(p.outputs["environment"], {"name": "dev", "projectId": PID})
                self.assertEqual(skill.answer_lines(p), [p.failure.sentence, self.OPEN])
                for key in ("removes", "removal", "notDeclared"):
                    self.assertNotIn(key, p.outputs)

    def test_a_later_failure_with_environments_declared_names_nothing(self):
        d = base.decl([WEB], environments=True)
        a = base.everything()
        a["github_ci-setup"] = self.FAILED
        self.write("# aleogr-ci 2 web:web:go:1.27\n", ".github/workflows/ci.yml")
        p, _c = self.plan(d, a)
        self.assertEqual(p.status, "failed")
        self.assertFalse(p.reads.closes_stand)
        self.assertNotIn("closes", p.outputs)

    def test_an_answer_of_the_check_that_is_not_the_skills_counts_as_that_failure(self):
        p, _c = self.planned(self.opened(**{"gcp_environment-remove": res(
            projectId=PID, state="removed", findings=[])}))
        self.assertEqual((p.status, p.outputs["closes"]), ("failed", ["web"]))

    def test_no_open_service_leaves_the_failed_plan_as_it_was(self):
        for name in ("gcp_environment-remove", "github_variables-remove"):
            p, _c = self.planned(answers(left=NAMES, **{name: self.FAILED}))
            self.assertEqual(p.status, "failed")
            self.assertNotIn("closes", p.outputs)
            self.assertIsNone(p.outputs["environment"])
            self.assertEqual(skill.answer_lines(p), [p.failure.sentence])

    def test_any_other_failure_names_nothing_to_close(self):
        label = checked("blocked", [{"kind": "label", "name": "aleogr-project=demo"}])
        other_id = projects(project_id="aleogr-hom-demo-ab12")

        def two(args):
            if args.get("platform") == "shared":
                return projects()(args)
            return res("failed", answer=["More than one GCP project carries the labels."],
                       exists=None)
        for over in ({"gcp_environment-remove": label},
                     {"gcp_environment-describe": other_id},
                     {"gcp_environment-describe": two},
                     {"gcp_deploy-list": self.FAILED},
                     {"gcp_deploy-describe": self.FAILED}):
            p, _c = self.planned(self.opened(**over))
            self.assertEqual(p.status, "failed", over)
            self.assertNotIn("closes", p.outputs)
            self.assertIsNone(p.outputs["environment"])
            self.assertEqual(len(skill.answer_lines(p)), 1)

    def test_the_secrets_read_failing_with_no_project_found_closes_nothing(self):
        p, _c = self.planned(answers(found=False, **{"github_variables-remove": self.FAILED}))
        self.assertEqual(p.status, "failed")
        self.assertNotIn("closes", p.outputs)
        self.assertIsNone(p.outputs["environment"])


class TestBeforeTheMerge(Out):
    FOLDER = ("Applying this after the merge removes the environment dev, with its GCP "
              "project, under confirmRemove.")
    OPEN = ("The service demo-web is open: project-apply confirm=yes closes it at once, "
            "before anything else.")

    def test_the_same_reads_and_nothing_removed(self):
        a = not_merged(addresses(answers(left=NAMES), OLD))
        merged, merged_calls = self.planned(addresses(answers(left=NAMES), OLD))
        p, c = self.planned(a)
        # (Stage 6.3c: after the merge hom, not declared, gets its one read; before it,
        # the repository's copy does not declare hom, so it gets none.)
        hom = ("gcp_environment-describe", {"project": "demo", "environment": "hom"})
        cloud = [x for x in merged_calls.calls if (x[0].startswith(("gcp", "cloudflare"))
                 or x[0] == "github_variables-remove") and x != hom]
        self.assertEqual([x for x in c.calls if x[0].startswith(("gcp", "cloudflare"))
                          or x[0] == "github_variables-remove"], cloud)
        self.assertEqual(self.rows(p)["declaration"], ("changed here", "propose"))
        self.assertNotIn("environment dev", self.rows(p))
        for key in ("removes", "removal", "closes"):
            self.assertNotIn(key, p.outputs)
        self.assertEqual(self.under(p), [self.FOLDER])
        self.assertEqual(skill.folder_removes_lines(p.reads), [self.FOLDER])
        self.assertEqual(p.outputs["environment"], {"name": "dev", "projectId": PID})

    def test_an_open_service_is_closed_at_once_and_the_database_is_said(self):
        copy_of = with_environment([dict(WEB, address="project", public=True,
                                         database=True)], ["acme"])
        a = not_merged(answers(**{"gcp_deploy-describe": described(web=["public"])}),
                       copy_of)
        p, _c = self.planned(a)
        self.assertEqual(p.outputs["closes"], ["web"])
        self.assertEqual(self.under(p), [
            self.OPEN, self.FOLDER,
            "Applying this after the merge removes the database demo_dev, after a copy "
            "kept 30 days, under confirmRemove.",
            "Its service is closed at once by this run."])
        self.assertNotIn("leftOpen", json.dumps(p.outputs))
        self.assertEqual(skill.left_open(p.reads), [])
        self.assertNotIn("The repository declares", "\n".join(skill.answer_lines(p)))
        self.assertNotIn("removes", p.outputs)
        # The hosts the change takes away are still told to project-apply.
        self.assertEqual(p.outputs["folderRemoves"], [TENANT, OLD])

    def test_every_open_service_is_closed_declared_public_or_not(self):
        a = not_merged(answers(services=("api", "old", "web"), **{
            "gcp_deploy-describe": described(api=["login"], old=None, web=[])}))
        p, _c = self.planned(a, out_decl([API, WEB]))
        self.assertEqual(p.outputs["closes"], ["api"])

    def test_a_change_proposed_or_held_still_reads_and_closes(self):
        for pull_request, folder, action in (
                ({"number": 7, "url": "https://github.com/example-org/demo/pull/7"},
                 "ready", "merge it"), (None, "needs-attention", "fix the folder")):
            a = not_merged(answers(**{"gcp_deploy-describe": described(web=["open"])}),
                           pull_request=pull_request)
            a["github_pull-request-open"]["outputs"]["folder"] = folder
            a["github_pull-request-open"]["pending"] = [
                {"item": "this folder needs attention", "reason": "manual", "how": "x"}]
            del a["go_setup"], a["github_ci-setup"]  # steps 8 and 15 are not run
            p, _c = self.planned(a)
            self.assertEqual(self.rows(p)["declaration"][1], action)
            self.assertEqual(p.outputs["closes"], ["web"])
            self.assertIn(self.OPEN, self.under(p))
            self.assertNotIn(self.FOLDER, self.under(p))
            self.assertNotIn("removes", p.outputs)

    def test_a_copy_without_environments_reads_nothing(self):
        a = not_merged(answers(), base.decl([WEB]))
        del a["gcp_environment-describe"], a["github_variables-remove"]
        p, _c = self.planned(a)
        self.assertEqual(self.under(p), [])
        self.assertNotIn("closes", p.outputs)

    def test_nothing_found_says_nothing(self):
        a = not_merged(answers(found=False))
        p, _c = self.planned(a)
        self.assertEqual(self.under(p), [])
        self.assertIsNone(p.outputs["environment"])

    def test_after_the_merge_an_open_service_is_still_closed(self):
        p, _c = self.planned(answers(**{"gcp_deploy-describe": described(web=["public"])}))
        self.assertEqual(p.outputs["closes"], ["web"])
        self.assertEqual(self.under(p)[0], self.OPEN)
        self.assertEqual(p.outputs["removes"], ["env:dev"])

    def test_read_cloud_counts_as_merged(self):
        a = answers(left=NAMES)
        a["github_pull-request-open"] = res(folder="ready", changed=["web/main.go"],
                                            openPullRequest=None)
        p, _c = self.planned(a)
        self.assertNotIn("removes", p.outputs)
        self.assertNotIn("github_variables-remove", _c.skills())
        p, _c = self.planned(copy.copy(a), args={"readCloud": "yes"})
        self.assertEqual(p.outputs["removes"], ["env:dev"])

    def test_a_folder_without_cloud_keeps_left_open(self):
        copy_of = with_environment()
        a = not_merged(answers(), copy_of)
        p, c = self.planned(a, base.decl([WEB]))
        self.assertEqual(skill.left_open(p.reads), ["web"])
        self.assertNotIn("gcp_environment-describe", c.skills())


class TestWrittenByHand(Out):
    def test_a_declaration_with_cloud_alone_proposes_the_removal_and_says_so(self):
        # Review focus 4: `cloud` and no `environments` written by hand, for a project
        # whose environment is alive: the plan proposes its removal, plainly, and
        # nothing is removed by a plan.
        a = addresses(answers(left=NAMES), OLD)
        p, c = self.planned(a, out_decl([API, WEB]))
        self.assertEqual(p.items[-1], ROW)
        self.assertTrue(self.under(p)[0].startswith("This plan removes the environment dev: "))
        self.assertTrue(self.under(p)[0].endswith(
            "project-apply runs it only with confirmRemove=env:dev."))
        self.assertEqual(p.outputs["removes"], ["env:dev"])
        for _n, args in c.calls:
            self.assertIn(args.get("mode", "plan"), ("plan",))

    def test_with_environments_declared_nothing_changes(self):
        a = base.everything()
        p, c = self.plan(base.decl([WEB], environments=True), a)
        for name in ("gcp_environment-remove", "github_variables-remove"):
            self.assertNotIn(name, c.skills())
        self.assertIsNone(p.reads.environment_out)
        self.assertNotIn("removal", p.outputs)



# ---------------------------------------------------------------------------
# Stage 6.3c: an environment after dev taken out (hom), read on its own fork.

HOM_PID = "aleogr-hom-demo-ab12"
HOM_NAMES = list(common.ci_secret_names("hom"))
HOM_OLD = "demo-hom.aleogr.dev"
HOM_ROW = ("environment hom", "taken out", "remove")
# Every word of dev that a call made for hom must never hold.
DEV_WORDS = ("aleogr-dev-", "demo_dev", "-dev.", "GCP_PROJECT_ID", "GCP_WIF_PROVIDER",
             "GCP_CI_ACCOUNT", "GCP_IMAGE_PATH")


def hom_project(found=True, labels=None, project_id=HOM_PID):
    """gcp_environment-describe of hom by its labels: found with its own labels (or
    `labels`), or not found."""
    if not found:
        return res(exists=False, projectId=None, billingLinked=False, enabledServices=[],
                   labels={})
    return res(exists=True, billingLinked=True, projectId=project_id,
               enabledServices=list(base.SERVICES),
               labels={"aleogr-project": "demo", "aleogr-environment": "hom"}
               if labels is None else labels)


def with_hom(describe, hom):
    """gcp_environment-describe answering hom with `hom` and every other call with
    `describe` (an answer or a function of the arguments)."""
    def answer(args):
        if args.get("environment") == "hom":
            return copy.deepcopy(hom)
        return describe(args) if callable(describe) else copy.deepcopy(describe)
    return answer


def by_environment(dev, hom):
    """An answer of github_variables-remove for each environment: dev's call names none
    (today's call), hom's names it."""
    def answer(args):
        return copy.deepcopy(hom if args.get("environment") == "hom" else dev)
    return answer


def hom_secrets(*found):
    return res("would-remove" if found else "unchanged",
               secrets=dict((n, "removable" if n in found else "absent")
                            for n in HOM_NAMES), removed=[])


def for_hom(args):
    """Whether a call is one of hom's reads: it names hom, its GCP project or its
    addresses."""
    return (args.get("environment") == "hom" or args.get("projectId") == HOM_PID
            or "-hom." in args.get("hosts", ""))


def routed(dev, hom):
    """Answers each skill with hom's answer for hom's calls and dev's for the others;
    a skill dev never calls answers with hom's."""
    def one(name):
        def answer(args):
            a = hom[name] if (name not in dev or for_hom(args)) else dev[name]
            return a(args) if callable(a) else copy.deepcopy(a)
        return answer
    return dict((name, one(name)) for name in set(dev) | set(hom))


class HomOut(Out):
    def declared(self, hom=None, **over):
        """dev declared and as declared (test_project_plan's everything()); hom not
        declared, its GCP project found by its labels with nothing but the project and
        its four CI secrets, unless `over` (hom's answers) says otherwise."""
        h = answers()
        h["gcp_environment-describe"] = hom_project() if hom is None else hom
        h["github_variables-remove"] = hom_secrets(*HOM_NAMES)
        h.update(over)
        if "gcp_address-list" in over or "cloudflare_record-list" in over:
            h = base.judged(h, "removable", "removable")
        dev = base.everything()
        dev["github_variables-remove"] = secrets()
        # The shared project by its own id (everything() answers every describe with
        # dev's), so that a name of dev in a call is never the fixture's.
        dev["gcp_environment-describe"] = projects(shared=True)
        self.write("# aleogr-ci 2 web:web:go:1.27 deploy=dev:web\n", ".github/workflows/ci.yml")
        return self.plan(base.decl([WEB], environments=True), routed(dev, h))

    def hom_calls(self, c):
        """The calls made after the one read of hom, up to step 15."""
        at = c.calls.index(("gcp_environment-describe",
                            {"project": "demo", "environment": "hom"}))
        names = c.skills()
        end = names.index("github_ci-setup")
        return c.calls[at:end]


class TestTheSentencesOfDev(unittest.TestCase):
    """Every name and sentence of 6.1c-2 is a function of the environment; with dev it
    is today's text, byte for byte."""

    def test_dev_is_todays_text(self):
        self.assertEqual(skill.TAKEN_OUT, "dev")
        self.assertEqual(skill.ENVIRONMENT_NAME, "env:dev")
        self.assertEqual(skill.ENVIRONMENT_ITEM, "environment dev")
        self.assertEqual(skill.TAKEN_OUT_STATE, "taken out")
        self.assertEqual(skill.ENVIRONMENT_REMOVES_LINE,
                         "This plan removes the environment dev: %sproject-apply runs it "
                         "only with confirmRemove=%s.")
        self.assertEqual(skill.ENVIRONMENT_FOLDER_LINE,
                         "Applying this after the merge removes the environment dev, with "
                         "its GCP project, under confirmRemove.")
        self.assertEqual(skill.ENVIRONMENT_OTHER_ID,
                         "The GCP project that carries the labels of the environment dev "
                         "of %s is not named as this tooling names it "
                         "(aleogr-dev-%s-<random>): nothing of it is read or removed.")
        self.assertEqual(skill.ENVIRONMENT_OTHER_LABELS,
                         "The GCP project %s does not carry the labels of the environment "
                         "dev of %s: nothing of it is read or removed.")
        self.assertEqual(skill.ENVIRONMENT_HOW,
                         "look at what the plan names of the environment dev: the tooling "
                         "never changes or removes what it did not make")

    def test_each_function_of_dev_is_its_constant(self):
        for f, constant in ((skill.environment_name, skill.ENVIRONMENT_NAME),
                            (skill.environment_item, skill.ENVIRONMENT_ITEM),
                            (skill.environment_removes_line, skill.ENVIRONMENT_REMOVES_LINE),
                            (skill.environment_folder_line, skill.ENVIRONMENT_FOLDER_LINE),
                            (skill.environment_other_id, skill.ENVIRONMENT_OTHER_ID),
                            (skill.environment_other_labels,
                             skill.ENVIRONMENT_OTHER_LABELS),
                            (skill.environment_how, skill.ENVIRONMENT_HOW)):
            self.assertEqual(f("dev"), constant)
            # Said of hom, the same words with hom for dev, and no dev in them.
            self.assertEqual(f("hom"), constant.replace("dev", "hom"))
            self.assertNotIn("dev", f("hom"))


class TestHomTakenOut(HomOut):
    def test_not_found_is_one_read_and_nothing_more(self):
        p, c = self.declared(hom=hom_project(found=False))
        hom = [x for x in c.calls if "hom" in json.dumps(x[1])]
        self.assertEqual(hom, [("gcp_environment-describe",
                                {"project": "demo", "environment": "hom"})])
        for name in ("gcp_environment-remove", "github_variables-remove"):
            self.assertNotIn(name, c.skills())
        self.assertNotIn("environments", p.outputs)
        self.assertNotIn("removes", p.outputs)
        self.assertEqual(p.taken_out, [])
        self.assertEqual((p.status, p.pending), ("unchanged", []))
        self.assertNotIn("hom", "\n".join(skill.answer_lines(p)))
        # The read comes after dev's, before step 15.
        names = c.skills()
        self.assertEqual(names[names.index("github_variables-set") + 1:],
                         ["gcp_environment-describe", "github_ci-setup"])

    def test_a_project_whose_labels_are_not_homs_is_not_found(self):
        plain, plain_calls = self.declared(hom=hom_project(found=False))
        for labels in ({"aleogr-project": "demo", "aleogr-environment": "dev"},
                       {"aleogr-project": "other", "aleogr-environment": "hom"}, {}):
            p, c = self.declared(hom=hom_project(labels=labels))
            self.assertEqual(c.calls, plain_calls.calls)
            self.assertEqual((p.items, p.outputs, p.pending),
                             (plain.items, plain.outputs, plain.pending))
            self.assertEqual(skill.answer_lines(p), skill.answer_lines(plain))

    def test_found_the_row_the_lines_and_the_entry(self):
        p, c = self.declared()
        self.assertEqual(p.items[-1], HOM_ROW)
        self.assertEqual(p.taken_out, ["hom"])
        under = self.under(p)
        self.assertEqual(under, [
            "In hom:",
            "This plan removes the environment hom: the CI secrets of the repository and "
            "the GCP project %s, with every service, account and image in it: "
            "project-apply runs it only with confirmRemove=env:hom." % HOM_PID, THIRTY])
        self.assertEqual(p.outputs["removes"], ["env:hom"])
        self.assertEqual(p.outputs["environments"], {"hom": {
            "declared": False, "environment": {"name": "hom", "projectId": HOM_PID},
            "removes": ["env:hom"],
            "removal": {"pieces": {}, "database": None, "start": False,
                        "environment": {"name": "hom", "hosts": [], "pieces": {},
                                        "secrets": HOM_NAMES, "project": "removable"}},
            "notDeclared": [], "closes": []}})
        # dev's own block is untouched.
        self.assertEqual(p.outputs["environment"], {"name": "dev", "projectId": PID})
        self.assertNotIn("removal", p.outputs)
        self.assertEqual(p.environments, ["dev"])
        # Its plan, for project-apply: its fork, its row, its entry.
        o = p.out_of("hom")
        self.assertEqual(o.reads.env, "hom")
        self.assertEqual(o.outputs, p.outputs["environments"]["hom"])
        self.assertEqual(o.items[-1], HOM_ROW)
        self.assertEqual(o.status, "would-update")
        with self.assertRaises(ValueError):
            p.out_of("dev")

    def test_no_argument_of_a_call_for_hom_holds_a_name_of_dev(self):
        p, c = self.declared(**{
            "gcp_address-list": base.listed(HOM_OLD),
            "cloudflare_record-list": base.marked((HOM_OLD, "CNAME")),
            "gcp-cloud-sql_access-remove": base.access_removing(
                {"web": "removable"}, {"web": "removable"}, "running"),
            "gcp-cloud-sql_database-remove": base.database_removing("removable")})
        calls = self.hom_calls(c)
        self.assertEqual([n for n, _a in calls], [
            "gcp_environment-describe", "gcp_environment-describe", "gcp_address-list",
            "cloudflare_record-list", "gcp_address-remove", "cloudflare_record-remove",
            "gcp_deploy-list",
            "gcp_deploy-describe", "gcp-cloud-sql_access-remove",
            "gcp-cloud-sql_access-remove", "gcp-cloud-sql_database-remove",
            "gcp_environment-remove", "github_variables-remove"])
        for name, args in calls:
            for value in args.values():
                for word in DEV_WORDS:
                    self.assertNotIn(word, value, (name, args))
            self.assertNotEqual(args.get("environment"), "dev", (name, args))
            if "projectId" in args:
                self.assertIn(args["projectId"], (HOM_PID, SHARED), (name, args))
        environment = [args for name, args in calls if "environment" in args
                       and "platform" not in args]
        self.assertTrue(all(x["environment"] == "hom" for x in environment))
        self.assertEqual([args for name, args in calls
                          if name == "github_variables-remove"],
                         [{"owner": "example-org", "name": "demo", "environment": "hom",
                           "mode": "plan"}])
        self.assertEqual(p.outputs["removes"], ["env:hom", "demo_hom"])
        self.assertEqual(p.outputs["environments"]["hom"]["removal"]["environment"]["pieces"],
                         {"web": ["roles", "user"]})
        # dev's own call of the secrets is today's: no environment.
        self.assertNotIn(("github_variables-remove", {"owner": "example-org", "name": "demo",
                                                      "mode": "plan"}), c.calls)

    def test_a_record_of_dev_is_never_told_in_homs_removal(self):
        p, c = self.declared(**{
            "gcp_address-list": base.listed(),
            "cloudflare_record-list": base.marked((HOM_OLD, "CNAME"),
                                                  ("demo-old-dev.aleogr.dev", "CNAME"),
                                                  ("demo-old.aleogr.dev", "CNAME"))})
        v = p.out_of("hom").reads
        self.assertEqual([x["host"] for x in skill.not_declared_found(v)], [HOM_OLD])
        for name, args in self.hom_calls(c):
            self.assertNotIn("demo-old", json.dumps(args), name)

    def test_the_secrets_are_judged_by_homs_four_names(self):
        # dev's four names in hom's answer are not the skill's: a failed read.
        p, _c = self.declared(**{"github_variables-remove": secrets(*NAMES)})
        self.assertEqual(p.status, "failed")
        self.assertEqual(p.failure.item, "environment hom")
        self.assertTrue(p.failure.sentence.startswith("In hom: "))

    def test_a_failed_read_fails_the_plan_with_the_item_environment_hom(self):
        p, c = self.declared(hom=res("failed", answer=["The GCP projects could not be "
                                                       "listed: denied."], exists=None))
        self.assertEqual(p.status, "failed")
        self.assertEqual(p.failure.item, "environment hom")
        self.assertEqual(p.failure.sentence,
                         "In hom: The GCP projects could not be listed: denied.")
        self.assertEqual(p.items, [])
        self.assertNotIn("github_ci-setup", c.skills())

    def test_an_id_that_is_not_homs_reads_nothing_more(self):
        p, c = self.declared(hom=hom_project(project_id="demo-hom-other-x1"))
        self.assertEqual(p.failure.sentence, "In hom: " + skill.environment_other_id(
            "hom") % ("demo", "demo"))
        self.assertEqual(p.failure.item, "environment hom")
        self.assertEqual([n for n, _a in self.hom_calls_failed(c)],
                         ["gcp_environment-describe"])

    def hom_calls_failed(self, c):
        at = c.calls.index(("gcp_environment-describe",
                            {"project": "demo", "environment": "hom"}))
        return c.calls[at:]


class TestBothTakenOut(Out):
    def test_two_rows_two_names_and_the_order_of_removes(self):
        a = answers(left=NAMES)
        a["gcp_environment-describe"] = with_hom(projects(), hom_project())
        a["gcp-cloud-sql_access-remove"] = base.access_removing(
            {"web": "removable"}, {"web": "removable"}, "running")
        a["gcp-cloud-sql_database-remove"] = base.database_removing("removable")
        a["github_variables-remove"] = by_environment(secrets(*NAMES),
                                                      hom_secrets(*HOM_NAMES))
        a = addresses(a, OLD)
        p, c = self.planned(a)
        self.assertEqual(p.items[-2:], [ROW, HOM_ROW])
        whole = ["env:dev", "env:hom", "demo_dev", "demo_hom"]
        self.assertEqual(p.outputs["removes"], whole)
        self.assertEqual(skill.confirmed_removes(p.reads), whole)
        self.assertEqual(p.outputs["environments"]["hom"]["removes"], ["env:hom", "demo_hom"])
        # dev's block keeps its shape and its content but `removes`, the whole.
        self.assertEqual(p.outputs["removal"]["environment"]["name"], "dev")
        self.assertEqual(p.outputs["environment"], {"name": "dev", "projectId": PID})
        under = self.under(p)
        self.assertEqual(under[0], "In dev:")
        self.assertIn("In hom:", under)
        self.assertTrue(under[under.index("In hom:") + 1].startswith(
            "This plan removes the environment hom: "))
        self.assertTrue(all(line.endswith("confirmRemove=%s." % ",".join(whole))
                            for line in under if "confirmRemove=env" in line))
        # Each removal's reads name its own environment only.
        dev_args = [x for n, x in c.calls if n == "gcp_environment-remove"]
        self.assertEqual([x["environment"] for x in dev_args], ["dev", "hom"])
        self.assertEqual([x["projectId"] for x in dev_args], [PID, HOM_PID])

    def test_union_removes_order(self):
        # environments first (dev before hom), then components, databases, hosts.
        r = skill.Reads({})
        r.decl = skill.Declaration(base.decl([WEB], environments=True))

        class View(object):
            def __init__(self, env, out, entries):
                self.env, self.environment_out, self.entries = env, out, entries
        views = [View("dev", None, ["api", "demo_dev", "a.aleogr.dev"]),
                 View("hom", skill.MERGED, ["env:hom", "demo_hom"])]
        saved = (skill.removal_entries, skill.removed_components, skill.access_removed,
                 skill.database_removed, skill.removes)
        try:
            skill.removal_entries = lambda v: v.entries
            skill.removed_components = lambda v: ["api"] if v.env == "dev" else []
            skill.access_removed = lambda v: []
            skill.database_removed = lambda v: "demo_dev" if v.env == "dev" else "demo_hom"
            skill.removes = lambda v: ["a.aleogr.dev"] if v.env == "dev" else []
            self.assertEqual(skill.union_removes(views),
                             ["env:hom", "api", "demo_dev", "demo_hom", "a.aleogr.dev"])
        finally:
            (skill.removal_entries, skill.removed_components, skill.access_removed,
             skill.database_removed, skill.removes) = saved


if __name__ == "__main__":
    unittest.main()
