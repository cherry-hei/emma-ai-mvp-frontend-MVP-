# Emma AI

Roster planning for Hong Kong care homes. Next.js serves the manager and staff
interfaces. FastAPI owns the workflows, exports and deterministic checks.
PostgreSQL, authentication and row security use the existing Supabase server.

## Run

Frontend, from the repository root:

```powershell
npm ci
npm run dev:next
```

Backend, from `emma-ai-app`:

```powershell
pip install -r requirements.txt
python -m uvicorn api.main:app --reload
```

Set `NEXT_PUBLIC_API_URL` in the root `.env.local`. Configure the existing server
in `emma-ai-app/.env`: `SUPABASE_URL`, `SUPABASE_ANON_KEY`,
`SUPABASE_SERVICE_ROLE_KEY` and `DATABASE_URL`. Templates list names only; never
commit credentials. There is no need to create a local database.

Frontend: `http://localhost:3001`. API: `http://localhost:8000`.
Swagger: `/docs`. OpenAPI: `/openapi.json`.

## Layout

```text
src/                        Next.js pages, components and API client
emma-ai-app/api/             FastAPI routers and permission checks
emma-ai-app/emma_core/       Models, services, importers and solver
emma-ai-app/supabase/        Database migrations
emma-ai-app/scripts/         Provisioning and deployment checks
emma-ai-app/tests/           Service, API and server tests
```

Keep workflows in services and routers thin. Reuse the existing rule engine;
neither the UI nor a language model should decide compliance. Resolve records
through the caller's facility before using a service client for trusted writes.

## Current work

- Approved leave updates the manual and published roster in one database
  transaction. The original duty, tasks, completion state and task exceptions
  remain available for revocation. Overlapping approvals are rejected.
- Events accept named participants and custom types. Validation checks that
  designated staff cover the full event window.
- Compliance Q&A supports staffing ratios, breach minutes, certificate
  thresholds and roster validation. Missing or ambiguous input needs clarification.
- Bedrock supports configured Grok and Kimi profiles. The backend
  remains responsible for verdicts, eligibility and replacement ranking.
- NAAC workbook export supports an 18-sheet preview based on the original
  28 September to 8 November TAHDuty layout. Weekly grids keep meal, shift and
  task columns separate. The NAAC trial has 92 active tasks. The codes
  `IP`, `巡`, `頌` and `參` remain pending.
- Report previews ignore responses from an old period or signed-in identity.
  Downloads refresh expired sessions, retain draft filenames and reject empty
  or unexpected file responses. Changing the period cancels an active download.

The source changes are not deployed until the normal deployment workflow runs.
Passing synthetic tests does not certify live model access or client UAT.

## NAAC data and exports

The shipped dictionaries are under `emma-ai-app/emma_core/importers/data`.
The duty CSV has 279 rows, including a repeated B12 and the `/` spacer; the
loader yields 277 duty codes. Escort rows yield 18 location codes. Paid AL/SL
hours do not mean that a person is on duty.

Workbooks and employee-specific preferences stay outside git. Personal rules
belong in facility configuration. Do not commit real names, staff lists,
rosters, certificates or leave attachments.

Provisioning uses an existing server and synthetic config:

```powershell
cd emma-ai-app
python scripts/provision_tenant.py scripts/tenants/naac.json --dry-run
python scripts/provision_tenant.py scripts/tenants/naac.json
```

For the full workbook, configure `NAAC_WORKBOOK_TEMPLATE` and
`NAAC_WORKBOOK_MAPPING`. Each accepts a local path or private `s3://` object.
The application's task role needs read access to those objects. To prepare a
private preview template and mapping from the reviewed Chinese originals
(the earlier reviewed English copies are also supported),
run from `emma-ai-app`:

```powershell
python scripts/prepare_naac_workbook.py "path/to/TAHDuty20260928-20261108 new2.xlsx" "path/to/NAAC 更期及工作代號確認表.xlsx" ../docs/naac-m3-original-preview
```

Point the two settings at the generated `tahduty-template.xlsx` and
`tahduty-mapping.json`. The template keeps the source tabs and weekly grid
layout, merged cells and print areas without copying historical roster values,
formulas or notes. The Chinese layout also fills the printed hours summary
from recorded paid minutes. Unknown hours and unavailable meal codes stay blank.
The five unused gender references stay blank. The preview
has room for 44 staff, based on the sample. Keep source and output files out
of git.

