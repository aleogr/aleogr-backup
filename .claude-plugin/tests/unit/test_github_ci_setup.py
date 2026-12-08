"""Unit tests of github_ci-setup: its arguments, plan and apply, the cases no scenario
covers, and its golden file (the text of step 5, as the SKILL.md writes it).

The skill's run() is given a context whose read() answers from a dict, so no provider
command runs; the local file is read and written in a temporary folder. The scenarios
gh-ci-setup-* cover the rest, in the direct mode.
"""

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

PLUGIN = "aleogr-repo-github"
ROOT = plugin_root(PLUGIN)
skill = load_skill(PLUGIN, "github_ci-setup")

ARGS = {"owner": "example-org", "name": "example-repo",
        "components": "web:web:go:1.27,api:services/api:go:1.27",
        "workflows": "example-org/tooling"}
DEPLOY = {"deploy": "dev", "deployComponents": "web,api", "project": "demo",
          "region": "us-central1"}
CONTENTS = "gh api repos/example-org/example-repo/contents/.github/workflows/ci.yml"
MARKER1 = "# aleogr-ci 1 api:services/api:go:1.27,web:web:go:1.27"
SHA1 = "1" * 40
SHA2 = "2" * 40


def ok(text):
    return common.Completed(0, text, "")


def fail(text, code=1):
    return common.Completed(code, "", text)


class FakeContext(common.Context):
    def __init__(self, answers, args, written=None):
        common.Context.__init__(self, PLUGIN, ROOT, "github_ci-setup", skill,
                                args.get("mode") or "plan", args)
        self.answers = answers
        self.calls = []
        self.files = []
        self.written = written  # when set, the text actually written in place of the file's

    def write_file(self, path, content):
        self.files.append(path)
        if self.written is not None:
            content = self.written
        with contextlib.redirect_stderr(io.StringIO()):  # its `+ write` line
            return common.Context.write_file(self, path, content)

    def read(self, argv, timeout=None):
        assert common.read_refusal(argv) is None, argv
        line = " ".join(argv)
        self.calls.append(line)
        for prefix, c in self.answers.items():
            if line.startswith(prefix):
                return c
        return common.Completed(0, "", "")


def validate(**over):
    args = dict(ARGS, **over)
    args = dict((k, v) for k, v in args.items() if v is not None)
    return skill.validate(args)


