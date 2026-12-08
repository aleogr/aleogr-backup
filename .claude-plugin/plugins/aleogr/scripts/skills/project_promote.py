"""project-promote: propose, in one pull request, that `hom` runs the head of the default
branch (stage 6.3b). It never deploys and never merges: the owner's merge of that pull
request is what deploys.

The rules are this module's, pinned by its unit tests (tests/unit/test_project_promote.py)
and its scenarios project-promote-*. It takes no argument and has no mode: it ends in a
refusal, with nothing written, or in one pull request, which is the confirmation.

Its order (docs/plans/2026-12-07-stage-6-3b.md), each refusal one sentence and the next
command:

1. the declaration is read (project_plan.read_declaration): invalid, no `cloud`, or no
   `hom` (`failed`);
2. the plan, once (project_plan.plan): a failed plan is relayed (`failed`);
3. the plan's row `declaration` is not `none`: the folder is not the head of the default
   branch with no change of its own (`pending`);
4. github_promotion-describe run=yes (and commit=<version> when hom has one): no run, a
   run of another commit or one that has not ended (`pending`); a run that did not end in
   success, named by its address (`failed`);
5. the row `ci` is not `as declared` (`pending`);
6. no component has a deploy job, or one that has lacks its service in hom (`pending`);
7. nothing to promote: hom runs the head already, or only the declaration and ci.yml
   changed since its version (`unchanged`).

Then the writes, in this order and only here: a backup of the declaration and ci.yml
(ctx.backup); the declaration with `environments.hom.version` = the head (project_declare's
canonical form, through ctx.write_file); github_ci-setup mode=apply ref=latest with the
promotion, which writes ci.yml (this module never writes ci.yml itself: the backup's
restore is the only way it puts it back); github_pull-request-open with the two paths. A
stop before the pull request's call puts both files back (restore), so nothing is left
written. A stop of the pull request's call itself: files committed in a local branch (or a
branch pushed) are said as project-apply says them (project_apply.proposal_stop), with this
skill as the next command; when its answer tells that nothing was committed or staged, both
files are put back; otherwise they are left as they are, and the answer says what is not
known.
"""

import copy
import importlib.util
import os
import sys

import aleogr_common as common

FAMILY = "orchestrator"
PROVIDER = "aleogr"
ACTION = "project-promote"
DEFAULT_MODE = "apply"  # no mode argument: a run ends in a refusal or in a pull request
RESULT_MODE = "apply"
WRITES = True  # the declaration, and the backup (and its restore) of the two files

GH = "aleogr-repo-github"


def _load(name, filename):
    """A module of this plugin, loaded by its file path (as project_apply loads
    project_plan: a unit test loads this module by path, where `skills` may be another
    plugin's package)."""
    if name not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


PP = _load("aleogr_plugin_project_plan", "project_plan.py")
PD = _load("aleogr_plugin_project_declare", "project_declare.py")
PA = _load("aleogr_plugin_project_apply", "project_apply.py")
NONE = PP.NONE

DECLARATION = PP.DECLARATION
LOCAL_CI = PP.LOCAL_CI
PATHS = (DECLARATION, LOCAL_CI)
# What a merged promotion changes: a head whose only changes since hom's version are
# these files has nothing new to promote.
GENERATED = PATHS
HOM = PP.PROMOTED
AGAIN = "/aleogr:project-promote"
NOTE_LIMIT = PA.NOTE_LIMIT
NO_COST = {"fixed": False, "notes": "no cost"}

# ---------------------------------------------------------------------------
# Sentences

ARGUMENT_UNKNOWN = ("%s is not an argument of project-promote: it takes none. Nothing was "
                    "changed.")
ARGUMENTS_HOW = "run /aleogr:project-promote with no argument"
NO_CLOUD = ("The declaration .aleogr/project.json has no cloud, so it has no hom to promote "
            "to. Nothing was changed.")
NO_HOM = "The declaration .aleogr/project.json does not declare hom. Nothing was changed."
HOM_HOW = ("declare hom with /aleogr:project-declare environment=hom, propose and make it "
           "with /aleogr:project-apply confirm=yes, then run /aleogr:project-promote")
FOLDER_NOT_READY = ("This folder is not the head of the default branch with no change of its "
                    "own (%s): a promotion is made only from that head. Nothing was changed.")
BEHIND_HOW = ("update this folder with /aleogr:project-apply confirm=yes, then run "
              "/aleogr:project-promote")
CHANGED_HOW = ("propose this folder's change with /aleogr:project-apply confirm=yes and merge "
               "it, then run /aleogr:project-promote")
