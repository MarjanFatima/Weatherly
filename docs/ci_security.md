# CI/CD and security

Every pull request and every push to `main` runs four automatic checks on GitHub (`.github/workflows/ci.yml`). A pull request can only be merged when all of them are green, once branch protection is on (see below).

| Check | What it does | Fails when |
|---|---|---|
| **lint** | Fast scan for broken code (`ruff`) | Syntax errors, undefined names, unused imports or variables |
| **tests** | All 44 tests, on the exact package versions in `requirements-lock.txt` | Any test fails |
| **security** | Leaked keys in the whole Git history (`gitleaks`); known vulnerabilities in our packages (`pip-audit`); risky code patterns (`bandit`, medium and high only) | A secret is found, a package has an unaccepted vulnerability, or risky code is added |
| **model-gate** | Pulls `data-v1` and the models from S3, runs `dvc repro`, then the **promotion gate** (`pipelines.evaluate`) | A model misses any acceptance criterion in `params.yaml` |

The model gate also warns when `dvc.lock` is out of date, i.e. someone changed code or data but didn't run `dvc repro`, `dvc push` and commit `dvc.lock`. The gate's verdict and criteria table appear on the run's **Summary** page, and the reports can be downloaded as an artifact.

**Tested before release:**
- **A fresh clone** pulls the data and reports "up to date".
- **Impossible criteria** make the gate print FAIL and exit with an error, which fails the build.
- **The workflow file** passes `actionlint`.

## One-time setup on GitHub (repo owner, about 10 minutes)

**1. Add the S3 key as secrets,** so the model gate can pull data:
   - Open **Settings → Secrets and variables → Actions → New repository secret**.
   - Add `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`: the team key from the .csv.
   - Without them, the model gate shows a notice and skips. GitHub never shows secrets in logs.

**2. Protect `main`.** Open **Settings → Branches → Add branch ruleset** (or *Add rule*) for `main` and turn on:
   - Require a pull request before merging. Optionally, require 1 approval.
   - Require status checks to pass: select `lint`, `tests`, `security` and `model-gate`. They appear in the list after the workflow has run once.
   - Block force pushes.

**3. Security alerts.** Under **Settings → Code security**, turn on:
   - Dependabot alerts and Dependabot security updates
   - Secret scanning and push protection

   `.github/dependabot.yml` also keeps the GitHub Actions we use up to date.

## Exact package versions (the lock file)

`requirements.txt` lists what we need. **`requirements-lock.txt` pins the exact version of all 228 packages,** for Mac, Windows and Linux, on Python 3.12. CI uses it, and the Docker image will too, so a new release of some library (like OpenTelemetry 1.46 in December) can't break things without us choosing to update.

```bash
python -m pip install -r requirements-lock.txt     # recommended on laptops too: same versions as CI
```

**To update** (after adding a package to `requirements.txt`, or to take updates on purpose):
```bash
pip install uv
uv pip compile requirements.txt --python-version 3.12 --universal -o requirements-lock.txt
python -m pytest -q          # then commit both files
```

## Security measures in place

| Area | Measure |
|---|---|
| **Secrets** | AWS keys only in `.dvc/config.local` (ignored by Git) and in GitHub secrets. `gitleaks` scans the full history on every run. The history was scanned when this was set up, and no leaks were found |
| **AWS** | The private S3 bucket blocks all public access. The IAM policy allows only this one bucket. Bucket versioning lets deleted or overwritten data be restored. A $5 budget alert guards the credits |
| **Code** | Pull requests and required checks. `bandit` scans for risky code |
| **Dependencies** | Exact versions (lock file). `pip-audit` checks for known vulnerabilities on every run. Dependabot opens security updates |
| **CI permissions** | The workflow has read-only access to the repo (`permissions: contents: read`). MLflow telemetry is switched off |
| **Data** | No data files in Git (DVC + S3). Validation blocks bad or stale data before it reaches the model |

**Accepted risk** (reviewed Dec 2026):

| ID | Package | Why accepted | Review |
|---|---|---|---|
| PYSEC-2026-2447 | diskcache 5.6.3 (inside DVC) | Exploiting it needs someone who can already write to the local DVC cache folder. No fixed version exists | Remove `--ignore-vuln` from `ci.yml` when a fix is released |

## Still to come with deployment (CD)

- **Build the Docker image in CI** (from Hammas's `docker-api` branch, plus the fixes noted there) and scan it with **Trivy**.
- **Deploy on merge to `main`:**
  - Push the image to a registry (Amazon ECR or GitHub Container Registry).
  - Update the EC2 server.
  - Check `/health`.
  - Roll back if the health check fails.
- **On the server:** HTTPS; only the dashboard and API reachable from outside (not MLflow, Prefect or the database); an IAM role for S3 instead of keys.
