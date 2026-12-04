from langgraph.graph import END, START, StateGraph

from app.agents.research.nodes import final_research_report_node
from app.agents.research.reviewer import research_reviewer_node
from app.agents.research.state import ResearchState


def _build_specialist_agent(name, node):
    builder = StateGraph(ResearchState)
    builder.add_node(name, node)
    builder.add_edge(START, name)
    builder.add_edge(name, END)
    return builder.compile()


# The Deep Agent (lead + parallel researchers) gathers the evidence; these two specialists then turn it into the report.
research_report_writer_agent = _build_specialist_agent("write_report", final_research_report_node)
research_reviewer_agent = _build_specialist_agent("review_report", research_reviewer_node)
