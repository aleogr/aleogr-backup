"""Shared module of the aleogr plugin commands.

One copy of this file lives in every plugin, under `scripts/`, and the copies are
byte-identical (a unit test fails when they differ): an installed plugin reaches only
its own files. Change one copy, then copy it over the six others.

It holds what every command needs and nothing of a skill's own rules:

- the command line (`<command> [--read-only] [--json] <skill> [key=value ...]`,
  `<command> --has <skill> [mode]`, `<command> --suite`) and the dispatch to
  `scripts/skills/<module>.py`;
- `key=value` arguments;
- a runner that shows a provider command on stderr, then runs it, and returns its exit
  code, stdout and stderr; a READ-ONLY runner that refuses, before running it, any
  provider command that is not on the allowlist of reads (`READS` below); and a WRITING
  runner, given to a skill only in `mode=apply` without `--read-only`, that refuses any
  command that is not on its skill's allowlist of writes (`WRITE_SHAPES` below);
- the reads that only one plugin's command may run (`PLUGIN_READS`), the three guarded
  reads of the db plugin's command (`GUARDED_READS`: the two SQL reads of the Data API,
  whose answer only `sql_answer` reads, and the list of the administrator's keys), the
  five SQL writes, each for its one skill (`GUARDED_WRITES`, whose answer only
  `sql_done` reads), the read whose
  output is kept hidden and never as text (ctx.read_secret, for the key of the DNS
  provider), and the one standard input a command may be given, which the runner builds
  itself from that hidden key (`bearer=`: one line, the header that carries the key);
- the files of the current folder a skill writes (`FILE_WRITES`) or removes
  (`FILE_REMOVES`), the copies it keeps of them and puts back, and the waits of a run,
  within one budget;
- the clock of a run: waits end at seven minutes (WAIT_CLOCK_LIMIT), every provider
  command is bounded by the run's deadline (RUN_DEADLINE, a TimeLimit when it is
  reached), an orchestrator begins no step after four minutes (STEP_LIMIT), except the
  first step of a command after its plan (ctx.step_allowed), and an aborted run still
  ends with a `failed` result (aborted_result);
- `call_plugin`, which runs another plugin's command with `--json` and passes it this
  run's deadline (ALEOGR_RUN_ENDS), once that command said it is of the same suite
  (`--suite`: the digest of this file, suite_digest), and `check_suites`, by which an
  orchestrator asks every command it can call before its first read;
- a run in more than one command, for the skills that declare CONTINUES: the status
  `continue`, its `next:` line, and the private file carried from one command to the
  next (ctx.carried, ctx.may_continue, ctx.continue_run);
- the answer: lines, a table, and the fenced `aleogr-result` block.

Python 3.9 or later, standard library only.
"""

import atexit
import errno
import importlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True

# ---------------------------------------------------------------------------
# Exit codes and errors

EXIT_OK = 0  # a result was produced, whatever its status (failed included)
EXIT_USAGE = 2  # bad usage: unknown option, malformed argument, unknown skill
EXIT_NOT_CONVERTED = 64  # the skill, or this mode of it, is not converted
EXIT_SOFTWARE = 70  # a bug of the command: a refused read or write (after its `failed`
#                     result), an unexpected exception
EXIT_INTERRUPTED = 130  # the owner interrupted the command (Ctrl-C), as a shell reports it

PROVIDER_TOOLS = ("gcloud", "gh", "git", "go", "curl")


class UsageError(Exception):
    """Bad usage of a command (exit 2)."""


class ReadRefused(Exception):
    """A command that is not a read was given to the read-only runner.

    It is raised before anything runs. It is a bug of the skill's code, never a state
    of the provider: the dispatcher prints one line on stderr (without the command's
    values), prints the fixed `failed` result of a refusal (refused_result) and exits 70.
    """

    def __init__(self, argv, reason):
        # Only the command as its `+ ` line would show it: never the arguments
        # themselves, which may hold a Hidden value.
        self.shown = argv if isinstance(argv, str) else show_command(argv)
        self.reason = reason
        super().__init__("refused, not a read: %s (%s)" % (self.shown, reason))


class TimeLimit(Exception):
    """The run's deadline (RUN_DEADLINE) was reached while a provider command was still
    running: the command was killed, and may still take effect (a create that the
    provider had accepted goes on without it).

    `shown` is the command as its `+ ` line showed it (a Hidden value as `<value>`). The
    dispatcher prints the fixed `failed` result of an aborted run (aborted_result) and
    exits 70."""

    def __init__(self, argv):
        self.shown = argv if isinstance(argv, str) else show_command(argv)
        super().__init__("the run's time limit was reached while running: %s" % self.shown)


class WriteRefused(Exception):
    """A write the writing runner (or the file helpers) refused: a command that is not
    on the skill's allowlist of writes, a file the skill may not write, or any write
    outside `mode=apply` or under `--read-only`.

    It is raised before anything runs or is shown. Like ReadRefused it is a bug of the
    skill's code: the dispatcher prints one line on stderr (without the command's
    values), prints the fixed `failed` result of a refusal (refused_result) and exits 70.
    """

    def __init__(self, what, reason):
        self.what = what
        self.reason = reason
        super().__init__("refused, not an allowed write: %s (%s)" % (what, reason))


# ---------------------------------------------------------------------------
# Arguments

_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_SKILL = re.compile(r"^[a-z][a-z0-9_-]*$")


def parse_args(tokens, repeated=None):
    """Parse `key=value` tokens into a dict (insertion order kept).

    The value is everything after the first `=`, and may be empty or hold more `=`
    (`variables=A=1,B=2`). A token without `=`, or a key that is not letters and digits
    starting with a letter, is a UsageError. A key given twice is a UsageError too,
    unless `repeated` is a list: the key is then added to it (once), and its first value
    is kept. The dispatcher passes one, and answers a repeated key with a `failed`
    result (REPEATED_SENTENCE) without running the skill.
    """
    args = {}
    for token in tokens:
        key, sep, value = token.partition("=")
        if not sep:
            raise UsageError("argument is not key=value: %s" % token)
        if not _KEY.match(key):
            raise UsageError("bad argument name: %s" % key)
        if key in args:
            if repeated is None:
                raise UsageError("argument given twice: %s" % key)
            if key not in repeated:
                repeated.append(key)
            continue
        args[key] = value
    return args


def format_args(args):
    """The inverse of parse_args: a dict (or list of pairs) as `key=value` tokens."""
    items = args.items() if isinstance(args, dict) else args
    return ["%s=%s" % (k, "" if v is None else v) for k, v in items]


class Invocation(object):
    """A parsed command line."""

    def __init__(self, skill, args, json_mode=False, has=False, mode=None, read_only=False,
                 repeated=(), suite=False):
        self.suite = suite
        self.skill = skill
        self.args = args
        self.json = json_mode
        self.has = has
        self.mode = mode
        self.read_only = read_only
        self.repeated = list(repeated)  # keys given more than once, in order


def parse_command_line(argv):
    """Parse the arguments of `<command> ...` (without the command itself).

    `[--read-only] [--json] <skill> [key=value ...]` (the two options in either order,
    each at most once), `--has <skill> [mode]` or `--suite` alone. Raises UsageError. A
    key=value argument given twice is not a UsageError: it is listed in `repeated`.
    """
    argv = list(argv)
    if not argv:
        raise UsageError("no skill given")
    if argv[0] == "--suite":
        if len(argv) != 1:
            raise UsageError("usage: --suite")
        return Invocation(None, {}, suite=True)
    if argv[0] == "--has":
        if len(argv) not in (2, 3):
            raise UsageError("usage: --has <skill> [mode]")
        skill = argv[1]
        if not _SKILL.match(skill):
            raise UsageError("bad skill name: %s" % skill)
        return Invocation(skill, {}, has=True, mode=argv[2] if len(argv) == 3 else None)
    json_mode = False
    read_only = False
    while argv and argv[0] in ("--json", "--read-only"):
        if argv[0] == "--json":
            if json_mode:
                raise UsageError("--json given twice")
            json_mode = True
        else:
            if read_only:
                raise UsageError("--read-only given twice")
            read_only = True
        argv = argv[1:]
    if not argv:
        raise UsageError("no skill given")
    skill = argv[0]
    if skill.startswith("-"):
        raise UsageError("unknown option: %s" % skill)
    if not _SKILL.match(skill):
        raise UsageError("bad skill name: %s" % skill)
    repeated = []
    args = parse_args(argv[1:], repeated)
    return Invocation(skill, args, json_mode=json_mode, read_only=read_only,
                      repeated=repeated)


def module_name(skill):
    """The module of a skill: its name with `-` written `_`."""
    return skill.replace("-", "_")


# ---------------------------------------------------------------------------
# Reads: the allowlist
#
# A provider command is a read when it matches one shape below; anything else is
# refused by the read-only runner before it runs. To accept a new read, add its shape
# here (and a case to .claude-plugin/tests/unit), in every copy of this file.
#
# A shape is a tuple of the leading words of the command after the tool (after the
# tool's leading global options for git and go), optionally followed by a guard: a
# function of the remaining arguments that returns None when they keep the call a read,
# or a reason why not.

_GH_API_VALUE_FLAGS = {
    "-X", "--method", "-H", "--header", "-f", "--raw-field", "-F", "--field",
    "--input", "-q", "--jq", "-t", "--template", "--hostname", "--cache", "-p",
    "--preview",
}
_GH_API_BODY_FLAGS = ("-f", "--raw-field", "-F", "--field", "--input")


def _gh_api(rest):
    """`gh api <endpoint>`: a read without a method or with GET, and with a body
    (`-f`, `-F`, `--field`, `--raw-field`, `--input`) only under an explicit GET.
    `graphql` is refused (it can hold a mutation)."""
    method = None
    body = False
    endpoint = None
    i = 0
    while i < len(rest):
        a = rest[i]
        flag, value = a, None
        if a.startswith("--") and "=" in a:
            flag, value = a.split("=", 1)
        elif a.startswith("-X") and len(a) > 2:
            flag, value = "-X", a[2:]
        elif len(a) > 2 and a[:2] in ("-f", "-F", "-H", "-q", "-t", "-p") and not a.startswith("--"):
            flag, value = a[:2], a[2:]
        if flag in _GH_API_VALUE_FLAGS:
            if value is None:
                i += 1
                value = rest[i] if i < len(rest) else ""
            if flag in ("-X", "--method"):
                method = value.upper()
            if flag in _GH_API_BODY_FLAGS:
                body = True
        elif a.startswith("--") or a == "-i":
            pass  # a boolean flag: --paginate, --slurp, -i, --silent, --verbose
        elif a.startswith("-"):
            # Short flags written together (-iXPOST, -if a=b) can hide a method or a body.
            return "short flags written together"
        elif endpoint is None:
            endpoint = a
        i += 1
    if endpoint is None:
        return "no endpoint"
    if endpoint == "graphql":
        return "graphql can write"
    if method is not None and method != "GET":
        return "method %s" % method
    if body and method != "GET":
        return "a body without an explicit GET is a POST"
    return None


def _no_arguments(rest):
    """Accepts the command only with nothing after it (`gh auth status -t` prints the token,
    also when `-t` is written together with another short flag)."""
    return "arguments are not accepted here" if rest else None


def _no_flags(*refused):
    def guard(rest):
        for a in rest:
            for r in refused:
                if a == r or a.startswith(r + "="):
                    return "flag %s" % r
        return None
    return guard


def _git_config(rest):
    """`git config` reads only with --get, --get-all, --get-regexp, --get-urlmatch,
    --list or -l, or as `git config get|list` (Git 2.46), and no writing action."""
    writes = ("--add", "--unset", "--unset-all", "--replace-all", "--rename-section",
              "--remove-section", "--edit", "-e")
    for a in rest:
        if a in writes:
            return "git config %s" % a
    if rest and rest[0] in ("get", "list"):
        return None
    if any(a in ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l")
           for a in rest):
        return None
    return "git config without --get or --list"


def _git_branch(rest):
    allowed = {"--show-current", "--list", "-l", "-a", "--all", "-r", "--remotes", "-v",
               "-vv", "--no-color"}
    for a in rest:
        if a not in allowed and not a.startswith("--format="):
            return "git branch %s" % a
    return None


def _git_remote(rest):
    if not rest or rest == ["-v"] or rest == ["--verbose"]:
        return None
    if rest[0] == "get-url":
        return None
    return "git remote %s" % rest[0]


def _go_env(rest):
    for a in rest:
        if a in ("-w", "-u"):
            return "go env %s" % a
    return None


def _sleep(rest):
    if len(rest) == 1 and re.match(r"^[0-9]+$", rest[0]):
        return None
    return "sleep takes one number of seconds"


def _only(*allowed):
    """Accepts the command only when what follows it is exactly `allowed`
    (`gcloud config get-value account`, and no other property)."""
    def guard(rest):
        return None if list(rest) == list(allowed) else "only %s here" % " ".join(allowed)
    return guard


_GIT_NO_OUTPUT = _no_flags("--output", "--ext-diff")


def _secret_read(*tail):
    """The guard of a read of a secret's container (never of its value): after the
    command's words, exactly the secret's name, `--project=<id>` and the words of
    `tail`, in that order and nothing else. So no other filter, format, limit, version
    or location can be asked of `gcloud secrets ...` through the table of reads."""
    def guard(rest):
        shape = (_T(_SECRET_NAME, "<secret>"), PROJECT_FLAG) + tail
        return _match_shape(shape, list(rest), {})
    return guard


def _exactly(items):
    """The guard of a read that is one exact command: after the command's words, the
    words and patterns that `items()` gives, in that order and nothing else (a function,
    so that it may name what is defined further down)."""
    def guard(rest):
        return _match_shape(tuple(items()), list(rest), {})
    return guard


# READS is for every plugin's command. A read that only one plugin's command may run is
# in PLUGIN_READS (below, after the matchers of the write shapes, which it uses):
# read_refusal looks at READS, then at the shapes of the running command only. Before
# both, and before what no skill may ever run, it looks at GUARDED_READS (below, beside
# PLUGIN_READS) for the running command.
READS = {
    "gcloud": [
        ("--version",),
        ("auth", "list"),
        ("organizations", "list"),
        ("resource-manager", "folders", "list"),
        ("resource-manager", "folders", "describe"),
        ("projects", "list"),
        ("projects", "describe"),
        ("projects", "get-iam-policy"),
        ("billing", "projects", "describe"),
        ("services", "list"),
        ("iap", "settings", "get"),
        ("iap", "web", "get-iam-policy"),
        ("iam", "service-accounts", "describe"),
        ("iam", "service-accounts", "list"),
        ("iam", "service-accounts", "get-iam-policy"),
        ("iam", "workload-identity-pools", "describe"),
        ("iam", "workload-identity-pools", "list"),
        ("iam", "workload-identity-pools", "providers", "describe"),
        ("iam", "workload-identity-pools", "providers", "list"),
        ("run", "services", "describe"),
        ("run", "services", "list"),
        ("run", "services", "get-iam-policy"),
        ("artifacts", "repositories", "describe"),
        ("artifacts", "repositories", "list"),
        ("artifacts", "repositories", "get-iam-policy"),
        ("sql", "instances", "describe"),
        ("sql", "instances", "list"),
        ("sql", "operations", "list"),
        ("sql", "operations", "describe"),
        ("sql", "backups", "list"),
        ("sql", "databases", "list"),
        ("sql", "databases", "describe"),
        ("sql", "users", "list"),
        ("billing", "budgets", "list"),
        ("billing", "budgets", "describe"),
        # Added for part 2b (the skills that write to Google Cloud read these too).
        ("billing", "accounts", "list"),
        ("config", "get-value", _only("account")),
        ("organizations", "get-iam-policy"),
        ("iam", "roles", "describe"),
        ("scheduler", "jobs", "describe"),
        # The secret's container (gcp_secret-describe, gcp_secret-setup): whether it
        # exists, and whether it has an enabled version. Each is one exact command
        # (_secret_read); `secrets versions access` is never looked for here.
        ("secrets", "describe", _secret_read("--format=json")),
        ("secrets", "versions", "list",
         _secret_read("--filter=state:ENABLED", "--limit=1", "--format=json")),
        # The domain mappings of Cloud Run (gcp_address-describe, gcp_address-setup): a
        # beta command, each read one exact command.
        ("beta", "run", "domain-mappings", "describe",
         _exactly(lambda: (DOMAIN_FLAG, REGION_FLAG, PROJECT_FLAG, "--format=json"))),
        ("beta", "run", "domain-mappings", "list",
         _exactly(lambda: (REGION_FLAG, PROJECT_FLAG, "--format=json"))),
        # Stage 6.1c-1: the packages of a project's repository (its components' images),
        # and the copies bucket of the shared project, its policy and one copy in it;
        # each read one exact command.
        ("artifacts", "packages", "list",
         _exactly(lambda: (_F("--repository", _PROJECT_NAME, "project"),
                           _F("--location", _REGION, "region"), PROJECT_FLAG,
                           "--format=json"))),
        ("storage", "buckets", "describe",
         _exactly(lambda: (COPIES_BUCKET_ARG, "--format=json"))),
        ("storage", "buckets", "get-iam-policy",
         _exactly(lambda: (COPIES_BUCKET_ARG, "--format=json"))),
        ("storage", "objects", "describe",
         _exactly(lambda: (COPY_OBJECT_ARG, "--format=json"))),
        # The buckets of one project (the shared one): the copies bucket is that
        # project's only when it is among them (gcp-cloud-sql_copies-setup).
        ("storage", "buckets", "list", _exactly(lambda: (PROJECT_FLAG, "--format=json"))),
    ],
    "gh": [
        ("--version",),
        ("auth", "status", _no_arguments),
        ("api", _gh_api),
        ("repo", "view"),
        ("pr", "list"),
        ("pr", "view"),
        ("pr", "checks"),
        ("secret", "list"),
        ("variable", "list"),
        ("variable", "get"),
    ],
    "git": [
        ("--version",),
        ("version",),
        ("status",),
        ("rev-parse",),
        ("rev-list",),
        ("ls-files",),
        ("diff", _GIT_NO_OUTPUT),
        ("log", _GIT_NO_OUTPUT),
        ("show", _GIT_NO_OUTPUT),
        ("merge-base",),
        ("cat-file",),
        ("branch", _git_branch),
        ("remote", _git_remote),
        ("config", _git_config),
    ],
    "go": [
        ("version",),
        ("env", _go_env),
    ],
    # The fake wait of the tests and the real one: it reads and changes nothing.
    "sleep": [
        (_sleep,),
    ],
}


def _tool_name(argv0):
    name = os.path.basename(argv0)
    if name.endswith(".cmd") or name.endswith(".exe"):
        name = name[:-4]
    return name


def _strip_global(tool, args):
    """Remove the leading global options that the allowlist accepts: `-C <dir>` and
    `--no-pager` for git, `-C <dir>` for go. Returns (rest, reason or None)."""
    args = list(args)
    if tool == "git":
        while args and args[0].startswith("-") and args[0] not in ("--version",):
            if args[0] == "-C" and len(args) > 1:
                args = args[2:]
            elif args[0] == "--no-pager":
                args = args[1:]
            else:
                # -c can set core.pager, core.fsmonitor ... and run a program.
                return args, "git global option %s" % args[0]
    if tool == "go":
        if len(args) > 1 and args[0] == "-C":
            args = args[2:]
    return args, None


def _secret_access(argv):
    """True when `argv` (plain) is a gcloud command that prints the value of a secret:
    `secrets` and `access` both among its words that are not flags (`secrets versions
    access`, with or without `beta` or `alpha` before it, wherever its flags and their
    values are written). Every such word is looked at, however many come first: a
    flag's value written as a word of its own is a word like any other, so a command
    with both words is taken as that read even when one of them is such a value."""
    if not argv or _tool_name(argv[0]) != "gcloud":
        return False
    words = [a for a in argv[1:] if not a.startswith("-")]
    return "secrets" in words and "access" in words


def read_refusal(argv, plugin=None):
    """None when `argv` is a read by the allowlist, otherwise the reason it is not.

    `plugin` is the name of the running command (ctx.plugin): READS is looked at first,
    then the shapes of PLUGIN_READS of that command only. With no `plugin`, or in any
    other command, a read of PLUGIN_READS is refused as an unknown command is. A gcloud
    command that prints a secret's value is never looked for in READS, whatever READS
    holds.

    Before anything else, the shapes of GUARDED_READS of that command are looked at:
    a command that is one of them, whole, is a read, though it holds what
    _gcloud_refused refuses everywhere else (`execute-sql`, an impersonation, the keys
    of an account). With no `plugin`, in any other command, and in any other shape, it
    is refused below as it always was.

    This says only whether the command is a read of that command's allowlists. Whether
    it may run as it is called (a `curl` only with the key on its standard input, a
    secret's value only with its output hidden) is read_use_refusal's, which every
    runner asks."""
    if not argv:
        return "empty command"
    tool = _tool_name(argv[0])
    for shape in ((GUARDED_READS.get(plugin) or {}).get(tool) or ()) if plugin else ():
        if _match_shape(shape, list(argv[1:]), {}) is None:
            return None
    shapes = READS.get(tool)
    own = (PLUGIN_READS.get(plugin) or {}).get(tool) if plugin else None
    if shapes is None and not own:
        return "%s is not a provider command" % tool
    if _secret_access(argv):
        shapes = None
    if tool == "gcloud":
        # What no skill may ever run is not a read either (`auth print-access-token`,
        # `config set`, `--impersonate-service-account` on a describe, ...).
        why = _gcloud_refused(argv[1:])
        if why:
            return why
    args, reason = _strip_global(tool, argv[1:])
    if reason:
        return reason
    for shape in shapes or ():
        words = [w for w in shape if isinstance(w, str)]
        guards = [g for g in shape if callable(g)]
        if list(args[:len(words)]) != words:
            continue
        rest = list(args[len(words):])
        why = None
        for g in guards:
            why = g(rest)
            if why:
                break
        if why is None:
            return None
        return why
    for shape in own or ():
        if _match_shape(shape, list(argv[1:]), {}) is None:
            return None
    return "not on the allowlist of reads"


def is_read(argv, plugin=None):
    return read_refusal(argv, plugin) is None


# ---------------------------------------------------------------------------
# Writes: the allowlist
#
# A skill writes only in `mode=apply`, only through the writing runner, and only the
# command shapes listed for that skill in WRITE_SHAPES. Each shape was taken from the
# skill's SKILL.md, made as narrow as the skill allows: the words and flags in the order
# the skill writes them, and a pattern for each value. A skill with no entry may write
# nothing. Before any shape is looked at, ALWAYS_REFUSED (below) refuses what no skill
# may ever run, whatever a shape says.
#
# A shape is a tuple of the whole command after the tool (git's `-c` options
# included). Each item is a literal word, a `_T` (a pattern one argument must match in
# full), or, last, a function `guard(rest, env) -> None | reason` that takes every
# remaining argument. `env` holds `root`, the plugin's folder (for a file of the
# plugin that a command reads, such as a ruleset).


class _T(object):
    """One argument matching the regular expression `pattern` in full."""

    def __init__(self, pattern, name):
        self.re = re.compile(pattern, re.S)
        self.name = name

    def match(self, arg, env):
        return self.re.fullmatch(arg) is not None


class _PluginFile(object):
    """One argument that is exactly `<prefix><plugin root>/<folder>/<one of names>`, the
    folder `files` unless `folder` says another (the lifecycle rule of the copies is
    `scripts/copies-lifecycle.json`): the path alone (`--input <file>`), or after a flag
    written with it (`prefix` `--message-body-from-file=`). Real paths are compared."""

    def __init__(self, *names, **kw):
        self.names = names
        self.prefix = kw.get("prefix", "")
        self.folder = kw.get("folder", "files")
        self.name = self.prefix + "a file of the plugin: " + ", ".join(names)

    def match(self, arg, env):
        root = (env or {}).get("root")
        if not root or not arg.startswith(self.prefix):
            return False
        path = arg[len(self.prefix):]
        return any(os.path.realpath(path)
                   == os.path.realpath(os.path.join(root, self.folder, n))
                   for n in self.names)


# The private folder write_temp_file makes for a process (tempfile.mkdtemp's name: the
# prefix, then letters, digits and `_`; never the `-` of `aleogr-backup-`).
PRIVATE_TEMP_PREFIX = "aleogr-"
_PRIVATE_TEMP_RE = re.compile(re.escape(PRIVATE_TEMP_PREFIX) + r"[A-Za-z0-9_]{1,64}")


class _TempFile(object):
    """One argument that is exactly `<prefix><system temporary folder>/aleogr-<x>/<name>`,
    where `aleogr-<x>` is a private folder of write_temp_file (private_temp_dir) and
    `<name>` matches `pattern` in full: a file the skill wrote for this run with
    write_temp_file (TEMP_FILE_WRITES). Real paths of the temporary folder are
    compared; `env["temp"]` stands for it in the unit tests."""

    def __init__(self, pattern, prefix=""):
        self.re = re.compile(pattern)
        self.prefix = prefix
        self.name = "%s<temporary folder>/aleogr-<x>/%s" % (prefix, pattern)

    def match(self, arg, env):
        if not arg.startswith(self.prefix):
            return False
        path = arg[len(self.prefix):]
        folder = (env or {}).get("temp") or system_temp_dir()
        head, base = os.path.split(path)
        top, private = os.path.split(head)
        return (bool(top) and self.re.fullmatch(base) is not None
                and _PRIVATE_TEMP_RE.fullmatch(private) is not None
                and os.path.realpath(top) == os.path.realpath(folder))


class _AnyOf(object):
    """One argument that matches one of `items` (each a `_T`, `_PluginFile`, ...)."""

    def __init__(self, *items):
        self.items = items
        self.name = " or ".join(i.name for i in items)

    def match(self, arg, env):
        return any(i.match(arg, env) for i in self.items)


class _Opt(object):
    """In a shape: these items, in this order, all of them or none."""

    def __init__(self, *items):
        self.items = items


class _Rep(object):
    """In a shape: one item, `minimum` times or more, one after another."""

    def __init__(self, item, minimum=1):
        self.item = item
        self.minimum = minimum


class _Shape(object):
    """A shape whose arguments must also agree with each other: `check(args)` (args:
    the whole command after the tool) returns None, or the reason they do not (the
    account's project is not `--project`, a label names another component, ...)."""

    def __init__(self, *items, **kw):
        self.items = items
        self.check = kw.get("check")

    def __getitem__(self, i):
        return self.items[i]


def _F(flag, pattern, name=None):
    """One argument `<flag>=<value>`, the value matching `pattern` in full (gcloud's
    flags are written with their value in one argument)."""
    return _T(re.escape(flag) + "=(?:" + pattern + ")", "%s=<%s>" % (flag, name or "value"))


_OWNER_RE = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
_NAME_RE = r"(?!\.\.?(?:/|$))[A-Za-z0-9._-]{1,100}"
REPO_ARG = _T(_OWNER_RE + "/" + _NAME_RE, "<owner>/<name>")
ORIGIN_URL = _T(r"https://github\.com/" + _OWNER_RE + "/" + _NAME_RE + r"\.git",
                "https://github.com/<owner>/<name>.git")
