"""github_promotion-describe: what a promotion to `hom` needs to know of git and of the
latest run of ci.yml. Read-only.

The rules are this module's, pinned by its unit tests
(tests/unit/test_github_promotion_describe.py) and its scenarios gh-promotion-describe-*.
It runs at most four reads, each one exact command of the allowlist of reads:

- `git rev-parse HEAD`: the folder's head (output `head`);
- with `run=yes`, `gh api "repos/<owner>/<name>/actions/workflows/ci.yml/runs?branch=
  <branch>&event=push&per_page=1"`: the latest run of ci.yml on a push to the branch
  (output `run`, or null when there is none);
- with `commit=<40 hex>`, `git show <commit>:.aleogr/project.json` and `git diff
  --name-only --no-renames <commit> HEAD`: the name and path of each component declared
  at that commit (output `commit.components`, or null with `commit.why`) and the files
  changed since (output `commit.changed`).

A commit or a declaration that cannot be read is an answer (`unchanged`), not a failure:
the caller decides. A read that fails for any other reason ends `failed`."""

import importlib.util
import json
import os
import re
import sys

FAMILY = "repo"
PROVIDER = "github"
ACTION = "promotion-describe"
DEFAULT_MODE = "plan"
RESULT_MODE = "plan"  # the skill has no mode: its block always says plan
WRITES = False  # it only reads


def _shared():
    name = "aleogr_repo_github_shared"
    if name not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_repo_github.py")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


G = _shared()

DECLARATION = ".aleogr/project.json"
WORKFLOW = "ci.yml"

_BRANCH = re.compile(r"^[A-Za-z0-9._/-]{1,100}\Z")
_SHA = re.compile(r"^[0-9a-f]{40}\Z")
# The rules of a component's name and path in the declaration today (project_plan.py of
# the plugin aleogr: check_declaration, _path_problem).
_COMPONENT = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
_RESERVED = ("changes", "ci", "true", "false", "null", "yes", "no", "on", "off")
_PATH_PART = re.compile(r"^[a-z0-9_][a-z0-9_.-]*\Z")

BRANCH_RULE = ("branch is not valid: it must have 1 to 100 characters of A-Z, a-z, 0-9, "
               "., _, / and -.")
RUN_RULE = "run is not valid: it must be yes."
COMMIT_RULE = ("commit is not valid: it must be a full commit id of 40 characters of 0-9 "
               "and a-f.")

# The `why` of a commit whose declaration cannot be read (each with the short commit).
WHY_MISSING = "the commit %s is not in this folder"
WHY_NO_DECLARATION = "the commit %s has no " + DECLARATION
WHY_UNREADABLE = "the " + DECLARATION + " of the commit %s could not be read: %s"
WHY_NOT_JSON = "the " + DECLARATION + " of the commit %s is not valid JSON"
WHY_NO_LIST = "the " + DECLARATION + " of the commit %s has no list of components"
WHY_BAD_COMPONENT = ("the " + DECLARATION + " of the commit %s has a component whose name "
                     "or path breaks the rules")

# git's words for a commit it does not have (git diff), and for a path not in a commit
# (git show; with a full commit id it says the same of a commit it does not have).
_NO_COMMIT = ("bad object", "bad revision", "unknown revision", "invalid object name",
              "not a valid object name")
_NO_PATH = ("does not exist in", "exists on disk, but not in")


def _validate(args):
    problem = G.first_missing(args, ("owner", "name", "branch"))
    if problem:
        return problem
    problem = G.owner_name_problem(args)
    if problem:
        return problem
    if not _BRANCH.match(args["branch"]):
        return BRANCH_RULE
    if "run" in args and args["run"] != "yes":
        return RUN_RULE
    if "commit" in args and not _SHA.match(args["commit"]):
        return COMMIT_RULE
    return None


def runs_endpoint(owner, name, branch):
    return ("repos/%s/%s/actions/workflows/%s/runs?branch=%s&event=push&per_page=1"
            % (owner, name, WORKFLOW, branch))


def _text(v):
    return v if isinstance(v, str) else None


def _path_ok(path):
    if not isinstance(path, str) or path == "":
        return False
    for part in path.split("/"):
        if part in ("", ".", "..") or not _PATH_PART.match(part) or part.endswith("."):
            return False
    return True


