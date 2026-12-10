"""Run the live tool-call smoke check with python -m backend.tests.test_brain."""

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool

from backend.agent.brain_langchain import BrainChatModel


@tool
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


def run_tool_round_trip():
    model = BrainChatModel(temperature=0).bind_tools([add])
    messages = [HumanMessage(content="Use the add tool to calculate 21 + 21.")]
    request = model.invoke(messages)
    messages.append(request)
    call, = request.tool_calls
    assert call["name"] == add.name
    result = add.invoke(call["args"])
    messages.append(ToolMessage(content=str(result), tool_call_id=call["id"]))
    return model.invoke(messages)


def test_tool_round_trip(provider_post):
    provider_post.side_effect = [
        provider_post.reply({"tool_calls": [{
            "id": "sum", "type": "function",
            "function": {"name": "add", "arguments": '{"a":21,"b":21}'},
        }]}),
        provider_post.reply({"content": "42"}),
    ]
    assert run_tool_round_trip().content == "42"
    payload = provider_post.call_args.kwargs["json"]
    assert payload["messages"][-1] == {"role": "tool", "content": "42", "tool_call_id": "sum"}


if __name__ == "__main__":
    print(run_tool_round_trip().content)
