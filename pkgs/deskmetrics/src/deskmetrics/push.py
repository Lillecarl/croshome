"""Pushing samples to VictoriaMetrics' Prometheus import."""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger("deskmetrics")


async def push(client: httpx.AsyncClient, url: str, body: str, failing: bool) -> bool:
    """Whether it failed. Logs only the first failure of a run of them."""
    try:
        response = await client.post(url, content=body)
        response.raise_for_status()
    except httpx.HTTPError as error:
        if not failing:
            log.warning(
                "cannot push to %s: %s; dropping samples until it works", url, error
            )
        return True
    if failing:
        log.warning("pushing again")
    return False
