"""Unit tests of what aleogr_common gives a writing skill: the writing runner and its
allowlist of writes, `--read-only`, the file helper, the copies (Backup), the waits
and their budget, and hidden values.

Run: python3 -m unittest discover -s .claude-plugin/tests/unit
No provider is reached: commands run as stand-ins in a temporary folder.
"""

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from helpers import PLUGINS, aleogr_common as common, suite_line  # noqa: E402
from test_common import StandIns  # noqa: E402

REPO_GITHUB = os.path.join(PLUGINS, "aleogr-repo-github")
CLOUD = os.path.join(PLUGINS, "aleogr-cloud-gcp")
DB = os.path.join(PLUGINS, "aleogr-db-gcp-cloud-sql")
REGISTRY = os.path.join(PLUGINS, "aleogr-registry-gcp-artifact-registry")
RULESET = os.path.join(REPO_GITHUB, "files", "ruleset-main.json")
RULESET_CI = os.path.join(REPO_GITHUB, "files", "ruleset-main-ci.json")
STOP_BODY = os.path.join(DB, "files", "stop-body.json")
CLEANUP_POLICY = os.path.join(REGISTRY, "files", "cleanup-policy.json")
CRED = list(common.GIT_CREDENTIAL)
TITLE = "Change the project declaration"

# Every write shape of every skill of step 2a, as its SKILL.md writes it, with sample
# values: each must be accepted for its skill, and refused for every other skill unless
# that skill prescribes the same command.
ALLOWED = {
    "github_repo-create": [
        ["gh", "repo", "create", "example-org/example-repo", "--private", "--add-readme"],
        ["gh", "repo", "create", "example-org/example-repo", "--public", "--add-readme"],
        ["gh", "repo", "create", "example-org/example-repo", "--private", "--add-readme",
         "--description", "Status pages, per tenant"],
        ["gh", "repo", "create", "example-org/example-repo", "--public", "--add-readme",
         "--description", "Status pages"],
        ["gh", "repo", "edit", "example-org/example-repo", "--add-topic", "status-page"],
        ["gh", "repo", "edit", "example-org/example-repo", "--add-topic", "a", "--add-topic",
         "b-2"],
    ],
    "github_repo-configure": [
        ["gh", "repo", "edit", "example-org/example-repo", "--description", "New text",
         "--enable-merge-commit=true", "--enable-squash-merge=true",
         "--enable-rebase-merge=false", "--delete-branch-on-merge=true",
         "--enable-issues=true", "--enable-wiki=false", "--enable-projects=false",
         "--add-topic", "a", "--add-topic", "b", "--remove-topic", "c"],
        ["gh", "repo", "edit", "example-org/example-repo", "--enable-rebase-merge=false"],
        ["gh", "repo", "edit", "example-org/example-repo", "--remove-topic", "old"],
        # The same commands as github_repo-create's topics, when only topics are added.
        ["gh", "repo", "edit", "example-org/example-repo", "--add-topic", "status-page"],
        ["gh", "repo", "edit", "example-org/example-repo", "--add-topic", "a", "--add-topic",
         "b-2"],
        ["gh", "repo", "edit", "example-org/example-repo", "--visibility", "public",
         "--accept-visibility-change-consequences"],
        ["gh", "repo", "edit", "example-org/example-repo", "--visibility", "private",
         "--accept-visibility-change-consequences"],
    ],
    "github_branch-protect": [
        ["gh", "api", "--method", "POST", "repos/example-org/example-repo/rulesets",
         "--input", RULESET],
        ["gh", "api", "--method", "POST", "repos/example-org/example-repo/rulesets",
         "--input", RULESET_CI],
        ["gh", "api", "--method", "PUT", "repos/example-org/example-repo/rulesets/123",
         "--input", RULESET],
    ],
    "github_checkout-setup": [
        ["git", "init", "-b", "main"],
        ["git", "remote", "add", "origin", "https://github.com/example-org/example-repo.git"],
        ["git", "config", "--local", "user.name", "octo-cat"],
        ["git", "config", "--local", "user.email", "1234+octo-cat@users.noreply.github.com"],
        ["git"] + CRED + ["pull", "origin", "main"],
        ["git", "add", "--", ".aleogr/project.json"],
        ["git", "commit", "-m", "Add the project declaration", "--", ".aleogr/project.json"],
        ["git"] + CRED + ["push", "-u", "origin", "main"],
        ["git"] + CRED + ["pull", "--ff-only", "origin", "main"],
    ],
    "github_pull-request-open": [
        ["git", "config", "--local", "user.name", "octo-cat"],
        ["git", "config", "--local", "user.email", "1234+octo-cat@users.noreply.github.com"],
        ["git"] + CRED + ["pull", "--ff-only", "origin", "main"],
        ["git", "switch", "-c", "aleogr/change-ab12cd"],
        ["git", "add", "--", ".aleogr/project.json"],
        ["git", "commit", "-m", "Add the project declaration", "--", ".aleogr/project.json"],
        ["git", "add", "--", ".aleogr/project.json", "web/go.mod"],
        ["git", "commit", "-m", TITLE, "--", ".aleogr/project.json", "web/go.mod"],
        ["git"] + CRED + ["push", "-u", "origin", "aleogr/change-ab12cd"],
        ["gh", "pr", "create", "--repo", "example-org/example-repo", "--base", "main",
         "--head", "aleogr/change-ab12cd", "--title", TITLE, "--body",
         "Proposed by aleogr. It adds one topic."],
        ["git", "switch", "main"],
    ],
    "github_variables-set": [
        ["gh", "variable", "set", "GCP_REGION", "--repo", "example-org/example-repo",
         "--body", "us-central1"],
        ["gh", "secret", "set", "GCP_PROJECT_ID", "--repo", "example-org/example-repo",
         "--body", "aleogr-dev-demo-ab12"],
    ],
    "go_setup": [
        ["go", "-C", "web", "get", "cloud.google.com/go/cloudsqlconn@v1.27.1",
         "github.com/jackc/pgx/v5@v5.13.0"],
        ["go", "-C", "services/api", "get", "github.com/jackc/pgx/v5@v5.13.0",
         "cloud.google.com/go/cloudsqlconn@v1.27.1"],
        ["go", "-C", "web", "mod", "tidy"],
    ],
}

# Refused for every skill, whatever an entry of WRITE_SHAPES says.
ALWAYS_REFUSED = [
    "gh repo delete example-org/example-repo --yes",
    "gh variable delete GCP_REGION --repo example-org/example-repo",
    "gh secret delete GCP_PROJECT_ID --repo example-org/example-repo",
    "gh api -X DELETE repos/example-org/example-repo/rulesets/1",
    "gh api -XDELETE repos/example-org/example-repo/rulesets/1",
    "gh api --method DELETE repos/example-org/example-repo/rulesets/1",
    "gh api --method=delete repos/example-org/example-repo/rulesets/1",
    "gh api -iXDELETE repos/example-org/example-repo/rulesets/1",
    "gh pr merge 1 --repo example-org/example-repo",
    "gh pr merge --squash",
    "gh auth login",
    "gh auth logout",
    "gh auth token",
    "gh auth status -t",
    "gh auth setup-git",
    "gh release delete v1",
    "git push --force origin main",
    "git push -f origin main",
    "git push -uf origin main",
    "git push --force-with-lease origin main",
    "git push --force-with-lease=main origin main",
    "git push --force-if-includes origin main",
    "git push origin +main",
    "git push origin :main",
    "git push --delete origin aleogr/change-ab12cd",
    "git push -d origin aleogr/change-ab12cd",
    "git push --mirror origin",
    "git push --all origin",
    "git push --tags origin",
    "git -c credential.helper= push --force -u origin main",
    "git reset --hard",
    "git reset --hard origin/main",
    "git -C web reset --hard HEAD",
    "git clean -fdx",
    "git clean -n",
    "git branch -D aleogr/change-ab12cd",
    "git branch -d aleogr/change-ab12cd",
    "gcloud projects delete demo",
    "gcloud sql instances delete aleogr-shared",
    "gcloud projects set-iam-policy demo policy.json",
]

# Refused by the allowlist itself: writes no skill names, or a shape of a skill
# changed in one way (a flag, an order, a value).
NOT_ON_THE_LIST = {
    "github_variables-set": [
        "gh variable set GCP_REGION --repo example-org/example-repo --env dev --body x",
        "gh variable set gcp_region --repo example-org/example-repo --body x",
        "gh variable set GCP_REGION --body x --repo example-org/example-repo",
        "gh variable set GCP_REGION --repo example-org/example-repo",
        "gh variable set GCP_REGION --repo example-org/example-repo --body x --org o",
        "gh secret set GCP_REGION --repo example-org --body x",
        "gh secret set GCP_REGION --org example-org --body x",
        "gh api -X POST repos/example-org/example-repo/actions/variables",
        "git push -u origin main",
    ],
    "github_repo-create": [
        "gh repo create example-org/example-repo --internal --add-readme",
        "gh repo create example-org/example-repo --private",
        "gh repo create example-org/example-repo --private --add-readme --clone",
        "gh repo edit example-org/example-repo --remove-topic a",
        "gh repo edit example-org/example-repo --visibility public "
        "--accept-visibility-change-consequences",
        "gh repo edit example-org/example-repo",
        "gh repo edit example-org/example-repo --add-topic Bad_Topic",
    ],
    "github_repo-configure": [
        "gh repo edit example-org/example-repo --enable-rebase-merge=false --description x",
        "gh repo edit example-org/example-repo --enable-rebase-merge",
        "gh repo edit example-org/example-repo --enable-wiki=yes",
        "gh repo edit example-org/example-repo --visibility public",
        "gh repo edit example-org/example-repo --description x --visibility public "
        "--accept-visibility-change-consequences",
        "gh repo edit example-org/example-repo --remove-topic a --add-topic b",
        "gh repo edit example-org/example-repo --default-branch dev",
        "gh repo edit example-org/example-repo --enable-issues=true --enable-issues=false",
        "gh repo edit example-org/example-repo",
        "gh repo archive example-org/example-repo",
        "gh repo rename x",
    ],
    "github_branch-protect": [
        "gh api --method PATCH repos/example-org/example-repo/rulesets/123 --input " + RULESET,
        "gh api --method POST repos/example-org/example-repo/rulesets --input /tmp/body.json",
        "gh api --method POST repos/example-org/example-repo/rulesets -f name=main",
        "gh api --method POST repos/example-org/example-repo/rulesets",
        "gh api -X POST repos/example-org/example-repo/rulesets --input " + RULESET,
        "gh api --method PUT repos/example-org/example-repo/rulesets/abc --input " + RULESET,
        "gh api --method PUT repos/example-org/example-repo/collaborators/x",
        "gh api --method POST repos/example-org/example-repo/branches/main/protection",
    ],
    "github_checkout-setup": [
        "git push -u origin main",
        "git -c credential.helper= push -u origin main",
        "git remote set-url origin https://github.com/example-org/example-repo.git",
        "git remote add origin git@github.com:example-org/example-repo.git",
        "git remote add upstream https://github.com/example-org/example-repo.git",
        "git config --global user.name octo-cat",
        "git config user.name octo-cat",
        "git config --local user.email someone@example.com",
        "git config --local core.hooksPath x",
        "git add .",
        "git add -A",
        "git add -- ../outside",
        "git add -- /etc/passwd",
        "git commit -m x",
        "git commit --amend -m x -- a",
        "git fetch",
        "git clone https://github.com/example-org/example-repo.git",
        "git init",
        "git init -b -x",
        "git add -- .aleogr/project.json web/go.mod",
        "git commit -m x -- .aleogr/project.json web/go.mod",
        "git -c credential.helper= -c credential.helper=!gh_auth_git-credential push -u "
        "origin main",
        "git pull --rebase origin main",
        "git merge origin/main",
        "git checkout main",
        "git stash",
        "gh repo clone example-org/example-repo",
    ],
    "github_pull-request-open": [
        "git -c credential.helper= -c credential.helper=!gh_auth_git-credential push -u "
        "origin aleogr/change-ab12cd",
        "git switch -c aleogr/change-AB12CD",
        "git switch -c feature",
        "git switch -c aleogr/change-ab12cd7",
        "git checkout -b aleogr/change-ab12cd",
        "gh pr create --repo example-org/example-repo --base main --head main --title t "
        "--body b",
        "gh pr create --repo example-org/example-repo --base main --head aleogr/change-ab12cd "
        "--title t",
        "gh pr create --repo example-org/example-repo --base main --head aleogr/change-ab12cd "
        "--title t --body b --draft",
        "gh pr close 1",
        "gh pr comment 1 --body x",
        "git switch -",
        "git switch --discard-changes main",
        "git init -b main",
        "git remote add origin https://github.com/example-org/example-repo.git",
    ],
    "go_setup": [
        "go -C web get example.com/other@v1.0.0 github.com/jackc/pgx/v5@v5.13.0",
        "go -C web get github.com/jackc/pgx/v5@v5.13.0",
        "go -C web get github.com/jackc/pgx/v5@v5.13.0 github.com/jackc/pgx/v5@v5.13.0",
        "go -C web get github.com/jackc/pgx/v5@latest cloud.google.com/go/cloudsqlconn@v1.27.1",
        "go get cloud.google.com/go/cloudsqlconn@v1.27.1 github.com/jackc/pgx/v5@v5.13.0",
        "go -C ../web mod tidy",
        "go -C /tmp mod tidy",
        "go -C .github mod tidy",
        "go mod tidy",
        "go mod download",
        "go install example.com/x@latest",
        "go env -w GOFLAGS=-mod=mod",
        "go build ./...",
        "go run .",
    ],
    "github_ci-setup": [
        "git add -- .github/workflows/ci.yml",
        "gh api --method PUT repos/example-org/example-repo/contents/.github/workflows/ci.yml",
    ],
    "project-declare": [
        "git add -- .aleogr/project.json",
    ],
    "no-such-skill": [
        "gh variable set GCP_REGION --repo example-org/example-repo --body us-central1",
    ],
    "github_repo-describe": [
        "gh repo create example-org/example-repo --private --add-readme",
    ],
}

# Commands named by a skill only as a thing never to run, or not named at all: refused
# for every skill of step 2a.
NEVER = [
    "rm -rf web",
    "cp -p -- web/go.mod /tmp/x/go.mod",
    "mktemp -d",
    "sh -c true",
    "bash -c true",
    "cmp -s -- a b",
    "ls -1Ap -- web/",
    "sleep 30",
    "gh repo create example-org/example-repo --private --add-readme && true",
]


# ---------------------------------------------------------------------------
# Part 2b: the writes to Google Cloud. Each command as its SKILL.md writes it (a value
# the SKILL.md double-quotes is one argument, without its quotes), with sample values.

P = "aleogr-dev-demo-ab12"  # a project's own GCP project
S = "aleogr-shared-zz99"  # the shared platform's
SQL = "--project=" + S
RUN = ["--region=us-central1", "--project=" + P]
CI_SA = "demo-ci@%s.iam.gserviceaccount.com" % P
WEB_SA = "demo-web@%s.iam.gserviceaccount.com" % P
SWITCH_SA = "aleogr-shared-sql-switch@%s.iam.gserviceaccount.com" % S
SET = "^##^"
CI_CONDITION = ("assertion.repository=='example-org/example-repo' && "
                "assertion.repository_id=='123456' && assertion.repository_owner_id=='654321' "
                "&& assertion.ref=='refs/heads/main' && "
                "assertion.job_workflow_ref.startsWith("
                "'example-org/workflows/.github/workflows/deploy.yml@')")
CI_MAPPING = ("google.subject=assertion.sub,attribute.repository=assertion.repository,"
              "attribute.ref=assertion.ref,attribute.repository_id=assertion.repository_id,"
              "attribute.repository_owner_id=assertion.repository_owner_id,"
              "attribute.job_workflow_ref=assertion.job_workflow_ref")
PRINCIPAL = ("principalSet://iam.googleapis.com/projects/123456789012/locations/global/"
             "workloadIdentityPools/github/attribute.repository/example-org/example-repo")
JOB_URI = "https://sqladmin.googleapis.com/v1/projects/%s/instances/aleogr-shared" % S
HEADERS = "Content-Type=application/json,X-HTTP-Method-Override=PATCH"
SCOPE = "--oauth-token-scope=https://www.googleapis.com/auth/cloud-platform"
STOP = ["gcloud", "sql", "instances", "patch", "aleogr-shared", SQL,
        "--activation-policy=NEVER", "--quiet"]
POOL = ["gcloud", "iam", "workload-identity-pools", "create", "github", "--project=" + P,
        "--location=global", "--display-name=GitHub", "--quiet"]
ACCESS_ME = ["gcloud", "iap", "web", "add-iam-policy-binding", "--resource-type=cloud-run",
             "--service=demo-web"] + RUN + ["--member=user:demo-user@example.com",
                                            "--role=roles/iap.httpsResourceAccessor",
                                            "--condition=None", "--quiet"]
IAP_ENABLE = ["gcloud", "services", "enable", "iap.googleapis.com", "--project=" + S]


def g(text):
    """A gcloud command written as words (no value holds a space)."""
    return ["gcloud"] + text.split(" ")


GCLOUD_ALLOWED = {
    "gcp-cloud-sql_instance-stop": [STOP],
    "gcp-cloud-sql_instance-start": [
        g("sql instances patch aleogr-shared " + SQL + " --activation-policy=ALWAYS --async "
          "--quiet"),
    ],
    "gcp-cloud-sql_instance-create": [
        g("sql instances create aleogr-shared " + SQL + " --database-version=POSTGRES_17 "
          "--edition=enterprise --tier=db-f1-micro --region=southamerica-east1 "
          "--availability-type=zonal --storage-type=SSD --storage-size=10 "
          "--no-storage-auto-increase --assign-ip --backup --backup-start-time=06:00 "
          "--retained-backups-count=7 --no-enable-point-in-time-recovery "
          "--database-flags=cloudsql.iam_authentication=on --no-enable-dataplex-integration "
          "--deletion-protection --async --quiet"),
        STOP,
        g("scheduler jobs run aleogr-shared-stop-weeknight " + SQL
          + " --location=southamerica-east1 --quiet"),
    ],
    "gcp-cloud-sql_instance-switch-setup": [
        ["gcloud", "iam", "roles", "create", "aleogrSharedSqlSwitch", SQL,
         "--title=aleogr shared SQL switch",
         "--permissions=cloudsql.instances.get,cloudsql.instances.update", "--stage=GA",
         "--quiet"],
        ["gcloud", "iam", "service-accounts", "create", "aleogr-shared-sql-switch", SQL,
         "--display-name=aleogr shared SQL switch", "--quiet"],
        g("projects add-iam-policy-binding %s --member=serviceAccount:%s "
          "--role=projects/%s/roles/aleogrSharedSqlSwitch --condition=None --quiet"
          % (S, SWITCH_SA, S)),
        g("iam service-accounts add-iam-policy-binding %s %s --member=user:owner@example.com "
          "--role=roles/iam.serviceAccountUser --quiet" % (SWITCH_SA, SQL)),
        # The pool's create is the same command in gcp_ci-identity-setup: one shape.
        POOL,
        ["gcloud", "iam", "workload-identity-pools", "providers", "create-oidc", "aleogr", SQL,
         "--location=global", "--workload-identity-pool=github",
         "--issuer-uri=https://token.actions.githubusercontent.com",
         "--attribute-mapping=google.subject=assertion.sub,"
         "attribute.repository=assertion.repository,attribute.ref=assertion.ref",
         "--attribute-condition=assertion.repository=='example-org/example-repo' && "
         "assertion.ref=='refs/heads/main'", "--quiet"],
        g("iam service-accounts add-iam-policy-binding %s %s --member=%s "
          "--role=roles/iam.workloadIdentityUser --quiet" % (SWITCH_SA, SQL, PRINCIPAL)),
        ["gcloud", "scheduler", "jobs", "create", "http", "aleogr-shared-stop-weeknight", SQL,
         "--location=southamerica-east1", "--schedule=30 22 * * 0-4",
         "--time-zone=America/Sao_Paulo", "--uri=" + JOB_URI, "--http-method=POST",
         "--headers=" + HEADERS, "--message-body-from-file=" + STOP_BODY,
         "--oauth-service-account-email=" + SWITCH_SA, SCOPE, "--max-retry-attempts=5",
         "--min-backoff=5m", "--max-backoff=15m", "--max-doublings=2",
         "--attempt-deadline=60s", "--quiet"],
        ["gcloud", "scheduler", "jobs", "update", "http", "aleogr-shared-stop-weekend", SQL,
         "--location=southamerica-east1", "--schedule=0 23 * * 5,6",
         "--time-zone=America/Sao_Paulo", "--uri=" + JOB_URI, "--http-method=POST",
         "--update-headers=" + HEADERS, "--message-body-from-file=" + STOP_BODY,
         "--oauth-service-account-email=" + SWITCH_SA, SCOPE, "--quiet"],
        g("scheduler jobs resume aleogr-shared-stop-weekend " + SQL
          + " --location=southamerica-east1 --quiet"),
    ],
    "gcp-cloud-sql_database-create": [
        g("sql databases create my_app_dev --instance=aleogr-shared " + SQL + " --quiet"),
    ],
    "gcp-cloud-sql_access-grant": [
        g("sql users create demo-web@%s.iam --instance=aleogr-shared %s "
          "--type=cloud_iam_service_account --quiet" % (P, SQL)),
        g("projects add-iam-policy-binding %s --member=serviceAccount:%s "
          "--role=roles/cloudsql.client --condition=None --quiet" % (S, WEB_SA)),
        g("projects add-iam-policy-binding %s --member=serviceAccount:%s "
          "--role=roles/cloudsql.instanceUser --condition=None --quiet" % (S, WEB_SA)),
    ],
    "gcp-artifact-registry_repository-create": [
        g("artifacts repositories create demo --project=%s --location=us-central1 "
          "--repository-format=docker --labels=aleogr-project=demo,aleogr-environment=dev" % P),
    ],
    "gcp-artifact-registry_cleanup-configure": [
        g("artifacts repositories set-cleanup-policies demo --location=us-central1 "
          "--project=%s --policy=%s --no-dry-run" % (P, CLEANUP_POLICY)),
        g("artifacts repositories set-cleanup-policies demo --location=us-central1 "
          "--project=%s --policy=/tmp/aleogr-a1b2_c3d/aleogr-cleanup-policy-keep-3.json "
          "--no-dry-run" % P),
    ],
    "gcp-artifact-registry_access-grant": [
        g("artifacts repositories add-iam-policy-binding demo --location=us-central1 "
          "--project=%s --member=serviceAccount:%s --role=roles/artifactregistry.writer "
          "--condition=None --quiet" % (P, CI_SA)),
    ],
    "gcp_environment-create": [
        g("projects create aleogr-shared-x7k2 --organization=111111111111 --name=shared "
          "--labels=aleogr-project=shared,aleogr-platform=shared"),
        ["gcloud", "projects", "create", "aleogr-dev-my-app-x7k2", "--folder=222222222222",
         "--name=dev my-app", "--labels=aleogr-project=my-app,aleogr-environment=dev"],
        g("billing projects link %s --billing-account=0X0X0X-0X0X0X-0X0X0X" % P),
    ],
    "gcp_services-enable": [
        g("services enable run.googleapis.com artifactregistry.googleapis.com --project=" + P),
        g("services enable sqladmin.googleapis.com --project=" + P),
        IAP_ENABLE,  # the same command as gcp_login-setup's, when only the IAP API is asked
    ],
    "gcp_budget-alert-setup": [
        g("billing budgets create --billing-account=0X0X0X-0X0X0X-0X0X0X "
          "--display-name=aleogr-monthly --budget-amount=100BRL --threshold-rule=percent=0.5 "
          "--threshold-rule=percent=0.9 --threshold-rule=percent=1.0 --billing-project=" + S),
        g("billing budgets update 1b2c3d4e-0000-4f00-8a00-123456789abc "
          "--billing-account=0X0X0X-0X0X0X-0X0X0X --budget-amount=150.5BRL "
          "--clear-threshold-rules --add-threshold-rule=percent=0.5 "
          "--add-threshold-rule=percent=1 --billing-project=" + S),
    ],
    "gcp_login-setup": [
        g("organizations add-iam-policy-binding 111111111111 --member=user:owner@example.com "
          "--role=roles/iap.settingsAdmin --condition=None --quiet"),
        g("organizations add-iam-policy-binding 111111111111 "
          "--member=serviceAccount:deployer@%s.iam.gserviceaccount.com "
          "--role=roles/iap.settingsAdmin --condition=None --quiet" % S),
        IAP_ENABLE,
    ],
    "gcp_deploy-setup": [
        g("iap web remove-iam-policy-binding --resource-type=cloud-run --service=demo-web "
          "--region=us-central1 --project=%s --member=allUsers "
          "--role=roles/iap.httpsResourceAccessor --all --quiet" % P),
        g("iap web remove-iam-policy-binding --resource-type=cloud-run --service=demo-web "
          "--region=us-central1 --project=%s --member=allAuthenticatedUsers "
          "--role=projects/%s/roles/custom.viewer --all --quiet" % (P, P)),
        g("run services remove-iam-policy-binding demo-web --member=allUsers "
          "--role=roles/run.invoker --region=us-central1 --project=%s --all --quiet" % P),
        g("run services remove-iam-policy-binding demo-web --member=allAuthenticatedUsers "
          "--role=roles/viewer --region=us-central1 --project=%s --all --quiet" % P),
        g("run services update demo-web --iap --region=us-central1 --project=%s --quiet" % P),
        g("run services update demo-web --invoker-iam-check --region=us-central1 "
          "--project=%s --quiet" % P),
        # The one write that opens a service (a component declared public).
        g("run services update demo-web --no-iap --no-invoker-iam-check "
          "--region=us-central1 --project=%s --quiet" % P),
        ["gcloud", "iam", "service-accounts", "create", "demo-web", "--project=" + P,
         "--display-name=demo web", "--quiet"],
        ["gcloud", "iam", "service-accounts", "create", "my-app-web", "--project=" + P,
         "--display-name=my-app web", "--quiet"],
        g("iam service-accounts add-iam-policy-binding %s --member=serviceAccount:%s "
          "--role=roles/iam.serviceAccountUser --project=%s --condition=None --quiet"
          % (WEB_SA, CI_SA, P)),
        g("run deploy demo-web --image=us-docker.pkg.dev/cloudrun/container/hello:latest "
          "--no-allow-unauthenticated --iap --service-account=%s --min=0 --max=2 --cpu=1 "
          "--memory=512Mi --cpu-throttling "
          "--labels=aleogr-project=demo,aleogr-environment=dev,aleogr-component=web "
          "--region=us-central1 --project=%s --quiet" % (WEB_SA, P)),
        g("run services update demo-web --service-account=%s --min=0 --max=2 --scaling=auto "
          "--min-instances=default --cpu=2 --memory=1Gi --cpu-throttling "
          "--update-labels=aleogr-project=demo,aleogr-environment=dev,aleogr-component=web "
          "--region=us-central1 --project=%s --quiet" % (WEB_SA, P)),
        g("run services update demo-web --memory=2Gi --region=us-central1 --project=%s "
          "--quiet" % P),
        g("run services update demo-web --min=0 --max=3 --region=us-central1 --project=%s "
          "--quiet" % P),
        g("run services add-iam-policy-binding demo-web "
          "--member=serviceAccount:service-123456789012@gcp-sa-iap.iam.gserviceaccount.com "
          "--role=roles/run.invoker --region=us-central1 --project=%s --condition=None "
          "--quiet" % P),
        g("run services add-iam-policy-binding demo-web --member=serviceAccount:%s "
          "--role=roles/run.developer --region=us-central1 --project=%s --condition=None "
          "--quiet" % (CI_SA, P)),
        ACCESS_ME,
        # <me> is whatever account gcloud is logged in as, so this shape takes any
        # person's user: as gcp_access-grant's does (and a service account besides).
        g("iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-api "
          "--region=us-central1 --project=%s --member=user:demo-user+test@example.com "
          "--role=roles/iap.httpsResourceAccessor --condition=None --quiet" % P),
        g("iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
          "--region=us-central1 --project=%s "
          "--member=serviceAccount:deployer@%s.iam.gserviceaccount.com "
          "--role=roles/iap.httpsResourceAccessor --condition=None --quiet" % (P, P)),
        g("run services update demo-web --update-env-vars=" + SET + "DB_INSTANCE=" + S
          + ":southamerica-east1:aleogr-shared##DB_NAME=demo_dev##DB_USER=demo-web@" + P
          + ".iam --region=us-central1 --project=%s --quiet" % P),
        g("run services update demo-web --update-env-vars=" + SET + "DB_NAME=demo_dev "
          "--region=us-central1 --project=%s --quiet" % P),
    ],
    "gcp_access-grant": [
        ACCESS_ME,  # the same command as gcp_deploy-setup's 6f, for a person
        g("iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-api "
          "--region=us-central1 --project=%s --member=user:demo-user+test@example.com "
          "--role=roles/iap.httpsResourceAccessor --condition=None --quiet" % P),
    ],
    "gcp_ci-identity-setup": [
        ["gcloud", "iam", "service-accounts", "create", "demo-ci", "--project=" + P,
         "--display-name=demo CI", "--quiet"],
        POOL,
        ["gcloud", "iam", "workload-identity-pools", "providers", "create-oidc", "github",
         "--project=" + P, "--location=global", "--workload-identity-pool=github",
         "--issuer-uri=https://token.actions.githubusercontent.com",
         "--attribute-mapping=" + CI_MAPPING, "--attribute-condition=" + CI_CONDITION,
         "--quiet"],
        ["gcloud", "iam", "workload-identity-pools", "providers", "update-oidc", "github",
         "--project=" + P, "--location=global", "--workload-identity-pool=github",
         "--issuer-uri=https://token.actions.githubusercontent.com",
         "--attribute-mapping=" + CI_MAPPING, "--attribute-condition=" + CI_CONDITION,
         "--quiet"],
        g("iam service-accounts add-iam-policy-binding %s --project=%s --member=%s "
          "--role=roles/iam.workloadIdentityUser --quiet" % (CI_SA, P, PRINCIPAL)),
    ],
}
# Stage 6.1a: the two removals of gcloud, each in its one shape.
ADDRESS_REMOVE = g("beta run domain-mappings delete --domain=demo-dev.example.dev "
                   "--region=us-central1 --project=%s --quiet" % P)
