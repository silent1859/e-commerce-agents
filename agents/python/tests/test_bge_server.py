from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from openai import OpenAI

from product_discovery import bge_server


@pytest.fixture
def encoder(monkeypatch: pytest.MonkeyPatch) -> Mock:
    encoder = Mock()
    encoder.tokenizer.return_value = {"input_ids": [[1, 2], [1, 2, 3]]}
    encoder.encode.return_value.tolist.return_value = [
        [1.0, 0.0] + [0.0] * 1022,
        [0.0, 1.0] + [0.0] * 1022,
    ]
    monkeypatch.setattr(bge_server, "load_encoder", Mock(return_value=encoder))
    return encoder


@pytest.mark.parametrize("encoding_format", ["float", "default"])
def test_openai_sdk_reads_ordered_bge_vectors(encoder: Mock, encoding_format: str) -> None:
    with TestClient(bge_server.create_app(Path("model"), api_key="test-key")) as http_client:
        assert http_client.get("/health").json()["dimension"] == 1024
        with OpenAI(base_url="http://testserver/v1", api_key="test-key", http_client=http_client) as client:
            texts = ["降噪耳机", "noise-cancelling headphones"]
            if encoding_format == "float":
                response = client.embeddings.create(model=bge_server.MODEL, input=texts, encoding_format="float")
            else:
                response = client.embeddings.create(model=bge_server.MODEL, input=texts)
        assert response.model == bge_server.MODEL
        assert [item.index for item in response.data] == [0, 1]
        assert [item.embedding for item in response.data] == encoder.encode.return_value.tolist.return_value
        assert response.usage.total_tokens == 5
        assert encoder.encode.call_args.kwargs["normalize_embeddings"] is True


def test_rejects_invalid_requests_before_encoding(encoder: Mock) -> None:
    with TestClient(bge_server.create_app(Path("model"), api_key="test-key")) as client:
        endpoint = "/v1/embeddings"
        headers = {"Authorization": "Bearer test-key"}
        payload = {"model": bge_server.MODEL, "input": "headphones"}
        assert client.post(endpoint, json=payload).status_code == 401
        assert client.post(endpoint, json={**payload, "model": "other-model"}, headers=headers).status_code == 404
        assert client.post(endpoint, json={**payload, "input": " "}, headers=headers).status_code == 400
        assert client.post(endpoint, json={**payload, "input": ["text"] * 33}, headers=headers).status_code == 422
        encoder.tokenizer.return_value = {"input_ids": [[1] * (bge_server.MAX_TOKENS + 1)]}
        assert client.post(endpoint, json=payload, headers=headers).status_code == 400
        encoder.encode.assert_not_called()
