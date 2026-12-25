"""Arma guia.json de un video largo desde los nombres de archivo, sin IA (ver FORMATO_VIDEO_LARGO.md §2).

Cada voz `voz/NNN*.mp3` es una escena; sus medios son `imagenes/NNN_<letra>.*` y `clips/NNN_<letra>.*`
en orden de letra. Sin textos en pantalla: se añaden después editando la guía.
"""
import json
import os
import re
import shutil

from .guia import Guia

EXT_IMAGEN = {".jpg", ".jpeg", ".png", ".webp"}
EXT_CLIP = {".mp4", ".mov", ".webm", ".mkv"}
EXT_MUSICA = {".mp3", ".wav", ".m4a", ".aac"}
EFECTOS_ROTACION = ["zoom_in_lento", "paneo_der", "zoom_out_lento", "paneo_izq"]  # variedad sin pedir nada
FUENTES_PREFERIDAS = {"bold": "Montserrat-Bold.ttf", "black": "Montserrat-Black.ttf",
                      "serif": "Sunmore Slant Free.ttf"}  # las mismas claves que usan los shorts
NUMERO = re.compile(r"^(\d+)")
MEDIO = re.compile(r"^(\d+)_([A-Za-z]+)")


class ErrorGuiaLocal(Exception):
    pass


class GeneradorGuiaLocal:
    def __init__(self, nombre, carpeta):
        self.nombre = nombre
        self.carpeta = carpeta

    def generar(self):
        """Escribe guia.json (la anterior queda en guia_anterior.json). Devuelve la lista de avisos."""
        guia, avisos = self.armar()
        self.escribir(guia)
        return avisos

    def armar(self):
        """(guia, avisos) sin escribir nada: la base que también usa la guía con IA."""
        avisos = []
        voces = self._voces(avisos)
        if not voces:
            raise ErrorGuiaLocal("No hay voces en voz/ con número al inicio (ej. 001.mp3)")
        medios = self._medios(avisos)
        musica = self._primero("musica", EXT_MUSICA)
        if not musica:
            raise ErrorGuiaLocal("Falta la música: sube un archivo a musica/")
        fuentes = self._fuentes()
        if not fuentes:
            raise ErrorGuiaLocal("No hay fuentes .ttf/.otf en fuentes/")

        escenas, n_imagen = [], 0
        for numero, voz in voces:
            lista = []
            for _, tipo, archivo in sorted(medios.pop(numero, [])):
                if tipo == "imagen":
                    lista.append({"tipo": "imagen", "archivo": archivo,
                                  "efecto": EFECTOS_ROTACION[n_imagen % len(EFECTOS_ROTACION)]})
                    n_imagen += 1
                else:
                    lista.append({"tipo": "clip", "archivo": archivo})
            if not lista:
                avisos.append(f"Escena {numero:03d}: sin imagen ni clip, irá en negro")
            escenas.append({"id": f"{numero:03d}", "voz": voz, "medios": lista, "textos": [],
                            "musica_vol": 0.15, "transicion_salida": {"tipo": "fade", "duracion": 0.5}})
        for numero, sobrantes in sorted(medios.items()):
            avisos.append(f"{', '.join(a for _, _, a in sobrantes)}: no hay voz {numero:03d}, no se usa")

        guia = {"proyecto": self.nombre, "formato": {"ancho": 1920, "alto": 1080, "fps": 30},
                "fuentes": fuentes, "voz_retraso": 0.3, "pausa_entre_escenas": 0.4, "duracion_max": 1800,
                "musica": {"archivo": musica, "volumen": 0.6, "fade_out": 3}, "escenas": escenas}
        Guia._desde_dict(guia)  # misma validación que el render: si falla aquí, es un error de este código
        return guia, avisos

    def _archivos(self, sub, extensiones):
        d = os.path.join(self.carpeta, sub)
        if not os.path.isdir(d):
            return []
        return sorted(f for f in os.listdir(d)
                      if os.path.splitext(f)[1].lower() in extensiones and os.path.isfile(os.path.join(d, f)))

    def _voces(self, avisos):
        vistas = {}
        for f in self._archivos("voz", {".mp3"}):
            m = NUMERO.match(f)
            if not m:
                avisos.append(f"voz/{f}: sin número al inicio, no se usa")
            elif int(m[1]) in vistas:
                avisos.append(f"voz/{f}: el número {int(m[1]):03d} ya lo usa {vistas[int(m[1])]}, no se usa")
            else:
                vistas[int(m[1])] = f"voz/{f}"
        return sorted(vistas.items())

    def _medios(self, avisos):
        """{número: [(letra, tipo, ruta)]}"""
        medios = {}
        for sub, tipo, ext in (("imagenes", "imagen", EXT_IMAGEN), ("clips", "clip", EXT_CLIP)):
            for f in self._archivos(sub, ext):
                m = MEDIO.match(f)
                if not m:
                    avisos.append(f"{sub}/{f}: el nombre no sigue NNN_letra (ej. 001_a), no se usa")
                    continue
                medios.setdefault(int(m[1]), []).append((m[2].lower(), tipo, f"{sub}/{f}"))
        return medios

    def _primero(self, sub, extensiones):
        archivos = self._archivos(sub, extensiones)
        return f"{sub}/{archivos[0]}" if archivos else None

    def _fuentes(self):
        encontradas = {}
        for raiz, _, archivos in os.walk(os.path.join(self.carpeta, "fuentes")):
            for f in sorted(archivos):
                if f.lower().endswith((".ttf", ".otf")):
                    encontradas.setdefault(f, os.path.relpath(os.path.join(raiz, f), self.carpeta))
        fuentes = {clave: encontradas[f] for clave, f in FUENTES_PREFERIDAS.items() if f in encontradas}
        if "bold" not in fuentes and encontradas:  # sin Montserrat: la primera que haya
            fuentes["bold"] = encontradas[sorted(encontradas)[0]]
        return fuentes

    def escribir(self, guia):
        destino = os.path.join(self.carpeta, "guia.json")
        if os.path.isfile(destino):  # no se pierden textos ni ajustes hechos a mano
            shutil.copy2(destino, os.path.join(self.carpeta, "guia_anterior.json"))
        tmp = destino + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(guia, f, ensure_ascii=False, indent=1)
        os.replace(tmp, destino)


