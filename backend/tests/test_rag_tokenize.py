from __future__ import annotations

from app.services.rag_service import _tokenize_chinese


def test_tokenize_chinese_uses_jieba() -> None:
    tokens = _tokenize_chinese("什么是快速排序")
    assert "快速" in tokens
    assert "排序" in tokens
    assert "什么" not in tokens


def test_tokenize_chinese_ascii() -> None:
    tokens = _tokenize_chinese("TCP/IP protocol")
    assert "tcp" in tokens
    assert "protocol" in tokens
