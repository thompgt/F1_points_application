"""Server-rendered HTML pages."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates


router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    """Serve the main page"""
    tab = request.query_params.get("tab", "standings")
    return templates.TemplateResponse(request, "index.html", {"request": request, "active_tab": tab})


@router.get('/head-to-head', response_class=HTMLResponse)
async def head_to_head(request: Request):
    """Serve the head-to-head comparison page"""
    return templates.TemplateResponse(request, 'head_to_head.html', {"request": request, "active_tab": "h2h"})


@router.get('/race-detail', response_class=HTMLResponse)
async def race_detail(request: Request):
    return templates.TemplateResponse(request, 'race_detail.html', {"request": request, "active_tab": "races"})


@router.get('/drivers', response_class=HTMLResponse)
async def drivers_page(request: Request):
    """All-time records, rescored under any points system."""
    return templates.TemplateResponse(request, 'drivers.html', {"request": request, "active_tab": "drivers"})


@router.get('/drivers/{ref}', response_class=HTMLResponse)
async def driver_profile_page(request: Request, ref: str):
    """One driver's career; the page fetches /api/driver/{ref} itself."""
    return templates.TemplateResponse(
        request, 'driver_profile.html', {"request": request, "active_tab": "drivers", "driver_ref": ref}
    )

@router.get('/constructors', response_class=HTMLResponse)
async def constructors_page(request: Request):
    """All-time constructor records, rescored under any points system."""
    return templates.TemplateResponse(request, 'constructors.html', {"request": request, "active_tab": "constructors"})


@router.get('/constructors/{ref}', response_class=HTMLResponse)
async def constructor_profile_page(request: Request, ref: str):
    """One constructor's history; the page fetches /api/constructor/{ref} itself."""
    return templates.TemplateResponse(
        request, 'constructor_profile.html',
        {"request": request, "active_tab": "constructors", "constructor_ref": ref},
    )
