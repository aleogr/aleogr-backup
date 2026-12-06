#!/usr/bin/env python3
"""The guard: the hook of the plugin `aleogr` (hooks/hooks.json), run by Claude Code
wherever the plugin is enabled. It reads the hook's JSON on its standard input, runs
nothing and reads no cloud.

- `PreToolUse` on a Bash command:
  rule 1 refuses a command line that destroys or exposes;
  rule 2 lets a confirmation (`confirm...=<value>`, or `mode=apply` of a skill that
  removes) reach one of the seven plugins' commands only when the owner typed it in
  the session's last prompt.
- `PreToolUse` on a tool that writes a file: refused on the folder of the kept prompts.
- `UserPromptSubmit` keeps the text of the prompt in a private file of the temporary
  folder, by session, for rule 2. It never blocks a prompt.

A refusal is printed as `hookSpecificOutput` with `permissionDecision` `deny` and the
reason, exit 0. Anything unexpected on `PreToolUse` denies too. No variable of the
environment turns anything of the guard off.

The guard is a net, not a wall: it reads a command line. A destructive call inside a
script file, a one-liner of another language, a tool it does not know, a command
through a shell variable (`B=...; $B ...`), a copy or a link of a command under another
name, `bash <<< '...'` and `echo ... | sh` pass.
"""

import json
import os
import re
import stat
import sys
import time

sys.dont_write_bytecode = True

_here = os.path.dirname(os.path.realpath(__file__))

# The shared module, imported at the first need (_need_common) and not when this file
# is read: a failure of the import is then answered as any other, by a refusal.
common = None


def _need_common():
    global common
    if common is None:
        if _here not in sys.path:
            sys.path.insert(0, _here)
        import aleogr_common
        common = aleogr_common
    return common


# The seven plugins' commands (`.../bin/<plugin>`); a unit test compares it with the
# folders.
PLUGINS = (
    "aleogr",
    "aleogr-cloud-gcp",
    "aleogr-db-gcp-cloud-sql",
    "aleogr-dns-cloudflare",
    "aleogr-registry-gcp-artifact-registry",
    "aleogr-repo-github",
    "aleogr-stack-go",
)

OWNERS = "This command is the owner's to run, in a terminal."
TYPED = ("The owner types the confirmation as an argument of the command: %s. "
         "A confirmation is never added to a command the owner did not type it for.")
AS_WRITTEN = ("The guard of aleogr refuses a command of the tooling that is not the "
              "first word of its command (after %s): run the command as the skill "
              "writes it, alone, with its arguments as they were given.")
REMOVAL = ("The guard of aleogr refuses %s with mode=apply: the owner did not ask for "
           "it in the last prompt. This removal is the owner's to ask, by typing the "
           "skill's own command with mode=apply, or through /aleogr:project-apply "
           "confirmRemove=<what the plan names>.")

SHELLS = ("sh", "bash", "zsh", "dash")
MAX_DEPTH = 3  # a string given to a shell inside a string given to a shell, ...
MAX_CANDIDATES = 200  # commands of the guard's tools read in one line

GCLOUD_REFUSED_WORDS = ("delete", "set-iam-policy", "remove-iam-policy-binding",
                        "set-password", "execute-sql")
GCLOUD_REFUSED_FLAGS = ("--allow-unauthenticated", "--no-iap", "--no-invoker-iam-check")
GCLOUD_MAPPING_VERBS = ("describe", "list")
GH_REFUSED = (("repo", "delete"), ("repo", "archive"), ("secret", "delete"),
              ("secret", "remove"), ("variable", "delete"), ("variable", "remove"))
GH_FIELD_METHODS = ("PATCH", "PUT")
CURL_METHODS = ("PUT", "PATCH", "DELETE")
CURL_READ_METHODS = ("GET", "POST", "HEAD", "OPTIONS")  # a method read and not refused
CURL_HOSTS = ("api.cloudflare.com", "googleapis.com")
FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
FILE_KEYS = ("file_path", "notebook_path")
REMOVING = "-remove"  # the end of the name of a skill that removes
APPLY = "mode=apply"

