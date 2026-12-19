# Claims intake agent results (Lesson 3)

Model: us.anthropic.claude-sonnet-4-6 (temperature 0). Prompt: intake-v2. Retrieval: Bedrock KB, pre-filtered.

| Split | Cases | Passed | Notes |
|---|---|---|---|
| Dev, intake-v1 | 23 | 22 | DEV-21 escalated: guardrail blocked "a reviewer should make the final decision" |
| Dev, intake-v2 | 23 | **23** | guardrail matches decision statements; retry feedback quotes the phrase |
| Held-out, intake-v2 | 7 | **7** | run once after freeze; 95% CI about 59-100% |

Per-check (dev v2): action 23/23, version 19/19, required citations 19/19, wrong-version citations 0,
missing documents 19/19, flags 21/21, direction 19/19.

Latency per case: p50 about 5.0 s (retrieval ~2.5 s sequential, model ~5 s). Cost about $0.015 per case.

Proven behaviours: replayed request returns the same task without a second model call (1 task);
out-of-scope caller gets no case data and the model is never called; missing or ambiguous service dates
escalate before the model is called.
