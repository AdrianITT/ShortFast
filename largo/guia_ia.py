"""Guía del video largo con Gemini, por tramos (Fase 2 de PLAN_VIDEO_LARGO.md).

La estructura (escenas, voces, imágenes, clips) la arma GeneradorGuiaLocal desde los nombres de archivo;
Gemini solo decide lo creativo de cada escena: textos en pantalla, efecto de cada imagen, transición y
volumen de la música. Así la IA nunca inventa rutas y cada llamada es pequeña (un tramo de 30-60 s).

- Los tramos van en paralelo; cada uno reintenta y, si el modelo principal falla, usa el de respaldo.
- Cada tramo terminado se guarda en guia_ia/ con la huella de lo que se le pidió: al repetir, solo se
  piden los que faltan o cambiaron (reanudar sin repetir).
- Lo que responde la IA se valida y recorta por código antes de entrar en guia.json.

La llamada a Gemini está copiada de guia_ia.py (shorts), no importada (REGLAS.md §1.3).
"""
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .guia import ANIMACIONES, EFECTOS, POSICIONES, TRANSICIONES, Guia
from .guia_local import GeneradorGuiaLocal

VERSION_PROMPT = "1"  # cambiarla invalida el avance guardado de todos los proyectos
# se agrupan escenas hasta pasar de esto: ~3 min de voz por llamada. El plan gratuito de Gemini da
# 20 peticiones al día por modelo; con tramos de 45 s un video de 16 min ya gastaba las 20.
SEGUNDOS_TRAMO = 180
HILOS = 3
MAX_TEXTOS = 3
ANCHO = 1920
TRANSICIONES_IA = ["corte", "fade", "fadeblack", "dissolve", "fadewhite", "smoothleft", "smoothright",
                   "circleopen", "zoomin", "hblur"]
LINEA_TRAMO = re.compile(r"^\s*(\d+)[^|]*\|(.*)$")


CUOTA = ("cuota diaria de Gemini agotada (plan gratuito: 20 peticiones al día por modelo); "
         "reintenta mañana: el avance queda guardado")


class ErrorGuiaIA(Exception):
    def __init__(self, mensaje, detalles=None):
        super().__init__(mensaje)
        self.detalles = detalles or []


# ─────────────────────────── guion ───────────────────────────

def leer_guion(carpeta):
    """{número: {"voz": texto, "pantalla": texto sugerido, "capitulo": título}}, título del video.

    Formato (FORMATO_VIDEO_LARGO.md): `# Título`, `## Capítulo` y una línea por tramo
    `001 | texto de la voz || texto en pantalla (opcional)`; también vale `001.mp3 | texto`."""
    ruta = next((os.path.join(carpeta, n) for n in ("guion.md", "guion.txt", "guia.md")
                 if os.path.isfile(os.path.join(carpeta, n))), None)
    if not ruta:
        raise ErrorGuiaIA("Falta el guion: sube guion.md con una línea por tramo («001 | texto de la voz»)")
    tramos, titulo, capitulo = {}, "", ""
    for linea in open(ruta, encoding="utf-8", errors="replace"):
        if linea.startswith("## "):
            capitulo = linea[3:].strip()
        elif linea.startswith("# ") and not titulo:
            titulo = linea[2:].strip()
        elif m := LINEA_TRAMO.match(linea):
            voz, _, pantalla = m[2].partition("||")
            tramos[int(m[1])] = {"voz": voz.strip(), "pantalla": pantalla.strip(), "capitulo": capitulo}
    if not tramos:
        raise ErrorGuiaIA(f"{os.path.basename(ruta)} no tiene líneas «001 | texto»")
    return tramos, titulo


def duracion(ruta):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", ruta],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


# ─────────────────────────── Gemini ───────────────────────────

