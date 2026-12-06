"""Unit tests of the guard, the hook of the plugin `aleogr` (scripts/guard.py): what it
refuses on a Bash command (rule 1), a confirmation that passes only when the owner
typed it (rule 2), the kept prompt, and the script end to end by its standard input.

Run: python3 -m unittest discover -s .claude-plugin/tests/unit
No provider is reached and nothing is run: the guard only reads a command line.
"""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from helpers import PLUGINS, aleogr_common, plugin_commands  # noqa: E402

GUARD = os.path.join(PLUGINS, "aleogr", "scripts", "guard.py")
HOOKS = os.path.join(PLUGINS, "aleogr", "hooks", "hooks.json")


def _load():
    spec = importlib.util.spec_from_file_location("aleogr_test_guard", GUARD)
    module = importlib.util.module_from_spec(spec)
    sys.modules["aleogr_test_guard"] = module
    spec.loader.exec_module(module)
    return module


guard = _load()

BIN = '"/home/x/.claude/plugins/cache/aleogr/aleogr/0.21.0/bin/aleogr"'
BIN_GCP = '"/home/x/.claude/plugins/cache/aleogr/aleogr-cloud-gcp/0.21.0/bin/aleogr-cloud-gcp"'
TYPED = "/aleogr:project-apply confirmRemove=demo.pilot-dev.example.dev"
APPLY = BIN + " project-apply 'confirmRemove=demo.pilot-dev.example.dev'"


def event(command, session="s-1"):
    return {"hook_event_name": "PreToolUse", "session_id": session, "tool_name": "Bash",
            "permission_mode": "auto", "tool_input": {"command": command}}


def decide(command, prompt=None):
    return guard.decide(event(command), prompt)


