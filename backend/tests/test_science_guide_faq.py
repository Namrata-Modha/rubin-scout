"""The plain-language FAQ the chat assistant answers from, and how much it retrieves."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "science-guide.md"
HEADING = "## About Rubin Scout and the Rubin Observatory"

QUESTIONS = (
    "What is Rubin Scout?",
    "What is the Vera C. Rubin Observatory?",
    "What is LSST (the Legacy Survey of Space and Time)?",
    "What is an astronomical alert, and what is a transient?",
    "What is Fink, and how do Rubin alerts reach this site?",
    "Is Rubin Scout affiliated with the Rubin Observatory?",
    "What data sources does Rubin Scout use?",
    "What can't the site do yet?",
    "How bright are supernovae, kilonovae and other transients?",
    "What is a magnitude?",
    "How long do transients last?",
)


def faq() -> dict[str, str]:
    """{question: answer} from the FAQ section: one bold lead-in per line."""
    text = GUIDE.read_text(encoding="utf-8")
    section = text.split(HEADING, 1)[1].split("\n## ", 1)[0]
    return {q: a for q, a in re.findall(r"^\*\*(.+?)\*\* (.+)$", section, re.MULTILINE)}


def test_all_eleven_questions_are_present_and_no_others():
    assert tuple(faq()) == QUESTIONS


@pytest.mark.parametrize("question", QUESTIONS)
def test_each_answer_is_short_and_stands_alone(question):
    answer = faq()[question]
    assert 0 < len(answer) <= 600
    assert not re.search(r"\b(as|see) (above|below)\b|mentioned earlier", answer, re.IGNORECASE)


def test_the_observatory_and_brightness_answers_say_what_visitors_ask():
    answers = faq()
    observatory = answers["What is the Vera C. Rubin Observatory?"]
    assert "Rubin" in observatory and "LSST" in observatory
    assert "bright" in answers["How bright are supernovae, kilonovae and other transients?"]


def test_the_known_limits_are_stated_plainly():
    answers = faq()
    limits = answers["What can't the site do yet?"]
    assert "422" in limits
    assert "not real-time" in limits
    # The constellation label is computed properly now, so it is no longer a "limit".
    assert "constellation" not in limits.lower() and "deep space" not in limits.lower()
    assert ("not affiliated with the Vera C. Rubin Observatory"
            in answers["Is Rubin Scout affiliated with the Rubin Observatory?"])


def test_each_question_and_answer_lands_whole_in_one_chunk():
    """Splits the guide exactly as the knowledge-base build does (no embedding)."""
    pytest.importorskip("langchain_text_splitters")
    pytest.importorskip("langchain_postgres")
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    from rag.build_knowledge_base import CHUNK_OVERLAP, CHUNK_SIZE

    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    chunks = splitter.split_text(GUIDE.read_text(encoding="utf-8"))
    for question, answer in faq().items():
        assert any(f"**{question}** {answer}" in chunk for chunk in chunks), question


def test_six_passages_are_retrieved(monkeypatch):
    pytest.importorskip("langchain_google_genai")
    pytest.importorskip("langchain_postgres")
    from rag import chain

    asked = []

    class Store:
        def similarity_search(self, query, k=4):
            asked.append(k)
            return [SimpleNamespace(page_content="A passage.", metadata={"source": "x.md"})]

    llm = SimpleNamespace(invoke=lambda prompt: SimpleNamespace(content="An answer."))
    monkeypatch.setattr(chain, "_get_components", lambda: {"llm": llm, "vectorstore": Store()})
    chain._reset_quota_memory()

    chain.ask("What is a nova?")

    assert chain.RETRIEVAL_K == 6
    assert asked == [chain.RETRIEVAL_K]
