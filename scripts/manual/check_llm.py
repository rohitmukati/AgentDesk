# check_llm.py
import os, time
from dotenv import load_dotenv; load_dotenv()
from langchain_google_genai import ChatGoogleGenerativeAI

m = ChatGoogleGenerativeAI(
    model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
    google_api_key=os.getenv("GOOGLE_API_KEY"),
    max_retries=0, timeout=20,
)
t = time.time()
print(m.invoke("Hey").content)
print("ok", round(time.time() - t, 1), "s")