def _cli(nombre):
    """python -m largo.guia_local <proyecto>: lo que usa el comando guia-largo."""
    import sys
    carpeta = os.path.join(os.environ.get("PROYECTOS_LARGOS", "/data/proyectos_largos"), nombre)
    if not os.path.isdir(carpeta):
        sys.exit(f"❌ No existe {carpeta}")
    try:
        avisos = GeneradorGuiaLocal(nombre, carpeta).generar()
    except ErrorGuiaLocal as e:
        sys.exit(f"❌ {e}")
    for a in avisos:
        print(f"⚠ {a}")
    print(f"✅ guia.json armada en {carpeta}")


def _autoprueba():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        for ruta in ("voz/001.mp3", "voz/02_hook.mp3", "voz/notas.mp3", "imagenes/001_b.jpg", "imagenes/001_a.png",
                     "clips/002_a.mp4", "imagenes/009_a.jpg", "imagenes/foto.jpg", "musica/fondo.mp3",
                     "fuentes/montserrat/Montserrat-Bold.ttf"):
            os.makedirs(os.path.join(d, os.path.dirname(ruta)), exist_ok=True)
            open(os.path.join(d, ruta), "w").close()
        avisos = GeneradorGuiaLocal("prueba", d).generar()
        g = json.load(open(os.path.join(d, "guia.json"), encoding="utf-8"))
        assert [e["id"] for e in g["escenas"]] == ["001", "002"], g["escenas"]
        assert [m["archivo"] for m in g["escenas"][0]["medios"]] == ["imagenes/001_a.png", "imagenes/001_b.jpg"]
        assert g["escenas"][1]["medios"] == [{"tipo": "clip", "archivo": "clips/002_a.mp4"}]
        assert g["fuentes"] == {"bold": "fuentes/montserrat/Montserrat-Bold.ttf"}
        assert len(avisos) == 3, avisos  # notas.mp3, foto.jpg y 009_a sin voz
        GeneradorGuiaLocal("prueba", d).generar()
        assert os.path.isfile(os.path.join(d, "guia_anterior.json"))
        print("OK guia_local")


if __name__ == "__main__":  # sin argumentos: autocomprobación
    import sys
    _cli(sys.argv[1]) if len(sys.argv) > 1 else _autoprueba()
