# check_models.py
import os, time
from dotenv import load_dotenv; load_dotenv()
from langchain_google_genai import ChatGoogleGenerativeAI

models = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.7-flash",
          "gemini-3.6-flash", "gemini-3.1-flash-lite"]
for name in models:
    t = time.time()
    try:
        m = ChatGoogleGenerativeAI(model=name, google_api_key=os.getenv("GOOGLE_API_KEY"),
                                   max_retries=0, timeout=30)
        m.invoke("Hey")
        print(f"OK     {name}  ({time.time()-t:.1f}s)")
    except Exception as e:
        print(f"FAIL   {name}  -> {str(e)[:110]}")