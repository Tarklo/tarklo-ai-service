"""One POST route per standalone agent: /v1/agents/<name>.

Request and response bodies are the agent's Input and Output models, so the OpenAPI spec
(and the Go client generated from it) has real types.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse

from app.agents.registry import AGENTS, AgentDef, AgentOutputError, run_agent
from app.providers.specs import ProviderError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/agents", tags=["agents"])

ERRORS = {
    503: {"description": "No model is available for this agent (code ai_unavailable)"},
    502: {"description": "The model answered in the wrong shape (code bad_model_output)"},
}


def unavailable(e: Exception) -> JSONResponse:
    log.warning("model unavailable: %s", e)
    return JSONResponse(status_code=503, content={"code": "ai_unavailable", "message": str(e)})


def bad_output(e: Exception) -> JSONResponse:
    log.warning("bad model output: %s", e)
    return JSONResponse(
        status_code=502,
        content={"code": "bad_model_output", "message": "The model's answer couldn't be read."},
    )


def _add_route(defn: AgentDef) -> None:
    Input = defn.input_model

    async def endpoint(
        payload: Input,  # type: ignore[valid-type]
        x_user_token: Annotated[str | None, Header()] = None,
    ):
        try:
            return await run_agent(defn.name, payload, user_token=x_user_token or "")
        except ProviderError as e:
            return unavailable(e)
        except AgentOutputError as e:
            return bad_output(e)

    router.add_api_route(
        f"/{defn.name}",
        endpoint,
        methods=["POST"],
        response_model=defn.output_model,
        response_model_by_alias=True,
        name=f"agent_{defn.name}",
        summary=defn.description,
        operation_id=f"run_{defn.name}",
        responses=ERRORS,
    )


for _defn in AGENTS.values():
    _add_route(_defn)