class Rule1(unittest.TestCase):
    REFUSED = [
        "gcloud run services delete demo-web --region=us-central1 --project=p",
        "gcloud sql instances delete shared --project=p",
        "gcloud beta run domain-mappings delete --domain=a.example.dev --project=p",
        "gcloud projects delete example-project",
        "gcloud projects set-iam-policy example-project policy.json",
        "gcloud projects remove-iam-policy-binding example-project "
        "--member=user:someone@example.com --role=roles/viewer",
        "gcloud run services remove-iam-policy-binding demo-web --member=allUsers "
        "--role=roles/run.invoker",
        "gcloud sql users set-password postgres --instance=shared --prompt-for-password",
        "gcloud --project p run services delete demo-web",
        "gcloud run services add-iam-policy-binding demo-web --member=allUsers "
        "--role=roles/run.invoker",
        "gcloud run services add-iam-policy-binding demo-web --member allAuthenticatedUsers "
        "--role=roles/run.invoker",
        "gcloud run services add-iam-policy-binding demo-web --member=ALLUSERS "
        "--role=roles/run.invoker",
        "gcloud run deploy demo-web --image=x --allow-unauthenticated",
        "gcloud run services update demo-web --no-iap",
        "gcloud run services update demo-web --no-invoker-iam-check",
        "gcloud beta run domain-mappings create --domain=a.example.dev --service=demo-web",
        "gcloud run domain-mappings update --domain=a.example.dev",
        "gcloud beta run domain-mappings",
        "gh repo delete example-org/example-repo --yes",
        "gh repo archive example-org/example-repo",
        "gh repo edit example-org/example-repo --visibility public",
        "gh repo edit example-org/example-repo --visibility=private "
        "--accept-visibility-change-consequences",
        "gh secret delete TOKEN",
        "gh secret remove TOKEN",
        "gh variable delete NAME -R example-org/example-repo",
        "gh api -X DELETE repos/example-org/example-repo",
        "gh api repos/example-org/example-repo --method delete",
        "gh api --method=DELETE repos/example-org/example-repo",
        "gh api -XDELETE repos/example-org/example-repo",
        "gh api -iX DELETE repos/example-org/example-repo",
        "curl -X DELETE https://api.cloudflare.com/client/v4/zones/z/dns_records/r",
        "curl --request PUT https://api.cloudflare.com/client/v4/zones/z/dns_records/r",
        "curl --request=PATCH https://sqladmin.googleapis.com/v1/projects/p/instances/i",
        "curl -XDELETE https://run.googleapis.com/v2/projects/p/locations/l/services/s",
        "curl -s -X delete -H 'Authorization: Bearer x' https://API.CLOUDFLARE.COM/client/v4/x",
        "curl -sXDELETE https://api.cloudflare.com/client/v4/zones/z/dns_records/r",
        "curl -sX DELETE https://api.cloudflare.com/client/v4/zones/z/dns_records/r",
        "curl -sSXpatch https://run.googleapis.com/v2/x",
        "curl -sX \"$M\" https://api.cloudflare.com/client/v4/zones/z/dns_records/r",
        "curl -sXPURGE https://api.cloudflare.com/client/v4/zones/z",
        "curl https://api.cloudflare.com/client/v4/zones/z -sX",
        "gcloud --project p --region r artifacts docker images delete IMG",
        "gcloud --project p --region r --format json run services delete demo-web",
        "gcloud a b c d e f g h set-iam-policy x",
        "gcloud a b c d e f g h remove-iam-policy-binding x",
        "gcloud a b c d e f g h set-password x",
        "gcloud run services describe delete --region r",
        "gh -R example-org/example-repo secret delete TOKEN",
        "gh --repo example-org/example-repo variable delete NAME",
        "gh --repo=example-org/example-repo repo archive",
        "gh -R example-org/example-repo repo edit --visibility public",
        "gh -R example-org/example-repo api -X DELETE repos/example-org/example-repo",
        "gh api repos/example-org/example-repo -X PATCH -f visibility=public",
        "gh api repos/example-org/example-repo -X PATCH -f private=false",
        "gh api repos/example-org/example-repo --method PUT -F private=false",
        "gh api repos/example-org/example-repo --method=patch --field visibility=public",
        "gh api repos/example-org/example-repo -XPATCH --raw-field visibility=public",
        "gh api repos/example-org/example-repo -X PATCH -fvisibility=public",
        "gh api repos/example-org/example-repo -X PATCH -Fprivate=false",
        "gh api repos/example-org/example-repo -X PATCH --field=visibility=public",
        "gh api repos/example-org/example-repo -X PATCH --raw-field=private=false",
        "psql -c 'x' # drop database",
        "mysql -e 'drop database demo'",
        "gcloud sql connect shared <<< 'drop database demo'",
        "dropdb demo",
        "/usr/bin/dropdb --if-exists demo",
        "psql -c 'DROP DATABASE demo'",
        "psql -c 'drop   database demo'",
        "echo 'Drop Database demo;' | psql",
    ]
    PASSED = [
        "gcloud run services describe demo-web --region=us-central1 --project=p --format=json",
        "gcloud beta run domain-mappings list --project=p",
        "gcloud beta run domain-mappings describe --domain=a.example.dev --project=p",
        "gcloud run services list --project=p",
        "gcloud run services get-iam-policy demo-web --format=json",
        "gcloud run services describe delete-me",
        "gcloud projects list --filter=name:delete",
        "gcloud logging read textPayload:delete --limit 5",
        "curl -sS https://api.cloudflare.com/client/v4/zones",
        "curl -sXGET https://api.cloudflare.com/client/v4/zones",
        "curl -sX POST https://api.cloudflare.com/client/v4/zones/z/dns_records -d '{}'",
        "curl -sXDELETE http://localhost:8080/items/1",
        "gh -R example-org/example-repo secret list",
        "gh -R example-org/example-repo pr view 3",
        "gh api repos/example-org/example-repo -X PATCH -f description=x",
        "gh api repos/example-org/example-repo --jq .private",
        "gh api repos/example-org/example-repo --jq .visibility",
        "gh api -X POST repos/example-org/example-repo/issues -f title=visibility=public",
        "grep -rn 'drop database' docs/",
        "git log --oneline | grep -i 'drop database'",
        "git commit -m 'docs: DROP DATABASE is refused'",
        "gcloud run services add-iam-policy-binding demo-web "
        "--member=user:someone@example.com --role=roles/run.invoker",
        "gcloud projects list",
        "gcloud auth list",
        "gcloud run deploy demo-web --image=x --no-allow-unauthenticated",
        "gh api repos/example-org/example-repo",
        "gh api repos/example-org/example-repo/pulls -f title=x -f head=y -f base=main",
        "gh api -X POST repos/example-org/example-repo/issues -f title=x",
        "gh api --method PATCH repos/example-org/example-repo -f description=x",
        "gh api repos/example-org/example-repo -H 'X-GitHub-Api-Version: 2022-11-28'",
        "gh pr create --title 'Remove the delete' --body 'x'",
        "gh pr view 12 --json state",
        "gh pr list",
        "gh repo view example-org/example-repo",
        "gh repo edit example-org/example-repo --description x",
        "gh secret list",
        "gh variable set NAME --body x",
        "curl https://api.cloudflare.com/client/v4/zones",
        "curl -X GET https://api.cloudflare.com/client/v4/zones",
        "curl -X POST https://api.cloudflare.com/client/v4/zones/z/dns_records -d '{}'",
        "curl -X DELETE https://example.com/thing",
        "curl -X PUT http://localhost:8080/x",
        "git push",
        "git push -u origin claude/some-branch",
        "git status && git diff",
        "git commit -m 'remove gcloud run services delete from the docs'",
        "git branch -d old",
        "grep -r gcloud .",
        "grep -rn 'gh repo delete' docs",
        "ls -la",
        "python3 -m unittest discover -s .claude-plugin/tests/unit",
        "rm -rf build",
        "psql -c 'select 1'",
        "createdb demo",
        BIN + " project-plan",
        BIN + " project-plan 'project=demo' 2>&1 | tail -n 20",
        BIN_GCP + " gcp_deploy-describe 'project=demo'",
        "",
    ]

    def test_refused(self):
        for line in self.REFUSED:
            with self.subTest(line=line):
                why = decide(line)
                self.assertIsNotNone(why)
                self.assertTrue(why.endswith(guard.OWNERS), why)

    def test_passed(self):
        for line in self.PASSED:
            with self.subTest(line=line):
                self.assertIsNone(decide(line))

    def test_the_usual_commit_and_pull_request_with_a_message_pass(self):
        message = ("The guard refuses gcloud run services delete and gh repo delete\n\n"
                   "It doesn't refuse a read; \"quoted\" too.\n")
        for line in (
                "git commit -m \"$(cat <<'EOF'\n" + message + "EOF\n)\"",
                "gh pr create --title x --body \"$(cat <<'EOF'\n" + message + "EOF\n)\"",
                "cat > notes.txt <<EOF\n" + message + "EOF",
        ):
            with self.subTest(line=line):
                self.assertIsNone(decide(line))

    def test_a_here_document_is_shell_only_for_a_shell(self):
        delete = "gcloud projects delete example-project"
        for line in (
                "bash <<EOF\n" + delete + "\nEOF",
                "sudo bash -s <<EOF\n" + delete + "\nEOF",
                "cat <<EOF | sh\n" + delete + "\nEOF",
                "cat <<EOF | tee x | sh\n" + delete + "\nEOF",
                "cat <<EOF |& bash\n" + delete + "\nEOF",
                "sh <<'EOF'\nit's gcloud\nEOF",
                "cat <<EOF\n$(" + delete + ")\nEOF",
                "cat <<EOF\nit's `" + delete + "`\nEOF",
                "gh pr create --body-file - <<EOF\nit's $(" + delete + ")\nEOF",
                "cat <<EOF\nx\nEOF\n" + delete,
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line))
        text = "- refuses `" + delete + "`\n- it's a net; \"quoted\" $(" + delete + ")\n"
        for line in (
                "bash <<EOF\ngcloud projects list\nEOF",
                "gh pr create --title x --body-file - <<'EOF'\n" + text + "EOF",
                "tee notes.md <<'EOF'\n" + text + "EOF",
                "cat > notes.md <<'EOF'\n" + text + "EOF",
                "python3 - <<'EOF'\nprint(\"it's curl\")\nEOF",
                "cat <<'EOF' || sh\n" + delete + "\nEOF",
                "gh pr create --title x --body-file - <<EOF\nIt's so; " + delete + "\nEOF",
                "cat <<\\EOF\n$(" + delete + ")\nEOF",
        ):
            with self.subTest(line=line):
                self.assertIsNone(decide(line))

    def test_only_the_substitution_of_a_quoted_string_is_read(self):
        delete = "gcloud projects delete example-project"
        for line in (
                "git commit -m \"it's $(date): gcloud\"",
                "echo \"a `date` it's gh\"",
                "git commit -m \"" + delete + " $(date)\"",
                "echo \"$(echo \"it's\")\"",
        ):
            with self.subTest(line=line):
                self.assertIsNone(decide(line))
        for line in (
                "echo \"$(" + delete + ")\"",
                "echo \"it's $(" + delete + ") gh\"",
                "echo \"it's `" + delete + "` gh\"",
                "echo \"$(echo \"$(" + delete + ")\")\"",
                "echo \"$(echo ')'; " + delete + ")\"",
                "echo \"$( (true) && " + delete + ")\"",
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line))


