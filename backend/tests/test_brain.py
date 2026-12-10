"""Optional live BrainChatModel smoke test; never call the network at collection."""

import pytest


def _invoke_or_skip_when_offline(model, messages):
    try:
        return model.invoke(messages)
    except Exception as exc:
        message = str(exc).lower()
        if (
            isinstance(exc, OSError)
            or any(term in message for term in (
                "no internet connection",
                "network is unreachable",
                "connection refused",
                "name or service not known",
                "name resolution",
                "getaddrinfo failed",
                "failed to resolve",
                "max retries exceeded",
                "failed to establish a new connection",
            ))
        ):
            pytest.skip(f"Live Brain provider is unavailable: {exc}")
        raise


def test_offline_brain_provider_is_skipped():
    class OfflineModel:
        def invoke(self, _messages):
            raise OSError("Network is unreachable")

    with pytest.raises(pytest.skip.Exception, match="Live Brain provider is unavailable"):
        _invoke_or_skip_when_offline(OfflineModel(), [])


@pytest.mark.integration
def test_brain_tool_call_round_trip():
    from langchain_core.messages import HumanMessage, ToolMessage
    from langchain_core.tools import tool

    from backend.agent.brain_langchain import BrainChatModel

    @tool
    def fetch_personal_info() -> dict:
        """Return the test user's name and date of birth."""
        return {"name": "Example User", "dob": "2000-01-01"}

    model = BrainChatModel(temperature=0)
    model_with_tools = model.bind_tools([fetch_personal_info])
    tools_by_name = {fetch_personal_info.name: fetch_personal_info}
    messages = [HumanMessage(content="What name is in the test profile?")]

    response = _invoke_or_skip_when_offline(model_with_tools, messages)
    messages.append(response)
    for tool_call in response.tool_calls or []:
        result = tools_by_name[tool_call["name"]].invoke(tool_call["args"])
        messages.append(ToolMessage(content=str(result), tool_call_id=tool_call["id"]))

    if response.tool_calls:
        response = _invoke_or_skip_when_offline(model_with_tools, messages)
    assert str(response.content).strip()