_DROP_DATABASE = re.compile(r"drop\s+database", re.I)
_DATABASE_NAMED = re.compile(
    r"(?<![A-Za-z0-9_-])(?:psql|gcloud|mysql|dropdb)(?![A-Za-z0-9_-])")
# What makes a line that cannot be read as shell refused: one of these names in it.
_NAMED = re.compile(r"(?<![A-Za-z0-9_-])(?:gcloud|gh|curl|dropdb|psql)(?![A-Za-z0-9_-])")
_PLUGIN_NAMED = re.compile(r"[/\\]bin[/\\]aleogr")
_CONFIRM = re.compile(r"confirm[A-Za-z0-9]*=")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_GH_FIELD = re.compile(r"(?:-f|-F|--field=|--raw-field=)?(?:visibility|private)=")
_SHELL_C = re.compile(r"-[A-Za-z]*c")
_HEREDOC = re.compile(r"<<-?[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|(\\?)([A-Za-z0-9_.+-]+))")
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,128}")
_END_MARKS = "`'\").,"
_EXPANDED = "{*?["  # unquoted in a word, the shell may write other words in its place

KEPT_FOLDER_PREFIX = "aleogr-guard-"  # + the user's id, under the system temporary folder
KEPT_MAX_AGE = 7 * 24 * 60 * 60
KEPT_MAX_BYTES = 8 * 1024 * 1024


def _name(word):
    """The base name of a command's word, without `.cmd` or `.exe`, whichever way its
    path is written (`/` or `\\`)."""
    return common._tool_name(word.replace("\\", "/"))


class Unreadable(Exception):
    """A line that cannot be read as shell (a quote that never closes)."""


class TooMany(Exception):
    """More commands of the guard's tools in one line than it reads."""


# ---------------------------------------------------------------------------
# Splitting a line


class Word(str):
    """A word of a command, its quotes removed. `odd`: it was written with something
    the shell may expand or that hides its text: an unquoted `{`, `*`, `?`, `[` or
    backslash (but `\\'`, the usual way to write a quote), or `$'...'` / `$"..."`."""
    odd = False


class Command(object):
    """A simple command: its words, and what ended it (`;`, `&&`, `||`, `|`, `|&`,
    `&`, `(`, `)`, a backtick, a line break, or nothing at the end)."""
    __slots__ = ("words", "end", "at")

    def __init__(self):
        self.words, self.end, self.at = [], None, None


