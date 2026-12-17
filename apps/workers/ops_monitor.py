from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from apps.core.app.db import SessionLocal
from apps.core.app.models.operations import ComponentHeartbeat, Incident
from apps.core.app.services.audit import append_audit
from apps.core.app.services.document_conflict_alerts import retry_document_conflict_alerts
from apps.core.app.services.incident_alerts import notify_incident, retry_incident_alerts


async def monitor_stale_components() -> None:
    while True:
        async with SessionLocal() as session:
            now = datetime.now(UTC)
            # This loop runs inside Core and only reaches here after a successful DB session.
            for component in ("core_api", "postgresql"):
                heartbeat = await session.get(ComponentHeartbeat, component)
                if heartbeat is None:
                    session.add(
                        ComponentHeartbeat(component=component, status="healthy", details={})
                    )
                else:
                    heartbeat.status = "healthy"
                    heartbeat.details = {}
                    heartbeat.last_seen_at = now
            rows = list((await session.scalars(select(ComponentHeartbeat))).all())
            for heartbeat in rows:
                key = f"stale:{heartbeat.component}"
                incident = await session.scalar(
                    select(Incident).where(Incident.dedupe_key == key).with_for_update()
                )
                if now - heartbeat.last_seen_at <= timedelta(minutes=2):
                    if incident is not None and incident.status != "resolved":
                        incident.status = "resolved"
                        incident.resolved_at = now
                        await append_audit(
                            session,
                            action="incident_auto_resolved",
                            object_type="incident",
                            object_id=str(incident.id),
                            metadata={
                                "component": heartbeat.component,
                                "kind": "heartbeat_recovered",
                            },
                            ip_or_channel="operations_monitor",
                        )
                    continue
                if incident is None:
                    incident = Incident(
                        dedupe_key=key,
                        component=heartbeat.component,
                        severity="high",
                        title=f"Mất heartbeat từ {heartbeat.component}",
                        details="Không nhận heartbeat trong hơn 2 phút.",
                        status="open",
                        occurrence_count=1,
                    )
                    session.add(incident)
                    await session.flush()
                    await append_audit(
                        session,
                        action="incident_created",
                        object_type="incident",
                        object_id=str(incident.id),
                        metadata={"component": heartbeat.component, "kind": "stale_heartbeat"},
                        ip_or_channel="operations_monitor",
                    )
                    await notify_incident(session, incident)
                elif incident.status == "resolved":
                    incident.status = "open"
                    incident.occurrence_count += 1
                    incident.last_seen_at = now
                    incident.resolved_at = None
                    await notify_incident(session, incident)
            await retry_incident_alerts(session)
            await retry_document_conflict_alerts(session)
            await session.commit()
        await asyncio.sleep(30)
