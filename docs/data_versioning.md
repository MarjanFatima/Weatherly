# Data versioning with DVC and Amazon S3

Git stores our code. **DVC stores our data**: about 70 MB of airport reports, forecasts, validated tables and model datasets. Git holds small pointer files (`data/raw.dvc`, `dvc.lock`) that say exactly which data goes with each commit. The data itself sits in a private S3 bucket.

- **Teammates get the data with `dvc pull`.** Nobody needs to send snapshots anymore.
- **Every model can be traced to its data.** Module 3 logs the Git commit and data version with each MLflow run.
- **Old versions come back with one command:** `git checkout data-v1 && dvc checkout`.

## How the pipeline is set up

```
pipelines.ingest (internet)  ->  data/raw          saved with:  dvc add data/raw   ->  data/raw.dvc
                                     |
dvc.yaml  stage "validate"    ->  data/validated   (python -m pipelines.validate --as-of latest)
                                     |
dvc.yaml  stage "features"    ->  data/features    (python -m pipelines.build_features --rule ...)
                                                    setting in params.yaml: features.uncertain_rule
```

`dvc repro` re-runs only the stages whose inputs changed: data, code or settings.
- Change `uncertain_rule` in `params.yaml` → only "features" re-runs.
- Edit `ml/validation/` → both stages re-run.
- Change nothing → "Data and pipelines are up to date."

Downloads aren't a DVC stage, because they depend on the internet. Their result is saved with `dvc add data/raw` instead.

## Who can do what on AWS

| Who | Access | How |
|---|---|---|
| All 5 team members | Read and write the bucket | One shared IAM user, `weatherly-dvc`, with one access key that everyone uses |
| GitHub Actions (later, Days 5–7) | Read and write | The same key, stored as a GitHub secret |
| EC2 server (later, deployment) | Read and write | An instance role, so no keys at all |

The key can only reach this one bucket (policy `weatherly-dvc-access`). Bucket versioning is on, so anything deleted or overwritten by mistake can be restored. The bucket address is in `.dvc/config` (in Git). **The key goes only in `.dvc/config.local`, which Git never sees.**

---

## Part A: AWS setup (one person, about 20 minutes, done once)

Sign in to the AWS console with the account that has the credits.

1. **Protect the account and the credits.**
   - Turn on MFA for the root user (top-right menu → Security credentials).
   - Billing → Budgets → Create budget → "Monthly cost budget" of **$5**, with an email alert.
2. **Create the bucket.** S3 → Create bucket:
   - Name: `weatherly-dvc-<team initials>` (must be unique worldwide)
   - Region: **Asia Pacific (Mumbai) ap-south-1**
   - **Block all public access: on** (the default)
   - **Bucket Versioning: Enable** (lets you restore anything deleted or overwritten by mistake)
   - Leave everything else as the default, and create it.
3. **Create the policy.** IAM → Policies → Create policy → JSON tab. Paste this, replacing `weatherly-dvc-xx` twice, and name it `weatherly-dvc-access`:
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
     "Resource": "arn:aws:s3:::weatherly-dvc-xx"},
    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
     "Resource": "arn:aws:s3:::weatherly-dvc-xx/*"}
  ]
}
```
4. **Create the shared user.** IAM → Users → Create user:
   - Name: `weatherly-dvc`. Leave "console access" unticked.
   - Permissions: "Attach policies directly" → tick `weatherly-dvc-access` → Create user.
5. **Create its key.** Open the user → Security credentials → **Create access key** → choose "Command Line Interface (CLI)" → tick the confirmation → **Download .csv file**. You can only download it once.
6. **Share the key privately.** Send the .csv to each teammate in a direct message, never in the group chat, on GitHub or in screenshots. If it leaks: in IAM, deactivate the key, create a new one and send it again to everyone.

## Part B: first push (one person, about 10 minutes, done once)

From `main`, with the data in `data/` and the tests passing:
```bash
git checkout main && git pull
git checkout -b dvc-setup
python -m pip install -r requirements.txt          # includes dvc[s3]
git rm --cached reports/validation_latest.json reports/validation_latest.md   # reports now stay local
dvc init
dvc remote add -d shared s3://weatherly-dvc-xx/dvc
dvc remote modify shared region ap-south-1
dvc remote modify --local shared access_key_id <team Access key ID>
dvc remote modify --local shared secret_access_key <team Secret access key>
dvc add data/raw
dvc repro                 # rebuilds data/validated and data/features (about a minute)
dvc push                  # uploads about 70 MB to S3
git status                # small files only: .dvc/config, .dvcignore, data/raw.dvc, dvc.lock, .gitignore files. No CSVs!
git add -A && git commit -m "Version data with DVC on S3 (data-v1)"
git push -u origin dvc-setup
```
Open a pull request and merge it. Then tag the version on `main`:
```bash
git checkout main && git pull
git tag data-v1 && git push origin data-v1
```
In the S3 console, the bucket should now contain a `dvc/` folder.

## Part C: everyone else (about 5 minutes each)

```bash
git pull                                    # or: git clone https://github.com/MarjanFatima/Weatherly
source venv/bin/activate                    # Windows: venv\Scripts\activate
python -m pip install -r requirements.txt
dvc remote modify --local shared access_key_id <team Access key ID>
dvc remote modify --local shared secret_access_key <team Secret access key>
dvc pull
dvc status                                  # expect: Data and pipelines are up to date.
python -m pytest -q
```

---

## Everyday use

| I want to… | Run |
|---|---|
| Get the latest data | `git pull && dvc pull` |
| Rebuild after changing code or `params.yaml` | `dvc repro` |
| See what's out of date | `dvc status` |
| See which settings changed | `dvc params diff` |
| Go back to data-v1 | `git checkout data-v1 && dvc checkout` (return with `git checkout main && dvc checkout`) |

**Saving new data.** Anyone can do this. Say in the group chat first, so two people don't save different versions at the same time:
```bash
git pull && dvc pull                        # start from the latest version
python -m pipelines.ingest incremental
dvc add data/raw && dvc repro && dvc push
git add data/raw.dvc dvc.lock && git commit -m "Data update $(date +%F)" && git push
```

**New numbered versions.** We tag `data-v2`, `data-v3` and so on whenever the feedback loop retrains a model. Every model can then point to the data it learned from.

## Rules

- **`data-v1` is frozen.** Module 3's experiments all use it, so their scores are comparable.
- **Always `dvc push` before `git push`.** Otherwise teammates get pointers to data that isn't in S3 yet.
- **Never commit keys or CSV files.** Keys go only in `.dvc/config.local`. If `git status` lists a CSV or `config.local`, stop.
- **MLflow (Module 3)** logs the Git commit, the data tag and `validated_fingerprint` from `data/features/manifest.json` with every run.
- **At the end of the project,** deactivate the key and delete the `weatherly-dvc` user.

## Troubleshooting

| Message | Fix |
|---|---|
| `Unable to locate credentials` / `403 Forbidden` | Run the two `dvc remote modify --local` lines again with the team key (it may have been replaced) |
| `s3 is supported, but requires 'dvc-s3'` | `python -m pip install "dvc[s3]"` |
| `Some files were missing from the cache` after `dvc pull` | Someone ran `git push` without `dvc push`. Ask them to run `dvc push` |
| Data deleted or overwritten by mistake | S3 console → the bucket → "Show versions" → restore the earlier version |
| `dvc.lock` merge conflict | Two people saved data at once. Keep the newer version, then run `dvc repro && dvc push` |