class _Splitter(object):
    def __init__(self, line):
        self.line = line
        self.i = 0
        self.commands = []
        self.nested = []

    def run(self, closing=False):
        """Read simple commands from self.i to the end, or, with `closing`, to the `)`
        that closes the `$(` this run began after."""
        line, n = self.line, len(self.line)
        level = []  # the commands of this run, in order: a pipeline is followed in it
        state = {"cur": Command(), "word": None, "odd": False}
        heredocs = []  # (delimiter, its delimiter was quoted, the command it is given to)
        depth = 0

        def add(text, odd=False):
            if state["word"] is None:
                state["word"] = []
            state["word"].append(text)
            if odd:
                state["odd"] = True

        def end_word():
            if state["word"] is not None:
                w = Word("".join(state["word"]))
                if state["odd"]:
                    w.odd = True
                state["cur"].words.append(w)
            state["word"], state["odd"] = None, False

        def end_command(end):
            end_word()
            cur = state["cur"]
            cur.end = end
            if cur.words:
                cur.at = len(level)
                level.append(cur)
                self.commands.append(cur)
            state["cur"] = Command()

        while self.i < n:
            i = self.i
            c = line[i]
            two = line[i:i + 2]
            if c == "\\":
                if two == "\\\n":
                    self.i += 2
                    continue
                add(line[i + 1:i + 2], odd=two != "\\'")
                self.i += 2
            elif c == "$" and two in ("$'", '$"'):
                add("", odd=True)  # $'...' and $"...": quotes, and an odd word
                self.i += 1
            elif c == "'":
                j = line.find("'", i + 1)
                if j < 0:
                    raise Unreadable("a single quote that never closes")
                add(line[i + 1:j])
                self.i = j + 1
            elif c == '"':
                self.i += 1
                add(self.expanding('"'))
            elif c == "\n":
                end_command("\n")
                for delimiter, quoted, receiver in heredocs:
                    body, self.i = _heredoc_body(line, self.i, delimiter)
                    self._heredoc(body, quoted, receiver, level)
                heredocs = []
                self.i += 1
            elif c in " \t\r":
                end_word()
                self.i += 1
            elif two == "<<" and line[i:i + 3] != "<<<" and _HEREDOC.match(line, i):
                m = _HEREDOC.match(line, i)
                end_word()
                quoted = m.group(4) is None or bool(m.group(3))
                delimiter = next(g for g in (m.group(1), m.group(2), m.group(4))
                                 if g is not None)
                heredocs.append((delimiter, quoted, state["cur"]))
                self.i = m.end()
            elif c == "&" and (line[i - 1:i] == ">" or line[i + 1:i + 2] == ">"):
                add(c)
                self.i += 1
            elif c == ";":
                end_command(";")
                self.i += 1
            elif c in "|&":
                end = two if two in ("||", "|&", "&&") else c
                end_command(end)
                self.i += len(end)
            elif c == "(":
                depth += 1
                end_command("(")
                self.i += 1
            elif c == ")":
                end_command(")")
                self.i += 1
                if closing and depth == 0:
                    return
                depth -= 1
            elif c == "`":
                end_command("`")
                self.i += 1
            else:
                add(c, odd=c in _EXPANDED)
                self.i += 1
        if closing:
            raise Unreadable("a $( that never closes")
        end_command("")

    def expanding(self, stop):
        """The text from self.i to the closing `stop` (a double quote), or to the end
        when `stop` is None (the body of a here-document): text, but for what the shell
        runs in it. What is inside `$(...)` is read as commands, what is inside
        backticks is kept to be split as a line, and the text keeps `$()` or two
        backticks in their place."""
        line, n = self.line, len(self.line)
        out = []
        while self.i < n:
            i = self.i
            c = line[i]
            if c == "\\" and i + 1 < n:
                nxt = line[i + 1]
                if nxt == "\n":
                    pass
                elif nxt in '"\\$`':
                    out.append(nxt)
                else:
                    out.append(c + nxt)
                self.i += 2
            elif stop is not None and c == stop:
                self.i += 1
                return "".join(out)
            elif c == "`":
                inner = []
                j = i + 1
                while j < n and line[j] != "`":
                    if line[j] == "\\" and j + 1 < n and line[j + 1] in "\\`$":
                        j += 1
                    inner.append(line[j])
                    j += 1
                if j >= n:
                    raise Unreadable("a backtick that never closes")
                self.nested.append("".join(inner))
                out.append("``")
                self.i = j + 1
            elif line[i:i + 2] == "$(":
                self.i += 2
                self.run(closing=True)
                out.append("$()")
            else:
                out.append(c)
                self.i += 1
        if stop is not None:
            raise Unreadable("a double quote that never closes")
        return "".join(out)

    def _heredoc(self, body, quoted, receiver, level):
        """The body of a here-document is a script when the command it is given to is
        a shell, or pipes it on to one: it is then split as a line. Otherwise it is
        text, of which only what the shell runs is read (`$(...)` and backticks, when
        the delimiter was written without quotes)."""
        shell = False
        k = receiver.at
        while k is not None:
            command = level[k]
            if any(_name(w) in SHELLS for w in command.words):
                shell = True
                break
            k = k + 1 if command.end in ("|", "|&") and k + 1 < len(level) else None
        if shell:
            self.nested.append(body)
        elif not quoted:
            inner = _Splitter(body)
            inner.expanding(None)
            self.commands.extend(inner.commands)
            self.nested.extend(inner.nested)