THEN_AGAIN = "%s, then run /aleogr:project-promote"
NO_BRANCH = ("The default branch of the repository could not be read. Nothing was changed.")
HEAD_UNREAD = "The head of this folder could not be read. Nothing was changed."
NO_RUN = ("The workflow ci.yml has no run on a push to %s: the commit %s is promoted only "
          "once its run has ended in success. Nothing was changed.")
RUN_OTHER = ("The latest run of ci.yml on a push to %s is of the commit %s, not of this "
             "folder's head %s: a promotion needs the run of the head. Nothing was changed.")
RUN_NOT_ENDED = ("The run of ci.yml on the commit %s has not ended (%s): %s. Nothing was "
                 "changed.")
WAIT_HOW = ("wait for the run of ci.yml on the commit %s to end in success, then run "
            "/aleogr:project-promote")
RUN_FAILED = ("The run of ci.yml on the commit %s did not end in success (%s): %s. Nothing "
              "was changed.")
RUN_FAILED_HOW = ("fix what failed in the run %s, merge the fix, wait for its run, then run "
                  "/aleogr:project-promote")
CI_NOT_DECLARED = ("The file ci.yml is not as declared (%s): a promotion is made over the file "
                   "the declaration gives. Nothing was changed.")
APPLY_FIRST_HOW = "run /aleogr:project-apply confirm=yes first, then /aleogr:project-promote"
NOTHING_DEPLOYS = ("No component has a deploy job in ci.yml, so a promotion would deploy "
                   "nothing to hom. Nothing was changed.")
SERVICE_MISSING = ("The environment hom has no service of %s, or it could not be read: a "
                   "promotion deploys only to services that exist. Nothing was changed.")
NOTHING_SAME = ("Nothing to promote: hom is already declared to run the commit %s, the head of "
                "this folder.")
NOTHING_GENERATED = ("Nothing to promote: since the commit %s that hom runs, only "
                     ".aleogr/project.json and .github/workflows/ci.yml changed.")
BACKUP_FAILED = ("The declaration and ci.yml could not be copied before the promotion was "
                 "written. Nothing was changed.")
NOT_WRITTEN = "The declaration .aleogr/project.json could not be written."
CI_NOT_PROMOTED = "github_ci-setup did not write the promotion of the commit %s into ci.yml."
RESTORED = ("The declaration and ci.yml were put back as they were: nothing is left written "
            "in this folder.")
RESTORED_HOW = "%s; fix the cause, then run /aleogr:project-promote again"
NOT_RESTORED = ("The declaration and ci.yml could not all be put back: this folder may still "
                "hold the promotion's version or ci.yml.")
NOT_RESTORED_HOW = ("look at .aleogr/project.json and .github/workflows/ci.yml (git diff) and "
                    "put them back with git checkout -- .aleogr/project.json "
                    ".github/workflows/ci.yml, then run /aleogr:project-promote")
PROPOSED = "This pull request promotes the commit %s (%s) to hom, for %s."
MERGE_DOES = ("Merging it deploys %s to hom, built from that commit; because ci.yml changes, "
              "the merge also runs the checks and the dev deploys of every component. Nothing "
              "is deployed before the merge, which is the owner's.")
TITLE = "Promote %s to hom"
# After a promotion pull request is open: the merge deploys; the folder is then behind the
# merge, and project-apply is the tooling's way to bring it in (as BEHIND_HOW).
MERGE_HOW = ("merge %s: the merge deploys the commit %s to hom. Then run /aleogr:project-apply "
             "confirm=yes, which brings the merge into this folder, and /aleogr:project-plan, "
             "which shows the version of hom")
# A stop of github_pull-request-open whose files are in a local branch (proposal_stop).
AGAIN_HOW = "run /aleogr:project-promote again"
# Words of github_pull-request-open's answer after which it is not known that nothing of
# the proposal was committed or staged.
UNCERTAIN_WORDS = ("staged", "is kept", "still on")
UNKNOWN = ("The answer of github_pull-request-open does not tell that nothing was committed or "
           "staged, so .aleogr/project.json and .github/workflows/ci.yml were left as they are "
           "in this folder.")
UNKNOWN_HOW = ("see where the promotion's files are with git status and git branch, put "
               ".aleogr/project.json and .github/workflows/ci.yml back as on the default "
               "branch (git checkout HEAD -- .aleogr/project.json .github/workflows/ci.yml), "
               "then run /aleogr:project-promote")