class TestArguments(unittest.TestCase):
    def assertProblem(self, sentence, **over):
        declared, problem = validate(**over)
        self.assertIsNone(declared)
        self.assertTrue(problem.startswith(sentence), problem)

    def test_exact_sentences(self):
        self.assertProblem(skill.TWO_ENVIRONMENTS, **dict(DEPLOY, deploy="dev,hom"))
        self.assertProblem(skill.NO_REGION, **dict(DEPLOY, region=""))
        self.assertProblem(skill.NO_REGION, **dict(DEPLOY, region=None))
        self.assertProblem(skill.COMPONENTS_WITHOUT_DEPLOY, deployComponents="api")
        self.assertProblem(skill.UNKNOWN_DEPLOY_COMPONENT % "mobile",
                           **dict(DEPLOY, deployComponents="api,mobile"))
        self.assertProblem(skill.SERVICE_NAME % "demo-long-name-orders-service-api",
                           components="orders-service-api:orders:go:1.27",
                           **dict(DEPLOY, project="demo-long-name",
                                  deployComponents="orders-service-api"))
        self.assertProblem(skill.SERVICE_NAME % "a-web",
                           **dict(DEPLOY, project="a", deployComponents="web"))

    def test_missing(self):
        self.assertProblem("workflows is missing.", workflows=None)
        self.assertProblem("project is missing.", **dict(DEPLOY, project=None))
        self.assertProblem("deployComponents is missing.",
                           **dict(DEPLOY, deployComponents=""))
        declared, problem = validate(components="", workflows=None)
        self.assertIsNone(problem)
        self.assertIsNone(declared.marker)

    def test_components_rules(self):
        for components in ("web:web:rust:1.0", "web:web:go:1", "ci:ci:go:1.27",
                           "deploy-x:x:go:1.27", "on:on:go:1.27", "Web:web:go:1.27",
                           "web:.github:go:1.27", "web:web/:go:1.27", "web:a/../b:go:1.27",
                           "web:web.:go:1.27", "web:-w:go:1.27", "web:web:go",
                           "web:web:go:1.27,,api:api:go:1.27",
                           "web:web:go:1.27,web:other:go:1.27",
                           "web:x:go:1.27,api:x:go:1.27", "web:web:go:1.27,api:web/api:go:1.27",
                           "api:web/api:go:1.27,web::go:1.27"):
            with self.subTest(components=components):
                self.assertProblem("components is not valid", components=components)

    def test_other_rules(self):
        self.assertProblem("workflows is not valid", workflows="a/b/c")
        self.assertProblem("ref is not valid", ref="head")
        self.assertProblem("defaultBranch is not valid", defaultBranch="a..b")
        self.assertProblem("defaultBranch is not valid", defaultBranch="main/")
        self.assertProblem("deploy is not valid", **dict(DEPLOY, deploy="Dev"))
        self.assertProblem("region is not valid", **dict(DEPLOY, region="us-"))
        self.assertProblem("project is not valid", **dict(DEPLOY, project="a" * 15))
        self.assertProblem("deployComponents is not valid",
                           **dict(DEPLOY, deployComponents="web,web"))
        self.assertProblem("mode is not valid", mode="run")

    def test_markers(self):
        declared, _ = validate(components="web::go:1.27,api:services/api:go:1.27")
        self.assertEqual(declared.marker, MARKER1)
        declared, _ = validate(defaultBranch="trunk", **dict(DEPLOY, deployComponents="api"))
        self.assertEqual(declared.marker,
                         "# aleogr-ci 2 api:services/api:go:1.27,web:web:go:1.27 "
                         "deploy=dev:api project=demo branch=trunk region=us-central1")

    def test_failed_outputs(self):
        ctx = FakeContext({}, dict(ARGS, components="web:web:rust:1.0"))
        r = skill.run(dict(ARGS, components="web:web:rust:1.0"), ctx)
        o = r.block["outputs"]
        self.assertEqual((r.status, o["marker"], o["checks"], o["local"], o["written"]),
                         ("failed", None, [], None, False))
        self.assertEqual(ctx.calls, [])


class Base(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.dir = tempfile.mkdtemp()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.dir)

    def local(self, text):
        os.makedirs(".github/workflows", exist_ok=True)
        with open(".github/workflows/ci.yml", "w", encoding="utf-8") as f:
            f.write(text)

    def run_skill(self, answers, written=None, **over):
        args = dict(ARGS, **over)
        args = dict((k, v) for k, v in args.items() if v is not None)
        ctx = FakeContext(answers, args, written)
        return skill.run(dict(args), ctx), ctx


def ci_file(marker, sha, deploy_sha=None):
    text = marker + "\r\nname: ci\n"
    text += "    uses: example-org/tooling/.github/workflows/ci-go.yml@%s\n" % sha
    if deploy_sha:
        text += ("    uses: example-org/tooling/.github/workflows/deploy-cloud-run.yml@%s\n"
                 % deploy_sha)
    return text


