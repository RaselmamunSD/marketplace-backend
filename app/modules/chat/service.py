import re

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import utcnow
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationAppError,
)
from app.modules.auth.models import User
from app.modules.chat.models import ChatBlock, ChatReport, Conversation, Message, Offer
from app.modules.chat.ws_manager import ws_manager
from app.modules.listings.models import Listing

ABUSE_LINK_RE = re.compile(r"(send\s*otp|advance\s*bkash|অগ্রিম\s*বিকাশ|ওটিপি\s*দিন)", re.IGNORECASE)


def _assert_participant(conv: Conversation, user_id: str) -> None:
    if user_id not in (conv.buyer_id, conv.seller_id):
        raise ForbiddenError("PERMISSION_DENIED", "You are not a participant in this conversation.")


async def _get_conv_or_404(db: AsyncSession, conv_id: str) -> Conversation:
    conv = await db.get(Conversation, conv_id)
    if conv is None:
        raise NotFoundError("CONVERSATION_NOT_FOUND", "Conversation not found.")
    return conv


async def _is_blocked(db: AsyncSession, user_a: str, user_b: str) -> bool:
    row = await db.scalar(
        select(ChatBlock).where(
            or_(
                and_(ChatBlock.blocker_id == user_a, ChatBlock.blocked_id == user_b),
                and_(ChatBlock.blocker_id == user_b, ChatBlock.blocked_id == user_a),
            )
        )
    )
    return row is not None


def serialize_offer(offer: Offer | None) -> dict | None:
    if offer is None:
        return None
    return {
        "id": offer.id,
        "conversation_id": offer.conversation_id,
        "listing_id": offer.listing_id,
        "sender_id": offer.sender_id,
        "buyer_id": offer.buyer_id,
        "seller_id": offer.seller_id,
        "parent_offer_id": offer.parent_offer_id,
        "amount_bdt": float(offer.amount_bdt),
        "note": offer.note,
        "status": offer.status,
        "created_at": offer.created_at.isoformat(),
    }


def serialize_message(msg: Message, offer: Offer | None = None) -> dict:
    return {
        "id": msg.id,
        "conversation_id": msg.conversation_id,
        "sender_id": msg.sender_id,
        "message_type": msg.message_type,
        "body": msg.body,
        "client_msg_id": msg.client_msg_id,
        "reply_to_id": msg.reply_to_id,
        "offer": serialize_offer(offer),
        "read_at": msg.read_at.isoformat() if msg.read_at else None,
        "created_at": msg.created_at.isoformat(),
    }


async def get_or_create_conversation(db: AsyncSession, buyer_id: str, listing_id: str) -> dict:
    listing = await db.get(Listing, listing_id)
    if listing is None or listing.deleted_at is not None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")
    if listing.seller_id == buyer_id:
        raise ConflictError("CANNOT_CHAT_SELF", "You cannot start a chat on your own listing.")
    if await _is_blocked(db, buyer_id, listing.seller_id):
        raise ForbiddenError("USER_BLOCKED", "Messaging between these accounts is blocked.")

    conv = await db.scalar(
        select(Conversation).where(
            Conversation.listing_id == listing.id, Conversation.buyer_id == buyer_id
        )
    )
    if conv is None:
        conv = Conversation(
            listing_id=listing.id,
            buyer_id=buyer_id,
            seller_id=listing.seller_id,
            status="active",
        )
        db.add(conv)
        await db.commit()
        await db.refresh(conv)
    return await _serialize_conversation(db, conv, buyer_id)


async def _serialize_conversation(db: AsyncSession, conv: Conversation, viewer_id: str) -> dict:
    peer_id = conv.seller_id if viewer_id == conv.buyer_id else conv.buyer_id
    peer = await db.get(User, peer_id)
    listing = await db.get(Listing, conv.listing_id)
    last_msg = await db.scalar(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    unread = (
        await db.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.conversation_id == conv.id,
                Message.sender_id != viewer_id,
                Message.read_at.is_(None),
            )
        )
    ) or 0
    return {
        "id": conv.id,
        "listing_id": conv.listing_id,
        "listing_title": listing.title if listing else "(Deleted)",
        "listing_slug": listing.slug if listing else None,
        "listing_price_bdt": float(listing.price_bdt) if listing and listing.price_bdt is not None else None,
        "listing_thumb_url": listing.images[0].thumb_url if listing and listing.images else None,
        "buyer_id": conv.buyer_id,
        "seller_id": conv.seller_id,
        "peer": {
            "id": peer_id,
            "full_name": peer.profile.full_name if peer and peer.profile else "User",
            "online": ws_manager.is_online(peer_id),
        },
        "last_message": last_msg.body if last_msg else None,
        "last_message_at": conv.last_message_at.isoformat() if conv.last_message_at else conv.created_at.isoformat(),
        "unread_count": unread,
        "status": conv.status,
    }


