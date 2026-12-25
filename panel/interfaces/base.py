from abc import ABC, abstractmethod


class Interfaz(ABC):
    """Una forma de interactuar con el servicio (terminal, web, Telegram...)."""

    nombre = ""
    en_segundo_plano = False  # True: servidor que corre en un hilo; False: toma la consola

    def __init__(self, servicio, opciones, servicio_largo=None):
        self.servicio = servicio
        self.opciones = opciones
        self.servicio_largo = servicio_largo  # mismas acciones sobre los proyectos de video largo (/largo/* de la API)

    @abstractmethod
    def iniciar(self):
        """Arranca la interfaz. Bloquea hasta que el usuario termina."""
