import os
os.environ.setdefault("GOOGLE_API_KEY", "fake-key")
os.environ.setdefault("TAVILY_API_KEY", "fake-key")
os.environ.setdefault("GROQ_API_KEY", "fake-key")

from app.agents.guardrails_config import input_guard, output_guard
from guardrails.errors import ValidationError

# ── Input Guard Tests ─────────────────────────────────────────
print("=== INPUT GUARD ===\n")

input_tests = [
    "",
    "hi",
    "What is LangGraph?",
]

for query in input_tests:
    print(f"Query: '{query}'")
    try:
        input_guard.validate(query)
        print("  Result: Passed ✅ — will go to LLM\n")
    except ValidationError as e:
        print(f"  Result: BLOCKED ❌ — {e}\n")

# ── Output Guard Tests ────────────────────────────────────────
print("=== OUTPUT GUARD ===\n")

output_tests = [
    "",                                          # empty response
    "Yes.",                                      # too short
    "LangGraph is a library for building stateful, multi-actor applications with LLMs.",  # valid ✅
]

for response in output_tests:
    print(f"Response: '{response[:50]}...' " if len(response) > 50 else f"Response: '{response}'")
    try:
        output_guard.validate(response)
        print("  Result: Passed ✅ — will send to user\n")
    except ValidationError as e:
        print(f"  Result: BLOCKED ❌ — {e}\n")