class TestPlan(Base):
    def test_as_declared_with_a_carriage_return(self):
        self.local(ci_file(MARKER1, SHA1))
        r, ctx = self.run_skill({CONTENTS: ok(ci_file(MARKER1, SHA1))})
        o = r.block["outputs"]
        self.assertEqual((r.status, o["local"], o["inRepository"], o["repositoryAsDeclared"]),
                         ("unchanged", "as-declared", True, True))
        self.assertEqual(len(ctx.calls), 1)

    def test_kept_commit(self):
        declared, _ = validate()
        self.assertEqual(skill.kept_commit(declared, ci_file("# old", SHA1)), SHA1)
        self.assertIsNone(skill.kept_commit(declared, ci_file("# old", SHA1) +
                                            ci_file("", SHA2)))
        self.assertIsNone(skill.kept_commit(declared, "# old\nno uses\n"))
        self.assertIsNone(skill.kept_commit(declared, None))
        latest, _ = validate(ref="latest")
        self.assertIsNone(skill.kept_commit(latest, ci_file("# old", SHA1)))
        deployed, _ = validate(**DEPLOY)
        self.assertIsNone(skill.kept_commit(deployed, ci_file(MARKER1, SHA1)))
        v2 = "# aleogr-ci 2 web:web:go:1.27 deploy=dev:web project=demo branch=main region=x"
        self.assertEqual(skill.kept_commit(deployed, ci_file(v2, SHA1, SHA1)), SHA1)
        self.assertIsNone(skill.kept_commit(deployed, ci_file(v2, SHA1, SHA2)))
        self.assertIsNone(skill.kept_commit(deployed, ci_file(v2, SHA1)))

    def test_would_update_says_the_kept_commit(self):
        self.local(ci_file("# aleogr-ci 1 web:web:go:1.27", SHA1))
        r, _ = self.run_skill({CONTENTS: fail("gh: Not Found (HTTP 404)")})
        o = r.block["outputs"]
        self.assertEqual((r.status, o["local"], o["inRepository"], o["repositoryAsDeclared"],
                          o["ref"]), ("would-update", "differs", False, None, None))
        self.assertTrue(any(SHA1 in line for line in r.lines))

    def test_no_component(self):
        r, _ = self.run_skill({CONTENTS: ok(ci_file(MARKER1, SHA1))}, components="",
                              workflows=None)
        o = r.block["outputs"]
        self.assertEqual((r.status, o["local"], o["repositoryAsDeclared"]),
                         ("unchanged", "not-needed", False))
        self.local("anything")
        r, _ = self.run_skill({CONTENTS: fail("gh: Not Found (HTTP 404)")}, components="")
        self.assertEqual((r.status, r.block["outputs"]["local"]), ("pending", "differs"))
        self.assertEqual(r.block["pending"], [{"item": "ci.yml is not needed",
                                               "reason": "manual",
                                               "how": skill.NOT_NEEDED_HOW}])

    def test_read_refused_says_only_the_sentence(self):
        r, _ = self.run_skill({CONTENTS: ok("gh: Bad Gateway (HTTP 502)\n")})
        self.assertEqual(r.status, "failed")
        self.assertEqual(r.lines, [skill.READ_REFUSED])
        o = r.block["outputs"]
        self.assertEqual((o["local"], o["inRepository"], o["marker"], o["checks"]),
                         (None, None, MARKER1, ["ci"]))

    def test_not_logged_in(self):
        r, _ = self.run_skill({CONTENTS: fail("To get started, run: gh auth login")})
        self.assertEqual(r.status, "failed")
        self.assertIn("gh auth login", r.lines[0])


# ---------------------------------------------------------------------------
# mode=apply

# The SKILL.md as it was before it became a shell over the command: the specification
# the golden file is checked against.
SKILL_MD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden",
                        "github_ci-setup.md")
HEAD = "gh api repos/example-org/tooling/commits/main"
NOT_FOUND = fail("gh: Not Found (HTTP 404)")


def _skill_block(after):
    """The yaml block of the SKILL.md that follows the text `after`, as written in the
    file (the list's three spaces of indentation removed)."""
    with open(SKILL_MD, encoding="utf-8") as f:
        text = f.read()
    rest = text[text.index(after):]
    body = rest.split("```yaml\n", 1)[1].split("\n   ```", 1)[0]
    return "\n".join(line[3:] for line in body.split("\n")) + "\n"


def read_ci():
    with open(".github/workflows/ci.yml", encoding="utf-8", newline="") as f:
        return f.read()


