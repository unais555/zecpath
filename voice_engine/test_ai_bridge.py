
import os
import sys
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "zecpath.settings")

import django
django.setup()

from apps.jobs.services.ai_bridge_service import AIBridgeService


SESSION_ID = 1

print("Starting safe AI Bridge test...")

with patch(
    "apps.jobs.services.ai_bridge_service.AIFlowManager"
) as MockAIFlowManager:

    mock_ai_flow = MockAIFlowManager.return_value

    mock_ai_flow.process_candidate_answer.return_value = (
        "Thank you for your introduction. "
        "Could you describe your technical skills?",
        False,
    )

    bridge = AIBridgeService(session_id=SESSION_ID)

    result = bridge.process_audio(
        audio_path="voice_engine/test_audio.mp3",
        output_path="voice_engine/ai_response_safe.wav",
    )

print("\n--- SAFE AI BRIDGE RESULT ---")
print("Candidate transcript:", result["transcript"])
print("AI response:", result["response_text"])
print("Generated audio:", result["audio_path"])
print("Interview completed:", result["is_complete"])
