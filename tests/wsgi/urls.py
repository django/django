from django.http import FileResponse, HttpResponse
from django.urls import path


def helloworld(request):
    return HttpResponse("Hello World!")


def cookie(request):
    response = HttpResponse("Hello World!")
    response.set_cookie("key", "value")
    return response


def cookie_counterpart(request):
    response = HttpResponse("Hello World!")
    response.set_cookie("key", "value")
    response._delete_cookie_counterpart("key")
    return response


urlpatterns = [
    path("", helloworld),
    path("cookie/", cookie),
    path("cookie-counterpart/", cookie_counterpart),
    path("file/", lambda x: FileResponse(open(__file__, "rb"))),
]