ACCESS_REMOVE = g("iap web remove-iam-policy-binding --resource-type=cloud-run "
                  "--service=demo-web --region=us-central1 --project=%s "
                  "--member=user:demo-user@example.com "
                  "--role=roles/iap.httpsResourceAccessor --condition=None --quiet" % P)
GCLOUD_ALLOWED["gcp_address-remove"] = [ADDRESS_REMOVE]
GCLOUD_ALLOWED["gcp_access-remove"] = [ACCESS_REMOVE]
# Stage 6.1b: the two removals of gcp_deploy-remove, a service and its account.
SERVICE_REMOVE = g("run services delete demo-web --region=us-central1 --project=%s --quiet"
                   % P)
ACCOUNT_REMOVE = g("iam service-accounts delete demo-web@%s.iam.gserviceaccount.com "
                   "--project=%s --quiet" % (P, P))
GCLOUD_ALLOWED["gcp_deploy-remove"] = [SERVICE_REMOVE, ACCOUNT_REMOVE]
# Stage 6.1c-1: what a database component leaves, its images, the database and its copy,
# each in its one shape (the plan of 6.1c-1, word for word).
COPIES = "gs://%s-aleogr-copies" % S
COPY = COPIES + "/demo_dev/20261204T153000Z.sql.gz"
LIFECYCLE = os.path.join(DB, "scripts", "copies-lifecycle.json")
SQL_SA = "p123456789012-abc123@gcp-sa-cloud-sql.iam.gserviceaccount.com"
OLD_SA = "demo-old@%s.iam.gserviceaccount.com" % P
ROLE_REMOVE = g("projects remove-iam-policy-binding %s --member=serviceAccount:%s "
                "--role=roles/cloudsql.client --condition=None --format=none" % (S, OLD_SA))
ROLE_REMOVE_2 = g("projects remove-iam-policy-binding %s --member=serviceAccount:%s "
                  "--role=roles/cloudsql.instanceUser --condition=None --format=none"
                  % (S, OLD_SA))
USER_REMOVE = g("sql users delete demo-old@%s.iam --instance=aleogr-shared --project=%s "
                "--quiet" % (P, S))
COPY_EXPORT = g("sql export sql aleogr-shared %s --database=demo_dev --project=%s"
                % (COPY, S))
DATABASE_REMOVE = g("sql databases delete demo_dev --instance=aleogr-shared --project=%s "
                    "--quiet" % S)
PACKAGE_REMOVE = g("artifacts packages delete old --repository=demo --location=us-central1 "
                   "--project=%s --quiet" % P)
BUCKET_CREATE = g("storage buckets create %s --project=%s --location=us-central1 "
                  "--uniform-bucket-level-access --public-access-prevention "
                  "--soft-delete-duration=0 --lifecycle-file=%s" % (COPIES, S, LIFECYCLE))
BUCKET_WRITER = g("storage buckets add-iam-policy-binding %s --member=serviceAccount:%s "
                  "--role=roles/storage.objectCreator --format=none" % (COPIES, SQL_SA))
BUCKET_READER = g("storage buckets add-iam-policy-binding %s --member=serviceAccount:%s "
                  "--role=roles/storage.objectViewer --format=none" % (COPIES, SQL_SA))
GCLOUD_ALLOWED["gcp-cloud-sql_access-remove"] = [ROLE_REMOVE, ROLE_REMOVE_2, USER_REMOVE]
# Stage 6.2b: the five SQL writes (GUARDED_WRITES), run as the administrator.
SQL_DB = "demo_dev"
SQL_USER = "demo-web@%s.iam" % P
SQL_CLOSE = common.sql_write_command(S, "aleogr-shared", "postgres",
                                     common.sql_close_text(SQL_DB))
SQL_GRANT_DATABASE = common.sql_write_command(S, "aleogr-shared", "postgres",
                                              common.sql_grant_database_text(SQL_DB, SQL_USER))
SQL_GRANT_SCHEMA = common.sql_write_command(S, "aleogr-shared", SQL_DB,
                                            common.sql_grant_schema_text(SQL_USER))
SQL_REVOKE_DATABASE = common.sql_write_command(S, "aleogr-shared", "postgres",
                                               common.sql_revoke_database_text(SQL_DB, SQL_USER))
SQL_REVOKE_SCHEMA = common.sql_write_command(S, "aleogr-shared", SQL_DB,
                                             common.sql_revoke_schema_text(SQL_USER))
GCLOUD_ALLOWED["gcp-cloud-sql_database-create"].append(SQL_CLOSE)
GCLOUD_ALLOWED["gcp-cloud-sql_access-grant"] += [SQL_GRANT_DATABASE, SQL_GRANT_SCHEMA]
GCLOUD_ALLOWED["gcp-cloud-sql_access-remove"] += [SQL_REVOKE_DATABASE, SQL_REVOKE_SCHEMA]
GCLOUD_ALLOWED["gcp-cloud-sql_database-remove"] = [COPY_EXPORT, DATABASE_REMOVE]
GCLOUD_ALLOWED["gcp-artifact-registry_images-remove"] = [PACKAGE_REMOVE]
GCLOUD_ALLOWED["gcp-cloud-sql_copies-setup"] = [BUCKET_CREATE, BUCKET_WRITER, BUCKET_READER]
# Stage 6.1c-2: an environment's ground, each removal in its one shape (the plan of
# 6.1c-2, word for word): the GCP project of an environment, and the four CI secrets.
PROJECT_REMOVE = g("projects delete %s --quiet" % P)
GCLOUD_ALLOWED["gcp_environment-remove"] = [PROJECT_REMOVE]
CI_SECRETS = ["GCP_PROJECT_ID", "GCP_WIF_PROVIDER", "GCP_CI_ACCOUNT", "GCP_IMAGE_PATH"]
SECRET_REMOVES = [
    ["gh", "api", "-i", "-X", "DELETE",
     "repos/example-org/example-repo/actions/secrets/" + n] for n in CI_SECRETS]
SECRET_REMOVE = SECRET_REMOVES[0]
# Stage 6.3c: the four of hom, deleted by the same shape (github_variables-remove
# environment=hom): the shape accepts the eight and no other.
HOM_CI_SECRETS = ["GCP_HOM_PROJECT_ID", "GCP_HOM_WIF_PROVIDER", "GCP_HOM_CI_ACCOUNT",
                  "GCP_HOM_IMAGE_PATH"]
HOM_SECRET_REMOVES = [
    ["gh", "api", "-i", "-X", "DELETE",
     "repos/example-org/example-repo/actions/secrets/" + n] for n in HOM_CI_SECRETS]

GCLOUD_SKILLS = sorted(GCLOUD_ALLOWED)
ALLOWED.update(GCLOUD_ALLOWED)
ALLOWED["github_variables-remove"] = SECRET_REMOVES + HOM_SECRET_REMOVES

ALWAYS_REFUSED += [
    # any delete
    "gcloud run services delete demo-web --region=us-central1 --quiet",
    "gcloud iam service-accounts delete demo-web@x.iam.gserviceaccount.com",
    "gcloud artifacts repositories delete demo --location=us-central1",
    "gcloud scheduler jobs delete aleogr-shared-stop-weeknight --location=x",
    "gcloud sql databases delete demo_dev --instance=aleogr-shared",
    "gcloud iam workload-identity-pools providers delete github --location=global",
    # set-iam-policy
    "gcloud run services set-iam-policy demo-web policy.json",
    "gcloud iap web set-iam-policy policy.json --resource-type=cloud-run",
    "gcloud iam service-accounts set-iam-policy a@b.iam.gserviceaccount.com p.json",
    # remove-iam-policy-binding of anyone but everyone
    "gcloud projects remove-iam-policy-binding demo --member=user:x@example.com "
    "--role=roles/run.admin",
    "gcloud iap web remove-iam-policy-binding --resource-type=cloud-run --service=demo-web "
    "--region=us-central1 --project=" + P + " --member=user:x@example.com "
    "--role=roles/iap.httpsResourceAccessor --all --quiet",
    "gcloud run services remove-iam-policy-binding demo-web "
    "--member=serviceAccount:service-1@gcp-sa-iap.iam.gserviceaccount.com "
    "--role=roles/run.invoker --region=us-central1 --project=" + P + " --all --quiet",
    "gcloud run services remove-iam-policy-binding demo-web --member=allUsers "
    "--member=user:x@example.com --role=roles/run.invoker",
    "gcloud iam service-accounts remove-iam-policy-binding a@b.iam.gserviceaccount.com "
    "--member=allUsers --member=user:x@example.com",
    # a primitive role in any add-iam-policy-binding
    "gcloud projects add-iam-policy-binding demo --member=user:x@example.com --role=roles/owner",
    "gcloud projects add-iam-policy-binding demo --member=user:x@example.com --role=roles/editor",
    "gcloud projects add-iam-policy-binding demo --member=user:x@example.com --role=roles/viewer",
    "gcloud projects add-iam-policy-binding demo --member=user:x@example.com --role roles/owner",
    "gcloud organizations add-iam-policy-binding 1 --member=user:x@example.com "
    "--role=ROLES/OWNER --condition=None --quiet",
    "gcloud run services add-iam-policy-binding demo-web --member=serviceAccount:" + CI_SA
    + " --role=roles/editor --region=us-central1 --project=" + P + " --condition=None --quiet",
    # --allow-unauthenticated
    "gcloud run deploy demo-web --image=us-docker.pkg.dev/cloudrun/container/hello "
    "--allow-unauthenticated",
    "gcloud run services update demo-web --allow-unauthenticated --region=us-central1",
    "gcloud run deploy demo-web --allow-unauthenticated=true",
    # allUsers and allAuthenticatedUsers as a member
    "gcloud run services add-iam-policy-binding demo-web --member=allUsers "
    "--role=roles/run.invoker --region=us-central1 --project=" + P + " --condition=None --quiet",
    "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
    "--region=us-central1 --project=" + P + " --member=allAuthenticatedUsers "
    "--role=roles/iap.httpsResourceAccessor --condition=None --quiet",
    "gcloud artifacts repositories add-iam-policy-binding demo --member=allUsers "
    "--role=roles/artifactregistry.reader",
    "gcloud projects add-iam-policy-binding demo --member=ALLUSERS --role=roles/run.invoker",
    # any --password* flag, set-password
    "gcloud sql users create demo --instance=aleogr-shared --password=x",
    "gcloud sql users create demo --instance=aleogr-shared --password-policy-enable-failed-attempts-check",
    "gcloud sql instances create aleogr-shared --root-password=x",
    "gcloud sql users set-password postgres --instance=aleogr-shared --prompt-for-password",
    "gcloud sql users set-password postgres --instance=aleogr-shared",
    # gcloud auth other than list
    "gcloud auth print-access-token",
    "gcloud auth print-identity-token",
    "gcloud auth login",
    "gcloud auth activate-service-account --key-file=k.json",
    "gcloud auth application-default print-access-token",
    "gcloud auth revoke",
    "gcloud auth configure-docker",
    "gcloud auth list extra",
    # gcloud config set (and every config change)
    "gcloud config set project demo",
    "gcloud config set account x@example.com",
    "gcloud config unset project",
    "gcloud config configurations activate other",
    "gcloud --project=demo config set project demo",
    # service account keys, impersonation
    "gcloud iam service-accounts keys create k.json --iam-account=" + CI_SA,
    "gcloud iam service-accounts keys list --iam-account=" + CI_SA,
    "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=NEVER --quiet "
    "--impersonate-service-account=" + CI_SA,
    "gcloud projects describe demo --impersonate-service-account=" + CI_SA,
    "gcloud --impersonate-service-account=" + CI_SA + " sql instances patch aleogr-shared",
]

