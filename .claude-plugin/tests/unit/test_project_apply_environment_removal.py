"""Unit tests of project-apply, stage 6.1c-2: confirmRemove of an environment taken out
(`env:dev`), the close at once of its open services, and its removal in its order: the
addresses, the start of a stopped instance, the database (its copy read back first),
the database users, each account's roles, the repository's CI secrets, and, last and
only by the gate, the GCP project itself. The roles go last of the database's pieces:
they are the evidence, readable while the instance is stopped, that the environment
used the database, so a run cut or halted before them leaves them and the next plan
proposes the database and the users again (the owner's call of 2026-12-05).

The gate is the heart of it: gcp_environment-remove mode=apply is invoked only when, in
this run, every address ended removed or absent, every account's roles and user ended
removed or absent, the database ended removed or absent (or was never proposed) and the
four secrets ended removed or absent, and only when the first plan read the project
`removable`. One test per piece that holds the project, in the run that removes and in
a run that goes on after a cut.

The fakes are test_project_apply's: fake plans (with a real Declaration) and canned
results of the skills invoked. No command and no provider runs.
"""

import copy
import os
import sys
import unittest

sys.dont_write_bytecode = True

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from helpers import load_skill  # noqa: E402
from test_project_apply import (  # noqa: E402
    DECL, PID, PP, ROWS, SHARED, SHARED_OK, FakeCtx, FakePlan, Harness, names, res, skill)
from test_project_apply import REMOVAL_VALUES, mappings_removed, records_removed  # noqa: E402
from test_project_apply_database_removal import (  # noqa: E402
    COPY, DB, UNTIL, WAIT_RUNNING, WAIT_STARTING, access, called_with, database)

ENV = "env:dev"
API_HOST = "demo-api-dev.aleogr.dev"
WEB_HOST = "demo-dev.aleogr.dev"
HOSTS = (API_HOST, WEB_HOST)
SECRETS = ["GCP_PROJECT_ID", "GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT", "GCP_IMAGE_PATH"]
BOTH = "%s,%s" % (ENV, DB)
# The declaration of an environment taken out: `cloud`, no `environments`, and no
# component with an address, `public` or the database.
OUT = dict((k, v) for k, v in DECL.items() if k != "environments")
OUT["components"] = [{"name": "api", "stack": "go", "path": "services/api",
                      "version": "1.27"},
                     {"name": "web", "stack": "go", "path": "web", "version": "1.27"}]
OUT_ROWS = [r for r in ROWS if r[0] in ("repository", "settings", "visibility",
                                        "declaration", "components", "ci", "protection")]
TAKEN_OUT = ("environment dev", "taken out", "remove")
WEB = {"web": ["roles", "user"]}


def eplan(hosts=HOSTS, pieces=None, database_=DB, start=False, secrets=None,
          project="removable", when="merged", decl=None, not_declared=None, closes=None,
          rows=None, removes=None, project_id=PID, copy_db=()):
    """A plan of the merged declaration OUT that removes the environment dev: the one
    row, `removes`, `removal` (with `environment`), `environment` and `notDeclared`."""
    pieces = copy.deepcopy(WEB) if pieces is None else pieces
    secrets = list(SECRETS) if secrets is None else secrets
    if not_declared is None:
        not_declared = [{"host": h, "mapping": True, "record": "CNAME",
                         "removal": "removable"} for h in sorted(hosts)]
    o = dict(notDeclared=not_declared, repositoryDatabaseComponents=list(copy_db),
             repositoryEnvironments=[], database=None, urls=None,
             environment={"name": "dev", "projectId": project_id} if project_id else None)
    if closes:
        o["closes"] = list(closes)
    p = FakePlan(rows=list(OUT_ROWS) + [TAKEN_OUT] if rows is None else rows,
                 decl=decl or OUT, **o)
    if removes is None:
        removes = [ENV] + ([database_] if database_ else [])
    if removes:
        p.outputs["removes"] = list(removes)
        p.outputs["removal"] = {
            "pieces": {}, "database": database_, "start": start,
            "environment": {"name": "dev", "hosts": sorted(hosts),
                            "pieces": copy.deepcopy(pieces), "secrets": secrets,
                            "project": project}}
    p.reads.values.update(REMOVAL_VALUES)
    p.reads.environment_out = when
    p.reads.repository_components = [{"name": "api", "database": "api" in copy_db},
                                     {"name": "web", "database": "web" in copy_db}]
    p.reads.repository_environments = []
    return p


def nothing_left():
    """The closing plan of a removal that removed everything: no row of it."""
    p = FakePlan(rows=list(OUT_ROWS), decl=OUT, database=None, urls=None, environment=None,
                 repositoryEnvironments=[], repositoryDatabaseComponents=[])
    p.reads.values.update(REMOVAL_VALUES)
    p.reads.environment_out = "merged"
    return p


def secrets_removed(states=None, status=None, answer=()):
    """github_variables-remove: {name: state}."""
    states = dict((n, "removed") for n in SECRETS) if states is None else states
    words = list(states.values())
    if status is None:
        status = ("failed" if set(words) & {"failed", "removable"} else "removed"
                  if "removed" in words else "unchanged")
    return res(status, answer=answer, secrets=dict(states),
               removed=[n for n in SECRETS if states.get(n) == "removed"])


def project_removed(status="removed", state="removed", answer=(), findings=(), pid=PID):
    """gcp_environment-remove mode=apply."""
    if status == "removed" and not answer:
        answer = [skill.PROJECT_REMOVED_LINE % pid, skill.UNDELETE_LINE % (pid, pid)]
    return res(status, answer=answer, projectId=pid, state=state, findings=list(findings),
               sharedRoles=[])


def answers(**over):
    a = {"gcp_environment-describe": SHARED_OK,
         "cloudflare_record-remove": records_removed(dict((h, "removed") for h in HOSTS)),
         "gcp_address-remove": mappings_removed(dict((h, "removed") for h in HOSTS)),
         "gcp-cloud-sql_access-remove": [access("users", {"web": "removed"}),
                                         access("roles", {"web": "removed"})],
         "gcp-cloud-sql_database-remove": [database()],
         "github_variables-remove": secrets_removed(),
         "gcp_environment-remove": project_removed(),
         "gcp-cloud-sql_instance-switch-setup": res(ready=True),
         "gcp-cloud-sql_instance-start": res("updated", state="starting"),
         "gcp_deploy-setup": res("unchanged", closeOnly=True, closed=[], toClose=[])}
    a.update(over)
    return a


def run(plan=None, a=None, args=None, last=None, **kw):
    return Harness([plan or eplan(), last or nothing_left()],
                   answers() if a is None else a,
                   args={"confirmRemove": BOTH} if args is None else args, **kw).run()


def deleted(h):
    """The calls of gcp_environment-remove in mode=apply: the project's delete."""
    return [c for c in called_with(h, "gcp_environment-remove") if c.get("mode") == "apply"]


WHOLE_ORDER = ["gcp_environment-describe", "cloudflare_record-remove", "gcp_address-remove",
               "gcp-cloud-sql_database-remove", "gcp-cloud-sql_access-remove",
               "gcp-cloud-sql_access-remove", "github_variables-remove",
               "gcp_environment-remove"]


def parts(h, mode="apply"):
    """The parts gcp-cloud-sql_access-remove was invoked with in `mode`, in order."""
    return [c["part"] for c in called_with(h, "gcp-cloud-sql_access-remove")
            if c["mode"] == mode]
ENV_ITEM = "removal: %s" % ENV
REMOVED_HOSTS = skill.REMOVED_SENTENCE % PP.addresses_text(sorted(HOSTS))


class TestConfirmRemoveOfAnEnvironment(unittest.TestCase):
    def test_env_then_a_name_is_an_environment(self):
        self.assertEqual(skill.remove_argument("env:dev"), [ENV])
        self.assertEqual(skill.remove_argument("demo_dev,env:dev"), [ENV, DB])
        self.assertTrue(skill.is_removal_name(ENV))
        for bad in ("env:", "env:test", "env:Dev", "env:dev:x", "env:dev,env:dev", "ENV:dev",
                    "env:dev.x", "env:demo_dev", ":dev"):
            self.assertIsNone(skill.remove_argument(bad), bad)
            self.assertEqual(skill.validate_args({"confirmRemove": bad}),
                             skill.REMOVE_INVALID)

    def test_the_order_environments_components_databases_hosts(self):
        self.assertEqual(
            skill.removal_order([WEB_HOST, DB, "web", ENV, "api", "env:prd"]),
            [ENV, "env:prd", "api", "web", DB, WEB_HOST])
        self.assertEqual(skill.remove_argument("%s,web,%s,%s" % (WEB_HOST, DB, ENV)),
                         [ENV, "web", DB, WEB_HOST])

    def test_the_name_is_the_plans(self):
        self.assertEqual(ENV, PP.ENVIRONMENT_NAME)
        self.assertEqual(skill.removal_text([ENV, DB]),
                         "the environment dev and the database demo_dev")

    def test_the_sentences_that_list_what_it_may_name_gain_environments(self):
        for sentence in (skill.ARGUMENT_UNKNOWN, skill.REMOVE_INVALID, skill.ARGUMENTS_HOW):
            self.assertIn("environment", sentence)

    def test_a_wrong_or_partial_confirm_remove_removes_nothing(self):
        # The environment without the database the plan names, the database alone,
        # another environment, a component or a host beside it: nothing is invoked.
        for given in (ENV, DB, "env:prd,%s" % DB, "%s,web,%s" % (ENV, DB),
                      "%s,%s,%s" % (ENV, DB, WEB_HOST), "web", "%s,demo_hom" % ENV):
            h = run(args={"confirmRemove": given})
            self.assertEqual(h.calls, [], given)
            self.assertEqual(h.block["status"], "failed", given)
            self.assertEqual(h.block["pending"][0]["how"],
                             "/aleogr:project-apply confirmRemove=%s" % BOTH)
            self.assertIsNone(h.carry["removal"])

    def test_with_the_database_named_when_the_plan_names_none(self):
        h = run(eplan(database_=None), args={"confirmRemove": BOTH})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.CONFIRM_REMOVE_NOT_EXACT % (BOTH, ENV), h.lines)

    def test_without_it_nothing_is_removed_and_the_command_is_exact(self):
        for args in ({}, {"confirm": "yes"}):
            h = run(eplan(start=True), args=args, last=eplan(start=True))
            self.assertEqual(h.calls, [], args)
            self.assertEqual(h.block["status"], "pending")
            self.assertIn(skill.item("confirm remove %s, %s" % (ENV, DB),
                                     "/aleogr:project-apply confirmRemove=%s" % BOTH),
                          h.block["pending"])
            self.assertEqual([x for x in h.block["pending"]
                              if x["item"] in ("confirm", "environment dev")], [], args)
        self.assertIn("Nothing was removed: removing the environment dev and the database "
                      "demo_dev waits for its confirmation.", h.lines)
        self.assertNotIn("With confirm=yes, this run makes in Google Cloud: .", h.lines)

    def test_before_the_merge_nothing_is_removed_under_any_name(self):
        # The proposing run's plan lists no `removes`: confirmRemove has nothing to name.
        p = eplan(when="proposed", removes=[], rows=[
            (n, "changed here", "propose") if n == "declaration" else (n, s, a)
            for n, s, a in OUT_ROWS])
        h = run(p, args={"confirmRemove": ENV})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.CONFIRM_REMOVE_NOT_NEEDED % ENV, h.lines)


