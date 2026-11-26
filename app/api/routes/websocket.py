from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from jose import JWTError

from app.core.security import decode_access_token
from app.db.session import SessionLocal
from app.models import User
from app.services.notifications import manager

router = APIRouter(tags=["notifications"])


@router.websocket("/ws")
async def websocket_notifications(websocket: WebSocket, token: str):
    try:
        payload = decode_access_token(token)
    except JWTError:
        await websocket.close(code=1008)
        return
    user_id = payload.get("sub")
    db = SessionLocal()
    try:
        user = db.get(User, user_id) if user_id else None
        if not user or not user.is_active:
            await websocket.close(code=1008)
            return
    finally:
        db.close()
    await manager.connect(user.id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await manager.disconnect(user.id, websocket)