class TestGoldenFile(Base):
    """Step 5: the file is exactly the SKILL.md's text."""

    def test_the_whole_file_of_the_skill(self):
        declared, _ = validate()
        self.assertEqual(skill.ci_yml(declared, SHA2), _skill_block("the whole file is:"))

    def test_the_deploy_job_of_the_skill(self):
        declared, _ = validate(**DEPLOY)
        text = skill.ci_yml(declared, SHA2)
        whole = _skill_block("the whole file is:")
        fragment = _skill_block("and the job `api` is followed by:")
        self.assertTrue(fragment.startswith("\n  deploy-api-dev:\n"))
        api_job = whole.split("\n  web:\n")[0]  # the head and the job api
        api_job = api_job.replace(MARKER1, declared.marker)
        self.assertTrue(text.startswith(api_job + fragment), text)
        web_fragment = fragment.replace("api", "web").replace('"services/web"', '"web"')
        self.assertIn('    go-version: "1.27"\n' + web_fragment, text)
        self.assertTrue(text.endswith(whole[whole.index("\n  ci:\n"):]))
        self.assertNotIn("vars.", text)
        self.assertNotIn("\t", text)
        self.assertFalse(any(line != line.rstrip() for line in text.split("\n")))

    def test_one_listed_component_of_two(self):
        declared, _ = validate(**dict(DEPLOY, deployComponents="api"))
        text = skill.ci_yml(declared, SHA2)
        self.assertIn("\n  deploy-api-dev:\n", text)
        self.assertNotIn("deploy-web", text)
        self.assertIn('      go-version: "1.27"\n\n  ci:\n', text)

    def test_the_file_is_the_only_write(self):
        self.assertIsNone(common.file_refusal("github_ci-setup", ".github/workflows/ci.yml"))
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                                mode="apply")
        self.assertEqual(ctx.files, [".github/workflows/ci.yml"])
        declared, _ = validate()
        self.assertEqual(read_ci(), skill.ci_yml(declared, SHA2))


