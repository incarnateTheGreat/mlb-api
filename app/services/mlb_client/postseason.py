"""Raw postseason transport through the existing pooled, verified v1 client."""

from typing import Any

from .base import BaseMLBClient


class PostseasonMixin(BaseMLBClient):
    async def get_postseason_series(self, year: int) -> dict[str, Any]:
        return await self._get(
            "/schedule/postseason/series",
            params={"sportId": 1, "season": year, "hydrate": "linescore"},
        )