class TestClosingAtOnce(unittest.TestCase):
    CLOSED = res("updated", closeOnly=True, closed=["web"], toClose=[], missing=[])
    PR = res("created", pullRequest={"number": 7, "url": "https://x/pull/7"})

    def proposed(self, **over):
        return eplan(when="proposed", removes=[], closes=["web"], rows=[
            (n, "changed here", "propose") if n == "declaration" else (n, s, a)
            for n, s, a in OUT_ROWS], **over)

    def test_before_the_merge_any_confirmed_run_closes_first(self):
        h = run(self.proposed(), answers(**{"gcp_deploy-setup": self.CLOSED,
                                            "github_pull-request-open": self.PR}),
                args={"confirm": "yes"})
        self.assertEqual(names(h)[:1], ["gcp_deploy-setup"])
        self.assertEqual(h.calls[0], ("gcp_deploy-setup", {
            "projectId": PID, "project": "demo", "environment": "dev",
            "region": "us-central1", "components": "web", "closeOnly": "yes",
            "mode": "apply"}, False))
        self.assertIn("gcp_deploy-setup closeOnly=yes: updated", h.lines)
        self.assertIn(skill.ENVIRONMENT_CLOSED % "the service of web", h.lines)
        self.assertEqual(h.carry["closedAtOnce"], ["web"])
        self.assertTrue(h.carry["closeDone"])
        self.assertIn("github_pull-request-open", names(h))

    def test_after_the_merge_it_closes_before_the_stop_that_waits_for_confirm_remove(self):
        p = eplan(closes=["api", "web"])
        h = run(p, answers(**{"gcp_deploy-setup": res(
            "updated", closeOnly=True, closed=["api", "web"], toClose=[])}),
            args={"confirm": "yes"}, last=eplan())
        self.assertEqual(names(h), ["gcp_deploy-setup"])
        self.assertEqual(h.calls[0][1]["components"], "api,web")
        self.assertNotIn("public", h.calls[0][1])
        self.assertEqual(h.block["status"], "pending")
        self.assertIn(skill.ENVIRONMENT_CLOSED % "the service of api and the service of web",
                      h.lines)
        self.assertNotIn(skill.CLOSED_AT_ONCE % "the service of api and the service of web",
                         h.lines)
        self.assertIn("Nothing was removed: removing the environment dev and the database "
                      "demo_dev waits for its confirmation.", h.lines)

    def test_it_closes_before_a_wrong_confirm_remove_ends_the_run(self):
        h = run(eplan(closes=["web"]), answers(**{"gcp_deploy-setup": self.CLOSED}),
                args={"confirmRemove": ENV})
        self.assertEqual(names(h), ["gcp_deploy-setup"])
        self.assertEqual(h.block["status"], "updated")
        self.assertIn((skill.CONFIRM_REMOVE_NOT_EXACT % (ENV, "%s, %s" % (ENV, DB))).replace(
            "nothing was changed", "nothing else was changed"), h.lines)

    def test_it_closes_before_the_removal(self):
        h = run(eplan(closes=["web"]), answers(**{"gcp_deploy-setup": self.CLOSED}))
        self.assertEqual(names(h), ["gcp_deploy-setup"] + WHOLE_ORDER)

    def test_with_no_confirmation_nothing_is_closed(self):
        h = run(eplan(closes=["web"]), args={}, last=eplan(closes=["web"]))
        self.assertEqual(h.calls, [])

    def test_a_pass_that_does_not_end_well_ends_the_run(self):
        still = res("failed", answer=["The service demo-web is still open."], closeOnly=True,
                    closed=[], toClose=["web"])
        for args in ({"confirm": "yes"}, {"confirmRemove": BOTH}):
            h = run(eplan(closes=["web"]), answers(**{"gcp_deploy-setup": still}), args=args)
            self.assertEqual(names(h), ["gcp_deploy-setup"], args)
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(skill.CLOSE_NOT_DONE % "web", h.lines)

    def test_a_project_the_plan_does_not_name_or_another_s_is_never_passed(self):
        for pid in (None, SHARED, "aleogr-dev-other-ab12", "aleogr-hom-demo-ab12"):
            h = run(eplan(closes=["web"], project_id=pid), args={"confirm": "yes"})
            self.assertEqual(h.calls, [], pid)
            self.assertEqual(h.block["status"], "failed")
            self.assertIn(skill.CLOSE_NOT_DONE % "web", h.lines)

    def test_it_is_done_once_a_run(self):
        carry = skill.new_carry()
        carry.update(closeDone=True, closedAtOnce=["web"], changed=True, cloudChanged=True)
        h = run(eplan(closes=["web"]), args={"confirm": "yes"}, carry=carry, last=eplan())
        self.assertEqual(h.calls, [])
        self.assertIn(skill.ENVIRONMENT_CLOSED % "the service of web", h.lines)


class TestClosingOnAFailedPlan(unittest.TestCase):
    """The plan of an environment taken out failed after it read the services (the
    project's check, or the names of the secrets): it still names the open ones, and a
    confirmed run closes them before it ends on that failure. Nothing else runs."""
    CLOSED = TestClosingAtOnce.CLOSED
    SENTENCE = "The check of the GCP project failed."

    def failed(self, closes=("web",), when="merged", **over):
        p = eplan(when=when, removes=[], closes=closes, rows=[], **over)
        p.reads.failure = PP.Failure(self.SENTENCE, "environment dev", "run it again",
                                     called=True)
        return p

    def test_a_confirmed_run_closes_and_then_ends_on_the_failure(self):
        for args in ({"confirm": "yes"}, {"confirmRemove": BOTH}, {"confirmRemove": ENV}):
            for when in ("merged", "proposed"):
                h = run(self.failed(when=when), answers(**{"gcp_deploy-setup": self.CLOSED}),
                        args=args)
                self.assertEqual(h.calls, [("gcp_deploy-setup", {
                    "projectId": PID, "project": "demo", "environment": "dev",
                    "region": "us-central1", "components": "web", "closeOnly": "yes",
                    "mode": "apply"}, False)], (args, when))
                self.assertIn(skill.ENVIRONMENT_CLOSED % "the service of web", h.lines)
                self.assertIn("<table>", h.lines)  # the failed plan's own sentence
                self.assertEqual(h.carry["closedAtOnce"], ["web"])
                self.assertEqual([x["item"] for x in h.block["pending"]],
                                 ["environment dev"])
                # The run changed something (it closed), and nothing was removed.
                self.assertEqual(h.block["status"], "updated")
                self.assertIsNone(h.carry["removal"])

    def test_a_failure_of_the_plans_own_ends_the_same_way(self):
        p = self.failed()
        p.reads.failure = PP.Failure(self.SENTENCE, "ci secrets", "run it again")
        p.pending = [skill.item("ci secrets", "run it again")]
        h = run(p, answers(**{"gcp_deploy-setup": self.CLOSED}), args={"confirm": "yes"})
        self.assertEqual(names(h), ["gcp_deploy-setup"])
        self.assertEqual(h.block["pending"], p.pending)

    def test_with_no_confirmation_nothing_is_closed(self):
        h = run(self.failed(), args={})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")

    def test_a_failed_plan_that_names_no_open_service_runs_nothing(self):
        h = run(self.failed(closes=()), args={"confirmRemove": BOTH})
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")

    def test_a_pass_that_does_not_end_well_says_so(self):
        still = res("failed", answer=["The service demo-web is still open."], closeOnly=True,
                    closed=[], toClose=["web"])
        h = run(self.failed(), answers(**{"gcp_deploy-setup": still}),
                args={"confirm": "yes"})
        self.assertEqual(names(h), ["gcp_deploy-setup"])
        self.assertEqual(h.block["status"], "failed")
        self.assertIn(skill.CLOSE_NOT_DONE % "web", h.lines)

    def test_a_project_that_is_not_the_environments_is_never_passed(self):
        for pid in (None, SHARED, "aleogr-dev-other-ab12"):
            h = run(self.failed(project_id=pid), args={"confirm": "yes"})
            self.assertEqual(h.calls, [], pid)
            self.assertEqual(h.block["status"], "failed")

    def test_a_failed_plan_of_a_declaration_with_environments_closes_nothing(self):
        p = FakePlan(failure=PP.Failure(self.SENTENCE, "registry", "x"), closes=["web"])
        h = Harness([p], answers(), args={"confirm": "yes"}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")


class TestTheOrder(unittest.TestCase):
    def test_the_whole_environment(self):
        h = run()
        self.assertEqual(names(h), WHOLE_ORDER)
        record, mapping = h.called("cloudflare_record-remove")[0][1], h.called(
            "gcp_address-remove")[0][1]
        self.assertEqual(record["hosts"], ",".join(HOSTS))
        self.assertEqual((mapping["hosts"], mapping["projectId"]), (",".join(HOSTS), PID))
        users, roles = called_with(h, "gcp-cloud-sql_access-remove")
        self.assertEqual((roles["part"], roles["components"], roles["mode"],
                          roles["projectId"], roles["sharedProjectId"]),
                         ("roles", "web", "apply", PID, SHARED))
        self.assertEqual((users["part"], users["components"], users["mode"]),
                         ("users", "web", "apply"))
        self.assertEqual(h.called("github_variables-remove")[0], (
            "github_variables-remove", {"owner": "example-org", "name": "demo",
                                        "mode": "apply"}, False))
        self.assertEqual(deleted(h), [{
            "projectId": PID, "project": "demo", "environment": "dev",
            "region": "us-central1", "services": "run.googleapis.com,sqladmin.googleapis.com",
            "sharedProjectId": SHARED, "mode": "apply"}])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"], [])

    def test_no_service_account_or_image_is_removed_piece_by_piece(self):
        h = run()
        self.assertEqual(h.called("gcp_deploy-remove"), [])
        self.assertEqual(h.called("gcp-artifact-registry_images-remove"), [])

    def test_the_answer(self):
        h = run()
        for line in ("cloudflare_record-remove: removed", "gcp_address-remove: removed",
                     "gcp-cloud-sql_access-remove: removed",
                     "gcp-cloud-sql_database-remove: removed",
                     "github_variables-remove: removed", "gcp_environment-remove: removed",
                     REMOVED_HOSTS,
                     "The database access of web was removed: its roles and its database "
                     "user.",
                     "Removed the database demo_dev.",
                     skill.COPY_LINE % (DB, COPY, UNTIL), skill.RESTORE_LINE,
                     skill.RESTORE_CREATE % (DB, "aleogr-shared"),
                     skill.RESTORE_IMPORT % ("aleogr-shared", COPY, DB),
                     "The CI secrets of the repository were removed: %s." % ", ".join(SECRETS),
                     "Removed the GCP project %s." % PID,
                     "Google keeps the GCP project %s for 30 days: gcloud projects undelete "
                     "%s brings it back in that time. An environment declared again gets a "
                     "new GCP project." % (PID, PID)):
            self.assertIn(line, h.lines)
        # No shared project id in the answer.
        self.assertFalse([l for l in h.lines if SHARED in l])

    def test_the_undelete_line_is_the_skills(self):
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                            "plugins", "aleogr-cloud-gcp", "scripts", "skills",
                            "gcp_environment_remove.py")
        spec = importlib.util.spec_from_file_location("gcp_environment_remove_x", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(skill.UNDELETE_LINE, module.UNDELETE_LINE)
        self.assertEqual(skill.PROJECT_REMOVED_LINE, module.REMOVED_LINE)

    def test_the_start_of_a_stopped_instance_under_the_environments_name(self):
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_STARTING, WAIT_RUNNING, database()]}))
        self.assertEqual(names(h), [
            "gcp_environment-describe", "cloudflare_record-remove", "gcp_address-remove",
            "gcp-cloud-sql_instance-switch-setup",
            "gcp-cloud-sql_instance-start", "gcp-cloud-sql_database-remove",
            "gcp-cloud-sql_database-remove", "gcp-cloud-sql_database-remove",
            "gcp-cloud-sql_access-remove", "gcp-cloud-sql_access-remove",
            "github_variables-remove", "gcp_environment-remove"])
        self.assertEqual(parts(h), ["users", "roles"])
        self.assertIn(skill.START_SENTENCE, h.lines)
        self.assertEqual(h.block["cost"], skill.STARTED_COST)

    def test_a_user_alone_starts_the_instance_with_no_database_named(self):
        # No database is proposed and a user may exist: the start is the environment's.
        h = run(eplan(database_=None, start=True), answers(**{
            "gcp-cloud-sql_access-remove": [
                access("users", {"web": "removable"}), access("users", {"web": "removed"}),
                access("roles", {"web": "removed"})]}),
            args={"confirmRemove": ENV})
        self.assertEqual(parts(h), ["users", "roles"])
        self.assertEqual(len(h.called("gcp-cloud-sql_instance-start")), 1)
        self.assertEqual(h.called("gcp-cloud-sql_database-remove"), [])
        self.assertEqual(len(deleted(h)), 1)

    def test_no_start_when_the_plan_asked_for_none(self):
        h = run()
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(h.called("gcp-cloud-sql_instance-switch-setup"), [])

    def test_seven_hosts_go_five_a_call(self):
        hosts = tuple("demo-t%d-dev.aleogr.dev" % n for n in range(1, 8))
        states = dict((h, "removed") for h in hosts)
        h = run(eplan(hosts=hosts), answers(**{
            "cloudflare_record-remove": [records_removed(dict(list(states.items())[:5])),
                                         records_removed(dict(list(states.items())[5:]))],
            "gcp_address-remove": [mappings_removed(dict(list(states.items())[:5])),
                                   mappings_removed(dict(list(states.items())[5:]))]}))
        self.assertEqual([len(c[1]["hosts"].split(","))
                          for c in h.called("cloudflare_record-remove")], [5, 2])
        self.assertEqual(names(h)[1:5], ["cloudflare_record-remove", "gcp_address-remove",
                                         "cloudflare_record-remove", "gcp_address-remove"])
        self.assertEqual(len(deleted(h)), 1)

    def test_only_the_secrets_are_left(self):
        # The GCP project is gone (or was never there): the secrets alone, and neither
        # the shared project nor the project's skill is asked for anything.
        p = eplan(hosts=(), pieces={}, database_=None, project="absent", project_id=None)
        h = run(p, args={"confirmRemove": ENV})
        self.assertEqual(names(h), ["github_variables-remove"])
        self.assertEqual(h.block["status"], "updated")
        self.assertEqual(h.block["pending"], [])

    def test_only_the_project_is_left(self):
        # Nothing outside it was found: the secrets are read (mode=plan), then the delete.
        none = secrets_removed(dict((n, "absent") for n in SECRETS))
        p = eplan(hosts=(), pieces={}, database_=None, secrets=[])
        h = run(p, answers(**{"github_variables-remove": none}), args={"confirmRemove": ENV})
        self.assertEqual(names(h), ["gcp_environment-describe", "github_variables-remove",
                                    "gcp_environment-remove"])
        self.assertEqual(h.called("github_variables-remove")[0][1:], (
            {"owner": "example-org", "name": "demo", "mode": "plan"}, True))
        self.assertEqual(len(deleted(h)), 1)