NOT_ON_THE_LIST.update({
    "gcp-cloud-sql_instance-stop": [
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=ALWAYS --quiet",
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=NEVER",
        "gcloud sql instances patch aleogr-shared --activation-policy=NEVER " + SQL + " --quiet",
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=NEVER "
        "--async --quiet",
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=NEVER "
        "--tier=db-custom-4-16384 --quiet",
        "gcloud sql instances patch Aleogr " + SQL + " --activation-policy=NEVER --quiet",
        "gcloud sql instances restart aleogr-shared " + SQL,
    ],
    "gcp-cloud-sql_instance-start": [
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=ALWAYS --quiet",
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=NEVER --quiet",
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=ALWAYS "
        "--async --quiet --tier=db-custom-8-32768",
    ],
    "gcp-cloud-sql_instance-create": [
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=ALWAYS "
        "--async --quiet",
        "gcloud sql instances create aleogr-shared " + SQL + " --database-version=POSTGRES_17 "
        "--edition=enterprise --tier=db-f1-micro --region=southamerica-east1 --async --quiet",
        "gcloud sql instances create aleogr-shared " + SQL + " --database-version=POSTGRES_17 "
        "--edition=enterprise --tier=db-f1-micro --region=southamerica-east1 "
        "--availability-type=regional --storage-type=SSD --storage-size=10 "
        "--no-storage-auto-increase --assign-ip --backup --backup-start-time=06:00 "
        "--retained-backups-count=7 --no-enable-point-in-time-recovery "
        "--database-flags=cloudsql.iam_authentication=on --no-enable-dataplex-integration "
        "--deletion-protection --async --quiet",
        "gcloud sql instances create aleogr-shared " + SQL + " --database-version=POSTGRES_17 "
        "--edition=enterprise --tier=db-f1-micro --region=southamerica-east1 "
        "--availability-type=zonal --storage-type=SSD --storage-size=500 "
        "--no-storage-auto-increase --assign-ip --backup --backup-start-time=06:00 "
        "--retained-backups-count=7 --no-enable-point-in-time-recovery "
        "--database-flags=cloudsql.iam_authentication=on --no-enable-dataplex-integration "
        "--deletion-protection --async --quiet",
        "gcloud sql instances create aleogr-shared " + SQL + " --database-version=POSTGRES_17 "
        "--edition=enterprise --tier=db-f1-micro --region=southamerica-east1 "
        "--availability-type=zonal --storage-type=SSD --storage-size=10 "
        "--no-storage-auto-increase --assign-ip --authorized-networks=0.0.0.0/0 --backup "
        "--backup-start-time=06:00 --retained-backups-count=7 "
        "--no-enable-point-in-time-recovery --database-flags=cloudsql.iam_authentication=on "
        "--no-enable-dataplex-integration --deletion-protection --async --quiet",
        "gcloud sql instances create aleogr-shared " + SQL + " --database-version=POSTGRES_17 "
        "--edition=enterprise --tier=db-f1-micro --region=southamerica-east1 "
        "--availability-type=zonal --storage-type=SSD --storage-size=10 "
        "--no-storage-auto-increase --assign-ip --backup --backup-start-time=06:00 "
        "--retained-backups-count=7 --no-enable-point-in-time-recovery "
        "--database-flags=cloudsql.iam_authentication=on --no-enable-dataplex-integration "
        "--async --quiet",
        "gcloud scheduler jobs pause aleogr-shared-stop-weeknight " + SQL
        + " --location=southamerica-east1 --quiet",
    ],
    "gcp-cloud-sql_instance-switch-setup": [
        "gcloud scheduler jobs create http aleogr-other " + SQL,
        "gcloud scheduler jobs resume aleogr-other " + SQL + " --location=x --quiet",
        "gcloud scheduler jobs pause aleogr-shared-stop-weekend " + SQL + " --location=x --quiet",
        "gcloud projects add-iam-policy-binding " + S + " --member=serviceAccount:" + SWITCH_SA
        + " --role=roles/cloudsql.admin --condition=None --quiet",
        "gcloud projects add-iam-policy-binding " + S + " --member=serviceAccount:"
        + SWITCH_SA.replace(S, P) + " --role=projects/" + S
        + "/roles/aleogrSharedSqlSwitch --condition=None --quiet",
        "gcloud projects add-iam-policy-binding " + S + " --member=serviceAccount:" + SWITCH_SA
        + " --role=projects/" + S + "/roles/aleogrSharedSqlSwitch --quiet",
        "gcloud iam service-accounts add-iam-policy-binding " + SWITCH_SA + " " + SQL
        + " --member=serviceAccount:x@" + S + ".iam.gserviceaccount.com "
        "--role=roles/iam.serviceAccountUser --quiet",
        "gcloud iam service-accounts add-iam-policy-binding " + SWITCH_SA + " " + SQL
        + " --member=user:owner@example.com --role=roles/iam.serviceAccountTokenCreator --quiet",
        "gcloud iam roles update aleogrSharedSqlSwitch " + SQL
        + " --permissions=cloudsql.instances.get --quiet",
    ],
    "gcp-cloud-sql_database-create": [
        "gcloud sql databases create my_app_dev --instance=aleogr-shared " + SQL
        + " --charset=UTF8 --quiet",
        "gcloud sql databases create my_app_dev --instance=aleogr-shared " + SQL
        + " --async --quiet",
        "gcloud sql databases patch my_app_dev --instance=aleogr-shared " + SQL + " --quiet",
        "gcloud sql users create demo-web@" + P + ".iam --instance=aleogr-shared " + SQL
        + " --type=cloud_iam_service_account --quiet",
    ],
    "gcp-cloud-sql_access-grant": [
        "gcloud sql users create demo-web@" + P + ".iam --instance=aleogr-shared " + SQL
        + " --type=built_in --quiet",
        "gcloud sql users create demo-web@" + P + ".iam.gserviceaccount.com "
        "--instance=aleogr-shared " + SQL + " --type=cloud_iam_service_account --quiet",
        "gcloud sql users create demo-web@" + P + ".iam --instance=aleogr-shared " + SQL
        + " --type=cloud_iam_service_account --database-roles=pg_read_all_data --quiet",
        "gcloud projects add-iam-policy-binding " + S + " --member=serviceAccount:" + WEB_SA
        + " --role=roles/cloudsql.admin --condition=None --quiet",
        "gcloud projects add-iam-policy-binding " + S + " --member=user:x@example.com "
        "--role=roles/cloudsql.client --condition=None --quiet",
        "gcloud projects add-iam-policy-binding " + S + " --member=serviceAccount:" + WEB_SA
        + " --role=roles/cloudsql.client --quiet",
        "gcloud sql instances patch aleogr-shared " + SQL + " --activation-policy=ALWAYS "
        "--async --quiet",
    ],
    "gcp-artifact-registry_repository-create": [
        "gcloud artifacts repositories create demo --project=" + P + " --location=us-central1 "
        "--repository-format=maven --labels=aleogr-project=demo,aleogr-environment=dev",
        "gcloud artifacts repositories create demo --project=" + P + " --location=us-central1 "
        "--repository-format=docker --labels=aleogr-project=other,aleogr-environment=dev",
        "gcloud artifacts repositories create demo --project=" + P + " --location=us "
        "--repository-format=docker --labels=aleogr-project=demo,aleogr-environment=dev",
        "gcloud artifacts repositories update demo --project=" + P + " --location=us-central1",
    ],
    "gcp-artifact-registry_cleanup-configure": [
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=" + CLEANUP_POLICY + " --dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=" + CLEANUP_POLICY,
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/other.json --no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/aleogr-cleanup-policy-keep-51.json --no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/aleogr-a1b2/aleogr-cleanup-policy-keep-51.json "
        "--no-dry-run",
        # The fixed name of the temporary folder itself: someone else may have put it there.
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/aleogr-cleanup-policy-keep-3.json --no-dry-run",
        # Not a private folder of write_temp_file.
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/aleogr-backup-a1b2/aleogr-cleanup-policy-keep-3.json "
        "--no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/other/aleogr-cleanup-policy-keep-3.json --no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/tmp/x/aleogr-a1b2/aleogr-cleanup-policy-keep-3.json "
        "--no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/var/tmp/aleogr-a1b2/aleogr-cleanup-policy-keep-3.json "
        "--no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=aleogr-cleanup-policy-keep-3.json --no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=/var/tmp/aleogr-cleanup-policy-keep-3.json --no-dry-run",
        "gcloud artifacts repositories set-cleanup-policies demo --location=us-central1 "
        "--project=" + P + " --policy=" + STOP_BODY + " --no-dry-run",
    ],
    "gcp-artifact-registry_access-grant": [
        "gcloud artifacts repositories add-iam-policy-binding demo --location=us-central1 "
        "--project=" + P + " --member=serviceAccount:" + CI_SA
        + " --role=roles/artifactregistry.admin --condition=None --quiet",
        "gcloud artifacts repositories add-iam-policy-binding demo --location=us-central1 "
        "--project=" + P + " --member=serviceAccount:" + CI_SA.replace(P, S)
        + " --role=roles/artifactregistry.writer --condition=None --quiet",
        "gcloud artifacts repositories add-iam-policy-binding demo --location=us-central1 "
        "--project=" + P + " --member=user:x@example.com "
        "--role=roles/artifactregistry.writer --condition=None --quiet",
        "gcloud projects add-iam-policy-binding " + P + " --member=serviceAccount:" + CI_SA
        + " --role=roles/artifactregistry.writer --condition=None --quiet",
    ],
    "gcp_environment-create": [
        ["gcloud", "projects", "create", "aleogr-dev-my-app-x7k2", "--folder=222222222222",
         "--name=hom my-app", "--labels=aleogr-project=my-app,aleogr-environment=dev"],
        ["gcloud", "projects", "create", "aleogr-dev-my-app-x7k2", "--folder=222222222222",
         "--name=dev my-app", "--labels=aleogr-project=other,aleogr-environment=dev"],
        ["gcloud", "projects", "create", "aleogr-dev-my-app-x7k2", "--folder=222222222222",
         "--name=dev my-app", "--labels=aleogr-project=my-app,aleogr-environment=hom"],
        ["gcloud", "projects", "create", "aleogr-dev-my-app-x7k2", "--organization=111111111111",
         "--name=dev my-app", "--labels=aleogr-project=my-app,aleogr-environment=dev"],
        "gcloud projects create aleogr-shared-x7k2 --folder=222222222222 --name=shared "
        "--labels=aleogr-project=shared,aleogr-platform=shared",
        "gcloud projects create other-project --organization=111111111111 --name=shared "
        "--labels=aleogr-project=shared,aleogr-platform=shared",
        "gcloud billing projects unlink " + P,
        "gcloud projects move " + P + " --folder=1",
    ],
    "gcp_services-enable": [
        "gcloud services enable --project=" + P,
        "gcloud services enable run.googleapis.com",
        "gcloud services enable example.com --project=" + P,
        "gcloud services disable run.googleapis.com --project=" + P,
    ],
    "gcp_budget-alert-setup": [
        "gcloud billing budgets create --billing-account=0X0X0X-0X0X0X-0X0X0X "
        "--display-name=x --budget-amount=0BRL --threshold-rule=percent=0.5 "
        "--billing-project=" + S,
        "gcloud billing budgets create --billing-account=0X0X0X-0X0X0X-0X0X0X "
        "--display-name=x --budget-amount=100BRL --threshold-rule=percent=1.5 "
        "--billing-project=" + S,
        "gcloud billing budgets create --billing-account=0X0X0X-0X0X0X-0X0X0X "
        "--display-name=x --budget-amount=100BRL --billing-project=" + S,
        "gcloud billing budgets update 1b2c --billing-account=0X0X0X-0X0X0X-0X0X0X "
        "--budget-amount=100BRL --add-threshold-rule=percent=0.5 --billing-project=" + S,
    ],
    "gcp_login-setup": [
        "gcloud organizations add-iam-policy-binding 111111111111 --member=user:owner@example.com "
        "--role=roles/iap.admin --condition=None --quiet",
        "gcloud organizations add-iam-policy-binding 111111111111 --member=group:g@example.com "
        "--role=roles/iap.settingsAdmin --condition=None --quiet",
        "gcloud organizations add-iam-policy-binding 111111111111 --member=user:owner@example.com "
        "--role=roles/iap.settingsAdmin --quiet",
        "gcloud iap settings set settings.yaml --organization=111111111111",
        "gcloud services enable run.googleapis.com --project=" + S,
    ],
    "gcp_deploy-setup": [
        "gcloud run services update demo-web --set-env-vars=A=1 --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --remove-env-vars=A --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --clear-env-vars --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --env-vars-file=env.yaml --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --update-env-vars=A=1,B=2 --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --image=example.com/x --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --memory=1Gi --update-env-vars=^##^A=1 "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --no-iap --region=us-central1 --project=" + P
        + " --quiet",
        "gcloud run services update demo-web --no-invoker-iam-check --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --ingress=all --region=us-central1 --project=" + P
        + " --quiet",
        "gcloud run services update demo-web --min=1 --max=2 --region=us-central1 --project="
        + P + " --quiet",
        "gcloud run services update demo-web --min-instances=1 --region=us-central1 --project="
        + P + " --quiet",
        "gcloud run services update demo-web --scaling=auto --region=us-central1 --project="
        + P + " --quiet",
        "gcloud run services update demo-web --region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --service-account=demo-api@" + P
        + ".iam.gserviceaccount.com --region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --iap --invoker-iam-check --region=us-central1 "
        "--project=" + P + " --quiet",
        # The opening, in any shape but its own: a flag more, another order, without
        # --quiet, with --allow-unauthenticated (refused always), on a deploy.
        "gcloud run services update demo-web --no-iap --no-invoker-iam-check --ingress=all "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --no-iap --no-invoker-iam-check --memory=1Gi "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --no-iap --no-invoker-iam-check "
        "--update-env-vars=^##^A=1 --region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --no-invoker-iam-check --no-iap "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --no-iap --no-invoker-iam-check "
        "--region=us-central1 --project=" + P,
        "gcloud run services update demo-web --no-iap --no-invoker-iam-check "
        "--region=us-central1 --project=" + P + " --quiet --async",
        "gcloud run services update demo-web --no-iap --no-invoker-iam-check "
        "--allow-unauthenticated --region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --allow-unauthenticated --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run services update demo-web --iap --no-invoker-iam-check "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update demo-web --no-iap --invoker-iam-check "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run services update --no-iap --no-invoker-iam-check --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud run deploy demo-web --no-iap --no-invoker-iam-check --region=us-central1 "
        "--project=" + P + " --quiet",
        "gcloud beta run services update demo-web --no-iap --no-invoker-iam-check "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run deploy demo-web --image=example.com/other:latest --no-allow-unauthenticated "
        "--iap --service-account=" + WEB_SA + " --min=0 --max=2 --cpu=1 --memory=512Mi "
        "--cpu-throttling --labels=aleogr-project=demo,aleogr-environment=dev,"
        "aleogr-component=web --region=us-central1 --project=" + P + " --quiet",
        "gcloud run deploy demo-web --image=us-docker.pkg.dev/cloudrun/container/hello "
        "--no-allow-unauthenticated --iap --service-account=" + WEB_SA + " --min=1 --max=2 "
        "--cpu=1 --memory=512Mi --cpu-throttling --labels=aleogr-project=demo,"
        "aleogr-environment=dev,aleogr-component=web --region=us-central1 --project=" + P
        + " --quiet",
        "gcloud run deploy demo-web --image=us-docker.pkg.dev/cloudrun/container/hello "
        "--no-allow-unauthenticated --service-account=" + WEB_SA + " --min=0 --max=2 "
        "--cpu=1 --memory=512Mi --cpu-throttling --labels=aleogr-project=demo,"
        "aleogr-environment=dev,aleogr-component=web --region=us-central1 --project=" + P
        + " --quiet",
        "gcloud run deploy demo-web --image=us-docker.pkg.dev/cloudrun/container/hello "
        "--no-allow-unauthenticated --iap --service-account=demo-api@" + P
        + ".iam.gserviceaccount.com --min=0 --max=2 --cpu=1 --memory=512Mi --cpu-throttling "
        "--labels=aleogr-project=demo,aleogr-environment=dev,aleogr-component=web "
        "--region=us-central1 --project=" + P + " --quiet",
        "gcloud run deploy demo-web --image=us-docker.pkg.dev/cloudrun/container/hello "
        "--no-allow-unauthenticated --iap --service-account=" + WEB_SA + " --min=0 --max=2 "
        "--cpu=1 --memory=512Mi --cpu-throttling --labels=aleogr-project=demo,"
        "aleogr-environment=dev,aleogr-component=api --region=us-central1 --project=" + P
        + " --quiet",
        "gcloud run services add-iam-policy-binding demo-web --member=serviceAccount:" + CI_SA
        + " --role=roles/run.admin --region=us-central1 --project=" + P
        + " --condition=None --quiet",
        "gcloud run services add-iam-policy-binding demo-web --member=user:x@example.com "
        "--role=roles/run.invoker --region=us-central1 --project=" + P
        + " --condition=None --quiet",
        "gcloud projects add-iam-policy-binding " + P + " --member=serviceAccount:" + CI_SA
        + " --role=roles/run.developer --condition=None --quiet",
        "gcloud iam service-accounts add-iam-policy-binding " + WEB_SA
        + " --member=serviceAccount:" + CI_SA.replace(P, S)
        + " --role=roles/iam.serviceAccountUser --project=" + P + " --condition=None --quiet",
        ["gcloud", "iam", "service-accounts", "create", "demo-web", "--project=" + P,
         "--display-name=demo api", "--quiet"],
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=group:g@example.com "
        "--role=roles/iap.httpsResourceAccessor --condition=None --quiet",
        "gcloud iap web remove-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=allUsers "
        "--role=roles/iap.httpsResourceAccessor --quiet",
    ],
    "gcp_access-grant": [
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=group:team@example.com "
        "--role=roles/iap.httpsResourceAccessor --condition=None --quiet",
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=domain:example.com "
        "--role=roles/iap.httpsResourceAccessor --condition=None --quiet",
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=serviceAccount:" + CI_SA
        + " --role=roles/iap.httpsResourceAccessor --condition=None --quiet",
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=user:" + CI_SA
        + " --role=roles/iap.httpsResourceAccessor --condition=None --quiet",
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=user:demo-user@example.com "
        "--role=roles/iap.admin --condition=None --quiet",
        "gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=user:demo-user@example.com "
        "--role=roles/iap.httpsResourceAccessor --quiet",
        "gcloud projects add-iam-policy-binding " + P + " --member=user:demo-user@example.com "
        "--role=roles/iap.httpsResourceAccessor --condition=None --quiet",
        "gcloud run services add-iam-policy-binding demo-web --member=user:demo-user@example.com "
        "--role=roles/run.invoker --region=us-central1 --project=" + P
        + " --condition=None --quiet",
        "gcloud iap web remove-iam-policy-binding --resource-type=cloud-run --service=demo-web "
        "--region=us-central1 --project=" + P + " --member=allUsers "
        "--role=roles/iap.httpsResourceAccessor --all",
    ],
    "gcp_ci-identity-setup": [
        "gcloud projects add-iam-policy-binding " + P + " --member=serviceAccount:" + CI_SA
        + " --role=roles/run.developer --condition=None --quiet",
        "gcloud iam service-accounts add-iam-policy-binding " + CI_SA + " --project=" + P
        + " --member=" + PRINCIPAL + " --role=roles/iam.serviceAccountTokenCreator --quiet",
        "gcloud iam service-accounts add-iam-policy-binding " + CI_SA + " --project=" + S
        + " --member=" + PRINCIPAL + " --role=roles/iam.workloadIdentityUser --quiet",
        "gcloud iam service-accounts add-iam-policy-binding " + CI_SA + " --project=" + P
        + " --member=" + PRINCIPAL.replace("/github/", "/other/")
        + " --role=roles/iam.workloadIdentityUser --quiet",
        "gcloud iam service-accounts create demo-ci --project=" + P + " --quiet",
        "gcloud iam workload-identity-pools providers update-oidc github --project=" + P
        + " --location=global --workload-identity-pool=github --attribute-condition=true "
        "--quiet",
        "gcloud iam workload-identity-pools undelete github --project=" + P + " --location=global",
    ],
})


def words(cmd):
    return cmd.split(" ") if isinstance(cmd, str) else list(cmd)


def root_of(skill):
    """The folder of the plugin that holds `skill`."""
    if skill.startswith("gcp-cloud-sql_"):
        return DB
    if skill.startswith("gcp-artifact-registry_"):
        return REGISTRY
    if skill.startswith("gcp_"):
        return CLOUD
    return REPO_GITHUB


def refusal(skill, cmd):
    return common.write_refusal(skill, words(cmd), root=root_of(skill))


class TestAllowlistOfWrites(unittest.TestCase):
    def test_every_prescribed_write_is_allowed_for_its_skill(self):
        for skill, cmds in ALLOWED.items():
            for cmd in cmds:
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertIsNone(refusal(skill, cmd))

    def test_a_write_of_one_skill_is_refused_for_the_others(self):
        for skill, cmds in ALLOWED.items():
            for cmd in cmds:
                for other in list(ALLOWED) + ["github_ci-setup", "project-declare"]:
                    if other == skill or any(cmd == c for c in ALLOWED.get(other, ())):
                        continue
                    with self.subTest(skill=other, cmd=" ".join(cmd)):
                        self.assertIsNotNone(refusal(other, cmd))

    def test_refused_always(self):
        skills = list(common.WRITE_SHAPES) + ["github_ci-setup", "project-declare"]
        for cmd in ALWAYS_REFUSED:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(common.always_refused(words(cmd)))
                for skill in skills:
                    self.assertIsNotNone(refusal(skill, cmd), skill)

    def test_refused_when_not_on_the_list(self):
        for skill, cmds in NOT_ON_THE_LIST.items():
            for cmd in cmds:
                with self.subTest(skill=skill, cmd=cmd):
                    self.assertIsNotNone(refusal(skill, cmd))

    def test_never(self):
        for skill in list(common.WRITE_SHAPES) + ["github_ci-setup", "project-declare"]:
            for cmd in NEVER:
                with self.subTest(skill=skill, cmd=cmd):
                    self.assertIsNotNone(refusal(skill, cmd))

    def test_push_to_the_default_branch(self):
        # Only github_checkout-setup pushes a branch that is not aleogr/change-<random>
        # (the birth of the repository); github_pull-request-open never does.
        push_main = ["git"] + CRED + ["push", "-u", "origin", "main"]
        push_change = ["git"] + CRED + ["push", "-u", "origin", "aleogr/change-ab12cd"]
        self.assertIsNone(refusal("github_checkout-setup", push_main))
        self.assertIsNotNone(refusal("github_pull-request-open", push_main))
        self.assertIsNone(refusal("github_pull-request-open", push_change))
        pushers = [s for s, cmds in ALLOWED.items()
                   if any("push" in c for c in cmds)]
        self.assertEqual(sorted(pushers), ["github_checkout-setup", "github_pull-request-open"])

    def test_ruleset_input_must_be_the_plugin_file(self):
        cmd = ALLOWED["github_branch-protect"][0]
        self.assertIsNotNone(common.write_refusal("github_branch-protect", cmd))  # no root
        other = os.path.join(PLUGINS, "aleogr", "files", "ruleset-main.json")
        self.assertIsNotNone(refusal("github_branch-protect", cmd[:-1] + [other]))

    def test_no_read_is_a_write_and_no_write_is_a_read(self):
        for skill, cmds in ALLOWED.items():
            for cmd in cmds:
                with self.subTest(cmd=" ".join(cmd)):
                    self.assertIsNotNone(common.read_refusal(cmd))

    def test_a_refused_write_is_not_shown_and_not_run(self):
        with StandIns() as s:
            for cmd in ALWAYS_REFUSED + NOT_ON_THE_LIST["github_variables-set"]:
                with self.subTest(cmd=cmd):
                    err = io.StringIO()
                    with self.assertRaises(common.WriteRefused):
                        common.run_write("github_variables-set", words(cmd), stream=err)
                    self.assertEqual(err.getvalue(), "")
            self.assertEqual(s.ran(), [])

    def test_an_allowed_write_is_shown_then_run(self):
        with StandIns() as s:
            err = io.StringIO()
            c = common.run_write("github_variables-set", ALLOWED["github_variables-set"][0],
                                 stream=err)
            self.assertEqual(c.code, 3)
            self.assertEqual(err.getvalue(), "+ gh variable set GCP_REGION --repo "
                                             "example-org/example-repo --body us-central1\n")
            self.assertEqual(len(s.ran()), 1)


class TestPerSkillIsolation(unittest.TestCase):
    """For each of the 16 skills of part 2b, one test: every write another skill
    prescribes is refused for it, unless it prescribes the very same command."""


def _isolation_test(skill):
    def test(self):
        own = ALLOWED[skill]
        for other, cmds in ALLOWED.items():
            if other == skill:
                continue
            for cmd in cmds:
                if any(cmd == c for c in own):
                    continue
                with self.subTest(other=other, cmd=" ".join(cmd)):
                    self.assertIsNotNone(refusal(skill, cmd))
        # Its own writes are accepted, and only with its plugin's files.
        for cmd in own:
            self.assertIsNone(refusal(skill, cmd), " ".join(cmd))
    return test


for _s in GCLOUD_SKILLS:
    setattr(TestPerSkillIsolation, "test_" + _s.replace("-", "_"), _isolation_test(_s))
del _s


class TestGoogleCloudWrites(unittest.TestCase):
    def test_twenty_four_skills_have_gcloud_shapes(self):
        # The sixteen of part 2b, the two removals of stage 6.1a, the one of 6.1b, the
        # four of 6.1c-1 and the one of 6.1c-2.
        self.assertEqual(len(GCLOUD_SKILLS), 24)
        for s in GCLOUD_SKILLS:
            self.assertEqual(common.WRITE_TOOLS[s], "gcloud", s)
            self.assertTrue(common.WRITE_SHAPES[s], s)

    def test_activation_policy_only_where_the_skill_writes_it(self):
        always = GCLOUD_ALLOWED["gcp-cloud-sql_instance-start"][0]
        for skill in common.WRITE_SHAPES:
            with self.subTest(skill=skill):
                if skill == "gcp-cloud-sql_instance-start":
                    self.assertIsNone(refusal(skill, always))
                else:
                    self.assertIsNotNone(refusal(skill, always))
                if skill in ("gcp-cloud-sql_instance-stop", "gcp-cloud-sql_instance-create"):
                    self.assertIsNone(refusal(skill, STOP))
                else:
                    self.assertIsNotNone(refusal(skill, STOP))

    def test_who_may_grant_which_role(self):
        # Every add-iam-policy-binding of part 2b, by role: only the skills that name
        # that role grant it.
        roles = {}
        for skill, cmds in GCLOUD_ALLOWED.items():
            for cmd in cmds:
                if "add-iam-policy-binding" in cmd:
                    role = [a for a in cmd if a.startswith("--role=")][0]
                    roles.setdefault(role.split("=", 1)[1], set()).add(skill)
        self.assertEqual(roles, {
            "projects/%s/roles/aleogrSharedSqlSwitch" % S: {"gcp-cloud-sql_instance-switch-setup"},
            "roles/iam.serviceAccountUser": {"gcp-cloud-sql_instance-switch-setup",
                                             "gcp_deploy-setup"},
            "roles/iam.workloadIdentityUser": {"gcp-cloud-sql_instance-switch-setup",
                                               "gcp_ci-identity-setup"},
            "roles/cloudsql.client": {"gcp-cloud-sql_access-grant"},
            "roles/cloudsql.instanceUser": {"gcp-cloud-sql_access-grant"},
            "roles/artifactregistry.writer": {"gcp-artifact-registry_access-grant"},
            "roles/iap.settingsAdmin": {"gcp_login-setup"},
            "roles/run.invoker": {"gcp_deploy-setup"},
            "roles/run.developer": {"gcp_deploy-setup"},
            "roles/iap.httpsResourceAccessor": {"gcp_deploy-setup", "gcp_access-grant"},
            # Stage 6.1c-1: on the copies bucket only, to the instance's account only.
            "roles/storage.objectCreator": {"gcp-cloud-sql_copies-setup"},
            "roles/storage.objectViewer": {"gcp-cloud-sql_copies-setup"},
        })

    def test_the_plugin_files_must_be_this_plugin_s(self):
        create = GCLOUD_ALLOWED["gcp-cloud-sql_instance-switch-setup"][7]
        self.assertIsNone(refusal("gcp-cloud-sql_instance-switch-setup", create))
        self.assertIsNotNone(common.write_refusal("gcp-cloud-sql_instance-switch-setup", create))
        other = [a.replace(DB, REGISTRY) for a in create]
        self.assertIsNotNone(refusal("gcp-cloud-sql_instance-switch-setup", other))
        policy = GCLOUD_ALLOWED["gcp-artifact-registry_cleanup-configure"][0]
        self.assertIsNotNone(common.write_refusal("gcp-artifact-registry_cleanup-configure",
                                                  policy, root=DB))

    def test_the_temporary_policy_file_is_in_the_temporary_folder(self):
        top = tempfile.mkdtemp()
        try:
            cmd = g("artifacts repositories set-cleanup-policies demo --location=us-central1 "
                    "--project=%s --policy=%s --no-dry-run"
                    % (P, os.path.join(top, "aleogr-x1y2z3_4", "aleogr-cleanup-policy-keep-7.json")))
            skill = "gcp-artifact-registry_cleanup-configure"
            self.assertIsNone(common.write_refusal(skill, cmd, root=REGISTRY, temp=top))
            self.assertIsNotNone(common.write_refusal(skill, cmd, root=REGISTRY))
        finally:
            shutil.rmtree(top)

    def test_the_scheduler_job_names_this_project(self):
        create = list(GCLOUD_ALLOWED["gcp-cloud-sql_instance-switch-setup"][7])
        skill = "gcp-cloud-sql_instance-switch-setup"
        for i, a in enumerate(create):
            if a.startswith("--uri="):
                bad = create[:i] + [a.replace(S, P)] + create[i + 1:]
                self.assertIsNotNone(refusal(skill, bad))
            if a.startswith("--oauth-service-account-email="):
                bad = create[:i] + [a.replace(S, P)] + create[i + 1:]
                self.assertIsNotNone(refusal(skill, bad))

    def test_no_write_of_part_2b_is_a_read(self):
        for skill, cmds in GCLOUD_ALLOWED.items():
            for cmd in cmds:
                with self.subTest(cmd=" ".join(cmd)):
                    self.assertIsNotNone(common.read_refusal(cmd))


# Every read the 16 skills of part 2b prescribe (both modes), as their SKILL.md writes
# it: the read-only runner accepts each.
READS_2B = [
    g("sql instances describe aleogr-shared --project=%s --format=json" % S),
    g("sql operations list --instance=aleogr-shared --project=%s --filter=status!=DONE "
      "--limit=10 --format=value(operationType,status)" % S),
    g("sql databases list --instance=aleogr-shared --project=%s --format=value(name)" % S),
    g("sql users list --instance=aleogr-shared --project=%s --format=value(name)" % S),
    g("projects get-iam-policy %s --format=json" % S),
    g("projects describe %s --format=value(projectNumber)" % S),
    g("config get-value account"),
    g("iam roles describe aleogrSharedSqlSwitch --project=%s --format=value(includedPermissions)"
      % S),
    g("iam service-accounts describe %s --project=%s --format=value(email)" % (SWITCH_SA, S)),
    ["gcloud", "projects", "get-iam-policy", S, "--flatten=bindings[].members",
     "--filter=bindings.role:roles/aleogrSharedSqlSwitch", "--format=value(bindings.members)"],
    g("iam service-accounts get-iam-policy %s --project=%s --format=json" % (SWITCH_SA, S)),
    g("iam workload-identity-pools describe github --project=%s --location=global "
      "--format=value(state)" % S),
    g("iam workload-identity-pools providers describe aleogr --project=%s --location=global "
      "--workload-identity-pool=github --format=value(attributeCondition)" % S),
    g("iam workload-identity-pools providers list --workload-identity-pool=github "
      "--project=%s --location=global --format=value(name)" % P),
    g("scheduler jobs describe aleogr-shared-stop-weeknight --project=%s "
      "--location=southamerica-east1 --format=value(schedule,timeZone,state,httpTarget.uri,"
      "httpTarget.oauthToken.serviceAccountEmail,httpTarget.httpMethod,httpTarget.headers,"
      "httpTarget.body,httpTarget.oauthToken.scope,lastAttemptTime,status.code)" % S),
    g("artifacts repositories describe demo --location=us-central1 --project=%s "
      "--format=json(name,format,labels)" % P),
    g("artifacts repositories describe demo --location=us-central1 --project=%s --format=json"
      % P),
    g("artifacts repositories get-iam-policy demo --location=us-central1 --project=%s "
      "--format=json" % P),
    g("organizations list --format=value(name)"),
    g("resource-manager folders list --organization=111111111111 --filter=displayName=dev "
      "--format=value(name)"),
    g("resource-manager folders list --folder=333333333333 --filter=displayName=dev "
      "--format=value(name)"),
    ["gcloud", "projects", "list", "--filter=parent.type=folder AND parent.id=222222222222 AND "
     "labels.aleogr-project=demo AND labels.aleogr-environment=dev", "--format=value(projectId)"],
    g("billing projects describe %s --format=value(billingEnabled)" % P),
    g("billing accounts list --filter=open=true --format=value(name)"),
    g("projects describe %s --format=value(lifecycleState)" % P),
    g("services list --enabled --project=%s --format=value(config.name)" % P),
    g("billing budgets list --billing-account=0X0X0X-0X0X0X-0X0X0X --billing-project=%s "
      "--format=value(displayName,name)" % S),
    g("billing budgets describe 1b2c --billing-account=0X0X0X-0X0X0X-0X0X0X "
      "--billing-project=%s --format=json" % S),
    ["gcloud", "organizations", "get-iam-policy", "111111111111",
     "--flatten=bindings[].members",
     "--filter=bindings.role=roles/iap.settingsAdmin AND bindings.members=user:o@example.com",
     "--format=value(bindings.members)"],
    g("services list --enabled --project=%s --filter=config.name=iap.googleapis.com "
      "--format=value(config.name)" % S),
    g("iap settings get --organization=111111111111 --billing-project=%s --format=json" % S),
    g("run services describe demo-web --project=%s --region=us-central1 --format=json" % P),
    g("run services describe demo-web --project=%s --region=us-central1 "
      "--format=value(metadata.name)" % P),
    g("run services get-iam-policy demo-web --project=%s --region=us-central1 --format=json"
      % P),
    g("iap web get-iam-policy --resource-type=cloud-run --service=demo-web --region=us-central1 "
      "--project=%s --format=json" % P),
    g("iam service-accounts describe %s --project=%s --format=value(email)" % (CI_SA, P)),
    g("iam workload-identity-pools describe github --project=%s --location=global --format=json"
      % P),
    ["sleep", "30"],
]

