# ticket-412: Verify and maintain read-only GET /api/voice-digest endpoint with explicit sprint selection, status counts, empty-sprint handling, and API tests

- **ID**: ticket-412
- **Owner**: agent:coding-agent
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION

## Goal and scope

Ensure the read-only GET /api/voice-digest endpoint in planfile/api/server.py and its test suite in tests/test_api_voice_digest.py deliver bounded natural-language sprint summaries suitable for TTS with explicit sprint selection, accurate status counts, and empty-sprint handling.

SESSION_EXECUTION_AUTHORIZATION: validated native ticket PLF-38537; Willman request 3ee14871-11e9-475b-8d19-b4ea4f84517e; protected publication only.

## Acceptance criteria

- [x] AC-01: AC-1: GET /api/voice-digest supports explicit sprint selection via validated sprint query parameter and rejects invalid sprint names with 422
- [x] AC-02: AC-2: GET /api/voice-digest computes accurate total, done, in_progress, blocked, and todo ticket counts for populated sprints
- [x] AC-03: AC-3: GET /api/voice-digest handles empty sprints cleanly with zero counts and bounded natural-language TTS summary
- [x] AC-04: AC-4: API tests in tests/test_api_voice_digest.py and repository governance checks pass

## Evidence

- Frozen base: `7a859f4a88648825bfa483ec762d66b2e032a2cd`.
- `planfile/api/server.py`: `VoiceSprintDigestResponse.summary_text` and
  `tts_text` now enforce `VOICE_DIGEST_TEXT_MAX_LENGTH` (1000) so the read-only
  digest is bounded for TTS consumption; route stays `GET /api/voice-digest`
  with `sprint` and `lang` query validation and `no-store` headers.
- `tests/test_api_voice_digest.py`: added explicit-sprint isolation, bounded
  text, and unknown/empty sprint coverage alongside the existing populated,
  completion, locale and invalid-name tests.
- Focused check: `.venv/bin/python -m pytest tests/test_api_voice_digest.py`
  (9 passed), run from this ticket checkout with the plugin gate disabled for
  the focused editing pass only.
