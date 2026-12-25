"""
pulido.py — «Pulido» opcional del short: diseño de sonido y golpes visuales.

Se activa desde guia.json con la clave raíz "pulido" (si no está, render.py hace exactamente lo de siempre):

    "pulido": true
    "pulido": {"whoosh": true, "golpes": "auto", "golpes_extra": [12.5], "vol_sfx": 0.55,
               "sacudida": true, "destello": true, "zoom": true, "riser": true}

Qué agrega:
  • whoosh en cada cambio de imagen (no en los cambios de texto sobre la misma imagen);
  • en cada «golpe»: riser de 1.6 s antes, impacto grave, zoom rápido, sacudida y destello blanco.
    Con "golpes": "auto" los golpes caen donde entra el texto de abajo de las escenas con voz
    (los textos con "inicio_desde_final"), salvo la escena del logo/suscripción.

Los efectos de sonido se sintetizan aquí mismo (ruido filtrado y senos): no hay archivos que descargar
ni derechos de autor. Solo usa la biblioteca estándar de Python y ffmpeg.
"""
import math
import os
import random
import struct
import subprocess
import wave

SR = 44100


class GeneradorSFX:
    """Crea (una sola vez) los efectos de sonido en una carpeta y devuelve sus rutas."""

    NOMBRES = ("whoosh", "impacto", "riser")

    def __init__(self, carpeta):
        self.carpeta = carpeta

    def rutas(self):
        os.makedirs(self.carpeta, exist_ok=True)
        rutas = {}
        for nombre in self.NOMBRES:
            ruta = os.path.join(self.carpeta, f"sfx_{nombre}.wav")
            if not os.path.exists(ruta):
                self._guardar(ruta, getattr(self, f"_{nombre}")())
            rutas[nombre] = ruta
        return rutas

    @staticmethod
    def _guardar(ruta, muestras):
        with wave.open(ruta, "w") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s)) * 32000)) for s in muestras))

    @staticmethod
    def _ruido(n, a_ini, a_fin, semilla):
        """Ruido blanco con un filtro pasa-bajos que se abre o cierra (a = coeficiente, más alto = más agudo)."""
        rnd = random.Random(semilla)
        y, out = 0.0, []
        for i in range(n):
            a = a_ini + (a_fin - a_ini) * i / n
            y += a * (rnd.uniform(-1, 1) - y)
            out.append(y)
        return out

    def _whoosh(self, dur=0.45):
        n = int(SR * dur)
        r = self._ruido(n, 0.02, 0.35, 1)
        return [r[i] * math.sin(math.pi * i / n) ** 2 * 2.2 for i in range(n)]

    def _impacto(self, dur=1.1):
        n = int(SR * dur)
        r = self._ruido(n, 0.6, 0.05, 2)
        out = []
        for i in range(n):
            t = i / SR
            f = 70 * math.exp(-t * 3) + 38  # bombo que cae de tono
            out.append(0.95 * math.sin(2 * math.pi * f * t) * math.exp(-t * 4.5) + 0.5 * r[i] * math.exp(-t * 18))
        return out

    def _riser(self, dur=1.6):
        n = int(SR * dur)
        r = self._ruido(n, 0.01, 0.5, 3)
        return [r[i] * (i / n) ** 2.2 * 2.5 for i in range(n)]


class PlanPulido:
    """Calcula, a partir del plan de render.py, dónde van los whoosh (cortes) y los golpes."""

    def __init__(self, cortes, golpes):
        self.cortes = cortes
        self.golpes = golpes

    @staticmethod
    def _es_cta(esc):
        imgs = esc.get("imagenes") or []
        return esc.get("encuadre") == "ajustar" or any("logo" in os.path.basename(i).lower() for i in imgs)

    @classmethod
    def desde_plan(cls, plan, guia, conf):
        ret = guia.get("voz_retraso", 0.3)

        golpes = []
        if conf.get("golpes", "auto") == "auto":
            for p in plan:
                if not p["voz"] or cls._es_cta(p["esc"]):
                    continue
                fin_voz = p["inicio"] + ret + p["voz_dur"]
                for tx in p["esc"].get("textos", []):
                    if "inicio_desde_final" in tx:
                        golpes.append(round(max(0.0, fin_voz - tx["inicio_desde_final"]), 3))
        elif isinstance(conf.get("golpes"), list):
            golpes = [float(g) for g in conf["golpes"]]
        golpes += [float(g) for g in conf.get("golpes_extra", [])]
        golpes = sorted(set(golpes))

        cortes = []
        if conf.get("whoosh", True):
            for prev, p in zip(plan, plan[1:]):
                if (p["esc"].get("imagenes") or []) == (prev["esc"].get("imagenes") or []):
                    continue  # misma imagen: solo cambia el texto, no lleva whoosh
                t = p["inicio"] + prev["td"] / 2  # mitad de la transición = momento del cambio
                if all(abs(t - g) > 0.5 for g in golpes):
                    cortes.append(round(t, 3))
        return cls(cortes, golpes)


