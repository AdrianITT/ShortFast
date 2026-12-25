"""Modelo y validación de guia.json 16:9 (ver FORMATO_VIDEO_LARGO.md)."""
import json
import os
from dataclasses import dataclass, field

EFECTOS = {"zoom_in_lento", "zoom_in", "zoom_out", "zoom_out_lento", "paneo_der", "paneo_izq",
           "paneo_arriba", "paneo_abajo", "paneo_rapido", "deriva", "ninguno"}
TRANSICIONES = {"corte", "fade", "fadeblack", "fadewhite", "dissolve",  # el resto son nombres de xfade tal cual
                "wipeleft", "wiperight", "wipeup", "wipedown", "slideleft", "slideright", "slideup", "slidedown",
                "smoothleft", "smoothright", "smoothup", "smoothdown", "circleopen", "circleclose", "radial",
                "zoomin", "hblur", "pixelize", "fadegrays", "distance"}
ANIMACIONES = {"ninguna", "fade", "palabra_por_palabra", "golpe"}
POSICIONES = {"arriba", "centro", "abajo", "abajo_firma", "izquierda", "derecha"}
AJUSTES = {"recortar", "congelar", "bucle"}
ENCUADRES = {"auto", "cubrir", "ajustar"}
TIPOS_MEDIO = {"imagen", "clip"}


class ErrorGuia(Exception):
    pass


def _medios_de_short(e):
    """Escena escrita como en los shorts («imagenes» + «efecto»/«encuadre» por escena): sus medios.
    Sin esto esas imágenes se ignoraban en silencio y el video salía en negro."""
    return [{"tipo": "imagen", "archivo": a, "efecto": e.get("efecto", "ninguno"), "encuadre": e.get("encuadre", "auto")}
            for a in e.get("imagenes") or []]


def _elegir(valor, permitidos, campo, donde):
    if valor not in permitidos:
        raise ErrorGuia(f"{donde}: {campo} «{valor}» no es válido. Opciones: {', '.join(sorted(permitidos))}")
    return valor


@dataclass
class Formato:
    ancho: int = 1920
    alto: int = 1080
    fps: int = 30


@dataclass
class Transicion:
    tipo: str = "corte"
    duracion: float = 0.5


@dataclass
class Medio:
    tipo: str
    archivo: str
    efecto: str = "ninguno"
    duracion: float | None = None
    ajuste: str = "recortar"
    inicio: float = 0.0
    encuadre: str = "auto"


@dataclass
class Texto:
    contenido: str
    fuente: str = "bold"
    tamano: int = 80
    color: str = "white"
    posicion: str = "centro"
    animacion: str = "ninguna"
    inicio: float = 0.0
    duracion: float | None = None
    inicio_desde_final: float | None = None
    fin_desde_final: float | None = None


@dataclass
class Escena:
    id: str
    voz: str | None
    medios: list[Medio]
    textos: list[Texto]
    musica_vol: float = 0.15
    transicion_salida: Transicion = field(default_factory=Transicion)
    duracion: float | None = None


