"""Refuse oversized request bodies before Django reads them (STANDARD.md C.1).

nginx already caps the body at MAX_BODY (deploy/deploy.conf); this keeps development and any direct
connection to gunicorn at the same limit, and answers with a clear 413 instead of buffering the upload.
"""
from django.conf import settings
from django.http import HttpResponse


class UploadLimitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > settings.MAX_UPLOAD_BYTES:
            return HttpResponse(f"That upload is too large (limit {settings.MAX_UPLOAD_MB} MB).",
                                status=413, content_type="text/plain")
        return self.get_response(request)
