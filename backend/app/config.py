"""Settings, read from environment variables (see .env.example)."""
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{REPO_ROOT / 'backend' / 'energyads.db'}")
# The built React app (cd frontend && npm run build).
FRONTEND_DIR = Path(os.getenv("FRONTEND_DIR", REPO_ROOT / "frontend" / "dist"))
DATA_DIR = Path(os.getenv("DATA_DIR", REPO_ROOT / "data"))

# Comma-separated origins allowed to call the API from another address, e.g.
# "http://localhost:5173,https://map.example.se". Empty = same-origin only (default).
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]

# Bearer token for write endpoints (POST /api/listings, PATCH .../verification).
# Empty = writes disabled. Generate one with: openssl rand -hex 24
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
