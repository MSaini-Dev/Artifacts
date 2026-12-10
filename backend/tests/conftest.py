import json
import os
from unittest.mock import Mock

import pytest
import requests


@pytest.fixture
def provider_post(monkeypatch, tmp_path):
    """Exercise real routing and SQLite logging with a synthetic provider identity."""
    monkeypatch.setattr(os, "environ", {
        "DB_PATH": str(tmp_path / "router.db"),
        "API_KEY_GROQ_TEST": "offline-placeholder",
        "MAX_ITERATIONS": "1",
        "PARSER_MODE": "parser",
    })

    def reply(message):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"choices": [{"message": message}]}).encode()
        return response

    post = Mock(return_value=reply({"content": "15"}))
    post.reply = reply
    monkeypatch.setattr(requests, "post", post)
    return post
