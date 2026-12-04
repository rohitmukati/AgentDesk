import os, time
from dotenv import load_dotenv
load_dotenv()

print("=== API Keys ===")
gemini = os.getenv("GEMINI_API_KEY", "NOT SET")
groq   = os.getenv("GROQ_API_KEY",   "NOT SET")
print(f"GEMINI : {gemini[:20]}..." if gemini != "NOT SET" else "GEMINI : NOT SET")
print(f"GROQ   : {groq[:20]}..."   if groq   != "NOT SET" else "GROQ   : NOT SET")

print("\n=== Testing Gemini ===")
try:
    import google.generativeai as genai
    genai.configure(api_key=gemini)
    model = genai.GenerativeModel("gemini-3.8-flash")
    start = time.time()
    response = model.generate_content("say hello in one word")
    print(f"SUCCESS in {time.time()-start:.1f}s: {response.text}")
except Exception as e:
    print(f"FAILED: {e}")

print("\n=== Testing Groq ===")
try:
    from groq import Groq
    client = Groq(api_key=groq)
    start = time.time()
    chat = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": "say hello in one word"}]
    )
    print(f"SUCCESS in {time.time()-start:.1f}s: {chat.choices[0].message.content}")
except Exception as e:
    print(f"FAILED: {e}")