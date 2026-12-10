from django.core.exceptions import ImproperlyConfigured
from django.template import template_backends
from django.template.utils import TemplateBackendHandler
from django.test import SimpleTestCase, override_settings
from django.utils.deprecation import RemovedInDjango2029Warning


class TemplateUtilsTests(SimpleTestCase):
    @override_settings(TEMPLATES=[{"BACKEND": "raise.import.error"}])
    def test_backend_import_error(self):
        """
        Failing to import a backend keeps raising the original import error
        (#24265).
        """
        with self.assertRaisesMessage(ImportError, "No module named 'raise"):
            template_backends.all()
        with self.assertRaisesMessage(ImportError, "No module named 'raise"):
            template_backends.all()

    @override_settings(
        TEMPLATES=[
            {
                "BACKEND": "django.template.backends.django.DjangoTemplates",
                # Incorrect: APP_DIRS and loaders are mutually incompatible.
                "APP_DIRS": True,
                "OPTIONS": {"loaders": []},
            }
        ]
    )
    def test_backend_improperly_configured(self):
        """
        Failing to initialize a backend keeps raising the original exception
        (#24265).
        """
        msg = "app_dirs must not be set when loaders is defined."
        with self.assertRaisesMessage(ImproperlyConfigured, msg):
            template_backends.all()
        with self.assertRaisesMessage(ImproperlyConfigured, msg):
            template_backends.all()

    @override_settings(
        TEMPLATES=[
            {
                "BACKEND": "django.template.backends.django.DjangoTemplates",
            },
            {
                "BACKEND": "django.template.backends.django.DjangoTemplates",
            },
        ]
    )
    def test_backend_names_must_be_unique(self):
        msg = (
            "Template engine aliases aren't unique, duplicates: django. Set "
            "a unique NAME for each engine in settings.TEMPLATES."
        )
        with self.assertRaisesMessage(ImproperlyConfigured, msg):
            template_backends.all()


# RemovedInDjango2029Warning.
class DeprecatedNamesTests(SimpleTestCase):
    def test_engines_deprecation_warning(self):
        msg = (
            "django.template.engines is deprecated in favor of "
            "django.template.template_backends."
        )
        with self.assertWarnsMessage(RemovedInDjango2029Warning, msg) as ctx:
            from django.template import engines
        self.assertIs(engines, template_backends)
        self.assertEqual(ctx.filename, __file__)

    def test_loader_engines_deprecation_warning(self):
        msg = (
            "django.template.loader.engines is deprecated in favor of "
            "django.template.template_backends."
        )
        with self.assertWarnsMessage(RemovedInDjango2029Warning, msg) as ctx:
            from django.template.loader import engines
        self.assertIs(engines, template_backends)
        self.assertEqual(ctx.filename, __file__)

    def test_engine_handler_deprecation_warning(self):
        msg = (
            "django.template.utils.EngineHandler is deprecated in favor of "
            "django.template.utils.TemplateBackendHandler."
        )
        with self.assertWarnsMessage(RemovedInDjango2029Warning, msg) as ctx:
            from django.template.utils import EngineHandler
        self.assertIs(EngineHandler, TemplateBackendHandler)
        self.assertEqual(ctx.filename, __file__)

    def test_template_engine_handler_deprecation_warning(self):
        msg = (
            "django.template.EngineHandler is deprecated in favor of "
            "django.template.utils.TemplateBackendHandler."
        )
        with self.assertWarnsMessage(RemovedInDjango2029Warning, msg) as ctx:
            from django.template import EngineHandler
        self.assertIs(EngineHandler, TemplateBackendHandler)
        self.assertEqual(ctx.filename, __file__)

    def test_get_private_engines_deprecation_warning(self):
        handler = TemplateBackendHandler(templates=[])
        msg = (
            "TemplateBackendHandler._engines is deprecated in favor of "
            "TemplateBackendHandler._backends."
        )
        with self.assertWarnsMessage(RemovedInDjango2029Warning, msg) as ctx:
            engines = handler._engines
        self.assertIs(engines, handler._backends)
        self.assertEqual(ctx.filename, __file__)

    def test_set_private_engines_deprecation_warning(self):
        handler = TemplateBackendHandler(
            templates=[
                {"BACKEND": "django.template.backends.django.DjangoTemplates"},
            ]
        )
        backend = handler["django"]
        self.assertIs(handler["django"], backend)
        msg = (
            "TemplateBackendHandler._engines is deprecated in favor of "
            "TemplateBackendHandler._backends."
        )
        backends = {}
        with self.assertWarnsMessage(RemovedInDjango2029Warning, msg) as ctx:
            handler._engines = backends
        self.assertIs(handler._backends, backends)
        self.assertIsNot(handler["django"], backend)
        self.assertEqual(ctx.filename, __file__)
