"""github_variables-remove: removes the four Actions secrets this tooling sets in a
repository for one environment (mode=apply), or says which a run would remove (mode=plan,
the default).

The rules are this module's, pinned by its unit tests
(tests/unit/test_github_variables_remove.py) and its scenarios (variables-remove-*).

1. `owner` and `name` are a repository's, by the rules of every skill of this plugin;
   no other argument but `mode` and `environment` (`dev`, the default, or `hom`; stage
   6.3c). The secrets are never given: they are always the four of
   common.ci_secret_names(environment), in that order: dev's are common.CI_SECRET_NAMES
   (GCP_PROJECT_ID, GCP_WIF_PROVIDER, GCP_CI_ACCOUNT, GCP_IMAGE_PATH), hom's the same
   words after GCP_HOM_. The four of the other environment are never named in a call,
   an output or a sentence: to this run they are secrets like any other. With no
   `environment`, every call, output and sentence is that of dev, as before 6.3c.
2. One read, `gh secret list --repo <owner>/<name> --json name` (its failures as
   github_variables-set's): each of the four is `removable` (listed) or `absent`. Any
   other secret of the repository is not named, not counted and never removed.
3. mode=apply: one `gh api -i -X DELETE repos/<owner>/<name>/actions/secrets/<NAME>` per
   `removable` secret, in order, through the writing runner (ctx.write), each command
   checked against the allowlist of writes in both modes. A secret that is not there
   answers `404` (the proof of 2026-12-04): it is never asked for, and a `404` on a
   secret read a moment before is not a refusal (the list read again decides). Any other
   failure stops the run at that secret: `failed`, naming the secret and never a word
   of GitHub's answer. Then the list is read again and decides each state: `removed`
   (deleted by this run and gone), `absent` (gone, not by a delete of this run that
   ended well), `failed` (refused, or still listed after its delete, or the list could
   not be read again), `removable` (not tried after a refusal).
4. The status: plan `would-remove` or `unchanged` (none of the four is there); apply
   `removed` when at least one was removed and none of the four is left, `unchanged`
   when none was there, `failed` otherwise.

Outputs: `secrets` ({name: state}, the four) and `removed` (the names removed by this
run). No value is ever read: a secret's value cannot be read back, and nothing of GitHub's
answer is printed.
"""

import importlib.util
import os
import sys

FAMILY = "repo"
PROVIDER = "github"
ACTION = "variables-remove"
DEFAULT_MODE = "plan"
WRITES = True  # mode=apply removes secrets, through ctx.write only

SKILL = "github_variables-remove"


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
common = G.common

NAMES = common.CI_SECRET_NAMES  # dev's, the default
ENVIRONMENTS = ("dev", "hom")
ARGUMENTS = ("owner", "name", "mode", "environment")

# The states of a secret.
REMOVABLE, ABSENT, REMOVED, FAILED = "removable", "absent", "removed", "failed"

NOT_FOUND = ("The repository %s was not found, or this account cannot see it; nothing was "
             "removed.")
READ_REFUSED = ("The repository's Actions secrets could not be read; nothing was removed. "
                "Check that gh is signed in, may read the repository's secrets, and that "
                "GitHub answers, then run this skill again.")
UNUSABLE = ("The secret %s cannot be removed with these arguments: the delete command is "
            "not one this skill may run.")
WOULD = "apply would remove these secrets: %s."
ABSENT_LINE = "These secrets do not exist: %s."
NONE_LINE = "None of the four CI secrets exists: %s."
REMOVED_LINE = "These secrets were removed: %s."
GONE_LINE = ("These secrets are gone, though not by a delete of this run that ended well: "
             "%s.")
REFUSED = ("GitHub refused to remove the secret %s; %s. Check that gh may change the "
           "repository's Actions secrets (it needs write access to the repository), then "
           "run this skill again with the same arguments.")
NOTHING_BEFORE = "nothing was removed"
SOME_BEFORE = "the secrets before it were removed and the rest were not"
STILL = ("The delete of the secret %s ended well, but the secret is still listed. A plan "
         "shows whether it is gone.")
NOT_CONFIRMED = ("The repository's Actions secrets could not be read again after the "
                 "removal: a plan shows which are gone.")
HOW = ("run github_variables-remove again with the same arguments and mode=apply once gh "
       "may change the repository's Actions secrets")
HOW_PLAN = "run github_variables-remove with the same arguments and mode=plan"


def validate(args):
    """The sentence of the first rule broken, or None."""
    for key in args:
        if key not in ARGUMENTS:
            return "%s is not an argument of github_variables-remove." % key
    problem = G.first_missing(args, ("owner", "name"))
    if problem:
        return problem
    problem = G.owner_name_problem(args)
    if problem:
        return problem
    problem = G.mode_problem(args)
    if problem:
        return problem
    if "environment" in args and args["environment"] not in ENVIRONMENTS:
        return "environment is not valid: it must be dev or hom."
    return None


def names_of(args):
    """The four secrets of the environment given (dev when none is), in order."""
    return common.ci_secret_names(args.get("environment") or "dev")


