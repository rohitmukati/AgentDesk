from langchain_core.messages import HumanMessage

from app.agents.research.graph import research_graph
from app.agents.research.nodes import _content_to_text


result = research_graph.invoke(
    {
        "messages": [
            HumanMessage(
                content=(
                    "Research the official LangGraph documentation. "
                    "Explain what StateGraph is in beginner-friendly "
                    "language and include useful source URLs."
                )
            )
        ]
    },
    config={"recursion_limit": 25},
)


final_message = result["messages"][-1]


print("\n===== RESEARCH REPORT =====\n")
print(_content_to_text(final_message.content) or "[ERROR] Final message was empty.")
