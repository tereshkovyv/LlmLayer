import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
ROOT = Path(__file__).resolve().parent
API_KEY = os.getenv("ROUTERAI_API_KEY", "")
BASE_URL = os.getenv("LLM_BASE_URL", "https://routerai.ru/api/v1")
MODEL = os.getenv("LLM_MODEL", "")
MAX_DOCUMENT_CHARS = 3_000_000
MAX_PARAGRAPH_CHARS = 12_000
MAX_OUTPUT_TOKENS = 8192
RESULTS_DIR = ROOT / "results"
DATABASE_PATH = ROOT / "data" / "documents.sqlite3"