def split_line(line):
    """(commands, nested) of a shell line: its simple commands (Command), those inside
    a `$(...)` included, and the texts to split the same way: what is inside the
    backticks of a double-quoted string, and the body of a here-document given to a
    shell.

    A quoted `;` is a word, not the end of a command: this is why the line is not split
    by `shlex` with `punctuation_chars`, which cannot tell the two apart. `>&` and `&>`
    are redirections and end nothing.
    Raises Unreadable on a quote or a `$(` that never closes."""
    splitter = _Splitter(line)
    splitter.run()
    return splitter.commands, splitter.nested


def _heredoc_body(line, i, delimiter):
    """(the body, the index of the line break that ends the delimiter's line, or the
    end) of the here-document whose first line begins after the line break at `i`."""
    start = i + 1
    pos = start
    n = len(line)
    while pos <= n:
        end = line.find("\n", pos)
        if end < 0:
            end = n
        if line[pos:end].strip() == delimiter:
            return line[start:pos], end
        pos = end + 1
    return line[start:], n


# ---------------------------------------------------------------------------
# Rule 1: what destroys or exposes


def _gcloud(rest):
    words = [a for a in rest if not a.startswith("-")]
    for verb in GCLOUD_REFUSED_WORDS:
        if verb in words:
            return "gcloud ... %s" % verb
    for a in rest:
        if a.startswith("-") and a.split("=", 1)[0].lower() in GCLOUD_REFUSED_FLAGS:
            return "gcloud %s" % a.split("=", 1)[0].lower()
    for flag in ("--member", "--members"):
        for value in common._gcloud_flag_values(rest, flag):
            for member in value.split(","):
                if member.strip().lower() in common._GCLOUD_PUBLIC_MEMBERS:
                    return "gcloud with the member %s" % member.strip()
    if "domain-mappings" in words:
        verb = words[words.index("domain-mappings") + 1:][:1]
        if not verb or verb[0] not in GCLOUD_MAPPING_VERBS:
            return "gcloud domain-mappings other than describe and list"
    return None


def _gh(rest):
    """`gh` is read twice: as written, and without the flags written before its command
    words, each taken with its value (`gh -R <owner>/<name> secret delete ...`)."""
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        i += 1 if "=" in rest[i] else 2
    for args in (rest, rest[i:]):
        words = [a for a in args if not a.startswith("-")]
        if tuple(words[:2]) in GH_REFUSED:
            return "gh %s %s" % (words[0], words[1])
        if words[:2] == ["repo", "edit"]:
            if any(a.split("=", 1)[0] == "--visibility" for a in args):
                return "gh repo edit --visibility"
        if words[:1] == ["api"]:
            method = common._gh_api_method(args[args.index("api") + 1:])
            if method and "DELETE" in method:
                return "gh api with the method DELETE"
            if method and method.startswith("a method"):
                return "gh api with %s" % method
            if method in GH_FIELD_METHODS and any(_GH_FIELD.match(a) for a in args):
                return "gh api with the method %s and the visibility" % method
    return None


def _curl_method(rest):
    """(a refused method or None, whether a method was written that cannot be read) of
    a curl: `--request M`, `--request=M`, `-X M`, `-XM`, and `X` in short flags written
    together (`-sXM`, `-sX M`), in any case of letters; and any word that is a refused
    method."""
    unread = False
    for i, a in enumerate(rest):
        following = rest[i + 1] if i + 1 < len(rest) else ""
        if a in ("-X", "--request"):
            value = following
        elif a.startswith("--request="):
            value = a[len("--request="):]
        elif a.startswith("-") and not a.startswith("--") and "X" in a[1:]:
            value = a[a.index("X", 1) + 1:] or following
        elif a.upper() in CURL_METHODS:
            return a.upper(), unread
        else:
            continue
        if value.upper() in CURL_METHODS:
            return value.upper(), unread
        if value.upper() not in CURL_READ_METHODS:
            unread = True
    return None, unread


def _curl(rest):
    method, unread = _curl_method(rest)
    if method is None and not unread:
        return None
    for a in rest:
        for host in CURL_HOSTS:
            if host in a.lower():
                if method:
                    return "curl with the method %s to %s" % (method, host)
                return "curl with a method that cannot be read to %s" % host
    return None


