import asyncio

from django.http import HttpResponse
from django.template import engines
from django.template.response import TemplateResponse
from django.test import RequestFactory, SimpleTestCase
from django.utils.decorators import (
    decorator_from_middleware,
    decorator_from_middleware_with_args,
)


class ProcessViewMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def process_view(self, request, view_func, view_args, view_kwargs):
        pass


process_view_dec = decorator_from_middleware(ProcessViewMiddleware)


@process_view_dec
def process_view(request):
    return HttpResponse()


class ClassProcessView:
    def __call__(self, request):
        return HttpResponse()


class_process_view = process_view_dec(ClassProcessView())


class FullMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def process_request(self, request):
        request.process_request_reached = True

    def process_view(self, request, view_func, view_args, view_kwargs):
        request.process_view_reached = True

    def process_template_response(self, request, response):
        request.process_template_response_reached = True
        return response

    def process_response(self, request, response):
        # This should never receive unrendered content.
        request.process_response_content = response.content
        request.process_response_reached = True
        return response


full_dec = decorator_from_middleware(FullMiddleware)


class DecoratorFromMiddlewareTests(SimpleTestCase):
    """
    Tests for view decorators created using
    ``django.utils.decorators.decorator_from_middleware``.
    """

    rf = RequestFactory()

    def test_new_style_middleware_call(self):
        class CustomMiddleware:
            def __init__(self, get_response):
                self.get_response = get_response

            def __call__(self, request):
                response = self.get_response(request)
                response["X-Custom-Header"] = "executed"
                return response

        @decorator_from_middleware(CustomMiddleware)
        def view(request, item_id):
            return HttpResponse(str(item_id))

        response = view(self.rf.get("/42/"), item_id=42)
        self.assertEqual(response.content, b"42")
        self.assertEqual(response.get("X-Custom-Header"), "executed")

    def test_inherited_new_style_middleware_call(self):
        class ParentMiddleware:
            def __init__(self, get_response):
                self.get_response = get_response

            def __call__(self, request):
                response = self.get_response(request)
                response["X-Inherited"] = "executed"
                return response

        class ChildMiddleware(ParentMiddleware):
            pass

        @decorator_from_middleware(ChildMiddleware)
        def view(request):
            return HttpResponse()

        response = view(self.rf.get("/"))
        self.assertEqual(response.get("X-Inherited"), "executed")

    async def test_async_new_style_middleware_call(self):
        class AsyncMiddleware:
            sync_capable = False
            async_capable = True

            def __init__(self, get_response):
                self.get_response = get_response

            async def __call__(self, request):
                response = await self.get_response(request)
                response["X-Async"] = "executed"
                return response

        @decorator_from_middleware(AsyncMiddleware)
        async def view(request, item_id):
            return HttpResponse(str(item_id))

        response = await view(self.rf.get("/42/"), item_id=42)
        self.assertEqual(response.content, b"42")
        self.assertEqual(response.get("X-Async"), "executed")

    async def test_sync_middleware_async_view(self):
        class SyncMiddleware:
            sync_capable = True
            async_capable = False

            def __init__(self, get_response):
                self.get_response = get_response

            def __call__(self, request):
                response = self.get_response(request)
                response["X-Sync"] = "executed"
                return response

        @decorator_from_middleware(SyncMiddleware)
        async def view(request):
            return HttpResponse("Hello Django")

        response = await view(self.rf.get("/"))
        self.assertEqual(response.content, b"Hello Django")
        self.assertEqual(response.get("X-Sync"), "executed")

    def test_async_middleware_sync_view(self):
        class AsyncMiddleware:
            sync_capable = False
            async_capable = True

            def __init__(self, get_response):
                self.get_response = get_response

            async def __call__(self, request):
                response = await self.get_response(request)
                response["X-Async"] = "executed"
                return response

        @decorator_from_middleware(AsyncMiddleware)
        def view(request, item_id):
            return HttpResponse(str(item_id))

        response = view(self.rf.get("/42/"), item_id=42)
        self.assertEqual(response.content, b"42")
        self.assertEqual(response.get("X-Async"), "executed")

    def test_middleware_initialized_once(self):
        class CountingMiddleware:
            initialization_count = 0

            def __init__(self, get_response):
                self.get_response = get_response
                type(self).initialization_count += 1

            def __call__(self, request):
                return self.get_response(request)

        @decorator_from_middleware(CountingMiddleware)
        def view(request):
            return HttpResponse("Hello Django")

        for _ in range(3):
            response = view(self.rf.get("/"))
            self.assertEqual(response.content, b"Hello Django")

        self.assertEqual(CountingMiddleware.initialization_count, 1)

    async def test_concurrent_middleware_requests(self):
        barrier = asyncio.Barrier(2)

        class AsyncMiddleware:
            sync_capable = False
            async_capable = True

            def __init__(self, get_response):
                self.get_response = get_response

            async def __call__(self, request):
                await barrier.wait()
                return await self.get_response(request)

        @decorator_from_middleware(AsyncMiddleware)
        async def view(request, item_id):
            return HttpResponse(str(item_id))

        responses = await asyncio.wait_for(
            asyncio.gather(
                view(self.rf.get("/101/"), item_id=101),
                view(self.rf.get("/202/"), item_id=202),
            ),
            timeout=5,
        )

        self.assertEqual(responses[0].content, b"101")
        self.assertEqual(responses[1].content, b"202")

    def test_new_style_middleware_exception_handling(self):
        class ExceptionMiddleware:
            def __init__(self, get_response):
                self.get_response = get_response

            def __call__(self, request):
                try:
                    return self.get_response(request)
                except ValueError:
                    return HttpResponse("Exception handled", status=400)

        @decorator_from_middleware(ExceptionMiddleware)
        def view(request):
            raise ValueError("Invalid input")

        response = view(self.rf.get("/"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.content, b"Exception handled")

    def test_legacy_factory_using_get_response(self):
        def middleware_factory(get_response):
            class LegacyMiddleware:
                def process_request(self, request):
                    response = get_response(request)
                    response["X-Legacy"] = "executed"
                    return response

            return LegacyMiddleware()

        @decorator_from_middleware(middleware_factory)
        def view(request):
            return HttpResponse("Hello Django")

        response = view(self.rf.get("/"))
        self.assertEqual(response.content, b"Hello Django")
        self.assertEqual(response.get("X-Legacy"), "executed")

    def test_function_based_middleware(self):
        def custom_middleware(get_response):
            def middleware(request):
                response = get_response(request)
                response["X-Function"] = "executed"
                return response

            return middleware

        @decorator_from_middleware(custom_middleware)
        def view(request):
            return HttpResponse("Hello Django")

        response = view(self.rf.get("/"))
        self.assertEqual(response.content, b"Hello Django")
        self.assertEqual(response.get("X-Function"), "executed")

    def test_process_view_middleware(self):
        """
        Test a middleware that implements process_view.
        """
        process_view(self.rf.get("/"))

    def test_callable_process_view_middleware(self):
        """
        Test a middleware that implements process_view, operating on a callable
        class.
        """
        class_process_view(self.rf.get("/"))

    def test_full_dec_normal(self):
        """
        All methods of middleware are called for normal HttpResponses
        """

        @full_dec
        def normal_view(request):
            template = engines["django"].from_string("Hello world")
            return HttpResponse(template.render())

        request = self.rf.get("/")
        normal_view(request)
        self.assertTrue(getattr(request, "process_request_reached", False))
        self.assertTrue(getattr(request, "process_view_reached", False))
        # process_template_response must not be called for HttpResponse
        self.assertFalse(getattr(request, "process_template_response_reached", False))
        self.assertTrue(getattr(request, "process_response_reached", False))

    def test_function_factory_returning_legacy_middleware(self):
        class LegacyMiddleware:
            def process_response(self, request, response):
                response["X-Legacy"] = "executed"
                return response

        def middleware_factory(get_response):
            return LegacyMiddleware()

        @decorator_from_middleware(middleware_factory)
        def view(request):
            return HttpResponse("Hello Django")

        response = view(self.rf.get("/"))
        self.assertEqual(response.content, b"Hello Django")
        self.assertEqual(response.get("X-Legacy"), "executed")

    def test_callable_middleware_with_process_view(self):
        calls = []

        class MixedMiddleware:
            def __init__(self, get_response):
                self.get_response = get_response

            def __call__(self, request):
                calls.append("before")
                response = self.get_response(request)
                calls.append("after")
                response["X-Callable"] = "executed"
                return response

            def process_view(self, request, view_func, args, kwargs):
                calls.append("process_view")

        @decorator_from_middleware(MixedMiddleware)
        def view(request):
            calls.append("view")
            return HttpResponse("Hello Django")

        response = view(self.rf.get("/"))

        self.assertEqual(
            calls,
            ["before", "process_view", "view", "after"],
        )
        self.assertEqual(response.get("X-Callable"), "executed")

    def test_callable_middleware_with_args(self):
        class CustomMiddleware:
            def __init__(self, get_response, value):
                self.get_response = get_response
                self.value = value

            def __call__(self, request):
                response = self.get_response(request)
                response["X-Custom"] = self.value
                return response

        decorator = decorator_from_middleware_with_args(CustomMiddleware)

        @decorator("configured")
        def view(request, item_id):
            return HttpResponse(str(item_id))

        response = view(self.rf.get("/42/"), item_id=42)
        self.assertEqual(response.content, b"42")
        self.assertEqual(response.get("X-Custom"), "configured")

    def test_legacy_factory_explicit_view_arguments(self):
        def middleware_factory(get_response):
            class LegacyMiddleware:
                def process_request(self, request):
                    return get_response(request, item_id=42)

            return LegacyMiddleware()

        @decorator_from_middleware(middleware_factory)
        def view(request, item_id):
            return HttpResponse(str(item_id))

        response = view(self.rf.get("/7/"), item_id=7)
        self.assertEqual(response.content, b"42")

    def test_full_dec_templateresponse(self):
        """
        All methods of middleware are called for TemplateResponses in
        the right sequence.
        """

        @full_dec
        def template_response_view(request):
            template = engines["django"].from_string("Hello world")
            return TemplateResponse(request, template)

        request = self.rf.get("/")
        response = template_response_view(request)
        self.assertTrue(getattr(request, "process_request_reached", False))
        self.assertTrue(getattr(request, "process_view_reached", False))
        self.assertTrue(getattr(request, "process_template_response_reached", False))
        # response must not be rendered yet.
        self.assertFalse(response._is_rendered)
        # process_response must not be called until after response is rendered,
        # otherwise some decorators like csrf_protect and gzip_page will not
        # work correctly. See #16004
        self.assertFalse(getattr(request, "process_response_reached", False))
        response.render()
        self.assertTrue(getattr(request, "process_response_reached", False))
        # process_response saw the rendered content
        self.assertEqual(request.process_response_content, b"Hello world")