@dataclass
class Guia:
    proyecto: str
    formato: Formato
    fuentes: dict
    voz_retraso: float
    pausa_entre_escenas: float
    duracion_max: float
    musica: dict
    escenas: list[Escena]
    vineta: bool = False
    grano: bool = False
    lut: str | None = None  # archivo .cube relativo al proyecto
    lufs: float | None = -14  # volumen final; None/0 = sin normalizar (igual que en shorts)

    @classmethod
    def cargar(cls, ruta):
        try:
            with open(ruta, encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            raise ErrorGuia(f"No existe {ruta}") from None
        except json.JSONDecodeError as e:
            raise ErrorGuia(f"guia.json tiene un error: {e}") from None
        try:
            guia = cls._desde_dict(d)
            guia._resolver(os.path.dirname(ruta))
            return guia
        except KeyError as e:
            raise ErrorGuia(f"Falta el campo {e} en guia.json") from None
        except TypeError as e:
            raise ErrorGuia(f"Campo desconocido o mal escrito en guia.json: {e}") from None

    @classmethod
    def _desde_dict(cls, d):
        fmt = Formato(**d.get("formato", {}))
        escenas, ids = [], set()
        for e in d["escenas"]:
            esc_id = str(e["id"])
            if esc_id in ids:
                raise ErrorGuia(f"El id de escena «{esc_id}» está repetido")
            ids.add(esc_id)
            donde = f"Escena {esc_id}"
            medios = []
            for m in e.get("medios", _medios_de_short(e)):
                medio = Medio(**m)
                _elegir(medio.tipo, TIPOS_MEDIO, "tipo", donde)
                _elegir(medio.efecto, EFECTOS, "efecto", donde)
                _elegir(medio.ajuste, AJUSTES, "ajuste", donde)
                _elegir(medio.encuadre, ENCUADRES, "encuadre", donde)
                medios.append(medio)
            textos = []
            for t in e.get("textos", []):
                texto = Texto(**t)
                _elegir(texto.animacion, ANIMACIONES, "animacion", donde)
                _elegir(texto.posicion, POSICIONES, "posicion", donde)
                if texto.fuente not in d["fuentes"]:
                    raise ErrorGuia(f"{donde}: la fuente «{texto.fuente}» no está en «fuentes»")
                textos.append(texto)
            tr = Transicion(**e["transicion_salida"]) if e.get("transicion_salida") else Transicion()
            _elegir(tr.tipo, TRANSICIONES, "transicion_salida.tipo", donde)
            escenas.append(Escena(id=esc_id, voz=e.get("voz"), medios=medios, textos=textos,
                                  musica_vol=e.get("musica_vol", 0.15), transicion_salida=tr,
                                  duracion=e.get("duracion")))
        if not escenas:
            raise ErrorGuia("La guía no tiene escenas")
        return cls(proyecto=d["proyecto"], formato=fmt, fuentes=d["fuentes"],
                   voz_retraso=d.get("voz_retraso", 0.3),
                   pausa_entre_escenas=d.get("pausa_entre_escenas", 0.4),
                   duracion_max=d.get("duracion_max", 1800), musica=d["musica"], escenas=escenas,
                   vineta=d.get("vineta", False), grano=d.get("grano", False), lut=d.get("lut"), lufs=d.get("lufs", -14))

    def _resolver(self, carpeta):
        """Rutas que no existen se buscan como en los shorts (generar_guia.Archivos): «IMG_01.png» →
        imagenes/IMG_01_<hash>.jpg (Google Flow), «01_gancho.mp3» → voz/01_gancho.mp3, música → la de musica/."""
        from pathlib import Path
        from generar_guia import Archivos
        existe = lambda r: r and os.path.isfile(os.path.join(carpeta, r))
        arch = Archivos(Path(carpeta))
        if not existe(self.musica.get("archivo")):
            self.musica["archivo"] = arch.rel(arch.musica(self.musica.get("archivo"))) or self.musica.get("archivo")
        for e in self.escenas:
            for m in e.medios:
                if m.tipo == "imagen" and not existe(m.archivo):
                    m.archivo = arch.rel(arch.imagen(m.archivo)) or m.archivo
            if e.voz and not existe(e.voz):
                e.voz = arch.rel(arch.voz(e.voz)) or e.voz

    def archivos_faltantes(self, carpeta):
        rutas = [self.musica["archivo"]] + list(self.fuentes.values()) + ([self.lut] if self.lut else [])
        for e in self.escenas:
            rutas += [m.archivo for m in e.medios]
            if e.voz:
                rutas.append(e.voz)
        return [r for r in rutas if not os.path.isfile(os.path.join(carpeta, r))]


if __name__ == "__main__":  # autoprueba: python -m largo.guia
    base = {"proyecto": "p", "fuentes": {"bold": "f.ttf"}, "musica": {"archivo": "m.mp3"}}
    g = Guia._desde_dict({**base, "escenas": [
        {"id": "1", "voz": "voz/1.mp3", "imagenes": ["imagenes/a.jpg", "imagenes/b.jpg"], "efecto": "paneo_der"},
        {"id": "2", "voz": "voz/2.mp3", "imagenes": ["imagenes/c.jpg"], "medios": [{"tipo": "clip", "archivo": "clips/c.mp4"}]},
        {"id": "3", "voz": "voz/3.mp3"}]})
    assert [(m.archivo, m.efecto) for m in g.escenas[0].medios] == [("imagenes/a.jpg", "paneo_der"), ("imagenes/b.jpg", "paneo_der")]
    assert [m.tipo for m in g.escenas[1].medios] == ["clip"]  # si hay «medios», manda sobre «imagenes»
    assert g.escenas[2].medios == []
    assert "imagenes/a.jpg" in g.archivos_faltantes("/nada")
    try:
        Guia._desde_dict({**base, "escenas": [{"id": "1", "imagenes": ["a.jpg"], "efecto": "girar"}]})
        raise AssertionError("efecto inválido aceptado")
    except ErrorGuia:
        pass
    import tempfile  # rutas como las escribe el LLM/Google Flow se resuelven a los archivos reales
    with tempfile.TemporaryDirectory() as t:
        for r in ("imagenes/IMG_01_2dc25936.jpg", "imagenes/Logo.png", "voz/01_gancho.mp3", "musica/Surrender.mp3", "f.ttf"):
            os.makedirs(os.path.dirname(os.path.join(t, r)), exist_ok=True)
            open(os.path.join(t, r), "w").close()
        with open(os.path.join(t, "guia.json"), "w") as f:
            json.dump({**base, "musica": {"archivo": "musica/largo02.mp3"}, "escenas": [
                {"id": "1", "voz": "01_gancho.mp3", "imagenes": ["imagenes/IMG_01.png"]},
                {"id": "2", "voz": None, "duracion": 2, "imagenes": ["imagenes/Logo.png"]}]}, f)
        g = Guia.cargar(os.path.join(t, "guia.json"))
        assert g.archivos_faltantes(t) == [], g.archivos_faltantes(t)
        assert g.escenas[0].medios[0].archivo == "imagenes/IMG_01_2dc25936.jpg" and g.escenas[0].voz == "voz/01_gancho.mp3"
    print("OK guia")