class Splits(unittest.TestCase):
    DELETE = "gcloud projects delete example-project"

    def test_refused_wherever_the_command_is(self):
        for line in (
                "ls && " + self.DELETE,
                "ls || " + self.DELETE,
                "ls; " + self.DELETE,
                "ls;" + self.DELETE,
                "ls & " + self.DELETE,
                "echo y | " + self.DELETE,
                "echo y|" + self.DELETE,
                "(" + self.DELETE + ")",
                "( cd x && " + self.DELETE + " )",
                "x=$(" + self.DELETE + ")",
                "echo \"$(" + self.DELETE + ")\"",
                "echo \"`" + self.DELETE + "`\"",
                "echo `" + self.DELETE + "`",
                "ls\n" + self.DELETE,
                "ls &&\n  " + self.DELETE,
                "gcloud projects \\\n  delete example-project",
                "bash -c '" + self.DELETE + "'",
                "sh -c \"" + self.DELETE + "\"",
                "bash -lc '" + self.DELETE + "'",
                "/bin/zsh -c 'ls; " + self.DELETE + "'",
                "bash -c \"sh -c 'dash -c \\\"" + self.DELETE + "\\\"'\"",
                "eval " + self.DELETE,
                "eval '" + self.DELETE + "'",
                "/usr/bin/gcloud projects delete example-project",
                "'/opt/google cloud/bin/gcloud' projects delete example-project",
                "sudo " + self.DELETE,
                "env X=1 " + self.DELETE,
                "X=1 " + self.DELETE,
                "timeout 5 " + self.DELETE,
                "xargs " + self.DELETE,
                "gcloud.cmd projects delete example-project",
                "gcloud projects 'delete' example-project",
                "$'gcloud' projects delete example-project",
                "gcloud projects $\"delete\" example-project",
                "gcloud projects de\"le\"te example-project",
                "gcloud projects delete example-project 2>&1",
                "gcloud run services update demo-web --description ';' --no-iap",
                "gcloud run services update demo-web --description '&&' --no-iap",
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line))

    def test_what_follows_a_command_is_not_its_words(self):
        for line in (
                "gcloud projects list && echo delete",
                "gcloud projects list; rm delete",
                "gcloud projects list | grep delete",
                "gcloud projects list\necho delete",
                "gh api repos/example-org/example-repo; curl -X DELETE https://example.com/x",
                "curl https://api.cloudflare.com/client/v4/zones && curl -X DELETE "
                "https://example.com/x",
                "bash -c 'gcloud projects list'",
                "bash script.sh -c",
                "gcloud projects list 2>&1 | tail -n 3",
                "gcloud projects list &> out.txt",
        ):
            with self.subTest(line=line):
                self.assertIsNone(decide(line))

    def test_deeper_than_three_shells_is_refused_when_it_names_a_tool(self):
        line = "gcloud projects list"
        for _ in range(guard.MAX_DEPTH + 1):
            line = "bash -c " + aleogr_common.quote_argument(line)
        self.assertIsNotNone(decide(line))
        line = "ls"
        for _ in range(guard.MAX_DEPTH + 1):
            line = "bash -c " + aleogr_common.quote_argument(line)
        self.assertIsNone(decide(line))

    def test_a_line_that_cannot_be_read(self):
        for line in ("gcloud projects list 'x", "echo \"x; gh pr list", "curl 'x",
                     "dropdb 'x", "psql 'x", "psql 'drop database", "mysql -e 'drop database",
                     BIN + " project-apply 'confirm=yes"):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line, "confirm=yes"))
        for line in ("echo 'x", "git commit -m \"x", "ls high'", BIN + " project-plan 'x",
                     "echo 'drop database", "echo \"$(date"):
            with self.subTest(line=line):
                self.assertIsNone(decide(line))

    def test_split_line(self):
        commands, nested = guard.split_line("a 'b c' \"d\"e ''; f|g || h")
        self.assertEqual([c.words for c in commands],
                         [["a", "b c", "de", ""], ["f"], ["g"], ["h"]])
        self.assertEqual([c.end for c in commands], [";", "|", "||", ""])
        self.assertEqual(nested, [])
        commands, nested = guard.split_line("a \"x $(b 'c)' d) y\" `e`")
        self.assertEqual([c.words for c in commands], [["b", "c)", "d"], ["a", "x $() y"],
                                                      ["e"]])
        commands, nested = guard.split_line("a \"x `b c` y\"")
        self.assertEqual(nested, ["b c"])
        for bad in ("a 'b", "a \"b", "a \"$(b\"", "a \"`b\""):
            with self.subTest(bad=bad):
                with self.assertRaises(guard.Unreadable):
                    guard.split_line(bad)

    def test_an_unquoted_mark_of_expansion_makes_a_word_odd(self):
        def odd(line):
            (command,), _ = guard.split_line(line)
            return [w.odd for w in command.words]
        self.assertEqual(odd("a 'b*' \"c{d,e}\" f\\'g 'h\\i' j\\\nk"), [False] * 6)
        self.assertEqual(odd("a* b{c,} d? [e] f\\g $'h' $\"i\" j"), [True] * 7 + [False])