class TestTheRolesGoLast(unittest.TestCase):
    """The roles of the environment's accounts on the shared project are the evidence,
    readable while the instance is stopped, that the environment used the database.
    They are removed after the database and the users, so that a run cut or halted
    anywhere before them leaves them, and the next plan proposes the database, the
    users and the start again: the GCP project is never deleted with the database or a
    user left and nothing pointing at them."""

    def nothing_past_the_halt(self, h):
        """The run halted before the database: the roles are still there, and nothing
        of the secrets or of the project was asked for."""
        self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])
        self.assertEqual([c for c in called_with(h, "gcp-cloud-sql_database-remove")
                          if c["mode"] == "apply"], [])
        self.assertEqual(h.called("github_variables-remove"), [])
        self.assertEqual(h.called("gcp_environment-remove"), [])
        R = h.carry["removal"]
        self.assertEqual((R["gone"], R["usersGone"], R["databaseGone"]), ({}, [], None))
        self.assertEqual(R["held"], ["web"])
        self.assertIsNone(R["environment"]["projectGone"])
        self.assertFalse(R["environment"]["secretsGone"])
        self.assertIn(skill.item(ENV_ITEM, skill.PROJECT_HOW % PID), h.block["pending"])
        self.assertIn(skill.item("removal: web", skill.ACCESS_HOW % "web"),
                      h.block["pending"])
        self.assertIn(skill.item("removal: %s" % DB, skill.DATABASE_REMOVE_HOW % DB),
                      h.block["pending"])
        self.assertIn(skill.PROJECT_STAYS % (PID, skill._join([
            "the database access of web", "the database demo_dev",
            "the CI secrets of the repository"])), h.lines)

    def test_the_order_of_the_calls(self):
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_RUNNING, database()]}))
        order = [(n, a.get("part"), a.get("mode")) for n, a, _r in h.calls
                 if n.endswith("-remove") or n.endswith("-start")]
        self.assertEqual(order, [
            ("cloudflare_record-remove", None, "apply"),
            ("gcp_address-remove", None, "apply"),
            ("gcp-cloud-sql_instance-start", None, None),
            ("gcp-cloud-sql_database-remove", None, "plan"),  # the wait
            ("gcp-cloud-sql_database-remove", None, "apply"),
            ("gcp-cloud-sql_access-remove", "users", "apply"),
            ("gcp-cloud-sql_access-remove", "roles", "apply"),
            ("github_variables-remove", None, "apply"),
            ("gcp_environment-remove", None, "apply")])
        self.assertEqual(h.carry["removal"]["done"], list(skill.ENVIRONMENT_ORDER))

    def test_the_order_is_the_environments_only(self):
        self.assertEqual(skill.PHASES, ("service", "roles", "start", "database", "users",
                                        "accounts", "images"))
        self.assertEqual(sorted(skill.ENVIRONMENT_ORDER), sorted(skill.PHASES))
        order = skill.ENVIRONMENT_ORDER
        self.assertLess(order.index("start"), order.index("database"))
        self.assertLess(order.index("database"), order.index("users"))
        self.assertLess(order.index("users"), order.index("roles"))
        plain = skill.new_removal({"web": ["roles", "user"]}, DB, False)
        self.assertEqual(skill.phases_of(plain), skill.PHASES)
        E = skill.new_environment("dev", PID, [], [], "removable")
        self.assertEqual(skill.phases_of(skill.new_removal({}, None, False, E)), order)

    def test_the_night_stop_not_confirmed_leaves_the_roles(self):
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_instance-switch-setup": res(ready=False)}), last=eplan(start=True))
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertIn(skill.NIGHT_STOP_NOT_CONFIRMED, h.lines)
        self.nothing_past_the_halt(h)

    def test_a_start_that_is_refused_leaves_the_roles(self):
        failed = res("failed", answer=[skill.START_FAILURES[0]], state="stopped")
        h = run(eplan(start=True), answers(**{"gcp-cloud-sql_instance-start": failed}),
                last=eplan(start=True))
        self.assertIn(skill.START_FAILURES[0], h.lines)
        self.nothing_past_the_halt(h)

    def test_too_many_tries_of_the_wait_leave_the_roles(self):
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_STARTING]}), last=eplan(start=True))
        self.assertEqual(len(h.called("gcp-cloud-sql_database-remove")), 30)
        self.assertIn(skill.INSTANCE_LIMIT_STARTED, h.lines)
        self.nothing_past_the_halt(h)

    def test_the_eighth_command_during_the_wait_leaves_the_roles(self):
        ctx = FakeCtx(waits=[False], may_continue=False)
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_STARTING]}), last=eplan(start=True),
            ctx=ctx)
        self.assertIn(skill.INSTANCE_WAIT_NOT_RUN, h.lines)
        for name in ("gcp-cloud-sql_access-remove", "github_variables-remove",
                     "gcp_environment-remove"):
            self.assertEqual(h.called(name), [], name)
        self.assertEqual(h.carry["removal"]["gone"], {})

    def test_a_user_alone_halted_at_the_start_leaves_the_roles(self):
        # No database is proposed (it was read absent, or is not the plan's to remove).
        failed = res("failed", answer=[skill.START_FAILURES[0]], state="stopped")
        h = run(eplan(database_=None, start=True),
                answers(**{"gcp-cloud-sql_instance-start": failed}),
                args={"confirmRemove": ENV}, last=eplan(database_=None, start=True))
        for name in ("gcp-cloud-sql_access-remove", "github_variables-remove",
                     "gcp_environment-remove"):
            self.assertEqual(h.called(name), [], name)

    def test_the_run_after_a_halt_removes_what_the_first_left(self):
        # Run 1 halts at the start; its carry is gone with it. Run 2 is a new run whose
        # plan, the roles still read, proposes the same removal (the plan's side is in
        # test_project_plan_environment_out): it goes to the end.
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_instance-switch-setup": res(ready=False)}), last=eplan(start=True))
        self.nothing_past_the_halt(h)
        h2 = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_RUNNING, database()]}))
        self.assertEqual(parts(h2), ["users", "roles"])
        self.assertEqual(len(deleted(h2)), 1)

    def cut(self, steps, **over):
        ctx = FakeCtx(step=steps)
        h = run(a=answers(**over), ctx=ctx)
        self.assertEqual(h.block["status"], "continue")
        self.assertIsNotNone(skill._valid_carry(ctx.continued[1]))
        return h, ctx.continued[0], ctx.continued[1]

    def go_on(self, carry, a):
        # The next command's plan: the roles are still read, so it lists the same.
        return Harness([eplan(hosts=()), nothing_left()], a, args={"confirmRemove": BOTH},
                       carry=copy.deepcopy(carry)).run()

    def test_a_cut_after_the_database(self):
        h, line, carry = self.cut([True] * 3 + [False])
        self.assertEqual(line, skill.CONTINUE_LINE % "the removal of the database users")
        self.assertEqual(parts(h), [])
        R = carry["removal"]
        self.assertEqual((R["done"], R["databaseGone"], R["gone"]),
                         (["service", "start", "database"], "removed", {}))
        h2 = self.go_on(carry, answers())
        self.assertEqual(h2.called("gcp-cloud-sql_database-remove"), [])
        self.assertEqual(parts(h2), ["users", "roles"])
        self.assertEqual(len(deleted(h2)), 1)

    def test_a_cut_after_the_users(self):
        h, line, carry = self.cut([True] * 4 + [False])
        self.assertEqual(line, skill.CONTINUE_LINE % "the removal of the database roles")
        self.assertEqual(parts(h), ["users"])
        R = carry["removal"]
        self.assertEqual((R["done"], R["usersGone"], R["gone"]),
                         (["service", "start", "database", "users"], ["web"],
                          {"web": ["user"]}))
        h2 = self.go_on(carry, answers(**{"gcp-cloud-sql_access-remove": [
            access("roles", {"web": "removed"})]}))
        self.assertEqual(parts(h2), ["roles"])
        self.assertEqual(len(deleted(h2)), 1)

    def test_a_cut_after_the_roles(self):
        h, line, carry = self.cut([True] * 5 + [False])
        self.assertEqual(line, skill.CONTINUE_LINE % "the removal of the CI secrets")
        self.assertEqual(parts(h), ["users", "roles"])
        R = carry["removal"]
        self.assertEqual((R["done"], R["gone"]),
                         (list(skill.ENVIRONMENT_ORDER), {"web": ["roles", "user"]}))
        h2 = self.go_on(carry, answers())
        self.assertEqual(names(h2), ["gcp_environment-describe", "github_variables-remove",
                                     "gcp_environment-remove"])
        self.assertEqual(len(deleted(h2)), 1)

    def test_a_cut_after_a_user_that_stays_never_removes_its_roles(self):
        h, _line, carry = self.cut([True] * 4 + [False], **{
            "gcp-cloud-sql_access-remove": [access("users", {"web": "kept"})]})
        h2 = self.go_on(carry, answers())
        self.assertEqual(parts(h) + parts(h2), ["users"])
        self.assertEqual(deleted(h2), [])
        self.assertIn(skill.PROJECT_STAYS % (PID, "the database access of web"), h2.lines)

    def test_roles_alone_are_removed_with_no_user_and_no_database_proposed(self):
        # The plan read the instance running, the user and the database absent.
        h = run(eplan(pieces={"web": ["roles"]}, database_=None), answers(**{
            "gcp-cloud-sql_access-remove": [access("roles", {"web": "removed"})]}),
            args={"confirmRemove": ENV})
        self.assertEqual(parts(h), ["roles"])
        self.assertEqual(len(deleted(h)), 1)

    def apply(self, **removal):
        a = skill.Apply({"confirmRemove": BOTH}, FakeCtx(), skill.new_carry())
        a.source = a.first = eplan()
        E = skill.new_environment("dev", PID, [], [], "removable")
        R = skill.new_removal({"old": ["roles", "user"], "web": ["roles"]}, DB, False, E)
        R.update(done=["service", "start", "database", "users"], usersGone=["old"],
                 databaseGone="removed")
        R.update(removal)
        a.carry["removal"] = R
        a.removal_sentences = []
        return a

    def test_the_roles_phase_takes_only_what_is_ended(self):
        self.assertEqual(self.apply().roles_last(["old", "web"]), ["old", "web"])
        for removal, allowed in (
                (dict(usersGone=[]), ["web"]),  # old's user was not read gone
                (dict(kept=["old"]), ["web"]),  # Google refused its delete
                (dict(databaseGone=None), []),  # the database is left
                (dict(database=None, databaseGone=None), ["old", "web"]),  # none proposed
                (dict(done=["service", "start", "database"]), []),  # the users did not run
                (dict(done=["service", "start", "users"]), [])):  # nor the database
            a = self.apply(**removal)
            self.assertEqual(a.roles_last(["old", "web"]), allowed, removal)
            # What is not allowed is held: the project stays for it.
            self.assertEqual(sorted(a.carry["removal"]["held"]),
                             sorted(c for c in ("old", "web") if c not in allowed))

    def test_the_gate_checks_that_the_roles_went_last(self):
        a = self.apply(done=list(skill.ENVIRONMENT_ORDER))
        a.carry["removal"]["environment"].update(secretsGone=True, done=["hosts", "secrets"])
        self.assertTrue(a.roles_went_last())
        self.assertEqual(a.project_holds(), [])
        for done in (["service", "start", "database", "users"],  # the roles did not run
                     list(skill.PHASES),  # the roles before the database and the users
                     ["service", "roles", "database", "users"],
                     ["service", "start", "database", "roles"]):
            a.carry["removal"]["done"] = done
            self.assertFalse(a.roles_went_last(), done)
            self.assertEqual(a.project_holds(), ["the database access of old and web",
                                                 "the database demo_dev"], done)
            with self.assertRaises(AssertionError):
                a.only_project(PID, SHARED)
        # With no database and no user proposed there is nothing for the roles to follow.
        a = self.apply(pieces={"web": ["roles"]}, database=None, databaseGone=None,
                       usersGone=[], done=["service", "roles"])
        self.assertTrue(a.roles_went_last())

    def test_a_carry_in_the_order_of_stage_6_1c_1_is_refused_for_an_environment(self):
        c = skill.new_carry()
        E = skill.new_environment("dev", PID, [], [], "removable")
        c["removal"] = skill.new_removal(copy.deepcopy(WEB), DB, False, E)
        c["removeConfirmed"] = [ENV, DB]
        c["removal"]["done"] = ["service", "start", "database"]
        self.assertIsNotNone(skill._valid_carry(c))
        c["removal"]["done"] = ["service", "roles", "start"]
        self.assertIsNone(skill._valid_carry(c))
        # ... and the order of a removal with no environment is unchanged.
        c["removal"] = skill.new_removal(copy.deepcopy(WEB), DB, False)
        c["removeConfirmed"] = ["web", DB]
        c["removal"]["done"] = ["service", "roles", "start"]
        self.assertIsNotNone(skill._valid_carry(c))
        c["removal"]["done"] = ["service", "start", "database", "users", "roles"]
        self.assertIsNone(skill._valid_carry(c))


    def test_a_database_the_run_does_not_take_keeps_every_role_and_user(self):
        # The second review's finding: env:dev alone was confirmed against a plan that
        # named no database, the run was cut before its removal, and the first plan of
        # the next command names the database too. The database is not taken (it was
        # not confirmed), so nothing of the access goes: the roles stay as the evidence.
        ch = {"protection": ("protection", "missing", "create"),
              "settings": ("settings", "differs", "update")}
        rows = [ch.get(r[0], r) for r in OUT_ROWS] + [TAKEN_OUT]
        ctx = FakeCtx(step=[True, False])
        p1 = eplan(database_=None, pieces={"web": ["user"]}, project="kept", rows=rows)
        run(p1, answers(), args={"confirmRemove": ENV}, ctx=ctx, last=p1)
        carry = ctx.continued[1]
        self.assertIsNone(carry["removal"])
        h2 = Harness([eplan(), eplan()], answers(), args={"confirmRemove": ENV},
                     carry=copy.deepcopy(carry)).run()
        self.assertEqual(parts(h2), [])
        self.assertNotIn("gcp-cloud-sql_database-remove", names(h2))
        self.assertEqual(deleted(h2), [])
        R = h2.carry["removal"]
        self.assertEqual((R["pieces"], R["database"], R["environment"]["project"]),
                         ({}, None, "kept"))


