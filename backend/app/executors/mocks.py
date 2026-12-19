"""Mock executors for every external service (EXECUTOR_MODE=mock). No network calls."""

from __future__ import annotations

import logging

from app.db.enums import ActionType
from app.executors.base import ExecutionContext, ExecutionResult, Executor
from app.schemas.actions import ActionPayload

logger = logging.getLogger(__name__)


class MockExecutor(Executor[ActionPayload]):
    """Returns a reference derived from the idempotency key, so repeats are identical."""

    def __init__(self, action_type: ActionType) -> None:
        self._action_type = action_type

    def execute(self, ctx: ExecutionContext, payload: ActionPayload) -> ExecutionResult:
        """Pretend to run the action."""
        reference = f"mock-{self._action_type.value}-{ctx.idempotency_key[:12]}"
        logger.info("mock execute %s -> %s", self._action_type.value, reference)
        return ExecutionResult(reference, {"mock": True})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Pretend to undo the action."""
        logger.info("mock undo %s", result.external_ref)


class NoActionExecutor(Executor[ActionPayload]):
    """no_action: records that nothing was done."""

    def execute(self, ctx: ExecutionContext, payload: ActionPayload) -> ExecutionResult:
        """Do nothing."""
        return ExecutionResult("none")

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Nothing to undo."""