# A branch read from GitHub (the default branch): no leading `-`, no `..`, none of the
# characters of a refspec (`+`, `:`, `^`, `~`, `*`, a space).
BRANCH_ARG = _T(r"(?!-)(?!HEAD$)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,255}(?<![/.])", "<branch>")
CHANGE_BRANCH_ARG = _T(r"aleogr/change-[a-z0-9]{6}", "aleogr/change-<random>")
# The default branch as github_checkout-setup pushes it: never a branch of a proposal.
DEFAULT_BRANCH_ARG = _T(r"(?!aleogr/change-)" + BRANCH_ARG.re.pattern, "<default branch>")
VARIABLE_ARG = _T(r"[A-Z][A-Z0-9_]{0,63}", "<NAME>")
VALUE_ARG = _T(r".+", "<value>")
TEXT_ARG = _T(r"[^\r\n]+", "<text>")
TOPIC_ARG = _T(r"[a-z0-9][a-z0-9-]{0,49}", "<topic>")
LOGIN_ARG = _T(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", "<login>")
NOREPLY_ARG = _T(r"[0-9]{1,20}\+[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})@users\.noreply\.github\.com",
                 "<id>+<login>@users.noreply.github.com")
RULESET_ID_ARG = _T(r"[0-9]{1,19}", "<id>")
RULESET_FILE_ARG = _PluginFile("ruleset-main.json", "ruleset-main-ci.json")
# A component's folder, as go_setup's rule of `path` gives it.
GO_PATH_RE = r"[a-z0-9_](?:[a-z0-9._-]*[a-z0-9_-])?(?:/[a-z0-9_](?:[a-z0-9._-]*[a-z0-9_-])?)*"
GO_PATH_ARG = _T(GO_PATH_RE, "<path>")
GO_DATABASE_MODULES = ("cloud.google.com/go/cloudsqlconn", "github.com/jackc/pgx/v5")

# git's credential through gh, for one command, as the skills write it.
GIT_CREDENTIAL = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")

_FILE_PATH_RE = re.compile(r"(?!/)(?!-)[A-Za-z0-9._/-]{1,4096}")


def _file_paths(rest, env):
    """One or more relative file paths (after `--`): no leading `/` or `-`, no `..`
    part, no empty part, only A-Z, a-z, 0-9, `.`, `_`, `-` and `/`."""
    if not rest:
        return "no path"
    for a in rest:
        if not _FILE_PATH_RE.fullmatch(a):
            return "path %s" % a
        parts = a.split("/")
        if any(p in ("", ".", "..") for p in parts):
            return "path %s" % a
    return None


def _one_file_path(rest, env):
    """Exactly one relative file path (after `--`), by the rule of _file_paths."""
    if len(rest) != 1:
        return "exactly one path"
    return _file_paths(rest, env)


# The settings of Claude Code that a project's repository carries (stage 6.1a).
CLAUDE_SETTINGS_PATH = ".claude/settings.json"


def _birth_paths(rest, env):
    """The paths of the birth's commit (after `--`): one relative file path, by the rule
    of _file_paths, alone or followed by the settings file of Claude Code, and nothing
    else."""
    if len(rest) == 2 and rest[1] == CLAUDE_SETTINGS_PATH and rest[0] != rest[1]:
        return _file_paths(rest[:1], env)
    return _one_file_path(rest, env)


def _flag_sequence(single, repeated):
    """A guard for `gh repo edit <repo> <flags>`: `single` is the ordered list of
    (flag, value pattern or None for `--flag=<true|false>`) given at most once each, in
    that order; `repeated` the ordered list of (flag, value pattern) that may come any
    number of times, after them, each kind in its own run. At least one flag."""

    def guard(rest, env):
        if not rest:
            return "no flag"
        i = 0
        for flag, value in single:
            if i >= len(rest):
                break
            a = rest[i]
            if value is None:
                if a in (flag + "=true", flag + "=false"):
                    i += 1
            elif a == flag:
                if i + 1 >= len(rest) or not value.match(rest[i + 1], env):
                    return "flag %s needs %s" % (flag, value.name)
                i += 2
        for flag, value in repeated:
            while i < len(rest) and rest[i] == flag:
                if i + 1 >= len(rest) or not value.match(rest[i + 1], env):
                    return "flag %s needs %s" % (flag, value.name)
                i += 2
        if i != len(rest):
            return "flag %s is not allowed here, or not in this order" % rest[i]
        return None

    return guard


_CONFIGURE_FLAGS = [
    ("--description", TEXT_ARG),
    ("--enable-merge-commit", None),
    ("--enable-squash-merge", None),
    ("--enable-rebase-merge", None),
    ("--delete-branch-on-merge", None),
    ("--enable-issues", None),
    ("--enable-wiki", None),
    ("--enable-projects", None),
]
_TOPIC_FLAGS = [("--add-topic", TOPIC_ARG), ("--remove-topic", TOPIC_ARG)]


def _go_database_modules(rest, env):
    """`<module>@<version> <module>@<version>`: the two modules of the database check,
    each once, in either order, each at a version vX.Y.Z."""
    if len(rest) != 2:
        return "go get takes the two database modules"
    seen = []
    for a in rest:
        m = re.fullmatch(r"([A-Za-z0-9._~/-]+)@v[0-9]+\.[0-9]+\.[0-9]+", a)
        if not m or m.group(1) not in GO_DATABASE_MODULES or m.group(1) in seen:
            return "module %s" % a
        seen.append(m.group(1))
    return None


_GIT_IDENTITY = [
    ("config", "--local", "user.name", LOGIN_ARG),
    ("config", "--local", "user.email", NOREPLY_ARG),
]

WRITE_SHAPES = {
    "github_repo-create": [
        ("repo", "create", REPO_ARG, "--private", "--add-readme"),
        ("repo", "create", REPO_ARG, "--public", "--add-readme"),
        ("repo", "create", REPO_ARG, "--private", "--add-readme", "--description", TEXT_ARG),
        ("repo", "create", REPO_ARG, "--public", "--add-readme", "--description", TEXT_ARG),
        ("repo", "edit", REPO_ARG, _flag_sequence([], [("--add-topic", TOPIC_ARG)])),
    ],
    "github_repo-configure": [
        ("repo", "edit", REPO_ARG, _flag_sequence(_CONFIGURE_FLAGS, _TOPIC_FLAGS)),
        ("repo", "edit", REPO_ARG, "--visibility", _T("public|private", "<public|private>"),
         "--accept-visibility-change-consequences"),
    ],
    "github_branch-protect": [
        ("api", "--method", "POST", _T("repos/" + _OWNER_RE + "/" + _NAME_RE + "/rulesets",
                                       "repos/<owner>/<name>/rulesets"),
         "--input", RULESET_FILE_ARG),
        ("api", "--method", "PUT", _T("repos/" + _OWNER_RE + "/" + _NAME_RE
                                      + "/rulesets/[0-9]{1,19}",
                                      "repos/<owner>/<name>/rulesets/<id>"),
         "--input", RULESET_FILE_ARG),
    ],
    "github_checkout-setup": [
        ("init", "-b", BRANCH_ARG),
        ("remote", "add", "origin", ORIGIN_URL),
    ] + _GIT_IDENTITY + [
        GIT_CREDENTIAL + ("pull", "origin", BRANCH_ARG),
        ("add", "--", _one_file_path),
        ("commit", "-m", TEXT_ARG, "--", _birth_paths),
        # The birth: the only push to the default branch of any skill.
        GIT_CREDENTIAL + ("push", "-u", "origin", DEFAULT_BRANCH_ARG),
        GIT_CREDENTIAL + ("pull", "--ff-only", "origin", BRANCH_ARG),
    ],
    "github_pull-request-open": _GIT_IDENTITY + [
        GIT_CREDENTIAL + ("pull", "--ff-only", "origin", BRANCH_ARG),
        ("switch", "-c", CHANGE_BRANCH_ARG),
        ("add", "--", _file_paths),
        ("commit", "-m", TEXT_ARG, "--", _file_paths),
        # Never the default branch: only the branch this skill makes.
        GIT_CREDENTIAL + ("push", "-u", "origin", CHANGE_BRANCH_ARG),
        ("pr", "create", "--repo", REPO_ARG, "--base", BRANCH_ARG, "--head", CHANGE_BRANCH_ARG,
         "--title", TEXT_ARG, "--body", TEXT_ARG),
        ("switch", BRANCH_ARG),
    ],
    "github_variables-set": [
        ("variable", "set", VARIABLE_ARG, "--repo", REPO_ARG, "--body", VALUE_ARG),
        ("secret", "set", VARIABLE_ARG, "--repo", REPO_ARG, "--body", VALUE_ARG),
    ],
    "go_setup": [
        ("-C", GO_PATH_ARG, "get", _go_database_modules),
        ("-C", GO_PATH_ARG, "mod", "tidy"),
    ],
    # github_ci-setup and project-declare run no writing command: they write one file
    # each (FILE_WRITES).
}

# Which tool each skill's shapes are for: a shape names no tool itself.
WRITE_TOOLS = {
    "github_repo-create": "gh",
    "github_repo-configure": "gh",
    "github_branch-protect": "gh",
    "github_variables-set": "gh",
    "go_setup": "go",
}


# ---------------------------------------------------------------------------
# Writes to Google Cloud (part 2b): the gcloud shapes, one per command each SKILL.md
# prescribes, its flags in the SKILL.md's order (a value the SKILL.md double-quotes is
# one argument without its quotes). A role, a member's form, a condition flag and the
# resource are pinned as the skill writes them; a `_Shape`'s check makes the account,
# the project and the names of one command agree with each other.

_PID = r"[a-z][a-z0-9-]{4,28}[a-z0-9]"
_SECRET_NAME = r"[a-z][a-z0-9-]{0,62}"
_INSTANCE = r"[a-z][a-z0-9-]{0,59}"
_REGION = r"[a-z]+(?:-[a-z]+)+[0-9]+"
# The region of instance-create (no rule of its own) and of instance-switch-setup
# (lowercase letters, digits and -).
_LOCATION = r"[a-z0-9-]{1,63}"
_PROJECT_NAME = r"[a-z](?:[a-z0-9-]{0,12}[a-z0-9])?"
_COMPONENT = r"[a-z](?:[a-z0-9-]{0,18}[a-z0-9])?"
_SA_ID = r"[a-z][a-z0-9-]{4,28}[a-z0-9]"
_SERVICE = _SA_ID  # <project>-<component>: a service's name and its account's id
_SA = _SA_ID + "@" + _PID + r"\.iam\.gserviceaccount\.com"
_DOMAIN = r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{1,63}"
_EMAIL = r"[A-Za-z0-9._%+-]{1,64}@" + _DOMAIN
# An address of a project: one label under the owner's domain, `<label>.<domain>`, or a
# tenant's, one label before it (address_problem holds that, where the domain is known;
# this pattern holds the form of a name, of any depth). Every
# label in lower case (a-z, 0-9 and -, not starting or ending with -), the first one
# starting with a letter, the last one letters only; 253 characters at most. Nothing
# else: no upper case, no `_`, no `*`, no final dot, and none of `&`, `#`, `%`, `?`, `/`.
_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST_RE = (r"(?=[a-z0-9.-]{1,253}$)[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\." + _HOST_LABEL
           + r")+\.[a-z]{2,63}")
# A tenant's name: lower-case letters and digits, beginning with a letter, 30 characters
# at most, and never a `-`. A project's or a component's address always has a `-` in its
# first label (`<project>-<environment>`, `<project>-<component>-<environment>`) and a
# tenant's first label never has one: that is what lets a guard tell the two apart with
# no knowledge of the domain (host_names_project).
TENANT_RE = r"[a-z][a-z0-9]{0,29}"
MAX_TENANTS = 20  # in one environment, for now
ENVIRONMENTS = ("dev", "hom", "prd")


def own_addresses(project, environment=None):
    """The labels of a project's own address, `<project>-<environment>`: the only
    labels a tenant's name ever stands before. One per environment, or the one of
    `environment`."""
    return tuple("%s-%s" % (project, e) for e in ENVIRONMENTS
                 if environment is None or e == environment)


def host_names_project(host, project, environment=None):
    """Whether the labels of `host` say it is an address of `project`, as far as that
    can be told with no knowledge of the domain (the rule of the two writes' guards):
    - a first label with a `-` must begin with `<project>-`: a project's or a
      component's address;
    - a first label with no `-` must be a tenant's name (TENANT_RE), and the second
      label must then be exactly the project's own address, `<project>-<environment>`
      with the environment `dev`, `hom` or `prd` (the one of `environment`, when it is
      given): a tenant's address hangs under its project's own address and under
      nothing else, so never under a component's address (`<project>-api-dev`) nor
      under the address of a project whose name begins with `<project>-`.
    What it cannot know: where the domain begins, so the depth of the name."""
    labels = host.split(".")
    first = labels[0]
    if "-" in first:
        return first.startswith(project + "-")
    return (re.fullmatch(TENANT_RE, first) is not None and len(labels) > 1
            and labels[1] in own_addresses(project, environment))


def own_addresses_text(project, environment=None):
    """The labels of own_addresses in a sentence: `demo-dev, demo-hom or demo-prd`."""
    labels = own_addresses(project, environment)
    if len(labels) == 1:
        return labels[0]
    return "%s or %s" % (", ".join(labels[:-1]), labels[-1])


def environment_of(project_id, project):
    """The environment that the id of a GCP project names when it is the GCP project of
    an environment of `project` (`aleogr-<environment>-<project>-<random>`), else None."""
    m = re.fullmatch(_ENVIRONMENT_OF_PROJECT_ID, project_id or "")
    if m and re.fullmatch(_ENVIRONMENT_PROJECT_ID, project_id).group(1) == project:
        return m.group(1)
    return None


def address_problem(host, project, domain, environment=None):
    """The rule of names of the address and record skills, which know the domain: None
    when `host` (a name HOST_RE accepts) is an address of `project` under `domain`,
    otherwise which part is wrong (`environment`: the one environment a tenant's
    address may be of, when the skill knows it):
    - "domain": the host is not under the domain, or is neither one label under it nor
      a tenant's name and one label under it;
    - "project": one label under the domain that does not begin with `<project>-`;
    - "tenant": a tenant's name, then a label that is not the project's own address,
      `<project>-<environment>` with the environment `dev`, `hom` or `prd`.
    So an address is `<project>-...<domain>` or `<tenant>.<project>-<environment>.<domain>`,
    and nothing deeper."""
    if not host.endswith("." + domain):
        return "domain"
    labels = host[:-len(domain) - 1].split(".")
    if len(labels) == 1:
        return None if labels[0].startswith(project + "-") else "project"
    if len(labels) == 2 and re.fullmatch(TENANT_RE, labels[0]):
        return None if labels[1] in own_addresses(project, environment) else "tenant"
    return "domain"


# One person: never a service account (its domain in any case of letters).
_PERSON = r"(?!(?i:[^@]*@(?:.*\.)?gserviceaccount\.com$))[A-Za-z0-9._+-]{1,64}@" + _DOMAIN
_ANY_SA = r"[a-z0-9][a-z0-9._-]{0,99}@(?:[a-z0-9-]{1,63}\.)*gserviceaccount\.com"
# The active gcloud account as a member: `user:` for a person, `serviceAccount:` for an
# address that ends with .gserviceaccount.com.
_ACTIVE_MEMBER = "user:" + _PERSON + "|serviceAccount:" + _ANY_SA
_ROLE = (r"roles/[A-Za-z0-9_.]{1,128}|(?:projects/" + _PID
         + r"|organizations/[0-9]{1,25})/roles/[A-Za-z0-9_.]{1,64}")
_GH_REPO = _OWNER_RE + "/" + _NAME_RE
_SWITCH_REPO = r"[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}"
_ISSUER = "--issuer-uri=https://token.actions.githubusercontent.com"
_BILLING_ACCOUNT = r"[0-9A-Z]{6}-[0-9A-Z]{6}-[0-9A-Z]{6}"


def _principal_set(repo):
    return (r"principalSet://iam\.googleapis\.com/projects/[0-9]{1,20}/locations/global/"
            r"workloadIdentityPools/github/attribute\.repository/" + repo)


PROJECT_FLAG = _F("--project", _PID, "projectId")
REGION_FLAG = _F("--region", _REGION, "region")
INSTANCE_ARG = _T(_INSTANCE, "<instance>")
SERVICE_ARG = _T(_SERVICE, "<service>")
DOMAIN_FLAG = _F("--domain", HOST_RE, "host")
SA_ARG = _T(_SA, "<account>")
STOP_BODY_FILE_ARG = _PluginFile("stop-body.json", prefix="--message-body-from-file=")
CLEANUP_POLICY_FILE_ARG = _AnyOf(
    _PluginFile("cleanup-policy.json", prefix="--policy="),
    _TempFile(r"aleogr-cleanup-policy-keep-(?:[1-9]|[1-4][0-9]|50)\.json", prefix="--policy="))
PLACEHOLDER_IMAGE_RE = (r"us-docker\.pkg\.dev/cloudrun/container/hello"
                        r"(?::[A-Za-z0-9._-]{1,128}|@sha256:[0-9a-f]{64})?")


def _flag_value(args, flag):
    """The value of the first `<flag>=<value>` of args, or None."""
    for a in args:
        if a.startswith(flag + "="):
            return a[len(flag) + 1:]
    return None


def _account_project(email):
    """The project of a service account's address (`serviceAccount:` prefix allowed):
    `<id>@<project>.iam.gserviceaccount.com`, or None."""
    if email is None:
        return None
    if email.startswith("serviceAccount:"):
        email = email[len("serviceAccount:"):]
    m = re.fullmatch(r"[^@]+@([a-z0-9-]+)\.iam\.gserviceaccount\.com", email)
    return m.group(1) if m else None


def _agree(what, *getters):
    """A check: every getter gives the same value, and none gives None."""
    def check(args):
        values = [g(args) for g in getters]
        if None in values or len(set(values)) != 1:
            return "%s do not agree" % what
        return None
    return check


def _all(*checks):
    def check(args):
        for c in checks:
            why = c(args)
            if why:
                return why
        return None
    return check


def _arg(i):
    return lambda args: args[i] if i < len(args) else None


def _flag(name):
    return lambda args: _flag_value(args, name)


def _project_of(getter):
    return lambda args: _account_project(getter(args))


def _after(prefix_re, getter):
    """The first group of `prefix_re` matched in full on getter's value, or None."""
    def get(args):
        v = getter(args)
        m = re.fullmatch(prefix_re, v) if v is not None else None
        return m.group(1) if m else None
    return get


_SAME_PROJECT = "the account, the project and --project"
_LABELS3 = ("aleogr-project=(" + _PROJECT_NAME + "),aleogr-environment=(?:dev|hom|prd),"
            "aleogr-component=(" + _COMPONENT + ")")


def _labels_name(flag):
    """`<project>-<component>` from the three labels of gcp_deploy-setup."""
    def get(args):
        v = _flag_value(args, flag)
        m = re.fullmatch(_LABELS3, v) if v is not None else None
        return "%s-%s" % (m.group(1), m.group(2)) if m else None
    return get


def _service_name(args):
    """The service of `run deploy <service> ...` or `run services <verb> <service> ...`."""
    i = 2 if args[1:2] == ["deploy"] else 3
    return args[i] if len(args) > i else None


def _service_account_of_service(args):
    """`<service>@<projectId>.iam.gserviceaccount.com`, the service's own account."""
    p, s = _flag_value(args, "--project"), _service_name(args)
    return "%s@%s.iam.gserviceaccount.com" % (s, p) if p and s else None


def _deploy_update_check(args):
    """The repair of gcp_deploy-setup (6d1): at least one of its flags; --scaling=auto
    and --min-instances=default only with --min=0; the account is the service's own;
    the labels name this service."""
    flags = args[4:-3]  # after `run services update <service>`, before the three last
    if not flags:
        return "no flag to change"
    if ("--scaling=auto" in flags or "--min-instances=default" in flags) \
            and "--min=0" not in flags:
        return "--scaling=auto and --min-instances=default come with --min=0"
    account = _flag_value(flags, "--service-account")
    if account is not None and account != _service_account_of_service(args):
        return "the account is not the service's own"
    if _flag_value(flags, "--update-labels") is not None \
            and _labels_name("--update-labels")(flags) != _service_name(args):
        return "the labels name another service"
    return None


# The GCP project of a project's environment, as gcp_environment-create names it: the
# project's name is all that stands between the environment and the four last
# characters, so it is read from the id in one way only.
_ENVIRONMENT_PROJECT_ID = r"aleogr-(?:dev|hom|prd)-(" + _PROJECT_NAME + r")-[a-z0-9]{4}"
_ENVIRONMENT_OF_PROJECT_ID = r"aleogr-(dev|hom|prd)-" + _PROJECT_NAME + r"-[a-z0-9]{4}"


def _address_check(args):
    """The create of gcp_address-setup: `--project` is the GCP project of a project's
    environment (`aleogr-<environment>-<project>-<random>`), the service begins with
    `<project>-`, and the host is an address of that project by its labels
    (host_names_project): a first label with a `-` begins with `<project>-`, and a
    first label with none is a tenant's name whose second label is exactly
    `<project>-<environment>`; the project and the environment being the ones that id
    names. So a create in the GCP project of the project `a-b` never takes a name of
    the project `a` (`a-dev`, nor its tenant's `acme.a-dev`), a create in the GCP
    project of `a` never takes a tenant's address of `a-b` (`acme.a-b-dev`), of one of
    its own components (`acme.a-api-dev`) or of another of its environments
    (`acme.a-hom` in the project of dev), and a service is never reached under a name
    of a project that is not the one its GCP project names. What this cannot know: the
    domain (any name HOST_RE accepts passes, of any depth), and whether a name of one
    label such as `a-b-dev`, asked in the GCP project of `a`, is the one the project
    `a-b` would also derive: the skill's own validation holds the domain, and that
    collision is in the names."""
    project = _after(_ENVIRONMENT_PROJECT_ID, _flag("--project"))(args)
    environment = _after(_ENVIRONMENT_OF_PROJECT_ID, _flag("--project"))(args)
    if project is None or environment is None:
        return "--project is not the GCP project of a project's environment"
    service = _flag_value(args, "--service") or ""
    host = _flag_value(args, "--domain") or ""
    if not service.startswith(project + "-"):
        return "the service is not one of the project that --project names"
    if not host_names_project(host, project, environment):
        return "the host is not an address of the project that --project names"
    return None


_DEPLOY_SIZE = [_F("--cpu", "1|2", "cpu"), _F("--memory", "512Mi|1Gi|2Gi", "memory")]
_DEPLOY_ENV = r"[A-Z][A-Z0-9_]{0,63}=[a-zA-Z0-9._:@-]{1,200}"
_CI_PROJECT = r"[a-z][a-z0-9-]{1,12}[a-z0-9]"
_CI_BRANCH = r"(?!/)(?!.*\.\.)[A-Za-z0-9._/-]{1,255}(?<!/)"
_CI_CONDITION = (
    r"assertion\.repository=='" + _GH_REPO + r"' && assertion\.repository_id=='[1-9][0-9]{0,19}'"
    r" && assertion\.repository_owner_id=='[1-9][0-9]{0,19}' && assertion\.ref=='refs/heads/"
    + _CI_BRANCH + r"' && assertion\.job_workflow_ref\.startsWith\('" + _GH_REPO
    + r"/\.github/workflows/[a-z0-9_-]{1,60}\.yml@'\)")
_CI_MAPPING = ("--attribute-mapping=google.subject=assertion.sub,"
               "attribute.repository=assertion.repository,attribute.ref=assertion.ref,"
               "attribute.repository_id=assertion.repository_id,"
               "attribute.repository_owner_id=assertion.repository_owner_id,"
               "attribute.job_workflow_ref=assertion.job_workflow_ref")
_POOL_CREATE = ("iam", "workload-identity-pools", "create", "github", PROJECT_FLAG,
                "--location=global", "--display-name=GitHub", "--quiet")
_SWITCH_SA = r"aleogr-shared-sql-switch@" + _PID + r"\.iam\.gserviceaccount\.com"
_SWITCH_JOB = _T("aleogr-shared-stop-weeknight|aleogr-shared-stop-weekend", "<job>")
_SWITCH_HEADERS = "Content-Type=application/json,X-HTTP-Method-Override=PATCH"
_SWITCH_URI = r"https://sqladmin\.googleapis\.com/v1/projects/(" + _PID + ")/instances/" \
              + _INSTANCE
_SWITCH_JOB_CHECK = _agree("the job's instance, its account and --project",
                           _after(_SWITCH_URI, _flag("--uri")),
                           _project_of(_flag("--oauth-service-account-email")),
                           _flag("--project"))
_CRON = r"[0-9*,/-]{1,40}(?: [0-9*,/-]{1,40}){4}"
_STOP_PATCH = ("sql", "instances", "patch", INSTANCE_ARG, PROJECT_FLAG,
               "--activation-policy=NEVER", "--quiet")
_BUDGET_AMOUNT = r"(?=[0-9.]*[1-9])[0-9]{1,15}(?:\.[0-9]{1,9})?[A-Z]{3}"
_THRESHOLD = r"percent=(?:0\.[0-9]{0,8}[1-9][0-9]{0,8}|1(?:\.0{1,9})?)"
# Stage 6.1c-1. A project's database on the shared instance, `<project>_<environment>`
# (the project's `-` written `_`), as gcp-cloud-sql_database-create makes it.
_DATABASE = r"[a-z][a-z0-9_]{0,13}_(?:dev|hom|prd)"
# The copies bucket of the shared project, `gs://<shared project id>-aleogr-copies`, and
# one copy in it, `<database>/<UTC time as YYYYMMDDTHHMMSSZ>.sql.gz`.
COPIES_BUCKET_SUFFIX = "-aleogr-copies"
_COPIES_BUCKET = "gs://" + _PID + re.escape(COPIES_BUCKET_SUFFIX)
_COPY_TIME = r"[0-9]{8}T[0-9]{6}Z"
COPIES_BUCKET_ARG = _T(_COPIES_BUCKET, "gs://<shared project id>-aleogr-copies")
COPY_OBJECT_ARG = _T(_COPIES_BUCKET + "/" + _DATABASE + "/" + _COPY_TIME + r"\.sql\.gz",
                     "gs://<shared project id>-aleogr-copies/<database>/<time>.sql.gz")
# The lifecycle rule of the copies bucket ships with aleogr-db-gcp-cloud-sql.
COPIES_LIFECYCLE_FILE_ARG = _PluginFile("copies-lifecycle.json", prefix="--lifecycle-file=",
                                        folder="scripts")
# The instance's own service account, as Google names it.
_CLOUD_SQL_SA = r"p[0-9]{1,20}-[a-z0-9]{1,30}@gcp-sa-cloud-sql\.iam\.gserviceaccount\.com"

# Stage 6.2a. The platform's database administrator: a service account of the shared
# project, with no key, that the account running the tooling impersonates to run SQL
# inside the shared instance (the Data API: `gcloud sql instances execute-sql`). Its
# name is fixed here, as the switch's is (_SWITCH_SA), and read from no file: the
# allowlist lets `--impersonate-service-account` through for this one account only.
SQL_ADMIN_ID = "aleogr-shared-sql-admin"
_SQL_ADMIN_SA = re.escape(SQL_ADMIN_ID) + "@" + _PID + r"\.iam\.gserviceaccount\.com"
_SQL_ADMIN_USER = re.escape(SQL_ADMIN_ID) + "@(" + _PID + r")\.iam"


# The accounts of the platform itself in the shared project (the instance's switch, the
# database administrator): each is made and given its access by its own skill alone.
# gcp-cloud-sql_access-grant, which lets a component's account connect, is refused them
# (_not_platform_account): the administrator's user is never made without its database
# role, and neither account is ever given roles/cloudsql.client.
SQL_PLATFORM_IDS = ("aleogr-shared-sql-switch", SQL_ADMIN_ID)


def _not_platform_account(args):
    """The check of the two writes of gcp-cloud-sql_access-grant: the account (the
    user's name, or the binding's member) is not one of SQL_PLATFORM_IDS, whatever
    project its address names."""
    if args[:3] == ["sql", "users", "create"]:
        account = args[3] if len(args) > 3 else ""
    else:
        account = (_flag_value(args, "--member") or "").split(":", 1)[-1]
    if account.split("@", 1)[0] in SQL_PLATFORM_IDS:
        return "the account is the platform's own, not a component's"
    return None


def sql_admin_account(shared):
    """The administrator's account in the shared project `shared`."""
    return "%s@%s.iam.gserviceaccount.com" % (SQL_ADMIN_ID, shared)


def sql_admin_user(shared):
    """The administrator's database user in the shared instance: its account's address
    without `.gserviceaccount.com`, as Cloud SQL names an IAM service-account user."""
    return "%s@%s.iam" % (SQL_ADMIN_ID, shared)


# The database every instance has, which holds nothing: the first read runs in it.
SQL_SYSTEM_DATABASE = "postgres"
# The two reads, the only SQL the tooling reads with. Each is one constant text,
# the same for every project (the command filters the rows it gets): no name ever
# reaches a read's SQL. One statement each: no `;`, and never a text that starts with
# `@` (`--sql` would run several statements, or read them from a file).
# Who owns each database and who holds which privilege on it (PostgreSQL's defaults
# filled in when the list is empty), and whether who asks is a member of
# `cloudsqlsuperuser`. Always with `--database=postgres`.
SQL_READ_DATABASES = (
    "SELECT d.datname AS database, pg_get_userbyid(d.datdba) AS owner, "
    "CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee, "
    "a.privilege_type AS privilege, a.is_grantable AS grantable, "
    "pg_has_role(current_user, 'cloudsqlsuperuser', 'member') AS admin "
    "FROM pg_database d "
    "CROSS JOIN LATERAL aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a "
    "ORDER BY 1, 3, 4")
# Who owns the schema `public` of one database and who holds which privilege on it.
# Always with `--database=<project>_<environment>`.
SQL_READ_SCHEMA = (
    "SELECT n.nspname AS schema, pg_get_userbyid(n.nspowner) AS owner, "
    "CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END AS grantee, "
    "a.privilege_type AS privilege, a.is_grantable AS grantable "
    "FROM pg_namespace n "
    "CROSS JOIN LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n', n.nspowner))) a "
    "WHERE n.nspname = 'public' "
    "ORDER BY 3, 4")


def sql_read_command(shared, instance, database, text):
    """The command of one SQL read, run as the administrator: the database before the
    text. It is a read only as one of the two shapes of GUARDED_READS, whole."""
    return ["gcloud", "sql", "instances", "execute-sql", instance, "--project=" + shared,
            "--database=" + database,
            "--impersonate-service-account=" + sql_admin_account(shared), "--format=json",
            "--sql=" + text]


_SQL_READ_CHECK = _agree(_SAME_PROJECT,
                         _project_of(_flag("--impersonate-service-account")),
                         _flag("--project"))


# Stage 6.2b: the five writes, the only SQL the tooling writes. Each is one statement
# in one exact shape (GUARDED_WRITES, below, for its one skill): the database and the
# user are put in between double quotes, and are checked by the allowlist whole (a
# database `<project>_<environment>`, a user `<project>-<component>@<project id>.iam`
# of that same project and environment): neither can hold a quote, a space or a `;`.
# A statement on a database runs in SQL_SYSTEM_DATABASE; one on the schema `public`,
# in the project's database itself.

def sql_close_text(db):
    """gcp-cloud-sql_database-create: nobody but who is granted connects to `db`."""
    return 'REVOKE ALL ON DATABASE "%s" FROM PUBLIC' % db


def sql_grant_database_text(db, user):
    """gcp-cloud-sql_access-grant: `user` may connect to `db` and make temporary
    tables in it."""
    return 'GRANT CONNECT, TEMPORARY ON DATABASE "%s" TO "%s"' % (db, user)


def sql_grant_schema_text(user):
    """gcp-cloud-sql_access-grant, run in the database: `user` may create tables in its
    schema `public`."""
    return 'GRANT CREATE ON SCHEMA public TO "%s"' % user


def sql_revoke_database_text(db, user):
    """gcp-cloud-sql_access-remove: what `user` holds on `db` is taken back."""
    return 'REVOKE ALL ON DATABASE "%s" FROM "%s"' % (db, user)


def sql_revoke_schema_text(user):
    """gcp-cloud-sql_access-remove, run in the database: what `user` holds on its
    schema `public` is taken back."""
    return 'REVOKE ALL ON SCHEMA public FROM "%s"' % user


def sql_write_command(shared, instance, database, text):
    """The command of one SQL write, run as the administrator, in the same words as
    sql_read_command's. It is a write only as one of the shapes of GUARDED_WRITES of
    the skill that runs it, whole; its answer is read by sql_done only."""
    return sql_read_command(shared, instance, database, text)

WRITE_SHAPES.update({
    # aleogr-db-gcp-cloud-sql
    "gcp-cloud-sql_instance-stop": [
        _STOP_PATCH,
    ],
    "gcp-cloud-sql_instance-start": [
        ("sql", "instances", "patch", INSTANCE_ARG, PROJECT_FLAG, "--activation-policy=ALWAYS",
         "--async", "--quiet"),
    ],
    "gcp-cloud-sql_instance-create": [
        ("sql", "instances", "create", INSTANCE_ARG, PROJECT_FLAG,
         _F("--database-version", r"POSTGRES_[0-9]{1,3}", "version"),
         _F("--edition", "enterprise|enterprise-plus", "edition"),
         _F("--tier", r"db-[a-z0-9-]{1,60}", "tier"),
         _F("--region", _LOCATION, "region"),
         "--availability-type=zonal", "--storage-type=SSD",
         _F("--storage-size", r"[1-9][0-9]|100", "storageGb"),
         "--no-storage-auto-increase", "--assign-ip", "--backup",
         _F("--backup-start-time", r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", "backupStartUtc"),
         _F("--retained-backups-count", r"[1-9]|[12][0-9]|30", "retainedBackups"),
         "--no-enable-point-in-time-recovery", "--database-flags=cloudsql.iam_authentication=on",
         "--no-enable-dataplex-integration", "--deletion-protection", "--async", "--quiet"),
        # Step 6: the new instance is stopped by this skill's own patch, or by its night
        # job. The only NEVER outside instance-stop: the SKILL.md prescribes it here.
        _STOP_PATCH,
        ("scheduler", "jobs", "run", _T(r"[a-z0-9-]{1,500}", "<stopJob>"), PROJECT_FLAG,
         _F("--location", _LOCATION, "region"), "--quiet"),
    ],
    "gcp-cloud-sql_instance-switch-setup": [
        ("iam", "roles", "create", "aleogrSharedSqlSwitch", PROJECT_FLAG,
         "--title=aleogr shared SQL switch",
         "--permissions=cloudsql.instances.get,cloudsql.instances.update", "--stage=GA",
         "--quiet"),
        ("iam", "service-accounts", "create", "aleogr-shared-sql-switch", PROJECT_FLAG,
         "--display-name=aleogr shared SQL switch", "--quiet"),
        _Shape("projects", "add-iam-policy-binding", _T(_PID, "<projectId>"),
               _F("--member", "serviceAccount:" + _SWITCH_SA),
               _F("--role", "projects/" + _PID + "/roles/aleogrSharedSqlSwitch"),
               "--condition=None", "--quiet",
               check=_agree(_SAME_PROJECT, _arg(2), _project_of(_flag("--member")),
                            _after("projects/(.*)/roles/aleogrSharedSqlSwitch",
                                   _flag("--role")))),
        _Shape("iam", "service-accounts", "add-iam-policy-binding", _T(_SWITCH_SA, "<account>"),
               PROJECT_FLAG, _F("--member", "user:" + _EMAIL),
               "--role=roles/iam.serviceAccountUser", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_arg(3)), _flag("--project"))),
        _POOL_CREATE,
        ("iam", "workload-identity-pools", "providers", "create-oidc", "aleogr", PROJECT_FLAG,
         "--location=global", "--workload-identity-pool=github", _ISSUER,
         "--attribute-mapping=google.subject=assertion.sub,"
         "attribute.repository=assertion.repository,attribute.ref=assertion.ref",
         _F("--attribute-condition", r"assertion\.repository=='" + _SWITCH_REPO
            + r"' && assertion\.ref=='refs/heads/main'", "condition"),
         "--quiet"),
        _Shape("iam", "service-accounts", "add-iam-policy-binding", _T(_SWITCH_SA, "<account>"),
               PROJECT_FLAG, _F("--member", _principal_set(_SWITCH_REPO)),
               "--role=roles/iam.workloadIdentityUser", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_arg(3)), _flag("--project"))),
        _Shape("scheduler", "jobs", "create", "http", _SWITCH_JOB, PROJECT_FLAG,
               _F("--location", _LOCATION, "region"), _F("--schedule", _CRON, "cron"),
               _F("--time-zone", r"[A-Za-z_]{1,64}/[A-Za-z_]{1,64}", "timeZone"),
               _F("--uri", _SWITCH_URI, "uri"), "--http-method=POST",
               "--headers=" + _SWITCH_HEADERS, STOP_BODY_FILE_ARG,
               _F("--oauth-service-account-email", _SWITCH_SA, "account"),
               "--oauth-token-scope=https://www.googleapis.com/auth/cloud-platform",
               "--max-retry-attempts=5", "--min-backoff=5m", "--max-backoff=15m",
               "--max-doublings=2", "--attempt-deadline=60s", "--quiet",
               check=_SWITCH_JOB_CHECK),
        _Shape("scheduler", "jobs", "update", "http", _SWITCH_JOB, PROJECT_FLAG,
               _F("--location", _LOCATION, "region"), _F("--schedule", _CRON, "cron"),
               _F("--time-zone", r"[A-Za-z_]{1,64}/[A-Za-z_]{1,64}", "timeZone"),
               _F("--uri", _SWITCH_URI, "uri"), "--http-method=POST",
               "--update-headers=" + _SWITCH_HEADERS, STOP_BODY_FILE_ARG,
               _F("--oauth-service-account-email", _SWITCH_SA, "account"),
               "--oauth-token-scope=https://www.googleapis.com/auth/cloud-platform", "--quiet",
               check=_SWITCH_JOB_CHECK),
        ("scheduler", "jobs", "resume", _SWITCH_JOB, PROJECT_FLAG,
         _F("--location", _LOCATION, "region"), "--quiet"),
    ],
    # Stage 6.1c-1: the copies bucket of the shared project, made once, with its rule of
    # 30 days and no soft delete, and the instance's account with the two roles of a
    # copy (objectCreator writes it, objectViewer brings it back), never another member.
    "gcp-cloud-sql_copies-setup": [
        _Shape("storage", "buckets", "create", COPIES_BUCKET_ARG, PROJECT_FLAG,
               _F("--location", _REGION, "region"), "--uniform-bucket-level-access",
               "--public-access-prevention", "--soft-delete-duration=0",
               COPIES_LIFECYCLE_FILE_ARG,
               check=_agree("the bucket and --project",
                            _after("gs://(.*)" + re.escape(COPIES_BUCKET_SUFFIX), _arg(3)),
                            _flag("--project"))),
        ("storage", "buckets", "add-iam-policy-binding", COPIES_BUCKET_ARG,
         _F("--member", "serviceAccount:" + _CLOUD_SQL_SA, "the instance's account"),
         _F("--role", r"roles/storage\.objectCreator|roles/storage\.objectViewer", "role"),
         "--format=none"),
    ],
    # Stage 6.2a: the platform's database administrator. Its account, its login role on
    # the shared project, who may impersonate it (on that account only, the account that
    # runs the tooling), the Data API of the instance (turned on, never off, and never
    # with the instance's switch), and its database user with the one role
    # `cloudsqlsuperuser`. `--database-roles` is in no other shape.
    "gcp-cloud-sql_admin-setup": [
        ("iam", "service-accounts", "create", SQL_ADMIN_ID, PROJECT_FLAG,
         "--display-name=aleogr shared SQL admin", "--quiet"),
        _Shape("projects", "add-iam-policy-binding", _T(_PID, "<sharedProjectId>"),
               _F("--member", "serviceAccount:" + _SQL_ADMIN_SA, "the administrator"),
               "--role=roles/cloudsql.instanceUser", "--condition=None", "--quiet",
               check=_agree(_SAME_PROJECT, _arg(2), _project_of(_flag("--member")))),
        _Shape("iam", "service-accounts", "add-iam-policy-binding",
               _T(_SQL_ADMIN_SA, "<the administrator>"), PROJECT_FLAG,
               _F("--member", _ACTIVE_MEMBER, "the account that runs this"),
               "--role=roles/iam.serviceAccountTokenCreator", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_arg(3)), _flag("--project"))),
        ("sql", "instances", "patch", INSTANCE_ARG, PROJECT_FLAG,
         "--data-api-access=ALLOW_DATA_API", "--quiet"),
        _Shape("sql", "users", "create", _T(_SQL_ADMIN_USER, "<the administrator's user>"),
               _F("--instance", _INSTANCE, "instance"), PROJECT_FLAG,
               "--type=cloud_iam_service_account", "--database-roles=cloudsqlsuperuser",
               "--quiet",
               check=_agree(_SAME_PROJECT, _after(_SQL_ADMIN_USER, _arg(3)),
                            _flag("--project"))),
    ],
    "gcp-cloud-sql_database-create": [
        ("sql", "databases", "create", _T(r"[a-z][a-z0-9_]{0,13}_(?:dev|hom|prd)", "<database>"),
         _F("--instance", _INSTANCE, "instance"), PROJECT_FLAG, "--quiet"),
    ],
    "gcp-cloud-sql_access-grant": [
        _Shape("sql", "users", "create", _T(_SA_ID + "@" + _PID + r"\.iam", "<user>"),
               _F("--instance", _INSTANCE, "instance"), PROJECT_FLAG,
               "--type=cloud_iam_service_account", "--quiet", check=_not_platform_account),
        _Shape("projects", "add-iam-policy-binding", _T(_PID, "<sharedProjectId>"),
               _F("--member", "serviceAccount:" + _SA),
               _F("--role", r"roles/cloudsql\.client|roles/cloudsql\.instanceUser", "role"),
               "--condition=None", "--quiet", check=_not_platform_account),
    ],

    # aleogr-registry-gcp-artifact-registry
    "gcp-artifact-registry_repository-create": [
        _Shape("artifacts", "repositories", "create", _T(_PROJECT_NAME, "<project>"),
               PROJECT_FLAG, _F("--location", _REGION, "region"), "--repository-format=docker",
               _F("--labels", "aleogr-project=" + _PROJECT_NAME
                  + ",aleogr-environment=(?:dev|hom|prd)", "labels"),
               check=_agree("the repository and its label", _arg(3),
                            _after("aleogr-project=([^,]*),.*", _flag("--labels")))),
    ],
    "gcp-artifact-registry_cleanup-configure": [
        ("artifacts", "repositories", "set-cleanup-policies", _T(_PROJECT_NAME, "<project>"),
         _F("--location", _REGION, "region"), PROJECT_FLAG, CLEANUP_POLICY_FILE_ARG,
         "--no-dry-run"),
    ],
    "gcp-artifact-registry_access-grant": [
        _Shape("artifacts", "repositories", "add-iam-policy-binding",
               _T(_PROJECT_NAME, "<project>"), _F("--location", _REGION, "region"),
               PROJECT_FLAG, _F("--member", "serviceAccount:" + _SA),
               "--role=roles/artifactregistry.writer", "--condition=None", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_flag("--member")),
                            _flag("--project"))),
    ],

    # aleogr-cloud-gcp
    "gcp_environment-create": [
        ("projects", "create", _T(r"aleogr-shared-[a-z0-9]{4}", "aleogr-shared-<random>"),
         _F("--organization", r"[0-9]{1,25}", "id"), "--name=shared",
         "--labels=aleogr-project=shared,aleogr-platform=shared"),
        _Shape("projects", "create",
               _T(r"aleogr-(?:dev|hom|prd)-" + _PROJECT_NAME + r"-[a-z0-9]{4}",
                  "aleogr-<environment>-<project>-<random>"),
               _F("--folder", r"[0-9]{1,25}", "id"),
               _F("--name", r"(?:dev|hom|prd) " + _PROJECT_NAME, "environment project"),
               _F("--labels", "aleogr-project=" + _PROJECT_NAME
                  + ",aleogr-environment=(?:dev|hom|prd)", "labels"),
               check=_all(
                   _agree("the environment of the project id, its name and its labels",
                          _after(r"aleogr-([a-z]+)-.*-[a-z0-9]{4}", _arg(2)),
                          _after(r"([a-z]+) .*", _flag("--name")),
                          _after(r"aleogr-project=.*,aleogr-environment=(.*)",
                                 _flag("--labels"))),
                   _agree("the project of the project id, its name and its labels",
                          _after(r"aleogr-[a-z]+-(.*)-[a-z0-9]{4}", _arg(2)),
                          _after(r"[a-z]+ (.*)", _flag("--name")),
                          _after(r"aleogr-project=(.*),aleogr-environment=.*",
                                 _flag("--labels"))))),
        ("billing", "projects", "link", _T(_PID, "<projectId>"),
         _F("--billing-account", _BILLING_ACCOUNT, "id")),
    ],
    "gcp_services-enable": [
        ("services", "enable",
         _Rep(_T(r"[a-z0-9-][a-z0-9.-]{0,100}\.googleapis\.com", "<service>")), PROJECT_FLAG),
    ],
    "gcp_budget-alert-setup": [
        ("billing", "budgets", "create", _F("--billing-account", _BILLING_ACCOUNT, "id"),
         _F("--display-name", r"[A-Za-z0-9][A-Za-z0-9._-]{0,59}", "displayName"),
         _F("--budget-amount", _BUDGET_AMOUNT, "amount><currency"),
         _Rep(_F("--threshold-rule", _THRESHOLD, "percent=<t>")),
         _F("--billing-project", _PID, "quotaProject")),
        ("billing", "budgets", "update", _T(r"[A-Za-z0-9-]{1,64}", "<budgetId>"),
         _F("--billing-account", _BILLING_ACCOUNT, "id"),
         _F("--budget-amount", _BUDGET_AMOUNT, "amount><currency"), "--clear-threshold-rules",
         _Rep(_F("--add-threshold-rule", _THRESHOLD, "percent=<t>")),
         _F("--billing-project", _PID, "quotaProject")),
    ],
    "gcp_login-setup": [
        ("organizations", "add-iam-policy-binding", _T(r"[0-9]{1,25}", "<organizationId>"),
         _F("--member", _ACTIVE_MEMBER, "member"), "--role=roles/iap.settingsAdmin",
         "--condition=None", "--quiet"),
        ("services", "enable", "iap.googleapis.com", PROJECT_FLAG),
    ],
    # The empty container of a secret: never a version (`versions add`), never a
    # policy, never an update.
    "gcp_secret-setup": [
        ("secrets", "create", _T(_SECRET_NAME, "<secret>"), PROJECT_FLAG,
         "--replication-policy=automatic", "--labels=aleogr-platform=shared"),
    ],
    "gcp_deploy-setup": [
        # 5.1 and 5.2, the security pass: only allUsers or allAuthenticatedUsers is ever
        # removed (always_refused refuses any other member of a remove).
        ("iap", "web", "remove-iam-policy-binding", "--resource-type=cloud-run",
         _F("--service", _SERVICE, "service"), REGION_FLAG, PROJECT_FLAG,
         _F("--member", "allUsers|allAuthenticatedUsers"), _F("--role", _ROLE, "role"), "--all",
         "--quiet"),
        ("run", "services", "remove-iam-policy-binding", SERVICE_ARG,
         _F("--member", "allUsers|allAuthenticatedUsers"), _F("--role", _ROLE, "role"),
         REGION_FLAG, PROJECT_FLAG, "--all", "--quiet"),
        # 5.3 and 5.4: each flag alone.
        ("run", "services", "update", SERVICE_ARG, "--iap", REGION_FLAG, PROJECT_FLAG, "--quiet"),
        ("run", "services", "update", SERVICE_ARG, "--invoker-iam-check", REGION_FLAG,
         PROJECT_FLAG, "--quiet"),
        # The one write that opens a service, for a component declared public: the two
        # flags together, never one alone, never with another flag. The allowlist sees a
        # command, not the run's arguments: the skill builds it only for such a component.
        ("run", "services", "update", SERVICE_ARG, "--no-iap", "--no-invoker-iam-check",
         REGION_FLAG, PROJECT_FLAG, "--quiet"),
        # 6a: the service's account.
        _Shape("iam", "service-accounts", "create", SERVICE_ARG, PROJECT_FLAG,
               _F("--display-name", _PROJECT_NAME + " " + _COMPONENT, "project> <name"),
               "--quiet",
               check=_agree("the account and its display name", _arg(3),
                            lambda a: (_flag_value(a, "--display-name") or "").replace(" ", "-")
                            or None)),
        # 6b: the CI account may act as the service's account.
        _Shape("iam", "service-accounts", "add-iam-policy-binding", SA_ARG,
               _F("--member", "serviceAccount:" + _SA), "--role=roles/iam.serviceAccountUser",
               PROJECT_FLAG, "--condition=None", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_arg(3)),
                            _project_of(_flag("--member")), _flag("--project"))),
        # 6c: the service, created behind the login, never public, never --min above 0.
        _Shape("run", "deploy", SERVICE_ARG, _F("--image", PLACEHOLDER_IMAGE_RE, "image"),
               "--no-allow-unauthenticated", "--iap", _F("--service-account", _SA, "account"),
               "--min=0", _F("--max", r"[1-9]|10", "maxInstances"), _DEPLOY_SIZE[0],
               _DEPLOY_SIZE[1], "--cpu-throttling", _F("--labels", _LABELS3, "labels"),
               REGION_FLAG, PROJECT_FLAG, "--quiet",
               check=_all(_agree("the service and its account", _flag("--service-account"),
                                 _service_account_of_service),
                          _agree("the service and its labels", _service_name,
                                 _labels_name("--labels")))),
        # 6d1: the repair, only the flags of what differs, never --image, a setting or a
        # security flag.
        _Shape("run", "services", "update", SERVICE_ARG,
               _Opt(_F("--service-account", _SA, "account")),
               _Opt("--min=0", _F("--max", r"[1-9]|10", "maxInstances")),
               _Opt("--scaling=auto"), _Opt("--min-instances=default"),
               _Opt(_DEPLOY_SIZE[0]), _Opt(_DEPLOY_SIZE[1]), _Opt("--cpu-throttling"),
               _Opt(_F("--update-labels", _LABELS3, "labels")),
               REGION_FLAG, PROJECT_FLAG, "--quiet", check=_deploy_update_check),
        # 6d2: the login's agent may call the service.
        ("run", "services", "add-iam-policy-binding", SERVICE_ARG,
         _F("--member", r"serviceAccount:service-[0-9]{1,20}@gcp-sa-iap\.iam\.gserviceaccount\.com",
            "agent"),
         "--role=roles/run.invoker", REGION_FLAG, PROJECT_FLAG, "--condition=None", "--quiet"),
        # 6e: the CI account may deploy this service.
        _Shape("run", "services", "add-iam-policy-binding", SERVICE_ARG,
               _F("--member", "serviceAccount:" + _SA), "--role=roles/run.developer",
               REGION_FLAG, PROJECT_FLAG, "--condition=None", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_flag("--member")),
                            _flag("--project"))),
        # 6f: the active account gets in through the login.
        ("iap", "web", "add-iam-policy-binding", "--resource-type=cloud-run",
         _F("--service", _SERVICE, "service"), REGION_FLAG, PROJECT_FLAG,
         _F("--member", _ACTIVE_MEMBER, "me"), "--role=roles/iap.httpsResourceAccessor",
         "--condition=None", "--quiet"),
        # 6g: the settings, alone, only ever added or changed.
        ("run", "services", "update", SERVICE_ARG,
         _F("--update-env-vars", r"\^##\^" + _DEPLOY_ENV + r"(?:##" + _DEPLOY_ENV + r")*",
            "^##^NAME=value"),
         REGION_FLAG, PROJECT_FLAG, "--quiet"),
    ],
    # The mapping of an address to a service: created, never changed, and only for a
    # service and a host of the project of `--project` (_address_check). Its removal is
    # gcp_address-remove's (REMOVALS).
    "gcp_address-setup": [
        _Shape("beta", "run", "domain-mappings", "create",
               _F("--service", _SERVICE, "service"), DOMAIN_FLAG, REGION_FLAG, PROJECT_FLAG,
               check=_address_check),
    ],
    "gcp_access-grant": [
        ("iap", "web", "add-iam-policy-binding", "--resource-type=cloud-run",
         _F("--service", _SERVICE, "service"), REGION_FLAG, PROJECT_FLAG,
         _F("--member", "user:" + _PERSON, "person"), "--role=roles/iap.httpsResourceAccessor",
         "--condition=None", "--quiet"),
    ],
    "gcp_ci-identity-setup": [
        _Shape("iam", "service-accounts", "create", _T(_CI_PROJECT + "-ci", "<project>-ci"),
               PROJECT_FLAG, _F("--display-name", _CI_PROJECT + " CI", "project> CI"), "--quiet",
               check=_agree("the account and its display name",
                            _after("(.*)-ci", _arg(3)),
                            _after("(.*) CI", _flag("--display-name")))),
        _POOL_CREATE,
        ("iam", "workload-identity-pools", "providers", "create-oidc", "github", PROJECT_FLAG,
         "--location=global", "--workload-identity-pool=github", _ISSUER, _CI_MAPPING,
         _F("--attribute-condition", _CI_CONDITION, "condition"), "--quiet"),
        ("iam", "workload-identity-pools", "providers", "update-oidc", "github", PROJECT_FLAG,
         "--location=global", "--workload-identity-pool=github", _ISSUER, _CI_MAPPING,
         _F("--attribute-condition", _CI_CONDITION, "condition"), "--quiet"),
        _Shape("iam", "service-accounts", "add-iam-policy-binding",
               _T(_CI_PROJECT + "-ci@" + _PID + r"\.iam\.gserviceaccount\.com", "<account>"),
               PROJECT_FLAG, _F("--member", _principal_set(_GH_REPO), "member"),
               "--role=roles/iam.workloadIdentityUser", "--quiet",
               check=_agree(_SAME_PROJECT, _project_of(_arg(3)), _flag("--project"))),
    ],
})

