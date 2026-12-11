"""The chat chain must not write what a visitor typed into the logs.

The condense step used to log the follow-up question and its rewrite at DEBUG.
The privacy page says questions are not stored in our logs, so keep it true.
"""

import logging
from types import SimpleNamespace

import pytest

pytest.importorskip("langchain_core")
pytest.importorskip("langchain_google_genai")
pytest.importorskip("langchain_postgres")

from rag import chain  # noqa: E402

QUESTION = "and does zebrafish-quartz-9041 matter for it?"
REWRITE = "Does zebrafish-quartz-9041 matter for a kilonova?"
ANSWER = "Marmalade-teapot-7720 is the answer."


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)

    def invoke(self, prompt_value):
        return self.replies.pop(0)


class FakeStore:
    def similarity_search(self, query, k=4):
        return [SimpleNamespace(page_content="A kilonova is a merger flash.",
                                metadata={"source": "science-guide.md"})]


def test_a_follow_up_question_and_its_rewrite_are_not_logged_at_debug(monkeypatch, caplog):
    llm = FakeLLM(SimpleNamespace(content=REWRITE), SimpleNamespace(content=ANSWER))
    monkeypatch.setattr(chain, "_get_components", lambda: {"llm": llm, "vectorstore": FakeStore()})
    history = [{"role": "user", "content": "Tell me about mergers"},
               {"role": "assistant", "content": "Neutron stars can merge."}]

    with caplog.at_level(logging.DEBUG):          # the root logger, every module
        result = chain.ask(QUESTION, history=history)

    assert result["answer"] == ANSWER             # the follow-up path really ran
    assert llm.replies == []                      # both the condense and answer calls were made
    logged = caplog.text + " ".join(r.getMessage() for r in caplog.records)
    assert "zebrafish-quartz-9041" not in logged  # neither the question nor the rewrite
    assert QUESTION not in logged
    assert REWRITE not in logged
