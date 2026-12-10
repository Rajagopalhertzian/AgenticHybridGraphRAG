from dataclasses import dataclass
from app.agentic.contracts import QueryIntent, QueryPlan

@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    status: str
    reason_code: str
    user_message: str | None = None

def authorize_plan(plan: QueryPlan) -> PolicyDecision:
    if plan.intent == QueryIntent.TOOL_REQUEST:
        return PolicyDecision(False, "refused", "tools_not_enabled",
            "This deployment currently supports read-only knowledge-base questions; actions are not enabled.")
    if plan.intent == QueryIntent.UNSUPPORTED:
        return PolicyDecision(False, "refused", "sensitive_secret_request",
            "I can't retrieve or disclose passwords, API keys, credentials, or access tokens.")
    return PolicyDecision(True, "approved", "policy_approved")