for _skill in list(WRITE_SHAPES):
    if _skill.startswith("gcp"):
        WRITE_TOOLS[_skill] = "gcloud"
del _skill
# Skills whose shapes mix tools: the shape's first word decides (pr is gh, every other
# word is git).
_MIXED_GH_WORDS = ("pr", "api", "repo", "secret", "variable")


def _shape_tool(skill, shape):
    tool = WRITE_TOOLS.get(skill)
    if tool:
        return tool
    first = shape[0] if isinstance(shape[0], str) else None
    return "gh" if first in _MIXED_GH_WORDS else "git"


# The files of the current folder each skill may write (relative paths, matched in
# full), through ctx.write_file and the copies of ctx.backup.
FILE_WRITES = {
    "github_ci-setup": [r"\.github/workflows/ci\.yml"],
    "project-declare": [r"\.aleogr/project\.json"],
    # The settings of Claude Code of a project, only when the folder has none.
    "project-apply": [r"\.claude/settings\.json"],
    # A promotion to hom (stage 6.3b): it writes the declaration's version, and backs up
    # (and restores) the declaration and ci.yml, which github_ci-setup writes for it.
    "project-promote": [r"\.aleogr/project\.json", r"\.github/workflows/ci\.yml"],
    "go_setup": [GO_PATH_RE + r"/(?:go\.mod|go\.sum|main\.go|main_test\.go|db\.go|db_test\.go"
                 r"|Dockerfile)"],
}

