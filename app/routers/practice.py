"""POST /v1/practice-sets: build a practice-set proposal with the practice graph."""

from typing import Annotated

from fastapi import APIRouter, Header

from app.agents.registry import AgentOutputError
from app.graphs.practice import PracticeProposal, PracticeRequest, build_practice_set
from app.providers.specs import ProviderError
from app.routers.agents import ERRORS, bad_output, unavailable

router = APIRouter(prefix="/v1", tags=["practice"])


@router.post(
    "/practice-sets",
    response_model=PracticeProposal,
    response_model_by_alias=True,
    operation_id="build_practice_set",
    responses=ERRORS,
)
async def create_practice_set(
    req: PracticeRequest,
    x_user_token: Annotated[str | None, Header()] = None,
    user_id: str = "system",
):
    """Plan, draft, check and review a practice set. Nothing is saved."""
    try:
        return await build_practice_set(req, user_id=user_id, user_token=x_user_token or "")
    except ProviderError as e:
        return unavailable(e)
    except AgentOutputError as e:
        return bad_output(e)
