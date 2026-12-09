"""Projects and Research Runs Management API Router."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.database.session import get_db_session
from app.models.entities import User
from app.repositories.research_repository import ResearchRepository

router = APIRouter(tags=["Projects & Runs"])


class ProjectCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    description: str | None = None
    workspace_id: uuid.UUID | None = None


class ProjectResponse(BaseModel):
    id: str
    workspace_id: str
    title: str
    description: str | None = None
    created_at: str


class RunCreateRequest(BaseModel):
    question: str = Field(..., min_length=3)
    project_id: uuid.UUID | None = None
    filters: dict[str, Any] = Field(default_factory=dict)


class RunResponse(BaseModel):
    id: str
    project_id: str | None = None
    question: str
    status: str
    filters: dict[str, Any]
    created_at: str


@router.post("/api/v1/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProjectResponse:
    project = await ResearchRepository.create_project(
        db,
        current_user,
        title=payload.title,
        description=payload.description,
        workspace_id=payload.workspace_id,
    )
    return ProjectResponse(
        id=str(project.id),
        workspace_id=str(project.workspace_id),
        title=project.title,
        description=project.description,
        created_at=project.created_at.isoformat() if project.created_at else "",
    )


@router.get("/api/v1/projects", response_model=list[ProjectResponse])
async def list_projects(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ProjectResponse]:
    projects = await ResearchRepository.list_projects(db, current_user)
    return [
        ProjectResponse(
            id=str(p.id),
            workspace_id=str(p.workspace_id),
            title=p.title,
            description=p.description,
            created_at=p.created_at.isoformat() if p.created_at else "",
        )
        for p in projects
    ]


@router.post("/api/v1/runs", response_model=RunResponse, status_code=status.HTTP_201_CREATED)
async def create_research_run(
    payload: RunCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> RunResponse:
    run = await ResearchRepository.create_run(
        db,
        current_user,
        question=payload.question,
        project_id=payload.project_id,
        filters=payload.filters,
    )
    return RunResponse(
        id=str(run.id),
        project_id=str(run.project_id) if run.project_id else None,
        question=run.question,
        status=run.status,
        filters=run.filters,
        created_at=run.created_at.isoformat() if run.created_at else "",
    )


@router.get("/api/v1/runs", response_model=list[RunResponse])
async def list_research_runs(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    project_id: uuid.UUID | None = None,
) -> list[RunResponse]:
    runs = await ResearchRepository.list_runs_for_user(db, current_user, project_id=project_id)
    return [
        RunResponse(
            id=str(r.id),
            project_id=str(r.project_id) if r.project_id else None,
            question=r.question,
            status=r.status,
            filters=r.filters,
            created_at=r.created_at.isoformat() if r.created_at else "",
        )
        for r in runs
    ]


@router.get("/api/v1/runs/{run_id}", response_model=RunResponse)
async def get_research_run(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> RunResponse:
    run = await ResearchRepository.get_run_for_user(db, run_id, current_user)
    return RunResponse(
        id=str(run.id),
        project_id=str(run.project_id) if run.project_id else None,
        question=run.question,
        status=run.status,
        filters=run.filters,
        created_at=run.created_at.isoformat() if run.created_at else "",
    )


@router.delete("/api/v1/runs/{run_id}")
async def delete_research_run(
    run_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
):
    run = await ResearchRepository.get_run_for_user(db, run_id, current_user)
    await db.delete(run)
    await db.flush()
    return {"id": str(run.id), "deleted": True}
