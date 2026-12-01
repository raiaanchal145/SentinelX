"""Auto-incident rule gates + incident_alerts idempotency (S8a).

Revision ID: f3a4b5c6d7e8
Revises: f1a2b3c4d5e6
Create Date: 2026-12-01

- organization_settings gains auto_incident_threshold (event_severity
  enum, reusing the existing type -- create_type=False, the house
  pattern: CREATE TYPE would fail against the type alembic already
  created) and auto_incident_min_confidence (float; the 0..1 range is
  enforced at the application layer, same as auto_ticket_min_confidence
  already is -- no CHECK constraint here). Both nullable, mirroring the
  existing auto_ticket_threshold / auto_ticket_min_confidence pair:
  NULL on one column means that half of the new feature's gate is
  off (checked no further), both NULL disables auto-incident entirely
  for the organization (fail closed). See docs/DECISIONS.md "S8a
  Auto-incident rule" for why this prompt's own half-off wording was
  kept even though the EXISTING auto_ticket_eligible() code actually
  requires both of ITS columns to be set (a pre-existing doc/code
  drift this migration does not touch).

- incident_alerts gets a new UNIQUE index on alert_id alone. The
  table's existing primary key is (incident_id, alert_id) -- it only
  stops the same alert being linked twice to the SAME incident, not
  linked to two DIFFERENT incidents. Auto-incident's own idempotency
  needs a real DB-level guarantee ("reprocessing the same alert never
  makes a second incident", tested under a concurrent race), and this
  also closes a latent gap in the existing manual
  POST /incidents/from-alerts flow: today it only blocks reusing an
  alert once its status reaches CONVERTED (which only happens when an
  incident it's linked to is later resolved/closed) -- nothing stopped
  two still-open incidents from both claiming the same NEW/TRIAGED
  alert before this. No existing test exercises that case. See
  docs/DECISIONS.md "S8a Auto-incident rule".
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f3a4b5c6d7e8"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organization_settings",
        sa.Column(
            "auto_incident_threshold",
            postgresql.ENUM(
                "critical", "high", "medium", "low", "info",
                name="event_severity",
                create_type=False,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "organization_settings",
        sa.Column("auto_incident_min_confidence", sa.Float(), nullable=True),
    )
    op.create_index(
        "uq_incident_alerts_alert_id",
        "incident_alerts",
        ["alert_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_incident_alerts_alert_id", table_name="incident_alerts")
    op.drop_column("organization_settings", "auto_incident_min_confidence")
    op.drop_column("organization_settings", "auto_incident_threshold")