def _rule_1(tool, rest):
    if tool == "gcloud":
        why = _gcloud(rest)
    elif tool == "gh":
        why = _gh(rest)
    elif tool == "curl":
        why = _curl(rest)
    else:
        why = "dropdb"
    if why:
        return "The guard of aleogr refuses %s: it destroys or exposes. %s" % (why, OWNERS)
    return None


RULE_1_TOOLS = ("gcloud", "gh", "curl", "dropdb")


# ---------------------------------------------------------------------------
# Rule 2: a confirmation passes only when the owner typed it


def typed(argument, prompt):
    """True when `argument` (`confirm...=<value>`, `mode=apply`, a skill's name) is in
    `prompt` character for character, not preceded by a letter or a digit, and followed
    by the end, a white space, or one of ` ' " ) . , that is itself followed by the end
    or a white space."""
    if not prompt or not argument:
        return False
    start = prompt.find(argument)
    while start >= 0:
        end = start + len(argument)
        before = prompt[start - 1] if start else ""
        if not before.isalnum():
            after = prompt[end:end + 2]
            if not after or after[0].isspace():
                return True
            if after[0] in _END_MARKS and (len(after) == 1 or after[1].isspace()):
                return True
        start = prompt.find(argument, start + 1)
    return False


def _rule_2(command, i, first, kept_prompt):
    """The reason when the plugin's command at the word `i` of `command` is refused.
    `first`: the index of the command's first word that is not `VAR=value`."""
    words = command.words
    rest = words[i + 1:]
    confirmations = [a for a in rest if _CONFIRM.match(a)]
    if i != first:
        # Not the first word: after xargs, env, timeout, python3, `then`, `{`, or as
        # the value of a variable. By its path it is refused whatever its arguments
        # (they may come from elsewhere); by its bare name, which is also the name of a
        # folder, when it carries a confirmation.
        removing = APPLY in rest and any(a.endswith(REMOVING) for a in rest)
        if "/bin/" in words[i].replace("\\", "/") or confirmations or removing:
            return AS_WRITTEN % "VAR=value words only"
        return None
    asked = ", ".join(confirmations) or "confirm=..."
    if command.end == "`":
        return ("The guard of aleogr refuses a command of the tooling written with a "
                "backtick: its arguments cannot be read. " + TYPED % asked)
    for a in rest:
        if "$" in a or "`" in a or a.odd:
            return ("The guard of aleogr refuses a command of the tooling with an "
                    "argument the shell may expand ($, a backtick, an unquoted {, *, "
                    "?, [ or backslash): its value cannot be read. " + TYPED % asked)
    for a in confirmations:
        if a.endswith("=") and a.count("=") == 1:
            return ("The guard of aleogr refuses the confirmation %s: it has no "
                    "value. " % a) + TYPED % a
        if kept_prompt is None:
            return ("The guard of aleogr found no prompt of the owner kept for this "
                    "session, so the confirmation %s cannot pass. " % a) + TYPED % a
        if not typed(a, kept_prompt):
            return ("The owner did not type the confirmation %s in the last prompt. "
                    % a) + TYPED % a
    skill = next((a for a in rest if not a.startswith("--")), "")
    if skill.endswith(REMOVING) and APPLY in rest:
        if not (typed(skill, kept_prompt) and typed(APPLY, kept_prompt)):
            return REMOVAL % skill
    return None


# ---------------------------------------------------------------------------
# The decision


def _unreadable(text, why):
    if _NAMED.search(text) or (_DROP_DATABASE.search(text)
                               and _DATABASE_NAMED.search(text)):
        return ("The guard of aleogr cannot read this command line as shell (%s) and "
                "it names gcloud, gh, curl, dropdb or psql. %s" % (why, OWNERS))
    if _PLUGIN_NAMED.search(text) and ("confirm" in text or APPLY in text):
        return ("The guard of aleogr cannot read this command line as shell (%s) and "
                "it gives a confirmation to a command of the tooling. " % why
                ) + TYPED % "confirm=..."
    return None