NOTE = ("Merging this deploys %s to hom, built from the commit %s. Because it changes "
        "ci.yml, the merge also runs the checks and the dev deploys of every component.")
NOTE_SHORT = ("Merging this deploys the promoted components to hom, built from the commit %s. "
              "Because it changes ci.yml, the merge also runs the checks and the dev deploys "
              "of every component.")

item = PA.item
first_sentence = PA.first_sentence
as_how = PA.as_how
_out = PA._out
_status = PA._status
_pending = PA._pending
_join = PA._join


class End(Exception):
    def __init__(self, result):
        Exception.__init__(self)
        self.result = result


def uncommitted(result):
    """True only when github_pull-request-open's `result` tells that it committed, staged
    and left nothing: it ended failed, pending or unchanged with no pull request, it ran
    (it is not a command that gave no result), it ran no write before an abort, and no
    line of its answer says that files stay staged, that a branch or commit is kept, or
    that the folder is still on another branch."""
    if not isinstance(result, dict) or _status(result) not in ("failed", "pending",
                                                                "unchanged"):
        return False
    if result.get("callError") == "no-result" or PA.wrote_before_abort(result):
        return False
    if isinstance(_out(result).get("pullRequest"), dict):
        return False
    for line in PA._answer(result):
        if any(w in line for w in UNCERTAIN_WORDS):
            return False
    return True


def note(names, head):
    """The `note` of the pull request, within its limit."""
    text = NOTE % (_join(names), head)
    return text if len(text) <= NOTE_LIMIT else NOTE_SHORT % head


def read_declaration(ctx):
    """Step 1: the plan's own read of the declaration (a Reads with `decl`, or with
    `failure`)."""
    r = PP.Reads({})
    PP.read_declaration(r, PP.Caller(ctx))
    return r


