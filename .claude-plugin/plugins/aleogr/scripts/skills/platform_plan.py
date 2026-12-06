"""platform-plan: compare the owner's defaults with the shared platform in Google Cloud
(the shared project with billing, its APIs, the budget alert, the database switch, the
shared Cloud SQL instance, the copies bucket of the shared project), with the login of the organization and with the key of the
DNS provider (whether it is stored in the shared project's secret and whether Cloudflare
accepts it for the domain); print a table of items, state and action. Read-only: it runs no provider command of its own except
tools-check's reads (in this plugin, called as a function), and it invokes the other
plugins' commands with `--read-only` only.

The rules are this module's, pinned by its unit tests (tests/unit/test_platform_plan.py)
and its scenarios. It was built from skills/platform-plan/SKILL.md as that text was
before the skill became a shell over this command (the text is in the repository's
history, at the commit before that change): the same invocations, in the same order, the
same items, states, actions, lines and result block.

The module keeps three things apart, so that platform-apply calls the plan as a
function and gets the same object:

- reading: gather(args, caller) runs steps 1 to 9 and returns a Reads, which holds every
  input (the defaults' values, each called skill's result) and, when a step ended the
  plan, its Failure;
- deciding: items(), status(), outputs(), pending(), resources() are pure functions of
  a Reads; decide() returns a Plan;
- printing: answer_lines(plan) and run().

plan(args, ctx) gives the Plan; run(args, ctx) prints it.

The DNS key (the design of stage 5a, in docs/plans/): two reads, both read-only,
right after the login's. First gcp_secret-describe, which never reads a value; only when
it says `stored`, cloudflare_zone-describe of the DNS plugin, which reads the key hidden
and asks Cloudflare for the zone. Neither the key nor the zone's id is in any result
this module receives, so nothing of them can be in its answer.

The copies bucket (stage 6.1c-1, docs/plans/2026-12-04-stage-6-1c-1.md): step 8, once the
instance exists, gcp-cloud-sql_copies-setup in mode=plan reads the bucket where a database
is copied before it is removed. Its row `copies` comes after the instance's. A bucket that
needs attention is never made or changed: its row says `fix by hand`, the skill's line is
under the table, and platform-apply does not count it among what it makes. The bucket's
name, the shared project's id and the instance's account are in no line of that skill, so
none can be in this answer.

The platform's database administrator (stage 6.2a, docs/plans/2026-12-06-stage-6-2a.md):
step 9, right after the copies and under the same condition (the instance exists),
gcp-cloud-sql_admin-setup in mode=plan reads the account that runs SQL inside the shared
instance. Its row `database admin` comes after `copies`. An administrator that needs
attention is treated exactly as a copies bucket that does (Reads.attention serves both
rows): never made or changed, `fix by hand`, the skill's lines under the table, not counted
among what platform-apply makes, and it holds no other step. Under the table go that
skill's own lines, as it wrote them, when the Data API is off, when the administrator's
database user was not read, and when it needs attention; none of them names an account, a
member, the shared project's id or a database user, and Google's text is in none.
"""

import importlib.util
import json
import os
import re
import sys

import aleogr_common as common

FAMILY = "orchestrator"
PROVIDER = "aleogr"
ACTION = "platform-plan"
RESULT_MODE = "plan"  # mode is always plan
COST = {"fixed": False, "notes": "read-only plan"}

CLOUD = "aleogr-cloud-gcp"
DB = "aleogr-db-gcp-cloud-sql"
DNS = "aleogr-dns-cloudflare"
# Every other plugin's command this skill can call, in any path, in the order it first
# calls them: asked `--suite` (ctx.check_suites) right after the arguments are validated
# and before the first read, so that a plugin of another release ends the run before
# anything is read or written. A unit test checks the list against the module's calls.
SUITE_COMMANDS = (CLOUD, DB, DNS)
# The commands that must be installed before the first read: a platform's run without the
# DNS plugin ends at once with the fixed sentence that names it (common.NOT_FOUND_SENTENCE).
# The others, when not installed, end the plan where it first calls them, as before.
REQUIRED_COMMANDS = (DNS,)


def _tools_check():
    """This plugin's tools-check module, loaded by its file path (a unit test loads this
    module by path too, where `skills` may be another plugin's package)."""
    name = "aleogr_plugin_tools_check"
    if name not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools_check.py")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


TC = _tools_check()

# ---------------------------------------------------------------------------
# Items, states and actions (word for word)

ITEMS = ("shared project", "services", "budget alert", "database switch",
         "database instance", "copies", "database admin", "login", "dns")
COPIES = "copies"
ADMIN = "database admin"
NONE = "none"
CREATE = "create"
UPDATE = "update"
PREPARE = "prepare"
FIX_BY_HAND = "fix by hand"
BLOCKED = "blocked"
UNKNOWN = "unknown"
NOT_CHECKED_PROJECT = "not checked, will be checked after the project exists"
NOT_CHECKED_SERVICES = "not checked, will be checked after the services are enabled"
NOT_CHECKED_SWITCH = "not checked, the database switch is blocked"
NOT_CHECKED_INSTANCE = "not checked, will be checked after the instance exists"
NOT_CHECKED = "not checked"
NOT_PREPARED = "not prepared"
NEEDS_ATTENTION = "needs attention"
# The states gcp-cloud-sql_admin-setup gives (its outputs' `state`), and the status its
# plan ends with for each: any other pair ends the plan.
ADMIN_READY = "ready"
ADMIN_NOT_READ = "ready, its database user not read"
ADMIN_MISSING = "missing"
ADMIN_INCOMPLETE = "incomplete"
ADMIN_STATES = {ADMIN_READY: "unchanged", ADMIN_NOT_READ: "unchanged",
                ADMIN_MISSING: "would-update", ADMIN_INCOMPLETE: "would-update"}
