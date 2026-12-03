# ORBIT demo deployment

This config targets a small free demo, not a production-grade service. Free instances can sleep, have limited resources, and may not provide durable files or backups. Do not upload sensitive or regulated documents.

## Providers

1. **Database:** Create a Neon PostgreSQL database and enable pgvector:

   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```

   Copy its pooled PostgreSQL connection string for `DATABASE_URL`; the backend automatically selects the installed psycopg 3 driver for standard `postgresql://` URLs.
2. **API:** In Render, create a Blueprint from this repository and select `render.yaml`. The `.python-version` file pins the runtime to Python 3.11 for the pinned dependencies. Set `DATABASE_URL` and `CORS_ORIGINS` when prompted. Render generates `JWT_SECRET`. The blueprint runs Alembic then starts Uvicorn; the free instance may sleep. Redis and AI credentials are optional for startup; without Redis the app uses its process-local cache, and AI planning/RAG calls need a valid provider key set later as `AI_API_KEY`.
3. **Frontend:** Import the frontend repository into Netlify. The checked-in `netlify.toml` configures `npm run build`, publishes `dist`, and routes SPA paths to `index.html`. Set `VITE_API_URL` to `https://<render-service>.onrender.com/api` in the Netlify site environment variables.
4. Once Netlify gives the frontend URL, set Render's `CORS_ORIGINS` to that exact origin and redeploy the API.
5. In Render, use `https://<render-service>.onrender.com/api/health` to check API health.

Use an embedding model that returns exactly 1536 dimensions. Do not set `AI_EMBEDDING_MODEL=local-hash-128` in production. AI planning and RAG require a compatible `AI_API_KEY`; provider calls send requirements text to the configured AI provider, and may incur costs. Check provider privacy and billing terms before use.

## First Admin

After the database migrations have run, create the initial Admin from a trusted terminal connected to the same database. If the `NSP` sample workspace is missing, this command creates the starter workspace and sample sprint records. Do not run `python -m app.seed` in production.

PowerShell:

```powershell
$env:APP_ENV = "production"
$env:DATABASE_URL = "<Neon PostgreSQL connection string>"
python -m app.create_admin
```

The command prompts for a password. Do not put credentials in source control or chat.

## Data limits and safety

The planner stores original Word documents on the app's local filesystem. Render's free filesystem is ephemeral, so uploaded originals can be lost when the service restarts or redeploys. The database keeps indexed text and vectors, but the original document file is not durable. For real use, add private object storage, database backups and restore tests, login rate limiting, and project/tenant-level authorization. Current roles are global; this is not multi-tenant isolation.

If revision `0007_pgvector_embeddings` was applied by an earlier migration file, editing it does not rerun it. Inspect the database and create a new corrective migration if needed; do not edit the live Alembic version by hand.
