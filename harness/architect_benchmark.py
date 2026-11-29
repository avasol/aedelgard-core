def validate_mission_contract(contract: dict) -> dict:
    errors = []
    if not contract.get("goal", "").strip():
        errors.append("goal is empty")
    if not contract.get("decision", {}).get("authority_note", "").strip():
        errors.append("decision.authority_note is empty")
    if not contract.get("agreement", {}).get("outcome", "").strip():
        errors.append("agreement.outcome is empty")
    cap = contract.get("agreement", {}).get("spending_limit", {}).get("cap", 0)
    if cap <= 0:
        errors.append("spending_limit.cap must be > 0")
    for check in contract.get("agreement", {}).get("completion_checks", []):
        if check.get("passed") and not check.get("artifact_ref", "").strip():
            errors.append(f"completion_check {check.get('id')} passed but artifact_ref is empty")
    return {"valid": len(errors) == 0, "errors": errors}


def compare_architect_runs(single_agent: dict, architect: dict) -> dict:
    winner = "architect" if architect["usd"] <= single_agent["usd"] else "single_agent"
    return {
        "winner": winner,
        "usd_saved": round(single_agent["usd"] - architect["usd"], 4),
        "tokens_saved": single_agent["tokens"] - architect["tokens"],
        "repairs_delta": architect["repairs"] - single_agent["repairs"],
        "latency_saved_sec": single_agent["latency_sec"] - architect["latency_sec"],
    }