READY = "ready"
REFUSED = "refused"
BUDGET_API = "billingbudgets.googleapis.com"
SECRET_API = "secretmanager.googleapis.com"
# The services of the shared project that the rows `database switch` and `database
# instance` need before they can be read (steps 6 and 7), taken from what their two
# skills call. The switch (gcp-cloud-sql_instance-switch-setup): Resource Manager (the
# project's number and its IAM policy), IAM (the role, the account, the pool and its
# provider), Cloud Scheduler (the two night jobs), and the two APIs of the keyless
# login it prepares for the workflow (IAM Credentials, Security Token Service). The
# instance (gcp-cloud-sql_instance-describe, and the create that follows it): Cloud SQL
# Admin, and Cloud Scheduler, whose night job the create runs to stop the instance.
# Step 7 follows step 6, so while a service of either list is to enable both rows are
# `not checked, will be checked after the services are enabled`, as before. A service of
# platform.shared.services that is in neither list (the Budget API, Secret Manager)
# does not hold them: an existing switch and instance are read and shown as they are
# while such a service is still to enable.
SWITCH_SERVICES = ("cloudresourcemanager.googleapis.com", "iam.googleapis.com",
                   "iamcredentials.googleapis.com", "sts.googleapis.com",
                   "cloudscheduler.googleapis.com")
INSTANCE_SERVICES = ("sqladmin.googleapis.com", "cloudscheduler.googleapis.com")
RUNNING_STATES = ("running", "starting", "creating")

# The weeknight and weekend jobs of the switch, by the part names of its lastRunFailed.
JOB_NAMES = {"job-weeknight": "aleogr-shared-stop-weeknight",
             "job-weekend": "aleogr-shared-stop-weekend"}

# ---------------------------------------------------------------------------
# Sentences: the prescribed ones word for word, the others fixed here

PLAN_AGAIN = "/aleogr:platform-plan"
APPLY_CONFIRMED = "/aleogr:platform-apply confirm=yes"
COST_LINE = ("Cost: the database instance has a fixed cost of about R$ 50 per month while "
             "stopped, from its creation.")
LAST_RUN_LINE = ("The last run of %s failed: the night stop may not be working and the "
                 "instance may have been left running. Check the instance's state and send this "
                 "output.")
RUNNING_LINE = ("The database instance is running and is charged by the hour until it is "
                "stopped: /aleogr-db-gcp-cloud-sql:gcp-cloud-sql_instance-stop projectId=%s "
                "instance=%s")
LOGIN_NOT_CHECKED_LINE = ("The login of the organization could not be checked; "
                          "/aleogr:platform-apply confirm=yes reads it again and prepares it when "
                          "it is not prepared.")
DNS_REFUSED_LINE = ("The DNS key stored in the secret %s is not accepted by Cloudflare for "
                    "the domain %s: the section DNS of /aleogr:platform-apply confirm=yes says "
                    "how to create a new token and store it.")
DNS_NOT_CHECKED_LINE = ("The DNS key could not be checked; /aleogr:platform-apply confirm=yes "
                        "reads it again and creates its secret when it is missing.")
# The secret holds a key, but Cloudflare could not be asked about it: nothing is left for
# platform-apply to make, so the line never sends the owner to it.
DNS_KEY_NOT_CHECKED_LINE = ("The DNS key is stored, but whether Cloudflare accepts it could "
                            "not be checked; nothing is to be made for it: run "
                            "/aleogr:platform-plan again later.")
DNS_KEY_NOT_CHECKED_HOW = ("the DNS key is stored but could not be checked: run "
                           "/aleogr:platform-plan again later")
ONLY_KEY_NOT_CHECKED = ("Nothing is to be made now: run /aleogr:platform-plan again later, to "
                        "check the DNS key.")
# The secret is not there only because its API is still to enable: said plainly, so the
# row `dns` does not read as something that went wrong.
DNS_API_LINE = ("The DNS key waits for the Secret Manager API (%s), which is not enabled in "
                "the shared project yet: /aleogr:platform-apply confirm=yes enables it, then "
                "creates the empty secret.") % SECRET_API
NOTHING_TO_DO = "nothing to do"
# The copies bucket (step 8): said whenever platform-apply makes it; no cost line (an
# empty bucket costs nothing measurable).
COPIES_LINE = "Copies of removed databases are kept 30 days in a bucket of the shared project."
# What needs attention (the copies bucket, the database administrator, or both) and
# nothing else is to be made: platform-apply has nothing to make, so the line never sends
# the owner to it. One sentence serves both rows (only_attention()).
ONLY_ATTENTION = "Nothing is to be made by /aleogr:platform-apply: %s need%s attention, by hand."
ATTENTION_NAMES = {COPIES: "the copies bucket of the shared project",
                   ADMIN: "the platform's database administrator"}
# The `how` of a row that needs attention whose skill gave none.
ATTENTION_HOW = {
    COPIES: ("look at the copies bucket of the shared project in the Cloud Storage "
             "page of the shared project: it is not what this tooling makes, and "
             "this tooling never changes it"),
    ADMIN: ("look at the platform's database administrator in the IAM pages of the shared "
            "project: it is not what this tooling makes, and this tooling never changes it"),
}
# The lines of gcp-cloud-sql_admin-setup relayed under the table as it wrote them, found by
# how they start: the Data API is off; the administrator's database user was not read.
ADMIN_RELAYED = ("The Data API of the shared instance is off",
                 "The administrator's database user was not read")