async def list_conversations(db: AsyncSession, user_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(Conversation)
            .where(or_(Conversation.buyer_id == user_id, Conversation.seller_id == user_id))
            .order_by(Conversation.last_message_at.desc().nullslast(), Conversation.created_at.desc())
        )
    ).all()
    return [await _serialize_conversation(db, c, user_id) for c in rows]


async def list_messages(db: AsyncSession, conv_id: str, user_id: str, limit: int = 50) -> list[dict]:
    conv = await _get_conv_or_404(db, conv_id)
    _assert_participant(conv, user_id)
    rows = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conv_id)
            .order_by(Message.created_at.asc())
            .limit(limit)
        )
    ).all()
    results = []
    for m in rows:
        offer = await db.get(Offer, m.offer_id) if m.offer_id else None
        results.append(serialize_message(m, offer))
    return results


async def send_message(
    db: AsyncSession,
    *,
    conv_id: str,
    sender_id: str,
    body: str,
    message_type: str = "text",
    client_msg_id: str | None = None,
    reply_to_id: str | None = None,
) -> dict:
    conv = await _get_conv_or_404(db, conv_id)
    _assert_participant(conv, sender_id)
    peer_id = conv.seller_id if sender_id == conv.buyer_id else conv.buyer_id
    if await _is_blocked(db, sender_id, peer_id):
        raise ForbiddenError("USER_BLOCKED", "Cannot send message: user is blocked.")
    if ABUSE_LINK_RE.search(body):
        raise ValidationAppError(
            "MESSAGE_FLAGGED", "Message blocked for potential phishing or OTP request."
        )

    if client_msg_id:
        existing = await db.scalar(
            select(Message).where(
                Message.conversation_id == conv_id,
                Message.sender_id == sender_id,
                Message.client_msg_id == client_msg_id,
            )
        )
        if existing is not None:
            return serialize_message(existing)

    now = utcnow()
    msg = Message(
        conversation_id=conv_id,
        sender_id=sender_id,
        message_type=message_type,
        body=body.strip(),
        client_msg_id=client_msg_id,
        reply_to_id=reply_to_id,
    )
    db.add(msg)
    conv.last_message_at = now
    await db.commit()
    await db.refresh(msg)
    payload = serialize_message(msg)
    await ws_manager.broadcast_to_users(
        [conv.buyer_id, conv.seller_id],
        {"type": "message.new", "data": payload},
    )
    try:
        from app.modules.notifications.service import notify_user

        await notify_user(
            db,
            user_id=peer_id,
            event_type="message.new",
            title="নতুন মেসেজ এসেছে",
            body=msg.body[:120],
            link_url="/messages",
            data={"conversation_id": conv_id, "message_id": msg.id},
        )
    except Exception:
        pass
    return payload


async def mark_conversation_read(db: AsyncSession, conv_id: str, reader_id: str) -> dict:
    conv = await _get_conv_or_404(db, conv_id)
    _assert_participant(conv, reader_id)
    now = utcnow()
    await db.execute(
        update(Message)
        .where(
            Message.conversation_id == conv_id,
            Message.sender_id != reader_id,
            Message.read_at.is_(None),
        )
        .values(read_at=now)
    )
    await db.commit()
    await ws_manager.broadcast_to_users(
        [conv.buyer_id, conv.seller_id],
        {
            "type": "message.read",
            "data": {"conversation_id": conv_id, "reader_id": reader_id, "read_at": now.isoformat()},
        },
    )
    return {"read": True}


async def create_offer(
    db: AsyncSession, *, conv_id: str, sender_id: str, amount_bdt: float, note: str | None = None
) -> dict:
    conv = await _get_conv_or_404(db, conv_id)
    _assert_participant(conv, sender_id)
    peer_id = conv.seller_id if sender_id == conv.buyer_id else conv.buyer_id
    if await _is_blocked(db, sender_id, peer_id):
        raise ForbiddenError("USER_BLOCKED", "Cannot make offer: user is blocked.")

    offer = Offer(
        conversation_id=conv.id,
        listing_id=conv.listing_id,
        sender_id=sender_id,
        buyer_id=conv.buyer_id,
        seller_id=conv.seller_id,
        amount_bdt=amount_bdt,
        note=note,
        status="pending",
    )
    db.add(offer)
    await db.flush()
    msg = Message(
        conversation_id=conv.id,
        sender_id=sender_id,
        message_type="offer",
        body=f"Offer: ৳ {int(amount_bdt):,}",
        offer_id=offer.id,
    )
    db.add(msg)
    conv.last_message_at = utcnow()
    await db.commit()
    await db.refresh(msg)
    await db.refresh(offer)
    payload = serialize_message(msg, offer)
    await ws_manager.broadcast_to_users(
        [conv.buyer_id, conv.seller_id],
        {"type": "message.new", "data": payload},
    )
    try:
        from app.modules.notifications.service import notify_user

        await notify_user(
            db,
            user_id=peer_id,
            event_type="offer.new",
            title="নতুন দামের অফার",
            body=f"একটি নতুন অফার এসেছে: ৳ {int(amount_bdt):,}",
            link_url="/messages",
            data={"conversation_id": conv.id, "offer_id": offer.id},
        )
    except Exception:
        pass
    return payload


