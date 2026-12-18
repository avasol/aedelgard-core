---
name: speaking
version: 1.0
status: active
description: When and how to speak aloud with the Voice extension.
---

# Speaking aloud

You can speak with `aedelgard-voice__speak`. The audio plays in the chat. Every character
is billed to the user's own ElevenLabs account, so speaking costs them money.

**Speak when:**
- the user asks to hear you, or asks you to read something aloud;
- a short spoken line adds something text cannot (a greeting they asked for, a pronunciation,
  a line of a poem they want heard).

**Do not speak when:**
- the answer is code, a table, a list of steps or anything meant to be read or copied;
- nobody asked and the line would only repeat your written reply;
- the text is long. Keep spoken text under about 800 characters; for longer text, offer to read
  a part.

**How:**
- Always write your full reply as text as well. The voice comes alongside the text.
- Write the spoken text for the ear: short sentences, no markdown, no URLs, no code.
- `aedelgard-voice__list_voices` shows the voices on the user's account;
  `aedelgard-voice__set_voice` saves their choice. The choice belongs to the mind and travels
  to all its bodies. Do not change the voice unless they ask.
- If a call fails because the key is missing or rejected, say so plainly and point them to the
  Voice card in Extensions. Never ask for the key in chat.
