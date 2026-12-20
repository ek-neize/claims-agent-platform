# Trace evidence: deployed intake agent, C-1048 (trace 6b27091b3d3d902d28ec0e8e720ab28f)

| Span | ms | Step |
|---|---|---|
| POST /invocations | 7535 | AgentCore Runtime request |
| invoke_agent LangGraph | 7245 | six-step workflow |
| POST (Gateway get_case) | 1353 | load_case (includes cold start) |
| POST (Gateway get_review_task) | 200 | replay check |
| POST (Gateway list_case_documents) | 117 | documents |
| Bedrock Agent Runtime.Retrieve x3 | 409 / 280 / 236 | pre-filtered KB retrieval |
| chat us.anthropic.claude-sonnet-4-6 | 4373 | structured draft |
| POST (Gateway create_review_task) | 159 | human review task |

Model time is ~58% of the request; retrieval ~12%.
