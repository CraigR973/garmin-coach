"""Batch 397: one question, one answer.

A coach answer is written and stored whether or not the phone that asked for it is still
connected. Twice in November 2026 the phone lost its request (once because Vercel's proxy
gives up after 120 seconds, and the answer took 120), the question looked unsent, and the
same words were sent again, answered again and paid for again: once while the first answer
was still being written, and once 23 seconds after it had been stored.

The same words again are now the same question: a repeat of one just answered gets that
answer, a repeat of one being answered waits for it, and the conversation says which
question is being answered so the phone can show it as on its way.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from structlog.testing import capture_logs

from src.auth import get_current_user
from src.database import get_db
from src.main import app
from src.models.coaching import Analysis, BriefMessage
from src.models.profile import Profile, UserRole
from src.services import brief_chat
from src.services.anthropic_text import AnthropicApiError, AnthropicSystemPrompt
from src.services.brief_chat import (
    MAX_USER_TURNS_PER_DAY,
    REPEAT_WINDOW,
    BriefChatClient,
    BriefChatService,
    question_being_answered,
)
from src.services.chat_context import ChatContext
from src.services.coach_tools import CoachToolbox
from src.services.workload_budget import WorkloadBudgetExceeded

QUESTION = "Is Saturday's ride still the long one?"
NOW = datetime(2026, 8, 12, 9, 0)


class FakeClient(BriefChatClient):
    """Answers at once, and says which paid call each answer came from."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate(
        self,
        *,
        system_prompt: AnthropicSystemPrompt,
        user_prompt: str,
        prior_messages: list[dict[str, str]],
        toolbox: CoachToolbox | None = None,
    ) -> str:
        self.calls += 1
        return f"Answer number {self.calls}."


class HeldClient(FakeClient):
    """Stops in the middle of an answer until the test lets it finish, or fail."""

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__()
        self.writing = asyncio.Event()
        self.release = asyncio.Event()
        self.error = error

    async def generate(
        self,
        *,
        system_prompt: AnthropicSystemPrompt,
        user_prompt: str,
        prior_messages: list[dict[str, str]],
        toolbox: CoachToolbox | None = None,
    ) -> str:
        self.calls += 1
        self.writing.set()
        await self.release.wait()
        if self.error is not None:
            raise self.error
        return f"Answer number {self.calls}."


@pytest.fixture(autouse=True)
def no_context(monkeypatch: pytest.MonkeyPatch) -> None:
    """What the coach is told is not what is under test, and it is slow to assemble."""
    monkeypatch.setattr(
        "src.services.brief_chat.ChatContextService.build",
        AsyncMock(return_value=ChatContext(app_state={})),
    )


@pytest.fixture(autouse=True)
def nothing_left_being_answered() -> Iterator[None]:
    """Whatever happens to an answer, nothing may be left marked as being answered."""
    yield
    assert brief_chat._answering == {}


def _profile(name: str = "One Question") -> Profile:
    return Profile(
        id=uuid.uuid4(),
        display_name=f"{name} {uuid.uuid4().hex[:8]}",
        role=UserRole.admin,
        timezone="Europe/London",
        is_active=True,
    )


async def _add_profile(session: AsyncSession, name: str = "One Question") -> Profile:
    user = _profile(name)
    session.add(user)
    await session.commit()
    return user


async def _add_read(session: AsyncSession, user_id: uuid.UUID) -> Analysis:
    read = Analysis(
        id=uuid.uuid4(),
        user_id=user_id,
        analysis_type="morning",
        subject_date=NOW.date(),
        generated_at_utc=NOW - timedelta(hours=2),
        prompt_version="morning-x",
        context_packet={},
        output_markdown="a brief",
        raw_response={},
    )
    session.add(read)
    await session.commit()
    return read


async def _contents(session: AsyncSession, user: Profile) -> list[tuple[str, str]]:
    page = await BriefChatService(session).thread(user)
    return [(row.role, row.content) for row in page.messages]