# The files of the current folder each skill may remove, through ctx.remove_file
# (relative paths, matched in full): a component's generated files that are still byte
# for byte what go_setup wrote (stage 6.1b), never go.sum, never another file.
FILE_REMOVES = {
    "go_setup": [GO_PATH_RE + r"/(?:go\.mod|main\.go|main_test\.go|db\.go|db_test\.go"
                 r"|Dockerfile)"],
}


def _git_subcommand(args):
    """git's subcommand and its arguments, past `-C <dir>`, `-c <x>` and `--no-pager`."""
    args = list(args)
    while args and args[0].startswith("-"):
        if args[0] in ("-C", "-c") and len(args) > 1:
            args = args[2:]
        elif args[0] == "--no-pager":
            args = args[1:]
        else:
            break
    return args


def _gh_api_method(rest):
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in ("-X", "--method") and i + 1 < len(rest):
            return rest[i + 1].upper()
        if a.startswith("--method="):
            return a.split("=", 1)[1].upper()
        if a.startswith("-X") and len(a) > 2:
            return a[2:].upper()
        if a.startswith("-") and not a.startswith("--") and "X" in a[1:]:
            return "a method in short flags written together"
        i += 1
    return None


def always_refused(argv, skill=None):
    """The reason when `argv` is a command no skill may ever run, whatever an entry of
    WRITE_SHAPES says; None otherwise.

    `skill`: the skill that asks to write (write_refusal passes its own; a read never
    passes one). The only exceptions to the rules below are the removals of REMOVALS,
    each for its one skill and in its exact shapes (_is_removal): for
    every other skill, with no skill, and in any other shape (a flag more, a flag less,
    another value), the same command is refused here as it always was."""
    argv = _plain(argv)
    if not argv:
        return "empty command"
    if _is_removal(skill, argv):
        return None
    tool = _tool_name(argv[0])
    rest = argv[1:]
    if tool == "gh":
        words = [a for a in rest[:3] if not a.startswith("-")]
        if "delete" in words:
            return "gh ... delete"
        if rest[:2] == ["pr", "merge"]:
            return "gh pr merge"
        if rest[:1] == ["auth"] and rest != ["auth", "status"]:
            return "gh auth other than status"
        if rest[:1] == ["api"]:
            method = _gh_api_method(rest[1:])
            if method and "DELETE" in method:
                return "gh api DELETE"
            if method and method.startswith("a method"):
                return method
    elif tool == "git":
        sub = _git_subcommand(rest)
        verb, args = (sub[0], sub[1:]) if sub else ("", [])
        if verb == "push":
            for a in args:
                if a in ("-f", "--force", "--force-if-includes", "-d", "--delete", "--mirror",
                         "--prune", "--all", "--tags") or a.startswith("--force"):
                    return "git push %s" % a
                if a.startswith("-") and not a.startswith("--") and any(
                        c in a[1:] for c in "fd"):
                    return "git push %s" % a
                if not a.startswith("-") and (a.startswith("+") or ":" in a):
                    return "git push with the refspec %s" % a
        if verb == "reset" and any(a == "--hard" for a in args):
            return "git reset --hard"
        if verb == "clean":
            return "git clean"
        if verb == "branch" and any(a in ("-d", "-D", "--delete") for a in args):
            return "git branch delete"
    elif tool == "gcloud":
        if _secret_access(argv):
            # A secret's value is read only by the hidden read (ctx.read_secret).
            return "gcloud secrets ... access"
        return _gcloud_refused(rest)
    elif tool == "curl":
        return _curl_refused(rest)
    return None


# The methods no `curl` of any skill ever asks: the tooling creates a record and never
# changes one. It removes one only by the one `DELETE` of cloudflare_record-remove
# (REMOVALS), which always_refused lets through for that skill alone.
CURL_REFUSED_METHODS = ("PUT", "PATCH", "DELETE")


def _curl_refused(rest):
    """The reason when `curl <rest>` is a command no skill may ever run, whatever an
    entry of WRITE_SHAPES says: a method that changes or removes (`PUT`, `PATCH`,
    `DELETE`), written as a word of its own (`--request DELETE`, `-X DELETE`) or with
    its flag (`--request=DELETE`, `-XDELETE`), in any case of letters."""
    for a in rest:
        value = a
        if a.startswith("--request="):
            value = a[len("--request="):]
        elif a.startswith("-X") and len(a) > 2:
            value = a[2:]
        if value.upper() in CURL_REFUSED_METHODS:
            return "curl %s" % value.upper()
    return None


# gcloud's global flags that change who runs a command, with which configuration or
# credential, or what it logs or prints: refused anywhere in the arguments of any gcloud
# command, read or write, as `--flag=value` and as `--flag value` (and a boolean one as
# `--no-<flag>` too).
GCLOUD_REFUSED_FLAGS = (
    "--account", "--configuration", "--access-token-file", "--flags-file", "--log-http",
    "--trace-token", "--verbosity", "--credential-file-override",
    "--impersonate-service-account", "--user-output-enabled",
)
# `--billing-project` (the project billed for the quota of a call) only on the commands
# whose prescribed shape writes it, and only as `--billing-project=<id>`:
# `billing budgets list|describe|create|update` (gcp_budget-alert-setup) and `iap
# settings get` (gcp_login-describe, gcp_login-setup).
GCLOUD_BILLING_PROJECT_COMMANDS = (
    ("billing", "budgets", "list"), ("billing", "budgets", "describe"),
    ("billing", "budgets", "create"), ("billing", "budgets", "update"),
    ("iap", "settings", "get"),
)

# gcloud's release tracks: a word before the command, which is the same command.
GCLOUD_TRACKS = ("beta", "alpha", "preview")

_GCLOUD_PRIMITIVE_ROLES = ("roles/owner", "roles/editor", "roles/viewer", "owner", "editor",
                           "viewer")
_GCLOUD_PUBLIC_MEMBERS = ("allusers", "allauthenticatedusers")


def _gcloud_flag_values(rest, flag):
    """The values of `flag` in `rest`, written `--flag=value` or `--flag value`."""
    values = []
    for i, a in enumerate(rest):
        if a.startswith(flag + "="):
            values.append(a[len(flag) + 1:])
        elif a == flag:
            values.append(rest[i + 1] if i + 1 < len(rest) else "")
    return values


def _gcloud_refused(rest):
    """The reason when `gcloud <rest>` is a command no skill may ever run, read or write,
    whatever an entry of WRITE_SHAPES or READS says; None otherwise.

    - a flag before the command (`gcloud --project=x config set ...`), but `--version`;
    - `delete`, `set-iam-policy` or `set-password` (`sql users set-password`) among the
      first five words;
    - `sql export` and `sql import` (a database's data written out, or written over):
      the one copy of gcp-cloud-sql_database-remove is an exception of always_refused
      (REMOVALS), not of this function;
    - `execute-sql` anywhere among the words (`sql instances execute-sql`: SQL run
      inside the shared instance through the Data API, wherever flags written with
      their values apart push the word): the two reads of the db plugin's command
      are exceptions of read_refusal (GUARDED_READS), and its five writes, each for
      its one skill, of write_refusal (GUARDED_WRITES), not of this function;
    - `remove-iam-policy-binding`, except with exactly one `--member`, `allUsers` or
      `allAuthenticatedUsers` (the security pass of gcp_deploy-setup, which only closes
      a service that is open to everyone); the one removal of a person, of
      gcp_access-remove, and the two roles of a component's account on the shared
      project, of gcp-cloud-sql_access-remove, are exceptions of always_refused
      (REMOVALS), not of this function;
    - `allUsers` or `allAuthenticatedUsers` as a member of anything else;
    - a primitive role (`roles/owner`, `roles/editor`, `roles/viewer`) in an
      `add-iam-policy-binding`;
    - `--allow-unauthenticated`, any flag with `password` in its name;
    - anywhere in the arguments, a global flag of GCLOUD_REFUSED_FLAGS (`--account`,
      `--configuration`, `--impersonate-service-account`, `--verbosity`, ...), and
      `--billing-project` except as `--billing-project=<id>` on a command of
      GCLOUD_BILLING_PROJECT_COMMANDS;
    - `gcloud auth` other than `auth list`, `gcloud config` other than `config
      get-value`, `gcloud iam service-accounts keys` (anything; the list of the keys of
      the platform's database administrator is an exception of read_refusal,
      GUARDED_READS, as is the impersonation of that account by the two SQL reads,
      and by the five SQL writes of GUARDED_WRITES);
    - `--force-override` (it moves a domain mapping from another service);
    - `domain-mappings` with any verb but `describe`, `list` and `create` (`update`,
      `delete`): a mapping is created and never changed; it is removed only by the one
      `delete` of gcp_address-remove, an exception of always_refused (REMOVALS), not of
      this function; so are the two `delete` of gcp_deploy-remove (a service, its
      account), those of stage 6.1c-1 (a database user, a database, a package) and the
      one of stage 6.1c-2 (`projects delete` of an environment's GCP project, of
      gcp_environment-remove).

    A release track written first (`gcloud beta ...`, `gcloud alpha ...`) is not a word
    of the command: every rule above looks at the command after it, so nothing refused
    becomes reachable by writing `beta` before it."""
    if not rest:
        return None
    if rest[0].startswith("-") and rest != ["--version"]:
        return "gcloud with a flag before its command"
    words = [a for a in rest if not a.startswith("-")]
    while words and words[0] in GCLOUD_TRACKS:
        words = words[1:]
    lead = words[:5]
    if "delete" in lead:
        return "gcloud ... delete"
    if "set-iam-policy" in lead:
        return "gcloud ... set-iam-policy"
    if "set-password" in lead:
        return "gcloud ... set-password"
    if words[:2] in (["sql", "export"], ["sql", "import"]):
        return "gcloud sql %s" % words[1]
    if "execute-sql" in words:
        return "gcloud sql instances execute-sql"
    for a in rest:
        if not a.startswith("-"):
            continue
        name = a.split("=", 1)[0].lower()
        if name == "--allow-unauthenticated":
            return "gcloud --allow-unauthenticated"
        if "password" in name:
            return "gcloud %s" % name
        if name in ("--force-override", "--no-force-override"):
            return "gcloud --force-override"
        if name in GCLOUD_REFUSED_FLAGS or (
                name.startswith("--no-") and "--" + name[5:] in GCLOUD_REFUSED_FLAGS):
            return "gcloud %s" % name
        if name == "--billing-project":
            if "=" not in a or tuple(words[:3]) not in GCLOUD_BILLING_PROJECT_COMMANDS:
                return "gcloud --billing-project here"
    if words[:1] == ["auth"] and words != ["auth", "list"]:
        return "gcloud auth other than list"
    if words[:1] == ["config"] and words[:2] != ["config", "get-value"]:
        return "gcloud config other than get-value"
    if words[:3] == ["iam", "service-accounts", "keys"]:
        return "gcloud iam service-accounts keys"
    if "domain-mappings" in words:
        verb = words[words.index("domain-mappings") + 1:][:1]
        if verb not in (["describe"], ["list"], ["create"]):
            return "gcloud domain-mappings other than describe, list and create"
    members = _gcloud_flag_values(rest, "--member")
    public = [m for m in members if m.lower() in _GCLOUD_PUBLIC_MEMBERS]
    if "remove-iam-policy-binding" in lead:
        if len(members) != 1 or len(public) != 1:
            return "gcloud remove-iam-policy-binding of a member other than allUsers or " \
                   "allAuthenticatedUsers"
    elif public:
        return "gcloud with the member %s" % public[0]
    if "add-iam-policy-binding" in lead:
        for role in _gcloud_flag_values(rest, "--role"):
            if role.lower() in _GCLOUD_PRIMITIVE_ROLES:
                return "gcloud add-iam-policy-binding of the primitive role %s" % role
    return None


def _item_refusal(item, a, env):
    """None when the one argument `a` matches the one item (a word or a matcher)."""
    if isinstance(item, str):
        return None if a == item else "%s where the shape has %s" % (a, item)
    return None if item.match(a, env) else "%s is not %s" % (a, item.name)


def _take(items, args, i, env):
    """The index after `items` matched one argument each from `i`, or None."""
    for item in items:
        if i >= len(args) or _item_refusal(item, args[i], env):
            return None
        i += 1
    return i


def _match_shape(shape, args, env):
    """None when `args` (the command after the tool) matches `shape`, else a reason.

    Items are matched in order, each against one argument, except: an `_Opt` takes its
    items when they all match there (else none); a `_Rep` takes its item as many times
    as it matches, at least `minimum`; a guard function, last, takes every remaining
    argument. Matching is greedy and never goes back: the shapes are written so that
    the next item never matches what an `_Opt` or a `_Rep` could take. A `_Shape`'s
    check runs when every item matched."""
    items = shape.items if isinstance(shape, _Shape) else shape
    i = 0
    for item in items:
        if isinstance(item, _Opt):
            j = _take(item.items, args, i, env)
            if j is not None:
                i = j
            continue
        if isinstance(item, _Rep):
            n = 0
            while True:
                j = _take((item.item,), args, i, env)
                if j is None:
                    break
                i, n = j, n + 1
            if n < item.minimum:
                return "%s is needed %d times at least" % (
                    getattr(item.item, "name", item.item), item.minimum)
            continue
        if callable(item) and not hasattr(item, "match"):
            why = item(list(args[i:]), env)
            if why:
                return why
            i = len(args)
            break
        if i >= len(args):
            return "too short"
        why = _item_refusal(item, args[i], env)
        if why:
            return why
        i += 1
    if i != len(args):
        return "too long"
    check = getattr(shape, "check", None)
    if check is not None:
        return check(list(args))
    return None


# ---------------------------------------------------------------------------
# Reads of one plugin's command, the hidden key, and the one standard input
#
# PLUGIN_READS = {"<command>": {"<tool>": [shapes]}}: the reads that only the command
# `<command>` (a plugin's name, ctx.plugin) may run. In every other command they are
# refused as an unknown command is. A shape here is the whole command after the tool,
# matched as a write shape is (_match_shape): literal words, `_T`/`_F` patterns, each
# against one argument, in that order, nothing before, between or after.
#
# To add a read of one plugin: add its shape to PLUGIN_READS[<command>][<tool>], a
# refused neighbour of it to the unit tests, and copy this file over the other copies.
#
# Two kinds of command run only in one way, whatever a shape says (_input_refusal):
# - `curl` runs only with `bearer=<the hidden key>`: its standard input is then exactly
#   the one line bearer_input builds, the header that carries the key (`--config -`).
#   No other tool is given a standard input, and a module cannot give text of its own.
# - a gcloud command that prints a secret's value (_secret_access) runs only through
#   ctx.read_secret, which keeps its output hidden; it is refused by ctx.read, ctx.run
#   and ctx.write (always_refused), in every command.

DNS_COMMAND = "aleogr-dns-cloudflare"

# The tools that only some plugins' commands may run at all, read or write.
PLUGIN_TOOLS = {
    "curl": (DNS_COMMAND,),
}

SECRET_FLAG = _F("--secret", _SECRET_NAME, "secret")
CLOUDFLARE_API_RE = r"https://api\.cloudflare\.com/client/v4"
# The arguments of every Cloudflare read, before its URL: the key comes on the standard
# input (`--config -`), never in an argument.
# `--disable` first: curl then reads no configuration file of the user.
CURL_GET = ("--disable", "--silent", "--show-error", "--max-time", "30", "--config", "-",
            "--request", "GET")

# A zone's id, as Cloudflare gives it: 32 hexadecimal digits.
ZONE_ID_RE = r"[0-9a-f]{32}"
_RECORDS_URL_RE = CLOUDFLARE_API_RE + "/zones/" + ZONE_ID_RE + "/dns_records"

# The mark of a record the tooling made for a project: its comment, `aleogr:<project>`.
RECORD_COMMENT_PREFIX = "aleogr:"
RECORDS_PER_PAGE = 100
# The read of the records of a zone by that comment (records_of_url): nothing before,
# between or after its two parameters.
RECORDS_OF_RE = (_RECORDS_URL_RE + r"\?comment\.exact=" + re.escape(RECORD_COMMENT_PREFIX)
                 + _PROJECT_NAME + "&per_page=%d" % RECORDS_PER_PAGE)


def records_of_url(zone_id, project):
    """The URL of the one read of the records whose comment is `aleogr:<project>`."""
    return ("https://api.cloudflare.com/client/v4/zones/%s/dns_records?comment.exact=%s%s"
            "&per_page=%d" % (zone_id, RECORD_COMMENT_PREFIX, project, RECORDS_PER_PAGE))


PLUGIN_READS = {
    DNS_COMMAND: {
        "gcloud": [
            ("secrets", "versions", "access", "latest", SECRET_FLAG, PROJECT_FLAG),
        ],
        "curl": [
            CURL_GET + (_T(CLOUDFLARE_API_RE + r"/zones\?name=" + _DOMAIN,
                           "<the zones of a domain>"),),
            # The records at one name (any type): the URL in full, the host by HOST_RE.
            CURL_GET + (_T(_RECORDS_URL_RE + r"\?name=" + HOST_RE,
                           "<the records of a host>"),),
            # The records of the zone whose comment is a project's mark (RECORDS_OF_RE):
            # the URL in full, the two parameters in that order, one page of 100.
            CURL_GET + (_T(RECORDS_OF_RE, "<the records of a project>"),),
        ],
    },
}

# GUARDED_READS = {"<command>": {"<tool>": [shapes]}}: reads that hold what
# _gcloud_refused refuses for every command (`execute-sql`, an impersonation, the keys
# of an account), and that one plugin's command may still run, each in one exact shape.
# read_refusal looks at them first, for the running command only, each matched whole
# (_match_shape); it changes nothing else. In every other command, with no command, in
# any other shape and through the writing runner of any skill (always_refused), the
# same command is refused as it always was.
#
# Stage 6.2a, the db plugin's command: the two SQL reads, run as the platform's
# database administrator (sql_read_command; their answer is read by sql_answer only),
# and the list of the keys of that account, which must hold none. Each check makes the
# account's project and `--project` agree.
GUARDED_READS = {
    "aleogr-db-gcp-cloud-sql": {
        "gcloud": [
            _Shape("sql", "instances", "execute-sql", INSTANCE_ARG, PROJECT_FLAG,
                   "--database=" + SQL_SYSTEM_DATABASE,
                   _F("--impersonate-service-account", _SQL_ADMIN_SA, "the administrator"),
                   "--format=json", "--sql=" + SQL_READ_DATABASES, check=_SQL_READ_CHECK),
            _Shape("sql", "instances", "execute-sql", INSTANCE_ARG, PROJECT_FLAG,
                   _F("--database", _DATABASE, "database"),
                   _F("--impersonate-service-account", _SQL_ADMIN_SA, "the administrator"),
                   "--format=json", "--sql=" + SQL_READ_SCHEMA, check=_SQL_READ_CHECK),
            _Shape("iam", "service-accounts", "keys", "list",
                   _F("--iam-account", _SQL_ADMIN_SA, "the administrator"),
                   "--managed-by=user", PROJECT_FLAG, "--format=json",
                   check=_agree(_SAME_PROJECT, _project_of(_flag("--iam-account")),
                                _flag("--project"))),
        ],
    },
}

# GUARDED_WRITES = {"<skill>": [shapes]}: writes that hold what _gcloud_refused refuses
# for every skill (`execute-sql`, an impersonation), and that one skill may still run,
# each in one exact shape. write_refusal looks at them first, for the skill that writes
# only, each matched whole (_match_shape); it changes nothing else. With no skill, for
# every other skill, in any other shape, as a read (read_refusal) and by always_refused,
# the same command is refused as it always was.
#
# Stage 6.2b, the five SQL writes of the db plugin (sql_write_command, with the texts
# of sql_close_text and the four after it; their answer is read by sql_done only):
# `sql instances execute-sql <instance> --project=<shared> --database=<postgres | db>
# --impersonate-service-account=<the administrator> --format=json --sql=<text>`, the
# text matched whole. The checks (_sql_write_check): the administrator's project is
# `--project`; in the four that name a user, the user's project and environment are
# the database's (`<project>` with `-` as `_`, then `_<environment>`; for the schema's
# two, the database of `--database`), its id starts with `<project>-` and is not one of
# SQL_PLATFORM_IDS. So a grant never crosses two projects, whatever the skill computed.
_SQL_USER = (_SA_ID + "@aleogr-(?:dev|hom|prd)-" + _PROJECT_NAME + r"-[a-z0-9]{4}\.iam")
_SQL_USER_PARTS = re.compile("(" + _SA_ID + ")@aleogr-(dev|hom|prd)-(" + _PROJECT_NAME
                             + r")-[a-z0-9]{4}\.iam")
# Each text, the database and the user as named groups.
_SQL_CLOSE = 'REVOKE ALL ON DATABASE "(?P<db>' + _DATABASE + ')" FROM PUBLIC'
_SQL_GRANT_DATABASE = ('GRANT CONNECT, TEMPORARY ON DATABASE "(?P<db>' + _DATABASE
                       + ')" TO "(?P<user>' + _SQL_USER + ')"')
_SQL_GRANT_SCHEMA = 'GRANT CREATE ON SCHEMA public TO "(?P<user>' + _SQL_USER + ')"'
_SQL_REVOKE_DATABASE = ('REVOKE ALL ON DATABASE "(?P<db>' + _DATABASE
                        + ')" FROM "(?P<user>' + _SQL_USER + ')"')
_SQL_REVOKE_SCHEMA = 'REVOKE ALL ON SCHEMA public FROM "(?P<user>' + _SQL_USER + ')"'


def _sql_write_check(text_re):
    """The check of one SQL write whose text is `text_re`: the administrator's project
    is `--project`; and, when the text names a user, the user is a component's of the
    project and environment of the database (the text's, or else `--database`'s)."""
    pattern = re.compile(text_re)

    def check(args):
        why = _SQL_READ_CHECK(args)
        if why:
            return why
        m = pattern.fullmatch(_flag_value(args, "--sql") or "")
        if m is None:
            return "the text is not the statement of this shape"
        names = m.groupdict()
        if names.get("user") is None:
            return None
        user = _SQL_USER_PARTS.fullmatch(names["user"])
        if user is None:
            return "the user is not a component's"
        local, environment, project = user.groups()
        database = names.get("db") or _flag_value(args, "--database")
        if database != "%s_%s" % (project.replace("-", "_"), environment):
            return "the user is not of the database's project and environment"
        if not local.startswith(project + "-"):
            return "the user is not <project>-<component> of its project"
        if local in SQL_PLATFORM_IDS:
            return "the user is the platform's own, not a component's"
        return None
    return check


def _sql_write_shape(database, text_re):
    return _Shape("sql", "instances", "execute-sql", INSTANCE_ARG, PROJECT_FLAG, database,
                  _F("--impersonate-service-account", _SQL_ADMIN_SA, "the administrator"),
                  "--format=json", _F("--sql", text_re, "statement"),
                  check=_sql_write_check(text_re))


_SQL_ON_SYSTEM = "--database=" + SQL_SYSTEM_DATABASE
_SQL_ON_PROJECT = _F("--database", _DATABASE, "database")
GUARDED_WRITES = {
    "gcp-cloud-sql_database-create": [
        _sql_write_shape(_SQL_ON_SYSTEM, _SQL_CLOSE),
    ],
    "gcp-cloud-sql_access-grant": [
        _sql_write_shape(_SQL_ON_SYSTEM, _SQL_GRANT_DATABASE),
        _sql_write_shape(_SQL_ON_PROJECT, _SQL_GRANT_SCHEMA),
    ],
    "gcp-cloud-sql_access-remove": [
        _sql_write_shape(_SQL_ON_SYSTEM, _SQL_REVOKE_DATABASE),
        _sql_write_shape(_SQL_ON_PROJECT, _SQL_REVOKE_SCHEMA),
    ],
}

# The one record the tooling makes for an address, and never changes (it is removed
# only by cloudflare_record-remove, and only in this exact shape): an
# unproxied CNAME to Google's front end, TTL automatic, marked with its project.
RECORD_TYPE = "CNAME"
RECORD_CONTENT = "ghs.googlehosted.com"
RECORD_TTL = 1  # Cloudflare's "automatic"
RECORD_KEYS = ("type", "name", "content", "proxied", "ttl", "comment")


def record_comment(project):
    """The comment of a record the tooling made for `project`."""
    return RECORD_COMMENT_PREFIX + project


def record_body(host, project):
    """The body of the one `POST` (the `--data` argument of cloudflare_record-add): the
    record of `host` for `project`, as the text the allowlist accepts, byte for byte.
    Its keys are RECORD_KEYS in that order, with no space."""
    record = {}
    for key, value in zip(RECORD_KEYS, (RECORD_TYPE, host, RECORD_CONTENT, False, RECORD_TTL,
                                        record_comment(project))):
        record[key] = value
    return json.dumps(record, separators=(",", ":"), ensure_ascii=True)