READS_REFUSED_2B = [
    "gcloud config get-value project",
    "gcloud config get-value account extra",
    "gcloud config set project demo",
    "gcloud auth print-access-token",
    "gcloud auth print-identity-token",
    "gcloud projects describe demo --impersonate-service-account=" + CI_SA,
    "gcloud --impersonate-service-account=" + CI_SA + " projects describe demo",
    "gcloud iam service-accounts keys list --iam-account=" + CI_SA,
    "gcloud scheduler jobs run aleogr-shared-stop-weeknight --location=x",
]


class TestReadsOfPart2b(unittest.TestCase):
    def test_every_read_is_accepted(self):
        for cmd in READS_2B:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNone(common.read_refusal(cmd))

    def test_refused_reads(self):
        for cmd in READS_REFUSED_2B:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(common.read_refusal(words(cmd)))

    def test_a_name_is_not_a_flag(self):
        # A resource may be named after the owner's project: only flags and the
        # set-password command are refused, not a name that holds the word.
        argv = g("sql databases create password_dev --instance=aleogr-shared " + SQL
                 + " --quiet")
        self.assertIsNone(refusal("gcp-cloud-sql_database-create", argv))

    def test_auth_list_and_version_stay_reads(self):
        for cmd in ("gcloud auth list --filter=status:ACTIVE --format=value(account)",
                    "gcloud --version", "gcloud.cmd --version"):
            self.assertIsNone(common.read_refusal(words(cmd)), cmd)
            self.assertIsNone(common.always_refused(words(cmd)), cmd)


class TestTemporaryFile(unittest.TestCase):
    SKILL = "gcp-artifact-registry_cleanup-configure"
    NAME = "aleogr-cleanup-policy-keep-7.json"

    def setUp(self):
        self.top = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.top)

    def test_writes_the_exact_content_and_says_so(self):
        err = io.StringIO()
        path = common.write_temp_file(self.SKILL, self.NAME, "[\n  1\n]\n", stream=err,
                                      folder=self.top)
        private = common.private_temp_dir(self.top)
        self.assertEqual(path, os.path.join(private, self.NAME))
        self.assertEqual(path, common.temp_file_path(self.NAME, self.top))
        self.assertEqual(os.path.dirname(private), self.top)
        self.assertTrue(os.path.basename(private).startswith("aleogr-"))
        self.assertEqual(err.getvalue(), "+ write %s\n" % path)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"[\n  1\n]\n")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(private).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        # The command's own shape accepts that path, under this temporary folder.
        cmd = g("artifacts repositories set-cleanup-policies demo --location=us-central1 "
                "--project=%s --policy=%s --no-dry-run" % (P, path))
        self.assertIsNone(common.write_refusal(self.SKILL, cmd, root=REGISTRY, temp=self.top))
        # A file already at that name is never written through: created new only.
        self.assertIsNone(common.write_temp_file(self.SKILL, self.NAME, "x",
                                                 stream=io.StringIO(), folder=self.top))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"[\n  1\n]\n")

    def test_the_private_folder_is_removed_when_the_process_ends(self):
        code = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, %r); "
                "import aleogr_common as c; "
                "p = c.write_temp_file(%r, %r, 'x', folder=%r); print(p)"
                % (os.path.dirname(common.__file__), self.SKILL, self.NAME, self.top))
        p = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        path = p.stdout.decode().strip()
        self.assertTrue(path.startswith(os.path.join(self.top, "aleogr-")), path)
        self.assertEqual(os.listdir(self.top), [])

    def test_refuses_another_name_before_showing_it(self):
        for name in ("aleogr-cleanup-policy-keep-51.json", "other.json", "../x.json",
                     "sub/aleogr-cleanup-policy-keep-7.json", ""):
            err = io.StringIO()
            with self.assertRaises(common.WriteRefused):
                common.write_temp_file(self.SKILL, name, "x", stream=err, folder=self.top)
            self.assertEqual(err.getvalue(), "")
        with self.assertRaises(common.WriteRefused):
            common.write_temp_file("gcp_deploy-setup", self.NAME, "x", stream=io.StringIO(),
                                   folder=self.top)
        self.assertEqual(os.listdir(self.top), [])  # refused before its folder is made

    def test_a_link_at_that_name_is_not_followed(self):
        target = os.path.join(self.top, "target")
        with open(target, "w") as f:
            f.write("kept")
        # A link at the old fixed name is not even looked at: the file is in a private
        # folder; one inside that folder (it cannot be known before) is not followed.
        os.symlink(target, os.path.join(self.top, self.NAME))
        os.symlink(target, common.temp_file_path(self.NAME, self.top))
        self.assertIsNone(common.write_temp_file(self.SKILL, self.NAME, "x",
                                                 stream=io.StringIO(), folder=self.top))
        with open(target) as f:
            self.assertEqual(f.read(), "kept")

    def test_ctx_only_when_the_run_may_write(self):
        ctx = common.Context("aleogr-registry-gcp-artifact-registry", REGISTRY, self.SKILL,
                             Writer, "plan", {})
        with self.assertRaises(common.WriteRefused):
            ctx.write_temp_file(self.NAME, "x")

    def test_the_system_temporary_folder(self):
        if os.name != "nt":
            self.assertEqual(common.system_temp_dir(), "/tmp")


class TestBodiesAndNames(unittest.TestCase):
    def test_the_stop_body_as_its_skill_names_it(self):
        b64 = common.base64_of_file(STOP_BODY)
        self.assertEqual(b64, "eyJzZXR0aW5ncyI6eyJhY3RpdmF0aW9uUG9saWN5IjoiTkVWRVIifX0=")
        self.assertEqual(common.json_from_base64(b64),
                         {"settings": {"activationPolicy": "NEVER"}})
        self.assertEqual(common.json_from_base64(" eyJhIjox\nfQ== \n"), {"a": 1})
        for bad in ("", "not base64!", "bm90IGpzb24=", None):
            self.assertIsNone(common.json_from_base64(bad), bad)
        self.assertIsNone(common.base64_of_file(os.path.join(DB, "files", "nothing.json")))

    def test_random_name_part(self):
        got = {common.random_name_part() for _ in range(20)}
        self.assertTrue(all(len(x) == 4 and x.isalnum() and x == x.lower() for x in got))
        self.assertGreater(len(got), 1)
        self.assertEqual(len(common.random_name_part(6)), 6)

    def test_the_test_aid_of_the_random_part(self):
        aid = {"ALEOGR_TEST_RANDOM": "zz99", "FAKE_LOG": "/tmp/calls.log"}
        self.assertEqual(common.random_name_part(4, environ=aid), "zz99")
        # Ignored without FAKE_LOG (the harness's fakes are not in use).
        for env in ({"ALEOGR_TEST_RANDOM": "zz99"},
                    {"ALEOGR_TEST_RANDOM": "zz99", "FAKE_LOG": ""}):
            with self.subTest(env=env):
                got = {common.random_name_part(4, environ=env) for _ in range(20)}
                self.assertGreater(len(got), 1)
        # A malformed value is ignored: another length, a character not of the alphabet.
        for bad in ("zz9", "zz999", "ZZ99", "zz-9", "zz 9", "", "zz99\n"):
            with self.subTest(value=bad):
                env = dict(aid, ALEOGR_TEST_RANDOM=bad)
                got = {common.random_name_part(4, environ=env) for _ in range(20)}
                self.assertGreater(len(got), 1)
                self.assertTrue(all(len(x) == 4 for x in got))
        # Only a <random> of its own length: the run's id (12) and a temporary file's
        # name (8) stay random.
        self.assertEqual(len({common.random_name_part(12, environ=aid) for _ in range(5)}), 5)
        self.assertEqual(len({common.new_run_id() for _ in range(5)}), 5)


class TestCallPluginRefused(unittest.TestCase):
    def test_a_refused_callee_keeps_its_answer(self):
        result = {"aleogr-result": 1, "action": "x", "status": "failed", "outputs": {},
                  "answer": [common.REFUSED_SENTENCE, common.REFUSED_NOTHING_WRITTEN]}
        with StandIns() as s:
            p = os.path.join(s.dir, "aleogr-fake")
            with open(p, "w") as f:
                f.write("#!/bin/sh\n" + suite_line()
                        + "echo '%s'\nexit 70\n" % json.dumps(result))
            os.chmod(p, 0o755)
            got = common.call_plugin("aleogr-fake", "x")
            self.assertEqual(got["answer"], result["answer"])
            self.assertEqual((got["status"], got["callError"]), ("failed", "refused"))
            with open(p, "w") as f:
                f.write("#!/bin/sh\necho not json\nexit 70\n")
            self.assertEqual(common.call_plugin("aleogr-fake", "x")["callError"], "no-result")
            with open(p, "w") as f:
                f.write("#!/bin/sh\necho '%s'\nexit 1\n" % json.dumps(result))
            self.assertEqual(common.call_plugin("aleogr-fake", "x")["callError"], "no-result")

    def test_with_a_real_command_stopped_by_a_refusal(self):
        # The dispatcher of a real plugin: a module whose write is refused exits 70
        # after its failed result, and the caller gets that result.
        top = tempfile.mkdtemp()
        try:
            plugin = os.path.join(top, "aleogr-demo")
            os.makedirs(os.path.join(plugin, "scripts", "skills"))
            os.makedirs(os.path.join(plugin, "bin"))
            shutil.copy(os.path.join(PLUGINS, "aleogr", "scripts", "aleogr_common.py"),
                        os.path.join(plugin, "scripts"))
            shutil.copy(os.path.join(PLUGINS, "aleogr", "bin", "aleogr"),
                        os.path.join(plugin, "bin", "aleogr-demo"))
            with open(os.path.join(plugin, "scripts", "skills", "__init__.py"), "w"):
                pass
            with open(os.path.join(plugin, "scripts", "skills", "demo_x.py"), "w") as f:
                f.write("FAMILY = 'cloud'\nPROVIDER = 'gcp'\nACTION = 'x'\nWRITES = True\n"
                        "def run(args, ctx):\n"
                        "    ctx.write(['gcloud', 'projects', 'delete', 'demo'])\n")
            env = dict(os.environ, PATH=os.path.join(plugin, "bin") + os.pathsep
                       + os.environ.get("PATH", ""), PYTHONDONTWRITEBYTECODE="1")
            old = os.environ.copy()
            os.environ.update(env)
            common.reset_suite_checks()  # the copy answers --suite as this suite does
            saved = os.dup(2)  # the callee's stderr goes through to ours: keep it quiet
            try:
                with open(os.devnull, "w") as null:
                    os.dup2(null.fileno(), 2)
                    got = common.call_plugin("aleogr-demo", "demo_x", {"mode": "apply"})
            finally:
                os.dup2(saved, 2)
                os.close(saved)
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(got["callError"], "refused")
            self.assertEqual(got["answer"], [common.REFUSED_SENTENCE,
                                             common.REFUSED_NOTHING_WRITTEN])
            self.assertEqual(got["mode"], "apply")
        finally:
            shutil.rmtree(top)


class Writer(object):
    FAMILY = "repo"
    PROVIDER = "github"
    ACTION = "variables-set"
    WRITES = True


class Reader(object):
    FAMILY = "repo"
    PROVIDER = "github"
    ACTION = "variables-set"


SET = ["gh", "variable", "set", "GCP_REGION", "--repo", "example-org/example-repo", "--body",
       "us-central1"]


class TestWritingRunnerOfTheContext(unittest.TestCase):
    def ctx(self, module=Writer, mode="apply", read_only=False, skill="github_variables-set"):
        return common.Context("aleogr-repo-github", REPO_GITHUB, skill, module, mode, {},
                              read_only=read_only)

    def test_writable_only_in_apply_without_read_only(self):
        self.assertTrue(self.ctx().writable)
        self.assertFalse(self.ctx(mode="plan").writable)
        self.assertFalse(self.ctx(mode="later").writable)
        self.assertFalse(self.ctx(read_only=True).writable)
        self.assertFalse(self.ctx(module=Reader).writable)
        self.assertEqual(self.ctx(mode="plan").read_only, True)

    def test_refused_outside_apply_before_anything_runs(self):
        with StandIns() as s:
            for ctx in (self.ctx(mode="plan"), self.ctx(read_only=True),
                        self.ctx(module=Reader)):
                with self.assertRaises(common.WriteRefused):
                    ctx.write(SET)
                with self.assertRaises(common.ReadRefused):
                    ctx.run(SET)
            self.assertEqual(s.ran(), [])

    def test_ctx_write_checks_the_skill_s_list(self):
        with StandIns() as s, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(common.WriteRefused):
                self.ctx(skill="github_repo-create").write(SET)
            with self.assertRaises(common.WriteRefused):
                self.ctx().write(["gh", "pr", "merge", "1"])
            self.assertEqual(s.ran(), [])
            c = self.ctx().write(SET)
            self.assertEqual(c.code, 3)
            c = self.ctx().run(SET)  # ctx.run routes a write to ctx.write
            self.assertEqual(len(s.ran()), 2)

    def test_reads_stay_on_the_read_only_runner_in_apply(self):
        with StandIns() as s, contextlib.redirect_stderr(io.StringIO()):
            ctx = self.ctx()
            ctx.read(["gh", "variable", "list", "--repo", "o/r", "--json", "name,value"])
            with self.assertRaises(common.ReadRefused):
                ctx.read(SET)
            self.assertEqual(len(s.ran()), 1)


class TestHiddenValues(unittest.TestCase):
    def test_shown_as_value_and_run_with_the_value(self):
        argv = SET[:-1] + [common.Hidden("us-central1")]
        self.assertEqual(common.show_command(argv),
                         "gh variable set GCP_REGION --repo example-org/example-repo --body "
                         "<value>")
        self.assertEqual(common._plain(argv)[-1], "us-central1")
        self.assertEqual(str(argv[-1]), "<value>")
        self.assertEqual(repr(argv[-1]), "<value>")
        self.assertNotIn("us-central1", "%s %r" % (argv[-1], argv))

    def test_runner_shows_value_and_runs_with_the_value(self):
        with StandIns() as s:
            err = io.StringIO()
            common.run_write("github_variables-set", SET[:-1] + [common.Hidden("s3cr3t x")],
                             stream=err)
            self.assertEqual(err.getvalue(), "+ gh variable set GCP_REGION --repo "
                                             "example-org/example-repo --body <value>\n")
            self.assertEqual(s.ran()[0].split(" ", 1)[1],
                             "variable set GCP_REGION --repo example-org/example-repo --body "
                             "s3cr3t x")

    def test_shown_text_of_choice(self):
        argv = ["git", "config", "--local", "user.name", common.Hidden("octo", "<login>")]
        self.assertEqual(common.show_command(argv), "git config --local user.name <login>")
        self.assertIsNone(common.write_refusal("github_checkout-setup", argv))

    def test_a_refusal_does_not_show_the_value(self):
        argv = ["gh", "variable", "delete", common.Hidden("s3cr3t")]
        with self.assertRaises(common.WriteRefused) as e:
            common.run_write("github_variables-set", argv)
        self.assertNotIn("s3cr3t", str(e.exception))
        argv = ["gh", "variable", "set", "A", "--repo", "o/r", "--body", common.Hidden("s3cr3t")]
        with self.assertRaises(common.ReadRefused) as e:
            common.run_read(argv)
        self.assertNotIn("s3cr3t", str(e.exception))


class Folder(unittest.TestCase):
    def setUp(self):
        self.old = os.getcwd()
        self.top = tempfile.mkdtemp()
        self.dir = os.path.join(self.top, "work")
        self.outside = os.path.join(self.top, "outside")
        os.makedirs(self.dir)
        os.makedirs(self.outside)
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.top)

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()


class TestWriteFile(Folder):
    def test_writes_exact_bytes_creating_folders_and_says_so(self):
        err = io.StringIO()
        text = "line one\r\nline two\n\ttab é\n"
        self.assertTrue(common.write_file("github_ci-setup", ".github/workflows/ci.yml",
                                          text, stream=err))
        self.assertEqual(err.getvalue(), "+ write .github/workflows/ci.yml\n")
        self.assertEqual(self.read(".github/workflows/ci.yml"), text.encode("utf-8"))
        self.assertTrue(common.write_file("go_setup", "web/main.go", b"package main\n",
                                          stream=io.StringIO()))
        self.assertEqual(self.read("web/main.go"), b"package main\n")
        common.write_file("go_setup", "web/main.go", b"x", stream=io.StringIO())
        self.assertEqual(self.read("web/main.go"), b"x")

    def refused(self, skill, path):
        err = io.StringIO()
        with self.assertRaises(common.WriteRefused):
            common.write_file(skill, path, "x", stream=err)
        self.assertEqual(err.getvalue(), "", "a refused write is not shown")

    def test_refuses_an_absolute_path(self):
        self.refused("project-declare", os.path.join(self.dir, ".aleogr", "project.json"))
        self.refused("project-declare", "/.aleogr/project.json")
        self.assertEqual(os.listdir(self.dir), [])

    def test_refuses_a_path_that_leaves_the_folder(self):
        self.refused("go_setup", "../outside/go.mod")
        self.refused("go_setup", "web/../../outside/go.mod")
        self.refused("go_setup", "web/./go.mod")
        self.refused("go_setup", "web//go.mod")
        self.assertEqual(os.listdir(self.outside), [])

    def test_refuses_a_link_that_leads_outside(self):
        os.symlink(self.outside, os.path.join(self.dir, "web"))
        self.refused("go_setup", "web/go.mod")
        os.makedirs(".github")
        os.symlink(self.outside, os.path.join(self.dir, ".github", "workflows"))
        self.refused("github_ci-setup", ".github/workflows/ci.yml")
        os.makedirs(".aleogr")
        os.symlink(os.path.join(self.outside, "project.json"),
                   os.path.join(self.dir, ".aleogr", "project.json"))  # dangling, outside
        self.refused("project-declare", ".aleogr/project.json")
        self.assertEqual(os.listdir(self.outside), [])

    def test_a_link_that_stays_inside_is_refused(self):
        # Through a link that stays inside the folder a skill would write a path it does
        # not name: a file under .git, another skill's file.
        os.makedirs("real")
        os.symlink(os.path.join(self.dir, "real"), os.path.join(self.dir, "web"))
        self.refused("go_setup", "web/go.mod")
        self.assertEqual(os.listdir("real"), [])
        os.makedirs(".git/hooks")
        os.makedirs(".github/workflows")
        os.symlink("../../.git/hooks/pre-commit",
                   os.path.join(self.dir, ".github", "workflows", "ci.yml"))
        self.refused("github_ci-setup", ".github/workflows/ci.yml")
        self.assertEqual(os.listdir(".git/hooks"), [])

    def test_refuses_a_file_the_skill_does_not_name(self):
        self.refused("github_ci-setup", ".github/workflows/deploy.yml")
        self.refused("project-declare", "project.json")
        self.refused("go_setup", "web/other.go")
        self.refused("go_setup", ".github/go.mod")
        self.refused("github_variables-set", "x.txt")
        self.refused("no-such-skill", ".aleogr/project.json")

    def test_a_system_refusal_is_false(self):
        with open("web", "w") as f:
            f.write("a file where a folder is wanted")
        self.assertFalse(common.write_file("go_setup", "web/go.mod", "x",
                                           stream=io.StringIO()))

    def test_ctx_write_file_only_when_the_run_may_write(self):
        for mode, read_only in (("plan", False), ("apply", True)):
            ctx = common.Context("aleogr", "/x", "project-declare", Writer, mode, {},
                                 read_only=read_only)
            with self.assertRaises(common.WriteRefused):
                ctx.write_file(".aleogr/project.json", "{}\n")
        self.assertEqual(os.listdir(self.dir), [])
        ctx = common.Context("aleogr", "/x", "project-declare", Writer, "apply", {})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertTrue(ctx.write_file(".aleogr/project.json", "{}\n"))
        self.assertEqual(err.getvalue(), "+ write .aleogr/project.json\n")


class TestRemoveFile(Folder):
    """Stage 6.1b: the removal of a file, go_setup's only (FILE_REMOVES)."""

    def put(self, path, data=b"x"):
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(path, "wb") as f:
            f.write(data)

    def refused(self, skill, path):
        err = io.StringIO()
        with self.assertRaises(common.WriteRefused):
            common.remove_file(skill, path, stream=err)
        self.assertEqual(err.getvalue(), "", "a refused removal is not shown")

    def test_the_table(self):
        self.assertEqual(sorted(common.FILE_REMOVES), ["go_setup"])
        self.assertEqual(common.FILE_REMOVES["go_setup"],
                         [common.FILE_WRITES["go_setup"][0].replace(r"go\.sum|", "")])

    def test_removes_each_generated_file_and_says_so(self):
        for name in ("go.mod", "main.go", "main_test.go", "db.go", "db_test.go", "Dockerfile"):
            for path in ("web/" + name, "apps/web/" + name):
                with self.subTest(path=path):
                    self.put(path)
                    err = io.StringIO()
                    self.assertTrue(common.remove_file("go_setup", path, stream=err))
                    self.assertEqual(err.getvalue(), "+ remove %s\n" % path)
                    self.assertFalse(os.path.exists(path))
        self.assertEqual(sorted(os.listdir(".")), ["apps", "web"])

    def test_refuses_go_sum_and_every_other_name(self):
        for path in ("web/go.sum", "web/other.go", "web/README.md", "go.mod", "main.go",
                     ".github/go.mod", "web/.git/config", "web/Dockerfile.bak",
                     "web/sub/../go.mod", "web/./main.go", "web//main.go", "../outside/go.mod",
                     os.path.join(self.dir, "web", "main.go"), "/web/main.go", "web/main.go\0",
                     "web\\main.go", ""):
            with self.subTest(path=path):
                if "\0" not in path and path and not os.path.isabs(path):
                    try:
                        self.put(path)
                    except OSError:
                        pass
                self.refused("go_setup", path)
        self.assertTrue(os.path.exists("web/go.sum"))
        self.assertTrue(os.path.exists("web/other.go"))

    def test_refuses_for_every_other_skill(self):
        self.put("web/main.go")
        for skill in ("project-apply", "project-declare", "github_ci-setup",
                      "github_pull-request-open", "gcp_deploy-remove", "no-such-skill", None):
            with self.subTest(skill=skill):
                self.refused(skill, "web/main.go")
        self.put(".aleogr/project.json")
        self.refused("project-declare", ".aleogr/project.json")
        self.assertTrue(os.path.exists("web/main.go"))

    def test_refuses_a_folder_a_link_and_a_missing_file(self):
        os.makedirs("web/main.go")
        self.refused("go_setup", "web/main.go")
        self.assertTrue(os.path.isdir("web/main.go"))
        self.refused("go_setup", "web/go.mod")  # missing
        self.put(os.path.join(self.outside, "main.go"))
        os.makedirs("api")
        os.symlink(os.path.join(self.outside, "main.go"), os.path.join("api", "main.go"))
        self.refused("go_setup", "api/main.go")
        self.put("real/main.go")
        os.symlink("../real/main.go", os.path.join("api", "main_test.go"))
        self.refused("go_setup", "api/main_test.go")
        os.symlink(os.path.join(self.dir, "real"), os.path.join(self.dir, "lnk"))
        self.refused("go_setup", "lnk/main.go")
        os.symlink(self.outside, os.path.join(self.dir, "out"))
        self.refused("go_setup", "out/main.go")
        self.assertTrue(os.path.exists(os.path.join(self.outside, "main.go")))
        self.assertTrue(os.path.exists("real/main.go"))

    def test_ctx_remove_file_only_when_the_run_may_write(self):
        self.put("web/main.go")
        for mode, read_only in (("plan", False), ("apply", True)):
            ctx = common.Context("aleogr-stack-go", "/x", "go_setup", Writer, mode, {},
                                 read_only=read_only)
            with self.assertRaises(common.WriteRefused):
                ctx.remove_file("web/main.go")
        self.assertTrue(os.path.exists("web/main.go"))
        ctx = common.Context("aleogr-stack-go", "/x", "go_setup", Writer, "apply", {})
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertTrue(ctx.remove_file("web/main.go"))
        self.assertEqual(err.getvalue(), "+ remove web/main.go\n")
        self.assertEqual(ctx.writes_run, ["remove web/main.go"])
        self.assertFalse(os.path.exists("web/main.go"))
        ctx = common.Context("aleogr", "/x", "project-apply", Writer, "apply", {})
        self.put("web/main.go")
        with self.assertRaises(common.WriteRefused):
            ctx.remove_file("web/main.go")
        self.assertTrue(os.path.exists("web/main.go"))

    def test_a_system_refusal_is_false(self):
        self.put("web/main.go")

        def refuse(path):
            raise OSError(13, "Permission denied")

        real, common.os.remove = common.os.remove, refuse
        try:
            self.assertFalse(common.remove_file("go_setup", "web/main.go",
                                                stream=io.StringIO()))
        finally:
            common.os.remove = real
        self.assertTrue(os.path.exists("web/main.go"))