# Fixed here (the SKILL.md leaves their wording to the answer).
ONLY_GCP = "Only GCP is implemented: cloud.provider in defaults.json is not gcp."
ONLY_GCP_HOW = "only GCP is implemented: set cloud.provider to gcp in defaults.json"
ONLY_CLOUDFLARE = ("Only Cloudflare is implemented: platform.dns.provider in defaults.json is "
                   "not cloudflare.")
ONLY_CLOUDFLARE_HOW = ("only Cloudflare is implemented: set platform.dns.provider to cloudflare "
                       "in defaults.json")
ARGUMENT_UNKNOWN = ("%s is not an argument of platform-plan: its one argument is "
                    "projectId=<id>.")
PROJECT_ID_INVALID = ("projectId is not valid: it must have 6 to 30 characters of a-z, 0-9 "
                      "and -, start with a letter and not end with -.")
ARGUMENTS_HOW = "give only projectId=<id>, or no argument"
NEEDS_CHANGES = "%d item%s need%s changes: /aleogr:platform-apply confirm=yes %s."
CREATES_THEM = "creates them"
CREATES_IT = "creates it"
PREPARES_LOGIN = "prepares the login as far as a command can"
PREPARES_DNS = "prepares the DNS key as far as a command can"
PREPARES_LOGIN_AND_DNS = "prepares the login and the DNS key as far as a command can"
SHOWS_DNS = "shows how to store a new DNS key"
BLOCKED_LINE = "The item %s is blocked: %s."

_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")


class Failure(object):
    """A step that ended the plan with failed: the sentence of the answer, the item it
    blocks, and the pending items (each with the fix or next command)."""

    def __init__(self, sentence, item, pending, called=False):
        self.sentence = sentence
        self.item = item
        self.pending = list(pending)
        # The plan ended on a read of a skill it invoked (its sentence is that skill's),
        # or on a command of another suite (PluginVersion).
        self.called = called


def pending_item(item, how):
    return {"item": item, "reason": "manual", "how": how}


def _out(result):
    o = result.get("outputs") if isinstance(result, dict) else None
    return o if isinstance(o, dict) else {}


def _status(result):
    return result.get("status") if isinstance(result, dict) else None


def _answer(result):
    lines = result.get("answer") if isinstance(result, dict) else None
    return [l for l in (lines or []) if isinstance(l, str)]


def cause(result):
    """The sentence a called skill gave for its failure: its first answer line."""
    for l in _answer(result):
        if l.strip():
            return l.strip()
    return "%s ended %s." % ((result.get("action") if isinstance(result, dict) else None)
                             or "A skill", _status(result))


def as_how(sentence):
    """A sentence as the start of a `how`: without its final period or its own advice
    to run it again."""
    s = sentence.strip()
    for tail in (", then run this again.", " Run this same skill again.", "."):
        if s.endswith(tail):
            return s[:-len(tail)]
    return s


# ---------------------------------------------------------------------------
# The defaults


class Invalid(Exception):
    pass


def _number_text(v):
    """A number of defaults.json as an argument: 100 is `100`, 0.5 is `0.5`, 1.0 is `1.0`
    (as the owner's defaults write it)."""
    if isinstance(v, bool):
        raise Invalid("not a number")
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    raise Invalid("not a number")


class Defaults(object):
    """defaults.json of this plugin, read once; get() raises Invalid naming what is
    missing."""

    def __init__(self, path):
        self.path = path
        self._data = None
        self._read = False

    def load(self):
        if not self._read:
            self._read = True
            try:
                with open(self.path, encoding="utf-8") as f:
                    self._data = json.loads(f.read())
            except (OSError, ValueError, UnicodeDecodeError):
                self._data = None
        if not isinstance(self._data, dict):
            raise Invalid("defaults.json of the plugin aleogr could not be read")
        return self._data

    def get(self, dotted, kind="str"):
        v = self.load()
        for part in dotted.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        ok = {
            "str": lambda x: isinstance(x, str) and x != "",
            "list": lambda x: (isinstance(x, list) and x != []
                               and all(isinstance(i, str) and i for i in x)),
            "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
            "numbers": lambda x: (isinstance(x, list) and x != [] and all(
                isinstance(i, (int, float)) and not isinstance(i, bool) for i in x)),
        }[kind](v)
        if not ok:
            raise Invalid("defaults.json of the plugin aleogr has no %s" % dotted)
        return v


# The values the plan takes (step 1), and those platform-apply takes as well.
PLAN_VALUES = (
    ("project", "platform.shared.project", "str"),
    ("services", "platform.shared.services", "list"),
    ("displayName", "platform.budget.displayName", "str"),
    ("amount", "platform.budget.amount", "number"),
    ("currency", "platform.budget.currency", "str"),
    ("thresholds", "platform.budget.thresholds", "numbers"),
    ("instance", "platform.database.instance", "str"),
    ("timeZone", "platform.switch.timeZone", "str"),
    ("weeknightStop", "platform.switch.weeknightStop", "str"),
    ("weekendStop", "platform.switch.weekendStop", "str"),
    ("repository", "platform.switch.repository", "str"),
    ("region", "cloud.region", "str"),
    ("domain", "domain", "str"),
    ("dnsSecret", "platform.dns.secret", "str"),
)
APPLY_VALUES = (
    ("version", "platform.database.version", "str"),
    ("tier", "platform.database.tier", "str"),
    ("edition", "platform.database.edition", "str"),
    ("storageGb", "platform.database.storageGb", "number"),
    ("backupStartUtc", "platform.database.backupStartUtc", "str"),
    ("retainedBackups", "platform.database.retainedBackups", "number"),
)