class TestTheGate(unittest.TestCase):
    """One test per piece that holds the project: the delete is never invoked."""

    def held(self, h, *parts):
        self.assertEqual(deleted(h), [])
        self.assertEqual(h.called("gcp_environment-remove"), [])
        self.assertIsNone(h.carry["removal"]["environment"]["projectGone"])
        self.assertIn(skill.item(ENV_ITEM, skill.PROJECT_HOW % PID), h.block["pending"])
        self.assertNotIn("gcp_environment-remove: removed", h.lines)
        self.assertNotIn(skill.PROJECT_REMOVED_LINE % PID, h.lines)
        if parts:
            self.assertIn(skill.PROJECT_STAYS % (PID, skill._join(parts)), h.lines)
        self.assertEqual(h.block["status"], "updated")

    def test_a_record_left(self):
        for word in ("failed", "blocked"):
            h = run(a=answers(**{
                "cloudflare_record-remove": records_removed(
                    {API_HOST: "removed", WEB_HOST: word}),
                "gcp_address-remove": mappings_removed({API_HOST: "removed"})}),
                last=eplan())
            self.held(h, "the address %s" % WEB_HOST)
            self.assertEqual(h.called("gcp_address-remove")[0][1]["hosts"], API_HOST)
            self.assertIn(skill.item("removal: %s" % WEB_HOST, skill.REMOVAL_HOW % WEB_HOST),
                          h.block["pending"])
            # Everything else of the environment is still removed.
            self.assertEqual(len(h.called("github_variables-remove")), 1)
            self.assertIn("Removed the database demo_dev.", h.lines)

    def test_a_mapping_left(self):
        for word in ("failed", "blocked"):
            h = run(a=answers(**{"gcp_address-remove": mappings_removed(
                {API_HOST: word, WEB_HOST: "removed"})}), last=eplan())
            self.held(h, "the address %s" % API_HOST)

    RECORD_ONLY = [{"host": WEB_HOST, "mapping": False, "record": "CNAME",
                    "removal": "removable"}]

    def test_a_record_with_no_mapping_is_removed_in_the_addresses_phase(self):
        # A mapping deleted by hand, or by a run cut before its record: the record goes
        # first, its mapping is read absent, and only then the gate lets the project go.
        h = run(eplan(hosts=[WEB_HOST], not_declared=self.RECORD_ONLY), answers(**{
            "cloudflare_record-remove": records_removed({WEB_HOST: "removed"}),
            "gcp_address-remove": mappings_removed({WEB_HOST: "absent"})}))
        self.assertEqual(names(h), WHOLE_ORDER)
        self.assertEqual(h.called("cloudflare_record-remove")[0][1]["hosts"], WEB_HOST)
        self.assertEqual(h.carry["removal"]["environment"]["hostsGone"], [WEB_HOST])
        self.assertEqual(len(deleted(h)), 1)

    def test_a_record_with_no_mapping_left(self):
        for word in ("failed", "blocked"):
            h = run(eplan(hosts=[WEB_HOST], not_declared=self.RECORD_ONLY), answers(**{
                "cloudflare_record-remove": records_removed({WEB_HOST: word})}),
                last=eplan(hosts=[WEB_HOST], not_declared=self.RECORD_ONLY))
            self.held(h, "the address %s" % WEB_HOST)
            self.assertEqual(h.called("gcp_address-remove"), [])

    def test_a_record_with_no_mapping_that_the_plan_does_not_remove(self):
        found = [dict(self.RECORD_ONLY[0], removal="blocked")]
        h = run(eplan(hosts=[], not_declared=found), last=eplan(hosts=[], not_declared=found))
        self.assertEqual(deleted(h), [])
        self.assertEqual(h.carry["removal"]["environment"]["project"], "kept")

    def test_the_addresses_not_read(self):
        # The DNS key is not ready: nothing after the addresses is removed at all.
        h = run(a=answers(**{"cloudflare_record-remove": res("blocked", key="missing",
                                                              hosts=[], removed=[])}),
                last=eplan())
        self.assertEqual(names(h), ["gcp_environment-describe", "cloudflare_record-remove"])
        self.assertEqual(deleted(h), [])
        self.assertIn(skill.item(ENV_ITEM, skill.ENVIRONMENT_HOW), h.block["pending"])

    def test_the_roles_left(self):
        for word, status in (("failed", None), ("needs attention", None), ("kept", None),
                             (None, "failed")):
            states = {"web": word} if word else {}
            h = run(a=answers(**{"gcp-cloud-sql_access-remove": [
                access("users", {"web": "removed"}),
                access("roles", states, status=status)]}), last=eplan())
            self.held(h, "the database access of web")
            # The roles are the last of the database's pieces: its user went before.
            self.assertEqual(parts(h), ["users", "roles"], word)
            self.assertIn(skill.item("removal: web", skill.ACCESS_HOW % "web"),
                          h.block["pending"])

    def test_a_user_left(self):
        for word, instance in (("kept", "running"), ("failed", "running"),
                               ("needs attention", "running"), ("not-read", "stopped"),
                               ("removable", "running")):
            h = run(a=answers(**{"gcp-cloud-sql_access-remove": [
                access("users", {"web": word}, instance=instance)]}), last=eplan())
            self.held(h, "the database access of web")
            # Its roles stay with it: they are what the next plan finds it by.
            self.assertEqual(parts(h), ["users"], word)
            self.assertNotIn("roles", h.carry["removal"]["gone"].get("web", []))

    def test_a_user_of_an_account_with_no_service_left(self):
        # An account left with no service, not a declared component's: the same hold.
        p = eplan(pieces={"old": ["roles", "user"], "web": ["roles"]})
        h = run(p, answers(**{"gcp-cloud-sql_access-remove": [
            access("users", {"old": "kept"}),
            access("roles", {"web": "removed"})]}), last=eplan())
        self.held(h, "the database access of old")
        # The roles of the account whose user stays are not asked for; web's go.
        self.assertEqual([c["components"] for c in called_with(
            h, "gcp-cloud-sql_access-remove")], ["old", "web"])
        self.assertIn(skill.item("removal: old", skill.ACCESS_HOW % "old"),
                      h.block["pending"])

    def test_the_database_left(self):
        failed = database("failed", state="failed", copy_=None, until=None,
                          answer=["The copy of the database demo_dev could not be read "
                                  "back; the database was not removed."])
        blocked = database("blocked", state="blocked", copy_=None, until=None,
                           answer=["The copies bucket of the shared project is not ready."])
        for answer in (failed, blocked, WAIT_STARTING):
            h = run(a=answers(**{"gcp-cloud-sql_database-remove": [answer]}), last=eplan())
            self.assertEqual(deleted(h), [])
            self.assertEqual(h.called("gcp_environment-remove"), [])
            # Nothing after the database: neither the users, nor the roles (the
            # evidence the next plan reads), nor the secrets.
            self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])
            self.assertEqual(h.called("github_variables-remove"), [])
            self.assertIn(skill.item(ENV_ITEM, skill.PROJECT_HOW % PID), h.block["pending"])
            self.assertIn(skill.PROJECT_STAYS % (PID, skill._join([
                "the database access of web", "the database demo_dev",
                "the CI secrets of the repository"])), h.lines)

    def test_the_database_proposed_and_refused_by_the_rules_here(self):
        # The repository's copy declares web with the database (or was not read): the
        # database is not removed, and the project is taken as kept from the start.
        for copy_db in (("web",), None):
            p = eplan(copy_db=copy_db or ())
            if copy_db is None:
                p.reads.repository_components = None
            h = run(p, last=eplan())
            self.assertEqual(h.called("gcp-cloud-sql_database-remove"), [])
            self.assertEqual(deleted(h), [])
            self.assertEqual(h.carry["removal"]["environment"]["project"], "kept")
            self.assertIn(skill.PROJECT_STAYS_KEPT % PID, h.lines)

    def test_the_instance_not_started(self):
        # The night stop is not confirmed: no start, so neither the database nor a user
        # is removed, and the project stays.
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_instance-switch-setup": res(ready=False)}), last=eplan())
        self.assertEqual(h.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(deleted(h), [])
        self.assertEqual(h.called("github_variables-remove"), [])
        self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])  # the roles stay
        self.assertIn(skill.NIGHT_STOP_NOT_CONFIRMED, h.lines)

    def test_a_secret_left(self):
        refused = secrets_removed({"GCP_PROJECT_ID": "removed", "GCP_WIF_PROVIDER": "failed",
                                   "GCP_CI_ACCOUNT": "removable",
                                   "GCP_IMAGE_PATH": "removable"},
                                  answer=["GitHub refused to remove the secret "
                                          "GCP_WIF_PROVIDER; the secrets before it were "
                                          "removed and the rest were not."])
        unread = res("failed", answer=["The repository's Actions secrets could not be read; "
                                       "nothing was removed."], secrets=None, removed=[])
        still = secrets_removed({"GCP_PROJECT_ID": "removed", "GCP_WIF_PROVIDER": "removed",
                                 "GCP_CI_ACCOUNT": "removed", "GCP_IMAGE_PATH": "failed"})
        three = res("removed", secrets={"GCP_PROJECT_ID": "removed"}, removed=[])
        for answer in (refused, unread, still, three):
            h = run(a=answers(**{"github_variables-remove": answer}), last=eplan())
            self.held(h, "the CI secrets of the repository")
            self.assertIn(skill.SECRETS_LEFT, h.lines)
            self.assertIn(skill.item("removal: ci secrets", skill.SECRETS_REMOVE_HOW),
                          h.block["pending"])
        self.assertNotEqual(skill.SECRETS_REMOVE_HOW, skill.SECRETS_HOW)
        h = run(a=answers(**{"github_variables-remove": refused}), last=eplan())
        self.assertIn(refused["answer"][0], h.lines)
        self.assertIn("The CI secrets of the repository were removed: GCP_PROJECT_ID.",
                      h.lines)
        self.assertIn("github_variables-remove: removed", h.lines)

    def test_a_secret_the_first_plan_did_not_read_is_not_removed_and_holds(self):
        # The first plan read no secret: the run only reads them (mode=plan); one that
        # is there now is not removed by this run, and holds the project.
        there = secrets_removed({"GCP_PROJECT_ID": "removable", "GCP_WIF_PROVIDER": "absent",
                                 "GCP_CI_ACCOUNT": "absent", "GCP_IMAGE_PATH": "absent"},
                                status="would-remove")
        h = run(eplan(secrets=[]), answers(**{"github_variables-remove": there}),
                last=eplan())
        self.assertEqual(h.called("github_variables-remove")[0][1]["mode"], "plan")
        self.held(h, "the CI secrets of the repository")

    def test_the_first_plan_read_the_project_blocked_or_kept(self):
        for word, sentence in (("blocked", skill.PROJECT_STAYS_BLOCKED % PID),
                               ("kept", skill.PROJECT_STAYS_KEPT % PID)):
            h = run(eplan(project=word), last=eplan(project=word))
            # Everything else of the environment is removed.
            self.assertEqual(names(h), WHOLE_ORDER[:-1])
            self.held(h)
            self.assertIn(sentence, h.lines)
            self.assertIn("The CI secrets of the repository were removed: %s."
                          % ", ".join(SECRETS), h.lines)

    def test_a_word_of_the_project_that_is_not_the_plans(self):
        h = run(eplan(project="would-remove"), last=eplan())
        self.assertEqual(deleted(h), [])
        self.assertEqual(h.carry["removal"]["environment"]["project"], "kept")

    def test_a_host_the_plan_found_and_does_not_remove(self):
        # A host not removable beside the two: the plan's word is not trusted alone.
        entries = [{"host": h, "mapping": True, "record": "CNAME", "removal": "removable"}
                   for h in HOSTS] + [{"host": "demo-hand-dev.aleogr.dev", "mapping": True,
                                       "record": None, "removal": "blocked"}]
        h = run(eplan(not_declared=entries), last=eplan())
        self.assertEqual(deleted(h), [])
        self.assertIn(skill.PROJECT_STAYS_KEPT % PID, h.lines)

    def test_a_host_the_plan_names_that_it_did_not_read_removable(self):
        entries = [{"host": API_HOST, "mapping": True, "record": "CNAME",
                    "removal": "removable"},
                   {"host": WEB_HOST, "mapping": True, "record": None, "removal": "unread"}]
        h = run(eplan(not_declared=entries), answers(**{
            "cloudflare_record-remove": records_removed({API_HOST: "removed"}),
            "gcp_address-remove": mappings_removed({API_HOST: "removed"})}), last=eplan())
        self.assertEqual(h.called("cloudflare_record-remove")[0][1]["hosts"], API_HOST)
        self.assertEqual(deleted(h), [])

    def test_a_piece_the_rules_here_refuse(self):
        # A service, an account or an image is never an environment's piece.
        h = run(eplan(pieces={"web": ["service", "roles", "user"]}), last=eplan())
        self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])
        self.assertEqual(h.called("gcp_deploy-remove"), [])
        self.assertEqual(deleted(h), [])

    def test_the_skill_itself_refuses(self):
        kept = project_removed("unchanged", "kept", answer=[PP.PROJECT_KEPT_LINE])
        blocked = project_removed(
            "blocked", "blocked", findings=[{"kind": "bucket", "name": "hand"}],
            answer=["The GCP project holds the bucket hand, which the tooling did not make.",
                    "The GCP project %s is not removed: it holds what this tooling did not "
                    "make, and needs attention." % PID])
        failed = project_removed("failed", "failed", answer=[
            "The GCP project %s could not be removed: no reason was given." % PID])
        other = project_removed(pid="aleogr-dev-demo-zz99")
        for answer in (kept, blocked, failed, other):
            h = run(a=answers(**{"gcp_environment-remove": answer}), last=eplan())
            self.assertEqual(len(deleted(h)), 1)
            self.assertIsNone(h.carry["removal"]["environment"]["projectGone"])
            self.assertIn(skill.item(ENV_ITEM, skill.PROJECT_HOW % PID), h.block["pending"])
            self.assertIn(answer["answer"][0], h.lines)
            self.assertNotIn("gcp_environment-remove: removed", h.lines)
            self.assertNotIn(skill.PROJECT_REMOVED_LINE % PID,
                             [l for l in h.lines if l not in answer["answer"]])

    def test_a_project_already_being_deleted_is_not_said_removed(self):
        gone = project_removed("unchanged", "absent", answer=[
            "The GCP project %s is already being deleted: Google keeps it for 30 days from "
            "its delete." % PID])
        h = run(a=answers(**{"gcp_environment-remove": gone}))
        self.assertEqual(h.carry["removal"]["environment"]["projectGone"], "absent")
        self.assertIn(gone["answer"][0], h.lines)
        self.assertNotIn(skill.PROJECT_REMOVED_LINE % PID, h.lines)
        self.assertEqual(h.block["pending"], [])

    def test_the_shared_project_not_found_removes_nothing(self):
        h = run(a=answers(**{"gcp_environment-describe": res(exists=False)}), last=eplan())
        self.assertEqual(names(h), ["gcp_environment-describe"])
        self.assertIn(skill.REMOVE_SHARED_NOT_READY, h.lines)

    def test_a_project_id_that_is_not_the_environments_removes_nothing_in_it(self):
        for pid in (SHARED, "aleogr-dev-other-ab12", "aleogr-hom-demo-ab12", None):
            h = run(eplan(project_id=pid), last=eplan())
            self.assertEqual(deleted(h), [], pid)
            self.assertEqual(h.called("gcp_address-remove"), [])
            self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])
            self.assertEqual(h.carry["removal"]["environment"]["projectId"], None)

    def test_a_plan_that_is_not_of_an_environment_taken_out_and_merged(self):
        # The plan lists env:dev, but its declaration still has environments, or it did
        # not read the declaration as merged: nothing is removed.
        for p in (eplan(decl=dict(OUT, environments={"dev": {}})), eplan(when="proposed"),
                  eplan(when=None)):
            h = run(p, last=eplan())
            self.assertEqual([n for n in names(h) if n.endswith("-remove")], [])
            self.assertIsNone(h.carry["removal"])


