"""Shared test doubles for the agent tests: stand-in guardrails and a good report."""

from __future__ import annotations

import re
import zlib

from netops.agent.answer import RootCause, TriageReport
from netops.agent.graph import Guardrails
from netops.agent.guardrails import GuardrailViolation
from netops.agent.llm import Message


def _budget(made, elapsed, *, max_tool_calls, timeout_s):
    return f"{made} of {max_tool_calls} tool calls used" if made >= max_tool_calls else None


def _validate(name, args):
    if name == "forbidden_tool":
        raise GuardrailViolation(f"unknown tool {name}")
    return args


STAND_IN = Guardrails(
    budget_exhausted=_budget,
    validate_tool_args=_validate,
    require_approval=lambda name, approved: None,
    find_ungrounded_ids=lambda report, outputs: [i for i in report.root_alarm_ids
                                                 if not any(i in o for o in outputs)],
)

GOOD_REPORT = TriageReport(
    root_causes=[RootCause(entity_type="link", entity_id="L2", fault_type="fibre_cut", confidence=0.9)],
    root_alarm_ids=["ALM3"], symptom_alarm_ids=["ALM4", "ALM5"], impacted_services=["SVC1"],
    evidence=["ALM3: loss_of_signal on AGG1-P2, the AGG1 end of L2"], needs_human=False,
)


def report_msg(report: TriageReport = GOOD_REPORT) -> Message:
    return Message(role="assistant", text=report.model_dump_json())


class WordCountEmbedder:
    """Counts words into a fixed number of slots: texts that share words get similar vectors.

    Enough to test the search code without downloading a model.
    """

    dimension = 512

    def embed(self, texts):
        vectors = []
        for text in texts:
            v = [0.0] * self.dimension
            for word in re.findall(r"[a-z]+", text.lower()):
                v[zlib.crc32(word.encode()) % self.dimension] += 1.0
            vectors.append(v)
        return vectors
