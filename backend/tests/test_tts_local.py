from __future__ import annotations

import pytest

from app.services import tts_service


def test_local_piper_tts() -> None:
    if tts_service._get_piper_voice() is None:
        pytest.skip("piper voice model not available")
    audio = tts_service.synthesize("你好，这是本地语音合成测试", use_cache=False)
    assert len(audio) > 1000
    assert audio[:4] == b"RIFF" or audio[:3] == b"ID3" or audio[:2] == b"\xff\xfb"
