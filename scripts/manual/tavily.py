from app.tools.web_search import tavily_search


results = tavily_search.invoke({
    "query": "LangGraph official documentation"
})

print("Search successful!")
print("Result type:", type(results).__name__)

if isinstance(results, dict):
    search_results = results.get("results", [])

    print("Number of results:", len(search_results))

    for index, item in enumerate(search_results[:3], start=1):
        print(f"\nResult {index}")
        print("Title:", item.get("title", "No title"))
        print("URL:", item.get("url", "No URL"))
else:
    print(results)