class Rule2(unittest.TestCase):
    def test_typed_passes(self):
        self.assertIsNone(decide(APPLY, TYPED))
        self.assertIsNone(decide(BIN + " project-apply 'confirm=yes'",
                                 "/aleogr:project-apply confirm=yes"))
        self.assertIsNone(decide(BIN + " project-apply confirm=yes",
                                 "run /aleogr:project-apply with `confirm=yes` now"))
        self.assertIsNone(decide(
            BIN + " project-apply 'confirmVisibility=public' 'confirmPublic=web,api'",
            "/aleogr:project-apply confirmVisibility=public confirmPublic=web,api"))
        self.assertIsNone(decide(BIN_GCP + " gcp_address-setup 'mode=apply' "
                                 "'confirmRemove=demo.pilot-dev.example.dev'", TYPED))

    def test_the_next_command_passes_by_the_same_prompt(self):
        self.assertIsNone(decide(APPLY + " 'run=abc123def456'", TYPED))

    def test_not_typed_is_refused_with_the_argument(self):
        for prompt in ("yes, go on", "", "/aleogr:project-apply",
                       "/aleogr:project-apply confirmRemove=other.pilot-dev.example.dev",
                       "/aleogr:project-apply confirm=yes"):
            with self.subTest(prompt=prompt):
                why = decide(APPLY, prompt)
                self.assertIsNotNone(why)
                self.assertIn("confirmRemove=demo.pilot-dev.example.dev", why)
                self.assertIn("The owner types the confirmation as an argument of the "
                              "command", why)

    def test_one_of_two_not_typed_is_refused(self):
        why = decide(BIN + " project-apply 'confirm=yes' 'confirmPublic=web'",
                     "/aleogr:project-apply confirm=yes")
        self.assertIn("confirmPublic=web", why)

    def test_a_prefix_or_a_part_of_what_was_typed_is_refused(self):
        cases = (
            ("confirm=yes", "/aleogr:project-apply confirm=yesterday"),
            ("confirm=yes", "/aleogr:project-apply xconfirm=yes"),
            ("confirm=yes", "/aleogr:project-apply 2confirm=yes"),
            ("confirm=yes", "/aleogr:project-apply confirm=yes-no"),
            ("confirm=yes", "/aleogr:project-apply confirm=yes.no"),
            ("confirm=yes", "/aleogr:project-apply confirm=yes'x"),
            ("confirmRemove=a.example", "/x confirmRemove=a.example,b.example"),
            ("confirmRemove=a.example", "/x confirmRemove=a.example.dev"),
            ("confirmPublic=web", "/x confirmPublic=web,api"),
            ("confirm=yes", "/x `confirm=yes`."),
            ("confirm=yes", "/x Confirm=yes"),
            ("confirm=yes", "/x confirm= yes"),
            ("confirm=yes", "/x confirm=YES"),
        )
        for argument, prompt in cases:
            with self.subTest(argument=argument, prompt=prompt):
                self.assertFalse(guard.typed(argument, prompt))
                self.assertIsNotNone(decide(BIN + " project-apply '%s'" % argument, prompt))

    def test_typed_with_a_mark_after_it(self):
        for prompt in ("confirm=yes", "x confirm=yes y", "x\nconfirm=yes\ny",
                       "`confirm=yes`", "'confirm=yes'", "(confirm=yes)", "confirm=yes.",
                       "confirm=yes, then", "\"confirm=yes\" please",
                       "first confirm=yesterday then confirm=yes"):
            with self.subTest(prompt=prompt):
                self.assertTrue(guard.typed("confirm=yes", prompt))

    def test_no_kept_prompt_is_refused(self):
        why = decide(APPLY, None)
        self.assertIn("confirmRemove=demo.pilot-dev.example.dev", why)
        self.assertIsNone(decide(BIN + " project-plan", None))
        self.assertIsNone(decide(BIN + " project-apply", None))

    def test_any_key_that_begins_with_confirm(self):
        for argument in ("confirm=yes", "confirmVisibility=public", "confirmPublic=web",
                         "confirmRemove=a.example.dev", "confirmAnything=1", "confirm2=x"):
            with self.subTest(argument=argument):
                line = BIN_GCP + " some-skill '%s'" % argument
                self.assertIsNotNone(decide(line, "go on"))
                self.assertIsNone(decide(line, "/x " + argument))
        self.assertIsNone(decide(BIN + " project-plan 'reconfirm=yes'", "go on"))

    def test_a_dollar_or_a_backtick_in_a_word_is_refused(self):
        prompt = "/aleogr:project-apply confirm=yes"
        for line in (
                BIN + " project-apply \"confirm=$X\"",
                BIN + " project-apply confirm=$X",
                BIN + " project-apply $ARGS",
                BIN + " project-apply 'confirm=yes' \"$EXTRA\"",
                BIN + " project-apply confirm=$(echo yes)",
                BIN + " project-apply confirm=`echo yes`",
                BIN + " project-apply `echo confirm=yes`",
                BIN + " project-apply 'confirm=yes' 'x=`y`'",
                BIN + " project-apply confirm=",
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line, prompt + " confirm= $X $ARGS"))

    def test_wherever_the_plugin_command_is_first(self):
        tail = " project-apply 'confirm=yes'"
        for line in (
                "cd /tmp && " + BIN + tail,
                "bash -c \"" + BIN.strip('"') + " project-apply confirm=yes\"",
                "X=1 Y=2 " + BIN + tail,
                "aleogr" + tail,
                "cd bin && ./aleogr-cloud-gcp" + tail,
                "\"${CLAUDE_PLUGIN_ROOT}/bin/aleogr\"" + tail,
                "C:\\\\plugins\\\\aleogr\\\\bin\\\\aleogr.cmd" + tail,
                BIN + " --json project-apply 'confirm=yes' 2>&1 | tee log",
                BIN + " project-apply \\\n  'confirm=yes'",
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line, "yes, go on"))
                self.assertIsNone(decide(line, "/aleogr:project-apply confirm=yes"))

    def test_a_plugin_command_that_is_not_first_is_refused(self):
        path = BIN.strip('"')
        typed = "/aleogr:project-apply confirm=yes"
        for line in (
                "env X=1 " + path + " project-apply confirm=yes",
                "python3 " + path + " project-apply confirm=yes",
                "timeout 600 " + path + " project-apply confirm=yes",
                "nohup " + path + " project-apply confirm=yes &",
                "eval " + path + " project-apply confirm=yes",
                "echo confirm=yes | xargs " + path + " project-apply",
                "xargs " + path + " project-apply <<< confirm=yes",
                "xargs " + path + " project-plan",
                "if true; then " + path + " project-apply confirm=yes; fi",
                "{ " + path + " project-apply confirm=yes; }",
                "B=" + path + "; $B project-apply confirm=yes",
                "xargs aleogr project-apply confirm=yes",
                "env aleogr-cloud-gcp gcp_address-remove mode=apply hosts=a.example.dev",
        ):
            with self.subTest(line=line):
                why = decide(line, typed + " /aleogr-cloud-gcp:gcp_address-remove mode=apply")
                self.assertIsNotNone(why)
                self.assertIn("as the skill writes it", why)

    def test_an_argument_the_shell_would_expand_is_refused(self):
        prompt = "/aleogr:project-apply confirmRemove=a.example.dev"
        path = BIN.strip('"')
        for line in (
                path + " project-apply $'confirmRemove=a.example.dev'",
                path + " project-apply $'\\x63onfirmRemove=a.example.dev'",
                path + " project-apply $\"confirmRemove=a.example.dev\"",
                path + " project-apply confirmRemove=a.example.{dev,}",
                path + " project-apply {confirmRemove=a.example.dev,}",
                path + " project-apply c*=a.example.dev",
                path + " project-apply confirmRemove=a.example.de?",
                path + " project-apply confirmRemove=a.example.de[v]",
                path + " project-apply confirm\\Remove=a.example.dev",
                path + " project-plan x*",
        ):
            with self.subTest(line=line):
                self.assertIsNotNone(decide(line, prompt))
        for line in (
                path + " project-apply 'confirmRemove=a.example.dev' 'note=a*b{c}[d]?'",
                path + " project-apply 'confirmRemove=a.example.dev' 'note=it'\\''s'",
                path + " project-apply \"confirmRemove=a.example.dev\"",
        ):
            with self.subTest(line=line):
                self.assertIsNone(decide(line, prompt))

    def test_other_commands_may_carry_the_word(self):
        for line in ("echo confirm=yes", "git commit -m 'confirm=yes is typed'",
                     "ls .claude-plugin/plugins/aleogr $HOME",
                     "grep -rn 'confirm=yes' .claude-plugin/plugins/aleogr",
                     "./run.sh confirm=yes"):
            with self.subTest(line=line):
                self.assertIsNone(decide(line, "go on"))

    def test_the_seven_plugins(self):
        self.assertEqual(sorted(guard.PLUGINS), plugin_commands())
        self.assertEqual(len(guard.PLUGINS), 7)


