"""Public normalized postseason bracket endpoint."""

from datetime import timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response

from app.models.postseason import PostseasonBracket
from app.services.mlb_client import MLBStatsClient, get_mlb_client
from app.services.postseason.service import PostseasonService, get_postseason_service

router = APIRouter()


@router.get("/{year}", response_model=PostseasonBracket, response_model_by_alias=True)
async def get_postseason(
    year: Annotated[int, Path(ge=1903)],
    response: Response,
    client: Annotated[MLBStatsClient, Depends(get_mlb_client)],
    service: Annotated[PostseasonService, Depends(get_postseason_service)],
) -> PostseasonBracket:
    if year > service.clock().astimezone(timezone.utc).year:
        raise HTTPException(status_code=422, detail="Season must not exceed the current UTC year")
    response.headers["Cache-Control"] = "no-store"
    return await service.get_postseason(year, client)