The 14 December NAAC sheet confirms 87 active codes and 37 adjacent pairs.
The seven bans apply to consecutive calendar days. The two A130/A230 bans
apply only to WA. AN requires NO then O. The separate MVP supervisor rest
rule still applies after a # duty. Published neighbours supply boundary cells.
Migration 27 accepts the literal WA, WW, PW, UIC, WM and COOK ranks at NAAC.
It does not convert any staff records. N1015 accepts WA and WW. K10 is
600 paid minutes for WA. The WA P2 minimum is four people including E.
Count a P2 worker once, or credit one explicitly marked A230 e post.
The solver keeps assigned tasks with their owners when generating options.

For NAAC, load the reviewed task tab separately after provisioning. Run
`python scripts/import_naac_tasks.py <private.xlsx>` from emma-ai-app to
preview. The importer checks the tab digest and all 123 decisions. It
keeps 92 literal codes, excludes 27 retired codes and leaves IP, 巡, 頌,
參 pending. Lowercase ip and cp remain active. Usage notes are scheduling
guidance, not new qualification grants. No workbook belongs in git.

For an approved release, add `--apply-with-backup <private.json>` to
save the previous dictionary before updating it in one transaction.
Use `--restore <private.json>` with the same workbook to restore the
old rows and deactivate additions. Changes to the dictionary or assigned
tasks require review before rollback. No schema change is needed.

For a different, approved template, inspect it before writing a mapping:

```powershell
python scripts/inspect_naac_template.py path/to/approved.xlsx --output path/to/mapping.json
```

Complete the six weekly sheet mappings, staff rows, date and duty columns,
summary columns, preserved label ranges and metadata cells. The mapping is tied
to the template SHA-256. An incorrect sheet count, unknown duty mapping or
insufficient row capacity fails the export instead of dropping data.

`GET /exports/naac/tahduty.xlsx?period_id=...` downloads the workbook for the
caller's facility. An optional `version_id` must belong to that same period and
facility. Existing single-sheet downloads remain under `/reports/download/`.

## AI

Set `BEDROCK_ENABLED=true`, `BEDROCK_REGION` and `BEDROCK_MODEL_ID` to enable
Bedrock. Use the AWS task role, not credentials stored in the frontend.
`BEDROCK_TIMEOUT_SECONDS` defaults to 30. The deployment workflow accepts
`BEDROCK_TASK_ROLE_ARN`; an example policy lives in
`emma-ai-app/scripts/bedrock_task_policy.example.json`.
Fill in its account and source region placeholders. The policy covers the Grok
or Kimi profile, foundation model and default project, plus profile inspection. Grant
the testing identity access separately from the deployed ECS task role.
Set `AI_SYNTHETIC_FACILITY_IDS` to the comma-separated IDs of tenants whose data
has been confirmed synthetic. An empty list disables external models for every
tenant, even when Bedrock is enabled. Real-data tenants must stay off this list.
The deployment workflow checks this setting before running migrations.

For Kimi K3.1 Pro, set the GitHub Actions variable `BEDROCK_MODEL_ID` to
`global.moonshotai.kimi-k3.1`. Use the same value for `INFERENCE_PROFILE_ID`
and `moonshotai.kimi-k3.1` for the IAM policy's `MODEL_ID`. Grant access before
switching profiles. Verify a synthetic answer's `metrics.model_id` after deploy.
Keep the previous K3 profile (`global.moonshotai.kimi-k3`) available for rollback
until the new model passes the live checks.
Kimi uses InvokeModel with reasoning disabled for these short explanations.
It does not accept the temperature parameter used by the Grok Converse route.

A Hong Kong application can call an overseas Bedrock endpoint. The application's
hosting region does not establish where inference runs. Verify the actual profile
and account rather than assuming `ap-east-1` supports the request:

```powershell
python scripts/verify_bedrock.py --region SUPPORTED_REGION
python scripts/verify_bedrock.py --region SUPPORTED_REGION --invoke
```

For local SSO testing, sign in with `aws sso login --profile PROFILE_NAME` and
add `--profile PROFILE_NAME` to either command. Local model tests do not need a
deployment. If profile inspection is denied, `--invoke` still attempts the model
call and reports that the routing configuration could not be verified.