class TestTheGuards(unittest.TestCase):
    def apply(self, plan=None, args=None, **env):
        plan = plan or eplan()
        a = skill.Apply({"confirmRemove": BOTH} if args is None else args, FakeCtx(),
                        skill.new_carry())
        a.source = a.first = plan
        E = skill.new_environment("dev", PID, sorted(HOSTS), list(SECRETS), "removable")
        E.update(hostsGone=sorted(HOSTS), secretsGone=True,
                 done=["hosts", "secrets"])
        E.update(env)
        a.carry["removal"] = skill.new_removal(copy.deepcopy(WEB), DB, False, E)
        a.carry["removal"].update(done=list(skill.ENVIRONMENT_ORDER), usersGone=["web"],
                                  databaseGone="removed")
        return a

    def test_the_gate_holds_nothing_then(self):
        a = self.apply()
        self.assertEqual(a.project_holds(), [])
        a.only_project(PID, SHARED)  # does not raise

    def test_never_without_the_environments_name(self):
        for args in ({"confirm": "yes"}, {"confirmRemove": DB}, {"confirmRemove": "web"}):
            a = self.apply(args=args)
            with self.assertRaises(AssertionError):
                a.only_project(PID, SHARED)

    def test_never_another_project(self):
        a = self.apply()
        for pid in (SHARED, "aleogr-dev-other-ab12", "aleogr-hom-demo-ab12"):
            with self.assertRaises(AssertionError):
                a.only_project(pid, SHARED)
        with self.assertRaises(AssertionError):
            a.only_project(PID, PID)
        with self.assertRaises(AssertionError):
            a.only_project(PID, None)

    def test_never_while_the_gate_holds_something(self):
        for env in (dict(hostsGone=[API_HOST]), dict(secretsGone=False),
                    dict(done=["hosts"]), dict(project="kept"), dict(project="blocked"),
                    dict(projectGone="removed")):
            with self.assertRaises(AssertionError, msg=env):
                self.apply(**env).only_project(PID, SHARED)
        for key, value in (("held", ["web"]), ("kept", ["web"]), ("usersGone", []),
                           ("databaseGone", None), ("done", ["service", "roles"]),
                           ("done", ["service", "start", "database", "users"]),
                           # the order of stage 6.1c-1: the roles before what they
                           # point at
                           ("done", list(skill.PHASES))):
            a = self.apply()
            a.carry["removal"][key] = value
            self.assertTrue(a.project_holds(), key)
            with self.assertRaises(AssertionError, msg=key):
                a.only_project(PID, SHARED)

    def test_never_from_a_plan_that_is_not_the_environment_taken_out(self):
        for p in (eplan(when="proposed"), eplan(decl=dict(OUT, environments={"dev": {}}))):
            with self.assertRaises(AssertionError):
                self.apply(plan=p).only_project(PID, SHARED)

    def test_a_host_only_of_the_first_plans(self):
        a = self.apply()
        a.only_removable(sorted(HOSTS), [API_HOST])
        with self.assertRaises(AssertionError):
            a.only_removable(sorted(HOSTS) + ["demo-x-dev.aleogr.dev"],
                             ["demo-x-dev.aleogr.dev"])
        with self.assertRaises(AssertionError):
            self.apply(args={"confirmRemove": DB}).only_removable(sorted(HOSTS), [API_HOST])

    def test_an_access_only_under_the_environments_name(self):
        a = self.apply()
        a.only_access(["web"], "roles")
        with self.assertRaises(AssertionError):
            a.only_access(["api"], "roles")  # not a piece of the first plan
        with self.assertRaises(AssertionError):
            self.apply(args={"confirmRemove": DB}).only_access(["web"], "roles")
        # A component that declares the database in the repository's copy.
        with self.assertRaises(AssertionError):
            self.apply(plan=eplan(copy_db=("web",))).only_access(["web"], "user")