class Removal(unittest.TestCase):
    """A skill that removes, in mode=apply, is the owner's to ask."""
    GCP = BIN_GCP + " gcp_address-remove 'mode=apply' 'hosts=demo.pilot-dev.example.dev'"
    DNS = ('"/home/x/.claude/plugins/cache/aleogr/aleogr-dns-cloudflare/0.21.0/bin/'
           'aleogr-dns-cloudflare" cloudflare_record-remove \'mode=apply\' '
           "'hosts=demo.pilot-dev.example.dev'")

    def test_not_asked_is_refused(self):
        for line in (self.GCP, self.DNS, self.GCP + " 'confirm=yes'",
                     BIN_GCP + " --json gcp_access-remove 'person=x' 'mode=apply'",
                     BIN_GCP + " gcp_access-remove 'mode=plan' 'mode=apply'",
                     BIN + " some_thing-remove mode=apply",
                     "aleogr-stack-go not-built-yet-remove mode=apply"):
            for prompt in ("yes, go on", None, "", "/aleogr:project-apply confirm=yes",
                           "/aleogr-cloud-gcp:gcp_address-remove hosts=x",
                           "mode=apply", "run it with mode=apply please",
                           "/aleogr-cloud-gcp:gcp_address-remove mode=plan",
                           "/aleogr-cloud-gcp:gcp_address-remover mode=apply",
                           "/aleogr-cloud-gcp:gcp_address-remove mode=applying",
                           "/aleogr-cloud-gcp:xgcp_address-remove xmode=apply"):
                with self.subTest(line=line, prompt=prompt):
                    why = decide(line, prompt)
                    self.assertIsNotNone(why)
                    if "confirm=yes" not in line:
                        self.assertIn("by typing the skill's own command with mode=apply, "
                                      "or through /aleogr:project-apply confirmRemove=",
                                      why)

    def test_asked_by_the_owner_passes(self):
        self.assertIsNone(decide(
            self.GCP, "/aleogr-cloud-gcp:gcp_address-remove mode=apply "
                      "hosts=demo.pilot-dev.example.dev"))
        self.assertIsNone(decide(
            self.GCP, "/aleogr-cloud-gcp:gcp_address-remove hosts=x mode=apply"))
        self.assertIsNone(decide(
            self.DNS, "run `cloudflare_record-remove` with `mode=apply`"))
        self.assertIsNone(decide(
            self.GCP + " 'run=abc123def456'",
            "/aleogr-cloud-gcp:gcp_address-remove mode=apply"))

    def test_another_skill_asked_is_refused(self):
        self.assertIsNotNone(decide(
            self.DNS, "/aleogr-cloud-gcp:gcp_address-remove mode=apply"))

    def test_the_plan_and_the_other_skills_pass(self):
        for line in (BIN_GCP + " gcp_address-remove 'hosts=demo.pilot-dev.example.dev'",
                     BIN_GCP + " gcp_address-remove 'mode=plan' 'hosts=a.example.dev'",
                     BIN_GCP + " gcp_address-setup 'mode=apply' 'hosts=a.example.dev'",
                     BIN_GCP + " --read-only gcp_address-remove",
                     BIN + " project-access 'person=x' 'remove=yes'",
                     BIN + " project-declare 'environment=dev' 'tenant=demo' 'remove=yes'"):
            with self.subTest(line=line):
                self.assertIsNone(decide(line, "go on"))
                self.assertIsNone(decide(line, None))


