# check_groq.py
import os, time
from dotenv import load_dotenv; load_dotenv()
from langchain_groq import ChatGroq

m = ChatGroq(model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
             api_key=os.getenv("GROQ_API_KEY"), timeout=20)
t = time.time()
print(m.invoke("Hey").content)
print("ok", round(time.time() - t, 1), "s")