class Promote(object):
    """One run: the order of the refusals, then the writes."""

    def __init__(self, args, ctx, plan_fn=None, call_fn=None, read_fn=None):
        self.args = dict(args)
        self.ctx = ctx
        self._plan_fn = plan_fn or (lambda: PP.plan({}, ctx, again=AGAIN))
        self._call_fn = call_fn or (lambda command, skill, a: ctx.call(command, skill, a))
        self._read_fn = read_fn or (lambda: read_declaration(ctx))
        self.made = []  # the lines of the skills that changed something
        self.written = []  # the files written in this folder, in order
        self.head = None
        self.components = []  # the components the promotion deploys to hom
        self.pull_request = None

    # -- the answer -----------------------------------------------------------

    def outputs(self):
        return {"commit": self.head, "components": list(self.components),
                "pullRequest": self.pull_request}

    def answer(self, status, sentences, pending=(), extra=()):
        lines = list(self.made)
        said = [s for s in sentences if s]
        if said:
            lines += ([""] if lines else []) + said
        hows = []
        for x in pending:
            if x.get("how") and x["how"] not in hows:
                hows.append(x["how"])
        if hows:
            lines += [""] + hows
        if extra:
            lines += [""] + list(extra)
        return self.ctx.result(status, self.outputs(), pending=list(pending),
                               cost=dict(NO_COST), lines=lines)

    def end(self, status, sentences, pending=(), extra=()):
        raise End(self.answer(status, sentences, pending, extra))

    def call(self, command, skill, a):
        return self._call_fn(command, skill, a)

    # -- the run --------------------------------------------------------------

    def run(self):
        try:
            self.steps()
        except End as e:
            return e.result
        return self.answer("failed", ["The run ended without an answer."])  # never

    def steps(self):
        for k in self.args:
            self.end("failed", [ARGUMENT_UNKNOWN % k], [item("arguments", ARGUMENTS_HOW)])
        self.step_1()
        p = self.step_2()
        d = p.reads.decl
        self.step_3(p)
        promotion = self.step_4(p, d)
        self.step_5(p)
        deploy = self.step_6(p, d)
        self.step_7(d, promotion)
        self.promote(p, d, deploy)

    def step_1(self):
        """The declaration: invalid, no cloud, or no hom."""
        r = self._read_fn()
        if r.failure is not None:
            self.end("failed", [r.failure.sentence],
                     [item(r.failure.item, r.failure.how)])
        d = r.decl
        if not d.cloud:
            self.end("failed", [NO_CLOUD], [item("hom", HOM_HOW)])
        if HOM not in d.environment_names:
            self.end("failed", [NO_HOM], [item("hom", HOM_HOW)])
        return d

    def step_2(self):
        """The plan, once: a failed plan is relayed."""
        p = self._plan_fn()
        if p.failure is not None:
            if getattr(p.failure, "called", False):
                self.end("failed", [p.failure.sentence], [item(p.failure.item, AGAIN)])
            self.end("failed", [p.failure.sentence], list(p.pending))
        return p

    def step_3(self, p):
        """The folder is the head of the default branch, with no change of its own."""
        row = PP._row(p.items, "declaration")
        if row is None or row[2] == NONE:
            return
        own = [x for x in p.pending
               if str(x.get("item")).startswith("pull request #")
               or x.get("item") == "this folder needs attention"]
        if own:
            how = THEN_AGAIN % own[0]["how"]
        elif row[2] == "update":
            how = BEHIND_HOW
        else:
            how = CHANGED_HOW
        self.end("pending", [FOLDER_NOT_READY % row[1]], [item("declaration", how)])

    def step_4(self, p, d):
        """The latest run of ci.yml on a push to the default branch: of the head, ended,
        in success. Returns the promotion's read (its outputs)."""
        branch = p.outputs.get("defaultBranch") or _out(
            getattr(p.reads, "describe", None)).get("defaultBranch")
        if not isinstance(branch, str) or not branch:
            self.end("failed", [NO_BRANCH], [item("promotion", AGAIN)])
        a = {"owner": d.owner, "name": d.repo_name, "branch": branch, "run": "yes"}
        version = d.version_of(HOM)
        if version:
            a["commit"] = version
        r = self.call(GH, "github_promotion-describe", a)
        if _status(r) != "unchanged":
            self.end("failed", [first_sentence(r)], [item("promotion", AGAIN)])
        o = _out(r)
        head = o.get("head")
        if not isinstance(head, str) or not PP._COMMIT.match(head):
            self.end("failed", [HEAD_UNREAD], [item("promotion", AGAIN)])
        short = head[:7]
        run = o.get("run")
        if not isinstance(run, dict):
            self.end("pending", [NO_RUN % (branch, short)], [item("run", WAIT_HOW % short)])
        if run.get("headSha") != head:
            other = run.get("headSha") if isinstance(run.get("headSha"), str) else "unknown"
            self.end("pending", [RUN_OTHER % (branch, other[:7], short)],
                     [item("run", WAIT_HOW % short)])
        url = run.get("url") if isinstance(run.get("url"), str) else "no address given"
        if run.get("status") != "completed":
            self.end("pending", [RUN_NOT_ENDED % (short, run.get("status") or "status unknown",
                                                  url)],
                     [item("run", WAIT_HOW % short)])
        if run.get("conclusion") != "success":
            self.end("failed", [RUN_FAILED % (short, run.get("conclusion") or "no conclusion",
                                              url)],
                     [item("run", RUN_FAILED_HOW % url)])
        self.head = head
        return o

    def step_5(self, p):
        """The row ci is as declared."""
        row = PP._row(p.items, "ci")
        if row is None or row[1] == "as declared":
            return
        if row[2] == "fix by hand":
            # The promoted commit cannot be read: the plan's own item says what to do.
            own = [x for x in p.pending if x.get("item") == "ci"]
            how = THEN_AGAIN % own[0]["how"] if own else APPLY_FIRST_HOW
        else:
            how = APPLY_FIRST_HOW
        self.end("pending", [CI_NOT_DECLARED % row[1]], [item("ci", how)])

    def step_6(self, p, d):
        """The components with a deploy job, each with its service in hom. Returns
        them."""
        deploy = [n for n in (p.outputs.get("ciDeployComponents") or [])
                  if isinstance(n, str) and n in d.names]
        if not deploy:
            self.end("pending", [NOTHING_DEPLOYS], [item("ci", APPLY_FIRST_HOW)])
        hom = p.of(HOM).reads.deploy
        existing = []
        if hom is not None and _status(hom) != "failed":
            existing = [s.get("component") for s in _out(hom).get("services") or []
                        if isinstance(s, dict) and s.get("exists") is True]
        lacking = [n for n in deploy if n not in existing]
        if lacking:
            self.end("pending", [SERVICE_MISSING % _join(lacking)],
                     [item(PP.row_name("services", HOM), APPLY_FIRST_HOW)])
        return deploy

    def step_7(self, d, promotion):
        """Nothing to promote."""
        version = d.version_of(HOM)
        if not version:
            return
        if version == self.head:
            self.head = None
            self.end("unchanged", [NOTHING_SAME % version[:7]])
        commit = promotion.get("commit")
        changed = commit.get("changed") if isinstance(commit, dict) else None
        if isinstance(changed, list) and all(f in GENERATED for f in changed):
            self.head = None
            self.end("unchanged", [NOTHING_GENERATED % version[:7]])

    # -- the writes -----------------------------------------------------------

    def promote(self, p, d, deploy):
        head = self.head
        # The head's own components: each with its path in today's declaration (the head
        # is the commit promoted).
        self.components = [c["name"] for c in d.components if c["name"] in deploy]
        promoted = ["%s:%s" % (c["name"], c["path"]) for c in d.components
                    if c["name"] in deploy]
        backup = self.ctx.backup(list(PATHS))
        if not backup.ok:
            backup.discard()
            self.end("failed", [BACKUP_FAILED], [item("declaration", AGAIN)])
        try:
            data = copy.deepcopy(d.data)
            data["environments"][HOM] = dict(data["environments"].get(HOM) or {},
                                             version=head)
            text = PD.canonical_text(PD.canonical(data))
            if not self.ctx.write_file(DECLARATION, text):
                self.restore_stop(backup, NOT_WRITTEN, "failed")
            self.written.append(DECLARATION)
            a = PP.ci_args(d, p.reads.values["workflows"], p.outputs["defaultBranch"],
                           deploy, (head, promoted), "apply", ref="latest")
            r = self.call(GH, "github_ci-setup", a)
            st = _status(r)
            if st in ("created", "updated"):
                self.made.append("github_ci-setup: %s" % st)
                self.written.append(LOCAL_CI)
            if st not in ("created", "updated", "unchanged") or _pending(r):
                self.restore_stop(backup, first_sentence(r),
                                  st if st in ("failed", "pending") else "failed",
                                  _pending(r))
            if _out(r).get("promoted") != head:
                self.restore_stop(backup, CI_NOT_PROMOTED % head[:7], "failed")
        except End:
            raise
        except BaseException:
            # A limit of the run, an interruption, an unexpected error: nothing written
            # is left behind.
            backup.restore()
            raise
        self.open_pull_request(d, head, backup)

    def restore_stop(self, backup, cause, status, own=()):
        """A stop before the pull request's call: both files back, nothing left
        written."""
        if backup.restore():
            backup.discard()
            self.written = []
            self.made = [l for l in self.made if not l.startswith("github_ci-setup: ")]
            self.head, self.components = None, []
            how = RESTORED_HOW % as_how(cause)
            self.end(status, [cause, RESTORED], [item("promotion", how)] + list(own))
        self.end("failed", [cause, NOT_RESTORED],
                 [item("promotion", NOT_RESTORED_HOW)] + list(own))

    def open_pull_request(self, d, head, backup):
        a = {"owner": d.owner, "name": d.repo_name, "paths": ",".join(PATHS),
             "title": TITLE % head[:7], "note": note(self.components, head), "mode": "apply"}
        try:
            r = self.call(GH, "github_pull-request-open", a)
        except BaseException:
            # Where the files are is not known: they are left as they are.
            backup.discard()
            raise
        o = _out(r)
        pr = o.get("pullRequest") if isinstance(o.get("pullRequest"), dict) else None
        if _status(r) == "created" and pr:
            backup.discard()
            self.made.append("github_pull-request-open: created")
            self.pull_request = {"number": pr.get("number"), "url": pr.get("url")}
            names = _join(self.components)
            pending = [item("pull request #%s is open" % pr.get("number"),
                            MERGE_HOW % (pr.get("url"), head[:7]))] + _pending(r)
            self.end("updated", [PROPOSED % (head[:7], head, names), MERGE_DOES % names],
                     pending, extra=[pr.get("url")])
        if PA._local_branch(r) or _status(r) == "updated":
            # The files are in a local branch (or a pushed one): said as project-apply
            # says it, with this skill as the next command.
            backup.discard()
            st, items, sentences, _changed = PA.proposal_stop(r, self.written, again=AGAIN_HOW)
            self.end(st, sentences, items)
        cause = first_sentence(r)
        if not uncommitted(r):
            # The answer does not tell that nothing was committed or staged: the files are
            # left as they are, and the answer says what is not known.
            backup.discard()
            self.end("failed", (PA._answer(r)[:2] or [cause]) + [UNKNOWN],
                     [item("promotion", UNKNOWN_HOW)] + _pending(r))
        # Nothing was committed: both files back, as for a stop before the call.
        self.restore_stop(backup, cause, "failed", _pending(r))

def run(args, ctx):
    return Promote(args, ctx).run()