def components_of(text):
    """(components, None) or (None, the kind of problem: "json", "list" or "component").
    Each component is {"name", "path"}, in the declaration's order, by today's rules of a
    name and a path; a name given twice breaks them."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return None, "json"
    if not isinstance(data, dict):
        return None, "list"
    listed = data.get("components", [])
    if not isinstance(listed, list):
        return None, "list"
    out = []
    for c in listed:
        if not isinstance(c, dict):
            return None, "component"
        name, path = c.get("name"), c.get("path")
        if (not isinstance(name, str) or not _COMPONENT.match(name) or name in _RESERVED
                or name.startswith("deploy-") or not _path_ok(path)
                or any(x["name"] == name for x in out)):
            return None, "component"
        out.append({"name": name, "path": path})
    return out, None


def _has(c, words):
    t = c.text.lower()
    return any(w in t for w in words)


def _run_of(item):
    return {"headSha": _text(item.get("head_sha")), "status": _text(item.get("status")),
            "conclusion": _text(item.get("conclusion")), "url": _text(item.get("html_url")),
            "branch": _text(item.get("head_branch")), "event": _text(item.get("event"))}


def run(args, ctx):
    problem = _validate(args)
    if problem:
        return ctx.failed(problem, {"head": None})
    owner, name, branch = args["owner"], args["name"], args["branch"]
    full = "%s/%s" % (owner, name)
    asks_run = args.get("run") == "yes"
    commit = args.get("commit")
    reader = G.Reader(ctx)
    outputs = {"head": None}
    if asks_run:
        outputs["run"] = None
    if commit:
        outputs["commit"] = {"sha": commit, "components": None, "why": None,
                             "changed": None}
    resources = [G.repository_resource(owner, name)]

    def failed(sentence):
        return ctx.result("failed", outputs, resources=resources,
                          lines=[sentence] + reader.notes)

    # The head of the folder.
    c = reader.git(["git", "rev-parse", "HEAD"])
    if not c.ok:
        if G.not_installed(c):
            return failed(G.GIT_NOT_INSTALLED)
        return failed("The head of this folder could not be read: %s." % G.git_cause(c))
    head = (c.out or "").strip()
    if not _SHA.match(head):
        return failed("The head of this folder could not be read: git did not give a full "
                      "commit id.")
    outputs["head"] = head
    lines = ["The head of this folder is %s." % head]

    # The latest run of ci.yml on a push to the branch.
    if asks_run:
        c = reader.gh(["gh", "api", runs_endpoint(owner, name, branch)])
        first = G.gh_first_read_failure(c)
        if first:
            return failed(first)
        if G.http(c, 404):
            return failed("The runs of %s in %s could not be read: the workflow or the "
                          "repository was not found." % (WORKFLOW, full))
        if not c.ok:
            return failed("The runs of %s in %s could not be read: %s."
                          % (WORKFLOW, full, G.gh_cause(c)))
        listed = G.json_of(c.out)
        runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
        if not isinstance(runs, list) or (runs and not isinstance(runs[0], dict)):
            return failed("The runs of %s in %s could not be read: gh did not give the list "
                          "of runs." % (WORKFLOW, full))
        if not runs:
            lines.append("The workflow %s has no run on a push to %s." % (WORKFLOW, branch))
        else:
            r = _run_of(runs[0])
            outputs["run"] = r
            lines.append("The latest run of %s on a push to %s is of the commit %s: %s, %s "
                         "(%s)." % (WORKFLOW, branch, r["headSha"] or "unknown",
                                    r["status"] or "status unknown",
                                    r["conclusion"] or "no conclusion",
                                    r["url"] or "no address given"))

    # The declaration at the commit, and the files changed since.
    if commit:
        short = commit[:7]
        out = outputs["commit"]
        shown = reader.git(["git", "show", "%s:%s" % (commit, DECLARATION)])
        diff = reader.git(["git", "diff", "--name-only", "--no-renames", commit, "HEAD"])
        if not diff.ok and _has(diff, _NO_COMMIT):
            out["why"] = WHY_MISSING % short
        else:
            if not diff.ok:
                return failed("The files changed since the commit %s could not be read: %s."
                              % (short, G.git_cause(diff)))
            out["changed"] = [f for f in (diff.out or "").splitlines() if f]
            if not shown.ok:
                out["why"] = (WHY_NO_DECLARATION % short if _has(shown, _NO_PATH)
                              else WHY_UNREADABLE % (short, G.git_cause(shown)))
            else:
                components, kind = components_of(shown.out)
                if kind is None:
                    out["components"] = components
                else:
                    out["why"] = {"json": WHY_NOT_JSON, "list": WHY_NO_LIST,
                                  "component": WHY_BAD_COMPONENT}[kind] % short
        if out["why"]:
            lines.append("The declaration at the commit %s cannot be read: %s."
                         % (short, out["why"]))
        else:
            names = ", ".join(x["name"] for x in out["components"]) or "none"
            lines.append("The commit %s declares the components: %s." % (short, names))
        if out["changed"] is not None:
            lines.append("Files changed since the commit %s: %d." % (short,
                                                                     len(out["changed"])))
    return ctx.result("unchanged", outputs, resources=resources, lines=lines + reader.notes)
