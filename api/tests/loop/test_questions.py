import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tessa_api.db.models import User
from tessa_api.schemas.enums import UserRole
from tessa_api.services.question_answers import answers_block
from tests.bundle_fixtures import gracie_like_changed_zip
from tests.bundles.support import upload_zip
from tests.stage_two.support import CREATE_ISSUE, OPEN_ISSUES, SeededTarget
from tests.support import AuthHeaders, MakeUser

pytestmark = pytest.mark.integration

OPTIONS = ["Yes", "No"]


def questions_path(target_id: str) -> str:
    return f"/api/v1/targets/{target_id}/questions"


def question_path(question_id: str, action: str) -> str:
    return f"/api/v1/questions/{question_id}/{action}"


def error_code(response: httpx.Response) -> str:
    code: str = response.json()["error"]["code"]
    return code


async def ask(
    client: httpx.AsyncClient, headers: dict[str, str], seeded: SeededTarget, **fields: Any
) -> httpx.Response:
    body: dict[str, Any] = {
        "feature_id": OPEN_ISSUES,
        "text": "May a manager see the issues of another site?",
        "options": OPTIONS,
        **fields,
    }
    return await client.post(questions_path(seeded.target_id), json=body, headers=headers)


async def asked(
    client: httpx.AsyncClient, headers: dict[str, str], seeded: SeededTarget, **fields: Any
) -> dict[str, Any]:
    response = await ask(client, headers, seeded, **fields)
    assert response.status_code == 201, response.text
    question: dict[str, Any] = response.json()
    return question


async def answer(
    client: httpx.AsyncClient, headers: dict[str, str], question_id: str, **body: Any
) -> httpx.Response:
    return await client.put(question_path(question_id, "answer"), json=body, headers=headers)


@pytest.fixture
async def viewer_headers(make_user: MakeUser, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(UserRole.viewer))


async def test_a_member_asks_and_the_question_starts_round_one_of_the_bundle_version(
    client: httpx.AsyncClient,
    member: User,
    member_headers: dict[str, str],
    seeded: SeededTarget,
) -> None:
    question = await asked(client, member_headers, seeded)
    assert question["status"] == "open"
    assert question["round"] == 1
    assert question["bundle_id"] == seeded.bundle_id
    assert question["bundle_version"] == 1
    assert question["options"] == OPTIONS
    assert question["allow_free_answer"] is True
    assert question["asked_by"] == str(member.id)
    assert question["asked_by_name"] == member.name
    assert question["answer"] is None