def list_command(full):
    return ["gh", "secret", "list", "--repo", full, "--json", "name"]


def delete_command(full, name):
    """The one write: the delete of one secret, as the plan of stage 6.1c-2 gives it."""
    return ["gh", "api", "-i", "-X", "DELETE", "repos/%s/actions/secrets/%s" % (full, name)]


def outputs(states=None, removed=()):
    return {"secrets": dict(states) if states is not None else None,
            "removed": list(removed)}


def read_names(reader, full):
    """(the names listed, None), or (None, the sentences of a failed read)."""
    c = reader.gh(list_command(full))
    first = G.gh_first_read_failure(c)
    if first:
        return None, [first] + reader.notes
    if G.http(c, 404):
        return None, [NOT_FOUND % full] + reader.notes
    listed = G.json_of(c.out) if c.ok else None
    if not (isinstance(listed, list) and all(
            isinstance(x, dict) and isinstance(x.get("name"), str) for x in listed)):
        return None, [READ_REFUSED]  # repeat no word of gh's answer
    return [x["name"] for x in listed], None


def states_of(listed, names=NAMES):
    """{name: removable or absent} of the four, in their order."""
    return dict((n, REMOVABLE if n in listed else ABSENT) for n in names)


def _names(states, word, names=NAMES):
    return [n for n in names if states[n] == word]


def run(args, ctx):
    problem = validate(args)
    if problem:
        return ctx.failed(problem, outputs(), cost=G.NO_COST)
    full = "%s/%s" % (args["owner"], args["name"])
    names = names_of(args)
    # The write of every secret, checked against the allowlist in both modes.
    for name in names:
        if common.write_refusal(SKILL, delete_command(full, name), root=ctx.root):
            return ctx.failed(UNUSABLE % name, outputs(), cost=G.NO_COST)
    reader = G.Reader(ctx)
    listed, failure = read_names(reader, full)
    if failure:
        return ctx.result("failed", outputs(), cost=G.NO_COST, lines=failure)
    states = states_of(listed, names)
    resources = [G.repository_resource(args["owner"], args["name"])]
    removable, absent = _names(states, REMOVABLE, names), _names(states, ABSENT, names)

    if not removable:
        return ctx.result("unchanged", outputs(states), resources=resources, cost=G.NO_COST,
                          lines=[NONE_LINE % ", ".join(names)] + reader.notes)
    if args.get("mode") != "apply":
        lines = [WOULD % ", ".join(removable)]
        if absent:
            lines.append(ABSENT_LINE % ", ".join(absent))
        return ctx.result("would-remove", outputs(states), resources=resources,
                          cost=G.NO_COST, lines=lines + reader.notes)
    return apply(ctx, reader, full, states, resources, names)


def apply(ctx, reader, full, states, resources, names=NAMES):
    """Step 3: one delete per removable secret, in order, stopping at the first GitHub
    refuses; then the list again, which decides."""
    removable = _names(states, REMOVABLE, names)
    was_absent = _names(states, ABSENT, names)
    deleted, refused = [], None
    for name in removable:
        c = reader.write(delete_command(full, name))
        if c.ok:
            deleted.append(name)
        elif not G.http(c, 404):
            refused = name
            break
    after, failure = read_names(reader, full)
    lines, pending = [], []
    if after is None:
        # Nothing tells what is left: what a delete answered well for is not said
        # removed without the read that decides.
        for name in removable:
            states[name] = FAILED if (name in deleted or name == refused) else REMOVABLE
        if refused is not None:
            lines.append(REFUSED % (refused, SOME_BEFORE if deleted else NOTHING_BEFORE))
        lines.append(NOT_CONFIRMED)
        pending.append(G.pending_item("secrets", HOW_PLAN))
        return ctx.result("failed", outputs(states), resources=resources, pending=pending,
                          cost=G.NO_COST, lines=lines + reader.notes)
    removed, gone, still = [], [], []
    for name in removable:
        if name not in after:
            if name in deleted:
                states[name] = REMOVED
                removed.append(name)
            else:
                states[name] = ABSENT
                gone.append(name)
        elif name in deleted or name == refused:
            states[name] = FAILED
            if name in deleted:
                still.append(name)
        else:
            states[name] = REMOVABLE
    if removed:
        lines.append(REMOVED_LINE % ", ".join(removed))
    if gone:
        lines.append(GONE_LINE % ", ".join(gone))
    if refused is not None and states[refused] == FAILED:
        lines.append(REFUSED % (refused, SOME_BEFORE if removed else NOTHING_BEFORE))
        pending.append(G.pending_item("secrets", HOW))
    for name in still:
        lines.append(STILL % name)
        pending.append(G.pending_item("secrets", HOW_PLAN))
    if was_absent:
        lines.append(ABSENT_LINE % ", ".join(was_absent))
    left = [n for n in names if n in after]
    if left:
        status = "failed"
    elif removed:
        status = "removed"
    else:
        status = "unchanged"
    return ctx.result(status, outputs(states, removed), resources=resources, pending=pending,
                      cost=G.NO_COST, lines=lines + reader.notes)