class ClienteGemini:
    ESPERAS = [10, 30]  # 429/500/503: Gemini saturado o limitado

    def __init__(self, key, modelo, respaldo=None):
        self.key, self.modelos = key, [m for m in (modelo, respaldo) if m]

    def json(self, prompt):
        """Respuesta como dict; prueba el modelo principal y luego el de respaldo."""
        errores = []
        for modelo in self.modelos:
            try:
                return self._extraer(self._llamar(prompt, modelo)), modelo
            except ErrorGuiaIA as e:
                errores.append((modelo, str(e)))
        if all(e == CUOTA for _, e in errores):
            raise ErrorGuiaIA(f"{CUOTA} ({', '.join(m for m, _ in errores)})")
        raise ErrorGuiaIA(" · ".join(f"{m}: {e}" for m, e in errores))

    def _llamar(self, prompt, modelo):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
        cuerpo = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4}}
        peticion = urllib.request.Request(url, data=json.dumps(cuerpo).encode("utf-8"), method="POST",
                                          headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        for intento in range(len(self.ESPERAS) + 1):
            try:
                with urllib.request.urlopen(peticion, timeout=120) as r:
                    datos = json.loads(r.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                texto = texto_crudo = e.read().decode("utf-8", errors="replace")
                try:
                    texto = json.loads(texto)["error"]["message"]
                except Exception:
                    pass
                if e.code == 429 and "PerDay" in texto_crudo:  # cuota del día agotada: esperar no sirve
                    raise ErrorGuiaIA(CUOTA) from None
                if e.code in (429, 500, 503) and intento < len(self.ESPERAS):
                    time.sleep(self.ESPERAS[intento])
                    continue
                raise ErrorGuiaIA(f"error {e.code}: {texto[:200]}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if intento < len(self.ESPERAS):
                    time.sleep(self.ESPERAS[intento])
                    continue
                raise ErrorGuiaIA(f"sin conexión: {getattr(e, 'reason', e)}") from None
        try:
            return "".join(p.get("text", "") for p in datos["candidates"][0]["content"]["parts"] if not p.get("thought"))
        except (KeyError, IndexError):
            raise ErrorGuiaIA(f"no devolvió texto ({datos.get('promptFeedback') or datos.get('candidates')})") from None

    @staticmethod
    def _extraer(texto):
        ini, fin = texto.find("{"), texto.rfind("}")
        try:
            return json.loads(texto[ini:fin + 1])
        except (ValueError, json.JSONDecodeError) as e:
            raise ErrorGuiaIA(f"JSON inválido: {e}") from None


# ─────────────────────────── prompt ───────────────────────────

INSTRUCCIONES = """Eres editor de video de YouTube (videos largos 16:9, 1920x1080, estilo documental motivacional).
Te paso un TRAMO de un video: varias escenas seguidas, cada una con su voz en off, su duración y su material
visual ya decidido. Decide SOLO lo visual de cada escena. Responde SOLO con JSON:

{"escenas": [{"id": "001", "efectos": ["zoom_in_lento"], "textos": [...], "transicion_salida": {"tipo": "fade", "duracion": 0.5}, "musica_vol": 0.15}]}

- Una entrada por escena, con el mismo id. No añadas ni quites escenas.
- efectos: uno por cada IMAGEN de la escena, en orden (los clips no llevan efecto). Opciones: %(efectos)s.
  Varía entre escenas; zoom lento para momentos reflexivos, paneo para descripciones, zoom_in para énfasis.
- textos: 0 a 2 por escena (casi siempre 0 o 1). NO repitas la voz completa: solo una idea clave, cita, dato
  o título, de 2 a 8 palabras. Si la escena trae "texto_pantalla", úsalo tal cual. Si la escena abre capítulo
  ("abre_capitulo"), pon el título del capítulo (fuente black, tamano 90-110, posicion centro, animacion fade, inicio 0, duracion 3).
  Campos de cada texto: contenido, fuente (bold | black | serif), tamano (40-120, en píxeles sobre 1080 de alto),
  color ("white", "#FFD700" dorado para lo importante), posicion (%(posiciones)s),
  animacion (%(animaciones)s) y CUÁNDO aparece: "inicio": segundos desde que empieza la escena, o
  "inicio_desde_final": segundos antes de que termine la voz (calcula ~15 caracteres de voz por segundo desde
  donde se dice la frase hasta el final). Opcional "duracion" en segundos. Citas en serif; firmas «— Autor» en
  serif gris "#AAAAAA" tamano 46 posicion abajo_firma.
- transicion_salida: la que va DESPUÉS de la escena. tipo: %(transiciones)s; duracion 0.3-1.0.
  Casi siempre fade o dissolve; fadeblack al cambiar de capítulo; corte para ritmo rápido. No abuses de las vistosas.
- musica_vol: 0.08-0.35. Bajo cuando la voz es densa o íntima, más alto en momentos de cierre o emoción.
"""


def armar_prompt(titulo, escenas):
    reglas = INSTRUCCIONES % {"efectos": ", ".join(sorted(EFECTOS)), "posiciones": ", ".join(sorted(POSICIONES)),
                              "animaciones": ", ".join(sorted(ANIMACIONES)), "transiciones": ", ".join(TRANSICIONES_IA)}
    return f"{reglas}\nVIDEO: {titulo}\n\nTRAMO:\n{json.dumps(escenas, ensure_ascii=False, indent=1)}\n"


# ─────────────────────────── validación ───────────────────────────

def _numero(valor, minimo, maximo, defecto):
    try:
        return min(max(float(valor), minimo), maximo)
    except (TypeError, ValueError):
        return defecto


def tamano_maximo(contenido, posicion):
    """Que la palabra más larga quepa en el ancho del render (largo/texto.py usa 0.65·tamano por carácter)."""
    ancho = ANCHO * (0.4 if posicion in ("izquierda", "derecha") else 0.8)
    palabra = max((len(p) for p in str(contenido).split()), default=1)
    return int(ancho / (0.65 * palabra))


def normalizar_texto(t, fuentes, dur_voz, avisos, eid):
    if not isinstance(t, dict) or not str(t.get("contenido", "")).strip():
        return None
    contenido = " ".join(str(t["contenido"]).split())[:120]
    posicion = t.get("posicion") if t.get("posicion") in POSICIONES else "centro"
    tam = int(_numero(t.get("tamano"), 30, 150, 80))
    maximo = tamano_maximo(contenido, posicion)
    if tam > maximo:
        avisos.append(f"Escena {eid}: «{contenido[:25]}» de {tam} a {maximo} px para que quepa")
        tam = maximo
    r = {"contenido": contenido, "fuente": t.get("fuente") if t.get("fuente") in fuentes else "bold",
         "tamano": tam, "color": str(t.get("color") or "white")[:20], "posicion": posicion,
         "animacion": t.get("animacion") if t.get("animacion") in ANIMACIONES else "fade"}
    if not re.fullmatch(r"[A-Za-z]+|#[0-9A-Fa-f]{6}", r["color"]):
        r["color"] = "white"
    if t.get("inicio_desde_final") is not None:
        r["inicio_desde_final"] = round(_numero(t["inicio_desde_final"], 0.5, max(0.5, dur_voz), 2.0), 2)
    else:
        r["inicio"] = round(_numero(t.get("inicio"), 0, max(0.0, dur_voz), 0.0), 2)
    if t.get("duracion") is not None:
        r["duracion"] = round(_numero(t["duracion"], 1.0, 30.0, 3.0), 2)
    return r


def aplicar(escena, propuesta, fuentes, dur_voz, avisos):
    """Copia a la escena (de la guía local) lo que propuso la IA, ya validado."""
    imagenes = [m for m in escena["medios"] if m["tipo"] == "imagen"]
    for m, efecto in zip(imagenes, propuesta.get("efectos") or []):
        if efecto in EFECTOS:
            m["efecto"] = efecto
    textos = [normalizar_texto(t, fuentes, dur_voz, avisos, escena["id"]) for t in (propuesta.get("textos") or [])]
    escena["textos"] = [t for t in textos if t][:MAX_TEXTOS]
    tr = propuesta.get("transicion_salida")
    if isinstance(tr, dict) and tr.get("tipo") in TRANSICIONES:
        escena["transicion_salida"] = {"tipo": tr["tipo"], "duracion": round(_numero(tr.get("duracion"), 0.3, 1.0, 0.5), 2)}
    escena["musica_vol"] = round(_numero(propuesta.get("musica_vol"), 0.05, 0.4, 0.15), 2)


# ─────────────────────────── todo junto ───────────────────────────

class GeneradorGuiaIA:
    def __init__(self, nombre, carpeta, cliente, hilos=HILOS):
        self.nombre, self.carpeta, self.cliente, self.hilos = nombre, carpeta, cliente, hilos
        self.avance = os.path.join(carpeta, "guia_ia")

    def generar(self):
        local = GeneradorGuiaLocal(self.nombre, self.carpeta)
        guia, avisos = local.armar()
        guion, titulo = leer_guion(self.carpeta)
        escenas = guia["escenas"]
        entrada, duraciones = [], {}
        capitulo_previo = None
        for e in escenas:
            n = int(e["id"])
            g = guion.get(n)
            if g is None:
                avisos.append(f"Escena {e['id']}: no está en el guion, va sin textos")
            duraciones[e["id"]] = round(duracion(os.path.join(self.carpeta, e["voz"])), 1)
            d = {"id": e["id"], "duracion_voz": duraciones[e["id"]], "voz": (g or {}).get("voz", ""),
                 "imagenes": sum(m["tipo"] == "imagen" for m in e["medios"]),
                 "clips": sum(m["tipo"] == "clip" for m in e["medios"])}
            if g and g["pantalla"]:
                d["texto_pantalla"] = g["pantalla"]
            if g and g["capitulo"] and g["capitulo"] != capitulo_previo:
                d["abre_capitulo"] = g["capitulo"]
            capitulo_previo = (g or {}).get("capitulo", capitulo_previo)
            entrada.append(d)

        tramos = self._tramos(entrada)
        os.makedirs(self.avance, exist_ok=True)
        with ThreadPoolExecutor(self.hilos) as pool:
            resultados = list(pool.map(lambda t: self._tramo(titulo, t), tramos))

        por_causa = {}  # el mismo motivo (ej. la cuota) se dice una vez, con todos sus tramos
        for t, r in zip(tramos, resultados):
            if isinstance(r, str):
                por_causa.setdefault(r, []).append(f"{t[0]['id']}-{t[-1]['id']}")
        fallidos = [f"tramos {', '.join(ts)}: {causa}" for causa, ts in por_causa.items()]
        if fallidos:
            fallidos_n = sum(len(ts) for ts in por_causa.values())
            raise ErrorGuiaIA(f"Fallaron {fallidos_n} de {len(tramos)} tramos; los demás quedaron guardados y "
                              "no se repiten al volver a intentarlo", fallidos)
        propuestas = {str(p.get("id")): p for r in resultados for p in r if isinstance(p, dict)}
        for e in escenas:
            if e["id"] in propuestas:
                aplicar(e, propuestas[e["id"]], guia["fuentes"], duraciones[e["id"]], avisos)
            else:
                avisos.append(f"Escena {e['id']}: la IA no la devolvió, queda como en la guía local")
        escenas[-1]["transicion_salida"] = {"tipo": "fadeblack", "duracion": 1.0}
        guia["duracion_max"] = max(guia["duracion_max"], round(sum(duraciones.values()) * 1.2))
        Guia._desde_dict(guia)  # la misma validación que el render
        local.escribir(guia)
        vigentes = {self._archivo_tramo(t) for t in tramos}
        for f in os.listdir(self.avance):  # avance de agrupaciones anteriores (otro guion u otras voces)
            if os.path.join(self.avance, f) not in vigentes:
                os.remove(os.path.join(self.avance, f))
        nuevos = sum(1 for r in resultados if getattr(r, "nuevo", False))
        return {"proyecto": self.nombre, "escenas": len(escenas), "tramos": len(tramos),
                "tramos_nuevos": nuevos, "textos": sum(len(e["textos"]) for e in escenas), "avisos": avisos}

    @staticmethod
    def _tramos(entrada):
        tramos, actual, segundos = [], [], 0.0
        for d in entrada:
            actual.append(d)
            segundos += d["duracion_voz"]
            if segundos >= SEGUNDOS_TRAMO:
                tramos.append(actual)
                actual, segundos = [], 0.0
        if actual:
            tramos.append(actual)
        return tramos

    def _archivo_tramo(self, tramo):
        return os.path.join(self.avance, f"tramo_{tramo[0]['id']}-{tramo[-1]['id']}.json")

    def _tramo(self, titulo, tramo):
        """Lista de propuestas del tramo (guardadas o nuevas), o el texto del error."""
        prompt = armar_prompt(titulo, tramo)
        huella = hashlib.sha256((VERSION_PROMPT + prompt).encode("utf-8")).hexdigest()
        ruta = self._archivo_tramo(tramo)
        try:
            with open(ruta, encoding="utf-8") as f:
                guardado = json.load(f)
            if guardado.get("huella") == huella:
                return guardado["escenas"]
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            pass
        try:
            datos, modelo = self.cliente.json(prompt)
        except ErrorGuiaIA as e:
            return str(e)
        escenas = datos.get("escenas") if isinstance(datos, dict) else None
        if not isinstance(escenas, list):
            return "la respuesta no trae «escenas»"
        tmp = ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"huella": huella, "modelo": modelo, "escenas": escenas}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, ruta)
        return _Nuevo(escenas)


class _Nuevo(list):
    nuevo = True  # marca los tramos pedidos en esta ejecución (para el resumen)


def generar(nombre, carpeta):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ErrorGuiaIA("Falta GEMINI_API_KEY en el contenedor")
    cliente = ClienteGemini(key, os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"),
                            os.environ.get("GEMINI_MODEL_RESPALDO", "gemini-flash-latest"))
    return GeneradorGuiaIA(nombre, carpeta, cliente).generar()


def _autoprueba():
    """Sin red: un cliente falso comprueba tramos, validación, reanudar y fallos."""
    import shutil
    import tempfile

    class Falso:
        def __init__(self, fallar=()):
            self.llamadas, self.fallar = 0, set(fallar)

        def json(self, prompt):
            self.llamadas += 1
            ids = re.findall(r'"id": "(\d+)"', prompt)
            if self.fallar & set(ids):
                raise ErrorGuiaIA("falso: saturado")
            return {"escenas": [{"id": i, "efectos": ["paneo_izq", "inventado"],
                                 "textos": [{"contenido": "Supercalifragilísticoespialidoso", "tamano": 300,
                                             "posicion": "nada", "inicio_desde_final": 99, "color": "red;x"},
                                            {"contenido": "  "}],
                                 "transicion_salida": {"tipo": "dissolve", "duracion": 9}, "musica_vol": 3}
                                for i in ids] + [{"id": "999"}]}, "falso"

    with tempfile.TemporaryDirectory() as d:
        for i in range(1, 6):
            os.makedirs(os.path.join(d, "voz"), exist_ok=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "20",
                            os.path.join(d, "voz", f"{i:03d}.mp3")], check=True)
        for ruta in ("imagenes/001_a.jpg", "imagenes/001_b.jpg", "clips/002_a.mp4", "musica/fondo.mp3",
                     "fuentes/Montserrat-Bold.ttf"):
            os.makedirs(os.path.join(d, os.path.dirname(ruta)), exist_ok=True)
            open(os.path.join(d, ruta), "w").close()
        with open(os.path.join(d, "guion.md"), "w", encoding="utf-8") as f:
            f.write("# Prueba\n## Uno\n001 | Hola mundo || HOLA\n002 | Dos\n## Dos\n003 | Tres\n004 | Cuatro\n")

        assert len(GeneradorGuiaIA._tramos([{"id": str(i), "duracion_voz": 20} for i in range(20)])) == 3  # 9 + 9 + 2
        global SEGUNDOS_TRAMO
        SEGUNDOS_TRAMO = 45  # voces de 20 s: tramos [001-003] y [004-005], como en un video real
        os.makedirs(os.path.join(d, "guia_ia"))
        open(os.path.join(d, "guia_ia", "tramo_001-009.json"), "w").close()  # de una agrupación anterior
        falso = Falso(fallar={"003"})
        try:
            GeneradorGuiaIA("p", d, falso).generar()
            raise AssertionError("debía fallar el tramo de la escena 003")
        except ErrorGuiaIA as e:
            assert len(e.detalles) == 1 and "003" in e.detalles[0], e.detalles
        assert not os.path.exists(os.path.join(d, "guia.json"))
        assert falso.llamadas == 2

        falso = Falso()
        r = GeneradorGuiaIA("p", d, falso).generar()
        assert falso.llamadas == 1, falso.llamadas  # solo el tramo que falló: los demás se reanudan
        assert r["tramos"] == 2 and r["tramos_nuevos"] == 1
        g = json.load(open(os.path.join(d, "guia.json"), encoding="utf-8"))
        e1 = g["escenas"][0]
        assert [m["efecto"] for m in e1["medios"]] == ["paneo_izq", "paneo_der"], e1["medios"]
        t = e1["textos"][0]
        assert len(e1["textos"]) == 1 and t["posicion"] == "centro" and t["color"] == "white"
        assert t["tamano"] == tamano_maximo(t["contenido"], "centro") and t["inicio_desde_final"] <= 20
        assert e1["transicion_salida"] == {"tipo": "dissolve", "duracion": 1.0} and e1["musica_vol"] == 0.4
        assert g["escenas"][-1]["transicion_salida"]["tipo"] == "fadeblack"
        assert any("no está en el guion" in a for a in r["avisos"])  # la 005 no tiene línea en el guion
        assert sorted(os.listdir(os.path.join(d, "guia_ia"))) == ["tramo_001-003.json", "tramo_004-005.json"]

        os.remove(os.path.join(d, "guion.md"))
        try:
            GeneradorGuiaIA("p", d, falso).generar()
            raise AssertionError("debía pedir el guion")
        except ErrorGuiaIA as e:
            assert "guion" in str(e)
        shutil.rmtree(os.path.join(d, "guia_ia"))
    print("OK guia_ia")


if __name__ == "__main__":  # sin argumentos: autoprueba; con un proyecto: genera su guía
    import sys
    if len(sys.argv) == 1:
        _autoprueba()
    else:
        carpeta = os.path.join(os.environ.get("PROYECTOS_LARGOS", "/data/proyectos_largos"), sys.argv[1])
        if not os.path.isdir(carpeta):
            sys.exit(f"❌ No existe {carpeta}")
        try:
            r = generar(sys.argv[1], carpeta)
        except ErrorGuiaIA as e:
            sys.exit("❌ " + str(e) + "".join(f"\n   • {x}" for x in e.detalles))
        except Exception as e:  # la guía local puede fallar (falta música, voces...): mismo mensaje corto
            sys.exit(f"❌ {e}")
        for a in r["avisos"]:
            print(f"⚠ {a}")
        print(f"✅ guia.json con IA: {r['escenas']} escenas, {r['textos']} textos, "
              f"{r['tramos']} tramos ({r['tramos_nuevos']} pedidos ahora)")