class TestTheCarry(unittest.TestCase):
    def carry(self):
        c = skill.new_carry()
        E = skill.new_environment("dev", PID, sorted(HOSTS), list(SECRETS), "removable")
        E.update(hostsGone=[WEB_HOST], secretsRemoved=["GCP_PROJECT_ID"], done=["hosts"])
        c["removal"] = skill.new_removal(copy.deepcopy(WEB), DB, True, E)
        c["removeConfirmed"] = [ENV, DB]
        return c

    def test_it_holds_the_environment(self):
        c = self.carry()
        self.assertIsNotNone(skill._valid_carry(c))
        only = skill.new_carry()
        only["removal"] = skill.new_removal({}, None, False, skill.new_environment(
            "dev", None, [], list(SECRETS), "absent"))
        self.assertIsNotNone(skill._valid_carry(only))
        for line in ("github_variables-remove: removed", "gcp_environment-remove: removed"):
            self.assertTrue(skill.valid_line(line))

    def test_a_carry_edited_by_hand_is_refused(self):
        bad_values = (
            ("name", "prd"), ("projectId", "x"), ("projectId", 3),
            ("hosts", ["not a host"]), ("hosts", [WEB_HOST, API_HOST]),
            ("hostsGone", ["demo-x-dev.aleogr.dev"]), ("secrets", ["OTHER"]),
            ("secrets", list(reversed(SECRETS))), ("secretsRemoved", ["TOKEN"]),
            ("secretsGone", "yes"), ("project", "would-remove"), ("projectGone", "maybe"),
            ("projectGone", "removed"),  # with a host and the secrets left
            ("done", ["project", "hosts"]), ("done", ["images"]))
        for key, v in bad_values:
            bad = self.carry()
            bad["removal"]["environment"][key] = v
            self.assertIsNone(skill._valid_carry(bad), (key, v))
        bad = self.carry()
        del bad["removal"]["environment"]["hostsGone"]
        self.assertIsNone(skill._valid_carry(bad))
        bad = self.carry()
        bad["removal"]["pieces"] = {"web": ["service", "roles"]}
        self.assertIsNone(skill._valid_carry(bad))
        bad = self.carry()
        bad["removal"]["environment"] = "dev"
        self.assertIsNone(skill._valid_carry(bad))

    def test_removed_only_past_the_gate(self):
        c = self.carry()
        E = c["removal"]["environment"]
        E.update(hostsGone=sorted(HOSTS), secretsGone=True, projectGone="removed",
                 done=["hosts", "secrets", "project"])
        # ... nor with a phase of the database's not run.
        self.assertIsNone(skill._valid_carry(c))
        c["removal"]["done"] = ["service", "start", "database", "users"]
        self.assertIsNone(skill._valid_carry(c))
        c["removal"]["done"] = list(skill.ENVIRONMENT_ORDER)
        self.assertIsNotNone(skill._valid_carry(c))
        E["project"] = "blocked"
        self.assertIsNone(skill._valid_carry(c))


