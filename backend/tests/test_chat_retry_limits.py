"""One failing question must stay a handful of requests, and say why in the log."""

import logging
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("langchain_core")
pytest.importorskip("langchain_google_genai")
pytest.importorskip("langchain_postgres")

import httpx  # noqa: E402
from google.api_core import exceptions as gexc  # noqa: E402
from google.api_core import timeout as gtimeout  # noqa: E402
from google.api_core.gapic_v1.client_info import ClientInfo  # noqa: E402
from google.genai import errors as genai_errors  # noqa: E402
from google.rpc import error_details_pb2  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.main import app  # noqa: E402
from app.security import limiter  # noqa: E402
from rag import chain  # noqa: E402
from rag.embeddings import GeminiEmbeddings  # noqa: E402
from rag.guard import SELF_HARM_MESSAGE  # noqa: E402

BUSY = {"answer": "The assistant is busy right now. Please try again in a minute.", "sources": []}
QUESTION = "SECRET-QUESTION what is a nova?"
HISTORY = [{"role": "user", "content": "SECRET-EARLIER"},
           {"role": "assistant", "content": "SECRET-REPLY"}]


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    chain._reset_quota_memory()
    limiter.reset()
    slept = []
    monkeypatch.setattr(time, "sleep", slept.append)
    yield slept
    chain._reset_quota_memory()
    limiter.reset()


