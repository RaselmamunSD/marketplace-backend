from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db, get_session_factory
from app.core.exceptions import AppError
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.chat.models import Conversation
from app.modules.chat.schemas import (
    ChatReportRequest,
    ConversationCreateRequest,
    MessageCreateRequest,
    OfferCreateRequest,
    OfferRespondRequest,
)
from app.modules.chat.service import (
    block_peer,
    create_offer,
    get_or_create_conversation,
    list_conversations,
    list_messages,
    mark_conversation_read,
    report_conversation,
    respond_to_offer,
    send_message,
)
from app.modules.chat.ws_manager import ticket_store, ws_manager

router = APIRouter(tags=["Real-Time Chat & Offers"])
ws_router = APIRouter(tags=["WebSocket"])


@router.post("/chat/ws-ticket")
async def issue_ws_ticket(
    request: Request,
    user: User = Depends(get_current_user),
) -> dict:
    ticket = ticket_store.issue(user.id)
    return envelope({"ticket": ticket, "expires_in": ticket_store.ttl_seconds}, request=request)


@router.get("/conversations")
async def get_conversations(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_conversations(db, user.id), request=request)


@router.post("/conversations", status_code=201)
async def start_conversation(
    payload: ConversationCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await get_or_create_conversation(db, user.id, payload.listing_id), request=request)


@router.get("/conversations/{conv_id}/messages")
async def get_messages(
    conv_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await list_messages(db, conv_id, user.id, limit=limit), request=request)


@router.post("/conversations/{conv_id}/messages", status_code=201)
async def post_message(
    conv_id: str,
    payload: MessageCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await send_message(
        db,
        conv_id=conv_id,
        sender_id=user.id,
        body=payload.body,
        message_type=payload.message_type,
        client_msg_id=payload.client_msg_id,
        reply_to_id=payload.reply_to_id,
    )
    return envelope(data, request=request)


@router.post("/conversations/{conv_id}/read")
async def read_conversation(
    conv_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await mark_conversation_read(db, conv_id, user.id), request=request)


@router.post("/conversations/{conv_id}/block")
async def block_conversation_peer(
    conv_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await block_peer(db, conv_id, user.id), request=request)


@router.post("/conversations/{conv_id}/report", status_code=201)
async def report_conv(
    conv_id: str,
    payload: ChatReportRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await report_conversation(db, conv_id, user.id, payload.reason, payload.details),
        request=request,
    )


@router.post("/conversations/{conv_id}/offers", status_code=201)
async def make_offer(
    conv_id: str,
    payload: OfferCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await create_offer(
        db, conv_id=conv_id, sender_id=user.id, amount_bdt=payload.amount_bdt, note=payload.note
    )
    return envelope(data, request=request)


@router.post("/offers/{offer_id}/respond")
async def act_on_offer(
    offer_id: str,
    payload: OfferRespondRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    data = await respond_to_offer(
        db,
        offer_id=offer_id,
        actor_id=user.id,
        action=payload.action,
        counter_amount_bdt=payload.counter_amount_bdt,
        note=payload.note,
    )
    return envelope(data, request=request)


@ws_router.websocket("/ws/v1/chat")
async def chat_websocket(websocket: WebSocket, ticket: str = Query(default="")) -> None:
    user_id = ticket_store.consume(ticket)
    if not user_id:
        await websocket.close(code=4401)
        return

    await ws_manager.connect(user_id, websocket)
    await websocket.send_json({"type": "connected", "data": {"user_id": user_id}})
    try:
        while True:
            event = await websocket.receive_json()
            ev_type = event.get("type")

            if ev_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue

            if ev_type == "message.send":
                conv_id = event.get("conversation_id", "")
                body = event.get("body", "")
                client_msg_id = event.get("client_msg_id")
                try:
                    async with get_session_factory()() as db:
                        msg = await send_message(
                            db,
                            conv_id=conv_id,
                            sender_id=user_id,
                            body=body,
                            client_msg_id=client_msg_id,
                        )
                    await websocket.send_json(
                        {"type": "message.ack", "client_msg_id": client_msg_id, "data": msg}
                    )
                except AppError as exc:
                    await websocket.send_json(
                        {"type": "error", "error": {"code": exc.code, "message": exc.message}}
                    )
                continue

            if ev_type == "message.read":
                conv_id = event.get("conversation_id", "")
                async with get_session_factory()() as db:
                    try:
                        await mark_conversation_read(db, conv_id, user_id)
                    except AppError:
                        pass
                continue

            if ev_type in ("typing.start", "typing.stop"):
                conv_id = event.get("conversation_id", "")
                async with get_session_factory()() as db:
                    conv = await db.get(Conversation, conv_id)
                    if conv and user_id in (conv.buyer_id, conv.seller_id):
                        peer_id = conv.seller_id if user_id == conv.buyer_id else conv.buyer_id
                        await ws_manager.send_to_user(
                            peer_id,
                            {
                                "type": "typing.update",
                                "data": {
                                    "conversation_id": conv_id,
                                    "user_id": user_id,
                                    "typing": ev_type == "typing.start",
                                },
                            },
                        )
    except WebSocketDisconnect:
        ws_manager.disconnect(user_id, websocket)
    except Exception:
        ws_manager.disconnect(user_id, websocket)
