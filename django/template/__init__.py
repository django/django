"""
Django's support for templates.

The django.template namespace contains two independent subsystems:

1. Multiple Template Engines: support for pluggable template backends,
   built-in backends and backend-independent APIs
2. Django Template Language: Django's own template engine, including its
   built-in loaders, context processors, tags and filters.

Ideally these subsystems would be implemented in distinct packages. However
keeping them together made the implementation of Multiple Template Engines
less disruptive .

Here's a breakdown of which modules belong to which subsystem.

Multiple Template Engines:

- django.template.backends.*
- django.template.loader
- django.template.response

Django Template Language:

- django.template.base
- django.template.context
- django.template.context_processors
- django.template.loaders.*
- django.template.debug
- django.template.defaultfilters
- django.template.defaulttags
- django.template.engine
- django.template.loader_tags
- django.template.smartif

Shared:

- django.template.utils

"""

# Multiple Template Engines

import warnings

from django.utils.deprecation import RemovedInDjango2029Warning

from .engine import Engine
from .utils import TemplateBackendHandler

template_backends = TemplateBackendHandler()

__all__ = ("Engine", "template_backends")


# Django Template Language

# Public exceptions
from .base import VariableDoesNotExist  # NOQA isort:skip
from .context import Context, ContextPopException, RequestContext  # NOQA isort:skip
from .exceptions import TemplateDoesNotExist, TemplateSyntaxError  # NOQA isort:skip

# Template parts
from .base import (  # NOQA isort:skip
    Node,
    NodeList,
    Origin,
    PartialTemplate,
    Template,
    Variable,
)

# Library management
from .library import Library  # NOQA isort:skip

# Import the .autoreload module to trigger the registrations of signals.
from . import autoreload  # NOQA isort:skip

__all__ += ("Template", "Context", "RequestContext")


# RemovedInDjango2029Warning.
def __getattr__(name):
    if name == "engines":
        warnings.warn(
            "django.template.engines is deprecated in favor of "
            "django.template.template_backends.",
            RemovedInDjango2029Warning,
            stacklevel=2,
        )
        return template_backends
    if name == "EngineHandler":
        warnings.warn(
            "django.template.EngineHandler is deprecated in favor of "
            "django.template.utils.TemplateBackendHandler.",
            RemovedInDjango2029Warning,
            stacklevel=2,
        )
        return TemplateBackendHandler
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
