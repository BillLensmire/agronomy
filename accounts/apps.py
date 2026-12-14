from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from . import throttle  # noqa: F401  (registers the login-failure signal handlers)
