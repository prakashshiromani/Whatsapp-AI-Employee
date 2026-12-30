"""Audit3-C 30 Dec 2026: duplicate service ke variant bhi band.

"Hair-Spa"/"Hair Spa", "Massage."/"Massage" aur zero-width
character wala naam ek hi service hai. App guard
(audit2_core.norm_service_name) pehla sach hai; ye migration
DB unique index ko usi norm ke kareeb laati hai taaki race par
bhi duplicate live service na bane. Pehle se maujood variant
duplicate me sabse purani live keeper rahegi, baaki superseded
(audit2_20261230 wala hi bartav: staff-mapping keeper par copy,
appointment history duplicate par hi rehti hai).

Revision ID: audit3c_20261230
Revises: audit2_20261230
"""
import sqlalchemy as sa
from alembic import op

revision = "audit3c_20261230"
down_revision = "helpbotchat20261230"
branch_labels = None
depends_on = None

# models.py wala hi expression — drift na ho.
_NORM = (
    r"trim(regexp_replace(regexp_replace("
    r"regexp_replace(lower(name), "
    r"E'[\u200b\u200c\u200d\u2060\ufeff\u00ad]', '', 'g'), "
    r"E'[-_/\\\\.,;:!?()\\[\\]{}''\"`~@#$%^&*+=|<>"
    r"\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u00b7\u00a0]+', "
    r"' ', 'g'), '\s+', ' ', 'g'))"
)
_OLD_NORM = r"regexp_replace(lower(trim(name)), '\s+', ' ', 'g')"


def upgrade() -> None:
    # Variant duplicate pehle saaf karo, warna naya index
    # bante hi fail hoga. Keeper sabse purani live row.
    op.execute(
        f"""
        WITH ranked AS (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY business_id, {_NORM}
                       ORDER BY id ASC) AS rn,
                   FIRST_VALUE(id) OVER (
                       PARTITION BY business_id, {_NORM}
                       ORDER BY id ASC) AS keeper_id
            FROM services WHERE status = 'live'
        )
        INSERT INTO staff_services (staff_id, service_id)
        SELECT ss.staff_id, r.keeper_id
        FROM staff_services ss
        JOIN ranked r ON r.id = ss.service_id
        WHERE r.rn > 1
        ON CONFLICT (staff_id, service_id) DO NOTHING
        """
    )
    op.execute(
        f"""
        UPDATE services s SET status = 'superseded'
        FROM (
            SELECT id, ROW_NUMBER() OVER (
                PARTITION BY business_id, {_NORM}
                ORDER BY id ASC) AS rn
            FROM services WHERE status = 'live'
        ) dup
        WHERE s.id = dup.id AND dup.rn > 1
        """
    )
    op.drop_index(
        "uq_services_business_name_live",
        table_name="services",
        postgresql_where=sa.text("status = 'live'"),
    )
    op.create_index(
        "uq_services_business_name_live",
        "services",
        ["business_id", sa.text(_NORM)],
        unique=True,
        postgresql_where=sa.text("status = 'live'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_services_business_name_live",
        table_name="services",
        postgresql_where=sa.text("status = 'live'"),
    )
    op.create_index(
        "uq_services_business_name_live",
        "services",
        ["business_id", sa.text(_OLD_NORM)],
        unique=True,
        postgresql_where=sa.text("status = 'live'"),
    )