class TestMoreThanOneCommand(unittest.TestCase):
    """A run cut between two commands: the next one goes on from the carry, which names
    the environment and its pieces from the first plan only."""

    def cut(self, steps, plan=None, a=None):
        ctx = FakeCtx(step=steps)
        h = run(plan, a, ctx=ctx)
        self.assertEqual(h.block["status"], "continue")
        self.assertIsNotNone(skill._valid_carry(ctx.continued[1]))
        return h, ctx.continued[0], ctx.continued[1]

    def later(self, **over):
        """The plan of the next command: what is already gone is no longer listed."""
        o = dict(hosts=(), pieces={}, secrets=list(SECRETS))
        o.update(over)
        return eplan(**o)

    def go_on(self, carry, plan=None, a=None, **kw):
        return Harness([plan or self.later(), nothing_left()], a or answers(),
            args={"confirmRemove": BOTH}, carry=copy.deepcopy(carry), **kw).run()

    def test_a_cut_before_the_database_goes_on_to_the_delete(self):
        h, line, carry = self.cut([True, True, False])
        self.assertEqual(names(h), WHOLE_ORDER[:3])
        self.assertEqual(line, skill.CONTINUE_LINE % "the removal of the database")
        E = carry["removal"]["environment"]
        self.assertEqual((E["hostsGone"], E["done"], E["secretsGone"], E["projectGone"]),
                         (sorted(HOSTS), ["hosts"], False, None))
        self.assertEqual(carry["removal"]["done"], ["service", "start"])
        h2 = self.go_on(carry)
        # Nothing done is made again.
        self.assertEqual(names(h2), ["gcp_environment-describe"] + WHOLE_ORDER[3:])
        self.assertEqual(parts(h2), ["users", "roles"])
        self.assertEqual(len(deleted(h2)), 1)
        self.assertEqual(h2.block["status"], "updated")
        for line in (REMOVED_HOSTS,
                     "The database access of web was removed: its roles and its database "
                     "user.", "Removed the GCP project %s." % PID,
                     skill.UNDELETE_LINE % (PID, PID), "gcp_address-remove: removed"):
            self.assertIn(line, h2.lines)

    def test_a_cut_right_before_the_project(self):
        h, line, carry = self.cut([True] * 6 + [False])
        self.assertEqual(names(h), WHOLE_ORDER[:7])
        self.assertEqual(line, skill.CONTINUE_LINE % "the removal of the GCP project")
        self.assertEqual(carry["removal"]["environment"]["done"], ["hosts", "secrets"])
        h2 = self.go_on(carry, plan=self.later(database_=None, secrets=[],
                                               removes=[ENV]))
        self.assertEqual(names(h2), ["gcp_environment-describe", "gcp_environment-remove"])
        self.assertEqual(len(deleted(h2)), 1)

    def test_a_piece_held_before_the_cut_still_holds_the_project_after_it(self):
        # One record failed in the first command; the cut comes later; the next command
        # does not delete the project, and names the address.
        for piece, a, part in (
                ("record", {"cloudflare_record-remove": records_removed(
                    {API_HOST: "removed", WEB_HOST: "failed"}),
                    "gcp_address-remove": mappings_removed({API_HOST: "removed"})},
                 "the address %s" % WEB_HOST),
                ("user", {"gcp-cloud-sql_access-remove": [
                    access("users", {"web": "failed"})]}, "the database access of web")):
            h, _line, carry = self.cut([True, True, True, True, False], a=answers(**a))
            h2 = self.go_on(carry, plan=self.later(hosts=HOSTS, pieces=copy.deepcopy(WEB)),
                            a=answers())
            self.assertEqual(deleted(h2), [], piece)
            self.assertEqual(h2.called("gcp_environment-remove"), [])
            self.assertIn(skill.PROJECT_STAYS % (PID, part), h2.lines)
            self.assertIn(skill.item(ENV_ITEM, skill.PROJECT_HOW % PID),
                          h2.block["pending"])
            # What failed is not asked for a second time in the same run.
            self.assertEqual(h2.called("cloudflare_record-remove"), [])
            if piece == "user":
                # ... and the roles of a user that is left are never removed.
                self.assertEqual(parts(h) + parts(h2), ["users"])

    def test_a_secret_held_before_a_cut_is_carried(self):
        c = skill.new_carry()
        E = skill.new_environment("dev", PID, [], list(SECRETS), "removable")
        E.update(done=["hosts", "secrets"], secretsGone=False)
        c["removal"] = skill.new_removal({}, None, False, E)
        c["removal"]["done"] = list(skill.ENVIRONMENT_ORDER)
        c["removeConfirmed"] = [ENV]
        h = Harness([eplan(hosts=(), pieces={}, database_=None), eplan()], answers(),
                    args={"confirmRemove": ENV}, carry=c).run()
        self.assertEqual(names(h), ["gcp_environment-describe"])
        self.assertIn(skill.PROJECT_STAYS % (PID, "the CI secrets of the repository"),
                      h.lines)

    def test_the_wait_for_the_instance_goes_on_and_never_starts_again(self):
        ctx = FakeCtx(waits=[False])
        h = run(eplan(start=True), answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_STARTING]}), ctx=ctx)
        self.assertEqual(h.block["status"], "continue")
        carry = ctx.continued[1]
        self.assertTrue(carry["startedInstance"])
        # Nothing but the addresses went before the wait: the roles are still there.
        self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])
        self.assertEqual(carry["removal"]["done"], ["service"])
        h2 = self.go_on(carry, a=answers(**{
            "gcp-cloud-sql_database-remove": [WAIT_RUNNING, database()]}))
        self.assertEqual(h2.called("gcp-cloud-sql_instance-start"), [])
        self.assertEqual(names(h2), [
            "gcp_environment-describe", "gcp-cloud-sql_database-remove",
            "gcp-cloud-sql_database-remove", "gcp-cloud-sql_access-remove",
            "gcp-cloud-sql_access-remove", "github_variables-remove",
            "gcp_environment-remove"])
        self.assertEqual(parts(h2), ["users", "roles"])
        self.assertIn(skill.START_SENTENCE, h2.lines)

    def test_a_later_plan_never_widens_what_is_removed(self):
        # The next command's plan lists another host, another account, a database the
        # first plan did not have and the project as removable where the first plan read
        # it blocked: only what the carry took from the first plan is asked for.
        first = eplan(hosts=(API_HOST,), pieces={"web": ["roles"]}, database_=None,
                      secrets=["GCP_PROJECT_ID"], project="blocked")
        ctx = FakeCtx(step=[True, True, True, False])
        h = Harness([first], answers(**{
            "cloudflare_record-remove": records_removed({API_HOST: "removed"}),
            "gcp_address-remove": mappings_removed({API_HOST: "removed"})}),
            args={"confirmRemove": ENV}, ctx=ctx).run()
        self.assertEqual(h.block["status"], "continue")
        carry = ctx.continued[1]
        wider = eplan(hosts=HOSTS, pieces={"api": ["roles", "user"], "web": ["roles", "user"]},
                      database_=DB, start=True, project="removable")
        h2 = Harness([wider, wider], answers(), args={"confirmRemove": ENV},
                     carry=copy.deepcopy(carry)).run()
        self.assertEqual(names(h2), ["gcp_environment-describe", "github_variables-remove"])
        self.assertEqual(deleted(h2), [])
        R = h2.carry["removal"]
        self.assertEqual((R["pieces"], R["database"], R["start"]),
                         ({"web": ["roles"]}, None, False))
        self.assertEqual((R["environment"]["hosts"], R["environment"]["project"]),
                         ([API_HOST], "blocked"))
        self.assertIn(skill.PROJECT_STAYS_BLOCKED % PID, h2.lines)

    def test_a_plan_made_after_the_folders_update_never_widens_it(self):
        # The folder is behind the repository: the first plan is of the folder as it
        # was, and removes nothing of the environment, whatever the plan made after
        # the update lists. confirmRemove=env:dev then names nothing, before any write.
        behind = FakePlan(rows=[(n, "behind", "update") if n == "declaration" else (n, s, a)
                                for n, s, a in ROWS])
        h = Harness([behind, eplan()], answers(), args={"confirmRemove": BOTH}).run()
        self.assertEqual(h.calls, [])
        self.assertEqual(h.block["status"], "failed")
        # And a first plan that lists the environment while the folder is updated in
        # the same command: the removal is the first plan's, and its declaration is not
        # the one of an environment taken out, so nothing of it is removed.
        first = eplan(decl=DECL, rows=[(n, "behind", "update") if n == "declaration"
                                       else (n, s, a) for n, s, a in OUT_ROWS] + [TAKEN_OUT])
        h = Harness([first, eplan(), eplan()], answers(**{
            "github_checkout-setup": res("updated")}), args={"confirmRemove": BOTH}).run()
        self.assertEqual([n for n in names(h) if n.endswith("-remove")], [])
        self.assertIsNone(h.carry["removal"])

    def test_the_declaration_or_the_project_changed_between_two_commands(self):
        _h, _line, carry = self.cut([True, True, True, False])
        for plan in (self.later(project_id="aleogr-dev-demo-zz99"),
                     self.later(project_id=None), self.later(when="proposed"),
                     self.later(decl=dict(OUT, environments={"dev": {}}))):
            h2 = self.go_on(carry, plan=plan, a=answers())
            self.assertEqual(h2.calls, [])
            self.assertIn(skill.PROJECT_CHANGED, h2.lines)
            self.assertIn(skill.item(ENV_ITEM, skill.ENVIRONMENT_HOW), h2.block["pending"])

    def test_the_eighth_command_ends_with_what_is_left(self):
        ctx = FakeCtx(step=[True, True, False], may_continue=False)
        h = run(ctx=ctx)
        self.assertEqual(h.block["status"], "updated")
        self.assertIn(skill.COMMANDS_LIMIT % "the removal of the database", h.lines)
        self.assertEqual(deleted(h), [])
        self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [])  # the roles stay


class TestTheProposal(unittest.TestCase):
    def test_the_note_of_the_pull_request_is_the_environments_sentence(self):
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), skill.new_carry())
        p = eplan(when="proposed", removes=[])
        p.reads.repository_environments = ["dev"]
        a.source = a.first = p
        real = PP.folder_removes_lines
        PP.folder_removes_lines = lambda r: [PP.ENVIRONMENT_FOLDER_LINE,
                                             PP.DATABASE_FOLDER_LINE % DB]
        try:
            full, short, shortest, lines = a.folder_removes_note()
        finally:
            PP.folder_removes_lines = real
        self.assertEqual(lines, [PP.ENVIRONMENT_FOLDER_LINE, PP.DATABASE_FOLDER_LINE % DB])
        self.assertEqual(full, " ".join(lines))
        self.assertEqual(short, full)
        self.assertEqual(shortest, skill.ENVIRONMENT_REMOVES_SHORT)
        self.assertLessEqual(len(full), skill.NOTE_LIMIT)

    def test_the_title_of_the_pull_request_names_the_environment(self):
        a = skill.Apply({"confirm": "yes"}, FakeCtx(), skill.new_carry())
        p = eplan(when="proposed", removes=[])
        p.reads.repository_environments = ["dev"]
        a.source = a.first = p
        self.assertEqual(a.title(p, True), "Remove the environment dev")


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Stage 6.3c: the removal of hom, taken out after dev (dev declared and as declared).

HOM = "env:hom"
HOM_PID = "aleogr-hom-demo-ab12"
HOM_DB = "demo_hom"
HOM_API = "demo-api-hom.aleogr.dev"
HOM_WEB = "demo-hom.aleogr.dev"
HOM_HOSTS = (HOM_API, HOM_WEB)
HOM_SECRETS = ["GCP_HOM_PROJECT_ID", "GCP_HOM_WIF_PROVIDER", "GCP_HOM_CI_ACCOUNT",
               "GCP_HOM_IMAGE_PATH"]
HOM_BOTH = "%s,%s" % (HOM, HOM_DB)
HOM_ROW = ("environment hom", "taken out", "remove")


class HomOutPlan(FakePlan):
    """A plan of the merged declaration DECL (dev declared, as declared) that found hom
    taken out: `taken_out` and out_of("hom"), hom's own plan (Plan.out_of), whose
    outputs are taken_out_outputs (`declared` false); the whole plan's `removes` is the
    union and its `environments` holds hom's entry."""

    def __init__(self, hom=None, dev_removes=(), **outputs):
        FakePlan.__init__(self, rows=list(ROWS) + [HOM_ROW], **outputs)
        self.taken_out = ["hom"]
        self.environments = ["dev"]
        self.hom = hom if hom is not None else hom_plan()
        self.outputs["removes"] = list(dev_removes) + list(
            self.hom.outputs.get("removes") or [])
        self.outputs["environments"] = {"hom": dict(self.hom.outputs)}
        self.reads.values.update(REMOVAL_VALUES)
        self.reads.environment_out = None
        self.reads.repository_environments = ["dev"]

    def out_of(self, environment):
        if environment not in self.taken_out:
            raise ValueError(environment)
        return self.hom


def hom_plan(hosts=HOM_HOSTS, pieces=None, database_=HOM_DB, secrets=None,
             project="removable", when="merged", project_id=HOM_PID, removes=None,
             copy_environments=("dev",), closes=None):
    """hom's own plan (Plan.out_of): its fork's reads (env hom, merged), its row and
    taken_out_outputs."""
    pieces = copy.deepcopy(WEB) if pieces is None else pieces
    secrets = list(HOM_SECRETS) if secrets is None else secrets
    o = dict(declared=False, notDeclared=[
        {"host": h, "mapping": True, "record": "CNAME", "removal": "removable"}
        for h in sorted(hosts)],
        environment={"name": "hom", "projectId": project_id} if project_id else None,
        database=None, urls=None)
    if closes:
        o["closes"] = list(closes)
    p = FakePlan(rows=list(ROWS[:7]) + [HOM_ROW], **o)
    if removes is None:
        removes = [HOM] + ([database_] if database_ else [])
    p.outputs["removes"] = list(removes)
    p.outputs["removal"] = {
        "pieces": {}, "database": database_, "start": False,
        "environment": {"name": "hom", "hosts": sorted(hosts),
                        "pieces": copy.deepcopy(pieces), "secrets": secrets,
                        "project": project}} if removes else None
    p.reads.values.update(REMOVAL_VALUES)
    p.reads.env = "hom"
    p.reads.environment_out = when
    p.reads.repository_environments = list(copy_environments)
    p.reads.repository_components = [{"name": "api", "database": False},
                                      {"name": "web", "database": True}]
    return p


def hom_database(status="removed", state="removed"):
    """gcp-cloud-sql_database-remove of demo_hom."""
    r = database(status, state)
    r["outputs"]["database"] = HOM_DB
    return r


def hom_secrets(states=None, status=None):
    """github_variables-remove environment=hom: {name: state}."""
    states = dict((n, "removed") for n in HOM_SECRETS) if states is None else states
    words = list(states.values())
    if status is None:
        status = ("failed" if set(words) & {"failed", "removable"} else "removed"
                  if "removed" in words else "unchanged")
    return res(status, secrets=dict(states),
               removed=[n for n in HOM_SECRETS if states.get(n) == "removed"])