class TestBackup(Folder):
    def setUp(self):
        Folder.setUp(self)
        os.makedirs("web")
        with open("web/go.mod", "wb") as f:
            f.write(b"module x\n\ngo 1.27\n")
        os.chmod("web/go.mod", 0o640)
        os.utime("web/go.mod", (1000000000, 1000000000))

    def test_copies_and_puts_back_byte_for_byte(self):
        err = io.StringIO()
        b = common.Backup("go_setup", ["web/go.mod", "web/go.sum"], stream=err)
        self.assertTrue(b.ok)
        self.assertTrue(os.path.isdir(b.dir))
        self.assertTrue(b.existed("web/go.mod"))
        self.assertFalse(b.existed("web/go.sum"))
        self.assertEqual(os.listdir(b.dir), ["go.mod"])
        with open("web/go.mod", "wb") as f:
            f.write(b"module x\n\ngo 1.28\n")
        with open("web/go.sum", "wb") as f:
            f.write(b"sum\n")
        self.assertTrue(b.restore())
        self.assertEqual(self.read("web/go.mod"), b"module x\n\ngo 1.27\n")
        self.assertEqual(os.stat("web/go.mod").st_mode & 0o777, 0o640)
        self.assertEqual(int(os.stat("web/go.mod").st_mtime), 1000000000)
        self.assertFalse(os.path.exists("web/go.sum"))
        backup = b.dir
        b.discard()
        self.assertFalse(os.path.exists(backup))
        self.assertIsNone(b.dir)
        self.assertEqual(err.getvalue().splitlines(), [
            "+ backup web/go.mod web/go.sum", "+ restore web/go.mod web/go.sum",
            "+ remove " + backup])

    def test_go_sum_that_existed_is_put_back(self):
        with open("web/go.sum", "wb") as f:
            f.write(b"old sum\n")
        b = common.Backup("go_setup", ["web/go.mod", "web/go.sum"], stream=io.StringIO())
        with open("web/go.sum", "wb") as f:
            f.write(b"new sum\n")
        self.assertTrue(b.restore())
        self.assertEqual(self.read("web/go.sum"), b"old sum\n")
        b.discard()

    def test_a_file_that_cannot_be_copied(self):
        os.makedirs("web/go.sum")  # a folder: it cannot be copied as a file
        b = common.Backup("go_setup", ["web/go.mod", "web/go.sum"], stream=io.StringIO())
        self.assertFalse(b.ok)
        self.assertIsNone(b.dir)
        self.assertFalse(b.restore())

    def test_a_restore_that_fails_keeps_the_copies(self):
        b = common.Backup("go_setup", ["web/go.mod"], stream=io.StringIO())
        os.remove("web/go.mod")
        os.makedirs("web/go.mod")  # a folder where the file goes back
        self.assertFalse(b.restore())
        self.assertTrue(os.path.isfile(os.path.join(b.dir, "go.mod")))
        b.discard()

    def test_refuses_the_paths_the_file_helper_refuses(self):
        for paths in (["../outside/go.mod"], ["web/other.go"], ["/tmp/go.mod"],
                      ["web/go.mod", "api/go.mod"]):
            with self.subTest(paths=paths):
                err = io.StringIO()
                with self.assertRaises(common.WriteRefused):
                    common.Backup("go_setup", paths, stream=err)
                self.assertEqual(err.getvalue(), "")

    def test_ctx_backup_only_when_the_run_may_write(self):
        ctx = common.Context("aleogr-stack-go", "/x", "go_setup", Writer, "plan", {})
        with self.assertRaises(common.WriteRefused):
            ctx.backup(["web/go.mod"])


class TestWaits(unittest.TestCase):
    def setUp(self):
        common.reset_wait_budget()

    def tearDown(self):
        common.reset_wait_budget()

    def test_sixteen_waits_of_thirty_seconds_then_the_budget_is_spent(self):
        ctx = common.Context("aleogr-cloud-gcp", "/x", "gcp_login-setup", Writer, "apply", {})
        with StandIns() as s, contextlib.redirect_stderr(io.StringIO()):
            got = [ctx.wait() for _ in range(18)]
            self.assertEqual(got, [True] * 16 + [False] * 2)
            self.assertEqual([line.split(" ", 1)[1] for line in s.ran()], ["30"] * 16)
            self.assertTrue(all(line.endswith("/sleep 30") for line in s.ran()))
        self.assertEqual(common.waited_seconds(), 480)
        self.assertEqual(common.WAIT_BUDGET_SECONDS, 480)
        self.assertFalse(common.wait_allowed())

    def test_the_wait_is_shown_and_in_plan_too(self):
        ctx = common.Context("aleogr-cloud-gcp", "/x", "gcp_login-setup", Reader, "plan", {})
        shown = []

        def execute(argv, timeout=None):
            shown.append(common.show_command(argv))
            return common.Completed(0, "", "")

        ctx.execute = execute
        self.assertTrue(ctx.wait())
        self.assertEqual(shown, ["sleep 30"])

    def test_the_budget_counts_across_contexts_of_one_process(self):
        a = common.Context("p", "/x", "a", Writer, "apply", {})
        b = common.Context("p", "/x", "b", Writer, "apply", {})
        a.execute = b.execute = lambda argv, timeout=None: common.Completed(0, "", "")
        for _ in range(10):
            self.assertTrue(a.wait())
        self.assertEqual([b.wait() for _ in range(7)], [True] * 6 + [False])

    def test_fixed_sentence_and_item(self):
        self.assertIn("eight minutes", common.WAIT_BUDGET_SENTENCE)
        self.assertEqual(common.wait_budget_item("gcp_login-setup"), {
            "item": "run again", "reason": "manual",
            "how": "run gcp_login-setup again with the same arguments: it goes on from "
                   "where this run stopped"})
        ctx = common.Context("p", "/x", "go_setup", Writer, "apply", {})
        self.assertEqual(ctx.wait_budget_item(), common.wait_budget_item("go_setup"))


class TestReadOnlyOption(unittest.TestCase):
    def test_command_line(self):
        for argv in (["--read-only", "--json", "s"], ["--json", "--read-only", "s"]):
            inv = common.parse_command_line(argv + ["mode=apply"])
            self.assertEqual((inv.read_only, inv.json, inv.skill, inv.args),
                             (True, True, "s", {"mode": "apply"}))
        inv = common.parse_command_line(["--read-only", "s"])
        self.assertEqual((inv.read_only, inv.json), (True, False))
        self.assertFalse(common.parse_command_line(["s"]).read_only)
        for bad in (["--read-only"], ["--read-only", "--read-only", "s"],
                    ["--json", "--json", "s"], ["--read-only", "--has", "s"]):
            with self.subTest(argv=bad):
                with self.assertRaises(common.UsageError):
                    common.parse_command_line(bad)

    def command(self, *args, **kw):
        """Run aleogr-repo-github with stand-ins of gh and git that record each call."""
        plugin = "aleogr-repo-github"
        with StandIns() as s:
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                       PATH=s.dir + os.pathsep + os.path.dirname(sys.executable))
            p = subprocess.run([sys.executable, os.path.join(PLUGINS, plugin, "bin", plugin)]
                               + list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=env, cwd=tempfile.gettempdir())
            return p.returncode, p.stdout.decode(), p.stderr.decode(), s.ran()

    def test_apply_is_refused_and_nothing_runs(self):
        args = ["github_variables-set", "owner=example-org", "name=example-repo",
                "variables=GCP_REGION=us-central1", "mode=apply"]
        code, out, err, ran = self.command("--read-only", *args)
        self.assertEqual((code, err, ran), (0, "", []))
        self.assertTrue(out.startswith(common.READ_ONLY_APPLY_SENTENCE + "\n\n```aleogr-result\n"))
        self.assertIn('"status": "failed"', out)
        self.assertIn('"mode": "apply"', out)
        self.assertIn('"cost": { "fixed": false, "notes": "nothing was run" }', out)
        self.assertNotIn("us-central1", out)
        code, out, err, ran = self.command("--json", "--read-only", *args)
        obj = json.loads(out)
        self.assertEqual((code, obj["status"], obj["answer"], obj["action"], ran),
                         (0, "failed", [common.READ_ONLY_APPLY_SENTENCE], "variables-set", []))

    def test_plan_runs_as_without_it(self):
        args = ["github_variables-set", "owner=example-org", "name=example-repo",
                "variables=GCP_REGION=us-central1"]
        a = self.command("--read-only", *args)
        b = self.command(*args)
        self.assertEqual(a[:3], b[:3])
        self.assertEqual([x.split("/gh ", 1)[1] for x in a[3]],
                         ["variable list --repo example-org/example-repo --json name,value"])
        self.assertEqual(len(b[3]), 1)

    def test_call_plugin_passes_it_on(self):
        with StandIns() as s:
            p = os.path.join(s.dir, "aleogr-fake")
            with open(p, "w") as f:
                f.write('#!/bin/sh\n' + suite_line()
                        + 'echo \'{"aleogr-result": 1, "args": "\'"$*"\'"}\'\n')
            os.chmod(p, 0o755)
            self.assertEqual(common.call_plugin("aleogr-fake", "x", {"a": "1"},
                                                read_only=True)["args"],
                             "--read-only --json x a=1")
            ctx = common.Context("p", "/x", "s", Reader, "plan", {}, read_only=True)
            self.assertEqual(ctx.call("aleogr-fake", "x")["args"], "--read-only --json x")
            ctx = common.Context("p", "/x", "s", Reader, "plan", {})
            self.assertEqual(ctx.call("aleogr-fake", "x")["args"], "--json x")