# ---------------------------------------------------------------------------
# A repeat of a question just answered
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_same_words_again_get_the_stored_answer_and_pay_once(
    db_conn: AsyncConnection,
) -> None:
    """26 Nov 2026: the first answer was stored, never reached the phone, and was paid for again."""
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        first = await service.ask(user, question=QUESTION, client=client, now=NOW)
        # The phone re-sends word for word; a pasted question may carry stray white space.
        again = await service.ask(
            user, question=f" {QUESTION}\n", client=client, now=NOW + timedelta(seconds=143)
        )

        assert client.calls == 1
        assert again.user_message.id == first.user_message.id
        assert again.assistant_message.id == first.assistant_message.id
        assert await _contents(session, user) == [
            ("user", QUESTION),
            ("assistant", "Answer number 1."),
        ]


@pytest.mark.asyncio
async def test_a_repeat_from_another_page_is_still_the_same_question(
    db_conn: AsyncConnection,
) -> None:
    """He asked from the brief, reopened the app, and asked again from Home, where nothing is open.

    The other way round too: a question asked from his weekly review is re-sent from whatever
    page he lands on, so the place it was asked from cannot decide it.
    """
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        read = await _add_read(session, user.id)
        other_read = await _add_read(session, user.id)
        service = BriefChatService(session)
        first = await service.ask(
            user,
            read.id,
            question=QUESTION,
            origin_kind="morning_brief",
            client=client,
            now=NOW,
        )
        from_home = await service.ask(
            user,
            question=QUESTION,
            origin_kind="home",
            client=client,
            now=NOW + timedelta(seconds=30),
        )
        from_another_read = await service.ask(
            user, other_read.id, question=QUESTION, client=client, now=NOW + timedelta(seconds=60)
        )

    assert client.calls == 1
    assert from_home.assistant_message.id == first.assistant_message.id
    assert from_another_read.assistant_message.id == first.assistant_message.id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("after", "calls"),
    [
        (REPEAT_WINDOW, 1),
        (REPEAT_WINDOW + timedelta(microseconds=1), 2),
    ],
    ids=["at the edge of the window", "just past it"],
)
async def test_a_repeat_counts_only_for_a_short_while(
    db_conn: AsyncConnection, after: timedelta, calls: int
) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        await service.ask(user, question=QUESTION, client=client, now=NOW)
        await service.ask(user, question=QUESTION, client=client, now=NOW + after)

    assert client.calls == calls


def test_the_window_outlasts_the_longest_answer() -> None:
    """The window runs from when a question arrives, so it must outlast writing its answer."""
    from src.config import settings

    longest = timedelta(seconds=settings.anthropic_chat_wall_timeout_seconds)
    assert timedelta(minutes=1) < REPEAT_WINDOW - longest < timedelta(minutes=5)


@pytest.mark.asyncio
async def test_different_words_are_a_different_question(db_conn: AsyncConnection) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        await service.ask(user, question=QUESTION, client=client, now=NOW)
        await service.ask(
            user,
            question=f"{QUESTION} And Sunday's?",
            client=client,
            now=NOW + timedelta(minutes=1),
        )

    assert client.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("between", ["another question", "a review the coach sent"])
async def test_something_said_in_between_makes_it_a_new_question(
    db_conn: AsyncConnection, between: str
) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        await service.ask(user, question=QUESTION, client=client, now=NOW)
        if between == "another question":
            await service.ask(
                user, question="And Sunday's?", client=client, now=NOW + timedelta(minutes=1)
            )
        else:
            session.add(
                BriefMessage(
                    user_id=user.id,
                    role="assistant",
                    content="Your week in review.",
                    origin_kind="weekly_review",
                    created_utc=NOW + timedelta(minutes=1),
                )
            )
            await session.commit()
        before = client.calls
        await service.ask(user, question=QUESTION, client=client, now=NOW + timedelta(minutes=2))

    assert client.calls == before + 1


