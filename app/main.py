from __future__ import annotations

import secrets
import string
from datetime import datetime
from io import BytesIO
from typing import Optional

import segno
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, HttpUrl
from sqlmodel import Field, Relationship, Session, SQLModel, create_engine, select

DATABASE_URL = "sqlite:///./chemtable.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True)
    email: str
    api_key: str = Field(index=True, unique=True)

    links: list["ShortLink"] = Relationship(back_populates="owner")


class ShortLink(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    slug: str = Field(index=True, unique=True)
    target_url: str
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)

    owner_id: int = Field(foreign_key="user.id")
    owner: Optional[User] = Relationship(back_populates="links")
    scans: list["Scan"] = Relationship(back_populates="short_link")


class Scan(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    short_link_id: int = Field(foreign_key="shortlink.id")
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    user_agent: Optional[str] = None
    referer: Optional[str] = None
    client_host: Optional[str] = None

    short_link: Optional[ShortLink] = Relationship(back_populates="scans")


SQLModel.metadata.create_all(engine)

app = FastAPI(title="Dynamic QR Link Maker")


class UserCreate(BaseModel):
    username: str
    email: str


class UserOut(BaseModel):
    username: str
    email: str
    api_key: str


class ShortLinkCreate(BaseModel):
    target_url: HttpUrl
    slug: Optional[str] = None
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None


class ShortLinkOut(BaseModel):
    slug: str
    short_url: str
    target_url: str
    qr_png_url: str
    qr_svg_url: str


class ScanOut(BaseModel):
    timestamp: datetime
    user_agent: Optional[str]
    referer: Optional[str]
    client_host: Optional[str]


class StatsOut(BaseModel):
    slug: str
    total_scans: int
    scans: list[ScanOut]


def get_session():
    with Session(engine) as session:
        yield session


def create_api_key() -> str:
    return secrets.token_urlsafe(32)


def slug_exists(session: Session, slug: str) -> bool:
    return session.exec(select(ShortLink).where(ShortLink.slug == slug)).first() is not None


def generate_slug(session: Session, length: int = 6) -> str:
    chars = string.ascii_letters + string.digits
    for _ in range(10):
        slug = "".join(secrets.choice(chars) for _ in range(length))
        if not slug_exists(session, slug):
            return slug
    raise HTTPException(status_code=500, detail="Unable to allocate slug")


def get_user_from_api_key(
    api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    session: Session = Depends(get_session),
) -> User:
    if not api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header")
    user = session.exec(select(User).where(User.api_key == api_key)).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return user


@app.post("/users", response_model=UserOut)
def create_user(payload: UserCreate, session: Session = Depends(get_session)):
    if session.exec(select(User).where(User.username == payload.username)).first():
        raise HTTPException(status_code=400, detail="Username already exists")
    api_key = create_api_key()
    user = User(username=payload.username, email=payload.email, api_key=api_key)
    session.add(user)
    session.commit()
    session.refresh(user)
    return UserOut(username=user.username, email=user.email, api_key=user.api_key)


@app.post("/short-links", response_model=ShortLinkOut)
def create_short_link(
    payload: ShortLinkCreate,
    user: User = Depends(get_user_from_api_key),
    session: Session = Depends(get_session),
    request: Request = None,
):
    slug = payload.slug or generate_slug(session)
    if slug_exists(session, slug):
        raise HTTPException(status_code=400, detail="Slug already taken")

    short_link = ShortLink(
        slug=slug,
        target_url=str(payload.target_url),
        utm_source=payload.utm_source,
        utm_medium=payload.utm_medium,
        utm_campaign=payload.utm_campaign,
        owner_id=user.id,
    )
    session.add(short_link)
    session.commit()
    session.refresh(short_link)

    base = str(request.base_url).rstrip("/") if request else ""
    return ShortLinkOut(
        slug=short_link.slug,
        short_url=f"{base}/s/{short_link.slug}",
        target_url=short_link.target_url,
        qr_png_url=f"{base}/qr/{short_link.slug}.png",
        qr_svg_url=f"{base}/qr/{short_link.slug}.svg",
    )


def build_destination(link: ShortLink) -> str:
    utm_params = []
    if link.utm_source:
        utm_params.append(("utm_source", link.utm_source))
    if link.utm_medium:
        utm_params.append(("utm_medium", link.utm_medium))
    if link.utm_campaign:
        utm_params.append(("utm_campaign", link.utm_campaign))
    if not utm_params:
        return link.target_url

    from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl

    parts = urlsplit(link.target_url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend(utm_params)
    new_query = urlencode(query)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


@app.get("/s/{slug}")
def redirect_slug(slug: str, request: Request, session: Session = Depends(get_session)):
    short_link = session.exec(select(ShortLink).where(ShortLink.slug == slug)).first()
    if not short_link:
        raise HTTPException(status_code=404, detail="Unknown slug")

    scan = Scan(
        short_link_id=short_link.id,
        user_agent=request.headers.get("user-agent"),
        referer=request.headers.get("referer"),
        client_host=request.client.host if request.client else None,
    )
    session.add(scan)
    session.commit()

    return RedirectResponse(build_destination(short_link))


@app.get("/qr/{slug}.{fmt}")
def download_qr(slug: str, fmt: str, session: Session = Depends(get_session)):
    short_link = session.exec(select(ShortLink).where(ShortLink.slug == slug)).first()
    if not short_link:
        raise HTTPException(status_code=404, detail="Unknown slug")

    short_url = f"/s/{short_link.slug}"
    qr = segno.make(short_url)
    buffer = BytesIO()
    media_type = "image/png" if fmt == "png" else "image/svg+xml"
    if fmt == "png":
        qr.save(buffer, kind="png", scale=8)
    elif fmt == "svg":
        qr.save(buffer, kind="svg")
    else:
        raise HTTPException(status_code=400, detail="Unsupported format")

    buffer.seek(0)
    filename = f"qr-{slug}.{fmt}"
    headers = {"Content-Disposition": f"attachment; filename={filename}"}
    return StreamingResponse(buffer, media_type=media_type, headers=headers)


@app.get("/short-links/{slug}/stats", response_model=StatsOut)
def link_stats(
    slug: str,
    user: User = Depends(get_user_from_api_key),
    session: Session = Depends(get_session),
):
    short_link = session.exec(select(ShortLink).where(ShortLink.slug == slug, ShortLink.owner_id == user.id)).first()
    if not short_link:
        raise HTTPException(status_code=404, detail="Short link not found for this user")

    scans = [
        ScanOut(
            timestamp=scan.timestamp,
            user_agent=scan.user_agent,
            referer=scan.referer,
            client_host=scan.client_host,
        )
        for scan in sorted(short_link.scans, key=lambda s: s.timestamp, reverse=True)
    ]
    return StatsOut(slug=short_link.slug, total_scans=len(scans), scans=scans)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "message": "Dynamic QR link service",
        "docs": "/docs",
    }
