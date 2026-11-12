"""Tool descriptions mirrored from upstream pcfbench.tools.ecoinvent_tools."""

SEARCH_DESCRIPTION = (
    "Search the PCFBench ecoinvent picklist for candidate activities. "
    "Submit one or more keyword queries (substring match on activity "
    "name) and/or vector queries (semantic search) at once. Internal "
    "memory ensures duplicate queries and previously-surfaced results "
    "are not returned again. Results are ecoinvent activity names "
    "only; use inspect_ecoinvent for the product description."
)

INSPECT_DESCRIPTION = (
    "Inspect specific ecoinvent activities in detail. Returns the "
    "activity name and product information for each requested "
    "activity. Use after search_ecoinvent to compare candidates."
)
