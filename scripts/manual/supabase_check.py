"""Quick check: is Supabase connected and are the tables there?"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from supabase import create_client

from app.core.config import SUPABASE_SERVICE_ROLE_KEY, SUPABASE_URL


def main() -> None:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        sys.exit("X .env mein SUPABASE_URL ya SUPABASE_SERVICE_ROLE_KEY missing hai.")
    if not SUPABASE_URL.startswith("https://") or SUPABASE_URL.rstrip("/").endswith("/rest/v1"):
        sys.exit("X SUPABASE_URL aisa hona chahiye: https://xxxx.supabase.co (bina /rest/v1)")
    key = SUPABASE_SERVICE_ROLE_KEY
    if not (key.startswith("eyJ") or key.startswith("sb_secret_")) or len(key) < 40:
        sys.exit("X Key galat lag rahi hai (label paste hua hoga). Asli key eyJ... ya sb_secret_... se shuru hoti hai.")

    client = create_client(SUPABASE_URL, key)
    for table in ("conversations", "messages"):
        result = client.table(table).select("*", count="exact").limit(1).execute()
        print(f"OK table '{table}' mil gayi, rows: {result.count}")
    print("Supabase connection sahi hai!")


if __name__ == "__main__":
    main()