def _no_repeated_key(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("the key %s twice" % k)
        out[k] = v
    return out


def _not_json(word):
    raise ValueError("not JSON: %s" % word)


def record_body_refusal(body):
    """None when `body` is the body of the one record the tooling may create, otherwise
    the reason. Parsed as JSON it is an object of exactly the six keys of RECORD_KEYS
    (none twice): `type` "CNAME", `name` a host by HOST_RE, `content`
    "ghs.googlehosted.com", `proxied` false, `ttl` the number 1, `comment`
    `aleogr:<project>` with the project's name by the rule of project names; the host
    is an address of that project by its labels (host_names_project: a first label with
    a `-` begins with `<project>-`; a first label with none is a tenant's name and the
    second label is exactly `<project>-<environment>`, the environment `dev`, `hom` or
    `prd`); and the text is the one record_body
    writes, so no other way of writing the same values
    (spaces, escapes, another order) is ever sent.

    What it does not hold: the domain. The command carries the zone only as an id in
    its URL, never as a name, so this guard cannot tell `demo-dev.example.dev` from
    `demo-dev.sub.example.dev` or from a name of another domain: that the host is one
    label under the owner's domain, or a tenant's name and one label under it, is the
    rule of cloudflare_record-describe's validate() alone (and Cloudflare itself
    refuses a name outside the zone of the URL)."""
    if not isinstance(body, str):
        return "the body is not text"
    try:
        data = json.loads(body, object_pairs_hook=_no_repeated_key, parse_constant=_not_json)
    except (ValueError, TypeError, RecursionError):
        return "the body is not JSON, or has a key twice"
    if not isinstance(data, dict):
        return "the body is not a JSON object"
    for k in data:
        if k not in RECORD_KEYS:
            return "the body has the key %s" % k
    for k in RECORD_KEYS:
        if k not in data:
            return "the body lacks the key %s" % k
    if not isinstance(data["type"], str) or data["type"] != RECORD_TYPE:
        return "the record's type is not %s" % RECORD_TYPE
    name = data["name"]
    if not isinstance(name, str) or not re.fullmatch(HOST_RE, name):
        return "the record's name is not a host"
    if not isinstance(data["content"], str) or data["content"] != RECORD_CONTENT:
        return "the record's content is not %s" % RECORD_CONTENT
    if data["proxied"] is not False:
        return "the record's proxied is not false"
    ttl = data["ttl"]
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl != RECORD_TTL:
        return "the record's ttl is not %d" % RECORD_TTL
    comment = data["comment"]
    if not isinstance(comment, str) or not re.fullmatch(
            re.escape(RECORD_COMMENT_PREFIX) + _PROJECT_NAME, comment):
        return "the record's comment is not %s<project>" % RECORD_COMMENT_PREFIX
    project = comment[len(RECORD_COMMENT_PREFIX):]
    if not host_names_project(name, project):
        return "the record's name is not an address of the project of its comment"
    if body != record_body(name, project):
        return "the body is not written as record_body writes it"
    return None


class _RecordBody(object):
    """One argument that is the body of the one record (record_body_refusal)."""

    name = "<the record of an address>"

    def match(self, arg, env):
        return record_body_refusal(arg) is None


# The arguments of the one Cloudflare write, before its body and its URL.
CURL_POST = ("--disable", "--silent", "--show-error", "--max-time", "30", "--config", "-",
             "--request", "POST", "--header", "Content-Type: application/json", "--data")

# The one create of the DNS provider: of cloudflare_record-add only, and, `curl` being a
# tool of PLUGIN_TOOLS, in the command aleogr-dns-cloudflare only; with the key on its
# standard input, as every `curl`.
WRITE_SHAPES["cloudflare_record-add"] = [
    CURL_POST + (_RecordBody(), _T(_RECORDS_URL_RE, "<the records of a zone>")),
]
WRITE_TOOLS["cloudflare_record-add"] = "curl"


# ---------------------------------------------------------------------------
# The removals (stages 6.1a, 6.1b, 6.1c-1 and 6.1c-2)
#
# Commands that the rules of always_refused refuse for every skill (a `DELETE` of
# `curl`, a `delete` of gcloud, a `remove-iam-policy-binding` of a member that is not
# public) are each a write of one skill, in one exact shape:
#
# - cloudflare_record-remove: `curl` as CURL_GET is written, with `--request DELETE`,
#   and the URL of one record by its id, `.../zones/<zone>/dns_records/<id>` (two ids of
#   32 hexadecimal digits, nothing after); `curl` being a tool of PLUGIN_TOOLS, in the
#   command aleogr-dns-cloudflare only, with the key on its standard input;
# - gcp_address-remove: `gcloud beta run domain-mappings delete --domain=<host>
#   --region=... --project=... --quiet`, the host an address of the project that
#   `--project` names (_address_remove_check);
# - gcp_access-remove: `gcloud iap web remove-iam-policy-binding
#   --resource-type=cloud-run --service=<service> --region=... --project=...
#   --member=user:<person> --role=roles/iap.httpsResourceAccessor --condition=None
#   --quiet`: one person (never a service account, a group, a domain or everyone), that
#   one role, on a service's login. `--condition=None`, as gcp_access-grant writes its
#   add, so the command asks nothing on a policy that holds a conditional binding;
#   `--all` is not in the shape: only the unconditional binding that gcp_access-grant
#   makes is removed;
# - gcp_deploy-remove (stage 6.1b), two shapes: `gcloud run services delete <service>
#   --region=... --project=... --quiet`, the service `<project>-<component>` for the
#   project that `--project` names (_service_remove_check); and `gcloud iam
#   service-accounts delete <project>-<component>@<project id>.iam.gserviceaccount.com
#   --project=<project id> --quiet`, the account's project id being the value of
#   `--project` (_account_remove_check). The component is a name by the rule of
#   component names (component_name_ok), so the CI account `<project>-ci` is never one.
# - gcp-cloud-sql_access-remove (stage 6.1c-1), two shapes: `gcloud projects
#   remove-iam-policy-binding <shared id> --member=serviceAccount:<project>-<component>@
#   <project id>.iam.gserviceaccount.com --role=<roles/cloudsql.client or
#   roles/cloudsql.instanceUser> --condition=None --format=none`, and `gcloud sql users
#   delete <project>-<component>@<project id>.iam --instance=<instance>
#   --project=<shared id> --quiet`: the account (or the user) is `<project>-<component>`
#   with `<project id>` the GCP project of an environment of that `<project>`
#   (_cloud_sql_access_check), so never the CI account, an account of another project
#   or Google's, never `postgres`, and the shared id is not an environment's;
# - gcp-cloud-sql_database-remove (stage 6.1c-1), two shapes: `gcloud sql export sql
#   <instance> gs://<shared id>-aleogr-copies/<database>/<time>.sql.gz
#   --database=<database> --project=<shared id>`, the bucket's prefix the value of
#   `--project` and the object's folder the database (_export_check); and `gcloud sql
#   databases delete <database> --instance=<instance> --project=<shared id> --quiet`,
#   the database `<project>_<environment>` by the rule of names (never `postgres`);
# - gcp-artifact-registry_images-remove (stage 6.1c-1): `gcloud artifacts packages
#   delete <component> --repository=<project> --location=<region> --project=<project
#   id> --quiet`, `<project id>` the GCP project of an environment of `<project>` and the
#   package a component's name (_package_remove_check);
# - github_variables-remove (stage 6.1c-2): `gh api -i -X DELETE
#   repos/<owner>/<repo>/actions/secrets/<name>`, `<name>` one of the eight CI secrets
#   the tooling sets (the four of each environment, ci_secret_names; stage 6.3c) and no
#   other (_secret_remove_check): never a ninth secret, a variable, `gh secret delete` or
#   another path of the repository;
# - gcp_environment-remove (stage 6.1c-2): `gcloud projects delete <project id> --quiet`,
#   `<project id>` the GCP project of a project's environment,
#   `aleogr-<dev|hom|prd>-<project>-<random>` (_project_remove_check): never the shared
#   project's, never an id of another form, never with another flag.
#
# REMOVALS is the whole exception: always_refused(argv, skill) lets a command through
# only when `skill` is a key of it and the command matches one of that skill's shapes in
# full. The same shapes are the skill's only entries of WRITE_SHAPES. What the allowlist
# cannot know is whether the record, the mapping, the service or the account is the
# tooling's: that check is the skill's own code, run in the same command right before
# the write.
#
# To change this table: change the golden commands and the refusals of
# tests/unit/test_writes.py and test_refusals.py, and copy this file over the other
# copies.

# A record's id, as Cloudflare gives it: 32 hexadecimal digits.
RECORD_ID_RE = r"[0-9a-f]{32}"
# The arguments of the one Cloudflare removal, before its URL.
CURL_DELETE = CURL_GET[:-1] + ("DELETE",)


def _address_remove_check(args):
    """The delete of gcp_address-remove: `--project` is the GCP project of a project's
    environment (`aleogr-<environment>-<project>-<random>`) and the host is an address
    of that project by its labels (host_names_project), the project and the
    environment being the ones that id names: the rule of _address_check for the host.
    So a delete in the GCP project of `a` never names an address of the project `a-b`'s
    tenant or of another environment. What this cannot know: the domain, and which
    service the mapping reaches (the skill reads it right before)."""
    project = _after(_ENVIRONMENT_PROJECT_ID, _flag("--project"))(args)
    environment = _after(_ENVIRONMENT_OF_PROJECT_ID, _flag("--project"))(args)
    if project is None or environment is None:
        return "--project is not the GCP project of a project's environment"
    if not host_names_project(_flag_value(args, "--domain") or "", project, environment):
        return "the host is not an address of the project that --project names"
    return None


# The names the rule of component names refuses (project-declare): the jobs of ci.yml,
# the words YAML reads as a value, and (component_name_ok) a name that starts with
# `deploy-`. The same list as project_plan's, pinned by a unit test.
COMPONENT_RESERVED = ("changes", "ci", "true", "false", "null", "yes", "no", "on", "off")


def component_name_ok(name):
    """Whether `name` is a component's name by the rule of component names: 1 to 20 of
    a-z, 0-9 and -, starting with a letter and not ending with -, not a reserved name,
    not starting with `deploy-`."""
    return (isinstance(name, str) and re.fullmatch(_COMPONENT, name) is not None
            and name not in COMPONENT_RESERVED and not name.startswith("deploy-"))


def component_of_service(service, project):
    """The component of `service` when it is `<project>-<component>`, a service's name
    (6 to 30 characters, the length of its account's id) and the component a name by
    the rule of component names; else None."""
    if not isinstance(service, str) or not isinstance(project, str) or not project:
        return None
    if re.fullmatch(_SERVICE, service) is None or not service.startswith(project + "-"):
        return None
    component = service[len(project) + 1:]
    return component if component_name_ok(component) else None


def _service_remove_check(args):
    """The service's delete of gcp_deploy-remove: `--project` is the GCP project of a
    project's environment (`aleogr-<environment>-<project>-<random>`) and the service is
    `<project>-<component>` for that project (component_of_service). So a delete in the
    GCP project of `a` never names a service of the project `a-b`."""
    project = _after(_ENVIRONMENT_PROJECT_ID, _flag("--project"))(args)
    if project is None:
        return "--project is not the GCP project of a project's environment"
    if component_of_service(_arg(3)(args), project) is None:
        return "the service is not <project>-<component> for the project --project names"
    return None


def _account_remove_check(args):
    """The account's delete of gcp_deploy-remove: the account's project id is the value
    of `--project`, that id is the GCP project of a project's environment, and the
    account's name is `<project>-<component>` for that project (component_of_service:
    never the CI account `<project>-ci`)."""
    account = _arg(3)(args) or ""
    pid = _flag_value(args, "--project")
    if pid is None or _account_project(account) != pid:
        return "the account is not of the project --project names"
    project = _after(_ENVIRONMENT_PROJECT_ID, _flag("--project"))(args)
    if project is None:
        return "--project is not the GCP project of a project's environment"
    if component_of_service(account.split("@", 1)[0], project) is None:
        return "the account is not <project>-<component> for the project --project names"
    return None


def _cloud_sql_access_check(getter):
    """A removal of gcp-cloud-sql_access-remove: the account that `getter` gives
    (`<id>@<project id>`, its prefix and suffix taken away) is `<project>-<component>`
    with `<project id>` the GCP project of an environment of that `<project>`
    (component_of_service: never the CI account `<project>-ci`), and the shared project
    (the binding's project, or the user's `--project`) is not a project's environment."""
    def check(args):
        local, _at, pid = (getter(args) or "").partition("@")
        project = _after(_ENVIRONMENT_PROJECT_ID, lambda a: pid)(args)
        if project is None:
            return "the account is not of a project's environment"
        if component_of_service(local, project) is None:
            return "the account is not <project>-<component> for the project of its GCP project"
        shared = args[2] if args[1:2] == ["remove-iam-policy-binding"] else \
            _flag_value(args, "--project")
        if shared is None or re.fullmatch(_ENVIRONMENT_PROJECT_ID, shared):
            return "the shared project is a project's environment"
        return None
    return check


def _member_account(args):
    v = _flag_value(args, "--member") or ""
    m = re.fullmatch(r"serviceAccount:(.*)\.iam\.gserviceaccount\.com", v)
    return m.group(1) if m else None


def _user_account(args):
    v = _arg(3)(args) or ""
    return v[:-len(".iam")] if v.endswith(".iam") else None


def _export_check(args):
    """The copy of gcp-cloud-sql_database-remove: the bucket is the copies bucket of the
    project that `--project` names, and the object is under the folder of the database
    that `--database` names."""
    m = re.fullmatch("gs://(" + _PID + ")" + re.escape(COPIES_BUCKET_SUFFIX) + "/("
                     + _DATABASE + ")/" + _COPY_TIME + r"\.sql\.gz", _arg(4)(args) or "")
    if m is None or m.group(1) != _flag_value(args, "--project"):
        return "the bucket is not the copies bucket of the project --project names"
    if m.group(2) != _flag_value(args, "--database"):
        return "the copy is not under the database --database names"
    return None


def _package_remove_check(args):
    """The delete of gcp-artifact-registry_images-remove: `--project` is the GCP project
    of an environment of the project that `--repository` names, and the package is a
    component's name (component_name_ok)."""
    project = _after(_ENVIRONMENT_PROJECT_ID, _flag("--project"))(args)
    if project is None:
        return "--project is not the GCP project of a project's environment"
    if _flag_value(args, "--repository") != project:
        return "the repository is not the project --project names"
    if not component_name_ok(_arg(3)(args)):
        return "the package is not a component's name"
    return None


# The four Actions secrets the tooling sets in a project's repository for dev
# (project-apply, through github_variables-set kind=secrets): with the four of hom below,
# the only ones github_variables-remove names, reads as its own or deletes.
CI_SECRET_NAMES = ("GCP_PROJECT_ID", "GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT", "GCP_IMAGE_PATH")
# The four of hom (stage 6.3a): their own names, so that dev's keep theirs. Since 6.3c
# a delete accepts them too (_secret_remove_check: the eight names and no other).
_CI_SECRET_NAMES_HOM = ("GCP_HOM_PROJECT_ID", "GCP_HOM_WIF_PROVIDER", "GCP_HOM_CI_ACCOUNT",
                        "GCP_HOM_IMAGE_PATH")


def ci_secret_names(environment):
    """The four Actions secrets the tooling sets for `environment`, in order: dev's are
    CI_SECRET_NAMES, hom's the same words after GCP_HOM_. ValueError for any other."""
    if environment == "dev":
        return CI_SECRET_NAMES
    if environment == "hom":
        return _CI_SECRET_NAMES_HOM
    raise ValueError("no CI secrets for the environment %r" % (environment,))


_SECRET_PATH = "repos/" + _OWNER_RE + "/" + _NAME_RE + "/actions/secrets/"


def _secret_remove_check(args):
    """The delete of github_variables-remove: the path is a repository's Actions secret
    and its last segment is one of the eight names the tooling sets (the four of dev,
    CI_SECRET_NAMES, and the four of hom), written exactly so. Which four a call names is
    the skill's rule (its argument `environment`); this shape accepts the eight."""
    path = _arg(4)(args) or ""
    if re.fullmatch(_SECRET_PATH + "[A-Z][A-Z0-9_]{0,63}", path) is None:
        return "the path is not an Actions secret of a repository"
    if path.rsplit("/", 1)[1] not in CI_SECRET_NAMES + _CI_SECRET_NAMES_HOM:
        return "the secret is not one of the eight the tooling sets"
    return None


def _project_remove_check(args):
    """The delete of gcp_environment-remove: the project is the GCP project of a
    project's environment (`aleogr-<environment>-<project>-<random>`), so never the
    shared project's and never an id of another form."""
    if re.fullmatch(_ENVIRONMENT_PROJECT_ID, _arg(2)(args) or "") is None:
        return "the project is not the GCP project of a project's environment"
    return None


REMOVALS = {
    "cloudflare_record-remove": ("curl", [CURL_DELETE + (
        _T(_RECORDS_URL_RE + "/" + RECORD_ID_RE, "<a record of a zone>"),)]),
    "gcp_address-remove": ("gcloud", [_Shape(
        "beta", "run", "domain-mappings", "delete", DOMAIN_FLAG, REGION_FLAG, PROJECT_FLAG,
        "--quiet", check=_address_remove_check)]),
    "gcp_access-remove": ("gcloud", [(
        "iap", "web", "remove-iam-policy-binding", "--resource-type=cloud-run",
        _F("--service", _SERVICE, "service"), REGION_FLAG, PROJECT_FLAG,
        _F("--member", "user:" + _PERSON, "person"), "--role=roles/iap.httpsResourceAccessor",
        "--condition=None", "--quiet")]),
    "gcp_deploy-remove": ("gcloud", [
        _Shape("run", "services", "delete", SERVICE_ARG, REGION_FLAG, PROJECT_FLAG, "--quiet",
               check=_service_remove_check),
        _Shape("iam", "service-accounts", "delete", SA_ARG, PROJECT_FLAG, "--quiet",
               check=_account_remove_check),
    ]),
    "gcp-cloud-sql_access-remove": ("gcloud", [
        _Shape("projects", "remove-iam-policy-binding", _T(_PID, "<sharedProjectId>"),
               _F("--member", "serviceAccount:" + _SA, "account"),
               _F("--role", r"roles/cloudsql\.client|roles/cloudsql\.instanceUser", "role"),
               "--condition=None", "--format=none",
               check=_cloud_sql_access_check(_member_account)),
        _Shape("sql", "users", "delete", _T(_SA_ID + "@" + _PID + r"\.iam", "<user>"),
               _F("--instance", _INSTANCE, "instance"), PROJECT_FLAG, "--quiet",
               check=_cloud_sql_access_check(_user_account)),
    ]),
    "gcp-cloud-sql_database-remove": ("gcloud", [
        _Shape("sql", "export", "sql", INSTANCE_ARG, COPY_OBJECT_ARG,
               _F("--database", _DATABASE, "database"), PROJECT_FLAG, check=_export_check),
        ("sql", "databases", "delete", _T(_DATABASE, "<database>"),
         _F("--instance", _INSTANCE, "instance"), PROJECT_FLAG, "--quiet"),
    ]),
    "gcp-artifact-registry_images-remove": ("gcloud", [
        _Shape("artifacts", "packages", "delete", _T(_COMPONENT, "<component>"),
               _F("--repository", _PROJECT_NAME, "project"), _F("--location", _REGION, "region"),
               PROJECT_FLAG, "--quiet", check=_package_remove_check),
    ]),
    "github_variables-remove": ("gh", [
        _Shape("api", "-i", "-X", "DELETE",
               _T(_SECRET_PATH + VARIABLE_ARG.re.pattern,
                  "repos/<owner>/<name>/actions/secrets/<NAME>"),
               check=_secret_remove_check),
    ]),
    "gcp_environment-remove": ("gcloud", [
        _Shape("projects", "delete", _T(_PID, "<projectId>"), "--quiet",
               check=_project_remove_check),
    ]),
}
for _skill, (_tool, _shapes) in REMOVALS.items():
    WRITE_SHAPES[_skill] = list(_shapes)
    WRITE_TOOLS[_skill] = _tool
del _skill, _tool, _shapes


def _is_removal(skill, argv):
    """Whether the plain command `argv` is a removal of `skill` (REMOVALS): the skill's
    tool, and one of its shapes matched in full."""
    entry = REMOVALS.get(skill) if isinstance(skill, str) else None
    if entry is None or not argv:
        return False
    tool, shapes = entry
    return _tool_name(argv[0]) == tool and any(
        _match_shape(shape, list(argv[1:]), {}) is None for shape in shapes)


# The key of the DNS provider: what the owner stored, less the newline of the paste.
KEY_RE = re.compile(r"[A-Za-z0-9_-]{20,200}")
KEY_SHOWN = "<key>"


def key_refusal(key):
    """None when `key` is a Hidden whose value is a well-formed key (KEY_RE, in full),
    otherwise the reason, which never shows the value. A module asks it before its first
    `bearer=` call, to answer in its own words for a stored value that is not a key: the
    runners refuse such a key as a refused command (exit 70)."""
    if not isinstance(key, Hidden):
        return "the key is not a hidden value"
    if not KEY_RE.fullmatch(key.value):
        return "the key is not 20 to 200 letters, digits, _ or -"
    return None


def bearer_input(key):
    """The one standard input a command is ever given: one line of a curl configuration,
    the header that carries the key. `key` passed key_refusal, so it holds no quote, no
    backslash, no space and no newline: the line can say nothing else."""
    return ('header = "Authorization: Bearer %s"\n' % key.value).encode("ascii")


def _input_refusal(argv, bearer=None, secret=False):
    """None when the plain command `argv` may run as it is called, with the key `bearer`
    on its standard input (None: stdin closed) and its output hidden (`secret`);
    otherwise the reason, which never shows the key."""
    tool = _tool_name(argv[0]) if argv else ""
    if tool == "curl":
        if secret:
            return "curl is not the read of a secret"
        if bearer is None:
            return "curl without the key on its standard input"
        return key_refusal(bearer)
    if bearer is not None:
        return "a standard input for %s" % tool
    if _secret_access(argv):
        return None if secret else "a secret's value read as plain text"
    if secret:
        return "not the read of a secret"
    return None


def read_use_refusal(argv, plugin=None, bearer=None, secret=False):
    """None when the plain command `argv` is a read of the command `plugin`
    (read_refusal) and may run as it is called (_input_refusal); otherwise the reason.
    Every read runner asks it: run_read, run_read_secret, ctx.read, ctx.read_secret."""
    return read_refusal(argv, plugin) or _input_refusal(argv, bearer, secret)


def _without_key(completed, bearer):
    """`completed` with the key written KEY_SHOWN wherever a command given it printed it
    back: the key is in no text a module is given."""
    if bearer is None or not bearer.value:
        return completed
    code, out, err = completed
    return Completed(code, (out or "").replace(bearer.value, KEY_SHOWN),
                     (err or "").replace(bearer.value, KEY_SHOWN))


def write_refusal(skill, argv, root=None, temp=None, plugin=None, bearer=None):
    """None when `argv` is a write that `skill` may run, otherwise the reason it is not.
    `root` is the plugin's folder (for the shapes that name a file of the plugin);
    `temp` the temporary folder of write_temp_file (system_temp_dir() when None);
    `plugin` the running command (a tool of PLUGIN_TOOLS is refused in any other);
    `bearer` the hidden key the command is given on its standard input (a `curl` shape
    is refused without it, any other tool with it).

    Before anything else, the shapes of GUARDED_WRITES of that skill are looked at: a
    command that is one of them, whole, is a write of that skill, though it holds what
    _gcloud_refused refuses everywhere else (`execute-sql`, an impersonation). For
    every other skill, with no skill, and in any other shape, it is refused below as it
    always was."""
    argv = _plain(argv)
    guarded = GUARDED_WRITES.get(skill) if isinstance(skill, str) else None
    if argv and guarded and _tool_name(argv[0]) == "gcloud":
        for shape in guarded:
            if _match_shape(shape, list(argv[1:]), {}) is None:
                return _input_refusal(argv, bearer)
    why = always_refused(argv, skill)
    if why:
        return why
    tool = _tool_name(argv[0])
    if tool in PLUGIN_TOOLS and plugin not in PLUGIN_TOOLS[tool]:
        return "%s is not a provider command" % tool
    shapes = WRITE_SHAPES.get(skill)
    if not shapes:
        return "%s has no allowed write" % skill
    env = {"root": root, "temp": temp}
    for shape in shapes:
        if _shape_tool(skill, shape) != tool:
            continue
        if _match_shape(shape, argv[1:], env) is None:
            return _input_refusal(argv, bearer)
    return "not on the allowlist of writes of %s" % skill


def is_write_allowed(skill, argv, root=None, temp=None):
    return write_refusal(skill, argv, root, temp) is None


def file_refusal(skill, path, removing=False):
    """None when `skill` may write the file `path` of the current folder (by its name
    only: ctx.write_file also checks where it leads), otherwise the reason. `removing`:
    whether it may remove it (FILE_REMOVES), for ctx.remove_file."""
    if not isinstance(path, str) or not path:
        return "no path"
    if "\0" in path or "\\" in path:
        return "a path with a NUL or a backslash"
    if os.path.isabs(path) or path.startswith("/"):
        return "an absolute path"
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "a path that leaves the folder or has an empty, . or .. part"
    patterns = (FILE_REMOVES if removing else FILE_WRITES).get(skill) or ()
    if not any(re.fullmatch(p, path) for p in patterns):
        return "%s may not %s %s" % (skill, "remove" if removing else "write", path)
    return None


def _inside(folder, path):
    """None when `path` (relative to `folder`) leads, through every link on its way,
    to a place inside `folder`; otherwise the reason."""
    base = os.path.realpath(folder)
    plain = os.path.normpath(os.path.join(base, path))
    target = os.path.realpath(plain)
    if target != base and not target.startswith(base.rstrip(os.sep) + os.sep):
        return "the path leads outside the folder through a link"
    # A link that stays inside the folder is refused too: through it a skill would
    # write a path it does not name (a file under .git, another skill's file).
    if target != plain or os.path.islink(plain):
        return "the path passes through a link"
    return None


# ---------------------------------------------------------------------------
# Running provider commands


class Completed(tuple):
    """(code, out, err) of a command: unpack it, or use .code, .out and .err."""

    def __new__(cls, code, out, err):
        return tuple.__new__(cls, (code, out, err))

    @property
    def code(self):
        return self[0]

    @property
    def out(self):
        return self[1]

    @property
    def err(self):
        return self[2]

    @property
    def ok(self):
        return self[0] == 0

    @property
    def text(self):
        """stdout and stderr together, for matching an error's words."""
        return (self[1] or "") + "\n" + (self[2] or "")


# Stage 6.2a: the answer of a SQL read (`gcloud sql instances execute-sql
# --format=json`). The exit code is not the answer: a statement PostgreSQL refuses
# exits 0 with a `status` and no `results`, and one that did nothing exits 0 with a
# warning among `messages`. And Google's text is never printed: a refused impersonation
# names the address of the account that ran the command. So sql_answer is the one
# reader of such an answer, and gives a module rows or one of these words, for which
# the module says its own sentence.
SQL_WHYS = (
    "administrator",  # the impersonation was refused (the binding is new, or missing)
    "data api",  # the Data API is off in the instance
    "stopped",  # the instance is not running
    "user",  # the administrator is not a database user of the instance
    "database",  # the database does not exist
    "refused",  # the administrator may not connect to the database
    "statement",  # PostgreSQL refused the statement, or it did not answer as it should
    "unreadable",  # anything else
)
# What fails before a statement runs: exit not 0, one `ERROR:` line and no JSON.
_SQL_FAILURES = (
    (re.compile(r"Failed to impersonate"), "administrator"),
    (re.compile(r"doesn't allow using ExecuteSql"), "data api"),
    (re.compile(r"not in an appropriate state"), "stopped"),
    (re.compile(r"password authentication failed"), "user"),
    (re.compile(r"pq: database .* does not exist"), "database"),
    (re.compile(r"permission denied for database"), "refused"),
)


def _sql_rows(entry):
    """The rows of the one entry of `results`, as a list of {column name: text}, or
    None when a row's values do not match the columns."""
    columns = entry["columns"]
    if not isinstance(columns, list):
        return None
    names = [c.get("name") if isinstance(c, dict) else None for c in columns]
    if any(not isinstance(n, str) for n in names) or len(set(names)) != len(names):
        return None
    rows = entry.get("rows", [])
    if not isinstance(rows, list):
        return None
    out = []
    for row in rows:
        values = row.get("values") if isinstance(row, dict) else None
        if not isinstance(values, list) or len(values) != len(names):
            return None
        texts = [v.get("value") if isinstance(v, dict) else None for v in values]
        if any(not isinstance(t, str) for t in texts):
            return None
        out.append(dict(zip(names, texts)))
    return out


def sql_answer(completed):
    """Read the answer of a SQL read (the Completed of sql_read_command's command):
    `(rows, None)`, or `(None, why)` with `why` one of SQL_WHYS.

    `rows` is a list of {column name: text}, one per row of the one result (every value
    is text, as the Data API gives it); a read that returned no row gives `[]`.

    A command that failed is told by the words of its error, never by rows it may have
    printed. One that exited 0 is read from the JSON of its standard output alone (the
    impersonation's warning is on the error output): a `status`, a message that is not
    `INFO`, no `results`, not exactly one entry in it, an entry with a `status` of its
    own or a `partialResult` that is set (rows cut short), or an entry without `columns`
    (a write's empty entry) is `statement`. Nothing of what the command printed is
    returned but the rows of a read that worked."""
    code, out, err = completed[0], completed[1] or "", completed[2] or ""
    if code != 0:
        text = out + "\n" + err
        for pattern, why in _SQL_FAILURES:
            if pattern.search(text):
                return None, why
        return None, "unreadable"
    try:
        doc = json.loads(out)
    except ValueError:
        return None, "unreadable"
    if not isinstance(doc, dict):
        return None, "unreadable"
    if "status" in doc:
        return None, "statement"
    messages = doc.get("messages", [])
    if not isinstance(messages, list):
        return None, "unreadable"
    if any(not isinstance(m, dict) or m.get("severity") != "INFO" for m in messages):
        return None, "statement"
    if "results" not in doc:
        return None, "statement"
    results = doc["results"]
    if not isinstance(results, list):
        return None, "unreadable"
    if len(results) != 1:
        return None, "statement"
    entry = results[0]
    if not isinstance(entry, dict):
        return None, "unreadable"
    if "status" in entry or entry.get("partialResult"):
        return None, "statement"
    if "columns" not in entry:
        return None, "statement"
    rows = _sql_rows(entry)
    if rows is None:
        return None, "unreadable"
    return rows, None


def sql_done(completed):
    """Read the answer of a SQL write (the Completed of sql_write_command's command):
    `(True, None)` when the statement ran, or `(False, why)` with `why` one of SQL_WHYS.

    A command that failed is told by the words of its error, as by sql_answer. One that
    exited 0 is done only when its standard output (the impersonation's warning is on
    the error output) is JSON with no `status`, every message `INFO` (a `GRANT` that
    granted nothing says so in a `WARNING`), and exactly one entry in `results`, that
    entry with no `rows` and no `status` of its own (a write's empty entry `{}`);
    anything else that exited 0 is `statement`. Nothing of what the command printed is
    returned. Whether the grant is there is the read's after it, not this answer's."""
    code, out, err = completed[0], completed[1] or "", completed[2] or ""
    if code != 0:
        text = out + "\n" + err
        for pattern, why in _SQL_FAILURES:
            if pattern.search(text):
                return False, why
        return False, "unreadable"
    try:
        doc = json.loads(out)
    except ValueError:
        return False, "statement"
    if not isinstance(doc, dict) or "status" in doc:
        return False, "statement"
    messages = doc.get("messages", [])
    if not isinstance(messages, list) or any(
            not isinstance(m, dict) or m.get("severity") != "INFO" for m in messages):
        return False, "statement"
    results = doc.get("results")
    if not isinstance(results, list) or len(results) != 1:
        return False, "statement"
    entry = results[0]
    if not isinstance(entry, dict) or "rows" in entry or "status" in entry:
        return False, "statement"
    return True, None


class Hidden(object):
    """An argument whose value is never shown: the command runs with `value`, and its
    `+ ` line (and any message that shows the command) has `shown` in its place,
    unquoted. `str()` and `repr()` give `shown` too, so a value cannot slip out by a
    print or a traceback.

        ctx.write(["gh", "variable", "set", name, "--repo", repo, "--body", Hidden(value)])
        # + gh variable set NAME --repo o/r --body <value>
    """

    __slots__ = ("value", "shown")

    def __init__(self, value, shown="<value>"):
        self.value = str(value)
        self.shown = shown

    def __str__(self):
        return self.shown

    __repr__ = __str__

    # Never in a serialised form: pickle, copyreg and anything built on them would
    # write the value out. A copy stays a Hidden (the copy module asks these two first).

    def __reduce__(self):
        raise TypeError("a hidden value cannot be serialised")

    def __reduce_ex__(self, protocol):
        raise TypeError("a hidden value cannot be serialised")

    def __getstate__(self):
        raise TypeError("a hidden value cannot be serialised")

    def __copy__(self):
        return Hidden(self.value, self.shown)

    def __deepcopy__(self, memo):
        return Hidden(self.value, self.shown)


def _plain(argv):
    """The arguments as they run: a Hidden one is its value."""
    return [a.value if isinstance(a, Hidden) else str(a) for a in argv]


def show_command(argv):
    """The command as its `+ ` line shows it: shell-quoted, a Hidden argument as its
    `shown` text."""
    return " ".join(a.shown if isinstance(a, Hidden) else shlex.quote(str(a)) for a in argv)


# The environment variables `curl` is never given. `--disable` stops its configuration
# file only; these would still change what the call that carries the key trusts or
# writes: SSLKEYLOGFILE makes it write the session's TLS keys to a file, CURL_HOME names
# another folder for its files, CURL_CA_BUNDLE, SSL_CERT_FILE and SSL_CERT_DIR replace
# the certificate authorities it trusts (whoever sets them can read the key in transit).
# The proxy variables (HTTPS_PROXY, ALL_PROXY, NO_PROXY, ...) are kept: Cloud Shell and
# a cloud session may reach the internet only through theirs. A proxy that re-signs TLS
# with an authority of its own, given by one of the variables removed here, is refused
# by curl: the read fails closed and the key is not sent.
CURL_ENV_REMOVED = ("SSLKEYLOGFILE", "CURL_HOME", "CURL_CA_BUNDLE", "SSL_CERT_FILE",
                    "SSL_CERT_DIR")


def curl_environment(environ=None):
    """The environment `curl` runs with: `environ` (os.environ when None) without the
    variables of CURL_ENV_REMOVED, whatever their letter case."""
    env = dict(os.environ if environ is None else environ)
    for name in list(env):
        if name.upper() in CURL_ENV_REMOVED:
            del env[name]
    return env


def _bounded(timeout):
    """(the timeout to run a command with, whether it is the run's deadline)."""
    limit = remaining_seconds()
    if timeout is None or timeout >= limit:
        return limit, True
    return timeout, False


def _run_process(argv, timeout, cwd=None, env=None, stderr=subprocess.PIPE, stdin=None):
    """Run argv (plain strings) with stdin closed (or, given `stdin`, those bytes and
    then its end) and stdout (and stderr, unless given) captured, in a process group of
    its own; when `timeout` passes, kill the group (the command and every process it
    started) and raise subprocess.TimeoutExpired.
    Returns (code, stdout bytes, stderr bytes or None)."""
    kw = {}
    if os.name == "posix":
        kw["start_new_session"] = True
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=stderr, cwd=cwd, env=env, **kw)
    try:
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(p.pid, signal.SIGKILL)
            else:
                p.kill()
        except OSError:
            pass
        try:
            p.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise
    except BaseException:
        p.kill()
        p.wait()
        raise
    return p.returncode, out, err


