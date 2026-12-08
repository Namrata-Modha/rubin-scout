"""An unreadable model reply must not look like "the knowledge base has nothing"."""

import logging
from types import SimpleNamespace

import pytest

pytest.importorskip("langchain_core")
pytest.importorskip("langchain_google_genai")
pytest.importorskip("langchain_postgres")

from httpx import ASGITransport, AsyncClient  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from app.main import app  # noqa: E402
from app.security import limiter  # noqa: E402
from rag import chain  # noqa: E402

TROUBLE = {"answer": "The assistant had trouble answering that. Please try again.", "sources": []}
NO_INFO = {"answer": "I don't have information about that.", "sources": []}

QUESTION = "SECRET-QUESTION what is a kilonova?"
SECRET = "SECRET-MODEL-TEXT"

# (content, finish_reason, the part types the warning must list)
UNREADABLE = {
    "empty-list": ([], "STOP", "[]"),
    "thinking-only": ([{"type": "thinking", "thinking": SECRET}], "STOP", "['thinking']"),
    "none": (None, None, "[]"),
    "parts-without-type": ([{"text": SECRET}, {"text": SECRET}], "STOP",
                           "['dict-without-type', 'dict-without-type']"),
    "max-tokens-empty-text": ("", "MAX_TOKENS", "[]"),
    "max-tokens-thinking": ([{"type": "thinking", "thinking": SECRET}], "MAX_TOKENS",
                            "['thinking']"),
    "safety": ("", "SAFETY", "[]"),
}


def fake_reply(content, finish_reason):
    # SimpleNamespace, because AIMessage refuses content=None.
    metadata = {"finish_reason": finish_reason} if finish_reason else {}
    return SimpleNamespace(content=content, response_metadata=metadata)


class FakeLLM:
    model = "models/fake-flash"

    def __init__(self, reply):
        self.reply = reply

    def invoke(self, prompt_value):
        return self.reply


class FakeStore:
    def similarity_search(self, query, k=4):
        return [SimpleNamespace(page_content="A passage.", metadata={"source": "science-guide.md"})]


@pytest.fixture(autouse=True)
def _clean():
    chain._reset_quota_memory()
    limiter.reset()
    yield
    chain._reset_quota_memory()
    limiter.reset()


def use(monkeypatch, reply):
    monkeypatch.setattr(
        chain, "_get_components", lambda: {"llm": FakeLLM(reply), "vectorstore": FakeStore()}
    )


def warnings_from_chain(caplog):
    return [r for r in caplog.records if r.name == "rag.chain" and r.levelno == logging.WARNING]


@pytest.mark.parametrize("content, finish_reason, part_types", UNREADABLE.values(),
                         ids=UNREADABLE.keys())
def test_an_unreadable_reply_gets_the_trouble_message_and_one_warning(
    monkeypatch, caplog, content, finish_reason, part_types
):
    use(monkeypatch, fake_reply(content, finish_reason))

    with caplog.at_level(logging.DEBUG):
        assert chain.ask(QUESTION) == TROUBLE

    [record] = warnings_from_chain(caplog)
    message = record.getMessage()
    assert "model=models/fake-flash" in message
    assert f"finish_reason={finish_reason}" in message
    assert f"content_type={type(content).__name__}" in message
    assert f"part_types={part_types}" in message
    assert "SECRET" not in caplog.text            # neither the question nor the reply


@pytest.mark.parametrize(
    "content",
    [
        "I don't have information about that.",
        "  I don't have information about that.\n",
        [{"type": "thinking", "thinking": "..."}, "I don't have information about that."],
    ],
    ids=["string", "padded", "after-thinking"],
)
def test_the_models_own_no_information_line_is_kept_without_sources(monkeypatch, caplog, content):
    use(monkeypatch, AIMessage(content=content))

    assert chain.ask(QUESTION) == NO_INFO
    assert warnings_from_chain(caplog) == []


def test_a_real_answer_keeps_its_sources(monkeypatch, caplog):
    use(monkeypatch, AIMessage(content="A merger flash (science-guide.md)."))

    result = chain.ask(QUESTION)

    assert [s["source"] for s in result["sources"]] == ["science-guide.md"]
    assert warnings_from_chain(caplog) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply, expected",
    [(fake_reply("", "MAX_TOKENS"), TROUBLE),
     (AIMessage(content="I don't have information about that."), NO_INFO)],
    ids=["unreadable", "no-information"],
)
async def test_the_route_returns_200_for_both_cases(monkeypatch, reply, expected):
    use(monkeypatch, reply)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/ask", json={"question": "What is a kilonova?"})

    assert resp.status_code == 200
    assert resp.json() == expected