class Pulidor:
    """Aplica el pulido: devuelve el filtro de video y mezcla los efectos en el audio."""

    def __init__(self, conf, plan_pulido, sfx, ancho, alto):
        self.conf = conf
        self.plan = plan_pulido
        self.sfx = sfx
        self.w, self.h = ancho, alto
        self.vol = float(conf.get("vol_sfx", 0.55))

    @classmethod
    def desde_guia(cls, guia, plan, tmp, ancho, alto):
        """None si la guía no pide pulido (render.py sigue igual que siempre)."""
        conf = guia.get("pulido")
        if not conf:
            return None
        conf = conf if isinstance(conf, dict) else {}
        return cls(conf, PlanPulido.desde_plan(plan, guia, conf), GeneradorSFX(tmp).rutas(), ancho, alto)

    def resumen(self):
        return (f"whoosh en {len(self.plan.cortes)} cortes · golpes en "
                + (", ".join(f"{g:.1f}s" for g in self.plan.golpes) or "ninguno"))

    # ── video ──
    def filtro_video(self):
        """Filtro para -vf, o None si no hay golpes con efecto visual."""
        golpes = self.plan.golpes
        if not golpes:
            return None
        win = lambda g, d: f"between(t,{g:.3f},{g + d:.3f})"
        partes = []
        if self.conf.get("zoom", True) or self.conf.get("sacudida", True):
            zoom = "+".join(f"{win(g, 0.4)}*(0.03+0.10*(1-(t-{g:.3f})/0.4))" for g in golpes) \
                if self.conf.get("zoom", True) else "+".join(f"{win(g, 0.4)}*0.03" for g in golpes)
            shake = "+".join(f"{win(g, 0.4)}*14*sin(90*t)*(1-(t-{g:.3f})/0.4)" for g in golpes) \
                if self.conf.get("sacudida", True) else "0"
            partes.append(f"scale=w='trunc({self.w}*(1+{zoom})/2)*2':h='trunc({self.h}*(1+{zoom})/2)*2':eval=frame")
            partes.append(f"crop={self.w}:{self.h}:x='clip((in_w-{self.w})/2+({shake}),0,in_w-{self.w})'"
                          f":y='clip((in_h-{self.h})/2+({shake})*0.6,0,in_h-{self.h})'")
        if self.conf.get("destello", True):
            partes += [f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.55:t=fill:enable='{win(g, 0.09)}'" for g in golpes]
        return ",".join(partes) + ",format=yuv420p" if partes else None

    # ── audio ──
    def mezclar_audio(self, audio, tmp):
        """Suma los efectos al audio ya mezclado (antes de normalizar el volumen). Devuelve la ruta nueva."""
        pistas = [(self.sfx["whoosh"], c - 0.2, self.vol * 0.7) for c in self.plan.cortes]
        for g in self.plan.golpes:
            if self.conf.get("riser", True) and g > 1.7:
                pistas.append((self.sfx["riser"], g - 1.6, self.vol * 0.6))
            pistas.append((self.sfx["impacto"], g, self.vol))
        if not pistas:
            return audio
        fmt = "aformat=sample_rates=48000:channel_layouts=stereo"
        cmd = ["ffmpeg", "-y", "-i", audio]
        fc, etiquetas = [], ""
        for k, (ruta, t, vol) in enumerate(pistas, 1):
            cmd += ["-i", ruta]
            ms = max(0, int(t * 1000))
            fc.append(f"[{k}:a]{fmt},adelay={ms}:all=1,volume={vol:.3f}[s{k}]")
            etiquetas += f"[s{k}]"
        fc.append(f"[0:a]{fmt}[base]")
        fc.append(f"[base]{etiquetas}amix=inputs={len(pistas) + 1}:normalize=0:duration=first,alimiter=limit=0.95[out]")
        salida = os.path.join(tmp, "audio_pulido.wav")
        cmd += ["-filter_complex", ";".join(fc), "-map", "[out]", "-c:a", "pcm_s16le", salida]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr[-2000:], flush=True)
            raise SystemExit("❌ Falló el pulido de audio")
        return salida
