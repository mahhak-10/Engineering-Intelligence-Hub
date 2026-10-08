import os
from dotenv import load_dotenv
from supabase import create_client

load_dotenv()

url = os.getenv("SUPABASE_URL")
key = os.getenv("SUPABASE_KEY")

if not url or not key:
    raise ValueError("SUPABASE_URL or SUPABASE_KEY is missing")

supabase = create_client(url, key)

response = supabase.table("documents").select("id").limit(1).execute()

print("Supabase connection successful!")
print("Response:", response.data)