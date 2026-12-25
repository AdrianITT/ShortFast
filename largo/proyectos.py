"""Proyectos de video largo: crear, listar, revisar, lanzar el render y leer su estado.

Mismo comportamiento que los endpoints de shorts en main.py, copiado (no importado) según REGLAS.md §1.3.
Los errores llevan el código HTTP que corresponde; los endpoints solo los traducen.
"""
import os
import re
import shutil
import subprocess
import time

from .guia import ErrorGuia, Guia

NOMBRE_OK = re.compile(r"^[A-Za-z0-9_\-]+$")
SUBCARPETAS = ("voz", "imagenes", "clips", "musica")
MINUTOS_SIN_AVANCE = 20  # si el log no cambia en este tiempo, el render se da por muerto


class ErrorProyecto(Exception):
    def __init__(self, codigo, detalle):
        super().__init__(detalle)
        self.codigo = codigo
        self.detalle = detalle


class ProyectosLargos:
    def __init__(self, carpeta, salida, plantilla, render_py):
        self.carpeta = carpeta
        self.salida = salida
        self.logs = os.path.join(salida, "logs")
        self.plantilla = plantilla
        self.render_py = render_py

    def ruta(self, nombre):
        if not NOMBRE_OK.match(nombre):
            raise ErrorProyecto(400, "Nombre de proyecto inválido")
        d = os.path.join(self.carpeta, nombre)
        if not os.path.isdir(d):
            raise ErrorProyecto(404, f"No existe el proyecto {nombre}")
        return d

    def listar(self):
        if not os.path.isdir(self.carpeta):
            return []
        nombres = [n for n in os.listdir(self.carpeta) if os.path.isdir(os.path.join(self.carpeta, n))]
        nombres.sort(key=lambda n: os.path.getmtime(os.path.join(self.carpeta, n)), reverse=True)
        return [{"proyecto": n, "tiene_guia": os.path.isfile(os.path.join(self.carpeta, n, "guia.json")),
                 "estado": self.estado(n)["estado"]} for n in nombres]

    def crear(self, nombre):
        if not NOMBRE_OK.match(nombre):
            raise ErrorProyecto(400, "Nombre inválido: usa solo letras, números, _ y -")
        d = os.path.join(self.carpeta, nombre)
        if os.path.exists(d):
            raise ErrorProyecto(409, f"Ya existe el proyecto {nombre}")
        for sub in SUBCARPETAS:
            os.makedirs(os.path.join(d, sub))
        fuentes = os.path.join(self.plantilla, "fuentes")
        if os.path.isdir(fuentes):
            shutil.copytree(fuentes, os.path.join(d, "fuentes"))
        for sub in ("imagenes", "voz"):  # cierre de la plantilla (Logo.png, voz de suscripción), como en shorts
            origen = os.path.join(self.plantilla, sub)
            if os.path.isdir(origen):
                for f in os.listdir(origen):
                    shutil.copy2(os.path.join(origen, f), os.path.join(d, sub, f))
        return d

    def faltantes(self, d):
        try:
            return Guia.cargar(os.path.join(d, "guia.json")).archivos_faltantes(d)
        except ErrorGuia as e:
            raise ErrorProyecto(422, str(e)) from None

    def revisar(self, nombre):
        d = self.ruta(nombre)

        def contar(sub):
            c = os.path.join(d, sub)
            return len([f for f in os.listdir(c) if not f.startswith(".")]) if os.path.isdir(c) else 0

        tiene_guia = os.path.isfile(os.path.join(d, "guia.json"))
        return {"proyecto": nombre, "imagenes": contar("imagenes"), "clips": contar("clips"),
                "voces": contar("voz"), "musica": contar("musica"), "tiene_guia": tiene_guia,
                "faltan": self.faltantes(d) if tiene_guia else []}

    def renderizar(self, nombre):
        d = self.ruta(nombre)
        if not os.path.isfile(os.path.join(d, "guia.json")):
            raise ErrorProyecto(422, {"mensaje": "Faltan archivos", "faltan": ["guia.json"]})
        falta = self.faltantes(d)
        if falta:
            raise ErrorProyecto(422, {"mensaje": "Faltan archivos", "faltan": falta})
        if self.estado(nombre)["estado"] == "renderizando":
            raise ErrorProyecto(409, f"{nombre} ya se está renderizando")
        os.makedirs(self.logs, exist_ok=True)
        with open(os.path.join(self.logs, f"{nombre}.log"), "w") as log:
            # start_new_session: el render sigue aunque la API se reinicie
            subprocess.Popen(["sh", "-c", f'python "{self.render_py}" "$1"; echo "__EXIT__=$?"', "_", nombre],
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def estado(self, nombre):
        log = os.path.join(self.logs, f"{nombre}.log")
        if not os.path.isfile(log):
            return {"proyecto": nombre, "estado": "sin_render", "log": ""}
        texto = open(log, encoding="utf-8", errors="replace").read()
        ultimas = "\n".join(texto.strip().splitlines()[-12:])
        salida = re.search(r"__EXIT__=(\d+)", texto)
        if salida and salida.group(1) == "0":
            estado = "ok"
        elif salida:
            estado = "error"
        elif time.time() - os.path.getmtime(log) > MINUTOS_SIN_AVANCE * 60:
            estado = "error"
            ultimas += "\n(El render se interrumpió: el log dejó de avanzar)"
        else:
            estado = "renderizando"
        r = {"proyecto": nombre, "estado": estado, "log": ultimas}
        if estado == "ok":
            r["video"] = self.video(nombre)
            r["tamano_mb"] = round(os.path.getsize(r["video"]) / 1e6) if os.path.isfile(r["video"]) else None
        return r

    def video(self, nombre):
        return os.path.join(self.salida, f"{nombre}.mp4")
