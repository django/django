from . import Tags, register


@register(Tags.templates)
def check_templates(app_configs, **kwargs):
    """Check all registered template backends."""
    from django.template import template_backends

    errors = []
    for backend in template_backends.all():
        errors.extend(backend.check())
    return errors
