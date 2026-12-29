from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules


class EngineroomConfig(AppConfig):
    name = "engineroom"

    def ready(self):
        autodiscover_modules("operations")
