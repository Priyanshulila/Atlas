import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.deps import DB, AdminUser
from app.api.schemas import UserCreate, UserOut, UserUpdate
from app.services import users

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(_: AdminUser, db: DB):
    return users.list_users(db)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, _: AdminUser, db: DB):
    try:
        return users.create_user(
            db, email=body.email, full_name=body.full_name, password=body.password, role=body.role
        )
    except users.EmailTaken:
        raise HTTPException(status.HTTP_409_CONFLICT, "That email is already registered") from None


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, _: AdminUser, db: DB):
    try:
        return users.update_user(db, user_id, role=body.role, is_active=body.is_active)
    except users.NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found") from None
    except users.LastAdmin:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "There must be at least one active administrator"
        ) from None
