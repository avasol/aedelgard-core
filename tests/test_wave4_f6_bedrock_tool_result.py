"""Wave 4 F6b acceptance tests: Bedrock Converse tool_result flattens content block lists."""
from __future__ import annotations

from harness.providers import _anthropic_messages_to_bedrock


def test_bedrock_tool_result_list_content_does_not_leak_base64_or_python_repr():
    fake_b64 = "A" * 200
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "tu-look-1",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": fake_b64,
                            },
                        },
                        {
                            "type": "text",
                            "text": "Loaded screenshot.png (800x600).",
                        },
                    ],
                }
            ],
        }
    ]

    bedrock = _anthropic_messages_to_bedrock(messages)
    assert len(bedrock) == 1
    tool_res = bedrock[0]["content"][0]["toolResult"]
    rendered = tool_res["content"][0]["text"]

    assert "Loaded screenshot.png (800x600)." in rendered
    assert fake_b64 not in rendered, "raw base64 image data must not be stringified into Bedrock toolResult"
    assert "'type': 'image'" not in rendered, "Python list/dict repr must not leak into Bedrock toolResult"