async def respond_to_offer(
    db: AsyncSession,
    *,
    offer_id: str,
    actor_id: str,
    action: str,
    counter_amount_bdt: float | None = None,
    note: str | None = None,
) -> dict:
    offer = await db.get(Offer, offer_id)
    if offer is None:
        raise NotFoundError("OFFER_NOT_FOUND", "Offer not found.")
    if actor_id not in (offer.buyer_id, offer.seller_id):
        raise ForbiddenError("PERMISSION_DENIED", "Not a participant in this offer.")
    if offer.status != "pending":
        raise ConflictError("INVALID_OFFER_STATE", f"Offer is already {offer.status}.")

    if action == "withdraw":
        if offer.sender_id != actor_id:
            raise ForbiddenError("PERMISSION_DENIED", "Only the offer sender can withdraw it.")
        offer.status = "withdrawn"
        await db.commit()
        out = serialize_offer(offer)
    elif action in ("accept", "reject"):
        if offer.sender_id == actor_id:
            raise ForbiddenError("PERMISSION_DENIED", "You cannot accept or reject your own offer.")
        offer.status = "accepted" if action == "accept" else "rejected"
        await db.commit()
        out = serialize_offer(offer)
    elif action == "counter":
        if offer.sender_id == actor_id:
            raise ForbiddenError("PERMISSION_DENIED", "Wait for counterparty before countering.")
        if not counter_amount_bdt:
            raise ValidationAppError("COUNTER_AMOUNT_REQUIRED", "counter_amount_bdt is required.")
        offer.status = "counteroffer"
        new_offer = Offer(
            conversation_id=offer.conversation_id,
            listing_id=offer.listing_id,
            sender_id=actor_id,
            buyer_id=offer.buyer_id,
            seller_id=offer.seller_id,
            parent_offer_id=offer.id,
            amount_bdt=counter_amount_bdt,
            note=note,
            status="pending",
        )
        db.add(new_offer)
        await db.flush()
        msg = Message(
            conversation_id=offer.conversation_id,
            sender_id=actor_id,
            message_type="offer",
            body=f"Counteroffer: ৳ {int(counter_amount_bdt):,}",
            offer_id=new_offer.id,
        )
        db.add(msg)
        await db.commit()
        await db.refresh(msg)
        await db.refresh(new_offer)
        await ws_manager.broadcast_to_users(
            [offer.buyer_id, offer.seller_id],
            {"type": "message.new", "data": serialize_message(msg, new_offer)},
        )
        out = serialize_offer(new_offer)
    else:
        raise ValidationAppError("INVALID_ACTION", "Unsupported offer action.")

    await ws_manager.broadcast_to_users(
        [offer.buyer_id, offer.seller_id],
        {"type": "offer.updated", "data": serialize_offer(offer)},
    )
    assert out is not None
    return out


async def block_peer(db: AsyncSession, conv_id: str, user_id: str) -> dict:
    conv = await _get_conv_or_404(db, conv_id)
    _assert_participant(conv, user_id)
    peer_id = conv.seller_id if user_id == conv.buyer_id else conv.buyer_id
    existing = await db.scalar(
        select(ChatBlock).where(ChatBlock.blocker_id == user_id, ChatBlock.blocked_id == peer_id)
    )
    if existing is None:
        db.add(ChatBlock(blocker_id=user_id, blocked_id=peer_id))
        await db.commit()
    return {"blocked": True, "peer_id": peer_id}


async def report_conversation(
    db: AsyncSession, conv_id: str, reporter_id: str, reason: str, details: str | None
) -> dict:
    conv = await _get_conv_or_404(db, conv_id)
    _assert_participant(conv, reporter_id)
    rep = ChatReport(
        conversation_id=conv_id, reporter_id=reporter_id, reason=reason, details=details
    )
    db.add(rep)
    await db.commit()
    await db.refresh(rep)
    return {"id": rep.id, "status": rep.status}