def _run(given, timeout, cwd, env, stream, bearer=None, secret=False):
    """run() and run_secret(): (Completed, the hidden output or None)."""
    shown = show_command(given)
    argv = _plain(given)
    if bearer is not None or secret:
        why = _input_refusal(argv, bearer, secret)
        if why:
            raise ReadRefused(given, why)
    stream = stream or sys.stderr
    stream.write("+ %s\n" % shown)
    stream.flush()
    timeout, deadline = _bounded(timeout)
    stdin = None if bearer is None else bearer_input(bearer)
    if argv and _tool_name(argv[0]) == "curl":
        env = curl_environment(env)
    timed_out = False
    try:
        code, out, err = _run_process(argv, timeout, cwd=cwd, env=env, stdin=stdin)
    except FileNotFoundError:
        return Completed(127, "", "%s: command not found\n" % argv[0]), None
    except PermissionError:
        return Completed(126, "", "%s: permission denied\n" % argv[0]), None
    except subprocess.TimeoutExpired:
        # Raised below, outside this handler: the exception of the time limit then
        # carries nothing of the process (its arguments as they ran, what it printed).
        timed_out = True
    if timed_out:
        if deadline:
            raise TimeLimit(shown)
        return Completed(124, "", "%s: timed out\n" % argv[0]), None
    out, err = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    if secret:
        if code != 0:
            # What it printed on stdout is dropped; its error text is the provider's.
            return Completed(code, "", err), None
        if out.endswith("\n"):
            out = out[:-1]
        if out.endswith("\r"):
            out = out[:-1]
        return Completed(0, "", ""), Hidden(out, KEY_SHOWN)
    return _without_key(Completed(code, out, err), bearer), None


def run(argv, timeout=None, cwd=None, env=None, stream=None, bearer=None):
    """Show `argv` on stderr (`+ <command>`), then run it and return Completed.

    Nothing of the command's output is printed. stdin is closed. A command that is
    not found returns exit 127 with empty output, as a shell does. An argument given
    as Hidden runs with its value and is shown as `<value>`.

    With `bearer` (the hidden key, for `curl` only: ReadRefused for any other tool, or
    for a key that is not well formed, before anything runs or is shown), the command's
    stdin is instead exactly the one line of bearer_input, and the key is written
    `<key>` in the output returned, should the command print it back.

    The command runs at most until the run's deadline (remaining_seconds(), at least 1
    second): when it is reached the command and what it started are killed and
    TimeLimit is raised (with the shown command). A shorter `timeout`, given by the
    caller, ends as exit 124 instead.
    """
    return _run(argv, timeout, cwd, env, stream, bearer=bearer)[0]


def run_secret(argv, timeout=None, cwd=None, env=None, stream=None):
    """run() for the one kind of command whose output is a secret's value
    (_secret_access; ReadRefused for any other): shown and bounded as run() is, and its
    stdout is never kept as text. Returns (Completed, Hidden or None): on exit 0,
    Completed(0, "", "") and the output, less its final newline, as a Hidden shown
    `<key>`; otherwise Completed(code, "", <its stderr>) and None."""
    return _run(argv, timeout, cwd, env, stream, secret=True)


def run_read(argv, timeout=None, cwd=None, env=None, stream=None, plugin=None, bearer=None):
    """The read-only runner: refuses (ReadRefused, before anything runs or is shown)
    a command that is not on the allowlist of reads of the command `plugin`, or that may
    not run as it is called (read_use_refusal), otherwise run()."""
    why = read_use_refusal(_plain(argv), plugin, bearer)
    if why:
        raise ReadRefused(argv, why)
    return run(argv, timeout=timeout, cwd=cwd, env=env, stream=stream, bearer=bearer)


def run_read_secret(argv, timeout=None, cwd=None, env=None, stream=None, plugin=None):
    """The read-only runner of a secret's value: refuses (ReadRefused) anything but a
    read of a secret on the allowlist of the command `plugin`, otherwise run_secret()."""
    why = read_use_refusal(_plain(argv), plugin, None, secret=True)
    if why:
        raise ReadRefused(argv, why)
    return run_secret(argv, timeout=timeout, cwd=cwd, env=env, stream=stream)


def run_write(skill, argv, root=None, timeout=None, cwd=None, env=None, stream=None,
              plugin=None, bearer=None):
    """The writing runner: refuses (WriteRefused, before anything runs or is shown) a
    command that is not on the allowlist of writes of `skill`, otherwise run(). The
    module reaches it as ctx.write, which also refuses it outside `mode=apply`."""
    why = write_refusal(skill, argv, root=root, plugin=plugin, bearer=bearer)
    if why:
        raise WriteRefused(show_command(argv), why)
    return run(argv, timeout=timeout, cwd=cwd, env=env, stream=stream, bearer=bearer)


# ---------------------------------------------------------------------------
# Files of the current folder


def _checked_path(skill, path, folder=None, removing=False):
    """Raise WriteRefused unless `skill` may write (or remove) `path`, relative to the
    current folder (or `folder`), and the path leads inside it through every link."""
    why = file_refusal(skill, path, removing)
    if why is None:
        why = _inside(folder or os.getcwd(), path)
    if why:
        raise WriteRefused("%s %s" % ("remove" if removing else "write", path), why)


def write_file(skill, path, content, stream=None, folder=None):
    """Write the file `path` of the current folder: `content` (str, written as UTF-8,
    or bytes) exactly, with no line ending changed, creating its parent folders.

    Prints `+ write <path>` on stderr first. Raises WriteRefused, before printing or
    writing, for a path `skill` may not write (FILE_WRITES), an absolute path, a path
    with a `..` (or `.`, or empty) part, or one that leads outside the folder through a
    link. Returns True when written, False when the system refused (the module's
    sentence for a write that fails then applies; a part may have been created).
    """
    _checked_path(skill, path, folder)
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    stream = stream or sys.stderr
    stream.write("+ write %s\n" % path)
    stream.flush()
    full = os.path.join(folder or os.getcwd(), path)
    try:
        parent = os.path.dirname(full)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(full, "wb") as f:
            f.write(data)
    except OSError:
        return False
    return True


def remove_file(skill, path, stream=None, folder=None):
    """Remove the file `path` of the current folder (or `folder`).

    Prints `+ remove <path>` on stderr first. Raises WriteRefused, before printing or
    removing, for a path `skill` may not remove (FILE_REMOVES), an absolute path, a path
    with a `..` (or `.`, or empty) part, one that leads outside the folder or passes
    through a link (the file itself being a link included), and one that is not a
    regular file (a folder, a missing path). Returns True when removed, False when the
    system refused."""
    _checked_path(skill, path, folder, removing=True)
    full = os.path.join(folder or os.getcwd(), path)
    if not os.path.isfile(full) or os.path.islink(full):
        raise WriteRefused("remove %s" % path, "the path is not a file")
    stream = stream or sys.stderr
    stream.write("+ remove %s\n" % path)
    stream.flush()
    try:
        os.remove(full)
    except OSError:
        return False
    return True


# Files a skill writes for one run in its process's private folder of the system's
# temporary folder (private_temp_dir), never in the working folder (names matched in
# full): the cleanup policy for a `keep` other than 5.
TEMP_FILE_WRITES = {
    "gcp-artifact-registry_cleanup-configure": [
        r"aleogr-cleanup-policy-keep-(?:[1-9]|[1-4][0-9]|50)\.json"],
}


def system_temp_dir():
    """The system's temporary folder as the skills name it: `/tmp` on Linux and macOS,
    the folder of the `TEMP` environment variable on Windows (what `$env:TEMP` or
    `echo %TEMP%` prints), with no command run."""
    if os.name == "nt":
        return os.environ.get("TEMP") or tempfile.gettempdir()
    return "/tmp"


_private_dirs = {}  # the real path of a temporary folder -> this process's private folder


def _remove_private_dirs():
    for d in list(_private_dirs.values()):
        if d:
            shutil.rmtree(d, ignore_errors=True)
    _private_dirs.clear()


atexit.register(_remove_private_dirs)


def private_temp_dir(folder=None):
    """This process's private folder in the system's temporary folder (or `folder`):
    made once, on first use, by tempfile.mkdtemp (prefix `aleogr-`, mode 0700, a name
    no one can know before), and removed with what it holds when the process ends.
    None when it cannot be made. Its path is not fixed, so no file or link left by
    someone else can be at a name inside it."""
    top = folder or system_temp_dir()
    key = os.path.realpath(top)
    if key not in _private_dirs or not os.path.isdir(_private_dirs[key]):
        try:
            _private_dirs[key] = tempfile.mkdtemp(prefix=PRIVATE_TEMP_PREFIX, dir=top)
        except OSError:
            return None
    return _private_dirs[key]


def temp_file_path(name, folder=None):
    """The path write_temp_file writes `name` at: inside private_temp_dir() (made now
    when it was not), or None when that folder cannot be made."""
    d = private_temp_dir(folder)
    return os.path.join(d, name) if d else None


def write_temp_file(skill, name, content, stream=None, folder=None):
    """Write the file `name` in this process's private folder of the system's temporary
    folder (or of `folder`; private_temp_dir): `content` (str as UTF-8, or bytes)
    exactly. Returns its path, or None when the system refused.

    Prints `+ write <path>` on stderr first. Raises WriteRefused, before printing, for
    a name `skill` may not write (TEMP_FILE_WRITES) or a name with a folder in it. The
    file is created new, mode 0600 (O_CREAT|O_EXCL|O_NOFOLLOW): a file or a link
    already at that name is never written through, so None. It is removed with the
    private folder when the process ends."""
    patterns = TEMP_FILE_WRITES.get(skill) or ()
    if not isinstance(name, str) or os.path.basename(name) != name or "\\" in name \
            or not any(re.fullmatch(p, name) for p in patterns):
        raise WriteRefused("write %s" % name, "%s may not write %s in the temporary folder"
                           % (skill, name))
    path = temp_file_path(name, folder)
    if path is None:
        return None
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    stream = stream or sys.stderr
    stream.write("+ write %s\n" % path)
    stream.flush()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except OSError:
        return None
    return path