@pytest.mark.asyncio
async def test_another_person_asking_the_same_words_gets_their_own_answer(
    db_conn: AsyncConnection,
) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        owner = await _add_profile(session, "Owner")
        other = await _add_profile(session, "Other")
        service = BriefChatService(session)
        first = await service.ask(owner, question=QUESTION, client=client, now=NOW)
        theirs = await service.ask(
            other, question=QUESTION, client=client, now=NOW + timedelta(seconds=5)
        )

    assert client.calls == 2
    assert theirs.assistant_message.id != first.assistant_message.id
    assert theirs.assistant_message.user_id == other.id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "beside", ["a message the coach sent by itself", "the same question, stored twice"]
)
async def test_a_question_with_no_answer_beside_it_is_answered(
    db_conn: AsyncConnection, beside: str
) -> None:
    """Only a turn of this app's own, a question and its answer together, stands in for one."""
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        asked_at = NOW - timedelta(minutes=1)
        session.add(
            BriefMessage(
                user_id=user.id,
                role="user",
                content=QUESTION,
                origin_kind="home",
                created_utc=asked_at,
            )
        )
        if beside == "a message the coach sent by itself":
            other = BriefMessage(
                user_id=user.id,
                role="assistant",
                content="A change was noticed.",
                origin_kind="state_change",
                created_utc=NOW - timedelta(seconds=30),
            )
        else:
            other = BriefMessage(
                user_id=user.id,
                role="user",
                content=QUESTION,
                origin_kind="home",
                created_utc=asked_at,
            )
        session.add(other)
        await session.commit()
        await BriefChatService(session).ask(user, question=QUESTION, client=client, now=NOW)

    assert client.calls == 1


@pytest.mark.asyncio
async def test_a_repeat_is_not_refused_by_the_daily_cap_and_does_not_count_towards_it(
    db_conn: AsyncConnection,
) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        for turn in range(MAX_USER_TURNS_PER_DAY):
            last = await service.ask(
                user,
                question=f"{QUESTION} {turn}",
                client=client,
                now=NOW + timedelta(seconds=turn),
            )
        again = await service.ask(
            user,
            question=f"{QUESTION} {MAX_USER_TURNS_PER_DAY - 1}",
            client=client,
            now=NOW + timedelta(minutes=1),
        )
        assert again.assistant_message.id == last.assistant_message.id
        assert client.calls == MAX_USER_TURNS_PER_DAY

        with pytest.raises(HTTPException) as refused:
            await service.ask(
                user, question="One more?", client=client, now=NOW + timedelta(minutes=2)
            )
    assert refused.value.status_code == 422
    assert client.calls == MAX_USER_TURNS_PER_DAY


@pytest.mark.asyncio
async def test_a_repeat_from_someone_elses_read_is_still_not_found(
    db_conn: AsyncConnection,
) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        other = await _add_profile(session, "Other")
        theirs = await _add_read(session, other.id)
        service = BriefChatService(session)
        await service.ask(user, question=QUESTION, client=client, now=NOW)
        with pytest.raises(HTTPException) as refused:
            await service.ask(
                user, theirs.id, question=QUESTION, client=client, now=NOW + timedelta(seconds=5)
            )

    assert refused.value.status_code == 404
    assert client.calls == 1


@pytest.mark.asyncio
async def test_a_failed_answer_is_not_a_question_answered(db_conn: AsyncConnection) -> None:
    """Nothing is stored when an answer fails, so asking again asks again."""
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    failing = HeldClient(error=AnthropicApiError("synthetic", reason="timeout", status_code=0))
    failing.release.set()
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        with pytest.raises(AnthropicApiError):
            await service.ask(user, question=QUESTION, client=failing, now=NOW)
        turn = await service.ask(
            user, question=QUESTION, client=client, now=NOW + timedelta(seconds=15)
        )

    assert (failing.calls, client.calls) == (1, 1)
    assert turn.assistant_message.content == "Answer number 1."


