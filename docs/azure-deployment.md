# Azure deployment

The live API runs on **Azure Container Apps**, using an **Azure for Students** subscription with
no credit card.

```
GitHub push ──► CI (tests on Linux/macOS/Windows) ──► ghcr.io/kaavya0608/email-triage:<sha>
                                                              │
                                                              ▼
            Azure Container App  email-triage-api  (East Asia, scales 0–1)
               │                         │
               ▼                         ▼
   PostgreSQL Flexible Server     Azure OpenAI  gpt-4.1-mini
   pgtriage-east-iv8uw (B1ms)     aoai-triage-iv8uw (Korea Central)
```

| Resource | Name | Region | Notes |
|---|---|---|---|
| Resource group | `rg-email-triage` | Central India | Holds everything. Delete it to remove it all |
| Azure OpenAI | `aoai-triage-iv8uw` | Korea Central | Deployment `gpt-4.1-mini`, GlobalStandard, 20K tokens/min |
| PostgreSQL | `pgtriage-east-iv8uw` | East Asia | v16, Burstable B1ms, 32 GB, database `triage` |
| Container Apps env | `cae-email-triage` | East Asia | Express environment |
| Container App | `email-triage-api` | East Asia | 0.5 vCPU / 1 GiB, min 0 / max 1 replicas |
| Budget | `email-triage-20usd` | Subscription | Emails at 50% and 100% of $20/month, and on a forecast over 100% |

**Why these regions:** this student subscription may only create resources in five regions.
B1ms Postgres was blocked in Central India and Korea Central.

## Configuration

These are environment variables on the Container App. The ones marked secret are stored as
Container App secrets.

| Variable | Value |
|---|---|
| `APP_ENV` | `prod` (the app refuses to start with the default JWT secret) |
| `DATABASE_URL` | secret: `postgresql+asyncpg://…@pgtriage-east-iv8uw.postgres.database.azure.com:5432/triage?ssl=require` |
| `JWT_SECRET` | secret |
| `LLM_PROVIDER` | `azure_openai` |
| `AZURE_OPENAI_ENDPOINT` | `https://aoai-triage-iv8uw.openai.azure.com/` |
| `AZURE_OPENAI_API_KEY` | secret |
| `AZURE_OPENAI_DEPLOYMENT` | `gpt-4.1-mini` |
| `GOOGLE_TOKEN_JSON` | secret: the contents of `secrets/token.json` |
| `TIMEZONE` | `Asia/Kolkata` |

Local copies of the generated values (the database password, JWT secret and owner login) are in
`secrets/azure.env`, which is git-ignored.

Migrations run automatically when the container starts (`RUN_MIGRATIONS=1`).

## Everyday operations

Install the Azure CLI and run `az login` before using any of these.

**Deploy the latest code.** Push to `main` and wait for CI to go green, then run:

```bash
az containerapp update -g rg-email-triage -n email-triage-api \
  --image ghcr.io/kaavya0608/email-triage:<commit-sha>
```

Use the full commit SHA. A new tag makes Azure pull the new image, whereas `:latest` would not.

**The Gmail token expired.** While the Google app is in testing mode this happens about every
7 days, and the API starts returning 503 "Google unavailable". To fix it:

```bash
uv run python -m app.integrations.google_auth   # sign in again locally
uv run python deploy/update_google_token.py     # upload the token and restart the app
```

**Save credit when you're not using it.** The database is the main cost, about $15–20 a month.

```bash
az postgres flexible-server stop  -g rg-email-triage -n pgtriage-east-iv8uw
az postgres flexible-server start -g rg-email-triage -n pgtriage-east-iv8uw
```

Azure starts a stopped server again automatically after 7 days.

**Logs:**

```bash
az containerapp logs show -g rg-email-triage -n email-triage-api --tail 100
```

**Delete everything.** This cannot be undone.

```bash
az group delete -n rg-email-triage
```

## How it was created

These are the main commands, for reference.

```bash
az provider register -n Microsoft.App / Microsoft.CognitiveServices / Microsoft.DBforPostgreSQL / Microsoft.OperationalInsights

az group create -n rg-email-triage -l centralindia

az cognitiveservices account create -n aoai-triage-iv8uw -g rg-email-triage -l koreacentral \
  --kind OpenAI --sku S0 --custom-domain aoai-triage-iv8uw
az cognitiveservices account deployment create -n aoai-triage-iv8uw -g rg-email-triage \
  --deployment-name gpt-4.1-mini --model-name gpt-4.1-mini --model-version 2025-04-14 \
  --model-format OpenAI --sku-name GlobalStandard --sku-capacity 20

az postgres flexible-server create -g rg-email-triage -n pgtriage-east-iv8uw -l eastasia \
  --tier Burstable --sku-name Standard_B1ms --storage-size 32 --version 16 \
  --admin-user triageadmin --admin-password <generated> --public-access 0.0.0.0
az postgres flexible-server db create -g rg-email-triage --server-name pgtriage-east-iv8uw --name triage

az containerapp env create -g rg-email-triage -n cae-email-triage -l eastasia
# The Container App was created with `az rest --method put` and a JSON spec, so secret
# values never appeared on a command line. Express environments don't support secret
# volumes, which is why the Google token is passed as the GOOGLE_TOKEN_JSON env secret.
```

`--public-access 0.0.0.0` lets in only traffic from inside Azure. A temporary firewall rule for
the laptop was added to run the first migration and then removed.

## Known limitations

- **Cold start:** the app scales to zero, so the first request after a quiet period takes about
  10–20 seconds.
- **Gmail token expiry:** the token expires about every 7 days until the Google OAuth app is
  published.
- **Batch processing:** `/emails/process-pending` runs as a FastAPI background task, which is
  fine for one user. A larger setup would use a queue and a worker.
