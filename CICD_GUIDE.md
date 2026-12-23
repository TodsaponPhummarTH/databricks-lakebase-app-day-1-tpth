# CI/CD Guide — day1-homework-tpth

This guide explains how developers use this repository to develop the watchlist app and ship changes through the automated CI/CD pipeline: **push to GitHub → run tests → deploy only on green**.

## 1. Pipeline overview

```
GitHub (branch: day1-tpth)
    │  push
    ▼
GitHub Actions (.github/workflows/day1-homework-cicd.yml)
    │  POST /api/2.1/jobs/run-now  (job_id: 958888647085231)
    ▼
Databricks job: CI Deploy on Green
    ├─ Task 1: sync-and-test   (notebook ci/run_tests)
    │     • pulls latest commits from GitHub into the workspace Git folder
    │     • runs the pytest unit suite
    │     • FAILS here → deploy is skipped (bad code never reaches the app)
    ▼ (only if tests passed)
    Task 2: deploy-app         (notebook ci/deploy_app)
          • starts the app if it is stopped (self-healing guard)
          • deploys a SNAPSHOT of the synced repo folder
          • waits for deployment success and asserts the app is RUNNING
    ▼
Databricks App: day1-homework-tpth
https://day1-homework-tpth-7474649506244944.aws.databricksapps.com
```

## 2. Prerequisites (what you need before this CI/CD works)

1. **GitHub repository with the app code** — this repo, with the app source in `day1-homework-tpth/`, the CI notebooks in `ci/`, and the workflow file in `.github/workflows/`.
2. **A Databricks Git folder linked to that repo** — in Databricks, click **Add Git folder** (Repos), paste the GitHub clone URL, and authenticate (GitHub App integration or a PAT). This workspace uses Git folder/repo id `3375025665679658`, pinned to branch `day1-tpth`. The `sync-and-test` task pulls the latest commits from this folder.
3. **A Databricks access token, stored as a GitHub repo secret** — the token is **generated on the Databricks side** (User Settings → Developer → Access tokens), then pasted into GitHub (Settings → Secrets and variables → Actions) as `DATABRICKS_TOKEN`, alongside `DATABRICKS_HOST` (the workspace URL). The token acts as your user, so all permissions are Databricks-side: you must be able to run the job, read the Git folder, and deploy the app. No special GitHub permissions are needed beyond the secret.
4. **The Databricks job (the "pipeline service")** — a multi-task job, id `958888647085231`, with two notebook tasks on **serverless compute** (no cluster to configure or maintain). GitHub Actions is the trigger; the Databricks job is the pipeline itself. No other pipeline service is required.
5. **App secrets already set up in Databricks** — secret scope `massive` (key `api-key`, the Massive API key) and scope `database` (key `lakebase-url`, the Lakebase Postgres connection URL). The deployed app reads these at runtime.
6. **The Databricks App must exist** — app `day1-homework-tpth` was created once; the pipeline redeploys it (SNAPSHOT mode) from the synced repo folder.

## 3. GitHub configuration

| Item | Value |
| --- | --- |
| Workflow file | `.github/workflows/day1-homework-cicd.yml` |
| Trigger | Push to branch `day1-tpth`, plus manual `workflow_dispatch` |
| What it does | `curl` POST to `${DATABRICKS_HOST}/api/2.1/jobs/run-now` with `{"job_id": 958888647085231}` |
| Repo secrets | `DATABRICKS_HOST` (workspace URL), `DATABRICKS_TOKEN` (Databricks PAT) |

## 4. Databricks configuration

| Item | Value |
| --- | --- |
| Job | id `958888647085231` (name: CI Deploy on Green), no schedule — triggered by GitHub Actions |
| Task 1 | `sync-and-test` → notebook `ci/run_tests` (serverless) |
| Task 2 | `deploy-app` → notebook `ci/deploy_app` (serverless), runs only if task 1 passes |
| Git folder | repo id `3375025665679658`, branch `day1-tpth` |
| App | `day1-homework-tpth`, compute size MEDIUM, SNAPSHOT deploys from `…/day1-homework-tpth` inside the Git folder |
| App secrets | scopes `massive`/`api-key` and `database`/`lakebase-url` |
| Job permissions | owner: the user who created it (IS_OWNER, CAN_MANAGE); admins group has CAN_MANAGE |

