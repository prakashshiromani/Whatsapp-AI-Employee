"""Human handoff service (TRD §7, database.md §3.10)."""
from sqlalchemy import inspect as _sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Business, Conversation, Customer, Handoff


async def refresh_identity_map(db: AsyncSession) -> None:
    """Rollback/savepoint-rollback ke baad expired object taaza karo.

    Rollback session ke SAARE loaded object expire kar deta hai —
    caller ke paas rakhe business/customer/conversation bhi. Agle
    turn par unka sync attribute read (business.id, cust.id)
    MissingGreenlet deta hai (fix61 Batch 1 ke 3 fail: g32,
    addon_choice STOP, f7 handoff guard). Rollback ke turant baad
    persistent expired object refresh kar do taaki caller ke object
    phir se padhe ja sakein. Row DB se gayab ho to wo object chhod
    do — uska sync read waise bhi sach nahi dega.
    """
    for obj in list(db.sync_session.identity_map.values()):
        state = _sa_inspect(obj)
        if state.persistent and not state.deleted and state.expired_attributes:
            try:
                await db.refresh(obj)
            except Exception:
                pass


async def rollback_and_refresh(db: AsyncSession, *, force: bool = False) -> bool:
    """Session poison ho tabhi rollback; rollback ho to refresh bhi.

    PG checkpointer fail hone ka matlab DB session kharab hai ye
    nahi hai. Healthy session par bina wajah rollback karne se
    caller ke saare object expire ho jate hain aur agla turn
    MissingGreenlet par girta hai. Poison ka nishan hai:
    transaction chal raha hai par is_active False hai (flush fail
    ke baad wala PendingRollbackError haal). force=True aadhe
    chale turn ke liye hai jahan uncommitted writes phenkne hi
    hain — wahan bhi rollback ke baad refresh hoga.
    """
    sync_session = db.sync_session
    poisoned = sync_session.in_transaction() and not sync_session.is_active
    if not force and not poisoned:
        return False
    await db.rollback()
    await refresh_identity_map(db)
    return True


async def request_handoff(
    db: AsyncSession,
    *,
    conversation_id: int,
    reason: str,
    summary: str,
) -> Handoff:
    """Create a handoff ticket and pause bot on the conversation."""
    handoff = Handoff(
        conversation_id=conversation_id,
        reason=reason,
        summary=summary,
        status="open",
    )
    db.add(handoff)
    conv = await db.get(Conversation, conversation_id)
    if conv is not None:
        conv.status = "human"
    await db.flush()
    # M6 Step 3: handoff bante hi owner alert (notifications toggle gate
    # karega — band ho to alert record nahi banta).
    if conv is not None:
        cust = await db.get(Customer, conv.customer_id)
        if cust is not None:
            biz = await db.get(Business, cust.business_id)
            if biz is not None:
                from app.services.approval import record_owner_alert

                # Alert fail ho to session poison nahi hoga
                # (PendingRollbackError agle turn par) — savepoint
                # rollback, handoff row phir bhi commit hoga.
                # Plain id pehle pakdo aur biz taaza karo:
                # record_owner_alert business.settings/id sync
                # padhta hai, expired biz par MissingGreenlet aayega.
                _handoff_id = int(handoff.id)
                _cust_id = int(cust.id)
                await db.refresh(biz)
                try:
                    async with db.begin_nested():
                        await record_owner_alert(
                            db,
                            business=biz,
                            kind="handoff",
                            details={"handoff_id": _handoff_id, "reason": reason},
                            customer_id=_cust_id,
                        )
                except Exception:
                    # Savepoint rollback ne saare object expire
                    # kar diye — caller ke object taaza karo warna
                    # agla turn MissingGreenlet par girega.
                    await refresh_identity_map(db)
    await db.commit()
    await db.refresh(handoff)
    return handoff