async def test_the_feature_must_be_in_the_latest_valid_bundle(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    response = await ask(client, member_headers, seeded, feature_id="no.such.feature")
    assert response.status_code == 422
    assert error_code(response) == "unknown_feature"


@pytest.mark.parametrize(
    "options",
    [["Only one"], ["a", "b", "c", "d", "e"], ["Same", "same"], ["Fine", " "]],
)
async def test_two_to_four_different_options_are_required(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    seeded: SeededTarget,
    options: list[str],
) -> None:
    response = await ask(client, member_headers, seeded, options=options)
    assert response.status_code == 422
    assert error_code(response) == "validation_failed"


async def test_an_open_question_with_the_same_feature_and_text_is_refused(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    await asked(client, member_headers, seeded)
    again = await ask(client, member_headers, seeded)
    assert again.status_code == 409
    assert error_code(again) == "question_already_open"
    other_feature = await ask(client, member_headers, seeded, feature_id=CREATE_ISSUE)
    assert other_feature.status_code == 201


async def test_questions_posted_while_one_is_open_share_the_round(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    first = await asked(client, member_headers, seeded, text="First?")
    second = await asked(client, member_headers, seeded, text="Second?", feature_id=CREATE_ISSUE)
    assert (first["round"], second["round"]) == (1, 1)
    closed = await answer(client, member_headers, first["id"], choice="Yes")
    assert closed.status_code == 200
    still_round_one = await asked(client, member_headers, seeded, text="Third?")
    assert still_round_one["round"] == 1


async def test_a_new_round_opens_when_the_round_is_closed_and_the_fourth_is_refused(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    for expected_round in (1, 2, 3):
        question = await asked(client, member_headers, seeded, text=f"Question {expected_round}?")
        assert question["round"] == expected_round
        closed = await answer(client, member_headers, question["id"], choice="No")
        assert closed.status_code == 200, closed.text
    refused = await ask(client, member_headers, seeded, text="One more?")
    assert refused.status_code == 409
    assert error_code(refused) == "question_rounds_exhausted"


async def test_a_withdrawn_round_counts_as_closed(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    first = await asked(client, member_headers, seeded, text="First?")
    withdrawn = await client.post(question_path(first["id"], "withdraw"), headers=member_headers)
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "withdrawn"
    second = await asked(client, member_headers, seeded, text="Second?")
    assert second["round"] == 2


async def test_a_new_bundle_version_starts_its_rounds_again(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    for number in (1, 2, 3):
        question = await asked(client, member_headers, seeded, text=f"Question {number}?")
        await answer(client, member_headers, question["id"], choice="Yes")
    uploaded = await upload_zip(client, member_headers, gracie_like_changed_zip(seeded.token))
    assert uploaded.status_code == 201, uploaded.text
    fresh = await asked(client, member_headers, seeded, text="After the new version?")
    assert fresh["bundle_version"] == 2
    assert fresh["round"] == 1


async def test_an_answer_keeps_who_and_when(
    client: httpx.AsyncClient,
    member: User,
    member_headers: dict[str, str],
    seeded: SeededTarget,
) -> None:
    question = await asked(client, member_headers, seeded)
    response = await answer(
        client, member_headers, question["id"], choice="Yes", text="  Only for their own site  "
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answered"
    assert body["answer"]["choice"] == "Yes"
    assert body["answer"]["text"] == "Only for their own site"
    assert body["answer"]["answered_by"] == str(member.id)
    assert body["answer"]["answered_by_name"] == member.name
    assert body["answer"]["answered_at"]


async def test_an_answer_must_follow_the_question(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    question = await asked(client, member_headers, seeded)
    empty = await answer(client, member_headers, question["id"])
    assert empty.status_code == 422
    outside = await answer(client, member_headers, question["id"], choice="Maybe")
    assert outside.status_code == 422
    too_long = await answer(client, member_headers, question["id"], text="x" * 2001)
    assert too_long.status_code == 422
    fixed = await asked(client, member_headers, seeded, text="Pick one", allow_free_answer=False)
    free = await answer(client, member_headers, fixed["id"], text="Something else")
    assert free.status_code == 422
    picked = await answer(client, member_headers, fixed["id"], choice="No")
    assert picked.status_code == 200


async def test_only_an_open_question_can_be_answered_or_withdrawn(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    question = await asked(client, member_headers, seeded)
    assert (await answer(client, member_headers, question["id"], choice="Yes")).status_code == 200
    again = await answer(client, member_headers, question["id"], choice="No")
    assert again.status_code == 409
    assert error_code(again) == "question_not_open"
    withdraw = await client.post(question_path(question["id"], "withdraw"), headers=member_headers)
    assert withdraw.status_code == 409
    missing = await answer(client, member_headers, str(uuid.uuid4()), choice="Yes")
    assert missing.status_code == 404


async def test_a_viewer_reads_but_neither_asks_nor_answers(
    client: httpx.AsyncClient,
    member_headers: dict[str, str],
    viewer_headers: dict[str, str],
    seeded: SeededTarget,
) -> None:
    question = await asked(client, member_headers, seeded)
    assert (await ask(client, viewer_headers, seeded, text="Mine?")).status_code == 403
    assert (await answer(client, viewer_headers, question["id"], choice="Yes")).status_code == 403
    withdraw = await client.post(question_path(question["id"], "withdraw"), headers=viewer_headers)
    assert withdraw.status_code == 403
    listed = await client.get(questions_path(seeded.target_id), headers=viewer_headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [question["id"]]


async def test_the_list_is_newest_first_and_filters_by_status_and_feature(
    client: httpx.AsyncClient, member_headers: dict[str, str], seeded: SeededTarget
) -> None:
    first = await asked(client, member_headers, seeded, text="First?")
    second = await asked(client, member_headers, seeded, text="Second?", feature_id=CREATE_ISSUE)
    await answer(client, member_headers, first["id"], choice="Yes")
    path = questions_path(seeded.target_id)
    everything = await client.get(path, params={"include_total": "true"}, headers=member_headers)
    assert [item["id"] for item in everything.json()["items"]] == [second["id"], first["id"]]
    assert everything.json()["total"] == 2
    answered = await client.get(path, params={"status": "answered"}, headers=member_headers)
    assert [item["id"] for item in answered.json()["items"]] == [first["id"]]
    both = await client.get(path, params={"status": ["answered", "open"]}, headers=member_headers)
    assert len(both.json()["items"]) == 2
    by_feature = await client.get(path, params={"feature_id": CREATE_ISSUE}, headers=member_headers)
    assert [item["id"] for item in by_feature.json()["items"]] == [second["id"]]


async def test_the_answers_block_is_empty_without_an_answer_and_names_each_answer(
    client: httpx.AsyncClient,
    member: User,
    member_headers: dict[str, str],
    db_app: FastAPI,
    seeded: SeededTarget,
) -> None:
    target_id = uuid.UUID(seeded.target_id)
    question = await asked(client, member_headers, seeded)
    async with db_app.state.session_factory() as session:
        assert await answers_block(session, target_id) == ""
    await answer(client, member_headers, question["id"], choice="Yes", text="Own site only")
    async with db_app.state.session_factory() as session:
        block = await answers_block(session, target_id)
    assert f"Question {question['id']}: {question['text']} (feature {OPEN_ISSUES})" in block
    assert f"Answer by {member.name} on " in block
    assert block.endswith("Yes - Own site only")
