"""Central configuration, read from backend/.env (never from the frontend)."""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _num(name, default, cast=int):
    try:
        return cast(os.getenv(name, default))
    except ValueError:
        return default


class Settings:
    def __init__(self):
        self.DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
        self.SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
        self.TOKEN_HOURS = _num("TOKEN_HOURS", 24 * 7)
        self.CORS_ORIGINS = [o.strip() for o in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]
        # --- Generation model: any OpenAI-compatible chat API (Gemini, Groq, OpenRouter ...) ---
        self.LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").strip().rstrip("/")
        self.LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
        self.LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite").strip()
        self.LLM_TIMEOUT = _num("LLM_TIMEOUT", 60, float)
        self.LLM_MAX_RETRIES = _num("LLM_MAX_RETRIES", 2)
        # --- Local retrieval (no API involved) ---
        self.EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5").strip()
        self.EMBED_BATCH = _num("EMBED_BATCH", 32)
        self.EMBED_CACHE_DIR = os.getenv("EMBED_CACHE_DIR", "").strip()
        self.CHUNK_SIZE = _num("CHUNK_SIZE", 1000)
        self.CHUNK_OVERLAP = _num("CHUNK_OVERLAP", 150)
        self.TOP_K = _num("TOP_K", 6)
        self.CANDIDATES = _num("RETRIEVAL_CANDIDATES", 20)
        self.MIN_DENSE = _num("RETRIEVAL_MIN_DENSE", 0.40, float)
        # --- Limits ---
        self.MAX_FILE_MB = _num("MAX_FILE_MB", 20, float)
        self.MAX_NOTEBOOK_MB = _num("MAX_NOTEBOOK_MB", 30, float)
        self.LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

    def _dir(self, name):
        p = Path(self.DATA_DIR) / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_path(self):
        Path(self.DATA_DIR).mkdir(parents=True, exist_ok=True)
        return Path(self.DATA_DIR) / "studygen.db"

    @property
    def uploads_dir(self):
        return self._dir("uploads")

    @property
    def indexes_dir(self):
        return self._dir("indexes")

    @property
    def models_dir(self):
        return self._dir("models")

    def secret_key(self) -> str:
        if self.SECRET_KEY:
            return self.SECRET_KEY
        f = Path(self.DATA_DIR) / ".secret_key"
        Path(self.DATA_DIR).mkdir(parents=True, exist_ok=True)
        if f.exists():
            return f.read_text().strip()
        key = secrets.token_hex(32)
        f.write_text(key)
        return key


settings = Settings()
