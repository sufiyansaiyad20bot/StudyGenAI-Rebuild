"""Downloads the local embedding model once (run by setup.bat). Safe to re-run."""
import sys

from app.config import settings
from app.embeddings import embedder

print(f"Downloading/loading the local embedding model '{settings.EMBED_MODEL}' (about 130 MB the first time)...")
embedder.load()
if embedder.available():
    print("Local embedding model is ready.")
else:
    print("WARNING: could not load the model:", embedder.error)
    print("The app still works with keyword search; re-run this when you are online.")
    sys.exit(1)