def hom_answers(**over):
    a = answers(**{
        "cloudflare_record-remove": records_removed(dict((h, "removed") for h in HOM_HOSTS)),
        "gcp_address-remove": mappings_removed(dict((h, "removed") for h in HOM_HOSTS)),
        "gcp-cloud-sql_database-remove": [hom_database()],
        "github_variables-remove": hom_secrets(),
        "gcp_environment-remove": project_removed(pid=HOM_PID)})
    a.update(over)
    return a


def hom_closing():
    """The closing plan: dev as declared, hom no longer found."""
    p = FakePlan(rows=list(ROWS))
    p.reads.values.update(REMOVAL_VALUES)
    return p


def hom_run(plan=None, a=None, args=None, last=None, **kw):
    return Harness([plan or HomOutPlan(), last or hom_closing()],
                   hom_answers() if a is None else a,
                   args={"confirmRemove": HOM_BOTH} if args is None else args, **kw).run()


def dev_names_in(calls):
    """The calls whose arguments name anything of dev: its GCP project, its database,
    its addresses or its CI secrets."""
    dev = (PID, DB, API_HOST, WEB_HOST) + tuple(SECRETS)
    out = []
    for name, a, read_only in calls:
        for v in a.values():
            words = set(v.replace(",", " ").split())
            if words & set(dev) or "@%s." % PID in v:
                out.append((name, a))
    return out


class TestHomTakenOut(unittest.TestCase):
    def test_it_is_removed_on_hom_s_names_alone(self):
        h = hom_run()
        self.assertEqual(h.result.status, "updated", h.lines)
        writes = [(n, a) for n, a, ro in h.calls if not ro]
        self.assertTrue(writes)
        self.assertEqual(dev_names_in(h.calls), [])
        secrets = called_with(h, "github_variables-remove")
        self.assertEqual([c.get("environment") for c in secrets], ["hom"])
        self.assertEqual([c["projectId"] for c in deleted(h)], [HOM_PID])
        hosts = [c["hosts"] for c in called_with(h, "cloudflare_record-remove")]
        self.assertEqual(hosts, [",".join(sorted(HOM_HOSTS))])
        self.assertEqual([c["projectId"] for c in called_with(h, "gcp_address-remove")],
                         [HOM_PID])
        dbs = [c.get("environment") for c in called_with(h, "gcp-cloud-sql_database-remove")]
        self.assertEqual(dbs, ["hom"])
        self.assertIn("Removed the database demo_hom.", h.lines)

    def test_dev_s_secrets_call_is_today_s(self):
        h = run()
        self.assertEqual([sorted(c) for c in called_with(h, "github_variables-remove")],
                         [["mode", "name", "owner"]])

    def test_env_dev_never_confirms_hom(self):
        for arg in (ENV, BOTH, "%s,%s" % (ENV, HOM_DB), HOM_DB):
            h = hom_run(args={"confirmRemove": arg})
            self.assertEqual([c for c in h.calls if not c[2]
                              and c[0] != "gcp_deploy-setup"], [], arg)
            self.assertNotEqual(h.result.status, "updated", arg)

    def test_env_hom_never_confirms_dev(self):
        for arg in (HOM, HOM_BOTH, "%s,%s" % (HOM, DB)):
            h = run(args={"confirmRemove": arg})
            self.assertEqual(deleted(h), [], arg)
            self.assertEqual([c for c in h.calls if not c[2]
                              and c[0] != "gcp_deploy-setup"], [], arg)

    def test_only_its_own_names_are_a_removal(self):
        self.assertEqual(skill.remove_argument("env:hom,demo_hom"), [HOM, HOM_DB])
        self.assertNotEqual(skill.remove_argument("env:dev"), skill.remove_argument("env:hom"))

    def test_the_gate_holds_hom_s_project(self):
        held = (
            {"github_variables-remove": hom_secrets(
                dict([(n, "removed") for n in HOM_SECRETS[:3]]
                     + [(HOM_SECRETS[3], "failed")]))},
            {"cloudflare_record-remove": records_removed(
                {HOM_API: "removed", HOM_WEB: "failed"})},
            {"gcp-cloud-sql_database-remove": [hom_database("failed", "failed")]},
            {"gcp-cloud-sql_access-remove": [access("users", {"web": "removed"}),
                                             access("roles", {"web": "failed"})]})
        for over in held:
            h = hom_run(a=hom_answers(**over))
            self.assertEqual(deleted(h), [], over)
            self.assertEqual(dev_names_in(h.calls), [], over)

    def test_the_gate_on_a_project_the_plan_did_not_read_removable(self):
        for word in ("blocked", "kept"):
            h = hom_run(plan=HomOutPlan(hom=hom_plan(project=word)))
            self.assertEqual(deleted(h), [], word)

    def test_never_from_a_plan_not_merged(self):
        for hom in (hom_plan(when="proposed"), hom_plan(when=None),
                    hom_plan(copy_environments=("dev", "hom"), when="proposed")):
            h = hom_run(plan=HomOutPlan(hom=hom))
            self.assertEqual([n for n, _, ro in h.calls if not ro], [])
            self.assertIsNone(h.carry["removal"])

    def test_nothing_in_a_gcp_project_that_is_not_hom_s(self):
        # As dev's (6.1c-2): a project id that is not hom's is never taken; nothing in a
        # GCP project is removed without it, and nothing of dev is touched.
        for pid in (PID, SHARED, "aleogr-hom-other-cd34", None):
            h = hom_run(plan=HomOutPlan(hom=hom_plan(project_id=pid)))
            self.assertEqual(deleted(h), [], pid)
            self.assertEqual(h.called("gcp_address-remove"), [], pid)
            self.assertEqual(h.called("gcp-cloud-sql_access-remove"), [], pid)
            self.assertEqual(dev_names_in(h.calls), [], pid)
            self.assertEqual(h.carry["removal"]["environment"]["projectId"], None, pid)

    def test_its_database_is_unused_only_when_the_copy_no_longer_declares_hom(self):
        h = hom_run(plan=HomOutPlan(hom=hom_plan(copy_environments=("dev", "hom"))))
        self.assertEqual(called_with(h, "gcp-cloud-sql_database-remove"), [])
        self.assertEqual(deleted(h), [])


class TestHomCarry(unittest.TestCase):
    def carry(self, **e):
        c = skill.new_carry()
        c["environment"] = "hom"
        E = skill.new_environment("hom", HOM_PID, sorted(HOM_HOSTS), list(HOM_SECRETS),
                                  "removable")
        E.update(e)
        c["removal"] = skill.new_removal(copy.deepcopy(WEB), HOM_DB, False, E)
        return c

    def test_hom_not_declared_holds_its_removal_alone(self):
        self.assertIsNotNone(skill._valid_carry(self.carry(), ["dev"]))
        self.assertIsNotNone(skill._valid_carry(self.carry(), ["dev", "hom"]))
        self.assertIsNotNone(skill._valid_carry(self.carry()))

    def test_anything_else_of_hom_not_declared_is_refused(self):
        for key, v in (("project", {"id": HOM_PID, "how": "found"}), ("apisEnabled", True),
                       ("apisTries", 2), ("apisPolled", True),
                       ("componentsRemoved", [{"component": "web", "service": "removed",
                                               "account": None}])):
            c = self.carry()
            c[key] = v
            self.assertIsNone(skill._valid_carry(c, ["dev"]), key)
        c = self.carry()
        c["removal"] = None
        self.assertIsNone(skill._valid_carry(c, ["dev"]))
        c = self.carry()
        c["removal"]["environment"] = None
        self.assertIsNone(skill._valid_carry(c, ["dev"]))

    def test_the_removal_is_of_the_carry_s_environment(self):
        c = self.carry()
        c["removal"]["environment"]["name"] = "dev"
        self.assertIsNone(skill._valid_carry(c, ["dev"]))
        c = self.carry()
        c["environment"] = "dev"
        self.assertIsNone(skill._valid_carry(c, ["dev"]))
        c = self.carry(secrets=list(SECRETS))
        self.assertIsNone(skill._valid_carry(c, ["dev"]))
        c = self.carry(projectId=PID)
        self.assertIsNone(skill._valid_carry(c, ["dev"]))
        for environment in ("prd", "", None):
            c = self.carry()
            c["environment"] = environment
            self.assertIsNone(skill._valid_carry(c, ["dev"]), environment)

    def test_dev_s_removal_never_holds_hom_s_names(self):
        c = skill.new_carry()
        E = skill.new_environment("dev", HOM_PID, sorted(HOSTS), list(SECRETS), "removable")
        c["removal"] = skill.new_removal({}, None, False, E)
        self.assertIsNone(skill._valid_carry(c))
        E = skill.new_environment("dev", PID, sorted(HOSTS), list(HOM_SECRETS), "removable")
        c["removal"] = skill.new_removal({}, None, False, E)
        self.assertIsNone(skill._valid_carry(c))


class TestHomAfterDev(unittest.TestCase):
    """may_enter_next with an environment taken out: never while something of an earlier
    one is open."""

    def apply(self, carry):
        a = TestApplyOf({"confirmRemove": HOM_BOTH}, FakeCtx(), carry)
        a.first = a.source = HomOutPlan()
        return a

    def test_hom_is_after_dev(self):
        a = self.apply(skill.new_carry())
        self.assertEqual(a.order(), ["dev", "hom"])
        self.assertEqual(a.taken_out(), ["hom"])

    def test_dev_open_holds_hom(self):
        for key, v in (("project", {"id": PID, "how": "created"}), ("apisEnabled", True)):
            c = skill.new_carry()
            c[key] = v
            a = self.apply(c)
            self.assertIs(a.go_to("hom", False), False, key)
            self.assertEqual(c["environment"], "dev")
        c = skill.new_carry()
        c["removal"] = skill.new_removal({"web": ["service"]}, None, False)
        a = self.apply(c)
        self.assertIs(a.go_to("hom", False), False)

    def test_dev_with_nothing_open_lets_hom_in(self):
        c = skill.new_carry()
        a = self.apply(c)
        self.assertIs(a.go_to("hom", False), True)
        self.assertEqual(c["environment"], "hom")

    def test_a_later_command_in_hom_passes_dev_over(self):
        c = TestHomCarry().carry()
        a = self.apply(c)
        self.assertIsNone(a.go_to("dev", True))
        self.assertIsNone(a.go_to("dev", False))
        self.assertEqual(c["environment"], "hom")
        self.assertIs(a.go_to("hom", False), True)

    def test_hom_s_removal_waits_for_dev_s_open_work(self):
        c = skill.new_carry()
        c["project"] = {"id": PID, "how": "created"}
        h = Harness([HomOutPlan(), hom_closing()], hom_answers(),
                    args={"confirmRemove": HOM_BOTH}, carry=c)
        a = TestApplyOf(h.args, h.ctx, c, plan_fn=h.plan, call_fn=h.call)
        a.first = a.source = h.plan({})
        a.removal_step()
        self.assertEqual([n for n, _, ro in h.calls if not ro], [])
        self.assertEqual(c["environment"], "dev")


class TestApplyOf(skill.Apply):
    def table_lines(self, plan):
        return ["<table>"]
