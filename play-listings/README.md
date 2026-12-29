# Publish ConnectBot listing text

[The reusable workflow](../.github/workflows/play-listings.yml) manages the main
Google Play listing for `org.connectbot`. Its caller lives in
`connectbot/assets/.github/workflows/play-listings.yml`. Keep the caller pinned
to a reviewed, full commit SHA. GitHub's [same-commit action
reference](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idstepsuses)
loads the helper from that revision of `connectbot/actions`.

| Event in assets | Result |
| --- | --- |
| Listing pull request | Validate files offline, without cloud credentials |
| Listing push to master | Compare Git with Play and discard the temporary edit |
| Manual run on master | Preview by default. Selecting **publish** also requests approval when changes exist |

Until both repository variables are configured, pushes only validate files.
Each preview compares **all managed locales**. A directory under
`google-play/listings/` must use its Play language code and contain UTF-8
`title.txt` (30 characters), `short-description.txt` (80) and
`full-description.txt` (4,000). One final newline is ignored. Keep `en-US`.
Removing a directory leaves that locale in Play. The workflow patches changed
text fields, creates new localizations and leaves videos, screenshots,
graphics, release notes and tracks alone.

## 1. Set up GitHub

In **connectbot/assets** settings, create the **play-listings** environment.
Add required reviewers, restrict deployments to the `master` branch and disable
administrator bypass. Enable prevention of self-review if another maintainer
will approve. The workflow checks for a required reviewer rule before publishing.
Protect master and require review of changes to the workflow pin.

Use a dedicated Google service account for this integration. Both preview and
publish use it, since reading listings requires opening a Play edit. The preview
job can obtain a write-capable token. The Google trust condition below restricts
it to the reviewed reusable workflow and caller. Keep previews public-safe.
Job summaries in this public repo include the old and new listing text.

## 2. Configure Google Cloud

Use a Google Cloud project you administer. Run these Bash commands from the
**assets** checkout with the caller present, using an authenticated gcloud CLI.
Set the project ID and confirm the printed SHA matches the reviewed workflow.
This creates a dedicated identity pool. Keep other providers out of this pool.

```bash
set -euo pipefail
PROJECT_ID=your-project-id
NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
SHA=$(sed -n 's|.*connectbot/actions/.github/workflows/play-listings.yml@\([0-9a-f]\{40\}\).*|\1|p' .github/workflows/play-listings.yml | sort -u)
[[ "$SHA" =~ ^[a-f0-9]{40}$ ]]
echo "$SHA"
POOL=play-listings
PROVIDER=github-assets
ACCOUNT="play-listings@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud services enable --project="$PROJECT_ID" androidpublisher.googleapis.com \
  iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com
gcloud iam service-accounts create play-listings --project="$PROJECT_ID" \
  --display-name="ConnectBot Play listing text"
gcloud iam workload-identity-pools create "$POOL" --project="$PROJECT_ID" \
  --location=global --display-name="Play listings"
```

Constrain GitHub OIDC by the numeric organization and repository IDs, branch,
event, caller path and exact reusable workflow. The service account needs no
project-wide IAM role or downloadable key.

```bash
condition="assertion.repository_owner_id == '5605419' &&
  assertion.repository_id == '33647103' &&
  assertion.ref == 'refs/heads/master' &&
  assertion.event_name in ['push', 'workflow_dispatch'] &&
  assertion.workflow_ref == 'connectbot/assets/.github/workflows/play-listings.yml@refs/heads/master' &&
  assertion.job_workflow_ref == 'connectbot/actions/.github/workflows/play-listings.yml@${SHA}' &&
  assertion.job_workflow_sha == '${SHA}'"

gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" \
  --project="$PROJECT_ID" --location=global --workload-identity-pool="$POOL" \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
  --attribute-condition="$condition"
POOL_PATH="projects/${NUMBER}/locations/global/workloadIdentityPools/${POOL}"
gcloud iam service-accounts add-iam-policy-binding "$ACCOUNT" --project="$PROJECT_ID" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/${POOL_PATH}/attribute.repository_id/33647103"
echo "PLAY_LISTINGS_PROVIDER=${POOL_PATH}/providers/${PROVIDER}"
echo "PLAY_LISTINGS_SERVICE_ACCOUNT=${ACCOUNT}"
```

Keep the shell variables for step 4. Allow several minutes for IAM propagation.
See [Google's deployment pipeline guide](https://cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines)
and [GitHub OIDC claims](https://docs.github.com/en/actions/reference/security/oidc).

## 3. Configure Play Console

In **Users and permissions**, invite the service account email printed above.
Under **App permissions**, add only ConnectBot (`org.connectbot`). Grant
**View app information (read-only)** and **Manage store presence** for this app.
Save and send the invitation. Leave account-wide, financial, testing and
production release access disabled. Google bundles pricing and distribution
controls with [Manage store presence](https://support.google.com/googleplay/android-developer/answer/9844686).
Keep this account separate from the app release account.
See [Google Play Developer API setup](https://developers.google.com/android-publisher/getting_started).

## 4. Enable previews and publish

In **connectbot/assets → Settings → Secrets and variables → Actions → Variables**,
set the two repository variables printed above. Alternatively, run these commands
with the authenticated GitHub CLI.

```bash
gh variable set PLAY_LISTINGS_PROVIDER --repo connectbot/assets --body "${POOL_PATH}/providers/${PROVIDER}"
gh variable set PLAY_LISTINGS_SERVICE_ACCOUNT --repo connectbot/assets --body "$ACCOUNT"
```

1. After the caller reaches master, open **Actions → Google Play listings → Run
   workflow**. Choose master and leave **publish** unchecked. Inspect the job
   summary, especially any Play Console edits missing from Git.
2. Coordinate with app release maintainers. Check **Publishing overview** for
   pending changes. Avoid publishing during a release or another Console edit.
   GitHub concurrency is scoped to assets. A [Play edit](https://developers.google.com/android-publisher/edits)
   committed elsewhere can invalidate this edit, and vice versa.
3. Start a new manual run with **publish** checked. Review that run's preview
   before approving the environment. If there are no changes, approval is skipped.
4. The job checks master and the proposed changes again, validates one edit,
   then [commits it](https://developers.google.com/android-publisher/api-ref/rest/v3/edits/commit)
   with `ERROR_IF_IN_REVIEW`. It stops if a review is underway. Check Publishing
   overview for review or managed publishing steps. Approval can submit changes
   to Google. It does not guarantee immediate visibility.

If a run fails or times out, check Play Console before starting a fresh preview.
No automatic commit retry is attempted. To undo text, revert it in assets and
repeat the review process.

## Updating the reusable workflow

When changing the SHA, rerun the shell assignments for the new pin, including
`condition`, and update the provider before the next preview. Keep the existing
pool and account.

```bash
gcloud iam workload-identity-pools providers update-oidc "$PROVIDER" \
  --project="$PROJECT_ID" --location=global --workload-identity-pool="$POOL" \
  --attribute-condition="$condition"
```

## Local checks

From assets, run `python3 -I ../actions/play-listings/listings.py validate`
with a sibling actions checkout at the pinned revision. From actions, run
`python3 -m unittest tests.test_play_listings` and
`actionlint .github/workflows/play-listings.yml`.
