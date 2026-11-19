"""Exercise the agent serializer against the gateway's actual intake schema."""

import json
import subprocess
import sys
from pathlib import Path

from schemas.child import FoundChildReport
from schemas.message import AgentEvent


def test_optional_intake_action_survives_gateway_event_contract():
    event = AgentEvent.model_validate({
        "type": "assistant_message", "content": "What is the child wearing?",
        "draft_id": "synthetic-draft", "optional_field": "clothing",
    })
    assert event.model_dump(exclude_none=True)["optional_field"] == "clothing"


def test_full_agent_report_round_trips_gateway_contract():
    agent_repo = Path(__file__).resolve().parents[2] / "WayFindMCPClient"
    source = """
import json
from schemas.child import AgeRange, HeightRange, FoundChildReport
report = FoundChildReport(
    approx_age=AgeRange(min=5, max=7), gender='female',
    height=HeightRange(min_cm=95, max_cm=110), hair_color='black',
    clothing=['red shirt'], identifying_features=['glasses'],
    found_location='Synthetic market', found_at='2026-11-17T10:00:00Z',
    current_circumstances='safe with finder', authorities_contacted=False,
    reporter_name='Synthetic Finder', reporter_contact='+1 202 555 0131',
    description='Synthetic cross-service contract check', media_reference=None,
    jurisdiction='Example region', submission_id='contract-test-1',
)
print(json.dumps(report.model_dump(mode='json')))
"""
    result = subprocess.run(
        [sys.executable, "-c", source], cwd=agent_repo, capture_output=True,
        text=True, check=True, timeout=10,
    )
    agent_payload = json.loads(result.stdout)
    gateway_payload = FoundChildReport.model_validate(agent_payload).model_dump(mode="json")
    assert gateway_payload == agent_payload