def json_from_base64(text):
    """The JSON value that `text` (base64, as `gcloud ... describe` prints a body)
    encodes, or None when it is not base64 of UTF-8 JSON. Spaces and line breaks
    around it do not count."""
    import base64
    import binascii
    if not isinstance(text, str):
        return None
    try:
        raw = base64.b64decode("".join(text.split()), validate=True)
        return json.loads(raw.decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None


def base64_of_file(path):
    """The base64 text of a file's bytes (the stop body of a file of the plugin, as a
    job's describe prints it), or None when it cannot be read."""
    import base64
    try:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    except OSError:
        return None


# ALEOGR_TEST_RANDOM: a test aid of the harness (a scenario's file `random`), honoured
# only when FAKE_LOG is set too (the harness's fake commands are in use): a value of
# exactly the length asked, every character of the alphabet asked, is the `<random>`
# itself (the suffix of a new project id, so that a scenario can pin it). Any other value
# is ignored, so the run's id and a temporary file's name, of other lengths, stay random.
TEST_RANDOM_ENV = "ALEOGR_TEST_RANDOM"


def random_name_part(length=4, alphabet="abcdefghijklmnopqrstuvwxyz0123456789",
                     environ=None):
    """`length` random characters of `alphabet` (the `<random>` of a project id or a
    branch), drawn by the system's random source: no command is run, so no `+` line.
    Under the harness only, the test aid ALEOGR_TEST_RANDOM (os.environ when `environ`
    is None)."""
    env = os.environ if environ is None else environ
    fixed = env.get(TEST_RANDOM_ENV)
    if env.get("FAKE_LOG") and isinstance(fixed, str) and len(fixed) == length \
            and all(ch in alphabet for ch in fixed):
        return fixed
    import random
    r = random.SystemRandom()
    return "".join(r.choice(alphabet) for _ in range(length))


class Backup(object):
    """Copies of files of the current folder, kept in a new temporary folder, to put
    back byte for byte (mode and times kept, as `cp -p`): what a skill would do with
    `mktemp -d`, `cp -p`, `rm -f` and `rm -rf`, with no shell command.

    - `ok`: False when the folder could not be made or a file that exists could not be
      copied (then nothing is kept and `dir` is None).
    - `dir`: the temporary folder (`<backup>` of a sentence).
    - `existed(path)`: whether the file existed when it was copied.
    - `restore()`: puts every file back from its copy, and removes each one that did
      not exist (as `rm -f`). True when every one is back, False otherwise (the copies
      are then kept in `dir`).
    - `discard()`: removes the temporary folder (as `rm -rf`); its result decides
      nothing.

    Every path is checked as ctx.write_file checks it, before anything is copied.
    `record` (a list, given by ctx.backup) gets `restore <paths>` when restore() runs.
    """

    def __init__(self, skill, paths, stream=None, folder=None, record=None):
        self.skill = skill
        self.record = record  # a list: what restore() wrote is added to it
        self.paths = list(paths)
        self.stream = stream or sys.stderr
        self.folder = folder or os.getcwd()
        self.dir = None
        self.ok = False
        self._existed = {}
        names = [os.path.basename(p) for p in self.paths]
        if len(set(names)) != len(names):
            raise WriteRefused("backup " + " ".join(self.paths), "two files of one name")
        for p in self.paths:
            _checked_path(skill, p, self.folder)
        self._say("backup", self.paths)
        try:
            self.dir = tempfile.mkdtemp(prefix="aleogr-backup-")
        except OSError:
            return
        for p in self.paths:
            src = os.path.join(self.folder, p)
            try:
                shutil.copy2(src, os.path.join(self.dir, os.path.basename(p)))
                self._existed[p] = True
            except FileNotFoundError:
                self._existed[p] = False
            except OSError:
                shutil.rmtree(self.dir, ignore_errors=True)
                self.dir = None
                return
        self.ok = True

    def _say(self, verb, paths):
        self.stream.write("+ %s %s\n" % (verb, " ".join(shlex.quote(p) for p in paths)))
        self.stream.flush()

    def existed(self, path):
        return self._existed.get(path, False)

    def restore(self):
        if not self.ok:
            return False
        for p in self.paths:
            _checked_path(self.skill, p, self.folder)
        self._say("restore", self.paths)
        if self.record is not None:
            self.record.append("restore " + " ".join(self.paths))
        done = True
        for p in self.paths:
            full = os.path.join(self.folder, p)
            try:
                if self._existed[p]:
                    copy = os.path.join(self.dir, os.path.basename(p))
                    shutil.copyfile(copy, full)  # refuses a folder where the file goes
                    shutil.copystat(copy, full)
                elif os.path.lexists(full):
                    os.remove(full)
            except OSError:
                done = False
        return done

    def discard(self):
        if self.dir:
            self.stream.write("+ remove %s\n" % shlex.quote(self.dir))
            self.stream.flush()
            shutil.rmtree(self.dir, ignore_errors=True)
            self.dir = None


# ---------------------------------------------------------------------------
# The clock of a run, and its waits: `sleep 30`, within eight minutes of waiting and
# seven minutes of the run
#
# A command runs under its shell's Bash tool timeout of ten minutes (600000 ms): a run
# killed there prints nothing. So the run keeps its own clock, started by the
# dispatcher (start_clock): a wait is allowed only while it ends within
# WAIT_CLOCK_LIMIT seconds of the run (and within the count budget below), and every
# provider command is bounded by RUN_DEADLINE (run: TimeLimit), which leaves the
# dispatcher the time to print the result of an aborted run.

WAIT_CLOCK_LIMIT = 420  # seven minutes: no wait ends later in a run
RUN_DEADLINE = 570  # nine and a half minutes: no provider command runs later in a run
STEP_LIMIT = 240  # four minutes: an orchestrator begins no new step later (step_allowed)
# What a caller keeps for itself after the deadline it passes to a command it calls: the
# called command ends by then, and the caller still has the time to print its answer.
CALL_MARGIN = 30
# The environment of a command:
# - ALEOGR_RUN_ENDS: set by call_plugin for the command it calls, the caller's deadline
#   (less CALL_MARGIN) as an absolute wall-clock time (seconds since the epoch). The
#   called command's deadline, wait limit and step limit become the smaller of its own
#   and what is left of it (clock_limits).
# - ALEOGR_STEP_LIMIT and ALEOGR_WAIT_CLOCK_LIMIT: test aids that can only shorten a
#   run, an integer of seconds from 1 to STEP_LIMIT (WAIT_CLOCK_LIMIT); anything else,
#   a larger number included, is ignored.
# - ALEOGR_TEST_SLEEP_CLOCK=1: a test aid of the harness, honoured only when FAKE_LOG is
#   set too (the harness's fake commands are in use): each `sleep <n>` line that the fake
#   `sleep` logs in FAKE_LOG during the run moves the run's clock by <n> seconds. It only
#   adds to the clock, so it can only shorten a run.
RUN_ENDS_ENV = "ALEOGR_RUN_ENDS"
STEP_LIMIT_ENV = "ALEOGR_STEP_LIMIT"
WAIT_CLOCK_LIMIT_ENV = "ALEOGR_WAIT_CLOCK_LIMIT"
TEST_SLEEP_CLOCK_ENV = "ALEOGR_TEST_SLEEP_CLOCK"
_clock = {"now": time.monotonic, "wall": time.time, "start": None, "limits": None,
          "sleep_log": None, "sleep_base": 0}


def _lowering(value, ceiling):
    """The integer `value` (a string of digits) when it is from 1 to `ceiling`, else
    `ceiling`: an environment variable that may only lower a limit."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value):
        n = int(value)
        if 1 <= n <= ceiling:
            return n
    return ceiling


def clock_limits(environ, wall_now):
    """The limits of a run started now (`wall_now`, seconds since the epoch) with the
    environment `environ`: {"deadline", "wait", "step"}, in seconds of the run.

    Each is the module's own (RUN_DEADLINE, WAIT_CLOCK_LIMIT, STEP_LIMIT), lowered by
    ALEOGR_WAIT_CLOCK_LIMIT and ALEOGR_STEP_LIMIT and by what is left of a caller's
    ALEOGR_RUN_ENDS: the deadline is then what is left, and the wait and step limits
    keep the distance they have to the deadline at the top of a run (150 and 330 seconds
    before it), never below 0. A value that is not a number is ignored; none of them can
    raise a limit."""
    deadline, wait, step = float(RUN_DEADLINE), float(WAIT_CLOCK_LIMIT), float(STEP_LIMIT)
    ends = environ.get(RUN_ENDS_ENV)
    if isinstance(ends, str) and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", ends):
        left = max(0.0, float(ends) - wall_now)
        if left < deadline:
            deadline = left
            wait = min(wait, max(0.0, left - (RUN_DEADLINE - WAIT_CLOCK_LIMIT)))
            step = min(step, max(0.0, left - (RUN_DEADLINE - STEP_LIMIT)))
    wait = min(wait, float(_lowering(environ.get(WAIT_CLOCK_LIMIT_ENV), WAIT_CLOCK_LIMIT)))
    step = min(step, float(_lowering(environ.get(STEP_LIMIT_ENV), STEP_LIMIT)))
    return {"deadline": deadline, "wait": wait, "step": step}


_SLEEP_LINE = re.compile(r"sleep ([0-9]{1,6})")


def _slept(log):
    """The seconds of the `sleep <n>` lines of the fake commands' log (0 when unread)."""
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            return sum(int(m.group(1)) for m in (_SLEEP_LINE.fullmatch(line.rstrip("\n"))
                                                  for line in f) if m)
    except OSError:
        return 0


def start_clock(environ=None):
    """The dispatcher's start of the run: the clock counts from now, with the limits of
    clock_limits (os.environ when `environ` is None) and, under the harness only, the
    test aid ALEOGR_TEST_SLEEP_CLOCK."""
    env = os.environ if environ is None else environ
    _clock["start"] = _clock["now"]()
    _clock["limits"] = clock_limits(env, _clock["wall"]())
    log = env.get("FAKE_LOG") if env.get(TEST_SLEEP_CLOCK_ENV) == "1" else None
    _clock["sleep_log"] = log or None
    _clock["sleep_base"] = _slept(log) if log else 0


def set_clock(now=None, start=None, wall=None):
    """For the unit tests only: the time function (time.monotonic when None), the
    start of the run (None: the clock is not started and counts 0) and the wall clock
    (time.time when None). The limits are the module's own and no test aid is on."""
    _clock["now"] = now or time.monotonic
    _clock["wall"] = wall or time.time
    _clock["start"] = start
    _clock["limits"] = None
    _clock["sleep_log"] = None
    _clock["sleep_base"] = 0


def _limit(name, default):
    limits = _clock["limits"]
    return default if limits is None else limits[name]


def run_deadline():
    """This run's deadline in seconds of the run: RUN_DEADLINE, or less (clock_limits)."""
    return _limit("deadline", RUN_DEADLINE)


def wait_clock_limit():
    """No wait ends later than this, in seconds of the run: WAIT_CLOCK_LIMIT, or less."""
    return _limit("wait", WAIT_CLOCK_LIMIT)


def step_limit():
    """No step begins later than this, in seconds of the run: STEP_LIMIT, or less."""
    return _limit("step", STEP_LIMIT)


def elapsed_seconds():
    """The seconds since the dispatcher started the run (0 before it did), with the
    seconds of the fake waits when the test aid ALEOGR_TEST_SLEEP_CLOCK is on."""
    if _clock["start"] is None:
        return 0.0
    seconds = max(0.0, _clock["now"]() - _clock["start"])
    if _clock["sleep_log"]:
        seconds += max(0, _slept(_clock["sleep_log"]) - _clock["sleep_base"])
    return seconds


def remaining_seconds():
    """The time a provider command may still run: up to the run's deadline, at least 1."""
    return max(1, run_deadline() - elapsed_seconds())


def step_allowed():
    """True while the run's clock has not passed the step limit (four minutes, or
    less): an orchestrator checks it before each step and, once it is False, ends the
    command with `continue` (ctx.continue_run) instead of beginning the step. Through
    ctx.step_allowed, the first step of a command is never held by it."""
    return elapsed_seconds() <= step_limit()


WAIT_SECONDS = 30
WAIT_BUDGET_SECONDS = 8 * 60
WAIT_BUDGET_SENTENCE = ("This run reached its limit of eight minutes of waiting, so it "
                        "stopped here; run it again with the same arguments: it goes on "
                        "from where this run stopped.")
WAIT_BUDGET_HOW = ("run {skill} again with the same arguments: it goes on from where "
                   "this run stopped")
_waited = [0]


def wait_budget_item(skill):
    """The fixed `pending` item of a run that ended on the wait budget."""
    return {"item": "run again", "reason": "manual",
            "how": WAIT_BUDGET_HOW.format(skill=skill)}


def waited_seconds():
    """The seconds of waiting this process has counted (30 per wait run)."""
    return _waited[0]


def reset_wait_budget():
    """For the unit tests only: start the count of waits again."""
    _waited[0] = 0


def wait_allowed():
    """True when one more wait of WAIT_SECONDS stays within the budget: the count of
    waits (sixteen of thirty seconds) and the clock (the wait ends within
    WAIT_CLOCK_LIMIT seconds of the run). With a wait that returns at once (the fake
    `sleep` of the tests) the count decides; with real waits and slow commands, the
    clock does."""
    return _waited[0] + WAIT_SECONDS <= WAIT_BUDGET_SECONDS and wait_clock_allows()


def wait_clock_allows():
    """True when one more wait of WAIT_SECONDS ends within the run's wait limit
    (wait_clock_limit): the only limit of an uncounted wait (ctx.wait(counted=False))."""
    return elapsed_seconds() + WAIT_SECONDS <= wait_clock_limit()


# ---------------------------------------------------------------------------
# Calling another plugin's command

NOT_FOUND_SENTENCE = ("The command {command} was not found: install the plugin {command} "
                      "of the aleogr marketplace (/plugin install {command}@aleogr), then "
                      "run this again.")
NOT_CONVERTED_SENTENCE = "The command {command} cannot run {skill} yet: update the plugin {command}."
NO_RESULT_SENTENCE = "The command {command} gave no result for {skill}."
VERSION_SENTENCE = ("The plugin {callee} is not the same version as the plugin {caller}: "
                    "update the plugins (/plugin marketplace update aleogr), start Claude Code "
                    "again, and run this again.")
VERSION_COST = {"fixed": False, "notes": "the plugins are not the same version"}

# The suite: every plugin's command holds a copy of this file, and the copies of one
# release are byte-identical. `<command> --suite` prints the first SUITE_LENGTH hex
# characters of the SHA-256 of its own copy (suite_digest); call_plugin asks it of a
# command before its first call to that command in this process (once per command) and
# compares it with its own: another answer means the two plugins are not of the same
# release (an older command found first on PATH), and nothing is run on that command.
SUITE_LENGTH = 12
SUITE_TIMEOUT = 10  # seconds: the probe starts a command that only prints a line
_SUITE_ANSWER = re.compile(r"[0-9a-f]{%d}\n?" % SUITE_LENGTH)
_suite = {"own": None, "checked": {}, "plugin": None}


def suite_digest():
    """The first SUITE_LENGTH hex characters of the SHA-256 of this file's bytes."""
    if _suite["own"] is None:
        import hashlib
        with open(os.path.abspath(__file__), "rb") as f:
            _suite["own"] = hashlib.sha256(f.read()).hexdigest()[:SUITE_LENGTH]
    return _suite["own"]


def reset_suite_checks():
    """For the unit tests only: forget which commands were asked for their suite."""
    _suite["checked"].clear()


class PluginVersion(Exception):
    """A called command is not of this command's suite (call_plugin's callError
    `version`): ctx.call raises it, and the run ends `failed` with its one sentence
    (version_result), running nothing further."""

    def __init__(self, result):
        Exception.__init__(self, "plugin version")
        self.result = result
        lines = result.get("answer") if isinstance(result, dict) else None
        self.sentence = lines[0] if lines else ""


def _same_suite(path):
    """True when the command at `path` answers `--suite` with this file's digest. Bounded
    by SUITE_TIMEOUT and by the run's deadline (TimeLimit when that is reached first)."""
    timeout, deadline = _bounded(SUITE_TIMEOUT)
    try:
        code, out, _ = _run_process([path, "--suite"], timeout)
    except subprocess.TimeoutExpired:
        if deadline:
            raise TimeLimit([os.path.basename(path), "--suite"])
        return False
    except OSError:
        return False
    try:
        text = out.decode("ascii")
    except UnicodeDecodeError:
        return False
    return code == 0 and bool(_SUITE_ANSWER.fullmatch(text)) \
        and text.rstrip("\n") == suite_digest()


def _call_failure(kind, command, skill, sentence):
    return {
        "aleogr-result": 1,
        "action": skill,
        "status": "failed",
        "resources": [],
        "outputs": {},
        "pending": [],
        "answer": [sentence],
        "callError": kind,
    }


def _suite_failure(command, path, skill, caller):
    """None when the command at `path` is of this suite (asked once per command in this
    process), else the fixed `version` failure: nothing else is ever run on it."""
    if command not in _suite["checked"]:
        _suite["checked"][command] = _same_suite(path)
    if not _suite["checked"][command]:
        return _call_failure("version", command, skill, VERSION_SENTENCE.format(
            callee=command, caller=caller or _suite["plugin"] or "that calls it"))
    return None


def check_suites(commands, caller=None, required=()):
    """Ask each of `commands` (another plugin's commands, found on PATH) `--suite` once,
    before a run calls any of them: the same probe, the same rules and the same fixed
    failure as call_plugin's, which then asks none of them again. An orchestrator calls
    it (ctx.check_suites) right after it validates its arguments and before its first
    read, with every command it can call in any path, so that a command of another
    release ends the run before anything is read or written. Returns None, or the first
    `version` failure (call_plugin's), or else, for a command of `required` that is not
    installed, its `not-found` failure. A command that is not installed and not required
    is not a failure here: it is probed by nothing, and its `not-found` failure comes
    where the run first needs it."""
    seen = []
    missing = None
    for command in commands:
        if command in seen:
            continue
        seen.append(command)
        path = shutil.which(command)
        if path is None:
            if command in required and missing is None:
                missing = _call_failure("not-found", command, None,
                                        NOT_FOUND_SENTENCE.format(command=command))
            continue
        failure = _suite_failure(command, path, None, caller)
        if failure is not None:
            return failure
    return missing


def call_plugin(command, skill, args=None, timeout=None, read_only=False, caller=None):
    """Run `<command> --json <skill> key=value ...`, the command found on PATH (with
    `--read-only` first when `read_only`).

    Before the first call to `command` in this process, the command is asked `--suite`
    (once per command): when its answer is not this file's digest (suite_digest) or not
    well formed, nothing else is ever run on that command in this process, and every
    call to it returns a fixed failure, `callError` `version`, whose one sentence is
    VERSION_SENTENCE (the callee's plugin is `command`, the caller's `caller`, by
    default the plugin of this run). ctx.call raises PluginVersion on it.

    Its stderr (the provider commands it shows) goes through to ours. Returns the
    parsed result object (with its `answer` lines). When the command is not found, is
    not converted for that skill (exit 64) or gives no JSON object, returns a fixed
    failure: `status` `failed`, `callError` `not-found`, `not-converted` or
    `no-result`, and one sentence in `answer`.

    A callee stopped by a refused read or write exits 70 after printing its own
    `failed` result (refused_result: the sentence of the refusal, and what it had
    already written). That result is returned as the callee gave it, its answer kept,
    with `callError` `refused` added, so the caller can relay the callee's sentence.
    Any other exit 70, or a non-zero exit with no result object, is `no-result`.

    The callee runs at most until this run's deadline, as a provider command does:
    when it is reached, the callee and what it started are killed and TimeLimit is
    raised. A shorter `timeout` ends as `no-result` instead.

    The callee is told this run's deadline, less CALL_MARGIN, in its environment
    (ALEOGR_RUN_ENDS, an absolute wall-clock time): its own deadline, wait limit and
    step limit are then no later (clock_limits), so it ends first and this run can
    still print its answer. A callee whose wait was refused (by the count of waits or
    by the clock) says so in its document as `data.waitRefused: true`, and one stopped
    by its deadline as `data.timeLimit: true` (with `callError` `time-limit` here
    instead of `refused`): ended_by_limit(result) tells a caller that may answer
    `continue` instead of treating it as a failure.
    """
    path = shutil.which(command)
    if path is None:
        return _call_failure("not-found", command, skill,
                             NOT_FOUND_SENTENCE.format(command=command))
    failure = _suite_failure(command, path, skill, caller)
    if failure is not None:
        return failure
    argv = [path] + (["--read-only"] if read_only else []) + ["--json", skill] + format_args(
        args or {})
    timeout, deadline = _bounded(timeout)
    env = dict(os.environ)
    env[RUN_ENDS_ENV] = "%.3f" % (_clock["wall"]() + max(
        0.0, run_deadline() - elapsed_seconds() - CALL_MARGIN))
    try:
        code, out, _ = _run_process(argv, timeout, stderr=None, env=env)
    except subprocess.TimeoutExpired:
        if deadline:
            raise TimeLimit([command] + argv[1:])
        return _call_failure("no-result", command, skill,
                             NO_RESULT_SENTENCE.format(command=command, skill=skill))
    except OSError:
        return _call_failure("no-result", command, skill,
                             NO_RESULT_SENTENCE.format(command=command, skill=skill))
    if code == EXIT_NOT_CONVERTED:
        return _call_failure("not-converted", command, skill,
                             NOT_CONVERTED_SENTENCE.format(command=command, skill=skill))
    try:
        obj = json.loads(out.decode("utf-8"))
    except ValueError:
        obj = None
    if code == EXIT_SOFTWARE and isinstance(obj, dict) \
            and obj.get("aleogr-result") == 1 and obj.get("status") == "failed":
        data = obj.get("data")
        obj["callError"] = "time-limit" if isinstance(data, dict) \
            and data.get("timeLimit") is True else "refused"
        return obj
    if code != 0 or not isinstance(obj, dict):
        return _call_failure("no-result", command, skill,
                             NO_RESULT_SENTENCE.format(command=command, skill=skill))
    return obj


def ended_by_limit(result):
    """True when a called command's result (call_plugin) says that a limit of the run
    ended it: its wait was refused (`data.waitRefused`) or it reached its deadline
    (`data.timeLimit`). A caller that can continue then answers `continue`."""
    data = result.get("data") if isinstance(result, dict) else None
    return isinstance(data, dict) and (data.get("waitRefused") is True
                                       or data.get("timeLimit") is True)


# ---------------------------------------------------------------------------
# The answer: result block, table, printing

READ_ONLY_COST = {"fixed": False, "notes": "read-only"}


def result_block(family, provider, action, status, outputs, mode="plan", resources=(),
                 pending=(), cost=None, **extra):
    """The `aleogr-result` object, its keys in the contract's order. `extra` keys
    (`secretRefs`, `requests`, ...) go between `outputs` and `cost`."""
    block = {
        "aleogr-result": 1,
        "family": family,
        "provider": provider,
        "action": action,
        "mode": mode,
        "status": status,
        "resources": list(resources),
        "outputs": outputs,
    }
    for k, v in extra.items():
        block[k] = v
    block["cost"] = dict(READ_ONLY_COST) if cost is None else cost
    block["pending"] = list(pending)
    return block


class Result(object):
    """What a skill's run() returns: the answer's lines and the result object.

    `data` (optional, a JSON object) is what the skill read that a calling command needs
    and the block does not hold (for example the repository's copy of a file). It goes
    only into the `--json` document, as its key `data`: never into the fenced block or
    the answer, so the owner never sees it.
    """

    def __init__(self, block, lines=(), data=None, expand=None):
        self.block = block
        self.lines = list(lines)
        self.data = data
        self.expand = expand  # the layout of the fenced block (render_block); None: default

    @property
    def status(self):
        return self.block.get("status")


def _inline(v):
    if isinstance(v, dict):
        if not v:
            return "{}"
        return "{ " + ", ".join("%s: %s" % (json.dumps(k, ensure_ascii=False), _inline(x))
                                for k, x in v.items()) + " }"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_inline(x) for x in v) + "]"
    return json.dumps(v, ensure_ascii=False)


def _value(v, indent):
    if isinstance(v, (list, tuple)) and v and all(isinstance(x, dict) for x in v):
        pad = " " * (indent + 2)
        return "[\n" + ",\n".join(pad + _inline(x) for x in v) + "\n" + " " * indent + "]"
    return _inline(v)


def _members(obj, indent, expand):
    pad = " " * indent
    out = []
    items = list(obj.items())
    for i, (k, v) in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        key = json.dumps(k, ensure_ascii=False)
        if k in expand and isinstance(v, dict) and v:
            inner = expand[k] if isinstance(expand, dict) else ()
            out.append("%s%s: {" % (pad, key))
            out.extend(_members(v, indent + 2, inner or ()))
            out.append("%s}%s" % (pad, comma))
        else:
            out.append("%s%s: %s%s" % (pad, key, _value(v, indent), comma))
    return out


DEFAULT_EXPAND = ("outputs",)


def render_block(block, expand=DEFAULT_EXPAND):
    """The result object laid out as the skills print it: one top-level key per line,
    `outputs` one key per line, a list of objects one object per line, every other
    value on one line (`{ "a": 1 }`, `["x", "y"]`, `[]`, `{}`).

    `expand` names the objects laid out one key per line: a tuple of keys (their own
    members on one line each), or a dict of key to the same kind of value, for objects
    inside them (`{"outputs": {"declaration": ("repo",)}}`). A module that prints a
    nested object expanded in its SKILL.md's example sets BLOCK_EXPAND."""
    return "\n".join(["{"] + _members(block, 2, expand) + ["}"])


def render_table(headers, rows):
    """A Markdown table: `| a | b |`, `|---|---|`, one row per line. A `|` in a cell
    is written `\\|`; None is an empty cell."""
    def cell(x):
        return ("" if x is None else str(x)).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(cell(h) for h in headers) + " |",
             "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        lines.append("| " + " | ".join(cell(x) for x in r) + " |")
    return lines


def render_answer(result):
    """The full stdout of a command: the lines, a blank line, the fenced block."""
    text = ""
    if result.lines:
        text = "\n".join(result.lines) + "\n\n"
    expand = getattr(result, "expand", None) or DEFAULT_EXPAND
    return text + "```aleogr-result\n" + render_block(result.block, expand) + "\n```\n"