def read_values(defaults, wanted):
    """The values as the skills take them (text), or Invalid."""
    values = {}
    for key, dotted, kind in wanted:
        v = defaults.get(dotted, kind)
        if kind == "number":
            v = _number_text(v)
        elif kind == "numbers":
            v = [_number_text(x) for x in v]
        values[key] = v
    return values


# ---------------------------------------------------------------------------
# Reading: steps 1 to 9


class Reads(object):
    """Everything the plan read, and the Failure that ended it (or None)."""

    def __init__(self, args):
        self.args = dict(args)
        self.failure = None
        self.values = {}
        self.gcloud = None  # tools-check (a tools_check.Check)
        self.environment = None  # step 3
        self.login = None  # step 3, gcp_login-describe
        self.secret = None  # step 3, gcp_secret-describe (the DNS key's container)
        self.zone = None  # step 3, cloudflare_zone-describe (only when the secret is stored)
        self.services = None  # step 4
        self.budget = None  # step 5 (None: not run)
        self.budget_checked = False  # step 5 was reached (run or skipped by its rule)
        self.switch = None  # step 6
        self.instance = None  # step 7
        self.copies = None  # step 8 (only once the instance exists)
        self.admin = None  # step 9 (only once the instance exists)
        self.reached = 0  # the last step reached (3 to 9)

    @property
    def exists(self):
        return _out(self.environment).get("exists") is True

    @property
    def project_id(self):
        if not self.exists:
            return None
        pid = _out(self.environment).get("projectId")
        return pid if isinstance(pid, str) and pid else None

    @property
    def billing_linked(self):
        return _out(self.environment).get("billingLinked") is True

    @property
    def services_unchanged(self):
        return _status(self.services) == "unchanged"

    @property
    def services_missing(self):
        """The services the plan of gcp_services-enable would enable (would-update): a
        list of names, or None when it gave no such list."""
        if _status(self.services) != "would-update":
            return None
        names = _out(self.services).get("enabled")
        if not isinstance(names, list) or not names or not all(
                isinstance(n, str) and n for n in names):
            return None
        return list(names)

    @property
    def database_services_enabled(self):
        """The rows `database switch` and `database instance` can be read (steps 6 and
        7): every service is enabled, or those still to enable are known and none of
        them is one the two rows need (SWITCH_SERVICES, INSTANCE_SERVICES)."""
        if self.services_unchanged:
            return True
        missing = self.services_missing
        if missing is None:
            return False
        return not any(n in SWITCH_SERVICES or n in INSTANCE_SERVICES for n in missing)

    @property
    def attention(self):
        """The rows whose skill read what it looks after and said it needs attention (the
        copies bucket, the database administrator), in the rows' order: never made or
        changed, never counted, and holding no other step."""
        return tuple(name for name, result in ((COPIES, self.copies), (ADMIN, self.admin))
                     if result is not None and _status(result) == "blocked"
                     and _out(result).get("state") == NEEDS_ATTENTION)

    @property
    def admin_state(self):
        """The administrator's state as its skill's plan gave it, when the status it ended
        with is that state's; None otherwise (not read, or an answer not understood)."""
        state = _out(self.admin).get("state")
        if isinstance(state, str) and ADMIN_STATES.get(state) == _status(self.admin):
            return state
        return None

    @property
    def key_not_checked(self):
        """The secret holds a key and the read of the zone could not tell whether
        Cloudflare accepts it."""
        return secret_state(self) == "stored" and dns_row(self)[1] == NOT_CHECKED


class Caller(object):
    """How gather() invokes the skills: call(command, skill, args) runs another plugin's
    command with `--read-only` (a plan only reads), tools(command) is this plugin's
    tools-check. A command of another suite raises PluginVersion. A unit test gives its
    own Caller."""

    def __init__(self, ctx):
        self.ctx = ctx

    def call(self, command, skill, args):
        r = common.call_plugin(command, skill, args, read_only=True, caller=self.ctx.plugin)
        if r.get("callError") == "version":
            raise common.PluginVersion(r)
        return r

    def suites(self, commands, required=()):
        """Every command the plan can call, asked `--suite` before its first read
        (ctx.check_suites): PluginVersion on a command of another suite. Returns None,
        or the fixed failure of a command of `required` that is not installed."""
        return self.ctx.check_suites(commands, required=required)

    def tools(self, command):
        return TC.check(command, self.ctx.read)

    def defaults_path(self):
        return self.ctx.plugin_path("defaults.json")


def validate_args(args):
    for k in args:
        if k != "projectId":
            return ARGUMENT_UNKNOWN % k
    if "projectId" in args and not _PROJECT_ID.match(args["projectId"] or ""):
        return PROJECT_ID_INVALID
    return None


def _capital(s):
    return s[:1].upper() + s[1:]


def _call_failure(result, item, again):
    sentence = cause(result)
    return Failure(sentence, item, [pending_item(item, "%s, then run %s again"
                                                 % (as_how(sentence), again))], called=True)


def gather(args, caller, again=None, wanted=PLAN_VALUES):
    """Steps 1 to 9. Returns a Reads; r.failure is set when a step ended the plan.
    `again`: the command the owner ran (by default this plan's own), named in a `how`.
    `wanted`: the defaults' values to take (platform-apply takes more). A command of
    another suite ends the plan at once with its sentence."""
    r = Reads(args)
    r.again = again or PLAN_AGAIN
    try:
        _gather(args, caller, r, wanted)
    except common.PluginVersion as e:
        r.failure = Failure(e.sentence, "plugins", [pending_item("plugins", as_how(e.sentence))],
                            called=True)
    return r


