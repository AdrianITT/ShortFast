"""Endpoints /largo/*: mismas rutas y respuestas que los de shorts, para el video largo 16:9.
Solo orquestan: la lógica está en largo.proyectos y largo.guia_local."""
import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from largo import guia_ia
from largo.guia_local import ErrorGuiaLocal, GeneradorGuiaLocal
from largo.proyectos import ErrorProyecto, ProyectosLargos

RUTA_HOST = "/DATA/video-editor/proyectos_largos"  # cómo se ve la carpeta desde el servidor (igual que main.py)

proyectos = ProyectosLargos(
    os.environ.get("PROYECTOS_LARGOS", "/data/proyectos_largos"),
    os.environ.get("SALIDA_LARGOS", "/data/salida_largos"),
    os.environ.get("PLANTILLA", "/data/plantilla"),
    os.environ.get("RENDER_LARGO_PY", "/app/render_largo.py"),
)
router = APIRouter(prefix="/largo")


class ProyectoIn(BaseModel):
    proyecto: str


def _http(fn, *args):
    try:
        return fn(*args)
    except ErrorProyecto as e:
        raise HTTPException(status_code=e.codigo, detail=e.detalle) from None


@router.get("/proyectos")
def listar():
    return proyectos.listar()


@router.post("/nuevo")
def nuevo(body: ProyectoIn):
    nombre = body.proyecto.strip()
    _http(proyectos.crear, nombre)
    return {"proyecto": nombre, "carpeta": f"{RUTA_HOST}/{nombre}"}


@router.get("/revisar/{proyecto}")
def revisar(proyecto: str):
    return _http(proyectos.revisar, proyecto)


@router.post("/generar-guia-local")
def generar_guia_local(body: ProyectoIn):
    """guia.json desde los nombres de archivo (voz/NNN.mp3, imagenes/NNN_a.jpg, clips/NNN_b.mp4). Sin IA."""
    nombre = body.proyecto.strip()
    d = _http(proyectos.ruta, nombre)
    try:
        avisos = GeneradorGuiaLocal(nombre, d).generar()
    except ErrorGuiaLocal as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"proyecto": nombre, "ok": True, "avisos": avisos}


@router.post("/generar-guia")
def generar_guia_ia(body: ProyectoIn):
    """Como la guía local, más textos, efectos, transiciones y volumen decididos por Gemini por tramos.
    Necesita guion.md. Si un tramo falla, los demás quedan guardados y no se repiten al reintentar."""
    nombre = body.proyecto.strip()
    d = _http(proyectos.ruta, nombre)
    try:
        return guia_ia.generar(nombre, d)
    except ErrorGuiaLocal as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    except guia_ia.ErrorGuiaIA as e:
        raise HTTPException(status_code=422, detail={"mensaje": str(e), "avisos": e.detalles}) from None


@router.post("/render")
def render(body: ProyectoIn):
    nombre = body.proyecto.strip()
    _http(proyectos.renderizar, nombre)
    return {"proyecto": nombre, "estado": "renderizando"}


@router.get("/estado/{proyecto}")
def estado(proyecto: str):
    _http(proyectos.ruta, proyecto)
    return proyectos.estado(proyecto)


@router.get("/video/{proyecto}")
def video(proyecto: str):
    _http(proyectos.ruta, proyecto)
    ruta = proyectos.video(proyecto)
    if not os.path.isfile(ruta):
        raise HTTPException(status_code=404, detail="Todavía no hay video para este proyecto")
    return FileResponse(ruta, media_type="video/mp4", filename=f"{proyecto}.mp4")
