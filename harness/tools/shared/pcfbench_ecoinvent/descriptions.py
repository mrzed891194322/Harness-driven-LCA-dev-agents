"""Tool descriptions mirrored from upstream pcfbench.tools.ecoinvent_tools."""

SEARCH_DESCRIPTION = (
    "Search the PCFBench ecoinvent picklist for candidate activities. "
    "Submit one or more keyword queries (substring match on "
    "reference_product_name) and/or vector queries (semantic search) at once. "
    "The keyword default is 25; omitting the limit and passing 25 are the same. "
    "If the query states waste, virgin/primary, or recycled/secondary intent, "
    "matching rows are ordered with that intent first. Recycled rows are not "
    "dropped or penalised when the query does not ask for virgin. Equal intent "
    "keeps file order. When name hits are fewer than the limit, rows whose "
    "product_information contains the query are appended, deduplicated by "
    "activity id, under the same cap. Vector credentials and ranking are "
    "unchanged. Multi-word keyword queries that still leave room under the "
    "cap are topped up with rows whose name contains every query word in any "
    "order. Several keyword_queries in one call act as separate retrieval "
    "routes (e.g. the literal term, a named alternative, the material family "
    "or generic function) and are merged without duplicates. Internal memory "
    "ensures duplicate queries and previously-surfaced results are not "
    "returned again. search_results lists the new reference-product names; "
    "candidates repeats each one with a short product_information excerpt and "
    "matched_by route keys (kw<i>:name|info|name_tokens, vec<j>; see routes). "
    "The excerpt is for screening only; use inspect_ecoinvent for the full "
    "product description before deciding."
)

INSPECT_DESCRIPTION = (
    "Inspect specific ecoinvent activities in detail. Returns the "
    "activity name and product information for each requested "
    "activity. Use after search_ecoinvent to compare candidates."
)