def _kept_folder_named():
    return ("The guard of aleogr refuses what names the folder where it keeps the "
            "owner's prompts (%s...). %s" % (KEPT_FOLDER_PREFIX, OWNERS))


def _command_refusal(command, kept_prompt, nested, seen):
    """The reason when a simple command is refused; the strings it gives to a shell
    (after `-c` of sh, bash, zsh or dash, and what follows `eval`) are added to
    `nested`. Every word whose base name is gcloud, gh, curl or dropdb begins a
    candidate of rule 1 that runs to the command's end (so `sudo`, `env X=1` and
    `timeout 5` before the tool change nothing)."""
    words = command.words
    first = 0
    while first < len(words) and _ASSIGNMENT.match(words[first]):
        first += 1
    for i, w in enumerate(words):
        if KEPT_FOLDER_PREFIX in w:
            return _kept_folder_named()
        name = _name(w)
        if name in RULE_1_TOOLS:
            why = _rule_1(name, words[i + 1:])
        elif name in PLUGINS:
            why = _rule_2(command, i, first, kept_prompt)
        elif name in SHELLS:
            why = None
            for j in range(i + 1, len(words) - 1):
                if _SHELL_C.fullmatch(words[j]):
                    nested.append(words[j + 1])
                    break
        elif name == "eval":
            why = None
            nested.append(" ".join(words[i + 1:]))
        else:
            continue
        if why:
            return why
        seen[0] += 1
        if seen[0] > MAX_CANDIDATES:
            raise TooMany()
    return None


def _scan(text, kept_prompt, depth, seen):
    if depth > MAX_DEPTH:
        return _unreadable(text, "a shell inside a shell, more than %d deep" % MAX_DEPTH)
    try:
        commands, nested = split_line(text)
    except Unreadable as e:
        return _unreadable(text, str(e))
    for command in commands:
        why = _command_refusal(command, kept_prompt, nested, seen)
        if why:
            return why
    for inner in nested:
        why = _scan(inner, kept_prompt, depth + 1, seen)
        if why:
            return why
    return None


def decide(event, kept_prompt):
    """None when the tool call of `event` (the JSON of a `PreToolUse` hook) may run, or
    the reason it is refused. `kept_prompt`: the session's last prompt, or None when
    none is kept. It reads nothing but its arguments.
    Raises ValueError when the event is not a tool call's."""
    _need_common()
    if not isinstance(event, dict):
        raise ValueError("the hook's input is not an object")
    tool = event.get("tool_name", "Bash")
    tool_input = event.get("tool_input")
    if tool in FILE_TOOLS:
        if not isinstance(tool_input, dict):
            raise ValueError("the hook's input has no tool input")
        for key in FILE_KEYS:
            path = tool_input.get(key)
            if isinstance(path, str) and KEPT_FOLDER_PREFIX in path:
                return _kept_folder_named()
        return None
    if tool != "Bash":
        return None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        raise ValueError("the hook's input has no command")
    if KEPT_FOLDER_PREFIX in command:
        return _kept_folder_named()
    if _DROP_DATABASE.search(command) and _DATABASE_NAMED.search(command):
        return ("The guard of aleogr refuses a line that holds DROP DATABASE and names "
                "psql, gcloud, mysql or dropdb: it destroys. %s" % OWNERS)
    try:
        return _scan(command, kept_prompt, 0, [0])
    except TooMany:
        return ("The guard of aleogr refuses a line with more than %d commands of "
                "gcloud, gh, curl, a shell or the tooling: it does not read that many. "
                "%s" % (MAX_CANDIDATES, OWNERS))


# ---------------------------------------------------------------------------
# The kept prompt


def _uid():
    return os.getuid() if hasattr(os, "getuid") else None


def _private(st, directory):
    """True when `st` is a real folder (or a regular file), owned by this user, with no
    permission for its group or others. With no user id (Windows): only the kind."""
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(st.st_mode):
        return False
    uid = _uid()
    if uid is not None and (st.st_uid != uid or stat.S_IMODE(st.st_mode) & 0o077):
        return False
    return True