The second command makes a small synthetic model call. Unknown questions stay
local. Outgoing evidence excludes free text, replaces identifiers with request
aliases and passes through the privacy gate. A timeout or rejected explanation
returns the deterministic answer. `GET /ai/status` shows configuration; it does
not prove that AWS has accepted a live invocation.

Singapore access with a global Kimi profile does not guarantee Hong Kong-only
processing. The existing API is in Singapore and the configured database is in
Seoul. The 31 October scope permits an authorised internal trial outside Hong
Kong after target, access and backup review. External model access remains
limited to the approved synthetic tenants. Aliased staff records can still be
personal data; removing names does not by itself approve external AI processing.

`POST /ai/compliance-qa` accepts `question`, `date`, `roster_version_id`,
`unit_id`, `intent` and `explain`. Setting `explain=false` uses rules only.
The caller needs compliance read access. Answers include evidence, source rule
references and available model request, latency and token metrics. Q&A audit
records do not store raw questions or prompts.
Chinese questions request Traditional Chinese explanations; other questions
request English. The original question stays local in both cases.

## Verify

From `emma-ai-app`:

```powershell
python -m pytest tests/test_ai_acceptance.py tests/test_bedrock_gateway.py tests/test_naac_export.py tests/test_mvp_launch_api.py -q
$env:EMMA_RUN_SERVER_TESTS = '1'
python -m pytest tests/test_m2_server.py -q
python scripts/run_ai_acceptance.py --output ../docs/ai_acceptance.json
```

Server tests use the configured server and roll back their migrations and
invented rows. They do not create another database. Run them when the server is
available; the flag keeps them out of ordinary test runs.

The 13 AI cases verify backend behaviour with synthetic providers. Their report
leaves live model verification and human scoring unset. Test the selected model
and client UI separately before acceptance.

From the repository root:

```powershell
npx tsc --noEmit --incremental false
npm run test:ui
npm run build
```

## Deployment and domain

The API workflow applies migrations and deploys the backend on pushes to `main`.
Its migration command uses `--yes` because CI cannot answer hosted-change prompts;
review and release approval must happen before pushing or invoking the workflow.
Amplify builds the frontend separately. Set its `NEXT_PUBLIC_API_URL` to the
intended API. Add the final manager and Staff App origins to `CORS_ORIGINS`.
Release approval must identify the exact source SHA and target. Review migrations
24 and 25 against a verified backup before running the workflow. Reverting an
ECS image does not undo leave decisions or database changes. If a release fails,
disable external models and restore the previous image; review database recovery
separately rather than automatically reversing accepted staff decisions.
The migration preflight runs with read-only transactions and reports aggregate
counts. Missing schema is skipped only for unapplied migrations; permission,
timeout and drift errors block the release. It does not verify backup freshness.
For private S3 workbook assets, set both NAAC workbook variables and
`ECS_TASK_ROLE_ARN` even when Bedrock is off. The task role needs
`s3:GetObject` on the two exact asset keys. Use version-specific keys and
grant `kms:Decrypt` only if the objects use a customer-managed encryption key.
CI verifies the task role before migrations. Its deployer needs `iam:GetRole`
and `iam:PassRole` on that role. Existing Bedrock deployments can still use
`BEDROCK_TASK_ROLE_ARN` when the general task role setting is empty.

Prepare scoped policies, workflow variables, migration hashes and rollback notes
without changing AWS resources:

```powershell
python emma-ai-app/scripts/prepare_bedrock_release.py --service-arn SERVICE_ARN --runtime-role ROLE_NAME --output docs/release-plan.json
```

Add `--inspect-aws --profile PROFILE_NAME` for current account, service, role and
inference-profile checks. Add `--synthetic-facility-id UUID` only for an approved
synthetic tenant. The plan stays gated until the source commit, backup, runtime
permissions and release have been reviewed; it never provisions or deploys.

```powershell
python scripts/launch_readiness.py --api https://API --manager https://MANAGER --staff https://STAFF
python scripts/configure_domain.py --app-id APP_ID --domain example.org --region AWS_REGION
```

Domain setup previews by default. `--apply` creates the Amplify association;
adding `--godaddy` writes its CNAME records using `GODADDY_API_KEY` and
`GODADDY_API_SECRET` from the environment. Apex-domain routing needs a separate
DNS plan. Check certificate validation and HTTPS after DNS propagation.

Keep account access, deployment approval and client UAT separate from code
completion. Real-data use must follow the agreed hosting arrangement.