def _gather(args, caller, r, wanted):
    # The argument, before any command.
    problem = validate_args(args)
    if problem:
        r.failure = Failure(problem, "arguments", [pending_item("arguments", ARGUMENTS_HOW)])
        return
    # The versions, before the first read (PluginVersion ends the plan, as in gather), and
    # the DNS plugin, which must be installed: its fixed sentence, alone, with no row.
    absent = caller.suites(SUITE_COMMANDS, REQUIRED_COMMANDS)
    if absent is not None:
        sentence = cause(absent)
        r.failure = Failure(sentence, "plugins", [pending_item("plugins", as_how(sentence))],
                            called=True)
        return

    # Step 1: the defaults.
    defaults = Defaults(caller.defaults_path())
    try:
        provider = defaults.get("cloud.provider")
    except Invalid as e:
        r.failure = Failure("%s." % _capital(str(e)), "defaults",
                            [pending_item("defaults", str(e))])
        return
    if provider != "gcp":
        r.failure = Failure(ONLY_GCP, "provider", [pending_item("provider", ONLY_GCP_HOW)])
        return
    try:
        dns_provider = defaults.get("platform.dns.provider")
        r.values = read_values(defaults, wanted)
    except Invalid as e:
        r.failure = Failure("%s." % _capital(str(e)), "defaults",
                            [pending_item("defaults", str(e))])
        return
    if dns_provider != "cloudflare":
        r.failure = Failure(ONLY_CLOUDFLARE, "provider",
                            [pending_item("provider", ONLY_CLOUDFLARE_HOW)])
        return
    v = r.values

    # Step 2: tools-check.
    r.gcloud = caller.tools("gcloud")
    if not r.gcloud.ok:
        tool = r.gcloud.tool
        r.failure = Failure("%s is %s: the fix is %s, then run %s again."
                            % (tool["name"], TC.STATE_WORDS[tool["state"]], tool["fix"],
                               r.again), "gcloud", [pending_item("gcloud", tool["fix"])])
        return

    # Step 3: the shared project, then the login, then the DNS key.
    r.reached = 3
    if args.get("projectId"):
        a = {"projectId": args["projectId"]}
    else:
        a = {"project": v["project"], "platform": "shared"}
    r.environment = caller.call(CLOUD, "gcp_environment-describe", a)
    if _status(r.environment) == "failed" or _out(r.environment).get("exists") not in (
            True, False):
        r.failure = _call_failure(r.environment, "shared project", r.again)
        return
    if not r.exists:
        return
    pid = r.project_id
    if pid is None:
        r.failure = _call_failure(r.environment, "shared project", r.again)
        return
    r.login = caller.call(CLOUD, "gcp_login-describe", {"projectId": pid})
    # The DNS key: whether its secret holds a value (never read here); only then whether
    # Cloudflare accepts it for the domain. A failure of either is the row's, never the
    # plan's.
    r.secret = caller.call(CLOUD, "gcp_secret-describe",
                           {"projectId": pid, "secret": v["dnsSecret"]})
    if secret_state(r) == "stored":
        r.zone = caller.call(DNS, "cloudflare_zone-describe",
                             {"projectId": pid, "secret": v["dnsSecret"],
                              "domain": v["domain"]})

    # Step 4: services.
    r.reached = 4
    r.services = caller.call(CLOUD, "gcp_services-enable",
                             {"projectId": pid, "services": ",".join(v["services"]),
                              "mode": "plan"})
    if _status(r.services) not in ("unchanged", "would-update"):
        r.failure = _call_failure(r.services, "services", r.again)
        return

    # Step 5: the budget, only when its prerequisites are met.
    r.reached = 5
    r.budget_checked = True
    already = _out(r.services).get("alreadyEnabled") or []
    if r.billing_linked and (r.services_unchanged or BUDGET_API in already):
        r.budget = caller.call(CLOUD, "gcp_budget-alert-setup",
                               {"displayName": v["displayName"], "amount": v["amount"],
                                "currency": v["currency"],
                                "thresholds": ",".join(v["thresholds"]),
                                "quotaProject": pid, "mode": "plan"})
        if _status(r.budget) not in ("would-create", "would-update", "unchanged"):
            r.failure = _call_failure(r.budget, "budget alert", r.again)
            return

    # Steps 6 and 7 wait only for the services they need (SWITCH_SERVICES,
    # INSTANCE_SERVICES): another service still to enable does not hide them.
    if not r.database_services_enabled:
        return

    # Step 6: the database switch.
    r.reached = 6
    r.switch = caller.call(DB, "gcp-cloud-sql_instance-switch-setup", switch_args(v, pid,
                                                                                  "plan"))
    st = _status(r.switch)
    if st == "pending":
        items = [x for x in (r.switch.get("pending") or []) if isinstance(x, dict)]
        r.failure = Failure(cause(r.switch), "database switch",
                            items or [pending_item("database switch", r.again)], called=True)
        return
    if st not in ("unchanged", "would-create", "would-update"):
        r.failure = _call_failure(r.switch, "database switch", r.again)
        return

    # Step 7: the database instance.
    r.reached = 7
    r.instance = caller.call(DB, "gcp-cloud-sql_instance-describe",
                             {"projectId": pid, "instance": v["instance"]})
    if _status(r.instance) == "failed" or _out(r.instance).get("exists") not in (True, False):
        r.failure = _call_failure(r.instance, "database instance", r.again)
        return

    # Step 8: the copies bucket, once the instance exists (its own account is the one
    # the bucket lets write a copy).
    if _out(r.instance).get("exists") is not True:
        return
    r.reached = 8
    r.copies = caller.call(DB, "gcp-cloud-sql_copies-setup", copies_args(v, pid, "plan"))
    if not (_status(r.copies) in ("unchanged", "would-update") or COPIES in r.attention):
        r.failure = _call_failure(r.copies, COPIES, r.again)
        return

    # Step 9: the platform's database administrator, under the same condition. A copies
    # bucket that needs attention does not hold it.
    r.reached = 9
    r.admin = caller.call(DB, "gcp-cloud-sql_admin-setup", admin_args(v, pid, "plan"))
    if not (r.admin_state is not None or ADMIN in r.attention):
        r.failure = _call_failure(r.admin, ADMIN, r.again)
        return


