# Development

## Backend

Python 3.13 is the baseline. The CI image and the production image both use it.

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
PYTHONPATH="$PWD/backend" MODEL_STORAGE="$PWD/models" DATA_DIR="$PWD/data" \
  .venv/bin/uvicorn app.main:app --app-dir backend --reload --port 7860
```

## Frontend

Use Node.js 22 or newer. The lockfile is maintained with npm 10.9.8. The Vite dev server proxies `/api` to port 7860.

```bash
cd frontend
npm ci
npm run dev
```

## Tests and build

Run these from the repository root after installing dependencies. PostgreSQL tests use `TEST_POSTGRES_URL` and skip when it's unset. Only point it at a disposable test database. The suite creates and removes test data.

```bash
PYTHONPATH=backend .venv/bin/python -m pytest -q -rs backend/tests
(cd frontend && npm test && npm run build)
```

After changing permissions, regenerate the [permissions matrix](rbac-matrix.md) and review the diff.

```bash
PYTHONPATH=backend .venv/bin/python scripts/rbac_matrix.py > docs/rbac-matrix.md
git diff -- docs/rbac-matrix.md
```

## Dependency checks

Development CI also checks Python requirements and the frontend dependency tree. To repeat those checks with current advisory data, install `pip-audit` in a separate environment or use its command on your path.

```bash
pip-audit -r backend/requirements.txt
(cd frontend && npm audit --audit-level=high)
```

The public [image workflow](../.github/workflows/image-ghcr.yml) covers the release image. See the [security model](security.md) for the scope of the checks.
