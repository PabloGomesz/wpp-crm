import os
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def lista(nome, padrao=""):
    return [v.strip() for v in os.getenv(nome, padrao).split(",") if v.strip()]


DEBUG = os.getenv("DEBUG", "0") == "1"
SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Defina SECRET_KEY no arquivo .env")

# Endereço deste Django visto pelo OpenWA, que também precisa ser aceito.
WEBHOOK_BASE_URL = os.getenv("WEBHOOK_BASE_URL", "http://localhost:8000").rstrip("/")
ALLOWED_HOSTS = lista("ALLOWED_HOSTS", "localhost,127.0.0.1") + [urlsplit(WEBHOOK_BASE_URL).hostname]
# Endereço da tela do CRM em PHP e o segredo que os dois servidores compartilham (32 caracteres ou mais).
CRM_ORIGENS = lista("CRM_ORIGENS")
CRM_SEGREDO = os.getenv("CRM_SEGREDO", "")
CRM_SESSAO_SEGUNDOS = 30 * 60
CSRF_TRUSTED_ORIGINS = lista("CSRF_TRUSTED_ORIGINS") + CRM_ORIGENS

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.core",
    "apps.canais",
    "apps.contatos",
    "apps.conversas",
    "apps.painel_teste",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.cors.CorsMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# PostgreSQL quando DB_NAME existe; sem ele, SQLite (só para desenvolvimento).
if os.getenv("DB_NAME"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["DB_NAME"],
            "USER": os.getenv("DB_USER", ""),
            "PASSWORD": os.getenv("DB_PASSWORD", ""),
            "HOST": os.getenv("DB_HOST", "127.0.0.1"),
            "PORT": os.getenv("DB_PORT", "5432"),
            # Há muitas threads (uma por tela aberta): conexões presas estourariam o limite do banco.
            "CONN_MAX_AGE": 0,
        }
    }
elif DEBUG:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {"timeout": 20, "transaction_mode": "IMMEDIATE"},
        }
    }
else:
    raise ImproperlyConfigured("Defina DB_NAME (PostgreSQL) no arquivo .env")

AUTH_USER_MODEL = "core.Usuario"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{n}"}
    for n in ("MinimumLengthValidator", "CommonPasswordValidator", "NumericPasswordValidator")
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "painel_teste"
LOGOUT_REDIRECT_URL = "login"

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Arquivos das conversas. Sem MEDIA_URL de propósito: só saem pela API, que confere a permissão.
MEDIA_ROOT = BASE_DIR / "midia"
# Depois de quantos dias apagar os arquivos (a mensagem fica). 0 = guardar para sempre.
MIDIA_DIAS = int(os.getenv("MIDIA_DIAS") or 365)
DOCUMENTOS_DIAS = int(os.getenv("DOCUMENTOS_DIAS") or 365)
# Avisa o gestor quando o espaço livre fica abaixo disto.
DISCO_AVISO_GB = float(os.getenv("DISCO_AVISO_GB") or 10)
DISCO_CRITICO_GB = float(os.getenv("DISCO_CRITICO_GB") or 2)

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.core.autenticacao.Sessao"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}

# Atrás de um proxy com HTTPS (nginx/Caddy) na VPS.
if os.getenv("HTTPS", "0") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

OPENWA_URL = os.getenv("OPENWA_URL", "http://127.0.0.1:2785").rstrip("/")
OPENWA_API_KEY = os.getenv("OPENWA_API_KEY", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"apps": {"handlers": ["console"], "level": "INFO"}},
}