def secret_state(r):
    """What gcp_secret-describe read: `missing`, `empty` or `stored`; None when it was not
    run, failed, or said anything else."""
    if r.secret is None or _status(r.secret) == "failed":
        return None
    s = _out(r.secret).get("secret")
    return s if s in ("missing", "empty", "stored") else None


def copies_args(v, project_id, mode):
    """The copies bucket's arguments, as step 8 (plan) and platform-apply write them."""
    return {"sharedProjectId": project_id, "instance": v["instance"], "region": v["region"],
            "mode": mode}


def admin_args(v, project_id, mode):
    """The administrator's arguments, as step 9 (plan) and platform-apply write them."""
    return {"sharedProjectId": project_id, "instance": v["instance"], "mode": mode}


def attention_pending(r, name):
    """The pending items of a row that needs attention (`copies`, `database admin`), as
    its skill gave them (one with this module's own `how` when it gave none)."""
    result = {COPIES: r.copies, ADMIN: r.admin}[name]
    items = [x for x in (result.get("pending") or []) if isinstance(x, dict)
             and x.get("how")] if isinstance(result, dict) else []
    return items or [{"item": name, "reason": NEEDS_ATTENTION, "how": ATTENTION_HOW[name]}]


def only_attention(names):
    """The last line of a plan whose only rows with an action need attention."""
    what = [ATTENTION_NAMES[n] for n in names]
    return ONLY_ATTENTION % (" and ".join(what), "s" if len(what) == 1 else "")


def switch_args(v, project_id, mode):
    """The switch's arguments, as steps 6 (plan) and 4.4 of platform-apply write them."""
    return {"projectId": project_id, "instance": v["instance"], "region": v["region"],
            "timeZone": v["timeZone"], "weeknightStop": v["weeknightStop"],
            "weekendStop": v["weekendStop"], "repository": v["repository"], "mode": mode}


# ---------------------------------------------------------------------------
# Deciding


def project_row(r):
    if r.environment is None:
        return None
    if r.failure is not None and r.failure.item == "shared project":
        return ("shared project", UNKNOWN, BLOCKED)
    if not r.exists:
        return ("shared project", "missing", CREATE)
    if r.billing_linked:
        return ("shared project", "ready", NONE)
    return ("shared project", "billing not linked", UPDATE)


def services_row(r):
    if r.environment is not None and not r.exists and r.failure is None:
        return ("services", NOT_CHECKED_PROJECT, CREATE)
    if r.services is None:
        return None
    st = _status(r.services)
    if st == "unchanged":
        return ("services", "all enabled", NONE)
    if st == "would-update":
        return ("services", "missing: %s" % ", ".join(_out(r.services).get("enabled") or []),
                UPDATE)
    return ("services", UNKNOWN, BLOCKED)


def budget_row(r):
    if r.environment is not None and not r.exists and r.failure is None:
        return ("budget alert", NOT_CHECKED_PROJECT, CREATE)
    if not r.budget_checked:
        return None
    if r.budget is None:
        return ("budget alert", NOT_CHECKED_SERVICES, CREATE)
    st = _status(r.budget)
    o = _out(r.budget)
    if st == "would-create":
        return ("budget alert", "missing", CREATE)
    if st == "would-update":
        differs = o.get("differs") or []
        return ("budget alert", "differs: %s" % "; ".join(str(d) for d in differs), UPDATE)
    if st == "unchanged":
        return ("budget alert", "exists" if o.get("compared") is not False
                else "exists, not compared", NONE)
    return ("budget alert", UNKNOWN, BLOCKED)


def switch_row(r):
    if r.environment is not None and not r.exists and r.failure is None:
        return ("database switch", NOT_CHECKED_PROJECT, CREATE)
    if not r.budget_checked or (r.failure is not None and r.reached < 6):
        return None
    if not r.database_services_enabled:
        return ("database switch", NOT_CHECKED_SERVICES, CREATE)
    st = _status(r.switch)
    missing = ", ".join(_out(r.switch).get("missing") or [])
    if st == "unchanged":
        return ("database switch", "ready", NONE)
    if st == "would-create":
        return ("database switch", "missing", CREATE)
    if st == "would-update":
        return ("database switch", "incomplete: %s" % missing, UPDATE)
    if st == "pending":
        return ("database switch", "incomplete: %s" % missing, BLOCKED)
    return ("database switch", UNKNOWN, BLOCKED)


def instance_row(r):
    if r.environment is not None and not r.exists and r.failure is None:
        return ("database instance", NOT_CHECKED_PROJECT, CREATE)
    if not r.budget_checked or (r.failure is not None and r.reached < 6):
        return None
    if not r.database_services_enabled:
        return ("database instance", NOT_CHECKED_SERVICES, CREATE)
    if r.reached < 7:
        return ("database instance", NOT_CHECKED_SWITCH, BLOCKED)
    o = _out(r.instance)
    if r.failure is not None and r.failure.item == "database instance":
        return ("database instance", UNKNOWN, BLOCKED)
    if o.get("exists") is False:
        return ("database instance", "missing", CREATE)
    return ("database instance", "exists, %s" % o.get("state"), NONE)