class TestApply(Base):
    def test_missing_is_created_with_the_head(self):
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                                mode="apply")
        self.assertEqual(ctx.calls, [CONTENTS + " -H Accept: application/vnd.github.raw",
                                     HEAD])
        o = r.block["outputs"]
        self.assertEqual((r.status, o["local"], o["ref"], o["written"], r.block["pending"],
                          r.block["mode"]), ("created", "missing", SHA2, True, [], "apply"))

    def test_differs_keeps_the_commit_without_a_command(self):
        self.local(ci_file("# aleogr-ci 1 web:web:go:1.27", SHA1))
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND}, mode="apply")
        self.assertEqual(len(ctx.calls), 1)
        self.assertEqual((r.status, r.block["outputs"]["ref"]), ("updated", SHA1))
        self.assertIn("ci-go.yml@" + SHA1, read_ci())

    def test_deploy_from_version_1_reads_the_head(self):
        self.local(ci_file(MARKER1, SHA1))
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                                mode="apply", **DEPLOY)
        self.assertEqual(ctx.calls[-1], HEAD)
        self.assertEqual((r.status, r.block["outputs"]["ref"]), ("updated", SHA2))

    def test_head_refused_writes_nothing(self):
        for answer, words in ((NOT_FOUND, "example-org/tooling or its branch main was not "
                               "found"), (fail("gh: Server Error (HTTP 500)"), "could not be "
                                          "read"), (ok('{"sha": "abc"}'), "could not be read")):
            with self.subTest(answer=answer):
                r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: answer}, mode="apply")
                o = r.block["outputs"]
                self.assertEqual((r.status, o["local"], o["ref"], o["written"], ctx.files),
                                 ("failed", "missing", None, False, []))
                self.assertIn(words, r.lines[0])
                self.assertNotIn("500", "\n".join(r.lines))
                self.assertFalse(os.path.exists(".github/workflows/ci.yml"))

    def test_write_refused(self):
        with open(".github", "w") as f:
            f.write("a file where the folder should be")
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                                mode="apply")
        o = r.block["outputs"]
        self.assertEqual((r.status, o["written"], o["ref"]), ("failed", False, None))

    def test_verification_failed_adds_the_item(self):
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                                written="# something else\n", mode="apply", **DEPLOY)
        self.assertEqual((r.status, r.block["outputs"]["written"]), ("created", True))
        self.assertEqual(r.block["pending"], [{
            "item": "verify", "reason": "manual",
            "how": "/aleogr-repo-github:github_ci-setup owner=example-org name=example-repo "
                   "components=web:web:go:1.27,api:services/api:go:1.27 "
                   "workflows=example-org/tooling deploy=dev deployComponents=web,api "
                   "project=demo region=us-central1 mode=plan"}])

    def test_nothing_to_write(self):
        self.local(ci_file(MARKER1, SHA1))
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND}, mode="apply")
        self.assertEqual((r.status, ctx.files, r.block["outputs"]["ref"]),
                         ("unchanged", [], None))
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND}, mode="apply", components="",
                                workflows=None)
        self.assertEqual((r.status, ctx.files), ("pending", []))
        self.assertEqual(read_ci(), ci_file(MARKER1, SHA1))

    def test_plan_never_writes(self):
        ctx = FakeContext({}, dict(ARGS))
        with self.assertRaises(common.WriteRefused):
            ctx.write_file(".github/workflows/ci.yml", "x")
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND})
        self.assertEqual((r.status, os.path.exists(".github")), ("would-create", False))

    def test_read_only_option_refuses_apply(self):
        ctx = common.Context(PLUGIN, ROOT, "github_ci-setup", skill, "apply",
                             dict(ARGS, mode="apply"), read_only=True)
        self.assertFalse(ctx.writable)
        with self.assertRaises(common.WriteRefused):
            ctx.write_file(".github/workflows/ci.yml", "x")


# ---------------------------------------------------------------------------
# The promotion to hom: version 3

PROMOTION = dict(DEPLOY, promoted="a" * 40, promotedComponents="api:api")
MARKER2 = ("# aleogr-ci 2 api:services/api:go:1.27,web:web:go:1.27 deploy=dev:api+web "
           "project=demo branch=main region=us-central1")
MARKER3 = MARKER2.replace("aleogr-ci 2", "aleogr-ci 3") + " promoted=%s hom=api:api" % ("a" * 40)

