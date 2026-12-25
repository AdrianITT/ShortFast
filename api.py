"""Punto de entrada de la API: la de shorts (main.py, sin tocar) más las rutas /largo/*."""
from api_largo import router
from main import app, probe

app.include_router(router)
app.add_api_route("/largo/probe", probe, methods=["POST"])  # el panel en modo largo mide la biblioteca con /largo/probe