@pytest.mark.asyncio
async def test_a_repeat_is_logged_without_his_words(db_conn: AsyncConnection) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    client = FakeClient()
    async with factory() as session:
        user = await _add_profile(session)
        service = BriefChatService(session)
        await service.ask(user, question=QUESTION, client=client, now=NOW)
        with capture_logs() as logs:
            await service.ask(
                user, question=QUESTION, client=client, now=NOW + timedelta(seconds=23)
            )

    [entry] = [line for line in logs if line["event"] == "coach_question_repeated"]
    assert entry["profile_id"] == str(user.id)
    assert entry["seconds_since_asked"] == 23
    assert entry["waited"] is False
    assert QUESTION not in str(logs)


# ---------------------------------------------------------------------------
# A repeat of a question still being answered: separate requests, separate connections
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture(loop_scope="session")
async def app_engine(db_engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    """An engine as the app builds it, so each request has a connection of its own."""
    engine = create_async_engine(
        os.environ["DATABASE_URL"],
        pool_size=3,
        max_overflow=0,
        pool_timeout=2,
        connect_args={"server_settings": {"search_path": "coach,public"}},
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(loop_scope="session")
async def asker(app_engine: AsyncEngine) -> AsyncIterator[Profile]:
    """A committed profile, removed with everything it said."""
    factory = async_sessionmaker(bind=app_engine, expire_on_commit=False)
    async with factory() as session:
        user = await _add_profile(session)
    try:
        yield user
    finally:
        async with factory() as session:
            await session.execute(delete(BriefMessage).where(BriefMessage.user_id == user.id))
            await session.execute(delete(Profile).where(Profile.id == user.id))
            await session.commit()


async def _request(
    engine: AsyncEngine, user: Profile, client: BriefChatClient, question: str = QUESTION
) -> brief_chat.BriefChatTurn:
    """One request: its own session, which has read the profile before the question is asked."""
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with factory() as session:
        player = await session.get(Profile, user.id)
        assert player is not None
        return await BriefChatService(session).ask(player, question=question, client=client)


async def _stored(engine: AsyncEngine, user: Profile) -> int:
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(BriefMessage).where(BriefMessage.user_id == user.id)
        )
        return count or 0


@pytest.mark.asyncio
async def test_a_repeat_while_it_is_being_answered_waits_for_that_answer(
    app_engine: AsyncEngine, asker: Profile
) -> None:
    """24 Nov 2026: the second arrived 23 seconds after the first, which took about 25 to answer."""
    client = HeldClient()
    with capture_logs() as logs:
        first = asyncio.create_task(_request(app_engine, asker, client))
        await asyncio.wait_for(client.writing.wait(), timeout=5)
        second = asyncio.create_task(_request(app_engine, asker, client))
        third = asyncio.create_task(_request(app_engine, asker, client))
        await asyncio.sleep(0.3)
        assert not second.done() and not third.done()

        client.release.set()
        turns = await asyncio.wait_for(asyncio.gather(first, second, third), timeout=5)

    assert client.calls == 1
    assert len({turn.assistant_message.id for turn in turns}) == 1
    assert await _stored(app_engine, asker) == 2
    repeats = [line for line in logs if line["event"] == "coach_question_repeated"]
    assert [line["waited"] for line in repeats] == [True, True]


@pytest.mark.asyncio
async def test_a_repeat_that_would_only_have_started_after_the_first_was_answered(
    app_engine: AsyncEngine, asker: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """24 Nov 2026, as it happened. The one-at-a-time limit on paid answers did not stop it.

    The second arrived while the first was being answered, spent a few seconds gathering what
    the coach is told, and reached that limit just after the first had finished.
    """
    first_answered = asyncio.Event()
    gathered = 0

    async def _gather(self: object, *args: object, **kwargs: object) -> ChatContext:
        nonlocal gathered
        gathered += 1
        if gathered > 1:
            await first_answered.wait()
        return ChatContext(app_state={})

    monkeypatch.setattr("src.services.brief_chat.ChatContextService.build", _gather)
    client = HeldClient()
    first = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.wait_for(client.writing.wait(), timeout=5)
    second = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.sleep(0.3)
    client.release.set()
    await asyncio.wait_for(first, timeout=5)
    first_answered.set()
    await asyncio.wait_for(second, timeout=5)

    assert client.calls == 1
    assert await _stored(app_engine, asker) == 2


@pytest.mark.asyncio
async def test_a_waiting_repeat_holds_no_database_connection(
    app_engine: AsyncEngine, asker: Profile
) -> None:
    """Decision #310: a queue of waiters, each holding a connection, once shut the app out."""
    client = HeldClient()
    first = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.wait_for(client.writing.wait(), timeout=5)
    answering = app_engine.pool.checkedout()  # type: ignore[attr-defined]
    repeats = [asyncio.create_task(_request(app_engine, asker, client)) for _ in range(5)]
    await asyncio.sleep(0.3)

    assert not any(repeat.done() for repeat in repeats)
    assert app_engine.pool.checkedout() == answering == 1  # type: ignore[attr-defined]

    client.release.set()
    await asyncio.wait_for(asyncio.gather(first, *repeats), timeout=5)
    assert client.calls == 1


@pytest.mark.asyncio
async def test_a_repeat_of_an_answer_that_fails_fails_too_and_pays_nothing(
    app_engine: AsyncEngine, asker: Profile
) -> None:
    client = HeldClient(error=AnthropicApiError("synthetic", reason="timeout", status_code=0))
    first = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.wait_for(client.writing.wait(), timeout=5)
    second = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.sleep(0.3)
    client.release.set()
    outcomes = await asyncio.wait_for(
        asyncio.gather(first, second, return_exceptions=True), timeout=5
    )

    assert isinstance(outcomes[0], AnthropicApiError)
    assert isinstance(outcomes[1], HTTPException)
    assert outcomes[1].status_code == 503
    # The words a rejected answer already uses: nothing new for Mark to read.
    assert outcomes[1].detail == "The coach couldn't answer just now. Please try again in a moment."
    assert client.calls == 1
    assert await _stored(app_engine, asker) == 0

    # And the question is not stuck: asked again, it is answered.
    retry = FakeClient()
    await _request(app_engine, asker, retry)
    assert retry.calls == 1
    assert await _stored(app_engine, asker) == 2


@pytest.mark.asyncio
async def test_a_different_question_while_one_is_answered_is_refused_as_before(
    app_engine: AsyncEngine, asker: Profile
) -> None:
    client = HeldClient()
    first = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.wait_for(client.writing.wait(), timeout=5)
    with pytest.raises(WorkloadBudgetExceeded):
        await _request(app_engine, asker, client, question="And Sunday's?")
    # The refused one ends without touching the one still being answered.
    assert question_being_answered(asker.id) == QUESTION
    client.release.set()
    await asyncio.wait_for(first, timeout=5)
    assert client.calls == 1


@pytest.mark.asyncio
async def test_a_request_cut_off_by_a_shutdown_lets_a_waiting_repeat_go(
    app_engine: AsyncEngine, asker: Profile
) -> None:
    client = HeldClient()
    first = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.wait_for(client.writing.wait(), timeout=5)
    second = asyncio.create_task(_request(app_engine, asker, client))
    await asyncio.sleep(0.3)
    first.cancel()
    outcomes = await asyncio.wait_for(
        asyncio.gather(first, second, return_exceptions=True), timeout=5
    )

    assert isinstance(outcomes[0], asyncio.CancelledError)
    assert isinstance(outcomes[1], HTTPException)
    assert await _stored(app_engine, asker) == 0


# ---------------------------------------------------------------------------
# What the conversation says is being answered
# ---------------------------------------------------------------------------


def _as(user: Profile, engine: AsyncEngine | AsyncConnection) -> None:
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    async def _session() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = _session


@pytest.mark.asyncio
async def test_the_conversation_says_which_question_is_being_answered(
    app_engine: AsyncEngine, asker: Profile
) -> None:
    held = HeldClient()

    async def _generate(self: object, **kwargs: object) -> str:
        return await held.generate(**kwargs)  # type: ignore[arg-type]

    _as(asker, app_engine)
    try:
        with patch("src.services.brief_chat.AnthropicBriefChatClient.generate", _generate):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                before = (await http.get("/api/v1/coach/messages")).json()
                asking = asyncio.create_task(
                    http.post("/api/v1/coach/messages", json={"question": f" {QUESTION} "})
                )
                await asyncio.wait_for(held.writing.wait(), timeout=5)
                during = (await http.get("/api/v1/coach/messages")).json()

                app.dependency_overrides[get_current_user] = lambda: _profile("Someone else")
                theirs = (await http.get("/api/v1/coach/messages")).json()
                app.dependency_overrides[get_current_user] = lambda: asker

                held.release.set()
                answered = await asyncio.wait_for(asking, timeout=5)
                after = (await http.get("/api/v1/coach/messages")).json()
    finally:
        app.dependency_overrides.clear()

    assert before["meta"]["answering"] is None
    assert during["meta"]["answering"] == QUESTION
    assert during["data"] == []
    # One person's question is never another's to see.
    assert theirs["meta"]["answering"] is None
    assert answered.status_code == 200, answered.text
    assert after["meta"]["answering"] is None
    assert [row["content"] for row in after["data"]] == [QUESTION, "Answer number 1."]


@pytest.mark.asyncio
async def test_a_question_that_has_stopped_being_answered_is_already_in_the_messages(
    app_engine: AsyncEngine, asker: Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not being answered and not stored means lost, so the phone offers it back to be sent again.

    The answer can land between the two reads, so what is being answered is read first: read
    last, it would say "nothing" about a question the messages were read too early to hold.
    """
    held = HeldClient()
    asking = asyncio.create_task(_request(app_engine, asker, held))
    await asyncio.wait_for(held.writing.wait(), timeout=5)
    read_messages = BriefChatService.thread

    async def _answer_lands_after_the_messages_are_read(
        self: BriefChatService, player: Profile, **kwargs: object
    ) -> brief_chat.ThreadPage:
        page = await read_messages(self, player, **kwargs)  # type: ignore[arg-type]
        held.release.set()
        await asyncio.wait_for(asking, timeout=5)
        return page

    monkeypatch.setattr(BriefChatService, "thread", _answer_lands_after_the_messages_are_read)
    _as(asker, app_engine)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            body = (await http.get("/api/v1/coach/messages")).json()
    finally:
        app.dependency_overrides.clear()

    assert body["data"] == []
    assert body["meta"]["answering"] == QUESTION


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", ["coach", "read"])
async def test_both_ways_of_asking_answer_a_repeat_once(
    db_conn: AsyncConnection, surface: str
) -> None:
    factory = async_sessionmaker(bind=db_conn, expire_on_commit=False)
    async with factory() as session:
        user = await _add_profile(session)
        read = await _add_read(session, user.id)
    url = "/api/v1/coach/messages" if surface == "coach" else f"/api/v1/briefs/{read.id}/messages"
    generate = AsyncMock(return_value="Answered once.")

    _as(user, db_conn)
    try:
        with patch("src.services.brief_chat.AnthropicBriefChatClient.generate", generate):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                first = await http.post(url, json={"question": QUESTION})
                again = await http.post(url, json={"question": QUESTION})
    finally:
        app.dependency_overrides.clear()

    assert first.status_code == again.status_code == 200, again.text
    assert first.json()["data"] == again.json()["data"]
    generate.assert_awaited_once()
