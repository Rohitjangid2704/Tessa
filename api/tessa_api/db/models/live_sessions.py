import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from tessa_api.db.base import Base
from tessa_api.db.models.runs import MONEY, ZERO
from tessa_api.db.types import StrEnumType
from tessa_api.ids import new_id
from tessa_api.schemas.live_sessions import (
    LiveClaimStatus,
    LiveSessionKind,
    LiveSessionStatus,
    LiveStepKind,
)

CLAIM_STATUS_NONE = sql_text("'none'")


class LiveSessionRow(Base):
    __tablename__ = "live_sessions"
    __table_args__ = (
        CheckConstraint("kind IN ('browser', 'chat')", name="kind"),
        CheckConstraint(
            "status IN ('open', 'finished', 'failed', 'expired', 'capped')", name="status"
        ),
        CheckConstraint(
            "claim_status IN ('confirmed', 'not_confirmed', 'none')", name="claim_status"
        ),
        Index("ix_live_sessions_target_id_status", "target_id", "status"),
        Index("ix_live_sessions_created_by_status", "created_by", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("targets.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    kind: Mapped[LiveSessionKind] = mapped_column(StrEnumType(LiveSessionKind))
    role: Mapped[str] = mapped_column(Text)
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[LiveSessionStatus] = mapped_column(StrEnumType(LiveSessionStatus))
    max_actions: Mapped[int] = mapped_column(Integer)
    max_minutes: Mapped[int] = mapped_column(Integer)
    max_cost_usd: Mapped[Decimal] = mapped_column(MONEY)
    actions_used: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    cost_usd: Mapped[Decimal] = mapped_column(MONEY, server_default=ZERO)
    deadline_at: Mapped[datetime]
    last_url: Mapped[str | None] = mapped_column(Text, default=None)
    workflow_id: Mapped[str] = mapped_column(Text, unique=True)
    claim: Mapped[str | None] = mapped_column(Text, default=None)
    claim_status: Mapped[LiveClaimStatus] = mapped_column(
        StrEnumType(LiveClaimStatus), server_default=CLAIM_STATUS_NONE
    )
    finding_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("findings.id", ondelete="SET NULL"), default=None
    )
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scenarios.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(default=None)


class LiveSessionStepRow(Base):
    __tablename__ = "live_session_steps"
    __table_args__ = (
        CheckConstraint("kind IN ('action', 'turn')", name="kind"),
        UniqueConstraint("session_id", "index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("live_sessions.id", ondelete="CASCADE")
    )
    index: Mapped[int] = mapped_column(Integer)
    kind: Mapped[LiveStepKind] = mapped_column(StrEnumType(LiveStepKind))
    summary: Mapped[str] = mapped_column(Text)
    ok: Mapped[bool]
    url: Mapped[str | None] = mapped_column(Text, default=None)
    at: Mapped[datetime]
