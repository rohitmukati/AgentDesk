from app.agents.research_tool import run_research_task


TOPIC = (
    "Research the official LangGraph documentation. "
    "Explain StateGraph to a beginner with a simple example "
    "and include source URLs."
)

result = run_research_task(
    topic=TOPIC,
    research_query=TOPIC,
    config={"recursion_limit": 50},
)


print("\n===== MULTI-AGENT RESEARCH TEST =====\n")

print("Selected route:", result.get("route"))
print("Research attempts:", result.get("research_attempts"))
print("Reviewer approved:", result.get("review_approved"))
print("Review summary:", result.get("review_summary"))

print("\n===== FINAL RESPONSE =====\n")
print(result.get("final_response", "No final response was generated."))
