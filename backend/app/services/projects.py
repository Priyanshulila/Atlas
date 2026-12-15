import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Project, Role, User


class NameTaken(Exception):
    pass


class NotFound(Exception):
    pass


def can_create(user: User) -> bool:
    return user.role in (Role.ADMIN, Role.DEVELOPER)


def can_modify(user: User, project: Project) -> bool:
    """Admins change any project; developers only the ones they own; viewers none."""
    return user.role == Role.ADMIN or (user.role == Role.DEVELOPER and project.owner_id == user.id)


def list_projects(db: Session) -> list[Project]:
    return list(db.scalars(select(Project).order_by(func.lower(Project.name))))


def count_projects(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Project)) or 0


def get_project(db: Session, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise NotFound
    return project


def create_project(db: Session, owner: User, *, name: str, description: str) -> Project:
    project = Project(name=name.strip(), description=description.strip(), owner_id=owner.id)
    db.add(project)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise NameTaken from error
    db.refresh(project)
    return project


def update_project(
    db: Session, project: Project, *, name: str | None, description: str | None
) -> Project:
    if name is not None:
        project.name = name.strip()
    if description is not None:
        project.description = description.strip()
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise NameTaken from error
    db.refresh(project)
    return project


def delete_project(db: Session, project: Project) -> None:
    db.delete(project)
    db.commit()