def after_instance_row(r, name):
    """A row read only once the instance exists (`copies`, step 8; `database admin`, step
    9), for as long as its skill's answer does not decide it: it waits for what the
    instance waits for, and is made after it. Returns (True, row) with the row to show
    (None: no row), or (False, None) when the skill's answer decides."""
    if r.environment is not None and not r.exists and r.failure is None:
        return True, (name, NOT_CHECKED_PROJECT, CREATE)
    if not r.budget_checked or (r.failure is not None and r.reached < 6):
        return True, None
    if not r.database_services_enabled:
        return True, (name, NOT_CHECKED_SERVICES, CREATE)
    if r.reached < 7:
        return True, (name, NOT_CHECKED_SWITCH, BLOCKED)
    if r.failure is not None and r.failure.item == "database instance":
        return True, (name, NOT_CHECKED, BLOCKED)
    if _out(r.instance).get("exists") is False:
        return True, (name, NOT_CHECKED_INSTANCE, CREATE)
    if r.failure is not None and r.failure.item == name:
        return True, (name, UNKNOWN, BLOCKED)
    if r.failure is not None and (r.failure.item, name) == (COPIES, ADMIN):
        # The read of the copies ended the plan before the administrator's.
        return True, (name, NOT_CHECKED, BLOCKED)
    if name in r.attention:
        return True, (name, NEEDS_ATTENTION, FIX_BY_HAND)
    return False, None


def copies_row(r):
    """The copies bucket: read only once the instance exists (step 8)."""
    done, shown = after_instance_row(r, COPIES)
    if done:
        return shown
    o = _out(r.copies)
    st = _status(r.copies)
    if st == "unchanged" and o.get("state") == "as declared":
        return ("copies", "as declared", NONE)
    if st == "would-update" and o.get("bucketExists") is True:
        roles = [x for x in (o.get("missing") or []) if isinstance(x, str) and x != "bucket"]
        return ("copies", "incomplete: %s" % ", ".join(roles), UPDATE)
    if st == "would-update":
        return ("copies", "missing", CREATE)
    return ("copies", UNKNOWN, BLOCKED)


def admin_row(r):
    """The platform's database administrator: read only once the instance exists (step
    9), right after the copies."""
    done, shown = after_instance_row(r, ADMIN)
    if done:
        return shown
    state = r.admin_state
    if state in (ADMIN_READY, ADMIN_NOT_READ):
        return (ADMIN, state, NONE)
    if state == ADMIN_MISSING:
        return (ADMIN, "missing", CREATE)
    if state == ADMIN_INCOMPLETE:
        pieces = [x for x in (_out(r.admin).get("missing") or []) if isinstance(x, str)]
        return (ADMIN, "incomplete: %s" % ", ".join(pieces), UPDATE)
    return (ADMIN, UNKNOWN, BLOCKED)


def login_row(r):
    if r.environment is not None and not r.exists and r.failure is None:
        return ("login", NOT_CHECKED_PROJECT, PREPARE)
    if r.login is None:
        return None
    if _status(r.login) == "failed":
        return ("login", NOT_CHECKED, PREPARE)
    if _out(r.login).get("prepared") is True:
        return ("login", "prepared", NONE)
    return ("login", "not prepared", PREPARE)


def dns_row(r):
    if r.environment is not None and not r.exists and r.failure is None:
        return ("dns", NOT_CHECKED_PROJECT, PREPARE)
    if r.secret is None:
        return None
    secret = secret_state(r)
    if secret is None:
        return ("dns", NOT_CHECKED, PREPARE)
    if secret != "stored":
        return ("dns", NOT_PREPARED, PREPARE)
    key = _out(r.zone).get("key") if _status(r.zone) != "failed" else None
    if key == "ready":
        return ("dns", READY, NONE)
    if key == "refused":
        return ("dns", REFUSED, FIX_BY_HAND)
    if key == "not stored":
        return ("dns", NOT_PREPARED, PREPARE)
    return ("dns", NOT_CHECKED, PREPARE)


def items(r):
    """The rows (item, state, action), in the fixed order; only those checked. A command
    of another suite ends the plan with no row: nothing read before it is decided."""
    if r.failure is not None and r.failure.item == "plugins":
        return []
    rows = [f(r) for f in (project_row, services_row, budget_row, switch_row, instance_row,
                           copies_row, admin_row, login_row, dns_row)]
    return [row for row in rows if row is not None]


def row(rows, name):
    for x in rows:
        if x[0] == name:
            return x
    return None


def status(r, rows):
    if r.failure is not None:
        return "failed"
    if all(x[2] == NONE for x in rows):
        return "unchanged"
    if row(rows, "shared project") and row(rows, "shared project")[2] == CREATE:
        return "would-create"
    return "would-update"


def outputs(r, rows):
    return {"projectId": r.project_id,
            "items": [{"item": i, "state": s, "action": a} for i, s, a in rows]}


def pending(r):
    return list(r.failure.pending) if r.failure is not None else []


def resources(r, name=None):
    pid = r.project_id
    if pid is None:
        return []
    return [{"type": "project", "id": pid, "name": name or r.values.get("project"),
             "labels": {}}]


class Plan(object):
    """What the plan decided: the Reads it came from, the rows, the status, the outputs,
    the pending items and the resources. platform-apply takes this object."""

    def __init__(self, reads, rows, status, outputs, pending, resources):
        self.reads = reads
        self.items = rows
        self.status = status
        self.outputs = outputs
        self.pending = pending
        self.resources = resources

    @property
    def failure(self):
        return self.reads.failure

    @property
    def project_id(self):
        return self.reads.project_id

    def action(self, name):
        x = row(self.items, name)
        return x[2] if x else None

    def state(self, name):
        x = row(self.items, name)
        return x[1] if x else None

    @property
    def instance_state(self):
        """The instance's state as its describe read it (None when not read, or when it
        does not exist)."""
        o = _out(self.reads.instance)
        return o.get("state") if o.get("exists") is True else None

    @property
    def instance_exists(self):
        """True, False, or None when the instance was not read."""
        e = _out(self.reads.instance).get("exists")
        return e if e in (True, False) else None