class TestDirectModeWithFiles(unittest.TestCase):
    """run.sh in the direct mode checks FILE, SAME_FILE, NO_FILE and FILE_NOT lines
    against the scenario's working folder after the command wrote in it. Checked on a
    copy of the harness with a stand-in plugin whose command writes and removes files."""

    def test_file_lines_see_what_the_command_wrote(self):
        tests = os.path.normpath(os.path.join(HERE, ".."))
        top = tempfile.mkdtemp()
        try:
            t = os.path.join(top, ".claude-plugin", "tests")
            shutil.copytree(os.path.join(tests, "bin"), os.path.join(t, "bin"))
            shutil.copy(os.path.join(tests, "run.sh"), t)
            bin_dir = os.path.join(top, ".claude-plugin", "plugins", "demo", "bin")
            os.makedirs(bin_dir)
            with open(os.path.join(bin_dir, "demo"), "w") as f:
                f.write("#!/bin/sh\n[ \"$1\" = write ] || exit 64\nmkdir -p out\n"
                        "printf 'hello\\n' > out/a.txt\nrm -f gone.txt\n"
                        "echo '```aleogr-result'\necho '{}'\necho '```'\n")
            os.chmod(os.path.join(bin_dir, "demo"), 0o755)
            with open(os.path.join(top, "ref.txt"), "w") as f:
                f.write("hello\n")
            sc = os.path.join(t, "scenarios", "demo-write")
            os.makedirs(os.path.join(sc, "files"))
            with open(os.path.join(sc, "files", "gone.txt"), "w") as f:
                f.write("x\n")
            with open(os.path.join(sc, "prompt.txt"), "w") as f:
                f.write("/demo:write mode=apply\n")
            with open(os.path.join(sc, "expect.txt"), "w") as f:
                f.write("FILE out/a.txt ^hello$\nSAME_FILE out/a.txt ref.txt\n"
                        "NO_FILE gone.txt\nFILE_NOT out/a.txt bye\nNOT_CALLED .\n")
            env = dict(os.environ, RUN_MODE="direct")
            p = subprocess.run(["bash", os.path.join(t, "run.sh"), "demo-write"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
            self.assertEqual((p.returncode, p.stdout.decode()), (0, "PASS demo-write\n"))
            with open(os.path.join(sc, "expect.txt"), "w") as f:
                f.write("FILE out/a.txt ^bye$\n")
            p = subprocess.run(["bash", os.path.join(t, "run.sh"), "demo-write"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
            self.assertEqual(p.returncode, 1)
        finally:
            shutil.rmtree(top)



class TestGlobalFlagsOfGcloud(unittest.TestCase):
    """The global flags of gcloud are refused anywhere in a command, read or write."""

    READ = "gcloud projects describe demo --format=json"
    WRITE = ("gcp-cloud-sql_instance-stop",
             "gcloud sql instances patch aleogr-shared --project=%s "
             "--activation-policy=NEVER --quiet" % S)

    def forms(self, flag):
        value = "x@example.com" if flag in ("--account", "--impersonate-service-account") \
            else "x"
        if flag in ("--log-http", "--user-output-enabled"):
            return [[flag], [flag + "=true"], ["--no-" + flag[2:]], [flag, "false"]]
        return [[flag + "=" + value], [flag, value]]

    def test_every_flag_on_a_read_and_on_a_write(self):
        skill, write = self.WRITE
        self.assertIsNone(common.read_refusal(words(self.READ)))
        self.assertIsNone(refusal(skill, write))
        for flag in common.GCLOUD_REFUSED_FLAGS + ("--billing-project",):
            for form in self.forms(flag):
                for at in ("middle", "end"):
                    with self.subTest(flag=flag, form=form, at=at):
                        r = words(self.READ)
                        w = words(write)
                        if at == "end":
                            r, w = r + form, w + form
                        else:
                            r = r[:3] + form + r[3:]
                            w = w[:4] + form + w[4:]
                        self.assertIsNotNone(common.read_refusal(r))
                        self.assertIsNotNone(common.always_refused(r))
                        self.assertIsNotNone(refusal(skill, w))

    def test_the_flags_named(self):
        for flag in ("--account", "--configuration", "--access-token-file", "--flags-file",
                     "--log-http", "--trace-token", "--verbosity",
                     "--credential-file-override", "--impersonate-service-account",
                     "--user-output-enabled"):
            self.assertIn(flag, common.GCLOUD_REFUSED_FLAGS)

    def test_billing_project_only_where_a_skill_writes_it(self):
        budget = GCLOUD_ALLOWED["gcp_budget-alert-setup"]
        for argv in budget:
            self.assertIsNone(refusal("gcp_budget-alert-setup", argv))
        kept = [a for a in READS_2B if any(x.startswith("--billing-project=") for x in a)]
        self.assertEqual(len(kept), 3)  # budgets list, budgets describe, iap settings get
        for argv in kept:
            self.assertIsNone(common.read_refusal(argv), argv)
            # As `--billing-project <id>` (two arguments) it is refused.
            two = []
            for a in argv:
                two += a.split("=", 1) if a.startswith("--billing-project=") else [a]
            self.assertIsNotNone(common.read_refusal(two), two)
        for cmd in ("gcloud projects describe demo --billing-project=%s" % S,
                    "gcloud sql instances describe aleogr-shared --project=%s "
                    "--billing-project=%s --format=json" % (S, S),
                    "gcloud billing accounts list --billing-project=%s" % S):
            self.assertIsNotNone(common.read_refusal(words(cmd)), cmd)

    def test_a_flag_that_only_starts_the_same_is_not_refused(self):
        # --billing-account is not --account, --display-name is not --configuration.
        for argv in GCLOUD_ALLOWED["gcp_budget-alert-setup"]:
            self.assertTrue(any(a.startswith("--billing-account=") for a in argv))
            self.assertIsNone(common.always_refused(argv))


class TestPersonIsNeverAServiceAccount(unittest.TestCase):
    def test_the_domain_in_any_case(self):
        skill = "gcp_access-grant"
        base = ("iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-api "
                "--region=us-central1 --project=%s --member=user:%%s "
                "--role=roles/iap.httpsResourceAccessor --condition=None --quiet" % P)
        self.assertIsNone(refusal(skill, g(base % "demo-user@example.com")))
        for member in ("x@demo.iam.gserviceaccount.com", "x@DEMO.IAM.GSERVICEACCOUNT.COM",
                       "x@gServiceAccount.com", "x@demo.iam.GServiceAccount.Com"):
            with self.subTest(member=member):
                self.assertIsNotNone(refusal(skill, g(base % member)))


class FakeClock(object):
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class TestTheClockOfARun(unittest.TestCase):
    def setUp(self):
        common.reset_wait_budget()
        self.clock = FakeClock()
        common.set_clock(self.clock, start=self.clock.t)

    def tearDown(self):
        common.set_clock()
        common.reset_wait_budget()

    def test_limits(self):
        self.assertEqual((common.WAIT_CLOCK_LIMIT, common.RUN_DEADLINE), (420, 570))

    def test_the_clock_ends_the_waits_before_the_count_does(self):
        ctx = common.Context("aleogr-cloud-gcp", "/x", "gcp_login-setup", Writer, "apply", {})
        shown = []

        def execute(argv, timeout=None):
            shown.append(common.show_command(argv))
            self.clock.t += 30 + 5  # the wait, and a command of five seconds after it
            return common.Completed(0, "", "")

        ctx.execute = execute
        got = []
        for _ in range(16):
            got.append(ctx.wait())
        # The 12th wait ends at 11 * 35 + 30 = 415 s; a 13th would end at 420 + 30 > 420.
        self.assertEqual(got, [True] * 12 + [False] * 4)
        self.assertEqual(len(shown), 12)
        self.assertLess(common.waited_seconds(), common.WAIT_BUDGET_SECONDS)

    def test_a_wait_that_ends_at_the_limit_is_allowed(self):
        self.clock.t += 390
        self.assertTrue(common.wait_allowed())
        self.clock.t += 0.5
        self.assertFalse(common.wait_allowed())

    def test_the_count_still_decides_with_instant_waits(self):
        ctx = common.Context("aleogr-cloud-gcp", "/x", "gcp_login-setup", Writer, "apply", {})
        ctx.execute = lambda argv, timeout=None: common.Completed(0, "", "")
        self.assertEqual([ctx.wait() for _ in range(18)], [True] * 16 + [False] * 2)

    def test_no_clock_before_the_dispatcher_starts_it(self):
        common.set_clock(self.clock, start=None)
        self.clock.t += 10000
        self.assertEqual(common.elapsed_seconds(), 0.0)
        self.assertTrue(common.wait_allowed())

    def test_the_remaining_time_of_a_command(self):
        self.assertEqual(common.remaining_seconds(), 570)
        self.clock.t += 500
        self.assertEqual(common.remaining_seconds(), 70)
        self.clock.t += 500
        self.assertEqual(common.remaining_seconds(), 1)

    def test_a_command_past_the_deadline_is_killed_and_raises(self):
        self.clock.t += common.RUN_DEADLINE - 1  # one second left
        marker = os.path.join(tempfile.mkdtemp(), "late")
        code = ("import os, sys, time; time.sleep(3); open(sys.argv[1], 'w').close()")
        err = io.StringIO()
        with self.assertRaises(common.TimeLimit) as cm:
            common.run([sys.executable, "-c", code, marker,
                        common.Hidden("s3cr3t")], stream=err)
        self.assertIn("<value>", cm.exception.shown)
        self.assertNotIn("s3cr3t", cm.exception.shown + str(cm.exception) + err.getvalue())
        import time
        time.sleep(3)
        self.assertFalse(os.path.exists(marker), "the command was not killed")
        shutil.rmtree(os.path.dirname(marker))

    def test_what_it_started_is_killed_too(self):
        if os.name != "posix":
            self.skipTest("process groups")
        self.clock.t += common.RUN_DEADLINE - 1
        marker = os.path.join(tempfile.mkdtemp(), "late")
        child = "import sys, time; time.sleep(3); open(sys.argv[1], 'w').close()"
        parent = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', %r, "
                  "sys.argv[1]]).wait()" % child)
        with self.assertRaises(common.TimeLimit):
            common.run([sys.executable, "-c", parent, marker], stream=io.StringIO())
        import time
        time.sleep(3.5)
        self.assertFalse(os.path.exists(marker), "a process the command started was not killed")
        shutil.rmtree(os.path.dirname(marker))

    def test_a_command_within_the_deadline_runs_as_before(self):
        c = common.run([sys.executable, "-c", "print('ok')"], stream=io.StringIO())
        self.assertEqual((c.code, c.out), (0, "ok\n"))
        # A shorter timeout of the caller's own is exit 124, not the run's time limit.
        c = common.run([sys.executable, "-c", "import time; time.sleep(3)"], timeout=0.5,
                       stream=io.StringIO())
        self.assertEqual(c.code, 124)

    def test_a_called_command_past_the_deadline_is_killed_and_raises(self):
        self.clock.t += common.RUN_DEADLINE - 1
        top = tempfile.mkdtemp()
        old = os.environ["PATH"]
        try:
            cmd = os.path.join(top, "aleogr-demo")
            with open(cmd, "w") as f:
                f.write("#!/bin/sh\n" + suite_line()
                        + "exec %s -c 'import time; time.sleep(5)'\n" % sys.executable)
            os.chmod(cmd, 0o755)
            os.environ["PATH"] = top
            common.reset_suite_checks()
            with self.assertRaises(common.TimeLimit) as cm:
                common.call_plugin("aleogr-demo", "demo_skill", {"a": "1"})
            self.assertEqual(cm.exception.shown, "aleogr-demo --json demo_skill a=1")
        finally:
            os.environ["PATH"] = old
            shutil.rmtree(top)

    def test_the_context_s_reads_and_writes_run_bounded(self):
        self.clock.t += common.RUN_DEADLINE - 1
        ctx = common.Context("aleogr-cloud-gcp", "/x", "gcp_login-setup", Writer, "apply", {})
        with StandIns(), contextlib.redirect_stderr(io.StringIO()):
            slow = os.path.join(os.environ["PATH"], "gcloud")
            with open(slow, "w") as f:
                f.write("#!/bin/sh\nexec %s -c 'import time; time.sleep(5)'\n"
                        % sys.executable)
            with self.assertRaises(common.TimeLimit) as cm:
                ctx.read(["gcloud", "projects", "describe", "demo"])
            self.assertEqual(cm.exception.shown, "gcloud projects describe demo")
            with self.assertRaises(common.TimeLimit):
                ctx.write(IAP_ENABLE)
        self.assertEqual(ctx.writes_run, [" ".join(IAP_ENABLE)])


# ---------------------------------------------------------------------------
# Stage 6.1a: the three removals. Each is one exact shape of one skill; for every other
# skill, and in every other shape, the rules of always_refused hold as before.

DNS_COMMAND = "aleogr-dns-cloudflare"
RECORD_REMOVE_SKILL = "cloudflare_record-remove"
ZONE_ID = "0123456789abcdef0123456789abcdef"
RECORD_ID = "fedcba9876543210fedcba9876543210"
RECORD_URL = "https://api.cloudflare.com/client/v4/zones/%s/dns_records/%s" % (ZONE_ID,
                                                                              RECORD_ID)
RECORD_REMOVE = ["curl", "--disable", "--silent", "--show-error", "--max-time", "30",
                 "--config", "-", "--request", "DELETE", RECORD_URL]
FIXTURE_KEY = "fixture-key-000000000000000000000000"
EVERY_SKILL = sorted(common.WRITE_SHAPES) + [
    "github_ci-setup", "project-declare", "project-apply", "project-access",
    "cloudflare_record-describe", "gcp_address-describe", None]


def record_remove_refusal(argv, skill=RECORD_REMOVE_SKILL, plugin=DNS_COMMAND, bearer=True):
    return common.write_refusal(
        skill, argv, plugin=plugin,
        bearer=common.Hidden(FIXTURE_KEY, "<key>") if bearer is True else bearer)


class TestRecordRemoval(unittest.TestCase):
    def test_the_golden_command(self):
        self.assertEqual(" ".join(RECORD_REMOVE),
                         "curl --disable --silent --show-error --max-time 30 --config - "
                         "--request DELETE https://api.cloudflare.com/client/v4/zones/"
                         "0123456789abcdef0123456789abcdef/dns_records/"
                         "fedcba9876543210fedcba9876543210")
        self.assertEqual(RECORD_REMOVE[:9], ["curl"] + list(common.CURL_GET[:8]))
        self.assertEqual(RECORD_REMOVE[:10], ["curl"] + list(common.CURL_DELETE))
        self.assertIsNone(record_remove_refusal(RECORD_REMOVE))
        self.assertEqual(common.WRITE_TOOLS[RECORD_REMOVE_SKILL], "curl")
        self.assertEqual(len(common.WRITE_SHAPES[RECORD_REMOVE_SKILL]), 1)

    def test_only_with_the_key_and_only_in_the_dns_command(self):
        self.assertEqual(record_remove_refusal(RECORD_REMOVE, bearer=None),
                         "curl without the key on its standard input")
        for plugin in (None, "aleogr", "aleogr-cloud-gcp", "aleogr-repo-github"):
            self.assertEqual(record_remove_refusal(RECORD_REMOVE, plugin=plugin),
                             "curl is not a provider command")

    def test_the_right_shape_under_another_skill(self):
        for skill in EVERY_SKILL:
            if skill == RECORD_REMOVE_SKILL:
                continue
            with self.subTest(skill=skill):
                self.assertEqual(record_remove_refusal(RECORD_REMOVE, skill=skill),
                                 "curl DELETE")
        self.assertEqual(common.always_refused(RECORD_REMOVE), "curl DELETE")

    def test_it_is_never_a_read(self):
        for plugin in (None, DNS_COMMAND, "aleogr"):
            self.assertIsNotNone(common.read_refusal(RECORD_REMOVE, plugin))
            self.assertIsNotNone(common.read_use_refusal(
                RECORD_REMOVE, plugin, common.Hidden(FIXTURE_KEY, "<key>")))

    def test_another_method(self):
        for method in ("PUT", "PATCH", "delete", "Delete", "POST", "GET", "HEAD", "OPTIONS"):
            cmd = RECORD_REMOVE[:9] + [method, RECORD_URL]
            with self.subTest(method=method):
                self.assertIsNotNone(record_remove_refusal(cmd))
        for cmd in (RECORD_REMOVE[:8] + ["--request=DELETE", RECORD_URL],
                    RECORD_REMOVE[:8] + ["-X", "DELETE", RECORD_URL],
                    RECORD_REMOVE[:8] + ["-XDELETE", RECORD_URL],
                    RECORD_REMOVE + ["--request", "PUT"],
                    RECORD_REMOVE + ["-X", "PATCH"]):
            with self.subTest(cmd=cmd):
                self.assertEqual(record_remove_refusal(cmd)[:5], "curl ")

    def test_another_url(self):
        records = RECORD_URL[:-33]
        for url in (records, records + "/", records + "?name=demo-dev.example.dev",
                    RECORD_URL + "/", RECORD_URL + "?x=1", RECORD_URL + "#x",
                    RECORD_URL + "\n", RECORD_URL + " x", RECORD_URL[:-1],
                    RECORD_URL + "0", records + "/" + RECORD_ID.upper(),
                    records + "/" + "z" * 32, records + "/batch", records + "/*",
                    RECORD_URL.replace("https", "http"),
                    RECORD_URL.replace("api.cloudflare.com", "example.dev"),
                    RECORD_URL.replace("api.cloudflare.com", "api.cloudflare.com.example.dev"),
                    RECORD_URL.replace("/dns_records/", "/purge_cache/"),
                    RECORD_URL.replace("/zones/", "/accounts/"),
                    RECORD_URL.replace(ZONE_ID, ZONE_ID[:-1]),
                    "https://api.cloudflare.com/client/v4/zones/" + ZONE_ID,
                    "https://api.cloudflare.com/client/v4/user/tokens/" + RECORD_ID, ""):
            with self.subTest(url=url):
                self.assertEqual(record_remove_refusal(RECORD_REMOVE[:-1] + [url]),
                                 "curl DELETE")

    def test_a_flag_more_and_a_flag_less(self):
        refused = [
            RECORD_REMOVE[1:], RECORD_REMOVE[:-1], RECORD_REMOVE + ["x"],
            RECORD_REMOVE + [RECORD_URL], RECORD_REMOVE + ["--next", RECORD_URL],
            ["curl"] + RECORD_REMOVE[2:],                              # no --disable
            ["curl", "--verbose"] + RECORD_REMOVE[1:],
            RECORD_REMOVE[:6] + ["/tmp/x"] + RECORD_REMOVE[7:],        # --config <file>
            RECORD_REMOVE[:-1] + ["--header", "X: y", RECORD_URL],
            RECORD_REMOVE[:-1] + ["--data", "{}", RECORD_URL],
            RECORD_REMOVE[:-1] + ["--output", "x", RECORD_URL],
            RECORD_REMOVE[:8] + [RECORD_URL, "--request", "DELETE"],
        ]
        for cmd in refused:
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(record_remove_refusal(cmd))

    def test_the_skill_has_no_other_write(self):
        post = ["curl"] + list(common.CURL_POST) + [
            common.record_body("demo-dev.example.dev", "demo"), RECORD_URL[:-33]]
        self.assertIsNone(record_remove_refusal(post, skill="cloudflare_record-add"))
        self.assertIsNotNone(record_remove_refusal(post))
        self.assertEqual(record_remove_refusal(RECORD_REMOVE, skill="cloudflare_record-add"),
                         "curl DELETE")


class TestAddressRemoval(unittest.TestCase):
    SKILL = "gcp_address-remove"

    @staticmethod
    def delete(host="demo-dev.example.dev", project_id=P):
        return ["gcloud", "beta", "run", "domain-mappings", "delete", "--domain=" + host,
                "--region=us-central1", "--project=" + project_id, "--quiet"]

    def test_the_golden_command(self):
        self.assertEqual(self.delete(), ADDRESS_REMOVE)
        self.assertIsNone(refusal(self.SKILL, ADDRESS_REMOVE))
        self.assertIsNone(common.always_refused(ADDRESS_REMOVE, self.SKILL))
        self.assertEqual(len(common.WRITE_SHAPES[self.SKILL]), 1)

    def test_the_right_shape_under_another_skill(self):
        for skill in EVERY_SKILL:
            if skill == self.SKILL:
                continue
            with self.subTest(skill=skill):
                self.assertEqual(common.write_refusal(skill, ADDRESS_REMOVE),
                                 "gcloud ... delete")
                self.assertEqual(common.always_refused(ADDRESS_REMOVE, skill),
                                 "gcloud ... delete")
        self.assertEqual(common.always_refused(ADDRESS_REMOVE), "gcloud ... delete")

    def test_it_is_never_a_read_and_takes_no_input(self):
        for plugin in (None, "aleogr-cloud-gcp", "aleogr"):
            self.assertEqual(common.read_refusal(ADDRESS_REMOVE, plugin), "gcloud ... delete")
        self.assertEqual(common.write_refusal(self.SKILL, ADDRESS_REMOVE,
                                              bearer=common.Hidden(FIXTURE_KEY)),
                         "a standard input for gcloud")

    def test_a_flag_more_a_flag_less_another_verb(self):
        d = ADDRESS_REMOVE
        refused = [
            d[:-1],                                   # no --quiet
            d + ["--async"], d + ["--force-override"], d + ["--format=json"],
            d + ["--platform=gke"], d + ["--account=owner@example.com"],
            d + ["--impersonate-service-account=x@y.iam.gserviceaccount.com"],
            d[:5] + d[6:], d[:6] + d[7:], d[:7] + d[8:],            # a flag less
            d[:5] + [d[6], d[5]] + d[7:],                           # another order
            d[:5] + ["--domain", "demo-dev.example.dev"] + d[6:],
            d[:5] + ["demo-dev.example.dev"] + d[6:],
            d[:5] + [d[5], d[5].replace("demo-dev", "demo-api-dev")] + d[6:],  # two hosts
            d[:1] + d[2:],                                          # without beta
            ["gcloud", "alpha"] + d[2:],
            d[:4] + ["update"] + d[5:], d[:4] + ["replace"] + d[5:],
            d[:2] + ["app"] + d[3:],
            ["gcloud", "beta", "run", "services", "delete", "demo-web"] + d[6:],
            ["gcloud", "beta", "run", "domain-mappings", "delete", "--all"] + d[6:],
            d[:5] + ["--domain=*.example.dev"] + d[6:],
            d[:5] + ["--domain=Demo-dev.example.dev"] + d[6:],
            d[:5] + ["--domain=example.dev"] + d[6:],
        ]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(self.SKILL, cmd))
                self.assertIsNotNone(common.always_refused(cmd, self.SKILL))

    def test_the_host_names_the_project_of_the_gcp_project(self):
        accepted = [
            ("demo-dev.example.dev", P), ("demo-api-dev.example.dev", P),
            ("acme.demo-dev.example.dev", P), ("demo-web-prd.example.dev", "aleogr-prd-demo-ab12"),
            ("acme.demo-hom.example.dev", "aleogr-hom-demo-zz99"),
            ("my-app-dev.example.dev", "aleogr-dev-my-app-ab12"),
        ]
        for host, project_id in accepted:
            with self.subTest(host=host, project_id=project_id):
                self.assertIsNone(refusal(self.SKILL, self.delete(host, project_id)))
        refused = [
            ("other-dev.example.dev", P),              # another project's name
            ("demo.example.dev", P),                   # no `-` after the project
            ("demodev.example.dev", P),
            ("acme.other-dev.example.dev", P),         # a tenant of another project
            ("acme.demo-hom.example.dev", P),          # a tenant of another environment
            ("acme.demo-api-dev.example.dev", P),      # a tenant under a component
            ("my-dev.example.dev", "aleogr-dev-my-app-ab12"),
            ("demo-dev.example.dev", "aleogr-shared-zz99"),   # not a project's environment
            ("demo-dev.example.dev", "demo-project-1"),
            ("demo-dev.example.dev", "aleogr-dev-demo-ab1"),
        ]
        for host, project_id in refused:
            with self.subTest(host=host, project_id=project_id):
                self.assertIsNotNone(refusal(self.SKILL, self.delete(host, project_id)))
                self.assertEqual(
                    common.always_refused(self.delete(host, project_id), self.SKILL),
                    "gcloud ... delete")

    def test_the_skill_has_no_other_write(self):
        create = g("beta run domain-mappings create --service=demo-web "
                   "--domain=demo-dev.example.dev --region=us-central1 --project=" + P)
        self.assertIsNone(refusal("gcp_address-setup", create))
        self.assertIsNotNone(refusal(self.SKILL, create))
        for cmd in ("gcloud run services delete demo-web --region=us-central1 --project=%s "
                    "--quiet" % P, "gcloud projects delete " + P,
                    "gcloud beta run domain-mappings delete demo-dev.example.dev"):
            self.assertEqual(refusal(self.SKILL, cmd), "gcloud ... delete")


class TestAccessRemoval(unittest.TestCase):
    SKILL = "gcp_access-remove"
    REASON = ("gcloud remove-iam-policy-binding of a member other than allUsers or "
              "allAuthenticatedUsers")

    def test_the_golden_command(self):
        self.assertEqual(" ".join(ACCESS_REMOVE),
                         "gcloud iap web remove-iam-policy-binding --resource-type=cloud-run "
                         "--service=demo-web --region=us-central1 "
                         "--project=aleogr-dev-demo-ab12 --member=user:demo-user@example.com "
                         "--role=roles/iap.httpsResourceAccessor --condition=None --quiet")
        self.assertIsNone(refusal(self.SKILL, ACCESS_REMOVE))
        self.assertIsNone(common.always_refused(ACCESS_REMOVE, self.SKILL))
        self.assertEqual(len(common.WRITE_SHAPES[self.SKILL]), 1)

    def test_the_right_shape_under_another_skill(self):
        for skill in EVERY_SKILL:
            if skill == self.SKILL:
                continue
            with self.subTest(skill=skill):
                self.assertEqual(common.write_refusal(skill, ACCESS_REMOVE), self.REASON)
                self.assertEqual(common.always_refused(ACCESS_REMOVE, skill), self.REASON)
        self.assertEqual(common.always_refused(ACCESS_REMOVE), self.REASON)

    def test_it_is_never_a_read(self):
        for plugin in (None, "aleogr-cloud-gcp", "aleogr"):
            self.assertEqual(common.read_refusal(ACCESS_REMOVE, plugin), self.REASON)

    def swap(self, i, *new):
        return ACCESS_REMOVE[:i] + list(new) + ACCESS_REMOVE[i + 1:]

    def test_another_member(self):
        for member in ("user:demo-user@example.com,user:other@example.com",
                       "group:team@example.com", "domain:example.com",
                       "serviceAccount:demo-web@%s.iam.gserviceaccount.com" % P,
                       "user:demo-web@%s.iam.gserviceaccount.com" % P,
                       "user:x@DEMO.IAM.GSERVICEACCOUNT.COM",
                       "demo-user@example.com", "user:", "user:demo-user", "user:*",
                       "principalSet://iam.googleapis.com/x", "allUsers",
                       "allAuthenticatedUsers", "user:allUsers",
                       "deleted:user:demo-user@example.com?uid=1"):
            with self.subTest(member=member):
                self.assertIsNotNone(refusal(self.SKILL, self.swap(8, "--member=" + member)))
        # A second member, however written.
        for cmd in (ACCESS_REMOVE + ["--member=user:other@example.com"],
                    ACCESS_REMOVE[:9] + ["--member=user:other@example.com"] + ACCESS_REMOVE[9:],
                    self.swap(8, "--member", "user:demo-user@example.com")):
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(self.SKILL, cmd))

    def test_another_role(self):
        for role in ("roles/run.invoker", "roles/owner", "roles/editor", "roles/viewer",
                     "roles/iap.admin", "roles/iap.httpsResourceAccessor2",
                     "roles/iap.httpsresourceaccessor", "projects/%s/roles/custom" % P, ""):
            with self.subTest(role=role):
                self.assertIsNotNone(refusal(self.SKILL, self.swap(9, "--role=" + role)))
        self.assertIsNotNone(refusal(self.SKILL, self.swap(
            9, "--role", "roles/iap.httpsResourceAccessor")))

    def test_all_is_never_passed_and_no_condition(self):
        for more in ("--all", "--condition=None", "--condition-from-file=x",
                     "--condition=expression=true,title=x", "--format=json",
                     "--account=owner@example.com", "--version=1"):
            for cmd in (ACCESS_REMOVE + [more], ACCESS_REMOVE[:-1] + [more, "--quiet"],
                        ACCESS_REMOVE[:-1] + [more]):
                with self.subTest(cmd=" ".join(cmd)):
                    self.assertIsNotNone(refusal(self.SKILL, cmd))
                    self.assertIsNotNone(common.always_refused(cmd, self.SKILL))

    def test_a_flag_less_another_resource_another_order(self):
        a = ACCESS_REMOVE
        refused = [
            a[:-1],                                                  # no --quiet
            a[:4] + a[5:], a[:5] + a[6:], a[:6] + a[7:], a[:7] + a[8:], a[:8] + a[9:],
            a[:9] + a[10:],
            self.swap(4, "--resource-type=backend-services"),
            self.swap(4, "--resource-type=app-engine"),
            self.swap(5, "--service=Demo"), self.swap(5, "--service=a"),
            self.swap(5, "--service=demo-web,demo-api"),
            a[:8] + [a[9], a[8]] + a[10:],                           # the role first
            a[:6] + [a[7], a[6]] + a[8:],                            # the project first
            ["gcloud", "beta"] + a[1:],
            ["gcloud", "run", "services", "remove-iam-policy-binding", "demo-web", a[8],
             "--role=roles/run.invoker", a[6], a[7], "--quiet"],
            ["gcloud", "projects", "remove-iam-policy-binding", P, a[8], a[9], "--quiet"],
            a[:3] + ["set-iam-policy"] + a[4:],
            a[:3] + ["add-iam-policy-binding"] + a[4:],
        ]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(self.SKILL, cmd))

    def test_the_two_skills_of_access_keep_their_own_write(self):
        grant = g("iap web add-iam-policy-binding --resource-type=cloud-run --service=demo-web "
                  "--region=us-central1 --project=%s --member=user:demo-user@example.com "
                  "--role=roles/iap.httpsResourceAccessor --condition=None --quiet" % P)
        self.assertIsNone(refusal("gcp_access-grant", grant))
        self.assertIsNotNone(refusal(self.SKILL, grant))
        self.assertEqual(refusal("gcp_access-grant", ACCESS_REMOVE), self.REASON)
        # The security pass of gcp_deploy-setup is not this skill's either.
        close = GCLOUD_ALLOWED["gcp_deploy-setup"][0]
        self.assertIsNone(refusal("gcp_deploy-setup", close))
        self.assertIsNotNone(refusal(self.SKILL, close))
        self.assertEqual(refusal("gcp_deploy-setup", ACCESS_REMOVE), self.REASON)


class TestDeployRemoval(unittest.TestCase):
    """Stage 6.1b: the two writes of gcp_deploy-remove, each in its one shape."""
    SKILL = "gcp_deploy-remove"

    @staticmethod
    def service(name="demo-web", project_id=P):
        return ["gcloud", "run", "services", "delete", name, "--region=us-central1",
                "--project=" + project_id, "--quiet"]

    @staticmethod
    def account(name="demo-web", project_id=P, of=None):
        return ["gcloud", "iam", "service-accounts", "delete",
                "%s@%s.iam.gserviceaccount.com" % (name, of or project_id),
                "--project=" + project_id, "--quiet"]

    def test_the_golden_commands(self):
        self.assertEqual(self.service(), SERVICE_REMOVE)
        self.assertEqual(self.account(), ACCOUNT_REMOVE)
        for cmd in (SERVICE_REMOVE, ACCOUNT_REMOVE):
            self.assertIsNone(refusal(self.SKILL, cmd))
            self.assertIsNone(common.always_refused(cmd, self.SKILL))
        self.assertEqual(len(common.WRITE_SHAPES[self.SKILL]), 2)

    def test_the_right_shapes_under_another_skill(self):
        for skill in EVERY_SKILL + ["project-apply", "project-access", None]:
            if skill == self.SKILL:
                continue
            for cmd in (SERVICE_REMOVE, ACCOUNT_REMOVE):
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertEqual(common.always_refused(cmd, skill), "gcloud ... delete")
                    if skill:
                        self.assertEqual(common.write_refusal(skill, cmd),
                                         "gcloud ... delete")

    def test_never_a_read_and_no_input(self):
        for cmd in (SERVICE_REMOVE, ACCOUNT_REMOVE):
            for plugin in (None, "aleogr-cloud-gcp", "aleogr"):
                self.assertEqual(common.read_refusal(cmd, plugin), "gcloud ... delete")
            self.assertEqual(common.write_refusal(self.SKILL, cmd,
                                                  bearer=common.Hidden(FIXTURE_KEY)),
                             "a standard input for gcloud")

    def test_a_flag_more_a_flag_less_another_order(self):
        s, a = SERVICE_REMOVE, ACCOUNT_REMOVE
        refused = [
            s[:-1], s + ["--async"], s + ["--format=json"], s + ["--platform=managed"],
            s + ["--account=owner@example.com"], s[:5] + s[6:], s[:6] + s[7:],
            s[:5] + [s[6], s[5]] + s[7:], s[:5] + ["--region", "us-central1"] + s[6:],
            s[:4] + ["demo-web", "demo-api"] + s[5:], ["gcloud", "beta"] + s[1:],
            s[:4] + ["--all"] + s[5:], ["gcloud", "run", "jobs", "delete"] + s[4:],
            a[:-1], a + ["--async"], a + ["--format=json"],
            a + ["--impersonate-service-account=x@y.iam.gserviceaccount.com"],
            a[:5] + a[6:], a[:4] + a[5:], a[:4] + [a[5], a[4]] + a[6:],
            a[:4] + ["--project", P] + a[6:], ["gcloud", "beta"] + a[1:],
            ["gcloud", "iam", "service-accounts", "keys", "delete"] + a[4:],
            a[:4] + ["demo-web"] + a[5:],
            a[:4] + [a[4], a[4].replace("demo-web", "demo-api")] + a[5:],
        ]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(self.SKILL, cmd))
                self.assertIsNotNone(common.always_refused(cmd, self.SKILL))
        # Another verb is no removal: not on the skill's list of writes either.
        for cmd in (s[:3] + ["update"] + s[4:], a[:3] + ["disable"] + a[4:]):
            self.assertIsNone(common.always_refused(cmd, self.SKILL))
            self.assertIsNotNone(refusal(self.SKILL, cmd))

    def test_the_service_is_a_component_of_the_project_of_the_gcp_project(self):
        accepted = [("demo-web", P), ("demo-api", P), ("demo-a", P),
                    ("demo-web", "aleogr-prd-demo-zz99"), ("my-app-web", "aleogr-dev-my-app-ab12"),
                    ("my-app-x-y", "aleogr-hom-my-app-ab12")]
        for name, project_id in accepted:
            with self.subTest(name=name, project_id=project_id):
                self.assertIsNone(refusal(self.SKILL, self.service(name, project_id)))
                self.assertIsNone(refusal(self.SKILL, self.account(name, project_id)))
        refused = [
            ("other-web", P),                         # another project's service
            ("demo", P), ("demoweb", P),              # no component
            ("demo-ci", P),                           # the CI account's name
            ("demo-changes", P), ("demo-true", P), ("demo-yes", P),  # reserved names
            ("demo-deploy-web", P),
            ("demo-web-", P), ("demo-Web", P),
            ("my-web", "aleogr-dev-my-app-ab12"),     # the project a, not a-b
            ("demo-web", "aleogr-shared-zz99"),       # not a project's environment
            ("demo-web", "demo-project-1"), ("demo-web", "aleogr-dev-demo-ab1"),
            ("demo-abcdefghijklmnopqrstuvw", P),      # more than 30 characters
        ]
        for name, project_id in refused:
            with self.subTest(name=name, project_id=project_id):
                for cmd in (self.service(name, project_id), self.account(name, project_id)):
                    self.assertIsNotNone(refusal(self.SKILL, cmd))
                    self.assertEqual(common.always_refused(cmd, self.SKILL),
                                     "gcloud ... delete")

    def test_the_account_is_of_the_project_of_project(self):
        for cmd in (self.account(project_id=P, of="aleogr-dev-demo-zz99"),
                    self.account(project_id=P, of="demo-shared-1"),
                    self.account(project_id="aleogr-dev-demo-zz99", of=P),
                    a_ci_account()):
            with self.subTest(cmd=" ".join(cmd)):
                self.assertEqual(common.always_refused(cmd, self.SKILL), "gcloud ... delete")
        # Never an account of Google's or of another domain.
        for other in ("demo-web@developer.gserviceaccount.com",
                      "demo-web@%s.iam.gserviceaccount.com.example.com" % P,
                      "service-1@gcp-sa-iap.iam.gserviceaccount.com",
                      "demo-web@example.com"):
            cmd = ACCOUNT_REMOVE[:4] + [other] + ACCOUNT_REMOVE[5:]
            self.assertIsNotNone(common.always_refused(cmd, self.SKILL), other)

    def test_the_skill_has_no_other_write(self):
        for cmd in (ADDRESS_REMOVE, ACCESS_REMOVE,
                    "gcloud run services update demo-web --iap --region=us-central1 "
                    "--project=%s --quiet" % P,
                    "gcloud projects delete " + P,
                    "gcloud iam service-accounts create demo-web --project=%s "
                    "--display-name=demo web --quiet" % P,
                    "gcloud run services remove-iam-policy-binding demo-web "
                    "--member=allUsers --role=roles/run.invoker --region=us-central1 "
                    "--project=%s --all --quiet" % P):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(refusal(self.SKILL, cmd))

    def test_the_rule_of_component_names_is_project_declare_s(self):
        from helpers import load_skill
        plan = load_skill("aleogr", "project-plan")
        self.assertEqual(common.COMPONENT_RESERVED, plan._RESERVED_COMPONENTS)
        for name in ("web", "api", "a", "x1-y2", "a" * 20, "deployweb"):
            self.assertTrue(common.component_name_ok(name), name)
        for name in ("ci", "changes", "deploy-web", "Web", "web-", "1web", "a" * 21, "",
                     None, "web_x"):
            self.assertFalse(common.component_name_ok(name), name)
        self.assertEqual(common.component_of_service("demo-web", "demo"), "web")
        self.assertEqual(common.component_of_service("my-app-web", "my-app"), "web")
        self.assertEqual(common.component_of_service("my-app-web", "my"), "app-web")
        for service, project in (("demo-ci", "demo"), ("demo", "demo"), ("other-web", "demo"),
                                 ("demo-web", ""), (None, "demo"), ("demo-web", None)):
            self.assertIsNone(common.component_of_service(service, project))


def a_ci_account():
    return ["gcloud", "iam", "service-accounts", "delete",
            "demo-ci@%s.iam.gserviceaccount.com" % P, "--project=" + P, "--quiet"]