# The whole file of a promotion of api, whose path at the promoted commit was api (today's
# is services/api), pinned once.
V3_FILE = """\
# aleogr-ci 3 api:services/api:go:1.27,web:web:go:1.27 deploy=dev:api+web project=demo branch=main region=us-central1 promoted=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa hom=api:api
# Generated by aleogr from .aleogr/project.json. Do not edit: change the declaration and run project-apply.
name: ci

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  changes:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: read
    outputs:
      api: ${{ steps.filter.outputs.api }}
      web: ${{ steps.filter.outputs.web }}
      ci: ${{ steps.filter.outputs.ci }}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - id: filter
        uses: dorny/paths-filter@ceb8a2b8f2d89434be7ff52d3de7ec3738c5cc9d # v4.0.3
        with:
          filters: |
            api:
              - 'services/api/**'
              - '.github/workflows/ci.yml'
            web:
              - 'web/**'
              - '.github/workflows/ci.yml'
            ci:
              - '.github/workflows/ci.yml'

  api:
    needs: changes
    if: needs.changes.outputs.api == 'true'
    uses: example-org/tooling/.github/workflows/ci-go.yml@2222222222222222222222222222222222222222
    with:
      working-directory: "services/api"
      go-version: "1.27"

  deploy-api-dev:
    needs: [api]
    if: github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.api.result == 'success'
    permissions:
      contents: read
      id-token: write
    uses: example-org/tooling/.github/workflows/deploy-cloud-run.yml@2222222222222222222222222222222222222222
    with:
      working-directory: "services/api"
      service: "demo-api"
      image-name: "api"
      region: "us-central1"
    secrets:
      project-id: ${{ secrets.GCP_PROJECT_ID }}
      workload-identity-provider: ${{ secrets.GCP_WIF_PROVIDER }}
      service-account: ${{ secrets.GCP_CI_ACCOUNT }}
      image-path: ${{ secrets.GCP_IMAGE_PATH }}

  deploy-api-hom:
    needs: [changes]
    if: github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.changes.outputs.ci == 'true'
    permissions:
      contents: read
      id-token: write
    uses: example-org/tooling/.github/workflows/deploy-cloud-run.yml@2222222222222222222222222222222222222222
    with:
      working-directory: "api"
      service: "demo-api"
      image-name: "api"
      region: "us-central1"
      ref: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    secrets:
      project-id: ${{ secrets.GCP_HOM_PROJECT_ID }}
      workload-identity-provider: ${{ secrets.GCP_HOM_WIF_PROVIDER }}
      service-account: ${{ secrets.GCP_HOM_CI_ACCOUNT }}
      image-path: ${{ secrets.GCP_HOM_IMAGE_PATH }}

  web:
    needs: changes
    if: needs.changes.outputs.web == 'true'
    uses: example-org/tooling/.github/workflows/ci-go.yml@2222222222222222222222222222222222222222
    with:
      working-directory: "web"
      go-version: "1.27"

  deploy-web-dev:
    needs: [web]
    if: github.event_name == 'push' && github.ref == 'refs/heads/main' && needs.web.result == 'success'
    permissions:
      contents: read
      id-token: write
    uses: example-org/tooling/.github/workflows/deploy-cloud-run.yml@2222222222222222222222222222222222222222
    with:
      working-directory: "web"
      service: "demo-web"
      image-name: "web"
      region: "us-central1"
    secrets:
      project-id: ${{ secrets.GCP_PROJECT_ID }}
      workload-identity-provider: ${{ secrets.GCP_WIF_PROVIDER }}
      service-account: ${{ secrets.GCP_CI_ACCOUNT }}
      image-path: ${{ secrets.GCP_IMAGE_PATH }}

  ci:
    needs: [changes, api, web]
    if: always()
    runs-on: ubuntu-latest
    steps:
      - name: The change detection passed, and every component job passed or was skipped
        env:
          CHANGES: ${{ needs.changes.result }}
          RESULTS: ${{ needs.api.result }} ${{ needs.web.result }}
        run: |
          if [ "$CHANGES" != "success" ]; then echo "the job changes ended: $CHANGES"; exit 1; fi
          for r in $RESULTS; do
            case "$r" in success|skipped) ;; *) echo "a component job ended: $r"; exit 1 ;; esac
          done
"""


def _job(text, name):
    """The lines of the job `name` of a generated file, its blank line excluded."""
    rest = text.split("\n  %s:\n" % name, 1)[1]
    return ["  %s:" % name] + rest.split("\n\n", 1)[0].split("\n")


