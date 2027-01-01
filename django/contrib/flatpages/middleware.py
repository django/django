from django.conf import settings
from django.contrib.flatpages.views import flatpage
from django.http import Http404
from django.middleware import MiddlewareMixin


class FlatpageFallbackMiddleware(MiddlewareMixin):
    async_capable = False

    def process_response(self, request, response):
        if response.status_code != 404:
            return response  # No need to check for a flatpage for non-404 responses.
        should_close_response = False
        try:
            flatpage_response = flatpage(request, request.path_info)
            should_close_response = True
            return flatpage_response
        # Return the original response if any errors happened. Because this
        # is a middleware, we can't assume the errors will be caught elsewhere.
        except Http404:
            return response
        except Exception:
            if settings.DEBUG:
                raise
            return response
        finally:
            if should_close_response:
                # Close the original request to release resources.
                response.close(request_finished=False)
