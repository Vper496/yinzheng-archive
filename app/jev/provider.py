"""Provider configuration and explicit Choice adapter for Aliyun routing."""

from __future__ import annotations

import copy
import json
import math
import os
import re
from typing import Any


def route_settings() -> dict[str, str]:
    provider = os.environ.get("DECISION_PROVIDER", "openrouter")
    if provider == "openrouter":
        return {
            "provider": provider,
            "url": "https://openrouter.ai/api/alpha/decisions",
            "model": os.environ.get("JEV_MODEL", "typesafe/jev-1.13"),
            "key_env": "OPENROUTER_API_KEY",
        }
    if provider != "aliyun":
        raise ValueError("Unsupported decision provider")
    workspace = os.environ.get("ALIYUN_DECISION_WORKSPACE_ID", "")
    if not re.fullmatch(r"ws-[A-Za-z0-9]+", workspace):
        raise ValueError("Aliyun decision workspace is missing or invalid")
    return {
        "provider": provider,
        "url": f"https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone",
        "model": "decision-model-preview",
        "key_env": "ALIYUN_DECISION_API_KEY",
    }


def prepare_request(body: dict[str, Any], provider: str) -> tuple[dict, set[str]]:
    if provider != "aliyun":
        return body, set()
    prepared = copy.deepcopy(body)
    adapted: set[str] = set()
    state = prepared.get("state", {})
    for qid, question in prepared.get("questions", {}).items():
        if question.get("type") != "noul":
            continue
        criteria = question.get("criteria", {})
        if set(criteria) != {"true", "false"}:
            raise ValueError("Routing Noul requires explicit true and false criteria")
        instruction = question.get("instructions", "")
        if isinstance(state, dict):
            case = next((c for c in state.get("cases", []) if c.get("id") == qid), None)
            match = re.search(r"focuses\[(\d+)\]\.condition", instruction)
            anchor = re.search(r"anchors\[(\d+)\]\.content", instruction)
            if case is not None and "passage" in case and "condition" in case:
                instruction = (
                    "Does this passage: "
                    + json.dumps(case["passage"], ensure_ascii=False)
                    + " directly address this condition: "
                    + json.dumps(case["condition"], ensure_ascii=False)
                    + "? Denial, correction, exception and explanation are relevant."
                )
            elif match:
                condition = state["focuses"][int(match[1])]["condition"]
                instruction = (
                    "Does passage.content address this specific condition: "
                    + json.dumps(condition, ensure_ascii=False)
                    + "? Support, denial, correction, exception and explanation all count. "
                    "Decide relevance, not truth or evidence sufficiency."
                )
            elif anchor:
                content = state["anchors"][int(anchor[1])]["content"]
                instruction = instruction.replace(
                    anchor.group(),
                    "this anchor content: " + json.dumps(content, ensure_ascii=False),
                )
        question.update(
            type="choice",
            instructions=instruction,
            criteria={"related": criteria["true"], "unrelated": criteria["false"]},
        )
        adapted.add(qid)
    if adapted and len(adapted) == len(prepared["questions"]) and isinstance(state, dict):
        if "passage" in state:
            # Conditions/anchors are now explicit in each question; do not leave
            # a second ambiguous list of targets in the shared state.
            prepared["state"] = {"passage": state["passage"]}
        elif "cases" in state:
            prepared["state"] = "Each question contains its own passage and target condition."
    return prepared, adapted


def restore_answers(payload: Any, adapted: set[str]) -> Any:
    if not adapted:
        return payload
    if not isinstance(payload, dict) or not isinstance(payload.get("answers"), dict):
        raise ValueError("Decision response requires answers")
    result = copy.deepcopy(payload)
    for qid in adapted:
        answer = result["answers"].get(qid)
        if not isinstance(answer, dict):
            raise ValueError("Decision response is missing an adapted answer")
        probabilities = answer.get("probabilities")
        if not isinstance(probabilities, dict) or set(probabilities) != {"related", "unrelated"}:
            raise ValueError("Decision response requires both Choice probabilities")
        values = [probabilities["related"], probabilities["unrelated"], answer.get("confidence")]
        if any(
            isinstance(v, bool)
            or not isinstance(v, (int, float))
            or not math.isfinite(v)
            or not 0 <= v <= 1
            for v in values
        ):
            raise ValueError("Decision response has invalid probabilities or confidence")
        if abs(values[0] + values[1] - 1) > 0.01:
            raise ValueError("Decision probabilities do not sum to one")
        if answer.get("choice") not in probabilities:
            raise ValueError("Decision response has an invalid Choice")
        result["answers"][qid] = {
            "type": "noul",
            "noul": probabilities["related"],
            "decision_choice": answer["choice"],
            "decision_confidence": answer["confidence"],
            "decision_probabilities": probabilities,
            "adapter": "aliyun-explicit-choice-v1",
        }
    return result