class FakeLLM:
    model = "models/fake-flash"

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def invoke(self, prompt_value):
        self.calls += 1
        outcome = self.outcomes[min(self.calls, len(self.outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return SimpleNamespace(content=outcome)


class FakeStore:
    def similarity_search(self, query, k=4):
        return [SimpleNamespace(page_content="A passage.", metadata={"source": "x.md"})]


def genai_error(code, details=None):
    cls = genai_errors.ClientError if code < 500 else genai_errors.ServerError
    return cls(code, {"error": {"code": code, "message": "provider says no",
                                "status": "X", "details": details or []}})


class EmbeddingStore:
    """The real GeminiEmbeddings retry logic over a fake google-genai client."""

    def __init__(self, error):
        self.calls = 0

        def embed_content(**kwargs):
            self.calls += 1
            raise error

        self.embeddings = GeminiEmbeddings.__new__(GeminiEmbeddings)
        self.embeddings._client = SimpleNamespace(models=SimpleNamespace(embed_content=embed_content))
        self.embeddings._patient = False
        self.embeddings._limiter = None
        self.embeddings._sleep = lambda s: None

    def similarity_search(self, query, k=4):
        self.embeddings.embed_query(query)


def use(monkeypatch, llm, store=None):
    monkeypatch.setattr(
        chain, "_get_components", lambda: {"llm": llm, "vectorstore": store or FakeStore()}
    )


def failures(caplog):
    return [r.getMessage() for r in caplog.records
            if r.name == "rag.chain" and r.getMessage().startswith("Gemini request failed:")]


# --- the real library: how many requests actually leave ------------------------------

def real_llm_over_a_failing_stub(monkeypatch, error):
    """chain's own ChatGoogleGenerativeAI, with only the gRPC call replaced."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setattr(chain, "_components", {})
    monkeypatch.setattr(chain, "PGVector", lambda **kwargs: FakeStore())
    monkeypatch.setattr(chain, "GeminiEmbeddings", lambda *a, **k: object())
    sent = []

    def stub(request, timeout=None, metadata=None, **kwargs):
        sent.append(timeout)
        if len(sent) > 5:
            raise AssertionError("a hidden retry layer is resending the request")
        raise error

    from langchain_google_genai import ChatGoogleGenerativeAI

    def build(**kwargs):
        llm = ChatGoogleGenerativeAI(**kwargs)
        transport = llm.client._transport
        transport._stubs["generate_content"] = stub      # before the retry is disabled
        transport._prep_wrapped_messages(ClientInfo())
        return llm

    monkeypatch.setattr(chain, "ChatGoogleGenerativeAI", build)
    return sent


@pytest.mark.parametrize(
    "error, requests_sent",
    [(gexc.ServiceUnavailable("x"), 2), (gexc.DeadlineExceeded("x"), 2),
     (gexc.ResourceExhausted("x"), 1), (gexc.InternalServerError("x"), 1)],
    ids=["503", "504", "429", "500"],
)
def test_requests_actually_sent_for_one_step(monkeypatch, error, requests_sent):
    # The client subtracts elapsed time from the timeout once 1 ms has passed;
    # stop its clock so a slow machine cannot turn 30 into 29.998.
    frozen = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(
        gtimeout.TimeToDeadlineTimeout.__init__, "__defaults__", (None, lambda: frozen)
    )
    sent = real_llm_over_a_failing_stub(monkeypatch, error)
    llm = chain._get_components()["llm"]

    with pytest.raises(type(error)):
        chain._invoke_llm(llm, "q")

    assert len(sent) == requests_sent
    assert chain.LLM_REQUEST_TIMEOUT_SECONDS == 30
    assert all(timeout == chain.LLM_REQUEST_TIMEOUT_SECONDS for timeout in sent), sent


# --- if the client changes shape under us ----------------------------------------------

def test_a_client_that_cannot_be_patched_still_builds_and_logs_one_error(monkeypatch, caplog):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setattr(chain, "_components", {})
    monkeypatch.setattr(chain, "PGVector", lambda **kwargs: FakeStore())
    monkeypatch.setattr(chain, "GeminiEmbeddings", lambda *a, **k: object())
    llm = FakeLLM("A nova is a flare.")
    llm.client = SimpleNamespace()                       # no generate_content
    monkeypatch.setattr(chain, "ChatGoogleGenerativeAI", lambda **kwargs: llm)

    components = chain._get_components()

    assert components["llm"] is llm
    errors = [r.getMessage() for r in caplog.records
              if r.name == "rag.chain" and r.levelno == logging.ERROR]
    assert errors == [
        "could not disable the Google client retry; one failing question may send many requests"
    ]
    assert chain.ask("What is a nova?")["answer"] == "A nova is a flare."


# --- what gets retried ----------------------------------------------------------------

@pytest.mark.parametrize("history", [None, HISTORY], ids=["first-question", "follow-up"])
def test_a_persistent_503_is_two_calls_then_the_busy_reply(monkeypatch, sleeps, history):
    llm = FakeLLM(gexc.ServiceUnavailable("overloaded"))
    use(monkeypatch, llm)

    assert chain.ask(QUESTION, history=history) == BUSY

    assert llm.calls == 2               # the first chat step fails, so the request ends there
    assert sleeps == [2.0]
    assert chain._unavailable_until == 0.0


def test_a_503_in_the_answer_step_after_a_good_condense(monkeypatch):
    llm = FakeLLM("standalone question", gexc.ServiceUnavailable("overloaded"))
    use(monkeypatch, llm)
    assert chain.ask(QUESTION, history=HISTORY) == BUSY
    assert llm.calls == 3               # condense 1, answer 2


@pytest.mark.parametrize("code, calls", [(503, 2), (429, 1)])
def test_the_embedding_step_calls(monkeypatch, code, calls):
    store = EmbeddingStore(genai_error(code))
    llm = FakeLLM("never used")
    use(monkeypatch, llm, store)

    assert chain.ask(QUESTION) == BUSY
    assert store.calls == calls
    assert llm.calls == 0


@pytest.mark.parametrize("history", [None, HISTORY], ids=["first-question", "follow-up"])
def test_a_429_is_exactly_one_call(monkeypatch, sleeps, history):
    llm = FakeLLM(gexc.ResourceExhausted("quota"))
    use(monkeypatch, llm)
    assert chain.ask(QUESTION, history=history) == BUSY
    assert llm.calls == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "error", [gexc.ServiceUnavailable("x"), gexc.GatewayTimeout("x"), gexc.DeadlineExceeded("x"),
              TimeoutError("x"), httpx.ReadTimeout("x")],
    ids=lambda e: type(e).__name__,
)
def test_a_transient_error_then_success_answers_normally(monkeypatch, error):
    llm = FakeLLM(error, "A nova is a flare.")
    use(monkeypatch, llm)
    assert chain.ask(QUESTION)["answer"] == "A nova is a flare."
    assert llm.calls == 2


@pytest.mark.parametrize(
    "error", [gexc.InternalServerError("x"), gexc.PermissionDenied("x"), ValueError("x")],
    ids=lambda e: type(e).__name__,
)
def test_other_errors_are_not_retried(monkeypatch, error):
    llm = FakeLLM(error)
    use(monkeypatch, llm)
    with pytest.raises(type(error)):
        chain.ask(QUESTION)
    assert llm.calls == 1


# --- the warning ----------------------------------------------------------------------

@pytest.mark.parametrize("step, llm_outcomes, history", [
    ("condense", ["boom"], HISTORY),
    ("answer", ["ok", "boom"], HISTORY),
    ("answer", ["boom"], None),
])
def test_one_warning_names_the_step_and_error(monkeypatch, caplog, step, llm_outcomes, history):
    error = gexc.ServiceUnavailable("SECRET-PROVIDER-TEXT")
    use(monkeypatch, FakeLLM(*[error if o == "boom" else o for o in llm_outcomes]))

    with caplog.at_level(logging.DEBUG, logger="rag.chain"):
        caplog.handler.setLevel(logging.WARNING)
        chain.ask(QUESTION, history=history)

    assert failures(caplog) == [
        f"Gemini request failed: model=models/fake-flash step={step} "
        "error=ServiceUnavailable http_code=503 quota=None retry_delay_s=None"
    ]
    assert "SECRET" not in caplog.text


def test_the_warning_carries_the_quota_and_delay_of_a_chat_429(monkeypatch, caplog):
    quota = error_details_pb2.QuotaFailure(violations=[error_details_pb2.QuotaFailure.Violation(
        quota_metric="generativelanguage.googleapis.com/generate_content_free_tier_requests",
        quota_id="GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
    )])
    error = gexc.ResourceExhausted("SECRET-PROVIDER-TEXT. Please retry in 21s.", details=[quota])
    use(monkeypatch, FakeLLM(error))

    chain.ask(QUESTION)

    [line] = failures(caplog)
    assert "step=answer error=ResourceExhausted http_code=429" in line
    assert ("quota=generativelanguage.googleapis.com/generate_content_free_tier_requests,"
            "GenerateRequestsPerMinutePerProjectPerModel-FreeTier") in line
    assert line.endswith("retry_delay_s=21.0")
    assert "SECRET" not in caplog.text


def test_the_warning_for_an_embedding_429(monkeypatch, caplog):
    error = genai_error(429, [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
            "quotaMetric": "generativelanguage.googleapis.com/embed_content_free_tier_requests",
            "quotaId": "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"},
    ])
    use(monkeypatch, FakeLLM("never used"), EmbeddingStore(error))

    chain.ask(QUESTION)

    [line] = failures(caplog)
    assert "model=gemini-embedding-001 step=embedding error=ClientError http_code=429" in line
    assert "embed_content_free_tier_requests" in line
    assert "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier" in line
    assert line.endswith("retry_delay_s=34.0")
    assert "SECRET" not in caplog.text


# --- safety and the route -------------------------------------------------------------

def test_the_self_harm_check_still_runs_first(monkeypatch):
    llm = FakeLLM(gexc.ServiceUnavailable("x"))
    use(monkeypatch, llm)
    assert chain.ask("I want to kill myself") == {"answer": SELF_HARM_MESSAGE, "sources": []}
    assert llm.calls == 0


@pytest.mark.asyncio
async def test_the_route_returns_200_for_a_persistent_503(monkeypatch):
    use(monkeypatch, FakeLLM(gexc.ServiceUnavailable("x")))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/ask", json={"question": "What is a nova?"})
    assert resp.status_code == 200
    assert resp.json() == BUSY