def kept_folder(top=None, create=False):
    """The folder of the kept prompts, `<system temporary folder>/aleogr-guard-<uid>`
    (under `top` in the unit tests), or None when it is missing and not `create`, or is
    not private: a link, not a folder, someone else's, or open to the group or others."""
    uid = _uid()
    path = os.path.join(top or _need_common().system_temp_dir(),
                        KEPT_FOLDER_PREFIX + ("user" if uid is None else str(uid)))
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if not create:
            return None
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        except OSError:
            return None
        try:
            st = os.lstat(path)
        except OSError:
            return None
    except OSError:
        return None
    return path if _private(st, directory=True) else None


def _valid_session(session_id):
    return isinstance(session_id, str) and bool(_SESSION.fullmatch(session_id))


def _sweep(folder, now=None):
    now = time.time() if now is None else now
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        try:
            st = os.lstat(path)
            if stat.S_ISREG(st.st_mode) and now - st.st_mtime > KEPT_MAX_AGE:
                os.unlink(path)
        except OSError:
            pass


def keep_prompt(session_id, prompt, top=None):
    """Keep `prompt` as the last prompt of the session, whole, in a file of mode 0600;
    True when kept. When it cannot be kept, the prompt kept before is removed: a
    confirmation of an older prompt never passes for a newer one."""
    if not _valid_session(session_id):
        return False
    folder = kept_folder(top, create=True)
    if folder is None:
        return False
    _sweep(folder)
    path = os.path.join(folder, session_id)
    scratch = os.path.join(folder, ".%s.%d.tmp" % (session_id, os.getpid()))
    try:
        if not isinstance(prompt, str):
            raise ValueError("no prompt")
        data = prompt.encode("utf-8", "surrogatepass")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(scratch, flags | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(scratch, path)
        return True
    except (OSError, ValueError):
        for leftover in (scratch, path):
            try:
                os.unlink(leftover)
            except OSError:
                pass
        return False


def read_kept_prompt(session_id, top=None):
    """The session's last prompt, or None: no valid session, no private folder, no
    private file, or a file that cannot be read."""
    if not _valid_session(session_id):
        return None
    folder = kept_folder(top)
    if folder is None:
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(os.path.join(folder, session_id), flags)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            if not _private(os.fstat(f.fileno()), directory=False):
                return None
            data = f.read(KEPT_MAX_BYTES + 1)
        if len(data) > KEPT_MAX_BYTES:
            return None
        return data.decode("utf-8", "surrogatepass")
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# The hook


def deny(reason):
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }})


def handle(raw, top=None):
    """The text to print (or None: nothing) for the hook's input `raw` (bytes or text).
    Anything unexpected denies on `PreToolUse` and never blocks on `UserPromptSubmit`."""
    name = None
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "surrogatepass")
        if '"UserPromptSubmit"' in raw:
            name = "UserPromptSubmit"  # even when what follows fails: never blocked
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError("the hook's input is not an object")
        name = event.get("hook_event_name")
        if name == "UserPromptSubmit":
            keep_prompt(event.get("session_id"), event.get("prompt"), top)
            return None
        if name != "PreToolUse":
            if name is None:
                raise ValueError("the hook's input names no event")
            return None
        why = decide(event, read_kept_prompt(event.get("session_id"), top))
        return deny(why) if why else None
    except Exception as e:  # noqa: BLE001 - the guard fails closed, with the reason
        if name == "UserPromptSubmit":
            return None
        return deny("The guard of aleogr could not read this command (%s: %s), so it "
                    "is refused. %s" % (type(e).__name__, e, OWNERS))


def main(stdin=None, stdout=None, top=None):
    stdin = stdin or getattr(sys.stdin, "buffer", sys.stdin)
    stdout = stdout or sys.stdout
    try:
        raw = stdin.read()
    except Exception:  # noqa: BLE001
        raw = b""
    out = handle(raw, top)
    if out:
        stdout.write(out + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