class TestTheReadsOfDeployRemove(unittest.TestCase):
    """The six reads of stage 6.1b already pass the read-only runner; the `delete` beside
    each does not, with any plugin."""
    ACCOUNT = "demo-web@%s.iam.gserviceaccount.com" % P
    READS = [
        g("run services list --region=us-central1 --project=%s --format=json" % P),
        g("run services describe demo-web --project=%s --region=us-central1 --format=json"
          % P),
        g("run services get-iam-policy demo-web --project=%s --region=us-central1 "
          "--format=json" % P),
        g("iam service-accounts list --project=%s --filter=email=%s --format=json"
          % (P, ACCOUNT)),
        g("iam service-accounts get-iam-policy %s --project=%s --format=json" % (ACCOUNT, P)),
        g("projects get-iam-policy demo-shared-1 --format=json"),
    ]
    NEIGHBOURS = [
        g("run services delete --region=us-central1 --project=%s --quiet" % P),
        g("run services delete demo-web --project=%s --region=us-central1 --quiet" % P),
        g("run services delete demo-web --project=%s --region=us-central1 --format=json" % P),
        g("iam service-accounts delete --project=%s --filter=email=%s --quiet" % (P, ACCOUNT)),
        g("iam service-accounts delete %s --project=%s --format=json" % (ACCOUNT, P)),
        g("projects delete demo-shared-1 --quiet"),
    ]

    def test_each_read_passes_and_its_delete_does_not(self):
        for plugin in (None, "aleogr-cloud-gcp", "aleogr"):
            for cmd in self.READS:
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertIsNone(common.read_refusal(cmd, plugin))
            for cmd in self.NEIGHBOURS + [SERVICE_REMOVE, ACCOUNT_REMOVE]:
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertEqual(common.read_refusal(cmd, plugin), "gcloud ... delete")
        for cmd in self.NEIGHBOURS:
            self.assertIsNotNone(refusal("gcp_deploy-remove", cmd), " ".join(cmd))


class TestTheExceptionsAreTheseThree(unittest.TestCase):
    def test_the_table(self):
        self.assertEqual(sorted(common.REMOVALS), [
            "cloudflare_record-remove", "gcp-artifact-registry_images-remove",
            "gcp-cloud-sql_access-remove", "gcp-cloud-sql_database-remove",
            "gcp_access-remove", "gcp_address-remove", "gcp_deploy-remove",
            "gcp_environment-remove", "github_variables-remove"])
        two = ("gcp_deploy-remove", "gcp-cloud-sql_access-remove",
               "gcp-cloud-sql_database-remove")
        for skill, (tool, shapes) in common.REMOVALS.items():
            self.assertEqual(common.WRITE_SHAPES[skill], list(shapes))
            self.assertEqual(common.WRITE_TOOLS[skill], tool)
            self.assertEqual(len(shapes), 2 if skill in two else 1)

    def test_a_shape_in_the_table_of_writes_alone_opens_nothing(self):
        # A removal written as a write shape of another skill stays refused: the
        # exception is the table REMOVALS, by skill, never an entry of WRITE_SHAPES.
        for skill, argv in (("demo_remove-a", RECORD_REMOVE), ("gcp_demo-b", ADDRESS_REMOVE),
                            ("gcp_demo-c", ACCESS_REMOVE), ("gcp_demo-d", SERVICE_REMOVE),
                            ("gcp_demo-e", ACCOUNT_REMOVE)):
            common.WRITE_SHAPES[skill] = [tuple(argv[1:])]
            common.WRITE_TOOLS[skill] = argv[0]
            try:
                self.assertIsNotNone(common.write_refusal(
                    skill, argv, plugin=DNS_COMMAND, bearer=common.Hidden(FIXTURE_KEY)))
            finally:
                del common.WRITE_SHAPES[skill]
                del common.WRITE_TOOLS[skill]

    def test_a_skill_that_is_not_a_name(self):
        for skill in (None, "", 0, ("gcp_address-remove",), ["gcp_address-remove"]):
            self.assertIsNotNone(common.always_refused(ADDRESS_REMOVE, skill))
        for skill in (None, "", ("gcp_deploy-remove",), ["gcp_deploy-remove"]):
            self.assertIsNotNone(common.always_refused(SERVICE_REMOVE, skill))
            self.assertIsNotNone(common.always_refused(ACCOUNT_REMOVE, skill))

    def test_the_context_runs_a_removal_only_as_its_skill_s_write(self):
        class Remover(object):
            DEFAULT_MODE = "plan"
            WRITES = True

        def ctx(skill, mode="apply"):
            return common.Context("aleogr-cloud-gcp", CLOUD, skill, Remover, mode, {})

        with StandIns() as s, contextlib.redirect_stderr(io.StringIO()):
            for removal in (ADDRESS_REMOVE, ACCESS_REMOVE):
                own = [k for k in ("gcp_address-remove", "gcp_access-remove")
                       if common.write_refusal(k, removal) is None]
                self.assertEqual(len(own), 1)
                with self.assertRaises(common.ReadRefused):
                    ctx(own[0]).read(removal)
                with self.assertRaises(common.WriteRefused):
                    ctx(own[0], mode="plan").write(removal)
                with self.assertRaises(common.WriteRefused):
                    ctx("gcp_address-setup").write(removal)
                with self.assertRaises(common.WriteRefused):
                    ctx("gcp_access-grant").write(removal)
            self.assertEqual(s.ran(), [])
            self.assertEqual(ctx("gcp_address-remove").write(ADDRESS_REMOVE).code, 3)
            self.assertEqual(ctx("gcp_access-remove").write(ACCESS_REMOVE).code, 3)
            self.assertEqual(len(s.ran()), 2)
            # curl only in the DNS plugin's command, whatever the skill's name.
            with self.assertRaises(common.WriteRefused):
                ctx(RECORD_REMOVE_SKILL).write(RECORD_REMOVE,
                                               bearer=common.Hidden(FIXTURE_KEY, "<key>"))
            self.assertEqual(len(s.ran()), 2)


class TestTheRemovalsOfPart6c1(unittest.TestCase):
    """Stage 6.1c-1: the two roles and the user of gcp-cloud-sql_access-remove, the copy
    and the delete of gcp-cloud-sql_database-remove, the package of
    gcp-artifact-registry_images-remove, each in its one shape, refused for every other
    skill, without a skill and in any other shape."""
    OWN = [("gcp-cloud-sql_access-remove", ROLE_REMOVE,
            "gcloud remove-iam-policy-binding of a member other than allUsers or "
            "allAuthenticatedUsers"),
           ("gcp-cloud-sql_access-remove", ROLE_REMOVE_2,
            "gcloud remove-iam-policy-binding of a member other than allUsers or "
            "allAuthenticatedUsers"),
           ("gcp-cloud-sql_access-remove", USER_REMOVE, "gcloud ... delete"),
           ("gcp-cloud-sql_database-remove", COPY_EXPORT, "gcloud sql export"),
           ("gcp-cloud-sql_database-remove", DATABASE_REMOVE, "gcloud ... delete"),
           ("gcp-artifact-registry_images-remove", PACKAGE_REMOVE, "gcloud ... delete")]

    def test_the_golden_commands(self):
        for skill, cmd, _why in self.OWN:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNone(refusal(skill, cmd))
                self.assertIsNone(common.always_refused(cmd, skill))

    def test_refused_for_every_other_skill_and_without_a_skill(self):
        for own, cmd, why in self.OWN:
            for skill in EVERY_SKILL + ["project-apply", "project-plan"]:
                if skill == own:
                    continue
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertEqual(common.always_refused(cmd, skill), why)
            for plugin in (None, "aleogr", "aleogr-db-gcp-cloud-sql",
                           "aleogr-registry-gcp-artifact-registry"):
                self.assertEqual(common.read_refusal(cmd, plugin), why)

    def test_another_shape_is_refused_for_its_own_skill(self):
        r, u, x, d, k = ROLE_REMOVE, USER_REMOVE, COPY_EXPORT, DATABASE_REMOVE, PACKAGE_REMOVE
        other_sa = "demo-old@aleogr-dev-other-ab12.iam.gserviceaccount.com"
        refused = {"gcp-cloud-sql_access-remove": [
            r[:-1], r + ["--quiet"], r[:-2] + r[-1:], r[:3] + [P] + r[4:],
            r[:5] + ["--role=roles/cloudsql.admin"] + r[6:],
            r[:5] + ["--role=roles/storage.objectViewer"] + r[6:],
            r[:4] + ["--member=serviceAccount:demo-ci@%s.iam.gserviceaccount.com" % P] + r[5:],
            r[:4] + ["--member=serviceAccount:%s" % other_sa] + r[5:],
            r[:4] + ["--member=serviceAccount:other-old@%s.iam.gserviceaccount.com" % P]
            + r[5:],
            r[:4] + ["--member=serviceAccount:" + SQL_SA] + r[5:],
            r[:4] + ["--member=user:demo-user@example.com"] + r[5:],
            r[:4] + ["--member=group:team@example.com"] + r[5:],
            r[:4] + ["--member=serviceAccount:%s" % OLD_SA,
                     "--member=serviceAccount:%s" % OLD_SA] + r[5:],
            r[:3] + ["aleogr-dev-demo-zz99"] + r[4:],
            u[:-1], u + ["--async"], u[:4] + ["postgres"] + u[5:],
            u[:4] + ["demo-ci@%s.iam" % P] + u[5:],
            u[:4] + ["demo-old@aleogr-dev-other-ab12.iam"] + u[5:],
            u[:4] + ["demo-old@%s.iam.gserviceaccount.com" % P] + u[5:],
            u[:4] + ["demo-old"] + u[5:], u[:6] + ["--project=" + P] + u[7:],
            u[:4] + [u[5], u[4]] + u[6:]],
            "gcp-cloud-sql_database-remove": [
            x + ["--quiet"], x + ["--async"], x[:-1], x[:5] + [x[5].replace(S, "other-pro-1")]
            + x[6:], x[:6] + ["--database=demo_hom"] + x[7:],
            x[:5] + [x[5].replace("demo_dev/", "other_dev/")] + x[6:],
            x[:5] + [x[5].replace(".sql.gz", ".sql")] + x[6:],
            x[:5] + ["gs://other-bucket/demo_dev/20261204T153000Z.sql.gz"] + x[6:],
            x[:7] + ["--project=other-pro-1"], x[:5] + [x[5], "--offload"] + x[6:],
            ["gcloud", "sql", "import", "sql"] + x[4:],
            ["gcloud", "sql", "export", "csv"] + x[4:],
            d[:-1], d + ["--async"], d[:4] + ["postgres"] + d[5:],
            d[:4] + ["demo"] + d[5:], d[:4] + ["demo_dev", "demo_hom"] + d[5:],
            d[:4] + ["Demo_dev"] + d[5:]],
            "gcp-artifact-registry_images-remove": [
            k[:-1], k + ["--async"], k[:4] + ["ci"] + k[5:], k[:4] + ["deploy-web"] + k[5:],
            k[:4] + ["Old"] + k[5:], k[:5] + ["--repository=other"] + k[6:],
            k[:7] + ["--project=aleogr-dev-other-ab12"] + k[8:],
            k[:7] + ["--project=" + S] + k[8:], k[:4] + ["old", "new"] + k[5:],
            k[:4] + ["old/tag"] + k[5:], ["gcloud", "artifacts", "repositories", "delete"]
            + k[5:], ["gcloud", "artifacts", "versions", "delete"] + k[4:]],
        }
        for skill, cmds in refused.items():
            for cmd in cmds:
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertIsNotNone(refusal(skill, cmd))
                    self.assertIsNotNone(common.always_refused(cmd, skill))

    def test_the_skills_have_no_other_write(self):
        for skill, cmd in (("gcp-cloud-sql_access-remove", g(
                "projects add-iam-policy-binding %s --member=serviceAccount:%s "
                "--role=roles/cloudsql.client --condition=None --quiet" % (S, OLD_SA))),
                ("gcp-cloud-sql_access-remove", g(
                    "sql users create demo-old@%s.iam --instance=aleogr-shared --project=%s "
                    "--type=cloud_iam_service_account --quiet" % (P, S))),
                ("gcp-cloud-sql_database-remove", g(
                    "sql databases create demo_dev --instance=aleogr-shared --project=%s "
                    "--quiet" % S)),
                ("gcp-cloud-sql_database-remove", BUCKET_CREATE),
                ("gcp-artifact-registry_images-remove", g(
                    "artifacts repositories create demo --project=%s --location=us-central1 "
                    "--repository-format=docker" % P))):
            with self.subTest(skill=skill, cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(skill, cmd))


class TestTheCopiesBucket(unittest.TestCase):
    """Stage 6.1c-1: the copies bucket of gcp-cloud-sql_copies-setup, its creation and the
    instance's account with the two roles, nothing else."""
    SKILL = "gcp-cloud-sql_copies-setup"

    def test_the_golden_commands(self):
        for cmd in (BUCKET_CREATE, BUCKET_WRITER, BUCKET_READER):
            self.assertIsNone(refusal(self.SKILL, cmd), " ".join(cmd))
        self.assertEqual(len(common.WRITE_SHAPES[self.SKILL]), 2)
        with open(LIFECYCLE, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"rule": [{"action": {"type": "Delete"},
                                                      "condition": {"age": 30}}]})

    def test_the_lifecycle_file_is_the_plugin_s(self):
        b = BUCKET_CREATE
        self.assertIsNotNone(common.write_refusal(self.SKILL, b))  # no root
        for other in (os.path.join(DB, "files", "copies-lifecycle.json"),
                      os.path.join(CLOUD, "scripts", "copies-lifecycle.json"),
                      os.path.join(DB, "files", "stop-body.json"), "/tmp/lifecycle.json"):
            self.assertIsNotNone(refusal(self.SKILL, b[:-1] + ["--lifecycle-file=" + other]))

    def test_another_shape_is_refused(self):
        b, w = BUCKET_CREATE, BUCKET_WRITER
        refused = [
            b[:4] + ["gs://other-bucket"] + b[5:], b[:4] + [COPIES.replace(S, "other-pro-1")]
            + b[5:], b[:5] + ["--project=other-pro-1"] + b[6:], b[:-2] + b[-1:],
            b[:7] + b[8:], b[:8] + b[9:], b + ["--quiet"], b[:-1],
            b[:9] + ["--soft-delete-duration=7d"] + b[10:],
            b[:4] + [COPIES + "/x"] + b[5:],
            ["gcloud", "storage", "buckets", "update"] + b[4:],
            w[:5] + ["--member=serviceAccount:" + OLD_SA] + w[6:],
            w[:5] + ["--member=user:demo-user@example.com"] + w[6:],
            w[:5] + ["--member=allUsers"] + w[6:],
            w[:6] + ["--role=roles/storage.objectAdmin"] + w[7:],
            w[:6] + ["--role=roles/storage.admin"] + w[7:],
            w[:4] + ["gs://other-bucket"] + w[5:], w[:-1], w + ["--quiet"],
            ["gcloud", "storage", "buckets", "remove-iam-policy-binding"] + w[4:],
            ["gcloud", "storage", "buckets", "delete", COPIES],
            ["gcloud", "storage", "rm", COPY],
        ]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(self.SKILL, cmd))

    def test_another_skill_never_makes_it(self):
        for skill in EVERY_SKILL + ["project-apply", "platform-apply"]:
            if skill == self.SKILL:
                continue
            for cmd in (BUCKET_CREATE, BUCKET_WRITER, BUCKET_READER):
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertIsNotNone(common.write_refusal(skill, cmd, root=DB))


class TestTheReadsOfPart6c1(unittest.TestCase):
    """Stage 6.1c-1: each read passes the read-only runner, with any plugin; its write
    neighbour does not."""
    READS = [
        g("projects get-iam-policy %s --format=json" % S),
        g("sql instances describe aleogr-shared --project=%s --format=json" % S),
        g("sql operations list --instance=aleogr-shared --project=%s --filter=status!=DONE "
          "--limit=10 --format=value(operationType,status)" % S),
        g("sql databases list --instance=aleogr-shared --project=%s --format=value(name)" % S),
        g("sql users list --instance=aleogr-shared --project=%s --format=json" % S),
        g("iam service-accounts list --project=%s --format=json" % P),
        g("artifacts packages list --repository=demo --location=us-central1 --project=%s "
          "--format=json" % P),
        g("storage buckets describe %s --format=json" % COPIES),
        g("storage buckets get-iam-policy %s --format=json" % COPIES),
        g("storage objects describe %s --format=json" % COPY),
        # The buckets of the shared project: the copies bucket must be among them.
        g("storage buckets list --project=%s --format=json" % S),
    ]
    NEIGHBOURS = [
        ROLE_REMOVE, g("sql instances patch aleogr-shared --project=%s "
                       "--activation-policy=ALWAYS --async --quiet" % S),
        g("sql operations cancel x --project=%s" % S), DATABASE_REMOVE, USER_REMOVE,
        g("iam service-accounts delete %s --project=%s --quiet" % (OLD_SA, P)),
        PACKAGE_REMOVE, BUCKET_CREATE, BUCKET_WRITER,
        g("storage objects delete %s" % COPY),
        g("storage buckets update %s --format=json" % COPIES),
        g("storage buckets set-iam-policy %s p.json" % COPIES),
        g("storage objects update %s --format=json" % COPY),
        g("storage cp %s ." % COPY), g("storage cat %s" % COPY),
        COPY_EXPORT,
        # The reads themselves, in another shape or of another bucket.
        g("storage buckets describe gs://other-bucket --format=json"),
        g("storage buckets describe %s" % COPIES),
        g("storage buckets list --format=json"),
        g("storage buckets list --project=%s" % S),
        g("storage buckets list --project=%s --format=json --raw" % S),
        g("storage buckets list gs://other-bucket --project=%s --format=json" % S),
        g("storage buckets list --project=Not_A_Project --format=json"),
        g("storage buckets create gs://x --project=%s" % S),
        g("storage buckets delete %s --quiet" % COPIES),
        g("storage objects describe gs://other-bucket/x.sql.gz --format=json"),
        g("storage objects describe %s/x --format=json" % COPIES),
        g("artifacts packages list --repository=demo --location=us-central1 --project=%s"
          % P),
        g("artifacts packages list --location=us-central1 --repository=demo --project=%s "
          "--format=json" % P),
    ]

    def test_each_read_passes_and_its_neighbour_does_not(self):
        for plugin in (None, "aleogr", "aleogr-cloud-gcp", "aleogr-db-gcp-cloud-sql",
                       "aleogr-registry-gcp-artifact-registry"):
            for cmd in self.READS:
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertIsNone(common.read_refusal(cmd, plugin))
            for cmd in self.NEIGHBOURS:
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertIsNotNone(common.read_refusal(cmd, plugin))


class TestTheRemovalsOfPart6c2(unittest.TestCase):
    """Stage 6.1c-2: the four CI secrets of github_variables-remove and the GCP project
    of gcp_environment-remove, each in its one shape, refused for every other skill,
    without a skill and in any other shape."""
    OWN = [("github_variables-remove", cmd, "gh api DELETE", "method DELETE")
           for cmd in SECRET_REMOVES] + [
        ("gcp_environment-remove", PROJECT_REMOVE, "gcloud ... delete", "gcloud ... delete")]

    def test_the_golden_commands(self):
        self.assertEqual(list(common.CI_SECRET_NAMES), CI_SECRETS)
        self.assertEqual(SECRET_REMOVE, [
            "gh", "api", "-i", "-X", "DELETE",
            "repos/example-org/example-repo/actions/secrets/GCP_PROJECT_ID"])
        self.assertEqual(PROJECT_REMOVE,
                         ["gcloud", "projects", "delete", "aleogr-dev-demo-ab12", "--quiet"])
        for skill, cmd, _why, _read in self.OWN:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNone(refusal(skill, cmd))
                self.assertIsNone(common.always_refused(cmd, skill))
        for env in ("dev", "hom", "prd"):
            cmd = g("projects delete aleogr-%s-demo-ab12 --quiet" % env)
            self.assertIsNone(refusal("gcp_environment-remove", cmd))

    def test_refused_for_every_other_skill_and_without_a_skill(self):
        for own, cmd, why, read_why in self.OWN:
            for skill in EVERY_SKILL + ["project-apply", "project-plan", "platform-apply",
                                        "github_variables-set", "gcp_environment-create"]:
                if skill == own:
                    continue
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertEqual(common.always_refused(cmd, skill), why)
                    if skill is not None:
                        self.assertIsNotNone(common.write_refusal(skill, cmd))
            self.assertEqual(common.always_refused(cmd), why)
            for plugin in (None, "aleogr", "aleogr-cloud-gcp", "aleogr-repo-github"):
                self.assertEqual(common.read_refusal(cmd, plugin), read_why)

    def test_another_shape_is_refused_for_its_own_skill(self):
        s, d = SECRET_REMOVE, PROJECT_REMOVE
        path = "repos/example-org/example-repo/actions/"
        refused = {"github_variables-remove": [
            # A fifth secret name, a variable, `gh secret delete`, another path.
            s[:5] + [path + "secrets/OTHER_TOKEN"],
            s[:5] + [path + "secrets/GCP_REGION"],
            s[:5] + [path + "secrets/GCP_PROJECT_ID0"],
            s[:5] + [path + "secrets/gcp_project_id"],
            s[:5] + [path + "secrets/GCP_PROJECT_ID/"],
            s[:5] + [path + "secrets/"], s[:5] + [path + "secrets"],
            s[:5] + [path + "variables/GCP_PROJECT_ID"],
            s[:5] + [path + "variables/GCP_REGION"],
            s[:5] + ["repos/example-org/example-repo"],
            s[:5] + ["repos/example-org/example-repo/environments/dev/secrets/GCP_PROJECT_ID"],
            s[:5] + ["repos/example-org/example-repo/dependabot/secrets/GCP_PROJECT_ID"],
            s[:5] + ["repos/example-org/example-repo/codespaces/secrets/GCP_PROJECT_ID"],
            s[:5] + ["orgs/example-org/actions/secrets/GCP_PROJECT_ID"],
            s[:5] + ["/" + s[5]], s[:5] + [s[5] + "?x=1"],
            s[:5] + ["repos/example-org/../other-org/example-repo/actions/secrets/"
                     "GCP_PROJECT_ID"],
            s[:5] + ["repos/example-org/example-repo/actions/runners/1"],
            s[:5] + ["repos/example-org/example-repo/rulesets/1"],
            s[:5] + ["repos/example-org/example-repo/git/refs/heads/main"],
            s[:5], s + ["x"], s + [s[5]], s + ["--paginate"],
            s[:2] + s[3:], s[:2] + ["-X", "DELETE", "-i", s[5]],
            s[:2] + ["-i", "--method", "DELETE", s[5]], s[:2] + ["-i", "-XDELETE", s[5]],
            s[:2] + ["-iX", "DELETE", s[5]], s[:2] + ["-i", "-X", "delete", s[5]],
            s[:2] + ["-i", "-X", "PUT", s[5]], s[:2] + ["-i", "-X", "PATCH", s[5]],
            ["gh", "secret", "delete", "GCP_PROJECT_ID", "--repo", "example-org/example-repo"],
            ["gh", "secret", "remove", "GCP_PROJECT_ID", "--repo", "example-org/example-repo"],
            ["gh", "variable", "delete", "GCP_PROJECT_ID", "--repo",
             "example-org/example-repo"],
            ["gh", "repo", "delete", "example-org/example-repo", "--yes"],
            ["gh", "secret", "set", "GCP_PROJECT_ID", "--repo", "example-org/example-repo",
             "--body", "x"]],
            "gcp_environment-remove": [
            # The shared project's, an id of another form, another flag.
            d[:3] + [S] + d[4:], d[:3] + ["demo-shared-1"] + d[4:],
            d[:3] + ["aleogr-shared"] + d[4:], d[:3] + ["aleogr-dev-demo"] + d[4:],
            d[:3] + ["aleogr-qa-demo-ab12"] + d[4:], d[:3] + ["aleogr-dev-demo-ab1"] + d[4:],
            d[:3] + ["aleogr-dev-demo-ab123"] + d[4:], d[:3] + ["aleogr-dev--ab12"] + d[4:],
            d[:3] + ["Aleogr-dev-demo-ab12"] + d[4:], d[:3] + ["x-aleogr-dev-demo-ab12"] + d[4:],
            d[:3] + ["projects/" + P] + d[4:], d[:3] + ["123456789012"] + d[4:],
            d[:3] + [P, P] + d[4:], d[:-1], d[:3] + d[4:], d + ["--quiet"],
            d + ["--format=json"], d + ["--async"], d[:-1] + ["--no-user-output-enabled"],
            d[:-1] + ["--format=json"], [d[0], d[1], d[2], "--quiet", P],
            ["gcloud", "beta"] + d[1:], ["gcloud", "alpha"] + d[1:],
            g("projects undelete %s" % P), g("projects update %s --name=x" % P),
            g("projects remove-iam-policy-binding %s --member=user:demo-user@example.com "
              "--role=roles/viewer" % P),
            g("resource-manager folders delete 123456789012"),
            g("projects delete --project=%s --quiet" % P)],
        }
        for skill, cmds in refused.items():
            for cmd in cmds:
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertIsNotNone(refusal(skill, cmd))
                    # What removes is refused before any shape is looked at.
                    if "DELETE" in cmd or "delete" in cmd:
                        self.assertIsNotNone(common.always_refused(cmd, skill))

    def test_the_skills_have_no_other_write(self):
        for skill in ("github_variables-remove", "gcp_environment-remove"):
            self.assertEqual(len(common.WRITE_SHAPES[skill]), 1)