def render_json(result):
    """The stdout of `--json`: the result object, with the answer's lines as `answer`
    and, when the skill gave any, its `data`."""
    obj = dict(result.block)
    obj["answer"] = list(result.lines)
    if getattr(result, "data", None) is not None:
        obj["data"] = result.data
    return json.dumps(obj, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# A run in more than one command
#
# A skill whose module sets CONTINUES = True (an orchestrator) may end a command with
# the status `continue` (ctx.continue_run): its answer is one line (what the run waits
# for), then `next: <the command to run>`, then the block. The next command is the same
# plugin command and skill with the same arguments, each single-quoted as the shells
# write them, and `run=<id>`. What the run carries from one command to the next is kept
# in a private file named by <id> (below); the dispatcher accepts `run=` only for such
# a skill, takes it out of the arguments the module gets, and removes the file when the
# run ends with any other status. A run has at most MAX_COMMANDS commands.

MAX_COMMANDS = 8
CARRY_FOLDER_PREFIX = "aleogr-runs-"  # + the user's id: <system temporary folder>/aleogr-runs-<uid>
CARRY_MAX_AGE = 24 * 60 * 60  # a carried file older than a day is removed when a run starts
MAX_CARRY_BYTES = 64 * 1024
RUN_ID_RE = re.compile(r"[a-z0-9]{12}")
CARRY_LOST_SENTENCE = "An earlier part of this run could not be recalled: {why}."
# Why a carried file was not read (ctx.carry_refusal), each the end of CARRY_LOST_SENTENCE.
CARRY_REFUSALS = {
    "malformed": "the id of the run is not well formed",
    "missing": "its file is missing",
    "unreadable": "its file could not be read",
    "invalid": "its file is not valid",
    "not-private": "its file or its folder is not private to this user",
    "mismatch": "the declaration or the arguments are not the ones it was kept for",
}
_carry_top = [None]  # the folder the carried files' folder is made in (None: system_temp_dir)


class CarryNotSaved(Exception):
    """ctx.continue_run could not save the carried file (the folder is not private, the
    disk refused, the carry is too large): an unexpected error of the run."""


def set_carry_folder(top=None):
    """For the unit tests only: make the folder of carried files in `top` instead of the
    system's temporary folder (None: back to it)."""
    _carry_top[0] = top


def _uid():
    return os.getuid() if hasattr(os, "getuid") else None


def carry_folder_path():
    """<system temporary folder>/aleogr-runs-<uid>: the folder of this user's carried
    files (`aleogr-runs-user` where the system has no user id)."""
    uid = _uid()
    return os.path.join(_carry_top[0] or system_temp_dir(),
                        CARRY_FOLDER_PREFIX + ("user" if uid is None else str(uid)))


def _private(st, directory):
    """True when `st` (an lstat or fstat) is a real folder (a regular file), not a link,
    owned by this user, with no permission for its group or others. Where the system
    has no user id (Windows), only the kind is checked."""
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(st.st_mode):
        return False
    uid = _uid()
    if uid is not None and (st.st_uid != uid or stat.S_IMODE(st.st_mode) & 0o077):
        return False
    return True


def carry_folder(create=True):
    """(the folder of carried files, None) when it is private (_private), made 0700 when
    missing and `create`; (None, "missing") when it is missing and not `create`; (None,
    "not-private") when it is a link, not a folder, someone else's, open to the group or
    others, or cannot be made."""
    path = carry_folder_path()
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if not create:
            return None, "missing"
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        except OSError:
            return None, "not-private"
        try:
            st = os.lstat(path)
        except OSError:
            return None, "not-private"
    except OSError:
        return None, "not-private"
    if not _private(st, directory=True):
        return None, "not-private"
    return path, None


def new_run_id():
    """Twelve random lowercase letters and digits."""
    return random_name_part(12)


def _valid_record(record):
    return (isinstance(record, dict) and record.get("aleogr-run") == 1
            and isinstance(record.get("plugin"), str) and isinstance(record.get("skill"), str)
            and (record.get("digest") is None or isinstance(record.get("digest"), str))
            and type(record.get("commands")) is int and 1 <= record["commands"] < MAX_COMMANDS
            and isinstance(record.get("carry"), dict))


def read_carry(run_id):
    """(the record of the carried file `<id>.json`, None), or (None, why): why is a key
    of CARRY_REFUSALS. The file is opened without following a link and must be a
    regular file of this user with no permission for others (`not-private`)."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        return None, "malformed"
    folder, why = carry_folder(create=False)
    if folder is None:
        return None, why
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(os.path.join(folder, run_id + ".json"), flags)
    except FileNotFoundError:
        return None, "missing"
    except OSError as e:
        return None, "not-private" if e.errno == errno.ELOOP else "unreadable"
    try:
        if not _private(os.fstat(fd), directory=False):
            return None, "not-private"
        chunks, size = [], 0
        while size <= MAX_CARRY_BYTES:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError:
        return None, "unreadable"
    finally:
        os.close(fd)
    if size > MAX_CARRY_BYTES:
        return None, "invalid"
    try:
        record = json.loads(b"".join(chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "invalid"
    if not _valid_record(record):
        return None, "invalid"
    return record, None


def save_carry(run_id, record, replace=False):
    """Write the carried file `<id>.json`, mode 0600, whole: a new one is created with
    O_EXCL|O_NOFOLLOW (False when anything is already at that name); a rewrite
    (`replace`) writes a new file the same way and renames it over the old one. False
    when the folder is not private, the record is larger than MAX_CARRY_BYTES or the
    system refused."""
    folder, _ = carry_folder(create=True)
    if folder is None or not RUN_ID_RE.fullmatch(run_id or ""):
        return False
    data = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if len(data) > MAX_CARRY_BYTES:
        return False
    final = os.path.join(folder, run_id + ".json")
    target = final if not replace else os.path.join(
        folder, "%s.json.%s.tmp" % (run_id, random_name_part(8)))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(target, flags, 0o600)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if replace:
            os.replace(target, final)
    except OSError:
        try:
            os.remove(target)
        except OSError:
            pass
        return False
    return True


def remove_carry(run_id):
    """Remove the carried file `<id>.json` (nothing when the id is not well formed or
    the folder is not private)."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        return
    folder, _ = carry_folder(create=False)
    if folder is None:
        return
    try:
        os.remove(os.path.join(folder, run_id + ".json"))
    except OSError:
        pass


def sweep_carries(max_age=CARRY_MAX_AGE):
    """Remove the files of the carried files' folder (a private one only) that were last
    written more than `max_age` seconds ago."""
    folder, _ = carry_folder(create=False)
    if folder is None:
        return
    now = time.time()
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        try:
            st = os.lstat(path)
            if not stat.S_ISDIR(st.st_mode) and now - st.st_mtime > max_age:
                os.remove(path)
        except OSError:
            pass


def carry_digest(*parts):
    """A digest (hex SHA-256) of `parts`, each bytes (a file's bytes), a string, or a
    JSON value (a dict of arguments, in its keys' order): what ctx.carried compares.
    For project-apply: carry_digest(<the declaration's bytes>, <the arguments without
    run=>)."""
    import hashlib
    h = hashlib.sha256()
    for p in parts:
        if isinstance(p, bytes):
            data, kind = p, b"b"
        elif isinstance(p, str):
            data, kind = p.encode("utf-8"), b"s"
        else:
            data, kind = json.dumps(p, ensure_ascii=False).encode("utf-8"), b"j"
        h.update(kind + str(len(data)).encode("ascii") + b":" + data)
    return h.hexdigest()


def quote_argument(text):
    """One argument as the shells write it: inside single quotes, a `'` written `'\\''`."""
    return "'" + str(text).replace("'", "'\\''") + "'"


def quote_path(path):
    """A path inside double quotes, as the shells write the command (`"${CLAUDE_PLUGIN_ROOT}/
    bin/<plugin>"`): a `\\`, `"`, `$` or backquote in it is written with a `\\` before it."""
    return '"' + re.sub(r'([\\"$`])', r"\\\1", str(path)) + '"'


# ---------------------------------------------------------------------------
# The context a skill runs with


class Context(object):
    """Given to a skill's run(args, ctx).

    Reads:
    - ctx.read(argv): the read-only runner (always, in every mode): READS, and the
      reads of this command in PLUGIN_READS.
    - ctx.read_secret(argv): the one read of a secret's value. Returns (Completed,
      Hidden or None): on exit 0 the value, less its final newline, as a Hidden shown
      `<key>`, and a Completed with no text; otherwise None and a Completed whose `err`
      is the command's error text (`out` is empty). The value is never text: ctx.read,
      ctx.run and ctx.write refuse that command.
    - ctx.read(argv, bearer=key), ctx.write(argv, bearer=key), ctx.run(argv,
      bearer=key): a `curl` command, given exactly one line on its standard input, the
      header that carries the hidden key (bearer_input). A `curl` without `bearer`, any
      other tool with it, and a key that is not well formed (key_refusal) are refused.
    - ctx.run(argv): ctx.read for a read; when the run may write, ctx.write for the
      rest.

    Writes, only when the run may write (`ctx.writable`: the module sets WRITES = True,
    the mode is `apply`, and the command was not given `--read-only`); otherwise each
    raises WriteRefused before anything runs or is shown:
    - ctx.write(argv): the writing runner (allowlist of writes of this skill).
    - ctx.write_file(path, content): a file of the current folder (FILE_WRITES).
    - ctx.remove_file(path): the removal of a file of the current folder
      (FILE_REMOVES); True when removed, False when the system refused.
    - ctx.backup(paths): copies of files of the folder, to put back (Backup).
    - ctx.write_temp_file(name, content): a file of this process's private folder in
      the system's temporary folder (TEMP_FILE_WRITES, private_temp_dir), for a flag
      that takes a file the plugin does not hold; its path, or None. Its path is
      common.temp_file_path(name).

    Other:
    - ctx.wait(): one wait, `sleep 30`, within the budget of the run (wait_allowed: the
      count of waits and the clock; False: the budget is spent, nothing was run; end `pending` with WAIT_BUDGET_SENTENCE and
      ctx.wait_budget_item()). ctx.wait(counted=False): the same wait, limited by the
      clock only (wait_clock_allows) and not counted in the budget, for an
      orchestrator's own long wait (thirty tries of the shared instance's start).
      A refused wait sets ctx.wait_refused, which a `--json` document reports as
      `data.waitRefused: true`; a run ended by its deadline reports `data.timeLimit`.
    - ctx.step_allowed(): asked before each step of an orchestrator (never before its
      first plan): the first time in a command it is always True (every command of a
      run makes at least one step after its plan; the deadline still bounds every
      command it runs), and from the second time on step_allowed, the step limit of
      four minutes (or less).
    - ctx.call(command, skill, args): call_plugin (with `--read-only` when this run was
      given it), with this plugin as the caller; raises PluginVersion when the command
      is not of this suite (callError `version`).
    - ctx.check_suites(commands, required=()): every command an orchestrator can call
      asked `--suite` at once, right after its arguments are validated and before its
      first read (check_suites); raises PluginVersion on a command of another suite.

    A run in more than one command, for a module that sets CONTINUES = True:
    - ctx.carried(digest): at the start of every command, what an earlier command of
      this run carried (a dict), or None: no `run=` was given, or the carried file was
      refused, and then ctx.carry_refusal says why (a key of CARRY_REFUSALS, None when
      no `run=` was given) and ctx.carry_lost_sentence() is its one fixed sentence.
      `digest` (a string, e.g. carry_digest(...)) is compared with the one the file was
      saved with: a different one refuses it (`mismatch`).
    - ctx.commands: the number of commands this run has used, this one included.
    - ctx.may_continue(): False once the run has used MAX_COMMANDS commands, or when
      the carried file cannot be kept; the module then ends as its SKILL.md ends a
      wait that passed its limit.
    - ctx.continue_run(line, carry, ...): the Result of a command that ends `continue`:
      `line`, `next: <command>`, and the block; `carry` (a small JSON object) is saved
      for the next command, with `digest=` when what the digest is made of changed
      during this command (otherwise the one given to carried()).
    - ctx.refuse_carry(why): the module refuses the content carried() gave; the run
      goes on as a new one (carry_refusal, carry_lost_sentence) and that file is not
      removed.
    - ctx.on_abort(lines): the lines that the result of an aborted run (aborted_result:
      the time limit, an unexpected error) prints, from now on, after what the run
      wrote: what may now cost or need doing. Each call replaces the lines given
      before; an empty list clears them. For a module that calls other commands
      (CONTINUES or CALLS_OTHERS), they stand for what its run made: with none, the
      result says that earlier steps may have been made (REFUSED_UNKNOWN), never that
      nothing was written.
    - ctx.result(...), ctx.failed(...): build a Result with the module's FAMILY,
      PROVIDER and ACTION.
    - ctx.plugin_path(*parts), ctx.defaults(): files of this plugin.

    Every command runs through ctx.execute(argv), which unit tests replace (it is
    given `bearer=` only for a command that has one), and the read of a secret through
    ctx.execute_secret(argv), which returns (Completed, Hidden or None).
    """

    def __init__(self, plugin, root, skill, module, mode, args, json_mode=False,
                 read_only=False):
        self.plugin = plugin
        self.root = root
        self.skill = skill
        self.module = module
        self.mode = mode
        self.args = args
        self.json = json_mode
        self.forced_read_only = bool(read_only)
        writes = bool(getattr(module, "WRITES", False))
        self.writable = writes and mode == "apply" and not self.forced_read_only
        self.read_only = not self.writable
        # What this run wrote, in order: each write command run (as its `+ ` line shows
        # it), `write <path>` for each file written, `restore <paths>` for copies put
        # back. A refusal's result names them (refused_result).
        self.writes_run = []
        # The lines of aborted_result, as the module last registered them (on_abort).
        self.abort_lines = []
        # A wait refused by the budget or the clock, and a run ended by its deadline: in
        # the `--json` document as data.waitRefused and data.timeLimit (_with_limits).
        self.wait_refused = False
        self.time_limit = False
        # A run in more than one command (begin_run, carried, continue_run).
        self.continues = bool(getattr(module, "CONTINUES", False))
        # A module that calls other commands (CONTINUES, or CALLS_OTHERS = True): what
        # its run made is written by the commands it calls, never in its own writes_run,
        # so a refusal or an abort never says that nothing was written (_written_lines).
        self.calls_others = self.continues or bool(getattr(module, "CALLS_OTHERS", False))
        self.given_args = list(args.items()) if isinstance(args, dict) else []
        self.run_given = None  # the `run=` value given to this command
        self.run_id = None  # the id of this run's carried file, once known to be its own
        self.commands = 1
        self.carry_refusal = None
        self._record = None
        self._digest = None
        self._digest_given = False
        self.continued = False
        self.steps_begun = 0  # the steps step_allowed() let begin in this command

    # A run in more than one command

    def begin_run(self, run_value):
        """The dispatcher's start of a command of a CONTINUES skill: old carried files
        are removed (sweep_carries), and the one `run=` names is read (read_carry)."""
        sweep_carries()
        self.run_given = run_value
        if run_value is None:
            return
        record, why = read_carry(run_value)
        if record is not None and (record["plugin"] != self.plugin
                                   or record["skill"] != self.skill):
            record, why = None, "mismatch"
        if record is None:
            self.carry_refusal = why
            return
        self._record = record
        self.run_id = run_value
        self.commands = record["commands"] + 1

    def carried(self, digest):
        """What an earlier command of this run carried (a copy), or None (carry_refusal
        says why, None when no `run=` was given)."""
        self._digest = digest
        self._digest_given = True
        if self._record is None:
            return None
        if self._record.get("digest") != digest:
            self._record = None
            self.run_id = None
            self.commands = 1
            self.carry_refusal = "mismatch"
            return None
        return json.loads(json.dumps(self._record["carry"]))

    def refuse_carry(self, why="invalid"):
        """The module refuses what carried() gave (its content is not one it writes):
        the run goes on as a new one, as for a file refused by the dispatcher (`why`, a
        key of CARRY_REFUSALS). The file is not this run's own any more: it is not
        removed (the sweep removes it after a day)."""
        if why not in CARRY_REFUSALS:
            why = "invalid"
        self._record = None
        self.run_id = None
        self.commands = 1
        self.carry_refusal = why

    def carry_lost_sentence(self):
        """CARRY_LOST_SENTENCE for carry_refusal, or None when nothing was refused."""
        if self.carry_refusal is None:
            return None
        return CARRY_LOST_SENTENCE.format(why=CARRY_REFUSALS[self.carry_refusal])

    def may_continue(self):
        return (self.continues and self.commands < MAX_COMMANDS
                and carry_folder(create=True)[0] is not None)

    def command_path(self):
        """The full path of this command's executable, as it runs: `<plugin root>/bin/
        <plugin>` (the root is found from the executable's real path)."""
        return os.path.join(self.root, "bin", self.plugin)

    def next_command(self, run_id):
        """`"<command path>" [--read-only] [--json] <skill> '<key>=<value>' ...
        'run=<id>'`: the full path of this command's own executable (command_path) in
        double quotes, so the next command is this one and not another of the same name
        found first on PATH; then the arguments this command was given (without `run=`),
        in their order."""
        words = [quote_path(self.command_path())] \
            + (["--read-only"] if self.forced_read_only else []) \
            + (["--json"] if self.json else []) + [self.skill]
        words += [quote_argument("%s=%s" % (k, "" if v is None else v))
                  for k, v in self.given_args]
        words.append(quote_argument("run=" + run_id))
        return " ".join(words)

    def continue_run(self, line, carry, outputs=None, resources=(), pending=(), cost=None,
                     digest=None, **extra):
        """The Result of a command that ends `continue`: the answer is `line`, then
        `next: <next_command>`, then the block (status `continue`). `carry`, a dict of
        JSON values, is saved for the next command with `digest` (a string: what the
        next command's carried() must give; by default the digest given to carried() in
        this command) and the count of commands. A module whose run changes what its
        digest is made of (project-apply's update of the folder rewrites the declaration)
        computes it again right before this call. Call carried() first and continue only
        when may_continue(); CarryNotSaved when the file cannot be saved."""
        if not self.continues:
            raise CarryNotSaved("%s does not declare CONTINUES" % self.skill)
        if not self._digest_given:
            raise CarryNotSaved("carried() was not called in this command")
        if not self.may_continue():
            raise CarryNotSaved("this run may not continue")
        if not isinstance(carry, dict):
            raise CarryNotSaved("the carry is not a dict")
        if digest is not None and not isinstance(digest, str):
            raise CarryNotSaved("the digest is not a string")
        record = {"aleogr-run": 1, "plugin": self.plugin, "skill": self.skill,
                  "digest": self._digest if digest is None else digest,
                  "commands": self.commands,
                  "carry": json.loads(json.dumps(carry))}
        if self.run_id is not None:
            saved = save_carry(self.run_id, record, replace=True)
        else:
            saved = False
            for _ in range(3):
                run_id = new_run_id()
                if save_carry(run_id, record):
                    self.run_id, saved = run_id, True
                    break
        if not saved:
            raise CarryNotSaved("the carried file could not be saved")
        self.continued = True
        return self.result("continue", {} if outputs is None else outputs,
                           resources=resources, pending=pending, cost=cost,
                           lines=[line, "next: " + self.next_command(self.run_id)], **extra)

    def step_allowed(self):
        if self.steps_begun == 0 or step_allowed():
            self.steps_begun += 1
            return True
        return False

    # Running

    def execute(self, argv, timeout=None, bearer=None):
        """Show then run a command that was already checked (the one place a command
        runs; unit tests replace it)."""
        return run(argv, timeout=timeout, bearer=bearer)

    def execute_secret(self, argv, timeout=None):
        """Show then run the read of a secret, already checked: (Completed, Hidden or
        None), as run_secret (unit tests replace it)."""
        return run_secret(argv, timeout=timeout)

    def _executed(self, argv, timeout, bearer):
        if bearer is None:
            return self.execute(argv, timeout=timeout)
        return _without_key(self.execute(argv, timeout=timeout, bearer=bearer), bearer)

    def read(self, argv, timeout=None, bearer=None):
        why = read_use_refusal(_plain(argv), self.plugin, bearer)
        if why:
            raise ReadRefused(argv, why)
        return self._executed(argv, timeout, bearer)

    def read_secret(self, argv, timeout=None):
        why = read_use_refusal(_plain(argv), self.plugin, None, secret=True)
        if why:
            raise ReadRefused(argv, why)
        done, value = self.execute_secret(argv, timeout=timeout)
        if done[0] != 0 or value is None:
            return Completed(done[0] or 1, "", done[2] or ""), None
        if not isinstance(value, Hidden):
            value = Hidden(value, KEY_SHOWN)
        return Completed(0, "", ""), value

    def _may_write(self, what):
        if not self.writable:
            raise WriteRefused(what, "this run may not write (mode=%s%s)" % (
                self.mode, ", --read-only" if self.forced_read_only else ""))

    def write(self, argv, timeout=None, bearer=None):
        self._may_write(show_command(argv))
        why = write_refusal(self.skill, argv, root=self.root, plugin=self.plugin,
                            bearer=bearer)
        if why:
            raise WriteRefused(show_command(argv), why)
        self.writes_run.append(show_command(argv))
        return self._executed(argv, timeout, bearer)

    def run(self, argv, timeout=None, bearer=None):
        if self.writable and read_refusal(_plain(argv), self.plugin):
            return self.write(argv, timeout=timeout, bearer=bearer)
        return self.read(argv, timeout=timeout, bearer=bearer)

    def write_file(self, path, content):
        self._may_write("write %s" % path)
        done = write_file(self.skill, path, content)
        self.writes_run.append("write %s" % path)
        return done

    def remove_file(self, path):
        self._may_write("remove %s" % path)
        done = remove_file(self.skill, path)
        self.writes_run.append("remove %s" % path)
        return done

    def backup(self, paths):
        self._may_write("backup %s" % " ".join(paths))
        return Backup(self.skill, paths, record=self.writes_run)

    def write_temp_file(self, name, content):
        """A file of the system's temporary folder (TEMP_FILE_WRITES): its path, or
        None when the system refused. Only when the run may write."""
        self._may_write("write %s" % name)
        path = write_temp_file(self.skill, name, content)
        self.writes_run.append("write %s" % (path or name))
        return path

    def wait(self, counted=True):
        if not (wait_allowed() if counted else wait_clock_allows()):
            self.wait_refused = True
            return False
        if counted:
            _waited[0] += WAIT_SECONDS
        self.read(["sleep", str(WAIT_SECONDS)])
        return True

    def wait_budget_item(self):
        return wait_budget_item(self.skill)

    def on_abort(self, lines):
        self.abort_lines = [lines] if isinstance(lines, str) else list(lines or ())

    def check_suites(self, commands, required=()):
        """check_suites with this plugin as the caller: raises PluginVersion on a command
        of another suite; returns None, or the not-found failure of a required command."""
        result = check_suites(commands, caller=self.plugin, required=required)
        if result is not None and result.get("callError") == "version":
            raise PluginVersion(result)
        return result

    def call(self, command, skill, args=None, timeout=None):
        result = call_plugin(command, skill, args, timeout=timeout,
                             read_only=self.forced_read_only, caller=self.plugin)
        if result.get("callError") == "version":
            raise PluginVersion(result)
        return result

    # Files of this plugin

    def plugin_path(self, *parts):
        return os.path.join(self.root, *parts)

    def defaults(self):
        with open(self.plugin_path("defaults.json"), encoding="utf-8") as f:
            return json.load(f)

    # The result

    def result(self, status, outputs, resources=(), pending=(), cost=None, lines=(),
               mode=None, **extra):
        m = self.module
        block = result_block(m.FAMILY, m.PROVIDER, m.ACTION, status, outputs,
                             mode=mode or getattr(m, "RESULT_MODE", None) or self.mode,
                             resources=resources, pending=pending, cost=cost, **extra)
        return Result(block, lines, expand=getattr(m, "BLOCK_EXPAND", None))

    def failed(self, lines, outputs, pending=(), cost=None, **extra):
        if isinstance(lines, str):
            lines = [lines]
        return self.result("failed", outputs, pending=pending, cost=cost, lines=lines,
                           **extra)


READ_ONLY_APPLY_SENTENCE = ("mode=apply cannot run with --read-only: nothing was run. Run "
                            "the command again without --read-only to apply.")
NOTHING_RUN_COST = {"fixed": False, "notes": "nothing was run"}


def read_only_refusal(ctx):
    """The result of `--read-only` with `mode=apply`: `failed`, one fixed sentence,
    nothing run."""
    return ctx.result("failed", {}, cost=dict(NOTHING_RUN_COST),
                      lines=[READ_ONLY_APPLY_SENTENCE], mode="apply")


REPEATED_SENTENCE = "The argument {key} is given twice."


def repeated_result(ctx, keys):
    """The result of a command line that gives a key=value argument more than once:
    `failed`, one fixed sentence per such key, nothing run."""
    return ctx.result("failed", {}, cost=dict(NOTHING_RUN_COST),
                      lines=[REPEATED_SENTENCE.format(key=k) for k in keys])


REFUSED_SENTENCE = ("This run stopped before a command that this tooling does not allow, "
                    "and nothing after it was run.")
REFUSED_NOTHING_WRITTEN = "Nothing had been written by this run before it stopped."
REFUSED_WRITTEN = "Before it stopped, this run had already run these writes: {writes}."
REFUSED_UNKNOWN = ("Earlier steps of this run may have been made; running the plan shows "
                   "the state.")
REFUSED_COST = {"fixed": False, "notes": "stopped before a command the tooling does not allow"}


def _written_line(ctx):
    """The sentence of what this run had already written (ctx.writes_run)."""
    written = getattr(ctx, "writes_run", None)
    if written is None:
        return REFUSED_UNKNOWN
    if not written:
        return REFUSED_NOTHING_WRITTEN
    return REFUSED_WRITTEN.format(writes=", ".join("`%s`" % w for w in written))


def _written_lines(ctx):
    """What this run had already made, as lines: for a module that calls other commands
    (ctx.calls_others), whose own writes_run is always empty, the lines it registered
    (ctx.on_abort: what its run made so far), or REFUSED_UNKNOWN when it registered
    none; for any other module, the one sentence of _written_line and then the lines it
    registered."""
    registered = list(getattr(ctx, "abort_lines", None) or ())
    if getattr(ctx, "calls_others", False):
        return registered or [REFUSED_UNKNOWN]
    return [_written_line(ctx)] + registered


def refused_result(ctx):
    """The result printed when a read or a write was refused (ReadRefused,
    WriteRefused): `failed`, REFUSED_SENTENCE, then what this run had already written
    (ctx.writes_run; for a module that calls other commands, _written_lines), and never
    the refused command itself."""
    if getattr(ctx, "calls_others", False):
        return ctx.result("failed", {}, cost=dict(REFUSED_COST),
                          lines=[REFUSED_SENTENCE] + _written_lines(ctx))
    return ctx.result("failed", {}, cost=dict(REFUSED_COST),
                      lines=[REFUSED_SENTENCE, _written_line(ctx)])


TIME_LIMIT_SENTENCE = ("This run reached its time limit while a command was still running; "
                       "that command may still take effect.")
UNEXPECTED_SENTENCE = "This run stopped on an unexpected error of the tooling."
INTERRUPTED_SENTENCE = ("This run was interrupted (Ctrl-C); a command that was still "
                        "running may still take effect.")
INTERRUPTED_LINE = "interrupted"
READ_STATE_SENTENCE = "Read the state before running it again: the plan shows it."
ABORTED_COST = {"fixed": False, "notes": "the run may have changed something"}


def aborted_result(ctx, sentence):
    """The result printed when a run was aborted (TimeLimit, an interruption by the
    owner, or any unexpected exception): `failed`, `sentence` (TIME_LIMIT_SENTENCE,
    INTERRUPTED_SENTENCE or UNEXPECTED_SENTENCE), what
    this run had already written, the lines the module registered (ctx.on_abort), then
    READ_STATE_SENTENCE. For a module that calls other commands, never that nothing was
    written: the lines it registered, or REFUSED_UNKNOWN (_written_lines). Nothing of
    the exception's text: it may hold values."""
    lines = [sentence] + _written_lines(ctx)
    lines.append(READ_STATE_SENTENCE)
    return ctx.result("failed", {}, cost=dict(ABORTED_COST), lines=lines)


def version_result(ctx, sentence):
    """The result of a run that called a command of another suite (PluginVersion):
    `failed`, its one sentence (VERSION_SENTENCE), then what this run had written or
    registered (ctx.on_abort), when it had; nothing else was run on that command."""
    lines = [sentence]
    if ctx.writes_run:
        lines.append(_written_line(ctx))
    lines += [l for l in ctx.abort_lines if l not in lines]
    cost = dict(ABORTED_COST) if len(lines) > 1 else dict(VERSION_COST)
    return ctx.result("failed", {}, cost=cost, lines=lines)


def run_skill(module, args, ctx):
    """module.run(args, ctx), and every way it can end: (Result, exit code, the kind of
    ending or None). A refused read or write gives refused_result, the time limit and
    any other exception aborted_result, each with EXIT_SOFTWARE; an interruption by the
    owner (KeyboardInterrupt) aborted_result with EXIT_INTERRUPTED; a run that returns no
    Result is an unexpected error. The kind (`not a read`, `not an allowed write`, `time
    limit`, `unexpected error`) is for the one line on stderr."""
    try:
        result = module.run(args, ctx)
    except PluginVersion as e:
        return version_result(ctx, e.sentence), EXIT_OK, None
    except ReadRefused:
        return refused_result(ctx), EXIT_SOFTWARE, "refused, not a read"
    except WriteRefused:
        return refused_result(ctx), EXIT_SOFTWARE, "refused, not an allowed write"
    except TimeLimit:
        try:
            ctx.time_limit = True
        except AttributeError:
            pass
        return aborted_result(ctx, TIME_LIMIT_SENTENCE), EXIT_SOFTWARE, "time limit reached"
    except KeyboardInterrupt:
        # Ctrl-C: the result of an aborted run (what it had written, the lines the
        # module registered), never a traceback.
        return aborted_result(ctx, INTERRUPTED_SENTENCE), EXIT_INTERRUPTED, INTERRUPTED_LINE
    except Exception:  # noqa: BLE001 - never a traceback: its text may hold values
        return aborted_result(ctx, UNEXPECTED_SENTENCE), EXIT_SOFTWARE, "unexpected error"
    if not isinstance(result, Result):
        return aborted_result(ctx, UNEXPECTED_SENTENCE), EXIT_SOFTWARE, "returned no Result"
    return result, EXIT_OK, None


# ---------------------------------------------------------------------------
# The command's entry point


def _load(skill):
    try:
        return importlib.import_module("skills." + module_name(skill))
    except ModuleNotFoundError as e:
        if e.name in ("skills", "skills." + module_name(skill)):
            return None
        raise


def _converted(module, mode):
    if module is None:
        return False
    return mode is None or mode not in getattr(module, "UNCONVERTED_MODES", ())


def main(plugin, root, argv, stdout=None, stderr=None):
    """Dispatch `<plugin> ...`. Returns the exit code. An interruption by the owner
    (Ctrl-C) never ends in a traceback: while a skill runs it ends with the result of an
    aborted run (run_skill); anywhere else (before the skill starts, or while its answer
    is printed) with one fixed line on stderr. Either way the exit code is 130."""
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    try:
        return _main(plugin, root, argv, stdout, stderr)
    except KeyboardInterrupt:
        try:
            stderr.write("%s: %s\n" % (plugin, INTERRUPTED_LINE))
            stderr.flush()
        except Exception:  # noqa: BLE001 - a closed stream: the exit code still says it
            pass
        return EXIT_INTERRUPTED


def _main(plugin, root, argv, stdout, stderr):
    try:
        inv = parse_command_line(argv)
    except UsageError as e:
        stderr.write("%s: %s\nusage: %s [--read-only] [--json] <skill> [key=value ...]\n"
                     "       %s --has <skill> [mode]\n"
                     "       %s --suite\n" % (plugin, e, plugin, plugin, plugin))
        return EXIT_USAGE
    if inv.suite:
        stdout.write(suite_digest() + "\n")
        stdout.flush()
        return EXIT_OK
    module = _load(inv.skill)
    if module is None and not os.path.isfile(os.path.join(root, "skills", inv.skill,
                                                          "SKILL.md")):
        stderr.write("%s: unknown skill: %s\n" % (plugin, inv.skill))
        return EXIT_USAGE
    if inv.has:
        return EXIT_OK if _converted(module, inv.mode) else EXIT_NOT_CONVERTED
    mode = inv.args.get("mode") or getattr(module, "DEFAULT_MODE", "plan")
    if not _converted(module, mode):
        what = inv.skill if module is None else "%s mode=%s" % (inv.skill, mode)
        stderr.write("%s: not converted: %s\n" % (plugin, what))
        return EXIT_NOT_CONVERTED
    return run_command(plugin, root, inv, module, mode, stdout, stderr)


def run_command(plugin, root, inv, module, mode, stdout=None, stderr=None, environ=None):
    """Run the parsed command `inv` with the skill's `module` (a module, or any object
    with its names: the unit tests give one): start the run's clock (start_clock, with
    `environ`), dispatch, and give the clock back as it was. Returns the exit code."""
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    before = dict(_clock)
    caller = _suite["plugin"]
    start_clock(environ)
    _suite["plugin"] = plugin
    try:
        return _dispatch(plugin, root, inv, module, mode, stdout, stderr)
    finally:
        _clock.update(before)  # a process ends here; an in-process test goes on
        _suite["plugin"] = caller


CONTINUE_UNEXPECTED = "ended continue without ctx.continue_run"


def _end_run(ctx, result, code, plugin, stderr):
    """The end of a command and its carried file: a `continue` is accepted only from
    ctx.continue_run; any other status removes the run's file. Only this run's own file
    is ever removed: the one this command accepted (ctx.run_id after carried() took it)
    or created. A file `run=` named that was refused (another run's, by its digest, or
    one the module refused) is left to the sweep (sweep_carries)."""
    if result.status == "continue" and not getattr(ctx, "continued", False):
        stderr.write("%s: %s: %s\n" % (plugin, ctx.skill, CONTINUE_UNEXPECTED))
        stderr.flush()
        result, code = aborted_result(ctx, UNEXPECTED_SENTENCE), EXIT_SOFTWARE
    if ctx.continues and result.status != "continue" and ctx.run_id is not None:
        remove_carry(ctx.run_id)
    return result, code


def _with_limits(result, ctx):
    """data.waitRefused and data.timeLimit (only when true) in the `--json` document."""
    flags = {}
    if getattr(ctx, "wait_refused", False):
        flags["waitRefused"] = True
    if getattr(ctx, "time_limit", False):
        flags["timeLimit"] = True
    if flags and (result.data is None or isinstance(result.data, dict)):
        data = dict(result.data or {})
        data.update(flags)
        result.data = data
    return result


def _dispatch(plugin, root, inv, module, mode, stdout, stderr):
    args = inv.args
    run_value = None
    continues = bool(getattr(module, "CONTINUES", False))
    if continues and "run" in args:
        # `run=` is the dispatcher's for a skill that can continue; for any other skill
        # it is an argument like any other (the module refuses it as unknown).
        args = dict(args)
        run_value = args.pop("run")
    ctx = Context(plugin, root, inv.skill, module, mode, args, inv.json,
                  read_only=inv.read_only)
    if continues:
        ctx.begin_run(run_value)
    code = EXIT_OK
    if inv.repeated:
        result = repeated_result(ctx, inv.repeated)
    elif inv.read_only and mode == "apply":
        result = read_only_refusal(ctx)
    else:
        result, code, why = run_skill(module, args, ctx)
        if why:
            # A bug of the command, or its time limit: loud (exit 70), but never without
            # a result. The line shows no value of a command and no exception's text.
            stderr.write("%s: %s: %s\n" % (plugin, inv.skill, why))
            stderr.flush()
    result, code = _end_run(ctx, result, code, plugin, stderr)
    result = _with_limits(result, ctx)
    try:
        text = render_json(result) if inv.json else render_answer(result)
    except Exception:  # noqa: BLE001 - a result that cannot be printed (too deep, ...)
        stderr.write("%s: %s: unexpected error\n" % (plugin, inv.skill))
        result = aborted_result(ctx, UNEXPECTED_SENTENCE)
        text = render_json(result) if inv.json else render_answer(result)
        code = EXIT_SOFTWARE
    stdout.write(text)
    stdout.flush()
    return code