def decide(r):
    rows = items(r)
    return Plan(r, rows, status(r, rows), outputs(r, rows), pending(r), resources(r))


def plan(args, ctx, caller=None, again=None, wanted=PLAN_VALUES):
    """The whole plan, read and decided, not printed. `again`: the command the owner ran
    when another skill invokes the plan (platform-apply), named in a `how`."""
    return decide(gather(args, caller or Caller(ctx), again, wanted))


# ---------------------------------------------------------------------------
# Printing


def switch_secrets(result):
    """The `GitHub secrets` section of a switch result's answer (its title to its last
    line), or None when it printed none."""
    lines = _answer(result)
    if "GitHub secrets" not in lines:
        return None
    start = lines.index("GitHub secrets")
    out = lines[start:]
    while out and not out[-1].strip():
        out.pop()
    return out


def lines_under(p):
    """The lines under the table, as they apply: the cause of a stop, the cost line, the
    copies' line, the database administrator's own lines, the last runs of the night jobs, the running instance, the login not checked, the DNS key
    refused, not checked, or waiting for its API."""
    r = p.reads
    out = []
    if p.failure is not None and p.items:
        out.append(p.failure.sentence)
    if p.action("database instance") == CREATE:
        out.append(COST_LINE)
    if p.action("copies") in (CREATE, UPDATE):
        out.append(COPIES_LINE)
    elif COPIES in r.attention:
        out.append(cause(r.copies))
    if ADMIN in r.attention:
        out += [l.strip() for l in _answer(r.admin) if l.strip()]
    elif r.admin_state is not None:
        out += [l.strip() for l in _answer(r.admin) if l.strip().startswith(ADMIN_RELAYED)]
    failed_jobs = _out(r.switch).get("lastRunFailed") or [] if r.switch is not None else []
    if failed_jobs:
        names = [JOB_NAMES.get(j, j) for j in failed_jobs]
        out.append(LAST_RUN_LINE % (" and ".join(names)))
    st = p.state("database instance") or ""
    if st in ("exists, %s" % s for s in RUNNING_STATES):
        out.append(RUNNING_LINE % (r.project_id, r.values["instance"]))
    if p.state("login") == NOT_CHECKED:
        out.append(LOGIN_NOT_CHECKED_LINE)
    if p.state("dns") == REFUSED:
        out.append(DNS_REFUSED_LINE % (r.values["dnsSecret"], r.values["domain"]))
    elif p.state("dns") == NOT_CHECKED:
        out.append(DNS_KEY_NOT_CHECKED_LINE if r.key_not_checked else DNS_NOT_CHECKED_LINE)
    elif p.state("dns") == NOT_PREPARED and SECRET_API in (r.services_missing or ()):
        out.append(DNS_API_LINE)
    return out


def last_line(p):
    """`nothing to do`, how many items need changes, or what blocks."""
    if p.failure is not None:
        how = "; ".join(x.get("how", "") for x in p.failure.pending if isinstance(x, dict))
        return BLOCKED_LINE % (p.failure.item, how or as_how(p.failure.sentence))
    acting = [x for x in p.items if x[2] != NONE]
    if not acting:
        return NOTHING_TO_DO
    dns = p.action("dns")
    attention = p.reads.attention
    if attention:
        # A copies bucket or a database administrator that needs attention is never made
        # or changed: it is not counted, and its own lines (the skill's) say what is not
        # as this tooling makes.
        acting = [x for x in acting if x[0] not in attention]
        if not acting:
            return only_attention(attention)
    if p.reads.key_not_checked:
        # A stored key that could not be checked is nothing platform-apply can make: it
        # is not counted, and its own line says to run the plan again later.
        acting = [x for x in acting if x[0] != "dns"]
        dns = None
        if not acting:
            return only_attention(attention) if attention else ONLY_KEY_NOT_CHECKED
    n = len(acting)
    made = [x for x in acting if x[0] not in ("login", "dns")]
    login = any(x[0] == "login" for x in acting)
    parts = []
    if made:
        parts.append(CREATES_THEM if len(made) > 1 else CREATES_IT)
    if login and dns == PREPARE:
        parts.append(PREPARES_LOGIN_AND_DNS)
    elif login:
        parts.append(PREPARES_LOGIN)
    elif dns == PREPARE:
        parts.append(PREPARES_DNS)
    if dns == FIX_BY_HAND:
        parts.append(SHOWS_DNS)
    what = parts[0] if len(parts) == 1 else "%s and %s" % (", ".join(parts[:-1]), parts[-1])
    return NEEDS_CHANGES % (n, "" if n == 1 else "s", "s" if n == 1 else "", what)


def table_lines(p):
    """The table (item, state, action), or nothing when no item was checked."""
    if not p.items:
        return []
    return common.render_table(["Item", "State", "Action"], [list(x) for x in p.items])


def answer_lines(p):
    if not p.items:
        return [p.failure.sentence] if p.failure is not None else [NOTHING_TO_DO]
    lines = table_lines(p)
    under = lines_under(p)
    if under:
        lines += [""] + under
    lines += ["", last_line(p)]
    return lines


def run(args, ctx):
    p = plan(args, ctx)
    return ctx.result(p.status, p.outputs, resources=p.resources, pending=p.pending,
                      cost=dict(COST), lines=answer_lines(p))