class KeptFolderNamed(unittest.TestCase):
    def test_a_bash_line_that_names_the_kept_folder_is_refused(self):
        for line in ("cat /tmp/aleogr-guard-1000/s-1",
                     "echo confirm=yes > /tmp/aleogr-guard-1000/s-1",
                     "ls /tmp | grep aleogr-guard-",
                     "rm -rf /tmp/aleogr-gu''ard-1000",
                     "python3 -c 'open(\"/tmp/aleogr-guard-1000/s\", \"w\")'"):
            with self.subTest(line=line):
                why = decide(line, "go on")
                self.assertIsNotNone(why)
                self.assertTrue(why.endswith(guard.OWNERS))
        self.assertIsNone(decide("ls /tmp/aleogr-runs-1000", "go on"))

    def test_a_file_tool_on_the_kept_folder_is_refused(self):
        for tool, key in (("Write", "file_path"), ("Edit", "file_path"),
                          ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")):
            with self.subTest(tool=tool):
                ev = {"hook_event_name": "PreToolUse", "session_id": "s-1",
                      "tool_name": tool,
                      "tool_input": {key: "/tmp/aleogr-guard-1000/s-1", "content": "x"}}
                self.assertIsNotNone(guard.decide(ev, None))
                ev["tool_input"] = {key: "/tmp/../tmp/./aleogr-guard-user/x"}
                self.assertIsNotNone(guard.decide(ev, None))
                ev["tool_input"] = {key: "/home/x/project/notes.md",
                                    "content": "aleogr-guard- and gcloud projects delete x"}
                self.assertIsNone(guard.decide(ev, None))
                ev["tool_input"] = {}
                self.assertIsNone(guard.decide(ev, None))
                ev["tool_input"] = None
                with self.assertRaises(ValueError):
                    guard.decide(ev, None)


class Long(unittest.TestCase):
    def test_a_very_long_line_is_decided_quickly(self):
        for line in ("gcloud " + "a " * 200000, "echo " + "a " * 200000,
                     BIN + " project-plan " + "a " * 200000,
                     "echo " + "\"$(x)\" " * 20000, "x <<A\n" * 5000):
            began = time.time()
            self.assertIsNone(decide(line, "x"))
            self.assertLess(time.time() - began, 2)

    def test_too_many_candidates_in_a_line_are_refused(self):
        began = time.time()
        self.assertIsNotNone(decide("gcloud " * 20000, "x"))
        self.assertIsNone(decide("ls " + "gcloud " * 20, "x"))
        self.assertLess(time.time() - began, 2)


class Decide(unittest.TestCase):
    def test_another_tool_passes(self):
        self.assertIsNone(guard.decide({"hook_event_name": "PreToolUse",
                                        "tool_name": "Read",
                                        "tool_input": {"file_path": "x"}}, None))

    def test_no_command_raises(self):
        for bad in ({"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": {}},
                    {"tool_name": "Bash", "tool_input": {"command": 3}}, [], None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    guard.decide(bad, None)


class KeptPrompt(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp(prefix="aleogr-guard-test-")
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)

    def folder(self):
        uid = os.getuid() if hasattr(os, "getuid") else "user"
        return os.path.join(self.top, "aleogr-guard-%s" % uid)

    def test_kept_and_read_whole(self):
        text = "/aleogr:project-apply confirm=yes\nsecond line \u00e7\n"
        self.assertTrue(guard.keep_prompt("s-1", text, self.top))
        self.assertEqual(guard.read_kept_prompt("s-1", self.top), text)
        self.assertTrue(guard.keep_prompt("s-1", "next", self.top))
        self.assertEqual(guard.read_kept_prompt("s-1", self.top), "next")
        self.assertEqual(os.listdir(self.folder()), ["s-1"])

    @unittest.skipUnless(hasattr(os, "getuid"), "no modes of files here")
    def test_modes(self):
        guard.keep_prompt("s-1", "x", self.top)
        self.assertEqual(os.stat(self.folder()).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(os.path.join(self.folder(), "s-1")).st_mode & 0o777, 0o600)

    def test_another_session_is_not_read(self):
        guard.keep_prompt("s-1", "confirm=yes", self.top)
        self.assertIsNone(guard.read_kept_prompt("s-2", self.top))

    def test_nothing_kept(self):
        self.assertIsNone(guard.read_kept_prompt("s-1", self.top))
        self.assertFalse(os.path.exists(self.folder()))

    def test_a_session_id_that_is_not_a_plain_name_keeps_nothing(self):
        for bad in ("", "a/b", "../x", ".", "a b", "a" * 129, None, 3, "a\n", "\u00e7"):
            with self.subTest(bad=bad):
                self.assertFalse(guard.keep_prompt(bad, "confirm=yes", self.top))
                self.assertIsNone(guard.read_kept_prompt(bad, self.top))
        self.assertTrue(guard.keep_prompt("a" * 128, "x", self.top))

    def test_a_prompt_that_cannot_be_kept_removes_the_one_before(self):
        guard.keep_prompt("s-1", "confirm=yes", self.top)
        self.assertFalse(guard.keep_prompt("s-1", None, self.top))
        self.assertIsNone(guard.read_kept_prompt("s-1", self.top))

    @unittest.skipUnless(hasattr(os, "getuid"), "no modes of files here")
    def test_a_folder_that_is_not_private_is_refused(self):
        os.mkdir(self.folder(), 0o755)
        os.chmod(self.folder(), 0o755)
        self.assertFalse(guard.keep_prompt("s-1", "confirm=yes", self.top))
        self.assertIsNone(guard.read_kept_prompt("s-1", self.top))
        self.assertEqual(os.listdir(self.folder()), [])

    @unittest.skipUnless(hasattr(os, "symlink"), "no links here")
    def test_a_link_in_place_of_the_folder_is_refused(self):
        real = os.path.join(self.top, "real")
        os.mkdir(real, 0o700)
        os.symlink(real, self.folder())
        self.assertFalse(guard.keep_prompt("s-1", "confirm=yes", self.top))
        self.assertEqual(os.listdir(real), [])

    @unittest.skipUnless(hasattr(os, "getuid"), "no modes of files here")
    def test_a_file_that_is_not_private_or_is_a_link_is_not_read(self):
        guard.keep_prompt("s-1", "confirm=yes", self.top)
        path = os.path.join(self.folder(), "s-1")
        os.chmod(path, 0o644)
        self.assertIsNone(guard.read_kept_prompt("s-1", self.top))
        os.chmod(path, 0o600)
        os.symlink(path, os.path.join(self.folder(), "s-2"))
        self.assertIsNone(guard.read_kept_prompt("s-2", self.top))

    def test_old_files_are_removed_at_a_write(self):
        guard.keep_prompt("old", "x", self.top)
        guard.keep_prompt("recent", "x", self.top)
        old = time.time() - guard.KEPT_MAX_AGE - 60
        os.utime(os.path.join(self.folder(), "old"), (old, old))
        guard.keep_prompt("s-1", "x", self.top)
        self.assertEqual(sorted(os.listdir(self.folder())), ["recent", "s-1"])


class Hook(unittest.TestCase):
    """handle(): the hook's input to what it prints."""

    def setUp(self):
        self.top = tempfile.mkdtemp(prefix="aleogr-guard-test-")
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)

    def run_hook(self, payload):
        raw = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
        return guard.handle(raw, self.top)

    def prompt(self, text, session="s-1"):
        return self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": session,
                              "prompt": text})

    def reason(self, out):
        block = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(block["hookEventName"], "PreToolUse")
        self.assertEqual(block["permissionDecision"], "deny")
        return block["permissionDecisionReason"]

    def test_a_prompt_prints_nothing_and_is_kept(self):
        self.assertIsNone(self.prompt(TYPED))
        self.assertEqual(guard.read_kept_prompt("s-1", self.top), TYPED)

    def test_typed_then_run(self):
        self.prompt(TYPED)
        self.assertIsNone(self.run_hook(event(APPLY)))
        self.assertIsNone(self.run_hook(event(APPLY + " 'run=abc123def456'")))

    def test_typed_then_another_prompt_then_run(self):
        self.prompt(TYPED)
        self.prompt("yes, go on")
        self.assertIn("confirmRemove=demo.pilot-dev.example.dev",
                      self.reason(self.run_hook(event(APPLY))))

    def test_typed_in_another_session(self):
        self.prompt(TYPED, session="s-2")
        self.assertIn("no prompt", self.reason(self.run_hook(event(APPLY))))

    def test_rule_1_denies_with_the_owner_sentence(self):
        why = self.reason(self.run_hook(event("gcloud projects delete example-project")))
        self.assertTrue(why.endswith(guard.OWNERS))

    def test_the_kept_file_cannot_be_written_by_a_file_tool(self):
        out = self.run_hook({"hook_event_name": "PreToolUse", "session_id": "s-1",
                             "tool_name": "Write",
                             "tool_input": {"file_path": "/tmp/aleogr-guard-1000/s-1",
                                            "content": TYPED}})
        self.assertTrue(self.reason(out).endswith(guard.OWNERS))
        self.assertIsNone(self.run_hook({
            "hook_event_name": "PreToolUse", "session_id": "s-1", "tool_name": "Write",
            "tool_input": {"file_path": "/home/x/notes.md", "content": "x"}}))

    def test_a_removal_asked_then_run(self):
        line = BIN_GCP + " gcp_address-remove 'mode=apply' 'hosts=a.example.dev'"
        self.assertIn("mode=apply", self.reason(self.run_hook(event(line))))
        self.prompt("/aleogr-cloud-gcp:gcp_address-remove mode=apply hosts=a.example.dev")
        self.assertIsNone(self.run_hook(event(line)))

    def test_an_ordinary_command_prints_nothing(self):
        self.assertIsNone(self.run_hook(event("git status")))
        self.assertIsNone(self.run_hook(event(BIN + " project-plan")))

    def test_another_event_prints_nothing(self):
        self.assertIsNone(self.run_hook({"hook_event_name": "PostToolUse"}))

    def test_unexpected_input_denies(self):
        for raw in ("", "not json", "[]", "{}", b"\xff\xfe",
                    json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash"})):
            with self.subTest(raw=raw):
                self.assertIn("could not read", self.reason(self.run_hook(raw)))

    def test_an_unexpected_prompt_never_blocks(self):
        for raw in ('{"hook_event_name": "UserPromptSubmit", "prompt": ',
                    json.dumps({"hook_event_name": "UserPromptSubmit"}),
                    json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "../x",
                                "prompt": 3})):
            with self.subTest(raw=raw):
                self.assertIsNone(self.run_hook(raw))

    def test_main_prints_one_line(self):
        out = io.StringIO()
        code = guard.main(io.BytesIO(json.dumps(event("dropdb demo")).encode()), out,
                          self.top)
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.reason(out.getvalue())