class TestPromotionArguments(unittest.TestCase):
    def assertProblem(self, sentence, **over):
        declared, problem = validate(**over)
        self.assertIsNone(declared)
        self.assertEqual(problem, sentence)

    def test_markers(self):
        declared, _ = validate(**DEPLOY)
        self.assertEqual(declared.marker, MARKER2)
        declared, _ = validate(**PROMOTION)
        self.assertEqual(declared.marker, MARKER3)
        declared, _ = validate(**dict(PROMOTION, promotedComponents="web:,api:old/api"))
        self.assertTrue(declared.marker.endswith(" hom=api:old/api+web:web"), declared.marker)

    def test_every_refusal(self):
        sha = "a" * 40
        self.assertProblem(skill.PROMOTED_HALF, **dict(DEPLOY, promoted=sha))
        self.assertProblem(skill.PROMOTED_HALF, **dict(DEPLOY, promotedComponents="api:api"))
        self.assertProblem(skill.PROMOTED_WITHOUT_DEPLOY, promoted=sha,
                           promotedComponents="api:api")
        self.assertProblem(skill.PROMOTED_WITH_HOM, **dict(PROMOTION, deploy="hom"))
        for bad in ("", "a" * 39, "a" * 41, "A" * 40, "g" * 40):
            with self.subTest(promoted=bad):
                self.assertProblem(skill.PROMOTED_NOT_A_COMMIT, **dict(PROMOTION, promoted=bad))
        self.assertProblem(skill.UNKNOWN_PROMOTED_COMPONENT % "mobile",
                           **dict(PROMOTION, promotedComponents="mobile:mobile"))
        self.assertProblem(skill.UNKNOWN_PROMOTED_COMPONENT % "web",
                           **dict(PROMOTION, deployComponents="api",
                                  promotedComponents="web:web"))
        for value, words in (("", "it must name at least one component."),
                             ("api:api,", "it has an empty entry."),
                             ("api", "the entry api is not <name>:<path>."),
                             ("api:a:b", "the entry api:a:b is not <name>:<path>."),
                             ("api:api,api:x", "it names api twice."),
                             ("api:a/../b", "the path of api must be"),
                             ("api:.hidden", "the path of api must be"),
                             ("api:api/", "the path of api must be")):
            with self.subTest(promotedComponents=value):
                declared, problem = validate(**dict(PROMOTION, promotedComponents=value))
                self.assertIsNone(declared)
                self.assertTrue(problem.startswith("promotedComponents is not valid: " + words),
                                problem)

    def test_two_environments_stays_for_deploy(self):
        self.assertProblem(skill.TWO_ENVIRONMENTS, **dict(PROMOTION, deploy="dev,hom"))


