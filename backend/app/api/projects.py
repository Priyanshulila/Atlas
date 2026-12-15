import uuid

from fastapi import APIRouter, HTTPException, Response, status

from app.api.deps import DB, CurrentUser
from app.api.schemas import Overview, ProjectCreate, ProjectOut, ProjectUpdate
from app.models import Project, Role, User
from app.services import projects, users

router = APIRouter(tags=["projects"])

FORBIDDEN = HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to do this")
NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
NAME_TAKEN = HTTPException(status.HTTP_409_CONFLICT, "A project with that name already exists")


def to_out(project: Project, viewer: User) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        name=project.name,
        description=project.description,
        owner_id=project.owner_id,
        owner_name=project.owner.full_name,
        can_modify=projects.can_modify(viewer, project),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def load(db: DB, project_id: uuid.UUID) -> Project:
    try:
        return projects.get_project(db, project_id)
    except projects.NotFound:
        raise NOT_FOUND from None


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(user: CurrentUser, db: DB):
    return [to_out(p, user) for p in projects.list_projects(db)]


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectCreate, user: CurrentUser, db: DB):
    if not projects.can_create(user):
        raise FORBIDDEN
    try:
        project = projects.create_project(db, user, name=body.name, description=body.description)
    except projects.NameTaken:
        raise NAME_TAKEN from None
    return to_out(project, user)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: uuid.UUID, user: CurrentUser, db: DB):
    return to_out(load(db, project_id), user)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: uuid.UUID, body: ProjectUpdate, user: CurrentUser, db: DB):
    project = load(db, project_id)
    if not projects.can_modify(user, project):
        raise FORBIDDEN
    try:
        project = projects.update_project(
            db, project, name=body.name, description=body.description
        )
    except projects.NameTaken:
        raise NAME_TAKEN from None
    return to_out(project, user)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: uuid.UUID, user: CurrentUser, db: DB):
    project = load(db, project_id)
    if not projects.can_modify(user, project):
        raise FORBIDDEN
    projects.delete_project(db, project)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/overview", response_model=Overview, tags=["overview"])
def overview(user: CurrentUser, db: DB):
    """Counts for the dashboard. The user count is for administrators only."""
    return Overview(
        projects=projects.count_projects(db),
        users=len(users.list_users(db)) if user.role == Role.ADMIN else None,
    )