class Script(unittest.TestCase):
    """The script as Claude Code runs it: its standard input, its output, exit 0. It
    keeps the prompt in the real temporary folder, under a session of this test."""

    def setUp(self):
        self.session = "aleogr-unit-test-%d-%d" % (os.getpid(), int(time.time() * 1000))
        self.addCleanup(self.forget)

    def forget(self):
        folder = guard.kept_folder()
        if folder:
            try:
                os.unlink(os.path.join(folder, self.session))
            except OSError:
                pass

    def run_script(self, payload):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        p = subprocess.run([sys.executable, GUARD], input=raw.encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, b"")
        return p.stdout.decode()

    def test_both_events(self):
        self.assertIn("deny", self.run_script(event(APPLY, self.session)))
        self.assertEqual(self.run_script({"hook_event_name": "UserPromptSubmit",
                                          "session_id": self.session, "prompt": TYPED}), "")
        self.assertEqual(self.run_script(event(APPLY, self.session)), "")
        self.assertEqual(self.run_script(event("git status", self.session)), "")
        out = self.run_script(event("gh repo delete example-org/example-repo",
                                    self.session))
        block = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(block["permissionDecision"], "deny")
        self.assertTrue(block["permissionDecisionReason"].endswith(guard.OWNERS))

    def test_input_that_is_not_json_denies(self):
        self.assertIn("deny", self.run_script("not json"))

    def test_without_the_shared_module_it_denies_and_never_blocks_a_prompt(self):
        folder = tempfile.mkdtemp(prefix="aleogr-guard-test-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        alone = os.path.join(folder, "guard.py")
        shutil.copy(GUARD, alone)

        def run(payload):
            raw = payload if isinstance(payload, str) else json.dumps(payload)
            p = subprocess.run([sys.executable, alone], input=raw.encode(), cwd=folder,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout.decode()

        for payload in (event("git status", self.session), "not json",
                        {"hook_event_name": "PreToolUse", "tool_name": "Write",
                         "tool_input": {"file_path": "x"}}):
            block = json.loads(run(payload))["hookSpecificOutput"]
            self.assertEqual(block["permissionDecision"], "deny")
            self.assertEqual(block["hookEventName"], "PreToolUse")
        self.assertEqual(run({"hook_event_name": "UserPromptSubmit",
                              "session_id": self.session, "prompt": "x"}), "")
        self.assertEqual(run('{"hook_event_name": "UserPromptSubmit", "prompt": '), "")

    def test_no_bytecode_is_left_beside_the_script(self):
        cache = os.path.join(os.path.dirname(GUARD), "__pycache__")
        before = sorted(os.listdir(cache)) if os.path.isdir(cache) else None
        self.run_script(event("git status", self.session))
        self.assertEqual(sorted(os.listdir(cache)) if os.path.isdir(cache) else None,
                         before)


class HooksFile(unittest.TestCase):
    def test_the_hooks_run_the_guard(self):
        with open(HOOKS, encoding="utf-8") as f:
            hooks = json.load(f)["hooks"]
        run = [{"type": "command",
                "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"'}]
        self.assertEqual(sorted(hooks), ["PreToolUse", "UserPromptSubmit"])
        self.assertEqual(hooks["PreToolUse"], [
            {"matcher": "Bash", "hooks": run},
            {"matcher": "Write|Edit|MultiEdit|NotebookEdit", "hooks": run}])
        self.assertEqual(hooks["UserPromptSubmit"], [{"hooks": run}])


class TheSqlOfTheDataApi(unittest.TestCase):
    """Stage 6.2a: `gcloud ... execute-sql` typed by Claude Code is the owner's to run,
    whatever its text, its track, or the shell it is given to."""
    SQL = ("gcloud sql instances execute-sql aleogr-shared --project=p --database=postgres "
           "--sql='SELECT 1'")

    def test_execute_sql_is_a_refused_word(self):
        self.assertIn("execute-sql", guard.GCLOUD_REFUSED_WORDS)

    def test_refused(self):
        for line in (
                self.SQL,
                "gcloud beta sql instances execute-sql aleogr-shared --sql='SELECT 1'",
                "gcloud sql instances execute-sql aleogr-shared --project=p "
                "--impersonate-service-account=demo-admin@p.iam.gserviceaccount.com "
                "--format=json --sql='DROP TABLE demo'",
                "gcloud --project p sql instances execute-sql aleogr-shared --sql=@file.sql",
                "bash -c " + aleogr_common.quote_argument(self.SQL),
                "bash -c \"gcloud sql instances execute-sql aleogr-shared --sql=x\"",
                "sh -c \"bash -c 'gcloud sql instances execute-sql aleogr-shared --sql=x'\"",
                "ls && " + self.SQL,
                "x=$(" + self.SQL + ")"):
            with self.subTest(line=line):
                why = decide(line)
                self.assertIsNotNone(why)
                self.assertTrue(why.endswith(guard.OWNERS), why)

    def test_the_word_inside_a_value_is_not_the_command(self):
        for line in ("gcloud logging read textPayload:execute-sql --limit=5",
                     "gcloud sql instances describe aleogr-shared --project=p --format=json"):
            with self.subTest(line=line):
                self.assertIsNone(decide(line))


if __name__ == "__main__":
    unittest.main()
