from fastapi import APIRouter, Depends, Response
from sqlmodel import Session

from ..db.database import get_db
from ..services import plan_du_site

router = APIRouter(tags=["Plan du site"])


# Plan des fiches du site public, annoncé par ShardUI-2/public/robots.txt (/sitemap.xml : celui de l'API, routes/pages.py)
@router.api_route("/api/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_des_fiches(db: Session = Depends(get_db)):
    return Response(plan_du_site.xml(db), media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})