class TestPromotionFile(Base):
    def test_the_whole_version_3_file(self):
        declared, _ = validate(**PROMOTION)
        self.assertEqual(skill.ci_yml(declared, SHA2), V3_FILE)

    def test_without_a_promotion_the_files_are_unchanged(self):
        declared, _ = validate()
        self.assertEqual(declared.marker, MARKER1)
        self.assertEqual(skill.ci_yml(declared, SHA2), _skill_block("the whole file is:"))
        v2, _ = validate(**DEPLOY)
        v3, _ = validate(**PROMOTION)
        text2, text3 = skill.ci_yml(v2, SHA2), skill.ci_yml(v3, SHA2)
        self.assertEqual(text2.split("\n", 1)[0], MARKER2)
        for added in ("      ci: ${{ steps.filter.outputs.ci }}\n",
                      "            ci:\n              - '.github/workflows/ci.yml'\n",
                      "\n".join(_job(text3, "deploy-api-hom")) + "\n\n"):
            self.assertNotIn(added, text2)
            text3 = text3.replace(added, "", 1)
        self.assertEqual(text3.replace(MARKER3, MARKER2), text2)

    def test_the_hom_job_is_never_in_the_needs_of_ci(self):
        declared, _ = validate(**dict(PROMOTION, promotedComponents="api:api,web:web"))
        text = skill.ci_yml(declared, SHA2)
        self.assertIn("\n  deploy-web-hom:\n", text)
        self.assertEqual(_job(text, "ci")[1], "    needs: [changes, api, web]")
        self.assertNotIn("-hom", "\n".join(_job(text, "ci")))

    def test_the_hom_job_runs_only_on_a_push_that_changes_ci(self):
        declared, _ = validate(defaultBranch="trunk", **PROMOTION)
        job = _job(skill.ci_yml(declared, SHA2), "deploy-api-hom")
        self.assertEqual(job[1:3], [
            "    needs: [changes]",
            "    if: github.event_name == 'push' && github.ref == 'refs/heads/trunk' && "
            "needs.changes.outputs.ci == 'true'"])
        self.assertIn('      ref: "%s"' % ("a" * 40), job)

    def test_the_secrets_are_those_of_hom(self):
        declared, _ = validate(**PROMOTION)
        job = _job(skill.ci_yml(declared, SHA2), "deploy-api-hom")
        secrets = job[job.index("    secrets:") + 1:]
        self.assertEqual([line.split("secrets.")[1].rstrip(" }") for line in secrets],
                         list(common.ci_secret_names("hom")))

    def test_the_path_at_the_promoted_commit(self):
        declared, _ = validate(**PROMOTION)
        text = skill.ci_yml(declared, SHA2)
        self.assertIn('      working-directory: "api"', _job(text, "deploy-api-hom"))
        self.assertIn('      working-directory: "services/api"', _job(text, "deploy-api-dev"))

    def test_kept_commit(self):
        promotion, _ = validate(**PROMOTION)
        deployed, _ = validate(**DEPLOY)
        self.assertEqual(skill.kept_commit(promotion, ci_file(MARKER3, SHA1, SHA1)), SHA1)
        self.assertIsNone(skill.kept_commit(promotion, ci_file(MARKER2, SHA1, SHA1)))
        self.assertIsNone(skill.kept_commit(promotion, ci_file(MARKER1, SHA1)))
        self.assertIsNone(skill.kept_commit(promotion, ci_file(MARKER3, SHA1, SHA2)))
        self.assertEqual(skill.kept_commit(deployed, ci_file(MARKER3, SHA1, SHA1)), SHA1)
        latest, _ = validate(ref="latest", **PROMOTION)
        self.assertIsNone(skill.kept_commit(latest, ci_file(MARKER3, SHA1, SHA1)))

    def test_apply_from_version_2_reads_the_head(self):
        self.local(ci_file(MARKER2, SHA1, SHA1))
        r, ctx = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                                mode="apply", **PROMOTION)
        self.assertEqual(ctx.calls[-1], HEAD)
        o = r.block["outputs"]
        self.assertEqual((r.status, o["ref"], o["marker"], o["promoted"],
                          o["promotedComponents"]),
                         ("updated", SHA2, MARKER3, "a" * 40, ["api:api"]))
        self.assertEqual(read_ci(), V3_FILE)

    def test_outputs_without_a_promotion(self):
        r, _ = self.run_skill({CONTENTS: NOT_FOUND}, **DEPLOY)
        o = r.block["outputs"]
        self.assertEqual((o["promoted"], o["promotedComponents"]), (None, []))
        r, _ = self.run_skill({}, **dict(PROMOTION, promoted="x"))
        o = r.block["outputs"]
        self.assertEqual((r.status, o["promoted"], o["promotedComponents"]),
                         ("failed", None, []))

    def test_verify_item_names_the_promotion(self):
        r, _ = self.run_skill({CONTENTS: NOT_FOUND, HEAD: ok('{"sha": "%s"}' % SHA2)},
                              written="# something else\n", mode="apply", **PROMOTION)
        self.assertEqual(r.block["pending"][0]["how"],
                         "/aleogr-repo-github:github_ci-setup owner=example-org "
                         "name=example-repo components=web:web:go:1.27,api:services/api:go:1.27 "
                         "workflows=example-org/tooling deploy=dev deployComponents=web,api "
                         "project=demo region=us-central1 promoted=%s promotedComponents=api:api "
                         "mode=plan" % ("a" * 40))


class TestATrailingNewlineIsRefused(unittest.TestCase):
    """One exact shape: a value that ends in a newline is not that shape."""

    def test_the_patterns_refuse_it(self):
        self.assertIsNone(skill._COMMIT.match("a" * 40 + "\n"))
        self.assertTrue(skill._COMMIT.match("a" * 40))
        self.assertFalse(skill._path_ok("api\n"))
        self.assertTrue(skill._path_ok("api"))


if __name__ == "__main__":
    unittest.main()
