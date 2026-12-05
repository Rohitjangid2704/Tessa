import asyncio
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from tessa_api.deps import SessionDep, SettingsDep, ViewerUser
from tessa_api.errors import error_responses, json_error_responses
from tessa_api.schemas.evidence_pack import EvidencePack
from tessa_api.schemas.reports import (
    REPORT_HTML_CONTENT_SECURITY_POLICY,
    REPORT_HTML_CONTENT_TYPE_OPTIONS,
)
from tessa_api.services.evidence_pack import build_evidence_pack, evidence_pack_html_headers
from tessa_api.services.evidence_pack_html import render_evidence_html
from tessa_api.services.pagination import UnknownQueryRejected
from tessa_api.services.reports import list_measured_scenarios

router = APIRouter(tags=["evidence-pack"])


@router.get(
    "/runs/{run_id}/evidence-pack",
    response_model=EvidencePack,
    summary="Evidence pack of a finished run: gate decision, trust, traceability, failures with "
    "their explanations and known gaps",
    responses=error_responses(401, 403, 404, 409, 422),
    dependencies=[UnknownQueryRejected],
)
async def read_evidence_pack(run_id: UUID, user: ViewerUser, session: SessionDep) -> EvidencePack:
    return await build_evidence_pack(session, run_id)


@router.get(
    "/runs/{run_id}/evidence-pack.html",
    response_class=HTMLResponse,
    summary="Printable HTML evidence pack of a finished run; embeds text of the system under "
    "test, so it is served sandboxed",
    responses={
        200: {
            "description": "HTML document served with Content-Security-Policy sandbox",
            "content": {"text/html": {"schema": {"type": "string"}}},
            "headers": {
                "Content-Security-Policy": {
                    "description": REPORT_HTML_CONTENT_SECURITY_POLICY,
                    "schema": {"type": "string"},
                },
                "X-Content-Type-Options": {
                    "description": REPORT_HTML_CONTENT_TYPE_OPTIONS,
                    "schema": {"type": "string"},
                },
                "Content-Disposition": {
                    "description": 'inline; filename="run-{run_id}-evidence-pack.html"',
                    "schema": {"type": "string"},
                },
            },
        },
        **json_error_responses(401, 403, 404, 409, 422),
    },
    dependencies=[UnknownQueryRejected],
)
async def read_evidence_pack_html(
    run_id: UUID, user: ViewerUser, session: SessionDep, settings: SettingsDep
) -> HTMLResponse:
    pack = await build_evidence_pack(session, run_id)
    measured = await list_measured_scenarios(session, run_id)
    html = await asyncio.to_thread(render_evidence_html, pack, settings.report_base_url, measured)
    return HTMLResponse(html, headers=evidence_pack_html_headers(run_id))