### What `ci/run_tests` does (task 1)

1. Copies `requirements.txt` to local disk (`/tmp`) — pip reading from the `/Workspace` mount is very slow on serverless.
2. Installs the app's real dependencies (flask, sqlalchemy, databricks-sdk, psycopg2-binary) plus pytest.
3. Pulls the latest commits from the `day1-tpth` branch into the workspace Git folder.
4. Copies the source tree to `/tmp/ci` (the workspace mount rejects `__pycache__` writes) and runs `pytest test_app_unit.py` with `PYTHONDONTWRITEBYTECODE=1`. A non-zero exit raises and fails the task — which blocks deployment.

### What `ci/deploy_app` does (task 2)

1. Installs `databricks-sdk`.
2. **Auto-start guard**: fetches the app; if it is not `RUNNING`, calls `start_and_wait` — deploys are rejected when the app is stopped.
3. Deploys: `w.apps.deploy(app_name=APP_NAME, app_deployment=AppDeployment(source_code_path=SOURCE, mode=AppDeploymentMode.SNAPSHOT)).result()`.
4. Waits for the deployment (`timeout=timedelta(seconds=1200)`) and asserts `app.app_status.state == ApplicationState.RUNNING`, then prints the app URL.

## 5. Other services involved

* **GitHub Actions** — the trigger service (free for public repos; standard minutes for private).
* **Databricks Apps** — hosts the deployed Flask app; the app runs under its own service principal (`app-2adrpr day1-homework-tpth`).
* **Lakebase Postgres** — the app's backend database (production branch; plus a dev branch used by opt-in integration tests).
* **Massive API** — external stock-data API the app calls at runtime (key in the `massive` secret scope).

## 6. Developer day-to-day workflow

1. Clone the repo; work on the `day1-tpth` branch.
2. Run tests locally before pushing:
   ```
   cd day1-homework-tpth
   PYTHONDONTWRITEBYTECODE=1 pytest test_app_unit.py -v
   ```
   (Run from a local copy — the workspace FUSE mount rejects `__pycache__`.)
3. Opt-in integration tests against the real dev branch: set `LAKEBASE_SECRET_KEY=lakebase-url-dev` (they auto-skip otherwise and clean up their own rows).
4. Push to `day1-tpth` — CI runs automatically.
5. Watch the run in the Databricks Jobs UI; on green, the change is live at the app URL.
6. If a run fails, open the failed task's output — the pipeline intentionally blocks deployment on any test failure.

## 7. Gotchas learned the hard way

* The SDK's `wait_get_deployment_app_succeeded` needs `timeout=timedelta(...)`, not an int — an int crashes with `AttributeError`.
* `w.apps.get(...).app_status.state` is the `ApplicationState` **enum** — compare against `ApplicationState.RUNNING`, never the string `"RUNNING"`.
* Deploying to a stopped (`UNAVAILABLE`) app is rejected — the auto-start guard in `ci/deploy_app` handles this.
* Keep the workspace copy of the `ci/` notebooks in sync with the repo: `sync-and-test` pulls from GitHub, so **commit and push changes to the ci/ notebooks** or they can be overwritten on the next run.

## 8. Quick reference

| What | Where |
| --- | --- |
| CI job | Jobs → id 958888647085231 |
| Test notebook | `ci/run_tests` |
| Deploy notebook | `ci/deploy_app` |
| GitHub workflow | `.github/workflows/day1-homework-cicd.yml` |
| App URL | https://day1-homework-tpth-7474649506244944.aws.databricksapps.com |
| Git folder | repo id 3375025665679658, branch `day1-tpth` |