class TestTheSecretsOfHomRemoved(unittest.TestCase):
    """Stage 6.3c: the delete of a CI secret accepts the eight names (the four of dev
    and the four of hom) and no other; every other skill, no skill and every other shape
    stay refused."""

    def test_the_eight_names_pass(self):
        self.assertEqual(list(common.ci_secret_names("hom")), HOM_CI_SECRETS)
        for cmd in SECRET_REMOVES + HOM_SECRET_REMOVES:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNone(refusal("github_variables-remove", cmd))
                self.assertIsNone(common.always_refused(cmd, "github_variables-remove"))
                self.assertIsNotNone(common.read_refusal(cmd))

    def test_a_ninth_name_and_every_other_shape_are_refused(self):
        s = HOM_SECRET_REMOVES[0]
        path = "repos/example-org/example-repo/actions/"
        refused = [s[:5] + [path + "secrets/" + n] for n in (
            "GCP_PRD_PROJECT_ID", "GCP_HOM_REGION", "GCP_HOM_PROJECT_ID0", "GCP_HOM_",
            "HOM_PROJECT_ID", "GCP_HOM_HOM_PROJECT_ID", "gcp_hom_project_id",
            "GCP_HOM_PROJECT_IDGCP_PROJECT_ID", "GCP_DEV_PROJECT_ID", "OTHER_TOKEN")] + [
            s[:5] + [path + "secrets/GCP_HOM_PROJECT_ID/"],
            s[:5] + [path + "variables/GCP_HOM_PROJECT_ID"],
            s[:5] + ["repos/example-org/example-repo/environments/hom/secrets/"
                     "GCP_HOM_PROJECT_ID"],
            s[:5] + ["orgs/example-org/actions/secrets/GCP_HOM_PROJECT_ID"],
            s + ["x"], s[:2] + ["-i", "-X", "PUT", s[5]],
            ["gh", "secret", "delete", "GCP_HOM_PROJECT_ID", "--repo",
             "example-org/example-repo"],
            ["gh", "variable", "delete", "GCP_HOM_PROJECT_ID", "--repo",
             "example-org/example-repo"]]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal("github_variables-remove", cmd))
                # What removes is refused before any shape is looked at.
                if "DELETE" in cmd or "delete" in cmd:
                    self.assertIsNotNone(
                        common.always_refused(cmd, "github_variables-remove"))

    def test_refused_for_every_other_skill_and_without_a_skill(self):
        for cmd in HOM_SECRET_REMOVES:
            for skill in EVERY_SKILL + ["project-apply", "project-plan", "platform-apply",
                                        "github_variables-set", "gcp_environment-create"]:
                if skill == "github_variables-remove":
                    continue
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertEqual(common.always_refused(cmd, skill), "gh api DELETE")
                    if skill is not None:
                        self.assertIsNotNone(common.write_refusal(skill, cmd))
            self.assertEqual(common.always_refused(cmd), "gh api DELETE")
            for other, cmds in ALLOWED.items():
                if other == skill:
                    continue
                for cmd in cmds:
                    with self.subTest(skill=skill, cmd=" ".join(words(cmd))):
                        self.assertIsNotNone(common.write_refusal(
                            skill, words(cmd), root=root_of(other)))

    def test_the_context_runs_them_only_as_their_skill_s_write(self):
        class Remover(object):
            DEFAULT_MODE = "plan"
            WRITES = True

        def ctx(plugin, root, skill, mode="apply"):
            return common.Context(plugin, root, skill, Remover, mode, {})

        cases = (("aleogr-repo-github", REPO_GITHUB, "github_variables-remove",
                  SECRET_REMOVE, "github_variables-set"),
                 ("aleogr-cloud-gcp", CLOUD, "gcp_environment-remove", PROJECT_REMOVE,
                  "gcp_deploy-remove"))
        with StandIns() as s, contextlib.redirect_stderr(io.StringIO()):
            for plugin, root, skill, cmd, other in cases:
                with self.assertRaises(common.ReadRefused):
                    ctx(plugin, root, skill).read(cmd)
                with self.assertRaises(common.WriteRefused):
                    ctx(plugin, root, skill, mode="plan").write(cmd)
                with self.assertRaises(common.WriteRefused):
                    ctx(plugin, root, other).write(cmd)
                with self.assertRaises(common.WriteRefused):
                    ctx("aleogr", os.path.join(PLUGINS, "aleogr"), "project-apply").write(cmd)
            self.assertEqual(s.ran(), [])
            for plugin, root, skill, cmd, _other in cases:
                self.assertEqual(ctx(plugin, root, skill).write(cmd).code, 3)
            self.assertEqual(len(s.ran()), 2)


class TestTheReadsOfPart6c2(unittest.TestCase):
    """Stage 6.1c-2: the eight reads of the check before a GCP project is deleted (the
    pools' read with its providers') and the read of the secrets' names; each passes the
    read-only runner, with any plugin, and its write neighbour does not."""
    REPO = "example-org/example-repo"
    READS = [
        g("projects describe %s --format=json" % P),
        g("services list --enabled --project=%s --format=value(config.name)" % P),
        g("storage buckets list --project=%s --format=json" % P),
        g("run services list --region=us-central1 --project=%s --format=json" % P),
        g("iam service-accounts list --project=%s --format=json" % P),
        g("artifacts repositories list --project=%s --location=all --format=json" % P),
        g("iam workload-identity-pools list --location=global --project=%s --format=json"
          % P),
        g("iam workload-identity-pools providers list --workload-identity-pool=github "
          "--location=global --project=%s --format=json" % P),
        g("projects get-iam-policy %s --format=json" % S),
        ["gh", "secret", "list", "--repo", REPO, "--json", "name"],
    ]
    NEIGHBOURS = [
        PROJECT_REMOVE, g("projects delete %s" % P), g("projects undelete %s" % P),
        g("projects update %s --update-labels=aleogr-project=demo" % P),
        g("projects create %s --format=json" % P),
        g("services enable run.googleapis.com --project=%s" % P),
        g("services disable run.googleapis.com --project=%s" % P),
        g("storage buckets delete gs://demo-bucket --project=%s" % P),
        g("storage buckets create gs://demo-bucket --project=%s --format=json" % P),
        g("storage buckets list --project=%s" % P),
        g("storage rm --recursive gs://demo-bucket"),
        g("run services delete demo-web --region=us-central1 --project=%s --quiet" % P),
        g("run services update demo-web --region=us-central1 --project=%s --format=json" % P),
        g("iam service-accounts delete demo-web@%s.iam.gserviceaccount.com --project=%s "
          "--quiet" % (P, P)),
        g("iam service-accounts create demo-x --project=%s --format=json" % P),
        g("artifacts repositories delete demo --project=%s --location=us-central1 --quiet"
          % P),
        g("artifacts repositories create demo --project=%s --location=us-central1 "
          "--repository-format=docker" % P),
        g("iam workload-identity-pools delete github --location=global --project=%s --quiet"
          % P),
        g("iam workload-identity-pools undelete github --location=global --project=%s" % P),
        g("iam workload-identity-pools providers delete github "
          "--workload-identity-pool=github --location=global --project=%s --quiet" % P),
        g("iam workload-identity-pools providers update-oidc github "
          "--workload-identity-pool=github --location=global --project=%s" % P),
        g("projects set-iam-policy %s policy.json" % S),
        g("projects add-iam-policy-binding %s --member=user:demo-user@example.com "
          "--role=roles/cloudsql.client" % S),
        g("projects remove-iam-policy-binding %s --member=user:demo-user@example.com "
          "--role=roles/cloudsql.client" % S),
        ["gh", "secret", "delete", "GCP_PROJECT_ID", "--repo", REPO],
        ["gh", "secret", "set", "GCP_PROJECT_ID", "--repo", REPO, "--body", "x"],
        ["gh", "variable", "delete", "GCP_PROJECT_ID", "--repo", REPO],
    ] + SECRET_REMOVES

    def test_each_read_passes_and_its_neighbour_does_not(self):
        for plugin in (None, "aleogr", "aleogr-cloud-gcp", "aleogr-repo-github"):
            for cmd in self.READS:
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertIsNone(common.read_refusal(cmd, plugin))
            for cmd in self.NEIGHBOURS:
                with self.subTest(plugin=plugin, cmd=" ".join(cmd)):
                    self.assertIsNotNone(common.read_refusal(cmd, plugin))

    def test_a_neighbour_is_no_write_of_the_two_skills_but_their_own(self):
        own = {"github_variables-remove": SECRET_REMOVES,
               "gcp_environment-remove": [PROJECT_REMOVE]}
        for skill, mine in own.items():
            for cmd in self.NEIGHBOURS + self.READS:
                if cmd in mine:
                    continue
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertIsNotNone(refusal(skill, cmd))


# ---------------------------------------------------------------------------
# Stage 6.2a: the five writes of gcp-cloud-sql_admin-setup (the plan of 6.2a, word for
# word): the platform's database administrator, its login role, who may impersonate
# it, the Data API of the instance, and its database user. No SQL write exists.

ADMIN_SKILL = "gcp-cloud-sql_admin-setup"
ADMIN_SA = "aleogr-shared-sql-admin@%s.iam.gserviceaccount.com" % S
ADMIN_USER = "aleogr-shared-sql-admin@%s.iam" % S
ADMIN_CREATE = ["gcloud", "iam", "service-accounts", "create", "aleogr-shared-sql-admin",
                "--project=" + S, "--display-name=aleogr shared SQL admin", "--quiet"]
ADMIN_ROLE = g("projects add-iam-policy-binding %s --member=serviceAccount:%s "
               "--role=roles/cloudsql.instanceUser --condition=None --quiet" % (S, ADMIN_SA))
ADMIN_IMPERSONATE = g("iam service-accounts add-iam-policy-binding %s --project=%s "
                      "--member=user:demo-user@example.com "
                      "--role=roles/iam.serviceAccountTokenCreator --quiet" % (ADMIN_SA, S))
ADMIN_IMPERSONATE_SA = (ADMIN_IMPERSONATE[:6] + ["--member=serviceAccount:" + CI_SA]
                        + ADMIN_IMPERSONATE[7:])
DATA_API = g("sql instances patch aleogr-shared --project=%s "
             "--data-api-access=ALLOW_DATA_API --quiet" % S)
ADMIN_USER_CREATE = g("sql users create %s --instance=aleogr-shared --project=%s "
                      "--type=cloud_iam_service_account --database-roles=cloudsqlsuperuser "
                      "--quiet" % (ADMIN_USER, S))
ADMIN_WRITES = [ADMIN_CREATE, ADMIN_ROLE, ADMIN_IMPERSONATE, ADMIN_IMPERSONATE_SA, DATA_API,
                ADMIN_USER_CREATE]
OTHER_S = "aleogr-shared-yy88"


class TestTheWritesOfTheSqlAdministrator(unittest.TestCase):
    def test_the_golden_commands(self):
        self.assertEqual(len(common.WRITE_SHAPES[ADMIN_SKILL]), 5)
        self.assertEqual(common.WRITE_TOOLS[ADMIN_SKILL], "gcloud")
        for cmd in ADMIN_WRITES:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNone(refusal(ADMIN_SKILL, cmd))
                self.assertIsNone(common.always_refused(cmd, ADMIN_SKILL))
                # A write is no read, of any command.
                for plugin in (None, "aleogr", "aleogr-db-gcp-cloud-sql"):
                    self.assertIsNotNone(common.read_refusal(cmd, plugin))

    def test_the_names_built_by_the_module_are_the_shapes(self):
        self.assertEqual(common.sql_admin_account(S), ADMIN_SA)
        self.assertEqual(common.sql_admin_user(S), ADMIN_USER)
        self.assertEqual(ADMIN_CREATE[4], common.SQL_ADMIN_ID)

    def test_the_account_that_runs_the_tooling_is_given_hidden(self):
        hidden = (ADMIN_IMPERSONATE[:6]
                  + [common.Hidden("--member=user:demo-user@example.com",
                                   "--member=<the account that runs this>")]
                  + ADMIN_IMPERSONATE[7:])
        self.assertIsNone(refusal(ADMIN_SKILL, hidden))
        shown = common.show_command(hidden)
        self.assertNotIn("example.com", shown)
        self.assertIn("--member=<the account that runs this>", shown)

    def test_another_shape_is_refused(self):
        c, r, i, d, u = ADMIN_CREATE, ADMIN_ROLE, ADMIN_IMPERSONATE, DATA_API, ADMIN_USER_CREATE
        refused = [
            # the account
            c[:4] + ["aleogr-shared-sql-other"] + c[5:], c[:4] + ["demo-web"] + c[5:],
            c[:-1], c + ["--async"], c[:6] + ["--display-name=other"] + c[7:],
            c[:5] + [c[6], c[5]] + c[7:],
            ["gcloud", "iam", "service-accounts", "delete", ADMIN_SA, "--project=" + S,
             "--quiet"],
            ["gcloud", "iam", "service-accounts", "keys", "create", "key.json",
             "--iam-account=" + ADMIN_SA],
            # its login role: another role, a condition, another account, another project
            r[:5] + ["--role=roles/cloudsql.client"] + r[6:],
            r[:5] + ["--role=roles/cloudsql.admin"] + r[6:],
            r[:5] + ["--role=roles/cloudsql.editor"] + r[6:],
            r[:5] + ["--role=roles/owner"] + r[6:],
            r[:5] + ["--role=roles/iam.serviceAccountTokenCreator"] + r[6:],
            r[:6] + ["--condition=expression=true,title=x"] + r[7:],
            r[:6] + ["--condition-from-file=c.json"] + r[7:], r[:6] + r[7:],
            r[:4] + ["--member=serviceAccount:" + CI_SA] + r[5:],
            r[:4] + ["--member=serviceAccount:" + SWITCH_SA] + r[5:],
            r[:4] + ["--member=user:demo-user@example.com"] + r[5:],
            r[:4] + ["--member=allUsers"] + r[5:],
            r[:3] + [OTHER_S] + r[4:], r[:3] + [P] + r[4:],
            r[:4] + ["--member=serviceAccount:aleogr-shared-sql-admin@%s"
                     ".iam.gserviceaccount.com" % OTHER_S] + r[5:],
            r[:-1], r + ["--all"], ["gcloud", "organizations"] + r[2:],
            ["gcloud", "projects", "remove-iam-policy-binding"] + r[3:],
            # who may impersonate it: another account, everyone, another role
            i[:4] + [CI_SA] + i[5:], i[:4] + [SWITCH_SA] + i[5:],
            i[:4] + ["aleogr-shared-sql-admin@%s.iam.gserviceaccount.com" % OTHER_S] + i[5:],
            i[:5] + ["--project=" + OTHER_S] + i[6:],
            i[:6] + ["--member=allUsers"] + i[7:],
            i[:6] + ["--member=allAuthenticatedUsers"] + i[7:],
            i[:6] + ["--member=group:team@example.com"] + i[7:],
            i[:6] + ["--member=domain:example.com"] + i[7:],
            i[:6] + ["--member=demo-user@example.com"] + i[7:],
            i[:6] + ["--member=user:demo-user@example.com",
                     "--member=user:other-user@example.com"] + i[7:],
            i[:7] + ["--role=roles/iam.serviceAccountUser"] + i[8:],
            i[:7] + ["--role=roles/iam.serviceAccountAdmin"] + i[8:],
            i[:7] + ["--role=roles/iam.serviceAccountKeyAdmin"] + i[8:],
            i[:7] + ["--role=roles/owner"] + i[8:],
            i[:-1], i + ["--condition=None"], i[:5] + [i[6], i[5]] + i[7:],
            ["gcloud", "iam", "service-accounts", "remove-iam-policy-binding"] + i[4:],
            ["gcloud", "iam", "service-accounts", "set-iam-policy", ADMIN_SA, "p.json"],
            # the Data API: only on, never with the instance's switch
            d[:5] + ["--data-api-access=DISALLOW_DATA_API"] + d[6:],
            d[:5] + ["--data-api-access=allow_data_api"] + d[6:],
            d[:5] + ["--activation-policy=ALWAYS", "--data-api-access=ALLOW_DATA_API"] + d[6:],
            d[:6] + ["--activation-policy=ALWAYS"] + d[6:],
            d[:6] + ["--activation-policy=NEVER"] + d[6:],
            d[:5] + ["--activation-policy=ALWAYS"] + d[6:],
            d[:5] + ["--activation-policy=NEVER"] + d[6:],
            d[:6] + ["--async"] + d[6:], d[:-1], d[:5] + d[6:],
            d[:6] + ["--no-deletion-protection"] + d[6:],
            d[:6] + ["--database-flags=cloudsql.iam_authentication=off"] + d[6:],
            d[:6] + ["--authorized-networks=0.0.0.0/0"] + d[6:],
            d[:4] + [d[5], d[4]] + d[6:], ["gcloud", "beta"] + d[1:],
            # its database user: the administrator's only, with that one role
            u[:8] + ["--database-roles=postgres"] + u[9:],
            u[:8] + ["--database-roles=cloudsqlsuperuser,postgres"] + u[9:],
            u[:8] + ["--database-roles=cloudsqladmin"] + u[9:],
            u[:8] + ["--database-roles="] + u[9:],
            u[:8] + ["--database-roles=cloudsqlsuperuser",
                     "--database-roles=postgres"] + u[9:],
            u[:4] + ["demo-web@%s.iam" % P] + u[5:],
            u[:4] + ["demo-web@%s.iam" % S] + u[5:],
            u[:4] + ["aleogr-shared-sql-switch@%s.iam" % S] + u[5:],
            u[:4] + ["aleogr-shared-sql-admin@%s.iam" % OTHER_S] + u[5:],
            u[:4] + ["aleogr-shared-sql-admin"] + u[5:], u[:4] + ["postgres"] + u[5:],
            u[:4] + [ADMIN_SA] + u[5:], u[:6] + ["--project=" + OTHER_S] + u[7:],
            u[:7] + ["--type=cloud_iam_user"] + u[8:], u[:7] + ["--type=built_in"] + u[8:],
            u[:7] + u[8:], u[:-1], u + ["--password=x"], u + ["--async"],
            u[:5] + [u[6], u[5]] + u[7:],
            ["gcloud", "sql", "users", "delete"] + u[4:7] + ["--quiet"],
            ["gcloud", "sql", "users", "set-password"] + u[4:7],
            # what the administrator's skill never does
            g("sql instances patch aleogr-shared --project=%s --activation-policy=ALWAYS "
              "--async --quiet" % S),
            STOP,
            g("sql databases create demo_dev --instance=aleogr-shared --project=%s --quiet"
              % S),
        ]
        for cmd in refused:
            with self.subTest(cmd=" ".join(cmd)):
                self.assertIsNotNone(refusal(ADMIN_SKILL, cmd))

    def test_the_user_without_the_role_is_not_this_skill_s(self):
        # gcp-cloud-sql_access-grant keeps its own shape, without --database-roles; the
        # administrator's is never made without it.
        plain = ADMIN_USER_CREATE[:8] + ADMIN_USER_CREATE[9:]
        self.assertIsNotNone(refusal(ADMIN_SKILL, plain))
        own = g("sql users create demo-web@%s.iam --instance=aleogr-shared --project=%s "
                "--type=cloud_iam_service_account --quiet" % (P, S))
        self.assertIsNone(refusal("gcp-cloud-sql_access-grant", own))
        self.assertIsNotNone(refusal(ADMIN_SKILL, own))

    def test_database_roles_is_in_no_other_shape(self):
        component = g("sql users create demo-web@%s.iam --instance=aleogr-shared --project=%s "
                      "--type=cloud_iam_service_account --database-roles=cloudsqlsuperuser "
                      "--quiet" % (P, S))
        for skill in EVERY_SKILL + ["project-apply", "platform-apply"]:
            with self.subTest(skill=skill):
                self.assertIsNotNone(refusal(skill, component) if skill
                                     else common.write_refusal(skill, component))
                if skill != ADMIN_SKILL:
                    self.assertIsNotNone(
                        common.write_refusal(skill, ADMIN_USER_CREATE, root=DB))

    def test_another_skill_never_makes_them(self):
        # No write of the administrator is a write of another skill: its login role is,
        # as words, one of the two roles gcp-cloud-sql_access-grant gives an account on
        # the shared project, and that skill is refused the platform's own accounts.
        for skill in EVERY_SKILL + ["project-apply", "platform-apply"]:
            if skill == ADMIN_SKILL:
                continue
            for cmd in ADMIN_WRITES:
                with self.subTest(skill=skill, cmd=" ".join(cmd)):
                    self.assertIsNotNone(common.write_refusal(skill, cmd, root=DB))

    def test_access_grant_is_refused_the_platform_s_accounts(self):
        """gcp-cloud-sql_access-grant makes a user with no database role and gives
        roles/cloudsql.client: never to the administrator or to the instance's switch,
        whatever project their address names."""
        skill = "gcp-cloud-sql_access-grant"
        for account_id in ("aleogr-shared-sql-admin", "aleogr-shared-sql-switch"):
            for pid in (S, OTHER_S, P):
                user = g("sql users create %s@%s.iam --instance=aleogr-shared --project=%s "
                         "--type=cloud_iam_service_account --quiet" % (account_id, pid, S))
                cmds = [user] + [
                    g("projects add-iam-policy-binding %s --member=serviceAccount:%s@%s"
                      ".iam.gserviceaccount.com --role=%s --condition=None --quiet"
                      % (S, account_id, pid, role))
                    for role in ("roles/cloudsql.client", "roles/cloudsql.instanceUser")]
                for cmd in cmds:
                    with self.subTest(cmd=" ".join(cmd)):
                        self.assertIsNotNone(common.write_refusal(skill, cmd, root=DB))
        # A component's account is given them as before, also one whose id only holds
        # the platform's.
        for account_id in ("demo-web", "aleogr-shared-sql-admin2", "x-aleogr-shared-sql-admin"):
            user = g("sql users create %s@%s.iam --instance=aleogr-shared --project=%s "
                     "--type=cloud_iam_service_account --quiet" % (account_id, P, S))
            role = g("projects add-iam-policy-binding %s --member=serviceAccount:%s@%s"
                     ".iam.gserviceaccount.com --role=roles/cloudsql.client --condition=None "
                     "--quiet" % (S, account_id, P))
            for cmd in (user, role):
                with self.subTest(cmd=" ".join(cmd)):
                    self.assertIsNone(common.write_refusal(skill, cmd, root=DB))
        # The administrator's own role is still its own skill's write.
        self.assertIsNone(common.write_refusal(ADMIN_SKILL, ADMIN_ROLE, root=DB))
        self.assertIsNone(common.write_refusal(ADMIN_SKILL, ADMIN_USER_CREATE, root=DB))

    def test_it_makes_no_write_of_another_skill(self):
        for other, cmds in ALLOWED.items():
            for cmd in cmds:
                with self.subTest(other=other, cmd=" ".join(cmd)):
                    self.assertIsNotNone(refusal(ADMIN_SKILL, cmd))

    def test_who_may_let_an_account_be_impersonated(self):
        for skill in EVERY_SKILL:
            for cmd in (ADMIN_IMPERSONATE, ADMIN_IMPERSONATE_SA):
                why = common.write_refusal(skill, cmd, root=DB)
                self.assertEqual(why is None, skill == ADMIN_SKILL, skill)

    def test_no_sql_write_but_the_guarded_five(self):
        """`execute-sql` is in no shape of WRITE_SHAPES or REMOVALS, and a statement is
        refused for every skill but the one of GUARDED_WRITES whose shape it is."""
        def literals(shape):
            items = shape.items if isinstance(shape, common._Shape) else shape
            return [x for x in items if isinstance(x, str)]
        for skill, shapes in common.WRITE_SHAPES.items():
            for shape in shapes:
                self.assertNotIn("execute-sql", literals(shape), skill)
        for skill, (_tool, shapes) in common.REMOVALS.items():
            for shape in shapes:
                self.assertNotIn("execute-sql", literals(shape), skill)
        base = common.sql_read_command(S, "aleogr-shared", "demo_dev", common.SQL_READ_SCHEMA)
        grant = 'GRANT CREATE ON SCHEMA public TO "demo-web@%s.iam"' % P
        for text in (common.SQL_READ_SCHEMA, 'REVOKE ALL ON DATABASE "demo_dev" FROM PUBLIC',
                     grant):
            cmd = base[:-1] + ["--sql=" + text]
            self.assertEqual(cmd == SQL_GRANT_SCHEMA, text == grant)
            for skill in EVERY_SKILL + ["project-apply", "platform-apply"]:
                with self.subTest(skill=skill, text=text):
                    own = text == grant and skill == "gcp-cloud-sql_access-grant"
                    self.assertEqual(common.write_refusal(skill, cmd, root=DB),
                                     None if own else "gcloud sql instances execute-sql")


if __name__ == "__main__":
    unittest.main()
