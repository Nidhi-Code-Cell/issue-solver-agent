"""``GET /api/v1/audit``: the caller's own entries in the audit log."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from issue_solver.api.auth import PrincipalDep, csrf_guard
from issue_solver.api.dependencies import AuditDep
from issue_solver.api.limits import enforce_rate_limit
from issue_solver.api.schemas import AuditItem, AuditListResponse

router = APIRouter(
    prefix="/api/v1/audit",
    tags=["audit"],
    dependencies=[Depends(csrf_guard), Depends(enforce_rate_limit)],
)


@router.get("", response_model=AuditListResponse)
def list_audit_entries(
    audit: AuditDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditListResponse:
    """What *you* did that was recorded (sign-ins, runs started, approvals), newest first.

    With sign-in, only your own entries are ever returned; nobody can read another person's. In
    local mode there is one operator, so every entry is theirs.
    """
    entries, total = audit.list_entries(actor_user_id=principal.user_id, limit=limit, offset=offset)
    return AuditListResponse(items=[AuditItem.from_entry(entry) for entry in entries], total=total)
